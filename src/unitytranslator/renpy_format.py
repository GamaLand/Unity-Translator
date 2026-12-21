"""Strict Ren'Py text subset, based on the upstream 8.5.4 text documentation.

Interpolation is opaque source data: it is balanced and preserved, never evaluated.
Tags must belong to the fixed allowlist and close explicitly in stack order.
renpy-text-v2 is a descriptor rule: dialogue keeps renpy-text-v1, while string keys
also protect Python printf conversions, because game code may apply `%` to them.
renpy-text-v3 is a descriptor rule that adds balanced custom tags to both: dialogue
records use renpy-text-v3-dialogue (v1 plus custom tags) and string keys renpy-text-v3
(v2 plus custom tags). A custom tag is an opaque source token whose name and value are
untrusted data in a bounded ASCII subset; it never selects behaviour here.
renpy-text-v4 is a descriptor rule over v3 for self-closing custom tags: dialogue records
use renpy-text-v4-dialogue and string keys renpy-text-v4; ``self_closing`` implies
``custom`` and every v3 text keeps its decision and tokens.
"""

import re
from collections import Counter
from dataclasses import dataclass

from unitytranslator import record_loaded_source

record_loaded_source(__name__, __file__)

RENPY_FORMAT = "renpy-text-v1"
RENPY_STRING_FORMAT = "renpy-text-v2"
RENPY_TAG_FORMAT = "renpy-text-v3"
RENPY_TAG_DIALOGUE_FORMAT = "renpy-text-v3-dialogue"
RENPY_SELF_CLOSING_FORMAT = "renpy-text-v4"
RENPY_SELF_CLOSING_DIALOGUE_FORMAT = "renpy-text-v4-dialogue"
# Rules a source descriptor may declare, oldest first; upgrades only move forward.
RENPY_DESCRIPTOR_FORMATS = (
    RENPY_FORMAT, RENPY_STRING_FORMAT, RENPY_TAG_FORMAT, RENPY_SELF_CLOSING_FORMAT,
)
# Effective rules of single records.
RENPY_FORMATS = (
    *RENPY_DESCRIPTOR_FORMATS, RENPY_TAG_DIALOGUE_FORMAT, RENPY_SELF_CLOSING_DIALOGUE_FORMAT,
)
# Python %-conversions. The space flag is excluded so prose such as '100% done' stays
# text; str.format braces remain Ren'Py tags and are rejected as before.
_PRINTF = re.compile(
    r"%(?:\([A-Za-z_][A-Za-z0-9_]{0,127}\))?[#0+\-]{0,8}(?:\*|[0-9]{1,4})?"
    r"(?:\.(?:\*|[0-9]{1,4}))?[hlL]?[diouxXeEfFgGcrsa]"
)
MAX_TEXT = 1_000_000
MAX_TOKEN = 8192
MAX_NESTING = 32
_SIMPLE = {"b", "i", "u", "s", "alt", "noalt"}
_ARGUMENT = {"color", "outlinecolor", "size", "alpha", "cps", "k", "font", "a"}
_CONTROL = {"w", "p", "nw", "fast", "done"}
_SINGLE_ARGUMENT = {"image", "space", "vspace"}
# Built-in engine tags outside the allowlist (ruby, plain, shader, ...) are never custom.
_BUILTIN_UNSUPPORTED = {
    "art", "axis", "clear", "feature", "horiz", "instance", "plain", "rb", "rt", "shader",
    "vert",
}
_KNOWN = _SIMPLE | _ARGUMENT | _CONTROL | _SINGLE_ARGUMENT | _BUILTIN_UNSUPPORTED
# Untrusted custom tag data: an ASCII name and an optional bounded ASCII value.
_CUSTOM_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,31}")
_CUSTOM_VALUE = re.compile(r"[A-Za-z0-9 _#.,:;+*/=@!?()|~-]{1,256}")
# Review diagnostic prefix; the code ends with one custom tag name.
CUSTOM_TAG_REVIEW = "custom_tag_review:"


