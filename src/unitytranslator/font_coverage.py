"""Static font glyph coverage evidence for the target texts of a Ren'Py project.

The check reads the character maps of font files under the game folder and lists the
characters of the current translations that each font lacks, with the script lines
that name the font file. It is evidence for the user, not a runtime claim: a listed
font may be unused, and game code, styles or ``config.font_replacement_map`` can pick
other fonts. Nothing is written under the game folder and no game code is executed.
Unity projects are not checked: their fonts live inside serialized game assets.
"""

import os
import re
import stat
import time
import unicodedata
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from unitytranslator.control_markers import _code, snapshot_member_sources
from unitytranslator.diagnostics import Diagnostic
from unitytranslator.filesystem import PolicyError, checked_path
from unitytranslator.font_cmap import (
    MAX_FACES_CHECKED,
    FaceCoverage,
    FontRead,
    read_bytes,
    read_font,
)
from unitytranslator.renpy_archive import MAX_MEMBER, read_index

if TYPE_CHECKING:
    from unitytranslator.repository import ProjectRepository

FORMAT = "unitytranslator-font-coverage"
FORMAT_VERSION = 1
LETTERS_VERSION = "letters-v1"
_RU = "абвгдеёжзийклмнопрстуфхцчшщъыьэюя"
_UK = "абвгґдеєжзиіїйклмнопрстуфхцчшщьюя"
# Letters a target language needs beyond ASCII, as validated data. Languages without an
# entry are checked against the characters of their translations only.
TARGET_LETTERS = {
    "en": "",
    "tr": "çÇğĞıİöÖşŞüÜ",
    "de": "äÄöÖüÜß",
    "es": "áÁéÉíÍñÑóÓúÚüÜ",
    "fr": "àÀâÂæÆçÇéÉèÈêÊëËîÎïÏôÔœŒùÙûÛüÜÿŸ",
    "it": "àÀèÈéÉìÌòÒùÙ",
    "pt": "áÁâÂãÃàÀçÇéÉêÊíÍóÓôÔõÕúÚ",
    "ru": _RU + _RU.upper(),
    "uk": _UK + _UK.upper(),
    "pl": "ąĄćĆęĘłŁńŃóÓśŚźŹżŻ",
    "cs": "áÁčČďĎéÉěĚíÍňŇóÓřŘšŠťŤúÚůŮýÝžŽ",
}
FONT_EXTENSIONS = (".ttf", ".otf", ".ttc", ".otc")
MAX_FONTS = 256
MAX_LIMIT_SAMPLE = 16  # Entries past MAX_FONTS still listed; the rest are only counted
MAX_FACES_TOTAL = 512  # Faces read per check, across all font files
MAX_ARCHIVE_FONTS = 64
MAX_ARCHIVE_BYTES = 256 * 1024 * 1024
MAX_ARCHIVES = 64  # Archive indexes read per check
MAX_ENTRIES = 200_000
MAX_DEPTH = 32
MAX_SECONDS = 30.0
MAX_NEEDED = 65_536
MAX_LISTED = 64
MAX_LOCATIONS = 5
MAX_EXAMPLES = 32
MAX_TEXT = 260
MAX_RESULT_FONTS = 64
NOTICE = (
    "Static evidence only: a listed font may be unused, and a game can choose fonts in "
    "code. Font replacement is not part of this version."
)
_SKIPPED_TOP = frozenset({"saves", "cache"})
_MARKUP = re.compile(r"\{\{|\[\[|\{[^{}]*\}|\[[^\[\]]*\]")
_LITERAL = re.compile(
    r"([\"'])((?:\d+@)?[^\"'\r\n]{1,260}?\.(?:ttf|otf|ttc|otc))\1", re.IGNORECASE,
)
_TAG = re.compile(r"(?<!\{)\{font=([^}\r\n]{1,260})\}")
_FACE = re.compile(r"(\d+)@")
_HIDDEN = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})


def letters_valid(table: dict[str, str]) -> bool:
    """Each entry: a base language subtag and at most 128 unrepeated NFC non-ASCII letters.

    The bundled table is source data; a test keeps it valid.
    """
    return all(
        re.fullmatch(r"[a-z]{2,3}", language) is not None and len(letters) <= 128
        and unicodedata.normalize("NFC", letters) == letters
        and len(set(letters)) == len(letters)
        and all(not c.isascii() and unicodedata.category(c).startswith("L") for c in letters)
        for language, letters in table.items()
    )


