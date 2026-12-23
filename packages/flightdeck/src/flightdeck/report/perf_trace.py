"""Run the Flightdeck CLI with named methods timed, for the attribution in docs/PERF.md.

    python -m flightdeck.report.perf_trace SPANS_FILE <flightdeck arguments>

The launcher wraps the methods in SPANS, then runs the CLI exactly as the console
script does, so the processes measured are the ones users run and the product code
carries no timing hooks. Spans are kept in memory and written when the process stops:
one JSON array ``[name, start_ns, end_ns]`` per line. ``time.perf_counter_ns`` reads
CLOCK_MONOTONIC on Linux, which every process on the machine shares, so spans from the
proxy, the gateway and the client can be put on one time line (perf_attribution.py).
"""

from __future__ import annotations

import functools
import importlib
import inspect
import signal
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Final, NoReturn

import msgspec

__all__ = ["SPANS", "Recorder", "Span", "install", "main", "read_spans"]

type Span = tuple[str, int, int]
"""Name, start and end in monotonic nanoseconds."""

CLI: Final[str] = "flightdeck.cli.main:main"
SPANS: Final[Mapping[str, tuple[str, ...]]] = {
    "framing": ("flightdeck_core.proxy:classify",),
    "redaction": ("flightdeck.redaction:Redactor.redact_frame",),
    "key": ("flightdeck.session.trajectory:key_of",),
    "ticket": ("flightdeck.proxy.tickets:TicketLine.begin",),
    "hub": ("flightdeck.gateway.app:_Gateway.hub_begin",),
    "cassette": (
        "flightdeck.cassette.stages:RecordStage.on_request",
        "flightdeck.cassette.stages:RecordStage.on_response",
    ),
    "spool": ("flightdeck.session.spool:FileDraftSpool.append",),
    "faults": (
        "flightdeck.faults:FaultStage.on_request",
        "flightdeck.faults:FaultStage.on_response",
    ),
    "server": ("flightdeck_core.proxy:TransportUpstream.forward",),
    "write": ("flightdeck.proxy.stdio:StreamTransport.write_message",),
    "handler": ("flightdeck.gateway.app:_Gateway.chat_completions",),
    "quota": (
        "flightdeck.quota.ledger:SqliteQuotaLedger.reserve",
        "flightdeck.quota.ledger:SqliteQuotaLedger.settle",
    ),
    "provider": ("flightdeck.providers.openai:OpenAICompatibleProvider.complete",),
    "upstream": ("httpx:AsyncClient.post",),
    "trajectory": ("flightdeck.runner.trial:TrialRunner.run",),
    "seed_state": ("flightdeck.runner.trial:seed_state",),
    "load_cassette": ("flightdeck.cassette:FilesystemCassetteStore.reader",),
    "lookup": ("flightdeck.cassette.store:FilesystemTrajectoryReader.lookup",),
}
"""Span name to the functions it times, as ``module:qualified.name``."""


class Recorder:
    """Collects spans in memory; ``wrap`` returns a function that records each call."""

    def __init__(self, timer: Callable[[], int]) -> None:
        self._timer = timer
        self.spans: list[Span] = []

    # Any function signature is accepted and kept, so its types are opaque here.
    def wrap(self, name: str, function: Callable[..., object]) -> Callable[..., object]:
        timer, spans = self._timer, self.spans

        @functools.wraps(function)
        def timed(*args: object, **kwargs: object) -> object:
            start = timer()
            try:
                return function(*args, **kwargs)
            finally:
                spans.append((name, start, timer()))

        @functools.wraps(function)
        async def timed_async(*args: object, **kwargs: object) -> object:
            start = timer()
            try:
                return await function(*args, **kwargs)  # type: ignore[misc]  # a coroutine function
            finally:
                spans.append((name, start, timer()))

        return timed_async if inspect.iscoroutinefunction(function) else timed

    def write(self, path: Path) -> None:
        encode = msgspec.json.Encoder().encode
        path.write_bytes(b"".join(encode(span) + b"\n" for span in self.spans))


def read_spans(path: Path) -> list[Span]:
    decode = msgspec.json.Decoder(tuple[str, int, int]).decode
    return [decode(line) for line in path.read_bytes().splitlines()]


def install(recorder: Recorder, spans: Mapping[str, Sequence[str]] = SPANS) -> None:
    """Replace every function named in ``spans`` with its timed version."""
    for name, targets in spans.items():
        for target in targets:
            module, _, path = target.partition(":")
            *owners, attribute = path.split(".")
            owner: object = importlib.import_module(module)
            for step in owners:
                owner = getattr(owner, step)
            setattr(owner, attribute, recorder.wrap(name, getattr(owner, attribute)))


def main(argv: Sequence[str]) -> int:
    out, arguments = Path(argv[0]), list(argv[1:])
    recorder = Recorder(time.perf_counter_ns)
    install(recorder)

    def stop(signum: int, frame: object) -> NoReturn:  # noqa: ARG001 - signal handler signature
        raise SystemExit(128 + signum)

    # The harness stops a gateway with SIGTERM, whose default action skips ``finally``.
    signal.signal(signal.SIGTERM, stop)
    module, _, name = CLI.partition(":")
    try:
        return int(getattr(importlib.import_module(module), name)(arguments))
    finally:
        recorder.write(out)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
