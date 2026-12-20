"""Contract types for the Flightdeck interceptor core.

This module is a contract. Its shapes are documented language-neutrally in
docs/contracts/interceptor.md and exercised by the fixtures under
contracts/fixtures/. Change it only together with both of those.

Everything here is a value or a Protocol. There is no behaviour beyond trivial
constructors, so other packages (and a future Provenance Gate) can depend on
these names without depending on any implementation.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import Final, Protocol, runtime_checkable

import msgspec

__all__ = [
    "EMPTY_LABELS",
    "FORWARD",
    "SLOT_ORDER",
    "Channel",
    "Context",
    "Decision",
    "Direction",
    "Era",
    "Exchanger",
    "Fail",
    "FaultRenderer",
    "Forward",
    "Frame",
    "FrameKind",
    "Header",
    "InjectedFault",
    "Interceptor",
    "JsonValue",
    "Redactor",
    "Respond",
    "Transport",
    "Upstream",
]

type JsonValue = bool | int | float | str | list[JsonValue] | dict[str, JsonValue] | None
"""Any value that JSON can represent."""

type Header = tuple[str, str]
"""One HTTP header as (lower-case name, value)."""


class Channel(StrEnum):
    """Which dependency of the agent a frame travels to."""

    MODEL = "model"
    """OpenAI-compatible Chat Completions over HTTP."""
    TOOL = "tool"
    """MCP, either protocol era."""


class Era(StrEnum):
    """The protocol revision a frame belongs to."""

    MCP_2025_11_25 = "2025-11-25"
    """Stateful MCP: initialize/initialized handshake, then a session."""
    MCP_2026_07_28 = "2026-07-28"
    """Stateless MCP: no handshake; every request carries protocol metadata in _meta."""
    OPENAI_CHAT = "openai-chat"
    """The model channel. Not an MCP era; present so Context.era is never empty."""


class Direction(StrEnum):
    """Which way a frame travels."""

    TO_UPSTREAM = "to_upstream"
    """From the agent (client) towards the model API or tool server."""
    TO_CLIENT = "to_client"
    """From the model API or tool server back to the agent."""


class FrameKind(StrEnum):
    """What a frame is, as far as framing can tell without understanding its method."""

    REQUEST = "request"
    """JSON-RPC request with an id, or an HTTP request."""
    RESPONSE = "response"
    """JSON-RPC result or error, or an HTTP response."""
    NOTIFICATION = "notification"
    """JSON-RPC message with a method and no id. Has no response."""
    UNKNOWN = "unknown"
    """Anything framing could not classify. Forwarded unchanged and recorded."""


class InjectedFault(msgspec.Struct, frozen=True, kw_only=True):
    """A fault that Flightdeck injected, with the coordinates that produced it.

    Recorded in the cassette next to the frame it affected, so replay can
    re-apply it exactly and the UI can mark it.
    """

    operator: str
    """Operator name from the fault plan, for example "timeout_after_commit"."""
    channel: Channel
    target: str
    """Tool name on the tool channel, model id on the model channel."""
    params: dict[str, object] = msgspec.field(default_factory=dict)
    """Operator parameters exactly as declared in the fault plan. Values are JSON
    values (see JsonValue); typed as object because msgspec cannot introspect the
    recursive alias."""
    rule: int = 0
    """Index of the fault plan rule that fired."""
    ordinal: int = 0
    """How many distinct requests to this target preceded this one in the trial."""
    attempt: int = 0
    """Occurrence index of this exact request key (0 for the first send)."""
    draw: float = 0.0
    """The uniform draw in [0, 1) that decided the fault. Kept for audit."""


class Frame(msgspec.Struct, frozen=True, kw_only=True):
    """One message on one channel, as bytes plus the little framing knows about it.

    ``body`` is exactly what was read from the wire. Stages that do not modify a
    frame must pass the same object on, so the forwarded bytes are the recorded
    bytes (invariant I10).
    """

    channel: Channel
    direction: Direction
    kind: FrameKind
    body: bytes
    """The raw message bytes. For MCP stdio: one line without its trailing newline.
    For MCP Streamable HTTP: the POST body, or the data of the event that carried the
    response. For the model channel: the request or response body."""
    method: str | None = None
    """JSON-RPC method, or for HTTP requests "<VERB> <path>", for example
    "POST /v1/chat/completions". None for responses."""
    status: int | None = None
    """HTTP status code on responses that came over HTTP (the model channel, and the
    tool channel over Streamable HTTP). None for stdio and for rendered tool faults."""
    headers: tuple[Header, ...] = ()
    """Allow-listed HTTP headers only (see docs/contracts/interceptor.md). Never
    authorization or cookies: the gateway drops them before a Frame exists."""
    faults: tuple[InjectedFault, ...] = ()
    """Faults applied to produce this frame. Empty for frames Flightdeck did not touch."""


def _empty_labels() -> Mapping[str, str]:
    return EMPTY_LABELS


EMPTY_LABELS: Final[Mapping[str, str]] = MappingProxyType({})
"""The only value Flightdeck ever passes as Context.labels."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Context:
    """Per-exchange coordinates handed to every stage.

    Built by the session that owns the trajectory, once per request, before the
    pipeline runs. Stages must treat it as read-only.
    """

    channel: Channel
    era: Era
    run_id: str
    task_id: str
    trial_index: int
    step_index: int
    """Zero-based index of this exchange in the trajectory, across both channels."""
    virtual_time_ms: int
    """Trial virtual clock at the moment the request entered the pipeline."""
    request_key: str = ""
    """sha256 hex of channel, NUL, canonical(normalise(redacted request)). Empty
    for frames that have no key (responses, unknown frames)."""
    occurrence: int = 0
    """How many earlier requests in this trajectory had the same request_key."""
    labels: Mapping[str, str] = field(default_factory=_empty_labels)
    """RESERVED for Provenance Gate taint labels. Placeholder value: Flightdeck
    always passes EMPTY_LABELS and no Flightdeck behaviour depends on it."""


