"""Review > Bulk actions > Run local reviewer: confirmation, codes shown apart, no approval.

The fake OpenAI-compatible server runs on the backend's own event loop on 127.0.0.1.
"""

import asyncio
import os
import time
from pathlib import Path
from typing import Any

import pytest
from test_local_review import FakeServer, verdict
from test_repository import draft
from test_ui import wait_for

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from unitytranslator import local_review  # noqa: E402
from unitytranslator.application import (  # noqa: E402
    LOCAL_REVIEW_IDLE,
    ApplicationSession,
)
from unitytranslator.diagnostics import Failure  # noqa: E402
from unitytranslator.filesystem import ProjectPaths  # noqa: E402
from unitytranslator.local_review import (  # noqa: E402
    MAX_RUN_RECORDS,
    STOP_FAILURES,
    STOP_OUT_OF_MEMORY,
)
from unitytranslator.repository import ProjectRepository  # noqa: E402
from unitytranslator.ui.i18n import diagnostic, tr  # noqa: E402
from unitytranslator.ui.local_review import progress_text, review_lines  # noqa: E402
from unitytranslator.ui.window import CandidateHistoryDialog, MainWindow  # noqa: E402


def test_review_action_confirms_runs_and_shows_codes_apart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = QApplication.instance() or QApplication([])
    game = tmp_path / "game"
    game.mkdir()
    folder = tmp_path / "project"
    with ProjectRepository(ProjectPaths(game, folder)) as repo:
        repo.ingest([draft("UI/a", "Start"), draft("UI/b", "Options")], {})
        repo.edit("UI/a", 0, "Başla")
        repo.edit("UI/b", 0, "Seçenekler")
    shown: list[str] = []

    def confirm(self: QMessageBox) -> QMessageBox.StandardButton:
        shown.append(self.text())
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "exec", confirm)
    window = MainWindow()
    errors = []
    window.bridge.failed.disconnect(window.failed)
    window.bridge.failed.connect(lambda command, error: errors.append((command, error)))
    server = FakeServer()
    asyncio.run_coroutine_threadsafe(server.__aenter__(), window.bridge.loop).result(10)
    window.game_path.setText(str(game))
    window.project_path.setText(str(folder))
    window.show()
    window.open_project()
    try:
        wait_for(app, lambda: window.project_open and window.review_model.rowCount() == 2)
        window.provider.setCurrentIndex(window.provider.findData("llama-cpp"))
        window.address.setText(f"http://127.0.0.1:{server.port}")
        window.model.setCurrentText("synthetic")
        actions = [a.text() for a in window.bulk_review_menu.actions()]
        assert tr("Run local reviewer…") in actions
        assert not window.local_review_cancel_action.isEnabled()
        window.preview_local_review()
        wait_for(app, lambda: bool(window.review_model.rows[0].get("local_reviews")))
        assert shown and f"http://127.0.0.1:{server.port}/v1" in shown[0]
        assert "synthetic" in shown[0]
        assert tr(
            "The local reviewer only adds issue codes to the current translations. It never "
            "edits text, approves, changes a status or removes a check. Codes stay with the "
            "reviewed revision; editing or replacing the text leaves them behind."
        ) in shown[0]
        wait_for(app, lambda: not window.local_review_running)
        checks = window.review_model.columns.index(
            next(c for c in window.review_model.columns if c[0] == "issues_json")
        )
        cell = window.review_model.data(window.review_model.index(0, checks))
        assert tr("Local reviewer: meaning") in cell and tr("Local reviewer: tone") in cell
        window.table.selectRow(0)
        app.processEvents()
        assert tr(
            "Local reviewer {p0} ({p1}): {p2}", p0="synthetic", p1="review-v1",
            p2="; ".join([tr("Local reviewer: meaning"), tr("Local reviewer: tone")]),
        ) in window.review_details.text()
        assert [row["status"] for row in window.review_model.rows] == ["translated"] * 2
        assert window.local_review_token is None and window.local_review_action.isEnabled()
        assert errors == []
    finally:
        asyncio.run_coroutine_threadsafe(server.__aexit__(), window.bridge.loop).result(10)
        window.close()
        wait_for(app, lambda: window.backend_closed)
    with ProjectRepository(ProjectPaths(game, folder)) as repo:
        assert [row["status"] for row in repo.page()] == ["translated", "translated"]
        assert repo.db.execute("SELECT count(*) FROM local_reviews").fetchone()[0] == 2


