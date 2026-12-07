"""Presentation-only custom Ren'Py text tags: a confirmed, versioned project policy.

A game's custom text tag may transform the text it encloses, so every custom tag in a
source raises ``custom_tag_review:<name>`` (renpy-text-v3). Many games use custom tags
only to colour or size a label, for example a requirement line of a menu choice. A
project text policy (``presentation-tags-v1``) lists custom tag names the user has
confirmed as presentation-only; the review hint is not raised for those tags. Format
checks are unchanged: every custom tag stays a protected, balanced token in its order.

Names use the custom tag name grammar of renpy_format and cannot be engine tags. The
detector only counts the custom tag names that occur in the project's active Ren'Py
source records; it never decides that a tag is presentation-only, nothing is executed,
and nothing is saved until the user saves the list.
"""

from collections import Counter
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from unitytranslator.renpy_format import (
    RENPY_FORMATS,
    custom_tag_occurrences,
    rule_options,
    valid_custom_tag_name,
)

if TYPE_CHECKING:
    from unitytranslator.repository import ProjectRepository

PRESENTATION_TAGS_VERSION = "presentation-tags-v1"
MAX_TAGS = 64
MAX_CANDIDATES = 200


def validated(names: Iterable[Any]) -> tuple[str, ...]:
    """Validate a complete tag name list and return it in canonical (sorted) order."""
    result = list(names)
    if len(result) > MAX_TAGS:
        raise ValueError("The presentation tag limit was exceeded.")
    if any(not isinstance(name, str) or not valid_custom_tag_name(name) for name in result):
        raise ValueError(
            "A presentation tag needs a custom Ren'Py tag name: an ASCII letter, then up to "
            "31 letters, digits or underscores, and not a built-in tag."
        )
    if len(set(result)) != len(result):
        raise ValueError("Presentation tags must be distinct.")
    return tuple(sorted(result))


def policy_document(names: Iterable[str]) -> dict[str, Any]:
    """The stored, content-addressed policy document of a validated name list."""
    return {"version": PRESENTATION_TAGS_VERSION, "tags": list(names)}


def parse_policy(document: Any) -> tuple[str, ...]:
    if not isinstance(document, dict) or set(document) != {"version", "tags"} or (
        document["version"] != PRESENTATION_TAGS_VERSION
    ) or not isinstance(document["tags"], list):
        raise ValueError("Unknown presentation tag policy version.")
    return validated(document["tags"])


def count_tags(records: Iterable[tuple[str, str]]) -> tuple[Counter[str], Counter[str], int]:
    """Records and opening tags per custom tag name, and the records read.

    ``records`` yields (source text, effective rule); only rules that read custom tags
    count, and text the rule rejects is skipped.
    """
    records_by_name: Counter[str] = Counter()
    occurrences: Counter[str] = Counter()
    scanned = 0
    for text, rules in records:
        if rules not in RENPY_FORMATS or not rule_options(rules)["custom"] or "{" not in text:
            continue
        scanned += 1
        try:
            found = custom_tag_occurrences(text)
        except ValueError:
            continue
        occurrences.update(found)
        records_by_name.update(found.keys())
    return records_by_name, occurrences, scanned


def detect(repo: "ProjectRepository") -> dict[str, Any]:
    """Custom tag names of the active Ren'Py source records, with counts; read-only."""
    from unitytranslator.repository import descriptor_format_rules

    def records() -> Iterable[tuple[str, str]]:
        for index, row in enumerate(repo.db.execute(
            "SELECT u.original_key,s.source_text,d.descriptor_json FROM text_units u "
            "JOIN source_revisions s ON s.id=u.source_revision "
            "JOIN source_descriptors d ON d.id=u.logical_source_id "
            "WHERE u.active=1 AND d.adapter_id IN ('renpy-templates','renpy-scripts')"
        )):
            if index % 4096 == 0:
                repo.check_cancelled()
            yield row[1], descriptor_format_rules(row[2], row[0])

    by_record, occurrences, scanned = count_tags(records())
    configured = set(repo.presentation_tags())
    ranked = sorted(by_record, key=lambda name: (-by_record[name], -occurrences[name], name))
    return {
        "candidates": [
            {
                "name": name,
                "records": by_record[name],
                "occurrences": occurrences[name],
                "configured": name in configured,
            }
            for name in ranked[:MAX_CANDIDATES]
        ],
        "records": scanned,
    }
