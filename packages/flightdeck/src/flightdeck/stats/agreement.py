"""Cohen's kappa between two raters."""

from __future__ import annotations

from collections import Counter
from collections.abc import Hashable, Sequence

from flightdeck.stats.errors import StatsError, UndefinedKappaError


def cohen_kappa(a: Sequence[Hashable], b: Sequence[Hashable]) -> float:
    """kappa = (p_o - p_e) / (1 - p_e) for two equal-length label sequences.

    p_o is observed agreement; p_e is the agreement expected if both raters drew
    labels independently from their own marginal frequencies. kappa corrects raw
    agreement for that chance level: 0 is chance, 1 is perfect, negative is worse
    than chance. Raises UndefinedKappaError when p_e = 1 (both raters always gave
    the same single label), where the formula is 0/0.
    """
    if len(a) != len(b):
        raise StatsError(f"label sequences differ in length: {len(a)} and {len(b)}")
    if not a:
        raise StatsError("kappa needs at least one pair of labels")
    n = len(a)
    observed = sum(x == y for x, y in zip(a, b, strict=True)) / n
    count_a, count_b = Counter(a), Counter(b)
    expected = sum(count_a[label] * count_b[label] for label in count_a) / (n * n)
    if expected == 1.0:
        raise UndefinedKappaError("both raters used one identical label throughout; kappa is undefined")
    return (observed - expected) / (1.0 - expected)
