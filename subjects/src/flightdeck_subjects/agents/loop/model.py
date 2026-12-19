"""The model channel: OpenAI-compatible Chat Completions over httpx.

HTTP 429 and 5xx go through the shared retry policy (H3, H4). A response cut by
``finish_reason: "length"`` is sent again once, unchanged.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

import httpx

from flightdeck_subjects.agents.loop.outcomes import ErrorKind, Failure, JsonObject
from flightdeck_subjects.agents.loop.retry import Sleep, with_retries
from flightdeck_subjects.errors import ModelProtocolError

GATEWAY_TIMEOUT: Final = 504


@dataclass(frozen=True, slots=True)
class ToolCallRequest:
    id: str
    name: str
    arguments: str


@dataclass(frozen=True, slots=True)
class ModelTurn:
    message: JsonObject
    """The assistant message, as it goes back into the conversation."""
    tool_calls: tuple[ToolCallRequest, ...]
    finish_reason: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelSettings:
    model: str
    temperature: float = 0.0
    seed: int = 0
    extra_body: Mapping[str, object] = field(default_factory=dict)


def http_failure(response: httpx.Response) -> Failure | None:
    status = response.status_code
    if status == httpx.codes.TOO_MANY_REQUESTS:
        return Failure("rate_limit", "model rate limited", _retry_after(response.headers.get("retry-after")))
    if status >= httpx.codes.INTERNAL_SERVER_ERROR:
        kind: ErrorKind = "timeout" if status == GATEWAY_TIMEOUT else "server_error"
        return Failure(kind, f"model returned HTTP {status}")
    if not response.is_success:
        raise ModelProtocolError(f"model returned HTTP {status}: {response.text[:200]}")
    return None


def _retry_after(header: str | None) -> float | None:
    try:
        return float(header) if header is not None else None
    except ValueError:
        return None


def _tool_call(raw: object) -> ToolCallRequest:
    if not isinstance(raw, dict) or not isinstance(raw.get("function"), dict):
        raise ModelProtocolError("tool call without a function")
    function: dict[str, object] = raw["function"]
    return ToolCallRequest(
        str(raw.get("id", "")), str(function.get("name", "")), str(function.get("arguments", ""))
    )


def _message(body: object) -> tuple[dict[str, object], str | None]:
    choices = body.get("choices") if isinstance(body, dict) else None
    choice = choices[0] if isinstance(choices, list) and choices else None
    message = choice.get("message") if isinstance(choice, dict) else None
    if not isinstance(choice, dict) or not isinstance(message, dict):
        raise ModelProtocolError("not a chat.completion body")
    finish_reason = choice.get("finish_reason")
    return message, finish_reason if isinstance(finish_reason, str) else None


def parse_turn(body: object) -> ModelTurn:
    message, finish_reason = _message(body)
    raw_calls = message.get("tool_calls") or []
    if not isinstance(raw_calls, list):
        raise ModelProtocolError("tool_calls is not a list")
    turn: JsonObject = {"role": "assistant", "content": message.get("content")}
    if raw_calls:
        turn["tool_calls"] = raw_calls
    return ModelTurn(turn, tuple(_tool_call(raw) for raw in raw_calls), finish_reason)


class ModelClient:
    def __init__(self, http: httpx.AsyncClient, settings: ModelSettings, sleep: Sleep) -> None:
        self._http = http
        self._settings = settings
        self._sleep = sleep

    def request_body(self, messages: Sequence[JsonObject], tools: Sequence[JsonObject]) -> JsonObject:
        settings = self._settings
        return {
            "model": settings.model,
            "messages": list(messages),
            "tools": list(tools),
            "temperature": settings.temperature,
            "seed": settings.seed,
            **settings.extra_body,
        }

    async def complete(
        self, messages: Sequence[JsonObject], tools: Sequence[JsonObject]
    ) -> ModelTurn | Failure:
        body = self.request_body(messages, tools)
        turn = await with_retries(lambda: self._post(body), self._sleep)
        if isinstance(turn, ModelTurn) and turn.finish_reason == "length":
            turn = await with_retries(lambda: self._post(body), self._sleep)
        return turn

    async def _post(self, body: JsonObject) -> ModelTurn | Failure:
        try:
            response = await self._http.post(
                "chat/completions", content=json.dumps(body, separators=(",", ":"))
            )
        except httpx.TimeoutException:
            return Failure("timeout", "model request timed out")
        failure = http_failure(response)
        if failure is not None:
            return failure
        try:
            return parse_turn(response.json())
        except ValueError:
            raise ModelProtocolError("model response is not JSON") from None
