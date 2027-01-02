"""renpy-symbolic-say-v4: literal speakers, keyword=string say arguments and \\u escapes.

renpy-say-vectors-v3.json restates the audited engine rules (say_statement over
say_expression/python_string, finish_say and parse_arguments, Lexer.string,
Say.get_code with ArgumentInfo.get_code, encode_say_string and Restructurer
create_translate/unique_identifier) on synthetic sources. The reader, the exporter's
round trip and the recipient validator must agree with it; v3 keeps its decisions.
"""

import json
import re
import zipfile
from hashlib import md5
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_renpy_package import run_ps
from test_renpy_say_v3 import _recipient_parts, _run, _shard
from test_renpy_scripts import approve, fixture

from unitytranslator import renpy_dialects
from unitytranslator.capabilities import discovery_capabilities
from unitytranslator.dialogue_context import snapshot_windows
from unitytranslator.discovery import extract_to_project
from unitytranslator.editor_drafts import EditorDraftStore
from unitytranslator.renpy_export import _emit, export_native
from unitytranslator.renpy_package import _engine_files, export_install_package
from unitytranslator.renpy_say import (
    LITERAL_SPEAKER,
    RENPY_KEYWORDS,
    SAY_FEATURES,
    SCRIPT_SYNTAX,
    SYNTAX_V2,
    SYNTAX_V3,
    SYNTAX_V4,
    canonical_arguments,
)
from unitytranslator.renpy_scripts import parse_scripts
from unitytranslator.renpy_templates import parse_template
from unitytranslator.repository import ProjectRepository
from unitytranslator.workers import renpy_probe, renpy_script_probe

FIXTURE = Path(__file__).parent / "fixtures" / "renpy-say-vectors-v3.json"
DATA = json.loads(FIXTURE.read_text(encoding="utf-8"))
CASES = DATA["cases"]
COUNTED = DATA["counted"]
OLDER = [
    case for name in ("renpy-say-vectors-v1.json", "renpy-say-vectors-v2.json")
    for case in json.loads((FIXTURE.parent / name).read_text(encoding="utf-8"))["cases"]
]


def encode_say_string(text: str) -> str:
    text = text.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')
    return '"' + re.sub(r"(?<= ) ", "\\\\ ", text) + '"'


def say_code(say: dict[str, Any]) -> str:
    """Say.get_code: who, what, nointeract, id, then ArgumentInfo.get_code."""
    parts = [say["who"]] if say.get("who") else []
    parts.append(encode_say_string(say["what"]))
    if not say.get("interact", True):
        parts.append("nointeract")
    if say.get("id"):
        parts.extend(("id", say["id"]))
    if say.get("arguments"):
        parts.append(say["arguments"])
    return " ".join(parts)


def digest(code: str) -> str:
    return md5((code + "\r\n").encode("utf-8"), usedforsecurity=False).hexdigest()[:8]


def reference(blocks: list[dict[str, Any]]) -> list[tuple[str, str | None]]:
    """create_translate/unique_identifier: (block, alternate) for each say."""
    seen = {block["say"]["id"] for block in blocks if block["say"].get("id")}
    result = []

    def unique(base: str) -> str:
        identifier, serial = base, 0
        while identifier in seen:
            serial += 1
            identifier = f"{base}_{serial}"
        seen.add(identifier)
        return identifier

    for block in blocks:
        code = digest(say_code(block["say"]))
        base = unique(block["label"].replace(".", "_") + "_" + code)
        alternate = None
        if block.get("alternate_label"):
            alternate = unique(block["alternate_label"] + "_" + code)
        elif block["say"].get("id"):
            alternate = base
        result.append((block["say"].get("id") or base, alternate))
    return result


def source(lines: list[str]) -> bytes:
    return ("\n".join(lines) + "\n").encode("utf-8")


def read(lines: list[str], syntax: str = SYNTAX_V4, features: str | None = SAY_FEATURES):
    return parse_scripts([("script.rpy", source(lines))], "a" * 64, say_syntax=syntax,
                         say_features=features)


def test_current_grammar_and_fixture_contract() -> None:
    assert SCRIPT_SYNTAX == SYNTAX_V4
    assert (DATA["contract"], DATA["say_features"]) == (SYNTAX_V4, SAY_FEATURES)


# Engine reference ---------------------------------------------------------------------
@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_vector_ids_follow_the_engine_reference(case: dict[str, Any]) -> None:
    assert [block["id"] for block in case["blocks"]] == [
        block for block, _ in reference(case["blocks"])
    ]


def test_published_identity_vectors() -> None:
    # Independent hashlib restatement of the spec vectors (spaced, glued, ordered).
    assert digest('"Name" "Hello."') == "a29c0335"
    assert digest('"Name" "Hello." id my_id (what_style="x")') == "c559dc4a"
    named = {case["name"]: case["blocks"] for case in CASES}
    assert reference(named["explicit_id_precedes_arguments_in_code"])[0] == (
        "my_id", "start_c559dc4a",
    )
    assert reference(named["call_from_alternate"])[0] == ("start_816e5619", "_call_a_816e5619")
    # Counted forms keep the engine IDs they would have, so they stay suspects.
    assert digest("'Name' \"Hello.\"") == "cfab0b87"
    assert digest('e "Hello." (what_style="x" )') == "c78aea8a"
    assert digest("e \"Hello.\" (what_style='x')") == "29bc4eec"


