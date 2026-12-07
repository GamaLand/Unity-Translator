"""Atomically apply explicit human approval to a page, the filtered records or the project."""

from hashlib import sha256
from typing import Any
from uuid import uuid4

from unitytranslator.control_markers import ControlMarker
from unitytranslator.renpy_format import unit_rules
from unitytranslator.repository import (
    CONTROL_MARKERS_SETTING,
    ProjectRepository,
    canonical,
    descriptor_rules,
    now,
    review_filters,
)
from unitytranslator.validation import PROTECTED_FORMAT_VERSION, format_issues

APPROVE_FILTERED = "approve_filtered"
MATCHING_ACTIONS = ("approve_identical", "reset_empty", APPROVE_FILTERED)
# Options of approve_filtered; both default to False and are frozen with the preview.
FILTERED_OPTIONS = ("include_needs_review", "include_reviewer_flagged")
# Why a matching record is not approved by approve_filtered; _filtered_preview counts
# the first reason that applies, in exactly this order. "other" (a status outside
# translated/needs_review, or a translation made for an older source revision) is
# checked before the optional needs_review and reviewer_flagged exclusions because no
# option can make such a record eligible.
FILTERED_EXCLUSIONS = (
    "already_approved",
    "untranslated",
    "queued",
    "draft",
    "other",
    "needs_review",
    "reviewer_flagged",
    "format",
)
# Approved [unit_id, source_revision, translation_revision] triples per audit entry.
BATCH_PART_SIZE = 2000
MAX_SAMPLES = 20
# (source_revision, translation_revision, rules) -> hard format failure, within one apply.
FormatMemo = dict[tuple[str, str, str], bool]


def approve_selection(
    repo: ProjectRepository, records: list[dict[str, Any]], *, user_action: bool, reviewed: bool
) -> int:
    if user_action is not True or reviewed is not True:
        raise ValueError("Group approval requires an explicit user selection and human review.")
    if not 1 <= len(records) <= 200 or len({r["unit_id"] for r in records}) != len(records):
        raise ValueError("Select 1–200 distinct records from a page.")
    return _approve_records(repo, records)


def all_approval_preview(repo: ProjectRepository) -> dict[str, Any]:
    records = []
    excluded = 0
    warnings = 0
    for row in repo.db.execute(
        "SELECT u.unit_id,u.source_revision,w.version,w.translation_revision,w.status,"
        "s.source_text,t.text,EXISTS(SELECT 1 FROM editor_drafts d WHERE d.unit_id=u.unit_id) "
        "AS has_draft FROM text_units u JOIN work_items w USING(unit_id) "
        "JOIN source_revisions s ON s.id=u.source_revision "
        "LEFT JOIN translation_revisions t ON t.id=w.translation_revision "
        "WHERE u.active=1 AND w.status IN ('translated','needs_review') ORDER BY u.unit_id"
    ):
        if not row["text"] or row["has_draft"] or format_issues(
            row["source_text"], row["text"], rules=repo.format_rules(row["unit_id"]),
            markers=repo.control_markers(),
        ):
            excluded += 1
            continue
        warnings += int(row["status"] == "needs_review")
        records.append(
            {
                key: row[key]
                for key in ("unit_id", "source_revision", "translation_revision", "version")
            }
        )
    return {"records": records, "count": len(records), "excluded": excluded, "warnings": warnings}


def approve_all(
    repo: ProjectRepository, preview: dict[str, Any], *, user_action: bool, confirmation: str
) -> int:
    if user_action is not True or confirmation != canonical_all_confirmation(preview["count"]):
        raise ValueError("Approving all translations requires explicit two-step confirmation.")
    with repo.transaction():
        if all_approval_preview(repo) != preview or not preview["records"]:
            raise ValueError(
                "The translation list changed; open the approve-all confirmation again."
            )
        return _approve_records(repo, preview["records"])


def canonical_all_confirmation(count: int) -> str:
    """Internal confirmation protocol, independent of the displayed interface language."""
    return f"{count} çeviriyi onayla"


def _format_failed(
    memo: FormatMemo | None, source_revision: str, translation_revision: str, rules: str,
    source_text: str, text: str, markers: tuple[ControlMarker, ...],
) -> bool:
    """Hard format check of one immutable revision pair; ``memo`` only shares results of
    checks already run in the same open transaction under the same policies."""
    key = (source_revision, translation_revision, rules)
    if memo is not None and key in memo:
        return memo[key]
    failed = bool(format_issues(source_text, text, rules=rules, markers=markers))
    if memo is not None:
        memo[key] = failed
    return failed


