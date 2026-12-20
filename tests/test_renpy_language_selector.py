"""Fixed Ren'Py language selector of format-4 packages (B6).

Synthetic only: the selector text is parsed with ``ast`` and never executed, stub
engine files are parsed as text, and no game, Ren'Py launcher or engine code runs.
PowerShell checks run on Windows and are skipped elsewhere.
"""

import ast
import json
import textwrap
import zipfile
from hashlib import sha256

import pytest
import test_renpy_package_v4 as v4
from test_renpy_archive import archive
from test_renpy_package_v4 import (
    NEVER,
    first_run,
    install,
    make_tree,
    never_export,
    originals,
    review,
    run_v4,
    tree_state,
    unchanged,
)

from unitytranslator import renpy_language_selector as selector
from unitytranslator.diagnostics import Diagnostic
from unitytranslator.discovery import extract_to_project
from unitytranslator.renpy_package import export_install_package
from unitytranslator.renpy_runtime_family import (
    _HEADER,
    contracts_digest,
    load_family_table,
    match_runtime_family,
)
from unitytranslator.renpy_script_inputs import (
    contract_modules,
    refused_patterns,
    script_inventory,
    selector_conflict,
    selector_default_language,
    selector_fixed_language,
)
from unitytranslator.repository import ProjectRepository

TURKISH = (
    "# UnityTranslator language selector (renpy-language-selector-v1).\n"
    "# Added by a UnityTranslator language patch and removed with it. Fixed text:\n"
    "# it defines no store variables, labels or screens and switches the language\n"
    "# with renpy.change_language, as the Language action does.\n"
    "# Alt+L switches between the original language and turkish.\n"
    "\n"
    "init 999 python hide:\n"
    "\n"
    "    def unitytranslator_toggle_language():\n"
    '        if _preferences.language == "turkish":\n'
    "            renpy.change_language(None)\n"
    '        elif "turkish" in renpy.known_languages():\n'
    '            renpy.change_language("turkish")\n'
    "\n"
    "    config.underlay.append(renpy.Keymap(alt_K_l=unitytranslator_toggle_language))\n"
).encode("ascii")
SELECTOR = "game/unitytranslator_language_selector.rpy"
# Shared synthetic fixtures of the format-4 module.
stub_world, world, package = v4.stub_world, v4.world, v4.package


# Template --------------------------------------------------------------------------------
def test_template_pin_and_rendered_vectors():
    assert sha256(selector.TEMPLATE).hexdigest() == selector.TEMPLATE_SHA256 == (
        "69577eee688960c39c887a4f47d3567aa5f8c5ce0a8f3e3b6f2a2820b8bbc993"
    )
    raw = selector.selector_bytes("turkish")
    assert raw == TURKISH and len(raw) == 672
    assert sha256(raw).hexdigest() == (
        "b61fbd43640a5ce3dc937bef7662928c1f7423ee856ff2c6054b55053f4687c3"
    )
    assert sha256(selector.selector_bytes("Lang_2")).hexdigest() == (
        "6b6c5e9470e533212daae95d65c9346c7a42dc362d929ecb15e276d6f52ea40d"
    )
    assert raw.isascii() and b"\r" not in raw and raw.endswith(b"\n") and b"'" not in raw
    french = selector.selector_bytes("french").split(b"\n")
    changed = [i for i, (a, b) in enumerate(zip(raw.split(b"\n"), french, strict=True)) if a != b]
    assert changed == [4, 9, 11, 12]
    assert selector.selector_manifest("turkish", "a" * 64) == {
        "template": "renpy-language-selector-v1", "path": SELECTOR,
        "file": "selector/unitytranslator_language_selector.rpy", "key": "alt_K_l",
        "contracts_sha256": "a" * 64, "sha256": sha256(raw).hexdigest(), "bytes": 672,
    }


@pytest.mark.parametrize("language", [
    "", "tr-TR", "1abc", "None", "strings", "python", 'a"b', "türk", "a" * 129,
    "{language}", "turkish\n", "turkish\r", "tr tr", "ıtalian",
])
def test_invalid_language_identifiers_refuse(language):
    with pytest.raises(ValueError, match="Select an explicit non-default Ren'Py language"):
        selector.selector_bytes(language)


def test_changed_template_refuses(monkeypatch):
    monkeypatch.setattr(selector, "TEMPLATE", selector.TEMPLATE.replace(b"999", b"-999"))
    with pytest.raises(ValueError, match="template changed"):
        selector.selector_bytes("turkish")


def test_selector_block_shape_is_fixed_code_and_quoted_literals():
    lines = TURKISH.decode().split("\n")
    header = lines.index("init 999 python hide:")
    assert _HEADER.fullmatch(lines[header])
    assert all(line.startswith("#") or not line for line in lines[:header])
    tree = ast.parse(textwrap.dedent("\n".join(lines[header + 1:])))  # Parsed, never run.
    assert [type(node) for node in tree.body] == [ast.FunctionDef, ast.Expr]
    forbidden = (ast.Global, ast.Nonlocal, ast.Import, ast.ImportFrom, ast.Assign,
                 ast.AugAssign, ast.Delete, ast.Lambda, ast.JoinedStr)
    assert not any(isinstance(node, forbidden) for node in ast.walk(tree))
    calls = {ast.unparse(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)}
    assert calls == {"renpy.change_language", "renpy.known_languages",
                     "config.underlay.append", "renpy.Keymap"}
    keywords = [k.arg for node in ast.walk(tree) if isinstance(node, ast.Call)
                for k in node.keywords]
    assert keywords == ["alt_K_l"]
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    assert names == {"_preferences", "renpy", "config", "unitytranslator_toggle_language"}
    constants = {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant)}
    assert constants == {"turkish", None}


