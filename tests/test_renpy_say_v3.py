"""renpy-symbolic-say-v3: dotted, indexed and glued speakers and call-from/label spacing.

renpy-say-vectors-v2.json restates the audited engine rules (lexer.say_expression over
simple_expression, Say.get_code, encode_say_string, Restructurer create_translate and
unique_identifier, call/label statements and logical-line munging) on synthetic sources.
The reader, the exporter's round trip and the recipient validator must agree with it;
renpy-symbolic-say-v2 keeps its earlier decisions.
"""

import json
import keyword
import re
import shutil
import sqlite3
import subprocess
import sys
import zipfile
from hashlib import md5, sha256
from pathlib import Path
from typing import Any

import pytest
from test_renpy_package import run_ps
from test_renpy_scripts import approve, fixture

from unitytranslator.discovery import extract_to_project
from unitytranslator.portable import PortableProject
from unitytranslator.recipient_scripts import installer_bytes
from unitytranslator.renpy_export import _emit, export_native
from unitytranslator.renpy_package import export_install_package
from unitytranslator.renpy_say import (
    RESERVED_V3,
    SCRIPT_SYNTAX,
    SYNTAX_V2,
    SYNTAX_V3,
    SYNTAX_V4,
    glued_speaker,
    speaker_expression,
    symbolic_prefix,
)
from unitytranslator.renpy_scripts import (
    MAX_OCCURRENCES,
    MAX_RECORDS,
    munge_filename,
    parse_scripts,
)
from unitytranslator.renpy_templates import parse_template
from unitytranslator.repository import ProjectRepository

FIXTURE = Path(__file__).parent / "fixtures" / "renpy-say-vectors-v2.json"
DATA = json.loads(FIXTURE.read_text(encoding="utf-8"))
CASES = DATA["cases"]
SPEAKERS = DATA["speakers"]


def encode_say_string(text: str) -> str:
    text = text.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')
    return '"' + re.sub(r"(?<= ) ", "\\\\ ", text) + '"'


def say_code(say: dict[str, Any]) -> str:
    parts = [say["who"]] if say.get("who") else []
    parts.extend(say.get("attributes", ()))
    parts.append(encode_say_string(say["what"]))
    if not say.get("interact", True):
        parts.append("nointeract")
    return " ".join(parts)


def reference_ids(blocks: list[dict[str, Any]]) -> list[str]:
    seen: set[str] = set()
    result = []
    for block in blocks:
        digest = md5(
            (say_code(block["say"]) + "\r\n").encode(), usedforsecurity=False,
        ).hexdigest()[:8]
        base = block["label"].replace(".", "_") + "_" + digest
        identifier, serial = base, 0
        while identifier in seen:
            serial += 1
            identifier = f"{base}_{serial}"
        seen.add(identifier)
        result.append(identifier)
    return result


def source(case: dict[str, Any]) -> bytes:
    return ("\n".join(case["source"]) + "\n").encode("utf-8")


def test_current_original_source_grammar_is_v4() -> None:
    # renpy-symbolic-say-v4 keeps every v3 decision (tests/test_renpy_say_v4.py).
    assert SCRIPT_SYNTAX == SYNTAX_V4


@pytest.mark.parametrize("vector", SPEAKERS, ids=[v["speaker"] for v in SPEAKERS])
def test_speaker_vectors_follow_the_fixed_grammar(vector: dict[str, Any]) -> None:
    assert speaker_expression(vector["speaker"], SYNTAX_V3) is vector["v3"]
    assert speaker_expression(vector["speaker"], SYNTAX_V2) is vector["v2"]
    assert glued_speaker(vector["speaker"], SYNTAX_V3) is vector["glued"]
    assert glued_speaker(vector["speaker"], SYNTAX_V4) is vector["glued"]
    assert speaker_expression(vector["speaker"], SYNTAX_V4) is vector["v3"]
    assert not glued_speaker(vector["speaker"], SYNTAX_V2)
    # v3 widens only the speaker; every v2 decision stays.
    assert not vector["v2"] or vector["v3"]


