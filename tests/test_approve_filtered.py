"""Approve by filter: shared review filters, frozen preview, typed confirmation, audit."""

import asyncio
import json
import time
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest
from test_jobs import profile
from test_repository import draft

from unitytranslator import local_review, review_selection
from unitytranslator.application import ApplicationSession
from unitytranslator.domain import TextUnitDraft
from unitytranslator.editor_drafts import EditorDraftStore
from unitytranslator.filesystem import ProjectPaths
from unitytranslator.jobs import JobStore
from unitytranslator.policy import PolicyStore
from unitytranslator.portable import PortableService
from unitytranslator.repository import (
    MAX_FILTER_TEXT,
    MEMORY_ORIGIN_DETAIL,
    ProjectRepository,
    canonical,
    review_filters,
)
from unitytranslator.review_selection import (
    apply_matching_review,
    canonical_all_confirmation,
    matching_review_preview,
)

STRUCTURE = "0" * 64
REVIEWER = {
    "prompt_version": "review-v1", "provider": "llama-cpp", "model": "synthetic",
    "reasoning_effort": "default", "temperature": 0.2, "structured_output": True,
}


def line(key: str, file: str, speaker: str, text: str) -> TextUnitDraft:
    context = f"Ren'Py dialogue; block=b; slot=0; speaker={speaker}; structure={STRUCTURE}"
    return TextUnitDraft(
        key, key, file, -1, "en", text, sha256(text.encode()).hexdigest(), "dialogue", context,
    )


def current(repo: ProjectRepository, unit_id: str) -> dict[str, Any]:
    return dict(repo.db.execute(
        "SELECT u.source_revision,w.version,w.status,w.translation_revision FROM text_units u "
        "JOIN work_items w USING(unit_id) WHERE unit_id=?", (unit_id,),
    ).fetchone())


def translate(
    repo: ProjectRepository, unit_id: str, text: str, origin: str = "model",
    metadata: dict[str, Any] | None = None,
) -> str:
    row = current(repo, unit_id)
    if origin == "manual":
        assert repo.edit(unit_id, row["version"], text)
    else:
        assert repo.candidate(
            unit_id, row["source_revision"], row["version"], text, origin, metadata or {}, [],
        )
    return str(current(repo, unit_id)["translation_revision"])


def code(repo: ProjectRepository, unit_id: str, issues: list[str], reviewer: str = "a") -> None:
    local_review.store(
        repo, {"unit_id": unit_id, "translation_revision": current(repo, unit_id)[
            "translation_revision"
        ]}, REVIEWER, reviewer, {"issues": issues, "note": "", "metadata": {}},
    )


# Keys: file, speaker and origin of each synthetic record.
RECORDS = {
    "dialogue/start/1": ("game/script.rpy", "e", "model"),
    "dialogue/start/2": ("game/script.rpy", "eileen", "model"),
    "dialogue/start/3": ("game/script.rpy", "narrator", "manual"),
    "dialogue/startle/1": ("game/a_b.rpy", "e", MEMORY_ORIGIN_DETAIL),
    "dialogue/end/1": ("game/axb.rpy", "Eileen", "import"),
    "dialogue/end/2": ("game/End.rpy", "narrator", "model"),
    "string/menu%1": ("game/sub/screens.rpy", "narrator", "model"),
}


@pytest.fixture
def repo(tmp_path: Path):
    game = tmp_path / "game"
    game.mkdir()
    with ProjectRepository(ProjectPaths(game, tmp_path / "project")) as repository:
        repository.ingest(
            [line(key, file, speaker, f"Line {key}") for key, (file, speaker, _) in
             RECORDS.items()],
            {},
        )
        for key, (_, _, origin) in RECORDS.items():
            if origin == MEMORY_ORIGIN_DETAIL:
                translate(repository, key, f"Satır {key}", "import", {
                    "origin_detail": MEMORY_ORIGIN_DETAIL, "donor_key": "dialogue/start/1",
                })
            else:
                translate(repository, key, f"Satır {key}", origin)
        yield repository


def keys(rows: list[dict[str, Any]]) -> set[str]:
    return {row["unit_id"] for row in rows}


def preview_keys(preview: dict[str, Any]) -> set[str]:
    return {record["unit_id"] for record in preview["records"]}


ALL_OPTIONS = {"include_needs_review": True, "include_reviewer_flagged": True}


