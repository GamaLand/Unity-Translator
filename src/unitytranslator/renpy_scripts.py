"""Static audited Ren'Py source subset. No engine imports, deserialization or eval.

Native say IDs follow the audited label/canonical-say/MD5 behavior contract. This
module deliberately excludes executable statements from output. UI keys come only
from explicit literal _() calls and menu choices, never arbitrary string literals.
"""

import ast
import base64
import os
import re
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from hashlib import md5, sha256
from typing import Any

from unitytranslator import record_loaded_source
from unitytranslator.diagnostics import Diagnostic
from unitytranslator.renpy_format import RENPY_FORMAT, RENPY_TAG_FORMAT, tokens
from unitytranslator.renpy_python import (
    PYTHON_BLOCKS_V1,
    PYTHON_BLOCKS_V2,
    PythonSourceView,
    python_source_view,
    source_order,
)
from unitytranslator.renpy_say import (
    SCRIPT_SYNTAX,
    SYNTAX_V2,
    SayShape,
    glued_speaker,
    symbolic_prefix,
    valid_syntax,
)
from unitytranslator.renpy_templates import TemplateDocument, TemplateRecord, quoted_literal
from unitytranslator.source_contracts import SourceDescriptor, SourceSnapshot

record_loaded_source(__name__, __file__)

ADAPTER_ID = "renpy-scripts"
PARSER_VERSION = "renpy-script-8.1.2-v1"
MAX_FILE_BYTES = 2 * 1024 * 1024
# Record, occurrence, input-byte and lexical budgets rise together and stay fail-closed:
# about 250,000 records at the density of the largest inspected source set.
MAX_TOTAL_BYTES = 64 * 1024 * 1024
MAX_FILES = 2048
MAX_RECORDS = 250_000
MAX_OCCURRENCES = 500_000
MAX_LEXEMES = 200000
MAX_TOTAL_LEXEMES = 8_000_000
MAX_PHYSICAL_LINES = 100000
MAX_NATIVE_IDENTIFIER = 2000
SOURCE_NAMESPACE = "source_template"
_LABEL = re.compile(r"label ([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)?|\.[A-Za-z_]\w*)"
                    r"(?:\([\s\S]*\))?( hide)?:\s*$", re.ASCII)
_LABEL_NAME = r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)?|\.[A-Za-z_]\w*"
_ASCII_LABEL = re.compile(_LABEL_NAME, re.ASCII)
# Audited Lexer.label_name over Lexer.word: a word, optionally ".word", or ".word";
# Lexer.match skips whitespace and backslash-newline continuations between parts.
_ENGINE_WORD = r"[A-Za-z_\u00a0-\ufffd][0-9A-Za-z_\u00a0-\ufffd]*"
_ENGINE_SPACE = r"(?:\s|\\\r?\n)*"
_ENGINE_LABEL = re.compile(
    rf"({_ENGINE_WORD})?{_ENGINE_SPACE}(?:\.{_ENGINE_SPACE}({_ENGINE_WORD}))?"
)
_CALL_FROM = re.compile(r"\bfrom (" + _LABEL_NAME + r")\s*$", re.ASCII)
# renpy-symbolic-say-v3: Lexer.keyword and Lexer.match skip any whitespace and
# backslash-newline continuation after `from` (call_statement) and before label
# parameters, `hide` and the colon (label_statement, parse_parameters).
_V3_SPACE = r"(?:\s|\\\r?\n)"
_CALL_FROM_V3 = re.compile(
    r"\bfrom" + _V3_SPACE + r"+(" + _LABEL_NAME + r")\s*$", re.ASCII,
)
_LABEL_V3 = re.compile(
    r"label ([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)?|\.[A-Za-z_]\w*)"
    rf"(?:{_V3_SPACE}*\([\s\S]*\))?(?:{_V3_SPACE}*(?<!\w)(hide))?{_V3_SPACE}*:\s*$",
    re.ASCII,
)
# Python blocks the reader never interprets: their opaque literals (docstrings) are
# ignored evidence under v3, unless they are a literal _() argument.
_PYTHON_HEADS = {"python", "init"}
_IDENTIFIER = re.compile(r"[A-Za-z_]\w*", re.ASCII)
_SKIP_BLOCK = {
    "screen", "style", "transform", "image", "python", "init", "translate", "layeredimage",
    "testcase",
}
_NON_SAY = {
    "jump", "return", "scene", "show", "hide", "with", "play", "stop", "queue",
    "window", "pause", "camera", "define", "default", "menu", "if", "elif",
    "else", "while", "for", "pass",
}
NATIVE_ID_ALLOCATION = "excluded-say-serials-v1"
_ESCAPE = re.compile(r"\\(u([0-9a-fA-F]{1,4})|.)", re.S)


