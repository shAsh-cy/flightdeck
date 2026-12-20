"""OpenAICompatibleProvider against httpx.MockTransport: retries, quota, keys and the allow-list."""

from __future__ import annotations

import json
import logging
import math
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import httpx
import msgspec
import pytest

from flightdeck.contracts.config import Limits, ProviderConfig
from flightdeck.contracts.errors import ConfigError, ProviderError, QuotaExhaustedError
from flightdeck.contracts.ports import Reservation
from flightdeck.providers import ApiKey, KeySource, OpenAICompatibleProvider, make_http_client
from flightdeck.quota import SqliteQuotaLedger
from flightdeck_core.types import Channel, Context, Direction, Era, Frame, FrameKind

SECRET = "gsk_live_0123456789abcdefSECRET"
URL = "https://api.groq.com/openai/v1/chat/completions"
ALLOWED = ("127.0.0.1", "localhost", "api.groq.com")
AGENT_BODY = b'{"model":"m1","messages":[{"role":"user","content":"hi"}],"max_tokens":100}'
OK_BODY = json.dumps(
    {"choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": 7, "completion_tokens": 5}}
).encode()

type Handler = Callable[[httpx.Request], httpx.Response]


class FakeQuota:
    def __init__(self, *, exhausted: bool = False) -> None:
        self.exhausted = exhausted
        self.reserved: list[int] = []
        self.settled: list[tuple[int, int, bool]] = []
        self.closed = False

    def reserve(self, provider: str, model: str, estimated_tokens: int) -> Reservation:
        assert (provider, model) == ("groq", "m1")
        if self.exhausted:
            raise QuotaExhaustedError("limit")
        self.reserved.append(estimated_tokens)
        return Reservation(
            provider=provider, model=model, estimated_tokens=estimated_tokens, id=len(self.reserved)
        )

    def settle(self, reservation: Reservation, used_tokens: int, *, succeeded: bool) -> None:
        self.settled.append((reservation.id, used_tokens, succeeded))

    def close(self) -> None:
        self.closed = True


class Sleeps:
    def __init__(self) -> None:
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


class Script:
    """Answers upstream requests from a list, recording what was sent."""

    def __init__(self, *responses: httpx.Response | Exception) -> None:
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def provider_config(base_url: str = "https://api.groq.com/openai/v1", **kwargs: object) -> ProviderConfig:
    return ProviderConfig(kind="openai", model="m1", base_url=base_url, api_key_env="GROQ_API_KEY", **kwargs)  # type: ignore[arg-type]


def build(
    handler: Handler,
    quota: FakeQuota | SqliteQuotaLedger | None = None,
    sleep: Sleeps | None = None,
    config: ProviderConfig | None = None,
    tmp: Path = Path("/nonexistent-repo"),
) -> OpenAICompatibleProvider:
    return OpenAICompatibleProvider(
        "groq",
        config or provider_config(),
        httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        quota if quota is not None else FakeQuota(),
        sleep or Sleeps(),
        ALLOWED,
        KeySource({"GROQ_API_KEY": SECRET}, tmp),
    )


def ctx() -> Context:
    return Context(
        channel=Channel.MODEL,
        era=Era.OPENAI_CHAT,
        run_id="r",
        task_id="t",
        trial_index=0,
        step_index=0,
        virtual_time_ms=0,
    )


def request(body: bytes = AGENT_BODY) -> Frame:
    return Frame(
        channel=Channel.MODEL,
        direction=Direction.TO_UPSTREAM,
        kind=FrameKind.REQUEST,
        body=body,
        method="POST /v1/chat/completions",
        headers=(("content-type", "application/json"),),
    )


def ok(**headers: str) -> httpx.Response:
    return httpx.Response(200, content=OK_BODY, headers={"content-type": "application/json", **headers})


def estimate(body: bytes, max_tokens: int) -> int:
    return math.ceil(len(body.decode()) / 4) + max_tokens


