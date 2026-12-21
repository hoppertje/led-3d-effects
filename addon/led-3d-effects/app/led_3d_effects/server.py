"""The HTTP and WebSocket API. See docs/10-plan.md for the contract."""

import asyncio
import hashlib
import hmac
import json
import logging
import mimetypes
import os
import re
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import aiohttp
from aiohttp import WSCloseCode, web

from . import __version__, discovery
from .effects import EFFECTS, hex_rgb
from .engine import Engine
from .ledmap import LedMap, MapError
from .store import (
    MAX_PRESETS,
    Preset,
    Settings,
    SettingsError,
    Store,
    StoredMap,
    apply_patch,
    validate_host,
)
from .triggers import TRIGGERS, trigger_list

log = logging.getLogger(__name__)

STATIC = Path(__file__).parent / "static"
INGRESS_PROXY = "172.30.32.2"
MAX_UPLOAD = 5 * 1024 * 1024
MAX_WLED_REPLY = 256 * 1024
FRAME_INTERVAL = 1 / 20
STATE_INTERVAL = 2.0
# Explicit, because the Windows registry can override what mimetypes says
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json",
    ".svg": "image/svg+xml",
}
Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _error(status: int, code: str, message: str) -> web.Response:
    return web.json_response({"error": code, "message": message}, status=status)


def _has_token(request: web.Request) -> bool:
    """The integration calls the API directly, with the token it got through discovery."""
    if not request.path.startswith("/api/"):
        return False
    given = request.headers.get("Authorization", "").removeprefix("Bearer ")
    return hmac.compare_digest(given.encode(), request.app[API].token.encode())


@web.middleware
async def _guard(request: web.Request, handler: Handler) -> web.StreamResponse:
    allowed = (
        request.remote == INGRESS_PROXY
        or os.environ.get("L3D_ALLOW_ANY_CLIENT") == "1"
        or _has_token(request)
        or (request.path == "/healthz" and request.remote in ("127.0.0.1", "::1"))
    )
    if not allowed:
        return _error(403, "forbidden", "Open this page from Home Assistant.")
    try:
        return await handler(request)
    except ApiError as err:
        return _error(err.status, err.code, err.message)
    except web.HTTPRequestEntityTooLarge:
        return _error(413, "too_large", "The file is too large (max 5 MB).")
    except web.HTTPException as err:
        return _error(err.status, "http_error", err.reason)
    except OSError as err:
        log.exception("Request failed: %s %s", request.method, request.path)
        return _error(500, "io_error", f"Cannot read or write: {err.strerror or err}")
    except Exception:
        log.exception("Request failed: %s %s", request.method, request.path)
        return _error(500, "internal_error", "Something went wrong. See the add-on log.")


def _build(stored: StoredMap, settings: Settings) -> LedMap:
    wanted = settings.map
    return LedMap.from_csv_text(stored.csv, wanted.led_count, wanted.up, wanted.flip)


def _map_id(stored: StoredMap, settings: Settings) -> str:
    """Differs per upload and per map setting, and is the same again after a restart."""
    wanted = settings.map
    return f"{stored.id}-{wanted.up}-{int(wanted.flip)}-{wanted.led_count or 0}"


async def _json_body(request: web.Request) -> Any:
    try:
        return json.loads(await request.read())
    except ValueError, RecursionError:
        raise ApiError(400, "invalid_json", "The request is not valid JSON.") from None


def _static_file(name: str) -> tuple[Path, str]:
    try:
        path = (STATIC / name).resolve()
        found = path.is_relative_to(STATIC.resolve()) and path.is_file()
    except OSError, ValueError:
        found = False
    if not found:
        raise ApiError(404, "not_found", "Not found.")
    kind = CONTENT_TYPES.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0]
    return path, kind or "application/octet-stream"


