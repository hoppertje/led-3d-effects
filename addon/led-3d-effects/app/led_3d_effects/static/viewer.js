// Interactive 3D view of the LED map. Knows nothing about the API:
// the page passes data in through methods and gets user actions through callbacks.
import * as THREE from "three";
import { OrbitControls } from "./vendor/OrbitControls.js";

const FOV = 40;
const CLICK_DISTANCE = 5; // px; more movement than this is an orbit drag
const TOOLBAR = 56; // px at the bottom that the page covers with buttons
const POINT_SIZE = 0.15; // world units, including the glow

const vertexShader = /* glsl */ `
  attribute vec3 rgb;
  attribute float known;
  uniform float uScale;
  uniform float uMinSize;
  uniform int uSelected;
  varying vec3 vRgb;
  varying float vKnown;
  varying float vSelected;
  void main() {
    vec4 mv = modelViewMatrix * vec4(position, 1.0);
    vRgb = rgb;
    vKnown = known;
    vSelected = gl_VertexID == uSelected ? 1.0 : 0.0;
    float size = max(uMinSize, ${POINT_SIZE} * uScale / -mv.z);
    gl_PointSize = size * (1.0 + vSelected * 0.8);
    gl_Position = projectionMatrix * mv;
  }
`;

const fragmentShader = /* glsl */ `
  uniform float uMark;
  varying vec3 vRgb;
  varying float vKnown;
  varying float vSelected;
  float ring(float d, float r, float w) {
    return 1.0 - smoothstep(0.0, w, abs(d - r));
  }
  void main() {
    float d = length(gl_PointCoord - 0.5) * 2.0;
    if (d > 1.0) discard;
    float level = max(vRgb.r, max(vRgb.g, vRgb.b));
    float core = 1.0 - smoothstep(0.22, 0.34, d);
    float glow = pow(1.0 - d, 2.4);
    vec3 col = vRgb * (core * 0.85 + glow * 0.65);
    col += vec3(level * 0.25) * (1.0 - smoothstep(0.0, 0.24, d));
    col += vec3(0.13, 0.17, 0.15) * core * (1.0 - level);
    col += vec3(0.35, 0.62, 0.95) * ring(d, 0.55, 0.14) * uMark * (1.0 - vKnown);
    col += vec3(1.0, 0.85, 0.45) * ring(d, 0.82, 0.12) * vSelected;
    gl_FragColor = vec4(col, 1.0);
  }
`;

export class Viewer {
  /**
   * @param {HTMLElement} container
   * @param {{onPick?: (index: number|null) => void, onHover?: (hit: object|null) => void,
   *          onSliceDrag?: (height: number) => void}} callbacks
   * Throws when WebGL is not available.
   */
  constructor(container, callbacks = {}) {
    this.container = container;
    this.callbacks = callbacks;
    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    this.renderer.setClearColor(0x000000, 0);
    this.canvas = this.renderer.domElement;
    this.canvas.setAttribute("role", "img");
    this.canvas.setAttribute("aria-label", "3D view of the LEDs in the tree");
    container.prepend(this.canvas);

    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(FOV, 1, 0.05, 200);
    this.camera.position.set(0, 2, 8);

    const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
    this.controls = new OrbitControls(this.camera, this.canvas);
    this.controls.enableDamping = !reducedMotion;
    this.controls.dampingFactor = 0.08;
    this.controls.autoRotateSpeed = 0.8;
    this.controls.maxPolarAngle = Math.PI * 0.56;
    this.controls.addEventListener("start", () => { this.userMoved = true; });

    this.map = null;
    this.points = null;
    this.floor = null;
    this.slice = null;
    this.sliceState = { height: 0.5, color: "#ffffff", min: 0, max: 1 };
    this.userMoved = false;
    this.dirty = true;
    this.width = this.height = 1;
    this.press = null; // pointer that went down: {id, x, y, moved, slice}
    this.pointers = 0;
    this.pointer = { x: 0, y: 0, inside: false, changed: false };
    this.uniforms = {
      uScale: { value: 1 }, uMinSize: { value: 6 },
      uSelected: { value: -1 }, uMark: { value: 0 },
    };
    this.raycaster = new THREE.Raycaster();
    this._v = new THREE.Vector3();
    this._ndc = new THREE.Vector2();

    this._bindPointer();
    this.resizeObserver = new ResizeObserver(() => this._resize());
    this.resizeObserver.observe(container);
    this._resize();

    this._tick = this._tick.bind(this);
    this._onVisibility = () => (document.hidden ? this._stop() : this._start());
    document.addEventListener("visibilitychange", this._onVisibility);
    this.canvas.addEventListener("webglcontextrestored", () => { this.dirty = true; });
    this._onVisibility();
  }

