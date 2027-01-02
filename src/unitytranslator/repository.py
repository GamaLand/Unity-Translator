"""Single-writer local SQLite store with immutable source/translation revisions."""

import json
import sqlite3
import sys
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import UTC, datetime
from hashlib import sha256
from importlib.resources import files
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple
from uuid import uuid4

from unitytranslator.control_markers import (
    CONTROL_MARKER_ISSUE,
    ControlMarker,
    mismatch,
    parse_policy,
)
from unitytranslator.domain import OperationCancelled, TextUnitDraft
from unitytranslator.filesystem import ProjectPaths, checked_path
from unitytranslator.language import normalize_language, turkish_lower
from unitytranslator.presentation_tags import parse_policy as parse_presentation_policy
from unitytranslator.renpy_format import (
    RENPY_DESCRIPTOR_FORMATS,
    RENPY_FORMAT,
    RENPY_FORMATS,
    RENPY_SELF_CLOSING_FORMAT,
    RENPY_STRING_FORMAT,
    RENPY_TAG_FORMAT,
    unit_rules,
)
from unitytranslator.source_contracts import ReaderResult, SourceDescriptor
from unitytranslator.validation import (
    PROTECTED_FORMAT_VERSION,
    REVIEW_CHECKS_VERSION,
    format_issues,
    review_issues,
)

# The descriptor rules an extraction may assign to sources a reader declared with each
# rule: renpy-text-v1 reading serves v1 and v2; v3 and v4 reading serve only themselves.
_RENPY_READ_TARGETS = {
    RENPY_FORMAT: (RENPY_FORMAT, RENPY_STRING_FORMAT),
    RENPY_TAG_FORMAT: (RENPY_TAG_FORMAT,),
    RENPY_SELF_CLOSING_FORMAT: (RENPY_SELF_CLOSING_FORMAT,),
}

if TYPE_CHECKING:
    from unitytranslator.review_cache import ReviewCache
    from unitytranslator.review_context_cache import ReviewContextCache

LATEST_SCHEMA = 8
# Records per review page; the interface, session and repository share it.
REVIEW_PAGE_SIZE = 200
# SQLite page cache of the project connections (negative: KiB), so review scans stay in memory.
CACHE_SIZE_PRAGMA = "PRAGMA cache_size=-65536"
SUPPORTED_SCHEMAS = frozenset(range(1, LATEST_SCHEMA + 1))
# Each step applies resources/schema-v<new>.sql after a consistent backup, in order.
MIGRATIONS = tuple((version, version + 1) for version in range(1, LATEST_SCHEMA))


# Translation memory candidates are stored with origin 'import' and this origin detail.
MEMORY_ORIGIN_DETAIL = "translation_memory"
# project_settings key of the active fixed control marker policy version; each version's
# immutable document is stored under CONTROL_MARKERS_SETTING + ":" + version.
CONTROL_MARKERS_SETTING = "control_markers"
# project_settings key of the active presentation-only custom tag policy version; each
# version's immutable document is stored under PRESENTATION_TAGS_SETTING + ":" + version.
PRESENTATION_TAGS_SETTING = "presentation_tags"

# Settings that identify one local reviewer apart from its prompt version.
REVIEWER_IDENTITY = (
    "provider", "model", "reasoning_effort", "temperature", "structured_output",
)
# Condition on local_reviews r: no later review of the same revision by the same reviewer
# under another prompt version. Superseded rows stay stored, but their codes no longer count.
CURRENT_LOCAL_REVIEW = (
    "NOT EXISTS(SELECT 1 FROM local_reviews n "
    "WHERE n.translation_revision=r.translation_revision AND n.created_at>r.created_at "
    "AND json_extract(n.reviewer_json,'$.prompt_version') IS NOT "
    "json_extract(r.reviewer_json,'$.prompt_version')"
    + "".join(
        f" AND json_extract(n.reviewer_json,'$.{field}') IS "
        f"json_extract(r.reviewer_json,'$.{field}')"
        for field in REVIEWER_IDENTITY
    )
    + ")"
)


def policy_snapshot(policies: dict[str, Any]) -> dict[str, Any]:
    """Optional policy versions recorded with human review snapshots, when active."""
    return {
        **({"control_markers_version": policies[CONTROL_MARKERS_SETTING]}
           if CONTROL_MARKERS_SETTING in policies else {}),
        **({"presentation_tags_version": policies[PRESENTATION_TAGS_SETTING]}
           if PRESENTATION_TAGS_SETTING in policies else {}),
    }


def is_memory_metadata(metadata: Any) -> bool:
    """True for a translation memory candidate, also after a portable import of one."""
    if not isinstance(metadata, dict):
        return False
    if metadata.get("origin_detail") == MEMORY_ORIGIN_DETAIL:
        return True
    return is_memory_metadata(metadata.get("original_metadata"))


def _memory_metadata_json(raw: str | None) -> int:
    """SQL helper: 1 when stored translation metadata names a translation memory candidate."""
    if not raw:
        return 0
    try:
        return int(is_memory_metadata(json.loads(raw)))
    except (ValueError, RecursionError):
        return 0


# Review filters shared by review pages, bulk review previews and the local reviewer
# selection, so that the listed records are exactly the records an action covers. A missing
# key keeps its default, which does not filter; old four-key payloads stay valid.
REVIEW_FILTER_DEFAULTS: dict[str, Any] = {
    "search": "",
    "status": None,
    "category": None,
    "affected": False,
    # Case-sensitive prefix of text_units.source_file ('/' separated for Ren'Py scripts).
    "file_prefix": "",
    # Case-sensitive prefix of text_units.original_key, e.g. "dialogue/start".
    "key_prefix": "",
    # Exact Ren'Py speaker token of the source context; "narrator" selects narration.
    "speaker": "",
    # Origin of the current translation; translation_memory is an import with memory origin.
    "origin": None,
    # Local reviewer state of the current translation revision.
    "local_review": None,
}
REVIEW_ORIGINS = ("model", "manual", "import", MEMORY_ORIGIN_DETAIL)
LOCAL_REVIEW_STATES = ("clean", "flagged", "unreviewed")
# Length limit of the new text filters; the older free-text search stays unbounded.
MAX_FILTER_TEXT = 1000


def review_filters(filters: Any) -> dict[str, Any]:
    """Complete, strictly validated review filters with defaults for missing keys."""
    if not isinstance(filters, dict):
        raise ValueError("Review filters must be an object.")
    unknown = set(filters) - set(REVIEW_FILTER_DEFAULTS)
    if unknown:
        raise ValueError("Unknown review filter.")
    result = {**REVIEW_FILTER_DEFAULTS, **filters}
    if not isinstance(result["search"], str):
        raise ValueError("Invalid review filter text.")
    for key in ("file_prefix", "key_prefix", "speaker"):
        if not isinstance(result[key], str) or len(result[key]) > MAX_FILTER_TEXT:
            raise ValueError("Invalid review filter text.")
    for key in ("status", "category"):
        if result[key] is not None and not isinstance(result[key], str):
            raise ValueError("Invalid review filter value.")
    if type(result["affected"]) is not bool:
        raise ValueError("Invalid review filter value.")
    if result["origin"] is not None and result["origin"] not in REVIEW_ORIGINS:
        raise ValueError("Unknown translation origin filter.")
    if result["local_review"] is not None and result["local_review"] not in LOCAL_REVIEW_STATES:
        raise ValueError("Unknown local reviewer filter.")
    return result


