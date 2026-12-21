"""Docker smoke test: build the add-on image, upload a map, restart, check it is kept.

Usage: python tools/smoke_test.py [--build] [--image led-3d-effects:smoke] [--port 18099]
Needs only Docker and the Python standard library.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "sample_tree.csv"


def docker(*args: str, check: bool = True, timeout: float = 60) -> str:
    result = subprocess.run(
        ["docker", *args],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
    )
    if check and result.returncode:
        raise RuntimeError(f"docker {args[0]} failed: {result.stderr.strip()}")
    return result.stdout + result.stderr


def request(url: str, method: str = "GET", body: bytes | None = None) -> bytes:
    req = urllib.request.Request(url, data=body, method=method)
    with urllib.request.urlopen(req, timeout=5) as response:
        data: bytes = response.read()
        return data


def wait_for_state(url: str, seconds: float) -> dict[str, Any]:
    deadline = time.monotonic() + seconds
    while True:
        try:
            state: dict[str, Any] = json.loads(request(f"{url}/api/state"))
            return state
        except (OSError, ValueError) as err:
            if time.monotonic() > deadline:
                raise RuntimeError(f"No answer after {seconds:.0f} s: {err}") from err
            time.sleep(0.5)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)
    print(f"ok: {message}", flush=True)


def run(image: str, port: int) -> None:
    name, url = f"led-3d-effects-smoke-{port}", f"http://127.0.0.1:{port}"
    volume = f"{name}-data"
    docker("rm", "-f", name, check=False)
    docker("volume", "rm", volume, check=False)
    try:
        docker(
            *("run", "-d", "--name", name, "-p", f"127.0.0.1:{port}:8099"),
            *("-v", f"{volume}:/data", "-e", "L3D_ALLOW_ANY_CLIENT=1", image),
        )
        require(wait_for_state(url, 40)["map"] is None, "starts without a map")
        require(b"three" in request(f"{url}/"), "page is served")
        for asset in ("app.js", "viewer.js", "style.css", "vendor/three.module.js"):
            require(len(request(f"{url}/{asset}")) > 100, f"{asset} is served")
        state = json.loads(request(f"{url}/api/map?name=tree.csv", "POST", SAMPLE.read_bytes()))
        count = state["map"]["count"]
        require(count == 500, "map with 500 LEDs uploaded")
        docker("restart", "-t", "10", name)
        require(wait_for_state(url, 40)["map"]["count"] == count, "map is kept after a restart")
        docker("stop", "-t", "10", name)
        code = docker("inspect", "--format", "{{.State.ExitCode}}", name).strip()
        require(code == "0", f"clean stop (exit code {code})")
    finally:
        print("---- container log ----\n" + docker("logs", name, check=False), flush=True)
        docker("rm", "-f", name, check=False)
        docker("volume", "rm", volume, check=False)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="led-3d-effects:smoke")
    parser.add_argument("--build", action="store_true", help="build the image first")
    parser.add_argument("--port", type=int, default=18099)
    args = parser.parse_args()
    try:
        if args.build:
            context = ROOT / "addon" / "led-3d-effects"
            subprocess.run(["docker", "build", "-t", args.image, str(context)], check=True)
        run(args.image, args.port)
    except (RuntimeError, OSError, subprocess.SubprocessError, urllib.error.URLError) as err:
        print(f"Smoke test failed: {err}", file=sys.stderr)
        return 1
    print("Smoke test passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
