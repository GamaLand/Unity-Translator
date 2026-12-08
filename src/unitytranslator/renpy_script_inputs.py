"""Engine-loaded game inputs for format-4 Ren'Py packages (policy renpy-script-inputs-v1).

The same rules run in the bundled recipient (renpy-additive-v4.ps1). They follow what
the engine loads, not a generic walk: script discovery skips dot names like the engine's
``loader.walkdir``; archive and extension discovery list every top-level name of the
game root and each search-path root, dot names included. Ignored files (assets, saves,
caches, logs, private tooling folders) are never listed or hashed. Game scripts are
read as text only.
"""

import os
import re
import stat
from collections.abc import Iterable
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from typing import Any

from unitytranslator.diagnostics import Diagnostic
from unitytranslator.filesystem import ambiguous_windows_name, checked_path
from unitytranslator.renpy_archive import read_index

POLICY = "renpy-script-inputs-v1"
SEARCH_ROOTS = ("game", "renpy/common")
MAX_ENTRIES = 200000
MAX_DEPTH = 32
MAX_INPUTS = 100000
MAX_ARCHIVES = 4096
MAX_SCAN_BYTES = 256 * 1024 * 1024
# Archive members the engine loads as code, strings or compatibility settings.
_SCRIPT_MEMBERS = (".rpy", ".rpyc", ".rpym", ".rpymc", "_ren.py", ".rpt", ".py")
# Package-time evidence of game code that changes the language delivery path. Refused
# names replace a family contract; reported names change string application or the
# stored language preference and stay visible static-evidence gaps. Engine patterns
# (``renpy.*`` and ``config.*`` writes) apply to every scanned input. Store patterns
# apply to Ren'Py scripts, whose Python runs in the store; plain ``.py`` modules run in
# their own namespaces, so there only a ``store.``-qualified binding (after ``import
# store``) reaches the store.
#
# Engine modules that hold family contract code. Any attribute write into them, or a
# rebinding of the module itself, refuses: a patched method of a contracted class runs
# instead of the verified code. The matched family's contract files add their modules.
_ENGINE_MODULES = ("ast", "bootstrap", "exports", "loader", "main", "parser", "script",
                   "translation")
# Writes into these contracted modules are reported overrides instead (see below).
_REPORTED_MODULES = frozenset({"substitutions"})
_REFUSED_FIXED = (
    r"\brenpy\s*\.\s*(?:change_language|known_languages|translate_string|load_language)"
    r"\s*=(?!=)",
    # Writes only: reading these settings changes nothing.
    r"\bconfig\s*\.\s*(?:defer_tl_scripts|new_translate_order)\s*=(?!=)",
)
_STORE_NAMES = r"(?:_init_language|Language|add_string_translation|_set_script_version)"
_REFUSED_STORE = (
    r"^[ \t]*(?:def|class)[ \t]+(?:_init_language|Language|_set_script_version)\b",
    # A store binding, optionally qualified by ``store.`` or ``renpy.store.``; attribute
    # writes such as ``persistent.Language`` and keyword arguments rebind nothing.
    r"(?<![\w.])(?:(?:renpy\s*\.\s*)?store\s*\.\s*)?" + _STORE_NAMES + r"\s*=(?!=)",
)
# In a plain Python module only the qualified form binds a store name.
_REFUSED_MODULE_STORE = (
    r"(?<![\w.])(?:renpy\s*\.\s*)?store\s*\.\s*" + _STORE_NAMES + r"\s*=(?!=)",
)
# Archive members read as text for the namespace and override scans; compiled members
# are never decoded.
_TEXT_MEMBERS = (".rpy", ".rpym", "_ren.py", ".py")
_SOURCE_MEMBERS = (".rpy", ".rpym", "_ren.py")
_COMPILED_MEMBERS = {".rpyc": (".rpy", "_ren.py"), ".rpymc": (".rpym",)}
_REPORTED_OVERRIDES = (
    r"\brenpy\s*\.\s*substitutions\s*\.[\w.]*\s*=(?!=)",
    r"\bconfig\s*\.\s*(?:language|translate_clean_stores|language_callbacks"
    r"|change_language_callbacks)\b",
    r"\b_?preferences\s*\.\s*language\s*=(?!=)",
    r"RENPY_LANGUAGE|RENPY_SEARCHPATH|RENPY_UPDATE_STRINGS|RENPY_UPDATE_TRANSLATIONS",
)
_REFUSED_IN_STORE = re.compile("|".join(f"(?:{p})" for p in _REFUSED_STORE))
_REFUSED_IN_MODULE = re.compile("|".join(f"(?:{p})" for p in _REFUSED_MODULE_STORE))
_REPORTED = re.compile("|".join(f"(?:{p})" for p in _REPORTED_OVERRIDES))


