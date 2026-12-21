"""Persisted story order and dialogue windows of the review (derived, disposable data).

``<project>/cache/review-context.sqlite3`` keeps, per build key, the exact result of
``dialogue_context.snapshot_windows`` for one Ren'Py source binding: each unit's window as
zlib-compressed canonical JSON plus its (run, position) order. A build key covers the exact
snapshot metadata text, the binding descriptor, the context version, the derivation code and
the Unicode database, so changed evidence or code never reuses a build.

The file has its own connections and is never attached to the project connection: a
query-only reader on the event loop thread and one short-lived writer per build in the build
thread (one transaction, ``ON CONFLICT DO NOTHING``). It is not part of the main schema,
migration backups, portable files or packages. A file that cannot be opened, has another
format or project, or is damaged is deleted (only its own names inside ``cache/``) and
recreated; when that fails the review uses the in-memory path of dialogue_context. Jobs never
read this file. Per-row source hash checks stay as in ``DialogueContextStore.preview``.
"""

import asyncio
import importlib
import json
import logging
import marshal
import sqlite3
import sys
import threading
import unicodedata
import weakref
import zlib
from collections.abc import Callable, Iterable, Mapping
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Any

from unitytranslator import LOADED_SOURCES, __version__, record_loaded_source
from unitytranslator.dialogue_context import (
    CONTEXT_VERSION,
    DialogueContextStore,
    snapshot_windows,
)
from unitytranslator.domain import OperationCancelled
from unitytranslator.repository import canonical, now
from unitytranslator.source_contracts import SourceDescriptor

record_loaded_source(__name__, __file__)

if TYPE_CHECKING:
    from unitytranslator.repository import ProjectRepository

LOGGER = logging.getLogger(__name__)
CACHE_FILE = "cache/review-context.sqlite3"
# PRAGMA user_version of the file; another value deletes and recreates it (never migrated).
SIDECAR_FORMAT = 1
SIBLINGS = ("", "-wal", "-shm", "-journal")
# Modules whose source defines the windows (snapshot_windows and everything it imports, the
# diagnostics that decide verified or unverified included), plus this module's serialization;
# repository.canonical is added separately. Each records its source digest when imported.
DERIVATION_MODULES = (
    "diagnostics", "dialogue_context", "domain", "renpy_custom_tags", "renpy_format",
    "renpy_python", "renpy_say", "renpy_scripts", "renpy_templates", "review_context_cache",
    "source_contracts",
)
SCHEMA = (
    "CREATE TABLE meta(name TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID",
    "CREATE TABLE builds(build_key TEXT PRIMARY KEY, "
    "state TEXT NOT NULL CHECK(state IN ('verified','unverified')), "
    "unit_count INTEGER NOT NULL, created_at TEXT NOT NULL) WITHOUT ROWID",
    "CREATE TABLE windows(build_key TEXT NOT NULL, unit_id TEXT NOT NULL, run INTEGER NOT NULL, "
    "pos INTEGER NOT NULL, window BLOB NOT NULL, PRIMARY KEY(build_key, unit_id)) WITHOUT ROWID",
)
# Bindings re-read after waiting for builds before the in-memory path is used instead.
ATTEMPTS = 3

_FINGERPRINT: str | None = None


class _Unusable(Exception):
    """The file has another format or project, or was replaced (no message: internal)."""


class _Damaged(Exception):
    """A stored row does not have the shape this module writes (no message: internal)."""


def _function_identity(function: Callable[..., Any]) -> str:
    """The loaded bytecode, constants and names of a function (not its file)."""
    code = function.__code__
    return sha256(marshal.dumps((code.co_code, code.co_consts, code.co_names))).hexdigest()


