"""Immutable glossary/style versions and selection of applicable rules."""

import json
import re
from collections import OrderedDict
from collections.abc import Callable, Iterable
from functools import lru_cache
from hashlib import sha256
from threading import Lock
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from unitytranslator.control_markers import (
    ControlMarker,
    contains_marker,
    policy_document,
    validated,
)
from unitytranslator.glossary_match import fold, term_pattern
from unitytranslator.presentation_tags import policy_document as presentation_policy_document
from unitytranslator.presentation_tags import validated as validated_presentation_tags
from unitytranslator.repository import (
    CONTROL_MARKERS_SETTING,
    PRESENTATION_TAGS_SETTING,
    ProjectRepository,
    canonical,
    descriptor_format_rules,
    now,
)
from unitytranslator.validation import PROTECTED_FORMAT_VERSION, unprotected_text

# Which records a glossary rule applies to. ``all`` is the legacy meaning and the
# default; it is omitted from stored payloads (``GlossaryRule.document``).
GlossaryScope = Literal["all", "interface", "interface_label", "dialogue"]
GLOSSARY_SCOPES: tuple[GlossaryScope, ...] = ("all", "interface", "interface_label", "dialogue")
# Category class each restricted scope needs (``scope_class``).
SCOPE_CLASS: dict[str, str] = {
    "interface": "interface", "interface_label": "interface", "dialogue": "dialogue",
}
# glossary-scope-classes-v1: a frozen copy of the category words of review-checks v6/v7
# length classes. Stored glossary versions are immutable, so these sets never follow
# later review-check changes; a different classification needs a new scope value.
SCOPE_INTERFACE_WORDS_V1 = frozenset({
    "ui", "menu", "menus", "button", "buttons", "btn", "label", "labels", "interface",
    "hud", "tab", "tabs", "option", "options", "setting", "settings", "title", "titles",
    "header", "headers", "control", "controls", "keybind", "keybinds",
})
SCOPE_DIALOGUE_WORDS_V1 = frozenset({
    "dialog", "dialogs", "dialogue", "dialogues", "conversation", "conversations",
    "subtitle", "subtitles", "description", "descriptions", "desc", "journal", "forum",
    "keypost", "lore", "story", "quest", "quests", "tutorial", "tutorials", "book",
    "books", "letter", "letters", "note", "notes", "message", "messages", "codex",
    "narration",
})
_CATEGORY_WORDS = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])")
# Leading and trailing punctuation, symbols and spaces around an interface label.
_LABEL_EDGES = re.compile(r"^[\W_]+|[\W_]+$")
SCOPE_MISMATCH = "A glossary rule's category does not belong to its scope."


@lru_cache(maxsize=1024)
def scope_class(category: str | None) -> str | None:
    """``interface``, ``dialogue`` or None (unclassified) for a record category.

    Ren'Py ``interface`` (menu choices and string-table text) and I2 ``UI``/``Menu``
    keys are interface; Ren'Py ``dialogue`` (narration included) and I2
    ``Dialogue``/``Subtitles`` are dialogue. Other categories get only ``all`` rules.
    """
    if category is None:
        return None
    words = {word.lower() for word in _CATEGORY_WORDS.findall(category)}
    if words & SCOPE_INTERFACE_WORDS_V1:
        return "interface"
    if words & SCOPE_DIALOGUE_WORDS_V1:
        return "dialogue"
    return None