def test_history_dialog_lists_local_reviews_of_each_revision(tmp_path: Path) -> None:
    QApplication.instance() or QApplication([])
    game = tmp_path / "game"
    game.mkdir()
    with ProjectRepository(ProjectPaths(game, tmp_path / "project")) as repo:
        repo.ingest([draft("UI/a", "Start")], {})
        repo.edit("UI/a", 0, "Başla")
        history = repo.history("UI/a")
        history["revisions"][0]["local_reviews"] = [{
            "issues": ["grammar_review"], "note": "Spelling.", "model": "m",
            "prompt_version": "review-v1",
        }]
        dialog = CandidateHistoryDialog(history)
        details = dialog.details.toPlainText()
        for line in review_lines(history["revisions"][0]["local_reviews"]):
            assert line in details
        assert tr("Reviewer note (model output, unverified): {p0}", p0="Spelling.") in details
        dialog.close()


def open_window(
    app: QApplication, game: Path, folder: Path, server: FakeServer,
) -> tuple[MainWindow, list[tuple[str, Any]]]:
    window = MainWindow()
    errors: list[tuple[str, Any]] = []
    window.bridge.failed.disconnect(window.failed)
    window.bridge.failed.connect(lambda command, error: errors.append((command, error)))
    asyncio.run_coroutine_threadsafe(server.__aenter__(), window.bridge.loop).result(10)
    window.game_path.setText(str(game))
    window.project_path.setText(str(folder))
    window.show()
    window.open_project()
    wait_for(app, lambda: window.project_open and window.review_model.rowCount() > 0)
    window.provider.setCurrentIndex(window.provider.findData("llama-cpp"))
    window.address.setText(f"http://127.0.0.1:{server.port}")
    window.model.setCurrentText("synthetic")
    return window, errors


def test_stop_reason_stays_visible_after_the_page_refresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = QApplication.instance() or QApplication([])
    game = tmp_path / "game"
    game.mkdir()
    folder = tmp_path / "project"
    with ProjectRepository(ProjectPaths(game, folder)) as repo:
        repo.ingest([draft("UI/a", "Start"), draft("UI/b", "Options"), draft("UI/c", "Quit")], {})
        for key, text in (("UI/a", "Başla"), ("UI/b", "Seçenekler"), ("UI/c", "Çık")):
            repo.edit(key, 0, text)
    calls = 0

    async def respond(payload: dict[str, Any], request: dict[str, Any]) -> tuple[int, Any]:
        nonlocal calls
        calls += 1
        if calls == 1:
            return 200, verdict(request, ["grammar_review"])
        return 500, b"out of memory"

    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Yes)
    server = FakeServer(respond)
    window, errors = open_window(app, game, folder, server)
    try:
        window.parallel_requests.setValue(1)
        window.table.selectRow(0)
        app.processEvents()
        assert window.current_item is not None and window.current_item["unit_id"] == "UI/a"
        window.preview_local_review()
        wait_for(app, lambda: window.local_review_summary is not None)
        # The handler refreshes the page; its selection restore must keep the summary.
        wait_for(app, lambda: not window.page_pending and bool(
            window.review_model.rows[0].get("local_reviews")
        ))
        reason = diagnostic(STOP_OUT_OF_MEMORY)
        details = window.review_details.text()
        assert reason in details and "out_of_memory" not in details
        assert tr(
            "Local reviewer: {p0}/{p1} records reviewed, {p2} with codes, {p3} failed, "
            "{p4} changed since the preview.", p0="1", p1="3", p2="1", p3="0", p4="0",
        ) in details
        # A server that runs out of memory only has to become ready: Resume is offered
        # for the record that hit the stop and the one after it.
        assert tr(
            "{p0} records are left; Resume local review continues them with the same "
            "model once the server is ready.", p0="2",
        ) in details
        assert window.local_review_resume is not None
        assert window.local_review_resume["count"] == 2
        assert window.local_review_resume_action.isEnabled()
        # The restored record's own details are still shown above the summary.
        assert window.current_item is not None and window.current_item["unit_id"] == "UI/a"
        assert tr("Automated checks do not guarantee meaning; human review is required.") in (
            details
        )
        assert window.statusBar().currentMessage() == reason
        assert tr("Operation completed.") != window.statusBar().currentMessage()
        assert not window.local_review_running and window.local_review_action.isEnabled()
        # Another refresh keeps it; a selection by the user replaces it.
        window.refresh()
        wait_for(app, lambda: not window.page_pending)
        assert reason in window.review_details.text()
        window.table.selectRow(1)
        app.processEvents()
        assert window.local_review_summary is None
        assert reason not in window.review_details.text()
        # The recheck report mentions records with local reviewer codes.
        window.bridge.submit("quality_audit")
        wait_for(app, lambda: tr(
            "{p0} records have local reviewer codes (model suggestions, unverified).", p0="1",
        ) in window.review_details.text())
        assert errors == []
    finally:
        asyncio.run_coroutine_threadsafe(server.__aexit__(), window.bridge.loop).result(10)
        window.close()
        wait_for(app, lambda: window.backend_closed)


