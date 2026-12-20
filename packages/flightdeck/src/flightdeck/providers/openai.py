"""An OpenAI-compatible Chat Completions provider: llama.cpp, Groq, OpenRouter.

Every attempt is reserved in the quota ledger before it is sent, so retries
count against provider limits (I8). Only upstream failures Flightdeck did not
inject end up here; they raise ProviderError, and the trial is marked
``errored`` rather than failed (I5).

A streamed request (``"stream": true``) is sent as it is and its event stream is read
to the end before the response is returned: the pipeline redacts, records and faults
whole responses (docs/ADR/0015-streamed-model-responses.md). Its tokens are read from
the usage chunk when the stream has one, and settled at the estimate otherwise.
"""

from __future__ import annotations

import ipaddress
import math
from collections.abc import Awaitable, Callable, Collection, Mapping
from typing import Final, Protocol

import httpx
import msgspec

from flightdeck.contracts.config import ProviderConfig
from flightdeck.contracts.errors import ConfigError, ProviderError
from flightdeck.contracts.ports import QuotaLedger, Usage
from flightdeck.providers.http import decode_object, filter_headers, response_frame
from flightdeck.providers.keys import ApiKey
from flightdeck_core.chatstream import (
    EVENT_STREAM,
    asks_to_stream,
    is_event_stream,
    parse_stream,
    stream_usage,
)
from flightdeck_core.types import Context, Frame

__all__ = ["KeyLoader", "OpenAICompatibleProvider", "make_http_client"]

MAX_ATTEMPTS: Final = 3
"""A 429 is tried at most three times; a 5xx is retried at most twice."""
MAX_RETRY_AFTER_S: Final = 60.0
"""A longer Retry-After means a daily limit: waiting it out would stall the run."""
DEFAULT_RETRY_AFTER_S: Final = 1.0
SERVER_ERROR_BACKOFF_S: Final = (0.5, 1.0)
DEFAULT_MAX_TOKENS: Final = 512

_ENCODER: Final = msgspec.json.Encoder()
_CREDENTIAL_FAILURES: Final = frozenset({401, 403})

type Sleep = Callable[[float], Awaitable[None]]


class KeyLoader(Protocol):
    """flightdeck.providers.keys.KeySource, seen structurally."""

    def load(self, config: ProviderConfig) -> ApiKey | None: ...


class _UsageEnvelope(msgspec.Struct, frozen=True):
    usage: Usage | None = None


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _endpoint(config: ProviderConfig, allowed_hosts: Collection[str], *, has_key: bool) -> str:
    """The chat completions URL, after checking the host against the allow-list."""
    url = httpx.URL(config.base_url)
    if url.scheme not in {"http", "https"} or not url.host:
        raise ConfigError(f"base_url {config.base_url!r} must be an http or https URL")
    if url.host not in allowed_hosts:
        raise ConfigError(f"upstream host {url.host!r} is not in gateway.allowed_upstream_hosts")
    if has_key and url.scheme == "http" and not _is_loopback(url.host):
        raise ConfigError(f"refusing to send an API key to {url.host!r} over plain http")
    return config.base_url.rstrip("/") + "/chat/completions"


def _prepare(body: bytes, extra_body: Mapping[str, object]) -> tuple[bytes, int]:
    """The body to send (extra_body merged in) and its token estimate.

    An unmodified body is sent as the agent's own bytes. extra_body wins over the
    agent's fields: it is the operator's per-provider setting (for example turning
    off a local model's thinking mode), which the agent cannot know about.
    """
    payload = decode_object(body)
    if payload is not None and extra_body:
        payload = {**payload, **extra_body}
        body = _ENCODER.encode(payload)
    limit = payload.get("max_completion_tokens", payload.get("max_tokens")) if payload else None
    max_tokens = limit if isinstance(limit, int) and limit > 0 else DEFAULT_MAX_TOKENS
    return body, math.ceil(len(body.decode("utf-8", errors="replace")) / 4) + max_tokens


def _used_tokens(response: httpx.Response, estimate: int) -> int:
    """Tokens the provider reported, or ``estimate`` when the response reports none."""
    if is_event_stream(response.headers.items()):
        streamed = stream_usage(parse_stream(response.content))
        return estimate if streamed is None else sum(streamed)
    try:
        usage = msgspec.json.decode(response.content, type=_UsageEnvelope).usage
    except msgspec.DecodeError:
        return estimate
    return estimate if usage is None else usage.prompt_tokens + usage.completion_tokens


