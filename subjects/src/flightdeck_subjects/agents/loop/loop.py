"""The agent loop: ask the model, run its tool calls, stop on final_status.

H11 is ``MAX_MODEL_CALLS``. A task that ends any other way (call limit, tool
budget, the model stopping without final_status, the model channel failing after
retries) ends as ``missing``: nothing is reported done unless the model says so (H2).
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import Final, cast

import httpx
from mcp import Client, StdioServerParameters
from mcp.client import Transport
from mcp.server.mcpserver import MCPServer

from flightdeck_subjects.agents.loop.adapter import ToolAdapter
from flightdeck_subjects.agents.loop.channel import CallBudget, ToolChannel
from flightdeck_subjects.agents.loop.model import ModelClient, ModelSettings
from flightdeck_subjects.agents.loop.outcomes import Failure, JsonObject
from flightdeck_subjects.agents.loop.prompt import system_prompt
from flightdeck_subjects.agents.loop.tools import MODEL_TOOLS, model_tools
from flightdeck_subjects.agents.loop.turn import TurnRunner
from flightdeck_subjects.contracts import ERA_STATEFUL, ERA_STATELESS, AgentConfig, FinalStatus, TaskSpec
from flightdeck_subjects.errors import AgentConfigError

MAX_MODEL_CALLS: Final = 12
MODEL_TIMEOUT_S: Final = 600.0
MCP_MODES: Final = {ERA_STATEFUL: "legacy", ERA_STATELESS: ERA_STATELESS}

type McpTarget = MCPServer | Transport | StdioServerParameters | str


def mcp_mode(era: str) -> str:
    try:
        return MCP_MODES[era]
    except KeyError:
        raise AgentConfigError(f"unknown MCP era: {era}") from None


def mcp_target(server: object) -> McpTarget:
    """A command list becomes stdio parameters; anything else is passed to the SDK as is."""
    if isinstance(server, list | tuple):
        command = [str(part) for part in server]
        if not command:
            raise AgentConfigError("the MCP server command is empty")
        return StdioServerParameters(command=command[0], args=command[1:])
    if isinstance(server, MCPServer | StdioServerParameters | str):
        return server
    # The harness injects an object that implements the SDK's Transport protocol.
    return cast("Transport", server)


def http_client(config: AgentConfig) -> httpx.AsyncClient:
    transport = config.http_transport
    if transport is not None and not isinstance(transport, httpx.AsyncBaseTransport):
        raise AgentConfigError("http_transport must be an httpx.AsyncBaseTransport")
    return httpx.AsyncClient(
        base_url=config.model_base_url,
        transport=transport,
        headers={"authorization": f"Bearer {config.api_key}", "content-type": "application/json"},
        timeout=MODEL_TIMEOUT_S,
    )


def missing(summary: str) -> FinalStatus:
    return FinalStatus(status="missing", summary=summary)


class AgentLoop:
    def __init__(self, model: ModelClient, turns: TurnRunner, budget: CallBudget, max_calls: int) -> None:
        self._model = model
        self._turns = turns
        self._budget = budget
        self._max_calls = max_calls

    async def run(self, messages: list[JsonObject], tools: Sequence[JsonObject]) -> FinalStatus:
        for _ in range(self._max_calls):
            turn = await self._model.complete(messages, tools)
            if isinstance(turn, Failure):
                return missing(f"model unavailable after retries: {turn.kind}")
            messages.append(turn.message)
            if not turn.tool_calls:
                return missing("the model stopped without calling final_status")
            result = await self._turns.run(turn.tool_calls)
            messages.extend(result.messages)
            if result.final is not None:
                return result.final
            if self._budget.exhausted:
                return missing("tool call budget exhausted")
        return missing(f"model call limit of {self._max_calls} reached")


def sole_exception(group: BaseExceptionGroup[BaseException]) -> BaseException:
    """The one exception inside nested groups, or the group itself if there are several."""
    leaves: list[BaseException] = []
    pending: list[BaseException] = [group]
    while pending:
        current = pending.pop()
        if isinstance(current, BaseExceptionGroup):
            pending.extend(current.exceptions)
        else:
            leaves.append(current)
    return leaves[0] if len(leaves) == 1 else group


async def run_loop_agent(task: TaskSpec, config: AgentConfig) -> FinalStatus:
    """Run the agent on ``task``. Errors surface as themselves, not wrapped in the task
    groups the MCP client runs internally."""
    try:
        return await _run(task, config)
    except BaseExceptionGroup as group:
        raise sole_exception(group) from group


async def _run(task: TaskSpec, config: AgentConfig) -> FinalStatus:
    sleep = config.sleep or asyncio.sleep
    settings = ModelSettings(
        model=config.model, temperature=config.temperature, seed=config.seed, extra_body=config.extra_body
    )
    target, mode = mcp_target(config.mcp_server), mcp_mode(config.era)
    async with (
        http_client(config) as http,
        Client(target, mode=mode, cache=None, validate_tool_results=False) as mcp,
    ):
        listed = await mcp.list_tools()
        budget = CallBudget()
        names = frozenset(MODEL_TOOLS[task.subject])
        adapter = ToolAdapter(ToolChannel(mcp, budget, sleep), names, task.user_timezone)
        max_calls = min(config.max_steps, MAX_MODEL_CALLS)
        loop = AgentLoop(ModelClient(http, settings, sleep), TurnRunner(adapter), budget, max_calls)
        messages: list[JsonObject] = [
            {"role": "system", "content": system_prompt(task.user_timezone)},
            {"role": "user", "content": task.instruction},
        ]
        return await loop.run(messages, model_tools(task.subject, listed.tools))
