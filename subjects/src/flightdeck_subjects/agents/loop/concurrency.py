"""H13: tool calls of one turn run concurrently, but calls naming the same order_id
share a lock (``OrderLocks``), and identical write calls run once, every duplicate
receiving the first call's envelope (``first_identical_write``)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager, nullcontext
from dataclasses import dataclass

from flightdeck_subjects.agents.loop.outcomes import JsonObject
from flightdeck_subjects.agents.loop.tools import WRITE_TOOLS
from flightdeck_subjects.contracts import ToolEnvelope


@dataclass(frozen=True, slots=True)
class PlannedCall:
    call_id: str
    name: str
    arguments: JsonObject | None
    """None when the model's arguments were not a JSON object."""


def first_identical_write(calls: Sequence[PlannedCall]) -> list[int]:
    """For each call, the index of the call whose envelope it receives."""
    first: dict[str, int] = {}
    sources: list[int] = []
    for index, call in enumerate(calls):
        if call.name in WRITE_TOOLS and call.arguments is not None:
            key = json.dumps([call.name, call.arguments], sort_keys=True)
            sources.append(first.setdefault(key, index))
        else:
            sources.append(index)
    return sources


class OrderLocks:
    def __init__(self) -> None:
        self._locks: dict[str, asyncio.Lock] = {}

    def for_call(self, call: PlannedCall) -> AbstractAsyncContextManager[object]:
        order_id = (call.arguments or {}).get("order_id")
        if not isinstance(order_id, str):
            return nullcontext()
        return self._locks.setdefault(order_id, asyncio.Lock())


async def run_concurrently(
    calls: Sequence[PlannedCall],
    execute: Callable[[PlannedCall], Awaitable[ToolEnvelope]],
    locks: OrderLocks,
) -> list[ToolEnvelope]:
    sources = first_identical_write(calls)
    unique = sorted(set(sources))

    async def guarded(call: PlannedCall) -> ToolEnvelope:
        async with locks.for_call(call):
            return await execute(call)

    results = await asyncio.gather(*(guarded(calls[index]) for index in unique))
    by_index = dict(zip(unique, results, strict=True))
    return [by_index[source] for source in sources]
