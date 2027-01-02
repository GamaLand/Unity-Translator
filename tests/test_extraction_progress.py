"""Extraction shows its steps and ends unfinished jobs only after a listed question."""

import asyncio
import subprocess
import sys
from types import SimpleNamespace

import pytest

from unitytranslator import worker_process
from unitytranslator.application import ApplicationSession
from unitytranslator.discovery import extract_to_project, probe_source
from unitytranslator.domain import GenerationProfile
from unitytranslator.filesystem import ProjectPaths
from unitytranslator.jobs import JobStore
from unitytranslator.repository import ProjectRepository
from unitytranslator.worker_process import run_json_worker, throttled

REQUEST = {"source": "game/a_start.rpy", "engine": "auto", "format_rules": "renpy-text-v4"}
# A say after a menu choice needs reordered native IDs, which the reader refuses.
UNREADABLE = (
    'label middle:\n    menu:\n        "Choice":\n            pass\n        e "Late say."\n'
)


def script(count):
    return "label start:\n" + "".join(f'    e "Line {i}."\n' for i in range(count))


def profile():
    return GenerationProfile("lm-studio", "http://127.0.0.1:1234", "synthetic", 8192)


@pytest.fixture
def paths(tmp_path):
    game = tmp_path / "game-root"
    (game / "game").mkdir(parents=True)
    (game / "renpy").mkdir()
    (game / "renpy/vc_version.py").write_text("version = '8.1.2.23090503'\n")
    (game / "game/a_start.rpy").write_text(script(6), encoding="utf-8")
    (game / "game/b_more.rpy").write_text('label more:\n    e "More."\n', encoding="utf-8")
    return ProjectPaths(game, tmp_path / "project")


def old_project(paths, rule="renpy-text-v2", jobs=2):
    """A project on an older rule with queued small jobs; returns their IDs, oldest first."""
    extract_to_project(paths, "game/a_start.rpy", format_rules=rule)
    with ProjectRepository(paths) as repo:
        store = JobStore(repo)
        units = store.bulk_units()
        return [store.create(units[i * 2:i * 2 + 2], profile()) for i in range(jobs)]


def states(paths):
    with ProjectRepository(paths) as repo:
        return repo.renpy_format_rules(), {
            row[0]: row[1] for row in repo.db.execute("SELECT id,status FROM jobs")
        }


def session_run(paths, steps, progress=None):
    async def run():
        session = ApplicationSession(progress)
        try:
            await session.dispatch("open", {
                "game": str(paths.game), "project": str(paths.project),
            })
            return await steps(session)
        finally:
            await session.close()

    return asyncio.run(run())


# Worker channel


def run_worker(code, seen):
    return run_json_worker(
        [sys.executable, "-c", code], timeout=20, cancelled=lambda: False,
        progress=lambda *values: seen.append(values),
    )


def test_worker_progress_is_display_data_and_never_part_of_a_failure():
    seen = []
    code = (
        "import sys,time\n"
        "def err(t): sys.stderr.write(t); sys.stderr.flush(); time.sleep(0.3)\n"
        "err('@progress files 0 0\\n')\n"
        "err('Warning: kept\\n@progress scripts 3 9\\n')\n"
        # Another grammar, an unbounded number or a suffix is ordinary diagnostic text.
        "err('@progress Scripts 4 9\\n@progress scripts 1234567890 9\\n')\n"
    )
    assert run_worker(code + "print('{\"ok\": true}')", seen) == {"ok": True}
    assert seen == [("files", 0, 0), ("scripts", 3, 9)]
    with pytest.raises(ValueError) as caught:
        run_worker(code + "err('Broken\\n@progress scripts 5 9\\n'); sys.exit(3)", seen)
    assert str(caught.value) == "Source worker failed (3): stderr: Broken"
    # Callers without a display (export, command line) get the same clean failure.
    with pytest.raises(ValueError) as caught:
        run_json_worker([sys.executable, "-c", (
            "import sys; sys.stderr.write('Broken\\n@progress scripts 5 9\\n'); sys.exit(3)"
        )], timeout=20, cancelled=lambda: False)
    assert str(caught.value) == "Source worker failed (3): stderr: Broken"


