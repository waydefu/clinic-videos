"""Whole scenes in one style: choose them by what the case has (docs/WORKFLOW.md, step 2), not by what the last film had.

    S = Style(FONT, ink, paper, key, grounds, top=177, bottom=1528)
    film.say("wake", "talk", 2.7, 3.8, S.cutout(TALK, "joke", behind=S.drop("clock.png", 800, .3, said=3.3)), why="...")

Every method returns a picture draw(c, at) for Film.say and Film.hold. Scenes can be laid over each other (`behind`, `front`, `layers`),
and a function of your own can stand anywhere among them. x is in pixels, y goes from 0 (under the upper banner) to 1 (above the lower one).
Times: `after` counts seconds since this picture began; `said` is the second of the footage at which he says the word.
Many scenes bring their sounds along (a note, a bubble, a sheet of paper): `Film.cues` puts them where the picture stands in the film.
"""
from __future__ import annotations

from dataclasses import dataclass

from looks import *


def since(at, after: float = 0, said: float | None = None) -> float:
    """Seconds of the film since the moment that `after` or `said` names; below 0: it has not come yet."""
    return at.u - after if said is None else (at.s - said) / (at.piece.rate or 1)


def cued(draw, *cues: tuple[str, float, float, float | None], parts=()):
    """Give a picture its sounds: (name in sounds.py, dB, after, said). parts: pictures inside it, theirs are heard too."""
    draw.cues = [*cues, *(x for p in parts for x in getattr(p, "cues", ()))]
    return draw


def layers(*pictures):
    """Several pictures over each other, the first one lowest."""
    def draw(c, at):
        for picture_ in pictures:
            picture_(c, at)
    return cued(draw, parts=pictures)