# Family table v2 -------------------------------------------------------------------------
def test_real_table_keeps_delivery_digests_and_adds_selector_contracts():
    table = load_family_table()
    assert table["format_version"] == 2
    v1, v2 = table["families"]
    # Delivery contracts are the version-1 contracts; family ids keep their meaning.
    assert contracts_digest(v1["contracts"]) == (
        "1d815a9b68946d24b12f435e82cd543de01d275a49214a3c4fa8152778470d92"
    )
    assert contracts_digest(v2["contracts"]) == (
        "8e04754406eab55b2a907c3400ccd6112335958c20a7f826fae37f8950acee59"
    )
    assert contracts_digest(v1["selector_contracts"]) == (
        "dd6cf0df01bcbe796f0523d79340c9a7501de8787b3d4fc3697a30fb2822ace7"
    )
    assert contracts_digest(v2["selector_contracts"]) == (
        "af7abc32ce140f09d4c0b589d353d17ef5bf39c98f9affacc89d79c68737c6ac"
    )
    left = {(c["file"], c["name"]): c["sha256"] for c in v1["selector_contracts"]}
    right = {(c["file"], c["name"]): c["sha256"] for c in v2["selector_contracts"]}
    assert left.keys() == right.keys() and len(left) == 24
    assert {key for key in left if left[key] != right[key]} == {("renpy/python.py", "py_compile")}
    assert {
        ("renpy/display/behavior.py", "compile_event"), ("renpy/display/behavior.py", "Keymap"),
        ("renpy/display/core.py", "Interface.interact"),
        ("renpy/display/core.py", "Interface.interact_core"),
        ("renpy/display/layout.py", "MultiBox.event"), ("renpy/ast.py", "PyCode"),
        ("renpy/python.py", "wrap_hide"), ("renpy/defaultstore.py", "_Config"),
        ("renpy/preferences.py", "Preferences"), ("renpy/common/00keymap.rpy", "file"),
    } <= left.keys()
    assert not any(file.startswith(("renpy/persistent", "renpy/config", "renpy/exports/action"))
                   for file, _ in left)
    for family in (v1, v2):
        files = {c["file"] for c in family["contracts"] + family["selector_contracts"]}
        agreeing = [p for p in family["provenance"] if p["agrees"]]
        assert len(files) == 23 and set(agreeing[0]["file_sha256"]) == files


def mutate(table, change):
    value = json.loads(json.dumps(table))
    change(value)
    return json.dumps(value).encode()


@pytest.mark.parametrize("change", [
    lambda t: t.update(format_version=1),
    lambda t: t["families"][0].pop("selector_contracts"),
    lambda t: t["families"][0].update(selector_contracts=[]),
    lambda t: t["families"][0]["selector_contracts"].append(t["families"][0]["contracts"][0]),
    lambda t: t["families"][0]["selector_contracts"][0].update(file="renpy/../x.py"),
    lambda t: t["families"][0]["provenance"][0]["file_sha256"].pop("renpy/display/core.py"),
], ids=["version-1", "missing", "empty", "overlap", "traversal", "provenance"])
def test_table_validation_refuses_selector_violations(change):
    with pytest.raises(ValueError, match="Unknown or invalid Ren'Py runtime family table."):
        load_family_table(mutate(load_family_table(), change))


# Conflict scan ---------------------------------------------------------------------------
@pytest.mark.parametrize(("line", "conflict"), [
    ('    key "alt_K_l" action NullAction()', True),
    ('config.keymap["x"] = ["anymod_K_l"]', True),
    ('    key "alt_shift_l" action f', True),
    ("    keysym 'keydown_alt_L'", True),
    ("    config.underlay = []", True),
    ("    config.underlay[:] = []", True),
    ("    config.underlay.clear()", True),
    ("    del config.underlay", True),
    ("    renpy.config.underlay.pop()", True),
    ('    config.key_aliases["K_l"] = "K_x"', True),
    ('config.keymap["t"] = ["t", "T"]', False),
    ("    config.underlay.append(renpy.Keymap(toggle_cheat_menu=f))", False),
    ("    config.underlay.insert(0, k)", False),
    ('    key "shift_K_l" action f', False),
    ('    key "K_l" action f', False),
    ('    key "osctrl_K_l" action f', False),
    ('    textbutton "alt_hire" action f', False),
    ('    if _preferences.language == "turkish":', False),
    ("    x = config.underlay_extra", False),
    # The store's ``renpy`` is ``renpy.exports``, which re-exports the contracted Keymap.
    ("    renpy.Keymap.event = my_event", True),
    ("    renpy.Keymap = MyKeymap", True),
    ("    renpy . Keymap . compile_event = f", True),
    ("    renpy.config = other", True),
    ("    k = renpy.Keymap(toggle=f)", False),
    ("    if renpy.Keymap == MyKeymap:", False),
])
def test_selector_conflict_vectors(line, conflict):
    assert selector_conflict(line) is conflict


SELECTOR_WRITES = refused_patterns(contract_modules((
    "renpy/display/behavior.py", "renpy/exports/__init__.py", "renpy/display/core.py",
)))


@pytest.mark.parametrize("line", [
    "    renpy.Keymap.event = my_event",
    "    renpy.Keymap = MyKeymap",
    "    renpy.display.behavior.Keymap.event = f",
    "    renpy.exports.Keymap = X",
])
def test_selector_writes_cover_the_exports_keymap_alias(line):
    assert selector_conflict(line, SELECTOR_WRITES)


