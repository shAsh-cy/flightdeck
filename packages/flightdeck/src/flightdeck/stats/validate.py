"""Monte Carlo validation of the gate's truncated sequential test (docs/EXPERIMENTS.md, E3).

    python -m flightdeck.stats.validate --out results/stats-validation.json
        [--streams N] [--seed S] [--workers W] [--min-pairs-before-pass M]

Grid: baseline success p in {0.5, 0.7, 0.9}, absolute drop delta in
{0, 0.1, 0.2, 0.3} with delta < p, within-pair correlation rho in {-0.3, 0, 0.5}.
Cells whose rho is infeasible for their margins are skipped and listed.

Mixtures: the gate samples tasks at random, so a candidate that changes tasks
unevenly gives pairs whose discordant probabilities are the average over its
tasks. Each mixture lists equal-weight strata (baseline success, drop) with
independent outcomes; its effect is the average drop, and the same rule applies
as for a grid cell with that effect.

The JSON has the field names of contracts.results.StatsValidation. Gate
parameters are plain numbers equal to contracts.config.GateConfig defaults
(a test checks they agree), because this module imports nothing from Flightdeck.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from collections.abc import Callable, Iterable, Iterator, Sequence
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from multiprocessing import get_context
from pathlib import Path

from flightdeck.stats.correlated import InfeasibleCorrelationError, PairProbabilities, pair_probabilities
from flightdeck.stats.gatetest import GateTest
from flightdeck.stats.intervals import Interval, z_value
from flightdeck.stats.montecarlo import EMPTY, StreamCounts, simulate_streams
from flightdeck.stats.rng import philox

P_GRID = (0.5, 0.7, 0.9)
EFFECT_GRID = (0.0, 0.1, 0.2, 0.3)
RHO_GRID = (-0.3, 0.0, 0.5)
MIXTURES: tuple[tuple[str, tuple[tuple[float, float], ...]], ...] = (
    ("half unchanged at 0.5, half drop 0.4 at 0.7", ((0.5, 0.0), (0.7, 0.4))),
    ("half up 0.2 from 0.4, half drop 0.6 at 0.8", ((0.4, -0.2), (0.8, 0.6))),
    ("half up 0.6 from 0.2, half drop 1.0 at 1.0", ((0.2, -0.6), (1.0, 1.0))),
    ("half up 0.2 from 0.5, half drop 0.2 at 0.5", ((0.5, -0.2), (0.5, 0.2))),
)
"""Average drops 0.2, 0.2, 0.2 and 0. The first three are where the discordant test
sized at an even drop (q1 = 9/13) passed up to 0.42 of runs (docs/ADR/0012)."""
STREAMS = 100_000
SEED = 20261219
CHUNK = 5_000
"""Streams per work item: bounds memory to about 100 MB per worker at budget 400."""


@dataclass(frozen=True, slots=True)
class GateParams:
    alpha: float = 0.05
    beta: float = 0.20
    min_effect: float = 0.20
    budget_trials: int = 400
    min_pairs_before_pass: int = 48
    """One full round of the gate's strata: 24 tasks x 2 gate fault plans."""

    def test(self) -> GateTest:
        return GateTest.from_effect(alpha=self.alpha, beta=self.beta, min_effect=self.min_effect)


@dataclass(frozen=True, slots=True)
class Cell:
    p_baseline: float
    """For a mixture: the mean baseline success of its strata."""
    effect: float
    """For a mixture: the mean drop of its strata."""
    rho: float
    mixture: str | None = None
    strata: tuple[tuple[float, float], ...] = ()
    """(baseline success, drop) per equal-weight stratum; empty for a grid cell."""

    def probabilities(self) -> PairProbabilities:
        if not self.strata:
            return pair_probabilities(self.p_baseline, _candidate(self), self.rho)
        parts = [pair_probabilities(p, round(p - d, 10), 0.0) for p, d in self.strata]
        return PairProbabilities(
            regression=sum(x.regression for x in parts) / len(parts),
            improvement=sum(x.improvement for x in parts) / len(parts),
        )


@dataclass(frozen=True, slots=True)
class WorkItem:
    params: GateParams
    cell: Cell
    seed: int
    chunk: int
    streams: int


VERDICT_RULE = (
    "fail if any cell with effect 0 has a rejection rate above alpha by more than its Monte Carlo "
    "95% half-width, or any cell with effect at least min_effect has a pass rate above beta by more "
    "than its half-width; power below 1 - beta is reported, not a failure"
)


