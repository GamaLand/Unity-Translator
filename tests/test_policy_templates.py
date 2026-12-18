"""Bundled policy templates: validation, apply plan, one-transaction apply and restore.

Synthetic records only; the bundled template is data and never code.
"""

import asyncio
import json
from dataclasses import replace
from hashlib import sha256
from importlib.resources import files

import pytest
from test_repository import draft

from unitytranslator.application import ApplicationSession
from unitytranslator.filesystem import ProjectPaths
from unitytranslator.language import DEFAULT_STYLE
from unitytranslator.policy import CompiledGlossary, GlossaryRule, PolicyStore
from unitytranslator.policy_templates import (
    BUNDLED_TEMPLATES,
    MAX_COMPOSED_STYLE_BYTES,
    STYLE_BUDGET_MARGIN,
    available,
    compose_styles,
    load_template,
    merged,
    overlaps,
    plan_template,
    style_reaches_records,
    template_digest,
    validated_template,
)
from unitytranslator.providers import (
    ADAPTIVE_REASONING_BASE,
    LocalProvider,
    fixed_request_bytes,
)
from unitytranslator.repository import ProjectRepository

TEMPLATE = "tr-adult-visual-novel"
FILE = BUNDLED_TEMPLATES[0]
# Changing the bundled file requires a new template version and file name.
GOLDEN_DIGEST = "611e83c48df1"


def bundled() -> dict:
    return json.loads(files("unitytranslator.resources").joinpath(FILE).read_text("utf-8"))


def rule(source: str, target: str, scope: str = "all", **fields) -> GlossaryRule:
    return GlossaryRule(
        source=source, target=target, kind="preferred_translation", scope=scope, **fields,
    )


def categorized(key: str, text: str, category: str):
    return replace(draft(key, text), category=category)


