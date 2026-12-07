"""Web UI: paste a link -> pick a cost tier -> process -> read -> Obsidian note / Todoist tasks / copy text.

Reel extraction (transcript, on-screen text) is shared between users; analysis, exports and history are per user,
stored in <out>/users/<name>/<code>.json.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import json
import re
import socket
import threading
import time
import urllib.parse
import uuid
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel

from . import analyze, claude, config, export, fetch, obsidian
from .config import Profile
from .pipeline import DEFAULT_TIER, TIERS, ReelResult, Settings, estimate_cost, probe, process_reel
from .todoist import Todoist

app = FastAPI(title="reel2text")
_WEB = Path(__file__).parent / "web"
_worker = ThreadPoolExecutor(max_workers=1)  # one reel at a time: Whisper model and Claude cost tracking are shared
_fetcher = fetch.Fetcher(None)
_jobs: dict[str, dict[str, Any]] = {}
_lock = threading.Lock()
_lan = False  # set by serve(); without users the server refuses LAN requests
_CODE_RE = re.compile(r"^[A-Za-z0-9_-]{5,40}$")
COOKIE = "r2t_session"
SESSION_S = 30 * 86400


def _cfg() -> config.Config:
    return config.load()  # re-read each time so edits to config.toml apply without a restart


def _err(e: Exception) -> HTTPException:
    msg = str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__
    return HTTPException(400, msg[:300])


# ---------- auth ----------


def _sign(name: str, exp: int, pw_hash: str) -> str:
    # the password hash is part of the signature, so changing a password signs out that user everywhere
    msg = f"{name}|{exp}|{pw_hash}".encode()
    return hmac.new(config.session_secret(), msg, hashlib.sha256).hexdigest()


def _user(request: Request) -> Profile:
    c = _cfg()
    if not c.auth:
        if _lan:
            raise HTTPException(503, "no users configured: run `reel2text adduser NAME`")
        return c.local
    try:
        name, exp_s, sig = request.cookies.get(COOKIE, "").split(".")
        exp = int(exp_s)
    except ValueError:
        raise HTTPException(401, "sign in") from None
    p = c.users.get(name)
    if not p or exp < time.time() or not hmac.compare_digest(sig, _sign(name, exp, p.password)):
        raise HTTPException(401, "sign in")
    return p


User = Annotated[Profile, Depends(_user)]


class LoginIn(BaseModel):
    name: str
    password: str


@app.post("/api/login")
async def login(body: LoginIn, response: Response) -> dict[str, str]:
    c = _cfg()
    p = c.users.get(body.name.strip().lower())
    ok = p is not None and await run_in_threadpool(config.check_password, body.password, p.password)
    if not ok:
        await asyncio.sleep(1)  # slows down password guessing
        raise HTTPException(401, "wrong name or password")
    exp = int(time.time()) + SESSION_S
    response.set_cookie(
        COOKIE, f"{p.name}.{exp}.{_sign(p.name, exp, p.password)}", max_age=SESSION_S, httponly=True, samesite="lax"
    )
    return {"user": p.name}


@app.post("/api/logout")
def logout(response: Response) -> dict[str, bool]:
    response.delete_cookie(COOKIE)
    return {"ok": True}


# ---------- per-user state ----------


def _state_file(out: Path, p: Profile, code: str) -> Path:
    return out / "users" / p.name / f"{code}.json"


def _load(p: Profile, code: str) -> tuple[ReelResult, dict[str, Any]]:
    """Shared extraction + this user's analysis/exports."""
    if not _CODE_RE.match(code):
        raise HTTPException(400, "bad reel id")
    c = _cfg()
    r = ReelResult.load(c.out, code)
    if r is None:
        raise HTTPException(404, "reel not processed yet")
    f = _state_file(c.out, p, code)
    if f.exists():
        st = json.loads(f.read_text("utf-8"))
    elif not c.auth and (r.analysis or r.exports):  # single-user results from before per-user state
        st = {"analysis": r.analysis, "exports": r.exports, "cost_usd": 0.0}
    else:
        st = {"analysis": None, "exports": {}, "cost_usd": 0.0}
    return r, st


