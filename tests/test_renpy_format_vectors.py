"""Shared Ren'Py text-rule vectors for the Python validator and the recipient tokenizer.

renpy-format-v1.json covers renpy-text-v1 (dialogue and v1 string keys).
renpy-format-v2.json covers string keys under renpy-text-v2 (v1 plus printf conversions).
renpy-format-v3.json covers renpy-text-v3 dialogue and, with "string": true, string keys
(balanced custom tags as opaque tokens).
renpy-format-v4.json covers renpy-text-v4: standalone custom tags inferred from the text
alone, the reader gate that accepts only statically registered ones ("evidence"), and
the recipient, which accepts only names its manifest lists.
"""

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from unitytranslator.recipient_scripts import installer_bytes
from unitytranslator.renpy_format import (
    RENPY_FORMAT,
    RENPY_FORMATS,
    RENPY_SELF_CLOSING_DIALOGUE_FORMAT,
    RENPY_SELF_CLOSING_FORMAT,
    RENPY_STRING_FORMAT,
    RENPY_TAG_DIALOGUE_FORMAT,
    RENPY_TAG_FORMAT,
    gated_tokens,
    rule_options,
    tag_layout,
    tokens,
    unit_rules,
)
from unitytranslator.validation import format_issues, marker_kinds, mask

FIXTURES = Path(__file__).parent / "fixtures"


def text(value: Any) -> str:
    return value if isinstance(value, str) else "".join(part * count for part, count in value)


def load() -> list[dict[str, Any]]:
    cases = []
    for name in ("renpy-format-v1.json", "renpy-format-v2.json", "renpy-format-v3.json"):
        data = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
        assert data["format_rules"] in RENPY_FORMATS
        cases.extend(
            {**case, "rules": unit_rules(
                data["format_rules"], "string/" if case.get("string") else "dialogue/"
            ) if data["format_rules"] == RENPY_TAG_FORMAT else data["format_rules"],
             "source": text(case["source"]), "target": text(case["target"])}
            for case in data["cases"]
        )
    return cases


CASES = load()
V4 = json.loads((FIXTURES / "renpy-format-v4.json").read_text(encoding="utf-8"))
assert V4["format_rules"] == RENPY_SELF_CLOSING_FORMAT
V4_CASES = [
    {**case, "rules": unit_rules(RENPY_SELF_CLOSING_FORMAT, "string/" if case.get("string")
                                 else "dialogue/")}
    for case in V4["cases"]
]
# The v3 rule of a record and its renpy-text-v4 counterpart.
WIDER = {RENPY_TAG_FORMAT: RENPY_SELF_CLOSING_FORMAT,
         RENPY_TAG_DIALOGUE_FORMAT: RENPY_SELF_CLOSING_DIALOGUE_FORMAT}


@pytest.mark.parametrize("case", CASES, ids=range(len(CASES)))
def test_python_validator_matches_shared_vectors(case: dict[str, Any]) -> None:
    rules = case["rules"]
    issues = format_issues(case["source"], case["target"], rules=rules)
    assert (not issues) == case["accepted"], issues
    options = rule_options(rules)
    if "tokens" in case:
        assert [t.text for t in tokens(case["source"], **options)] == case["tokens"]
    if case["accepted"]:
        masked = mask(case["source"], rules=rules)
        assert masked.restore(masked.text) == case["source"]
        if rules == RENPY_STRING_FORMAT:
            # Every v2 acceptance is also a v1 acceptance, so older recipients stay safe.
            assert not format_issues(case["source"], case["target"], rules=RENPY_FORMAT)
    # v3 widens only custom tags: every v1/v2 decision and token list is unchanged, so a
    # v3 upgrade cannot change an earlier check of text without custom tags.
    if rules in (RENPY_FORMAT, RENPY_STRING_FORMAT) and case["accepted"]:
        wider = RENPY_TAG_FORMAT if rules == RENPY_STRING_FORMAT else RENPY_TAG_DIALOGUE_FORMAT
        assert not format_issues(case["source"], case["target"], rules=wider)
        assert tokens(case["source"], **rule_options(wider)) == tokens(
            case["source"], **options
        )


@pytest.mark.parametrize("case", V4_CASES, ids=[c["note"] for c in V4_CASES])
def test_v4_validator_reader_gate_and_tokens(case: dict[str, Any]) -> None:
    rules = case["rules"]
    narrower = rules.replace("-v4", "-v3")
    assert (not format_issues(case["source"], case["target"], rules=narrower)) == (
        case["accepted_v3"]
    )
    assert (not format_issues(case["source"], case["target"], rules=rules)) == (
        case["accepted_v4"]
    )
    try:
        gated_tokens(case["source"], printf=rule_options(rules)["printf"],
                     standalone_tags=frozenset(case["evidence"]))
        readable = True
    except ValueError:
        readable = False
    assert readable == case["reader"]
    if "tokens" in case:
        found = tokens(case["source"], **rule_options(rules))
        assert [t.text for t in found] == case["tokens"]
        assert [t.text for t in found if t.standalone] == case["standalone"]
    if case["accepted_v4"]:
        masked = mask(case["source"], rules=rules)
        assert masked.restore(masked.text) == case["source"]


@pytest.mark.parametrize("case", [c for c in CASES if c["rules"] in WIDER],
                         ids=lambda c: c.get("note", ""))