def contract_modules(files: Iterable[str]) -> tuple[str, ...]:
    """Dotted ``renpy`` modules whose writes refuse: the fixed set plus contract files."""
    modules = set(_ENGINE_MODULES)
    for name in files:
        if name.startswith("renpy/") and name.endswith(".py") and not name.startswith(
            "renpy/common/",
        ):
            dotted = name[6:-3].removesuffix("/__init__").replace("/", ".")
            if dotted and dotted.split(".")[0] not in _REPORTED_MODULES:
                modules.add(dotted)
    return tuple(sorted(modules))


@lru_cache(maxsize=16)
def refused_patterns(modules: tuple[str, ...]) -> re.Pattern[str]:
    """Engine write patterns for these contracted modules and the fixed engine names."""
    alternation = "|".join(
        r"\s*\.\s*".join(re.escape(part) for part in module.split("."))
        for module in sorted(modules, key=len, reverse=True)
    )
    patterns = (
        r"\brenpy\s*\.\s*(?:" + alternation + r")(?:\s*\.\s*\w+)*\s*=(?!=)",
        *_REFUSED_FIXED,
    )
    return re.compile("|".join(f"(?:{p})" for p in patterns))


_REFUSED = refused_patterns(contract_modules(()))


def _string_end(quote: str) -> re.Pattern[str]:
    """The rest of a string literal after its opening quote, closing quote included."""
    char = re.escape(quote[0])
    if len(quote) == 3:
        body = rf"(?:[^\\{char}]|\\.|{char}(?!{char}{char}))*"
    else:
        body = rf"(?:[^\\{char}]|\\.)*"
    return re.compile(body + re.escape(quote), re.S)


_STRING_END = {quote: _string_end(quote) for quote in ("'", '"', "`", "'''", '"""', "```")}
_SPECIAL = re.compile(r"['\"`#()\[\]{}]")


def top_level_code(text: str) -> bytearray:
    """1 for each character of code outside strings, comments and open brackets.

    Follows the Ren'Py lexer's logical lines, which also hold for valid Python: a
    quote (single or triple ``'``, ``"`` or backquote) may span lines and a backslash
    escapes the next character inside it, ``#`` outside a string starts a comment, and
    an open bracket continues the line. An unterminated string runs to the end.
    """
    mask = bytearray(len(text))
    depth = index = 0
    while index < len(text):
        found = _SPECIAL.search(text, index)
        end = found.start() if found else len(text)
        if depth == 0:
            mask[index:end] = b"\x01" * (end - index)
        if found is None:
            break
        char = found[0]
        index = end + 1
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth = max(0, depth - 1)
        elif char == "#":
            newline = text.find("\n", index)
            index = len(text) if newline < 0 else newline
        else:
            quote = char * 3 if text.startswith(char * 3, end) else char
            closed = _STRING_END[quote].match(text, end + len(quote))
            index = closed.end() if closed else len(text)
    return mask


def ascii_lower(value: str) -> str:
    """Case rule shared with the recipient: only ASCII letters are folded."""
    return value.translate(_ASCII_LOWER)


_ASCII_LOWER = {code: code + 32 for code in range(ord("A"), ord("Z") + 1)}


def _extension(name: str) -> bool:
    lowered = ascii_lower(name)
    return lowered.endswith((".rpe", ".rpe.py"))


def classify(name: str, siblings: set[str], top: bool) -> str | None:
    """Role of one non-namespace file found by the script walk, or None when ignored."""
    lowered = ascii_lower(name)
    if lowered.endswith(".rpt"):
        return "string_table"
    if lowered.endswith(("_ren.py", ".rpy", ".rpym")):
        return "script"
    if lowered.endswith(".py"):
        return "python_module"
    if lowered.endswith(".rpyc"):
        stem = lowered[:-5]
        return None if {stem + ".rpy", stem + "_ren.py"} & siblings else "compiled_only"
    if lowered.endswith(".rpymc"):
        return None if lowered[:-6] + ".rpym" in siblings else "compiled_only"
    if lowered.endswith(".rpa"):
        return "archive"
    if lowered.endswith(".rpi"):
        return "refused_archive"
    if top and lowered == "script_version.txt":
        return "script_version"
    return None


