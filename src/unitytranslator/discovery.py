"""Read-only discovery services shared by the CLI and desktop application."""

import json
import re
import sys
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import uuid4

from unitytranslator.capabilities import discovery_capabilities
from unitytranslator.diagnostics import Diagnostic
from unitytranslator.engines import engine_evidence, renpy_inputs
from unitytranslator.filesystem import ProjectPaths, checked_path, hash_file
from unitytranslator.profiles import match_profile
from unitytranslator.repository import ProjectRepository, canonical


def scan(paths: ProjectPaths, *, engine: str = "auto") -> dict[str, Any]:
    engines = engine_evidence(paths.game, engine)
    evidence = []
    candidates = []
    runtimes: set[str] = set()
    recommendations = []
    for data in sorted(paths.game.glob("*_Data")):
        checked_path(data)
        if not data.is_dir():
            continue
        info = data / "app.info"
        if info.is_file() and info.stat().st_size <= 4096:
            lines = checked_path(info).read_text(encoding="utf-8-sig").splitlines()
            if len(lines) >= 2:
                profile = match_profile(lines[0], lines[1])
                if profile is not None and (data / profile.source_hint).is_file():
                    recommendations.append(
                        {
                            "profile": profile.id,
                            "source": (data / profile.source_hint)
                            .relative_to(paths.game)
                            .as_posix(),
                            "status": "unverified_hint",
                        }
                    )
        for name in (
            "app.info",
            "Managed/Assembly-CSharp.dll",
            "Managed/Assembly-CSharp-firstpass.dll",
            "il2cpp_data/Metadata/global-metadata.dat",
        ):
            file = checked_path(data / name)
            if file.is_file():
                evidence.append(
                    {
                        "path": file.relative_to(paths.game).as_posix(),
                        "size": file.stat().st_size,
                        "sha256": hash_file(file),
                    }
                )
                if name.startswith("Managed/"):
                    runtimes.add("Mono")
                if name.startswith("il2cpp_data/"):
                    runtimes.add("IL2CPP")
        for file in sorted(data.iterdir()):
            checked_path(file)
            if file.is_file() and (
                file.suffix == ".assets"
                or file.name == "globalgamemanagers"
                or re.fullmatch(r"level\d+", file.name)
            ):
                candidates.append(
                    {"path": file.relative_to(paths.game).as_posix(), "size": file.stat().st_size}
                )
    report = {
        "format_version": 1,
        "created_at": datetime.now(UTC).isoformat(),
        "runtime_indicators": sorted(runtimes),
        "evidence": evidence,
        "source_candidates": candidates,
        "extraction": "unknown",
        "application": "unknown",
        "uncertainties": [
            "File candidates do not prove that they are text sources.",
            "Runtime indicators do not establish definite runtime compatibility.",
            "External language/mod and font support is not yet verified.",
        ],
        "recommendations": recommendations,
        "engine_report": engines,
    }
    if "renpy" in engines["detected"] or engines["engine"] == "renpy":
        inputs = renpy_inputs(paths.game)
        report["renpy_inputs"] = inputs
        report["container_indicators"] = inputs["container_indicators"] + (
            ["serialized_asset_candidate"] if candidates else []
        )
    report["capabilities"] = discovery_capabilities(report).to_dict()
    return report


_I2_UNIT_TEXT = (
    "unit_id", "original_key", "source_file", "source_language", "source_text", "source_hash",
)


_I2_REPORT_FIELDS = frozenset({
    "reader", "reader_version", "unity_versions", "objects", "i2_scripts", "i2_candidates",
    "units", "errors", "diagnostics",
})


def _i2_unit_shape(unit: Any) -> bool:
    """Exactly the record fields, with types, before any record is constructed."""
    return (
        isinstance(unit, dict)
        and set(_I2_UNIT_TEXT) | {"source_object"} <= set(unit)
        <= set(_I2_UNIT_TEXT) | {"source_object", "category", "context"}
        and all(isinstance(unit[name], str) for name in _I2_UNIT_TEXT)
        and type(unit["source_object"]) is int
        and -(1 << 63) <= unit["source_object"] < (1 << 63)
        and all(isinstance(unit.get(name, ""), str) for name in ("category", "context"))
    )