class Api:
    def __init__(self, data_dir: Path) -> None:
        self.store = Store(data_dir)
        self.settings = self.store.load_settings()
        self.stored = self.store.load_map()
        self.token = self.store.token()
        self.instance = hashlib.sha256(self.token.encode()).hexdigest()[:16]
        self._announcement: asyncio.Task[None] | None = None
        self.map: LedMap | None = None
        if self.stored:
            try:
                self.map = _build(self.stored, self.settings)
            except MapError as err:
                log.error("The stored map cannot be used: %s", err)
        self.engine = Engine(self.settings)
        self.revision = 0
        self._lock = asyncio.Lock()  # one change at a time
        self._sockets: set[web.WebSocketResponse] = set()
        self._effects = [
            {"name": e.name, "label": e.label, "description": e.description, "params": e.params}
            for e in EFFECTS.values()
        ]
        self._triggers = trigger_list()
        self._publish()

    @property
    def map_id(self) -> str:
        return _map_id(self.stored, self.settings) if self.stored and self.map else ""

    def _publish(self) -> None:
        self.engine.update(self.settings, self.map, self.map_id)
        self._preset = self.settings.active_preset()
        self.revision += 1

    def state(self) -> dict[str, Any]:
        info = None
        if self.map and self.stored:
            found = int(self.map.known.sum())
            info = {
                "id": self.map_id,
                "name": self.stored.name,
                "count": self.map.count,
                "found": found,
                "missing": self.map.count - found,
                "up": self.map.up,
            }
        return {
            "version": __version__,
            "instance": self.instance,
            "map": info,
            "settings": self.settings.model_dump(),
            "effects": self._effects,
            "triggers": self._triggers,
            "status": {**self.engine.status(), "preset": self._preset},
        }

    # --- Lifecycle ---

    async def on_startup(self, _: web.Application) -> None:
        self.engine.start()
        self._announcement = asyncio.create_task(discovery.announce(self.token))

    async def on_shutdown(self, _: web.Application) -> None:
        if self._announcement:
            self._announcement.cancel()
        closing = [
            ws.close(code=WSCloseCode.GOING_AWAY, message=b"Stopping") for ws in self._sockets
        ]
        await asyncio.gather(*closing, return_exceptions=True)

    async def on_cleanup(self, _: web.Application) -> None:
        await asyncio.to_thread(self.engine.stop)

    # --- Requests ---

    async def get_state(self, _: web.Request) -> web.Response:
        return web.json_response(self.state())

    async def patch_settings(self, request: web.Request) -> web.Response:
        patch = await _json_body(request)
        async with self._lock:
            await self._change(patch)
        return web.json_response(self.state())

    async def _change(self, patch: Any) -> None:
        """Check, store and use changed settings. The caller holds the lock."""
        try:
            settings = apply_patch(self.settings, patch)
        except SettingsError as err:
            raise ApiError(400, "invalid_settings", str(err)) from None
        led_map = self.map
        if settings.map != self.settings.map and self.stored:
            try:
                led_map = await asyncio.to_thread(_build, self.stored, settings)
            except MapError as err:
                raise ApiError(400, "invalid_settings", str(err)) from None
        if settings != self.settings:
            await asyncio.to_thread(self.store.save_settings, settings)
            self.settings, self.map = settings, led_map
            self._publish()

    def _find_preset(self, name: Any) -> Preset:
        key = " ".join(name.split()).casefold() if isinstance(name, str) else ""
        for preset in self.settings.presets:
            if preset.name.casefold() == key:
                return preset
        raise ApiError(404, "unknown_preset", "This preset does not exist.")

    async def save_preset(self, request: web.Request) -> web.Response:
        """Save the current look. A preset with the same name is replaced."""
        body = await _json_body(request)
        name = body.get("name") if isinstance(body, dict) else None
        async with self._lock:
            try:
                new = self.settings.preset(name)  # type: ignore[arg-type]
            except ValueError:
                message = "Give the preset a name of 1 to 40 characters."
                raise ApiError(400, "invalid_name", message) from None
            presets = list(self.settings.presets)
            for i, old in enumerate(presets):
                if old.name.casefold() == new.name.casefold():
                    presets[i] = new
                    break
            else:
                if len(presets) >= MAX_PRESETS:
                    raise ApiError(400, "too_many", f"There can be at most {MAX_PRESETS} presets.")
                presets.append(new)
            await self._change({"presets": [p.model_dump() for p in presets]})
        return web.json_response(self.state())

    async def apply_preset(self, request: web.Request) -> web.Response:
        body = await _json_body(request)
        async with self._lock:
            preset = self._find_preset(body.get("name") if isinstance(body, dict) else None)
            await self._change(preset.patch())
        return web.json_response(self.state())

    async def delete_preset(self, request: web.Request) -> web.Response:
        async with self._lock:
            preset = self._find_preset(request.query.get("name"))
            presets = [p.model_dump() for p in self.settings.presets if p != preset]
            await self._change({"presets": presets})
        return web.json_response(self.state())

    async def post_map(self, request: web.Request) -> web.Response:
        body = await request.read()
        raw_name = request.query.get("name", "").replace("\\", "/").rsplit("/", 1)[-1]
        name = "".join(c for c in raw_name if c.isprintable()).strip()[:100] or "map.csv"
        try:
            text = body.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ApiError(400, "invalid_map", "This is not a text file (UTF-8 CSV).") from None
        async with self._lock:
            try:
                candidate = StoredMap(text, name, "")
                led_map = await asyncio.to_thread(_build, candidate, self.settings)
            except MapError as err:
                raise ApiError(400, "invalid_map", str(err)) from None
            self.stored = await asyncio.to_thread(self.store.save_map, text, name)
            self.map = led_map
            self._publish()
        return web.json_response(self.state())

    async def delete_map(self, _: web.Request) -> web.Response:
        async with self._lock:
            await asyncio.to_thread(self.store.delete_map)
            self.stored = self.map = None
            self._publish()
        return web.json_response(self.state())

    def _require_map(self) -> LedMap:
        if self.map is None:
            raise ApiError(404, "no_map", "Upload a MariMapper CSV first.")
        return self.map

    async def get_map(self, _: web.Request) -> web.Response:
        led_map = self._require_map()
        return web.json_response(
            {
                "count": led_map.count,
                "aspect": round(led_map.aspect, 4),
                "positions": led_map.xyz.round(4).ravel().tolist(),
                "known": led_map.known.tolist(),
            }
        )

    async def identify(self, request: web.Request) -> web.Response:
        body = await _json_body(request)
        led_map = self._require_map()
        index = body.get("index", -1) if isinstance(body, dict) else -1
        if index is not None and (type(index) is not int or not 0 <= index < led_map.count):
            raise ApiError(400, "invalid_index", f"index must be 0 to {led_map.count - 1} or null.")
        self.engine.identify(index)
        return web.json_response({"index": index})

    async def trigger(self, request: web.Request) -> web.Response:
        body = await _json_body(request)
        self._require_map()
        values = body if isinstance(body, dict) else {}
        name, color = values.get("name"), values.get("color")
        if not isinstance(name, str) or name not in TRIGGERS:
            raise ApiError(400, "unknown_trigger", f"name must be one of: {', '.join(TRIGGERS)}.")
        if color is not None and not (
            isinstance(color, str) and re.fullmatch("#[0-9a-fA-F]{6}", color)
        ):
            raise ApiError(400, "invalid_color", "color must look like #ff9933.")
        self.engine.trigger(name, None if color is None else hex_rgb(color))
        return web.json_response({"name": name, "duration": TRIGGERS[name].duration})

    async def test_wled(self, request: web.Request) -> web.Response:
        body = await _json_body(request)
        host = body.get("host") if isinstance(body, dict) else None
        return web.json_response(await _test_wled(host))

    async def integration(self, _: web.Request) -> web.Response:
        return web.json_response(discovery.connection(self.token))

    async def health(self, _: web.Request) -> web.Response:
        return web.json_response({"ok": True})

    async def static(self, request: web.Request) -> web.StreamResponse:
        path, kind = _static_file(request.match_info.get("path") or "index.html")
        return web.FileResponse(path, headers={"Cache-Control": "no-cache", "Content-Type": kind})

    # --- WebSocket ---

    async def websocket(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=30, timeout=1.0, max_msg_size=4096)
        await ws.prepare(request)
        # Home Assistant wants only the state: without viewers, no preview is made
        frames = request.query.get("frames") != "0"
        self._sockets.add(ws)
        if frames:
            self.engine.add_viewer()
        sender = asyncio.create_task(self._send_updates(ws, frames))
        try:
            async for message in ws:
                # The integration passes on the music of another WLED: address and packet
                if message.type is aiohttp.WSMsgType.BINARY and len(message.data) > 4:
                    source = ".".join(str(byte) for byte in message.data[:4])
                    self.engine.receiver.feed(message.data[4:], source)
        finally:
            if frames:
                self.engine.remove_viewer()
            self._sockets.discard(ws)
            sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)
        return ws

    async def _send_updates(self, ws: web.WebSocketResponse, frames: bool) -> None:
        """Send the latest state and frame. A slow client delays its own loop, so skips frames."""
        sent_state: tuple[Any, ...] = ()
        sent_at = 0.0
        sent_map = ""
        sent_seq = 0
        try:
            while not ws.closed:
                started = time.monotonic()
                status = self.engine.status()
                key = (self.revision, *(v for k, v in status.items() if k != "fps"))
                if key != sent_state or started - sent_at >= STATE_INTERVAL:
                    if self.map_id != sent_map:
                        sent_map, sent_seq = self.map_id, 0
                    sent_state, sent_at = key, started
                    await ws.send_json({"type": "state", "state": self.state()})
                frame = self.engine.frame() if frames else None
                # Never send a frame of a map that the client doesn't know about yet
                if frame and frame.map_id == sent_map and frame.seq != sent_seq:
                    sent_seq = frame.seq
                    await ws.send_bytes(frame.data)
                await asyncio.sleep(max(0.005, FRAME_INTERVAL - (time.monotonic() - started)))
        except ConnectionError:
            pass  # the client left
        except Exception:
            log.exception("WebSocket failed")
            await ws.close(code=WSCloseCode.INTERNAL_ERROR)