def test_v3_attributes_and_whitespace_are_unchanged() -> None:
    shape = symbolic_prefix("mc.name happy @ -sad", SYNTAX_V3)
    assert (shape.speaker, shape.attributes, shape.temporary_attributes) == (
        "mc.name", ("happy",), ("-sad",),
    )
    for prefix in ("mc . name", "mc .name", "mc.name  happy", "mc.name if"):
        with pytest.raises(ValueError):
            symbolic_prefix(prefix, SYNTAX_V3)
    with pytest.raises(ValueError, match="grammar version"):
        symbolic_prefix("e", "renpy-symbolic-say-v9")


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_vector_ids_follow_the_engine_reference(case: dict[str, Any]) -> None:
    assert [block["id"] for block in case["blocks"]] == reference_ids(case["blocks"])
    assert [block["code"] for block in case["blocks"]] == [
        say_code(block["say"]) for block in case["blocks"]
    ]


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_v3_reader_matches_vectors(case: dict[str, Any]) -> None:
    document = parse_scripts([("script.rpy", source(case))], "a" * 64, say_syntax=SYNTAX_V3)
    records = [r for r in document.document.records if r.kind == "dialogue"]
    assert [(r.block, r.speaker, r.source, r.attributes, r.nointeract) for r in records] == [
        (b["id"], b["say"]["who"], b["say"]["what"], tuple(b["say"].get("attributes", ())),
         not b["say"].get("interact", True)) for b in case["blocks"]
    ]
    assert document.exclusions == case["v3_exclusions"]
    assert document.snapshot("game/script.rpy", "en").metadata["syntax_version"] == SYNTAX_V3


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_v2_reader_keeps_its_decisions_and_ids(case: dict[str, Any]) -> None:
    if case["v2_dialogue"] is None:
        with pytest.raises(ValueError, match="serials are ambiguous"):
            parse_scripts([("script.rpy", source(case))], "a" * 64, say_syntax=SYNTAX_V2)
        return
    document = parse_scripts([("script.rpy", source(case))], "a" * 64, say_syntax=SYNTAX_V2)
    assert [r.block for r in document.document.records if r.kind == "dialogue"] == [
        case["blocks"][index]["id"] for index in case["v2_dialogue"]
    ]
    assert document.exclusions == case["v2_exclusions"]
    assert document.snapshot("game/script.rpy", "en").metadata["syntax_version"] == SYNTAX_V2


def test_private_call_from_alternate_uses_the_audited_file_prefix() -> None:
    assert munge_filename("script.rpy") == "_m1_script__"
    assert munge_filename("sub dir/my-file_ren.py") == "_m1_my0x2dfile__"
    assert munge_filename("a.b_ren.py") == "_m1_a__"


def template(case: dict[str, Any]) -> bytes:
    lines = ["# Synthetic template, not game data."]
    for block in case["blocks"]:
        code = say_code(block["say"])
        lines.extend((f"translate sample {block['id']}:", "", "    # " + code, "    " + code, ""))
    return ("\n".join(lines) + "\n").encode()


def test_v3_template_round_trip_reads_dotted_speakers_and_templates_keep_v2() -> None:
    case = CASES[0]
    document = parse_template(template(case), "sample", syntax=SYNTAX_V3)
    assert [(r.block, r.speaker) for r in document.records] == [
        (b["id"], b["say"]["who"]) for b in case["blocks"]
    ]
    with pytest.raises(ValueError):
        parse_template(template(case), "sample")


def test_export_copies_speakers_from_source_and_quotes_model_text() -> None:
    case = CASES[0]
    parsed = parse_scripts([("script.rpy", source(case))], "a" * 64, say_syntax=SYNTAX_V3)
    snapshot = parsed.snapshot("game/script.rpy", "en")
    injected = [
        'Merhaba." mc.other "x', '\\" jump.start "', "mc . name", 'girls"Yo."',
        'Hey" nointeract id other',
    ]
    selection = {unit.unit_id: {"translation": text}
                 for unit, text in zip(snapshot.units, injected, strict=True)}
    payloads, _ = _emit(parsed.document, snapshot, "turkish", selection, {}, set(), SYNTAX_V3)
    reparsed = [r for payload in payloads
                for r in parse_template(payload, "turkish", syntax=SYNTAX_V3).records]
    assert [(r.speaker, r.attributes, r.nointeract, r.source) for r in reparsed] == [
        (r.speaker, r.attributes, r.nointeract, r.source) for r in parsed.document.records
    ]
    assert [r.candidate for r in reparsed] == injected
    statements = [line for line in payloads[0].decode().splitlines()
                  if line.startswith("    ") and not line.startswith("    #")]
    assert [line.split(" ", 5)[4] for line in statements] == [
        r.speaker for r in parsed.document.records
    ]


