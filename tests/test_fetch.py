import pytest

from reel2text import fetch
from reel2text.fetch import shortcode


@pytest.mark.parametrize(
    "url",
    [
        "https://www.instagram.com/reel/CyiEi2VM0Ov/",
        "https://www.instagram.com/reels/CyiEi2VM0Ov",
        "https://instagram.com/p/CyiEi2VM0Ov/?img_index=1",
        "https://www.instagram.com/some.user/reel/CyiEi2VM0Ov/?igsh=abc",
        "https://www.instagram.com/tv/CyiEi2VM0Ov",
    ],
)
def test_shortcode(url):
    assert shortcode(url) == "CyiEi2VM0Ov"


@pytest.mark.parametrize("url", ["https://youtube.com/watch?v=x", "not a url", "https://www.instagram.com/someone/"])
def test_shortcode_rejects_other_links(url):
    with pytest.raises(ValueError):
        shortcode(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://www.tiktok.com/@patrox/video/6742501081818877190",
        "https://www.tiktok.com/@some.user_1/video/6742501081818877190?is_from_webapp=1&sender_device=pc",
    ],
)
def test_tiktok_id(url):
    assert shortcode(url) == "6742501081818877190"


def test_tiktok_photo_post_is_rejected():
    with pytest.raises(ValueError, match="photo posts"):
        shortcode("https://www.tiktok.com/@someone/photo/7300000000000000000")


def test_tiktok_short_link_is_resolved(monkeypatch):
    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def geturl(self):
            return "https://www.tiktok.com/@patrox/video/6742501081818877190?_r=1&u_code=x"

    calls = []
    monkeypatch.setattr(fetch.urllib.request, "urlopen", lambda req, timeout: calls.append(req.full_url) or Resp())
    fetch.resolve.cache_clear()
    assert shortcode("https://vm.tiktok.com/ZMabc123/") == "6742501081818877190"
    assert (
        fetch.resolve("https://www.tiktok.com/t/ZTxyz/") == "https://www.tiktok.com/@patrox/video/6742501081818877190"
    )
    assert len(calls) == 2
    assert fetch.resolve("https://www.instagram.com/reel/CyiEi2VM0Ov/").endswith("CyiEi2VM0Ov/")  # no network
    assert len(calls) == 2


def test_author_per_platform():
    ig = {"extractor_key": "Instagram", "channel": "jane.doe", "uploader": "Jane Doe"}
    tt = {"extractor_key": "TikTok", "uploader": "patrox", "channel": "patroX", "uploader_id": "18702747"}
    assert fetch.author(ig) == ("jane.doe", "Jane Doe")
    assert fetch.author(tt) == ("patrox", "patroX")
    assert fetch.platform("https://www.tiktok.com/@a/video/1") == "TikTok"


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/shorts/BGQWPY4IigY",
        "https://youtube.com/shorts/BGQWPY4IigY?si=abcDEF123",
        "https://m.youtube.com/shorts/BGQWPY4IigY",
    ],
)
def test_youtube_shorts_id(url):
    assert shortcode(url) == "yt_BGQWPY4IigY"


def test_youtube_author():
    yt = {"extractor_key": "Youtube", "uploader_id": "@AllieSchnackyArmstrong", "channel": "Allie Schnacky"}
    assert fetch.author(yt) == ("AllieSchnackyArmstrong", "Allie Schnacky")
    assert fetch.platform("https://www.youtube.com/shorts/BGQWPY4IigY") == "YouTube"
    assert fetch.resolve("https://youtube.com/shorts/BGQWPY4IigY?si=x") == "https://www.youtube.com/shorts/BGQWPY4IigY"


def test_profile_url():
    assert fetch.profile_url("jane.doe", "https://www.instagram.com/reel/X/") == "https://www.instagram.com/jane.doe/"
    assert fetch.profile_url("patrox", "https://www.tiktok.com/@patrox/video/1") == "https://www.tiktok.com/@patrox"
    assert fetch.profile_url("이랑이0221", "https://www.youtube.com/shorts/X") == (
        "https://www.youtube.com/@%EC%9D%B4%EB%9E%91%EC%9D%B40221"
    )
    assert fetch.profile_url("unknown", "https://www.instagram.com/reel/X/") is None
