"""Download a reel with yt-dlp: anonymous first, browser cookies as fallback."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yt_dlp

_SHORTCODE_RE = re.compile(r"instagram\.com/(?:[\w.]+/)?(?:reels?|p|tv)/([A-Za-z0-9_-]+)")


def shortcode(url: str) -> str:
    """Extract the shortcode from an Instagram URL without touching the network."""
    m = _SHORTCODE_RE.search(url)
    if not m:
        raise ValueError(f"not an Instagram reel/post URL: {url}")
    return m.group(1)


class Fetcher:
    """Keeps the 'cookies needed' state across a batch so we don't retry anonymously every time."""

    def __init__(self, cookies_browser: str | None) -> None:
        self.cookies_browser = cookies_browser
        self.use_cookies = False

    def download(self, url: str, workdir: Path) -> tuple[dict[str, Any], Path]:
        """Download the video into workdir. Returns (metadata, video path)."""
        if not self.use_cookies:
            try:
                return _download(url, workdir, None)
            except yt_dlp.utils.DownloadError as e:
                if "No video formats found" in str(e):  # photo / photo carousel: cookies won't help
                    raise RuntimeError("post has no video (photo or photo carousel)") from None
                if not self.cookies_browser:
                    raise RuntimeError(
                        f"{_short(e)} (anonymous access failed; try --cookies-from-browser)"
                    ) from None
                print(f"  anonymous access failed, retrying with {self.cookies_browser} cookies")
                self.use_cookies = True
        try:
            return _download(url, workdir, self.cookies_browser)
        except yt_dlp.utils.DownloadError as e:
            if "No video formats found" in str(e):
                raise RuntimeError("post has no video (photo or photo carousel)") from None
            raise RuntimeError(_short(e)) from None


def _download(url: str, workdir: Path, cookies_browser: str | None) -> tuple[dict[str, Any], Path]:
    opts: dict[str, Any] = {
        "format": "bestvideo*+bestaudio/best",
        "merge_output_format": "mp4",
        "outtmpl": str(workdir / "%(id)s.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
    }
    if cookies_browser:
        opts["cookiesfrombrowser"] = (cookies_browser,)
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)

    entry = info
    if info.get("_type") == "playlist":  # carousel post: take the first video item
        entries = [e for e in info.get("entries") or [] if e and e.get("requested_downloads")]
        if not entries:
            raise RuntimeError("post contains no video")
        entry = entries[0]
        entry.setdefault("description", info.get("description"))
    downloads = entry.get("requested_downloads") or []
    if not downloads:
        raise RuntimeError("yt-dlp returned no downloaded file")
    return entry, Path(downloads[0]["filepath"])


def _short(e: Exception) -> str:
    msg = str(e).replace("ERROR: ", "").strip()
    return msg.splitlines()[0][:300] if msg else type(e).__name__
