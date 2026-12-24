"""reel transcribe, voices, second-ear, pieces and relisten: turn speech into text, and tell voices apart, on this computer.

The recognizer lives in its own Python environment (tools/asr/setup.py installs it); this file only needs the standard
library. The text it gives is a draft: names, numbers and words that sound alike must be read by someone who knows the
subject, and it knows when a word starts but not when it ends.
"""
from __future__ import annotations

import array
import csv
import difflib
import io
import json
import math
import os
import re
import subprocess as sp
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import reel
import reel_checks as rc
from reel import FF, FPS, ReelError

RATE = 16000
STEP = RATE // 50  # 20 ms
LONGEST = 20.0  # seconds given to the recognizer at once: its memory and time grow faster than the length
PAUSE = 0.35  # a silence this long ends a caption
CLINGS = "的了嗎呢吧啊們過得著地裡上下" + "吗们过着里"  # these belong to the word before them
END_MARKS = "，。！？、；：,.!?;:"


def python() -> str:
    given = os.environ.get("ASR_PYTHON")
    env = Path(os.environ.get("ASR_VENV") or Path.home() / ".local" / "share" / "asr-venv")
    path = Path(given) if given else env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not path.is_file():
        raise ReelError(f"speech recognition is not installed ({path} is missing): run `python3 tools/asr/setup.py` once")
    return str(path)


def ask(request: dict) -> dict:
    p = sp.run([python(), "-I", str(Path(__file__).parent / "asr" / "worker.py")],
               input=json.dumps(request, ensure_ascii=False).encode(), capture_output=True)
    if p.returncode:
        raise ReelError("speech recognition failed: " + p.stderr.decode("utf-8", "replace").strip()[-600:])
    return json.loads(p.stdout.decode("utf-8"))


def levels(audio: array.array) -> list[float]:
    """dB of every 20 ms."""
    return rc.step_levels(audio, STEP, 2)


