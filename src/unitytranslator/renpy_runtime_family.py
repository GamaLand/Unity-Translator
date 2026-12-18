"""Ren'Py runtime family evidence: static digests of the engine's delivery code paths.

Engine sources are read as text and parsed with ``ast`` only; nothing is imported or
executed. A family is a versioned, validated data record (resources) naming the engine
functions an additive language patch depends on: translation file discovery and
registration for ``game/tl/<language>``, language selection from ``RENPY_LANGUAGE``,
``change_language``/``Language``, translate-block execution identity, string
application and the compiled-sidecar format. A build matches a family only when every
contract digest matches; the version string is evidence, never authority.

Each family also lists ``selector_contracts``, a second capability gate for the fixed
language selector (keysym dispatch, the interaction underlay, hidden init execution and
the stored language preference). They never decide the family; when one differs the
package is exported without the selector and names the differing contract.
"""

import ast
import json
import os
import re
from collections.abc import Iterable
from hashlib import sha256
from importlib.resources import files
from pathlib import Path
from typing import Any

from unitytranslator.diagnostics import Diagnostic
from unitytranslator.filesystem import checked_path
from unitytranslator.renpy_dialects import without_docs
from unitytranslator.renpy_script_inputs import launch_executable

TABLE = "renpy-runtime-families-v2.json"
TABLE_VERSION = 2
TABLE_FORMAT = "unitytranslator-renpy-runtime-families"
NORMALIZATION = {
    "python": "python-ast-v1",
    "python-module-globals": "python-module-globals-v1",
    "rpy-python-block": "rpy-python-block-v1",
    "rpy-file": "rpy-file-v1",
}
# Logical contract file for the game's root launcher script ``<executable stem>.py``. Its
# distributor-customizable functions (``path_to_gamedir``, ``path_to_common``,
# ``predefined_searchpath``, ...) choose the game folder and the engine search path.
ROOT_LAUNCHER = "root-launcher.py"
MAX_FILE_BYTES = 512 * 1024
MAX_AST_NODES = 100000
MAX_VERSION_BYTES = 8192
_FAMILY_ID = re.compile(r"renpy-[0-9]+\.[0-9]+-tl-v[0-9]+")
_FILE = re.compile(r"renpy/[a-z0-9_]+(?:/[a-z0-9_]+)*\.(?:py|rpy)")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")
_DIGEST = re.compile(r"[0-9a-f]{64}")
# Python 2 builds (the 7.x line) write ``version = u'...'``; both forms are evidence.
_VERSION = re.compile(rb"(?m)^version = u?['\"]([0-9]+(?:\.[0-9]+){2,3})['\"]\r?$")
_HEADER = re.compile(
    r"(?:init(?: +[-+]?[0-9]+)? +)?python(?: +(?:early|hide|in +[A-Za-z_][A-Za-z0-9_.]*))* *: *"
)
_KIND_SUFFIX = {
    "python": ".py", "python-module-globals": ".py",
    "rpy-python-block": ".rpy", "rpy-file": ".rpy",
}
_FIXED_NAME = {"python-module-globals": "module", "rpy-file": "file"}
_DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _read(path: Path) -> bytes:
    path = checked_path(path)
    if not path.is_file():
        raise FileNotFoundError("Missing or oversized Ren'Py runtime contract file: {p0}")
    with path.open("rb") as stream:
        raw = stream.read(MAX_FILE_BYTES + 1)
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError("Missing or oversized Ren'Py runtime contract file: {p0}")
    return raw


def _tree(text: str) -> ast.Module:
    tree = ast.parse(text)
    if sum(1 for _ in ast.walk(tree)) > MAX_AST_NODES:
        raise ValueError("Ren'Py source contract AST limit exceeded.")
    without_docs(tree)
    return tree


def _dump(node: ast.AST) -> str:
    return sha256(ast.dump(node, include_attributes=False).encode()).hexdigest()


def _direct(body: list[ast.stmt], name: str) -> list[ast.stmt]:
    return [node for node in body if isinstance(node, _DEFINITIONS) and node.name == name]