def target_letters(language: str) -> str | None:
    """The fixed letters of a target language tag, or None without a table entry."""
    for key in (language, language.split("-", 1)[0].lower()):
        if key in TARGET_LETTERS:
            return TARGET_LETTERS[key]
    return None


def safe_text(value: str) -> str:
    """Untrusted names and script text with control, format and bidi characters escaped."""
    escaped = "".join(
        f"\\u{ord(c):04x}" if unicodedata.category(c) in _HIDDEN else c for c in value
    )
    return escaped if len(escaped) <= MAX_TEXT else escaped[:MAX_TEXT - 1] + "…"


def visible_characters(codepoints: Iterable[int]) -> list[str]:
    """Letters, digits, punctuation and symbols as text; anything else as U+XXXX."""
    shown = []
    for codepoint in codepoints:
        character = chr(codepoint)
        category = unicodedata.category(character)
        shown.append(character if category[0] in "LNPS" else f"U+{codepoint:04X}")
    return shown


def _characters(text: str, into: set[int]) -> None:
    plain = _MARKUP.sub(
        lambda match: match[0][0] if match[0] in ("{{", "[[") else "", text,
    )
    for character in plain:
        if character in "\t\n\r " or unicodedata.category(character) in ("Cc", "Cf", "Cs"):
            continue
        into.add(ord(character))


_SCOPE = (
    "FROM text_units u JOIN source_descriptors d ON d.id=u.logical_source_id {join} "
    "WHERE u.active=1 AND d.active=1 AND d.adapter_id IN ('renpy-templates','renpy-scripts')"
)


def _texts(repo: "ProjectRepository") -> tuple[set[int], set[int], dict[str, int], bool]:
    """Characters of current target texts and of source texts, streamed with a cursor.

    Target texts are the current revisions of approved, translated and needs-review
    records (a needs-review record may have none) and editor drafts of the current
    source revision; drafts of an older source text are counted, not used.
    """
    needed: set[int] = set()
    source: set[int] = set()
    counts = Counter({"approved": 0, "candidates": 0, "drafts": 0, "stale_drafts": 0})
    for index, (status, text) in enumerate(repo.db.execute(
        "SELECT w.status,t.text " + _SCOPE.format(join=(
            "JOIN work_items w ON w.unit_id=u.unit_id "
            "JOIN translation_revisions t ON t.id=w.translation_revision"
        )) + " AND w.status IN ('approved','translated','needs_review')"
    )):
        if index % 4096 == 0:
            repo.check_cancelled()
        counts["approved" if status == "approved" else "candidates"] += 1
        _characters(text, needed)
    for current, text in repo.db.execute(
        "SELECT e.source_revision=u.source_revision,e.text "
        + _SCOPE.format(join="JOIN editor_drafts e ON e.unit_id=u.unit_id")
    ):
        if not current:
            counts["stale_drafts"] += 1
            continue
        counts["drafts"] += 1
        _characters(text, needed)
    for index, (text,) in enumerate(repo.db.execute(
        "SELECT s.source_text "
        + _SCOPE.format(join="JOIN source_revisions s ON s.id=u.source_revision")
    )):
        if index % 4096 == 0:
            repo.check_cancelled()
        _characters(text, source)
    truncated = len(needed) > MAX_NEEDED
    if truncated:
        needed = set(sorted(needed)[:MAX_NEEDED])
    return needed, source, dict(counts), truncated


def _is_link(entry: os.DirEntry[str]) -> bool:
    info = entry.stat(follow_symlinks=False)
    return entry.is_symlink() or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


