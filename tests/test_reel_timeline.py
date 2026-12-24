"""Does `reel render` make the film the edit file asks for? Measured on the finished film."""
import array
import json
import math
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from reel_media import BEEPS, FLASHES, NUMBERS, SMALL, beep_minus_flash, detail, ffmpeg, frame_numbers, make, reel, results

import reel_timeline as rt  # noqa: E402  (reel_media puts tools/ on the path)

FONT = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
TONE = "sine=f=440:r=48000:d={seconds}"


def picture(film: Path, frame: int) -> bytes:
    return ffmpeg("-i", film, "-vf", f"select=eq(n\\,{frame})", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-")


def changed(a: bytes, b: bytes) -> int:
    return sum(abs(x - y) > 60 for x, y in zip(a, b))


@unittest.skipUnless(shutil.which("ffmpeg") and FONT.is_file(), "ffmpeg or the DejaVu font is not installed")
class RenderCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="reel-test-"))
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        shutil.copyfile(FONT, cls.tmp / "font.ttf")
        for name, image, sound in (("num", NUMBERS, TONE), ("beep", FLASHES, BEEPS)):
            raw = make(cls.tmp / f"{name}_raw.mov", image, sound, "-crf", "10", "-c:a", "pcm_s16le", seconds=8)
            reel.normalize(raw, cls.tmp / f"{name}.mov")
        ffmpeg("-f", "lavfi", "-i", "color=white:s=180x320", "-frames:v", "1", cls.tmp / "white.png")
        ffmpeg("-f", "lavfi", "-i", "sine=f=300:r=48000:d=3", cls.tmp / "music.wav")

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(dir=self.tmp))
        self.brand = {"format": "clinic-videos/brand@1", "fonts": {"f": {"path": "../font.ttf", "license": "Bitstream Vera"}},
                      "colors": {"white": "#FFFFFF", "black": "#000000"}, "checks": {"max_same_picture_sec": 60},
                      "text": {"say": {"font": "f", "size": 90, "color": "white", "outline": "black", "outline_px": 6,
                                       "x": 540, "y": 1500, "y_ads": 1100}}}
        self.edit = {"format": "clinic-videos/timeline@1", "version": 1, "brand": "brand.json", "output": {"min_sec": 1},
                     "sources": {"num": {"path": "../num.mov"}}, "captions": {"mode": "none"},
                     "sequence": [self.clip("a", 0, 2)]}

    @staticmethod
    def clip(name, a, b, src="num", section="hook", **more):
        return {"id": name, "section": section, "type": "clip", "src": src, "in": a, "out": b, "why": "test", **more}

    def write(self, name="timeline.v01.json"):
        (self.dir / "brand.json").write_text(json.dumps(self.brand), encoding="utf-8")
        (self.dir / name).write_text(json.dumps(self.edit, ensure_ascii=False), encoding="utf-8")
        return self.dir / name

    def render(self, **options):
        out = self.dir / "film.mp4"
        return out, rt.render(self.write(), out, SMALL, **options)

    def refused(self, words):
        with self.assertRaisesRegex(reel.ReelError, words):
            rt.render(self.write(), self.dir / "film.mp4", SMALL, check_only=True)

    def sound_advice(self):
        """The advice that needs the finished sound: the film is really made."""
        return {name: (ok, text) for name, ok, text in self.render()[1]["advice"]}

    def advice(self, **options):
        made = rt.render(self.write(), self.dir / "film.mp4", SMALL, check_only=True, **options)
        return {name: (ok, text) for name, ok, text in made["advice"]}


