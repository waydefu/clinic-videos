"""Ready looks for an effect film: moving grounds, cut-outs, cards, small marks. example.py uses each of them once.

Every colour is a parameter: choose one palette for a film and keep to it. Positions are pixels of the whole 1080x1920 picture.
Cards know which words are on them, so `written` and the reading-time check know them too.
"""
from __future__ import annotations

from fxkit import *

INK = "#24382B"  # the colour of soft shadows


# ---------------------------------------------------------------- grounds

@functools.lru_cache(4)
def _polar(x: int, y: int) -> tuple[np.ndarray, np.ndarray]:
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    return np.arctan2(yy - y, xx - x), np.hypot(yy - y, xx - x)


def rays(a: str, b: str, f: int, n: int = 11, spin: float = .05, x: int = 540, y: int = 800) -> np.ndarray:
    """Two colours as turning rays around x, y. spin: rays that pass one place in a second."""
    turn, r = _polar(x, y)
    w = np.clip(np.sin(turn * n + f / FPS * spin * 2 * math.pi) * r / 9 + .5, 0, 1)[..., None]
    return (bgr(a) * (1 - w) + bgr(b) * w) * np.clip(1.05 - r / 9000, 0, 1)[..., None]


@functools.lru_cache(1)
def _grid() -> np.ndarray:
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    u, v = (xx + yy) * .7071, (yy - xx) * .7071
    return np.hypot(u % 36 - 18, v % 36 - 18)


def dots(a: str, b: str, low: float = 0, high: float = .62, beat: float = 0) -> np.ndarray:
    """Colour a with dots of colour b, `low` at the top to `high` at the bottom (1: they touch). beat 0..1 makes them swell."""
    r = 18 * (low + (high - low) * (np.arange(H, dtype=np.float32)[:, None] / H) ** 1.4) * (1 + .14 * beat)
    w = np.clip(r - _grid() + .5, 0, 1)[..., None]
    return bgr(a) * (1 - w) + bgr(b) * w


# ---------------------------------------------------------------- the person, cut out

def people(cut: np.ndarray, least: float = .08) -> np.ndarray:
    """Only the people: pieces of the room that the matte caught are dropped, they are smaller than `least` of the largest piece."""
    n, label, size, _ = cv2.connectedComponentsWithStats((cut[..., 3] > .12).astype(np.uint8))
    if n < 3:
        return cut
    area = size[:, cv2.CC_STAT_AREA] * (np.arange(n) > 0)  # number 0 is what is not cut out
    keep = (area >= least * area.max())[label].astype(np.float32)
    return cut * soft(cv2.dilate(keep, np.ones((7, 7), np.uint8)), 1)[..., None]


def edged(cut: np.ndarray, edge: int = 14, color: str = "#FFFFFF", shadow: float = .3, drop: int = 14) -> np.ndarray:
    """A cut-out that stays in its place on the whole picture gets an even edge and a light shadow (`sticker` is for loose pieces)."""
    rim = grow(cut[..., 3], edge) if edge else cut[..., 3]
    layers = [tint(shift(soft(rim, 12), 0, drop) * shadow, INK), *([tint(rim, color)] if edge else []), cut]
    return stack(*layers)


def scissors(cut: np.ndarray, edge: int = 28, color: str = "#FFFFFF", shadow: float = .42, snip: float = 6, seed: int = 6) -> np.ndarray:
    """Cut out with scissors: a thick edge of straight, uneven snips. For a held picture: it takes a while to make."""
    def round_(n: int) -> np.ndarray:
        return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (n, n))
    m = cv2.dilate((cut[..., 3] > .5).astype(np.uint8), round_(2 * edge + 1))
    m = cv2.morphologyEx(np.pad(m, 200), cv2.MORPH_CLOSE, round_(4 * edge + 1))[200:-200, 200:-200]
    found, uneven, rim = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0], np.random.default_rng(seed), np.zeros(m.shape, np.uint8)
    if not found:
        raise ValueError("nobody is cut out of this picture (footage without a person, or prepared with --no-person)")
    for outline in found:
        if cv2.contourArea(outline) >= .02 * max(map(cv2.contourArea, found)):
            line = cv2.approxPolyDP(outline, snip, True).astype(np.float32)
            line += uneven.normal(0, 2.2, line.shape)
            cv2.fillPoly(rim, [np.round(line * 16).astype(np.int32)], 255, cv2.LINE_AA, 4)
    rim = rim.astype(np.float32) / 255
    return stack(tint(shift(soft(rim, 16), 8, 18) * shadow, INK), tint(rim, color), cut)