def test_nothing_to_review_informs_without_a_send_question(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = QApplication.instance() or QApplication([])
    game = tmp_path / "game"
    game.mkdir()
    folder = tmp_path / "project"
    with ProjectRepository(ProjectPaths(game, folder)) as repo:
        repo.ingest([draft("UI/a", "Start"), draft("UI/b", "Options")], {})
    shown: list[tuple[str, Any, Any]] = []

    def answer(self: QMessageBox) -> QMessageBox.StandardButton:
        shown.append((self.text(), self.standardButtons(), self.icon()))
        return QMessageBox.StandardButton.Yes  # Even a Yes must not start a run.

    monkeypatch.setattr(QMessageBox, "exec", answer)
    server = FakeServer()
    window, errors = open_window(app, game, folder, server)
    submitted: list[str] = []
    submit = window.bridge.submit

    def record(command: str, *args: Any, **kwargs: Any) -> Any:
        submitted.append(command)
        return submit(command, *args, **kwargs)

    monkeypatch.setattr(window.bridge, "submit", record)
    try:
        window.preview_local_review()
        wait_for(app, lambda: bool(shown))
        app.processEvents()
        ((text, buttons, icon),) = shown
        assert tr("No current translations are left to review.") in text
        assert tr(
            "In the current filters: {p0} records; {p1} without a translation, {p2} already "
            "reviewed with these settings.", p0="2", p1="2", p2="0",
        ) in text
        address = f"http://127.0.0.1:{server.port}/v1"
        assert tr(
            "Send {p0} records to the model {p1} on the already running server {p2}?",
            p0="0", p1="synthetic", p2=address,
        ) not in text
        assert buttons == QMessageBox.StandardButton.Ok
        assert icon == QMessageBox.Icon.Information
        assert "local_review_run" not in submitted and server.reviews == []
        assert window.local_review_token is None and not window.local_review_running
        assert window.local_review_action.isEnabled()
        # Opening a project drops any pending local review request of the previous one.
        window.local_review_token = "stale"
        window.local_review_summary = "Earlier summary."
        window.submit_open_project({"project": str(folder), "existing_only": True})
        assert window.local_review_token is None and window.local_review_summary is None
        wait_for(app, lambda: window.statusBar().currentMessage() == tr(
            "Project opened. Continue in Texts."
        ))
        assert errors == []
    finally:
        asyncio.run_coroutine_threadsafe(server.__aexit__(), window.bridge.loop).result(10)
        window.close()
        wait_for(app, lambda: window.backend_closed)


def test_whole_scope_confirmation_pause_resume_and_cancel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(local_review, "CHUNK_RECORDS", 3)
    game = tmp_path / "game"
    game.mkdir()
    folder = tmp_path / "project"
    keys = [f"UI/{index}" for index in range(5)]
    with ProjectRepository(ProjectPaths(game, folder)) as repo:
        repo.ingest([draft(key, f"Line {key}") for key in keys], {})
        for key in keys:
            repo.edit(key, 0, f"Satır {key}")
    shown: list[str] = []

    def confirm(self: QMessageBox) -> QMessageBox.StandardButton:
        shown.append(self.text())
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "exec", confirm)
    release = asyncio.Event()

    async def respond(payload: dict[str, Any], request: dict[str, Any]) -> tuple[int, Any]:
        await release.wait()
        return 200, verdict(request, [])

    server = FakeServer(respond)
    window, errors = open_window(app, game, folder, server)
    submitted: list[tuple[str, Any]] = []
    submit = window.bridge.submit

    def record(command: str, data: Any = None, *args: Any, **kwargs: Any) -> Any:
        submitted.append((command, data))
        if data is None:
            return submit(command, *args, **kwargs)
        return submit(command, data, *args, **kwargs)

    monkeypatch.setattr(window.bridge, "submit", record)
    loop = window.bridge.loop

    def payloads(command: str) -> list[Any]:
        return [data for name, data in submitted if name == command]

    def run_until_paused(requests: int) -> None:
        wait_for(app, lambda: window.local_review_running and len(server.reviews) == requests)
        assert window.local_review_pause_action.isEnabled()
        assert not window.local_review_resume_action.isEnabled()
        window.pause_local_review()
        assert not window.local_review_pause_action.isEnabled()
        wait_for(app, lambda: window.statusBar().currentMessage() == tr(
            "Pausing the local review after the active requests…"
        ))
        loop.call_soon_threadsafe(release.set)
        wait_for(app, lambda: not window.local_review_running)

    try:
        window.parallel_requests.setValue(1)
        assert not window.local_review_resume_action.isEnabled()
        assert not window.local_review_cancel_action.isEnabled()
        window.preview_local_review()
        assert payloads("local_review_preview")[-1]["scope"] == "all"
        run_until_paused(1)
        (text,) = shown
        address = f"http://127.0.0.1:{server.port}/v1"
        assert tr(
            "Send {p0} records to the model {p1} on the already running server {p2}?",
            p0="5", p1="synthetic", p2=address,
        ) in text
        assert tr(
            "In the current filters: {p0} records; {p1} without a translation, {p2} already "
            "reviewed with these settings.", p0="5", p1="0", p2="0",
        ) in text
        assert tr(
            "They are sent in parts of {p0} records. You can pause, resume or cancel from "
            "Bulk actions; completed reviews are kept, and running the local reviewer again "
            "with the same settings skips them.", p0=str(MAX_RUN_RECORDS),
        ) in text
        (run,) = payloads("local_review_run")
        assert (run["scope"], run["scope_count"]) == ("all", 5)
        # Paused: Resume and Cancel are offered and the summary says how many are left.
        assert window.local_review_resume is not None
        assert window.local_review_resume["count"] == 4
        assert window.local_review_resume_action.isEnabled()
        assert window.local_review_cancel_action.isEnabled()
        paused = tr(
            "The local review is paused; completed reviews were kept and {p0} records are "
            "left. Use Resume local review to continue.", p0="4",
        )
        wait_for(app, lambda: paused in window.review_details.text())
        assert window.statusBar().currentMessage() == paused
        # Cancel while paused discards the resume plan.
        window.cancel_local_review()
        assert window.local_review_resume is None
        assert not window.local_review_resume_action.isEnabled()
        assert not window.local_review_cancel_action.isEnabled()
        wait_for(app, lambda: window.statusBar().currentMessage() == tr(
            "The local review was cancelled; completed reviews were kept."
        ))
        # A new preview continues with the rest; pause it again and resume without a dialog.
        loop.call_soon_threadsafe(release.clear)
        window.preview_local_review()
        run_until_paused(2)
        assert len(shown) == 2 and tr(
            "Send {p0} records to the model {p1} on the already running server {p2}?",
            p0="4", p1="synthetic", p2=address,
        ) in shown[1]
        resume = window.local_review_resume
        assert resume is not None and resume["count"] == 3
        window.resume_local_review()
        assert len(shown) == 2  # No second confirmation.
        last = payloads("local_review_run")[-1]
        assert (last["token"], last["scope"], last["scope_count"]) == (
            resume["token"], "all", 3,
        )
        assert last["user_action"] is True
        wait_for(app, lambda: not window.local_review_running)
        assert window.local_review_resume is None
        assert not window.local_review_resume_action.isEnabled()
        assert len(server.reviews) == 5
        # A refused resume while other work runs keeps Resume; another failure clears it.
        monkeypatch.setattr(QMessageBox, "warning", lambda *args: None)
        state = {"project_id": window.current_project_id, "token": "t", "count": 1}
        window.local_review_resume = dict(state)
        window.failed("local_review_run", Failure(LOCAL_REVIEW_IDLE[1]))
        assert window.local_review_resume == state
        assert window.local_review_resume_action.isEnabled()
        window.failed("local_review_run", Failure("Local review preview expired. Open it again."))
        assert window.local_review_resume is None
        assert not window.local_review_resume_action.isEnabled()
        # Opening the same project again keeps the backend plan and so the resume state.
        window.local_review_resume = dict(state)
        window.update_local_review_actions()
        window.statusBar().clearMessage()
        window.submit_open_project({"project": str(folder), "existing_only": True})
        wait_for(app, lambda: window.statusBar().currentMessage() == tr(
            "Project opened. Continue in Texts."
        ))
        assert window.local_review_resume == state
        assert window.local_review_resume_action.isEnabled()
        # Opening another project drops it, like the backend plan.
        other_game = tmp_path / "other-game"
        other_game.mkdir()
        window.statusBar().clearMessage()
        window.submit_open_project({
            "game": str(other_game), "project": str(tmp_path / "other-project"),
        })
        wait_for(app, lambda: window.statusBar().currentMessage() == tr(
            "Project opened. Continue in Texts."
        ))
        assert window.current_project_id != state["project_id"]
        assert window.local_review_resume is None
        assert not window.local_review_resume_action.isEnabled()
        assert errors == []
    finally:
        loop.call_soon_threadsafe(release.set)
        asyncio.run_coroutine_threadsafe(server.__aexit__(), loop).result(10)
        window.close()
        wait_for(app, lambda: window.backend_closed)
    with ProjectRepository(ProjectPaths(game, folder)) as repo:
        assert repo.db.execute("SELECT count(*) FROM local_reviews").fetchone()[0] == 5
        assert [row["status"] for row in repo.page()] == ["translated"] * 5