def chunks(level: list[float], samples: int) -> list[list[int]]:
    """Cut the sound into parts of at most LONGEST seconds, each time at the quietest 0.2 s of the second half."""
    out, at, most = [], 0, round(LONGEST * 50)
    while len(level) - at > most:
        # the quietest stretch, and of equally quiet ones the longest part
        cut = min(range(at + most // 2, at + most - 10), key=lambda k: (round(max(level[k:k + 10])), -k)) + 5
        out.append([at * STEP, cut * STEP])
        at = cut
    if samples > at * STEP:
        out.append([at * STEP, samples])
    return out


@contextmanager
def sound_file(path: Path) -> Iterator[Path]:
    """The sound as the recognizer wants it: 16 kHz, one channel, 32-bit floats."""
    if not reel.describe(reel.ffprobe(path))["audio"]:
        raise ReelError(f"{path}: no sound")
    with tempfile.TemporaryDirectory(prefix="reel-") as tmp:
        raw = Path(tmp) / "a.f32"
        reel.run(FF + ["-v", "error", "-i", reel.media(path), "-vn", "-af",
                       f"{reel.IN_SYNC},aformat=channel_layouts=mono,aresample={RATE}", "-f", "f32le", "-c:a", "pcm_f32le",
                       reel.media(raw)])
        yield raw


def read_sound(raw: Path, first: int = 0, last: int | None = None) -> array.array:
    """The samples from `first` up to `last` of what sound_file made."""
    audio = array.array("f")
    with raw.open("rb") as f:
        f.seek(first * 4)
        audio.frombytes(f.read(-1 if last is None else (last - first) * 4))
    if sys.byteorder == "big":
        audio.byteswap()
    return audio


def listen(path: Path) -> tuple[list[list], list[float]]:
    """([[text, start seconds], ...], dB of every 20 ms)."""
    with sound_file(path) as raw:
        audio = read_sound(raw)
        level = levels(audio)
        heard = ask({"op": "hear", "audio": str(raw), "chunks": chunks(level, len(audio))})
    return [t for c in heard["chunks"] for t in c["tokens"]], level


def word_end(start: float, until: float, level: list[float]) -> float:
    """Where the sound of the last word before a pause dies away."""
    a, b = round(start * 50), min(len(level), round(until * 50))
    if b - a < 3:
        return until
    top = max(level[a:min(b, a + 15)])
    quiet = 0
    for k in range(a + 3, b):
        quiet = quiet + 1 if level[k] < top - 25 else 0
        if quiet == 5:
            return (k - 3) / 50
    return min(until, start + 1.2)


def rows(tokens: list[list], level: list[float]) -> list[tuple[float, float, str]]:
    """Group words into captions of one line: a new one at a mark, at a pause, or when the line is full."""
    end = len(level) / 50
    words = []
    for n, (text, start) in enumerate(tokens):
        following = next((s for t, s in tokens[n + 1:] if t.strip(END_MARKS + " ▁")), end)
        mark = text.strip() in END_MARKS and bool(text.strip())
        text = text.replace("▁", " ")
        if mark:
            if words:
                words[-1]["mark"] = text.strip()
        elif text.strip():
            words.append({"text": text, "in": start, "out": following, "mark": ""})
    for w, after in zip(words, [*words[1:], None]):
        if not after or after["in"] - w["in"] > PAUSE:
            w["out"] = word_end(w["in"], w["out"], level)
        w["gap"] = after["in"] - w["out"] if after else 9.0
        w["held"] = after["in"] - w["in"] if after else 9.0  # the last word of a phrase is held longer

    def split(part: list[dict]) -> list[list[dict]]:
        if rc.text_width("".join(w["text"] for w in part).strip()) <= reel.MAX_LINE_WIDTH - 1 or len(part) < 2:
            return [part]
        # near the middle, preferably after a held word, never inside a Latin word
        middle = len(part) / 2
        cut = max(range(1, len(part)), key=lambda k: part[k - 1]["held"] * 5 - abs(k - middle) / middle - (part[k]["text"][:1] in CLINGS)
                  - 5 * (part[k - 1]["text"][-1:].isascii() and part[k]["text"][:1].isascii() and part[k]["text"][:1] != " "))
        return split(part[:cut]) + split(part[cut:])

    out, part = [], []
    for w in words:
        part.append(w)
        if w["mark"] or w["gap"] > PAUSE:
            out += split(part)
            part = []
    out += split(part) if part else []
    return [(p[0]["in"], p[-1]["out"], ("".join(w["text"] for w in p) + p[-1]["mark"]).strip().rstrip("，。、；,.;")) for p in out]


def transcribe(path: Path, out: Path, name: str | None = None, force: bool = False) -> dict:
    """Write OUT.csv (captions for an edit file) and OUT.words.json (the start of every word)."""
    table, words = out.with_name(out.name + ".csv"), out.with_name(out.name + ".words.json")
    if table.exists() and not force:
        raise ReelError(f"{table} exists and may have been corrected by hand, so nothing was transcribed: that file is still "
                        "the old one. Use another name, or --force to replace it")
    tokens, level = listen(path)
    if not tokens:
        raise ReelError(f"{path}: no speech found")
    found = rows(tokens, level)
    texts = ask({"op": "convert", "to": "s2tw", "texts": [t for *_, t in found]})["texts"]
    text = io.StringIO()
    writer = csv.writer(text, lineterminator="\n")
    writer.writerow(["src", "in", "out", "text", "style"])
    for (a, b, _), t in zip(found, texts):
        writer.writerow([name or path.stem, f"{a:.2f}", f"{b:.2f}", t, "say"])
    out.parent.mkdir(parents=True, exist_ok=True)
    table.write_text(text.getvalue(), encoding="utf-8", newline="")
    pauses = [[round(a[1], 2), round(b[0], 2)] for a, b in zip(found, found[1:]) if b[0] - a[1] >= PAUSE]
    words.write_text(json.dumps({"src": name or path.stem, "words": tokens, "pauses": pauses}, ensure_ascii=False),
                     encoding="utf-8")
    return {"captions": str(table), "words": str(words), "lines": len(found), "warnings": [
        "a draft: check names, numbers and words that sound alike; everyone is \"say\" until you set who asks"]}


def plain(text: str) -> str:
    return re.sub(r"[^\w]|_", "", text).lower()


def said(text: str) -> str:
    """A caption without what is shown but not spoken: the name of the speaker, words in brackets."""
    return re.sub(r"（[^）]*）|^[^：]*：", "", text)


def read_table(table: Path) -> list[dict]:
    reader = csv.DictReader(io.StringIO(reel.read_text(table)))
    found = list(reader)
    if not {"in", "out", "text", "style"} <= set(reader.fieldnames or ()):
        raise ReelError(f"{table}: not a caption file (src,in,out,text,style)")
    if not found:
        raise ReelError(f"{table}: no captions in it, so there is nothing to compare")
    return [{**r, "a": reel.parse_time(r["in"]), "b": reel.parse_time(r["out"])} for r in found]


def alike(a: list[float], b: list[float]) -> float:
    size = math.sqrt(sum(x * x for x in a) * sum(y * y for y in b))
    return sum(x * y for x, y in zip(a, b)) / size if size else 0.0


def voices(path: Path, table: Path, known: dict[str, list[tuple[float, float]]], write: bool = False) -> dict:
    """Who says each caption, by comparing voices with stretches where one is sure who speaks.

    A caption is given to nobody ("unsure") when the two voices are almost equally like it: it is short, it holds both
    people, or somebody laughs. `write` puts the sure ones into the style column.
    """
    for who, spans in known.items():
        if len(spans) < 2 or any(b - a < 2 for a, b in spans):
            raise ReelError(f"--{who}: give at least two stretches of 2 seconds or more, each with only that voice")
    lines = read_table(table)
    samples = [(who, a, b) for who, spans in known.items() for a, b in spans]
    spans = [(a, b) for _, a, b in samples] + [(r["a"], r["b"]) for r in lines]
    with sound_file(path) as raw:
        end = raw.stat().st_size // 4
        cut = [[max(0, round(a * RATE)), min(end, round(b * RATE))] for a, b in spans]
        if any(b - a < RATE // 10 for a, b in cut):
            raise ReelError(f"{path}: a stretch lies outside the sound or is shorter than 0.1 s")
        prints = ask({"op": "voices", "audio": str(raw), "spans": cut})["prints"]

    def model(who: str, without: int = -1) -> list[float]:
        return [sum(c) for c in zip(*(prints[n] for n, s in enumerate(samples) if s[0] == who and n != without))]

    def scores(p: list[float], n: int = -1) -> dict[str, float]:
        return {who: round(alike(p, model(who, n)), 2) for who in known}

    mixed = [{"who": who, "in": a, "out": b, **s} for n, (who, a, b) in enumerate(samples)
             if (s := scores(prints[n], n))[who] - max(v for k, v in s.items() if k != who) < 0.12]
    found, changed = [], 0
    for r, p in zip(lines, prints[len(samples):]):
        s = scores(p)
        best, other = sorted(s, key=s.get, reverse=True)[:2]
        who = best if s[best] - s[other] >= (0.12 if r["b"] - r["a"] >= 1 else 0.2) else "unsure"
        found.append({"in": r["a"], "out": r["b"], "text": r["text"], "who": who, **s})
        if write and not mixed and who != "unsure" and r["style"] in known and r["style"] != who:
            r["style"], changed = who, changed + 1
    if write and changed:
        text = io.StringIO()
        writer = csv.DictWriter(text, [k for k in lines[0] if k not in ("a", "b")], extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(lines)
        table.write_text(text.getvalue(), encoding="utf-8", newline="")
    told = ["a sample does not sound like the others of the same person, probably both speak in it: give another one"
            + ("; nothing was written" if write else "")] if mixed else []
    return {"captions": str(table), "changed": changed, "bad_samples": mixed, "lines": found, "warnings": told + [
        "before a line becomes somebody's quote, look at the mouth in the picture as well"]}


def second_ear(path: Path, table: Path, below: float = 0.6) -> dict:
    """Let the larger model, which also knows Taiwanese, hear the same captions: where the two differ, one is wrong."""
    lines = read_table(table)
    groups: list[list[dict]] = []
    for r in lines:  # with its neighbours: alone, a short line is guessed
        if groups and r["b"] - groups[-1][0]["a"] <= 12 and r["a"] - groups[-1][-1]["b"] < 2:
            groups[-1].append(r)
        else:
            groups.append([r])
    with sound_file(path) as raw:
        end = raw.stat().st_size // 4
        cut = [[max(0, round((g[0]["a"] - 0.2) * RATE)), min(end, round((g[-1]["b"] + 0.3) * RATE))] for g in groups]
        heard = [c["text"] for c in ask({"op": "hear", "model": "dialect", "audio": str(raw), "chunks": cut})["chunks"]]
    simple = ask({"op": "convert", "to": "t2s", "texts": [r["text"] for r in lines] + heard})["texts"]
    shown = ask({"op": "convert", "to": "s2tw", "texts": heard})["texts"]
    first, differs = iter(simple), []
    for g, other, text in zip(groups, simple[len(lines):], shown):
        own = [plain(next(first)) for _ in g]
        where = [n for n, t in enumerate(own) for _ in t]
        hits = [0] * len(g)
        for _, b, size in difflib.SequenceMatcher(None, plain(other), "".join(own), False).get_matching_blocks():
            for k in range(size):
                hits[where[b + k]] += 1
        odd = [{"in": r["a"], "text": r["text"], "same": round(h / len(t), 2)} for r, t, h in zip(g, own, hits) if t and h / len(t) < below]
        if odd:
            differs.append({"in": g[0]["a"], "out": g[-1]["b"], "lines": odd, "second_ear": text})
    return {"captions": str(table), "check": differs, "warnings": [
        "neither model is proof: listen, or ask someone who speaks the dialect, before such a line is used or thrown away"]}


def takes(edit) -> list[dict]:
    """The stretches of sound a film is made of: clips that carry on where the last one stopped are one.

    One frame more at both ends than the edit says: render plays it too, in the crossfade with the neighbour."""
    fade = reel.FADE_FRAMES / 2 / FPS
    out, last = [], None
    for i in edit.items:
        if not i["audio"]:
            last = None
            continue
        end = i["last"] / FPS + (i["audio"]["tail"] + fade) * i["speed"]
        if last and i.get("joined"):
            last["out"] = end
            continue
        last = {"id": i["id"], "src": i["src"]["name"], "path": i["src"]["path"],
                "in": max(0.0, i["first"] / FPS - (i["audio"]["lead"] + fade) * i["speed"]), "out": end, "at": i["start"] / FPS}
        out.append(last)
    return out


def pieces(edit, table: Path | None = None) -> dict:
    """Hear every stretch of speech of an edit alone, with both models.

    Inside a whole film the recognizer follows the sentence and passes over half a word that was left at a cut. Alone, the
    stretch begins and ends with exactly what a viewer hears. With captions, extra or missing words at either end are named.
    """
    import reel_timeline
    found = [k for k in takes(edit) if k["out"] - k["in"] >= 0.1]
    if not found:
        raise ReelError(f"{edit.path}: no clip has sound")
    for path in dict.fromkeys(k["path"] for k in found):
        own = [k for k in found if k["path"] == path]
        with sound_file(path) as raw:
            end = raw.stat().st_size // 4
            cut, whose = [], []
            for k in own:
                first, last = round(k["in"] * RATE), min(end, round(k["out"] * RATE))
                parts = chunks(levels(read_sound(raw, first, last)), last - first)
                cut += [[first + a, first + b] for a, b in parts]
                whose += [k] * len(parts)
                k["sv"] = k["dialect"] = ""
            for model in ("sv", "dialect"):
                for k, c in zip(whose, ask({"op": "hear", "model": model, "audio": str(raw), "chunks": cut})["chunks"]):
                    k[model] += c["text"].replace("<sil>", "")
    lines = reel_timeline.read_captions(table) if table else []
    for k in found:
        k["text"] = "".join(said(c["text"]) for c in lines if c["src"] == k["src"]
                            and min(c["out"], k["out"]) - max(c["in"], k["in"]) > (c["out"] - c["in"]) / 2)
    simple = [plain(x) for x in ask({"op": "convert", "to": "t2s", "texts": [k[m] for k in found for m in ("sv", "dialect", "text")]})["texts"]]
    out = []
    for n, k in enumerate(found):
        first, second, text = simple[3 * n:3 * n + 3]
        r = {"id": k["id"], "at": round(k["at"], 2), "src": k["src"], "in": round(k["in"], 3), "out": round(k["out"], 3),
             "heard": [k["sv"], k["dialect"]]}
        if text:
            ends = [edges(h, text) for h in (first, second)]
            r |= {"text": k["text"], "check": [w for w in ends[0] if w in ends[1]]}
        out.append(r)
    return {"edit": str(edit.path), "pieces": out, "warnings": [
        "read the first and the last word of every piece: one that both models hear and no subtitle shows is a leftover of the "
        "cut or a filler; one that both miss is cut off. A single model alone also mishears"]}


def edges(heard: str, text: str) -> list[str]:
    """What is too much or missing at the two ends of a stretch of speech."""
    same = [b for b in difflib.SequenceMatcher(None, heard, text, False).get_matching_blocks() if b.size]
    if not same:
        return ["other words"]
    (a, b, _), (c, d, size) = same[0], same[-1]
    left, right = (a, b), (len(heard) - c - size, len(text) - d - size)
    return [f"{what} at the {where}" for where, (more, less) in (("beginning", left), ("end", right))
            for what in ["extra sound"] * (more > less) + ["missing words"] * (less > more)]


def relisten(path: Path, srt: Path | None) -> dict:
    """Recognize the finished film again and compare it with its subtitles, or with the list of what is said in it."""
    if srt is None:
        found = rows(*listen(path))
        texts = ask({"op": "convert", "to": "s2tw", "texts": [t for *_, t in found]})["texts"]
        return {"film": str(path), "heard": [{"at": round(a, 2), "text": t} for (a, *_), t in zip(found, texts)],
                "warnings": ["no .srt or .heard.srt next to the film: compare these lines with the words in the picture yourself"]}
    wrong: list[str] = []
    cues = [(c["start"], c["end"], "".join(c["lines"])) for c in reel.parse_srt(reel.read_text(srt), wrong)]
    if wrong:
        raise ReelError(f"{srt}: {wrong[0]}")
    tokens, _ = listen(path)
    simple = [plain(t) for t in ask({"op": "convert", "to": "t2s", "texts": [said(c[2]) for c in cues]})["texts"]]
    heard = [(ch, at) for t, at in tokens for ch in plain(t)]
    shown = [(ch, n) for n, t in enumerate(simple) for ch in t]
    hits, spoken = [0] * len(cues), [False] * len(heard)
    for a, b, size in difflib.SequenceMatcher(None, [c for c, _ in heard], [c for c, _ in shown], False).get_matching_blocks():
        for k in range(size):
            hits[shown[b + k][1]] += 1
            spoken[a + k] = True
    differs = [{"at": round(c[0], 2), "subtitle": c[2], "heard": "".join(ch for ch, at in heard if c[0] - 0.3 <= at < c[1]),
                "same": round(h / len(s), 2)} for c, h, s in zip(cues, hits, simple) if s and h / len(s) < 0.7]
    extra, run = [], []
    for (ch, at), ok in [*zip(heard, spoken), (("", 0.0), True)]:
        covered = any(a - 0.3 <= at <= b + 0.3 for a, b, _ in cues)
        if not ok and not covered:
            run.append((ch, at))
        else:
            if len(run) >= 4:
                extra.append({"at": round(run[0][1], 2), "heard": "".join(c for c, _ in run)})
            run = []
    total = sum(map(len, simple))
    return {"film": str(path), "agrees": round(sum(hits) / total, 3) if total else 0.0, "listen_to": differs,
            "spoken_without_subtitle": extra,
            "warnings": ["the recognizer mishears too: a difference is a place to check, not proof of a mistake"]}