def test_only_the_digest_worker_reports_every_activity(paths):
    command = [
        sys.executable, "-m", "unitytranslator.workers.renpy_script_probe", str(paths.game),
        "game/a_start.rpy", "en", "--self-closing-tags",
    ]
    digest, stream = (
        subprocess.run([*command, mode], capture_output=True, text=True, timeout=60, check=True)
        for mode in ("--digest-report", "--stream-report")
    )
    lines = digest.stderr.splitlines()
    assert {line.split()[1] for line in lines} == {
        "files", "tags", "scripts", "hashes", "result",
    }
    assert all(worker_process.PROGRESS_LINE.fullmatch(f"{line}\n".encode()) for line in lines)
    assert stream.stderr == ""


def test_worker_progress_keeps_the_limits():
    with pytest.raises(ValueError, match="IPC size limit"):
        run_worker("import sys,time; sys.stderr.write('x' * 3_000_000); time.sleep(20)", [])
    with pytest.raises(ValueError, match="cancelled"):
        run_json_worker(
            [sys.executable, "-c", "import time; time.sleep(20)"], timeout=20,
            cancelled=iter([False, False, True]).__next__, progress=lambda *values: None,
        )

    def broken(*values):
        raise RuntimeError("display")

    with pytest.raises(RuntimeError, match="display"):
        run_json_worker([sys.executable, "-c", (
            "import sys,time; sys.stderr.write('@progress files 0 0\\n'); sys.stderr.flush(); "
            "time.sleep(20)"
        )], timeout=20, cancelled=lambda: False, progress=broken)


def test_throttle_forwards_new_activities_at_once(monkeypatch):
    clock = iter([10.0, 10.01, 10.02, 10.5])
    monkeypatch.setattr(worker_process, "time", SimpleNamespace(monotonic=clock.__next__))
    seen = []
    report = throttled(lambda *values: seen.append(values))
    for values in (("tags", 0, 9), ("tags", 1, 9), ("scripts", 0, 9), ("scripts", 5, 9)):
        report(*values)
    assert seen == [("tags", 0, 9), ("scripts", 0, 9), ("scripts", 5, 9)]


# Session


def test_session_reports_every_step_in_order(paths, monkeypatch):
    events = []
    worker = worker_process.run_json_worker

    def reporting(*args, **kwargs):
        # The worker's own lines depend on timing; the channel to the session does not.
        kwargs["progress"]("scripts", 1, 2)
        return worker(*args, **kwargs)

    monkeypatch.setattr(worker_process, "run_json_worker", reporting)

    async def steps(session):
        return await session.dispatch("extract", dict(REQUEST)), session.repo.project_id

    done, project_id = session_run(paths, steps, events.append)
    assert done["counts"]["records"] == 7 and done["cancelled_jobs"] == 0
    assert {event["kind"] for event in events} == {"extraction"}
    assert {event["project_id"] for event in events} == {project_id}
    order = list(dict.fromkeys(event["step"] for event in events))
    assert order == ["read", "verify", "compare", "save"]
    assert all(0 <= event["done"] <= event["total"] for event in events)
    activities = {(event["step"], event["activity"]) for event in events}
    assert ("read", "scripts") in activities
    assert {("verify", name) for name in ("files", "tags", "scripts", "hashes", "result")} <= (
        activities
    )
    assert {("save", "records"), ("save", "finish")} <= activities
    saved = [event for event in events if event["activity"] == "records"]
    assert (saved[0]["done"], saved[0]["total"]) == (0, 7)
    # The step count is known once the original-source reader has reported.
    assert [event["numbered"] for event in events] == [False] + [True] * (len(events) - 1)


def test_upgrade_lists_unfinished_jobs_before_reading(paths, monkeypatch):
    old, new = old_project(paths)
    with ProjectRepository(paths) as repo, repo.transaction() as db:
        db.execute("UPDATE job_items SET status='completed' WHERE rowid="
                   "(SELECT min(rowid) FROM job_items WHERE job_id=?)", (old,))

    async def steps(session):
        with monkeypatch.context() as patch:
            patch.setattr("unitytranslator.application.probe_source", lambda *a, **k: 1 / 0)
            asked = await session.dispatch("extract", dict(REQUEST))
            assert set(asked) == {"unfinished_jobs", "project_id", "request"}
            assert asked["request"] == REQUEST
            assert [
                (job["job_id"], job["kind"], job["status"], job["waiting"])
                for job in asked["unfinished_jobs"]
            ] == [(new, "prototype", "queued", 2), (old, "prototype", "queued", 1)]
            # A job the user did not see listed is never cancelled.
            again = await session.dispatch("extract", {
                **REQUEST, "project_id": asked["project_id"], "cancel_jobs": [new],
            })
            assert again["unfinished_jobs"] == asked["unfinished_jobs"]
            with pytest.raises(ValueError, match="project identity"):
                await session.dispatch("extract", {**REQUEST, "cancel_jobs": [new, old]})
        return await session.dispatch("extract", {
            **REQUEST, "project_id": asked["project_id"], "cancel_jobs": [new, old],
        })

    assert session_run(paths, steps)["cancelled_jobs"] == 2
    assert states(paths) == ("renpy-text-v4", {old: "cancelled", new: "cancelled"})
    with ProjectRepository(paths) as repo:
        assert JobStore(repo).unfinished() == []
        assert not repo.db.execute(
            "SELECT 1 FROM job_items WHERE status IN ('queued','processing')"
        ).fetchone()