def scope_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: QApplication, count: int,
    respond: Any,
) -> tuple[MainWindow, list[tuple[str, Any]], FakeServer, list[tuple[str, Any]]]:
    """A window over ``count`` translated records with slices of 3 and recorded submits."""
    monkeypatch.setattr(local_review, "CHUNK_RECORDS", 3)
    game = tmp_path / "game"
    game.mkdir()
    folder = tmp_path / "project"
    keys = [f"UI/{index}" for index in range(count)]
    with ProjectRepository(ProjectPaths(game, folder)) as repo:
        repo.ingest([draft(key, f"Line {key}") for key in keys], {})
        for key in keys:
            repo.edit(key, 0, f"Satır {key}")
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: None)
    server = FakeServer(respond)
    window, errors = open_window(app, game, folder, server)
    submitted: list[tuple[str, Any]] = []
    submit = window.bridge.submit

    def record(command: str, data: Any = None, *args: Any, **kwargs: Any) -> Any:
        submitted.append((command, data))
        if data is None:
            return submit(command, *args, **kwargs)
        return submit(command, data, *args, **kwargs)

    monkeypatch.setattr(window.bridge, "submit", record)
    return window, errors, server, submitted


def close_window(app: QApplication, window: MainWindow, server: FakeServer) -> None:
    asyncio.run_coroutine_threadsafe(server.__aexit__(), window.bridge.loop).result(10)
    window.close()
    wait_for(app, lambda: window.backend_closed)


