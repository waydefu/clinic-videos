#!/usr/bin/env python3
"""reel: single-interview vertical Reel pipeline on ffmpeg (stdlib only).

  reel probe FILE...                 report format, rotation, VFR, HDR, colour; say whether to normalize
  reel normalize IN OUT              make the working file: CFR 30 fps, SDR Rec.709 8-bit, 48 kHz stereo
  reel render timeline.vNN.json      make the film from an edit file and a brand file, then check it
  reel qc FILM.mp4                   check delivery spec, damage, sound, cuts, picture and subtitles
  reel joints timeline.vNN.json      level and pitch on both sides of every cut, for someone who cannot listen
  reel transcribe WORK.mov -o ingest/NAME    speech to a draft caption file (needs tools/asr/setup.py once)
  reel voices WORK.mov CAPTIONS.csv  tell who says which line by comparing it with a sample of each voice
  reel second-ear WORK.mov CAPTIONS.csv      hear the captions again with a model that knows Taiwanese
  reel pieces timeline.vNN.json      hear every stretch of speech of the edit alone, to find leftovers at the cuts
  reel relisten FILM.mp4             recognize the finished film again and compare it with its subtitles
  reel sheet FILM -o SHEET.jpg       one picture with a frame of the film every second
  reel study FILM -o FOLDER          measure a finished film and lay out every half second, to learn how it was made

Cuts are taken from working files only (output of `normalize`): phone footage is often VFR, rotated or HDR,
and cut points read off such a file drift. Every clip is rounded to whole frames and its sound is padded or
trimmed to exactly that length, so picture and sound cannot drift apart across cuts.

Exit codes: 0 = done or passed, 1 = the film failed qc, 2 = wrong input or missing tool, 3 = a bug in reel.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import itertools
import json
import math
import os
import re
import shlex
import signal
import subprocess as sp
import sys
import traceback
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from fractions import Fraction
from pathlib import Path

import reel_checks as rc

FF = ["ffmpeg", "-hide_banner", "-nostdin", "-nostats", "-y"]
W, H, FPS = 1080, 1920, 30
SAMPLES_PER_FRAME = 48000 // FPS
SIZES = {"1080x1920": (1080, 1920), "1440x2560": (1440, 2560), "720x1280": (720, 1280), "480x854": (480, 854)}
HDR_TRANSFERS = {"hlg": "arib-std-b67", "pq": "smpte2084"}
UNCLEAR_TRANSFERS = {"unknown", "bt2020-10", "bt2020-12"}  # with BT.2020 colour: could be SDR, HLG or PQ
DOVI_BASE = {1: "smpte2084", 4: "arib-std-b67"}  # Dolby Vision compatibility id -> curve of the ordinary picture
REC709 = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]
# Four encoder threads whatever the phone has: each one holds frames, and memory is what runs out first there.
# From ffmpeg 8 on the encoder believes the picture's own tags, not the options above: name them on the picture too.
TAG709 = "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"
X264 = ["-c:v", "libx264", "-preset", "veryfast", "-threads", "4", "-pix_fmt", "yuv420p"]
DECODE = ["-threads", "2"]
# Instagram API reel limits: 25 Mbps video, 128 kbps audio, closed GOP (x264 default)
DELIVERY = ["-maxrate", "20M", "-bufsize", "40M"]
AAC = ["-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2"]
LOUD_I, LOUD_TOL, LOUD_TP = -15.0, 0.5, -1.0
EDGE_FADE = 0.008  # seconds of fade-in at the start of the film: removes the click, keeps the first consonant
FADE_FRAMES = 2  # crossfade at every cut, centred on it, and the fade-out at the end of the film
MAX_LINE_WIDTH = 14  # full-width characters per subtitle line at 68 px on 1080 px with side margins
# Written into the files `normalize` makes; `render` takes no others. Raise the number when old working files are no longer
# good enough. (2: files from before could have the sound early, by as much as it started late on the phone.)
WORK_MARK = "reel working file 2"
# Line sound up with the picture: silence where the track starts late or has a hole. A .mov PCM track cannot store
# a hole, so without this everything after it plays early. 0.02: the default leaves holes under 0.1 s, while 0.01 cuts up
# clean sound whose timestamps merely jitter.
IN_SYNC = "aresample=48000:async=1:min_hard_comp=0.02:first_pts=0"


class ReelError(Exception):
    pass


def run(cmd: list[str], binary: bool = False, cwd: Path | None = None) -> sp.CompletedProcess:
    text = {} if binary else {"text": True, "encoding": "utf-8", "errors": "replace"}
    try:
        p = sp.run(cmd, capture_output=True, cwd=cwd, **text)
    except FileNotFoundError as e:
        raise ReelError(f"{cmd[0]} not found; install it, e.g. sudo apt-get install ffmpeg") from e
    if p.returncode:
        if p.returncode in (-9, 137):
            raise ReelError(f"the system killed {cmd[0]}, most likely because memory ran out: close other programs, "
                            "or render at 1080x1920 instead of 1440x2560")
        err = p.stderr.decode("utf-8", "replace") if binary else p.stderr
        line = shlex.join(cmd)
        raise ReelError(f"command failed rc={p.returncode}: {line[:500]}{' ...' if len(line) > 500 else ''}\n"
                        f"{err[-3000:]}")
    return p


def media(path: Path) -> str:
    """The name to give ffmpeg: absolute, or `12:30.mov` is read as a protocol and `-a.mov` as an option."""
    return os.path.abspath(path)


def mono(path: Path, *part: str) -> array.array:
    """The sound at 16 kHz, one channel, 16-bit, for measuring. `part`: -ss and -t for a stretch of it."""
    out = array.array("h", run(FF + ["-v", "error", "-vn", *part, "-i", media(path), "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                               binary=True).stdout)
    if sys.byteorder == "big":
        out.byteswap()
    return out


def read_lufs(log: str) -> float | None:
    """The loudness of the whole sound, from the summary ebur128 writes at the end of ffmpeg's log."""
    m = re.search(r"I:\s+(-?[\d.]+|-inf) LUFS", log[log.rfind("Summary:"):])
    return float(m[1]) if m else None


def read_peak(log: str) -> float | None:
    """The true peak, from the same summary; ebur128 writes it with `peak=true`."""
    m = re.search(r"True peak:\s+Peak:\s+(-?[\d.]+|-inf) dBFS", log[log.rfind("Summary:"):])
    return float(m[1]) if m else None


def error_lines(log: str) -> list[str]:
    """Lines ffmpeg logged as errors, from a run with `-v level+...`. It exits 0 on damaged pictures."""
    return [ln.strip() for ln in log.splitlines() if "[error]" in ln or "[fatal]" in ln]


