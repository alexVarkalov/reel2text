"""Markdown output."""

from __future__ import annotations

from typing import Any

from .transcribe import Transcript


def render(
    url: str,
    info: dict[str, Any],
    transcript: Transcript,
    ocr_lines: list[str] | None,
    backend: str,
    ocr_engine: str,
    subtitles_omitted: bool = False,
    fixes: list[tuple[str, str]] | None = None,
    n_images: int = 0,
) -> str:
    """Markdown for a reel, or for a photo post when n_images > 0 (no Transcript section then)."""
    author = info.get("channel") or info.get("uploader_id") or info.get("uploader") or "unknown"
    d = info.get("upload_date") or ""
    date = f"{d[:4]}-{d[4:6]}-{d[6:]}" if len(d) == 8 else d
    meta = [f"- url: {url}", f"- author: {info.get('uploader') or author}", f"- date: {date}"]
    if n_images:
        meta += [
            f"- type: photo post, {n_images} image{'s' if n_images > 1 else ''}",
            f"- text on images: {ocr_engine}",
        ]
    else:
        meta += [
            f"- duration: {round(info.get('duration') or 0)} s",
            f"- language: {transcript.language or 'n/a'}",
            f"- transcribed with: {backend}",
            f"- on-screen text: {ocr_engine}",
        ]

    caption = (info.get("description") or "").strip() or "_No caption._"
    if transcript.has_speech:
        speech = transcript.text
        if fixes:
            speech += "\n\n_Corrected by Claude:_ " + "; ".join(f"“{a}” → “{b}”" for a, b in fixes)
    else:
        speech = f"_No speech detected_ (VAD found {transcript.speech_s:.1f} s of speech)."
    if ocr_lines is None:
        onscreen = "_OCR skipped._" if not n_images else "_Not extracted (the free tier reads no images)._"
    elif ocr_lines:
        onscreen = "\n".join(f"- {line}" for line in ocr_lines)
        if subtitles_omitted:
            onscreen = "_Burned-in subtitles that repeat the speech are omitted._\n\n" + onscreen
    else:
        onscreen = "_No text detected._"

    body = f"# @{author} — {info.get('id', '')}\n\n" + "\n".join(meta) + f"\n\n## Caption\n\n{caption}\n\n"
    if n_images:
        return body + f"## Text on images\n\n{onscreen}\n"
    return body + f"## Transcript\n\n{speech}\n\n## On-screen text\n\n{onscreen}\n"