@pytest.mark.parametrize(("line", "found"), [
    ('define config.default_language = "english"', True),
    ('    config.default_language = "english"', True),
    ("define config.enable_language_autodetect = True", True),
    ("    config.enable_language_autodetect = 1  # detect", True),
    ("define config.default_language = None", False),
    ("define config.default_language = None\r", False),
    ("define config.enable_language_autodetect = False  # off", False),
    ("    if config.default_language is not None:", False),
    ("    x = config.default_language == 'english'", False),
])
def test_default_language_vectors(line, found):
    assert selector_default_language(line) is found


@pytest.mark.parametrize(("line", "found"), [
    ('define config.language = "english"', True),
    ("    config.language = 'english'  # forced", True),
    ("    config.language = persistent.lang", True),
    ("define config.language = None", False),
    ("define config.language = None  # remember the player's choice\r", False),
    ('    if config.language == "english":', False),
    ("    x = config.language", False),
    ("    config.language_callbacks['x'] = []", False),
])
def test_fixed_language_vectors(line, found):
    assert selector_fixed_language(line) is found


def selector_scan(paths):
    family = match_runtime_family(paths.game)
    return script_inventory(
        paths.game, "turkish", covered=family["common_spans"],
        selector_covered=family["selector"]["common_spans"],
        selector_files=family["selector"]["contract_files"],
    )


# Bare ``config``/``_preferences`` bindings: only store scope conflicts (expected lines).
@pytest.mark.parametrize(("name", "text", "lines"), [
    ("mod.rpy", "init python:\n    import json\n    def load_settings(path):\n"
     "        config = {}\n        with open(path) as f:\n            config = json.load(f)\n"
     "        return config\n", []),
    ("mod.rpy", "init python:\n    class ModSettings(object):\n        config = None\n"
     "        def reset(self):\n            _preferences = None\n", []),
    ("mod.rpy", "screen prefs():\n    default config = {'a': 1}\n    $ config = {}\n"
     "    python:\n        config = {}\n    text 'x'\n", []),
    ("mod.rpy", "init python hide:\n    config = {}\n", []),
    ("mod.rpy", "init -1 python in mymod:\n    config = {}\n    _preferences = 1\n", []),
    ("mod.rpy", "label start:\n    python:\n        def f():\n            config = 1\n"
     "    $ x = 1\n", []),
    ("mod_ren.py", '"""renpy\ninit python:\n"""\ndef f():\n    config = 1\n', []),
    ("mod.rpy", "init python:\n    def f():\n        global config\n        config = 1\n",
     [4]),
    ("mod.rpy", "init python:\n    class A:\n        def f(self):\n"
     "            global _preferences\n            _preferences = 1\n", [5]),
    ("mod.rpy", "init python:\n    def f():\n        global config\n"
     "        def g():\n            config = 1\n        config = 2\n", [6]),
    ("mod.rpy", "init python hide:\n    global config\n    config = {}\n", [3]),
    ("mod.rpy", "init python:\n    if renpy.windows:\n        config = Other()\n", [3]),
    ("mod.rpy", "label start:\n    $ config = Other()\n", [2]),
    ("mod.rpy", "define config = Other()\n", [1]),
    ("mod.rpy", "default _preferences = Other()\n", [1]),
    ("mod.rpy", "screen x():\n    text 'a'\ndefine config = Other()\n", [3]),
    ("mod.rpy", "init python:\n    def f():\n        x = 1\nlabel a:\n    $ config = 1\n",
     [5]),
    # Python 2 syntax does not parse, so the block counts as store scope.
    ("mod.rpy", "init python:\n    def f():\n        print 'x'\n        config = 1\n", [4]),
    ("mod_ren.py", "config = Other()\n", [1]),
    ("mod.rpy", "init python:\n    def f():\n        store.config = 1\n", [3]),
], ids=["function-local", "class-attribute", "screen-local", "hide-block", "named-store",
        "label-python-function", "ren-py-function", "global-function", "global-method",
        "global-outer-only", "global-hide", "module-if", "label-dollar", "define",
        "default", "after-screen", "after-python", "unparsed", "ren-py-module",
        "qualified-in-function"])
def test_selector_store_bindings_count_only_in_store_scope(world, name, text, lines):
    (world.game / "game" / name).write_text(text, encoding="utf-8")
    found = selector_scan(world)
    assert found["selector_conflicts"] == [f"game/{name}:{line}" for line in lines]


def test_store_scope_keeps_the_crlf_line_numbers(world):
    (world.game / "game/mod.rpy").write_bytes(
        b"init python:\r\n    def f():\r\n        config = 1\r\n"
        b"\r\n    config = 2\r\n",
    )
    assert selector_scan(world)["selector_conflicts"] == ["game/mod.rpy:5"]


