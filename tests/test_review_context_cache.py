"""Persisted story order and dialogue windows of the review (synthetic data only).

The pre-cache page command of test_review_cache is the equality oracle.
"""

import ast
import asyncio
import json
import sqlite3
import sys
import threading
import zipfile
import zlib
from collections.abc import Callable
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest
from test_renpy_scripts import approve, fixture
from test_review_cache import STORY, build, dump, old_command_page

import unitytranslator
import unitytranslator.dialogue_context as dialogue_context
import unitytranslator.review_context_cache as module
from unitytranslator.application import PAGE_PROJECT_CHANGED, ApplicationSession
from unitytranslator.dialogue_context import DialogueContextStore, snapshot_windows
from unitytranslator.discovery import extract_to_project
from unitytranslator.domain import OperationCancelled
from unitytranslator.filesystem import ProjectPaths
from unitytranslator.portable import PortableService
from unitytranslator.renpy_package import export_copy_package
from unitytranslator.repository import ProjectRepository
from unitytranslator.review_context_cache import (
    CACHE_FILE,
    DERIVATION_MODULES,
    SIDECAR_FORMAT,
    build_key,
    build_windows,
    code_fingerprint,
    compiled_fingerprint,
    decode_window,
)
from unitytranslator.source_contracts import SourceDescriptor

CASES: tuple[dict[str, Any], ...] = (
    {}, {"offset": 200}, {"offset": 10**9}, {"status": "pending"}, {"search": "money"},
    {"search": "Line 1"}, {"category": "ui"},
)


@pytest.fixture
def paths(tmp_path: Path) -> ProjectPaths:
    game = tmp_path / "game"
    game.mkdir()
    return ProjectPaths(game, tmp_path / "project")


def sidecar(paths: ProjectPaths) -> Path:
    return paths.project / CACHE_FILE


def stored(paths: ProjectPaths) -> tuple[list[tuple[Any, ...]], dict[str, dict[str, Any]]]:
    with closing(sqlite3.connect(sidecar(paths))) as db:
        builds = db.execute("SELECT build_key,state,unit_count FROM builds").fetchall()
        windows = {
            unit: decode_window(blob)
            for unit, blob in db.execute("SELECT unit_id,window FROM windows")
        }
    return builds, windows


def main_schema(paths: ProjectPaths) -> list[tuple[Any, ...]]:
    database = paths.project / "project.sqlite3"
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute(
            "SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name"
        ).fetchall()


def data(session: ApplicationSession, case: dict[str, Any]) -> dict[str, Any]:
    return {
        "project_id": session.repo.project_id, "request_token": "t", "dialogue_context": STORY,
        **case,
    }


async def opened(paths: ProjectPaths) -> ApplicationSession:
    session = ApplicationSession()
    await session.dispatch("open", {"game": str(paths.game), "project": str(paths.project)})
    return session


async def pages(session: ApplicationSession) -> list[str]:
    return [dump(await session.dispatch("page", data(session, case))) for case in CASES]


def oracle(session: ApplicationSession) -> list[str]:
    return [dump(old_command_page(session.repo, data(session, case))) for case in CASES]