@pytest.fixture
def session(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    repo = ProjectRepository(ProjectPaths(game, tmp_path / "project"), "en", "tr")
    repo.ingest([
        categorized("say/1", "Our date was fun", "dialogue"),
        categorized("say/2", "Sit down", "dialogue"),
        categorized("menu/1", "Refuse the date", "interface"),
        categorized("menu/2", "Save", "interface"),
    ], {})
    value = ApplicationSession()
    value.repository = repo
    yield value
    asyncio.run(value.close())


def run(session, command, data=None):
    payload = {"project_id": session.repo.project_id, **(data or {})}
    return asyncio.run(session.dispatch(command, payload))


def test_bundled_template_is_valid_bounded_and_unchanged() -> None:
    template = load_template(TEMPLATE)
    assert template.version == 1 and FILE == f"policy-template-{TEMPLATE}-v1.json"
    styles = compose_styles(template)
    assert set(styles) == {"default", "dialogue", "interface"}
    # Request-sized: UTF-8 bytes, because the job's budget counts request bytes as tokens.
    assert MAX_COMPOSED_STYLE_BYTES == {"default": 600, "dialogue": 800, "interface": 600}
    assert all(
        len(text.encode("utf-8")) <= MAX_COMPOSED_STYLE_BYTES[key]
        for key, text in styles.items()
    )
    rules = template.glossary
    assert not any(
        overlaps(a, b, "en") for i, a in enumerate(rules) for b in rules[i + 1:]
    )
    assert {r.scope for r in rules} == {"all", "interface_label"}
    assert template_digest(template) == template_digest(load_template(TEMPLATE))
    assert template_digest(template)[:12] == GOLDEN_DIGEST
    assert [t.id for t in available("en", "tr-TR")] == [TEMPLATE]
    assert available("en", "de") == [] and available("de", "tr") == []
    # IDs match exactly: a prefix of a bundled ID is not that template.
    for unknown in ("missing", "tr-adult", "tr-adult-visual", "tr", ""):
        with pytest.raises(ValueError, match="Unknown policy template"):
            load_template(unknown)


@pytest.mark.parametrize("change", [
    lambda d: d.update(extra=1),
    lambda d: d["glossary"].append({**d["glossary"][0], "scope": "menus"}),
    lambda d: d["glossary"].append({"source": "x", "target": "y", "kind": "preferred_translation",
                                    "unknown": True}),
    lambda d: d["style_fields"][0].update(text="Use {b}bold{/b}."),
    lambda d: d["style_fields"][0].update(text="Keep __UT_1__."),
    lambda d: d["style_fields"][0].update(text="x" * 801),
    # Each composed key has a UTF-8 byte cap: default 600, dialogue 800, interface 600.
    lambda d: d["style_fields"].append(
        {"id": "copy", "applies_to": ["dialogue"], "text": "x" * 200}
    ),
    lambda d: d["style_fields"].append(
        {"id": "copy", "applies_to": ["default"], "text": "x" * 100}
    ),
    lambda d: d["style_fields"].append(
        {"id": "copy", "applies_to": ["interface"], "text": "x" * 100}
    ),
    # Bytes, not characters: 300 two-byte letters fit the per-field cap but not the key's.
    lambda d: d["style_fields"].append(
        {"id": "copy", "applies_to": ["interface"], "text": "ş" * 300}
    ),
    lambda d: d["style_fields"].append({**d["style_fields"][1]}),
    lambda d: d["glossary"].append({**d["glossary"][0], "target": "other"}),
    lambda d: d["glossary"].append({"source": "zz", "target": "am",
                                    "kind": "preferred_translation"}),
    lambda d: d["glossary"].append({"source": "zz", "target": "abc",
                                    "kind": "preferred_translation", "scope": "dialogue",
                                    "category": "UI"}),
    # set_glossary refuses a preserved name whose target differs from its source.
    lambda d: d["glossary"].append({"source": "Zqxname", "target": "Zqxnamee",
                                    "kind": "preserve_name"}),
    # Rule terms are plain text like style fields: no markup or control characters.
    lambda d: d["glossary"].append({"source": "Zqx", "target": "{color=#f00}abc",
                                    "kind": "preferred_translation"}),
    lambda d: d["glossary"].append({"source": "Ctrl\u0007X", "target": "abc",
                                    "kind": "preferred_translation"}),
    lambda d: d["glossary"].append({"source": "[name]", "target": "abc",
                                    "kind": "preferred_translation"}),
    lambda d: d["glossary"].append({"source": "Zqx", "target": "__UT_1__ abc",
                                    "kind": "preferred_translation"}),
    lambda d: d.update(version=2),
    lambda d: d.update(schema="policy-template-v2"),
])
def test_strict_validation_rejects_changed_documents(change) -> None:
    document = bundled()
    validated_template(document, FILE)
    change(document)
    with pytest.raises(ValueError, match="bundled policy template is invalid"):
        validated_template(document, FILE)


def test_plan_lists_additions_present_entries_and_conflicts() -> None:
    template = load_template(TEMPLATE)
    existing = [
        rule("Back", "Geri Dön"),  # all text overlaps the template's interface label
        rule("Save", "Kaydet", "interface_label"),  # identical: present
        rule("blowjob", "oral seks", category="dialogue"),  # overlapping category: conflict
        rule("Skip", "Geç", "dialogue"),  # dialogue never meets interface labels: added
    ]
    plan = plan_template(template, existing, {}, "en", {"dialogue": 2, "interface": 2})
    added = {r["source"] for r in plan["added"]}
    assert [r["source"] for r in plan["present"]] == ["Save"]
    assert {c["template"]["source"] for c in plan["conflicts"]} == {"Back", "blowjob"}
    assert "Skip" in added and "Back" not in added and "Save" not in added
    assert len(added) == len(template.glossary) - 3
    # Every category with records gets its own key, so the default would steer nothing.
    assert {e["key"]: e["status"] for e in plan["styles"]} == {
        "default": "unused", "dialogue": "added", "interface": "added",
    }
    assert not plan["limit_exceeded"]


def test_style_plan_keeps_user_text_and_never_overrides_a_custom_default() -> None:
    template = load_template(TEMPLATE)
    counts = {"dialogue": 3, "other": 1}

    def statuses(styles, categories=counts):
        plan = plan_template(template, [], styles, "en", categories)
        return {e["key"]: e["status"] for e in plan["styles"]}

    assert statuses({"default": DEFAULT_STYLE}) == {
        "default": "replaces_default", "dialogue": "added", "interface": "no_records",
    }
    assert statuses({"default": "My style"}) == {
        "default": "conflict", "dialogue": "precedence_conflict", "interface": "no_records",
    }
    # A stored empty category key is an effective empty style, which the default does
    # not reach: replacing it is listed and needs no precedence over the default.
    assert statuses({"default": "My style", "dialogue": ""})["dialogue"] == "replaces_empty"
    assert statuses({"default": DEFAULT_STYLE, "dialogue": " "})["dialogue"] == (
        "replaces_empty"
    )
    assert statuses({"default": DEFAULT_STYLE, "dialogue": "Mine"})["dialogue"] == "conflict"
    composed = compose_styles(template)
    assert statuses(composed, {"dialogue": 1, "interface": 1}) == dict.fromkeys(
        composed, "present",
    )


def test_merged_keeps_every_other_stored_style_key() -> None:
    template = load_template(TEMPLATE)
    composed = compose_styles(template)
    styles = {"default": DEFAULT_STYLE, "dialogue": "", "Items": ""}
    plan = plan_template(template, [], styles, "en", {"dialogue": 2, "Items": 1})
    # Dialogue and the stored empty Items key leave no category to the default text.
    assert {e["key"]: e["status"] for e in plan["styles"]} == {
        "default": "unused", "dialogue": "replaces_empty", "interface": "no_records",
    }
    _, new_styles = merged(plan, [], styles)
    # The stored empty Items key stays: it is the effective style of that category.
    assert new_styles == {
        "default": DEFAULT_STYLE, "dialogue": composed["dialogue"], "Items": "",
    }


def test_default_row_counts_records_without_their_own_category_style() -> None:
    template = load_template(TEMPLATE)
    counts = {"dialogue": 10000, "interface": 500, "other": 50}

    def default_records(styles):
        plan = plan_template(template, [], styles, "en", counts)
        return next(e["records"] for e in plan["styles"] if e["key"] == "default")

    assert default_records({"default": DEFAULT_STYLE}) == 50
    # User category keys kept as conflicts still take those records from the default.
    assert default_records({"default": "Mine", "dialogue": "Mine"}) == 550
    # A stored empty key is the category's own (empty) style; the default skips it.
    assert default_records({"default": "Mine", "other": ""}) == 10500


def test_template_terms_and_style_avoid_known_false_positives() -> None:
    template = load_template(TEMPLATE)
    glossary = CompiledGlossary(template.glossary, "en", "tr")

    def relevant(text, category):
        return [
            r.source for r in glossary.relevant(text, category, format_rules="renpy-text-v3")
        ]

    # No glossary rule decides "date": a whole "Date" action choice is as likely romantic
    # as a calendar label, so every sense follows the ambiguous_words guidance.
    for text in ("Date", "Plan a date with her", "Ask her out on a date", "Change the date"):
        assert relevant(text, "interface") == [] and relevant(text, "dialogue") == []
    assert glossary.violations("Date", "Randevu", "interface", format_rules="renpy-text-v3") == []
    # Plural sources have their own rules with the singular target, which Turkish inflects
    # and also uses after numerals.
    for text, term in (
        ("She had three orgasms in a row.", "orgasms"), ("Did you bring condoms?", "condoms"),
        ("Bras and panties.", "bras"), ("Two blowjobs.", "blowjobs"),
        ("Those sluts.", "sluts"), ("Whores.", "whores"), ("Clits", "clits"),
        ("Threesomes are fun.", "threesomes"), ("Big penises.", "penises"),
        ("Their vaginas.", "vaginas"),
    ):
        assert term in relevant(text, "dialogue"), text
    for source, translation in (
        ("She had three orgasms in a row.", "Üst üste üç orgazm oldu."),
        ("She had three orgasms in a row.", "Orgazmları art arda geldi."),
        ("Did you bring condoms?", "Kondomları getirdin mi?"),
        ("Bras and panties.", "Sütyenler ve külotlar."),
    ):
        assert glossary.violations(source, translation, "dialogue") == [], source
    # "meme ucu" has no plural the matcher accepts for "meme uçları" and back, so the
    # plural "nipples" has no rule: the correct singular after numerals is not flagged.
    assert relevant("Both nipples were hard.", "dialogue") == []
    assert glossary.violations("Both nipples were hard.", "İki meme ucu da sertti.",
                               "dialogue") == []
    assert relevant("Her nipple.", "dialogue") == ["nipple"]
    # Words with common non-anatomical senses are style guidance, not glossary terms.
    for text in ("Don't butt in.", "He's the butt of every joke.", "Stop cock-blocking me!"):
        assert relevant(text, "dialogue") == []
    styles = compose_styles(template)
    text = "\n".join(styles.values())
    # No gender sense of "sex" (it turned a "Sex types" label into "Cinsiyet türleri") and
    # no ass/göt note that contradicts a user's own glossary term.
    for removed in ("cinsiyet", "gender", "göt", "kıç", "ass ="):
        assert removed not in text, removed
    # Only the conjunctions are written apart; the suffixes stay attached.
    assert "conjunctions de/da/ki apart" in styles["default"]
    assert "-ki stay attached" in styles["dialogue"]
    # Address form: siz needs a formality cue and is kept through that exchange.
    assert "formality cue" in styles["dialogue"] and "kept in that exchange" in (
        styles["interface"]
    )
    assert "-yor, not aorist" in styles["dialogue"]
    # Menu choices: no added words, and an imperative choice stays a verb.
    assert "add no words, pronouns, objects or end punctuation" in styles["interface"]
    assert "Lie: Yalan söyle, not Yalan" in styles["interface"]
    # The act and the curse have named crude targets in every key, so menu verbs are
    # not masked and the curse is not softened to Kahretsin; "dating" is çıkmak.
    for key in ("default", "dialogue", "interface"):
        assert "fuck (the act) = sikmek; Fuck! (curse) = Siktir!" in styles[key]
        assert "mask (s**)" in styles[key]
        assert "not common nouns" in styles[key]
    assert "dating someone: çıkmak" in styles["dialogue"]


def test_apply_replaces_a_stored_empty_key_and_keeps_others(session) -> None:
    run(session, "set_policies", {
        "glossary": [], "styles": {"default": DEFAULT_STYLE, "dialogue": "", "Items": ""},
    })
    session.repo.db.execute("DELETE FROM policy_impacts")
    preview = run(session, "policy_template_preview", {"template": TEMPLATE})
    statuses = {e["key"]: e["status"] for e in preview["plan"]["styles"]}
    assert statuses["dialogue"] == "replaces_empty"
    result = run(session, "policy_template_apply", {
        "token": preview["token"], "user_action": True,
    })
    composed = compose_styles(load_template(TEMPLATE))
    styles = PolicyStore(session.repo).styles(result["style_version"])
    assert styles["dialogue"] == composed["dialogue"] and styles["Items"] == ""
    # Dialogue and interface records get their own keys; the default steers none.
    assert statuses["default"] == "unused" and styles["default"] == DEFAULT_STYLE
    marked = session.repo.db.execute("SELECT count(*) FROM policy_impacts").fetchone()[0]
    assert marked == preview["impacts"]["records"]
    event = PolicyStore(session.repo).template_origin("style")
    assert event is not None and event["added"] == 2


def test_new_projects_have_no_template_and_preview_writes_nothing(session) -> None:
    policies = run(session, "policies")
    assert policies["glossary"] == [] and policies["styles"] == {}
    assert policies["templates"] == [
        {"id": TEMPLATE, "version": 1, "title": "Turkish adult visual novel"},
    ]
    assert policies["template_origin"] == {"glossary": None, "style": None}
    preview = run(session, "policy_template_preview", {"template": TEMPLATE})
    assert preview["template"]["digest"] == template_digest(load_template(TEMPLATE))
    assert preview["impacts"]["records"] == 4 and preview["impacts"]["approved"] == 0
    assert PolicyStore(session.repo).active_version("glossary") is None
    with pytest.raises(ValueError, match="Unknown policy template"):
        run(session, "policy_template_preview", {"template": "other"})


def test_preview_refuses_another_language_pair(tmp_path) -> None:
    game = tmp_path / "game"
    game.mkdir()
    session = ApplicationSession()
    session.repository = ProjectRepository(ProjectPaths(game, tmp_path / "p"), "en", "de")
    try:
        assert run(session, "policies")["templates"] == []
        with pytest.raises(ValueError, match="language pair"):
            run(session, "policy_template_preview", {"template": TEMPLATE})
    finally:
        asyncio.run(session.close())


def test_apply_creates_versions_records_origin_and_restore_returns_exact_ids(session) -> None:
    repo = session.repo
    policy = PolicyStore(repo)
    row = next(r for r in repo.page() if r["unit_id"] == "say/1")
    repo.edit("say/1", row["version"], "Randevumuz eğlenceliydi")
    repo.approve("say/1", row["version"] + 1)
    run(session, "set_policies", {
        "glossary": [rule("fun", "eğlenceli").model_dump()],
        "styles": {"default": DEFAULT_STYLE},
    })
    base = {kind: policy.active_version(kind) for kind in ("glossary", "style")}
    repo.db.execute("DELETE FROM policy_impacts")
    preview = run(session, "policy_template_preview", {"template": TEMPLATE})
    assert preview["impacts"]["approved"] == 1
    with pytest.raises(ValueError, match="preview expired"):
        run(session, "policy_template_apply", {"token": "foreign", "user_action": True})
    preview = run(session, "policy_template_preview", {"template": TEMPLATE})
    result = run(session, "policy_template_apply", {
        "token": preview["token"], "user_action": True,
    })
    assert result["changed"] and result["impacts"] == preview["impacts"]
    marked = repo.db.execute("SELECT count(*) FROM policy_impacts").fetchone()[0]
    assert marked == preview["impacts"]["records"]
    rules = policy.rules(result["glossary_version"])
    assert rules[0] == rule("fun", "eğlenceli")
    assert len(rules) == 1 + len(preview["plan"]["added"])
    styles = policy.styles(result["style_version"])
    composed = compose_styles(load_template(TEMPLATE))
    # The session's records are all dialogue or interface, so the default stays as saved.
    assert styles == {**composed, "default": DEFAULT_STYLE}
    origin = run(session, "policies")["template_origin"]
    assert origin["glossary"]["base_version"] == base["glossary"]
    assert origin["style"]["template_digest"] == preview["template"]["digest"]
    # Applying again adds nothing and creates no version.
    again = run(session, "policy_template_preview", {"template": TEMPLATE})
    assert again["plan"]["added"] == [] and again["impacts"]["records"] == 0
    unchanged = run(session, "policy_template_apply", {
        "token": again["token"], "user_action": True,
    })
    assert unchanged["changed"] is False
    assert policy.active_version("glossary") == result["glossary_version"]
    restore = run(session, "policy_template_restore_preview")
    assert restore["versions"] == base
    repo.db.execute("DELETE FROM policy_impacts")
    run(session, "policy_template_restore", {"token": restore["token"], "user_action": True})
    assert {kind: policy.active_version(kind) for kind in base} == base
    marked = repo.db.execute("SELECT count(*) FROM policy_impacts").fetchone()[0]
    assert marked == restore["impacts"]["records"] > 0
    assert run(session, "policies")["template_origin"] == {"glossary": None, "style": None}
    # The template versions stay stored.
    assert policy.rules(result["glossary_version"]) == rules
    with pytest.raises(ValueError, match="No template version to restore"):
        run(session, "policy_template_restore_preview")


def test_restore_without_a_previous_policy_removes_the_settings(session) -> None:
    preview = run(session, "policy_template_preview", {"template": TEMPLATE})
    run(session, "policy_template_apply", {"token": preview["token"], "user_action": True})
    restore = run(session, "policy_template_restore_preview")
    assert restore["versions"] == {"glossary": None, "style": None}
    run(session, "policy_template_restore", {"token": restore["token"], "user_action": True})
    policy = PolicyStore(session.repo)
    assert policy.active_version("glossary") is None and policy.active_version("style") is None


def test_restore_activates_a_legacy_payload_by_its_stored_id(session) -> None:
    repo = session.repo
    # A stored payload in a non-canonical legacy spelling (field order, spaces).
    encoded = '[{"target": "Demir", "source": "Iron", "kind": "preferred_translation"}]'
    legacy = sha256(encoded.encode()).hexdigest()
    with repo.transaction() as db:
        db.execute("INSERT INTO glossary_versions VALUES(?,?,?)", (legacy, encoded, "t"))
        db.execute("INSERT INTO project_settings VALUES('glossary',?)", (legacy,))
    preview = run(session, "policy_template_preview", {"template": TEMPLATE})
    run(session, "policy_template_apply", {"token": preview["token"], "user_action": True})
    restore = run(session, "policy_template_restore_preview")
    run(session, "policy_template_restore", {"token": restore["token"], "user_action": True})
    assert PolicyStore(repo).active_version("glossary") == legacy


def test_a_changed_policy_after_preview_is_refused(session) -> None:
    preview = run(session, "policy_template_preview", {"template": TEMPLATE})
    run(session, "set_policies", {"glossary": [], "styles": {"default": "Changed"}})
    with pytest.raises(ValueError, match="changed after the preview"):
        run(session, "policy_template_apply", {"token": preview["token"], "user_action": True})
    # The token is consumed either way.
    with pytest.raises(ValueError, match="preview expired"):
        run(session, "policy_template_apply", {"token": preview["token"], "user_action": True})


def test_apply_is_one_transaction(session, monkeypatch) -> None:
    preview = run(session, "policy_template_preview", {"template": TEMPLATE})

    def fail(self, styles):
        raise ValueError("The style size limit was exceeded.")

    monkeypatch.setattr(PolicyStore, "set_styles", fail)
    with pytest.raises(ValueError, match="style size limit"):
        run(session, "policy_template_apply", {"token": preview["token"], "user_action": True})
    policy = PolicyStore(session.repo)
    assert policy.active_version("glossary") is None
    assert session.repo.db.execute("SELECT count(*) FROM glossary_versions").fetchone()[0] == 0
    assert session.repo.db.execute("SELECT count(*) FROM policy_impacts").fetchone()[0] == 0
    assert policy.template_apply("glossary") is None


def test_a_later_save_ends_the_restore_offer(session) -> None:
    preview = run(session, "policy_template_preview", {"template": TEMPLATE})
    run(session, "policy_template_apply", {"token": preview["token"], "user_action": True})
    policies = run(session, "policies")
    edited = policies["glossary"][:-1]
    run(session, "set_policies", {"glossary": edited, "styles": policies["styles"]})
    # A save that changes one kind ends the offer for both: a restore never restores only
    # the style while the edited template glossary stays active.
    assert run(session, "policies")["template_origin"] == {"glossary": None, "style": None}
    with pytest.raises(ValueError, match="No template version to restore"):
        run(session, "policy_template_restore_preview")
    # Saving the template content again does not bring the old offer back.
    run(session, "set_policies", {"glossary": policies["glossary"], "styles": policies["styles"]})
    assert run(session, "policies")["template_origin"]["glossary"] is None


def test_restore_undoes_only_the_latest_apply(session) -> None:
    policy = PolicyStore(session.repo)
    preview = run(session, "policy_template_preview", {"template": TEMPLATE})
    first = run(session, "policy_template_apply", {
        "token": preview["token"], "user_action": True,
    })
    policies = run(session, "policies")
    edited = policies["glossary"][:-1]
    run(session, "set_policies", {"glossary": edited, "styles": policies["styles"]})
    edited_version = policy.active_version("glossary")
    # The second apply only re-adds the deleted rule; the style is already present.
    again = run(session, "policy_template_preview", {"template": TEMPLATE})
    assert len(again["plan"]["added"]) == 1
    assert {e["status"] for e in again["plan"]["styles"]} <= {"present", "unused"}
    second = run(session, "policy_template_apply", {
        "token": again["token"], "user_action": True,
    })
    assert second["style_version"] is None
    origins = run(session, "policies")["template_origin"]
    assert origins["glossary"]["base_version"] == edited_version and origins["style"] is None
    events = [
        json.loads(row[0]) for row in session.repo.db.execute(
            "SELECT value FROM project_settings WHERE key LIKE 'policy_template_event:%'"
        )
    ]
    assert len(events) == 3 and len({e["apply_id"] for e in events}) == 2
    restore = run(session, "policy_template_restore_preview")
    assert restore["versions"] == {"glossary": edited_version}
    assert restore["impacts"]["style"] == 0
    session.repo.db.execute("DELETE FROM policy_impacts")
    run(session, "policy_template_restore", {"token": restore["token"], "user_action": True})
    assert policy.active_version("glossary") == edited_version
    # The first apply's style stays active and nothing is marked for a style change.
    assert policy.active_version("style") == first["style_version"]
    assert session.repo.db.execute(
        "SELECT count(*) FROM policy_impacts WHERE reason='style_changed'"
    ).fetchone()[0] == 0
    assert run(session, "policies")["template_origin"] == {"glossary": None, "style": None}


def test_pointers_of_different_applies_are_never_combined(session) -> None:
    preview = run(session, "policy_template_preview", {"template": TEMPLATE})
    run(session, "policy_template_apply", {"token": preview["token"], "user_action": True})
    policy = PolicyStore(session.repo)
    stored = policy.template_apply("style")
    assert stored is not None
    # A damaged or foreign pointer (another apply_id) ends the offer instead of mixing.
    with session.repo.transaction() as db:
        db.execute(
            "UPDATE project_settings SET value=? WHERE key='policy_template_latest:style'",
            (json.dumps({**stored, "apply_id": "other"}),),
        )
    assert policy.template_origins() == {}
    with pytest.raises(ValueError, match="No template version to restore"):
        run(session, "policy_template_restore_preview")


def test_a_default_that_steers_no_record_is_not_written_or_counted() -> None:
    template = load_template(TEMPLATE)
    # The LR2 acceptance case: the user keeps own dialogue and interface styles.
    styles = {"dialogue": "Mine.", "interface": "Mine too."}
    plan = plan_template(template, [], styles, "en", {"dialogue": 5, "interface": 2})
    assert {e["key"]: (e["status"], e["records"]) for e in plan["styles"]} == {
        "default": ("unused", 0), "dialogue": ("conflict", 5), "interface": ("conflict", 2),
    }
    assert not style_reaches_records(plan)
    # Only the glossary terms change; no style version is written.
    assert merged(plan, [], styles)[1] is None
    # A default that reaches records is still added, and then it is a real change.
    plan = plan_template(template, [], styles, "en", {"dialogue": 5, "Items": 1})
    assert [(e["status"], e["records"]) for e in plan["styles"] if e["key"] == "default"] == [
        ("added", 1),
    ]
    assert style_reaches_records(plan)


def saved_profile(session, monkeypatch, **fields) -> None:
    profile = {
        "provider": "llama-cpp", "address": "http://127.0.0.1:8080", "model": "synthetic",
        "context_tokens": 8192, "output_tokens": 2048, "temperature": 0.2,
        "structured_output": True, "glossary_version": None, "style_version": None,
        "prompt_version": "translate-v2", "reasoning_effort": "adaptive",
        "dialogue_context": "source-window-v1", **fields,
    }
    monkeypatch.setattr(session, "last_profile", lambda: profile)


def test_preview_budget_fits_an_8192_token_profile(session, monkeypatch) -> None:
    saved_profile(session, monkeypatch)
    preview = run(session, "policy_template_preview", {"template": TEMPLATE})
    budget = preview["budget"]
    assert budget["profile"] == {
        "saved": True, "provider": "llama-cpp", "context_tokens": 8192,
        "output_tokens": 2048, "reasoning_effort": "adaptive",
    }
    composed = compose_styles(load_template(TEMPLATE))
    entries = {entry["key"]: entry for entry in budget["styles"]}
    # The default steers no record of this project, so only the used keys are estimated.
    assert set(entries) == {"dialogue", "interface"}
    for key, entry in entries.items():
        # The fixed part is the job's own request for a minimal record of that category.
        fixed = fixed_request_bytes(
            "llama-cpp", True, "en", "tr", style=composed[key], context="",
            prompt_version="translate-v2", format_rules="protected-i2-v4",
        )
        assert entry["fixed_bytes"] == fixed
        assert entry["headroom"] == int(8192 * 0.8) - 2048 - fixed
        assert entry["margin"] == STYLE_BUDGET_MARGIN + ADAPTIVE_REASONING_BASE
        assert entry["low"] is False, entry


def test_preview_budget_warns_for_a_small_context(session, monkeypatch) -> None:
    saved_profile(session, monkeypatch, context_tokens=4096, reasoning_effort="none")
    budget = run(session, "policy_template_preview", {"template": TEMPLATE})["budget"]
    assert budget["styles"] and all(entry["low"] for entry in budget["styles"])
    assert all(entry["margin"] == STYLE_BUDGET_MARGIN for entry in budget["styles"])
    # Without a saved job profile the estimate uses the Model page defaults.
    monkeypatch.setattr(session, "last_profile", lambda: None)
    budget = run(session, "policy_template_preview", {"template": TEMPLATE})["budget"]
    assert budget["profile"] == {
        "saved": False, "provider": "lm-studio", "context_tokens": 8192,
        "output_tokens": 2048, "reasoning_effort": "default",
    }
    assert not any(entry["low"] for entry in budget["styles"])


def test_preview_budget_uses_the_longest_context_of_a_category(tmp_path, monkeypatch) -> None:
    # I2-like terms whose context is the term Description: one long Description is
    # enough to make the category's requests fail, so the estimate must not use the
    # shortest one.
    game = tmp_path / "game"
    game.mkdir()
    repo = ProjectRepository(ProjectPaths(game, tmp_path / "project"), "en", "tr")
    long_context = "Description: " + "a" * 1500
    repo.ingest([
        replace(draft("Items/short", "Sword"), category="Items"),
        replace(draft("Items/long", "Shield", long_context), category="Items"),
    ], {})
    value = ApplicationSession()
    value.repository = repo
    try:
        monkeypatch.setattr(value, "last_profile", lambda: None)
        budget = run(value, "policy_template_preview", {"template": TEMPLATE})["budget"]
    finally:
        asyncio.run(value.close())
    style = compose_styles(load_template(TEMPLATE))["default"]

    def headroom(context: str) -> int:
        return int(8192 * 0.8) - 2048 - fixed_request_bytes(
            "lm-studio", True, "en", "tr", style=style, context=context,
            prompt_version="translate-v2", format_rules="protected-i2-v4",
        )

    [entry] = budget["styles"]
    assert entry["key"] == "default"
    assert headroom("") >= STYLE_BUDGET_MARGIN  # The shortest record alone would pass.
    assert entry["headroom"] == headroom(long_context) < STYLE_BUDGET_MARGIN
    assert entry["low"] is True


def test_fixed_request_bytes_match_the_jobs_budget_estimate() -> None:
    import httpx

    style = compose_styles(load_template(TEMPLATE))["dialogue"]
    context = "file=game/script.rpy; line=12; speaker=narrator"

    def handler(request: httpx.Request) -> httpx.Response:
        raw = json.dumps({"translations": [{"id": "0" * 12, "text": "y"}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": raw}}]})

    for provider in ("lm-studio", "llama-cpp"):
        adapter = LocalProvider(
            provider, "http://127.0.0.1:1234", httpx.MockTransport(handler),
            structured_output=True,
        )
        result = asyncio.run(adapter.translate_record(
            "synthetic", "x", "0" * 12, "en", "tr", context_tokens=8192, output_tokens=2048,
            context=context, style=style, prompt_version="translate-v2",
            format_rules="renpy-text-v3",
        ))
        assert result["token_budget"]["estimated"] - 2048 == fixed_request_bytes(
            provider, True, "en", "tr", style=style, context=context,
            prompt_version="translate-v2", format_rules="renpy-text-v3",
        )
