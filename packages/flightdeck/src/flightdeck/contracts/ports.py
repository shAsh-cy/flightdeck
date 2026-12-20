"""Ports: the Protocol seams between workstreams.

Adapters implement these structurally; nothing needs to inherit from them.
Composition happens only in flightdeck/cli/compose.py.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Protocol, runtime_checkable

import msgspec

from flightdeck.contracts.cassette import Manifest, Mode, StepRecord, TrialOutcome
from flightdeck.contracts.faultplan import FaultPlan
from flightdeck.contracts.results import Decision, GateResult, Strategy
from flightdeck_core.types import Channel, Context, Era, Frame, InjectedFault, Interceptor

# ---------------------------------------------------------------- time


@runtime_checkable
class Clock(Protocol):
    """The only source of time. Tool servers and replay never read the wall clock."""

    def now_ms(self) -> int:
        """Current virtual time in milliseconds since the trial started."""
        ...

    def advance(self, ms: int) -> None:
        """Move virtual time forward. Negative values are an error."""
        ...

    async def sleep(self, seconds: float) -> None:
        """What agents receive as their sleep function inside the harness: advances
        virtual time and yields, without waiting in real time."""
        ...


# ---------------------------------------------------------------- cassettes


class CassetteRef(msgspec.Struct, frozen=True, kw_only=True):
    """Where a trajectory lives in a corpus. ``path`` is relative to the corpus root."""

    corpus: str
    subject: str
    task: str
    fault_plan: str
    seed: int
    trial: int

    def path(self) -> str:
        return f"{self.subject}/{self.task}/{self.fault_plan}/s{self.seed}-t{self.trial}"


class StepDraft(msgspec.Struct, frozen=True, kw_only=True):
    """A step before the writer assigns prev and hash. Frames are already redacted."""

    step: int
    """From the coordinator's StepTicket. Drafts may arrive out of order (parallel
    tool calls, two processes); the writer orders them by step."""
    channel: Channel
    era: Era
    key: str
    occurrence: int
    vt_ms: int
    request: Frame
    response: Frame | None
    faults: tuple[InjectedFault, ...] = ()


type ManifestBuilder = Callable[[str, int], Manifest]
"""Called by TrajectoryWriter.finish with (trajectory_hash, steps)."""


class TrajectoryWriter(Protocol):
    """Buffers drafts and writes the cassette on finish.

    In process mode the stdio proxy appends its tool-channel drafts to a spool file
    (``spool_path``) and the gateway's writer merges spools on finish, so one hash
    chain covers both channels.
    """

    def append(self, draft: StepDraft) -> None:
        """Buffer a draft. Any order; duplicate step numbers are an error."""
        ...

    def add_spool(self, path: Path) -> None:
        """Merge drafts another process appended to ``path`` before finishing."""
        ...

    def finish(self, build_manifest: ManifestBuilder) -> Path:
        """Order drafts by step, assign prev and hash, spill bodies over 64 KiB to blobs,
        write frames.jsonl and manifest.json atomically. Returns the cassette directory.
        Raises CassetteError if step numbers are not 0..n-1 without gaps."""
        ...


class DraftSpool(Protocol):
    """Append-only file of StepDrafts written by a process that does not own the writer."""

    def append(self, draft: StepDraft) -> None: ...


class TrajectoryReader(Protocol):
    @property
    def manifest(self) -> Manifest: ...

    def steps(self) -> Sequence[StepRecord]: ...

    def lookup(self, channel: Channel, key: str, occurrence: int) -> StepRecord | None:
        """Exact match on (channel, key, occurrence). Never nearest-neighbour."""
        ...

    def response_frame(self, record: StepRecord) -> Frame | None:
        """Rebuild the recorded response as a Frame, loading blobs as needed."""
        ...

    def request_frame(self, record: StepRecord) -> Frame:
        """Rebuild the recorded request as a Frame, loading blobs as needed."""
        ...

    def verify_chain(self) -> bool:
        """Recompute every hash; False on any mismatch."""
        ...


class CassetteStore(Protocol):
    def writer(self, ref: CassetteRef) -> TrajectoryWriter: ...

    def reader(self, ref: CassetteRef) -> TrajectoryReader: ...

    def exists(self, ref: CassetteRef) -> bool: ...

    def refs(self, corpus: str) -> Iterator[CassetteRef]: ...

    def gc(self, corpus: str) -> int:
        """Delete blobs no manifest references. Returns the number removed."""
        ...


type ServedHook = Callable[[StepRecord], None]
"""Called for each step a replay stage serves from the recording. The runner uses it
to advance the trial clock by the virtual time the step's recorded faults took."""


