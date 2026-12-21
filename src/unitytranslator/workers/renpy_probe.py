"""Bounded native-template inspection worker. Game scripts are parsed strictly as data."""

import json
import os
import sys
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from typing import Any

from unitytranslator.capabilities import NON_TEXT_EXCLUSIONS
from unitytranslator.filesystem import checked_path
from unitytranslator.renpy_say import SYNTAX_VERSION
from unitytranslator.renpy_templates import (
    ADAPTER_ID,
    MAX_FILE_BYTES,
    PARSER_VERSION,
    language_identifier,
    parse_template,
)
from unitytranslator.source_contracts import validate_relative_source

MAX_FILES = 128
MAX_TOTAL_BYTES = 8 * 1024 * 1024
# Directories and .rpy files count against the entry budget; other files (fonts,
# images) count only against the separate hard bound, which still fails closed.
MAX_ENTRIES = 4096
MAX_SCANNED_ENTRIES = 50000
MAX_DEPTH = 16


def template_files(game: Path, relative: str) -> tuple[str, tuple[Path, ...], list[str]]:
    validate_relative_source(relative)
    part = Path(relative)
    if (
        len(part.parts) < 4 or part.parts[:2] != ("game", "tl")
        or part.suffix.lower() != ".rpy"
    ):
        raise ValueError("Select a loose game/tl/<language>/*.rpy translation template.")
    language = language_identifier(part.parts[2])
    selected = checked_path(game / part)
    if not selected.is_relative_to(game) or not selected.is_file():
        raise ValueError("Selected native Ren'Py template is missing.")
    root = checked_path(game / "game" / "tl" / language)
    pending = [(root, 0)]
    files: list[Path] = []
    excluded: list[str] = []
    count, scanned, total = 0, 0, 0
    while pending:
        directory, depth = pending.pop()
        with os.scandir(checked_path(directory)) as entries:
            for entry in entries:
                scanned += 1
                count += entry.is_dir() or entry.name.lower().endswith(".rpy")
                if count > MAX_ENTRIES or scanned > MAX_SCANNED_ENTRIES:
                    raise ValueError("Ren'Py template discovery entry limit exceeded.")
                path = checked_path(Path(entry.path))
                if not path.is_relative_to(root):
                    raise ValueError("Ren'Py template path escaped its language root.")
                if path.is_dir():
                    if depth >= MAX_DEPTH:
                        raise ValueError("Ren'Py template discovery depth limit exceeded.")
                    pending.append((path, depth + 1))
                elif path.is_file():
                    if path.suffix.lower() != ".rpy":
                        excluded.append(path.relative_to(game).as_posix())
                        continue
                    size = path.stat().st_size
                    total += size
                    if size > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES or len(files) >= MAX_FILES:
                        raise ValueError("Ren'Py template file or total-size limit exceeded.")
                    files.append(path)
    return language, tuple(sorted(files)), sorted(excluded)


def probe(
    game: Path, relative: str, source_language: str, *, custom_tags: bool = False,
    self_closing_tags: bool = False,
) -> dict[str, Any]:
    game = checked_path(game)
    language, files, excluded = template_files(game, relative)
    fingerprints: dict[str, str] = {}
    snapshots = []
    native_ids: set[str] = set()
    strings: dict[str, str] = {}
    exclusions: dict[str, dict[str, int]] = {}
    for path in files:
        with path.open("rb") as stream:
            raw = stream.read(MAX_FILE_BYTES + 1)
        before = sha256(raw).hexdigest()
        document = parse_template(
            raw, language, custom_tags=custom_tags,
            # Templates carry no registration evidence: v4 reads them as v3.
            self_closing_tags=frozenset() if self_closing_tags else None,
        )
        with path.open("rb") as stream:
            after = stream.read(MAX_FILE_BYTES + 1)
        if after != raw:
            raise ValueError("Ren'Py source changed while reading.")
        name = path.relative_to(game).as_posix()
        snapshot = document.snapshot(name, source_language)
        if snapshot.source.fingerprint != before:
            raise ValueError("Ren'Py source bytes differ from their fingerprint.")
        blocks = [record.block for record in document.records
                  if record.kind == "dialogue" and record.slot == 0]
        for block in (*blocks, *document.excluded_blocks):
            if block in native_ids:
                raise ValueError("Duplicate native Ren'Py identifier across template files.")
            native_ids.add(block)
        if document.exclusions:
            exclusions[name] = dict(document.exclusions)
        for record in document.records:
            if record.kind == "string":
                previous = strings.get(record.source)
                if previous is not None and previous != record.candidate:
                    raise ValueError("Conflicting global Ren'Py string mappings.")
                strings[record.source] = record.candidate
        snapshots.append(snapshot)
        fingerprints[name] = before
    if template_files(game, relative)[1] != files:
        raise ValueError("Ren'Py source file selection changed while reading.")
    if not any(snapshot.units for snapshot in snapshots):
        raise ValueError("Missing or incomplete native Ren'Py template statements.")
    report: dict[str, Any] = {
        "adapter_id": ADAPTER_ID, "adapter_version": "1", "format_version": 2,
        "engine_report": {"format_version": 1, "engine": "renpy", "selection": "source"},
        "parser_version": PARSER_VERSION,
        "syntax_version": SYNTAX_VERSION,
        "template_language": language,
        "complete_source_set": True,
        "extraction": "supported", "application": "unsupported", "errors": [],
        "fingerprints": fingerprints,
        "source_descriptors": [asdict(s.source) for s in snapshots],
        "units": [asdict(u) for s in snapshots for u in s.units],
        "payloads": [s.metadata for s in snapshots],
        "coverage": [{"path": name, "kind": "native_template", **(
            {"exclusion_counts": exclusions[name]} if name in exclusions else {}
        )} for name in fingerprints],
        "outside_scope": [
            "Original scripts, archives, compiled scripts, Python, screens and styles.",
            "Native installation and language activation are not verified.",
        ],
        "excluded_files": excluded,
    }
    if exclusions:
        # Counted unsupported blocks make this template input partial, never complete.
        totals = template_exclusions(exclusions)
        report["coverage_state"] = template_coverage_state(totals)
        report["exclusion_counts"] = totals
        if report["coverage_state"] == "partial":
            report["outside_scope"].append(
                "Voice/nvl groups, extend continuations and other say clauses are "
                "excluded and counted per block."
            )
    return report


def template_coverage_state(totals: dict[str, int]) -> str:
    """Partial unless every counted exclusion holds no translatable text."""
    return "partial" if any(
        count and kind not in NON_TEXT_EXCLUSIONS for kind, count in totals.items()
    ) else "complete"


def template_exclusions(per_file: dict[str, dict[str, int]]) -> dict[str, int]:
    total: dict[str, int] = {}
    for counts in per_file.values():
        for kind, count in counts.items():
            total[kind] = total.get(kind, 0) + count
    return dict(sorted(total.items()))


def main() -> int:
    try:
        args = sys.argv[1:]
        # A trailing fixed flag selects renpy-text-v3 (custom) or renpy-text-v4
        # (self-closing) reading; nothing else is accepted.
        rules = args[-1] if args[-1:] in (["--custom-tags"], ["--self-closing-tags"]) else None
        game, relative, language = args[:-1] if rules else args
        print(json.dumps(
            probe(Path(game), relative, language, custom_tags=rules is not None,
                  self_closing_tags=rules == "--self-closing-tags"), ensure_ascii=True,
        ))
        return 0
    except Exception as exc:
        print(json.dumps({"fatal": type(exc).__name__, "message": str(exc)[:1024]}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
