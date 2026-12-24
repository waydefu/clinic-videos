"""A film as a list of pieces: what is heard, for how long, and what is seen. The picture, the rolling captions, the music and the
edit file for `reel render` are all made from this one list, so they cannot drift apart. example.py is a film to copy.

    film = Film(speed=1.25)
    film.hold("q1", 2.4, ask_first, why="...")                 # nobody speaks: a card, an animation, a pause
    film.say("wake", "talk", 2.7, 3.8, wake, why="...")        # seconds 2.7 to 3.8 of the working file, at the film's speed
    film.hold("rest", .3, why="...")                           # no picture given: the one before goes on
    film.captions("captions.csv")

A picture is a function draw(c, at) that draws on the canvas c. `at` tells the time: at.u seconds since this picture began,
at.s second of the footage, at.t second of the film, at.f frame of the film, at.left seconds until the next picture, at.id.
"""
from __future__ import annotations

import hashlib
import re
import tempfile
import types
import wave
from dataclasses import dataclass

from looks import *
from sounds import SOUNDS

import reel  # fxkit has put the folder on the path
import reel_checks
import reel_timeline


@dataclass
class Piece:
    id: str
    why: str
    section: str
    at: int  # first frame of the film, and how many
    n: int
    draw: object
    since: int  # the frame at which this picture began
    s: float  # second of the footage at frame `at`, and how fast it runs there
    rate: float
    src: str = ""  # while somebody speaks: the working file, its first frame and the one after the last
    a: int = 0
    b: int = 0
    take: int = -1  # pieces of one uncut stretch of speech have the same number
    gain: float | None = None
    fresh: bool = False
    bare: bool = False
    small: bool = False
    melt: float = 0
    whip: tuple[float, float] | None = None


def _sound(path: str | Path, rate: int, filters: str = "anull") -> np.ndarray:
    if not Path(path).is_file():
        raise FileNotFoundError(f"{path}: no such file")
    p = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-vn", "-ac", "1", "-ar", str(rate), "-af", filters, "-f", "f32le", "-"], check=True, capture_output=True)
    return np.frombuffer(p.stdout, np.float32)


