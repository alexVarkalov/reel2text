"""Download a reel / TikTok / YouTube Short (video) or a photo post (images) with yt-dlp: anonymous first, browser cookies as fallback."""

from __future__ import annotations

import re
import urllib.parse
import urllib.request
from functools import lru_cache
from pathlib import Path
from typing import Any

import yt_dlp

MAX_IMAGES = 20  # Instagram carousels have at most 20 slides
_SHORTCODE_RE = re.compile(r"instagram\.com/(?:[\w.]+/)?(?:reels?|p|tv)/([A-Za-z0-9_-]+)")
_TIKTOK_RE = re.compile(r"tiktok\.com/(?:@[\w.-]*/)?(video|photo)/(\d+)")
_SHORTS_RE = re.compile(r"youtube\.com/shorts/([A-Za-z0-9_-]{11})")
_TIKTOK_SHORT_RE = re.compile(r"^https?://(?:(?:vm|vt)\.tiktok\.com|(?:www\.|m\.)?tiktok\.com/t)/\w+")


def shortcode(url: str) -> str:
    """The post's id: an Instagram shortcode, a TikTok video id or yt_<id> for a YouTube Short (the prefix keeps it
    apart from Instagram's 11-character shortcodes). Only TikTok short links touch the network."""
    url = resolve(url)
    if m := _SHORTCODE_RE.search(url):
        return m.group(1)
    if m := _TIKTOK_RE.search(url):
        if m.group(1) == "photo":
            raise ValueError("TikTok photo posts are not supported")
        return m.group(2)
    if m := _SHORTS_RE.search(url):
        return f"yt_{m.group(1)}"
    raise ValueError(f"not an Instagram, TikTok or YouTube Shorts URL: {url}")


@lru_cache(maxsize=256)
def resolve(url: str) -> str:
    """Expand a TikTok short link (vm.tiktok.com/..., tiktok.com/t/...) to the full post URL, drop the share
    tracking from a YouTube Shorts link; other URLs as they are."""
    url = url.strip()
    if m := _SHORTS_RE.search(url):
        return f"https://www.youtube.com/shorts/{m.group(1)}"
    if not _TIKTOK_SHORT_RE.match(url):
        return url
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            final = resp.geturl()
    except Exception as e:  # noqa: BLE001 - network errors come in several types
        raise ValueError(f"could not open the TikTok short link: {e}") from None
    return final.split("?")[0]


def codes_in(text: str) -> set[str]:
    """Ids (as shortcode() returns them) of every post linked in a text. Offline: short links aren't expanded."""
    codes = {m.group(1) for m in _SHORTCODE_RE.finditer(text)}
    codes |= {m.group(2) for m in _TIKTOK_RE.finditer(text)}
    codes |= {f"yt_{m.group(1)}" for m in _SHORTS_RE.finditer(text)}
    return codes


def platform(url: str) -> str:
    if "tiktok.com" in url:
        return "TikTok"
    if "youtube.com" in url:
        return "YouTube"
    return "Instagram"


_PROFILE_URLS = {
    "Instagram": "https://www.instagram.com/{}/",
    "TikTok": "https://www.tiktok.com/@{}",
    "YouTube": "https://www.youtube.com/@{}",
}


def profile_url(handle: str, post_url: str) -> str | None:
    """Link to the author's profile on the post's platform, or None when the handle is unknown."""
    if not handle or handle == "unknown":
        return None
    return _PROFILE_URLS[platform(post_url)].format(urllib.parse.quote(handle, safe="._-"))


def author(info: dict[str, Any]) -> tuple[str, str]:
    """(handle without @, display name). Instagram puts the handle in `channel`, TikTok in `uploader`,
    YouTube in `uploader_id` (as @handle)."""
    extractor = str(info.get("extractor_key") or info.get("extractor") or "").lower()
    if extractor.startswith("youtube"):
        handle = (info.get("uploader_id") or "").lstrip("@") or info.get("channel") or info.get("uploader") or "unknown"
        return handle, info.get("channel") or info.get("uploader") or handle
    if extractor.startswith("tiktok"):
        handle = info.get("uploader") or info.get("uploader_id") or "unknown"
        return handle, info.get("channel") or handle
    handle = info.get("channel") or info.get("uploader_id") or info.get("uploader") or "unknown"
    return handle, info.get("uploader") or handle