# Packaging -------------------------------------------------------------------------------
def test_package_adds_the_rendered_selector_and_binds_its_contract_files(package):
    paths, _, result, root, manifest = package
    raw = selector.selector_bytes("turkish")
    assert (root / "selector/unitytranslator_language_selector.rpy").read_bytes() == raw
    family = match_runtime_family(paths.game)
    assert manifest["language_selector"] == selector.selector_manifest(
        "turkish", family["selector"]["contracts_sha256"],
    )
    assert result["language_selector"] == {
        "path": SELECTOR, "key": "Alt+L", "language": "turkish",
        "contracts_sha256": family["selector"]["contracts_sha256"],
    }
    assert result["language_selector_omitted"] is None
    engine = {e["path"]: e for e in manifest["runtime_family"]["engine_files"]}
    assert engine["renpy/display/behavior.py"]["role"] == "language-selector"
    assert engine["renpy/common/00keymap.rpy"]["role"] == "language-selector"
    assert {"PyCode", "Python", "Translate"} <= set(engine["renpy/ast.py"]["contracts"])
    assert engine["renpy/ast.py"]["role"] == "runtime-family"
    assert "renpy/common/00keymap.rpy" not in {e["path"] for e in manifest["script_inputs"]}
    assert manifest["runtime_family"]["table_version"] == 2
    readme = (root / "README.txt").read_text(encoding="ascii")
    assert "Alt+L switches between the original, untranslated" in readme
    assert "has not been tested in a running game yet" in readme
    assert "game/unitytranslator_language_selector.rpyc" in readme
    assert "normal launches use the last selected" in manifest["installation_notice"]


@pytest.mark.parametrize(("entry", "label"), [
    ("game/unitytranslator_language_selector.rpy", None),
    ("game/Unitytranslator_Language_Selector.RPYC", None),
    ("game/unitytranslator_language_selector_ren.py", None),
    ("game/unitytranslator_language_selector.rpym", None),
    ("folder:game/unitytranslator_language_selector.rpy", None),
    ("renpy/common/unitytranslator_language_selector.rpy", None),
    ("archive", "game/scripts.rpa:unitytranslator_language_selector.rpyc"),
])
def test_existing_selector_names_refuse_before_native_staging(world, monkeypatch, entry, label):
    game = world.game
    if entry == "archive":
        archive(game / "game/scripts.rpa", {"unitytranslator_language_selector.rpyc": b"opaque"})
    elif entry.startswith("folder:"):
        (game / entry[7:]).mkdir()
    else:
        make_tree(game, [entry])
    monkeypatch.setattr("unitytranslator.renpy_package.export_preflighted", never_export)
    expected = label or entry.removeprefix("folder:")
    with ProjectRepository(world) as repo, pytest.raises(
        Diagnostic, match="The language selector path is already used by the game",
    ) as refused:
        export_install_package(repo, "turkish")
    assert refused.value.params["p0"] == expected
    assert not list(world.project.glob("exports/*renpy-copy*"))


def export_zip(paths, tmp_path, name="package"):
    extract_to_project(paths, "game/script.rpy")  # Game scripts changed after extraction.
    with ProjectRepository(paths) as repo:
        result = export_install_package(repo, "turkish")
    root = tmp_path / name
    with zipfile.ZipFile(result["path"]) as archive_file:
        archive_file.extractall(root)  # Fixed exporter-generated synthetic ZIP only.
    return result, root, json.loads((root / "package.json").read_bytes())


@pytest.mark.parametrize("line", [
    'screen x():\n    key "alt_K_l" action NullAction()\n',
    'init python:\n    config.keymap["x"] = ["anymod_K_l"]\n',
    "init python:\n    config.underlay = []\n",
    "init python:\n    config.underlay[:] = []\n",
    "init python:\n    del config.underlay\n",
    'init python:\n    config.key_aliases["K_l"] = "K_x"\n',
    "init python:\n    renpy.display.behavior.map_event = f\n",
    "init python:\n    renpy.preferences.Preferences = f\n",
    "init python:\n    renpy.python.py_exec_bytecode = f\n",
    "init python:\n    renpy.display.layout.MultiBox.event = f\n",
    "init python:\n    renpy.Keymap.event = my_event\n",
    "init python:\n    renpy.Keymap = MyKeymap\n",
    "init -1 python:\n    _preferences = MyPreferences()\n",
    "init python:\n    store.config = other\n",
], ids=["keysym", "anymod", "rebind", "slice", "del", "aliases", "behavior", "preferences",
        "python", "layout", "keymap-alias-method", "keymap-alias-class", "store-preferences",
        "store-config"])
def test_conflicting_game_scripts_omit_the_selector_and_name_the_line(world, tmp_path, line):
    with (world.game / "game/extra.rpy").open("a", encoding="utf-8") as stream:
        stream.write(line)
    result, root, manifest = export_zip(world, tmp_path)
    assert result["language_selector"] is None
    assert result["language_selector_omitted"] == {
        "reason": "conflict", "detail": "game/extra.rpy:" + str(2 + line.count("\n")),
    }
    assert "language_selector" not in manifest
    assert not (root / "selector").exists()
    assert not any(e["role"] == "language-selector"
                   for e in manifest["runtime_family"]["engine_files"])
    readme = (root / "README.txt").read_text(encoding="ascii")
    assert "No Alt+L language selector was added: the game conflicts with it" in readme
    assert "(game/extra.rpy:" in readme


def test_common_selector_lines_are_accepted_only_inside_covered_spans(world, tmp_path):
    keymap = world.game / "renpy/common/00keymap.rpy"
    family = match_runtime_family(world.game)
    spans = family["selector"]["common_spans"]
    assert spans == {"renpy/common/00keymap.rpy": [[1, 3]]}
    found = script_inventory(world.game, "turkish", covered=family["common_spans"],
                             selector_covered=spans,
                             selector_files=family["selector"]["contract_files"])
    assert found["selector_conflicts"] == []
    found = script_inventory(world.game, "turkish", covered=family["common_spans"],
                             selector_covered={},
                             selector_files=family["selector"]["contract_files"])
    assert found["selector_conflicts"] == ["renpy/common/00keymap.rpy:2"]
    (world.game / "renpy/common/zz_keys.rpy").write_text(
        'init 1000 python:\n    config.keymap["x"] = ["alt_K_l"]\n', encoding="utf-8",
    )
    result, _, _ = export_zip(world, tmp_path)
    assert result["language_selector_omitted"] == {
        "reason": "conflict", "detail": "renpy/common/zz_keys.rpy:2",
    }
    assert keymap.exists()


