"""Passes the music that another WLED shares (UDP Sound Sync) on to the add-on.

It arrives by multicast, which reaches Home Assistant but not the closed network of add-ons.
"""

from __future__ import annotations

import asyncio
import logging
import math
import socket
import time
from dataclasses import dataclass

_LOGGER = logging.getLogger(__name__)

GROUP = "239.0.0.1"
PORT = 11988
PACKET_SIZE = 44
RETRY_SECONDS = 60
TIMEOUT = 3.0  # no packet for this long: nothing is received


@dataclass
class SoundStatus:
    """What Home Assistant itself receives, to tell where the sound gets lost."""

    listening: bool = False
    error: str | None = None
    source: str | None = None
    packets: int = 0
    _last: float = -math.inf

    def received(self, source: str) -> None:
        if source != self.source or not self.receiving:
            _LOGGER.info("Receiving music from %s", source)
        self.source, self._last = source, time.monotonic()
        self.packets += 1

    @property
    def receiving(self) -> bool:
        return time.monotonic() - self._last < TIMEOUT


class SoundProtocol(asyncio.DatagramProtocol):
    """Queues every packet as 4 bytes sender address + 44 bytes sound."""

    def __init__(self, queue: asyncio.Queue[bytes], status: SoundStatus) -> None:
        self._queue = queue
        self._status = status

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        if len(data) != PACKET_SIZE or not data.startswith(b"00002"):
            return
        self._status.received(addr[0])
        if self._queue.full():
            self._queue.get_nowait()  # old sound is of no use
        self._queue.put_nowait(socket.inet_aton(addr[0]) + data)


def _open_socket() -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setblocking(False)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("", PORT))
        member = socket.inet_aton(GROUP) + socket.inet_aton("0.0.0.0")
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, member)
    except OSError:
        sock.close()
        raise
    return sock


async def async_receive(queue: asyncio.Queue[bytes], status: SoundStatus) -> None:
    """Runs as a background task for as long as the config entry is loaded."""
    loop = asyncio.get_running_loop()
    warned = False
    while True:
        try:
            transport, _ = await loop.create_datagram_endpoint(
                lambda: SoundProtocol(queue, status), sock=_open_socket()
            )
        except OSError as err:
            status.listening, status.error = False, str(err)
            if not warned:
                _LOGGER.warning("Cannot listen for music from WLED: %s", err)
            warned = True
            await asyncio.sleep(RETRY_SECONDS)
            continue
        status.listening, status.error = True, None
        try:
            await loop.create_future()  # until the task is cancelled
        finally:
            status.listening = False
            transport.close()