def walk(game: Path, language: str) -> dict[str, Any]:
    """Classify the engine-loaded inputs without reading file contents.

    Returns roles by relative path, archive paths, namespace entries (any file or
    folder under ``<root>/tl/<language>`` and any ``<language>.rpt``) and refusals.
    """
    game = checked_path(game)
    folded = ascii_lower(language)
    roles: dict[str, str] = {}
    archives: list[str] = []
    namespace: list[str] = []
    refusals: list[tuple[str, str]] = []
    count = 0
    for child in sorted(os.listdir(game)):
        if _extension(child):
            refusals.append(("extension", child))
    for root in SEARCH_ROOTS:
        base = checked_path(game / root)
        if not base.is_dir():
            continue
        for child in sorted(os.listdir(base)):
            lowered = ascii_lower(child)
            if _extension(child):
                refusals.append(("extension", root + "/" + child))
            elif lowered.endswith(".rpi") or (child.startswith(".") and lowered.endswith(".rpa")):
                refusals.append(("archive", root + "/" + child))
        prefix = ascii_lower(root) + "/tl/" + folded
        pending = [(base, root, 0)]
        while pending:
            directory, relative_dir, depth = pending.pop()
            entries = sorted(os.scandir(directory), key=lambda e: e.name)
            names = {ascii_lower(entry.name) for entry in entries}
            for entry in entries:
                count += 1
                if count > MAX_ENTRIES:
                    raise ValueError("Ren'Py game input entry limit exceeded.")
                if entry.name.startswith("."):
                    continue  # renpy.loader.walkdir skips dot names without descending.
                relative = relative_dir + "/" + entry.name
                info = entry.stat(follow_symlinks=False)
                if ambiguous_windows_name(entry.name) or entry.is_symlink() or getattr(
                    info, "st_file_attributes", 0,
                ) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    raise Diagnostic(
                        "Ren'Py game input path cannot be verified: {p0}", p0=relative,
                    )
                lowered = ascii_lower(relative)
                in_namespace = lowered == prefix or lowered.startswith(prefix + "/")
                if entry.is_dir(follow_symlinks=False):
                    if in_namespace:
                        namespace.append(relative)
                    if depth >= MAX_DEPTH:
                        raise ValueError("Ren'Py game input depth limit exceeded.")
                    pending.append((Path(entry.path), relative, depth + 1))
                    continue
                if in_namespace:
                    namespace.append(relative)
                    continue
                role = classify(entry.name, names, relative_dir == root)
                if role == "string_table" and ascii_lower(entry.name)[:-4] == folded:
                    namespace.append(relative)
                elif role == "archive":
                    archives.append(relative)
                elif role == "refused_archive":
                    refusals.append(("archive", relative))
                elif role is not None:
                    roles[relative] = role
    if len(roles) > MAX_INPUTS or len(archives) > MAX_ARCHIVES:
        raise ValueError("Ren'Py game input count limit exceeded.")
    return {"roles": dict(sorted(roles.items())), "archives": sorted(archives),
            "namespace": sorted(namespace), "refusals": sorted(refusals)}


def gamedir_candidates(executable: str) -> list[str]:
    """Directory names the root launcher's ``path_to_gamedir`` tries before ``game``.

    The engine takes the executable's basename up to its first dot, then every suffix
    that follows a space or an underscore. ``renpy`` is skipped by the engine; a
    candidate equal to ``game`` (ASCII case-insensitive, as Windows resolves it) is the
    bound folder itself and ends the list.
    """
    name = executable.split(".", 1)[0]
    candidates = [name]
    candidates += [name[index + 1:] for index, char in enumerate(name) if char in " _"]
    result = []
    for candidate in candidates:
        if ascii_lower(candidate) == "game":
            break
        if candidate != "renpy":
            result.append(candidate)
    return result


def launch_root_refusals(game: Path, executable: str) -> list[str]:
    """Root entries that move the engine away from the bound ``game`` tree or run code.

    ``renpy/bootstrap.py`` executes ``environment.txt`` (and, when the game path
    contains ``.app``, the one beside that bundle) and restores cleared variables such
    as ``RENPY_SEARCHPATH`` from it; ``base/update/version.json`` switches the base
    directory; a folder named after the executable replaces ``game``. Each refuses.
    """
    game = checked_path(game)
    refused = []
    if os.path.lexists(game / "environment.txt"):
        refused.append("environment.txt")
    alternate = os.path.abspath(os.path.join(game, "renpy_base"))
    if ".app" in alternate:
        bundle = alternate[:alternate.find(".app") + 4]
        if os.path.lexists(os.path.join(bundle, "environment.txt")):
            refused.append(Path(bundle, "environment.txt").as_posix())
    if os.path.lexists(game / "base" / "update" / "version.json"):
        refused.append("base/update/version.json")
    candidates = gamedir_candidates(executable)
    if "" in candidates:
        refused.append(executable)
    for candidate in candidates:
        if candidate and ambiguous_windows_name(candidate):
            refused.append(candidate)
        elif candidate and (game / candidate).is_dir():
            refused.append(candidate)
    return refused


