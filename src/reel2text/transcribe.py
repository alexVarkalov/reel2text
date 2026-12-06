"""Speech -> text. Silero VAD gates two Whisper backends: mlx-whisper and faster-whisper."""

from __future__ import annotations

import importlib.util
import os
import platform
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np


def _add_cuda_dlls() -> None:
    """Windows: make the cuBLAS/cuDNN DLLs from the [cuda] extra (nvidia/*/bin in the venv) loadable."""
    if sys.platform != "win32":
        return
    try:
        import nvidia
    except ImportError:
        return
    for base in nvidia.__path__:
        for bin_dir in Path(base).glob("*/bin"):
            os.add_dll_directory(str(bin_dir))
            os.environ["PATH"] = f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"


_add_cuda_dlls()  # before ctranslate2 is imported by faster_whisper

from faster_whisper.vad import VadOptions, get_speech_timestamps  # noqa: E402

SR = 16_000
# "No speech" if VAD finds less than this much speech. Music often yields ~1 s of false positives,
# so require at least MIN_SPEECH_S and MIN_SPEECH_RATIO of the clip's length.
MIN_SPEECH_S = 2.0
MIN_SPEECH_RATIO = 0.05


@dataclass
class Transcript:
    text: str
    language: str | None
    speech_s: float  # seconds of speech found by VAD

    @property
    def has_speech(self) -> bool:
        return bool(self.text)


class Backend(Protocol):
    name: str
    model: str

    def run(self, audio: np.ndarray, lang: str | None) -> tuple[str, str | None]: ...


class MlxBackend:
    name = "mlx"

    def __init__(self, model: str) -> None:
        import mlx_whisper  # noqa: F401  - fail early if the [mac] extra is missing

        if "/" not in model:
            model = (
                "mlx-community/whisper-large-v3-turbo"
                if model in ("turbo", "large-v3-turbo")
                else f"mlx-community/whisper-{model}-mlx"
            )
        self.model = model

    def run(self, audio: np.ndarray, lang: str | None) -> tuple[str, str | None]:
        import mlx_whisper

        res = mlx_whisper.transcribe(
            audio,
            path_or_hf_repo=self.model,
            language=lang,
            condition_on_previous_text=False,  # stops repetition loops
            verbose=None,
        )
        return _join(s["text"] for s in res["segments"]), res.get("language")


class FasterWhisperBackend:
    name = "faster-whisper"

    def __init__(self, model: str | None, device: str) -> None:
        from faster_whisper import WhisperModel

        if device == "auto":
            device = "cuda" if _cuda_available() else "cpu"
        self.model = model or ("large-v3-turbo" if device == "cuda" else "small")
        compute = "float16" if device == "cuda" else "int8"
        self._m = WhisperModel(self.model, device=device, compute_type=compute)
        self.model = f"{self.model} ({device})"

    def run(self, audio: np.ndarray, lang: str | None) -> tuple[str, str | None]:
        segments, info = self._m.transcribe(audio, language=lang, beam_size=5, condition_on_previous_text=False)
        return _join(s.text for s in segments), info.language


def make_backend(name: str, model: str | None, device: str) -> Backend:
    if name == "auto":
        on_apple = sys.platform == "darwin" and platform.machine() == "arm64"
        name = "mlx" if on_apple and importlib.util.find_spec("mlx_whisper") else "faster"
    if name == "mlx":
        try:
            return MlxBackend(model or "large-v3-turbo")
        except ImportError:
            sys.exit("mlx-whisper is not installed: install with the [mac] extra")
    return FasterWhisperBackend(model, device)


def load_audio(video: Path) -> np.ndarray | None:
    """Decode the audio track to 16 kHz mono float32 via ffmpeg. None if the video has no audio."""
    has_audio = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a",
            "-show_entries",
            "stream=index",
            "-of",
            "csv=p=0",
            str(video),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    if not has_audio:
        return None
    raw = subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-i", str(video), "-vn", "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
        capture_output=True,
        check=True,
    ).stdout
    audio = np.frombuffer(raw, dtype=np.float32)
    return audio if audio.size else None


def transcribe(backend: Backend, audio: np.ndarray | None, lang: str | None) -> Transcript:
    if audio is None:
        return Transcript("", None, 0.0)
    chunks = get_speech_timestamps(audio, VadOptions(threshold=0.5, min_speech_duration_ms=250, speech_pad_ms=200))
    speech_s = sum(c["end"] - c["start"] for c in chunks) / SR
    if speech_s < max(MIN_SPEECH_S, MIN_SPEECH_RATIO * audio.size / SR):
        return Transcript("", None, speech_s)

    # Feed Whisper only the speech parts (with short gaps) so music stretches can't be hallucinated over.
    gap = np.zeros(int(0.3 * SR), dtype=audio.dtype)
    parts: list[np.ndarray] = []
    for c in chunks:
        parts += [audio[c["start"] : c["end"]], gap]
    text, detected = backend.run(np.concatenate(parts), lang)
    return Transcript(text, lang or detected, speech_s)


def _join(texts) -> str:
    return " ".join(t.strip() for t in texts if t.strip()).strip()


def _cuda_available() -> bool:
    try:
        import ctranslate2

        return ctranslate2.get_cuda_device_count() > 0
    except Exception:  # noqa: BLE001
        return False


# ---------- optional Claude post-correction ----------

_FIX_SYSTEM = "You correct automatic speech recognition (Whisper) errors in the transcript of a short video."
_FIX_INSTRUCTIONS = """Fix only clear recognition errors: misheard words and misspelled names of people, brands, \
products, places and terms. The author's name, the caption and the on-screen text above are reliable references \
for correct spellings.

- Do not rephrase, shorten, summarize, translate, or fix the speaker's grammar or style.
- If you are not sure a word is wrong, leave it.
- Return only the changes. "from" must be copied exactly from the transcript and be long enough to occur \
only once; "to" is its replacement. Empty list if nothing needs fixing."""
_FIX_SCHEMA = {
    "type": "object",
    "properties": {
        "changes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"from": {"type": "string"}, "to": {"type": "string"}},
                "required": ["from", "to"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["changes"],
    "additionalProperties": False,
}


def llm_fix(tr: Transcript, model: str, author: str, caption: str, onscreen: list[str] | None) -> list[tuple[str, str]]:
    """Correct `tr.text` in place using Claude. Returns the list of (from, to) changes."""
    from .claude import ask_json

    if not tr.has_speech:
        return []
    ctx = f"<author>{author}</author>\n\n<caption>\n{caption}\n</caption>\n\n"
    if onscreen:
        ctx += "<on_screen_text>\n" + "\n".join(onscreen) + "\n</on_screen_text>\n\n"
    ctx += f"<transcript>\n{tr.text}\n</transcript>\n\n{_FIX_INSTRUCTIONS}"
    data = ask_json(model, _FIX_SYSTEM, [{"type": "text", "text": ctx}], _FIX_SCHEMA, label="transcript fix")
    # Apply edits ourselves, so the model can't silently rewrite anything outside them.
    applied: list[tuple[str, str]] = []
    for c in data["changes"]:
        old, new = c["from"], c["to"]
        if old and old != new and tr.text.count(old) == 1:
            tr.text = tr.text.replace(old, new)
            applied.append((old, new))
    return applied
