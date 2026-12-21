"""Passes the music that another WLED shares (UDP Sound Sync) on to the add-on.

It arrives by multicast, which reaches Home Assistant but not the closed network of add-ons.
"""

from __future__ import annotations

import asyncio
import logging
import socket

_LOGGER = logging.getLogger(__name__)

GROUP = "239.0.0.1"
PORT = 11988
PACKET_SIZE = 44
RETRY_SECONDS = 60


class SoundProtocol(asyncio.DatagramProtocol):
    """Queues every packet as 4 bytes sender address + 44 bytes sound."""

    def __init__(self, queue: asyncio.Queue[bytes]) -> None:
        self._queue = queue

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        if len(data) != PACKET_SIZE or not data.startswith(b"00002"):
            return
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


async def async_receive(queue: asyncio.Queue[bytes]) -> None:
    """Runs as a background task for as long as the config entry is loaded."""
    loop = asyncio.get_running_loop()
    warned = False
    while True:
        try:
            transport, _ = await loop.create_datagram_endpoint(
                lambda: SoundProtocol(queue), sock=_open_socket()
            )
        except OSError as err:
            if not warned:
                _LOGGER.warning("Cannot listen for music from WLED: %s", err)
            warned = True
            await asyncio.sleep(RETRY_SECONDS)
            continue
        try:
            await loop.create_future()  # until the task is cancelled
        finally:
            transport.close()
