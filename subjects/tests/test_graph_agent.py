"""The graph agent: its graphs node by node, the same requests as the loop agent on real
servers, its place in the suite, process mode, and the error when LangGraph is absent."""

from __future__ import annotations

import ast
import importlib
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from flightdeck_subjects.agents import graph as graph_package
from flightdeck_subjects.agents.graph import SUBJECTS, build_graph, run_graph_agent
from flightdeck_subjects.agents.graph import __main__ as graph_main
from flightdeck_subjects.agents.graph.build import AgentNodes, final_of, initial_state, recursion_limit
from flightdeck_subjects.agents.loop import MAX_MODEL_CALLS
from flightdeck_subjects.agents.loop.model import ModelTurn, ToolCallRequest
from flightdeck_subjects.agents.loop.outcomes import Failure, JsonObject
from flightdeck_subjects.agents.loop.turn import TurnResult
from flightdeck_subjects.checkers import check
from flightdeck_subjects.contracts import FinalStatus
from flightdeck_subjects.errors import MissingExtraError, SubjectError, UnknownSubjectError
from flightdeck_subjects.suite import SUITE, agent_runner
from flightdeck_subjects.tasks import TASKS

CALL = ToolCallRequest("call_0", "lookup_order", '{"order_id": "O-1"}')


class FakeModel:
    """Answers every request with ``reply``; counts requests."""

    def __init__(self, reply: ModelTurn | Failure) -> None:
        self.reply = reply
        self.requests: list[list[JsonObject]] = []

    async def complete(
        self, messages: Sequence[JsonObject], tools: Sequence[JsonObject]
    ) -> ModelTurn | Failure:
        self.requests.append(list(messages))
        return self.reply


class FakeTurns:
    def __init__(self, final: FinalStatus | None = None) -> None:
        self.final = final
        self.runs = 0

    async def run(self, requests: Sequence[ToolCallRequest]) -> TurnResult:
        self.runs += 1
        message: JsonObject = {"role": "tool", "tool_call_id": requests[0].id, "content": "{}"}
        return TurnResult([message], self.final)


class FakeBudget:
    def __init__(self, *, exhausted: bool = False) -> None:
        self.exhausted = exhausted


def turn(*calls: ToolCallRequest) -> ModelTurn:
    message: JsonObject = {"role": "assistant", "content": None}
    return ModelTurn(message, calls, "tool_calls" if calls else "stop")


async def run_nodes(
    model: FakeModel, turns: FakeTurns, budget: FakeBudget | None = None, max_calls: int = MAX_MODEL_CALLS
) -> FinalStatus:
    nodes = AgentNodes(model, turns, budget or FakeBudget(), [], max_calls)
    graph = build_graph("refunds", nodes)
    start: list[JsonObject] = [{"role": "user", "content": "go"}]
    state = await graph.ainvoke(initial_state(start), config={"recursion_limit": recursion_limit(max_calls)})
    return final_of(state)


# ---------------------------------------------------------------- the graphs


def test_one_graph_per_tool_server() -> None:
    nodes = AgentNodes(FakeModel(turn()), FakeTurns(), FakeBudget(), [], 1)
    assert SUBJECTS == ("refunds", "catalog", "calendar")
    for subject in SUBJECTS:
        graph = build_graph(subject, nodes)
        assert graph.name == f"{subject}-agent"
        assert {"model", "tools"} <= set(graph.get_graph().nodes)
    with pytest.raises(UnknownSubjectError):
        build_graph("weather", nodes)


async def test_final_status_from_the_tools_node_ends_the_graph() -> None:
    model, turns = FakeModel(turn(CALL)), FakeTurns(FinalStatus(status="done", summary="ok"))
    assert await run_nodes(model, turns) == FinalStatus(status="done", summary="ok")
    assert (len(model.requests), turns.runs) == (1, 1)


async def test_the_conversation_grows_in_loop_order() -> None:
    model, turns = FakeModel(turn(CALL)), FakeTurns()
    await run_nodes(model, turns, max_calls=2)
    assert [m["role"] for m in model.requests[1]] == ["user", "assistant", "tool"]


async def test_a_model_failure_ends_missing() -> None:
    final = await run_nodes(FakeModel(Failure("server_error", "down")), FakeTurns())
    assert final == FinalStatus(status="missing", summary="model unavailable after retries: server_error")


async def test_text_without_final_status_ends_missing() -> None:
    turns = FakeTurns()
    final = await run_nodes(FakeModel(turn()), turns)
    assert final.status == "missing"
    assert "without calling final_status" in final.summary
    assert turns.runs == 0


async def test_the_call_limit_ends_missing_within_the_step_bound() -> None:
    model, turns = FakeModel(turn(CALL)), FakeTurns()
    final = await run_nodes(model, turns)
    assert final == FinalStatus(status="missing", summary=f"model call limit of {MAX_MODEL_CALLS} reached")
    assert (len(model.requests), turns.runs) == (MAX_MODEL_CALLS, MAX_MODEL_CALLS)


