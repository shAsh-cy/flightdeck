"""What the trial supervisor sees of a trial without trusting anyone else to tell it.

Divergences and infrastructure errors are noted where they are raised, because the
gateway and the tool proxy sit between them and the agent and may turn them into
HTTP or JSON-RPC errors. The supervisor then decides the verdict from these notes
rather than from whatever the agent made of the error (I5).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Final

import msgspec

from flightdeck.contracts.errors import (
    FlightdeckError,
    InfrastructureError,
    QuotaExhaustedError,
    ReplayDivergenceError,
)
from flightdeck_core.chatstream import is_event_stream, parse_stream, stream_usage
from flightdeck_core.types import (
    Channel,
    Context,
    ContextFactory,
    Decision,
    Direction,
    Exchanger,
    Forward,
    Frame,
    FrameKind,
    Interceptor,
    Redactor,
    Upstream,
)

TOOL_CALL: Final = "tools/call"
_MAX_REASON: Final = 240


class _Usage(msgspec.Struct, frozen=True):
    prompt_tokens: int = 0
    completion_tokens: int = 0


class _UsageBody(msgspec.Struct, frozen=True):
    usage: _Usage | None = None


_USAGE: Final = msgspec.json.Decoder(_UsageBody)


def usage_of(response: Frame | None) -> tuple[int, int]:
    """(prompt, completion) tokens a chat completion response reports; zeros if none.
    A streamed response reports them in its usage chunk (stream_options.include_usage)."""
    if response is None:
        return (0, 0)
    if is_event_stream(response.headers):
        return stream_usage(parse_stream(response.body)) or (0, 0)
    try:
        usage = _USAGE.decode(response.body).usage
    except (msgspec.DecodeError, msgspec.ValidationError):
        return (0, 0)
    return (0, 0) if usage is None else (usage.prompt_tokens, usage.completion_tokens)


def one_line(text: str) -> str:
    """A reason fit for one line of a table: first line, bounded length."""
    first = text.strip().splitlines()[0] if text.strip() else ""
    return first if len(first) <= _MAX_REASON else first[: _MAX_REASON - 3] + "..."


def describe(exc: BaseException) -> str:
    return one_line(f"{type(exc).__name__}: {exc}")


def describe_divergence(exc: ReplayDivergenceError) -> str:
    """The divergence with the parts of its diff a reader needs first: the channel and,
    when the request matched but its virtual time did not, both times."""
    text = describe(exc)
    channel = exc.diff.get("channel")
    if channel is not None:
        text += f" ({channel})"
    timing = exc.diff.get("timing")
    if isinstance(timing, dict):
        recorded, replayed = timing.get("recorded_vt_ms"), timing.get("actual_vt_ms")
        text += f"; virtual time recorded {recorded} ms, replayed {replayed} ms"
    return text


def redact_text(redactor: Redactor, text: str) -> str:
    """Run free text (an error message, a log line) through the frame redactor, so the
    same rules that keep secrets out of cassettes keep them out of the run store and logs."""
    frame = Frame(
        channel=Channel.TOOL,
        direction=Direction.TO_CLIENT,
        kind=FrameKind.UNKNOWN,
        body=text.encode("utf-8", errors="replace"),
    )
    redacted = redactor.redact_frame(frame)
    return text if redacted is frame else redacted.body.decode("utf-8", errors="replace")


@dataclass(slots=True)
class TrialIncidents:
    """The first error of each kind seen during one trial."""

    divergence: ReplayDivergenceError | None = None
    infrastructure: InfrastructureError | None = None
    quota: QuotaExhaustedError | None = None
    internal: Exception | None = None
    """An exception that is not a FlightdeckError, raised inside Flightdeck's side of an
    exchange (a stage, an adapter, the simulated model): a bug, never the agent's fault."""

    shadow_mismatches: int = 0
    """Replay-then-live shadow executions whose live response differed from the recorded
    one (runner.shadow). Counted, not fatal; 0 when the tool server is deterministic (I7)."""

    def note_internal(self, exc: Exception) -> None:
        if self.internal is None:
            self.internal = exc

    def note(self, exc: BaseException) -> None:
        if isinstance(exc, ReplayDivergenceError) and self.divergence is None:
            self.divergence = exc
        elif isinstance(exc, QuotaExhaustedError) and self.quota is None:
            self.quota = exc
        elif isinstance(exc, InfrastructureError) and self.infrastructure is None:
            self.infrastructure = exc