def _approve_records(
    repo: ProjectRepository, records: list[dict[str, Any]], *, memo: FormatMemo | None = None,
) -> int:
    with repo.transaction() as db:
        markers = repo.control_markers()
        for frozen in records:
            row = db.execute(
                "SELECT u.source_revision,u.active,w.version,w.translation_revision,w.status,"
                "s.source_text,t.text FROM text_units u JOIN work_items w USING(unit_id) "
                "JOIN source_revisions s ON s.id=u.source_revision "
                "LEFT JOIN translation_revisions t ON t.id=w.translation_revision "
                "WHERE u.unit_id=?",
                (frozen["unit_id"],),
            ).fetchone()
            if (
                row is None
                or not row["active"]
                or row["status"] not in ("translated", "needs_review")
                or any(
                    row[key] != frozen[key]
                    for key in ("source_revision", "translation_revision", "version")
                )
                or row["text"] is None
                or _format_failed(
                    memo, row["source_revision"], row["translation_revision"],
                    repo.format_rules(frozen["unit_id"]), row["source_text"], row["text"],
                    markers,
                )
                or db.execute(
                    "SELECT 1 FROM editor_drafts WHERE unit_id=?", (frozen["unit_id"],)
                ).fetchone()
            ):
                raise ValueError(
                    "The selection contains changed, drafted or ineligible records; "
                    "refresh the list."
                )
        for frozen in records:
            repo.approve(frozen["unit_id"], frozen["version"])
    return len(records)


def bulk_options(action: str, options: Any) -> dict[str, bool]:
    """Validated options of one bulk action; only approve_filtered has options."""
    if options is None:
        options = {}
    if not isinstance(options, dict) or not set(options) <= set(FILTERED_OPTIONS) or any(
        type(value) is not bool for value in options.values()
    ):
        raise ValueError("Invalid bulk review options.")
    if action != APPROVE_FILTERED:
        if options:
            raise ValueError("Invalid bulk review options.")
        return {}
    return {key: options.get(key, False) for key in FILTERED_OPTIONS}


def _active_queue(
    repo: ProjectRepository, action: str,
) -> tuple[set[str], dict[str, list[tuple[str, str, int]]]]:
    """Records queued or processing in an unfinished job; paused queue entries are kept
    apart only for reset_empty, which may return such records to pending."""
    queued: set[str] = set()
    paused: dict[str, list[tuple[str, str, int]]] = {}
    for item in repo.db.execute(
        "SELECT i.unit_id,i.job_id,i.source_revision,i.work_version,i.status,"
        "j.status AS job_status "
        "FROM job_items i JOIN jobs j ON j.id=i.job_id "
        "WHERE i.status IN ('queued','processing') "
        "AND j.status IN ('queued','running','pausing','paused') ORDER BY i.job_id,i.unit_id",
    ):
        if (
            action == "reset_empty" and item["job_status"] == "paused"
            and item["status"] == "queued"
        ):
            paused.setdefault(item["unit_id"], []).append((
                item["job_id"], item["source_revision"], item["work_version"],
            ))
        else:
            queued.add(item["unit_id"])
    return queued, paused


def _policies(repo: ProjectRepository) -> list[tuple[Any, ...]]:
    return list(map(tuple, repo.db.execute("SELECT key,value FROM project_settings ORDER BY key")))