def _source_fingerprint(modules: Iterable[str]) -> str:
    """The derivation sources as they were imported, never as the files are now: a file
    edited while the process runs must not key windows built by the loaded code."""
    digest = sha256()
    for name in modules:
        qualified = f"unitytranslator.{name}"
        importlib.import_module(qualified)
        source = LOADED_SOURCES.get(qualified)
        if source is None:
            raise OSError  # Not readable at import (compiled build): see code_fingerprint.
        digest.update(canonical([name, source]).encode())
    digest.update(canonical(["canonical", _function_identity(canonical)]).encode())
    # The interpreter decodes literals (ast.literal_eval) and defines the standard library.
    digest.update(canonical([
        "interpreter", sys.version, sys.implementation.cache_tag or "",
    ]).encode())
    return digest.hexdigest()


def compiled_fingerprint() -> str:
    """Released executables are immutable: their bytes identify the derivation code."""
    executable = sha256()
    try:
        with open(sys.executable, "rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                executable.update(block)
    except OSError:
        executable.update(str(sys.executable).encode("utf-8", "surrogatepass"))
    return sha256(
        canonical(["compiled", __version__, executable.hexdigest()]).encode()
    ).hexdigest()


def code_fingerprint(modules: Iterable[str] = DERIVATION_MODULES) -> str:
    """sha256 over the derivation sources; the compiled fingerprint without readable sources."""
    try:
        return _source_fingerprint(modules)
    except (OSError, TypeError):
        return compiled_fingerprint()


def build_key(metadata_sha256: str, descriptor_json: str, fingerprint: str) -> str:
    return sha256(canonical([
        metadata_sha256, sha256(descriptor_json.encode()).hexdigest(), CONTEXT_VERSION,
        fingerprint, unicodedata.unidata_version,
    ]).encode()).hexdigest()


def encode_window(window: Mapping[str, Any]) -> bytes:
    """Compact JSON in the window's own key order (sorted keys would reorder references)."""
    return zlib.compress(json.dumps(
        window, ensure_ascii=False, separators=(",", ":"), allow_nan=False,
    ).encode(), 6)


def decode_window(blob: object) -> dict[str, Any]:
    """A stored window; _Damaged (or a decoding error) when it is not one this module wrote."""
    if not isinstance(blob, bytes):
        raise _Damaged
    value = json.loads(zlib.decompress(blob))
    if not (
        isinstance(value, dict) and isinstance(value.get("source_hash"), str)
        and isinstance(value.get("references"), list)
    ):
        raise _Damaged
    return value


def build_windows(
    path: Path, project_id: str, key: str, source: SourceDescriptor, raw: str,
    cancel: threading.Event, keep: Callable[[], Iterable[str]],
) -> str:
    """Today's in-memory index computation, persisted (runs in a worker thread).

    ``json.loads`` errors propagate and write nothing; reconstruction errors persist an
    'unverified' build without windows (today: an empty index); cancellation writes nothing.
    """
    metadata = json.loads(raw)
    state = "verified"
    try:
        found = snapshot_windows(source, metadata, cancelled=cancel.is_set)
    except OperationCancelled:
        raise
    except (ValueError, KeyError, TypeError, IndexError):
        found, state = {}, "unverified"
    del metadata
    if cancel.is_set():
        raise OperationCancelled("Local preparation was cancelled.")
    persist(path, project_id, key, state, found, keep)
    return state


def persist(
    path: Path, project_id: str, key: str, state: str, found: Mapping[str, Mapping[str, Any]],
    keep: Callable[[], Iterable[str]],
) -> None:
    """One writer transaction: the build and its windows, then other builds are removed."""
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.execute("PRAGMA busy_timeout=5000")
        db.execute("BEGIN IMMEDIATE")
        try:
            project = db.execute("SELECT value FROM meta WHERE name='project_id'").fetchone()
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version != SIDECAR_FORMAT or project is None or project[0] != project_id:
                raise _Unusable
            inserted = db.execute(
                "INSERT INTO builds VALUES(?,?,?,?) ON CONFLICT(build_key) DO NOTHING",
                (key, state, len(found), now()),
            ).rowcount
            if inserted:
                db.executemany(
                    "INSERT INTO windows VALUES(?,?,?,?,?) ON CONFLICT DO NOTHING",
                    ((key, unit, window["order"][0], window["order"][1], encode_window(window))
                     for unit, window in found.items()),
                )
            kept = sorted({*keep(), key})
            marks = ",".join("?" * len(kept))
            db.execute(f"DELETE FROM windows WHERE build_key NOT IN ({marks})", kept)
            db.execute(f"DELETE FROM builds WHERE build_key NOT IN ({marks})", kept)
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise


@dataclass(frozen=True)
class Binding:
    source_id: str
    key: str
    snapshot_id: str
    source: SourceDescriptor


@dataclass(frozen=True)
class StoryOrder:
    """Story positions of the current bindings (unit ID to position; others unpositioned)."""

    identity: str
    positions: Mapping[str, int]
    builds: tuple[tuple[str, str], ...]  # (source ID, build key) in binding order


class ReviewContextCache:
    """The review's persisted windows of one repository; see the module documentation."""

    def __init__(self, repository: "ProjectRepository") -> None:
        self._repository = weakref.ref(repository)
        self.cancel = threading.Event()
        self.reader: sqlite3.Connection | None = None
        self.path: Path | None = None
        self.disabled = False
        self.inflight: dict[str, asyncio.Future[str]] = {}
        # Build keys used in this session; a build's cleanup keeps them.
        self.protected: set[str] = set()
        self.metadata_hashes: dict[tuple[str, int], str] = {}
        self.order: StoryOrder | None = None
        self.builds = 0

    @property
    def repo(self) -> "ProjectRepository":
        repository = self._repository()
        if repository is None:
            raise ValueError("The project store is closed.")
        return repository

    # ------------------------------------------------------------------ file

    def _connect(self) -> sqlite3.Connection:
        path = self.repo.paths.output(CACHE_FILE)
        path.parent.mkdir(parents=True, exist_ok=True)
        path = self.repo.paths.output(CACHE_FILE)
        self.path = path
        db = sqlite3.connect(path, isolation_level=None)
        try:
            db.execute("PRAGMA busy_timeout=5000")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                if db.execute("SELECT count(*) FROM sqlite_master").fetchone()[0]:
                    raise _Unusable
                if db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
                    raise _Unusable
                db.execute("BEGIN IMMEDIATE")
                try:
                    for statement in SCHEMA:
                        db.execute(statement)
                    db.execute("INSERT INTO meta VALUES('project_id',?)", (self.repo.project_id,))
                    db.execute(f"PRAGMA user_version={SIDECAR_FORMAT}")
                    db.execute("COMMIT")
                except BaseException:
                    db.execute("ROLLBACK")
                    raise
            elif version != SIDECAR_FORMAT:
                raise _Unusable
            project = db.execute("SELECT value FROM meta WHERE name='project_id'").fetchone()
            if project is None or project[0] != self.repo.project_id:
                raise _Unusable
            if db.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
                raise _Unusable
            db.execute("SELECT count(*) FROM builds").fetchone()
            db.execute("PRAGMA query_only=1")
        except BaseException:
            db.close()
            raise
        return db

    def _delete_files(self) -> None:
        """Only the cache file and its journal siblings, inside the project's cache folder."""
        for suffix in SIBLINGS:
            self.repo.paths.output(CACHE_FILE + suffix).unlink(missing_ok=True)

    def _check(self) -> None:
        """A closed cache is never reopened, recreated, deleted or built."""
        if self.cancel.is_set():
            raise OperationCancelled("Local preparation was cancelled.")

    def open(self) -> bool:
        """Open (creating or recreating) the file; False when the review must use memory."""
        if self.disabled or self.cancel.is_set():
            return False
        if self.reader is not None:
            return True
        try:
            self.reader = self._connect()
            return True
        except (sqlite3.Error, OSError, ValueError, _Unusable) as first:
            if self.inflight:
                return self._disable(first)
            try:
                self._delete_files()
                self.reader = self._connect()
                return True
            except (sqlite3.Error, OSError, ValueError, _Unusable) as error:
                return self._disable(error)

    def _disable(self, error: BaseException) -> bool:
        LOGGER.warning(
            "The review context cache is unavailable (%s); the review uses memory.",
            type(error).__name__,
        )
        self.disabled = True
        return False

    def _discard(self, error: BaseException) -> None:
        """A damaged file: close it, and delete it unless a build still writes to it."""
        LOGGER.warning("The review context cache is damaged (%s).", type(error).__name__)
        if self.reader is not None:
            self.reader.close()
            self.reader = None
        self.order = None
        if self.cancel.is_set():
            return  # Closed: the project lock may already belong to another session.
        if self.inflight:
            self.disabled = True
            return
        try:
            self._delete_files()
        except (OSError, ValueError):
            self.disabled = True

    def close(self) -> None:
        """Stop builds (they write nothing after this) and close the reader."""
        self.cancel.set()
        if self.reader is not None:
            self.reader.close()
            self.reader = None

    async def shutdown(self) -> None:
        """Cancel and await in-flight builds, then close (before the repository closes)."""
        self.cancel.set()
        if self.inflight:
            await asyncio.gather(*self.inflight.values(), return_exceptions=True)
        self.close()

    # ------------------------------------------------------------------ story order

    def _metadata_hash(self, snapshot_id: str, data_version: int) -> str:
        found = self.metadata_hashes.get((snapshot_id, data_version))
        if found is None:
            found = sha256(self._metadata(snapshot_id).encode()).hexdigest()
            self.metadata_hashes = {
                key: value for key, value in self.metadata_hashes.items()
                if key[1] == data_version
            }
            self.metadata_hashes[(snapshot_id, data_version)] = found
        return found

    def _metadata(self, snapshot_id: str) -> str:
        raw: str = self.repo.db.execute(
            "SELECT metadata_json FROM source_snapshots WHERE id=?", (snapshot_id,),
        ).fetchone()[0]
        return raw

    def _plan(self, fingerprint: str) -> list[Binding]:
        repo = self.repo
        data_version = int(repo.db.execute("PRAGMA data_version").fetchone()[0])
        plan = []
        for row in DialogueContextStore(repo).bindings():
            source = SourceDescriptor(**json.loads(row["descriptor_json"]))
            metadata = self._metadata_hash(row["snapshot_id"], data_version)
            key = build_key(metadata, row["descriptor_json"], fingerprint)
            self.protected.add(key)
            plan.append(Binding(str(row["source_id"]), key, row["snapshot_id"], source))
        return plan

    def _load(self, plan: list[Binding]) -> StoryOrder | list[Binding] | None:
        """The order when every build exists, else the missing bindings; None: use memory."""
        reader = self.reader
        assert reader is not None
        keys = [binding.key for binding in plan]
        identity = "windows:" + sha256(canonical(keys).encode()).hexdigest()
        reader.execute("BEGIN")
        try:
            present = {row[0] for row in reader.execute(
                f"SELECT build_key FROM builds WHERE build_key IN ({','.join('?' * len(keys))})",
                keys,
            ).fetchall()} if keys else set()
            missing = [binding for binding in plan if binding.key not in present]
            if missing:
                return missing
            if self.order is not None and self.order.identity == identity:
                return self.order
            entries: list[tuple[int, int, int, str]] = []
            for number, binding in enumerate(plan):
                for unit, run, pos in reader.execute(
                    "SELECT unit_id,run,pos FROM windows WHERE build_key=?", (binding.key,),
                ).fetchall():
                    if type(unit) is not str or type(run) is not int or type(pos) is not int:
                        raise _Damaged
                    entries.append((number, run, pos, unit))
        finally:
            reader.execute("COMMIT")
        # Today's dialogue order: sort by (source number, run, position, unit ID).
        entries.sort()
        positions = {entry[3]: index for index, entry in enumerate(entries)}
        if len(positions) != len(entries):
            return None  # A unit in two sources: today's path reports it as before.
        self.order = StoryOrder(
            identity, positions, tuple((binding.source_id, binding.key) for binding in plan),
        )
        return self.order

    def _start(self, binding: Binding) -> "asyncio.Future[str]":
        """One build per build key; concurrent story pages share it."""
        future = self.inflight.get(binding.key)
        if future is None:
            self._check()
            raw = self._metadata(binding.snapshot_id)
            assert self.path is not None
            self.builds += 1
            future = asyncio.ensure_future(asyncio.to_thread(
                build_windows, self.path, self.repo.project_id, binding.key, binding.source,
                raw, self.cancel, lambda: tuple(self.protected),
            ))
            del raw
            self.inflight[binding.key] = future

            def finished(done: "asyncio.Future[str]", key: str = binding.key) -> None:
                if self.inflight.get(key) is done:
                    del self.inflight[key]
                if not done.cancelled():
                    done.exception()  # Retrieved here; awaiting pages still receive it.

            future.add_done_callback(finished)
        return future

    async def story(self) -> StoryOrder | None:
        """The persisted story order of the current bindings, building missing windows off
        the event loop; None when the review must use the in-memory path. After the last
        await nothing is awaited, so the returned order matches the current bindings.
        Closing the cache (session close) raises OperationCancelled after every await."""
        self._check()
        if not self.open():
            return None
        global _FINGERPRINT
        if _FINGERPRINT is None:
            # Not tracked by shutdown(): it reads no project data, and the check follows.
            fingerprint = await asyncio.to_thread(code_fingerprint)
            _FINGERPRINT = fingerprint
            self._check()
        for _ in range(ATTEMPTS):
            self._check()
            if not self.open():
                return None
            plan = self._plan(_FINGERPRINT)
            try:
                found = self._load(plan)
            except (sqlite3.Error, _Damaged) as error:
                self._discard(error)
                return None
            if not isinstance(found, list):
                return found
            futures = [self._start(binding) for binding in found]
            for future in futures:
                try:
                    await asyncio.shield(future)
                except (sqlite3.Error, _Unusable) as error:
                    self._check()
                    # A build that cannot be stored is not repeated in this session.
                    self._discard(error)
                    self.disabled = True
                    return None
                self._check()
        return None

    def preview(self, order: StoryOrder, rows: list[dict[str, Any]]) -> bool:
        """DialogueContextStore.preview from stored windows; False: use the in-memory one."""
        needed = {row["logical_source_id"] for row in rows}
        for row in rows:
            row["dialogue_context"] = {"references": [], "reason": "order_unavailable"}
        reader = self.reader
        if reader is None:
            return False
        units = [row["unit_id"] for row in rows]
        try:
            reader.execute("BEGIN")
            try:
                for source_id, key in order.builds:
                    if source_id not in needed:
                        continue
                    if reader.execute(
                        "SELECT 1 FROM builds WHERE build_key=?", (key,),
                    ).fetchone() is None:
                        return False
                    found: dict[str, dict[str, Any]] = {}
                    for start in range(0, len(units), 500):
                        chunk = units[start:start + 500]
                        # Fetched completely first: an unfinished statement would keep the
                        # file open after a decoding error closes the reader.
                        blobs = reader.execute(
                            "SELECT unit_id,window FROM windows WHERE build_key=? "
                            f"AND unit_id IN ({','.join('?' * len(chunk))})",
                            (key, *chunk),
                        ).fetchall()
                        found.update((unit, decode_window(blob)) for unit, blob in blobs)
                    for row in rows:
                        window = found.get(row["unit_id"])
                        if window is not None and window["source_hash"] == row["source_hash"]:
                            row["dialogue_context"] = {
                                "references": window["references"],
                                "reason": "verified_segment",
                            }
            finally:
                reader.execute("COMMIT")
        except (sqlite3.Error, zlib.error, ValueError, _Damaged) as error:
            self._discard(error)
            return False
        return True
