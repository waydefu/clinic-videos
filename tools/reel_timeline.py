"""reel render: make a film from an edit file (timeline.vNN.json) and a brand file (brand.json).

The formats are described in docs/TIMELINE.md. Order of work: check both files; make each piece of picture as its own
small file (kept in work/pieces, so a new version only makes what changed); build the sound; join, draw text, encode.
One ffmpeg runs at a time and none of them holds the whole film: memory is what runs out first on a phone.
"""
from __future__ import annotations

import array
import csv
import difflib
import hashlib
import io
import json
import math
import operator
import re
import shutil
import sys
import tempfile
import time
from collections.abc import Callable
from itertools import accumulate
from pathlib import Path

import reel
import reel_checks as rc
from reel import FF, FPS, TAG709, ReelError
from reel_fonts import Font, FontError
from reel_listen import plain

VERSION = 1  # part of the name of every kept piece: raise it when the same input would give another picture
W, H = reel.W, reel.H  # brand.json and the edit file count in 1080x1920 pixels, whatever size comes out
SPF = reel.SAMPLES_PER_FRAME
SECTIONS = ("hook", "body", "cta")
IMAGES = {".png", ".jpg", ".jpeg", ".webp"}
FOOTAGE = {".mov", ".mkv"}
# (left, top, right, bottom) of the area no app button or caption covers; sources in docs/QUALITY.md
SAFE = {"organic": (0, 0, W, H), "meta_ads": (65, 269, W - 65, H - 672), "youtube_ads": (48, 288, W - 192, H - 672)}
TO709 = "scale=out_color_matrix=bt709:out_range=tv:flags=bicubic+accurate_rnd+full_chroma_int"
# Words the medical advertising rules object to, or that often lead there (docs/MEDICAL-ADS-TW.md). A hit is for a
# person to judge; no hit does not mean the film is allowed.
RISKY = (r"保證|根治|痊癒|永不復發|一勞永逸|完全(?:改善|解決|消失)|百分之?百|100\s*[%％]|唯一|首例|首創|第一(?:名|品牌|家)|最(?:專業|好|佳|強|先進|安全|有效)"
         r"|權威|不會痛|無痛|零風險|沒有風險|無副作用|立即見效|馬上見效|幫你解決|術前|術後|前後對比|before|after"
         r"|優惠|折扣|特價|限時|免費|團購|買一送一|贈送")


def fail(where: str, what: str) -> ReelError:
    return ReelError(f"{where}: {what}")


def read_json(path: Path, kind: str) -> dict:
    try:
        data = json.loads(reel.read_text(path))
    except FileNotFoundError as e:
        raise ReelError(f"file not found: {path}") from e
    except ValueError as e:
        raise fail(str(path), f"not valid JSON: {e}") from e
    if not isinstance(data, dict) or data.get("format") != kind:
        raise fail(str(path), f'"format" must be "{kind}"')
    return data


def only(d: object, allowed: str, where: str) -> dict:
    """A misspelt field that is silently ignored is a wrong film."""
    if not isinstance(d, dict):
        raise fail(where, "must be an object { }")
    unknown = sorted(set(d) - set(allowed.split()) - {"note"})
    if unknown:
        raise fail(where, f"unknown field(s) {', '.join(unknown)}; known: {', '.join(allowed.split())}")
    return d


def number(d: dict, key: str, where: str, default: float | None = None, low: float = -math.inf,
           high: float = math.inf) -> float:
    v = d.get(key, default)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not low <= v <= high:
        limits = f" from {low:g} to {high:g}" if math.isfinite(low) and math.isfinite(high) else ""
        raise fail(where, f'"{key}" must be a number{limits}')
    return float(v)


def frames_of(d: dict, where: str) -> int:
    if ("frames" in d) == ("sec" in d):
        raise fail(where, 'give either "frames" or "sec"')
    n = reel.to_frame(number(d, "sec", where, low=0, high=600)) if "sec" in d else d["frames"]
    if isinstance(n, bool) or not isinstance(n, int) or n < 1:
        raise fail(where, "must last at least one frame")
    return n


def frames_until(clip: dict, frame: float) -> int:
    """Frames of the film from the start of a clip to this frame of its footage. Counted from the first frame of the take, so
    that joined clips do not round on their own and whatever lies on a clip ends exactly where the clip ends."""
    start, here = (reel.to_frame((f - clip["take"]["first"]) / clip["speed"] / FPS) for f in (clip["first"], frame))
    return here - start


# ---------------------------------------------------------------- brand

class Brand:
    def __init__(self, path: Path) -> None:
        self.path, d = path, read_json(path, "clinic-videos/brand@1")
        only(d, "format name fonts colors frame text audio checks rules", str(path))
        self.colors, self.fonts, self.licenses = {}, {}, {}
        for name, value in only(d.get("colors", {}), " ".join(d.get("colors", {})), "colors").items():
            if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(value)):
                raise fail(f"{path}: colors.{name}", 'write colours as "#RRGGBB"')
            self.colors[name] = value
        for name, f in d.get("fonts", {}).items():
            only(f, "path license", f"{path}: fonts.{name}")
            file = path.parent / str(f.get("path", ""))
            if not file.is_file():
                raise fail(f"{path}: fonts.{name}", f"file not found: {file}")
            try:
                self.fonts[name] = Font(file)
            except FontError as e:
                raise ReelError(str(e)) from e
            self.licenses[f"font {name}"] = f.get("license")
        self.styles = {}
        for name, s in d.get("text", {}).items():
            where = f"{path}: text.{name}"
            only(s, "font size color outline outline_px box italic x y y_ads fade max_width", where)
            if s.get("font") not in self.fonts:
                raise fail(where, f'"font" must be one of: {", ".join(self.fonts) or "(no fonts given)"}')
            for key in ("color", "outline", "box"):
                if key in s:
                    self.color(s[key], where)
            self.styles[name] = {"font": s["font"], "size": number(s, "size", where, low=10, high=600),
                                 "color": s.get("color", "#FFFFFF"), "outline": s.get("outline", "#000000"),
                                 "outline_px": number(s, "outline_px", where, 0, 0, 40), "box": s.get("box"),
                                 "italic": bool(s.get("italic")), "x": number(s, "x", where, W / 2, 0, W),
                                 "y": number(s, "y", where, H / 2, 0, H),
                                 "y_ads": number(s, "y_ads", where, s.get("y", H / 2), 0, H),
                                 "fade": number(s, "fade", where, 0.0, 0, 2),
                                 "max_width": number(s, "max_width", where, W - 80, 50, W)}
        f = only(d.get("frame", {}), "image content background", f"{path}: frame")
        self.frame = path.parent / f["image"] if f.get("image") else None
        if self.frame and not self.frame.is_file():
            raise fail(f"{path}: frame", f"file not found: {self.frame}")
        box = f.get("content", [0, 0, W, H])
        if not (isinstance(box, list) and len(box) == 4 and all(isinstance(v, int) for v in box)
                and box[0] >= 0 and box[1] >= 0 and box[2] > 1 and box[3] > 1 and box[0] + box[2] <= W and box[1] + box[3] <= H):
            raise fail(f"{path}: frame.content", "must be [x, y, width, height] in whole pixels, inside 1080x1920")
        self.box, self.background = box, self.color(f.get("background", "#000000"), f"{path}: frame")
        a = only(d.get("audio", {}), "music_below_db duck_db highpass_hz", f"{path}: audio")
        where = f"{path}: audio"
        self.below = number(a, "music_below_db", where, 16, 3, 60)
        self.duck = number(a, "duck_db", where, 3, 0, 30)
        self.highpass = number(a, "highpass_hz", where, 0, 0, 200)
        c = only(d.get("checks", {}), "max_same_picture_sec required_text avoid", f"{path}: checks")
        self.same = number(c, "max_same_picture_sec", f"{path}: checks", 6, 1, 600)
        self.required, self.avoid = c.get("required_text", []), c.get("avoid", [])
        if not all(isinstance(x, list) and all(isinstance(t, str) and t for t in x) for x in (self.required, self.avoid)):
            raise fail(f"{path}: checks", '"required_text" and "avoid" are lists of text')

    def color(self, name: str, where: str) -> str:
        value = self.colors.get(name, name)
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(value)):
            raise fail(where, f'colour "{name}" is not in "colors" and not "#RRGGBB"')
        return value


# ---------------------------------------------------------------- edit file

def read_shown(path: Path, frames: int) -> list[dict]:
    """What a drawing program wrote into its own footage: [{"text", "start", "end"}], seconds of the film."""
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise fail("captions.shown", f"{path.name}: {e}") from None
    if not isinstance(rows, list):
        raise fail("captions.shown", f"{path.name}: must be a list")
    out = []
    for n, r in enumerate(rows, 1):
        where = f"{path.name} row {n}"
        only(r, "text start end", where)
        if not isinstance(r.get("text"), str) or not r["text"].strip():
            raise fail(where, 'needs "text"')
        a, b = (reel.to_frame(number(r, k, where, low=0)) for k in ("start", "end"))
        if not a < b <= frames:
            raise fail(where, "ends before it starts, or after the film")
        out.append({"plain": [r["text"]], "start": a, "end": b, "where": where})
    return out