def _squash(value: str) -> str:
    return re.sub(r"\s+", "", value)


def _say_candidates(raw: str) -> set[str]:
    """Over-approximate texts the engine may read from one literal (whitespace-insensitive)."""
    width = 3 if raw[:3] in ('"""', "'''", "```") else 1
    body = raw[width:-width]
    decoded = _ESCAPE.sub(lambda m: chr(int(m[2], 16)) if m[2] else {
        "n": "\n", "{": "{{", "[": "[[", "%": "%%"}.get(m[1], m[1]), body)
    parts = {body, decoded}
    for value in (body, decoded):
        parts.update(re.split(r"\n\s*\n", value))
        parts.update(value.split("\n"))
    return {item for item in map(_squash, parts) if item}


@dataclass(frozen=True)
class Lexeme:
    kind: str
    raw: str
    start: int
    end: int
    line: int


@dataclass
class MenuContext:
    depth: int
    child: int | None = None
    choice_seen: bool = False
    caption_seen: bool = False
    say_seen: bool = False
    pending_group: bool = False


def lex(text: str) -> tuple[dict[int, list[Lexeme]], Counter[str]]:
    """Tokenize comments and quoted spans before interpreting any statement shape."""
    lines: dict[int, list[Lexeme]] = {}
    excluded: Counter[str] = Counter()
    i, line, count = 0, 1, 0
    logical_line: int | None = None
    brackets: list[str] = []
    while i < len(text):
        c = text[i]
        if c == "\t":
            raise ValueError("Tab characters outside comments or literals are unsupported.")
        if c in " \r\n":
            if c == "\n" and not brackets:
                logical_line = None
            line += c == "\n"
            i += 1
            continue
        if c == "\\" and text[i + 1:i + 2] in ("\n", "\r"):
            length = 3 if text[i + 1:i + 3] == "\r\n" else 2
            if text[i + 1:i + length] not in ("\n", "\r\n"):
                raise ValueError("Unsupported Ren'Py line continuation.")
            line += 1
            i += length
            continue
        if c == "#":
            end = text.find("\n", i)
            i = len(text) if end == -1 else end
            continue
        start, start_line = i, line
        if logical_line is None:
            logical_line = start_line
        if c in "\"'`":
            triple = text[i:i + 3] == c * 3
            width = 3 if triple else 1
            i += width
            closed = False
            while i < len(text):
                if text[i] == "\\":
                    line += text[i:i + 2].count("\n")
                    i += 2
                elif text[i:i + width] == c * width:
                    i += width
                    closed = True
                    break
                else:
                    line += text[i] == "\n"
                    i += 1
            if not closed:
                raise ValueError("Unterminated Ren'Py source literal.")
            kind = "string" if not triple and line == start_line and c != "`" else "opaque"
            if kind == "opaque":
                excluded["multiline_or_backtick_literal"] += 1
        elif match := _IDENTIFIER.match(text, i):
            i = match.end()
            kind = "identifier"
        else:
            if c in "([{":
                brackets.append({"(": ")", "[": "]", "{": "}"}[c])
                if len(brackets) > 64:
                    raise ValueError("Ren'Py source expression nesting limit exceeded.")
            elif c in ")]}" and (not brackets or brackets.pop() != c):
                raise ValueError("Unbalanced Ren'Py source expression delimiters.")
            i += 1
            kind = "punctuation"
        count += 1
        if count > MAX_LEXEMES:
            raise ValueError("Ren'Py source lexical token limit exceeded.")
        lines.setdefault(logical_line, []).append(Lexeme(kind, text[start:i], start, i, start_line))
    if brackets:
        raise ValueError("Unterminated Ren'Py source expression.")
    return lines, excluded


def _translation_argument(statement: list[Lexeme], index: int) -> bool:
    """Whether literal ``index`` is an argument of ``_``/``__``/``_p`` the engine scans.

    Mirrors scanstrings.STRING_RE: one or more literals, each with an optional ``u``/``U``
    prefix, directly inside the call parentheses. A literal it misses stays a counted
    coverage gap rather than ignored evidence.
    """
    j = index - 1
    while j >= 0:
        token = statement[j]
        if token.kind in ("string", "opaque") or (
            token.raw in ("u", "U") and token.end == statement[j + 1].start
            and statement[j + 1].kind in ("string", "opaque")
        ):
            j -= 1
            continue
        break
    return j >= 1 and statement[j].raw == "(" and statement[j - 1].raw in ("_", "__", "_p")


