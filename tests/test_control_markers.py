"""Fixed control markers: validated policy data, masking, exact checks and detection."""

import asyncio
import json

import httpx
import pytest
from test_renpy_scripts import approve, fixture

from unitytranslator.application import ApplicationSession
from unitytranslator.control_markers import (
    CONTROL_MARKER_ISSUE,
    ControlMarker,
    ControlMarkerError,
    mismatch,
    parse_policy,
    policy_document,
    propose,
    scan_code,
    validated,
)
from unitytranslator.discovery import extract_to_project
from unitytranslator.domain import GenerationProfile
from unitytranslator.jobs import JobStore, TranslationJobService
from unitytranslator.policy import PolicyStore
from unitytranslator.providers import LocalProvider, ProviderError
from unitytranslator.renpy_export import export_native
from unitytranslator.repository import ProjectRepository
from unitytranslator.validation import format_issues, issue_label, mask

STRINGS = "renpy-text-v3"
DIALOGUE = "renpy-text-v3-dialogue"
MARKERS = validated([
    {"literal": " (disabled)", "role": "suffix"},
    {"literal": " (tooltip)", "role": "separator"},
])
DISABLED = "Pay her {color=#f00}Requires money{/color} (disabled)"
TOOLTIP = "Buy it (tooltip)Raises the value by [amount]."
# Synthetic fixture, not game data: game code that tests two fixed caption markers.
SOURCE = '''# Synthetic fixture, not game data.
init python:
    def caption_state(caption):
        if " (disabled)" in caption:
            return caption.replace(" (disabled)", "")
        # " (comment)" in caption is a comment, not code evidence.
        return caption.split(" (tooltip)", 1)[0]

label start:
    menu:
        "Pay her {color=#f00}Requires money{/color} (disabled)":
            pass
        "Buy it (tooltip)Raises the value by [amount].":
            pass
        "Leave":
            pass
    e "Plain line."
    return
'''


def test_policy_data_is_validated_and_canonical():
    assert [m.literal for m in MARKERS] == [" (disabled)", " (tooltip)"]
    assert parse_policy(json.loads(json.dumps(policy_document(MARKERS)))) == MARKERS
    for literal in ("", "   ", "[x]", "{b}", "50%", "a\\b", "a\nb", "__UT_x", "x" * 65):
        with pytest.raises(ValueError):
            validated([{"literal": literal, "role": "suffix"}])
    with pytest.raises(ValueError, match="contain another"):
        validated([{"literal": "(off)", "role": "suffix"},
                   {"literal": " (off)", "role": "separator"}])
    with pytest.raises(ValueError):
        validated([{"literal": " (x)", "role": "prefix"}])
    with pytest.raises(ValueError, match="limit"):
        validated([{"literal": f" ({index})", "role": "suffix"} for index in range(33)])
    with pytest.raises(ValueError, match="Unknown control marker policy"):
        parse_policy({"version": "control-markers-v0", "markers": []})


@pytest.mark.parametrize(("translated", "broken"), [
    ("Öde {color=#f00}Para gerekir{/color} (disabled)", False),
    ("Öde {color=#f00}Para gerekir{/color} (devre dışı)", True),  # translated
    ("Öde {color=#f00}Para gerekir (disabled){/color}", True),  # moved inside the tag
    (" (disabled)Öde {color=#f00}Para gerekir{/color}", True),  # moved to the front
    ("Öde {color=#f00}Para gerekir{/color}", True),  # missing
    ("Öde (disabled) {color=#f00}Para gerekir{/color} (disabled)", True),  # duplicated
    ("Öde {color=#f00}Para gerekir{/color} (disabled) (tooltip)x", True),  # injected
])
def test_suffix_marker_is_checked_exactly(translated, broken):
    assert mismatch(DISABLED, translated, STRINGS, MARKERS) is broken
    assert format_issues(DISABLED, translated, rules=STRINGS, markers=MARKERS) == (
        [CONTROL_MARKER_ISSUE] if broken else []
    )