class Timeline:
    """The checked edit, with everything placed on whole frames of the film."""

    def __init__(self, path: Path, pin: bool = False) -> None:
        self.path, self.dir = path, path.parent
        d = read_json(path, "clinic-videos/timeline@1")
        only(d, "format case version parent changes brief brand output frame sources sequence cover overlays audio "
                "captions qc_allow", str(path))
        name = re.fullmatch(r"timeline(?:\.[\w-]+)?\.v(\d+)\.json", path.name)
        if not name or int(name[1]) != d.get("version"):
            raise fail(str(path), f'the file name must be timeline.vNN.json with NN = "version" ({d.get("version")})')
        if d["version"] > 1 and not d.get("changes"):
            raise fail(str(path), 'from version 2 on, "changes" says which remarks this version answers')
        o = only(d.get("output", {}), "speed use min_sec max_sec", "output")
        self.speed = number(o, "speed", "output", 1.0, 0.5, 2.0)
        self.use = o.get("use", "organic")
        if self.use not in SAFE:
            raise fail("output", f'"use" must be one of: {", ".join(SAFE)}')
        self.length = number(o, "min_sec", "output", 3), number(o, "max_sec", "output", 900)
        self.allow = {}
        for a in d.get("qc_allow", []):
            only(a, "check why", "qc_allow")
            if a.get("check") not in reel.ALLOWABLE or not a.get("why"):
                raise fail("qc_allow", f'needs "check" (one of {", ".join(reel.ALLOWABLE)}) and "why"')
            self.allow[a["check"]] = a["why"]
        if not d.get("brand"):
            raise fail(str(path), '"brand" is missing (path of brand.json)')
        self.brand = Brand((self.dir / d["brand"]).resolve())
        self.version = d["version"]
        self.warnings: list[str] = []
        self.unpinned: list[str] = []
        self.sources = self._sources(d.get("sources"))
        if pin and any(not s.get("sha256") for s in d["sources"].values()):
            for name, s in d["sources"].items():
                s["sha256"] = self.sources[name]["sha256"]
            path.write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            self.unpinned = []
        self.items = self._items(d.get("sequence"))
        self.frames = sum(i["frames"] for i in self.items)
        self.by_id = {i["id"]: i for i in self.items}
        self._covers(d.get("cover", []))
        self.pieces = [p for i in self.items for p in self._pieces(i)]
        self.texts: list[dict] = []
        for i in self.items:
            for t in i["texts"]:
                self._text(t, i["start"], i["frames"], f'item {i["id"]}', card=i["color"] if not i["src"] else None)
        self._frame(only(d.get("frame", {}), "image texts", "frame"))
        self.stickers = self._overlays(d.get("overlays", []))
        self.shown: list[dict] = []  # text that is part of the footage: checked, never drawn
        self.heard: list[dict] | None = None  # what is said, and when, like cues; None: nobody told us
        self.captions_file: Path | None = None
        self.cues = self._captions(d.get("captions"))
        self.music, self.sfx = self._audio(d.get("audio", {}))

    # sources

    def _sources(self, listed: object) -> dict[str, dict]:
        if not isinstance(listed, dict) or not listed:
            raise fail("sources", "no sources listed")
        known = HashCache(self.dir / "work" / "pieces" / "hashes.json")
        out = {}
        for name, s in listed.items():
            where = f"sources.{name}"
            only(s, "path sha256 license made_by", where)
            path = (self.dir / str(s.get("path", ""))).resolve()
            if not path.is_file():
                raise fail(where, f"file not found: {path}")
            digest = known.sha256(path)
            if not s.get("sha256"):
                self.unpinned.append(name)
            elif s["sha256"] != digest:
                raise fail(where, f"{path.name} is not the file this edit was made with (sha256 is {digest})")
            kind = "image" if path.suffix.lower() in IMAGES else "footage" if path.suffix.lower() in FOOTAGE else "sound"
            info = None
            if kind == "footage":
                info = reel.probe(path)
                if info["needs_normalize"] or not info["made_by_normalize"]:
                    raise fail(where, f"{path.name} is not a working file: run `reel normalize` on the original first")
            out[name] = {"name": name, "path": path, "sha256": digest, "kind": kind, "info": info,
                         "license": s.get("license"), "used": False,
                         "drawn": kind == "footage" and bool(s.get("made_by"))}  # a drawn still does not move
        known.save()
        return out

    def _source(self, name: object, kinds: tuple[str, ...], where: str) -> dict:
        s = self.sources.get(name) if isinstance(name, str) else None
        if not s:
            raise fail(where, f'"src" {name!r} is not in "sources"')
        if s["kind"] not in kinds:
            raise fail(where, f'"{name}" is {s["kind"]}, this needs {" or ".join(kinds)}')
        s["used"] = True
        return s

    def _span(self, src: dict, d: dict, where: str) -> tuple[int, int]:
        """First and one-past-last source frame."""
        a, b = (reel.to_frame(number(d, k, where, low=0)) for k in ("in", "out"))
        end = reel.to_frame(src["info"]["video"]["duration"])
        if not a < b <= end:
            raise fail(where, f'"in" {d["in"]} and "out" {d["out"]} must be in order and inside the footage (it is '
                              f"{end / FPS:.3f}s long)")
        return a, b

    def _framing(self, d: dict, where: str, src: dict | None, full: bool) -> tuple[float, float, float, float]:
        f = only(d.get("framing", {}), "zoom dx dy push", f"{where}: framing")
        zoom, dx, dy, push = (number(f, "zoom", where, 1.0, 1, 4), number(f, "dx", where, 0.0, -0.5, 0.5),
                              number(f, "dy", where, 0.0, -0.5, 0.5), number(f, "push", where, 0.0, 0, 0.5))
        if src and (dx or dy):
            info = src["info"] or reel.describe(reel.ffprobe(src["path"]))
            room = reel.framing_room(info, zoom, (W, H) if full else self.brand.box[2:])
            for key, asked, most in (("dx", dx, room[0]), ("dy", dy, room[1])):
                if abs(asked) > most + 0.005:  # ffmpeg stops at the edge without a word; half a percent nobody sees
                    self.warnings.append(f'{where}: "{key}" {asked:g} goes past the edge of the picture, which is at {most:.3f}')
        return zoom, dx, dy, push

    # picture

    def _items(self, listed: object) -> list[dict]:
        if not isinstance(listed, list) or not listed:
            raise fail("sequence", "no items")
        items, at, run = [], 0, None
        for n, d in enumerate(listed, 1):
            where = f"sequence item {d.get('id', n) if isinstance(d, dict) else n}"
            kind = d.get("type") if isinstance(d, dict) else None
            fields = {"clip": "src in out speed framing audio", "card": "background image frames sec texts",
                      "still": "src frames sec framing texts"}
            if kind not in fields:
                raise fail(where, '"type" must be clip, card or still')
            only(d, f"id section type why full {fields[kind]}", where)
            if not isinstance(d.get("id"), str) or any(i["id"] == d["id"] for i in items):
                raise fail(where, '"id" is missing or used twice')
            if d.get("section") not in SECTIONS or not d.get("why"):
                raise fail(where, f'needs "section" ({", ".join(SECTIONS)}) and "why"')
            i = {"id": d["id"], "section": d["section"], "type": kind, "start": at, "covers": [], "audio": None,
                 "full": bool(d.get("full")), "texts": d.get("texts", []), "src": None, "color": None}
            if kind == "clip":
                i["src"] = self._source(d.get("src"), ("footage",), where)
                i["first"], i["last"] = self._span(i["src"], d, where)
                i["speed"] = number(d, "speed", where, self.speed, 0.5, 2.0)
                a = only(d.get("audio", {}), "mode gain_db lead tail", f"{where}: audio")
                if a.get("mode", "follow") not in ("follow", "mute"):
                    raise fail(where, 'audio "mode" must be follow or mute')
                if a.get("mode") != "mute":
                    i["audio"] = {"gain": number(a, "gain_db", where, 0.0, -30, 20),
                                  "lead": number(a, "lead", where, 0.0, 0, 3), "tail": number(a, "tail", where, 0.0, 0, 3)}
                # Items that carry on where the last one stopped (a closer framing, say) are one take: counted together,
                # so that rounding to frames cannot add up, and heard as one, without a crossfade into itself.
                joined = bool(run) and run["src"] is i["src"] and run["last"] == i["first"] and run["speed"] == i["speed"]
                if joined and i["audio"] and run["audio"] and (i["audio"]["lead"] or run["audio"]["tail"]):
                    raise fail(where, f'goes on where {run["id"]} stops, so "lead" here or "tail" there would play the '
                                      "same words twice; leave them out")
                i["take"] = run["take"] if joined else {"first": i["first"], "start": at}
                i["joined"] = joined
                i["frames"] = frames_until(i, i["last"])
                run = i
            else:
                run = None
                i["frames"] = frames_of(d, where)
                if kind == "still":
                    i["src"] = self._source(d.get("src"), ("image",), where)
                elif d.get("image"):
                    i["src"] = self._source(d["image"], ("image",), where)
                i["color"] = self.brand.color(d.get("background", self.brand.background), where)
            if i["frames"] < 1:
                raise fail(where, "shorter than one frame")
            i["framing"] = self._framing(d, where, i["src"], i["full"])
            at += i["frames"]
            items.append(i)
        if items[0]["section"] != "hook":
            raise fail("sequence", 'the film must open with a "hook" item')
        return items

    def _covers(self, listed: list) -> None:
        for n, d in enumerate(listed, 1):
            where = f"cover {n}"
            only(d, "src in over framing why", where)
            over = only(d.get("over", {}), "item from to", f"{where}: over")
            item = self.by_id.get(over.get("item"))
            if not item or item["type"] != "clip":
                raise fail(where, '"over.item" must be the id of a clip')
            if not d.get("why"):
                raise fail(where, 'needs "why"')
            src = self._source(d.get("src"), ("footage", "image"), where)
            a, b = (frames_until(item, reel.to_frame(number(over, k, where))) for k in ("from", "to"))
            if not 0 <= a < b <= item["frames"]:
                raise fail(where, f'"from" and "to" are seconds of the footage, inside the item '
                                  f'({item["first"] / FPS:.3f} to {item["last"] / FPS:.3f})')
            if any(a < c["to"] and c["from"] < b for c in item["covers"]):
                raise fail(where, "covers may not overlap")
            first = 0
            if src["kind"] == "footage":
                first, _ = self._span(src, {"in": number(d, "in", where, low=0), "out": d["in"] + (b - a) / FPS}, where)
            item["covers"].append({"src": src, "from": a, "to": b, "first": first,
                                   "framing": self._framing(d, where, src, item["full"])})

    def _pieces(self, i: dict) -> list[dict]:
        def piece(a: int, b: int, src: dict | None, first: int, speed: float, framing: tuple,
                  whole: tuple[int, int] | None = None) -> dict:
            c, d = whole or (0, i["frames"])  # a push goes on under a cover, so it is counted over the whole item
            return {"from": 1 + framing[3] * (a - c) / (d - c), "to": 1 + framing[3] * (b - c) / (d - c), "item": i["id"],
                    "start": i["start"] + a, "frames": b - a, "src": src, "first": first, "speed": speed, "framing": framing,
                    "full": i["full"], "color": i["color"]}
        if i["type"] != "clip":
            return [piece(0, i["frames"], i["src"], 0, 1.0, i["framing"])]
        out, at = [], 0
        for c in [*sorted(i["covers"], key=lambda c: c["from"]), None]:
            until = c["from"] if c else i["frames"]
            if until > at:
                out.append(piece(at, until, i["src"], i["first"] + round(at * i["speed"]), i["speed"], i["framing"]))
            if c:
                out.append(piece(c["from"], c["to"], c["src"], c["first"], 1.0, c["framing"], (c["from"], c["to"])))
                at = c["to"]
        return out

    # time

    def _at(self, at: object, where: str) -> int:
        """Film frame of an anchor: {"item": id, "at": seconds after it starts}, or plain seconds of the film."""
        if isinstance(at, dict):
            only(at, "item at", f"{where}: at")
            item = self.by_id.get(at.get("item"))
            if not item:
                raise fail(where, f'"at.item" {at.get("item")!r} is not an item of the sequence')
            return item["start"] + reel.to_frame(number(at, "at", where, 0.0))
        return reel.to_frame(number({"at": at}, "at", where, low=0))

    def _frame(self, f: dict) -> None:
        """This film's own frame picture, and the texts on it: a slogan, the name of the treatment."""
        self.frame = self._source(f["image"], ("image",), "frame")["path"] if f.get("image") else self.brand.frame
        if self.frame:
            look = reel.ffprobe(self.frame)["streams"][0].get("pix_fmt", "")
            if not re.match(r"rgba|bgra|argb|abgr|ya|yuva|gbrap|pal8", look):
                raise fail("frame", f"{self.frame.name} has no transparent window, it would cover the whole film")
        runs: list[list[int]] = []
        for i in self.items:
            if i["full"]:
                continue
            if runs and runs[-1][1] == i["start"]:
                runs[-1][1] += i["frames"]
            else:
                runs.append([i["start"], i["start"] + i["frames"]])
        for t in f.get("texts", []):
            for a, b in runs:
                self._text(t, a, b - a, "frame", fixed=True)

    # text

    def _text(self, t: dict, base: int, room: int, where: str, fixed: bool = False, card: str | None = None,
              overlay: bool = False) -> None:
        """A title or label. `room`: frames until the card it stands on ends. `fixed`: part of the frame."""
        only(t, "text style x y vertical reveal sec" + (" type at why" if overlay else " from"), where)
        style = self.brand.styles.get(t.get("style"))
        if not style:
            raise fail(where, f'"style" {t.get("style")!r} is not in the brand; known: {", ".join(self.brand.styles)}')
        begin = reel.to_frame(number(t, "from", where, 0.0, 0))
        length = reel.to_frame(number(t, "sec", where, low=0)) if "sec" in t else room - begin
        if length < 1 or begin + length > room:
            raise fail(where, f'text "{t.get("text")}" does not fit in the time it has')
        y = number(t, "y", where, style["y_ads" if self.use != "organic" else "y"], 0, H)
        e = self._event(str(t.get("text", "")), t["style"], base + begin, base + begin + length,
                        number(t, "x", where, style["x"], 0, W), y, bool(t.get("vertical")), where, not fixed)
        e |= {"fixed": fixed, "card": card, "reveal": number(t, "reveal", where, 0.0, 0, 1)}
        if e["reveal"] and "*" in t["text"]:
            raise fail(where, '"reveal" and emphasis with * do not go together')
        self.texts.append(e)

    def _event(self, text: str, style: str, start: int, end: int, x: float, y: float, vertical: bool, where: str,
               safe: bool = True) -> dict:
        lines = [ln.strip() for ln in re.split(r"｜|\r?\n", text) if ln.strip()]
        plain = [ln.replace("*", "") for ln in lines]
        if not any(plain):
            raise fail(where, "empty text")
        if any(c in text for c in "{}\\"):
            raise fail(where, f"text may not contain {{ }} or \\: {text}")
        if any(ln.count("*") % 2 for ln in lines):
            raise fail(where, f"an * opens an emphasis that is not closed on the same line: {text}")
        if "*" in text and "key" not in self.brand.styles:
            raise fail(where, 'emphasis with * needs a text style named "key" in the brand')
        s, key = self.brand.styles[style], self.brand.styles.get("key")
        font = self.brand.fonts[s["font"]]
        gone = font.missing("".join(re.sub(r"\*[^*]*\*", "", ln) for ln in lines))
        if key:
            gone += self.brand.fonts[key["font"]].missing("".join(m for ln in lines for m in re.findall(r"\*([^*]*)\*", ln)))
        if gone:
            raise fail(where, f"the font has no character for: {gone}")
        if vertical:
            if len(plain) > 1 or "*" in text:
                raise fail(where, "vertical text is one line without emphasis")
            lines = plain = list(plain[0])
        edge = 2 * s["outline_px"]
        wide = max(rc.text_width(ln) for ln in plain) * s["size"] + edge
        tall = len(plain) * s["size"] * font.line + edge
        if wide > s["max_width"]:
            raise fail(where, f'"{max(plain, key=rc.text_width)}" is {wide:.0f} px wide, style {style} allows '
                              f'{s["max_width"]:.0f}: shorten it or break the line with ｜')
        box = (x - wide / 2, y - tall / 2, x + wide / 2, y + tall / 2)
        left, top, right, bottom = SAFE[self.use if safe else "organic"]
        if box[0] < left - 1 or box[1] < top - 1 or box[2] > right + 1 or box[3] > bottom + 1:
            raise fail(where, f'"{"".join(plain)}" covers {", ".join(f"{v:.0f}" for v in box)} and leaves the area that '
                              f"stays visible for {self.use} ({left}, {top}, {right}, {bottom})")
        return {"lines": lines, "plain": plain, "style": style, "start": start, "end": end, "x": x, "y": y, "box": box,
                "where": where}

    def _overlays(self, listed: list) -> list[dict]:
        out = []
        for n, d in enumerate(listed, 1):
            where = f"overlay {n}"
            if not isinstance(d, dict) or d.get("type") not in ("text", "image") or not d.get("why"):
                raise fail(where, 'needs "type" (text or image) and "why"')
            start = self._at(d.get("at"), where)
            if start < 0 or start >= self.frames:
                raise fail(where, "starts outside the film")
            if d["type"] == "text":
                if "sec" not in d:
                    raise fail(where, 'needs "sec"')
                self._text(d, start, self.frames - start, where, overlay=True)
                continue
            only(d, "type src at sec x y width why", where)
            end = start + reel.to_frame(number(d, "sec", where, low=0.1))
            if end > self.frames:
                raise fail(where, "ends after the film")
            out.append({"src": self._source(d.get("src"), ("image",), where), "start": start, "end": end,
                        "x": number(d, "x", where, low=0, high=W), "y": number(d, "y", where, low=0, high=H),
                        "width": number(d, "width", where, low=8, high=W)})
        return out

    # captions

    def _captions(self, d: object) -> list[dict]:
        d = only(d, "mode file shown", "captions")
        if d.get("shown"):
            if d.get("mode") != "burned_in_source":
                raise fail("captions", '"shown" (what is written inside the footage) goes with mode burned_in_source')
            self.shown = read_shown(self.dir / d["shown"], self.frames)
        drawn = d.get("mode") == "generate"
        if d.get("mode") == "none" or d.get("mode") == "burned_in_source" and not d.get("file"):
            return []
        if d.get("mode") not in ("generate", "burned_in_source") or not d.get("file"):
            raise fail("captions", '"mode" must be none, burned_in_source, or generate with "file" (a caption CSV)')
        path = self.captions_file = self.dir / d["file"]
        out, self.heard, spoken = [], [], read_captions(path)
        for c in spoken:
            if c["src"] not in self.sources:
                raise fail(c["where"], f'source {c["src"]!r} is not in "sources"')
            if drawn and c["style"] not in self.brand.styles:
                raise fail(c["where"], f'style {c["style"]!r} is not in the brand; known: {", ".join(self.brand.styles)}')
        for i in self.items:
            if not i["audio"]:
                continue
            # what is heard, which "lead" and "tail" make longer than what is seen
            early = i["first"] / FPS - i["audio"]["lead"] * i["speed"]
            late = i["last"] / FPS + i["audio"]["tail"] * i["speed"]
            for c in spoken:
                if c["src"] != i["src"]["name"]:
                    continue
                a, b = max(c["in"], early), min(c["out"], late)
                kept = (b - a) / (c["out"] - c["in"])
                if b - a <= 1 / FPS:
                    continue
                first, last = (i["start"] + frames_until(i, t * FPS) for t in (a, b))
                first, last = max(0, first), min(self.frames, last)
                line = self.heard[-1] if self.heard else None
                if line and line["row"] is c and line["end"] == first:  # one line across two joined items
                    line["end"], line["kept"] = last, line["kept"] + kept
                else:
                    self.heard.append({"row": c, "start": first, "end": last, "kept": kept,
                                       "plain": [ln.strip() for ln in c["text"].replace("*", "").split("｜") if ln.strip()]})
                if not drawn:
                    continue
                before = out[-1] if out else None
                if before and before["row"] is c and before["end"] == first:  # one line across two joined items
                    before["end"], before["kept"] = last, before["kept"] + kept
                    continue
                s = self.brand.styles[c["style"]]
                out.append(self._event(c["text"], c["style"], first, last, s["x"],
                                       s["y_ads" if self.use != "organic" else "y"], False, c["where"])
                           | {"row": c, "kept": kept})
        for e in [e for e in out if e["kept"] < 0.5]:
            self.warnings.append(f'{e["where"]}: only {e["kept"]:.0%} of "{"".join(e["plain"])}" is in the film, left out')
            out.remove(e)
        for e in out:
            if e["kept"] < 0.9:
                self.warnings.append(f'{e["where"]}: the cut keeps {e["kept"]:.0%} of the time of "{"".join(e["plain"])}": '
                                     "check that text and voice still agree")
        out.sort(key=lambda e: e["start"])
        cuts = [0, *(p["start"] for p in self.pieces), self.frames]
        for e in out:  # text that changes a few frames before or after the picture looks like a mistake
            for key in ("start", "end"):
                near = min(cuts, key=lambda c: abs(c - e[key]))
                if abs(near - e[key]) <= 9 and (near < e["end"] if key == "start" else near > e["start"]):
                    e[key] = near
        for e, after in zip(out, out[1:]):
            if after["start"] - e["end"] < FPS // 2:  # a short hole between two captions reads as flicker
                if e["end"] - after["start"] > 9:
                    self.warnings.append(f'{e["where"]} and {after["where"]} are spoken at the same time; the first caption '
                                         "makes room for the second")
                e["end"] = max(e["start"] + 1, after["start"] - rc.GAP_FRAMES)
        return out

    # sound

    def _audio(self, d: object) -> tuple[list[dict], list[dict]]:
        d, music, sfx = only(d, "music sfx", "audio"), [], []
        for n, m in enumerate(d.get("music", []), 1):
            where = f"music {n}"
            only(m, "src in at until gain_db fade_in fade_out loop why", where)
            start, end = self._at(m.get("at", 0), where), self._at(m["until"], where) if "until" in m else self.frames
            if not 0 <= start < end <= self.frames:
                raise fail(where, "must start and end inside the film")
            music.append({"src": self._source(m.get("src"), ("sound", "footage"), where), "in": number(m, "in", where, 0.0, 0),
                          "start": start, "end": end, "gain": number(m, "gain_db", where, 0.0, -30, 20),
                          "fade_in": number(m, "fade_in", where, 0.05, 0, 30),
                          "fade_out": number(m, "fade_out", where, 1.0, 0, 30), "loop": bool(m.get("loop"))})
        for n, m in enumerate(d.get("sfx", []), 1):
            where = f"sfx {n}"
            only(m, "src at gain_db sec why", where)
            start = self._at(m.get("at"), where)
            if not 0 <= start < self.frames:
                raise fail(where, "starts outside the film")
            sfx.append({"src": self._source(m.get("src"), ("sound",), where), "start": start,
                        "gain": number(m, "gain_db", where, 0.0, -40, 20), "sec": number(m, "sec", where, 30.0, 0.02, 30)})
        return music, sfx


