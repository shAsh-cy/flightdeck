"""The fault stage: one Interceptor per trial per channel, in the pipeline's ``faults`` slot."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from types import MappingProxyType

import msgspec

from flightdeck.contracts.faultplan import Persistence
from flightdeck.contracts.ports import Clock
from flightdeck.faults.model_ops import model_operators
from flightdeck.faults.operators import Exchange, OperatorTable
from flightdeck.faults.params import float_param
from flightdeck.faults.schedule import RuleSchedule
from flightdeck.faults.targets import ModelTargets, TargetPolicy, ToolTargets
from flightdeck.faults.tool_ops import tool_operators
from flightdeck_core.types import FORWARD, Channel, Context, Decision, Fail, Frame, InjectedFault

__all__ = ["FaultStage", "ServedExchange"]

_RATE_LIMIT = "rate_limit"


@dataclass(frozen=True, slots=True)
class _Pending:
    """What on_request decided for an eligible request, kept until its response."""

    fault: InjectedFault | None
    drawn: bool
    """True if the schedule produced the fault (it may open windows and persist);
    False for a re-application of a window or a permanent fault."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ServedExchange:
    """A request that replay answered from the recording, as the fault stage sees it.

    The cassette stage sits before the fault stage, so a served request never reaches
    ``on_request``; FaultStage.observe_served replays its effect on the stage's state."""

    key: str
    occurrence: int
    request: Frame
    response: Frame | None
    faults: Sequence[InjectedFault]
    """The faults recorded on the step."""


class _Ordinals:
    """Per target, the ordinal of each distinct request key in arrival order (ADR 0004)."""

    __slots__ = ("_by_target",)

    def __init__(self) -> None:
        self._by_target: dict[str, dict[str, int]] = {}

    def of(self, target: str, key: str) -> int:
        keys = self._by_target.setdefault(target, {})
        # A retry of the same key keeps its ordinal; only the attempt grows.
        return keys.setdefault(key, len(keys))


class FaultStage:
    """Injects the schedule's faults for one trial on one channel.

    State kept here, never in the schedule: per-target ordinals, permanent faults,
    rate-limit windows, faults waiting for their response, and per-key response
    history for stale_read. Every method runs without awaiting, so concurrent
    exchanges on one event loop cannot interleave inside it.
    """

    def __init__(
        self,
        schedule: RuleSchedule,
        clock: Clock,
        channel: Channel,
        eligible: Iterable[str],
        *,
        operators: OperatorTable | None = None,
    ) -> None:
        self._schedule = schedule
        self._clock = clock
        self._channel = channel
        self._targets: TargetPolicy = (
            ToolTargets(frozenset(eligible)) if channel is Channel.TOOL else ModelTargets()
        )
        default = tool_operators(clock) if channel is Channel.TOOL else model_operators(clock)
        self._operators = operators or default
        self._ordinals = _Ordinals()
        self._permanent: dict[str, InjectedFault] = {}
        self._windows: dict[str, tuple[int, InjectedFault]] = {}
        self._pending: dict[tuple[str, int], _Pending] = {}
        self._history: dict[str, dict[int, Frame]] = {}

    async def on_request(self, ctx: Context, frame: Frame) -> Decision:
        target = self._targets.target(frame)
        if target is None:
            return FORWARD
        ordinal = self._ordinals.of(target, ctx.request_key)
        pending = self._choose(target, ordinal, ctx.occurrence)
        fault = pending.fault
        if fault is not None and self._operators.is_pre_commit(fault.operator):
            if pending.drawn:
                self._fired(fault)
            return Fail(fault)
        self._pending[(ctx.request_key, ctx.occurrence)] = pending
        return FORWARD

    async def on_response(self, ctx: Context, request: Frame, response: Frame) -> Frame:
        pending = self._pending.pop((ctx.request_key, ctx.occurrence), None)
        if pending is None:
            return response
        history = self._history.setdefault(ctx.request_key, {})
        exchange = Exchange(request, response, ctx.occurrence, MappingProxyType(history))
        result = self._apply(pending, exchange)
        # Stale reads serve what the dependency really said, so history keeps the
        # untouched response.
        history[ctx.occurrence] = response
        return result

    def reached_dependency(self, faults: Sequence[InjectedFault]) -> bool:
        """Whether a step recorded with ``faults`` was sent to the dependency: False when a
        pre-commit operator of this channel answered in its place (docs/FAULTS.md)."""
        return not any(
            f.channel is self._channel and self._operators.is_pre_commit(f.operator) for f in faults
        )

    def observe_served(self, served: ServedExchange) -> None:
        """Account for a request the cassette stage answered from the recording.

        In a replay-then-live branch the live suffix must face the faults it would face
        in a fully live trial (ADR 0004): ordinals continue from the replayed prefix,
        permanent faults and rate-limit windows opened there stay in force, and stale
        reads see the prefix's responses. The decision is taken again, which gives the
        recorded one because the prefix matched exactly; whether a post-commit operator
        applied is read from the faults recorded on the step. A response a fault changed
        is not kept for stale reads: the untouched one was never recorded.
        """
        target = self._targets.target(served.request)
        if target is None:
            return
        ordinal = self._ordinals.of(target, served.key)
        pending = self._choose(target, ordinal, served.occurrence)
        fault = pending.fault
        if fault is not None and self._operators.is_pre_commit(fault.operator):
            if pending.drawn:
                self._fired(fault)
            return
        applied = fault is not None and any(_same_rule(fault, f) for f in served.faults)
        if fault is not None and applied and pending.drawn:
            self._fired(fault)
        if not applied and served.response is not None:
            self._history.setdefault(served.key, {})[served.occurrence] = served.response

    def _apply(self, pending: _Pending, exchange: Exchange) -> Frame:
        fault = pending.fault
        if fault is None:
            return exchange.response
        changed = self._operators.respond[fault.operator].apply(exchange, fault)
        if changed is None:
            return exchange.response
        if pending.drawn:
            self._fired(fault)
        return msgspec.structs.replace(changed, faults=(*changed.faults, fault))

    def _choose(self, target: str, ordinal: int, attempt: int) -> _Pending:
        window = self._windows.get(target)
        standing = None
        if window is not None and self._clock.now_ms() < window[0]:
            standing = window[1]
        if standing is None:
            standing = self._permanent.get(target)
        if standing is not None:
            return _Pending(msgspec.structs.replace(standing, ordinal=ordinal, attempt=attempt), drawn=False)
        fault = self._schedule.decide(
            channel=self._channel, target=target, ordinal=ordinal, attempt=attempt, eligible=True
        )
        return _Pending(fault, drawn=True)

    def _fired(self, fault: InjectedFault) -> None:
        """A drawn fault took effect: open its rate-limit window and remember it if permanent."""
        if fault.operator == _RATE_LIMIT:
            seconds = float_param(fault, "retry_after_s")
            self._windows[fault.target] = (self._clock.now_ms() + round(seconds * 1000), fault)
        if self._schedule.persistence(fault.rule) is Persistence.PERMANENT:
            self._permanent.setdefault(fault.target, fault)


def _same_rule(fault: InjectedFault, recorded: InjectedFault) -> bool:
    return (fault.channel, fault.operator, fault.rule) == (recorded.channel, recorded.operator, recorded.rule)
