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
from unitytranslator.renpy_format import (
    RENPY_FORMAT,
    RENPY_SELF_CLOSING_FORMAT,
    RENPY_TAG_FORMAT,
    gated_tokens,
)
from unitytranslator.renpy_python import (
    PYTHON_BLOCKS_V1,
    PYTHON_BLOCKS_V2,
    PythonSourceView,
    python_source_view,
    source_order,
)
from unitytranslator.renpy_say import (
    ARGUMENT_VALUE,
    LITERAL_SPEAKER,
    SAY_FEATURES,
    SCRIPT_SYNTAX,
    SYNTAX_V2,
    SYNTAX_V4,
    SayShape,
    argument_name,
    arguments_text,
    glued_speaker,
    literal_speaker_shape,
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


def _say_candidates(raw: str, engine_v4: bool = False) -> set[str]:
    """Over-approximate texts the engine may read from one literal (whitespace-insensitive).

    ``engine_v4`` (renpy-symbolic-say-v4 suspects) adds what the engine reads but the v3
    candidates missed: list_logical_lines drops every carriage return inside literals,
    and Lexer.string deletes a bare ``\\u``. The v2/v3 candidate set is unchanged.
    """
    width = 3 if raw[:3] in ('"""', "'''", "```") else 1
    body = raw[width:-width]
    bodies = [body]
    if engine_v4 and "\r" in body:
        bodies.append(body.replace("\r", ""))
    values: list[str] = []
    for item in bodies:
        values.append(item)
        values.append(_ESCAPE.sub(lambda m: chr(int(m[2], 16)) if m[2] else {
            "n": "\n", "{": "{{", "[": "[[", "%": "%%"}.get(m[1], m[1]), item))
        if engine_v4:
            values.append(_ESCAPE.sub(lambda m: chr(int(m[2], 16)) if m[2] else {
                "n": "\n", "{": "{{", "[": "[[", "%": "%%", "u": ""}.get(m[1], m[1]), item))
    parts = set(values)
    for value in values:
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


def say_literal(
    raw: str, *, custom_tags: bool = False, self_closing_tags: frozenset[str] | None = None,
    unicode_escapes: bool = False,
) -> str:
    """Pinned lexer.string subset: collapse spaces before expanding fixed escapes.

    ``unicode_escapes`` (renpy-symbolic-say-v4) decodes ``\\u`` with one to four hex
    digits as the engine does; a bare ``\\u`` (deleted upstream) and a decoded carriage
    return (hashed differently by the template writer) stay unsupported. It also drops
    raw carriage returns inside the literal like list_logical_lines; an escaped one,
    which changes what the escape applies to, stays unsupported.
    ``self_closing_tags`` selects renpy-text-v4 reading: a standalone custom tag must
    name a statically registered self-closing tag.
    """
    if unicode_escapes and "\r" in raw:
        if "\\\r" in raw:
            raise ValueError("Invalid Ren'Py string literal.")
        raw = raw.replace("\r", "")
    body = re.sub(r" +", " ", raw[1:-1])

    def escape(match: re.Match[str]) -> str:
        c = match[1]
        if c[0] == "u":
            if not unicode_escapes or not match[2] or int(match[2], 16) == 0x0D:
                raise ValueError("Unsupported Unicode source escape.")
            return chr(int(match[2], 16))
        if c in "{[%":
            return c * 2
        if c == "n":
            return "\n"
        return c

    result = re.sub(r"\\(u([0-9a-fA-F]{1,4})|.)" if unicode_escapes else r"\\(.)", escape, body)
    gated_tokens(result, custom=custom_tags, standalone_tags=self_closing_tags)
    return result


def _v3_literal(raw: str, *, custom_tags: bool) -> bool:
    """Whether the renpy-symbolic-say-v3 and renpy-text-v3 rules read this say literal."""
    try:
        say_literal(raw, custom_tags=custom_tags)
    except ValueError:
        return False
    return True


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
        raise SourceMemberError("Unsupported Ren'Py menu header.")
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
            raise SourceMemberError("Unsupported Ren'Py menu header.")
        body = body[:index]
    if not body:
        return "", True
    span = text[body[0].start:body[-1].end]
    match = _ENGINE_LABEL.fullmatch(span)
    if match is None or not (match[1] or match[2]):
        raise SourceMemberError("Unsupported Ren'Py menu header.")
    name = (match[1] or "") + ("." + match[2] if match[2] else "")
    return name, _ASCII_LABEL.fullmatch(name) is not None


def native_identifier(
    label: str, speaker: str, text: str, *, attributes: tuple[str, ...] = (),
    temporary_attributes: tuple[str, ...] = (), nointeract: bool = False,
    explicit_id: str = "", arguments: str = "",
) -> str:
    """Reproduce canonical symbolic Say data, never executable AST nodes.

    Say.get_code order: who, attributes, temporary attributes, what, nointeract,
    ``id``, then the canonical arguments.
    """
    literal = quoted_literal(text)
    literal = re.sub(r"(?<= ) ", r"\\ ", literal)
    code = SayShape(speaker, attributes, temporary_attributes, nointeract).statement(literal)
    if explicit_id:
        code += " id " + explicit_id
    if arguments:
        code += " " + arguments
    return label.replace(".", "_") + "_" + md5(
        (code + "\r\n").encode("utf-8"), usedforsecurity=False,
    ).hexdigest()[:8]


def say_clauses(tail: Sequence[Lexeme], line: int) -> tuple[bool, str, str]:
    """renpy-symbolic-say-v4 finish_say clauses after the literal, in any order.

    Accepts ``nointeract``, ``id NAME`` and one keyword=string argument list, each at
    most once and on the literal's physical line. Returns (nointeract, explicit id,
    canonical arguments). Anything else (``with``, positional, starred or non-string
    arguments, ``==``, a trailing comma or whitespace before ``,``/``)``) is refused.
    """
    if not tail or any(token.line != line for token in tail):
        raise ValueError("Unsupported Ren'Py say suffix.")
    nointeract = False
    explicit_id: str | None = None
    arguments: str | None = None
    index = 0
    while index < len(tail):
        token = tail[index]
        if token.kind == "identifier" and token.raw == "nointeract" and not nointeract:
            nointeract = True
            index += 1
        elif token.kind == "identifier" and token.raw == "id" and explicit_id is None and (
            index + 1 < len(tail) and tail[index + 1].kind == "identifier"
        ):
            explicit_id = tail[index + 1].raw
            index += 2
        elif token.kind == "punctuation" and token.raw == "(" and arguments is None:
            pairs: list[tuple[str, str]] = []
            index += 1
            while True:
                group = tail[index:index + 4]
                if len(group) != 4:
                    raise ValueError("Unsupported Ren'Py say suffix.")
                name, equals, value, after = group
                if (
                    name.kind != "identifier" or equals.kind != "punctuation"
                    or equals.raw != "=" or value.kind != "string"
                    or ARGUMENT_VALUE.fullmatch(value.raw) is None
                    or after.kind != "punctuation" or after.raw not in (",", ")")
                    or value.end != after.start or not argument_name(name.raw)
                ):
                    raise ValueError("Unsupported Ren'Py say suffix.")
                pairs.append((name.raw, value.raw))
                index += 4
                if after.raw == ")":
                    break
            arguments = arguments_text(pairs)
        else:
            raise ValueError("Unsupported Ren'Py say suffix.")
    return nointeract, explicit_id or "", arguments or ""


def clause_key(tail: Sequence[Lexeme], text: str) -> tuple[str, bool] | None:
    """The v4 suspect key of a say tail: order-insensitive ``id`` and argument parts.

    Returns (``id`` part + squashed argument group, nointeract flag), or None when a
    lexeme outside ``nointeract``, ``id NAME`` and balanced parentheses appears; the
    caller then keeps the v3 key. A trailing comma inside the group is dropped, so
    refused forms whose engine code can equal an accepted one share its key.
    """
    flag = False
    identifier = arguments = ""
    index = 0
    while index < len(tail):
        token = tail[index]
        if token.kind == "identifier" and token.raw == "nointeract":
            flag = True
            index += 1
        elif token.kind == "identifier" and token.raw == "id" and index + 1 < len(tail) and (
            tail[index + 1].kind == "identifier"
        ):
            identifier = "id" + tail[index + 1].raw
            index += 2
        elif token.kind == "punctuation" and token.raw == "(":
            depth, end = 0, index
            while end < len(tail):
                if tail[end].kind == "punctuation" and tail[end].raw == "(":
                    depth += 1
                elif tail[end].kind == "punctuation" and tail[end].raw == ")":
                    depth -= 1
                    if depth == 0:
                        break
                end += 1
            if end == len(tail):
                return None
            arguments = re.sub(r",\)$", ")", _squash(text[token.start:tail[end].end]))
            index = end + 1
        else:
            return None
    return identifier + arguments, flag


@dataclass(frozen=True)
class ScriptDocument:
    document: TemplateDocument
    fingerprint: str
    members: tuple[dict[str, Any], ...]
    locations: tuple[dict[str, Any], ...]
    exclusions: dict[str, int]
    syntax_version: str = SYNTAX_V2
    # renpy-text-v4 registration evidence; the metadata key exists only under v4.
    custom_tag_evidence: dict[str, Any] | None = None
    # Texts of says excluded only because a skipped member may hold their dialogue ID.
    unproven_texts: tuple[str, ...] = ()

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
        if self.custom_tag_evidence is not None:
            metadata["self_closing_custom_tags"] = self.custom_tag_evidence
        return SourceSnapshot(source, tuple(
            replace(unit, context=unit.context + "; parser=" + PARSER_VERSION)
            for unit in base.units
        ), metadata)


class SourceMemberError(Diagnostic):
    """One member's own statements are outside the subset; other members stay readable.

    Cancellation and every limit on the whole set never use it: a resource failure must
    abort the complete source set instead of passing as one unreadable file.
    """


class UnreadableSourceError(Diagnostic):
    """No member was readable; the message already names the first one and its reason."""


# Label names an unreadable member may declare: every spelling of ``label name`` and
# ``menu name`` up to its parameters or colon, and of ``call ... from name`` up to the
# line end. Lookaheads consume nothing, so prose ending in "menu" hides no declaration;
# a match in a comment or text only excludes more says.
_NAME_PARTS = (
    r"(?:([^\W\d]\w*)(?:[\s\\]*\.[\s\\]*([^\W\d]\w*))?|\.[\s\\]*([^\W\d]\w*))"
)
_LABEL_NAMES = re.compile(
    rf"\b(?:label|menu)\b(?=[\s\\]*{_NAME_PARTS}[\s\\]*(?:[:(]|hide\b))"
    rf"|\bfrom\b(?=[\s\\]*{_NAME_PARTS}[ \t\\]*(?:[^\S \t]|#|\Z))"
)
_CLAUSE_IDS = re.compile(r"\bid\b(?=[\s\\]+([^\W\d]\w*))")


def _member_statements(
    member: str, raw: bytes, python_dialect: str | None,
) -> tuple[str, PythonSourceView | None, dict[int, list[Lexeme]], Counter[str]]:
    """Decode and tokenize one member; every refusal here belongs to this member alone."""
    text = raw.decode("utf-8-sig")
    if "\x00" in text:
        raise ValueError("NUL characters are outside the source subset.")
    if len(text.splitlines()) > MAX_PHYSICAL_LINES:
        raise ValueError("Ren'Py source physical line count limit exceeded.")
    if any(len(line) > 65536 for line in text.split("\n")):
        raise ValueError("Ren'Py source physical line limit exceeded.")
    view = None
    if member.endswith("_ren.py"):
        if raw.startswith(b"\xef\xbb\xbf") and python_dialect == PYTHON_BLOCKS_V1:
            raise ValueError("A BOM in _ren.py requires the verified BOM-aware source dialect.")
        view = python_source_view(text)
        text = view.text
    statements, skipped = lex(text)
    return text, view, statements, skipped


def parse_scripts(
    members: Iterable[tuple[str, bytes]], fingerprint: str, *,
    cancelled: Callable[[], bool] = lambda: False,
    reserved_attributes: frozenset[str] = frozenset(),
    python_dialect: str | None = None,
    custom_tags: bool = False,
    say_syntax: str = SCRIPT_SYNTAX,
    say_features: str | None = None,
    self_closing_tags: bool = False,
    tag_evidence: dict[str, Any] | None = None,
    skip_unreadable: bool = False,
    unreadable: frozenset[str] = frozenset(),
) -> ScriptDocument:
    """Read a complete selected container's plain dialogue and explicit string keys.

    ``custom_tags`` accepts balanced custom tags (renpy-text-v3); every statement that
    the base rule reads keeps its record and native ID. ``self_closing_tags`` reads and
    declares renpy-text-v4: a static prepass over the complete member set
    (``renpy_custom_tags``) finds the registered self-closing tags before any statement
    is read, and a standalone custom tag outside them stays excluded. A streaming caller
    passes that prepass result as ``tag_evidence``. ``say_syntax`` selects the fixed
    symbolic-say grammar; renpy-symbolic-say-v2 reproduces the earlier reading exactly,
    v3 keeps every v2 record and native ID while reading more statements, and v4 keeps
    every v3 record and native ID. Under v4, literal speakers and say arguments need
    ``say_features`` to name the verified say-feature contracts; ``\\u`` escapes decode
    under v4 alone.

    By default one member outside the subset refuses the whole set. With
    ``skip_unreadable`` its records are dropped and its entry in ``members`` names the
    reason under ``unreadable``; ``unreadable`` names members a stored snapshot already
    left out, which are never read again. The engine keeps dialogue IDs unique across
    files, so a later say under a label name a skipped member also holds could share an
    ID base with it, and an ID written in such a member may equal one read elsewhere;
    these says are excluded and counted.
    """
    v3 = valid_syntax(say_syntax) != SYNTAX_V2
    v4 = say_syntax == SYNTAX_V4
    features = v4 and say_features == SAY_FEATURES
    standalone: frozenset[str] | None = None
    evidence: dict[str, Any] | None = None
    records: list[TemplateRecord] = []
    originals: list[dict[str, Any]] = []
    locations: list[dict[str, Any]] = []
    exclusions: Counter[str] = Counter()
    ids: set[str] = set()
    strings: dict[str, int] = {}
    view: PythonSourceView | None = None
    suspects: dict[tuple[object, ...], str] = {}
    added_ids: list[str] = []
    added_suspects: list[tuple[object, ...]] = []
    first_refusal: tuple[str, ValueError] | None = None
    # ID prefixes skipped members may hold, and the local suffixes they may add to them.
    hidden_labels: set[str] = set()
    hidden_locals: set[str] = set()
    # Explicit ``id`` clauses of skipped members and of says excluded because of them.
    hidden_ids: set[str] = set()
    unproven: list[str] = []

    def hides_identity(*labels: str) -> bool:
        """Whether a skipped member may already hold a dialogue ID under these labels."""
        return any(name in hidden_labels or bool(hidden_locals) and any(
            char == "_" and name[index:] in hidden_locals and name[:index] in hidden_labels
            for index, char in enumerate(name)
        ) for name in (label.replace(".", "_") for label in labels) if name)

    def conceal(text: str, explicit_id: str, *labels: str) -> None:
        """Exclude one say; later serials under its labels are unknown from here on."""
        exclusions["ambiguous_after_unreadable_member"] += 1
        unproven.append(text)
        hidden_labels.update(label.replace(".", "_") for label in labels if label)
        if explicit_id:
            hidden_ids.add(explicit_id)

    def leave_out(raw: bytes, reason: str) -> None:
        originals[-1]["unreadable"] = reason[:500]
        exclusions["unreadable_source_member"] += 1
        text = raw.decode("utf-8-sig", errors="replace")
        for groups in _LABEL_NAMES.findall(text):
            for name, part, local in (groups[:3], groups[3:]):
                if name:
                    hidden_labels.update((name, name + "_" + part if part else name))
                elif local:
                    hidden_locals.add("_" + local)
        hidden_ids.update(_CLAUSE_IDS.findall(text))

    def hold(*identifiers: str) -> None:
        for identifier in identifiers:
            if identifier and identifier not in ids:
                ids.add(identifier)
                added_ids.append(identifier)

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
            gated_tokens(value, custom=custom_tags, standalone_tags=standalone)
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
            shape.attributes, shape.temporary_attributes, shape.nointeract, shape.arguments,
        ))

    # Lists retain the legacy sorting contract. A streaming reader supplies an
    # already sorted inventory; never materialize all original bytes to sort it.
    ordered = (sorted(members, key=lambda item: source_order(item[0]))
               if isinstance(members, Sequence) else members)
    if self_closing_tags:
        from unitytranslator.renpy_custom_tags import custom_tag_evidence, evidence_names

        evidence = tag_evidence
        if evidence is None:
            # Registrations may follow the statements using them: read them first.
            ordered = list(ordered)
            evidence = custom_tag_evidence(
                ordered, python_dialect=python_dialect, cancelled=cancelled,
            )
        standalone = evidence_names(evidence)
    def read_member(
        member: str, text: str, statements: dict[int, list[Lexeme]], skipped: Counter[str],
    ) -> None:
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
                raise SourceMemberError("Ren'Py native identifier size limit exceeded.")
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
            # renpy-symbolic-say-v4: a plain double-quoted literal speaker, spaced or
            # glued, read as say_expression's verbatim python_string slice.
            literal_speaker = (
                features and head != "extend" and literal_index == 0 and len(statement) >= 2
                and statement[0].kind == "string" and statement[1].kind == "string"
                and LITERAL_SPEAKER.fullmatch(statement[0].raw) is not None
                and not direct_menu_item
                and re.fullmatch(" *", text[statement[0].end:statement[1].start]) is not None
            )
            if literal_speaker:
                literal_index = 1
            literal_token = statement[literal_index]
            raw_prefix = text[statement[0].start:literal_token.start]
            if literal_index and statement[literal_index - 1].raw in ("r", "R") and (
                statement[literal_index - 1].end == literal_token.start
            ):
                raw_prefix = raw_prefix[:-1]
            # The engine reads a plain literal speaker the same way whatever whitespace
            # precedes the next literal (Lexer.skip_whitespace, list_logical_lines drops
            # carriage returns), whatever that literal's form, and inside a menu: refused
            # forms get the suspect key of the accepted one.
            key_index, key_prefix = literal_index, _squash(raw_prefix)
            if features and not literal_speaker and head != "extend" and literal_index == 0 and (
                statement[0].kind == "string"
                and LITERAL_SPEAKER.fullmatch(statement[0].raw) is not None
            ):
                after = 1
                while after < len(statement) and statement[after].kind == "punctuation" and (
                    statement[after].raw.isspace()
                ):
                    after += 1
                if after < len(statement) and statement[after].kind in ("string", "opaque"):
                    key_index, key_prefix = after, _squash(statement[0].raw)
            key_token = statement[key_index]
            suffix_key = _squash(text[key_token.end:statement[-1].end])
            explicit_nointeract = suffix_key.startswith("nointeract")
            if explicit_nointeract:
                suffix_key = suffix_key.removeprefix("nointeract")
            if v4 and (clauses := clause_key(statement[key_index + 1:], text)) is not None:
                # Order-insensitive id/argument key; equal to the v3 key for every tail
                # the v3 grammar accepts.
                suffix_key, explicit_nointeract = clauses
            # Effective nointeract: explicit, or implied for a speaker's say inside a menu.
            say_key = (label.replace(".", "_"), key_prefix, suffix_key,
                       explicit_nointeract or (direct_menu_item and bool(key_prefix)))

            def suspect(
                key: tuple[object, ...] = say_key, token: Lexeme = key_token,
                where: str = member + ":" + str(key_token.line),
                grouped: bool = pending_translatable or (
                    direct_menu_item and menus[-1].pending_group
                ),
            ) -> None:
                # Engine still allocates an ID here; its base may equal an accepted one.
                # A voice/nvl group hashes the whole group's code, so its base differs.
                if grouped:
                    return
                if key[0]:
                    for candidate in _say_candidates(token.raw, v4):
                        entry = (*key, candidate)
                        if entry not in suspects:
                            suspects[entry] = where
                            added_suspects.append(entry)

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
                    extend_value = say_literal(
                        literal_token.raw, custom_tags=custom_tags,
                        self_closing_tags=standalone, unicode_escapes=v4,
                    )
                except ValueError:
                    continue
                # The engine allocates continuation IDs like any other say.
                extend_base = native_identifier(
                    label, "extend", extend_value, attributes=rest.attributes,
                    temporary_attributes=rest.temporary_attributes,
                    nointeract=extend_nointeract or (direct_menu_item and True),
                )
                extend_digest = extend_base.rsplit("_", 1)[-1]
                hold(unique(extend_base))
                if alternate:
                    hold(unique(alternate.replace(".", "_") + "_" + extend_digest))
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
                if literal_index and not literal_speaker and text[
                    statement[literal_index].start - 1
                ] != " " and not (
                    v3 and glued_speaker(
                        text[statement[0].start:literal_token.start], say_syntax,
                    )
                ):
                    raise ValueError("Missing say separator.")
                prefix = "" if literal_index == 0 else text[
                    statement[0].start:statement[literal_index].start
                ].strip()
                shape = literal_speaker_shape(prefix) if literal_speaker else symbolic_prefix(
                    re.sub(r"\s+", " ", prefix), say_syntax,
                )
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
            original_tail = tail = statement[literal_index + 1:]
            nointeract = bool(tail and tail[0].raw == "nointeract")
            if nointeract:
                tail = tail[1:]
            explicit_id = arguments = ""
            if len(tail) == 2 and tail[0].raw == "id" and tail[1].kind == "identifier":
                explicit_id = tail[1].raw
                tail = []
            clauses_read = False
            if tail and features and not direct_menu_item:
                # renpy-symbolic-say-v4 clauses in any order; a refusal keeps the v3 result.
                try:
                    nointeract, explicit_id, arguments = say_clauses(original_tail, literal.line)
                except ValueError:
                    pass
                else:
                    tail, clauses_read = [], True
            if "__" in arguments:
                # Logical-line munging rewrites private names, in strings too.
                exclusions["private_name_munging"] += 1
                suspect()
                pending_translatable = False
                continue
            shape = replace(
                shape, nointeract=nointeract or (direct_menu_item and bool(speaker)),
                arguments=arguments,
            )
            if explicit_id:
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
            try:
                value = say_literal(
                    literal.raw, custom_tags=custom_tags, self_closing_tags=standalone,
                    unicode_escapes=v4,
                )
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
                        raise SourceMemberError(
                            "Menu captions and say statements cannot be mixed."
                        )
                    menus[-1].caption_seen = True
                add("string", "strings", "", value, literal, member)
            elif direct_menu_item and not speaker:
                exclusions["unsupported_menu_item"] += 1
                if key_index != literal_index:
                    # A literal speaker's say in a menu still takes a serial upstream.
                    suspect()
            elif direct_menu_item and (
                menus[-1].choice_seen or menus[-1].caption_seen or menus[-1].say_seen
            ):
                # The engine moves a menu's say before its choices. Defer lexical
                # layouts requiring reordered serial allocation rather than guess IDs.
                raise SourceMemberError(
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
            elif hides_identity(label, alternate):
                conceal(value, explicit_id, label, alternate)
                if direct_menu_item:
                    menus[-1].say_seen = True
            else:
                where = suspects.get((*say_key, _squash(value)))
                if where is not None and (v4 or standalone is not None):
                    v3_reads = _v3_literal(literal.raw, custom_tags=custom_tags)
                    if literal_speaker or clauses_read or not v3_reads:
                        # A form only renpy-symbolic-say-v4 or renpy-text-v4 reads keeps
                        # the decision the earlier rules made (counted, suspect), so v4
                        # never refuses a source they read nor emits an ambiguous ID.
                        exclusions["unsupported_say_suffix" if literal_speaker or v3_reads
                                   else "unsupported_say_literal"] += 1
                        suspect()
                        pending_translatable = False
                        continue
                if where is not None:
                    raise SourceMemberError(
                        "An excluded say statement at {p0} may share the native "
                        "dialogue ID base of a later statement; serials are ambiguous.", p0=where,
                    )
                if direct_menu_item:
                    menus[-1].say_seen = True
                base = native_identifier(
                    label, speaker, value, attributes=shape.attributes,
                    temporary_attributes=shape.temporary_attributes,
                    nointeract=shape.nointeract, explicit_id=explicit_id,
                    arguments=shape.arguments,
                )
                digest = base.rsplit("_", 1)[-1]
                base = unique(base)
                alternate_id = ""
                if alternate:
                    alternate_id = unique(alternate.replace(".", "_") + "_" + digest)
                elif explicit_id:
                    alternate_id = base
                block = explicit_id or base
                if not hidden_ids.isdisjoint((base, alternate_id, block)):
                    conceal(value, explicit_id, label, alternate)
                    pending_translatable = False
                    continue
                if len(block) > MAX_NATIVE_IDENTIFIER:
                    raise SourceMemberError("Ren'Py native identifier size limit exceeded.")
                if block in ids:
                    raise SourceMemberError("Ambiguous native Ren'Py dialogue identifier.")
                hold(block, alternate_id)
                add("dialogue", block, speaker, value, literal, member, shape)
            pending_translatable = False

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
        if member.endswith("_ren.py") and python_dialect not in (
            PYTHON_BLOCKS_V1, PYTHON_BLOCKS_V2,
        ):
            raise ValueError("The _ren.py source conversion contract has not been verified.")
        originals.append({"name": member, "sha256": sha256(raw).hexdigest(),
                          "raw_base64": base64.b64encode(raw).decode("ascii")})
        if member.endswith("_ren.py"):
            originals[-1]["source_dialect"] = python_dialect
        if member in unreadable:
            leave_out(raw, "")
            continue
        kept_records, kept_locations = len(records), len(locations)
        kept_exclusions, kept_unproven = exclusions.copy(), len(unproven)
        added_ids.clear()
        added_suspects.clear()
        refusal: ValueError | None = None
        try:
            text, view, statements, skipped = _member_statements(member, raw, python_dialect)
        except ValueError as exc:
            refusal = exc
        else:
            lexical_total += sum(len(statement) for statement in statements.values())
            if lexical_total > MAX_TOTAL_LEXEMES:
                raise ValueError("Ren'Py source total lexical token limit exceeded.")
            if view is not None:
                exclusions["renpy_python_ignored_lines"] += view.ignored_lines
            try:
                read_member(member, text, statements, skipped)
            except SourceMemberError as exc:
                refusal = exc
        if refusal is None:
            continue
        if not skip_unreadable:
            raise refusal
        if first_refusal is None:
            first_refusal = (member, refusal)
        # Drop everything this member added; the members read before it are unchanged.
        del records[kept_records:], locations[kept_locations:], unproven[kept_unproven:]
        exclusions.clear()
        exclusions.update(kept_exclusions)
        for value in [key for key, index in strings.items() if index >= kept_records]:
            del strings[value]
        ids.difference_update(added_ids)
        for key in added_suspects:
            del suspects[key]
        leave_out(raw, str(refusal))
    shadowed = {
        index for index, record in enumerate(records)
        if record.kind == "dialogue" and record.block in hidden_ids
    }
    if shadowed:
        # A member skipped later writes the same ID, which the reader calls ambiguous.
        exclusions["ambiguous_after_unreadable_member"] += len(shadowed)
        unproven.extend(records[index].source for index in sorted(shadowed))
        kept = [index for index in range(len(records)) if index not in shadowed]
        position = {index: new for new, index in enumerate(kept)}
        records = [records[index] for index in kept]
        locations = [
            {**location, "record": position[location["record"]]}
            for location in locations if location["record"] in position
        ]
    if not records and first_refusal is not None:
        # Nothing else is readable: report the first member's own reason.
        raise UnreadableSourceError(
            "Source member {p0}: {p1}", p0=first_refusal[0], p1=first_refusal[1],
        ) from first_refusal[1]
    if not records:
        raise ValueError("No supported translatable source statements were found.")
    # A data-only normalized intermediate; retained originals are the source authority.
    document = TemplateDocument(
        b"", SOURCE_NAMESPACE, tuple(records),
        format_rules=RENPY_SELF_CLOSING_FORMAT if self_closing_tags else (
            RENPY_TAG_FORMAT if custom_tags else RENPY_FORMAT
        ),
    )
    return ScriptDocument(
        document, fingerprint, tuple(originals), tuple(locations), dict(exclusions),
        say_syntax, evidence, tuple(sorted(set(unproven))),
    )
