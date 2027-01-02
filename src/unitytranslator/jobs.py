"""Durable claim/retry queue; HTTP requests never hold a SQLite transaction open."""

import asyncio
import json
import random
import sqlite3
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import partial
from hashlib import sha256
from time import perf_counter
from typing import Any, NamedTuple
from uuid import uuid4

from unitytranslator.diagnostics import Diagnostic
from unitytranslator.dialogue_context import DialogueContextStore
from unitytranslator.domain import PROMPT_VERSIONS, GenerationProfile, OperationCancelled
from unitytranslator.policy import CompiledGlossary, GlossaryRule, PolicyStore, prompt_rule
from unitytranslator.providers import (
    REASONING_MODES,
    LocalProvider,
    ProviderError,
    local_endpoint,
    reasoning_supported,
)
from unitytranslator.renpy_format import RENPY_FORMATS
from unitytranslator.repository import ProjectRepository, canonical, now
from unitytranslator.translation_memory import (
    STATEMENT_MEMORY_VERSION,
    offer_job_results,
)

MAX_PARALLEL_REQUESTS = 36
# A reviewed pilot survives source updates touching at most one record in this many.
PILOT_DRIFT_SHARE = 20
PILOT_SOURCES = "pilot_sources:"
# Outcome of a queued record whose source changed or left before its request.
SKIPPED_SOURCE = "source_changed"
MAX_ATTEMPTS = 3
# Server outages are not the record's fault: they keep their attempt history but refund the
# attempt budget. Consecutive outages spanning several records pause the job; a record that
# alone keeps failing this way is failed after a bounded number of consecutive outage runs.
OUTAGE_CODES = frozenset({"connection", "server_unavailable"})
OUTAGE_PAUSE_STREAK = 5
MAX_RECORD_OUTAGES = 5
RETRY_CODES = frozenset({
    "timeout",
    "invalid_response",
    "validation_error",
    "response_schema_error",
    "protected_content_error",
    "control_marker_error",
    "output_truncated",
    "unexpected_tool_call",
})
PAUSE_CODES = frozenset({"out_of_memory", "not_found", "unauthorized", "unsupported_option"})


# A running job reports progress at most this often; each report is two key lookups.
PROGRESS_INTERVAL = 0.2
# English template of the warning when a job's parallel requests exceed the server's slots.
SERVER_SLOT_WARNING = (
    "The job sends up to {p0} parallel requests, but the model server reports {p1} slots. "
    "Requests beyond the slots wait in the server's queue and count toward their timeout; "
    "reduce parallel requests to {p1} or start the server with more slots."
)


def retry_delay(failures: int, base: float) -> float:
    """Jittered exponential backoff, capped at 30 seconds."""
    return float(min(30.0, base * 2 ** max(0, failures - 1)) * random.uniform(0.5, 1.0))


def slot_warning(parallel_requests: int, server_slots: int | None) -> dict[str, Any] | None:
    """A structured warning when more requests run in parallel than the server has slots."""
    if server_slots is None or parallel_requests <= server_slots:
        return None
    params = {"p0": str(parallel_requests), "p1": str(server_slots)}
    return {
        "kind": "server_slots",
        "code": SERVER_SLOT_WARNING,
        "params": params,
        "message": SERVER_SLOT_WARNING.format(**params),
    }


class Claim(NamedTuple):
    """A claimed record with its started run; ``item`` is None when nothing was claimed."""

    item: dict[str, Any] | None
    run_id: str
    metadata: dict[str, Any]
    stale_skipped: int


def run_interval(created_at: str, elapsed: float) -> tuple[float, float]:
    """Wall-clock span of one request: its recorded start plus its measured duration."""
    start = datetime.fromisoformat(created_at).timestamp()
    return start, start + elapsed


class ActiveTime:
    """Union of request spans: wall-clock time while at least one request was running.

    Parallel requests overlap and count once; time with no request (pauses, closed
    application, preparation) counts not at all. The spans come from stored runs, so a
    restart or resume rebuilds the same value.
    """

    def __init__(self, spans: Iterable[tuple[float, float]] = ()) -> None:
        self.starts: list[float] = []
        self.ends: list[float] = []
        self.total = 0.0
        for start, end in spans:
            self.add(start, end)

    def add(self, start: float, end: float) -> None:
        if not end > start:
            return
        # Disjoint, sorted spans: merge every span that overlaps or touches [start, end].
        first = bisect_left(self.ends, start)
        last = bisect_right(self.starts, end)
        if first < last:
            start = min(start, self.starts[first])
            end = max(end, self.ends[last - 1])
            self.total -= sum(
                self.ends[index] - self.starts[index] for index in range(first, last)
            )
        del self.starts[first:last]
        del self.ends[first:last]
        self.starts.insert(first, start)
        self.ends.insert(first, end)
        self.total += end - start


@dataclass
class ProgressState:
    """The sums behind a job's progress result; see JobStore.progress_state.

    ``active`` covers the runs of finished (completed or failed) records only, the same
    records as ``measured_records`` and ``measured_chars``.
    """

    counts: dict[str, int]
    generation_seconds: float
    measured_records: int
    measured_chars: int
    measured_seconds: float
    remaining_chars: int
    active: ActiveTime = field(default_factory=ActiveTime)


class ProgressTracker:
    """Live progress of a running job, updated from each committed record.

    The first report scans the job once; afterwards each committed record updates the
    sums with at most one index lookup. Rare transitions (stale records skipped at claim,
    lost claims, cancelled requests) mark it stale, and the next report scans once again.
    Updates must follow their commit without an await in between.
    """

    def __init__(self, store: "JobStore", job_id: str):
        self.store = store
        self.job_id = job_id
        self.state: ProgressState | None = None

    def invalidate(self) -> None:
        """Scan again at the next report."""
        self.state = None

    def move(self, old: str, new: str) -> None:
        if self.state is not None:
            counts = self.state.counts
            counts[old] = counts.get(old, 0) - 1
            counts[new] = counts.get(new, 0) + 1

    def claimed(self, stale_skipped: int) -> None:
        self.move("queued", "processing")
        if stale_skipped:
            self.invalidate()

    def attempt_recorded(self, elapsed: float) -> None:
        if self.state is not None:
            self.state.generation_seconds += elapsed

    def requeued(self) -> None:
        self.move("processing", "queued")

    def finished(self, item: dict[str, Any], status: str | None) -> None:
        """A claimed record left processing with ``status`` (None: claim was lost)."""
        if status not in ("completed", "skipped", "failed"):
            self.invalidate()
        if self.state is None or status is None:
            return
        self.move("processing", status)
        chars = len(item["source_text"])
        self.state.remaining_chars -= chars
        if status in ("completed", "failed"):
            spans = self.store.record_spans(self.job_id, item["unit_id"])
            seconds = sum(end - start for start, end in spans)
            if seconds > 0:
                self.state.measured_records += 1
                self.state.measured_chars += chars
                self.state.measured_seconds += seconds
                for start, end in spans:
                    self.state.active.add(start, end)

    def snapshot(self) -> dict[str, Any]:
        if self.state is None:
            self.state = self.store.progress_state(self.job_id)
        return self.store.progress_view(self.job_id, self.state)