async def _test_wled(host: Any) -> dict[str, Any]:
    def failed(message: str) -> dict[str, Any]:
        return {"ok": False, "message": message}

    if not isinstance(host, str) or not host.strip():
        return failed("Enter the address of WLED first.")
    try:
        host = validate_host(host)
    except ValueError as err:
        return failed(f"Invalid address: {err}.")
    port = os.environ.get("L3D_WLED_HTTP_PORT") or "80"
    try:
        async with (
            aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=4)) as session,
            session.get(f"http://{host}:{port}/json/info", allow_redirects=False) as reply,
        ):
            if reply.status != 200:
                return failed(f"{host} answers, but not like WLED (HTTP {reply.status}).")
            body = bytearray()
            async for chunk in reply.content.iter_chunked(16384):
                body += chunk
                if len(body) > MAX_WLED_REPLY:
                    return failed(f"{host} answers, but not like WLED.")
        info = json.loads(body)
        return {
            "ok": True,
            "name": str(info.get("name", "WLED")),
            "version": str(info["ver"]),
            "led_count": int(info["leds"]["count"]),
        }
    except TimeoutError:
        return failed(f"No answer from {host} within 4 seconds.")
    except aiohttp.ClientError, OSError:
        return failed(f"Cannot connect to {host}. Check the address and that WLED is on.")
    except ValueError, KeyError, TypeError, AttributeError, RecursionError:
        return failed(f"{host} answers, but not like WLED.")


API: web.AppKey[Api] = web.AppKey("api", Api)


def create_app(data_dir: Path) -> web.Application:
    api = Api(data_dir)
    app = web.Application(middlewares=[_guard], client_max_size=MAX_UPLOAD)
    app[API] = api
    app.add_routes(
        [
            web.get("/healthz", api.health),
            web.get("/api/state", api.get_state),
            web.patch("/api/settings", api.patch_settings),
            web.get("/api/map", api.get_map),
            web.post("/api/map", api.post_map),
            web.delete("/api/map", api.delete_map),
            web.post("/api/identify", api.identify),
            web.post("/api/presets", api.save_preset),
            web.post("/api/presets/apply", api.apply_preset),
            web.delete("/api/presets", api.delete_preset),
            web.post("/api/trigger", api.trigger),
            web.post("/api/wled/test", api.test_wled),
            web.get("/api/integration", api.integration),
            web.get("/api/ws", api.websocket),
            web.get("/", api.static),
            web.get("/{path:.+}", api.static),
        ]
    )
    app.on_startup.append(api.on_startup)
    app.on_shutdown.append(api.on_shutdown)
    app.on_cleanup.append(api.on_cleanup)
    return app
