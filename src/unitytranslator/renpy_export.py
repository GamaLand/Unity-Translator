"""Stage approved native Ren'Py files; no game writes or deployment authority."""

import base64
import json
from collections.abc import Callable
from dataclasses import asdict, replace
from hashlib import sha256
from typing import Any
from uuid import uuid4
from weakref import WeakKeyDictionary

from unitytranslator.control_markers import ControlMarker
from unitytranslator.filesystem import checked_path, hash_file
from unitytranslator.reader_adapters import BUILTIN_READERS, result_from_report
from unitytranslator.renpy_custom_tags import evidence_names
from unitytranslator.renpy_format import (
    RENPY_FORMATS,
    reads_custom_tags,
    reads_self_closing_tags,
    unit_rules,
)
from unitytranslator.renpy_say import SYNTAX_V2, SYNTAX_VERSION, SayShape, valid_syntax
from unitytranslator.renpy_templates import (
    MAX_FILE_BYTES,
    MAX_RECORDS,
    TemplateDocument,
    TemplateRecord,
    language_identifier,
    parse_template,
    quoted_literal,
    say_quoted_literal,
)
from unitytranslator.repository import ProjectRepository, canonical, descriptor_rules
from unitytranslator.source_contracts import (
    ReaderContext,
    SourceDescriptor,
    SourceSnapshot,
    validate_relative_source,
)
from unitytranslator.validation import format_issues
from unitytranslator.workers.renpy_probe import template_files

_REVISION_KEYS = ("unit_id", "source_revision", "translation_revision", "version")
MAX_TOTAL_BYTES = 64 * 1024 * 1024
MAX_OUTPUT_FILES = 512
SHARD_BYTES = 1024 * 1024
SHARD_RECORDS = 4000
_ContextRows = dict[str, tuple[str, dict[str, Any]]]
_REVIEW_CONTEXTS: WeakKeyDictionary[
    ProjectRepository, dict[str, tuple[str, str, _ContextRows]]
] = WeakKeyDictionary()


# One record scope for the export transaction and its preflight, so they cannot diverge.
_ROWS_FROM = (
    "FROM text_units u JOIN source_revisions s ON s.id=u.source_revision "
    "JOIN work_items w USING(unit_id) "
    "LEFT JOIN translation_revisions t ON t.id=w.translation_revision "
    "JOIN source_descriptors d ON d.id=u.logical_source_id "
    "WHERE u.active=1 AND d.active=1 "
    "AND d.adapter_id IN ('renpy-templates','renpy-scripts')"
)
_HAS_DRAFT = "EXISTS(SELECT 1 FROM editor_drafts e WHERE e.unit_id=u.unit_id)"
# The columns of _rows that the selection checks read, for the bounded preflight.
_SELECTION_COLUMNS = (
    "SELECT u.unit_id,u.source_revision,u.original_key,u.logical_source_id,s.source_text,"
    "w.version,w.status,w.translation_revision,w.approved_source,w.approved_translation,"
    "t.text AS translation "
)
_Issues = dict[tuple[str, str, str, tuple[ControlMarker, ...]], bool]


def _rows(repo: ProjectRepository) -> list[dict[str, Any]]:
    return [dict(row) for row in repo.db.execute(
        "SELECT u.*,s.source_text,s.source_hash,s.context,s.category,s.source_language,"
        "w.version,w.status,w.translation_revision,w.approved_source,w.approved_translation,"
        "t.text AS translation," + _HAS_DRAFT + " AS has_draft "
        + _ROWS_FROM + " ORDER BY u.unit_id"
    )]


def _sources(repo: ProjectRepository) -> list[SourceDescriptor]:
    return [SourceDescriptor(**json.loads(row[0])) for row in repo.db.execute(
        "SELECT descriptor_json FROM source_descriptors "
        "WHERE adapter_id IN ('renpy-templates','renpy-scripts') AND active=1 ORDER BY id"
    )]


def _snapshot_metadata(repo: ProjectRepository, source: SourceDescriptor) -> dict[str, Any]:
    row = repo.db.execute(
        "SELECT ss.metadata_json,s.descriptor_json FROM snapshot_sources s "
        "JOIN source_snapshots ss ON ss.id=s.snapshot_id WHERE s.source_id=? "
        "ORDER BY ss.created_at DESC,ss.rowid DESC LIMIT 1", (source.logical_id,),
    ).fetchone()
    if row is None or row[1] != canonical(asdict(source)):
        raise ValueError("Native source snapshots are missing or stale; extract locally again.")
    metadata: dict[str, Any] = json.loads(row[0])
    if (
        metadata.get("complete_source_set") is not True
        or metadata.get("adapter_id") != source.adapter_id
    ):
        raise ValueError("A complete local native-template snapshot is required.")
    return metadata