def _rebound(tree: ast.Module, qualified: str) -> bool:
    """True when anything other than the one direct definition binds the contract name.

    Module-level rebinding, imports, ``global`` statements and conditional or nested
    module-scope definitions would change which code runs while the direct definition
    keeps its digest, so they make the contract unverified.
    """
    parts = qualified.split(".")
    top, owner_method = parts[0], parts[1] if len(parts) == 2 else None
    count = 0

    def scope_walk(nodes: Iterable[ast.AST]) -> Iterable[ast.AST]:
        # Statements that bind at module scope: skip function and class bodies.
        for node in nodes:
            yield node
            if not isinstance(node, _DEFINITIONS):
                yield from scope_walk(ast.iter_child_nodes(node))

    for node in ast.walk(tree):
        if isinstance(node, ast.Global | ast.Nonlocal) and top in node.names:
            return True
        if isinstance(node, ast.Import | ast.ImportFrom) and any(
            (alias.asname or alias.name.split(".")[0]) == top for alias in node.names
        ):
            return True
        targets: list[ast.expr] = []
        if isinstance(node, ast.Assign):
            targets = list(node.targets)
        elif isinstance(node, ast.AnnAssign | ast.AugAssign):
            targets = [node.target]
        elif isinstance(node, ast.Delete):
            targets = list(node.targets)
        for target in targets:
            for item in ast.walk(target):
                if (
                    isinstance(item, ast.Attribute) and isinstance(item.value, ast.Name)
                    and item.value.id == top and owner_method is not None
                    and item.attr == owner_method
                ):
                    return True
    for node in scope_walk(tree.body):
        if isinstance(node, _DEFINITIONS) and node.name == top:
            count += 1
        targets = []
        if isinstance(node, ast.Assign):
            targets = list(node.targets)
        elif isinstance(node, ast.AnnAssign | ast.AugAssign):
            targets = [node.target]
        elif isinstance(node, ast.For | ast.AsyncFor):
            targets = [node.target]
        elif isinstance(node, ast.With | ast.AsyncWith):
            targets = [item.optional_vars for item in node.items if item.optional_vars]
        elif isinstance(node, ast.NamedExpr):
            targets = [node.target]
        for target in targets:
            if any(isinstance(item, ast.Name) and item.id == top for item in ast.walk(target)):
                return True
    if count != 1:
        return True
    if owner_method is not None:
        owner = _direct(tree.body, top)
        if len(owner) == 1 and isinstance(owner[0], ast.ClassDef):
            members = 0
            for node in scope_walk(owner[0].body):
                if isinstance(node, _DEFINITIONS) and node.name == owner_method:
                    members += 1
                targets = []
                if isinstance(node, ast.Assign):
                    targets = list(node.targets)
                elif isinstance(node, ast.AnnAssign | ast.AugAssign):
                    targets = [node.target]
                if any(isinstance(item, ast.Name) and item.id == owner_method
                       for target in targets for item in ast.walk(target)):
                    return True
            return members != 1
    return False


def python_digest(tree: ast.Module, qualified: str) -> str | None:
    """python-ast-v1: one direct declaration per level, no other binding of the name."""
    node: ast.Module | ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef = tree
    for part in qualified.split("."):
        matches = _direct(node.body, part)
        if len(matches) != 1:
            return None
        found = matches[0]
        assert isinstance(found, _DEFINITIONS)
        node = found
    if _rebound(tree, qualified):
        return None
    return _dump(node)


def module_globals_digest(tree: ast.Module) -> str:
    """python-module-globals-v1: every module statement except function/class bodies."""
    return _dump(ast.Module(
        body=[node for node in tree.body if not isinstance(node, _DEFINITIONS)],
        type_ignores=[],
    ))


def _lines(raw: bytes) -> list[str]:
    text = raw.decode("utf-8-sig")
    return [line[:-1] if line.endswith("\r") else line for line in text.split("\n")]


def rpy_python_blocks(raw: bytes) -> list[ast.Module]:
    """rpy-python-block-v1: column-0 ``init ... python`` blocks parsed as modules."""
    return [block for _, block in _offset_blocks(raw)]


