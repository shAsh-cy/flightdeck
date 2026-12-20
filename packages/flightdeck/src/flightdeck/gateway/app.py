"""The gateway ASGI app: the OpenAI-compatible model API and the process-mode hub.

Routes, all under a per-trajectory token:

- ``POST /t/{token}/v1/chat/completions``: the agent's model calls. A request with
  ``"stream": true`` is answered with the recorded or forwarded event stream
  (docs/ADR/0015-streamed-model-responses.md).
- ``GET /t/{token}/v1/models``: a one-entry model list, for clients that probe it.
- ``POST /hub/{token}/begin``: step ticket for a stdio proxy's tool exchange.
- ``GET /hub/{token}/info``: what the stdio proxy needs to join the trajectory.
- ``POST /hub/{token}/incident``: an infrastructure failure the stdio proxy saw.
- ``POST /hub/{token}/finish``: the agent's final status; concludes a process-mode
  trajectory when the registry hosts them (TrajectoryFinisher), 404 otherwise.

Request headers are reduced to the interceptor allow-list before a Frame
exists, so authorization headers and cookies never reach a stage, a cassette
or a log. This app is a process boundary: it is the one place in the gateway
that turns unexpected exceptions into responses.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from typing import Final

import msgspec
from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from flightdeck.contracts.errors import FlightdeckError, InfrastructureError, InputLimitError, ToolServerError
from flightdeck.gateway.ports import (
    BeginRequest,
    FinalStatusBody,
    GatewaySession,
    IncidentRequest,
    SessionRegistry,
    TrajectoryFinisher,
)
from flightdeck.providers.http import error_body, filter_headers
from flightdeck_core.chatstream import is_event_stream, split_events
from flightdeck_core.types import Channel, Direction, Era, Frame, FrameKind

__all__ = ["MAX_BODY_BYTES", "MAX_HUB_BODY_BYTES", "create_gateway_app"]

MAX_BODY_BYTES: Final = 8 * 1024 * 1024
MAX_HUB_BODY_BYTES: Final = 64 * 1024
CHAT_METHOD: Final = "POST /v1/chat/completions"
ALLOWED_HOSTS: Final = frozenset({"127.0.0.1", "localhost", "[::1]", "flightdeck.local"})
"""Host header names the gateway answers. Loopback names, and the name the in-process
harness uses over ASGI (runner.trial.GATEWAY_ORIGIN). Any other name means a browser
reached loopback through a rebound DNS name, which is refused."""
JSON: Final = "application/json"

_log = logging.getLogger(__name__)
_ENCODER: Final = msgspec.json.Encoder()
_BEGIN: Final = msgspec.json.Decoder(BeginRequest)
_INCIDENT: Final = msgspec.json.Decoder(IncidentRequest)
_FINAL: Final = msgspec.json.Decoder(FinalStatusBody)


def _error(status: int, message: str, error_type: str, code: str) -> Response:
    return Response(error_body(message, error_type, code), status_code=status, media_type=JSON)


def _unknown_token() -> Response:
    return _error(404, "unknown trajectory token", "invalid_request_error", "unknown_token")


async def _read_body(request: Request, limit: int) -> bytes:
    """The request body, refusing more than ``limit`` bytes without reading them all."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise InputLimitError(f"request body over {limit} bytes")
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            raise InputLimitError(f"request body over {limit} bytes")
    return bytes(body)


async def _events(body: bytes) -> AsyncIterator[bytes]:
    for event in split_events(body):
        yield event


def _to_response(frame: Frame) -> Response:
    """The frame as an HTTP response. A successful event stream is written one event per
    body chunk, so the agent's client sees the chunk boundaries that were recorded."""
    headers = dict(filter_headers(frame.headers))
    status = frame.status or 200
    if status == 200 and is_event_stream(frame.headers):
        headers["cache-control"] = "no-cache"
        return StreamingResponse(_events(frame.body), status_code=status, headers=headers)
    headers.setdefault("content-type", JSON)
    return Response(frame.body, status_code=status, headers=headers)


