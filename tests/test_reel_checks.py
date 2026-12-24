"""Tests for tools/reel_checks.py: made-up numbers and text, no ffmpeg needed."""
import math
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import reel_checks as rc  # noqa: E402


def flat(grey, frames=1):
    return [bytes([grey]) * rc.CELLS] * frames


def moving(seed, frames):
    """A soft pattern that drifts a little every frame, like a person who moves while talking."""
    r = random.Random(seed)
    fx, fy, px, speed = r.uniform(0.3, 0.7), r.uniform(0.2, 0.5), r.uniform(0, 6), r.uniform(0.04, 0.08)
    return [bytes(int(120 + 70 * math.sin(fx * x + px + speed * k) * math.cos(fy * y - 0.7 * speed * k))
                  for y in range(rc.TH) for x in range(rc.TW)) for k in range(frames)]


def cue(start, end, *lines, index="1"):
    return {"index": index, "start": start, "end": end, "lines": list(lines)}


class Sound(unittest.TestCase):
    TALK, ROOM = -20.0, -55.0

    def test_mean_is_an_energy_mean(self):
        self.assertAlmostEqual(rc.mean_db([-20, -20]), -20)
        self.assertAlmostEqual(rc.mean_db([-20, -120]), -23.01, places=2)
        self.assertEqual(rc.mean_db([]), rc.SILENT_DB)

    def test_pauses_do_not_lower_the_speech_level(self):
        self.assertAlmostEqual(rc.speech_level([self.TALK] * 60 + [self.ROOM] * 40), self.TALK)

    def test_quiet_spans(self):
        levels = [self.TALK] * 100 + [self.ROOM] * 50 + [self.TALK] * 50
        self.assertEqual(rc.quiet_spans(levels, -40, 1.0), [(2.0, 3.0)])  # the full second, not 40 ms less
        self.assertEqual(rc.quiet_spans(levels, -40, 1.1), [])
        self.assertEqual(len(rc.quiet_spans([self.ROOM] * 50, -40, 0.6)), 1)  # until the very end

    def test_holes_in_the_sound(self):
        def talk(*holes):
            levels = [self.TALK] * 500
            for a, b, db in holes:
                levels[round(a * 50):round(b * 50)] = [db] * round((b - a) * 50)
            return levels
        for hole, cuts, found in (((4, 4.9, -50.0), [5], 1), ((4, 4.9, -50.0), [4.5], 1), ((4, 4.9, -50.0), [3.7], 1),
                                  ((4, 4.9, -50.0), [3.6, 5.3], 0), ((4, 4.9, -50.0), [], 0), ((4, 4.9, -44.0), [4.9], 0),
                                  ((4, 4.18, -50.0), [4], 0), ((4, 4.4, -61.0), [], 1), ((4, 4.38, -61.0), [], 0),
                                  ((4, 4.9, -61.0), [4], 1)):  # not twice
            with self.subTest(hole=hole, cuts=cuts):
                self.assertEqual(rc.sound_holes(talk(hole), cuts), [hole[:2]] * found)
        self.assertEqual(rc.sound_holes(talk((6, 7, -90.0), (1, 1.5, -50.0)), [1.0]), [(1.0, 1.5), (6.0, 7.0)])

    def test_level_of_every_step(self):
        self.assertEqual([round(x) for x in rc.step_levels([1.0, -1.0] * 5 + [0.1] * 10 + [0.0] * 5, 10)], [0, -20, -120])

    def test_cut_in_a_pause_and_cut_in_a_syllable(self):
        levels = [self.TALK] * 100 + [self.ROOM] * 20 + [self.TALK] * 100
        self.assertEqual(rc.cuts_on_sound(levels, [2.2], self.TALK), [])
        self.assertEqual(rc.cuts_on_sound(levels, [1.0, 2.2], self.TALK), [1.0])

    def test_lost_channels(self):
        talk, dead, n = [self.TALK] * 500, [self.TALK] * 250 + [rc.SILENT_DB] * 250, 500
        self.assertEqual(rc.lost_channels(talk, talk, talk, self.TALK), ([], []))
        (one,), gone = rc.lost_channels(talk, dead, talk, self.TALK)
        self.assertEqual((one[1], gone), (n / rc.LEVELS_PER_SEC, []))
        self.assertAlmostEqual(one[0], 5, delta=1)
        for start in range(100, 151, 7):  # exactly 2 s, wherever it begins
            short = talk[:start] + [rc.SILENT_DB] * 100 + talk[start + 100:]
            self.assertEqual(len(rc.lost_channels(talk, short, talk, self.TALK)[0]), 1, start)
        one, (gone,) = rc.lost_channels(talk, talk, dead, self.TALK)
        self.assertEqual((one, gone[1]), ([], n / rc.LEVELS_PER_SEC))