def launch_executable(game: Path) -> Path:
    """The root game executable that starts Ren'Py: the one with a ``<stem>.py`` launcher.

    Installers add other root executables (for example ``unins000.exe``) without a
    launcher script; they never start the engine and are not bound. Exactly one root
    executable must have a regular launcher script beside it.
    """
    game = checked_path(game)
    executables = sorted(checked_path(p) for p in game.glob("*.exe") if p.is_file())
    paired = [p for p in executables if checked_path(game / (p.stem + ".py")).is_file()]
    if len(paired) == 1:
        return paired[0]
    if len(executables) == 1:
        raise Diagnostic(
            "Format 4 packages require the game's root launcher script: {p0}",
            p0=executables[0].stem + ".py",
        )
    raise ValueError("Select a build with one unambiguous root game executable.")


def _regular_size(path: Path) -> int:
    """Size of a regular, unlinked file; the recipient's identity check refuses links too."""
    path = checked_path(path)
    info = path.stat()
    if not path.is_file() or info.st_nlink != 1:
        raise Diagnostic("Ren'Py game input path cannot be verified: {p0}", p0=path.name)
    return info.st_size


def _hash(path: Path, *, keep_text: bool = False) -> tuple[str, int, bytes | None]:
    """SHA-256 and size of a regular, unlinked file."""
    path = checked_path(path)
    size = _regular_size(path)
    digest = sha256()
    keep = bytearray() if keep_text else None
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
            if keep is not None:
                keep.extend(block)
    return digest.hexdigest(), size, bytes(keep) if keep is not None else None


def _scan(
    text: str, label: str, *, game_script: bool, covered: list[list[int]],
    overrides: list[dict[str, Any]], store: bool = True,
    refused: re.Pattern[str] = _REFUSED,
) -> None:
    """Refuse language-delivery redefinitions; record reported game overrides.

    Engine common code is scanned too: there a refused pattern is accepted only on a
    line that a verified family contract digest covers (``covered`` spans). ``store``
    is False for plain Python modules, where only ``store.``-qualified bindings count.
    A store-name match binds only as top-level code: inside a string literal, a comment
    or an open call or literal (a keyword argument or key, also on a continuation line)
    it rebinds nothing.
    """
    bindings = _REFUSED_IN_STORE if store else _REFUSED_IN_MODULE
    mask: bytearray | None = None
    offset = 0
    for number, line in enumerate(text.split("\n"), 1):
        line_start, offset = offset, offset + len(line) + 1
        if line.lstrip().startswith("#"):
            continue
        binding = False
        for found in bindings.finditer(line):
            if mask is None:
                mask = top_level_code(text)
            if mask[line_start + found.start()]:
                binding = True
                break
        if binding or refused.search(line):
            if not game_script and any(start <= number <= end for start, end in covered):
                continue
            raise Diagnostic(
                "A game script redefines Ren'Py language delivery code: {p0}",
                p0=f"{label}:{number}",
            )
        if not game_script:
            continue
        match = _REPORTED.search(line)
        if match and len(overrides) < 256:
            overrides.append({"path": label, "line": number,
                              "target": re.sub(r"\s+", "", match[0]).rstrip("=")})


