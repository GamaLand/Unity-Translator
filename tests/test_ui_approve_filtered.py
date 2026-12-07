"""Review > Bulk actions > Approve filtered translations: options, typed phrase, scope."""

import os
from pathlib import Path
from typing import Any

import pytest
from test_approve_filtered import RECORDS, line, translate
from test_ui import wait_for

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox  # noqa: E402

from unitytranslator.filesystem import ProjectPaths  # noqa: E402
from unitytranslator.repository import MAX_FILTER_TEXT, ProjectRepository  # noqa: E402
from unitytranslator.review_selection import canonical_all_confirmation  # noqa: E402
from unitytranslator.ui.i18n import tr  # noqa: E402
from unitytranslator.ui.window import (  # noqa: E402
    FilteredApprovalDialog,
    FilteredApprovalOptionsDialog,
    MainWindow,
)


def explicitly_enabled(window: MainWindow) -> bool:
    """The button's own state; a closed project also disables its parent page."""
    return not window.bulk_review_button.testAttribute(Qt.WidgetAttribute.WA_ForceDisabled)


def preview_result(data: dict[str, Any], **changes: Any) -> dict[str, Any]:
    exclusions = dict.fromkeys((
        "already_approved", "untranslated", "queued", "draft", "other", "needs_review",
        "reviewer_flagged", "format",
    ), 0)
    exclusions.update(needs_review=4, reviewer_flagged=1)
    return {
        **data, "token": "server", "count": 12, "total": 17, "excluded": 5,
        "exclusions": exclusions, "paused_queued": 0,
        "options": data["options"] | {"include_reviewer_flagged": False},
        "samples": [{"key": "dialogue/start/1", "source": "Hello", "translation": "Merhaba"}],
        **changes,
    }


def approve_typed(shown: list[str]):
    def run(self: FilteredApprovalDialog) -> int:
        shown.append(self.note.text())
        shown.append(self.samples.toPlainText())
        assert not self.confirm.isEnabled()
        self.acknowledge.setChecked(True)
        self.advance()
        assert self.stage == 2 and self.windowTitle() == tr(
            "Approve filtered translations · 2 / 2"
        )
        self.confirmation.setText(self.phrase + " ")
        assert not self.confirm.isEnabled()
        self.confirmation.setText(self.phrase)
        self.advance()
        return int(self.result())

    return run


