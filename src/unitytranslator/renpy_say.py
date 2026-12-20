"""Fixed data-only grammar for symbolic Ren'Py say statement structure.

``renpy-symbolic-say-v2`` accepts one ASCII name as the speaker. ``renpy-symbolic-say-v3``
also accepts a name followed by ``.name`` and ``[integer]`` trailers without whitespace,
as the engine's say_expression (``simple_expression(operator=False)``) reads them: it
keeps the speaker text verbatim, Say.get_code joins it with a single space, and the
statement dispatcher reads only the first word, so the first segment must not be a
statement keyword. Every v2 decision is unchanged under v3. Templates keep v2.
"""

import keyword
import re
from dataclasses import dataclass

from unitytranslator import record_loaded_source

record_loaded_source(__name__, __file__)

SYNTAX_V2 = "renpy-symbolic-say-v2"
SYNTAX_V3 = "renpy-symbolic-say-v3"
# The historical constant: template snapshots and legacy original-source snapshots.
SYNTAX_VERSION = SYNTAX_V2
# New original-source extractions and re-extractions read with this grammar.
SCRIPT_SYNTAX = SYNTAX_V3
SAY_SYNTAXES = (SYNTAX_V2, SYNTAX_V3)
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

    def prefix(self) -> str:
        parts = [self.speaker, *self.attributes] if self.speaker else []
        if self.temporary_attributes:
            parts.extend(("@", *self.temporary_attributes))
        return " ".join(parts) + (" " if parts else "")

    def statement(self, literal: str) -> str:
        return self.prefix() + literal + (" nointeract" if self.nointeract else "")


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

    Only v3 accepts it: say_expression stops before the quote and Say.get_code joins the
    speaker and literal with one space, so the code equals the spaced form.
    """
    return (
        syntax == SYNTAX_V3 and speaker_expression(value, syntax)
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
