"""renpy-text-v4 static self-closing tag evidence and the reader gate; synthetic sources.

renpy-custom-tag-evidence-v1.json restates which registrations count as static evidence
(``config.self_closing_custom_text_tags`` minus ``config.custom_text_tags``, read at the
body of an ``init [offset] python:`` block, never evaluated) and which make it
unresolved. Native IDs below were recomputed with plain hashlib from Say.get_code.
"""

import json
from pathlib import Path

import pytest

from unitytranslator import renpy_custom_tags
from unitytranslator.diagnostics import Diagnostic
from unitytranslator.renpy_custom_tags import custom_tag_evidence, evidence_names
from unitytranslator.renpy_python import PYTHON_BLOCKS_V2
from unitytranslator.renpy_say import SYNTAX_V3, SYNTAX_V4
from unitytranslator.renpy_scripts import parse_scripts

DATA = json.loads(
    (Path(__file__).parent / "fixtures" / "renpy-custom-tag-evidence-v1.json").read_text(
        encoding="utf-8",
    )
)


@pytest.mark.parametrize("case", DATA["cases"], ids=[c["note"] for c in DATA["cases"]])
def test_evidence_matches_the_shared_vectors(case) -> None:
    members = [(name, text.encode("utf-8")) for name, text in case["members"]]
    found = custom_tag_evidence(
        members, python_dialect=PYTHON_BLOCKS_V2 if case.get("python") else None,
    )
    assert found["version"] == DATA["version"]
    assert (found["status"], found["names"], found["unresolved"]) == (
        case["status"], case["names"], case["unresolved"],
    )
    for key in ("self_closing", "spanning", "sites"):
        if key in case:
            assert found[key] == case[key]
    assert evidence_names(found) == frozenset(case["names"])


def test_evidence_bounds_fail_closed() -> None:
    many = "init python:\n" + "".join(
        f'    config.self_closing_custom_text_tags["t{index}"] = f\n' for index in range(65)
    )
    found = custom_tag_evidence([("a.rpy", many.encode())])
    assert found["status"] == "unresolved" and found["names"] == []
    sites = "init python:\n" + "".join(
        f'    config.custom_text_tags["t{index % 8}"] = f\n' for index in range(257)
    )
    found = custom_tag_evidence([("a.rpy", sites.encode())])
    assert found["status"] == "unresolved" and len(found["sites"]) == 256
    assert found["unresolved"] == [["a.rpy", 258]]
    # Every unresolved mention counts, but only the first MAX_UNRESOLVED are recorded.
    mentions = "init python:\n" + "".join(
        f'    config.custom_text_tags[key{index}] = f\n' for index in range(40)
    )
    found = custom_tag_evidence([("a.rpy", mentions.encode())])
    assert found["status"] == "unresolved" and found["names"] == []
    assert found["unresolved"] == [
        ["a.rpy", line] for line in range(2, 2 + renpy_custom_tags.MAX_UNRESOLVED)
    ]
    # Stored evidence is data: anything malformed accepts no standalone tag.
    for value in (None, {}, {"version": DATA["version"], "status": "static", "names": ["w"]},
                  {"version": DATA["version"], "status": "unresolved", "names": ["e"]}):
        assert evidence_names(value) == frozenset()


REGISTRATION = (
    '"""renpy\ninit -50 python:\n"""\n'
    'renpy.config.self_closing_custom_text_tags["height"] = height_tag\n'
    'renpy.config.self_closing_custom_text_tags["height_system"] = system_tag\n'
    'renpy.config.self_closing_custom_text_tags["energy"] = energy_tag\n'
)


def read(text: str, *, registration: str = REGISTRATION, syntax: str = SYNTAX_V4,
         self_closing: bool = True, **options):
    # The registering member sorts after the statements that use its tags.
    return parse_scripts(
        [("a.rpy", text.encode()), ("z_ren.py", registration.encode())], "f" * 64,
        python_dialect=PYTHON_BLOCKS_V2, say_syntax=syntax, self_closing_tags=self_closing,
        **options,
    )