class _Discovery:
    def __init__(self, repo: "ProjectRepository", game: Path):
        self.repo = repo
        self.game = game
        self.fonts: list[dict[str, Any]] = []
        self.archives: list[str] = []
        self.limits = Counter({"skipped_links": 0, "path_policy": 0, "io": 0,
                               "fonts_not_listed": 0, "archives_not_indexed": 0})
        self.flags = {"entry_limit": False, "time_limit": False, "font_limit": False,
                      "archive_limit": False}
        self.omitted: Counter[str] = Counter()  # Font entries counted, not listed, by reason
        self.started = time.monotonic()
        self.entries = 0

    def expired(self) -> bool:
        if time.monotonic() - self.started > MAX_SECONDS:
            self.flags["time_limit"] = True
        return self.flags["time_limit"]

    def omit(self, reason: str) -> None:
        self.flags["font_limit"] |= reason == "limit"
        self.omitted[reason] += 1
        self.limits["fonts_not_listed"] += 1

    def add(self, entry: dict[str, Any]) -> bool:
        """Keep an entry, or past the caps only count it; True when it was kept."""
        if len(self.fonts) >= MAX_FONTS:
            self.flags["font_limit"] = True
            entry.update(status="not_checked", reason="limit")
            if len(self.fonts) >= MAX_FONTS + MAX_LIMIT_SAMPLE:
                self.omit("limit")
                return False
        self.fonts.append(entry)
        return True

    def walk(self, root: Path, origin: str, *, recursive: bool) -> None:
        pending = [(root, 0)]
        while pending:
            self.repo.check_cancelled()
            directory, depth = pending.pop()
            entries, stop = [], False
            try:
                with os.scandir(checked_path(directory)) as listing:
                    # Count while listing, so a huge folder is never held or sorted whole.
                    for item in listing:
                        self.entries += 1
                        if self.entries > MAX_ENTRIES:
                            self.flags["entry_limit"] = stop = True
                            break
                        if self.entries % 4096 == 0 and self.expired():
                            stop = True
                            break
                        entries.append(item)
            except PolicyError:
                self.limits["path_policy"] += 1
                continue
            except (OSError, ValueError):
                self.limits["io"] += 1
                continue
            entries.sort(key=lambda item: item.name)
            for entry in entries:
                if self.expired():
                    return
                if entry.name.startswith("."):
                    continue  # Skipped by policy, as the installer's input scan does.
                try:
                    if _is_link(entry):
                        self.limits["skipped_links"] += 1
                        continue
                    relative = Path(entry.path).relative_to(self.game).as_posix()
                    if entry.is_dir(follow_symlinks=False):
                        top = relative.split("/")
                        if recursive and not (
                            len(top) == 2 and top[1].casefold() in _SKIPPED_TOP
                        ):
                            if depth + 1 >= MAX_DEPTH:
                                self.flags["entry_limit"] = True
                            else:
                                pending.append((Path(entry.path), depth + 1))
                        continue
                    if not entry.is_file(follow_symlinks=False):
                        continue
                except PolicyError:
                    self.limits["path_policy"] += 1
                    continue
                except (OSError, ValueError):
                    self.limits["io"] += 1
                    continue
                folded = entry.name.casefold()
                if folded.endswith(FONT_EXTENSIONS):
                    key = relative.removeprefix("game/") if origin == "game" else entry.name
                    self.add({"path": relative, "origin": origin, "container": None,
                              "member": None, "key": key.casefold()})
                elif recursive and folded.endswith(".rpa"):
                    if len(self.archives) < MAX_ARCHIVES:
                        self.archives.append(relative)
                    else:
                        self.flags["archive_limit"] = True
                        self.limits["archives_not_indexed"] += 1
            if stop:
                return

    def archive(self, relative: str) -> None:
        try:
            index = read_index(checked_path(self.game / relative))
        except (ValueError, OSError):
            self.add({"path": relative, "origin": "archive", "container": relative,
                      "member": None, "key": None, "status": "not_checked",
                      "reason": "archive_unreadable"})
            return
        members = [member for member in index.members
                   if member.name.casefold().endswith(FONT_EXTENSIONS)]
        members.sort(key=lambda item: item.name)
        for listed, member in enumerate(members, 1):
            if listed > MAX_ARCHIVE_FONTS:
                # Counted only, so one large archive cannot fill the listed entries.
                self.omit("limit")
                continue
            entry: dict[str, Any] = {
                "path": relative + ":" + member.name, "origin": "archive",
                "container": relative, "member": member.name, "key": member.name.casefold(),
                "bytes": member.length,
            }
            if member.length > MAX_MEMBER:
                entry.update(status="not_checked", reason="archive_member_too_large")
            if self.add(entry) and "status" not in entry:
                entry["_index"] = index  # Held only for entries that will be read.


def _read_loose(game: Path, relative: str) -> tuple[FontRead | None, int | None, str | None]:
    """Read one loose font through a verified handle; None and a reason when skipped."""
    try:
        path = checked_path(game / relative)
        before = os.lstat(path)
        with path.open("rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or (
                info.st_dev, info.st_ino, info.st_size,
            ) != (before.st_dev, before.st_ino, before.st_size):
                return None, None, "changed"

            def read_at(offset: int, length: int) -> bytes:
                stream.seek(offset)
                return stream.read(length)

            return read_font(read_at, info.st_size), info.st_size, None
    except PolicyError:
        return None, None, "path_policy"
    except (OSError, ValueError):
        return None, None, "io"