def _stored_syntax(repo: ProjectRepository, source: SourceDescriptor) -> str:
    """The symbolic-say grammar the current local snapshot was read with.

    Templates and snapshots without the key keep renpy-symbolic-say-v2, so an existing
    project rereads with its recorded grammar until an explicit re-extraction.
    """
    if source.adapter_id != "renpy-scripts":
        return SYNTAX_V2
    row = repo.db.execute(
        "SELECT json_extract(ss.metadata_json,'$.syntax_version'),s.descriptor_json "
        "FROM snapshot_sources s JOIN source_snapshots ss ON ss.id=s.snapshot_id "
        "WHERE s.source_id=? ORDER BY ss.created_at DESC,ss.rowid DESC LIMIT 1",
        (source.logical_id,),
    ).fetchone()
    if row is None or row[1] != canonical(asdict(source)):
        raise ValueError("Native source snapshots are missing or stale; extract locally again.")
    if row[0] is not None and not isinstance(row[0], str):
        raise ValueError("Unknown Ren'Py symbolic say grammar version.")
    return valid_syntax(row[0] or SYNTAX_VERSION)


def _standalone_tags(
    rules: str, metadata: dict[str, Any] | None = None,
) -> frozenset[str] | None:
    """The renpy-text-v4 reparse argument of a descriptor rule (None below v4).

    Original-source snapshots supply their recorded registration evidence; templates
    carry none, so they accept no standalone tag.
    """
    if not reads_self_closing_tags(rules):
        return None
    return evidence_names((metadata or {}).get("self_closing_custom_tags"))


def _with_say_defaults(metadata: dict[str, Any]) -> dict[str, Any]:
    """Compare legacy plain snapshots without rewriting history or granting approvals.

    v4 ``arguments`` gets no default: readers omit the key while it is empty, so an
    entry compares equal only to an entry written the same way.
    """
    return {
        "syntax_version": SYNTAX_VERSION, **metadata,
        "records": [
            {"attributes": [], "temporary_attributes": [], "nointeract": False, **record}
            for record in metadata.get("records", ())
        ],
    }


def template_candidate(repo: ProjectRepository, unit_id: str) -> dict[str, Any] | None:
    """Present snapshot text as untrusted provenance, never as a target revision."""
    row = repo.db.execute(
        "SELECT d.descriptor_json,s.source_text,s.context FROM text_units u "
        "JOIN source_descriptors d ON d.id=u.logical_source_id "
        "JOIN source_revisions s ON s.id=u.source_revision "
        "WHERE u.unit_id=? AND u.active=1 AND d.adapter_id='renpy-templates'", (unit_id,),
    ).fetchone()
    if row is None:
        return None
    source = SourceDescriptor(**json.loads(row[0]))
    try:
        metadata = _snapshot_metadata(repo, source)
    except ValueError:
        return None  # Portable history is not a verified local template snapshot.
    for entry in metadata.get("records", ()):
        if entry["unit_id"] == unit_id and entry["source"] == row[1] and entry["candidate"]:
            return {
                "text": entry["candidate"], "template_language": metadata["template_language"],
                "source_file": source.source_file, "block": entry["block"],
                "speaker": entry["speaker"], "slot": entry["slot"], "line": entry["line"],
                "trusted": False, "target_language_verified": False,
                "issues": format_issues(
                    row[1], entry["candidate"], rules=repo.format_rules(unit_id),
                    markers=repo.control_markers(),
                ),
            }
    return None


