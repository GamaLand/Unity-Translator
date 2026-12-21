"""Package reviewed native output for additive or legacy translated-copy installation.

No proprietary game assets, save files, local projects or executable game code are
included. The recipient supplies the matching local build. The bundled fixed
installer adds only approved text and fixed helpers by default; the legacy API
retains its separate-copy behavior.
"""

import json
import os
import re
import zipfile
from collections.abc import Callable
from hashlib import sha256
from importlib.resources import files
from pathlib import Path
from typing import Any
from uuid import uuid4

from unitytranslator.diagnostics import Diagnostic
from unitytranslator.engines import engine_evidence, renpy_inputs
from unitytranslator.filesystem import checked_path, hash_file
from unitytranslator.recipient_scripts import installer_bytes
from unitytranslator.renpy_archive import read_index
from unitytranslator.renpy_custom_tags import MAX_NAMES
from unitytranslator.renpy_dialects import _CONTRACTS as _DIALECT_CONTRACTS
from unitytranslator.renpy_export import (
    MAX_OUTPUT_FILES,
    MAX_TOTAL_BYTES,
    _rows,
    _sources,
    check_inputs,
    export_preflighted,
    preflight,
    recorded_fingerprints,
)
from unitytranslator.renpy_format import RENPY_SELF_CLOSING_FORMAT, valid_custom_tag_name
from unitytranslator.renpy_language_selector import (
    SELECTOR_KEY_LABEL,
    SELECTOR_PATH,
    SELECTOR_ZIP_FILE,
    selector_bytes,
    selector_manifest,
)
from unitytranslator.renpy_runtime_family import ROOT_LAUNCHER, match_runtime_family
from unitytranslator.renpy_script_inputs import POLICY as INPUT_POLICY
from unitytranslator.renpy_script_inputs import (
    launch_executable,
    launch_root_refusals,
    script_inventory,
)
from unitytranslator.renpy_templates import language_identifier
from unitytranslator.repository import ProjectRepository, canonical
from unitytranslator.source_contracts import validate_relative_source

ADDON_V4 = "renpy-additive-v4.ps1"
APPROVALS = "evidence/approvals.json"
PILOT_NOTICE = (
    "Static engine-source evidence only. Install only into a full copy of the game folder "
    "and keep the original untouched. Ren'Py remembers the selected language, so normal "
    "launches use the last selected language until the patch is removed. Source inputs "
    "are bound; engine and script bytecode caches are not."
)
# The notice for a game script that fixes config.language, which Ren'Py prefers to the
# stored choice; only RENPY_LANGUAGE (Play-Translated.cmd) wins over it.
PILOT_NOTICE_FIXED_LANGUAGE = (
    "Static engine-source evidence only. Install only into a full copy of the game folder "
    "and keep the original untouched. A game script sets config.language, which Ren'Py "
    "prefers to the stored choice, so normal launches may use the game's language; "
    "Play-Translated.cmd selects the patch language. Source inputs are bound; engine and "
    "script bytecode caches are not."
)
INSTALLER = "renpy-copy.ps1"
METADATA = ".unitytranslator/renpy-copy"
LAUNCHER = "Play-Translated.cmd"
MAX_FILES = 20000
MAX_BYTES = 32 * 1024 * 1024 * 1024
MAX_DEPTH = 32
_VERSION = re.compile(rb"(?m)^version = ['\"]8\.1\.2\.23090503['\"]\r?$")
_PRIVATE_METADATA = {
    ".git", ".hg", ".svn", ".agents", ".codex", ".claude", ".cursor", ".ssh", ".aws",
    ".gnupg", ".env",
}


def _skip_copy(relative: str) -> str | None:
    path = Path(relative)
    parts = tuple(part.casefold() for part in path.parts)
    if parts[:2] == ("game", "saves"):
        return "game/saves: private progress remains in the original build"
    if parts[:2] == ("game", "cache"):
        return "game/cache: the translated copy generates its own caches"
    if "__pycache__" in parts and path.suffix.casefold() == ".pyc":
        return "Python bytecode caches: regenerated in the translated copy"
    if len(parts) == 1 and parts[0] in ("log.txt", "traceback.txt", "errors.txt"):
        return "Root runtime logs: not copied or distributed"
    return None


def _copy_gate(game: Path, language: str) -> str:
    """The cheap first checks of ``copy_build``: engine, pinned version, EXE, namespace."""
    game = checked_path(game)
    if engine_evidence(game)["engine"] != "renpy":
        raise ValueError("Translated-copy installation requires unambiguous Ren'Py evidence.")
    version = checked_path(game / "renpy/vc_version.py")
    if not version.is_file() or version.stat().st_size > 8192 or not _VERSION.search(
        version.read_bytes()
    ):
        raise ValueError("Translated-copy packages require the pinned Ren'Py 8.1.2 build.")
    executables = [checked_path(p) for p in game.glob("*.exe") if p.is_file()]
    if len(executables) != 1:
        raise ValueError("Select a build with one unambiguous root game executable.")
    namespace = checked_path(game / "game/tl" / language)
    if namespace.exists():
        raise ValueError("The target language namespace already exists in the supplied build.")
    for item in renpy_inputs(game)["source_candidates"]:
        if item["kind"] != "archive":
            continue
        index = read_index(checked_path(game / item["path"]))
        prefix = "tl/" + language.casefold() + "/"
        if any(member.name.casefold().startswith(prefix) for member in index.members):
            raise ValueError("The target language namespace already exists inside an archive.")
    return executables[0].name