def test_registered_standalone_tags_read_with_engine_ids() -> None:
    document = read(
        'label office:\n    mc.name "It is {height=170} tall, in {height_system}."\n'
        'label start:\n    e "Height {height_system} ok."\n    "Line {energy=-5} cost."\n'
    )
    assert [(r.block, r.source) for r in document.document.records] == [
        ("office_379443b2", "It is {height=170} tall, in {height_system}."),
        ("start_9920ad50", "Height {height_system} ok."),
        ("start_36f319b7", "Line {energy=-5} cost."),
    ]
    assert document.document.format_rules == "renpy-text-v4"
    metadata = document.snapshot("game/a.rpy", "en").metadata
    assert metadata["self_closing_custom_tags"]["status"] == "static"
    assert metadata["self_closing_custom_tags"]["names"] == ["energy", "height", "height_system"]


def test_unregistered_tags_stay_excluded_and_suspect() -> None:
    menu = (
        'label start:\n    e "Kept."\n    menu:\n        "Go {weight}":\n            pass\n'
        '        "Go {weight}":\n            pass\n'
    )
    document = read(menu)
    assert [r.source for r in document.document.records] == ["Kept."]
    assert document.exclusions == {"renpy_python_ignored_lines": 0, "unsupported_say_literal": 2}
    # A refused say still reserves its engine serial: a later accepted say whose text the
    # engine may share ("Hi" after the newline) is refused as ambiguous.
    shared = 'label start:\n    e "{weight}\\nHi"\n    e "Hi"\n'
    with pytest.raises(Diagnostic, match="serials are ambiguous"):
        read(shared)
    accepted = read(shared, registration=REGISTRATION + (
        'renpy.config.self_closing_custom_text_tags["weight"] = weight_tag\n'
    ))
    assert [r.source for r in accepted.document.records] == ["{weight}\nHi", "Hi"]
    # Unresolved evidence accepts no standalone tag at all.
    unresolved = read('label start:\n    e "Kept."\n    e "Line {energy=-5} cost."\n',
                      registration=REGISTRATION + "renpy.config.custom_text_tags.clear()\n")
    assert [r.source for r in unresolved.document.records] == ["Kept."]
    assert unresolved.exclusions["unsupported_say_literal"] == 1


def test_string_keys_use_the_same_gate() -> None:
    document = read(
        'label start:\n    e "Kept."\n    $ a = _("{energy=-5} for %d days")\n'
        '    $ b = _("{weight} kilos")\n'
    )
    assert [(r.kind, r.source) for r in document.document.records] == [
        ("dialogue", "Kept."), ("string", "{energy=-5} for %d days"),
    ]
    assert document.exclusions["unsupported_text_syntax"] == 1


def test_without_self_closing_tags_there_is_no_scan_and_no_metadata(monkeypatch) -> None:
    text = 'label start:\n    e "{wave}Hi{/wave}"\n    e "Line {energy=-5} cost."\n'
    tagged = read(text, self_closing=False, custom_tags=True, syntax=SYNTAX_V3)
    v4 = read(text, syntax=SYNTAX_V3)

    def refuse(*args, **kwargs):
        raise AssertionError("no evidence scan below renpy-text-v4")

    monkeypatch.setattr(renpy_custom_tags, "custom_tag_evidence", refuse)
    again = read(text, self_closing=False, custom_tags=True, syntax=SYNTAX_V3)
    assert again.snapshot("game/a.rpy", "en") == tagged.snapshot("game/a.rpy", "en")
    metadata = tagged.snapshot("game/a.rpy", "en").metadata
    assert "self_closing_custom_tags" not in metadata
    assert tagged.exclusions["unsupported_say_literal"] == 1
    # v3 ⊆ v4: every v3 record keeps its block, text and unit identity.
    old = tagged.snapshot("game/a.rpy", "en")
    new = v4.snapshot("game/a.rpy", "en")
    assert [(u.unit_id, u.source_hash, u.context) for u in old.units] == [
        (u.unit_id, u.source_hash, u.context) for u in new.units[:len(old.units)]
    ]
    assert [r.source for r in v4.document.records] == ["{wave}Hi{/wave}", "Line {energy=-5} cost."]


def test_streaming_readers_pass_the_prepass_result() -> None:
    text = 'label start:\n    e "Line {energy=-5} cost."\n'
    members = [("a.rpy", text.encode()), ("z_ren.py", REGISTRATION.encode())]
    evidence = custom_tag_evidence(members, python_dialect=PYTHON_BLOCKS_V2)
    streamed = parse_scripts(
        iter(members), "f" * 64, python_dialect=PYTHON_BLOCKS_V2, say_syntax=SYNTAX_V4,
        self_closing_tags=True, tag_evidence=evidence,
    )
    assert streamed.snapshot("game/a.rpy", "en") == read(text).snapshot("game/a.rpy", "en")


