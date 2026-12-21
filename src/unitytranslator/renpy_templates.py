"""Static parser for a strict subset of generated native translation templates.

Only paired-comment say statements and old/new string pairs are accepted. There
is no Python parser, engine import, archive reader or compiled-object deserializer.
Offsets refer to decoded UTF-8 characters; the complete original bytes are retained.
"""

import base64
import keyword
import re
from dataclasses import asdict, dataclass
from hashlib import sha256
from typing import Any

from unitytranslator import record_loaded_source
from unitytranslator.domain import TextUnitDraft
from unitytranslator.renpy_format import (
    RENPY_FORMAT,
    RENPY_SELF_CLOSING_FORMAT,
    RENPY_TAG_FORMAT,
    gated_tokens,
)
from unitytranslator.renpy_say import (
    LITERAL_SPEAKER,
    SYNTAX_V2,
    SYNTAX_V4,
    SYNTAX_VERSION,
    SayShape,
    canonical_arguments,
    literal_speaker_shape,
    symbolic_prefix,
    valid_syntax,
)
from unitytranslator.source_contracts import (
    SourceDescriptor,
    SourceSnapshot,
    validate_relative_source,
)

record_loaded_source(__name__, __file__)

PARSER_VERSION = "renpy-template-v1"
ADAPTER_ID = "renpy-templates"
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_RECORDS = 10000
# Aggregate review context of one snapshot; it rises with the original-source record
# bound (about 250,000 records with long symbolic speakers).
MAX_CONTEXT_BYTES = 128 * 1024 * 1024
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
_HEADER = re.compile(r"translate ([A-Za-z_][A-Za-z_0-9]*) ([A-Za-z_][A-Za-z_0-9]*):")
# Language-specific Python and style blocks: recognised, never read, run or exported.
_OPAQUE_HEADER = re.compile(
    r"translate ([A-Za-z_][A-Za-z_0-9]*) (python|style [A-Za-z_][A-Za-z_0-9]*):"
)
_RESERVED = {
    "None", "python", "style", "strings", "default", "init", "old", "new", "translate",
    "label", "jump", "call", "return", "scene", "show", "hide", "with", "image",
    "menu", "screen", "define", "transform", "pause", "play", "stop", "voice", "nvl",
    "window", "camera", "layeredimage", "rpy", "pass", "extend",
}


def language_identifier(value: str) -> str:
    if (
        not _IDENTIFIER.fullmatch(value) or value in _RESERVED
        or keyword.iskeyword(value) or len(value) > 128
    ):
        raise ValueError("Select an explicit non-default Ren'Py language identifier.")
    return value


def quoted_literal(value: str) -> str:
    """Emit a single fixed-grammar literal; text never supplies script syntax."""
    if "\x00" in value or len(value) > 1_000_000:
        raise ValueError("Invalid Ren'Py string literal.")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace(
        "\r", "\\u000d"
    ).replace("\n", "\\n") + '"'


def say_quoted_literal(value: str) -> str:
    """Ren'Py say literals collapse raw spaces; Python string-table literals do not."""
    return re.sub(r"(?<= ) ", r"\\ ", quoted_literal(value))


def read_literal(value: str, start: int = 0, *, say: bool = False) -> tuple[str, int]:
    if start >= len(value) or value[start] not in "\"'" or value[start:start + 3] in (
        '"""', "'''"
    ):
        raise ValueError("Only single-line quoted Ren'Py literals are supported.")
    quote, index = value[start], start + 1
    output: list[str] = []
    escapes = {"n": "\n", "r": "r" if say else "\r", "\\": "\\", '"': '"', "'": "'"}
    if say:
        escapes[" "] = " "
    while index < len(value):
        character = value[index]
        if character == quote:
            return "".join(output), index + 1
        if character in "\r\n\x00\t":
            raise ValueError("Unsupported control character in Ren'Py literal.")
        if say and character == " " and value[index - 1] == " ":
            index += 1
            continue
        if character == "\\":
            index += 1
            if value[index:index + 5] == "u000d":
                output.append("\r")
                index += 5
                continue
            if index >= len(value) or value[index] not in escapes:
                raise ValueError("Unsupported Ren'Py literal escape.")
            character = escapes[value[index]]
        output.append(character)
        index += 1
    raise ValueError("Unterminated Ren'Py literal.")


