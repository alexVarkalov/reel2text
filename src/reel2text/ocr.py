"""On-screen text: ffmpeg frames -> visual dedup -> Claude vision (default) or local EasyOCR.
Photo posts skip the frame step: their images go to Claude (or EasyOCR) as they are."""

from __future__ import annotations

import base64
import io
import subprocess
import warnings
from collections import deque
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .claude import ask_json

MAX_FRAMES = 60  # cap per reel for the Claude request
FRAME_EDGE = 768  # long edge of frames sent to Claude, px (Haiku loses lines at 512)
IMAGE_EDGE = 768  # photo/carousel slides: Haiku at 768 px matched Sonnet at 1024 px on a 10-slide carousel
# A frame is "new" if more than CHANGED_PCT % of pixels of a 90x160 thumbnail changed by > PIXEL_DELTA.
# Sensitive enough to catch one short word appearing; mean-difference metrics miss that.
PIXEL_DELTA = 40
CHANGED_PCT = 0.3


# ---------- frames ----------


def extract_frames(video: Path, outdir: Path, interval: float) -> list[tuple[float, Path]]:
    """Sample a frame every `interval` s, drop frames that look the same as the last kept one."""
    outdir.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-i",
            str(video),
            "-vf",
            f"fps=1/{interval},scale=-2:'min(ih,1280)'",
            "-q:v",
            "2",
            str(outdir / "f_%05d.jpg"),
        ],
        check=True,
    )
    kept: list[tuple[float, Path]] = []
    last: np.ndarray | None = None
    for i, path in enumerate(sorted(outdir.glob("f_*.jpg"))):
        thumb = np.asarray(Image.open(path).convert("L").resize((90, 160)), dtype=np.float32)
        if last is None or (np.abs(thumb - last) > PIXEL_DELTA).mean() * 100 > CHANGED_PCT:
            kept.append((i * interval, path))
            last = thumb
    return kept


# ---------- Claude vision ----------

_SYSTEM = (
    "You transcribe the text that appears on screen in a short vertical video (an Instagram Reel, a TikTok or a YouTube Short). "
    "You receive frames sampled in chronological order."
)
_INSTRUCTIONS = """List every distinct piece of text shown in the video, verbatim.

- Order: by first appearance.
- Each distinct text once, even if it stays on screen across many frames.
- Text revealed word by word or in fragments: output each complete phrase once, not the fragments.
- Text that changes into a different statement (words added, replaced or crossed out, e.g. "THIS IS REST" becoming "THIS IS NOT REST"): output each version, in order. Do not treat it as a duplicate.
- Keep the structure: a heading and each list item are separate lines.
- Keep the original language, spelling, capitalization and punctuation. Do not translate, correct or add anything.
- Include legible text that is part of the scene (signs, screens, labels) only when it carries meaning.
- If part of a word is cut off or unreadable, write only what is legible.
- Label each line's kind:
  - "subtitle": burned-in captions that transcribe what the speaker says (they usually change in sync with \
the speech, often a few words at a time);
  - "text": everything else (titles, headings, lists, labels, call-to-action, any designed overlay).
- If there is no text at all, return an empty list."""

_IMAGE_SYSTEM = (
    "You transcribe the text in the images of an Instagram post: a single photo or the slides of a carousel, in order."
)
_IMAGE_INSTRUCTIONS = """List all text in the images, verbatim.

- Order: slide by slide; within a slide, in reading order.
- Keep the structure: a heading, each list item and each paragraph are separate lines. A sentence that only wraps \
onto the next line is one line.
- Skip what repeats on every slide without carrying meaning: the account handle, watermarks, page numbers, \
"swipe" arrows.
- Keep the original language, spelling, capitalization and punctuation. Do not translate, correct or add anything.
- Include legible text that is part of the photo (signs, screens, labels) only when it carries meaning.
- If part of a word is cut off or unreadable, write only what is legible.
- kind: always "text".
- If there is no text at all, return an empty list."""

_SCHEMA = {
    "type": "object",
    "properties": {
        "lines": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "kind": {"type": "string", "enum": ["text", "subtitle"]},
                },
                "required": ["text", "kind"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["lines"],
    "additionalProperties": False,
}


def _jpeg_b64(path: Path, edge: int) -> str:
    img = Image.open(path).convert("RGB")
    img.thumbnail((edge, edge))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=80)
    return base64.standard_b64encode(buf.getvalue()).decode()


_SUBTITLES_NOTE = """
For reference, here is the transcript of the speech (to help tell subtitles from other text):

<transcript>
{transcript}
</transcript>"""