@dataclass(frozen=True)
class TextToken:
    start: int
    end: int
    text: str
    # renpy-text-v4: a custom tag that opens no span (inferred from the text alone).
    standalone: bool = False


def unit_rules(descriptor_rules: str, original_key: str) -> str:
    """Effective rule of one record: printf protection applies only to string keys."""
    if original_key.startswith("string/"):
        return descriptor_rules
    if descriptor_rules == RENPY_STRING_FORMAT:
        return RENPY_FORMAT
    if descriptor_rules == RENPY_TAG_FORMAT:
        return RENPY_TAG_DIALOGUE_FORMAT
    if descriptor_rules == RENPY_SELF_CLOSING_FORMAT:
        return RENPY_SELF_CLOSING_DIALOGUE_FORMAT
    return descriptor_rules


def rule_options(rules: str) -> dict[str, bool]:
    """Tokenizer options of one effective Ren'Py rule."""
    return {
        "printf": rules in (RENPY_STRING_FORMAT, RENPY_TAG_FORMAT, RENPY_SELF_CLOSING_FORMAT),
        "custom": rules in (
            RENPY_TAG_FORMAT, RENPY_TAG_DIALOGUE_FORMAT,
            RENPY_SELF_CLOSING_FORMAT, RENPY_SELF_CLOSING_DIALOGUE_FORMAT,
        ),
        "self_closing": rules in (RENPY_SELF_CLOSING_FORMAT, RENPY_SELF_CLOSING_DIALOGUE_FORMAT),
    }


def reads_custom_tags(descriptor_rules: str | None) -> bool:
    """True when readers accept balanced custom tags for this descriptor rule."""
    return descriptor_rules in (RENPY_TAG_FORMAT, RENPY_SELF_CLOSING_FORMAT)


def reads_self_closing_tags(descriptor_rules: str | None) -> bool:
    """True when readers apply renpy-text-v4 for this descriptor rule."""
    return descriptor_rules == RENPY_SELF_CLOSING_FORMAT


def tokens(
    text: str, *, printf: bool = False, custom: bool = False, self_closing: bool = False,
) -> tuple[TextToken, ...]:
    """Tokenize a bounded supported string, rejecting unknown executable constructs.

    With ``custom``, a tag outside the engine's built-in names is an opaque token
    when its name and value are in the bounded ASCII subset and it closes explicitly
    in stack order; self-closing or unbalanced custom tags are still rejected.
    ``self_closing`` (renpy-text-v4) implies ``custom`` and takes two passes: the first
    collects the names of the text's real ``{/name}`` close tokens, and in the second a
    custom open tag whose name never closes is a standalone token that opens no span.
    Every text the custom rule accepts keeps its tokens, because all of its custom tags
    close. Which standalone names a game registered is the readers' gate
    (``gated_tokens``), never this inference.
    """
    if len(text) > MAX_TEXT or "__UT_" in text or any(
        (ord(c) < 32 and c not in "\r\n") or 0xD800 <= ord(c) <= 0xDFFF
        or c in "\x85\u2028\u2029" for c in text
    ):
        raise ValueError("Invalid or oversized Ren'Py text.")
    if not self_closing:
        return _scan(text, printf, custom, None)
    closes: set[str] = set()
    _scan(text, printf, True, None, closes)
    return _scan(text, printf, True, frozenset(closes))


