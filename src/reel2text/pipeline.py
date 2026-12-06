"""One reel end to end, shared by the CLI and the web UI: fetch -> transcribe -> on-screen text -> fix -> save."""

from __future__ import annotations

import json
import math
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yt_dlp

from . import claude, fetch, ocr, transcribe
from .render import render

# Cost presets. Claude analysis (summary/score/note/tasks) is used by the web UI only.
TIERS: dict[str, dict[str, Any]] = {
    "free": dict(
        ocr="none",
        llm_fix=False,
        ocr_model=None,
        fix_model=None,
        analysis_model=None,
        desc="caption + transcript only, no Claude",
    ),
    "cheap": dict(
        ocr="claude",
        llm_fix=False,
        ocr_model="claude-haiku-5-5",
        fix_model=None,
        analysis_model="claude-haiku-5-5",
        desc="+ on-screen text (Claude Haiku)",
    ),
    "standard": dict(
        ocr="claude",
        llm_fix=True,
        ocr_model="claude-haiku-5-5",
        fix_model="claude-opus-5-5",
        analysis_model="claude-sonnet-5-5",
        desc="+ Claude Opus fixes names/terms in the transcript",
    ),
    "best": dict(
        ocr="claude",
        llm_fix=True,
        ocr_model="claude-sonnet-5-5",
        fix_model="claude-opus-5-5",
        analysis_model="claude-opus-5-5",
        desc="on-screen text via Claude Sonnet, most stable",
    ),
}
DEFAULT_TIER = "standard"


@dataclass
class Settings:
    out: Path
    ocr: str = "claude"
    llm_fix: bool = True
    ocr_model: str = "claude-haiku-5-5"
    fix_model: str = "claude-opus-5-5"
    ocr_interval: float = 1.0
    ocr_min_conf: float = 0.5
    lang: str | None = None
    backend: str = "auto"
    model: str | None = None
    device: str = "auto"
    keep_media: bool = False

    @property
    def frame_edge(self) -> int:
        return 768 if "haiku" in self.ocr_model else 512  # Haiku drops lines on smaller frames

    @classmethod
    def from_tier(cls, tier: str, **overrides: Any) -> Settings:
        t = TIERS[tier]
        base = {k: t[k] for k in ("ocr", "llm_fix", "ocr_model", "fix_model") if t[k] is not None}
        base.update({k: v for k, v in overrides.items() if v is not None})
        return cls(**base)


# ---------- cost estimate ----------


def estimate_cost(tier: str, duration: float | None, interval: float = 1.0, analysis: bool = False) -> float:
    """Upper-bound-ish USD estimate for one reel. Without a duration, assume a 60 s reel."""
    t = TIERS[tier]
    frames = min(ocr.MAX_FRAMES, math.ceil((duration or 60) / interval) + 1)
    cost = 0.0
    if t["ocr"] == "claude":
        per_frame = 490 if "haiku" in t["ocr_model"] else 250  # measured tokens per frame at 768 / 512 px
        cost += _price(t["ocr_model"], frames * per_frame + 1000, 1500)
    if t["llm_fix"]:
        cost += _price(t["fix_model"], 1500, 800)
    if analysis and t["analysis_model"]:
        cost += _price(t["analysis_model"], 4000, 2500)
    return cost


def _price(model: str, tokens_in: int, tokens_out: int) -> float:
    p_in, p_out = claude.PRICES.get(model, (0.0, 0.0))
    return (tokens_in * p_in + tokens_out * p_out) / 1e6


def probe(url: str, cookies_browser: str | None = None) -> dict[str, Any]:
    """Metadata without downloading: author, duration, caption."""
    opts: dict[str, Any] = {"quiet": True, "no_warnings": True, "noplaylist": True}
    if cookies_browser:
        opts["cookiesfrombrowser"] = (cookies_browser,)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except yt_dlp.utils.DownloadError as e:
        if "No video formats found" in str(e):
            raise RuntimeError("post has no video (photo or photo carousel)") from None
        raise RuntimeError(fetch._short(e)) from None
    if info.get("_type") == "playlist":
        entries = [e for e in info.get("entries") or [] if e]
        info = {**(entries[0] if entries else {}), "description": info.get("description")}
    return info


# ---------- processing ----------