class _Gateway:
    """Route handlers bound to one registry."""

    __slots__ = ("_finisher", "_registry")

    def __init__(self, registry: SessionRegistry) -> None:
        self._registry = registry
        self._finisher = registry if isinstance(registry, TrajectoryFinisher) else None

    async def chat_completions(self, request: Request) -> Response:
        token = request.path_params["token"]
        session = self._registry.get(token)
        if session is None:
            return _unknown_token()
        try:
            body = await _read_body(request, MAX_BODY_BYTES)
        except InputLimitError as exc:
            return _error(413, str(exc), "invalid_request_error", "request_too_large")
        frame = Frame(
            channel=Channel.MODEL,
            direction=Direction.TO_UPSTREAM,
            kind=FrameKind.REQUEST,
            body=body,
            method=CHAT_METHOD,
            headers=filter_headers(request.headers.items()),
        )
        return await self._exchange(token, session, frame)

    async def _exchange(self, token: str, session: GatewaySession, frame: Frame) -> Response:
        try:
            response = await session.exchange(Channel.MODEL, Era.OPENAI_CHAT, frame)
            if response is None:
                raise InfrastructureError("the model pipeline returned no response")
        except InfrastructureError as exc:
            self._registry.report_infrastructure_error(token, exc)
            return _error(502, str(exc), "upstream_error", "infrastructure_error")
        except FlightdeckError as exc:
            # A replay divergence and its kin: the session has already decided the
            # trial's verdict; the agent only needs its request to end.
            return _error(500, str(exc), "flightdeck_error", type(exc).__name__)
        except Exception as exc:  # noqa: BLE001 - process boundary: any crash ends the trial as errored
            _log.exception("model exchange failed")
            error = InfrastructureError(f"gateway: unexpected {type(exc).__name__}")
            self._registry.report_infrastructure_error(token, error)
            return _error(500, str(error), "server_error", "internal_error")
        return _to_response(response)

    async def models(self, request: Request) -> Response:
        info = self._registry.info(request.path_params["token"])
        if info is None:
            return _unknown_token()
        entry = {"id": info.model, "object": "model", "created": 0, "owned_by": "flightdeck"}
        return Response(_ENCODER.encode({"object": "list", "data": [entry]}), media_type=JSON)

    async def hub_begin(self, request: Request) -> Response:
        session = self._registry.get(request.path_params["token"])
        if session is None:
            return _unknown_token()
        try:
            begin = _BEGIN.decode(await _read_body(request, MAX_HUB_BODY_BYTES))
        except (InputLimitError, msgspec.DecodeError) as exc:
            return _error(400, str(exc), "invalid_request_error", "bad_begin_request")
        ticket = await session.coordinator.begin(begin.channel, begin.key)
        return Response(_ENCODER.encode(ticket), media_type=JSON)

    async def hub_info(self, request: Request) -> Response:
        info = self._registry.info(request.path_params["token"])
        if info is None:
            return _unknown_token()
        return Response(_ENCODER.encode(info), media_type=JSON)

    async def hub_incident(self, request: Request) -> Response:
        token = request.path_params["token"]
        if self._registry.get(token) is None:
            return _unknown_token()
        try:
            incident = _INCIDENT.decode(await _read_body(request, MAX_HUB_BODY_BYTES))
        except (InputLimitError, msgspec.DecodeError) as exc:
            return _error(400, str(exc), "invalid_request_error", "bad_incident_request")
        self._registry.report_infrastructure_error(token, ToolServerError(incident.message))
        return Response(b"{}", media_type=JSON)

    async def hub_finish(self, request: Request) -> Response:
        if self._finisher is None:
            return _unknown_token()
        try:
            body = await _read_body(request, MAX_HUB_BODY_BYTES)
            final = _FINAL.decode(body) if body.strip() else None
        except (InputLimitError, msgspec.DecodeError) as exc:
            return _error(400, str(exc), "invalid_request_error", "bad_final_status")
        result = await self._finisher.finish(request.path_params["token"], final)
        if result is None:
            return _unknown_token()
        return Response(result, media_type=JSON)


def _host_name(header: str) -> str:
    """The name in a Host header without its port: ``[::1]:80`` -> ``[::1]``."""
    if header.startswith("["):
        return header.split("]", 1)[0] + "]"
    return header.rsplit(":", 1)[0]


class _LocalCallersOnly:
    """Refuses requests a web page could send to loopback: a Host header that is not a
    loopback name (DNS rebinding), or any Origin header (agents, the SDK and the proxy
    send none; a browser sends one with every cross-origin POST)."""

    __slots__ = ("_app",)

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            headers = Headers(scope=scope)
            if _host_name(headers.get("host", "")) not in ALLOWED_HOSTS or "origin" in headers:
                refused = _error(
                    403, "requests from web pages are refused", "invalid_request_error", "forbidden"
                )
                await refused(scope, receive, send)
                return
        await self._app(scope, receive, send)


def create_gateway_app(registry: SessionRegistry) -> Starlette:
    """Build the gateway app. Serve it with serve_gateway (loopback only) or mount it
    in an httpx.ASGITransport for the in-process harness."""
    gateway = _Gateway(registry)
    return Starlette(
        middleware=[Middleware(_LocalCallersOnly)],
        routes=[
            Route("/t/{token}/v1/chat/completions", gateway.chat_completions, methods=["POST"]),
            Route("/t/{token}/v1/models", gateway.models, methods=["GET"]),
            Route("/hub/{token}/begin", gateway.hub_begin, methods=["POST"]),
            Route("/hub/{token}/info", gateway.hub_info, methods=["GET"]),
            Route("/hub/{token}/incident", gateway.hub_incident, methods=["POST"]),
            Route("/hub/{token}/finish", gateway.hub_finish, methods=["POST"]),
        ],
    )
