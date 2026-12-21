"""Format-4 Ren'Py packages: runtime family gate, script inputs and the v4 recipient.

Synthetic only. Stub engine files raise on import and are parsed as text; no game, Ren'Py
launcher or engine code runs. PowerShell checks run on Windows and are skipped elsewhere.
"""

import json
import os
import shutil
import subprocess
import sys
import zipfile
from hashlib import sha256
from pathlib import Path

import pytest
from test_renpy_archive import archive
from test_renpy_scripts import approve, fixture

from unitytranslator import renpy_dialects, renpy_runtime_family
from unitytranslator.diagnostics import Diagnostic
from unitytranslator.discovery import extract_to_project
from unitytranslator.editor_drafts import EditorDraftStore
from unitytranslator.filesystem import hash_file
from unitytranslator.recipient_scripts import installer_bytes
from unitytranslator.renpy_package import (
    ADDON_V4,
    _stored_say_features,
    approval_evidence,
    export_install_package,
    install_route,
    manifest_v4,
)
from unitytranslator.renpy_runtime_family import (
    ROOT_LAUNCHER,
    contracts_digest,
    engine_digests,
    load_family_table,
    match_runtime_family,
    python_digest,
    rpy_file_digest,
    rpy_python_blocks,
)
from unitytranslator.renpy_say import SAY_FEATURES, SYNTAX_V4
from unitytranslator.renpy_script_inputs import script_inventory, walk
from unitytranslator.repository import ProjectRepository, canonical
from unitytranslator.workers import renpy_script_probe
from unitytranslator.workers.renpy_script_probe import digest_summary, probe

ADDON = Path(__file__).parents[1] / "src/unitytranslator/resources" / ADDON_V4
NEVER = '        raise RuntimeError("NEVER EXECUTE")\n'
RPY_STUBS = {
    "renpy/common/00start.rpy": (
        "# Synthetic stand-in; parsed as text only.\n"
        "init -1600 python:\n    def _init_language():\n" + NEVER + "\n"
        "label _start:\n    $ _init_language()\n    return\n"
    ),
    "renpy/common/00action_other.rpy": (
        "init -1500 python:\n    class Language(object):\n        def __call__(self):\n"
        + "    " + NEVER
    ),
    "renpy/common/00compat.rpy": (
        "init -1100 python:\n    def _set_script_version(version):\n" + NEVER
    ),
    "renpy/common/00keymap.rpy": "init -1100 python:\n    config.underlay = [ ]\n",
}


def python_stub(names: list[str]) -> str:
    classes: dict[str, list[str]] = {}
    functions = []
    for qualified in names:
        if "." in qualified:
            owner, method = qualified.split(".")
            classes.setdefault(owner, []).append(f"    def {method}(self):\n" + NEVER)
        elif qualified[0].isupper():
            classes.setdefault(qualified, [])
        else:
            functions.append(f"def {qualified}():\n" + NEVER[4:])
    source = 'raise RuntimeError("DO NOT IMPORT THIS FILE")\n' + "".join(functions)
    for owner, methods in classes.items():
        source += f"class {owner}:\n" + ("".join(methods) or "    kind = 'stub'\n")
    return source


def stub_engine(game: Path) -> dict:
    """Write stub engine files and return a validated one-family table for them.

    The root launcher contracts describe ``Synthetic.py`` beside ``Synthetic.exe``.
    """
    family = load_family_table()["families"][0]
    real, selector = family["contracts"], family["selector_contracts"]
    names: dict[str, list[str]] = {}
    for contract in [*real, *selector]:
        if contract["kind"] == "python":
            names.setdefault(contract["file"], []).append(contract["name"])
        elif contract["kind"] == "python-module-globals":
            names.setdefault(contract["file"], [])
    for name, qualified in renpy_dialects._CONTRACTS.items():
        names.setdefault("renpy/" + name, []).extend(
            q for q in qualified if q not in names.get("renpy/" + name, [])
        )
    launcher = game / "Synthetic.py"
    for relative, qualified in names.items():
        path = launcher if relative == ROOT_LAUNCHER else game / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(python_stub(qualified), encoding="utf-8")
    (game / "Synthetic.exe").write_bytes(b"Synthetic EXE stand-in; never executed")
    for relative, text in RPY_STUBS.items():
        path = game / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (game / "renpy/vc_version.py").write_text(
        "version = '8.3.6.25022803'\nofficial = True\n", encoding="utf-8",
    )
    (game / "lib/py3-windows-x86_64").mkdir(parents=True, exist_ok=True)
    keys = [(c["file"], c["kind"], c["name"]) for c in real]
    selector_keys = [(c["file"], c["kind"], c["name"]) for c in selector]
    digests = engine_digests(game, keys + selector_keys, launcher=launcher)
    assert None not in digests.values()
    contracts = [{"file": f, "kind": k, "name": n, "sha256": digests[(f, k, n)]}
                 for f, k, n in keys]
    selector_contracts = [{"file": f, "kind": k, "name": n, "sha256": digests[(f, k, n)]}
                          for f, k, n in selector_keys]
    table = {
        "format": "unitytranslator-renpy-runtime-families", "format_version": 2,
        "normalization": renpy_runtime_family.NORMALIZATION,
        "families": [{
            "id": "renpy-8.3-tl-v1", "evidence_status": "static", "contracts": contracts,
            "selector_contracts": selector_contracts,
            "provenance": [{"kind": "official-sdk", "version_evidence": "synthetic",
                            "agrees": True, "file_sha256": {
                                f: hash_file(launcher if f == ROOT_LAUNCHER else game / f)
                                for f in {c["file"] for c in contracts + selector_contracts}
                            }}],
            "runtime_evidence": [],
        }],
    }
    return load_family_table(json.dumps(table).encode())


@pytest.fixture
def stub_world(monkeypatch):
    """Synthetic engines replace the audited contracts in process (worker included)."""
    tables = {}

    def evidence(game, version_raw, **kwargs):
        return {"family": "renpy-symbolic-source-v1",
                "evidence_kind": "audited_source_contracts",
                "fingerprints": {"renpy/" + name: hash_file(game / "renpy" / name)
                                 for name in renpy_dialects._CONTRACTS},
                "contracts": {}, "reserved_attributes": [], "python_source": None}

    def worker(command, **kwargs):
        # The worker's own fixed flag parsing, run in process with the stubbed evidence.
        (game, relative, language), options, _ = renpy_script_probe.worker_arguments(
            list(command[3:]),
        )
        return digest_summary(probe(Path(game), relative, language, **options))

    monkeypatch.setattr(renpy_script_probe, "inspect_source_dialect", evidence)
    monkeypatch.setattr("unitytranslator.worker_process.run_json_worker", worker)
    monkeypatch.setattr(
        renpy_runtime_family, "load_family_table",
        lambda raw=None: tables["current"],
    )
    return tables


def v4_game(tmp_path, tables, *, private=True, extra=""):
    paths, _ = fixture(tmp_path)
    game = paths.game
    tables["current"] = stub_engine(game)
    (game / "game/extra.rpy").write_text('label extra:\n    "Second file."\n' + extra,
                                         encoding="utf-8")
    if private:
        for relative in (".git/config", ".aider.conf.yml", "game/mods/m/.git/config",
                         "game/.hidden/notes.txt", "game/saves/1-1.save", "log.txt"):
            path = game / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"PRIVATE DATA; NEVER LISTED OR HASHED")
    extract_to_project(paths, "game/script.rpy")
    with ProjectRepository(paths) as repo:
        approve(repo, "Display", "Ekran")
        approve(repo, "Narration.", "Anlat\u0131m.")
    return paths


@pytest.fixture
def world(tmp_path, stub_world):
    return v4_game(tmp_path, stub_world)


def originals(game: Path) -> dict[str, str]:
    return {p.relative_to(game).as_posix(): hash_file(p) for p in game.rglob("*") if p.is_file()}


@pytest.fixture
def package(world, tmp_path):
    before = originals(world.game)
    with ProjectRepository(world) as repo:
        result = export_install_package(repo, "turkish")
    root = tmp_path / "format-4 package & recipient's"
    with zipfile.ZipFile(result["path"]) as archive_file:
        archive_file.extractall(root)  # Fixed exporter-generated synthetic ZIP only.
    manifest = json.loads((root / "package.json").read_bytes())
    assert originals(world.game) == before
    return world, before, result, root, manifest


# Family table and normalization ----------------------------------------------------------
def test_real_table_has_two_static_families_that_differ_in_documented_contracts():
    table = load_family_table()
    v1, v2 = table["families"]
    assert (v1["id"], v2["id"]) == ("renpy-8.3-tl-v1", "renpy-8.3-tl-v2")
    assert {v1["evidence_status"], v2["evidence_status"]} == {"static"}
    assert v1["runtime_evidence"] == v2["runtime_evidence"] == []
    left = {(c["file"], c["name"]): c["sha256"] for c in v1["contracts"]}
    right = {(c["file"], c["name"]): c["sha256"] for c in v2["contracts"]}
    assert left.keys() == right.keys() and len(left) == 69
    assert {c["file"] for c in v1["contracts"]} >= {
        "renpy/bootstrap.py", "renpy/exports/__init__.py", ROOT_LAUNCHER,
    }
    assert {name for file, name in left if file == ROOT_LAUNCHER} == {
        "path_to_gamedir", "path_to_common", "path_to_renpy_base", "predefined_searchpath",
        "main", "module",
    }
    assert ("renpy/translation/__init__.py", "known_languages") in left
    assert {key for key in left if left[key] != right[key]} == {
        ("renpy/translation/__init__.py", "init_translation"),
        ("renpy/translation/__init__.py", "change_language"),
        ("renpy/translation/__init__.py", "check_language"),
        ("renpy/common/00start.rpy", "_init_language"),
        ("renpy/common/00start.rpy", "file"),
    }
    agreeing = [p["version_evidence"] for p in v1["provenance"] if p["agrees"]]
    assert agreeing == ["8.3.6.25022803"]
    assert [p["version_evidence"] for p in v2["provenance"] if p["agrees"]] == ["8.3.7.25031702"]
    assert "reviewer" not in json.dumps(table)


def mutate(table, change):
    value = json.loads(json.dumps(table))
    change(value)
    return json.dumps(value).encode()


@pytest.mark.parametrize("change", [
    lambda t: t["families"][1].update(id=t["families"][0]["id"]),
    lambda t: t["families"][0].update(evidence_status="verified"),
    lambda t: t["families"][0].update(evidence_status="runtime"),
    lambda t: t["families"][1].update(contracts=t["families"][0]["contracts"][:5]),
    lambda t: t["families"][0]["contracts"][0].update(file="renpy/../x.py"),
    lambda t: t["families"][0]["contracts"][0].update(file="lib/x.py"),
    lambda t: t["families"][0]["contracts"][0].update(sha256="A" * 64),
    lambda t: t["families"][0]["contracts"][0].update(sha256="a" * 63),
    lambda t: t["families"][0]["contracts"][0].update(kind="python-eval"),
    lambda t: t["families"][0]["contracts"][0].update(kind="rpy-file"),
    lambda t: t["families"][0].update(extra=1),
    lambda t: t.update(code="print(1)"),
    lambda t: t["families"][0]["provenance"][0].update(agrees=False),
    lambda t: t["families"][0]["runtime_evidence"].append({"reviewer": "someone"}),
], ids=["duplicate-id", "unknown-status", "runtime-without-evidence", "subset",
        "traversal", "outside-renpy", "uppercase-digest", "short-digest", "unknown-kind",
        "kind-suffix", "extra-family-key", "extra-top-key", "no-agreeing-provenance",
        "personal-evidence"])
def test_table_validation_refuses_any_violation(change):
    table = load_family_table()
    with pytest.raises(ValueError, match="Unknown or invalid Ren'Py runtime family table."):
        load_family_table(mutate(table, change))


def tree_of(source: str):
    return renpy_runtime_family._tree(source)


def test_python_normalization_vectors_and_rebinding_refusals():
    base = 'def change_language(a):\n    """Doc."""\n    return a  # comment\n'
    digest = python_digest(tree_of(base), "change_language")
    # Frozen interpreter guard: the CPython 3.12 ast.dump format of this declaration.
    assert digest == sha256(
        b"FunctionDef(name='change_language', args=arguments(posonlyargs=[], args=[arg("
        b"arg='a')], kwonlyargs=[], kw_defaults=[], defaults=[]), body=[Return(value=Name("
        b"id='a', ctx=Load()))], decorator_list=[], type_params=[])"
    ).hexdigest()
    assert python_digest(tree_of('def change_language(a):\n\n    return a\n'),
                         "change_language") == digest
    assert python_digest(tree_of('def change_language(a):\n    return [a]\n'),
                         "change_language") != digest
    for bypass in (
        base + "change_language = other\n",
        base + "from elsewhere import change_language\n",
        base + "import other as change_language\n",
        base + "def f():\n    global change_language\n",
        base + "if True:\n    def change_language(a):\n        return 1\n",
        base + "try:\n    pass\nexcept Exception:\n    change_language = None\n",
        base + base,
        "if True:\n" + "".join("    " + line + "\n" for line in base.splitlines()),
    ):
        assert python_digest(tree_of(bypass), "change_language") is None, bypass
    owner = "class Script:\n    def load_file(self):\n        return 1\n"
    assert python_digest(tree_of(owner), "Script.load_file") is not None
    for bypass in (owner + "Script.load_file = other\n",
                   owner.replace("return 1\n", "return 1\n    load_file = other\n")):
        assert python_digest(tree_of(bypass), "Script.load_file") is None
    # A nested local definition of the same name is not a module binding.
    nested = base + "def helper():\n    def change_language():\n        return 2\n"
    assert python_digest(tree_of(nested), "change_language") == digest