def echoes(c: np.ndarray, cuts: list[np.ndarray], colors: list[str], alpha: float = .8) -> np.ndarray:
    """Coloured shapes of where he was a moment ago (oldest first). Draw the person himself over them: speed is seen at once."""
    for cut, color in zip(cuts, colors):
        over(c, tint(cut[..., 3], color), alpha)
    return c


# ---------------------------------------------------------------- paper and cards

def disc(img: np.ndarray, r: int, ring: int = 0, color: str = "#FFFFFF") -> np.ndarray:
    """A round picture with a ring around it. For a plain spot: disc(flat("#FF6F4E", 8, 8), 17)."""
    n = 2 * (r + ring) + 4
    yy, xx = np.mgrid[0:n, 0:n] - (n - 1) / 2
    d = np.hypot(yy, xx)
    a = np.clip(r + .5 - d, 0, 1).astype(np.float32)
    s = np.zeros((n, n, 3), np.float32)
    s[ring:ring + 2 * r + 4, ring:ring + 2 * r + 4] = cv2.resize(img, (2 * r + 4, 2 * r + 4), interpolation=cv2.INTER_AREA)
    top = np.dstack([s * a[..., None], a])
    return stack(tint(np.clip(r + ring + .5 - d, 0, 1).astype(np.float32), color), top) if ring else top


@functools.lru_cache(16)
def torn(w: int, h: int, color: str = "#F4EBCF", rough: float = 7, seed: int = 3) -> np.ndarray:
    """A torn piece of paper: an uneven edge with a lighter lip."""
    r = np.random.default_rng(seed)
    m = np.pad(rounded(w, h, 4, "#FFFFFF")[..., 3], 16)

    def noise(size: float) -> np.ndarray:
        return soft(r.normal(0, 1, m.shape).astype(np.float32), size)
    d = cv2.distanceTransform((m > .5).astype(np.uint8), cv2.DIST_L2, 5)
    n = noise(9)
    n = n / n.std() * rough * .45 + noise(1.6) * rough * .9
    a, b = np.clip(d - rough + n, 0, 1), np.clip(d - rough * 1.7 + n * 1.25, 0, 1)
    face = bgr(color) * (1 + noise(1.2) * .02 + noise(22) * .25)[..., None]
    return np.dstack([(bgr("#FFFDF6") * (1 - b[..., None]) + face * b[..., None]) * a[..., None], a]).astype(np.float32)


@functools.lru_cache(16)
def note(text: str, font_: str, size: int = 88, ink: str = "#263B2B", color: str = "#F4EBCF") -> np.ndarray:
    """A torn paper note held by a clip, for one short name: up to seven Chinese characters in full size, a longer one is drawn smaller."""
    line = word(text, font_, fit(text, font_, size, 660), ink).sprite()
    w, h = line.shape[1] + 70, int(size * 2.05)
    c = np.zeros((h + 150, w + 130, 4), np.float32)
    x, y = c.shape[1] / 2, c.shape[0] / 2 + 14
    p = put(np.zeros_like(c), torn(w, h, color), x, y)
    over(c, tint(shift(soft(p[..., 3], 11), 4, 12) * .38, ink))
    put(over(c, p), line, x + 8, y)
    clip = np.zeros((130, 60), np.uint8)
    cv2.polylines(clip, [np.array([(14, 100), (14, 30), (46, 30), (46, 112), (24, 112), (24, 50)], np.int32)], False, 255, 6, cv2.LINE_AA)
    put(c, tint(clip.astype(np.float32) / 255, "#7F8C86"), 92, y - h / 2 + 12, rot=-24)
    return card(c, text)