def _i2_report_shape(result: dict[str, Any]) -> bool:
    """Only the Unity worker's own fields; later stages add every other report field."""

    def records(name: str, required: bool = False) -> bool:
        value = result.get(name, None if required else [])
        return isinstance(value, list) and all(isinstance(item, dict) for item in value)

    objects = result.get("objects", {})
    return (
        set(result) <= _I2_REPORT_FIELDS
        and all(isinstance(result.get(name, ""), str) for name in ("reader", "reader_version"))
        and isinstance(result.get("unity_versions", []), list)
        and all(isinstance(item, str) for item in result.get("unity_versions", []))
        and isinstance(objects, dict)
        and all(type(count) is int for count in objects.values())
        and records("units", True) and records("errors", True)
        and records("diagnostics") and records("i2_scripts") and records("i2_candidates")
        and all(_i2_unit_shape(unit) for unit in result["units"])
        and all(isinstance(item.get("code"), str) for item in result.get("diagnostics", []))
    )


def _probe_i2_source(
    paths: ProjectPaths, relative: str, timeout: float = 120, *, source_language: str = "en",
    cancelled: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    from unitytranslator.worker_process import run_json_worker

    part = Path(relative)
    if part.is_absolute() or part.drive:
        raise ValueError("Source path must be relative to the game root.")
    source = checked_path(paths.game / part)
    if not source.is_relative_to(paths.game) or not source.is_file():
        raise ValueError("Source must be a file in the game folder.")
    before = hash_file(source)
    worker = (
        [sys.executable, "--unity-worker"]
        if getattr(sys, "frozen", False)
        else [sys.executable, "-m", "unitytranslator.workers.unity_probe"]
    )
    result = run_json_worker(
        [
            *worker,
            str(source),
            source.relative_to(paths.game).as_posix(),
            str(paths.game),
            source_language,
        ],
        timeout=timeout,
        cancelled=cancelled or (lambda: False),
        max_output=32 * 1024 * 1024,
    )
    if hash_file(source) != before:
        raise ValueError("Source hash changed during inspection; the result was not accepted.")
    if not _i2_report_shape(result):
        raise ValueError("Unity reader worker returned an invalid result.")
    ids = [unit["unit_id"] for unit in result["units"]]
    if len(set(ids)) != len(ids):
        raise ValueError("Ambiguous source set: duplicate logical ID.")
    result.update(
        {
            "format_version": 1,
            "source": relative,
            "sha256_before": before,
            "sha256_after": before,
            "application": "unknown",
            "extraction": "supported" if result["units"] and not result["errors"] else "unknown",
        }
    )
    result["counts"] = {
        "records": len(ids),
        "unique_texts": len({u["source_text"] for u in result["units"]}),
        "characters": sum(len(u["source_text"]) for u in result["units"]),
        "errors": len(result["errors"]),
        "diagnostics": dict(Counter(item["code"] for item in result.get("diagnostics", []))),
    }
    result["capabilities"] = discovery_capabilities(result, inspected=True).to_dict()
    return result


def probe_source(
    paths: ProjectPaths, relative: str, timeout: float = 120, *, source_language: str = "en",
    cancellation: Callable[[], bool] | None = None,
    engine: str = "auto", text_rules: str | None = None,
    progress: Callable[[str, str, int, int], None] | None = None,
) -> dict[str, Any]:
    """Probe one selected source; ``text_rules`` is the Ren'Py rule readers apply.

    ``progress`` receives the steps of the original-source Ren'Py reader.
    """
    from unitytranslator.reader_adapters import BUILTIN_READERS
    from unitytranslator.source_contracts import ReaderContext, validate_relative_source

    validate_relative_source(relative)
    source = checked_path(paths.game / relative)
    if not source.is_relative_to(paths.game) or not source.is_file():
        raise ValueError("Source must be an existing file inside the game directory.")
    engines = engine_evidence(paths.game, engine)
    if engines["engine"] == "ambiguous":
        raise ValueError("Ambiguous engine evidence; select an explicit inspection engine.")
    if (
        engines["engine"] == "renpy" and source.suffix.lower() == ".rpy"
        and Path(relative).parts[:2] == ("game", "tl")
    ):
        return BUILTIN_READERS.select(("renpy-templates",)).probe(
            ReaderContext(
                paths.game, paths.project, source_language, timeout,
                cancellation or (lambda: False), text_rules or "",
            ), relative,
        ).report
    if (
        engines["engine"] == "renpy" and (
            source.suffix.lower() in (".rpy", ".rpa") or source.name.endswith("_ren.py")
        )
        and Path(relative).parts[0] == "game"
    ):
        return BUILTIN_READERS.select(("renpy-scripts",)).probe(
            ReaderContext(
                paths.game, paths.project, source_language, timeout,
                cancellation or (lambda: False), text_rules or "", progress=progress,
            ), relative,
        ).report
    if source.name.lower().endswith("_ren.py"):
        raise ValueError(
            "Ren'Py input detected: _ren.py is a separate unsupported source dialect; "
            "native text mapping has not been verified. No Python file is executed."
        )
    if engines["engine"] == "renpy" or source.suffix.lower() in (".rpy", ".rpyc", ".rpa"):
        raise ValueError(
            "Ren'Py input detected. Select a supported loose game/tl/<language>/*.rpy template; "
            "or a supported original .rpy/RPA-3.0 source. Compiled-only reading is unsupported."
        )
    if engines["engine"] == "unknown" and not (
        source.suffix.lower() == ".assets"
        or source.name == "globalgamemanagers"
        or re.fullmatch(r"level\d+", source.name)
    ):
        raise ValueError("No engine or built-in reader matches this source; select an engine.")
    reader_id = "i2"
    info = checked_path(paths.game / Path(relative).parts[0] / "app.info")
    if info.is_file() and info.stat().st_size <= 4096:
        lines = info.read_text(encoding="utf-8-sig").splitlines()
        if len(lines) >= 2 and (profile := match_profile(lines[0], lines[1])) is not None:
            reader_id = profile.reader_id
    reader = BUILTIN_READERS.select((reader_id,))
    return reader.probe(
        ReaderContext(
            paths.game, paths.project, source_language, timeout, cancellation or (lambda: False)
        ),
        relative,
    ).report


def save_report(paths: ProjectPaths, kind: str, report: dict[str, Any]) -> Path:
    return paths.write_json(f"snapshots/{kind}-{uuid4().hex}.json", report)


def validate_source_selection(
    repository: ProjectRepository, report: dict[str, Any], *, confirmed: str | None = None,
) -> None:
    """Missing Ren'Py sources require a separate decision, never silent retirement.

    ``confirmed`` is the token of the exact ``source_changes`` list the user accepted.
    """
    if report.get("adapter_id") not in ("renpy-templates", "renpy-scripts"):
        return
    profiles = {source["profile_id"] for source in report["source_descriptors"]}
    active_profiles = {
        row[0] for row in repository.db.execute(
            "SELECT DISTINCT profile_id FROM source_descriptors "
            "WHERE adapter_id IN ('renpy-templates','renpy-scripts') AND active=1"
        )
    }
    if active_profiles - profiles:
        raise ValueError("This project already has another active Ren'Py template language set.")
    incoming = {source["logical_id"] for source in report["source_descriptors"]}
    existing = {
        row["id"] for row in repository.db.execute(
            "SELECT id,profile_id FROM source_descriptors "
            "WHERE adapter_id IN ('renpy-templates','renpy-scripts') AND active=1"
        ) if row["profile_id"] in profiles
    }
    if missing := existing - incoming:
        raise Diagnostic(
            "Previously active Ren'Py templates are missing: {p0}", p0=", ".join(sorted(missing))
        )
    changes = source_changes(repository, report)
    if changes is not None and changes["token"] != confirmed:
        raise SourceChangesUnconfirmed(changes=changes)


MAX_NAMED_CHANGES = 5


class SourceChangesUnconfirmed(Diagnostic):
    """Script files vanished or cannot be read; ``changes`` is what a user must confirm."""

    def __init__(self, changes: dict[str, Any]) -> None:
        names = [f"{item['name']} ({item['reason']})" for item in changes["unreadable"]] + [
            name + " (missing)" for name in changes["missing"]
        ]
        if len(names) > MAX_NAMED_CHANGES:
            # ``changes`` keeps the full list; the message must not be cut silently.
            names[MAX_NAMED_CHANGES:] = [f"and {len(names) - MAX_NAMED_CHANGES} more"]
        super().__init__(
            "Source files are missing or cannot be read, so nothing was changed: {p0}. "
            "To continue without them, confirm this exact list with {p1}.",
            p0="; ".join(names), p1=changes["token"],
        )
        self.changes = changes


def source_changes(
    repository: ProjectRepository, report: dict[str, Any],
) -> dict[str, Any] | None:
    """Script files a new reading would drop that the user has not accepted before.

    A file is listed when the last extraction read it and it is gone, or when it cannot be
    read and the last extraction did not already leave it out. An already left-out file is
    listed again only when active records would leave and it changed, is gone or hides the
    dialogue ID of such a record: its text decides which IDs and text tags of other files
    are unproven. ``records`` counts every active record this extraction would take off
    the active list; history and translations stay.
    """
    if report.get("adapter_id") != "renpy-scripts":
        return None
    missing: set[str] = set()
    unreadable: dict[str, dict[str, Any]] = {}
    leaving: set[str] = set()
    for payload in report["payloads"]:
        previous = repository.db.execute(
            "SELECT ss.metadata_json FROM snapshot_sources s "
            "JOIN source_snapshots ss ON ss.id=s.snapshot_id "
            "JOIN source_descriptors d ON d.id=s.source_id "
            "WHERE s.source_id=? AND d.active=1 "
            "ORDER BY ss.created_at DESC,ss.rowid DESC LIMIT 1", (payload["logical_id"],),
        ).fetchone()
        # A project restored from a portable file has no stored file list to compare.
        members = json.loads(previous[0]).get("original_members", ()) if previous else ()
        accepted = {m["name"]: m["sha256"] for m in members if "unreadable" in m}
        present = {m["name"]: m for m in payload["original_members"]}
        gone = {m["name"] for m in members} - accepted.keys() - present.keys()
        refused = {
            name: member for name, member in present.items()
            if "unreadable" in member and accepted.get(name) != member["sha256"]
        }
        dropped = accepted.keys() - present.keys()
        unproven = set(report.get("unproven_texts", ()))
        if not (gone or refused or dropped or unproven):
            continue
        retired = {row[0] for row in repository.db.execute(
            "SELECT unit_id FROM text_units WHERE active=1 AND logical_source_id=?",
            (payload["logical_id"],),
        )} - {entry["unit_id"] for entry in payload["records"]}
        if retired and not unproven.isdisjoint(row[0] for row in repository.db.execute(
            "SELECT s.source_text FROM text_units u JOIN source_revisions s "
            "ON s.id=u.source_revision WHERE u.unit_id IN (SELECT value FROM json_each(?))",
            (canonical(sorted(retired)),),
        )):
            refused = {name: m for name, m in present.items() if "unreadable" in m}
        if gone or retired and (refused or dropped) or refused.keys() - accepted.keys():
            missing |= (gone | dropped) if retired else gone
            unreadable.update(refused)
            leaving |= retired
    if not missing and not unreadable:
        return None
    units = canonical(sorted(leaving))
    counts = repository.db.execute(
        "SELECT coalesce(sum(translation_revision IS NOT NULL),0),"
        "coalesce(sum(status='approved'),0) FROM work_items "
        "WHERE unit_id IN (SELECT value FROM json_each(?))", (units,),
    ).fetchone()
    return {
        "missing": sorted(missing),
        "unreadable": [
            {"name": name, "reason": member["unreadable"]}
            for name, member in sorted(unreadable.items())
        ],
        "records": len(leaving), "translated": counts[0], "approved": counts[1],
        "token": sha256(canonical([
            repository.project_id, sorted(missing),
            [[name, member["sha256"]] for name, member in sorted(unreadable.items())], units,
        ]).encode("utf-8")).hexdigest()[:16],
    }


def extract_to_project(
    paths: ProjectPaths, relative: str, *, engine: str = "auto",
    format_rules: str | None = None, confirm_source_changes: str | None = None,
) -> dict[str, Any]:
    # Hold the writer lock during extraction, but no transaction while the worker runs.
    with ProjectRepository(paths) as repository:
        # Readers apply the rule the project will hold, so v3 reads custom tags.
        report = probe_source(
            paths, relative, source_language=repository.source_language, engine=engine,
            text_rules=repository.renpy_text_rules(format_rules),
        )
        output = save_report(paths, "extract", report)
        if report["extraction"] != "supported":
            raise Diagnostic(
                "Extraction could not be completed; diagnostic report: {p0}", p0=output
            )
        from unitytranslator.reader_adapters import result_from_report

        try:
            validate_source_selection(repository, report, confirmed=confirm_source_changes)
        except SourceChangesUnconfirmed as exc:
            exc.changes["report"] = str(output)
            raise
        snapshot = repository.ingest_reader_result(result_from_report(
            report, replace_source_set=report.get("complete_source_set") is True
        ), format_rules=format_rules)[0]
        return {
            "snapshot": snapshot,
            "report": str(output),
            "counts": report["counts"],
            "extraction": report["extraction"],
            "application": report["application"],
            "capabilities": report["capabilities"],
        }
