"""The drawing kit for effect films: cut-outs, text behind the person, a camera that moves in depth.

A scene is a plain function `scene(t, f) -> picture` (float32 BGR, 0..1); every frame depends on its time only, so frames
can be drawn in any order and by several processes. `render` writes them as a working file that a timeline can use as a cover.
Ready looks are in looks.py, a whole film as a list of pieces in film.py; example.py shows all of it at work.
Needs numpy, opencv and pillow: run it with the Python that `tools/fx/setup.py` prepares.
"""
from __future__ import annotations

import functools
import json
import math
import os
import shutil
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")  # a frame that is not prepared yet is an exception here, not a warning on the screen
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.append(str(Path(__file__).resolve().parents[1]))
from reel import FPS, H, W, WORK_MARK

cv2.setNumThreads(1)  # the processes already share the machine


# ---------------------------------------------------------------- time

def clamp(x: float, a: float = 0.0, b: float = 1.0) -> float:
    return a if x < a else b if x > b else x


def ramp(t: float, a: float, b: float) -> float:
    """0 before a, 1 after b, straight in between."""
    return clamp((t - a) / (b - a)) if b > a else float(t >= b)


def smooth(x: float) -> float:
    x = clamp(x)
    return x * x * x * (x * (6 * x - 15) + 10)


def out(x: float, p: float = 3) -> float:
    """Fast start, soft stop."""
    return 1 - (1 - clamp(x)) ** p


def into(x: float, p: float = 3) -> float:
    return clamp(x) ** p


def pop(x: float, over: float = 1.7) -> float:
    """Grows past its size and settles."""
    x = clamp(x) - 1
    return 1 + (over + 1) * x ** 3 + over * x * x


def spring(t: float, freq: float = 3.0, damp: float = 7.0) -> float:
    """A knock that dies away: starts at 1, swings around 0."""
    return math.exp(-damp * t) * math.cos(2 * math.pi * freq * t) if t >= 0 else 0.0


def mix(a, b, x: float):
    return a + (b - a) * x


# ---------------------------------------------------------------- pictures

def bgr(color: str) -> np.ndarray:
    c = color.lstrip("#")
    return np.array([int(c[i:i + 2], 16) / 255 for i in (4, 2, 0)], np.float32)


def flat(color: str, w: int = W, h: int = H) -> np.ndarray:
    return np.full((h, w, 3), bgr(color), np.float32)


def gradient(stops: list[tuple[float, str]], angle: float = 90, w: int = W, h: int = H) -> np.ndarray:
    a = math.radians(angle)
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    d = (x / w - .5) * math.cos(a) + (y / h - .5) * math.sin(a) + .5
    at = [s[0] for s in stops]
    cols = np.stack([bgr(s[1]) for s in stops])
    return np.stack([np.interp(d, at, cols[:, k]) for k in range(3)], -1).astype(np.float32)


@functools.lru_cache(64)
def picture(path: str) -> np.ndarray:
    """A file as premultiplied BGRA, float32."""
    p = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if p is not None and p.shape[2:] != (4,):  # a photo: only this way of reading turns it when it was taken upright
        p = cv2.imread(str(path), cv2.IMREAD_COLOR | cv2.IMREAD_ANYDEPTH)
    if p is None:
        raise FileNotFoundError(path)
    p = p.astype(np.float32) / (65535 if p.dtype == np.uint16 else 255)
    if p.shape[2] == 3:
        return np.dstack([p, np.ones(p.shape[:2], np.float32)])
    p[..., :3] *= p[..., 3:]
    return p


