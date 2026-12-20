"""Font glyph coverage evidence on synthetic Ren'Py games; no game is started."""

import asyncio
import builtins
import json
import os
from hashlib import sha256
from pathlib import Path

import pytest
from test_font_cmap import collection, otf, ttf, with_cmap
from test_renpy_archive import archive
from test_renpy_export import fixture_paths
from test_renpy_scripts import approve, fixture

from unitytranslator import font_cmap, font_coverage
from unitytranslator.application import ApplicationSession
from unitytranslator.discovery import extract_to_project
from unitytranslator.editor_drafts import EditorDraftStore
from unitytranslator.font_coverage import (
    TARGET_LETTERS,
    check,
    letters_valid,
    safe_text,
    summary,
    target_letters,
    visible_characters,
)
from unitytranslator.repository import ProjectRepository

ASCII = "".join(map(chr, range(0x21, 0x7F)))
TURKISH = TARGET_LETTERS["tr"]
# Synthetic fixture, not game data: script lines that name font files.
SOURCE = '''# Synthetic fixture, not game data.
define e = Character(_("Example"))
define gui.text_font = "fonts/partial.otf"
define gone_font = "Gone.ttf"
define engine_font = "DejaVuSans.ttf"
define inner_font = "fonts/inside.ttf"
define escaped = "{{font=fonts/bad.ttf}"
# "fonts/bad.ttf" in a comment is not a reference.
label start:
    e "{font=fonts/full.ttf}Bold{/font} line."
    e "{font=[name]}Dynamic{/font} line."
    "Café."
    "Plain line."
    return
'''


def files(root: Path) -> dict[str, tuple[int, str]]:
    return {
        path.relative_to(root).as_posix(): (
            path.stat().st_size, sha256(path.read_bytes()).hexdigest(),
        ) for path in sorted(root.rglob("*")) if path.is_file()
    }


@pytest.fixture
def game(tmp_path):
    paths, _ = fixture(tmp_path, SOURCE)
    root = paths.game
    fonts = root / "game/fonts"
    fonts.mkdir()
    (fonts / "full.ttf").write_bytes(ttf(ASCII + TURKISH + "é漢"))
    (fonts / "partial.otf").write_bytes(otf(ASCII + "çÇıöÖüÜ"))
    (fonts / "bad.ttf").write_bytes(b"\x00\x01\x00\x00" + b"\xff" * 40)
    (root / "renpy/common").mkdir(parents=True)
    (root / "renpy/common/DejaVuSans.ttf").write_bytes(ttf(ASCII + TURKISH + "é"))
    archive(root / "game/data.rpa", {
        "fonts/inside.ttf": ttf(ASCII), "fonts/huge.ttf": ttf(ASCII + TURKISH),
    })
    extract_to_project(paths, "game/script.rpy")
    with ProjectRepository(paths) as repo:
        approve(repo, "Café.", "Kafé ş 漢.")
        row = next(r for r in repo.page() if r["source_text"] == "Plain line.")
        EditorDraftStore(repo).put(row["unit_id"], row["source_revision"], row["version"],
                                   "Düz satır ğ.")
    return paths


def by_path(report):
    return {font["path"]: font for font in report["fonts"]}


def test_letter_table_is_valid_and_chosen_by_project_target_language():
    assert letters_valid(TARGET_LETTERS)
    assert len(TARGET_LETTERS["ru"]) == len(TARGET_LETTERS["uk"]) == 66
    assert not letters_valid({"tr": "çÇç"}) and not letters_valid({"tr": "ca"})
    assert not letters_valid({"tr": "c\u0327"}) and not letters_valid({"TR": "ç"})
    assert target_letters("tr") == "çÇğĞıİöÖşŞüÜ"
    assert target_letters("pt-BR") == TARGET_LETTERS["pt"]
    assert target_letters("en") == "" and target_letters("zh-CN") is None