def read_captions(path: Path) -> list[dict]:
    """Caption CSV: src,in,out,text[,style]. Times are seconds of the footage, so moving a clip moves its captions.
    Anything that would silently lose words is an error."""
    if not path.is_file():
        raise ReelError(f"captions not found: {path}")
    known, rows, line = ["src", "in", "out", "text", "style", "note"], [], 0
    # not .splitlines(): it glues the two lines of one cell together, and breaks at characters that belong to a text
    reader = csv.reader(io.StringIO(reel.read_text(path), newline=""), strict=True)
    try:
        names = next(reader, [])
        if not {"src", "in", "out", "text"} <= set(names):
            raise ReelError(f"{path}: the first line must be src,in,out,text,style")
        if odd := sorted({n for n in names if n not in known or names.count(n) > 1}):
            raise ReelError(f"{path}: column {', '.join(map(repr, odd))} is unknown or there twice; known: {', '.join(known)}")
        for cells in reader:
            line, where = reader.line_num, f"{path.name}:{reader.line_num}"
            if len(cells) > len(names):
                raise fail(where, "more values than columns; put a text that contains a comma in double quotes")
            r = dict.fromkeys(known, "") | {k: c.strip() for k, c in zip(names, cells)}
            there = [bool(r[k]) for k in ("src", "in", "out", "text")]
            if not any(there) or there == [True, True, True, False]:
                continue  # an empty row, or a line somebody emptied so that it is not shown
            if not all(there):
                raise fail(where, "needs src, in, out and text; put a text of two lines in double quotes")
            try:
                a, b = reel.parse_time(r["in"]), reel.parse_time(r["out"])
            except ReelError as e:
                raise fail(where, str(e)) from e
            if a >= b:
                raise fail(where, "out must be after in")
            rows.append({"src": r["src"], "in": a, "out": b, "text": re.sub(r"\s*\n\s*", "｜", r["text"]), "where": where,
                         "style": r["style"] or "say"})
    except csv.Error as e:
        raise ReelError(f"{path}: {e} in the row that starts at line {line + 1}; is a double quote opened but not closed?") from e
    rows.sort(key=lambda c: (c["src"], c["in"]))
    for a, b in zip(rows, rows[1:]):
        if a["src"] == b["src"] and b["in"] < a["out"] - 1 / FPS:
            raise fail(b["where"], f'starts at {b["in"]:g}, before "{a["text"]}" ({a["where"]}) ends at {a["out"]:g}')
    return rows


