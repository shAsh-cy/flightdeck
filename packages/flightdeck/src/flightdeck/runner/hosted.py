"""Process mode on the gateway's side (docs/ADR/0003-execution-modes.md).

``flightdeck gateway --task ID`` hosts one trajectory. The agent and its tool
servers are separate processes: the agent calls the model API under the
trajectory's token, and ``flightdeck proxy`` wraps each tool server and joins the
trajectory through the hub (``/hub/{token}/info`` and ``/begin``). The gateway owns
the step order, the model pipeline and the cassette writer; the proxy runs the
tool pipeline and appends its steps to a spool file that the writer merges.

The agent's final status reaches the gateway through ``POST /hub/{token}/finish``;
only then is the state checked and the cassette written. A trajectory that is
never finished leaves no cassette, only the spool.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

import msgspec

from flightdeck.canonical.clock import VirtualClock
from flightdeck.cassette.spool import read_spool
from flightdeck.contracts.cassette import Mode, TrialOutcome, Verdict
from flightdeck.contracts.errors import ConfigError, FlightdeckError, InfrastructureError
from flightdeck.contracts.ports import (
    CassetteStore,
    FinalStatusLike,
    HubInfo,
    StepDraft,
    Suite,
    TaskLike,
    TrajectoryReader,
    TrajectoryWriter,
)
from flightdeck.runner.observe import (
    ExchangeLog,
    ForwardMeter,
    MeteredUpstream,
    ObservedExchanger,
    TrialIncidents,
    describe,
    describe_divergence,
    redact_text,
)
from flightdeck.runner.ports import HarnessParts, LoadedPlanLike, TrajectorySessionLike
from flightdeck.runner.spec import TrialResult, TrialSpec
from flightdeck.runner.trial import (
    ManifestFields,
    ManifestInfo,
    expected_status,
    replay_mismatch,
    replayed_time,
    seed_state,
    write_cassette,
)
from flightdeck.runner.verdict import checked_outcome, unfinished_outcome
from flightdeck_core.types import Channel, Context, Exchanger, Upstream

__all__ = ["HostSettings", "HostedTrial", "ProcessHost", "result_payload"]

SPOOL_FILE: Final = "tool-steps.spool"
HOSTED_MODES: Final = frozenset({Mode.RECORD, Mode.REPLAY})


@dataclass(frozen=True, slots=True, kw_only=True)
class HostSettings:
    """Where a hosted trajectory keeps its files and what its manifest records."""

    cassette_root: Path
    """Root of the cassette store, so the proxy can find the recording to replay."""
    work_root: Path
    """Machine-local folder for each trajectory's state file and spool."""
    fault_plans: Path
    manifest_info: ManifestInfo


@dataclass(slots=True, kw_only=True)
class HostedTrial:
    """One hosted trajectory. Mutable only through the collectors it holds."""

    spec: TrialSpec
    plan: LoadedPlanLike
    info: HubInfo
    state: Path
    spool: Path
    clock: VirtualClock = field(default_factory=VirtualClock)
    log: ExchangeLog = field(default_factory=ExchangeLog)
    incidents: TrialIncidents = field(default_factory=TrialIncidents)
    meter: ForwardMeter = field(default_factory=ForwardMeter)
    reader: TrajectoryReader | None = None
    writer: TrajectoryWriter | None = None
    session: TrajectorySessionLike | None = None
    result: TrialResult | None = None

    @property
    def token(self) -> str:
        return self.spec.token()


def result_payload(result: TrialResult) -> dict[str, object]:
    """What ``POST /hub/{token}/finish`` answers."""
    spec = result.spec
    return {
        "run_id": spec.run_id,
        "task": spec.task,
        "fault_plan": spec.fault_plan,
        "mode": spec.mode.value,
        "verdict": result.outcome.verdict.value,
        "outcome": msgspec.to_builtins(result.outcome),
        "trajectory_hash": result.trajectory_hash,
        "cassette": result.cassette,
        "matched": result.matched,
        "model_forwards": result.model_forwards,
        "live_tokens": result.live_tokens,
    }


def observe_tool_steps(trial: HostedTrial, drafts: Sequence[StepDraft]) -> None:
    """Add the proxy's steps to the trial's exchange log, as the in-process harness
    would have seen them."""
    for draft in drafts:
        trial.log.contexts.append(
            Context(
                channel=draft.channel,
                era=draft.era,
                run_id=trial.spec.run_id,
                task_id=trial.spec.task,
                trial_index=trial.spec.trial,
                step_index=draft.step,
                virtual_time_ms=draft.vt_ms,
                request_key=draft.key,
                occurrence=draft.occurrence,
            )
        )
        trial.log.observe(draft.channel, draft.request, draft.response)