def test_report_lists_missing_letters_new_characters_and_static_references(game, monkeypatch):
    monkeypatch.setattr(font_coverage, "MAX_MEMBER", len(ttf(ASCII)))
    before = files(game.game)
    with ProjectRepository(game) as repo:
        assert repo.target_language == "tr"
        report = check(repo)
    assert files(game.game) == before
    assert report["status"] == "checked" and report["target_language"] == "tr"
    assert report["letters"] == {"version": "letters-v1", "language": "tr",
                                 "characters": TURKISH, "fixed": True}
    assert report["needed"]["texts"] == {
        "approved": 1, "candidates": 0, "drafts": 1, "stale_drafts": 0,
    }
    fonts = by_path(report)
    assert set(fonts) == {
        "game/fonts/bad.ttf", "game/fonts/full.ttf", "game/fonts/partial.otf",
        "game/data.rpa:fonts/huge.ttf", "game/data.rpa:fonts/inside.ttf",
        "renpy/common/DejaVuSans.ttf",
    }
    assert fonts["game/fonts/full.ttf"]["status"] == "covered"
    partial = fonts["game/fonts/partial.otf"]
    assert partial["status"] == "lacking"
    face = partial["faces"][0]
    assert face["missing_letters"] == "ĞğİŞş"
    assert face["missing_new"] == "漢" and face["missing_new_count"] == 1
    assert face["missing_in_source_count"] == 1  # é: the original text needs it too.
    assert partial["references"] == [{
        "file": "script.rpy", "container": "game/script.rpy", "line": 3, "kind": "literal",
        "match": "path",
    }]
    assert fonts["game/fonts/full.ttf"]["references"][0]["kind"] == "font_tag"
    assert fonts["game/fonts/bad.ttf"]["status"] == "unreadable"
    assert fonts["game/fonts/bad.ttf"]["reference_count"] == 0
    inside = fonts["game/data.rpa:fonts/inside.ttf"]
    assert inside["status"] == "lacking" and inside["origin"] == "archive"
    assert inside["references"][0]["line"] == 6
    huge = fonts["game/data.rpa:fonts/huge.ttf"]
    assert (huge["status"], huge["reason"]) == ("not_checked", "archive_member_too_large")
    engine = fonts["renpy/common/DejaVuSans.ttf"]
    assert engine["origin"] == "engine" and engine["references"][0]["line"] == 5
    references = report["references"]
    assert references["unresolved_count"] == 1
    assert references["unresolved"][0]["text"] == "Gone.ttf"
    assert references["dynamic_count"] == 1 and references["dynamic"][0]["line"] == 11
    view = summary(report)
    assert (view["game_fonts"], view["engine_fonts"], view["found"]) == (3, 1, 6)
    assert view["lacking_count"] == 3 and view["unreadable"] == 1 and view["not_checked"] == 1
    # Equal reference counts sort by path; unresolved and dynamic text never appears.
    assert [font["path"] for font in view["lacking"]] == [
        "game/data.rpa:fonts/inside.ttf", "game/fonts/partial.otf",
        "renpy/common/DejaVuSans.ttf",
    ]
    assert view["lacking"][1] == {
        "path": "game/fonts/partial.otf", "origin": "game",
        "characters": ["Ğ", "ğ", "İ", "Ş", "ş", "漢"], "more_characters": False,
        "location": "script.rpy:3", "reference_count": 1,
    }
    assert "Gone" not in json.dumps(view)


def test_desktop_command_writes_only_a_project_report(game):
    session = ApplicationSession()
    before = files(game.game)

    async def run():
        await session.dispatch("open", {"game": str(game.game), "project": str(game.project)})
        try:
            with pytest.raises(ValueError, match="Project changed"):
                await session.dispatch("font_coverage", {"project_id": "other"})
            return await session.dispatch("font_coverage", {
                "project_id": session.repo.project_id, "request_token": "t1",
            })
        finally:
            await session.close()

    result = asyncio.run(run())
    assert result["request_token"] == "t1" and result["status"] == "checked"
    report = Path(result["report"])
    assert report.parent == game.project / "snapshots" and report.name.startswith("font-coverage-")
    text = report.read_text(encoding="utf-8")
    assert json.loads(text)["format"] == "unitytranslator-font-coverage"
    assert "Kafé" not in text and "Düz" not in text  # Characters only, never texts.
    assert files(game.game) == before


def test_unity_project_is_not_checked_without_opening_files(game, monkeypatch):
    with ProjectRepository(game) as repo:
        repo.db.execute("UPDATE source_descriptors SET adapter_id='i2'")

        def refuse(*args, **kwargs):
            raise AssertionError("no file may be opened")

        monkeypatch.setattr(builtins, "open", refuse)
        monkeypatch.setattr(os, "scandir", refuse)
        monkeypatch.setattr(Path, "open", refuse)
        report = check(repo)
        monkeypatch.undo()
    assert (report["status"], report["reason"]) == ("not_checked", "unity_fonts_in_assets")
    assert report["fonts"] == []