def _review_context_index(repo: ProjectRepository, source: SourceDescriptor) -> _ContextRows:
    identity = repo.db.execute(
        "SELECT ss.id,s.descriptor_json FROM snapshot_sources s "
        "JOIN source_snapshots ss ON ss.id=s.snapshot_id WHERE s.source_id=? "
        "ORDER BY ss.created_at DESC,ss.rowid DESC LIMIT 1", (source.logical_id,),
    ).fetchone()
    descriptor = canonical(asdict(source))
    if identity is None or identity[1] != descriptor:
        raise ValueError("A current local native snapshot is required for review context.")
    cache = _REVIEW_CONTEXTS.setdefault(repo, {})
    previous = cache.get(source.logical_id)
    if previous is not None and previous[:2] == (identity[0], descriptor):
        return previous[2]
    metadata = _snapshot_metadata(repo, source)
    # Original byte payloads are not a presentation cache. Drop them before
    # indexing a large snapshot and retain hashes, locations and say structure only.
    metadata.pop("original_members", None)
    metadata.pop("raw_base64", None)
    contexts: _ContextRows = {}
    for entry in metadata.get("records", ()):
        shape = SayShape(entry["speaker"], tuple(entry.get("attributes", ())),
                         tuple(entry.get("temporary_attributes", ())))
        contexts[entry["unit_id"]] = (sha256(entry["source"].encode()).hexdigest(), {
            "file": source.source_file, "line": entry["line"], "block": entry["block"],
            "speaker": shape.prefix().strip() or "—",
        })
    for location in metadata.get("locations", ()):
        entry = metadata["records"][location["record"]]
        context = contexts[entry["unit_id"]][1]
        context.update(
            file=location.get("container", source.source_file) + " / " + location["member"],
            line=location["line"],
        )
    cache[source.logical_id] = (identity[0], descriptor, contexts)
    return contexts


def add_review_context(repo: ProjectRepository, rows: list[dict[str, Any]]) -> None:
    """Cache display context by immutable local snapshot; never cache export authority."""
    native = [row for row in rows if row["format_rules"] in RENPY_FORMATS]
    needed = {row["logical_source_id"] for row in native}
    for row in native:
        row.pop("native_context", None)
    for source in _sources(repo):
        if source.logical_id not in needed:
            continue
        try:
            contexts = _review_context_index(repo, source)
        except ValueError:
            continue
        for row in native:
            found = contexts.get(row["unit_id"])
            if row["logical_source_id"] == source.logical_id and found is not None and (
                found[0] == row["source_hash"]
            ):
                row["native_context"] = dict(found[1])


def _emit(
    document: TemplateDocument, snapshot: SourceSnapshot, language: str,
    selection: dict[str, dict[str, Any]], global_strings: dict[str, str], emitted: set[str],
    syntax: str = SYNTAX_V2, markers: tuple[ControlMarker, ...] = (),
) -> tuple[list[bytes], dict[str, int]]:
    blocks: dict[str, list[tuple[TemplateRecord, str]]] = {}
    strings = []
    fallback = 0
    rules = snapshot.source.format_rules
    for record, unit in zip(document.records, snapshot.units, strict=True):
        if record.kind == "dialogue":
            blocks.setdefault(record.block, []).append((record, unit.unit_id))
        elif record.source in global_strings and record.source not in emitted:
            strings.append((record.source, global_strings[record.source]))
            emitted.add(record.source)
    heading = ["# Generated by UnityTranslator; reviewed native translations only.", ""]
    lines = heading.copy()
    expected: list[tuple[str, str, SayShape, str, str]] = []
    payloads: list[bytes] = []
    size = sum(len(line.encode()) + 1 for line in lines)
    string_header = False
    dialogue_statements = 0

    def flush() -> None:
        nonlocal lines, expected, size, string_header
        if expected:
            raw = ("\n".join(lines) + "\n").encode("utf-8")
            output = parse_template(
                raw, language, custom_tags=reads_custom_tags(rules), syntax=syntax,
                self_closing_tags=_standalone_tags(rules, snapshot.metadata),
            )
            actual = [(r.kind, r.block, r.say_shape(), r.source, r.candidate)
                      for r in output.records]
            if output.exclusions or actual != expected or any(
                format_issues(old, new, rules=unit_rules(rules, kind + "/"), markers=markers)
                for kind, _, _, old, new in actual
            ):
                raise ValueError("Generated native file failed its fixed-grammar round trip.")
            payloads.append(raw)
        lines, expected = heading.copy(), []
        size = sum(len(line.encode()) + 1 for line in lines)
        string_header = False

    def append(
        group_lines: list[str], group: list[tuple[str, str, SayShape, str, str]], *,
        string: bool = False,
    ) -> None:
        nonlocal size, string_header
        group_size = sum(len(line.encode()) + 1 for line in group_lines)
        header = f"translate {language} strings:"
        header_size = len(header.encode()) + 1 if string and not string_header else 0
        if expected and (
            size + group_size + header_size > SHARD_BYTES
            or len(expected) + len(group) > SHARD_RECORDS
        ):
            flush()
        header_size = len(header.encode()) + 1 if string and not string_header else 0
        if size + group_size + header_size > MAX_FILE_BYTES or len(group) > MAX_RECORDS:
            raise ValueError("A complete native translation block exceeds the output file bounds.")
        if string and not string_header:
            lines.append(header)
            size += header_size
            string_header = True
        lines.extend(group_lines)
        expected.extend(group)
        size += group_size

    for block, entries in blocks.items():
        if not any(unit_id in selection for _, unit_id in entries):
            continue  # Leave the engine's original block in control.
        group_lines = [f"translate {language} {block}:"]
        group = []
        for record, unit_id in entries:
            row = selection.get(unit_id)
            target = row["translation"] if row else record.source
            fallback += row is None
            shape = record.say_shape()
            group_lines.extend((
                "    # " + shape.statement(say_quoted_literal(record.source)),
                "    " + shape.statement(say_quoted_literal(target)), "",
            ))
            group.append(("dialogue", block, shape, record.source, target))
            dialogue_statements += 1
        append(group_lines, group)
    if strings:
        for old, new in strings:
            append(["    old " + quoted_literal(old), "    new " + quoted_literal(new), ""],
                   [("string", "strings", SayShape(), old, new)], string=True)
    flush()
    counts = {
        "fallback_dialogue": fallback, "string_mappings": len(strings),
        "dialogue_statements": dialogue_statements,
        "omitted_dialogue_statements": sum(r.kind == "dialogue" for r in document.records)
        - dialogue_statements,
        "omitted_string_occurrences": sum(
            r.kind == "string" and r.source not in global_strings for r in document.records
        ),
        "mapped_string_occurrences": sum(
            r.kind == "string" and r.source in global_strings for r in document.records
        ),
    }
    return payloads, counts