  // --- Data ---------------------------------------------------------------

  /** map: {count, aspect, positions: [x, y, z, ...], known: [bool, ...]} */
  setMap(map) {
    this.clearMap();
    const { count, positions } = map;
    const aspect = map.aspect > 0 ? map.aspect : 1;
    const pos = new Float32Array(count * 3);
    let radius = 0.2, low = Infinity, high = -Infinity;
    for (let i = 0; i < count; i++) {
      const x = positions[i * 3], y = positions[i * 3 + 1], h = positions[i * 3 + 2] * aspect;
      // z-up to y-up. The minus sign makes it a rotation; without it the tree is mirrored.
      pos[i * 3] = x;
      pos[i * 3 + 1] = h;
      pos[i * 3 + 2] = -y;
      radius = Math.max(radius, Math.hypot(x, y));
      low = Math.min(low, h);
      high = Math.max(high, h);
    }
    if (!count) low = high = 0;
    this.map = { count, aspect, pos, known: map.known, radius, low, high };

    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute("position", new THREE.BufferAttribute(pos, 3));
    this.colors = new THREE.BufferAttribute(new Uint8Array(count * 3), 3, true);
    this.colors.setUsage(THREE.DynamicDrawUsage);
    geometry.setAttribute("rgb", this.colors);
    geometry.setAttribute("known",
      new THREE.BufferAttribute(Float32Array.from({ length: count }, (_, i) => (map.known[i] ? 1 : 0)), 1));
    this.points = new THREE.Points(geometry, new THREE.ShaderMaterial({
      uniforms: this.uniforms, vertexShader, fragmentShader,
      transparent: true, depthWrite: false, depthTest: false,
      // Additive, without touching the alpha, so that the page background stays visible
      blending: THREE.CustomBlending, blendSrc: THREE.OneFactor, blendDst: THREE.OneFactor,
      blendSrcAlpha: THREE.ZeroFactor, blendDstAlpha: THREE.OneFactor,
    }));
    this.points.frustumCulled = false;
    this.points.renderOrder = 1;
    this.scene.add(this.points);

    this._buildFloor();
    this._buildSlice();
    this.resetView();
  }

  clearMap() {
    for (const key of ["points", "floor", "slice"]) {
      const object = this[key];
      if (!object) continue;
      this.scene.remove(object);
      object.traverse(o => { o.geometry?.dispose(); o.material?.dispose(); });
      this[key] = null;
    }
    this._endSliceDrag();
    this.map = null;
    this.uniforms.uSelected.value = -1;
    this._hover(null);
    this.dirty = true;
  }

  /** One RGB frame. Frames for another map size are ignored. */
  setFrame(bytes) {
    if (!this.map || bytes.length !== this.map.count * 3) return;
    this.colors.array.set(bytes);
    this.colors.needsUpdate = true;
    this.dirty = true;
  }

  setSelected(index) {
    this.uniforms.uSelected.value = index ?? -1;
    this.dirty = true;
  }

  setShowEstimated(on) {
    this.uniforms.uMark.value = on ? 1 : 0;
    this.dirty = true;
  }

  setAutoRotate(on) {
    this.controls.autoRotate = on;
  }

  /** null hides the slice; otherwise {height, color, min, max} with height 0..1 */
  setSlice(slice) {
    this.sliceVisible = Boolean(slice);
    if (slice) {
      const height = this.press?.slice ? this.sliceState.height : slice.height;
      this.sliceState = { min: 0, max: 1, ...slice, height };
    } else {
      this._endSliceDrag();
    }
    this._placeSlice();
  }

  resetView() {
    if (!this.map) return;
    const { radius, low, high } = this.map;
    const tan = Math.tan(THREE.MathUtils.degToRad(FOV / 2));
    const half = (high - low) / 2;
    const r = radius * 1.2; // the slice ring is a little wider than the tree
    const free = Math.max(0.5, (this.height - TOOLBAR) / this.height);
    const distance = r + 1.12 * Math.max((half + r * 0.2) / (tan * free), r / (tan * this.camera.aspect));
    const middle = (low + high) / 2;
    const elevation = 0.2;
    this.controls.target.set(0, middle, 0);
    this.camera.position.set(0, middle + distance * Math.sin(elevation), distance * Math.cos(elevation));
    this.controls.minDistance = Math.max(0.3, radius * 0.5);
    this.controls.maxDistance = distance * 3;
    this.camera.far = distance * 8;
    this.camera.updateProjectionMatrix();
    this.controls.update();
    this.userMoved = false;
    this.dirty = true;
  }