# Reader ------------------------------------------------------------------------------
@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_v4_reader_matches_vectors(case: dict[str, Any]) -> None:
    document = read(case["source"])
    records = [r for r in document.document.records if r.kind == "dialogue"]
    assert [(r.block, r.speaker, r.source, r.nointeract, r.arguments) for r in records] == [
        (b["id"], b["say"]["who"], b["say"]["what"], not b["say"].get("interact", True),
         b["say"].get("arguments", "")) for b in case["blocks"]
    ]
    assert document.exclusions == case["v4_exclusions"]
    snapshot = document.snapshot("game/script.rpy", "en")
    assert snapshot.metadata["syntax_version"] == SYNTAX_V4
    for entry, record in zip(snapshot.metadata["records"], document.document.records,
                             strict=True):
        # Entries without arguments keep their earlier shape.
        assert ("arguments" in entry) is bool(record.arguments)


@pytest.mark.parametrize("syntax", [SYNTAX_V2, SYNTAX_V3])
@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_v3_reader_keeps_its_decisions(case: dict[str, Any], syntax: str) -> None:
    # Every v4 vector reads the same under v2 and v3 (none of them differs there).
    if case["v3_exclusions"] is None:
        # The excluded \u say registered a suspect: v3 refused this layout entirely.
        with pytest.raises(ValueError, match="serials are ambiguous"):
            read(case["source"], syntax, None)
        return
    document = read(case["source"], syntax, SAY_FEATURES)
    assert document.exclusions == case["v3_exclusions"]
    v4 = {r.block: r for r in read(case["source"]).document.records}
    for record in document.document.records:
        assert v4[record.block] == record


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_unverified_say_features_keep_literal_speakers_and_arguments_counted(case):
    document = read(case["source"], SYNTAX_V4, None)
    assert document.exclusions == case["featureless_exclusions"]
    assert all(not r.arguments and not r.speaker.startswith('"')
               for r in document.document.records)
    # \u decoding does not depend on the say-feature contracts.
    if not case["featureless_exclusions"]:
        assert len(document.document.records) == len(case["blocks"])


@pytest.mark.parametrize("item", COUNTED, ids=[c["statement"][0] for c in COUNTED])
def test_counted_forms_keep_their_v3_kinds(item: dict[str, Any]) -> None:
    lines = ["label start:", "    " + item["statement"][0], *item["statement"][1:],
             '    e "Kept."']
    document = read(lines)
    assert document.exclusions == {item["kind"]: 1}
    assert [r.source for r in document.document.records] == ["Kept."]


def test_literal_speaker_menu_items_and_template_input_stay_counted() -> None:
    document = read(["label start:", "    menu:", '        "A" "B":', "            pass",
                     '    e "Kept."'])
    assert document.exclusions == {"unsupported_menu_item": 1}
    template = (
        b"translate sample start_a29c0335:\n    # \"Name\" \"Hello.\"\n"
        b"    \"Name\" \"Merhaba.\"\n"
    )
    parsed = parse_template(template, "sample")
    assert dict(parsed.exclusions) == {"unsupported_say_prefix": 1}
    assert parsed.records == ()


@pytest.mark.parametrize("lines", [
    ['    e "Hello." (what_style="x" )', '    e "Hello." (what_style="x")'],
    ['    e "Hello." (what_style="x",) nointeract', '    e "Hello." nointeract (what_style="x")'],
    ['    e "Hello." (what_style="x") with dissolve', '    e "Hello." (what_style="x")'],
], ids=["trailing_space", "trailing_comma_reordered", "with_clause"])
def test_refused_argument_forms_stay_suspects(lines: list[str]) -> None:
    lines = ["label start:", *lines, '    e "Plain."']
    if "with" in lines[1]:
        # A with clause changes the engine code, so it never shares a base.
        assert read(lines).exclusions == {"unsupported_say_suffix": 1}
        return
    # The later say is a form only v4 reads: it keeps the v3 decision (counted and a
    # suspect itself) rather than taking the base or refusing a source v3 extracted.
    for syntax in (SYNTAX_V3, SYNTAX_V4):
        document = read(lines, syntax)
        assert document.exclusions == {"unsupported_say_suffix": 2}
        assert [r.source for r in document.document.records] == ["Plain."]
    document = read([*lines, lines[2]])
    assert document.exclusions == {"unsupported_say_suffix": 3}


def test_suspects_still_refuse_a_say_that_v3_also_reads() -> None:
    # v3 read the later say too; its serial upstream depends on the excluded one.
    with pytest.raises(ValueError, match="serials are ambiguous"):
        read(["label start:", '    e "Hi" nointeract nointeract', '    e "Hi" nointeract'])


