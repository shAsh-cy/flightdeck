"""One retry policy for both channels (docs/SUBJECTS.md section 2.2).

H3 is ``rate_limit_delay``; H4 is ``transient_delay``. ``with_retries`` applies
them to any attempt, model request or tool call alike.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Awaitable, Callable
from typing import Final

from flightdeck_subjects.agents.loop.outcomes import ErrorKind, Failure

type Sleep = Callable[[float], Awaitable[None]]

RATE_LIMIT_RETRIES: Final = 3
DEFAULT_RETRY_AFTER_S: Final = 1.0
"""Used when a rate limit names no delay."""
TRANSIENT_DELAYS_S: Final = (0.5, 1.0)
TRANSIENT_KINDS: Final[frozenset[ErrorKind]] = frozenset({"server_error", "timeout"})


def rate_limit_delay(retry_after_s: float | None, retries_done: int) -> float | None:
    """H3: wait as long as the server asks, up to 3 retries."""
    if retries_done >= RATE_LIMIT_RETRIES:
        return None
    return DEFAULT_RETRY_AFTER_S if retry_after_s is None else retry_after_s


def transient_delay(retries_done: int) -> float | None:
    """H4: server errors and timeouts get 2 retries, 0.5 s then 1 s apart."""
    if retries_done >= len(TRANSIENT_DELAYS_S):
        return None
    return TRANSIENT_DELAYS_S[retries_done]


class RetryState:
    """Retries spent so far on one call, per error kind."""

    def __init__(self) -> None:
        self._done: Counter[ErrorKind] = Counter()

    def next_delay(self, failure: Failure) -> float | None:
        if failure.kind == "rate_limit":
            delay = rate_limit_delay(failure.retry_after_s, self._done[failure.kind])
        elif failure.kind in TRANSIENT_KINDS:
            delay = transient_delay(self._done[failure.kind])
        else:
            return None
        if delay is not None:
            self._done[failure.kind] += 1
        return delay


async def with_retries[T](attempt: Callable[[], Awaitable[T | Failure]], sleep: Sleep) -> T | Failure:
    """Run ``attempt`` until it succeeds or the policy gives up; return the last outcome."""
    state = RetryState()
    while True:
        outcome = await attempt()
        if not isinstance(outcome, Failure):
            return outcome
        delay = state.next_delay(outcome)
        if delay is None:
            return outcome
        await sleep(delay)
