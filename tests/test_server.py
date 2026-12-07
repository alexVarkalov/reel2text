"""Web API: auth, per-user state, exports. Uses FastAPI's TestClient, no real server or network."""

import json

import pytest
from fastapi.testclient import TestClient

from reel2text import config, server

from .conftest import ANALYSIS, make_reel


@pytest.fixture
def env(cfg_path, tmp_path):
    out, vault = tmp_path / "reels", tmp_path / "vault"
    out.mkdir()
    vault.mkdir()
    cfg_path.write_text(f"out = '{out}'\n", encoding="utf-8")
    config.set_password("alex", "alex-pw")
    config.set_password("wife", "wife-pw")
    cfg_path.write_text(
        cfg_path.read_text(encoding="utf-8")
        + f'\n[users.alex.obsidian]\nvault = \'{vault}\'\nfolders = ["Inbox", "Z-Core"]\n',
        encoding="utf-8",
    )
    make_reel().save(out)
    return {"out": out, "vault": vault}


def client(name=None, pw=None):
    c = TestClient(server.app)
    if name:
        r = c.post("/api/login", json={"name": name, "password": pw})
        assert r.status_code == 200, r.text
    return c


def test_everything_needs_login(env):
    c = client()
    assert c.get("/").status_code == 200  # the page itself shows the login form
    for path in ["/api/config", "/api/reels", "/api/reels/ABCDE12345", "/api/reels/ABCDE12345/export"]:
        assert c.get(path).status_code == 401, path
    assert c.post("/api/estimate", json={"url": "x"}).status_code == 401


def test_wrong_password_and_forged_cookie(env):
    c = client()
    assert c.post("/api/login", json={"name": "alex", "password": "nope"}).status_code == 401
    assert c.post("/api/login", json={"name": "ghost", "password": "x"}).status_code == 401
    c.cookies.set(server.COOKIE, "alex.9999999999.deadbeef")
    assert c.get("/api/config").status_code == 401


def test_login_is_case_insensitive_and_logout(env):
    c = client("Alex", "alex-pw")
    assert c.get("/api/config").json()["user"] == "alex"
    c.post("/api/logout")
    assert c.get("/api/config").status_code == 401


def test_password_change_ends_sessions(env):
    c = client("alex", "alex-pw")
    config.set_password("alex", "new-pw")
    assert c.get("/api/config").status_code == 401


def test_per_user_config(env):
    a = client("alex", "alex-pw").get("/api/config").json()
    w = client("wife", "wife-pw").get("/api/config").json()
    assert a["auth"] and a["obsidian"] and a["folders"] == ["Inbox", "Z-Core"]
    assert not w["obsidian"] and not w["todoist"] and w["vault"] == ""


def test_state_and_history_are_per_user(env):
    alex, wife = client("alex", "alex-pw"), client("wife", "wife-pw")
    assert alex.get("/api/reels").json() == []

    state = env["out"] / "users" / "alex" / "ABCDE12345.json"
    state.parent.mkdir(parents=True)
    state.write_text(json.dumps({"analysis": ANALYSIS, "exports": {}, "cost_usd": 0.005}), encoding="utf-8")
    r = alex.get("/api/reels/ABCDE12345").json()
    assert r["analysis"]["title"] == "Test title" and r["cost_usd"] == 0.015 and "note_body" in r

    w = wife.get("/api/reels/ABCDE12345").json()  # opening a shared reel adds it to her history
    assert w["analysis"] is None and w["transcript"].startswith("Hello")
    assert [i["code"] for i in wife.get("/api/reels").json()] == ["ABCDE12345"]
    assert [i["title"] for i in alex.get("/api/reels").json()] == ["Test title"]


def test_export_text_and_markdown(env):
    wife = client("wife", "wife-pw")
    t = wife.get("/api/reels/ABCDE12345/export?full=1")
    assert t.status_code == 200 and "Hello world" in t.text
    md = wife.get("/api/reels/ABCDE12345/export?fmt=md")
    assert md.headers["content-type"].startswith("text/markdown")
    assert "attachment" in md.headers["content-disposition"] and md.text.startswith("# @someone")


def test_obsidian_save(env):
    alex, wife = client("alex", "alex-pw"), client("wife", "wife-pw")
    body = {"title": "My note", "body": "text", "hubs": [], "folder": "Z-Core"}
    r = alex.post("/api/reels/ABCDE12345/obsidian", json=body)
    assert r.status_code == 200 and r.json()["path"] == "Z-Core/My note.md"
    assert (env["vault"] / "Z-Core" / "My note.md").exists()
    assert "obsidian://open?vault=vault&file=Z-Core%2FMy%20note.md" == r.json()["obsidian_url"]
    assert alex.get("/api/reels/ABCDE12345").json()["existing_note"]["path"] == "Z-Core/My note.md"
    assert alex.get("/api/reels/ABCDE12345").json()["exports"]["obsidian"] == "Z-Core/My note.md"
    other = {**body, "title": "Another title", "folder": "Inbox"}
    r = alex.post("/api/reels/ABCDE12345/obsidian", json=other)  # same post under another name / folder
    assert r.status_code == 409 and "Z-Core/My note.md" in r.json()["detail"]
    (env["vault"] / "Archive").mkdir()
    (env["vault"] / "Z-Core" / "My note.md").rename(env["vault"] / "Archive" / "Moved.md")
    assert alex.post("/api/reels/ABCDE12345/obsidian", json=other).status_code == 409  # moved: still found
    (env["vault"] / "Archive" / "Moved.md").unlink()
    assert alex.get("/api/reels/ABCDE12345").json()["existing_note"] is None  # deleted: may be saved again
    assert alex.post("/api/reels/ABCDE12345/obsidian", json={**body, "folder": "../x"}).status_code == 400
    assert wife.post("/api/reels/ABCDE12345/obsidian", json=body).status_code == 400  # no vault


def test_bad_input(env):
    alex = client("alex", "alex-pw")
    assert alex.get("/api/reels/a..b").status_code == 400
    assert alex.get("/api/reels/ZZZZZZZZZZ").status_code == 404
    assert alex.post("/api/jobs", json={"url": "x", "tier": "gold"}).status_code == 400
    assert alex.post("/api/reels/ABCDE12345/analyze", json={"model": "gpt"}).status_code == 400
    assert alex.post("/api/reels/ABCDE12345/todoist", json={"tasks": []}).status_code == 400  # no token
    assert alex.get("/api/jobs/nope/events").status_code == 404


def test_single_user_mode(cfg_path, tmp_path, monkeypatch):
    out = tmp_path / "reels"
    out.mkdir()
    cfg_path.write_text(f"out = '{out}'\n", encoding="utf-8")
    make_reel(analysis=ANALYSIS).save(out)  # results saved before per-user state existed
    c = client()
    assert c.get("/api/config").json()["user"] == "local"
    assert c.get("/api/reels").json()[0]["title"] == "Test title"
    monkeypatch.setattr(server, "_lan", True)  # on the network without users: refuse
    assert c.get("/api/config").status_code == 503