def photo_card(img: np.ndarray, w: int = 850, h: int = 1000, line: int = 16, x: float = 0) -> np.ndarray:
    """A picture as a print with a white edge. x: how far to the right the part lies that is seen, at most as far as the picture goes."""
    k = max(w / img.shape[1], h / img.shape[0])
    most = (img.shape[1] * k - w) / 2
    return sticker(np.dstack([view(img[..., :3], x=min(max(x, -most), most) / k, size=(w, h)), np.ones((h, w), np.float32)]), line, shadow=.32)


@functools.lru_cache(8)
def bubble(w: int = 960, h: int = 480, line: str = "#1F4A38") -> np.ndarray:
    """A speech bubble; somebody outside the picture speaks."""
    m = (pad(rounded(w, h, 90, "#FFFFFF"), 150)[..., 3] * 255).astype(np.uint8)
    tail = np.array([(150 + w * .20, 130 + h), (150 + w * .36, 130 + h), (150 + w * .16, 255 + h)], np.int32)
    cv2.fillPoly(m, [tail], 255, cv2.LINE_AA)
    m = m.astype(np.float32) / 255
    return stack(tint(shift(soft(m, 16), 0, 18) * .28, INK), tint(grow(m, 9), line), tint(m, "#FFFFFF"))


@functools.lru_cache(16)
def page(head: str, lines: tuple[str, ...], font_: str, color: str = "#FF6F4E", ink: str = "#1F4A38", w: int = 600, h: int = 720) -> np.ndarray:
    """A sheet with a coloured head and one or two short lines, like a page of a calendar."""
    s = np.zeros((h + 40, w + 40, 4), np.float32)
    m = (w + 40) / 2
    put(s, rounded(w, h, 46, "#FFFFFF"), m, h / 2 + 20)
    put(s, crop(rounded(w, h, 46, color))[:170], m, 105)
    put(s, word(head, font_, fit(head, font_, 92, w - 60), "#FFFFFF").sprite(), m, 118)
    for i, t in enumerate(lines):
        size = min(132 if len(t) > 2 else 200 if len(lines) < 2 else 160, int(.95 * (h - 170) / (len(lines) + 1)))
        put(s, word(t, font_, fit(t, font_, size, w - 50), ink).sprite(), m, 170 + (h - 170) * (i + 1) / (len(lines) + 1) + 18)
    for x in (m - 150, m + 150):
        put(s, rounded(22, 58, 11, "#CFE0D4"), x, 24)
    s = pad(s, 30)
    return card(stack(tint(shift(soft(s[..., 3], 14), 0, 16) * .28, INK), s), head, *lines)


def phone(img: np.ndarray, color: str = "#1F4A38") -> np.ndarray:
    """A picture on the screen of a phone; the picture is cut to 640x1000."""
    w, h = 640, 1000
    screen = rounded(w, h, 56, "#000000")
    screen[..., :3] = view(img[..., :3], size=(w, h)) * screen[..., 3:]
    body = rounded(w + 44, h + 44, 76, color)
    return sticker(put(body, screen, (w + 44) / 2, (h + 44) / 2), 8, shadow=.32)


@functools.lru_cache(16)
def step(number: str, text: str, font_: str, fill_: str = "#1F4A38", spot: str = "#FF6F4E", ink: str = "#FFF3DF", width: float = 800) -> np.ndarray:
    """A numbered step on a pill; the words are at most `width` wide."""
    line = word(text, font_, fit(text, font_, 78, width), ink).sprite()
    w = max(470, line.shape[1] + 150)
    s = rounded(w, 130, 65, fill_)
    put(s, disc(flat(spot, 8, 8), 46), 63, 65)
    put(s, word(number, font_, 66).sprite(), 63, 62)
    put(s, line, (120 + w - 30) / 2, 62)
    return card(sticker(s, 7), text)


# ---------------------------------------------------------------- small marks