def matching_review_preview(
    repo: ProjectRepository, action: str, filters: dict[str, Any],
    options: dict[str, Any] | None = None, *, memo: FormatMemo | None = None,
) -> dict[str, Any]:
    """Freeze an explicit filtered selection across pages; never infer approval.

    ``memo`` is internal: apply shares format results of its revalidation run with the
    record checks that follow in the same transaction.
    """
    if action not in MATCHING_ACTIONS:
        raise ValueError("Unknown bulk review action.")
    scope = review_filters(filters)
    chosen = bulk_options(action, options)
    if action == APPROVE_FILTERED:
        return _filtered_preview(repo, scope, chosen, memo)
    where, parameters = repo.filters(**scope)
    records = []
    samples: list[dict[str, str]] = []
    excluded = 0
    queued, paused = _active_queue(repo, action)
    paused_queued = 0
    for row in repo.db.execute(
        "SELECT u.unit_id,u.source_revision,u.original_key,w.version,w.translation_revision,"
        "w.status,w.approved_source,w.approved_translation,s.source_text,t.text,"
        "t.source_revision AS translated_source,"
        "EXISTS(SELECT 1 FROM editor_drafts d WHERE d.unit_id=u.unit_id) AS has_draft "
        "FROM text_units u JOIN work_items w USING(unit_id) "
        "JOIN source_revisions s ON s.id=u.source_revision "
        "LEFT JOIN translation_revisions t ON t.id=w.translation_revision "
        f"WHERE {where} ORDER BY u.unit_id", parameters,
    ):
        text = row["text"]
        identical = text is not None and bool(text.strip()) and text == row["source_text"]
        empty = text is None or not text.strip()
        if not (identical if action == "approve_identical" else empty):
            continue
        eligible = not (row["has_draft"] or row["unit_id"] in queued)
        if action == "approve_identical":
            eligible = eligible and row["status"] in ("translated", "needs_review") and (
                row["translated_source"] == row["source_revision"]
            ) and not format_issues(
                row["source_text"], text, rules=repo.format_rules(row["unit_id"]),
                markers=repo.control_markers(),
            )
        else:
            eligible = eligible and row["status"] in (
                "needs_review", "validation_error", "translated",
            ) and not (row["approved_source"] or row["approved_translation"])
        if not eligible:
            excluded += 1
            continue
        record = {key: row[key] for key in (
            "unit_id", "source_revision", "translation_revision", "version",
        )}
        if row["unit_id"] in paused:
            record["paused_jobs"] = paused[row["unit_id"]]
            paused_queued += 1
        records.append(record)
        if len(samples) < 20:
            samples.append({"key": row["original_key"][:200], "source": row["source_text"][:200]})
    return {
        "action": action, "filters": scope, "options": chosen, "records": records,
        "count": len(records), "excluded": excluded, "samples": samples,
        "paused_queued": paused_queued,
        "policies": _policies(repo),
    }


def _filtered_preview(
    repo: ProjectRepository, scope: dict[str, Any], options: dict[str, bool],
    memo: FormatMemo | None = None,
) -> dict[str, Any]:
    """Current translations in the review filters that a human may approve together."""
    where, parameters = repo.filters(**scope)
    queued, _ = _active_queue(repo, APPROVE_FILTERED)
    markers = repo.control_markers()
    by_source: dict[Any, str] = {}
    exclusions = dict.fromkeys(FILTERED_EXCLUSIONS, 0)
    records: list[dict[str, Any]] = []
    samples: list[dict[str, str]] = []
    total = 0
    for row in repo.db.execute(
        "SELECT u.unit_id,u.source_revision,u.original_key,u.logical_source_id,"
        "d.descriptor_json,w.version,w.translation_revision,w.status,s.source_text,t.text,"
        "t.source_revision AS translated_source,"
        "EXISTS(SELECT 1 FROM editor_drafts e WHERE e.unit_id=u.unit_id) AS has_draft,"
        "EXISTS(SELECT 1 FROM local_reviews r WHERE r.translation_revision="
        "w.translation_revision AND r.issues_json<>'[]') AS flagged "
        "FROM text_units u JOIN work_items w USING(unit_id) "
        "JOIN source_revisions s ON s.id=u.source_revision "
        "LEFT JOIN translation_revisions t ON t.id=w.translation_revision "
        "LEFT JOIN source_descriptors d ON d.id=u.logical_source_id "
        f"WHERE {where} ORDER BY u.unit_id", parameters,
    ):
        total += 1
        text = row["text"]
        status = row["status"]
        reason = None
        if status == "approved":
            reason = "already_approved"
        elif text is None or not text.strip():
            reason = "untranslated"
        elif status == "processing" or row["unit_id"] in queued:
            reason = "queued"
        elif row["has_draft"]:
            reason = "draft"
        elif status not in ("translated", "needs_review") or (
            row["translated_source"] != row["source_revision"]
        ):
            reason = "other"
        elif status == "needs_review" and not options["include_needs_review"]:
            reason = "needs_review"
        elif row["flagged"] and not options["include_reviewer_flagged"]:
            reason = "reviewer_flagged"
        else:
            # Same rule as repository.format_rules, parsed once per source descriptor.
            if row["descriptor_json"] is None:
                rules = PROTECTED_FORMAT_VERSION
            else:
                source_id = row["logical_source_id"]
                if source_id not in by_source:
                    by_source[source_id] = descriptor_rules(row["descriptor_json"])
                rules = unit_rules(by_source[source_id], row["original_key"])
            if _format_failed(
                memo, row["source_revision"], row["translation_revision"], rules,
                row["source_text"], text, markers,
            ):
                reason = "format"
        if reason is not None:
            exclusions[reason] += 1
            continue
        records.append({key: row[key] for key in (
            "unit_id", "source_revision", "translation_revision", "version",
        )})
        if len(samples) < MAX_SAMPLES:
            samples.append({
                "key": row["original_key"][:200], "source": row["source_text"][:200],
                "translation": text[:200],
            })
    return {
        "action": APPROVE_FILTERED, "filters": scope, "options": options, "records": records,
        "count": len(records), "total": total, "excluded": total - len(records),
        "exclusions": exclusions, "samples": samples, "paused_queued": 0,
        "policies": _policies(repo),
    }