def test_allowed_game_patterns_keep_the_selector(world, tmp_path):
    with (world.game / "game/extra.rpy").open("a", encoding="utf-8") as stream:
        stream.write(
            "init python:\n"
            '    config.keymap["toggle_cheat_menu"] = ["x", "X"]\n'
            "    config.underlay.append(renpy.Keymap(toggle_cheat_menu=f))\n"
            "    config.underlay.insert(0, k)\n"
            '    shortcut = "shift_K_l"\n'
            '    if _preferences.language == "turkish":\n'
            "        pass\n"
            "    f(config=1, _preferences=2)\n"
            '    text = "config = 1"\n'
            "    def load_settings(path):\n"
            "        config = {}\n"
            "        return config\n"
            "    class ModSettings(object):\n"
            "        config = None\n"
            "define config.default_language = None\n"
            "define config.enable_language_autodetect = False\n"
            "define config.language = None\n"
            "screen mod_prefs():\n"
            "    default config = {}\n"
            "    text 'x'\n"
        )
    result, root, manifest = export_zip(world, tmp_path)
    assert result["language_selector"]["key"] == "Alt+L"
    assert (root / "selector/unitytranslator_language_selector.rpy").is_file()


def test_python_module_binds_selector_store_names_only_when_qualified(world):
    family = match_runtime_family(world.game)
    module = world.game / "game/helper.py"

    def scan():
        return script_inventory(
            world.game, "turkish", covered=family["common_spans"],
            selector_covered=family["selector"]["common_spans"],
            selector_files=family["selector"]["contract_files"],
        )["selector_conflicts"]

    module.write_text("config = {}\n_preferences = None\n", encoding="utf-8")
    assert scan() == []
    module.write_text("import store\nstore._preferences = None\n", encoding="utf-8")
    assert scan() == ["game/helper.py:2"]


@pytest.mark.parametrize("line", [
    'define config.default_language = "english"\n',
    "define config.enable_language_autodetect = True\n",
    'init python:\n    config.default_language = "english"\n',
], ids=["define", "autodetect", "python"])
def test_game_default_language_omits_the_selector_and_names_the_line(world, tmp_path, line):
    with (world.game / "game/extra.rpy").open("a", encoding="utf-8") as stream:
        stream.write(line)
    result, root, manifest = export_zip(world, tmp_path)
    assert result["language_selector"] is None
    assert result["language_selector_omitted"] == {
        "reason": "default_language", "detail": "game/extra.rpy:" + str(2 + line.count("\n")),
    }
    assert "language_selector" not in manifest
    assert not (root / "selector").exists()
    readme = (root / "README.txt").read_text(encoding="ascii")
    assert ("No Alt+L language selector was added: the game sets its own default language"
            in readme)
    assert "not to the\ngame's default language." in readme


@pytest.mark.parametrize("line", [
    'define config.language = "english"\n',
    'init python:\n    config.language = "english"\n',
], ids=["define", "python"])
def test_game_fixed_language_omits_the_selector_and_names_the_line(world, tmp_path, line):
    with (world.game / "game/extra.rpy").open("a", encoding="utf-8") as stream:
        stream.write(line)
    result, root, manifest = export_zip(world, tmp_path)
    detail = "game/extra.rpy:" + str(2 + line.count("\n"))
    assert result["language_selector"] is None
    assert result["language_selector_omitted"] == {"reason": "fixed_language", "detail": detail}
    assert "language_selector" not in manifest
    assert not (root / "selector").exists()
    assert "normal launches may use the game's language" in manifest["installation_notice"]
    assert "remembers" not in manifest["installation_notice"]
    readme = (root / "README.txt").read_text(encoding="ascii")
    assert "No Alt+L language selector was added: the game sets a fixed language" in readme
    assert f"({detail})." in readme
    assert "launches may use the game's language, not the patch." in readme
    assert "Ren'Py remembers the language" not in readme


def test_fixed_language_is_named_before_a_conflict(world, tmp_path):
    with (world.game / "game/extra.rpy").open("a", encoding="utf-8") as stream:
        stream.write("init python:\n    config.underlay = []\n"
                     '    config.language = "english"\n')
    result, _, _ = export_zip(world, tmp_path)
    assert result["language_selector_omitted"] == {
        "reason": "fixed_language", "detail": "game/extra.rpy:5",
    }


def test_export_page_names_each_selector_omission_reason():
    from types import SimpleNamespace

    from unitytranslator.ui.i18n import tr
    from unitytranslator.ui.pages.export import ExportController

    shown = []
    window = SimpleNamespace(current_project_id="p", export_status=SimpleNamespace(
        setPlainText=shown.append,
    ))
    texts = {
        "fixed_language": tr(
            "No Alt+L language selector was added because a game script sets a fixed "
            "language ({p0}) that Ren'Py prefers to the stored choice at every start, load "
            "and return to the main menu, so normal launches may use the game's language. "
            "Play-Translated.cmd selects the translated language.", p0="game/x.rpy:1",
        ),
        "default_language": tr(
            "No Alt+L language selector was added because a game script sets its own default "
            "language ({p0}); Alt+L could only return to the untranslated script language. "
            "Ren'Py keeps the translated language for normal launches until the patch is "
            "removed.", p0="game/x.rpy:1",
        ),
        "conflict": tr(
            "No Alt+L language selector was added because a game script conflicts with it: "
            "{p0}. Ren'Py keeps the translated language for normal launches until the patch "
            "is removed.", p0="game/x.rpy:1",
        ),
    }
    for reason, text in texts.items():
        ExportController(window).renpy_packaged("renpy_package", {
            "project_id": "p", "package_format": 4, "records": 1,
            "runtime_family": "renpy-8.3-tl-v1", "path": "x.zip",
            "language_selector": None,
            "language_selector_omitted": {"reason": reason, "detail": "game/x.rpy:1"},
        })
        assert text in shown[-1]
        assert all(other not in shown[-1] for other in texts.values() if other != text)


