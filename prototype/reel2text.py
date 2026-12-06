#!/usr/bin/env python3
"""
Instagram Reel -> text (caption + speech transcript).

Install:
    pip install yt-dlp faster-whisper
    brew install ffmpeg            # or apt install ffmpeg

Usage:
    python reel2text.py https://www.instagram.com/reel/XXXX/ [more urls...]
    python reel2text.py --cookies-from-browser chrome URL     # if anonymous access fails
    python reel2text.py --model large-v3 --lang ru URL

Output: one <shortcode>.md per reel in ./reels_out
"""

import argparse
import tempfile
from pathlib import Path

import yt_dlp
from faster_whisper import WhisperModel


def fetch_audio(url: str, workdir: Path, cookies_browser: str | None) -> tuple[dict, Path]:
    opts = {
        "format": "bestaudio/best",
        "outtmpl": str(workdir / "%(id)s.%(ext)s"),
        "quiet": True,
        "no_warnings": True,
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "wav",
            }
        ],
        "postprocessor_args": ["-ar", "16000", "-ac", "1"],  # whisper-friendly
    }
    if cookies_browser:
        opts["cookiesfrombrowser"] = (cookies_browser,)
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
    return info, workdir / f"{info['id']}.wav"


def transcribe(model: WhisperModel, audio: Path, lang: str | None) -> tuple[str, str]:
    segments, meta = model.transcribe(
        str(audio),
        language=lang,
        vad_filter=True,  # drops music-only stretches, cuts hallucinations
        beam_size=5,
    )
    text = " ".join(s.text.strip() for s in segments).strip()
    return text, meta.language


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("urls", nargs="+")
    p.add_argument("--model", default="small", help="tiny/base/small/medium/large-v3")
    p.add_argument("--lang", default=None, help="ru/pl/en; omit for auto-detect")
    p.add_argument("--device", default="auto", help="cpu / cuda / auto")
    p.add_argument("--cookies-from-browser", dest="cookies", default=None)
    p.add_argument("--out", default="reels_out")
    args = p.parse_args()

    out = Path(args.out)
    out.mkdir(exist_ok=True)
    model = WhisperModel(args.model, device=args.device, compute_type="auto")

    for url in args.urls:
        try:
            with tempfile.TemporaryDirectory() as tmp:
                info, audio = fetch_audio(url, Path(tmp), args.cookies)
                transcript, lang = transcribe(model, audio, args.lang)
        except Exception as e:  # noqa: BLE001 - keep batch going
            print(f"FAIL {url}: {e}")
            continue

        md = (
            f"# {info.get('uploader') or info.get('channel') or 'unknown'} — {info['id']}\n\n"
            f"- url: {url}\n"
            f"- date: {info.get('upload_date', '')}\n"
            f"- language: {lang}\n\n"
            f"## Caption\n\n{(info.get('description') or '').strip()}\n\n"
            f"## Transcript\n\n{transcript or '(no speech detected)'}\n"
        )
        path = out / f"{info['id']}.md"
        path.write_text(md, encoding="utf-8")
        print(f"OK   {url} -> {path}")


if __name__ == "__main__":
    main()
