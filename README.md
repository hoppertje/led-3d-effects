# LED 3D Effects

3D light effects for WLED in Home Assistant. Effects move through the real shape of your lights, such as a Christmas tree, instead of along the string.

![The app with a live 3D view of a tree](docs/screenshot.png)

- **Live 3D view** of your lights: turn, zoom, and click an LED to find it on the real tree.
- **Effects** such as candy cane, aurora, fireworks and a slice you can drag, with presets and smooth transitions.
- **React to music** heard by another WLED with a microphone.
- **Home Assistant light**, with triggers for automations, such as a rocket when the doorbell rings.

## What you need

- Home Assistant with add-ons (called apps in newer versions), on a 64-bit PC or Raspberry Pi (amd64 or aarch64).
- Lights controlled by [WLED](https://kno.wled.ge), in the same network.
- A 3D scan of your LEDs: the 3D CSV made by [MariMapper](https://github.com/TheMariday/marimapper) with a webcam. No scan yet? Try the app with [sample_tree.csv](sample_tree.csv), a generated tree.

## Install

There are two parts. The **add-on** runs the effects and has the 3D view. The **integration** is optional: it adds the light, buttons and other controls to Home Assistant, and passes on the sound for music.

### 1. Add-on

[![Add the add-on repository to Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fhoppertje%2Fled-3d-effects)

Or by hand: in the add-on store, choose ⋮ → **Repositories** and add `https://github.com/hoppertje/led-3d-effects`.

Then install **LED 3D Effects** and start it. Installing takes a few minutes, because Home Assistant builds the add-on itself. Open it from the sidebar and follow the [first steps](addon/led-3d-effects/DOCS.md#first-use).

### 2. Integration

This needs [HACS](https://hacs.xyz).

[![Open the repository in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=hoppertje&repository=led-3d-effects&category=integration)

Or by hand: in HACS, choose ⋮ → **Custom repositories** and add the same address with the type **Integration**.

Download it, restart Home Assistant, and go to Settings → Devices & services. Choose **Add** next to **LED 3D Effects** under Discovered, or use **Add integration**: it finds the add-on by itself. Your lights appear in Home Assistant when you have saved their name and WLED address in the app. With the name "Christmas tree", the light is `light.christmas_tree`.

## More

- [Manual](addon/led-3d-effects/DOCS.md): effects, presets, music, automations and solving problems
- [Changelog](addon/led-3d-effects/CHANGELOG.md)
- [Development](docs/README.md), including the command line script `wled3d.py`

Questions or problems? [Open an issue](https://github.com/hoppertje/led-3d-effects/issues).

## License

[MIT](LICENSE). The app includes [three.js](https://threejs.org), also under the [MIT license](addon/led-3d-effects/app/led_3d_effects/static/vendor/LICENSE).

This is an independent project. It is not part of WLED, MariMapper or Home Assistant.
