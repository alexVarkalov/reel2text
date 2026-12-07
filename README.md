# reel2text

Instagram Reel, TikTok or YouTube Short → Markdown: the author's caption, the speech (transcript, Whisper + VAD) and the text shown on screen (Claude vision). Instagram photo posts and carousels work too: the text is read from the images. One `<shortcode>.md` per post (for TikTok, `<video id>.md`; for YouTube Shorts, `yt_<video id>.md`).

There is a CLI for batches of links and a web UI. In the web UI Claude also writes a summary with a usefulness score, and the result can be saved as an Obsidian note, turned into Todoist tasks, or simply copied. The web UI can run on a home PC with a GPU and be used from phones on the same Wi-Fi by several people. The interface is available in English and Russian.

Example output:
```markdown
# @author — CyiEi2VM0Ov

- url: https://www.instagram.com/p/CyiEi2VM0Ov/
- date: 2023-10-18 · duration: 65 s · language: en
- transcribed with: mlx / mlx-community/whisper-large-v3-turbo
- on-screen text: claude-haiku-5-5

## Caption
…
## Transcript
…
_Corrected by Claude:_ “Clod” → “Claude”
## On-screen text
- 10 QUESTIONS TO ASK YOUR MANAGER
- …
```

## Installation

You need [uv](https://docs.astral.sh/uv/) and ffmpeg.

**Mac (Apple Silicon)**: transcription with mlx-whisper.
```bash
brew install ffmpeg uv
cd reel2text && uv sync --extra mac
```

**Linux + NVIDIA**: transcription with faster-whisper on CUDA.
```bash
sudo apt install ffmpeg
cd reel2text && uv sync --extra cuda
# if CUDA 12 / cuDNN 9 aren't installed system-wide, use the libraries from the venv:
export LD_LIBRARY_PATH=$(uv run python -c 'import os,nvidia.cublas.lib as a,nvidia.cudnn.lib as b;print(os.path.dirname(a.__file__)+":"+os.path.dirname(b.__file__))')
```
It also works without a GPU: `uv sync`, faster-whisper on the CPU with the `small` model.

**Windows + NVIDIA**: see [Home server](#home-server-windows-access-over-wi-fi) below.

**Claude access** (for on-screen text and analysis): `brew install anthropics/tap/ant && ant auth login` on a Mac, or `export ANTHROPIC_API_KEY=...` on a server. Without it, use `--ocr local` (EasyOCR, installed with `--extra local-ocr`, noticeably worse on Cyrillic) or `--ocr none`.

Models are downloaded on first run: Whisper from Hugging Face, EasyOCR into `~/.EasyOCR`.

## Web UI

```bash
uv run reel2text serve          # opens http://127.0.0.1:8765
```
Paste a link, pick a cost tier (the estimate is computed for that reel), watch the progress, then read the text and the analysis: a summary, a 1–5 score and matching hub notes. Then, with one click:
- **Obsidian:** save a note in the vault's Video template format with "Save to Inbox" or "Save to Z-Core" (one button per folder in `folders` in the config). Title, body and hubs can be edited first, the source texts are added as collapsed callouts, the Links block gets `[[@handle|Channel name]]` (open `@handle` to see all notes from that author in its backlinks), External Links get the post and the author's profile. A post is saved only once: if any note in the vault (outside `.trash`) already links to it, even one moved out of Inbox, the save buttons are disabled and the existing note is linked instead. Existing notes are never overwritten.
- **Todoist:** create tasks. Claude suggests the wording and one of your existing projects or sections, all of which you can change. A link to the reel and the `reel2text` label are added automatically.
- **Copy or download:** "Copy summary" (title, gist, points, score, suggested to-dos, link), "Copy everything" (plus transcript, on-screen text and caption) and "Download .md". This is for people without Obsidian or Todoist.

The language switch (EN / RU) is in the header; by default the page follows the browser language. Notes, summaries and tasks are always written in the reel's own language.

Settings live in `~/.config/reel2text/config.toml`, created on first run: vault path, note folders, Todoist token (Settings → Integrations → Developer, or the `TODOIST_API_TOKEN` variable). Changes apply without a restart. Processed reels (`.md` + `.json`) are stored in `~/.local/share/reel2text/reels`. Without users in the config, the server needs no sign-in and listens on `127.0.0.1` only.

## Home server (Windows, access over Wi-Fi)

The site runs on a PC with an NVIDIA GPU and is opened from any phone or laptop on the same network. Users sign in with a name and password. Each user has their own Obsidian, Todoist, analysis and history. Extracted text is shared: a reel one person has already processed opens for free for the other.

1. In PowerShell: `winget install astral-sh.uv Gyan.FFmpeg`, then reopen the window.
2. Copy the `reel2text` folder to the PC and run in it:
   ```powershell
   uv sync --extra cuda             # CUDA libraries go into the venv, no separate CUDA install needed
   uv run reel2text adduser alex    # asks for a password; repeat for every user
   ```
   `adduser` for an existing name changes the password and signs that user out everywhere.
3. Claude access: `setx ANTHROPIC_API_KEY "sk-ant-..."` (a key from console.anthropic.com), then reopen the window.
4. Add integrations for the users who need them in `%USERPROFILE%\.config\reel2text\config.toml`. Put paths in single quotes:
   ```toml
   [users.alex.obsidian]
   vault = 'C:\Users\alex\Documents\my_obsidian'
   folders = ["Inbox", "Z-Core"]
   [users.alex.todoist]
   token = "..."
   ```
   A user without these sections gets only "Copy" and "Download .md".
5. Run `uv run reel2text serve --lan`. The server prints the address for other devices, like `http://192.168.1.50:8765`. When Windows asks about the firewall, allow access on **private** networks; the Wi-Fi network must be marked as private in Windows.

**Obsidian.** Sync the vault on the PC with Obsidian Sync (or any other sync). Obsidian Sync only runs while Obsidian is open, so keep it running, e.g. via autostart.

**Autostart.** Put a `reel2text.bat` file into the `shell:startup` folder (Win+R):
```bat
@echo off
cd /d C:\path\to\reel2text
uv run reel2text serve --lan --no-browser
```
To keep the address stable, reserve the PC's IP in your router (DHCP reservation).

The site uses plain http, not https. That is acceptable on a home network, but don't expose it on public or guest networks. If reels need cookies, use `--cookies-from-browser firefox` on Windows: Chrome cookies can't be read there.

## Cost

Before running, the CLI shows the tiers with a cost estimate for the whole batch (excluding already processed reels) and asks which one to use. To skip the question: `--tier <tier>`. When not run from a terminal, `standard` is used.

| `--tier` | What it does | ~$ per reel |
|---|---|---|
| `free` | caption and transcript, no Claude | 0 |
| `cheap` | + on-screen text (Claude Haiku) | 0.002–0.005 |
| `standard` (default) | + Claude Opus fixes names and terms in the transcript | 0.008–0.025 |
| `best` | on-screen text via Claude Sonnet, more reliable on small text | 0.03–0.065 |

The web UI adds the analysis on top: Haiku on `cheap`, Sonnet on `standard`, Opus on `best`, from $0.001 to ~$0.03 per reel.

Photo posts are cheaper: no Whisper and no transcript fix, every slide goes to Claude once (~650 tokens at 768 px). A 10-slide carousel costs ~$0.001 on `cheap` and `standard` (both read images with Haiku), ~$0.03 on `best`. On `free` only the caption is saved.

`--ocr`, `--llm-fix/--no-llm-fix`, `--ocr-model` and `--fix-model` override the tier. The actual cost is printed in the summary.

## Usage

```bash
uv run reel2text https://www.instagram.com/reel/XXXX/
uv run reel2text https://vm.tiktok.com/XXXX/              # TikTok: full or short link
uv run reel2text https://youtube.com/shorts/XXXX          # YouTube Shorts
uv run reel2text -f links.txt -o notes/ --lang ru        # file with links, one per line
uv run reel2text -f links.txt --cookies-from-browser chrome --sleep 8
uv run reel2text URL --backend faster --model medium --device cpu
uv run reel2text URL --ocr-interval 0.5 --keep-media --force
uv run reel2text -f links.txt --tier cheap               # no interactive question
uv run reel2text URL --tier free --ocr local             # offline, no Claude
```

- The backend is picked automatically: `mlx` on Apple Silicon with the `[mac]` extra, otherwise `faster`. Override with `--backend`.
- The language is detected automatically; `--lang` sets it explicitly for both Whisper and OCR.
- Reels that are already done (`<shortcode>.md` exists) are skipped. `--force` processes them again.
- Access is anonymous first. If that fails and `--cookies-from-browser` is set, it retries with the browser's cookies and keeps using them for the rest of the batch.
- TikTok videos are handled like reels. Short links (`vm.tiktok.com/…`, `tiktok.com/t/…`) are expanded to the full link first. TikTok photo slideshows are not supported (yt-dlp can't download them).
- YouTube Shorts (`youtube.com/shorts/…` links) are handled like reels too. Regular YouTube videos are not accepted: they can be hours long.
- Instagram photo posts (a single photo or a carousel of up to 20 slides) are detected automatically: the images are downloaded in full resolution and read by Claude slide by slide; the `.md` gets a "Text on images" section instead of Transcript / On-screen text. A carousel that mixes photos and videos is processed as video, using its first video.
- A reel without speech (VAD finds less than 2 s or less than 5% of the duration) gets a "No speech detected" mark in Transcript, and Whisper is not run on it.
- On-screen text: a frame is taken every `--ocr-interval` seconds, duplicates are dropped, and the rest (at most 60) go to Claude in one request. Burned-in subtitles that repeat the speech are left out: the speech is already in Transcript.
- `--llm-fix` sends the transcript to Claude together with the author's name, the caption and the on-screen text. The model returns only targeted fixes of recognition errors (names, brands, terms). The code applies them, so the rest of the text cannot change. The list of fixes is written under the transcript.
- An error on one reel doesn't stop the batch. A summary of OK / SKIP / FAIL is printed at the end; the exit code is 1 if anything failed.
- `--ocr none` turns off on-screen text. `--ocr-min-conf` sets the confidence threshold for `--ocr local`.

## How it works

```
link → yt-dlp (video) → ffmpeg (16 kHz audio) → Silero VAD → Whisper ─────────┐
                      └→ ffmpeg (1 frame/s) → drop duplicates → Claude vision ─┤
                                         Claude: fix names in the transcript ←─┘ → .md + .json
photo post: yt-dlp (slide images) → Claude vision ──────────────────────────────→ .md + .json
web: + Claude analysis → Obsidian / Todoist / copy
```

| Module | What it does |
|---|---|
| `fetch.py` | post id from an Instagram, TikTok or YouTube Shorts link (short TikTok links expanded), author, download of the video or the post's images via yt-dlp (anonymous, then cookies) |
| `transcribe.py` | audio via ffmpeg, VAD, mlx-whisper / faster-whisper backends, Claude transcript fix |
| `ocr.py` | frame sampling and dedup, on-screen text via Claude or EasyOCR |
| `claude.py` | a single Claude call with a structured JSON answer and cost tracking |
| `pipeline.py` | cost tiers, cost estimate, processing one reel end to end |
| `render.py` | the reel's Markdown file |
| `cli.py` | command line, tier prompt, `serve`, `adduser` |
| `server.py`, `web/index.html` | web UI (FastAPI + plain JS, EN/RU), sign-in, per-user data |
| `analyze.py` | summary, score, hubs, tasks |
| `obsidian.py`, `todoist.py`, `export.py` | template note, tasks, copyable text and .md |
| `config.py` | `config.toml`, users, passwords |

## Development

```bash
uv sync --extra mac      # or without the extra on Linux
uv run pytest            # ~50 tests, no network, Claude or Whisper models
uv run ruff check . && uv run ruff format .
```
Tests replace all external calls. The frame test uses ffmpeg and is skipped if it's missing.

CI (`.github/workflows/ci.yml`) runs on every push to `main` and on every PR: `uv.lock` in sync with `pyproject.toml`, ruff, JS syntax of the page, tests on Linux (Python 3.11–3.13) and Windows (the server runs there; there is no macOS job, the Mac is only for development). Dependabot proposes dependency updates weekly; yt-dlp gets its own PR, since its releases fix downloads after Instagram changes.

`prototype/reel2text.py` is the original single-file prototype: caption and transcript only.

This is a tool for personal use: only download content you have access to, and follow the terms of Instagram, TikTok and YouTube.
