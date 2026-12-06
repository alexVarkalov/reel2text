"""Photo posts (single photo or carousel): download, OCR, Markdown, cost. No network: yt-dlp is faked."""

import io

import pytest
import yt_dlp
from PIL import Image

from reel2text import analyze, fetch, ocr, pipeline, transcribe
from reel2text.pipeline import Settings, estimate_cost

from .conftest import ANALYSIS, make_reel


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (40, 50), "white").save(buf, format="JPEG")
    return buf.getvalue()


CAROUSEL = {
    "_type": "playlist",
    "id": "POSTCODE1",
    "description": "Carousel caption",
    "entries": [
        {
            "id": f"item{i}",
            "channel": "author",
            "uploader": "The Author",
            "upload_date": "20240721",
            "formats": [],
            "thumbnails": [{"url": f"https://cdn/{i}/small.jpg"}, {"url": f"https://cdn/{i}/big.jpg"}],
        }
        for i in range(3)
    ],
}


class FakeYDL:
    """Stands in for yt_dlp.YoutubeDL: video download fails like on a photo post, metadata returns CAROUSEL."""

    info = CAROUSEL
    fetched: list[str] = []

    def __init__(self, opts):
        self.opts = opts

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def extract_info(self, url, download):
        if download:
            raise yt_dlp.utils.DownloadError("ERROR: [Instagram] item0: No video formats found!")
        assert self.opts.get("ignore_no_formats_error")
        return self.info

    def urlopen(self, url):
        FakeYDL.fetched.append(url)
        return io.BytesIO(_jpeg())


@pytest.fixture
def fake_ydl(monkeypatch):
    FakeYDL.fetched = []
    FakeYDL.info = CAROUSEL
    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
    return FakeYDL


def test_photo_post_downloads_best_image_of_every_slide(fake_ydl, tmp_path):
    meta, media = fetch.Fetcher(None).download("https://www.instagram.com/p/POSTCODE1/", tmp_path)
    assert [p.name for p in media] == ["img_01.jpg", "img_02.jpg", "img_03.jpg"]
    assert all(p.stat().st_size > 0 for p in media)
    assert fake_ydl.fetched == [f"https://cdn/{i}/big.jpg" for i in range(3)]
    assert meta["id"] == "POSTCODE1" and meta["description"] == "Carousel caption" and meta["channel"] == "author"


def test_single_photo_and_explicit_sizes(fake_ydl, tmp_path):
    fake_ydl.info = {
        "id": "ONE",
        "channel": "a",
        "formats": [],
        "thumbnails": [
            {"url": "https://cdn/large", "width": 1080, "height": 1350},
            {"url": "https://cdn/tiny", "width": 150, "height": 150},
        ],
    }
    meta, media = fetch.Fetcher(None).download("https://www.instagram.com/p/ONE/", tmp_path)
    assert len(media) == 1 and fake_ydl.fetched == ["https://cdn/large"] and meta["id"] == "ONE"


def test_probe_counts_images_and_treats_mixed_carousel_as_video(fake_ydl):
    assert pipeline.probe("https://www.instagram.com/p/POSTCODE1/")["n_images"] == 3
    mixed = {**CAROUSEL, "entries": [*CAROUSEL["entries"], {"id": "v", "formats": [{"url": "x"}]}]}
    fake_ydl.info = mixed
    assert pipeline.probe("https://www.instagram.com/p/POSTCODE1/")["n_images"] == 0


def test_photo_post_is_cheaper_and_skips_transcript_fix():
    for tier in ("cheap", "standard", "best"):
        assert 0 < estimate_cost(tier, None, n_images=10) < estimate_cost(tier, 60)
    assert estimate_cost("free", None, n_images=10) == 0
    # standard = cheap OCR + Opus fix for video; photo posts have no speech to fix
    assert estimate_cost("standard", None, n_images=5) == estimate_cost("cheap", None, n_images=5)
    assert estimate_cost("cheap", None, n_images=10) > estimate_cost("cheap", None, n_images=2)


def test_process_photo_post_end_to_end(fake_ydl, tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "_backend", None)
    monkeypatch.setattr(transcribe, "make_backend", lambda *a: pytest.fail("Whisper must not load for photos"))
    seen = {}

    def fake_ocr(slides, model, transcript=None, edge=0, images=False):
        seen.update(n=len(slides), edge=edge, images=images)
        return ["Slide one title", "Point"]

    monkeypatch.setattr(ocr, "ocr_claude", fake_ocr)
    s = Settings.from_tier("cheap", out=tmp_path / "out")
    r = pipeline.process_reel("https://www.instagram.com/p/POSTCODE1/", s, fetch.Fetcher(None), on_step=lambda m: None)

    assert seen == {"n": 3, "edge": ocr.IMAGE_EDGE, "images": True}
    assert r.n_images == 3 and not r.has_speech and r.ocr_lines == ["Slide one title", "Point"]
    assert r.author == "author" and r.upload_date == "2024-07-21" and r.backend == "-"
    md = (tmp_path / "out" / "POSTCODE1.md").read_text(encoding="utf-8")
    assert "- type: photo post, 3 images" in md and "## Text on images\n\n- Slide one title" in md
    assert "## Transcript" not in md and "Carousel caption" in md
    assert pipeline.ReelResult.load(tmp_path / "out", "POSTCODE1").n_images == 3


def test_free_tier_photo_post_has_caption_only(fake_ydl, tmp_path, monkeypatch):
    monkeypatch.setattr(ocr, "ocr_claude", lambda *a, **k: pytest.fail("no Claude on free"))
    s = Settings.from_tier("free", out=tmp_path)
    r = pipeline.process_reel("https://www.instagram.com/p/POSTCODE1/", s, fetch.Fetcher(None), on_step=lambda m: None)
    assert r.ocr_lines is None and r.cost_usd == 0
    assert "free tier reads no images" in (tmp_path / "POSTCODE1.md").read_text(encoding="utf-8")


def test_image_prompt_and_analysis_mention_photo_post(monkeypatch, tmp_path):
    Image.new("RGB", (40, 50), "white").save(tmp_path / "a.jpg")
    sent = {}

    def fake(model, system, content, schema, label):
        sent.setdefault("calls", []).append((system, content))
        return {"lines": [{"text": "x", "kind": "text"}]} if "lines" in schema["properties"] else ANALYSIS

    monkeypatch.setattr(ocr, "ask_json", fake)
    ocr.ocr_claude([(0.0, tmp_path / "a.jpg")], "m", images=True)
    system, content = sent["calls"][0]
    assert "carousel" in system and content[0]["text"] == "Slide 1"

    monkeypatch.setattr(analyze, "ask_json", fake)
    analyze.analyze(make_reel(n_images=4, has_speech=False, transcript=""), "m", [], None)
    text = sent["calls"][1][1][0]["text"]
    assert "<post_type>photo post, 4 image(s)" in text and "<transcript>" not in text