async def test_success_sends_the_agent_bytes_with_the_key_only_in_authorization() -> None:
    script = Script(ok(**{"x-ratelimit-remaining": "9", "set-cookie": "a=b"}))
    quota = FakeQuota()
    response = await build(script, quota).complete(ctx(), request())
    sent = script.requests[0]
    assert str(sent.url) == URL
    assert sent.method == "POST"
    assert sent.content == AGENT_BODY
    assert sent.headers["authorization"] == f"Bearer {SECRET}"
    assert response.status == 200
    assert response.body == OK_BODY
    assert response.headers == (("content-type", "application/json"),)
    assert response.direction is Direction.TO_CLIENT
    assert quota.reserved == [estimate(AGENT_BODY, 100)]
    assert quota.settled == [(1, 12, True)]


async def test_extra_body_is_merged_and_wins_over_agent_fields() -> None:
    script = Script(ok())
    config = provider_config(
        extra_body={"chat_template_kwargs": {"enable_thinking": False}, "max_tokens": 50}
    )
    await build(script, config=config).complete(ctx(), request())
    sent = json.loads(script.requests[0].content)
    assert sent["chat_template_kwargs"] == {"enable_thinking": False}
    assert sent["max_tokens"] == 50
    assert sent["messages"] == [{"role": "user", "content": "hi"}]


@pytest.mark.parametrize(
    ("body", "max_tokens"),
    [
        (b'{"messages":[]}', 512),
        (b'{"messages":[],"max_completion_tokens":64,"max_tokens":9}', 64),
        (b'{"max_tokens":0}', 512),
        (b"not json at all", 512),
    ],
)
async def test_estimate_is_characters_over_four_plus_max_tokens(body: bytes, max_tokens: int) -> None:
    quota = FakeQuota()
    script = Script(httpx.Response(200, content=b"no usage here"))
    await build(script, quota).complete(ctx(), request(body))
    assert quota.reserved == [estimate(body, max_tokens)]
    assert script.requests[0].content == body
    # No usage in the response: the estimate stands.
    assert quota.settled == [(1, estimate(body, max_tokens), True)]


async def test_usage_null_settles_with_the_estimate() -> None:
    quota = FakeQuota()
    await build(Script(httpx.Response(200, json={"usage": None})), quota).complete(ctx(), request())
    assert quota.settled == [(1, estimate(AGENT_BODY, 100), True)]


async def test_429_honours_retry_after_then_succeeds() -> None:
    sleeps = Sleeps()
    quota = FakeQuota()
    script = Script(httpx.Response(429, headers={"retry-after": "2"}), ok())
    response = await build(script, quota, sleeps).complete(ctx(), request())
    assert response.status == 200
    assert sleeps.calls == [2.0]
    assert len(script.requests) == 2
    est = estimate(AGENT_BODY, 100)
    assert quota.settled == [(1, est, False), (2, 12, True)]


async def test_429_three_times_is_a_provider_error_after_three_reservations() -> None:
    sleeps = Sleeps()
    quota = FakeQuota()
    script = Script(*[httpx.Response(429, headers={"retry-after": "1.5"}) for _ in range(3)])
    with pytest.raises(ProviderError, match="HTTP 429 after 3 attempts"):
        await build(script, quota, sleeps).complete(ctx(), request())
    assert sleeps.calls == [1.5, 1.5]
    assert len(quota.reserved) == 3
    assert all(not succeeded for _, _, succeeded in quota.settled)


@pytest.mark.parametrize(
    ("header", "expected"),
    [(None, 1.0), ("Wed, 21 Oct 2026 07:28:00 GMT", 1.0), ("-3", 1.0), ("nan", 1.0), ("0", 0.0)],
)
async def test_unusable_retry_after_falls_back_to_one_second(header: str | None, expected: float) -> None:
    sleeps = Sleeps()
    headers = {"retry-after": header} if header is not None else {}
    await build(Script(httpx.Response(429, headers=headers), ok()), sleep=sleeps).complete(ctx(), request())
    assert sleeps.calls == [expected]


async def test_retry_after_longer_than_a_minute_is_not_waited_out() -> None:
    sleeps = Sleeps()
    script = Script(httpx.Response(429, headers={"retry-after": "3600"}))
    with pytest.raises(ProviderError, match="rate limited for 3600 s"):
        await build(script, sleep=sleeps).complete(ctx(), request())
    assert sleeps.calls == []