def say_literal(raw: str, *, custom_tags: bool = False) -> str:
    """Pinned lexer.string subset: collapse spaces before expanding fixed escapes."""
    body = re.sub(r" +", " ", raw[1:-1])

    def escape(match: re.Match[str]) -> str:
        c = match[1]
        if c in "{[%":
            return c * 2
        if c == "n":
            return "\n"
        if c == "u":
            raise ValueError("Unsupported Unicode source escape.")
        return c

    result = re.sub(r"\\(.)", escape, body)
    tokens(result, custom=custom_tags)
    return result


def munge_filename(member: str) -> str:
    """Audited lexer.munge_filename: the private-name prefix of one source file."""
    name = member.replace("\\", "/").rsplit("/", 1)[-1]
    if name.endswith("_ren.py"):
        name = name[:-7]
    name = os.path.splitext(name)[0].replace(" ", "_")
    return "_m1_" + re.sub(r"[^a-zA-Z0-9_]", lambda m: hex(ord(m[0])), name) + "__"


def _private_call_name(name: str, member: str) -> str:
    """The Label name a call-from ``name`` with ``__`` gets after logical-line munging.

    lexersupport.match_logical_word marks a letter-like word of three or more characters
    beginning with ``__``; list_logical_lines prefixes it only when the rest has no other
    ``__``. Callers pass undotted names that begin with ``_``, so the result also begins
    with ``_`` and Restructurer changes only the alternate, never the label.
    """
    if len(name) >= 3 and name.startswith("__") and "__" not in name[2:]:
        return munge_filename(member) + name[2:]
    return name


def _resolve_label(name: str, global_label: str) -> tuple[str, str]:
    """Audited Lexer.label_name plus set_global_label for one declared name.

    A local ``.name`` resolves under the current global label (empty when there is
    none) and leaves it unchanged; any other name sets the global part.
    """
    if name.startswith("."):
        return (global_label + name if global_label else ""), global_label
    return name, name.split(".")[0]


def _label_context(
    name: str, label: str, alternate: str, exclusions: Counter[str],
) -> tuple[str, str]:
    """Apply one resolved, visible Label node like Restructurer.callback.

    Underscore names only change the alternate ID prefix; the primary label stays.
    A non-ASCII alternate yields IDs that can never equal an accepted ASCII block, so
    it is only reserved. A primary name outside the ASCII subset is counted and its
    say statements are excluded until the next supported label.
    """
    if name.startswith("_"):
        return label, name
    if name and _ASCII_LABEL.fullmatch(name) is None:
        exclusions["unsupported_label"] += 1
        return "", ""
    return name, ""


def menu_header(statement: Sequence[Lexeme], text: str) -> tuple[str, bool]:
    """Read a menu header with the audited menu_statement grammar, never by guessing.

    The engine reads ``menu``, an optional declared label name, optional bracketed
    arguments, ``:`` and the end of the logical line; whitespace, continuations and
    newlines inside the brackets do not change the statement. Only the label name
    affects dialogue identity. Returns the label text (empty when absent) and whether
    it is in the ASCII label subset that the label statement also supports.
    """
    if len(statement) < 2 or statement[0].raw != "menu" or statement[-1].raw != ":" or (
        statement[-1].kind != "punctuation"
    ):
        raise ValueError("Unsupported Ren'Py menu header.")
    body = list(statement[1:-1])
    if body and body[-1].kind == "punctuation" and body[-1].raw == ")":
        depth = 0
        for index in range(len(body) - 1, -1, -1):
            token = body[index]
            if token.kind == "punctuation" and token.raw in ")]}":
                depth += 1
            elif token.kind == "punctuation" and token.raw in "([{":
                depth -= 1
                if depth == 0:
                    break
        if depth != 0 or body[index].raw != "(":
            raise ValueError("Unsupported Ren'Py menu header.")
        body = body[:index]
    if not body:
        return "", True
    span = text[body[0].start:body[-1].end]
    match = _ENGINE_LABEL.fullmatch(span)
    if match is None or not (match[1] or match[2]):
        raise ValueError("Unsupported Ren'Py menu header.")
    name = (match[1] or "") + ("." + match[2] if match[2] else "")
    return name, _ASCII_LABEL.fullmatch(name) is not None