class JobStore:
    def __init__(self, repository: ProjectRepository):
        self.repository = repository
        self._drift_cache: dict[str, tuple[int, int]] | None = None

    def fingerprint(
        self, profile: GenerationProfile | None = None, *,
        control_markers: bool | str = True,
    ) -> str:
        """Source identity of the pilot gate.

        An active fixed control marker policy joins it, because it changes what the model
        sees; projects without the policy keep their fingerprint and reviewed pilots.
        ``control_markers`` False or a stored version replaces the active policy, only to
        explain a readiness change.
        """
        digest = sha256()
        for index, row in enumerate(self.repository.db.execute(
            "SELECT unit_id,source_revision FROM text_units WHERE active=1 ORDER BY unit_id"
        )):
            if index % 1024 == 0:
                self.repository.check_cancelled()
            digest.update(canonical(list(row)).encode("utf-8"))
        # Newer text rules join the identity, so a rule upgrade needs a new pilot. Legacy
        # rules add nothing and keep existing reviewed pilots valid.
        newer = sorted({
            json.loads(row[0]).get("format_rules") for row in self.repository.db.execute(
                "SELECT descriptor_json FROM source_descriptors WHERE active=1"
            )
        } - {None, "protected-i2-v4", "literal-lines-v1", "renpy-text-v1"})
        if newer:
            digest.update(canonical(newer).encode("utf-8"))
        markers = (
            control_markers if isinstance(control_markers, str)
            else self.repository.control_marker_version() if control_markers else None
        )
        if markers is not None:
            digest.update(("control-markers:" + markers).encode("utf-8"))
        if profile is not None and profile.dialogue_context != "none":
            digest.update(profile.dialogue_context.encode())
            digest.update(DialogueContextStore(self.repository).fingerprint().encode())
        return digest.hexdigest()

    def _source_policy(self, control_markers: bool | str = True) -> dict[str, Any]:
        """The rules and markers a pilot ran with; neither may drift."""
        return {
            "format_rules": sorted({
                json.loads(row[0]).get("format_rules") or "" for row in self.repository.db.execute(
                    "SELECT descriptor_json FROM source_descriptors WHERE active=1"
                )
            }),
            "control_markers": (
                control_markers if isinstance(control_markers, str)
                else self.repository.control_marker_version() if control_markers else None
            ),
        }

    def _bind_pilot_sources(self, db: sqlite3.Connection, job_id: str) -> None:
        """Record the snapshots a pilot sampled, so a later drift can be counted."""
        snapshots = [row[0] for row in db.execute(
            "SELECT DISTINCT (SELECT ss.id FROM source_snapshots ss JOIN snapshot_sources s "
            "ON s.snapshot_id=ss.id WHERE s.source_id=d.id "
            "ORDER BY ss.created_at DESC,ss.rowid DESC LIMIT 1) "
            "FROM source_descriptors d WHERE d.active=1"
        ) if row[0] is not None]
        db.execute(
            "INSERT INTO project_settings(key,value) VALUES(?,?)",
            (PILOT_SOURCES + job_id, canonical({
                "version": 1, "snapshots": sorted(snapshots), **self._source_policy(),
            })),
        )

    def source_drift(
        self, job: dict[str, Any], fingerprint: str, *, control_markers: bool | str = True,
    ) -> int | None:
        """Records added or changed since a pilot, or None when it no longer applies.

        A game update usually changes a few records. A pilot stays valid while at most
        1/PILOT_DRIFT_SHARE of the current records differ from the snapshots it sampled and
        the text rules and control markers are the same; model and generation settings are
        compared by the caller. Projects too small for that share, and pilots recorded
        before this rule, need the exact source identity.
        """
        if job["source_fingerprint"] == fingerprint:
            return 0
        row = self.repository.db.execute(
            "SELECT value FROM project_settings WHERE key=?", (PILOT_SOURCES + job["id"],)
        ).fetchone()
        if row is None:
            return None
        bound = json.loads(row[0])
        policy = self._source_policy(control_markers)
        if bound.get("version") != 1 or any(bound.get(k) != v for k, v in policy.items()):
            return None
        total, changed = self._drift_counts(canonical(bound["snapshots"]))
        allowed = total // PILOT_DRIFT_SHARE
        return changed if allowed and changed <= allowed else None

    def _drift_counts(self, snapshots: str) -> tuple[int, int]:
        """Active records, and how many of them the given snapshots do not hold as they are."""
        known = self._drift_cache
        if known is not None and snapshots in known:
            return known[snapshots]
        total = int(self.repository.db.execute(
            "SELECT count(*) FROM text_units WHERE active=1"
        ).fetchone()[0])
        # Walk each snapshot once; probing all of them per record is slow for templates.
        same = int(self.repository.db.execute(
            "SELECT count(DISTINCT s.unit_id) FROM json_each(?) j "
            "CROSS JOIN snapshot_units s ON s.snapshot_id=j.value "
            "CROSS JOIN text_units u ON u.unit_id=s.unit_id "
            "WHERE u.active=1 AND u.source_revision=s.source_revision", (snapshots,),
        ).fetchone()[0])
        if known is not None:
            known[snapshots] = (total, total - same)
        return total, total - same

    def create(
        self,
        units: Sequence[str],
        profile: GenerationProfile,
        kind: str = "prototype",
        retranslate: bool = False,
        approved_candidates: bool = False,
        memory_deferred: int | None = None,
    ) -> str:
        """Queue ``units``; a bulk job with ``memory_deferred`` offers repeats afterwards.

        ``memory_deferred`` counts the repeated records left out of ``units`` (see
        translation_memory.representative_plan). After every queued record has finished,
        the job offers its warning-free results to them as unapproved memory candidates.
        """
        if kind not in ("prototype", "pilot", "bulk") or len(units) != len(set(units)) or not units:
            raise ValueError("Invalid job type or record selection.")
        if memory_deferred is not None and (
            kind != "bulk" or type(memory_deferred) is not int or memory_deferred < 0
        ):
            raise ValueError("Only bulk jobs can leave repeated records to translation memory.")
        if (kind == "prototype" and len(units) > 10) or (kind == "pilot" and len(units) > 200):
            raise ValueError("The prototype or pilot record limit was exceeded.")
        if profile.provider not in ("lm-studio", "llama-cpp") or not profile.model.strip():
            raise ValueError("A provider and model selection is required.")
        if profile.reasoning_effort not in REASONING_MODES or not reasoning_supported(
            profile.provider, profile.reasoning_effort
        ):
            raise ValueError("This reasoning option is not available for the selected provider.")
        if (
            not 512 <= profile.context_tokens <= 1_048_576
            or not 128 <= profile.output_tokens <= 8192
        ):
            raise ValueError("The context or output token limit is invalid.")
        if not 0 <= profile.temperature <= 2 or profile.prompt_version not in PROMPT_VERSIONS:
            raise ValueError("Invalid generation profile.")
        local_endpoint(profile.address)
        if profile.dialogue_context not in ("none", "source-window-v1"):
            raise ValueError("Unknown dialogue context policy.")
        policy = PolicyStore(self.repository)
        policy.rules(profile.glossary_version)
        policy.style(profile.style_version, "unknown")
        encoded = canonical(profile.to_dict())
        fingerprint = self.fingerprint(profile)
        if kind == "bulk" and not self.pilot_reviewed(profile, fingerprint):
            raise ValueError(
                "A bulk job cannot be created until the pilot report for this profile "
                "and source has been shown to the user."
            )
        identifier = uuid4().hex
        # Context reconstruction is read-only and may be expensive on a cold large
        # snapshot. Finish it before opening the short atomic queue transaction.
        if profile.dialogue_context != "none":
            units = DialogueContextStore(self.repository).order(list(units))
        self.repository.check_cancelled()
        with self.repository.transaction() as db:
            selected = []
            for unit in units:
                self.repository.check_cancelled()
                row = db.execute(
                    "SELECT u.source_revision,u.active,w.status,w.version,"
                    "w.translation_revision FROM text_units u JOIN work_items w USING(unit_id) "
                    "WHERE u.unit_id=?",
                    (unit,),
                ).fetchone()
                if row is None or not row["active"]:
                    raise ValueError("The selected source record is no longer active.")
                if row["status"] == "processing" or (
                    row["status"] == "approved" and not approved_candidates
                ):
                    continue
                if row["translation_revision"] is not None and not retranslate:
                    continue
                selected.append(
                    (unit, row["source_revision"], row["version"], int(row["status"] == "approved"))
                )
            if not selected:
                raise ValueError(
                    "The selection has no pending records to translate; approvals are preserved."
                )
            db.execute(
                "INSERT INTO jobs(id,kind,status,profile_json,source_fingerprint,"
                "created_at,updated_at) "
                "VALUES(?,?,'queued',?,?,?,?)",
                (identifier, kind, encoded, fingerprint, now(), now()),
            )
            if kind == "pilot":
                self._bind_pilot_sources(db, identifier)
            if profile.dialogue_context != "none":
                contexts = DialogueContextStore(self.repository)
                contexts.bind(identifier)
            if memory_deferred is not None:
                db.execute(
                    "INSERT INTO project_settings(key,value) VALUES(?,?)",
                    (
                        "memory_offer:" + identifier,
                        canonical({
                            "version": STATEMENT_MEMORY_VERSION,
                            "deferred": memory_deferred,
                            "offered": None,
                        }),
                    ),
                )
            db.executemany(
                "INSERT INTO job_items(job_id,unit_id,source_revision,work_version,"
                "candidate_only,status) "
                "VALUES(?,?,?,?,?,'queued')",
                [(identifier, *row) for row in selected],
            )
            self.repository.check_cancelled()
        return identifier

    def _reviewed_pilots(self) -> list[dict[str, Any]]:
        return [dict(row) for row in self.repository.db.execute(
            "SELECT * FROM jobs WHERE kind='pilot' AND report_seen=1 "
            "AND status IN ('completed','completed_with_errors','cancelled') "
            "ORDER BY created_at DESC,rowid DESC",
        )]

    def _pilot_drift(
        self, profile: GenerationProfile, fingerprint: str, *,
        control_markers: bool | str = True,
    ) -> int | None:
        """The smallest source drift of a reviewed pilot with these settings, if any."""
        expected = replace(profile, glossary_version=None, style_version=None)
        matching = [job for job in self._reviewed_pilots() if replace(
            GenerationProfile(**json.loads(job["profile_json"])),
            glossary_version=None, style_version=None,
        ) == expected]
        if any(job["source_fingerprint"] == fingerprint for job in matching):
            return 0
        drifts = [
            drift for job in matching
            if (drift := self.source_drift(
                job, fingerprint, control_markers=control_markers,
            )) is not None
        ]
        return min(drifts) if drifts else None

    def pilot_reviewed(
        self, profile: GenerationProfile, fingerprint: str | None = None, *,
        control_markers: bool | str = True,
    ) -> bool:
        return self._pilot_drift(
            profile, fingerprint or self.fingerprint(profile), control_markers=control_markers,
        ) is not None

    def create_review_job(
        self, records: list[dict[str, Any]], profile: GenerationProfile,
    ) -> str:
        """Queue an exact review page without resetting records or their attempt history."""
        if not 1 <= len(records) <= 200 or len({r["unit_id"] for r in records}) != len(records):
            raise ValueError("Select 1–200 distinct records from the current page.")
        with self.repository.transaction() as db:
            for record in records:
                current = db.execute(
                    "SELECT u.source_revision,u.active,w.version,w.translation_revision,w.status "
                    "FROM text_units u JOIN work_items w USING(unit_id) WHERE unit_id=?",
                    (record["unit_id"],),
                ).fetchone()
                if (
                    current is None or not current["active"] or current["status"] == "processing"
                    or type(record["version"]) is not int
                    or any(current[key] != record[key] for key in (
                        "source_revision", "version", "translation_revision",
                    ))
                    or db.execute("SELECT 1 FROM editor_drafts WHERE unit_id=?",
                                  (record["unit_id"],)).fetchone()
                ):
                    raise ValueError(
                        "Page records changed or have drafts. Refresh the page and try again."
                    )
            return self.create(
                [record["unit_id"] for record in records], profile, "bulk",
                retranslate=True, approved_candidates=True,
            )

    def reviewed_pilot(self) -> dict[str, Any] | None:
        fingerprints: dict[str, str] = {}
        for row in self._reviewed_pilots():
            saved = GenerationProfile(**json.loads(row["profile_json"]))
            if saved.dialogue_context not in fingerprints:
                fingerprints[saved.dialogue_context] = self.fingerprint(saved)
            if self.source_drift(row, fingerprints[saved.dialogue_context]) is not None:
                return row
        return None

    def bulk_readiness(self, profile: GenerationProfile) -> dict[str, Any]:
        """Whether a reviewed pilot covers these settings and sources, or why not."""
        # Several pilots usually share their snapshots; count each set once per call.
        self._drift_cache = {}
        try:
            return self._bulk_readiness(profile)
        finally:
            self._drift_cache = None

    def _bulk_readiness(self, profile: GenerationProfile) -> dict[str, Any]:
        drift = self._pilot_drift(profile, self.fingerprint(profile))
        if drift is not None:
            # A non-zero count tells the user how much text the pilot did not cover.
            return {"allowed": True, "reason": None, "pilot_job_id": None,
                    "different_fields": [], "source_drift": drift}
        pilot = self.reviewed_pilot()
        if pilot is not None:
            previous = GenerationProfile(**json.loads(pilot["profile_json"])).to_dict()
            current = profile.to_dict()
            return {
                "allowed": False, "reason": "profile_changed", "pilot_job_id": pilot["id"],
                "different_fields": sorted(key for key in previous.keys() | current.keys()
                                           if key not in ("glossary_version", "style_version")
                                           and previous.get(key) != current.get(key)),
            }
        seen = self.repository.db.execute(
            "SELECT 1 FROM jobs WHERE kind='pilot' AND report_seen=1 LIMIT 1"
        ).fetchone()
        reason = "source_changed" if seen else "review_needed"
        if seen and self.markers_changed(profile):
            reason = "control_markers_changed"
        return {"allowed": False, "reason": reason,
                "pilot_job_id": None, "different_fields": []}

    def markers_changed(self, profile: GenerationProfile) -> bool:
        """Whether a reviewed pilot matches the sources under another marker policy."""
        current = self.repository.control_marker_version()
        others: list[bool | str] = [False] if current is not None else []
        others += [
            str(row[0]).split(":", 1)[1] for row in self.repository.db.execute(
                "SELECT key FROM project_settings WHERE key LIKE 'control^_markers:%' "
                "ESCAPE '^' ORDER BY key"
            ) if str(row[0]).split(":", 1)[1] != current
        ]
        return any(
            self.pilot_reviewed(
                profile, self.fingerprint(profile, control_markers=version),
                control_markers=version,
            )
            for version in others
        )

    def job(self, job_id: str) -> dict[str, Any]:
        row = self.repository.db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise ValueError("Job not found.")
        return dict(row)

    def unfinished(self) -> list[dict[str, Any]]:
        """Jobs that still hold queued records, newest first, with their waiting count."""
        return [dict(row) for row in self.repository.db.execute(
            "SELECT id AS job_id,kind,status,created_at,(SELECT count(*) FROM job_items i "
            "WHERE i.job_id=jobs.id AND i.status IN ('queued','processing')) AS waiting "
            "FROM jobs WHERE status IN ('queued','running','pausing','paused') "
            "ORDER BY created_at DESC,rowid DESC"
        )]

    def progress(self, job_id: str) -> dict[str, Any]:
        """Progress from a full scan of the job's records and runs."""
        return self.progress_view(job_id, self.progress_state(job_id))

    def memory_offer(self, job_id: str) -> dict[str, Any] | None:
        """Repeated records a bulk job left to translation memory; None for other jobs."""
        row = self.repository.db.execute(
            "SELECT value FROM project_settings WHERE key=?", ("memory_offer:" + job_id,)
        ).fetchone()
        return None if row is None else dict(json.loads(row[0]))

    def progress_state(self, job_id: str) -> ProgressState:
        db = self.repository.db
        counts = dict(db.execute(
            "SELECT status,count(*) FROM job_items WHERE job_id=? GROUP BY status", (job_id,)
        ).fetchall())
        elapsed = db.execute(
            "SELECT COALESCE(sum(elapsed_seconds),0) FROM translation_runs WHERE job_id=?",
            (job_id,),
        ).fetchone()[0]
        measured = db.execute(
            "SELECT count(*),coalesce(sum(length(s.source_text)),0),coalesce(sum("
            "(SELECT sum(r.elapsed_seconds) FROM translation_runs r "
            "WHERE r.job_id=i.job_id AND r.unit_id=i.unit_id)),0) "
            "FROM job_items i JOIN source_revisions s ON s.id=i.source_revision "
            "WHERE i.job_id=? AND i.status IN ('completed','failed') AND EXISTS "
            "(SELECT 1 FROM translation_runs r WHERE r.job_id=i.job_id "
            "AND r.unit_id=i.unit_id AND r.elapsed_seconds>0)",
            (job_id,),
        ).fetchone()
        remaining_chars = db.execute(
            "SELECT coalesce(sum(length(s.source_text)),0) FROM job_items i "
            "JOIN source_revisions s ON s.id=i.source_revision WHERE i.job_id=? "
            "AND i.status IN ('queued','processing')",
            (job_id,),
        ).fetchone()[0]
        active = ActiveTime(
            run_interval(row[0], float(row[1])) for row in db.execute(
                "SELECT r.created_at,r.elapsed_seconds FROM job_items i "
                "JOIN translation_runs r ON r.job_id=i.job_id AND r.unit_id=i.unit_id "
                "WHERE i.job_id=? AND i.status IN ('completed','failed') "
                "AND r.elapsed_seconds>0",
                (job_id,),
            )
        )
        return ProgressState(
            counts, float(elapsed), int(measured[0]), int(measured[1]), float(measured[2]),
            int(remaining_chars), active,
        )

    def progress_view(self, job_id: str, state: ProgressState) -> dict[str, Any]:
        """The progress result for ``state`` with the job's current status (key lookups).

        Live events and stored progress both carry a bulk job's memory offer.
        """
        job = self.job(job_id)
        offer = self.memory_offer(job_id)
        counts = {status: count for status, count in state.counts.items() if count}
        remaining = counts.get("queued", 0) + counts.get("processing", 0)
        # Wall-clock time while requests of finished records ran, so parallel requests
        # are not counted once each and paused time is not counted at all.
        seconds = state.active.total
        rate = (
            state.measured_records * 60 / seconds
            if seconds > 0 and state.measured_records else None
        )
        eta = (
            state.remaining_chars * seconds / state.measured_chars
            if state.remaining_chars and state.measured_chars and seconds > 0
            else None
        )
        result = {
            "job_id": job_id,
            "status": job["status"],
            "pause_reason": self.pause_reason(job_id) if job["pause_requested"] else None,
            "counts": counts,
            "total": sum(counts.values()),
            "generation_seconds": round(state.generation_seconds, 3),
            "measured_records": state.measured_records,
            "measured_characters": state.measured_chars,
            "active_seconds": round(seconds, 3),
            "records_per_minute": round(rate, 2) if rate is not None else None,
            "active_generation_eta_seconds": 0
            if remaining == 0
            else (round(eta, 1) if eta is not None else None),
            "eta_method": "completed-source-characters; wall-clock request time with "
            "overlapping parallel requests counted once and paused time excluded; approximate",
        }
        if offer is not None:
            result["memory_offer"] = offer
        return result

    def record_spans(self, job_id: str, unit_id: str) -> list[tuple[float, float]]:
        """Wall-clock spans of one record's measured runs in one job (one index lookup)."""
        return [
            run_interval(row[0], float(row[1]))
            for row in self.repository.db.execute(
                "SELECT created_at,elapsed_seconds FROM translation_runs "
                "WHERE job_id=? AND unit_id=? AND elapsed_seconds>0", (job_id, unit_id),
            )
        ]

    def pause_reason(self, job_id: str) -> str | None:
        row = self.repository.db.execute(
            "SELECT value FROM project_settings WHERE key=?", ("pause_reason:" + job_id,)
        ).fetchone()
        return row[0] if row else None

    def pilot_review_blocker(self, job_id: str) -> str | None:
        """Allow reviewed interrupted results only after a full sample was attempted."""
        job = self.job(job_id)
        if job["kind"] != "pilot" or job["status"] not in (
            "completed", "completed_with_errors", "cancelled",
        ):
            return "unfinished"
        fingerprint = self.fingerprint(GenerationProfile(**json.loads(job["profile_json"])))
        drift = self.source_drift(job, fingerprint)
        if drift is None:
            return "source_changed"
        count = self.repository.db.execute(
            "SELECT count(*) FROM job_items WHERE job_id=?", (job_id,)
        ).fetchone()[0]
        # Records added since the pilot were not there to sample.
        required = min(200, self.repository.count() - drift)
        if count < required:
            return "sample"
        if job["status"] == "cancelled" or not job["report_seen"] and (
            # An update before the review may have skipped sampled records unseen, also
            # when the earlier sources have returned since.
            job["source_fingerprint"] != fingerprint or self.repository.db.execute(
                "SELECT 1 FROM job_items WHERE job_id=? AND error_code=? LIMIT 1",
                (job_id, SKIPPED_SOURCE),
            ).fetchone() is not None
        ):
            attempted, completed, active = self.repository.db.execute(
                "SELECT coalesce(sum(attempts>0 OR EXISTS(SELECT 1 FROM translation_runs r "
                "WHERE r.job_id=job_items.job_id AND r.unit_id=job_items.unit_id "
                "AND r.status NOT IN ('processing','cancelled','interrupted'))),0),"
                "coalesce(sum(status='completed'),0),"
                "coalesce(sum(status IN ('queued','processing')),0) "
                "FROM job_items WHERE job_id=?", (job_id,),
            ).fetchone()
            if attempted < required or completed == 0 or active:
                return "sample"
        return None

    def acknowledge_pilot(self, job_id: str) -> None:
        blocker = self.pilot_review_blocker(job_id)
        if blocker is not None:
            raise ValueError({
                "unfinished": "Review a completed pilot report first.",
                "source_changed": "The source changed; a new pilot evaluation is required.",
                "sample": "The pilot sample is insufficient; create a representative pilot.",
            }[blocker])
        with self.repository.transaction() as db:
            db.execute("UPDATE jobs SET report_seen=1,updated_at=? WHERE id=?", (now(), job_id))

    def bulk_units(self) -> list[str]:
        return [
            str(row[0])
            for row in self.repository.db.execute(
                "SELECT u.unit_id FROM text_units u JOIN work_items w USING(unit_id) "
                "WHERE u.active=1 "
                "AND w.status='pending' AND w.translation_revision IS NULL ORDER BY u.unit_id"
            )
        ]

    def start(self, job_id: str) -> GenerationProfile:
        job = self.job(job_id)
        if not DialogueContextStore(self.repository).current(job_id):
            raise ValueError(
                "The sources changed after this job was prepared. Cancel it and start a new "
                "one; finished translations are kept."
            )
        if job["status"] not in ("queued", "paused") or job["cancel_requested"]:
            raise ValueError("This job cannot be started; check its status.")
        with self.repository.transaction() as db:
            if db.execute(
                "SELECT 1 FROM jobs WHERE id!=? AND status IN ('running','pausing')", (job_id,)
            ).fetchone():
                raise ValueError("Another model job is running.")
            db.execute(
                "UPDATE jobs SET status='running',pause_requested=0,updated_at=? WHERE id=?",
                (now(), job_id),
            )
            db.execute("DELETE FROM project_settings WHERE key=?", ("pause_reason:" + job_id,))
        return GenerationProfile(**json.loads(job["profile_json"]))

    def pause(self, job_id: str, reason: str = "user") -> None:
        with self.repository.transaction() as db:
            updated = db.execute(
                "UPDATE jobs SET pause_requested=1,status=CASE WHEN status IN "
                "('running','pausing') THEN 'pausing' ELSE 'paused' END,updated_at=? WHERE id=? "
                "AND status IN ('queued','running','pausing','paused')",
                (now(), job_id),
            )
            if updated.rowcount:
                # Keep the first reason of a pending pause; start() clears it on resume.
                db.execute(
                    "INSERT OR IGNORE INTO project_settings(key,value) VALUES(?,?)",
                    ("pause_reason:" + job_id, reason),
                )

    def cancel(self, job_id: str) -> None:
        with self.repository.transaction() as db:
            db.execute(
                "UPDATE jobs SET cancel_requested=1,status='cancelled',updated_at=? "
                "WHERE id=? AND status IN ('queued','running','pausing','paused')",
                (now(), job_id),
            )
            if not self.job(job_id)["cancel_requested"]:
                return
            rows = db.execute(
                "SELECT * FROM job_items WHERE job_id=? AND status='processing'", (job_id,)
            )
            for item in rows:
                db.execute(
                    "UPDATE work_items SET status='pending',version=version+1 "
                    "WHERE unit_id=? AND status='processing' AND version=?",
                    (item["unit_id"], item["work_version"]),
                )
            db.execute(
                "UPDATE job_items SET status='cancelled',claim_id=NULL "
                "WHERE job_id=? AND status IN ('queued','processing')",
                (job_id,),
            )

    def claim(self, job_id: str, avoid: frozenset[str] = frozenset()) -> dict[str, Any] | None:
        """Claim the next queued record; records in ``avoid`` go last, never skipped."""
        with self.repository.transaction() as db:
            return self._claim(db, job_id, avoid, [])

    def claim_attempt(
        self,
        job_id: str,
        avoid: frozenset[str],
        metadata: Callable[[dict[str, Any]], dict[str, Any]],
    ) -> Claim:
        """Claim the next record and start its attempt in one commit.

        ``metadata`` builds the run's metadata from the claimed record inside the
        transaction, so it must not await or write. A crash after this commit leaves a
        processing claim with a processing run, which reopening requeues and marks
        interrupted, exactly as a crash after a separate attempt commit did.
        """
        skipped: list[str] = []
        with self.repository.transaction() as db:
            item = self._claim(db, job_id, avoid, skipped)
            if item is None:
                return Claim(None, "", {}, len(skipped))
            values = metadata(item)
            return Claim(item, self._start_run(db, item, values), values, len(skipped))

    def _claim(
        self, db: Any, job_id: str, avoid: frozenset[str], skipped: list[str],
    ) -> dict[str, Any] | None:
        if not DialogueContextStore(self.repository).current(job_id):
            self.pause(job_id, "context_sources_changed")
            return None
        job = self.job(job_id)
        if job["pause_requested"] or job["cancel_requested"]:
            return None
        query = (
            "SELECT j.*,u.active,u.source_revision AS current_source,w.version,"
            "w.status AS work_status,s.source_text,s.category,s.context "
            "FROM job_items j JOIN text_units u USING(unit_id) "
            "JOIN work_items w USING(unit_id) "
            "JOIN source_revisions s ON s.id=j.source_revision "
            "WHERE j.job_id=? AND j.status='queued' "
        )
        while True:
            # Both statements keep the job_pending index order (no full sort).
            item = db.execute(
                query + "AND j.unit_id NOT IN (SELECT value FROM json_each(?)) "
                "ORDER BY j.rowid LIMIT 1", (job_id, json.dumps(sorted(avoid))),
            ).fetchone() if avoid else None
            if item is None:
                item = db.execute(
                    query + "ORDER BY j.rowid LIMIT 1", (job_id,)
                ).fetchone()
            if item is None:
                return None
            if (
                not item["active"]
                or item["current_source"] != item["source_revision"]
                or (item["work_status"] == "approved" and not item["candidate_only"])
                or item["attempts"] >= 3
                or item["version"] != item["work_version"]
            ):
                status = "failed" if item["attempts"] >= 3 else "skipped"
                moved = not item["active"] or item["current_source"] != item["source_revision"]
                db.execute(
                    "UPDATE job_items SET status=?,error_code=? "
                    "WHERE job_id=? AND unit_id=?",
                    (status, SKIPPED_SOURCE if moved else "stale_or_exhausted", job_id,
                     item["unit_id"]),
                )
                skipped.append(item["unit_id"])
                continue
            if item["work_status"] == "processing":
                raise ValueError("The record is being processed by another job.")
            claim = uuid4().hex
            version = item["version"] if item["candidate_only"] else item["version"] + 1
            if not item["candidate_only"]:
                db.execute(
                    "UPDATE work_items SET status='processing',version=? WHERE unit_id=?",
                    (version, item["unit_id"]),
                )
            db.execute(
                "UPDATE job_items SET status='processing',work_version=?,claim_id=? "
                "WHERE job_id=? AND unit_id=?",
                (version, claim, job_id, item["unit_id"]),
            )
            return {**dict(item), "claim_id": claim, "work_version": version}

    def attempt(self, item: dict[str, Any], metadata: dict[str, Any]) -> str:
        with self.repository.transaction() as db:
            return self._start_run(db, item, metadata)

    def _start_run(self, db: Any, item: dict[str, Any], metadata: dict[str, Any]) -> str:
        identifier = uuid4().hex
        updated = db.execute(
            "UPDATE job_items SET attempts=attempts+1 WHERE job_id=? "
            "AND unit_id=? AND claim_id=? AND status='processing' AND attempts<3",
            (item["job_id"], item["unit_id"], item["claim_id"]),
        )
        if updated.rowcount != 1:
            raise ValueError("The job claim is invalid or the attempt budget is exhausted.")
        # Run numbers follow history, not the refundable budget, so they never repeat.
        count = db.execute(
            "SELECT COALESCE(MAX(attempt),0)+1 FROM translation_runs "
            "WHERE job_id=? AND unit_id=?",
            (item["job_id"], item["unit_id"]),
        ).fetchone()[0]
        db.execute(
            "INSERT INTO translation_runs(id,job_id,unit_id,source_revision,attempt,"
            "metadata_json,status,created_at) VALUES(?,?,?,?,?,?,'processing',?)",
            (
                identifier,
                item["job_id"],
                item["unit_id"],
                item["source_revision"],
                count,
                canonical(metadata),
                now(),
            ),
        )
        return identifier

    def record_attempt(
        self, run_id: str, status: str, elapsed: float, metadata: dict[str, Any]
    ) -> None:
        with self.repository.transaction() as db:
            self._record_run(db, run_id, status, elapsed, metadata)

    @staticmethod
    def _record_run(
        db: Any, run_id: str, status: str, elapsed: float, metadata: dict[str, Any],
    ) -> None:
        db.execute(
            "UPDATE translation_runs SET status=?,elapsed_seconds=?,metadata_json=? WHERE id=?",
            (status, elapsed, canonical(metadata), run_id),
        )

    def finish(self, item: dict[str, Any], result: dict[str, Any], run_id: str) -> bool:
        with self.repository.transaction() as db:
            return self._finish(db, item, result, run_id)[0]

    def complete(
        self,
        item: dict[str, Any],
        result: dict[str, Any],
        run_id: str,
        elapsed: float,
        metadata: dict[str, Any],
    ) -> tuple[bool, str | None]:
        """Store a model result and its run record in one commit.

        Returns whether the candidate was accepted and the record's new job status, or
        None when its claim was already gone (cancelled or requeued). Either way the run
        is recorded as accepted or stale with ``metadata`` and the response summary.
        """
        with self.repository.transaction() as db:
            accepted, status = self._finish(db, item, result, run_id)
            self._record_run(
                db, run_id, "accepted" if accepted else "stale", elapsed,
                {
                    **metadata,
                    "result": {
                        k: v for k, v in result.items() if k not in ("source", "translation")
                    },
                },
            )
        return accepted, status

    def _finish(
        self, db: Any, item: dict[str, Any], result: dict[str, Any], run_id: str,
    ) -> tuple[bool, str | None]:
        if not DialogueContextStore(self.repository).current(item["job_id"]):
            failed = self._fail(db, item, "context_sources_changed", False)
            self.pause(item["job_id"], "context_sources_changed")
            return False, "failed" if failed else None
        valid = db.execute(
            "SELECT 1 FROM job_items j JOIN jobs b ON b.id=j.job_id "
            "WHERE j.job_id=? AND j.unit_id=? AND j.claim_id=? "
            "AND j.status='processing' AND b.cancel_requested=0",
            (item["job_id"], item["unit_id"], item["claim_id"]),
        ).fetchone()
        if valid is None:
            return False, None
        metadata = {
            key: value for key, value in result.items() if key not in ("source", "translation")
        }
        metadata["run_id"] = run_id
        from unitytranslator.validation import REVIEW_CHECKS_VERSION

        metadata["review_checks_version"] = REVIEW_CHECKS_VERSION
        metadata["protected_format_version"] = self.repository.format_rules(item["unit_id"])
        accepted = self.repository.candidate(
            item["unit_id"],
            item["source_revision"],
            item["work_version"],
            result["translation"],
            "model",
            metadata,
            result.get("issues", []),
        )
        candidate_revision = None
        if item["candidate_only"]:
            current = db.execute(
                "SELECT u.source_revision,u.active,w.version,w.status "
                "FROM text_units u JOIN work_items w USING(unit_id) WHERE u.unit_id=?",
                (item["unit_id"],),
            ).fetchone()
            candidate_id, _ = self.repository.candidate_identity(
                item["unit_id"], item["source_revision"], result["translation"], "model",
                metadata,
            )
            candidate = db.execute(
                "SELECT id FROM translation_revisions WHERE id=?", (candidate_id,)
            ).fetchone()
            from unitytranslator.validation import format_issues

            accepted = bool(
                current
                and candidate
                and current["active"]
                and current["source_revision"] == item["source_revision"]
                and current["version"] == item["work_version"]
                and current["status"] == "approved"
                and not format_issues(
                    item["source_text"],
                    result["translation"],
                    rules=self.repository.format_rules(item["unit_id"]),
                    markers=self.repository.control_markers(),
                )
            )
            if accepted:
                candidate_revision = candidate[0]
        revision = candidate_revision or (
            db.execute(
                "SELECT translation_revision FROM work_items WHERE unit_id=?",
                (item["unit_id"],),
            ).fetchone()[0]
            if accepted
            else None
        )
        status = "completed" if accepted else "skipped"
        db.execute(
            "UPDATE job_items SET status=?,claim_id=NULL,error_code=?,result_revision=? "
            "WHERE job_id=? AND unit_id=?",
            (
                status,
                None if accepted else "stale_result",
                revision,
                item["job_id"],
                item["unit_id"],
            ),
        )
        return accepted, status

    def fail(self, item: dict[str, Any], code: str, retry: bool = False) -> bool:
        """Release a claim as queued (retry) or failed; False when the claim was gone."""
        with self.repository.transaction() as db:
            return self._fail(db, item, code, retry)

    def _fail(self, db: Any, item: dict[str, Any], code: str, retry: bool) -> bool:
        updated = db.execute(
            "UPDATE job_items SET status=?,claim_id=NULL,error_code=? "
            "WHERE job_id=? AND unit_id=? AND claim_id=? AND status='processing'",
            (
                "queued" if retry else "failed",
                code,
                item["job_id"],
                item["unit_id"],
                item["claim_id"],
            ),
        )
        if not updated.rowcount:
            return False
        status = (
            "pending"
            if retry or code in OUTAGE_CODES
            else "needs_review"
            if code == "context"
            else "validation_error"
        )
        work = db.execute(
            "UPDATE work_items SET status=?,version=version+1 WHERE unit_id=? "
            "AND version=? AND status='processing'",
            (status, item["unit_id"], item["work_version"]),
        )
        if work.rowcount and retry:
            db.execute(
                "UPDATE job_items SET work_version=work_version+1 "
                "WHERE job_id=? AND unit_id=?",
                (item["job_id"], item["unit_id"]),
            )
        return True

    def record_failure(
        self,
        item: dict[str, Any],
        run_id: str,
        code: str,
        elapsed: float,
        metadata: dict[str, Any],
        *,
        refund: bool = False,
        release: bool | None = None,
    ) -> bool | None:
        """Record a failed attempt in one commit, optionally refunding or releasing it.

        ``refund`` returns an outage attempt to the budget. ``release`` also releases the
        claim now (True: requeue, False: fail); None keeps the claim, as during backoff,
        so the recorded failure stays charged if the run stops while waiting. Returns the
        release result, or None when the claim was kept.
        """
        with self.repository.transaction() as db:
            self._record_run(db, run_id, code, elapsed, metadata)
            if refund:
                self._refund(db, item)
            return None if release is None else self._fail(db, item, code, release)

    def consecutive_outages(self, job_id: str, unit_id: str) -> int:
        """Count this record's latest outage runs, across pause/resume cycles."""
        count = 0
        for (status,) in self.repository.db.execute(
            "SELECT status FROM translation_runs WHERE job_id=? AND unit_id=? "
            "ORDER BY attempt DESC", (job_id, unit_id),
        ):
            if status in ("processing", "cancelled", "interrupted"):
                continue
            if status not in OUTAGE_CODES:
                break
            count += 1
        return count

    def refund_attempt(self, item: dict[str, Any]) -> None:
        """Return an outage attempt to the record's budget; its run history stays."""
        with self.repository.transaction() as db:
            self._refund(db, item)

    @staticmethod
    def _refund(db: Any, item: dict[str, Any]) -> None:
        db.execute(
            "UPDATE job_items SET attempts=attempts-1 WHERE job_id=? AND unit_id=? "
            "AND claim_id=? AND status='processing' AND attempts>0",
            (item["job_id"], item["unit_id"], item["claim_id"]),
        )

    def interrupt(self, job_id: str, reason: str = "shutdown") -> None:
        """Pause a job whose run stopped without an explicit cancel; requeue its claims.

        Records whose latest request was cut off get that attempt back. Records waiting
        in backoff keep their already recorded failure. Nothing resumes automatically.
        """
        with self.repository.transaction() as db:
            if not self.job(job_id)["pause_requested"]:
                self.pause(job_id, reason)
            rows = db.execute(
                "SELECT * FROM job_items WHERE job_id=? AND status='processing'", (job_id,)
            ).fetchall()
            for item in rows:
                latest = db.execute(
                    "SELECT status FROM translation_runs WHERE job_id=? AND unit_id=? "
                    "ORDER BY attempt DESC LIMIT 1",
                    (job_id, item["unit_id"]),
                ).fetchone()
                refund = int(latest is not None and latest[0] == "cancelled")
                work = db.execute(
                    "UPDATE work_items SET status='pending',version=version+1 "
                    "WHERE unit_id=? AND status='processing' AND version=?",
                    (item["unit_id"], item["work_version"]),
                )
                db.execute(
                    "UPDATE job_items SET status='queued',claim_id=NULL,"
                    "attempts=MAX(attempts-?,0),work_version=work_version+? "
                    "WHERE job_id=? AND unit_id=?",
                    (refund, int(work.rowcount == 1), job_id, item["unit_id"]),
                )

    def settle(self, job_id: str) -> dict[str, Any]:
        progress = self.progress(job_id)
        job = self.job(job_id)
        if job["cancel_requested"]:
            status = "cancelled"
        elif job["pause_requested"]:
            status = "paused"
        elif progress["counts"].get("queued", 0) or progress["counts"].get("processing", 0):
            status = "running"
        else:
            status = "completed_with_errors" if progress["counts"].get("failed", 0) else "completed"
        with self.repository.transaction() as db:
            db.execute("UPDATE jobs SET status=?,updated_at=? WHERE id=?", (status, now(), job_id))
        return self.progress(job_id)


