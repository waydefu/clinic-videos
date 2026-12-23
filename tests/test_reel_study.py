"""reel study: the cuts, the small changes, the banners and the sheets of a film made here."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from reel_media import ffmpeg, make, reel

import reel_listen  # noqa: E402  (reel_media puts tools/ on the path)
import reel_study  # noqa: E402

# Two shots of moving stripes with one cut at 3.0, a caption-like box from 4.5 on, and still banners of 32 and 64 of 320 px.
FILM = ("color=0x202020:s=180x320:r=30:d={seconds},geq=lum='if(lt(T,3),90+60*sin((X+N*2)/11),170+40*sin((Y+N*2)/7))'"
        ":cb='if(lt(T,3),90,160)':cr=128,drawbox=y=140:w=180:h=50:c=black:t=fill:enable='gte(t,4.5)',"
        "drawbox=y=0:h=32:c=0x90c0a0:t=fill,drawbox=y=256:h=64:c=0x90c0a0:t=fill")


class Study(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.film = make(cls.dir / "film.mp4", FILM, "sine=f=300:d={seconds}")

    def setUp(self):
        p = mock.patch.object(reel_listen, "listen", side_effect=reel.ReelError("not installed"))
        p.start()
        self.addCleanup(p.stop)

    def test_measures_the_film_and_lays_out_all_of_it(self):
        r = reel_study.study(self.film, self.dir / "out", every=0.1)
        self.assertEqual(r["cuts"], [3.0])
        self.assertEqual(r["small_changes"], [4.5])
        self.assertEqual(r["longest_without_change"], {"seconds": 3.0, "from": 0.0})
        self.assertAlmostEqual(r["banner_px_of_1920"][0], 192, delta=20)
        self.assertAlmostEqual(r["banner_px_of_1920"][1], 384, delta=20)
        self.assertEqual([(s["file"], s["from"]) for s in r["sheets"]], [("sheet_01.jpg", 0.0), ("sheet_02.jpg", 4.0)])
        self.assertTrue(all((self.dir / "out" / s["file"]).is_file() for s in r["sheets"]))
        self.assertIn("not installed", r["warnings"][0])
        self.assertEqual(json.loads((self.dir / "out" / "study.json").read_text(encoding="utf-8")), r)

    def test_says_how_far_the_end_is_from_the_beginning(self):
        same = self.dir / "same.mp4"
        ffmpeg("-f", "lavfi", "-i", "color=gray:s=180x320:r=30:d=2", "-pix_fmt", "yuv420p", same)
        self.assertLess(reel_study.study(same, self.dir / "same")["last_frame_to_first"], 1)
        self.assertGreater(reel_study.study(self.film, self.dir / "film")["last_frame_to_first"], 15)

    def test_a_film_without_sound_and_wrong_input(self):
        silent = make(self.dir / "silent.mp4", FILM, None, seconds=2)
        self.assertEqual(reel_study.study(silent, self.dir / "silent")["sound"], {})
        with self.assertRaisesRegex(reel.ReelError, "--every"):
            reel_study.study(self.film, self.dir / "x", every=0)


if __name__ == "__main__":
    unittest.main()
