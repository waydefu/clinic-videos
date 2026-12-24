"""Does `reel render` make the film the edit file asks for? Measured on the finished film."""
import array
import contextlib
import functools
import io
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from reel_media import BEEPS, FLASHES, NUMBERS, SMALL, beep_minus_flash, detail, ffmpeg, frame_numbers, make, reel, results, samples

import reel_timeline as rt  # noqa: E402  (reel_media puts tools/ on the path)

FONT = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
TONE = "sine=f=440:r=48000:d={seconds}"
WORKING = ["-g", "30", *reel.REC709, "-metadata", f"comment={reel.WORK_MARK}", "-c:a", "pcm_s16le", "-ac", "2"]
VOICE = "(sin(2*PI*{0}*t)+0.6*sin(4*PI*{0}*t)+0.4*sin(6*PI*{0}*t))"
TALK = ("aevalsrc='0.001*random(0)+0.2*(" + VOICE.format(120) + "*(lt(t\\,2)+0.5*between(t\\,5\\,7))+"
        + VOICE.format(220) + "*between(t\\,2.5\\,5))':s=48000:d={seconds}")


@functools.cache
def footage() -> Path:
    """The folder with everything the films here are cut from, made once for all of them."""
    tmp = Path(tempfile.mkdtemp(prefix="reel-test-"))
    unittest.addModuleCleanup(shutil.rmtree, tmp, ignore_errors=True)
    shutil.copyfile(FONT, tmp / "font.ttf")
    for name, image, sound in (("num", NUMBERS, TONE), ("beep", FLASHES, BEEPS)):
        raw = make(tmp / f"{name}_raw.mov", image, sound, "-crf", "10", "-c:a", "pcm_s16le", seconds=8)
        reel.normalize(raw, tmp / f"{name}.mov")
    reel.normalize(tmp / "num_raw.mov", tmp / "num.mkv")
    # Voices: a deep one until 2.0, nobody until 2.5, a high one until 5.0, the deep one again half as loud until 7.0; then the room.
    make(tmp / "talk.mov", "color=gray:s=180x320:r=30:d={seconds}", TALK, *WORKING, seconds=8)
    ffmpeg("-f", "lavfi", "-i", "color=white:s=180x320", "-frames:v", "1", tmp / "white.png")
    ffmpeg("-f", "lavfi", "-i", "sine=f=300:r=48000:d=3", tmp / "music.wav")
    return tmp


