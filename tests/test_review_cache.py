"""Review cache: generations, neutral draft writes, exact listings and the search prefilter.

Synthetic data only. The pre-cache page command is kept below as the equality oracle.
"""

import asyncio
import json
import os
import random
import sqlite3
import sys
import time
from collections.abc import Mapping
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest
from test_jobs import profile

from unitytranslator import local_review
from unitytranslator.application import ApplicationSession
from unitytranslator.control_markers import validated
from unitytranslator.dialogue_context import DialogueContextStore
from unitytranslator.domain import TextUnitDraft
from unitytranslator.editor_drafts import EditorDraftStore
from unitytranslator.filesystem import ProjectPaths
from unitytranslator.jobs import JobStore
from unitytranslator.language import turkish_lower
from unitytranslator.local_review import attach as attach_local_reviews
from unitytranslator.policy import PolicyStore
from unitytranslator.renpy_format import RENPY_FORMATS
from unitytranslator.renpy_scripts import parse_scripts
from unitytranslator.repository import (
    MEMORY_ORIGIN_DETAIL,
    REVIEW_FILTER_DEFAULTS,
    REVIEW_PAGE_SIZE,
    ProjectRepository,
    is_memory_metadata,
    review_filters,
)
from unitytranslator.review_cache import PREFILTER_CAP
from unitytranslator.review_selection import matching_review_preview
from unitytranslator.shareable import supports_shareable_patch
from unitytranslator.source_contracts import ReaderResult

STORY = "source-window-v1"
REVIEWER = {
    "prompt_version": "review-v1", "provider": "llama-cpp", "model": "synthetic",
    "reasoning_effort": "default", "temperature": 0.2, "structured_output": True,
}
MARKERS = validated([{"literal": " (disabled)", "role": "suffix"}])
# Synthetic lines (not game data) with case, Turkish, German, LIKE and quoting edge cases.
SPECIAL = [
    "Money talks.", "money MONEY", "İstanbul İs big.", "Işık ılık.", "Die Straße STRASSE.",
    "Only 100% sure.", "a_b and axb.", "back\\\\slash", "say \\\"hi\\\" now",
    "emoji \U0001F600 here", "three   spaces", "NEAR( it", "Buy it (disabled)", "ẞ big",
]
SPEAKERS = ("e", "eileen", "")


def say(index: int) -> str:
    text = SPECIAL[index] if index < len(SPECIAL) else f"Line {index:03d} ab story"
    speaker = SPEAKERS[index % 3]
    return f'    {speaker + " " if speaker else ""}"{text}"\n'


def script(lines: int) -> str:
    return "label start:\n" + "".join(say(index) for index in range(lines))


def ingest_script(repo: ProjectRepository, source: str) -> None:
    document = parse_scripts([("s.rpy", source.encode())], "a" * 64)
    snapshot = document.snapshot("game/s.rpy", repo.source_language)
    repo.ingest_reader_result(ReaderResult((snapshot,), True, {
        "complete_source_set": True, "adapter_id": "renpy-scripts",
    }))


def legacy(key: str, text: str, language: str, file: str = "Data/ui.txt") -> TextUnitDraft:
    return TextUnitDraft(
        key, key, file, 0, language, text, sha256(text.encode()).hexdigest(), "ui", "",
    )


def state(repo: ProjectRepository, unit_id: str) -> sqlite3.Row:
    row: sqlite3.Row = repo.db.execute(
        "SELECT u.source_revision,w.version FROM text_units u JOIN work_items w "
        "USING(unit_id) WHERE unit_id=?", (unit_id,),
    ).fetchone()
    return row


def candidate(
    repo: ProjectRepository, unit_id: str, text: str, origin: str = "model",
    metadata: dict[str, Any] | None = None,
) -> None:
    row = state(repo, unit_id)
    assert repo.candidate(
        unit_id, row["source_revision"], row["version"], text, origin, metadata or {}, [],
    )


