"""Shared say-structure vectors for the original-source and template readers.

renpy-say-vectors-v1.json pins native dialogue IDs for say clauses and voice/nvl
groups. The reference below restates the audited engine rules independently of the
readers (Say.get_code, encode_say_string, Restructurer.create_translate and
unique_identifier); both readers must agree with it on synthetic sources only.
"""

import json
import re
from collections import Counter
from hashlib import md5
from pathlib import Path
from typing import Any

import pytest

from unitytranslator.renpy_say import SYNTAX_V3
from unitytranslator.renpy_scripts import native_identifier, parse_scripts
from unitytranslator.renpy_templates import parse_template

FIXTURE = Path(__file__).parent / "fixtures" / "renpy-say-vectors-v1.json"
DATA = json.loads(FIXTURE.read_text(encoding="utf-8"))
CASES = DATA["cases"]


def encode_say_string(text: str) -> str:
    text = text.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')
    return '"' + re.sub(r"(?<= ) ", "\\\\ ", text) + '"'


def say_code(say: dict[str, Any]) -> str:
    parts = [say["who"]] if say.get("who") else []
    parts.extend(say.get("attributes", ()))
    if say.get("temporary"):
        parts.extend(("@", *say["temporary"]))
    parts.append(encode_say_string(say["what"]))
    if not say.get("interact", True):
        parts.append("nointeract")
    if say.get("id"):
        parts.extend(("id", say["id"]))
    if say.get("with"):
        parts.extend(("with", say["with"]))
    return " ".join(parts)


def computable(block: dict[str, Any]) -> bool:
    return not block.get("group") and not block["say"].get("arguments")


def allocate(blocks: list[dict[str, Any]]) -> list[str | None]:
    identifiers: set[str] = set()
    preexisting = {block["say"]["id"] for block in blocks if block["say"].get("id")}
    result: list[str | None] = []
    for block in blocks:
        if not computable(block):
            # The group's code is not reproduced; its truncated digest is a C2 concern.
            result.append(None)
            continue
        digest = md5(
            (say_code(block["say"]) + "\r\n").encode("utf-8"), usedforsecurity=False,
        ).hexdigest()[:8]
        base = block["label"].replace(".", "_") + "_" + digest
        identifier, serial = base, 0
        while identifier in identifiers or identifier in preexisting:
            serial += 1
            identifier = f"{base}_{serial}"
        alternate = None
        if block["say"].get("id"):
            alternate, identifier = identifier, block["say"]["id"]
        identifiers.add(identifier)
        if alternate is not None:
            identifiers.add(alternate)
        result.append(identifier)
    return result


def source(case: dict[str, Any]) -> bytes:
    return ("\n".join(case["source"]) + "\n").encode("utf-8")


def test_reference_matches_the_published_plain_say_vector() -> None:
    block = {"label": "start", "say": {
        "who": "e", "what": "Thank you for taking a look at the Ren'Py translation framework.",
    }}
    assert allocate([block]) == ["start_636ae3f5"]
    assert native_identifier("start", "e", block["say"]["what"]) == "start_636ae3f5"


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_vector_ids_follow_the_engine_reference(case: dict[str, Any]) -> None:
    blocks = case["blocks"]
    assert [block["id"] for block in blocks] == allocate(blocks)
    assert [block["code"] for block in blocks] == [
        say_code(block["say"]) if computable(block) else None for block in blocks
    ]


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_original_source_reader_matches_vectors(case: dict[str, Any]) -> None:
    # The vectors pin renpy-symbolic-say-v3; v4 keeps them (tests/test_renpy_say_v4.py).
    document = parse_scripts([("script.rpy", source(case))], "a" * 64, say_syntax=SYNTAX_V3)
    records = document.document.records
    assert [record.block for record in records if record.kind == "dialogue"] == [
        block["id"] for block in case["blocks"] if block["script"] == "dialogue"
    ]
    assert [record.source for record in records if record.kind == "string"] == case["strings"]
    assert document.exclusions == case["script_exclusions"]
    for record, block in zip(
        [record for record in records if record.kind == "dialogue"],
        [block for block in case["blocks"] if block["script"] == "dialogue"], strict=True,
    ):
        assert record.speaker == block["say"]["who"]
        assert record.source == block["say"]["what"]
        assert record.nointeract == (not block["say"].get("interact", True))


def template(case: dict[str, Any]) -> tuple[bytes, list[str], Counter[str]]:
    """Render blocks as the engine's translation generator writes them."""
    lines, dialogue, excluded = ["# Synthetic template, not game data."], [], Counter()
    for number, block in enumerate(case["blocks"]):
        if block["template"] is None:
            continue
        identifier = block["id"] or f"unverified_{number}"
        code = block.get("template_code") or [
            *([block["group"]] if block.get("group") else []), say_code(block["say"]),
        ]
        lines.extend((f"translate sample {identifier}:", ""))
        lines.extend("    # " + item for item in code)
        lines.extend("    " + item for item in code)
        lines.append("")
        if block["template"] == "dialogue":
            dialogue.append(identifier)
        else:
            excluded[block["template"]] += 1
    return ("\n".join(lines) + "\n").encode("utf-8"), dialogue, excluded


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_template_reader_counts_unsupported_vector_blocks(case: dict[str, Any]) -> None:
    raw, dialogue, excluded = template(case)
    document = parse_template(raw, "sample")
    assert [record.block for record in document.records] == dialogue
    assert dict(document.exclusions) == dict(excluded)
    assert len(document.excluded_blocks) == sum(excluded.values())
    snapshot = document.snapshot("game/tl/sample/script.rpy", "en")
    assert ("exclusions" in snapshot.metadata) == bool(excluded)