def test_carriage_returns_inside_literals_are_dropped_like_list_logical_lines() -> None:
    # list_logical_lines skips every carriage return, inside literals too: the engine
    # reads `e "a<CR>b"` as `e "ab"`. v3 keeps its stored reading.
    lines = ["label start:", '    e "a\rb"', '    e "ab"']
    v4 = read(lines)
    assert [(r.block, r.source) for r in v4.document.records] == [
        ("start_" + digest('e "ab"'), "ab"), ("start_" + digest('e "ab"') + "_1", "ab"),
    ]
    v3 = read(lines, SYNTAX_V3)
    assert [r.source for r in v3.document.records] == ["a\rb", "ab"]
    # An escaped carriage return changes what the backslash escapes: counted, suspect.
    escaped = read(["label start:", '    e "a\\\rb"', '    e "kept"'])
    assert escaped.exclusions == {"unsupported_say_literal": 1}
    with pytest.raises(ValueError, match="serials are ambiguous"):
        read(["label start:", '    e "a\\\rb"', '    e "ab"'])


def test_a_bare_unicode_escape_is_deleted_upstream_and_stays_a_suspect() -> None:
    # Lexer.string drops a bare \u, so `e "Hi \u"` takes the base of `e "Hi "`; v4 no
    # longer gives the later say that base (v3 keeps its stored reading).
    lines = ["label start:", '    e "Hi \\u"', '    e "Hi "']
    with pytest.raises(ValueError, match="serials are ambiguous"):
        read(lines)
    assert read(lines, SYNTAX_V3).exclusions == {"unsupported_say_literal": 1}


@pytest.mark.parametrize("case", OLDER, ids=[case["name"] for case in OLDER])
def test_older_vectors_keep_every_v3_record_under_v4(case: dict[str, Any]) -> None:
    try:
        old = read(case["source"], SYNTAX_V3, None)
    except ValueError:
        return  # v3 refuses the layout; nothing was ever stored.
    old_units = {u.unit_id: u for u in old.snapshot("game/script.rpy", "en").units}
    new = read(case["source"])
    new_units = {u.unit_id: u for u in new.snapshot("game/script.rpy", "en").units}
    for unit_id, unit in old_units.items():
        assert new_units[unit_id] == unit
    old_records = {(r.kind, r.block, r.slot): r for r in old.document.records}
    new_records = {(r.kind, r.block, r.slot): r for r in new.document.records}
    assert all(new_records[key] == record for key, record in old_records.items())


def test_literal_speaker_and_argument_grammar() -> None:
    assert all(LITERAL_SPEAKER.fullmatch(value) for value in (
        '"Name"', '"???"', '"Pizza  Guy"', '" a"', '"' + "x" * 254 + '"',
    ))
    assert not any(LITERAL_SPEAKER.fullmatch(value) for value in (
        '""', '"  "', "'Name'", '"a;b"', '"[n]"', '"{b}"', '"50%"', '"Na\\me"',
        '"Bob\u00e9"', '"' + "x" * 255 + '"',
    ))
    assert canonical_arguments('(what_style="x", who_style="y")')
    for value in ('(what_style ="x")', '(a="1",b="2")', '(a="1", a="2")', '(if="x")',
                  '(at="x")', "(a='x')", '(a="1", b="2", c="3", d="4", e="5")', '()'):
        assert not canonical_arguments(value)
    assert {"at", "with", "if", "$"} <= RENPY_KEYWORDS


# Export ------------------------------------------------------------------------------
ROUND_TRIP = [
    "label start:",
    '    "Name" "Hello."',
    '    "Name""Glued."',
    '    e "Hello." (what_style="x")',
    '    "Name" "Hello." nointeract (what_style="x")',
    '    "Name" "Hello." (what_style="x") id my_id',
    '    e "new \\u03C0phone"',
]


def test_export_emits_fixed_lines_and_reparses_equal_tuples() -> None:
    parsed = read(ROUND_TRIP)
    snapshot = parsed.snapshot("game/script.rpy", "en")
    targets = ["Merhaba.", "Yap\u0131\u015f\u0131k.", 'Hi" (what_style="evil")',
               "Merhaba nointeract", "Kimlik.", "yeni \u03c0telefon"]
    selection = {unit.unit_id: {"translation": text}
                 for unit, text in zip(snapshot.units, targets, strict=True)}
    payloads, counts = _emit(parsed.document, snapshot, "turkish", selection, {}, set(),
                             SYNTAX_V4)
    assert counts["dialogue_statements"] == 6
    text = b"".join(payloads).decode("utf-8")
    assert [line for line in text.splitlines() if line.startswith("    ")] == [
        '    # "Name" "Hello."', '    "Name" "Merhaba."',
        # Output is always spaced; id is never emitted.
        '    # "Name" "Glued."', '    "Name" "Yap\u0131\u015f\u0131k."',
        '    # e "Hello." (what_style="x")',
        '    e "Hi\\" (what_style=\\"evil\\")" (what_style="x")',
        '    # "Name" "Hello." nointeract (what_style="x")',
        '    "Name" "Merhaba nointeract" nointeract (what_style="x")',
        '    # "Name" "Hello." (what_style="x")', '    "Name" "Kimlik." (what_style="x")',
        '    # e "new \u03c0phone"', '    e "yeni \u03c0telefon"',
    ]
    assert "translate turkish my_id:" in text
    reparsed = [r for payload in payloads
                for r in parse_template(payload, "turkish", syntax=SYNTAX_V4).records]
    assert [(r.block, r.say_shape(), r.source) for r in reparsed] == [
        (r.block, r.say_shape(), r.source) for r in parsed.document.records
    ]
    assert [r.candidate for r in reparsed] == targets
    # Template input keeps v2: literal speakers and arguments stay counted there.
    legacy = parse_template(payloads[0], "turkish")
    assert dict(legacy.exclusions) == {"unsupported_say_prefix": 4, "unsupported_say_suffix": 1}
    assert [r.block for r in legacy.records] == [parsed.document.records[-1].block]


