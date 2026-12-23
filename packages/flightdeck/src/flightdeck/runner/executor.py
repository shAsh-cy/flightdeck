"""The gate's TrialExecutor (flightdeck.contracts.ports): replay, live trials and stored
outcomes for the baseline and candidate agents."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from flightdeck.contracts.cassette import FinalStatusValue, Mode, TrialOutcome, Verdict
from flightdeck.contracts.errors import ConfigError
from flightdeck.contracts.ports import CassetteRef, CassetteStore, TrialExecutor, TrialKey, TrialRecord
from flightdeck.runner.batch import stored_trial
from flightdeck.runner.harness import Harness
from flightdeck.runner.plan import SpecFactory
from flightdeck.runner.store import ModelSettings, SqliteRunStore, StoredTrial
from flightdeck.runner.trial import TrialRunner, branch_corpus


@dataclass(frozen=True, slots=True, kw_only=True)
class AgentBinding:
    """An agent the gate can run: its suite name, its code identity and the runner bound
    to the suite that holds its code."""

    name: str
    identity: str
    runner: TrialRunner


type AgentLookup = Callable[[str], AgentBinding]
"""The binding for an agent name as the gate passes it; raises KeyError for an unknown one."""


class GateExecutor:
    """Runs and replays trials for the gate, for agents named as the gate names them.

    Live trials are stored in ``run_id``; replays are checks, not trials, and are not.
    ``live_mode`` is the gate's mode: replay-then-live answers from the baseline
    cassette where one exists, record always runs every exchange live.
    """

    __slots__ = ("_agents", "_cassettes", "_factory", "_harness", "_live_mode", "_run_id", "_store")

    def __init__(
        self,
        harness: Harness,
        store: SqliteRunStore,
        cassettes: CassetteStore,
        factory: SpecFactory,
        agents: AgentLookup,
        run_id: str,
        live_mode: Mode = Mode.REPLAY_THEN_LIVE,
    ) -> None:
        if live_mode not in (Mode.REPLAY_THEN_LIVE, Mode.RECORD):
            raise ConfigError(
                f"the gate runs live trials in replay-then-live or record mode, not {live_mode}"
            )
        self._harness = harness
        self._store = store
        self._cassettes = cassettes
        self._factory = factory
        self._agents = agents
        self._run_id = run_id
        self._live_mode = live_mode

    def _binding(self, agent: str) -> AgentBinding:
        try:
            return self._agents(agent)
        except KeyError:
            raise ConfigError(f"the gate has no agent {agent!r}") from None

    async def replay_clean(self, agent: str, key: TrialKey) -> bool:
        """Strict replay of the recorded baseline trajectory. True only when it completes
        without divergence and reproduces the recorded chain and final status."""
        binding = self._binding(agent)
        ref = self._factory.ref(key)
        if not self._cassettes.exists(ref) or not self._same_settings(ref):
            return False
        spec = self._factory.for_agent(binding.name, binding.identity).spec(self._run_id, key, Mode.REPLAY)
        result = await self._harness.run_one(spec, binding.runner)
        return result.matched

    def _same_settings(self, ref: CassetteRef) -> bool:
        """Strict replay never calls the model, so it only proves an agent unaffected when
        the recording was made with this provider, model and response-shaping settings."""
        manifest = self._cassettes.reader(ref).manifest
        factory = self._factory
        return (manifest.provider, manifest.model) == (factory.recorded_provider, factory.model)

    async def run(self, agent: str, key: TrialKey) -> TrialRecord:
        """A live trial: replay-then-live against the baseline cassette when one exists,
        was recorded with this provider, model and response-shaping settings, and the mode
        allows it; otherwise a fresh recording. Either way the trajectory is written to the
        agent's branch corpus, never into the baseline corpus.

        Replay-then-live serves the recorded model responses until the first miss, so a
        recording made with other model settings would hand the candidate the baseline's
        outcome without its own model ever answering."""
        binding = self._binding(agent)
        factory = self._factory.for_agent(binding.name, binding.identity)
        replayable = self._live_mode is Mode.REPLAY_THEN_LIVE
        ref = self._factory.ref(key)
        if replayable and self._cassettes.exists(ref) and self._same_settings(ref):
            spec = factory.spec(self._run_id, key, Mode.REPLAY_THEN_LIVE)
        else:
            branch = self._factory.branch or branch_corpus(self._factory.corpus, binding.identity)
            spec = factory.in_corpus(branch).spec(self._run_id, key, Mode.RECORD)
        result = await self._harness.run_one(spec, binding.runner)
        self._store.record_trial(stored_trial(self._run_id, result))
        return TrialRecord(
            key=key,
            agent=binding.identity,
            outcome=result.outcome,
            trajectory_hash=result.trajectory_hash,
            tokens=result.live_tokens,
        )

    def recorded(self, agent: str, key: TrialKey) -> TrialRecord | None:
        """A stored pass or fail for this agent and key, made with this run's provider and
        model, at zero cost (tokens 0)."""
        factory = self._factory
        settings = ModelSettings(
            provider=factory.provider, provider_id=factory.recorded_provider, model=factory.model
        )
        stored = self._store.recorded(self._binding(agent).identity, key, settings)
        if stored is None:
            return None
        return TrialRecord(
            key=key,
            agent=stored.agent,
            outcome=stored.outcome,
            trajectory_hash=stored.trajectory_hash,
            tokens=0,
        )


_STATISTICAL = frozenset({Verdict.PASS, Verdict.FAIL})


class FrozenBaseline:
    """A TrialExecutor whose baseline answers only from recorded outcomes.

    The process imports the candidate's version of the agent, so a live baseline trial
    here would run the candidate's code under the baseline's name. The baseline's
    outcomes come from the recording of the baseline corpus instead, and a key it has
    no pass or fail for becomes an errored pair (excluded and counted, I5), never a
    live trial. The candidate is passed through to ``inner``.
    """

    __slots__ = ("_baseline", "_identity", "_inner", "_outcomes")

    def __init__(
        self, inner: TrialExecutor, baseline: str, identity: str, outcomes: Mapping[TrialKey, StoredTrial]
    ) -> None:
        self._inner = inner
        self._baseline = baseline
        self._identity = identity
        self._outcomes = dict(outcomes)

    @classmethod
    def from_run(
        cls, inner: TrialExecutor, baseline: str, store: SqliteRunStore, run_id: str
    ) -> FrozenBaseline:
        trials = {t.key: t for t in store.trials(run_id)}
        return cls.from_trials(inner, baseline, store.run(run_id).agent, trials)

    @classmethod
    def from_trials(
        cls, inner: TrialExecutor, baseline: str, identity: str, trials: Mapping[TrialKey, StoredTrial]
    ) -> FrozenBaseline:
        counted = {key: t for key, t in trials.items() if t.outcome.verdict in _STATISTICAL}
        return cls(inner, baseline, identity, counted)

    async def replay_clean(self, agent: str, key: TrialKey) -> bool:
        if agent == self._baseline:
            return False
        return await self._inner.replay_clean(agent, key)

    async def run(self, agent: str, key: TrialKey) -> TrialRecord:
        if agent != self._baseline:
            return await self._inner.run(agent, key)
        stored = self.recorded(agent, key)
        return stored if stored is not None else self._missing(key)

    def recorded(self, agent: str, key: TrialKey) -> TrialRecord | None:
        if agent != self._baseline:
            return self._inner.recorded(agent, key)
        stored = self._outcomes.get(key)
        if stored is None:
            return None
        return TrialRecord(
            key=key,
            agent=stored.agent,
            outcome=stored.outcome,
            trajectory_hash=stored.trajectory_hash,
            tokens=0,
        )

    def _missing(self, key: TrialKey) -> TrialRecord:
        outcome = TrialOutcome(
            verdict=Verdict.ERRORED,
            checker_passed=False,
            final_status=FinalStatusValue.MISSING,
            error=f"the baseline recording has no pass or fail for {key.task}/{key.fault_plan}/t{key.trial}",
        )
        return TrialRecord(key=key, agent=self._identity, outcome=outcome, trajectory_hash="", tokens=0)


@dataclass(frozen=True, slots=True)
class LiveRuns:
    """flightdeck.gate.masking.LiveTrialRunner over an executor whose mode is record, so
    every exchange reaches the tool server and the model."""

    executor: TrialExecutor

    async def run_live(self, agent: str, key: TrialKey) -> TrialRecord:
        return await self.executor.run(agent, key)


__all__ = ["AgentBinding", "AgentLookup", "FrozenBaseline", "GateExecutor", "LiveRuns"]
