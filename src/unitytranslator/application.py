"""Project session shared by the UI and CLI; business rules stay outside widgets."""

import asyncio
import json
import sqlite3
import threading
from collections.abc import Callable, Mapping
from dataclasses import asdict, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from uuid import uuid4

from unitytranslator.commands import (
    FAMILY_FALLBACKS,
    ApproveAllPayload,
    ApprovePayload,
    CancelPayload,
    CandidatePayload,
    ControlMarkerPayload,
    DeploymentPayload,
    DraftPayload,
    EditPayload,
    EnginePayload,
    ExtractPayload,
    Guard,
    Identified,
    IdleScope,
    ImportPayload,
    JobIdPayload,
    JobPayload,
    LanguagePayload,
    LocalReviewPayload,
    MatchingReviewPayload,
    ModelPayload,
    OpenPayload,
    PagePayload,
    PilotProfilePayload,
    PolicyPayload,
    PolicyTemplatePayload,
    PresentationTagPayload,
    ReadinessPayload,
    RecordsPayload,
    RunPayload,
    SelectionPayload,
    TranslationMemoryPayload,
    UnitPayload,
    command,
    registry,
)
from unitytranslator.diagnostics import Diagnostic
from unitytranslator.discovery import (
    SourceChangesUnconfirmed,
    probe_source,
    save_report,
    scan,
    validate_source_selection,
)
from unitytranslator.domain import GenerationProfile, OperationCancelled, default_profile
from unitytranslator.editor_drafts import EditorDraftStore
from unitytranslator.filesystem import ProjectPaths
from unitytranslator.game_process import inspect_game_processes
from unitytranslator.installation import InstallationSession
from unitytranslator.jobs import JobStore, TranslationJobService
from unitytranslator.local_review import LocalReviewRun, check_server, reviewer_profile
from unitytranslator.local_review import attach as attach_local_reviews
from unitytranslator.local_review import selection as local_review_selection
from unitytranslator.pilot import select_pilot
from unitytranslator.policy import GlossaryRule, PolicyStore
from unitytranslator.portable import PortableService
from unitytranslator.providers import LocalProvider, local_endpoint
from unitytranslator.reader_adapters import deployment_adapter_for, result_from_report
from unitytranslator.renpy_format import RENPY_FORMATS
from unitytranslator.reports import job_report, save_current_quality_audit, save_job_report
from unitytranslator.repository import (
    REVIEW_FILTER_DEFAULTS,
    REVIEW_PAGE_SIZE,
    ProjectRepository,
    now,
    review_filters,
)
from unitytranslator.review_selection import (
    all_approval_preview,
    apply_matching_review,
    approve_all,
    approve_selection,
    matching_review_preview,
)
from unitytranslator.runtime_export import export_selected_runtime
from unitytranslator.shareable import export_shareable_patch
from unitytranslator.translation_memory import apply as apply_translation_memory
from unitytranslator.translation_memory import preview as translation_memory_preview
from unitytranslator.translation_memory import representative_plan

if TYPE_CHECKING:
    from unitytranslator.review_context_cache import StoryOrder

DEPLOYMENT_IDENTITY = "Installation request project identity does not match."
DEPLOYMENT_IDLE = FAMILY_FALLBACKS["deployment_"][0].idle
MODEL_IDLE: tuple[IdleScope, str] = (
    "job", "A second model request cannot start while a generation job is running."
)
MATCHING_IDENTITY = "Bulk review project identity does not match."
MATCHING_IDLE: tuple[IdleScope, str] = (
    "work", "Wait for extraction or translation to finish before bulk review."
)
APPROVE_ALL_IDENTITY = "Approve-all request project identity does not match."
MEMORY_IDENTITY = "Translation memory request project identity does not match."
MEMORY_IDLE: tuple[IdleScope, str] = (
    "work", "Wait for extraction or translation to finish before reusing translation memory."
)
BULK_PLAN_IDENTITY = "Bulk job request project identity does not match."
BULK_PLAN_IDLE: tuple[IdleScope, str] = (
    "work", "Translation cannot start before extraction finishes."
)
BULK_PLAN_CHANGED = "Pending records changed after the bulk job preview. Start the bulk job again."
LOCAL_REVIEW_IDENTITY = "Local review request project identity does not match."
LOCAL_REVIEW_IDLE: tuple[IdleScope, str] = (
    "work", "Wait for extraction or translation to finish before the local review."
)
LOCAL_REVIEW_BUSY = "Wait for the local review to finish or cancel it first."
# A whole-scope review can run for hours; Pause frees the server for other work.
LOCAL_REVIEW_SCOPE_BUSY = "Wait for the local review to finish, or pause or cancel it first."
LOCAL_REVIEW_PROJECT_CHANGED = (
    "The open project changed during the local review check. Open the local review again."
)
EXPORT_STATE = "Project changed or extraction is active; retry when it finishes."
PAGE_PROJECT_CHANGED = "The project changed while the page was loading."
CONTROL_MARKERS_IDLE: tuple[IdleScope, str] = (
    "work", "Wait for extraction or translation to finish before changing control markers."
)
CONTROL_MARKER_DETECT_IDLE: tuple[IdleScope, str] = (
    "extraction", "Wait for extraction to finish before detecting control markers."
)
PRESENTATION_TAGS_IDLE: tuple[IdleScope, str] = (
    "work", "Wait for extraction or translation to finish before changing presentation tags."
)
PRESENTATION_TAG_DETECT_IDLE: tuple[IdleScope, str] = (
    "extraction", "Wait for extraction to finish before finding presentation tags."
)
POLICY_TEMPLATE_IDENTITY = "Policy template request project identity does not match."
POLICY_TEMPLATE_EXPIRED = "Policy template preview expired. Open it again."
IMPORT_IDLE: tuple[IdleScope, str] = (
    "work", "Stop the running extraction or translation job before importing."
)