@contextmanager
def part_file(out: Path) -> Iterator[Path]:
    """Write next to `out` under a hidden name; move it into place when done, delete it when anything goes wrong."""
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.stem}.part{out.suffix}")
    try:
        yield tmp
        tmp.replace(out)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def keep_inputs(out: Path, inputs: Iterable[Path]) -> None:
    """ffmpeg's own guard against writing over an input does not see through the hidden .part name."""
    for p in inputs:
        if out.exists() and p.exists() and out.samefile(p):
            raise ReelError(f"{out} is also an input: writing it would destroy the footage; choose another name")


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as e:
        raise ReelError(f"{path}: not UTF-8 text (byte {e.start}); save it as UTF-8") from e


def rate(s: str | None) -> Fraction:
    try:
        r = Fraction(s or "0/1")
        return r if r > 0 else Fraction(0)
    except (ValueError, ZeroDivisionError):
        return Fraction(0)


# ---------------------------------------------------------------- probe

def ffprobe(path: Path) -> dict:
    if not path.is_file():
        raise ReelError(f"file not found: {path}")
    return json.loads(run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json",
                           media(path)]).stdout)


def pts_jitter(path: Path) -> float | None:
    """Spread of frame durations in seconds, from packet timestamps (the reliable VFR test)."""
    out = run(["ffprobe", "-v", "error", "-select_streams", "V:0", "-show_entries", "packet=pts_time",
               "-of", "csv=p=0", media(path)]).stdout
    # packets with side data (every one in .ts files) print a comma after the time
    ts = sorted(float(x) for x in re.findall(r"^-?\d+(?:\.\d+)?(?=,|$)", out, re.M))
    deltas = [b - a for a, b in zip(ts, ts[1:]) if b > a]
    return (max(deltas) - min(deltas)) if len(deltas) > 1 else None


def picture_stream(j: dict) -> dict | None:
    """The first video stream that is not a cover picture."""
    return next((s for s in j.get("streams", []) if s.get("codec_type") == "video"
                 and not s.get("disposition", {}).get("attached_pic")), None)


def describe(j: dict, path: str = "", jitter: float | None = None) -> dict:
    """Summarise ffprobe JSON and list why the file is not yet a working file."""
    streams = j.get("streams", [])
    v = picture_stream(j)
    sounds = [s for s in streams if s.get("codec_type") == "audio"]
    a = sounds[0] if sounds else None
    tags = {k.lower(): t for k, t in j.get("format", {}).get("tags", {}).items()}
    info: dict = {"path": path, "duration": round(float(j.get("format", {}).get("duration", 0) or 0), 3),
                  "made_by_normalize": tags.get("comment") == WORK_MARK and bool(v) and v.get("codec_name") == "h264",
                  "video": None, "audio": None}
    reasons = []
    if v:
        side = v.get("side_data_list", [])
        rot = next((int(float(sd["rotation"])) for sd in side if "rotation" in sd),
                   int(float(v.get("tags", {}).get("rotate", 0) or 0)))
        w, h = int(v["width"]), int(v["height"])
        if abs(rot) % 180 == 90:  # ffmpeg autorotates on decode: report the size people see
            w, h = h, w
        r_rate, avg_rate = rate(v.get("r_frame_rate")), rate(v.get("avg_frame_rate"))
        transfer, primaries, matrix = (v.get(k) or "unknown" for k in
                                       ("color_transfer", "color_primaries", "color_space"))
        pix = v.get("pix_fmt") or ""
        full = v.get("color_range") == "pc" or pix.startswith("yuvj")
        frame = 1 / float(avg_rate or r_rate or FPS)
        vfr = (jitter > frame / 4) if jitter is not None else (bool(avg_rate) and abs(float(r_rate - avg_rate)) > 0.01)
        dovi = next((sd for sd in side if "DOVI" in sd.get("side_data_type", "")), None)
        hdr = transfer in HDR_TRANSFERS.values() or dovi is not None
        sar = rate((v.get("sample_aspect_ratio") or "").replace(":", "/")) or Fraction(1)
        start = float(v.get("start_time") or 0)
        info["video"] = {"codec": v.get("codec_name"), "profile": v.get("profile"),
                         "reorder": v.get("has_b_frames"), "time_base": v.get("time_base"), "width": w, "height": h, "rotation": rot,
                         "duration": round(stream_duration(v) or info["duration"], 3), "start": round(start, 3),
                         "pix_fmt": pix, "r_frame_rate": str(r_rate), "avg_frame_rate": str(avg_rate),
                         "vfr": vfr, "color_transfer": transfer, "color_primaries": primaries,
                         "color_space": matrix, "full_range": full, "pixel_aspect": f"{sar.numerator}:{sar.denominator}",
                         "hdr": hdr, "dolby_vision": dovi is not None,
                         "dolby_vision_base": dovi.get("dv_bl_signal_compatibility_id") if dovi else None,
                         "ten_bit": bool(re.search(r"1[02](le|be)?$", pix))}
        if vfr:
            reasons.append("variable frame rate")
        if (avg_rate or r_rate) != FPS:
            reasons.append(f"frame rate {float(avg_rate or r_rate):.3f} is not {FPS}")
        if rot:
            reasons.append(f"rotation {rot}")
        if hdr:
            reasons.append(f"HDR ({transfer}{', Dolby Vision' if dovi else ''})")
        elif {primaries, matrix} - {"bt709", "unknown"} or full:
            reasons.append(f"colour is not Rec.709 video range (primaries {primaries}, matrix {matrix}, "
                           f"{'full' if full else 'video'} range)")
        if pix not in ("yuv420p", "yuvj420p"):
            reasons.append(f"pixel format {pix}")
        if abs(sar - 1) > Fraction(1, 200):
            reasons.append(f"pixels are not square ({sar.numerator}:{sar.denominator})")
        if abs(start) > 0.5 / FPS:
            reasons.append(f"picture starts at {start:.3f}s, not 0")
    else:
        reasons.append("no video stream")
    if a:
        start = float(a.get("start_time") or 0)
        info["audio"] = {"codec": a.get("codec_name"), "sample_rate": int(a.get("sample_rate", 0) or 0),
                         "channels": a.get("channels"), "start": round(start, 3), "tracks": len(sounds)}
        if info["audio"]["sample_rate"] != 48000 or a.get("channels") != 2:
            reasons.append("audio is not 48 kHz stereo")
        if abs(start) > 0.5 / FPS:
            reasons.append(f"sound starts at {start:.3f}s, not 0")
    else:
        reasons.append("no audio stream")
    info["needs_normalize"] = reasons
    return info


def stream_duration(s: dict) -> float | None:
    """A stream's own length: `duration` (MP4/MOV), else the Matroska tag DURATION=HH:MM:SS.nnnnnnnnn."""
    if s.get("duration") not in (None, "N/A"):
        return float(s["duration"])
    tag = next((v for k, v in s.get("tags", {}).items() if k.upper().startswith("DURATION")), None)
    m = re.fullmatch(r"(\d+):(\d+):(\d+(?:\.\d+)?)", tag or "")
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else None


def frame_transfer(path: Path) -> str:
    """Transfer curve of the first decoded frame. Some phones name HLG only inside the pictures, not in the file."""
    out = run(["ffprobe", "-v", "error", "-select_streams", "V:0", "-read_intervals", "%+#1", "-show_entries",
               "frame=color_transfer", "-of", "default=nw=1:nk=1", media(path)]).stdout.split()
    return out[0] if out else "unknown"