class Picture(unittest.TestCase):
    def test_flash_frame_between_two_shots(self):
        film = moving(1, 40) + flat(255, 1) + moving(2, 40)
        self.assertEqual(rc.flash_frames(rc.steps(film)), [(40, 1)])

    def test_a_plain_cut_and_a_montage_are_no_flash(self):
        self.assertEqual(rc.flash_frames(rc.steps(moving(1, 40) + moving(2, 40))), [])
        montage = [f for seed in range(12) for f in moving(seed, 4)]
        self.assertEqual(rc.flash_frames(rc.steps(montage)), [])

    def test_stray_frame_at_either_end(self):
        a, b = moving(1, 40), moving(2, 40)
        self.assertEqual(rc.flash_frames(rc.steps(a[:1] + b)), [(0, 1)])
        self.assertEqual(rc.flash_frames(rc.steps(a + b[:2])), [(40, 2)])

    def test_dips_and_wipes_are_no_flash(self):
        a, b = moving(1, 40), moving(2, 40)
        half = [bytes((x + y) // 2 for x, y in zip(a[-1], b[0]))]
        self.assertEqual(rc.flash_frames(rc.steps(a + half + b), a + half + b), [])
        flash = a + flat(255) + b
        self.assertEqual(rc.flash_frames(rc.steps(flash), flash), [(40, 1)])

    def test_strobing_counts_four_flashes_in_a_second(self):
        dark, light = flat(20, 1)[0], flat(235, 1)[0]
        three = [dark] * 30 + ([light] * 4 + [dark] * 6) * 3 + [dark] * 30
        self.assertEqual(rc.strobing(three), [])
        five = [dark] * 30 + ([light] * 3 + [dark] * 3) * 5 + [dark] * 30
        (start, end), = rc.strobing(five)  # one stretch, not one line per frame
        self.assertLess(start, 1.05)
        self.assertGreater(end, 1.8)
        self.assertLessEqual(end, len(five) / rc.FPS)

    def test_a_small_blinking_corner_is_no_flash(self):
        dark = bytearray(flat(20)[0])
        lit = bytearray(dark)
        for y in range(4):
            lit[y * rc.TW:y * rc.TW + 4] = b"\xeb" * 4
        self.assertEqual(rc.strobing([bytes(lit if k // 3 % 2 else dark) for k in range(90)]), [])

    def test_repeated_pictures(self):
        a, b = moving(1, 60), moving(2, 60)
        (first, again, length), = rc.repeated_pictures(a + b + a)
        self.assertEqual(again - first, 120)
        self.assertGreaterEqual(length, 45)
        self.assertEqual(rc.repeated_pictures(a + b + moving(3, 60)), [])

    def test_somebody_sitting_still_is_no_repeat(self):
        r = random.Random(5)
        still = moving(4, 1)[0]
        film = [bytes(min(255, g + r.randrange(2)) for g in still) for _ in range(180)]
        self.assertEqual(rc.repeated_pictures(film), [])


class EditList(unittest.TestCase):
    def test_reused_footage(self):
        rows = [{"source": "a.mov", "in": 1.0, "frames": 60}, {"source": "a.mov", "in": 3.0, "frames": 30},
                {"source": "a.mov", "in": 2.5, "frames": 30}, {"source": "b.mov", "in": 1.0, "frames": 60}]
        self.assertEqual(rc.reused_footage(rows), [(1, 3, 15), (2, 3, 15)])


class Subtitles(unittest.TestCase):
    def test_width(self):
        for text, width in (("ab全形", 3), ("一二，三", 4), ("等等…", 3), ("é", 0.5), ("e\u0301", 0.5),
                            ("👩\u200d⚕\ufe0f", 1), ("👍🏽", 1), ("“好”", 2)):
            with self.subTest(text=text):
                self.assertEqual(rc.text_width(text), width)

    def test_reading_length_ignores_punctuation(self):
        self.assertEqual(rc.reading_length(["吸氣，慢慢來！", "約 10 秒"]), 5 + 1 + 1 + 1)

    def test_layout(self):
        self.assertEqual(rc.cue_layout(cue(0, 1, "一" * 14), 14), [])
        self.assertIn("max 14", rc.cue_layout(cue(0, 1, "一" * 15), 14)[0])
        self.assertIn("max 2", rc.cue_layout(cue(0, 1, "一", "二", "三"), 14)[0])
        self.assertEqual(rc.cue_layout(cue(0, 1, "  "), 14), ["no text"])

    def test_style(self):
        for good in ("慢慢吸氣，再吐氣", "可以嗎？", "差不多 1.5 公尺", "3:1 的比例", "先等等…", "10:30 開始", "約 1,000 人",
                     "Dr. Lin 說", "Q: 為什麼", 'He said "yes", OK', "用 CPAP 100%, OK", "先吸氣（慢）", "用 .NET"):
            with self.subTest(text=good):
                self.assertEqual(rc.cue_style(cue(0, 1, good)), [])
        for bad, word in (("這樣就好。", "full stop"), ("先吸氣，", "comma"), ("吸氣,吐氣", "half-width"),
                          ("等等...", "ellipsis"), ("１０次", "full-width digit"), ("真的嗎？！", "doubled"), ("這樣就好.", "full stop"),
                          ("體重 80,", "comma"), ("你用過 CPAP?", "half-width"), ("100%, 然後", "half-width"),
                          ("(笑)好", "bracket"), ("(OSA)患者要注意", "bracket"), ("OSA (apnea) 患者", "bracket")):
            with self.subTest(text=bad):
                self.assertIn(word, " ".join(rc.cue_style(cue(0, 1, bad))))

    def test_timing(self):
        def result(*cues, cuts=()):
            return tuple(" ".join(x) for x in rc.cue_timing(list(cues), list(cuts)))
        self.assertEqual(result(cue(0, 1, "一" * 9)), ("", ""))
        self.assertIn("10.0 characters", result(cue(0, 1, "一" * 10))[1])
        self.assertIn("12.0 characters", result(cue(0, 1, "一" * 12))[0])
        self.assertIn("0.50s", result(cue(0, 0.5, "一"))[1])
        self.assertIn("at most 7s", result(cue(0, 8, "一"))[1])
        two = 2 / rc.FPS
        self.assertEqual(result(cue(0, 2 - two, "一"), cue(2, 3, "二"), cuts=[2]), ("", ""))
        self.assertIn("0 frames after", result(cue(0, 2, "一"), cue(2, 3, "二"))[1])
        self.assertIn("starts 3 frames after the cut", result(cue(2.1, 3, "一"), cuts=[2])[1])


if __name__ == "__main__":
    unittest.main()