def _scan(
    text: str, printf: bool, custom: bool, closes: frozenset[str] | None,
    collect: set[str] | None = None,
) -> tuple[TextToken, ...]:
    """One tokenizer pass. ``collect`` gathers close-tag names without any span checks;
    ``closes`` (renpy-text-v4) makes custom open tags outside it standalone tokens."""
    result: list[TextToken] = []
    stack: list[str] = []
    index = 0
    while index < len(text):
        start = index
        character = text[index]
        standalone = False
        if text.startswith(("[[", "{{", "%%", "\r\n"), index):
            index += 2
        elif character in "\r\n":
            index += 1
        elif character == "[":
            depth, quote, escaped = 1, "", False
            index += 1
            while index < len(text) and depth:
                current = text[index]
                if index - start > MAX_TOKEN or current in "\r\n":
                    raise ValueError("Unsupported Ren'Py interpolation bounds.")
                if escaped:
                    escaped = False
                elif current == "\\":
                    escaped = True
                elif quote:
                    if current == quote:
                        quote = ""
                elif current in "\"'":
                    quote = current
                elif current == "[":
                    depth += 1
                    if depth > MAX_NESTING:
                        raise ValueError("Ren'Py interpolation nesting limit exceeded.")
                elif current == "]":
                    depth -= 1
                index += 1
            if depth or quote or not text[start + 1:index - 1].strip():
                raise ValueError("Unbalanced or empty Ren'Py interpolation.")
        elif character == "{":
            end = text.find("}", start + 1, start + MAX_TOKEN + 1)
            if end < 0:
                raise ValueError("Unclosed or oversized Ren'Py text tag.")
            value = text[start + 1:end]
            if any(c in value for c in "{[\r\n\\"):
                raise ValueError("Unsupported Ren'Py text tag argument.")
            if value.startswith("#"):
                if not value[1:] or len(value) > 1024:
                    raise ValueError("Invalid Ren'Py string context tag.")
            elif value.startswith("/"):
                name = value[1:]
                if collect is not None:
                    collect.add(name)
                elif not stack or stack.pop() != name:
                    raise ValueError("Unbalanced Ren'Py text tags.")
            else:
                name, separator, argument = value.partition("=")
                opened = True
                if name in _SIMPLE and not separator:
                    pass
                elif name in _ARGUMENT and separator and argument:
                    if name in {"color", "outlinecolor"} and not re.fullmatch(
                        r"#[0-9a-fA-F]{3,4}|#[0-9a-fA-F]{6}|#[0-9a-fA-F]{8}", argument
                    ):
                        raise ValueError("Unsupported Ren'Py color argument.")
                    if name in {"size", "alpha", "cps", "k"} and not re.fullmatch(
                        r"[+*\-]?(?:\d+(?:\.\d+)?|\.\d+)", argument
                    ):
                        raise ValueError("Unsupported Ren'Py numeric tag argument.")
                elif name in _CONTROL and (
                    not separator or (
                        name in {"w", "p"} and re.fullmatch(r"\d+(?:\.\d+)?", argument)
                    )
                ):
                    opened = False
                elif name in _SINGLE_ARGUMENT and separator and argument:
                    if name != "image" and not re.fullmatch(r"\d+", argument):
                        raise ValueError("Unsupported Ren'Py spacing tag argument.")
                    opened = False
                elif custom and name not in _KNOWN and _CUSTOM_NAME.fullmatch(name) and (
                    not separator or _CUSTOM_VALUE.fullmatch(argument)
                ):
                    # renpy-text-v4: a custom tag that never closes in this text.
                    standalone = closes is not None and name not in closes
                    opened = not standalone
                else:
                    raise ValueError("Unknown or unsupported Ren'Py text tag.")
                if opened and collect is None:
                    stack.append(name)
                if len(stack) > MAX_NESTING:
                    raise ValueError("Ren'Py text-tag nesting limit exceeded.")
            index = end + 1
        elif character in "〖〗":
            raise ValueError("Ren'Py ruby text is outside the supported subset.")
        elif printf and character == "%" and (match := _PRINTF.match(text, index)):
            # Never raises: every v1-readable text stays readable under v2.
            index = match.end()
        else:
            index += 1
            continue
        result.append(TextToken(start, index, text[start:index], standalone))
    if stack:
        raise ValueError("Ren'Py text tags must close explicitly in the supported subset.")
    return tuple(result)


