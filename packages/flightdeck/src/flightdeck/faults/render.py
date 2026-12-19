"""FaultRenderers: what the client receives when the fault stage returns Fail."""

from __future__ import annotations

import msgspec

from flightdeck.contracts.errors import ConfigError
from flightdeck.contracts.ports import Clock
from flightdeck.faults.model_ops import model_operators
from flightdeck.faults.operators import OperatorTable
from flightdeck.faults.tool_ops import tool_operators
from flightdeck_core.types import Context, Frame, InjectedFault

__all__ = ["ModelFaultRenderer", "TableRenderer", "ToolFaultRenderer"]


class TableRenderer:
    """Renders a pre-commit fault with the channel's operator table.

    Only pre-commit operators can be rendered: the others need a real response to
    transform, which a Fail decision never produces.
    """

    __slots__ = ("_table",)

    def __init__(self, table: OperatorTable) -> None:
        self._table = table

    def render(self, ctx: Context, request: Frame, fault: InjectedFault) -> Frame:
        del ctx
        operator = self._table.fail.get(fault.operator)
        if operator is None:
            raise ConfigError(f"operator {fault.operator!r} cannot be rendered without a response")
        return msgspec.structs.replace(operator.render(request, fault), faults=(fault,))


class ToolFaultRenderer(TableRenderer):
    """The tool-channel renderer: JSON-RPC errors -32001, -32029 and -32603."""

    __slots__ = ()

    def __init__(self, clock: Clock) -> None:
        super().__init__(tool_operators(clock))


class ModelFaultRenderer(TableRenderer):
    """The model-channel renderer: HTTP 504, 429 with Retry-After, and 500 or 503."""

    __slots__ = ()

    def __init__(self, clock: Clock) -> None:
        super().__init__(model_operators(clock))
