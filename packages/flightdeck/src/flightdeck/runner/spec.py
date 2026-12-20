"""What one trial is, and what came out of it."""

from __future__ import annotations

import secrets
from typing import Final

import msgspec

from flightdeck.canonical.hashing import hmac_sha256_hex
from flightdeck.canonical.json import canonical
from flightdeck.contracts.cassette import Mode, TrialOutcome
from flightdeck.contracts.ports import CassetteRef, TrialKey

_TOKEN_KEY: Final = secrets.token_bytes(32)
"""Never written anywhere; a token is only meaningful to the process that issued it."""


class TrialSpec(msgspec.Struct, frozen=True, kw_only=True):
    """One trial: (subject, agent, model and provider, task, fault plan, seed, trial index, mode)."""

    run_id: str
    corpus: str
    """Cassette corpus the trial records into or replays from."""
    agent: str
    """Agent name passed to the suite, for example "loop"."""
    agent_id: str
    """Agent name and code identity, for example "loop@0123456789ab"."""
    provider: str
    """Provider name from flightdeck.toml, for example "simulated"."""
    model: str
    simulated: bool
    subject: str
    task: str
    era: str
    fault_plan: str
    seed: int
    trial: int
    mode: Mode
    provider_id: str = ""
    """Provider name and settings digest (runner.identity.provider_identity); written to
    the manifest's provider field so a replay can tell a recording made with other
    settings. Empty means the bare provider name."""
    branch: str = ""
    """Corpus that live exchanges after a replay-then-live divergence are written to.
    Empty means runner.trial.branch_corpus(corpus, agent_id)."""

    @property
    def key(self) -> TrialKey:
        return TrialKey(task=self.task, fault_plan=self.fault_plan, seed=self.seed, trial=self.trial)

    @property
    def ref(self) -> CassetteRef:
        return CassetteRef(
            corpus=self.corpus,
            subject=self.subject,
            task=self.task,
            fault_plan=self.fault_plan,
            seed=self.seed,
            trial=self.trial,
        )

    def token(self) -> str:
        """Gateway route token: an HMAC of the coordinates under a key drawn once per
        process. The same spec gets the same token within a process and two concurrent
        trials never share one, while another local user cannot compute it from the
        public run id and task. The token never reaches a cassette."""
        coordinates = [self.run_id, self.agent_id, self.subject, self.task, self.fault_plan]
        message = canonical([*coordinates, self.seed, self.trial, self.mode.value])
        return hmac_sha256_hex(_TOKEN_KEY, message)[:32]


class TrialResult(msgspec.Struct, frozen=True, kw_only=True):
    spec: TrialSpec
    outcome: TrialOutcome
    trajectory_hash: str
    """Empty when nothing reproducible was produced (errored or diverged)."""
    cassette: str | None = None
    """Cassette path relative to the cassette root, when one was written."""
    matched: bool = False
    """Strict replay only: the recorded trajectory was reproduced exactly."""
    tool_forwards: int = 0
    """Requests that reached a tool server. A replay must have none."""
    model_forwards: int = 0
    live_tokens: int = 0
    """Tokens reported by the provider for requests that reached it: what the trial cost."""


__all__ = ["TrialResult", "TrialSpec"]