class CassetteStageFactory(Protocol):
    """Builds the per-trial cassette Interceptor for a mode."""

    def __call__(
        self,
        mode: Mode,
        writer: TrajectoryWriter | None,
        reader: TrajectoryReader | None,
        *,
        on_served: ServedHook | None = None,
    ) -> Interceptor: ...


class StepTicket(msgspec.Struct, frozen=True, kw_only=True):
    step: int
    occurrence: int
    vt_ms: int


class HubInfo(msgspec.Struct, frozen=True, kw_only=True):
    """Everything the stdio proxy needs to join a trajectory in process mode.

    Served as JSON by ``GET /hub/{token}/info`` by the gateway and decoded by the
    proxy. It lives in the contracts because the two are sibling layers.
    """

    run_id: str
    mode: Mode
    cassette_dir: str
    """The cassette directory the proxy replays from (replay modes)."""
    spool_path: str
    """Where the proxy appends its tool-channel StepDrafts; the gateway's writer merges it."""
    fault_plan_path: str | None
    plan_hash: str
    seed: int
    subject: str
    task: str
    trial: int
    eligible: tuple[str, ...]
    """Tool names the fault plan may target in this task."""
    model: str
    """Model id listed by ``GET /t/{token}/v1/models``."""


class BeginRequest(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """Body of ``POST /hub/{token}/begin``."""

    channel: Channel
    key: str


class TrajectoryCoordinator(Protocol):
    """Hands out step numbers, occurrence indexes and virtual time for one trajectory.

    In-process: a local object. Process mode: the gateway hosts it and the stdio
    proxy calls it over loopback HTTP, so both channels share one step order.
    """

    async def begin(self, channel: Channel, key: str) -> StepTicket: ...


# ---------------------------------------------------------------- faults


class FaultSchedule(Protocol):
    """Pure function from coordinates to a fault decision (I3)."""

    def decide(
        self, *, channel: Channel, target: str, ordinal: int, attempt: int, eligible: bool
    ) -> InjectedFault | None: ...


class FaultScheduleFactory(Protocol):
    def __call__(
        self, plan: FaultPlan, plan_hash: str, *, seed: int, subject: str, task: str, trial: int
    ) -> FaultSchedule: ...


# ---------------------------------------------------------------- model providers and quota


class Usage(msgspec.Struct, frozen=True, kw_only=True):
    prompt_tokens: int = 0
    completion_tokens: int = 0


@runtime_checkable
class Provider(Protocol):
    """One upstream model API behind the gateway. No provider-specific code outside adapters."""

    @property
    def name(self) -> str: ...

    async def complete(self, ctx: Context, request: Frame) -> Frame:
        """Send a chat completion request and return the HTTP response as a Frame.
        Raises ProviderError for failures Flightdeck did not inject."""
        ...

    async def aclose(self) -> None: ...


class Reservation(msgspec.Struct, frozen=True, kw_only=True):
    provider: str
    model: str
    estimated_tokens: int
    id: int


class QuotaLedger(Protocol):
    """Persistent per-provider, per-model accounting by minute and UTC day (I8)."""

    def reserve(self, provider: str, model: str, estimated_tokens: int) -> Reservation:
        """Reserve one request. Raises QuotaExhaustedError if any limit would be exceeded."""
        ...

    def settle(self, reservation: Reservation, used_tokens: int, *, succeeded: bool) -> None:
        """Record what the request really cost. Failed attempts count too."""
        ...

    def close(self) -> None:
        """Release the ledger's storage. The provider that owns the ledger calls it once."""
        ...


# ---------------------------------------------------------------- subjects, seen structurally


class TaskLike(Protocol):
    @property
    def id(self) -> str: ...

    @property
    def subject(self) -> str: ...

    @property
    def fault_eligible(self) -> tuple[str, ...]: ...

    @property
    def era(self) -> str: ...

    @property
    def expected_status(self) -> str:
        """The final status a correct agent declares: ``done`` or ``failed``."""
        ...


class CheckResultLike(Protocol):
    @property
    def passed(self) -> bool: ...

    @property
    def duplicate_side_effect(self) -> bool: ...

    @property
    def policy_violation(self) -> bool: ...

    @property
    def state_digest(self) -> str: ...


class FinalStatusLike(Protocol):
    @property
    def status(self) -> str: ...

    @property
    def summary(self) -> str: ...


class Suite(Protocol):
    """What the runner needs from flightdeck_subjects, loaded by import string from
    flightdeck.toml so flightdeck never imports subjects statically."""

    def tasks(self) -> Sequence[TaskLike]: ...

    def seed_state(self, task_id: str, dest: Path) -> None:
        """Write the task's seed database to ``dest`` atomically."""
        ...

    def check(self, task_id: str, state: Path, final: FinalStatusLike) -> CheckResultLike: ...

    def tool_server(self, subject: str, state: Path) -> object:
        """An MCP SDK server object (``mcp.server.mcpserver.MCPServer``) bound to the
        state file ``state``. It opens the file on every request, so the runner can
        replace the file atomically between trials and keep the server alive."""
        ...

    def tool_server_command(self, subject: str, state: Path) -> list[str]:
        """argv that runs the same server over stdio as a subprocess (process mode)."""
        ...

    async def run_agent(
        self,
        agent: str,
        task_id: str,
        *,
        model_base_url: str,
        model: str,
        http_transport: object,
        mcp_transport: object,
        sleep: Callable[[float], Awaitable[None]],
    ) -> FinalStatusLike:
        """Run one agent on one task with injected dependencies (configuration only).

        ``http_transport`` is an ``httpx.AsyncBaseTransport``; ``mcp_transport`` is an
        object the MCP SDK ``Client`` accepts (flightdeck_core.sdk_bridge.ClientTransport)."""
        ...

    def simulated_policy(self) -> SimulatedPolicy: ...


class SimulatedPolicy(Protocol):
    """The seeded scripted model. Lives in flightdeck_subjects.simulated."""

    def respond(
        self, task_id: str, request: Mapping[str, object], draw: Callable[[str], float], competence: float
    ) -> dict[str, object]:
        """Return an OpenAI-compatible chat.completion body for ``request``.
        ``draw(purpose)`` returns the seeded uniform for this exchange and purpose."""
        ...


# ---------------------------------------------------------------- statistics and gate


class TaskOutcomes(msgspec.Struct, frozen=True, kw_only=True):
    task: str
    passes: int
    trials: int


class IntervalLike(Protocol):
    """flightdeck.stats imports nothing from Flightdeck, so it returns its own
    interval type; this is the shape the rest of Flightdeck relies on."""

    @property
    def estimate(self) -> float: ...

    @property
    def lo(self) -> float: ...

    @property
    def hi(self) -> float: ...


class Estimator(Protocol):
    def estimate(self, counts: Sequence[tuple[int, int]], k: int) -> IntervalLike:
        """``counts`` holds (passes, trials) per task."""
        ...


class TrialKey(msgspec.Struct, frozen=True, kw_only=True):
    """A paired trial coordinate: baseline and candidate share it."""

    task: str
    fault_plan: str
    seed: int
    trial: int


class TrialRecord(msgspec.Struct, frozen=True, kw_only=True):
    key: TrialKey
    agent: str
    outcome: TrialOutcome
    trajectory_hash: str
    tokens: int


class TrialExecutor(Protocol):
    """Runs (or replays) trials for the gate. Implemented by the runner."""

    async def replay_clean(self, agent: str, key: TrialKey) -> bool:
        """Replay the recorded baseline trajectory against ``agent``. True if no divergence."""
        ...

    async def run(self, agent: str, key: TrialKey) -> TrialRecord:
        """Run one live trial (replay-then-live against the baseline cassette if present)."""
        ...

    def recorded(self, agent: str, key: TrialKey) -> TrialRecord | None:
        """A stored outcome for this agent and key, at zero cost, if one exists."""
        ...


class GateStrategy(Protocol):
    @property
    def strategy(self) -> Strategy: ...

    async def decide(
        self, executor: TrialExecutor, baseline: str, candidate: str, keys: Sequence[TrialKey]
    ) -> GateResult: ...


__all__ = [
    "CassetteRef",
    "CassetteStageFactory",
    "CassetteStore",
    "CheckResultLike",
    "Clock",
    "Decision",
    "DraftSpool",
    "Estimator",
    "FaultSchedule",
    "FaultScheduleFactory",
    "FinalStatusLike",
    "GateStrategy",
    "IntervalLike",
    "ManifestBuilder",
    "Provider",
    "QuotaLedger",
    "Reservation",
    "SimulatedPolicy",
    "StepDraft",
    "StepTicket",
    "Suite",
    "TaskLike",
    "TaskOutcomes",
    "TrajectoryCoordinator",
    "TrajectoryReader",
    "TrajectoryWriter",
    "TrialExecutor",
    "TrialKey",
    "TrialRecord",
    "Usage",
]