def _recipient_parts() -> tuple[str, str]:
    script = installer_bytes("renpy-copy.ps1").decode("utf-8").replace("\r\n", "\n")
    opening = "Add-Type -TypeDefinition @'\n"
    start = script.index(opening, script.index("# End of shared recipient core.")) + len(opening)
    end = script.index("\n'@", start)
    check_start = script.index("function CheckNative(")
    check_end = script.index("\n}\n", check_start) + 3
    return script[start:end], script[check_start:check_end]


def test_recipient_reserved_sets_match_python() -> None:
    csharp, _ = _recipient_parts()
    statements = re.search(r'const string Statements="([^"]*)"', csharp)
    python_words = re.search(r'const string PythonKeywords="([^"]*)"', csharp)
    assert statements and python_words
    assert set(statements[1].split(" ")) == set(RESERVED_V3)
    assert set(python_words[1].split(" ")) == set(keyword.kwlist)


def _powershell() -> str:
    powershell = shutil.which("powershell.exe")
    if sys.platform != "win32" or powershell is None:
        pytest.skip("Windows PowerShell required for the recipient validator")
    return powershell


def _run(tmp_path: Path, script: str, *args: Path) -> Any:
    harness = tmp_path / "harness.ps1"
    harness.write_text(script, encoding="utf-8")
    completed = subprocess.run(
        [_powershell(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
         str(harness), *map(str, args)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads((tmp_path / "results.json").read_text(encoding="utf-8-sig"))


def test_recipient_speaker_matches_shared_vectors(tmp_path: Path) -> None:
    csharp, _ = _recipient_parts()
    (tmp_path / "recipient.cs").write_text(csharp, encoding="utf-8")
    (tmp_path / "cases.json").write_text(json.dumps(SPEAKERS), encoding="utf-8")
    results = _run(tmp_path, (
        "$ErrorActionPreference='Stop'\n"
        "Add-Type -TypeDefinition ([IO.File]::ReadAllText($args[0],[Text.Encoding]::UTF8))\n"
        "$cases=[IO.File]::ReadAllText($args[1],[Text.Encoding]::UTF8) | ConvertFrom-Json\n"
        "$results=@(foreach($case in $cases){ @{v2=[RenpyCopyFormat]::Speaker($case.speaker,"
        "$false); v3=[RenpyCopyFormat]::Speaker($case.speaker,$true)} })\n"
        "[IO.File]::WriteAllText($args[2],(ConvertTo-Json -InputObject $results -Depth 3),"
        "(New-Object Text.UTF8Encoding $false))\n"
    ), tmp_path / "recipient.cs", tmp_path / "cases.json", tmp_path / "results.json")
    assert [r["v3"] for r in results] == [v["v3"] for v in SPEAKERS]
    assert [r["v2"] for r in results] == [v["v2"] for v in SPEAKERS]


def _shard(statements: list[tuple[str, str]]) -> str:
    lines = ["# Generated by UnityTranslator; reviewed native translations only.", ""]
    for index, (comment, target) in enumerate(statements):
        lines.extend((f"translate turkish start_{index:08x}:", "    # " + comment,
                      "    " + target, ""))
    return "\n".join(lines) + "\n"


SHARDS = {
    "dotted": ([('mc.name "Hello."', 'mc.name "Merhaba."'),
                ('girls[0] happy "Yo." nointeract', 'girls[0] happy "Selam." nointeract')],
               True, False),
    "changed_speaker": ([('mc.name "Hello."', 'mc.other "Merhaba."')], False, False),
    "spaced_dot": ([('mc . name "Hello."', 'mc . name "Merhaba."')], False, False),
    "reserved_first": ([('jump.x "Hello."', 'jump.x "Merhaba."')], False, False),
    "keyword_segment": ([('mc.if "Hello."', 'mc.if "Merhaba."')], False, False),
    "expression": ([('mc.name "Hello."', 'mc.name(1) "Merhaba."')], False, False),
    "glued": ([('mc.name"Hello."', 'mc.name"Merhaba."')], False, False),
    "plain": ([('e "Hello."', 'e "Merhaba."')], True, True),
}


def test_recipient_native_validator_accepts_exactly_the_fixed_grammar(tmp_path: Path) -> None:
    csharp, check = _recipient_parts()
    (tmp_path / "recipient.cs").write_text(csharp, encoding="utf-8")
    (tmp_path / "check.ps1").write_text(check, encoding="utf-8")
    names = []
    for name, (statements, _, _) in SHARDS.items():
        (tmp_path / f"{name}.rpy").write_bytes(_shard(statements).encode())
        names.append(name)
    (tmp_path / "cases.json").write_text(json.dumps(names), encoding="utf-8")
    # Compiles the fixed validator only; no installer step, game or package runs.
    results = _run(tmp_path, (
        "$ErrorActionPreference='Stop'; Set-StrictMode -Version Latest\n"
        "Add-Type -TypeDefinition ([IO.File]::ReadAllText($args[0],[Text.Encoding]::UTF8))\n"
        ". ([ScriptBlock]::Create([IO.File]::ReadAllText($args[1],[Text.Encoding]::UTF8)))\n"
        "$package=@{language='turkish'}; $script:printfRules=$true; $script:customTags=$true\n"
        "$script:selfClosingNames=$null\n"
        "$cases=[IO.File]::ReadAllText($args[2],[Text.Encoding]::UTF8) | ConvertFrom-Json\n"
        "$results=@(foreach($name in $cases){ foreach($v3 in @($true,$false)){\n"
        "  $script:sayV3=$v3; $script:sayV4=$false\n"
        "  $script:nativeBlocks=[Collections.Generic.Dictionary[string,bool]]::new()\n"
        "  $script:nativeKeys=[Collections.Generic.Dictionary[string,bool]]::new()\n"
        "  try { CheckNative (Join-Path $args[3] ($name+'.rpy')); $true } catch { $false } } })\n"
        "[IO.File]::WriteAllText($args[4],(ConvertTo-Json -InputObject $results),"
        "(New-Object Text.UTF8Encoding $false))\n"
    ), tmp_path / "recipient.cs", tmp_path / "check.ps1", tmp_path / "cases.json", tmp_path,
        tmp_path / "results.json")
    expected = [flag for _, v3, v2 in SHARDS.values() for flag in (v3, v2)]
    assert results == expected


DOTTED = 'label start:\n    e "Plain."\n    mc.name "Dotted."\n    call sub from  _call_sub\n' \
         '    e "After call."\nlabel sub:\n    return\n'


def test_existing_v2_project_keeps_its_grammar_until_re_extraction(tmp_path, monkeypatch):
    paths, _ = fixture(tmp_path, DOTTED)
    # A project extracted before v3: the adapter passes the fixed v2 worker flag.
    monkeypatch.setattr("unitytranslator.renpy_say.SCRIPT_SYNTAX", SYNTAX_V2)
    extract_to_project(paths, "game/script.rpy")
    monkeypatch.undo()
    with ProjectRepository(paths) as repo:
        assert [r["source_text"] for r in repo.page()] == ["Plain."]
        old = approve(repo, "Plain.", "Sade.")
        staged = export_native(repo, "turkish")
    manifest = json.loads(Path(staged["manifest"]).read_bytes())
    assert manifest["syntax_version"] == SYNTAX_V2
    assert manifest["exclusion_counts"]["unsupported_say_prefix"] == 1
    # An explicit re-extraction reads the current grammar, adds records and keeps the
    # existing unit (renpy-symbolic-say-v4 keeps every v3 decision).
    extract_to_project(paths, "game/script.rpy")
    with ProjectRepository(paths) as repo:
        rows = {r["source_text"]: r for r in repo.page()}
        assert set(rows) == {"Plain.", "Dotted.", "After call."}
        assert rows["Plain."] == old
        approve(repo, "Dotted.", "Noktali.")
        staged = export_native(repo, "turkish")
    manifest = json.loads(Path(staged["manifest"]).read_bytes())
    assert manifest["syntax_version"] == SYNTAX_V4
    payload = b"".join(p.read_bytes() for p in Path(staged["folder"]).rglob("*.rpy"))
    assert b'    mc.name "Noktali."' in payload and b'    # mc.name "Dotted."' in payload


def test_export_refuses_an_injected_snapshot_speaker_expression(tmp_path):
    paths, _ = fixture(tmp_path, DOTTED)
    extract_to_project(paths, "game/script.rpy")
    with ProjectRepository(paths) as repo:
        approve(repo, "Dotted.", "Noktali.")
    with sqlite3.connect(paths.project / "project.sqlite3") as db:
        changed = 0
        for identifier, encoded in db.execute(
            "SELECT id,metadata_json FROM source_snapshots"
        ).fetchall():
            metadata = json.loads(encoded)
            for record in metadata.get("records", ()):
                if record.get("speaker") == "mc.name":
                    record["speaker"] = "mc.name(1)"
                    changed += 1
            db.execute("UPDATE source_snapshots SET metadata_json=? WHERE id=?",
                       (json.dumps(metadata, sort_keys=True, separators=(",", ":")),
                        identifier))
    assert changed
    with ProjectRepository(paths) as repo, pytest.raises(ValueError, match="stale"):
        export_native(repo, "turkish")


def test_additive_package_declares_its_grammar_and_the_recipient_enforces_it(tmp_path):
    paths, _ = fixture(tmp_path, DOTTED)
    (paths.game / "Synthetic.exe").write_bytes(b"Synthetic EXE; must never execute")
    extract_to_project(paths, "game/script.rpy")
    with ProjectRepository(paths) as repo:
        approve(repo, "Dotted.", "Noktali.")
        result = export_install_package(repo, "turkish")
    root = tmp_path / "recipient"
    with zipfile.ZipFile(result["path"]) as archive:
        archive.extractall(root)  # Our fixed exporter-generated synthetic ZIP only.
    manifest = json.loads((root / "package.json").read_bytes())
    assert manifest["syntax_version"] == SYNTAX_V4
    review = run_ps(root, "-GameFolder", paths.game, "-ReviewOnly")
    assert review.returncode == 0, review.stderr
    # Under a v2 declaration the dotted speaker is outside the grammar; unknown values fail.
    for value, reason in ((SYNTAX_V2, "source comment"), ("renpy-symbolic-say-v9", "grammar")):
        manifest["syntax_version"] = value
        (root / "package.json").write_text(json.dumps(manifest), encoding="utf-8")
        refused = run_ps(root, "-GameFolder", paths.game, "-ReviewOnly")
        assert refused.returncode != 0
        assert reason in refused.stderr
    assert not (paths.game / "game/tl").exists()


def test_record_bounds_accept_a_large_synthetic_set() -> None:
    assert (MAX_RECORDS, MAX_OCCURRENCES) == (250_000, 500_000)
    assert PortableProject.model_fields["units"].metadata[0].max_length == MAX_RECORDS
    assert PortableProject.model_fields["history"].metadata[0].max_length == MAX_RECORDS
    per_member = 25_000
    members = [
        (f"part_{index}.rpy", (f'label part_{index}:\n    mc.name "Dotted."\n' + "".join(
            f'    "L{line}"\n' for line in range(per_member - 1)
        )).encode())
        for index in range(MAX_RECORDS // per_member)
    ]
    parsed = parse_scripts(members, sha256(b"synthetic").hexdigest())
    assert len(parsed.document.records) == MAX_RECORDS
    snapshot = parsed.snapshot("game/part_0.rpy", "en")
    assert len({unit.unit_id for unit in snapshot.units}) == MAX_RECORDS
    # One record more refuses the complete set (the limit tests in test_renpy_scale
    # cover every bound with a small monkeypatched value).