def _has_issues(
    issues: _Issues, source: str, translation: str, rules: str,
    markers: tuple[ControlMarker, ...],
) -> bool:
    """``format_issues`` is pure; one export call memoizes it by its complete inputs."""
    key = (source, translation, rules, markers)
    if key not in issues:
        issues[key] = bool(format_issues(source, translation, rules=rules, markers=markers))
    return issues[key]


def _check_selection(
    current: dict[str, dict[str, Any]], records: list[dict[str, Any]] | None,
    rules_of: Callable[[str], str], markers_of: Callable[[], tuple[ControlMarker, ...]],
    issues: _Issues,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], tuple[ControlMarker, ...]]:
    """The selection checks shared by the export transaction and its preflight.

    ``current`` holds the rows of the export scope in unit order: every row in the
    transaction; the approved or explicitly selected rows in the preflight.
    """
    if records is None:
        records = [{key: row[key] for key in _REVISION_KEYS}
                   for row in current.values() if row["status"] == "approved"]
    if not records or any(
        set(record) != set(_REVISION_KEYS)
        or any(not isinstance(record[key], str) or not record[key]
               for key in _REVISION_KEYS[:-1])
        or type(record["version"]) is not int or record["version"] < 0
        for record in records
    ) or len({record["unit_id"] for record in records}) != len(records):
        raise ValueError("Select current approved native translations without duplicates.")
    selection = {}
    markers = markers_of()
    for frozen in records:
        selected = current.get(frozen["unit_id"])
        if (
            selected is None or any(selected[key] != frozen[key] for key in _REVISION_KEYS)
            or selected["status"] != "approved"
            or selected["approved_source"] != selected["source_revision"]
            or selected["approved_translation"] != selected["translation_revision"]
            or not selected["translation"] or _has_issues(
                issues, selected["source_text"], selected["translation"],
                rules := rules_of(selected["unit_id"]), (),
            )
        ):
            raise ValueError("Native export approval, revision or protected format changed.")
        if _has_issues(issues, selected["source_text"], selected["translation"], rules, markers):
            # An approval made before the policy cannot carry a broken marker out.
            raise ValueError(
                "An approved translation changes a fixed control marker; review it again "
                "before export."
            )
        selection[selected["unit_id"]] = selected
    return records, selection, markers