def _retry_after(value: str | None) -> float:
    """Retry-After in seconds. The HTTP-date form would need the wall clock, so it
    falls back to the default wait."""
    try:
        seconds = float(value) if value is not None else DEFAULT_RETRY_AFTER_S
    except ValueError:
        return DEFAULT_RETRY_AFTER_S
    return seconds if math.isfinite(seconds) and seconds >= 0 else DEFAULT_RETRY_AFTER_S


def make_http_client(config: ProviderConfig) -> httpx.AsyncClient:
    """One pooled client per provider, reused across trials so connections stay warm.

    Redirects are not followed and proxy variables are ignored: either could send
    the request, and its key, to a host outside the allow-list.
    """
    return httpx.AsyncClient(
        http2=httpx.URL(config.base_url).scheme == "https",
        timeout=httpx.Timeout(config.timeout_s),
        limits=httpx.Limits(
            max_connections=config.concurrency,
            max_keepalive_connections=config.concurrency,
            keepalive_expiry=30.0,
        ),
        follow_redirects=False,
        trust_env=False,
    )


class OpenAICompatibleProvider:
    """Implements flightdeck.contracts.ports.Provider for any OpenAI-compatible API."""

    __slots__ = ("_client", "_config", "_key", "_name", "_quota", "_sleep", "_url")

    def __init__(
        self,
        name: str,
        config: ProviderConfig,
        client: httpx.AsyncClient,
        quota: QuotaLedger,
        sleep: Sleep,
        allowed_hosts: Collection[str],
        key_source: KeyLoader,
    ) -> None:
        self._name = name
        self._config = config
        self._client = client
        self._quota = quota
        self._sleep = sleep
        self._key = key_source.load(config)
        self._url = _endpoint(config, allowed_hosts, has_key=self._key is not None)

    @property
    def name(self) -> str:
        return self._name

    async def complete(self, ctx: Context, request: Frame) -> Frame:  # noqa: ARG002 - port signature
        body, estimate = _prepare(request.body, self._config.extra_body)
        headers = self._headers(EVENT_STREAM if asks_to_stream(body) else "application/json")
        for attempt in range(MAX_ATTEMPTS):
            response = await self._attempt(body, headers, estimate)
            delay = self._retry_delay(response, attempt)
            if delay is None:
                return response_frame(
                    response.status_code, response.content, filter_headers(response.headers.items())
                )
            await self._sleep(delay)
        raise ProviderError(f"{self._name}: no attempts left")  # pragma: no cover - _retry_delay raises first

    async def aclose(self) -> None:
        try:
            await self._client.aclose()
        finally:
            self._quota.close()

    def _headers(self, accept: str) -> dict[str, str]:
        headers = {"content-type": "application/json", "accept": accept}
        if self._key is not None:
            headers["authorization"] = f"Bearer {self._key.reveal()}"
        return headers

    async def _attempt(self, body: bytes, headers: dict[str, str], estimate: int) -> httpx.Response:
        reservation = self._quota.reserve(self._name, self._config.model, estimate)
        try:
            response = await self._client.post(self._url, content=body, headers=headers)
        except httpx.HTTPError as exc:
            self._quota.settle(reservation, estimate, succeeded=False)
            raise ProviderError(f"{self._name}: {type(exc).__name__} while calling the provider") from exc
        if response.is_success:
            self._quota.settle(reservation, _used_tokens(response, estimate), succeeded=True)
        else:
            self._quota.settle(reservation, estimate, succeeded=False)
        return response

    def _retry_delay(self, response: httpx.Response, attempt: int) -> float | None:
        """Seconds to wait before retrying, or None to return the response as it is."""
        status = response.status_code
        if status in _CREDENTIAL_FAILURES:
            raise ProviderError(f"{self._name}: the provider rejected the credentials (HTTP {status})")
        if status == 429:
            delay = _retry_after(response.headers.get("retry-after"))
            if delay > MAX_RETRY_AFTER_S:
                raise ProviderError(f"{self._name}: rate limited for {delay:.0f} s, longer than a retry")
        elif status >= 500:
            delay = SERVER_ERROR_BACKOFF_S[min(attempt, len(SERVER_ERROR_BACKOFF_S) - 1)]
        else:
            return None
        if attempt + 1 >= MAX_ATTEMPTS:
            raise ProviderError(f"{self._name}: HTTP {status} after {MAX_ATTEMPTS} attempts")
        return delay
