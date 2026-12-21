"""Send pretend music in WLED's Sound Sync format, only to this computer.

Usage: python tools/fake_audio.py [--port 11988] [--bpm 120] [--seconds N]
"""

from __future__ import annotations

import argparse
import math
import socket
import struct
import time


def packet(t: float, bpm: float) -> bytes:
    since = t % (60 / bpm)
    kick = math.exp(-since * 7)
    volume = 60 + 170 * kick
    bands = [
        int(min(255, 240 * kick * math.exp(-i / 2.5) + 90 * (1 + math.sin(t * 1.7 + i * 0.8)) / 2))
        for i in range(16)
    ]
    peak = since < 0.03
    return struct.pack("<6s2xffBx16s2xff", b"00002", volume, volume, peak, bytes(bands), 500, 80)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=11988)
    parser.add_argument("--bpm", type=float, default=120)
    parser.add_argument("--seconds", type=float, default=math.inf)
    args = parser.parse_args()
    start = time.monotonic()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        while (t := time.monotonic() - start) < args.seconds:
            sock.sendto(packet(t, args.bpm), ("127.0.0.1", args.port))
            time.sleep(0.023)


if __name__ == "__main__":
    main()
