"""``SUITE``: what Flightdeck's runner loads from flightdeck.toml.

It satisfies ``flightdeck.contracts.ports.Suite`` structurally; this package never
imports Flightdeck.
"""

from __future__ import annotations

import importlib
import sys
from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path
from typing import Final, Protocol

from mcp.server.mcpserver import MCPServer

from flightdeck_subjects.agents.loop import MAX_MODEL_CALLS, run_loop_agent
from flightdeck_subjects.checkers import StatusLike, check
from flightdeck_subjects.contracts import AgentConfig, CheckResult, FinalStatus, TaskSpec
from flightdeck_subjects.errors import UnknownAgentError, UnknownSubjectError
from flightdeck_subjects.seeds import build_seed
from flightdeck_subjects.servers import calendar, catalog, refunds
from flightdeck_subjects.tasks import TASKS, get_task

SERVER_FACTORIES: Final[Mapping[str, Callable[[Path], MCPServer]]] = {
    "refunds": refunds.build_server,
    "catalog": catalog.build_server,
    "calendar": calendar.build_server,
}
AGENTS: Final = ("loop", "graph")
"""Agent names ``run_agent`` accepts. ``graph`` needs the langgraph extra and is imported
only when asked for."""

type AgentRunner = Callable[[TaskSpec, AgentConfig], Awaitable[FinalStatus]]


class SimulatedPolicyLike(Protocol):
    def respond(
        self,
        task_id: str,
        request: Mapping[str, object],
        draw: Callable[[str], float],
        competence: float,
    ) -> dict[str, object]: ...


def agent_runner(agent: str) -> AgentRunner:
    """The run function of ``agent``. Raises MissingExtraError (an ImportError naming the
    extra) for ``graph`` when LangGraph is not installed."""
    if agent not in AGENTS:
        raise UnknownAgentError(agent)
    if agent == "loop":
        return run_loop_agent
    module = importlib.import_module("flightdeck_subjects.agents.graph")
    runner: AgentRunner = module.run_graph_agent
    return runner


def _factory(subject: str) -> Callable[[Path], MCPServer]:
    try:
        return SERVER_FACTORIES[subject]
    except KeyError:
        raise UnknownSubjectError(subject) from None


class SubjectSuite:
    def tasks(self) -> Sequence[TaskSpec]:
        return tuple(TASKS.values())

    def seed_state(self, task_id: str, dest: Path) -> None:
        build_seed(task_id, dest)

    def check(self, task_id: str, state: Path, final: StatusLike) -> CheckResult:
        return check(task_id, state, final)

    def tool_server(self, subject: str, state: Path) -> MCPServer:
        return _factory(subject)(state)

    def tool_server_command(self, subject: str, state: Path) -> list[str]:
        module = _factory(subject).__module__
        return [sys.executable, "-m", module, "--state", str(state)]

    async def run_agent(
        self,
        agent: str,
        task_id: str,
        *,
        model_base_url: str,
        model: str,
        http_transport: object,
        mcp_transport: object,
        sleep: Callable[[float], Awaitable[None]],
    ) -> FinalStatus:
        run = agent_runner(agent)
        task = get_task(task_id)
        config = AgentConfig(
            model_base_url=model_base_url,
            model=model,
            mcp_server=mcp_transport,
            era=task.era,
            http_transport=http_transport,
            sleep=sleep,
            max_steps=MAX_MODEL_CALLS,
        )
        return await run(task, config)

    def simulated_policy(self) -> SimulatedPolicyLike:
        # Imported lazily: the simulated model is optional for everything else here.
        module = importlib.import_module("flightdeck_subjects.simulated")
        make_policy: Callable[[Mapping[str, TaskSpec]], SimulatedPolicyLike] = module.make_policy
        return make_policy(TASKS)


SUITE: Final = SubjectSuite()
