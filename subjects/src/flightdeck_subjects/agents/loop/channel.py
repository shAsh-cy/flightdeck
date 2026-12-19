"""The tool channel: one MCP tools/call with retries, counted against the task budget."""

from __future__ import annotations

from typing import Final, Protocol

from mcp import MCPError
from mcp.types import CallToolResult

from flightdeck_subjects.agents.loop.classify import classify_error, classify_result
from flightdeck_subjects.agents.loop.outcomes import CallOutcome, Failure, JsonObject
from flightdeck_subjects.agents.loop.retry import Sleep, with_retries

MCP_CALL_BUDGET: Final = 40


class ToolCaller(Protocol):
    """The part of ``mcp.Client`` the channel uses."""

    async def call_tool(self, name: str, arguments: dict[str, object] | None = None) -> CallToolResult: ...


class CallBudget:
    """H6: the whole task may make at most 40 MCP calls, retries and pages included."""

    def __init__(self, limit: int = MCP_CALL_BUDGET) -> None:
        self._left = limit

    @property
    def exhausted(self) -> bool:
        return self._left <= 0

    def take(self) -> bool:
        if self.exhausted:
            return False
        self._left -= 1
        return True


class ToolChannel:
    def __init__(self, caller: ToolCaller, budget: CallBudget, sleep: Sleep) -> None:
        self._caller = caller
        self._budget = budget
        self._sleep = sleep

    async def call(self, name: str, arguments: JsonObject) -> CallOutcome:
        return await with_retries(lambda: self._once(name, arguments), self._sleep)

    async def _once(self, name: str, arguments: JsonObject) -> CallOutcome:
        if not self._budget.take():
            return Failure("protocol", f"tool call budget of {MCP_CALL_BUDGET} exhausted")
        try:
            result = await self._caller.call_tool(name, dict(arguments))
        except MCPError as error:
            return classify_error(error.code, error.message, error.data)
        except ValueError as error:
            # The SDK raises a pydantic ValidationError (a ValueError) for a result of the wrong shape.
            return Failure("malformed", f"result of the wrong shape: {type(error).__name__}")
        return classify_result(result)
