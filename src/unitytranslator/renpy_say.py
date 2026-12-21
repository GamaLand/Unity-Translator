"""Fixed data-only grammar for symbolic Ren'Py say statement structure.

``renpy-symbolic-say-v2`` accepts one ASCII name as the speaker. ``renpy-symbolic-say-v3``
also accepts a name followed by ``.name`` and ``[integer]`` trailers without whitespace,
as the engine's say_expression (``simple_expression(operator=False)``) reads them: it
keeps the speaker text verbatim, Say.get_code joins it with a single space, and the
statement dispatcher reads only the first word, so the first segment must not be a
statement keyword. Every v2 decision is unchanged under v3. Templates keep v2.

``renpy-symbolic-say-v4`` keeps every v3 decision and, when the verified say-feature
contracts hold, also reads a plain double-quoted literal speaker (kept verbatim, as
python_string slices it) and keyword=string say arguments in any clause order, which
ArgumentInfo.get_code renders canonically after ``id``. Literal ``\\u`` escapes decode
under v4 alone.
"""

import keyword
import re
from dataclasses import dataclass

from unitytranslator import record_loaded_source

record_loaded_source(__name__, __file__)

SYNTAX_V2 = "renpy-symbolic-say-v2"
SYNTAX_V3 = "renpy-symbolic-say-v3"
SYNTAX_V4 = "renpy-symbolic-say-v4"
# The historical constant: template snapshots and legacy original-source snapshots.
SYNTAX_VERSION = SYNTAX_V2
# New original-source extractions and re-extractions read with this grammar.
SCRIPT_SYNTAX = SYNTAX_V4
SAY_SYNTAXES = (SYNTAX_V2, SYNTAX_V3, SYNTAX_V4)
# The verified say-feature contracts (renpy_dialects) that enable literal speakers and
# say arguments under v4.
SAY_FEATURES = "renpy-say-literal-arguments-v1"
# A plain double-quoted literal speaker: printable ASCII without '"', '%', ';', '[', '\\',
# ']', '{' or '}', at least one non-space character, at most 256 characters with quotes.
LITERAL_SPEAKER = re.compile(r'"(?=[^"]*[^ "])[ !#$&-:<-Z^-z|~]{1,254}"')
# Say arguments: keyword=string pairs. The value is double-quoted printable ASCII without
# '"', '%', ';', '[', '\\', ']', '{' or '}', so it never carries an escape or interpolation.
ARGUMENT_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
ARGUMENT_VALUE = re.compile(r'"[ !#$&-:<-Z^-z|~]{0,256}"')
MAX_ARGUMENTS = 4
# Ren'Py 8.1.3 lexer KEYWORDS: Lexer.name refuses them as keyword argument names there.
RENPY_KEYWORDS = frozenset({
    "$", "as", "at", "behind", "call", "expression", "hide", "if", "in", "image", "init",
    "jump", "menu", "onlayer", "python", "return", "scene", "show", "with", "while",
    "zorder", "transform",
})
# The canonical text ArgumentInfo.get_code renders: (k="v", k="v").
ARGUMENTS_TEXT = re.compile(
    r'\((?:[A-Za-z_][A-Za-z0-9_]{0,63}="[ !#$&-:<-Z^-z|~]{0,256}")'
    r'(?:, [A-Za-z_][A-Za-z0-9_]{0,63}="[ !#$&-:<-Z^-z|~]{0,256}"){0,3}\)'
)
_NAME = r"[A-Za-z_][A-Za-z_0-9]*"
_ATTRIBUTE = re.compile(r"-?" + _NAME)
_SPEAKER = re.compile(_NAME)
_INDEX = r"\[(?:0|[1-9][0-9]{0,8})\]"
# At most eight trailers and 256 characters bound each speaker expression.
_SPEAKER_V3 = re.compile(rf"({_NAME})((?:\.{_NAME}|{_INDEX}){{0,8}})")
_SEGMENT = re.compile(_NAME)
MAX_SPEAKER = 256
_RESERVED = {
    "None", "python", "init", "style", "define", "default", "jump", "call", "return",
    "show", "scene", "hide", "with", "image", "menu", "screen", "translate", "old",
    "new", "pass", "extend", "label", "transform", "pause", "play", "stop", "voice",
    "nvl", "window", "camera", "layeredimage", "rpy", "nointeract", "id",
}
# Every first word of a statement the 8.1.2-8.3.7 engine registers (parser.py
# @statement and renpy/common register_statement), plus lexer.KEYWORDS. A first segment
# with one of these words is dispatched as that statement, never as a say.
STATEMENT_WORDS = frozenset({
    "IF", "call", "camera", "default", "define", "hide", "if", "image", "init", "jump",
    "label", "layeredimage", "menu", "nvl", "pass", "pause", "play", "python", "queue",
    "return", "rpy", "scene", "screen", "show", "stop", "style", "testcase", "transform",
    "translate", "voice", "while", "window", "with", "as", "in",
})
RESERVED_V3 = frozenset(_RESERVED | STATEMENT_WORDS)
# python_string runs before name in simple_expression: a glued speaker made only of
# string-prefix letters would be read as a string literal instead.
_STRING_PREFIX = re.compile(r"[urfURF]+")