def build(repo: ProjectRepository, lines: int = 430) -> list[str]:
    """A mixed project: Ren'Py story units, legacy units without order and every state."""
    ingest_script(repo, script(lines))
    repo.ingest([
        legacy(f"UI/{index:03}", f"Menu {index} money" if index % 7 == 0 else f"Menu {index}",
               repo.source_language)
        for index in range(40)
    ], {})
    units = [row[0] for row in repo.db.execute(
        "SELECT unit_id FROM text_units WHERE active=1 ORDER BY original_key,unit_id"
    )]
    for number, unit in enumerate(units):
        kind = number % 9
        if kind == 1:
            candidate(repo, unit, f"Çeviri {number} para Işık")
        elif kind == 2:
            row = state(repo, unit)
            assert repo.edit(unit, row["version"], f"Elle {number} İstanbul")
        elif kind == 3:
            candidate(repo, unit, f"Bellek {number}", "import", {
                "origin_detail": MEMORY_ORIGIN_DETAIL, "donor_key": units[0],
            })
        elif kind == 4:
            candidate(repo, unit, f"İçe {number} 100%", "import", {"source": "x"})
        elif kind == 5:
            candidate(repo, unit, f"Onay {number} straße")
            repo.approve(unit, state(repo, unit)["version"])
        elif kind == 6:
            candidate(repo, unit, f"Göz {number}")
            repo.db.execute("UPDATE work_items SET status='needs_review' WHERE unit_id=?", (unit,))
        elif kind == 7:
            candidate(repo, unit, f"Çevrildi {number} ab")
            repo.db.execute("UPDATE work_items SET status='translated' WHERE unit_id=?", (unit,))
    for number, unit in enumerate(units[:60]):
        revision = repo.db.execute(
            "SELECT translation_revision FROM work_items WHERE unit_id=?", (unit,),
        ).fetchone()[0]
        if revision is not None and number % 2:
            local_review.store(
                repo, {"unit_id": unit, "translation_revision": revision}, REVIEWER, "a",
                {"issues": ["meaning_review"] if number % 4 == 1 else [], "note": "",
                 "metadata": {}},
            )
    drafts = EditorDraftStore(repo)
    for unit in units[5:400:37]:
        row = state(repo, unit)
        drafts.put(unit, row["source_revision"], row["version"], f"Taslak {unit}")
    return units


# ---------------------------------------------------------------- pre-cache oracle (0.6.0)


# Verbatim copy of ProjectRepository.filters() of 0.6.0 (commit 6bbd9ab), so a later edit of
# filters() cannot change the oracle together with the code under test.
OLD_REVIEW_ORIGINS = ("model", "manual", "import", "translation_memory")


def old_filters_060(
    self: ProjectRepository,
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
) -> tuple[str, list[Any]]:
    conditions = ["u.active=1"]
    parameters: list[Any] = []
    for column, prefix in (("u.source_file", file_prefix), ("u.original_key", key_prefix)):
        if prefix:
            conditions.append(f"substr({column},1,?)=?")
            parameters.extend((len(prefix), prefix))
    if speaker:
        conditions.append("instr(s.context,'; speaker=' || ? || ';')>0")
        parameters.append(speaker)
    if origin is not None:
        if origin not in OLD_REVIEW_ORIGINS:
            raise ValueError("Unknown translation origin filter.")
        conditions.append(
            "(CASE WHEN t.origin='import' AND memory_metadata(t.metadata_json) "
            "THEN 'translation_memory' ELSE t.origin END)=?"
        )
        parameters.append(origin)
    if local_review is not None:
        reviewed = (
            "EXISTS(SELECT 1 FROM local_reviews r "
            "WHERE r.translation_revision=w.translation_revision{})"
        )
        coded = reviewed.format(" AND r.issues_json<>'[]'")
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
        source_func = "tr_lower" if self.source_language == "tr" else "unicode_fold"
        target_func = "tr_lower" if self.target_language == "tr" else "unicode_fold"
        conditions.append(
            f"({source_func}(s.source_text) LIKE ? ESCAPE '\\' OR "
            f"{target_func}(COALESCE(t.text,'')) LIKE ? ESCAPE '\\' OR "
            "unicode_fold(u.original_key) LIKE ? ESCAPE '\\')"
        )
        for normalized in (
            turkish_lower(search) if source_func == "tr_lower" else search.casefold(),
            turkish_lower(search) if target_func == "tr_lower" else search.casefold(),
            search.casefold(),
        ):
            parameters.append(
                "%"
                + normalized.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                + "%"
            )
    return " AND ".join(conditions), parameters


def old_filters(repo: ProjectRepository, filters: Mapping[str, Any]) -> tuple[str, list[Any]]:
    return old_filters_060(repo, **filters)


def old_count(repo: ProjectRepository, filters: Mapping[str, Any]) -> int:
    where, parameters = old_filters(repo, filters)
    return int(repo.db.execute(
        "SELECT count(*) FROM text_units u JOIN source_revisions s ON s.id=u.source_revision "
        "JOIN work_items w ON w.unit_id=u.unit_id "
        "LEFT JOIN translation_revisions t ON t.id=w.translation_revision "
        f"WHERE {where}", parameters,
    ).fetchone()[0])