def run_in_backend(window: MainWindow, action: Any) -> Any:
    """Call ``action`` on the backend loop, where the session state lives."""
    async def call() -> Any:
        return action()

    return asyncio.run_coroutine_threadsafe(call(), window.bridge.loop).result(10)


def set_extracting(window: MainWindow, session: ApplicationSession, value: bool) -> None:
    # Extraction stands in for any work that holds the local reviewer (a translation job).
    run_in_backend(window, lambda: setattr(session, "extracting", value))


def test_refused_requests_while_paused_keep_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = QApplication.instance() or QApplication([])
    release = asyncio.Event()

    async def respond(payload: dict[str, Any], request: dict[str, Any]) -> tuple[int, Any]:
        await release.wait()
        return 200, verdict(request, [])

    window, errors, server, submitted = scope_window(tmp_path, monkeypatch, app, 6, respond)
    # Refusals take the window's own failure path.
    window.bridge.failed.connect(window.failed)
    answers = [QMessageBox.StandardButton.Yes]
    monkeypatch.setattr(QMessageBox, "exec", lambda self: answers.pop(0))
    loop = window.bridge.loop
    session = window.bridge.session

    def commands(name: str) -> int:
        return sum(command == name for command, _ in submitted)

    try:
        window.parallel_requests.setValue(1)
        window.preview_local_review()
        wait_for(app, lambda: window.local_review_running and len(server.reviews) == 1)
        window.pause_local_review()
        loop.call_soon_threadsafe(release.set)
        wait_for(app, lambda: not window.local_review_running)
        resume = window.local_review_resume
        assert resume is not None and resume["count"] == 5
        # Unsaved edits hold Resume without a request.
        informed: list[Any] = []
        monkeypatch.setattr(QMessageBox, "information", lambda *args: informed.append(args))
        dirty = window.drafts.dirty
        window.drafts.dirty = lambda entry: True  # type: ignore[method-assign]
        window.drafts.entries["UI/0"] = {}
        try:
            window.resume_local_review()
        finally:
            del window.drafts.entries["UI/0"]
            window.drafts.dirty = dirty  # type: ignore[method-assign]
        assert [args[1:] for args in informed] == [
            (tr("Unsaved edits"), tr("Wait for edits to be saved first.")),
        ]
        assert commands("local_review_run") == 1 and window.local_review_resume == resume
        set_extracting(window, session, True)
        # Run local reviewer… refused by the busy guard: the backend plan is kept.
        window.preview_local_review()
        # While the preview is pending Resume and Cancel are held.
        assert not window.local_review_resume_action.isEnabled()
        assert not window.local_review_cancel_action.isEnabled()
        assert not window.local_review_action.isEnabled()
        wait_for(app, lambda: [c for c, _ in errors] == ["local_review_preview"])
        assert str(errors[-1][1]) == LOCAL_REVIEW_IDLE[1]
        assert window.local_review_resume == resume
        assert window.local_review_resume_action.isEnabled()
        assert window.local_review_cancel_action.isEnabled()
        assert window.local_review_action.isEnabled()
        plan = run_in_backend(window, lambda: session.local_review_plan)
        assert plan is not None and plan["token"] == resume["token"]
        # Resume refused by the same guard through the real failure path keeps it too.
        window.resume_local_review()
        wait_for(app, lambda: [c for c, _ in errors][-1:] == ["local_review_run"])
        wait_for(app, lambda: not window.local_review_running)
        assert window.local_review_resume == resume
        assert window.local_review_resume_action.isEnabled()
        set_extracting(window, session, False)
        # A preview that succeeds replaces the plan, even when it is not confirmed.
        answers.append(QMessageBox.StandardButton.No)
        window.preview_local_review()
        wait_for(app, lambda: not answers)
        assert window.local_review_resume is None
        assert not window.local_review_resume_action.isEnabled()
        assert not window.local_review_cancel_action.isEnabled()
        assert window.local_review_action.isEnabled()
        plan = run_in_backend(window, lambda: session.local_review_plan)
        assert plan is not None and not plan.get("resume")
        # The paused review continues through a new confirmed preview.
        answers.append(QMessageBox.StandardButton.Yes)
        window.preview_local_review()
        wait_for(app, lambda: not answers and not window.local_review_running)
        wait_for(app, lambda: len(server.reviews) == 6)
        assert window.local_review_resume is None
        # A resume of another project id is dropped without a request (defensive).
        runs = commands("local_review_run")
        window.local_review_resume = {"project_id": "other", "token": "t", "count": 1}
        window.update_local_review_actions()
        window.resume_local_review()
        assert window.local_review_resume is None and commands("local_review_run") == runs
        assert not window.local_review_resume_action.isEnabled()
        # A pause that reaches no run shows nothing.
        window.statusBar().showMessage("unchanged")
        handler = window.page_controllers.handler("local_review_pause")
        assert handler is not None
        handler("local_review_pause", False)
        assert window.statusBar().currentMessage() == "unchanged"
    finally:
        loop.call_soon_threadsafe(release.set)
        close_window(app, window, server)