def _prologue(
    repo: ProjectRepository, language: str,
) -> tuple[list[SourceDescriptor], bool, str, str]:
    """Checks that precede the source probe: language, sources, namespace and grammar."""
    language_identifier(language)
    sources = _sources(repo)
    if not sources or len({source.profile_id for source in sources}) != 1:
        raise ValueError("Extract one complete native Ren'Py template language set first.")
    first = sources[0]
    original = first.adapter_id == "renpy-scripts"
    if original:
        from unitytranslator.renpy_scripts import SOURCE_NAMESPACE

        input_language = SOURCE_NAMESPACE
    else:
        input_language, _, _ = template_files(repo.paths.game, first.source_file)
    if language.casefold() == input_language.casefold():
        raise ValueError("Export requires a different language namespace from the input templates.")
    # Speakers come only from the snapshot's verified records, read with the grammar
    # that snapshot recorded; model output supplies quoted literal text only.
    syntax = _stored_syntax(repo, first)
    return sources, original, input_language, syntax


def _string_conflict(repo: ProjectRepository) -> bool:
    """Approved global strings that the export transaction would refuse in any order.

    The transaction refuses when an approved string record follows a non-null
    different value for the same source text. When every approved value of a source
    text is non-null, two distinct values meet that condition in any snapshot order. A
    null value resets the comparison depending on that order, so such source texts are
    left to the transaction.
    """
    values: dict[str, set[str | None]] = {}
    for source_text, translation in repo.db.execute(
        "SELECT s.source_text,t.text " + _ROWS_FROM
        + " AND w.status='approved' AND substr(u.original_key,1,7)='string/'"
    ):
        values.setdefault(source_text, set()).add(translation)
    return any(None not in found and len(found) > 1 for found in values.values())


def preflight(
    repo: ProjectRepository, language: str, records: list[dict[str, Any]] | None = None, *,
    issues: _Issues | None = None, inputs: bool = True,
) -> None:
    """Refuse before the source probe what the export transaction would refuse anyway.

    Database-only checks run in the transaction's order with its exact messages, then
    ``inputs`` hashes the files the current snapshots recorded. Every check runs again in
    the transaction against fresh rows and a fresh source read; nothing here grants
    export authority.
    """
    sources, _, _, _ = _prologue(repo, language)
    issues = {} if issues is None else issues
    with repo.transaction():  # One consistent read; no reader runs inside it.
        if len({source.format_rules for source in sources}) != 1:
            raise ValueError("Active Ren'Py sources use more than one text rule.")
        # _HAS_DRAFT as an IN list, so the index on editor_drafts drives this lookup.
        if repo.db.execute(
            "SELECT EXISTS(SELECT 1 " + _ROWS_FROM
            + " AND u.unit_id IN (SELECT unit_id FROM editor_drafts))"
        ).fetchone()[0]:
            raise ValueError("Finish or discard native source editor drafts before exporting.")
        if records is None:
            cursor = repo.db.execute(
                _SELECTION_COLUMNS + _ROWS_FROM + " AND w.status='approved' ORDER BY u.unit_id"
            )
        else:
            cursor = repo.db.execute(
                _SELECTION_COLUMNS + _ROWS_FROM
                + " AND u.unit_id IN (SELECT value FROM json_each(?)) ORDER BY u.unit_id",
                (json.dumps([
                    record["unit_id"] for record in records
                    if isinstance(record, dict) and isinstance(record.get("unit_id"), str)
                ]),),
            )
        current = {row["unit_id"]: dict(row) for row in cursor}
        # repository.descriptor_format_rules, each descriptor parsed once and only when a
        # selected record needs it, as the transaction's repo.format_rules does.
        descriptors = dict(repo.db.execute(
            "SELECT id,descriptor_json FROM source_descriptors "
            "WHERE adapter_id IN ('renpy-templates','renpy-scripts') AND active=1"
        ).fetchall())
        rules: dict[str, str] = {}

        def rules_of(unit_id: str) -> str:
            row = current[unit_id]
            owner = row["logical_source_id"]
            if owner not in rules:
                rules[owner] = descriptor_rules(descriptors[owner])
            return unit_rules(rules[owner], str(row["original_key"]))

        _check_selection(current, records, rules_of, repo.control_markers, issues)
        if _string_conflict(repo):
            raise ValueError("Conflicting approved global Ren'Py string mappings.")
    if inputs:
        check_inputs(repo, sources)


