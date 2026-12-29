"""Optional local reviewer pass against a fake OpenAI-compatible server on 127.0.0.1.

No real model server is contacted: every test starts its own synthetic server on a free
local port, or uses a port with no listener.
"""

import asyncio
import json
import socket
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_renpy_scripts import fixture
from test_repository import draft

from unitytranslator import local_review
from unitytranslator.application import (
    LOCAL_REVIEW_BUSY,
    LOCAL_REVIEW_IDLE,
    LOCAL_REVIEW_PROJECT_CHANGED,
    LOCAL_REVIEW_SCOPE_BUSY,
    ApplicationSession,
)
from unitytranslator.diagnostics import Diagnostic, english_catalog
from unitytranslator.discovery import extract_to_project
from unitytranslator.domain import GenerationProfile
from unitytranslator.jobs import JobStore, TranslationJobService
from unitytranslator.local_review import (
    MAX_RUN_RECORDS,
    MODEL_MISSING_MESSAGE,
    RESPONSE_MESSAGE,
    STOP_MODEL_MISSING,
    STOP_OUT_OF_MEMORY,
    STOP_SERVER,
    STOP_UNAUTHORIZED,
    STOP_UNREACHABLE,
    STOP_UNSUPPORTED,
    UNREACHABLE_MESSAGE,
    LocalReviewRun,
    parse_verdict,
)
from unitytranslator.policy import GlossaryRule, PolicyStore
from unitytranslator.providers import ProviderError
from unitytranslator.reports import job_report, save_current_quality_audit, save_review_html
from unitytranslator.repository import ProjectRepository

Reply = Callable[[dict[str, Any], dict[str, Any]], Awaitable[tuple[int, Any]]]


def completion(content: Any, **choice: Any) -> dict[str, Any]:
    return {"choices": [{"message": {"content": content}, **choice}]}


def verdict(request: dict[str, Any], issues: list[str], note: str = "") -> dict[str, Any]:
    return completion(json.dumps({"id": request["id"], "issues": issues, "note": note}))


async def by_source(payload: dict[str, Any], request: dict[str, Any]) -> tuple[int, Any]:
    """Flags 'Start' for meaning and tone; everything else is fine."""
    if request["source"] == "Start":
        return 200, verdict(request, ["tone_review", "meaning_review"], "Verb differs.")
    return 200, verdict(request, [])


class FakeServer:
    """A minimal HTTP/1.1 server with /v1/models and /v1/chat/completions routes."""

    def __init__(self, reply: Reply = by_source, models: tuple[str, ...] = ("synthetic",)):
        self.reply = reply
        self.models = models
        self.reviews: list[dict[str, Any]] = []
        self.translations = 0
        self.listener: asyncio.Server | None = None
        self.port = 0
        self.handlers: set[asyncio.Task[Any]] = set()
        # When set, /v1/models answers only after the gate opens: a slow server check.
        self.models_gate: asyncio.Event | None = None
        self.model_requests = 0

    async def serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        assert task is not None
        self.handlers.add(task)
        try:
            while True:
                try:
                    head = await reader.readuntil(b"\r\n\r\n")
                except (asyncio.IncompleteReadError, ConnectionError):
                    return
                lines = head.decode("latin-1").split("\r\n")
                method, path, _ = lines[0].split(" ", 2)
                headers = {
                    k.strip().casefold(): v.strip()
                    for k, v in (line.split(":", 1) for line in lines[1:] if ":" in line)
                }
                body = await reader.readexactly(int(headers.get("content-length", "0")))
                status: int
                value: Any
                if method == "GET" and path == "/v1/models":
                    self.model_requests += 1
                    if self.models_gate is not None:
                        await self.models_gate.wait()
                    status, value = 200, {"data": [{"id": model} for model in self.models]}
                elif method == "POST" and path == "/v1/chat/completions":
                    payload = json.loads(body)
                    request = json.loads(payload["messages"][1]["content"])
                    if "translation" in request:
                        self.reviews.append(payload)
                        status, value = await self.reply(payload, request)
                    else:
                        self.translations += 1
                        raw = json.dumps({"translations": [{"id": request["id"], "text": "Ç"}]})
                        status, value = 200, completion(raw)
                else:
                    status, value = 404, {}
                data = value if isinstance(value, bytes) else json.dumps(value).encode()
                writer.write(
                    f"HTTP/1.1 {status} X\r\nContent-Type: application/json\r\n"
                    f"Content-Length: {len(data)}\r\n\r\n".encode() + data
                )
                await writer.drain()
        except (ConnectionError, asyncio.CancelledError):
            return
        finally:
            writer.close()

    async def __aenter__(self) -> "FakeServer":
        self.listener = await asyncio.start_server(self.serve, "127.0.0.1", 0)
        self.port = self.listener.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *args: object) -> None:
        assert self.listener is not None
        self.listener.close()
        # Handlers still waiting on a reply would keep wait_closed() from returning.
        for task in self.handlers:
            task.cancel()
        await asyncio.gather(*self.handlers, return_exceptions=True)
        await self.listener.wait_closed()