def test_menu_sends_filters_and_options_and_typed_confirmation(monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    try:
        submitted: list[tuple[Any, ...]] = []
        with monkeypatch.context() as patch:
            patch.setattr(window.bridge, "submit", lambda *args: submitted.append(args))
            window.project_open = True
            window.current_project_id = "synthetic-project"
            window.file_prefix_filter.setText(" game\\script ")
            window.key_prefix_filter.setText("dialogue/start")
            window.speaker_filter.setText("narrator")
            window.origin_filter.setCurrentIndex(
                window.origin_filter.findData("translation_memory")
            )
            window.local_review_filter.setCurrentIndex(
                window.local_review_filter.findData("clean")
            )
            assert window.matching_review_filters() == {
                "search": "", "status": None, "category": None, "affected": False,
                "file_prefix": "game/script", "key_prefix": "dialogue/start",
                "speaker": "narrator", "origin": "translation_memory", "local_review": "clean",
            }
            window.refresh()
            command, page = submitted[-1]
            assert command == "page" and page["speaker"] == "narrator"
            # The free-text search stays unbounded; only the new text filters are capped.
            assert window.search.maxLength() > MAX_FILTER_TEXT
            for edit in (window.file_prefix_filter, window.key_prefix_filter,
                         window.speaker_filter):
                assert edit.maxLength() == MAX_FILTER_TEXT
            window.search.setText("x" * 2500)
            window.search_timer.stop()
            window.refresh()
            assert submitted[-1][1]["search"] == "x" * 2500
            window.search.setText("")
            window.search_timer.stop()
            assert page["origin"] == "translation_memory" and page["local_review"] == "clean"
            texts = [action.text() for action in window.bulk_review_menu.actions()]
            assert tr("Approve filtered translations…") in texts
            # Cancelling the options dialog sends nothing.
            patch.setattr(FilteredApprovalOptionsDialog, "exec", lambda self: 0)
            submitted.clear()
            window.filtered_approval_action.trigger()
            assert submitted == []

            def options(self: FilteredApprovalOptionsDialog) -> int:
                assert not self.include_needs_review.isChecked()
                assert not self.include_reviewer_flagged.isChecked()
                self.include_needs_review.setChecked(True)
                return 1

            patch.setattr(FilteredApprovalOptionsDialog, "exec", options)
            window.filtered_approval_action.trigger()
            command, data = submitted[-1]
            assert command == "matching_review_preview" and data["action"] == "approve_filtered"
            assert data["filters"] == window.matching_review_filters()
            assert data["options"] == {
                "include_needs_review": True, "include_reviewer_flagged": False,
            }
            assert not explicitly_enabled(window)
            # A result for other filters is ignored without a dialog.
            submitted.clear()
            window.speaker_filter.setText("e")
            window.completed("matching_review_preview", preview_result(data))
            assert submitted == [] and window.matching_review_token is None
            window.speaker_filter.setText("narrator")
            submitted.clear()
            window.filtered_approval_action.trigger()
            _, data = submitted[-1]
            # Nothing eligible: information with the exclusion reasons, no apply.
            messages: list[str] = []
            patch.setattr(QMessageBox, "information", lambda *args: messages.append(args[2]))
            submitted.clear()
            window.completed("matching_review_preview", preview_result(data, count=0))
            assert submitted == []
            assert tr("Needs review (not included): {p0}", p0="4") in messages[-1]
            # Cancelling the confirmation sends nothing.
            window.filtered_approval_action.trigger()
            _, data = submitted[-1]
            submitted.clear()
            patch.setattr(FilteredApprovalDialog, "exec", lambda self: 0)
            window.completed("matching_review_preview", preview_result(data))
            assert submitted == [] and window.matching_review_token is None
            window.filtered_approval_action.trigger()
            _, data = submitted[-1]
            submitted.clear()
            shown: list[str] = []
            patch.setattr(FilteredApprovalDialog, "exec", approve_typed(shown))
            window.completed("matching_review_preview", preview_result(data))
            summary = shown[0]
            assert tr(
                "{p0} of {p1} records matching the current filters will be approved on all "
                "pages. Translations become human-approved and eligible for export and "
                "installation. There is no bulk undo button.", p0="12", p1="17",
            ) in summary
            assert tr("Speaker: {p0}", p0="narrator") in summary
            assert tr("File path prefix: {p0}", p0="game/script") in summary
            assert tr("Records marked Needs review are included.") in summary
            assert tr("With local reviewer codes (not included): {p0}", p0="1") in summary
            assert "Merhaba" in shown[1]
            assert submitted == [("matching_review_apply", {
                "project_id": "synthetic-project", "request_token": data["request_token"],
                "token": "server", "user_action": True,
                "confirmation": canonical_all_confirmation(12),
            })]
            assert not explicitly_enabled(window)
            window.completed("matching_review_apply", {
                "project_id": "synthetic-project", "request_token": data["request_token"],
                "action": "approve_filtered", "changed": 12,
            })
            assert window.review_details.text() == tr(
                "Approved {p0} selected translations.", p0="12"
            )
            assert explicitly_enabled(window)
    finally:
        window.search_timer.stop()
        window.bulk_timer.stop()
        window.close()
        wait_for(app, lambda: window.backend_closed)


def test_listing_and_filtered_approval_cover_the_same_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = QApplication.instance() or QApplication([])
    game = tmp_path / "game"
    game.mkdir()
    folder = tmp_path / "project"
    with ProjectRepository(ProjectPaths(game, folder)) as repo:
        repo.ingest([line(key, file, speaker, f"Line {key}") for key, (file, speaker, _) in
                     RECORDS.items()], {})
        for key in RECORDS:
            translate(repo, key, f"Satır {key}")
    monkeypatch.setattr(FilteredApprovalOptionsDialog, "exec", lambda self: 1)
    monkeypatch.setattr(FilteredApprovalDialog, "exec", approve_typed([]))
    window = MainWindow()
    errors: list[Any] = []
    window.bridge.failed.disconnect(window.failed)
    window.bridge.failed.connect(lambda command, error: errors.append((command, error)))
    window.game_path.setText(str(game))
    window.project_path.setText(str(folder))
    window.show()
    window.open_project()
    try:
        wait_for(app, lambda: window.project_open and window.review_model.rowCount() == 7)
        window.speaker_filter.setText("narrator")
        window.search_timer.stop()
        window.filter_changed()
        wait_for(app, lambda: not window.page_pending and window.review_model.rowCount() == 3)
        listed = {row["unit_id"] for row in window.review_model.rows}
        window.preview_filtered_approval()
        wait_for(app, lambda: window.matching_review_token is None and (
            window.bulk_review_button.isEnabled()
        ) and window.review_details.text() == tr(
            "Approved {p0} selected translations.", p0="3"
        ), timeout=20)
        assert errors == []
    finally:
        window.search_timer.stop()
        window.bulk_timer.stop()
        window.close()
        wait_for(app, lambda: window.backend_closed)
    with ProjectRepository(ProjectPaths(game, folder)) as repo:
        approved = {row["unit_id"] for row in repo.page(status="approved")}
        assert approved == listed == {"dialogue/start/3", "dialogue/end/2", "string/menu%1"}


def test_dialog_requires_acknowledgement_and_the_localized_phrase():
    QApplication.instance() or QApplication([])
    result = preview_result({"options": {"include_needs_review": False}})
    dialog = FilteredApprovalDialog(result, "")
    try:
        assert dialog.windowTitle() == tr("Approve filtered translations · 1 / 2")
        assert dialog.phrase == tr("approve {p0} translations", p0="12")
        assert tr("No filters") in dialog.note.text()
        dialog.advance()
        assert dialog.stage == 1
        dialog.acknowledge.setChecked(True)
        dialog.advance()
        assert dialog.stage == 2 and dialog.confirm.text() == tr(
            "Approve filtered translations now"
        )
        dialog.confirmation.setText(canonical_all_confirmation(12) + "x")
        dialog.advance()
        assert dialog.result() == QDialog.DialogCode.Rejected.value
    finally:
        dialog.close()
