#!/usr/bin/env python3
"""Install what the listening commands of `reel` need, on Linux, Mac or Windows: python3 tools/asr/setup.py [--dialect]

A Python environment of its own (about 200 MB), the SenseVoice model (a 158 MB download) and a small model that tells
voices apart (28 MB). With --dialect also FireRedASR2, which knows Taiwanese: an 841 MB download, 1.2 GB on disk.
Every download is checked by its SHA-256.
Places: ~/.local/share/asr-venv and ~/.local/share/asr-models/{sv,voice,dialect}; ASR_VENV and ASR_MODEL_DIR (the sv
folder; the others stand next to it) change them. Run it again at any time: what is already there is kept.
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
SV = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09"
FIRE = "sherpa-onnx-fire-red-asr2-zh_en-int8-2026-02-26"
MODELS = {
    "sv": (f"{RELEASES}/asr-models/{SV}.tar.bz2", "7305f7905bfcf77fa0b39388a313f3da35c68d971661a65475b56fb2162c8e63",
           {f: f"{SV}/{f}" for f in ("model.int8.onnx", "tokens.txt")}),
    "voice": (f"{RELEASES}/speaker-recongition-models/3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx",
              "e6af4d4c444f3dab01d991bb9b7d5af98eb979e329f6c8880a19d5553561ed25", {"campplus.onnx": None}),
    "dialect": (f"{RELEASES}/asr-models/{FIRE}.tar.bz2", "43015b3f1643a5688b4821e8ed323473d38b798c4ec291471fe00df1bcfc4f1c",
                {f: f"{FIRE}/{f}" for f in ("encoder.int8.onnx", "decoder.int8.onnx", "tokens.txt")}),
}


def fetch(folder: Path, url: str, sha256: str, files: dict) -> bool:
    if all((folder / f).is_file() for f in files):
        return True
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
        if not fetch(folder, url, sha256, files):
            return 1
        print(f"ready: {folder}")
    print(f"ready: {python}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