def probe(path: Path) -> dict:
    j = ffprobe(path)
    v = picture_stream(j)
    if v and v.get("color_transfer", "unknown") in UNCLEAR_TRANSFERS:
        v["color_transfer"] = frame_transfer(path)
    jitter = pts_jitter(path) if v else None
    info = describe(j, str(path), jitter)
    if v and jitter is None:
        info["needs_normalize"].append("cannot tell whether the frame rate is constant")
    return info


# ---------------------------------------------------------------- normalize

def tonemap_chain(transfer: str) -> str:
    # CPU zscale + hable, the chain measured clean on this project's phone footage; GPU libplacebo showed
    # misplaced blocks on moving edges on the same device, so it is not offered. Every property is named for input
    # and output: files with only part of the tags otherwise fail with "no path between colorspaces".
    return (f"zscale=tin={transfer}:min=bt2020nc:pin=bt2020:t=linear:npl=100:p=bt709,format=gbrpf32le,"
            "tonemap=hable:desat=0,zscale=t=bt709:m=bt709:p=bt709:r=tv,format=yuv420p")


def sdr_chain(v: dict) -> str:
    """Convert to Rec.709 video range by the file's own tags; untagged counts as Rec.709."""
    if re.match(r"(gbr|rgb|bgr|argb|abgr|0rgb|0bgr|pal8)", v["pix_fmt"]):
        return "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"
    matrix = v["color_space"] if v["color_space"] in ("smpte170m", "bt470bg", "bt2020nc", "fcc") else "bt709"
    primaries = v["color_primaries"] if v["color_primaries"] in (
        "smpte170m", "smpte240m", "bt470bg", "bt470m", "bt2020", "smpte431", "smpte432") else "bt709"
    if (matrix, primaries) == ("bt709", "bt709") and not v["full_range"]:
        return "format=yuv420p"
    # the transfer curve stays as it is (tin = t): SDR curves differ by less than a phone's own processing
    return f"zscale=min={matrix}:pin={primaries}:tin=bt709:m=bt709:p=bt709:t=bt709:r=tv,format=yuv420p"


def picture_filters(v: dict, transfer: str | None = None) -> str:
    """Filters from the source picture to 30 fps, square pixels, Rec.709 8-bit. `transfer`: hlg, pq or sdr."""
    if v["dolby_vision_base"] == 0:
        raise ReelError("this Dolby Vision profile has no ordinary picture inside and cannot be converted here; "
                        "export it from the phone as HLG or SDR")
    curve = v["color_transfer"]
    if transfer:
        curve = HDR_TRANSFERS.get(transfer, "bt709")
    elif curve not in HDR_TRANSFERS.values() and v["dolby_vision"]:
        curve = "bt709" if v["dolby_vision_base"] == 2 else DOVI_BASE.get(v["dolby_vision_base"], HDR_TRANSFERS["hlg"])
    elif curve in UNCLEAR_TRANSFERS and any(v[k].startswith("bt2020") for k in ("color_primaries", "color_space")):
        raise ReelError("BT.2020 colour, but the file does not say whether it is HLG, PQ or SDR, and a wrong guess "
                        "gives washed-out or burnt skin: add --transfer hlg (iPhone and most phones), pq or sdr")
    colour = tonemap_chain(curve) if curve in HDR_TRANSFERS.values() else sdr_chain(v)
    # Drop frames before the slow tone mapping, but do not repeat frames before it (24 and 25 fps sources).
    source_rate = float(rate(v["avg_frame_rate"]) or rate(v["r_frame_rate"]))
    chain = [f"fps={FPS}", colour] if source_rate > FPS else [colour, f"fps={FPS}"]
    if v["width"] % 2 or v["height"] % 2:  # H.264 4:2:0 has even sizes only; zscale wants them too
        chain.insert(0, "crop=trunc(iw/2)*2:trunc(ih/2)*2:0:0")
    if v["pixel_aspect"] != "1:1":
        chain.append("scale=trunc(iw*sar/2)*2:trunc(ih/2)*2,setsar=1")
    return ",".join(chain)


def source_sound(path: Path) -> tuple[str, list[str]]:
    """(filter that mends the channels or "", warnings) for the source's first audio track."""
    log = run(FF + ["-v", "info", "-i", media(path), "-map", "0:a:0", "-vn", "-af",
                    "aformat=sample_fmts=s16,astats=measure_overall=none:measure_perchannel=RMS_level+Peak_level+"
                    "Flat_factor", "-f", "null", "-"]).stderr
    rms, peak, flat = ([float(x) for x in re.findall(rf"{name}: (-?(?:[\d.]+|inf|nan))", log)]
                       for name in ("RMS level dB", "Peak level dB", "Flat factor"))
    warnings, mend = [], ""
    if any(p >= -0.1 and f > 1 for p, f in zip(peak, flat)):
        warnings.append("the recording is clipped (too loud for the microphone); listen for distortion")
    if len(rms) == 2 and max(rms) > -60 and abs(rms[0] - rms[1]) > 20:
        live = rms.index(max(rms))
        mend = f"pan=stereo|c0=c{live}|c1=c{live},"
        warnings.append(f"only the {('left', 'right')[live]} channel has sound; copied it to both sides")
    return mend, warnings


def normalize(src: Path, out: Path, crf: int = 16, transfer: str | None = None, force: bool = False) -> dict:
    if out.suffix.lower() not in (".mov", ".mkv"):
        raise ReelError(f"{out}: use a .mov or .mkv working file (it keeps lossless PCM audio)")
    if not 0 <= crf <= 51:
        raise ReelError("--crf must be 0 to 51")
    info = probe(src)
    if not info["video"]:
        raise ReelError(f"{src}: no video stream")
    keep_inputs(out, [src])
    if out.exists() and not force and not (out.is_file() and probe(out)["made_by_normalize"]):
        raise ReelError(f"{out} exists and was not made by this version of `reel normalize`, so it may be original "
                        "footage; choose another name, or add --force to replace it")
    vf = picture_filters(info["video"], transfer)
    inputs, maps = DECODE + ["-i", media(src)], ["-map", "0:V:0"]
    mend, warnings = "", []
    if info["audio"]:
        maps += ["-map", "0:a:0"]
        mend, warnings = source_sound(src)
        if info["audio"]["tracks"] > 1:
            warnings.append(f"{info['audio']['tracks']} audio tracks; only the first is used")
    else:  # silent track so every later step can assume audio exists
        inputs += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
        maps += ["-map", "1:a:0", "-shortest"]
        warnings.append("no audio track; added a silent one")
    # No tags from the phone go any further: they can hold the place, a name or a title.
    tags = ["-map_metadata", "-1", "-map_metadata:s:v", "-1", "-map_metadata:s:a", "-1", "-map_chapters", "-1",
            "-metadata", f"comment={WORK_MARK}"]
    with part_file(out) as tmp:
        log = run(FF + ["-v", "level+error"] + inputs + maps + ["-vf", f"{vf},{TAG709}", "-af", mend + IN_SYNC, "-fps_mode", "cfr"] +
                  X264 + ["-crf", str(crf), "-g", str(FPS)] + REC709 + tags +
                  ["-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", media(tmp)]).stderr
    if errors := error_lines(log):
        warnings.append(f"ffmpeg reported {len(errors)} error(s) in the source, the picture or sound may be damaged; "
                        f"the first: {errors[0][:200]}")
    return {"output": str(out), "warnings": warnings, "source": info, "result": probe(out)}


