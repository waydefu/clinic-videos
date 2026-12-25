#!/usr/bin/env python3
"""Prepare footage for fxkit: single frames, and who is the person in each of them. Run with the Python of tools/fx/setup.py.

  prepare.py IN OUT_DIR from-to [from-to ...] [--no-person] [--threads N]     seconds of the footage, for example 33.4-37.2
  prepare.py PHOTO OUT.png --photo                                            one photo, cut out (needs setup.py --photos)

Writes OUT_DIR/NNNNNN.jpg and a_NNNNNN.png. Frame n shows second n / 30 of the footage.
Frames that are there already are kept, so more ranges can be added later. HLG phone footage gets a natural Rec.709 look; of other
HDR footage make a working file with `reel.py normalize` first and prepare that one.
OUT_DIR/look.json says which footage and which look the frames have: other footage or another look needs its own folder.
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort

sys.path.append(str(Path(__file__).resolve().parents[1]))
import reel  # noqa: E402

FPS = reel.FPS
MODELS = Path(os.environ.get("FX_MODEL_DIR") or Path.home() / ".local" / "share" / "fx-models")


def seconds(text: str) -> tuple[float, float]:
    a, b = map(float, text.split("-"))
    if not 0 <= a < b:
        raise argparse.ArgumentTypeError(f"{text}: write from-to in seconds")
    return a, b


def is_hlg(path: Path) -> bool:
    """HLG is what the look below is made for. Ordinary video needs none; any other HDR would come out grey, without a word."""
    v = reel.probe(path)["video"]
    if v is None:
        raise SystemExit(f"{path} has no picture")
    if hlg := v["color_transfer"] == reel.HDR_TRANSFERS["hlg"]:
        return hlg
    if v["hdr"] or v["color_primaries"] == "bt2020":
        raise SystemExit(f"{path} is HDR of another kind ({v['color_transfer']}): make a working file of it with reel.py normalize and prepare that one")
    return False


def natural_lut(out: Path, mix: float = .65, gamma: float = 1.08, sat: float = 1.05) -> None:
    """HLG to Rec.709 as a cube: a film-like tone curve mixed with the plain picture, so that skin keeps its colour."""
    n = 33
    b, g, r = np.meshgrid(*[np.linspace(0, 1, n)] * 3, indexing="ij")
    im = (np.stack([r, g, b], -1).reshape(-1, 3) * 65535).round().astype("<u2")

    def run(vf: str) -> np.ndarray:
        p = subprocess.run(["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb48le", "-s", f"{n}x{n * n}", "-i", "-", "-vf", vf,
                            "-f", "rawvideo", "-pix_fmt", "rgb48le", "-"], input=im.tobytes(), capture_output=True, check=True)
        return np.frombuffer(p.stdout, "<u2").reshape(-1, 3) / 65535
    film = run("setparams=color_primaries=bt2020:color_trc=arib-std-b67:colorspace=gbr:range=pc,format=gbrpf32le,"
               "zscale=tin=arib-std-b67:min=gbr:pin=bt2020:rin=pc:t=linear:npl=100:p=bt709,format=gbrpf32le,tonemap=hable:desat=0,"
               "zscale=tin=linear:t=bt709:m=gbr:p=bt709:r=pc,format=gbrp16le")
    plain = run("setparams=color_primaries=bt2020:color_trc=bt709:colorspace=gbr:range=pc,format=gbrp16le,"
                "zscale=tin=bt709:min=gbr:pin=bt2020:rin=pc:t=bt709:p=bt709:m=gbr:r=pc,format=gbrp16le")
    x = np.clip(film * (1 - mix) + plain * mix, 0, 1) ** (1 / gamma)
    x = np.where(x < .5, .5 * (2 * x) ** 1.06, 1 - .5 * (2 * (1 - x)) ** 1.06)  # a touch of contrast
    y = (x * [.2126, .7152, .0722]).sum(1, keepdims=True)
    x = np.clip(y + (x - y) * sat, 0, 1)
    out.write_text(f"LUT_3D_SIZE {n}\n" + "".join("%.5f %.5f %.5f\n" % tuple(v) for v in x))


def same_look(src: Path, out: Path, lut: Path | None) -> None:
    """Frames added later must match the ones that are there: a film that mixes two looks jumps in colour."""
    note = out / "look.json"
    now = {"footage": src.name, "bytes": src.stat().st_size, "look": hashlib.sha256(lut.read_bytes()).hexdigest() if lut else "none"}
    if note.is_file():
        if (old := json.loads(note.read_text(encoding="utf-8"))) != now:
            raise SystemExit(f"{out} holds frames of {old}, but this is {now}: use a new folder and prepare all ranges again")
    elif any(out.glob("[0-9]*.jpg")):
        print(f"{note} is missing (frames of an older version): compare the colours of old and new frames", file=sys.stderr)
    else:
        note.write_text(json.dumps(now), encoding="utf-8")


def frames(src: Path, out: Path, a: float, b: float, lut: str) -> None:
    first, count = round(a * FPS), round((b - a) * FPS)
    if all((out / f"{first + k:06d}.jpg").is_file() for k in range(count)):
        return
    look = (f"scale=in_color_matrix=bt2020nc:in_range=tv:out_range=pc:flags=accurate_rnd,format=gbrp10le,lut3d={lut},"
            if lut else "scale=in_range=tv:out_range=pc:flags=accurate_rnd,format=gbrp,")
    early = min(first, 1)  # the first frame after a jump can be doubled: read one more and drop it
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-ss", str(max(0, (first - early - .5) / FPS)), "-i", str(src), "-an", "-frames:v", str(count),
                    "-vf", f"fps={FPS},trim=start_frame={early},setpts=PTS-STARTPTS,{look}scale=out_color_matrix=bt601:out_range=pc,format=yuvj444p", "-q:v", "2",
                    "-start_number", str(first), str(out / "%06d.jpg")], check=True)
    if got := next((k for k in range(count) if not (out / f"{first + k:06d}.jpg").is_file()), None):
        print(f"{a:g}-{b:g}: {src} ends at {(first + got) / FPS:.2f} s, there are no frames after that", file=sys.stderr)
    elif got == 0:
        raise SystemExit(f"{a:g}-{b:g}: {src} has no picture at {a:g} s (it is {reel.probe(src)['duration']:.2f} s long)")


def people(out: Path, threads: int) -> int:
    """One matte per frame. The model remembers the last frame, so a run of frames is done in order."""
    o = ort.SessionOptions()
    o.intra_op_num_threads = threads
    net = ort.InferenceSession(str(MODELS / "rvm_mobilenetv3_fp32.onnx"), o)
    last, memory, done = None, [], 0
    for path in sorted(out.glob("[0-9]*.jpg")):
        n, target = int(path.stem), out / f"a_{path.stem}.png"
        if target.is_file():
            last = None
            continue
        x = (cv2.imread(str(path))[..., ::-1].astype(np.float32) / 255).transpose(2, 0, 1)[None]

        def look(state: list) -> list:
            return net.run(None, {"src": x, **{f"r{i + 1}i": s for i, s in enumerate(state)}, "downsample_ratio": np.array([.35], np.float32)})
        if last != n - 1:
            memory = [np.zeros((1, 1, 1, 1), np.float32)] * 4
            for _ in range(4):
                memory = look(memory)[2:]
        got = look(memory)
        memory, last, done = got[2:], n, done + 1
        cv2.imwrite(str(target), (got[1][0, 0] * 255).round().astype(np.uint8), [cv2.IMWRITE_PNG_COMPRESSION, 3])
    return done


def photo(src: Path, out: Path) -> None:
    im = cv2.imread(str(src))
    if im is None:
        raise SystemExit(f"cannot read {src}")
    k = min(1, 2160 / max(im.shape[:2]))
    im = cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    net = ort.InferenceSession(str(MODELS / "birefnet_general_lite.onnx"))
    x = cv2.resize(im, (1024, 1024), interpolation=cv2.INTER_AREA)[..., ::-1].astype(np.float32) / 255
    x = ((x - [.485, .456, .406]) / [.229, .224, .225]).transpose(2, 0, 1)[None].astype(np.float32)
    a = net.run(None, {net.get_inputs()[0].name: x})[-1].squeeze()
    a = 1 / (1 + np.exp(-a)) if a.min() < -.01 or a.max() > 1.01 else a
    a = cv2.resize(a.astype(np.float32), (im.shape[1], im.shape[0]), interpolation=cv2.INTER_CUBIC)
    out.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(out), np.dstack([im, (np.clip((a - .05) / .9, 0, 1) * 255).round().astype(np.uint8)])):
        raise SystemExit(f"cannot write {out}")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("src", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("ranges", nargs="*", type=seconds)
    p.add_argument("--photo", action="store_true")
    p.add_argument("--no-person", action="store_true")
    p.add_argument("--threads", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    a = p.parse_args()
    if a.photo:
        photo(a.src, a.out)
        return 0
    if not a.ranges:
        p.error("give at least one range, for example 33.4-37.2")
    a.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=a.out) as tmp:
        lut = ""
        if is_hlg(a.src):
            natural_lut(Path(tmp) / "hlg.cube")
            lut = str(Path(tmp) / "hlg.cube").replace("\\", "/").replace(":", "\\:")
        same_look(a.src, a.out, Path(tmp) / "hlg.cube" if lut else None)
        for r in a.ranges:
            frames(a.src, a.out, *r, lut)
    print(f"{len(list(a.out.glob('[0-9]*.jpg')))} frames, {0 if a.no_person else people(a.out, a.threads)} new mattes in {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
