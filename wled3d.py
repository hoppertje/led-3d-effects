#!/usr/bin/env python3
"""
wled3d - stream 3D effects to WLED using a MariMapper point cloud.

Reads MariMapper's 3D export (index,x,y,z,xn,yn,zn,error), normalises the
coordinates, computes a colour per LED from f(x, y, z, t) every frame and
sends the frame to WLED over DDP (UDP port 4048). WLED shows the stream in
realtime mode and goes back to its own effects a few seconds after you stop.

Examples
    python wled3d.py --map led_map_3d.csv --host 192.168.1.50
    python wled3d.py --map led_map_3d.csv --host wled-tree.local --effect spiral
    python wled3d.py --map led_map_3d.csv --preview          # no WLED needed
    python wled3d.py --demo-tree 500 --preview               # no scan needed
    python wled3d.py --list

Coordinates after loading:
    z  = height, 0 at the bottom of the tree, 1 at the top
    x,y = horizontal, centred on the tree's axis, scaled so the widest
          point is radius 1
    r, angle = cylindrical coordinates around the trunk
"""

import argparse
import json
import os
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

# The map, effects and DDP output are shared with the Home Assistant add-on
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "addon", "led-3d-effects", "app"))
from led_3d_effects.ddp import DDPSender, to_bytes  # noqa: E402
from led_3d_effects.effects import EFFECTS, default_params, hex_rgb  # noqa: E402
from led_3d_effects.ledmap import LedMap, MapError  # noqa: E402

# Live settings, changed from the web page (see --web)
CONTROLS = {
    "brightness": 0.6,
    "slice_height": 0.5,         # 0 = bottom of the tree, 1 = top
    "slice_width": 0.06,         # thickness of the light line, in tree heights
    "slice_color": "#ffffff",
}


def effect_params(name):
    """Default settings of an effect, with the slice controlled from the web page."""
    p = default_params(name)
    if name == "slice":
        p.update({k: CONTROLS["slice_" + k] for k in ("height", "width", "color")})
    return p


# ---------------------------------------------------------------------------
# Preview (matplotlib, optional)
# ---------------------------------------------------------------------------


def run_preview(m, frame_fn, fps, on_key=None):
    try:
        import matplotlib.pyplot as plt
        from matplotlib.animation import FuncAnimation
    except ImportError:
        sys.exit("Preview needs matplotlib: pip install matplotlib")
    plt.style.use("dark_background")
    # Free the arrow keys from matplotlib's back/forward navigation
    for k in ("keymap.back", "keymap.forward"):
        plt.rcParams[k] = [x for x in plt.rcParams[k] if x not in ("left", "right")]
    fig = plt.figure(figsize=(6, 8))
    ax = fig.add_subplot(projection="3d")
    ax.set_box_aspect((1, 1, 1.6))
    ax.set_axis_off()
    sc = ax.scatter(m.x, m.y, m.z, s=18, depthshade=False)
    start = time.time()

    def update(_):
        rgb, label = frame_fn(time.time() - start)
        sc.set_color(np.clip(rgb, 0, 1))
        ax.set_title(label, color="white")
        ax.view_init(elev=10, azim=(time.time() - start) * 8)
        return (sc,)

    if on_key:
        fig.canvas.mpl_connect("key_press_event",
                               lambda e: on_key(e.key, time.time() - start))
        fig.text(0.5, 0.02, "left/right or 1-9: change effect   space: hold/cycle",
                 ha="center", color="gray", fontsize=8)
    _anim = FuncAnimation(fig, update, interval=1000 / fps, cache_frame_data=False)
    plt.show()


# ---------------------------------------------------------------------------
# Terminal keys (for switching effects while streaming without preview)
# ---------------------------------------------------------------------------