@dataclass(frozen=True, slots=True)
class CellResult:
    """Field names match contracts.results.StatsCell, then two extra fields."""

    p_baseline: float
    rho: float
    effect: float
    discordance: float
    streams: int
    rejection_rate: Interval
    nominal: float
    mean_trials: float
    inconclusive_rate: float
    ok: bool
    pass_rate: Interval
    """Runs that decided pass, by either test, with the Monte Carlo interval."""
    mean_trials_to_pass: float | None
    """Mean candidate trials among runs that passed; None when none did."""
    mixture: str | None = None


type Mapper = Callable[[Callable[[WorkItem], StreamCounts], Iterable[WorkItem]], Iterator[StreamCounts]]


def grid() -> tuple[Cell, ...]:
    cells = [
        Cell(p_baseline=p, effect=d, rho=r) for p in P_GRID for d in EFFECT_GRID if d < p for r in RHO_GRID
    ]
    return (*cells, *(mixture(name, strata) for name, strata in MIXTURES))


def mixture(name: str, strata: tuple[tuple[float, float], ...]) -> Cell:
    return Cell(
        p_baseline=round(sum(p for p, _ in strata) / len(strata), 10),
        effect=round(sum(d for _, d in strata) / len(strata), 10),
        rho=0.0,
        mixture=name,
        strata=strata,
    )


def split_feasible(cells: Sequence[Cell]) -> tuple[tuple[Cell, ...], tuple[tuple[Cell, str], ...]]:
    """Cells whose correlation is feasible, and the others with the reason."""
    feasible: list[Cell] = []
    skipped: list[tuple[Cell, str]] = []
    for cell in cells:
        try:
            cell.probabilities()
        except InfeasibleCorrelationError as error:
            skipped.append((cell, str(error)))
        else:
            feasible.append(cell)
    return tuple(feasible), tuple(skipped)


def run_item(item: WorkItem) -> StreamCounts:
    """One chunk of one cell. Its generator is keyed by the cell and chunk index, so
    results do not depend on the number of workers or the order chunks run in."""
    cell = item.cell
    probabilities = cell.probabilities()
    key = (cell.p_baseline, cell.effect, cell.rho) if cell.mixture is None else (cell.mixture,)
    rng = philox(item.seed, "stats-validate", *key, item.chunk)
    return simulate_streams(
        item.params.test(),
        probabilities,
        budget=item.params.budget_trials,
        streams=item.streams,
        rng=rng,
        min_pairs_before_pass=item.params.min_pairs_before_pass,
    )


def run_cells(
    params: GateParams, cells: Sequence[Cell], *, streams: int, seed: int, mapper: Mapper
) -> tuple[CellResult, ...]:
    items = [
        WorkItem(params=params, cell=cell, seed=seed, chunk=i, streams=min(CHUNK, streams - start))
        for cell in cells
        for i, start in enumerate(range(0, streams, CHUNK))
    ]
    totals: dict[Cell, StreamCounts] = {}
    for item, counts in zip(items, mapper(run_item, items), strict=True):
        totals[item.cell] = totals.get(item.cell, EMPTY) + counts
    return tuple(summarise(params, cell, totals[cell]) for cell in cells)


def summarise(params: GateParams, cell: Cell, counts: StreamCounts) -> CellResult:
    """Rates with their Monte Carlo 95% intervals, and whether the cell meets its rule.

    Effect 0 cells are ok when the rejection rate does not exceed alpha by more than
    its half-width (pre-registered E3). Cells with effect at least min_effect are ok
    when the pass rate does not exceed beta by more than its half-width (amendment
    of 2026-12-19). Other cells have no enforced rule; their power is reported.
    """
    rejection = monte_carlo_interval(counts.rejections, counts.streams)
    passing = monte_carlo_interval(counts.acceptances, counts.streams)
    discordance = cell.probabilities().discordance
    return CellResult(
        p_baseline=cell.p_baseline,
        rho=cell.rho,
        effect=cell.effect,
        discordance=round(discordance, 6),
        streams=counts.streams,
        rejection_rate=rejection,
        nominal=params.alpha if cell.effect == 0.0 else 1.0 - params.beta,
        mean_trials=counts.trials / counts.streams,
        inconclusive_rate=counts.inconclusive / counts.streams,
        ok=_meets_rule(params, cell, rejection, passing),
        pass_rate=passing,
        mean_trials_to_pass=counts.pass_trials / counts.acceptances if counts.acceptances else None,
        mixture=cell.mixture,
    )