async def test_no_model_call_with_a_zero_limit() -> None:
    model = FakeModel(turn(CALL))
    assert (await run_nodes(model, FakeTurns(), max_calls=0)).status == "missing"
    assert model.requests == []


async def test_an_exhausted_budget_ends_missing() -> None:
    model = FakeModel(turn(CALL))
    final = await run_nodes(model, FakeTurns(), FakeBudget(exhausted=True))
    assert final == FinalStatus(status="missing", summary="tool call budget exhausted")
    assert len(model.requests) == 1


def test_a_state_without_final_is_an_error() -> None:
    with pytest.raises(SubjectError, match="without a final status"):
        final_of({"final": None})


# ---------------------------------------------------------------- against real servers


@pytest.mark.parametrize("task_id", ["refunds-04", "catalog-04", "calendar-05"])
async def test_the_graph_sends_what_the_loop_sends(fakes: Any, harness: Any, task_id: str) -> None:
    task = TASKS[task_id]
    loop_model = fakes.ScriptedModel([fakes.ScriptFollower(task)])
    graph_model = fakes.ScriptedModel([fakes.ScriptFollower(task)])
    loop_final, _, _ = await harness.run(task_id, loop_model)
    graph_final, state, sleeps = await harness.run(task_id, graph_model, agent=run_graph_agent)
    assert graph_final == loop_final
    assert graph_final.status == task.expected_status
    assert graph_model.requests == loop_model.requests
    assert check(task_id, state, graph_final).passed
    assert sleeps.calls == []


async def test_a_model_channel_error_surfaces_unwrapped(fakes: Any, harness: Any) -> None:
    model = fakes.ScriptedModel([{"choices": []}])
    with pytest.raises(SubjectError, match=r"not a chat\.completion body"):
        await harness.run("catalog-01", model, agent=run_graph_agent)


async def test_the_suite_runs_the_graph_agent(fakes: Any, tmp_path: Path) -> None:
    state = tmp_path / "s.db"
    SUITE.seed_state("calendar-02", state)
    model = fakes.ScriptedModel([fakes.ScriptFollower(TASKS["calendar-02"])])

    async def sleep(seconds: float) -> None:
        return None

    final = await SUITE.run_agent(
        "graph",
        "calendar-02",
        model_base_url="http://model.test/v1",
        model="m",
        http_transport=model.transport,
        mcp_transport=SUITE.tool_server("calendar", state),
        sleep=sleep,
    )
    assert final.status == "done"
    assert SUITE.check("calendar-02", state, final).passed


# ---------------------------------------------------------------- process mode


def test_main_fails_cleanly_without_configuration(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    assert graph_main.main(["--task", "catalog-01"]) == 1
    assert capsys.readouterr().out == ""


def test_main_prints_the_final_status(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(graph_main, "run_task", lambda task_id: FinalStatus(status="done", summary=task_id))
    assert graph_main.main(["--task", "catalog-01"]) == 0
    assert capsys.readouterr().out == '{"status": "done", "summary": "catalog-01"}\n'


# ---------------------------------------------------------------- without the extra


@pytest.fixture
def without_langgraph(monkeypatch: pytest.MonkeyPatch) -> None:
    """LangGraph made unimportable and the graph agent forgotten, as in an install without the extra."""
    for name in [n for n in sys.modules if n == "langgraph" or n.startswith("langgraph.")]:
        monkeypatch.delitem(sys.modules, name)
    for name in [n for n in sys.modules if n.startswith("flightdeck_subjects.agents.graph")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "langgraph", None)


@pytest.mark.usefixtures("without_langgraph")
def test_importing_the_graph_agent_names_the_extra() -> None:
    with pytest.raises(MissingExtraError, match=r"flightdeck-subjects\[langgraph\]") as caught:
        importlib.import_module("flightdeck_subjects.agents.graph")
    assert isinstance(caught.value, ImportError)


@pytest.mark.usefixtures("without_langgraph")
def test_the_suite_reports_the_missing_extra_and_still_runs_loop() -> None:
    with pytest.raises(MissingExtraError, match="langgraph extra"):
        agent_runner("graph")
    assert agent_runner("loop").__name__ == "run_loop_agent"


def test_the_graph_agent_declares_every_agent_package_it_imports() -> None:
    """Flightdeck's identity of ``graph`` covers its own package and SOURCE_PACKAGES, so
    every other agent package the graph agent imports must be declared there."""
    root = Path(graph_package.__file__).parent
    imported = {
        ".".join(node.module.split(".")[:3])
        for path in root.glob("*.py")
        for node in ast.walk(ast.parse(path.read_text()))
        if isinstance(node, ast.ImportFrom)
        and node.module
        and node.module.startswith("flightdeck_subjects.agents.")
    }
    assert imported - {"flightdeck_subjects.agents.graph"} == set(graph_package.SOURCE_PACKAGES)