def _recorded(
    repo: ProjectRepository, sources: list[SourceDescriptor],
) -> list[tuple[SourceDescriptor, dict[str, str]]]:
    """Fingerprints of each source's latest snapshot, as ``_snapshot_metadata`` selects it.

    A missing or stale snapshot is skipped here; the export transaction refuses it.
    """
    found = []
    for source in sources:
        repo.check_cancelled()
        row = repo.db.execute(
            "SELECT json_extract(ss.metadata_json,'$.fingerprints'),s.descriptor_json "
            "FROM snapshot_sources s JOIN source_snapshots ss ON ss.id=s.snapshot_id "
            "WHERE s.source_id=? ORDER BY ss.created_at DESC,ss.rowid DESC LIMIT 1",
            (source.logical_id,),
        ).fetchone()
        if row is None or row[1] != canonical(asdict(source)) or not isinstance(row[0], str):
            continue
        recorded = json.loads(row[0])
        if isinstance(recorded, dict):
            found.append((source, {
                relative: digest for relative, digest in recorded.items()
                if isinstance(relative, str) and isinstance(digest, str)
            }))
    return found


def recorded_fingerprints(repo: ProjectRepository) -> dict[str, str]:
    """The game files and digests the current local snapshots recorded."""
    merged: dict[str, str] = {}
    for _, recorded in _recorded(repo, _sources(repo)):
        merged.update(recorded)
    return merged


def check_inputs(
    repo: ProjectRepository, sources: list[SourceDescriptor] | None = None,
    known: dict[str, str] | None = None,
) -> None:
    """Refuse when a file the current snapshots recorded is missing or changed.

    A changed or missing selected source file changes its descriptor, which the probe
    reports as a changed source set; any other recorded file makes the snapshot content
    stale. ``known`` holds current digests that a caller has already computed.
    """
    sources = _sources(repo) if sources is None else sources
    known = known or {}
    descriptor_changed = stale = False
    digests: dict[str, str | None] = {}

    def current(relative: str) -> str | None:
        if relative not in digests:
            digests[relative] = known.get(relative)
            if digests[relative] is None:
                try:
                    validate_relative_source(relative)
                    digests[relative] = hash_file(checked_path(repo.paths.game / relative))
                except (OSError, ValueError):
                    pass  # Missing or refused by path policy: the probe cannot match it.
        return digests[relative]

    for source, recorded in _recorded(repo, sources):
        if source.fingerprint and current(source.source_file) != source.fingerprint:
            descriptor_changed = True
        for relative, digest in recorded.items():
            if current(relative) != digest:
                stale = True
    if descriptor_changed:
        raise ValueError("Native source set changed; extract and review again before exporting.")
    if stale:
        raise ValueError("Native source snapshot content is stale; extract locally again.")


