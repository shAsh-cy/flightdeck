"""Step tickets over one kept-alive loopback connection.

Every tool call waits for a ticket from the gateway before it reaches the server, so
this request is on the hot path of process mode (docs/PERF.md). The hub's ``/begin``
route needs a fixed request head, a small JSON body and an answer with a Content-Length,
and that is all this client speaks: no redirects, cookies, pools or compression. The
route, its body and its answers are the ones HubCoordinator uses.
"""

from __future__ import annotations

import asyncio
import re
from typing import Final
from urllib.parse import quote

import msgspec

from flightdeck.contracts.errors import InfrastructureError
from flightdeck.contracts.ports import StepTicket
from flightdeck.proxy.hub import hub_address
from flightdeck_core.types import Channel

__all__ = ["TicketLine"]

TIMEOUT_S: Final = 30.0
MAX_ANSWER_BYTES: Final = 64 * 1024
_HEAD_END: Final = b"\r\n\r\n"
_STATUS: Final = re.compile(rb"HTTP/1\.1 ([0-9]{3}) ")
_LENGTH: Final = re.compile(rb"\r\ncontent-length: *([0-9]{1,9})\r\n", re.IGNORECASE)
_ENCODER: Final = msgspec.json.Encoder()
_TICKET: Final = msgspec.json.Decoder(StepTicket)

type _Streams = tuple[asyncio.StreamReader, asyncio.StreamWriter]


async def _read_answer(reader: asyncio.StreamReader) -> tuple[int, bytes]:
    """Status and body of one response."""
    head = await reader.readuntil(_HEAD_END)
    status, length = _STATUS.match(head), _LENGTH.search(head)
    if status is None or length is None or int(length[1]) > MAX_ANSWER_BYTES:
        raise InfrastructureError("the gateway hub sent an answer that is not a ticket")
    return int(status[1]), await reader.readexactly(int(length[1]))


class TicketLine:
    """Implements flightdeck.contracts.ports.TrajectoryCoordinator over one connection.

    Requests take turns on it in the order they were made, so the gateway numbers
    concurrent tool calls in the order the agent sent them. A request is never sent
    twice: a ticket that was issued but lost would leave a hole in the step order.
    """

    __slots__ = ("_address", "_head", "_streams", "_turn")

    def __init__(self, hub_url: str, token: str) -> None:
        self._address = hub_address(hub_url)
        host, port = self._address
        self._head = (
            f"POST /hub/{quote(token, safe='')}/begin HTTP/1.1\r\nhost: {host}:{port}\r\n"
            "content-type: application/json\r\ncontent-length: "
        ).encode("ascii")
        self._streams: _Streams | None = None
        self._turn = asyncio.Lock()

    async def begin(self, channel: Channel, key: str) -> StepTicket:
        body = _ENCODER.encode({"channel": channel, "key": key})
        async with self._turn:
            status, answer = await self._ask(b"%b%d%b%b" % (self._head, len(body), _HEAD_END, body))
        if status != 200:
            raise InfrastructureError(f"the gateway hub answered HTTP {status} to a step ticket request")
        try:
            return _TICKET.decode(answer)
        except msgspec.DecodeError as exc:
            raise InfrastructureError(f"the gateway hub sent a malformed reply: {exc}") from exc

    async def _ask(self, request: bytes) -> tuple[int, bytes]:
        try:
            async with asyncio.timeout(TIMEOUT_S):
                reader, writer = await self._connection()
                writer.write(request)
                return await _read_answer(reader)
        except BaseException as exc:
            # The connection may still carry the lost request's answer, so it is not reused.
            self._drop()
            if isinstance(exc, (OSError, EOFError, asyncio.LimitOverrunError)):
                raise InfrastructureError(f"the gateway hub is unreachable: {type(exc).__name__}") from exc
            raise

    async def _connection(self) -> _Streams:
        if self._streams is not None and self._streams[0].at_eof():
            self._drop()
        if self._streams is None:
            self._streams = await asyncio.open_connection(*self._address)
        return self._streams

    def _drop(self) -> None:
        if self._streams is not None:
            self._streams[1].close()
            self._streams = None

    async def aclose(self) -> None:
        self._drop()
