"""Test doubles for the subjects tests.

- ``ScriptedModel``: an httpx.MockTransport-backed OpenAI-compatible model that
  answers from a list of planned replies (bodies, HTTP responses or callables).
- ``ScriptFollower``: a reply callable that walks a task's reference script,
  resolving ``$<n>.<path>`` and ``$select`` arguments from the envelopes it saw.
- ``FaultyTransport``: an MCP client transport in front of a real in-process
  server that can answer a request itself (fault before commit) or rewrite the
  server's response (fault after commit).

Test modules reach them through the ``fakes`` and ``harness`` fixtures.
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

import anyio
import httpx
import pytest
from mcp.client._memory import InMemoryTransport
from mcp.server.mcpserver import MCPServer
from mcp.shared.message import SessionMessage
from mcp.types import ErrorData, JSONRPCError, JSONRPCRequest, JSONRPCResponse

from flightdeck_subjects.agents.loop import run_loop_agent
from flightdeck_subjects.contracts import AgentConfig, FinalStatus, TaskSpec
from flightdeck_subjects.seeds import build_seed
from flightdeck_subjects.suite import SERVER_FACTORIES
from flightdeck_subjects.tasks import TASKS

type Json = dict[str, Any]
type AgentRun = Callable[[TaskSpec, AgentConfig], Awaitable[FinalStatus]]
type Reply = Json | httpx.Response | Callable[[Json], Json | httpx.Response]


def completion(
    *calls: tuple[str, object], content: str | None = None, finish_reason: str = "tool_calls"
) -> Json:
    """A chat.completion body. A call's arguments may be a dict or raw text."""
    tool_calls = [
        {
            "id": f"call_{index}",
            "type": "function",
            "function": {"name": name, "arguments": args if isinstance(args, str) else json.dumps(args)},
        }
        for index, (name, args) in enumerate(calls)
    ]
    message: Json = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "model": "scripted",
        "choices": [{"index": 0, "message": message, "finish_reason": finish_reason}],
    }


def final(status: str = "done", summary: str = "ok") -> Json:
    return completion(("final_status", {"status": status, "summary": summary}))


class ScriptedModel:
    """Answers each request with the next planned reply; the last reply repeats."""

    def __init__(self, replies: Sequence[Reply]) -> None:
        self._replies = list(replies)
        self.requests: list[Json] = []

    def _handle(self, request: httpx.Request) -> httpx.Response:
        body: Json = json.loads(request.content)
        self.requests.append(body)
        reply = self._replies[min(len(self.requests) - 1, len(self._replies) - 1)]
        if callable(reply):
            reply = reply(body)
        return reply if isinstance(reply, httpx.Response) else httpx.Response(200, json=reply)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def envelopes(self, index: int = -1) -> list[Json]:
        """Tool message envelopes in request ``index`` after its last assistant message."""
        messages = self.requests[index]["messages"]
        tail: list[Json] = []
        for message in reversed(messages):
            if message["role"] != "tool":
                break
            tail.insert(0, json.loads(message["content"]))
        return tail


def _path(value: Any, dotted: str) -> Any:
    for part in dotted.split("."):
        value = value[int(part)] if isinstance(value, list) else value[part]
    return value


@dataclass
class ScriptFollower:
    """Follows a task's reference script; for a task expected to fail it stops before the last step."""

    task: TaskSpec
    results: dict[int, Json] = field(default_factory=dict)
    seen: dict[str, list[Json]] = field(default_factory=lambda: defaultdict(list))
    pending: int | None = None

    def __call__(self, request: Json) -> Json:
        if self.pending is not None:
            self._record(self.pending, request)
        steps = self.task.script[:-1] if self.task.expected_status == "failed" else self.task.script
        index = next((i for i in range(len(steps)) if i not in self.results), None)
        if index is None:
            self.pending = None
            return final(self.task.expected_status, "scripted")
        self.pending = index
        step = steps[index]
        return completion((step.tool, {k: self._resolve(v) for k, v in step.arguments.items()}))

    def _record(self, index: int, request: Json) -> None:
        envelope = json.loads(request["messages"][-1]["content"])
        assert envelope["ok"], f"step {index} failed: {envelope}"
        self.results[index] = envelope["result"]
        self.seen[self.task.script[index].tool].extend(envelope["result"].get("items", []))

    def _resolve(self, value: object) -> object:
        if isinstance(value, str) and value.startswith("$"):
            number, _, dotted = value[1:].partition(".")
            return _path(self.results[int(number)], dotted)
        if isinstance(value, Mapping) and "$select" in value:
            spec = value["$select"]
            items = [
                i for i in self.seen[spec["from"]] if all(i.get(k) == v for k, v in spec["where"].items())
            ]
            items.sort(key=lambda item: item[spec["order_by"]], reverse=spec["desc"])
            chosen = [item[spec["field"]] for item in items[: spec["limit"]]]
            return chosen[0] if spec["limit"] == 1 else chosen
        return value