def scribble(c: np.ndarray, x: float, y: float, rx: float, ry: float, k: float, color: str = "#FF6F4E", width: int = 15) -> np.ndarray:
    """A ring drawn by hand around something; k 0..1: how much of it is there."""
    if k <= 0:
        return c
    a = np.linspace(-2.2, -2.2 + 7 * clamp(k), 90)
    r = 1 + .05 * np.sin(a * 2.3) + .012 * (a + 2.2)
    m = np.zeros(c.shape[:2], np.uint8)
    cv2.polylines(m, [np.stack([x + rx * r * np.cos(a), y + ry * r * np.sin(a)], 1).astype(np.int32)], False, 255, width, cv2.LINE_AA)
    m = m.astype(np.float32) / 255
    return over(c, stack(tint(grow(m, 6), "#FFFFFF"), tint(m, color)))


def burst(c: np.ndarray, x: float, y: float, k: float, color: str = "#FFFFFF", line: str = "#1F4A38", n: int = 13, r: float = 360) -> np.ndarray:
    """Strokes that fly outwards when something hits; k 0..1 in about 0.3 s."""
    if not 0 <= k < 1:
        return c
    m = np.zeros(c.shape[:2], np.uint8)
    r0, r1 = r * (.35 + .7 * out(k)), r * (.5 + out(k * 1.3))
    for i in range(n):
        a = i * 2 * math.pi / n + .2
        cv2.line(m, (int(x + r0 * math.cos(a)), int(y + r0 * math.sin(a))), (int(x + r1 * math.cos(a)), int(y + r1 * math.sin(a))), 255,
                 max(2, int(26 * (1 - k))), cv2.LINE_AA)
    m = m.astype(np.float32) / 255
    return over(c, stack(tint(grow(m, 6), line), tint(m, color)))


@functools.lru_cache(1)
def _breaths(n: int = 400) -> np.ndarray:
    x = np.arange(n) / 26
    return .08 + .92 * np.abs(np.sin(x * math.pi)) ** 1.7 * (.7 + .3 * np.random.default_rng(5).random(n)) * np.where(np.floor(x) % 2 < 1, 1, .45)


def voice_print(c: np.ndarray, t: float, loud: float = 1, a: str = "#FF6F4E", b: str = "#FFB49F", y: int = 740) -> np.ndarray:
    """Bars of a sound that comes and goes, running to the left. It is drawn, not measured: write 示意 beside it."""
    heights, width, gone = _breaths(), 44, t * 105
    for i in range(c.shape[1] // width + 2):
        j = int(gone // width) + i
        x, h = int(i * width - gone % width), int(760 * loud * heights[j % len(heights)])
        c[max(0, y - h // 2):y + h // 2, max(0, x):max(0, x + 24)] = bgr(a if j // 26 % 2 < 1 else b)
    return c


# ---------------------------------------------------------------- a whole scene

def question(c: np.ndarray, u: float, f: int, lines: tuple[str, ...], font_: str, a: str = "", b: str = "", ink: str = "#1F4A38",
             key: str = "#F95F3E", mark: str = "#FFFFFF", beat: float = 0, y: float = 1030, char: str = "？") -> np.ndarray:
    """A question in a speech bubble, *marked* words in the key colour. u: seconds since it began. a, b: the colours of rays behind it
    (without them it stands on what is there). The bubble is there from the first frame: an empty ground between two scenes looks like a hole."""
    u += .12
    if a:
        c[:] = rays(a, b, f, 13)
    word(char, font_, 760, mark).draw(c, 860, y - 330, scale=1 + .03 * beat, rot=12, alpha=.55)
    turn = -2.5 + math.sin(u * 2.2)
    put(c, bubble(h=480 + 176 * max(0, len(lines) - 2), line=ink), 540, y + 60 * (1 - out(u / .3)), pop((u - .02) / .30, 1.25), turn, min(1, u / .06))
    for i, line in enumerate(lines):
        word(line, font_, fit(line, font_, 142, 880), ink, mark=key).draw(c, 540, y + 6 - 88 * (len(lines) - 1) + i * 176, one_by_one(u, .08 + .07 * i, .02, .15), rot=turn)
    return c
