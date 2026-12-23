"""The parts of `reel transcribe` and `reel relisten` that do not need the recognizer itself."""
import csv
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from reel_media import reel

import reel_listen as rl  # noqa: E402  (reel_media puts tools/ on the path)


def spoken(text: str, start: float = 0.0, step: float = 0.2) -> list[list]:
    return [[c, round(start + n * step, 3)] for n, c in enumerate(text)]


class Listen(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_long_sound_is_cut_where_it_is_quiet(self):
        level = [-20.0] * 3000
        level[700:712] = [-70.0] * 12
        parts = rl.chunks(level, 3000 * rl.STEP)
        self.assertIn(parts[0][1] // rl.STEP, range(701, 712))
        self.assertEqual([a for a, _ in parts[1:]], [b for _, b in parts[:-1]])
        self.assertEqual(parts[-1][1], 3000 * rl.STEP)
        self.assertLessEqual(max(b - a for a, b in parts), rl.LONGEST * rl.RATE)

    def test_a_pause_or_a_mark_ends_a_caption_and_long_ones_are_split(self):
        words = spoken("今天天氣很好，") + spoken("我們去走走", 3.0) + spoken("一" * 30, 6.0)
        level = [-20.0] * 60 + [-70.0] * 90 + [-20.0] * 50 + [-70.0] * 100 + [-20.0] * 300 + [-70.0] * 50
        found = rl.rows(words, level)
        self.assertEqual([t for *_, t in found[:2]], ["今天天氣很好", "我們去走走"])
        self.assertAlmostEqual(found[0][1], 1.2, delta=0.1)  # the voice stops there, the next word comes at 3.0
        self.assertEqual("".join(t for *_, t in found[2:]), "一" * 30)
        self.assertTrue(all(len(t) <= reel.MAX_LINE_WIDTH for *_, t in found))
        self.assertTrue(all(a[1] <= b[0] for a, b in zip(found, found[1:])))

    def test_the_draft_can_be_read_back_and_is_not_overwritten(self):
        with mock.patch.object(rl, "listen", return_value=(spoken("你好, 世界"), [-20.0] * 100)), \
                mock.patch.object(rl, "ask", side_effect=lambda q: {"texts": q["texts"]}):
            rl.transcribe(Path("work/talk.mov"), self.tmp / "talk")
            with self.assertRaisesRegex(reel.ReelError, "corrected by hand"):
                rl.transcribe(Path("work/talk.mov"), self.tmp / "talk")
        import reel_timeline
        self.assertEqual({r["src"] for r in reel_timeline.read_captions(self.tmp / "talk.csv")}, {"talk"})
        with (self.tmp / "talk.csv").open(encoding="utf-8") as f:
            self.assertEqual(csv.DictReader(f).fieldnames, ["src", "in", "out", "text", "style"])

    def test_relisten_finds_wrong_and_missing_subtitles(self):
        srt = self.tmp / "a.srt"
        srt.write_text("1\n00:00:00,000 --> 00:00:02,000\n今天天氣很好\n\n2\n00:00:03,000 --> 00:00:04,000\n完全不對\n\n",
                       encoding="utf-8")
        heard = spoken("今天天氣很好") + spoken("我們去走", 3.0) + spoken("沒有字幕的話", 8.0)
        with mock.patch.object(rl, "listen", return_value=(heard, [])), \
                mock.patch.object(rl, "ask", side_effect=lambda q: {"texts": q["texts"]}):
            r = rl.relisten(Path("a.mp4"), srt)
        self.assertEqual([d["at"] for d in r["listen_to"]], [3.0])
        self.assertEqual(r["spoken_without_subtitle"], [{"at": 8.0, "heard": "沒有字幕的話"}])

    def test_relisten_without_subtitles_gives_what_was_heard(self):
        with mock.patch.object(rl, "listen", return_value=(spoken("你好"), [-20.0] * 50)), \
                mock.patch.object(rl, "ask", side_effect=lambda q: {"texts": q["texts"]}):
            self.assertEqual(rl.relisten(Path("a.mp4"), None)["heard"], [{"at": 0.0, "text": "你好"}])

    def test_says_how_to_install(self):
        with mock.patch.dict("os.environ", {"ASR_PYTHON": str(self.tmp / "none")}), \
                self.assertRaisesRegex(reel.ReelError, "setup.py"):
            rl.ask({"op": "convert"})


if __name__ == "__main__":
    unittest.main()