class Forward(msgspec.Struct, frozen=True, tag="forward"):
    """Let the request continue to the next stage, and finally upstream."""


class Respond(msgspec.Struct, frozen=True, tag="respond"):
    """Answer the request with this frame. Later stages and upstream are skipped."""

    frame: Frame


class Fail(msgspec.Struct, frozen=True, tag="fail"):
    """Answer the request with this fault, rendered by the channel's FaultRenderer.

    Later stages and upstream are skipped: the request never reaches the
    dependency. Faults that need the request to reach upstream (for example
    timeout_after_commit) are applied in on_response instead.
    """

    fault: InjectedFault


type Decision = Forward | Respond | Fail
"""What a stage wants done with a request. The first non-Forward decision wins."""

FORWARD: Final[Forward] = Forward()
"""Shared instance; Forward carries no data."""

SLOT_ORDER: Final[tuple[str, ...]] = ("redaction", "policy", "cassette", "faults")
"""Named pipeline slots in request order. ``policy`` is the Provenance Gate
placeholder; Flightdeck fills it with NoopPolicyStage."""


@runtime_checkable
class Interceptor(Protocol):
    """A pipeline stage.

    Request path: stages run in slot order. The first stage that returns Respond
    or Fail ends the request path; later stages are not consulted.

    Response path: on_response runs in reverse order for every stage that
    returned Forward for this request, and only for those. The value it returns
    is what the next stage (and finally the client) receives. A stage that does
    not change the response must return the same object it was given.
    """

    async def on_request(self, ctx: Context, frame: Frame) -> Decision:
        """Decide what happens to a request. Must not mutate ``frame``."""
        ...

    async def on_response(self, ctx: Context, request: Frame, response: Frame) -> Frame:
        """Observe or transform a response on its way back to the client."""
        ...


@runtime_checkable
class Redactor(Protocol):
    """Removes secrets from frames before any stage after the redaction slot sees them.

    Implementations must be deterministic and idempotent: redact(redact(f)) is
    redact(f). When nothing matches they must return the same object.
    """

    def redact_frame(self, frame: Frame) -> Frame:
        """Return ``frame`` with every secret replaced by its placeholder."""
        ...


@runtime_checkable
class Upstream(Protocol):
    """Where Forwarded requests finally go: a tool server or a model provider."""

    async def forward(self, ctx: Context, request: Frame) -> Frame | None:
        """Send ``request`` and return its response, or None for notifications."""
        ...


@runtime_checkable
class FaultRenderer(Protocol):
    """Turns a Fail decision into the frame the client receives, per channel."""

    def render(self, ctx: Context, request: Frame, fault: InjectedFault) -> Frame:
        """Build the response frame that represents ``fault`` for ``request``."""
        ...


@runtime_checkable
class Transport(Protocol):
    """A bidirectional stream of whole messages as bytes.

    For MCP stdio a message is one line without its newline. A transport never
    parses or re-encodes what it carries.
    """

    async def read_message(self) -> bytes | None:
        """Return the next message, or None at end of stream."""
        ...

    async def write_message(self, message: bytes) -> None:
        """Write one whole message."""
        ...

    async def aclose(self) -> None:
        """Close both directions. Idempotent."""
        ...


type ContextFactory = Callable[[Frame], Awaitable[Context]]
"""Builds the Context for a request from its *redacted* form (the request key is
computed over redacted bytes). Supplied by the session that owns the trajectory."""


@runtime_checkable
class Exchanger(Protocol):
    """A pipeline as the session sees it: one request in, one response (or None) out."""

    async def exchange(self, request: Frame, context_for: ContextFactory) -> Frame | None:
        """Redact ``request``, build its Context with ``context_for``, run the stages,
        forward if every stage forwarded, and return the (redacted) response. None for
        notifications."""
        ...