class ProcessHost:
    """Hosts process-mode trajectories. Implements the gateway's SessionRegistry and
    TrajectoryFinisher (flightdeck.gateway.ports)."""

    def __init__(
        self,
        parts: HarnessParts,
        suite: Suite,
        cassettes: CassetteStore,
        settings: HostSettings,
        on_result: Callable[[TrialResult], None] | None = None,
    ) -> None:
        self._parts = parts
        self._suite = suite
        self._cassettes = cassettes
        self._settings = settings
        self._on_result = on_result
        self._tasks: Mapping[str, TaskLike] = {task.id: task for task in suite.tasks()}
        self._trials: dict[str, HostedTrial] = {}

    def task(self, task_id: str) -> TaskLike:
        try:
            return self._tasks[task_id]
        except KeyError:
            raise ConfigError(f"the suite has no task {task_id!r}") from None

    # ------------------------------------------------------------ opening

    def open(self, spec: TrialSpec) -> HostedTrial:
        """Seed the task's state, prepare the cassette and the model pipeline, and
        start routing the trajectory's token."""
        if spec.mode not in HOSTED_MODES:
            raise ConfigError(f"process mode records or replays, not {spec.mode.value!r}")
        task = self.task(spec.task)
        plan = self._parts.plans.load(spec.fault_plan)
        folder = self._settings.work_root / spec.token()
        state, spool = folder / f"{spec.subject}.sqlite", folder / SPOOL_FILE
        seed_state(self._suite, spec.task, state)
        spool.unlink(missing_ok=True)
        trial = HostedTrial(
            spec=spec, plan=plan, info=self._hub_info(spec, plan, task, spool), state=state, spool=spool
        )
        if spec.mode is Mode.RECORD:
            trial.writer = self._cassettes.writer(spec.ref)
        else:
            trial.reader = self._cassettes.reader(spec.ref)
        trial.session = self._session(trial)
        self._trials[trial.token] = trial
        return trial

    def _hub_info(self, spec: TrialSpec, plan: LoadedPlanLike, task: TaskLike, spool: Path) -> HubInfo:
        settings = self._settings
        return HubInfo(
            run_id=spec.run_id,
            mode=spec.mode,
            cassette_dir=str(settings.cassette_root / spec.corpus / spec.ref.path()),
            spool_path=str(spool),
            fault_plan_path=str(settings.fault_plans / f"{spec.fault_plan}.toml"),
            plan_hash=plan.plan_hash,
            seed=spec.seed,
            subject=spec.subject,
            task=spec.task,
            trial=spec.trial,
            eligible=tuple(task.fault_eligible),
            model=spec.model,
        )

    def _session(self, trial: HostedTrial) -> TrajectorySessionLike:
        """The trajectory session with the model pipeline. Tool exchanges arrive from
        the proxy, which takes its step tickets from this session's coordinator."""
        parts, spec = self._parts, trial.spec
        schedule = parts.schedule(
            trial.plan.plan, trial.plan.plan_hash, seed=spec.seed, subject=spec.subject, task=spec.task,
            trial=spec.trial,
        )  # fmt: skip
        cassette = parts.cassette_stage(
            spec.mode, trial.writer, trial.reader, on_served=replayed_time(trial.clock)
        )
        faults = parts.fault_stage(schedule, trial.clock, Channel.MODEL, frozenset({spec.model}))
        stages = (("policy", parts.noop_policy), ("cassette", cassette), ("faults", faults))
        pipeline = parts.pipeline(
            stages, parts.redactor, self._model_upstream(trial), parts.model_renderer(trial.clock)
        )
        exchangers: dict[Channel, Exchanger] = {
            Channel.MODEL: ObservedExchanger(pipeline, Channel.MODEL, trial.log, trial.incidents)
        }
        coordinator = parts.coordinator(trial.clock)
        return parts.session(spec.run_id, spec.task, spec.trial, coordinator, exchangers)

    def _model_upstream(self, trial: HostedTrial) -> Upstream:
        parts = self._parts
        if trial.spec.mode is Mode.REPLAY:
            return parts.replay_upstream()
        provider = parts.providers.for_trial(trial.spec, trial.plan.plan_hash)
        return MeteredUpstream(parts.provider_upstream(provider), trial.meter, trial.incidents)

    # ------------------------------------------------------------ the gateway's registry

    def _open_trial(self, token: str) -> HostedTrial | None:
        trial = self._trials.get(token)
        return None if trial is None or trial.result is not None else trial

    def get(self, token: str) -> TrajectorySessionLike | None:
        trial = self._open_trial(token)
        return None if trial is None else trial.session

    def info(self, token: str) -> HubInfo | None:
        trial = self._open_trial(token)
        return None if trial is None else trial.info

    def report_infrastructure_error(self, token: str, error: InfrastructureError) -> None:
        trial = self._open_trial(token)
        if trial is not None:
            trial.incidents.note(error)

    async def finish(self, token: str, final: FinalStatusLike | None) -> bytes | None:
        """Conclude the trajectory once; later calls answer with the same result."""
        trial = self._trials.get(token)
        if trial is None:
            return None
        if trial.result is None:
            trial.result = self._conclude(trial, final)
            if self._on_result is not None:
                self._on_result(trial.result)
        return msgspec.json.encode(result_payload(trial.result))

    # ------------------------------------------------------------ concluding

    def _conclude(self, trial: HostedTrial, final: FinalStatusLike | None) -> TrialResult:
        try:
            observe_tool_steps(trial, read_spool(trial.spool))
        except FlightdeckError as exc:
            return self._unfinished(trial, (Verdict.ERRORED, describe(exc)))
        if trial.spec.mode is Mode.REPLAY:
            return self._replay_result(trial, final)
        return self._live_result(trial, final)

    def _failure_reason(self, trial: HostedTrial) -> tuple[Verdict, str] | None:
        incidents = trial.incidents
        if incidents.divergence is not None:
            return Verdict.DIVERGED, describe_divergence(incidents.divergence)
        for error in (incidents.infrastructure, incidents.quota):
            if error is not None:
                return Verdict.ERRORED, redact_text(self._parts.redactor, describe(error))
        return None

    def _live_result(self, trial: HostedTrial, final: FinalStatusLike | None) -> TrialResult:
        unfinished = self._failure_reason(trial)
        if unfinished is None and final is None:
            unfinished = (Verdict.ERRORED, "the agent declared no final status")
        if unfinished is not None or final is None or trial.writer is None:
            return self._unfinished(trial, unfinished or (Verdict.ERRORED, "no cassette writer"))
        spec, task = trial.spec, self.task(trial.spec.task)
        check = self._suite.check(task.id, trial.state, final)
        outcome = checked_outcome(expected_status(task), final, check, trial.log)
        trial.writer.add_spool(trial.spool)
        fields = ManifestFields(
            spec=spec,
            plan_hash=trial.plan.plan_hash,
            corpus=spec.corpus,
            outcome=outcome,
            state_digest=check.state_digest,
        )
        trajectory_hash = write_cassette(trial.writer, self._settings.manifest_info, fields)
        return self._result(trial, outcome, trajectory_hash, matched=False)

    def _replay_result(self, trial: HostedTrial, final: FinalStatusLike | None) -> TrialResult:
        reader = trial.reader
        if reader is None:
            raise ConfigError("strict replay needs a recorded cassette")
        unfinished = self._failure_reason(trial)
        if unfinished is None and not reader.verify_chain():
            unfinished = (Verdict.ERRORED, "chain: the recorded hash chain does not verify")
        if unfinished is None:
            mismatch = replay_mismatch(trial.log, reader, final)
            unfinished = None if mismatch is None else (Verdict.DIVERGED, mismatch)
        if unfinished is not None:
            return self._unfinished(trial, unfinished)
        recorded = reader.manifest
        return self._result(trial, recorded.outcome, recorded.trajectory_hash, matched=True)

    def _unfinished(self, trial: HostedTrial, reason: tuple[Verdict, str]) -> TrialResult:
        outcome = unfinished_outcome(reason[0], reason[1], trial.log)
        return TrialResult(
            spec=trial.spec,
            outcome=outcome,
            trajectory_hash="",
            model_forwards=trial.meter.forwards,
            live_tokens=trial.meter.tokens,
        )

    def _result(
        self, trial: HostedTrial, outcome: TrialOutcome, trajectory_hash: str, *, matched: bool
    ) -> TrialResult:
        spec = trial.spec
        return TrialResult(
            spec=spec,
            outcome=outcome,
            trajectory_hash=trajectory_hash,
            cassette=f"{spec.corpus}/{spec.ref.path()}",
            matched=matched,
            model_forwards=trial.meter.forwards,
            live_tokens=trial.meter.tokens,
        )