def test_engine_default_language_lines_do_not_omit_the_selector(world, tmp_path):
    (world.game / "renpy/common/zz_defaults.rpy").write_text(
        'init -1500 python:\n    config.default_language = "english"\n', encoding="utf-8",
    )
    family = match_runtime_family(world.game)
    found = script_inventory(world.game, "turkish", covered=family["common_spans"],
                             selector_covered=family["selector"]["common_spans"],
                             selector_files=family["selector"]["contract_files"])
    assert found["selector_default_language"] == []
    assert found["selector_conflicts"] == []


def test_unverified_selector_contracts_omit_it_and_keep_delivery(world, tmp_path):
    behavior = world.game / "renpy/display/behavior.py"
    behavior.write_text(behavior.read_text().replace(
        "def compile_event():\n" + NEVER[4:], "def compile_event():\n    return 'changed'\n",
    ))
    family = match_runtime_family(world.game)
    assert family["selector"]["available"] is False
    assert family["selector"]["failed"] == ["renpy/display/behavior.py:compile_event"]
    result, root, manifest = export_zip(world, tmp_path)
    assert result["runtime_family"] == "renpy-8.3-tl-v1"
    assert result["language_selector_omitted"] == {
        "reason": "contracts", "detail": "renpy/display/behavior.py:compile_event",
    }
    assert "language_selector" not in manifest
    inputs = {e["path"] for e in manifest["script_inputs"]}
    assert "renpy/common/00keymap.rpy" in inputs
    assert "not verified for this build" in (root / "README.txt").read_text(encoding="ascii")


# Recipient (Windows PowerShell 5.1) --------------------------------------------------------
def test_review_lists_the_selector_with_the_exporters_digest(package):
    paths, _, _, _, manifest = package
    before = tree_state(paths.game)
    plan = review(package)["plan"]
    assert tree_state(paths.game) == before
    raw = selector.selector_bytes("turkish")
    entry = {"path": SELECTOR, "sha256": sha256(raw).hexdigest(), "bytes": len(raw)}
    files = plan["files"]
    assert entry in files
    payloads = [e["path"] for e in manifest["payloads"]]
    order = [f["path"] for f in files]
    assert order.index(SELECTOR) == len(payloads) and order[:len(payloads)] == payloads
    assert plan["language_selector"]["path"] == SELECTOR
    assert plan["language_selector"]["key"] == "Alt+L"
    assert plan["language_selector"]["switches"] == ["untranslated script language", "turkish"]
    assert "not to another translation" in plan["language_selector"]["switch_back"]
    assert plan["language_selector"]["runtime_behavior"].startswith("Unverified")
    assert plan["language_selector"]["runtime_sidecar"] == SELECTOR + "c"
    assert plan["language_selector"]["contracts_sha256"] == (
        manifest["language_selector"]["contracts_sha256"]
    )
    assert plan["created_directories"] == ["game/tl", ".unitytranslator",
                                           ".unitytranslator/renpy-additive"]
    assert plan["runtime_family_table_version"] == 2


def _tamper(root, manifest, change):
    entry = manifest["language_selector"]
    zip_file = root / entry["file"]
    if change == "zip-byte":
        zip_file.write_bytes(zip_file.read_bytes().replace(b"999", b"998"))
        return "Language selector integrity mismatch."
    if change == "matching-digest":
        tampered = zip_file.read_bytes().replace(b"renpy.change_language(None)",
                                                 b"renpy.change_language('x')")
        zip_file.write_bytes(tampered)
        entry.update(sha256=sha256(tampered).hexdigest(), bytes=len(tampered))
    elif change == "extra":
        entry["note"] = "x"
    elif change == "case":
        manifest["Language_Selector"] = manifest.pop("language_selector")
    elif change == "language-newline":
        manifest["language"] = "turkish\n"
        (root / "package.json").write_text(json.dumps(manifest), encoding="utf-8")
        return "Invalid format-4 manifest."
    elif change == "orphan-role":
        manifest.pop("language_selector")
        (root / "package.json").write_text(json.dumps(manifest), encoding="utf-8")
        return "Invalid format-4 manifest."
    else:
        key, value = change.split("=", 1)
        entry[key] = int(value) if key == "bytes" else value
    (root / "package.json").write_text(json.dumps(manifest), encoding="utf-8")
    return "Invalid language selector; nothing was written."


@pytest.mark.parametrize("change", [
    "zip-byte", "matching-digest", "extra", "case", "language-newline", "orphan-role",
    "template=renpy-language-selector-v2", "path=game/other.rpy",
    "file=unitytranslator_language_selector.rpy", "key=alt_K_m", "bytes=1",
    "sha256=" + "A" * 64, "contracts_sha256=x",
])
def test_tampered_selector_is_refused_before_any_game_access(package, change):
    paths, _, _, root, manifest = package
    reason = _tamper(root, manifest, change)
    before = tree_state(paths.game)
    result = run_v4(root, "-GameFolder", paths.game, "-ReviewOnly")
    assert result.returncode != 0 and reason in result.stderr, result.stderr
    assert tree_state(paths.game) == before