def _literal_speaker_end(value: str, syntax: str) -> int:
    """v4 exporter output: the end of a leading literal speaker and its one space, or 0."""
    if syntax != SYNTAX_V4:
        return 0
    match = LITERAL_SPEAKER.match(value)
    return match.end() + 1 if match and value[match.end():match.end() + 2] == ' "' else 0


def _v4_suffix(suffix: str) -> tuple[bool, str] | None:
    """The fixed v4 output suffix: ``[ nointeract][ (k="v", ...)]``, or None."""
    nointeract = suffix.startswith(" nointeract")
    rest = suffix[len(" nointeract"):] if nointeract else suffix
    if not rest:
        return nointeract, ""
    if rest.startswith(" ") and canonical_arguments(rest[1:]):
        return nointeract, rest[1:]
    return None


def _say(value: str, syntax: str = SYNTAX_V2) -> tuple[SayShape, str, int, int]:
    speaker_end = _literal_speaker_end(value, syntax)
    if speaker_end:
        start = speaker_end
        shape = literal_speaker_shape(value[:start - 1])
    else:
        start = next((i for i, char in enumerate(value) if char in "\"'"), -1)
        if start < 0 or (start and value[start - 1] != " "):
            raise ValueError("Unsupported Ren'Py say structure.")
        shape = symbolic_prefix(value[:start - 1] if start else "", syntax)
    text, end = read_literal(value, start, say=True)
    suffix = value[end:]
    clauses = _v4_suffix(suffix) if syntax == SYNTAX_V4 else (
        (suffix == " nointeract", "") if suffix in ("", " nointeract") else None
    )
    if clauses is None:
        raise ValueError("Unsupported Ren'Py say suffix.")
    shape = SayShape(shape.speaker, shape.attributes, shape.temporary_attributes, *clauses)
    return shape, text, start, end


@dataclass(frozen=True)
class TemplateRecord:
    kind: str
    block: str
    slot: int
    speaker: str
    source: str
    candidate: str
    literal_start: int
    literal_end: int
    line: int
    attributes: tuple[str, ...] = ()
    temporary_attributes: tuple[str, ...] = ()
    nointeract: bool = False
    # Canonical v4 say arguments; snapshot entries omit the key while it is empty.
    arguments: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "attributes", tuple(self.attributes))
        object.__setattr__(self, "temporary_attributes", tuple(self.temporary_attributes))

    def say_shape(self) -> SayShape:
        return SayShape(
            self.speaker, self.attributes, self.temporary_attributes, self.nointeract,
            self.arguments,
        )


