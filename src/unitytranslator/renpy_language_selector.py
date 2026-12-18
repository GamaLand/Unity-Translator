"""Fixed, app-authored Ren'Py language selector for format-4 packages.

The selector is not generated from project or model text. Its only variable is the
validated Ren'Py language identifier, inserted by plain replacement into fixed
double-quoted literals and one comment. An ``init 999 python hide:`` block defines a
local function and appends one ``renpy.Keymap`` to ``config.underlay``: no store name,
label, screen or persistent value is defined, and nothing runs until Alt+L is pressed.
The bundled recipient renders the same template and requires equal bytes.
"""

import re
from hashlib import sha256

SELECTOR_TEMPLATE = "renpy-language-selector-v1"
SELECTOR_STEM = "unitytranslator_language_selector"
SELECTOR_PATH = "game/" + SELECTOR_STEM + ".rpy"
SELECTOR_ZIP_FILE = "selector/" + SELECTOR_STEM + ".rpy"
SELECTOR_KEYSYM = "alt_K_l"
SELECTOR_KEY_LABEL = "Alt+L"
# Script names Ren'Py would merge with the selector: the same path stem at the top of
# either script root, as a loose file, a folder or an archive member.
SELECTOR_SUFFIXES = (".rpy", ".rpyc", ".rpym", ".rpymc", "_ren.py")
_LINES = (
    "# UnityTranslator language selector (renpy-language-selector-v1).",
    "# Added by a UnityTranslator language patch and removed with it. Fixed text:",
    "# it defines no store variables, labels or screens and switches the language",
    "# with renpy.change_language, as the Language action does.",
    "# Alt+L switches between the original language and {language}.",
    "",
    "init 999 python hide:",
    "",
    "    def unitytranslator_toggle_language():",
    '        if _preferences.language == "{language}":',
    "            renpy.change_language(None)",
    '        elif "{language}" in renpy.known_languages():',
    '            renpy.change_language("{language}")',
    "",
    "    config.underlay.append(renpy.Keymap(alt_K_l=unitytranslator_toggle_language))",
)
TEMPLATE = ("\n".join(_LINES) + "\n").encode("ascii")
TEMPLATE_SHA256 = "69577eee688960c39c887a4f47d3567aa5f8c5ce0a8f3e3b6f2a2820b8bbc993"
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}", re.ASCII)
_RESERVED = frozenset({"None", "python", "style", "default", "strings"})


def selector_bytes(language: str) -> bytes:
    """Render the fixed selector for one validated Ren'Py language identifier."""
    if (
        not isinstance(language, str) or _IDENTIFIER.fullmatch(language) is None
        or language in _RESERVED
    ):
        raise ValueError("Select an explicit non-default Ren'Py language identifier.")
    if sha256(TEMPLATE).hexdigest() != TEMPLATE_SHA256:
        raise ValueError("The language selector template changed.")
    # Plain replacement: the identifier never passes through a format string.
    return TEMPLATE.replace(b"{language}", language.encode("ascii"))


def selector_manifest(language: str, contracts_sha256: str) -> dict[str, object]:
    """The ``language_selector`` object of a format-4 package.json."""
    raw = selector_bytes(language)
    return {
        "template": SELECTOR_TEMPLATE, "path": SELECTOR_PATH, "file": SELECTOR_ZIP_FILE,
        "key": SELECTOR_KEYSYM, "contracts_sha256": contracts_sha256,
        "sha256": sha256(raw).hexdigest(), "bytes": len(raw),
    }
