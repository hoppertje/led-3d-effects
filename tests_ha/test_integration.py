"""The integration in a real Home Assistant core, connected to the real add-on server."""

import asyncio
import socket
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from aiohasupervisor import SupervisorError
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
SOUND_SYNC = "binary_sensor.christmas_tree_sound_sync"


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
    wled = {"name": "Christmas tree", "host": "127.0.0.1", "port": 9}
    await patch_addon(hass, server, {"wled": wled})
    entry = MockConfigEntry(domain=DOMAIN, title="LED 3D Effects", data=details(server))
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    return entry


async def call(hass: HomeAssistant, service: str, entity: str, **data: Any) -> None:
    domain = entity.split(".")[0]
    await hass.services.async_call(domain, service, {"entity_id": entity, **data}, blocking=True)


async def discover(hass: HomeAssistant, config: dict[str, Any], uuid: str) -> dict[str, Any]:
    info = HassioServiceInfo({**config, "addon": "x"}, "LED 3D Effects", "x", uuid)
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_HASSIO}, data=info
    )


async def test_discovery(hass: HomeAssistant, server: TestServer) -> None:
    flow = await discover(hass, details(server), "uuid1")
    assert (flow["type"], flow["step_id"]) == (FlowResultType.FORM, "hassio_confirm")
    done = await hass.config_entries.flow.async_configure(flow["flow_id"], {})
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert (done["title"], done["data"]) == ("LED 3D Effects", details(server))
    await hass.async_block_till_done()
    entry = done["result"]
    assert entry.state is ConfigEntryState.LOADED  # no name, address or map is needed

    # The device appears when it gets a name and an address in the app
    await patch_addon(hass, server, {"wled": {"name": "My house"}})
    await eventually(lambda: entry.runtime_data.data["settings"]["wled"]["name"] == "My house")
    assert not hass.states.async_all("light")
    await patch_addon(hass, server, {"wled": {"host": "127.0.0.1"}})
    await eventually(lambda: hass.states.get("light.my_house") is not None)
    await eventually(lambda: hass.states.get("button.my_house_rocket") is not None)

    # Another name in the app renames the device, but keeps the entity IDs
    await patch_addon(hass, server, {"wled": {"name": "Garden"}})
    await eventually(lambda: hass.states.get("light.my_house").name == "Garden")
    assert len(hass.states.async_all("light")) == 1

    # The add-on announces itself at every start
    again = await discover(hass, details(server), "uuid1")
    assert again["reason"] == "already_configured"
    # After a reinstall it has another token and id
    entry_data = {**details(server), "token": "new"}
    again = await discover(hass, entry_data, "uuid2")
    assert again["reason"] == "already_configured"
    assert (entry.data, entry.unique_id) == (entry_data, "uuid2")
    await hass.async_block_till_done()
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1
    await hass.config_entries.async_unload(entry.entry_id)


async def test_add_integration_finds_the_addon(
    hass: HomeAssistant, server: TestServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = SimpleNamespace(service="mqtt", config={}, uuid=uuid4())
    ours = SimpleNamespace(service=DOMAIN, config=details(server), uuid=uuid4())
    listing = AsyncMock(return_value=[other, ours])
    supervisor = SimpleNamespace(discovery=SimpleNamespace(list=listing))
    monkeypatch.setattr("custom_components.led_3d_effects.config_flow.is_hassio", lambda _: True)
    monkeypatch.setattr(
        "homeassistant.components.hassio.get_supervisor_client", lambda _: supervisor
    )
    waiting = await discover(hass, details(server), ours.uuid.hex)
    assert waiting["type"] is FlowResultType.FORM
    done = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert (done["data"], done["result"].unique_id) == (details(server), ours.uuid.hex)
    await hass.async_block_till_done()
    assert not hass.config_entries.flow.async_progress()  # no longer under Discovered
    again = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert again["reason"] == "single_instance_allowed"
    await hass.config_entries.async_unload(done["result"].entry_id)

    # The add-on is not running, or the Supervisor doesn't answer
    await hass.config_entries.async_remove(done["result"].entry_id)
    for listing.return_value, listing.side_effect in (([other], None), (None, SupervisorError)):
        flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        assert (flow["type"], flow["errors"]) == (FlowResultType.FORM, {})


async def test_manual_setup(hass: HomeAssistant, server: TestServer) -> None:
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    good = details(server)
    for wrong, error in (({"token": "no"}, "invalid_auth"), ({"port": 1}, "cannot_connect")):
        flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {**good, **wrong})
        assert flow["errors"] == {"base": error}
    done = await hass.config_entries.flow.async_configure(flow["flow_id"], good)
    assert done["type"] is FlowResultType.CREATE_ENTRY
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
    coordinator = entry.runtime_data
    await eventually(lambda: coordinator.data["map"] is not None)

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
    await eventually(lambda: hass.states.get(SOUND_SYNC) is not None)
    state = hass.states.get(SOUND_SYNC)
    assert state.state == "off"
    assert state.attributes["source"] is None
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

        def shown() -> bool:
            wled.sendto(packet, ("127.0.0.1", sound.PORT))
            state = hass.states.get(SOUND_SYNC)
            return state.state == "on" and state.attributes["packets_per_second"] > 0

        await eventually(shown)
    attributes = hass.states.get(SOUND_SYNC).attributes
    assert attributes["source"] == "127.0.0.1"
    assert attributes["listening"]
    assert attributes["error"] is None
    assert attributes["addon_connected"]
    taken = receiver.take()
    assert taken
    assert taken.volume == 1
    assert taken.peak
    assert await hass.config_entries.async_unload(entry.entry_id)
