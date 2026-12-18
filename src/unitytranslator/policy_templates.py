"""Bundled, data-only glossary/style starter templates and their apply plans.

A template is a validated JSON resource (``policy-template-v1``) with style fields and
glossary rules; it is never code and never a user-supplied file. Applying one creates
new glossary and style versions from the project's current ones plus the template
entries that do not overlap them: existing user entries always win and conflicts are
listed, never overwritten (``plan_template``).
"""

import re
from collections.abc import Iterable
from functools import cache
from hashlib import sha256
from importlib.resources import files
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from unitytranslator.domain import GenerationProfile
from unitytranslator.glossary_match import fold
from unitytranslator.json_boundary import strict_json
from unitytranslator.language import DEFAULT_STYLE
from unitytranslator.policy import MAX_GLOSSARY_RULES, GlossaryRule
from unitytranslator.providers import (
    ADAPTIVE_REASONING_BASE,
    fixed_request_bytes,
    safe_context_tokens,
)
from unitytranslator.repository import canonical
from unitytranslator.validation import PROTECTED_FORMAT_VERSION, primary_language

POLICY_TEMPLATE_SCHEMA = "policy-template-v1"
# Fixed list of bundled resources; no directory scan and never a user file.
BUNDLED_TEMPLATES = ("policy-template-tr-adult-visual-novel-v1.json",)
STYLE_KEYS: tuple[str, ...] = ("default", "dialogue", "interface")
# UTF-8 byte caps per composed key. Each request carries its record's style text, and
# the job's budget check counts request bytes as tokens against 80% of the context
# window, so an 8192-token profile with 2048 output tokens keeps room for the source,
# glossary rules and dialogue references (see style_budgets).
MAX_COMPOSED_STYLE_BYTES = {"default": 600, "dialogue": 800, "interface": 600}
# A request needs this much room beyond its fixed part for the record's source text,
# its glossary rules (about 150 bytes each) and up to four dialogue references with
# their instructions (about 330 bytes plus the utterances); requests above the budget
# fail with "context" or drop references first.
STYLE_BUDGET_MARGIN = 1500
INVALID_TEMPLATE = "The bundled policy template is invalid."
# Style text is plain policy prose: no markup, interpolation or protection markers.
_STYLE_FORBIDDEN = re.compile(r"[{}\[\]\x00-\x08\x0b-\x1f\x7f]|__UT_")
_FIELD_ID = re.compile(r"[a-z_]{1,40}")
_TEMPLATE_ID = re.compile(r"[a-z0-9-]{1,64}")
_LANGUAGE = re.compile(r"[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})*")
# A short target such as "am" also matches inside common words, hiding omissions.
MIN_TEMPLATE_TARGET = 3
# Style plan statuses that write the template text.
STYLE_CHANGES = ("added", "replaces_default", "replaces_empty")
# Statuses whose template text is the effective style after an apply.
STYLE_EFFECTIVE = (*STYLE_CHANGES, "present")


class StyleField(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str
    applies_to: list[Literal["default", "dialogue", "interface"]] = Field(min_length=1)
    text: str = Field(min_length=1, max_length=800)


class PolicyTemplate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    schema_: Literal["policy-template-v1"] = Field(alias="schema")
    id: str
    version: int = Field(ge=1, le=1000)
    title: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=400)
    source_language: str
    target_language: str
    style_fields: list[StyleField] = Field(min_length=1, max_length=32)
    glossary: list[GlossaryRule] = Field(max_length=1000)


def scopes_overlap(first: GlossaryRule, second: GlossaryRule) -> bool:
    """Scopes that can select the same record (``dialogue`` never meets interface)."""
    if "all" in (first.scope, second.scope) or first.scope == second.scope:
        return True
    return {first.scope, second.scope} == {"interface", "interface_label"}


def overlaps(first: GlossaryRule, second: GlossaryRule, language: str) -> bool:
    """Same source term (case-insensitive) for an overlapping category and scope."""
    return (
        fold(first.source, language, False) == fold(second.source, language, False)
        and (first.category is None or second.category is None
             or first.category == second.category)
        and scopes_overlap(first, second)
    )


def compose_styles(template: PolicyTemplate) -> dict[str, str]:
    """Each style key's field texts in file order, one per line."""
    return {
        key: "\n".join(f.text for f in template.style_fields if key in f.applies_to)
        for key in STYLE_KEYS
        if any(key in f.applies_to for f in template.style_fields)
    }


def template_document(template: PolicyTemplate) -> dict[str, Any]:
    """Normalized content: rules in stored form, so new rule defaults keep the digest."""
    return {
        "schema": template.schema_, "id": template.id, "version": template.version,
        "title": template.title, "description": template.description,
        "source_language": template.source_language,
        "target_language": template.target_language,
        "style_fields": [field.model_dump() for field in template.style_fields],
        "glossary": [rule.document() for rule in template.glossary],
    }