def test_rpy_block_and_file_normalization_vectors():
    raw = (b"init -1600 python:\n    def a():\n        return 1\n\nlabel x:\n    return\n"
           b"init python early:\n    def b():\n        return 2\n"
           b"label y:\n    python:\n        def c():\n            return 3\n")
    blocks = rpy_python_blocks(raw)
    assert len(blocks) == 2
    a = renpy_runtime_family.rpy_block_digest(blocks, "a")
    assert a and renpy_runtime_family.rpy_block_digest(blocks, "b")
    assert renpy_runtime_family.rpy_block_digest(blocks, "c") is None  # Indented header.
    assert renpy_runtime_family.rpy_block_digest(
        rpy_python_blocks(raw.replace(b"\n", b"\r\n")), "a"
    ) == a
    duplicate = raw + b"init python:\n    def a():\n        return 1\n"
    assert renpy_runtime_family.rpy_block_digest(rpy_python_blocks(duplicate), "a") is None
    with pytest.raises(ValueError, match="Tab"):
        rpy_python_blocks(b"init python:\n\tdef a():\n\t\treturn 1\n")
    label = b"label _after_load:\n    $ _init_language()\n    return\n"
    assert rpy_file_digest(b"# note\n" + label + b"\n  # more\n") == rpy_file_digest(label)
    assert rpy_file_digest(label.replace(b"\n", b"\r\n")) == rpy_file_digest(label)
    assert rpy_file_digest(label.replace(b"    $ _init_language()\n", b"")) != (
        rpy_file_digest(label)
    )


# Family matching -------------------------------------------------------------------------
def test_stub_engine_matches_and_any_changed_contract_is_named(tmp_path):
    game = tmp_path / "engine"
    table = stub_engine(game)
    result = match_runtime_family(game, table)
    assert result["id"] == "renpy-8.3-tl-v1" and result["evidence_status"] == "static"
    assert result["contracts_sha256"] == contracts_digest(table["families"][0]["contracts"])
    script = game / "renpy/script.py"
    script.write_text(script.read_text().replace(
        "    def load_appropriate_file(self):\n" + NEVER,
        "    def load_appropriate_file(self):\n        return 'changed loader'\n",
    ))
    with pytest.raises(Diagnostic, match=r"renpy/script.py:Script.load_appropriate_file"):
        match_runtime_family(game, table)


def test_version_string_is_evidence_only(tmp_path):
    game = tmp_path / "engine"
    table = stub_engine(game)
    (game / "renpy/vc_version.py").write_text("version = '9.9.9.1'\n")
    assert match_runtime_family(game, table)["version_evidence"] == "9.9.9.1"
    (game / "renpy/vc_version.py").write_text("version = '8.3.6.25022803'\n")
    start = game / "renpy/common/00start.rpy"
    start.write_text(start.read_text().replace("    $ _init_language()\n", ""))
    with pytest.raises(Diagnostic, match="00start.rpy:file"):
        match_runtime_family(game, table)


@pytest.mark.parametrize("change", ["missing", "duplicate-store", "oversized"])
def test_missing_duplicated_or_oversized_engine_contracts_refuse(tmp_path, change):
    game = tmp_path / "engine"
    table = stub_engine(game)
    if change == "missing":
        (game / "renpy/exports/menuexports.py").unlink()
        expected = "menuexports.py:menu"
    elif change == "duplicate-store":
        (game / "renpy/common/00zz.rpy").write_text(
            "init 999 python:\n    def _init_language():\n        return None\n"
        )
        expected = "00start.rpy:_init_language"
    else:
        (game / "renpy/loader.py").write_bytes(b"#" * (512 * 1024 + 1))
        expected = "renpy/loader.py"
    with pytest.raises(Diagnostic, match=expected):
        match_runtime_family(game, table)


# Script inputs (shared rules with the recipient) -------------------------------------------
WALK_VECTORS = {
    "game/script.rpy": "script", "game/script.rpyc": None, "game/sub/b_ren.py": "script",
    "game/sub/b.rpyc": None, "game/sub/c.rpyc": "compiled_only",
    "game/sub/Paired.RPYC": None, "game/sub/paired.rpy": "script",
    "game/m.rpym": "script", "game/m.rpymc": None, "game/n.rpymc": "compiled_only",
    "game/python-packages/lib.py": "python_module", "game/strings/german.rpt": "string_table",
    "game/script_version.txt": "script_version", "game/sub/script_version.txt": None,
    "game/tl/german/x.rpy": "script", "game/images/a.png": None, "game/cache/x.rpyb": None,
    "game/saves/persistent": None, "game/mods/m/.git/x.rpy": None,
    "game/.hidden/y.rpy": None, "game/hidden-attribute.rpy": "script",
    "renpy/common/00a.rpy": "script", "renpy/common/00a.rpyc": None,
    "renpy/common/_x.rpym": "script", "renpy/__pycache__/a.pyc": None,
    ".git/config": None, "log.txt": None,
}
WALK_REFUSALS = {
    "game/tl/turkish/x.rpyc": "namespace", "game/tl/Turkish/a.rpy": "namespace",
    "game/x/turkish.rpt": "namespace", "renpy/common/tl/turkish/a.rpy": "namespace",
    "game/.x.rpa": "archive", "game/a.rpi": "archive", "game/sub/b.rpi": "archive",
    "foo.rpe": "extension", "game/.y.rpe.py": "extension", "renpy/common/z.RPE": "extension",
}


def make_tree(root: Path, names) -> None:
    for relative in names:
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"synthetic")
    if os.name == "nt" and (root / "game/hidden-attribute.rpy").exists():
        subprocess.run(["attrib", "+h", str(root / "game/hidden-attribute.rpy")], check=True)


def expected_walk(names):
    roles = {k: v for k, v in WALK_VECTORS.items() if v and k in names}
    return roles


def test_python_walk_follows_engine_discovery_rules(tmp_path):
    make_tree(tmp_path, WALK_VECTORS)
    found = walk(tmp_path, "turkish")
    assert found["roles"] == expected_walk(WALK_VECTORS)
    assert found["archives"] == [] and found["namespace"] == [] and found["refusals"] == []
    for relative, kind in WALK_REFUSALS.items():
        root = tmp_path / ("case-" + str(abs(hash(relative))))
        make_tree(root, ["game/script.rpy", relative])
        found = walk(root, "turkish")
        if kind == "namespace":
            assert relative in found["namespace"], relative
        else:
            assert (kind, relative) in found["refusals"], relative


def test_format_three_scripts_and_launchers_stay_frozen(monkeypatch):
    from unitytranslator import recipient_scripts
    from unitytranslator.renpy_package import _cmd

    def frozen_digest() -> str:
        # The pin is of LF-normalized bytes: an eol=crlf checkout must match as well.
        script = installer_bytes("renpy-additive.ps1")
        return sha256(script.replace(b"\r\n", b"\n")).hexdigest()

    assert frozen_digest() == recipient_scripts.FROZEN["renpy-additive.ps1"]
    assert _cmd("Install") == (
        b'@echo off\r\nsetlocal\r\npowershell.exe -NoProfile -ExecutionPolicy Bypass '
        b'-File "%~dp0renpy-copy.ps1" -Action Install\r\nif errorlevel 1 pause\r\n'
    )
    original = recipient_scripts._resource
    monkeypatch.setattr(recipient_scripts, "_resource", lambda name: original(name) + (
        b"# changed\n" if name == "renpy-additive.ps1" else b""
    ))
    with pytest.raises(ValueError, match="Unknown or invalid bundled installer script"):
        installer_bytes("renpy-additive.ps1")
    assert installer_bytes(ADDON_V4) == original(ADDON_V4)
    # A checkout that converts line endings keeps the same frozen content.
    monkeypatch.setattr(recipient_scripts, "_resource", lambda name: original(name).replace(
        b"\r\n", b"\n"
    ).replace(b"\n", b"\r\n"))
    assert installer_bytes("renpy-additive.ps1").count(b"\r\n") > 100
    assert frozen_digest() == recipient_scripts.FROZEN["renpy-additive.ps1"]


def test_walk_name_rule_is_the_recipient_core_rule():
    core = (ADDON.parent / "recipient-core.ps1").read_bytes().decode().replace("\r\n", "\n")
    rule = core[core.index("  static readonly string[] Devices"):core.index(
        "  static bool Separator(char c)"
    )]
    assert rule in ADDON.read_text(encoding="ascii")


def run_powershell_walk(tmp_path, roots):
    from test_recipient_scripts import run_core

    text = ADDON.read_text(encoding="ascii")
    start = text.index("Add-Type -TypeDefinition @'")
    end = text.index("'@", start) + 2
    body = text[start:end] + "\n" + (
        "$result = @{}\n"
        "foreach ($root in $args) { $result[$root] = @([RenpyInputsV4]::Walk($root,'turkish',"
        "200000,32)) }\n"
        "Write-Output ($result | ConvertTo-Json -Depth 4 -Compress)\n"
    )
    completed = run_core(tmp_path, body, *roots)
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


def test_powershell_walk_matches_the_python_inventory_rules(tmp_path):
    if sys.platform != "win32" or shutil.which("powershell.exe") is None:
        pytest.skip("Windows PowerShell required for the recipient walk")
    base = tmp_path / "base"
    make_tree(base, WALK_VECTORS)
    roots = [base]
    for relative in WALK_REFUSALS:
        root = tmp_path / ("case-" + sha256(relative.encode()).hexdigest()[:8])
        make_tree(root, ["game/script.rpy", relative])
        roots.append(root)
    result = run_powershell_walk(tmp_path, roots)
    for root in roots:
        python = walk(root, "turkish")
        lines = result[str(root)] if isinstance(result[str(root)], list) else [result[str(root)]]
        expected = {f"{role}\t{path}" for path, role in python["roles"].items()}
        expected |= {f"archive\t{path}" for path in python["archives"]}
        expected |= {f"namespace\t{path}" for path in python["namespace"]}
        expected |= {f"refuse-{kind}\t{path}" for kind, path in python["refusals"]}
        assert set(lines) == expected, root


# Packaging ---------------------------------------------------------------------------------
def test_format_four_package_binds_inputs_and_keeps_private_data_out(package):
    paths, _, result, root, manifest = package
    assert result["package_format"] == 4 and manifest["format_version"] == 4
    assert result["runtime_family"] == "renpy-8.3-tl-v1"
    assert result["runtime_family_status"] == "static"
    assert result["installation_route"] == "pilot-on-copy"
    roles = {entry["path"]: entry["role"] for entry in manifest["script_inputs"]}
    assert roles["game/script.rpy"] == roles["game/extra.rpy"] == "source"
    assert not any(path.startswith("renpy/common/00start") for path in roles)
    engine = {entry["path"]: entry for entry in manifest["runtime_family"]["engine_files"]}
    assert engine["renpy/script.py"]["role"] == "runtime-family"
    assert "Script.load_file" in engine["renpy/script.py"]["contracts"]
    assert engine["renpy/lexer.py"]["role"] == "source-dialect"
    assert engine["Synthetic.py"]["role"] == "root-launcher"
    assert {"path_to_gamedir", "predefined_searchpath", "module"} <= set(
        engine["Synthetic.py"]["contracts"]
    )
    assert engine["renpy/common/00start.rpy"]["role"] == "runtime-family"
    assert manifest["executable"]["path"] == manifest["game_executable"] == "Synthetic.exe"
    assert "copy_files" not in manifest and "approved_revisions" not in manifest
    with zipfile.ZipFile(result["path"]) as archive_file:
        names = set(archive_file.namelist())
        assert {"Install.cmd", "Install-Pilot.cmd", "Remove.cmd", "Play-Translated.cmd",
                "renpy-copy.ps1", ADDON_V4, "evidence/approvals.json"} <= names
        for name in names:
            raw = archive_file.read(name)
            assert b"PRIVATE DATA" not in raw
            assert str(paths.game).encode() not in raw and str(paths.project).encode() not in raw
    text = json.dumps(manifest)
    for private in (".git", ".aider", ".hidden", "1-1.save", "log.txt"):
        assert private not in text
    evidence = (root / "evidence/approvals.json").read_bytes()
    with ProjectRepository(paths) as repo:
        rows = [r for r in repo.page() if r["status"] == "approved"]
    assert manifest["approvals"] == {
        "file": "evidence/approvals.json", "format_version": 1, "records": len(rows),
        "bytes": len(evidence), "sha256": sha256(evidence).hexdigest(),
    }
    document = json.loads(evidence)
    assert evidence == (canonical(document) + "\n").encode()
    assert len(document["records"]) == len(rows) == manifest["records"] == 2
    native = json.loads((root / "native-manifest.json").read_bytes())
    assert "selection" not in native and native["approvals"]["sha256"] == sha256(
        evidence
    ).hexdigest()
    assert (root / ADDON_V4).read_bytes() == installer_bytes(ADDON_V4)
    assert manifest["addon_sha256"] == sha256(installer_bytes(ADDON_V4)).hexdigest()
    readme = (root / "README.txt").read_text()
    assert "PILOT" in readme and "FULL COPY" in readme and "normal launches" in readme
    install = (root / "Install.cmd").read_bytes()
    assert install.endswith(b"-Action Install %*\r\nif errorlevel 1 pause\r\n")
    assert b"-Action Install -Pilot %*" in (root / "Install-Pilot.cmd").read_bytes()