def test_separator_keeps_following_text_translatable():
    accepted = "Satın al (tooltip)Değeri [amount] kadar artırır."
    assert not mismatch(TOOLTIP, accepted, STRINGS, MARKERS)
    for broken in (
        "Satın al Değeri [amount] kadar artırır. (tooltip)",  # tooltip text moved before
        "Satın al (ipucu)Değeri [amount] kadar artırır.",  # translated separator
        " (tooltip)Satın al [amount]",  # caption side emptied
    ):
        assert mismatch(TOOLTIP, broken, STRINGS, MARKERS), broken


def test_scope_order_whitespace_and_legacy_behaviour():
    # A marker before a line break must stay before it; whitespace after a final marker
    # stays exactly as in the source.
    source = "{u}Convert points (disabled)\nNot enough points{/u}"
    assert not mismatch(source, "{u}Puan çevir (disabled)\nYeterli puan yok{/u}", STRINGS,
                        MARKERS)
    assert mismatch(source, "{u}Puan çevir\nYeterli puan yok (disabled){/u}", STRINGS, MARKERS)
    assert not mismatch("Go (disabled) ", "Git (disabled) ", STRINGS, MARKERS)
    assert mismatch("Go (disabled) ", "Git (disabled)", STRINGS, MARKERS)
    # Dialogue records are covered too, and model output cannot inject a marker.
    assert mismatch("Hello.", "Merhaba. (disabled)", DIALOGUE, MARKERS)
    # Other formats and projects without markers keep their previous results.
    assert not mismatch("Hello.", "Merhaba. (disabled)", "protected-i2-v4", MARKERS)
    assert format_issues(DISABLED, "Öde (devre dışı)", rules=STRINGS) == [
        "protected_content_mismatch"
    ]
    assert format_issues("Pay (disabled)", "Öde (devre dışı)", rules=STRINGS) == []
    assert issue_label(CONTROL_MARKER_ISSUE).startswith("A fixed control marker")


def test_masking_hides_the_marker_and_restore_refuses_changes():
    masked = mask(DISABLED, rules=STRINGS, markers=MARKERS)
    assert " (disabled)" not in masked.text and len(masked.control) == 1
    marker = next(iter(masked.control))
    assert masked.text.endswith(marker)
    good = masked.text.replace("Pay her", "Öde")
    assert masked.restore(good).endswith("{/color} (disabled)")
    with pytest.raises(ValueError, match="fixed control marker"):
        masked.restore(good.replace(marker, " (devre dışı)"))
    with pytest.raises(ValueError, match="fixed control marker"):
        masked.restore(good + " (disabled)")
    # Without markers the masking is unchanged.
    plain = mask(DISABLED, rules=STRINGS)
    assert plain.text.endswith(" (disabled)") and not plain.control


def reply(text_for):
    def handler(request):
        value = json.loads(json.loads(request.content)["messages"][1]["content"])
        return httpx.Response(200, json={"choices": [{"message": {
            "content": json.dumps({"translations": [
                {"id": value["id"], "text": text_for(value["source"])}
            ]})
        }}]})

    return LocalProvider("lm-studio", "http://localhost:1234", httpx.MockTransport(handler))


@pytest.mark.parametrize(("change", "code"), [
    (lambda source: source.replace("Buy it", "Satın al").replace("Raises", "Artırır"), None),
    (lambda source: source.split("__UT_")[0] + " (ipucu)Artırır", "control_marker_error"),
    (lambda source: source + " (tooltip)", "control_marker_error"),
])
def test_provider_masks_and_verifies_markers(change, code):
    seen = []

    def text_for(source):
        seen.append(source)
        return change(source)

    call = reply(text_for).translate_record(
        "synthetic", TOOLTIP, "record", "en", "tr", context_tokens=8192,
        format_rules=STRINGS, control_markers=MARKERS,
    )
    if code is None:
        result = asyncio.run(call)
        assert result["translation"].startswith("Satın al (tooltip)Artırır")
    else:
        with pytest.raises(ProviderError) as error:
            asyncio.run(call)
        assert error.value.code == code
    assert " (tooltip)" not in seen[0]