def picture(film: Path, frame: int) -> bytes:
    return ffmpeg("-i", film, "-vf", f"select=eq(n\\,{frame})", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-")


def changed(a: bytes, b: bytes) -> int:
    return sum(abs(x - y) > 60 for x, y in zip(a, b))


@unittest.skipUnless(shutil.which("ffmpeg") and FONT.is_file(), "ffmpeg or the DejaVu font is not installed")
class RenderCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = footage()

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

    def captions(self, *rows, mode="generate"):
        self.edit["captions"] = {"mode": mode, "file": "c.csv"}
        (self.dir / "c.csv").write_text("\n".join(["src,in,out,text", *rows]) + "\n", encoding="utf-8")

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

    def command(self, *args):
        """(exit code, report) of `reel ARGS --json`."""
        p = subprocess.run([sys.executable, reel.__file__, *map(str, args), "--json"], capture_output=True, text=True, encoding="utf-8")
        self.assertTrue(p.stdout, p.stderr)
        return p.returncode, json.loads(p.stdout)


class Picture(RenderCase):
    def test_shows_exactly_the_frames_that_were_asked_for(self):
        """Out of order, repeated, one frame long, from the very first and to the very last frame, two kinds of file, and faster."""
        self.edit["sources"]["mkv"] = {"path": "../num.mkv"}
        want = [(60, 75), (0, 9), (100, 101), (30, 60), (0, 4), (230, 240), (30, 40), (7, 8)]
        for src, other in (("num", "mkv"), ("mkv", "num")):
            cuts = [(src, *w) for w in want]
            cuts.insert(4, (other, 30, 36))
            self.edit["sequence"] = [self.clip(f"c{n}", round(a / 30, 4), round(b / 30, 4), name) for n, (name, a, b) in enumerate(cuts)]
            self.edit["sequence"].append(self.clip("fast", 0, 1, src, speed=2.0))
            film, meta = self.render()
            seen = frame_numbers(film)
            with self.subTest(src=src):
                self.assertEqual(seen[:-15], [k for _, a, b in cuts for k in range(a, b)])
                self.assertEqual(len(seen), meta["frames"])
                self.assertTrue(all(abs(n - 2 * k) <= 1 for k, n in enumerate(seen[-15:])), seen[-15:])

    def test_sources_take_turns(self):
        """Files of different kinds, sizes and quality, and clips of one frame, must not shift what follows. No run of ffmpeg may open
        more files because the film has more clips: one decoder per clip needed 2.7 GB for 40 clips, more than a phone has free."""
        reel.normalize(self.tmp / "num_raw.mov", self.dir / "exact.mov", crf=0)  # another H.264 profile
        make(self.dir / "big.mp4", NUMBERS.replace("s=180x320", "s=360x640"), TONE, "-c:a", "aac", seconds=2)
        reel.normalize(self.dir / "big.mp4", self.dir / "big.mov")
        ffmpeg("-i", self.tmp / "num.mkv", "-map", "0", "-c", "copy", self.dir / "rewrapped.mov")  # another time base
        others = {"mkv": "../num.mkv", "exact": "exact.mov", "big": "big.mov", "rewrapped": "rewrapped.mov"}
        self.edit["sources"] |= {name: {"path": path} for name, path in others.items()}
        self.edit["sequence"], want = [], []
        for k in range(8):
            for src, a, b in (("num", 100 + 5 * k, 110 + 5 * k), ([*others][k % 4], 5 * k, 5 * k + 1 + k % 3)):
                self.edit["sequence"].append(self.clip(f"{src}_{k}", round(a / 30, 4), round(b / 30, 4), src))
                want += range(a, b)
        real, commands = reel.run, []
        with mock.patch.object(reel, "run", lambda cmd, **more: commands.append(cmd) or real(cmd, **more)):
            film, meta = self.render()
        self.assertEqual(frame_numbers(film), want)
        self.assertEqual(meta["frames"], len(want))
        self.assertLessEqual(max(c.count("-i") for c in commands), 2)
        encode = next(c for c in commands if "pieces.ffconcat" in c)
        self.assertEqual(encode[len(encode) - encode[::-1].index("-threads")], "4")  # the encoder's own limit

    def test_each_end_rounds_to_its_own_frame(self):
        self.edit["sequence"] = [self.clip("a", 0.05, 0.50), self.clip("b", 1.0167, 2.0167)]
        # 0.05 s is frame 1.5 -> 2 and 0.50 s is frame 15: 13 frames ending exactly at 0.5 s
        self.assertEqual([(i["first"], i["frames"]) for i in rt.Timeline(self.write()).items], [(2, 13), (31, 30)])

    def test_dx_moves_the_crop_right(self):
        raw = make(self.dir / "raw.mov", "nullsrc=s=180x320:r=30:d={seconds},geq=lum='X':cb=128:cr=128", TONE, "-c:a", "pcm_s16le", seconds=1)
        reel.normalize(raw, self.dir / "ramp.mov")  # the further right, the brighter
        self.edit["sources"] = {"ramp": {"path": "ramp.mov"}}
        self.edit["sequence"] = [self.clip(f"dx{dx}", 0, 1, "ramp", framing={"zoom": 2, "dx": dx}) for dx in (-0.2, 0, 0.2)]
        film, _ = self.render()
        left, middle, right = (sum(picture(film, n)) / (180 * 320) for n in (15, 45, 75))
        self.assertGreater(middle - left, 20)
        self.assertAlmostEqual(right - middle, middle - left, delta=2)

    def test_names_that_ffmpeg_could_misread(self):
        """`10:30.mov` could be a protocol and `-a.mp4` an option; an apostrophe ends the name in a list of files."""
        self.dir = self.dir / "10:30 it's"
        self.dir.mkdir()
        shutil.copy(self.tmp / "num.mov", self.dir / "10:30 talk's.mov")
        self.brand["fonts"]["f"]["path"] = "../../font.ttf"
        self.edit["sources"]["num"]["path"] = "10:30 talk's.mov"
        self.edit["sequence"] = [self.clip("a", 1, 2)]
        self.captions("num,1,2,HELLO")
        self.write()
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.dir)
        film = Path("-v1:2.mp4")
        rt.render(Path("timeline.v01.json"), film, reel.SIZES["480x854"])
        video = reel.probe(film)["video"]
        self.assertEqual((video["width"], video["height"], frame_numbers(film.resolve())), (480, 854, [*range(30, 60)]))

    def test_joined_clips_lose_no_frame_at_any_speed(self):
        for speed in (1.0, 1.25):
            whole, one = 0, self.clip("x", 0, 6, speed=speed)
            self.edit["sequence"] = [one]
            whole = rt.Timeline(self.write()).frames
            cuts = [0, 1.1, 1.7, 2.43, 3.9, 5.01, 6]
            self.edit["sequence"] = [self.clip(f"i{n}", a, b, speed=speed, framing={"zoom": 1 + n / 10})
                                     for n, (a, b) in enumerate(zip(cuts, cuts[1:]))]
            self.assertEqual(rt.Timeline(self.write()).frames, whole)

    def test_sound_stays_with_the_picture_at_another_speed(self):
        self.edit["sources"] = {"beep": {"path": "../beep.mov"}}
        self.edit["sequence"] = [self.clip("a", 0, 1, "beep"), self.clip("b", 2.2, 7.2, "beep", speed=1.25)]
        late = beep_minus_flash(self.render()[0])
        self.assertEqual(len(late), 6)
        self.assertTrue(all(abs(x) <= 34 for x in late), late)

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

    def test_covers_over_whole_clips_leave_no_frame_of_the_footage(self):
        self.edit["sources"]["white"] = {"path": "../white.png"}
        for speed, *cuts in ((1.25, 2.2, 3.0, 3.6),  # was one frame short: joined clips are counted from the first of them
                             (1.25, 2.2, 2.9, 3.6333),  # was refused as longer than the clip
                             (2.0, 2.2, 3.2333), (1.25, 2.2, 3.015, 3.6)):  # seconds that are not exactly on a frame
            parts = [(f"c{n}", a, b) for n, (a, b) in enumerate(zip(cuts, cuts[1:]))]
            self.edit["sequence"] = [self.clip(*part, speed=speed) for part in parts]
            self.edit["cover"] = [{"src": "white", "over": {"item": i, "from": a, "to": b}, "why": "test"} for i, a, b in parts]
            with self.subTest(speed=speed, cuts=cuts):
                self.assertEqual([p["src"]["name"] for p in rt.Timeline(self.write()).pieces], ["white"] * len(parts))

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

    def test_damaged_footage_is_refused(self):
        """ffmpeg makes what it can of a damaged picture and calls that a success."""
        data = bytearray((self.tmp / "num.mov").read_bytes())
        at = len(data) // 2
        data[at:at + 20000] = bytes(b ^ 0x5a for b in data[at:at + 20000])
        (self.dir / "hurt.mov").write_bytes(data)
        self.edit["sources"]["num"]["path"] = "hurt.mov"
        self.edit["sequence"] = [self.clip("a", 0, 8)]
        with self.assertRaisesRegex(reel.ReelError, "item a: .*hurt.mov, the film would show damage"):
            self.render()

    def test_only_changed_pictures_are_made_again(self):
        self.edit["sequence"] = [self.clip("a", 0, 1), self.clip("b", 2, 3)]
        self.assertEqual(self.render()[1]["pieces_made"], 2)
        self.edit["overlays"] = [{"type": "text", "text": "NEW", "style": "say", "at": 0, "sec": 1, "why": "test"}]
        self.assertEqual(self.render()[1]["pieces_made"], 0)
        self.edit["sequence"][1]["framing"] = {"push": 0.1}
        self.assertEqual(self.render()[1]["pieces_made"], 1)