def test_large_selection_keeps_package_json_small(package):
    _, _, _, root, manifest = package
    native = json.loads((root / "native-manifest.json").read_bytes())
    selection = [{"unit_id": f"{i:064x}", "source_revision": f"{i + 1:064x}",
                  "translation_revision": f"{i + 2:064x}", "version": 3}
                 for i in range(120000)]
    evidence = approval_evidence({"language_mapping": {"tr": "turkish"},
                                  "selection": selection})
    assert len(evidence) > 26 * 1024 * 1024
    assert evidence == approval_evidence({"language_mapping": {"tr": "turkish"},
                                          "selection": selection})
    family = {"id": "renpy-8.3-tl-v1", "table_version": 1, "evidence_status": "static",
              "version_evidence": "8.3.6.25022803", "contracts_sha256": "0" * 64,
              "runtime_line": "python3"}
    raw = manifest_v4(
        identity="a" * 32, language="turkish", executable=manifest["executable"],
        inputs=manifest["script_inputs"] * 500, archives=[], family=family,
        engine=manifest["runtime_family"]["engine_files"], overrides=[], unscanned=0,
        payloads={f"game/tl/turkish/ut_{'b' * 64}_{n:04d}.rpy": b"x" for n in range(1, 31)},
        evidence=evidence, records=len(selection), installer=b"i", addon=b"a",
        launcher=b"l", native={**native, "selection": selection}, source_language="en",
        target_language="tr",
    )
    assert len(raw) < 2 * 1024 * 1024
    assert json.loads(raw)["approvals"]["records"] == 120000


def test_route_reports_family_and_refuses_template_input(world):
    with ProjectRepository(world) as repo:
        route = install_route(repo, "turkish")
    assert route["format"] == 4 and route["family"] == "renpy-8.3-tl-v1"
    assert route["evidence_status"] == "static" and route["approvals"] == 2
    with ProjectRepository(world) as repo:
        repo.db.execute("UPDATE source_descriptors SET adapter_id='renpy-templates'")
        with pytest.raises(ValueError, match="Format 4 packages require original-source"):
            install_route(repo, "turkish")


def never_export(*args, **kwargs):
    raise AssertionError("Long native staging must not start after a failed preflight.")


@pytest.mark.parametrize(("change", "reason"), [
    ("draft", "Finish or discard native source editor drafts"),
    ("family", "Unverified Ren'Py runtime behavior: renpy/script.py:Script.load_file"),
    ("tl-rpyc", "target language namespace already exists: game/tl/turkish"),
    ("tl-dir", "target language namespace already exists: game/tl/Turkish"),
    ("rpt", "target language namespace already exists: game/x/turkish.rpt"),
    ("common-tl", "namespace already exists: renpy/common/tl/turkish"),
    ("archive-tl", "namespace already exists: game/a.rpa:tl/turkish/x.rpyc"),
    ("archive-rpt", "namespace already exists: game/a.rpa:y/turkish.rpt"),
    ("rpi", "cannot be verified for the target language namespace: game/a.rpi"),
    ("hidden-rpa", "cannot be verified for the target language namespace: game/.x.rpa"),
    ("extension", "A Ren'Py extension cannot be verified: foo.rpe"),
    ("game-extension", "A Ren'Py extension cannot be verified: game/.y.rpe.py"),
    ("translate", "Existing translate blocks for the target language: game/extra.rpy"),
    ("override", "redefines Ren'Py language delivery code: game/extra.rpy:4"),
    ("archive-translate",
     "Existing translate blocks for the target language: game/scripts.rpa:options.rpy"),
    ("archive-defer", "redefines Ren'Py language delivery code: game/scripts.rpa:options.rpy:2"),
    ("archive-module", "redefines Ren'Py language delivery code: game/scripts.rpa:lib/m.py:3"),
    ("common-rebind",
     "redefines Ren'Py language delivery code: renpy/common/zz_override.rpy:2"),
    ("common-assign", "Unverified Ren'Py runtime behavior: renpy/common/00start.rpy:"
     "_init_language"),
    ("exports-alias", "Unverified Ren'Py runtime behavior: renpy/exports/__init__.py:module"),
    ("bootstrap", "Unverified Ren'Py runtime behavior: renpy/bootstrap.py:bootstrap"),
    ("py2-runtime", "Unverified Ren'Py runtime line: lib/py2-windows-x86_64"),
    ("legacy-runtime", "Unverified Ren'Py runtime line: lib/windows-i686"),
    ("no-py3-runtime", "Unverified Ren'Py runtime line: lib/py3-windows-*"),
    ("environment", "redirect the Ren'Py launch away from the verified game files: "
     "environment.txt"),
    ("alternate-base", "redirect the Ren'Py launch away from the verified game files: "
     "base/update/version.json"),
    ("gamedir", "redirect the Ren'Py launch away from the verified game files: Synthetic"),
    ("launcher", "Unverified Ren'Py runtime behavior: root-launcher.py:predefined_searchpath"),
    ("no-launcher", "require the game's root launcher script: Synthetic.py"),
    ("two-launchers", "Select a build with one unambiguous root game executable."),
])
def test_fail_fast_refusals_happen_before_native_staging(world, monkeypatch, change, reason):
    game = world.game
    if change == "draft":
        with ProjectRepository(world) as repo:
            row = next(r for r in repo.page() if r["source_text"] == "Display")
            EditorDraftStore(repo).put(
                row["unit_id"], row["source_revision"], row["version"], "Taslak",
            )
    elif change == "family":
        script = game / "renpy/script.py"
        script.write_text(script.read_text().replace(
            "    def load_file(self):\n" + NEVER, "    def load_file(self):\n        pass\n",
        ))
    elif change == "tl-rpyc":
        make_tree(game, ["game/tl/turkish/x.rpyc"])
    elif change == "tl-dir":
        (game / "game/tl/Turkish").mkdir(parents=True)
    elif change == "rpt":
        make_tree(game, ["game/x/turkish.rpt"])
    elif change == "common-tl":
        make_tree(game, ["renpy/common/tl/turkish/a.rpy"])
    elif change in ("archive-tl", "archive-rpt"):
        member = "tl/turkish/x.rpyc" if change == "archive-tl" else "y/turkish.rpt"
        archive(game / "game/a.rpa", {member: b"opaque"})
    elif change == "rpi":
        make_tree(game, ["game/a.rpi"])
    elif change == "hidden-rpa":
        archive(game / "game/.x.rpa", {"tl/turkish/x.rpyc": b"opaque"})
    elif change == "extension":
        make_tree(game, ["foo.rpe"])
    elif change == "game-extension":
        make_tree(game, ["game/.y.rpe.py"])
    elif change == "translate":
        with (game / "game/extra.rpy").open("a", encoding="utf-8") as stream:
            stream.write("translate turkish start_x:\n    pass\n")
    elif change == "archive-translate":
        archive(game / "game/scripts.rpa", {
            "options.rpy": b'translate turkish strings:\n    old "Start"\n    new "Basla"\n',
            "options.rpyc": b"opaque compiled bytes; never decoded",
        })
    elif change == "archive-defer":
        archive(game / "game/scripts.rpa", {
            "options.rpy": b"# options\ndefine config.defer_tl_scripts = True\n",
        })
    elif change == "archive-module":
        archive(game / "game/scripts.rpa", {
            # A plain module cannot rebind store names, but engine writes still refuse.
            "lib/m.py": b"def _init_language():\n    return None\nrenpy.change_language = 1\n",
        })
    elif change == "common-rebind":
        (game / "renpy/common/zz_override.rpy").write_text(
            "init 1000 python:\n    renpy.change_language = lambda language, force=False: None\n"
        )
    elif change == "common-assign":
        (game / "renpy/common/zz_override.rpy").write_text(
            "init 1000 python:\n    _init_language = lambda: None\n"
        )
    elif change == "exports-alias":
        with (game / "renpy/exports/__init__.py").open("a", encoding="utf-8") as stream:
            stream.write("from renpy.translation import old_change_language as change_language\n")
    elif change == "bootstrap":
        bootstrap = game / "renpy/bootstrap.py"
        bootstrap.write_text(bootstrap.read_text().replace(
            "def bootstrap():\n" + NEVER[4:], "def bootstrap():\n    exec(open('x').read())\n",
        ))
    elif change == "py2-runtime":
        (game / "lib/py2-windows-x86_64").mkdir()
    elif change == "legacy-runtime":
        (game / "lib/windows-i686").mkdir()
    elif change == "no-py3-runtime":
        (game / "lib/py3-windows-x86_64").rmdir()
        (game / "lib/py3-linux-x86_64").mkdir()
    elif change == "environment":
        (game / "environment.txt").write_text("RENPY_SEARCHPATH = 'C:/mods'\n")
    elif change == "alternate-base":
        make_tree(game, ["base/update/version.json"])
    elif change == "gamedir":
        make_tree(game, ["Synthetic/script.rpy"])
    elif change == "launcher":
        # A distributor-customized search path in the root launcher (parsed, never run).
        launcher = game / "Synthetic.py"
        launcher.write_text(launcher.read_text().replace(
            "def predefined_searchpath():\n" + NEVER[4:],
            "def predefined_searchpath():\n    return ['mods']\n",
        ))
    elif change == "no-launcher":
        (game / "Synthetic.py").unlink()
    elif change == "two-launchers":
        (game / "Other.exe").write_bytes(b"never executed")
        (game / "Other.py").write_bytes(b"raise RuntimeError('NEVER EXECUTE')")
    else:
        with (game / "game/extra.rpy").open("a", encoding="utf-8") as stream:
            stream.write("init python:\n    renpy.translation.change_language = None\n")
    monkeypatch.setattr("unitytranslator.renpy_package.export_preflighted", never_export)
    with ProjectRepository(world) as repo, pytest.raises(ValueError) as refused:
        export_install_package(repo, "turkish")
    assert reason in str(refused.value)
    assert not list(world.project.glob("exports/*renpy-copy*"))


def test_reported_engine_overrides_are_recorded_not_refused(world):
    with (world.game / "game/extra.rpy").open("a", encoding="utf-8") as stream:
        stream.write("init python:\n    renpy.substitutions.convert = convert_override\n")
    extract_to_project(world, "game/script.rpy")
    with ProjectRepository(world) as repo:
        result = export_install_package(repo, "turkish")
    with zipfile.ZipFile(result["path"]) as archive_file:
        manifest = json.loads(archive_file.read("package.json"))
    assert manifest["engine_overrides"] == [
        {"path": "game/extra.rpy", "line": 4, "target": "renpy.substitutions.convert"},
    ]
    assert result["engine_overrides"] == 1


def test_extracted_source_in_hidden_folder_refuses(world, monkeypatch):
    hidden = world.game / "game/.hidden/y.rpy"
    hidden.parent.mkdir(exist_ok=True)
    hidden.write_text('label hidden:\n    "Hidden line."\n', encoding="utf-8")
    extract_to_project(world, "game/script.rpy")
    monkeypatch.setattr("unitytranslator.renpy_package.export_preflighted", never_export)
    with ProjectRepository(world) as repo, pytest.raises(
        ValueError, match="hidden folder is not loaded by the engine: game/.hidden/y.rpy",
    ):
        export_install_package(repo, "turkish")


def test_unread_files_in_dot_folders_do_not_refuse(world):
    # The engine never loads dot folders and the extractor did not read these files.
    make_tree(world.game, ["game/.old/screens.rpyc"])
    (world.game / "game/.backup").mkdir()
    archive(world.game / "game/.backup/patch.rpa", {"images/a.png": b"png"})
    with ProjectRepository(world) as repo:
        result = export_install_package(repo, "turkish")
    with zipfile.ZipFile(result["path"]) as archive_file:
        listed = archive_file.read("package.json").decode()
    assert ".old" not in listed and ".backup" not in listed


