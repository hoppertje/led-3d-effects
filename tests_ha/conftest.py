"""These tests connect to a real server on 127.0.0.1.

Home Assistant's test plugin blocks creating sockets altogether, which on Windows also
stops asyncio itself. Connecting to other hosts than 127.0.0.1 stays blocked."""

import pytest_socket

pytest_socket.disable_socket = lambda *_, **__: None
