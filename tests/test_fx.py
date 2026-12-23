"""The effects library. Needs the packages of tools/fx/setup.py; without them (as on CI) only the setup script is tested."""
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

FX = Path(__file__).resolve().parents[1] / "tools" / "fx"
sys.path.insert(0, str(FX))
READY = all(importlib.util.find_spec(m) for m in ("cv2", "numpy", "PIL"))


def scene(t, f):
    """Used by other processes, so it stands at the top of the file."""
    import fxkit as fx
    c = fx.flat("#204060")
    if f >= 20:
        fx.SHOWN.add("hello")
    return fx.put(c, fx.rounded(200, 100, 20, "#FFFFFF"), 100 + 10 * f, 500)


class Setup(unittest.TestCase):
    def test_unknown_words_are_refused_before_anything_is_installed(self):
        p = subprocess.run([sys.executable, str(FX / "setup.py"), "--phtos"], capture_output=True, text=True)
        self.assertEqual(2, p.returncode)
        self.assertIn("setup.py", p.stderr)


@unittest.skipUnless(READY, "needs the packages of tools/fx/setup.py")
class Kit(unittest.TestCase):
    def test_a_hole_is_filled_with_the_colours_around_it(self):
        import fxkit as fx
        import numpy as np
        img = np.full((200, 200, 3), .5, np.float32)
        known = np.ones((200, 200), np.float32)
        img[80:120, 80:120] = 1
        known[80:120, 80:120] = 0
        self.assertLess(abs(fx.fill(img, known) - .5).max(), .02)

    def test_a_layer_lands_where_the_camera_says(self):
        import fxkit as fx
        import numpy as np
        cam, c = fx.Camera(x=30, z=100, yaw=5), np.zeros((fx.H, fx.W, 3), np.float32)
        cam.layer(c, fx.rounded(60, 60, 5, "#FFFFFF"), x=120, y=-200, z=300)
        x, y, _ = cam.project((120, -200, 300))
        ys, xs = np.where(c[..., 0] > .5)
        self.assertLess(abs(xs.mean() - x) + abs(ys.mean() - y), 3)

    def test_a_film_is_a_working_file_and_its_text_is_known(self):
        import fxkit as fx
        sys.path.insert(0, str(FX.parent))
        import reel
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "film.mov"
            fx.render(scene, 0, 40, out, jobs=2, wait=((25, 30),))
            self.assertFalse(out.exists())
            fx.render(scene, 0, 40, out, jobs=2)
            info = reel.probe(out)
            self.assertEqual([], info["needs_normalize"])
            self.assertTrue(info["made_by_normalize"])
            self.assertAlmostEqual(40 / 30, info["video"]["duration"], places=2)
            before = out.read_bytes()
            self.assertEqual(1, fx.redo(out, [(.9, 1.0)]))
            self.assertEqual(["000000.mp4"], sorted(p.name for p in (Path(tmp) / "film.parts").iterdir()))
            fx.render(scene, 0, 40, out, jobs=2)
            self.assertEqual(before, out.read_bytes())
            fx.written(scene, 40, Path(tmp) / "shown.json", jobs=2)
            self.assertEqual([{"text": "hello", "start": .667, "end": 1.333}], json.loads((Path(tmp) / "shown.json").read_text()))


if __name__ == "__main__":
    unittest.main()
