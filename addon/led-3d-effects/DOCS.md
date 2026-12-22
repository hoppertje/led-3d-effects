# LED 3D Effects

Streams 3D light effects to a tree with WLED. It uses the position of every LED, scanned with MariMapper, so effects move through the tree instead of along the string.

## First use

1. Install and start the add-on. Turn on **Start on boot** and, if you like, **Show in sidebar**.
2. Open **LED 3D Effects** from the sidebar.
3. Upload your MariMapper **3D** CSV (header `index,x,y,z,…`). You do this once: the add-on keeps the file across restarts, updates and backups.
4. Under **Settings**, enter a name for your lights, such as "Christmas tree", and the address of your WLED controller. Press **Test**, then **Save**. Use its IP address and give it a fixed one in your router; names ending in `.local` may not work from an add-on.
5. Turn on **Send to WLED** and choose an effect.

The Configuration tab in Home Assistant is empty on purpose. All settings are in the app.

## The 3D view

- Drag to turn the tree, scroll or pinch to zoom.
- Click an LED to light up only that LED on the real tree for 10 seconds (when **Send to WLED** is on).
- With the **Slice** effect, drag the ring up or down in the view.
- MariMapper doesn't always find every LED. The add-on estimates the missing positions from the neighbours on the string. **Show estimated LEDs** marks them.

## Presets and transitions

Under **Presets**, type a name and press **Save** to keep the current effect with its colours, speed and brightness; while cycling, also the effects in the cycle. Click a preset to bring it back. It doesn't turn the tree on or off. To change a preset, save again under the same name. To delete one, select it first.

Changes fade smoothly. Set the time with **Transition** in the settings, or 0 to turn it off.

## Music

The tree can follow the music that another WLED hears. That WLED needs a microphone or line-in and the AudioReactive usermod. The LED 3D Effects integration must be installed too (see below), because it receives the sound and passes it on to the add-on.

1. On that WLED: Config → Usermods → AudioReactive, set **Sync mode** to **Send** and keep port 11988. WLED may need a restart.
2. In the app, the **React to music** card shows from which WLED it hears music.
3. Turn on **React to music** to let every effect follow the volume and the beat, or choose one of the **Music** effects.

If the app says "No sound received", look at the diagnostic entity **Sound sync** of your lights in Home Assistant:

- **Disconnected**: the music doesn't reach Home Assistant. It is sent by multicast to 239.0.0.1, which some routers, WiFi access points and virtual machine hosts don't pass on. The attribute `error` says if the port could not be opened.
- **Connected**, with `source` the address of your WLED: Home Assistant receives the music. If `addon_connected` is false, the integration has no connection to the add-on.

Both WLEDs and Home Assistant must be in the same network. If nothing arrives over Wi-Fi, check that your router or access point doesn't block multicast. If the tree reacts too little or too much, change **Sensitivity**.

By default, beats are limited to 3 per second and the light falls slowly. For a faster, sharper reaction, turn on **Allow fast flashing** in the settings. Fast flashing can cause seizures in people with photosensitive epilepsy, so ask your guests first.

## Triggers

The buttons under **Trigger** play something once over the current effect: a flash, rocket, shockwave, lightning, confetti, sparkle burst, wipe or doorbell. They also work while **Send to WLED** is off: the tree then shows only the trigger. If you start several at once, they follow each other shortly, so the tree never flashes more than 3 times per second (unless you turn on **Allow fast flashing**).

## Control from Home Assistant

The **LED 3D Effects** integration adds the tree to Home Assistant, for dashboards, automations and voice control.

1. In HACS, choose ⋮ → **Custom repositories**, add `https://github.com/hoppertje/led-3d-effects` with the type **Integration**, and download it. Without HACS, copy the folder `custom_components/led_3d_effects` from that repository to `custom_components` in your Home Assistant configuration folder.
2. Restart Home Assistant.
3. Go to Settings → Devices & services. Choose **Add** next to LED 3D Effects under Discovered. You can also use **Add integration** and search for LED 3D Effects: it finds the add-on by itself, if that is running.

   Your lights appear as a device when you have saved their name and address in the app. You don't need a map for this, only for turning them on. The entity IDs follow from the name: `light.christmas_tree`, `button.christmas_tree_rocket`. If you change the name later, the entity IDs stay the same, so your automations keep working.

| Entity | What it does |
|---|---|
| Light, with the name of your lights | On and off, brightness, effect |
| Select **Preset** | Choose a preset that you saved in the app |
| Switch **Cycle effects** | Go through the effects automatically |
| Switch **React to music** | Let every effect follow the music |
| Number **Effect speed** | Speed of the current effect |
| Number **Slice height** | Height of the slice effect |
| Buttons | Play a trigger once, such as a flash or a rocket |

Example: turn on the tree at sunset, and fire a rocket when the doorbell rings (replace the doorbell entity).

```yaml
- alias: Tree on at sunset
  triggers:
    - trigger: sun
      event: sunset
  actions:
    - action: light.turn_on
      target: { entity_id: light.christmas_tree }
      data: { effect: Candy cane, brightness_pct: 60 }

- alias: Rocket when the doorbell rings
  triggers:
    - trigger: state
      entity_id: binary_sensor.doorbell
      to: "on"
  actions:
    - action: button.press
      target: { entity_id: button.christmas_tree_rocket }
```

## If the tree looks wrong

Choose the effect **Height test**: the bottom should be red and the top blue.

| What you see | What to do |
|---|---|
| Top and bottom swapped | Turn on **Flip upside down** |
| Colours run sideways | Choose another **Up axis** |
| The last LEDs stay dark | Enter the real number of LEDs under **LED count** |
| Colours look too dark or washed out | WLED may apply gamma too: set **Gamma** to 1 |

## If WLED doesn't react

- Press **Test** in the settings. If that fails, the address is wrong or WLED is off.
- WLED must accept realtime data: in WLED, Config → Sync Interfaces → Realtime, **Receive UDP realtime** on.
- The add-on sends DDP to UDP port 4048. Home Assistant must be able to reach WLED on that port.

When you turn off **Send to WLED**, WLED returns to its own effect after a few seconds.

## If the integration doesn't connect

- Check that the add-on is running. Its log should say "Announced the add-on to Home Assistant".
- If the integration asks for a host, port and token, it did not find the add-on. Start the add-on and try again, or copy the details from the app: Settings → Home Assistant integration.
- If the integration is there but has no device, save a name and an address under **Settings** in the app.

## Data

The map and the settings are in the add-on's own data folder and part of its Home Assistant backup. Uninstalling the add-on removes them, so keep your original CSV.