def test_archive_text_members_are_scanned_and_compiled_only_inputs_are_counted(world):
    archive(world.game / "game/scripts.rpa", {
        "lib/opts.py": b"import renpy\nrenpy.substitutions.convert = convert_override\n",
        "lib.rpyc": b"opaque compiled bytes; never decoded",
    })
    make_tree(world.game, ["game/orphan.rpyc", "renpy/common/zz_orphan.rpyc"])
    extract_to_project(world, "game/script.rpy")
    with ProjectRepository(world) as repo:
        result = export_install_package(repo, "turkish")
    with zipfile.ZipFile(result["path"]) as archive_file:
        manifest = json.loads(archive_file.read("package.json"))
    assert manifest["engine_overrides"] == [{
        "path": "game/scripts.rpa:lib/opts.py", "line": 2,
        "target": "renpy.substitutions.convert",
    }]
    assert manifest["static_evidence_gaps"] == {"unscanned_compiled_scripts": 3}
    assert result["verified_inputs"]["unscanned_compiled_scripts"] == 3
    assert manifest["runtime_family"]["runtime_line"] == "python3"
    assert [a["role"] for a in manifest["archives"]] == ["script_archive"]


def test_common_contract_lines_are_accepted_and_other_common_rebinding_refuses(tmp_path):
    game = tmp_path / "engine"
    table = stub_engine(game)
    family = match_runtime_family(game, table)
    assert family["common_spans"]["renpy/common/00start.rpy"] == [[1, 9]]
    assert family["common_spans"]["renpy/common/00compat.rpy"] == [[2, 3]]
    (game / "game").mkdir()
    (game / "game/script.rpy").write_text('label start:\n    "Hi."\n')
    found = script_inventory(game, "turkish", covered=family["common_spans"])
    assert "renpy/common/00start.rpy" in found["inputs"] and found["overrides"] == []
    compat = game / "renpy/common/00compat.rpy"
    compat.write_text(compat.read_text() + "\ninit 1100 python:\n"
                      "    config.new_translate_order = False\n")
    with pytest.raises(Diagnostic, match="renpy/common/00compat.rpy:6"):
        script_inventory(game, "turkish", covered=family["common_spans"])


def test_common_assignment_counts_as_a_store_definition(tmp_path):
    game = tmp_path / "engine"
    stub_engine(game)
    counts = renpy_runtime_family.common_definitions(game, {"_init_language", "Language"})
    assert counts == {"_init_language": 1, "Language": 1}
    (game / "renpy/common/zz.rpy").write_text(
        "init 1000 python:\n    _init_language = lambda: None\n    Language: object = None\n"
    )
    counts = renpy_runtime_family.common_definitions(game, {"_init_language", "Language"})
    assert counts == {"_init_language": 2, "Language": 2}


def test_python_two_twin_layout_refuses_and_reports_u_prefixed_version(tmp_path):
    game = tmp_path / "engine"
    table = stub_engine(game)
    (game / "renpy/vc_version.py").write_text("version = u'7.8.7.25031702'\n")
    assert renpy_runtime_family.version_evidence(game) == "7.8.7.25031702"
    assert match_runtime_family(game, table)["runtime_line"] == "python3"
    (game / "lib/py3-windows-x86_64").rmdir()
    for name in ("py2-windows-x86_64", "python2.7"):
        (game / "lib" / name).mkdir()
    with pytest.raises(Diagnostic, match="Unverified Ren'Py runtime line: lib/py2-windows"):
        match_runtime_family(game, table)


@pytest.mark.parametrize(("executable", "folders", "expected"), [
    ("Synthetic.exe", [], []),
    ("Synthetic.exe", ["Synthetic"], ["Synthetic"]),
    ("My Game_x.exe", ["x"], ["x"]),
    ("My Game_x.exe", ["Game_x"], ["Game_x"]),
    ("my_game.exe", ["game"], []),
    ("renpy.exe", [], []),
    ("Foo_.exe", [], ["Foo_.exe"]),
    ("Dotted.Name.exe", ["Dotted"], ["Dotted"]),
])
def test_gamedir_candidates_follow_the_root_launcher(tmp_path, executable, folders, expected):
    from unitytranslator.renpy_script_inputs import launch_root_refusals

    (tmp_path / "game").mkdir()
    (tmp_path / "renpy").mkdir()
    for folder in folders:
        (tmp_path / folder).mkdir(exist_ok=True)
    assert launch_root_refusals(tmp_path, executable) == expected


def test_no_approvals_refuses_before_staging(tmp_path, stub_world, monkeypatch):
    paths, _ = fixture(tmp_path)
    stub_world["current"] = stub_engine(paths.game)
    (paths.game / "Synthetic.exe").write_bytes(b"never executed")
    extract_to_project(paths, "game/script.rpy")
    monkeypatch.setattr("unitytranslator.renpy_package.export_preflighted", never_export)
    with ProjectRepository(paths) as repo, pytest.raises(
        ValueError, match="No current approved Ren'Py translations to package.",
    ):
        export_install_package(repo, "turkish")


def test_progress_reports_fixed_stage_keys(world):
    stages = []
    with ProjectRepository(world) as repo:
        export_install_package(repo, "turkish", stages.append)
    assert stages == ["approvals", "engine", "namespace", "native", "inputs", "zip", "verify"]


def test_inventory_hashes_each_input_once_and_refuses_linked_inputs(world, tmp_path):
    covered = match_runtime_family(world.game)["common_spans"]
    found = script_inventory(world.game, "turkish", covered=covered)
    assert found["inputs"]["game/script.rpy"]["sha256"] == hash_file(
        world.game / "game/script.rpy"
    )
    try:
        os.link(world.game / "game/extra.rpy", tmp_path / "extra-link.rpy")
    except OSError:
        pytest.skip("Hard links unavailable")
    with pytest.raises(Diagnostic, match="cannot be verified"):
        script_inventory(world.game, "turkish", covered=covered)


# Recipient (Windows PowerShell 5.1) --------------------------------------------------------
def run_v4(root: Path, *args, stdin: str = "CANCEL\n", script: str = "renpy-copy.ps1"):
    powershell = shutil.which("powershell.exe")
    if sys.platform != "win32" or powershell is None:
        pytest.skip("Windows PowerShell required for native recipient checks")
    return subprocess.run(
        [powershell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
         str(root / script), *map(str, args)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        input=stdin, timeout=180, check=False,
    )


def tree_state(root: Path) -> dict[str, tuple[str, int]]:
    state = {}
    for path in sorted(root.rglob("*")):
        key = path.relative_to(root).as_posix()
        state[key] = ("dir", path.stat().st_mtime_ns) if path.is_dir() else (
            hash_file(path), path.stat().st_mtime_ns,
        )
    state["."] = ("dir", root.stat().st_mtime_ns)
    return state


def review(package):
    paths, _, _, root, _ = package
    result = run_v4(root, "-GameFolder", paths.game, "-ReviewOnly")
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def install(package):
    paths, _, _, root, _ = package
    plan = review(package)
    result = run_v4(root, "-GameFolder", paths.game, "-Pilot",
                    "-ReviewedPlanSha256", plan["sha256"], stdin="PILOT\n")
    assert result.returncode == 0, result.stderr
    return plan, last_json(result.stdout)


def last_json(text: str):
    """The last JSON document of an installer run that printed its plan first."""
    decoder, index, value = json.JSONDecoder(), 0, None
    while (start := text.find("{", index)) >= 0:
        try:
            value, index = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            index = start + 1
    return value


def unchanged(package):
    paths, before = package[:2]
    current = originals(paths.game)
    assert all(current.get(name) == digest for name, digest in before.items())


def test_format_four_binds_say_feature_contracts_and_the_recipient_accepts(
    tmp_path, stub_world, monkeypatch,
):
    stub = renpy_script_probe.inspect_source_dialect
    featured: dict[str, str | None] = {"value": None}

    def evidence(game, version_raw, **kwargs):
        result = stub(game, version_raw, **kwargs)
        if kwargs.get("say_features"):
            # The real gate sets this only when every say-feature contract matches.
            result["say_features"] = featured["value"]
        return result

    monkeypatch.setattr(renpy_script_probe, "inspect_source_dialect", evidence)
    plain = v4_game(tmp_path / "plain", stub_world, private=False)
    with ProjectRepository(plain) as repo:
        assert not _stored_say_features(repo)
    featured["value"] = SAY_FEATURES
    paths = v4_game(tmp_path / "featured", stub_world, private=False, extra=(
        '    "Pizza Guy" "Delivery." (what_style="msg")\n'
    ))
    (paths.game / "renpy/parameter.py").write_text(
        "# Synthetic stand-in; parsed as text only.\n", encoding="utf-8",
    )
    with ProjectRepository(paths) as repo:
        approve(repo, "Delivery.", "Teslimat.")
        assert _stored_say_features(repo)
        result = export_install_package(repo, "turkish")
    root = tmp_path / "featured-package"
    with zipfile.ZipFile(result["path"]) as archive_file:
        archive_file.extractall(root)  # Fixed exporter-generated synthetic ZIP only.
    manifest = json.loads((root / "package.json").read_bytes())
    assert (manifest["format_version"], manifest["syntax_version"]) == (4, SYNTAX_V4)
    engine = {entry["path"]: entry for entry in manifest["runtime_family"]["engine_files"]}
    assert (engine["renpy/parameter.py"]["role"], engine["renpy/parameter.py"]["contracts"]) == (
        "source-dialect", ["ArgumentInfo.get_code"],
    )
    with zipfile.ZipFile(result["path"]) as archive_file:
        shards = b"".join(archive_file.read(name) for name in archive_file.namelist()
                          if name.endswith(".rpy") and "/tl/" in name).decode("utf-8")
    assert '    "Pizza Guy" "Teslimat." (what_style="msg")' in shards.splitlines()
    review = run_v4(root, "-GameFolder", paths.game, "-ReviewOnly")
    assert review.returncode == 0, review.stderr
    # Engine evidence that no longer verifies the say features refuses the stored reading.
    featured["value"] = None
    with ProjectRepository(paths) as repo, pytest.raises(
        ValueError, match="Current records differ from the complete verified native source set",
    ):
        export_install_package(repo, "turkish")


def test_review_only_prints_the_exact_plan_and_writes_nothing(package):
    paths, _, _, root, manifest = package
    before = tree_state(paths.game)
    # cmd /s /c strips only the outer quotes, so the quoted script path may hold & and '.
    review_cmd = subprocess.run(
        f'cmd.exe /d /s /c ""{root / "Install.cmd"}" -GameFolder "{paths.game}" -ReviewOnly"',
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        stdin=subprocess.DEVNULL, timeout=180, check=False,
    ) if os.name == "nt" else None
    plan = review(package)
    assert tree_state(paths.game) == before
    if review_cmd is not None:
        assert review_cmd.returncode == 0, review_cmd.stderr
        assert json.loads(review_cmd.stdout)["plan"]["files"] == plan["plan"]["files"]
    body = plan["plan"]
    # Payloads, the language selector, the launcher, package.json and the two scripts.
    assert len(body["files"]) == len(manifest["payloads"]) + 5
    assert len(body["generated_files"]) == 5
    assert body["installation_route"] == "pilot" and body["confirmation"] == "PILOT"
    assert body["runtime_family"] == "renpy-8.3-tl-v1"
    assert body["runtime_family_status"] == "static"
    assert body["created_directories"] == ["game/tl", ".unitytranslator",
                                           ".unitytranslator/renpy-additive"]
    assert "full copy" in body["notice"]
    assert body["verified_inputs"]["executable"] == "Synthetic.exe"


def test_static_family_installs_only_with_pilot_switch_and_typed_word(package):
    paths, _, _, root, manifest = package
    plan = review(package)
    refused = run_v4(root, "-GameFolder", paths.game, "-ReviewedPlanSha256", plan["sha256"])
    assert refused.returncode != 0 and "Re-run with -Pilot" in refused.stderr
    wrong = run_v4(root, "-GameFolder", paths.game, "-Pilot",
                   "-ReviewedPlanSha256", plan["sha256"], stdin="INSTALL\n")
    assert wrong.returncode != 0 and "not approved" in wrong.stderr
    assert not (paths.game / ".unitytranslator").exists()
    assert not (paths.game / "game/tl").exists()
    _, result = install(package)
    assert result["status"] == "installed" and result["installation_route"] == "pilot"
    receipt = json.loads((paths.game / manifest["metadata_folder"] / "receipt.json").read_bytes())
    assert receipt["format_version"] == 4 and receipt["status"] == "installed"
    assert receipt["pilot_acknowledged"] is True
    assert receipt["runtime_family"]["evidence_status"] == "static"
    assert [d["path"] for d in receipt["directories"]] == [
        "game/tl", ".unitytranslator", ".unitytranslator/renpy-additive",
    ]
    added = set(originals(paths.game)) - set(package[1])
    allowed = {f["path"] for f in plan["plan"]["files"]} | set(plan["plan"]["generated_files"])
    assert added == allowed
    unchanged(package)


def first_run(game: Path, manifest) -> None:
    """Files Ren'Py and Python create at a first launch; none is a reviewed input."""
    sidecars = ["game/script.rpyc", "game/extra.rpyc", "renpy/common/00start.rpyc",
                "renpy/__pycache__/script.cpython-311.pyc", "game/cache/bytecode-311.rpyb",
                "game/saves/persistent", "log.txt", "traceback.txt"]
    sidecars += [entry["path"] + "c" for entry in manifest["payloads"]]
    if "language_selector" in manifest:
        sidecars.append(manifest["language_selector"]["path"] + "c")
    for relative in sidecars:
        path = game / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"RENPY RPC2 runtime-generated")


