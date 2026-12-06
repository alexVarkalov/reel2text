"""Copy-paste text and a standalone .md for people without Obsidian/Todoist."""

from __future__ import annotations

from typing import Any

from .fetch import platform
from .obsidian import labels
from .pipeline import ReelResult


def as_text(r: ReelResult, a: dict[str, Any] | None, full: bool, md: bool = False) -> str:
    """Summary (if analysed) + optionally the source texts. Plain text for messengers/notes, or Markdown."""
    t_tr, t_ocr, t_cap = labels((a or {}).get("language") or r.language)
    out: list[str] = []
    title = a["title"] if a else f"@{r.author} — {platform(r.url)}"
    out.append(f"# {title}" if md else title)
    if a:
        out.append(a["summary"])
        out.append("\n".join(("- " if md else "• ") + p for p in a["key_points"]))
        out.append("★" * a["score"] + "☆" * (5 - a["score"]) + f" {a['score_reason']}")
        if a.get("tasks"):  # instead of Todoist
            out.append(
                "\n".join(("- [ ] " if md else "☐ ") + f"{t['content']} — {t['description']}" for t in a["tasks"])
            )
    if full or not a:
        sources = []
        if r.has_speech and r.transcript:
            sources.append((t_tr, r.transcript))
        if r.ocr_lines:
            sources.append((t_ocr, "\n".join(r.ocr_lines)))
        if r.caption:
            sources.append((t_cap, r.caption))
        for head, body in sources:
            out.append((f"## {head}" if md else f"— {head} —") + "\n" + body.strip())
    out.append(f"[@{r.author} — {platform(r.url)}]({r.url})" if md else f"@{r.author}: {r.url}")
    return "\n\n".join(out) + "\n"
