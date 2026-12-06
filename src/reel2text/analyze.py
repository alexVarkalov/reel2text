"""Claude analysis of an extracted reel: summary, score, note title, matching hubs, Todoist tasks."""

from __future__ import annotations

from typing import Any

from .claude import ask_json
from .pipeline import ReelResult

_SYSTEM = (
    "You turn the extracted text of an Instagram post (a Reel or a photo post) a TikTok video or a YouTube Short into a note for a personal knowledge base "
    "and, when the content warrants it, into concrete to-do items."
)

_INSTRUCTIONS = """Write title, summary, key points and tasks in the main language of the reel: the language of \
the speech, or of the on-screen text and caption if there is no speech.

- title: short and specific, like a note title in a personal knowledge base; no clickbait, no "#", brackets or quotes.
- summary: 2-3 sentences on what the reel says.
- key_points: 3-7 concrete points faithful to the content. Do not add facts that are not in the reel.
- score: how useful the content is, 1-5. 1 = fluff or pure advertising, 3 = a few useful ideas, \
5 = dense, actionable and well-founded. score_reason: one sentence.
- hubs: 1-3 topic hubs from the allowed list that fit the reel best.
- tasks: only if the reel suggests something concrete the viewer could do: try a specific technique, read or watch \
a specific thing, set something up. Usually 0-2, never more than 3. Generic advice ("rest more") is not a task. \
content: a short imperative. description: one sentence on what exactly to do or why.{todoist}"""

_TODOIST_RULES = """ destination: the project or section from the allowed list that fits the task's topic best; \
if nothing fits, the Inbox. due_string: empty unless the content implies a time (Todoist natural language, \
in the task's language)."""


def _schema(hubs: list[str], destinations: list[str] | None) -> dict[str, Any]:
    task_props: dict[str, Any] = {"content": {"type": "string"}, "description": {"type": "string"}}
    if destinations:
        task_props["destination"] = {"type": "string", "enum": destinations}
        task_props["due_string"] = {"type": "string"}
    return {
        "type": "object",
        "properties": {
            "language": {"type": "string", "description": "ISO 639-1 code of the language you wrote in"},
            "title": {"type": "string"},
            "summary": {"type": "string"},
            "key_points": {"type": "array", "items": {"type": "string"}},
            "score": {"type": "integer", "enum": [1, 2, 3, 4, 5]},
            "score_reason": {"type": "string"},
            "hubs": {"type": "array", "items": {"type": "string", "enum": hubs} if hubs else {"type": "string"}},
            "tasks": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": task_props,
                    "required": list(task_props),
                    "additionalProperties": False,
                },
            },
        },
        "required": ["language", "title", "summary", "key_points", "score", "score_reason", "hubs", "tasks"],
        "additionalProperties": False,
    }


def analyze(r: ReelResult, model: str, hubs: list[str], destinations: list[str] | None) -> dict[str, Any]:
    parts = [f"<author>{r.author_name} (@{r.author})</author>"]
    if r.caption:
        parts.append(f"<caption>\n{r.caption}\n</caption>")
    if r.n_images:
        parts.append(f"<post_type>photo post, {r.n_images} image(s), no audio</post_type>")
    else:
        parts.append(
            f"<transcript>\n{r.transcript}\n</transcript>" if r.has_speech else "<transcript>(no speech)</transcript>"
        )
    if r.ocr_lines:
        parts.append("<on_screen_text>\n" + "\n".join(r.ocr_lines) + "\n</on_screen_text>")
    if hubs:
        parts.append("<allowed_hubs>\n" + "\n".join(hubs) + "\n</allowed_hubs>")
    if destinations:
        parts.append("<todoist_destinations>\n" + "\n".join(destinations) + "\n</todoist_destinations>")
    parts.append(_INSTRUCTIONS.format(todoist=_TODOIST_RULES if destinations else ""))

    data = ask_json(
        model, _SYSTEM, [{"type": "text", "text": "\n\n".join(parts)}], _schema(hubs, destinations), label="analysis"
    )
    data["tasks"] = data["tasks"][:3]
    data["hubs"] = list(dict.fromkeys(data["hubs"]))[:3]
    data["model"] = model
    return data


def note_body(a: dict[str, Any]) -> str:
    """Initial editable note body from an analysis."""
    stars = "★" * a["score"] + "☆" * (5 - a["score"])
    points = "\n".join(f"- {p}" for p in a["key_points"])
    return f"{a['summary']}\n\n{points}\n\n{stars} {a['score_reason']}"
