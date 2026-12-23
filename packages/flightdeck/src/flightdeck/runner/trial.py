"""One trial in the in-process harness (docs/ADR/0003-execution-modes.md).

The agent coroutine, both pipelines, the model provider and a long-lived tool server
share one event loop. The agent gets its dependencies through configuration only: an
httpx transport bound to the gateway app and an MCP transport bound to the tool
pipeline. Messages still travel as bytes, so framing, redaction, keys and recording
are the production code paths.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, cast

import httpx
import msgspec

from flightdeck.canonical.clock import VirtualClock
from flightdeck.contracts.cassette import FORMAT_VERSION, Manifest, Mode, StepRecord, TrialOutcome, Verdict
from flightdeck.contracts.errors import (
    ConfigError,
    FlightdeckError,
    QuotaExhaustedError,
    ToolServerError,
)
from flightdeck.contracts.ports import (
    CassetteRef,
    CassetteStore,
    FinalStatusLike,
    ServedHook,
    Suite,
    TaskLike,
    TrajectoryReader,
    TrajectoryWriter,
)
from flightdeck.faults.stage import ServedExchange
from flightdeck.faults.timing import elapsed_ms
from flightdeck.runner.observe import (
    ExchangeLog,
    ForwardMeter,
    MeteredUpstream,
    ObservedExchanger,
    StepNotes,
    StepWatch,
    TrialIncidents,
    describe,
    describe_divergence,
    redact_text,
)
from flightdeck.runner.ports import (
    FaultStageLike,
    HarnessParts,
    LoadedPlanLike,
    PumpedUpstream,
    StatePaths,
    TrajectorySessionLike,
)
from flightdeck.runner.shadow import ShadowedCassette
from flightdeck.runner.spec import TrialResult, TrialSpec
from flightdeck.runner.verdict import (
    checked_outcome,
    final_status_of,
    trajectory_mismatch,
    unfinished_outcome,
    with_counts,
)
from flightdeck_core.types import (
    Channel,
    Context,
    Era,
    Exchanger,
    Frame,
    FrameKind,
    Interceptor,
    Transport,
    Upstream,
)

logger = logging.getLogger(__name__)

GATEWAY_ORIGIN: Final = "http://flightdeck.local"
DEFAULT_TRIAL_TIMEOUT_S: Final = 600.0
"""A real-time bound on one trial. Agents sleep on the virtual clock, so with the
simulated model only a hang reaches it; the trial is then a ``fail`` (the agent did not
finish). Real models are slow on CPU, so providers set their own bound
(ProviderConfig.trial_timeout_s)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ManifestInfo:
    """Versions written into every manifest. Owned by the cassette and redaction packages."""

    recorder_version: str
    normalisation_rules: str
    redaction_rules: str


def era_of(value: str) -> Era:
    try:
        return Era(value)
    except ValueError as exc:
        raise ConfigError(f"unknown MCP era {value!r}") from exc