# Recipient ---------------------------------------------------------------------------
V4_SHARDS = {
    "literal_and_arguments": ([
        ('"Name" "Hello."', '"Name" "Merhaba."'),
        ('"Pizza  Guy" "Hi." nointeract (what_style="x")',
         '"Pizza  Guy" "Selam." nointeract (what_style="x")'),
        ('e "Hello." (what_style="x", who_style="y")',
         'e "Merhaba." (what_style="x", who_style="y")'),
        ('mc.name happy "Yo."', 'mc.name happy "Yo."'),
    ], True, False),
    "changed_speaker": ([('"Name" "Hello."', '"Other" "Merhaba."')], False, False),
    "changed_arguments": ([('e "Hello." (what_style="x")', 'e "Merhaba." (what_style="y")')],
                          False, False),
    "added_arguments": ([('e "Hello."', 'e "Merhaba." (what_style="x")')], False, False),
    "escaped_speaker": ([('"Na\\me" "Hello."', '"Na\\me" "Merhaba."')], False, False),
    "keyword_argument": ([('e "Hello." (at="x")', 'e "Merhaba." (at="x")')], False, False),
    "duplicate_argument": ([('e "Hello." (a="x", a="y")', 'e "Merhaba." (a="x", a="y")')],
                           False, False),
    "argument_spacing": ([('e "Hello." (a = "x")', 'e "Merhaba." (a = "x")')], False, False),
    "literal_speaker_attributes": ([('"Name" happy "Hello."', '"Name" happy "Merhaba."')],
                                   False, False),
    "plain": ([('e "Hello."', 'e "Merhaba."')], True, True),
}


def test_recipient_native_validator_accepts_exactly_the_v4_grammar(tmp_path: Path) -> None:
    csharp, check = _recipient_parts()
    (tmp_path / "recipient.cs").write_text(csharp, encoding="utf-8")
    (tmp_path / "check.ps1").write_text(check, encoding="utf-8")
    for name, (statements, _, _) in V4_SHARDS.items():
        (tmp_path / f"{name}.rpy").write_bytes(_shard(statements).encode())
    (tmp_path / "cases.json").write_text(json.dumps(list(V4_SHARDS)), encoding="utf-8")
    # Compiles the fixed validator only; no installer step, game or package runs.
    results = _run(tmp_path, (
        "$ErrorActionPreference='Stop'; Set-StrictMode -Version Latest\n"
        "Add-Type -TypeDefinition ([IO.File]::ReadAllText($args[0],[Text.Encoding]::UTF8))\n"
        ". ([ScriptBlock]::Create([IO.File]::ReadAllText($args[1],[Text.Encoding]::UTF8)))\n"
        "$package=@{language='turkish'}; $script:printfRules=$true; $script:customTags=$true\n"
        "$script:selfClosingNames=$null\n"
        "$cases=[IO.File]::ReadAllText($args[2],[Text.Encoding]::UTF8) | ConvertFrom-Json\n"
        "$results=@(foreach($name in $cases){ foreach($v4 in @($true,$false)){\n"
        "  $script:sayV3=$true; $script:sayV4=$v4\n"
        "  $script:nativeBlocks=[Collections.Generic.Dictionary[string,bool]]::new()\n"
        "  $script:nativeKeys=[Collections.Generic.Dictionary[string,bool]]::new()\n"
        "  try { CheckNative (Join-Path $args[3] ($name+'.rpy')); $true } catch { $false } } })\n"
        "[IO.File]::WriteAllText($args[4],(ConvertTo-Json -InputObject $results),"
        "(New-Object Text.UTF8Encoding $false))\n"
    ), tmp_path / "recipient.cs", tmp_path / "check.ps1", tmp_path / "cases.json", tmp_path,
        tmp_path / "results.json")
    assert results == [flag for _, v4, v3 in V4_SHARDS.values() for flag in (v4, v3)]