def _steps(x: np.ndarray, n: int) -> np.ndarray:
    """Level in dB of every n samples."""
    return 10 * np.log10((x[:len(x) // n * n].reshape(-1, n) ** 2).mean(1) + 1e-9)


def _moved(old: Path, plan: list[str]) -> list[int]:
    """The frames that were drawn for another moment, picture or caption than the list gives them now."""
    was = json.loads(old.read_text())
    return [f for f, x in enumerate(plan) if f >= len(was) or was[f] != x]


def _own_rise(folder: Path, music: list[dict]) -> list[dict]:
    """`reel render` makes every part of the music equally loud. The parts of one song (`Film.song`) get back how much louder or softer
    than the whole each of them is, or a song that grows would be flat and jump where one part ends."""
    with tempfile.TemporaryDirectory() as tmp:
        @functools.cache
        def loud(file: str, at: float, sec: float) -> float:
            sound = reel_timeline.decode(["-vn", "-ss", str(at), "-i", str(folder / file)], f"[0:a:0]{reel_timeline.STEREO}", round(sec * 48000), Path(tmp))
            return reel_timeline.loudness(sound, Path(tmp))
        got = []
        for x in music:
            x, whole = {k: v for k, v in x.items() if k != "whole"}, x.get("whole")
            if whole and abs(whole[1] - (sec := round(x["until"] - x["at"], 3))) > .01 and math.isfinite(own := loud(x["file"], x["in"], sec) - loud(x["file"], *whole)):
                x["gain_db"] = round(min(20, max(-30, x["gain_db"] + own)), 1)
            got.append(x)
    return got


def empty_room(footage: str | Path, to: Path, seconds: float) -> tuple[float, float]:
    """The sound of the room when nobody makes one: the quietest stretch of the footage (.4 to 3 s), repeated without a seam. Returns where it was."""
    x = _sound(footage, 48000)
    db = _steps(x, 2400)
    db[db < -85] = 0  # nothing at all is not the sound of a room
    loudest = {k: np.lib.stride_tricks.sliding_window_view(db, k).max(1) for k in (60, 40, 20, 8) if len(db) >= k}
    k = next((k for k, v in loudest.items() if v.min() < loudest[8].min() + 6), 0)
    if not k or loudest[k].min() > -35:
        raise ValueError(f"{Path(footage).name}: no quiet moment found, so nothing lies under the pauses: let music go on there")
    at = int(loudest[k].argmin()) * 2400
    part, cross = x[at:at + k * 2400].astype(np.float64), k * 600
    part[:cross] *= (up := np.sin(np.linspace(0, np.pi / 2, cross)))
    part[-cross:] *= up[::-1]
    out_ = np.zeros(int(seconds * 48000) + 3 * len(part))
    for i in range(0, len(out_) - len(part), len(part) - cross):
        out_[i:i + len(part)] += part
    to.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(to), "wb") as w:
        w.setparams((1, 2, 48000, 0, "NONE", ""))
        w.writeframes((np.clip(out_[cross:cross + int(seconds * 48000)], -1, 1) * 32767).astype("<i2").tobytes())
    return at / 48000, (at + k * 2400) / 48000


def _span(x: str | tuple[float, float], end: float) -> tuple[float, float]:
    try:
        a, b = map(float, x.split("-") if isinstance(x, str) else x)
    except ValueError:
        a = b = -1
    if not 0 <= a < min(b, end):
        raise ValueError(f"{x}: write from-to in seconds of the film, 3.5-5 for example; it is {end:.2f}s long")
    return a, b


def _one_row(text: str) -> str:
    """｜ breaks a line only where `reel render` writes the captions; between two words of English it was the space as well."""
    return re.sub(r"(?<=[A-Za-z0-9.,!?'*])｜(?=\*?[A-Za-z0-9])", " ", text).replace("｜", "")


class Film:
    def __init__(self, speed: float = 1) -> None:
        """speed: how much faster everybody speaks, at the same pitch. Cards, pauses and animations keep their own time."""
        self.speed, self.n = speed, 0
        self.pieces: list[Piece] = []
        self.T: dict[str, float] = {}  # second of the film at which a piece begins
        self.said: list[dict] = []
        self.voice: dict[tuple[str, float], tuple[float, float]] = {}
        self.rolling: list[tuple[float, float, float, str, str]] = []
        self._take = None

    # ---------------------------------------------------------------- the list

    def say(self, id: str, src: str, a: float, b: float, draw=None, why: str = "", section: str = "body", speed: float | None = None, **more) -> None:
        """Seconds a to b of the working file `src` are heard: somebody speaks, or (with speed=1) a sound of its own, like steps or a door.

        gain: dB for the whole piece (otherwise `edit` levels every sentence). See `hold` for the rest."""
        first, last, speed = reel.to_frame(a), reel.to_frame(b), speed or self.speed
        take = self._take if self._take and self._take[:3] == (src, first, speed) else (src, first, speed, first, self.n)
        n = take[4] + reel.to_frame((last - take[3]) / speed / FPS) - self.n  # words that go on are one take, see `_seen`
        self._add(id, why, section, draw, n, first / FPS, speed, src=src, a=first, b=last, take=take[4], **more)
        self._take = (src, last, speed, *take[3:])

    def hold(self, id: str, sec: float, draw=None, why: str = "", section: str = "body", rate: float | None = None, **more) -> None:
        """Nobody speaks for `sec` seconds: a card, an animation, a pause. `edit(room=...)` lays the sound of the empty room under it.

        rate: how fast the person goes on moving when the picture before goes on (0: stands still), so that he does not begin to speak.
        fresh: the caption before goes away. bare: nothing of `top` is drawn over it (no banner). small: it needs the small print (for `top`: at.piece.small).
        melt: the picture before turns into this one during its last `melt` seconds (at.u is below 0 then). whip: (dx, dy) movement blur across the cut."""
        before = self.pieces[-1] if self.pieces else None
        s = before.s + before.n / FPS * before.rate if before else 0
        self._add(id, why, section, draw, reel.to_frame(sec), s, before.rate if rate is None and before else rate or 0, **more)
        self._take = None

    def _add(self, id: str, why: str, section: str, draw, n: int, s: float, rate: float, **more) -> None:
        if id in self.T:
            raise ValueError(f'two pieces are called "{id}"')
        if n < 1 or not why:
            raise ValueError(f'"{id}": a piece needs a reason (why) and at least one frame')
        if draw is None and not self.pieces:
            raise ValueError(f'"{id}": the first piece needs a picture')
        last = self.pieces[-1] if draw is None else None
        if last:  # the same picture, so the same rules for it
            more = {"bare": last.bare, "small": last.small, **more}
        self.T[id] = self.n / FPS
        self.pieces.append(Piece(id, why, section, self.n, n, draw or last.draw, last.since if last else self.n, s, rate, **more))
        self.n += n

    def on(self, id: str, second: float) -> float:
        """The second of the film at which this second of the footage is heard in piece `id`: for a sound or a word on a picture."""
        p = next((p for p in self.pieces if p.id == id), None)
        if not p or not p.src:
            raise ValueError(f'"{id}": ' + ("nobody speaks there" if p else "there is no piece with this name"))
        if not p.a - 1 <= second * FPS <= p.b + 1:
            raise ValueError(f'"{id}": second {second:g} of the footage is not heard there, only {p.a / FPS:.2f} to {p.b / FPS:.2f}')
        return self._heard(p, second)

    def _heard(self, p: Piece, second: float) -> float:
        return p.at / FPS + (second - p.a / FPS) / p.rate

    def cues(self, *only: str) -> list[tuple[str, float, float]]:
        """The sounds that the pictures bring along (scenes.py) and a whoosh for every whip, ready for `sfx` in `edit`: they follow the list,
        whatever its pieces are called. only: the names that are wanted; a quiet film takes "paper"."""
        got = [("whoosh", p.at / FPS - .14, -11) for p in self.pieces if p.whip]
        for p in self.pieces:
            same = [q for q in self.pieces if q.since == p.since]
            if p is same[0]:
                for name, db, after, said in getattr(p.draw, "cues", ()):
                    spoken = next((q for q in same if said is not None and q.a <= said * FPS < q.b), p)
                    t = p.at / FPS + after if said is None else max(p.at / FPS, self._heard(spoken, said))
                    if t < (end := (same[-1].at + same[-1].n) / FPS):
                        got.append((name, t, db))
                    else:
                        print(f'"{p.id}": what comes with "{name}" is never seen, its time is {t:.2f}s and the picture ends at {end:.2f}s', file=sys.stderr)
        return sorted((x for x in got if not only or x[0] in only), key=lambda x: x[1])

    def _seen(self, p: Piece, a: int) -> int:
        """The frame of the film for frame `a` of the footage, counted from the beginning of the take like `reel render` does."""
        first = next(q for q in self.pieces if q.take == p.take)
        return first.at + reel.to_frame((a - first.a) / p.rate / FPS)

    # ---------------------------------------------------------------- the picture

    def _at(self, i: int, f: int) -> types.SimpleNamespace:
        p = self.pieces[i]
        until = next((q.at for q in self.pieces[i + 1:] if q.since != p.since), self.n)
        return types.SimpleNamespace(u=(f - p.since) / FPS, s=p.s + (f - p.at) / FPS * p.rate, t=f / FPS, f=f, left=(until - f) / FPS, id=p.id, piece=p)

    def frame(self, f: int, top=None) -> np.ndarray:
        """Frame f of the film. top(c, at) draws what lies over every picture: the banner, the captions, the small print."""
        i = next((i for i, p in enumerate(self.pieces) if f < p.at + p.n), len(self.pieces) - 1)
        p, after = self.pieces[i], self.pieces[i + 1] if i + 1 < len(self.pieces) else None
        c = np.zeros((H, W, 3), np.float32)
        p.draw(c, self._at(i, f))
        for cut in (p, after):
            k = abs(f - cut.at + .5) if cut and cut.whip else 4
            if k < 4:
                c = drag(c, *(x * (1 - k / 4) for x in cut.whip))
        if top and not p.bare:
            top(c, self._at(i, f))
        if after and after.melt and (left := (after.at - f) / FPS) < after.melt:
            to = np.zeros_like(c)
            after.draw(to, self._at(i + 1, f))
            if top and not after.bare:
                top(to, self._at(i, f))
            c = mix(c, to, smooth(1 - left / after.melt))
        return c

    def _plan(self) -> list[str]:
        """What the list and the captions put on every frame, as short fingerprints: to see later which frames are something else."""
        got = []
        for i, p in enumerate(self.pieces):
            after = self.pieces[i + 1] if i + 1 < len(self.pieces) else p
            for f in range(p.at, p.at + p.n):
                at, lines = self._at(i, f), [x for x in self.rolling if x[0] <= f / FPS < x[2]]
                what = [f, p.id, round(at.u * FPS), round(at.s, 3), round(at.left * FPS), p.bare, p.small, p.whip, after.whip, after.melt, after.id, lines]
                got.append(hashlib.md5(json.dumps(what).encode()).hexdigest()[:8])
        return got

    def _made_of(self) -> str:
        """Fingerprint of the list and of the program that draws it: the film's own file, this kit, what else is not a package."""
        files = {f for m in list(sys.modules.values()) if (f := getattr(m, "__file__", None)) and f.endswith(".py") and not f.startswith((sys.prefix, sys.base_prefix))}
        return hashlib.sha256(b"".join([json.dumps(self._plan()).encode(), *(Path(f).read_bytes() for f in sorted(files))])).hexdigest()

    def draw(self, scene, path: str | Path, seconds: list[str | tuple[float, float]] = (), size: tuple[int, int] = (W, H), jobs: int = 0) -> None:
        """Draw the film with scene(t, f), a plain function of the film's own file, and write it as one working file.

        seconds: only these ("3.5-5"), after a change to what a picture looks like; the rest is taken from the film as it was drawn last. Frames where the
        list or the captions put something else now are found and drawn again too. A whole drawing that was stopped goes on where it was, unless
        the program has changed."""
        path, plan, old, seconds = Path(path), self._plan(), Path(path).with_suffix(".plan.json"), [_span(x, self.n / FPS) for x in seconds]
        parts = path.with_suffix(".parts")
        if seconds:
            if not (path.is_file() and old.is_file()):
                raise ValueError(f"{path}: there is no drawn film to take the other seconds from, draw all of it first")
            moved = _moved(old, plan)
            n = redo(path, [*seconds, *((f / FPS, (f + 1) / FPS) for f in moved)])
            print(f"{n} of {math.ceil(self.n / 20)} pieces are drawn again" + (f", {len(moved) / FPS:.1f}s because the list or the captions changed" if moved else ""), file=sys.stderr)
        else:
            made = self._made_of()
            if parts.is_dir() and (not (parts / "made_of").is_file() or (parts / "made_of").read_text() != made):
                shutil.rmtree(parts)
            parts.mkdir(parents=True, exist_ok=True)
            (parts / "made_of").write_text(made)
        render(scene, 0, self.n, path, size, jobs or os.cpu_count() or 4)
        old.write_text(json.dumps(plan))

    # ---------------------------------------------------------------- captions

    def captions(self, path: str | Path) -> None:
        """Take the lines of the caption table (what `reel transcribe` writes) that are heard in this film.
        A line stays until the line after the next one begins, so it can be read twice as long as it is spoken."""
        self.said, self.rolling, run = reel_timeline.read_captions(Path(path)), [], []

        def close(end: float) -> None:
            starts = [t for t, _ in run] + [end, end]
            self.rolling += [(t, starts[i + 1], starts[i + 2], _one_row(line["text"]), line["style"]) for i, (t, line) in enumerate(run)]
            run.clear()
        for p in self.pieces:
            if p.fresh:
                close(p.at / FPS)
            for line in self._lines(p):
                if not run or run[-1][1] is not line:  # else it goes on from the piece before
                    run.append((max(p.at / FPS, self._heard(p, line["in"])), line))
        close(self.n / FPS)
        if wide := [x for *_, x, _ in self.rolling if reel_checks.text_width(x.replace("*", "")) > 14]:
            print(f"{path}: make two rows of the table out of each of these, they are wider than 14 characters and would be drawn smaller "
                  f"(｜ breaks no line in a drawn film): {'; '.join(wide)}", file=sys.stderr)

    def _lines(self, p: Piece) -> list[dict]:
        """The lines heard in this piece. The same rule as in `reel render`: a line of which less than half is left does not count."""
        i = j = self.pieces.index(p)
        while i and self.pieces[i - 1].src == p.src:
            i -= 1
        while j + 1 < len(self.pieces) and self.pieces[j + 1].src == p.src:
            j += 1

        def heard(x: dict) -> float:
            return sum(max(0, min(x["out"], q.b / FPS) - max(x["in"], q.a / FPS)) for q in self.pieces[i:j + 1])
        return [x for x in self._touched(p) if heard(x) >= (x["out"] - x["in"]) / 2]

    def _touched(self, p: Piece) -> list[dict]:
        return [x for x in self.said if x["src"] == p.src and x["in"] < (p.b - 1) / FPS and (p.a + 1) / FPS < x["out"]]

    def roll(self, c: np.ndarray, t: float, font_: str, size: int = 76, y: float = 1296, up: float = 104, colors: dict[str, str] | None = None,
             key: str = "#FFD154", line: int = 7, line_color: str = "#1F4A38", width: float = 1000) -> None:
        """The line that is spoken, large; the line before it above it, smaller. colors: one for each `style` of the caption table,
        so that two people who are interviewed together can be told apart."""
        colors = {"say": "#FFFFFF", "ask": "#C8F5E4", **(colors or {})}
        for a, b, end, text, who in self.rolling:
            if a <= t < end:
                gone, age = out((t - b) / .16), t - a + (0 if t > .1 else .1)
                n = fit(text, font_, size, width, line=line, line_color=line_color)
                word(text, font_, n, colors.get(who, colors["say"]), mark=key, line=line, line_color=line_color).draw(
                    c, 540, y - up * gone + 12 * (1 - out(age / .15)), scale=mix(1, .8, gone), alpha=clamp((age + .03) / .1) * mix(1, .82, gone))

    # ---------------------------------------------------------------- sound

    def levels(self, files: dict[str, str | Path], target: float = -21, low: float = -4, high: float = 17) -> dict[tuple[str, float], float]:
        """The gain in dB that brings every line to the same level: the loudest third of its 50 ms steps, 250 to 5000 Hz.
        Where its voice begins and ends is kept too: the table often counts the quiet before a sentence with it."""
        got = {}
        for src, path in files.items():
            x = _sound(path, 16000, "highpass=f=250,lowpass=f=5000")
            for line in self.said:
                if line["src"] == src and len(part := x[int(line["in"] * 16000):int(line["out"] * 16000)]) >= 800:
                    db = _steps(part, 800)
                    level = np.sort(db)[-max(3, len(db) * 3 // 10):].mean()
                    voice = np.flatnonzero(db > level - 12)
                    self.voice[src, line["in"]] = line["in"] + voice[0] * .05, line["in"] + (voice[-1] + 1) * .05
                    got[src, line["in"]] = round(float(np.clip(target - level, low, high)) * 2) / 2
        return got

    def _cuts(self, p: Piece, gains: dict[tuple[str, float], float]) -> list[tuple[int, float]]:
        """(frame of the footage, gain): the picture is one piece, the sound is cut only where its level changes. A line has a level of its own
        where its voice is heard, not in the quiet that the table counts with it; five frames or less go with their neighbour."""
        if p.gain is not None:
            return [(p.a, p.gain)]
        got: list[tuple[int, float]] = []
        for x in self._touched(p):
            key, a = (x["src"], x["in"]), reel.to_frame(x["in"]) if got else p.a
            first, last = self.voice.get(key, (x["in"], x["out"]))
            if not (first < (p.b - 1) / FPS and (p.a + 1) / FPS < last):
                continue
            if got and self._seen(p, a) - self._seen(p, got[-1][0]) <= 5:
                a = got.pop()[0]
            if not got or abs(got[-1][1] - gains.get(key, 0)) >= 1.5 and p.at + p.n - self._seen(p, a) > 5:
                got.append((a, gains.get(key, 0)))
        return got or [(p.a, next((gains.get((x["src"], x["in"]), 0) for x in self._touched(p)), 0))]

    def song(self, file: str, license: str, a: float, b: float, second: float, up: float = 5, fade: tuple[float, float] = (.03, .8),
             soft: dict[str, float] | None = None, cross: float = .16) -> list[dict]:
        """Music from second a to b of the film; `second` of the song is heard at a. Where nobody speaks it is `up` dB louder;
        soft: dB for single pieces. Choose a and `second` so that a first beat falls on the moment that counts.
        Its own rise and fall stay: `whole` tells `edit` which part of the song the pieces belong to."""
        steps: list[list[float]] = []
        for p in self.pieces:
            g = (soft or {}).get(p.id, 0 if p.src else up)
            if (p.at + p.n) / FPS > a and p.at / FPS < b and (not steps or steps[-1][1] != g):
                steps.append([max(a, p.at / FPS), g])
        parts = []
        for i, (start, g) in enumerate(steps):
            head, tail = i == 0, i == len(steps) - 1
            x, y = start - (0 if head else cross / 2), b if tail else steps[i + 1][0] + cross / 2
            parts.append({"file": file, "license": license, "in": round(second + x - a, 3), "at": round(x, 3), "until": round(y, 3), "gain_db": g,
                          "fade_in": fade[0] if head else cross, "fade_out": fade[1] if tail else cross, "whole": (round(second, 3), round(b - a, 3))})
        return parts

    # ---------------------------------------------------------------- the edit file

    def rough(self, path: str | Path, sources: dict[str, str], brand: str, captions: str = "", top=None, sounds: str = "sfx", room: str = "",
              version: int = 1, **more) -> Path:
        """The same list before anything is drawn: the footage as it is with its captions, to hear whether the words and the joints are right.
        A pause goes on in the footage. A card or an animation is one still of the drawn picture, or only its reason in letters as long as
        the footage it needs is not prepared."""
        path, stills = Path(path), Path(path).parent / "work/rough" / Path(path).stem
        stills.mkdir(parents=True, exist_ok=True)
        # a copy of the brand: the small print is only drawn later, and a second interviewee's colour is only known in `roll`
        look, home = json.loads((path.parent / brand).read_text(encoding="utf-8")), (path.parent / brand).parent
        letters = home / look["fonts"][look["text"]["say"]["font"]]["path"]
        for x in [*look["fonts"].values(), *([look["frame"]] if look.get("frame", {}).get("image") else [])]:
            k = "path" if "path" in x else "image"
            x[k] = os.path.relpath(home / x[k], stills)
        for name in ("key", *(x["style"] for x in self.said)):
            look["text"].setdefault(name, look["text"]["say"])
        look.get("checks", {}).pop("required_text", None)
        (stills / "brand.json").write_text(json.dumps(look, ensure_ascii=False, indent=1), encoding="utf-8")
        listed = {k: {"path": v} for k, v in sources.items()}
        items, _ = self._items(path, sources)
        spoken = None
        for p in self.pieces:
            if p.src:
                spoken = p
                continue
            item = next(x for x in items if x["id"] == p.id)
            if spoken and spoken.since == p.since:  # he only stops speaking
                a = min(spoken.b, reel.to_frame(reel.probe(path.parent / sources[spoken.src])["video"]["duration"]) - p.n)
                if a >= 0:  # else the footage is shorter than the pause
                    item |= {"src": spoken.src, "in": round(a / FPS, 4), "out": round((a + p.n) / FPS, 4)}
                    continue
            for k in ("src", "in", "out", "speed", "audio"):
                del item[k]
            item["frames"] = p.n
            try:
                still = self.frame(p.at + int(.6 * p.n), top)
            except FileNotFoundError:
                still = np.full((H, W, 3), .8, np.float32)
                for i in range(0, len(p.why), 12):
                    word(p.why[i:i + 12], str(letters), 76, INK).draw(still, 540, 800 + 8 * i)
            cv2.imwrite(str(stills / f"{p.id}.png"), (np.clip(still, 0, 1) * 255 + .5).astype(np.uint8))
            listed["still_" + p.id] = {"path": f"work/rough/{path.stem}/{p.id}.png", "made_by": "tools/fx"}
            item |= {"type": "still", "src": "still_" + p.id}
        for item in items:
            item["full"] = item["type"] != "clip"  # over the footage the frame of the brand is drawn
        more = {"qc_allow": [{"check": "repeated_shots", "why": "粗剪：停頓的時候先讓他的畫面繼續"}], **more}
        return self._save(path, items, listed, version, f"work/rough/{path.stem}/brand.json", {"mode": "generate", "file": captions} if captions else {"mode": "none"},
                          [], more, self._room(path, items, listed, sources, sounds, room))

    def edit(self, path: str | Path, picture: str, sources: dict[str, str], brand: str, captions: str, shown: str, music: list[dict] = (),
             sfx: list[tuple[str, float, float]] = (), sounds: str = "sfx", room: str = "", version: int = 1, own: dict[str, str] | None = None, **more) -> Path:
        """Write the edit file and let `reel render` read it: it has to count the same frames.

        All paths are relative to the edit file. picture: the drawn film; sources: name of the footage -> working file;
        sfx: (name of a file in the folder `sounds`, second of the film, gain in dB); own: where the files come from that sounds.py did not
        make, {"door": "own recording"}; room: name of the footage whose quietest moment is laid under every piece where nobody speaks;
        more: other fields of the file (changes, output, ...)."""
        path = Path(path)
        drawn = (path.parent / picture).with_suffix(".plan.json")
        if drawn.is_file() and (moved := _moved(drawn, self._plan())):
            raise ValueError(f"{picture} is no longer what the list says from {moved[0] / FPS:.2f}s on: draw it again")
        listed = {k: {"path": v} for k, v in sources.items()} | {"fx": {"path": picture, "made_by": "tools/fx"}}
        items, cover = self._items(path, sources)
        songs, room_ = [], self._room(path, items, listed, sources, sounds, room)
        for x in _own_rise(path.parent, music):
            name = "m_" + Path(x["file"]).stem
            listed[name] = {"path": x["file"], "license": x["license"]}
            songs.append({"src": name, **{k: v for k, v in x.items() if k not in ("file", "license")}})
        license_ = dict.fromkeys((f.__name__ for f in SOUNDS), "自製合成音（tools/fx/sounds.py）") | (own or {})
        for name, t, _ in sfx:
            if name not in license_:
                raise ValueError(f'{sounds}/{name}.wav is not made by sounds.py: say where it comes from, own={{"{name}": "..."}}')
            if t >= self.n / FPS:
                raise ValueError(f'the sound "{name}" at {t:.2f}s begins after the end of the film, {self.n / FPS:.2f}s')
            listed["s_" + name] = {"path": f"{sounds}/{name}.wav", "license": license_[name]}
        effects = room_ + [{"src": "s_" + n, "at": round(max(0, t), 3), "gain_db": g} for n, t, g in sorted(sfx, key=lambda x: x[1])]
        self._save(path, items, listed, version, brand, {"mode": "burned_in_source", "shown": shown, "file": captions}, songs, {"cover": cover, **more}, effects)
        if wrong := [p["item"] for p in reel_timeline.Timeline(path).pieces if p["src"]["name"] != "fx" or p["first"] != p["start"]]:
            raise RuntimeError(f"{path.name}: other pictures than the drawn ones in {wrong}")
        return path

    def _items(self, path: Path, sources: dict[str, str]) -> tuple[list[dict], list[dict]]:
        """The sequence of the edit file, and the covers that lay the drawn film over the footage."""
        gains, items, cover = self.levels({k: path.parent / v for k, v in sources.items()}), [], []
        for p in self.pieces:
            common, at = {"section": p.section, "type": "clip", "full": True, "why": p.why}, p.at / FPS
            if p.src:
                cuts = self._cuts(p, gains)
                for k, ((a, g), b) in enumerate(zip(cuts, [c[0] for c in cuts[1:]] + [p.b])):
                    id_, start = p.id + (f"_{k + 1}" if k else ""), self._seen(p, a)
                    items.append({"id": id_, **common, "src": p.src, "in": round(a / FPS, 4), "out": round(b / FPS, 4), "speed": p.rate, "audio": {"gain_db": g}})
                    cover.append({"src": "fx", "in": round(start / FPS, 4), "over": {"item": id_, "from": round(a / FPS, 4), "to": round(b / FPS, 4)}, "why": "畫面全部由程式畫好"})
            else:
                items.append({"id": p.id, **common, "src": "fx", "in": round(at, 4), "out": round(at + p.n / FPS, 4), "speed": 1, "audio": {"mode": "mute"}})
        return items, cover

    def _room(self, path: Path, items: list[dict], listed: dict, sources: dict[str, str], sounds: str, room: str) -> list[dict]:
        """The sound of the empty room under every piece where nobody speaks."""
        if not room:
            return []
        if room not in sources:
            raise ValueError(f'room="{room}" is not one of the sources: {", ".join(sources)}')
        try:
            empty_room(path.parent / sources[room], path.parent / sounds / f"room.{path.stem}.wav", max([p.n for p in self.pieces if not p.src], default=0) / FPS + 1)
        except ValueError as e:  # footage that was cut and set to music already has no such moment
            print(e, file=sys.stderr)
            return []
        listed["room"] = {"path": f"{sounds}/room.{path.stem}.wav", "license": "這次訪談的現場聲"}
        g = float(np.median([x["audio"]["gain_db"] for x in items if "gain_db" in x.get("audio", {})] or [0]))
        return [{"src": "room", "at": round(p.at / FPS, 3), "sec": round(p.n / FPS, 3), "gain_db": g}
                for p in self.pieces if not p.src]

    def _save(self, path: Path, items: list[dict], listed: dict, version: int, brand: str, captions: dict, music: list[dict], more: dict, sfx: list[dict] = ()) -> Path:
        d = {"format": "clinic-videos/timeline@1", "version": version, "brand": brand, "output": {"speed": self.speed, **more.pop("output", {})},
             "sources": listed, "sequence": items, "audio": {"music": music, "sfx": list(sfx)}, "captions": captions, **more}
        path.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        if (n := reel_timeline.Timeline(path).frames) != self.n:
            raise RuntimeError(f"{path.name}: {n} frames instead of {self.n}")
        return path