@pytest.mark.parametrize("entry", [
    "game/unitytranslator_language_selector.rpy", "game/unitytranslator_language_selector.rpyc",
    "game/unitytranslator_language_selector_ren.py",
    "renpy/common/unitytranslator_language_selector.rpy",
])
def test_selector_paths_created_after_export_refuse_without_writes(package, entry):
    paths, _, _, root, _ = package
    make_tree(paths.game, [entry])
    before = tree_state(paths.game)
    for args in (("-ReviewOnly",), ("-Pilot",)):
        result = run_v4(root, "-GameFolder", paths.game, *args, stdin="PILOT\n")
        assert result.returncode != 0
        assert ("The language selector path is already used by the game: " + entry
                in result.stderr), result.stderr
    assert tree_state(paths.game) == before


def test_install_writes_the_recipient_rendering_and_launch_checks_it(package):
    paths, _, _, root, manifest = package
    # A decoy at the ZIP root is never the source of the installed selector.
    (root / "unitytranslator_language_selector.rpy").write_bytes(b"init python:\n    pass\n")
    plan, result = install(package)
    assert result["status"] == "installed"
    installed = paths.game / SELECTOR
    assert installed.read_bytes() == selector.selector_bytes("turkish")
    meta = paths.game / manifest["metadata_folder"]
    receipt = json.loads((meta / "receipt.json").read_bytes())
    owned = [f["path"] for f in receipt["files"]]
    assert SELECTOR in owned
    payloads = [e["path"] for e in manifest["payloads"]]
    assert max(owned.index(p) for p in payloads) < owned.index(SELECTOR) < owned.index(
        "Play-Translated.cmd",
    )
    assert json.loads((meta / "post-check.json").read_bytes())["status"] == "verified"
    unchanged(package)
    first_run(paths.game, manifest)
    assert (paths.game / (SELECTOR + "c")).exists()
    launch = run_v4(meta, "-Action", "Launch", "-ReviewOnly")
    assert launch.returncode == 0, launch.stderr
    assert json.loads(launch.stdout)["language_selector"] == "Alt+L"


@pytest.mark.parametrize(("change", "reason"), [
    ("tampered", "Installed language selector changed or missing."),
    ("deleted", "Installed language selector changed or missing."),
    ("orphan", "Unreviewed game script, archive or compiled script: "
     "game/unitytranslator_language_selector.rpyc"),
    ("sibling", "Unreviewed game script, archive or compiled script: "
     "game/unitytranslator_language_selector_ren.py"),
])
def test_launch_refuses_a_changed_selector(package, change, reason):
    paths, _, _, _, manifest = package
    install(package)
    installed = paths.game / SELECTOR
    if change == "tampered":
        installed.write_bytes(installed.read_bytes().replace(b"999", b"-999"))
    elif change == "deleted":
        installed.unlink()
    elif change == "orphan":
        (paths.game / (SELECTOR + "c")).write_bytes(b"RENPY RPC2 runtime-generated")
        installed.unlink()
    else:
        make_tree(paths.game, ["game/unitytranslator_language_selector_ren.py"])
    launch = run_v4(paths.game / manifest["metadata_folder"], "-Action", "Launch", "-ReviewOnly")
    assert launch.returncode != 0 and reason in launch.stderr, launch.stderr


def removal_plan(package):
    paths, _, _, root, _ = package
    result = run_v4(root, "-Action", "Remove", "-InstallFolder", paths.game, "-ReviewOnly")
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_selector_sidecar_blocks_removal_and_a_clean_removal_leaves_nothing_owned(package):
    paths, before, _, root, manifest = package
    install(package)
    (paths.game / (SELECTOR + "c")).write_bytes(b"RENPY RPC2 runtime-generated")
    plan = removal_plan(package)
    assert plan["plan"]["unowned_compiled_sidecars"] == [SELECTOR + "c"]
    assert "Alt+L" in plan["plan"]["language_preference"]
    assert SELECTOR in [f["path"] for f in plan["plan"]["files"]]
    state = tree_state(paths.game)
    blocked = run_v4(root, "-Action", "Remove", "-InstallFolder", paths.game,
                     "-ReviewedPlanSha256", plan["sha256"])
    assert blocked.returncode != 0
    assert "Unowned compiled .rpyc sidecars of the patch files exist" in blocked.stderr
    assert tree_state(paths.game) == state
    (paths.game / (SELECTOR + "c")).unlink()  # Synthetic sidecar only.
    plan = removal_plan(package)
    removed = run_v4(root, "-Action", "Remove", "-InstallFolder", paths.game,
                     "-ReviewedPlanSha256", plan["sha256"])
    assert removed.returncode == 0, removed.stderr
    left = set(originals(paths.game)) - set(before)
    assert left and all(name.startswith(manifest["metadata_folder"] + "/") for name in left)
    assert not (paths.game / SELECTOR).exists()


def test_modified_selector_is_preserved_with_partial_removal(package):
    paths, _, _, root, _ = package
    install(package)
    installed = paths.game / SELECTOR
    installed.write_bytes(b"# user edit\n")
    plan = removal_plan(package)
    removed = run_v4(root, "-Action", "Remove", "-InstallFolder", paths.game,
                     "-ReviewedPlanSha256", plan["sha256"])
    assert removed.returncode == 2, removed.stderr
    report = json.loads(removed.stdout)
    assert report["status"] == "partial_removal_modified_files_preserved"
    assert report["changed_files_preserved"] == [SELECTOR]
    assert installed.read_bytes() == b"# user edit\n"
    assert not (paths.game / "Play-Translated.cmd").exists()