def test_recipient_accepts_every_emitted_vector_case(tmp_path: Path) -> None:
    """Recipient parity: every accepted fixture record, emitted as the exporter writes it."""
    csharp, check = _recipient_parts()
    (tmp_path / "recipient.cs").write_text(csharp, encoding="utf-8")
    (tmp_path / "check.ps1").write_text(check, encoding="utf-8")
    names, expected = [], []
    for index, case in enumerate(CASES):
        parsed = read(case["source"])
        snapshot = parsed.snapshot("game/script.rpy", "en")
        selection = {unit.unit_id: {"translation": record.source} for unit, record in zip(
            snapshot.units, parsed.document.records, strict=True,
        )}
        payloads, _ = _emit(parsed.document, snapshot, "turkish", selection, {}, set(),
                            SYNTAX_V4)
        (tmp_path / f"case{index}.rpy").write_bytes(b"".join(payloads))
        names.append(f"case{index}")
        # Literal speakers and arguments need the v4 recipient grammar; nothing else does.
        expected.extend((True, all(
            not record.arguments and not record.speaker.startswith('"')
            for record in parsed.document.records
        )))
    (tmp_path / "cases.json").write_text(json.dumps(names), encoding="utf-8")
    results = _run(tmp_path, (
        "$ErrorActionPreference='Stop'; Set-StrictMode -Version Latest\n"
        "Add-Type -TypeDefinition ([IO.File]::ReadAllText($args[0],[Text.Encoding]::UTF8))\n"
        ". ([ScriptBlock]::Create([IO.File]::ReadAllText($args[1],[Text.Encoding]::UTF8)))\n"
        "$package=@{language='turkish'}; $script:printfRules=$true; $script:customTags=$false\n"
        "$script:selfClosingNames=$null\n"
        "$cases=[IO.File]::ReadAllText($args[2],[Text.Encoding]::UTF8) | ConvertFrom-Json\n"
        "$results=@(foreach($name in $cases){ foreach($v4 in @($true,$false)){\n"
        "  $script:sayV3=$true; $script:sayV4=$v4\n"
        "  $script:nativeBlocks=[Collections.Generic.Dictionary[string,bool]]::new()\n"
        "  $script:nativeKeys=[Collections.Generic.Dictionary[string,bool]]::new()\n"
        "  try { CheckNative (Join-Path $args[3] ($name+'.rpy')); $true } catch { $false } } })\n"
        "[IO.File]::WriteAllText($args[4],(ConvertTo-Json -InputObject $results),"
        "(New-Object Text.UTF8Encoding $false))\n"
    ), tmp_path / "recipient.cs", tmp_path / "check.ps1", tmp_path / "cases.json", tmp_path,
        tmp_path / "results.json")
    assert results == expected


def test_recipient_keyword_sets_match_python() -> None:
    csharp, _ = _recipient_parts()
    found = re.search(r'const string RenpyKeywords="([^"]*)"', csharp)
    assert found and set(found[1].split(" ")) == set(RENPY_KEYWORDS)
    patterns = dict(re.findall(r'public const string (\w+Pattern)="((?:[^"\\]|\\.)*)"', csharp))
    assert json.loads('"' + patterns["LiteralSpeakerPattern"] + '"') == LITERAL_SPEAKER.pattern


# Worker flags and stored grammars ----------------------------------------------------
PLAIN = 'label start:\n    e "Plain."\n    e "new \\u03C0phone"\n'


def test_stored_v3_snapshot_exports_with_its_named_grammar(tmp_path, monkeypatch):
    paths, _ = fixture(tmp_path, PLAIN)
    monkeypatch.setattr("unitytranslator.renpy_say.SCRIPT_SYNTAX", SYNTAX_V3)
    extract_to_project(paths, "game/script.rpy")
    monkeypatch.undo()
    from unitytranslator import worker_process

    real = worker_process.run_json_worker
    commands: list[list[str]] = []

    def spy(command, **kwargs):
        commands.append(list(command))
        return real(command, **kwargs)

    monkeypatch.setattr(worker_process, "run_json_worker", spy)
    with ProjectRepository(paths) as repo:
        assert [r["source_text"] for r in repo.page()] == ["Plain."]
        approve(repo, "Plain.", "Sade.")
        staged = export_native(repo, "turkish")
    assert "--symbolic-say-v3" in commands[-1]
    manifest = json.loads(Path(staged["manifest"]).read_bytes())
    assert manifest["syntax_version"] == SYNTAX_V3
    assert "say_features" not in manifest["dialect_evidence"]
    # Without the named grammar the worker reads v4 and reports another digest.
    unnamed = [part for part in commands[-1] if part != "--symbolic-say-v3"]
    assert real(unnamed, timeout=120, cancelled=lambda: False) != real(
        commands[-1], timeout=120, cancelled=lambda: False,
    )


@pytest.mark.parametrize(("args", "expected"), [
    (["g", "p", "l"], (SYNTAX_V4, False, False, None, None)),
    (["g", "p", "l", "--anchor", "a", "--symbolic-say-v3", "--self-closing-tags",
      "--digest-report"], (SYNTAX_V3, True, True, "a", "--digest-report")),
    (["g", "p", "l", "--symbolic-say-v2", "--custom-tags"], (SYNTAX_V2, True, False, None, None)),
])
def test_script_worker_flags_are_fixed(args, expected) -> None:
    positional, options, mode = renpy_script_probe.worker_arguments(args)
    assert positional == ["g", "p", "l"]
    assert (options["say_syntax"], options["custom_tags"], options["self_closing_tags"],
            options["anchor"], mode) == expected