def marker_project(tmp_path):
    paths, _ = fixture(tmp_path, SOURCE)
    extract_to_project(paths, "game/script.rpy")
    return paths


def test_policy_storage_impacts_edits_approval_and_export(tmp_path):
    paths = marker_project(tmp_path)
    with ProjectRepository(paths) as repo:
        # Before the policy the translated marker is accepted and approved, as before.
        approve(repo, DISABLED, "Öde {color=#f00}Para gerekir{/color} (devre dışı)")
        approve(repo, "Plain line.", "Düz satır.")
        assert repo.control_marker_version() is None and repo.control_markers() == ()
        store = PolicyStore(repo)
        version = store.set_control_markers([m.model_dump() for m in MARKERS])
        assert version is not None and repo.control_markers() == MARKERS
        assert store.set_control_markers(list(MARKERS)) == version  # content-addressed
        impacted = {row["unit_id"]: row["reason"] for row in store.impacted()}
        rows = {row["source_text"]: row for row in repo.page()}
        assert set(impacted) == {rows[DISABLED]["unit_id"], rows[TOOLTIP]["unit_id"]}
        assert set(impacted.values()) == {"control_markers_changed"}
        # The existing approval is kept but flagged, cannot be re-approved or exported.
        assert rows[DISABLED]["status"] == "approved"
        assert rows[DISABLED]["control_marker_mismatch"] is True
        assert "control_marker_mismatch" not in rows["Plain line."]
        with pytest.raises(ValueError, match="fixed control marker"):
            repo.approve(rows[DISABLED]["unit_id"], rows[DISABLED]["version"])
        with pytest.raises(ValueError, match="changes a fixed control marker"):
            export_native(repo, "turkish")
        tooltip = rows[TOOLTIP]
        with pytest.raises(ValueError, match="changes a fixed control marker"):
            repo.edit(tooltip["unit_id"], tooltip["version"], "Satın al (ipucu)Artırır [amount].")
        assert repo.edit(tooltip["unit_id"], tooltip["version"],
                         "Satın al (tooltip)Değeri [amount] kadar artırır.")
        history = repo.history(tooltip["unit_id"])["revisions"][0]
        assert json.loads(history["metadata_json"])["control_markers_version"] == version
        # A corrected translation is approved and exported with the marker kept.
        approve(repo, DISABLED, "Öde {color=#f00}Para gerekir{/color} (disabled)")
        tooltip = next(r for r in repo.page() if r["unit_id"] == tooltip["unit_id"])
        repo.approve(tooltip["unit_id"], tooltip["version"])
        exported = export_native(repo, "turkish")
        assert exported["approved_translations"] == 3
        staged = "".join(
            path.read_text(encoding="utf-8")
            for path in (paths.project / "exports").rglob("*.rpy")
        )
        assert "{/color} (disabled)" in staged and "Satın al (tooltip)Değeri" in staged
        # Switching the policy off restores the legacy checks.
        assert store.set_control_markers([]) is None
        assert repo.control_markers() == ()


def test_projects_without_a_policy_keep_metadata_and_pilot_identity(tmp_path):
    paths = marker_project(tmp_path)
    with ProjectRepository(paths) as repo:
        store = JobStore(repo)
        profile = GenerationProfile("lm-studio", "http://127.0.0.1:1234", "synthetic", 8192)
        before = store.fingerprint(profile)
        row = repo.page()[0]
        _, metadata = repo.candidate_identity(row["unit_id"], row["source_revision"], "x",
                                              "manual", {})
        assert "control_markers_version" not in metadata
        PolicyStore(repo).set_control_markers(list(MARKERS))
        assert store.fingerprint(profile) != before
        assert store.fingerprint(profile, control_markers=False) == before
        PolicyStore(repo).set_control_markers([])
        assert store.fingerprint(profile) == before