def seed_state(suite: Suite, task_id: str, dest: Path) -> None:
    """Write the task's seed database to ``dest`` atomically.

    The long-lived tool server opens the file on every request, so the file is built
    beside it and renamed into place. Stale SQLite sidecar files from the previous
    trial are removed first: a leftover write-ahead log would be applied to the new file.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    staging = dest.with_name(dest.name + ".seeding")
    staging.unlink(missing_ok=True)
    suite.seed_state(task_id, staging)
    for suffix in ("-wal", "-shm", "-journal"):
        dest.with_name(dest.name + suffix).unlink(missing_ok=True)
    staging.replace(dest)


def branch_corpus(corpus: str, agent_id: str) -> str:
    """Where replay-then-live branches of ``agent_id`` are written, beside the baseline.

    One path component: the cassette store refuses separators in a corpus name.
    """
    return f"{corpus}-branches-{agent_id.replace('@', '-')}"


class ChannelExchanger:
    """The trajectory session seen as an Exchanger for one channel, for the tool proxy.

    The session builds every Context itself (it owns step order), so the proxy's
    context factory is never consulted.
    """

    __slots__ = ("_channel", "_era", "_session")

    def __init__(self, session: TrajectorySessionLike, channel: Channel, era: Era) -> None:
        self._session = session
        self._channel = channel
        self._era = era

    async def exchange(self, request: Frame, context_for: object) -> Frame | None:  # noqa: ARG002 - see class docstring
        return await self._session.exchange(self._channel, self._era, request)


async def session_builds_contexts(frame: Frame) -> Context:
    """Context factory handed to the proxy loop; ChannelExchanger never calls it."""
    raise ToolServerError(f"tool frame {frame.method!r} bypassed the trajectory session")


@dataclass(slots=True, kw_only=True)
class _Trial:
    """Everything one trial is wired from. Mutable only through the collectors it holds."""

    spec: TrialSpec
    plan: LoadedPlanLike
    clock: VirtualClock
    log: ExchangeLog
    incidents: TrialIncidents
    tool_meter: ForwardMeter
    model_meter: ForwardMeter
    reader: TrajectoryReader | None
    written_ref: CassetteRef | None
    writer: TrajectoryWriter | None
    agent_end: Transport
    proxy_end: Transport
    upstream_end: Transport
    server_end: Transport
    notes: StepNotes
    session: TrajectorySessionLike | None = None
    tool_upstream: PumpedUpstream | None = None


class TrialRunner:
    """Runs one trial on one worker and decides its outcome."""

    def __init__(
        self,
        parts: HarnessParts,
        suite: Suite,
        cassettes: CassetteStore,
        manifest_info: ManifestInfo,
        *,
        timeout_s: float = DEFAULT_TRIAL_TIMEOUT_S,
    ) -> None:
        self._parts = parts
        self._suite = suite
        self._cassettes = cassettes
        self._info = manifest_info
        self._timeout_s = timeout_s
        self._tasks: Mapping[str, TaskLike] = {task.id: task for task in suite.tasks()}

    @property
    def timeout_s(self) -> float:
        return self._timeout_s

    @property
    def parts(self) -> HarnessParts:
        return self._parts

    @property
    def manifest_info(self) -> ManifestInfo:
        return self._info

    def task(self, task_id: str) -> TaskLike:
        try:
            return self._tasks[task_id]
        except KeyError:
            raise ConfigError(f"the suite has no task {task_id!r}") from None

    async def run(self, spec: TrialSpec, worker: StatePaths) -> TrialResult:
        """Run ``spec``.

        Raised: configuration errors (an unknown task, plan or mode, a missing cassette),
        which would fail every trial alike, and QuotaExhaustedError, which stops the run
        so it can be resumed. A failure while setting up, or of Flightdeck's components
        and dependencies while the agent runs, becomes an ``errored`` outcome with its
        reason. An exception from the agent's own code, or an agent that does not finish
        within the timeout, is a ``fail`` with the error recorded (docs/ADR/0012-gate-tests.md,
        addendum 2026-12-20).
        """
        task = self.task(spec.task)
        trial = self._assemble(spec, self._parts.plans.load(spec.fault_plan))
        try:
            seed_state(self._suite, spec.task, worker.state_path(spec.subject))
            trial.session = self._session(trial, task)
        except (ConfigError, QuotaExhaustedError):
            raise
        except Exception as exc:  # noqa: BLE001 - the trial supervisor boundary: setup failed
            outcome = unfinished_outcome(Verdict.ERRORED, self._redacted(describe(exc)), trial.log)
            return self._result(trial, outcome, "", None)
        final, failure = await self._drive(trial, worker)
        return self._conclude(trial, task, worker, final, failure)

    def _conclude(
        self,
        trial: _Trial,
        task: TaskLike,
        worker: StatePaths,
        final: FinalStatusLike | None,
        failure: Exception | None,
    ) -> TrialResult:
        if trial.incidents.quota is not None:
            raise trial.incidents.quota
        if isinstance(failure, QuotaExhaustedError):
            raise failure
        if failure is not None:
            trial.incidents.note(failure)
        if trial.spec.mode is Mode.REPLAY:
            return self._replay_result(trial, final, failure)
        return self._live_result(trial, task, worker, final, failure)

    # ------------------------------------------------------------ assembly

    def _cassette_io(self, spec: TrialSpec) -> tuple[TrajectoryReader | None, CassetteRef | None]:
        """The recording to replay from, if any, and where to write, if anywhere."""
        if spec.mode is Mode.RECORD:
            return None, spec.ref
        reader = self._cassettes.reader(spec.ref)
        if spec.mode is Mode.REPLAY:
            return reader, None
        if spec.mode is Mode.REPLAY_THEN_LIVE:
            branch = spec.branch or branch_corpus(spec.corpus, spec.agent_id)
            return reader, msgspec.structs.replace(spec.ref, corpus=branch)
        raise ConfigError(f"mode {spec.mode.value!r} is not available in the harness")

    def _assemble(self, spec: TrialSpec, plan: LoadedPlanLike) -> _Trial:
        reader, written_ref = self._cassette_io(spec)
        agent_end, proxy_end = self._parts.memory_pair()
        upstream_end, server_end = self._parts.memory_pair()
        return _Trial(
            spec=spec,
            plan=plan,
            clock=VirtualClock(),
            log=ExchangeLog(),
            incidents=TrialIncidents(),
            tool_meter=ForwardMeter(),
            model_meter=ForwardMeter(),
            reader=reader,
            written_ref=written_ref,
            writer=None if written_ref is None else self._cassettes.writer(written_ref),
            agent_end=agent_end,
            proxy_end=proxy_end,
            upstream_end=upstream_end,
            server_end=server_end,
            notes=StepNotes(),
        )

    def _session(self, trial: _Trial, task: TaskLike) -> TrajectorySessionLike:
        parts, spec = self._parts, trial.spec
        schedule = parts.schedule(
            trial.plan.plan,
            trial.plan.plan_hash,
            seed=spec.seed,
            subject=spec.subject,
            task=spec.task,
            trial=spec.trial,
        )
        tool_faults = parts.fault_stage(schedule, trial.clock, Channel.TOOL, frozenset(task.fault_eligible))
        model_faults = parts.fault_stage(schedule, trial.clock, Channel.MODEL, frozenset({spec.model}))
        on_served = replayed_time(trial.clock)
        if spec.mode is Mode.REPLAY_THEN_LIVE and trial.reader is not None:
            faults = {Channel.TOOL: tool_faults, Channel.MODEL: model_faults}
            on_served = observed_by_faults(trial.reader, faults, on_served)
        stage = parts.cassette_stage(spec.mode, trial.writer, trial.reader, on_served=on_served)
        cassette = StepWatch(stage, trial.notes)
        tool_upstream, model_upstream = self._upstreams(trial)
        exchangers: dict[Channel, Exchanger] = {
            Channel.TOOL: self._channel(
                trial, Channel.TOOL, self._shadowed(trial, cassette, tool_faults), tool_faults, tool_upstream
            ),
            Channel.MODEL: self._channel(trial, Channel.MODEL, cassette, model_faults, model_upstream),
        }
        coordinator = parts.coordinator(trial.clock)
        return parts.session(spec.run_id, spec.task, spec.trial, coordinator, exchangers)

    def _shadowed(self, trial: _Trial, cassette: Interceptor, tool_faults: FaultStageLike) -> Interceptor:
        """The tool channel's cassette stage. In replay-then-live every served request
        that reached the tool server when recorded is also run on the live server, so a
        branch and the checker see the prefix's side effects (runner.shadow). Strict
        replay never reaches a tool server."""
        reader, upstream = trial.reader, trial.tool_upstream
        if trial.spec.mode is not Mode.REPLAY_THEN_LIVE or reader is None or upstream is None:
            return cassette
        redactor, incidents = self._parts.redactor, trial.incidents
        return ShadowedCassette(cassette, reader, upstream, tool_faults, redactor, incidents)

    def _upstreams(self, trial: _Trial) -> tuple[Upstream, Upstream]:
        """(tool, model) upstreams. A strict replay gets the cassette's replay upstream on
        both channels, so nothing can reach a tool server or a provider; live modes get
        the real ones, metered so a trial knows what it cost."""
        parts, spec = self._parts, trial.spec
        if spec.mode is Mode.REPLAY:
            return parts.replay_upstream(), parts.replay_upstream()
        tool = parts.transport_upstream(trial.upstream_end, trial.proxy_end)
        trial.tool_upstream = tool
        model = parts.provider_upstream(parts.providers.for_trial(spec, trial.plan.plan_hash))
        return (
            MeteredUpstream(tool, trial.tool_meter, trial.incidents),
            MeteredUpstream(model, trial.model_meter, trial.incidents),
        )

    def _channel(
        self, trial: _Trial, channel: Channel, cassette: Interceptor, faults: Interceptor, upstream: Upstream
    ) -> Exchanger:
        """One channel's pipeline: policy, cassette and faults after redaction, with the
        whole exchange observed."""
        renderers = self._parts.tool_renderer if channel is Channel.TOOL else self._parts.model_renderer
        renderer = renderers(trial.clock)
        stages = (("policy", self._parts.noop_policy), ("cassette", cassette), ("faults", faults))
        pipeline = self._parts.pipeline(stages, self._parts.redactor, upstream, renderer)
        return ObservedExchanger(pipeline, channel, trial.log, trial.incidents)

    # ------------------------------------------------------------ running

    async def _drive(
        self, trial: _Trial, worker: StatePaths
    ) -> tuple[FinalStatusLike | None, Exception | None]:
        """Run the agent. This is the trial supervisor: any failure is returned, not raised."""
        spec, parts = trial.spec, self._parts
        if trial.session is None:
            raise ConfigError("trial session was not assembled")
        token = spec.token()
        parts.gateway_registry.register(token, trial.session, trial.incidents)
        tool_link = ChannelExchanger(trial.session, Channel.TOOL, era_of(spec.era))
        background = [
            asyncio.create_task(parts.serve_tool(worker.server(spec.subject), trial.server_end)),
            asyncio.create_task(parts.proxy(trial.proxy_end, tool_link, session_builds_contexts).run()),
        ]
        if trial.tool_upstream is not None:
            background.append(asyncio.create_task(trial.tool_upstream.run()))
        try:
            agent = self._suite.run_agent(
                spec.agent,
                spec.task,
                model_base_url=f"{GATEWAY_ORIGIN}/t/{token}/v1",
                model=spec.model,
                http_transport=httpx.ASGITransport(app=parts.gateway_app),
                mcp_transport=parts.client_transport(trial.agent_end),
                sleep=trial.clock.sleep,
            )
            async with asyncio.timeout(self._timeout_s) as deadline:
                final = await watched(agent, background)
        except TimeoutError as exc:
            if not deadline.expired():
                return None, exc
            return None, TimeoutError(f"the agent did not finish within {self._timeout_s:g} s")
        except Exception as exc:  # noqa: BLE001 - the trial supervisor boundary: classified in _failure_reason
            return None, exc
        finally:
            parts.gateway_registry.unregister(token)
            await _stop(background, trial)
        return final, None

    # ------------------------------------------------------------ outcomes

    def _failure_reason(self, trial: _Trial, failure: Exception | None) -> tuple[Verdict, str] | None:
        """(verdict, reason) when the trial did not complete with a final status.

        Errored only for failures of Flightdeck or of a dependency it did not inject
        (I5): incidents noted inside the pipelines, and FlightdeckErrors. Anything else
        the agent raised, and the trial timeout, is the agent's failure."""
        incidents = trial.incidents
        if incidents.divergence is not None:
            return Verdict.DIVERGED, describe_divergence(incidents.divergence)
        infrastructure = incidents.infrastructure or incidents.internal
        if infrastructure is not None:
            return Verdict.ERRORED, self._redacted(describe(infrastructure))
        if isinstance(failure, FlightdeckError):
            return Verdict.ERRORED, self._redacted(describe(failure))
        if failure is not None:
            return Verdict.FAIL, self._redacted(describe(failure))
        return None

    def _redacted(self, text: str) -> str:
        return redact_text(self._parts.redactor, text)

    def _replay_result(
        self, trial: _Trial, final: FinalStatusLike | None, failure: Exception | None
    ) -> TrialResult:
        reader = trial.reader
        if reader is None:
            raise ConfigError("strict replay needs a recorded cassette")
        recorded = reader.manifest
        problem = replayed_failure(self._failure_reason(trial, failure), recorded.outcome)
        problem = problem or replay_problem(trial.log, reader, final)
        if problem is not None:
            return self._result(trial, unfinished_outcome(*problem, trial.log), "", None)
        return self._result(
            trial, recorded.outcome, recorded.trajectory_hash, _relative(trial.spec.ref), matched=True
        )

    def _live_result(
        self,
        trial: _Trial,
        task: TaskLike,
        worker: StatePaths,
        final: FinalStatusLike | None,
        failure: Exception | None,
    ) -> TrialResult:
        unfinished = self._failure_reason(trial, failure)
        if unfinished is not None or final is None:
            verdict, reason = unfinished or (Verdict.FAIL, "the agent returned no final status")
            outcome = unfinished_outcome(verdict, reason, trial.log)
            return self._result(trial, outcome, *self._finish_unfinished(trial, outcome))
        if (
            trial.reader is not None
            and not trial.notes.live
            and replay_mismatch(trial.log, trial.reader, final) is None
        ):
            # Replay-then-live never missed and the agent made every recorded exchange
            # and ended with the recorded final status: the recording is the trajectory,
            # so its outcome is the outcome and there is no branch to write. An agent
            # that stopped early or ended differently is scored below on the live
            # state, which the shadow run of the served prefix left (I2).
            recorded = trial.reader.manifest
            outcome = with_counts(recorded.outcome, trial.log)
            return self._result(trial, outcome, recorded.trajectory_hash, _relative(trial.spec.ref))
        check = self._suite.check(task.id, worker.state_path(trial.spec.subject), final)
        outcome = checked_outcome(task.expected_status, final, check, trial.log)
        trajectory_hash, cassette = self._finish(trial, outcome, check.state_digest)
        return self._result(trial, outcome, trajectory_hash, cassette)

    def _finish(self, trial: _Trial, outcome: TrialOutcome, state_digest: str) -> tuple[str, str | None]:
        """Write the cassette with its manifest. Returns (trajectory hash, cassette path)."""
        if trial.writer is None or trial.written_ref is None:
            return "", None
        fields = ManifestFields(
            spec=trial.spec,
            plan_hash=trial.plan.plan_hash,
            corpus=trial.written_ref.corpus,
            outcome=outcome,
            state_digest=state_digest,
            parent=trial.reader.manifest.trajectory_hash if trial.reader is not None else None,
            branch_step=trial.notes.live_from if trial.reader is not None else None,
        )
        for draft in trial.notes.unanswered.values():
            trial.writer.append(draft)
        return write_cassette(trial.writer, self._info, fields), _relative(trial.written_ref)

    def _finish_unfinished(self, trial: _Trial, outcome: TrialOutcome) -> tuple[str, str | None]:
        """Write the steps of a trial that did not complete, if it took any. The checker
        never ran, so the manifest has no state digest. The outcome stands either way: a
        cassette that cannot be written (the disk may be what failed) is only logged."""
        if not trial.log.contexts:
            return "", None
        try:
            return self._finish(trial, outcome, "")
        except (FlightdeckError, OSError) as exc:
            reason = self._redacted(describe(exc))
            logger.warning("no cassette for unfinished trial %s: %s", trial.spec.ref.path(), reason)
            return "", None

    def _result(
        self,
        trial: _Trial,
        outcome: TrialOutcome,
        trajectory_hash: str,
        cassette: str | None,
        *,
        matched: bool = False,
    ) -> TrialResult:
        if outcome.verdict is Verdict.ERRORED:
            spec = trial.spec
            logger.warning(
                "trial %s/%s t%d errored: %s", spec.task, spec.fault_plan, spec.trial, outcome.error
            )
        return TrialResult(
            spec=trial.spec,
            outcome=outcome,
            trajectory_hash=trajectory_hash,
            cassette=cassette,
            matched=matched,
            tool_forwards=trial.tool_meter.forwards,
            model_forwards=trial.model_meter.forwards,
            live_tokens=trial.model_meter.tokens,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ManifestFields:
    """What a trial contributes to its manifest beside the recorder's versions."""

    spec: TrialSpec
    plan_hash: str
    corpus: str
    outcome: TrialOutcome
    state_digest: str
    parent: str | None = None
    branch_step: int | None = None

    def build(self, info: ManifestInfo, trajectory_hash: str, steps: int) -> Manifest:
        spec = self.spec
        return Manifest(
            format_version=FORMAT_VERSION,
            recorder_version=info.recorder_version,
            normalisation_rules=info.normalisation_rules,
            redaction_rules=info.redaction_rules,
            corpus=self.corpus,
            subject=spec.subject,
            task=spec.task,
            agent=spec.agent_id,
            seed=spec.seed,
            trial=spec.trial,
            fault_plan=spec.fault_plan,
            fault_plan_hash=self.plan_hash,
            model=spec.model,
            provider=spec.provider_id or spec.provider,
            era=era_of(spec.era),
            simulated=spec.simulated,
            steps=steps,
            trajectory_hash=trajectory_hash,
            final_state_digest=self.state_digest,
            outcome=self.outcome,
            parent=self.parent,
            branch_step=self.branch_step,
        )


def write_cassette(writer: TrajectoryWriter, info: ManifestInfo, fields: ManifestFields) -> str:
    """Finish ``writer`` with the manifest ``fields`` describe. Returns the trajectory hash."""
    written: list[str] = []

    def build(trajectory_hash: str, steps: int) -> Manifest:
        written.append(trajectory_hash)
        return fields.build(info, trajectory_hash, steps)

    writer.finish(build)
    return written[-1]


def replayed_failure(
    failure: tuple[Verdict, str] | None, recorded: TrialOutcome
) -> tuple[Verdict, str] | None:
    """Why a strict replay did not end as its recording did, or None when it may have.

    A recorded trial that ended with the agent's exception is reproduced only by the same
    exception. Any other exception or timeout, or none, is a change and not an outcome."""
    crashed = recorded.error if recorded.verdict is Verdict.FAIL else None
    if failure is None:
        ended = recorded.error
        return None if ended is None else (Verdict.DIVERGED, f"verdict: the recording ended with {ended}")
    if failure[0] is not Verdict.FAIL:
        return failure
    return None if failure[1] == crashed else (Verdict.DIVERGED, f"agent: {failure[1]}")


def replay_problem(
    log: ExchangeLog, reader: TrajectoryReader, final: FinalStatusLike | None
) -> tuple[Verdict, str] | None:
    """Why a replay that ended as recorded still proves nothing, or None when it matched."""
    if not reader.verify_chain():
        return Verdict.ERRORED, "chain: the recorded hash chain does not verify"
    mismatch = replay_mismatch(log, reader, final)
    return None if mismatch is None else (Verdict.DIVERGED, mismatch)


def replay_mismatch(log: ExchangeLog, reader: TrajectoryReader, final: FinalStatusLike | None) -> str | None:
    """Why a replay that raised nothing still did not reproduce the recording."""
    mismatch = trajectory_mismatch(log.ordered(), reader.steps())
    if mismatch is not None:
        return mismatch
    status, recorded = final_status_of(final), reader.manifest.outcome.final_status
    if status is not recorded:
        return f"final_state: final status {status.value}, recorded {recorded.value}"
    return None


def _relative(ref: CassetteRef) -> str:
    return f"{ref.corpus}/{ref.path()}"


async def watched(agent: Awaitable[FinalStatusLike], background: list[asyncio.Task[None]]) -> FinalStatusLike:
    """The agent's result, unless a background task (the tool proxy or server) fails
    first: then the agent is cancelled and that failure raised. Without this an agent
    waiting for a tool response that will never come would wait for the trial timeout."""
    agent_task = asyncio.ensure_future(agent)
    pending: set[asyncio.Future[Any]] = {agent_task, *background}
    try:
        while agent_task in pending:
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            failed = next(
                (t for t in done if t is not agent_task and not t.cancelled() and t.exception()), None
            )
            if failed is not None and agent_task not in done:
                raise cast(BaseException, failed.exception())
        return agent_task.result()
    finally:
        if not agent_task.done():
            agent_task.cancel()
            await asyncio.gather(agent_task, return_exceptions=True)


async def _stop(background: list[asyncio.Task[None]], trial: _Trial) -> None:
    """Close the trial's transports and background tasks. A background task that already
    failed (a crashed tool server) is an infrastructure error of this trial."""
    for task in background:
        if task.done() and not task.cancelled() and task.exception() is not None:
            exc = task.exception()
            wrapped = (
                exc if isinstance(exc, FlightdeckError) else ToolServerError(describe(exc or Exception()))
            )
            trial.incidents.note(wrapped)
    for end in (trial.agent_end, trial.upstream_end):
        await end.aclose()
    for task in background:
        task.cancel()
    await asyncio.gather(*background, return_exceptions=True)


__all__ = [
    "GATEWAY_ORIGIN",
    "ChannelExchanger",
    "ManifestFields",
    "ManifestInfo",
    "TrialRunner",
    "branch_corpus",
    "era_of",
    "observed_by_faults",
    "replay_mismatch",
    "replayed_failure",
    "replayed_time",
    "seed_state",
    "session_builds_contexts",
    "watched",
    "write_cassette",
]


def replayed_time(clock: VirtualClock) -> ServedHook:
    """Advance the clock by the time a served step's recorded faults took.

    A replayed response skips the fault operators that advanced the clock when it was
    recorded; without this an unchanged agent would reach its next request earlier
    and strict replay would call it a timing miss.
    """

    def advance(record: StepRecord) -> None:
        clock.advance(sum(elapsed_ms(fault) for fault in record.faults))

    return advance


def observed_by_faults(
    reader: TrajectoryReader, faults: Mapping[Channel, FaultStageLike], then: ServedHook
) -> ServedHook:
    """Tell the channel's fault stage about each served step, then run ``then``.

    The cassette stage answers the replayed prefix before the fault stage sees it, so
    without this a replay-then-live branch would number its calls per target from 0,
    lose the prefix's permanent faults and windows, and give stale reads no history:
    the live suffix would face other faults than a live run (docs/ADR/0004). The fault
    stage is told first, at the step's own virtual time, before ``then`` advances the
    clock past it.
    """

    def observe(record: StepRecord) -> None:
        stage = faults.get(record.channel)
        if stage is not None and record.request.kind is FrameKind.REQUEST:
            served = ServedExchange(
                key=record.key,
                occurrence=record.occurrence,
                request=reader.request_frame(record),
                response=reader.response_frame(record),
                faults=record.faults,
            )
            stage.observe_served(served)
        then(record)

    return observe