@pytest.mark.parametrize(("filters", "expected"), [
    ({"file_prefix": "game/script"}, {"dialogue/start/1", "dialogue/start/2", "dialogue/start/3"}),
    # Exact characters: '_' and '%' are no wildcards and the case must match.
    ({"file_prefix": "game/a_"}, {"dialogue/startle/1"}),
    ({"file_prefix": "game/end"}, set()),
    ({"file_prefix": "game/End"}, {"dialogue/end/2"}),
    ({"file_prefix": "game/sub/"}, {"string/menu%1"}),
    ({"key_prefix": "dialogue/start/"},
     {"dialogue/start/1", "dialogue/start/2", "dialogue/start/3"}),
    ({"key_prefix": "dialogue/start"},
     {"dialogue/start/1", "dialogue/start/2", "dialogue/start/3", "dialogue/startle/1"}),
    ({"key_prefix": "string/menu%"}, {"string/menu%1"}),
    ({"key_prefix": "string/menu_"}, set()),
    ({"key_prefix": "Dialogue/"}, set()),
    # A speaker that is a prefix of another matches only itself; the case must match.
    ({"speaker": "e"}, {"dialogue/start/1", "dialogue/startle/1"}),
    ({"speaker": "eileen"}, {"dialogue/start/2"}),
    ({"speaker": "Eileen"}, {"dialogue/end/1"}),
    ({"speaker": "narrator"}, {"dialogue/start/3", "dialogue/end/2", "string/menu%1"}),
    ({"speaker": "eil"}, set()),
    ({"origin": "model"},
     {"dialogue/start/1", "dialogue/start/2", "dialogue/end/2", "string/menu%1"}),
    ({"origin": "manual"}, {"dialogue/start/3"}),
    ({"origin": "import"}, {"dialogue/end/1"}),
    ({"origin": MEMORY_ORIGIN_DETAIL}, {"dialogue/startle/1"}),
    ({"file_prefix": "game/script", "speaker": "e", "origin": "model"}, {"dialogue/start/1"}),
])
def test_each_filter_selects_the_same_exact_set_everywhere(repo, filters, expected):
    assert keys(repo.page(**filters)) == expected
    assert repo.count(**filters) == len(expected)
    preview = matching_review_preview(repo, "approve_filtered", filters, ALL_OPTIONS)
    assert preview_keys(preview) == expected and preview["total"] == len(expected)
    plan = local_review.selection(repo, REVIEWER, filters, None)
    assert plan["in_scope"] == len(expected)


def test_local_reviewer_filter_uses_the_current_revision(repo):
    code(repo, "dialogue/start/1", ["meaning_review"])
    code(repo, "dialogue/start/2", [])
    # Codes of an older revision no longer apply after the text changes.
    code(repo, "dialogue/start/3", ["tone_review"])
    translate(repo, "dialogue/start/3", "Yeni satır dialogue/start/3", "manual")
    # A clean review by one reviewer and codes by another: flagged.
    code(repo, "dialogue/end/2", [], reviewer="a")
    code(repo, "dialogue/end/2", ["grammar_review"], reviewer="b")
    flagged = {"dialogue/start/1", "dialogue/end/2"}
    clean = {"dialogue/start/2"}
    for state, expected in (
        ("flagged", flagged), ("clean", clean),
        ("unreviewed", set(RECORDS) - flagged - clean),
    ):
        assert keys(repo.page(local_review=state)) == expected
        preview = matching_review_preview(
            repo, "approve_filtered", {"local_review": state}, ALL_OPTIONS,
        )
        assert preview_keys(preview) == expected
    default = matching_review_preview(repo, "approve_filtered", {}, None)
    assert preview_keys(default) == set(RECORDS) - flagged
    assert default["exclusions"]["reviewer_flagged"] == 2
    assert default["options"] == {
        "include_needs_review": False, "include_reviewer_flagged": False,
    }
    included = matching_review_preview(
        repo, "approve_filtered", {}, {"include_reviewer_flagged": True},
    )
    assert preview_keys(included) == set(RECORDS)


def test_needs_review_is_excluded_by_default_and_included_on_request(repo):
    repo.db.execute(
        "UPDATE work_items SET status='needs_review' WHERE unit_id='dialogue/start/2'"
    )
    preview = matching_review_preview(repo, "approve_filtered", {}, {})
    assert "dialogue/start/2" not in preview_keys(preview)
    assert preview["exclusions"]["needs_review"] == 1
    assert preview["count"] == len(RECORDS) - 1 and preview["excluded"] == 1
    included = matching_review_preview(
        repo, "approve_filtered", {}, {"include_needs_review": True},
    )
    assert preview_keys(included) == set(RECORDS)
    assert apply_matching_review(
        repo, included, user_action=True,
        confirmation=canonical_all_confirmation(included["count"]),
    ) == len(RECORDS)
    assert repo.count(status="approved") == len(RECORDS)


