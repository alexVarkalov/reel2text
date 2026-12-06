"""User config: ~/.config/reel2text/config.toml (created with defaults on first `reel2text serve`).

Without [users.*] sections the web UI runs in single-user mode on localhost, using the top-level
[obsidian] / [todoist] settings. With users, everyone signs in and gets their own integrations and history.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CONFIG_PATH = Path(os.environ.get("REEL2TEXT_CONFIG", "~/.config/reel2text/config.toml")).expanduser()
SECRET_PATH = CONFIG_PATH.with_name("session.key")
USERNAME_RE = re.compile(r"^[a-z0-9_-]{1,32}$")

_TEMPLATE = """\
# reel2text settings (used by `reel2text serve`)

# Where processed reels (.md + .json) are stored.
out = "~/.local/share/reel2text/reels"

# ---- single-user mode (no [users.*] below): localhost only, no sign-in ----
[obsidian]
vault = ""            # absolute path to the vault folder
folders = ["Inbox", "Z-Core"]  # one "Save to …" button per folder, relative to the vault
video_hub = "00 Video"  # always linked in Zero-Links

[todoist]
# Personal API token: Todoist -> Settings -> Integrations -> Developer.
# Alternatively set the TODOIST_API_TOKEN environment variable.
token = ""

# ---- multi-user mode: add users with `reel2text adduser NAME`, then give each one their integrations ----
# [users.alex]
# password = "scrypt$…"            # written by `reel2text adduser`
# [users.alex.obsidian]
# vault = 'C:\\Users\\alex\\Obsidian\\my_obsidian'   # single quotes: backslashes stay as they are
# folders = ["Inbox", "Z-Core"]
# [users.alex.todoist]
# token = ""
#
# A user without [obsidian] / [todoist] gets "copy text" and "download .md" only.
"""


@dataclass
class Profile:
    name: str
    vault: Path | None
    folders: list[str]
    video_hub: str
    todoist_token: str | None
    password: str = ""  # scrypt hash; empty for the single-user profile


@dataclass
class Config:
    out: Path
    users: dict[str, Profile]
    local: Profile  # single-user mode profile

    @property
    def auth(self) -> bool:
        return bool(self.users)


def _profile(name: str, section: dict[str, Any], token_env: str | None = None) -> Profile:
    obs = section.get("obsidian", {})
    vault = Path(obs["vault"]).expanduser() if obs.get("vault") else None
    return Profile(
        name=name,
        vault=vault if vault and vault.is_dir() else None,
        folders=obs.get("folders") or [obs.get("folder", "Inbox")],
        video_hub=obs.get("video_hub", "00 Video"),
        todoist_token=token_env or section.get("todoist", {}).get("token") or None,
        password=section.get("password", ""),
    )


def _read() -> str:
    if not CONFIG_PATH.exists():
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        CONFIG_PATH.write_text(_TEMPLATE, encoding="utf-8")
        CONFIG_PATH.chmod(0o600)  # will hold API tokens and password hashes
    return CONFIG_PATH.read_text(encoding="utf-8")


def load() -> Config:
    data = tomllib.loads(_read())
    users = {
        name: _profile(name, sec)
        for name, sec in data.get("users", {}).items()
        if USERNAME_RE.match(name) and sec.get("password")
    }
    return Config(
        out=Path(data.get("out", "~/.local/share/reel2text/reels")).expanduser(),
        users=users,
        local=_profile("local", data, os.environ.get("TODOIST_API_TOKEN")),
    )


# ---------- passwords & sessions ----------


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${salt.hex()}${h.hex()}"


def check_password(password: str, stored: str) -> bool:
    try:
        _, salt, h = stored.split("$")
        got = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1)
    except ValueError:
        return False
    return hmac.compare_digest(got.hex(), h)


def session_secret() -> bytes:
    if not SECRET_PATH.exists():
        SECRET_PATH.parent.mkdir(parents=True, exist_ok=True)
        SECRET_PATH.write_text(secrets.token_hex(32), encoding="utf-8")
        SECRET_PATH.chmod(0o600)
    return bytes.fromhex(SECRET_PATH.read_text(encoding="utf-8").strip())


def set_password(name: str, password: str) -> bool:
    """Add a user or replace their password in config.toml. Returns True if the user already existed."""
    text = _read()
    CONFIG_PATH.chmod(0o600)  # now holds password hashes
    line = f'password = "{hash_password(password)}"'
    header = re.compile(rf"^\[users\.{re.escape(name)}\]\s*$", re.M)
    m = header.search(text)
    if not m:
        CONFIG_PATH.write_text(text.rstrip("\n") + f"\n\n[users.{name}]\n{line}\n", encoding="utf-8")
        return False
    # replace the password line inside this user's section (up to the next header)
    end = re.compile(r"^\[", re.M).search(text, m.end())
    stop = end.start() if end else len(text)
    section = text[m.end() : stop]
    new, n = re.subn(r"^password\s*=.*$", line.replace("\\", "\\\\"), section, count=1, flags=re.M)
    if not n:
        new = f"\n{line}" + section
    CONFIG_PATH.write_text(text[: m.end()] + new + text[stop:], encoding="utf-8")
    return True
