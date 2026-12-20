"""In-memory review read cache of one project connection.

Ordered result lists and sidebar values are kept per review data generation
``(total_changes - neutral_changes, PRAGMA data_version)``: any write on the connection
(rolled back or not, temporary tables included) or a commit by another connection starts a
new generation, which only over-invalidates. Inside a transaction nothing is read from or
stored in the cache. Editor draft writes run in neutral transactions and keep entries valid;
no cached value reads editor_drafts.

The folded-text search prefilter only narrows the scanned rows: it yields a superset of the
records that match the unchanged LIKE search condition, which is still applied.
"""

import json
import logging
import sqlite3
import sys
import weakref
from array import array
from bisect import bisect_right
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator, Mapping
from typing import TYPE_CHECKING, Any

from unitytranslator.repository import (
    like_contains,
    review_filters,
    search_folds,
    search_needles,
)

if TYPE_CHECKING:
    from unitytranslator.repository import ProjectRepository

Generation = tuple[int, int]
FilterKey = tuple[tuple[str, Any], ...]
ListKey = tuple[FilterKey, str, str | None]

LOGGER = logging.getLogger(__name__)
# Ordered result lists kept per generation (least recently used are dropped).
LIST_ENTRIES = 8
# A search with more candidate records than this is dense: the plain scan is used.
PREFILTER_CAP = 20_000
# Upper bound of the folded-text index in bytes; above it searches use the plain scan.
FOLD_BUDGET = 256 * 1024 * 1024
# SQLite's default LIKE pattern limit; longer patterns must still fail as before.
LIKE_PATTERN_LIMIT = 50_000
# Rows per folded text chunk, so one wide character widens only its own chunk.
CHUNK_ROWS = 4096


class OverBudget(Exception):
    """The folded-text index passed its memory budget while it was read."""


def chunk_size(text: str, starts: "array[int]", refs: list[str]) -> int:
    """Bytes of one chunk: its text, offsets, reference list and every reference string."""
    return (
        sys.getsizeof(text) + sys.getsizeof(starts) + sys.getsizeof(refs)
        + sum(map(sys.getsizeof, refs))
    )


class FoldColumn:
    """Folded texts of one column as NUL-joined chunks with row start offsets.

    A needle without NUL cannot span two rows, so ``text.find`` hits map to exactly one row.
    """

    def __init__(self) -> None:
        self.chunks: list[tuple[str, array[int], list[str]]] = []
        self.rows = 0
        # Largest rowid read (append-only tables only).
        self.high_water = 0
        # Bytes of the stored chunks (see chunk_size), kept up to date while reading.
        self.bytes = 0

    def extend(self, items: Iterable[tuple[str, str]], limit: int | None = None) -> None:
        """Append (reference, folded text) rows; OverBudget once the column passes ``limit``
        bytes (checked per chunk, so reading stops early instead of after the whole table)."""
        pending_texts: list[str] = []
        pending_refs: list[str] = []
        for reference, folded in items:
            pending_texts.append(folded)
            pending_refs.append(reference)
            if len(pending_texts) >= CHUNK_ROWS:
                self._append(pending_texts, pending_refs, limit)
                pending_texts, pending_refs = [], []
        if pending_texts:
            self._append(pending_texts, pending_refs, limit)

    def _append(self, texts: list[str], refs: list[str], limit: int | None = None) -> None:
        self._store(texts, refs)
        if limit is not None and self.bytes > limit:
            raise OverBudget

    def _store(self, texts: list[str], refs: list[str]) -> None:
        if self.chunks and len(self.chunks[-1][2]) < CHUNK_ROWS:
            # Refill the last partial chunk so small catch-ups do not multiply chunks.
            text, starts, old_refs = self.chunks.pop()
            self.bytes -= chunk_size(text, starts, old_refs)
            room = CHUNK_ROWS - len(old_refs)
            head_texts, head_refs = texts[:room], refs[:room]
            offset = len(text)
            new_starts = array("q", starts)
            for folded in head_texts:
                new_starts.append(offset)
                offset += len(folded) + 1
            merged = (text + "\0".join(head_texts) + "\0", new_starts, old_refs + head_refs)
            self.chunks.append(merged)
            self.bytes += chunk_size(*merged)
            self.rows += len(head_refs)
            texts, refs = texts[room:], refs[room:]
            if not texts:
                return
        starts = array("q")
        offset = 0
        for folded in texts:
            starts.append(offset)
            offset += len(folded) + 1
        chunk = ("\0".join(texts) + "\0", starts, list(refs))
        self.chunks.append(chunk)
        self.bytes += chunk_size(*chunk)
        self.rows += len(refs)

    def search(self, needle: str, found: set[str], cap: int) -> bool:
        """Add the references of rows containing ``needle``; False above ``cap``."""
        for text, starts, refs in self.chunks:
            position = text.find(needle)
            while position >= 0:
                row = bisect_right(starts, position) - 1
                found.add(refs[row])
                if len(found) > cap:
                    return False
                following = starts[row + 1] if row + 1 < len(starts) else len(text)
                position = text.find(needle, following)
        return True

    def size(self) -> int:
        return self.bytes