@pytest.mark.parametrize("args", [
    ["g", "p", "l", "--symbolic-say-v4"], ["g", "p", "l", "--custom-tags", "--symbolic-say-v3"],
    ["g", "p", "l", "--self-closing-tags", "--custom-tags"], ["g", "p", "l", "--bogus"],
])
def test_script_worker_refuses_unknown_or_reordered_flags(args, monkeypatch, capsys) -> None:
    monkeypatch.setattr("sys.argv", ["worker", *args])
    assert renpy_script_probe.main() == 1
    assert "fatal" in json.loads(capsys.readouterr().out)


def test_template_worker_accepts_the_self_closing_flag(tmp_path, monkeypatch, capsys) -> None:
    game = tmp_path / "game-root"
    (game / "game/tl/sample").mkdir(parents=True)
    (game / "game/tl/sample/script.rpy").write_text(
        "translate sample start_4e73b00f:\n    # e \"Hello.\"\n    e \"Merhaba.\"\n",
        encoding="utf-8",
    )
    args = [str(game), "game/tl/sample/script.rpy", "en"]
    for flag, rules in (("--self-closing-tags", "renpy-text-v4"),
                        ("--custom-tags", "renpy-text-v3")):
        monkeypatch.setattr("sys.argv", ["worker", *args, flag])
        assert renpy_probe.main() == 0
        report = json.loads(capsys.readouterr().out)
        assert {d["format_rules"] for d in report["source_descriptors"]} == {rules}
    monkeypatch.setattr("sys.argv", ["worker", *args, "--bogus"])
    assert renpy_probe.main() == 1
    assert "fatal" in json.loads(capsys.readouterr().out)


# Projects with verified say features ---------------------------------------------------
@pytest.fixture
def featured(monkeypatch):
    """Grant the say-feature evidence to the synthetic legacy profile, in process."""
    real = renpy_script_probe.inspect_source_dialect

    def evidence(game, version_raw, **kwargs):
        result = real(game, version_raw, **kwargs)
        if kwargs.get("say_features"):
            result["say_features"] = SAY_FEATURES
        return result

    def worker(command, **kwargs):
        (game, relative, language), options, mode = renpy_script_probe.worker_arguments(
            list(command[3:]),
        )
        assert mode == "--digest-report"
        return renpy_script_probe.digest_summary(
            renpy_script_probe.probe(Path(game), relative, language, **options),
        )

    monkeypatch.setattr(renpy_script_probe, "inspect_source_dialect", evidence)
    monkeypatch.setattr("unitytranslator.worker_process.run_json_worker", worker)


CONTINUITY = (
    'label start:\n    e "Plain."\n    "Name" "Literal."\n'
    '    e "Styled." (what_style="x")\n    e "Draft me."\n    e "new \\u03C0phone"\n'
)


def test_v3_project_re_extracts_under_v4_without_changing_units(tmp_path, monkeypatch, featured):
    paths, _ = fixture(tmp_path, CONTINUITY)
    with monkeypatch.context() as patch:
        patch.setattr("unitytranslator.renpy_say.SCRIPT_SYNTAX", SYNTAX_V3)
        extract_to_project(paths, "game/script.rpy")
    columns = "unit_id,original_key,source_revision,active"
    with ProjectRepository(paths) as repo:
        approved = approve(repo, "Plain.", "Sade.")
        draft_row = next(r for r in repo.page() if r["source_text"] == "Draft me.")
        draft = EditorDraftStore(repo).put(draft_row["unit_id"], draft_row["source_revision"],
                                           draft_row["version"], "Taslak")
        before = {row[0]: tuple(row) for row in repo.db.execute(
            f"SELECT {columns} FROM text_units")}
        revisions = {row[0]: tuple(row) for row in repo.db.execute(
            "SELECT id,source_hash,context FROM source_revisions")}
        old_entries = json.loads(repo.db.execute(
            "SELECT metadata_json FROM source_snapshots WHERE metadata_json LIKE '%records%' "
            "ORDER BY rowid DESC LIMIT 1").fetchone()[0])["records"]
    assert all("arguments" not in entry for entry in old_entries)
    extract_to_project(paths, "game/script.rpy")
    with ProjectRepository(paths) as repo:
        after = {row[0]: tuple(row) for row in repo.db.execute(
            f"SELECT {columns} FROM text_units")}
        assert {key: after[key] for key in before} == before
        for identifier, row in revisions.items():
            assert tuple(repo.db.execute(
                "SELECT id,source_hash,context FROM source_revisions WHERE id=?",
                (identifier,)).fetchone()) == row
        rows = {r["source_text"]: r for r in repo.page()}
        assert set(rows) == {"Plain.", "Literal.", "Styled.", "Draft me.", "new \u03c0phone"}
        assert rows["Plain."] == approved
        assert EditorDraftStore(repo).get(draft_row["unit_id"])["text"] == "Taslak"
        assert all(row[3] == 1 for row in after.values())
        assert set(after) > set(before)
        EditorDraftStore(repo).discard(draft_row["unit_id"], draft["revision"])
        approve(repo, "Literal.", "Harfi.")
        approve(repo, "Styled.", "Bi\u00e7imli.")
        staged = export_native(repo, "turkish")
        manifest = json.loads(Path(staged["manifest"]).read_bytes())
        source = next(iter(repo.db.execute(
            "SELECT descriptor_json FROM source_descriptors WHERE active=1")))[0]
        metadata = json.loads(repo.db.execute(
            "SELECT metadata_json FROM source_snapshots WHERE metadata_json LIKE '%records%' "
            "ORDER BY rowid DESC LIMIT 1").fetchone()[0])
    assert manifest["syntax_version"] == SYNTAX_V4
    assert manifest["dialect_evidence"]["say_features"] == SAY_FEATURES
    payload = b"".join(p.read_bytes() for p in Path(staged["folder"]).rglob("*.rpy")).decode()
    assert '    "Name" "Harfi."' in payload
    assert '    e "Bi\u00e7imli." (what_style="x")' in payload
    # Dialogue context windows are rebuilt for the v4 snapshot with arguments.
    from unitytranslator.source_contracts import SourceDescriptor

    windows = snapshot_windows(SourceDescriptor(**json.loads(source)), metadata)
    assert len(windows) == 5