def test_launch_review_survives_first_run_files_and_clears_search_path(package, monkeypatch):
    paths, _, _, _, manifest = package
    install(package)
    installed = paths.game / manifest["metadata_folder"]
    first_run(paths.game, manifest)
    monkeypatch.setenv("RENPY_SEARCHPATH", "C:/elsewhere")
    monkeypatch.setenv("RENPY_UPDATE_STRINGS", "1")
    launch = run_v4(installed, "-Action", "Launch", "-ReviewOnly")
    assert launch.returncode == 0, launch.stderr
    shown = json.loads(launch.stdout)
    assert shown["game_started"] is False and shown["language_preference_persists"] is True
    assert shown["cleared_environment"] == ["RENPY_SEARCHPATH", "RENPY_UPDATE_STRINGS"]
    assert shown["runtime_family"] == "renpy-8.3-tl-v1"


@pytest.mark.parametrize(("change", "reason"), [
    ("engine", "Ren'Py runtime family evidence changed: renpy/script.py ("),
    ("script", "Reviewed game input changed: game/script.rpy"),
    ("new-script", "Unreviewed game script, archive or compiled script: game/new.rpy"),
    ("orphan", "Unreviewed game script, archive or compiled script: game/old.rpyc"),
    ("archive", "Unreviewed game script, archive or compiled script: game/a.rpa"),
    ("tl-extra", "The target language namespace already contains game/tl/turkish/x.rpyc"),
    ("exe", "The game executable differs from the reviewed build."),
    ("extension", "A Ren'Py extension cannot be verified: game/x.rpe.py"),
    ("strings", "namespace already contains game/tl/turkish/strings.rpy"),
    ("environment", "redirect the Ren'Py launch away from the verified game files: "
     "environment.txt"),
    ("gamedir", "redirect the Ren'Py launch away from the verified game files: Synthetic"),
])
def test_launch_refuses_changed_build_with_reasons(package, change, reason):
    paths, _, _, _, manifest = package
    install(package)
    game = paths.game
    if change == "engine":
        with (game / "renpy/script.py").open("a") as stream:
            stream.write("# changed\n")
    elif change == "script":
        with (game / "game/script.rpy").open("a") as stream:
            stream.write("\n")
    elif change == "new-script":
        make_tree(game, ["game/new.rpy"])
    elif change == "orphan":
        make_tree(game, ["game/old.rpyc"])
    elif change == "archive":
        archive(game / "game/a.rpa", {"images/a.png": b"png"})
    elif change in ("tl-extra", "strings"):
        make_tree(game, ["game/tl/turkish/" + ("x.rpyc" if change == "tl-extra" else
                                               "strings.rpy")])
    elif change == "exe":
        (game / "Synthetic.exe").write_bytes(b"changed")
    elif change == "environment":
        (game / "environment.txt").write_text("RENPY_SEARCHPATH = 'C:/mods'")
    elif change == "gamedir":
        (game / "synthetic").mkdir()  # Windows resolves the folder case-insensitively.
    else:
        make_tree(game, ["game/x.rpe.py"])
    launch = run_v4(game / manifest["metadata_folder"], "-Action", "Launch", "-ReviewOnly")
    assert launch.returncode != 0 and reason in launch.stderr, launch.stderr


@pytest.mark.parametrize(("change", "reason"), [
    ("loose", "namespace already contains game/tl/turkish;"),
    ("compiled", "namespace already contains game/tl/turkish;"),
    ("empty", "namespace already contains game/tl/turkish"),
    ("case", "namespace already contains game/tl/Turkish"),
    ("approvals", "Approval evidence changed."),
    ("runtime", "Runtime family evidence is not recorded in this installer"),
    ("bound-archive", "Reviewed game archive changed: game/assets.rpa"),
    ("bootstrap", "Ren'Py runtime family evidence changed: renpy/bootstrap.py ("),
    ("exports", "Ren'Py runtime family evidence changed: renpy/exports/__init__.py ("),
    ("py2-runtime", "Unverified Ren'Py runtime line: lib/py2-windows-x86_64"),
    ("no-py3-runtime", "Unverified Ren'Py runtime line: lib/py3-windows-*"),
    ("alternate-base", "redirect the Ren'Py launch away from the verified game files: "
     "base/update/version.json"),
    ("exe-suffix", "redirect the Ren'Py launch away from the verified game files: Synthetic"),
    ("gaps", "Invalid format-4 manifest."),
])
def test_install_refuses_namespace_and_evidence_changes_without_writes(
    package, change, reason,
):
    paths, _, _, root, manifest = package
    game = paths.game
    if change == "loose":
        make_tree(game, ["game/tl/turkish/user.rpy"])
    elif change == "compiled":
        make_tree(game, ["game/tl/turkish/user.rpyc"])
    elif change == "empty":
        (game / "game/tl/turkish").mkdir(parents=True)
    elif change == "case":
        (game / "game/tl/Turkish").mkdir(parents=True)
    elif change == "approvals":
        with (root / "evidence/approvals.json").open("ab") as stream:
            stream.write(b" ")
    elif change == "runtime":
        manifest["runtime_family"]["evidence_status"] = "runtime"
        (root / "package.json").write_text(json.dumps(manifest), encoding="utf-8")
    elif change in ("bootstrap", "exports"):
        name = "bootstrap.py" if change == "bootstrap" else "exports/__init__.py"
        with (game / "renpy" / name).open("a") as stream:
            stream.write("# changed\n")
    elif change == "py2-runtime":
        (game / "lib/py2-windows-x86_64").mkdir()
    elif change == "no-py3-runtime":
        (game / "lib/py3-windows-x86_64").rename(game / "lib/py3-linux-x86_64")
    elif change == "alternate-base":
        make_tree(game, ["base/update/version.json"])
    elif change == "exe-suffix":
        (game / "Synthetic").mkdir()
    elif change == "gaps":
        manifest["static_evidence_gaps"]["unscanned_compiled_scripts"] = -1
        (root / "package.json").write_text(json.dumps(manifest), encoding="utf-8")
    else:
        pytest.skip("Covered by test_bound_archive_index_and_bytes_are_verified")
    before = tree_state(game)
    result = run_v4(root, "-GameFolder", game, "-ReviewOnly")
    assert result.returncode != 0 and reason in result.stderr, result.stderr
    assert tree_state(game) == before


def test_bound_archive_index_and_bytes_are_verified(tmp_path, stub_world):
    paths = v4_game(tmp_path, stub_world, private=False)
    archive(paths.game / "game/assets.rpa", {"images/a.png": b"png"})
    with ProjectRepository(paths) as repo:
        result = export_install_package(repo, "turkish")
    root = tmp_path / "package"
    with zipfile.ZipFile(result["path"]) as archive_file:
        archive_file.extractall(root)
    manifest = json.loads((root / "package.json").read_bytes())
    assert [a["role"] for a in manifest["archives"]] == ["asset_archive"]
    assert "sha256" not in manifest["archives"][0]
    ok = run_v4(root, "-GameFolder", paths.game, "-ReviewOnly")
    assert ok.returncode == 0, ok.stderr
    archive(paths.game / "game/assets.rpa", {"images/b.png": b"png"})
    changed = run_v4(root, "-GameFolder", paths.game, "-ReviewOnly")
    assert changed.returncode != 0
    assert "Reviewed game archive changed: game/assets.rpa" in changed.stderr


def test_removal_waits_for_sidecars_then_removes_owned_additions_without_pilot(package):
    paths, _, _, root, manifest = package
    install(package)
    first_run(paths.game, manifest)
    after_run = {name: digest for name, digest in originals(paths.game).items()
                 if name in package[1]}
    review_removal = run_v4(root, "-Action", "Remove", "-InstallFolder", paths.game,
                            "-ReviewOnly")
    assert review_removal.returncode == 0, review_removal.stderr
    plan = json.loads(review_removal.stdout)
    assert plan["plan"]["can_remove"] is False and plan["plan"]["format_version"] == 4
    blocked = run_v4(root, "-Action", "Remove", "-InstallFolder", paths.game,
                     "-ReviewedPlanSha256", plan["sha256"])
    assert blocked.returncode != 0 and "sidecars" in blocked.stderr
    assert plan["plan"]["unowned_compiled_sidecars"] == [
        *(entry["path"] + "c" for entry in manifest["payloads"]),
        "game/unitytranslator_language_selector.rpyc",
    ]
    for relative in plan["plan"]["unowned_compiled_sidecars"]:
        (paths.game / relative).unlink()  # Synthetic sidecars only.
    review_removal = run_v4(root, "-Action", "Remove", "-InstallFolder", paths.game,
                            "-ReviewOnly")
    plan = json.loads(review_removal.stdout)
    assert plan["plan"]["created_directories"] == [
        "game/tl", ".unitytranslator", ".unitytranslator/renpy-additive",
    ]
    removed = run_v4(root, "-Action", "Remove", "-InstallFolder", paths.game,
                     "-ReviewedPlanSha256", plan["sha256"])
    assert removed.returncode == 0, removed.stderr
    report = json.loads(removed.stdout)
    assert report["runtime_family_status"] == "static"
    assert set(report["created_directories_retained"]) == {
        ".unitytranslator", ".unitytranslator/renpy-additive",
    }
    assert not (paths.game / "game/tl").exists()
    assert not (paths.game / "Play-Translated.cmd").exists()
    assert (paths.game / manifest["metadata_folder"] / "receipt.json").exists()
    assert all(originals(paths.game)[name] == digest for name, digest in after_run.items())


def test_modified_payload_and_unknown_files_are_preserved(package):
    paths, _, _, root, manifest = package
    install(package)
    payload = paths.game / manifest["payloads"][0]["path"]
    payload.write_bytes(b"User-edited translation")
    review_removal = run_v4(root, "-Action", "Remove", "-InstallFolder", paths.game,
                            "-ReviewOnly")
    removed = run_v4(root, "-Action", "Remove", "-InstallFolder", paths.game,
                     "-ReviewedPlanSha256", json.loads(review_removal.stdout)["sha256"])
    assert removed.returncode == 2, removed.stderr
    assert payload.read_bytes() == b"User-edited translation"
    assert (paths.game / "game/tl").exists()
    unchanged(package)


def test_unverified_receipt_is_removable_but_not_launchable(package):
    paths, _, _, root, manifest = package
    install(package)
    receipt_path = paths.game / manifest["metadata_folder"] / "receipt.json"
    receipt = json.loads(receipt_path.read_bytes())
    receipt["status"] = "installed_unverified"
    receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
    launch = run_v4(paths.game / manifest["metadata_folder"], "-Action", "Launch",
                    "-ReviewOnly")
    assert launch.returncode != 0 and "Installation game identity mismatch." in launch.stderr
    review_removal = run_v4(root, "-Action", "Remove", "-InstallFolder", paths.game,
                            "-ReviewOnly")
    assert review_removal.returncode == 0, review_removal.stderr
    removed = run_v4(root, "-Action", "Remove", "-InstallFolder", paths.game,
                     "-ReviewedPlanSha256", json.loads(review_removal.stdout)["sha256"])
    assert removed.returncode == 0, removed.stderr
    assert not (paths.game / "Play-Translated.cmd").exists()


def test_pilot_switch_is_refused_for_format_three_packages(tmp_path):
    from test_renpy_package import package as format_three  # noqa: F401

    paths, _ = fixture(tmp_path)
    (paths.game / "Synthetic.exe").write_bytes(b"never executed")
    extract_to_project(paths, "game/script.rpy")
    with ProjectRepository(paths) as repo:
        approve(repo, "Display", "Ekran")
        result = export_install_package(repo, "turkish")
    root = tmp_path / "format-3"
    with zipfile.ZipFile(result["path"]) as archive_file:
        archive_file.extractall(root)
    assert json.loads((root / "package.json").read_bytes())["format_version"] == 3
    refused = run_v4(root, "-GameFolder", paths.game, "-ReviewOnly", "-Pilot")
    assert refused.returncode != 0 and "-Pilot switch applies only" in refused.stderr


