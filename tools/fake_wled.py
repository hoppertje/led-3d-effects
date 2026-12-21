"""A pretend WLED controller for development: checks and reports the DDP stream.

Usage: python tools/fake_wled.py [--leds 500] [--http-port 8081] [--seconds N]

Listens for DDP on UDP 4048 and answers GET /json/info. In the app, use the address
127.0.0.1 and start the add-on with L3D_WLED_HTTP_PORT=8081 (`make dev` does this).
Exits with code 1 after --seconds when no complete, valid frame arrived.
"""

from __future__ import annotations

import argparse
import json
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def serve_info(port: int, leds: int) -> None:
    body = json.dumps({"name": "Fake WLED", "ver": "0.15.0", "leds": {"count": leds}}).encode()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200 if self.path == "/json/info" else 404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()


def check_packet(data: bytes, expected_offset: int) -> tuple[str | None, int, bool]:
    """Return (error, offset after this packet, last packet of the frame)."""
    if len(data) < 10:
        return "packet shorter than the header", 0, False
    offset, length = int.from_bytes(data[4:8], "big"), int.from_bytes(data[8:10], "big")
    push = bool(data[0] & 0x01)
    if data[0] & 0xC0 != 0x40:
        return f"wrong DDP version byte {data[0]:#x}", 0, push
    if length != len(data) - 10:
        return f"length field {length}, data {len(data) - 10}", 0, push
    if offset != expected_offset:
        return f"offset {offset}, expected {expected_offset}", 0, push
    return None, offset + length, push


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--leds", type=int, default=500)
    parser.add_argument("--http-port", type=int, default=8081)
    parser.add_argument("--seconds", type=float, help="stop after this time")
    args = parser.parse_args()

    serve_info(args.http_port, args.leds)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 4048))
    sock.settimeout(0.5)
    print(f"Fake WLED with {args.leds} LEDs: DDP on 4048, info on {args.http_port}", flush=True)

    start = report = time.monotonic()
    offset = frames = good = errors = 0
    frame = bytearray()
    try:
        while args.seconds is None or time.monotonic() - start < args.seconds:
            try:
                data = sock.recv(2048)
            except TimeoutError:
                data = b""
            if data:
                error, offset, push = check_packet(data, offset)
                frame += data[10:]
                if error:
                    errors += 1
                    print(f"  bad packet: {error}", flush=True)
                if push:
                    if len(frame) != args.leds * 3:
                        errors += 1
                        print(f"  frame of {len(frame)} bytes, expected {args.leds * 3}")
                    elif not error:
                        good += 1
                    frames, offset = frames + 1, 0
                    last, frame = frame, bytearray()
            now = time.monotonic()
            if now - report >= 2:
                if frames:
                    lit = sum(any(last[i : i + 3]) for i in range(0, len(last), 3))
                    print(f"{frames / (now - report):5.1f} fps, {lit} LEDs lit, {errors} errors")
                else:
                    print("no data")
                sys.stdout.flush()
                report, frames = now, 0
    except KeyboardInterrupt:
        pass
    print(f"{good} good frames, {errors} errors")
    return 0 if good and not errors else 1


if __name__ == "__main__":
    sys.exit(main())