def old_page(
    repo: ProjectRepository, offset: int, filters: Mapping[str, Any], source_order: bool,
) -> list[dict[str, Any]]:
    where, parameters = old_filters(repo, filters)
    narrowing = {
        key: filters[key]
        for key in ("file_prefix", "key_prefix", "speaker", "origin", "local_review")
    }
    ordering = (
        "+u.original_key,u.unit_id"
        if filters["search"] or filters["affected"] or any(
            value not in ("", None) for value in narrowing.values()
        )
        else "u.original_key,u.unit_id"
    )
    order_join = ""
    if source_order:
        DialogueContextStore(repo).prepare_review_order()
        order_join = "LEFT JOIN temp.dialogue_order o USING(unit_id) "
        ordering = "o.position IS NULL,o.position,u.original_key,u.unit_id"
    rows = repo.db.execute(
        "SELECT u.*,s.source_text,s.source_hash,s.category,s.context,w.status,w.version,"
        "w.translation_revision,t.text AS translation,t.issues_json,"
        "t.origin AS translation_origin FROM text_units u "
        "JOIN source_revisions s ON s.id=u.source_revision JOIN work_items w USING(unit_id) "
        "LEFT JOIN translation_revisions t ON t.id=w.translation_revision "
        f"{order_join}WHERE {where} ORDER BY {ordering} LIMIT ? OFFSET ?",
        (*parameters, REVIEW_PAGE_SIZE, offset),
    )
    from unitytranslator.control_markers import mismatch

    result = [{**dict(row), "format_rules": repo.format_rules(row["unit_id"])} for row in rows]
    markers = repo.control_markers()
    for item in result:
        if markers and item["translation"] and mismatch(
            item["source_text"], item["translation"], item["format_rules"], markers,
        ):
            item["control_marker_mismatch"] = True
        if item["translation_origin"] == "import":
            metadata = json.loads(repo.db.execute(
                "SELECT metadata_json FROM translation_revisions WHERE id=?",
                (item["translation_revision"],),
            ).fetchone()[0])
            if is_memory_metadata(metadata):
                item["translation_origin"] = MEMORY_ORIGIN_DETAIL
                item["memory_donor_key"] = metadata.get("donor_key") or metadata.get(
                    "original_metadata", {}
                ).get("donor_key", "")
    return result


