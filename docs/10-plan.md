# Plan: LED 3D Effects as a Home Assistant add-on

Turn `wled3d.py` (a command line script) into a Home Assistant add-on. You install it, open it from the sidebar, upload the MariMapper CSV once, enter the WLED address and pick an effect on a live 3D view of the tree.

## 1. Scope

**In v1**
- Upload the MariMapper 3D CSV in the UI. It is stored in `/data`, so it survives restarts, updates and HA backups. It can be replaced or removed.
- All configuration in the UI. The add-on's Configuration tab in HA stays empty.
- Interactive three.js view: orbit and zoom, live colours of the real frames, click an LED to light it up on the real tree, drag the slice up and down in 3D.
- All effects of `wled3d.py`, with speed, cycling, and settings per effect.
- Streaming to WLED over DDP. It resumes by itself after a restart.

**Not in v1** (see §7): HA entities, multiple trees, building effects in the UI, running MariMapper's camera scan.

## 2. Decisions

| Topic | Choice | Why |
|---|---|---|
| Backend | Python 3.14, aiohttp, pydantic, numpy | Small and typed; the effects already use numpy |
| Rendering | On the server, in one thread | The tree keeps running with the browser closed. The view shows the exact frames that go to WLED |
| Frontend | Plain ES modules and a vendored three.js, **no Node build** | One page. No npm in the image or in CI, and HA builds the image quickly |
| Image | **Built by HA** from the add-on folder; no `image:` in `config.yaml` | No registry, token or release pipeline needed before the first install. |
| Source location | Inside `addon/led-3d-effects/` | HA uses the add-on folder as build context, so everything must be in it |
| Base image | Fixed in `FROM`, no `BUILD_FROM` argument | Supervisor versions can pass their own `BUILD_FROM`, which would replace the Python image by one without Python |
| Architectures | amd64 and aarch64 | HA often runs on a Raspberry Pi |
| UI language | English | As in the existing control page |
| Network | Ingress only, no open port | HA handles login. The backend accepts only the Ingress proxy (172.30.32.2) |
| CLI | `wled3d.py` stays, importing the effects from the add-on package | Useful for trying effects; effects exist in one place only |

## 3. Layout

```
repository.yaml                     HA: marks this as an add-on repository
addon/led-3d-effects/
  config.yaml Dockerfile DOCS.md CHANGELOG.md icon.png logo.png
  requirements.txt
  rootfs/                           s6 service
  app/led_3d_effects/              Python package
    ledmap.py effects.py ddp.py     map loading, effects, DDP packets
    engine.py                       render thread
    store.py                        settings and CSV in /data
    server.py __main__.py           HTTP, WebSocket, startup
    static/                         index.html, app.js, viewer.js, style.css, vendor/
tests/                              pytest
tools/                              fake_wled.py, smoke_test.py
wled3d.py control.html              CLI
```

## 4. How it works

```
browser ──Ingress──> aiohttp server ──settings──> engine thread ──DDP/UDP 4048──> WLED
   ^                        |                          |
   └──── WebSocket: state + RGB frames (max 20 fps) ───┘
```

- The engine renders at the configured fps when output is on, or when a browser is watching. Otherwise it sleeps.
- A WLED network error never stops the engine. It shows in the status, and the engine retries every 5 seconds.
- Settings are validated with pydantic and written atomically (temp file and rename). A broken settings file is set aside as `settings.json.broken` and replaced by defaults, so the add-on always starts.

### Coordinates
`z` is the height, 0 (bottom) to 1 (top). `x` and `y` are centred on the trunk with radius 1. `aspect` is the real height divided by the real radius, so that the view can draw the tree in its true shape: draw height = `z * aspect`.

## 5. API contract

All URLs in the frontend are **relative** (`api/state`, not `/api/state`), because Ingress serves the page below a path. Errors are `{"error": "<code>", "message": "<readable text>"}` with status 4xx.

| Method | Path | Body | Result |
|---|---|---|---|
| GET | `api/state` | – | State (below) |
| PATCH | `api/settings` | Partial settings, deep-merged | State |
| POST | `api/map?name=<file name>` | Raw CSV, max 5 MB | State |
| DELETE | `api/map` | – | State |
| GET | `api/map` | – | `{"count", "aspect", "positions": [x0,y0,z0,x1,…], "known": [true,…]}`; 404 `no_map` |
| POST | `api/identify` | `{"index": 12}` or `{"index": null}` | `{"index": …}`; lights one LED for 10 s |
| POST | `api/wled/test` | `{"host": "192.168.1.50"}` | `{"ok": true, "name", "version", "led_count"}` or `{"ok": false, "message"}` |
| GET | `api/ws` | WebSocket | See below |

**WebSocket**, server to client only:
- Text: `{"type": "state", "state": State}` on connect, on every change, and every 2 s for the status.
- Binary: one frame, `count * 3` bytes RGB, before gamma and brightness. Sent only while a map is loaded.