class SearchFold(NamedTuple):
    """A SQL function registered on project connections and its Python definition."""

    sql: str
    fold: Callable[[str], str]


class SearchNeedles(NamedTuple):
    """Folded free-text search needles of the source, translation and key columns."""

    source: str
    target: str
    key: str


def search_folds(source_language: str, target_language: str) -> tuple[SearchFold, SearchFold]:
    """Folds of the source and translation columns. Only the exact code "tr" selects the
    Turkish fold (a regional tr-* code does not); this predates the review cache and is kept."""

    def fold(language: str) -> SearchFold:
        return (
            SearchFold("tr_lower", turkish_lower) if language == "tr"
            else SearchFold("unicode_fold", str.casefold)
        )

    return fold(source_language), fold(target_language)


def search_needles(search: str, source_language: str, target_language: str) -> SearchNeedles:
    source, target = search_folds(source_language, target_language)
    return SearchNeedles(source.fold(search), target.fold(search), search.casefold())


def like_contains(needle: str) -> str:
    """A LIKE pattern (ESCAPE '\\') that matches ``needle`` literally anywhere."""
    return "%" + needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def descriptor_rules(descriptor_json: str | None) -> str:
    """The validated format rule of one source descriptor, before per-key adjustment."""
    if descriptor_json is None:
        return PROTECTED_FORMAT_VERSION
    rules = json.loads(descriptor_json).get("format_rules", PROTECTED_FORMAT_VERSION)
    if rules not in (PROTECTED_FORMAT_VERSION, "literal-lines-v1", *RENPY_DESCRIPTOR_FORMATS):
        raise ValueError("Unknown built-in source format rules.")
    return str(rules)


def descriptor_format_rules(descriptor_json: str | None, original_key: str) -> str:
    """Effective rule of one record from its source descriptor and original key."""
    if descriptor_json is None:
        return PROTECTED_FORMAT_VERSION
    return unit_rules(descriptor_rules(descriptor_json), original_key)


def canonical(value: Any) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def now() -> str:
    return datetime.now(UTC).isoformat()


