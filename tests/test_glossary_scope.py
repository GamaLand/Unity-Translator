"""Glossary rule scopes: selection by category class, whole-text labels, stored form.

Synthetic records only; no game text.
"""

import asyncio
import importlib.util
import json
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import pytest
from test_jobs import profile
from test_renpy_scripts import fixture
from test_repository import draft

from unitytranslator.discovery import extract_to_project
from unitytranslator.filesystem import ProjectPaths
from unitytranslator.jobs import JobStore, TranslationJobService
from unitytranslator.policy import (
    SCOPE_DIALOGUE_WORDS_V1,
    SCOPE_INTERFACE_WORDS_V1,
    CompiledGlossary,
    GlossaryRule,
    PolicyStore,
    prompt_rule,
    scope_class,
)
from unitytranslator.portable import PortableService
from unitytranslator.reports import save_current_quality_audit
from unitytranslator.repository import ProjectRepository, canonical
from unitytranslator.validation import LENGTH_PROSE_WORDS, LENGTH_UI_WORDS

# Synthetic fixture, not game data.
RENPY_SOURCE = '''label start:
    menu:
        "Refuse the date":
            pass
        "{b}Save{/b}":
            pass
        "Save money":
            pass
        "{i}Load Game...{/i}":
            pass
        "Load Game... later":
            pass
    e "Our date is tomorrow."
    e "Save her!"
    return
'''


def rule(source: str, target: str, scope: str = "all", **fields) -> GlossaryRule:
    return GlossaryRule(
        source=source, target=target, kind="preferred_translation", scope=scope, **fields,
    )


def categorized(key: str, text: str, category: str):
    return replace(draft(key, text), category=category)