class Sound(RenderCase):
    def test_sound_meets_the_picture_whatever_the_phone_did(self):
        """The sound of a phone may start late, have a hole or stop early."""
        phones = {"plain": ("anull", "mov"), "late": ("atrim=start=0.25", "mov"), "a_little_late": ("atrim=start=0.04", "mkv"),
                  "hole": ("aselect='not(between(t,1.7,2.2))'", "mov"), "small_hole": ("aselect='not(between(t,1.7,1.76))'", "mkv"),
                  "short": ("atrim=end=3", "mov")}
        self.edit["sequence"] = []
        for name, (sound, ext) in phones.items():
            raw = make(self.dir / f"{name}.mp4", FLASHES, BEEPS, "-af", sound, "-c:a", "aac")
            reel.normalize(raw, self.dir / f"{name}.{ext}")
            self.edit["sources"][name] = {"path": f"{name}.{ext}"}
            for n, (a, b) in enumerate(((0, 2.8), (3.2, 5.9)) if name != "short" else ((4.6, 5.4), (1, 2.5))):
                self.edit["sequence"].append(self.clip(f"{name}_{n}", a, b, name))
        film, meta = self.render()
        late = beep_minus_flash(film)
        self.assertEqual(len(late), 5 * 6 + 1)  # "short" has one, at 1.5 s, after a clip without sound
        self.assertLess(max(map(abs, late)), 2.0, f"ms the sound is late, 6 flashes each of {', '.join(phones)}: {late}")
        self.assertAlmostEqual(len(samples(film)), meta["frames"] * 1600, delta=1024)  # AAC packets are 1024 long

    def test_clips_that_carry_on_are_one_take(self):
        """Splitting a sentence into two clips must not leave a mark in the film."""
        self.edit["sequence"] = [self.clip("whole", 1, 3)]
        film, _ = self.render()
        whole = samples(film), frame_numbers(film)
        self.edit["sequence"] = [self.clip("a", 1, 2), self.clip("b", 2, 3)]
        film, meta = self.render()
        self.assertEqual((samples(film), frame_numbers(film)), whole)
        self.assertEqual(meta["sound_cuts"], [])

    def test_the_sound_does_not_dip_or_click_at_a_cut(self):
        # 440 Hz: the same phase at whole seconds, so nothing but the fade is heard at the first cut; the second breaks the wave
        self.edit["sequence"] = [self.clip("a", 1, 2), self.clip("b", 3, 4), self.clip("c", 5.0333, 6)]
        film, _ = self.render()
        s, high = samples(film), samples(film, "highpass=f=4000", "highpass=f=4000")
        steady = max(map(abs, s[24000:36000]))
        peaks = [max(map(abs, s[k:k + 480])) / steady for k in range(0, 52800, 480)]  # every 10 ms
        self.assertGreater(min(peaks[95:105]), 0.7)
        self.assertLess(max(peaks[95:105]), 1.5)
        self.assertLess(max(map(abs, high[94000:98000])) / steady, 0.01)  # a click has every pitch
        self.assertGreater(min(peaks[1:10]), 0.95)  # a film that fades in loses the first consonant

    def test_loud_and_soft_keep_their_distance(self):
        """One gain for the whole film: a loudness filter that follows the voice would pump."""
        self.edit["sequence"] = [self.clip("a", 0, 3), self.clip("b", 4, 7, audio={"gain_db": -6})]
        film, _ = self.render()
        self.assertAlmostEqual(20 * math.log10(self.loud(film, 1) / self.loud(film, 4.5)), 6, delta=0.2)

    def test_a_clap_stays_under_the_peak_limit(self):
        """Soft speech is made much louder; what is loud already must not go along."""
        make(self.dir / "clap.mov", "color=gray:s=180x320:r=30:d={seconds}",
             "aevalsrc='0.05*sin(2*PI*440*t)+0.5*lt(mod(t\\,1)\\,0.004)*sin(2*PI*1000*t)':s=48000:d={seconds}", *WORKING, seconds=4)
        self.edit["sources"]["clap"] = {"path": "clap.mov"}
        self.edit["sequence"] = [self.clip("a", 0, 4, "clap")]
        film, made = self.render()
        self.assertGreater(made["sound"]["gain_db"], 8)
        log = subprocess.run(["ffmpeg", "-i", str(film), "-af", "ebur128=peak=true", "-f", "null", "-"], capture_output=True, text=True).stderr
        self.assertLess(float(log.split("Peak:")[-1].split("dBFS")[0]), -1)
        self.assertAlmostEqual(float(log.split("I:")[-1].split("LUFS")[0]), -15, delta=0.5)

    def test_loudness_and_peak_hold_for_what_the_encoder_makes_of_it(self):
        """AAC makes peaks higher again, and how much depends on the sound: knocks far more than a steady tone."""
        make(self.dir / "knock.mov", "color=gray:s=180x320:r=30:d={seconds}",
             "aevalsrc='(random(0)*2-1)*0.5*lt(mod(t\\,0.5)\\,0.04)+0.02*sin(2*PI*300*t)':s=48000:d={seconds},"
             "lowpass=f=3000,lowpass=f=3000", *WORKING, seconds=4)
        self.edit["sources"]["knock"] = {"path": "knock.mov"}
        self.edit["sequence"] = [self.clip("a", 0, 4, "knock")]
        film, made = self.render()
        heard = reel.listen(film)
        self.assertLessEqual(heard["true_peak_dbtp"], -1)
        self.assertAlmostEqual(heard["integrated_lufs"], -15, delta=0.21)
        self.assertEqual(made["sound"]["lufs"], heard["integrated_lufs"])  # what was measured is what the film has

    def test_a_film_without_any_sound_is_refused(self):
        make(self.dir / "mute.mp4", "testsrc2=s=180x320:r=30:d={seconds}", None, seconds=2)
        reel.normalize(self.dir / "mute.mp4", self.dir / "mute.mov")  # adds a silent track
        self.edit["sources"]["mute"] = {"path": "mute.mov"}
        for clip in (self.clip("a", 0, 1.5, "mute"), self.clip("a", 0, 1.5, audio={"mode": "mute"})):
            self.edit["sequence"] = [clip]
            with self.assertRaisesRegex(reel.ReelError, "no sound at all"):
                self.render()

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

    def test_a_short_pause_gets_its_room_sound_as_loud_as_a_long_one(self):
        """The loudness meter counts in blocks of 0.4 s; a pause is often shorter."""
        self.edit["sources"] |= {"room": {"path": "../music.wav"}, "white": {"path": "../white.png"}}
        rest = {"section": "body", "type": "still", "src": "white", "why": "test"}
        self.edit["sequence"] = [self.clip("a", 0, 2), {"id": "short", "sec": 0.2, **rest}, self.clip("b", 3, 5),
                                 {"id": "long", "sec": 1, **rest}, self.clip("c", 6, 7)]
        self.edit["audio"] = {"music": [{"src": "room", "at": a, "until": b, "fade_in": 0.02, "fade_out": 0.02}
                                        for a, b in ((2, 2.2), (4.2, 5.2))]}
        film, _ = self.render()
        short, long = self.loud(film, 2.05, 0.1), self.loud(film, 4.65, 0.1)
        self.assertGreater(long, 100)
        self.assertAlmostEqual(20 * math.log10(short / long), 0, delta=0.5)

    def test_music_carries_a_film_in_which_nobody_speaks(self):
        """With a caption table of which nothing is heard, the sound of the clips is only the place: nothing to stay below."""
        make(self.dir / "hall.mov", "color=gray:s=180x320:r=30:d={seconds}", "anoisesrc=a=0.004:c=pink:seed=1:r=48000:d={seconds}",
             *WORKING, seconds=3)
        self.edit["sources"] |= {"hall": {"path": "hall.mov"}, "song": {"path": "../music.wav"}}
        self.edit["sequence"] = [self.clip("a", 0, 3, "hall")]
        self.edit["audio"] = {"music": [{"src": "song", "at": 1, "until": 3, "fade_in": 0.02, "fade_out": 0.02}]}
        self.captions()
        film, made = self.render()
        self.assertIsNone(made["sound"]["voice_lufs"])
        self.assertGreater(20 * math.log10(self.loud(film, 2) / self.loud(film, 0.5)), 20)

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

    def test_a_line_across_joined_clips_stays_one_line_at_any_speed(self):
        self.edit["sequence"] = [self.clip(f"c{n}", a, b, speed=1.25, framing={"zoom": 1 + n / 10})
                                 for n, (a, b) in enumerate(((2.2, 3.0), (3.0, 3.6), (3.6, 4.2)))]
        self.captions("num,3.2,4,ONE LINE")
        t = rt.Timeline(self.write())
        self.assertEqual([len(x) for x in (t.cues, t.heard, t.warnings)], [1, 1, 0], t.warnings)

    def uneven(self):
        """What `voice_level` will say, without making the film."""
        return rt.voice_bus(rt.Timeline(self.write()), self.dir)[1]

    def test_a_stretch_that_is_too_quiet_is_named_with_the_gain_it_needs(self):
        self.edit["sources"]["talk"] = {"path": "../talk.mov"}
        soft = [self.clip("soft", 5.2, 6, "talk"), self.clip("soft_2", 6, 6.8, "talk", framing={"zoom": 1.2})]
        self.edit["sequence"] = [self.clip("a", 0, 1.8, "talk"), *soft, self.clip("b", 2.7, 4.8, "talk"),
                                 self.clip("room", 7.2, 8, "talk", audio={"gain_db": 12})]
        said = self.uneven()
        self.assertRegex(said[0], r"^soft and soft_2 (5\.[89]|6\.\d) dB too quiet \(add gain_db \+6\)")
        self.assertRegex(said[1], "^room .*too quiet")
        # with a caption file it is known that nobody speaks in the room
        self.edit["captions"] = {"mode": "burned_in_source", "file": "c.csv"}
        (self.dir / "c.csv").write_text("src,in,out,text\ntalk,0,1.8,A\ntalk,2.7,4.8,B\ntalk,5.2,6.8,C\n", encoding="utf-8")
        for gain, words in ((3.5, [r"2\.\d dB too quiet \(change gain_db 3\.5 to 6\)"]), (4.5, []), (8.5, [r"2\.\d dB too loud \(change gain_db 8\.5 to 6\)"])):
            for clip in soft:
                clip["audio"] = {"gain_db": gain}
            said = self.uneven()
            self.assertEqual(len(said), len(words), said)
            for line, w in zip(said, words):
                self.assertRegex(line, "^soft and soft_2 " + w)
        self.assertEqual(rt.even_out({"ids": ["x"], "gain": 20.0}, -5), "x 5.0 dB too quiet (gain_db 20 is as far as it goes)")

    def test_joints_show_level_and_pitch_on_both_sides(self):
        self.edit["sources"]["talk"] = {"path": "../talk.mov"}
        self.edit["sequence"] = [self.clip("deep", 0.5, 2, "talk"), self.clip("high", 3.5, 4.5, "talk", audio={"gain_db": -3}),
                                 self.clip("on", 4.5, 5, "talk"), self.clip("mute", 5, 5.4, "talk", audio={"mode": "mute"}),
                                 self.clip("fast", 5.6, 7, "talk", speed=1.25)]
        t = rt.Timeline(self.write())
        r = rt.joints(t)
        at = {(j["id"], j["side"]): j for j in r["joints"]}
        # "high" goes on in "on": no cut in the sound. "on" goes on in "mute", which nobody hears: a cut
        self.assertEqual(list(at), [("deep", "in"), ("deep", "out"), ("high", "in"), ("on", "out"), ("fast", "in"), ("fast", "out")])
        self.assertEqual({k for k, j in at.items() if j["goes_on"]}, {("deep", "in"), ("high", "in"), ("on", "out"), ("fast", "in")})
        end = at["deep", "out"]
        self.assertEqual((end["at"], end["second"], end["thrown_hz"]), (1.5, 2, None))
        self.assertAlmostEqual(end["heard_hz"], 120, delta=3)
        self.assertTrue(min(end["heard_db"]) > -20 and max(end["thrown_db"]) < -55, end)
        self.assertAlmostEqual(at["high", "in"]["heard_hz"], 220, delta=6)
        self.assertAlmostEqual(at["high", "in"]["heard_db"][2], end["heard_db"][2] - 3, delta=0.7)  # with its gain_db
        self.assertAlmostEqual(at["on", "out"]["heard_hz"], 220, delta=6)
        self.assertAlmostEqual(at["on", "out"]["thrown_hz"], 120, delta=3)  # somebody else begins
        self.assertEqual(at["fast", "out"]["at"], round(t.frames / 30, 2))
        self.assertAlmostEqual(at["fast", "out"]["second"], 7, delta=1.25 / 30)
        p = subprocess.run([sys.executable, reel.__file__, "joints", str(t.path)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual((p.returncode, p.stdout.count("<- goes on")), (0, 4), p.stderr)
        p = subprocess.run([sys.executable, reel.__file__, "joints", str(t.path), "--json"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(json.loads(p.stdout), r)
        self.edit["sequence"] = [self.clip("mute", 5, 6, "talk", audio={"mode": "mute"})]
        with self.assertRaisesRegex(reel.ReelError, "no clip has sound"):
            rt.joints(rt.Timeline(self.write()))

    def test_music_that_is_too_short_is_refused(self):
        self.edit["sources"]["m"] = {"path": "../music.wav"}
        self.edit["sequence"] = [self.clip("a", 0, 6)]
        self.edit["audio"] = {"music": [{"src": "m"}]}
        with self.assertRaisesRegex(reel.ReelError, "3.0s left"):
            self.render()


class Files(RenderCase):
    """What `render` writes, and what it must not write over."""

    def test_footage_is_never_written_over(self):
        own = shutil.copy(self.tmp / "num.mov", self.dir / "own.mov")
        self.edit["sources"]["num"]["path"] = "own.mov"
        os.link(own, self.dir / "alias.mp4")
        for out, words in ((own, "must be an .mp4"), (self.dir / "alias.mp4", "also an input")):
            with self.assertRaisesRegex(reel.ReelError, words):
                rt.render(self.write(), out, SMALL)
        (self.dir / "film.mp4").write_bytes(b"recorded by a phone")
        with self.assertRaisesRegex(reel.ReelError, "may be original footage"):
            self.render()
        self.assertEqual((self.dir / "film.mp4").read_bytes(), b"recorded by a phone")
        self.render(force=True)
        self.render()  # its own film
        self.assertEqual(own.read_bytes(), (self.tmp / "num.mov").read_bytes())

    def test_a_film_that_is_stopped_leaves_the_last_one_alone(self):
        self.render()

        def files():
            return {p.name: p.read_bytes() for p in self.dir.iterdir() if p.is_file()}

        def stop(*args):
            args[-1].write_bytes(b"half a film")
            raise KeyboardInterrupt
        before = files()
        with mock.patch.object(rt, "join", stop), self.assertRaises(KeyboardInterrupt):
            self.render()
        self.assertEqual(files(), before)

    def test_subtitles_changed_by_hand_are_kept(self):
        self.captions("num,0,2,FIRST")
        srt = self.dir / "film.srt"
        self.render()
        self.assertEqual(self.render()[1]["warnings"], [])
        for changed_to, name in (("BY HAND", "film.srt.bak"), ("AGAIN", "film.srt.bak2"), ("LAST", "film.srt.bak3")):
            srt.write_text(srt.read_text(encoding="utf-8").replace("FIRST", changed_to), encoding="utf-8")
            if changed_to == "LAST":  # also when the film has no subtitles any more
                self.edit["captions"] = {"mode": "none"}
            self.assertIn(f"{name} ", " ".join(self.render()[1]["warnings"]))
            self.assertIn(changed_to, (self.dir / name).read_text(encoding="utf-8"))
        self.assertIn("BY HAND", (self.dir / "film.srt.bak").read_text(encoding="utf-8"))
        self.assertFalse(srt.exists())
        srt.write_text("ONE MORE", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as said:
            reel.main(["render", str(self.write()), "-o", str(self.dir / "film.mp4"), "--preview"])
        self.assertIn("film.srt.bak4 ", said.getvalue())

    def test_subtitles_leave_a_gap_and_never_show_late(self):
        self.edit["sequence"] = [self.clip("a", 1, 1.6667), self.clip("b", 2, 2.7), self.clip("c", 3, 3.7)]
        self.captions("num,1,1.6667,ONE", "num,2,2.7,TWO", "num,3,3.7,THREE")
        cues = reel.parse_srt(rt.cue_srt(rt.Timeline(self.write()).cues))
        # clips start on frames 0, 20 and 41, which is 1366.7 ms: 1367 would leave the old line on that frame
        self.assertEqual([round(c[k] * 1000) for c in cues for k in ("start", "end")], [0, 600, 666, 1300, 1366, 2066])

    def test_private_tags_stay_behind(self):
        ffmpeg("-i", self.tmp / "num.mov", "-c", "copy", "-movflags", "use_metadata_tags", "-metadata", "title=somebody", "-metadata",
               "com.apple.quicktime.location.ISO6709=+00.0000+000.0000/", "-metadata:s:a", "title=somebody", self.dir / "tags.mov")
        self.assertIn("somebody", json.dumps(reel.ffprobe(self.dir / "tags.mov")))
        self.edit["sources"]["num"]["path"] = "tags.mov"
        film, _ = self.render()
        text = json.dumps(reel.ffprobe(film))
        for private in ("somebody", "ISO6709", reel.WORK_MARK):  # nor may a film pass for a working file
            self.assertNotIn(private, text)

    def test_from_a_phone_clip_to_a_film_that_passes(self):
        raw = make(self.dir / "raw.mp4", "testsrc2=s=640x360:r=25:d={seconds}", "sine=f=440:r=44100:d={seconds}", "-af",
                   "volume='if(between(t,4,5),0,0.5)':eval=frame", "-c:a", "aac", seconds=8)
        reel.normalize(raw, self.dir / "work.mov")
        self.edit["sources"] = {"phone": {"path": "work.mov"}}
        self.edit["sequence"] = [self.clip(f"c{n}", a, b, "phone", framing={"zoom": 1.2})
                                 for n, (a, b) in enumerate(((0.5, 2), (2.5, 3.9), (5.3, 7)))]
        self.captions("phone,0.5,2,FIRST", "phone,2.5,3.9,SECOND｜LINE")
        code, report = self.command("render", self.write())
        self.assertEqual((code, report["ok"]), (0, True), json.dumps(report["checks"], indent=1))
        film = self.dir / "out" / "timeline.v01.mp4"
        meta = json.loads(film.with_suffix(".cuts.json").read_text(encoding="utf-8"))
        self.assertEqual((meta["sha256"], meta["frames"], meta["cuts"], meta["size"]),
                         (reel.sha256(film), 45 + 42 + 51, [1.5, 2.9], [1080, 1920]))
        self.assertNotIn(str(self.dir), json.dumps(meta["segments"]))
        cues = reel.parse_srt(film.with_suffix(".srt").read_text(encoding="utf-8"))
        self.assertEqual([(c["start"], c["lines"]) for c in cues], [(0, ["FIRST"]), (1.5, ["SECOND", "LINE"])])

    def test_2k_size(self):
        self.edit["sequence"] = [self.clip("a", 0.5, 1.5)]
        code, report = self.command("render", self.write(), "--size", "1440x2560")
        self.assertEqual((code, results(report)["spec"]), (0, "PASS"), json.dumps(report["checks"], indent=1))
        meta = json.loads((self.dir / "out" / "timeline.v01.cuts.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["size"], [1440, 2560])

    def test_qc_on_its_own_says_the_same_as_render(self):
        """What the edit file allows, with its reason, is in the cut list."""
        self.edit["sequence"] = [self.clip("a", 0, 1.5), self.clip("flash", 5, 5.0667), self.clip("b", 2, 4)]
        self.edit["qc_allow"] = [{"check": "short_shots", "why": "a flash on purpose"}]
        code, made = self.command("render", self.write(), "--preview")
        film = self.dir / "out" / "timeline.v01.preview.mp4"
        self.assertRegex(detail(made, "short_shots"), r"^allowed \(a flash on purpose\): 2 frame")
        again, alone = self.command("qc", film)
        self.assertEqual((code, again), (0, 0))
        self.assertEqual(made["checks"][-len(alone["checks"]):], alone["checks"])
        self.assertNotIn("subtitles", results(alone))  # the edit asks for none
        cut_list = film.with_suffix(".cuts.json")
        kept = json.loads(cut_list.read_text(encoding="utf-8"))
        cut_list.write_text(json.dumps(kept | {"sha256": "0" * 64}), encoding="utf-8")  # the film has been replaced since
        code, report = self.command("qc", film)
        self.assertEqual((code, results(report)["short_shots"], results(report)["cut_list"]), (1, "FAIL", "WARN"))
        older = kept | {"srt_sha256": "0" * 64}
        del older["qc_allow"]
        cut_list.write_text(json.dumps(older), encoding="utf-8")
        code, report = self.command("qc", film)
        self.assertEqual((code, results(report)["short_shots"], results(report)["subtitles"]), (1, "FAIL", "WARN"))
        code, report = self.command("qc", film, "--allow", "short_shots")
        self.assertEqual((code, results(report)["short_shots"]), (0, "WARN"))


class Checks(RenderCase):
    def test_mistakes_in_the_edit_file_are_refused(self):
        ffmpeg("-i", self.tmp / "num.mov", "-c", "copy", "-map_metadata", "-1", self.dir / "looks_right.mov")
        self.assertEqual(reel.probe(self.dir / "looks_right.mov")["needs_normalize"], [])
        good = json.dumps(self.edit)
        for change, words in (
                (lambda e: e.update(sequnce=[]), "unknown field"),
                (lambda e: e.update(version=2), "file name"),
                (lambda e: e["sources"]["num"].update(sha256="0" * 64), "not the file this edit was made with"),
                (lambda e: e["sources"]["num"].update(path="gone.mov"), "file not found"),
                (lambda e: e["sources"]["num"].update(path="../num_raw.mov"), "not a working file"),
                (lambda e: e["sources"]["num"].update(path="looks_right.mov"), "not a working file"),  # its GOPs may be open
                (lambda e: e["sequence"][0].update(out=99), "inside the footage"),
                (lambda e: e["sequence"][0].update({"in": 2, "out": 1}), "in order"),
                (lambda e: e["sequence"][0].update(framing={"zoom": 0.9}), '"zoom" must be'),
                (lambda e: e["sequence"][0].update(framing={"zoom": math.nan}), '"zoom" must be'),
                (lambda e: e["sequence"][0].update(framing={"dx": 0.6}), '"dx" must be'),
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
        self.assertEqual(reel.main(["render", str(self.write())]), 2)
        self.edit = json.loads(good)
        with self.assertRaisesRegex(reel.ReelError, "--crf must be 0 to 51"):
            self.render(crf=60)
        with self.assertRaisesRegex(reel.ReelError, "--crf must be 0 to 51"):
            reel.normalize(self.tmp / "num_raw.mov", self.dir / "x.mov", crf=60)

    def test_out_is_checked_against_the_picture_not_the_file(self):
        for ext in ("mov", "mkv"):  # Matroska has no stream duration, only a DURATION tag
            make(self.dir / f"long.{ext}", "testsrc2=s=180x320:r=30:d=3", TONE, *WORKING, seconds=4)
            self.assertAlmostEqual(reel.probe(self.dir / f"long.{ext}")["video"]["duration"], 3.0, places=2)
            self.edit["sources"]["num"]["path"] = f"long.{ext}"
            self.edit["sequence"] = [self.clip("a", 2.5, 3.6)]
            with self.subTest(ext=ext):
                self.refused("inside the footage")

    def test_framing_past_the_edge_is_reported(self):
        """ffmpeg stops at the edge of the picture without a word; the face is then not where the edit says."""
        ffmpeg("-f", "lavfi", "-i", "color=white:s=640x320", "-frames:v", "1", self.dir / "wide.png")
        self.edit["sources"]["wide"] = {"path": "wide.png"}
        self.edit["cover"] = [{"src": "wide", "over": {"item": "a", "from": 1, "to": 2}, "why": "t", "framing": {"dx": -0.3}}]
        self.edit["sequence"] = [self.clip("a", 0, 2, framing={"zoom": 1.5, "dx": 0.1, "dy": -0.17})]
        self.assertNotIn("edit_file", self.advice())
        self.edit["sequence"][0]["framing"]["dx"] = 0.4
        self.edit["cover"][0]["framing"] = {"dx": -0.4, "dy": 0.1}
        ok, text = self.advice()["edit_file"]
        self.assertIsNone(ok)
        for part in ('item a: "dx" 0.4 .* 0.167', 'cover 1: "dx" -0.4 .* 0.359', 'cover 1: "dy" 0.1 .* 0.000'):
            self.assertRegex(text, part)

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

    def test_a_drawn_film_is_not_blamed_for_one_long_shot(self):
        """It is a single source, but what it shows changes all the time; only a person sees whether often enough."""
        self.brand["checks"] = {"max_same_picture_sec": 3}
        self.edit["sources"] |= {"beep": {"path": "../beep.mov", "made_by": "a drawing program"},
                                 "white": {"path": "../white.png", "made_by": "a drawing program"}}

        def same_picture():
            return self.advice()["same_picture"]
        self.edit["sequence"] = [self.clip("a", 0, 7, "beep")]
        ok, text = same_picture()
        self.assertIsNone(ok)
        self.assertRegex(text, "drawn by a program.*`reel study`")
        self.edit["sequence"] = [self.clip("a", 0, 7)]
        self.edit["cover"] = [{"src": "beep", "in": 0, "over": {"item": "a", "from": 2, "to": 5.5}, "why": "t"}]
        ok, text = same_picture()
        self.assertIsNone(ok)  # nobody has looked at those 3.5 s, however short the rest is
        self.assertRegex(text, "often enough; not checked, drawn by a program: 2.00-5.50s.*`reel study`")
        self.edit["cover"][0]["over"]["to"] = 5
        ok, text = same_picture()
        self.assertTrue(ok, text)  # the footage before and after the cover is not one shot of 7 s
        self.edit["cover"][0]["over"]["to"] = 3.5
        ok, text = same_picture()
        self.assertIsNone(ok)
        self.assertIn(" 3.50-7.00s ", text)
        self.edit["cover"] = []
        self.edit["sequence"] = [{"id": "s", "section": "hook", "type": "still", "src": "white", "sec": 4, "why": "t"}]
        self.assertIn(" 0.00-4.00s ", same_picture()[1])  # a drawn still does not move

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
        t = rt.Timeline(self.write())
        self.assertEqual(rt.soft_sentences(t, rt.voice_bus(t, self.dir)[0]), [])

    def test_mistakes_in_the_captions_are_refused(self):
        """No word may get lost silently."""
        head, needs = "src,in,out,text\n", "needs src, in, out and text"
        for text, words in (("src,in,out,text,stlye\nnum,1,2,A,ask\n", "'stlye' is unknown"),
                            ("src,in,out,text,text\nnum,1,2,A,B\n", "'text' is unknown or there twice"),
                            ("src,in,out\nnum,1,2\n", "first line must be"),
                            (head + "num,1,3,A\nnum,2,4,B\n", "before \"A\""),
                            (head + "num,2,1,A\n", "out must be after in"),
                            (head + "num,1,2,A,B\n", "c.csv:2: more values than columns"),
                            (head + 'num,1,2,A\n\nnum,2,3,"B\nnum,3,4,C\n', "starts at line 4; is a double quote opened"),
                            (head + "num,1,2,A\nB\n", f"c.csv:3: {needs}"), (head + "num,1,,A\n", needs), (head + "num,1\n", needs),
                            (head + "num,0:75,1:20,A\n", "c.csv:2: .*go up to 59")):
            (self.dir / "c.csv").write_text(text, encoding="utf-8")
            with self.subTest(words=words), self.assertRaisesRegex(reel.ReelError, words):
                rt.read_captions(self.dir / "c.csv")
        (self.dir / "c.csv").write_bytes((head + "num,1,2,呼吸\n").encode("cp950"))
        with self.assertRaisesRegex(reel.ReelError, "not UTF-8"):
            rt.read_captions(self.dir / "c.csv")

    def test_captions_as_spreadsheets_write_them(self):
        (self.dir / "c.csv").write_bytes('\ufeffsrc,in,out,text,style\r\nnum,0,1,"one, two",\r\n,,,,\r\n'
                                         'num,0:01,00:02.5,"first line\nsecond line",ask\r\n'.encode())
        self.assertEqual([(c["in"], c["out"], c["text"], c["style"], c["where"]) for c in rt.read_captions(self.dir / "c.csv")],
                         [(0, 1, "one, two", "say", "c.csv:2"), (1, 2.5, "first line｜second line", "ask", "c.csv:5")])

    def test_what_is_said_is_written_down_when_the_words_are_in_the_picture(self):
        self.edit["sequence"] = [self.clip("a", 0, 1), self.clip("b", 1, 2, framing={"zoom": 1.2}), self.clip("c", 3, 3.5), self.clip("d", 0, 1)]
        self.edit["captions"] = {"mode": "burned_in_source", "file": "c.csv"}
        (self.dir / "c.csv").write_text("src,in,out,text\nnum,0.5,1.5,over *two*｜items\nnum,1.8,2.9,hardly begun\nnum,3,3.5,last\n", encoding="utf-8")
        film, made = self.render()
        said = [(c["start"], c["end"], c["lines"]) for c in reel.parse_srt((self.dir / "film.heard.srt").read_text(encoding="utf-8"))]
        self.assertEqual(said, [(0.5, 1.5, ["over two", "items"]), (2, 2.5, ["last"]), (3, 3.5, ["over two", "items"])])
        self.assertEqual(json.loads((self.dir / "film.cuts.json").read_text(encoding="utf-8"))["heard"], "film.heard.srt")
        self.assertEqual((made["srt"], (self.dir / "film.srt").exists()), (None, False))

    def test_subtitles_of_an_earlier_version_do_not_stay(self):
        self.edit["captions"] = {"mode": "generate", "file": "c.csv"}
        (self.dir / "c.csv").write_text("src,in,out,text\nnum,0,2,OLD\n", encoding="utf-8")
        self.render()
        (self.dir / "film.heard.srt").write_text("OLD", encoding="utf-8")
        self.edit["captions"] = {"mode": "none"}
        self.assertIsNone(self.render()[1]["heard"])
        self.assertEqual([(self.dir / name).exists() for name in ("film.srt", "film.heard.srt")], [False, False])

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
        film = self.dir / "out" / "timeline.v01.preview.mp4"
        sheet = reel.sheet(film, self.dir / "s.jpg", every=0.5)
        self.assertEqual((sheet["frames"], sheet["warnings"]), (8, []))
        sheet = reel.sheet(film, self.dir / "s.jpg", every=0.05)  # 80 frames do not fit on one sheet
        self.assertEqual((sheet["frames"], sheet["times"][-1][-1]), (40, 1.95))
        self.assertIn("go on with --start 2", sheet["warnings"][0])

    def test_contrast(self):
        self.assertAlmostEqual(rt.contrast("#000000", "#FFFFFF"), 21)
        self.assertTrue(math.isclose(rt.contrast("#FFFFFF", "#FFFFFF"), 1))


if __name__ == "__main__":
    unittest.main()