class TerminalKeys:
    """Non-blocking key reader. read() returns 'left', 'right', ' ', a digit,
    or None. Arrow keys and n/p both work."""

    def __enter__(self):
        self.win = sys.platform == "win32"
        self.old = None
        if not self.win and sys.stdin.isatty():
            import termios
            import tty
            self.old = termios.tcgetattr(sys.stdin)
            tty.setcbreak(sys.stdin.fileno())
        return self

    def __exit__(self, *_):
        if self.old is not None:
            import termios
            termios.tcsetattr(sys.stdin, termios.TCSADRAIN, self.old)

    def read(self):
        if self.win:
            import msvcrt
            if not msvcrt.kbhit():
                return None
            c = msvcrt.getwch()
            if c in ("\x00", "\xe0"):  # arrow keys come as two characters
                return {"M": "right", "K": "left"}.get(msvcrt.getwch())
        else:
            import select
            if not sys.stdin.isatty() or not select.select([sys.stdin], [], [], 0)[0]:
                return None
            c = sys.stdin.read(1)
            if c == "\x1b":
                if sys.stdin.read(1) == "[":
                    return {"C": "right", "D": "left"}.get(sys.stdin.read(1))
                return None
        return {"n": "right", "p": "left"}.get(c.lower(), c)


# ---------------------------------------------------------------------------
# Web control page (--web PORT)
# ---------------------------------------------------------------------------