class Fetcher:
    """Keeps the 'cookies needed' state across a batch so we don't retry anonymously every time."""

    def __init__(self, cookies_browser: str | None) -> None:
        self.cookies_browser = cookies_browser
        self.use_cookies = False

    def download(self, url: str, workdir: Path) -> tuple[dict[str, Any], Path | list[Path]]:
        """Download into workdir. Returns (metadata, video path) or, for a photo post, (metadata, image paths)."""
        if not self.use_cookies:
            try:
                return _video_or_images(url, workdir, None)
            except yt_dlp.utils.DownloadError as e:
                if not self.cookies_browser:
                    raise RuntimeError(f"{_short(e)} (anonymous access failed; try --cookies-from-browser)") from None
                print(f"  anonymous access failed, retrying with {self.cookies_browser} cookies")
                self.use_cookies = True
        try:
            return _video_or_images(url, workdir, self.cookies_browser)
        except yt_dlp.utils.DownloadError as e:
            raise RuntimeError(_short(e)) from None


def _video_or_images(url: str, workdir: Path, cookies: str | None) -> tuple[dict[str, Any], Path | list[Path]]:
    try:
        return _download(url, workdir, cookies)
    except yt_dlp.utils.DownloadError as e:
        if "No video formats found" not in str(e) or platform(url) != "Instagram":
            raise
    return _download_images(url, workdir, cookies)  # photo or carousel of photos


class _Silent:
    """yt-dlp prints errors before raising them; we report them ourselves (photo posts are not an error)."""

    def debug(self, msg: str) -> None: ...
    def info(self, msg: str) -> None: ...
    def warning(self, msg: str) -> None: ...
    def error(self, msg: str) -> None: ...


def _opts(cookies_browser: str | None, **extra: Any) -> dict[str, Any]:
    opts: dict[str, Any] = {"quiet": True, "no_warnings": True, "noprogress": True, "logger": _Silent(), **extra}
    if cookies_browser:
        opts["cookiesfrombrowser"] = (cookies_browser,)
    return opts


def post_entries(info: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """(metadata for the post, its items). A carousel's caption lives on the playlist, author on the items."""
    if info.get("_type") != "playlist":
        return info, [info]
    entries = [e for e in info.get("entries") or [] if e]
    meta = {**(entries[0] if entries else {})}
    for k in ("id", "description"):
        if info.get(k):
            meta[k] = info[k]
    return meta, entries


def _download_images(url: str, workdir: Path, cookies_browser: str | None) -> tuple[dict[str, Any], list[Path]]:
    with yt_dlp.YoutubeDL(_opts(cookies_browser, ignore_no_formats_error=True)) as ydl:
        info = ydl.extract_info(url, download=False)
        meta, entries = post_entries(info)
        paths: list[Path] = []
        for i, e in enumerate(entries[:MAX_IMAGES], 1):
            thumbs = e.get("thumbnails") or []
            if not thumbs:
                continue
            # yt-dlp lists thumbnails from worst to best; prefer explicit sizes when present
            best = (
                max(thumbs, key=lambda t: (t.get("width") or 0) * (t.get("height") or 0))
                if thumbs[0].get("width")
                else thumbs[-1]
            )
            path = workdir / f"img_{i:02d}.jpg"
            try:
                path.write_bytes(ydl.urlopen(best["url"]).read())
            except Exception as err:  # noqa: BLE001 - network errors come in several types
                raise yt_dlp.utils.DownloadError(f"image {i}: {err}") from None
            paths.append(path)
    if not paths:
        raise RuntimeError("post has neither video nor images")
    return meta, paths


def _download(url: str, workdir: Path, cookies_browser: str | None) -> tuple[dict[str, Any], Path]:
    opts = _opts(
        cookies_browser,
        format="bestvideo*+bestaudio/best",
        merge_output_format="mp4",
        outtmpl=str(workdir / "%(id)s.%(ext)s"),
        noplaylist=True,
    )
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