class Footage:
    """Prepared frames of one take: NNNNNN.jpg and a_NNNNNN.png (who is the person), numbered by the take's own frame."""

    def __init__(self, folder: str | Path, gains: tuple[tuple[int, int, tuple[float, float, float]], ...] = ()):
        """gains: (first frame, last frame, (blue, green, red)): a phone changes its white balance during a long take. Measure the
        same piece of wall in every shot, and multiply until they agree."""
        self.dir, self.gains = Path(folder), gains
        self.frame = functools.lru_cache(8)(self._frame)
        self.alpha = functools.lru_cache(8)(self._alpha)
        self.plate = functools.lru_cache(4)(self._plate)

    def _frame(self, n: int) -> np.ndarray:
        p = cv2.imread(str(self.dir / f"{n:06d}.jpg"))
        if p is None:
            raise FileNotFoundError(f"{self.dir.name}: frame {n} ({n / FPS:.2f}s) is not prepared")
        p = p.astype(np.float32) / 255
        for a, b, g in self.gains:
            if a <= n <= b:
                p = p * (1 + (np.float32(g) - 1) * (1 - p.max(2, keepdims=True) ** 8))  # white stays white
        return p

    def _alpha(self, n: int) -> np.ndarray:
        a = cv2.imread(str(self.dir / f"a_{n:06d}.png"), 0)
        if a is None:
            raise FileNotFoundError(f"{self.dir.name}: matte {n} ({n / FPS:.2f}s) is not prepared")
        a = a.astype(np.float32) / 255
        return np.clip((a - .06) / .88, 0, 1)

    def _plate(self, n: int) -> np.ndarray:
        """The room without the person: colours around flow into the hole, coarse to fine."""
        return fill(self.frame(n), 1 - cv2.dilate(self.alpha(n), np.ones((25, 25), np.uint8)))

    def cut(self, n: int) -> np.ndarray:
        """The person alone, premultiplied BGRA."""
        a = self.alpha(n)[..., None]
        return np.dstack([self.frame(n) * a, a])


def fill(img: np.ndarray, known: np.ndarray) -> np.ndarray:
    levels, a, b = [], img * known[..., None], known.copy()
    while min(b.shape) > 8:
        levels.append((a, b))
        a, b = cv2.pyrDown(a), cv2.pyrDown(b)
    got = a / np.maximum(b[..., None], 1e-4)
    for a, b in reversed(levels):
        got = cv2.resize(got, (b.shape[1], b.shape[0]), interpolation=cv2.INTER_LINEAR)
        k = np.clip(b, 0, 1)[..., None]
        got = a + got * (1 - k) if k.max() > 0 else got
    return got


def view(img: np.ndarray, zoom: float = 1, x: float = 0, y: float = 0, rot: float = 0, size: tuple[int, int] = (W, H),
         dx: float = 0, dy: float = 0) -> np.ndarray:
    """Look at a picture closer: x, y move the camera, in pixels of the picture; dx, dy then move the picture, in pixels of the
    film. A photo is mirrored at its edges, never empty; a cut-out (4 channels) has nothing beside it."""
    h, w = img.shape[:2]
    k = max(size[0] / w, size[1] / h) * zoom
    m = cv2.getRotationMatrix2D((w / 2 + x, h / 2 + y), rot, k)
    m[0, 2] += size[0] / 2 - (w / 2 + x) + dx
    m[1, 2] += size[1] / 2 - (h / 2 + y) + dy
    layer = img.ndim == 3 and img.shape[2] == 4  # cubic would swing below 0 at the edge of a layer
    return cv2.warpAffine(img, m, size, flags=cv2.INTER_AREA if k < .8 else cv2.INTER_LINEAR if layer else cv2.INTER_CUBIC,
                          borderMode=cv2.BORDER_CONSTANT if layer else cv2.BORDER_REFLECT_101)


def over(canvas: np.ndarray, layer: np.ndarray, alpha: float = 1) -> np.ndarray:
    """A premultiplied layer on a canvas of the same size (changed in place). The canvas may be a layer itself: a card, a sprite."""
    _tell(canvas, layer, alpha)
    canvas *= 1 - layer[..., 3:] * alpha
    canvas += layer[..., :canvas.shape[2]] * alpha
    return canvas


SHOWN: set[str] = set()  # what the last frame wrote; `written` collects it


class Card(np.ndarray):
    """A sprite that knows which words are on it."""
    words: tuple[str, ...] = ()


def card(s: np.ndarray, *words: str) -> Card:
    """Cards are made once and drawn often: the words go with them, so that every frame that shows the card tells them."""
    c = s.view(Card)
    c.words = tuple(w.replace("*", "") for w in words)
    return c