async def test_server_errors_are_retried_twice_with_backoff() -> None:
    sleeps = Sleeps()
    script = Script(httpx.Response(503), httpx.Response(500), ok())
    response = await build(script, sleep=sleeps).complete(ctx(), request())
    assert response.status == 200
    assert sleeps.calls == [0.5, 1.0]


async def test_persistent_server_errors_are_a_provider_error() -> None:
    sleeps = Sleeps()
    quota = FakeQuota()
    with pytest.raises(ProviderError, match="HTTP 502 after 3 attempts"):
        await build(Script(*[httpx.Response(502)] * 3), quota, sleeps).complete(ctx(), request())
    assert sleeps.calls == [0.5, 1.0]
    assert len(quota.settled) == 3


@pytest.mark.parametrize("status", [401, 403])
async def test_rejected_credentials_are_a_provider_error_without_retry(status: int) -> None:
    script = Script(httpx.Response(status))
    with pytest.raises(ProviderError, match=f"HTTP {status}"):
        await build(script).complete(ctx(), request())
    assert len(script.requests) == 1


async def test_client_errors_go_back_to_the_agent_unretried() -> None:
    script = Script(httpx.Response(400, json={"error": {"message": "bad"}}))
    response = await build(script).complete(ctx(), request())
    assert response.status == 400
    assert len(script.requests) == 1


async def test_transport_errors_are_provider_errors_and_still_charged() -> None:
    quota = FakeQuota()
    script = Script(httpx.ConnectError("connection refused"))
    with pytest.raises(ProviderError, match="ConnectError"):
        await build(script, quota).complete(ctx(), request())
    assert quota.settled == [(1, estimate(AGENT_BODY, 100), False)]


async def test_exhausted_quota_sends_nothing() -> None:
    script = Script(ok())
    with pytest.raises(QuotaExhaustedError):
        await build(script, FakeQuota(exhausted=True)).complete(ctx(), request())
    assert script.requests == []


async def test_retries_count_against_the_real_ledger(tmp_path: Path) -> None:
    from datetime import UTC, datetime

    ledger = SqliteQuotaLedger(
        tmp_path / "q.sqlite",
        {("groq", "m1"): Limits(requests_per_minute=2)},
        lambda: datetime(2026, 12, 19, tzinfo=UTC),
    )
    script = Script(httpx.Response(503), httpx.Response(503), ok())
    with ledger, pytest.raises(QuotaExhaustedError, match="requests per minute"):
        await build(script, ledger).complete(ctx(), request())
    assert len(script.requests) == 2