class Picture(RenderCase):
    def test_shows_exactly_the_frames_that_were_asked_for(self):
        self.edit["sequence"] = [self.clip("a", 1, 2), self.clip("b", 4, 5.5), self.clip("c", 0, 1, speed=2.0)]
        film, meta = self.render()
        seen = frame_numbers(film)
        self.assertEqual(seen[:75], [*range(30, 60), *range(120, 165)])
        self.assertEqual(len(seen), meta["frames"])
        self.assertTrue(all(abs(n - 2 * k) <= 1 for k, n in enumerate(seen[75:])), seen[75:])

    def test_joined_clips_lose_no_frame_at_any_speed(self):
        for speed in (1.0, 1.25):
            whole, one = 0, self.clip("x", 0, 6, speed=speed)
            self.edit["sequence"] = [one]
            whole = rt.Timeline(self.write()).frames
            cuts = [0, 1.1, 1.7, 2.43, 3.9, 5.01, 6]
            self.edit["sequence"] = [self.clip(f"i{n}", a, b, speed=speed, framing={"zoom": 1 + n / 10})
                                     for n, (a, b) in enumerate(zip(cuts, cuts[1:]))]
            self.assertEqual(rt.Timeline(self.write()).frames, whole)

    def test_a_cover_changes_the_picture_and_leaves_the_sound(self):
        self.edit["sources"] |= {"beep": {"path": "../beep.mov"}, "white": {"path": "../white.png"}}
        self.edit["sequence"] = [self.clip("a", 0, 4, src="beep"), self.clip("b", 5, 7, src="beep")]
        self.edit["cover"] = [{"src": "white", "over": {"item": "a", "from": 2, "to": 3}, "why": "test"}]
        film, meta = self.render()
        self.assertEqual(meta["cuts"], [2, 3, 4])
        self.assertEqual(meta["sound_cuts"], [4])
        grey = ffmpeg("-i", film, "-vf", "scale=2:2", "-f", "rawvideo", "-pix_fmt", "gray", "-")[::4]
        self.assertTrue(all(g > 200 for g in grey[60:90]))
        self.assertLess(grey[59], 60)
        self.assertLess(grey[90], 60)
        late = [x for x in beep_minus_flash(film) if x is not None]
        self.assertTrue(all(abs(x) <= 22 for x in [late[0], late[1], *late[3:]]), late)  # flash 3 is the white cover

    def test_footage_sits_in_the_window_of_the_frame_and_full_cards_do_not(self):
        ffmpeg("-f", "lavfi", "-i", "color=white:s=1080x1920,format=rgba,geq=r=255:g=255:b=255:a='255*(1-between(Y,300,1499))'",
               "-frames:v", "1", self.dir / "frame.png")
        self.brand["frame"] = {"image": "frame.png", "content": [0, 300, 1080, 1200]}
        self.edit["sources"]["beep"] = {"path": "../beep.mov"}
        self.edit["sequence"] = [self.clip("a", 0, 1.4, src="beep"), {"id": "end", "section": "cta", "type": "card", "full": True,
                                 "background": "black", "sec": 1, "why": "test"}]
        film, _ = self.render()
        framed, card = picture(film, 5), picture(film, 60)
        self.assertGreater(framed[180 * 20 + 90], 230)  # the band
        self.assertLess(framed[180 * 150 + 90], 40)  # black footage in the window
        self.assertLess(max(card), 40)

    def test_captions_come_and_go_on_their_frames(self):
        self.edit["sources"]["white"] = {"path": "../white.png"}
        self.edit["sequence"] = [self.clip("a", 1, 4)]
        self.edit["cover"] = [{"src": "white", "over": {"item": "a", "from": 1, "to": 4}, "why": "test"}]
        self.edit["captions"] = {"mode": "generate", "file": "c.csv"}
        (self.dir / "c.csv").write_text("src,in,out,text\nnum,2,3,HELLO *YOU*\nnum,5,6,NOT IN THE FILM\n", encoding="utf-8")
        self.brand["text"]["key"] = self.brand["text"]["say"] | {"color": "#FF0000"}
        film, _ = self.render()
        empty = picture(film, 10)
        shown = [changed(empty, picture(film, n)) > 50 for n in (29, 30, 59, 60)]
        self.assertEqual(shown, [False, True, True, False])
        self.assertEqual((self.dir / "film.srt").read_text(encoding="utf-8"), "1\n00:00:01,000 --> 00:00:02,000\nHELLO YOU\n\n")

    def test_only_changed_pictures_are_made_again(self):
        self.edit["sequence"] = [self.clip("a", 0, 1), self.clip("b", 2, 3)]
        self.assertEqual(self.render()[1]["pieces_made"], 2)
        self.edit["overlays"] = [{"type": "text", "text": "NEW", "style": "say", "at": 0, "sec": 1, "why": "test"}]
        self.assertEqual(self.render()[1]["pieces_made"], 0)
        self.edit["sequence"][1]["framing"] = {"push": 0.1}
        self.assertEqual(self.render()[1]["pieces_made"], 1)