@dataclass(frozen=True)
class TemplateDocument:
    raw: bytes
    language: str
    records: tuple[TemplateRecord, ...]
    # Recognised unsupported blocks, counted by kind; they yield no records.
    exclusions: tuple[tuple[str, int], ...] = ()
    excluded_blocks: tuple[str, ...] = ()
    # The text rule the reader applied: renpy-text-v3 also accepts balanced custom tags.
    format_rules: str = RENPY_FORMAT

    def snapshot(self, relative: str, source_language: str) -> SourceSnapshot:
        validate_relative_source(relative)
        if "\\" in relative:
            raise ValueError("Ren'Py logical source paths must use forward slashes.")
        logical = PARSER_VERSION + ":" + relative
        descriptor = SourceDescriptor(
            logical, ADAPTER_ID, "native-template-v1:" + self.language,
            PARSER_VERSION, relative, -1, source_language,
            sha256(self.raw).hexdigest(), self.format_rules,
        )
        shapes: dict[str, list[tuple[object, ...]]] = {}
        for record in self.records:
            if record.kind == "dialogue":
                # Keep the historical shape for unchanged plain statements.
                shape: tuple[object, ...] = (record.speaker, record.source)
                if (
                    record.attributes or record.temporary_attributes or record.nointeract
                    or record.arguments
                ):
                    shape += (record.attributes, record.temporary_attributes, record.nointeract)
                if record.arguments:
                    shape += (record.arguments,)
                shapes.setdefault(record.block, []).append(shape)
        structures = {
            block: sha256(repr(shape).encode()).hexdigest() for block, shape in shapes.items()
        }
        units = []
        entries = []
        context_bytes = 0
        for record in self.records:
            key = record.source if record.kind == "string" else f"{record.block}:{record.slot}"
            identity = "\x00".join((PARSER_VERSION, relative, record.kind, key))
            unit_id = "renpy-v1:" + sha256(identity.encode()).hexdigest()
            structure = structures[record.block] if record.kind == "dialogue" else sha256(
                key.encode()
            ).hexdigest()
            context = (
                f"Ren'Py {record.kind}; block={record.block}; slot={record.slot}; "
                f"speaker={record.speaker or 'narrator'}; "
                f"structure={structure}"
            )
            context_bytes += len(context.encode("utf-8"))
            if context_bytes > MAX_CONTEXT_BYTES:
                raise ValueError("Ren'Py aggregate review context size limit exceeded.")
            units.append(TextUnitDraft(
                unit_id, f"{record.kind}/{record.block}/{record.slot}", relative, -1,
                source_language, record.source, sha256(record.source.encode()).hexdigest(),
                "dialogue" if record.kind == "dialogue" else "interface", context,
            ))
            entry = {"unit_id": unit_id, **asdict(record),
                     "attributes": list(record.attributes),
                     "temporary_attributes": list(record.temporary_attributes)}
            if not record.arguments:
                # Earlier snapshots stay byte-identical.
                del entry["arguments"]
            entries.append(entry)
        metadata: dict[str, Any] = {
            "logical_id": logical,
            "raw_base64": base64.b64encode(self.raw).decode("ascii"),
            "encoding": "utf-8-sig" if self.raw.startswith(b"\xef\xbb\xbf") else "utf-8",
            "span_units": "decoded_unicode_characters",
            "template_language": self.language,
            "parser_version": PARSER_VERSION,
            "syntax_version": SYNTAX_VERSION,
            "records": entries,
        }
        if self.exclusions:
            # Only partial files gain the key, so earlier snapshots stay byte-identical.
            metadata["exclusions"] = dict(self.exclusions)
            metadata["excluded_blocks"] = list(self.excluded_blocks)
        return SourceSnapshot(descriptor, tuple(units), metadata)


_EXCLUDED_HEADS = {"voice": "voice_or_nvl_group", "nvl": "voice_or_nvl_group",
                   "extend": "extend_say"}
# Audited finish_say clauses: nointeract, with <expression>, id <name> and (arguments).
_SAY_CLAUSE = re.compile(r" (?:nointeract\b|with |id |\()")
EXCLUSION_ORDER = (
    "voice_or_nvl_group", "extend_say", "unsupported_say_prefix", "unsupported_say_suffix",
)


def _generated_head(code: str) -> bool:
    """Whether code has the generated shape of a translatable voice/nvl/extend head."""
    if code in ("voice sustain", "nvl clear"):
        return True
    if code.startswith("voice "):
        rest = code[6:]
        if rest[:1] in ('"', "'"):
            try:
                return read_literal(rest)[1] == len(rest)
            except ValueError:
                return False
        return re.fullmatch(r"[A-Za-z_][\w.]*", rest) is not None
    if code.startswith("extend "):
        start = next((i for i, char in enumerate(code) if char in "\"'"), -1)
        if start < 0 or code[start - 1] != " ":
            return False
        try:
            symbolic_prefix("x" + code[6:start - 1])
            read_literal(code, start, say=True)
        except ValueError:
            return False
        return True
    return False