def _face_result(
    face: FaceCoverage, needed: list[int], letters: set[int], source: set[int],
) -> dict[str, Any]:
    if face.status != "read":
        return {"index": face.index, "status": "unknown", "reason": face.reason,
                "cmap": None, "glyphs": face.glyphs}
    absent = face.missing(needed)
    new = [c for c in absent if c not in letters and c not in source]
    return {
        "index": face.index, "status": "read", "reason": None,
        "cmap": face.cmap, "glyphs": face.glyphs,
        "missing_letters": "".join(chr(c) for c in absent if c in letters),
        "missing_new": "".join(chr(c) for c in new[:MAX_LISTED]),
        "missing_new_count": len(new),
        "missing_in_source_count": sum(c not in letters and c in source for c in absent),
    }


def _references(
    repo: "ProjectRepository", fonts: list[dict[str, Any]], discovery: _Discovery,
) -> dict[str, Any]:
    members, counts = snapshot_member_sources(repo)
    by_key: dict[str, list[dict[str, Any]]] = {}
    by_name: dict[str, list[dict[str, Any]]] = {}
    engine: dict[str, dict[str, Any]] = {}
    for font in fonts:
        if font.get("key") is None:
            continue
        if font["origin"] == "engine":
            engine.setdefault(font["key"], font)
        else:
            by_key.setdefault(font["key"], []).append(font)
        by_name.setdefault(font["key"].rsplit("/", 1)[-1], []).append(font)
    unresolved: list[dict[str, Any]] = []
    dynamic: list[dict[str, Any]] = []
    tally = Counter({"unresolved": 0, "dynamic": 0, "literal": 0, "font_tag": 0})

    def resolve(text: str, file: str, container: str, line: int, kind: str) -> None:
        tally[kind] += 1
        face = _FACE.match(text.lstrip())
        name = _FACE.sub("", text, count=1).strip().replace("\\", "/").removeprefix("./")
        key = name.casefold()
        location = {"file": safe_text(file), "container": safe_text(container),
                    "line": line, "kind": kind}
        target, match = None, "path"
        candidates = by_key.get(key, [])
        loose = [font for font in candidates if font["origin"] == "game"]
        if len(candidates) == 1:
            target = candidates[0]
        elif len(loose) == 1:
            # Ren'Py opens a loose game file before searching archives.
            target = loose[0]
        elif "/" not in key and key in engine:
            target = engine[key]
        elif len(by_name.get(key.rsplit("/", 1)[-1], ())) == 1:
            target, match = by_name[key.rsplit("/", 1)[-1]][0], "name"
        if target is None:
            tally["unresolved"] += 1
            if len(unresolved) < MAX_EXAMPLES:
                unresolved.append({"text": safe_text(text), **location})
            return
        target["reference_count"] = target.get("reference_count", 0) + 1
        # Ren'Py opens face N of a collection for "N@file", and face 0 otherwise.
        named = target.setdefault("named_faces", [])
        number = int(face[1]) if face and len(face[1]) <= 6 else 0
        if number not in named and len(named) < MAX_FACES_CHECKED:
            named.append(number)
        if len(target.setdefault("references", [])) < MAX_LOCATIONS:
            target["references"].append({**location, "match": match})

    complete = True
    for container, name, text in members:
        repo.check_cancelled()
        if discovery.expired():
            complete = False
            break
        folded = text.casefold()
        if ".tt" not in folded and ".ot" not in folded and "{font=" not in folded:
            continue
        file = container + ":" + name if container.casefold().endswith(".rpa") else name
        for number, raw in enumerate(text.splitlines(), 1):
            lowered = raw.casefold()
            if ".tt" not in lowered and ".ot" not in lowered and "{font=" not in lowered:
                continue
            line = _code(raw)
            for match in _LITERAL.finditer(line):
                resolve(match[2], file, container, number, "literal")
            for match in _TAG.finditer(line):
                value = match[1].strip().strip("\"'")
                if value.casefold().endswith(FONT_EXTENSIONS):
                    resolve(value, file, container, number, "font_tag")
                    continue
                tally["dynamic"] += 1
                if len(dynamic) < MAX_EXAMPLES // 4:
                    dynamic.append({"text": safe_text(match[1]), "file": safe_text(file),
                                    "line": number})
    return {
        "status": "listed", "reason": None, "complete": complete,
        "members": counts["members"],
        "unreadable_members": counts["unreadable"],
        "literal_count": tally["literal"], "font_tag_count": tally["font_tag"],
        "unresolved": unresolved, "unresolved_count": tally["unresolved"],
        "dynamic": dynamic, "dynamic_count": tally["dynamic"],
    }