def test_pilot_job_masks_markers_and_bulk_readiness_names_the_change(tmp_path):
    paths = marker_project(tmp_path)
    sent = []

    def text_for(source):
        sent.append(source)
        return source.replace("Pay her", "Öde").replace("Buy it", "Satın al").replace(
            "Raises the value by", "Artırır"
        ).replace("Leave", "Ayrıl").replace("Plain line.", "Düz satır.")

    provider = reply(text_for)
    profile = GenerationProfile("lm-studio", "http://localhost:1234", "synthetic", 8192)
    with ProjectRepository(paths) as repo:
        version = PolicyStore(repo).set_control_markers(list(MARKERS))
        store = JobStore(repo)
        job = store.create([r["unit_id"] for r in repo.page()], profile, kind="pilot")
        result = asyncio.run(TranslationJobService(repo, lambda _: provider).run(job))
        assert result["counts"] == {"completed": 4}
        assert not any(" (disabled)" in text or " (tooltip)" in text for text in sent)
        rows = {row["source_text"]: row for row in repo.page()}
        assert rows[DISABLED]["translation"].endswith("{/color} (disabled)")
        assert rows[TOOLTIP]["translation"] == "Satın al (tooltip)Artırır [amount]."
        assert all(row["status"] != "approved" for row in rows.values())
        run = repo.db.execute("SELECT metadata_json FROM translation_runs LIMIT 1").fetchone()
        assert json.loads(run[0])["control_markers_version"] == version
        store.acknowledge_pilot(job)
        assert store.bulk_readiness(profile)["allowed"]
        PolicyStore(repo).set_control_markers([MARKERS[0]])
        assert store.bulk_readiness(profile)["reason"] == "control_markers_changed"


def test_failed_marker_attempts_are_retried_and_reported(tmp_path):
    paths = marker_project(tmp_path)
    provider = reply(lambda source: source.split("__UT_")[0] + " (devre dışı)")
    profile = GenerationProfile("lm-studio", "http://localhost:1234", "synthetic", 8192)
    with ProjectRepository(paths) as repo:
        PolicyStore(repo).set_control_markers(list(MARKERS))
        unit = next(r["unit_id"] for r in repo.page() if r["source_text"] == DISABLED)
        job = JobStore(repo).create([unit], profile)
        result = asyncio.run(TranslationJobService(repo, lambda _: provider).run(job))
        assert result["counts"] == {"failed": 1}
        codes = [row[0] for row in repo.db.execute("SELECT status FROM translation_runs")]
        assert codes == ["control_marker_error"] * 3
        assert next(r for r in repo.page() if r["unit_id"] == unit)["translation"] is None


def test_detector_proposes_markers_from_verified_snapshot_evidence(tmp_path):
    paths = marker_project(tmp_path)
    with ProjectRepository(paths) as repo:
        from unitytranslator.control_markers import detect

        found = detect(repo)
        assert found["sources"] == 1 and found["members"] == 1 and found["unreadable"] == 0
        by_literal = {item["literal"]: item for item in found["candidates"]}
        assert set(by_literal) == {" (disabled)", " (tooltip)"}
        assert by_literal[" (disabled)"]["role"] == "suffix"
        assert by_literal[" (disabled)"]["uses"] == {"in": 1, "replace": 1}
        assert by_literal[" (disabled)"]["records"] == 1
        assert by_literal[" (disabled)"]["suffix_records"] == 1
        assert by_literal[" (tooltip)"]["role"] == "separator"
        assert by_literal[" (tooltip)"]["evidence"] == [
            {"file": "script.rpy", "line": 7, "use": "split"}
        ]
        assert repo.control_marker_version() is None  # Detection saves nothing.


