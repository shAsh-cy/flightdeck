"""The gate's TrialExecutor (flightdeck.contracts.ports): replay, live trials and stored
outcomes for the baseline and candidate agents."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from flightdeck.contracts.cassette import Mode
from flightdeck.contracts.errors import ConfigError
from flightdeck.contracts.ports import CassetteStore, TrialKey, TrialRecord
from flightdeck.runner.batch import stored_trial
from flightdeck.runner.harness import Harness
from flightdeck.runner.plan import SpecFactory
from flightdeck.runner.store import SqliteRunStore
from flightdeck.runner.trial import TrialRunner, branch_corpus


@dataclass(frozen=True, slots=True, kw_only=True)
class AgentBinding:
    """An agent the gate can run: its suite name, its code identity and the runner bound
    to the suite that holds its code."""

    name: str
    identity: str
    runner: TrialRunner


class GateExecutor:
    """Runs and replays trials for the gate, keyed by agent identity.

    Live trials are stored in ``run_id``; replays are checks, not trials, and are not.
    """

    __slots__ = ("_agents", "_cassettes", "_factory", "_harness", "_run_id", "_store")

    def __init__(
        self,
        harness: Harness,
        store: SqliteRunStore,
        cassettes: CassetteStore,
        factory: SpecFactory,
        agents: Mapping[str, AgentBinding],
        run_id: str,
    ) -> None:
        self._harness = harness
        self._store = store
        self._cassettes = cassettes
        self._factory = factory
        self._agents = agents
        self._run_id = run_id

    def _binding(self, agent: str) -> AgentBinding:
        try:
            return self._agents[agent]
        except KeyError:
            raise ConfigError(f"the gate has no agent {agent!r}; known: {', '.join(self._agents)}") from None

    async def replay_clean(self, agent: str, key: TrialKey) -> bool:
        """Strict replay of the recorded baseline trajectory. True only when it completes
        without divergence and reproduces the recorded chain and final status."""
        binding = self._binding(agent)
        if not self._cassettes.exists(self._factory.ref(key)):
            return False
        spec = self._factory.for_agent(binding.name, binding.identity).spec(self._run_id, key, Mode.REPLAY)
        result = await self._harness.run_one(spec, binding.runner)
        return result.matched

    async def run(self, agent: str, key: TrialKey) -> TrialRecord:
        """A live trial: replay-then-live against the baseline cassette when one exists,
        otherwise a fresh recording. Either way the trajectory is written to the agent's
        branch corpus, never into the baseline corpus."""
        binding = self._binding(agent)
        factory = self._factory.for_agent(binding.name, binding.identity)
        if self._cassettes.exists(self._factory.ref(key)):
            spec = factory.spec(self._run_id, key, Mode.REPLAY_THEN_LIVE)
        else:
            branch = branch_corpus(self._factory.corpus, binding.identity)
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
        """A stored pass or fail for this agent and key, at zero cost (tokens 0)."""
        stored = self._store.recorded(self._binding(agent).identity, key)
        if stored is None:
            return None
        return TrialRecord(
            key=key,
            agent=stored.agent,
            outcome=stored.outcome,
            trajectory_hash=stored.trajectory_hash,
            tokens=0,
        )


__all__ = ["AgentBinding", "GateExecutor"]