# Export, template input and recipient -------------------------------------------------
GAME = (
    "init -50 python:\n"
    '    config.self_closing_custom_text_tags["energy"] = energy_tag\n'
    '    config.custom_text_tags["menu_red"] = red_tag\n'
    "label start:\n"
    '    e "Plain."\n'
    '    e "It costs {energy=-5} energy."\n'
    "    menu:\n"
    '        "{menu_red}Go {energy=-5}{/menu_red}":\n'
    "            pass\n"
    '        "Stay":\n'
    "            pass\n"
)


def test_export_round_trip_keeps_standalone_tags() -> None:
    from unitytranslator.renpy_export import _emit
    from unitytranslator.renpy_templates import parse_template

    parsed = parse_scripts([("script.rpy", GAME.encode())], "f" * 64, say_syntax=SYNTAX_V4,
                           self_closing_tags=True)
    snapshot = parsed.snapshot("game/script.rpy", "en")
    assert snapshot.source.format_rules == "renpy-text-v4"
    targets = {"Plain.": "Sade.", "It costs {energy=-5} energy.": "Bedeli {energy=-5} enerji.",
               "{menu_red}Go {energy=-5}{/menu_red}": "{menu_red}Git {energy=-5}{/menu_red}",
               "Stay": "Kal"}
    selection = {unit.unit_id: {"translation": targets[record.source]}
                 for unit, record in zip(snapshot.units, parsed.document.records, strict=True)}
    strings = {r.source: targets[r.source] for r in parsed.document.records
               if r.kind == "string"}
    payloads, _ = _emit(parsed.document, snapshot, "turkish", selection, strings, set(),
                        SYNTAX_V4)
    text = b"".join(payloads).decode()
    assert '    e "Bedeli {energy=-5} enerji."' in text
    assert '    new "{menu_red}Git {energy=-5}{/menu_red}"' in text
    reparsed = parse_template(payloads[0], "turkish", syntax=SYNTAX_V4,
                              self_closing_tags=frozenset({"energy"}))
    assert not reparsed.exclusions
    assert [r.candidate for r in reparsed.records] == [targets[r.source]
                                                       for r in reparsed.records]
    # Without the snapshot's evidence the same output is refused, as template input is.
    refused = parse_template(payloads[0], "turkish", syntax=SYNTAX_V4,
                             self_closing_tags=frozenset())
    assert dict(refused.exclusions) == {"unsupported_text_syntax": 2}
    assert refused.format_rules == "renpy-text-v4"


def test_template_input_under_v4_reads_as_v3_and_declares_v4() -> None:
    from unitytranslator.renpy_templates import parse_template

    raw = (
        b'translate sample start_1:\n\n    # e "Hello."\n    e ""\n\n'
        b'translate sample start_2:\n\n    # e "{shake}Run!{/shake}"\n    e ""\n\n'
        b'translate sample start_3:\n\n    # e "It costs {energy=-5} energy."\n    e ""\n\n'
        b'translate sample start_4:\n\n    # "Name" "What"\n    "Name" ""\n'
    )
    v3 = parse_template(raw, "sample", custom_tags=True)
    v4 = parse_template(raw, "sample", self_closing_tags=frozenset())
    assert [r.source for r in v4.records] == [r.source for r in v3.records] == [
        "Hello.", "{shake}Run!{/shake}",
    ]
    assert dict(v4.exclusions) == dict(v3.exclusions) == {
        "unsupported_text_syntax": 1, "unsupported_say_prefix": 1,
    }
    assert (v3.format_rules, v4.format_rules) == ("renpy-text-v3", "renpy-text-v4")
    assert [u.unit_id for u in v4.snapshot("game/tl/sample/a.rpy", "en").units] == [
        u.unit_id for u in v3.snapshot("game/tl/sample/a.rpy", "en").units
    ]