def export_native(
    repo: ProjectRepository, language: str, records: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Freeze current approvals and an explicit project-language/native-language mapping."""
    issues: _Issues = {}
    preflight(repo, language, records, issues=issues)
    return export_preflighted(repo, language, records, issues=issues)


def export_preflighted(
    repo: ProjectRepository, language: str, records: list[dict[str, Any]] | None = None, *,
    issues: _Issues | None = None,
) -> dict[str, Any]:
    """The authoritative export after a caller's ``preflight``; every check runs again."""
    issues = {} if issues is None else issues
    sources, original, input_language, syntax = _prologue(repo, language)
    first = sources[0]
    # No database transaction is held while the isolated reader runs.
    report = BUILTIN_READERS.select((first.adapter_id,)).probe(
        ReaderContext(
            repo.paths.game, repo.paths.project, repo.source_language,
            text_rules=first.format_rules, say_syntax=syntax,
        ), first.source_file,
    ).report
    if len({source.format_rules for source in sources}) != 1:
        raise ValueError("Active Ren'Py sources use more than one text rule.")
    # Readers emit the base rule; the stored rule is a project decision applied at ingest.
    fresh = result_from_report(report, replace_source_set=True)
    fresh = replace(fresh, snapshots=tuple(
        replace(s, source=replace(s.source, format_rules=first.format_rules))
        for s in fresh.snapshots
    ))
    verified = {s.source.logical_id: s for s in fresh.snapshots}
    if {source.logical_id: source for source in sources} != {
        key: snapshot.source for key, snapshot in verified.items()
    }:
        raise ValueError("Native source set changed; extract and review again before exporting.")
    with repo.transaction():
        if _sources(repo) != sources:
            raise ValueError("Active native source descriptors changed during inspection.")
        rows = _rows(repo)
        current = {row["unit_id"]: row for row in rows}
        units = {u.unit_id: u for s in fresh.snapshots for u in s.units}
        owners = {u.unit_id: s.source.logical_id for s in fresh.snapshots for u in s.units}
        if current.keys() != units.keys():
            raise ValueError("Current records differ from the complete verified native source set.")
        if any(row["has_draft"] for row in rows):
            raise ValueError("Finish or discard native source editor drafts before exporting.")
        for unit_id, unit in units.items():
            row = current[unit_id]
            if row["logical_source_id"] != owners[unit_id] or any(
                row[key] != value for key, value in asdict(unit).items()
            ):
                raise ValueError("Native source records or context changed; extract again.")
            meaning = {key: value for key, value in asdict(unit).items()
                       if key not in ("source_file", "source_object", "original_key")}
            if sha256(canonical(meaning).encode()).hexdigest() != row["source_revision"]:
                raise ValueError("Native source revision does not match its verified record.")
        records, selection, markers = _check_selection(
            current, records, repo.format_rules, repo.control_markers, issues,
        )
        documents = []
        global_strings: dict[str, str] = {}
        approved_strings: dict[str, str] = {}
        occurrences: dict[str, list[str]] = {}
        for source in sources:
            snapshot = verified[source.logical_id]
            metadata = _with_say_defaults(_snapshot_metadata(repo, source))
            fingerprints = report["fingerprints"]
            legacy_fingerprints = {
                key: value for key, value in fingerprints.items()
                if key not in report.get("dialect_evidence", {}).get("fingerprints", {})
            }
            if metadata.get("fingerprints") not in (fingerprints, legacy_fingerprints) or any(
                metadata.get(key) != value for key, value in snapshot.metadata.items()
            ) or metadata.get("dialect_evidence", {}).get("say_features") != report.get(
                "dialect_evidence", {},
            ).get("say_features"):
                raise ValueError("Native source snapshot content is stale; extract locally again.")
            raw = base64.b64decode(snapshot.metadata["raw_base64"], validate=True)
            document = (
                TemplateDocument(raw, input_language, tuple(
                    TemplateRecord(**{
                        key: entry[key]
                        for key in TemplateRecord.__dataclass_fields__ if key in entry
                    })
                    for entry in snapshot.metadata["records"]
                )) if original else parse_template(
                    raw, input_language, custom_tags=reads_custom_tags(source.format_rules),
                    self_closing_tags=_standalone_tags(source.format_rules),
                )
            )
            documents.append((source, snapshot, document))
            for record, unit in zip(document.records, snapshot.units, strict=True):
                if record.kind != "string":
                    continue
                occurrences.setdefault(record.source, []).append(unit.unit_id)
                current_row = current[unit.unit_id]
                if current_row["status"] == "approved":
                    previous = approved_strings.get(record.source)
                    if previous is not None and previous != current_row["translation"]:
                        raise ValueError("Conflicting approved global Ren'Py string mappings.")
                    approved_strings[record.source] = current_row["translation"]
                if unit.unit_id in selection:
                    target = selection[unit.unit_id]["translation"]
                    if record.source in global_strings and global_strings[record.source] != target:
                        raise ValueError("Conflicting approved global Ren'Py string mappings.")
                    global_strings[record.source] = target
        staged: list[tuple[str, bytes]] = []
        emitted: set[str] = set()
        coverage = []
        total = 0
        for source, snapshot, document in documents:
            payloads, counts = _emit(
                document, snapshot, language, selection, global_strings, emitted, syntax,
                markers,
            )
            item = {"source": asdict(source), **counts,
                    "approved_records": sum(u.unit_id in selection for u in snapshot.units),
                    "total_records": len(snapshot.units)}
            outputs = []
            for part, payload in enumerate(payloads, 1):
                total += len(payload)
                if total > MAX_TOTAL_BYTES or len(staged) >= MAX_OUTPUT_FILES:
                    raise ValueError("Native output total-size limit exceeded.")
                suffix = "" if len(payloads) == 1 else f"_{part:04d}"
                name = (
                    f"game/tl/{language}/ut_{sha256(source.logical_id.encode()).hexdigest()}"
                    + suffix + ".rpy"
                )
                outputs.append({"file": name, "sha256": sha256(payload).hexdigest()})
                staged.append((name, payload))
            if len(outputs) == 1:
                item.update(outputs[0])
            elif outputs:
                item["files"] = outputs
            coverage.append(item)

        def verify_sources() -> None:
            if original:
                from unitytranslator.engines import renpy_inputs

                if renpy_inputs(repo.paths.game)["source_candidates"] != report["source_inventory"]:
                    raise ValueError("Original Ren'Py source selection changed during export.")
                for relative, digest in report["fingerprints"].items():
                    if hash_file(checked_path(repo.paths.game / relative)) != digest:
                        raise ValueError("Original Ren'Py source changed during export.")
                return
            _, files, _ = template_files(repo.paths.game, first.source_file)
            discovered = {p.relative_to(repo.paths.game).as_posix() for p in files}
            if discovered != set(report["fingerprints"]):
                raise ValueError("Native template file selection changed during export.")
            for path in files:
                with path.open("rb") as stream:
                    raw = stream.read(MAX_FILE_BYTES + 1)
                if sha256(raw).hexdigest() != report["fingerprints"][path.relative_to(
                    repo.paths.game
                ).as_posix()]:
                    raise ValueError("Native template bytes changed during export.")

        verify_sources()
        identity = uuid4().hex
        pending_name = "exports/.pending-renpy-" + identity
        pending = repo.paths.output(pending_name)
        pending.mkdir(parents=True, exist_ok=False)
        for name, payload in staged:
            target = repo.paths.output(pending_name + "/" + name)
            target.parent.mkdir(parents=True, exist_ok=True)
            with repo.paths.output(pending_name + "/" + name).open("xb") as stream:
                stream.write(payload)
        manifest = {
            "format_version": 2 if any("files" in item for item in coverage) else 1,
            "kind": "staged-renpy-native-files",
            "project_id": repo.project_id, "adapter_id": first.adapter_id,
            "parser_version": first.schema_version, "format_rules": first.format_rules,
            "syntax_version": syntax,
            "source_language": repo.source_language, "target_language": repo.target_language,
            "language_mapping": {repo.target_language: language},
            "input_template_language": input_language,
            "selection": records, "fingerprints": report["fingerprints"], "coverage": coverage,
            "global_string_occurrences": [
                {"source": key, "unit_ids": value, "exported": key in global_strings}
                for key, value in sorted(occurrences.items())
            ],
            "outside_scope": report["outside_scope"],
            "excluded_files": report["excluded_files"],
            "installation": "unsupported", "language_activation": "unverified",
            "source_files_modified": False,
        }
        if reads_self_closing_tags(first.format_rules):
            # The recipient accepts exactly these standalone custom tags.
            manifest["self_closing_custom_tags"] = sorted(set().union(*(
                _standalone_tags(source.format_rules, snapshot.metadata) or ()
                for source, snapshot, _ in documents
            )))
        if original:
            manifest["exclusion_counts"] = report["exclusion_counts"]
            manifest["input_kind"] = "original_source"
            manifest["dialect_evidence"] = report["dialect_evidence"]
            manifest["version_evidence"] = report["version_evidence"]
            manifest["source_resolution"] = report["source_resolution"]
        elif "exclusion_counts" in report:
            # Partial template input stays visibly partial in its staged evidence.
            manifest["exclusion_counts"] = report["exclusion_counts"]
            manifest["coverage_state"] = report["coverage_state"]
        repo.paths.write_json(pending_name + "/manifest.json", manifest)
        for name, payload in staged:
            with repo.paths.output(pending_name + "/" + name).open("rb") as reader:
                if reader.read(len(payload) + 1) != payload:
                    raise ValueError("Staged native-file integrity check failed.")
        expected_manifest = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode()
        with repo.paths.output(pending_name + "/manifest.json").open("rb") as reader:
            if reader.read(len(expected_manifest) + 1) != expected_manifest:
                raise ValueError("Staged native manifest changed before publication.")
        verify_sources()
        if _rows(repo) != rows or _sources(repo) != sources:
            raise ValueError("Native source, draft or approval changed while staging.")
        destination = repo.paths.output("exports/renpy-" + identity)
        if destination.exists():
            raise ValueError("Native export destination exists; no files were replaced.")
        repo.paths.output(pending_name).rename(destination)
    return {
        "folder": str(destination), "manifest": str(destination / "manifest.json"),
        "sources": len(sources), "files": len(staged), "approved_translations": len(selection),
        "language_mapping": {repo.target_language: language}, "installation": "unsupported",
    }
