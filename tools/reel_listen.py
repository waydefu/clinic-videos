"""reel transcribe and reel relisten: turn speech into text on this computer.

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
from pathlib import Path

import reel
import reel_checks as rc
from reel import FF, ReelError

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
    return [10 * math.log10(sum(x * x for x in some) / len(some) + 1e-12)
            for some in (audio[a:a + STEP:2] for a in range(0, len(audio), STEP))]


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


def listen(path: Path) -> tuple[list[list], list[float]]:
    """([[text, start seconds], ...], dB of every 20 ms)."""
    if not reel.describe(reel.ffprobe(path))["audio"]:
        raise ReelError(f"{path}: no sound")
    with tempfile.TemporaryDirectory(prefix="reel-") as tmp:
        raw = Path(tmp) / "a.f32"
        reel.run(FF + ["-v", "error", "-i", reel.media(path), "-vn", "-af",
                       f"{reel.IN_SYNC},aformat=channel_layouts=mono,aresample={RATE}", "-f", "f32le", "-c:a", "pcm_f32le",
                       reel.media(raw)])
        audio = array.array("f")
        audio.frombytes(raw.read_bytes())
        if sys.byteorder == "big":
            audio.byteswap()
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
        raise ReelError(f"{table} exists and may have been corrected by hand; use another name, or --force")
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


def relisten(path: Path, srt: Path | None) -> dict:
    """Recognize the finished film again and compare it with its subtitles, if it has any."""
    if srt is None:
        found = rows(*listen(path))
        texts = ask({"op": "convert", "to": "s2tw", "texts": [t for *_, t in found]})["texts"]
        return {"film": str(path), "heard": [{"at": round(a, 2), "text": t} for (a, *_), t in zip(found, texts)],
                "warnings": ["no .srt next to the film: compare these lines with the words in the picture yourself"]}
    cues = []
    for block in re.split(r"\n\s*\n", reel.read_text(srt).replace("\r\n", "\n").strip()):
        lines = block.split("\n")
        m = re.match(r"(\S+) --> (\S+)", lines[1]) if len(lines) > 2 else None
        if not m:
            raise ReelError(f"{srt}: not a subtitle block: {block[:60]!r}")
        cues.append((*(reel.parse_time(x.replace(",", ".")) for x in m.groups()), "".join(lines[2:])))
    tokens, _ = listen(path)
    simple = [plain(t) for t in ask({"op": "convert", "to": "t2s", "texts": [c[2] for c in cues]})["texts"]]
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