**State**
```json
{
  "version": "0.1.0",
  "map": {"id": "<opaque>", "name": "tree.csv", "count": 500, "found": 475, "missing": 25, "up": "y"},
  "settings": {
    "wled": {"name": "", "host": "", "port": 4048},
    "output": {"enabled": false, "brightness": 0.6, "gamma": 2.2, "fps": 40},
    "map": {"up": "auto", "flip": false, "led_count": null},
    "playback": {"effect": "rainbow_spin", "cycle": false, "duration": 30, "cycle_effects": ["rainbow_spin", "…"]},
    "params": {"rainbow_spin": {"speed": 1.0}, "slice": {"height": 0.5, "width": 0.06, "color": "#ffffff"}}
  },
  "effects": [
    {"name": "slice", "label": "Slice", "description": "…",
     "params": [
       {"key": "height", "label": "Height", "type": "range", "min": 0, "max": 1, "step": 0.005, "default": 0.5},
       {"key": "color", "label": "Colour", "type": "color", "default": "#ffffff"}]}
  ],
  "status": {"effect": "rainbow_spin", "streaming": false, "fps": 0.0, "error": null, "identify": null}
}
```
- `map` is `null` until a CSV is uploaded. `map.id` changes whenever the positions change (upload, or a changed `up`, `flip` or `led_count`); the frontend then fetches `api/map` again.
- `status.effect` is what is showing now; while cycling it differs from `playback.effect`.
- Every animated effect has a `speed` parameter (0 to 3, default 1). `slice` and `height_test` have none.
- Choosing an effect in the UI sends `{"playback": {"effect": …, "cycle": false}}`.
- `cycle_effects` defaults to all effects except `slice` and `height_test`.

Limits: brightness 0 to 1, gamma 1 to 3, fps 5 to 60, duration 3 to 3600, led_count 1 to 5000 or null, host a plain host name or IP address (empty allowed).

## 6. Verification

- **pytest:** CSV parsing (interpolation, axis, flip, bad files), every effect returns a valid frame, DDP packets, settings validation and persistence, API and access control.
- **Browser:** upload, view, change effect, slice, identify, reload keeps everything.
- **Fake WLED** (`tools/fake_wled.py`): receives real DDP packets and checks header, offset, length and frame size.
- **Docker smoke test:** build the image, upload the CSV, restart the container, check that the map is still there.

## 7. Later

1. Prebuilt images on GHCR with a release workflow. Updates then install faster.
2. WLED discovery on the network instead of typing an address.
3. Several maps or WLED devices.

## 8. Home Assistant integration (0.2.0)

A custom integration in `custom_components/led_3d_effects`, chosen over MQTT so that no broker is needed.

```
integration (HA Core) ──HTTP + WebSocket, token──> add-on port 8099 (HA's internal network)
add-on ──POST http://supervisor/discovery──> HA offers to set up the integration
```

- **Access:** requests to `api/…` with `Authorization: Bearer <token>` are accepted besides the Ingress proxy. The token is made once and kept in `/data/token`. The integration gets it through discovery, or by hand from `GET api/integration` (shown in the app).
- **One entry, a device per WLED** (0.6.0): there is one config entry for the add-on. The device gets its name from `wled.name` and is added once a name and address are saved, because the entity IDs follow from the name. Without a discovery flow, **Add integration** asks the Supervisor for the details of the add-on.
- **Updates are pushed:** the integration listens on `api/ws?frames=0`, which sends the state without frames. It doesn't count as a viewer, so the engine still sleeps when idle.
- **State** also has `instance` (a stable id of the installation), `triggers` and `status.trigger`.
- **Triggers:** `POST api/trigger` with `{"name": "rocket", "color": "#ff0000"}` (colour optional) plays an effect once over the running one. When the output is off, the trigger is still sent to WLED, after which the output stops again.
- **Presets** (0.3.0): stored in `settings.presets`. `POST api/presets` with `{"name"}` saves the current look, `POST api/presets/apply` with `{"name"}` uses it, `DELETE api/presets?name=` removes it; all return State. `status.preset` is the preset that equals the current look, or null.
- **Transitions** (0.3.0): `playback.transition`, 0 to 10 seconds, default 1. Used for effects, colours, brightness and on/off.
- **Music** (0.4.0): `audio.py` receives WLED's UDP Sound Sync (multicast 239.0.0.1:11988, 44-byte v2 packets). `settings.music` has `react` and `sensitivity`; `status.music` has `source` and `playing`. Multicast doesn't reach the closed network of add-ons, so the integration, which runs in HA Core, receives the packets and passes them on over its WebSocket: a binary message of 4 bytes sender address and the packet. `host_network` was considered and rejected: it would open the add-on's port to the LAN. `output.fast_flashes` lifts the limit of 3 flashes per second.
- **Tests:** `tests_ha/` runs the integration in a real Home Assistant core against the real add-on server.

## 9. Risks

| Risk | Handling |
|---|---|
| The Alpine image needs numpy wheels for musl | Check that wheels exist for both architectures before pinning |
| `.local` host names may not resolve in a container | Recommend a fixed IP address; the Test button shows problems at once |
| WLED and the add-on both apply gamma | Gamma is a setting; 1 turns it off |
| LEDs missing from the scan (25 of 500 in the sample; real scans can miss many more) | Interpolate along the string, as the script does; the view marks them |
| The development PC has no WSL, so Docker does not run there | The smoke test runs in CI on every pull request |
| Swapping two axes mirrors the tree | Axes are reordered cyclically and flip is a half turn; a test guards this |
| CRLF line endings break the s6 scripts when working on Windows | `.gitattributes` forces LF |