def native_identifier(
    label: str, speaker: str, text: str, *, attributes: tuple[str, ...] = (),
    temporary_attributes: tuple[str, ...] = (), nointeract: bool = False,
    explicit_id: str = "",
) -> str:
    """Reproduce canonical symbolic Say data, never executable AST nodes."""
    literal = quoted_literal(text)
    literal = re.sub(r"(?<= ) ", r"\\ ", literal)
    code = SayShape(speaker, attributes, temporary_attributes, nointeract).statement(literal)
    if explicit_id:
        code += " id " + explicit_id
    return label.replace(".", "_") + "_" + md5(
        (code + "\r\n").encode("utf-8"), usedforsecurity=False,
    ).hexdigest()[:8]


@dataclass(frozen=True)
class ScriptDocument:
    document: TemplateDocument
    fingerprint: str
    members: tuple[dict[str, Any], ...]
    locations: tuple[dict[str, Any], ...]
    exclusions: dict[str, int]
    syntax_version: str = SYNTAX_V2

    def snapshot(self, relative: str, source_language: str) -> SourceSnapshot:
        base = self.document.snapshot(relative, source_language)
        logical = PARSER_VERSION + ":" + relative
        source = SourceDescriptor(
            logical, ADAPTER_ID, PARSER_VERSION, PARSER_VERSION, relative, -1,
            source_language, self.fingerprint, base.source.format_rules,
        )
        metadata = {
            **base.metadata, "logical_id": logical, "parser_version": PARSER_VERSION,
            "syntax_version": self.syntax_version, "native_id_allocation": NATIVE_ID_ALLOCATION,
            "input_kind": "original_source", "original_members": list(self.members),
            "locations": list(self.locations), "exclusions": self.exclusions,
        }
        return SourceSnapshot(source, tuple(
            replace(unit, context=unit.context + "; parser=" + PARSER_VERSION)
            for unit in base.units
        ), metadata)


