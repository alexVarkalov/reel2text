"""reel2text CLI: URLs -> one Markdown file per reel. `reel2text serve` starts the web UI,
`reel2text adduser NAME` adds a web UI user (or changes their password)."""

from __future__ import annotations

import argparse
import random
import sys
import time
from pathlib import Path

from . import claude, fetch
from .pipeline import DEFAULT_TIER, TIERS, Settings, estimate_cost, process_reel


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="reel2text",
        description="Instagram Reels, TikToks and YouTube Shorts -> Markdown: caption, speech transcript, on-screen text. "
        "Run `reel2text serve` for the web UI.",
    )
    p.add_argument("urls", nargs="*", help="reel/post URLs")
    p.add_argument(
        "-f",
        "--file",
        action="append",
        default=[],
        type=Path,
        help="text file with one URL per line (# comments allowed); repeatable",
    )
    p.add_argument("-o", "--out", type=Path, default=Path("reels_out"), help="output dir (default: reels_out)")
    p.add_argument(
        "--backend",
        choices=["auto", "mlx", "faster"],
        default="auto",
        help="transcription backend (auto: mlx on Apple Silicon, else faster-whisper)",
    )
    p.add_argument(
        "--model",
        default=None,
        help="Whisper model: tiny/base/small/medium/large-v3/large-v3-turbo or an HF repo "
        "(default: large-v3-turbo; small for faster-whisper on CPU)",
    )
    p.add_argument("--device", choices=["auto", "cpu", "cuda"], default="auto", help="faster-whisper device")
    p.add_argument("--lang", default=None, help="speech/OCR language, e.g. ru, pl, en (default: auto-detect)")
    p.add_argument(
        "--tier",
        choices=list(TIERS),
        help="cost preset: "
        + "; ".join(f"{k}: {v['desc']}" for k, v in TIERS.items())
        + f". Asked interactively if omitted (default: {DEFAULT_TIER}). "
        "Options below override the preset.",
    )
    p.add_argument(
        "--ocr",
        choices=["claude", "local", "none"],
        help="on-screen text: Claude vision (needs ANTHROPIC_API_KEY or `ant auth login`), "
        "local EasyOCR ([local-ocr] extra), or skip",
    )
    p.add_argument(
        "--llm-fix",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="let Claude fix misheard names/terms in the transcript, using caption and on-screen text",
    )
    p.add_argument("--ocr-model", help="Claude model for --ocr claude (e.g. claude-haiku-5-5, claude-sonnet-5-5)")
    p.add_argument("--fix-model", help="Claude model for --llm-fix (e.g. claude-opus-5-5)")
    p.add_argument(
        "--ocr-interval",
        type=float,
        default=1.0,
        help="seconds between sampled frames; unchanged frames are dropped (default: 1)",
    )
    p.add_argument("--ocr-min-conf", type=float, default=0.5, help="--ocr local: drop text below this confidence")
    p.add_argument(
        "--cookies-from-browser",
        metavar="BROWSER",
        default=None,
        help="fallback when anonymous access fails: chrome, firefox, safari, ...",
    )
    p.add_argument(
        "--sleep", type=float, default=3.0, help="pause between downloads in seconds, ±30%% jitter (default: 3)"
    )
    p.add_argument("--force", action="store_true", help="re-process reels that already have a .md")
    p.add_argument("--keep-media", action="store_true", help="keep the downloaded .mp4 next to the .md")
    args = p.parse_args(argv)
    if not args.urls and not args.file:
        p.error("give at least one URL or --file")
    return args


def _collect_urls(args: argparse.Namespace) -> list[str]:
    urls = list(args.urls)
    for f in args.file:
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                urls.append(line)
    return list(dict.fromkeys(urls))  # dedupe, keep order


def _usd(x: float) -> str:
    return "$0" if not x else f"~${x:.{3 if x < 0.1 else 2}f}"


def _choose_tier(pending: int) -> str:
    """Show the cost presets for this batch and ask which one to use."""
    names = list(TIERS)
    print(f"\n{pending} reel(s) to process. Choose a cost tier (estimate for the whole batch, 60 s reels):")
    for n, name in enumerate(names, 1):
        mark = "  [default]" if name == DEFAULT_TIER else ""
        print(f"  {n}) {name:<9} {_usd(pending * estimate_cost(name, None)):<10} {TIERS[name]['desc']}{mark}")
    while True:
        try:
            ans = input(f"Tier [1-{len(names)} or name, Enter = {DEFAULT_TIER}]: ").strip().lower()
        except EOFError:
            print()
            return DEFAULT_TIER
        except KeyboardInterrupt:
            sys.exit("\naborted")
        if not ans:
            return DEFAULT_TIER
        if ans in TIERS:
            return ans
        if ans.isdigit() and 1 <= int(ans) <= len(names):
            return names[int(ans) - 1]


