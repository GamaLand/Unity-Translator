"""Presentation-only custom tags: a confirmed, versioned policy; synthetic sources only."""

import asyncio
import json

import pytest
from test_renpy_scripts import approve, fixture

from unitytranslator.application import ApplicationSession
from unitytranslator.discovery import extract_to_project
from unitytranslator.policy import PolicyStore
from unitytranslator.presentation_tags import (
    MAX_TAGS,
    PRESENTATION_TAGS_VERSION,
    detect,
    parse_policy,
    validated,
)
from unitytranslator.reports import save_current_quality_audit
from unitytranslator.repository import ProjectRepository
from unitytranslator.review_selection import (
    apply_matching_review,
    canonical_all_confirmation,
    matching_review_preview,
)
from unitytranslator.validation import format_issues, review_issues

RED = "Pay her\n{menu_red}Requires money{/menu_red}"
SHAKE = "{shake}Run!{/shake}"
# Synthetic fixture, not game data: two custom tags, one of them used twice.
SOURCE = '''# Synthetic fixture, not game data.
label start:
    menu:
        "Pay her\\n{menu_red}Requires money{/menu_red}":
            pass
        "Hire her\\n{menu_red}Requires {menu_red}rank{/menu_red} 2{/menu_red}":
            pass
        "Leave":
            pass
    e "{shake}Run!{/shake}"
    e "Plain line."
    return
'''


def tag_project(tmp_path):
    paths, _ = fixture(tmp_path, SOURCE)
    extract_to_project(paths, "game/script.rpy")
    return paths


def stored(repo: ProjectRepository, source: str) -> tuple[list[str], dict]:
    row = next(r for r in repo.page() if r["source_text"] == source)
    found = repo.db.execute(
        "SELECT issues_json,metadata_json FROM translation_revisions WHERE id=?",
        (row["translation_revision"],),
    ).fetchone()
    return json.loads(found[0]), json.loads(found[1])


def test_names_are_validated_canonical_and_never_engine_tags() -> None:
    assert validated(["menu_red", "Menu_Green2"]) == ("Menu_Green2", "menu_red")
    assert validated([]) == ()
    for bad in (["b"], ["color"], ["w"], ["plain"], ["2red"], ["red tag"], ["a" * 33], [3]):
        with pytest.raises(ValueError, match="custom Ren'Py tag name"):
            validated(bad)
    with pytest.raises(ValueError, match="distinct"):
        validated(["red", "red"])
    with pytest.raises(ValueError, match="limit"):
        validated([f"t{index}" for index in range(MAX_TAGS + 1)])
    assert parse_policy({"version": PRESENTATION_TAGS_VERSION, "tags": ["red"]}) == ("red",)
    for document in ({"version": "presentation-tags-v9", "tags": []}, {"tags": []}, []):
        with pytest.raises(ValueError, match="Unknown presentation tag policy"):
            parse_policy(document)


def test_listed_tags_only_remove_their_own_review_hint() -> None:
    source = "{b}{wave}a{/wave}{/b} {glitch=2}c{/glitch}"
    target = "{b}{wave}x{/wave}{/b} {glitch=2}z{/glitch}"
    assert review_issues(source, target, rules="renpy-text-v3") == [
        "custom_tag_review:glitch", "custom_tag_review:wave",
    ]
    assert review_issues(
        source, target, rules="renpy-text-v3", presentation_tags=("wave",),
    ) == ["custom_tag_review:glitch"]
    # Format checks are unchanged: a listed tag stays protected and balanced.
    assert format_issues(source, "{b}x{/b} {glitch=2}z{/glitch}", rules="renpy-text-v3") == [
        "protected_content_mismatch"
    ]