@dataclass(frozen=True)
class SayShape:
    speaker: str = ""
    attributes: tuple[str, ...] = ()
    temporary_attributes: tuple[str, ...] = ()
    nointeract: bool = False
    # Canonical keyword=string say arguments, ``(k="v", ...)``; empty when absent.
    arguments: str = ""

    def prefix(self) -> str:
        parts = [self.speaker, *self.attributes] if self.speaker else []
        if self.temporary_attributes:
            parts.extend(("@", *self.temporary_attributes))
        return " ".join(parts) + (" " if parts else "")

    def statement(self, literal: str) -> str:
        return (
            self.prefix() + literal + (" nointeract" if self.nointeract else "")
            + (" " + self.arguments if self.arguments else "")
        )


def valid_syntax(syntax: str) -> str:
    if syntax not in SAY_SYNTAXES:
        raise ValueError("Unknown Ren'Py symbolic say grammar version.")
    return syntax


def speaker_expression(value: str, syntax: str = SYNTAX_V2) -> bool:
    """Whether ``value`` is a whole speaker under the fixed grammar ``syntax``."""
    if valid_syntax(syntax) == SYNTAX_V2:
        return (
            _SPEAKER.fullmatch(value) is not None and value not in _RESERVED
            and not keyword.iskeyword(value)
        )
    match = _SPEAKER_V3.fullmatch(value)
    return (
        match is not None and len(value) <= MAX_SPEAKER and match[1] not in RESERVED_V3
        and not any(keyword.iskeyword(name) for name in _SEGMENT.findall(value))
    )


def glued_speaker(value: str, syntax: str) -> bool:
    """Whether ``value`` may directly precede its literal (``name"text"``) under ``syntax``.

    Only v3 and v4 accept it: say_expression stops before the quote and Say.get_code
    joins the speaker and literal with one space, so the code equals the spaced form.
    """
    return (
        syntax in (SYNTAX_V3, SYNTAX_V4) and speaker_expression(value, syntax)
        and _STRING_PREFIX.fullmatch(value) is None
    )


def symbolic_prefix(value: str, syntax: str = SYNTAX_V2) -> SayShape:
    """Accept a fixed speaker grammar and attribute removals only; never calls."""
    valid_syntax(syntax)
    if not value:
        return SayShape()
    parts = value.split(" ")
    speaker, *attributes = parts
    if (
        not speaker_expression(speaker, syntax) or any(not part for part in parts)
        or attributes.count("@") > 1
    ):
        raise ValueError("Unsupported Ren'Py symbolic say prefix.")
    split = attributes.index("@") if "@" in attributes else len(attributes)
    permanent = attributes[:split]
    temporary = attributes[split + 1:] if split < len(attributes) else []
    if split < len(attributes) and not temporary:
        raise ValueError("Ren'Py temporary attributes must not be empty.")
    if any(
        not _ATTRIBUTE.fullmatch(part) or part.lstrip("-") in _RESERVED
        or keyword.iskeyword(part.lstrip("-"))
        for part in (*permanent, *temporary)
    ):
        raise ValueError("Unsupported Ren'Py character attribute.")
    return SayShape(speaker, tuple(permanent), tuple(temporary))


def literal_speaker(value: str) -> bool:
    """Whether ``value`` is a whole plain double-quoted literal speaker (v4)."""
    return LITERAL_SPEAKER.fullmatch(value) is not None


def literal_speaker_shape(value: str) -> SayShape:
    """A literal speaker is kept verbatim with its quotes; it takes no attributes."""
    if not literal_speaker(value):
        raise ValueError("Unsupported Ren'Py symbolic say prefix.")
    return SayShape(value)


def argument_name(name: str) -> bool:
    return (
        ARGUMENT_NAME.fullmatch(name) is not None and not keyword.iskeyword(name)
        and name not in RENPY_KEYWORDS
    )


def arguments_text(pairs: list[tuple[str, str]]) -> str:
    """ArgumentInfo.get_code for keyword=string pairs: ``(k="v", k="v")``."""
    if not 1 <= len(pairs) <= MAX_ARGUMENTS or len({name for name, _ in pairs}) != len(pairs):
        raise ValueError("Unsupported Ren'Py say suffix.")
    for name, value in pairs:
        if not argument_name(name) or ARGUMENT_VALUE.fullmatch(value) is None:
            raise ValueError("Unsupported Ren'Py say suffix.")
    return "(" + ", ".join(f"{name}={value}" for name, value in pairs) + ")"


def canonical_arguments(value: str) -> bool:
    """Whether ``value`` is exactly a canonical v4 argument text."""
    if ARGUMENTS_TEXT.fullmatch(value) is None:
        return False
    pairs = [part.split("=", 1) for part in re.findall(
        r'[A-Za-z_][A-Za-z0-9_]{0,63}="[^"]*"', value,
    )]
    try:
        return arguments_text([(name, literal) for name, literal in pairs]) == value
    except ValueError:
        return False