class TranslationJobService:
    def __init__(
        self,
        repository: ProjectRepository,
        provider_factory: Callable[[GenerationProfile], Any] | None = None,
    ):
        self.repository = repository
        self.store = JobStore(repository)
        self.provider_factory = provider_factory
        self.task: asyncio.Task[Any] | None = None
        self.active_job: str | None = None

    def pause(self) -> None:
        if self.active_job is not None:
            self.store.pause(self.active_job)

    def cancel(self) -> None:
        if self.active_job is not None:
            self.store.cancel(self.active_job)
            if self.task is not None:
                self.task.cancel()

    def suspend(self, reason: str = "shutdown") -> None:
        """Stop the running job for close/project switch; it stays paused, not cancelled."""
        if self.active_job is not None:
            if not self.store.job(self.active_job)["pause_requested"]:
                self.store.pause(self.active_job, reason)
            if self.task is not None:
                self.task.cancel()

    async def run(
        self,
        job_id: str,
        progress: Callable[[dict[str, Any]], None] | None = None,
        *,
        parallel_requests: int = 1,
    ) -> dict[str, Any]:
        """Run a job: per record one claim-and-attempt commit and one result commit.

        The job owns one HTTP client, shared by its workers and closed on every exit.
        """
        if (
            type(parallel_requests) is not int
            or not 1 <= parallel_requests <= MAX_PARALLEL_REQUESTS
        ):
            raise Diagnostic(
                "Parallel requests must be between 1 and {p0}.", p0=MAX_PARALLEL_REQUESTS
            )
        if self.active_job is not None:
            raise ValueError("A translation job is already running.")
        profile = self.store.start(job_id)
        self.active_job = job_id
        self.task = asyncio.current_task()
        client: Any = None
        warnings: list[dict[str, Any]] = []
        try:
            provider = (
                self.provider_factory(profile)
                if self.provider_factory
                else LocalProvider(
                    profile.provider, profile.address,
                    structured_output=profile.structured_output,
                )
            )
            # Providers without these hooks (synthetic test providers) keep their own I/O.
            open_client = getattr(provider, "job_client", None)
            if callable(open_client):
                client = open_client(parallel_requests)
                provider = provider.with_client(client)
            probe = getattr(provider, "server_slots", None)
            server_slots = (
                await probe() if parallel_requests > 1 and callable(probe) else None
            )
            warning = slot_warning(parallel_requests, server_slots)
            if warning is not None:
                warnings.append(warning)
            await self._work(
                job_id, profile, provider, progress, parallel_requests, server_slots, warnings,
            )
            self._offer_memory(job_id, profile)
            return self._result(self.store.settle(job_id), warnings)
        except (asyncio.CancelledError, OperationCancelled):
            # Only an explicit cancel cancels; closing, switching projects or a cooperative
            # shutdown leaves the job paused with its queue intact for an explicit resume.
            if self.store.job(job_id)["cancel_requested"]:
                self.store.cancel(job_id)
            else:
                self.store.interrupt(job_id)
            return self._result(self.store.settle(job_id), warnings)
        finally:
            self.active_job = None
            self.task = None
            if client is not None:
                # Shielded so a second cancellation cannot leave the pool open.
                await asyncio.shield(client.aclose())

    def _offer_memory(self, job_id: str, profile: GenerationProfile) -> None:
        """Offer a finished bulk job's results to the repeated records it left out.

        Runs once every queued record has finished and the job was neither paused nor
        cancelled; a resumed job offers when it finishes. Candidates are unapproved.
        """
        offer = self.store.memory_offer(job_id)
        job = self.store.job(job_id)
        if offer is None or job["pause_requested"] or job["cancel_requested"]:
            return
        pending = self.repository.db.execute(
            "SELECT 1 FROM job_items WHERE job_id=? AND status IN ('queued','processing') "
            "LIMIT 1", (job_id,),
        ).fetchone()
        if pending is not None:
            return
        with self.repository.transaction() as db:
            offered = offer_job_results(self.repository, job_id, profile.to_dict())
            db.execute(
                "UPDATE project_settings SET value=? WHERE key=?",
                (
                    canonical({**offer, "offered": (offer.get("offered") or 0) + offered}),
                    "memory_offer:" + job_id,
                ),
            )

    @staticmethod
    def _result(progress: dict[str, Any], warnings: list[dict[str, Any]]) -> dict[str, Any]:
        """Run results and live progress carry this run's warnings, possibly none."""
        return {**progress, "warnings": list(warnings)}

    async def _work(
        self,
        job_id: str,
        profile: GenerationProfile,
        provider: Any,
        progress: Callable[[dict[str, Any]], None] | None,
        parallel_requests: int,
        server_slots: int | None,
        warnings: list[dict[str, Any]],
    ) -> None:
        policy = PolicyStore(self.repository)
        cached_rules: tuple[str | None, CompiledGlossary] | None = None
        last_event = 0.0
        outage_streak = 0
        outage_units: set[str] = set()
        tracker = ProgressTracker(self.store, job_id)
        slots = {"server_slots": server_slots} if server_slots is not None else {}

        def attempt_metadata(
            item: dict[str, Any], *, effective: GenerationProfile,
            rules: CompiledGlossary, relevant: list[GlossaryRule],
        ) -> dict[str, Any]:
            """The run's metadata; runs inside the claim transaction (no I/O, no await)."""
            # The record's own text rule decides which tokens are protected, not the I2 default.
            relevant.extend(
                rules.relevant(
                    item["source_text"], item["category"],
                    format_rules=self.repository.format_rules(item["unit_id"]),
                )
            )
            markers = self.repository.control_marker_version()
            tags = self.repository.presentation_tag_version()
            return {
                "profile": effective.to_dict(),
                "parallel_requests": parallel_requests,
                **slots,
                "glossary_rules": [r.document() for r in relevant],
                **({"control_markers_version": markers} if markers is not None else {}),
                **({"presentation_tags_version": tags} if tags is not None else {}),
            }

        async def worker() -> None:
            nonlocal last_event, cached_rules, outage_streak
            while True:
                # Capture saved policies once per attempt, before the HTTP await.
                effective = replace(
                    profile,
                    glossary_version=policy.active_version("glossary"),
                    style_version=policy.active_version("style"),
                )
                if cached_rules is None or cached_rules[0] != effective.glossary_version:
                    # Compiled once per content-addressed glossary version.
                    cached_rules = (
                        effective.glossary_version, policy.compiled(effective.glossary_version),
                    )
                glossary = cached_rules[1]
                relevant: list[GlossaryRule] = []
                # Records in a current outage go last, so a single failing record cannot
                # starve the others or masquerade as a server-wide outage.
                claim = self.store.claim_attempt(
                    job_id, frozenset(outage_units), partial(
                        attempt_metadata, effective=effective, rules=glossary,
                        relevant=relevant,
                    ),
                )
                if claim.item is None:
                    if claim.stale_skipped:
                        tracker.invalidate()
                    break
                item, run_id, metadata = claim.item, claim.run_id, claim.metadata
                tracker.claimed(claim.stale_skipped)
                started = perf_counter()
                try:
                    dialogue = (
                        DialogueContextStore(self.repository).window(
                            job_id, item["unit_id"], item["source_text"],
                        ) if profile.dialogue_context != "none" else None
                    )
                    if dialogue is not None:
                        metadata["dialogue_context"] = {
                            "digest": sha256(canonical(dialogue).encode()).hexdigest(),
                            **{key: value for key, value in dialogue.items()
                               if key != "references"},
                            "reference_ids": [r["unit_id"] for r in dialogue["references"]],
                        }
                    options: dict[str, Any] = {}
                    if dialogue is not None:
                        options["dialogue_context"] = dialogue
                    if profile.reasoning_effort != "default":
                        options["reasoning_effort"] = profile.reasoning_effort
                    format_rules = self.repository.format_rules(item["unit_id"])
                    if format_rules != "protected-i2-v4":
                        options["format_rules"] = format_rules
                    # The policy captured with this attempt; masking needs Ren'Py rules.
                    markers = self.repository.control_markers(
                        metadata.get("control_markers_version")
                    ) if "control_markers_version" in metadata else ()
                    if markers and format_rules in RENPY_FORMATS:
                        options["control_markers"] = markers
                    tags = self.repository.presentation_tags(
                        metadata.get("presentation_tags_version")
                    ) if "presentation_tags_version" in metadata else ()
                    if tags and format_rules in RENPY_FORMATS:
                        options["presentation_tags"] = tags
                    result = await provider.translate_record(
                        profile.model,
                        item["source_text"],
                        run_id[:12],
                        self.repository.source_language,
                        self.repository.target_language,
                        context_tokens=profile.context_tokens,
                        output_tokens=profile.output_tokens,
                        temperature=profile.temperature,
                        context=item["context"],
                        style=policy.style(effective.style_version, item["category"]),
                        # Scope already selected the rules; the prompt keeps the legacy shape.
                        glossary=[prompt_rule(r) for r in relevant],
                        prompt_version=profile.prompt_version,
                        category=item["category"],
                        **options,
                    )
                    result["glossary_version"] = effective.glossary_version
                    result["style_version"] = effective.style_version
                    for rule in glossary.violations(
                        item["source_text"], result["translation"], item["category"], relevant,
                        format_rules=format_rules,
                    ):
                        result.setdefault("issues", []).append(
                            "glossary_violation:" + rule.source
                        )
                    elapsed = perf_counter() - started
                    # The result, its revision, the record state and the run: one commit.
                    _, status = self.store.complete(item, result, run_id, elapsed, metadata)
                    tracker.attempt_recorded(elapsed)
                    tracker.finished(item, status)
                    outage_streak = 0
                    outage_units.clear()
                except OperationCancelled:
                    self.store.record_attempt(
                        run_id, "cancelled", perf_counter() - started, metadata,
                    )
                    tracker.invalidate()
                    raise asyncio.CancelledError() from None
                except (ProviderError, ValueError) as exc:
                    code = exc.code if isinstance(exc, ProviderError) else "unsupported_format"
                    failure_metadata = dict(metadata)
                    if isinstance(exc, ProviderError) and exc.diagnostics:
                        failure_metadata["error_diagnostics"] = exc.diagnostics
                    elapsed = perf_counter() - started
                    if code in OUTAGE_CODES:
                        outage_streak += 1
                        outage_units.add(item["unit_id"])
                        # This run is still processing, so it is not counted yet.
                        failures = self.store.consecutive_outages(job_id, item["unit_id"]) + 1
                        server_down = (
                            outage_streak >= OUTAGE_PAUSE_STREAK + parallel_requests - 1
                            and len(outage_units) > 1
                        )
                        release: bool | None
                        if failures >= MAX_RECORD_OUTAGES:
                            # One record that alone keeps failing is failed (left Pending
                            # for a later job) instead of pausing the job on every resume.
                            outage_units.discard(item["unit_id"])
                            release, server_down = False, False
                        else:
                            # A server-wide outage spans several records and outlasts the
                            # first concurrent wave of failures. Otherwise keep the claim
                            # while waiting so no other worker retries at once.
                            release = True if server_down else None
                        released = self.store.record_failure(
                            item, run_id, code, elapsed, failure_metadata,
                            refund=True, release=release,
                        )
                        tracker.attempt_recorded(elapsed)
                        if release is None:
                            await asyncio.sleep(retry_delay(failures, 2.0))
                            release = True
                            released = self.store.fail(item, code, True)
                        self._released(tracker, item, release, bool(released))
                        if server_down:
                            self.store.pause(job_id, code)
                    else:
                        outage_streak = 0
                        outage_units.clear()
                        retry = code in RETRY_CODES and item["attempts"] + 1 < MAX_ATTEMPTS
                        released = self.store.record_failure(
                            item, run_id, code, elapsed, failure_metadata,
                            release=None if retry else False,
                        )
                        tracker.attempt_recorded(elapsed)
                        if retry:
                            await asyncio.sleep(retry_delay(item["attempts"] + 1, 0.5))
                            released = self.store.fail(item, code, True)
                        self._released(tracker, item, retry, bool(released))
                        if code in PAUSE_CODES or (code == "timeout" and not retry):
                            self.store.pause(job_id, code)
                except asyncio.CancelledError:
                    self.store.record_attempt(
                        run_id, "cancelled", perf_counter() - started, metadata
                    )
                    tracker.invalidate()
                    raise
                current = perf_counter()
                if progress is not None and current - last_event >= PROGRESS_INTERVAL:
                    progress(self._result(tracker.snapshot(), warnings))
                    last_event = current
                await asyncio.sleep(0)

        workers = [asyncio.create_task(worker()) for _ in range(parallel_requests)]
        try:
            await asyncio.gather(*workers)
        except BaseException:
            for task in workers:
                task.cancel()
            await asyncio.gather(*workers, return_exceptions=True)
            raise

    @staticmethod
    def _released(
        tracker: ProgressTracker, item: dict[str, Any], retry: bool, released: bool,
    ) -> None:
        if not released:
            tracker.invalidate()
        elif retry:
            tracker.requeued()
        else:
            tracker.finished(item, "failed")