def test_policy_versions_candidates_audit_and_batch_review(tmp_path) -> None:
    paths = tag_project(tmp_path)
    with ProjectRepository(paths) as repo:
        approve(repo, RED, "Öde\n{menu_red}Para gerekir{/menu_red}")
        issues, metadata = stored(repo, RED)
        assert issues == ["custom_tag_review:menu_red"]
        assert "presentation_tags_version" not in metadata
        assert repo.presentation_tag_version() is None and repo.presentation_tags() == ()
        store = PolicyStore(repo)
        version = store.set_presentation_tags(["shake", "menu_red"])
        assert version is not None and repo.presentation_tags() == ("menu_red", "shake")
        assert store.set_presentation_tags(["menu_red", "shake"]) == version
        assert store.impacted() == []  # Nothing is marked for regeneration.
        # The earlier approval and its stored issues are kept unchanged.
        row = next(r for r in repo.page() if r["source_text"] == RED)
        assert row["status"] == "approved"
        assert stored(repo, RED)[0] == ["custom_tag_review:menu_red"]
        # New candidates record the version and no longer carry the hint.
        approve(repo, SHAKE, "{shake}Koş!{/shake}")
        issues, metadata = stored(repo, SHAKE)
        assert issues == [] and metadata["presentation_tags_version"] == version
        plain = approve(repo, "Plain line.", "Düz satır.")
        assert plain["status"] == "approved"
        # The audit rechecks with the active policy and names its version.
        report = save_current_quality_audit(repo)
        assert report["presentation_tags_version"] == version
        assert "custom_tag_review:menu_red" not in report["issue_counts"]
        # Batch review entries record the active version.
        repo.edit(row["unit_id"], row["version"], "Öde\n{menu_red}Para lazım{/menu_red}")
        preview = matching_review_preview(repo, "approve_filtered", {}, {})
        assert preview["count"] == 1
        apply_matching_review(
            repo, preview, user_action=True, confirmation=canonical_all_confirmation(1),
        )
        [entry] = [
            json.loads(r[0]) for r in repo.db.execute("SELECT metadata_json FROM source_snapshots")
            if json.loads(r[0]).get("kind") == "human_batch_review"
        ]
        assert entry["presentation_tags_version"] == version
        # Switching the policy off restores the hint for new checks; versions stay pinned.
        assert store.set_presentation_tags([]) is None
        assert repo.presentation_tag_version() is None
        assert repo.presentation_tags(version) == ("menu_red", "shake")
        with pytest.raises(ValueError, match="pinned presentation tag version"):
            repo.presentation_tags("0" * 64)
        assert "custom_tag_review:shake" in save_current_quality_audit(repo)["issue_counts"]


def test_detector_counts_records_and_saves_nothing(tmp_path) -> None:
    paths = tag_project(tmp_path)
    with ProjectRepository(paths) as repo:
        before = list(repo.db.iterdump())
        found = detect(repo)
        assert found["records"] == 3
        assert found["candidates"] == [
            {"name": "menu_red", "records": 2, "occurrences": 3, "configured": False},
            {"name": "shake", "records": 1, "occurrences": 1, "configured": False},
        ]
        assert list(repo.db.iterdump()) == before
        PolicyStore(repo).set_presentation_tags(["menu_red"])
        assert [c["configured"] for c in detect(repo)["candidates"]] == [True, False]


def test_session_commands_load_save_detect_and_wait_for_work(tmp_path) -> None:
    paths = tag_project(tmp_path)
    session = ApplicationSession()

    async def scenario():
        await session.dispatch("open", {"game": str(paths.game), "project": str(paths.project)})
        empty = await session.dispatch("policies", {})
        assert empty["presentation_tags"] == {"version": None, "tags": []}
        candidates = await session.dispatch("presentation_tag_candidates", {"request_token": 7})
        assert candidates["request_token"] == 7
        assert [c["name"] for c in candidates["candidates"]] == ["menu_red", "shake"]
        saved = await session.dispatch("set_presentation_tags", {"tags": ["menu_red"]})
        loaded = await session.dispatch("policies", {})
        assert loaded["presentation_tags"] == {
            "version": saved["presentation_tags_version"], "tags": ["menu_red"],
        }
        with pytest.raises(ValueError, match="custom Ren'Py tag name"):
            await session.dispatch("set_presentation_tags", {"tags": ["color"]})
        session.extracting = True
        try:
            with pytest.raises(ValueError, match="before changing presentation tags"):
                await session.dispatch("set_presentation_tags", {"tags": []})
            with pytest.raises(ValueError, match="before finding presentation tags"):
                await session.dispatch("presentation_tag_candidates", {})
        finally:
            session.extracting = False
        await session.close()

    asyncio.run(scenario())