def _save(p: Profile, code: str, st: dict[str, Any]) -> None:
    f = _state_file(_cfg().out, p, code)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(st, ensure_ascii=False, indent=1), "utf-8")


# ---------- pages & settings ----------


@app.get("/")
def index() -> FileResponse:
    return FileResponse(_WEB / "index.html")


@app.get("/api/config")
def get_config(p: User) -> dict[str, Any]:
    c = _cfg()
    return {
        "auth": c.auth,
        "user": p.name,
        "obsidian": bool(p.vault),
        "vault": str(p.vault or ""),
        "folders": p.folders,
        "todoist": bool(p.todoist_token),
        "config_path": str(config.CONFIG_PATH),
        "tiers": [{"name": k, "desc": v["desc"]} for k, v in TIERS.items()],
        "default_tier": DEFAULT_TIER,
    }


# ---------- estimate & processing ----------


class UrlIn(BaseModel):
    url: str


@app.post("/api/estimate")
async def estimate(body: UrlIn, p: User) -> dict[str, Any]:
    try:
        code = fetch.shortcode(body.url)
    except ValueError as e:
        raise _err(e) from None
    cached = ReelResult.load(_cfg().out, code) is not None
    try:
        info = await run_in_threadpool(probe, body.url, _fetcher.cookies_browser)
    except Exception as e:  # noqa: BLE001
        raise _err(e) from None
    duration, n_images = info.get("duration"), info.get("n_images", 0)
    return {
        "code": code,
        "cached": cached,
        "duration": duration,
        "n_images": n_images,
        "author": fetch.author(info)[0],
        "caption": (info.get("description") or "")[:300],
        "tiers": [
            {
                "name": k,
                "desc": v["desc"],
                "cost": round(estimate_cost(k, duration, analysis=True, n_images=n_images), 4),
            }
            for k, v in TIERS.items()
        ],
    }


class JobIn(BaseModel):
    url: str
    tier: str


@app.post("/api/jobs")
def start_job(body: JobIn, p: User) -> dict[str, str]:
    if body.tier not in TIERS:
        raise HTTPException(400, "unknown tier")
    job_id = uuid.uuid4().hex[:12]
    job: dict[str, Any] = {"events": [], "done": False, "user": p.name}
    _jobs[job_id] = job

    def emit(kind: str, **data: Any) -> None:
        with _lock:
            job["events"].append({"type": kind, **data})

    def run() -> None:
        try:
            s = Settings.from_tier(body.tier, out=_cfg().out)
            r = process_reel(body.url, s, _fetcher, on_step=lambda m: emit("step", message=m))
            _, st = _load(p, r.code)
            model = TIERS[body.tier]["analysis_model"]
            if model:
                emit("step", message="analyzing (summary, score, where to file it)")
                spent = claude.spent_usd
                st["analysis"] = _run_analysis(r, model, p)
                st["cost_usd"] = round(claude.spent_usd - spent, 4)
            _save(p, r.code, st)
            emit("done", code=r.code)
        except Exception as e:  # noqa: BLE001
            msg = str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__
            emit("error", message=msg[:300])
        finally:
            job["done"] = True

    emit("step", message="queued")
    _worker.submit(run)
    return {"job_id": job_id}


@app.get("/api/jobs/{job_id}/events")
async def job_events(job_id: str, p: User) -> StreamingResponse:
    job = _jobs.get(job_id)
    if not job or job["user"] != p.name:
        raise HTTPException(404, "unknown job")

    async def stream():
        sent = 0
        while True:
            with _lock:
                new = job["events"][sent:]
            for ev in new:
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
            sent += len(new)
            if job["done"] and sent == len(job["events"]):
                return
            await asyncio.sleep(0.3)

    return StreamingResponse(stream(), media_type="text/event-stream")


# ---------- results ----------


