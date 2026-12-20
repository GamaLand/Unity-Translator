"""Fixed control markers: exact literals that game code tests in translatable text.

A game's own code may look for a fixed literal inside a displayed string, for example
``" (disabled)" in caption`` or ``caption.split(" (tooltip)", 1)``. Translating such a
literal silently changes game behaviour. A project text policy (``control-markers-v1``)
lists these literals as validated data, each with a role:

* ``suffix``: where the source ends with the literal, or with the literal and then only
  whitespace, the translation must end the same way with exactly that whitespace.
* ``separator``: the text on each side stays translatable, and each side stays empty
  or nonempty as in the source; a whitespace-only first or last side stays identical,
  so a leading or trailing marker keeps its position.

The detector suggests ``separator`` for literals used with split-like or prefix methods
(``startswith``/``removeprefix``) and ``suffix`` otherwise.

For both roles every occurrence keeps its count and its order relative to the record's
protected Ren'Py tokens (interpolations, tags, bracket and brace escapes and line
breaks; a literal ``%%`` may move, as in the format check), and a
translation cannot gain an occurrence its source lacks. Occurrences are searched only in
text outside protected tokens. The policy applies to records with Ren'Py text rules;
other formats are unchanged. It is data only: no game, code or profile selects
behaviour here, and the detector reads stored source bytes without executing them.
"""

import base64
import binascii
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from hashlib import sha256
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from unitytranslator.renpy_format import RENPY_FORMATS, rule_options, tokens

if TYPE_CHECKING:
    from unitytranslator.repository import ProjectRepository

CONTROL_MARKERS_VERSION = "control-markers-v1"
CONTROL_MARKER_ISSUE = "control_marker_mismatch"
CONTROL_MARKER_ERROR = "control_marker_error"
MAX_MARKERS = 32
MAX_LITERAL = 64
# Characters that start or close a protected Ren'Py token; a literal holding one could
# overlap a token, so it is refused.
_TOKEN_CHARACTERS = frozenset("[]{}%\\")
# Detector bounds: proposals and evidence lines kept per proposal.
MAX_PROPOSALS = 100
MAX_EVIDENCE = 20
# Python methods whose first argument is matched literally against the string.
_METHODS = (
    "split", "rsplit", "partition", "rpartition", "replace", "endswith", "startswith",
    "removesuffix", "removeprefix", "find", "rfind", "index", "rindex", "count",
)
# Uses whose literal position the suffix role cannot keep: split-like and prefix tests.
_SEPARATOR_METHODS = frozenset({
    "split", "rsplit", "partition", "rpartition", "startswith", "removeprefix",
})
# A one-line string literal; f-strings and byte strings are not matched.
_LITERAL = (
    r"""(?<![A-Za-z0-9_])[rRuU]?(?P<quote>["'])"""
    r"""(?P<body>(?:\\.|(?!(?P=quote))[^\\\r\n])*)(?P=quote)"""
)
_CONTAINS = re.compile(_LITERAL + r"\s+(?:not\s+)?in\b")
_METHOD = re.compile(r"\.(?P<method>" + "|".join(_METHODS) + r")\(\s*" + _LITERAL)
_ESCAPES = {"\\": "\\", "'": "'", '"': '"', "n": "\n", "t": "\t"}


class ControlMarkerError(ValueError):
    """A translation changed, moved, removed or added a fixed control marker."""


