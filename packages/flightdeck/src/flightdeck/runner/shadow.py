"""Shadow execution of the replayed prefix in replay-then-live (docs/ADR/0003, addendum
2026-12-20, shadow execution).

Until the first miss the cassette stage answers every tool request from the recording,
so the live tool server would otherwise never run the prefix: a branch would continue,
and the checker would judge, a state without the prefix's side effects. Here every
served tool request that reached the tool server when it was recorded is sent to the
live server too, and the live response is dropped: the agent keeps the recorded one,
so what it sees is unchanged. Requests a pre-commit fault answered when recorded never
reached the server then and are not sent now.

Shadow requests are not steps (the branch cassette never sees them), are not counted
as forwards and cannot start a branch: they go straight to the tool upstream, beside
the pipeline. The tool server keeps its own clock in its state and advances it per
call (I7), so replaying the request sequence reproduces its state.
"""

from __future__ import annotations

import logging

from flightdeck.contracts.ports import TrajectoryReader
from flightdeck.runner.observe import TrialIncidents
from flightdeck.runner.ports import FaultStageLike
from flightdeck_core.types import (
    Context,
    Decision,
    Frame,
    FrameKind,
    Interceptor,
    Redactor,
    Respond,
    Upstream,
)

logger = logging.getLogger(__name__)


class ShadowedCassette:
    """Wraps the tool channel's cassette stage: a served request is also run live."""

    __slots__ = ("_faults", "_incidents", "_inner", "_reader", "_redactor", "_upstream")

    def __init__(
        self,
        inner: Interceptor,
        reader: TrajectoryReader,
        upstream: Upstream,
        faults: FaultStageLike,
        redactor: Redactor,
        incidents: TrialIncidents,
    ) -> None:
        self._inner = inner
        self._reader = reader
        self._upstream = upstream
        self._faults = faults
        self._redactor = redactor
        self._incidents = incidents

    async def on_request(self, ctx: Context, frame: Frame) -> Decision:
        decision = await self._inner.on_request(ctx, frame)
        if isinstance(decision, Respond) and frame.kind is FrameKind.REQUEST:
            await self._shadow(ctx, frame, decision.frame)
        return decision

    async def on_response(self, ctx: Context, request: Frame, response: Frame) -> Frame:
        return await self._inner.on_response(ctx, request, response)

    async def _shadow(self, ctx: Context, request: Frame, served: Frame) -> None:
        record = self._reader.lookup(ctx.channel, ctx.request_key, ctx.occurrence)
        if record is None or not self._faults.reached_dependency(record.faults):
            return
        # The stage sees the redacted request; tool requests carry no secrets the agent
        # did not put there itself, and the recording holds the same redacted bytes.
        live = await self._upstream.forward(ctx, request)
        if record.faults or live is None:
            # A post-commit fault changed the recorded response: nothing to compare.
            return
        if self._redactor.redact_frame(live).body != served.body:
            self._incidents.shadow_mismatches += 1
            logger.warning(
                "shadow execution: step %d (%s) answered differently live than recorded",
                ctx.step_index,
                request.method,
            )


__all__ = ["ShadowedCassette"]