def parse_scripts(
    members: Iterable[tuple[str, bytes]], fingerprint: str, *,
    cancelled: Callable[[], bool] = lambda: False,
    reserved_attributes: frozenset[str] = frozenset(),
    python_dialect: str | None = None,
    custom_tags: bool = False,
    say_syntax: str = SCRIPT_SYNTAX,
) -> ScriptDocument:
    """Read a complete selected container's plain dialogue and explicit string keys.

    ``custom_tags`` accepts balanced custom tags (renpy-text-v3); every statement that
    the base rule reads keeps its record and native ID. ``say_syntax`` selects the fixed
    symbolic-say grammar; renpy-symbolic-say-v2 reproduces the earlier reading exactly,
    and v3 keeps every v2 record and native ID while reading more statements.
    """
    v3 = valid_syntax(say_syntax) != SYNTAX_V2
    records: list[TemplateRecord] = []
    originals = []
    locations: list[dict[str, Any]] = []
    exclusions: Counter[str] = Counter()
    ids: set[str] = set()
    strings: dict[str, int] = {}
    view: PythonSourceView | None = None
    suspects: dict[tuple[object, ...], str] = {}

    def add(
        kind: str, block: str, speaker: str, value: str, token: Lexeme, member: str,
        shape: SayShape | None = None,
    ) -> None:
        shape = shape or SayShape()
        if not value.strip():
            exclusions["empty_text"] += 1
            return
        if "__" in value:
            exclusions["private_name_munging"] += 1
            return
        try:
            tokens(value, custom=custom_tags)
        except ValueError:
            exclusions["unsupported_text_syntax"] += 1
            return
        start, end = (view.span(token.start, token.end, token.line) if view is not None
                      else (token.start, token.end))
        location = {"member": member, "line": token.line, "start": start,
                    "end": end, "kind": kind, "block": block}
        if len(locations) >= MAX_OCCURRENCES:
            raise ValueError("Ren'Py source occurrence limit exceeded.")
        if kind == "string" and value in strings:
            location["record"] = strings[value]
            locations.append(location)
            return
        if len(records) >= MAX_RECORDS:
            raise ValueError("Ren'Py source record limit exceeded.")
        location["record"] = len(records)
        locations.append(location)
        if kind == "string":
            strings[value] = len(records)
        records.append(TemplateRecord(
            kind, block, 0, speaker, value, "", start, end, token.line,
            shape.attributes, shape.temporary_attributes, shape.nointeract,
        ))

    # Lists retain the legacy sorting contract. A streaming reader supplies an
    # already sorted inventory; never materialize all original bytes to sort it.
    ordered = (sorted(members, key=lambda item: source_order(item[0]))
               if isinstance(members, Sequence) else members)
    count, total, lexical_total, previous = 0, 0, 0, ""
    for member, raw in ordered:
        if cancelled():
            raise ValueError("Source extraction was cancelled.")
        count += 1
        total += len(raw)
        if count > MAX_FILES or total > MAX_TOTAL_BYTES:
            raise ValueError("Ren'Py source container bounds exceeded.")
        order = source_order(member)
        if order <= previous:
            raise ValueError("Ren'Py source inventory is duplicate or out of order.")
        previous = order
        if len(raw) > MAX_FILE_BYTES:
            raise ValueError("Ren'Py source member size limit exceeded.")
        if b"register_statement" in raw:
            raise ValueError(
                "Custom Ren'Py statements require a separately verified source profile."
            )
        text = raw.decode("utf-8-sig")
        if "\x00" in text:
            raise ValueError("NUL characters are outside the source subset.")
        if len(text.splitlines()) > MAX_PHYSICAL_LINES:
            raise ValueError("Ren'Py source physical line count limit exceeded.")
        if any(len(line) > 65536 for line in text.split("\n")):
            raise ValueError("Ren'Py source physical line limit exceeded.")
        originals.append({"name": member, "sha256": sha256(raw).hexdigest(),
                          "raw_base64": base64.b64encode(raw).decode("ascii")})
        view = None
        if member.endswith("_ren.py"):
            if python_dialect not in (PYTHON_BLOCKS_V1, PYTHON_BLOCKS_V2):
                raise ValueError("The _ren.py source conversion contract has not been verified.")
            if raw.startswith(b"\xef\xbb\xbf") and python_dialect == PYTHON_BLOCKS_V1:
                raise ValueError("A BOM in _ren.py requires the verified BOM-aware source dialect.")
            view = python_source_view(text)
            text = view.text
            exclusions["renpy_python_ignored_lines"] += view.ignored_lines
            originals[-1]["source_dialect"] = python_dialect
        statements, skipped = lex(text)
        lexical_total += sum(len(statement) for statement in statements.values())
        if lexical_total > MAX_TOTAL_LEXEMES:
            raise ValueError("Ren'Py source total lexical token limit exceeded.")
        if v3:
            # Opaque literals are classified by scope below, once per lexeme.
            skipped.pop("multiline_or_backtick_literal", None)
        exclusions.update(skipped)
        python_indent: int | None = None
        label, global_label, alternate = "", "", ""
        blocked_indent: int | None = None
        menus: list[MenuContext] = []
        pending_translatable = False
        # A group only continues in the block of its voice/nvl clear statement; the
        # engine flushes a trailing group when its nested block ends.
        pending_indent = 0
        # Lexer.subblock_lexer copies global_label into each block, so a nested label
        # or named menu changes it only for that block: [statement indent, value].
        scopes: list[list[Any]] = [[0, ""]]
        physical_lines = text.split("\n")
        preexisting: set[str] = set()
        opaque_indent: int | None = None
        for number, statement in statements.items():
            if number % 1024 == 0 and cancelled():
                raise ValueError("Source extraction was cancelled.")
            physical = physical_lines[number - 1]
            indent = len(physical) - len(physical.lstrip(" "))
            if opaque_indent is not None:
                if indent > opaque_indent:
                    continue
                opaque_indent = None
            head = statement[0].raw
            if head in _SKIP_BLOCK:
                if statement[-1].raw == ":":
                    opaque_indent = indent
                continue
            if head in _NON_SAY or head in ("label", "call", "$"):
                continue
            if not any(item.kind == "string" for item in statement):
                continue
            for i, item in enumerate(statement[:-1]):
                if item.raw == "id" and statement[i + 1].kind == "identifier":
                    preexisting.add(statement[i + 1].raw)

        serials: dict[str, int] = {}

        def unique(
            base: str, reserved: set[str] = preexisting, allocated: dict[str, int] = serials,
        ) -> str:
            if len(base) > MAX_NATIVE_IDENTIFIER:
                raise ValueError("Ren'Py native identifier size limit exceeded.")
            serial = allocated.get(base, 0)
            candidate = base if serial == 0 else base + "_" + str(serial)
            while candidate in ids or candidate in reserved:
                serial += 1
                if serial % 1024 == 0 and cancelled():
                    raise ValueError("Source extraction was cancelled.")
                candidate = base + "_" + str(serial)
            allocated[base] = serial + 1
            return candidate

        for number, statement in statements.items():
            line = physical_lines[number - 1]
            if number % 1024 == 0 and cancelled():
                raise ValueError("Source extraction was cancelled.")
            statement_text = text[statement[0].start:statement[-1].end]
            indent = len(line) - len(line.lstrip(" "))
            menus = [menu for menu in menus if indent > menu.depth]
            if menus and menus[-1].child is None:
                menus[-1].child = indent
            direct_menu_item = bool(menus and indent == menus[-1].child)
            if pending_translatable and indent != pending_indent:
                pending_translatable = False
            scopes[-1][1] = global_label
            while len(scopes) > 1 and scopes[-1][0] > indent:
                scopes.pop()
            if scopes[-1][0] < indent:
                scopes.append([indent, scopes[-1][1]])
            global_label = scopes[-1][1]
            head = statement[0].raw
            if v3:
                if python_indent is not None and indent <= python_indent:
                    python_indent = None
                in_python = python_indent is not None or head == "$"
                for i, token in enumerate(statement):
                    if token.kind != "opaque":
                        continue
                    exclusions["python_opaque_literal"
                               if in_python and not _translation_argument(statement, i)
                               else "multiline_or_backtick_literal"] += 1
                if python_indent is None and statement[-1].raw == ":" and (
                    head == "python" or (head in _PYTHON_HEADS and any(
                        item.kind == "identifier" and item.raw == "python"
                        for item in statement
                    ))
                ):
                    python_indent = indent
            for i, token in enumerate(statement):
                if token.raw != "_" or (i and statement[i - 1].raw == "."):
                    continue
                if [t.kind for t in statement[i + 1:i + 4]] != [
                    "punctuation", "string", "punctuation",
                ] or [statement[i + 1].raw, statement[i + 3].raw] != ["(", ")"]:
                    continue
                literal = statement[i + 2]
                try:
                    value = ast.literal_eval(literal.raw)
                    if not isinstance(value, str):
                        raise ValueError("Not a literal UI key.")
                except (ValueError, SyntaxError):
                    exclusions["unsupported_ui_literal"] += 1
                else:
                    # Resource/coverage failures must abort the complete source set,
                    # never masquerade as one unsupported literal and activate a prefix.
                    add("string", "strings", "", value, literal, member)
            if blocked_indent is not None:
                if indent > blocked_indent:
                    continue
                blocked_indent = None
            if head in _SKIP_BLOCK or (head == "$" and len(statement) > 1):
                if statement[-1].raw == ":":
                    blocked_indent = indent
                pending_translatable = False
                continue
            if head == "label":
                match = (_LABEL_V3 if v3 else _LABEL).fullmatch(statement_text)
                if match is None:
                    label, global_label, alternate = "", "", ""
                    exclusions["unsupported_label"] += 1
                else:
                    name = match[1]
                    if "__" in name:
                        label, global_label, alternate = "", "", ""
                        exclusions["private_name_munging"] += 1
                        continue
                    name, global_label = _resolve_label(name, global_label)
                    # Underscore labels create alternate IDs under the preceding normal label.
                    if not match[2]:
                        label, alternate = _label_context(name, label, alternate, exclusions)
                pending_translatable = False
                continue
            if head == "call":
                match = (_CALL_FROM_V3 if v3 else _CALL_FROM).search(statement_text)
                if match:
                    name = match[1]
                    if "__" in name and v3 and name.startswith("_") and "." not in name:
                        # Munging changes only the alternate; the label stays.
                        label, alternate = _label_context(
                            _private_call_name(name, member), label, alternate, exclusions,
                        )
                        pending_translatable = False
                        continue
                    if "__" in name:
                        label, alternate = "", ""
                        exclusions["private_name_munging"] += 1
                        continue
                    if name.startswith("."):
                        name = global_label + name if global_label else ""
                    label, alternate = _label_context(name, label, alternate, exclusions)
                elif any(item.kind == "identifier" and item.raw == "from" for item in statement):
                    label, alternate = "", ""
                    exclusions["unsupported_call_from_label"] += 1
                pending_translatable = False
                continue
            # Only the audited translatable registrations (voice, voice sustain and
            # nvl clear) join the following say; nvl show/hide flush a group.
            if head == "voice" or (
                head == "nvl" and len(statement) == 2 and statement[1].raw == "clear"
            ):
                pending_translatable, pending_indent = True, indent
                exclusions["voice_or_nvl_group"] += 1
                continue
            if head == "nvl" and not any(
                item.kind in ("string", "opaque") for item in statement
            ):
                pending_translatable = False
                continue
            # Any other nvl head with a literal is a say by the `nvl` character (a menu
            # item); the say path counts it as an unsupported prefix.
            if head in _NON_SAY:
                if head == "menu":
                    name, _ = menu_header(statement, text)
                    menus.append(MenuContext(
                        indent, pending_group=pending_translatable and not name,
                    ))
                    if name:
                        # The engine resolves a menu name like a label statement; a
                        # primary name outside the subset excludes the following say
                        # statements until the next supported label.
                        name, global_label = _resolve_label(name, global_label)
                        if "__" in name:
                            label, global_label, alternate = "", "", ""
                            exclusions["private_name_munging"] += 1
                        else:
                            label, alternate = _label_context(
                                name, label, alternate, exclusions,
                            )
                pending_translatable = False
                continue
            literal_index = next((
                i for i, item in enumerate(statement) if item.kind in ("string", "opaque")
            ), -1)
            if literal_index < 0:
                pending_translatable = False
                continue
            literal_token = statement[literal_index]
            raw_prefix = text[statement[0].start:literal_token.start]
            if literal_index and statement[literal_index - 1].raw in ("r", "R") and (
                statement[literal_index - 1].end == literal_token.start
            ):
                raw_prefix = raw_prefix[:-1]
            suffix_key = _squash(text[literal_token.end:statement[-1].end])
            explicit_nointeract = suffix_key.startswith("nointeract")
            if explicit_nointeract:
                suffix_key = suffix_key.removeprefix("nointeract")
            # Effective nointeract: explicit, or implied for a speaker's say inside a menu.
            say_key = (label.replace(".", "_"), _squash(raw_prefix), suffix_key,
                       explicit_nointeract or (direct_menu_item and bool(_squash(raw_prefix))))

            def suspect(
                key: tuple[object, ...] = say_key, token: Lexeme = literal_token,
                where: str = member + ":" + str(literal_token.line),
                grouped: bool = pending_translatable or (
                    direct_menu_item and menus[-1].pending_group
                ),
            ) -> None:
                # Engine still allocates an ID here; its base may equal an accepted one.
                # A voice/nvl group hashes the whole group's code, so its base differs.
                if grouped:
                    return
                if key[0]:
                    for candidate in _say_candidates(token.raw):
                        suspects.setdefault((*key, candidate), where)

            if head == "extend":
                exclusions["extend_say"] += 1
                suspect()
                pending_translatable = False
                extend_tail = statement[literal_index + 1:]
                extend_nointeract = bool(extend_tail and extend_tail[0].raw == "nointeract")
                if extend_nointeract:
                    extend_tail = extend_tail[1:]
                try:
                    if (not label or literal_token.kind != "string" or extend_tail
                            or text[literal_token.start - 1] != " "):
                        raise ValueError("Not a computable continuation.")
                    rest = symbolic_prefix(re.sub(r"\s+", " ", ("x" + raw_prefix.strip()[6:])))
                    extend_value = say_literal(literal_token.raw, custom_tags=custom_tags)
                except ValueError:
                    continue
                # The engine allocates continuation IDs like any other say.
                extend_base = native_identifier(
                    label, "extend", extend_value, attributes=rest.attributes,
                    temporary_attributes=rest.temporary_attributes,
                    nointeract=extend_nointeract or (direct_menu_item and True),
                )
                extend_digest = extend_base.rsplit("_", 1)[-1]
                ids.add(unique(extend_base))
                if alternate:
                    ids.add(unique(alternate.replace(".", "_") + "_" + extend_digest))
                continue
            if v3 and literal_index == 1 and statement[0].raw == "r" and (
                statement[0].end == literal_token.start
            ):
                # lexer.string reads a glued lowercase r as a raw narration literal.
                exclusions["raw_say_literal"] += 1
                suspect()
                pending_translatable = False
                continue
            try:
                if literal_index and text[statement[literal_index].start - 1] != " " and not (
                    v3 and glued_speaker(
                        text[statement[0].start:literal_token.start], say_syntax,
                    )
                ):
                    raise ValueError("Missing say separator.")
                prefix = "" if literal_index == 0 else text[
                    statement[0].start:statement[literal_index].start
                ].strip()
                shape = symbolic_prefix(re.sub(r"\s+", " ", prefix), say_syntax)
                if any(name.lstrip("-") in reserved_attributes for name in (
                    *shape.attributes, *shape.temporary_attributes,
                )):
                    raise ValueError("Reserved image attribute for the source dialect.")
                if "__" in prefix:
                    exclusions["private_name_munging"] += 1
                    suspect()
                    pending_translatable = False
                    continue
            except ValueError:
                exclusions["unsupported_say_prefix"] += 1
                suspect()
                pending_translatable = False
                continue
            speaker = shape.speaker
            literal = statement[literal_index]
            if literal.kind != "string":
                # Plain non-translatable statements terminate voice/nvl groups.
                suspect()
                pending_translatable = False
                continue
            if speaker == "r" and statement[0].end == literal.start:
                exclusions["raw_say_literal"] += 1
                suspect()
                continue
            tail = statement[literal_index + 1:]
            nointeract = bool(tail and tail[0].raw == "nointeract")
            if nointeract:
                tail = tail[1:]
            shape = replace(shape, nointeract=nointeract or (direct_menu_item and bool(speaker)))
            explicit_id = ""
            if len(tail) == 2 and tail[0].raw == "id" and tail[1].kind == "identifier":
                explicit_id = tail[1].raw
                if "__" in explicit_id:
                    exclusions["private_name_munging"] += 1
                    suspect()
                    pending_translatable = False
                    continue
                if explicit_id in {"strings", "python", "style", "default", "None"}:
                    exclusions["unsupported_explicit_identifier"] += 1
                    suspect()
                    # An excluded say still closes a voice/nvl group upstream.
                    pending_translatable = False
                    continue
                tail = []
            try:
                value = say_literal(literal.raw, custom_tags=custom_tags)
            except ValueError:
                exclusions["unsupported_say_literal"] += 1
                suspect()
                pending_translatable = False
                continue
            if "__" in value:
                exclusions["private_name_munging"] += 1
                suspect()
                pending_translatable = False
                continue
            if not speaker and not nointeract and not explicit_id and direct_menu_item and (
                not tail or (tail[0].raw in (":", "if") and tail[-1].raw == ":")
            ):
                if tail:
                    menus[-1].choice_seen = True
                else:
                    if menus[-1].say_seen:
                        raise ValueError("Menu captions and say statements cannot be mixed.")
                    menus[-1].caption_seen = True
                add("string", "strings", "", value, literal, member)
            elif direct_menu_item and not speaker:
                exclusions["unsupported_menu_item"] += 1
            elif direct_menu_item and (
                menus[-1].choice_seen or menus[-1].caption_seen or menus[-1].say_seen
            ):
                # The engine moves a menu's say before its choices. Defer lexical
                # layouts requiring reordered serial allocation rather than guess IDs.
                raise ValueError(
                    "Menu say ordering requires separately verified native-ID mapping."
                )
            elif tail or not label or pending_translatable or (
                direct_menu_item and menus[-1].pending_group
            ):
                exclusions["unsupported_say_suffix" if tail else (
                    "say_without_label" if not label else "say_in_voice_or_nvl_group"
                )] += 1
                if tail:
                    # Voice/nvl groups hash the whole group's code, so their base cannot
                    # equal a plain say's base; only suffix exclusions stay suspects.
                    suspect()
            else:
                where = suspects.get((*say_key, _squash(value)))
                if where is not None:
                    raise Diagnostic(
                        "An excluded say statement at {p0} may share the native "
                        "dialogue ID base of a later statement; serials are ambiguous.", p0=where,
                    )
                if direct_menu_item:
                    menus[-1].say_seen = True
                base = native_identifier(
                    label, speaker, value, attributes=shape.attributes,
                    temporary_attributes=shape.temporary_attributes,
                    nointeract=shape.nointeract, explicit_id=explicit_id,
                )
                digest = base.rsplit("_", 1)[-1]
                base = unique(base)
                alternate_id = ""
                if alternate:
                    alternate_id = unique(alternate.replace(".", "_") + "_" + digest)
                elif explicit_id:
                    alternate_id = base
                block = explicit_id or base
                if len(block) > MAX_NATIVE_IDENTIFIER:
                    raise ValueError("Ren'Py native identifier size limit exceeded.")
                if block in ids:
                    raise ValueError("Ambiguous native Ren'Py dialogue identifier.")
                ids.add(block)
                if alternate_id:
                    ids.add(alternate_id)
                add("dialogue", block, speaker, value, literal, member, shape)
            pending_translatable = False
    if not records:
        raise ValueError("No supported translatable source statements were found.")
    # A data-only normalized intermediate; retained originals are the source authority.
    document = TemplateDocument(
        b"", SOURCE_NAMESPACE, tuple(records),
        format_rules=RENPY_TAG_FORMAT if custom_tags else RENPY_FORMAT,
    )
    return ScriptDocument(
        document, fingerprint, tuple(originals), tuple(locations), dict(exclusions),
        say_syntax,
    )