def start_web(port, get_state, apply):
    """Serve control.html and a tiny JSON API on all network interfaces."""
    page = os.path.join(os.path.dirname(os.path.abspath(__file__)), "control.html")

    class Handler(BaseHTTPRequestHandler):
        def _send(self, body, ctype, code=200):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                with open(page, "rb") as f:
                    self._send(f.read(), "text/html; charset=utf-8")
            elif self.path == "/state":
                self._send(json.dumps(get_state()).encode(), "application/json")
            else:
                self._send(b"not found", "text/plain", 404)

        def do_POST(self):
            if self.path != "/set":
                return self._send(b"not found", "text/plain", 404)
            try:
                n = int(self.headers.get("Content-Length", 0))
                apply(json.loads(self.rfile.read(n) or b"{}"))
            except (ValueError, KeyError) as e:
                return self._send(str(e).encode(), "text/plain", 400)
            self._send(json.dumps(get_state()).encode(), "application/json")

        def log_message(self, *_):
            pass  # keep the terminal quiet

    srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        ip = socket.gethostbyname(socket.gethostname())
    except OSError:
        ip = "<this-pc-ip>"
    print(f"Control page: http://localhost:{port}  (phone on same wifi: http://{ip}:{port})")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    src = p.add_mutually_exclusive_group()
    src.add_argument("--map", help="MariMapper 3D CSV (index,x,y,z,...)")
    src.add_argument("--demo-tree", type=int, metavar="N",
                     help="use a fake spiral tree with N LEDs instead of a scan")
    p.add_argument("--host", help="WLED IP address or hostname")
    p.add_argument("--port", type=int, default=4048)
    p.add_argument("--preview", action="store_true", help="show a 3D preview window")
    p.add_argument("--effect", default="all",
                   help="effect name, comma-separated list, or 'all' (default)")
    p.add_argument("--duration", type=float, default=30,
                   help="seconds per effect when cycling (default 30)")
    p.add_argument("--fps", type=float, default=40)
    p.add_argument("--brightness", type=float, default=0.6, help="0..1 (default 0.6)")
    p.add_argument("--gamma", type=float, default=2.2,
                   help="gamma correction; use 1 if WLED already applies it")
    p.add_argument("--led-count", type=int,
                   help="total LEDs on the string (default: highest index in map + 1)")
    p.add_argument("--up", choices=["auto", "x", "y", "z"], default="auto",
                   help="which axis in the map points up (default: longest axis)")
    p.add_argument("--flip", action="store_true", help="tree is upside down: flip vertical")
    p.add_argument("--web", type=int, metavar="PORT", default=0,
                   help="serve a control page on this port (e.g. 8080); 0 = off")
    p.add_argument("--list", action="store_true", help="list effects and exit")
    a = p.parse_args()

    if a.list:
        for name, e in EFFECTS.items():
            print(f"  {name:14s} {e.description}")
        return

    if a.map:
        try:
            m = LedMap.from_marimapper(a.map, a.led_count, a.up, a.flip)
        except (OSError, MapError) as e:
            sys.exit(f"{a.map}: {e}")
        print(f"Vertical axis: {m.up}")
        missing = m.count - int(m.known.sum())
        print(f"Loaded {m.count} LEDs ({missing} not found by MariMapper, interpolated)")
    elif a.demo_tree:
        m = LedMap.demo_tree(a.demo_tree)
    else:
        p.error("give --map or --demo-tree")

    if not a.host and not a.preview:
        p.error("give --host to stream to WLED, and/or --preview")

    # 'all' cycles every effect except slice, which is meant to be set by hand
    names = ([n for n in EFFECTS if n != "slice"] if a.effect == "all"
             else a.effect.split(","))
    for n in names:
        if n not in EFFECTS:
            p.error(f"unknown effect '{n}'. Try --list")
    states = {n: {} for n in EFFECTS}
    CONTROLS["brightness"] = a.brightness

    # Which effect is showing: starts at sel["i"] at time sel["t0"], then cycles
    # every --duration seconds unless held. Keys in the preview change it.
    sel = {"i": 0, "t0": 0.0, "hold": False}

    def current_index(t):
        if sel["hold"]:
            return sel["i"]
        return (sel["i"] + int((t - sel["t0"]) // a.duration)) % len(names)

    # Requests from the web page, applied on the next frame (frame knows t)
    pending = {}
    lock = threading.Lock()

    def apply_pending(t):
        with lock:
            req = dict(pending)
            pending.clear()
        if "effect" in req:
            if req["effect"] not in names:
                names.append(req["effect"])
            sel["i"], sel["t0"], sel["hold"] = names.index(req["effect"]), t, True
        if "hold" in req and req["hold"] != sel["hold"]:
            sel["i"], sel["t0"], sel["hold"] = current_index(t), t, req["hold"]
        status["effect"] = names[current_index(t)]
        status["hold"] = sel["hold"]

    status = {"effect": names[0], "hold": False}

    def web_apply(req):
        for k in ("slice_height", "slice_width", "brightness"):
            if k in req:
                CONTROLS[k] = min(max(float(req[k]), 0.0), 1.0)
        if "slice_color" in req:
            hex_rgb(req["slice_color"])  # raises ValueError if malformed
            CONTROLS["slice_color"] = req["slice_color"]
        if "effect" in req and req["effect"] not in EFFECTS:
            raise KeyError(f"unknown effect {req['effect']}")
        with lock:
            pending.update({k: req[k] for k in ("effect", "hold") if k in req})
        # Show the change straight away; the next frame makes it real
        if "effect" in req:
            status["effect"], status["hold"] = req["effect"], True
        if "hold" in req:
            status["hold"] = req["hold"]

    def web_state():
        return {"effects": [[n, e.description] for n, e in EFFECTS.items()],
                "effect": status["effect"], "hold": status["hold"],
                "duration": a.duration, **CONTROLS}

    def frame(t):
        apply_pending(t)
        n = names[current_index(t)]
        return EFFECTS[n].fn(m, t, states[n], effect_params(n)), n

    def on_key(key, t):
        i = current_index(t)
        if key == "right":
            i += 1
        elif key == "left":
            i -= 1
        elif key == " ":
            sel["hold"] = not sel["hold"]
        elif key and key.isdigit() and 1 <= int(key) <= len(names):
            i = int(key) - 1
        else:
            return
        sel["i"], sel["t0"] = i % len(names), t

    sender = DDPSender(a.host, a.port) if a.host else None
    if a.web:
        start_web(a.web, web_state, web_apply)

    if a.preview:
        if sender:
            # Stream to WLED alongside the preview window
            orig = frame

            def frame(t):  # noqa: F811
                rgb, n = orig(t)
                sender.send(to_bytes(rgb, CONTROLS["brightness"], a.gamma))
                return rgb, n
        run_preview(m, frame, a.fps, on_key)
        return

    print(f"Streaming to {a.host}:{a.port} at {a.fps:g} fps - Ctrl+C to stop")
    if len(names) > 1:
        print("Keys: left/right or n/p change effect, 1-9 pick one, space hold/cycle")
    start = time.perf_counter()
    nxt = start
    current = None
    try:
        with TerminalKeys() as keys:
            while True:
                t = time.perf_counter() - start
                key = keys.read()
                if key:
                    was_held = sel["hold"]
                    on_key(key, t)
                    if sel["hold"] != was_held:
                        print("  (holding)" if sel["hold"] else "  (cycling)")
                rgb, n = frame(t)
                if n != current:
                    print(f"  -> {n}")
                    current = n
                sender.send(to_bytes(rgb, CONTROLS["brightness"], a.gamma))
                nxt += 1 / a.fps
                time.sleep(max(0, nxt - time.perf_counter()))
    except KeyboardInterrupt:
        print("\nStopped. WLED returns to its own effect in a few seconds.")


if __name__ == "__main__":
    main()