def test_agreed_jobs_survive_an_extraction_that_is_not_stored(paths, monkeypatch):
    jobs = old_project(paths)
    kept = ("renpy-text-v2", dict.fromkeys(jobs, "queued"))

    async def failing(session):
        agreed = {**REQUEST, "project_id": session.repo.project_id, "cancel_jobs": jobs}
        with monkeypatch.context() as patch:
            # The failure comes after the jobs were cancelled inside the transaction.
            patch.setattr(session.repo, "_finish_renpy_rule_upgrade", lambda *a: 1 / 0)
            with pytest.raises(ZeroDivisionError):
                await session.dispatch("extract", dict(agreed))
        (paths.game / "game/m_menu.rpy").write_text(UNREADABLE, encoding="utf-8")
        return await session.dispatch("extract", agreed)

    asked = session_run(paths, failing)
    assert states(paths) == kept
    # The second question carries the first answer.
    assert asked["source_changes"]["token"]
    assert asked["request"] == {**REQUEST, "cancel_jobs": jobs}

    async def confirmed(session):
        return await session.dispatch("extract", {
            **asked["request"], "project_id": asked["project_id"],
            "confirm_source_changes": asked["source_changes"]["token"],
        })

    assert session_run(paths, confirmed)["cancelled_jobs"] == 2
    assert states(paths) == ("renpy-text-v4", dict.fromkeys(jobs, "cancelled"))


@pytest.mark.parametrize("late", [False, True])
def test_cancelled_extraction_keeps_the_agreed_jobs(paths, monkeypatch, late):
    jobs = old_project(paths)

    async def steps(session):
        loop = asyncio.get_running_loop()

        def cancelled_probe(*args, **kwargs):
            def cancel():
                asyncio.run_coroutine_threadsafe(
                    session.dispatch("cancel_extract", {}), loop,
                ).result(10)

            if not late:
                cancel()
            report = probe_source(*args, **kwargs)
            cancel()
            return report

        monkeypatch.setattr("unitytranslator.application.probe_source", cancelled_probe)
        with pytest.raises(ValueError, match="cancelled"):
            await session.dispatch("extract", {
                **REQUEST, "project_id": session.repo.project_id, "cancel_jobs": jobs,
            })

    session_run(paths, steps)
    assert states(paths) == ("renpy-text-v2", dict.fromkeys(jobs, "queued"))


def test_extraction_without_an_upgrade_keeps_jobs_unasked(paths):
    jobs = old_project(paths, "renpy-text-v4")

    async def steps(session):
        plain = {key: value for key, value in REQUEST.items() if key != "format_rules"}
        for request in (plain, REQUEST, {
            **REQUEST, "project_id": session.repo.project_id, "cancel_jobs": jobs,
        }):
            assert (await session.dispatch("extract", dict(request)))["cancelled_jobs"] == 0

    session_run(paths, steps)
    assert states(paths) == ("renpy-text-v4", dict.fromkeys(jobs, "queued"))


# Desktop