def free_port() -> int:
    """A local port with no listener: connections are refused."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def profile(port: int, **values: Any) -> dict[str, Any]:
    return {
        "provider": "llama-cpp", "address": f"http://127.0.0.1:{port}", "model": "synthetic",
        "context_tokens": 8192, "output_tokens": 512, "temperature": 0.2,
        "structured_output": True, **values,
    }


async def open_session(tmp_path: Path) -> tuple[ApplicationSession, dict[str, Any], list[Any]]:
    events: list[Any] = []
    session = ApplicationSession(events.append)
    game = tmp_path / "game"
    game.mkdir()
    opened = await session.dispatch(
        "open", {"game": str(game), "project": str(tmp_path / "project")},
    )
    repo = session.repo
    repo.ingest(
        [draft("UI/a", "Start"), draft("UI/b", "Options"), draft("UI/c", "Quit"),
         draft("UI/d", "Credits")],
        {},
    )
    repo.edit("UI/a", 0, "Başla")
    repo.edit("UI/b", 0, "Seçenekler")
    repo.edit("UI/c", 0, "Çık")
    repo.approve("UI/c", row(repo, "UI/c")["version"])
    return session, {"project_id": opened["project_id"]}, events


def row(repo: Any, unit_id: str) -> dict[str, Any]:
    return next(item for item in repo.page() if item["unit_id"] == unit_id)


def state(repo: Any) -> dict[str, list[tuple[Any, ...]]]:
    """Everything a local review must never change."""
    return {
        table: [tuple(r) for r in repo.db.execute(f"SELECT * FROM {table} ORDER BY rowid")]
        for table in (
            "text_units", "source_revisions", "translation_revisions", "work_items",
            "editor_drafts", "policy_impacts", "jobs", "job_items",
        )
    }


def stored(repo: Any) -> list[tuple[Any, ...]]:
    return [
        tuple(r) for r in repo.db.execute(
            "SELECT unit_id,translation_revision,issues_json,note FROM local_reviews "
            "ORDER BY unit_id"
        )
    ]


async def review(
    session: ApplicationSession, identity: dict[str, Any], port: int, **extra: Any,
) -> dict[str, Any]:
    preview = await session.dispatch("local_review_preview", {
        **identity, "profile": profile(port, **extra.pop("profile", {})),
        "filters": extra.pop("filters", {}), "units": extra.pop("units", None),
    })
    return await session.dispatch("local_review_run", {
        **identity, "token": preview["token"], "user_action": True, **extra,
    })


def test_valid_codes_are_added_and_shown_without_changing_records(tmp_path: Path) -> None:
    async def main() -> None:
        session, identity, events = await open_session(tmp_path)
        try:
            async with FakeServer() as server:
                before = state(session.repo)
                preview = await session.dispatch("local_review_preview", {
                    **identity, "profile": profile(server.port), "filters": {},
                    "request_token": 3,
                })
                assert preview["request_token"] == 3 and preview["units"] is None
                assert (preview["in_scope"], preview["without_translation"]) == (4, 1)
                assert (preview["eligible"], preview["selected"], preview["remaining"]) == (
                    3, 3, 0,
                )
                assert preview["address"] == f"http://127.0.0.1:{server.port}/v1"
                assert preview["model"] == "synthetic" and preview["prompt_version"] == "review-v2"
                assert server.reviews == []  # The preview sends no review request.
                result = await session.dispatch("local_review_run", {
                    **identity, "token": preview["token"], "user_action": True,
                    "parallel_requests": 2,
                })
                assert result["status"] == "completed" and result["stop"] is None
                assert (result["reviewed"], result["flagged"], result["failed"]) == (3, 1, 0)
                assert result["code_counts"] == {"meaning_review": 1, "tone_review": 1}
                assert events and events[-1]["kind"] == "local_review"
                payload = server.reviews[0]
                assert "tools" not in payload and payload["model"] == "synthetic"
                schema = payload["response_format"]["schema"]
                assert schema["properties"]["issues"]["items"]["enum"] == list(
                    local_review.CODES
                )
                assert schema["additionalProperties"] is False
                # Nothing but the added review rows changed: text, status, approval, issues.
                assert state(session.repo) == before
                current = row(session.repo, "UI/a")
                assert stored(session.repo)[0] == (
                    "UI/a", current["translation_revision"],
                    '["meaning_review","tone_review"]', "Verb differs.",
                )
                assert row(session.repo, "UI/c")["status"] == "approved"
                page = await session.dispatch("page", {})
                rows = {item["unit_id"]: item for item in page["rows"]}
                (shown,) = rows["UI/a"]["local_reviews"]
                assert shown["issues"] == ["meaning_review", "tone_review"]
                assert (shown["model"], shown["prompt_version"]) == ("synthetic", "review-v2")
                assert rows["UI/b"]["local_reviews"][0]["issues"] == []
                assert rows["UI/d"]["local_reviews"] == []
                assert json.loads(rows["UI/a"]["issues_json"]) == json.loads(
                    before["translation_revisions"][0][6]
                )
                history = await session.dispatch("history", {"unit_id": "UI/a"})
                assert history["revisions"][0]["local_reviews"][0]["note"] == "Verb differs."
                # A second run with the same settings finds nothing left to review.
                again = await session.dispatch("local_review_preview", {
                    **identity, "profile": profile(server.port), "filters": {},
                })
                assert (again["already_reviewed"], again["selected"]) == (3, 0)
                # Other settings are another reviewer and may review the same revisions.
                other = await session.dispatch("local_review_preview", {
                    **identity, "profile": profile(server.port, temperature=0.0),
                    "filters": {},
                })
                assert other["selected"] == 3
                audit = save_current_quality_audit(session.repo)
                assert audit["local_review"]["code_counts"] == {
                    "meaning_review": 1, "tone_review": 1,
                }
                assert audit["local_review"]["reviewed_revisions"] == 3
                assert "meaning_review" not in audit["issue_counts"]
        finally:
            await session.close()

    asyncio.run(main())


def test_filters_and_explicit_units_bound_the_scope(tmp_path: Path) -> None:
    async def main() -> None:
        session, identity, _ = await open_session(tmp_path)
        try:
            async with FakeServer() as server:
                approved = await session.dispatch("local_review_preview", {
                    **identity, "profile": profile(server.port),
                    "filters": {"status": "approved"},
                })
                assert (approved["in_scope"], approved["selected"]) == (1, 1)
                assert approved["samples"] == ["UI/c"]
                result = await review(session, identity, server.port, units=["UI/b", "UI/d"])
                assert (result["total"], result["reviewed"]) == (1, 1)
                assert [item[0] for item in stored(session.repo)] == ["UI/b"]
                too_many = [f"UI/{index}" for index in range(MAX_RUN_RECORDS + 1)]
                with pytest.raises(Diagnostic) as error:
                    await session.dispatch("local_review_preview", {
                        **identity, "profile": profile(server.port), "units": too_many,
                    })
                assert error.value.params == {"p0": str(MAX_RUN_RECORDS)}
                for bad in ({"filters": {"unknown": 1}}, {"units": "UI/a"}, {"units": [1]}):
                    with pytest.raises(ValueError, match="selection is invalid"):
                        await session.dispatch("local_review_preview", {
                            **identity, "profile": profile(server.port), **bad,
                        })
        finally:
            await session.close()

    asyncio.run(main())


BAD_REPLIES: list[Any] = [
    completion("not json"),
    completion('{"id": "%(id)s", "issues": ["style_review"], "note": ""}'),
    completion('{"id": "%(id)s", "issues": [], "note": "", "approve": true}'),
    completion('{"id": "other", "issues": [], "note": ""}'),
    completion('{"id": "%(id)s", "id": "%(id)s", "issues": [], "note": ""}'),
    completion('{"id": "%(id)s", "issues": ["tone_review", "tone_review"], "note": ""}'),
    completion('{"id": "%(id)s", "issues": [], "note": "bad\\u202enote"}'),
    completion('{"id": "%(id)s", "issues": [], "note": "%(long)s"}'),
    completion('{"id": "%(id)s", "issues": "meaning_review", "note": ""}'),
    completion('{"id": "%(id)s", "issues": [], "note": NaN}'),
    completion("[]"),
    completion(None),
    {"choices": [{"message": {"content": "", "tool_calls": [{"id": "x"}]}}]},
    completion('{"id": "%(id)s", "issues": [], "note": ""}', finish_reason="length"),
    {"choices": []},
]


@pytest.mark.parametrize("reply", BAD_REPLIES)
def test_invalid_replies_are_rejected_without_writes(tmp_path: Path, reply: Any) -> None:
    async def respond(payload: dict[str, Any], request: dict[str, Any]) -> tuple[int, Any]:
        value = json.loads(json.dumps(reply))
        choices = value.get("choices") or [{}]
        content = choices[0].get("message", {}).get("content")
        if isinstance(content, str):
            choices[0]["message"]["content"] = content % {"id": request["id"], "long": "x" * 301}
        return 200, value

    async def main() -> None:
        session, identity, _ = await open_session(tmp_path)
        try:
            async with FakeServer(respond) as server:
                before = state(session.repo)
                result = await review(session, identity, server.port)
                assert result["status"] == "completed"
                assert (result["reviewed"], result["failed"]) == (0, 3)
                assert set(result["failure_codes"]) <= {
                    "response_schema_error", "unexpected_tool_call", "output_truncated",
                }
                assert stored(session.repo) == [] and state(session.repo) == before
        finally:
            await session.close()

    asyncio.run(main())


def test_parse_verdict_is_strict() -> None:
    assert parse_verdict('{"id": "r", "issues": ["grammar_review"]}', "r") == (
        ["grammar_review"], "",
    )
    assert parse_verdict('{"id": "r", "issues": [], "note": " ok "}', "r") == ([], "ok")
    for raw in (
        '{"id": "r", "issues": ["Meaning_review"]}',
        '{"id": "r", "issues": [null]}',
        '{"id": 1, "issues": []}',
        '{"id": "r"}',
        '{"id": "r", "issues": [], "note": "line\\nbreak"}',
        '{"id": "r", "issues": [], "text": "rewritten"}',
        "x" * (local_review.MAX_REPLY_BYTES + 1),
    ):
        with pytest.raises(ValueError, match="invalid JSON structure"):
            parse_verdict(raw, "r")
    assert RESPONSE_MESSAGE.startswith("The local reviewer response")


def test_unreachable_server_or_missing_model_is_reported_without_writes(tmp_path: Path) -> None:
    async def main() -> None:
        session, identity, _ = await open_session(tmp_path)
        try:
            before = state(session.repo)
            port = free_port()
            with pytest.raises(Diagnostic) as error:
                await session.dispatch("local_review_preview", {
                    **identity, "profile": profile(port), "filters": {},
                })
            assert error.value.template == UNREACHABLE_MESSAGE
            assert error.value.params == {"p0": f"http://127.0.0.1:{port}/v1"}
            assert session.local_review_plan is None
            async with FakeServer(models=("other",)) as server:
                with pytest.raises(Diagnostic) as error:
                    await session.dispatch("local_review_preview", {
                        **identity, "profile": profile(server.port), "filters": {},
                    })
                assert error.value.template == MODEL_MISSING_MESSAGE
            # The server disappears between the preview and the run: the run stops.
            server = FakeServer()
            async with server:
                preview = await session.dispatch("local_review_preview", {
                    **identity, "profile": profile(server.port), "filters": {},
                })
            result = await session.dispatch("local_review_run", {
                **identity, "token": preview["token"], "user_action": True,
            })
            assert result["status"] == "stopped" and result["reviewed"] == 0
            assert result["stop"]["code"] == STOP_UNREACHABLE
            assert result["stop"]["reason"] == "connection"
            assert stored(session.repo) == [] and state(session.repo) == before
            # Only local addresses are accepted.
            with pytest.raises(ValueError, match="only a local model address"):
                await session.dispatch("local_review_preview", {
                    **identity, "profile": {**profile(1), "address": "http://example.com"},
                })
        finally:
            await session.close()

    asyncio.run(main())


def test_server_errors_stop_the_run_and_keep_completed_reviews(tmp_path: Path) -> None:
    calls = 0

    async def respond(payload: dict[str, Any], request: dict[str, Any]) -> tuple[int, Any]:
        nonlocal calls
        calls += 1
        if calls == 1:
            return 200, verdict(request, ["grammar_review"])
        return 500, b"out of memory"

    async def main() -> None:
        session, identity, _ = await open_session(tmp_path)
        try:
            async with FakeServer(respond) as server:
                result = await review(session, identity, server.port)
                assert result["status"] == "stopped" and result["reviewed"] == 1
                # A catalogued template; the raw provider code is diagnostic data only.
                assert result["stop"]["code"] == STOP_OUT_OF_MEMORY
                assert result["stop"]["params"] == {}
                assert result["stop"]["reason"] == "out_of_memory"
                assert "out_of_memory" not in result["stop"]["message"]
                assert len(stored(session.repo)) == 1 and calls == 2
        finally:
            await session.close()

    asyncio.run(main())


def test_cancel_mid_run_keeps_completed_reviews_and_a_rerun_resumes(tmp_path: Path) -> None:
    release = asyncio.Event()

    async def respond(payload: dict[str, Any], request: dict[str, Any]) -> tuple[int, Any]:
        if request["source"] != "Options":
            await release.wait()
        return 200, verdict(request, ["omission_review"])

    async def main() -> None:
        session, identity, _ = await open_session(tmp_path)
        try:
            async with FakeServer(respond) as server:
                preview = await session.dispatch("local_review_preview", {
                    **identity, "profile": profile(server.port), "filters": {},
                })
                task = asyncio.create_task(session.dispatch("local_review_run", {
                    **identity, "token": preview["token"], "user_action": True,
                    "parallel_requests": 3,
                }))
                for _ in range(500):
                    await asyncio.sleep(0.01)
                    if stored(session.repo) and len(server.reviews) == 3:
                        break
                assert [item[0] for item in stored(session.repo)] == ["UI/b"]
                # Busy while running: other model work and a second run are refused.
                with pytest.raises(ValueError, match="before the local review"):
                    await session.dispatch("local_review_preview", {
                        **identity, "profile": profile(server.port),
                    })
                assert await session.dispatch("local_review_cancel", {}) is True
                result = await task
                assert result["status"] == "cancelled" and result["reviewed"] == 1
                release.set()
                assert [item[0] for item in stored(session.repo)] == ["UI/b"]
                assert session.local_review is None
                resumed = await review(session, identity, server.port)
                assert (resumed["total"], resumed["reviewed"]) == (2, 2)
                assert [item[0] for item in stored(session.repo)] == ["UI/a", "UI/b", "UI/c"]
        finally:
            await session.close()

    asyncio.run(main())


def test_closing_the_session_cancels_a_running_review(tmp_path: Path) -> None:
    async def respond(payload: dict[str, Any], request: dict[str, Any]) -> tuple[int, Any]:
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    async def main() -> None:
        session, identity, _ = await open_session(tmp_path)
        async with FakeServer(respond) as server:
            preview = await session.dispatch("local_review_preview", {
                **identity, "profile": profile(server.port), "filters": {},
            })
            task = asyncio.create_task(session.dispatch("local_review_run", {
                **identity, "token": preview["token"], "user_action": True,
            }))
            while not server.reviews:
                await asyncio.sleep(0.01)
            await session.close()
            assert (await task)["status"] == "cancelled"
            assert session.repository is None

    asyncio.run(main())


def test_revision_change_leaves_codes_with_the_old_revision(tmp_path: Path) -> None:
    async def main() -> None:
        session, identity, _ = await open_session(tmp_path)
        try:
            async with FakeServer() as server:
                await review(session, identity, server.port)
                repo = session.repo
                old = row(repo, "UI/a")
                repo.edit("UI/a", old["version"], "Başlat")
                page = {r["unit_id"]: r for r in (await session.dispatch("page", {}))["rows"]}
                assert page["UI/a"]["local_reviews"] == []
                history = await session.dispatch("history", {"unit_id": "UI/a"})
                by_id = {r["id"]: r["local_reviews"] for r in history["revisions"]}
                assert by_id[old["translation_revision"]][0]["issues"] == [
                    "meaning_review", "tone_review",
                ]
                assert by_id[page["UI/a"]["translation_revision"]] == []
                # Codes belong to the revision: selecting it again shows them again.
                await session.dispatch("select_candidate", {
                    "unit_id": "UI/a", "version": page["UI/a"]["version"],
                    "revision": old["translation_revision"],
                })
                page = {r["unit_id"]: r for r in (await session.dispatch("page", {}))["rows"]}
                assert page["UI/a"]["local_reviews"][0]["issues"] == [
                    "meaning_review", "tone_review",
                ]
                # A record edited after the preview is skipped without a request.
                preview = await session.dispatch("local_review_preview", {
                    **identity, "profile": profile(server.port, temperature=1.0),
                    "filters": {},
                })
                current = row(repo, "UI/b")
                repo.edit("UI/b", current["version"], "Ayarlar")
                sent = len(server.reviews)
                result = await session.dispatch("local_review_run", {
                    **identity, "token": preview["token"], "user_action": True,
                })
                assert (result["changed"], result["reviewed"]) == (1, 2)
                assert len(server.reviews) == sent + 2
        finally:
            await session.close()

    asyncio.run(main())


def test_guards_explicit_action_and_busy_state(tmp_path: Path) -> None:
    async def main() -> None:
        session = ApplicationSession()
        with pytest.raises(ValueError, match="Open a project first"):
            await session.dispatch("local_review_preview", {"project_id": "x"})
        await session.close()
        session, identity, _ = await open_session(tmp_path)
        try:
            async with FakeServer() as server:
                with pytest.raises(ValueError, match="Local review request project identity"):
                    await session.dispatch("local_review_preview", {"project_id": "other"})
                session.extracting = True
                with pytest.raises(ValueError, match="before the local review"):
                    await session.dispatch("local_review_run", identity)
                session.extracting = False
                with pytest.raises(ValueError, match="preview expired"):
                    await session.dispatch("local_review_run", {
                        **identity, "token": "x", "user_action": True,
                    })
                with pytest.raises(ValueError, match="Select a local server and model"):
                    await session.dispatch("local_review_preview", identity)
                with pytest.raises(ValueError, match="reasoning option"):
                    await session.dispatch("local_review_preview", {
                        **identity,
                        "profile": profile(server.port, provider="lm-studio",
                                           reasoning_effort="adaptive"),
                    })
                preview = await session.dispatch("local_review_preview", {
                    **identity, "profile": profile(server.port),
                })
                for action in (None, False, "yes", 1):
                    with pytest.raises(ValueError, match="explicit user action"):
                        await session.dispatch("local_review_run", {
                            **identity, "token": preview["token"], "user_action": action,
                        })
                    # A refused run consumed the preview.
                    with pytest.raises(ValueError, match="preview expired"):
                        await session.dispatch("local_review_run", {
                            **identity, "token": preview["token"], "user_action": True,
                        })
                    preview = await session.dispatch("local_review_preview", {
                        **identity, "profile": profile(server.port),
                    })
                assert server.reviews == [] and stored(session.repo) == []
                # While a review runs, translation and other model requests wait for it.
                session.local_review = SimpleNamespace(  # type: ignore[assignment]
                    cancel=lambda: None, scope=False,
                )
                try:
                    job = JobStore(session.repo).create(
                        ["UI/d"], GenerationProfile("llama-cpp", profile(1)["address"], "m", 8192),
                    )
                    with pytest.raises(ValueError, match="local review to finish"):
                        await session.dispatch("run_job", {"job_id": job})
                    with pytest.raises(ValueError, match="local review to finish"):
                        await session.dispatch("create_job", {
                            "profile": profile(1), "kind": "prototype", "units": ["UI/d"],
                        })
                    with pytest.raises(ValueError, match="second model request"):
                        await session.dispatch("models", profile(1))
                    with pytest.raises(ValueError, match="before reusing translation memory"):
                        await session.dispatch("translation_memory_preview", identity)
                finally:
                    session.local_review = None
                assert LOCAL_REVIEW_BUSY.startswith("Wait for the local review")
        finally:
            await session.close()

    asyncio.run(main())


@pytest.mark.parametrize(
    "provider,mode,expected",
    [
        ("llama-cpp", "none", {"reasoning_effort": "none",
                               "chat_template_kwargs": {"enable_thinking": False}}),
        ("lm-studio", "none", {"reasoning_effort": "none"}),
        ("llama-cpp", "adaptive", {"thinking_budget_tokens": 64 + len("Start") + len("Başla")}),
        ("llama-cpp", "default", {}),
    ],
)
def test_reasoning_options_follow_the_profile(
    tmp_path: Path, provider: str, mode: str, expected: dict[str, Any],
) -> None:
    async def main() -> None:
        session, identity, _ = await open_session(tmp_path)
        try:
            async with FakeServer() as server:
                await review(
                    session, identity, server.port, units=["UI/a"],
                    profile={"provider": provider, "reasoning_effort": mode,
                             "structured_output": provider == "lm-studio"},
                )
                (payload,) = server.reviews
                for key in ("reasoning_effort", "chat_template_kwargs", "thinking_budget_tokens"):
                    assert payload.get(key) == expected.get(key), key
                if mode == "adaptive":
                    assert payload["max_tokens"] == 512 + expected["thinking_budget_tokens"]
                if provider == "lm-studio":
                    assert payload["response_format"]["type"] == "json_schema"
                    assert payload["response_format"]["json_schema"]["strict"] is True
                else:
                    assert "response_format" not in payload
                (review_row,) = session.repo.db.execute(
                    "SELECT reviewer_json FROM local_reviews"
                ).fetchall()
                reviewer = json.loads(review_row[0])
                assert (reviewer["provider"], reviewer["reasoning_effort"]) == (provider, mode)
        finally:
            await session.close()

    asyncio.run(main())


def test_job_report_counts_local_codes_apart_from_checks(tmp_path: Path) -> None:
    async def main() -> None:
        session, identity, _ = await open_session(tmp_path)
        try:
            async with FakeServer() as server:
                repo = session.repo
                # A source set is complete: keep the earlier records and add two.
                repo.ingest(
                    [draft("UI/a", "Start"), draft("UI/b", "Options"), draft("UI/c", "Quit"),
                     draft("UI/d", "Credits"), draft("UI/e", "Start"), draft("UI/f", "Help")],
                    {},
                )
                job = JobStore(repo).create(
                    ["UI/e", "UI/f"],
                    GenerationProfile("llama-cpp", profile(server.port)["address"],
                                      "synthetic", 8192),
                )
                await TranslationJobService(repo).run(job)
                assert server.translations == 2
                approved_before = row(repo, "UI/c")["status"]
                await review(session, identity, server.port, units=["UI/e", "UI/f"])
                report = job_report(repo, job)
                assert report["local_review"]["code_counts"] == {
                    "meaning_review": 1, "tone_review": 1,
                }
                assert report["local_review"]["reviewed_revisions"] == 2
                assert report["local_review"]["revisions_with_codes"] == 1
                assert "meaning_review" not in report["issue_counts"]
                records = {item["unit_id"]: item for item in report["records"]}
                assert records["UI/e"]["local_review_issues"] == ["meaning_review", "tone_review"]
                assert records["UI/e"]["review_status"] == "translated"
                assert report["human_approved_records"] == 0
                assert row(repo, "UI/c")["status"] == approved_before
                html = save_review_html(repo, job).read_text(encoding="utf-8")
                assert "Local reviewer: meaning" in html
        finally:
            await session.close()

    asyncio.run(main())


def test_preview_refuses_when_another_project_opens_during_the_server_check(
    tmp_path: Path,
) -> None:
    async def main() -> None:
        session, identity, _ = await open_session(tmp_path)
        other_game = tmp_path / "other-game"
        other_game.mkdir()
        try:
            async with FakeServer() as server:
                server.models_gate = asyncio.Event()
                preview = asyncio.create_task(session.dispatch("local_review_preview", {
                    **identity, "profile": profile(server.port), "filters": {},
                    "request_token": "r1",
                }))
                for _ in range(500):
                    await asyncio.sleep(0.01)
                    if server.model_requests:
                        break
                assert server.model_requests == 1
                # The user opens another project while the slow server check is pending.
                opened = await session.dispatch("open", {
                    "game": str(other_game), "project": str(tmp_path / "other-project"),
                })
                assert opened["project_id"] != identity["project_id"]
                server.models_gate.set()
                with pytest.raises(ValueError, match="open project changed") as raised:
                    await preview
                assert str(raised.value) == LOCAL_REVIEW_PROJECT_CHANGED
                assert session.local_review_plan is None
                # No plan of the first project can be run in the second one.
                with pytest.raises(ValueError, match="preview expired"):
                    await session.dispatch("local_review_run", {
                        "project_id": opened["project_id"], "token": "any",
                        "user_action": True,
                    })
                assert server.reviews == []
                assert session.repo.db.execute(
                    "SELECT count(*) FROM local_reviews"
                ).fetchone()[0] == 0
        finally:
            await session.close()

    asyncio.run(main())


def test_preview_plan_is_bound_to_the_checked_project_and_revisions(tmp_path: Path) -> None:
    async def main() -> None:
        session, identity, _ = await open_session(tmp_path)
        try:
            async with FakeServer() as server:
                preview = await session.dispatch("local_review_preview", {
                    **identity, "profile": profile(server.port), "filters": {},
                })
                plan = session.local_review_plan
                assert plan is not None and plan["token"] == preview["token"]
                assert plan["project_id"] == identity["project_id"] == preview["project_id"]
                assert plan["units"] == [
                    [unit, row(session.repo, unit)["translation_revision"]]
                    for unit in ("UI/a", "UI/b", "UI/c")
                ]
        finally:
            await session.close()

    asyncio.run(main())


@pytest.mark.parametrize(
    ("code", "template"),
    [
        ("out_of_memory", STOP_OUT_OF_MEMORY),
        ("not_found", STOP_MODEL_MISSING),
        ("unauthorized", STOP_UNAUTHORIZED),
        ("unsupported_option", STOP_UNSUPPORTED),
        ("server_unavailable", STOP_UNREACHABLE),
        ("connection", STOP_UNREACHABLE),
        ("some_future_code", STOP_SERVER),
    ],
)
def test_stop_reasons_use_catalogued_templates_without_raw_codes(
    code: str, template: str,
) -> None:
    reviewer = local_review.reviewer_profile(profile(1))
    repo: Any = SimpleNamespace()
    run = LocalReviewRun(repo, {"reviewer": reviewer, "units": []})
    stop = run.stopped(ProviderError(code, "Provider detail."))
    assert stop["code"] == template and stop["reason"] == code
    assert stop["message"] == template.format(**stop["params"])
    # The raw provider code is kept as diagnostic data, never as interface text.
    assert code not in stop["params"].values()
    assert "_" not in stop["message"] and "Provider detail" not in stop["message"]
    assert template in english_catalog()


def test_local_reviewer_labels_and_messages_are_in_every_catalog() -> None:
    """Backend templates shown through the interface catalogs, not scanned by test_i18n."""
    templates = set(local_review.LABELS.values()) | {
        value for name, value in vars(local_review).items()
        if isinstance(value, str) and (name.startswith("STOP_") or name.endswith("_MESSAGE"))
    } | set(local_review.STOP_MESSAGES.values()) | {LOCAL_REVIEW_PROJECT_CHANGED}
    assert len(templates) >= 20
    folder = Path(local_review.__file__).parent / "resources" / "locales"
    for language in ("en", "de", "es", "fr", "pt", "ru", "tr", "zh"):
        catalog = json.loads((folder / f"{language}.json").read_text(encoding="utf-8"))
        assert templates <= catalog.keys(), (language, sorted(templates - catalog.keys()))


def test_quality_audit_lists_records_flagged_only_by_the_local_reviewer(
    tmp_path: Path,
) -> None:
    async def main() -> None:
        session, identity, _ = await open_session(tmp_path)
        try:
            async with FakeServer() as server:
                await review(session, identity, server.port)
                audit = save_current_quality_audit(session.repo)
                content = json.loads(Path(audit["json_path"]).read_text(encoding="utf-8"))
                records = {item["unit_id"]: item for item in content["records"]}
                # 'Start' -> 'Başla' has no deterministic finding; only the model flagged it.
                assert records["UI/a"]["audit_issues"] == []
                assert records["UI/a"]["new_issues"] == []
                assert records["UI/a"]["local_review_issues"] == [
                    "meaning_review", "tone_review",
                ]
                assert "UI/b" not in records  # Reviewed without codes and no findings.
                assert audit["flagged_records"] == sum(
                    bool(item["audit_issues"]) for item in content["records"]
                )
                assert audit["local_review_records"] == 1
                assert audit["local_review_only_records"] == 1
                html = Path(audit["html_path"]).read_text(encoding="utf-8")
                assert "Yerel inceleyici" in html
                assert "Local reviewer: meaning; Local reviewer: tone" in html
                assert row(session.repo, "UI/a")["status"] == "translated"
        finally:
            await session.close()

    asyncio.run(main())


# Chunked whole-scope runs (Q5): one confirmed scope in internal slices with pause, resume
# and a consecutive-failure guard. CHUNK_RECORDS is lowered so a few records span slices.


async def open_large_session(
    tmp_path: Path, n: int, untranslated: int = 0,
) -> tuple[ApplicationSession, dict[str, Any], list[Any]]:
    """n translated records R/00000…, then ``untranslated`` records without a translation."""
    events: list[Any] = []
    session = ApplicationSession(events.append)
    game = tmp_path / "game"
    game.mkdir()
    opened = await session.dispatch(
        "open", {"game": str(game), "project": str(tmp_path / "project")},
    )
    repo = session.repo
    repo.ingest([draft(f"R/{i:05d}", f"Line {i}") for i in range(n + untranslated)], {})
    for i in range(n):
        repo.edit(f"R/{i:05d}", 0, f"Satır {i}")
    return session, {"project_id": opened["project_id"]}, events


async def until(condition: Callable[[], bool], limit: float = 20.0) -> None:
    for _ in range(int(limit / 0.01)):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("The condition was not reached.")


async def scope_preview(
    session: ApplicationSession, identity: dict[str, Any], port: int, **values: Any,
) -> dict[str, Any]:
    return await session.dispatch("local_review_preview", {
        **identity, "profile": profile(port, **values.pop("profile", {})),
        "filters": values.pop("filters", {}), "scope": "all", **values,
    })


async def scope_run(
    session: ApplicationSession, identity: dict[str, Any], token: str, count: Any,
    **extra: Any,
) -> dict[str, Any]:
    return await session.dispatch("local_review_run", {
        **identity, "token": token, "user_action": True, "scope": "all",
        "scope_count": count, **extra,
    })


def sources(server: FakeServer) -> list[str]:
    """The source text of every review request the server received, in order."""
    return [
        json.loads(payload["messages"][1]["content"])["source"] for payload in server.reviews
    ]


def review_rows(repo: Any) -> list[tuple[str, str]]:
    return [
        (r[0], r[1]) for r in repo.db.execute(
            "SELECT unit_id,translation_revision FROM local_reviews ORDER BY unit_id"
        )
    ]


def gated(
    release: asyncio.Event,
    hold: Callable[[dict[str, Any]], bool] = lambda _: True,
    issues: Callable[[dict[str, Any]], list[str]] = lambda _: [],
) -> Reply:
    """Replies valid verdicts; requests matching ``hold`` wait for ``release`` first."""
    async def respond(payload: dict[str, Any], request: dict[str, Any]) -> tuple[int, Any]:
        if hold(request):
            await release.wait()
        return 200, verdict(request, issues(request))
    return respond


def test_scope_run_reviews_every_eligible_record_in_chunks(tmp_path: Path) -> None:
    async def main() -> None:
        session, identity, events = await open_large_session(tmp_path, 1201)
        try:
            async with FakeServer() as server:
                before = state(session.repo)
                preview = await scope_preview(session, identity, server.port)
                assert (preview["selected"], preview["remaining"], preview["eligible"]) == (
                    500, 701, 1201,
                )
                assert preview["scope"] == "all" and len(preview["samples"]) == 20
                plan = session.local_review_plan
                assert plan is not None and len(plan["units"]) == 1201
                result = await scope_run(
                    session, identity, preview["token"], 1201, parallel_requests=8,
                )
                assert result["status"] == "completed" and result["stop"] is None
                assert (result["total"], result["reviewed"], result["unattempted"]) == (
                    1201, 1201, 0,
                )
                assert result["scope"] == "all" and "resume_token" not in result
                assert len(server.reviews) == 1201 and len(set(sources(server))) == 1201
                assert len(review_rows(session.repo)) == 1201
                reviewed = [
                    event["reviewed"] for event in events if event.get("kind") == "local_review"
                ]
                assert reviewed == sorted(reviewed) and reviewed[-1] == 1201
                assert state(session.repo) == before
                assert session.local_review_plan is None
        finally:
            await session.close()

    asyncio.run(main())


def test_legacy_preview_and_run_are_unchanged(tmp_path: Path) -> None:
    async def main() -> None:
        session, identity, _ = await open_large_session(tmp_path, 1201)
        try:
            release = asyncio.Event()
            async with FakeServer(gated(release)) as server:
                preview = await session.dispatch("local_review_preview", {
                    **identity, "profile": profile(server.port), "filters": {},
                })
                assert (preview["selected"], preview["remaining"], preview["eligible"]) == (
                    500, 701, 1201,
                )
                assert preview["scope"] is None
                plan = session.local_review_plan
                assert plan is not None and len(plan["units"]) == 500 and "scope" not in plan
                task = asyncio.create_task(session.dispatch("local_review_run", {
                    **identity, "token": preview["token"], "user_action": True,
                    "parallel_requests": 4,
                }))
                await until(lambda: len(server.reviews) == 4)
                # A selection run cannot pause; it keeps the earlier behaviour.
                assert await session.dispatch("local_review_pause", {}) is False
                release.set()
                result = await task
                assert result["status"] == "completed"
                assert (result["total"], result["reviewed"], result["failed"]) == (500, 500, 0)
                assert {
                    "kind", "project_id", "status", "total", "reviewed", "flagged", "changed",
                    "failed", "failure_codes", "code_counts", "stop", "model", "address",
                    "prompt_version",
                } <= result.keys()
                assert result["scope"] == "selection" and result["unattempted"] == 0
                assert "resume_token" not in result and session.local_review_plan is None
                assert len(server.reviews) == 500
                too_many = [f"R/{index:05d}" for index in range(MAX_RUN_RECORDS + 1)]
                with pytest.raises(Diagnostic) as error:
                    await scope_preview(session, identity, server.port, units=too_many)
                assert error.value.params == {"p0": str(MAX_RUN_RECORDS)}
        finally:
            await session.close()

    asyncio.run(main())


def test_scope_binding_refuses_mismatches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(local_review, "CHUNK_RECORDS", 3)

    async def main() -> None:
        session, identity, _ = await open_large_session(tmp_path, 8)
        try:
            async with FakeServer() as server:
                for extra in (
                    {"scope_count": 8},  # Without scope.
                    {"scope": "all"}, {"scope": "all", "scope_count": 7},
                    {"scope": "all", "scope_count": 9}, {"scope": "all", "scope_count": True},
                    {"scope": "all", "scope_count": "8"}, {"scope": "all", "scope_count": 8.0},
                ):
                    preview = await scope_preview(session, identity, server.port)
                    assert preview["eligible"] == 8
                    with pytest.raises(ValueError, match="preview expired"):
                        await session.dispatch("local_review_run", {
                            **identity, "token": preview["token"], "user_action": True,
                            **extra,
                        })
                    # The refused run consumed the plan.
                    assert session.local_review_plan is None
                    with pytest.raises(ValueError, match="preview expired"):
                        await scope_run(session, identity, preview["token"], 8)
                # A selection preview cannot be widened to a whole scope.
                legacy = await session.dispatch("local_review_preview", {
                    **identity, "profile": profile(server.port), "filters": {},
                })
                with pytest.raises(ValueError, match="preview expired"):
                    await scope_run(session, identity, legacy["token"], 8)
                assert session.local_review_plan is None
                for scope in ("bogus", "ALL", 1, True):
                    with pytest.raises(ValueError, match="selection is invalid"):
                        await session.dispatch("local_review_preview", {
                            **identity, "profile": profile(server.port), "scope": scope,
                        })
                    assert session.local_review_plan is None
                assert server.reviews == [] and review_rows(session.repo) == []
        finally:
            await session.close()

    asyncio.run(main())


def test_pause_finishes_active_requests_and_resume_continues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(local_review, "CHUNK_RECORDS", 3)

    async def main() -> None:
        session, identity, _ = await open_large_session(tmp_path, 8)
        try:
            release = asyncio.Event()
            async with FakeServer(gated(release)) as server:
                before = state(session.repo)
                preview = await scope_preview(session, identity, server.port)
                task = asyncio.create_task(scope_run(
                    session, identity, preview["token"], 8, parallel_requests=2,
                ))
                await until(lambda: len(server.reviews) == 2)
                assert await session.dispatch("local_review_pause", {}) is True
                release.set()
                result = await task
                # The active requests finished and were stored; nothing else was sent.
                assert result["status"] == "paused" and result["stop"] is None
                assert (result["total"], result["reviewed"]) == (8, 2)
                assert result["resume_count"] == result["unattempted"] == 6
                assert len(server.reviews) == 2 and len(review_rows(session.repo)) == 2
                plan = session.local_review_plan
                assert plan is not None and plan["resume"] is True
                assert plan["token"] == result["resume_token"] and len(plan["units"]) == 6
                # While paused, other model work is allowed.
                assert session.local_review is None and not session.busy("work")
                models = await session.dispatch("models", profile(server.port))
                assert [model["id"] for model in models] == ["synthetic"]
                resumed = await scope_run(
                    session, identity, result["resume_token"], 6, parallel_requests=2,
                )
                assert resumed["status"] == "completed" and "resume_token" not in resumed
                # Counters continue across the resume.
                assert (resumed["total"], resumed["reviewed"], resumed["unattempted"]) == (
                    8, 8, 0,
                )
                assert len(server.reviews) == 8 and len(set(sources(server))) == 8
                assert len(review_rows(session.repo)) == 8
                assert session.local_review_plan is None
                assert state(session.repo) == before
        finally:
            await session.close()

    asyncio.run(main())


def test_cancel_leaves_no_resume_plan_and_cancel_discards_a_paused_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(local_review, "CHUNK_RECORDS", 3)

    async def main() -> None:
        session, identity, _ = await open_large_session(tmp_path, 8)
        try:
            release = asyncio.Event()
            async with FakeServer(gated(release)) as server:
                preview = await scope_preview(session, identity, server.port)
                task = asyncio.create_task(scope_run(session, identity, preview["token"], 8))
                await until(lambda: len(server.reviews) == 1)
                assert await session.dispatch("local_review_cancel", {}) is True
                result = await task
                assert result["status"] == "cancelled" and "resume_token" not in result
                assert session.local_review_plan is None
                # Cancel leaves a fresh preview alone, as before.
                preview = await scope_preview(session, identity, server.port)
                assert await session.dispatch("local_review_cancel", {}) is True
                assert session.local_review_plan is not None
                # A paused run: Resume must repeat the bound scope.
                task = asyncio.create_task(scope_run(session, identity, preview["token"], 8))
                await until(lambda: len(server.reviews) == 2)
                assert await session.dispatch("local_review_pause", {}) is True
                release.set()
                paused = await task
                assert paused["status"] == "paused" and paused["resume_count"] == 7
                with pytest.raises(ValueError, match="preview expired"):
                    await session.dispatch("local_review_run", {
                        **identity, "token": paused["resume_token"], "user_action": True,
                    })
                assert session.local_review_plan is None
                # Pause again, then cancel while paused: the resume plan is discarded.
                release.clear()
                preview = await scope_preview(session, identity, server.port)
                assert preview["eligible"] == 7
                task = asyncio.create_task(scope_run(session, identity, preview["token"], 7))
                await until(lambda: len(server.reviews) == 3)
                assert await session.dispatch("local_review_pause", {}) is True
                release.set()
                paused = await task
                assert paused["status"] == "paused" and session.local_review_plan is not None
                assert await session.dispatch("local_review_cancel", {}) is True
                assert session.local_review_plan is None
                with pytest.raises(ValueError, match="preview expired"):
                    await scope_run(
                        session, identity, paused["resume_token"], paused["resume_count"],
                    )
                assert len(review_rows(session.repo)) == 2
        finally:
            await session.close()

    asyncio.run(main())


def test_restart_resume_skips_reviewed_revisions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(local_review, "CHUNK_RECORDS", 3)

    async def main() -> None:
        session, identity, _ = await open_large_session(tmp_path, 8)
        release = asyncio.Event()
        server = FakeServer(gated(release, lambda request: request["source"] == "Line 3"))
        async with server:
            try:
                preview = await scope_preview(session, identity, server.port)
                task = asyncio.create_task(scope_run(session, identity, preview["token"], 8))
                await until(lambda: len(server.reviews) == 4)
                assert len(review_rows(session.repo)) == 3
                assert await session.dispatch("local_review_cancel", {}) is True
                result = await task
                assert (result["status"], result["reviewed"]) == ("cancelled", 3)
            finally:
                await session.close()
            assert session.local_review_plan is None
            release.set()
            # A new session: a preview of the same filters and settings resumes.
            session = ApplicationSession()
            try:
                opened = await session.dispatch("open", {
                    "game": str(tmp_path / "game"), "project": str(tmp_path / "project"),
                })
                identity = {"project_id": opened["project_id"]}
                preview = await scope_preview(session, identity, server.port)
                assert (preview["already_reviewed"], preview["eligible"]) == (3, 5)
                result = await scope_run(session, identity, preview["token"], 5)
                assert (result["status"], result["total"], result["reviewed"]) == (
                    "completed", 5, 5,
                )
                assert len(server.reviews) == 9
                assert sources(server)[4:] == [f"Line {i}" for i in range(3, 8)]
                assert len(review_rows(session.repo)) == 8
            finally:
                await session.close()

    asyncio.run(main())


def test_data_changes_after_the_preview(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(local_review, "CHUNK_RECORDS", 3)

    async def main() -> None:
        session, identity, _ = await open_large_session(tmp_path, 8, untranslated=1)
        try:
            release = asyncio.Event()
            async with FakeServer(
                gated(release, lambda request: request["source"] == "Line 0")
            ) as server:
                repo = session.repo
                preview = await scope_preview(session, identity, server.port)
                assert (preview["eligible"], preview["without_translation"]) == (8, 1)
                task = asyncio.create_task(scope_run(session, identity, preview["token"], 8))
                await until(lambda: len(server.reviews) == 1)
                # (a) Edited in a later slice, (b) translated after the preview, (c) approved.
                repo.edit("R/00005", row(repo, "R/00005")["version"], "Değişti")
                repo.edit("R/00008", row(repo, "R/00008")["version"], "Satır 8")
                approved = row(repo, "R/00006")
                repo.approve("R/00006", approved["version"])
                release.set()
                result = await task
                assert result["status"] == "completed"
                assert (result["reviewed"], result["changed"], result["failed"]) == (7, 1, 0)
                reviewed = dict(review_rows(repo))
                assert "R/00005" not in reviewed and "R/00008" not in reviewed
                assert "Line 5" not in sources(server) and "Line 8" not in sources(server)
                # The approval kept the revision: it was reviewed and stays approved.
                after = row(repo, "R/00006")
                assert reviewed["R/00006"] == approved["translation_revision"]
                assert after["status"] == "approved"
                assert after["translation_revision"] == approved["translation_revision"]
        finally:
            await session.close()

    asyncio.run(main())


def test_server_stop_mid_scope_keeps_reviews_and_resumes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(local_review, "CHUNK_RECORDS", 3)
    broken = {"after": 4, "calls": 0}

    async def respond(payload: dict[str, Any], request: dict[str, Any]) -> tuple[int, Any]:
        broken["calls"] += 1
        if broken["calls"] > broken["after"]:
            return 500, b"model not loaded"
        return 200, verdict(request, [])

    async def main() -> None:
        session, identity, _ = await open_large_session(tmp_path, 8)
        try:
            async with FakeServer(respond) as server:
                preview = await scope_preview(session, identity, server.port)
                result = await scope_run(session, identity, preview["token"], 8)
                assert result["status"] == "stopped" and result["reviewed"] == 4
                assert result["stop"]["code"] == STOP_MODEL_MISSING
                # The record that hit the stop is the first one left.
                assert result["resume_count"] == result["unattempted"] == 4
                plan = session.local_review_plan
                assert plan is not None
                assert [unit for unit, _ in plan["units"]] == [
                    f"R/{i:05d}" for i in range(4, 8)
                ]
                broken["after"] = 1_000
                resumed = await scope_run(session, identity, result["resume_token"], 4)
                assert resumed["status"] == "completed" and resumed["reviewed"] == 8
                assert len(server.reviews) == 9 and len(review_rows(session.repo)) == 8
                # A server that disappears: an unreachable stop with every record left.
                other = FakeServer()
                async with other:
                    preview = await scope_preview(
                        session, identity, other.port, profile={"temperature": 0.5},
                    )
                result = await scope_run(session, identity, preview["token"], 8)
                assert result["status"] == "stopped"
                assert result["stop"]["code"] == STOP_UNREACHABLE
                assert result["resume_count"] == 8 and result["reviewed"] == 0

                # A timeout stops a whole-scope run but only fails one record of a selection.
                async def timeout(*args: Any) -> dict[str, Any]:
                    raise ProviderError("timeout", "Timed out.")

                monkeypatch.setattr(local_review, "review_record", timeout)
                preview = await scope_preview(
                    session, identity, server.port, profile={"temperature": 0.7},
                )
                result = await scope_run(session, identity, preview["token"], 8)
                assert result["status"] == "stopped" and result["stop"]["reason"] == "timeout"
                assert result["stop"]["code"] == STOP_UNREACHABLE
                assert result["resume_count"] == 8 and result["failed"] == 0
                legacy = await review(
                    session, identity, server.port, profile={"temperature": 0.7},
                )
                assert legacy["status"] == "completed" and legacy["stop"] is None
                assert legacy["failure_codes"] == {"timeout": 8}
        finally:
            await session.close()

    asyncio.run(main())


def test_consecutive_failures_stop_a_scope_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(local_review, "CHUNK_RECORDS", 3)

    async def invalid(payload: dict[str, Any], request: dict[str, Any]) -> tuple[int, Any]:
        return 200, completion("not json")

    def scripted(steps: list[str]) -> list[str]:
        calls: list[str] = []

        async def fake(provider: Any, reviewer: Any, item: Any) -> dict[str, Any]:
            step = steps[len(calls)] if len(calls) < len(steps) else "e"
            calls.append(item["unit_id"])
            if step == "ok":
                return {"issues": [], "note": "", "metadata": {}}
            if step == "c":
                raise ProviderError(
                    "context", "Synthetic failure.", dict(local_review.BUDGET_REFUSAL),
                )
            raise ProviderError("response_schema_error", "Synthetic failure.")

        monkeypatch.setattr(local_review, "review_record", fake)
        return calls

    async def main() -> None:
        session, identity, _ = await open_large_session(tmp_path, 30)
        try:
            async with FakeServer(invalid) as server:
                preview = await scope_preview(session, identity, server.port)
                result = await scope_run(session, identity, preview["token"], 30)
                assert result["status"] == "stopped" and len(server.reviews) == 20
                stop = result["stop"]
                assert stop["code"] == local_review.STOP_FAILURES
                assert stop["params"] == {"p0": "20"}
                assert stop["reason"] == "consecutive_failures"
                assert stop["message"] == local_review.STOP_FAILURES.format(p0="20")
                assert "_" not in stop["message"]
                assert local_review.STOP_FAILURES in english_catalog()
                assert result["failed"] == 20 and result["unattempted"] == 10
                # Resume would repeat the same reviewer; a new run with changed settings
                # skips the reviewed revisions instead.
                assert "resume_token" not in result and "resume_count" not in result
                assert session.local_review_plan is None
                assert review_rows(session.repo) == []
                # Local budget refusals send no request and do not count toward the streak.
                calls = scripted(["e"] * 19 + ["c"] * 5 + ["e"])
                preview = await scope_preview(
                    session, identity, server.port, profile={"temperature": 0.5},
                )
                result = await scope_run(session, identity, preview["token"], 30)
                assert result["status"] == "stopped" and len(calls) == 25
                assert result["stop"]["code"] == local_review.STOP_FAILURES
                assert result["unattempted"] == 5 and "resume_token" not in result
                # One valid reply resets the streak.
                calls = scripted(["e"] * 19 + ["ok"] + ["e"] * 10)
                preview = await scope_preview(
                    session, identity, server.port, profile={"temperature": 0.6},
                )
                result = await scope_run(session, identity, preview["token"], 30)
                assert result["status"] == "completed" and len(calls) == 30
                assert (result["reviewed"], result["failed"]) == (1, 29)
        finally:
            await session.close()

    asyncio.run(main())


def test_scope_run_holds_jobs_only_while_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(local_review, "CHUNK_RECORDS", 3)

    async def main() -> None:
        session, identity, _ = await open_large_session(tmp_path, 8, untranslated=1)
        try:
            release = asyncio.Event()
            async with FakeServer(gated(release)) as server:
                preview = await scope_preview(session, identity, server.port)
                task = asyncio.create_task(scope_run(session, identity, preview["token"], 8))
                await until(lambda: len(server.reviews) == 1)
                job = {"profile": profile(server.port), "kind": "prototype",
                       "units": ["R/00008"]}
                with pytest.raises(ValueError) as busy:
                    await session.dispatch("create_job", job)
                # A whole-scope run names Pause, which frees the server for the job.
                assert str(busy.value) == LOCAL_REVIEW_SCOPE_BUSY
                assert LOCAL_REVIEW_SCOPE_BUSY in english_catalog()
                with pytest.raises(ValueError) as idle:
                    await scope_preview(session, identity, server.port)
                assert str(idle.value) == LOCAL_REVIEW_IDLE[1]
                assert await session.dispatch("local_review_pause", {}) is True
                release.set()
                paused = await task
                assert paused["status"] == "paused" and paused["resume_count"] == 7
                # While paused a translation job runs.
                created = await session.dispatch("create_job", job)
                await session.dispatch("run_job", {"job_id": created["job_id"]})
                assert server.translations == 1
                # A resume refused while other work runs keeps the resume plan.
                session.extracting = True
                try:
                    with pytest.raises(ValueError) as idle:
                        await scope_run(session, identity, paused["resume_token"], 7)
                    assert str(idle.value) == LOCAL_REVIEW_IDLE[1]
                finally:
                    session.extracting = False
                assert session.local_review_plan is not None
                result = await scope_run(session, identity, paused["resume_token"], 7)
                assert (result["status"], result["total"], result["reviewed"]) == (
                    "completed", 8, 8,
                )
                assert "Line 8" not in sources(server)
        finally:
            await session.close()

    asyncio.run(main())


def test_reviewer_filters_scope_approve_filtered_after_a_scope_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(local_review, "CHUNK_RECORDS", 3)

    def flag(request: dict[str, Any]) -> list[str]:
        return ["grammar_review"] if int(request["source"].split()[1]) % 3 == 0 else []

    async def main() -> None:
        session, identity, _ = await open_large_session(tmp_path, 8)
        try:
            release = asyncio.Event()
            release.set()
            async with FakeServer(gated(release, issues=flag)) as server:
                preview = await scope_preview(session, identity, server.port)
                result = await scope_run(session, identity, preview["token"], 8)
                assert (result["reviewed"], result["flagged"]) == (8, 3)
                flagged = {"R/00000", "R/00003", "R/00006"}
                clean = {f"R/{i:05d}" for i in range(8)} - flagged
                for name, expected in (("flagged", flagged), ("clean", clean)):
                    page = await session.dispatch("page", {"local_review": name})
                    assert {item["unit_id"] for item in page["rows"]} == expected
                    shown = await session.dispatch("matching_review_preview", {
                        **identity, "action": "approve_filtered",
                        "filters": {"local_review": name},
                        "options": {"include_reviewer_flagged": True},
                    })
                    assert shown["count"] == len(expected)
                # Records with reviewer codes are left out of approval by default.
                default = await session.dispatch("matching_review_preview", {
                    **identity, "action": "approve_filtered", "filters": {},
                })
                assert default["count"] == len(clean)
                assert default["exclusions"]["reviewer_flagged"] == len(flagged)
        finally:
            await session.close()

    asyncio.run(main())


async def context_exceeded(payload: dict[str, Any], request: dict[str, Any]) -> tuple[int, Any]:
    """llama.cpp's reply when a prompt exceeds a slot's context (n_ctx / n_parallel)."""
    return 400, {"error": {
        "code": 400, "type": "exceed_context_size_error",
        "message": "the request exceeds the available context size, try increasing it",
    }}


def test_server_context_errors_count_toward_the_failure_guard(tmp_path: Path) -> None:
    async def main() -> None:
        session, identity, _ = await open_large_session(tmp_path, 30)
        try:
            async with FakeServer(context_exceeded) as server:
                preview = await scope_preview(session, identity, server.port)
                result = await scope_run(session, identity, preview["token"], 30)
                # The requests were sent: the server, not the local budget, refused them.
                assert result["status"] == "stopped" and len(server.reviews) == 20
                assert result["failure_codes"] == {"context": 20}
                assert result["stop"]["reason"] == "consecutive_failures"
                assert "resume_token" not in result and session.local_review_plan is None
                assert review_rows(session.repo) == []
        finally:
            await session.close()

    asyncio.run(main())


def test_local_budget_refusals_are_marked_and_skip_the_streak(tmp_path: Path) -> None:
    async def main() -> None:
        session, identity, _ = await open_large_session(tmp_path, 25)
        try:
            async with FakeServer() as server:
                # Far below one prompt: every record is refused before any request.
                preview = await scope_preview(
                    session, identity, server.port, profile={"context_tokens": 512},
                )
                result = await scope_run(session, identity, preview["token"], 25)
                assert result["status"] == "completed" and server.reviews == []
                assert result["failure_codes"] == {"context": 25}
        finally:
            await session.close()

    asyncio.run(main())


def test_unsupported_option_stop_leaves_no_resume_plan(tmp_path: Path) -> None:
    async def unsupported(payload: dict[str, Any], request: dict[str, Any]) -> tuple[int, Any]:
        return 400, {"error": {"message": "Unsupported parameter: response_format"}}

    async def main() -> None:
        session, identity, _ = await open_large_session(tmp_path, 6)
        try:
            async with FakeServer(unsupported) as server:
                preview = await scope_preview(session, identity, server.port)
                result = await scope_run(session, identity, preview["token"], 6)
                assert result["status"] == "stopped"
                assert result["stop"]["reason"] == "unsupported_option"
                assert result["stop"]["code"] == STOP_UNSUPPORTED
                assert "resume_token" not in result and session.local_review_plan is None
        finally:
            await session.close()

    asyncio.run(main())


def test_cancel_after_a_stop_leaves_no_resume_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(local_review, "CHUNK_RECORDS", 3)
    active, gate = asyncio.Event(), asyncio.Event()

    async def respond(payload: dict[str, Any], request: dict[str, Any]) -> tuple[int, Any]:
        if request["source"] == "Line 0":
            await active.wait()  # the stop arrives while Line 1 is in flight
            return 500, b"model not loaded"
        if request["source"] == "Line 1":
            active.set()
            await gate.wait()
        return 200, verdict(request, [])

    async def main() -> None:
        session, identity, _ = await open_large_session(tmp_path, 6)
        try:
            async with FakeServer(respond) as server:
                preview = await scope_preview(session, identity, server.port)
                task = asyncio.create_task(scope_run(
                    session, identity, preview["token"], 6, parallel_requests=2,
                ))
                await until(
                    lambda: session.local_review is not None
                    and session.local_review.stop is not None
                )
                # Cancel while the stopped run still drains Line 1: the cancel abandons
                # that request, so no resume plan may leave it out.
                assert await session.dispatch("local_review_cancel", {}) is True
                result = await task
                gate.set()
                assert result["status"] == "stopped"
                assert result["stop"]["code"] == STOP_MODEL_MISSING
                assert "resume_token" not in result and session.local_review_plan is None
                assert review_rows(session.repo) == []
        finally:
            await session.close()

    asyncio.run(main())


def test_running_events_report_a_requested_pause(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(local_review, "CHUNK_RECORDS", 3)
    monkeypatch.setattr(local_review, "PROGRESS_INTERVAL", 0)
    first, second = asyncio.Event(), asyncio.Event()

    async def respond(payload: dict[str, Any], request: dict[str, Any]) -> tuple[int, Any]:
        await (first if request["source"] == "Line 0" else second).wait()
        return 200, verdict(request, [])

    async def main() -> None:
        session, identity, events = await open_large_session(tmp_path, 8)
        try:
            async with FakeServer(respond) as server:
                preview = await scope_preview(session, identity, server.port)
                task = asyncio.create_task(scope_run(
                    session, identity, preview["token"], 8, parallel_requests=2,
                ))
                await until(lambda: len(server.reviews) == 2)
                running = [e for e in events if e.get("kind") == "local_review"]
                assert all(e["pausing"] is False for e in running)
                mark = len(events)
                assert await session.dispatch("local_review_pause", {}) is True
                first.set()
                # One request finished; the other is still active.
                await until(lambda: any(
                    e.get("kind") == "local_review" for e in events[mark:]
                ))
                after = [e for e in events[mark:] if e.get("kind") == "local_review"]
                assert [(e["status"], e["pausing"]) for e in after] == [("running", True)]
                second.set()
                result = await task
                assert result["status"] == "paused" and result["resume_count"] == 6
        finally:
            await session.close()

    asyncio.run(main())


async def review_one(repo: Any, unit_id: str, port: int, **values: Any) -> dict[str, Any]:
    reviewer = local_review.reviewer_profile(profile(port, **values))
    revision = row(repo, unit_id)["translation_revision"]
    item = local_review.current_item(repo, unit_id, revision)
    assert item is not None
    provider = local_review.LocalProvider(reviewer["provider"], reviewer["address"])
    return await local_review.review_record(provider, reviewer, item)


def test_reviewer_sees_relevant_glossary_rules_as_data(tmp_path: Path) -> None:
    async def main() -> None:
        session, _, _ = await open_session(tmp_path)
        try:
            repo = session.repo
            version = PolicyStore(repo).set_glossary([
                GlossaryRule(source="Start", target="Başla", kind="preferred_translation"),
                GlossaryRule(source="Credits", target="Yapımcılar", kind="preferred_translation"),
            ])
            async with FakeServer() as server:
                result = await review_one(repo, "UI/a", server.port)
                await review_one(repo, "UI/b", server.port)
            requests = [json.loads(p["messages"][1]["content"]) for p in server.reviews]
            # Only the rules of this source text, in the shape the translator receives.
            assert [r["source"] for r in requests[0]["glossary"]] == ["Start"]
            assert requests[0]["glossary"][0]["target"] == "Başla"
            assert "scope" not in requests[0]["glossary"][0]
            assert "glossary" not in requests[1] and "fixed" not in requests[0]
            assert result["metadata"]["glossary_version"] == version
            assert result["metadata"]["glossary_rules"] == 1
            assert result["metadata"]["glossary_omitted"] is False
        finally:
            await session.close()

    asyncio.run(main())


def test_glossary_is_left_out_before_a_record_is_refused_for_context(tmp_path: Path) -> None:
    async def main() -> None:
        session, _, _ = await open_session(tmp_path)
        try:
            repo = session.repo
            async with FakeServer() as server:
                await review_one(repo, "UI/a", server.port)
                plain = server.reviews[0]
                size = len(json.dumps(
                    {key: plain[key] for key in ("messages", "response_format")},
                    ensure_ascii=False,
                ).encode("utf-8"))
                PolicyStore(repo).set_glossary([
                    GlossaryRule(source="Start", target="B" * 200, kind="preferred_translation"),
                ])
                # Room for the plain request with 128 output tokens, not for the rule.
                result = await review_one(
                    repo, "UI/a", server.port, output_tokens=128,
                    context_tokens=int((size + 128 + 60) / 0.8) + 1,
                )
            assert "glossary" not in json.loads(server.reviews[1]["messages"][1]["content"])
            assert result["metadata"]["glossary_omitted"] is True
            assert result["metadata"]["glossary_rules"] == 0
        finally:
            await session.close()

    asyncio.run(main())


def test_reviewer_is_told_which_fixed_markers_stay_untranslated(tmp_path: Path) -> None:
    paths, _ = fixture(
        tmp_path,
        'label start:\n    menu:\n        "Pay her (disabled)":\n            pass\n'
        '    "Plain line."\n',
    )
    extract_to_project(paths, "game/script.rpy")
    with ProjectRepository(paths) as repo:
        PolicyStore(repo).set_control_markers([{"literal": " (disabled)", "role": "suffix"}])
        items = {}
        for source, text in (("Pay her (disabled)", "Ona öde (disabled)"),
                             ("Plain line.", "Düz satır.")):
            record = next(r for r in repo.page() if r["source_text"] == source)
            assert repo.edit(record["unit_id"], record["version"], text)
            revision = row(repo, record["unit_id"])["translation_revision"]
            items[source] = local_review.current_item(repo, record["unit_id"], revision)
        assert items["Pay her (disabled)"]["fixed"] == [" (disabled)"]
        assert items["Plain line."]["fixed"] == []

        async def main() -> None:
            async with FakeServer() as server:
                reviewer = local_review.reviewer_profile(profile(server.port))
                provider = local_review.LocalProvider("llama-cpp", reviewer["address"])
                await local_review.review_record(
                    provider, reviewer, items["Pay her (disabled)"],
                )
            request = json.loads(server.reviews[0]["messages"][1]["content"])
            assert request["fixed"] == [" (disabled)"]
            assert local_review.FIXED_NOTE in server.reviews[0]["messages"][0]["content"]

        asyncio.run(main())


@pytest.mark.parametrize("language,rules,present", [
    ("tr", "renpy-text-v4", ["RENPY_NOTE", "tr"]),
    ("tr-TR", "protected-i2-v4", ["tr"]),
    ("de", "renpy-text-v3", ["RENPY_NOTE"]),
    ("de", "protected-i2-v4", []),
])
def test_notes_are_added_only_where_they_are_true(
    tmp_path: Path, language: str, rules: str, present: list[str],
) -> None:
    async def main() -> None:
        async with FakeServer() as server:
            reviewer = local_review.reviewer_profile(profile(server.port))
            provider = local_review.LocalProvider("llama-cpp", reviewer["address"])
            await local_review.review_record(provider, reviewer, {
                "request_id": "r1", "source_language": "en", "target_language": language,
                "category": "dialogue", "context": "", "source_text": "Start", "text": "X",
                "format_rules": rules,
            })
        prompt = server.reviews[0]["messages"][0]["content"]
        notes = {"RENPY_NOTE": local_review.RENPY_NOTE, "tr": local_review.LANGUAGE_NOTES["tr"],
                 "fixed": local_review.FIXED_NOTE, "glossary": local_review.GLOSSARY_NOTE}
        assert [name for name, note in notes.items() if note in prompt] == present

    asyncio.run(main())


def synthetic_item(**values: Any) -> dict[str, Any]:
    return {
        "request_id": "r1", "source_language": "en", "target_language": "tr",
        "category": "dialogue", "context": "", "source_text": "Start", "text": "Başla",
        "format_rules": "renpy-text-v4", **values,
    }


def test_optional_parts_give_way_to_thinking_and_then_to_the_record() -> None:
    async def main() -> None:
        rule = {"source": "Start", "target": "B" * 200, "kind": "preferred_translation"}

        async def send(output: int, item: dict[str, Any], **values: Any) -> dict[str, Any]:
            reviewer = local_review.reviewer_profile(
                profile(server.port, output_tokens=output, **values)
            )
            provider = local_review.LocalProvider("llama-cpp", reviewer["address"])
            return (await local_review.review_record(provider, reviewer, item))["metadata"]

        async with FakeServer() as server:
            text = "word " * 60
            item = synthetic_item(source_text=text, text=text, glossary=[rule] * 5)
            roomy = await send(128, item, reasoning_effort="adaptive")
            assert roomy["glossary_rules"] == 5
            wanted = roomy["diagnostics"]["reasoning_budget_tokens"]
            # Rules that would cut the thinking budget are left out, the budget stays whole.
            tight = await send(2048, item, reasoning_effort="adaptive")
            assert tight["glossary_omitted"] is True and tight["notes"] == 2
            assert tight["diagnostics"]["reasoning_budget_tokens"] == wanted
            # A profile with little room for the prompt still reviews short records.
            small = await send(4096, synthetic_item(source_text="word " * 100))
            assert small["notes"] == 0
            prompt = server.reviews[-1]["messages"][0]["content"]
            assert local_review.RENPY_NOTE not in prompt

    asyncio.run(main())


def test_a_later_prompt_version_supersedes_the_same_reviewer(tmp_path: Path) -> None:
    async def main() -> None:
        session, _, _ = await open_session(tmp_path)
        try:
            repo = session.repo
            revision = row(repo, "UI/a")["translation_revision"]

            def add(version: str, model: str, issues: list[str], second: int) -> None:
                reviewer = {**local_review.reviewer_profile(profile(1, model=model)),
                            "prompt_version": version}
                with repo.transaction() as db:
                    db.execute("INSERT INTO local_reviews VALUES(?,?,?,?,?,?,?,?,?)", (
                        f"{version}{model}", "UI/a", revision,
                        local_review.reviewer_key(reviewer), json.dumps(reviewer),
                        json.dumps(issues), "", "{}", f"2026-01-01T00:00:0{second}+00:00",
                    ))

            def listed(state: str) -> list[str]:
                where, parameters = repo.filters(local_review=state)
                return [r[0] for r in repo.db.execute(
                    "SELECT u.unit_id FROM text_units u "
                    "JOIN source_revisions s ON s.id=u.source_revision "
                    "JOIN work_items w ON w.unit_id=u.unit_id "
                    "LEFT JOIN translation_revisions t ON t.id=w.translation_revision "
                    f"WHERE {where}", parameters,
                )]

            def summary() -> dict[str, Any]:
                return local_review.summary(local_review.reviews_for(repo, [revision]))

            add("review-v1", "synthetic", ["grammar_review"], 1)
            assert listed("flagged") == ["UI/a"]
            # Old rows keep their own version in reports.
            assert summary()["prompt_version"] == "review-v1"
            add("review-v2", "synthetic", [], 2)
            assert listed("flagged") == [] and listed("clean") == ["UI/a"]
            assert local_review.coded_revisions(repo) == set()
            assert summary()["prompt_versions"] == ["review-v2"]
            assert summary()["code_counts"] == {}
            # Both rows stay stored and are listed with the record.
            stored_reviews = local_review.reviews_for(repo, [revision])[revision]
            assert [r["superseded"] for r in stored_reviews] == [True, False]
            # Another model's codes are its own and still count.
            add("review-v1", "other", ["tone_review"], 3)
            assert listed("flagged") == ["UI/a"]
            assert local_review.coded_revisions(repo) == {revision}
            assert summary()["code_counts"] == {"tone_review": 1}
            assert summary()["prompt_version"] is None
        finally:
            await session.close()

    asyncio.run(main())