def counted(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    calls: list[bool] = []

    def tracked(*args: Any, **kwargs: Any) -> Any:
        calls.append(True)
        return snapshot_windows(*args, **kwargs)

    monkeypatch.setattr(module, "snapshot_windows", tracked)
    return calls


def test_windows_equal_snapshot_windows_and_a_new_repository_reuses_the_build(
    paths, monkeypatch,
):
    with ProjectRepository(paths) as repo:
        build(repo, 230)
    schema = main_schema(paths)
    calls = counted(monkeypatch)

    async def first() -> tuple[list[str], list[str]]:
        session = await opened(paths)
        try:
            responses = await pages(session)
            repo = session.repo
            assert repo.review_context.builds == 1 and calls == [True]
            assert repo.db.execute(
                "SELECT count(*) FROM sqlite_temp_master WHERE name='dialogue_order'"
            ).fetchone()[0] == 0  # The persisted order needs no temp table.
            (binding,) = DialogueContextStore(repo).bindings()
            metadata = json.loads(repo.db.execute(
                "SELECT metadata_json FROM source_snapshots WHERE id=?", (binding["snapshot_id"],),
            ).fetchone()[0])
            expected = snapshot_windows(
                SourceDescriptor(**json.loads(binding["descriptor_json"])), metadata,
            )
            builds, windows = stored(paths)
            assert [row[1:] for row in builds] == [("verified", len(expected))]
            assert windows == expected
            assert all(dump(windows[unit]) == dump(expected[unit]) for unit in expected)
            return responses, oracle(session)
        finally:
            await session.close()

    responses, expected = asyncio.run(first())
    assert responses == expected

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("A stored build must not be parsed again.")

    monkeypatch.setattr(dialogue_context, "parse_scripts", refuse)
    monkeypatch.setattr(dialogue_context, "parse_template", refuse)
    monkeypatch.setattr(module, "snapshot_windows", refuse)

    async def second() -> list[str]:
        session = await opened(paths)
        try:
            result = await pages(session)
            assert session.repo.review_context.builds == 0
            return result
        finally:
            await session.close()

    assert asyncio.run(second()) == expected
    assert main_schema(paths) == schema


def test_changed_metadata_text_descriptor_or_code_rebuilds(paths, monkeypatch):
    with ProjectRepository(paths) as repo:
        build(repo, 60)
    base = build_key("m" * 64, '{"a":1}', "f" * 64)
    assert len({base, build_key("n" * 64, '{"a":1}', "f" * 64),
                build_key("m" * 64, '{"a": 1}', "f" * 64),
                build_key("m" * 64, '{"a":1}', "g" * 64)}) == 4
    calls = counted(monkeypatch)

    async def run() -> None:
        session = await opened(paths)
        try:
            repo = session.repo
            assert await pages(session) == oracle(session)
            assert len(calls) == 1
            assert await pages(session) == oracle(session)
            assert len(calls) == 1  # Same text, descriptor and code: reused.
            (binding,) = DialogueContextStore(repo).bindings()
            snapshot = binding["snapshot_id"]
            raw = repo.db.execute(
                "SELECT metadata_json FROM source_snapshots WHERE id=?", (snapshot,),
            ).fetchone()[0]
            # The same evidence as different text, committed by another connection.
            with closing(sqlite3.connect(paths.project / "project.sqlite3")) as other:
                other.execute("UPDATE source_snapshots SET metadata_json=? WHERE id=?",
                              (json.dumps(json.loads(raw), indent=1), snapshot))
                other.commit()
            assert await pages(session) == oracle(session)
            assert len(calls) == 2
            # The same descriptor as different text in both of its tables.
            descriptor = json.dumps(json.loads(binding["descriptor_json"]), indent=1)
            with closing(sqlite3.connect(paths.project / "project.sqlite3")) as other:
                other.execute("UPDATE source_descriptors SET descriptor_json=? WHERE id=?",
                              (descriptor, binding["source_id"]))
                other.execute(
                    "UPDATE snapshot_sources SET descriptor_json=? "
                    "WHERE source_id=? AND snapshot_id=?",
                    (descriptor, binding["source_id"], snapshot),
                )
                other.commit()
            (changed,) = DialogueContextStore(repo).bindings()
            assert changed["descriptor_json"] == descriptor
            assert await pages(session) == oracle(session)
            assert len(calls) == 3
            assert await pages(session) == oracle(session)
            assert len(calls) == 3
            monkeypatch.setattr(module, "_FINGERPRINT", "0" * 64)
            assert await pages(session) == oracle(session)
            assert len(calls) == 4
            assert len(stored(paths)[0]) == 4  # Keys used in this session are kept.
        finally:
            await session.close()

    asyncio.run(run())
    monkeypatch.undo()
    calls = counted(monkeypatch)

    async def again() -> None:
        session = await opened(paths)
        try:
            assert await pages(session) == oracle(session)
            assert calls == []  # The current build was kept.
        finally:
            await session.close()

    asyncio.run(again())


def test_code_fingerprint_covers_sources_and_has_a_compiled_form(monkeypatch):
    fingerprint = code_fingerprint()
    assert fingerprint == code_fingerprint() != compiled_fingerprint()
    assert code_fingerprint(("dialogue_context",)) != fingerprint
    monkeypatch.setattr(sys, "version", sys.version + " another build")
    assert code_fingerprint() != fingerprint  # The interpreter decodes literals.
    monkeypatch.undo()
    assert code_fingerprint() == fingerprint
    monkeypatch.setitem(unitytranslator.LOADED_SOURCES, "unitytranslator.diagnostics", "0" * 64)
    assert code_fingerprint() != fingerprint
    monkeypatch.setitem(unitytranslator.LOADED_SOURCES, "unitytranslator.diagnostics", None)
    assert code_fingerprint() == compiled_fingerprint()


def test_code_fingerprint_describes_the_loaded_code_not_files_edited_later(
    tmp_path, monkeypatch,
):
    for name in DERIVATION_MODULES:
        file = Path(sys.modules[f"unitytranslator.{name}"].__file__ or "")
        assert unitytranslator.LOADED_SOURCES[f"unitytranslator.{name}"] == (
            sha256(file.read_bytes()).hexdigest()
        )
    fingerprint = code_fingerprint()
    real_open = open

    def refuse_sources(file: Any, *args: Any, **kwargs: Any) -> Any:
        if str(file).endswith(".py"):
            raise AssertionError("The fingerprint must not read source files again.")
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr("builtins.open", refuse_sources)
    monkeypatch.setattr(Path, "read_bytes", refuse_sources)
    assert code_fingerprint() == fingerprint
    monkeypatch.undo()
    # A source edited after its import keeps the digest recorded at import.
    source = tmp_path / "synthetic_module.py"
    source.write_bytes(b"VALUE = 1\n")
    monkeypatch.setattr(unitytranslator, "LOADED_SOURCES", {})
    unitytranslator.record_loaded_source("synthetic", str(source))
    recorded = unitytranslator.LOADED_SOURCES["synthetic"]
    source.write_bytes(b"VALUE = 2\n")
    assert unitytranslator.LOADED_SOURCES["synthetic"] == recorded == (
        sha256(b"VALUE = 1\n").hexdigest()
    )
    unitytranslator.record_loaded_source("compiled", str(tmp_path / "missing.py"))
    unitytranslator.record_loaded_source("bytecode", str(tmp_path / "module.pyc"))
    assert unitytranslator.LOADED_SOURCES["compiled"] is None
    assert unitytranslator.LOADED_SOURCES["bytecode"] is None


def imported_modules(name: str) -> set[str]:
    """unitytranslator modules a module imports anywhere in its source (lazy imports too)."""
    file = Path(sys.modules[f"unitytranslator.{name}"].__file__ or "")
    found = set()
    for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            if node.module.startswith("unitytranslator."):
                found.add(node.module.split(".")[1])
        elif isinstance(node, ast.Import):
            found.update(
                alias.name.split(".")[1] for alias in node.names
                if alias.name.startswith("unitytranslator.")
            )
    return found


def test_derivation_modules_cover_every_imported_module():
    # repository contributes only canonical(), keyed by its loaded code; the package
    # itself only the version of the compiled fingerprint.
    reached: set[str] = set()
    pending = ["dialogue_context", "review_context_cache"]
    while pending:
        name = pending.pop()
        if name in reached:
            continue
        reached.add(name)
        pending.extend(imported_modules(name) - {"repository"})
    assert reached <= set(DERIVATION_MODULES), reached - set(DERIVATION_MODULES)
    assert "diagnostics" in reached


def foreign(paths: ProjectPaths) -> None:
    with closing(sqlite3.connect(sidecar(paths))) as db:
        db.execute("UPDATE meta SET value='another-project'")
        db.commit()


def newer(paths: ProjectPaths) -> None:
    with closing(sqlite3.connect(sidecar(paths))) as db:
        db.execute(f"PRAGMA user_version={SIDECAR_FORMAT + 1}")


def corrupt(paths: ProjectPaths) -> None:
    for suffix in ("-wal", "-shm"):
        Path(str(sidecar(paths)) + suffix).unlink(missing_ok=True)
    sidecar(paths).write_bytes(b"not a database" * 512)
    Path(str(sidecar(paths)) + "-journal").write_bytes(b"stale journal")


def damaged_rows(paths: ProjectPaths) -> None:
    with closing(sqlite3.connect(sidecar(paths))) as db:
        db.execute("UPDATE windows SET window=x'00'")
        db.commit()


def wrong_window_shape(paths: ProjectPaths) -> None:
    with closing(sqlite3.connect(sidecar(paths))) as db:
        db.execute("UPDATE windows SET window=?", (zlib.compress(b"[]"),))
        db.commit()


def text_window(paths: ProjectPaths) -> None:
    with closing(sqlite3.connect(sidecar(paths))) as db:
        db.execute("UPDATE windows SET window='not a blob'")
        db.commit()


def text_position(paths: ProjectPaths) -> None:
    with closing(sqlite3.connect(sidecar(paths))) as db:
        db.execute("UPDATE windows SET pos='x' WHERE unit_id=(SELECT min(unit_id) FROM windows)")
        db.commit()


@pytest.mark.parametrize("damage", [
    foreign, newer, corrupt, damaged_rows, wrong_window_shape, text_window, text_position,
])
def test_foreign_newer_or_corrupt_files_are_recreated(paths, damage: Callable[..., None]):
    with ProjectRepository(paths) as repo:
        build(repo, 60)
        project_id = repo.project_id

    async def run() -> list[str]:
        session = await opened(paths)
        try:
            return await pages(session)
        finally:
            await session.close()

    expected = asyncio.run(run())
    other = paths.project / "cache" / "unrelated.txt"
    other.write_text("kept")
    damage(paths)

    async def check() -> None:
        session = await opened(paths)
        try:
            assert await pages(session) == expected
            # A damaged file is replaced; the next page rebuilds it.
            assert await pages(session) == expected
            assert not session.repo.review_context.disabled
        finally:
            await session.close()

    asyncio.run(check())

    async def next_session() -> None:
        session = await opened(paths)
        try:
            assert await pages(session) == expected
            assert session.repo.review_context.builds == 0
        finally:
            await session.close()

    asyncio.run(next_session())
    assert other.read_text() == "kept"
    with closing(sqlite3.connect(sidecar(paths))) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == SIDECAR_FORMAT
        assert db.execute("SELECT value FROM meta").fetchall() == [(project_id,)]
        assert db.execute("SELECT count(*) FROM builds").fetchone()[0] == 1


def test_unwritable_cache_folder_falls_back_with_identical_rows(paths):
    with ProjectRepository(paths) as repo:
        build(repo, 230)
    blocker = paths.project / "cache"
    blocker.write_bytes(b"a file where the cache folder would be")

    async def run() -> None:
        session = await opened(paths)
        try:
            assert await pages(session) == oracle(session)
            assert session.repo.review_context.disabled
            # Today's in-memory order was used.
            assert session.repo.db.execute(
                "SELECT count(*) FROM sqlite_temp_master WHERE name='dialogue_order'"
            ).fetchone()[0] == 1
        finally:
            await session.close()

    asyncio.run(run())
    assert blocker.read_bytes() == b"a file where the cache folder would be"


def test_unverified_evidence_is_stored_without_windows(paths, monkeypatch):
    with ProjectRepository(paths) as repo:
        build(repo, 60)

    def incompatible(*args: Any, **kwargs: Any) -> Any:
        raise KeyError("records")

    monkeypatch.setattr(module, "snapshot_windows", incompatible)
    monkeypatch.setattr(dialogue_context, "snapshot_windows", incompatible)

    async def run() -> None:
        session = await opened(paths)
        try:
            responses = await pages(session)
            assert responses == oracle(session)
            assert json.loads(responses[0])["rows"][0]["dialogue_context"]["reason"] == (
                "order_unavailable"
            )
            builds, windows = stored(paths)
            assert [row[1:] for row in builds] == [("unverified", 0)] and windows == {}
        finally:
            await session.close()

    asyncio.run(run())


def test_cancelled_build_writes_nothing(paths):
    with ProjectRepository(paths) as repo:
        build(repo, 60)
        context = repo.review_context
        assert context.open()
        (binding,) = DialogueContextStore(repo).bindings()
        raw = repo.db.execute(
            "SELECT metadata_json FROM source_snapshots WHERE id=?", (binding["snapshot_id"],),
        ).fetchone()[0]
        source = SourceDescriptor(**json.loads(binding["descriptor_json"]))
        cancel = threading.Event()
        cancel.set()
        with pytest.raises(OperationCancelled):
            build_windows(sidecar(paths), repo.project_id, "k", source, raw, cancel, tuple)
        with pytest.raises(json.JSONDecodeError):
            build_windows(sidecar(paths), repo.project_id, "k", source, "{", threading.Event(),
                          tuple)
    assert stored(paths) == ([], {})


def test_two_story_pages_share_one_build_and_close_cancels_a_build(paths, monkeypatch):
    with ProjectRepository(paths) as repo:
        build(repo, 230)
    calls = counted(monkeypatch)

    async def shared() -> None:
        session = await opened(paths)
        try:
            first, second = await asyncio.gather(
                session.dispatch("page", data(session, {})),
                session.dispatch("page", data(session, {"offset": 200})),
            )
            assert session.repo.review_context.builds == 1 and calls == [True]
            assert dump(first) == dump(old_command_page(session.repo, data(session, {})))
            assert dump(second) == dump(
                old_command_page(session.repo, data(session, {"offset": 200}))
            )
        finally:
            await session.close()

    asyncio.run(shared())
    sidecar(paths).unlink()
    for suffix in ("-wal", "-shm"):
        Path(str(sidecar(paths)) + suffix).unlink(missing_ok=True)
    started = threading.Event()

    def blocking(source: Any, metadata: Any, *, cancelled: Callable[[], bool]) -> Any:
        started.set()
        while not cancelled():
            threading.Event().wait(0.01)
        return snapshot_windows(source, metadata, cancelled=cancelled)

    monkeypatch.setattr(module, "snapshot_windows", blocking)

    async def closing_session() -> None:
        session = await opened(paths)
        page = asyncio.ensure_future(session.dispatch("page", data(session, {})))
        assert await asyncio.to_thread(started.wait, 30)
        context = session.repo.review_context
        await session.close()
        assert not context.inflight and context.reader is None
        with pytest.raises(ValueError, match=PAGE_PROJECT_CHANGED):
            await page

    asyncio.run(closing_session())
    assert stored(paths) == ([], {})


def test_close_during_the_fingerprint_never_reopens_the_cache(paths, monkeypatch):
    with ProjectRepository(paths) as repo:
        build(repo, 60)
    started, release = threading.Event(), threading.Event()
    real = module.code_fingerprint

    def slow() -> str:
        started.set()
        release.wait(30)
        return real()

    monkeypatch.setattr(module, "_FINGERPRINT", None)
    monkeypatch.setattr(module, "code_fingerprint", slow)

    async def run() -> None:
        session = await opened(paths)
        context = session.repo.review_context
        page = asyncio.ensure_future(session.dispatch("page", data(session, {})))
        assert await asyncio.to_thread(started.wait, 30)
        await session.close()
        assert context.reader is None
        # Closed: the file is not held open, so it can be deleted.
        for suffix in module.SIBLINGS:
            Path(str(sidecar(paths)) + suffix).unlink(missing_ok=True)
        release.set()
        with pytest.raises(ValueError, match=PAGE_PROJECT_CHANGED):
            await page
        assert context.reader is None and not context.inflight and context.builds == 0
        assert not context.open()

    asyncio.run(run())
    assert not sidecar(paths).exists()


def test_a_closed_cache_starts_no_build(paths):
    with ProjectRepository(paths) as repo:
        build(repo, 60)
        context = repo.review_context
        assert context.open()
        (binding,) = context._plan(code_fingerprint())
        context.close()
        with pytest.raises(OperationCancelled):
            context._start(binding)
        assert not context.open() and context.reader is None and not context.inflight

        async def page() -> None:
            with pytest.raises(OperationCancelled):
                await context.story()

        asyncio.run(page())
        assert context.reader is None


def test_overlapping_closes_close_each_repository_once(tmp_path, monkeypatch):
    def project(name: str) -> ProjectPaths:
        game = tmp_path / name / "game"
        game.mkdir(parents=True)
        paths = ProjectPaths(game, tmp_path / name / "project")
        with ProjectRepository(paths) as repo:
            build(repo, 60)
        return paths

    first, second = project("a"), project("b")
    started, release = threading.Event(), threading.Event()

    def slow(source: Any, metadata: Any, *, cancelled: Callable[[], bool]) -> Any:
        started.set()
        release.wait(30)  # A stretch that does not observe cancellation.
        return snapshot_windows(source, metadata)

    monkeypatch.setattr(module, "snapshot_windows", slow)

    async def story_page(session: ApplicationSession) -> asyncio.Future[Any]:
        started.clear()
        page = asyncio.ensure_future(session.dispatch("page", data(session, {})))
        assert await asyncio.to_thread(started.wait, 30)
        return page

    async def settle() -> None:
        for _ in range(20):
            await asyncio.sleep(0)

    async def two_closes() -> None:
        session = await opened(first)
        repository = session.repo
        page = await story_page(session)
        closes = [asyncio.ensure_future(session.close()) for _ in range(2)]
        await settle()
        release.set()
        assert await asyncio.gather(*closes) == [None, None]
        assert session.repository is None and repository.connection is None
        with pytest.raises(ValueError, match=PAGE_PROJECT_CHANGED):
            await page

    asyncio.run(two_closes())
    release.clear()

    async def open_and_exit() -> None:
        session = await opened(first)
        page = await story_page(session)
        replacing = asyncio.ensure_future(session.dispatch(
            "open", {"game": str(second.game), "project": str(second.project)},
        ))
        await settle()
        exiting = asyncio.ensure_future(session.close())
        await settle()
        release.set()
        await replacing
        await exiting
        with pytest.raises(ValueError, match=PAGE_PROJECT_CHANGED):
            await page
        # The exit closed the project opened meanwhile, after shutting down its cache.
        assert session.repository is None

    asyncio.run(open_and_exit())
    for paths in (first, second):
        with ProjectRepository(paths):
            pass  # Both project locks were released.


def test_cache_folder_never_enters_packages_or_portable_exports(tmp_path):
    paths, _ = fixture(tmp_path)
    (paths.game / "Synthetic.exe").write_bytes(b"Synthetic EXE; must never execute")
    extract_to_project(paths, "game/script.rpy")
    with ProjectRepository(paths) as repo:
        approve(repo, "Display", "Ekran")

    async def run() -> None:
        session = await opened(paths)
        try:
            page = await session.dispatch("page", data(session, {}))
            assert page["rows"] and sidecar(paths).is_file()
            repo = session.repo
            portable = PortableService(repo).export()
            assert "review-context" not in portable.read_text(encoding="utf-8")
            result = export_copy_package(repo, "turkish")
            with zipfile.ZipFile(result["path"]) as archive:
                names = archive.namelist()
            assert names and not any(
                "review-context" in name or name.split("/")[0] == "cache" for name in names
            )
            backup = await session.dispatch("backup", {})
            assert not any(
                "review-context" in p.name for p in Path(backup["folder"]).iterdir()
            )
            with closing(sqlite3.connect(backup["database"])) as db:
                assert db.execute(
                    "SELECT count(*) FROM sqlite_master WHERE name IN ('builds','windows')"
                ).fetchone()[0] == 0
        finally:
            await session.close()

    asyncio.run(run())