class FoldIndex:
    """Folded source, translation and key texts for the search prefilter.

    source: every source revision (rowid order; reference = unit ID); target: every
    translation revision (rowid order; reference = revision ID); key: every text unit's
    casefolded original key. Revision tables are append-only and immutable, so a new
    generation reads only rows above the high-water rowid; a count/max(rowid) mismatch
    rebuilds. The key column is rebuilt on each catch-up. A commit by another connection
    (data_version) rebuilds everything.
    """

    def __init__(self) -> None:
        self.source = FoldColumn()
        self.target = FoldColumn()
        self.key = FoldColumn()
        self.generation: Generation | None = None
        self.data_version: int | None = None
        self.over_budget = False
        self.builds = 0
        self.catch_ups = 0

    def refresh(
        self, db: sqlite3.Connection, generation: Generation,
        folds: tuple[Callable[[str], str], Callable[[str], str]],
    ) -> bool:
        """Bring the index to ``generation`` (outside transactions only); False if unusable."""
        if self.over_budget:
            return False
        if self.generation == generation:
            return True
        try:
            if self.data_version != generation[1] or self.generation is None or not (
                self._catch_up(db, folds)
            ):
                self._build(db, folds)
        except OverBudget:
            LOGGER.warning("The review search index exceeds its memory budget; it is disabled.")
            self.over_budget = True
            self.source, self.target, self.key = FoldColumn(), FoldColumn(), FoldColumn()
            self.generation = self.data_version = None
            return False
        self.generation = generation
        self.data_version = generation[1]
        return True

    def size(self) -> int:
        return self.source.size() + self.target.size() + self.key.size()

    def _limit(self, column: FoldColumn) -> int:
        """Bytes ``column`` may reach while the other columns keep their size."""
        return FOLD_BUDGET - (self.size() - column.size())

    def _build(
        self, db: sqlite3.Connection, folds: tuple[Callable[[str], str], Callable[[str], str]],
    ) -> None:
        self.builds += 1
        self.source, self.target, self.key = FoldColumn(), FoldColumn(), FoldColumn()
        self._read(db, folds, 0, 0)
        self._keys(db)

    def _catch_up(
        self, db: sqlite3.Connection, folds: tuple[Callable[[str], str], Callable[[str], str]],
    ) -> bool:
        self.catch_ups += 1
        self._read(db, folds, self.source.high_water, self.target.high_water)
        for column, table in ((self.source, "source_revisions"),
                              (self.target, "translation_revisions")):
            rows, high_water = db.execute(
                f"SELECT count(*),coalesce(max(rowid),0) FROM {table}"
            ).fetchone()
            if (rows, high_water) != (column.rows, column.high_water):
                return False
        self._keys(db)
        return True

    def _read(
        self, db: sqlite3.Connection, folds: tuple[Callable[[str], str], Callable[[str], str]],
        source_after: int, target_after: int,
    ) -> None:
        fold_source, fold_target = folds
        for column, sql, after, fold in (
            (self.source, "SELECT rowid,unit_id,source_text FROM source_revisions",
             source_after, fold_source),
            (self.target, "SELECT rowid,id,text FROM translation_revisions",
             target_after, fold_target),
        ):
            cursor = db.execute(f"{sql} WHERE rowid>? ORDER BY rowid", (after,))
            last = [after]

            def folded(
                cursor: sqlite3.Cursor = cursor, last: list[int] = last,
                fold: Callable[[str], str] = fold,
            ) -> Iterator[tuple[str, str]]:
                for rowid, reference, text in cursor:
                    last[0] = rowid
                    yield str(reference), fold(str(text))

            column.extend(folded(), self._limit(column))
            column.high_water = int(last[0])

    def _keys(self, db: sqlite3.Connection) -> None:
        self.key = FoldColumn()
        self.key.extend(
            ((str(row[0]), str(row[1]).casefold())
             for row in db.execute("SELECT unit_id,original_key FROM text_units")),
            self._limit(self.key),
        )


