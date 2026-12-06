import re
import stat
import sys

from reel2text import config


def test_template_created_private(cfg_path):
    c = config.load()
    assert cfg_path.exists()
    if sys.platform != "win32":  # Windows has no POSIX permission bits
        assert stat.S_IMODE(cfg_path.stat().st_mode) == 0o600
    assert not c.auth
    assert c.local.folders == ["Inbox", "Z-Core"]
    assert c.local.vault is None and c.local.todoist_token is None


def test_password_hash_roundtrip():
    h = config.hash_password("correct horse")
    assert h.startswith("scrypt$") and "correct horse" not in h
    assert config.check_password("correct horse", h)
    assert not config.check_password("wrong", h)
    assert not config.check_password("x", "garbage")
    assert config.hash_password("same") != config.hash_password("same")  # salted


def test_set_password_adds_and_replaces(cfg_path):
    assert config.set_password("alex", "first-pw") is False
    assert config.set_password("wife", "her-pw") is False
    cfg_path.write_text(
        cfg_path.read_text(encoding="utf-8") + '\n[users.alex.todoist]\ntoken = "t-alex"\n', encoding="utf-8"
    )
    assert config.set_password("alex", "second-pw") is True

    c = config.load()
    assert c.auth and set(c.users) == {"alex", "wife"}
    assert config.check_password("second-pw", c.users["alex"].password)
    assert not config.check_password("first-pw", c.users["alex"].password)
    assert config.check_password("her-pw", c.users["wife"].password)
    assert c.users["alex"].todoist_token == "t-alex"
    assert c.users["wife"].todoist_token is None and c.users["wife"].vault is None
    assert len(re.findall(r"^\[users\.alex\]$", cfg_path.read_text(encoding="utf-8"), re.M)) == 1


def test_user_obsidian_and_invalid_users(cfg_path, tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    cfg_path.write_text(
        f'[users.alex]\npassword = "{config.hash_password("pw")}"\n'
        f'[users.alex.obsidian]\nvault = \'{vault}\'\nfolders = ["A", "B"]\n'
        "[users.nopass]\n"  # no password: ignored
        f'[users."Bad Name"]\npassword = "{config.hash_password("pw")}"\n'  # invalid name: ignored
        '[obsidian]\nvault = "/does/not/exist"\n',
        encoding="utf-8",
    )
    c = config.load()
    assert set(c.users) == {"alex"}
    assert c.users["alex"].vault == vault and c.users["alex"].folders == ["A", "B"]
    assert c.local.vault is None  # missing folder is treated as not configured


def test_env_token_only_for_single_user(cfg_path, monkeypatch):
    monkeypatch.setenv("TODOIST_API_TOKEN", "env-token")
    config.set_password("wife", "pw-wife")
    c = config.load()
    assert c.local.todoist_token == "env-token"
    assert c.users["wife"].todoist_token is None


def test_session_secret_is_stable(cfg_path):
    assert config.session_secret() == config.session_secret()
    assert len(config.session_secret()) == 32