def _tell(canvas: np.ndarray, s: np.ndarray, alpha: float, scale: float = 1) -> None:
    if alpha > .5 and scale > .5 and canvas.shape[2] == 3:  # a canvas with 4 channels is a card in the making, not the film
        SHOWN.update(getattr(s, "words", ()))


def put(canvas: np.ndarray, s: np.ndarray, x: float, y: float, scale: float = 1, rot: float = 0, alpha: float = 1,
        sx: float = 1, sy: float = 1, smear: tuple[float, float] = (0, 0)) -> np.ndarray:
    """A sprite with its middle at x, y. `smear`: how far it travels during the frame, drawn as motion blur."""
    if alpha <= .003 or scale <= .003:
        return canvas
    _tell(canvas, s, alpha, scale)
    s = np.asarray(s)
    while scale < .5 and min(s.shape[:2]) > 16:
        s, scale = cv2.resize(s, None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA), scale * 2
    h, w = s.shape[:2]
    a = math.radians(rot)
    m = np.array([[math.cos(a) * scale * sx, -math.sin(a) * scale * sy], [math.sin(a) * scale * sx, math.cos(a) * scale * sy]])
    hw = abs(m[0, 0]) * w / 2 + abs(m[0, 1]) * h / 2 + abs(smear[0]) / 2 + 2
    hh = abs(m[1, 0]) * w / 2 + abs(m[1, 1]) * h / 2 + abs(smear[1]) / 2 + 2
    x0, y0, x1, y1 = max(0, int(x - hw)), max(0, int(y - hh)), min(canvas.shape[1], int(x + hw) + 1), min(canvas.shape[0], int(y + hh) + 1)
    if x0 >= x1 or y0 >= y1:
        return canvas
    n = min(13, max(1, int(max(abs(smear[0]), abs(smear[1])) / 6) | 1))
    acc = 0
    for i in range(n):
        q = (i / (n - 1) - .5) if n > 1 else 0
        ox, oy = x + smear[0] * q - x0, y + smear[1] * q - y0
        full = np.array([[m[0, 0], m[0, 1], ox - m[0, 0] * w / 2 - m[0, 1] * h / 2], [m[1, 0], m[1, 1], oy - m[1, 0] * w / 2 - m[1, 1] * h / 2]])
        acc = acc + cv2.warpAffine(s, full, (x1 - x0, y1 - y0), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
    over(canvas[y0:y1, x0:x1], acc / n if n > 1 else acc, alpha)
    return canvas


# ---------------------------------------------------------------- shapes made from other shapes

def soft(a: np.ndarray, r: float) -> np.ndarray:
    return cv2.GaussianBlur(a, (0, 0), r) if r > .2 else a


def blur(img: np.ndarray, r: float) -> np.ndarray:
    """Large blurs on a smaller picture: same look, much faster."""
    if r < 4:
        return soft(img, r)
    k = 4 if r > 14 else 2
    s = cv2.resize(img, None, fx=1 / k, fy=1 / k, interpolation=cv2.INTER_AREA)
    return cv2.resize(cv2.GaussianBlur(s, (0, 0), r / k), (img.shape[1], img.shape[0]), interpolation=cv2.INTER_LINEAR)


def tint(alpha: np.ndarray, color: str) -> np.ndarray:
    return np.dstack([alpha[..., None] * bgr(color), alpha])


def grow(alpha: np.ndarray, r: int) -> np.ndarray:
    return soft(cv2.dilate(alpha, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))), 1.2)


def stack(*layers: np.ndarray) -> np.ndarray:
    """Premultiplied layers, first one at the bottom."""
    got = layers[0].copy()
    for s in layers[1:]:
        got = got * (1 - s[..., 3:]) + s
    return got


def pad(s: np.ndarray, n: int) -> np.ndarray:
    return cv2.copyMakeBorder(s, n, n, n, n, cv2.BORDER_CONSTANT)


def shift(a: np.ndarray, dx: float, dy: float, edge: int = cv2.BORDER_CONSTANT) -> np.ndarray:
    """Move a picture inside its own frame. Never np.roll: what leaves at the bottom would come back in at the top."""
    m = np.float32([[1, 0, round(dx)], [0, 1, round(dy)]])
    return cv2.warpAffine(a, m, (a.shape[1], a.shape[0]), flags=cv2.INTER_NEAREST, borderMode=edge)


