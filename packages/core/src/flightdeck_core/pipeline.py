"""The stage pipeline (docs/contracts/interceptor.md section 3).

A Pipeline turns one request frame into one response frame, or None for
notifications. It owns the ordering guarantees of section 3.2 and the
redaction placement of section 3.3 (ADR 0002); stages only decide.
"""

from __future__ import annotations

from collections.abc import Sequence
from itertools import pairwise
from typing import Final, assert_never

from flightdeck_core.errors import PipelineConfigError
from flightdeck_core.types import (
    FORWARD,
    SLOT_ORDER,
    Context,
    ContextFactory,
    Decision,
    Fail,
    FaultRenderer,
    Forward,
    Frame,
    Interceptor,
    Redactor,
    Respond,
    Upstream,
)

__all__ = ["STAGE_SLOTS", "NoopPolicyStage", "Pipeline"]

STAGE_SLOTS: Final[tuple[str, ...]] = tuple(slot for slot in SLOT_ORDER if slot != "redaction")
"""Slots that hold Interceptor stages. The redaction slot holds the Redactor,
which is a pipeline-level transform rather than a stage (ADR 0002)."""

_REQUIRED_SLOT: Final = "policy"


class NoopPolicyStage:
    """Occupant of the reserved ``policy`` slot: forwards everything, changes nothing."""

    __slots__ = ()

    # Parameters are fixed by the Interceptor protocol even where unused.
    async def on_request(self, ctx: Context, frame: Frame) -> Decision:  # noqa: ARG002
        return FORWARD

    async def on_response(self, ctx: Context, request: Frame, response: Frame) -> Frame:  # noqa: ARG002
        return response


def _validate(stages: Sequence[tuple[str, Interceptor]]) -> tuple[Interceptor, ...]:
    names = [name for name, _ in stages]
    unknown = [name for name in names if name not in STAGE_SLOTS]
    if unknown:
        raise PipelineConfigError(f"unknown stage slots {unknown}; stage slots are {list(STAGE_SLOTS)}")
    positions = [STAGE_SLOTS.index(name) for name in names]
    if any(later <= earlier for earlier, later in pairwise(positions)):
        raise PipelineConfigError(
            f"stage slots {names} must be distinct and in the order {list(STAGE_SLOTS)}"
        )
    if _REQUIRED_SLOT not in names:
        raise PipelineConfigError("the policy slot must be filled (use NoopPolicyStage)")
    return tuple(stage for _, stage in stages)


class Pipeline:
    """Runs a request through the stages and, if all of them forward, upstream.

    Implements the Exchanger protocol. ``stages`` are (slot, stage) pairs in
    slot order; ``policy`` is mandatory and ``redaction`` is not a stage slot.
    """

    __slots__ = ("_redactor", "_renderer", "_stages", "_upstream")

    def __init__(
        self,
        stages: Sequence[tuple[str, Interceptor]],
        redactor: Redactor,
        upstream: Upstream,
        renderer: FaultRenderer,
    ) -> None:
        self._stages = _validate(stages)
        self._redactor = redactor
        self._upstream = upstream
        self._renderer = renderer

    async def _decide(self, ctx: Context, request: Frame) -> tuple[Decision, int]:
        """The first non-Forward decision and how many stages forwarded before it."""
        for index, stage in enumerate(self._stages):
            decision = await stage.on_request(ctx, request)
            if not isinstance(decision, Forward):
                return decision, index
        return FORWARD, len(self._stages)

    async def _answer(
        self, ctx: Context, request: Frame, redacted: Frame, decision: Decision
    ) -> Frame | None:
        """The response for ``decision`` as it enters the pipeline, before redaction."""
        match decision:
            case Forward():
                # Upstream gets the original bytes so a live dependency is unaffected.
                return await self._upstream.forward(ctx, request)
            case Respond(frame=frame):
                return frame
            case Fail(fault=fault):
                return self._renderer.render(ctx, redacted, fault)
            case _:  # pragma: no cover - Decision is a closed union
                assert_never(decision)

    async def exchange(self, request: Frame, context_for: ContextFactory) -> Frame | None:
        """Redact, build the Context, run the stages, forward, and return the redacted response."""
        redacted = self._redactor.redact_frame(request)
        ctx = await context_for(redacted)
        decision, forwarded = await self._decide(ctx, redacted)
        response = await self._answer(ctx, request, redacted, decision)
        if response is None:
            return None
        response = self._redactor.redact_frame(response)
        for stage in reversed(self._stages[:forwarded]):
            response = await stage.on_response(ctx, redacted, response)
        return response
