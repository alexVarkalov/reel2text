import numpy as np
import pytest

from reel2text import analyze, ocr, transcribe
from reel2text.pipeline import TIERS, ReelResult, Settings, estimate_cost

from .conftest import ANALYSIS, make_reel


def test_cost_grows_with_tier_and_duration():
    costs = [estimate_cost(t, 60, analysis=True) for t in ("free", "cheap", "standard", "best")]
    assert costs[0] == 0 and costs == sorted(costs)
    assert estimate_cost("cheap", 10) < estimate_cost("cheap", 60)
    assert estimate_cost("cheap", 10_000) == estimate_cost("cheap", 1_000)  # frame cap
    assert estimate_cost("cheap", None) == estimate_cost("cheap", 60)
    assert estimate_cost("standard", 60, analysis=True) > estimate_cost("standard", 60)


def test_settings_from_tier():
    s = Settings.from_tier("cheap", out="x", lang="ru", ocr_model=None)
    assert s.ocr_model == "claude-haiku-5-5" and s.frame_edge == 768 and s.lang == "ru" and not s.llm_fix
    assert Settings.from_tier("best", out="x").frame_edge == 512
    assert Settings.from_tier("free", out="x").ocr == "none"
    assert set(TIERS["free"]) == set(TIERS["best"])


def test_reel_result_roundtrip(tmp_path):
    r = make_reel(fixes=[("Clod", "Claude")])
    r.save(tmp_path)
    assert ReelResult.load(tmp_path, r.code) == r
    assert ReelResult.load(tmp_path, "missing") is None


class _FakeBackend:
    name, model = "fake", "fake"

    def __init__(self):
        self.calls = 0

    def run(self, audio, lang):
        self.calls += 1
        return "text", "en"


def test_silence_is_no_speech_and_skips_whisper():
    b = _FakeBackend()
    tr = transcribe.transcribe(b, np.zeros(transcribe.SR * 5, dtype=np.float32), None)
    assert not tr.has_speech and b.calls == 0
    assert transcribe.transcribe(b, None, None).speech_s == 0.0


def test_llm_fix_applies_only_unambiguous_changes(monkeypatch):
    changes = [
        {"from": "Clod", "to": "Claude"},
        {"from": "the", "to": "THE"},
        {"from": "absent", "to": "x"},
        {"from": "same", "to": "same"},
    ]
    monkeypatch.setattr("reel2text.claude.ask_json", lambda *a, **k: {"changes": changes})
    tr = transcribe.Transcript("I asked Clod about the plan and the same thing.", "en", 5.0)
    applied = transcribe.llm_fix(tr, "m", "a", "", None)
    assert applied == [("Clod", "Claude")]
    assert tr.text == "I asked Claude about the plan and the same thing."


def test_ocr_drops_subtitles_only_with_transcript(monkeypatch, tmp_path):
    from PIL import Image

    frame = tmp_path / "f.jpg"
    Image.new("RGB", (720, 1280), "white").save(frame)
    lines = {
        "lines": [
            {"text": " Title ", "kind": "text"},
            {"text": "said words", "kind": "subtitle"},
            {"text": " ", "kind": "text"},
        ]
    }
    sent = {}

    def fake(model, system, content, schema, label):
        sent["images"] = sum(c["type"] == "image" for c in content)
        return lines

    monkeypatch.setattr(ocr, "ask_json", fake)
    assert ocr.ocr_claude([(0.0, frame)], "m", transcript="said words") == ["Title"]
    assert ocr.ocr_claude([(0.0, frame)], "m") == ["Title", "said words"]
    ocr.ocr_claude([(float(i), frame) for i in range(100)], "m", max_frames=7)
    assert sent["images"] == 7
    assert ocr.ocr_claude([], "m") == []


def test_analyze_limits_and_schema(monkeypatch):
    seen = {}

    def fake(model, system, content, schema, label):
        seen["schema"], seen["text"] = schema, content[0]["text"]
        return {**ANALYSIS, "hubs": ["00 Work", "00 Work", "00 A", "00 B", "00 C"], "tasks": [ANALYSIS["tasks"][0]] * 5}

    monkeypatch.setattr(analyze, "ask_json", fake)
    a = analyze.analyze(make_reel(), "m", ["00 Work", "00 A", "00 B", "00 C"], ["Inbox", "Work § Next"])
    assert a["hubs"] == ["00 Work", "00 A", "00 B"] and len(a["tasks"]) == 3 and a["model"] == "m"
    task = seen["schema"]["properties"]["tasks"]["items"]["properties"]
    assert task["destination"]["enum"] == ["Inbox", "Work § Next"]
    assert "<todoist_destinations>" in seen["text"] and "Hello world" in seen["text"]
    assert analyze.note_body(ANALYSIS).endswith("★★★★☆ Useful.")


@pytest.mark.skipif(__import__("shutil").which("ffmpeg") is None, reason="needs ffmpeg")
def test_extract_frames_drops_duplicates(tmp_path):
    import subprocess

    video = tmp_path / "v.mp4"
    # 2 s red, then 2 s blue -> two distinct frames out of ~4 samples
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=red:s=180x320:d=2",
            "-f",
            "lavfi",
            "-i",
            "color=blue:s=180x320:d=2",
            "-filter_complex",
            "[0][1]concat=n=2:v=1",
            str(video),
        ],
        check=True,
    )
    frames = ocr.extract_frames(video, tmp_path / "frames", 1.0)
    assert len(frames) == 2 and frames[0][0] == 0.0
