"""Request normalisation: the value a request key is computed over.

Each channel has a declared, versioned rule set. A rule removes one field that
legitimately differs between a recording and a faithful replay (a JSON-RPC id,
a client version, a progress token, a per-user tag). Rules never touch message
content, tool arguments, tool schemas, the model name, temperature or seed: a
change to any of those is a change in behaviour and must change the key.

Bodies are decoded once. A body that is not valid JSON is hashed as
``{"raw_b64": <base64 of the bytes>}``, so it matches only identical bytes.
"""

from __future__ import annotations

import base64
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final

import msgspec

from flightdeck_core.types import Channel, Frame

__all__ = [
    "NORMALISATION_RULES",
    "NORM_MODEL_V1",
    "NORM_TOOL_V1",
    "RULE_SETS",
    "DropField",
    "RuleSet",
    "decode_body",
    "normalise",
]

_DECODER: Final = msgspec.json.Decoder()


@dataclass(frozen=True, slots=True)
class DropField:
    """Remove the member at ``path`` (object keys from the top of the body).

    With ``when_method`` set, only when the body's JSON-RPC ``method`` equals it.
    """

    path: tuple[str, ...]
    reason: str
    when_method: str | None = None


@dataclass(frozen=True, slots=True)
class RuleSet:
    """One channel's normalisation rules.

    ``include_method`` adds the frame's method (for HTTP, "<VERB> <path>") to the
    hashed value, for channels where the method is not part of the body.
    """

    id: str
    channel: Channel
    drops: tuple[DropField, ...]
    include_method: bool

    def apply(self, value: object) -> object:
        """``value`` without the dropped fields. Never mutates ``value``; returns it
        unchanged (the same object) when no rule applies."""
        method = value.get("method") if isinstance(value, dict) else None
        for rule in self.drops:
            if rule.when_method is None or rule.when_method == method:
                value = _without(value, rule.path)
        return value


NORM_TOOL_V1: Final[RuleSet] = RuleSet(
    id="norm-tool-v1",
    channel=Channel.TOOL,
    include_method=False,
    drops=(
        DropField(("id",), "JSON-RPC ids are chosen by the client and need not repeat"),
        DropField(
            ("params", "_meta", "io.modelcontextprotocol/clientInfo", "version"),
            "a client upgrade must not invalidate recordings (stateless era)",
        ),
        DropField(
            ("params", "clientInfo", "version"),
            "a client upgrade must not invalidate recordings (stateful handshake)",
            when_method="initialize",
        ),
        DropField(("params", "_meta", "progressToken"), "progress tokens are chosen per call"),
    ),
)

NORM_MODEL_V1: Final[RuleSet] = RuleSet(
    id="norm-model-v1",
    channel=Channel.MODEL,
    include_method=True,
    drops=(
        DropField(("user",), "an end-user tag, not part of the prompt"),
        DropField(("metadata",), "stored-completion tags, not part of the prompt"),
    ),
)

RULE_SETS: Final[Mapping[Channel, RuleSet]] = MappingProxyType(
    {Channel.TOOL: NORM_TOOL_V1, Channel.MODEL: NORM_MODEL_V1}
)

NORMALISATION_RULES: Final[str] = f"{NORM_TOOL_V1.id}+{NORM_MODEL_V1.id}"
"""The value for Manifest.normalisation_rules."""


def decode_body(body: bytes) -> object:
    """The body as a JSON value, or ``{"raw_b64": ...}`` when it is not valid JSON."""
    try:
        value: object = _DECODER.decode(body)
    except (msgspec.DecodeError, RecursionError):
        return {"raw_b64": base64.b64encode(body).decode("ascii")}
    return value


def normalise(channel: Channel, frame: Frame) -> object:
    """The JSON value whose canonical form is hashed into ``frame``'s request key."""
    rules = RULE_SETS[channel]
    value = rules.apply(decode_body(frame.body))
    if rules.include_method:
        return {"method": frame.method, "body": value}
    return value


def _without(value: object, path: tuple[str, ...]) -> object:
    """``value`` with the member at ``path`` removed, copying only the objects on
    the path. The same object when the path does not exist."""
    if not isinstance(value, dict) or path[0] not in value:
        return value
    head, rest = path[0], path[1:]
    copy = dict(value)
    if not rest:
        del copy[head]
        return copy
    child = _without(value[head], rest)
    if child is value[head]:
        return value
    copy[head] = child
    return copy
