"""Per-stage microbenchmarks on a representative tools/call frame (docs/PERF.md).

Each probe runs one stage of the tool pipeline once with the real module:

- framing: classify the bytes and build the Frame;
- normalise_hash: normalise the redacted request and hash it into its key;
- redaction: the redactor over the frame (nothing matches, the common case);
- cassette: the record stage's write, one StepDraft appended to the writer;
- cassette_lookup: the replay stage's exact lookup and the recorded response's frame, over
  the steps of a recorded trajectory in turn;
- fault_decision: the seeded schedule's decision under mixed-30;
- forward: the request to a server over in-memory transports and its response back;
- spool: process mode's step write, one draft appended to the trajectory's spool file
  (``FileDraftSpool.append``), which the stdio proxy does before it answers.

The fixtures (a temporary cassette folder, a redaction salt, a loaded plan) are
measurement scaffolding, built here like a test's, not product wiring.
"""

from __future__ import annotations

import asyncio
import itertools
import tempfile
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Final

from flightdeck.cassette import FilesystemCassetteStore, key_of
from flightdeck.contracts.config import RedactionConfig
from flightdeck.contracts.ports import CassetteRef, StepDraft
from flightdeck.faults import SeededSchedule, load_plan
from flightdeck.redaction import Redactor
from flightdeck.report.errors import ReportError
from flightdeck.report.perf_probes import StageProbe
from flightdeck.session import FileDraftSpool
from flightdeck_core.framing import classify, frame_from_info
from flightdeck_core.jsonrpc import with_id
from flightdeck_core.proxy import TransportUpstream
from flightdeck_core.transports import memory_pair
from flightdeck_core.types import Channel, Context, Direction, Era, Frame

TOOLS_CALL: Final[bytes] = (
    b'{"jsonrpc":"2.0","id":7,"method":"tools/call","params":{"name":"echo",'
    b'"arguments":{"text":"ping","order_id":"ord_1042","amount_minor":1250}}}'
)
RESPONSE: Final[bytes] = (
    b'{"jsonrpc":"2.0","id":7,"result":{"content":[{"type":"text","text":"ping"}],"isError":false}}'
)
SALT: Final[bytes] = b"flightdeck perf stage salt, public"
PLAN: Final[str] = "mixed-30"
LOOKUP_TRAJECTORY: Final[CassetteRef] = CassetteRef(
    corpus="sim", subject="refunds", task="refunds-01", fault_plan="clean", seed=20261219, trial=0
)


def _frame(body: bytes, direction: Direction) -> Frame:
    return frame_from_info(Channel.TOOL, direction, body, classify(body))


def _context(step: int) -> Context:
    return Context(
        channel=Channel.TOOL,
        era=Era.MCP_2025_11_25,
        run_id="perf",
        task_id="perf",
        trial_index=0,
        step_index=step,
        virtual_time_ms=0,
    )


def fault_plans() -> Path:
    """faultplans/ of the checkout this package runs from."""
    for parent in Path(__file__).resolve().parents:
        if (parent / "faultplans" / f"{PLAN}.toml").is_file():
            return parent / "faultplans"
    raise ReportError(f"no faultplans/{PLAN}.toml above {Path(__file__).parent}")


def _drafts(request: Frame, response: Frame) -> Callable[[], StepDraft]:
    """A new StepDraft of the representative exchange per call, with the next step index."""
    key = key_of(Channel.TOOL, request)
    steps = itertools.count()

    def draft() -> StepDraft:
        return StepDraft(
            step=next(steps), channel=Channel.TOOL, era=Era.MCP_2025_11_25, key=key,
            occurrence=0, vt_ms=0, request=request, response=response,
        )  # fmt: skip

    return draft


def _cassette_write(root: Path, request: Frame, response: Frame) -> StageProbe:
    ref = CassetteRef(corpus="perf", subject="perf", task="perf", fault_plan="none", seed=0, trial=0)
    writer = FilesystemCassetteStore(root).writer(ref)
    drafts = _drafts(request, response)

    def append() -> object:
        draft = drafts()
        writer.append(draft)
        return draft

    return append


def _cassette_lookup() -> StageProbe:
    """Every step of LOOKUP_TRAJECTORY in turn, by its own coordinates, so each is a hit."""
    root = fault_plans().parent / "cassettes"
    reader = FilesystemCassetteStore(root).reader(LOOKUP_TRAJECTORY)
    steps = itertools.cycle(reader.steps())

    def lookup() -> object:
        step = next(steps)
        record = reader.lookup(step.channel, step.key, step.occurrence)
        return None if record is None else reader.response_frame(record)

    return lookup


def _spool_append(root: Path, request: Frame, response: Frame) -> StageProbe:
    root.mkdir(parents=True, exist_ok=True)
    path = root / "perf.spool"
    path.unlink(missing_ok=True)
    spool = FileDraftSpool(path)
    drafts = _drafts(request, response)

    def append() -> object:
        draft = drafts()
        spool.append(draft)
        return draft

    return append


def _fault_decision() -> StageProbe:
    loaded = load_plan(fault_plans() / f"{PLAN}.toml")
    schedule = SeededSchedule(loaded.plan, loaded.plan_hash, seed=0, subject="perf", task="perf", trial=0)
    ordinals = itertools.count()

    def decide() -> object:
        return schedule.decide(
            channel=Channel.TOOL, target="echo", ordinal=next(ordinals), attempt=0, eligible=True
        )

    return decide


class _Forward:
    """TransportUpstream.forward to an echo server over memory transports. The upstream
    and the server start on the harness's event loop at the first call."""

    def __init__(self, request: Frame) -> None:
        self._request = request
        self._upstream: TransportUpstream | None = None
        self._tasks: list[asyncio.Task[None]] = []

    def _start(self) -> TransportUpstream:
        proxy_end, server_end = memory_pair()
        client_end, _ = memory_pair()
        upstream = TransportUpstream(proxy_end, client_end)

        async def echo() -> None:
            while (body := await server_end.read_message()) is not None:
                await server_end.write_message(with_id(RESPONSE, classify(body).id))

        self._tasks = [asyncio.create_task(upstream.run()), asyncio.create_task(echo())]
        return upstream

    def __call__(self) -> Awaitable[Frame | None]:
        if self._upstream is None:
            self._upstream = self._start()
        return self._upstream.forward(_context(0), self._request)


def stage_probes() -> Mapping[str, StageProbe]:
    """One probe per stage in perf_model.STAGES, in pipeline order."""
    request = _frame(TOOLS_CALL, Direction.TO_UPSTREAM)
    response = _frame(RESPONSE, Direction.TO_CLIENT)
    redactor = Redactor.from_config(RedactionConfig(), SALT)
    # The writer only buffers until finish, which is never called, so nothing is
    # written; the root is outside any checkout so it could not touch a real corpus.
    scratch = Path(tempfile.gettempdir()) / "flightdeck-perf-stages"
    probes: dict[str, Callable[[], object]] = {
        "framing": lambda: _frame(TOOLS_CALL, Direction.TO_UPSTREAM),
        "normalise_hash": lambda: key_of(Channel.TOOL, request),
        "redaction": lambda: redactor.redact_frame(request),
        "cassette": _cassette_write(scratch, request, response),
        "cassette_lookup": _cassette_lookup(),
        "fault_decision": _fault_decision(),
        "forward": _Forward(request),
        "spool": _spool_append(scratch, request, response),
    }
    return probes