def test_template_projects_check_fonts_without_script_references(tmp_path):
    paths = fixture_paths(tmp_path)
    (paths.game / "game/fonts").mkdir()
    (paths.game / "game/fonts/menu.ttf").write_bytes(ttf(ASCII))
    with ProjectRepository(paths) as repo:
        report = check(repo)
    assert report["references"] == {"status": "unavailable", "reason": "template_input"}
    assert by_path(report)["game/fonts/menu.ttf"]["status"] == "lacking"


def test_missing_game_folder_is_not_checked(game, tmp_path):
    with ProjectRepository(game) as repo:
        repo.paths.game = tmp_path / "moved-away"
        report = check(repo)
    assert (report["status"], report["reason"]) == ("not_checked", "game_unavailable")


def test_untrusted_names_are_escaped_and_bounded(game):
    hostile = "{0}{x.__class__}\u202ename.ttf"
    (game.game / "game/fonts" / hostile).write_bytes(b"not a font")
    with ProjectRepository(game) as repo:
        report = check(repo)
    path = next(font["path"] for font in report["fonts"] if "class" in font["path"])
    assert "\u202e" not in path and "\\u202e" in path and path.startswith("game/fonts/{0}")
    assert safe_text("x" * 1000).endswith("…") and len(safe_text("x" * 1000)) == 260
    assert visible_characters([ord("ş"), 0xA0, 0x307]) == ["ş", "U+00A0", "U+0307"]


def test_a_loose_font_wins_over_the_same_archive_member(game):
    # Ren'Py opens a loose game file before searching archives.
    (game.game / "game/fonts/inside.ttf").write_bytes(ttf(ASCII + TURKISH))
    with ProjectRepository(game) as repo:
        report = check(repo)
    fonts = by_path(report)
    loose = fonts["game/fonts/inside.ttf"]
    assert loose["reference_count"] == 1 and loose["references"][0]["line"] == 6
    assert loose["references"][0]["match"] == "path"
    assert fonts["game/data.rpa:fonts/inside.ttf"]["reference_count"] == 0
    assert report["references"]["unresolved_count"] == 1  # Only Gone.ttf.


def test_stale_drafts_are_counted_but_not_used(game):
    with ProjectRepository(game) as repo:
        repo.db.execute("UPDATE editor_drafts SET source_revision=("
                        "SELECT id FROM source_revisions WHERE source_text='Café.')")
        report = check(repo)
    assert report["needed"]["texts"]["stale_drafts"] == 1
    assert report["needed"]["texts"]["drafts"] == 0


def test_font_and_entry_limits_are_reported(game, monkeypatch):
    monkeypatch.setattr(font_coverage, "MAX_FONTS", 2)
    with ProjectRepository(game) as repo:
        report = check(repo)
    assert report["limits"]["font_limit"] is True
    assert sum(font["reason"] == "limit" for font in report["fonts"]) == 4


def test_a_collection_is_covered_only_when_every_face_was_read(tmp_path, monkeypatch):
    # Synthetic fixture, not game data: "1@" names the second face of a collection.
    source = ('define first = "fonts/pair.ttc"\ndefine second = "1@fonts/named.ttc"\n'
              'label start:\n    "Plain line."\n    return\n')
    paths, _ = fixture(tmp_path, source)
    fonts = paths.game / "game/fonts"
    fonts.mkdir()
    good = ttf(ASCII + TURKISH)
    symbol = with_cmap(good, [(3, 0, 4, {0xF061: "u00061"})])  # No Unicode map.
    (fonts / "pair.ttc").write_bytes(collection(symbol, good))
    (fonts / "named.ttc").write_bytes(collection(symbol, good))
    (fonts / "many.ttc").write_bytes(collection(good, good))
    extract_to_project(paths, "game/script.rpy")
    with ProjectRepository(paths) as repo:
        report = check(repo)
    found = by_path(report)
    pair = found["game/fonts/pair.ttc"]
    assert (pair["status"], pair["reason"]) == ("partial", "faces_unknown")
    assert [(face["index"], face["status"], face["reason"]) for face in pair["faces"]] == [
        (0, "unknown", "no_unicode_cmap"), (1, "read", None),
    ]
    assert pair["named_faces"] == [0] and found["game/fonts/named.ttc"]["named_faces"] == [1]
    assert found["game/fonts/many.ttc"]["status"] == "covered"
    view = summary(report)
    # Face 0 decides for pair.ttc; the "1@" reference decides for named.ttc.
    assert (view["game_fonts"], view["unreadable"], view["lacking_count"]) == (2, 1, 0)
    assert view["limits_reached"] is False

    monkeypatch.setattr(font_cmap, "MAX_FACES_CHECKED", 1)
    with ProjectRepository(paths) as repo:
        report = check(repo)
    many = by_path(report)["game/fonts/many.ttc"]
    assert (many["status"], many["reason"]) == ("partial", "faces_not_checked")
    assert many["faces_total"] == 2 and len(many["faces"]) == 1
    view = summary(report)
    # named.ttc: the face its "1@" reference opens was not read.
    assert (view["game_fonts"], view["unreadable"], view["not_checked"]) == (1, 1, 1)