def rpy_contract_spans(raw: bytes, names: Iterable[str]) -> list[tuple[int, int]]:
    """1-based file line spans of the named direct definitions in column-0 python blocks.

    Lines inside a span are covered by that contract's digest; the language-delivery
    override scan of ``renpy/common`` accepts its patterns only there.
    """
    wanted = set(names)
    spans = []
    for offset, block in _offset_blocks(raw):
        for node in block.body:
            if isinstance(node, _DEFINITIONS) and node.name in wanted:
                first = min([node.lineno, *(d.lineno for d in node.decorator_list)])
                spans.append((offset + first, offset + (node.end_lineno or node.lineno)))
    return spans


def _offset_blocks(raw: bytes) -> list[tuple[int, ast.Module]]:
    lines = _lines(raw)
    blocks = []
    index = 0
    while index < len(lines):
        if not _HEADER.fullmatch(lines[index]):
            index += 1
            continue
        index += 1
        offset = index
        body = []
        while index < len(lines) and (not lines[index].strip() or lines[index][:1] in " \t"):
            line = lines[index]
            if "\t" in line[:len(line) - len(line.lstrip())]:
                raise ValueError("Tab indentation in a Ren'Py python block.")
            body.append(lines[index])
            index += 1
        content = [line for line in body if line.strip()]
        indent = min((len(line) - len(line.lstrip(" ")) for line in content), default=0)
        text = "\n".join(line[indent:] if line.strip() else "" for line in body) + "\n"
        blocks.append((offset, _tree(text)))
    return blocks


def rpy_block_digest(blocks: list[ast.Module], name: str) -> str | None:
    found = [node for block in blocks for node in _direct(block.body, name)]
    return _dump(found[0]) if len(found) == 1 else None


def rpy_file_digest(raw: bytes) -> str:
    """rpy-file-v1: whole-file text without comment-only lines, blank lines or trailing space.

    It covers label-level Ren'Py script (for example the startup labels that re-apply
    the selected language), which no Python block digest describes.
    """
    kept = [line.rstrip() for line in _lines(raw)]
    kept = [line for line in kept if line.strip() and not line.lstrip().startswith("#")]
    return sha256(("\n".join(kept) + "\n").encode()).hexdigest()


_DEFINES = re.compile(
    rb"(?m)^[ \t]*(?:(?:def|class)[ \t]+([A-Za-z_][A-Za-z0-9_]*)\b"
    rb"|([A-Za-z_][A-Za-z0-9_]*)[ \t]*(?::[^=\n]*)?=(?!=))"
)


def common_definitions(game: Path, names: set[str]) -> dict[str, int]:
    """Count textual store bindings of the given names across renpy/common scripts.

    Store functions and classes defined, or names assigned, in any later init block
    replace the engine contract at runtime, so each must be bound exactly once in
    renpy/common.
    """
    counts = dict.fromkeys(names, 0)
    common = checked_path(game / "renpy/common")
    pending = [common] if common.is_dir() else []
    seen = 0
    while pending:
        directory = pending.pop()
        for child in sorted(directory.iterdir()):
            seen += 1
            if seen > 20000:
                raise ValueError("Ren'Py common folder entry limit exceeded.")
            if child.name.startswith("."):
                continue
            child = checked_path(child)
            if child.is_dir():
                pending.append(child)
            elif child.name.lower().endswith((".rpy", ".rpym")):
                try:
                    raw = _read(child)
                except (OSError, ValueError) as exc:
                    raise Diagnostic(
                        "Missing or oversized Ren'Py runtime contract file: {p0}",
                        p0=child.relative_to(game).as_posix(),
                    ) from exc
                for match in _DEFINES.finditer(raw):
                    name = (match[1] or match[2]).decode()
                    if name in counts:
                        counts[name] += 1
    return counts


def load_family_table(raw: bytes | None = None) -> dict[str, Any]:
    """Validate the bundled data-only family table; any violation refuses."""
    if raw is None:
        raw = files("unitytranslator.resources").joinpath(TABLE).read_bytes()
    try:
        table = json.loads(raw)
        _validate(table)
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        raise ValueError("Unknown or invalid Ren'Py runtime family table.") from exc
    return table  # type: ignore[no-any-return]


