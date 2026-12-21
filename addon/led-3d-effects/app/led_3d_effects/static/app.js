// Control page. The state from the server is authoritative; changes that are not
// confirmed yet are laid over it, so that controls don't jump back.

const $ = id => document.getElementById(id);
const PATCH_INTERVAL = 60; // ms between two settings requests
const EDIT_HOLD = 800; // ms after the last input before the server may move a control
const MAX_CSV = 5 * 1024 * 1024;

let state = null;
let connected = false;
let viewer = null;
let map = null; // last answer of api/map, with its id

// --- Helpers --------------------------------------------------------------

const isObject = v => v !== null && typeof v === "object" && !Array.isArray(v);

/** Returns a new object: `patch` merged into `base`; arrays are replaced */
function merge(base, patch) {
  const out = { ...base };
  for (const [key, value] of Object.entries(patch ?? {})) {
    out[key] = isObject(value) ? merge(isObject(out[key]) ? out[key] : {}, value) : value;
  }
  return out;
}

function setText(el, text) {
  if (el.textContent !== text) el.textContent = text;
}

function showIn(el, text, target = el) {
  if (text) setText(target, text);
  el.hidden = !text;
  if (!text) target.textContent = "";
}

const percent = v => `${Math.round(v * 100)}%`;
const effectOf = name => state.effects.find(e => e.name === name);
const labelOf = name => effectOf(name)?.label ?? name;

async function api(path, options = {}) {
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new Error("No connection to the add-on. Try again in a moment.");
  }
  const body = await response.json().catch(() => null);
  if (!response.ok) throw new Error(body?.message || `The add-on answered with an error (${response.status}).`);
  if (!body) throw new Error("The add-on gave an answer that could not be read.");
  return body;
}

