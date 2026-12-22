# Changelog

## 0.6.1

- New diagnostic entity **Sound sync** in the integration. It shows whether Home Assistant receives music from a WLED, from which address, and how many packets per second. That tells you where the sound gets lost when the app says "No sound received".

## 0.6.0

- You now enter the name of your lights in the app, under **Settings**, next to the WLED address. The integration is called LED 3D Effects, you add it only once, and your lights are a device in it. Another name in the app also renames the device; entity IDs stay the same.
- **Add integration** finds the add-on by itself. Before, it always asked for the host, port and token.
- The integration keeps working after you reinstall the add-on.
- After updating, open the app and save a name. Until then, the integration shows no device.

## 0.5.0

- New name: LED 3D Effects, before this MariMapper WLED. Home Assistant sees it as a new add-on and a new integration, so settings are not taken over and the entity IDs change. If you used the old version, note your settings, remove the old add-on and integration, install the new ones and upload your CSV again.
- The integration asks for a name for your lights, such as "Christmas tree". The entity IDs follow from it: `light.christmas_tree`.

## 0.4.1

- Fix the add-on not starting on older processors and on virtual machines with a basic CPU type ("your machine doesn't support X86_V2").

## 0.4.0

- React to music: another WLED with a microphone (AudioReactive, Sync mode Send) shares its sound with the tree. Every effect can follow it, and there are three music effects: spectrum, bass pulse and level meter.
- The integration receives the sound and passes it on, so the add-on needs no open port or access to your network.
- **Allow fast flashing** in the settings lifts the limit of 3 flashes per second for music and triggers.

## 0.3.0

- Presets: save the current effect, colours, speed and brightness under a name. Home Assistant gets a **Preset** list.
- Smooth transitions between effects, colours and brightness, and when turning the tree on or off. Set the time in Settings, or 0 for none.
- Quieter log: streaming is logged once per WLED address, not for every trigger.

## 0.2.0

- Control from Home Assistant through the new LED 3D Effects integration: a light with brightness and effects, effect cycling, speed, slice height, and a button for every trigger.
- Eleven new effects: solid colour, gradient, candy cane, comet, lighthouse, fill up, waves, plasma, aurora, fireworks and ornaments.
- Triggers: effects such as a flash or a rocket that play once over the current effect, also while the tree is off.

## 0.1.0

First version as a Home Assistant add-on.

- Upload the MariMapper 3D CSV once in the app; it is kept across restarts and updates.
- Interactive 3D view with the live colours, LED identification and a slice you can drag.
- Ten effects with their own settings, cycling, brightness and gamma.
- Streaming to WLED over DDP, which resumes after a restart.