def template_digest(template: PolicyTemplate) -> str:
    return sha256(canonical(template_document(template)).encode("utf-8")).hexdigest()


def validated_template(document: Any, name: str) -> PolicyTemplate:
    """Strictly validate one template document; any defect is INVALID_TEMPLATE."""
    try:
        template = PolicyTemplate.model_validate(document)
    except ValidationError as exc:
        raise ValueError(INVALID_TEMPLATE) from exc
    fields = [field.id for field in template.style_fields]
    rules = template.glossary
    if (
        name != f"policy-template-{template.id}-v{template.version}.json"
        or not _TEMPLATE_ID.fullmatch(template.id)
        or not all(_LANGUAGE.fullmatch(code) for code in (
            template.source_language, template.target_language,
        ))
        or len(set(fields)) != len(fields)
        or not all(_FIELD_ID.fullmatch(value) for value in fields)
        or any(len(set(f.applies_to)) != len(f.applies_to) for f in template.style_fields)
        or any(_STYLE_FORBIDDEN.search(f.text) for f in template.style_fields)
        or any(
            len(text.encode("utf-8")) > MAX_COMPOSED_STYLE_BYTES[key]
            for key, text in compose_styles(template).items()
        )
        or any(not rule.scope_consistent() for rule in rules)
        # The checks set_glossary applies, and no markup in terms (as in style text).
        or any(rule.kind == "preserve_name" and rule.source != rule.target for rule in rules)
        or any(_STYLE_FORBIDDEN.search(rule.source + "\n" + rule.target) for rule in rules)
        or any(len(rule.target) < MIN_TEMPLATE_TARGET for rule in rules)
        or any(
            overlaps(first, second, template.source_language)
            for index, first in enumerate(rules) for second in rules[index + 1:]
        )
    ):
        raise ValueError(INVALID_TEMPLATE)
    return template


def bundled_id(name: str) -> str:
    """The template ID part of a bundled file name ``policy-template-<id>-v<n>.json``."""
    return name.removeprefix("policy-template-").rsplit("-v", 1)[0]


@cache
def load_template(template_id: str) -> PolicyTemplate:
    """Load and validate one bundled template by its exact ID (immutable; cached)."""
    for name in BUNDLED_TEMPLATES:
        if bundled_id(name) == template_id:
            raw = files("unitytranslator.resources").joinpath(name).read_bytes()
            try:
                document = strict_json(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError) as exc:
                raise ValueError(INVALID_TEMPLATE) from exc
            return validated_template(document, name)
    raise ValueError("Unknown policy template.")


def template_ids() -> list[str]:
    return [bundled_id(name) for name in BUNDLED_TEMPLATES]


def matches_pair(template: PolicyTemplate, source_language: str, target_language: str) -> bool:
    return (
        primary_language(template.source_language) == primary_language(source_language)
        and primary_language(template.target_language) == primary_language(target_language)
    )


def available(source_language: str, target_language: str) -> list[PolicyTemplate]:
    """Bundled templates for the project's language pair (primary subtags)."""
    return [
        template for template in map(load_template, template_ids())
        if matches_pair(template, source_language, target_language)
    ]