class Sound(RenderCase):
    def test_loudness_and_music_under_the_voice(self):
        self.edit["sources"] |= {"m": {"path": "../music.wav", "license": "self made"}, "white": {"path": "../white.png"}}
        self.edit["sequence"] = [self.clip("a", 0, 4), {"id": "s", "section": "cta", "type": "still", "src": "white",
                                                      "sec": 4, "why": "test"}]
        self.edit["audio"] = {"music": [{"src": "m", "loop": True, "fade_in": 0, "fade_out": 0}]}
        self.brand["audio"] = {"music_below_db": 20, "duck_db": 6}
        film, _ = self.render()
        log = subprocess.run(["ffmpeg", "-i", str(film), "-af", "ebur128", "-f", "null", "-"], capture_output=True, text=True)
        self.assertAlmostEqual(float(log.stderr.split("I:")[-1].split("LUFS")[0]), -15, delta=0.5)

        def level(tone, start):
            raw = subprocess.run(["ffmpeg", "-v", "info", "-ss", str(start), "-t", "1.5", "-i", str(film), "-af",
                                  f"bandpass=f={tone}:w=20,bandpass=f={tone}:w=20,volumedetect", "-f", "null", "-"],
                                 capture_output=True, text=True).stderr
            return float(raw.split("mean_volume:")[1].split("dB")[0])
        self.assertAlmostEqual(level(440, 1) - level(300, 1), 26, delta=3)  # 20 below, and 6 more while speaking
        self.assertAlmostEqual(level(300, 5.5) - level(300, 1), 6, delta=1.5)

    def loud(self, film, start, sec=0.5):
        x = array.array("h", ffmpeg("-ss", start, "-t", sec, "-i", film, "-map", "0:a:0", "-ac", "1", "-f", "s16le", "-"))
        return math.sqrt(sum(v * v for v in x) / len(x))

    def test_music_is_heard_when_nobody_speaks(self):
        self.edit["sources"]["m"] = {"path": "../music.wav"}
        self.edit["sequence"] = [self.clip("a", 0, 4, audio={"mode": "mute"})]
        self.edit["audio"] = {"music": [{"src": "m", "loop": True, "fade_in": 0}], "sfx": [{"src": "m", "at": 2, "sec": 0.2}]}
        film, _ = self.render()
        self.assertGreater(self.loud(film, 0.5), 1000)
        self.edit["audio"] = {}
        with self.assertRaisesRegex(reel.ReelError, "no sound at all"):
            self.render()

    def test_a_long_effect_plays_to_its_end(self):
        ffmpeg("-f", "lavfi", "-i", "sine=f=300:r=48000:d=7", self.dir / "air.wav")
        self.edit["sources"]["m"] = {"path": "air.wav"}
        self.edit["sequence"] = [self.clip("a", 0, 7.5, audio={"mode": "mute"})]
        self.edit["audio"] = {"sfx": [{"src": "m", "at": 0}]}
        self.assertGreater(self.loud(self.render()[0], 6.2), 1000)

    def test_a_change_of_level_inside_one_take_is_smooth(self):
        self.edit["sequence"] = [self.clip("a", 0, 2), self.clip("b", 2, 4, audio={"gain_db": 1})]
        film, _ = self.render()
        self.assertAlmostEqual(self.loud(film, 1.95, 0.1) / self.loud(film, 1.2), 1.06, delta=0.05)

    def test_words_heard_early_have_their_caption(self):
        self.edit["sequence"] = [self.clip("a", 0, 2), self.clip("b", 3.5, 6, audio={"lead": 1})]
        self.edit["captions"] = {"mode": "generate", "file": "c.csv"}
        (self.dir / "c.csv").write_text("src,in,out,text\nnum,2.5,4,LEAD\n", encoding="utf-8")
        cue, = rt.Timeline(self.write()).cues
        self.assertEqual((cue["start"], cue["end"]), (30, 75))

    def test_music_that_is_too_short_is_refused(self):
        self.edit["sources"]["m"] = {"path": "../music.wav"}
        self.edit["sequence"] = [self.clip("a", 0, 6)]
        self.edit["audio"] = {"music": [{"src": "m"}]}
        with self.assertRaisesRegex(reel.ReelError, "3.0s left"):
            self.render()