def old_command_page(repo: ProjectRepository, data: Mapping[str, Any]) -> dict[str, Any]:
    filters = review_filters({key: data[key] for key in REVIEW_FILTER_DEFAULTS if key in data})
    count = old_count(repo, filters)
    last_offset = ((max(1, count) - 1) // REVIEW_PAGE_SIZE) * REVIEW_PAGE_SIZE
    offset = min(max(0, int(data.get("offset", 0))), last_offset)
    rows = old_page(repo, offset, filters, data.get("dialogue_context") == STORY)
    if data.get("dialogue_context") == STORY:
        DialogueContextStore(repo).preview(rows)
    if any(row["format_rules"] in RENPY_FORMATS for row in rows):
        from unitytranslator.renpy_export import add_review_context

        add_review_context(repo, rows)
    drafts = EditorDraftStore(repo)
    for row in rows:
        row["editor_draft"] = drafts.get(row["unit_id"])
    attach_local_reviews(rows, repo, "translation_revision")
    return {
        "project_id": repo.project_id,
        "request_token": data.get("request_token"),
        "totals": dict(repo.db.execute(
            "SELECT count(*) AS total, "
            "coalesce(sum(w.translation_revision IS NOT NULL),0) AS translated, "
            "coalesce(sum(w.status='approved'),0) AS approved, "
            "coalesce(sum(w.status!='approved' AND "
            "w.translation_revision IS NULL),0) AS pilot_eligible "
            "FROM text_units u JOIN work_items w USING(unit_id) WHERE u.active=1"
        ).fetchone()),
        "shareable_available": supports_shareable_patch(repo),
        "source_adapters": [row[0] for row in repo.db.execute(
            "SELECT DISTINCT d.adapter_id FROM text_units u "
            "JOIN source_descriptors d ON d.id=u.logical_source_id "
            "WHERE u.active=1 AND d.active=1 ORDER BY d.adapter_id"
        )],
        "rows": rows,
        "count": count,
        "offset": offset,
        "categories": [r[0] for r in repo.db.execute(
            "SELECT DISTINCT category FROM source_revisions ORDER BY category"
        )],
    }


# ---------------------------------------------------------------- helpers


@pytest.fixture
def paths(tmp_path: Path) -> ProjectPaths:
    game = tmp_path / "game"
    game.mkdir()
    return ProjectPaths(game, tmp_path / "project")


class Trace:
    """Statements of one connection, to count list, count and sidebar queries."""

    def __init__(self, repo: ProjectRepository):
        self.repo = repo
        self.statements: list[str] = []

    def __enter__(self) -> "Trace":
        self.repo.db.set_trace_callback(self.statements.append)
        return self

    def __exit__(self, *args: object) -> None:
        self.repo.db.set_trace_callback(None)

    def lists(self) -> int:
        prefix = "SELECT u.unit_id FROM text_units u"
        return sum(item.startswith(prefix) for item in self.statements)

    def sidebar(self) -> int:
        return sum("AS pilot_eligible" in item for item in self.statements)


def ids(repo: ProjectRepository, **filters: Any) -> list[str]:
    return list(repo.review_cache.ids(filters))


def dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


# ---------------------------------------------------------------- generation rules


def test_warm_hits_run_no_list_or_sidebar_sql_and_writes_invalidate(paths):
    with ProjectRepository(paths) as repo:
        units = build(repo, 30)
        cache = repo.review_cache
        first = ids(repo, status="pending")
        cache.sidebar()
        with Trace(repo) as trace:
            assert ids(repo, status="pending") == first
            cache.sidebar()
        assert trace.lists() == 0 and trace.sidebar() == 0
        pending = first[0]
        row = state(repo, pending)
        assert repo.edit(pending, row["version"], "Yeni")  # edit
        with Trace(repo) as trace:
            assert pending not in ids(repo, status="pending")
            assert cache.sidebar()["totals"]["translated"] == old_command_page(repo, {})[
                "totals"]["translated"]
        assert trace.lists() == 1 and trace.sidebar() == 2  # cache miss and the oracle
        repo.approve(pending, state(repo, pending)["version"])  # approval
        assert pending in ids(repo, status="approved")
        # A job claim changes the record status.
        target = ids(repo, status="pending")[0]
        store = JobStore(repo)
        job = store.create([target], profile())
        store.start(job)
        assert ids(repo, status="pending")[0] == target  # job creation is not a claim
        assert store.claim(job) is not None
        assert target not in ids(repo, status="pending")
        assert target in ids(repo, status="processing")
        assert set(ids(repo)) == set(units) - {
            row[0] for row in repo.db.execute("SELECT unit_id FROM text_units WHERE active=0")
        }


def test_external_commit_invalidates_and_transactions_bypass(paths):
    with ProjectRepository(paths) as repo:
        build(repo, 20)
        cache = repo.review_cache
        before = ids(repo, status="approved")
        unit = ids(repo, status="pending")[0]
        with closing(sqlite3.connect(paths.project / "project.sqlite3")) as other:
            other.execute("UPDATE work_items SET status='approved' WHERE unit_id=?", (unit,))
            other.commit()
        assert ids(repo, status="approved") == sorted([*before, unit], key=lambda u: (
            repo.db.execute("SELECT original_key FROM text_units WHERE unit_id=?",
                            (u,)).fetchone()[0], u))
        stored = dict(cache.lists)
        assert stored
        with pytest.raises(RuntimeError), repo.transaction() as db:
            db.execute("UPDATE work_items SET status='pending' WHERE unit_id=?", (unit,))
            # Inside a transaction: the uncommitted state, nothing stored, entries dropped.
            assert unit not in ids(repo, status="approved")
            assert cache.generation is None and not cache.lists
            raise RuntimeError
        assert unit in ids(repo, status="approved")
        # A change first observed inside a transaction is seen again after it.
        with closing(sqlite3.connect(paths.project / "project.sqlite3")) as other:
            other.execute("UPDATE work_items SET status='pending' WHERE unit_id=?", (unit,))
            other.commit()
        with repo.transaction():
            assert unit not in ids(repo, status="approved")
        assert unit not in ids(repo, status="approved")
        # A read-only transaction neither stores nor drops the generation's entries.
        current = dict(cache.lists)
        with repo.transaction():
            ids(repo, status="needs_review")
        assert dict(cache.lists) == current


def test_draft_put_and_discard_keep_pages_warm_and_commit_invalidates(paths):
    async def run() -> None:
        session = ApplicationSession()
        try:
            await session.dispatch("open", {
                "game": str(paths.game), "project": str(paths.project),
            })
            repo = session.repo
            build(repo, 30)
            pid = repo.project_id
            first = await session.dispatch("page", {"project_id": pid})
            unit = first["rows"][3]["unit_id"]
            row = state(repo, unit)
            generation = repo.review_cache.generation
            with Trace(repo) as trace:
                put = await session.dispatch("editor_draft_put", {
                    "project_id": pid, "unit_id": unit, "source_revision": row["source_revision"],
                    "base_version": row["version"], "text": "Taslak bir",
                })
                again = await session.dispatch("page", {"project_id": pid})
            assert trace.lists() == 0 and trace.sidebar() == 0
            assert repo.review_cache.generation == generation
            expected = old_command_page(repo, {"project_id": pid})
            assert dump(again) == dump(expected)
            assert again["rows"][3]["editor_draft"]["text"] == "Taslak bir"
            revision = put["draft"]["revision"]
            with Trace(repo) as trace:
                await session.dispatch("editor_draft_discard", {
                    "project_id": pid, "unit_id": unit, "expected_revision": revision,
                })
                again = await session.dispatch("page", {"project_id": pid})
            assert trace.lists() == 0 and again["rows"][3]["editor_draft"] is None
            assert dump(again) == dump(old_command_page(repo, {"project_id": pid}))
            put = await session.dispatch("editor_draft_put", {
                "project_id": pid, "unit_id": unit, "source_revision": row["source_revision"],
                "base_version": row["version"], "text": "Kaydedilen",
            })
            await session.dispatch("editor_draft_commit", {
                "project_id": pid, "unit_id": unit,
                "expected_revision": put["draft"]["revision"],
            })
            with Trace(repo) as trace:
                again = await session.dispatch("page", {"project_id": pid})
            assert trace.lists() == 1 and again["rows"][3]["translation"] == "Kaydedilen"
            assert dump(again) == dump(old_command_page(repo, {"project_id": pid}))
            # Nested in another transaction a draft write credits nothing.
            credited = repo.neutral_changes
            other = again["rows"][4]
            with repo.transaction():
                EditorDraftStore(repo).put(
                    other["unit_id"], other["source_revision"], other["version"], "İç içe",
                )
            assert repo.neutral_changes == credited
            assert repo.review_cache.current() != repo.review_cache.generation
        finally:
            await session.close()

    asyncio.run(run())


def test_review_cache_sql_never_reads_editor_drafts(paths):
    with ProjectRepository(paths) as repo:
        build(repo, 20)
        with Trace(repo) as trace:
            for filters in ({}, {"search": "money"}, {"status": "pending", "speaker": "e"}):
                ids(repo, **filters)
            repo.review_cache.sidebar()
        assert trace.statements and not any("editor_drafts" in s for s in trace.statements)


# ---------------------------------------------------------------- command_page oracle

FILTERS: list[dict[str, Any]] = [
    {}, {"status": "pending"}, {"status": "translated"}, {"status": "approved"},
    {"status": "needs_review"}, {"category": "dialogue"}, {"category": "ui"},
    {"affected": True}, {"file_prefix": "game/"}, {"file_prefix": "Data/"},
    {"key_prefix": "UI/0"}, {"speaker": "e"}, {"speaker": "narrator"},
    *({"origin": origin} for origin in ("model", "manual", "import", MEMORY_ORIGIN_DETAIL)),
    *({"local_review": state} for state in ("clean", "flagged", "unreviewed")),
    *({"search": needle} for needle in (
        "money", "e", "ab", "İs", "ı", "ß", "%", "_", "\\", "\"", "a\x00b", "   ", "\U0001F600",
        "para", "STRASSE", "line 4", "ui/0", "NEAR(", "zqx",
    )),
    {"search": "money", "status": "pending", "speaker": "e"},
    {"search": "line", "origin": "model", "local_review": "unreviewed"},
]
OFFSETS = (0, 200, 400, 10**9, -5)


@pytest.mark.parametrize("languages", [("en", "tr"), ("tr", "en")])
def test_command_page_equals_the_pre_cache_command(paths, languages):
    with ProjectRepository(paths, *languages) as repo:
        build(repo)
        PolicyStore(repo).set_control_markers(list(MARKERS))

    async def run() -> None:
        session = ApplicationSession()
        try:
            await session.dispatch("open", {
                "game": str(paths.game), "project": str(paths.project),
            })
            repo = session.repo
            pid = repo.project_id
            used = 0
            for filters in FILTERS:
                for story in (False, True):
                    for offset in OFFSETS:
                        data = {
                            "project_id": pid, "offset": offset, "request_token": "t", **filters,
                            **({"dialogue_context": STORY} if story else {}),
                        }
                        new = await session.dispatch("page", data)
                        warm = await session.dispatch("page", data)
                        old = old_command_page(repo, data)
                        assert dump(new) == dump(old), (filters, story, offset)
                        assert dump(warm) == dump(old)
                used = repo.review_cache.prefilter_used
            assert used > 0  # The search prefilter was exercised against the oracle.
            # Story pages used the persisted story order and windows.
            assert repo.review_context.order is not None and not repo.review_context.disabled
            story = await session.dispatch("page", {"project_id": pid, "dialogue_context": STORY})
            assert story["rows"][0]["dialogue_context"]["reason"] == "verified_segment"
            flags = [row for row in story["rows"] if row.get("control_marker_mismatch")]
            memory = [row for row in story["rows"]
                      if row["translation_origin"] == MEMORY_ORIGIN_DETAIL]
            assert memory and all(row["memory_donor_key"] for row in memory)
            assert flags or not any("(disabled)" in row["source_text"] for row in story["rows"])
        finally:
            await session.close()

    asyncio.run(run())


def test_page_and_count_keep_their_public_results(paths):
    with ProjectRepository(paths) as repo:
        build(repo)
        for filters in FILTERS:
            complete = review_filters(filters)
            for offset in (0, 200, 400):
                for story in (False, True):
                    assert dump(repo.page(offset, **filters, source_order=story)) == dump(
                        old_page(repo, offset, complete, story)
                    )
            assert repo.count(**filters) == old_count(repo, complete)
            assert len(repo.review_cache.ids(complete)) == old_count(repo, complete)


# ---------------------------------------------------------------- search prefilter

NEEDLES = (
    "ab", "e", "İs", "ı", "ß", "%", "_", "\\", "\"", "a\x00b", "   ", "\U0001F600", "money",
    "Işık", "ISIK", "i̇s", "STRASSE", "ss", "line", "ui/", "UI/0", "ẞ", "ç", "", " ",
)


def prefiltered(repo: ProjectRepository, search: str, enabled: bool = True) -> list[str]:
    cache = repo.review_cache
    cache.prefilter_enabled = enabled
    try:
        cache.clear()
        cache.generation = None
        return list(cache.ids({"search": search}))
    finally:
        cache.prefilter_enabled = True


def assert_same(repo: ProjectRepository, needles: tuple[str, ...] = NEEDLES) -> int:
    used = 0
    for needle in needles:
        before = repo.review_cache.prefilter_used
        on = prefiltered(repo, needle)
        used += repo.review_cache.prefilter_used - before
        off = prefiltered(repo, needle, False)
        assert on == off, needle
        assert len(on) == repo.count(search=needle), needle
        preview = matching_review_preview(
            repo, "approve_filtered", {"search": needle},
            {"include_needs_review": True, "include_reviewer_flagged": True},
        )
        assert preview["total"] == len(on)
        assert local_review.selection(repo, REVIEWER, {"search": needle}, None)[
            "in_scope"] == len(on)
    return used


@pytest.mark.parametrize("languages", [("en", "tr"), ("tr", "en")])
def test_search_prefilter_on_off_and_stale_give_identical_sets(paths, languages):
    with ProjectRepository(paths, *languages) as repo:
        units = [unit for unit in build(repo, 60) if not unit.startswith("UI/")]
        assert assert_same(repo) > 0
        # Stale: a new translation revision (catch-up).
        candidate(repo, units[3], "Yepyeni ab İSTANBUL ß")
        assert assert_same(repo) > 0
        assert repo.review_cache.fold.catch_ups > 0
        # A key changed by re-ingest (keys are rebuilt on catch-up).
        repo.ingest([
            TextUnitDraft("UI/001", "KEY/ABß", "Data/ui.txt", 0, repo.source_language,
                          "Menu 1", sha256(b"Menu 1").hexdigest(), "ui", ""),
        ], {})
        assert prefiltered(repo, "key/abss") == prefiltered(repo, "key/abss", False) == [
            "UI/001"]
        # A rolled-back transaction.
        with pytest.raises(RuntimeError), repo.transaction():
            candidate(repo, units[4], "geri alınan qqq")
            raise RuntimeError
        assert prefiltered(repo, "qqq") == []
        assert assert_same(repo, ("qqq", "ab", "Yepyeni")) > 0
        # An external commit rebuilds the index.
        builds = repo.review_cache.fold.builds
        with closing(sqlite3.connect(paths.project / "project.sqlite3")) as other:
            other.execute(
                "UPDATE text_units SET original_key='EXTERNAL/zz' WHERE unit_id=?", (units[6],),
            )
            other.commit()
        assert prefiltered(repo, "external/") == [units[6]]
        assert repo.review_cache.fold.builds == builds + 1
        # A change first observed inside a rolled-back transaction, then a search outside.
        with closing(sqlite3.connect(paths.project / "project.sqlite3")) as other:
            other.execute(
                "UPDATE text_units SET original_key='OUTSIDE/yy' WHERE unit_id=?", (units[7],),
            )
            other.commit()
        with pytest.raises(RuntimeError), repo.transaction():
            assert repo.review_cache.ids({"search": "outside/"}) == [units[7]]
            raise RuntimeError
        assert repo.review_cache.ids({"search": "outside/"}) == [units[7]]
        assert assert_same(repo, ("outside", "external", "ab")) > 0
        # JSON1 reported missing: the plain scan.
        repo.review_cache._json1 = False
        before = repo.review_cache.prefilter_used
        assert assert_same(repo, ("ab", "money")) == 0
        assert repo.review_cache.prefilter_used == before


def test_long_needles_fail_exactly_as_before(paths):
    with ProjectRepository(paths) as repo:
        build(repo, 10)
        for needle in ("x" * 50_001, "ş" * 25_000):
            with pytest.raises(sqlite3.OperationalError) as plain:
                repo.count(search=needle)
            with pytest.raises(sqlite3.OperationalError) as cached:
                repo.review_cache.ids({"search": needle})
            assert str(cached.value) == str(plain.value)
        assert repo.review_cache.ids({"search": "x" * 49_990}) == []


def test_dense_search_falls_back_to_the_plain_scan(paths, monkeypatch):
    import unitytranslator.review_cache as module

    monkeypatch.setattr(module, "PREFILTER_CAP", 5)
    with ProjectRepository(paths) as repo:
        build(repo, 30)
        before = repo.review_cache.prefilter_used
        assert prefiltered(repo, "line") == prefiltered(repo, "line", False)
        assert repo.review_cache.prefilter_used == before
        assert prefiltered(repo, "talks") == prefiltered(repo, "talks", False)
        assert repo.review_cache.prefilter_used == before + 1
    assert PREFILTER_CAP == 20_000


def test_fold_index_budget_counts_reference_strings_and_stops_reading_early(
    paths, monkeypatch,
):
    import unitytranslator.review_cache as module

    with ProjectRepository(paths) as repo:
        build(repo, 230)
        cache = repo.review_cache
        cache.sync()
        assert cache.generation is not None
        assert cache.fold.refresh(repo.db, cache.generation, (str.casefold, str.casefold))
        for column in (cache.fold.source, cache.fold.target, cache.fold.key):
            references = [reference for chunk in column.chunks for reference in chunk[2]]
            assert column.rows == len(references) > 0
            assert column.size() == sum(
                sys.getsizeof(text) + sys.getsizeof(starts) + sys.getsizeof(refs)
                for text, starts, refs in column.chunks
            ) + sum(map(sys.getsizeof, references))
        total = repo.db.execute("SELECT count(*) FROM source_revisions").fetchone()[0]
        monkeypatch.setattr(module, "CHUNK_ROWS", 8)
        monkeypatch.setattr(module, "FOLD_BUDGET", 4096)
        folded: list[str] = []

        def counting(value: str) -> str:
            folded.append(value)
            return value.casefold()

        fold = module.FoldIndex()
        assert not fold.refresh(repo.db, cache.generation, (counting, counting))
        assert fold.over_budget and fold.size() == 0
        assert 0 < len(folded) < total  # Reading stopped once the budget was passed.
        # Over budget: the plain scan with identical results.
        cache.fold = fold
        before = cache.prefilter_used
        assert prefiltered(repo, "money") == prefiltered(repo, "money", False)
        assert cache.prefilter_used == before


def test_search_property_random_strings(paths):
    alphabet = "aAiIİıßẞsSeé\u0301\u0307%_\\ \"\x00ŞşçÇ"
    rng = random.Random(20261220)

    def text() -> str:
        return "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 12)))

    for languages in (("en", "tr"), ("tr", "en")):
        project = paths.project.parent / f"random-{languages[0]}"
        with ProjectRepository(ProjectPaths(paths.game, project), *languages) as repo:
            sources = [text() for _ in range(120)]
            repo.ingest([
                TextUnitDraft(f"K/{index}", f"K/{index}{text()}", "Data/r.txt", 0,
                              languages[0], source, sha256(source.encode()).hexdigest(),
                              "ui", "")
                for index, source in enumerate(sources)
            ], {})
            with repo.transaction() as db:
                for number, (unit, source_revision) in enumerate(db.execute(
                    "SELECT unit_id,source_revision FROM text_units"
                ).fetchall()[::2]):
                    # Direct synthetic revisions: arbitrary text, no candidate checks.
                    db.execute(
                        "INSERT INTO translation_revisions VALUES(?,?,?,?,?,?,?,?)",
                        (f"r{number}", source_revision, languages[1], text(), "model", "{}",
                         "[]", "2026-01-01T00:00:00+00:00"),
                    )
                    db.execute(
                        "UPDATE work_items SET translation_revision=?,status='translated' "
                        "WHERE unit_id=?", (f"r{number}", unit),
                    )
            needles = [text()[:rng.randint(1, 3)] for _ in range(60)]
            needles += [source[1:4] for source in sources[:30] if source[1:4]]
            for needle in needles:
                assert prefiltered(repo, needle) == prefiltered(repo, needle, False), needle


def test_folds_never_produce_ascii_uppercase_and_are_idempotent():
    upper = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    characters = [chr(code) for code in range(sys.maxunicode + 1)
                  if not 0xD800 <= code <= 0xDFFF]
    for start in range(0, len(characters), 4096):
        chunk = "".join(characters[start:start + 4096])
        for fold in (str.casefold, turkish_lower):
            folded = fold(chunk)
            assert not upper & set(folded)
            assert fold(folded) == folded
            for character in chunk:
                single = fold(character)
                assert not upper & set(single)
                assert fold(single) == single


# ---------------------------------------------------------------- performance guard

UNITS = 100_000


@pytest.mark.test_timeout(900)
def test_hundred_thousand_records_operation_counts(paths):
    async def run() -> dict[str, float]:
        with ProjectRepository(paths) as repo:
            repo.ingest([
                legacy(f"dialogue/b{index % 500:03}/{index:06}",
                       f"Synthetic line {index} money" if index % 997 == 0
                       else f"Synthetic line {index}", "en", f"Data/s{index % 20:02}.txt")
                for index in range(UNITS)
            ], {})
            with repo.transaction() as db:
                rows = db.execute(
                    "SELECT u.unit_id,u.source_revision,s.source_text FROM text_units u "
                    "JOIN source_revisions s ON s.id=u.source_revision"
                ).fetchall()
                for unit_id, source_revision, text in rows[::3]:
                    revision = sha256(unit_id.encode()).hexdigest()
                    db.execute(
                        "INSERT INTO translation_revisions VALUES(?,?,?,?,?,?,?,?)",
                        (revision, source_revision, "tr", text.replace("Synthetic", "Sentetik"),
                         "model", "{}", "[]", "2026-01-01T00:00:00+00:00"),
                    )
                    db.execute(
                        "UPDATE work_items SET translation_revision=?,status='translated',"
                        "version=version+1 WHERE unit_id=?", (revision, unit_id),
                    )
        session = ApplicationSession()
        timings: dict[str, float] = {}
        try:
            await session.dispatch("open", {
                "project": str(paths.project), "existing_only": True,
            })
            repo = session.repo
            pid = repo.project_id

            async def page(name: str, **data: Any) -> tuple[dict[str, Any], Trace]:
                with Trace(repo) as trace:
                    started = time.perf_counter()
                    result = await session.dispatch("page", {"project_id": pid, **data})
                    timings[name] = time.perf_counter() - started
                return result, trace

            first, trace = await page("first")
            assert first["count"] == UNITS and trace.lists() == 1 and trace.sidebar() == 1
            for name, data in (("warm", {}), ("deep", {"offset": 56_000}),
                               ("last", {"offset": 10**9})):
                result, trace = await page(name, **data)
                assert trace.lists() == 0 and trace.sidebar() == 0, name
                assert len(trace.statements) < 4 * REVIEW_PAGE_SIZE, name
            assert result["offset"] == 99_800 and len(result["rows"]) == 200
            pending, trace = await page("pending miss", status="pending")
            assert trace.lists() == 1 and pending["count"] == UNITS - (UNITS + 2) // 3
            _, trace = await page("pending warm", status="pending")
            assert trace.lists() == 0
            used = repo.review_cache.prefilter_used
            found, trace = await page("search miss", search="MONEY")
            assert found["count"] == len(range(0, UNITS, 997)) and trace.lists() == 1
            assert repo.review_cache.prefilter_used == used + 1
            _, trace = await page("search warm", search="MONEY")
            assert trace.lists() == 0
            row = first["rows"][0]
            await session.dispatch("editor_draft_put", {
                "project_id": pid, "unit_id": row["unit_id"],
                "source_revision": row["source_revision"], "base_version": row["version"],
                "text": "Taslak",
            })
            after, trace = await page("after draft")
            assert trace.lists() == 0 and after["rows"][0]["editor_draft"]["text"] == "Taslak"
            assert repo.edit(row["unit_id"], row["version"], "Yeni")
            edited, trace = await page("after edit")
            assert trace.lists() == 1 and edited["rows"][0]["translation"] == "Yeni"
            _, trace = await page("search after edit", search="money")
            assert trace.lists() == 1 and repo.review_cache.fold.builds == 1
        finally:
            await session.close()
        return timings

    timings = asyncio.run(run())
    if os.environ.get("UNITYTRANSLATOR_PERF") == "1":
        print("\nreview cache 100k timings:", {k: round(v, 3) for k, v in timings.items()})
        for name in ("warm", "deep", "last", "pending warm", "search warm", "after draft"):
            assert timings[name] < 0.3, name
        assert timings["after edit"] < 1.0
