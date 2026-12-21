import socket

import numpy as np
import pytest

from led_3d_effects.ddp import DDPSender, to_bytes
from led_3d_effects.effects import EFFECTS, default_params
from led_3d_effects.ledmap import LedMap


@pytest.mark.parametrize("name", EFFECTS)
def test_effect_frames(name: str) -> None:
    m = LedMap.demo_tree(60)
    state: dict[str, object] = {}
    for t in (0.0, 0.03, 1.0, 500.0):
        rgb = EFFECTS[name].fn(m, t, state, default_params(name))
        assert rgb.shape == (60, 3)
        assert np.isfinite(rgb).all()
    assert ("speed" in default_params(name)) == (
        name not in ("solid", "slice", "height_test") and not EFFECTS[name].music
    )


def test_to_bytes() -> None:
    rgb = np.array([[np.nan, -1, 2], [0.5, 1, 0]])
    assert to_bytes(rgb) == bytes([0, 0, 255, 128, 255, 0])
    assert to_bytes(rgb, 0.5, 2.0) == bytes([0, 0, 128, 32, 128, 0])


def test_ddp_chunks() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.bind(("127.0.0.1", 0))
        receiver.settimeout(2)
        sender = DDPSender("127.0.0.1", receiver.getsockname()[1])
        data = bytes(i % 251 for i in range(1500))
        sender.send(data)
        first, second = receiver.recv(2000), receiver.recv(2000)
        sender.close()
    assert first[:10] == bytes([0x40, 1, 0x0B, 1, 0, 0, 0, 0, 0x05, 0xA0])
    assert second[:10] == bytes([0x41, 1, 0x0B, 1, 0, 0, 0x05, 0xA0, 0, 60])
    assert first[10:] + second[10:] == data