def test_session_route_and_package_report_family_and_progress(world):
    import asyncio

    from unitytranslator.application import ApplicationSession

    events = []

    async def run():
        session = ApplicationSession(progress=events.append)
        try:
            opened = await session.dispatch(
                "open", {"project": str(world.project), "existing_only": True},
            )
            data = {"project_id": opened["project_id"], "language": "turkish"}
            route = await session.dispatch("renpy_package_route", data)
            refused = await session.dispatch("renpy_package_route", {**data, "language": "t r"})
            packaged = await session.dispatch("renpy_package", data)
            return opened, route, refused, packaged
        finally:
            await session.close()

    opened, route, refused, packaged = asyncio.run(run())
    assert route == {
        "project_id": opened["project_id"], "language": "turkish", "available": True,
        "format": 4, "family": "renpy-8.3-tl-v1", "evidence_status": "static",
        "installation_route": "pilot-on-copy", "approvals": 2,
        "version_evidence": "8.3.6.25022803",
    }
    assert refused["available"] is False and refused["reason"]
    assert packaged["package_format"] == 4 and packaged["runtime_family_status"] == "static"
    assert [e["stage"] for e in events if e.get("kind") == "renpy_package"] == [
        "approvals", "engine", "namespace", "native", "inputs", "zip", "verify",
    ]


def test_desktop_states_family_and_pilot_route_before_and_after_packaging(world):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    from test_ui import wait_for

    from unitytranslator.ui.i18n import tr
    from unitytranslator.ui.window import MainWindow

    app = QApplication.instance()
    window = MainWindow()
    results, errors = {}, []
    window.bridge.failed.disconnect(window.failed)
    window.bridge.failed.connect(lambda command, error: errors.append((command, error)))
    window.bridge.completed.connect(lambda command, result: results.update({command: result}))
    window.game_path.setText(str(world.game))
    window.project_path.setText(str(world.project))
    window.open_project()
    try:
        wait_for(app, lambda: window.renpy_available and window.review_model.rowCount() > 0)
        window.renpy_language.setText("turkish")
        wait_for(app, lambda: "renpy_package_route" in results)
        # Catalog texts follow the system language; compare with the localized message.
        assert window.renpy_route_label.text() == tr(
            "Installation ZIP: format 4, runtime family {family}, static engine evidence. "
            "Installing is a pilot on a full copy of the game folder; keep the original "
            "untouched.",
            family="renpy-8.3-tl-v1",
        )
        window.renpy_package_button.click()
        wait_for(app, lambda: "renpy_package" in results)
        status = window.export_status.toPlainText()
        assert "renpy-8.3-tl-v1" in status and "PILOT" in status and not errors
        assert tr(
            "In game, Alt+L switches between the original, untranslated script language and "
            "{language}; it is based on engine source only and has not been tested in a "
            "running game yet. Ren'Py remembers the choice for normal launches; "
            "Play-Translated.cmd selects {language} again whenever Ren'Py restarts the game "
            "(start, return to the main menu, end of the game), after each load and on "
            "replay. Switch back with Alt+L and close the game before removing the patch.",
            language="turkish",
        ) in status
    finally:
        window.close()
        wait_for(app, lambda: window.backend_closed)


def test_background_route_failure_sets_the_label_without_a_dialog(monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication, QMessageBox

    from unitytranslator.application import EXPORT_STATE
    from unitytranslator.ui.i18n import localize, tr
    from unitytranslator.ui.window import MainWindow

    QApplication.instance() or QApplication([])
    window = MainWindow()
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: pytest.fail("modal dialog"))
    try:
        window.renpy_route_label.setText(tr("Checking the Ren'Py runtime family…"))
        window.failed("renpy_package_route", EXPORT_STATE)
        assert window.renpy_route_label.text() == tr(
            "Installation ZIP unavailable: {p0}", p0=localize(EXPORT_STATE),
        )
    finally:
        window.close()


# Review round 2 --------------------------------------------------------------------------
STORE_FALSE_POSITIVES = [
    "default persistent.Language = None",
    "init python:\n    self.Language = lang",
    "init python:\n    tooltip(Language='en')",
    "init python:\n    show(dict(Language=1, other=2))",
    "init python:\n    if config.new_translate_order:\n        pass",
    "init python:\n    value = config.defer_tl_scripts == True",
    "init python:\n    Language == other",
]
STORE_REFUSALS = [
    ("define config.new_translate_order = False", 1),
    ("init python:\n    config.defer_tl_scripts = True", 2),
    ("$ Language = None", 1),
    ("init python:\n    store.Language = None", 2),
    ("init python:\n    renpy.store._init_language = None", 2),
    ("init python:\n    f(x); _set_script_version = None", 2),
    ("init python:\n    class Language(object):\n        pass", 2),
    ("init python:\n    renpy.change_language = None", 2),
]


def scan_game(tmp_path, files):
    game = tmp_path / ("scan-" + sha256(repr(files).encode()).hexdigest()[:10])
    for relative, text in files.items():
        path = game / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return script_inventory(game, "turkish", covered={})


def test_store_patterns_ignore_attributes_keywords_reads_and_plain_modules(tmp_path):
    for text in STORE_FALSE_POSITIVES:
        assert scan_game(tmp_path, {"game/script.rpy": text + "\n"})["inputs"]
    # Plain modules are imported into their own namespace: store names cannot rebind there.
    module = "class Language:\n    pass\n_init_language = None\n"
    found = scan_game(tmp_path, {"game/script.rpy": "label start:\n    return\n",
                                 "game/python-packages/lib.py": module})
    assert found["inputs"]["game/python-packages/lib.py"]["role"] == "python_module"
    for text, line in STORE_REFUSALS:
        with pytest.raises(Diagnostic, match=f"game/script.rpy:{line}"):
            scan_game(tmp_path, {"game/script.rpy": text + "\n"})
    # Engine writes refuse in plain modules too.
    with pytest.raises(Diagnostic, match="game/lib.py:2"):
        scan_game(tmp_path, {"game/lib.py": "import renpy\nrenpy.change_language = None\n"})


def test_launch_executable_ignores_uninstallers_and_refuses_ambiguous_pairs(tmp_path):
    from unitytranslator.renpy_script_inputs import launch_executable

    (tmp_path / "Game.exe").write_bytes(b"never executed")
    (tmp_path / "unins000.exe").write_bytes(b"never executed")
    with pytest.raises(ValueError, match="one unambiguous root game executable"):
        launch_executable(tmp_path)
    (tmp_path / "Game.py").write_bytes(b"raise RuntimeError('NEVER EXECUTE')")
    assert launch_executable(tmp_path).name == "Game.exe"
    (tmp_path / "Other.exe").write_bytes(b"never executed")
    (tmp_path / "Other.py").write_bytes(b"raise RuntimeError('NEVER EXECUTE')")
    with pytest.raises(ValueError, match="one unambiguous root game executable"):
        launch_executable(tmp_path)
    alone = tmp_path / "alone"
    alone.mkdir()
    (alone / "Solo.exe").write_bytes(b"never executed")
    with pytest.raises(Diagnostic, match="root launcher script: Solo.py"):
        launch_executable(alone)


def test_uninstaller_exe_beside_the_game_keeps_the_format_four_route(world):
    (world.game / "unins000.exe").write_bytes(b"Inno uninstaller stand-in; never executed")
    with ProjectRepository(world) as repo:
        assert install_route(repo, "turkish")["executable"] == "Synthetic.exe"
        result = export_install_package(repo, "turkish")
    with zipfile.ZipFile(result["path"]) as archive_file:
        manifest = json.loads(archive_file.read("package.json"))
    assert manifest["game_executable"] == "Synthetic.exe"
    assert "unins000" not in json.dumps(manifest)


def test_asset_archives_are_bound_by_index_without_reading_them_in_full(world, monkeypatch):
    from unitytranslator import renpy_script_inputs

    archive(world.game / "game/images.rpa", {"images/bg.png": b"png" * 1000})
    archive(world.game / "game/scripts.rpa", {"lib/opts.py": b"VALUE = 1\n"})
    hashed = []
    real = renpy_script_inputs._hash

    def counting(path, **kwargs):
        hashed.append(Path(path).name)
        return real(path, **kwargs)

    monkeypatch.setattr(renpy_script_inputs, "_hash", counting)
    with ProjectRepository(world) as repo:
        result = export_install_package(repo, "turkish")
    assert "images.rpa" not in hashed and hashed.count("scripts.rpa") == 3
    with zipfile.ZipFile(result["path"]) as archive_file:
        manifest = json.loads(archive_file.read("package.json"))
    roles = {entry["path"]: entry for entry in manifest["archives"]}
    assert roles["game/images.rpa"]["role"] == "asset_archive"
    assert "sha256" not in roles["game/images.rpa"]
    assert roles["game/scripts.rpa"]["sha256"] == hash_file(world.game / "game/scripts.rpa")


CULTURE_NAMES = [
    "game/scr\u00adipt.rpy",  # soft hyphen beside the reviewed game/script.rpy
    "game/scr\u200dipt.rpy",  # zero-width joiner
    "game/scr\u0130pt.rpy",  # dotted capital I: equal to 'i' under tr-TR ignore-case
]


@pytest.mark.parametrize("name", [*CULTURE_NAMES, "namespace"],
                         ids=["soft-hyphen", "zwj", "dotted-i", "namespace"])
def test_launch_refuses_scripts_that_differ_only_by_ignorable_or_culture_folded_code_points(
    package, name,
):
    paths, _, _, _, manifest = package
    install(package)
    if name == "namespace":
        name = manifest["payloads"][0]["path"][:-4] + "\u00ad.rpy"
    added = paths.game / name
    added.write_text("init -999 python:\n    renpy.change_language = None\n", encoding="utf-8")
    launch = run_v4(paths.game / manifest["metadata_folder"], "-Action", "Launch", "-ReviewOnly")
    assert launch.returncode != 0, launch.stdout
    assert ("Unreviewed game script" in launch.stderr
            or "namespace already contains" in launch.stderr), launch.stderr


def test_install_refuses_culture_equal_names_and_accepts_ordinally_distinct_inputs(
    tmp_path, stub_world,
):
    paths = v4_game(tmp_path, stub_world, private=False)
    (paths.game / "game/i.rpy").write_text("label i_label:\n    return\n", encoding="utf-8")
    (paths.game / "game/\u0130.rpy").write_text("label dotted:\n    return\n", encoding="utf-8")
    extract_to_project(paths, "game/script.rpy")
    with ProjectRepository(paths) as repo:
        result = export_install_package(repo, "turkish")
    root = tmp_path / "package"
    with zipfile.ZipFile(result["path"]) as archive_file:
        archive_file.extractall(root)
    manifest = json.loads((root / "package.json").read_bytes())
    bound = {entry["path"] for entry in manifest["script_inputs"]}
    assert {"game/i.rpy", "game/\u0130.rpy"} <= bound
    # Both names are bound separately; a culture-aware table would call them one key.
    ok = run_v4(root, "-GameFolder", paths.game, "-ReviewOnly")
    assert ok.returncode == 0, ok.stderr
    for name in CULTURE_NAMES:
        added = paths.game / name
        added.write_text("label x:\n    return\n", encoding="utf-8")
        refused = run_v4(root, "-GameFolder", paths.game, "-ReviewOnly")
        assert refused.returncode != 0 and "Unreviewed game script" in refused.stderr, name
        added.unlink()


def test_a_file_in_place_of_a_patch_folder_refuses_at_review(package):
    paths, _, _, root, _ = package
    (paths.game / ".unitytranslator").write_bytes(b"user file")
    before = tree_state(paths.game)
    result = run_v4(root, "-GameFolder", paths.game, "-ReviewOnly")
    assert result.returncode != 0
    assert "A patch folder exists as a file: .unitytranslator" in result.stderr
    assert tree_state(paths.game) == before


def test_failed_installation_start_removes_the_folders_it_created(package):
    paths, _, _, root, _ = package
    if os.name != "nt":
        pytest.skip("Windows ACLs required")
    existing = paths.game / ".unitytranslator"
    existing.mkdir()
    plan = review(package)
    assert plan["plan"]["created_directories"] == ["game/tl", ".unitytranslator/renpy-additive"]
    before = tree_state(paths.game)
    # Deny creating subfolders in the existing folder (synthetic test tree only).
    subprocess.run(["icacls", str(existing), "/deny", "*S-1-1-0:(AD)"], check=True,
                   capture_output=True)
    try:
        failed = run_v4(root, "-GameFolder", paths.game, "-Pilot",
                        "-ReviewedPlanSha256", plan["sha256"], stdin="PILOT\n")
    finally:
        subprocess.run(["icacls", str(existing), "/remove:d", "*S-1-1-0"], check=True,
                       capture_output=True)
    assert failed.returncode != 0
    assert not (paths.game / "game/tl").exists()
    assert {k for k in tree_state(paths.game) if k != "."} == {k for k in before if k != "."}
    _, installed = install(package)
    assert installed["status"] == "installed"
    unchanged(package)