class Checks(RenderCase):
    def test_mistakes_in_the_edit_file_are_refused(self):
        good = json.dumps(self.edit)
        for change, words in (
                (lambda e: e.update(sequnce=[]), "unknown field"),
                (lambda e: e.update(version=2), "file name"),
                (lambda e: e["sources"]["num"].update(sha256="0" * 64), "not the file this edit was made with"),
                (lambda e: e["sources"]["num"].update(path="../num_raw.mov"), "not a working file"),
                (lambda e: e["sequence"][0].update(out=99), "inside the footage"),
                (lambda e: e["sequence"].append(self.clip("b", 2, 3, audio={"lead": 0.5})), "same words twice"),
                (lambda e: e.update(audio={"sfx": [{"src": "num", "at": 60}]}), "outside the film"),
                (lambda e: e["sequence"].append({"id": "c", "section": "cta", "type": "card", "sec": 1, "why": "t",
                                                 "texts": [{"text": "Hi", "style": "say", "at": 2}]}), "unknown field"),
                (lambda e: e["sequence"][0].pop("why"), "why"),
                (lambda e: e["sequence"][0].update(section="body"), "open with"),
                (lambda e: e.update(overlays=[{"type": "text", "text": "中", "style": "say", "at": 0, "sec": 1, "why": "t"}]),
                 "no character for: 中"),
                (lambda e: e.update(overlays=[{"type": "text", "text": "X" * 40, "style": "say", "at": 0, "sec": 1, "why": "t"}]),
                 "px wide"),
                (lambda e: e.update(output={"min_sec": 1, "use": "meta_ads"}, overlays=[
                    {"type": "text", "text": "LOW", "style": "say", "y": 1500, "at": 0, "sec": 1, "why": "t"}]), "stays visible")):
            self.edit = json.loads(good)
            change(self.edit)
            with self.subTest(words=words):
                self.refused(words)

    def test_advice(self):
        self.brand["checks"] = {"max_same_picture_sec": 3, "required_text": ["results differ"], "avoid": ["cheap"]}
        del self.brand["fonts"]["f"]["license"]
        self.edit["sequence"] = [self.clip("a", 0, 5)]
        self.edit["overlays"] = [{"type": "text", "text": "cheap 100%", "style": "say", "at": 2, "sec": 0.5, "why": "t"},
                                 {"type": "text", "text": "above it", "style": "say", "at": 2, "sec": 2, "why": "t"}]
        found = self.advice()
        self.assertEqual({k for k, (ok, _) in found.items() if ok is False},
                         {"text_overlap", "brand_avoid", "required_text", "licences", "reading_time"})
        self.assertEqual({k for k, (ok, _) in found.items() if ok is None},
                         {"same_picture", "early_text", "title_time", "medical_words", "pinned_files"})
        self.assertIsNone(self.advice(final=False)["licences"][0])

    def test_text_inside_the_footage_is_checked_too(self):
        self.brand["checks"] = {"required_text": ["results differ"], "avoid": ["cheap"]}
        self.edit["sequence"] = [self.clip("a", 0, 3)]
        self.edit["captions"] = {"mode": "burned_in_source", "shown": "shown.json"}

        def shown(*rows):
            (self.dir / "shown.json").write_text(json.dumps([dict(zip(("text", "start", "end"), r)) for r in rows]), encoding="utf-8")
        shown(("results differ", 0.5, 2.6))
        found = self.advice()
        self.assertTrue(found["required_text"][0] and found["early_text"][0] and found["brand_avoid"][0])
        shown(("results differ", 1.5, 2.6), ("cheap", 0, 1))
        found = self.advice()
        self.assertEqual((False, False), (found["required_text"][0], found["brand_avoid"][0]))
        shown(("late", 0, 999))
        self.refused("after the film")
        self.edit["captions"]["mode"] = "none"
        self.refused("goes with mode burned_in_source")

    def shown(self, *rows):
        self.edit["captions"] = {"mode": "burned_in_source", "shown": "shown.json"}
        (self.dir / "shown.json").write_text(json.dumps([{"text": t, "start": a, "end": b} for t, a, b in rows]), encoding="utf-8")

    def test_a_card_that_is_gone_too_soon_is_named(self):
        self.edit["sequence"] = [self.clip("a", 0, 7)]
        card = {"type": "text", "style": "say", "at": 1, "why": "t"}
        for text, sec, ok, words in (("NOTE", 2, True, "long enough"), ("NOTE", 1.5, None, r'"NOTE" 1\.0s: .*1\.50s.*0\.50s missing'),
                                     ("NOTE", 0.3, False, r"1\.70s missing"), ("AB" * 9, 2, True, "long enough"), ("AB" * 10, 2, None, r"5\.0 char.*0\.22s missing"),
                                     ("AB" * 10, 1, False, r"10\.0 char.*1\.22s missing"), ("?!", 0.3, True, "long enough")):
            self.edit["overlays"] = [card | {"text": text, "sec": sec, "y": 900}]
            self.brand["text"]["say"]["size"] = 60
            with self.subTest(text=text, sec=sec):
                found = self.advice()["reading_time"]
                self.assertEqual(ok, found[0])
                self.assertRegex(found[1], words)
        self.edit["overlays"] = [card | {"text": "NOTE", "sec": 1}, card | {"text": "NOTE", "at": 2, "sec": 1}]
        self.assertTrue(self.advice()["reading_time"][0])  # no gap: one stay
        self.edit["overlays"][1]["at"] = 3
        self.assertIsNone(self.advice()["reading_time"][0])

    def test_a_short_text_can_be_let_through_with_a_reason(self):
        self.edit["overlays"] = [{"type": "text", "text": "NOTE", "style": "say", "at": 0, "sec": 0.5, "why": "t"}]
        for allow, code in (([], 1), ([{"check": "reading_time", "why": "a flash on purpose"}], 0)):
            self.edit["qc_allow"] = allow
            p = subprocess.run([sys.executable, reel.__file__, "render", str(self.write()), "--check"], capture_output=True, text=True)
            self.assertEqual(code, p.returncode, p.stdout + p.stderr)
            self.assertRegex(p.stdout, r"(FAIL|WARN) +reading_time .*1\.50s missing")

    def test_spoken_text_may_change_faster_than_a_card(self):
        self.edit["sequence"] = [self.clip("a", 0, 4), self.clip("b", 4, 6, audio={"mode": "mute"})]
        self.shown(("we walk home", 0, 1.3), ("a side note", 2, 3.3), ("on a silent card", 4, 5.3))
        ok, text = self.advice()["reading_time"]
        self.assertIsNone(ok)
        self.assertNotIn('"we walk home"', text)
        self.assertNotIn('"a side note"', text)  # nobody knows whether it is spoken
        self.assertRegex(text, r'"on a silent card".*"file"')
        (self.dir / "c.csv").write_text("src,in,out,text\nnum,0,2,then we *walk* home\nnum,2,4,something else\n", encoding="utf-8")
        self.edit["captions"]["file"] = "c.csv"
        ok, text = self.advice()["reading_time"]
        self.assertIsNone(ok)
        self.assertNotIn('"we walk home"', text)
        self.assertRegex(text, '"a side note"')
        self.assertNotIn('"file"', text)
        self.shown(("we walk home", 0, 1.1))
        self.edit["captions"]["file"] = "c.csv"
        self.assertRegex(self.advice()["reading_time"][1], r"0\.10s missing")
        self.shown(("we walk home", 0, .4))
        self.edit["captions"]["file"] = "c.csv"
        self.assertIs(False, self.advice()["reading_time"][0])

    def test_drawn_captions_and_texts_of_the_frame(self):
        self.edit["sequence"] = [self.clip("a", 0, .5), self.clip("b", 1, 3, full=True), self.clip("c", 4, 5.5)]
        self.edit["frame"] = {"texts": [{"text": "SLOGAN", "style": "say", "y": 700}]}
        self.edit["captions"] = {"mode": "generate", "file": "c.csv"}
        (self.dir / "c.csv").write_text("src,in,out,text\nnum,1,2.3,HELLO\nnum,4,4.9,SHORT\n", encoding="utf-8")
        ok, text = self.advice()["reading_time"]
        self.assertIsNone(ok)
        self.assertIn('"SHORT"', text)
        self.assertNotIn("HELLO", text)
        self.assertNotIn("SLOGAN", text)  # it comes back: all its pieces together are long enough

    def test_a_cut_in_the_middle_of_a_sound_gets_a_better_second(self):
        self.edit["sources"] = {"beep": {"path": "../beep.mov"}}  # a beep lasts from 1.50 to 1.55
        self.edit["sequence"] = [self.clip("a", 1.53, 2.9, "beep"), self.clip("b", 3.1, 4.0, "beep"),
                                 self.clip("c", 4.0, 5.53, "beep")]
        ok, text = self.advice()["cut_points"]
        self.assertIsNone(ok)
        self.assertRegex(text, r'a "in" 1\.(4|5[6-9]|6)')
        self.assertRegex(text, r'c "out" 5\.(4|5[6-9]|6)')
        self.assertNotIn("b ", text)
        self.edit["sequence"] = [self.clip("a", 1.1, 2.9, "beep")]
        self.assertTrue(self.advice()["cut_points"][0])

    def test_a_sentence_much_softer_than_the_others_is_named(self):
        self.edit["sequence"] = [self.clip("a", 0, 3), self.clip("b", 3, 4, audio={"gain_db": -12}), self.clip("c", 4, 5, audio={"mode": "mute"})]
        self.edit["captions"] = {"mode": "burned_in_source", "shown": "shown.json"}
        rows = [("first", 0, 1), ("second", 1, 2), ("third", 2, 3), ("soft", 3, 4), ("1:1", 3, 4), ("a card without speech", 4, 5)]
        (self.dir / "shown.json").write_text(json.dumps([{"text": t, "start": a, "end": b} for t, a, b in rows]), encoding="utf-8")
        ok, text = self.sound_advice()["soft_sentences"]
        self.assertIsNone(ok)
        self.assertRegex(text, r'3\.0s "soft" -1[123] dB')
        for other in ("first", "second", "third", "a card", "1:1"):
            self.assertNotIn(f'"{other}', text)
        self.edit["sequence"][1]["audio"]["gain_db"] = -4
        self.assertTrue(self.sound_advice()["soft_sentences"][0])

    def test_mistakes_in_the_captions_are_refused(self):
        for text, words in (("src,in,out,text,stlye\nnum,1,2,A,ask\n", "unknown column"),
                            ("src,in,out,text\nnum,1,3,A\nnum,2,4,B\n", "before \"A\"")):
            (self.dir / "c.csv").write_text(text, encoding="utf-8")
            with self.subTest(words=words), self.assertRaisesRegex(reel.ReelError, words):
                rt.read_captions(self.dir / "c.csv")

    def test_subtitles_of_an_earlier_version_do_not_stay(self):
        self.edit["captions"] = {"mode": "generate", "file": "c.csv"}
        (self.dir / "c.csv").write_text("src,in,out,text\nnum,0,2,OLD\n", encoding="utf-8")
        self.render()
        self.edit["captions"] = {"mode": "none"}
        self.render()
        self.assertFalse((self.dir / "film.srt").exists())

    def test_pin_writes_the_hashes(self):
        rt.render(self.write(), self.dir / "film.mp4", SMALL, check_only=True, pin=True)
        self.edit = json.loads((self.dir / "timeline.v01.json").read_text(encoding="utf-8"))
        self.assertEqual(self.edit["sources"]["num"]["sha256"], reel.sha256(self.tmp / "num.mov"))
        self.assertNotIn("pinned_files", self.advice())

    def test_the_command_renders_checks_and_keeps_a_record(self):
        self.edit["output"]["min_sec"] = 3
        self.edit["sequence"] = [self.clip("a", 0, 4)]
        path = self.write()
        p = subprocess.run([sys.executable, reel.__file__, "render", str(path), "--preview", "--json"], capture_output=True,
                           text=True, encoding="utf-8")
        report = json.loads(p.stdout)
        self.assertEqual((p.returncode, report["ok"]), (0, True), p.stderr + p.stdout)
        self.assertEqual(results(report)["spec"], "PASS", detail(report, "spec"))
        line = json.loads((self.dir / "renders.jsonl").read_text(encoding="utf-8"))
        self.assertEqual(line["sha256"], reel.sha256(self.dir / "out" / "timeline.v01.preview.mp4"))
        sheet = reel.sheet(self.dir / "out" / "timeline.v01.preview.mp4", self.dir / "s.jpg", every=0.5)
        self.assertEqual(sheet["frames"], 8)

    def test_contrast(self):
        self.assertAlmostEqual(rt.contrast("#000000", "#FFFFFF"), 21)
        self.assertTrue(math.isclose(rt.contrast("#FFFFFF", "#FFFFFF"), 1))


if __name__ == "__main__":
    unittest.main()