def _short_err(e: BaseException) -> str:
    msg = str(e).strip().splitlines()[0] if str(e).strip() else ""
    return f"{type(e).__name__}: {msg}"[:300] if not isinstance(e, RuntimeError) else msg[:300]


def _adduser(argv: list[str]) -> None:
    import getpass

    from . import config

    if len(argv) != 1 or not config.USERNAME_RE.match(argv[0]):
        raise SystemExit("usage: reel2text adduser NAME   (lowercase letters, digits, - and _)")
    pw = getpass.getpass(f"password for {argv[0]}: ")
    if len(pw) < 6:
        raise SystemExit("password must be at least 6 characters")
    if getpass.getpass("again: ") != pw:
        raise SystemExit("passwords don't match")
    existed = config.set_password(argv[0], pw)
    print(f"{'password changed' if existed else 'user added'}: {argv[0]}  ({config.CONFIG_PATH})")
    if not existed:
        print(f"Optional: add [users.{argv[0]}.obsidian] / [users.{argv[0]}.todoist] there, see the comments.")


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    if sys.platform == "win32":  # Cyrillic output must not crash on a cp1252 console or a redirected log
        for stream in (sys.stdout, sys.stderr):
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    if argv[:1] == ["serve"]:
        from .server import serve

        serve(argv[1:])
        return
    if argv[:1] == ["adduser"]:
        _adduser(argv[1:])
        return

    args = _parse_args(argv)
    urls = _collect_urls(args)

    def _pending(url: str) -> bool:
        try:
            return args.force or not (args.out / f"{fetch.shortcode(url)}.md").exists()
        except ValueError:
            return False

    pending = sum(map(_pending, urls))
    explicit = any(v is not None for v in (args.ocr, args.llm_fix, args.ocr_model, args.fix_model))
    tier = args.tier or (_choose_tier(pending) if pending and not explicit and sys.stdin.isatty() else DEFAULT_TIER)
    settings = Settings.from_tier(
        tier,
        out=args.out,
        ocr=args.ocr,
        llm_fix=args.llm_fix,
        ocr_model=args.ocr_model,
        fix_model=args.fix_model,
        ocr_interval=args.ocr_interval,
        ocr_min_conf=args.ocr_min_conf,
        lang=args.lang,
        backend=args.backend,
        model=args.model,
        device=args.device,
        keep_media=args.keep_media,
    )
    est = pending * estimate_cost(tier, None)
    print(
        f"Tier: {tier}{' (with overrides)' if explicit else ''}"
        f"{f', estimated {_usd(est)}' if est and not explicit else ''}\n",
        flush=True,
    )

    fetcher = fetch.Fetcher(args.cookies_from_browser)
    results: list[tuple[str, str, str]] = []  # (status, url, detail)
    last_download = 0.0
    for i, url in enumerate(urls, 1):
        print(f"[{i}/{len(urls)}] {url}", flush=True)
        try:
            code = fetch.shortcode(url)
        except ValueError as e:
            results.append(("FAIL", url, str(e)))
            continue
        md_path = args.out / f"{code}.md"
        if md_path.exists() and not args.force:
            print("  cached, skipping")
            results.append(("SKIP", url, f"exists: {md_path}"))
            continue

        if last_download:
            wait = args.sleep * random.uniform(0.7, 1.3) - (time.monotonic() - last_download)
            if wait > 0:
                time.sleep(wait)
        last_download = time.monotonic()
        try:
            r = process_reel(url, settings, fetcher, on_step=lambda m: print(f"  {m}", flush=True))
        except KeyboardInterrupt:
            print("\ninterrupted")
            break
        except Exception as e:  # noqa: BLE001 - one bad reel must not kill the batch
            print(f"  FAIL: {_short_err(e)}")
            results.append(("FAIL", url, _short_err(e)))
            continue

        speech = "speech" if r.has_speech else "no speech"
        n_ocr = "ocr skipped" if r.ocr_lines is None else f"{len(r.ocr_lines)} ocr lines"
        print(f"  OK -> {r.md_path}")
        results.append(("OK", url, f"{r.md_path} ({speech}, {n_ocr})"))

    print("\nSummary:")
    for status, url, detail in results:
        print(f"  {status:<4} {url}  {detail}")
    counts = {s: sum(r[0] == s for r in results) for s in ("OK", "SKIP", "FAIL")}
    print("  " + ", ".join(f"{k}: {v}" for k, v in counts.items()))
    if claude.spent_usd:
        print(f"  Claude API: ~${claude.spent_usd:.3f} (tier: {tier})")
    sys.exit(1 if counts["FAIL"] else 0)


if __name__ == "__main__":
    main()