class HashCache:
    """sha256 of files, remembered by size and time: footage is large and does not change."""

    def __init__(self, path: Path) -> None:
        self.path = path
        try:
            self.known = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.known = {}

    def sha256(self, file: Path) -> str:
        st = file.stat()
        key, stamp = str(file), [st.st_size, st.st_mtime_ns]
        if self.known.get(key, [None])[0] != stamp:
            self.known[key] = [stamp, reel.sha256(file)]
        return self.known[key][1]

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.known), encoding="utf-8")


# ---------------------------------------------------------------- advice

def contrast(a: str, b: str) -> float:
    """Contrast of two colours as WCAG counts it: 1 (none) to 21."""
    def light(color: str) -> float:
        v = [int(color[k:k + 2], 16) / 255 for k in (1, 3, 5)]
        r, g, b = (x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in v)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    one, two = sorted((light(a), light(b)), reverse=True)
    return (one + 0.05) / (two + 0.05)


def silent(t: Timeline, e: dict) -> bool:
    """Is the text on screen while the sequence has no sound of its own?"""
    middle = (e["start"] + e["end"]) / 2
    return any(not i["audio"] and i["start"] <= middle < i["start"] + i["frames"] for i in t.items)


def said(t: Timeline, e: dict) -> bool:
    """Is most of this text heard while it stands there, give or take half a second? Words may differ: people do not
    speak the way captions are written."""
    text = plain("".join(e["plain"]))
    near = plain("".join("".join(h["plain"]) for h in t.heard or [] if h["start"] < e["end"] + FPS // 2 and e["start"] - FPS // 2 < h["end"]))
    same = difflib.SequenceMatcher(None, text, near, False).get_matching_blocks()
    return sum(m.size for m in same if m.size > 1 or len(text) == 1) >= 0.6 * max(1, len(text))


def talked(t: Timeline, a: int, b: int) -> bool:
    """Does anybody speak between two frames? True when nobody told us: then every sound may be speech."""
    return t.heard is None or any(h["start"] < b and a < h["end"] for h in t.heard)


def reading_time(t: Timeline) -> tuple[bool | None, str]:
    """Does every text stay long enough? The same text without a gap is one stay, and so are all pieces of a frame text."""
    stays: dict[str, list[dict]] = {}
    for e in sorted([*t.texts, *t.cues, *t.shown], key=lambda e: e["start"]):
        before = stays.setdefault("".join(e["plain"]), [])
        if before and (e["start"] <= before[-1]["end"] or e.get("fixed")):
            s = before[-1]
            s["stay"] += max(0, e["end"] - max(s["end"], e["start"]))
            s["end"] = max(s["end"], e["end"])
        else:
            before.append({**e, "stay": e["end"] - e["start"], "unknown": t.heard is None and e in t.shown and not silent(t, e)})
    each = sorted((s for some in stays.values() for s in some), key=lambda s: s["start"])
    bad, doubt = rc.reading_time([("".join(s["plain"]), s["start"] / FPS, s["stay"] / FPS, s["unknown"] or said(t, s)) for s in each])
    unknown = sum(s["unknown"] for s in each)
    note = [f'{unknown} texts got the limits of captions because nobody said what is spoken: name the caption file in "file"'] if unknown else []
    return False if bad else None if doubt else True, "; ".join([*(bad + doubt or ["every text stays long enough"]), *note])


def advise(t: Timeline, final: bool) -> list[tuple[str, bool | None, str]]:
    """Checks of the edit itself, in the form `reel qc` reports: (name, True/False/None, detail)."""
    out: list[tuple[str, bool | None, str]] = []
    length, (low, high) = t.frames / FPS, t.length
    out.append(("length", low <= length <= high, f"{length:.1f}s, the edit asks for {low:g} to {high:g}s"))

    runs = []
    for p in t.pieces:
        look = (p["src"]["name"] if p["src"] else p["color"], p["framing"], p["full"])
        if runs and runs[-1][0] == look and p["src"] and p["src"]["kind"] == "footage":
            runs[-1][2] = p["start"] + p["frames"]
        else:
            runs.append([look, p["start"], p["start"] + p["frames"], bool(p["src"]) and p["src"]["drawn"]])
    # one drawn file holds many pictures, and the edit does not say where they change
    same, unknown = ([(a / FPS, b / FPS) for _, a, b, drawn in runs if drawn == kind and (b - a) / FPS > t.brand.same + 0.01]
                     for kind in (False, True))
    see = "look at the contact sheet of `reel study`"
    if all(drawn for *_, drawn in runs):
        out.append(("same_picture", None, f"the picture was drawn by a program, the edit does not say how often it changes: {see}"))
    else:
        said = f"the same shot and framing for more than {t.brand.same:g}s: {reel.spans(same)} (cover it, or change the framing)" \
            if same else "the picture changes often enough"
        out.append(("same_picture", None if same or unknown else True,
                    said + (f"; not checked, drawn by a program: {reel.spans(unknown)}, {see}" if unknown else "")))

    words = [*t.texts, *t.cues]
    loose = [e for e in t.texts if not e["fixed"]]  # everything but the texts of the frame
    first = min((e["start"] for e in [*loose, *t.cues, *t.shown]), default=t.frames) / FPS
    out.append(("early_text", True if first <= 1 else None, f"the first text comes at {first:.1f}s"
                + ("" if first <= 1 else "; most people start without sound, show the point in the first second")))
    quick = [f'"{"".join(e["plain"])}" {(e["end"] - e["start"]) / FPS:.1f}s' for e in loose
             if (e["end"] - e["start"]) / FPS - e["reveal"] * (len("".join(e["plain"])) - 1) / 2 < 0.4 + rc.reading_length(e["plain"]) / rc.SPEED_WARN - 0.01]
    out.append(("title_time", None if quick else True, f"too short to read: {'; '.join(quick)}" if quick else
                "titles stay long enough to read"))
    out.append(("reading_time", *reading_time(t)))
    clash = [f'"{"".join(a["plain"])}" and "{"".join(b["plain"])}" at {max(a["start"], b["start"]) / FPS:.1f}s'
             for n, a in enumerate(words) for b in words[n + 1:] if a["start"] < b["end"] and b["start"] < a["end"]
             and a["box"][0] < b["box"][2] and b["box"][0] < a["box"][2]
             and a["box"][1] < b["box"][3] and b["box"][1] < a["box"][3]]
    out.append(("text_overlap", not clash, f"on top of each other: {'; '.join(clash)}" if clash else "no text covers other text"))

    pale = []
    for name in dict.fromkeys(e["style"] for e in words):
        s = t.brand.styles[name]
        behind = {s["box"]} if s["box"] else {s["outline"]} if s["outline_px"] >= 3 else {
            e["card"] for e in t.texts if e["style"] == name and e["card"]}
        pale += [f"{name} on {b}: {c:.1f}" for b in sorted(behind) if (c := contrast(
            t.brand.color(s["color"], name), t.brand.color(b, name))) < 3]
    out.append(("contrast", None if pale else True, f"hard to read, aim for 3 or more: {'; '.join(pale)}" if pale else
                "letters stand out from their outline or card"))
    risky = [f'{m} ("{"".join(e["plain"])}", {e["start"] / FPS:.1f}s)' for e in [*words, *t.shown]
             for m in re.findall(RISKY, "".join(e["plain"]), re.I)]
    out.append(("medical_words", None if risky else True, f"check against docs/MEDICAL-ADS-TW.md: {'; '.join(risky)}" if risky
                else "no word from the watch list (this does not mean the film is allowed)"))
    seen = "\n".join("".join(e["plain"]) for e in [*words, *t.shown])
    banned = [w for w in t.brand.avoid if w in seen]
    if t.brand.avoid:
        out.append(("brand_avoid", not banned, f"the client does not want: {', '.join(banned)}" if banned else "none found"))
    if t.brand.required:
        shown = {w for w in t.brand.required for e in [*words, *t.shown] if w in "".join(e["plain"]) and e["end"] - e["start"] >= 2 * FPS}
        gone = [w for w in t.brand.required if w not in shown]
        out.append(("required_text", not gone, f"missing, or on screen for less than 2 s: {', '.join(gone)}" if gone else
                    "all shown for 2 s or longer"))
    music = {m["src"]["name"]: m["src"]["license"] for m in [*t.music, *t.sfx] if m["src"]["kind"] == "sound"}
    unlicensed = [n for n, lic in {**t.brand.licenses, **{f"sound {k}": v for k, v in music.items()}}.items() if not lic]
    out.append(("licences", (False if final else None) if unlicensed else True, f'no "license" given for: '
                f"{', '.join(unlicensed)}" if unlicensed else "every font and sound has one written down"))
    unused = [n for n, s in t.sources.items() if not s["used"]]
    if unused:
        out.append(("unused_sources", None, f"listed but not used: {', '.join(unused)}"))
    if t.unpinned:
        out.append(("pinned_files", None, f'no "sha256" for {", ".join(t.unpinned)}: a swapped file would go unnoticed '
                    "(`reel render --check --pin` fills them in)"))
    if t.warnings:
        out.append(("edit_file", None, "; ".join(t.warnings)))
    return out


# ---------------------------------------------------------------- picture

def even(v: float) -> int:
    return round(v / 2) * 2


def packets(path: Path) -> int:
    out = reel.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries",
                    "stream=nb_read_packets", "-of", "csv=p=0", reel.media(path)]).stdout
    return int(re.sub(r"\D", "", out) or 0)