@app.get("/api/reels")
def list_reels(p: User) -> list[dict[str, Any]]:
    c = _cfg()
    folder = c.out / "users" / p.name if c.auth else c.out  # single user: everything ever processed
    items = []
    for f in sorted(folder.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True)[:50]:
        try:
            r, st = _load(p, f.stem)
        except HTTPException:
            continue
        a = st["analysis"] or {}
        items.append(
            {
                "code": r.code,
                "author": r.author,
                "title": a.get("title"),
                "score": a.get("score"),
                "date": r.upload_date,
                "exports": st["exports"],
            }
        )
    return items


@app.get("/api/reels/{code}")
def get_reel(code: str, p: User) -> dict[str, Any]:
    r, st = _load(p, code)
    if _cfg().auth and not _state_file(_cfg().out, p, code).exists():
        _save(p, code, st)  # opened a reel someone else processed: put it in this user's history
    data = asdict(r)
    data.update(analysis=st["analysis"], exports=st["exports"], cost_usd=round(r.cost_usd + st["cost_usd"], 4))
    if st["analysis"]:
        data["note_body"] = analyze.note_body(st["analysis"])
    if p.vault:
        found = obsidian.find_note(p.vault, code)
        data["existing_note"] = _note_ref(p.vault, found) if found else None
    return data


def _note_ref(vault: Path, path: Path) -> dict[str, str]:
    rel = path.relative_to(vault).as_posix()
    url = "obsidian://open?" + urllib.parse.urlencode({"vault": vault.name, "file": rel}, quote_via=urllib.parse.quote)
    return {"path": rel, "obsidian_url": url}


def _destinations(p: Profile) -> list[dict[str, Any]] | None:
    return Todoist(p.todoist_token).destinations() if p.todoist_token else None


def _run_analysis(r: ReelResult, model: str, p: Profile) -> dict[str, Any]:
    hubs = obsidian.hubs(p.vault, p.video_hub) if p.vault else []
    dests = _destinations(p)
    a = analyze.analyze(r, model, hubs, [d["label"] for d in dests] if dests else None)
    if dests:  # resolve the chosen label back to Todoist ids
        by_label = {d["label"]: d for d in dests}
        for t in a["tasks"]:
            d = by_label.get(t.get("destination", "")) or dests[0]
            t.update(project_id=d["project_id"], section_id=d["section_id"], destination=d["label"])
    return a


class AnalyzeIn(BaseModel):
    model: str = "claude-sonnet-5-5"


@app.post("/api/reels/{code}/analyze")
async def reanalyze(code: str, body: AnalyzeIn, p: User) -> dict[str, Any]:
    if body.model not in claude.PRICES:
        raise HTTPException(400, "unknown model")
    r, st = _load(p, code)
    spent = claude.spent_usd
    try:
        st["analysis"] = await run_in_threadpool(_run_analysis, r, body.model, p)
    except Exception as e:  # noqa: BLE001
        raise _err(e) from None
    st["cost_usd"] = round(st["cost_usd"] + claude.spent_usd - spent, 4)
    _save(p, code, st)
    return get_reel(code, p)


@app.get("/api/reels/{code}/export")
def export_text(code: str, p: User, full: bool = False, fmt: str = "text") -> PlainTextResponse:
    r, st = _load(p, code)
    if fmt != "md":
        return PlainTextResponse(export.as_text(r, st["analysis"], full))
    title = (st["analysis"] or {}).get("title") or f"{r.author} {r.code}"
    name = re.sub(r'[\\/*?:"<>|#^\[\]]', "", title).strip()[:100] or r.code
    return PlainTextResponse(
        export.as_text(r, st["analysis"], full=True, md=True),
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{r.code}.md"; '
            f"filename*=UTF-8''{urllib.parse.quote(name)}.md"
        },
    )


@app.get("/api/todoist/destinations")
async def todoist_destinations(p: User) -> list[dict[str, Any]]:
    try:
        return await run_in_threadpool(_destinations, p) or []
    except Exception as e:  # noqa: BLE001
        raise _err(e) from None


class NoteIn(BaseModel):
    title: str
    body: str
    hubs: list[str]
    folder: str