class GlossaryRule(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    source: str = Field(min_length=1, max_length=200)
    target: str = Field(min_length=1, max_length=200)
    kind: Literal["preserve_name", "preferred_translation"]
    category: str | None = None
    case_sensitive: bool = False
    word_boundary: bool = True
    scope: GlossaryScope = "all"

    def applies(self, category: str) -> bool:
        """The rule's category (exact) and scope (category class) admit ``category``.

        ``interface_label`` additionally needs the term to be the whole visible text,
        checked by ``CompiledGlossary.relevant`` and policy impact marking.
        """
        if self.category is not None and self.category != category:
            return False
        return self.scope == "all" or scope_class(category) == SCOPE_CLASS[self.scope]

    def document(self) -> dict[str, Any]:
        """The stored form: ``model_dump`` without ``scope`` when it is ``all``.

        Legacy and all-text rules keep byte-identical payloads and version IDs.
        """
        value = self.model_dump()
        if self.scope == "all":
            del value["scope"]
        return value

    def scope_consistent(self) -> bool:
        """An explicit category must belong to a restricted scope's category class."""
        return self.category is None or self.scope == "all" or (
            scope_class(self.category) == SCOPE_CLASS[self.scope]
        )

    def pattern(self, language: str, *, target: bool) -> re.Pattern[str]:
        """The cached term pattern; search it in ``self.prepare(text, language, ...)``."""
        verbatim = target and self.kind == "preserve_name"
        exact_case = self.case_sensitive or verbatim
        term = self.target if target else self.source
        return term_pattern(
            fold(term, language, exact_case), language,
            # Inflection applies to translated terms only; names keep their spelling.
            inflect=target, word_boundary=self.word_boundary, verbatim=verbatim,
            exact_case=exact_case,
        )

    def prepare(self, text: str, language: str, *, target: bool) -> str:
        return fold(text, language, self.case_sensitive or (
            target and self.kind == "preserve_name"
        ))

    def matches(
        self, text: str, category: str, target: bool = False, *, language: str | None = None
    ) -> bool:
        """The term occurs in unmasked ``text`` of an admitted category.

        An ``interface_label`` rule matches anywhere here; ``CompiledGlossary.relevant``
        and policy impact marking add the masked whole-text test.
        """
        if not self.applies(category):
            return False
        language = language or ("tr" if target else "en")
        return self.pattern(language, target=target).search(
            self.prepare(text, language, target=target)
        ) is not None


def whole_label(
    rule: GlossaryRule, source: re.Pattern[str], masked: str, language: str,
) -> bool:
    """The masked visible text, with or without edge punctuation, is exactly the term.

    The text is tried as written and without its leading and trailing punctuation, so
    ``Save`` matches ``Save:`` and a term with its own edge punctuation (``Load
    Game...``, ``Continue?``) matches its label.
    """
    text = masked.strip()
    return any(
        source.fullmatch(fold(label, language, rule.case_sensitive)) is not None
        for label in dict.fromkeys((text, _LABEL_EDGES.sub("", text)))
    )


def prompt_rule(rule: GlossaryRule) -> dict[str, Any]:
    """A rule as the translate prompts receive it: the legacy fields without ``scope``."""
    value = rule.model_dump()
    del value["scope"]
    return value


class CompiledGlossary:
    """One glossary version's rules with their source and target patterns compiled.

    Source terms match with word boundaries; target terms are inflection-tolerant per
    ``glossary_match``. A preserved name must appear verbatim: as the rule writes it
    or exactly as it occurs in the source text (for example in an all-caps title).
    Relevance and violations ignore protected tokens and tags of the record's format
    rules (``format_rules``; the I2 protected format unless a caller passes another).
    """

    def __init__(
        self, rules: Iterable[GlossaryRule], source_language: str, target_language: str,
    ) -> None:
        self.rules = tuple(rules)
        self.source_language = source_language
        self.target_language = target_language
        self._compiled = {
            id(rule): (
                rule.pattern(source_language, target=False),
                rule.pattern(target_language, target=True),
            )
            for rule in self.rules
        }

    def _patterns(self, rule: GlossaryRule) -> tuple[re.Pattern[str], re.Pattern[str]]:
        compiled = self._compiled.get(id(rule))
        if compiled is None:
            compiled = (
                rule.pattern(self.source_language, target=False),
                rule.pattern(self.target_language, target=True),
            )
        return compiled

    def relevant(
        self, text: str, category: str, *, format_rules: str = PROTECTED_FORMAT_VERSION,
    ) -> list[GlossaryRule]:
        """Rules of this category whose source term occurs in ``text``.

        Protected tokens and tags of ``format_rules`` are masked first, so a term that
        occurs only inside a placeholder or tag is not relevant. Scoped rules apply only
        to their category class; an ``interface_label`` term must be the whole text.
        """
        text = unprotected_text(text, format_rules)
        folded: dict[bool, str] = {}
        result = []
        for rule in self.rules:
            if not rule.applies(category):
                continue
            if rule.case_sensitive not in folded:
                folded[rule.case_sensitive] = fold(
                    text, self.source_language, rule.case_sensitive
                )
            if not self._patterns(rule)[0].search(folded[rule.case_sensitive]):
                continue
            if rule.scope == "interface_label" and not self._whole_label(rule, text):
                continue
            result.append(rule)
        return result

    def _whole_label(self, rule: GlossaryRule, text: str) -> bool:
        return whole_label(rule, self._patterns(rule)[0], text, self.source_language)

    def violations(
        self, source_text: str, translation: str, category: str,
        rules: Iterable[GlossaryRule] | None = None, *,
        format_rules: str = PROTECTED_FORMAT_VERSION,
    ) -> list[GlossaryRule]:
        """Relevant rules none of whose allowed target forms occur in ``translation``.

        Both texts are masked by ``format_rules`` as in ``relevant``: a target term
        inside a protected token does not satisfy a rule.
        """
        selected = (
            self.relevant(source_text, category, format_rules=format_rules)
            if rules is None else list(rules)
        )
        source_text = unprotected_text(source_text, format_rules)
        translation = unprotected_text(translation, format_rules)
        missing = []
        for rule in selected:
            source, target = self._patterns(rule)
            if target.search(rule.prepare(translation, self.target_language, target=True)):
                continue
            if rule.kind == "preserve_name" and any(
                term_pattern(
                    occurrence, self.target_language, inflect=True,
                    word_boundary=rule.word_boundary, verbatim=True, exact_case=True,
                ).search(translation)
                for occurrence in self._occurrences(rule, source, source_text)
            ):
                continue
            missing.append(rule)
        return missing

    def _occurrences(
        self, rule: GlossaryRule, source: re.Pattern[str], text: str,
    ) -> set[str]:
        """The source spellings of a matched name, when folding kept positions."""
        folded = fold(text, self.source_language, rule.case_sensitive)
        if len(folded) != len(text):
            return set()
        return {text[m.start():m.end()] for m in source.finditer(folded)} - {rule.target}


COMPILED_GLOSSARY_CACHE = 8
_COMPILED: OrderedDict[tuple[str, str, str], CompiledGlossary] = OrderedDict()
_COMPILED_LOCK = Lock()


def compiled_glossary(
    version: str | None, load: Callable[[], Iterable[GlossaryRule]], source_language: str,
    target_language: str,
) -> CompiledGlossary:
    """Return a compiled glossary version, loading and compiling it on first use.

    Versions are content-addressed and immutable, so the cache key is the version ID
    with the language pair; ``None`` (no glossary) is never cached.
    """
    if version is None:
        return CompiledGlossary(load(), source_language, target_language)
    key = (version, source_language, target_language)
    with _COMPILED_LOCK:
        cached = _COMPILED.get(key)
        if cached is not None:
            _COMPILED.move_to_end(key)
            return cached
    compiled = CompiledGlossary(load(), source_language, target_language)
    with _COMPILED_LOCK:
        _COMPILED[key] = compiled
        while len(_COMPILED) > COMPILED_GLOSSARY_CACHE:
            _COMPILED.popitem(last=False)
    return compiled


MAX_GLOSSARY_RULES = 5000
# project_settings keys of template apply events and the latest apply per policy kind.
TEMPLATE_APPLY_SCHEMA = "policy-template-apply-v1"
TEMPLATE_EVENT = "policy_template_event:"
TEMPLATE_LATEST = "policy_template_latest:"
POLICY_KINDS = ("glossary", "style")


def changed_rules(old: Iterable[GlossaryRule], new: Iterable[GlossaryRule]) -> list[GlossaryRule]:
    """Rules present in only one of two rule lists, compared by stored form."""
    old_rules = {canonical(rule.document()): rule for rule in old}
    new_rules = {canonical(rule.document()): rule for rule in new}
    return [
        rule for key, rule in (old_rules | new_rules).items()
        if key not in old_rules or key not in new_rules
    ]


class PolicyStore:
    def __init__(self, repository: ProjectRepository):
        self.repository = repository

    def set_glossary(self, rules: list[GlossaryRule]) -> str:
        if len(rules) > MAX_GLOSSARY_RULES:
            raise ValueError("The glossary size limit was exceeded.")
        if any(rule.kind == "preserve_name" and rule.source != rule.target for rule in rules):
            raise ValueError("A preserved name must have the same source and target value.")
        if not all(rule.scope_consistent() for rule in rules):
            raise ValueError(SCOPE_MISMATCH)
        encoded = canonical([rule.document() for rule in rules])
        identifier = sha256(encoded.encode("utf-8")).hexdigest()
        changed = changed_rules(self.rules(self.active_version("glossary")), rules)
        with self.repository.transaction() as db:
            db.execute(
                "INSERT OR IGNORE INTO glossary_versions VALUES(?,?,?)",
                (identifier, encoded, now()),
            )
            self._activate(db, "glossary", identifier)
            self._mark(db, self.glossary_impacts(changed), "glossary", identifier)
        return identifier

    def set_styles(self, styles: dict[str, str]) -> str:
        if len(styles) > 100 or any(len(v) > 2000 for v in styles.values()):
            raise ValueError("The style size limit was exceeded.")
        encoded = canonical(styles)
        identifier = sha256(encoded.encode("utf-8")).hexdigest()
        old = self.styles(self.active_version("style"))
        with self.repository.transaction() as db:
            db.execute(
                "INSERT OR IGNORE INTO style_versions VALUES(?,?,?)", (identifier, encoded, now())
            )
            self._activate(db, "style", identifier)
            self._mark(db, self.style_impacts(old, styles), "style", identifier)
        return identifier

    def glossary_impacts(self, changed: Iterable[GlossaryRule]) -> list[str]:
        """Active records whose source a changed rule can apply to (as ``matches``)."""
        language = self.repository.source_language
        patterns = [(rule, rule.pattern(language, target=False)) for rule in changed]
        if not patterns:
            return []
        units = []
        for row in self.repository.db.execute(
            "SELECT u.unit_id,u.original_key,s.source_text,s.category,d.descriptor_json "
            "FROM text_units u JOIN source_revisions s ON s.id=u.source_revision "
            "LEFT JOIN source_descriptors d ON d.id=u.logical_source_id WHERE u.active=1"
        ).fetchall():
            folded: dict[bool, str] = {}
            for rule, pattern in patterns:
                if not rule.applies(row["category"]):
                    continue
                if rule.case_sensitive not in folded:
                    folded[rule.case_sensitive] = rule.prepare(
                        row["source_text"], language, target=False,
                    )
                if not pattern.search(folded[rule.case_sensitive]):
                    continue
                # A label term marks only records where relevance would select it: the
                # same masked whole-text test, so a tagged label is marked and a longer
                # menu choice containing the word is not.
                if rule.scope == "interface_label" and not whole_label(
                    rule, pattern, unprotected_text(row["source_text"], descriptor_format_rules(
                        row["descriptor_json"], row["original_key"],
                    )), language,
                ):
                    continue
                units.append(row["unit_id"])
                break
        return units

    def style_impacts(self, old: dict[str, str], new: dict[str, str]) -> list[str]:
        """Active records whose effective style text differs between two style maps."""
        return [
            row["unit_id"] for row in self.repository.db.execute(
                "SELECT u.unit_id,s.category FROM text_units u "
                "JOIN source_revisions s ON s.id=u.source_revision WHERE u.active=1"
            ).fetchall()
            if old.get(row["category"], old.get("default"))
            != new.get(row["category"], new.get("default"))
        ]

    def _activate(self, db: Any, kind: str, identifier: str | None) -> None:
        """Select a stored version (None: no policy) and settle the template pointers.

        Any change of the active glossary or style ends the restore offer of the latest
        template apply for both kinds, so a restore never combines versions that were
        not active together. A template apply records its pointers after its changes.
        """
        if identifier != self.active_version(kind):
            db.execute(
                "DELETE FROM project_settings WHERE key IN (?,?)",
                tuple(TEMPLATE_LATEST + value for value in POLICY_KINDS),
            )
        if identifier is None:
            db.execute("DELETE FROM project_settings WHERE key=?", (kind,))
        else:
            db.execute(
                "INSERT INTO project_settings VALUES(?,?) ON CONFLICT(key) "
                "DO UPDATE SET value=excluded.value",
                (kind, identifier),
            )

    def _mark(self, db: Any, units: Iterable[str], kind: str, version: str | None) -> None:
        column, reason = {
            "glossary": ("glossary_version", "glossary_changed"),
            "style": ("style_version", "style_changed"),
        }[kind]
        for unit in units:
            db.execute(
                f"INSERT INTO policy_impacts(unit_id,{column},reason,created_at) "
                f"VALUES(?,?,?,?) ON CONFLICT(unit_id) DO UPDATE SET "
                f"{column}=excluded.{column},reason=excluded.reason,"
                "created_at=excluded.created_at",
                (unit, version, reason, now()),
            )

    def impact_counts(self, glossary: Iterable[str], style: Iterable[str]) -> dict[str, int]:
        """Counts of records a policy change would mark, and how many are approved.

        Marked approvals stay approved but are not translation memory donors until they
        are approved again.
        """
        glossary_units, style_units = set(glossary), set(style)
        units = glossary_units | style_units
        approved = {
            row[0] for row in self.repository.db.execute(
                "SELECT unit_id FROM work_items WHERE status='approved'"
            )
        } & units
        return {
            "records": len(units), "approved": len(approved),
            "glossary": len(glossary_units), "style": len(style_units),
        }

    def restore_versions(self, versions: dict[str, str | None]) -> dict[str, str | None]:
        """Select stored glossary/style versions by ID (None: no policy) in one transaction.

        Nothing is re-encoded, so the restored ID is the stored one; records whose rules
        or effective style differ between the active and restored versions are marked.
        """
        plan: list[tuple[str, str | None, list[str]]] = []
        for kind, version in versions.items():
            current = self.active_version(kind)
            if kind == "glossary":
                units = self.glossary_impacts(
                    changed_rules(self.rules(current), self.rules(version))
                )
            else:
                units = self.style_impacts(self.styles(current), self.styles(version))
            plan.append((kind, version, units))
        with self.repository.transaction() as db:
            for kind, version, units in plan:
                self._activate(db, kind, version)
                self._mark(db, units, kind, version)
        return {kind: version for kind, version, _ in plan}

    def restore_impacts(self, versions: dict[str, str | None]) -> dict[str, int]:
        """``impact_counts`` of ``restore_versions(versions)``; nothing is written."""
        glossary: list[str] = []
        style: list[str] = []
        if "glossary" in versions:
            glossary = self.glossary_impacts(changed_rules(
                self.rules(self.active_version("glossary")), self.rules(versions["glossary"])
            ))
        if "style" in versions:
            style = self.style_impacts(
                self.styles(self.active_version("style")), self.styles(versions["style"])
            )
        return self.impact_counts(glossary, style)

    def record_template_apply(self, documents: dict[str, dict[str, Any]]) -> None:
        """Store the events of one template apply and make it the latest apply.

        ``documents`` holds the kinds the apply changed. Every event carries the same
        ``apply_id``; the latest-apply pointers are replaced for both kinds, so a kind
        the apply left unchanged keeps no pointer from an earlier apply.
        """
        apply_id = uuid4().hex
        with self.repository.transaction() as db:
            db.execute(
                "DELETE FROM project_settings WHERE key IN (?,?)",
                tuple(TEMPLATE_LATEST + kind for kind in POLICY_KINDS),
            )
            for kind, document in documents.items():
                value = canonical({
                    "schema": TEMPLATE_APPLY_SCHEMA, "kind": kind, "apply_id": apply_id,
                    **document,
                })
                db.execute(
                    "INSERT INTO project_settings(key,value) VALUES(?,?)",
                    (TEMPLATE_EVENT + uuid4().hex, value),
                )
                db.execute(
                    "INSERT INTO project_settings(key,value) VALUES(?,?)",
                    (TEMPLATE_LATEST + kind, value),
                )

    def template_apply(self, kind: str) -> dict[str, Any] | None:
        """The kind's latest template apply; unknown or damaged records are ignored."""
        row = self.repository.db.execute(
            "SELECT value FROM project_settings WHERE key=?", (TEMPLATE_LATEST + kind,)
        ).fetchone()
        if row is None:
            return None
        try:
            value = json.loads(row[0])
        except ValueError:
            return None
        if not isinstance(value, dict) or value.get("schema") != TEMPLATE_APPLY_SCHEMA or (
            value.get("kind") != kind
        ) or not isinstance(value.get("result_version"), str) or not isinstance(
            value.get("apply_id"), str
        ) or not (value.get("base_version") is None or isinstance(value["base_version"], str)):
            return None
        return value

    def template_origins(self) -> dict[str, dict[str, Any]]:
        """The kinds the latest template apply changed, when it is still restorable.

        Empty unless every stored pointer belongs to one apply (same ``apply_id``) and
        that apply's result versions are still the active ones.
        """
        values = {}
        for kind in POLICY_KINDS:
            row = self.repository.db.execute(
                "SELECT 1 FROM project_settings WHERE key=?", (TEMPLATE_LATEST + kind,)
            ).fetchone()
            if row is None:
                continue
            value = self.template_apply(kind)
            if value is None or value["result_version"] != self.active_version(kind):
                return {}
            values[kind] = value
        if len({value["apply_id"] for value in values.values()}) > 1:
            return {}
        return values

    def template_origin(self, kind: str) -> dict[str, Any] | None:
        """The latest restorable template apply of ``kind`` (``template_origins``)."""
        return self.template_origins().get(kind)

    def set_control_markers(
        self, markers: list[ControlMarker] | list[dict[str, object]],
    ) -> str | None:
        """Save the fixed control marker policy; an empty list switches it off.

        Versions are content-addressed and immutable. Records whose source contains an
        added, removed or re-roled marker are marked for policy review; translations,
        drafts and approvals are kept. Returns the active version, or None.
        """
        selected = validated(markers)
        old = self.repository.control_markers()
        changed = set(old) ^ set(selected)
        identifier = None
        encoded = canonical(policy_document(selected))
        if selected:
            identifier = sha256(encoded.encode("utf-8")).hexdigest()
        with self.repository.transaction() as db:
            if identifier is None:
                db.execute("DELETE FROM project_settings WHERE key=?", (CONTROL_MARKERS_SETTING,))
            else:
                db.execute(
                    "INSERT OR IGNORE INTO project_settings(key,value) VALUES(?,?)",
                    (CONTROL_MARKERS_SETTING + ":" + identifier, encoded),
                )
                db.execute(
                    "INSERT INTO project_settings VALUES(?,?) ON CONFLICT(key) "
                    "DO UPDATE SET value=excluded.value",
                    (CONTROL_MARKERS_SETTING, identifier),
                )
            if not changed:
                return identifier
            affected = tuple(changed)
            for row in db.execute(
                "SELECT u.unit_id,u.original_key,s.source_text,d.descriptor_json "
                "FROM text_units u JOIN source_revisions s ON s.id=u.source_revision "
                "LEFT JOIN source_descriptors d ON d.id=u.logical_source_id WHERE u.active=1"
            ).fetchall():
                self.repository.check_cancelled()
                if not any(marker.literal in row["source_text"] for marker in affected):
                    continue
                rules = descriptor_format_rules(row["descriptor_json"], row["original_key"])
                if contains_marker(row["source_text"], rules, affected):
                    db.execute(
                        "INSERT INTO policy_impacts(unit_id,reason,created_at) "
                        "VALUES(?,'control_markers_changed',?) ON CONFLICT(unit_id) DO UPDATE "
                        "SET reason=excluded.reason,created_at=excluded.created_at",
                        (row["unit_id"], now()),
                    )
        return identifier

    def set_presentation_tags(self, names: list[str]) -> str | None:
        """Save the presentation-only custom tag policy; an empty list switches it off.

        Versions are content-addressed and immutable. The policy only removes review
        hints from new checks: translations, stored issues, drafts and approvals are
        kept and nothing is marked for regeneration. Returns the active version, or None.
        """
        selected = validated_presentation_tags(names)
        encoded = canonical(presentation_policy_document(selected))
        identifier = sha256(encoded.encode("utf-8")).hexdigest() if selected else None
        with self.repository.transaction() as db:
            if identifier is None:
                db.execute(
                    "DELETE FROM project_settings WHERE key=?", (PRESENTATION_TAGS_SETTING,)
                )
            else:
                db.execute(
                    "INSERT OR IGNORE INTO project_settings(key,value) VALUES(?,?)",
                    (PRESENTATION_TAGS_SETTING + ":" + identifier, encoded),
                )
                db.execute(
                    "INSERT INTO project_settings VALUES(?,?) ON CONFLICT(key) "
                    "DO UPDATE SET value=excluded.value",
                    (PRESENTATION_TAGS_SETTING, identifier),
                )
        return identifier

    def impacted(self) -> list[dict[str, str]]:
        return [
            dict(row)
            for row in self.repository.db.execute(
                "SELECT p.unit_id,p.reason,w.status FROM policy_impacts p "
                "JOIN work_items w USING(unit_id) JOIN text_units u USING(unit_id) "
                "WHERE u.active=1 "
                "ORDER BY +u.original_key,u.unit_id"
            )
        ]

    def active_version(self, kind: str) -> str | None:
        row = self.repository.db.execute(
            "SELECT value FROM project_settings WHERE key=?", (kind,)
        ).fetchone()
        return str(row[0]) if row is not None else None

    def select_pinned_versions(self, glossary: str | None, style: str | None) -> None:
        """Select existing settings for future jobs; retain policy and review history."""
        self.rules(glossary)
        self.style(style, "unknown")
        with self.repository.transaction() as db:
            for kind, version in (("glossary", glossary), ("style", style)):
                if version is None:
                    db.execute("DELETE FROM project_settings WHERE key=?", (kind,))
                else:
                    db.execute(
                        "INSERT INTO project_settings VALUES(?,?) ON CONFLICT(key) "
                        "DO UPDATE SET value=excluded.value", (kind, version),
                    )

    def compiled(self, version: str | None) -> CompiledGlossary:
        """The version's rules, compiled once per version and project language pair."""
        return compiled_glossary(
            version, lambda: self.rules(version), self.repository.source_language,
            self.repository.target_language,
        )

    def rules(self, version: str | None) -> list[GlossaryRule]:
        if version is None:
            return []
        row = self.repository.db.execute(
            "SELECT rules_json FROM glossary_versions WHERE id=?", (version,)
        ).fetchone()
        if row is None:
            raise ValueError("The pinned glossary version was not found.")
        try:
            return [GlossaryRule.model_validate(value) for value in json.loads(row[0])]
        except ValidationError as exc:
            # For example a scoped rule read by a build without glossary scopes.
            raise ValueError(
                "The stored glossary version cannot be read by this version of the "
                "application."
            ) from exc

    def styles(self, version: str | None) -> dict[str, str]:
        """The stored style map of a version; None (no style) is empty."""
        if version is None:
            return {}
        row = self.repository.db.execute(
            "SELECT styles_json FROM style_versions WHERE id=?", (version,)
        ).fetchone()
        if row is None:
            raise ValueError("The pinned style version was not found.")
        return {str(key): str(value) for key, value in json.loads(row[0]).items()}

    def style(self, version: str | None, category: str) -> str:
        if version is None:
            return "Preserve the original tone and meaning."
        row = self.repository.db.execute(
            "SELECT styles_json FROM style_versions WHERE id=?", (version,)
        ).fetchone()
        if row is None:
            raise ValueError("The pinned style version was not found.")
        styles = json.loads(row[0])
        return str(styles.get(category, styles.get("default", "Preserve the original tone.")))
