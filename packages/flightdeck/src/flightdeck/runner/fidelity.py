"""E1 replay fidelity: replay every recorded trajectory strictly with the current agent."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from flightdeck.contracts.cassette import Mode, Verdict
from flightdeck.contracts.ports import CassetteStore
from flightdeck.contracts.results import ReplayFidelity, ReplayMismatch
from flightdeck.runner.batch import Batch
from flightdeck.runner.harness import Harness
from flightdeck.runner.plan import SpecFactory, key_of
from flightdeck.runner.spec import TrialResult
from flightdeck.runner.store import SqliteRunStore

# The trial runner already prefixes the reasons it finds itself (chain, final_state);
# these are the categories ReplayMismatch.reason starts with.
_TAGGED = ("chain:", "final_state:")


@dataclass(frozen=True, slots=True)
class FidelityContext:
    """What the report says about how it was produced."""

    cassette_dir: str
    """The cassette root relative to the repository root, for example ``cassettes``."""
    simulated: bool
    command: str


def mismatch_reason(result: TrialResult) -> str:
    """divergence, chain, final_state or verdict, followed by the detail."""
    error = result.outcome.error or ""
    if error.startswith(_TAGGED):
        return error
    if result.outcome.verdict is Verdict.DIVERGED:
        return f"divergence: {error}"
    return f"verdict: {result.outcome.verdict.value}: {error}".rstrip(": ")


def summarise(context: FidelityContext, results: Sequence[TrialResult]) -> ReplayFidelity:
    mismatches = sorted(
        (
            ReplayMismatch(
                trajectory=f"{context.cassette_dir}/{r.spec.corpus}/{r.spec.ref.path()}",
                reason=mismatch_reason(r),
            )
            for r in results
            if not r.matched
        ),
        key=lambda m: m.trajectory,
    )
    return ReplayFidelity(
        replayed=len(results),
        matched=sum(r.matched for r in results),
        mismatches=tuple(mismatches),
        model_tokens=sum(r.live_tokens for r in results),
        tool_side_effects=sum(r.tool_forwards for r in results),
        simulated=context.simulated,
        command=context.command,
    )


def is_clean(report: ReplayFidelity) -> bool:
    return report.matched == report.replayed and report.model_tokens == 0 and report.tool_side_effects == 0


async def replay_corpus(
    store: SqliteRunStore,
    harness: Harness,
    cassettes: CassetteStore,
    factory: SpecFactory,
    run_id: str,
    context: FidelityContext,
) -> ReplayFidelity:
    """Replay every trajectory in ``factory.corpus`` strictly, storing each replay in ``run_id``."""
    specs = [factory.spec(run_id, key_of(ref), Mode.REPLAY) for ref in cassettes.refs(factory.corpus)]
    results: list[TrialResult] = []
    await Batch(store, harness, run_id, results.append).execute(specs)
    return summarise(context, results)


__all__ = ["FidelityContext", "is_clean", "mismatch_reason", "replay_corpus", "summarise"]
