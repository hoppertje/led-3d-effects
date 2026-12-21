# Development workflow

Local first: everything except the Docker and integration tests runs on your own PC.

## 1. Requirements
Python 3.14, git, `make`, and Docker for the smoke test (on Windows this needs WSL; without it, CI runs the test). No Node.js: the frontend has no build step.

## 2. Set up and run
```sh
make setup        # .venv with the runtime and dev packages
make fake-wled    # terminal 1: a pretend WLED that checks the DDP stream
make dev          # terminal 2: the add-on on http://localhost:8099, data in .local/
```
- In the app, upload `sample_tree.csv` and use `127.0.0.1` as the WLED address. To try the real tree, stop the fake WLED, enter the real address and start with `make dev WLED_HTTP=80`.
- Frontend changes need only a browser refresh. Backend changes need a restart of `make dev`.
- Start over by removing `.local/`.

| Variable | Default | Purpose |
|---|---|---|
| `L3D_DATA_DIR` | `/data` | Settings and map |
| `L3D_PORT` | `8099` | HTTP port |
| `L3D_ALLOW_ANY_CLIENT` | off | `1` accepts requests that don't come from the Ingress proxy. Local use only |
| `L3D_AUDIO_PORT` | `11988` | Port for the music of another WLED. `python tools/fake_audio.py` sends test music to this PC only |
| `L3D_WLED_HTTP_PORT` | `80` | Port for the Test button; 8081 with the fake WLED |

## 3. Checks
```sh
make check        # ruff, mypy, pytest: the same as CI. Run before every commit
make smoke        # build the image, upload a map, restart, check that it is kept
```

The integration has its own tests, in a separate environment because they install Home Assistant itself. They need Linux or macOS; CI runs them on every pull request.
```sh
python -m venv .venv-ha && .venv-ha/bin/pip install -r tests_ha/requirements.txt
.venv-ha/bin/pytest -c tests_ha/pytest.ini tests_ha
```

## 4. Branches and commits
- Work on a short-lived branch (`feature/<slug>`, `fix/<slug>`) and merge it into `main` through a pull request with green CI.
- **Home Assistant follows `main`.** It offers an update as soon as `version` in `config.yaml` changes there. Until then, installed add-ons don't change.

## 5. Release
1. Change the version in `addon/led-3d-effects/config.yaml`, `app/led_3d_effects/__init__.py` and `custom_components/led_3d_effects/manifest.json` (a test checks that they are equal) and add a CHANGELOG entry.
2. Run `make check smoke`, open the pull request, merge.
3. Publish a GitHub release on `main`, with the changelog entry as its text: `gh release create v0.5.0 --target main --title 0.5.0 --notes "…"`. HACS shows it as the new version of the integration.
4. In HA: Add-on store → ⋮ → Check for updates, then update. HA builds the image itself, which takes a few minutes.

## 6. Install on Home Assistant
**From GitHub:** Settings → Add-ons (Apps) → Store → ⋮ → Repositories, add `https://github.com/hoppertje/led-3d-effects`.

**Local, without GitHub** (quickest for trying a change): copy the folder `addon/led-3d-effects` to the `addons` share of HA (Samba app), then Store → ⋮ → Check for updates. It appears under Local add-ons.

## 7. First-install checklist
- [ ] The add-on builds and starts; the log shows no errors.
- [ ] **LED 3D Effects** opens from the sidebar, also in the HA phone app.
- [ ] CSV uploaded; the tree is upright. **Height test** shows red at the bottom, blue at the top.
- [ ] **Test** finds WLED, and its LED count matches the map.
- [ ] Clicking an LED in the view lights the right LED on the tree.
- [ ] Effects run smoothly on the tree; the fps in the app is close to the setting.
- [ ] After restarting the add-on, the map is still there and streaming resumes.
- [ ] The integration is discovered; the light, the effects and the buttons work from a dashboard.
- [ ] CPU use of the add-on is acceptable on your HA machine; lower the fps if not.
