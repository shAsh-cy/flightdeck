"""The model channel's Upstream: where a request goes after every stage forwarded it."""

from __future__ import annotations

from flightdeck.contracts.ports import Provider
from flightdeck_core.types import Context, Frame

__all__ = ["ProviderUpstream"]


class ProviderUpstream:
    """Implements flightdeck_core.types.Upstream over a Provider.

    The pipeline only knows Upstream; the provider only knows chat completions.
    Keeping the adapter this thin means simulated and real providers go through
    exactly the same stages.
    """

    __slots__ = ("_provider",)

    def __init__(self, provider: Provider) -> None:
        self._provider = provider

    async def forward(self, ctx: Context, request: Frame) -> Frame | None:
        return await self._provider.complete(ctx, request)
