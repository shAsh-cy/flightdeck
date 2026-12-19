"""Invariant I10: the proxy forwards unmodified frames byte for byte.

Random JSON-RPC messages in varied (non-canonical) formatting and random
invalid lines go through ProxySession, a Forward-only Pipeline with an identity
redactor and TransportUpstream to a scripted server. What the server receives
and what the client receives back must be exactly the bytes sent, and the
pipeline must hand the very same Frame objects along.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from types import SimpleNamespace

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from flightdeck_core.framing import classify
from flightdeck_core.pipeline import NoopPolicyStage, Pipeline
from flightdeck_core.proxy import ProxySession, TransportUpstream, run_proxy
from flightdeck_core.transports import memory_pair
from flightdeck_core.types import Context, ContextFactory, Frame, FrameKind, Transport

scalars = st.one_of(st.none(), st.booleans(), st.integers(), st.text(max_size=12))
json_values = st.recursive(
    scalars,
    lambda children: st.one_of(
        st.lists(children, max_size=3), st.dictionaries(st.text(max_size=6), children, max_size=3)
    ),
    max_leaves=8,
)
styles = st.fixed_dictionaries(
    {
        "separators": st.sampled_from([(",", ":"), (", ", ": "), (" ,", " : ")]),
        "sort_keys": st.booleans(),
        "ensure_ascii": st.booleans(),
    }
)
methods = st.sampled_from(["tools/call", "tools/list", "notifications/cancelled", "x/é"])


@st.composite
def messages(draw: st.DrawFn, index: int) -> bytes:
    kind = draw(st.sampled_from(["request", "notification", "response", "invalid"]))
    if kind == "invalid":
        return draw(st.binary(max_size=40).filter(lambda body: b"\n" not in body))
    message: dict[str, object] = {"jsonrpc": "2.0"}
    if kind == "response":
        message["id"] = f"server-{index}"
        message["result"] = draw(json_values)
    else:
        message["method"] = draw(methods)
        message["params"] = {"value": draw(json_values)}
        if kind == "request":
            message["id"] = draw(st.sampled_from([index, f"r{index}"]))
    return json.dumps(message, **draw(styles)).encode()


@st.composite
def conversations(draw: st.DrawFn) -> list[bytes]:
    count = draw(st.integers(min_value=0, max_value=12))
    return [draw(messages(index)) for index in range(count)]


def _reply_for(body: bytes) -> bytes | None:
    info = classify(body)
    if info.kind is not FrameKind.REQUEST:
        return None
    # Deliberately unusual key order and spacing: the proxy must not normalise it.
    return b'{"id" : ' + json.dumps(info.id).encode() + b', "result":{"z":1, "a":[ ]},"jsonrpc":"2.0"}'


async def _server(server: Transport, received: list[bytes], sent: list[bytes]) -> None:
    while (body := await server.read_message()) is not None:
        received.append(body)
        reply = _reply_for(body)
        if reply is not None:
            sent.append(reply)
            await server.write_message(reply)
    await server.aclose()


@dataclass
class RecordingUpstream:
    inner: TransportUpstream
    calls: list[tuple[Frame, Frame | None]] = field(default_factory=list)

    async def forward(self, ctx: Context, request: Frame) -> Frame | None:
        response = await self.inner.forward(ctx, request)
        self.calls.append((request, response))
        return response


@dataclass
class RecordingExchanger:
    inner: Pipeline
    calls: list[tuple[Frame, Frame | None]] = field(default_factory=list)

    async def exchange(self, request: Frame, context_for: ContextFactory) -> Frame | None:
        response = await self.inner.exchange(request, context_for)
        self.calls.append((request, response))
        return response


async def _run(kit: SimpleNamespace, sent_by_client: list[bytes]) -> SimpleNamespace:
    client, client_proxy = memory_pair()
    server_proxy, server = memory_pair()
    transport_upstream = TransportUpstream(server_proxy, client_proxy)
    upstream = RecordingUpstream(transport_upstream)
    stages = [("policy", NoopPolicyStage()), ("cassette", NoopPolicyStage()), ("faults", NoopPolicyStage())]
    exchanger = RecordingExchanger(Pipeline(stages, kit.IdentityRedactor(), upstream, kit.ErrorRenderer()))
    session = ProxySession(client_proxy, exchanger, kit.ContextRecorder())
    received, replies = [], []
    expected_replies = sum(_reply_for(body) is not None for body in sent_by_client)
    async with asyncio.TaskGroup() as group:
        group.create_task(_server(server, received, replies))
        proxy = group.create_task(run_proxy(session, transport_upstream))
        for body in sent_by_client:
            await client.write_message(body)
        delivered = [await client.read_message() for _ in range(expected_replies)]
        await client.aclose()
        await proxy
    return SimpleNamespace(
        received=received, replies=replies, delivered=delivered, upstream=upstream, exchanger=exchanger
    )


@settings(deadline=None, max_examples=100, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(sent=conversations())
def test_i10_forwarded_bytes_are_identical(kit: SimpleNamespace, sent: list[bytes]) -> None:
    run = asyncio.run(_run(kit, sent))
    assert run.received == sent
    assert sorted(run.delivered) == sorted(run.replies)
    # Calls are recorded in completion order; match them by object identity.
    forwarded = {id(request): (request, response) for request, response in run.upstream.calls}
    assert len(forwarded) == len(run.exchanger.calls) == len(sent)
    for request, result in run.exchanger.calls:
        upstream_request, upstream_response = forwarded[id(request)]
        assert upstream_request is request
        assert result is upstream_response
    assert sorted(request.body for request, _ in run.exchanger.calls) == sorted(sent)