def apply_matching_review(
    repo: ProjectRepository, preview: dict[str, Any], *, user_action: bool,
    confirmation: str | None = None,
) -> int:
    """Revalidate the complete preview and apply atomically without deleting history.

    approve_filtered also needs the typed count confirmation and records its scope and the
    exact approved revisions as human_batch_review entries in the same transaction.
    """
    if user_action is not True:
        raise ValueError("Explicit confirmation is required for bulk review.")
    filtered = preview["action"] == APPROVE_FILTERED
    if filtered and confirmation != canonical_all_confirmation(preview["count"]):
        raise ValueError(
            "Approving filtered translations requires the typed count confirmation."
        )
    memo: FormatMemo = {}
    with repo.transaction() as db:
        if not preview["records"] or matching_review_preview(
            repo, preview["action"], preview["filters"], preview.get("options"), memo=memo,
        ) != preview:
            raise ValueError("Bulk review selection changed. Open the preview again.")
        if filtered:
            policies = dict(preview["policies"])
            # The record checks reuse the format results of the revalidation above; the
            # repository approval still checks each record's format itself.
            approved = _approve_records(repo, preview["records"], memo=memo)
            record_batch_review(repo, preview, policies)
            return approved
        if preview["action"] == "approve_identical":
            return _approve_records(repo, preview["records"])
        for record in preview["records"]:
            db.execute(
                "UPDATE work_items SET status='pending',translation_revision=NULL,"
                "version=version+1 WHERE unit_id=?", (record["unit_id"],),
            )
    return int(preview["count"])


def record_batch_review(
    repo: ProjectRepository, preview: dict[str, Any], policies: dict[str, Any],
) -> str:
    """Record one approve_filtered decision as local audit entries in source_snapshots.

    Entries share a batch_id and carry the scope, the policy versions and a part of the
    sorted approved triples, with a digest of the complete list in every part. They have
    no snapshot_units or snapshot_sources rows, so source evidence readers never see them,
    and portable archives do not export them.
    """
    triples = sorted(
        [record["unit_id"], record["source_revision"], record["translation_revision"]]
        for record in preview["records"]
    )
    digest = sha256(canonical(triples).encode("utf-8")).hexdigest()
    batch_id = uuid4().hex
    created = now()
    size = BATCH_PART_SIZE
    parts = max(1, -(-len(triples) // size))
    for index in range(parts):
        metadata = {
            "kind": "human_batch_review",
            "batch_id": batch_id,
            "action": preview["action"],
            "filters": preview["filters"],
            "options": preview["options"],
            "count": len(triples),
            "part": index + 1,
            "parts": parts,
            "records_sha256": digest,
            "glossary_version": policies.get("glossary"),
            "style_version": policies.get("style"),
            **({"control_markers_version": policies[CONTROL_MARKERS_SETTING]}
               if CONTROL_MARKERS_SETTING in policies else {}),
            "created_at": created,
            "records": triples[index * size:(index + 1) * size],
        }
        repo.db.execute(
            "INSERT INTO source_snapshots VALUES(?,?,?)",
            (f"batch-{batch_id}-{index + 1}", created, canonical(metadata)),
        )
    return batch_id