def test_receipt_precedes_the_post_check_and_launch_needs_its_result(package):
    paths, _, _, root, manifest = package
    install(package)
    metadata = paths.game / manifest["metadata_folder"]
    check = json.loads((metadata / "post-check.json").read_bytes())
    assert check["status"] == "verified" and check["format_version"] == 4
    assert check["receipt_sha256"] == hash_file(metadata / "receipt.json")
    # An interrupted check leaves the receipt but no result: removable, not launchable.
    (metadata / "post-check.json").unlink()
    launch = run_v4(metadata, "-Action", "Launch", "-ReviewOnly")
    assert launch.returncode != 0
    assert "post-installation check did not complete" in launch.stderr
    (metadata / "post-check.json").write_text(json.dumps({**check, "status": "failed"}))
    launch = run_v4(metadata, "-Action", "Launch", "-ReviewOnly")
    assert launch.returncode != 0 and "check did not pass" in launch.stderr
    review_removal = run_v4(root, "-Action", "Remove", "-InstallFolder", paths.game,
                            "-ReviewOnly")
    assert review_removal.returncode == 0, review_removal.stderr
    removed = run_v4(root, "-Action", "Remove", "-InstallFolder", paths.game,
                     "-ReviewedPlanSha256", json.loads(review_removal.stdout)["sha256"])
    assert removed.returncode == 0, removed.stderr
    assert not (paths.game / "Play-Translated.cmd").exists()


def test_missing_receipt_is_reported_and_nothing_is_removed(package):
    paths, _, _, root, manifest = package
    install(package)
    (paths.game / manifest["metadata_folder"] / "receipt.json").unlink()
    before = tree_state(paths.game)
    removal = run_v4(root, "-Action", "Remove", "-InstallFolder", paths.game, "-ReviewOnly")
    assert removal.returncode != 0 and "No installation receipt" in removal.stderr
    assert tree_state(paths.game) == before


def test_route_check_runs_once_per_project_language_and_approval_state():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from unitytranslator.ui.window import MainWindow

    QApplication.instance() or QApplication([])
    window = MainWindow()
    try:
        window.renpy_available = True
        window.current_project_id = "p"
        window.project_totals = {"approved": 0}
        window.renpy_language.setText("turkish")
        assert window.renpy_route_timer.isActive()
        window.renpy_route_timer.stop()
        window.renpy_route_label.setText("route result")
        for approved in (0, 0):
            window.project_totals = {"approved": approved}
            window.update_renpy_actions()  # A page load after an edit.
            assert not window.renpy_route_timer.isActive()
            assert window.renpy_route_label.text() == "route result"
        window.project_totals = {"approved": 1}
        window.update_renpy_actions()  # The first approval can change the route.
        assert window.renpy_route_timer.isActive()
        window.renpy_route_timer.stop()
        window.project_totals = {"approved": 2}
        window.update_renpy_actions()
        assert not window.renpy_route_timer.isActive()
        window.renpy_language.setText("german")
        assert window.renpy_route_timer.isActive()
    finally:
        window.renpy_route_timer.stop()
        window.close()


def test_failed_package_replaces_the_progress_stage(monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication, QMessageBox

    from unitytranslator.ui.i18n import tr
    from unitytranslator.ui.window import MainWindow

    QApplication.instance() or QApplication([])
    window = MainWindow()
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: None)
    try:
        window.current_project_id = "p"
        window.on_progress({"kind": "renpy_package", "project_id": "p", "stage": "namespace"})
        assert window.export_status.toPlainText() == tr(
            "Checking game scripts and the target language namespace…"
        )
        window.failed("renpy_package", "Game scripts already contain translate turkish blocks")
        assert window.export_status.toPlainText() == tr(
            "Installation ZIP unavailable: {p0}",
            p0="Game scripts already contain translate turkish blocks",
        )
    finally:
        window.close()


# Review round 3 --------------------------------------------------------------------------
STORE_LITERAL_FALSE_POSITIVES = [
    'label a:\n    e "Set Language = English"',
    'screen s():\n    text "Language = [persistent.lang]"',
    "init python:\n    x = dict(\n        Language=1,\n    )",
    "init python:\n    show(\n        'a', _init_language = 1)",
    'init python:\n    """\n    Language = documented\n    """',
    'label a:\n    e "First line\n    Language = second line"',
    "init python:\n    note = 'it\\'s (open'  # Language = comment",
]
STORE_LITERAL_REFUSALS = [
    ("init python:\n    x = (1)\n    Language = 2", 3),
    ('init python:\n    s = "a("\n    Language = 2', 3),
    ("init python:\n    s = \"it's\"\n    _init_language = None", 3),
    ('init python:\n    x = """(\n    """\n    Language = 2', 4),
]


def test_store_names_in_literals_comments_and_continuation_lines_rebind_nothing(tmp_path):
    for text in STORE_LITERAL_FALSE_POSITIVES:
        assert scan_game(tmp_path, {"game/script.rpy": text + "\n"})["inputs"]
    for text, line in STORE_LITERAL_REFUSALS:
        with pytest.raises(Diagnostic, match=f"game/script.rpy:{line}"):
            scan_game(tmp_path, {"game/script.rpy": text + "\n"})


def test_top_level_code_follows_renpy_logical_lines():
    from unitytranslator.renpy_script_inputs import top_level_code

    text = 'a = f(\n  b)\nc = "x\ny" # z\n\'\'\'q\n\'\'\' d'
    mask = "".join("1" if flag else "." for flag in top_level_code(text))
    assert mask == "11111" "......" "11111" "....." "1" "..." "1" "........" "11"


def test_plain_modules_refuse_store_qualified_bindings(tmp_path):
    for line in ("store.Language = MyLanguage", "renpy.store._init_language = f",
                 "store . add_string_translation = f"):
        with pytest.raises(Diagnostic, match="game/mods/x/patch.py:2"):
            scan_game(tmp_path, {"game/script.rpy": "label start:\n    return\n",
                                 "game/mods/x/patch.py": "import store\n" + line + "\n"})
    module = 'import store\nnote = "store.Language = 1"\nLanguage = None\nx.store.Language = 1\n'
    found = scan_game(tmp_path, {"game/script.rpy": "label start:\n    return\n",
                                 "game/mods/x/patch.py": module})
    assert found["inputs"]["game/mods/x/patch.py"]["role"] == "python_module"
    game = tmp_path / "archive-module-store"
    (game / "game").mkdir(parents=True)
    (game / "game/script.rpy").write_text("label start:\n    return\n", encoding="utf-8")
    archive(game / "game/mods.rpa", {"lib/patch.py": b"import store\nstore.Language = X\n"})
    with pytest.raises(Diagnostic, match="game/mods.rpa:lib/patch.py:2"):
        script_inventory(game, "turkish", covered={})


@pytest.mark.parametrize("line", [
    "renpy.ast.TranslateSay.execute = custom_execute",
    "renpy.parser.translate_statement = f",
    "renpy.bootstrap.bootstrap = f",
    "renpy . ast . Translate . execute = f",
    "renpy.ast = None",
    "renpy.exports.loaderexports.loadable = f",
])
def test_writes_into_contracted_engine_modules_refuse(tmp_path, line):
    with pytest.raises(Diagnostic, match="game/script.rpy:2"):
        scan_game(tmp_path, {"game/script.rpy": "init python:\n    " + line + "\n"})
    with pytest.raises(Diagnostic, match="game/lib.py:2"):
        scan_game(tmp_path, {"game/lib.py": "import renpy\n" + line + "\n"})


def test_contract_files_add_their_modules_and_substitutions_stay_reported(tmp_path):
    from unitytranslator.renpy_script_inputs import contract_modules

    modules = contract_modules(["renpy/display/core.py", "renpy/exports/__init__.py",
                                "renpy/substitutions.py", "renpy/common/00start.rpy",
                                "root-launcher.py"])
    assert "display.core" in modules and "exports" in modules
    assert "substitutions" not in modules and "ast" in modules
    game = tmp_path / "contract-module"
    (game / "game").mkdir(parents=True)
    (game / "game/script.rpy").write_text(
        "init python:\n    renpy.display.core.Interface.x = 1\n"
        "    value = renpy.ast.Translate\n    renpy.substitutions.substitute = f\n",
        encoding="utf-8",
    )
    found = script_inventory(game, "turkish", covered={})
    assert [entry["target"] for entry in found["overrides"]] == ["renpy.substitutions.substitute"]
    with pytest.raises(Diagnostic, match="game/script.rpy:2"):
        script_inventory(game, "turkish", covered={},
                         contract_files=["renpy/display/core.py"])


def test_package_passes_the_family_contract_files_to_the_scan(world, monkeypatch):
    from unitytranslator import renpy_package

    seen = []
    real = renpy_package.script_inventory

    def spy(*args, **kwargs):
        seen.append(set(kwargs["contract_files"]))
        return real(*args, **kwargs)

    monkeypatch.setattr(renpy_package, "script_inventory", spy)
    with ProjectRepository(world) as repo:
        export_install_package(repo, "turkish")
    files = {c["file"] for c in load_family_table()["families"][0]["contracts"]}
    assert seen and all(value == files for value in seen)


WRITE_FAILURE_HARNESS = r"""
param([string]$Resources, [string]$Work, [string]$Mode, [int]$FailAt, [string]$Names,
      [switch]$Hold)
$ErrorActionPreference = 'Stop'
. (Join-Path $Resources 'recipient-core.ps1')
Add-Type -TypeDefinition @'
using System; using System.IO;
// Journal stand-in: writes each record durably, then reports a full disk once.
public class FaultStream : Stream {
  FileStream inner; int count; int failAt;
  public FaultStream(FileStream s,int n){inner=s;failAt=n;}
  public override void Write(byte[] b,int o,int c){
    inner.Write(b,o,c); inner.Flush(true);
    if(++count==failAt) throw new IOException("There is not enough space on the disk.");
  }
  public void Flush(bool d){ inner.Flush(d); }
  public override void Flush(){ inner.Flush(); }
  protected override void Dispose(bool d){ if(d) inner.Dispose(); base.Dispose(d); }
  public override bool CanRead{get{return false;}}
  public override bool CanSeek{get{return false;}}
  public override bool CanWrite{get{return true;}}
  static Exception No(){ return new NotSupportedException(); }
  public override long Length{get{throw No();}}
  public override long Position{get{throw No();}set{throw No();}}
  public override int Read(byte[] b,int o,int c){throw No();}
  public override long Seek(long o,SeekOrigin s){throw No();}
  public override void SetLength(long v){throw No();}
}
'@
# The exact installer functions, taken from the bundled v4 script by the parser.
$tokens = $null; $errors = $null
$source = Join-Path $Resources 'renpy-additive-v4.ps1'
$tree = [Management.Automation.Language.Parser]::ParseFile($source, [ref]$tokens, [ref]$errors)
$wanted = @('V4Eq', 'V4In', 'V4WriteNew', 'V4DropPending', 'V4Rollback', 'V4Incomplete')
$isFunction = { param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] }
foreach ($node in $tree.FindAll($isFunction, $true)) {
    if ($wanted -contains $node.Name) { Invoke-Expression $node.Extent.Text }
}
$script:v4Pending = $null
$target = Checked $Work
[void][IO.Directory]::CreateDirectory((Join-Path $target 'game'))
$package = [pscustomobject]@{metadata_folder='.unitytranslator/renpy-additive/pkg'}
$made = [Collections.Generic.List[object]]::new()
$folders = @('.unitytranslator', '.unitytranslator/renpy-additive',
             '.unitytranslator/renpy-additive/pkg', 'game/tl', 'game/tl/turkish')
foreach ($relative in $folders) {
    $path = Confined $target $relative
    NeedDirectory ([IO.Path]::GetDirectoryName($path))
    [RecipientIdentity]::NewDirectory($path); NeedDirectory $path
    $identity = [RecipientIdentity]::ReadHandle($script:directoryGuards[$path])
    $made.Add(@($path, $identity, $relative))
}
$journalPath = Confined $target ($package.metadata_folder+'/install-journal.jsonl')
$real = [IO.File]::Open($journalPath, 'CreateNew', 'Write', 'Read')
$journalIdentity = [RecipientIdentity]::ReadHandle($real.SafeFileHandle)
$script:journalStream = [FaultStream]::new($real, $FailAt)
$encoding = [Text.UTF8Encoding]::new($false)
$files = @(); $failed = $null
foreach ($relative in $Names.Split(',')) {
    try { $files += V4WriteNew $relative $encoding.GetBytes('content of '+$relative) }
    catch { $failed = $relative; break }
}
$held = $null
if ($Hold) { $held = [IO.File]::Open((Confined $target $failed), 'Open', 'Read', 'ReadWrite') }
$out = [ordered]@{failed=$failed}
if ($Mode -eq 'start') {
    $out.retained = @(V4Rollback $made $files $journalPath $journalIdentity)
} else {
    $receipt = [ordered]@{format_version=4;status='installing';files=@($files)}
    $out.recorded = V4Incomplete $receipt ($package.metadata_folder+'/receipt.json')
    $script:journalStream.Dispose(); $script:journalStream = $null
}
if ($null -ne $held) { $held.Dispose() }
foreach ($handle in $script:directoryGuards.Values) { $handle.Dispose() }
$entries = Get-ChildItem -LiteralPath $target -Recurse -Force | ForEach-Object {
    $_.FullName.Substring($target.Length+1).Replace('\', '/')
}
$out.tree = @($entries | Sort-Object)
$receiptPath = Confined $target ($package.metadata_folder+'/receipt.json')
foreach ($pair in @(@('journal', $journalPath), @('receipt', $receiptPath))) {
    $out[$pair[0]] = $null
    if (Test-Path -LiteralPath $pair[1]) { $out[$pair[0]] = [IO.File]::ReadAllText($pair[1]) }
}
Write-Output ($out | ConvertTo-Json -Depth 8 -Compress)
"""
META = ".unitytranslator/renpy-additive/pkg"