@pytest.mark.parametrize(
    ("base_url", "message"),
    [
        ("https://evil.example.com/v1", "not in gateway.allowed_upstream_hosts"),
        ("ftp://api.groq.com/v1", "http or https"),
        ("not a url", "http or https"),
        ("http://api.groq.com/openai/v1", "over plain http"),
    ],
)
def test_upstream_host_must_be_allow_listed(base_url: str, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        build(Script(), config=provider_config(base_url))


async def test_plain_http_to_loopback_without_a_key_is_allowed() -> None:
    script = Script(ok())
    config = ProviderConfig(kind="openai", model="m1", base_url="http://127.0.0.1:18080/v1/")
    prov = build(script, config=config)
    await prov.complete(ctx(), request())
    assert str(script.requests[0].url) == "http://127.0.0.1:18080/v1/chat/completions"
    assert "authorization" not in script.requests[0].headers


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1"])
def test_plain_http_to_loopback_may_carry_a_key(host: str) -> None:
    build(Script(), config=provider_config(f"http://{host}:8080/v1"))


async def test_the_key_never_reaches_a_frame_an_error_or_a_log(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    frames: list[Frame] = []
    errors: list[str] = []
    prov = build(Script(httpx.Response(429, headers={"retry-after": "0"}), ok(authorization=SECRET)))
    frames.append(await prov.complete(ctx(), request()))
    for failing in (Script(httpx.Response(401)), Script(httpx.ConnectError(f"boom {SECRET[:4]}"))):
        with pytest.raises(ProviderError) as info:
            await build(failing).complete(ctx(), request())
        errors.append(str(info.value))
    assert frames[0].headers == (("content-type", "application/json"),)
    for frame in frames:
        assert SECRET.encode() not in msgspec.json.encode(frame)
    assert all(SECRET not in text for text in errors)
    assert caplog.records, "httpx should have logged the requests"
    assert all(SECRET not in record.getMessage() for record in caplog.records)
    assert SECRET not in repr(prov.__getattribute__("_key"))
    assert isinstance(prov.__getattribute__("_key"), ApiKey)


async def test_name_and_close_release_the_client_and_the_ledger() -> None:
    quota = FakeQuota()
    prov = build(Script(), quota)
    assert prov.name == "groq"
    await prov.aclose()
    assert prov.__getattribute__("_client").is_closed
    assert quota.closed


def test_http_client_is_pooled_http2_for_https_and_ignores_the_environment() -> None:
    client = make_http_client(provider_config(concurrency=3, timeout_s=9.0))
    assert client.trust_env is False
    assert client.follow_redirects is False
    assert client.timeout == httpx.Timeout(9.0)
    pool = client._transport._pool  # type: ignore[attr-defined]
    assert pool._http2 is True
    assert pool._max_connections == 3
    plain = make_http_client(ProviderConfig(kind="openai", model="m", base_url="http://127.0.0.1:1/v1"))
    assert plain._transport._pool._http2 is False  # type: ignore[attr-defined]


STREAM_BODY = AGENT_BODY[:-1] + b',"stream":true,"stream_options":{"include_usage":true}}'
CHUNK = b'data: {"choices":[{"index":0,"delta":{"content":"ok"}}],"usage":null}\n\n'
USAGE_CHUNK = b'data: {"choices":[],"usage":{"prompt_tokens":9,"completion_tokens":4}}\n\n'
DONE = b"data: [DONE]\n\n"


def sse(*events: bytes) -> httpx.Response:
    async def body() -> AsyncIterator[bytes]:
        for event in events:
            yield event

    return httpx.Response(200, content=body(), headers={"content-type": "text/event-stream"})


async def test_a_stream_is_read_to_the_end_and_returned_as_its_bytes() -> None:
    script, quota = Script(sse(CHUNK, USAGE_CHUNK, DONE)), FakeQuota()
    response = await build(script, quota).complete(ctx(), request(STREAM_BODY))
    sent = script.requests[0]
    assert sent.content == STREAM_BODY
    assert sent.headers["accept"] == "text/event-stream"
    assert response.status == 200
    assert response.body == CHUNK + USAGE_CHUNK + DONE
    assert response.headers == (("content-type", "text/event-stream"),)
    # Tokens come from the usage chunk.
    assert quota.settled == [(1, 13, True)]


async def test_a_stream_without_a_usage_chunk_settles_with_the_estimate() -> None:
    quota = FakeQuota()
    await build(Script(sse(CHUNK, DONE)), quota).complete(ctx(), request(STREAM_BODY))
    assert quota.settled == [(1, estimate(STREAM_BODY, 100), True)]


async def test_a_request_that_does_not_stream_accepts_json() -> None:
    script = Script(ok())
    await build(script).complete(ctx(), request())
    assert script.requests[0].headers["accept"] == "application/json"


async def test_a_stream_cut_by_the_upstream_is_a_provider_error_and_still_charged() -> None:
    async def body() -> AsyncIterator[bytes]:
        yield CHUNK
        raise httpx.RemoteProtocolError("peer closed connection without sending complete message body")

    quota = FakeQuota()
    cut = httpx.Response(200, content=body(), headers={"content-type": "text/event-stream"})
    with pytest.raises(ProviderError, match="RemoteProtocolError"):
        await build(Script(cut), quota).complete(ctx(), request(STREAM_BODY))
    assert quota.settled == [(1, estimate(STREAM_BODY, 100), False)]


async def test_a_rate_limited_stream_request_is_retried_like_any_other() -> None:
    sleeps = Sleeps()
    script = Script(httpx.Response(429, headers={"retry-after": "2"}), sse(CHUNK, DONE))
    response = await build(script, sleep=sleeps).complete(ctx(), request(STREAM_BODY))
    assert sleeps.calls == [2.0]
    assert response.body == CHUNK + DONE