def ocr_claude(
    frames: list[tuple[float, Path]],
    model: str,
    transcript: str | None = None,
    edge: int = FRAME_EDGE,
    max_frames: int = MAX_FRAMES,
    images: bool = False,
) -> list[str]:
    """Video frames (t = seconds) or, with images=True, the slides of a photo post (t unused)."""
    if not frames:
        return []
    if len(frames) > max_frames:  # spread the budget evenly over the whole video
        idx = np.linspace(0, len(frames) - 1, max_frames).round().astype(int)
        frames = [frames[i] for i in idx]

    content: list[dict[str, Any]] = []
    for n, (t, path) in enumerate(frames, 1):
        content.append({"type": "text", "text": f"Slide {n}" if images else f"Frame {n} at {t:.1f}s"})
        content.append(
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": _jpeg_b64(path, edge)}}
        )
    if images:
        system, instructions = _IMAGE_SYSTEM, _IMAGE_INSTRUCTIONS
    else:
        system = _SYSTEM
        instructions = _INSTRUCTIONS + (_SUBTITLES_NOTE.format(transcript=transcript) if transcript else "")
    content.append({"type": "text", "text": instructions})

    what = f"{len(frames)} images" if images else f"{len(frames)} frames"
    data = ask_json(model, system, content, _SCHEMA, label=f"on-screen text ({what})")
    # Subtitles duplicate the Transcript section, so drop them when we have speech.
    return [
        item["text"].strip()
        for item in data["lines"]
        if item["text"].strip() and not (transcript and item["kind"] == "subtitle")
    ]


# ---------- local EasyOCR fallback ----------

# EasyOCR can't mix Cyrillic and Latin-with-diacritics languages in one Reader.
_LANGS = {"ru": ["ru", "en"], "uk": ["uk", "en"], "pl": ["pl", "en"], "en": ["en"]}
_AUTO = (["ru", "en"], ["pl", "en"])  # unknown language: run both, keep the more confident per frame
_readers: dict[tuple[str, ...], Any] = {}


def _reader(langs: list[str]) -> Any:
    key = tuple(langs)
    if key not in _readers:
        try:
            import easyocr
        except ImportError:
            raise RuntimeError("local OCR needs the [local-ocr] extra: uv sync --extra local-ocr") from None
        warnings.filterwarnings("ignore", message=".*pin_memory.*")
        _readers[key] = easyocr.Reader(langs, gpu=True, verbose=False)  # CUDA or MPS if available
    return _readers[key]


def _read_frame(reader: Any, frame: Path, min_conf: float) -> tuple[list[str], float]:
    """OCR one frame. Returns (lines top-to-bottom, score) where score = sum(conf * len)."""
    boxes = []
    for bbox, text, conf in reader.readtext(str(frame), detail=1, paragraph=False):
        text = " ".join(text.split())
        if conf < min_conf or sum(ch.isalnum() for ch in text) < 3:
            continue
        ys = [p[1] for p in bbox]
        boxes.append((min(ys), max(ys), min(p[0] for p in bbox), text, conf))

    # Merge boxes sharing a visual row into one line, then read rows top-to-bottom, left-to-right.
    boxes.sort(key=lambda b: (b[0] + b[1]) / 2)
    rows: list[list[tuple]] = []
    for b in boxes:
        if rows:
            last = rows[-1][-1]
            if abs((b[0] + b[1]) / 2 - (last[0] + last[1]) / 2) < 0.5 * (last[1] - last[0]):
                rows[-1].append(b)
                continue
        rows.append([b])
    lines = [" ".join(b[3] for b in sorted(r, key=lambda b: b[2])) for r in rows]
    return lines, sum(b[4] * len(b[3]) for b in boxes)


def ocr_local(
    frames: list[tuple[float, Path]],
    lang: str | None,
    min_conf: float = 0.5,
    similarity: float = 85.0,
    window: int = 3,
) -> list[str]:
    readers = [_reader(_LANGS[lang])] if lang in _LANGS else [_reader(code) for code in _AUTO]
    from rapidfuzz import fuzz

    out: list[str] = []
    recent: deque[list[str]] = deque(maxlen=window)  # lines of the last few frames
    for _, frame in frames:
        lines, _ = max((_read_frame(r, frame, min_conf) for r in readers), key=lambda x: x[1])
        seen = [s.lower() for prev in recent for s in prev] + [s.lower() for s in out[-window * 3 :]]
        for line in lines:
            key = line.lower()
            # Same line as in a neighbouring frame, or a fragment of one -> drop.
            if any(
                fuzz.ratio(key, s) >= similarity or (len(key) <= len(s) and fuzz.partial_ratio(key, s) >= similarity)
                for s in seen
            ):
                continue
            # Text that grows word by word: replace the shorter recently emitted version.
            for j in range(len(out) - 1, max(len(out) - window * 3, 0) - 1, -1):
                prev = out[j].lower()
                if len(prev) < len(key) and fuzz.partial_ratio(prev, key) >= similarity:
                    del out[j]
            out.append(line)
            seen.append(key)
        recent.append(lines)
    return out