def flat(text: str) -> str:
    """Console output without the line breaks PowerShell inserts at the window width."""
    return text.replace("\r", "").replace("\n", "")


PROOFS = [META + "/install-start.json", META + "/reviewed-plan.json"]
PAYLOADS = ["game/tl/turkish/ut_a_0001.rpy", "game/tl/turkish/ut_a_0002.rpy"]


def write_failure(tmp_path, mode, hold):
    powershell = shutil.which("powershell.exe")
    if sys.platform != "win32" or powershell is None:
        pytest.skip("Windows PowerShell required for native recipient checks")
    harness = tmp_path / "write-failure-harness.ps1"
    harness.write_text(WRITE_FAILURE_HARNESS, encoding="utf-8-sig")
    names = PROOFS if mode == "start" else PROOFS + PAYLOADS
    work = tmp_path / f"write-failure-{mode}-{hold}"
    args = [powershell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(harness),
            "-Resources", str(ADDON.parent), "-Work", str(work), "-Mode", mode,
            "-FailAt", str(len(names)), "-Names", ",".join(names)]
    result = subprocess.run(args + (["-Hold"] if hold else []), capture_output=True,
                            text=True, encoding="utf-8", errors="replace", timeout=180,
                            check=False)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1]), result.stdout + result.stderr


def test_failed_start_write_removes_its_file_or_keeps_the_journal_that_lists_it(tmp_path):
    clean, _ = write_failure(tmp_path, "start", False)
    assert clean["failed"] == PROOFS[1] and clean["retained"] == []
    assert clean["tree"] == ["game"] and clean["journal"] is None
    kept, _ = write_failure(tmp_path, "start", True)
    assert kept["retained"][:2] == [PROOFS[1], META + "/install-journal.jsonl"]
    assert PROOFS[1] in kept["tree"] and PROOFS[0] not in kept["tree"]
    assert '"path":"' + PROOFS[1] + '"' in kept["journal"].replace(" ", "")
    assert "game/tl" not in kept["tree"]


def test_failed_payload_write_is_removed_or_recorded_as_partial(tmp_path):
    clean, warnings = write_failure(tmp_path, "payload", False)
    assert clean["failed"] == PAYLOADS[1] and clean["recorded"] is True
    assert PAYLOADS[1] not in clean["tree"] and PAYLOADS[0] in clean["tree"]
    receipt = json.loads(clean["receipt"])
    assert receipt["status"] == "incomplete" and receipt["partial_files"] == []
    assert [entry["path"] for entry in receipt["files"]] == PROOFS + PAYLOADS[:1]
    kept, warnings = write_failure(tmp_path, "payload", True)
    receipt = json.loads(kept["receipt"])
    assert PAYLOADS[1] in kept["tree"]
    assert [entry["path"] for entry in receipt["partial_files"]] == [PAYLOADS[1]]
    assert receipt["partial_files"][0]["identity"]
    assert "A partly written file stays: " + PAYLOADS[1] in flat(warnings)


def test_remove_deletes_a_partial_file_by_identity_and_names_unknown_entries(package):
    paths, _, _, root, manifest = package
    install(package)
    metadata = paths.game / manifest["metadata_folder"]
    receipt_path = metadata / "receipt.json"
    receipt = json.loads(receipt_path.read_bytes())
    payload = manifest["payloads"][0]["path"]
    entry = next(item for item in receipt["files"] if item["path"] == payload)
    partial = {"path": payload, "identity": entry["identity"]}
    receipt_path.write_text(json.dumps({**receipt, "partial_files": [partial]}), encoding="utf-8")
    refused = run_v4(root, "-Action", "Remove", "-InstallFolder", paths.game, "-ReviewOnly")
    assert refused.returncode != 0 and "Receipt claims an unowned file." in refused.stderr
    receipt["files"].remove(entry)
    receipt_path.write_text(json.dumps({**receipt, "status": "incomplete",
                                        "partial_files": [partial]}), encoding="utf-8")
    with (paths.game / payload).open("r+b") as stream:  # Same file, truncated in place.
        stream.truncate(5)
    extra = paths.game / "game/tl/turkish/extra.rpy"
    extra.write_text("label extra_user:\n    return\n", encoding="utf-8")
    review_removal = run_v4(root, "-Action", "Remove", "-InstallFolder", paths.game,
                            "-ReviewOnly")
    assert review_removal.returncode == 0, review_removal.stderr
    plan = json.loads(review_removal.stdout)
    assert [item["path"] for item in plan["plan"]["partial_files"]] == [payload]
    removed = run_v4(root, "-Action", "Remove", "-InstallFolder", paths.game,
                     "-ReviewedPlanSha256", plan["sha256"])
    assert removed.returncode == 2, removed.stderr
    report = json.loads(removed.stdout)
    assert report["status"] == "partial_removal_unknown_entries_retained"
    assert report["unknown_entries_retained"] == ["game/tl/turkish/extra.rpy"]
    assert report["changed_files_preserved"] == []
    assert not (paths.game / payload).exists() and extra.exists()
    assert "newly exported ZIP" in report["reinstall"]
    unchanged(package)


def test_receipt_target_case_differences_still_launch_and_remove(package):
    paths, _, _, root, manifest = package
    typed = str(paths.game.parent / paths.game.name.swapcase())
    assert typed != str(paths.game) and Path(typed).is_dir()
    reviewed = run_v4(root, "-GameFolder", typed, "-ReviewOnly")
    assert reviewed.returncode == 0, reviewed.stderr
    installed = run_v4(root, "-GameFolder", typed, "-Pilot", "-ReviewedPlanSha256",
                       json.loads(reviewed.stdout)["sha256"], stdin="PILOT\n")
    assert installed.returncode == 0, installed.stderr
    metadata = paths.game / manifest["metadata_folder"]
    assert json.loads((metadata / "receipt.json").read_bytes())["target"] == typed
    launch = run_v4(metadata, "-Action", "Launch", "-ReviewOnly")
    assert launch.returncode == 0, launch.stderr
    review_removal = run_v4(root, "-Action", "Remove", "-InstallFolder", paths.game,
                            "-ReviewOnly")
    assert review_removal.returncode == 0, review_removal.stderr
    removed = run_v4(root, "-Action", "Remove", "-InstallFolder", paths.game,
                     "-ReviewedPlanSha256", json.loads(review_removal.stdout)["sha256"])
    assert removed.returncode == 0, removed.stderr
    assert not (paths.game / "Play-Translated.cmd").exists()


def test_reinstalling_the_same_zip_after_removal_asks_for_a_new_export(package):
    paths, _, _, root, manifest = package
    install(package)
    metadata = paths.game / manifest["metadata_folder"]
    (metadata / "post-check.json").unlink()
    launch = run_v4(metadata, "-Action", "Launch", "-ReviewOnly")
    assert launch.returncode != 0
    assert "newly exported ZIP" in flat(launch.stderr)
    review_removal = run_v4(root, "-Action", "Remove", "-InstallFolder", paths.game,
                            "-ReviewOnly")
    removed = run_v4(root, "-Action", "Remove", "-InstallFolder", paths.game,
                     "-ReviewedPlanSha256", json.loads(review_removal.stdout)["sha256"])
    assert removed.returncode == 0, removed.stderr
    again = run_v4(root, "-GameFolder", paths.game, "-ReviewOnly")
    assert again.returncode != 0
    message = flat(again.stderr)
    assert "already installed into this game folder" in message
    assert "newly exported ZIP" in message
    readme = (root / "README.txt").read_text(encoding="ascii")
    assert "needs a newly exported ZIP" in readme


def test_route_check_reruns_after_a_failure_and_route_input_changes(monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication, QMessageBox

    from unitytranslator.application import EXPORT_STATE
    from unitytranslator.ui.window import ROUTE_INPUT_COMMANDS, MainWindow

    QApplication.instance() or QApplication([])
    window = MainWindow()
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: pytest.fail("modal dialog"))
    monkeypatch.setattr(window.page_controllers, "handler", lambda command: None)
    try:
        window.renpy_available = True
        window.current_project_id = "p"
        window.project_totals = {"approved": 1}
        window.renpy_language.setText("turkish")
        window.renpy_route_timer.stop()
        window.update_renpy_actions()
        assert not window.renpy_route_timer.isActive()
        window.failed("renpy_package_route", EXPORT_STATE)  # Extraction was running.
        window.update_renpy_actions()  # The page load after extraction finished.
        assert window.renpy_route_timer.isActive()
        assert {"extract", "editor_draft_put", "editor_draft_commit",
                "editor_draft_discard"} <= ROUTE_INPUT_COMMANDS
        for command in sorted(ROUTE_INPUT_COMMANDS):
            window.renpy_route_timer.stop()
            window.update_renpy_actions()
            assert not window.renpy_route_timer.isActive()
            window.completed(command, {"project_id": "p"})
            window.update_renpy_actions()
            assert window.renpy_route_timer.isActive(), command
    finally:
        window.renpy_route_timer.stop()
        window.close()


# Fail fast (Q7) ---------------------------------------------------------------------------
def no_inventory(*args, **kwargs):
    raise AssertionError("Game inputs must not be hashed after a failed database preflight.")


@pytest.mark.parametrize("change", ["approval", "format"])
def test_database_refusals_precede_the_input_inventory(world, monkeypatch, change):
    from unitytranslator.renpy_export import export_preflighted

    with ProjectRepository(world) as repo:
        if change == "approval":
            repo.db.execute("UPDATE work_items SET approved_source=NULL WHERE status='approved'")
        else:
            repo.db.execute("UPDATE translation_revisions SET text='[injected()]'")
        repo.db.commit()
        with pytest.raises(ValueError) as full:
            export_preflighted(repo, "turkish")
        monkeypatch.setattr("unitytranslator.renpy_package.script_inventory", no_inventory)
        monkeypatch.setattr("unitytranslator.renpy_package.export_preflighted", never_export)
        with pytest.raises(ValueError) as early:
            export_install_package(repo, "turkish")
    assert str(early.value) == str(full.value) == (
        "Native export approval, revision or protected format changed."
    )
    assert not list(world.project.glob("exports/*renpy*"))
    assert not list(world.project.glob("exports/.pending-*"))


@pytest.mark.parametrize(("relative", "message"), [
    ("game/script.rpy", "Native source snapshot content is stale; extract locally again."),
    ("game/extra.rpy", "Native source set changed; extract and review again before exporting."),
])
def test_a_game_update_after_extraction_refuses_before_native_staging(
    world, monkeypatch, relative, message,
):
    from unitytranslator import renpy_export
    from unitytranslator.renpy_export import export_preflighted

    with (world.game / relative).open("a", encoding="utf-8") as stream:
        stream.write("# Changed by a game update after extraction.\n")
    with ProjectRepository(world) as repo:
        with pytest.raises(ValueError) as full:
            export_preflighted(repo, "turkish")
        hashed = []
        original = renpy_export.hash_file

        def counted(path):
            hashed.append(Path(path).relative_to(world.game).as_posix())
            return original(path)

        monkeypatch.setattr("unitytranslator.renpy_export.hash_file", counted)
        monkeypatch.setattr("unitytranslator.renpy_package.export_preflighted", never_export)
        with pytest.raises(ValueError) as early:
            export_install_package(repo, "turkish")
    assert str(early.value) == str(full.value) == message
    # The inventory already hashed the scripts; only files outside it are hashed again.
    assert not any(path.startswith("game/") for path in hashed)
    assert not list(world.project.glob("exports/*renpy*"))


def test_a_recorded_input_outside_the_bound_inputs_refuses_before_native_staging(
    world, monkeypatch,
):
    from unitytranslator import renpy_package

    original = renpy_package.script_inventory

    def without_script(*args, **kwargs):
        result = original(*args, **kwargs)
        result["inputs"] = {key: value for key, value in result["inputs"].items()
                            if key != "game/script.rpy"}
        return result

    monkeypatch.setattr(renpy_package, "script_inventory", without_script)
    with ProjectRepository(world) as repo:
        with monkeypatch.context() as late:
            # Without the early check the same refusal follows the native export.
            late.setattr(renpy_package, "recorded_fingerprints", lambda repo: {})
            with pytest.raises(ValueError) as full:
                export_install_package(repo, "turkish")
        monkeypatch.setattr(renpy_package, "export_preflighted", never_export)
        with pytest.raises(ValueError) as early:
            export_install_package(repo, "turkish")
    assert str(early.value) == str(full.value) == "Game script inputs changed during packaging."