def tag_name(token: str) -> str:
    """The name of a ``{name...}`` or ``{/name}`` tag token."""
    return token[1:-1].lstrip("/").partition("=")[0]


def gated_tokens(
    text: str, *, printf: bool = False, custom: bool = False,
    standalone_tags: frozenset[str] | None = None,
) -> tuple[TextToken, ...]:
    """Reader tokens: renpy-text-v4 when ``standalone_tags`` is not None.

    A standalone custom tag is accepted only when the game statically registered its
    name as self-closing (``standalone_tags``); any other refuses the text as an
    unclosed tag, exactly as the custom rule does.
    """
    if standalone_tags is None:
        return tokens(text, printf=printf, custom=custom)
    found = tokens(text, printf=printf, self_closing=True)
    if any(token.standalone and tag_name(token.text) not in standalone_tags for token in found):
        raise ValueError("Ren'Py text tags must close explicitly in the supported subset.")
    return found


def custom_tag_occurrences(text: str) -> Counter[str]:
    """Opening tags per custom tag name of a text accepted with ``custom``.

    Standalone (renpy-text-v4) tags count too: the game's function may insert text.
    """
    found: Counter[str] = Counter()
    for token in tokens(text, custom=True, self_closing=True):
        value = token.text
        if value.startswith("{") and not value.startswith(("{{", "{/", "{#")):
            name = value[1:-1].partition("=")[0]
            if name not in _KNOWN:
                found[name] += 1
    return found


def custom_tag_names(text: str) -> tuple[str, ...]:
    """Distinct custom tag names of a text accepted with ``custom``, sorted."""
    return tuple(sorted(custom_tag_occurrences(text)))


def valid_custom_tag_name(name: str) -> bool:
    """Whether ``name`` can be a custom tag: the bounded ASCII name, not an engine tag."""
    return bool(_CUSTOM_NAME.fullmatch(name)) and name not in _KNOWN


# Tags whose spans only emphasise words; tag_spans treats them as text.
EMPHASIS_TAGS = frozenset({"b", "i", "u", "s"})


@dataclass(frozen=True)
class TagLayout:
    """Top-level layout of a tagged text, for the tag span review.

    ``segments`` are the text pieces between top-level items (spans and self-closing
    tags), in order; ``interiors`` are the texts inside each top-level span. ``lines``
    splits the same text at top-level line breaks and self-closing tags, the boundaries
    no translation moves words across: each line is its outside text (the pieces around
    its spans, joined by spaces in order) and the interiors of its spans.
    """

    segments: tuple[str, ...]
    interiors: tuple[str, ...]
    lines: tuple[tuple[str, tuple[str, ...]], ...] = ()


