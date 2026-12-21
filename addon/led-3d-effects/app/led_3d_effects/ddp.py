"""DDP output to WLED (UDP port 4048)."""

import socket

import numpy as np

from .ledmap import FloatArray


class DDPSender:
    """Minimal DDP sender. The host name is resolved once, on creation; raises OSError."""

    MAX_DATA = 1440  # bytes per packet = 480 RGB pixels

    def __init__(self, host: str, port: int = 4048) -> None:
        self.addr = (socket.gethostbyname(host), port)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setblocking(False)
        self.seq = 0

    def send(self, rgb_bytes: bytes) -> None:
        self.seq = self.seq % 15 + 1
        total = len(rgb_bytes)
        for off in range(0, total, self.MAX_DATA):
            chunk = rgb_bytes[off : off + self.MAX_DATA]
            last = off + len(chunk) >= total
            header = bytes(
                [
                    0x41 if last else 0x40,  # version 1, PUSH on last packet
                    self.seq,
                    0x0B,  # data type: RGB, 8 bit
                    0x01,  # destination id: default output
                ]
            )
            header += off.to_bytes(4, "big") + len(chunk).to_bytes(2, "big")
            try:
                self.sock.sendto(header + chunk, self.addr)
            except BlockingIOError:
                return  # send buffer full: skip the rest of this frame

    def close(self) -> None:
        self.sock.close()


def to_bytes(rgb: FloatArray, brightness: float = 1.0, gamma: float = 1.0) -> bytes:
    out = np.clip(np.nan_to_num(rgb), 0, 1) ** gamma * brightness
    return (out * 255 + 0.5).astype(np.uint8).tobytes()
