"""The agent as a LangGraph state graph: a ``model`` node and a ``tools`` node.

``model`` asks the model once; ``tools`` runs that turn's tool calls through the loop
agent's turn runner. Each node ends the task by setting ``final`` and the graph stops
there, so the endings are those of the loop agent: ``final_status`` reported, the
model unavailable, the model stopping without ``final_status``, the tool call budget
spent, or the model call limit (H11) reached.
"""

from __future__ import annotations

import operator
from collections.abc import Mapping, Sequence
from typing import Annotated, Final, Protocol, TypedDict

from flightdeck_subjects.agents.loop.loop import missing
from flightdeck_subjects.agents.loop.model import ModelTurn, ToolCallRequest
from flightdeck_subjects.agents.loop.outcomes import Failure, JsonObject
from flightdeck_subjects.agents.loop.tools import MODEL_TOOLS
from flightdeck_subjects.agents.loop.turn import TurnResult
from flightdeck_subjects.contracts import FinalStatus
from flightdeck_subjects.errors import MissingExtraError, SubjectError, UnknownSubjectError

EXTRA_HINT: Final = (
    "the graph agent needs LangGraph, which is not installed: "
    "install the langgraph extra, flightdeck-subjects[langgraph]"
)

try:
    from langgraph.graph import END, START, StateGraph
    from langgraph.graph.state import CompiledStateGraph
except ImportError as error:  # the optional extra is absent
    raise MissingExtraError(EXTRA_HINT) from error

MODEL_NODE: Final = "model"
TOOLS_NODE: Final = "tools"
SUBJECTS: Final = tuple(MODEL_TOOLS)
"""One graph per tool server: refunds, catalog and calendar."""


class AgentState(TypedDict):
    messages: Annotated[list[JsonObject], operator.add]
    """The conversation, appended to by both nodes."""
    pending: tuple[ToolCallRequest, ...]
    """The tool calls of the last model turn."""
    calls: int
    """Model calls made so far."""
    final: FinalStatus | None


class ModelPort(Protocol):
    """``loop.model.ModelClient``."""

    async def complete(
        self, messages: Sequence[JsonObject], tools: Sequence[JsonObject]
    ) -> ModelTurn | Failure: ...


class TurnPort(Protocol):
    """``loop.turn.TurnRunner``."""

    async def run(self, requests: Sequence[ToolCallRequest]) -> TurnResult: ...


class BudgetPort(Protocol):
    """``loop.channel.CallBudget``."""

    @property
    def exhausted(self) -> bool: ...


type Update = Mapping[str, object]


class AgentNodes:
    """The two nodes and their routing, over the loop agent's model client and turn runner."""

    def __init__(
        self,
        model: ModelPort,
        turns: TurnPort,
        budget: BudgetPort,
        tools: Sequence[JsonObject],
        max_calls: int,
    ) -> None:
        self._model = model
        self._turns = turns
        self._budget = budget
        self._tools = list(tools)
        self.max_calls = max_calls

    async def model(self, state: AgentState) -> Update:
        if state["calls"] >= self.max_calls:
            return {"final": missing(f"model call limit of {self.max_calls} reached")}
        turn = await self._model.complete(state["messages"], self._tools)
        if isinstance(turn, Failure):
            return {"final": missing(f"model unavailable after retries: {turn.kind}")}
        update = {"messages": [turn.message], "calls": state["calls"] + 1, "pending": turn.tool_calls}
        if not turn.tool_calls:
            return {**update, "final": missing("the model stopped without calling final_status")}
        return update

    async def tools(self, state: AgentState) -> Update:
        result = await self._turns.run(state["pending"])
        final = result.final
        if final is None and self._budget.exhausted:
            final = missing("tool call budget exhausted")
        return {"messages": result.messages, "pending": (), "final": final}

    async def after_model(self, state: AgentState) -> str:
        return END if state["final"] is not None else TOOLS_NODE

    async def after_tools(self, state: AgentState) -> str:
        return END if state["final"] is not None else MODEL_NODE


type AgentGraph = CompiledStateGraph[AgentState, None, AgentState, AgentState]


def build_graph(subject: str, nodes: AgentNodes) -> AgentGraph:
    """The compiled graph for ``subject``'s agent, named ``<subject>-agent``."""
    if subject not in SUBJECTS:
        raise UnknownSubjectError(subject)
    graph = StateGraph(AgentState)
    graph.add_node(MODEL_NODE, nodes.model)
    graph.add_node(TOOLS_NODE, nodes.tools)
    graph.add_edge(START, MODEL_NODE)
    graph.add_conditional_edges(MODEL_NODE, nodes.after_model, [TOOLS_NODE, END])
    graph.add_conditional_edges(TOOLS_NODE, nodes.after_tools, [MODEL_NODE, END])
    return graph.compile(name=f"{subject}-agent")


def recursion_limit(max_calls: int) -> int:
    """LangGraph's step bound. A task takes at most ``2 * max_calls + 1`` steps (a model
    and a tools step per call, then the model step that finds the limit reached), and
    LangGraph stops with GraphRecursionError when the step count reaches the bound."""
    return 2 * max_calls + 2


def initial_state(messages: list[JsonObject]) -> AgentState:
    return {"messages": messages, "pending": (), "calls": 0, "final": None}


def final_of(state: Mapping[str, object]) -> FinalStatus:
    final = state.get("final")
    if not isinstance(final, FinalStatus):
        raise SubjectError("the graph stopped without a final status")
    return final