def copy_build(
    game: Path, language: str, *, additive: bool = False,
) -> tuple[str, list[dict[str, Any]], dict[str, int]]:
    """Inventory the explicit new-copy scope; never change an original inventory."""
    game = checked_path(game)
    executable = _copy_gate(game, language)
    pending = [(game, 0)]
    entries = []
    omitted: dict[str, int] = {}
    seen: set[str] = set()
    count, total = 0, 0
    while pending:
        directory, depth = pending.pop()
        with os.scandir(checked_path(directory)) as children:
            for child in children:
                count += 1
                if count > MAX_FILES:
                    raise ValueError("Translated-copy discovery entry limit exceeded.")
                path = checked_path(Path(child.path))
                relative = path.relative_to(game).as_posix()
                validate_relative_source(relative)
                name = path.name.casefold()
                if additive and relative.casefold() == ".unitytranslator" and path.is_dir():
                    omitted["Installer receipts: not game inputs or distribution content"] = 1
                    continue
                if name in _PRIVATE_METADATA or name.startswith((".aider", ".env.")):
                    raise Diagnostic(
                        "A reviewed clean game build is required; private tooling or credential "
                        "metadata cannot enter a copy plan: {p0}", p0=relative
                    )
                if path.is_dir():
                    if depth >= MAX_DEPTH:
                        raise ValueError("Translated-copy discovery depth limit exceeded.")
                    pending.append((path, depth + 1))
                    continue
                if not path.is_file():
                    raise ValueError("Translated-copy sources must be regular files.")
                if reason := _skip_copy(relative):
                    omitted[reason] = omitted.get(reason, 0) + 1
                    continue
                if (
                    additive and path.suffix.casefold() == ".pyc"
                    and path.with_suffix(".py").is_file()
                ):
                    reason = "Paired Python bytecode: runtime-generated; source remains verified"
                    omitted[reason] = omitted.get(reason, 0) + 1
                    continue
                if (
                    relative.casefold() == LAUNCHER.casefold()
                    or relative.casefold().startswith(".unitytranslator/")
                ):
                    raise ValueError("The supplied build conflicts with translated-copy metadata.")
                if relative.casefold() in seen:
                    raise ValueError("Ambiguous translated-copy source paths.")
                seen.add(relative.casefold())
                size = path.stat().st_size
                total += size
                if total > MAX_BYTES or path.stat().st_nlink != 1:
                    raise ValueError("Translated-copy source size or link bounds exceeded.")
                entries.append({"path": relative, "sha256": hash_file(path), "bytes": size})
    return (
        executable,
        sorted(entries, key=lambda e: e["path"]), dict(sorted(omitted.items())),
    )


def _cmd(action: str) -> bytes:
    return (
        '@echo off\r\nsetlocal\r\npowershell.exe -NoProfile -ExecutionPolicy Bypass '
        f'-File "%~dp0{INSTALLER}" -Action {action}\r\n'
        'if errorlevel 1 pause\r\n'
    ).encode("ascii")


def _self_closing_tags(native: dict[str, Any], package: dict[str, Any]) -> None:
    """Copy the renpy-text-v4 standalone tag names: required exactly under that rule."""
    rules = native.get("format_rules") == RENPY_SELF_CLOSING_FORMAT
    names = native.get("self_closing_custom_tags")
    if rules != (names is not None) or (rules and (
        not isinstance(names, list) or len(names) > MAX_NAMES or names != sorted(set(names))
        or not all(isinstance(name, str) and valid_custom_tag_name(name) for name in names)
    )):
        raise ValueError("Native source snapshot content is stale; extract locally again.")
    if rules:
        package["self_closing_custom_tags"] = names


