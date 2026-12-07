"""Obsidian: hub list from the vault, note in the vault's Video-template format, safe write."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from .fetch import platform, profile_url
from .pipeline import ReelResult

_SKIP_DIRS = {".trash", ".obsidian", "Templates"}

_LABELS = {  # callout titles in the reel's language
    "ru": ("Транскрипт", "Текст на экране", "Подпись автора"),
    "uk": ("Транскрипт", "Текст на екрані", "Підпис автора"),
    "pl": ("Transkrypcja", "Tekst na ekranie", "Opis autora"),
}
_EN = ("Transcript", "On-screen text", "Caption")


def labels(language: str | None) -> tuple[str, str, str]:
    return _LABELS.get((language or "")[:2], _EN)


def hubs(vault: Path, video_hub: str) -> list[str]:
    """Names of hub notes ("00 Something"), excluding the video hub that is always linked."""
    names = {p.stem for p in vault.rglob("00 *.md") if not _SKIP_DIRS.intersection(p.relative_to(vault).parts)}
    names.discard(video_hub)
    return sorted(names, key=str.lower)


def _callout(title: str, text: str) -> str:
    body = "\n".join(f"> {line}" if line else ">" for line in text.strip().splitlines())
    return f"> [!quote]- {title}\n{body}"


def build_note(r: ReelResult, title: str, body: str, hub_links: list[str], video_hub: str, language: str | None) -> str:
    t_tr, t_ocr, t_cap = labels(language)
    sources = []
    if r.has_speech and r.transcript:
        sources.append(_callout(t_tr, r.transcript))
    if r.ocr_lines:
        sources.append(_callout(t_ocr, "\n".join(r.ocr_lines)))
    if r.caption:
        sources.append(_callout(t_cap, r.caption))
    links = "\n".join(f"- [[{h}]]" for h in [video_hub, *hub_links])
    external = f"- [@{r.author} — {platform(r.url)}]({r.url})\n"
    if profile := profile_url(r.author, r.url):
        who = f"@{r.author}" if r.author_name in ("", r.author) else f"{r.author_name} (@{r.author})"
        external += f"- [{who}]({profile})\n"
    return (
        f"{datetime.now():%Y%m%d%H%M}\n\n---\n# {title}\n\n{body.strip()}\n\n"
        + "\n\n".join(sources)
        + f"\n\n---\n# Zero-Links\n{links}\n---\n# Links\n- .\n---\n# External Links\n{external}"
    )


def save_note(vault: Path, folder: str, title: str, content: str) -> Path:
    name = re.sub(r'[\\/*?"<>|#^\[\]]', "", title.replace(":", " -")).strip().strip(".") or "Reel"
    target_dir = (vault / folder).resolve()
    if not target_dir.is_relative_to(vault.resolve()):
        raise ValueError("note folder must be inside the vault")
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / f"{name[:120]}.md"
    if path.exists():
        raise FileExistsError(f"a note named “{path.name}” already exists in {folder}/")
    path.write_text(content, encoding="utf-8")
    return path