def rgb(color: str) -> str:
    return "0x" + color[1:]


def render_piece(t: Timeline, p: dict, size: tuple[int, int], store: Path) -> tuple[Path, bool]:
    """(file, whether it had to be made). The name says everything the picture depends on."""
    brand, src, n = t.brand, p["src"], p["frames"]
    w, h = size
    framed = t.frame is not None and not p["full"]
    box = [0, 0, W, H] if p["full"] else brand.box
    bw, bh = max(2, even(box[2] * w / W)), max(2, even(box[3] * h / H))
    x, y = min(even(box[0] * w / W), w - bw), min(even(box[1] * h / H), h - bh)
    key = [VERSION, size, src and src["sha256"], p["first"], p["speed"], p["framing"][:3], p["from"], p["to"], n, p["color"], brand.background,
           [x, y, bw, bh], framed and reel.sha256(t.frame)]
    out = store / (hashlib.sha256(json.dumps(key).encode()).hexdigest()[:24] + ".mkv")
    if out.is_file() and packets(out) == n:
        out.touch()
        return out, False

    inputs, graph = [], []
    if src and src["kind"] == "footage":
        inputs += ["-an", *reel.DECODE, "-ss", f"{max(0, (p['first'] - 0.5) / FPS):.6f}", "-i", reel.media(src["path"])]
        take = f"settb=1/90000,setpts=(PTS-STARTPTS)/{p['speed']:g},fps={FPS}:start_time=0:round=near,"
    elif src:
        inputs += ["-loop", "1", "-framerate", str(FPS), "-i", reel.media(src["path"])]
        take = f"format=rgb24,{TO709},format=yuv420p,"
    if src:
        big = 1 if p["from"] == p["to"] else 2 if src["kind"] == "footage" else 3
        move = "" if big == 1 else (  # moves in whole pixels of a picture `big` times larger, or it would shake
            f",zoompan=z='{p['from']:.6f}+{p['to'] - p['from']:.6f}*on/{n}':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d=1:"
            f"s={bw}x{bh}:fps={FPS}")
        graph.append(f"[0:v:0]{take}{reel.framing(*p['framing'][:3], (bw * big, bh * big))}{move},format=yuv420p[main]")
    else:
        graph.append(f"color=c={rgb(p['color'])}:s={bw}x{bh}:r={FPS},format=gbrp,{TO709},format=yuv420p[main]")
    last = "main"
    if (bw, bh) != (w, h):
        graph.append(f"color=c={rgb(brand.background)}:s={w}x{h}:r={FPS},format=gbrp,{TO709},format=yuv420p[back]")
        graph.append(f"[back][main]overlay={x}:{y}:format=yuv420:eof_action=repeat[placed]")
        last = "placed"
    if framed:
        graph.append(f"[{len(inputs) and 1}:v:0]format=rgba,scale={w}:{h}:flags=lanczos,{TO709},format=yuva420p[frame]")
        inputs += ["-i", reel.media(t.frame)]
        graph.append(f"[{last}][frame]overlay=0:0:format=yuv420:eof_action=repeat[framed]")
        last = "framed"
    # tpad: at another speed the last frame can fall just past the end
    graph.append(f"[{last}]tpad=stop=2:stop_mode=clone,trim=end_frame={n},settb=1/{FPS},setpts=N,setsar=1,{TAG709}[v]")
    with reel.part_file(out) as tmp:
        log = reel.run(FF + ["-v", "level+error"] + inputs + ["-filter_complex", ";".join(graph), "-map", "[v]", "-r", str(FPS)] +
                       reel.X264 + ["-crf", "14", "-g", str(FPS), "-bf", "0"] + reel.REC709 + [reel.media(tmp)]).stderr
        if src and src["kind"] == "footage" and (errors := reel.error_lines(log)):
            raise ReelError(f"item {p['item']}: ffmpeg reported {len(errors)} error(s) while reading {src['path'].name}, the film "
                            f"would show damage; run `reel normalize` on the original again. The first: {errors[0][:200]}")
        if (got := packets(tmp)) != n:
            raise ReelError(f"item {p['item']}: made {got} frames instead of {n}")
    return out, True


# ---------------------------------------------------------------- text

