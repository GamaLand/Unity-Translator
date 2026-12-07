"""Glossary page: detect, confirm and save fixed control markers; review flags breaks."""

import os
from pathlib import Path

import pytest
from test_control_markers import MARKERS, marker_project
from test_ui import wait_for

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from unitytranslator.repository import ProjectRepository  # noqa: E402
from unitytranslator.ui.i18n import localized_issue_label, tr  # noqa: E402
from unitytranslator.ui.window import MainWindow, ReviewModel  # noqa: E402


def test_detected_candidates_are_saved_only_on_explicit_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = QApplication.instance() or QApplication([])
    paths = marker_project(tmp_path)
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
    try:
        wait_for(app, lambda: window.project_open and window.review_model.rowCount() == 4)
        window.bridge.submit("control_marker_candidates", {})
        wait_for(app, lambda: window.control_marker_table.rowCount() == 2)
        assert shown == [tr(
            "{p0} candidates found in {p1} verified script files; {p2} were added to the "
            "table. Check the evidence and records of each row, remove rows that are not "
            "control markers, then save. Nothing has been saved yet.",
            p0="2", p1="1", p2="2",
        )]
        assert {m["literal"]: m["role"] for m in window.control_marker_rows()} == {
            " (disabled)": "suffix", " (tooltip)": "separator",
        }
        assert window.control_marker_state.text() == tr("No control markers are active.")
        window.save_control_markers()
        wait_for(app, lambda: window.control_marker_state.text() != tr(
            "No control markers are active."
        ))
        assert window.control_marker_table.rowCount() == 2
        assert window.control_marker_table.item(0, 2).text() == tr("Saved marker")
        assert errors == []
    finally:
        window.close()
        wait_for(app, lambda: window.backend_closed)
    with ProjectRepository(paths) as repo:
        assert repo.control_markers() == MARKERS


def test_review_rows_show_a_live_control_marker_break() -> None:
    QApplication.instance() or QApplication([])
    model = ReviewModel()
    model.rows = [{"issues_json": "[]", "control_marker_mismatch": True}]
    column = next(i for i, (key, _) in enumerate(model.columns) if key == "issues_json")
    text = model.data(model.index(0, column), Qt.ItemDataRole.DisplayRole)
    assert text == localized_issue_label("control_marker_mismatch")
    assert text == tr("A fixed control marker was changed, moved, removed or added")