@pytest.fixture
def repo(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    with ProjectRepository(ProjectPaths(game, tmp_path / "project")) as repository:
        yield repository


def test_scope_classes_are_a_frozen_copy_with_golden_cases() -> None:
    # Frozen today equal to the review-check words; later review changes must not move them.
    assert SCOPE_INTERFACE_WORDS_V1 == LENGTH_UI_WORDS
    assert SCOPE_DIALOGUE_WORDS_V1 == LENGTH_PROSE_WORDS
    golden = {
        "interface": "interface", "dialogue": "dialogue", "UI": "interface",
        "MainMenu": "interface", "Buttons": "interface", "Settings/Audio": "interface",
        "Dialogue": "dialogue", "Subtitles": "dialogue", "QuestDescriptions": "dialogue",
        "narration": "dialogue", "Items": None, "unknown": None, "Weapons": None,
    }
    assert {category: scope_class(category) for category in golden} == golden
    assert scope_class(None) is None


def test_all_scope_rules_keep_the_legacy_stored_form_and_version_id(repo) -> None:
    legacy = {
        "source": "Iron", "target": "Demir", "kind": "preferred_translation",
        "category": None, "case_sensitive": False, "word_boundary": True,
    }
    encoded = canonical([legacy])
    identifier = PolicyStore(repo).set_glossary([GlossaryRule.model_validate(legacy)])
    assert identifier == sha256(encoded.encode("utf-8")).hexdigest()
    stored = repo.db.execute(
        "SELECT rules_json FROM glossary_versions WHERE id=?", (identifier,)
    ).fetchone()[0]
    assert stored == encoded and "scope" not in stored
    assert GlossaryRule.model_validate(legacy).document() == legacy
    assert prompt_rule(GlossaryRule.model_validate(legacy)) == legacy
    # Saving the loaded rules again reproduces the same bytes and version.
    policy = PolicyStore(repo)
    assert policy.set_glossary(policy.rules(identifier)) == identifier
    scoped = rule("Save", "Kaydet", "interface_label")
    assert scoped.document()["scope"] == "interface_label"
    assert "scope" not in prompt_rule(scoped)


def test_legacy_fixture_recipe_uses_only_the_old_rule_api() -> None:
    # The builder's recipe runs on old revisions' code, whose GlossaryRule has neither
    # scope nor document(); model_dump() there is the legacy stored shape.
    path = Path(__file__).parent / "fixtures" / "legacy-projects" / "build_legacy_projects.py"
    spec = importlib.util.spec_from_file_location("legacy_project_builder", path)
    assert spec is not None and spec.loader is not None
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    assert "canonical([rule.model_dump()])" in builder.RECIPE
    assert ".document()" not in builder.RECIPE and "scope" not in builder.RECIPE


def test_scope_selects_records_by_category_class() -> None:
    glossary = CompiledGlossary([
        rule("date", "randevu", "interface"),
        rule("gate", "kapı", "dialogue"),
        rule("iron", "demir"),
    ], "en", "tr")

    def relevant(text, category, rules="protected-i2-v4"):
        return [r.source for r in glossary.relevant(text, category, format_rules=rules)]

    assert relevant("Refuse the date", "interface", "renpy-text-v3") == ["date"]
    assert relevant("Our date is at the iron gate", "dialogue", "renpy-text-v3") == [
        "gate", "iron",
    ]
    assert relevant("Date at the iron gate", "UI") == ["date", "iron"]
    assert relevant("Date at the iron gate", "Dialogue") == ["gate", "iron"]
    # Unclassified categories receive only all-text rules.
    assert relevant("Date at the iron gate", "Items") == ["iron"]


def test_interface_labels_need_the_whole_visible_text() -> None:
    glossary = CompiledGlossary([
        rule("Save", "Kaydet", "interface_label"), rule("Q.Save", "H.Kaydet", "interface_label"),
        rule("Load Game...", "Oyun Yükle...", "interface_label"),
        rule("Continue?", "Devam?", "interface_label"),
        rule("Options\u2026", "Seçenekler\u2026", "interface_label"),
    ], "en", "tr")

    def relevant(text, category="interface", rules="renpy-text-v3"):
        return [r.source for r in glossary.relevant(text, category, format_rules=rules)]

    assert relevant("Save") == ["Save"]
    assert relevant("  save.  ") == ["Save"]
    assert relevant("{b}Save{/b}") == ["Save"]
    assert relevant("Q.Save") == ["Q.Save"]
    assert relevant("Save money") == []
    assert relevant("Save her") == []
    assert relevant("Save", "dialogue") == []
    assert relevant("[Save]", "UI", "protected-i2-v4") == ["Save"]
    # A term with its own edge punctuation matches its label as written.
    assert relevant("Load Game...") == ["Load Game..."]
    assert relevant("{b}Load Game...{/b}") == ["Load Game..."]
    assert relevant("Continue?") == ["Continue?"]
    assert relevant(" Options\u2026 ") == ["Options\u2026"]
    assert relevant("Load Game... now") == [] and relevant("Continue? Yes") == []
    assert [r.source for r in glossary.violations(
        "Continue?", "Sürdür?", "interface", format_rules="renpy-text-v3",
    )] == ["Continue?"]
    # Violations come only from relevant rules.
    assert glossary.violations("Save money", "Para biriktir", "interface",
                               format_rules="renpy-text-v3") == []
    assert [r.source for r in glossary.violations(
        "Save", "Sakla", "interface", format_rules="renpy-text-v3",
    )] == ["Save"]


def test_category_must_belong_to_the_scope_when_saving(repo) -> None:
    policy = PolicyStore(repo)
    for bad in (
        rule("date", "randevu", "interface", category="dialogue"),
        rule("date", "randevu", "dialogue", category="UI"),
        rule("date", "randevu", "interface_label", category="Items"),
    ):
        with pytest.raises(ValueError, match="does not belong to its scope"):
            policy.set_glossary([bad])
    policy.set_glossary([rule("date", "randevu", "interface", category="UI")])
    with pytest.raises(ValueError):
        GlossaryRule.model_validate({
            "source": "a", "target": "b", "kind": "preferred_translation", "scope": "menus",
        })


def test_impacts_respect_scope_and_tagged_labels_are_marked(tmp_path) -> None:
    paths, _ = fixture(tmp_path, RENPY_SOURCE)
    extract_to_project(paths, "game/script.rpy")
    with ProjectRepository(paths) as repo:
        policy = PolicyStore(repo)
        policy.set_glossary([
            rule("date", "randevu", "interface"), rule("Save", "Kaydet", "interface_label"),
            rule("Load Game...", "Oyun Yükle...", "interface_label"),
        ])
        marked = {
            next(r["source_text"] for r in repo.page() if r["unit_id"] == row["unit_id"])
            for row in policy.impacted()
        }
    # Labels use the masked whole-text test of relevance: a tagged label is marked, a longer
    # choice containing the word is not; dialogue never receives interface rules.
    assert marked == {"Refuse the date", "{b}Save{/b}", "{i}Load Game...{/i}"}


def test_quality_audit_and_preserved_names_respect_scope(repo) -> None:
    repo.ingest([
        categorized("menu/date", "Refuse the date", "interface"),
        categorized("say/date", "Write the date here", "dialogue"),
    ], {})
    for unit_id, text in (("menu/date", "Randevuyu reddet"), ("say/date", "Tarihi buraya yaz")):
        row = next(r for r in repo.page() if r["unit_id"] == unit_id)
        repo.edit(unit_id, row["version"], text)
    PolicyStore(repo).set_glossary([rule("date", "randevu", "interface")])
    assert "glossary_violation:date" not in save_current_quality_audit(repo)["issue_counts"]
    assert repo.preserved_names("Write the date here", "dialogue", "renpy-text-v3") == ()
    PolicyStore(repo).set_glossary([rule("date", "randevu")])
    assert save_current_quality_audit(repo)["issue_counts"]["glossary_violation:date"] == 1


def test_jobs_send_only_in_scope_rules_in_the_legacy_shape(repo) -> None:
    repo.ingest([
        categorized("say/date", "Our date was fun", "dialogue"),
        categorized("menu/date", "Ask for a date", "interface"),
    ], {})
    policy = PolicyStore(repo)
    legacy = rule("fun", "eğlenceli")
    version = policy.set_glossary([rule("date", "randevu", "interface"), legacy])
    calls = {}

    class Provider:
        async def translate_record(self, model, text, *args, **kwargs):
            calls[text] = kwargs["glossary"]
            return {"translation": "Randevu eğlenceli", "issues": []}

    service = TranslationJobService(repo, lambda _: Provider())
    store = JobStore(repo)
    job = store.create(["say/date", "menu/date"], replace(profile(), glossary_version=version))
    assert asyncio.run(service.run(job))["counts"] == {"completed": 2}
    assert calls["Our date was fun"] == [legacy.model_dump(exclude={"scope"})]
    assert calls["Ask for a date"] == [prompt_rule(rule("date", "randevu", "interface"))]
    assert all("scope" not in value for values in calls.values() for value in values)
    stored = {
        row[0]: json.loads(row[1])["glossary_rules"] for row in repo.db.execute(
            "SELECT unit_id,metadata_json FROM translation_runs"
        )
    }
    # Attempt metadata keeps the stored rule form: legacy rules without scope.
    assert stored == {
        "say/date": [legacy.document()],
        "menu/date": [rule("date", "randevu", "interface").document()],
    }


def test_portable_files_keep_scope_and_legacy_files_import_as_all(repo, tmp_path) -> None:
    repo.ingest([draft()], {})
    policy = PolicyStore(repo)
    policy.set_glossary([rule("Start", "Başla")])
    service = PortableService(repo)
    path = service.export("exports/legacy.json")
    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["glossary"] == [rule("Start", "Başla").document()]
    assert "scope" not in document["glossary"][0]
    assert service.read(path).glossary[0].scope == "all"
    policy.set_glossary([rule("Start", "Başla", "interface_label")])
    scoped = service.read(service.export("exports/scoped.json"))
    assert scoped.glossary[0].scope == "interface_label"