def test_ineligible_records_are_counted_by_reason(repo):
    repo.ingest([line("dialogue/new/1", "game/new.rpy", "e", "Untranslated")], {})
    row = current(repo, "dialogue/start/1")
    repo.approve("dialogue/start/1", row["version"])
    row = current(repo, "dialogue/start/2")
    EditorDraftStore(repo).put("dialogue/start/2", row["source_revision"], row["version"], "T", 0)
    JobStore(repo).create(["dialogue/start/3"], profile(), retranslate=True)
    repo.ingest([line("dialogue/end/2", "game/End.rpy", "narrator", "Changed {0}")], {})
    # A protected placeholder missing from a stored translation (as after a rule change)
    # is a hard format issue; synthetic direct write.
    repo.ingest([line("dialogue/end/1", "game/axb.rpy", "Eileen", "Hello {0}")], {})
    revision = translate(repo, "dialogue/end/1", "Merhaba {0}", "manual")
    repo.db.execute("UPDATE translation_revisions SET text='Merhaba' WHERE id=?", (revision,))
    preview = matching_review_preview(repo, "approve_filtered", {}, {})
    assert preview["total"] == len(RECORDS) + 1
    exclusions = preview["exclusions"]
    assert exclusions["already_approved"] == 1 and exclusions["draft"] == 1
    assert exclusions["queued"] == 1 and exclusions["format"] == 1
    # The new record and the record whose source changed after translation.
    assert exclusions["untranslated"] + exclusions["other"] == 2
    assert preview_keys(preview) == {"dialogue/startle/1", "string/menu%1"}
    assert sum(exclusions.values()) == preview["excluded"]
    assert len(preview["samples"]) == 2 and preview["samples"][0]["translation"]


def test_exclusion_reasons_follow_the_documented_evaluation_order(repo):
    # The breakdown is shown in FILTERED_EXCLUSIONS order, which is the order in which
    # the first applying reason is chosen: "other" precedes the optional exclusions.
    assert list(review_selection.FILTERED_EXCLUSIONS) == [
        "already_approved", "untranslated", "queued", "draft", "other", "needs_review",
        "reviewer_flagged", "format",
    ]
    # Synthetic direct writes: a flagged translation whose record is no longer
    # translated, and a needs_review record pointing at a translation of an older source.
    code(repo, "dialogue/start/1", ["meaning_review"])
    repo.db.execute("UPDATE work_items SET status='pending' WHERE unit_id='dialogue/start/1'")
    outdated = current(repo, "dialogue/start/2")["translation_revision"]
    # Ingest replaces a whole file, so the unchanged records of the file come along.
    repo.ingest([
        line(key, file, speaker, "Changed" if key == "dialogue/start/2" else f"Line {key}")
        for key, (file, speaker, _) in RECORDS.items() if file == "game/script.rpy"
    ], {})
    repo.db.execute(
        "UPDATE work_items SET status='needs_review',translation_revision=? "
        "WHERE unit_id='dialogue/start/2'", (outdated,),
    )
    for options in ({}, ALL_OPTIONS):
        preview = matching_review_preview(repo, "approve_filtered", {}, options)
        assert list(preview["exclusions"]) == list(review_selection.FILTERED_EXCLUSIONS)
        assert preview["exclusions"]["other"] == 2
        assert preview["exclusions"]["needs_review"] == 0
        assert preview["exclusions"]["reviewer_flagged"] == 0
        assert not preview_keys(preview) & {"dialogue/start/1", "dialogue/start/2"}