def _not_checked(repo: "ProjectRepository", reason: str, engine: str) -> dict[str, Any]:
    return {
        "format": FORMAT, "format_version": FORMAT_VERSION, "project_id": repo.project_id,
        "engine": engine, "status": "not_checked", "reason": reason,
        "target_language": repo.target_language, "fonts": [], "notice": NOTICE,
    }


def check(repo: "ProjectRepository") -> dict[str, Any]:
    """Font coverage evidence for the current project; never writes under the game."""
    adapters = {row[0] for row in repo.db.execute(
        "SELECT DISTINCT d.adapter_id FROM text_units u "
        "JOIN source_descriptors d ON d.id=u.logical_source_id "
        "WHERE u.active=1 AND d.active=1"
    )}
    if not adapters:
        return _not_checked(repo, "no_sources", "unknown")
    if not adapters <= {"renpy-templates", "renpy-scripts"}:
        # Unity fonts are serialized Font/TMP assets; no safe, cheap reader exists here.
        return _not_checked(repo, "unity_fonts_in_assets", "unity")
    try:
        game = checked_path(repo.paths.game)
        root = checked_path(game / "game")
        available = root.is_dir()
    except (OSError, ValueError):
        available = False
    if not available:
        return _not_checked(repo, "game_unavailable", "renpy")
    letters_text = target_letters(repo.target_language)
    letters = {ord(c) for c in letters_text or ""}
    found, source, texts, truncated = _texts(repo)
    needed = sorted(found | letters)
    discovery = _Discovery(repo, game)
    discovery.walk(root, "game", recursive=True)
    common = game / "renpy" / "common"
    try:
        if checked_path(common).is_dir():
            discovery.walk(common, "engine", recursive=False)
    except (OSError, ValueError):
        discovery.limits["path_policy"] += 1
    archive_bytes = faces_read = 0
    for position, relative in enumerate(discovery.archives):
        repo.check_cancelled()
        full = len(discovery.fonts) >= MAX_FONTS + MAX_LIMIT_SAMPLE
        if full or discovery.expired():
            # Past the listed-font cap an index could only add counts.
            discovery.flags["archive_limit"] |= full
            discovery.limits["archives_not_indexed"] += len(discovery.archives) - position
            break
        discovery.archive(relative)
    for font in discovery.fonts:
        repo.check_cancelled()
        if font.get("status") == "not_checked":
            continue
        if discovery.expired() or faces_read >= MAX_FACES_TOTAL:
            font.pop("_index", None)
            font.update(status="not_checked", reason="limit")
            discovery.flags["font_limit"] |= not discovery.flags["time_limit"]
            continue
        result: FontRead | None
        skipped: str | None
        if font["origin"] == "archive":
            index = font.pop("_index")
            archive_bytes += font["bytes"]
            if archive_bytes > MAX_ARCHIVE_BYTES:
                font.update(status="not_checked", reason="limit")
                discovery.flags["font_limit"] = True
                continue
            try:
                result = read_bytes(index.read_member(font["member"]))
            except (ValueError, OSError):
                result = None
            size, skipped = font["bytes"], "archive_unreadable"
        else:
            result, size, skipped = _read_loose(game, font["path"])
        if result is None:
            font.update(status="not_checked", reason=skipped)
            continue
        font["bytes"] = size
        font["faces_total"] = result.faces_total
        faces_read += len(result.faces)
        if result.status == "unreadable":
            font.update(status="unreadable", reason=result.reason, faces=[])
            continue
        faces = [_face_result(face, needed, letters, source) for face in result.faces]
        if result.status != "read":
            font.update(status="unknown", reason=result.reason, faces=faces)
            continue
        lacking = any(face["status"] == "read" and (
            face["missing_letters"] or face["missing_new"]) for face in faces)
        # A collection is covered only when every face Ren'Py could open was read.
        unread = next((face["reason"] for face in faces if face["status"] != "read"), None)
        if lacking:
            font.update(status="lacking", reason=None, faces=faces)
        elif unread is not None or result.faces_total > len(faces):
            font.update(status="partial", reason="faces_unknown" if unread is not None
                        else "faces_not_checked", faces=faces)
        else:
            font.update(status="covered", reason=None, faces=faces)
    templates_only = "renpy-scripts" not in adapters
    try:
        references = (
            {"status": "unavailable", "reason": "template_input"} if templates_only
            else _references(repo, discovery.fonts, discovery)
        )
    except (ValueError, Diagnostic):
        references = {"status": "unavailable", "reason": "snapshot_unreadable"}
    fonts = []
    for font in discovery.fonts:
        font.pop("key", None)
        font.pop("_index", None)
        fonts.append({
            "path": safe_text(font["path"]), "origin": font["origin"],
            "container": safe_text(font["container"]) if font["container"] else None,
            "member": safe_text(font["member"]) if font["member"] else None,
            "bytes": font.get("bytes"), "status": font.get("status", "not_checked"),
            "reason": font.get("reason"), "faces": font.get("faces", []),
            "faces_total": font.get("faces_total", 0),
            "references": font.get("references", []),
            "reference_count": font.get("reference_count", 0),
            "named_faces": sorted(font.get("named_faces", [])),
        })
    return {
        "format": FORMAT, "format_version": FORMAT_VERSION, "project_id": repo.project_id,
        "engine": "renpy", "status": "checked", "reason": None,
        "target_language": repo.target_language,
        "letters": {"version": LETTERS_VERSION, "language": repo.target_language,
                    "characters": letters_text, "fixed": letters_text is not None},
        "needed": {"letters": len(letters), "translation_characters": len(found),
                   "new_in_translations": len(found - letters - source),
                   "texts": texts, "truncated": truncated},
        "fonts": fonts, "references": references,
        "limits": {**discovery.limits, **discovery.flags},
        "omitted_fonts": dict(sorted(discovery.omitted.items())),
        "notice": NOTICE,
    }