class Photo:
    """Photos that can stand wherever footage can. cut: what `prepare.py --photo` made of the first one.
    Several of them change every `each` seconds: a burst that is flicked through."""

    def __init__(self, *paths: str | Path, cut: str | Path = "", each: float = .1) -> None:
        self.paths, self.cut_, self.each = paths, cut, each

    @functools.lru_cache(12)
    def _load(self, path) -> np.ndarray:
        img = cv2.imread(str(path), cv2.IMREAD_UNCHANGED if path == self.cut_ else cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError(f"{path}: this kind of picture cannot be read here, save it as JPG or PNG") if Path(path).is_file() else FileNotFoundError(path)
        if path == self.cut_ and img.shape[2:] != (4,):
            raise ValueError(f"{path}: nobody is cut out of it, it has no transparent ground; prepare.py --photo makes such a file")
        k = min(1, 2600 / max(img.shape[:2]))  # sharp enough for a 2K film, and small enough to be drawn quickly
        img = (cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else img).astype(np.float32) / 255
        return img if path != self.cut_ else np.dstack([img[..., :3] * img[..., 3:], img[..., 3]])

    def frame(self, n: int) -> np.ndarray:
        return self._load(self.paths[int(n / FPS / self.each + 1e-6) % len(self.paths)])

    def cut(self, n: int) -> np.ndarray:
        if not self.cut_:
            raise ValueError(f"{self.paths[0]}: this scene needs the person cut out (prepare.py --photo)")
        return self._load(self.cut_)

    def plate(self, n: int) -> np.ndarray:
        img = self.frame(n)
        return fill(img, 1 - cv2.dilate(cv2.resize(self.cut(n)[..., 3], img.shape[1::-1]), np.ones((25, 25), np.uint8)))


def _near(img: np.ndarray, x: float, y: float) -> tuple[float, float]:
    """A way in pixels of the film, in pixels of this picture: footage in 4K and a small photo are framed like the others."""
    k = max(W / img.shape[1], H / img.shape[0])
    return x / k, y / k


def _n(foot, at, start: float | None, rate: float) -> int:
    """Which frame of the footage is seen: the one that is heard, or `start` and what follows (a picture over somebody's words)."""
    start = 0 if start is None and isinstance(foot, Photo) else start
    return round((at.s if start is None else start + at.u * rate) * FPS)


@functools.lru_cache(24)
def loose(path: str, size: int = 300, line: int = 13) -> np.ndarray:
    """A drawing with a transparent ground (PNG) as a sticker, `size` pixels along its longer side."""
    p = crop(picture(path))
    k = size / max(p.shape[:2])
    return sticker(cv2.resize(p, None, fx=k, fy=k, interpolation=cv2.INTER_AREA), line)


@dataclass(frozen=True)
class Style:
    """One design for one film. ink: letters and outlines; paper: the edge around letters; key: the word that counts.
    grounds: name -> (colour, second colour, "rays" or "dots"). top, bottom: between them the picture is seen, banners cover the rest."""
    font: str
    ink: str
    paper: str
    key: str
    grounds: dict[str, tuple[str, str, str]]
    top: int = 0
    bottom: int = H
    pulse: object = None  # a function of the film's second that jumps to 1 on every beat of the music and falls to 0: the grounds breathe with it

    def y(self, k: float) -> float:
        return self.top + k * (self.bottom - self.top)

    def beat(self, at) -> float:
        return self.pulse(at.t) if self.pulse else 0

    def shot(self, img: np.ndarray, zoom: float = 1.15, x: float = 0, y: float = -60, dy: float = 0, **more) -> np.ndarray:
        """A picture or a cut-out, framed for the space between the banners."""
        return view(img, zoom, *_near(img, x, y), dy=dy + self.y(.5) - H / 2, **more)

    def ground(self, name: str):
        a, b, kind = self.grounds[name]

        def draw(c, at):
            c[:] = rays(a, b, at.f, 13, y=int(self.y(.46))) if kind == "rays" else dots(a, b, beat=self.beat(at))
        return draw

    # ---------------------------------------------------------------- him

    def full(self, foot, zoom: float = 1.15, x: float = 0, y: float = -60, push: float = .012, start: float | None = None, rate: float = 1, front=None):
        """The footage as it is, coming a little nearer. start: another moment than the one that is heard, to show what he speaks of."""
        def draw(c, at):
            c[:] = self.shot(foot.frame(_n(foot, at, start, rate)), zoom + push * at.u, x, y)
            if front:
                front(c, at)
        return cued(draw, parts=(front,))

    def cover(self, foot, letters, said: tuple[float, ...] = (), x: float = 540, y: float = .53, pitch: float = 163, zoom: float = 1.05,
              px: float = 0, py: float = -60, start: float | None = None):
        """The first picture: himself and one upright line of big letters, there from the first frame. letters: a text, or a function that
        returns one sprite for each letter. said: the second of the footage at which each letter is said; it jumps a little then."""
        @functools.cache
        def made():
            if callable(letters):
                return letters()
            return [card(word(ch, self.font, 146, line=12, line_color=self.ink).sprite(), *([letters] if i == 0 else [])) for i, ch in enumerate(letters.replace("*", ""))]

        def draw(c, at):
            c[:] = self.shot(foot.frame(_n(foot, at, start, 1)), zoom + .015 * at.u, px, py)
            for i, s in enumerate(made()):
                t = since(at, said=said[i]) if i < len(said) else -1
                put(c, s, x, self.y(y) + pitch * (i - (len(made()) - 1) / 2), 1 + (.14 * math.exp(-9 * t) if t >= 0 else 0))
        return draw

    def stop(self, foot, second: float, name, ground: str = "joke", zoom: float = 1.15, x: float = 0, y: float = -60, side: int = 1, step: float = 190, flash: float = .7,
             low: float = .89):
        """The picture stops. He is cut out of it with scissors and steps aside, the picture stays behind him as a print, a paper note says
        `name` (a text, or a function that returns the note). side -1: he steps to the left. step: how far; two people who fill the picture need
        a smaller step (60) and a smaller `zoom` (1), or one of them is pushed out of it. flash 0: without the flash of a camera.
        low: how low the note hangs; in an advertisement the lower part is covered by buttons."""
        @functools.cache
        def made():
            n = round(second * FPS)
            still = self.shot(foot.frame(n), zoom, x, y)
            return photo_card(still[self.top:self.bottom]), scissors(self.shot(people(foot.cut(n)), zoom, x, y)), name() if callable(name) else note(name, self.font)

        def draw(c, at):
            print_, cut, note_ = made()
            k = out((at.u - .2) / .32)
            self.ground(ground)(c, at)
            put(c, print_, 540 - .45 * step * side * k, self.y(mix(.5, .52, k)), mix(1.42, .98, k), rot=-4 * side * k)
            over(c, view(cut, 1 + .02 * k, dx=step * side * k, dy=60 * k, rot=1.6 * side * k))
            t = at.u - .5
            if t > 0:
                put(c, note_, 540 - side * mix(960, 150, pop(t / .34, 1.2)), self.y(low), rot=mix(-18, -5, out(t / .4)), smear=(280 * (1 - out(t / .22)), 0))
            if at.u < .1:
                c[:] = mix(c, 1, flash * (1 - at.u / .1))
        return cued(draw, ("tick", -3, 0, None), ("paper", -8, .5, None))

    def cutout(self, foot, ground: str = "joke", behind=None, front=None, zoom: float = 1.28, x: float = 0, y: float = -60, edge: int = 14,
               trail: tuple[str, ...] = (), enter: bool = True, start: float | None = None, rate: float = 1, **place):
        """Only himself, with a white edge, on a ground of colour. behind: what stands between the ground and him; front: what lies over him.
        trail: colours of where he was a moment ago, for somebody who moves fast."""
        def draw(c, at):
            self.ground(ground)(c, at)
            if behind:
                behind(c, at)
            z = zoom * (mix(.9, 1, pop(at.u / .34, 1.3)) if enter else 1)
            n = _n(foot, at, start, rate)
            echoes(c, [self.shot(people(foot.cut(max(1, n - 3 * (len(trail) - i)))), z, x, y, **place) for i in range(len(trail))], list(trail))
            over(c, edged(self.shot(people(foot.cut(n)), z, x, y, **place), edge))
            if front:
                front(c, at)
        return cued(draw, parts=(behind, front))

    def voice(self, foot, label: str = "示意", louder: float | None = None, ground: str = "fact", loud: float = .5, **frame):
        """A sound that only others hear, as a voice print behind him: it is drawn, so the label says so.
        louder: the second of the footage at which he says how loud it is."""
        def behind(c, at):
            grown = smooth((since(at, said=louder) + .2) / .45) if louder is not None else 0
            voice_print(c, at.u, mix(loud, 1.1, grown) * out(at.u / .3), self.key, _light(self.key), int(self.y(.41)))

        return self.cutout(foot, ground, behind, self.label(label), **frame)

    # ---------------------------------------------------------------- words and cards

    def ask(self, *lines: str, ground: str = "ask"):
        """A question in a speech bubble; *marked* words in the key colour. Give it 2 s or more, see the reading time in docs/WORKFLOW.md."""
        def draw(c, at):
            self.ground(ground)(c, at)
            question(c, at.u, at.f, lines, self.font, ink=self.ink, key=self.key, beat=self.beat(at), y=self.y(.5))
        return cued(draw, ("pop", -9, .1, None))

    def label(self, text: str):
        """A short label in the upper left corner: the time of day, 示意."""
        def draw(c, at):
            s = pill(text, self.font, self.ink, self.paper)
            put(c, s, 40 + s.shape[1] / 2, self.y(.065), alpha=ramp(at.u, -.1, .1))
        return draw

    def letters(self, text: str, y: float = .1, size: int = 150, x: float = 540, color: str = "", after: float = 0, said: float | None = None,
                rot: float = 0, width: float = 1000):
        """Big letters that jump in one after the other."""
        def draw(c, at):
            t = since(at, after, said)
            if t >= 0:
                n = fit(text, self.font, size, width, line=12)
                word(text, self.font, n, color or self.ink, mark=self.key, line=12, line_color=self.paper).draw(c, x, self.y(y), one_by_one(t, 0, .035), rot=rot)
        return cued(draw, ("pop", -9, after, said))

    def drop(self, sprite, x: float, y: float, after: float = .1, said: float | None = None, scale: float = 1, rot: float = 0, stays: float = 99, size: int = 300):
        """A sticker (a file or a sprite) that jumps in, at the word it shows. One at a time, never over his face."""
        def draw(c, at):
            t = since(at, after, said)
            k = pop(t / .25) * (1 - into((t - stays) / .2))
            if t > 0 and k > .02:
                put(c, loose(str(sprite), size) if isinstance(sprite, (str, Path)) else sprite, x, self.y(y), scale * k, rot)
        return cued(draw, ("pop", -9, after, said))

    def room(self, foot, second: float, w: int = 850, h: int = 1160):
        """A print of his own room without him, out of focus: `behind` a cut-out he seems to step out of his picture."""
        @functools.cache
        def made():
            return photo_card(blur(self.shot(foot.plate(round(second * FPS)), 1.02)[self.top:self.bottom], 7), w, h)

        def draw(c, at):
            e = out(at.u / .34, 4)
            put(c, made(), 540, self.y(.52), mix(1.38, 1, e), rot=-3 * e)
        return draw

    def prints(self, *photos, ground: str = "calm", every: float = 1.2, said: tuple[float, ...] = (), x: tuple[float, ...] = (), w: int = 820, h: int = 1000):
        """Photos of his life as prints, laid on each other one after the other. x: for each photo, how far to the right the part lies that
        is seen of it, in pixels of the film; a wide photo is cut to its middle otherwise."""
        said, x = _times(said, len(photos)), _times(x, len(photos), 0)

        def draw(c, at):
            self.ground(ground)(c, at)
            for i, photo in enumerate(photos):
                t = since(at, every * i, said[i])
                if t >= 0 or i == 0:
                    k = 1 if i == 0 else out(t / .3)
                    put(c, _print(photo, w, h, x[i]), 540 + (-14, 18, -6, 10)[i % 4], self.y(.5) + 900 * (1 - k), mix(1.2, 1, k) + .008 * max(0, t), rot=(-2.5, 3, -1, 2)[i % 4] + 9 * (1 - k))
        return cued(draw, *_each("paper", -8, len(photos), 0, every, said))

    def pages(self, *sheets: tuple[str, ...], said: tuple[float, ...] = (), every: float = .8, closing: str = "", ground: str = "fact", color: str = ""):
        """Sheets one after the other, then all of them side by side: days, times, steps. A sheet is (head, line, line).
        closing: a line under all of them, only where nobody speaks (it stands where the captions are)."""
        color, said = color or self.key, _times(said, len(sheets))

        def draw(c, at):
            self.ground(ground)(c, at)
            ages = [since(at, every * i - .1, said[i] if i else None) for i in range(len(sheets))]  # the first one is there at once
            back, middle, turn = smooth((ages[-1] - .8) / .7), (len(sheets) - 1) / 2, 3 * (1 - smooth(at.u / 2))
            along = 720 * (sum(smooth((a + .15) / .5) for a in ages[1:]) - middle)
            z = mix(150, min(150, 1500 * (1 - (720 * middle + 350) / 520)), back)  # far enough to see all of them
            cam = Camera(mix(along, 0, back) - (1500 - z) * math.tan(math.radians(turn)), 0, z, yaw=turn)
            for i, (age, sheet) in enumerate(zip(ages, sheets)):
                if age > 0:
                    cam.layer(c, page(sheet[0], tuple(sheet[1:]), self.font, color, self.ink), min(1, age / .1), x=720 * (i - middle),
                              y=self.y(.42) - H / 2 + 400 * (1 - pop(age / .3, 1.2)), yaw=-60 * (1 - out(age / .3)))
            if closing and ages[-1] > .8:
                self.letters(closing, .78, 130, after=at.u - ages[-1] + .8)(c, at)
        return cued(draw, *_each("paper", -8, len(sheets), 0, every, said))

    def versus(self, left: tuple[str, ...], right: tuple[str, ...], title: str, foot=None, after: tuple[float, float] = (-.1, .4), said: tuple[float, ...] = (),
               ground: str = "fact", **frame):
        """Two sheets side by side, each (head, line, line), with him in front: his own experience of two things of the same kind."""
        said = _times(said, 2)

        def draw(c, at):
            self.ground(ground)(c, at)
            word(title, self.font, fit(title, self.font, 68, 960), self.ink).draw(c, 540, self.y(.037), alpha=ramp(at.u, -.1, .1))
            for i, (x, sheet, color, turn) in enumerate(((280, left, self.ink, -2), (800, right, self.key, 2))):
                t = since(at, after[i], said[i])
                if t > 0:
                    k = pop(t / .32, 1.2)
                    put(c, page(sheet[0], tuple(sheet[1:]), self.font, color, self.ink, 500, 560), x, self.y(.32) + 60 * (1 - k), .96 * k, turn)
            if foot:
                place = {"zoom": .8, "y": -150, "dy": 205, **frame}
                over(c, edged(self.shot(people(foot.cut(_n(foot, at, None, 1))), **place)))
        return cued(draw, *(("paper", -8, after[i] + .1, said[i]) for i in (0, 1)))

    def chat(self, *lines: tuple[str, str], said: tuple[float, ...] = (), every: float = 1.1, ground: str = "calm"):
        """A conversation drawn again, one bubble after the other: (who, words); "me" stands on the right. A real screenshot shows names: docs/INTERVIEW-REELS.md §7."""
        said = _times(said, len(lines))

        def draw(c, at):
            self.ground(ground)(c, at)
            for i, (who, text) in enumerate(lines):
                t = since(at, every * i - .1, said[i] if i else None)
                if t > 0:
                    mine, k = who == "me", pop(t / .28, 1.3)
                    s = pill(text, self.font, self.ink if mine else "#FFFFFF", self.paper if mine else self.ink, fit(text, self.font, 78, 800))
                    put(c, s, W - 50 - s.shape[1] / 2 if mine else 50 + s.shape[1] / 2, self.y(.12 + .13 * i), k)
        return cued(draw, *_each("pop", -9, len(lines), 0, every, said))

    def steps(self, foot, *texts: str, said: tuple[float, ...] = (), every: float = .8, ground: str = "calm", zoom: float = 1.1, x: float = 0, y: float = -60):
        """What to do, one numbered pill after the other; he himself is on the screen of a phone. Up to four characters each: two in a row.
        There is room for three rows."""
        two, said = all(fit(text, self.font, 78, 320) == 78 for text in texts), _times(said, len(texts))
        rows = (len(texts) + 1) // 2 if two else len(texts)
        if rows > 3:
            raise ValueError(f"{len(texts)} steps do not fit over the phone: fewer, shorter (up to four characters: two in a row), or in two pictures")

        def draw(c, at):
            self.ground(ground)(c, at)
            k = out(at.u / .32)
            img = foot.frame(_n(foot, at, None, 1))
            screen = view(img, zoom, *_near(img, x, y), size=(640, 1000))
            put(c, phone(screen, self.ink), 540, self.y(.665 if rows > 2 else .6) + 500 * (1 - k), .78 if rows > 2 else .9, rot=-3 * k)
            for i, text in enumerate(texts):
                t = since(at, .3 + every * i, said[i])
                if t > 0:
                    alone = not two or i == len(texts) - 1 and i % 2 == 0  # an odd one stands in the middle of its row
                    put(c, step(str(i + 1), text, self.font, self.ink, self.key, self.paper), 540 if alone else 279 + 522 * (i % 2), self.y(.075 + .11 * (i // 2 if two else i)), pop(t / .3, 1.4))
        return cued(draw, *(("pop", -9, .3 + every * i, said[i]) for i in range(len(texts))))


def _times(given: tuple[float, ...], n: int, else_: float | None = None) -> tuple[float | None, ...]:
    """One number for each of n things, or none at all."""
    if given and len(given) != n:
        raise ValueError(f"{len(given)} numbers for {n} things: {given}")
    return tuple(given) or (else_,) * n


def _each(name: str, db: float, n: int, after: float, every: float, said: tuple[float | None, ...]) -> list[tuple[str, float, float, float | None]]:
    """The same sound for things that come one after the other; the first one is there at once."""
    return [(name, db, after + every * i, said[i] if i else None) for i in range(n)]


def _light(color: str) -> str:
    """The same colour, half way to white."""
    return "#%02X%02X%02X" % tuple(int(round((v + 1) / 2 * 255)) for v in bgr(color)[::-1])


@functools.lru_cache(8)
def _print(photo, w: int, h: int, x: float) -> np.ndarray:
    return photo_card(photo.frame(0), w, h, x=x)


@functools.lru_cache(8)
def pill(text: str, font_: str, fill_: str, ink: str, size: int = 48) -> Card:
    """A short label on a rounded strip."""
    line = word(text, font_, size, ink).sprite()
    s = rounded(line.shape[1] + 40, int(size * 1.9), int(size * .95), fill_)
    return card(put(s, line, s.shape[1] / 2, s.shape[0] / 2 - 2), text)