def test_long_search_keeps_working_while_new_text_filters_are_bounded(tmp_path):
    # The free-text search had no length limit before the new filters; it keeps none.
    game = tmp_path / "game"
    game.mkdir()
    text = "Long narration " + "x" * 2500
    assert len(text) > MAX_FILTER_TEXT

    async def run() -> None:
        session = ApplicationSession()
        try:
            await session.dispatch(
                "open", {"game": str(game), "project": str(tmp_path / "project")},
            )
            repo = session.repo
            repo.ingest([
                line("dialogue/long/1", "game/script.rpy", "narrator", text),
                line("dialogue/long/2", "game/script.rpy", "narrator", "Short"),
            ], {})
            translate(repo, "dialogue/long/1", text, "manual")
            translate(repo, "dialogue/long/2", "Kısa")
            page = await session.dispatch("page", {"request_token": "p", "search": text})
            assert [row["unit_id"] for row in page["rows"]] == ["dialogue/long/1"]
            assert review_filters({"search": text})["search"] == text
            identical = matching_review_preview(repo, "approve_identical", {"search": text})
            assert identical["count"] == 1
            assert matching_review_preview(repo, "reset_empty", {"search": text})["count"] == 0
            # A translation identical to its source is left as needs_review.
            filtered = matching_review_preview(
                repo, "approve_filtered", {"search": text}, {"include_needs_review": True},
            )
            assert preview_keys(filtered) == {"dialogue/long/1"}
            assert local_review.selection(repo, REVIEWER, {"search": text}, None)[
                "in_scope"
            ] == 1
            for key in ("file_prefix", "key_prefix", "speaker"):
                assert review_filters({key: "x" * MAX_FILTER_TEXT})[key]
                with pytest.raises(ValueError, match="filter text"):
                    review_filters({key: "x" * (MAX_FILTER_TEXT + 1)})
                with pytest.raises(ValueError, match="filter text"):
                    await session.dispatch("page", {
                        "request_token": "p", key: "x" * (MAX_FILTER_TEXT + 1),
                    })
        finally:
            await session.close()

    asyncio.run(run())


