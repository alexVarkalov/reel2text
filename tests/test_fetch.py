import pytest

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