def _require(condition: bool) -> None:
    if not condition:
        raise ValueError("Unknown or invalid Ren'Py runtime family table.")


def _text(value: Any, limit: int = 1024) -> bool:
    return isinstance(value, str) and 0 < len(value) <= limit


def _contract_keys(contracts: Any, limit: int, keys: set[tuple[str, str, str]]) -> None:
    """Validate one contract list; keys must be unique across the family's lists."""
    _require(isinstance(contracts, list) and 1 <= len(contracts) <= limit)
    for contract in contracts:
        _require(isinstance(contract, dict) and set(contract) - {"note"} == {
            "file", "kind", "name", "sha256",
        })
        _require(isinstance(contract["file"], str)
                 and (_FILE.fullmatch(contract["file"]) is not None
                      or contract["file"] == ROOT_LAUNCHER)
                 and ".." not in contract["file"])
        _require(contract["kind"] in NORMALIZATION
                 and contract["file"].endswith(_KIND_SUFFIX[contract["kind"]]))
        _require(isinstance(contract["name"], str)
                 and _NAME.fullmatch(contract["name"]) is not None
                 and contract["name"] == _FIXED_NAME.get(contract["kind"], contract["name"]))
        _require(isinstance(contract["sha256"], str)
                 and _DIGEST.fullmatch(contract["sha256"]) is not None)
        _require("note" not in contract or _text(contract["note"], 300))
        key = (contract["file"], contract["kind"], contract["name"])
        _require(key not in keys)
        keys.add(key)


def _validate(table: Any) -> None:
    _require(isinstance(table, dict) and set(table) == {
        "format", "format_version", "normalization", "families",
    })
    _require(table["format"] == TABLE_FORMAT and type(table["format_version"]) is int
             and table["format_version"] == TABLE_VERSION
             and table["normalization"] == NORMALIZATION)
    families = table["families"]
    _require(isinstance(families, list) and 1 <= len(families) <= 64)
    ids: set[str] = set()
    sets: list[frozenset[tuple[str, str, str, str]]] = []
    for family in families:
        _require(isinstance(family, dict) and set(family) == {
            "id", "evidence_status", "contracts", "selector_contracts", "provenance",
            "runtime_evidence",
        })
        _require(isinstance(family["id"], str) and _FAMILY_ID.fullmatch(family["id"]) is not None
                 and family["id"] not in ids)
        ids.add(family["id"])
        _require(family["evidence_status"] in ("static", "runtime"))
        contracts = family["contracts"]
        keys: set[tuple[str, str, str]] = set()
        _contract_keys(contracts, 128, keys)
        # The selector's contracts are a separate gate; they never decide the family.
        _contract_keys(family["selector_contracts"], 64, keys)
        current = frozenset(
            (c["file"], c["kind"], c["name"], c["sha256"]) for c in contracts
        )
        _require(all(not (current <= other or other <= current) for other in sets))
        sets.append(current)
        provenance = family["provenance"]
        _require(isinstance(provenance, list) and 1 <= len(provenance) <= 16)
        agreeing = 0
        for entry in provenance:
            _require(isinstance(entry, dict) and {"kind", "version_evidence", "agrees"}
                     <= set(entry) <= {"kind", "version_evidence", "agrees", "official_flag",
                                       "differs", "file_sha256", "note"})
            _require(entry["kind"] in ("bundled-engine-source", "official-sdk")
                     and _text(entry["version_evidence"], 64) and type(entry["agrees"]) is bool)
            _require("official_flag" not in entry or type(entry["official_flag"]) is bool)
            _require("note" not in entry or _text(entry["note"], 600))
            if entry["agrees"]:
                agreeing += 1
                hashes = entry.get("file_sha256")
                _require(isinstance(hashes, dict)
                         and set(hashes) == {c["file"] for c in [
                             *contracts, *family["selector_contracts"]]}
                         and all(isinstance(v, str) and _DIGEST.fullmatch(v) is not None
                                 for v in hashes.values())
                         and "differs" not in entry)
            else:
                differs = entry.get("differs")
                _require(isinstance(differs, list) and 1 <= len(differs) <= 192
                         and all(_text(item, 256) for item in differs)
                         and "file_sha256" not in entry)
        _require(agreeing == 1)
        evidence = family["runtime_evidence"]
        _require(isinstance(evidence, list) and len(evidence) <= 64)
        for entry in evidence:
            _require(isinstance(entry, dict) and set(entry) == {
                "build_sha256", "date", "observation", "record",
            })
            _require(isinstance(entry["build_sha256"], str)
                     and _DIGEST.fullmatch(entry["build_sha256"]) is not None
                     and isinstance(entry["date"], str)
                     and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", entry["date"]) is not None
                     and _text(entry["observation"], 2000) and _text(entry["record"], 128))
        _require(family["evidence_status"] == "static" or bool(evidence))