def monte_carlo_interval(events: int, streams: int) -> Interval:
    """Rate with its normal-approximation 95% half-width, clipped to [0, 1]."""
    rate = events / streams
    half = z_value(0.95) * math.sqrt(rate * (1.0 - rate) / streams)
    return Interval(estimate=rate, lo=max(0.0, rate - half), hi=min(1.0, rate + half))


def _meets_rule(params: GateParams, cell: Cell, rejection: Interval, passing: Interval) -> bool:
    # hi - estimate is the half-width except where clipping at 1 shortened it,
    # which only happens for rates whose rule is not near its limit.
    if cell.effect == 0.0:
        return rejection.estimate <= params.alpha + (rejection.hi - rejection.estimate)
    if cell.effect >= params.min_effect:
        return passing.estimate <= params.beta + (passing.hi - passing.estimate)
    return True


def verdict(results: Sequence[CellResult]) -> str:
    """VERDICT_RULE: every cell with an enforced rule must meet it."""
    return "pass" if all(r.ok for r in results) else "fail"


def _candidate(cell: Cell) -> float:
    # Rounded so 0.7 - 0.3 is 0.4 and the cell's key and margins are exact decimals.
    return round(cell.p_baseline - cell.effect, 10)


def document(
    params: GateParams,
    results: Sequence[CellResult],
    skipped: Sequence[str],
    *,
    seed: int,
    command: str,
) -> dict[str, object]:
    return {
        "status": "measured",
        "alpha": params.alpha,
        "beta": params.beta,
        "min_effect": params.min_effect,
        "budget_trials": params.budget_trials,
        "seed": seed,
        "min_pairs_before_pass": params.min_pairs_before_pass,
        "cells": [asdict(r) for r in results],
        "skipped": list(skipped),
        "verdict": verdict(results),
        "verdict_rule": VERDICT_RULE,
        "command": command,
    }


def table(results: Sequence[CellResult]) -> str:
    lines = ["    p  delta  rho  discord  reject  pass    mean_n  to_pass  inconcl  ok"]
    for r in results:
        to_pass = "-" if r.mean_trials_to_pass is None else f"{r.mean_trials_to_pass:.1f}"
        lines.append(
            f"{r.p_baseline:5.2f} {r.effect:6.2f} {r.rho:4.1f} {r.discordance:8.4f} "
            f"{r.rejection_rate.estimate:7.4f} {r.pass_rate.estimate:7.4f} {r.mean_trials:7.1f} "
            f"{to_pass:>8} {r.inconclusive_rate:8.4f}  {'yes' if r.ok else 'NO'}"
            + (f"  {r.mixture}" if r.mixture else "")
        )
    return "\n".join(lines)


@contextmanager
def _mapper(workers: int) -> Iterator[Mapper]:
    """The builtin map for one worker, otherwise a process pool. Results are the same
    either way because every chunk has its own keyed generator."""
    if workers == 1:
        yield map
        return
    # spawn rather than fork: forking a process that already holds numpy's thread
    # pools can deadlock, and spawn behaves the same on every platform.
    with ProcessPoolExecutor(max_workers=workers, mp_context=get_context("spawn")) as pool:
        yield pool.map


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m flightdeck.stats.validate", description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--streams", type=int, default=STREAMS)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--workers", type=int, default=os.cpu_count() or 1)
    parser.add_argument("--min-pairs-before-pass", type=int, default=GateParams().min_pairs_before_pass)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.streams < 1 or args.workers < 1 or args.min_pairs_before_pass < 0:
        sys.stderr.write("--streams and --workers must be at least 1, --min-pairs-before-pass at least 0\n")
        return 64
    params = GateParams(min_pairs_before_pass=args.min_pairs_before_pass)
    cells, skipped = split_feasible(grid())
    with _mapper(args.workers) as mapper:
        results = run_cells(params, cells, streams=args.streams, seed=args.seed, mapper=mapper)
    command = (
        f"python -m flightdeck.stats.validate --out {args.out.as_posix()} "
        f"--streams {args.streams} --seed {args.seed} --min-pairs-before-pass {args.min_pairs_before_pass}"
    )
    reasons = [f"p={c.p_baseline} delta={c.effect} rho={c.rho}: {why}" for c, why in skipped]
    out = document(params, results, reasons, seed=args.seed, command=command)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    sys.stdout.write(table(results) + "\n")
    for reason in reasons:
        sys.stdout.write(f"skipped {reason}\n")
    sys.stdout.write(f"verdict: {out['verdict']} ({VERDICT_RULE})\n")
    return 0 if out["verdict"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