const postJson = (path, body, method = "POST") =>
  api(path, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

let errorTimer;
function showError(message) {
  showIn($("action-error"), message, $("action-error-text"));
  clearTimeout(errorTimer);
  if (message) errorTimer = setTimeout(() => showError(""), 10000);
}

// --- Settings queue: one request at a time, at most every 60 ms, last value wins

let pending = null;
let inFlight = null;
let lastSent = 0;
let flushTimer = 0;

const settings = () => merge(merge(state.settings, inFlight), pending);

function change(patch) {
  if (!state) return;
  pending = merge(pending ?? {}, patch);
  scheduleFlush();
  render();
}

function scheduleFlush() {
  if (flushTimer || inFlight || !pending) return;
  flushTimer = setTimeout(flush, Math.max(0, lastSent + PATCH_INTERVAL - performance.now()));
}

async function flush() {
  flushTimer = 0;
  inFlight = pending;
  pending = null;
  lastSent = performance.now();
  try {
    state = await postJson("api/settings", inFlight, "PATCH");
  } catch (error) {
    holds.clear(); // go back to the values of the server
    showError(error.message);
  }
  inFlight = null;
  scheduleFlush();
  render();
}

// --- Controls that the user is editing ------------------------------------

const holds = new Map(); // element -> time until which the server may not change it
let pressedRange = null;
const hold = el => holds.set(el, Date.now() + EDIT_HOLD);

document.addEventListener("pointerdown", e => {
  if (e.target instanceof HTMLInputElement && e.target.type === "range") pressedRange = e.target;
}, true);
for (const type of ["pointerup", "pointercancel"]) {
  addEventListener(type, () => { if (pressedRange) hold(pressedRange); pressedRange = null; }, true);
}

function editing(el) {
  if (el === pressedRange || Date.now() < (holds.get(el) ?? 0)) return true;
  return document.activeElement === el && (el.type === "text" || el.type === "number");
}

function setValue(el, value) {
  value = String(value ?? "");
  if (!editing(el) && el.value !== value) el.value = value;
}

function onInput(el, handler) {
  el.addEventListener("input", () => { hold(el); handler(el); });
}

/** Number fields send when the edit is finished, and only if the value is valid */
function onNumber(el, handler) {
  el.addEventListener("change", () => {
    if (!el.reportValidity()) return;
    hold(el);
    handler(el.value === "" ? null : Number(el.value));
  });
}

// --- Render ---------------------------------------------------------------

let firstRender = true;
let effectsKey = "";
let triggersKey = "";
let presetsKey = "";
let deleteArmed = null; // name of the preset that a second click deletes

function render() {
  if (!state) return renderStatus();
  const s = settings();
  const { status } = state;
  const shown = (s.playback.cycle && status.effect) || s.playback.effect;

  if (firstRender) {
    firstRender = false;
    $("app").classList.remove("loading");
    $("settings").open = !s.wled.host || !s.wled.name;
  }

  const key = JSON.stringify(state.effects);
  if (key !== effectsKey) {
    effectsKey = key;
    buildEffects();
  }

  const triggers = JSON.stringify(state.triggers);
  if (triggers !== triggersKey) {
    triggersKey = triggers;
    buildTriggers();
  }

  renderStatus(shown);
  showIn($("stream-error"), status.error);

  // Output
  const blocked = !state.map ? "Upload your LED map first."
    : !s.wled.host ? "Enter the WLED address in Settings first." : "";
  const enabled = s.output.enabled;
  $("output").setAttribute("aria-checked", enabled);
  $("output").disabled = Boolean(blocked) && !enabled; // always possible to turn it off
  setText($("output-note"), blocked || (enabled ? "" : "Off: effects show only on this page."));
  setValue($("brightness"), s.output.brightness);
  setText($("brightness-value"), percent($("brightness").value));

  // Effects
  for (const button of $("effects").children) {
    button.setAttribute("aria-pressed", button.dataset.name === shown);
  }
  setText($("effect-description"), effectOf(shown)?.description ?? "");
  renderParams(shown, s.params[shown] ?? {});

  // Presets
  const names = (state.settings.presets ?? []).map(p => p.name);
  if (JSON.stringify(names) !== presetsKey) {
    presetsKey = JSON.stringify(names);
    buildPresets(names);
  }
  for (const button of $("presets").children) {
    button.setAttribute("aria-pressed", button.dataset.name === status.preset);
  }
  if (deleteArmed !== status.preset) deleteArmed = null;
  $("preset-delete").hidden = !status.preset;
  setText($("preset-delete"), !status.preset ? ""
    : deleteArmed ? `Click again to delete ${status.preset}` : `Delete ${status.preset}`);

  // Triggers
  for (const button of $("triggers").children) {
    button.disabled = !state.map;
    button.classList.toggle("playing", button.dataset.name === status.trigger);
  }

  // Music
  const { source, playing } = status.music;
  $("music").setAttribute("aria-checked", s.music.react);
  setText($("music-status"), playing ? `Hearing music from ${source}.`
    : source ? `Connected to ${source}. It is quiet there now.`
    : "No sound received. This needs the Home Assistant integration, and a WLED with a microphone that has AudioReactive, Sync mode on Send.");
  setValue($("sensitivity"), s.music.sensitivity);
  setText($("sensitivity-value"), `${Number($("sensitivity").value).toFixed(1)}x`);

  // Cycle
  $("cycle").setAttribute("aria-checked", s.playback.cycle);
  $("cycle-options").hidden = !s.playback.cycle;
  setValue($("duration"), s.playback.duration);
  for (const box of $("cycle-effects").querySelectorAll("input")) {
    box.checked = s.playback.cycle_effects.includes(box.value);
  }

  renderSettings(s);
  renderView(shown, s);
}

function renderStatus(shown) {
  const dot = $("status-dot");
  if (!connected) {
    dot.className = "dot off";
    setText($("status-text"), state ? "Not connected, trying again" : "Connecting");
    return;
  }
  const { streaming, fps } = state?.status ?? {};
  dot.className = streaming ? "dot live" : "dot ok";
  const parts = [streaming ? `Streaming at ${Math.round(fps)} fps` : "Connected"];
  if (state?.map && shown) parts.push(labelOf(shown));
  setText($("status-text"), parts.join(" · "));
}

function buildEffects() {
  $("effects").replaceChildren(...state.effects.map(effect => {
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.name = effect.name;
    button.textContent = effect.label;
    button.addEventListener("click", () => change({ playback: { effect: effect.name, cycle: false } }));
    return button;
  }));
  $("cycle-effects").replaceChildren(...state.effects.map(effect => {
    const label = document.createElement("label");
    label.className = "check";
    const box = document.createElement("input");
    box.type = "checkbox";
    box.value = effect.name;
    box.addEventListener("change", () => {
      const names = [...$("cycle-effects").querySelectorAll("input:checked")].map(b => b.value);
      if (names.length) return change({ playback: { cycle_effects: names } });
      box.checked = true;
      showError("Keep at least one effect in the cycle.");
    });
    label.append(box, effect.label);
    return label;
  }));
  paramsFor = null;
}

async function presetRequest(request) {
  try {
    // Let slider changes that are still on their way arrive first
    while (pending || inFlight) await new Promise(resolve => setTimeout(resolve, 30));
    state = await request();
    holds.clear();
    render();
    return true;
  } catch (error) {
    showError(error.message);
    return false;
  }
}

function buildPresets(names) {
  $("presets").replaceChildren(...names.map(name => {
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.name = name;
    button.textContent = name;
    button.addEventListener("click", () => presetRequest(() => postJson("api/presets/apply", { name })));
    return button;
  }));
}

$("preset-form").addEventListener("submit", async e => {
  e.preventDefault();
  const name = $("preset-name").value;
  if (await presetRequest(() => postJson("api/presets", { name }))) $("preset-name").value = "";
});

$("preset-delete").addEventListener("click", () => {
  const name = state.status.preset;
  if (deleteArmed !== name) {
    deleteArmed = name;
    return render();
  }
  deleteArmed = null;
  presetRequest(() => api(`api/presets?name=${encodeURIComponent(name)}`, { method: "DELETE" }));
});

function buildTriggers() {
  $("triggers").replaceChildren(...(state.triggers ?? []).map(trigger => {
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.name = trigger.name;
    button.textContent = trigger.label;
    button.title = trigger.description;
    button.addEventListener("click", async () => {
      try {
        await postJson("api/trigger", { name: trigger.name });
      } catch (error) {
        showError(error.message);
      }
    });
    return button;
  }));
}

let paramsFor = null;
let paramControls = [];

function renderParams(name, values) {
  // While cycling, don't take away a control that is being used
  if (paramsFor !== name && !paramControls.some(c => editing(c.input))) buildParams(name);
  if (paramsFor !== name) return;
  for (const { spec, input, output } of paramControls) {
    setValue(input, values[spec.key] ?? spec.default);
    if (output) setText(output, formatParam(spec, Number(input.value)));
  }
}

function buildParams(name) {
  paramsFor = name;
  paramControls = [];
  const rows = (effectOf(name)?.params ?? []).map(spec => {
    const row = document.createElement("div");
    row.className = "field";
    const input = document.createElement("input");
    input.id = `param-${spec.key}`;
    input.type = spec.type === "color" ? "color" : "range";
    const label = document.createElement("label");
    label.htmlFor = input.id;
    label.textContent = spec.label;
    row.append(label);
    let output = null;
    if (spec.type !== "color") {
      input.min = spec.min;
      input.max = spec.max;
      input.step = spec.step;
      output = document.createElement("output");
      output.htmlFor = input.id;
      row.append(output);
    }
    row.append(input);
    onInput(input, () => {
      const value = spec.type === "color" ? input.value : Number(input.value);
      change({ params: { [name]: { [spec.key]: value } } });
    });
    paramControls.push({ spec, input, output });
    return row;
  });
  $("params").replaceChildren(...rows);
}

function formatParam(spec, value) {
  if (spec.key === "speed") return value === 0 ? "Stopped" : `${value.toFixed(2)}x`;
  if (spec.min === 0 && spec.max === 1) return percent(value);
  return String(Number(value.toFixed(3)));
}

let hostDirty = false;

function renderSettings(s) {
  const host = $("host");
  const name = $("name");
  const saved = state.settings.wled;
  if (hostDirty && saved.host === cleanHost(host.value) && saved.name === name.value.trim()) {
    hostDirty = false;
    if (hostSaving) hostResult("Saved.", "ok");
    hostSaving = false;
  }
  if (!hostDirty) {
    setValue(host, saved.host);
    setValue(name, saved.name);
  }
  $("host-save").disabled = !hostDirty;
  $("host-test").disabled = testing || !cleanHost(host.value);

  setValue($("gamma"), s.output.gamma);
  setText($("gamma-value"), Number($("gamma").value).toFixed(2));
  setValue($("fps"), s.output.fps);
  setText($("fps-value"), $("fps").value);

  $("fast-flashes").checked = s.output.fast_flashes;
  setValue($("transition"), s.playback.transition);
  const seconds = Number($("transition").value);
  setText($("transition-value"), seconds ? `${seconds.toFixed(1)} s` : "Off");

  const info = state.map;
  $("map-options").hidden = !info;
  setText($("map-info"), info
    ? `${info.name}: ${info.count} LEDs` +
      (info.missing ? `, of which ${info.missing} were not found by the scan and have an estimated position.` : ", all found by the scan.")
    : "No map uploaded.");
  if (info) {
    setText($("map-up").options[0], info.up && s.map.up === "auto" ? `Automatic (${info.up.toUpperCase()})` : "Automatic");
    setValue($("map-up"), s.map.up);
    $("map-flip").checked = s.map.flip;
    setValue($("map-count"), s.map.led_count);
  }
  setText($("version"), `Version ${state.version}`);
}

// --- View -----------------------------------------------------------------

let selected = null;
let selectedHold = 0; // our own click wins over an older state for a moment

function renderView(shown, s) {
  const hasMap = Boolean(state.map);
  $("drop").hidden = hasMap;
  $("view").classList.toggle("empty", !hasMap);
  $("view-tools").hidden = !hasMap || !viewer;

  if (Date.now() > selectedHold) selected = state.status.identify ?? null;
  syncMap();

  const slice = shown === "slice" ? s.params.slice : null;
  $("view-hint").hidden = !hasMap || !viewer;
  setText($("view-hint"), selected !== null ? `LED ${selected} is lit. Click it again to stop.`
    : slice ? "Drag the ring up or down to move the slice."
    : "Drag to turn. Click an LED to light it on the tree.");
  if (!viewer) return;
  viewer.setSelected(selected);
  if (slice) {
    const spec = effectOf("slice")?.params.find(p => p.key === "height");
    viewer.setSlice({
      height: slice.height ?? 0.5, color: slice.color ?? "#ffffff",
      min: spec?.min ?? 0, max: spec?.max ?? 1,
    });
  } else {
    viewer.setSlice(null);
  }
}

let wantedMap = null; // id that is being fetched or shown

function syncMap() {
  const id = state.map?.id ?? null;
  if (id === wantedMap) return;
  wantedMap = id;
  if (id === null) {
    map = null;
    viewer?.clearMap();
  } else {
    loadMap(id);
  }
}

async function loadMap(id) {
  try {
    const data = await api("api/map");
    if (id !== wantedMap) return; // a newer map is on its way
    map = data;
    viewer?.setMap(map);
    if (state) render();
  } catch (error) {
    if (id !== wantedMap) return;
    showError(error.message);
    setTimeout(() => { if (id === wantedMap) loadMap(id); }, 3000);
  }
}

async function identify(index) {
  if (index === selected) index = null;
  if (index === null && selected === null) return;
  selected = index;
  selectedHold = Date.now() + EDIT_HOLD;
  render();
  try {
    await postJson("api/identify", { index });
  } catch (error) {
    selectedHold = 0;
    showError(error.message);
    render();
  }
}

function showTooltip(hit) {
  const tip = $("tooltip");
  tip.hidden = !hit;
  if (!hit) return;
  setText(tip, `LED ${hit.index}${hit.known ? "" : ", estimated position"}`);
  const x = Math.min(hit.x + 14, $("view").clientWidth - tip.offsetWidth - 6);
  const y = hit.y > 44 ? hit.y - 38 : hit.y + 16;
  tip.style.transform = `translate(${Math.round(Math.max(6, x))}px, ${Math.round(y)}px)`;
}

async function initViewer() {
  try {
    const { Viewer } = await import("./viewer.js");
    viewer = new Viewer($("view"), {
      onPick: identify,
      onHover: showTooltip,
      onSliceDrag: height => change({ params: { slice: { height } } }),
    });
  } catch (error) {
    console.error(error);
    $("view-message").hidden = false;
    setText($("view-message"), "The 3D view is not available because this browser does not support WebGL. All controls still work.");
    return;
  }
  viewer.setShowEstimated($("show-estimated").checked);
  if (map) viewer.setMap(map);
  render();
}

$("reset-view").addEventListener("click", () => viewer?.resetView());
$("auto-rotate").addEventListener("click", e => {
  const on = e.currentTarget.getAttribute("aria-pressed") !== "true";
  e.currentTarget.setAttribute("aria-pressed", on);
  viewer?.setAutoRotate(on);
});
$("show-estimated").addEventListener("change", e => viewer?.setShowEstimated(e.target.checked));

// --- Panel controls -------------------------------------------------------

$("action-error-close").addEventListener("click", () => showError(""));
$("output").addEventListener("click", () => change({ output: { enabled: !settings().output.enabled } }));
$("fast-flashes").addEventListener("change", e => change({ output: { fast_flashes: e.target.checked } }));
$("music").addEventListener("click", () => change({ music: { react: !settings().music.react } }));
onInput($("sensitivity"), el => change({ music: { sensitivity: Number(el.value) } }));
$("cycle").addEventListener("click", () => change({ playback: { cycle: !settings().playback.cycle } }));
onInput($("brightness"), el => change({ output: { brightness: Number(el.value) } }));
onInput($("gamma"), el => change({ output: { gamma: Number(el.value) } }));
onInput($("fps"), el => change({ output: { fps: Number(el.value) } }));
onInput($("transition"), el => change({ playback: { transition: Number(el.value) } }));
onNumber($("duration"), value => change({ playback: { duration: value } }));
onNumber($("map-count"), value => change({ map: { led_count: value } }));
$("map-up").addEventListener("change", e => change({ map: { up: e.target.value } }));
$("map-flip").addEventListener("change", e => change({ map: { flip: e.target.checked } }));

// WLED name and address
let testing = false;
let hostSaving = false;
const cleanHost = text => text.trim().replace(/^https?:\/\//i, "").replace(/\/.*$/, "");

function hostResult(text, kind = "") {
  $("host-result").className = `result ${kind}`;
  showIn($("host-result"), text);
}

for (const id of ["name", "host"]) $(id).addEventListener("input", () => {
  hostDirty = true;
  hostSaving = false;
  hostResult("");
  render();
});
$("host-form").addEventListener("submit", e => {
  e.preventDefault();
  if (!state || !hostDirty) return;
  $("host").value = cleanHost($("host").value);
  $("name").value = $("name").value.trim();
  if (!$("name").value) {
    hostResult("Enter a name for your lights, such as Christmas tree.", "bad");
    $("name").focus();
    return;
  }
  hostSaving = true;
  change({ wled: { name: $("name").value, host: $("host").value } });
});
$("host-test").addEventListener("click", async () => {
  const host = cleanHost($("host").value);
  testing = true;
  hostResult("Testing the connection");
  render();
  let text, kind;
  try {
    const result = await postJson("api/wled/test", { host });
    if (result.ok) {
      const leds = result.led_count;
      text = `Found ${result.name || "WLED"}, version ${result.version ?? "unknown"}, ${leds ?? "unknown number of"} LEDs.`;
      kind = "ok";
      if (state.map && leds != null && leds < state.map.count) {
        text += ` Your map has ${state.map.count} LEDs. Raise the LED count in WLED, or the last ones stay dark.`;
        kind = "warn";
      }
    } else {
      text = result.message || "WLED did not answer at this address.";
      kind = "bad";
    }
  } catch (error) {
    text = error.message;
    kind = "bad";
  }
  testing = false;
  if (cleanHost($("host").value) === host) hostResult(text, kind);
  render();
});

// --- Map upload -----------------------------------------------------------

let uploading = false;

function mapError(message) {
  const first = !state?.map;
  showIn($("drop-error"), first ? message : "");
  showIn($("map-error"), first ? "" : message);
}

async function upload(file) {
  if (!file || uploading) return;
  mapError("");
  if (file.size > MAX_CSV) return mapError("This file is larger than 5 MB. Choose the 3D CSV from MariMapper.");
  uploading = true;
  for (const id of ["choose-file", "map-replace"]) $(id).disabled = true;
  setText($("choose-file"), "Uploading");
  try {
    state = await api(`api/map?name=${encodeURIComponent(file.name)}`, {
      method: "POST", headers: { "Content-Type": "text/csv" }, body: file,
    });
  } catch (error) {
    mapError(error.message);
  }
  uploading = false;
  for (const id of ["choose-file", "map-replace"]) $(id).disabled = false;
  setText($("choose-file"), "Choose a file");
  render();
}

for (const id of ["choose-file", "map-replace"]) $(id).addEventListener("click", () => $("file").click());
$("file").addEventListener("change", async e => {
  const file = e.target.files[0];
  await upload(file);
  e.target.value = ""; // the same file can be chosen again
});

// A file dropped beside the drop zone must not replace the page
addEventListener("dragover", e => {
  e.preventDefault();
  const over = !$("drop").hidden && $("drop").contains(e.target);
  $("drop").classList.toggle("over", over);
  e.dataTransfer.dropEffect = over ? "copy" : "none";
});
addEventListener("dragleave", e => { if (!e.relatedTarget) $("drop").classList.remove("over"); });
addEventListener("drop", e => {
  e.preventDefault();
  $("drop").classList.remove("over");
  if (!$("drop").hidden && $("drop").contains(e.target)) upload(e.dataTransfer.files[0]);
});

$("map-remove").addEventListener("click", () => {
  $("remove-dialog").returnValue = "";
  $("remove-dialog").showModal();
});
$("remove-dialog").addEventListener("close", async e => {
  if (e.target.returnValue !== "remove") return;
  mapError("");
  try {
    state = await api("api/map", { method: "DELETE" });
  } catch (error) {
    mapError(error.message);
  }
  render();
});

// --- WebSocket ------------------------------------------------------------

let backoff = 1000;

function connect() {
  const url = new URL("api/ws", location.href);
  url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
  const socket = new WebSocket(url);
  socket.binaryType = "arraybuffer";
  let lastMessage = Date.now();
  let done = false;

  // The server sends its state every 2 s; silence means that the connection is dead
  const watchdog = setInterval(() => {
    if (Date.now() - lastMessage < 10000) return;
    end();
    socket.close();
  }, 2000);

  function end() {
    if (done) return;
    done = true;
    clearInterval(watchdog);
    connected = false;
    render();
    setTimeout(connect, backoff);
    backoff = Math.min(10000, backoff * 2);
  }

  socket.onmessage = e => {
    if (done) return;
    lastMessage = Date.now();
    if (e.data instanceof ArrayBuffer) {
      viewer?.setFrame(new Uint8Array(e.data));
      return;
    }
    const message = JSON.parse(e.data);
    if (message.type !== "state") return;
    backoff = 1000;
    connected = true;
    state = message.state;
    render();
  };
  socket.onclose = end;
}

connect();
initViewer();

$("integration").addEventListener("toggle", async () => {
  if (!$("integration").open) return;
  const list = $("integration-details");
  try {
    const { host, port, token } = await api("api/integration");
    list.replaceChildren(...Object.entries({ Host: host, Port: port, Token: token }).flatMap(([name, value]) => {
      const term = document.createElement("dt");
      const details = document.createElement("dd");
      term.textContent = name;
      details.textContent = value;
      return [term, details];
    }));
  } catch (error) {
    showError(error.message);
  }
});