class ReviewCache:
    """Per-repository cache of review listings; see the module documentation."""

    def __init__(self, repository: "ProjectRepository") -> None:
        self._repository = weakref.ref(repository)
        self.generation: Generation | None = None
        self.lists: OrderedDict[ListKey, list[str]] = OrderedDict()
        self.sidebar_values: dict[str, Any] | None = None
        self.fold = FoldIndex()
        # Shared unit ID strings of the stored lists of this generation.
        self._names: dict[str, str] = {}
        self._json1: bool | None = None
        # Tests switch the prefilter off to compare with the plain scan.
        self.prefilter_enabled = True
        self.prefilter_used = 0

    @property
    def repo(self) -> "ProjectRepository":
        repository = self._repository()
        if repository is None:
            raise ValueError("The project store is closed.")
        return repository

    def current(self) -> Generation:
        repo = self.repo
        db = repo.db
        version = int(db.execute("PRAGMA data_version").fetchone()[0])
        return db.total_changes - repo.neutral_changes, version

    def clear(self) -> None:
        self.lists.clear()
        self.sidebar_values = None
        self._names = {}

    def sync(self) -> bool:
        """True when entries may be read and stored (outside a transaction)."""
        generation = self.current()
        if self.repo.db.in_transaction:
            if generation != self.generation:
                self.clear()
                self.generation = None
            return False
        if generation != self.generation:
            self.clear()
            self.generation = generation
        return True

    def ids(
        self, filters: Mapping[str, Any], *, story_order: str | None = None,
        positions: Mapping[str, int] | None = None,
    ) -> list[str]:
        """The complete ordered unit IDs of a review listing; do not modify the result.

        Key order by default. With ``story_order`` the listing follows the source story order:
        ``positions`` (unit ID to its unique story position) of that order identity, or
        without them the connection's prepared temp.dialogue_order of that identity.
        """
        mode = "key" if story_order is None else "story"
        validated = review_filters(dict(filters))
        key: ListKey = (
            tuple(sorted(validated.items(), key=lambda item: item[0])), mode, story_order,
        )
        usable = self.sync()
        if usable:
            found = self.lists.get(key)
            if found is not None:
                self.lists.move_to_end(key)
                return found
        if mode == "story" and positions is not None:
            # The key listing is ordered by (original_key, unit_id); a stable sort by the
            # unique positions, unpositioned last, equals today's ORDER BY o.position IS NULL,
            # o.position, u.original_key, u.unit_id.
            unpositioned = len(positions)
            result = sorted(
                self.ids(validated), key=lambda unit: positions.get(unit, unpositioned),
            )
            if usable and self.sync():
                self.lists[key] = result
                while len(self.lists) > LIST_ENTRIES:
                    self.lists.popitem(last=False)
            return result
        candidates = self._candidates(validated["search"]) if usable else None
        sql, parameters = self.repo.review_id_query(
            **validated, source_order=mode == "story", search_candidates=candidates,
        )
        cursor = self.repo.db.execute(sql, parameters)
        if not usable:
            return [row[0] for row in cursor]
        names = self._names
        result = [names.setdefault(row[0], row[0]) for row in cursor]
        self.lists[key] = result
        while len(self.lists) > LIST_ENTRIES:
            self.lists.popitem(last=False)
        return result

    def sidebar(self) -> dict[str, Any]:
        """Totals, source adapters, shareable availability and categories of the page."""
        usable = self.sync()
        values = self.sidebar_values if usable else None
        if values is None:
            values = self._sidebar()
            if usable:
                self.sidebar_values = values
        return {
            "totals": dict(values["totals"]),
            "shareable_available": values["shareable_available"],
            "source_adapters": list(values["source_adapters"]),
            "categories": list(values["categories"]),
        }

    def _sidebar(self) -> dict[str, Any]:
        from unitytranslator.shareable import supports_shareable_patch

        repo = self.repo
        return {
            "totals": dict(
                repo.db.execute(
                    "SELECT count(*) AS total, "
                    "coalesce(sum(w.translation_revision IS NOT NULL),0) AS translated, "
                    "coalesce(sum(w.status='approved'),0) AS approved, "
                    "coalesce(sum(w.status!='approved' AND "
                    "w.translation_revision IS NULL),0) AS pilot_eligible "
                    "FROM text_units u JOIN work_items w USING(unit_id) WHERE u.active=1"
                ).fetchone()
            ),
            "shareable_available": supports_shareable_patch(repo),
            "source_adapters": [row[0] for row in repo.db.execute(
                "SELECT DISTINCT d.adapter_id FROM text_units u "
                "JOIN source_descriptors d ON d.id=u.logical_source_id "
                "WHERE u.active=1 AND d.active=1 ORDER BY d.adapter_id"
            )],
            "categories": [
                r[0]
                for r in repo.db.execute(
                    "SELECT DISTINCT category FROM source_revisions ORDER BY category"
                )
            ],
        }

    def json1(self) -> bool:
        if self._json1 is None:
            try:
                self.repo.db.execute("SELECT count(*) FROM json_each('[]')").fetchone()
                self._json1 = True
            except sqlite3.OperationalError:
                self._json1 = False
        return self._json1

    def _candidates(self, search: str) -> str | None:
        """JSON unit IDs that include every search match, or None for the plain scan.

        Exact superset: casefold and the Turkish fold never produce ASCII uppercase, so
        SQLite's ASCII-case-insensitive LIKE over folded text with an escaped pattern equals
        a Python substring test of the same folded strings; LIKE stops at a NUL inside the
        text where Python does not, which only adds candidates. A unit's current source
        revision is among all source revisions of that unit; a current translation matches
        through work_items.translation_revision, the column of the LIKE's join.
        """
        if not search or not self.prefilter_enabled or "\0" in search:
            return None
        repo = self.repo
        needles = search_needles(search, repo.source_language, repo.target_language)
        if not all(needles) or any(
            len(like_contains(needle).encode("utf-8")) > LIKE_PATTERN_LIMIT for needle in needles
        ):
            return None  # Keep the plain scan and its "pattern too complex" error.
        if not self.json1() or self.generation is None:
            return None
        source, target = search_folds(repo.source_language, repo.target_language)
        if not self.fold.refresh(repo.db, self.generation, (source.fold, target.fold)):
            return None
        units: set[str] = set()
        revisions: set[str] = set()
        if not (
            self.fold.source.search(needles.source, units, PREFILTER_CAP)
            and self.fold.key.search(needles.key, units, PREFILTER_CAP)
            and self.fold.target.search(needles.target, revisions, PREFILTER_CAP)
        ):
            return None
        if revisions:
            units.update(row[0] for row in repo.db.execute(
                "SELECT unit_id FROM work_items "
                "WHERE translation_revision IN (SELECT value FROM json_each(?))",
                (json.dumps(sorted(revisions), ensure_ascii=False),),
            ))
            if len(units) > PREFILTER_CAP:
                return None
        self.prefilter_used += 1
        return json.dumps(sorted(units), ensure_ascii=False)
