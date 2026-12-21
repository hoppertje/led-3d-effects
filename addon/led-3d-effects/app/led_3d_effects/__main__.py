"""Start the add-on: python -m led_3d_effects"""

import asyncio
import logging
import os
import signal
import sys
from pathlib import Path

from aiohttp import web

from . import __version__
from .server import create_app

log = logging.getLogger("led_3d_effects")


async def serve(data_dir: Path, port: int) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # Windows
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))

    runner = web.AppRunner(create_app(data_dir), access_log=None, shutdown_timeout=1.0)
    try:
        await runner.setup()
        await web.TCPSite(runner, port=port).start()
        log.info("LED 3D Effects %s is listening on port %d", __version__, port)
        await stop.wait()
        log.info("Stopping")
    finally:
        await runner.cleanup()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, stream=sys.stdout, format="%(asctime)s %(levelname)s %(message)s"
    )
    data_dir = Path(os.environ.get("L3D_DATA_DIR") or "/data")
    asyncio.run(serve(data_dir, int(os.environ.get("L3D_PORT") or 8099)))


if __name__ == "__main__":
    main()