class ProjectLock:
    def __init__(self, paths: ProjectPaths):
        path = paths.output(".project.lock")
        path.parent.mkdir(parents=True, exist_ok=True)
        self.stream = path.open("a+b")
        try:
            if path.stat().st_size == 0:
                self.stream.write(b"\0")
                self.stream.flush()
            self.stream.seek(0)
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(self.stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.stream.close()
            raise ValueError("The project is open for writing in another application.") from exc

    def close(self) -> None:
        self.stream.close()  # The operating-system file lock is released as well.


class ProjectRepository:
    @staticmethod
    def existing_paths(project: Path) -> ProjectPaths:
        """Read the stored game binding without creating a missing project."""
        root = checked_path(project)
        database = checked_path(root / "project.sqlite3")
        if not database.is_file():
            raise ValueError(
                "No saved project was found in this folder. Select the folder that contains "
                "project.sqlite3."
            )
        try:
            with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as reader:
                reader.execute(CACHE_SIZE_PRAGMA)
                version = reader.execute("PRAGMA user_version").fetchone()[0]
                if version not in SUPPORTED_SCHEMAS:
                    raise ValueError(
                        "This project version is not supported; use a newer version of the "
                        "application."
                    )
                rows = reader.execute("SELECT game_path FROM project LIMIT 2").fetchall()
                if len(rows) != 1 or not isinstance(rows[0][0], str):
                    raise ValueError("The project's game link could not be read.")
                game = Path(rows[0][0])
        except sqlite3.DatabaseError as exc:
            raise ValueError(
                "The project database could not be read. Use an intact backup."
            ) from exc
        return ProjectPaths(game, root)

    def __init__(
        self, paths: ProjectPaths, source_language: str = "en", target_language: str = "tr"
    ):
        self.paths = paths
        self.operation_cancelled: Callable[[], bool] = lambda: False
        # total_changes of review-neutral transactions (editor drafts); see neutral_transaction.
        self.neutral_changes = 0
        self._review_cache: ReviewCache | None = None
        self._review_context: ReviewContextCache | None = None
        self._control_markers: tuple[str, tuple[ControlMarker, ...]] | None = None
        self._presentation_tags: tuple[str, tuple[str, ...]] | None = None
        self.lock = ProjectLock(paths)
        self.connection: sqlite3.Connection | None = None
        try:
            database = paths.output("project.sqlite3")
            if not database.exists():
                source_language = normalize_language(source_language)
                target_language = normalize_language(target_language)
                if source_language == target_language:
                    raise ValueError("Source and target languages must differ.")
            if database.exists():
                with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as preflight:
                    preflight.execute(CACHE_SIZE_PRAGMA)
                    version = preflight.execute("PRAGMA user_version").fetchone()[0]
                    if version not in SUPPORTED_SCHEMAS:
                        raise ValueError("Unknown or newer project schema; writing was refused.")
            self.connection = sqlite3.connect(database, isolation_level=None)
            self.connection.row_factory = sqlite3.Row
            self.connection.create_function("tr_lower", 1, turkish_lower, deterministic=True)
            self.connection.create_function("unicode_fold", 1, str.casefold, deterministic=True)
            self.connection.create_function(
                "memory_metadata", 1, _memory_metadata_json, deterministic=True,
            )
            self.connection.execute("PRAGMA foreign_keys=ON")
            self.connection.execute("PRAGMA busy_timeout=5000")
            self.connection.execute("PRAGMA journal_mode=WAL")
            self.connection.execute("PRAGMA synchronous=FULL")
            self.connection.execute(CACHE_SIZE_PRAGMA)
            if self.connection.execute("PRAGMA user_version").fetchone()[0] == 0:
                sql = files("unitytranslator.resources").joinpath("schema-v1.sql").read_text()
                self.connection.executescript(
                    "BEGIN IMMEDIATE;\n" + sql + "\nPRAGMA user_version=1;"
                )
                self.connection.execute("INSERT INTO schema_migrations VALUES(1,?)", (now(),))
                self.connection.execute(
                    "INSERT INTO project VALUES(?,?,?,?,?)",
                    (uuid4().hex, source_language, target_language, str(paths.game), now()),
                )
                self.connection.commit()
            for old_version, new_version in MIGRATIONS:
                if self.connection.execute("PRAGMA user_version").fetchone()[0] == old_version:
                    self.migrate(old_version, new_version)
            project = self.db.execute("SELECT * FROM project").fetchone()
            if project is None or project["game_path"] != str(paths.game):
                raise ValueError("The project's linked game folder does not match.")
            self.project_id = str(project["id"])
            self.source_language = str(project["source_language"])
            self.target_language = str(project["target_language"])
            manifest = paths.output("project.json")
            if manifest.exists():
                value = json.loads(manifest.read_text(encoding="utf-8"))
                if value != self.manifest():
                    raise ValueError("The project manifest does not match the database.")
            else:
                paths.write_json("project.json", self.manifest())
            self.recover_interrupted()
        except Exception:
            self.close()
            raise

    @property
    def db(self) -> sqlite3.Connection:
        if self.connection is None:
            raise ValueError("The project store is closed.")
        return self.connection

    def check_cancelled(self) -> None:
        if self.operation_cancelled():
            raise OperationCancelled("Local preparation was cancelled.")

    def manifest(self) -> dict[str, Any]:
        return {
            "format_version": 1,
            "project_id": self.project_id,
            "database": "project.sqlite3",
            "source_language": self.source_language,
            "target_language": self.target_language,
        }

    def migrate(self, old_version: int, new_version: int) -> None:
        if (old_version, new_version) not in MIGRATIONS:
            raise ValueError("The migration path is not supported.")
        if self.db.execute("PRAGMA user_version").fetchone()[0] != old_version:
            raise ValueError("Migration source schema version changed; no writes performed.")
        backup = self.paths.output(f"backups/schema-{old_version}-{uuid4().hex}.sqlite3")
        backup.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(backup) as destination:
            self.db.backup(destination)
        sql = files("unitytranslator.resources").joinpath(f"schema-v{new_version}.sql").read_text()
        try:
            self.db.executescript(
                "BEGIN IMMEDIATE;\n" + sql + f"\nPRAGMA user_version={new_version};"
            )
            self.db.execute("INSERT INTO schema_migrations VALUES(?,?)", (new_version, now()))
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

    def recover_interrupted(self) -> None:
        with self.transaction() as db:
            db.execute(
                "UPDATE job_items SET work_version=work_version+1 WHERE status='processing' "
                "AND EXISTS(SELECT 1 FROM work_items w WHERE w.unit_id=job_items.unit_id "
                "AND w.status='processing' AND w.version=job_items.work_version)"
            )
            db.execute(
                "UPDATE work_items SET status='pending',version=version+1 WHERE status='processing'"
            )
            db.execute(
                "UPDATE job_items SET status='queued',claim_id=NULL "
                "WHERE status='processing' AND job_id IN "
                "(SELECT id FROM jobs WHERE cancel_requested=0)"
            )
            db.execute(
                "UPDATE job_items SET status='cancelled',claim_id=NULL "
                "WHERE status IN ('queued','processing') AND job_id IN "
                "(SELECT id FROM jobs WHERE cancel_requested=1)"
            )
            db.execute(
                "UPDATE jobs SET status=CASE WHEN cancel_requested=1 THEN 'cancelled' "
                "ELSE 'paused' END WHERE status IN ('running','pausing')"
            )
            db.execute("UPDATE translation_runs SET status='interrupted' WHERE status='processing'")

    def close(self) -> None:
        if self._review_context is not None:
            self._review_context.close()
        if self.connection is not None:
            self.connection.close()
            self.connection = None
        self.lock.close()

    def __enter__(self) -> "ProjectRepository":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        nested = self.db.in_transaction
        savepoint = "sp_" + uuid4().hex
        self.db.execute(f"SAVEPOINT {savepoint}" if nested else "BEGIN IMMEDIATE")
        try:
            yield self.db
            if nested:
                self.db.execute(f"RELEASE SAVEPOINT {savepoint}")
            else:
                self.db.commit()
        except BaseException:
            if nested:
                self.db.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
                self.db.execute(f"RELEASE SAVEPOINT {savepoint}")
            else:
                self.db.rollback()
            raise

    @contextmanager
    def neutral_transaction(self) -> Iterator[sqlite3.Connection]:
        """A transaction that writes no review data (only editor drafts). As a top-level
        transaction its changes are credited to neutral_changes, committed or rolled back, so
        review cache entries stay valid; nested inside another transaction it credits nothing."""
        top_level = not self.db.in_transaction
        before = self.db.total_changes
        try:
            with self.transaction() as db:
                yield db
        finally:
            if top_level and self.connection is not None:
                self.neutral_changes += self.connection.total_changes - before

    @property
    def review_cache(self) -> "ReviewCache":
        """In-memory review read cache of this connection (result lists, sidebar, search)."""
        if self._review_cache is None:
            from unitytranslator.review_cache import ReviewCache

            self._review_cache = ReviewCache(self)
        return self._review_cache

    @property
    def review_context(self) -> "ReviewContextCache":
        """Persisted story order and dialogue windows of the review (opened on first use)."""
        if self._review_context is None:
            from unitytranslator.review_context_cache import ReviewContextCache

            self._review_context = ReviewContextCache(self)
        return self._review_context

    def ingest_reader_result(
        self, result: ReaderResult, *, format_rules: str | None = None,
        progress: Callable[[str, int, int], None] | None = None,
    ) -> tuple[str, ...]:
        """Activate only a complete, validated built-in reader result, atomically.

        Ren'Py sources keep the project's persisted text rule. A new project takes the
        rule its sources were read with: renpy-text-v4 (self-closing custom tags, the
        extraction entry points' default), renpy-text-v3 (custom tags), and
        renpy-text-v2 otherwise. Only an explicit newer format_rules upgrades existing
        sources; downgrades are refused. ``progress`` is display only.
        """
        if not result.complete or not result.snapshots:
            raise ValueError("Incomplete source discovery cannot replace active sources.")
        renpy = {s.source.adapter_id for s in result.snapshots} <= {
            "renpy-templates", "renpy-scripts",
        }
        if format_rules is not None and (
            not renpy or format_rules not in RENPY_DESCRIPTOR_FORMATS
        ):
            raise ValueError("Text rules can only be selected for Ren'Py sources.")
        upgrade: str | None = None
        if renpy:
            # Readers declare renpy-text-v3 (v4) only when they read custom (self-closing)
            # tags.
            read = {s.source.format_rules for s in result.snapshots}
            persisted = self.renpy_format_rules()
            target = self.renpy_text_rules(
                format_rules, default=RENPY_SELF_CLOSING_FORMAT if RENPY_SELF_CLOSING_FORMAT in read
                else RENPY_TAG_FORMAT if RENPY_TAG_FORMAT in read else RENPY_STRING_FORMAT,
            )
            if any(target not in _RENPY_READ_TARGETS.get(rule, ()) for rule in read):
                raise ValueError(
                    "Ren'Py sources were read under another text rule; read them again."
                )
            if persisted is not None and persisted != target:
                upgrade = persisted
            result = replace(result, snapshots=tuple(
                replace(snapshot, source=replace(snapshot.source, format_rules=target))
                for snapshot in result.snapshots
            ))
        descriptors = [snapshot.source for snapshot in result.snapshots]
        identities = [source.logical_id for source in descriptors]
        units = [unit.unit_id for snapshot in result.snapshots for unit in snapshot.units]
        if len(set(identities)) != len(identities) or len(set(units)) != len(units):
            raise ValueError("Ambiguous source or record identities in reader result.")
        groups = {(s.adapter_id, s.profile_id, s.source_language) for s in descriptors}
        if len(groups) != 1:
            raise ValueError("A complete source set must belong to one adapter/profile/language.")
        with self.transaction() as db:
            if upgrade is not None:
                self._begin_renpy_rule_upgrade(db, target)
            written = 0

            def stored(count: int) -> None:
                if progress is not None:
                    progress("records", written + count, len(units))

            snapshots: tuple[str, ...] = ()
            for snapshot in result.snapshots:
                snapshots += (self.ingest(
                    snapshot.units, {**result.metadata, **snapshot.metadata},
                    source=snapshot.source, stored=stored,
                ),)
                written += len(snapshot.units)
            if progress is not None:
                progress("finish", 0, 0)
            # Retire absent sources only after every member succeeded. Their history stays.
            retired = db.execute(
                "SELECT id FROM source_descriptors WHERE adapter_id=? AND profile_id=? "
                "AND source_language=? AND active=1", next(iter(groups))
            ).fetchall() if result.replace_source_set else ()
            for row in retired:
                if row["id"] not in identities:
                    db.execute(
                        "UPDATE text_units SET active=0 WHERE logical_source_id=?", (row[0],)
                    )
                    db.execute("UPDATE source_descriptors SET active=0 WHERE id=?", (row[0],))
            if upgrade is not None:
                self._finish_renpy_rule_upgrade(db, identities, upgrade, target)
        return snapshots

    def renpy_text_rules(
        self, format_rules: str | None, *, default: str = RENPY_SELF_CLOSING_FORMAT,
    ) -> str:
        """The Ren'Py text rule an extraction applies: explicit, persisted or ``default``.

        Readers need it before reading, because renpy-text-v3 also accepts balanced
        custom tags and renpy-text-v4 registered self-closing ones. New projects take
        renpy-text-v4. Unknown values and downgrades are refused.
        """
        if format_rules is not None and format_rules not in RENPY_DESCRIPTOR_FORMATS:
            raise ValueError("Text rules can only be selected for Ren'Py sources.")
        persisted = self.renpy_format_rules()
        if persisted is not None and persisted not in RENPY_DESCRIPTOR_FORMATS:
            raise ValueError("Stored Ren'Py sources use an unknown text rule.")
        target = format_rules or persisted or default
        if persisted is not None and RENPY_DESCRIPTOR_FORMATS.index(
            target
        ) < RENPY_DESCRIPTOR_FORMATS.index(persisted):
            raise ValueError("Ren'Py text rules cannot be downgraded.")
        return target

    def _begin_renpy_rule_upgrade(self, db: sqlite3.Connection, target: str) -> None:
        if db.execute(
            "SELECT 1 FROM jobs WHERE status IN ('queued','running','pausing','paused')"
        ).fetchone():
            raise ValueError(
                "Finish or cancel unfinished jobs before upgrading Ren'Py text rules."
            )
        # Every Ren'Py descriptor, retired ones included, moves to the new rule together.
        for identifier, encoded in db.execute(
            "SELECT id,descriptor_json FROM source_descriptors "
            "WHERE adapter_id IN ('renpy-templates','renpy-scripts')"
        ).fetchall():
            value = json.loads(encoded)
            value["format_rules"] = target
            db.execute(
                "UPDATE source_descriptors SET descriptor_json=? WHERE id=?",
                (canonical(value), identifier),
            )

    def _finish_renpy_rule_upgrade(
        self, db: sqlite3.Connection, identities: Sequence[str], previous: str, target: str,
    ) -> None:
        """Invalidate only translations, retired ones included, that fail the new rule."""
        invalidated = []
        checked = 0
        # Without any '%', printf mode cannot change an earlier check; without any '{',
        # custom tags cannot. Both clauses are fixed SQL text.
        changes = []
        if previous == RENPY_FORMAT:
            changes.append(
                "(u.original_key LIKE 'string/%' "
                "AND (instr(s.source_text,'%')>0 OR instr(t.text,'%')>0))"
            )
        if target in (RENPY_TAG_FORMAT, RENPY_SELF_CLOSING_FORMAT):
            changes.append("instr(s.source_text,'{')>0 OR instr(t.text,'{')>0")
        for row in db.execute(
            "SELECT u.unit_id,s.source_text,t.text,w.approved_translation,u.original_key "
            "FROM text_units u "
            "JOIN source_revisions s ON s.id=u.source_revision JOIN work_items w USING(unit_id) "
            "JOIN translation_revisions t ON t.id=w.translation_revision "
            "WHERE (" + " OR ".join(changes) + ") AND u.logical_source_id IN "
            "(SELECT id FROM source_descriptors "
            "WHERE adapter_id IN ('renpy-templates','renpy-scripts'))"
        ).fetchall():
            checked += 1
            if format_issues(row[1], row[2], rules=unit_rules(target, str(row[4]))):
                invalidated.append((row[0], row[3] is not None))
                db.execute(
                    "UPDATE work_items SET status='needs_review',approved_source=NULL,"
                    "approved_translation=NULL,version=version+1 WHERE unit_id=?", (row[0],),
                )
        # The v1 to v2 record keeps its earlier shape; v3 checks more than string keys.
        record: dict[str, Any] = {
            "kind": "format_rules_upgrade", "from": previous, "to": target,
            "logical_ids": sorted(identities),
            ("checked_string_translations" if target == RENPY_STRING_FORMAT
             else "checked_translations"): checked,
            "invalidated_units": sorted(unit for unit, _ in invalidated),
            "invalidated_approvals": sum(approved for _, approved in invalidated),
        }
        db.execute(
            "INSERT INTO source_snapshots VALUES(?,?,?)", (uuid4().hex, now(), canonical(record)),
        )

    def ingest(
        self, units: Sequence[TextUnitDraft], metadata: dict[str, Any], *,
        source: SourceDescriptor | None = None,
        stored: Callable[[int], None] | None = None,
    ) -> str:
        if len({unit.unit_id for unit in units}) != len(units):
            raise ValueError("The source snapshot contains a duplicate identity.")
        for unit in units:
            if source is not None and (
                unit.source_file != source.source_file
                or (source.source_object != -1 and unit.source_object != source.source_object)
            ):
                raise ValueError("Record does not belong to the declared logical source.")
            if unit.source_language != self.source_language:
                raise ValueError(
                    "The snapshot source language does not match the project language."
                )
            if sha256(unit.source_text.encode("utf-8")).hexdigest() != unit.source_hash:
                raise ValueError("Source hash verification failed.")
            relative = Path(unit.source_file)
            if relative.is_absolute() or relative.drive or ".." in relative.parts:
                raise ValueError("The source location must be a safe, relative path.")
        snapshot = uuid4().hex
        scope = {unit.source_file for unit in units}
        descriptors = (
            [source] if source is not None
            else [SourceDescriptor.legacy(path, self.source_language) for path in sorted(scope)]
        )
        with self.transaction() as db:
            db.execute(
                "INSERT INTO source_snapshots VALUES(?,?,?)", (snapshot, now(), canonical(metadata))
            )
            for descriptor in descriptors:
                if descriptor.source_language != self.source_language:
                    raise ValueError("Source descriptor language differs from the project.")
                encoded = canonical(asdict(descriptor))
                previous = db.execute(
                    "SELECT * FROM source_descriptors WHERE id=?", (descriptor.logical_id,)
                ).fetchone()
                if previous is not None and (
                    previous["adapter_id"], previous["profile_id"], previous["schema_version"],
                    previous["source_file"], previous["source_language"],
                ) != (
                    descriptor.adapter_id, descriptor.profile_id, descriptor.schema_version,
                    descriptor.source_file, descriptor.source_language,
                ):
                    raise ValueError("Logical source identity cannot be reassigned.")
                if previous is not None and json.loads(previous["descriptor_json"]).get(
                    "format_rules", PROTECTED_FORMAT_VERSION
                ) != descriptor.format_rules:
                    raise ValueError("Source format changes require a new schema identity.")
                db.execute(
                    "INSERT INTO source_descriptors VALUES(?,?,?,?,?,?,?,?,1) "
                    "ON CONFLICT(id) DO UPDATE SET descriptor_json=excluded.descriptor_json,"
                    "source_object=excluded.source_object,active=1",
                    (descriptor.logical_id, descriptor.adapter_id, descriptor.profile_id,
                     descriptor.schema_version, descriptor.source_file, descriptor.source_object,
                     descriptor.source_language, encoded),
                )
                db.execute(
                    "INSERT INTO snapshot_sources VALUES(?,?,?)",
                    (snapshot, descriptor.logical_id, encoded),
                )
                db.execute(
                    "UPDATE text_units SET active=0 WHERE logical_source_id=?",
                    (descriptor.logical_id,),
                )
                if descriptor.profile_id == "legacy-i2":
                    db.execute(
                        "UPDATE text_units SET active=0 WHERE logical_source_id IS NULL "
                        "AND source_file=?", (descriptor.source_file,),
                    )
            for position, unit in enumerate(units):
                if stored is not None and position % 500 == 0:
                    stored(position)
                logical_id = (
                    source.logical_id if source is not None
                    else "legacy-file-v1:" + unit.source_file
                )
                meaning = {
                    key: value
                    for key, value in asdict(unit).items()
                    if key not in ("source_file", "source_object", "original_key")
                }
                revision = sha256(canonical(meaning).encode("utf-8")).hexdigest()
                old = db.execute(
                    "SELECT source_revision,source_file,logical_source_id "
                    "FROM text_units WHERE unit_id=?",
                    (unit.unit_id,),
                ).fetchone()
                if old is not None and old["logical_source_id"] not in (None, logical_id):
                    legacy_move = (
                        str(old["logical_source_id"]).startswith("legacy-file-v1:")
                        and (source is None or source.profile_id == "legacy-i2")
                    )
                    if not legacy_move:
                        raise ValueError("A record identity cannot move between logical sources.")
                if old is not None and old["source_file"] != unit.source_file:
                    previous = checked_path(self.paths.game / old["source_file"])
                    incoming = checked_path(self.paths.game / unit.source_file)
                    if not previous.is_relative_to(self.paths.game) or not incoming.is_relative_to(
                        self.paths.game
                    ):
                        raise ValueError("The source location is outside the game root.")
                    if previous != incoming and previous.exists():
                        raise ValueError(
                            "The logical source identity is ambiguous between two existing files; "
                            "previous records were preserved."
                        )
                db.execute(
                    "INSERT INTO text_units(unit_id,original_key,source_file,source_object) "
                    "VALUES(?,?,?,?) ON CONFLICT(unit_id) DO UPDATE SET "
                    "original_key=excluded.original_key,source_file=excluded.source_file,"
                    "source_object=excluded.source_object,active=1",
                    (unit.unit_id, unit.original_key, unit.source_file, unit.source_object),
                )
                db.execute(
                    "INSERT OR IGNORE INTO source_revisions VALUES(?,?,?,?,?,?,?,?)",
                    (
                        revision,
                        unit.unit_id,
                        unit.source_language,
                        unit.source_text,
                        unit.source_hash,
                        unit.category,
                        unit.context,
                        now(),
                    ),
                )
                db.execute(
                    "UPDATE text_units SET source_revision=?,active=1 WHERE unit_id=?",
                    (revision, unit.unit_id),
                )
                db.execute(
                    "UPDATE text_units SET logical_source_id=? WHERE unit_id=?",
                    (logical_id, unit.unit_id),
                )
                db.execute(
                    "INSERT OR IGNORE INTO work_items(unit_id,status) VALUES(?,'pending')",
                    (unit.unit_id,),
                )
                if old is not None and old["source_revision"] != revision:
                    db.execute(
                        "UPDATE work_items SET status='needs_review',translation_revision=NULL,"
                        "approved_source=NULL,approved_translation=NULL,version=version+1 "
                        "WHERE unit_id=?",
                        (unit.unit_id,),
                    )
                db.execute(
                    "INSERT INTO snapshot_units VALUES(?,?,?)", (snapshot, unit.unit_id, revision)
                )
        return snapshot

    def filters(
        self,
        search: str = "",
        status: str | None = None,
        category: str | None = None,
        affected: bool = False,
        *,
        file_prefix: str = "",
        key_prefix: str = "",
        speaker: str = "",
        origin: str | None = None,
        local_review: str | None = None,
        search_candidates: str | None = None,
    ) -> tuple[str, list[Any]]:
        """WHERE clause over u (text_units), s (current source), w (work) and t (current
        translation). Prefixes and the speaker compare exact characters, never patterns.

        ``search_candidates`` (review cache only) is a JSON array of unit IDs that is a
        superset of the search matches; it is ANDed before the unchanged search condition, so
        the selected set never changes."""
        conditions = ["u.active=1"]
        parameters: list[Any] = []
        for column, prefix in (("u.source_file", file_prefix), ("u.original_key", key_prefix)):
            if prefix:
                # SQLite LIKE ignores ASCII case; substr keeps the prefix exact and literal.
                conditions.append(f"substr({column},1,?)=?")
                parameters.extend((len(prefix), prefix))
        if speaker:
            # Ren'Py contexts carry "; speaker=<name>; "; the trailing ';' keeps "e" from
            # matching "eileen", and instr treats the value literally.
            conditions.append("instr(s.context,'; speaker=' || ? || ';')>0")
            parameters.append(speaker)
        if origin is not None:
            if origin not in REVIEW_ORIGINS:
                raise ValueError("Unknown translation origin filter.")
            conditions.append(
                "(CASE WHEN t.origin='import' AND memory_metadata(t.metadata_json) "
                f"THEN '{MEMORY_ORIGIN_DETAIL}' ELSE t.origin END)=?"
            )
            parameters.append(origin)
        if local_review is not None:
            reviewed = (
                "EXISTS(SELECT 1 FROM local_reviews r "
                "WHERE r.translation_revision=w.translation_revision{})"
            )
            coded = reviewed.format(
                " AND r.issues_json<>'[]' AND " + CURRENT_LOCAL_REVIEW
            )
            if local_review == "flagged":
                conditions.append(coded)
            elif local_review == "clean":
                conditions.append(f"{reviewed.format('')} AND NOT {coded}")
            elif local_review == "unreviewed":
                conditions.append(f"NOT {reviewed.format('')}")
            else:
                raise ValueError("Unknown local reviewer filter.")
        if affected:
            conditions.append("EXISTS(SELECT 1 FROM policy_impacts p WHERE p.unit_id=u.unit_id)")
        if status is not None:
            if status not in (
                "pending",
                "processing",
                "translated",
                "validation_error",
                "needs_review",
                "approved",
            ):
                raise ValueError("Unknown record status.")
            conditions.append("w.status=?")
            parameters.append(status)
        if category is not None:
            conditions.append("s.category=?")
            parameters.append(category)
        if search:
            if search_candidates is not None:
                conditions.append("u.unit_id IN (SELECT value FROM json_each(?))")
                parameters.append(search_candidates)
            source, target = search_folds(self.source_language, self.target_language)
            conditions.append(
                f"({source.sql}(s.source_text) LIKE ? ESCAPE '\\' OR "
                f"{target.sql}(COALESCE(t.text,'')) LIKE ? ESCAPE '\\' OR "
                "unicode_fold(u.original_key) LIKE ? ESCAPE '\\')"
            )
            parameters.extend(
                like_contains(needle)
                for needle in search_needles(search, self.source_language, self.target_language)
            )
        return " AND ".join(conditions), parameters

    def review_id_query(
        self,
        search: str = "",
        status: str | None = None,
        category: str | None = None,
        affected: bool = False,
        *,
        source_order: bool = False,
        search_candidates: str | None = None,
        **narrowing: Any,
    ) -> tuple[str, list[Any]]:
        """Ordered unit IDs of a review listing (no LIMIT). The source order joins the
        connection's temp.dialogue_order, which the caller prepares first."""
        where, parameters = self.filters(
            search, status, category, affected, search_candidates=search_candidates,
            **narrowing,
        )
        # The review-order index serves unfiltered/status/category pages. Selective search,
        # impact, prefix, speaker, origin and reviewer filters keep the schema-6 scan-and-sort
        # plan; walking the index in key order for few matches would visit every row through
        # random lookups.
        ordering = (
            "+u.original_key,u.unit_id"
            if search or affected or any(value not in ("", None) for value in narrowing.values())
            else "u.original_key,u.unit_id"
        )
        order_join = ""
        if source_order:
            order_join = "LEFT JOIN temp.dialogue_order o USING(unit_id) "
            ordering = "o.position IS NULL,o.position,u.original_key,u.unit_id"
        return (
            "SELECT u.unit_id FROM text_units u "
            "JOIN source_revisions s ON s.id=u.source_revision JOIN work_items w USING(unit_id) "
            "LEFT JOIN translation_revisions t ON t.id=w.translation_revision "
            f"{order_join}WHERE {where} ORDER BY {ordering}",
            parameters,
        )

    def page(
        self,
        offset: int = 0,
        limit: int = REVIEW_PAGE_SIZE,
        *,
        search: str = "",
        status: str | None = None,
        category: str | None = None,
        affected: bool = False,
        source_order: bool = False,
        **narrowing: Any,
    ) -> list[dict[str, Any]]:
        if offset < 0 or not 1 <= limit <= REVIEW_PAGE_SIZE:
            raise ValueError("Invalid page limit.")
        sql, parameters = self.review_id_query(
            search, status, category, affected, source_order=source_order, **narrowing,
        )
        if source_order:
            from unitytranslator.dialogue_context import DialogueContextStore

            DialogueContextStore(self).prepare_review_order()
        # Two steps: the sort carries only unit IDs, then the page's columns are fetched.
        cursor = self.db.execute(f"{sql} LIMIT ? OFFSET ?", (*parameters, limit, offset))
        return self.rows([row[0] for row in cursor])

    def rows(self, unit_ids: Sequence[str]) -> list[dict[str, Any]]:
        """Review page rows of the given units, in the given order, with the per-row review
        additions (format rules, control marker mismatch, translation memory origin)."""
        found: dict[str, sqlite3.Row] = {}
        for start in range(0, len(unit_ids), 500):
            chunk = unit_ids[start:start + 500]
            found.update((row["unit_id"], row) for row in self.db.execute(
                "SELECT u.*,s.source_text,s.source_hash,s.category,s.context,w.status,w.version,"
                "w.translation_revision,t.text AS translation,t.issues_json,"
                "t.origin AS translation_origin FROM text_units u "
                "JOIN source_revisions s ON s.id=u.source_revision "
                "JOIN work_items w USING(unit_id) "
                "LEFT JOIN translation_revisions t ON t.id=w.translation_revision "
                f"WHERE u.unit_id IN ({','.join('?' * len(chunk))})",
                tuple(chunk),
            ))
        result = [
            {**dict(found[unit_id]), "format_rules": self.format_rules(unit_id)}
            for unit_id in unit_ids if unit_id in found
        ]
        markers = self.control_markers()
        for item in result:
            if markers and item["translation"] and mismatch(
                item["source_text"], item["translation"], item["format_rules"], markers,
            ):
                # Stored issues predate the policy; review shows and skips this row.
                item["control_marker_mismatch"] = True
            if item["translation_origin"] == "import":
                metadata = json.loads(self.db.execute(
                    "SELECT metadata_json FROM translation_revisions WHERE id=?",
                    (item["translation_revision"],),
                ).fetchone()[0])
                if is_memory_metadata(metadata):
                    # Review shows where a reused candidate came from; it stays unapproved.
                    item["translation_origin"] = MEMORY_ORIGIN_DETAIL
                    item["memory_donor_key"] = metadata.get("donor_key") or metadata.get(
                        "original_metadata", {}
                    ).get("donor_key", "")
        return result

    def format_rules(self, unit_id: str) -> str:
        """Effective rule of one record; printf protection applies only to string keys."""
        row = self.db.execute(
            "SELECT d.descriptor_json,u.original_key FROM text_units u "
            "LEFT JOIN source_descriptors d ON d.id=u.logical_source_id WHERE u.unit_id=?",
            (unit_id,),
        ).fetchone()
        if row is None:
            return PROTECTED_FORMAT_VERSION
        return descriptor_format_rules(row[0], str(row[1]))

    def control_marker_version(self) -> str | None:
        """The active fixed control marker policy version; None keeps legacy behaviour."""
        row = self.db.execute(
            "SELECT value FROM project_settings WHERE key=?", (CONTROL_MARKERS_SETTING,)
        ).fetchone()
        return str(row[0]) if row is not None else None

    def control_markers(self, version: str | None = None) -> tuple[ControlMarker, ...]:
        """Markers of ``version`` (default: the active one); empty without a policy."""
        version = version if version is not None else self.control_marker_version()
        if version is None:
            return ()
        if self._control_markers is not None and self._control_markers[0] == version:
            return self._control_markers[1]
        row = self.db.execute(
            "SELECT value FROM project_settings WHERE key=?",
            (CONTROL_MARKERS_SETTING + ":" + version,),
        ).fetchone()
        if row is None:
            raise ValueError("The pinned control marker version was not found.")
        markers = parse_policy(json.loads(row[0]))
        self._control_markers = (version, markers)
        return markers

    def presentation_tag_version(self) -> str | None:
        """The active presentation-only tag policy version; None without one."""
        row = self.db.execute(
            "SELECT value FROM project_settings WHERE key=?", (PRESENTATION_TAGS_SETTING,)
        ).fetchone()
        return str(row[0]) if row is not None else None

    def presentation_tags(self, version: str | None = None) -> tuple[str, ...]:
        """Tag names of ``version`` (default: the active one); empty without a policy."""
        version = version if version is not None else self.presentation_tag_version()
        if version is None:
            return ()
        if self._presentation_tags is not None and self._presentation_tags[0] == version:
            return self._presentation_tags[1]
        row = self.db.execute(
            "SELECT value FROM project_settings WHERE key=?",
            (PRESENTATION_TAGS_SETTING + ":" + version,),
        ).fetchone()
        if row is None:
            raise ValueError("The pinned presentation tag version was not found.")
        names = parse_presentation_policy(json.loads(row[0]))
        self._presentation_tags = (version, names)
        return names

    def preserved_names(self, source_text: str, category: str, rules: str) -> tuple[str, ...]:
        """Preserved names of the active glossary that occur in ``source_text``."""
        from unitytranslator.policy import PolicyStore

        policy = PolicyStore(self)
        glossary = policy.compiled(policy.active_version("glossary"))
        return tuple(
            rule.target for rule in glossary.relevant(source_text, category, format_rules=rules)
            if rule.kind == "preserve_name"
        )

    def renpy_format_rules(self) -> str | None:
        """The single text rule of this project's Ren'Py sources, if any exist."""
        found = {
            json.loads(row[0]).get("format_rules") for row in self.db.execute(
                "SELECT descriptor_json FROM source_descriptors "
                "WHERE adapter_id IN ('renpy-templates','renpy-scripts')"
            )
        }
        if len(found) > 1:
            raise ValueError("Ren'Py sources use more than one text rule.")
        return str(next(iter(found))) if found else None

    def count(
        self,
        *,
        search: str = "",
        status: str | None = None,
        category: str | None = None,
        affected: bool = False,
        **narrowing: Any,
    ) -> int:
        where, parameters = self.filters(search, status, category, affected, **narrowing)
        row = self.db.execute(
            "SELECT count(*) FROM text_units u "
            "JOIN source_revisions s ON s.id=u.source_revision "
            "JOIN work_items w ON w.unit_id=u.unit_id "
            "LEFT JOIN translation_revisions t ON t.id=w.translation_revision "
            f"WHERE {where}",
            parameters,
        ).fetchone()
        return int(row[0])

    def edit(self, unit_id: str, version: int, text: str) -> bool:
        with self.transaction() as db:
            row = db.execute(
                "SELECT u.source_revision,u.active,w.version,t.text FROM text_units u "
                "JOIN work_items w USING(unit_id) LEFT JOIN translation_revisions t "
                "ON t.id=w.translation_revision WHERE u.unit_id=?",
                (unit_id,),
            ).fetchone()
            if row is None or row["version"] != version:
                raise ValueError("The record changed; reopen the current text.")
            if not row["active"]:
                # Reject before any state change: an inactive record keeps its approval.
                raise ValueError("Inactive records are history only and cannot be edited.")
            if row["text"] == text:
                return False
            source = db.execute(
                "SELECT source_text FROM source_revisions WHERE id=?", (row["source_revision"],)
            ).fetchone()[0]
            hard = format_issues(
                source, text, rules=self.format_rules(unit_id), markers=self.control_markers(),
            ) if text.strip() else ["empty"]
            if hard == [CONTROL_MARKER_ISSUE]:
                raise ValueError(
                    "The edit changes a fixed control marker; keep each marker exactly as in "
                    "the source. The existing translation was preserved."
                )
            if hard:
                raise ValueError(
                    "The edit failed the protected format check; the existing translation was "
                    "preserved."
                )
            db.execute(
                "UPDATE work_items SET status='pending',approved_source=NULL,"
                "approved_translation=NULL WHERE unit_id=?",
                (unit_id,),
            )
            return self.candidate(unit_id, row["source_revision"], version, text, "manual", {}, [])

    def candidate_identity(
        self, unit_id: str, source_revision: str, text: str, origin: str,
        metadata: dict[str, Any],
    ) -> tuple[str, dict[str, Any]]:
        """Return the content-addressed translation revision ID and its stored metadata."""
        rules = self.format_rules(unit_id)
        metadata = {
            **metadata,
            "review_checks_version": REVIEW_CHECKS_VERSION,
            "protected_format_version": rules,
        }
        markers = self.control_marker_version()
        if markers is not None and rules in RENPY_FORMATS:
            # Only projects with a control marker policy record it; others are unchanged.
            metadata["control_markers_version"] = markers
        tags = self.presentation_tag_version()
        if tags is not None and rules in RENPY_FORMATS:
            # The review hints of this candidate used the presentation-only tag policy.
            metadata["presentation_tags_version"] = tags
        identity = {
            "source_revision": source_revision,
            "language": self.target_language,
            "text": text,
            "origin": origin,
            "metadata": metadata,
        }
        return sha256(canonical(identity).encode("utf-8")).hexdigest(), metadata

    def candidate(
        self,
        unit_id: str,
        source_revision: str,
        version: int,
        text: str,
        origin: str,
        metadata: dict[str, Any],
        issues: list[str],
    ) -> bool:
        if origin not in ("model", "manual", "import") or not text.strip():
            raise ValueError("Invalid translation candidate.")
        revision, metadata = self.candidate_identity(
            unit_id, source_revision, text, origin, metadata
        )
        with self.transaction() as db:
            current = db.execute(
                "SELECT u.source_revision,u.active,s.source_text,s.source_language,"
                "s.category,w.* FROM text_units u "
                "JOIN source_revisions s ON s.id=u.source_revision "
                "JOIN work_items w ON w.unit_id=u.unit_id WHERE u.unit_id=?",
                (unit_id,),
            ).fetchone()
            if current is None or source_revision != current["source_revision"]:
                return False
            hard_issues, issues = self.candidate_issues(
                unit_id, current["source_text"], current["source_language"], text, issues,
                category=current["category"],
            )
            db.execute(
                "INSERT OR IGNORE INTO translation_revisions VALUES(?,?,?,?,?,?,?,?)",
                (
                    revision,
                    source_revision,
                    self.target_language,
                    text,
                    origin,
                    canonical(metadata),
                    canonical(issues),
                    now(),
                ),
            )
            if (
                not current["active"]
                or hard_issues
                or current["version"] != version
                or current["status"] == "approved"
            ):
                return False
            if current["translation_revision"] == revision:
                return True
            status = "needs_review" if issues else "translated"
            db.execute(
                "UPDATE work_items SET translation_revision=?,status=?,version=version+1 "
                "WHERE unit_id=?",
                (revision, status, unit_id),
            )
        return True

    def candidate_issues(
        self, unit_id: str, source_text: str, source_language: str, text: str,
        issues: list[str], *, category: str | None = None,
    ) -> tuple[list[str], list[str]]:
        """Return the protected-format issues and every stored issue of one candidate."""
        rules = self.format_rules(unit_id)
        markers = self.control_markers()
        hard_issues = format_issues(source_text, text, rules=rules, markers=markers)
        return hard_issues, sorted(set(
            issues + hard_issues + review_issues(
                source_text, text, source_language=source_language,
                target_language=self.target_language, rules=rules, category=category,
                markers=markers, presentation_tags=self.presentation_tags(),
                preserved_names=self.preserved_names(
                    source_text, category or "unknown", rules,
                ),
            )
        ))

    def add_history_candidate(
        self, unit_id: str, source_revision: str, text: str, origin: str,
        metadata: dict[str, Any],
    ) -> str:
        """Store a candidate for the current source in history only.

        The record's current translation, status, approval and version are unchanged;
        a reviewer selects the candidate explicitly with select_candidate.
        """
        if origin not in ("model", "manual", "import") or not text.strip():
            raise ValueError("Invalid translation candidate.")
        revision, metadata = self.candidate_identity(
            unit_id, source_revision, text, origin, metadata
        )
        with self.transaction() as db:
            current = db.execute(
                "SELECT u.source_revision,u.active,s.source_text,s.source_language,s.category "
                "FROM text_units u JOIN source_revisions s ON s.id=u.source_revision "
                "WHERE u.unit_id=?",
                (unit_id,),
            ).fetchone()
            if current is None or not current["active"] or (
                current["source_revision"] != source_revision
            ):
                raise ValueError("The candidate or source changed; reopen the current history.")
            hard_issues, issues = self.candidate_issues(
                unit_id, current["source_text"], current["source_language"], text, [],
                category=current["category"],
            )
            if hard_issues:
                raise ValueError(
                    "The candidate failed the protected format check; the existing text was "
                    "preserved."
                )
            db.execute(
                "INSERT OR IGNORE INTO translation_revisions VALUES(?,?,?,?,?,?,?,?)",
                (revision, source_revision, self.target_language, text, origin,
                 canonical(metadata), canonical(issues), now()),
            )
        return revision

    def approve(self, unit_id: str, version: int) -> None:
        with self.transaction() as db:
            row = db.execute(
                "SELECT u.source_revision,u.active,w.* FROM text_units u "
                "JOIN work_items w USING(unit_id) WHERE unit_id=?",
                (unit_id,),
            ).fetchone()
            if (
                row is None
                or not row["active"]
                or row["version"] != version
                or row["translation_revision"] is None
                or row["status"] not in ("translated", "needs_review", "approved")
            ):
                raise ValueError("Approval requires a current, validated translation candidate.")
            texts = db.execute(
                "SELECT s.source_text,t.text FROM source_revisions s,translation_revisions t "
                "WHERE s.id=? AND t.id=?", (row["source_revision"], row["translation_revision"]),
            ).fetchone()
            # A rule upgrade can make an older candidate invalid; never approve it.
            hard = format_issues(
                texts[0], texts[1], rules=self.format_rules(unit_id),
                markers=self.control_markers(),
            )
            if hard == [CONTROL_MARKER_ISSUE]:
                raise ValueError(
                    "The current translation changes a fixed control marker and cannot be "
                    "approved."
                )
            if hard:
                raise ValueError("The current translation fails its protected format rules.")
            impact = db.execute(
                "SELECT 1 FROM policy_impacts WHERE unit_id=?", (unit_id,)
            ).fetchone()
            if row["status"] == "approved" and not impact:
                return
            if impact:
                policies = dict(db.execute("SELECT key,value FROM project_settings"))
                db.execute(
                    "INSERT INTO source_snapshots VALUES(?,?,?)",
                    (
                        uuid4().hex,
                        now(),
                        canonical(
                            {
                                "kind": "human_policy_review",
                                "unit_id": unit_id,
                                "source_revision": row["source_revision"],
                                "translation_revision": row["translation_revision"],
                                "glossary_version": policies.get("glossary"),
                                "style_version": policies.get("style"),
                                **policy_snapshot(policies),
                            }
                        ),
                    ),
                )
            db.execute(
                "UPDATE work_items SET status='approved',approved_source=?,"
                "approved_translation=translation_revision,version=version+1 WHERE unit_id=?",
                (row["source_revision"], unit_id),
            )
            db.execute("DELETE FROM policy_impacts WHERE unit_id=?", (unit_id,))

    def history(self, unit_id: str) -> dict[str, Any]:
        current = self.db.execute(
            "SELECT u.source_revision,u.active,w.version,w.status,w.translation_revision "
            "FROM text_units u JOIN work_items w USING(unit_id) WHERE unit_id=?",
            (unit_id,),
        ).fetchone()
        if current is None:
            raise ValueError("Record not found.")
        rows = [
            dict(row)
            for row in self.db.execute(
                "SELECT t.*,s.source_text,s.context FROM translation_revisions t "
                "JOIN source_revisions s ON s.id=t.source_revision WHERE s.unit_id=? "
                "ORDER BY t.created_at DESC,t.rowid DESC LIMIT 200",
                (unit_id,),
            )
        ]
        return {"unit_id": unit_id, "current": dict(current), "revisions": rows}

    def select_candidate(
        self,
        unit_id: str,
        version: int,
        revision: str,
        *,
        replace_approved: bool = False,
    ) -> bool:
        with self.transaction() as db:
            current = db.execute(
                "SELECT u.source_revision,u.active,w.* FROM text_units u "
                "JOIN work_items w USING(unit_id) WHERE unit_id=?",
                (unit_id,),
            ).fetchone()
            candidate = db.execute(
                "SELECT t.*,s.unit_id,s.source_text FROM translation_revisions t "
                "JOIN source_revisions s ON s.id=t.source_revision WHERE t.id=?",
                (revision,),
            ).fetchone()
            if (
                current is None
                or candidate is None
                or not current["active"]
                or current["version"] != version
                or candidate["unit_id"] != unit_id
                or candidate["source_revision"] != current["source_revision"]
                or candidate["target_language"] != self.target_language
            ):
                raise ValueError("The candidate or source changed; reopen the current history.")
            if current["translation_revision"] == revision:
                return False
            if current["status"] == "approved" and not replace_approved:
                raise ValueError(
                    "Replacing approved text requires an explicit candidate selection."
                )
            if not candidate["text"].strip() or format_issues(
                candidate["source_text"], candidate["text"], rules=self.format_rules(unit_id),
                markers=self.control_markers(),
            ):
                raise ValueError(
                    "The candidate failed the protected format check; the existing text was "
                    "preserved."
                )
            issues = json.loads(candidate["issues_json"])
            status = "needs_review" if issues else "translated"
            db.execute(
                "UPDATE work_items SET translation_revision=?,status=?,approved_source=NULL,"
                "approved_translation=NULL,version=version+1 WHERE unit_id=?",
                (revision, status, unit_id),
            )
            return True