def _signature(code: str, syntax: str = SYNTAX_V2) -> tuple[str | None, object] | None:
    """Classify one generated statement code as (excluded kind, structure) or None.

    Only fixed voice/nvl/extend heads and a say with a symbolic prefix, one literal
    and an engine say clause are recognised as excluded kinds; a supported say has
    kind None. Anything else is unrecognised and stays a whole-file error.
    """
    head = code.split(" ", 1)[0]
    if head in _EXCLUDED_HEADS:
        # Only generated statement code: free-text notes such as `# voice later` are
        # not statements and stay ignored like any other translator comment.
        return (_EXCLUDED_HEADS[head], head) if _generated_head(code) else None
    start = next((i for i, char in enumerate(code) if char in "\"'"), -1)
    if start < 0 or (start and code[start - 1] != " "):
        return None
    try:
        shape = symbolic_prefix(code[:start - 1] if start else "", syntax)
        _, end = read_literal(code, start, say=True)
    except ValueError:
        return None
    suffix = code[end:]
    if syntax == SYNTAX_V4:
        speaker_end = _literal_speaker_end(code, syntax)
        if speaker_end:
            # A v4 literal speaker as the exporter writes it.
            try:
                _, end = read_literal(code, speaker_end, say=True)
            except ValueError:
                return None
            if _v4_suffix(code[end:]) is not None:
                return None, ("literal_speaker", code[end:])
        elif _v4_suffix(suffix) is not None:
            return None, (shape, suffix)
    if start == 0 and suffix[:2] in (' "', " '"):
        # A literal speaker expression, as the generator writes `"Name" "What"`.
        try:
            _, second = read_literal(code, end + 1, say=True)
        except ValueError:
            return None
        rest = code[second:]
        if rest in ("", " nointeract") or _SAY_CLAUSE.match(rest):
            return "unsupported_say_prefix", ("literal_speaker", rest)
        return None
    if suffix in ("", " nointeract"):
        return None, (shape, suffix)
    if not _SAY_CLAUSE.match(suffix):
        return None
    return "unsupported_say_suffix", (shape, suffix)


def _excluded_kind(code: str, syntax: str = SYNTAX_V2) -> str | None:
    signature = _signature(code, syntax)
    return signature[0] if signature else None


def _block_exclusions(lines: list[str], syntax: str = SYNTAX_V2) -> str | None:
    """Pre-scan one generated dialogue block: comments name every statement's code.

    A translation block replaces its whole group, so a voice/nvl/extend statement or an
    unsupported say clause in either the source comments or the statements excludes
    the block. Exporting only its say would silently drop the rest of the group.
    """
    found = set()
    for line in lines:
        code = line[6:] if line.startswith("    # ") else (
            line[4:] if line.startswith("    ") and not line.startswith("     ") else ""
        )
        kind = _excluded_kind(code, syntax) if code else None
        if kind:
            found.add(kind)
    return next((kind for kind in EXCLUSION_ORDER if kind in found), None)


