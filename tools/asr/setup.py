#!/usr/bin/env python3
"""Install what `reel transcribe` needs, on Linux, Mac or Windows: python3 tools/asr/setup.py

A Python environment of its own (about 200 MB) and the SenseVoice model (a 158 MB download, checked by its SHA-256).
Places: ~/.local/share/asr-venv and ~/.local/share/asr-models/sv; ASR_VENV and ASR_MODEL_DIR change them.
Run it again at any time: what is already there is kept.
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
MODEL = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09"
URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{MODEL}.tar.bz2"
SHA256 = "7305f7905bfcf77fa0b39388a313f3da35c68d971661a65475b56fb2162c8e63"
FILES = ("model.int8.onnx", "tokens.txt")


def main() -> int:
    home = Path.home() / ".local" / "share"
    env = Path(os.environ.get("ASR_VENV") or home / "asr-venv")
    model = Path(os.environ.get("ASR_MODEL_DIR") or home / "asr-models" / "sv")
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.is_file():
        print(f"making {env}")
        venv.create(env, with_pip=True)
    subprocess.run([str(python), "-m", "pip", "install", "--quiet", "--only-binary=:all:", *PACKAGES[:2]], check=True)
    subprocess.run([str(python), "-m", "pip", "install", "--quiet", PACKAGES[2]], check=True)
    if not all((model / f).is_file() for f in FILES):
        model.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=model) as tmp:
            packed, digest = Path(tmp) / "model.tar.bz2", hashlib.sha256()
            print(f"downloading {URL}")
            with urllib.request.urlopen(URL, timeout=60) as web, packed.open("wb") as f:
                while block := web.read(1 << 20):
                    digest.update(block)
                    f.write(block)
            if digest.hexdigest() != SHA256:
                print("the download is not the file this tool was tested with (SHA-256 differs); nothing installed",
                      file=sys.stderr)
                return 1
            with tarfile.open(packed) as t:
                for name in FILES:  # only these two, written by us: nothing in the archive decides a path
                    part = Path(tmp) / name
                    with t.extractfile(f"{MODEL}/{name}") as a, part.open("wb") as b:
                        while block := a.read(1 << 20):
                            b.write(block)
                    part.replace(model / name)
    print(f"ready: {python}\n       {model}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