def contracts_digest(contracts: list[dict[str, Any]]) -> str:
    """Canonical digest of a family's contract list, recorded in each package."""
    rows = sorted([c["file"], c["kind"], c["name"], c["sha256"]] for c in contracts)
    return sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


def engine_digests(
    game: Path, contracts: Iterable[tuple[str, str, str]], *, launcher: Path | None = None,
) -> dict[tuple[str, str, str], str | None]:
    """Digest each (file, kind, name); a missing or unverifiable declaration is None.

    ``launcher`` is the root launcher script that the logical ``root-launcher.py``
    contracts describe; without it those contracts are unverified.
    """
    result: dict[tuple[str, str, str], str | None] = {}
    trees: dict[str, Any] = {}
    for key in sorted(set(contracts)):
        file, kind, name = key
        if file not in trees:
            path = launcher if file == ROOT_LAUNCHER else game / file
            try:
                if path is None:
                    raise FileNotFoundError(
                        "Missing or oversized Ren'Py runtime contract file: {p0}"
                    )
                raw = _read(path)
            except FileNotFoundError:
                trees[file] = None
            except ValueError as exc:
                raise Diagnostic(
                    "Missing or oversized Ren'Py runtime contract file: {p0}", p0=file
                ) from exc
            else:
                try:
                    trees[file] = (raw, _tree(raw.decode("utf-8-sig")) if file.endswith(".py")
                                   else rpy_python_blocks(raw))
                except (SyntaxError, UnicodeError, ValueError, RecursionError):
                    trees[file] = (raw, None)
        loaded = trees[file]
        if loaded is None:
            result[key] = None
            continue
        raw, parsed = loaded
        if kind == "rpy-file":
            try:
                result[key] = rpy_file_digest(raw)
            except UnicodeError:
                result[key] = None
        elif parsed is None:
            result[key] = None
        elif kind == "python":
            result[key] = python_digest(parsed, name)
        elif kind == "python-module-globals":
            result[key] = module_globals_digest(parsed)
        else:
            result[key] = rpy_block_digest(parsed, name)
    return result


def version_evidence(game: Path) -> str | None:
    """renpy/vc_version.py as evidence only; it never selects or excludes a family."""
    path = checked_path(game / "renpy/vc_version.py")
    if not path.is_file():
        return None
    with path.open("rb") as stream:
        raw = stream.read(MAX_VERSION_BYTES + 1)
    match = _VERSION.search(raw) if len(raw) <= MAX_VERSION_BYTES else None
    return match[1].decode("ascii") if match else None


_RUNTIME_PREFIXES = ("py2-", "python2", "windows-", "linux-", "mac-", "darwin-")


def runtime_line(game: Path) -> str:
    """The interpreter line of the root launch: only a Python 3 layout matches a family.

    Ren'Py 7.x (Python 2) and 8.x ship the same engine source, so engine digests cannot
    tell the twins apart; the bundled runtime folders under ``lib`` can. The Windows
    executable runs from ``lib/py3-windows-*``; any Python 2 or unprefixed (pre-7.5)
    runtime folder refuses. The recipient applies the same rule.
    """
    lib = checked_path(game / "lib")
    names = sorted(name.lower() for name in os.listdir(lib)) if lib.is_dir() else []
    foreign = [name for name in names if name.startswith(_RUNTIME_PREFIXES)]
    if foreign or not any(name.startswith("py3-windows-") for name in names):
        raise Diagnostic(
            "Unverified Ren'Py runtime line: {p0}",
            p0="lib/" + (foreign[0] if foreign else "py3-windows-*"),
        )
    return "python3"