@app.post("/api/reels/{code}/obsidian")
def save_note(code: str, body: NoteIn, p: User) -> dict[str, Any]:
    if not p.vault:
        raise HTTPException(400, f"set obsidian.vault in {config.CONFIG_PATH}")
    if body.folder not in p.folders:
        raise HTTPException(400, f"folder must be one of: {', '.join(p.folders)}")
    r, st = _load(p, code)
    lang = (st["analysis"] or {}).get("language") or r.language
    if found := obsidian.find_note(p.vault, code):
        raise HTTPException(409, f"this post is already saved: {found.relative_to(p.vault).as_posix()}")
    content = obsidian.build_note(r, body.title, body.body, body.hubs, p.video_hub, lang)
    try:
        path = obsidian.save_note(p.vault, body.folder, body.title, content)
    except (FileExistsError, ValueError) as e:
        raise _err(e) from None
    ref = _note_ref(p.vault, path)
    st["exports"]["obsidian"] = ref["path"]
    _save(p, code, st)
    return ref


@app.get("/api/obsidian/hubs")
def list_hubs(p: User) -> list[str]:
    return obsidian.hubs(p.vault, p.video_hub) if p.vault else []


class TaskIn(BaseModel):
    content: str
    description: str = ""
    project_id: str | None = None
    section_id: str | None = None
    due_string: str | None = None


class TasksIn(BaseModel):
    tasks: list[TaskIn]


@app.post("/api/reels/{code}/todoist")
async def create_tasks(code: str, body: TasksIn, p: User) -> dict[str, Any]:
    if not p.todoist_token:
        raise HTTPException(400, f"set todoist.token in {config.CONFIG_PATH}")
    r, st = _load(p, code)
    client = Todoist(p.todoist_token)
    created = []
    try:
        for t in body.tasks:
            desc = f"{t.description}\n\n[@{r.author} — {fetch.platform(r.url)}]({r.url})".strip()
            created.append(
                await run_in_threadpool(
                    client.create_task, t.content, desc, t.project_id, t.section_id, ["reel2text"], t.due_string or None
                )
            )
    except Exception as e:  # noqa: BLE001
        raise _err(e) from None
    finally:
        if created:
            st["exports"].setdefault("todoist", []).extend(created)
            _save(p, code, st)
    return {"created": created}


# ---------- entry point ----------


def _lan_ip() -> str:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("10.255.255.255", 1))  # no packet is sent; picks the outgoing interface
            return s.getsockname()[0]
        except OSError:
            return "<this computer's IP>"


def serve(argv: list[str]) -> None:
    import uvicorn

    global _lan
    p = argparse.ArgumentParser(prog="reel2text serve", description="Start the reel2text web UI.")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument(
        "--lan",
        action="store_true",
        help="listen on the local network (Wi-Fi) instead of this computer only; requires users",
    )
    p.add_argument("--no-browser", action="store_true", help="don't open the browser")
    p.add_argument(
        "--cookies-from-browser",
        metavar="BROWSER",
        default=None,
        help="use this browser's Instagram/TikTok/YouTube cookies when anonymous access fails",
    )
    args = p.parse_args(argv)
    _fetcher.cookies_browser = args.cookies_from_browser
    c = config.load()
    if args.lan and not c.auth:
        raise SystemExit(
            "--lan needs at least one user, so the site isn't open to everyone on the network:\n"
            "  reel2text adduser NAME"
        )
    _lan = args.lan
    print(f"config: {config.CONFIG_PATH}\nreels:  {c.out}")
    if c.auth:
        for u in c.users.values():
            print(f"user {u.name}: obsidian {u.vault or '-'} · todoist {'on' if u.todoist_token else '-'}")
    else:
        print(
            f"obsidian: {c.local.vault or 'not configured'} · "
            f"todoist: {'on' if c.local.todoist_token else 'not configured'}"
        )
    host = "0.0.0.0" if args.lan else "127.0.0.1"
    url = f"http://127.0.0.1:{args.port}"
    print(f"open {url}" + (f"  ·  on other devices: http://{_lan_ip()}:{args.port}" if args.lan else ""))
    if not args.no_browser:
        threading.Timer(1.2, webbrowser.open, (url,)).start()
    uvicorn.run(app, host=host, port=args.port, log_level="warning")