def parse_template(
    raw: bytes, language: str, *, custom_tags: bool = False, syntax: str = SYNTAX_V2,
    self_closing_tags: frozenset[str] | None = None,
) -> TemplateDocument:
    """Read one template; ``custom_tags`` accepts balanced custom tags (renpy-text-v3).

    ``self_closing_tags`` (not None) reads and declares renpy-text-v4; a standalone
    custom tag must be one of them (template readers pass none). Template input
    keeps renpy-symbolic-say-v2. The exporter's round trip passes the grammar its
    original-source snapshot was read with, so v3 speakers and v4 literal speakers and
    say arguments reparse.
    """
    language_identifier(language)
    valid_syntax(syntax)
    self_closing = self_closing_tags is not None
    custom_tags = custom_tags or self_closing
    # A paired source comment begins with a literal or a speaker and a space.
    comment_say = re.compile(
        r"[A-Za-z_]\w* .*?[\"']" if syntax == SYNTAX_V2 else r"[A-Za-z_][\w.\[\]]* .*?[\"']"
    )
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError("Ren'Py template file size limit exceeded.")
    text = raw.decode("utf-8-sig")
    if "\x00" in text or "\t" in text:
        raise ValueError("NUL and tab indentation are unsupported in Ren'Py templates.")
    physical_lines = text.splitlines(keepends=True)
    # Block membership is structural: a top-level translate header starts a block.
    excluded_at: dict[int, str] = {}
    current: tuple[int, list[str]] | None = None
    for number, physical in enumerate(physical_lines, 1):
        line = physical.rstrip("\r\n")
        if not line.startswith(" ") and line.strip().startswith("translate "):
            if current is not None and (kind := _block_exclusions(current[1], syntax)):
                excluded_at[current[0]] = kind
            header = _HEADER.fullmatch(line)
            current = (number, []) if header is not None and header[2] not in (
                "strings", "python",
            ) else None
        elif current is not None:
            current[1].append(line)
    if current is not None and (kind := _block_exclusions(current[1], syntax)):
        excluded_at[current[0]] = kind
    records: list[TemplateRecord] = []
    native_ids: set[str] = set()
    string_keys: set[str] = set()
    exclusions: dict[str, int] = {}
    excluded_blocks: list[str] = []
    block, offset, slot = "", 0, 0
    pending: tuple[SayShape, str] | None = None
    block_count = 0
    skipping = False
    # Excluded blocks keep the generator's structure: one source comment per statement.
    commented: list[object] = []
    stated: list[object] = []

    # A dialogue block with unsupported text syntax is excluded whole, so an exported
    # translation never drops one of its statements.
    text_excluded = False
    block_start = 0
    opaque = False

    def close_block() -> None:
        nonlocal text_excluded
        if skipping and commented != stated:
            raise ValueError("Ren'Py dialogue needs an unambiguous matching source comment.")
        commented.clear()
        stated.clear()
        if text_excluded:
            del records[block_start:]
            exclusions["unsupported_text_syntax"] = exclusions.get(
                "unsupported_text_syntax", 0) + 1
            excluded_blocks.append(block)
            text_excluded = False

    for number, physical in enumerate(physical_lines, 1):
        line = physical.rstrip("\r\n")
        stripped = line.strip()
        line_offset = offset
        offset += len(physical)
        if len(line) > 65536:
            raise ValueError("Ren'Py template physical line limit exceeded.")
        if not stripped:
            continue
        if opaque:
            if line.startswith(" "):
                continue
            opaque = False
        if not line.startswith(" ") and stripped.startswith("translate "):
            if pending is not None or (block and not block_count):
                raise ValueError("Incomplete Ren'Py translation block.")
            close_block()
            opaque_header = _OPAQUE_HEADER.fullmatch(line)
            if opaque_header is not None and opaque_header[1] == language:
                # Counted and skipped as data; a later top-level line ends the block.
                kind = "translate_" + opaque_header[2].split(" ")[0] + "_block"
                exclusions[kind] = exclusions.get(kind, 0) + 1
                block, slot, block_count, block_start = "", 0, 0, len(records)
                skipping, opaque = False, True
                continue
            header = _HEADER.fullmatch(line)
            if header is None or header[1] != language:
                raise ValueError("Unsupported Ren'Py header or template language mismatch.")
            block, slot, block_count, block_start = header[2], 0, 0, len(records)
            if block in {"python", "style", "default", "None"}:
                raise ValueError("Executable Ren'Py translation blocks are unsupported.")
            if block != "strings":
                if block in native_ids:
                    raise ValueError("Duplicate native Ren'Py translation identifier.")
                native_ids.add(block)
            skipping = number in excluded_at
            if skipping:
                kind = excluded_at[number]
                exclusions[kind] = exclusions.get(kind, 0) + 1
                excluded_blocks.append(block)
            continue
        if stripped.startswith("#") and not skipping:
            if block and block != "strings" and line.startswith("    # "):
                comment = line[6:]
                if comment.startswith(('"', "'")) or comment_say.match(comment):
                    if pending is not None:
                        raise ValueError("Ambiguous paired Ren'Py source comments.")
                    pending = _say(comment, syntax)[:2]
            continue
        if stripped.startswith("#"):
            if line.startswith("    # ") and (
                signature := _signature(line[6:], syntax)
            ) is not None:
                commented.append(signature)
            continue
        if not block or not line.startswith("    ") or line.startswith("     "):
            raise ValueError("Only generated Ren'Py translation statements are supported.")
        statement = line[4:]
        if skipping:
            # Excluded statements are never used; each must still be a recognised
            # generated statement, so arbitrary code cannot hide in a counted block.
            signature = _signature(statement, syntax)
            if signature is None:
                raise ValueError("Only generated Ren'Py translation statements are supported.")
            stated.append(signature)
            block_count += 1
            continue
        if block == "strings":
            if statement.startswith("old ") and pending is None:
                source, end = read_literal(statement, 4)
                if statement[end:].strip():
                    raise ValueError("Invalid Ren'Py old string key.")
                pending = (SayShape(), source)
                continue
            if not statement.startswith("new ") or pending is None:
                raise ValueError("Ren'Py string tables require paired old/new literals.")
            target, end = read_literal(statement, 4)
            if statement[end:].strip():
                raise ValueError("Unsupported Ren'Py new string suffix.")
            shape, source = pending
            if source in string_keys:
                raise ValueError("Duplicate Ren'Py old key in a template file.")
            string_keys.add(source)
            if not source.strip():
                # Counted like the original-source reader: nothing to translate.
                exclusions["empty_text"] = exclusions.get("empty_text", 0) + 1
                pending, slot, block_count = None, slot + 1, block_count + 1
                continue
            start, kind = 4, "string"
        else:
            shape, target, start, end = _say(statement, syntax)
            if pending is None or shape != pending[0] or not pending[1].strip():
                raise ValueError("Ren'Py dialogue needs an unambiguous matching source comment.")
            source, kind = pending[1], "dialogue"
        try:
            gated_tokens(source, custom=custom_tags, standalone_tags=self_closing_tags)
            if target:
                gated_tokens(target, custom=custom_tags, standalone_tags=self_closing_tags)
        except ValueError:
            # Counted like the original-source reader's unsupported_text_syntax; a
            # string pair is excluded alone and keeps the later slots unchanged.
            if kind == "string":
                exclusions["unsupported_text_syntax"] = exclusions.get(
                    "unsupported_text_syntax", 0) + 1
            else:
                text_excluded = True
            pending, slot, block_count = None, slot + 1, block_count + 1
            continue
        records.append(TemplateRecord(
            kind, block, slot, shape.speaker, source, target,
            line_offset + 4 + start, line_offset + 4 + end, number,
            shape.attributes, shape.temporary_attributes, shape.nointeract, shape.arguments,
        ))
        if len(records) > MAX_RECORDS:
            raise ValueError("Ren'Py template record limit exceeded.")
        pending, slot, block_count = None, slot + 1, block_count + 1
    close_block()
    if pending is not None or not (records or exclusions) or (block and not block_count):
        raise ValueError("Missing or incomplete native Ren'Py template statements.")
    return TemplateDocument(
        raw, language, tuple(records), tuple(sorted(exclusions.items())),
        tuple(excluded_blocks), RENPY_SELF_CLOSING_FORMAT if self_closing else (
            RENPY_TAG_FORMAT if custom_tags else RENPY_FORMAT
        ),
    )
