"""Glossary page: find, confirm and save presentation-only tags; v7 review labels."""

import os
from pathlib import Path

import pytest
from test_presentation_tags import tag_project
from test_ui import wait_for

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from unitytranslator.presentation_tags import MAX_TAGS, validated  # noqa: E402
from unitytranslator.repository import ProjectRepository  # noqa: E402
from unitytranslator.ui.i18n import localized_issue_label, tr  # noqa: E402
from unitytranslator.ui.window import MainWindow, ReviewModel  # noqa: E402
from unitytranslator.validation import TAG_SPAN_REVIEW, V7_REVIEW_CODES, issue_label  # noqa: E402


def test_found_tags_are_saved_only_on_explicit_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = QApplication.instance() or QApplication([])
    paths = tag_project(tmp_path)
    shown: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "information", lambda parent, title, text: shown.append(text),
    )
    window = MainWindow()
    errors = []
    window.bridge.failed.disconnect(window.failed)
    window.bridge.failed.connect(lambda command, error: errors.append((command, error)))
    window.game_path.setText(str(paths.game))
    window.project_path.setText(str(paths.project))
    window.show()
    window.open_project()
    inactive = tr("No presentation-only tags are active.")
    try:
        wait_for(app, lambda: window.project_open and window.review_model.rowCount() == 5)
        window.bridge.submit("presentation_tag_candidates", {})
        wait_for(app, lambda: window.presentation_tag_table.rowCount() == 2)
        assert shown == [tr(
            "{p0} custom tags found in {p1} Ren'Py records; {p2} were added to the table. "
            "Keep only tags that change appearance and never the words, remove the "
            "others, then save. Nothing has been saved yet.",
            p0="2", p1="3", p2="2",
        )]
        assert window.presentation_tag_rows() == ["menu_red", "shake"]
        assert window.presentation_tag_table.item(0, 1).text() == tr(
            "{p0} records ({p1} tags)", p0="2", p1="3",
        )
        assert window.presentation_tag_state.text() == inactive  # Finding saves nothing.
        window.presentation_tag_table.removeRow(1)
        window.save_presentation_tags()
        wait_for(app, lambda: window.presentation_tag_state.text() != inactive)
        state = window.presentation_tag_state.text()
        assert window.presentation_tag_rows() == ["menu_red"]
        assert window.presentation_tag_table.item(0, 1).text() == tr("Saved tag")
        assert errors == []
    finally:
        window.close()
        wait_for(app, lambda: window.backend_closed)
    with ProjectRepository(paths) as repo:
        version = repo.presentation_tag_version()
        assert version is not None and repo.presentation_tags() == ("menu_red",)
    assert state == tr(
        "{p0} presentation-only tags are active (version {p1}).", p0="1", p1=version[:12],
    )


def test_found_tags_never_exceed_the_policy_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    app = QApplication.instance() or QApplication([])
    shown: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "information", lambda parent, title, text: shown.append(text),
    )
    window = MainWindow()
    try:
        window.add_presentation_tag({"name": "kept"})
        candidates = [
            {"name": f"tag{index}", "records": 80 - index, "occurrences": 80 - index}
            for index in range(MAX_TAGS + 6)
        ]
        window.show_presentation_tag_candidates(
            {"candidates": candidates, "records": 90},
        )
        assert window.presentation_tag_table.rowCount() == MAX_TAGS
        rows = window.presentation_tag_rows()
        assert rows[0] == "kept" and rows[-1] == f"tag{MAX_TAGS - 2}"
        assert shown == [tr(
            "{p0} custom tags found in {p1} Ren'Py records; {p2} were added to the table. "
            "Keep only tags that change appearance and never the words, remove the "
            "others, then save. Nothing has been saved yet.",
            p0=f"{MAX_TAGS + 6}", p1="90", p2=f"{MAX_TAGS - 1}",
        ) + " " + tr(
            "A policy holds at most {p0} tags, so {p1} less frequent candidates were "
            "not added; remove rows to add others.",
            p0=f"{MAX_TAGS}", p1="7",
        )]
        assert validated(rows) == tuple(sorted(rows))  # the table can be saved
    finally:
        window.close()
        wait_for(app, lambda: window.backend_closed)


def test_review_rows_show_localized_v7_labels() -> None:
    QApplication.instance() or QApplication([])
    model = ReviewModel()
    model.rows = [{"issues_json": f'["{TAG_SPAN_REVIEW}"]'}]
    column = next(i for i, (key, _) in enumerate(model.columns) if key == "issues_json")
    text = model.data(model.index(0, column), Qt.ItemDataRole.DisplayRole)
    assert text == tr("Text moved into, out of or around a tag span: review")
    for code in V7_REVIEW_CODES:
        assert localized_issue_label(code) == tr(issue_label(code))
