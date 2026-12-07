import pytest

from reel2text import export, obsidian

from .conftest import ANALYSIS, make_reel


def test_text_with_analysis_short_and_full():
    r = make_reel()
    short = export.as_text(r, ANALYSIS, full=False)
    assert short.startswith("Test title\n\nShort summary.")
    assert "• One" in short and "★★★★☆ Useful." in short
    assert "☐ Try it — Do the thing once." in short
    assert "Hello world" not in short
    assert short.rstrip().endswith("@someone: https://www.instagram.com/p/ABCDE12345/")

    full = export.as_text(r, ANALYSIS, full=True)
    assert "— Transcript —\nHello world" in full and "— On-screen text —\nTITLE" in full
    assert "— Caption —\nCaption text" in full


def test_text_without_analysis_has_sources():
    out = export.as_text(make_reel(has_speech=False, transcript=""), None, full=False)
    assert out.startswith("@someone — Instagram")
    assert "Transcript" not in out and "On-screen text" in out


def test_markdown_and_localized_labels():
    md = export.as_text(make_reel(language="ru"), {**ANALYSIS, "language": "ru"}, full=True, md=True)
    assert md.startswith("# Test title") and "- One" in md and "- [ ] Try it" in md
    assert "## Транскрипт" in md and "## Текст на экране" in md
    assert "[@someone — Instagram](https://www.instagram.com/p/ABCDE12345/)" in md


def test_build_note_follows_template():
    note = obsidian.build_note(make_reel(), "Title", "Body text", ["00 Work"], "00 Video", "pl")
    lines = note.splitlines()
    assert lines[0].isdigit() and len(lines[0]) == 12  # YYYYMMDDHHmm id
    assert "# Title" in note and "Body text" in note
    assert "> [!quote]- Transkrypcja\n> Hello world" in note
    assert "# Zero-Links\n- [[00 Video]]\n- [[00 Work]]" in note
    assert "- [@someone — Instagram](https://www.instagram.com/p/ABCDE12345/)" in note
    assert "- [Some One (@someone)](https://www.instagram.com/someone/)" in note
    assert "# Links\n- [[@someone|Some One]]\n---" in note


def test_author_link():
    assert obsidian.author_link("patrox", "patroX") == "[[@patrox|patroX]]"
    assert obsidian.author_link("jane", "jane") == "[[@jane]]"
    assert obsidian.author_link("jane", "") == "[[@jane]]"
    assert obsidian.author_link("jane", "A | B [x] #1") == "[[@jane|A B x 1]]"
    assert obsidian.author_link("unknown", "Someone") is None


def test_find_note_anywhere_in_vault(tmp_path):
    (tmp_path / "Archive" / "2026").mkdir(parents=True)
    (tmp_path / ".trash").mkdir()
    (tmp_path / "other.md").write_text("[x](https://www.instagram.com/p/ABCDE123456/)", encoding="utf-8")
    (tmp_path / ".trash" / "old.md").write_text("https://www.instagram.com/p/ABCDE12345/", encoding="utf-8")
    assert obsidian.find_note(tmp_path, "ABCDE12345") is None  # longer code and a trashed note don't count
    moved = tmp_path / "Archive" / "2026" / "Note.md"
    moved.write_text("- [@a — Instagram](https://www.instagram.com/someone/reel/ABCDE12345/?igsh=x)", encoding="utf-8")
    assert obsidian.find_note(tmp_path, "ABCDE12345") == moved
    (tmp_path / "s.md").write_text("https://youtube.com/shorts/BGQWPY4IigY?si=1", encoding="utf-8")
    assert obsidian.find_note(tmp_path, "yt_BGQWPY4IigY") == tmp_path / "s.md"


def test_save_note_sanitizes_and_never_overwrites(tmp_path):
    p = obsidian.save_note(tmp_path, "Inbox", 'Q&A: 1:1 "tips" / [x]?', "content")
    assert p == tmp_path / "Inbox" / "Q&A - 1 -1 tips  x.md"
    assert p.read_text(encoding="utf-8") == "content"
    with pytest.raises(FileExistsError):
        obsidian.save_note(tmp_path, "Inbox", 'Q&A: 1:1 "tips" / [x]?', "other")
    assert p.read_text(encoding="utf-8") == "content"


def test_save_note_stays_inside_vault(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    with pytest.raises(ValueError):
        obsidian.save_note(vault, "../outside", "t", "c")
    assert not (tmp_path / "outside").exists()


def test_hubs_skip_system_folders(tmp_path):
    for rel in ["00 Work.md", "Z/00 Health.md", "00 Video.md", ".trash/00 Old.md", "Templates/00 Tpl.md", "Note.md"]:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("", encoding="utf-8")
    assert obsidian.hubs(tmp_path, "00 Video") == ["00 Health", "00 Work"]