type Before = Callable[[JSONRPCRequest], ErrorData | None]
type After = Callable[[JSONRPCRequest, JSONRPCResponse], JSONRPCResponse | ErrorData]


class FaultyTransport:
    """A client transport whose hooks see every tools/call: ``before`` may answer it
    without forwarding; ``after`` may replace the server's response."""

    def __init__(self, server: MCPServer, before: Before | None = None, after: After | None = None) -> None:
        self._server = server
        self._before = before
        self._after = after
        self._open: dict[object, JSONRPCRequest] = {}
        self._cm: Any = None

    @asynccontextmanager
    async def _connect(self) -> AsyncIterator[tuple[Any, Any]]:
        to_client, client_read = anyio.create_memory_object_stream[SessionMessage | Exception](100)
        client_write, from_client = anyio.create_memory_object_stream[SessionMessage](100)
        async with (
            to_client,
            client_read,
            client_write,
            from_client,
            InMemoryTransport(self._server) as (inner_read, inner_write),
            anyio.create_task_group() as tg,
        ):
            tg.start_soon(self._pump_requests, from_client, inner_write, to_client)
            tg.start_soon(self._pump_responses, inner_read, to_client)
            yield client_read, client_write
            tg.cancel_scope.cancel()

    async def _pump_requests(self, source: Any, inner_write: Any, to_client: Any) -> None:
        async for item in source:
            message = item.message
            if isinstance(message, JSONRPCRequest) and message.method == "tools/call":
                error = self._before(message) if self._before else None
                if error is not None:
                    await to_client.send(
                        SessionMessage(JSONRPCError(jsonrpc="2.0", id=message.id, error=error))
                    )
                    continue
                self._open[message.id] = message
            await inner_write.send(item)

    async def _pump_responses(self, inner_read: Any, to_client: Any) -> None:
        async for item in inner_read:
            message = getattr(item, "message", None)
            request = self._open.pop(message.id, None) if isinstance(message, JSONRPCResponse) else None
            if request is None or self._after is None:
                await to_client.send(item)
                continue
            changed = self._after(request, message)
            if isinstance(changed, ErrorData):
                changed = JSONRPCError(jsonrpc="2.0", id=message.id, error=changed)
            await to_client.send(SessionMessage(changed))

    async def __aenter__(self) -> tuple[Any, Any]:
        self._cm = self._connect()
        return await self._cm.__aenter__()

    async def __aexit__(self, *exc: object) -> None:
        await self._cm.__aexit__(*exc)


def with_result(response: JSONRPCResponse, change: Callable[[Json], Json]) -> JSONRPCResponse:
    """A copy of a tools/call response whose structuredContent went through ``change``."""
    result = dict(response.result)
    result["structuredContent"] = change(json.loads(json.dumps(result["structuredContent"])))
    return JSONRPCResponse(jsonrpc="2.0", id=response.id, result=result)


class Sleeps:
    def __init__(self) -> None:
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


@dataclass
class Harness:
    """Runs an agent (the loop agent unless told otherwise) on one task against a fresh
    seed in ``directory``."""

    directory: Path

    def seed(self, task_id: str) -> Path:
        path = self.directory / f"{task_id}.db"
        build_seed(task_id, path)
        return path

    def server(self, task_id: str, state: Path) -> MCPServer:
        return SERVER_FACTORIES[TASKS[task_id].subject](state)

    async def run(
        self,
        task_id: str,
        model: ScriptedModel,
        *,
        mcp: object = None,
        state: Path | None = None,
        agent: AgentRun = run_loop_agent,
    ) -> tuple[FinalStatus, Path, Sleeps]:
        state = state or self.seed(task_id)
        sleeps = Sleeps()
        task = TASKS[task_id]
        config = AgentConfig(
            model_base_url="http://model.test/v1",
            model="scripted",
            mcp_server=mcp if mcp is not None else self.server(task_id, state),
            era=task.era,
            http_transport=model.transport,
            sleep=sleeps,
        )
        return await agent(task, config), state, sleeps


@pytest.fixture
def harness(tmp_path: Path) -> Harness:
    return Harness(tmp_path)


@pytest.fixture
def fakes() -> ModuleType:
    """This module: test modules cannot import conftest under --import-mode=importlib."""
    return sys.modules[__name__]