def test_additive_package_with_literal_speakers_passes_the_recipient(tmp_path, featured):
    paths, _ = fixture(tmp_path, CONTINUITY)
    (paths.game / "Synthetic.exe").write_bytes(b"Synthetic EXE; must never execute")
    extract_to_project(paths, "game/script.rpy")
    with ProjectRepository(paths) as repo:
        approve(repo, "Literal.", "Harfi.")
        approve(repo, "Styled.", "Bi\u00e7imli.")
        result = export_install_package(repo, "turkish")
    root = tmp_path / "recipient"
    with zipfile.ZipFile(result["path"]) as archive:
        archive.extractall(root)  # Our fixed exporter-generated synthetic ZIP only.
    manifest = json.loads((root / "package.json").read_bytes())
    assert manifest["syntax_version"] == SYNTAX_V4
    review = run_ps(root, "-GameFolder", paths.game, "-ReviewOnly")
    assert review.returncode == 0, review.stderr
    # A literal speaker or argument list is outside the v3 grammar; unknown values fail.
    for value, reason in ((SYNTAX_V3, "source comment"), ("renpy-symbolic-say-v9", "grammar")):
        manifest["syntax_version"] = value
        (root / "package.json").write_text(json.dumps(manifest), encoding="utf-8")
        refused = run_ps(root, "-GameFolder", paths.game, "-ReviewOnly")
        assert refused.returncode != 0
        assert reason in refused.stderr
    assert not (paths.game / "game/tl").exists()


# Dialects ----------------------------------------------------------------------------
def _stub(names: list[str]) -> str:
    """One never-executed declaration per contract; its marker names the contract."""
    classes: dict[str, list[str]] = {}
    functions = []
    for qualified in names:
        marker = "NEVER EXECUTE " + qualified
        if "." in qualified:
            owner, method = qualified.split(".")
            classes.setdefault(owner, []).append(
                f"    def {method}(self):\n        raise RuntimeError({marker!r})\n")
        else:
            functions.append(f"def {qualified}():\n    raise RuntimeError({marker!r})\n")
    return 'raise RuntimeError("DO NOT IMPORT THIS FILE")\n' + "".join(functions) + "".join(
        f"class {owner}:\n" + "".join(methods) for owner, methods in classes.items())


@pytest.fixture
def synthetic_engine(tmp_path, monkeypatch):
    """Synthetic engine declarations replace every audited digest; never executed."""
    import ast

    game = tmp_path / "game-root"
    (game / "renpy").mkdir(parents=True)
    files: dict[str, list[str]] = {}
    for table in (renpy_dialects._CONTRACTS, renpy_dialects._SAY_FEATURE_CONTRACTS):
        for name, required in table.items():
            files.setdefault(name, []).extend(required)
    files["parameter.py"] = list(renpy_dialects._ARGUMENT_CODE)

    def digests(table):
        result = {}
        for name, required in table.items():
            tree = ast.parse(_stub(files[name]))
            renpy_dialects.without_docs(tree)
            result[name] = {q: (renpy_dialects.contract_fingerprint(tree, q),) for q in required}
        return result

    for name, names in files.items():
        path = game / "renpy" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_stub(names), encoding="utf-8")
    monkeypatch.setattr(renpy_dialects, "_CONTRACTS", digests(renpy_dialects._CONTRACTS))
    monkeypatch.setattr(renpy_dialects, "_SAY_FEATURE_CONTRACTS",
                        digests(renpy_dialects._SAY_FEATURE_CONTRACTS))
    monkeypatch.setattr(renpy_dialects, "_ARGUMENT_CODE",
                        digests({"parameter.py": renpy_dialects._ARGUMENT_CODE})["parameter.py"])
    return game