def test_caps_bound_listed_entries_archives_and_time(tmp_path, monkeypatch):
    paths, _ = fixture(tmp_path, 'label start:\n    "Plain line."\n    return\n')
    for number in range(3):
        archive(paths.game / f"game/a{number}.rpa",
                {f"f/{i:02d}.ttf": b"x" for i in range(10)})
    extract_to_project(paths, "game/script.rpy")
    for name, value in (("MAX_FONTS", 4), ("MAX_LIMIT_SAMPLE", 2),
                        ("MAX_ARCHIVE_FONTS", 3), ("MAX_ARCHIVES", 2)):
        monkeypatch.setattr(font_coverage, name, value)
    with ProjectRepository(paths) as repo:
        report = check(repo)
    assert len(report["fonts"]) == 6  # MAX_FONTS listed plus a bounded sample.
    assert report["omitted_fonts"] == {"limit": 14}
    limits = report["limits"]
    assert (limits["fonts_not_listed"], limits["archives_not_indexed"]) == (14, 1)
    assert limits["font_limit"] is True and limits["archive_limit"] is True
    assert not any("a2.rpa" in font["path"] for font in report["fonts"])
    view = summary(report)
    assert (view["found"], view["unreadable"], view["not_checked"]) == (20, 4, 16)
    assert view["limits_reached"] is True

    monkeypatch.setattr(font_coverage, "MAX_ENTRIES", 1)
    with ProjectRepository(paths) as repo:
        report = check(repo)
    assert report["limits"]["entry_limit"] is True
    assert len(report["fonts"]) <= 3  # At most the one archive listed before the limit.

    monkeypatch.setattr(font_coverage, "MAX_ENTRIES", 200_000)
    monkeypatch.setattr(font_coverage, "MAX_SECONDS", -1.0)
    with ProjectRepository(paths) as repo:
        report = check(repo)
    assert report["limits"]["time_limit"] is True and report["fonts"] == []
    assert report["references"]["complete"] is False
    assert summary(report)["limits_reached"] is True


def test_faces_read_per_check_are_capped(game, monkeypatch):
    monkeypatch.setattr(font_coverage, "MAX_FACES_TOTAL", 2)
    with ProjectRepository(game) as repo:
        report = check(repo)
    assert report["limits"]["font_limit"] is True
    assert sum(len(font["faces"]) for font in report["fonts"]) == 2
    assert any(font["reason"] == "limit" for font in report["fonts"])


def test_junctions_are_not_followed(game, tmp_path):
    winapi = pytest.importorskip("_winapi")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "elsewhere.ttf").write_bytes(ttf(ASCII))
    winapi.CreateJunction(str(outside), str(game.game / "game/linked"))
    with ProjectRepository(game) as repo:
        report = check(repo)
    assert report["limits"]["skipped_links"] == 1
    assert not any("elsewhere" in font["path"] for font in report["fonts"])


def test_a_file_replaced_between_scan_and_open_is_not_read(game, monkeypatch):
    real = os.lstat

    def moved(path, *args, **kwargs):
        status = real(path, *args, **kwargs)
        if str(path).endswith("partial.otf"):
            return os.stat_result((status.st_mode, status.st_ino + 1, *tuple(status)[2:]))
        return status

    monkeypatch.setattr(font_coverage.os, "lstat", moved)
    with ProjectRepository(game) as repo:
        report = check(repo)
    partial = by_path(report)["game/fonts/partial.otf"]
    assert (partial["status"], partial["reason"]) == ("not_checked", "changed")


