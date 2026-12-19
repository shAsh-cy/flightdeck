"""Align two trajectories by request identity (ADR 0011).

The alignment is a longest common subsequence over the steps' identities
(channel and request key), so identical requests line up even when one side
inserted or dropped steps in between.

Tie rule. Several alignments can share the maximum number of matches. The walk
goes forward from the first step of both sides and, at each position:

1. matches the two steps when their identities are equal (always optimal for an
   LCS, so a match is never postponed);
2. otherwise emits the baseline step as ``base_only`` when skipping it keeps the
   longest common subsequence at least as long as skipping the candidate step;
3. otherwise emits the candidate step as ``cand_only``.

So within a run of differences the baseline's extra steps come before the
candidate's, and among equally long alignments the earliest possible matches
are taken. The result depends only on the two sequences.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from flightdeck.contracts.results import AlignedRow, AlignOp


@dataclass(frozen=True, slots=True)
class Alignment:
    rows: tuple[AlignedRow, ...]
    first_divergence: int | None
    """Index into rows of the first row that is not a match; None when every row matches."""


def _suffix_lcs(base: Sequence[str], cand: Sequence[str]) -> list[list[int]]:
    """table[i][j] is the LCS length of base[i:] and cand[j:]."""
    table = [[0] * (len(cand) + 1) for _ in range(len(base) + 1)]
    for i in range(len(base) - 1, -1, -1):
        row, below = table[i], table[i + 1]
        for j in range(len(cand) - 1, -1, -1):
            row[j] = below[j + 1] + 1 if base[i] == cand[j] else max(below[j], row[j + 1])
    return table


def _walk(base: Sequence[str], cand: Sequence[str], table: list[list[int]]) -> list[AlignedRow]:
    rows: list[AlignedRow] = []
    i = j = 0
    while i < len(base) and j < len(cand):
        if base[i] == cand[j]:
            rows.append(AlignedRow(op=AlignOp.MATCH, base=i, cand=j))
            i, j = i + 1, j + 1
        elif table[i + 1][j] >= table[i][j + 1]:
            rows.append(AlignedRow(op=AlignOp.BASE_ONLY, base=i, cand=None))
            i += 1
        else:
            rows.append(AlignedRow(op=AlignOp.CAND_ONLY, base=None, cand=j))
            j += 1
    rows.extend(AlignedRow(op=AlignOp.BASE_ONLY, base=k, cand=None) for k in range(i, len(base)))
    rows.extend(AlignedRow(op=AlignOp.CAND_ONLY, base=None, cand=k) for k in range(j, len(cand)))
    return rows


def align(base: Sequence[str], cand: Sequence[str]) -> Alignment:
    """Align two sequences of step identities. Indexes in the rows are positions in each input."""
    rows = tuple(_walk(base, cand, _suffix_lcs(base, cand)))
    first = next((index for index, row in enumerate(rows) if row.op is not AlignOp.MATCH), None)
    return Alignment(rows=rows, first_divergence=first)