def test_samples_are_bounded_and_carry_the_translation(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    with ProjectRepository(ProjectPaths(game, tmp_path / "project")) as repo:
        repo.ingest([draft(f"UI/{index:03}", f"Text {index}") for index in range(30)], {})
        for index in range(30):
            translate(repo, f"UI/{index:03}", f"Metin {index}")
        preview = matching_review_preview(repo, "approve_filtered", {"key_prefix": "UI/"}, {})
        assert preview["count"] == 30 and len(preview["samples"]) == 20
        assert preview["samples"][0] == {
            "key": "UI/000", "source": "Text 0", "translation": "Metin 0",
        }


@pytest.mark.parametrize("change", ["edit", "draft", "policy", "queue", "review", "new"])
def test_stale_preview_is_refused_without_writes(repo, change):
    preview = matching_review_preview(repo, "approve_filtered", {"speaker": "narrator"}, {})
    assert preview["count"] == 3
    row = current(repo, "dialogue/start/3")
    if change == "edit":
        repo.edit("dialogue/start/3", row["version"], "Changed")
    elif change == "draft":
        EditorDraftStore(repo).put(
            "dialogue/start/3", row["source_revision"], row["version"], "Draft", 0,
        )
    elif change == "policy":
        PolicyStore(repo).set_styles({"default": "Formal"})
    elif change == "queue":
        JobStore(repo).create(["dialogue/start/3"], profile(), retranslate=True)
    elif change == "review":
        code(repo, "dialogue/start/3", ["meaning_review"])
    else:
        repo.ingest([line("dialogue/x/1", "game/x.rpy", "narrator", "New")], {})
        translate(repo, "dialogue/x/1", "Yeni")
    before = list(repo.db.iterdump())
    with pytest.raises(ValueError, match="selection changed"):
        apply_matching_review(
            repo, preview, user_action=True,
            confirmation=canonical_all_confirmation(preview["count"]),
        )
    assert list(repo.db.iterdump()) == before


@pytest.mark.parametrize("confirmation", [None, "", "3 çeviriyi onayla ", "4 çeviriyi onayla",
                                          "approve 3 translations"])
def test_typed_count_confirmation_is_required(repo, confirmation):
    preview = matching_review_preview(repo, "approve_filtered", {"speaker": "narrator"}, {})
    before = list(repo.db.iterdump())
    with pytest.raises(ValueError, match="typed count confirmation"):
        apply_matching_review(repo, preview, user_action=True, confirmation=confirmation)
    with pytest.raises(ValueError, match="Explicit confirmation"):
        apply_matching_review(
            repo, preview, user_action=False, confirmation=canonical_all_confirmation(3),
        )
    assert list(repo.db.iterdump()) == before


def batch_entries(repo: ProjectRepository) -> list[dict[str, Any]]:
    return [
        json.loads(row[0]) for row in repo.db.execute(
            "SELECT metadata_json FROM source_snapshots ORDER BY id"
        ) if json.loads(row[0]).get("kind") == "human_batch_review"
    ]


def test_batch_entries_record_exactly_the_approved_triples(repo, monkeypatch):
    monkeypatch.setattr(review_selection, "BATCH_PART_SIZE", 2)
    PolicyStore(repo).set_styles({"default": "Formal"})
    filters = {"key_prefix": "dialogue/"}
    preview = matching_review_preview(repo, "approve_filtered", filters, {})
    assert preview["count"] == 6
    approved = apply_matching_review(
        repo, preview, user_action=True, confirmation=canonical_all_confirmation(6),
    )
    assert approved == 6
    entries = batch_entries(repo)
    assert [entry["part"] for entry in sorted(entries, key=lambda e: e["part"])] == [1, 2, 3]
    assert {entry["parts"] for entry in entries} == {3}
    assert len({entry["batch_id"] for entry in entries}) == 1
    triples = sorted(
        [row[0], row[1], row[2]] for row in repo.db.execute(
            "SELECT unit_id,approved_source,approved_translation FROM work_items "
            "WHERE status='approved'"
        )
    )
    recorded = [t for e in sorted(entries, key=lambda e: e["part"]) for t in e["records"]]
    assert recorded == triples and len(triples) == 6
    digest = sha256(canonical(triples).encode("utf-8")).hexdigest()
    policies = dict(repo.db.execute("SELECT key,value FROM project_settings"))
    for entry in entries:
        assert entry["records_sha256"] == digest
        assert entry["action"] == "approve_filtered" and entry["count"] == 6
        assert entry["filters"] == review_filters(filters)
        assert entry["options"] == {
            "include_needs_review": False, "include_reviewer_flagged": False,
        }
        assert entry["style_version"] == policies["style"]
        assert entry["glossary_version"] == policies.get("glossary")
    # Audit entries are no source snapshots: no unit or source evidence rows refer to them.
    for table in ("snapshot_units", "snapshot_sources"):
        assert repo.db.execute(
            f"SELECT count(*) FROM {table} WHERE snapshot_id LIKE 'batch-%'"
        ).fetchone()[0] == 0
    # Policy-affected records still get their per-unit human policy review entry.
    assert repo.db.execute(
        "SELECT count(*) FROM source_snapshots WHERE metadata_json LIKE "
        "'%\"kind\":\"human_policy_review\"%'"
    ).fetchone()[0] == 6


def test_portable_round_trip_keeps_working_with_batch_entries(repo, tmp_path):
    preview = matching_review_preview(repo, "approve_filtered", {}, {})
    apply_matching_review(
        repo, preview, user_action=True,
        confirmation=canonical_all_confirmation(preview["count"]),
    )
    assert batch_entries(repo)
    service = PortableService(repo)
    value = service.read(service.export())
    assert sum(item.approved_translation is not None for item in value.history) == len(RECORDS)
    with ProjectRepository(ProjectPaths(repo.paths.game, tmp_path / "restored")) as restored:
        target = PortableService(restored)
        assert target.restore(value)["restored_units"] == len(RECORDS)
        assert batch_entries(restored) == []
        exported = target.read(target.export())
        assert sum(bool(item.imported_reviews) for item in exported.history) == len(RECORDS)


def test_old_payloads_and_strict_validation(repo):
    for unit in ("dialogue/start/1", "dialogue/start/2"):
        row = current(repo, unit)
        repo.edit(unit, row["version"], f"Line {unit}")
    legacy = {"search": "", "status": None, "category": None, "affected": False}
    for filters in (legacy, {}):
        preview = matching_review_preview(repo, "approve_identical", filters)
        assert preview["count"] == 2 and preview["options"] == {}
        assert preview["filters"] == review_filters({})
    assert apply_matching_review(repo, preview, user_action=True) == 2
    empty = matching_review_preview(repo, "reset_empty", legacy)
    assert empty["count"] == 0
    assert local_review.selection(repo, REVIEWER, legacy, None)["in_scope"] == len(RECORDS)
    for bad in (
        {"unknown": 1}, {"origin": "robot"}, {"local_review": "maybe"}, {"speaker": 1},
        {"file_prefix": None}, {"affected": 1}, {"key_prefix": "x" * 1001},
    ):
        with pytest.raises(ValueError):
            matching_review_preview(repo, "approve_filtered", bad, {})
        with pytest.raises(ValueError, match="selection is invalid"):
            local_review.selection(repo, REVIEWER, bad, None)
    for options in ({"other": True}, {"include_needs_review": 1}, []):
        with pytest.raises(ValueError, match="options"):
            matching_review_preview(repo, "approve_filtered", {}, options)
    with pytest.raises(ValueError, match="options"):
        matching_review_preview(repo, "approve_identical", {}, {"include_needs_review": True})


def test_session_returns_breakdown_without_records_and_needs_confirmation(tmp_path):
    game = tmp_path / "game"
    game.mkdir()

    async def run() -> None:
        session = ApplicationSession()
        try:
            await session.dispatch(
                "open", {"game": str(game), "project": str(tmp_path / "project")},
            )
            repo = session.repo
            repo.ingest([line(key, f, s, f"Line {key}") for key, (f, s, _) in
                         RECORDS.items()], {})
            for key in RECORDS:
                translate(repo, key, f"Satır {key}")
            identity = {"project_id": repo.project_id, "request_token": "ui"}
            page = await session.dispatch("page", {
                "request_token": "p", "speaker": "narrator", "origin": "model",
            })
            assert {row["unit_id"] for row in page["rows"]} == {
                "dialogue/start/3", "dialogue/end/2", "string/menu%1",
            }
            request = {
                **identity, "action": "approve_filtered",
                "filters": {"speaker": "narrator"}, "options": {"include_needs_review": True},
            }
            preview = await session.dispatch("matching_review_preview", request)
            assert "records" not in preview and "policies" not in preview
            assert preview["count"] == 3 and preview["total"] == 3
            assert set(preview["exclusions"]) == set(review_selection.FILTERED_EXCLUSIONS)
            assert preview["options"]["include_needs_review"] is True
            with pytest.raises(ValueError, match="typed count confirmation"):
                await session.dispatch("matching_review_apply", {
                    **identity, "token": preview["token"], "user_action": True,
                    "confirmation": "approve 3 translations",
                })
            assert repo.count(status="approved") == 0
            preview = await session.dispatch("matching_review_preview", request)
            result = await session.dispatch("matching_review_apply", {
                **identity, "token": preview["token"], "user_action": True,
                "confirmation": canonical_all_confirmation(3),
            })
            assert result["changed"] == 3 and result["action"] == "approve_filtered"
            assert repo.count(status="approved", speaker="narrator") == 3
        finally:
            await session.close()

    asyncio.run(run())


UNITS = 100_000


@pytest.mark.test_timeout(900)
def test_hundred_thousand_records_preview_and_apply(tmp_path, capsys):
    """Synthetic 100k Ren'Py-like project; budgets catch quadratic regressions."""
    game = tmp_path / "game"
    game.mkdir()
    with ProjectRepository(ProjectPaths(game, tmp_path / "project")) as repo:
        repo.ingest([
            line(
                f"dialogue/b{index % 500:03}/{index:06}", f"game/s{index % 20:02}.rpy",
                ("e", "eileen", "narrator")[index % 3], f"Synthetic line {index} [name]",
            ) for index in range(UNITS)
        ], {})
        # Direct synthetic candidates keep the fixture fast; each is a valid revision.
        with repo.transaction() as db:
            rows = db.execute(
                "SELECT u.unit_id,u.source_revision,s.source_text FROM text_units u "
                "JOIN source_revisions s ON s.id=u.source_revision"
            ).fetchall()
            for unit_id, source_revision, text in rows:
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
        timings = {}
        started = time.perf_counter()
        page = repo.page(0, speaker="narrator", origin="model", local_review="unreviewed")
        timings["page_filtered"] = time.perf_counter() - started
        assert len(page) == 200
        started = time.perf_counter()
        preview = matching_review_preview(repo, "approve_filtered", {}, {})
        timings["preview"] = time.perf_counter() - started
        assert preview["count"] == UNITS
        started = time.perf_counter()
        approved = apply_matching_review(
            repo, preview, user_action=True, confirmation=canonical_all_confirmation(UNITS),
        )
        timings["apply"] = time.perf_counter() - started
        assert approved == UNITS and repo.count(status="approved") == UNITS
        entries = batch_entries(repo)
        assert len(entries) == UNITS // review_selection.BATCH_PART_SIZE
        assert sum(len(entry["records"]) for entry in entries) == UNITS
        with capsys.disabled():
            print("\napprove_filtered 100k timings:", {
                key: round(value, 2) for key, value in timings.items()
            })
        assert timings["page_filtered"] < 20
        assert timings["preview"] < 120
        assert timings["apply"] < 600