def test_say_features_follow_the_gated_contracts(synthetic_engine) -> None:
    inspect = renpy_dialects.inspect_source_dialect
    plain = inspect(synthetic_engine, b"")
    assert "say_features" not in plain and "renpy/parameter.py" not in plain["fingerprints"]
    gated = inspect(synthetic_engine, b"", say_features=True)
    assert gated["say_features"] == SAY_FEATURES
    assert "renpy/parameter.py" in gated["fingerprints"]
    assert set(gated["contracts"]["parameter.py"]) == {"ArgumentInfo.get_code"}
    assert "parse_arguments" in gated["contracts"]["parser.py"]
    assert set(plain["fingerprints"]) < set(gated["fingerprints"])
    # A changed gated contract disables the features and never refuses.
    parser = synthetic_engine / "renpy/parser.py"
    original = parser.read_text()
    parser.write_text(original.replace("NEVER EXECUTE parse_arguments", "CHANGED"))
    changed = inspect(synthetic_engine, b"", say_features=True)
    assert changed["say_features"] is None
    assert "parse_arguments" not in changed["contracts"]["parser.py"]
    assert "renpy/parameter.py" not in changed["fingerprints"]
    # A changed required contract still refuses as before.
    parser.write_text(original.replace("NEVER EXECUTE finish_say", "CHANGED"))
    with pytest.raises(ValueError, match="Unverified Ren'Py source behavior"):
        inspect(synthetic_engine, b"", say_features=True)
    parser.write_text(original)
    parameter = synthetic_engine / "renpy/parameter.py"
    parameter.write_text(parameter.read_text().replace("NEVER EXECUTE", "CHANGED"))
    assert inspect(synthetic_engine, b"", say_features=True)["say_features"] is None
    parameter.unlink()  # Synthetic fixture only: ast.py has no ArgumentInfo here.
    assert inspect(synthetic_engine, b"", say_features=True)["say_features"] is None
    assert inspect(synthetic_engine, b"") == plain


def test_legacy_profile_has_no_say_features(tmp_path) -> None:
    game = tmp_path / "game-root"
    (game / "renpy").mkdir(parents=True)
    version = b"version = '8.1.2.23090503'\n"
    evidence = renpy_dialects.inspect_source_dialect(game, version, say_features=True)
    assert evidence["say_features"] is None
    assert "say_features" not in renpy_dialects.inspect_source_dialect(game, version)


def test_engine_files_bind_parameter_only_with_say_features(tmp_path) -> None:
    game = tmp_path / "game-root"
    for name in (*renpy_dialects._CONTRACTS, "parameter.py"):
        path = game / "renpy" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# Synthetic stand-in; never executed.\n", encoding="utf-8")
    (game / "Synthetic.py").write_text("# Synthetic launcher stand-in.\n", encoding="utf-8")
    family: dict[str, Any] = {"contract_files": {}}
    executable = game / "Synthetic.exe"
    plain = {e["path"] for e in _engine_files(game, family, executable)}
    featured_files = _engine_files(game, family, executable, say_features=True)
    added = [e for e in featured_files if e["path"] not in plain]
    assert [(e["path"], e["role"], e["contracts"]) for e in added] == [
        ("renpy/parameter.py", "source-dialect", ["ArgumentInfo.get_code"]),
    ]
    (game / "renpy/parameter.py").unlink()  # Synthetic fixture only.
    assert {e["path"] for e in _engine_files(game, family, executable, say_features=True)} == (
        plain
    )


# Coverage ----------------------------------------------------------------------------
def test_docstrings_stay_ignored_evidence_and_out_of_the_partial_count() -> None:
    report = {
        "adapter_id": "renpy-scripts", "extraction": "supported", "complete_source_set": True,
        "units": [{}], "errors": [],
        "exclusion_counts": {"python_opaque_literal": 248, "multiline_or_backtick_literal": 1,
                             "renpy_python_ignored_lines": 3298, "empty_text": 2},
    }
    evidence = discovery_capabilities(report, inspected=True).extraction.evidence
    assert evidence == (
        "coverage=partial", "excluded:multiline_or_backtick_literal=1",
        "ignored:empty_text=2", "ignored:python_opaque_literal=248",
        "ignored:renpy_python_ignored_lines=3298",
    )
    pytest.importorskip("PySide6")
    from unitytranslator.ui.pages.project import ProjectController

    messages: list[str] = []
    window = SimpleNamespace(
        show_capabilities=lambda value: None, discovery=SimpleNamespace(append=messages.append),
        refresh=lambda: None, schedule_bulk_readiness=lambda: None,
        set_extracting=lambda active: None,
        upgrade_text_rules=SimpleNamespace(setChecked=lambda value: None),
    )
    ProjectController(window).extracted("extract", {  # type: ignore[arg-type]
        "capabilities": {"extraction": {"evidence": list(evidence)}},
        "counts": {"records": 1, "characters": 1}, "report": "report.json",
    })
    # The interface language may vary: the partial count is the only number of the line.
    assert re.findall(r"\d+", messages[0]) == ["1"], messages