# ---------------------------------------------------------------- times

TIME_RE = re.compile(r"^(?:(\d+):)?(?:(\d+):)?(\d+(?:\.\d+)?)$")


def parse_time(s: str) -> float:
    m = TIME_RE.match(s.strip())
    if not m:
        raise ReelError(f"bad time '{s}': use seconds, MM:SS.sss or HH:MM:SS.sss")
    a, b, c = m.groups()
    if b is None:  # one colon: MM:SS
        h, mnt = 0, int(a or 0)
    else:
        h, mnt = int(a), int(b)
    if a is not None and (float(c) >= 60 or b is not None and mnt >= 60):
        raise ReelError(f"bad time '{s}': minutes and seconds go up to 59 (75 seconds is 75 or 1:15)")
    return h * 3600 + mnt * 60 + float(c)


def parse_spans(texts: list[str]) -> list[tuple[float, float]]:
    out = []
    for text in texts:
        a, dash, b = text.partition("-")
        if not dash or not (span := (parse_time(a), parse_time(b)))[0] < span[1]:
            raise ReelError(f"not a stretch of time: {text!r}; write it like 12.5-18")
        out.append(span)
    return out


def to_frame(t: float) -> int:
    """Nearest frame, halves rounded up (Python's round() sends 0.5 to the even neighbour)."""
    return math.floor(t * FPS + 0.5 + 1e-9)


# ---------------------------------------------------------------- what render uses too

def framing(zoom: float, dx: float, dy: float, size: tuple[int, int]) -> str:
    """A fixed framing: cover the window, zoom, crop around centre + offset."""
    w, h = size
    sw, sh = round(w * zoom), round(h * zoom)
    return (f"scale={sw}:{sh}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h}:(iw-{w})/2+({dx})*iw:(ih-{h})/2+({dy})*ih,setsar=1")


def framing_room(info: dict, zoom: float, size: tuple[int, int]) -> tuple[float, float]:
    """How far "dx" and "dy" can move before the crop reaches the edge of the picture."""
    w, h, (ow, oh) = info["video"]["width"], info["video"]["height"], size
    scale = max(ow * zoom / w, oh * zoom / h)
    return tuple(max(0.0, (1 - out / (scale * src)) / 2) for out, src in ((ow, w), (oh, h)))


def fmt_srt_time(t: float) -> str:
    ms = math.floor(t * 1000 + 1e-6)  # down: a time rounded up falls behind its frame, and the old line shows on it
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def keep_edited_srt(srt: Path, cuts_json: Path, text: str) -> str | None:
    """Someone may have corrected the subtitles of the last film by hand: keep that file before writing over it."""
    if not srt.is_file() or srt.read_bytes() == text.encode():
        return None
    try:
        written = json.loads(cuts_json.read_text(encoding="utf-8")).get("srt_sha256")
    except (OSError, ValueError, AttributeError):
        written = None
    if written == sha256(srt):
        return None
    backup = next(p for p in (srt.with_suffix(f".srt.bak{n}") for n in ("", *range(2, 10 ** 6))) if not p.exists())
    srt.replace(backup)
    return f"{srt.name} had been changed by hand; kept it as {backup.name} (correct the caption file instead, the next film is made from that)"


# ---------------------------------------------------------------- qc

# What a person still has to look at, printed with every report so a PASS is not read as more than it is.
NOT_CHECKED = ["words (a cut inside a word, unclear speech)", "safe zones and burned-in text", "red flashes",
               "medical advertising rules"]


def parse_srt(text: str, problems: list[str] | None = None) -> list[dict]:
    """Cues of an SRT file. Blocks that are no cue go to `problems`, or raise when the caller passes none."""
    cues = []
    for block in re.split(r"\n[ \t]*\n", text.replace("\r\n", "\n").strip("\ufeff\n ")):
        lines = block.strip("\n").split("\n")
        m = re.match(r"\s*(\d+):(\d+):(\d+),(\d+)\s*-->\s*(\d+):(\d+):(\d+),(\d+)", lines[1]) if len(lines) > 1 else None
        if not m:
            if not block.strip():
                continue
            what = f"'{lines[0][:30]}' is not a cue: a blank line inside a subtitle ends it, or the timing line is wrong"
            if problems is None:
                raise ReelError(f"bad SRT: {what}")
            problems.append(what)
            continue
        g = [int(x) for x in m.groups()]
        cues.append({"index": lines[0].strip(), "start": g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000,
                     "end": g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000, "lines": lines[2:]})
    return cues


def read_cut_list(path: Path) -> dict:
    try:
        meta = json.loads(read_text(path))
        ok = isinstance(meta["frames"], int) and all(isinstance(c, (int, float)) for c in meta["cuts"]) \
            and isinstance(meta.get("qc_allow", {}), dict)
    except (ValueError, KeyError, TypeError) as e:
        raise ReelError(f"{path}: not a cut list written by `reel render` ({type(e).__name__}: {e})") from e
    if not ok:
        raise ReelError(f"{path}: not a cut list written by `reel render`")
    return meta


def moov_first(path: Path) -> bool:
    """Whether the MP4 index is ahead of the pictures, so playback can start before the download ends."""
    with path.open("rb") as f:
        at, end = 0, path.stat().st_size
        while at + 8 <= end:
            f.seek(at)
            head = f.read(16)
            size, kind = int.from_bytes(head[:4], "big"), head[4:8]
            if kind in (b"moov", b"mdat"):
                return kind == b"moov"
            size = int.from_bytes(head[8:16], "big") if size == 1 else size
            if size < 8:
                break
            at += size
    return False


def watch(path: Path) -> dict:
    """Decode the picture once: thumbnails, black and frozen stretches, decoding errors."""
    p = run(FF + ["-v", "level+info", *DECODE, "-i", media(path), "-map", "0:V:0", "-an", "-vf",
                  f"blackdetect=d=0.06:pix_th=0.10,freezedetect=n=0.001:d=0.5,scale={rc.TW}:{rc.TH}:flags=area,"
                  "format=gray", "-fps_mode", "passthrough", "-f", "rawvideo", "-"], binary=True)
    log = p.stderr.decode("utf-8", "replace")
    num = r"(-?[\d.]+(?:e[-+]?\d+)?)"
    thumbs = [p.stdout[i:i + rc.CELLS] for i in range(0, len(p.stdout) - rc.CELLS + 1, rc.CELLS)]
    starts, ends = ([float(x) for x in re.findall(rf"freeze_{k}: {num}", log)] for k in ("start", "end"))
    black, length = [], len(thumbs) / FPS
    for a, b in ((float(a), float(b)) for a, b in re.findall(rf"black_start:{num} black_end:{num}", log)):
        if b > length - 1.5 / FPS:
            b = max(b, length)  # at the end of the file blackdetect gives the start of the last frame, not its end
        if b - a > 0.09:
            black.append([a, b])
    return {"thumbs": thumbs, "errors": error_lines(log), "black": black,
            "frozen": [[a, b] for a, b in itertools.zip_longest(starts, ends)]}  # None: until the end