def test_package_lists_registered_tags_and_the_recipient_enforces_them(tmp_path) -> None:
    import zipfile

    from test_renpy_package import run_ps
    from test_renpy_scripts import approve, fixture

    from unitytranslator.discovery import extract_to_project
    from unitytranslator.renpy_export import export_native
    from unitytranslator.renpy_package import export_install_package
    from unitytranslator.repository import ProjectRepository

    paths, _ = fixture(tmp_path, GAME)
    (paths.game / "Synthetic.exe").write_bytes(b"Synthetic EXE; must never execute")
    extract_to_project(paths, "game/script.rpy")  # New projects read renpy-text-v4.
    with ProjectRepository(paths) as repo:
        approve(repo, "It costs {energy=-5} energy.", "Bedeli {energy=-5} enerji.")
        approve(repo, "{menu_red}Go {energy=-5}{/menu_red}",
                "{menu_red}Git {energy=-5}{/menu_red}")
        staged = json.loads(Path(export_native(repo, "turkish")["manifest"]).read_bytes())
        result = export_install_package(repo, "turkish")
    assert (staged["format_rules"], staged["self_closing_custom_tags"]) == (
        "renpy-text-v4", ["energy"],
    )
    root = tmp_path / "recipient"
    with zipfile.ZipFile(result["path"]) as archive:
        archive.extractall(root)  # Our fixed exporter-generated synthetic ZIP only.
    manifest = json.loads((root / "package.json").read_bytes())
    assert (manifest["format_rules"], manifest["self_closing_custom_tags"]) == (
        "renpy-text-v4", ["energy"],
    )
    review = run_ps(root, "-GameFolder", paths.game, "-ReviewOnly")
    assert review.returncode == 0, review.stderr
    absent = object()
    for changes, reason in (
        ({"self_closing_custom_tags": []}, "Unknown native text tag"),
        ({"self_closing_custom_tags": absent}, "text rules"),
        ({"format_rules": "renpy-text-v3"}, "text rules"),
        ({"self_closing_custom_tags": ["energy", "energy"]}, "text rules"),
        ({"self_closing_custom_tags": ["w"]}, "text rules"),
        ({"self_closing_custom_tags": "energy"}, "text rules"),
        ({"format_rules": "renpy-text-v9"}, "text rules"),
    ):
        changed = dict(manifest)
        for key, value in changes.items():
            if value is absent:
                del changed[key]
            else:
                changed[key] = value
        (root / "package.json").write_text(json.dumps(changed), encoding="utf-8")
        refused = run_ps(root, "-GameFolder", paths.game, "-ReviewOnly")
        assert refused.returncode != 0, changes
        assert reason in refused.stderr, (changes, refused.stderr[-400:])
    assert not (paths.game / "game/tl").exists()


@pytest.mark.parametrize(("native", "accepted"), [
    ({"format_rules": "renpy-text-v4", "self_closing_custom_tags": ["energy", "height"]}, True),
    ({"format_rules": "renpy-text-v4", "self_closing_custom_tags": []}, True),
    ({"format_rules": "renpy-text-v3"}, True),
    ({"format_rules": "renpy-text-v3", "self_closing_custom_tags": []}, False),
    ({"format_rules": "renpy-text-v4"}, False),
    ({"format_rules": "renpy-text-v4", "self_closing_custom_tags": "energy"}, False),
    ({"format_rules": "renpy-text-v4",
      "self_closing_custom_tags": [f"t{index:02d}" for index in range(65)]}, False),
    ({"format_rules": "renpy-text-v4", "self_closing_custom_tags": ["height", "energy"]}, False),
    ({"format_rules": "renpy-text-v4", "self_closing_custom_tags": ["energy", "energy"]}, False),
    ({"format_rules": "renpy-text-v4", "self_closing_custom_tags": ["w"]}, False),
    ({"format_rules": "renpy-text-v4", "self_closing_custom_tags": ["bad-name"]}, False),
    ({"format_rules": "renpy-text-v4", "self_closing_custom_tags": [5]}, False),
], ids=["listed", "empty", "v3-without", "v3-with-list", "v4-missing", "not-a-list",
        "too-many", "unsorted", "duplicate", "built-in", "invalid-name", "not-a-string"])
def test_package_manifest_tag_list_is_required_exactly_under_v4(native, accepted) -> None:
    from unitytranslator.renpy_package import _self_closing_tags

    package: dict = {}
    if not accepted:
        with pytest.raises(ValueError, match="stale"):
            _self_closing_tags(native, package)
        return
    _self_closing_tags(native, package)
    assert package.get("self_closing_custom_tags") == native.get("self_closing_custom_tags")
