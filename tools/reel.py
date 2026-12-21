#!/usr/bin/env python3
"""reel: single-interview vertical Reel pipeline on ffmpeg (stdlib only).

  reel probe FILE...                 report format, rotation, VFR, HDR; say whether to normalize
  reel normalize IN OUT              make the working file: CFR 30 fps, SDR Rec.709 8-bit, 48 kHz stereo
  reel cut EDIT.csv -o OUT.mp4       cut the paper edit into 1080x1920 30 fps, write OUT.srt and OUT.cuts.json
  reel qc OUT.mp4                    check delivery spec, loudness, silence at cuts, black frames, subtitles

Cuts are taken from working files only (output of `normalize`): phone footage is often VFR, rotated or HDR,
and cut points read off such a file drift. Every segment is rounded to whole frames and the audio of each
segment is padded/trimmed to exactly that length, so picture and sound cannot drift apart across cuts.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import shlex
import subprocess as sp
import sys
import unicodedata
from fractions import Fraction
from pathlib import Path

FF = ["ffmpeg", "-hide_banner", "-nostdin", "-nostats", "-y"]
W, H, FPS = 1080, 1920, 30
SAMPLES_PER_FRAME = 48000 // FPS
SIZES = {"1080x1920": (1080, 1920), "1440x2560": (1440, 2560)}
HDR_TRANSFERS = {"smpte2084", "arib-std-b67"}
REC709 = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]
X264 = ["-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p"]
# Instagram API reel limits: 25 Mbps video, 128 kbps audio, closed GOP (x264 default)
DELIVERY = ["-maxrate", "20M", "-bufsize", "40M"]
LOUD_I, LOUD_TOL, LOUD_TP = -15.0, 0.5, -1.0
EDGE_FADE = 0.008  # seconds of fade at every audio cut edge: removes clicks without eating consonants
MAX_LINE_WIDTH = 14  # full-width characters per subtitle line at 68 px on 1080 px with side margins


class ReelError(Exception):
    pass


def run(cmd: list[str]) -> sp.CompletedProcess:
    p = sp.run(cmd, capture_output=True, text=True)
    if p.returncode:
        raise ReelError(f"command failed rc={p.returncode}: {shlex.join(cmd)}\n{p.stderr[-3000:]}")
    return p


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
                           str(path)]).stdout)


def pts_jitter(path: Path) -> float | None:
    """Spread of frame durations in seconds, from packet timestamps (the reliable VFR test)."""
    out = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time",
               "-of", "csv=p=0", str(path)]).stdout
    ts = sorted(float(x) for x in out.split() if x.replace(".", "", 1).lstrip("-").isdigit())
    deltas = [b - a for a, b in zip(ts, ts[1:]) if b > a]
    return (max(deltas) - min(deltas)) if len(deltas) > 1 else None


def describe(j: dict, path: str = "", jitter: float | None = None) -> dict:
    """Summarise ffprobe JSON and list why the file is not yet a working file."""
    streams = j.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"
              and not s.get("disposition", {}).get("attached_pic")), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    info: dict = {"path": path, "duration": round(float(j.get("format", {}).get("duration", 0) or 0), 3),
                  "video": None, "audio": None}
    reasons = []
    if v:
        rot = next((int(float(sd["rotation"])) for sd in v.get("side_data_list", []) if "rotation" in sd),
                   int(float(v.get("tags", {}).get("rotate", 0) or 0)))
        w, h = int(v["width"]), int(v["height"])
        if abs(rot) % 180 == 90:  # ffmpeg autorotates on decode: report the size people see
            w, h = h, w
        r_rate, avg_rate = rate(v.get("r_frame_rate")), rate(v.get("avg_frame_rate"))
        transfer = v.get("color_transfer") or "unknown"
        pix = v.get("pix_fmt") or ""
        frame = 1 / float(avg_rate or r_rate or FPS)
        vfr = (jitter > frame / 4) if jitter is not None else (bool(avg_rate) and abs(float(r_rate - avg_rate)) > 0.01)
        dovi = any("DOVI" in sd.get("side_data_type", "") for sd in v.get("side_data_list", []))
        info["video"] = {"codec": v.get("codec_name"), "width": w, "height": h, "rotation": rot,
                         "duration": round(stream_duration(v) or info["duration"], 3),
                         "pix_fmt": pix, "r_frame_rate": str(r_rate), "avg_frame_rate": str(avg_rate),
                         "vfr": vfr, "color_transfer": transfer, "color_primaries": v.get("color_primaries"),
                         "hdr": transfer in HDR_TRANSFERS or dovi, "dolby_vision": dovi, "ten_bit": bool(re.search(r"1[02](le|be)?$", pix))}
        if vfr:
            reasons.append("variable frame rate")
        if (avg_rate or r_rate) != FPS:
            reasons.append(f"frame rate {float(avg_rate or r_rate):.3f} is not {FPS}")
        if rot:
            reasons.append(f"rotation {rot}")
        if transfer in HDR_TRANSFERS or dovi:
            reasons.append(f"HDR ({transfer}{', Dolby Vision' if dovi else ''})")
        if pix not in ("yuv420p", "yuvj420p"):
            reasons.append(f"pixel format {pix}")
    else:
        reasons.append("no video stream")
    if a:
        info["audio"] = {"codec": a.get("codec_name"), "sample_rate": int(a.get("sample_rate", 0) or 0),
                         "channels": a.get("channels")}
        if info["audio"]["sample_rate"] != 48000 or a.get("channels") != 2:
            reasons.append("audio is not 48 kHz stereo")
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


def probe(path: Path) -> dict:
    j = ffprobe(path)
    has_v = any(s.get("codec_type") == "video" for s in j.get("streams", []))
    return describe(j, str(path), pts_jitter(path) if has_v else None)


# ---------------------------------------------------------------- normalize

def tonemap_chain(transfer: str) -> str:
    # CPU zscale + hable, the chain measured clean on this project's phone footage; GPU libplacebo showed
    # misplaced blocks on moving edges on the same device, so it is not offered.
    return (f"zscale=tin={transfer}:min=bt2020nc:pin=bt2020:t=linear:npl=100,format=gbrpf32le,"
            "zscale=p=bt709,tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p")


def normalize(src: Path, out: Path, crf: int = 16) -> dict:
    info = probe(src)
    if not info["video"]:
        raise ReelError(f"{src}: no video stream")
    vf = [f"fps={FPS}"]
    if info["video"]["hdr"]:
        tin = info["video"]["color_transfer"]
        vf.insert(0, tonemap_chain(tin if tin in HDR_TRANSFERS else "arib-std-b67"))
    else:
        vf.append("format=yuv420p")
    if out.suffix.lower() not in (".mov", ".mkv"):
        raise ReelError(f"{out}: use a .mov or .mkv working file (it keeps lossless PCM audio)")
    inputs, maps = ["-i", str(src)], ["-map", "0:v:0"]
    if info["audio"]:
        maps += ["-map", "0:a:0"]
    else:  # silent track so every later step can assume audio exists
        inputs += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
        maps += ["-map", "1:a:0", "-shortest"]
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.stem}.part{out.suffix}")
    run(FF + ["-v", "error"] + inputs + maps + ["-vf", ",".join(vf), "-fps_mode", "cfr"] + X264 +
        ["-crf", str(crf), "-g", str(FPS)] + REC709 + ["-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(tmp)])
    tmp.replace(out)
    return {"output": str(out), "source": info, "result": probe(out)}


# ---------------------------------------------------------------- edit list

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
    return h * 3600 + mnt * 60 + float(c)


def to_frame(t: float) -> int:
    """Nearest frame, halves rounded up (Python's round() sends 0.5 to the even neighbour)."""
    return math.floor(t * FPS + 0.5 + 1e-9)


def load_edit(csv_path: Path) -> list[dict]:
    """Paper edit: columns source,in,out,subtitle (note is optional). Paths are relative to the CSV."""
    if not csv_path.is_file():
        raise ReelError(f"edit list not found: {csv_path}")
    try:
        with csv_path.open(newline="", encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
    except UnicodeDecodeError as e:
        raise ReelError(f"{csv_path}: not UTF-8 text (byte {e.start}); save it as \"CSV UTF-8\"") from e
    if not rows:
        raise ReelError(f"{csv_path}: no rows")
    missing = {"source", "in", "out"} - set(rows[0])
    if missing:
        raise ReelError(f"{csv_path}: missing column(s) {', '.join(sorted(missing))}")
    segs, infos = [], {}
    for n, r in enumerate(rows, start=2):  # line 1 is the header
        empty = [k for k in ("source", "in", "out") if not (r.get(k) or "").strip()]
        if empty:
            raise ReelError(f"{csv_path}:{n}: no value for {', '.join(empty)}")
        src = (csv_path.parent / r["source"].strip()).resolve()
        if src not in infos:
            info = probe(src)
            if info["needs_normalize"]:
                raise ReelError(f"{csv_path}:{n}: {src.name} is not a working file "
                                f"({'; '.join(info['needs_normalize'])}): run `reel normalize` first")
            infos[src] = info
        t_in, t_out = parse_time(r["in"]), parse_time(r["out"])
        # round each end to a frame on its own, half up: the error stays under 1/60 s at either end
        first = to_frame(t_in)
        frames = to_frame(t_out) - first
        if frames <= 0:
            raise ReelError(f"{csv_path}:{n}: out ({r['out']}) must be after in ({r['in']})")
        vdur = (infos[src]["video"] or {}).get("duration", infos[src]["duration"])
        if t_out > vdur + 1 / FPS:  # the picture's end, not the file's: a longer audio track would freeze it
            raise ReelError(f"{csv_path}:{n}: out {t_out:.3f}s is past the end of the picture in {src.name} "
                            f"({vdur:.3f}s)")
        start = first / FPS
        segs.append({"line": n, "source": src, "in": start, "frames": frames,
                     "subtitle": (r.get("subtitle") or "").strip()})
    return segs


# ---------------------------------------------------------------- cut

def framing(zoom: float, dx: float, dy: float, size: tuple[int, int] = (W, H)) -> str:
    """One fixed framing for every segment: cover the output size, zoom, crop around centre + offset."""
    w, h = size
    sw, sh = round(w * zoom), round(h * zoom)
    return (f"scale={sw}:{sh}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h}:(iw-{w})/2+({dx})*iw:(ih-{h})/2+({dy})*ih,setsar=1")


def segment_graph(segs: list[dict], zoom: float, dx: float, dy: float, with_video: bool = True,
                  size: tuple[int, int] = (W, H)) -> str:
    parts, labels = [], ""
    for i, s in enumerate(segs):
        d = s["frames"] / FPS
        if with_video:
            parts.append(f"[{i}:v:0]trim=end_frame={s['frames']},setpts=PTS-STARTPTS,"
                         f"{framing(zoom, dx, dy, size)},format=yuv420p[v{i}]")
        parts.append(f"[{i}:a:0]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,apad,"
                     f"atrim=end_sample={s['frames'] * SAMPLES_PER_FRAME},asetpts=PTS-STARTPTS,afade=t=in:d={EDGE_FADE},"
                     f"afade=t=out:st={max(d - EDGE_FADE, 0):.6f}:d={EDGE_FADE}[a{i}]")
        labels += f"[v{i}][a{i}]" if with_video else f"[a{i}]"
    v = 1 if with_video else 0
    parts.append(f"{labels}concat=n={len(segs)}:v={v}:a=1" + ("[vout][aout]" if with_video else "[aout]"))
    return ";".join(parts)


def seg_inputs(segs: list[dict]) -> list[str]:
    args = []
    for s in segs:  # small pad past the end so trim/atrim, not the demuxer, decide the length
        args += ["-ss", f"{s['in']:.6f}", "-t", f"{s['frames'] / FPS + 0.5:.6f}", "-i", str(s["source"])]
    return args


def measure_loudness(segs: list[dict]) -> dict:
    graph = segment_graph(segs, 1, 0, 0, with_video=False) + \
        f";[aout]loudnorm=I={LOUD_I}:TP={LOUD_TP - 0.5}:LRA=11:print_format=json[m]"
    err = run(FF + ["-v", "info"] + seg_inputs(segs) + ["-filter_complex", graph, "-map", "[m]",
                                                         "-f", "null", "-"]).stderr
    blob = err[err.rfind("{"):err.rfind("}") + 1]
    try:
        return json.loads(blob)
    except json.JSONDecodeError as e:
        raise ReelError(f"loudnorm measurement not found in ffmpeg output: {e}") from e


def fmt_srt_time(t: float) -> str:
    ms = round(t * 1000)
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def cut(csv_path: Path, out: Path, zoom: float = 1.0, dx: float = 0.0, dy: float = 0.0,
        loudnorm: bool = False, crf: int = 18, size: tuple[int, int] = (W, H)) -> dict:
    segs = load_edit(csv_path)
    graph = segment_graph(segs, zoom, dx, dy, size=size)
    loud = None
    if loudnorm:
        m = measure_loudness(segs)
        loud = {k: m[k] for k in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")}
        if not math.isfinite(float(m["input_i"])):
            raise ReelError("--loudnorm: the cut is silent (measured loudness "
                            f"{m['input_i']} LUFS), there is nothing to normalise")
        # loudnorm treats a measured value equal to its default as "not given" and then silently runs in
        # dynamic mode (seen with measured_LRA=0.00 on a steady tone; the threshold's default is -70),
        # so never pass a default back
        nz = {k: ("0.01" if float(v) == 0 else "-69.99" if k == "input_thresh" and float(v) == -70 else v)
              for k, v in m.items() if k.startswith("input_")}
        graph += (f";[aout]loudnorm=I={LOUD_I}:TP={LOUD_TP - 0.5}:LRA=11:measured_I={nz['input_i']}:"
                  f"measured_TP={nz['input_tp']}:measured_LRA={nz['input_lra']}:"
                  f"measured_thresh={nz['input_thresh']}:offset={m['target_offset']}:linear=true:print_format=json,"
                  f"aresample=48000[anorm]")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.stem}.part{out.suffix}")
    proc = run(FF + ["-v", "info" if loudnorm else "error"] + seg_inputs(segs) +
        ["-filter_complex", graph, "-map", "[vout]", "-map", "[anorm]" if loudnorm else "[aout]",
         "-r", str(FPS), "-fps_mode", "cfr"] + X264 + ["-crf", str(crf), "-g", str(FPS)] + DELIVERY + REC709 +
        ["-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(tmp)])
    tmp.replace(out)
    if loudnorm:  # loudnorm silently falls back to dynamic mode when linear gain would break the peak limit
        err = proc.stderr
        loud["normalization_type"] = json.loads(err[err.rfind("{"):err.rfind("}") + 1]).get("normalization_type")

    cuts, cues, t, frame = [], [], 0.0, 0
    for i, s in enumerate(segs):
        start, frame = frame / FPS, frame + s["frames"]
        end = frame / FPS
        if i:
            cuts.append(round(start, 6))
        if s["subtitle"]:
            cues.append((start, end, s["subtitle"].replace("\\n", "\n").replace("｜", "\n")))
        t = end
    srt = out.with_suffix(".srt")
    srt.write_text("".join(f"{n}\n{fmt_srt_time(a)} --> {fmt_srt_time(b)}\n{txt}\n\n"
                           for n, (a, b, txt) in enumerate(cues, start=1)), encoding="utf-8")
    meta = {"output": str(out), "srt": str(srt), "frames": frame, "duration": round(t, 6), "cuts": cuts,
            "segments": [{"line": s["line"], "source": s["source"].name, "in": s["in"], "frames": s["frames"]}
                         for s in segs], "size": list(size), "framing": {"zoom": zoom, "dx": dx, "dy": dy}, "loudnorm": loud}
    out.with_suffix(".cuts.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


# ---------------------------------------------------------------- qc

def parse_srt(text: str) -> list[dict]:
    cues = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = block.strip().splitlines()
        if len(lines) < 2:
            continue
        m = re.match(r"(\d+):(\d+):(\d+),(\d+)\s*-->\s*(\d+):(\d+):(\d+),(\d+)", lines[1])
        if not m:
            raise ReelError(f"bad SRT timing line: {lines[1]!r}")
        g = [int(x) for x in m.groups()]
        cues.append({"index": lines[0].strip(), "start": g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000,
                     "end": g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000, "lines": lines[2:]})
    return cues


def text_width(s: str) -> float:
    return sum(1 if unicodedata.east_asian_width(c) in "WF" else 0.5 for c in s)


def loudness(path: Path) -> dict:
    err = run(FF + ["-v", "info", "-i", str(path), "-vn", "-af", "ebur128=peak=true", "-f", "null", "-"]).stderr
    summary = err[err.rfind("Summary:"):]
    i = re.search(r"I:\s+(-?[\d.]+|-inf) LUFS", summary)
    tp = re.search(r"True peak:\s+Peak:\s+(-?[\d.]+|-inf) dBFS", summary)
    if not i or not tp:
        raise ReelError("ebur128 summary not found in ffmpeg output")
    return {"integrated_lufs": float(i.group(1)), "true_peak_dbtp": float(tp.group(1))}


def detect(path: Path, silence_db: float, min_silence: float) -> dict:
    err = run(FF + ["-v", "info", "-i", str(path), "-af", f"silencedetect=n={silence_db}dB:d={min_silence}",
                    "-vf", "blackdetect=d=0.1:pix_th=0.10", "-f", "null", "-"]).stderr
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", err)]
    ends = [float(x) for x in re.findall(r"silence_end: (-?[\d.]+)", err)]
    silences = [[round(max(s, 0), 3), round(e, 3) if e is not None else None]
                for s, e in zip(starts, ends + [None] * (len(starts) - len(ends)))]
    blacks = [[float(a), float(b)] for a, b in re.findall(r"black_start:(-?[\d.]+) black_end:(-?[\d.]+)", err)]
    return {"silences": silences, "black": blacks}


def qc(path: Path, cuts_json: Path | None = None, srt: Path | None = None, silence_db: float = -45.0,
       min_silence: float = 0.6, cut_window: float = 0.5, size: tuple[int, int] | None = None) -> dict:
    checks: list[dict] = []

    def add(name: str, ok: bool | None, detail: str) -> None:  # None = warning, needs a person to look
        checks.append({"check": name, "result": "PASS" if ok else ("WARN" if ok is None else "FAIL"),
                       "detail": detail})

    meta = json.loads(cuts_json.read_text(encoding="utf-8")) if cuts_json else None
    size = size or (tuple(meta["size"]) if meta and "size" in meta else (W, H))
    j = ffprobe(path)
    info = describe(j, str(path))
    v = next((s for s in j["streams"] if s["codec_type"] == "video"), None)
    if v is None:
        raise ReelError(f"{path}: no video stream")
    a = next((s for s in j["streams"] if s["codec_type"] == "audio"), None)
    spec = {"size": (v["width"], v["height"]) == tuple(size), "fps": rate(v.get("r_frame_rate")) == FPS,
            "codec": v.get("codec_name") == "h264", "pix_fmt": v.get("pix_fmt") == "yuv420p",
            "sar": v.get("sample_aspect_ratio", "1:1") in ("1:1", "0:1"),
            "color": (v.get("color_transfer"), v.get("color_primaries"), v.get("color_space")) ==
            ("bt709", "bt709", "bt709"),
            "audio": bool(a) and a.get("codec_name") == "aac" and int(a.get("sample_rate", 0)) == 48000
            and a.get("channels") == 2}
    bad = [k for k, ok in spec.items() if not ok]
    add("spec", not bad, f"{size[0]}x{size[1]} 30fps h264 yuv420p SAR 1:1 Rec.709 AAC 48k stereo"
        + (f"; wrong: {', '.join(bad)}" if bad else ""))

    vdur = float(v.get("duration") or info["duration"])
    adur = float(a.get("duration") or 0) if a else 0.0
    if meta:
        nb = int(run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries",
                      "stream=nb_read_packets", "-of", "csv=p=0", str(path)]).stdout.strip() or 0)
        add("frames", nb == meta["frames"], f"{nb} frames, edit list says {meta['frames']}")
    add("av_sync", abs(vdur - adur) <= 1 / FPS + 0.05, f"video {vdur:.3f}s, audio {adur:.3f}s")

    lo = loudness(path)
    ltype = ((meta or {}).get("loudnorm") or {}).get("normalization_type")
    if ltype and ltype != "linear":
        add("loudnorm_mode", None, f"loudnorm ran in {ltype} mode (it compresses dynamics); listen for pumping")
    add("loudness", abs(lo["integrated_lufs"] - LOUD_I) <= LOUD_TOL,
        f"{lo['integrated_lufs']} LUFS-I, target {LOUD_I} ±{LOUD_TOL}")
    add("true_peak", lo["true_peak_dbtp"] <= LOUD_TP, f"{lo['true_peak_dbtp']} dBTP, limit {LOUD_TP}")

    det = detect(path, silence_db, min_silence)
    cuts = meta["cuts"] if meta else []
    at_cut, elsewhere = [], []
    for s, e in det["silences"]:
        e = vdur if e is None else e
        near = [c for c in cuts if s <= c + cut_window and e >= c - cut_window]
        (at_cut if near else elsewhere).append({"start": s, "end": e, "cuts": near})
    add("silence_at_cuts", not at_cut,
        "no silence at any cut" if not at_cut else
        "; ".join(f"{x['start']:.2f}-{x['end']:.2f}s near cut {', '.join(f'{c:.2f}' for c in x['cuts'])}"
                  for x in at_cut))
    if elsewhere:
        add("silence_elsewhere", None, "listen: " + "; ".join(f"{x['start']:.2f}-{x['end']:.2f}s"
                                                              for x in elsewhere))
    if det["black"]:
        add("black_frames", None, "check these are intended: " +
            "; ".join(f"{b0:.2f}-{b1:.2f}s" for b0, b1 in det["black"]))

    if srt:
        cues = parse_srt(srt.read_text(encoding="utf-8"))
        problems = []
        for n, c in enumerate(cues):
            if len(c["lines"]) > 2:
                problems.append(f"cue {c['index']}: {len(c['lines'])} lines (max 2)")
            for ln in c["lines"]:
                if text_width(ln) > MAX_LINE_WIDTH:
                    problems.append(f"cue {c['index']}: line '{ln}' is {text_width(ln):g} wide "
                                    f"(max {MAX_LINE_WIDTH})")
            if c["end"] <= c["start"] or c["end"] > vdur + 0.001:
                problems.append(f"cue {c['index']}: timing {c['start']:.3f}-{c['end']:.3f}s outside video")
            if n and c["start"] < cues[n - 1]["end"] - 0.001:
                problems.append(f"cue {c['index']}: overlaps cue {cues[n - 1]['index']}")
        add("subtitles", not problems, f"{len(cues)} cues" + ("; " + "; ".join(problems) if problems else ""))

    listen = [round(c, 3) for c in cuts]
    report = {"file": str(path), "ok": all(c["result"] != "FAIL" for c in checks), "checks": checks,
              "listen_at_cuts": listen, "loudness": lo, "silences": det["silences"], "black": det["black"]}
    return report


# ---------------------------------------------------------------- cli

def print_report(r: dict) -> None:
    for c in r["checks"]:
        print(f"{c['result']:4}  {c['check']:18} {c['detail']}")
    if r["listen_at_cuts"]:
        print(f"      listen 1 s either side of each cut: {', '.join(f'{c:.2f}s' for c in r['listen_at_cuts'])}")
    print("QC: PASS" if r["ok"] else "QC: FAIL")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="reel", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("probe", help="report format, rotation, VFR and HDR of media files")
    p.add_argument("files", nargs="+", type=Path)
    n = sub.add_parser("normalize", help="make a CFR 30 fps SDR Rec.709 working file")
    n.add_argument("src", type=Path)
    n.add_argument("out", type=Path)
    n.add_argument("--crf", type=int, default=16)
    c = sub.add_parser("cut", help="cut a paper edit CSV into a 1080x1920 reel + SRT")
    c.add_argument("edit", type=Path)
    c.add_argument("-o", "--out", type=Path, required=True)
    c.add_argument("--zoom", type=float, default=1.0, help="one zoom for every segment, e.g. 1.2")
    c.add_argument("--dx", type=float, default=0.0, help="horizontal crop offset as a fraction of width")
    c.add_argument("--dy", type=float, default=0.0, help="vertical crop offset as a fraction of height")
    c.add_argument("--loudnorm", action="store_true", help=f"two-pass loudness to {LOUD_I} LUFS-I")
    c.add_argument("--crf", type=int, default=18)
    c.add_argument("--size", choices=sorted(SIZES), default="1080x1920", help="output size (1440x2560 = 2K)")
    q = sub.add_parser("qc", help="check a finished reel")
    q.add_argument("video", type=Path)
    q.add_argument("--cuts", type=Path, help="OUT.cuts.json from `reel cut` (default: next to the video)")
    q.add_argument("--srt", type=Path, help="subtitle file (default: next to the video)")
    q.add_argument("--json", action="store_true", help="print the report as JSON")
    q.add_argument("--size", choices=sorted(SIZES), help="expected size (default: from the cut list, else 1080x1920)")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "probe":
            print(json.dumps([probe(f) for f in args.files], ensure_ascii=False, indent=2))
        elif args.cmd == "normalize":
            print(json.dumps(normalize(args.src, args.out, args.crf), ensure_ascii=False, indent=2))
        elif args.cmd == "cut":
            if args.zoom < 1:
                raise ReelError("--zoom must be 1.0 or more (the frame is always filled)")
            print(json.dumps(cut(args.edit, args.out, args.zoom, args.dx, args.dy, args.loudnorm, args.crf,
                                 SIZES[args.size]),
                             ensure_ascii=False, indent=2))
        else:
            cuts = args.cuts or args.video.with_suffix(".cuts.json")
            srt = args.srt or args.video.with_suffix(".srt")
            r = qc(args.video, cuts if cuts.is_file() else None, srt if srt.is_file() else None,
                   size=SIZES[args.size] if args.size else None)
            print(json.dumps(r, ensure_ascii=False, indent=2)) if args.json else print_report(r)
            return 0 if r["ok"] else 1
    except ReelError as e:
        print(f"reel: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
