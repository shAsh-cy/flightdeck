"""Run the graph agent on a task: the loop agent's channels, wired into a state graph.

The model is called over the OpenAI-compatible API with httpx and the tools through
the MCP SDK client, built exactly as the loop agent builds them, so whatever sits in
front of the loop agent (Flightdeck's gateway and proxy) sits in front of this one
unchanged.
"""

from __future__ import annotations

import asyncio

import httpx
from mcp import Client
from mcp.types import Tool

from flightdeck_subjects.agents.graph.build import (
    AgentNodes,
    build_graph,
    final_of,
    initial_state,
    recursion_limit,
)
from flightdeck_subjects.agents.loop.adapter import ToolAdapter
from flightdeck_subjects.agents.loop.channel import CallBudget, ToolChannel
from flightdeck_subjects.agents.loop.loop import (
    MAX_MODEL_CALLS,
    http_client,
    mcp_mode,
    mcp_target,
    sole_exception,
)
from flightdeck_subjects.agents.loop.model import ModelClient, ModelSettings
from flightdeck_subjects.agents.loop.outcomes import JsonObject
from flightdeck_subjects.agents.loop.prompt import system_prompt
from flightdeck_subjects.agents.loop.tools import MODEL_TOOLS, model_tools
from flightdeck_subjects.agents.loop.turn import TurnRunner
from flightdeck_subjects.contracts import AgentConfig, FinalStatus, TaskSpec


async def run_graph_agent(task: TaskSpec, config: AgentConfig) -> FinalStatus:
    """Run the graph for ``task.subject``. Errors surface as themselves, as with the loop agent."""
    try:
        return await _run(task, config)
    except BaseExceptionGroup as group:
        raise sole_exception(group) from group


def _settings(config: AgentConfig) -> ModelSettings:
    return ModelSettings(
        model=config.model, temperature=config.temperature, seed=config.seed, extra_body=config.extra_body
    )


def _opening(task: TaskSpec) -> list[JsonObject]:
    return [
        {"role": "system", "content": system_prompt(task.user_timezone)},
        {"role": "user", "content": task.instruction},
    ]


def _nodes(
    task: TaskSpec, config: AgentConfig, http: httpx.AsyncClient, mcp: Client, tools: list[Tool]
) -> AgentNodes:
    sleep = config.sleep or asyncio.sleep
    budget = CallBudget()
    names = frozenset(MODEL_TOOLS[task.subject])
    turns = TurnRunner(ToolAdapter(ToolChannel(mcp, budget, sleep), names, task.user_timezone))
    model = ModelClient(http, _settings(config), sleep)
    max_calls = min(config.max_steps, MAX_MODEL_CALLS)
    return AgentNodes(model, turns, budget, model_tools(task.subject, tools), max_calls)


async def _run(task: TaskSpec, config: AgentConfig) -> FinalStatus:
    target = mcp_target(config.mcp_server)
    client = Client(target, mode=mcp_mode(config.era), cache=None, validate_tool_results=False)
    async with http_client(config) as http, client as mcp:
        nodes = _nodes(task, config, http, mcp, (await mcp.list_tools()).tools)
        graph = build_graph(task.subject, nodes)
        limit = recursion_limit(nodes.max_calls)
        state = await graph.ainvoke(initial_state(_opening(task)), config={"recursion_limit": limit})
        return final_of(state)