def tag_layout(
    text: str, *, printf: bool = False, custom: bool = False, self_closing: bool = False,
) -> TagLayout:
    """Split a text around its top-level tag spans and self-closing tags.

    A span is an outermost open..close pair of any tag except the emphasis tags
    ``EMPHASIS_TAGS``, which wrap words that translations may legitimately move and are
    treated as text. Self-closing tags ({w}, {p}, {image=...}, ...) outside spans are
    boundaries; string context tags ({#...}) are ignored. Every token in the returned
    pieces is replaced by spaces, so they hold only literal text. Raises ValueError for
    rejected text.
    """
    found = tokens(text, printf=printf, custom=custom, self_closing=self_closing)
    # Every token becomes spaces of its length, so pieces hold only displayed text.
    blank = list(text)
    for token in found:
        blank[token.start:token.end] = " " * (token.end - token.start)
    text = "".join(blank)
    segments: list[str] = []
    interiors: list[str] = []
    lines: list[tuple[str, tuple[str, ...]]] = []
    outside: list[str] = []
    inside: list[str] = []
    cursor = 0
    depth = 0
    opened = 0
    line_cursor = 0

    def end_line(position: int, after: int) -> None:
        nonlocal line_cursor
        outside.append(text[line_cursor:position])
        lines.append((" ".join(outside), tuple(inside)))
        outside.clear()
        inside.clear()
        line_cursor = after

    for token in found:
        value = token.text
        if value in ("\r\n", "\r", "\n"):
            if depth == 0:
                end_line(token.start, token.end)
            continue
        if not value.startswith("{") or value.startswith(("{{", "{#")):
            continue
        name = value[1:-1].lstrip("/").partition("=")[0]
        if name in EMPHASIS_TAGS:
            continue
        closing = value.startswith("{/")
        # A standalone custom tag (renpy-text-v4) is a boundary like {w}.
        spanning = not token.standalone and (
            closing or name in _SIMPLE or name in _ARGUMENT or name not in _KNOWN
        )
        if not spanning:
            if depth == 0:
                segments.append(text[cursor:token.start])
                cursor = token.end
                end_line(token.start, token.end)
            continue
        if closing:
            depth -= 1
            if depth == 0:
                interiors.append(text[opened:token.start])
                inside.append(text[opened:token.start])
                cursor = line_cursor = token.end
        else:
            if depth == 0:
                segments.append(text[cursor:token.start])
                outside.append(text[line_cursor:token.start])
                opened = token.end
            depth += 1
    segments.append(text[cursor:])
    end_line(len(text), len(text))
    return TagLayout(tuple(segments), tuple(interiors), tuple(lines))


def stray_percent(
    text: str, *, printf: bool = False, custom: bool = False, self_closing: bool = False,
) -> int:
    """Count `%` characters outside protected tokens."""
    covered = sum(
        token.text.count("%")
        for token in tokens(text, printf=printf, custom=custom, self_closing=self_closing)
    )
    return text.count("%") - covered


def visible_text(
    text: str, *, printf: bool = False, custom: bool = False, self_closing: bool = False,
) -> str:
    output: list[str] = []
    cursor = 0
    for token in tokens(text, printf=printf, custom=custom, self_closing=self_closing):
        output.extend((text[cursor:token.start], " "))
        cursor = token.end
    output.append(text[cursor:])
    return "".join(output)


def _conversions(text: str, custom: bool, self_closing: bool = False) -> list[str]:
    return [t.text for t in tokens(text, printf=True, custom=custom, self_closing=self_closing)
            if t.text.startswith("%") and t.text != "%%"]


def format_matches(
    source: str, translated: str, *, printf: bool = False, custom: bool = False,
    self_closing: bool = False,
) -> bool:
    """v1 tokens keep their order; under v2, printf conversions also keep theirs.

    `%%` is a literal percent sign: its count is exact, but it may move relative to
    every other token, because languages place the percent sign differently (Turkish
    writes '%50' for '50%', and its verb-final order can move an interpolation across
    it). Custom tags (v3) keep their order with the v1 tokens, like the allowlisted tags.
    """
    custom = custom or self_closing
    left_tokens = [t.text for t in tokens(source, custom=custom, self_closing=self_closing)]
    right_tokens = [t.text for t in tokens(translated, custom=custom, self_closing=self_closing)]
    if left_tokens.count("%%") != right_tokens.count("%%") or [
        t for t in left_tokens if t != "%%"
    ] != [t for t in right_tokens if t != "%%"]:
        return False
    left = _conversions(source, custom, self_closing) if printf else []
    if printf and left != _conversions(translated, custom, self_closing):
        return False
    # A format template must not gain or lose a bare `%`. Ren'Py applies `%` formatting
    # to say and menu text while config.old_substitutions is on (the engine default), so
    # a dialogue line written with `%%` escapes is a template too: an added bare `%`
    # would show wrong text or stop the game with a format error.
    template = bool(left) or "%%" in left_tokens
    return not template or stray_percent(
        source, printf=printf, custom=custom, self_closing=self_closing,
    ) == stray_percent(translated, printf=printf, custom=custom, self_closing=self_closing)
