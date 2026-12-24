"""The parts of `reel transcribe`, `reel pieces` and `reel relisten` that do not need the recognizer itself."""
import contextlib
import csv
import subprocess
import sys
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

    def test_the_command_stops_when_the_name_is_taken(self):
        old = self.tmp / "taken.csv"
        old.write_text("corrected", encoding="utf-8")
        p = subprocess.run([sys.executable, reel.__file__, "transcribe", "talk.mov", "-o", str(self.tmp / "taken")],
                           capture_output=True, text=True)
        self.assertEqual((2, ""), (p.returncode, p.stdout))
        self.assertIn("nothing was transcribed", p.stderr)
        self.assertEqual("corrected", old.read_text(encoding="utf-8"))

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

    def table(self, *rows: str) -> Path:
        path = self.tmp / "talk.csv"
        path.write_text("\n".join(["src,in,out,text,style", *rows]) + "\n", encoding="utf-8")
        return path

    def hear(self, answer):
        """Stand in for the recognizer; the sound file is 100 s of silence."""
        raw = self.tmp / "a.f32"
        raw.write_bytes(bytes(100 * rl.RATE * 4))
        self.enterContext(mock.patch.object(rl, "sound_file", return_value=contextlib.nullcontext(raw)))
        return self.enterContext(mock.patch.object(rl, "ask", side_effect=answer))

    KNOWN = {"say": [(10.0, 14.0), (20.0, 24.0)], "ask": [(30.0, 34.0), (40.0, 44.0)]}

    def test_voices_marks_who_speaks_and_leaves_doubtful_lines_alone(self):
        table = self.table("a,1,3,他說的,say", "a,4,6,訪問者說的,say", "a,7,9,兩個人一起,say", "a,50,52,標題,title")
        him, her, both = [1.0, 0.1], [0.1, 1.0], [0.7, 0.7]
        self.hear(lambda q: {"prints": [him, him, her, her, him, her, both, her]})
        r = rl.voices(Path("a.mov"), table, self.KNOWN, write=True)
        self.assertEqual([x["who"] for x in r["lines"]], ["say", "ask", "unsure", "ask"])
        self.assertEqual((r["changed"], r["bad_samples"]), (1, []))
        with table.open(encoding="utf-8") as f:
            self.assertEqual([x["style"] for x in csv.DictReader(f)], ["say", "ask", "say", "title"])

    def test_voices_refuses_samples_that_hold_the_other_voice(self):
        table = self.table("a,1,3,他說的,ask")
        before = table.read_bytes()
        him, her = [1.0, 0.1], [0.1, 1.0]
        self.hear(lambda q: {"prints": [him, him, her, him, him]})
        r = rl.voices(Path("a.mov"), table, self.KNOWN, write=True)
        self.assertIn(40.0, [b["in"] for b in r["bad_samples"]])
        self.assertEqual(table.read_bytes(), before)
        with self.assertRaisesRegex(reel.ReelError, "at least two"):
            rl.voices(Path("a.mov"), table, {"say": [(1.0, 5.0)], "ask": self.KNOWN["ask"]})
        with self.assertRaisesRegex(reel.ReelError, "outside the sound"):
            rl.voices(Path("a.mov"), table, {**self.KNOWN, "ask": [(30.0, 34.0), (200.0, 204.0)]})

    def test_second_ear_lists_the_lines_the_two_models_hear_differently(self):
        table = self.table("a,1,3,今天天氣很好,say", "a,3,5,香蕉蘋果電話,say", "a,40,42,我們去走走,say")
        ask = self.hear(lambda q: {"chunks": [{"text": "今天天氣很好下午一起去散步"}, {"text": "我們去走走"}]}
                        if q["op"] == "hear" else {"texts": q["texts"]})
        r = rl.second_ear(Path("a.mov"), table)
        self.assertEqual([(c["in"], c["out"], [x["text"] for x in c["lines"]]) for c in r["check"]], [(1, 5, ["香蕉蘋果電話"])])
        self.assertIn("下午一起", r["check"][0]["second_ear"])
        self.assertEqual(ask.call_args_list[0].args[0]["model"], "dialect")
        self.assertEqual(len(ask.call_args_list[0].args[0]["chunks"]), 2)  # neighbours are heard together

    def edit(self, *clips):
        """Stand in for a checked edit file: (id, first frame, last frame, joined, has sound)."""
        src = {"name": "a", "path": Path("a.mov")}
        items = [{"id": n, "src": src, "first": a, "last": b, "speed": 1.0, "start": a, "joined": j,
                  "audio": {"lead": 0.0, "tail": 0.1} if on else None} for n, a, b, j, on in clips]
        return mock.Mock(items=items, path=Path("timeline.v01.json"))

    def test_pieces_are_heard_alone_and_a_leftover_at_a_cut_is_named(self):
        table = self.table("a,0,2,（那天）我錄下來了,say", "a,4,6,訪問者：為什麼,ask", "a,8,10,很好,say")
        first = {"sv": ["喔我錄下來了", "為什麼", "很"], "dialect": ["哦我錄下來了", "為什麼呢", "很"]}
        ask = self.hear(lambda q: {"chunks": [{"text": x} for x in first[q["model"]]]} if q["op"] == "hear" else {"texts": q["texts"]})
        edit = self.edit(("one", 0, 30, False, True), ("one_b", 30, 60, True, True), ("quiet", 60, 90, True, False),
                         ("two", 120, 180, False, True), ("three", 240, 300, False, True))
        r = rl.pieces(edit, table)
        self.assertEqual([(p["id"], p["in"], p["out"]) for p in r["pieces"]], [("one", 0, 2.1), ("two", 4, 6.1), ("three", 8, 10.1)])
        # an extra word that only one of the models hears is not named
        self.assertEqual([p["check"] for p in r["pieces"]], [["extra sound at the beginning"], [], ["missing words at the end"]])
        self.assertEqual(ask.call_args_list[0].args[0]["chunks"][1], [4 * rl.RATE, round(6.1 * rl.RATE)])
        self.assertNotIn("check", rl.pieces(edit)["pieces"][0])  # without captions a person compares
        with self.assertRaisesRegex(reel.ReelError, "no clip has sound"):
            rl.pieces(self.edit(("quiet", 0, 30, False, False)))

    def test_says_how_to_install(self):
        with mock.patch.dict("os.environ", {"ASR_PYTHON": str(self.tmp / "none")}), \
                self.assertRaisesRegex(reel.ReelError, "setup.py"):
            rl.ask({"op": "convert"})


if __name__ == "__main__":
    unittest.main()