def test_v3_vectors_keep_their_decisions_and_tokens_under_v4(case: dict[str, Any]) -> None:
    rules, wider = case["rules"], WIDER[case["rules"]]
    accepted = not format_issues(case["source"], case["target"], rules=wider)
    if case["accepted"]:
        assert accepted
        assert tokens(case["source"], **rule_options(wider)) == tokens(
            case["source"], **rule_options(rules)
        )
    elif accepted:
        # Only inference widens the validator; readers without registration evidence
        # (and every template reader) still refuse the text exactly as v3 did.
        with pytest.raises(ValueError, match="close explicitly"):
            gated_tokens(case["source"], printf=rule_options(wider)["printf"],
                         standalone_tags=frozenset())


def test_v4_layout_and_marker_kinds() -> None:
    assert tag_layout("A {height_system} B", self_closing=True).segments == ("A ", " B")
    masked = mask("{menu_red}Go {energy=-5}{/menu_red}", rules=RENPY_SELF_CLOSING_DIALOGUE_FORMAT)
    kinds = {masked.replacements[item["marker"]]: item["kind"] for item in marker_kinds(masked)}
    assert kinds == {"{menu_red}": "tag", "{energy=-5}": "text", "{/menu_red}": "tag"}
    # Below v4, and for balanced v4 tags, the kind stays "tag".
    balanced = mask("{energy=5}x{/energy}", rules=RENPY_SELF_CLOSING_DIALOGUE_FORMAT)
    assert {item["kind"] for item in marker_kinds(balanced)} == {"tag"}
    older = mask("{menu_red}Go{/menu_red}", rules=RENPY_TAG_DIALOGUE_FORMAT)
    assert {item["kind"] for item in marker_kinds(older)} == {"tag"}


def test_recipient_tokenizer_matches_shared_vectors(tmp_path: Path) -> None:
    powershell = shutil.which("powershell.exe")
    if sys.platform != "win32" or powershell is None:
        pytest.skip("Windows PowerShell required for the recipient tokenizer")
    # The shipped script: the shared core's Add-Type block precedes the Ren'Py grammar block.
    script = installer_bytes("renpy-copy.ps1").decode("utf-8").replace("\r\n", "\n")
    opening = "Add-Type -TypeDefinition @'\n"
    assert script.count(opening) == 2
    start = script.index(opening, script.index("# End of shared recipient core.")) + len(opening)
    assert script.index("class RenpyCopyFormat", start) < script.index("\n'@", start)
    end = script.index("\n'@", start)
    (tmp_path / "recipient.cs").write_text(script[start:end], encoding="utf-8")
    # Older vectors run without a tag list; the v3 vectors also run under renpy-text-v4
    # with an empty list, and the v4 vectors with their registration evidence.
    runs = [(c, None, c.get("recipient", c["accepted"]), c.get("tokens")) for c in CASES]
    runs += [(c, [], c.get("recipient", c["accepted"]), c.get("tokens"))
             for c in CASES if c["rules"] in WIDER]
    runs += [(c, c["evidence"], c["recipient"], c.get("tokens")) for c in V4_CASES]
    payload = [
        {"source": c["source"], "target": c["target"], **rule_options(c["rules"]),
         "self_closing": names}
        for c, names, _, _ in runs
    ]
    (tmp_path / "cases.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    # Compiles only the fixed tokenizer classes; no installer step, game or package runs.
    harness = tmp_path / "harness.ps1"
    harness.write_text(
        "$ErrorActionPreference='Stop'\n"
        "Add-Type -TypeDefinition ([IO.File]::ReadAllText($args[0],[Text.Encoding]::UTF8))\n"
        "$cases=[IO.File]::ReadAllText($args[1],[Text.Encoding]::UTF8) | ConvertFrom-Json\n"
        "$results=@(foreach($case in $cases){\n"
        "  $names=if($null -eq $case.self_closing){$null}else{,[string[]]@($case.self_closing)}\n"
        "  try { [RenpyCopyFormat]::Compare($case.source,$case.target,[bool]$case.printf,"
        "[bool]$case.custom,$names)\n"
        "    $tokens=@([RenpyCopyFormat]::Tokens($case.source,[bool]$case.printf,"
        "[bool]$case.custom,$names))\n"
        "    @{accepted=$true; tokens=$tokens} }\n"
        "  catch { @{accepted=$false; tokens=@()} }\n"
        "})\n"
        "[IO.File]::WriteAllText($args[2],(ConvertTo-Json -InputObject $results -Depth 4),"
        "(New-Object Text.UTF8Encoding $false))\n",
        encoding="utf-8",
    )
    output = tmp_path / "results.json"
    completed = subprocess.run(
        [powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
         str(harness), str(tmp_path / "recipient.cs"), str(tmp_path / "cases.json"), str(output)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    results = json.loads(output.read_text(encoding="utf-8-sig"))
    assert len(results) == len(runs)
    mismatches = []
    for index, ((case, _, expected, expected_tokens), result) in enumerate(
        zip(runs, results, strict=True)
    ):
        if result["accepted"] != expected:
            mismatches.append((index, case.get("note"), case["source"][:40], expected))
        elif expected and expected_tokens is not None and list(
            result["tokens"] or []
        ) != expected_tokens:
            mismatches.append((index, "tokens", case["source"][:40], result["tokens"]))
    assert not mismatches