@pytest.mark.parametrize("tail", [" ", "\u00a0", "\u3000"])
def test_suffix_keeps_the_exact_end_after_a_final_marker(tail):
    locked = (ControlMarker(literal=" (locked)", role="suffix"),)
    assert not mismatch("Door (locked)", "Kapı (locked)", STRINGS, locked)
    # Trailing whitespace would make the game's endswith test fail.
    assert mismatch("Door (locked)", "Kapı (locked)" + tail, STRINGS, locked)


def test_suffix_literal_with_trailing_whitespace_is_still_enforced():
    new = (ControlMarker(literal=" *new* ", role="suffix"),)
    assert not mismatch("Shop *new* ", "Dükkan *new* ", STRINGS, new)
    assert mismatch("Shop *new* ", "Yeni *new* dükkan", STRINGS, new)
    assert format_issues("Shop *new* ", "Yeni *new* dükkan", rules=STRINGS, markers=new) == [
        CONTROL_MARKER_ISSUE
    ]


def test_prefix_evidence_suggests_the_positional_separator_role():
    for use in ("startswith", "removeprefix"):
        found = scan_code([("game/x.rpy", f"    if caption.{use}('Hint: '):\n")])
        [proposal] = propose(found, [("Hint: buy milk", STRINGS)])
        assert proposal["suggested_role"] == proposal["role"] == "separator", use
    hint = (ControlMarker(literal="Hint: ", role="separator"),)
    assert not mismatch("Hint: buy milk", "Hint: süt al", STRINGS, hint)
    for moved in ("Süt al Hint: ", "Süt Hint: al", " Hint: süt al"):
        assert mismatch("Hint: buy milk", moved, STRINGS, hint), moved
    # A model reply that moves the masked marker is refused when it is restored.
    masked = mask("Hint: buy milk", rules=STRINGS, markers=hint)
    assert masked.restore(masked.text.replace("buy milk", "süt al")) == "Hint: süt al"
    with pytest.raises(ControlMarkerError):
        masked.restore("Süt al " + masked.text[: masked.text.index("buy")])


def test_code_scan_ignores_comments_fstrings_and_markerless_literals():
    found = scan_code([("a.py", "\n".join((
        'if " (a)" in x: pass  # " (b)" in y',
        'z = f" (c){v}".split(" (d)")',
        'if "." in x or "word" in y or "two words" in z: pass',
        'q = "\\u00e9 (e)" in w',
    )))])
    assert set(found) == {" (a)", " (d)"}
    assert propose(found, [("Go (a)", STRINGS), ("Go (d)", "protected-i2-v4")]) == [{
        "literal": " (a)", "role": "suffix", "suggested_role": "suffix",
        "configured": False, "records": 1, "suffix_records": 1, "uses": {"in": 1},
        "evidence": [{"file": "a.py", "line": 1, "use": "in"}],
    }]


def test_session_commands_load_save_and_detect(tmp_path):
    paths = marker_project(tmp_path)
    session = ApplicationSession()

    async def scenario():
        await session.dispatch("open", {"game": str(paths.game), "project": str(paths.project)})
        empty = await session.dispatch("policies", {})
        assert empty["control_markers"] == {"version": None, "markers": []}
        candidates = await session.dispatch("control_marker_candidates", {})
        assert {c["literal"] for c in candidates["candidates"]} == {" (disabled)", " (tooltip)"}
        saved = await session.dispatch("set_control_markers", {"markers": [
            {"literal": c["literal"], "role": c["role"]} for c in candidates["candidates"]
        ]})
        loaded = await session.dispatch("policies", {})
        assert loaded["control_markers"]["version"] == saved["control_markers_version"]
        assert [ControlMarker(**m) for m in loaded["control_markers"]["markers"]] == list(
            MARKERS
        )
        with pytest.raises(ValueError):
            await session.dispatch("set_control_markers", {"markers": [
                {"literal": "{b}", "role": "suffix"}
            ]})
        session.extracting = True
        try:
            with pytest.raises(ValueError, match="before changing control markers"):
                await session.dispatch("set_control_markers", {"markers": []})
        finally:
            session.extracting = False
        await session.close()

    asyncio.run(scenario())