def sticker(s: np.ndarray, line: int = 12, color: str = "#FFFFFF", shadow: float = .28, drop: int = 14) -> np.ndarray:
    """White edge and a light shadow, like a sticker."""
    s = pad(s, line + drop + math.ceil(drop * 2.4))  # room for the whole shadow: cut short it shows a straight edge
    edge = grow(s[..., 3], line)
    dark = soft(shift(edge, drop // 3, drop), drop * .8) * shadow
    return stack(tint(dark, "#24382B"), tint(edge, color), s)


def crop(s: np.ndarray, floor: float = .02) -> np.ndarray:
    ys, xs = np.where(s[..., 3] > floor)
    return s[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def rounded(w: int, h: int, r: int, color: str, alpha: float = 1) -> np.ndarray:
    big = Image.new("L", (w * 2, h * 2), 0)
    ImageDraw.Draw(big).rounded_rectangle((0, 0, w * 2 - 1, h * 2 - 1), r * 2, fill=255)
    return tint(np.asarray(big.resize((w, h), Image.LANCZOS), np.float32) / 255 * alpha, color)


# ---------------------------------------------------------------- text

@functools.lru_cache(16)
def _file(path: str):
    import reel_fonts
    try:
        found = ImageFont.truetype(path, 10).path  # a bare name is looked for among the fonts of the system
    except OSError:
        raise FileNotFoundError(f"font {path}: no such file, or it is not a font (FX_FONT says which one)") from None
    return reel_fonts.Font(Path(found), any_weight=True)


@functools.lru_cache(4096)
def _all_there(text: str, path: str) -> None:
    if no := _file(path).missing(text):
        print(f'"{text}": the font {Path(path).name} has no character for {" ".join(sorted(no))}, a box is drawn', file=sys.stderr)


@functools.lru_cache(64)
def font(path: str, size: int, weight: int | None = None):
    f = ImageFont.truetype(path, size)
    if weight:
        f.set_variation_by_axes([weight])
    return f


@functools.lru_cache(4096)
def glyph(ch: str, path: str, size: int, fill_: str, line: int = 0, line_color: str = "#24382B", glow: int = 0,
          glow_color: str = "#90B097", weight: int | None = None, slant: float = 0, line2: int = 0, line2_color: str = "#FFFFFF") -> np.ndarray:
    """One character (or word) as a sprite, the same height for all of a font so that lines stay level."""
    f = font(path, size, weight)
    m = line + line2 + glow * 3 + 6
    w = int(math.ceil(f.getlength(ch))) + 2 * m
    asc, desc = f.getmetrics()
    h = asc + desc + 2 * m
    k = 2
    f2 = font(path, size * k, weight)
    im = Image.new("L", (w * k, h * k), 0)
    ImageDraw.Draw(im).text((m * k, m * k), ch, font=f2, fill=255)
    a = np.asarray(im.resize((w, h), Image.LANCZOS), np.float32) / 255
    if slant:
        a = cv2.warpAffine(a, np.float32([[1, -slant, slant * h / 2], [0, 1, 0]]), (w, h))
    layers = []
    if glow:
        g = np.clip(soft(grow(a, max(1, glow // 3)), glow) * 1.5, 0, 1)
        layers.append(tint(g, glow_color))
    if line2:
        layers.append(tint(grow(a, line + line2), line2_color))
    if line:
        layers.append(tint(grow(a, line), line_color))
    layers.append(tint(a, fill_))
    return stack(*layers)


class Text:
    """A line of characters, each one a sprite that can move on its own."""

    def __init__(self, text: str, path: str, size: int, fill_: str = "#FFFFFF", gap: float = 0, vertical: bool = False,
                 marks: dict[str, str] | None = None, **look):
        if "*" in text and "*" not in (marks or {}):
            raise ValueError(f'"{text}": marked words need a colour, marks={{"*": "#..."}}')
        self.chars, at, self.size, self.text = [], 0.0, size, text.replace("*", "")
        _all_there(self.text, path)
        f = font(path, size, look.get("weight"))
        color, i = fill_, 0
        for ch in text:
            if ch == "*":  # *marked* words take the colour of marks["*"]
                color = marks["*"] if color == fill_ else fill_
                continue
            step = (size if vertical else f.getlength(ch)) + gap
            if ch.strip():
                self.chars.append((glyph(ch, path, size, color, **look), at + (step - gap) / 2, i))
            at += step
            i += 1
        self.length, self.n, self.vertical = at - gap, i, vertical

    def draw(self, canvas: np.ndarray, x: float, y: float, how=None, scale: float = 1, rot: float = 0, alpha: float = 1) -> np.ndarray:
        """Centred on x, y. how(i, n) -> dict(dx, dy, scale, alpha, rot) for one character."""
        ca, sa = math.cos(math.radians(rot)), math.sin(math.radians(rot))
        for s, at, i in self.chars:
            h = how(i, self.n) if how else {}
            if alpha * h.get("alpha", 1) > .5 and scale > .5:
                SHOWN.add(self.text)
            along = (at - self.length / 2) * scale
            px, py = (0, along) if self.vertical else (along, 0)
            px, py = px + h.get("dx", 0), py + h.get("dy", 0)
            put(canvas, s, x + px * ca - py * sa, y + px * sa + py * ca, scale * h.get("scale", 1), rot + h.get("rot", 0),
                alpha * h.get("alpha", 1), sx=h.get("sx", 1), sy=h.get("sy", 1), smear=h.get("smear", (0, 0)))
        return canvas

    def sprite(self) -> np.ndarray:
        """The whole line as one picture, to put on a card."""
        if not self.chars:
            return card(np.zeros((self.size, 40, 4), np.float32), self.text)
        h = self.chars[0][0].shape[0]
        c = np.zeros((h, int(self.length) + 40, 4), np.float32)
        for s, at, _ in self.chars:
            put(c, s, round(20 + at - s.shape[1] / 2) + s.shape[1] / 2, h / 2)
        return card(c, self.text)


@functools.lru_cache(512)
def word(text: str, path: str, size: int, color: str = "#FFFFFF", mark: str | None = None, **look) -> Text:
    """Text that is kept, so that it need not be made again for every frame. mark: the colour of *marked* words."""
    return Text(text, path, size, color, marks={"*": mark or color}, **look)


def fit(text: str, path: str, size: int, width: float, **look) -> int:
    """The size at which a line is no wider than `width`."""
    n = word(text, path, size, **look).length
    return size if n <= width else int(size * width / n)


def by_time(t: float, times: list[float], dur: float = .16, rise: float = 26, over_: float = 1.9):
    """Characters come when they are said."""
    def how(i: int, n: int) -> dict:
        x = ramp(t, times[min(i, len(times) - 1)], times[min(i, len(times) - 1)] + dur)
        return {"alpha": clamp(x * 2.5), "scale": mix(.6, 1, pop(x, over_)), "dy": rise * (1 - out(x))}
    return how


def one_by_one(t: float, start: float, step: float = .045, dur: float = .2, rise: float = 40):
    return by_time(t, [start + step * i for i in range(200)], dur, rise)


# ---------------------------------------------------------------- a camera in space

class Camera:
    """Looks along +z. A layer at depth z=0 with scale 1 fills the picture when the camera stands at x=y=0, z=-far."""

    def __init__(self, x: float = 0, y: float = 0, z: float = 0, yaw: float = 0, pitch: float = 0, roll: float = 0, far: float = 1500, zoom: float = 1):
        self.pos, self.far, self.zoom = np.array([x, y, z - far], float), far, zoom
        a, b, c = map(math.radians, (yaw, pitch, roll))
        ry = np.array([[math.cos(a), 0, -math.sin(a)], [0, 1, 0], [math.sin(a), 0, math.cos(a)]])
        rx = np.array([[1, 0, 0], [0, math.cos(b), math.sin(b)], [0, -math.sin(b), math.cos(b)]])
        rz = np.array([[math.cos(c), math.sin(c), 0], [-math.sin(c), math.cos(c), 0], [0, 0, 1]])
        self.rot = rz @ rx @ ry

    def project(self, p) -> tuple[float, float, float]:
        q = self.rot @ (np.asarray(p, float) - self.pos)
        k = self.far * self.zoom / max(q[2], 1e-3)
        return W / 2 + q[0] * k, H / 2 + q[1] * k, k

    def matrix(self, shape, x=0., y=0., z=0., scale=1., yaw=0., pitch=0., roll=0.) -> np.ndarray:
        """From pixels of a layer standing at x, y, z to pixels of the film."""
        h, w = shape[:2]
        a, b, c = map(math.radians, (yaw, pitch, roll))
        ex = np.array([math.cos(a) * math.cos(c), math.sin(c), math.sin(a)]) * scale
        ey = np.array([-math.sin(c), math.cos(c) * math.cos(b), math.sin(b)]) * scale
        o = np.array([x, y, z], float) - ex * w / 2 - ey * h / 2 - self.pos
        r = self.rot @ np.stack([ex, ey, o], 1)
        f = self.far * self.zoom
        return np.array([[f, 0, W / 2], [0, f, H / 2], [0, 0, 1]]) @ r

    def layer(self, canvas: np.ndarray, s: np.ndarray, alpha: float = 1, solid: bool = False, **at) -> np.ndarray:
        """Draw a flat layer in space. solid: a background, its edges are mirrored outwards."""
        m = self.matrix(s.shape, **at)
        _tell(canvas, s, alpha)
        s = np.asarray(s)
        if solid:
            canvas[:] = cv2.warpPerspective(s[..., :3], m, (W, H), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT_101)
            return canvas
        return over(canvas, cv2.warpPerspective(s, m, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT), alpha)


def bend(s: np.ndarray, depth: np.ndarray, dx: float, dy: float) -> np.ndarray:
    """Near parts of a picture move more than far parts: a flat cut-out gets volume. depth 0..1, near = 1."""
    h, w = s.shape[:2]
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    d = depth.astype(np.float32) - .5
    return cv2.remap(s, x - d * dx, y - d * dy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


# ---------------------------------------------------------------- light and lens

def bloom(img: np.ndarray, amount: float = .25, above: float = .75, r: float = 40) -> np.ndarray:
    return 1 - (1 - np.clip(img, 0, 1)) * (1 - blur(np.clip(img - above, 0, 1) / (1 - above), r) * amount)


def sweep(img: np.ndarray, x: float, width: float = 260, angle: float = 20, amount: float = .35, color: str = "#FFF6DC") -> np.ndarray:
    """A band of light passing at x (0..1 across the picture)."""
    yy, xx = np.mgrid[0:img.shape[0]:4, 0:img.shape[1]:4].astype(np.float32)
    d = (xx - img.shape[1] / 2) * math.cos(math.radians(angle)) + (yy - img.shape[0] / 2) * math.sin(math.radians(angle))
    at = (x - .5) * (img.shape[1] + img.shape[0] * .5)
    g = cv2.resize(np.exp(-((d - at) / width) ** 2), (img.shape[1], img.shape[0]))[..., None] * amount
    return 1 - (1 - np.clip(img, 0, 1)) * (1 - g * bgr(color))


def drag(img: np.ndarray, dx: float, dy: float) -> np.ndarray:
    """Motion blur of the whole picture."""
    n = int(max(abs(dx), abs(dy)))
    if n < 3:
        return img
    k = 4 if n > 24 else 1
    s = cv2.resize(img, None, fx=1 / k, fy=1 / k, interpolation=cv2.INTER_AREA) if k > 1 else img
    n = max(3, n // k) | 1
    ker = np.zeros((n, n), np.float32)
    c, d = n // 2, max(abs(dx), abs(dy))
    cv2.line(ker, (round(c - c * dx / d), round(c - c * dy / d)), (round(c + c * dx / d), round(c + c * dy / d)), 1)
    s = cv2.filter2D(s, -1, ker / ker.sum(), borderType=cv2.BORDER_REFLECT_101)
    return cv2.resize(s, (img.shape[1], img.shape[0]), interpolation=cv2.INTER_LINEAR) if k > 1 else s


def shake(t: float, power: float) -> tuple[float, float]:
    return power * math.sin(t * 61.7 + 1.3), power * math.sin(t * 47.3 + .4)


@functools.lru_cache(8)
def _noise(k: int) -> np.ndarray:
    r = np.random.default_rng(k)
    return soft(r.normal(0, 1, (H // 2, W // 2)).astype(np.float32), .6)


def grain(img: np.ndarray, f: int, amount: float = .012) -> np.ndarray:
    return img + cv2.resize(np.roll(_noise(f % 5), (f * 37 % 211, f * 91 % 173), (0, 1)), (img.shape[1], img.shape[0]))[..., None] * amount


# ---------------------------------------------------------------- output

def _encoder(path: Path, size: tuple[int, int]) -> subprocess.Popen:
    return subprocess.Popen(
        ["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{size[0]}x{size[1]}", "-r", str(FPS), "-i", "-",
         "-vf", "scale=out_color_matrix=bt709:out_range=tv:flags=bicubic+accurate_rnd+full_chroma_int,format=yuv420p,setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv",
         "-c:v", "libx264", "-preset", "fast", "-crf", "11", "-g", str(FPS), "-bf", "0", "-threads", "1", "-video_track_timescale", "90000", str(path)],
        stdin=subprocess.PIPE)


def _part(job: tuple) -> str:
    scene, a, b, path, size = job
    if Path(path).is_file():
        return path  # drawn before a break
    half = Path(path).with_suffix(".half.mp4")
    enc, texts = _encoder(half, size), []
    for f in range(a, b):
        SHOWN.clear()
        p = np.clip(scene(f / FPS, f), 0, 1)
        if size != (W, H):
            p = cv2.resize(p, size, interpolation=cv2.INTER_AREA)
        texts.append(sorted(SHOWN))
        enc.stdin.write((p * 255 + .5).astype(np.uint8).tobytes())
    enc.stdin.close()
    if enc.wait():
        raise RuntimeError(f"encoder failed for {path}")
    Path(path).with_suffix(".json").write_text(json.dumps(texts), encoding="utf-8")
    half.rename(path)
    return path


def _count(path: Path) -> int:
    p = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-count_packets", "-show_entries", "stream=nb_read_packets",
                        "-of", "csv=p=0", str(path)], check=True, capture_output=True, text=True)
    return int(p.stdout.strip().strip(","))


def render(scene, a: int, b: int, path: str | Path, size: tuple[int, int] = (W, H), jobs: int = 4, piece: int = 20,
           wait: tuple[tuple[int, int], ...] = ()) -> None:
    """Draw frames a..b-1 and write them as one working file. Pieces that are there already are kept: delete NAME.parts after
    a change. `wait`: frames that cannot be drawn yet; the rest is drawn, the file is made by the next call without it."""
    path = Path(path)
    tmp = path.with_suffix(".parts")
    tmp.mkdir(parents=True, exist_ok=True)
    # the name says where a piece ends too: when the film gets longer, its old short last piece is not taken for a whole one
    work = [(scene, i, min(b, i + piece), str(tmp / f"{i:06d}-{min(b, i + piece):06d}.mp4"), size) for i in range(a, b, piece)]
    work = [w for w in work if not any(w[1] < y and x < w[2] for x, y in wait)]
    with ProcessPoolExecutor(jobs) as pool:
        for n, _ in enumerate(pool.map(_part, work), 1):
            print(f"\r{n}/{len(work)}", end="", file=sys.stderr)
    if wait:
        return
    (tmp / "list.txt").write_text("".join(f"file '{Path(w[3]).name}'\n" for w in work))
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "concat", "-safe", "0", "-i", str(tmp / "list.txt"),
                    "-f", "lavfi", "-t", f"{(b - a) / FPS:.6f}", "-i", "anullsrc=r=48000:cl=stereo", "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "pcm_s16le",
                    "-bsf:v", f"setts=ts=N*{90000 // FPS}:duration={90000 // FPS}:time_base=1/90000", "-video_track_timescale", "90000",
                    "-metadata", f"comment={WORK_MARK}", str(path)], check=True)
    if (n := _count(path)) != b - a:
        raise RuntimeError(f"{path} has {n} frames instead of {b - a}: delete {tmp} and draw it again")
    told = [Path(w[3]).with_suffix(".json") for w in work]
    path.with_suffix(".texts.json").unlink(missing_ok=True)
    if all(p.is_file() for p in told):  # pieces of an older version have none
        path.with_suffix(".texts.json").write_text(json.dumps([x for p in told for x in json.loads(p.read_text())]), encoding="utf-8")
    shutil.rmtree(tmp)
    print(file=sys.stderr)


def redo(path: str | Path, seconds: list[tuple[float, float]], piece: int = 20) -> int:
    """After a change to a few shots: take the finished film (drawn from frame 0) apart again, without the pieces that show these
    seconds. The next render() with the same `piece` draws only those. Returns how many pieces it has to draw."""
    path, tmp = Path(path), Path(path).with_suffix(".parts")
    n = _count(path)
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir()
    cuts = ",".join(str(i) for i in range(piece, n, piece))
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-map", "0:v", "-c", "copy", "-f", "segment",
                    *(["-segment_frames", cuts] if cuts else []), "-reset_timestamps", "1", str(tmp / "s%05d.mp4")], check=True)
    told = path.with_suffix(".texts.json")
    texts, away = json.loads(told.read_text()) if told.is_file() else [], 0
    for k, f in enumerate(sorted(tmp.glob("s*.mp4"))):
        i = k * piece
        if any(i / FPS < b and a < (i + piece) / FPS for a, b in seconds):
            f.unlink()
            away += 1
        else:
            name = f"{i:06d}-{min(n, i + piece):06d}"
            f.rename(tmp / f"{name}.mp4")
            if texts:
                (tmp / f"{name}.json").write_text(json.dumps(texts[i:i + piece]), encoding="utf-8")
    return away


def _wrote(job: tuple) -> tuple[int, list[str]]:
    scene, f = job
    SHOWN.clear()
    scene(f / FPS, f)
    return f, sorted(SHOWN)


def written(scene, n: int, path: str | Path, step: int = 5, jobs: int = 4, skip: tuple[str, ...] = (),
            film: str | Path | None = None) -> list[dict]:
    """Which text is on screen when: the checks of `reel render` cannot read pictures. With `film`, a file of render(), every
    frame is known already; otherwise every `step`-th frame is drawn, and a shorter text can be missed."""
    told = Path(film).with_suffix(".texts.json") if film else None
    if told and told.is_file():
        looks = list(enumerate(json.loads(told.read_text())))
        if len(looks) != n:
            raise ValueError(f"{film} has {len(looks)} frames, not {n}")
    else:
        if film:
            print(f"{told} is missing (drawn by an older version): looking at every {step}th frame instead", file=sys.stderr)
        with ProcessPoolExecutor(jobs) as pool:
            looks = list(pool.map(_wrote, [(scene, f) for f in range(0, n, step)], chunksize=4))
    open_, rows = {}, []
    for f, texts in [*looks, (n, [])]:
        for t in [t for t in open_ if t not in texts]:
            rows.append({"text": t, "start": round(open_.pop(t) / FPS, 3), "end": round(f / FPS, 3)})
        for t in texts:
            if t not in skip:
                open_.setdefault(t, f)
    rows.sort(key=lambda r: r["start"])
    Path(path).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return rows


def show(scene, times: list[float], path: str | Path, width: int = 270, cols: int = 8) -> None:
    """A sheet of single frames to look at. A frame whose footage is not prepared yet stays grey, and the reason is printed."""
    def small(t: float) -> np.ndarray:
        try:
            c = scene(round(t * FPS) / FPS, round(t * FPS))
        except FileNotFoundError as e:
            print(f"{t:.2f}s of the film: {e}", file=sys.stderr)
            c = np.full((H, W, 3), .8, np.float32)
        return np.clip(cv2.resize(c, (width, round(width * H / W)), interpolation=cv2.INTER_AREA), 0, 1)
    got = [small(t) for t in times]
    while len(got) % cols:
        got.append(np.ones_like(got[0]))
    rows = [np.hstack(got[i:i + cols]) for i in range(0, len(got), cols)]
    cv2.imwrite(str(path), (np.vstack(rows) * 255).astype(np.uint8), [cv2.IMWRITE_JPEG_QUALITY, 90])
