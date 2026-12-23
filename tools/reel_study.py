"""reel study: look through a finished film closely enough to learn from it.

Someone who only samples a film misses how it is made: a title that grows with the voice, a last sentence that runs
into the first one. This measures the whole film and lays out every half second, so that nothing is skipped.
"""
from __future__ import annotations

import array
import json
import math
import re
from pathlib import Path

import reel
from reel import DECODE, FF, ReelError

CUT, CHANGE = 0.25, 0.06  # how different two frames are, 0 to 1: a new shot; a title, a dimmed picture, a jump in framing
GRID = (54, 96)  # the small grey copy of the film used to find the parts that never move
SHEET = 40  # frames on one sheet


def changes(path: Path) -> list[tuple[float, float]]:
    """[(seconds, how different from the frame before)] for every frame that differs clearly."""
    log = reel.run(FF + ["-v", "error", *DECODE, "-i", reel.media(path), "-an", "-vf",
                         f"scale=270:-2,select='gte(scene,{CHANGE})',metadata=print:file=-", "-f", "null", "-"]).stdout
    found = re.findall(r"pts_time:([\d.]+).*?scene_score=([\d.]+)", log, re.S)
    out: list[tuple[float, float]] = []
    for at, score in ((float(a), float(b)) for a, b in found):
        if out and at - out[-1][0] < 0.25:  # one change spread over a few frames
            out[-1] = (out[-1][0], max(out[-1][1], score))
        else:
            out.append((at, score))
    return out


def pictures(path: Path, *options: str, thin: str = "") -> list[bytes]:
    w, h = GRID
    raw = reel.run(FF + ["-v", "error", *DECODE, *options, "-i", reel.media(path), "-an", "-vf",
                         f"{thin}scale={w}:{h}:flags=area", "-f", "rawvideo", "-pix_fmt", "gray", "-"], binary=True).stdout
    return [raw[k:k + w * h] for k in range(0, len(raw) - w * h + 1, w * h)]


def bands(frames: list[bytes]) -> list[int]:
    """Height in pixels of 1920 of what never moves at the top and at the bottom: the banners."""
    w, h = GRID
    if len(frames) < 4:
        return [0, 0]

    def still(row: int) -> bool:
        moved = 0
        for x in range(w):
            seen = sorted(f[row * w + x] for f in frames)
            moved += seen[len(seen) * 9 // 10] - seen[len(seen) // 10] > 12
        return moved <= w // 5  # part of a banner may move: a sticker, an animated logo

    top = next((r for r in range(h) if not still(r)), h)
    low = next((r for r in range(h) if not still(h - 1 - r)), h)
    return [0, 0] if top == h else [top * 1920 // h, low * 1920 // h]


def sound(path: Path) -> dict:
    raw = array.array("h")
    raw.frombytes(reel.run(FF + ["-v", "error", "-i", reel.media(path), "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                           binary=True).stdout)
    step = 800  # 50 ms
    level = sorted(10 * math.log10(sum(x * x for x in raw[k:k + step:2]) / (step / 2) / 32768 ** 2 + 1e-10)
                   for k in range(0, len(raw) - step + 1, step))
    if not level:
        return {}
    voice, under = level[len(level) * 9 // 10], level[len(level) // 20]
    return {"voice_db": round(voice, 1), "quietest_db": round(under, 1), "below_voice_db": round(voice - under, 1)}


def study(path: Path, out: Path, every: float = 0.5) -> dict:
    info = reel.describe(reel.ffprobe(path))
    if not info["video"]:
        raise ReelError(f"{path}: no picture")
    if not 0.1 <= every <= 5:
        raise ReelError("--every must be 0.1 to 5 seconds")
    length = info["video"]["duration"]
    out.mkdir(parents=True, exist_ok=True)
    found = changes(path)
    cuts = [round(a, 2) for a, s in found if s >= CUT]
    small = [round(a, 2) for a, s in found if s < CUT]
    shots = [b - a for a, b in zip([0.0, *cuts], [*cuts, length])]
    marks = [0.0, *(a for a, _ in found), length]
    calm = max(((b - a, a) for a, b in zip(marks, marks[1:])))
    frames = pictures(path, thin="fps=2,")
    last = pictures(path, "-sseof", "-0.5")
    sheets = []
    for n in range(math.ceil(length / (SHEET * every) - 1e-6)):
        name = out / f"sheet_{n + 1:02d}.jpg"
        made = reel.sheet(path, name, n * SHEET * every, every)
        sheets.append({"file": name.name, "from": made["times"][0][0], "to": made["times"][-1][-1]})
    r = {
        "film": path.name, "seconds": round(length, 2), "size": [info["video"]["width"], info["video"]["height"]],
        "cuts": cuts, "small_changes": small,
        "shot_seconds": {"average": round(length / len(shots), 2), "longest": round(max(shots), 2)},
        "changes_in_first_3s": sum(a < 3 for a, _ in found),
        "longest_without_change": {"seconds": round(calm[0], 2), "from": round(calm[1], 2)},
        "banner_px_of_1920": bands(frames),
        "last_frame_to_first": round(sum(abs(a - b) for a, b in zip(frames[0], last[-1])) / len(last[-1]), 1),
        "sound": sound(path) if info["audio"] else {},
        "sheets": sheets,
    }
    try:
        import reel_listen
        tokens, level = reel_listen.listen(path)
        lines = reel_listen.rows(tokens, level)
        texts = reel_listen.ask({"op": "convert", "to": "s2tw", "texts": [t for *_, t in lines]})["texts"]
        r["said"] = [[round(a, 1), t] for (a, *_), t in zip(lines, texts)]
        r["warnings"] = ["the words are a machine draft; read the subtitles in the picture as well"]
    except ReelError as e:
        r["warnings"] = [f"no transcript: {e}"]
    (out / "study.json").write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
    return r
