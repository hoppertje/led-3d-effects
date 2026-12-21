"""Music: receives the sound analysis that another WLED shares through UDP Sound Sync.

A WLED with a microphone and the AudioReactive usermod in send mode sends about 43 packets per
second to a multicast group: volume, beat, and 16 frequency bands from bass to treble.
"""

import logging
import math
import os
import socket
import struct
import threading
import time
from dataclasses import dataclass, field

import numpy as np

from .ledmap import FloatArray

log = logging.getLogger(__name__)

GROUP = "239.0.0.1"
PORT = 11988
BANDS = 16
# header, gap, raw volume, smoothed volume, peak, gap, bands, gap, magnitude, main frequency
_PACKET = struct.Struct("<6s2xffBx16s2xff")
_HEADER = b"00002\0"
SOURCE_TIMEOUT = 3.0  # then another sender may take over
RETRY_SECONDS = 10.0
BEAT_GAP = 0.35  # shortest time between beats, so that music doesn't make the tree strobe
FAST_BEAT_GAP = 0.1  # the same, with fast flashes allowed
START_SECONDS = 1.0  # sound needed to count as music: longer than a slammed door
SOUND_SECONDS = 5.0  # how long after the last sound the tree still counts as playing music


@dataclass(frozen=True)
class Packet:
    volume: float  # 0..1
    peak: bool
    bands: FloatArray  # 16 values 0..1


def parse(data: bytes) -> Packet | None:
    if len(data) != _PACKET.size or data[:6] != _HEADER:
        return None
    _, _, volume, peak, bands, _, _ = _PACKET.unpack(data)
    if not math.isfinite(volume):
        return None
    levels = np.frombuffer(bands, np.uint8).astype(np.float64) / 255
    return Packet(min(max(volume / 255, 0.0), 1.0), peak > 0, levels)


class Receiver:
    """Keeps the newest packet. Runs in its own thread."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._packet: Packet | None = None
        self._peak = False  # a peak that take() hasn't returned yet
        self._source: str | None = None
        self._at = -math.inf
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="audio", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=1)

    def feed(self, data: bytes, source: str) -> None:
        packet = parse(data)
        if packet is None:
            return
        now = time.monotonic()
        with self._lock:
            if source != self._source and now - self._at < SOURCE_TIMEOUT:
                return  # two senders at once would make the tree jitter
            self._source, self._at, self._packet = source, now, packet
            self._peak |= packet.peak

    def source(self) -> str | None:
        with self._lock:
            return self._source if time.monotonic() - self._at < SOURCE_TIMEOUT else None

    def take(self) -> Packet | None:
        """The newest packet, with every peak since the last call. None if nothing arrives."""
        with self._lock:
            peak, self._peak = self._peak, False
            if self._packet is None or time.monotonic() - self._at > 0.5:
                return None
            return Packet(self._packet.volume, peak, self._packet.bands)

    def _run(self) -> None:
        port = int(os.environ.get("L3D_AUDIO_PORT") or PORT)
        failed = False
        while not self._stop.is_set():
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    sock.bind(("", port))
                    member = socket.inet_aton(GROUP) + socket.inet_aton("0.0.0.0")
                    sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, member)
                    sock.settimeout(0.5)
                    while not self._stop.is_set():
                        try:
                            data, address = sock.recvfrom(256)
                        except TimeoutError:
                            continue
                        self.feed(data, address[0])
            except OSError as err:
                if not failed:
                    log.warning("Cannot listen for music from WLED: %s", err)
                failed = True
                self._stop.wait(RETRY_SECONDS)


@dataclass
class Sound:
    """The music as the effects see it: smoothed, all values 0..1. Used by the render thread."""

    level: float = 0.0
    bass: float = 0.0
    bands: FloatArray = field(default_factory=lambda: np.zeros(BANDS))
    beat: float = 0.0  # 1 at a beat, then fading
    beats: int = 0
    playing: float = 0.0  # fades to 1 while there is sound, and back to 0 after some silence
    _since_beat: float = 10.0
    _silence: float = SOUND_SECONDS
    _heard: float = 0.0  # grows with sound, and shrinks slowly in the gaps between beats
    _music: bool = False

    def update(
        self, packet: Packet | None, sensitivity: float, dt: float, fast: bool = False
    ) -> None:
        def follow(old: FloatArray, new: FloatArray) -> FloatArray:
            rate = np.where(
                new > old, *((60.0, 14.0) if fast else (18.0, 3.0))
            )  # up fast, down slowly
            out: FloatArray = old + (new - old) * (1 - np.exp(-rate * dt))
            return out

        volume, bands = 0.0, np.zeros(BANDS)
        if packet:
            volume = min(packet.volume * sensitivity, 1.0)
            bands = np.clip(packet.bands * sensitivity, 0, 1)
        self.level = float(follow(np.array(self.level), np.array(volume)))
        self.bands = follow(self.bands, bands)
        self.bass = float(self.bands[:4].max())

        self._since_beat += dt
        self.beat *= math.exp((-12 if fast else -4) * dt)
        if (
            packet
            and packet.peak
            and volume > 0.05
            and self._since_beat >= (FAST_BEAT_GAP if fast else BEAT_GAP)
        ):
            self.beat, self._since_beat, self.beats = 1.0, 0.0, self.beats + 1

        heard = max(volume, float(bands.max())) > 0.05
        self._silence = 0.0 if heard else self._silence + dt
        self._heard = min(max(self._heard + (dt if heard else -dt / 3), 0.0), START_SECONDS)
        if self._silence >= SOUND_SECONDS:
            self._music = False
        elif self._heard >= START_SECONDS:
            self._music = True
        target = 1.0 if self._music else 0.0
        self.playing += float(np.clip(target - self.playing, -dt, dt))