@pytest.fixture
def window(monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    from test_ui import wait_for

    from unitytranslator.ui.window import MainWindow

    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    submitted = []
    with monkeypatch.context() as patch:
        patch.setattr(window.bridge, "submit", lambda *args: submitted.append(args))
        patch.setattr("unitytranslator.ui.window.QMessageBox.warning", lambda *args: None)
        window.tabs.setTabEnabled(1, True)
        window.current_project_id = "a"
        yield window, submitted
    window.close()
    wait_for(app, lambda: window.backend_closed)


def event(step, activity="", done=0, total=0, **values):
    return {"kind": "extraction", "project_id": "a", "step": step, "activity": activity,
            "done": done, "total": total, "numbered": True, **values}


def test_desktop_shows_the_running_step_and_its_progress(window):
    window, submitted = window
    status, bar = window.extract_status, window.extract_progress

    def shown():
        return not status.isHidden(), not bar.isHidden(), window.extract_button.isEnabled()

    assert shown() == (False, False, True) and not window.cancel_extract_button.isEnabled()
    window.on_progress(event("read"))  # No extraction was started here.
    assert shown() == (False, False, True)
    window.submit_extract()
    assert shown() == (True, True, False) and window.cancel_extract_button.isEnabled()
    window.on_progress(event("read", "scripts", 1200, 2400))
    assert "1,200 / 2,400" in status.text() and "1/4" in status.text().replace(" ", "")
    window.on_progress(event("read", "scripts", 1200, 2400, numbered=False))
    assert "1/4" not in status.text().replace(" ", "")
    assert (bar.minimum(), bar.maximum(), bar.value()) == (0, 2400, 1200)
    window.on_progress(event("verify", "scripts", 1, 2, project_id="b"))
    assert bar.maximum() == 2400
    window.on_progress(event("verify", "unknown", 5, 2))
    assert (bar.maximum(), bar.value()) == (2, 2) and "\n" not in status.text()
    # Storing cannot be interrupted, so the button says so.
    window.on_progress(event("compare"))
    assert not window.cancel_extract_button.isEnabled() and bar.maximum() == 0
    window.on_progress(event("save", "records", 500, 1000))
    assert "500 / 1,000" in status.text() and "4/4" in status.text().replace(" ", "")
    window.failed("renpy_package_route", "Refused.")  # Another request's failure.
    assert shown() == (True, True, False)
    window.failed("extract", "Refused.")
    assert shown() == (False, False, True) and not window.cancel_extract_button.isEnabled()
    # A cancelled reading keeps its note until the request ends.
    window.submit_extract()
    window.cancel_extract_button.click()
    note = status.text()
    window.on_progress(event("verify", "scripts", 3, 4))
    assert status.text() == note and not window.cancel_extract_button.isEnabled()
    window.on_progress(event("compare"))
    assert status.text() != note
    assert [args[0] for args in submitted] == ["extract", "extract", "cancel_extract"]


def test_desktop_lists_jobs_and_repeats_the_request_only_after_agreement(window, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from unitytranslator.ui.pages.base import STOP
    from unitytranslator.ui.pages.project import ProjectController

    window, submitted = window
    jobs = [{
        "job_id": f"{number:08d}-rest", "kind": "bulk", "status": "paused",
        "created_at": "2026-10-31T15:28:42+00:00", "waiting": 92400 + number,
    } for number in range(10)]
    result = {"project_id": "a", "request": REQUEST, "unfinished_jobs": jobs}
    shown = []
    answer = QMessageBox.StandardButton.No
    during = lambda: None  # noqa: E731

    def choose(dialog):
        shown.append(dialog)
        during()
        return answer

    def ask():
        submitted.clear()
        window.set_extracting(True)
        assert ProjectController(window).extracted("extract", result) is STOP
        return [args for args in submitted if args[0] == "extract"]

    monkeypatch.setattr(QMessageBox, "exec", choose)
    assert ask() == [] and window.extract_button.isEnabled()
    text = shown[0].informativeText()
    # The largest queues come first, and every job that the answer cancels is listed.
    assert "00000009" in text and "00000001" not in text
    assert "92,409" in text and "2026-10-31" in text
    assert all(job["job_id"][:8] in shown[0].detailedText() for job in jobs)
    assert shown[0].defaultButton() is shown[0].button(QMessageBox.StandardButton.No)
    answer = QMessageBox.StandardButton.Yes
    window.source_file.setEditText("game/other.rpy")
    assert ask() == [("extract", {
        **REQUEST, "project_id": "a", "cancel_jobs": [job["job_id"] for job in jobs],
    })]
    assert not window.extract_button.isEnabled()
    during = lambda: setattr(window, "current_project_id", "b")  # noqa: E731
    assert ask() == [] and len(shown) == 3
    assert ask() == [] and len(shown) == 3
    window.current_project_id, window.closing = "a", True
    assert ask() == [] and len(shown) == 3
    window.closing = False


def test_desktop_refreshes_the_job_list_after_cancelling(window):
    from unitytranslator.ui.pages.project import ProjectController

    window, submitted = window
    for count in (0, 2):
        submitted.clear()
        ProjectController(window).extracted("extract", {
            "counts": {"records": 1, "characters": 1}, "report": "report.json",
            "cancelled_jobs": count,
        })
        assert (("jobs",) in submitted) is bool(count)