def common_spans(game: Path, contracts: Iterable[dict[str, Any]]) -> dict[str, list[list[int]]]:
    """Line spans of ``renpy/common`` files that a verified contract digest covers."""
    names: dict[str, set[str]] = {}
    whole: set[str] = set()
    for contract in contracts:
        if not contract["file"].startswith("renpy/common/"):
            continue
        if contract["kind"] == "rpy-file":
            whole.add(contract["file"])
        elif contract["kind"] == "rpy-python-block":
            names.setdefault(contract["file"], set()).add(contract["name"])
    result: dict[str, list[list[int]]] = {}
    for file in sorted(whole | set(names)):
        try:
            raw = _read(game / file)
            spans = ([(1, len(_lines(raw)))] if file in whole
                     else rpy_contract_spans(raw, names[file]))
        except (OSError, SyntaxError, UnicodeError, ValueError, RecursionError) as exc:
            raise Diagnostic(
                "Missing or oversized Ren'Py runtime contract file: {p0}", p0=file,
            ) from exc
        result[file] = sorted([start, end] for start, end in spans)
    return result


def match_runtime_family(game: Path, table: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return the one family whose every contract digest matches the build's engine.

    The root launcher script of the game's launch executable is part of the evidence:
    it decides the game folder and the search path before any engine code runs.
    """
    table = load_family_table() if table is None else table
    game = checked_path(game)
    line = runtime_line(game)
    executable = launch_executable(game)
    launcher = checked_path(game / (executable.stem + ".py"))
    every = [c for f in table["families"] for c in [*f["contracts"], *f["selector_contracts"]]]
    keys = {(c["file"], c["kind"], c["name"]) for c in every}
    actual = engine_digests(game, keys, launcher=launcher)
    store_names = {c["name"] for c in every if c["kind"] == "rpy-python-block"}
    duplicated = {name for name, count in common_definitions(game, store_names).items()
                  if count != 1}

    def differing(contracts: list[dict[str, Any]]) -> list[str]:
        return [
            c["file"] + ":" + c["name"] for c in contracts
            if actual[(c["file"], c["kind"], c["name"])] != c["sha256"]
            or (c["kind"] == "rpy-python-block" and c["name"] in duplicated)
        ]

    matches, scored = [], []
    for family in table["families"]:
        failed = differing(family["contracts"])
        if failed:
            scored.append((len(family["contracts"]) - len(failed), family["id"], failed))
        else:
            matches.append(family)
    if len(matches) > 1:
        raise ValueError("Ambiguous Ren'Py runtime family evidence.")
    if not matches:
        scored.sort(key=lambda item: (-item[0], item[1]))
        failed = scored[0][2] if scored else ["renpy"]
        raise Diagnostic("Unverified Ren'Py runtime behavior: {p0}", p0=", ".join(failed[:5]))
    family = matches[0]
    contract_files: dict[str, list[str]] = {}
    for contract in family["contracts"]:
        contract_files.setdefault(contract["file"], []).append(contract["name"])
    selector_contracts = family["selector_contracts"]
    selector_failed = differing(selector_contracts)
    selector_files: dict[str, list[str]] = {}
    for contract in selector_contracts:
        selector_files.setdefault(contract["file"], []).append(contract["name"])
    return {
        "id": family["id"], "evidence_status": family["evidence_status"],
        "table_version": table["format_version"],
        "contracts_sha256": contracts_digest(family["contracts"]),
        "contract_files": {name: sorted(values) for name, values in contract_files.items()},
        "version_evidence": version_evidence(game),
        "runtime_line": line,
        "executable": executable.name,
        "common_spans": common_spans(game, family["contracts"]),
        "selector": {
            "available": not selector_failed, "failed": selector_failed[:5],
            "contracts_sha256": contracts_digest(selector_contracts),
            "contract_files": {name: sorted(values) for name, values in selector_files.items()},
            "common_spans": {} if selector_failed else common_spans(game, selector_contracts),
        },
    }