def ass_time(frame: int) -> str:
    """Just before the frame: a time rounded up would bring the text one frame late."""
    cs = max(0, math.floor((frame - 0.5) / FPS * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def ass_color(color: str) -> str:
    return f"&H00{color[5:7]}{color[3:5]}{color[1:3]}".upper()


def write_ass(t: Timeline, path: Path, fonts: Path) -> None:
    fonts.mkdir()
    names, brand = {}, t.brand
    for n, (key, f) in enumerate(brand.fonts.items()):
        shutil.copyfile(f.path, fonts / f"font{n}{f.path.suffix.lower()}")  # plain names: the path may hold Chinese
        names[key] = f.name
    head = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}", "WrapStyle: 2",
            "ScaledBorderAndShadow: yes", "YCbCr Matrix: TV.709", "", "[V4+ Styles]",
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
            "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
            "MarginR, MarginV, Encoding"]
    size = {k: s["size"] * brand.fonts[s["font"]].line for k, s in brand.styles.items()}
    for k, s in brand.styles.items():
        line = ass_color(brand.color(s["box"] or s["outline"], k))
        head.append(f"Style: {k},{names[s['font']]},{size[k]:.2f},{ass_color(brand.color(s['color'], k))},&H00FFFFFF,{line},"
                    f"{line},0,{-1 if s['italic'] else 0},0,0,100,100,0,0,{3 if s['box'] else 1},"
                    f"{max(s['outline_px'], 14 if s['box'] else 0):g},0,5,0,0,0,1")
    body = ["", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    for e in sorted([*t.texts, *t.cues], key=lambda e: e["start"]):
        s = brand.styles[e["style"]]
        if e.get("reveal"):
            letters = [c for ln in e["lines"] for c in [*ln, r"\N"]][:-1]
            at = [k for k, c in enumerate(letters) if c != r"\N" and c != " "]
            order = {k: round(n * e["reveal"] * 1000) for n, k in enumerate(at)}
            text = "".join(rf"{{\alpha&HFF&\t({order[k]},{order[k] + 1},\alpha&H00&)}}{c}" if order.get(k) else c
                           for k, c in enumerate(letters))
        else:
            text = r"\N".join(re.sub(r"\*([^*]+)\*", r"{\\rkey}\1{\\r}", ln) for ln in e["lines"])
        fade = rf"\fad({s['fade'] * 1000:.0f},{s['fade'] * 1000:.0f})" if s["fade"] else ""
        body.append(f"Dialogue: 0,{ass_time(e['start'])},{ass_time(e['end'])},{e['style']},,0,0,0,,"
                    rf"{{\pos({e['x']:g},{e['y']:g}){fade}}}{text}")
    path.write_text("\n".join(head + body) + "\n", encoding="utf-8")


def cue_srt(cues: list[dict]) -> str:
    return "".join(f"{n}\n{reel.fmt_srt_time(e['start'] / FPS)} --> {reel.fmt_srt_time(e['end'] / FPS)}\n"
                   + "\n".join(e["plain"]) + "\n\n" for n, e in enumerate(cues, 1))


# ---------------------------------------------------------------- sound

STEREO = f"{reel.IN_SYNC},aformat=sample_fmts=fltp:channel_layouts=stereo"


def decode(args: list[str], chain: str, samples: int, work: Path) -> array.array:
    """Exactly `samples` stereo samples as interleaved floats."""
    raw = work / "part.f32"
    reel.run(FF + ["-v", "error", *args, "-filter_complex", f"{chain},apad,atrim=end_sample={samples},asetpts=N/SR/TB[a]",
                   "-map", "[a]", "-f", "f32le", "-c:a", "pcm_f32le", reel.media(raw)])
    data = array.array("f")
    data.frombytes(raw.read_bytes())
    if sys.byteorder == "big":
        data.byteswap()
    if len(data) != 2 * samples:
        raise ReelError(f"sound: got {len(data) // 2} samples instead of {samples}")
    return data


def add(bus: array.array, part: array.array, at: int, used: int) -> int:
    """Mix `part` in at sample `at`. `used`: samples of the bus that may hold sound already. Returns the new end."""
    if at < 0:
        part, at = part[-2 * at:], 0
    part = part[:len(bus) - 2 * at]
    a, overlap = 2 * at, max(0, min(2 * (used - at), len(part)))
    if overlap:
        bus[a:a + overlap] = array.array("f", map(float.__add__, bus[a:a + overlap], part[:overlap]))
    bus[a + overlap:a + len(part)] = part[overlap:]
    return max(used, at + len(part) // 2)


def voice_bus(t: Timeline, work: Path) -> tuple[array.array, list[str]]:
    """(the sound of all clips, clips louder or softer than the others and the gain_db that mends it).

    Each take brings one frame more at both ends, where it and its neighbour fade into each other: two frames, centred on the
    cut, without eating into the first or the last syllable."""
    bus, used = array.array("f", bytes(8 * t.frames * SPF)), 0
    levels, takes = [], []
    for i in t.items:
        if not i["audio"]:
            continue
        a, last = i["audio"], takes[-1] if takes else None
        same = i["joined"] and last and last["end"] == i["start"]
        if same and last["gain"] == a["gain"]:
            last["end"], last["tail"] = i["start"] + i["frames"], a["tail"]
            last["ids"].append(i["id"])
        else:
            # the same words on both sides of a change in level: straight fades add up to even sound, curved ones do not
            if same:
                last["out"] = "tri"
            into = "tri" if same else "qsin" if i["start"] else "nofade"  # nothing comes before the first syllable of the film
            takes.append({"ids": [i["id"]], "src": i["src"], "first": i["first"], "speed": i["speed"], "start": i["start"],
                          "end": i["start"] + i["frames"], "into": into, "out": "qsin", **a})
    edge = reel.FADE_FRAMES * SPF // 2
    for k in takes:
        lead, tail = round(k["lead"] * 48000) + edge, round(k["tail"] * 48000) + edge
        n = (k["end"] - k["start"]) * SPF + lead + tail
        begin = k["first"] * SPF - round(lead * k["speed"])  # in samples of the footage; before 0 is silence
        take = math.ceil(n * k["speed"]) + 4800
        chain = (f"[0:a:0]asettb=1/48000,asetpts=PTS-({begin}),{STEREO},"
                 + (f"highpass=f={t.brand.highpass:g}," if t.brand.highpass else "")
                 + f"apad,atrim=end_sample={take},asetpts=N/SR/TB,"
                 + (f"atempo={k['speed']:g}," if k["speed"] != 1 else "")
                 + f"volume={k['gain']:g}dB,afade=t=in:ss=0:ns={2 * edge}:curve={k['into']},"
                 f"afade=t=out:ss={n - 2 * edge}:ns={2 * edge}:curve={k['out']}")
        part = decode(["-copyts", "-vn", "-ss", f"{max(0, begin) / 48000:.6f}", "-t", f"{take / 48000 + 0.5:.6f}", "-i",
                       reel.media(k["src"]["path"])], chain, n, work)
        if talked(t, k["start"], k["end"]) and (level := rc.speech_level(frame_levels(part))) > -60:
            levels.append((k, level))  # a stretch of room tone is not a voice that is too quiet
        used = add(bus, part, k["start"] * SPF - lead, used)
    middle = sorted(x for _, x in levels)[len(levels) // 2] if levels else 0
    return bus, [even_out(k, x - middle) for k, x in levels if abs(x - middle) >= 2]


def even_out(k: dict, off: float) -> str:
    """What to write in the edit file about a take that is `off` dB louder than the others."""
    new = min(20.0, max(-30.0, round((k["gain"] - off) * 2) / 2))  # what "gain_db" may be
    todo = (f"add gain_db {new:+g}" if not k["gain"] else f"change gain_db {k['gain']:g} to {new:g}" if new != k["gain"]
            else f"gain_db {new:g} is as far as it goes")
    return f"{' and '.join(k['ids'])} {abs(off):.1f} dB too {'loud' if off > 0 else 'quiet'} ({todo})"


def clip_sound(i: dict) -> tuple[float, float, Callable[[float, float], array.array]]:
    """(first and last second of the footage that is heard, a function for the 16 kHz samples between two seconds).

    The function also knows the 0.2 s on either side, which the film does not play."""
    begin = i["first"] / FPS - i["audio"]["lead"] * i["speed"]
    end = (i["first"] + i["frames"] * i["speed"]) / FPS + i["audio"]["tail"] * i["speed"]
    start = max(0.0, begin - 0.2)
    raw = reel.mono(i["src"]["path"], "-ss", f"{start:.4f}", "-t", f"{end + 0.2 - start:.4f}")
    return begin, end, lambda a, b: raw[max(0, round((a - start) * 16000)):max(0, round((b - start) * 16000))]


def level_of(some: array.array) -> float:
    """dB of 16-bit samples; -90 is nothing."""
    return 10 * math.log10(sum(x * x for x in some) / len(some) / 32768 ** 2 + 1e-9) if len(some) else -90.0


def voice_of(begin: float, end: float, part: Callable[[float, float], array.array]) -> float:
    """How loud the voice in a clip is: 85 of 100 moments are softer."""
    inside = sorted(level_of(part(begin + k / 50 - 0.015, begin + k / 50 + 0.015)) for k in range(max(1, int((end - begin) * 50))))
    return inside[len(inside) * 17 // 20]


CUT_IN_SPEECH = 14  # dB under the voice: what is louder than that at a cut is probably still a word


def cut_points(t: Timeline) -> list[str]:
    """Clips that begin or end in the middle of a word although it is much quieter close by, with the better second."""
    out = []
    for i, after in zip(t.items, [*t.items[1:], None]):
        if not i["audio"]:
            continue
        begin, end, part = clip_sound(i)
        voice = voice_of(begin, end, part)

        def level(at: float) -> float:
            return level_of(part(at - 0.015, at + 0.015))

        for name, at, joined in (("in", begin, i.get("joined")), ("out", end, after and after.get("joined"))):
            here = level(at)
            if joined or here < voice - CUT_IN_SPEECH:
                continue
            # the quietest spot, and of about equally quiet ones the nearest
            best = min((round(at + k / 50, 2) for k in range(-8, 9) if at + k / 50 >= 0),
                       key=lambda x: (round(level(x) / 3), abs(x - at)))
            if level(best) < here - 6:
                field = (i["first"] / FPS if name == "in" else (i["first"] + i["frames"] * i["speed"]) / FPS) + best - at
                out.append(f'{i["id"]} "{name}" {field:.2f} ({here - level(best):.0f} dB quieter)')
    return out


def pitch(some: array.array) -> int | None:
    """Pitch in Hz, 70 to 400, of a short stretch of 16 kHz sound; None when it has none (a hiss, a click, a breath)."""
    middle = sum(some) / max(1, len(some))
    x = [v - middle for v in some]
    power = list(accumulate((v * v for v in x), initial=0.0))
    like = {}  # how alike the sound is to itself, this many samples later
    for lag in range(39, min(231, len(x) // 2)):
        size = math.sqrt(power[len(x) - lag] * (power[-1] - power[lag]))
        like[lag] = sum(map(operator.mul, x, x[lag:])) / size if size else 0.0
    peaks = [k for k in list(like)[1:-1] if like[k - 1] <= like[k] > like[k + 1]]
    best = max((like[k] for k in peaks), default=0.0)
    # two or three periods later it is as alike as after one: take the first
    return round(16000 / next(k for k in peaks if like[k] >= 0.9 * best)) if best >= 0.5 else None


def joints(t: Timeline) -> dict:
    """Every place where the sound of a clip begins or ends, in numbers: level and pitch of the 0.1 s that is heard next to
    the cut and of the 0.1 s that is thrown away. Levels run forward in time and are as the film plays them, with "gain_db"."""
    found, voices = [], []
    for before, i, after in zip([None, *t.items], t.items, [*t.items[1:], None]):
        if not i["audio"]:
            continue
        begin, end, part = clip_sound(i)
        gain = i["audio"]["gain"]
        voices.append((talked(t, i["start"], i["start"] + i["frames"]), voice_of(begin, end, part) + gain))
        for side, at, frame, on in (("in", begin, i["start"], i["joined"] and before["audio"]),
                                    ("out", end, i["start"] + i["frames"], after and after.get("joined") and after["audio"])):
            if on:  # the same words go on in the next item
                continue
            level = [round(level_of(part(at + k / 50, at + (k + 1) / 50)) + gain, 1) for k in range(-5, 5)]
            halves = [(level[:5], part(at - 0.1, at)), (level[5:], part(at, at + 0.1))]
            (heard, sound), (gone, outside) = halves if side == "out" else halves[::-1]
            found.append({"at": round(frame / FPS, 2), "side": side, "id": i["id"], "src": i["src"]["name"], "second": round(at, 3),
                          "heard_db": heard, "thrown_db": gone, "heard_hz": sound, "thrown_hz": outside})
    if not found:
        raise ReelError(f"{t.path}: no clip has sound")
    known = sorted(x for talks, x in voices if talks) or sorted(x for _, x in voices)
    voice = known[len(known) // 2]
    for r in found:
        for half in ("heard", "thrown"):  # of what is too quiet it would be the pitch of the room
            r[f"{half}_hz"] = pitch(r[f"{half}_hz"]) if max(r[f"{half}_db"]) > voice - CUT_IN_SPEECH else None
        near = r["thrown_db"][:2] if r["side"] == "out" else r["thrown_db"][-2:]  # the crossfade lets one frame of it through
        r["outside_db"] = round(rc.mean_db(near), 1)
        r["goes_on"] = min(near) > voice - CUT_IN_SPEECH
    return {"edit": str(t.path), "voice_db": round(voice, 1), "joints": sorted(found, key=lambda r: r["at"])}


def joints_table(r: dict) -> str:
    out = [f"The voice in this edit is at about {r['voice_db']:.0f} dB. Level every 20 ms, from 0.1 s before the point to 0.1 s after it, "
           "and the pitch of each half.",
           'At an "out" the left half is heard and the right half thrown away, at an "in" it is the other way round.',
           f"{'film':>7}  {'side':4} {'clip':12} {'src':10} {'second':>8}  {'dB before':>24} | {'dB after':24}   {'Hz':>3} | Hz"]
    for j in r["joints"]:
        (a, low), (b, high) = [(" ".join(f"{x:4.0f}" for x in j[f"{half}_db"]), j[f"{half}_hz"] or "-")
                               for half in (("heard", "thrown") if j["side"] == "out" else ("thrown", "heard"))]
        out.append(f"{j['at']:7.2f}  {j['side']:4} {j['id']:12} {j['src']:10} {j['second']:8.2f}  {a} | {b}   {low:>3} | {high:<3}"
                   + (f"  <- goes on outside at {j['outside_db']:.0f} dB" if j["goes_on"] else ""))
    marked = sum(j["goes_on"] for j in r["joints"])
    return "\n".join([*out, f"{len(r['joints'])} points, {marked} marked: there a word may be cut in half, or somebody else may "
                      "begin to speak (another pitch). Look at the loudest first; move the point to a quiet place, or mute "
                      "the frame"])


def loudness(bus: array.array, work: Path) -> float:
    raw = work / "level.f32"
    half = 48000  # half a second, both sides: the meter counts in blocks of 0.4 s and hears nothing in less
    write_f32(bus * math.ceil(half / len(bus)) if 0 < len(bus) < half else bus, raw)
    log = reel.run(FF + ["-v", "info", "-f", "f32le", "-ar", "48000", "-ac", "2", "-i", reel.media(raw), "-af", "ebur128",
                         "-f", "null", "-"]).stderr
    raw.unlink()
    level = reel.read_lufs(log)
    return level if level is not None and level > -69.9 else -math.inf  # -70 is how the meter says "nothing"


def encoded(wav: Path, work: Path) -> tuple[float, float]:
    """(loudness, true peak) of this sound as the film will have it."""
    aac = work / "encoded.m4a"
    reel.run(FF + ["-v", "error", "-i", reel.media(wav), *reel.AAC, reel.media(aac)])
    log = reel.run(FF + ["-v", "info", "-i", reel.media(aac), "-af", "ebur128=peak=true", "-f", "null", "-"]).stderr
    aac.unlink()
    return reel.read_lufs(log), reel.read_peak(log)


def write_f32(bus: array.array, path: Path) -> None:
    if sys.byteorder == "big":
        bus = array.array("f", bus)
        bus.byteswap()
    with path.open("wb") as f:
        bus.tofile(f)


def frame_levels(bus: array.array) -> list[float]:
    """Level of every 20 ms in dB, from every fourth sample of one side."""
    return rc.step_levels(bus, 1920, 8)


def speaking(bus: array.array) -> list[bool]:
    """For every 20 ms: is someone speaking, or about to, or just done?"""
    levels = frame_levels(bus)
    floor = rc.speech_level(levels) - 20
    loud = [x > max(floor, -60) for x in levels]
    hold = 25  # half a second on either side, so the music does not pump between words
    out, near = [], -hold - 1
    ahead = [n for n, x in enumerate(loud) if x]
    k = 0
    for n in range(len(loud)):
        while k < len(ahead) and ahead[k] < n:
            near, k = ahead[k], k + 1
        out.append(n - near <= hold or (k < len(ahead) and ahead[k] - n <= hold))
    return out


def duck(music: array.array, talk: list[bool], db: float) -> None:
    """Lower the music by `db` while someone speaks, in ramps of 0.3 s."""
    low, step, g = 10 ** (-db / 20), 2 * 960, 1.0
    if talk and talk[0]:
        g = low
    change = (1 - low) / 15
    for n, on in enumerate(talk):
        target = max(low, g - change) if on else min(1.0, g + change)
        a = n * step
        block = music[a:a + step]
        if target == g:
            if g != 1:
                music[a:a + step] = array.array("f", [x * g for x in block])
        else:
            slope = (target - g) / len(block)
            music[a:a + step] = array.array("f", [x * (g + slope * j) for j, x in enumerate(block)])
        g = target


def soft_sentences(t: Timeline, bus: array.array) -> list[str]:
    """Sentences much softer than the others, inside a clip too: two people in one take are rarely equally loud.
    Text on screen while nobody speaks is left out."""
    levels, said = frame_levels(bus), []
    labels = [e for e in t.shown if sum(x.isalpha() for x in "".join(e["plain"])) < 4]  # a score, a name on a diagram: nobody says it
    for e in [*t.cues, *t.shown]:
        if e in labels or silent(t, e):
            continue
        part = levels[round(e["start"] / FPS * 50):round(e["end"] / FPS * 50)]
        if part and e["end"] - e["start"] < 6 * FPS and (x := rc.speech_level(part)) > -60:
            said.append((e["start"], x, "".join(e["plain"])))
    middle = sorted(x for _, x, _ in said)[len(said) // 2] if said else 0
    return [f'{a / FPS:.1f}s "{text}" {x - middle:+.0f} dB' for a, x, text in sorted(said) if x < middle - 7]


def mix(t: Timeline, work: Path, wav: Path) -> dict:
    total = t.frames * SPF
    bus, uneven = voice_bus(t, work)
    soft = soft_sentences(t, bus)
    # where nobody speaks in the whole film, the clips only bring the sound of the place: no voice that the music has to stay below
    voice = loudness(bus, work) if talked(t, 0, t.frames) else -math.inf
    music, used = array.array("f", bytes(8 * total)), 0
    for m in t.music:
        n = (m["end"] - m["start"]) * SPF
        sec = n / 48000
        have = float(reel.ffprobe(m["src"]["path"])["format"].get("duration") or 0) - m["in"]
        if have < sec - 0.05 and not m["loop"]:
            raise ReelError(f'music {m["src"]["name"]}: {have:.1f}s left from "in", the film needs {sec:.1f}s; end it with '
                            '"until", or add "loop": true')
        args = [*(["-stream_loop", "-1"] if m["loop"] else []), "-vn", "-ss", f"{m['in']:.6f}", "-i", reel.media(m["src"]["path"])]
        part = decode(args, f"[0:a:0]{STEREO}", n, work)
        level = loudness(part, work)
        if not math.isfinite(level):
            raise ReelError(f'music {m["src"]["name"]} is silent there')
        gain = (voice if math.isfinite(voice) else reel.LOUD_I) - t.brand.below - level + m["gain"]
        raw = work / "music.f32"
        write_f32(part, raw)
        part = decode(["-f", "f32le", "-ar", "48000", "-ac", "2", "-i", reel.media(raw)],
                      f"[0:a:0]volume={gain:.2f}dB,afade=t=in:d={m['fade_in']:g},"
                      f"afade=t=out:st={max(0, sec - m['fade_out']):.4f}:d={max(0.01, m['fade_out']):g}", n, work)
        raw.unlink()
        used = add(music, part, m["start"] * SPF, used)
    if t.music:
        if math.isfinite(voice):
            duck(music, speaking(bus), t.brand.duck)
        add(bus, music, 0, total)
    del music
    for s in t.sfx:
        part = decode(["-vn", "-i", reel.media(s["src"]["path"])], f"[0:a:0]{STEREO},volume={s['gain']:g}dB",
                      round(s["sec"] * 48000), work)
        add(bus, part, s["start"] * SPF, total)
    raw = work / "mix.f32"
    level = loudness(bus, work)
    write_f32(bus, raw)
    del bus
    if not math.isfinite(level):
        raise ReelError("the film has no sound at all")
    # One gain for the whole film and a limiter for the peaks, not loudnorm: that one turns to riding the level by itself.
    # Both are set by what is heard after the encoder, which makes peaks higher again, by 2 dB in some speech.
    gain, top, end = reel.LOUD_I - level, reel.LOUD_TP - 1, t.frames / FPS - reel.FADE_FRAMES / FPS
    for _ in range(8):
        reel.run(FF + ["-v", "error", "-f", "f32le", "-ar", "48000", "-ac", "2", "-i", reel.media(raw), "-af",
                       f"volume={gain:.3f}dB,afade=t=in:d={reel.EDGE_FADE},afade=t=out:st={end:.4f}:d={reel.FADE_FRAMES / FPS:.4f},"
                       f"aresample=192000,alimiter=limit={10 ** (top / 20):.4f}:attack=3:release=60:level=0:latency=1,"
                       f"aresample=48000,apad,atrim=end_sample={total}", "-c:a", "pcm_s24le", reel.media(wav)])
        made, peak = encoded(wav, work)
        quiet, high = reel.LOUD_I - made, peak - reel.LOUD_TP
        if abs(quiet) <= 0.2 and high <= 0:
            break
        gain += quiet
        if high > 0:
            top -= high + 0.1
    raw.unlink()
    return {"voice_lufs": voice if math.isfinite(voice) else None, "gain_db": round(gain, 2), "lufs": made,
            "uneven": uneven, "soft": soft}


# ---------------------------------------------------------------- render

def join(t: Timeline, files: list[Path], wav: Path, size: tuple[int, int], crf: int, work: Path, out: Path) -> None:
    w, h = size
    listing = ["ffconcat version 1.0"]
    for f, p in zip(files, t.pieces):
        name = reel.media(f).replace("'", "'\\''")
        listing += [f"file 'file:{name}'", f"duration {p['frames'] / FPS:.6f}"]
    (work / "pieces.ffconcat").write_text("\n".join(listing) + "\n", encoding="utf-8")
    write_ass(t, work / "text.ass", work / "fonts")
    inputs = [*reel.DECODE, "-f", "concat", "-safe", "0", "-i", "pieces.ffconcat", "-i", reel.media(wav)]
    graph, last = [f"[0:v:0]settb=1/{FPS},setpts=N[v0]"], "v0"
    for n, s in enumerate(t.stickers, 1):
        inputs += ["-i", reel.media(s["src"]["path"])]
        graph.append(f"[{n + 1}:v:0]format=rgba,scale={max(2, round(s['width'] * w / W))}:-1:flags=lanczos,{TO709},"
                     f"format=yuva420p[s{n}]")
        graph.append(f"[{last}][s{n}]overlay={s['x'] * w / W:.1f}-w/2:{s['y'] * h / H:.1f}-h/2:format=yuv420:eof_action=repeat:"
                     f"enable='between(n,{s['start']},{s['end'] - 1})'[v{n}]")
        last = f"v{n}"
    text = "ass=text.ass:fontsdir=fonts," if t.texts or t.cues else ""
    graph.append(f"[{last}]{text}{TAG709},format=yuv420p[v]")
    log = reel.run(FF + ["-v", "level+error"] + inputs + ["-filter_complex", ";".join(graph), "-map", "[v]", "-map", "1:a:0",
                   "-r", str(FPS), "-fps_mode", "cfr"] + reel.X264 + ["-crf", str(crf), "-g", str(FPS)] + reel.DELIVERY +
                   reel.REC709 + ["-map_metadata", "-1", *reel.AAC, "-movflags", "+faststart", reel.media(out)], cwd=work).stderr
    if errors := reel.error_lines(log):
        raise ReelError(f"ffmpeg reported an error while joining the film: {errors[0][:300]}")


def render(path: Path, out: Path, size: tuple[int, int] = (W, H), crf: int = 18, force: bool = False,
           check_only: bool = False, final: bool = True, pin: bool = False) -> dict:
    """Make the film and its .srt (or .heard.srt) and .cuts.json. Returns what `reel qc` needs, plus the checks of the edit itself."""
    if not 0 <= crf <= 51:
        raise ReelError("--crf must be 0 to 51")
    t = Timeline(path, pin)
    advice = advise(t, final)
    better = cut_points(t)
    advice.append(("cut_points", None if better else True, f"cut into a sound, quieter close by: {', '.join(better)}" if better
                   else "no clip cuts into a word while it is quieter close by"))
    if check_only:
        return {"frames": t.frames, "advice": advice, "qc_allow": t.allow}
    if out.suffix.lower() != ".mp4":
        raise ReelError(f"{out}: the finished film must be an .mp4 file")
    reel.keep_inputs(out, [s["path"] for s in t.sources.values()])
    cuts_json, srt = out.with_suffix(".cuts.json"), out.with_suffix(".srt")
    if out.exists() and not force and not cuts_json.is_file():
        raise ReelError(f"{out} exists and has no .cuts.json next to it, so it may be original footage; choose another "
                        "name, or add --force to replace it")
    began, store = time.time(), t.dir / "work" / "pieces"
    made = [render_piece(t, p, size, store) for p in t.pieces]
    with tempfile.TemporaryDirectory(prefix="reel-") as tmp, reel.part_file(out) as part:
        work = Path(tmp)
        sound = mix(t, work, work / "mix.wav")
        join(t, [f for f, _ in made], work / "mix.wav", size, crf, work, part)
        if (got := packets(part)) != t.frames:
            raise ReelError(f"the film has {got} frames instead of {t.frames}")
    text, warnings = cue_srt(t.cues), []
    if t.cues:
        if note := reel.keep_edited_srt(srt, cuts_json, text):
            warnings.append(note)
        srt.write_text(text, encoding="utf-8", newline="")
    elif srt.exists():  # subtitles of an earlier version, which this film does not have
        if note := reel.keep_edited_srt(srt, cuts_json, text):
            warnings.append(note)
        srt.unlink(missing_ok=True)
    # The words are in the picture: no subtitles, but `relisten` and whoever reviews the film need what is said.
    said_srt, lines = out.with_suffix(".heard.srt"), [h for h in t.heard or [] if h["kept"] >= 0.5 and h["plain"]]
    if lines and not t.cues:
        said_srt.write_text(cue_srt(lines), encoding="utf-8", newline="")
    else:
        said_srt.unlink(missing_ok=True)
    names = list(t.sources)
    talk = [b["start"] for a, b in zip(t.items, t.items[1:]) if a["audio"] and b["audio"] and not b["joined"]]
    meta = {"output": str(out), "sha256": reel.sha256(out), "srt_sha256": reel.sha256(srt) if t.cues else None,
            "heard": said_srt.name if lines and not t.cues else None,
            "frames": t.frames, "duration": round(t.frames / FPS, 6), "size": list(size),
            "cuts": [round(p["start"] / FPS, 6) for p in t.pieces[1:]], "sound_cuts": [round(f / FPS, 6) for f in talk],
            "segments": [{"item": p["item"], "source": p["src"]["path"].name, "source_index": names.index(p["src"]["name"]),
                          "in": p["first"] / FPS, "frames": round(p["frames"] * p["speed"])}
                         for p in t.pieces if p["src"] and p["src"]["kind"] == "footage"],
            "timeline": path.name, "timeline_sha256": reel.sha256(path), "brand_sha256": reel.sha256(t.brand.path),
            "sources": {n: s["sha256"] for n, s in t.sources.items()}, "qc_allow": t.allow, "sound": sound, "warnings": warnings,
            "pieces": len(made), "pieces_made": sum(new for _, new in made), "seconds": round(time.time() - began, 1)}
    cuts_json.write_text(json.dumps(meta, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    advice.append(("voice_level", None if sound["uneven"] else True, f"against the other clips: {'; '.join(sound['uneven'])}"
                   if sound["uneven"] else "all clips about as loud"))
    if t.cues or t.shown:
        advice.append(("soft_sentences", None if sound["soft"] else True, f"hard to hear on a phone: {', '.join(sound['soft'])}; split the clip "
                       'there and give that part its own "gain_db"' if sound["soft"] else "no sentence much softer than the others"))
    return meta | {"advice": advice, "srt": str(srt) if t.cues else None}