@dataclass(slots=True)
class ExchangeLog:
    """Contexts of every exchange (both channels) and what the agent was told it cost."""

    contexts: list[Context] = field(default_factory=list)
    tool_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0

    def observe(self, channel: Channel, request: Frame, response: Frame | None) -> None:
        if channel is Channel.TOOL and request.method == TOOL_CALL:
            self.tool_calls += 1
        if channel is Channel.MODEL:
            prompt, completion = usage_of(response)
            self.prompt_tokens += prompt
            self.completion_tokens += completion

    def ordered(self) -> list[Context]:
        return sorted(self.contexts, key=lambda ctx: ctx.step_index)


@dataclass(slots=True)
class ForwardMeter:
    """Requests that reached a real dependency, and the tokens the provider reported."""

    forwards: int = 0
    tokens: int = 0


class ObservedExchanger:
    """Wraps a channel's pipeline: records contexts, usage and incidents, changes nothing."""

    __slots__ = ("_channel", "_incidents", "_inner", "_log")

    def __init__(
        self, inner: Exchanger, channel: Channel, log: ExchangeLog, incidents: TrialIncidents
    ) -> None:
        self._inner = inner
        self._channel = channel
        self._log = log
        self._incidents = incidents

    async def exchange(self, request: Frame, context_for: ContextFactory) -> Frame | None:
        async def capture(frame: Frame) -> Context:
            ctx = await context_for(frame)
            self._log.contexts.append(ctx)
            return ctx

        try:
            response = await self._inner.exchange(request, capture)
        except FlightdeckError as exc:
            self._incidents.note(exc)
            raise
        except Exception as exc:
            # Noted and re-raised: the agent may see it as its own exception, and
            # the supervisor must still tell a Flightdeck bug from an agent failure.
            self._incidents.note_internal(exc)
            raise
        self._log.observe(self._channel, request, response)
        return response


class MeteredUpstream:
    """Wraps an upstream: counts forwarded requests and notes infrastructure and quota
    errors. Notifications are passed on but not counted: they have no response, so
    forwarding one never runs a dependency live."""

    __slots__ = ("_incidents", "_inner", "_meter")

    def __init__(self, inner: Upstream, meter: ForwardMeter, incidents: TrialIncidents) -> None:
        self._inner = inner
        self._meter = meter
        self._incidents = incidents

    async def forward(self, ctx: Context, request: Frame) -> Frame | None:
        if request.kind is FrameKind.REQUEST:
            self._meter.forwards += 1
        try:
            response = await self._inner.forward(ctx, request)
        except FlightdeckError as exc:
            self._incidents.note(exc)
            raise
        self._meter.tokens += sum(usage_of(response))
        return response


@dataclass(slots=True)
class BranchFlag:
    """Set once the cassette stage forwards a request: the trial went live."""

    live: bool = False


class BranchWatch:
    """Wraps the cassette stage and notes when it forwards a request.

    In replay-then-live that is the branch: until then every request was answered
    from the recording, and the recorded outcome is the trial's outcome. Frames
    without a response are forwarded without going live, so they are not counted.
    """

    __slots__ = ("_flag", "_inner")

    def __init__(self, inner: Interceptor, flag: BranchFlag) -> None:
        self._inner = inner
        self._flag = flag

    async def on_request(self, ctx: Context, frame: Frame) -> Decision:
        decision = await self._inner.on_request(ctx, frame)
        if isinstance(decision, Forward) and frame.kind is FrameKind.REQUEST:
            self._flag.live = True
        return decision

    async def on_response(self, ctx: Context, request: Frame, response: Frame) -> Frame:
        return await self._inner.on_response(ctx, request, response)


__all__ = [
    "BranchFlag",
    "BranchWatch",
    "ExchangeLog",
    "ForwardMeter",
    "MeteredUpstream",
    "ObservedExchanger",
    "TrialIncidents",
    "describe",
    "one_line",
    "redact_text",
    "usage_of",
]
