"""Measurements behind `reel qc`: plain functions on numbers and text, no ffmpeg, stdlib only.

reel.py decodes the film once for the picture (18x32 grey thumbnails) and once for the sound (level every 20 ms)
and hands the result to these functions. Rules and thresholds: docs/QUALITY.md section 1.
"""
from __future__ import annotations

import math
import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections.abc import Sequence

FPS = 30

# ---------------------------------------------------------------- sound: levels in dB, one value per 20 ms

LEVELS_PER_SEC = 50
SILENT_DB = -120.0


def _power(db: float) -> float:
    return 10 ** (db / 10)


def mean_db(levels: list[float]) -> float:
    """Energy mean, the way the ear adds up sound (a plain mean of dB values is too low)."""
    if not levels:
        return SILENT_DB
    return max(10 * math.log10(max(sum(map(_power, levels)) / len(levels), 1e-12)), SILENT_DB)


def step_levels(audio: Sequence[float], step: int, every: int = 1) -> list[float]:
    """dB of every `step` samples (full scale is 1), from one sample in `every`: enough for a level, and much faster."""
    return [10 * math.log10(sum(x * x for x in some) / len(some) + 1e-12)
            for some in (audio[a:a + step:every] for a in range(0, len(audio), step))]


def speech_level(levels: list[float]) -> float:
    """How loud the talking is: energy mean of the louder half, so pauses do not pull it down."""
    return mean_db(sorted(levels)[len(levels) // 2:])


def quiet_spans(levels: list[float], below: float, min_len: float) -> list[tuple[float, float]]:
    """Stretches of at least min_len seconds under `below` dB. Levels are smoothed over 60 ms to skip short clicks."""
    n = len(levels)
    smooth = [mean_db(levels[max(0, i - 1):i + 2]) for i in range(n)]
    spans, start = [], None
    for i, v in enumerate(smooth + [math.inf]):
        if v < below and start is None:
            start = i
        elif v >= below and start is not None:
            # smoothing makes the quiet window next to a loud one look loud: give one window back at each side
            a, b = (start - 1 if start else 0), min(i + 1, n)
            if (b - a) / LEVELS_PER_SEC >= min_len - 1e-9:
                spans.append((a / LEVELS_PER_SEC, b / LEVELS_PER_SEC))
            start = None
    return spans


def sound_holes(levels: list[float], cuts: list[float]) -> list[tuple[float, float]]:
    """Stretches with hardly any sound: 0.2 s under -45 dB at a cut (or up to 0.3 s from one), 0.4 s under -60 dB anywhere."""
    at_cuts = [(a, b) for a, b in quiet_spans(levels, -45, 0.2) if any(a - 0.3 <= c <= b + 0.3 for c in cuts)]
    return sorted(at_cuts + [(a, b) for a, b in quiet_spans(levels, -60, 0.4)
                             if not any(a < d and c < b for c, d in at_cuts)])


def lost_channels(left: list[float], right: list[float], mono: list[float],
                  speech: float) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """(times with sound on one side only, times when left and right cancel out), looked at every 0.1 s.

    Looked at in pieces of 2 s: over a whole film, a stretch with one dead side passes for a pause.
    """
    hop = LEVELS_PER_SEC // 10
    win = 2 * LEVELS_PER_SEC - hop  # so that any 2 s hold a whole window, wherever they begin
    one: list[list[int]] = []
    gone: list[list[int]] = []
    last = max(len(left) - win, 0)
    for i in [*range(0, last, hop), last]:
        lf, rt, mid = (mean_db(ch[i:i + win]) for ch in (left, right, mono))
        both = mean_db([lf, rt])
        if both < speech - 12:
            continue
        for wrong, out in ((abs(lf - rt) > 20, one), (both - mid > 10, gone)):
            if wrong and out and i <= out[-1][1]:
                out[-1][1] = i + win
            elif wrong:
                out.append([i, i + win])
    n = len(left)
    return tuple([(a / LEVELS_PER_SEC, min(b, n) / LEVELS_PER_SEC) for a, b in found] for found in (one, gone))


def cuts_on_sound(levels: list[float], cuts: list[float], speech: float, within: float = 12.0) -> list[float]:
    """Cuts with talking right up to the edge on either side: the likely places for half a syllable.

    Looks 40-80 ms away from the cut, outside the crossfade. Measured on synthetic speech: cuts in a pause sit
    about 34 dB under the speech, cuts in the middle of a syllable within 4 dB of it.
    """
    out = []
    for c in cuts:
        k = round(c * LEVELS_PER_SEC)
        before, after = levels[max(0, k - 4):max(0, k - 2)], levels[k + 2:k + 4]
        if max(mean_db(before), mean_db(after)) > speech - within:
            out.append(c)
    return out


# ---------------------------------------------------------------- picture: thumbnails, one bytes object per frame

TW, TH = 18, 32  # one cell is 60x60 px of a 1080x1920 film
CELLS = TW * TH


def difference(a: bytes, b: bytes) -> float:
    """Mean absolute grey difference, 0-255."""
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def steps(thumbs: list[bytes]) -> list[float]:
    """Difference of every frame from the one before it; the first frame has none, so 0."""
    return [0.0] + [difference(a, b) for a, b in zip(thumbs, thumbs[1:])]


def flash_frames(step: list[float], thumbs: list[bytes] | None = None, longest: int = 5) -> list[tuple[int, int]]:
    """Shots of 1-5 frames as (first frame, length): a big step in and a big step out, with no other cut nearby.

    "No other cut nearby" leaves out fast dissolves and montages, so a stray frame 1-5 frames from a real cut is not
    found. At the start and end of the film one step is enough, if it stands out. With `thumbs`, a frame half-way
    between the pictures before and after it (a dip to black, a wipe) is no shot. ffmpeg's scdet is no help here: it
    reports the step into a one-frame flash but not the step out of it.
    """
    n, hard = len(step), []
    for i in range(1, n):
        near = sorted(step[max(1, i - 8):i] + step[i + 1:i + 9])
        if step[i] >= 3 and step[i] >= 4 * (near[len(near) // 2] if near else 0) + 1:
            hard.append(i)

    def stands_out(i: int) -> bool:
        return step[i] >= 3 * max(step[max(1, i - 8):i] + step[i + 1:i + 9], default=0)
    found, edges = [], [0, *hard, n]
    for a, b in zip(edges, edges[1:]):
        real = [x for x in (a, b) if 0 < x < n]
        if (not real or b - a > longest or min(step[x] for x in real) < 8
                or any(a - longest <= x <= b + longest for x in hard if x not in (a, b))
                or len(real) == 1 and not stands_out(real[0])):
            continue
        if len(real) == 2 and thumbs and difference(thumbs[a - 1], thumbs[b]) > 0.9 * (step[a] + step[b]):
            continue
        found.append((a, b - a))
    return found


# relative luminance of a grey value (sRGB curve), as WCAG defines it
_LUM = [(g / 255 / 12.92) if g / 255 <= 0.04045 else ((g / 255 + 0.055) / 1.055) ** 2.4 for g in range(256)]


def _swings(cell: bytes) -> list[int]:
    """Frames at which one cell completes a luminance swing of 0.1 or more, peak to valley, darker side under 0.8."""
    out: list[int] = []
    ext, direction = _LUM[cell[0]], 0
    for i, g in enumerate(cell):
        v = _LUM[g]
        if direction and (v - ext) * direction > 0:
            ext = v  # still moving the same way: the peak moves along
        elif abs(v - ext) >= 0.1 and min(v, ext) < 0.8:
            direction, ext = (1 if v > ext else -1), v
            out.append(i)
    return out


def strobing(thumbs: list[bytes], fps: int = FPS) -> list[tuple[float, float]]:
    """Seconds with more than three flashes, as (start, end): WCAG 2.2 "general flash".

    A flash is a pair of opposite swings. It counts when at least a quarter of any 341x256 CSS px block flashes;
    with the film shown 360 CSS px wide that block is about 17x13 cells. Saturated red flashes are not covered.
    """
    if not thumbs:
        return []
    film, need = b"".join(thumbs), 8  # 8 swings = 4 flashes
    per_row: dict[int, list[int]] = {}  # window start -> flashing cells in each row
    for c in range(CELLS):
        cell = film[c::CELLS]
        if _LUM[max(cell)] - _LUM[min(cell)] < 0.1:
            continue
        t, windows = _swings(cell), set()
        for a, b in zip(t, t[need - 1:]):
            windows.update(range(max(0, b - fps + 1), a + 1))
        for s in windows:
            per_row.setdefault(s, [0] * TH)[c // TW] += 1
    block_w, block_h = round(341 / 360 * TW), round(256 / 640 * TH)
    area = 0.25 * block_w * block_h
    bad = sorted(s for s, rows in per_row.items()
                 if any(sum(rows[y:y + block_h]) >= area for y in range(TH - block_h + 1)))
    out: list[list[int]] = []
    for s in bad:
        if out and s <= out[-1][1]:  # the second that starts here overlaps the stretch before
            out[-1][1] = s + fps
        else:
            out.append([s, s + fps])
    return [(a / fps, min(b, len(thumbs)) / fps) for a, b in out]


def repeated_pictures(thumbs: list[bytes], at_least: int = 30) -> list[tuple[int, int, int]]:
    """The same moving picture shown twice, as (first frame, frame of the repeat, length).

    A match must hold for about 1.5 s or more at one fixed distance and be much better than the same comparison
    6 frames off, otherwise every still talking head would match itself. Repeats at another zoom are not found.
    """
    win, off, n = 15, 6, len(thumbs)
    if n < 2 * at_least:
        return []

    def quarters(t: bytes) -> tuple[float, ...]:  # block means: their difference is a lower bound of difference()
        rows = [t[y * TW:(y + 1) * TW] for y in range(TH)]
        return tuple(sum(sum(r[x:x + TW // 3]) for r in rows[y:y + TH // 4]) / (TW // 3 * TH // 4)
                     for y in range(0, TH, TH // 4) for x in range(0, TW, TW // 3))

    def apart(i: int, lag: int) -> float:
        return sum(difference(thumbs[k], thumbs[k + lag]) for k in range(i, i + win)) / win

    means = [sum(t) / CELLS for t in thumbs]
    blocks = [quarters(t) for t in thumbs]
    order = sorted(range(n), key=means.__getitem__)
    ranked = [means[i] for i in order]
    limit, hits = 1.2, []
    for i in range(0, n - win, win):
        mid = i + win // 2
        near = order[bisect_left(ranked, means[mid] - limit):bisect_right(ranked, means[mid] + limit)]
        rough = sorted((sum(abs(x - y) for x, y in zip(blocks[mid], blocks[j])) / 12, j)
                       for j in near if j >= mid + at_least)
        best = sorted((difference(thumbs[mid], thumbs[j]), j) for r, j in rough[:40] if r <= limit)[:3]
        for _, j in best:
            lag = j - mid
            if i + win - 1 + lag + off >= n:
                continue
            same = apart(i, lag)
            if same <= limit:
                other = min(apart(i, lag - off), apart(i, lag + off))
                if other >= 0.3 and same <= 0.4 * other:
                    hits.append((i, lag))
                    break
    runs: list[list[int]] = []  # first window, last window, lag
    for i, lag in hits:
        if runs and abs(lag - runs[-1][2]) <= 1 and i - runs[-1][1] <= win:
            runs[-1][1] = i
        else:
            runs.append([i, i, lag])
    return [(a, a + lag, b - a + win) for a, b, lag in runs if b - a + win >= at_least]


# ---------------------------------------------------------------- edit list

def reused_footage(segments: list[dict]) -> list[tuple[int, int, int]]:
    """Stretches that show the same source frames, as (number, number, shared frames); numbered from 1."""
    out = []
    for i, a in enumerate(segments):
        for j, b in enumerate(segments[i + 1:], start=i + 1):
            if (a["source"], a.get("source_index")) != (b["source"], b.get("source_index")):
                continue
            fa, fb = round(a["in"] * FPS), round(b["in"] * FPS)
            shared = min(fa + a["frames"], fb + b["frames"]) - max(fa, fb)
            if shared > 0:
                out.append((i + 1, j + 1, shared))
    return out


# ---------------------------------------------------------------- subtitles

GAP_FRAMES = 2  # space between two subtitles that follow each other
MIN_CUE, MAX_CUE = 0.8, 7.0  # seconds on screen
SPEED_WARN, SPEED_FAIL = 9.0, 11.0  # characters per second


# (seconds, characters per second) a text needs: a doubt below the first pair, a problem below the second
READING = {"spoken": ((1.2, SPEED_WARN), (0.0, SPEED_FAIL)), "silent": ((2.0, 4.5), (1.0, 9.0))}


def text_width(s: str) -> float:
    """Width in full-width characters, as a Chinese font draws it."""
    total, joined = 0.0, False
    for c in unicodedata.normalize("NFC", s):
        if c == "\u200d":  # zero-width joiner: the next emoji is drawn into the one before
            joined = True
            continue
        cat, wide = unicodedata.category(c), unicodedata.east_asian_width(c)
        if joined or cat in ("Mn", "Me", "Cf") or "\U0001f3fb" <= c <= "\U0001f3ff":
            joined = False  # combining marks, invisible characters and skin tones take no room
        elif wide in "WF" or (wide == "A" and cat[0] != "L" and c not in "“”‘’·°"):
            total += 1  # "ambiguous" symbols such as … — ① are full width in a Chinese font
        else:
            total += 0.5
    return total


def reading_length(lines: list[str]) -> float:
    """Characters to read: punctuation and spaces do not count, two digits or Latin letters count as one."""
    return text_width("".join(c for ln in lines for c in ln if unicodedata.category(c)[0] not in "PZC"))


def cue_layout(cue: dict, max_width: float) -> list[str]:
    lines = [ln for ln in cue["lines"] if ln.strip()]
    if not lines:
        return ["no text"]
    out = [f"{len(lines)} lines (max 2)"] if len(lines) > 2 else []
    return out + [f"line '{ln}' is {text_width(ln):g} wide (max {max_width:g})"
                  for ln in lines if text_width(ln) > max_width]


_STYLE = [
    (r"。", "full stop: leave it out"),
    (r"[,，、]\s*$", "line ends with a comma"),
    # judged by the Chinese text around the mark: 10:30, 1,000, 3:1, "Dr. Lin" and a web address are fine
    (r"[\u3000-\u9fff\uff00-\uffef]\s*[,!?;:]|[,!?;](?=\s*[\u3400-\u9fff])|:(?=[\u3400-\u9fff])"
     r"|[\u3400-\u9fff].*[!?;:]\s*$", "half-width punctuation: use ，！？；："),
    (r"[\u3400-\u9fff」』）]\s*(?:\.(?![\dA-Za-z.])|[()])|[()](?=\s*[\u3400-\u9fff])",
     "half-width full stop or bracket: leave the stop out, use （）"),
    (r"\.{2,}|⋯|…{2,}|…\.", "ellipsis: use one …"),
    (r"[０-９]", "full-width digit: use 0-9"),
    (r"[！？!?]{2,}", "doubled ！？: use one"),
]


def cue_style(cue: dict) -> list[str]:
    return [msg for pattern, msg in _STYLE if any(re.search(pattern, ln) for ln in cue["lines"])]


def reading_time(stays: list[tuple[str, float, float, bool]]) -> tuple[list[str], list[str]]:
    """(problems, doubts) for texts given as (text, second it comes, seconds on screen, is it spoken too)."""
    bad, doubt = [], []
    for text, at, sec, spoken in stays:
        if not (n := reading_length([text])):
            continue  # a lone question mark is not read
        want, least = (max(low, n / speed) - sec for low, speed in READING["spoken" if spoken else "silent"])
        if want > 0.02:  # less than a frame
            (bad if least > 0.02 else doubt).append(f'"{text}" {at:.1f}s: on screen for {sec:.2f}s, {n / sec:.1f} characters per second, '
                                                    f"{want:.2f}s missing")
    return bad, doubt


def cue_timing(cues: list[dict], cuts: list[float]) -> tuple[list[str], list[str]]:
    """(problems, doubts) in reading speed, time on screen, gaps and closeness to cuts."""
    bad, doubt = [], []
    for n, c in enumerate(cues):
        name, sec = f"cue {c['index']}", c["end"] - c["start"]
        if sec <= 0:
            continue  # reported with the layout
        speed = reading_length(c["lines"]) / sec
        if speed > SPEED_WARN + 0.05:
            (bad if speed > SPEED_FAIL + 0.05 else doubt).append(
                f"{name}: {speed:.1f} characters per second (aim for {SPEED_WARN:g}, at most {SPEED_FAIL:g})")
        if sec < MIN_CUE - 0.002:
            doubt.append(f"{name}: on screen for {sec:.2f}s (at least {MIN_CUE:g}s)")
        elif sec > MAX_CUE + 0.002:
            doubt.append(f"{name}: on screen for {sec:.2f}s (at most {MAX_CUE:g}s)")
        if n:
            gap = round((c["start"] - cues[n - 1]["end"]) * FPS)
            if 0 <= gap < FPS // 2 and gap != GAP_FRAMES:
                doubt.append(f"{name}: {gap} frames after the one before (want {GAP_FRAMES}, or {FPS // 2} and more)")
        for cut in cuts:
            for edge, what in ((c["start"], "starts"), (c["end"], "ends")):
                d = round((edge - cut) * FPS)
                if 0 < abs(d) <= 7 and not (what == "ends" and d == -GAP_FRAMES):
                    side = "after" if d > 0 else "before"
                    doubt.append(f"{name}: {what} {abs(d)} frames {side} the cut at {cut:.2f}s")
    return bad, doubt