  dispose() {
    this._stop();
    this.clearMap();
    document.removeEventListener("visibilitychange", this._onVisibility);
    this.resizeObserver.disconnect();
    this.pointerAbort.abort();
    this.controls.dispose();
    this.renderer.dispose();
    this.canvas.remove();
  }

  // --- Scene --------------------------------------------------------------

  _buildFloor() {
    const { radius, low } = this.map;
    const flat = (geometry, color, opacity) => {
      const mesh = new THREE.Mesh(geometry, new THREE.MeshBasicMaterial({
        color, opacity, transparent: true, depthWrite: false, side: THREE.DoubleSide,
      }));
      mesh.rotation.x = -Math.PI / 2;
      return mesh;
    };
    this.floor = new THREE.Group();
    this.floor.add(flat(new THREE.CircleGeometry(radius * 1.25, 96), 0x3f8f5f, 0.07));
    this.floor.add(flat(new THREE.RingGeometry(radius * 1.24, radius * 1.25, 128), 0x5fae80, 0.45));
    this.floor.add(flat(new THREE.RingGeometry(radius * 0.62, radius * 0.625, 96), 0x5fae80, 0.2));
    this.floor.position.y = low - 0.04;
    this.scene.add(this.floor);
  }

  _buildSlice() {
    const r = this.map.radius * 1.12;
    const material = opacity => new THREE.MeshBasicMaterial({
      transparent: true, opacity, depthWrite: false, side: THREE.DoubleSide,
    });
    this.slice = new THREE.Group();
    this.sliceDisc = new THREE.Mesh(new THREE.CircleGeometry(r, 96), material(0.08));
    this.sliceRing = new THREE.Mesh(new THREE.TorusGeometry(r, 0.012, 8, 128), material(0.8));
    // Invisible and thicker, so that the ring is easy to grab
    this.sliceGrip = new THREE.Mesh(new THREE.TorusGeometry(r, 0.09, 6, 48), material(0));
    this.sliceGrip.material.visible = false;
    this.slice.add(this.sliceDisc, this.sliceRing, this.sliceGrip);
    this.slice.rotation.x = -Math.PI / 2;
    this.scene.add(this.slice);
    this._placeSlice();
  }

  _placeSlice() {
    this.dirty = true;
    if (!this.slice) return;
    this.slice.visible = Boolean(this.sliceVisible);
    this.slice.position.y = this.sliceState.height * this.map.aspect;
    // A very dark slice colour would make the ring invisible
    const color = this.sliceDisc.material.color.set(this.sliceState.color);
    if (Math.max(color.r, color.g, color.b) < 0.15) color.set(0x8a9a91);
    this.sliceRing.material.color.copy(color);
  }

  // --- Pointer ------------------------------------------------------------

  _bindPointer() {
    this.pointerAbort = new AbortController();
    const { signal } = this.pointerAbort;
    const track = e => {
      const rect = this.canvas.getBoundingClientRect();
      this.pointer.x = e.clientX - rect.left;
      this.pointer.y = e.clientY - rect.top;
    };

    // Capture phase on the container: runs before OrbitControls, which checks `enabled`
    this.container.addEventListener("pointerdown", e => {
      if (e.target !== this.canvas) return;
      this.pointers++;
      if (this.pointers > 1) { // pinch or two-finger pan is never a click
        if (this.press) this.press.moved = true;
        return;
      }
      if (e.button !== 0) return;
      track(e);
      const slice = this._hitSlice();
      this.press = { id: e.pointerId, x: e.clientX, y: e.clientY, moved: false, slice: null };
      if (slice) {
        this._hover(null);
        const { camera } = this;
        const distance = slice.distance;
        const perPixel = 2 * distance * Math.tan(THREE.MathUtils.degToRad(FOV / 2)) / this.height;
        camera.getWorldDirection(this._v);
        const upright = Math.max(0.3, Math.hypot(this._v.x, this._v.z));
        this.press.slice = {
          start: this.sliceState.height,
          perPixel: perPixel / upright / this.map.aspect,
        };
        this.controls.enabled = false;
        this.canvas.setPointerCapture(e.pointerId);
        this.canvas.style.cursor = "ns-resize";
      }
    }, { capture: true, signal });

    this.canvas.addEventListener("pointermove", e => {
      track(e);
      this.pointer.inside = e.pointerType !== "touch";
      this.pointer.changed = true;
      const { press } = this;
      if (!press || press.id !== e.pointerId) return;
      if (Math.hypot(e.clientX - press.x, e.clientY - press.y) >= CLICK_DISTANCE) press.moved = true;
      if (press.slice) {
        const { min, max } = this.sliceState;
        const raw = press.slice.start - (e.clientY - press.y) * press.slice.perPixel;
        const height = Math.round(Math.min(max, Math.max(min, raw)) * 1000) / 1000;
        if (height !== this.sliceState.height) {
          this.sliceState.height = height;
          this._placeSlice();
          this.callbacks.onSliceDrag?.(height);
        }
      }
    }, { signal });

    const release = e => {
      this.pointers = Math.max(0, this.pointers - 1);
      const { press } = this;
      if (!press || press.id !== e.pointerId) return;
      const click = e.type === "pointerup" && !press.moved && !press.slice;
      this._endSliceDrag();
      this.press = null;
      this.pointer.changed = true;
      if (click && this.map) {
        track(e);
        const hit = this._nearest(e.pointerType === "touch" ? 26 : 14);
        this.callbacks.onPick?.(hit ? hit.index : null);
      }
    };
    this.canvas.addEventListener("pointerup", release, { signal });
    this.canvas.addEventListener("pointercancel", release, { signal });
    this.canvas.addEventListener("pointerleave", () => {
      this.pointer.inside = false;
      this.pointer.changed = true;
    }, { signal });
  }