def _export_package(
    repo: ProjectRepository, language: str, *, additive: bool,
) -> dict[str, Any]:
    """Stage native output, then freeze its approvals and a matching-copy build plan."""
    adapters = {row[0] for row in repo.db.execute(
        "SELECT DISTINCT d.adapter_id FROM text_units u "
        "JOIN source_descriptors d ON d.id=u.logical_source_id WHERE u.active=1"
    )}
    if adapters not in ({"renpy-templates"}, {"renpy-scripts"}):
        raise ValueError(
            "A translated-copy package requires one complete native Ren'Py source set."
        )
    # Cheap refusals first: approvals, drafts and selection, the build gate, then the
    # recorded input hashes. The native export and copy_build recheck all of them.
    issues: dict[Any, bool] = {}
    preflight(repo, language, issues=issues, inputs=False)
    _copy_gate(repo.paths.game, language)
    check_inputs(repo)
    staged = export_preflighted(repo, language, issues=issues)
    native_root = checked_path(Path(staged["folder"]))
    native = json.loads(checked_path(Path(staged["manifest"])).read_bytes())
    executable, build, omitted = copy_build(repo.paths.game, language, additive=additive)
    rows, sources = _rows(repo), _sources(repo)
    selected = [{key: row[key] for key in (
        "unit_id", "source_revision", "translation_revision", "version",
    )} for row in rows if row["status"] == "approved"]
    if selected != native["selection"] or any(row["has_draft"] for row in rows):
        raise ValueError("Native approvals or drafts changed before package preparation.")
    if {source.logical_id: source.fingerprint for source in sources} != {
        item["source"]["logical_id"]: item["source"]["fingerprint"]
        for item in native["coverage"]
    }:
        raise ValueError("Native source ownership changed before package preparation.")
    identity = uuid4().hex
    metadata = ".unitytranslator/renpy-additive/" + identity if additive else METADATA
    installer = installer_bytes(INSTALLER)
    launcher = (
        '@echo off\r\nsetlocal\r\npowershell.exe -NoProfile -ExecutionPolicy Bypass '
        f'-File "%~dp0{metadata.replace('/', chr(92))}\\{INSTALLER}" -Action Launch\r\n'
        'if errorlevel 1 pause\r\n'
    ).encode("ascii")
    payloads: dict[str, bytes] = {}
    for item in native["coverage"]:
        for output in item.get("files", [item] if "file" in item else []):
            path = checked_path(native_root / output["file"])
            raw = path.read_bytes()
            if sha256(raw).hexdigest() != output["sha256"]:
                raise ValueError("Staged native payload changed before packaging.")
            if output["file"] in payloads:
                raise ValueError("Duplicate native output path.")
            payloads[output["file"]] = raw
    if len(payloads) > MAX_OUTPUT_FILES or sum(map(len, payloads.values())) > MAX_TOTAL_BYTES:
        raise ValueError("Translated-copy payload bounds exceeded.")
    if not payloads:
        raise ValueError("No approved native payloads are available for packaging.")
    package = {
        "format_version": 3 if additive else native["format_version"],
        "purpose": "unitytranslator-renpy-additive" if additive
        else "unitytranslator-renpy-translated-copy",
        "package_id": identity, "language": language, "game_executable": executable,
        "copy_folder": "UnityTranslatorRenpy-" + identity,
        "metadata_folder": metadata, "launcher": LAUNCHER,
        "copy_files": build, "copy_omissions": omitted,
        "save_policy": "Separate saves; the installer never changes original saves or game files.",
        "payloads": [{"path": name, "sha256": sha256(raw).hexdigest(), "bytes": len(raw)}
                     for name, raw in sorted(payloads.items())],
        "installer_sha256": sha256(installer).hexdigest(),
        "launcher_sha256": sha256(launcher).hexdigest(),
        "records": len(selected), "approved_revisions": selected,
        "source_language": repo.source_language, "target_language": repo.target_language,
        "input_fingerprints": native["fingerprints"],
        "syntax_version": native["syntax_version"],
        "dialect_evidence": native.get("dialect_evidence", {"family": "native-template-v1"}),
        "source_resolution": native.get("source_resolution", "template-language-folder-v1"),
        "runtime_write_scope": "The new translated copy, including its own local saves and caches.",
    }
    if native.get("format_rules", "renpy-text-v1") != "renpy-text-v1":
        # Older manifests stay byte-identical; the recipient refuses unknown rule values.
        package["format_rules"] = native["format_rules"]
    _self_closing_tags(native, package)
    addon = installer_bytes("renpy-additive.ps1")
    if additive:
        package.pop("copy_folder")
        package.update({
            "native_format_version": native["format_version"],
            "addon_sha256": sha256(addon).hexdigest(),
            "save_policy": "Use the game's normal saves; never restore or delete user progress.",
            "runtime_write_scope": "Normal game saves, logs, caches and compiled sidecars "
            "may change "
            "when the user launches the game. Installation never overwrites an existing file.",
        })
    encoded = (json.dumps(package, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    if len(encoded) > 32 * 1024 * 1024:
        raise ValueError("Translated-copy manifest size limit exceeded.")
    readme = (
        b"UnityTranslator Ren'Py translated-copy installation package\n\n"
        b"1. Close the game. Extract this package outside the original game.\n"
        b"2. Run Install.cmd. Select the matching original game and a separate output parent.\n"
        b"3. Review the exact create-new file plan and type INSTALL. No game is launched.\n"
        b"4. Use Play-Translated.cmd in the new copy to explicitly launch the selected language.\n"
        b"The recipient needs Windows PowerShell, not Python, a model or UnityTranslator.\n"
        b"Original saves/logs/caches are not copied. The new copy starts with separate saves.\n"
        b"Remove.cmd removes only unchanged owned copy files. Runtime-created or modified files\n"
        b"are preserved and reported; a partial removal is never reported as complete.\n"
        b"No original game file is distributed in this ZIP. Keep your original game.\n"
        b"Coverage and translation quality remain limited to the reviewed source subset.\n"
    )
    if additive:
        readme = (
            b"UnityTranslator Ren'Py additive language patch\n\n"
            b"1. Close the game. Extract this ZIP outside the game folder.\n"
            b"2. Run Install.cmd and select the ORIGINAL game's folder once.\n"
            b"3. Review the exact new-file plan and type INSTALL. No game is launched.\n"
            b"4. Run Play-Translated.cmd in the game folder to select the translated language.\n\n"
            b"The game is NOT copied. Only approved game/tl/<language>/*.rpy files, a launcher\n"
            b"and small installer/ownership records are added. Original scripts and archives\n"
            b"are not replaced. Existing paths or language namespaces cause refusal; no backup\n"
            b"is needed because no original file is overwritten. The original language remains.\n"
            b"Normal saves are used. Playing may update saves, caches, logs and Python bytecode\n"
            b"as usual; the patch does not back up or roll back gameplay data.\n\n"
            b"To uninstall: close the game, run Remove.cmd and select the same game folder.\n"
            b"Review the removal plan and type REMOVE. Only unchanged receipt-owned additions\n"
            b"are removed. Modified, linked and unknown files are preserved; "
            b"audit receipts remain.\n"
            b"Ren'Py may create compiled .rpyc files beside the translations. Those files are\n"
            b"not automatically claimed as owned. If present, automatic removal stops BEFORE\n"
            b"deleting translations, since orphaned .rpyc files can keep a translation active.\n"
            b"Review/remove those generated sidecars manually, then rerun Remove.cmd.\n"
            b"Do not delete unrelated game .rpyc files.\n\n"
            b"Keep this ZIP for removal. Updates require removing the old patch and creating\n"
            b"a new package; existing files are never silently adopted or overwritten.\n"
            b"Recipients need Windows PowerShell, not Python, a model or UnityTranslator.\n"
            b"Compatibility and coverage are limited to the matching reviewed build.\n"
        )
    evidence = {key: native[key] for key in (
        "format_version", "parser_version", "syntax_version", "format_rules", "source_language",
        "target_language", "language_mapping", "fingerprints", "coverage", "outside_scope",
        "selection",
    )}
    if "self_closing_custom_tags" in native:
        evidence["self_closing_custom_tags"] = native["self_closing_custom_tags"]
    if "exclusion_counts" in native:
        evidence["exclusion_counts"] = native["exclusion_counts"]
    if "dialect_evidence" in native:
        evidence["dialect_evidence"] = native["dialect_evidence"]
        evidence["version_evidence"] = native["version_evidence"]
        evidence["source_resolution"] = native["source_resolution"]
    contents = {
        "package.json": encoded, INSTALLER: installer,
        "Install.cmd": _cmd("Install"), "Remove.cmd": _cmd("Remove"),
        "Play-Translated.cmd": launcher, "README.txt": readme,
        "LICENSE.txt": files("unitytranslator.resources").joinpath(
            "renpy-copy-LICENSE.txt"
        ).read_bytes(),
        "support/renpy-source-NOTICE.txt": files("unitytranslator.resources").joinpath(
            "renpy-source-NOTICE.txt"
        ).read_bytes(),
        "native-manifest.json": (
            json.dumps(evidence, ensure_ascii=False, indent=2) + "\n"
        ).encode(),
        **{"payload/" + name: raw for name, raw in payloads.items()},
    }
    if additive:
        contents["renpy-additive.ps1"] = addon
    pending = repo.paths.output("exports/.pending-renpy-copy-" + identity + ".zip")
    pending.parent.mkdir(parents=True, exist_ok=True)
    with (
        pending.open("xb") as output,
        zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive,
    ):
        for name, raw in sorted(contents.items()):
            archive.writestr(name, raw)
    with zipfile.ZipFile(pending) as archive:
        if archive.testzip() is not None or set(archive.namelist()) != set(contents):
            raise ValueError("Translated-copy ZIP verification failed.")
        if any(archive.read(name) != raw for name, raw in contents.items()):
            raise ValueError("Translated-copy ZIP content changed before publication.")
    if _rows(repo) != rows or _sources(repo) != sources:
        raise ValueError("Native source, approval or draft changed during packaging.")
    if copy_build(repo.paths.game, language, additive=additive) != (executable, build, omitted):
        raise ValueError("Original build files changed during packaging.")
    for relative, digest in native["fingerprints"].items():
        if hash_file(checked_path(repo.paths.game / relative)) != digest:
            raise ValueError("Native input evidence changed during packaging.")
    destination = repo.paths.output("exports/renpy-copy-" + identity + ".zip")
    if destination.exists():
        raise ValueError("Translated-copy ZIP destination exists; no file was replaced.")
    pending.rename(destination)
    return {
        "path": str(destination), "sha256": hash_file(destination), "records": len(selected),
        "copy_files": 0 if additive else len(build),
        "copy_bytes": 0 if additive else sum(entry["bytes"] for entry in build),
        "verified_build_files": len(build),
        "copy_omissions": omitted, "requires_unitytranslator": False,
        "installation_mode": "original-additions" if additive else "new-translated-copy",
        "original_game_modified": False, "adds_files_to_original": additive,
        "native_export": staged,
    }


def export_copy_package(repo: ProjectRepository, language: str) -> dict[str, Any]:
    """Legacy separate-copy API; existing callers and archived installers retain behavior."""
    return _export_package(repo, language, additive=False)


def _approved_count(repo: ProjectRepository) -> tuple[int, bool]:
    row = repo.db.execute(
        "SELECT COUNT(*),EXISTS(SELECT 1 FROM editor_drafts e JOIN text_units t "
        "ON t.unit_id=e.unit_id JOIN source_descriptors s ON s.id=t.logical_source_id "
        "WHERE t.active=1 AND s.active=1 AND s.adapter_id IN ('renpy-templates','renpy-scripts')) "
        "FROM text_units u JOIN work_items w USING(unit_id) "
        "JOIN source_descriptors d ON d.id=u.logical_source_id WHERE u.active=1 "
        "AND d.active=1 AND d.adapter_id IN ('renpy-templates','renpy-scripts') "
        "AND w.status='approved'"
    ).fetchone()
    return int(row[0]), bool(row[1])


def _launch_root(game: Path, executable: Path) -> None:
    refused = launch_root_refusals(game, executable.name)
    if refused:
        raise Diagnostic(
            "The game folder can redirect the Ren'Py launch away from the verified game "
            "files: {p0}", p0=refused[0],
        )


def _snapshot_sources(repo: ProjectRepository) -> list[str]:
    """Game-relative paths the extractor read, from the stored source snapshots."""
    paths: set[str] = set()
    for (raw,) in repo.db.execute(
        "SELECT json_extract(ss.metadata_json,'$.fingerprints') FROM source_descriptors d "
        "JOIN snapshot_sources s ON s.source_id=d.id JOIN source_snapshots ss "
        "ON ss.id=s.snapshot_id WHERE d.active=1 AND d.adapter_id='renpy-scripts' "
        "AND ss.id=(SELECT s2.snapshot_id FROM snapshot_sources s2 JOIN source_snapshots x "
        "ON x.id=s2.snapshot_id WHERE s2.source_id=d.id "
        "ORDER BY x.created_at DESC,x.rowid DESC LIMIT 1)"
    ):
        value = json.loads(raw) if isinstance(raw, str) else None
        if isinstance(value, dict):
            paths.update(key for key in value if isinstance(key, str))
    return sorted(paths)


def install_route(repo: ProjectRepository, language: str) -> dict[str, Any]:
    """Fast preflight: the package format this project and game can use, or a refusal.

    Runs before any native staging or long source re-read. The exact pinned 8.1.2
    build keeps format 3 unchanged; a build matching one runtime family uses format 4.
    """
    language_identifier(language)
    records, drafts = _approved_count(repo)
    if not records:
        raise ValueError("No current approved Ren'Py translations to package.")
    if drafts:
        raise ValueError("Finish or discard native source editor drafts before exporting.")
    game = checked_path(repo.paths.game)
    if engine_evidence(game)["engine"] != "renpy":
        raise ValueError("Translated-copy installation requires unambiguous Ren'Py evidence.")
    version = checked_path(game / "renpy/vc_version.py")
    if version.is_file() and version.stat().st_size <= 8192 and _VERSION.search(
        version.read_bytes()
    ):
        return {"format": 3, "family": None, "evidence_status": None,
                "executable": None, "approvals": records,
                "version_evidence": "8.1.2.23090503", "installation_route": "install"}
    family = match_runtime_family(game)
    adapters = {row[0] for row in repo.db.execute(
        "SELECT DISTINCT d.adapter_id FROM text_units u "
        "JOIN source_descriptors d ON d.id=u.logical_source_id WHERE u.active=1"
    )}
    kinds = {row[0] for row in repo.db.execute(
        "SELECT json_extract(ss.metadata_json,'$.dialect_evidence.evidence_kind') "
        "FROM source_descriptors d JOIN snapshot_sources s ON s.source_id=d.id "
        "JOIN source_snapshots ss ON ss.id=s.snapshot_id WHERE d.active=1 "
        "AND d.adapter_id='renpy-scripts' AND ss.id=(SELECT s2.snapshot_id "
        "FROM snapshot_sources s2 JOIN source_snapshots x ON x.id=s2.snapshot_id "
        "WHERE s2.source_id=d.id ORDER BY x.created_at DESC,x.rowid DESC LIMIT 1)"
    )}
    if adapters != {"renpy-scripts"} or kinds != {"audited_source_contracts"}:
        raise ValueError(
            "Format 4 packages require original-source extraction; template input remains "
            "limited to the pinned 8.1.2 build."
        )
    # The family match chose the executable whose root launcher script it verified.
    executable = checked_path(game / family["executable"])
    _launch_root(game, executable)
    for relative in _snapshot_sources(repo):
        _visible_source(relative)
    return {
        "format": 4, "family": family["id"], "evidence_status": family["evidence_status"],
        "executable": executable.name, "approvals": records,
        "version_evidence": family["version_evidence"],
        "installation_route": "pilot-on-copy" if family["evidence_status"] == "static"
        else "install",
        "runtime_family": family,
    }


def export_install_package(
    repo: ProjectRepository, language: str, progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Default ZIP route: add only reviewed translations and fixed helpers to the game."""
    report = progress or (lambda stage: None)
    report("approvals")
    report("engine")
    route = install_route(repo, language)
    if route["format"] == 3:
        return _export_package(repo, language, additive=True)
    return _export_package_v4(repo, language, route, report)


def _stored_say_features(repo: ProjectRepository) -> bool:
    """Whether the current original-source snapshots recorded verified say features."""
    values = {row[0] for row in repo.db.execute(
        "SELECT json_extract(ss.metadata_json,'$.dialect_evidence.say_features') "
        "FROM source_descriptors d JOIN snapshot_sources s ON s.source_id=d.id "
        "JOIN source_snapshots ss ON ss.id=s.snapshot_id WHERE d.active=1 "
        "AND d.adapter_id='renpy-scripts' AND ss.id=(SELECT s2.snapshot_id "
        "FROM snapshot_sources s2 JOIN source_snapshots x ON x.id=s2.snapshot_id "
        "WHERE s2.source_id=d.id ORDER BY x.created_at DESC,x.rowid DESC LIMIT 1)"
    )}
    return any(value is not None for value in values)


def _cmd_v4(action: str) -> bytes:
    # Format 4 forwards its arguments, for example -GameFolder "..." -ReviewOnly.
    return (
        '@echo off\r\nsetlocal\r\npowershell.exe -NoProfile -ExecutionPolicy Bypass '
        f'-File "%~dp0{INSTALLER}" -Action {action} %*\r\n'
        'if errorlevel 1 pause\r\n'
    ).encode("ascii")


def _engine_files(
    game: Path, family: dict[str, Any], executable: Path, *, selector: bool = False,
    say_features: bool = False,
) -> list[dict[str, Any]]:
    """Engine files bound by bytes: family contracts, dialect contracts, version, launcher.

    With the language selector, its contract files are bound too: files that only the
    selector needs have the role ``language-selector``. With verified say features,
    ``renpy/parameter.py`` (ArgumentInfo.get_code, which runtime lookup uses to
    recompute argument IDs) is bound as a source-dialect file when it exists.
    """
    roles: dict[str, tuple[str, list[str]]] = {}
    for name, contracts in family["contract_files"].items():
        if name != ROOT_LAUNCHER:
            roles[name] = ("runtime-family", list(contracts))
    if selector:
        for name, contracts in family["selector"]["contract_files"].items():
            role, known = roles.get(name, ("language-selector", []))
            roles[name] = (role, sorted({*known, *contracts}))
    for name, contracts in _DIALECT_CONTRACTS.items():
        relative = "renpy/" + name
        if relative not in roles:
            roles[relative] = ("source-dialect", sorted(contracts))
    if say_features and "renpy/parameter.py" not in roles and checked_path(
        game / "renpy/parameter.py"
    ).is_file():
        roles["renpy/parameter.py"] = ("source-dialect", ["ArgumentInfo.get_code"])
    if checked_path(game / "renpy/vc_version.py").is_file():
        roles["renpy/vc_version.py"] = ("version", [])
    roles[executable.stem + ".py"] = (
        "root-launcher", list(family["contract_files"].get(ROOT_LAUNCHER, [])),
    )
    entries = []
    for relative, (role, contracts) in sorted(roles.items()):
        path = checked_path(game / relative)
        if not path.is_file() or path.stat().st_nlink != 1:
            raise Diagnostic(
                "Missing or oversized Ren'Py runtime contract file: {p0}", p0=relative,
            )
        entries.append({"path": relative, "sha256": hash_file(path),
                        "bytes": path.stat().st_size, "role": role, "contracts": contracts})
    return entries


def approval_evidence(native: dict[str, Any]) -> bytes:
    """The frozen approval selection, bound into package.json by size and digest only."""
    return (canonical({
        "format": "unitytranslator-approval-selection", "format_version": 1,
        "language_mapping": native["language_mapping"], "records": native["selection"],
    }) + "\n").encode()


def manifest_v4(
    *, identity: str, language: str, executable: dict[str, Any],
    inputs: list[dict[str, Any]], archives: list[dict[str, Any]],
    family: dict[str, Any], engine: list[dict[str, Any]], overrides: list[dict[str, Any]],
    unscanned: int, payloads: dict[str, bytes], evidence: bytes, records: int, installer: bytes,
    addon: bytes, launcher: bytes, native: dict[str, Any], source_language: str,
    target_language: str, selector: dict[str, Any] | None = None,
    fixed_language: bool = False,
) -> bytes:
    """Serialize a format-4 package.json; approvals stay in their evidence file."""
    package: dict[str, Any] = {
        "format_version": 4, "purpose": "unitytranslator-renpy-additive",
        "package_id": identity, "language": language,
        "metadata_folder": ".unitytranslator/renpy-additive/" + identity,
        "launcher": LAUNCHER, "game_executable": executable["path"],
        "executable": executable, "input_policy": INPUT_POLICY,
        "script_inputs": inputs, "archives": archives,
        "runtime_family": {
            "id": family["id"], "table_version": family["table_version"],
            "evidence_status": family["evidence_status"],
            "version_evidence": family["version_evidence"],
            "contracts_sha256": family["contracts_sha256"],
            "runtime_line": family["runtime_line"], "engine_files": engine,
        },
        "engine_overrides": overrides,
        # Compiled scripts without a text source are bound by hash but cannot be scanned.
        "static_evidence_gaps": {"unscanned_compiled_scripts": unscanned},
        "payloads": [{"path": name, "sha256": sha256(raw).hexdigest(), "bytes": len(raw)}
                     for name, raw in sorted(payloads.items())],
        "approvals": {"file": APPROVALS, "format_version": 1, "records": records,
                      "bytes": len(evidence), "sha256": sha256(evidence).hexdigest()},
        "records": records,
        "installer_sha256": sha256(installer).hexdigest(),
        "addon_sha256": sha256(addon).hexdigest(),
        "launcher_sha256": sha256(launcher).hexdigest(),
        "native_format_version": native["format_version"],
        "syntax_version": native["syntax_version"],
        "source_language": source_language, "target_language": target_language,
        "dialect_evidence": native["dialect_evidence"],
        "source_resolution": native["source_resolution"],
        "save_policy": "Use the game's normal saves; never restore or delete user progress.",
        "runtime_write_scope": "Normal game saves, logs, caches and compiled sidecars may "
        "change when the user launches the game. Installation never overwrites an existing "
        "file.",
    }
    if native.get("format_rules", "renpy-text-v1") != "renpy-text-v1":
        package["format_rules"] = native["format_rules"]
    _self_closing_tags(native, package)
    if family["evidence_status"] == "static":
        package["installation_notice"] = (
            PILOT_NOTICE_FIXED_LANGUAGE if fixed_language else PILOT_NOTICE
        )
    if selector is not None:
        package["language_selector"] = selector
    encoded = (json.dumps(package, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    if len(encoded) > 32 * 1024 * 1024:
        raise ValueError("Translated-copy manifest size limit exceeded.")
    return encoded


_OMITTED_README = {
    "contracts": "its engine code is not verified for this build",
    "conflict": "the game conflicts with it",
    "default_language": "the game sets its own default language",
    "fixed_language": "the game sets a fixed language",
}


def _readme_v4(
    family: dict[str, Any], language: str, omitted: dict[str, str] | None = None,
) -> bytes:
    static = family["evidence_status"] == "static"
    lines = [
        "UnityTranslator Ren'Py additive language patch (format 4)",
        "",
        f"Runtime family: {family['id']} "
        + ("(static engine-source evidence only)." if static else "(recorded runtime evidence)."),
    ]
    if static:
        lines += [
            "Installing this patch is a PILOT. Use it only on a FULL COPY of the game folder",
            "and keep the original game untouched.",
            "",
            "1. Close the game. Copy the whole game folder. Extract this ZIP outside both.",
            "2. Review: Install.cmd -GameFolder \"<copy>\" -ReviewOnly (nothing is written).",
            "3. Install: run Install-Pilot.cmd, select the COPY, review the plan, type PILOT.",
        ]
    else:
        lines += [
            "",
            "1. Close the game. Extract this ZIP outside the game folder.",
            "2. Run Install.cmd, select the game folder, review the plan and type INSTALL.",
        ]
    lines += [
        "4. Run Play-Translated.cmd in the game folder to start the translated language.",
        "",
        "Only approved game/tl/<language>/*.rpy files, fixed helpers (a launcher and, if",
        "listed below, a language selector) and small installer and ownership records",
        "are added. Original files are never replaced or overwritten.",
        "The installer verifies the reviewed game scripts, archives, executable and the",
        "Ren'Py engine files of this runtime family; a changed build is refused.",
        "Play-Translated.cmd repeats these checks before each translated launch.",
        "Source inputs are bound; engine and script bytecode caches are not.",
        "One additive language patch per game folder is supported.",
        "",
    ]
    if omitted is None:
        lines += [
            "Language selector: in game, Alt+L switches between the original, untranslated",
            f"script language and {language}. It does not return to another translation",
            "the game ships or to a language chosen earlier. The fixed file",
            "game/unitytranslator_language_selector.rpy is added for this. Alt+L is based",
            "on engine source only and has not been tested in a running game yet.",
            "Ren'Py remembers the choice, so normal launches use the last selected",
            "language; those launches are not checked. Play-Translated.cmd selects",
            f"{language} again whenever Ren'Py restarts the game (start, return to the",
            "main menu, end of the game), after each load and on replay. There is no",
            "original-language launcher: press Alt+L, then close the game normally.",
            "",
            "To uninstall: press Alt+L to return to the untranslated language, close the game,",
            "run Remove.cmd, review the plan and type REMOVE.",
            "Only unchanged receipt-owned additions are removed. Ren'Py creates compiled .rpyc",
            "files beside the translations and the language selector at launch; they are",
            "not claimed as owned, so removal stops BEFORE deleting anything while they",
            "exist and names them. Remove.cmd -GameFolder \"<game folder>\" -ReviewOnly",
            "prints the removal plan without writing; remove only the files its",
            "unowned_compiled_sidecars lists (including",
            "game/unitytranslator_language_selector.rpyc), then rerun Remove.cmd.",
            "The selector is removed last and stays while modified or unknown files remain",
            "in the language folder, so Alt+L stays available; rerun Remove.cmd after",
            "those files are gone.",
            "If the patch is removed while its language is selected, Ren'Py keeps that",
            "stored choice and shows the original text.",
        ]
    else:
        detail = omitted["detail"].encode("ascii", "backslashreplace").decode("ascii")
        lines += [
            "No Alt+L language selector was added: " + _OMITTED_README[omitted["reason"]],
            f"({detail}).",
            *(["Alt+L could only return to the untranslated script language, not to the",
               "game's default language."] if omitted["reason"] == "default_language" else []),
            *([
                "Ren'Py prefers config.language to the stored choice at every start, load",
                "and return to the main menu, so an Alt+L choice would not last and normal",
                "launches may use the game's language, not the patch. Play-Translated.cmd",
                f"selects {language}. Those launches are not checked.",
            ] if omitted["reason"] == "fixed_language" else [
                "After one translated launch Ren'Py remembers the language, so normal launches",
                "also use the patch until it is removed. Those launches are not checked.",
            ]),
            "",
            "To uninstall: close the game, run Remove.cmd, review the plan and type REMOVE.",
            "Only unchanged receipt-owned additions are removed. Ren'Py creates compiled .rpyc",
            "files beside the translations at launch; they are not claimed as owned, so",
            "removal stops BEFORE deleting translations while they exist and names them.",
            "Remove.cmd -GameFolder \"<game folder>\" -ReviewOnly prints the removal plan",
            "without writing. Review and remove only those sidecars manually, then rerun",
            "Remove.cmd.",
        ]
    lines += [
        "Remove.cmd keeps this package's .unitytranslator metadata folder as an audit",
        "record, so installing again into the same game folder needs a newly exported ZIP.",
        "",
        "Recipients need Windows PowerShell, not Python, a model or UnityTranslator.",
        "Coverage is limited to the reviewed source subset of the matching build.",
    ]
    return ("\n".join(lines) + "\n").encode("ascii")


def _visible_source(relative: str) -> None:
    # The extractor reads dot folders; renpy.loader.walkdir never loads them.
    if any(part.startswith(".") for part in relative.split("/")):
        raise Diagnostic(
            "A Ren'Py source in a hidden folder is not loaded by the engine: {p0}", p0=relative,
        )


def _export_package_v4(
    repo: ProjectRepository, language: str, route: dict[str, Any],
    report: Callable[[str], None],
) -> dict[str, Any]:
    """Format 4: bind verified script inputs, the EXE and runtime-family engine files."""
    game = checked_path(repo.paths.game)
    family = route["runtime_family"]
    # Database refusals of the native export come before any game input is hashed.
    issues: dict[Any, bool] = {}
    preflight(repo, language, issues=issues, inputs=False)
    executable_path = launch_executable(game)
    if executable_path.name != family["executable"]:
        raise ValueError("Ren'Py engine files changed during packaging.")
    report("namespace")
    covered = family["common_spans"]
    selector_family = family["selector"]
    selector_covered: dict[str, list[list[int]]] | None = None
    if selector_family["available"]:
        selector_covered = {name: sorted([*covered.get(name, []), *spans])
                            for name, spans in selector_family["common_spans"].items()}
        selector_covered = {**covered, **selector_covered}

    def take_inventory() -> dict[str, Any]:
        return script_inventory(
            game, language, covered=covered, contract_files=family["contract_files"],
            selector_covered=selector_covered,
            selector_files=selector_family["contract_files"],
        )

    inventory = take_inventory()
    # The language selector is a separate capability: a fixed game language that
    # overrides its choice, unverified selector contracts, a conflicting game script or a
    # game default language that Alt+L cannot return to omit it and the result names the
    # reason. A fixed language comes first because it also changes what normal launches
    # show, which the README and Export page then say.
    omitted: dict[str, str] | None = None
    if inventory["selector_fixed_language"]:
        omitted = {"reason": "fixed_language",
                   "detail": inventory["selector_fixed_language"][0]}
    elif not selector_family["available"]:
        omitted = {"reason": "contracts", "detail": ", ".join(selector_family["failed"])}
    elif inventory["selector_conflicts"]:
        omitted = {"reason": "conflict", "detail": inventory["selector_conflicts"][0]}
    elif inventory["selector_default_language"]:
        omitted = {"reason": "default_language",
                   "detail": inventory["selector_default_language"][0]}
    with_selector = omitted is None
    # The inventory hashed the game inputs; a file the snapshot recorded that changed
    # after extraction refuses here, before the source probe.
    check_inputs(repo, known={
        **{path: entry["sha256"] for path, entry in inventory["inputs"].items()},
        **{entry["path"]: entry["sha256"] for entry in inventory["archives"]
           if "sha256" in entry},
    })
    say_features = _stored_say_features(repo)
    engine = _engine_files(
        game, family, executable_path, selector=with_selector, say_features=say_features,
    )
    engine_paths = {entry["path"]: entry for entry in engine}
    inputs = {path: dict(entry) for path, entry in inventory["inputs"].items()
              if path not in engine_paths}
    archives = {entry["path"]: entry for entry in inventory["archives"]}

    def bound(relative: str, digest: str) -> bool:
        """A source fingerprint is one of the inputs, archives or engine files bound here."""
        return (
            (relative in inputs and inputs[relative]["sha256"] == digest)
            or (relative in archives and archives[relative].get("sha256") == digest)
            or (relative in engine_paths and engine_paths[relative]["sha256"] == digest)
        )

    # The recorded fingerprints are what a successful native export reports, so a file
    # outside the bound inputs refuses before the source probe; it is checked again below.
    if not all(bound(*item) for item in recorded_fingerprints(repo).items()):
        raise ValueError("Game script inputs changed during packaging.")
    report("native")
    staged = export_preflighted(repo, language, issues=issues)
    native_root = checked_path(Path(staged["folder"]))
    native = json.loads(checked_path(Path(staged["manifest"])).read_bytes())
    report("inputs")
    rows, sources = _rows(repo), _sources(repo)
    selected = [{key: row[key] for key in (
        "unit_id", "source_revision", "translation_revision", "version",
    )} for row in rows if row["status"] == "approved"]
    if selected != native["selection"] or any(row["has_draft"] for row in rows):
        raise ValueError("Native approvals or drafts changed before package preparation.")
    if {source.logical_id: source.fingerprint for source in sources} != {
        item["source"]["logical_id"]: item["source"]["fingerprint"]
        for item in native["coverage"]
    }:
        raise ValueError("Native source ownership changed before package preparation.")
    if native.get("input_kind") != "original_source" or native.get(
        "dialect_evidence", {},
    ).get("evidence_kind") != "audited_source_contracts":
        raise ValueError(
            "Format 4 packages require original-source extraction; template input remains "
            "limited to the pinned 8.1.2 build."
        )
    for relative in native["fingerprints"]:
        _visible_source(relative)
    if take_inventory() != inventory:
        raise ValueError("Game script inputs changed during packaging.")
    if match_runtime_family(game) != family or _engine_files(
        game, family, executable_path, selector=with_selector, say_features=say_features,
    ) != engine or (native["dialect_evidence"].get("say_features") is not None) != say_features:
        raise ValueError("Ren'Py engine files changed during packaging.")
    _launch_root(game, executable_path)
    for relative, digest in native["fingerprints"].items():
        if not bound(relative, digest):
            raise ValueError("Game script inputs changed during packaging.")
        if relative in inputs and inputs[relative]["sha256"] == digest:
            inputs[relative]["role"] = "source"
    if not inputs:
        raise ValueError("Game script inputs changed during packaging.")
    executable = {"path": executable_path.name, "sha256": hash_file(executable_path),
                  "bytes": executable_path.stat().st_size}
    identity = uuid4().hex
    metadata = ".unitytranslator/renpy-additive/" + identity
    installer = installer_bytes(INSTALLER)
    addon = installer_bytes(ADDON_V4)
    launcher = (
        '@echo off\r\nsetlocal\r\npowershell.exe -NoProfile -ExecutionPolicy Bypass '
        f'-File "%~dp0{metadata.replace('/', chr(92))}\\{INSTALLER}" -Action Launch\r\n'
        'if errorlevel 1 pause\r\n'
    ).encode("ascii")
    payloads: dict[str, bytes] = {}
    for item in native["coverage"]:
        for output in item.get("files", [item] if "file" in item else []):
            raw = checked_path(native_root / output["file"]).read_bytes()
            if sha256(raw).hexdigest() != output["sha256"] or output["file"] in payloads:
                raise ValueError("Staged native payload changed before packaging.")
            payloads[output["file"]] = raw
    if len(payloads) > MAX_OUTPUT_FILES or sum(map(len, payloads.values())) > MAX_TOTAL_BYTES:
        raise ValueError("Translated-copy payload bounds exceeded.")
    if not payloads:
        raise ValueError("No approved native payloads are available for packaging.")
    evidence = approval_evidence(native)
    selector = selector_manifest(
        language, selector_family["contracts_sha256"],
    ) if with_selector else None
    report("zip")
    encoded = manifest_v4(
        identity=identity, language=language, executable=executable,
        inputs=[inputs[key] for key in sorted(inputs)],
        archives=[archives[key] for key in sorted(archives)], family=family, engine=engine,
        overrides=inventory["overrides"], unscanned=inventory["unscanned_compiled"],
        payloads=payloads, evidence=evidence,
        records=len(selected), installer=installer, addon=addon, launcher=launcher,
        native=native, source_language=repo.source_language,
        target_language=repo.target_language, selector=selector,
        fixed_language=bool(inventory["selector_fixed_language"]),
    )
    staged_evidence = {key: native[key] for key in (
        "format_version", "parser_version", "syntax_version", "format_rules", "source_language",
        "target_language", "language_mapping", "fingerprints", "coverage", "outside_scope",
        "exclusion_counts", "dialect_evidence", "version_evidence", "source_resolution",
    )}
    if "self_closing_custom_tags" in native:
        staged_evidence["self_closing_custom_tags"] = native["self_closing_custom_tags"]
    staged_evidence["approvals"] = {"file": APPROVALS, "records": len(selected),
                                    "sha256": sha256(evidence).hexdigest()}
    contents = {
        "package.json": encoded, INSTALLER: installer, ADDON_V4: addon,
        "Install.cmd": _cmd_v4("Install"), "Remove.cmd": _cmd_v4("Remove"),
        "Play-Translated.cmd": launcher, "README.txt": _readme_v4(family, language, omitted),
        "LICENSE.txt": files("unitytranslator.resources").joinpath(
            "renpy-copy-LICENSE.txt"
        ).read_bytes(),
        "support/renpy-source-NOTICE.txt": files("unitytranslator.resources").joinpath(
            "renpy-source-NOTICE.txt"
        ).read_bytes(),
        "native-manifest.json": (
            json.dumps(staged_evidence, ensure_ascii=False, indent=2) + "\n"
        ).encode(),
        APPROVALS: evidence,
        **{"payload/" + name: raw for name, raw in payloads.items()},
    }
    if with_selector:
        contents[SELECTOR_ZIP_FILE] = selector_bytes(language)
    if family["evidence_status"] == "static":
        contents["Install-Pilot.cmd"] = (
            '@echo off\r\nsetlocal\r\npowershell.exe -NoProfile -ExecutionPolicy Bypass '
            f'-File "%~dp0{INSTALLER}" -Action Install -Pilot %*\r\n'
            'if errorlevel 1 pause\r\n'
        ).encode("ascii")
    pending = repo.paths.output("exports/.pending-renpy-copy-" + identity + ".zip")
    pending.parent.mkdir(parents=True, exist_ok=True)
    with (
        pending.open("xb") as output,
        zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive,
    ):
        for name, raw in sorted(contents.items()):
            archive.writestr(name, raw)
    report("verify")
    with zipfile.ZipFile(pending) as archive:
        if archive.testzip() is not None or set(archive.namelist()) != set(contents):
            raise ValueError("Translated-copy ZIP verification failed.")
        if any(archive.read(name) != raw for name, raw in contents.items()):
            raise ValueError("Translated-copy ZIP content changed before publication.")
    if _rows(repo) != rows or _sources(repo) != sources:
        raise ValueError("Native source, approval or draft changed during packaging.")
    if take_inventory() != inventory:
        raise ValueError("Game script inputs changed during packaging.")
    if match_runtime_family(game) != family or _engine_files(
        game, family, executable_path, selector=with_selector, say_features=say_features,
    ) != engine or hash_file(executable_path) != executable["sha256"]:
        raise ValueError("Ren'Py engine files changed during packaging.")
    _launch_root(game, executable_path)
    destination = repo.paths.output("exports/renpy-copy-" + identity + ".zip")
    if destination.exists():
        raise ValueError("Translated-copy ZIP destination exists; no file was replaced.")
    pending.rename(destination)
    counts = {"scripts": sum(e["role"] != "compiled_only" for e in inputs.values()),
              "compiled_only": sum(e["role"] == "compiled_only" for e in inputs.values()),
              "archives": len(archives), "engine_files": len(engine),
              "unscanned_compiled_scripts": inventory["unscanned_compiled"]}
    return {
        "path": str(destination), "sha256": hash_file(destination), "records": len(selected),
        "package_format": 4, "runtime_family": family["id"],
        "runtime_family_status": family["evidence_status"],
        "installation_route": route["installation_route"],
        "verified_inputs": counts, "payloads": len(payloads),
        "payload_bytes": sum(map(len, payloads.values())),
        "approvals_sha256": sha256(evidence).hexdigest(),
        "engine_overrides": len(inventory["overrides"]),
        "language_selector": {
            "path": SELECTOR_PATH, "key": SELECTOR_KEY_LABEL, "language": language,
            "contracts_sha256": selector_family["contracts_sha256"],
        } if with_selector else None,
        "language_selector_omitted": omitted,
        "copy_files": 0, "copy_bytes": 0,
        "verified_build_files": len(inputs) + len(archives) + len(engine) + 1,
        "copy_omissions": {}, "requires_unitytranslator": False,
        "installation_mode": "original-additions",
        "original_game_modified": False, "adds_files_to_original": True,
        "native_export": staged,
    }