def test_cancel_racing_the_end_of_a_paused_run_leaves_no_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = QApplication.instance() or QApplication([])
    release = asyncio.Event()

    async def respond(payload: dict[str, Any], request: dict[str, Any]) -> tuple[int, Any]:
        await release.wait()
        return 200, verdict(request, [])

    window, errors, server, _ = scope_window(tmp_path, monkeypatch, app, 6, respond)
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Yes)
    loop = window.bridge.loop
    session = window.bridge.session
    try:
        window.parallel_requests.setValue(1)
        window.preview_local_review()
        wait_for(app, lambda: window.local_review_running and len(server.reviews) == 1)
        window.pause_local_review()
        loop.call_soon_threadsafe(release.set)
        # The backend run ends paused before the window handles its result.
        for _ in range(1000):
            state = run_in_backend(window, lambda: (
                session.local_review is None, session.local_review_plan is not None,
            ))
            if state == (True, True):
                break
            time.sleep(0.01)
        else:
            raise AssertionError("The run did not pause.")
        assert window.local_review_running  # Cancel is still offered as running.
        window.cancel_local_review()
        for _ in range(1000):
            if run_in_backend(window, lambda: session.local_review_plan) is None:
                break
            time.sleep(0.01)
        else:
            raise AssertionError("The cancel did not reach the backend.")
        wait_for(app, lambda: not window.local_review_running)
        wait_for(app, lambda: window.statusBar().currentMessage() == tr(
            "The local review was cancelled; completed reviews were kept."
        ))
        assert window.local_review_resume is None
        assert not window.local_review_resume_action.isEnabled()
        assert not window.local_review_cancel_action.isEnabled()
        assert window.local_review_cancel_requested is False
        assert errors == []
    finally:
        loop.call_soon_threadsafe(release.set)
        close_window(app, window, server)