  _endSliceDrag() {
    if (this.press?.slice) {
      this.press.slice = null;
      this.press.moved = true;
    }
    this.controls.enabled = true;
    this.canvas.style.cursor = "";
  }

  _hitSlice() {
    if (!this.slice?.visible) return null;
    this._ndc.set((this.pointer.x / this.width) * 2 - 1, 1 - (this.pointer.y / this.height) * 2);
    this.slice.updateMatrixWorld();
    this.camera.updateMatrixWorld();
    this.raycaster.setFromCamera(this._ndc, this.camera);
    return this.raycaster.intersectObject(this.sliceGrip)[0] ?? null;
  }

  /** LED closest to the pointer on screen, within `reach` pixels */
  _nearest(reach) {
    if (!this.map) return null;
    const { pos, count, known } = this.map;
    let best = null, bestScore = Infinity;
    for (let i = 0; i < count; i++) {
      const v = this._v.set(pos[i * 3], pos[i * 3 + 1], pos[i * 3 + 2]).project(this.camera);
      if (v.z > 1) continue;
      const x = (v.x + 1) / 2 * this.width, y = (1 - v.y) / 2 * this.height;
      const distance = Math.hypot(x - this.pointer.x, y - this.pointer.y);
      if (distance > reach) continue;
      const score = distance + v.z * 0.5; // the front one wins when they overlap
      if (score < bestScore) {
        bestScore = score;
        best = { index: i, x, y, known: Boolean(known[i]) };
      }
    }
    return best;
  }

  _hover(hit) {
    if (!hit && !this.hovering) return;
    this.hovering = Boolean(hit);
    this.callbacks.onHover?.(hit);
  }

  _updateHover() {
    this.pointer.changed = false;
    if (this.press) {
      if (this.press.moved) this._hover(null);
      return;
    }
    if (!this.pointer.inside) return this._hover(null);
    const onSlice = Boolean(this._hitSlice());
    const hit = onSlice ? null : this._nearest(12);
    this.canvas.style.cursor = onSlice ? "ns-resize" : hit ? "pointer" : "";
    this._hover(hit);
  }

  // --- Loop ---------------------------------------------------------------

  _resize() {
    const width = this.container.clientWidth, height = this.container.clientHeight;
    if (!width || !height) return;
    this.width = width;
    this.height = height;
    const ratio = Math.min(devicePixelRatio || 1, 2);
    this.renderer.setPixelRatio(ratio);
    this.renderer.setSize(width, height);
    this.camera.aspect = width / height;
    this.camera.setViewOffset(width, height, 0, TOOLBAR / 2, width, height);
    this.camera.updateProjectionMatrix();
    this.uniforms.uScale.value = height * ratio / (2 * Math.tan(THREE.MathUtils.degToRad(FOV / 2)));
    this.uniforms.uMinSize.value = 7 * ratio;
    if (this.map && !this.userMoved) this.resetView();
    // Resizing clears the canvas; draw now to avoid a flash
    this.renderer.render(this.scene, this.camera);
  }

  _start() {
    if (this.frame) return;
    this.lastTime = performance.now();
    this.dirty = true;
    this.frame = requestAnimationFrame(this._tick);
  }

  _stop() {
    cancelAnimationFrame(this.frame);
    this.frame = 0;
  }

  _tick(time) {
    this.frame = requestAnimationFrame(this._tick);
    const delta = Math.min(0.1, Math.max(0, (time - this.lastTime) / 1000));
    this.lastTime = time;
    if (this.controls.update(delta)) {
      this.dirty = true;
      this.pointer.changed = true;
    }
    if (this.pointer.changed) this._updateHover();
    if (!this.dirty) return;
    this.dirty = false;
    this.renderer.render(this.scene, this.camera);
  }
}