def listen(path: Path) -> dict:
    """Decode the sound once: loudness, and the level of left, right and their mono mix every 20 ms."""
    p = run(FF + ["-v", "level+info", "-i", media(path), "-map", "0:a:0", "-vn", "-af",
                  f"ebur128=peak=true,{IN_SYNC},aformat=sample_fmts=fltp:channel_layouts=stereo,"
                  f"pan=3c|c0=c0|c1=c1|c2=0.5*c0+0.5*c1,asetnsamples=n={48000 // rc.LEVELS_PER_SEC}:p=0,"
                  "astats=metadata=1:reset=1:measure_perchannel=RMS_level:measure_overall=none,"
                  "ametadata=mode=print:file=-", "-f", "null", "-"])
    lufs, peak = read_lufs(p.stderr), read_peak(p.stderr)
    if lufs is None or peak is None:
        raise ReelError("ebur128 summary not found in ffmpeg output")
    levels: dict[str, list[float]] = {"1": [], "2": [], "3": []}
    for ch, v in re.findall(r"lavfi\.astats\.(\d)\.RMS_level=(\S+)", p.stdout):
        db = float(v)
        levels[ch].append(rc.SILENT_DB if math.isnan(db) else max(db, rc.SILENT_DB))
    return {"integrated_lufs": lufs, "true_peak_dbtp": peak,
            "left": levels["1"], "right": levels["2"], "mono": levels["3"], "errors": error_lines(p.stderr)}


def spans(items: Iterable[tuple[float, float]]) -> str:
    return "; ".join(f"{a:.2f}-{b:.2f}s" for a, b in items)


class Report:
    def __init__(self, allow: dict[str, str]) -> None:
        """allow: checks that only warn when they fail, with the reason."""
        self.checks: list[dict] = []
        self.allow = allow

    def add(self, name: str, ok: bool | None, detail: str) -> None:
        """ok: True = passed, False = failed, None = a person has to look."""
        if ok is False and name in self.allow:
            ok, detail = None, f"allowed ({self.allow[name]}): {detail}"
        self.checks.append({"check": name, "result": "PASS" if ok else "WARN" if ok is None else "FAIL",
                            "detail": detail})

    def rate(self, name: str, bad: list[str], doubt: list[str], fine: str) -> None:
        self.add(name, False if bad else None if doubt else True, "; ".join(bad + doubt) or fine)


def check_file(r: Report, path: Path, j: dict, info: dict, v: dict, a: dict | None, size: tuple[int, int]) -> None:
    pic = info["video"]
    spec = {"size": (v["width"], v["height"]) == tuple(size), "fps": rate(v.get("r_frame_rate")) == FPS,
            "constant frame rate": not pic["vfr"], "rotation": pic["rotation"] == 0,
            "codec": v.get("codec_name") == "h264", "pix_fmt": v.get("pix_fmt") == "yuv420p",
            "sar": v.get("sample_aspect_ratio", "1:1") in ("1:1", "0:1"),
            "color": (v.get("color_transfer"), v.get("color_primaries"), v.get("color_space")) ==
            ("bt709", "bt709", "bt709") and not pic["full_range"],
            "audio": bool(a) and a.get("codec_name") == "aac" and int(a.get("sample_rate", 0)) == 48000
            and a.get("channels") == 2}
    bad = [k for k, ok in spec.items() if not ok]
    r.add("spec", not bad, f"{size[0]}x{size[1]} 30fps h264 yuv420p SAR 1:1 Rec.709 AAC 48k stereo"
          + (f"; wrong: {', '.join(bad)}" if bad else ""))

    fmt = j["format"]
    length, total = info["duration"], int(fmt.get("size") or 0)
    v_rate, a_rate = (int((s or {}).get("bit_rate") or 0) for s in (v, a))
    limits = [("mov" not in fmt.get("format_name", ""), "not an MP4 or MOV file"),
              ("mov" in fmt.get("format_name", "") and not moov_first(path), "index at the end (needs +faststart)"),
              (not 3 <= length <= 900, f"{length:.1f}s long (3 s to 15 min)"),
              (total > 300_000_000, f"{total / 1e6:.0f} MB (at most 300)"),
              (v_rate > 25_000_000, f"picture {v_rate / 1e6:.0f} Mbps (at most 25)"),
              (a_rate > 135_000, f"sound {a_rate / 1000:.0f} kbps (at most 128)")]
    over = [msg for wrong, msg in limits if wrong]
    r.add("upload", None if over else True, "Instagram API limits: " + ("; ".join(over) or "within"))


