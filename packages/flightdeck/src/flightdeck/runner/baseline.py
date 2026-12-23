"""Where a comparison's baseline outcomes come from: a recorded corpus, or live trials.

The baseline and the candidate are often two versions of one agent, and only one of
them can be in the working tree. The corpus manifests hold the other: who recorded each
trajectory, with which model settings, and what came of it (docs/ADR/0019-gate-baseline.md).
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Self

from flightdeck.contracts.cassette import Manifest
from flightdeck.contracts.errors import ConfigError
from flightdeck.contracts.ports import CassetteStore, TrialExecutor, TrialKey, TrialRecord
from flightdeck.runner.plan import key_of
from flightdeck.runner.store import StoredTrial


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelIdentity:
    """The model a run asks for, as manifests name it."""

    provider: str
    """Provider name from flightdeck.toml."""
    provider_id: str
    """Name and settings digest (runner.identity.provider_identity)."""
    model: str
    simulated: bool

    def record_command(self, corpus: str) -> str:
        return (
            f"flightdeck record --corpus {corpus} --all --provider {self.provider}"
            + ("" if self.simulated else f" --model {self.model}")
        )  # fmt: skip


def corpus_name(model: ModelIdentity, simulated_corpus: str) -> str:
    """The baseline corpus of a provider and model. The simulated model's is published;
    every other one is named after the provider and model that recorded it."""
    if model.simulated:
        return simulated_corpus
    return re.sub(r"[^A-Za-z0-9._-]", "_", f"{model.provider}-{model.model}")


def agent_name(identity: str) -> str:
    """``loop`` for ``loop@0123456789ab``."""
    return identity.partition("@")[0]


@dataclass(frozen=True, slots=True, kw_only=True)
class RecordedCorpus:
    """The trajectories of one corpus as their manifests describe them."""

    name: str
    manifests: Mapping[TrialKey, Manifest]

    @classmethod
    def read(cls, cassettes: CassetteStore, name: str) -> Self:
        found = {key_of(ref): cassettes.reader(ref).manifest for ref in cassettes.refs(name)}
        return cls(name=name, manifests=found)

    def of_agent(self, agent: str, keys: Collection[TrialKey]) -> Self:
        """What ``agent`` recorded for ``keys``, whatever its code was then."""
        kept = {
            key: manifest
            for key, manifest in self.manifests.items()
            if key in keys and agent_name(manifest.agent) == agent
        }
        return type(self)(name=self.name, manifests=kept)

    def require_model(self, model: ModelIdentity) -> None:
        """Refuse a recording of another provider, model or response-shaping settings:
        comparing with it would measure the model as well as the agent."""
        wanted = (model.provider_id, model.model)
        for manifest in self.manifests.values():
            found = (manifest.provider, manifest.model)
            if found != wanted:
                raise ConfigError(
                    f"corpus {self.name!r} was recorded with provider {found[0]} and model {found[1]}, "
                    f"but this run asks for {wanted[0]} and {wanted[1]}; to record a baseline with "
                    f"them, run: {model.record_command(corpus_name(model, self.name))}"
                )

    def recorder(self) -> str:
        """The one code identity that recorded these trajectories."""
        identities = sorted({manifest.agent for manifest in self.manifests.values()})
        if len(identities) != 1:
            raise ConfigError(
                f"corpus {self.name!r} holds recordings of {len(identities)} versions "
                f"({', '.join(identities) or 'none'}), so it is not one baseline; record it again"
            )
        return identities[0]

    def stored(self, run_id: str) -> dict[TrialKey, StoredTrial]:
        """Every trajectory as a stored trial of ``run_id``."""
        return {
            key: StoredTrial(
                run_id=run_id,
                key=key,
                agent=m.agent,
                outcome=m.outcome,
                trajectory_hash=m.trajectory_hash,
                cassette=f"{self.name}/{m.subject}/{m.task}/{m.fault_plan}/s{m.seed}-t{m.trial}",
            )
            for key, m in self.manifests.items()
        }


class LiveBaseline:
    """A TrialExecutor for a baseline with no recording: both sides run.

    The corpus the candidate replays from was then recorded by some other agent, so a
    clean replay says nothing about this baseline and is never reported as one."""

    __slots__ = ("_inner",)

    def __init__(self, inner: TrialExecutor) -> None:
        self._inner = inner

    async def replay_clean(self, agent: str, key: TrialKey) -> bool:  # noqa: ARG002 - see class docstring
        return False

    async def run(self, agent: str, key: TrialKey) -> TrialRecord:
        return await self._inner.run(agent, key)

    def recorded(self, agent: str, key: TrialKey) -> TrialRecord | None:
        return self._inner.recorded(agent, key)


__all__ = ["LiveBaseline", "ModelIdentity", "RecordedCorpus", "agent_name", "corpus_name"]
