#!/usr/bin/env python3
"""Install what the picture effects need, on Linux, Mac or Windows: python3 tools/fx/setup.py [--photos] [--3d]

A Python environment of its own (about 500 MB) and the model that finds the person in every frame (15 MB).
--photos: also the model for single photos, with finer hair (224 MB). --3d: also Blender as a Python package (about 1 GB).
The person models are run as separate files: RobustVideoMatting is GPL-3.0, BiRefNet is MIT. They are not part of this repository.
Places: ~/.local/share/fx-venv and ~/.local/share/fx-models; FX_VENV and FX_MODEL_DIR change them. Run it again at any time.
"""
import hashlib
import os
import subprocess
import sys
import urllib.request
import venv
from pathlib import Path

PACKAGES = ["numpy", "opencv-python-headless", "onnxruntime", "pillow", "scipy", "scikit-image"]
MODELS = {
    "rvm_mobilenetv3_fp32.onnx": ("https://github.com/PeterL1n/RobustVideoMatting/releases/download/v1.0.0/rvm_mobilenetv3_fp32.onnx",
                                  "88d4531297118f595bf2fd60f6f566aec2e559393802d1f436c380f0cbbd2828"),
    "birefnet_general_lite.onnx": ("https://github.com/danielgatis/rembg/releases/download/v0.0.0/BiRefNet-general-bb_swin_v1_tiny-epoch_232.onnx",
                                   "5600024376f572a557870a5eb0afb1e5961636bef4e1e22132025467d0f03333"),
}


def fetch(path: Path, url: str, sha256: str) -> bool:
    if path.is_file():
        return True
    path.parent.mkdir(parents=True, exist_ok=True)
    part, digest = path.with_suffix(".part"), hashlib.sha256()
    print(f"downloading {url}")
    with urllib.request.urlopen(url, timeout=60) as web, part.open("wb") as f:
        while block := web.read(1 << 20):
            digest.update(block)
            f.write(block)
    if digest.hexdigest() != sha256:
        part.unlink()
        print("the download is not the file this tool was tested with (SHA-256 differs); not installed", file=sys.stderr)
        return False
    part.replace(path)
    return True


def main(argv: list[str]) -> int:
    if set(argv) - {"--photos", "--3d"}:
        print(__doc__, file=sys.stderr)
        return 2
    home = Path.home() / ".local" / "share"
    env = Path(os.environ.get("FX_VENV") or home / "fx-venv")
    models = Path(os.environ.get("FX_MODEL_DIR") or home / "fx-models")
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.is_file():
        print(f"making {env}")
        venv.create(env, with_pip=True)
    wanted = PACKAGES + (["bpy"] if "--3d" in argv else [])
    subprocess.run([str(python), "-m", "pip", "install", "--quiet", "--only-binary=:all:", *wanted], check=True)
    for name, (url, sha256) in MODELS.items():
        if name.startswith("birefnet") and "--photos" not in argv:
            continue
        if not fetch(models / name, url, sha256):
            return 1
    print(f"ready: {python}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
