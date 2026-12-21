"""The integration in a real Home Assistant core, connected to the real add-on server."""

import asyncio
import socket
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest
from aiohttp.test_utils import TestServer
from homeassistant.config_entries import SOURCE_HASSIO, SOURCE_REAUTH, SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.service_info.hassio import HassioServiceInfo
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.led_3d_effects import sound
from custom_components.led_3d_effects.const import DOMAIN
from led_3d_effects.server import API, create_app

SAMPLE = (Path(__file__).parent.parent / "sample_tree.csv").read_text()
LIGHT = "light.christmas_tree"
SWITCH = "switch.christmas_tree_cycle_effects"
SPEED = "number.christmas_tree_effect_speed"


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
        return port


@pytest.fixture(autouse=True)
def _setup(
    enable_custom_integrations: None, socket_enabled: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("L3D_ALLOW_ANY_CLIENT", raising=False)  # so the token matters
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    # Not the real ports, as there may be a WLED sending music in this network
    monkeypatch.setenv("L3D_AUDIO_PORT", str(free_port()))
    monkeypatch.setattr(sound, "PORT", free_port())


@pytest.fixture
def expected_lingering_timers() -> bool:
    return True  # heartbeats of the add-on server, which shares the event loop here


@pytest.fixture
async def server(tmp_path: Path) -> AsyncIterator[TestServer]:
    async with TestServer(create_app(tmp_path), host="127.0.0.1") as running:
        yield running


def details(server: TestServer) -> dict[str, Any]:
    return {"host": "127.0.0.1", "port": server.port, "token": server.app[API].token}


async def patch_addon(hass: HomeAssistant, server: TestServer, body: dict[str, Any]) -> None:
    """Change a setting as the add-on's own page does."""
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    headers = {"Authorization": f"Bearer {server.app[API].token}"}
    session = async_get_clientsession(hass)
    async with session.patch(server.make_url("/api/settings"), json=body, headers=headers) as r:
        assert r.status == 200


async def upload(hass: HomeAssistant, server: TestServer) -> None:
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    headers = {"Authorization": f"Bearer {server.app[API].token}"}
    session = async_get_clientsession(hass)
    async with session.post(server.make_url("/api/map"), data=SAMPLE, headers=headers) as reply:
        assert reply.status == 200


async def eventually(check: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not check():  # noqa: ASYNC110
            await asyncio.sleep(0.02)


async def add(hass: HomeAssistant, server: TestServer) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, title="Christmas tree", data=details(server))
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    return entry


async def call(hass: HomeAssistant, service: str, entity: str, **data: Any) -> None:
    domain = entity.split(".")[0]
    await hass.services.async_call(domain, service, {"entity_id": entity, **data}, blocking=True)


async def test_discovery(hass: HomeAssistant, server: TestServer) -> None:
    info = HassioServiceInfo({**details(server), "addon": "x"}, "LED 3D Effects", "x", "uuid1")
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_HASSIO}, data=info
    )
    assert (flow["type"], flow["step_id"]) == (FlowResultType.FORM, "hassio_confirm")
    empty = await hass.config_entries.flow.async_configure(flow["flow_id"], {"name": " "})
    assert empty["errors"] == {"name": "name_required"}
    done = await hass.config_entries.flow.async_configure(flow["flow_id"], {"name": "My house"})
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert (done["title"], done["data"]) == ("My house", details(server))
    await hass.async_block_till_done()
    assert hass.states.get("light.my_house")
    assert hass.states.get("button.my_house_rocket")
    # The add-on announces itself at every start
    again = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_HASSIO}, data=info
    )
    assert again["reason"] == "already_configured"
    await hass.config_entries.async_unload(done["result"].entry_id)


async def test_manual_setup(hass: HomeAssistant, server: TestServer) -> None:
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    good = {"name": "Christmas tree", **details(server)}
    for wrong, error in (({"token": "no"}, "invalid_auth"), ({"port": 1}, "cannot_connect")):
        flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {**good, **wrong})
        assert flow["errors"] == {"base": error}
    done = await hass.config_entries.flow.async_configure(flow["flow_id"], good)
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert (done["title"], done["data"]) == ("Christmas tree", details(server))
    await hass.config_entries.async_unload(done["result"].entry_id)