def check_picture(r: Report, seen: dict, meta: dict | None, vdur: float) -> None:
    thumbs = seen["thumbs"]
    if meta:
        r.add("frames", len(thumbs) == meta["frames"], f"{len(thumbs)} frames, edit list says {meta['frames']}")
    else:
        r.add("frames", abs(len(thumbs) - vdur * FPS) <= 1, f"{len(thumbs)} frames in {vdur:.3f}s")
    if seen["black"]:
        r.add("black_frames", None, f"check these are intended: {spans(seen['black'])}")
    frozen = [(a, vdur if b is None else b) for a, b in seen["frozen"]]
    # black stands still too: do not report it twice
    frozen = [(a, b) for a, b in frozen if not any(x - 0.1 <= a and b <= y + 0.1 for x, y in seen["black"])]
    if frozen:
        r.add("frozen_picture", None, f"the picture stands still, check a card or still is intended: {spans(frozen)}")

    short = {(a, n) for a, n in rc.flash_frames(rc.steps(thumbs), thumbs)}
    if meta:
        edges = [0, *(round(c * FPS) for c in meta["cuts"]), meta["frames"]]
        short |= {(a, b - a) for a, b in zip(edges, edges[1:]) if b - a <= 5}
    names = [(n, f"{n} frame(s) at {a / FPS:.2f}s") for a, n in sorted(short)]
    r.rate("short_shots", [s for n, s in names if n <= 2], [s for n, s in names if n > 2], "no shot of 5 frames or less")
    strobes = rc.strobing(thumbs)
    r.add("flashing", not strobes, f"more than 3 flashes in a second: {spans(strobes)}" if strobes else
          "never more than 3 flashes in a second")

    bad, doubt, segments = [], [], (meta or {}).get("segments", [])
    for one, two, shared in rc.reused_footage(segments):
        one, two = (segments[n - 1].get("item", f"clip {n}") for n in (one, two))  # older cut lists do not name the clips
        (bad if shared >= FPS // 2 else doubt).append(f"{one} and {two} share {shared / FPS:.2f}s of footage")
    if not bad:
        doubt += [f"{a / FPS:.2f}s looks the same as {b / FPS:.2f}s for {n / FPS:.1f}s"
                  for a, b, n in rc.repeated_pictures(thumbs)]
    r.rate("repeated_shots", bad, doubt, "no picture shown twice")


def check_sound(r: Report, heard: dict, meta: dict | None, vdur: float, min_silence: float, silence_drop: float,
                cut_window: float) -> list[float]:
    """Loudness, channels, silences. Returns the cuts that need listening to first."""
    lufs, peak = heard["integrated_lufs"], heard["true_peak_dbtp"]
    r.add("loudness", abs(lufs - LOUD_I) <= LOUD_TOL, f"{lufs} LUFS-I, target {LOUD_I} ±{LOUD_TOL}")
    r.add("true_peak", peak <= LOUD_TP, f"{peak} dBTP, limit {LOUD_TP}")

    left, right, mono = (rc.speech_level(heard[k]) for k in ("left", "right", "mono"))
    both = [rc.mean_db([x, y]) for x, y in zip(heard["left"], heard["right"])]
    speech = rc.speech_level(both)
    if speech <= -60:
        r.add("channels", False, "no sound")
        return []
    side, lost = abs(left - right), speech - mono
    one, gone = rc.lost_channels(heard["left"], heard["right"], heard["mono"], speech)
    bad = [f"sound on one side only: {spans(one)}"] if one else ["sound on one side only"] if side > 20 else []
    if gone or lost > 10:
        bad.append("left and right cancel each other, almost silent on a phone speaker" + (f": {spans(gone)}" if gone else ""))
    r.rate("channels", bad, [f"left and right differ by {side:.0f} dB"] if side > 6 and not bad else [],
           "sound on both sides")

    # the other cuts go to cards and covers, where no two voices meet
    cuts = meta.get("sound_cuts", meta["cuts"]) if meta else []
    quiet = rc.quiet_spans(both, speech - silence_drop, min_silence)

    def near(span: tuple[float, float]) -> list[float]:
        return [c for c in cuts if span[0] <= c + cut_window and span[1] >= c - cut_window]

    def at_cuts(found: list[tuple[float, float]]) -> list[str]:
        return [f"{a:.2f}-{b:.2f}s near cut {', '.join(f'{c:.2f}' for c in near((a, b)))}" for a, b in found]
    if meta:
        gaps = [s for s in quiet if near(s)]
        # Under music a missing word never gets that quiet: look half-way between the speech and the background too.
        floor = max(sorted(both)[len(both) // 20], speech - 2 * silence_drop)
        dips = [s for s in rc.quiet_spans(both, (speech + floor) / 2, min_silence)
                if near(s) and not any(s[0] < b and a < s[1] for a, b in gaps)]
        r.rate("silence_at_cuts", at_cuts(gaps), [f"only background at {x}" for x in at_cuts(dips)], "no silence at any cut")
    elsewhere = [s for s in quiet if not near(s) and s[1] - s[0] >= max(1.0, min_silence)]
    if elsewhere:
        r.add("silence_elsewhere", None, f"listen: {spans(elsewhere)}")
    # In dB of full scale, and at the cuts to cards too: a muted card beside a pause leaves a hole that is short and has
    # no speech next to it, so the checks above say nothing. The fade-out at the end of the film is no hole.
    fade = math.ceil(FADE_FRAMES / FPS * rc.LEVELS_PER_SEC)
    holes = rc.sound_holes(both[:-fade], meta["cuts"] if meta else [])
    r.add("sound_holes", None if holes else True, f"hardly any sound, put room tone or music there: {spans(holes)}" if holes
          else "no hole in the sound")
    tight = rc.cuts_on_sound(both, cuts, speech)
    if tight:
        r.add("cuts_on_speech", None, "sound right up to the cut, a syllable may be cut in half: " +
              ", ".join(f"{c:.2f}s" for c in tight))
    return tight


def check_subtitles(r: Report, text: str, cuts: list[float], vdur: float) -> None:
    layout: list[str] = []
    cues = parse_srt(text, layout)
    if text.strip() and not cues:
        layout.append("the file has text but no cues")
    for n, c in enumerate(cues):
        layout += [f"cue {c['index']}: {p}" for p in rc.cue_layout(c, MAX_LINE_WIDTH)]
        if c["end"] <= c["start"] or c["end"] > vdur + 0.001:
            layout.append(f"cue {c['index']}: timing {c['start']:.3f}-{c['end']:.3f}s outside video")
        if n and c["start"] < cues[n - 1]["end"] - 0.001:
            layout.append(f"cue {c['index']}: overlaps cue {cues[n - 1]['index']}")
    r.add("subtitles", not layout, "; ".join([f"{len(cues)} cues", *layout]))
    bad, doubt = rc.cue_timing(cues, cuts)
    r.rate("subtitle_timing", bad, doubt, "speed, time on screen and gaps are fine")
    style = [f"cue {c['index']}: {p}" for c in cues for p in rc.cue_style(c)]
    r.add("subtitle_style", not style, "; ".join(style) or "punctuation is fine")


# checks that can fail for a reason the film intends, and so can be let through by name
ALLOWABLE = ["channels", "flashing", "reading_time", "repeated_shots", "short_shots", "silence_at_cuts", "subtitle_style",
             "subtitle_timing"]


def qc(path: Path, cuts_json: Path | None = None, srt: Path | None = None, min_silence: float = 0.6,
       silence_drop: float = 20.0, cut_window: float = 0.5, size: tuple[int, int] | None = None,
       allow: Iterable[str] = ()) -> dict:
    meta = read_cut_list(cuts_json) if cuts_json else None
    size = size or (tuple(meta["size"]) if meta and "size" in meta else (W, H))
    j = ffprobe(path)
    v = picture_stream(j)
    if v is None:
        raise ReelError(f"{path}: no video stream")
    a = next((s for s in j["streams"] if s["codec_type"] == "audio"), None)
    info = describe(j, str(path), pts_jitter(path))
    vdur, adur = info["video"]["duration"], (stream_duration(a) or info["duration"]) if a else 0.0
    strange = bool(meta) and meta.get("sha256") not in (None, sha256(path))
    # what the edit allows is for the film it was written for; older cut lists do not have it
    r = Report(dict.fromkeys(allow, "--allow") | (meta.get("qc_allow", {}) if meta and not strange else {}))

    check_file(r, path, j, info, v, a, size)
    if strange:
        r.add("cut_list", None, f"{cuts_json.name} was written for another version of this film: what it allows does not count, "
              "and if the cuts have moved, the checks at the cuts looked in the wrong places")
    elif not meta:
        r.add("cut_list", None, "no .cuts.json next to the film: length and silence at the cuts NOT CHECKED (--cuts)")
    seen = watch(path)
    heard = listen(path) if a else None
    errors = seen["errors"] + (heard["errors"] if heard else [])
    r.add("decode", not errors, f"{len(errors)} errors, the file is damaged; the first: {errors[0][:200]}" if errors else
          "picture and sound decode without errors")
    check_picture(r, seen, meta, vdur)
    tight: list[float] = []
    if a:
        lead = info["audio"]["start"] - info["video"]["start"]
        r.add("av_sync", max(abs(lead), abs(lead + adur - vdur)) <= 1 / FPS + 0.05,
              f"video {vdur:.3f}s, audio {adur:.3f}s, audio starts {lead:+.3f}s (track times only, not lips)")
        tight = check_sound(r, heard, meta, vdur, min_silence, silence_drop, cut_window)
    else:
        r.add("sound", False, "no audio track")
    cuts = meta["cuts"] if meta else []
    joins = meta.get("sound_cuts", cuts) if meta else []
    if srt:
        check_subtitles(r, read_text(srt), cuts, vdur)
    elif not meta or meta.get("srt_sha256", "?"):  # null: the edit asks for no subtitles
        r.add("subtitles", None, "no .srt next to the film: NOT CHECKED (--srt)")

    lo = {k: heard[k] if math.isfinite(heard[k]) else None for k in ("integrated_lufs", "true_peak_dbtp")} if a else None
    return {"file": str(path), "ok": all(c["result"] != "FAIL" for c in r.checks),
            "warnings": sum(c["result"] == "WARN" for c in r.checks), "checks": r.checks,
            "listen_at_cuts": [round(c, 3) for c in joins], "listen_first": [round(c, 3) for c in tight],
            "not_checked": NOT_CHECKED, "loudness": lo, "black": seen["black"], "frozen": seen["frozen"]}


# ---------------------------------------------------------------- cli

def print_report(r: dict) -> None:
    for c in r["checks"]:
        print(f"{c['result']:4}  {c['check']:18} {c['detail']}")
    if r["listen_at_cuts"]:
        print(f"      listen 1 s either side of each cut: {', '.join(f'{c:.2f}s' for c in r['listen_at_cuts'])}")
    print(f"      a machine cannot tell: {', '.join(r['not_checked'])}")
    n = r["warnings"]
    print(("QC: PASS" if r["ok"] else "QC: FAIL") + (f", {n} warning{'s' * (n > 1)} for a person to look at" if n else ""))


def sidecar(given: Path | None, default: Path) -> Path | None:
    """A file named on the command line has to exist; the one next to the film may be missing (qc then says so)."""
    if given and not given.is_file():
        raise ReelError(f"file not found: {given}")
    return given or (default if default.is_file() else None)


def render_and_check(args: argparse.Namespace) -> dict:
    sys.modules.setdefault("reel", sys.modules[__name__])  # run as a script, this file is not called "reel" yet
    import reel_timeline as rt
    size = SIZES["480x854" if args.preview else args.size]
    name = args.timeline.stem + (".preview" if args.preview else "") + ".mp4"
    out = args.out or args.timeline.parent / "out" / name
    made = rt.render(args.timeline, out, size, args.crf, args.force, args.check, not args.preview, args.pin)
    if args.check:
        r = {"file": str(args.timeline), "checks": [], "listen_at_cuts": [], "not_checked": ["the film itself"]}
    else:
        r = qc(out, out.with_suffix(".cuts.json"), made["srt"] and Path(made["srt"]), size=size)
        r["made"] = {k: made[k] for k in ("pieces", "pieces_made", "seconds", "sound", "warnings")}
        for w in made["warnings"]:
            print(f"reel: warning: {w}", file=sys.stderr)
    own = Report(made["qc_allow"])
    for check in made["advice"]:
        own.add(*check)
    r["checks"] = own.checks + r["checks"]
    r["ok"] = all(c["result"] != "FAIL" for c in r["checks"])
    r["warnings"] = sum(c["result"] == "WARN" for c in r["checks"])
    if not args.check:
        line = {"film": str(out), "sha256": made["sha256"], "timeline": args.timeline.name, "size": made["size"],
                "timeline_sha256": made["timeline_sha256"], "brand_sha256": made["brand_sha256"], "qc_ok": r["ok"],
                "failed": [c["check"] for c in r["checks"] if c["result"] == "FAIL"], "allowed": made["qc_allow"]}
        with (args.timeline.parent / "renders.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
    return r


def sheet(path: Path, out: Path, start: float = 0.0, every: float = 1.0) -> dict:
    """Up to 40 small frames in rows of 8, so someone who can only read pictures can look through a film."""
    if not 0.03 <= every <= 60 or start < 0:
        raise ReelError("--every must be 0.03 to 60 seconds, --start 0 or more")
    length = describe(ffprobe(path))["video"]
    if not length or start >= length["duration"]:
        raise ReelError(f"{path}: no picture at {start:g}s")
    whole = max(1, math.ceil((length["duration"] - start) / every - 1e-6))
    count = min(40, whole)
    left = [f"40 frames end at {start + 39 * every:g}s of {length['duration']:.1f}s; go on with --start {start + 40 * every:g}"]
    rows = math.ceil(count / 8)
    with part_file(out) as tmp:
        run(FF + ["-v", "error", *DECODE, "-ss", f"{start:.3f}", "-i", media(path), "-an", "-vf",
                  f"fps=1/{every:g}:start_time=0:round=up,scale=240:-2,tile=8x{rows}:padding=6:color=white", "-frames:v", "1",
                  "-update", "1", media(tmp)])
    return {"output": str(out), "warnings": left if whole > count else [], "frames": count,
            "times": [[round(start + (r * 8 + c) * every, 2) for c in range(8) if r * 8 + c < count] for r in range(rows)]}


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # on Windows a pipe is not UTF-8, and a report may quote any caption
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="reel", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("probe", help="report format, rotation, VFR, HDR and colour of media files")
    p.add_argument("files", nargs="+", type=Path)
    n = sub.add_parser("normalize", help="make a CFR 30 fps SDR Rec.709 working file")
    n.add_argument("src", type=Path)
    n.add_argument("out", type=Path)
    n.add_argument("--crf", type=int, default=16)
    n.add_argument("--transfer", choices=["hlg", "pq", "sdr"], help="say what the footage is when the file does not")
    n.add_argument("--force", action="store_true", help="replace OUT even if it may be original footage")
    q = sub.add_parser("qc", help="check a finished reel")
    q.add_argument("video", type=Path)
    q.add_argument("--cuts", type=Path, help="the .cuts.json from `reel render` (default: next to the video)")
    q.add_argument("--srt", type=Path, help="subtitle file (default: next to the video)")
    q.add_argument("--json", action="store_true", help="print the report as JSON")
    q.add_argument("--size", choices=list(SIZES), help="expected size (default: from the cut list, else 1080x1920)")
    q.add_argument("--min-silence", type=float, default=0.6, help="shortest silence at a cut that fails, in seconds")
    q.add_argument("--silence-drop", type=float, default=20.0, help="how far below the speech counts as silence, in dB")
    q.add_argument("--allow", action="append", default=[], choices=ALLOWABLE, metavar="CHECK",
                   help=f"this is intended: warn instead of fail ({', '.join(ALLOWABLE)}); repeat for more")
    e = sub.add_parser("render", help="make a film from timeline.vNN.json and brand.json, then check it")
    e.add_argument("timeline", type=Path)
    e.add_argument("-o", "--out", type=Path, help="the film (default: out/TIMELINE.preview.mp4 or .mp4)")
    e.add_argument("--size", choices=list(SIZES), default="1080x1920")
    e.add_argument("--preview", action="store_true", help="quick look: 480x854, and missing licences only warn")
    e.add_argument("--check", action="store_true", help="only check the edit, make nothing")
    e.add_argument("--pin", action="store_true", help='write the "sha256" of every source into the edit file')
    e.add_argument("--crf", type=int, default=18)
    e.add_argument("--force", action="store_true", help="replace OUT even if it may be original footage")
    e.add_argument("--json", action="store_true", help="print the report as JSON")
    w = sub.add_parser("transcribe", help="write a draft caption file from speech, on this computer")
    w.add_argument("video", type=Path)
    w.add_argument("-o", "--out", type=Path, required=True, help="name without ending: OUT.csv and OUT.words.json")
    w.add_argument("--src", help='name of this file in the "sources" of the edit file (default: its file name)')
    w.add_argument("--force", action="store_true", help="replace OUT.csv even if it may have been corrected")
    v = sub.add_parser("voices", help="tell who says each caption by comparing voices, on this computer")
    v.add_argument("video", type=Path)
    v.add_argument("captions", type=Path, help="OUT.csv from `reel transcribe`")
    for who, text in (("say", "the interviewee"), ("ask", "the interviewer")):
        v.add_argument(f"--{who}", action="append", required=True, metavar="FROM-TO",
                       help=f"seconds where only {text} speaks; at least twice")
    v.add_argument("--write", action="store_true", help="put the sure ones into the style column of the caption file")
    o = sub.add_parser("second-ear", help="hear the captions again with a model that knows Taiwanese, and list what differs")
    o.add_argument("video", type=Path)
    o.add_argument("captions", type=Path)
    i = sub.add_parser("pieces", help="hear every stretch of speech of an edit alone, with both models, to find leftovers at the cuts")
    i.add_argument("edit", type=Path, help="timeline.vNN.json")
    i.add_argument("--captions", type=Path, help='caption file of the footage (default: the "captions" of the edit)')
    m = sub.add_parser("joints", help="level and pitch 0.1 s before and after every cut of an edit, for someone who cannot listen")
    m.add_argument("edit", type=Path, help="timeline.vNN.json")
    m.add_argument("--json", action="store_true", help="print the numbers as JSON")
    a = sub.add_parser("relisten", help="recognize the finished film again and compare it with its subtitles")
    a.add_argument("video", type=Path)
    a.add_argument("--srt", type=Path, help="default: VIDEO.srt, or the spoken lines in VIDEO.heard.srt")
    t = sub.add_parser("sheet", help="one picture with a frame of the film every so many seconds")
    t.add_argument("video", type=Path)
    t.add_argument("-o", "--out", type=Path, required=True)
    t.add_argument("--start", type=float, default=0.0)
    t.add_argument("--every", type=float, default=1.0, help="seconds between frames")
    y = sub.add_parser("study", help="measure a finished film and lay out every half second, to learn how it was made")
    y.add_argument("video", type=Path)
    y.add_argument("-o", "--out", type=Path, required=True, help="folder for study.json and the sheets")
    y.add_argument("--every", type=float, default=0.5, help="seconds between frames")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "probe":
            result = [probe(f) for f in args.files]
        elif args.cmd == "normalize":
            result = normalize(args.src, args.out, args.crf, args.transfer, args.force)
        elif args.cmd == "render":
            r = render_and_check(args)
            print(json.dumps(r, ensure_ascii=False, indent=2, allow_nan=False)) if args.json else print_report(r)
            return 0 if r["ok"] else 1
        elif args.cmd == "joints":
            sys.modules.setdefault("reel", sys.modules[__name__])
            import reel_timeline
            r = reel_timeline.joints(reel_timeline.Timeline(args.edit))
            print(json.dumps(r, ensure_ascii=False, indent=2) if args.json else reel_timeline.joints_table(r))
            return 0
        elif args.cmd in ("transcribe", "voices", "second-ear", "pieces", "relisten"):
            sys.modules.setdefault("reel", sys.modules[__name__])
            import reel_listen
            if args.cmd == "transcribe":
                result = reel_listen.transcribe(args.video, args.out, args.src, args.force)
            elif args.cmd == "voices":
                result = reel_listen.voices(args.video, args.captions, {"say": parse_spans(args.say), "ask": parse_spans(args.ask)},
                                            args.write)
            elif args.cmd == "second-ear":
                result = reel_listen.second_ear(args.video, args.captions)
            elif args.cmd == "pieces":
                import reel_timeline
                edit = reel_timeline.Timeline(args.edit)
                result = reel_listen.pieces(edit, args.captions or edit.captions_file)
            else:
                result = reel_listen.relisten(args.video, sidecar(args.srt, args.video.with_suffix(".srt"))
                                              or sidecar(None, args.video.with_suffix(".heard.srt")))
        elif args.cmd == "sheet":
            result = sheet(args.video, args.out, args.start, args.every)
        elif args.cmd == "study":
            sys.modules.setdefault("reel", sys.modules[__name__])
            import reel_study
            result = reel_study.study(args.video, args.out, args.every)
        else:
            r = qc(args.video, sidecar(args.cuts, args.video.with_suffix(".cuts.json")),
                   sidecar(args.srt, args.video.with_suffix(".srt")), args.min_silence, args.silence_drop,
                   size=SIZES[args.size] if args.size else None, allow=args.allow)
            print(json.dumps(r, ensure_ascii=False, indent=2, allow_nan=False)) if args.json else print_report(r)
            return 0 if r["ok"] else 1
        print(json.dumps(result, ensure_ascii=False, indent=2))
        for w in result["warnings"] if isinstance(result, dict) else []:
            print(f"reel: warning: {w}", file=sys.stderr)
    except (ReelError, OSError) as e:
        print(f"reel: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("reel: stopped", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    # A plain kill would leave ffmpeg encoding on its own; as an exception it stops ffmpeg and removes the .part file.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    if hasattr(signal, "SIGHUP") and signal.getsignal(signal.SIGHUP) != signal.SIG_IGN:  # ignored under nohup
        signal.signal(signal.SIGHUP, lambda *_: sys.exit(129))
    if hasattr(signal, "SIGPIPE"):
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)  # `reel qc film.mp4 | head -1` ends quietly
    try:
        sys.exit(main())
    except Exception:  # not 1: that means "the film failed qc"
        traceback.print_exc()
        sys.exit(3)