def _summary_face(font: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    """The interface state of a font from the face Ren'Py opens: face 0, or "N@file" faces.

    Returns covered, lacking (with the first lacking face), unreadable or not_checked.
    """
    if font["status"] not in ("covered", "lacking", "partial", "unknown"):
        return ("unreadable" if font["status"] == "unreadable" else "not_checked"), None
    faces = {face["index"]: face for face in font["faces"]}
    states = set()
    for number in font.get("named_faces") or [0]:
        face = faces.get(number)
        if face is None:
            states.add("not_checked")  # Beyond the faces read, or not in the file.
        elif face["status"] != "read":
            states.add("unreadable")
        elif face["missing_letters"] or face["missing_new"]:
            return "lacking", face
    for state in ("unreadable", "not_checked"):
        if state in states:
            return state, None
    return "covered", None


def summary(report: dict[str, Any]) -> dict[str, Any]:
    """A bounded view of a report for the interface; the report file keeps the detail."""
    fonts = report.get("fonts", [])
    states = [(font, *_summary_face(font)) for font in fonts]
    counts = Counter(state for _, state, _ in states)
    read = [font for font, state, _ in states if state in ("covered", "lacking")]
    omitted = sum(report.get("omitted_fonts", {}).values())
    limits = report.get("limits", {})
    lacking = []
    for font, _, face in sorted(
        (item for item in states if item[2] is not None),
        key=lambda item: (-item[0]["reference_count"], item[0]["path"]),
    ):
        if face is None:
            continue
        characters = visible_characters(
            sorted({ord(c) for c in face["missing_letters"] + face["missing_new"]})
        )
        reference = font["references"][0] if font["references"] else None
        lacking.append({
            "path": font["path"], "origin": font["origin"],
            "characters": characters[:24], "more_characters": len(characters) > 24,
            "location": f"{reference['file']}:{reference['line']}" if reference else None,
            "reference_count": font["reference_count"],
        })
    return {
        "status": report["status"], "reason": report.get("reason"),
        "target_language": report.get("target_language"),
        "game_fonts": sum(font["origin"] != "engine" for font in read),
        "engine_fonts": sum(font["origin"] == "engine" for font in read),
        "found": len(fonts) + omitted,
        "lacking_count": len(lacking),
        "unreadable": counts["unreadable"],
        "not_checked": counts["not_checked"] + omitted,
        "limits_reached": any(value is True for value in limits.values())
        or omitted > 0 or bool(limits.get("archives_not_indexed")),
        "lacking": lacking[:MAX_RESULT_FONTS],
    }