def script_inventory(
    game: Path, language: str, *, covered: dict[str, list[list[int]]],
    contract_files: Iterable[str] = (),
) -> dict[str, Any]:
    """Hash every engine-loaded input once and apply the namespace and override rules.

    Loose scripts and the text members of every archive (``.rpy``, ``.rpym``,
    ``_ren.py``, ``.py``) are scanned; archive members are read as bounded bytes, never
    unpickled or executed. Compiled scripts without a text source (loose orphans and
    archive members) cannot be scanned and are counted as a static-evidence gap.
    ``covered`` holds the ``renpy/common`` line spans that the matched runtime family's
    contract digests verify; ``contract_files`` (its contract file names) add their
    engine modules to the refused write patterns.
    """
    game = checked_path(game)
    refused = refused_patterns(contract_modules(contract_files))
    found = walk(game, language)
    for kind, path in found["refusals"]:
        if kind == "extension":
            raise Diagnostic("A Ren'Py extension cannot be verified: {p0}", p0=path)
        raise Diagnostic(
            "A Ren'Py archive cannot be verified for the target language namespace: {p0}",
            p0=path,
        )
    if found["namespace"]:
        raise Diagnostic(
            "The target language namespace already exists: {p0}", p0=found["namespace"][0],
        )
    header = re.compile(
        r"(?m)^[ \t]*translate[ \t]+" + re.escape(language) + r"[ \t]+"
    )
    inputs: dict[str, dict[str, Any]] = {}
    overrides: list[dict[str, Any]] = []
    scanned = 0
    unscanned = 0
    for relative, role in found["roles"].items():
        text_input = role in ("script", "python_module")
        if text_input:
            scanned += (game / relative).stat().st_size
            if scanned > MAX_SCAN_BYTES:
                raise ValueError("Ren'Py game input text scan limit exceeded.")
        digest, size, raw = _hash(game / relative, keep_text=text_input)
        inputs[relative] = {"path": relative, "sha256": digest, "bytes": size, "role": role}
        unscanned += role == "compiled_only"
        if raw is None:
            continue
        text = raw.decode("utf-8", "replace")
        if role == "script" and header.search(text):
            raise Diagnostic("Existing translate blocks for the target language: {p0}", p0=relative)
        _scan(text, relative, game_script=relative.startswith("game/"),
              covered=covered.get(relative, []), overrides=overrides,
              store=role == "script", refused=refused)
    archives = []
    folded = ascii_lower(language)
    loose = {ascii_lower(path) for path in found["roles"]}
    for relative in found["archives"]:
        path = checked_path(game / relative)
        try:
            index = read_index(path)
        except (ValueError, OSError) as exc:
            raise Diagnostic(
                "A Ren'Py archive cannot be verified for the target language namespace: {p0}",
                p0=relative,
            ) from exc
        root = "game" if ascii_lower(relative).startswith("game/") else "renpy/common"
        members = {ascii_lower(member.name) for member in index.members}
        script_bearing = False
        for member in index.members:
            name = ascii_lower(member.name)
            base = name.rsplit("/", 1)[-1]
            if name.startswith("tl/" + folded + "/") or base == folded + ".rpt":
                raise Diagnostic(
                    "The target language namespace already exists: {p0}",
                    p0=relative + ":" + member.name,
                )
            script_bearing |= name.endswith(_SCRIPT_MEMBERS) or name == "script_version.txt"
            for suffix, sources in _COMPILED_MEMBERS.items():
                if name.endswith(suffix):
                    stem = name[:-len(suffix)]
                    siblings = {stem + source for source in sources}
                    unscanned += not (siblings & members or {
                        ascii_lower(root) + "/" + sibling for sibling in siblings
                    } & loose)
        for member in index.members:
            name = ascii_lower(member.name)
            if not name.endswith(_TEXT_MEMBERS):
                continue
            label = relative + ":" + member.name
            scanned += member.length
            if scanned > MAX_SCAN_BYTES:
                raise ValueError("Ren'Py game input text scan limit exceeded.")
            try:
                text = index.read_member(member.name).decode("utf-8", "replace")
            except (ValueError, OSError) as exc:
                raise Diagnostic(
                    "A Ren'Py archive cannot be verified for the target language namespace: "
                    "{p0}", p0=label,
                ) from exc
            if name.endswith(_SOURCE_MEMBERS) and header.search(text):
                raise Diagnostic(
                    "Existing translate blocks for the target language: {p0}", p0=label,
                )
            _scan(text, label, game_script=root == "game", covered=[], overrides=overrides,
                  store=name.endswith(_SOURCE_MEMBERS), refused=refused)
        # Asset archives are bound by size and index digest, as in the manifest; only
        # script-bearing archives are read in full for their content digest.
        if script_bearing:
            digest, size, _ = _hash(path)
        else:
            size = _regular_size(path)
        if size != index.size or not index.unchanged():
            raise ValueError("Game script inputs changed during packaging.")
        entry: dict[str, Any] = {"path": relative, "bytes": size,
                                 "index_sha256": index.index_sha256,
                                 "role": "script_archive" if script_bearing else "asset_archive"}
        if script_bearing:
            entry["sha256"] = digest
        archives.append(entry)
    return {
        "policy": POLICY, "inputs": inputs, "archives": archives,
        "overrides": overrides,
        "unscanned_compiled": unscanned,
    }
