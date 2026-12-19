"""Microbenchmarks for the cassette and redaction hot paths.

Run: ~/.local/bin/uv run python packages/flightdeck/benchmarks/bench_cassette.py

Each figure is the best of several rounds, per operation, on this machine. The
append plus finish figure includes the fsync calls of the atomic writes, so it
depends on the disk.
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

from flightdeck.cassette import FilesystemCassetteStore, RecordStage, key_for, key_of
from flightdeck.contracts.cassette import FinalStatusValue, Manifest, TrialOutcome, Verdict
from flightdeck.contracts.config import RedactionConfig
from flightdeck.contracts.ports import CassetteRef
from flightdeck.redaction import Redactor
from flightdeck.redaction.fixtures import KNOWN_SECRETS
from flightdeck_core.types import Channel, Context, Direction, Era, Frame, FrameKind

REF = CassetteRef(corpus="bench", subject="shop", task="t01", fault_plan="clean", seed=0, trial=0)
ROUNDS = 5


def tool_request(n: int) -> Frame:
    body = {
        "jsonrpc": "2.0",
        "id": n,
        "method": "tools/call",
        "params": {
            "name": "issue_refund",
            "arguments": {"order_id": f"o-{n}", "amount_minor": 500 + n, "reason": "damaged item"},
            "_meta": {
                "progressToken": n,
                "io.modelcontextprotocol/clientInfo": {"name": "loop", "version": "1"},
            },
        },
    }
    return Frame(
        channel=Channel.TOOL,
        direction=Direction.TO_UPSTREAM,
        kind=FrameKind.REQUEST,
        body=json.dumps(body).encode(),
        method="tools/call",
    )


def tool_response(n: int) -> Frame:
    body = {"jsonrpc": "2.0", "id": n, "result": {"content": [{"type": "text", "text": "refund r-1 issued"}]}}
    return Frame(
        channel=Channel.TOOL,
        direction=Direction.TO_CLIENT,
        kind=FrameKind.RESPONSE,
        body=json.dumps(body).encode(),
    )


def body_of_4kib(secret: str) -> bytes:
    """A chat request of exactly 4096 bytes of ordinary prose, plus ``secret`` if given."""
    sentence = "The agent asked for the order status and the tool returned the shipping record. "
    content = (sentence * 60)[: 4096 - len(json.dumps({"model": "sim", "messages": [{"content": ""}]}))]
    if secret:
        content = content[: len(content) - len(secret) - 1] + " " + secret
    body = json.dumps({"model": "sim", "messages": [{"content": content}]}).encode()
    if len(body) != 4096:
        raise ValueError(f"benchmark body is {len(body)} bytes")
    return body


def manifest(trajectory_hash: str, steps: int) -> Manifest:
    return Manifest(
        format_version=1,
        recorder_version="bench",
        normalisation_rules="norm-tool-v1+norm-model-v1",
        redaction_rules="redact-v1",
        corpus=REF.corpus,
        subject=REF.subject,
        task=REF.task,
        agent="loop@0",
        seed=0,
        trial=0,
        fault_plan="clean",
        fault_plan_hash="0" * 64,
        model="sim",
        provider="simulated",
        era=Era.MCP_2025_11_25,
        simulated=True,
        steps=steps,
        trajectory_hash=trajectory_hash,
        final_state_digest="0" * 64,
        outcome=TrialOutcome(verdict=Verdict.PASS, checker_passed=True, final_status=FinalStatusValue.DONE),
    )


def per_op_ns(operation: Callable[[], object], repeat: int) -> float:
    best = float("inf")
    for _ in range(ROUNDS):
        start = time.perf_counter_ns()
        for _ in range(repeat):
            operation()
        best = min(best, (time.perf_counter_ns() - start) / repeat)
    return best


def context(step: int, frame: Frame) -> Context:
    return Context(
        channel=Channel.TOOL,
        era=Era.MCP_2025_11_25,
        run_id="bench",
        task_id="t01",
        trial_index=0,
        step_index=step,
        virtual_time_ms=0,
        request_key=key_of(Channel.TOOL, frame),
    )


def record_trajectory(store: FilesystemCassetteStore, steps: int) -> None:
    async def run() -> None:
        writer = store.writer(REF)
        stage = RecordStage(writer)
        for n in range(steps):
            request = tool_request(n)
            ctx = context(n, request)
            await stage.on_request(ctx, request)
            await stage.on_response(ctx, request, tool_response(n))
        writer.finish(manifest)

    asyncio.run(run())


def report(name: str, nanoseconds: float) -> None:
    unit, value = ("us", nanoseconds / 1000) if nanoseconds >= 1000 else ("ns", nanoseconds)
    sys.stdout.write(f"{name:<44} {value:10.1f} {unit}/op\n")


def main() -> None:
    request = tool_request(1)
    report("normalise + key (tool call)", per_op_ns(lambda: key_for(Channel.TOOL, request), 2000))
    redactor = Redactor.from_config(RedactionConfig(), b"bench-salt-0123456789abcdef01234")
    clean = Frame(
        channel=Channel.MODEL, direction=Direction.TO_UPSTREAM, kind=FrameKind.REQUEST, body=body_of_4kib("")
    )
    dirty = Frame(
        channel=Channel.MODEL,
        direction=Direction.TO_UPSTREAM,
        kind=FrameKind.REQUEST,
        body=body_of_4kib(KNOWN_SECRETS[0].secret),
    )
    report(
        f"redact {len(clean.body)} B body, no secret", per_op_ns(lambda: redactor.redact_frame(clean), 500)
    )
    report(
        f"redact {len(dirty.body)} B body, one secret", per_op_ns(lambda: redactor.redact_frame(dirty), 500)
    )
    with tempfile.TemporaryDirectory() as tmp:
        store = FilesystemCassetteStore(Path(tmp))
        report("append + finish, 20-step trajectory", per_op_ns(lambda: record_trajectory(store, 20), 5))
        reader = store.reader(REF)
        key = key_of(Channel.TOOL, tool_request(10))
        reader.lookup(Channel.TOOL, key, 0)
        report(
            "lookup (channel, key, occurrence)", per_op_ns(lambda: reader.lookup(Channel.TOOL, key, 0), 20000)
        )


if __name__ == "__main__":
    main()