async def test_control(hass: HomeAssistant, server: TestServer) -> None:
    api = server.app[API]
    entry = await add(hass, server)
    state = hass.states.get(LIGHT)
    assert state and state.state == "off"
    assert "Candy cane" in state.attributes["effect_list"]

    with pytest.raises(HomeAssistantError, match="CSV"):
        await call(hass, "turn_on", LIGHT)
    await upload(hass, server)
    await patch_addon(hass, server, {"wled": {"host": "127.0.0.1", "port": 9}})
    coordinator = entry.runtime_data
    await eventually(lambda: bool(coordinator.data["map"] and coordinator.data["settings"]["wled"]))
    await eventually(lambda: coordinator.data["settings"]["wled"]["host"] == "127.0.0.1")

    await call(hass, "turn_on", LIGHT, brightness=128, effect="Candy cane")
    state = hass.states.get(LIGHT)
    assert state and state.state == "on"
    assert (state.attributes["brightness"], state.attributes["effect"]) == (128, "Candy cane")
    assert api.settings.playback.effect == "candy_cane"

    await call(hass, "set_value", SPEED, value=2)
    assert api.settings.params["candy_cane"]["speed"] == 2
    await call(hass, "set_value", "number.christmas_tree_slice_height", value=75)
    assert api.settings.params["slice"]["height"] == 0.75
    await call(hass, "turn_on", SWITCH)
    assert api.settings.playback.cycle
    await call(hass, "turn_off", SWITCH)
    assert (api.settings.playback.cycle, api.settings.playback.effect) == (False, "candy_cane")

    # A change in the add-on's own page arrives by itself, and Home Assistant is not a viewer
    await patch_addon(hass, server, {"playback": {"effect": "solid"}})
    await eventually(lambda: hass.states.get(LIGHT).attributes["effect"] == "Solid colour")
    assert hass.states.get(SPEED).state == "unavailable"  # this effect has no speed
    assert api.engine.viewers == 0

    await call(hass, "turn_on", "switch.christmas_tree_react_to_music")
    assert api.settings.music.react

    # A preset that is saved in the app appears by itself
    preset = "select.christmas_tree_preset"
    assert hass.states.get(preset).attributes["options"] == []
    body = {"presets": [api.settings.preset("Calm").model_dump()]}
    await patch_addon(hass, server, body)
    await eventually(lambda: hass.states.get(preset).state == "Calm")
    await call(hass, "turn_on", LIGHT, effect="Fire", brightness=255)
    assert hass.states.get(preset).state == "unknown"
    await call(hass, "select_option", preset, option="Calm")
    assert hass.states.get(preset).state == "Calm"
    assert api.settings.playback.effect == "solid"

    pressed = "button.christmas_tree_rocket"
    await call(hass, "press", pressed)
    await eventually(lambda: coordinator.data["status"]["trigger"] == "rocket")

    await call(hass, "turn_off", LIGHT)
    assert not api.settings.output.enabled
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_reconnect(
    hass: HomeAssistant, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("custom_components.led_3d_effects.coordinator.RETRY_SECONDS", (0.1,))
    server = TestServer(create_app(tmp_path), host="127.0.0.1")
    await server.start_server()
    port = server.port
    entry = await add(hass, server)
    await eventually(lambda: hass.states.get(LIGHT).state == "off")
    await asyncio.sleep(0.2)
    await server.close()
    await eventually(lambda: hass.states.get(LIGHT).state == "unavailable")
    server = TestServer(create_app(tmp_path), host="127.0.0.1", port=port)
    await server.start_server()
    await eventually(lambda: hass.states.get(LIGHT).state == "off")
    await hass.config_entries.async_unload(entry.entry_id)
    await server.close()


async def test_wrong_token(hass: HomeAssistant, server: TestServer) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data={**details(server), "token": "old"})
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    (flow,) = hass.config_entries.flow.async_progress()
    assert flow["context"]["source"] == SOURCE_REAUTH
    done = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"token": server.app[API].token}
    )
    assert done["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    await hass.config_entries.async_unload(entry.entry_id)


async def test_music_is_passed_on(hass: HomeAssistant, server: TestServer) -> None:
    entry = await add(hass, server)
    receiver = server.app[API].engine.receiver
    packet = (
        b"00002\0" + bytes(6) + bytes.fromhex("00007f43") + b"\1\0" + bytes([200] * 16) + bytes(10)
    )
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as wled:

        def heard() -> bool:
            wled.sendto(b"something else", ("127.0.0.1", sound.PORT))
            wled.sendto(packet, ("127.0.0.1", sound.PORT))
            return receiver.source() == "127.0.0.1"

        await eventually(heard)
    taken = receiver.take()
    assert taken
    assert taken.volume == 1
    assert taken.peak
    assert await hass.config_entries.async_unload(entry.entry_id)
