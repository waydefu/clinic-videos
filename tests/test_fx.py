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


def blink(t, f):
    """A text of three frames that falls between two looks, and one that stays."""
    import fxkit as fx
    fx.SHOWN.update({"blink"} if 21 <= f < 24 else {"stays"} if f >= 33 else ())
    return fx.flat("#204060")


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

    @unittest.skipUnless(importlib.util.find_spec("onnxruntime"), "needs onnxruntime")
    def test_frames_of_two_looks_do_not_land_in_one_folder(self):
        import prepare
        with tempfile.TemporaryDirectory() as d:
            src, out, lut = Path(d, "a.mov"), Path(d, "out"), Path(d, "x.cube")
            src.write_bytes(b"footage")
            lut.write_text("one")
            out.mkdir()
            prepare.same_look(src, out, lut)
            prepare.same_look(src, out, lut)  # more ranges of the same footage
            lut.write_text("two")
            with self.assertRaisesRegex(SystemExit, "new folder"):
                prepare.same_look(src, out, lut)

    def test_the_shadow_of_a_sticker_fades_out_before_its_edge(self):
        import fxkit as fx
        import numpy as np
        for line, drop in ((12, 14), (6, 30), (22, 8)):
            a = fx.sticker(np.ones((60, 90, 4), np.float32), line=line, drop=drop)[..., 3]
            self.assertLess(max(a[0].max(), a[-1].max(), a[:, 0].max(), a[:, -1].max()), .004, (line, drop))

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
            self.assertEqual(["000000.json", "000000.mp4"], sorted(p.name for p in (Path(tmp) / "film.parts").iterdir()))
            fx.render(scene, 0, 40, out, jobs=2)
            self.assertEqual(before, out.read_bytes())
            fx.written(scene, 40, Path(tmp) / "shown.json", jobs=2)
            self.assertEqual([{"text": "hello", "start": .667, "end": 1.333}], json.loads((Path(tmp) / "shown.json").read_text()))

    def test_a_text_of_a_few_frames_is_found_without_drawing_again(self):
        import fxkit as fx
        want = [{"text": "blink", "start": .7, "end": .8}, {"text": "stays", "start": 1.1, "end": 1.333}]
        with tempfile.TemporaryDirectory() as tmp:
            film, told = Path(tmp) / "film.mov", Path(tmp) / "shown.json"
            fx.render(blink, 0, 40, film, jobs=2)
            self.assertEqual(want, fx.written(None, 40, told, film=film))
            fx.redo(film, [(1.0, 1.1)])
            fx.render(blink, 0, 40, film, jobs=2)
            self.assertEqual(want, fx.written(None, 40, told, film=film))
            with self.assertRaisesRegex(ValueError, "40 frames"):
                fx.written(None, 50, told, film=film)


if __name__ == "__main__":
    unittest.main()
