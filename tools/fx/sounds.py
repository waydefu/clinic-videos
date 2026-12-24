#!/usr/bin/env python3
"""Sound effects made from numbers, so that nobody's licence is needed. Run with the Python of tools/fx/setup.py.

  sounds.py OUT_DIR [name ...]        without names: all of them; an unknown name prints the list

A real sound from the footage (a door, steps, water) is nearly always better than a made one. Do not use these for the client's
closing sound: take the music of the client's own films.
"""
import sys
import wave
import zlib
from pathlib import Path

import numpy as np

RATE = 48000


class Bench:
    """What the sounds are built with. Every sound has its own random numbers: it is the same each time, whatever else is made."""

    def __init__(self, name: str) -> None:
        self.random = np.random.default_rng(zlib.crc32(name.encode()))

    def noise(self, n: int, low: float, high: float, tilt: float = 0) -> np.ndarray:
        f = np.fft.rfftfreq(n, 1 / RATE)
        band = np.maximum(f, 20) ** tilt / (1 + (low / np.maximum(f, 1)) ** 6) / (1 + (f / high) ** 6)
        y = np.fft.irfft(np.fft.rfft(self.random.normal(0, 1, n)) * band, n)
        return y / np.abs(y).max()

    def moving(self, n: int, start: float, end: float, width: float = .5, shape: float = 1.5) -> np.ndarray:
        """Noise whose pitch travels from `start` to `end`."""
        y, w = np.zeros(n), 2048
        window, f, x = np.hanning(w), np.fft.rfftfreq(w, 1 / RATE), self.random.normal(0, 1, n + w)
        for i in range(0, n - w, w // 4):
            centre = start * (end / start) ** ((i / n) ** shape)
            band = np.exp(-(np.log(np.maximum(f, 1) / centre) / width) ** 2)
            y[i:i + w] += window * np.fft.irfft(np.fft.rfft(x[i:i + w] * window) * band, w)
        return y / np.abs(y).max()

    def room(self, y: np.ndarray, sec: float = .9, wet: float = .2) -> np.ndarray:
        """Stereo, with the echo of a room."""
        n = int(sec * RATE)
        echo = self.random.normal(0, 1, (2, n)) * np.exp(-np.arange(n) / RATE / (sec / 5))
        size = 1 << (len(y) + n - 1).bit_length()
        got = np.stack([np.fft.irfft(np.fft.rfft(y, size) * np.fft.rfft(e, size), size)[:len(y) + n] for e in echo])
        return np.pad(y, (0, n)) * (1 - wet) + got / np.abs(got).max() * wet * np.abs(y).max()


def time(sec: float) -> np.ndarray:
    return np.arange(int(sec * RATE)) / RATE


def hit(t: np.ndarray, rise: float, fall: float) -> np.ndarray:
    return np.where(t < 0, 0, np.minimum(1, np.maximum(t, 0) / rise) * np.exp(-np.maximum(0, t - rise) / fall))


def tone(t: np.ndarray, hz: float) -> np.ndarray:
    return np.sin(2 * np.pi * hz * t)


def breath(b: Bench, sec: float, start: float, end: float, shape: float) -> np.ndarray:
    t = time(sec)
    return b.moving(len(t), start, end, .75) * np.sin(np.pi * (t / sec) ** shape) ** 1.4


def drop(t: np.ndarray, hz: float, more: float, speed: float) -> np.ndarray:
    """A low tone that falls to `hz`."""
    return np.sin(2 * np.pi * (hz * t + more * (1 - np.exp(-np.maximum(t, 0) * speed))))


def whoosh(b):  # something passes; let its middle fall on the cut
    t = time(.42)
    return b.moving(len(t), 350, 3200, .55) * np.sin(np.pi * t / .42) ** 2.2


def whoosh_long(b):
    t = time(.9)
    return b.moving(len(t), 160, 2600, .6) * np.sin(np.pi * (t / .9) ** 1.6) ** 2


def pop(b):  # a card, a word appears
    t = time(.16)
    return np.sin(2 * np.pi * (420 * t + 1500 * t * t)) * hit(t, .004, .035)


def thump(b):  # something lands
    t = time(.5)
    return b.room(drop(t, 52, 4.2, 34) * hit(t, .002, .10) + .35 * b.noise(len(t), 300, 2600) * hit(t, .001, .018), .5, .12)


def boom(b):  # deep, for one single moment
    t = time(2.4)
    return b.room(drop(t, 38, 5, 9) * hit(t, .008, .55), 1.6, .25)


def riser(b):  # leads up to a moment, 1.6 s long
    t = time(1.6)
    return b.moving(len(t), 180, 5200, .5, 1.2) * (t / 1.6) ** 2.4


def paper(b):
    t = time(.36)
    return b.noise(len(t), 1800, 9000) * (hit(t, .02, .05) + .7 * hit(t - .13, .01, .04))


def tick(b):
    t = time(.05)
    return tone(t, 2100) * hit(t, .001, .006) + .3 * b.noise(len(t), 3000, 9000) * hit(t, .001, .004)


def clock(b):  # six ticks in 2.15 s
    t = time(2.2)
    y = np.zeros(len(t))
    for i in range(6):
        u, hz = t - i * .358, 1150 if i % 2 else 1500
        y += (tone(u, hz) + .5 * tone(u, 2.7 * hz)) * hit(u, .001, .012) + .25 * tone(u, 190) * hit(u, .001, .03)
    return b.room(y, .35, .10)


def bleep(b):  # over a word that is left out
    t = time(.86)
    return tone(t, 1000) * np.minimum(1, np.minimum(t, .86 - t) / .006)


def step(b):
    t = time(.3)
    return b.room(b.noise(len(t), 90, 900, -.4) * hit(t, .003, .035) + .4 * b.noise(len(t), 1200, 5000) * hit(t, .002, .012), .4, .15)


def heart(b):  # one beat
    t = time(1.0)
    return b.room(drop(t, 46, 1.6, 40) * hit(t, .008, .055) + .62 * drop(t - .27, 58, 1.6, 40) * hit(t - .27, .008, .055), .5, .10)


def breath_in(b):
    return b.room(breath(b, 1.5, 700, 2100, 1.25), .5, .10)


def breath_out(b):
    return b.room(breath(b, 1.7, 1500, 520, .75), .5, .10)


def breath_blocked(b):  # air that does not get through
    return b.room(breath(b, 1.5, 380, 620, 1.1) * (.55 + .45 * tone(time(1.5), 11) ** 2), .4, .08)


def air(b):  # 12 s of moving air
    t = time(12)
    wind = b.noise(len(t), 500, 5200, -.6) * (.45 + .3 * tone(t, 1 / 6.1) + .25 * np.sin(2 * np.pi * t / 3.7 + 1))
    low = b.noise(len(t), 60, 420, -.8)
    return np.stack([wind + .5 * low, np.roll(wind, 900) * .9 + .5 * np.roll(low, 4000)]) * np.minimum(1, np.minimum(t, 12 - t))


SOUNDS = {whoosh: .5, whoosh_long: .5, pop: .35, thump: .8, boom: .75, riser: .35, paper: .28, tick: .22, clock: .30, bleep: .30, step: .45,
          heart: .8, breath_in: .34, breath_out: .30, breath_blocked: .34, air: .16}  # with the peak of the file


def save(path: Path, y: np.ndarray, peak: float) -> None:
    y = np.array(np.broadcast_to(y, (2, y.shape[-1])))
    y *= peak / np.abs(y).max()
    n = min(240, y.shape[1] // 4)
    y[:, -n:] *= np.linspace(1, 0, n)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((y.T * 32767).astype("<i2").tobytes())


def main(argv: list[str]) -> int:
    known = {f.__name__: (f, peak) for f, peak in SOUNDS.items()}
    if not argv or argv[0].startswith("-") or set(argv[1:]) - set(known):
        print(__doc__ + "\nnames: " + " ".join(known), file=sys.stderr)
        return 2
    folder = Path(argv[0])
    folder.mkdir(parents=True, exist_ok=True)
    wanted = argv[1:] or [name for name in known if not (folder / f"{name}.wav").exists()]  # what is there may be a recording
    for name in wanted:
        make, peak = known[name]
        save(folder / f"{name}.wav", make(Bench(name)), peak)
    print(f"{len(wanted)} sounds made in {folder}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