class ControlMarker(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    literal: str = Field(min_length=1, max_length=MAX_LITERAL)
    role: Literal["suffix", "separator"]


def check_literal(literal: str) -> None:
    """Refuse a literal that cannot be a control marker."""
    if not literal.strip() or len(literal) > MAX_LITERAL:
        raise ValueError("A control marker needs 1-64 characters that are not all spaces.")
    if any(
        c in _TOKEN_CHARACTERS or unicodedata.category(c) in ("Cc", "Cs", "Zl", "Zp")
        or c == "\x85" for c in literal
    ) or "__UT_" in literal:
        raise ValueError(
            "A control marker cannot contain brackets, braces, percent signs, backslashes, "
            "line breaks, control characters or the protected token prefix."
        )


def valid_literal(literal: str) -> bool:
    try:
        check_literal(literal)
    except ValueError:
        return False
    return True


def validated(markers: Iterable[ControlMarker | dict[str, Any]]) -> tuple[ControlMarker, ...]:
    """Validate a complete marker list and return it in canonical (literal) order."""
    result = [
        value if isinstance(value, ControlMarker) else ControlMarker.model_validate(value)
        for value in markers
    ]
    if len(result) > MAX_MARKERS:
        raise ValueError("The control marker limit was exceeded.")
    for marker in result:
        check_literal(marker.literal)
    literals = [marker.literal for marker in result]
    if len(set(literals)) != len(literals) or any(
        left != right and left in right for left in literals for right in literals
    ):
        raise ValueError(
            "Control markers must be distinct, and no marker may contain another one."
        )
    return tuple(sorted(result, key=lambda marker: marker.literal))


def policy_document(markers: Sequence[ControlMarker]) -> dict[str, Any]:
    """The stored, content-addressed policy document of a validated marker list."""
    return {
        "version": CONTROL_MARKERS_VERSION,
        "markers": [marker.model_dump() for marker in markers],
    }


def parse_policy(document: Any) -> tuple[ControlMarker, ...]:
    if not isinstance(document, dict) or set(document) != {"version", "markers"} or (
        document["version"] != CONTROL_MARKERS_VERSION
    ) or not isinstance(document["markers"], list):
        raise ValueError("Unknown control marker policy version.")
    return validated(document["markers"])


@dataclass(frozen=True)
class Occurrence:
    start: int
    end: int
    literal: str


_PATTERNS: dict[tuple[str, ...], re.Pattern[str]] = {}


def _compiled(markers: Sequence[ControlMarker]) -> re.Pattern[str]:
    """One alternation of the literals, longest first (no literal contains another)."""
    key = tuple(sorted((m.literal for m in markers), key=lambda value: (-len(value), value)))
    cached = _PATTERNS.get(key)
    if cached is None:
        if len(_PATTERNS) > 16:
            _PATTERNS.clear()
        cached = _PATTERNS[key] = re.compile("|".join(map(re.escape, key)))
    return cached


def applies(rules: str, markers: Sequence[ControlMarker]) -> bool:
    return bool(markers) and rules in RENPY_FORMATS


def occurrences(
    text: str, rules: str, markers: Sequence[ControlMarker],
) -> tuple[tuple[Occurrence, ...], tuple[Any, ...]]:
    """Marker occurrences outside protected tokens, with the rule's tokens.

    Raises ValueError for text the rule's tokenizer rejects.
    """
    found = tokens(text, **rule_options(rules))
    if not markers or not any(marker.literal in text for marker in markers):
        return (), found
    pattern = _compiled(markers)
    result: list[Occurrence] = []
    previous = 0
    for token in (*found, None):
        end = len(text) if token is None else token.start
        result.extend(
            Occurrence(match.start(), match.end(), match.group())
            for match in pattern.finditer(text, previous, end)
        )
        if token is not None:
            previous = token.end
    return tuple(result), found


def _sequence(
    found: Sequence[Any], markers: Sequence[Occurrence],
) -> list[tuple[str, str]]:
    """Ordered markers and order-bearing tokens.

    Printf conversions keep their own order and a literal `%%` may move (see
    renpy_format.format_matches), so neither takes part here.
    """
    items = [(token.start, "token", token.text) for token in found
             if not token.text.startswith("%")]
    items.extend((marker.start, "marker", marker.literal) for marker in markers)
    return [(kind, text) for _, kind, text in sorted(items)]


def _segments(text: str, separators: Sequence[Occurrence]) -> list[bool | str]:
    """Whether each side is nonempty; a whitespace-only first or last side keeps its text."""
    bounds = [0, *(p for o in separators for p in (o.start, o.end)), len(text)]
    parts = [text[bounds[i]:bounds[i + 1]] for i in range(0, len(bounds), 2)]
    last = len(parts) - 1
    return [
        True if part.strip() else (part if index in (0, last) else "")
        for index, part in enumerate(parts)
    ]


def mismatch(
    source: str, translated: str, rules: str, markers: Sequence[ControlMarker],
) -> bool:
    """True when ``translated`` breaks a control marker of ``source``.

    Texts the rule's tokenizer rejects are left to the format check.
    """
    if not applies(rules, markers) or not any(
        marker.literal in source or marker.literal in translated for marker in markers
    ):
        return False
    try:
        left, left_tokens = occurrences(source, rules, markers)
        right, right_tokens = occurrences(translated, rules, markers)
    except ValueError:
        return False
    if _sequence(left_tokens, left) != _sequence(right_tokens, right):
        return True
    roles = {marker.literal: marker.role for marker in markers}
    for literal, role in roles.items():
        mine = [o for o in left if o.literal == literal]
        theirs = [o for o in right if o.literal == literal]
        if role == "suffix":
            if _tail(source, mine) != _tail(translated, theirs):
                return True
        elif _segments(source, mine) != _segments(translated, theirs):
            return True
    return False


def _tail(text: str, found: Sequence[Occurrence]) -> str | None:
    """The whitespace after the last occurrence when only whitespace follows it, else None.

    Compared exactly, so a translation cannot add or drop trailing whitespace after a
    source-final marker, and a literal ending in whitespace is still checked.
    """
    if not found:
        return None
    rest = text[found[-1].end:]
    return None if rest.strip() else rest


def issues(
    source: str, translated: str, rules: str, markers: Sequence[ControlMarker],
) -> list[str]:
    return [CONTROL_MARKER_ISSUE] if mismatch(source, translated, rules, markers) else []


def contains_marker(text: str, rules: str, markers: Sequence[ControlMarker]) -> bool:
    """Whether a record's source holds an occurrence of one of ``markers``."""
    if not applies(rules, markers) or not any(m.literal in text for m in markers):
        return False
    try:
        return bool(occurrences(text, rules, markers)[0])
    except ValueError:
        return False


def _decode(body: str) -> str | None:
    """A simple Python literal body with the common escapes, or None for other escapes."""
    if "\\" not in body:
        return body
    output: list[str] = []
    index = 0
    while index < len(body):
        character = body[index]
        if character != "\\":
            output.append(character)
            index += 1
            continue
        escaped = body[index + 1:index + 2]
        if escaped not in _ESCAPES:
            return None
        output.append(_ESCAPES[escaped])
        index += 2
    return "".join(output)


def _code(line: str) -> str:
    """A line without its ``#`` comment; quotes are tracked within the line only."""
    quote = ""
    index = 0
    while index < len(line):
        character = line[index]
        if quote:
            if character == "\\":
                index += 1
            elif character == quote:
                quote = ""
        elif character in "\"'":
            quote = character
        elif character == "#":
            return line[:index]
        index += 1
    return line


def proposable(literal: str) -> bool:
    """A detector proposal needs a valid marker with a letter and a symbol (a character
    that is neither alphanumeric nor whitespace), the shape of a control marker such as
    ' (disabled)'. Plain words and phrases that game logic searches for are not proposed;
    a user can still add any valid literal by hand."""
    return valid_literal(literal) and any(c.isalpha() for c in literal) and any(
        not c.isalnum() and not c.isspace() for c in literal
    )


@dataclass
class _Evidence:
    uses: Counter[str] = field(default_factory=Counter)
    lines: list[dict[str, Any]] = field(default_factory=list)


def scan_code(
    members: Iterable[tuple[str, str]], *, cancelled: Callable[[], bool] = lambda: False,
) -> dict[str, _Evidence]:
    """Literals tested with ``in`` or passed to a matching string method, by literal.

    The lexer is line-based and approximate; its results are proposals that a user
    confirms, never enforcement.
    """
    found: dict[str, _Evidence] = {}
    for name, text in members:
        if cancelled():
            raise ValueError("Control marker detection was cancelled.")
        for number, line in enumerate(text.splitlines(), 1):
            if "'" not in line and '"' not in line:
                continue
            code = _code(line)
            for pattern, use in ((_CONTAINS, None), (_METHOD, "method")):
                for match in pattern.finditer(code):
                    literal = _decode(match.group("body"))
                    if literal is None or not proposable(literal):
                        continue
                    kind = "in" if use is None else match.group("method")
                    evidence = found.setdefault(literal, _Evidence())
                    evidence.uses[kind] += 1
                    if len(evidence.lines) < MAX_EVIDENCE:
                        evidence.lines.append({"file": name, "line": number, "use": kind})
    return found


def propose(
    evidence: dict[str, _Evidence], records: Iterable[tuple[str, str]],
    configured: Sequence[ControlMarker] = (),
) -> list[dict[str, Any]]:
    """Proposals for literals with code evidence that also occur in translatable records.

    ``records`` yields (source text, effective rule); only Ren'Py rules count.
    """
    candidates = {
        literal: ControlMarker(
            literal=literal,
            role="separator" if set(item.uses) & _SEPARATOR_METHODS else "suffix",
        )
        for literal, item in evidence.items()
    }
    rows = [(text, rules) for text, rules in records if rules in RENPY_FORMATS]
    joined = "\n".join(text for text, _ in rows)
    # One pass over all record text drops literals no record contains; no marker
    # literal may hold a line break, so the separator cannot create a match.
    candidates = {literal: c for literal, c in candidates.items() if literal in joined}
    del joined
    counts: Counter[str] = Counter()
    suffixes: Counter[str] = Counter()
    for text, rules in rows:
        present = [c for literal, c in candidates.items() if literal in text]
        if not present:
            continue
        for marker in present:
            try:
                hits = occurrences(text, rules, (marker,))[0]
            except ValueError:
                continue
            if hits:
                counts[marker.literal] += 1
                suffixes[marker.literal] += _tail(text, hits) is not None
    known = {marker.literal: marker.role for marker in configured}
    ranked = sorted(
        (literal for literal in candidates if counts[literal]),
        key=lambda literal: (
            -sum(evidence[literal].uses.values()), -counts[literal], literal,
        ),
    )
    return [
        {
            "literal": literal,
            "role": known.get(literal, candidates[literal].role),
            "suggested_role": candidates[literal].role,
            "configured": literal in known,
            "records": counts[literal],
            "suffix_records": suffixes[literal],
            "uses": dict(sorted(evidence[literal].uses.items())),
            "evidence": evidence[literal].lines,
        }
        for literal in ranked[:MAX_PROPOSALS]
    ]


def _verified_members(
    repo: "ProjectRepository", counts: Counter[str],
) -> Iterable[tuple[str, str, str]]:
    """(container, member name, text) of each hash-verified current snapshot member."""
    from unitytranslator.renpy_export import _snapshot_metadata, _sources

    for source in _sources(repo):
        repo.check_cancelled()
        if source.adapter_id != "renpy-scripts":
            continue  # Templates hold generated translation files, not game code.
        try:
            metadata = _snapshot_metadata(repo, source)
        except ValueError:
            counts["skipped_sources"] += 1
            continue
        counts["sources"] += 1
        for member in metadata.get("original_members", ()):
            try:
                raw = base64.b64decode(member["raw_base64"], validate=True)
                if sha256(raw).hexdigest() != member["sha256"]:
                    raise ValueError("Snapshot member hash mismatch.")
                text = raw.decode("utf-8-sig")
            except (KeyError, TypeError, ValueError, binascii.Error):
                counts["unreadable"] += 1
                continue
            name = str(member["name"])
            # Mixed sets record each member's container; otherwise an archive source
            # holds every member and a loose set reads game/<name>.
            container = member.get("container") if isinstance(member, dict) else None
            if not isinstance(container, str):
                container = (
                    source.source_file if source.source_file.casefold().endswith(".rpa")
                    else "game/" + name
                )
            counts["members"] += 1
            yield container, name, text


def snapshot_members(repo: "ProjectRepository") -> tuple[list[tuple[str, str]], dict[str, int]]:
    """Decoded script members of the current verified local Ren'Py snapshots.

    Only complete snapshots whose descriptor matches the active source are read, and
    each member's bytes must match its recorded SHA-256; anything else is counted and
    skipped. Nothing is imported, compiled or executed.
    """
    counts = Counter({"sources": 0, "members": 0, "skipped_sources": 0, "unreadable": 0})
    members = [(name, text) for _, name, text in _verified_members(repo, counts)]
    return members, dict(counts)


def snapshot_member_sources(
    repo: "ProjectRepository",
) -> tuple[list[tuple[str, str, str]], dict[str, int]]:
    """``snapshot_members`` with each member's container (loose path or archive)."""
    counts = Counter({"sources": 0, "members": 0, "skipped_sources": 0, "unreadable": 0})
    members = list(_verified_members(repo, counts))
    return members, dict(counts)


def detect(repo: "ProjectRepository") -> dict[str, Any]:
    """Propose control markers from static evidence in the verified source set."""
    members, counts = snapshot_members(repo)
    evidence = scan_code(members, cancelled=repo.operation_cancelled)
    from unitytranslator.repository import descriptor_format_rules

    def records() -> Iterable[tuple[str, str]]:
        for index, row in enumerate(repo.db.execute(
            "SELECT u.original_key,s.source_text,d.descriptor_json FROM text_units u "
            "JOIN source_revisions s ON s.id=u.source_revision "
            "JOIN source_descriptors d ON d.id=u.logical_source_id "
            "WHERE u.active=1 AND d.adapter_id IN ('renpy-templates','renpy-scripts')"
        )):
            if index % 4096 == 0:
                repo.check_cancelled()
            yield row[1], descriptor_format_rules(row[2], row[0])

    candidates = propose(evidence, records(), repo.control_markers())
    return {"candidates": candidates, **counts}
