"""Shared fixtures. Nothing here touches the network, Claude or a Whisper model."""

from __future__ import annotations

from pathlib import Path

import pytest

from reel2text import config
from reel2text.pipeline import ReelResult


@pytest.fixture
def cfg_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point reel2text at a throwaway config.toml (and session key) in tmp_path."""
    path = tmp_path / "config.toml"
    monkeypatch.setattr(config, "CONFIG_PATH", path)
    monkeypatch.setattr(config, "SECRET_PATH", tmp_path / "session.key")
    monkeypatch.delenv("TODOIST_API_TOKEN", raising=False)
    return path


def make_reel(**overrides) -> ReelResult:
    data = dict(
        url="https://www.instagram.com/p/ABCDE12345/",
        code="ABCDE12345",
        author="someone",
        author_name="Some One",
        upload_date="2024-01-02",
        duration=42.0,
        caption="Caption text #tag",
        transcript="Hello world, this is a test.",
        language="en",
        has_speech=True,
        speech_s=30.0,
        fixes=[],
        ocr_lines=["TITLE", "Point one"],
        ocr_engine="claude-haiku-5-5",
        backend="mlx / turbo",
        cost_usd=0.01,
        md_path="/x/ABCDE12345.md",
    )
    data.update(overrides)
    return ReelResult(**data)


ANALYSIS = {
    "language": "en",
    "title": "Test title",
    "summary": "Short summary.",
    "key_points": ["One", "Two"],
    "score": 4,
    "score_reason": "Useful.",
    "hubs": ["00 Work"],
    "tasks": [{"content": "Try it", "description": "Do the thing once."}],
    "model": "claude-haiku-5-5",
}