def remove_reviewed(package):
    paths, _, _, root, _ = package
    plan = removal_plan(package)
    removed = run_v4(root, "-Action", "Remove", "-InstallFolder", paths.game,
                     "-ReviewedPlanSha256", plan["sha256"])
    return removed, json.loads(removed.stdout) if removed.stdout.strip() else None


def test_kept_payload_keeps_the_selector_until_a_later_removal(package):
    paths, before, _, root, manifest = package
    install(package)
    payload = manifest["payloads"][0]["path"]
    (paths.game / payload).write_bytes(b"User-edited translation")
    removed, report = remove_reviewed(package)
    assert removed.returncode == 2, removed.stderr
    assert report["status"] == "partial_removal_modified_files_preserved"
    assert report["changed_files_preserved"] == [payload]
    assert report["language_directory_retained"] is True
    assert report["language_selector_retained"] == SELECTOR
    assert "Alt+L" in report["language_selector_note"]
    assert (paths.game / SELECTOR).read_bytes() == TURKISH
    assert not (paths.game / "Play-Translated.cmd").exists()
    assert all(not (paths.game / entry["path"]).exists() for entry in manifest["payloads"][1:])
    (paths.game / payload).unlink()  # The user discards the synthetic edit.
    removed, report = remove_reviewed(package)
    assert removed.returncode == 0, removed.stderr
    assert report["language_selector_retained"] is None
    assert "language_selector_note" not in report
    left = set(originals(paths.game)) - set(before)
    assert left and all(name.startswith(manifest["metadata_folder"] + "/") for name in left)


def test_unknown_language_entry_keeps_the_selector(package):
    paths, _, _, _, manifest = package
    install(package)
    extra = paths.game / "game/tl/turkish/extra.rpy"
    extra.write_text('translate turkish strings:\n    old "a"\n    new "b"\n', encoding="utf-8")
    removed, report = remove_reviewed(package)
    assert removed.returncode == 2, removed.stderr
    assert report["status"] == "partial_removal_unknown_entries_retained"
    assert report["unknown_entries_retained"] == ["game/tl/turkish/extra.rpy"]
    assert report["changed_files_preserved"] == []
    assert report["language_selector_retained"] == SELECTOR
    assert (paths.game / SELECTOR).read_bytes() == TURKISH
    assert all(not (paths.game / entry["path"]).exists() for entry in manifest["payloads"])


def test_modified_selector_alone_lets_the_language_folder_go(package):
    paths, _, _, _, _ = package
    install(package)
    (paths.game / SELECTOR).write_bytes(b"# user edit\n")
    removed, report = remove_reviewed(package)
    assert removed.returncode == 2, removed.stderr
    assert report["changed_files_preserved"] == [SELECTOR]
    assert report["language_selector_retained"] is None
    assert report["language_directory_retained"] is False


def test_interactive_removal_blocked_by_sidecars_names_them(package):
    paths, _, _, root, manifest = package
    install(package)
    first_run(paths.game, manifest)
    state = tree_state(paths.game)
    blocked = run_v4(root, "-Action", "Remove", "-InstallFolder", paths.game, stdin="REMOVE\n")
    assert blocked.returncode == 1 and not blocked.stdout.strip()
    message = "".join(blocked.stderr.split())
    expected = [entry["path"] + "c" for entry in manifest["payloads"]] + [SELECTOR + "c"]
    assert all(path in message for path in expected), blocked.stderr
    assert tree_state(paths.game) == state
    plan = removal_plan(package)
    assert plan["plan"]["unowned_compiled_sidecars"] == expected
    assert "unowned_compiled_sidecars" in plan["plan"]["language_preference"]


def test_package_without_selector_keeps_the_previous_plan_shape(world, tmp_path):
    with (world.game / "game/extra.rpy").open("a", encoding="utf-8") as stream:
        stream.write('screen keys():\n    key "alt_K_l" action NullAction()\n')
    result, root, manifest = export_zip(world, tmp_path)
    assert result["language_selector"] is None
    reviewed = run_v4(root, "-GameFolder", world.game, "-ReviewOnly")
    assert reviewed.returncode == 0, reviewed.stderr
    plan = json.loads(reviewed.stdout)
    assert "language_selector" not in plan["plan"]
    assert len(plan["plan"]["files"]) == len(manifest["payloads"]) + 4
    installed = run_v4(root, "-GameFolder", world.game, "-Pilot",
                       "-ReviewedPlanSha256", plan["sha256"], stdin="PILOT\n")
    assert installed.returncode == 0, installed.stderr
    assert not (world.game / SELECTOR).exists()
    meta = world.game / manifest["metadata_folder"]
    launch = run_v4(meta, "-Action", "Launch", "-ReviewOnly")
    assert launch.returncode == 0 and "language_selector" not in json.loads(launch.stdout)
    removal = run_v4(root, "-Action", "Remove", "-InstallFolder", world.game, "-ReviewOnly")
    body = json.loads(removal.stdout)
    assert "language_preference" not in body["plan"]
    removed = run_v4(root, "-Action", "Remove", "-InstallFolder", world.game,
                     "-ReviewedPlanSha256", body["sha256"])
    assert removed.returncode == 0, removed.stderr
    assert "language_selector_retained" not in json.loads(removed.stdout)