def test_pausing_stays_visible_while_active_requests_finish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(local_review, "PROGRESS_INTERVAL", 0)
    first, second = asyncio.Event(), asyncio.Event()

    async def respond(payload: dict[str, Any], request: dict[str, Any]) -> tuple[int, Any]:
        await (first if request["source"] == "Line UI/0" else second).wait()
        return 200, verdict(request, [])

    window, errors, server, _ = scope_window(tmp_path, monkeypatch, app, 6, respond)
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Yes)
    loop = window.bridge.loop
    messages: list[str] = []
    window.statusBar().messageChanged.connect(messages.append)
    pausing = tr("Pausing the local review after the active requests…")
    try:
        window.parallel_requests.setValue(2)
        window.preview_local_review()
        wait_for(app, lambda: window.local_review_running and len(server.reviews) == 2)
        window.pause_local_review()
        wait_for(app, lambda: window.statusBar().currentMessage() == pausing)
        # One active request finishes; the other is still running.
        loop.call_soon_threadsafe(first.set)
        counts = tr(
            "Local reviewer: {p0}/{p1} records reviewed, {p2} with codes, {p3} failed, "
            "{p4} changed since the preview.", p0="1", p1="6", p2="0", p3="0", p4="0",
        )
        wait_for(app, lambda: window.statusBar().currentMessage() == f"{pausing} {counts}")
        assert counts not in messages  # The pause is never replaced by the counts alone.
        # Cancel while it is still running says so, then the run ends cancelled.
        window.cancel_local_review()
        wait_for(app, lambda: not window.local_review_running)
        assert tr("Cancelling the local review…") in messages
        wait_for(app, lambda: window.statusBar().currentMessage() == tr(
            "The local review was cancelled; completed reviews were kept."
        ))
        assert window.local_review_resume is None
        assert not window.local_review_resume_action.isEnabled()
        assert errors == []
    finally:
        loop.call_soon_threadsafe(first.set)
        loop.call_soon_threadsafe(second.set)
        close_window(app, window, server)


def test_resume_hint_follows_only_stops_a_ready_server_resolves() -> None:
    QApplication.instance() or QApplication([])
    params = {"p0": "20"}
    base = {
        "status": "stopped", "reviewed": 0, "total": 30, "flagged": 0, "failed": 20,
        "changed": 0,
    }
    failures = {
        **base,
        "stop": {"code": STOP_FAILURES, "params": params, "reason": "consecutive_failures",
                 "message": STOP_FAILURES.format(**params)},
    }
    hint = tr(
        "{p0} records are left; Resume local review continues them with the same model once "
        "the server is ready.", p0="10",
    )
    # The backend leaves no resume plan after a consecutive-failures stop.
    text = progress_text(failures)
    assert tr(STOP_FAILURES, p0="20") in text and hint not in text
    oom = {
        **base, "resume_count": 10,
        "stop": {"code": STOP_OUT_OF_MEMORY, "params": {}, "reason": "out_of_memory",
                 "message": STOP_OUT_OF_MEMORY},
    }
    assert hint in progress_text(oom)