@dataclass
class ReelResult:
    url: str
    code: str
    author: str  # @handle
    author_name: str
    upload_date: str  # YYYY-MM-DD
    duration: float
    caption: str
    transcript: str
    language: str | None
    has_speech: bool
    speech_s: float
    fixes: list[tuple[str, str]]
    ocr_lines: list[str] | None
    ocr_engine: str
    backend: str
    cost_usd: float
    md_path: str
    analysis: dict[str, Any] | None = None
    exports: dict[str, Any] = field(default_factory=dict)  # obsidian path, todoist task ids

    def save(self, out: Path) -> None:
        (out / f"{self.code}.json").write_text(json.dumps(asdict(self), ensure_ascii=False, indent=1), "utf-8")

    @classmethod
    def load(cls, out: Path, code: str) -> ReelResult | None:
        p = out / f"{code}.json"
        if not p.exists():
            return None
        data = json.loads(p.read_text("utf-8"))
        data["fixes"] = [tuple(f) for f in data.get("fixes", [])]
        return cls(**data)


_backend: transcribe.Backend | None = None  # Whisper model, loaded once per process


def process_reel(url: str, s: Settings, fetcher: fetch.Fetcher, on_step: Callable[[str], None] = print) -> ReelResult:
    global _backend
    code = fetch.shortcode(url)
    spent_before = claude.spent_usd
    s.out.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="reel2text-") as tmp:
        work = Path(tmp)
        on_step("downloading")
        info, video = fetcher.download(url, work)

        if _backend is None:
            on_step("loading Whisper model")
            _backend = transcribe.make_backend(s.backend, s.model, s.device)
        on_step(f"transcribing ({_backend.name}: {_backend.model})")
        audio = transcribe.load_audio(video)
        if not info.get("duration") and audio is not None:
            info["duration"] = audio.size / transcribe.SR
        tr = transcribe.transcribe(_backend, audio, s.lang)

        ocr_lines = None
        if s.ocr != "none":
            frames = ocr.extract_frames(video, work / "frames", s.ocr_interval)
            on_step(f"reading on-screen text ({s.ocr}, {len(frames)} distinct frames)")
            if s.ocr == "claude":
                ocr_lines = ocr.ocr_claude(frames, s.ocr_model, tr.text or None, edge=s.frame_edge)
            else:
                ocr_lang = s.lang or (tr.language if tr.has_speech else None)
                ocr_lines = ocr.ocr_local(frames, ocr_lang, min_conf=s.ocr_min_conf)

        author = info.get("channel") or info.get("uploader_id") or info.get("uploader") or "unknown"
        author_name = info.get("uploader") or author
        fixes: list[tuple[str, str]] = []
        if s.llm_fix and tr.has_speech:
            on_step("fixing names and terms in the transcript")
            fixes = transcribe.llm_fix(
                tr,
                s.fix_model,
                author=f"{author_name} (@{author})",
                caption=info.get("description") or "",
                onscreen=ocr_lines,
            )

        ocr_engine = {"claude": s.ocr_model, "local": "easyocr", "none": "-"}[s.ocr]
        backend_name = f"{_backend.name} / {_backend.model}"
        md_path = s.out / f"{code}.md"
        md_path.write_text(
            render(
                url,
                info,
                tr,
                ocr_lines,
                backend_name,
                ocr_engine,
                subtitles_omitted=s.ocr == "claude" and tr.has_speech,
                fixes=fixes,
            ),
            encoding="utf-8",
        )
        if s.keep_media:
            shutil.copy2(video, s.out / f"{code}{video.suffix}")

    d = info.get("upload_date") or ""
    result = ReelResult(
        url=url,
        code=code,
        author=author,
        author_name=author_name,
        upload_date=f"{d[:4]}-{d[4:6]}-{d[6:]}" if len(d) == 8 else d,
        duration=float(info.get("duration") or 0),
        caption=(info.get("description") or "").strip(),
        transcript=tr.text,
        language=tr.language,
        has_speech=tr.has_speech,
        speech_s=tr.speech_s,
        fixes=fixes,
        ocr_lines=ocr_lines,
        ocr_engine=ocr_engine,
        backend=backend_name,
        cost_usd=round(claude.spent_usd - spent_before, 4),
        md_path=str(md_path),
    )
    result.save(s.out)
    return result