class ApplicationSession:
    def __init__(self, progress: Callable[[dict[str, Any]], None] | None = None):
        self.repository: ProjectRepository | None = None
        self.jobs: TranslationJobService | None = None
        self.progress = progress
        self.extracting = False
        self.extraction_cancelled = threading.Event()
        self.extraction_task: asyncio.Task[Any] | None = None
        self.connection_test: asyncio.Task[dict[str, Any]] | None = None
        self.preparing = threading.Event()
        self.preparation_cancelled = threading.Event()
        self.shutdown_requested = threading.Event()
        self.installation: InstallationSession | None = None
        self.all_approval: dict[str, Any] | None = None
        self.matching_review: dict[str, Any] | None = None
        self.translation_memory: dict[str, Any] | None = None
        # The repeated-record plan last shown before a bulk job; one creation consumes it.
        self.bulk_plan: dict[str, Any] | None = None
        # The pending local review preview, and the run with its task while one is active.
        self.local_review_plan: dict[str, Any] | None = None
        self.local_review: LocalReviewRun | None = None
        self.local_review_task: asyncio.Task[Any] | None = None
        # The pending policy template apply or restore preview.
        self.policy_template: dict[str, Any] | None = None

    @property
    def repo(self) -> ProjectRepository:
        if self.repository is None:
            raise ValueError("Open a project first.")
        return self.repository

    def current_project_id(self) -> str | None:
        """The open project's identity, recorded with failures; never raises."""
        repository = self.repository
        return None if repository is None else str(repository.project_id)

    async def close(self) -> None:
        self.extraction_cancelled.set()
        await self.stop_connection_test()
        if self.local_review is not None:
            # Completed reviews are already committed; the rest is abandoned.
            self.local_review.cancel()
            task = self.local_review_task
            if task is not None and task != asyncio.current_task():
                await asyncio.gather(task, return_exceptions=True)
        if self.extraction_task is not None and self.extraction_task != asyncio.current_task():
            await asyncio.gather(self.extraction_task, return_exceptions=True)
        if self.jobs is not None and self.jobs.active_job is not None:
            task = self.jobs.task
            # Closing or switching projects pauses the job; only the Cancel action cancels.
            self.jobs.suspend()
            if task is not None and task != asyncio.current_task():
                await asyncio.gather(task, return_exceptions=True)
        while (repository := self.repository) is not None:
            # Story page builds stop and are awaited before the repository closes. Another
            # close or open may run during the await: only the awaited repository is closed,
            # and a repository opened meanwhile is shut down the same way.
            await repository.review_context.shutdown()
            if self.repository is repository:
                repository.close()
                self.repository = None
        self.jobs = None
        self.installation = None
        self.all_approval = None
        self.matching_review = None
        self.translation_memory = None
        self.bulk_plan = None
        self.local_review_plan = None
        self.policy_template = None

    def operation_cancelled(self) -> bool:
        return self.shutdown_requested.is_set() or self.preparation_cancelled.is_set()

    def request_preparation_cancel(self) -> bool:
        """Called by the UI thread without waiting behind synchronous preparation."""
        if not self.preparing.is_set():
            return False
        self.preparation_cancelled.set()
        return True

    def reserve_preparation(self) -> None:
        """Reserve before queuing so an immediate UI cancellation cannot hit an old job."""
        self.preparation_cancelled.clear()
        self.preparing.set()

    def request_shutdown(self) -> None:
        """Only thread-safe events here; SQLite remains on the backend thread."""
        self.shutdown_requested.set()
        self.preparation_cancelled.set()
        self.extraction_cancelled.set()

    def check_local_review_idle(self) -> None:
        """Refuse model work while a local review runs; a paused review holds nothing."""
        if self.local_review is not None:
            if self.local_review.scope:
                raise ValueError(LOCAL_REVIEW_SCOPE_BUSY)
            raise ValueError(LOCAL_REVIEW_BUSY)

    def prepare_job(self, command: str, data: dict[str, Any]) -> dict[str, Any]:
        repo = self.repo
        if not self.preparing.is_set():
            self.reserve_preparation()
        repo.db.set_progress_handler(lambda: int(self.operation_cancelled()), 10000)
        try:
            self.check_local_review_idle()
            if self.extracting or self.jobs is None or self.jobs.active_job is not None:
                raise ValueError("Translation cannot start before extraction finishes.")
            repo.check_cancelled()
            policy = PolicyStore(repo)
            profile = GenerationProfile(
                **data["profile"],
                glossary_version=policy.active_version("glossary"),
                style_version=policy.active_version("style"),
            )
            if self.progress:
                self.progress({"kind": "preparation", "stage": "sample"})
            if command == "create_page_job":
                if data.get("project_id") != repo.project_id:
                    raise ValueError("The page selection belongs to a different project.")
                identifier = JobStore(repo).create_review_job(data["records"], profile)
                return {"job_id": identifier, "count": len(data["records"]),
                        "profile": profile.to_dict()}
            if command == "create_affected_job":
                data = {
                    **data, "kind": "prototype", "retranslate": True,
                    "approved_candidates": True,
                    "units": [row["unit_id"] for row in policy.impacted()][:10],
                }
            units = (
                select_pilot(repo) if data["kind"] == "pilot"
                else JobStore(repo).bulk_units() if data["kind"] == "bulk"
                else data["units"]
            )
            if not units and data["kind"] in ("prototype", "pilot", "bulk"):
                return {"job_id": None, "count": 0, "reason": "no_eligible_records"}
            deferred = None
            if data.get("memory_representatives") is True:
                # Only the plan the user saw: the same pending records and memory keys.
                shown, self.bulk_plan = self.bulk_plan, None
                if data["kind"] != "bulk" or shown is None or (
                    shown["project_id"] != repo.project_id
                    or shown["token"] != data.get("plan_token")
                ):
                    raise ValueError(BULK_PLAN_CHANGED)
                plan = representative_plan(repo, units)
                if plan["token"] != shown["token"]:
                    raise ValueError(BULK_PLAN_CHANGED)
                units = plan["units"]
                deferred = plan["deferred"] or None
            if self.progress:
                self.progress({"kind": "preparation", "stage": "context"})
            identifier = JobStore(repo).create(
                units, profile, data["kind"], retranslate=data.get("retranslate", False),
                approved_candidates=data.get("approved_candidates", False),
                memory_deferred=deferred,
            )
            return {"job_id": identifier, "count": len(units), "profile": profile.to_dict()}
        except (OperationCancelled, sqlite3.OperationalError):
            if not self.operation_cancelled():
                raise
            return {"job_id": None, "count": 0, "reason": "preparation_cancelled"}
        finally:
            repo.db.set_progress_handler(None, 0)
            self.preparing.clear()
            self.preparation_cancelled.clear()

    async def dispatch(self, command: str, data: dict[str, Any]) -> Any:
        if self.shutdown_requested.is_set():
            raise OperationCancelled("The application is closing.")
        spec = COMMANDS.get(command)
        if spec is None:
            for prefix, (guard, message) in FAMILY_FALLBACKS.items():
                if command.startswith(prefix):
                    self.check_guard(guard, data)
                    raise ValueError(message)
            raise ValueError("Unknown application action.")
        self.check_guard(spec.guard, data)
        return await spec.handler(self, data)

    def busy(self, scope: IdleScope) -> bool:
        # A running local review uses the model server and reads current revisions.
        job = (
            self.jobs is not None and self.jobs.active_job is not None
        ) or self.local_review is not None
        return {"work": self.extracting or job, "extraction": self.extracting, "job": job}[scope]

    def check_guard(self, guard: Guard, data: Mapping[str, Any]) -> None:
        if guard.project:
            self.repo  # noqa: B018 - raises "Open a project first." without a project
        if guard.identity is not None and (
            data.get("project_id") != self.repo.project_id
            or (guard.installation and self.installation is None)
        ):
            raise ValueError(guard.identity)
        if guard.idle is not None and self.busy(guard.idle[0]):
            raise ValueError(guard.idle[1])

    @command("cancel_preparation", project=False)
    async def command_cancel_preparation(self, data: Mapping[str, Any]) -> bool:
        return True

    @command("cancel_extract", project=False)
    async def command_cancel_extract(self, data: Mapping[str, Any]) -> dict[str, bool]:
        self.extraction_cancelled.set()
        return {"cancel_requested": True}

    @command("open", project=False,
             idle=("extraction", "Extraction is running; wait for it to finish."))
    async def command_open_project(self, data: OpenPayload) -> dict[str, Any]:
        paths = (
            ProjectRepository.existing_paths(Path(data["project"]))
            if data.get("existing_only") is True
            else ProjectPaths(Path(data["game"]), Path(data["project"]))
        )
        if self.repository is None or self.repository.paths.project != paths.project:
            # Keep the current session and drafts if opening a replacement project fails.
            replacement = ProjectRepository(
                paths, data.get("source_language", "en"), data.get("target_language", "tr")
            )
            try:
                await self.close()
            except BaseException:
                replacement.close()
                raise
            self.repository = replacement
            self.preparation_cancelled.clear()
            self.repository.operation_cancelled = self.operation_cancelled
            self.jobs = TranslationJobService(self.repository)
        elif self.repository.paths.game != paths.game:
            raise ValueError("The project's linked game folder does not match.")
        if self.installation is None:
            self.installation = InstallationSession(self.repo)
        return {
            **self.repo.manifest(),
            "game_path": str(self.repo.paths.game),
            "project_path": str(self.repo.paths.project),
            "last_profile": self.last_profile(),
        }

    def last_profile(self) -> dict[str, Any] | None:
        """The generation profile of the latest job, which the Model page shows on open."""
        latest = self.repo.db.execute(
            "SELECT profile_json FROM jobs ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        return json.loads(latest[0]) if latest else None

    def budget_profile(self) -> tuple[GenerationProfile, bool]:
        """The saved generation profile, or the Model page defaults a new job would use."""
        saved = self.last_profile()
        if saved is not None:
            try:
                return GenerationProfile(**saved), True
            except TypeError:
                pass  # A profile this build cannot read: estimate with the defaults.
        return default_profile(), False

    def deployment_session(self) -> InstallationSession:
        if self.installation is None:
            raise ValueError(DEPLOYMENT_IDENTITY)
        return self.installation

    def deployment_result(self, result: dict[str, Any], data: DeploymentPayload) -> dict[str, Any]:
        return {
            **result,
            "project_id": self.repo.project_id,
            "request_token": data.get("request_token"),
        }

    @command("deployment_status", identity=DEPLOYMENT_IDENTITY, installation=True)
    async def command_deployment_status(self, data: DeploymentPayload) -> dict[str, Any]:
        installation = self.deployment_session()
        return self.deployment_result(deployment_adapter_for(installation).probe(), data)

    @command("deployment_prepare", identity=DEPLOYMENT_IDENTITY, idle=DEPLOYMENT_IDLE,
             installation=True)
    async def command_deployment_prepare(self, data: DeploymentPayload) -> dict[str, Any]:
        installation = self.deployment_session()

        def progress(message: str) -> None:
            if self.progress:
                self.progress(
                    {
                        "kind": "deployment",
                        "project_id": self.repo.project_id,
                        "message": message,
                    }
                )

        result = deployment_adapter_for(installation).prepare(
            log_file=data.get("log_file", ""),
            log_reviewed=data.get("log_reviewed", False),
            progress=progress,
        )
        return self.deployment_result(result, data)

    @command("deployment_install", identity=DEPLOYMENT_IDENTITY, idle=DEPLOYMENT_IDLE,
             installation=True)
    async def command_deployment_install(self, data: DeploymentPayload) -> dict[str, Any]:
        result = self.deployment_session().install(
            data["review_id"],
            user_action=data.get("user_action", False),
            experimental_reviewed=data.get("experimental_reviewed", False),
        )
        return self.deployment_result(result, data)

    @command("deployment_remove", identity=DEPLOYMENT_IDENTITY, idle=DEPLOYMENT_IDLE,
             installation=True)
    async def command_deployment_remove(self, data: DeploymentPayload) -> dict[str, Any]:
        result = self.deployment_session().remove(
            data["plan_id"], user_action=data.get("user_action", False)
        )
        return self.deployment_result(result, data)

    @command("backup")
    async def command_backup(self, data: Mapping[str, Any]) -> dict[str, str]:
        folder = "backups/manual-" + uuid4().hex
        destination = self.repo.paths.output(folder + "/project.sqlite3")
        destination.parent.mkdir(parents=True)
        try:
            with sqlite3.connect(destination) as backup:
                self.repo.db.backup(backup)
                if backup.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise ValueError("The backup could not be verified.")
            self.repo.paths.write_json(folder + "/project.json", self.repo.manifest())
        except Exception:
            destination.unlink(missing_ok=True)
            raise
        return {"folder": str(destination.parent), "database": str(destination)}

    def draft_result(self, data: DraftPayload, result: Any) -> dict[str, Any]:
        return {
            "project_id": self.repo.project_id,
            "unit_id": data["unit_id"],
            "draft": result,
            "request_token": data.get("request_token"),
        }

    @command("editor_draft_get", identity="Draft request project identity does not match.")
    async def command_editor_draft_get(self, data: DraftPayload) -> dict[str, Any]:
        drafts = EditorDraftStore(self.repo)
        unit = data["unit_id"]
        return self.draft_result(data, drafts.get(unit))

    @command("editor_draft_put", identity="Draft request project identity does not match.")
    async def command_editor_draft_put(self, data: DraftPayload) -> dict[str, Any]:
        drafts = EditorDraftStore(self.repo)
        unit = data["unit_id"]
        result = drafts.put(
            unit,
            data["source_revision"],
            data["base_version"],
            data["text"],
            data.get("expected_revision", 0),
        )
        return self.draft_result(data, result)

    @command("editor_draft_commit", identity="Draft request project identity does not match.")
    async def command_editor_draft_commit(self, data: DraftPayload) -> dict[str, Any]:
        drafts = EditorDraftStore(self.repo)
        unit = data["unit_id"]
        return self.draft_result(data, drafts.commit(unit, data["expected_revision"]))

    @command("editor_draft_discard", identity="Draft request project identity does not match.")
    async def command_editor_draft_discard(self, data: DraftPayload) -> dict[str, Any]:
        drafts = EditorDraftStore(self.repo)
        unit = data["unit_id"]
        drafts.discard(unit, data["expected_revision"])
        return self.draft_result(data, None)

    @command("page")
    async def command_page(self, data: PagePayload) -> dict[str, Any]:
        raw = cast(Mapping[str, Any], data)
        # The same validated filters as bulk review previews and the local reviewer.
        filters = review_filters(
            {key: raw[key] for key in REVIEW_FILTER_DEFAULTS if key in raw}
        )
        repo = self.repo
        story = data.get("dialogue_context") == "source-window-v1"
        order = None
        if story:
            # The only await: persisted story windows, built off the event loop when missing.
            try:
                order = await repo.review_context.story()
            except OperationCancelled:
                # Only closing the project cancels a story build.
                raise ValueError(PAGE_PROJECT_CHANGED) from None
        if self.repository is not repo:
            raise ValueError(PAGE_PROJECT_CHANGED)
        # The complete ordered listing is cached per review data generation.
        ids = self.review_ids(repo, filters, story, order)
        count = len(ids)
        last_offset = ((max(1, count) - 1) // REVIEW_PAGE_SIZE) * REVIEW_PAGE_SIZE
        offset = min(max(0, int(data.get("offset", 0))), last_offset)
        rows = repo.rows(ids[offset:offset + REVIEW_PAGE_SIZE])
        if story and (order is None or not repo.review_context.preview(order, rows)):
            from unitytranslator.dialogue_context import DialogueContextStore

            DialogueContextStore(repo).preview(rows)
        if any(row["format_rules"] in RENPY_FORMATS for row in rows):
            from unitytranslator.renpy_export import add_review_context

            add_review_context(repo, rows)
        drafts = EditorDraftStore(repo)
        for row in rows:
            row["editor_draft"] = drafts.get(row["unit_id"])
        # Only the current revision's local reviewer codes apply to a row.
        attach_local_reviews(rows, repo, "translation_revision")
        sidebar = repo.review_cache.sidebar()
        return {
            "project_id": repo.project_id,
            "request_token": data.get("request_token"),
            "totals": sidebar["totals"],
            "shareable_available": sidebar["shareable_available"],
            "source_adapters": sidebar["source_adapters"],
            "rows": rows,
            "count": count,
            "offset": offset,
            "categories": sidebar["categories"],
        }

    @staticmethod
    def review_ids(
        repo: ProjectRepository, filters: dict[str, Any], story: bool,
        order: "StoryOrder | None" = None,
    ) -> list[str]:
        """Ordered unit IDs of the review listing (do not modify the result).

        Story order uses the persisted story positions when available; otherwise the
        in-memory dialogue order of the connection (prepared before the cache reads the
        generation, because preparing fills a temp table).
        """
        if not story:
            return repo.review_cache.ids(filters)
        if order is not None:
            return repo.review_cache.ids(
                filters, story_order=order.identity, positions=order.positions,
            )
        from unitytranslator.dialogue_context import DialogueContextStore

        identity = DialogueContextStore(repo).prepare_review_order()
        return repo.review_cache.ids(filters, story_order=identity)

    @command("scan")
    async def command_scan(self, data: EnginePayload) -> dict[str, Any]:
        result = await asyncio.to_thread(
            scan, self.repo.paths, engine=data.get("engine", "auto")
        )
        return {"result": result, "report": str(save_report(self.repo.paths, "scan", result))}

    @command("game_process")
    async def command_game_process(self, data: Mapping[str, Any]) -> dict[str, Any]:
        # The session may change while awaiting; inspect only the captured game.
        identifier, game = self.repo.project_id, self.repo.paths.game
        status = await asyncio.to_thread(inspect_game_processes, game)
        return {
            **asdict(status),
            "project_id": identifier,
            "request_token": data.get("request_token"),
            "observed_at": now(),
        }

    @command("extract", idle=("work", "Another extraction or translation is running."))
    async def command_extract(self, data: ExtractPayload) -> dict[str, Any]:
        project_id = self.repo.project_id
        if ("confirm_source_changes" in data or "cancel_jobs" in data) and (
            data.get("project_id") != project_id
        ):
            raise ValueError("Extraction request project identity does not match.")
        # What a question hands back: the interface repeats it with the user's answer.
        asked = {"project_id": project_id, "request": {
            key: value for key, value in data.items()
            if key in ("source", "engine", "format_rules", "cancel_jobs")
        }}
        detailed = False

        def report_step(step: str, activity: str = "", done: int = 0, total: int = 0) -> None:
            nonlocal detailed
            # Only the original-source Ren'Py reader has a separate second reading.
            detailed = detailed or step == "verify" or bool(activity) and step == "read"
            if self.progress:
                self.progress({
                    "kind": "extraction", "project_id": project_id, "step": step,
                    "activity": activity, "done": done, "total": total, "numbered": detailed,
                })

        self.extracting = True
        self.extraction_cancelled.clear()
        self.extraction_task = asyncio.current_task()
        try:
            # Readers apply the rule the project will hold, so v3 reads custom tags.
            text_rules = self.repo.renpy_text_rules(data.get("format_rules"))
            cancelling: list[str] = []
            if self.repo.renpy_format_rules() not in (None, text_rules):
                # A rule upgrade needs every job finished: ask before the long reading.
                unfinished = JobStore(self.repo).unfinished()
                cancelling = [job["job_id"] for job in unfinished]
                if not set(cancelling) <= set(data.get("cancel_jobs", ())):
                    return {"unfinished_jobs": unfinished, **asked}
            report_step("read")
            report = await asyncio.to_thread(
                probe_source,
                self.repo.paths,
                data["source"],
                source_language=self.repo.source_language,
                cancellation=self.extraction_cancelled.is_set,
                engine=data.get("engine", "auto"),
                text_rules=text_rules,
                progress=report_step,
            )
            report_step("compare")
            output = save_report(self.repo.paths, "extract", report)
            if self.extraction_cancelled.is_set():
                raise ValueError("Extraction cancelled; existing records were preserved.")
            if report["extraction"] != "supported":
                raise Diagnostic(
                    "Extraction is not supported; diagnostic report: {p0}", p0=output
                )
            try:
                validate_source_selection(
                    self.repo, report, confirmed=data.get("confirm_source_changes"),
                )
            except SourceChangesUnconfirmed as exc:
                # Nothing was stored; the interface asks and sends the token back.
                return {"source_changes": exc.changes, "report": str(output), **asked}
            result = result_from_report(
                report, replace_source_set=report.get("complete_source_set") is True
            )
            report_step("save")
            # The agreed jobs end only together with a stored extraction.
            with self.repo.transaction():
                for job_id in cancelling:
                    JobStore(self.repo).cancel(job_id)
                snapshot = self.repo.ingest_reader_result(
                    result, format_rules=data.get("format_rules"),
                    progress=lambda activity, done, total: report_step(
                        "save", activity, done, total
                    ),
                )[0]
            return {
                "snapshot": snapshot,
                "cancelled_jobs": len(cancelling),
                "counts": report["counts"],
                "report": str(output),
                "capabilities": report["capabilities"],
                "coverage": report.get("coverage", []),
            }
        finally:
            self.extracting = False
            self.extraction_task = None

    @command("models", project=False, idle=MODEL_IDLE)
    async def command_models(self, data: ModelPayload) -> list[dict[str, Any]]:
        provider = LocalProvider(
            data["provider"],
            data["address"],
            structured_output=data.get("structured_output", True),
        )
        return await provider.inspect_models()

    # The address is validated before the project, as before the registry.
    @command("connection_test", project=False, idle=MODEL_IDLE)
    async def command_connection_test(self, data: ModelPayload) -> dict[str, Any]:
        """Translate one synthetic text; a cancelled test returns ``{"cancelled": True}``."""
        if self.connection_test is not None:
            raise ValueError("A connection test is already running.")
        provider = LocalProvider(
            data["provider"],
            data["address"],
            structured_output=data.get("structured_output", True),
        )
        test = self.connection_test = asyncio.ensure_future(provider.translate_sample(
            data["model"],
            "<b>Welcome {0}</b>\nYou have 3 points.",
            source_language="en",
            target_language=self.repo.target_language,
            context_tokens=data.get("context_tokens", 8192),
            output_tokens=data.get("output_tokens", 4096),
            temperature=data.get("temperature", 0.2),
            **(
                {"reasoning_effort": data["reasoning_effort"]}
                if data.get("reasoning_effort", "default") != "default"
                else {}
            ),
        ))
        try:
            return await test
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if current is not None and current.cancelling():
                raise  # This command itself was cancelled, not only its test.
            return {"cancelled": True}
        finally:
            self.connection_test = None

    @command("cancel_connection_test", project=False)
    async def command_cancel_connection_test(self, data: Mapping[str, Any]) -> bool:
        return await self.stop_connection_test()

    async def stop_connection_test(self) -> bool:
        """Cancel a running test; closing its connection also ends the server's generation."""
        test = self.connection_test
        if test is None:
            return False
        while not test.done():
            # The network library can swallow a cancellation that meets a new connection.
            test.cancel()
            await asyncio.wait({test}, timeout=0.5)
        return test.cancelled()

    @command("policies")
    async def command_policies(self, data: Mapping[str, Any]) -> dict[str, Any]:
        from unitytranslator.policy_templates import available

        policy = PolicyStore(self.repo)
        origins = policy.template_origins()
        return {
            "glossary": [
                r.model_dump() for r in policy.rules(policy.active_version("glossary"))
            ],
            "styles": policy.styles(policy.active_version("style")),
            "impacted": policy.impacted(),
            "control_markers": {
                "version": self.repo.control_marker_version(),
                "markers": [m.model_dump() for m in self.repo.control_markers()],
            },
            "presentation_tags": {
                "version": self.repo.presentation_tag_version(),
                "tags": list(self.repo.presentation_tags()),
            },
            "templates": [
                {"id": t.id, "version": t.version, "title": t.title}
                for t in available(self.repo.source_language, self.repo.target_language)
            ],
            "template_origin": {
                kind: origins.get(kind) for kind in ("glossary", "style")
            },
        }

    @command("set_policies")
    async def command_set_policies(self, data: PolicyPayload) -> dict[str, Any]:
        policy = PolicyStore(self.repo)
        with self.repo.transaction():
            glossary = policy.set_glossary(
                [GlossaryRule.model_validate(v) for v in data["glossary"]]
            )
            style = policy.set_styles(data["styles"])
        return {"glossary_version": glossary, "style_version": style}

    def policy_template_plan(self, template_id: str) -> dict[str, Any]:
        """The template, its plan against the saved active versions and impact counts."""
        from unitytranslator.policy_templates import (
            load_template,
            matches_pair,
            merged,
            plan_template,
            template_digest,
        )

        repo = self.repo
        template = load_template(template_id)
        if not matches_pair(template, repo.source_language, repo.target_language):
            raise ValueError("This policy template does not match the project's language pair.")
        policy = PolicyStore(repo)
        base_glossary = policy.active_version("glossary")
        base_style = policy.active_version("style")
        rules = policy.rules(base_glossary)
        styles = policy.styles(base_style)
        categories = {
            str(row[0]): int(row[1]) for row in repo.db.execute(
                "SELECT s.category,count(*) FROM text_units u JOIN source_revisions s "
                "ON s.id=u.source_revision WHERE u.active=1 GROUP BY s.category"
            )
        }
        plan = plan_template(template, rules, styles, repo.source_language, categories)
        new_rules, new_styles = merged(plan, rules, styles)
        impacts = policy.impact_counts(
            policy.glossary_impacts(
                GlossaryRule.model_validate(value) for value in plan["added"]
            ),
            policy.style_impacts(styles, new_styles) if new_styles is not None else [],
        )
        return {
            "template": template, "digest": template_digest(template), "plan": plan,
            "base": {"glossary": base_glossary, "style": base_style},
            "rules": new_rules, "styles": new_styles, "impacts": impacts,
        }

    def policy_template_budget(self, computed: dict[str, Any]) -> dict[str, Any]:
        """Request headroom per template style key under the saved generation profile."""
        from unitytranslator.policy_templates import style_budgets

        repo = self.repo
        # The record with the longest context (UTF-8 bytes) of each category: every
        # record sends its own context, so the estimate is the category's worst case.
        # SQLite takes the bare columns from the row of the maximum.
        samples = {
            str(row[0]): (str(row[1]), repo.format_rules(str(row[2])))
            for row in repo.db.execute(
                "SELECT s.category,s.context,u.unit_id,"
                "max(length(CAST(s.context AS BLOB))) "
                "FROM text_units u JOIN source_revisions s ON s.id=u.source_revision "
                "WHERE u.active=1 GROUP BY s.category"
            )
        }
        profile, saved = self.budget_profile()
        styles = PolicyStore(repo).styles(computed["base"]["style"])
        return {
            "profile": {
                "saved": saved, "provider": profile.provider,
                "context_tokens": profile.context_tokens,
                "output_tokens": profile.output_tokens,
                "reasoning_effort": profile.reasoning_effort,
            },
            "styles": style_budgets(
                computed["plan"], styles, profile, samples, repo.source_language,
                repo.target_language,
            ),
        }

    @command("policy_template_preview", identity=POLICY_TEMPLATE_IDENTITY)
    async def command_policy_template_preview(
        self, data: PolicyTemplatePayload,
    ) -> dict[str, Any]:
        """Read-only: what a bundled template would add; nothing is saved."""
        computed = self.policy_template_plan(str(data.get("template", "")))
        template = computed["template"]
        budget = self.policy_template_budget(computed)
        token = uuid4().hex
        self.policy_template = {
            "action": "apply", "project_id": self.repo.project_id, "token": token,
            "template_id": template.id, "digest": computed["digest"],
            "base": computed["base"], "plan": computed["plan"],
        }
        return {
            "project_id": self.repo.project_id, "request_token": data.get("request_token"),
            "token": token, "template": {
                "id": template.id, "version": template.version, "title": template.title,
                "description": template.description, "digest": computed["digest"],
            },
            "plan": computed["plan"], "base": computed["base"],
            "impacts": computed["impacts"], "budget": budget, "job_running": self.busy("job"),
        }

    def pending_policy_template(self, data: PolicyTemplatePayload, action: str) -> dict[str, Any]:
        pending, self.policy_template = self.policy_template, None
        if pending is None or pending["action"] != action or (
            pending["project_id"] != self.repo.project_id
        ) or pending["token"] != data.get("token") or data.get("user_action") is not True:
            raise ValueError(POLICY_TEMPLATE_EXPIRED)
        return pending

    @command("policy_template_apply", identity=POLICY_TEMPLATE_IDENTITY)
    async def command_policy_template_apply(self, data: PolicyTemplatePayload) -> dict[str, Any]:
        """Create new glossary/style versions from the previewed plan in one transaction."""
        from unitytranslator.policy_templates import STYLE_CHANGES

        pending = self.pending_policy_template(data, "apply")
        policy = PolicyStore(self.repo)
        result: dict[str, Any] = {"glossary_version": None, "style_version": None}
        with self.repo.transaction():
            computed = self.policy_template_plan(pending["template_id"])
            if computed["base"] != pending["base"]:
                raise ValueError(
                    "The glossary or style changed after the preview. Open the template "
                    "preview again."
                )
            if computed["plan"] != pending["plan"] or computed["digest"] != pending["digest"]:
                raise ValueError(POLICY_TEMPLATE_EXPIRED)
            if computed["plan"]["limit_exceeded"]:
                raise ValueError("The glossary size limit was exceeded.")
            template = computed["template"]
            origin = {
                "template": template.id, "template_version": template.version,
                "template_digest": computed["digest"], "applied_at": now(),
            }
            plan = computed["plan"]
            events: dict[str, dict[str, Any]] = {}
            if computed["rules"] is not None:
                version = policy.set_glossary(computed["rules"])
                events["glossary"] = {
                    **origin, "result_version": version,
                    "base_version": pending["base"]["glossary"],
                    "added": len(plan["added"]), "conflicts": len(plan["conflicts"]),
                }
                result["glossary_version"] = version
            if computed["styles"] is not None:
                version = policy.set_styles(computed["styles"])
                events["style"] = {
                    **origin, "result_version": version,
                    "base_version": pending["base"]["style"],
                    "added": sum(e["status"] in STYLE_CHANGES for e in plan["styles"]),
                    "conflicts": sum(e["status"] in ("conflict", "precedence_conflict")
                                     for e in plan["styles"]),
                }
                result["style_version"] = version
            if events:
                # After both changes: this apply alone is the one a restore undoes.
                policy.record_template_apply(events)
        return {
            **result, "project_id": self.repo.project_id,
            "request_token": data.get("request_token"), "impacts": computed["impacts"],
            "changed": result["glossary_version"] is not None
            or result["style_version"] is not None,
        }

    def template_restore_versions(self) -> dict[str, str | None]:
        """Pre-apply versions of the kinds the latest restorable template apply changed."""
        origins = PolicyStore(self.repo).template_origins()
        if not origins:
            raise ValueError("No template version to restore.")
        return {kind: origin["base_version"] for kind, origin in origins.items()}

    @command("policy_template_restore_preview", identity=POLICY_TEMPLATE_IDENTITY)
    async def command_policy_template_restore_preview(
        self, data: PolicyTemplatePayload,
    ) -> dict[str, Any]:
        """Read-only: the versions a restore would select and the records it would mark."""
        versions = self.template_restore_versions()
        impacts = PolicyStore(self.repo).restore_impacts(versions)
        token = uuid4().hex
        self.policy_template = {
            "action": "restore", "project_id": self.repo.project_id, "token": token,
            "versions": versions,
        }
        return {
            "project_id": self.repo.project_id, "request_token": data.get("request_token"),
            "token": token, "versions": versions, "impacts": impacts,
            "job_running": self.busy("job"),
        }

    @command("policy_template_restore", identity=POLICY_TEMPLATE_IDENTITY)
    async def command_policy_template_restore(
        self, data: PolicyTemplatePayload,
    ) -> dict[str, Any]:
        """Select the stored pre-template versions again; template versions stay stored."""
        pending = self.pending_policy_template(data, "restore")
        with self.repo.transaction():
            if self.template_restore_versions() != pending["versions"]:
                raise ValueError(POLICY_TEMPLATE_EXPIRED)
            restored = PolicyStore(self.repo).restore_versions(pending["versions"])
        return {
            "project_id": self.repo.project_id, "request_token": data.get("request_token"),
            "versions": restored,
        }

    @command("set_control_markers", idle=CONTROL_MARKERS_IDLE)
    async def command_set_control_markers(self, data: ControlMarkerPayload) -> dict[str, Any]:
        """Save the confirmed fixed control markers; an empty list switches them off."""
        version = PolicyStore(self.repo).set_control_markers(list(data["markers"]))
        return {"control_markers_version": version, "request_token": data.get("request_token")}

    @command("control_marker_candidates", idle=CONTROL_MARKER_DETECT_IDLE)
    async def command_control_marker_candidates(self, data: Mapping[str, Any]) -> dict[str, Any]:
        """Read-only proposals from the verified local source set; nothing is saved."""
        from unitytranslator.control_markers import detect

        return {**detect(self.repo), "request_token": data.get("request_token")}

    @command("set_presentation_tags", idle=PRESENTATION_TAGS_IDLE)
    async def command_set_presentation_tags(
        self, data: PresentationTagPayload,
    ) -> dict[str, Any]:
        """Save the confirmed presentation-only custom tags; an empty list switches them off."""
        version = PolicyStore(self.repo).set_presentation_tags(list(data["tags"]))
        return {"presentation_tags_version": version, "request_token": data.get("request_token")}

    @command("presentation_tag_candidates", idle=PRESENTATION_TAG_DETECT_IDLE)
    async def command_presentation_tag_candidates(
        self, data: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Read-only custom tag counts of the active Ren'Py records; nothing is saved."""
        from unitytranslator.presentation_tags import detect

        return {**detect(self.repo), "request_token": data.get("request_token")}

    @command("edit")
    async def command_edit(self, data: EditPayload) -> Any:
        return self.repo.edit(data["unit_id"], data["version"], data["text"])

    @command("approve")
    async def command_approve(self, data: ApprovePayload) -> bool:
        self.repo.approve(data["unit_id"], data["version"])
        return True

    @command("matching_review_preview", identity=MATCHING_IDENTITY, idle=MATCHING_IDLE)
    async def command_matching_review_preview(self, data: MatchingReviewPayload) -> dict[str, Any]:
        preview = matching_review_preview(
            self.repo, data["action"], data["filters"], data.get("options"),
        )
        token = uuid4().hex
        self.matching_review = {
            "project_id": self.repo.project_id, "token": token, "preview": preview,
        }
        return {key: value for key, value in preview.items()
                if key not in ("records", "policies")} | {
            "project_id": self.repo.project_id, "token": token,
            "request_token": data.get("request_token"),
        }

    @command("matching_review_apply", identity=MATCHING_IDENTITY, idle=MATCHING_IDLE)
    async def command_matching_review_apply(self, data: MatchingReviewPayload) -> dict[str, Any]:
        pending, self.matching_review = self.matching_review, None
        if pending is None or pending["project_id"] != self.repo.project_id or (
            pending["token"] != data.get("token")
        ):
            raise ValueError("Bulk review preview expired. Open it again.")
        return {
            "project_id": self.repo.project_id, "request_token": data.get("request_token"),
            "action": pending["preview"]["action"],
            "changed": apply_matching_review(
                self.repo, pending["preview"], user_action=data.get("user_action", False),
                confirmation=data.get("confirmation"),
            ),
        }

    @command("translation_memory_preview", identity=MEMORY_IDENTITY, idle=MEMORY_IDLE)
    async def command_translation_memory_preview(
        self, data: TranslationMemoryPayload,
    ) -> dict[str, Any]:
        include_translated = data.get("include_translated", False) is True
        profile = data.get("profile")
        preview = translation_memory_preview(
            self.repo, include_translated=include_translated, profile=profile,
            statement_keys=data.get("statement_keys", False) is True,
        )
        self.translation_memory = {"project_id": self.repo.project_id, "preview": preview}
        return {key: value for key, value in preview.items() if key != "actions"} | {
            "project_id": self.repo.project_id, "request_token": data.get("request_token"),
        }

    @command("translation_memory_apply", identity=MEMORY_IDENTITY, idle=MEMORY_IDLE)
    async def command_translation_memory_apply(
        self, data: TranslationMemoryPayload,
    ) -> dict[str, Any]:
        pending, self.translation_memory = self.translation_memory, None
        if pending is None or pending["project_id"] != self.repo.project_id or (
            pending["preview"]["token"] != data.get("token")
        ):
            raise ValueError("Translation memory preview expired. Open it again.")
        return {
            "project_id": self.repo.project_id, "request_token": data.get("request_token"),
            "added": apply_translation_memory(
                self.repo, pending["preview"], user_action=data.get("user_action", False),
            ),
        }

    @command("local_review_preview", identity=LOCAL_REVIEW_IDENTITY, idle=LOCAL_REVIEW_IDLE)
    async def command_local_review_preview(self, data: LocalReviewPayload) -> dict[str, Any]:
        """Count the records in scope and check the already running server and model.

        ``scope`` "all" plans every eligible record of the filters for one run in internal
        slices; without it the plan holds at most one run's worth of records, as before.
        """
        self.local_review_plan = None
        scope = data.get("scope")
        if scope not in (None, "all"):
            # The selection message of local_review.SELECTION_MESSAGE.
            raise ValueError("The local review selection is invalid.")
        reviewer = reviewer_profile(data.get("profile"))
        # The selection belongs to this repository; the server check below yields, and
        # another project may be opened meanwhile.
        repo = self.repo
        project_id = repo.project_id
        plan = local_review_selection(
            repo, reviewer, data.get("filters", {}), data.get("units"),
            whole_scope=scope == "all",
        )
        await check_server(reviewer)
        if self.repository is not repo:
            raise ValueError(LOCAL_REVIEW_PROJECT_CHANGED)
        token = uuid4().hex
        self.local_review_plan = {
            "project_id": project_id, "token": token, "reviewer": reviewer,
            "units": plan["units"],
        }
        if scope == "all":
            self.local_review_plan |= {"scope": "all", "scope_total": len(plan["units"])}
        return {key: value for key, value in plan.items() if key != "units"} | {
            "scope": scope,
            "project_id": project_id, "request_token": data.get("request_token"),
            "token": token, "provider": reviewer["provider"], "address": reviewer["address"],
            "model": reviewer["model"], "prompt_version": reviewer["prompt_version"],
            "filters": data.get("filters", {}), "units": data.get("units"),
        }

    @command("local_review_run", identity=LOCAL_REVIEW_IDENTITY, idle=LOCAL_REVIEW_IDLE)
    async def command_local_review_run(self, data: LocalReviewPayload) -> dict[str, Any]:
        """Run the previewed review; it only adds codes and keeps completed ones on cancel."""
        pending, self.local_review_plan = self.local_review_plan, None
        if data.get("user_action") is not True:
            raise ValueError("The local review requires an explicit user action.")
        if pending is None or pending["project_id"] != self.repo.project_id or (
            pending["token"] != data.get("token")
        ):
            raise ValueError("Local review preview expired. Open it again.")
        # The confirmed scope is bound: a selection plan cannot run as a whole scope, and a
        # whole-scope plan runs only with the record count the user confirmed.
        count = data.get("scope_count")
        if data.get("scope") != pending.get("scope") or (
            pending.get("scope") == "all"
            and (type(count) is not int or count != len(pending["units"]))
        ):
            raise ValueError("Local review preview expired. Open it again.")
        review = LocalReviewRun(
            self.repo, pending, parallel_requests=data.get("parallel_requests", 1),
        )
        # The run holds its own copy of the records; a whole scope can be large.
        del pending
        self.local_review, self.local_review_task = review, asyncio.current_task()
        try:
            result = await review.run(self.progress)
        finally:
            self.local_review, self.local_review_task = None, None
        if review.resumable() and self.repository is review.repo:
            remainder = review.remainder()
            # Kept in memory only: Resume runs the untried records with the same reviewer.
            # Closing the project or a new preview drops it; a new preview of the same
            # filters and settings skips every revision already reviewed.
            token = uuid4().hex
            self.local_review_plan = {
                "project_id": review.repo.project_id, "token": token,
                "reviewer": review.reviewer, "units": remainder,
                "scope": "all", "scope_total": review.total,
                "progress": review.progress_state(), "resume": True,
            }
            result |= {"resume_token": token, "resume_count": len(remainder)}
        return {**result, "request_token": data.get("request_token")}

    @command("local_review_pause", project=False)
    async def command_local_review_pause(self, data: Mapping[str, Any]) -> bool:
        """Pause a whole-scope run after its active requests; False when nothing pauses."""
        return self.local_review.pause() if self.local_review is not None else False

    @command("local_review_cancel", project=False)
    async def command_local_review_cancel(self, data: Mapping[str, Any]) -> bool:
        if self.local_review is not None:
            self.local_review.cancel()
        elif self.local_review_plan is not None and self.local_review_plan.get("resume"):
            # Cancelling a paused or stopped review discards its resume plan.
            self.local_review_plan = None
        return True

    @command("approve_all_preview", identity=APPROVE_ALL_IDENTITY)
    async def command_approve_all_preview(self, data: ApproveAllPayload) -> dict[str, Any]:
        preview = all_approval_preview(self.repo)
        token = uuid4().hex
        self.all_approval = {
            "project_id": self.repo.project_id,
            "token": token,
            "preview": preview,
        }
        return {key: value for key, value in preview.items() if key != "records"} | {
            "project_id": self.repo.project_id,
            "token": token,
            "request_token": data.get("request_token"),
        }

    @command("approve_all", identity=APPROVE_ALL_IDENTITY)
    async def command_approve_all(self, data: ApproveAllPayload) -> dict[str, Any]:
        pending, self.all_approval = self.all_approval, None
        if (
            pending is None
            or pending["project_id"] != self.repo.project_id
            or data.get("token") != pending["token"]
        ):
            raise ValueError("The approval preview is invalid; open it again.")
        return {
            "project_id": self.repo.project_id,
            "request_token": data.get("request_token"),
            "approved": approve_all(
                self.repo,
                pending["preview"],
                user_action=data.get("user_action", False),
                confirmation=data.get("confirmation", ""),
            ),
        }

    @command("approve_selection", identity="Group review project identity does not match.")
    async def command_approve_selection(self, data: SelectionPayload) -> dict[str, Any]:
        return {
            "project_id": self.repo.project_id,
            "request_token": data.get("request_token"),
            "approved": approve_selection(
                self.repo,
                data["records"],
                user_action=data.get("user_action", False),
                reviewed=data.get("reviewed", False),
            ),
        }

    @command("bulk_readiness", identity="Pilot query project identity does not match.")
    async def command_bulk_readiness(self, data: ReadinessPayload) -> dict[str, Any]:
        policy = PolicyStore(self.repo)
        profile = GenerationProfile(
            **data["profile"],
            glossary_version=policy.active_version("glossary"),
            style_version=policy.active_version("style"),
        )
        return {
            "project_id": self.repo.project_id,
            "request_token": data.get("request_token"),
            **JobStore(self.repo).bulk_readiness(profile),
        }

    @command("use_pilot_profile",
             identity="Explicitly select pilot settings for the current project.")
    async def command_use_pilot_profile(self, data: PilotProfilePayload) -> dict[str, Any]:
        # The explicit-action check precedes the idle check, as before the registry.
        if data.get("user_action") is not True:
            raise ValueError("Explicitly select pilot settings for the current project.")
        if self.busy("work"):
            raise ValueError("Stop extraction or translation before selecting pilot settings.")
        store = JobStore(self.repo)
        job = store.job(data["job_id"])
        if not job["report_seen"] or store.pilot_review_blocker(job["id"]) is not None:
            raise ValueError("A reviewed representative pilot for current sources is required.")
        profile = GenerationProfile(**json.loads(job["profile_json"]))
        policy = PolicyStore(self.repo)
        profile = replace(
            profile, glossary_version=policy.active_version("glossary"),
            style_version=policy.active_version("style"),
        )
        return {"project_id": self.repo.project_id, "request_token": data.get("request_token"),
                "profile": profile.to_dict()}

    @command("history")
    async def command_history(self, data: UnitPayload) -> dict[str, Any]:
        history = self.repo.history(data["unit_id"])
        attach_local_reviews(history["revisions"], self.repo, "id")
        if self.repo.format_rules(data["unit_id"]) in RENPY_FORMATS:
            from unitytranslator.renpy_export import template_candidate

            history["template_candidate"] = template_candidate(self.repo, data["unit_id"])
        return history

    @command("select_candidate")
    async def command_select_candidate(self, data: CandidatePayload) -> Any:
        return self.repo.select_candidate(
            data["unit_id"],
            data["version"],
            data["revision"],
            replace_approved=data.get("replace_approved", False),
        )

    @command("textasset_export", identity=EXPORT_STATE, idle=("extraction", EXPORT_STATE))
    async def command_textasset_export(self, data: Identified) -> dict[str, Any]:
        from unitytranslator.textasset_export import export_payloads

        return {**export_payloads(self.repo), "project_id": self.repo.project_id}

    @command("renpy_export", identity=EXPORT_STATE, idle=("extraction", EXPORT_STATE))
    async def command_renpy_export(self, data: LanguagePayload) -> dict[str, Any]:
        from unitytranslator.renpy_export import export_native

        return {
            **export_native(self.repo, data["language"]), "project_id": self.repo.project_id
        }

    @command("renpy_package", identity=EXPORT_STATE, idle=("extraction", EXPORT_STATE))
    async def command_renpy_package(self, data: LanguagePayload) -> dict[str, Any]:
        from unitytranslator.renpy_package import export_install_package

        project_id = self.repo.project_id

        def progress(stage: str) -> None:
            if self.progress:
                self.progress({"kind": "renpy_package", "project_id": project_id,
                               "stage": stage})

        return {
            **export_install_package(self.repo, data["language"], progress),
            "project_id": project_id,
        }

    @command("renpy_package_route", identity=EXPORT_STATE, idle=("extraction", EXPORT_STATE))
    async def command_renpy_package_route(self, data: LanguagePayload) -> dict[str, Any]:
        """Read-only: the package format, runtime family and evidence status, or a reason."""
        from unitytranslator.renpy_package import install_route

        result: dict[str, Any] = {"project_id": self.repo.project_id,
                                  "language": data["language"]}
        try:
            route = install_route(self.repo, data["language"])
        except (ValueError, OSError) as exc:
            return {**result, "available": False, "reason": str(exc)}
        return {**result, "available": True, **{key: route.get(key) for key in (
            "format", "family", "evidence_status", "installation_route", "approvals",
            "version_evidence",
        )}}

    @command("font_coverage", identity=EXPORT_STATE, idle=("extraction", EXPORT_STATE))
    async def command_font_coverage(self, data: Identified) -> dict[str, Any]:
        """Read-only font evidence; the full report goes to the project's snapshots folder."""
        from unitytranslator.discovery import save_report
        from unitytranslator.font_coverage import check, summary

        report = check(self.repo)
        path = save_report(self.repo.paths, "font-coverage", report)
        return {**summary(report), "report": str(path), "project_id": self.repo.project_id,
                "request_token": data.get("request_token")}

    @command("export")
    async def command_export(self, data: Mapping[str, Any]) -> str:
        return str(PortableService(self.repo).export())

    @command("runtime_export", identity="Trial request project identity does not match.")
    async def command_runtime_export(self, data: RecordsPayload) -> dict[str, Any]:
        return {
            **export_selected_runtime(self.repo, data["records"]),
            "project_id": self.repo.project_id,
            "request_token": data.get("request_token"),
        }

    def import_archive(self, command: str, data: ImportPayload) -> Any:
        service = PortableService(self.repo)
        value = service.read(Path(data["path"]))
        if command == "import_restore":
            return service.restore(value)
        return service.preview(value) if command == "import_preview" else service.apply(value)

    @command("import_preview", idle=IMPORT_IDLE)
    async def command_import_preview(self, data: ImportPayload) -> Any:
        return self.import_archive("import_preview", data)

    @command("import_apply", idle=IMPORT_IDLE)
    async def command_import_apply(self, data: ImportPayload) -> Any:
        return self.import_archive("import_apply", data)

    @command("import_restore", idle=IMPORT_IDLE)
    async def command_import_restore(self, data: ImportPayload) -> Any:
        return self.import_archive("import_restore", data)

    @command("bulk_job_preview", identity=BULK_PLAN_IDENTITY, idle=BULK_PLAN_IDLE)
    async def command_bulk_job_preview(self, data: Identified) -> dict[str, Any]:
        """Count the pending records a bulk job would send and those that repeat a key."""
        self.bulk_plan = None
        repo = self.repo
        plan = representative_plan(repo, JobStore(repo).bulk_units())
        self.bulk_plan = {"project_id": repo.project_id, "token": plan["token"]}
        return {key: value for key, value in plan.items() if key != "units"} | {
            "project_id": repo.project_id, "request_token": data.get("request_token"),
        }

    @command("create_job")
    async def command_create_job(self, data: JobPayload) -> dict[str, Any]:
        return self.prepare_job("create_job", dict(data))

    @command("create_affected_job")
    async def command_create_affected_job(self, data: JobPayload) -> dict[str, Any]:
        return self.prepare_job("create_affected_job", dict(data))

    @command("create_page_job")
    async def command_create_page_job(self, data: JobPayload) -> dict[str, Any]:
        return self.prepare_job("create_page_job", dict(data))

    @command("run_job", project=False)
    async def command_run_job(self, data: RunPayload) -> dict[str, Any]:
        if self.jobs is None or self.extracting:
            raise ValueError("The project or extraction state does not allow translation.")
        self.check_local_review_idle()
        if "model_selection" in data:
            selected = data["model_selection"]
            saved = json.loads(JobStore(self.repo).job(data["job_id"])["profile_json"])
            if (
                selected["provider"] != saved["provider"]
                or local_endpoint(selected["address"]) != local_endpoint(saved["address"])
                or selected["model"] != saved["model"]
            ):
                raise ValueError(
                    "The selected provider, server or model differs from this job's saved "
                    "settings. Restore the job's model settings to resume, or start a new "
                    "pilot with the selected model."
                )
        return await self.jobs.run(
            data["job_id"], self.progress, parallel_requests=data.get("parallel_requests", 1)
        )

    @command("pause", project=False)
    async def command_pause(self, data: Mapping[str, Any]) -> bool:
        if self.jobs is not None:
            self.jobs.pause()
        return True

    @command("cancel", project=False)
    async def command_cancel(self, data: CancelPayload) -> bool:
        selected = data.get("job_id")
        if self.jobs is not None and self.jobs.active_job is not None:
            if selected is not None and selected != self.jobs.active_job:
                raise ValueError("The cancellation selection does not match the running job.")
            self.jobs.cancel()
        elif selected is not None:
            JobStore(self.repo).cancel(selected)
        return True

    @command("jobs")
    async def command_job_list(self, data: Mapping[str, Any]) -> list[dict[str, Any]]:
        return [
            JobStore(self.repo).progress(row[0])
            for row in self.repo.db.execute(
                "SELECT id FROM jobs ORDER BY created_at DESC LIMIT 50"
            )
        ]

    @command("job_report")
    async def command_job_report(self, data: JobIdPayload) -> dict[str, Any]:
        report = job_report(self.repo, data["job_id"])
        path = str(save_job_report(self.repo, data["job_id"]))
        return {
            "report": {**report, "records": report["records"][:REVIEW_PAGE_SIZE]}, "path": path,
        }

    @command("quality_audit")
    async def command_quality_audit(self, data: Mapping[str, Any]) -> Any:
        return save_current_quality_audit(self.repo)

    @command("shareable_export", identity="Distribution request project identity does not match.")
    async def command_shareable_export(self, data: Identified) -> dict[str, Any]:
        return {
            **export_shareable_patch(self.repo),
            "project_id": self.repo.project_id,
            "request_token": data.get("request_token"),
        }

    @command("pilot_seen")
    async def command_pilot_seen(self, data: JobIdPayload) -> bool:
        JobStore(self.repo).acknowledge_pilot(data["job_id"])
        return True


COMMANDS = registry(ApplicationSession)
