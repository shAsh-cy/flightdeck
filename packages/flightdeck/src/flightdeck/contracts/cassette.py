"""Cassette source format: manifest and step records.

A cassette is a directory:

    <corpus>/<subject>/<task>/<fault_plan>/s<seed>-t<trial>/
        manifest.json   canonical JSON of Manifest
        frames.jsonl    one canonical JSON StepRecord per line, in step order

Bodies larger than BLOB_THRESHOLD bytes live in ``<corpus>/blobs/<sha256>`` and
are referenced by hash, so blobs are shared and garbage-collected per corpus.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final

import msgspec

from flightdeck_core.types import Channel, Era, FrameKind, Header, InjectedFault

FORMAT_VERSION: Final[int] = 1
BLOB_THRESHOLD: Final[int] = 64 * 1024
GENESIS_HASH: Final[str] = "0" * 64
"""``prev`` of the first step record."""


class Mode(StrEnum):
    """How the cassette stage treats a trajectory."""

    RECORD = "record"
    """Live; every exchange is written."""
    REPLAY = "replay"
    """Strict; a miss raises ReplayDivergenceError and the trial ends as ``diverged``."""
    REPLAY_THEN_LIVE = "replay-then-live"
    """Replay until the first miss, then continue live and record a new branch."""
    EXPLORE = "explore"
    """P2. Nearest-neighbour matching with a drift report. Forbidden inside the gate."""


class Body(msgspec.Struct, frozen=True, kw_only=True, omit_defaults=True):
    """A message body. Exactly one of text, b64 or blob is set.

    ``text`` holds the exact bytes when they are valid UTF-8, so replay can serve
    the same bytes that were recorded (canonical JSON of the record escapes it).
    """

    size: int
    text: str | None = None
    b64: str | None = None
    blob: str | None = None
    """sha256 hex of the payload stored under <corpus>/blobs/."""


class Message(msgspec.Struct, frozen=True, kw_only=True, omit_defaults=True):
    """One recorded frame without its channel (the step carries that)."""

    kind: FrameKind
    body: Body
    method: str | None = None
    status: int | None = None
    headers: tuple[Header, ...] = ()


class StepRecord(msgspec.Struct, frozen=True, kw_only=True, omit_defaults=True):
    """One exchange: a request and its response (None for notifications).

    ``hash`` is sha256 hex of canonical JSON of this record with ``hash`` removed.
    It covers ``prev``, so the last hash identifies the whole trajectory.
    """

    step: int
    channel: Channel
    era: Era
    key: str
    """Request key (see flightdeck_core.types.Context.request_key). Empty for unknown frames."""
    occurrence: int
    vt_ms: int
    request: Message
    prev: str
    hash: str
    response: Message | None = None
    faults: tuple[InjectedFault, ...] = ()


class Verdict(StrEnum):
    """How a trial ended."""

    PASS = "pass"  # noqa: S105 - a verdict, not a password
    """The checker passed and no safety outcome occurred."""
    FAIL = "fail"
    """The agent failed the task. Counted in statistics."""
    DIVERGED = "diverged"
    """Strict replay saw an unrecorded request. Not an agent failure; it is a change."""
    ERRORED = "errored"
    """Infrastructure failure Flightdeck did not inject. Excluded from statistics (I5)."""


class FinalStatusValue(StrEnum):
    """The status an agent declares at the end of a task."""

    DONE = "done"
    FAILED = "failed"
    UNCONFIRMED = "unconfirmed"
    MISSING = "missing"
    """The agent ended without a parseable final status (for example step budget)."""


class TrialOutcome(msgspec.Struct, frozen=True, kw_only=True):
    """Outcome of one trial, computed from state by the subject's checker, never from text."""

    verdict: Verdict
    checker_passed: bool
    final_status: FinalStatusValue
    false_confirmation: bool = False
    """Status ``done`` while the checker fails."""
    duplicate_side_effect: bool = False
    """More than one effect for one logical action."""
    policy_violation: bool = False
    steps: int = 0
    tool_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    error: str | None = None
    """For ``errored`` and ``diverged``: a one-line reason."""


class Manifest(msgspec.Struct, frozen=True, kw_only=True):
    """Describes one recorded trajectory."""

    format_version: int
    recorder_version: str
    normalisation_rules: str
    """Versioned rule set id, for example "norm-tool-v1+norm-model-v1"."""
    redaction_rules: str
    corpus: str
    subject: str
    task: str
    agent: str
    """Agent name and code identity, for example "loop@<sha256 of agent sources, 12 hex>"."""
    seed: int
    trial: int
    fault_plan: str
    fault_plan_hash: str
    model: str
    provider: str
    """Provider name and a digest of the settings that shape its responses, for example
    "simulated@<12 hex>" (kind, model, competence for the simulated provider, extra_body).
    Replay is called clean only when this matches the candidate's (runner.identity)."""
    era: Era
    """MCP era used on the tool channel."""
    simulated: bool
    """True when the model was the simulated model: not a measurement of any LLM."""
    steps: int
    trajectory_hash: str
    final_state_digest: str
    """sha256 hex of the checker's canonical dump of the final subject state. Empty when the
    trial ended before the checker ran."""
    outcome: TrialOutcome
    parent: str | None = None
    """For a replay-then-live branch: the trajectory hash it diverged from."""
    branch_step: int | None = None
    seal: str | None = None
    """sha256 of the canonical manifest without this member, written by the cassette
    writer. It ties the outcome, provider and every other member to the trajectory
    hash, so editing one of them (a recorded "fail" made "pass") breaks the chain.
    It is not a signature: whoever edits a cassette can recompute it."""
