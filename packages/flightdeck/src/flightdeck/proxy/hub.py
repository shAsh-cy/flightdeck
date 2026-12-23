"""The proxy's side of the gateway hub: trajectory settings and step tickets over loopback HTTP."""

from __future__ import annotations

from typing import Final

import httpx
import msgspec

from flightdeck.contracts.errors import ConfigError, InfrastructureError
from flightdeck.contracts.ports import HubInfo, StepTicket
from flightdeck_core.types import Channel

__all__ = ["HubCoordinator", "HubIncidents", "HubInfo", "fetch_hub_info", "hub_address", "hub_client"]

_LOOPBACK_HOSTS: Final = frozenset({"127.0.0.1", "localhost"})
_HTTP_PORT: Final = 80
_ENCODER: Final = msgspec.json.Encoder()


def hub_address(hub_url: str) -> tuple[str, int]:
    """Host and port of the gateway hub, which must be on this machine: the gateway only
    listens on loopback, and the trajectory token must not travel anywhere else."""
    url = httpx.URL(hub_url)
    if url.scheme != "http" or url.host not in _LOOPBACK_HOSTS:
        raise ConfigError(f"the hub URL must be http://127.0.0.1:<port>, not {hub_url!r}")
    return url.host, url.port or _HTTP_PORT


def hub_client(hub_url: str, transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    """A client for the gateway hub, checked by ``hub_address``."""
    hub_address(hub_url)
    return httpx.AsyncClient(base_url=hub_url, transport=transport, trust_env=False, timeout=30.0)


async def _call[T](client: httpx.AsyncClient, request: httpx.Request, result: type[T]) -> T:
    try:
        response = await client.send(request)
    except httpx.HTTPError as exc:
        raise InfrastructureError(f"the gateway hub is unreachable: {type(exc).__name__}") from exc
    if response.status_code != 200:
        raise InfrastructureError(
            f"the gateway hub answered HTTP {response.status_code} to {request.url.path}"
        )
    try:
        return msgspec.json.decode(response.content, type=result)
    except msgspec.DecodeError as exc:
        raise InfrastructureError(f"the gateway hub sent a malformed reply: {exc}") from exc


async def fetch_hub_info(client: httpx.AsyncClient, token: str) -> HubInfo:
    return await _call(client, client.build_request("GET", f"/hub/{token}/info"), HubInfo)


class HubCoordinator:
    """Implements flightdeck.contracts.ports.TrajectoryCoordinator by asking the gateway,
    so tool exchanges in this process and model exchanges in the gateway share one
    step order."""

    __slots__ = ("_client", "_path")

    def __init__(self, client: httpx.AsyncClient, token: str) -> None:
        self._client = client
        self._path = f"/hub/{token}/begin"

    async def begin(self, channel: Channel, key: str) -> StepTicket:
        body = _ENCODER.encode({"channel": channel, "key": key})
        request = self._client.build_request(
            "POST", self._path, content=body, headers={"content-type": "application/json"}
        )
        return await _call(self._client, request, StepTicket)


class HubIncidents:
    """Tells the gateway about infrastructure failures seen on this side of the trajectory
    (a tool server that exited mid-call), so the trial ends ``errored`` whatever the
    agent made of it (I5)."""

    __slots__ = ("_client", "_path")

    def __init__(self, client: httpx.AsyncClient, token: str) -> None:
        self._client = client
        self._path = f"/hub/{token}/incident"

    async def report(self, message: str) -> None:
        body = _ENCODER.encode({"message": message})
        request = self._client.build_request(
            "POST", self._path, content=body, headers={"content-type": "application/json"}
        )
        await _call(self._client, request, dict[str, object])