def plan_template(
    template: PolicyTemplate, rules: list[GlossaryRule], styles: dict[str, str],
    source_language: str, categories: dict[str, int],
) -> dict[str, Any]:
    """What applying ``template`` to the current rules/styles would add; pure.

    ``categories`` counts active records per category. Glossary: a template rule
    identical to an existing one is ``present``; one overlapping an existing rule is a
    conflict and is not added; others are ``added``. Style keys: a key is added when
    missing, and ``default`` also replaces the untouched application default text; a
    category key whose category has no records is not added; a stored empty key (an
    effective empty style, not the default) is replaced and listed as such; a missing
    category key is not added over a custom default style it would take precedence
    over; any other differing user text is kept. The ``default`` entry counts the
    records whose category has no own key after the plan, the ones its text steers; a
    ``default`` that would steer no record is ``unused`` and not written, so an apply
    never reports or restores a style change that reaches no record.
    """
    present: list[dict[str, Any]] = []
    added: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    existing = {canonical(rule.document()) for rule in rules}
    for rule in template.glossary:
        if canonical(rule.document()) in existing:
            present.append(rule.model_dump())
            continue
        overlapping = [other for other in rules if overlaps(rule, other, source_language)]
        if overlapping:
            conflicts.append({
                "template": rule.model_dump(),
                "existing": [other.model_dump() for other in overlapping],
            })
        else:
            added.append(rule.model_dump())
    composed = compose_styles(template)
    user_default = (styles.get("default") or "").strip()
    custom_default = bool(user_default) and user_default not in (
        DEFAULT_STYLE, composed.get("default", ""),
    )
    style_plan: list[dict[str, Any]] = []
    for key, text in composed.items():
        current = styles.get(key) or ""
        records = 0 if key == "default" else categories.get(key, 0)
        if current == text:
            status = "present"
        elif key != "default" and not records:
            status = "no_records"
        elif key in styles and not current.strip():
            status = "replaces_empty"
        elif current.strip() and not (key == "default" and current == DEFAULT_STYLE):
            status = "conflict"
        elif key == "default":
            status = "replaces_default" if current else "added"
        elif custom_default:
            status = "precedence_conflict"
        else:
            status = "added"
        style_plan.append({
            "key": key, "status": status, "text": text, "current": current,
            "records": records,
        })
    # A category's own key replaces the default text, so the default steers only the
    # records of categories without a key after the plan.
    keys = set(styles) | {
        entry["key"] for entry in style_plan if entry["status"] in STYLE_CHANGES
    }
    keys.discard("default")
    for entry in style_plan:
        if entry["key"] == "default":
            entry["records"] = sum(
                categories[category] for category in default_categories(categories, keys)
            )
            if entry["status"] in STYLE_CHANGES and not entry["records"]:
                entry["status"] = "unused"
    return {
        "added": added, "present": present, "conflicts": conflicts, "styles": style_plan,
        "limit_exceeded": len(rules) + len(added) > MAX_GLOSSARY_RULES,
    }


def default_categories(categories: Iterable[str], keys: set[str]) -> list[str]:
    """The categories without their own style key: the ones the default text steers."""
    return [category for category in categories if category not in keys]


def style_reaches_records(plan: dict[str, Any]) -> bool:
    """Whether any record would use a template style text after the apply."""
    return any(
        entry["status"] in STYLE_EFFECTIVE and entry["records"] for entry in plan["styles"]
    )


def style_budgets(
    plan: dict[str, Any], styles: dict[str, str], profile: GenerationProfile,
    samples: dict[str, tuple[str, str]], source_language: str, target_language: str,
) -> list[dict[str, Any]]:
    """Request headroom of each style key whose template text records would use.

    ``samples`` maps a category to the context and format rules of its record with the
    longest context. The fixed bytes come from the job's own request builder for a
    minimal record with that context and those format rules, so they match the job's
    budget check; the largest over the categories the key steers is reported, because
    the record with the longest context is the first to fail.
    The headroom is what that check leaves for the record's source text, glossary rules,
    dialogue references and, in adaptive mode, thinking: ``low`` when it is below
    STYLE_BUDGET_MARGIN (plus the adaptive policy's minimal thinking budget).
    """
    keys = set(styles) | {
        entry["key"] for entry in plan["styles"] if entry["status"] in STYLE_CHANGES
    }
    margin = STYLE_BUDGET_MARGIN + (
        ADAPTIVE_REASONING_BASE if profile.reasoning_effort == "adaptive" else 0
    )
    budgets = []
    for entry in plan["styles"]:
        if entry["status"] not in STYLE_EFFECTIVE or not entry["records"]:
            continue  # Kept user text, or a text no record would use.
        steered = (
            default_categories(samples, keys - {"default"})
            if entry["key"] == "default" else [entry["key"]]
        )
        found = [samples[category] for category in steered if category in samples]
        fixed = max(
            fixed_request_bytes(
                profile.provider, profile.structured_output, source_language,
                target_language, style=entry["text"], context=context,
                prompt_version=profile.prompt_version, format_rules=format_rules,
            )
            for context, format_rules in found or [("", PROTECTED_FORMAT_VERSION)]
        )
        headroom = safe_context_tokens(profile.context_tokens) - profile.output_tokens - fixed
        budgets.append({
            "key": entry["key"], "fixed_bytes": fixed, "headroom": headroom,
            "margin": margin, "low": headroom < margin,
        })
    return budgets


def merged(
    plan: dict[str, Any], rules: list[GlossaryRule], styles: dict[str, str],
) -> tuple[list[GlossaryRule] | None, dict[str, str] | None]:
    """The new rule list and style map of a plan; None where nothing is added."""
    new_rules = None
    if plan["added"]:
        new_rules = [*rules, *(GlossaryRule.model_validate(v) for v in plan["added"])]
    changes = {
        entry["key"]: entry["text"] for entry in plan["styles"]
        if entry["status"] in STYLE_CHANGES
    }
    # Every other stored key stays as it is, an empty one included: a stored empty
    # category text is an effective empty style, not the default.
    new_styles = styles | changes if changes else None
    return new_rules, new_styles
