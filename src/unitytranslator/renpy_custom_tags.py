"""Static self-closing custom text tag evidence for renpy-text-v4; data only.

Ren'Py calls a function registered in ``config.self_closing_custom_text_tags`` for a
tag that consumes no text, and ``config.custom_text_tags`` wins for a name in both
dictionaries. This prepass reads only literal registrations of the fixed form
``[renpy.]config.<dict>["name"] = <value>`` at the body indentation of an
``init [<signed int>] python:`` block, with the reader's own lexer (comments and string
contents never match). The value is never read or evaluated. Any other mention of
either dictionary (dynamic keys, updates, deletion, reassignment, reads, ``define``,
``$`` lines, nested or conditional assignments, ``store.config``, other python blocks,
a literal equal to a dictionary name and an f-string containing one) makes the evidence
``unresolved``, and then no standalone tag is accepted.
"""

import re
from collections.abc import Callable, Iterable
from typing import Any

from unitytranslator import record_loaded_source
from unitytranslator.renpy_format import valid_custom_tag_name
from unitytranslator.renpy_python import PYTHON_BLOCKS_V1, PYTHON_BLOCKS_V2, python_source_view

record_loaded_source(__name__, __file__)

EVIDENCE_VERSION = "renpy-custom-tag-evidence-v1"
MAX_SITES = 256
MAX_UNRESOLVED = 32
# Manifests carry the accepted names; more than this many fails closed as unresolved.
MAX_NAMES = 64
_DICTIONARIES = {"self_closing_custom_text_tags": "self_closing", "custom_text_tags": "spanning"}
_MARKER = b"custom_text_tags"
_HEADER = re.compile(r"init(?: +[-+]?[0-9]+)? +python *:")


def _site(statement: list[Any]) -> tuple[str, str | None] | None:
    """(dictionary kind, name or None when ignored) of an accepted site, else None."""
    raws = [token.raw for token in statement]
    offset = 2 if raws[:2] == ["renpy", "."] else 0
    if len(statement) < offset + 8 or raws[offset:offset + 2] != ["config", "."]:
        return None
    name, key = statement[offset + 2], statement[offset + 4]
    if (
        name.kind != "identifier" or name.raw not in _DICTIONARIES
        or raws[offset + 3] != "[" or raws[offset + 5] != "]" or raws[offset + 6] != "="
        or raws[offset + 7] == "=" or key.kind != "string" or "\\" in key.raw
        or key.raw[0] not in "\"'"
    ):
        return None
    value = key.raw[1:-1]
    return _DICTIONARIES[name.raw], value if valid_custom_tag_name(value) else None


def _string_mention(statement: list[Any], index: int) -> bool:
    """Whether literal ``index`` can name either dictionary at run time.

    A literal equal to a dictionary name reaches it reflectively (``getattr``,
    ``setattr``, ``vars(config)[...]``, ``__dict__``), and an f-string evaluates its
    replacement fields in the init block. A plain literal that only contains the text
    of a registration stays inert, as the evidence vectors require.
    """
    token = statement[index]
    if token.kind not in ("string", "opaque"):
        return False
    width = 3 if token.raw[:3] in ('"""', "'''") else 1
    content = token.raw[width:-width]
    if content in _DICTIONARIES:
        return True
    prefix = statement[index - 1] if index else None
    return (
        prefix is not None and prefix.kind == "identifier" and prefix.end == token.start
        and prefix.raw.lower() in ("f", "rf", "fr") and _MARKER.decode("ascii") in content
    )


def custom_tag_evidence(
    members: Iterable[tuple[str, bytes]], *, python_dialect: str | None = None,
    cancelled: Callable[[], bool] = lambda: False,
) -> dict[str, Any]:
    """Registration evidence of the complete original-source set, before any statement.

    Returns the snapshot metadata value ``self_closing_custom_tags``: ``names`` is the
    accepted standalone set E (self-closing registrations minus spanning ones) when the
    status is ``static``, and empty otherwise.
    """
    from unitytranslator.renpy_scripts import lex

    self_closing: set[str] = set()
    spanning: set[str] = set()
    sites: list[list[Any]] = []
    unresolved: list[list[Any]] = []
    unresolved_seen = False

    def refuse(member: str, line: int) -> None:
        nonlocal unresolved_seen
        unresolved_seen = True
        if len(unresolved) < MAX_UNRESOLVED:
            unresolved.append([member, line])

    for member, raw in members:
        if cancelled():
            raise ValueError("Source extraction was cancelled.")
        if _MARKER not in raw:
            continue
        if member.endswith("_ren.py"):
            # The same conversion contract the reader applies to the member.
            if python_dialect not in (PYTHON_BLOCKS_V1, PYTHON_BLOCKS_V2):
                raise ValueError("The _ren.py source conversion contract has not been verified.")
        try:
            text = raw.decode("utf-8-sig")
            if member.endswith("_ren.py"):
                if raw.startswith(b"\xef\xbb\xbf") and python_dialect == PYTHON_BLOCKS_V1:
                    raise ValueError(
                        "A BOM in _ren.py requires the verified BOM-aware source dialect."
                    )
                text = python_source_view(text).text
            statements, _ = lex(text)
        except ValueError:
            # An unreadable member may register or remove any tag; prove none of them.
            refuse(member, 1)
            continue
        physical = text.split("\n")
        header: int | None = None
        body: int | None = None
        for number, statement in statements.items():
            line = physical[number - 1]
            indent = len(line) - len(line.lstrip(" "))
            if header is not None and indent <= header:
                header = body = None
            if header is not None and body is None:
                body = indent
            mentions = [
                index for index, token in enumerate(statement)
                if token.kind == "identifier" and token.raw in _DICTIONARIES
            ]
            reflective = next((
                token.line for index, token in enumerate(statement)
                if _string_mention(statement, index)
            ), None)
            if reflective is not None:
                refuse(member, reflective)
            elif mentions:
                site = _site(statement) if header is not None and indent == body else None
                offset = 2 if statement[0].raw == "renpy" else 0
                where = statement[mentions[0]].line
                if site is None or mentions != [offset + 2]:
                    refuse(member, where)
                elif (name := site[1]) is not None:
                    kind = site[0]
                    (self_closing if kind == "self_closing" else spanning).add(name)
                    if len(sites) < MAX_SITES:
                        sites.append([member, where, kind, name])
                    else:
                        refuse(member, where)
            if header is None and _HEADER.fullmatch(
                text[statement[0].start:statement[-1].end]
            ):
                header = indent
    status = "unresolved" if unresolved_seen else "static" if sites else "absent"
    names = sorted(self_closing - spanning)
    if status == "static" and len(names) > MAX_NAMES:
        status = "unresolved"
    return {
        "version": EVIDENCE_VERSION, "status": status,
        "names": names if status == "static" else [],
        "self_closing": sorted(self_closing), "spanning": sorted(spanning),
        "sites": sites, "unresolved": unresolved,
    }


def evidence_names(evidence: Any) -> frozenset[str]:
    """The accepted standalone names of stored evidence; anything malformed gives none."""
    if not isinstance(evidence, dict) or evidence.get("version") != EVIDENCE_VERSION or (
        evidence.get("status") != "static"
    ):
        return frozenset()
    names = evidence.get("names")
    if not isinstance(names, list) or len(names) > MAX_NAMES or not all(
        isinstance(name, str) and valid_custom_tag_name(name) for name in names
    ):
        return frozenset()
    return frozenset(names)