def test_window_button_submits_shows_plain_text_and_clears_stale_results(monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QMessageBox

    from unitytranslator.ui.i18n import tr
    from unitytranslator.ui.window import FONT_TEXT_COMMANDS, MainWindow

    QApplication.instance() or QApplication([])
    window = MainWindow()
    sent = []
    monkeypatch.setattr(window.bridge, "submit",
                        lambda command, data=None: sent.append((command, data)))
    try:
        assert window.renpy_export_group.isHidden()  # Shown only for Ren'Py projects.
        assert window.font_check_button.parent() is window.renpy_export_group
        window.request_font_check()
        assert sent == []  # Nothing is read without an open Ren'Py project.
        window.project_open, window.renpy_available = True, True
        window.current_project_id = "p1"
        window.request_font_check()
        (command, data), = sent
        assert command == "font_coverage" and data["project_id"] == "p1"
        token = data["request_token"]
        assert window.font_check_label.textFormat() == Qt.TextFormat.PlainText
        hostile = "game/fonts/<b>{0}{x.__class__}\\u202e.ttf"
        result = {
            "project_id": "p1", "request_token": token, "status": "checked",
            "target_language": "tr", "game_fonts": 2, "engine_fonts": 1, "lacking_count": 9,
            "unreadable": 1, "not_checked": 0, "found": 3, "report": "C:/r/font.json",
            "lacking": [{"path": hostile, "characters": ["ş", "U+0307"],
                         "more_characters": True, "location": "gui.rpy:3",
                         "reference_count": 1, "origin": "game"}] * 9,
        }
        window.completed("font_coverage", {**result, "request_token": "old"})
        assert window.font_check_label.text() == tr("Checking game fonts…")
        window.completed("font_coverage", result)
        text = window.font_check_label.text()
        assert text.count(hostile) == 8 and "ş U+0307…" in text and "gui.rpy:3" in text
        assert tr("and {count} more fonts; see the report.", count="1") in text
        limited = tr("Check limits were reached: some font files or archives were not read. "
                     "See the report.")
        assert limited not in text
        window.request_font_check()
        window.completed("font_coverage", {
            **result, "limits_reached": True, "request_token": sent[-1][1]["request_token"],
        })
        assert limited in window.font_check_label.text()
        window.completed("edit", {})
        assert window.font_check_label.text() == "" and window.font_check_token is None
        window.request_font_check()
        window.completed("edit", {})
        late = {**result, "request_token": sent[-1][1]["request_token"]}
        window.completed("font_coverage", late)
        assert window.font_check_label.text() == ""  # A check started before an edit is dropped.
        assert {"approve_all", "run_job", "extract", "policy_template_apply"} <= (
            FONT_TEXT_COMMANDS
        )
        window.request_font_check()
        window.completed("font_coverage", {**result, "request_token": sent[-1][1]["request_token"]})
        assert window.font_check_label.text()
        window.request_font_check()
        window.completed("font_coverage", {
            "project_id": "p1", "request_token": sent[-1][1]["request_token"],
            "status": "not_checked", "reason": "game_unavailable", "report": "C:/r/font.json",
        })
        assert window.font_check_label.text() == (
            tr("The game folder is not available.") + "\n"
            + tr("Fonts were not checked. Report: {path}", path="C:/r/font.json")
        )
        monkeypatch.setattr(QMessageBox, "warning", lambda *args: None)
        window.request_font_check()
        window.failed("font_coverage", "Checked failure.")
        assert window.font_check_label.text() == "Checked failure."
        window.clear_font_check()
        window.failed("font_coverage", "Late failure.")  # A dropped check stays cleared.
        assert window.font_check_label.text() == ""
        window.request_font_check()
        window.completed("font_coverage", {**result, "request_token": sent[-1][1]["request_token"]})
        controller = next(c for c in window.page_controllers.controllers
                          if "open" in c.COMMANDS)
        controller.opened("open", {"project_id": "p2", "source_language": "en",
                                   "target_language": "tr"})
        assert window.font_check_label.text() == "" and window.font_check_token is None
    finally:
        window.close()
