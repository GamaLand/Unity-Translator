"""Declarative session commands: stable names, typed payloads and guards.

Command names and payload keys are the interface contract between the UI and the
session and must not change. Guards are checked in a fixed order before a handler
runs: an open project, then the payload's project identity, then idle state. Each
guard raises the same message the previous hand-written checks raised.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal, NotRequired, Required, TypedDict, TypeVar

from unitytranslator.diagnostics import Diagnostic

IdleScope = Literal["work", "extraction", "job"]


@dataclass(frozen=True)
class Guard:
    # Requires an open project ("Open a project first.").
    project: bool = True
    # Message raised when the payload's project_id is not the open project.
    identity: str | None = None
    # Busy scope and message: work = extraction or a running job.
    idle: tuple[IdleScope, str] | None = None
    # A missing installation session fails the identity check (installation commands).
    installation: bool = False


@dataclass(frozen=True)
class CommandSpec:
    name: str
    handler: Callable[[Any, Any], Awaitable[Any]]
    guard: Guard


# Unknown names in these families keep their family guard and message.
FAMILY_FALLBACKS: dict[str, tuple[Guard, str]] = {
    "deployment_": (
        Guard(
            identity="Installation request project identity does not match.",
            idle=("work", "Wait for extraction or translation to finish before installing or "
                  "removing."),
            installation=True,
        ),
        "Unknown installation action.",
    ),
    "editor_draft_": (
        Guard(identity="Draft request project identity does not match."),
        "Unknown draft action.",
    ),
}

Handler = TypeVar("Handler", bound=Callable[..., Awaitable[Any]])


def command(
    *names: str, project: bool = True, identity: str | None = None,
    idle: tuple[IdleScope, str] | None = None, installation: bool = False,
) -> Callable[[Handler], Handler]:
    """Register a session method under one or more command names."""
    guard = Guard(project, identity, idle, installation)

    def register(function: Handler) -> Handler:
        existing: list[tuple[str, Guard]] = getattr(function, "__commands__", [])
        function.__commands__ = [*existing, *((name, guard) for name in names)]  # type: ignore[attr-defined]
        return function

    return register


def registry(cls: type) -> dict[str, CommandSpec]:
    """Collect the commands declared on a session class; names must be unique."""
    found: dict[str, CommandSpec] = {}
    for attribute in vars(cls).values():
        for name, guard in getattr(attribute, "__commands__", ()):
            if name in found:
                raise Diagnostic("Duplicate session command: {p0}", p0=name)
            found[name] = CommandSpec(name, attribute, guard)
    return found


class Identified(TypedDict, total=False):
    project_id: Required[str]
    request_token: Any


class OpenPayload(TypedDict, total=False):
    game: str
    project: Required[str]
    existing_only: bool
    source_language: str
    target_language: str


class DeploymentPayload(Identified, total=False):
    log_file: str
    log_reviewed: bool
    review_id: str
    plan_id: str
    user_action: bool
    experimental_reviewed: bool


class DraftPayload(Identified, total=False):
    unit_id: Required[str]
    source_revision: str
    base_version: int
    text: str
    expected_revision: int


class PagePayload(TypedDict, total=False):
    offset: int
    search: str
    status: str
    category: str
    affected: bool
    # Optional narrowing filters (repository.REVIEW_FILTER_DEFAULTS); missing keys do not filter.
    file_prefix: str
    key_prefix: str
    speaker: str
    origin: str | None
    local_review: str | None
    dialogue_context: str
    request_token: Any


class EnginePayload(TypedDict, total=False):
    engine: str


class ExtractPayload(TypedDict, total=False):
    source: Required[str]
    engine: str
    format_rules: str
    # These repeat a returned ``source_changes`` or ``unfinished_jobs`` question for the
    # project it was asked about: the change token, and the job IDs the user agreed to cancel.
    confirm_source_changes: str
    cancel_jobs: list[str]
    project_id: str


class ModelPayload(TypedDict, total=False):
    provider: Required[Literal["lm-studio", "llama-cpp"]]
    address: Required[str]
    model: str
    structured_output: bool
    context_tokens: int
    output_tokens: int
    temperature: float
    reasoning_effort: str


class PolicyPayload(TypedDict):
    glossary: list[dict[str, Any]]
    styles: dict[str, Any]


class PolicyTemplatePayload(Identified, total=False):
    # A bundled template ID (policy_templates.BUNDLED_TEMPLATES); preview only.
    template: str
    # The preview token of policy_template_apply or policy_template_restore.
    token: str
    user_action: bool


class ControlMarkerPayload(TypedDict, total=False):
    markers: Required[list[dict[str, Any]]]
    request_token: Any


class PresentationTagPayload(TypedDict, total=False):
    # Custom Ren'Py tag names confirmed as presentation-only (presentation_tags).
    tags: Required[list[str]]
    request_token: Any


class EditPayload(TypedDict):
    unit_id: str
    version: int
    text: str


class ApprovePayload(TypedDict):
    unit_id: str
    version: int


class UnitPayload(TypedDict):
    unit_id: str


class CandidatePayload(TypedDict, total=False):
    unit_id: Required[str]
    version: Required[int]
    revision: Required[str]
    replace_approved: bool


class MatchingReviewPayload(Identified, total=False):
    # approve_identical, reset_empty or approve_filtered.
    action: str
    # Review filters, validated strictly by repository.review_filters.
    filters: dict[str, Any]
    # approve_filtered only: include_needs_review, include_reviewer_flagged (default False).
    options: dict[str, bool]
    token: str
    user_action: bool
    # approve_filtered only: the internal typed count confirmation of the preview count.
    confirmation: str


class TranslationMemoryPayload(Identified, total=False):
    include_translated: bool
    # The selected generation profile; model translations count as donors only with it.
    profile: dict[str, Any] | None
    # Key Ren'Py statements by kind and speaker instead of their block context.
    statement_keys: bool
    token: str
    user_action: bool


class LocalReviewPayload(Identified, total=False):
    # The selected model settings; the server must already be running.
    profile: dict[str, Any]
    # The current review filters; units optionally narrows them to explicit records.
    filters: dict[str, Any]
    units: list[str] | None
    token: str
    user_action: bool
    parallel_requests: int
    # "all": the whole eligible scope in internal chunks.
    scope: str | None
    # Number of frozen records the run must cover.
    scope_count: int


class ApproveAllPayload(Identified, total=False):
    token: str
    user_action: bool
    confirmation: str


class SelectionPayload(Identified, total=False):
    records: Required[list[dict[str, Any]]]
    user_action: bool
    reviewed: bool


class ReadinessPayload(Identified, total=False):
    profile: Required[dict[str, Any]]


class PilotProfilePayload(Identified, total=False):
    job_id: Required[str]
    user_action: bool


class LanguagePayload(Identified, total=False):
    language: Required[str]


class RecordsPayload(Identified, total=False):
    records: Required[list[dict[str, Any]]]


class ImportPayload(TypedDict):
    path: str


class JobPayload(TypedDict, total=False):
    profile: dict[str, Any]
    kind: str
    units: list[str]
    retranslate: bool
    approved_candidates: bool
    records: list[dict[str, Any]]
    project_id: str
    # Bulk only: send one record per memory key (the plan of bulk_job_preview).
    memory_representatives: bool
    plan_token: str


class RunPayload(TypedDict, total=False):
    job_id: Required[str]
    model_selection: dict[str, Any]
    parallel_requests: int


class JobIdPayload(TypedDict):
    job_id: str


class CancelPayload(TypedDict, total=False):
    job_id: NotRequired[str]
