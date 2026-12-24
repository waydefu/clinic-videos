#!/usr/bin/env python3
"""Install what the listening commands of `reel` need, on Linux, Mac or Windows: python3 tools/asr/setup.py [--dialect]

A Python environment of its own (about 200 MB), the SenseVoice model (a 163 MB download) and a small model that tells
voices apart (28 MB). With --dialect also FireRedASR2, which knows Taiwanese: an 841 MB download, 1.2 GB on disk.
Every download is checked by its SHA-256.
Places: ~/.local/share/asr-venv and ~/.local/share/asr-models/{sv,voice,dialect}; ASR_VENV and ASR_MODEL_DIR (the sv
folder; the others stand next to it) change them. Run it again at any time: what is already there is kept, except a
SenseVoice model other than the one named here, which is replaced.
"""
import hashlib
import os
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import venv
from pathlib import Path

PACKAGES = ["sherpa-onnx==2.0.4", "numpy", "opencc-python-reimplemented==0.1.7"]
RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
# folder: (address, SHA-256, {file in the folder: its name in the archive, None = the download is the file itself})
# Not the newer 2025-09-09 package: on Mandarin interviews it wrote no punctuation and got more characters wrong.
SV = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"
# model.int8.onnx inside SV: a machine that was set up with another model gets this one on the next run
SV_ONNX = "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51"
FIRE = "sherpa-onnx-fire-red-asr2-zh_en-int8-2026-02-26"
MODELS = {
    "sv": (f"{RELEASES}/asr-models/{SV}.tar.bz2", "7d1efa2138a65b0b488df37f8b89e3d91a60676e416f515b952358d83dfd347e",
           {f: f"{SV}/{f}" for f in ("model.int8.onnx", "tokens.txt")}),
    "voice": (f"{RELEASES}/speaker-recongition-models/3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx",
              "e6af4d4c444f3dab01d991bb9b7d5af98eb979e329f6c8880a19d5553561ed25", {"campplus.onnx": None}),
    "dialect": (f"{RELEASES}/asr-models/{FIRE}.tar.bz2", "43015b3f1643a5688b4821e8ed323473d38b798c4ec291471fe00df1bcfc4f1c",
                {f: f"{FIRE}/{f}" for f in ("encoder.int8.onnx", "decoder.int8.onnx", "tokens.txt")}),
}


def same(path: Path, sha256: str) -> bool:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(1 << 20):
            digest.update(block)
    return digest.hexdigest() == sha256


def fetch(folder: Path, url: str, sha256: str, files: dict, model: str = "") -> bool:
    """Download what `folder` lacks; with `model`, also when its model.int8.onnx is not the file of that SHA-256."""
    if all((folder / f).is_file() for f in files):
        if not model or same(folder / "model.int8.onnx", model):
            return True
        print(f"{folder} holds another model: replacing it")
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        got, digest = Path(tmp) / "download", hashlib.sha256()
        print(f"downloading {url}")
        with urllib.request.urlopen(url, timeout=60) as web, got.open("wb") as f:
            while block := web.read(1 << 20):
                digest.update(block)
                f.write(block)
        if digest.hexdigest() != sha256:
            print("the download is not the file this tool was tested with (SHA-256 differs); not installed", file=sys.stderr)
            return False
        if list(files.values()) == [None]:
            got.replace(folder / next(iter(files)))
            return True
        with tarfile.open(got) as t:
            for name, inside in files.items():  # only these, written by us: nothing in the archive decides a path
                part = Path(tmp) / name
                with t.extractfile(inside) as a, part.open("wb") as b:
                    while block := a.read(1 << 20):
                        b.write(block)
                part.replace(folder / name)
    return True


def main(argv: list[str]) -> int:
    if set(argv) - {"--dialect"}:
        print(__doc__, file=sys.stderr)
        return 2
    home = Path.home() / ".local" / "share"
    env = Path(os.environ.get("ASR_VENV") or home / "asr-venv")
    main_model = Path(os.environ.get("ASR_MODEL_DIR") or home / "asr-models" / "sv")
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.is_file():
        print(f"making {env}")
        venv.create(env, with_pip=True)
    subprocess.run([str(python), "-m", "pip", "install", "--quiet", "--only-binary=:all:", *PACKAGES[:2]], check=True)
    subprocess.run([str(python), "-m", "pip", "install", "--quiet", PACKAGES[2]], check=True)
    for kind, (url, sha256, files) in MODELS.items():
        folder = main_model if kind == "sv" else main_model.parent / kind
        if kind == "dialect" and "--dialect" not in argv and not folder.is_dir():
            continue
        if not fetch(folder, url, sha256, files, SV_ONNX if kind == "sv" else ""):
            return 1
        print(f"ready: {folder}")
    print(f"ready: {python}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
