"""The effects library. Needs the packages of tools/fx/setup.py; without them (as on CI) only the setup script is tested."""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from reel_media import BEEPS, FLASHES, beep_minus_flash, ffmpeg, make, reel

FX = Path(__file__).resolve().parents[1] / "tools" / "fx"
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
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


def flashing(f):
    """The film of `Films`: white when the footage flashes, worked out from the time the film gives to the picture."""
    from film import Film, flat

    def draw(c, at):
        c[:] = flat("#FFFFFF" if at.piece.src and (at.s + .5) % 1 < .05 else "#000000")
    film = Film(speed=1.25)
    film.hold("card", float(os.environ.get("CARD", .5)), draw, why="test", section="hook")
    film.say("a", "beep", .2, 1.93, draw, why="test")
    film.say("b", "beep", 1.93, 3.2, why="test: the words go on")
    film.hold("rest", .3, why="test")
    film.say("c", "beep", 5.13, 6.9, draw, why="test")
    film.say("slow", "beep", 7, 7.9, draw, why="test: as fast as it was filmed", speed=1)
    return film if f is None else film.frame(f)


def flash(t, f):
    return flashing(f)


def frame_grey(film: Path) -> bytes:
    """One grey value for every frame."""
    return ffmpeg("-i", film, "-vf", "scale=1:1", "-f", "rawvideo", "-pix_fmt", "gray", "-")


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
    def test_a_photo_that_is_cut_out_is_written_or_says_so(self):
        import cv2
        import numpy as np
        import prepare
        net = mock.Mock()
        net.get_inputs.return_value = [mock.Mock()]
        net.run.return_value = [np.full((1, 1, 1024, 1024), .5, np.float32)]
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(prepare.ort, "InferenceSession", return_value=net):
            src, out = Path(tmp) / "a.png", Path(tmp) / "not/there/yet.png"
            cv2.imwrite(str(src), np.zeros((40, 30, 3), np.uint8))
            prepare.photo(src, out)
            self.assertEqual((40, 30, 4), cv2.imread(str(out), cv2.IMREAD_UNCHANGED).shape)
            with mock.patch.object(prepare.cv2, "imwrite", return_value=False), self.assertRaisesRegex(SystemExit, "cannot write"):
                prepare.photo(src, out)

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

    def test_two_people_are_both_kept_and_a_piece_of_the_room_is_not(self):
        import looks
        import numpy as np
        cut = np.zeros((100, 200, 4), np.float32)
        cut[20:100, 10:70], cut[40:100, 100:150], cut[5:20, 170:190] = 1, 1, 1
        kept = looks.people(cut)[..., 3]
        self.assertEqual([1, 1, 0], [round(float(kept[y, x]), 2) for y, x in ((60, 40), (70, 125), (12, 180))])
        cut[:] = 0
        cut[20:100, 10:70], cut[60:100, 100:113], cut[5:15, 170:182] = 1, 1, 1  # somebody farther away has 11 % of the first one's size, the piece of the room 2 %
        kept = looks.people(cut)[..., 3]
        self.assertEqual([1, 1, 0], [round(float(kept[y, x]), 2) for y, x in ((60, 40), (80, 106), (10, 175))])

    def test_scissors_go_round_everybody_and_say_when_there_is_nobody(self):
        import looks
        import numpy as np
        cut = np.zeros((1920, 1080, 4), np.float32)
        cut[600:1500, 100:400, 3], cut[800:1500, 700:950, 3] = 1, 1  # black, so that only the edge is white
        got = looks.scissors(cut)
        for y, x in ((1000, 90), (1000, 410), (1000, 690), (1000, 960)):
            self.assertGreater(float(got[y, x, :3].min()), .9, (y, x))
        with self.assertRaisesRegex(ValueError, "nobody"):
            looks.scissors(np.zeros((1920, 1080, 4), np.float32))

    def test_a_character_that_the_font_does_not_have_is_named(self):
        import fxkit as fx
        with contextlib.redirect_stderr(io.StringIO()) as said:
            fx.word("ok \u4e00\u4e8c", FONT, 60)
            fx.word("all there", FONT, 60)
            fx.word("", FONT, 60)
        self.assertRegex(said.getvalue(), "DejaVuSans-Bold.ttf has no character for \u4e00 \u4e8c")
        self.assertNotIn("all there", said.getvalue())
        self.assertEqual(0, fx.word("", FONT, 60).sprite().max())
        self.assertGreater(fx.word("found by its name", Path(FONT).name, 60).sprite().max(), .9)
        with self.assertRaisesRegex(FileNotFoundError, "FX_FONT"):
            fx.word("x", "no/such.ttf", 60)

    def test_a_photo_taken_upright_stands_upright_as_a_sticker_too(self):
        import fxkit as fx
        import numpy as np
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            lies = np.full((300, 400, 3), 200, np.uint8)
            lies[:, :100] = (255, 0, 0)  # what is at the left in the file is at the top of the photo: number 6 says so
            how = Image.Exif()
            how[274] = 6
            Image.fromarray(lies).save(f"{tmp}/upright.jpg", exif=how, quality=95)
            got = fx.picture(f"{tmp}/upright.jpg")
            self.assertEqual((400, 300, 4), got.shape)
            self.assertEqual([1, 1], [round(float(x), 1) for x in got[50, 150, [2, 3]]])
            Image.fromarray(np.dstack([lies, np.full((300, 400), 128, np.uint8)])).save(f"{tmp}/glass.png")
            self.assertEqual([.5, .5], [round(float(x), 1) for x in fx.picture(f"{tmp}/glass.png")[50, 50, [2, 3]]])
            Image.fromarray(np.full((30, 40), 40000, np.uint16)).save(f"{tmp}/deep.png")
            self.assertAlmostEqual(40000 / 65535, float(fx.picture(f"{tmp}/deep.png")[5, 5, 0]), places=3)

    def test_a_look_goes_on_when_some_footage_is_not_prepared(self):
        import cv2
        import fxkit as fx

        def scene(t, f):
            if t > 1:
                raise FileNotFoundError("talk: frame 90 (3.00s) is not prepared")
            return fx.flat("#204060")
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stderr(io.StringIO()) as said:
            fx.show(scene, [0, 2], Path(d, "look.jpg"), cols=2)
            seen = cv2.imread(str(Path(d, "look.jpg")))
        self.assertIn("2.00s of the film: talk: frame 90 (3.00s) is not prepared", said.getvalue())
        self.assertLess(abs(seen[100, 400].astype(int) - 204).max(), 3)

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
            self.assertEqual(["000000-000020.json", "000000-000020.mp4"], sorted(p.name for p in (Path(tmp) / "film.parts").iterdir()))
            fx.render(scene, 0, 40, out, jobs=2)
            self.assertEqual(before, out.read_bytes())
            fx.written(scene, 40, Path(tmp) / "shown.json", jobs=2)
            self.assertEqual([{"text": "hello", "start": .667, "end": 1.333}], json.loads((Path(tmp) / "shown.json").read_text()))

    def test_a_flat_colour_goes_into_the_working_file_as_it_is(self):
        import fxkit as fx
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "film.mov"
            fx.render(blink, 0, 2, out, jobs=1)
            raw = ffmpeg("-i", out, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-")
        n = fx.W * fx.H
        self.assertEqual((67, 145, 113), (raw[0], raw[n], raw[n + n // 4]))  # #204060 in BT.709, worked out by hand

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

    def test_a_film_that_gets_longer_does_not_keep_its_old_short_end(self):
        import fxkit as fx
        with tempfile.TemporaryDirectory() as tmp:
            film = Path(tmp) / "film.mov"
            fx.render(scene, 0, 30, film, jobs=2)
            fx.redo(film, [])
            fx.render(scene, 0, 40, film, jobs=2)
            self.assertEqual(40, round(reel.probe(film)["video"]["duration"] * 30))

    def test_a_card_tells_its_words_in_the_film_and_only_when_they_can_be_read(self):
        import fxkit as fx
        import looks
        import numpy as np
        card, film = looks.note("NAME", FONT), fx.flat("#FFFFFF")
        fx.SHOWN.clear()
        fx.put(np.zeros((900, 900, 4), np.float32), card, 450, 450)  # a card on a card: not the film yet
        fx.put(film, card, 500, 500, alpha=.4)
        fx.put(film, card, 500, 500, scale=.3)
        self.assertEqual(set(), fx.SHOWN)
        fx.put(film, card, 500, 500)
        self.assertEqual({"NAME"}, fx.SHOWN)

    def test_marked_words_without_a_colour_are_refused(self):
        import fxkit as fx
        with self.assertRaisesRegex(ValueError, "colour"):
            fx.Text("*one* two", FONT, 40)
        self.assertEqual("one two", fx.word("*one* two", FONT, 40).text)
        self.assertLess(fx.word("a long line", FONT, fx.fit("a long line", FONT, 90, 200)).length, 201)

    def test_only_a_photo_is_mirrored_at_its_edge(self):
        import fxkit as fx
        import numpy as np
        for channels, beside in ((3, 1), (4, 0)):
            self.assertEqual(beside, fx.view(np.ones((192, 108, channels), np.float32), dx=300)[900, 20].max())

    @unittest.skipUnless(importlib.util.find_spec("onnxruntime"), "needs onnxruntime")
    def test_hdr_that_is_not_hlg_is_refused_instead_of_coming_out_grey(self):
        import prepare
        with tempfile.TemporaryDirectory() as tmp:
            def clip(curve, primaries):
                return make(Path(tmp) / f"{curve}.mp4", "testsrc2=s=64x64:r=30:d={seconds}", None, "-color_trc", curve, "-color_primaries", primaries,
                            "-bsf:v", f"h264_metadata=transfer_characteristics={dict(bt709=1, smpte2084=16, **{'arib-std-b67': 18})[curve]}"
                                      f":colour_primaries={dict(bt709=1, bt2020=9)[primaries]}", seconds=.2)
            self.assertTrue(prepare.is_hlg(clip("arib-std-b67", "bt2020")))
            self.assertFalse(prepare.is_hlg(clip("bt709", "bt709")))
            with self.assertRaisesRegex(SystemExit, "normalize"):
                prepare.is_hlg(clip("smpte2084", "bt2020"))

    @unittest.skipUnless(importlib.util.find_spec("onnxruntime"), "needs onnxruntime")
    def test_a_range_that_goes_past_the_end_of_the_footage_is_named(self):
        import prepare
        with tempfile.TemporaryDirectory() as tmp:
            clip = make(Path(tmp, "a.mp4"), "testsrc2=s=64x64:r=30:d={seconds}", None, seconds=1)
            with contextlib.redirect_stderr(io.StringIO()) as said:
                prepare.frames(clip, Path(tmp), .2, .6, "")
                self.assertEqual("", said.getvalue())
                prepare.frames(clip, Path(tmp), .5, 2, "")
            self.assertIn("ends at 1.00 s", said.getvalue())
            self.assertEqual([f"{k:06d}" for k in range(6, 30)], sorted(x.stem for x in Path(tmp).glob("*.jpg")))
            with self.assertRaisesRegex(SystemExit, "no picture at 3 s"):
                prepare.frames(clip, Path(tmp), 3, 4, "")

    def test_every_sound_is_made_alike_each_time_and_as_loud_as_it_says(self):
        import wave

        import numpy as np
        import sounds
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(0, sounds.main([f"{tmp}/all"]))
            self.assertEqual(0, sounds.main([f"{tmp}/one", "thump"]))
            self.assertEqual(2, sounds.main([f"{tmp}/one", "thumb"]))
            self.assertEqual(Path(tmp, "all/thump.wav").read_bytes(), Path(tmp, "one/thump.wav").read_bytes())
            for f, peak in sounds.SOUNDS.items():
                with wave.open(f"{tmp}/all/{f.__name__}.wav") as w:
                    self.assertAlmostEqual(peak, abs(np.frombuffer(w.readframes(10 ** 7), "<i2").astype(int)).max() / 32767, places=2, msg=f.__name__)

    def test_a_recording_in_the_folder_of_the_sounds_is_not_overwritten(self):
        import sounds
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "step.wav").write_bytes(b"his own steps")
            sounds.main([tmp])
            self.assertEqual(b"his own steps", Path(tmp, "step.wav").read_bytes())
            self.assertEqual(len(sounds.SOUNDS), len(list(Path(tmp).iterdir())))
            sounds.main([tmp, "step"])  # asked for by its name
            self.assertEqual(b"RIFF", Path(tmp, "step.wav").read_bytes()[:4])


@unittest.skipUnless(READY, "needs the packages of tools/fx/setup.py")
class Scenes(unittest.TestCase):
    """Ready scenes, drawn over a grey room with a man-sized block in it, on grounds of one plain colour."""

    @classmethod
    def setUpClass(cls):
        import numpy as np
        import scenes
        him = np.zeros((1920, 1080, 4), np.float32)
        him[700:, 300:780] = (.2, .4, .6, 1)
        room = np.full((1920, 1080, 3), .5, np.float32)

        class Him:
            frame = staticmethod(lambda n: scenes.over(room.copy(), him))
            cut = staticmethod(lambda n: him.copy())
        cls.him = Him()
        plain = ("#30A050", "#30A050", "dots")
        cls.style = scenes.Style(FONT, "#102030", "#FFFFFF", "#D03020", {k: plain for k in ("joke", "ask", "fact", "calm")}, 177, 1528)

    def draw(self, scene, u):
        import numpy as np
        import scenes
        c = np.zeros((1920, 1080, 3), np.float32)
        scenes.SHOWN.clear()
        scene(c, types.SimpleNamespace(u=u, s=10 + u * 1.25, t=u, f=round(u * 30), left=9, id="x", piece=types.SimpleNamespace(rate=1.25)))
        return c

    def test_every_scene_begins_with_something_and_ends_with_all_its_words_inside_the_picture(self):
        import fxkit as fx
        S, him = self.style, self.him
        for name, scene, words in (("ask", S.ask("Do you *hear*", "it too?"), {"Do you hear", "it too?"}),
                                   ("pages", S.pages(("Day 1", "stuffy"), ("Day 3", "work"), ("Day 9", "well", "again"), closing="so *it* went"), {"Day 1", "work", "again", "so it went"}),
                                   ("versus", S.versus(("A", "long", "bad"), ("B", "short"), "What I heard", him), {"A", "bad", "B", "short", "What I heard"}),
                                   ("steps", S.steps(him, "one", "two", "three"), {"one", "two", "three"}),
                                   ("chat", S.chat(("he", "again last night"), ("me", "really? you are not serious, are you")), {"again last night", "really? you are not serious, are you"}),
                                   ("prints", S.prints(him, him), set()),
                                   ("voice", S.voice(him, "a drawing", louder=11), {"a drawing"}),
                                   ("cutout", S.cutout(him, trail=("#FFFFFF",), front=S.letters("a line much too long for the picture")), {"a line much too long for the picture"})):
            with self.subTest(name):
                empty = fx.bgr("#30A050")
                self.assertGreater((abs(self.draw(scene, 0)[177:1528] - empty).max(2) > .05).mean(), .02, "an empty ground at the beginning looks like a hole in the film")
                last = self.draw(scene, 9)
                self.assertLessEqual(words, fx.SHOWN)
                sides = {"ask": [0], "voice": []}.get(name, [0, 1079])  # a large question mark leaves on the right, a voice print on both sides
                self.assertLess(abs(last[177:1528, sides] - empty).max(initial=0), .05, "something sticks out at the side")  # the end of a shadow may

    def test_two_people_can_step_aside_without_leaving_the_picture(self):
        import numpy as np

        def two(n):
            c = np.zeros((1920, 1080, 4), np.float32)
            for x, colour in ((40, (1, 0, 0)), (620, (0, 0, 1))):
                c[700:1500, x:x + 420] = (*colour, 1)
            return c
        foot = types.SimpleNamespace(frame=lambda n: np.full((1920, 1080, 3), .5, np.float32), cut=two)

        def red(**more):
            c = self.draw(self.style.stop(foot, 0, "x", **more), 1.5)
            return int(((c[1000, :, 2] > .6) & (c[1000, :, 0] < .2)).sum())
        self.assertGreater(red(zoom=1, step=60), 380)
        self.assertLess(red(), 330)  # the ordinary step is made for one person

    def test_long_words_stay_inside_the_picture_and_apart(self):
        import numpy as np
        S, him = self.style, self.him
        for words in (("four", "five"), ("a long piece of advice", "another long piece"), ("one", "a long piece of advice", "two")):
            both, last = S.steps(him, *words), self.draw(S.steps(him, *words), 9)
            self.assertLess(abs(last[177:1528, [0, 1079]] - last[1000, 0]).max(), .05, words)
            first = np.s_[230:330, 60:480] if len(words[0]) < 5 and len(words) == 2 else np.s_[230:330]
            self.assertLess(abs(self.draw(both, .95)[first] - last[first]).max(), .02, f"{words}: the second one lies over the first")
        for name in ("SEVEN 7", "a name that is much too long for this note"):
            paper = (abs(self.draw(S.stop(him, 10, name), 1.8)[:, :6] - self.draw(S.stop(him, 10, " "), 1.8)[:, :6]).max(2) > .2).sum()
            self.assertLess(paper, 60, f"{name}: the note leaves the picture")
        full = [np.flatnonzero((abs(self.draw(S.steps(him, *words), 9)[177:1528, 540] - (.188, .627, .314)[::-1]).max(1) > .05))[-1] for words in (["one"] * 6, ["a long piece of advice"] * 3)]
        self.assertLess(max(full), 1345, "the phone reaches the lower banner")
        for words in (["a long piece of advice"] * 4, ["one"] * 7):
            with self.assertRaisesRegex(ValueError, "do not fit"):
                S.steps(him, *words)
        white = [(self.draw(S.ask(*["ab"] * n), 9)[:, 200].min(1) > .97).sum() for n in (2, 3, 4)]
        self.assertGreater(min(np.diff(white)), 120, "the bubble grows with its lines")

    def test_footage_in_4k_is_framed_like_footage_in_hd(self):
        import cv2
        import numpy as np
        import fxkit as fx
        small, large = types.SimpleNamespace(frame=self.him.frame), types.SimpleNamespace(frame=lambda n: cv2.resize(self.him.frame(n), (2160, 3840)))
        for scene in (lambda foot: self.style.full(foot, x=100, y=-200), lambda foot: self.style.steps(foot, "one", y=-200)):
            self.assertLess(np.abs(fx.blur(self.draw(scene(small), 1) - self.draw(scene(large), 1), 3)).mean(), .004)

    def test_what_comes_at_a_word_waits_for_the_word(self):
        import numpy as np
        import scenes
        spot = np.ones((200, 200, 4), np.float32)
        for scene in (self.style.cutout(self.him, behind=self.style.drop(spot, 900, .2, said=12.5)), self.style.cutout(self.him, behind=self.style.drop(spot, 900, .2, after=2))):
            self.assertLess(self.draw(scene, 1.9)[447, 900].min(), .3)  # 12.5 is heard after 2 s at 1.25 times the speed
            self.assertGreater(self.draw(scene, 2.4)[447, 900].min(), .9)
        self.assertEqual(-.5, scenes.since(types.SimpleNamespace(u=1), after=1.5))
        S, sheet = self.style, ("Day 1", "stuffy")
        for scene in (lambda said: S.pages(sheet, sheet, sheet, said=said), lambda said: S.prints(self.him, self.him, self.him, said=said), lambda said: S.steps(self.him, "a", "b", "c", said=said),
                      lambda said: S.chat(("me", "a"), ("he", "b"), ("me", "c"), said=said), lambda said: S.versus(sheet, sheet, "both", said=said[:1])):
            with self.assertRaisesRegex(ValueError, "numbers for"):  # one second forgotten
                scene((10, 11))

    def test_the_cover_and_the_stop_show_him_and_the_words(self):
        import fxkit as fx
        cover = self.draw(self.style.cover(self.him, "ABC", said=(2.1,)), 0)
        self.assertEqual({"ABC"}, fx.SHOWN)
        self.assertGreater((cover[177:1528, 480:600] > .95).all(2).mean(), .05)  # white letters in the middle
        self.assertLess(cover[177:1528, :400].max(), .7)
        def wide(u, **more):
            return int((self.draw(self.style.cover(self.him, "MMM", **more), u)[177:1528] > .95).all(2).any(0).sum())
        self.assertGreater(wide(.82, said=(10, 11, 12)), wide(.82) + 5)  # 11 is heard .8 s after the picture began, at 1.25 times the speed
        self.assertEqual(wide(.75, said=(9, 11, 12)), wide(.75))
        self.draw(self.style.stop(self.him, 10, "NAME"), 1.5)
        self.assertEqual({"NAME"}, fx.SHOWN)

    def test_a_piece_of_the_room_does_not_step_aside_with_him(self):
        import numpy as np

        def caught(n):
            c = self.him.cut(n)
            c[300:420, 800:950] = (0, 0, 0, 1)  # 3 % of his size
            return c
        clean, spot = (self.draw(self.style.stop(types.SimpleNamespace(frame=self.him.frame, cut=cut), 10, "NAME"), 1.5) for cut in (self.him.cut, caught))
        self.assertLess(np.abs(clean - spot).max(), .01)

    def test_the_part_of_a_wide_photo_that_counts_can_be_chosen(self):
        import numpy as np
        wide = np.zeros((900, 1600, 3), np.float32)
        wide[:, 1300:] = (0, 0, 1)  # somebody in red at the right

        class Wide:
            frame = staticmethod(lambda n: wide)

        def red(**more):
            c = self.draw(self.style.prints(Wide(), **more), 3)[600:1100]
            return float(((c[..., 2] > .8) & (c[..., 0] < .1)).mean())
        self.assertLess(red(), .01)
        self.assertGreater(red(x=(400,)), .15)
        self.assertEqual(red(x=(5000,)), red(x=(9000,)))  # no farther than the photo goes
        self.assertLess(red(x=(-400,)), .01)

    def test_a_burst_of_photos_is_flicked_through(self):
        import cv2
        import numpy as np
        import scenes
        with tempfile.TemporaryDirectory() as tmp:
            for i in range(3):
                cv2.imwrite(f"{tmp}/{i}.png", np.full((40, 30, 3), 50 * i, np.uint8))
            photo = scenes.Photo(*(f"{tmp}/{i}.png" for i in range(3)), each=.1)
            self.assertEqual([0, 0, 1, 2, 0], [round(float(photo.frame(n)[0, 0, 0]) * 255 / 50) for n in (0, 2, 3, 6, 9)])
            seen = [round(float(self.draw(self.style.full(photo), u)[900, 540, 0]) * 255 / 50) for u in (0, .11, .21)]
            self.assertEqual([0, 1, 2], seen, "it begins with the first photo, whatever second of the footage is heard")
            with self.assertRaisesRegex(ValueError, "--photo"):
                photo.cut(0)
            with self.assertRaises(FileNotFoundError):
                scenes.Photo(f"{tmp}/x.png").frame(0)
            Path(tmp, "x.heic").write_bytes(b"\0\0\0\x18ftypheic")
            with self.assertRaisesRegex(ValueError, "x.heic: this kind of picture cannot be read"):
                scenes.Photo(f"{tmp}/x.heic").frame(0)
            with self.assertRaisesRegex(ValueError, "no transparent ground"):
                scenes.Photo(f"{tmp}/0.png", cut=f"{tmp}/1.png").cut(0)


@unittest.skipUnless(READY and shutil.which("ffmpeg"), "needs the packages of tools/fx/setup.py")
class Films(unittest.TestCase):
    """A film as a list of pieces: the drawn picture, the captions and the edit file must agree."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="fx-test-"))
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        make(cls.tmp / "raw.mov", FLASHES, BEEPS, "-c:a", "pcm_s16le", seconds=8)
        reel.normalize(cls.tmp / "raw.mov", cls.tmp / "beep.mov")
        shutil.copyfile(FONT, cls.tmp / "font.ttf")
        look = {"font": "f", "size": 60, "y": 1330}
        (cls.tmp / "brand.json").write_text(json.dumps({"format": "clinic-videos/brand@1", "fonts": {"f": {"path": "font.ttf", "license": "Bitstream Vera"}},
                                                        "text": {"say": look, "ask": look}}))
        (cls.tmp / "captions.csv").write_text("src,in,out,text,style\nbeep,0.2,1.2,one,say\nbeep,1.2,2.2,two｜*more*,ask\nbeep,2.2,3.2,three,say\n"
                                              "beep,4,5,not in the film,say\nbeep,5,6.9,four,say\n")

    def film(self):
        film = flashing(None)
        film.captions(self.tmp / "captions.csv")
        return film

    def test_sound_and_drawn_picture_stay_together(self):
        """Flashes that the film draws from the time it is told, against the beeps `reel render` cuts out of the footage."""
        import fxkit as fx
        import reel_timeline
        film = self.film()
        fx.render(flash, 0, film.n, self.tmp / "fx.mov", (180, 320))
        (self.tmp / "shown.json").write_text("[]")
        path = film.edit(self.tmp / "timeline.v01.json", "fx.mov", {"beep": "beep.mov"}, "brand.json", "captions.csv", "shown.json", output={"min_sec": 1})
        reel_timeline.render(path, self.tmp / "film.mp4", (180, 320))
        late = beep_minus_flash(self.tmp / "film.mp4")
        self.assertEqual(6, len(late))
        self.assertLess(max(map(abs, late)), 36, late)

    def test_a_few_seconds_drawn_again_give_the_same_film_as_drawing_all_of_it(self):
        """Somebody makes a card longer and names only its seconds: everything after it has moved."""
        size, part, whole = (90, 160), self.tmp / "part.mov", self.tmp / "whole.mov"
        self.film().draw(flash, part, size=size)
        with mock.patch.dict(os.environ, {"CARD": ".8"}):
            film = self.film()
            with self.assertRaisesRegex(ValueError, "no longer what the list says from 0.00s on"):
                film.edit(self.tmp / "timeline.v02.json", "part.mov", {"beep": "beep.mov"}, "brand.json", "captions.csv", "shown.json", version=2)
            film.draw(flash, part, [(0, .1)], size=size)
            film.draw(flash, whole, size=size)
            self.assertEqual(frame_grey(whole), frame_grey(part))
            table = (self.tmp / "captions.csv").read_text().replace("four", "five")
            (self.tmp / "other.csv").write_text(table)
            film.captions(self.tmp / "other.csv")  # a word corrected: only the seconds in which it is read are drawn again
            with contextlib.redirect_stderr(io.StringIO()) as said:
                film.draw(flash, part, [(0, .1)], size=size)
            self.assertRegex(said.getvalue(), r"5 of 9 pieces are drawn again, 2\.\ds because the list or the captions changed")
            for wrong in ("5.8", "3.5-2", "200-210", "from-to", (2, 1)):
                with self.assertRaisesRegex(ValueError, "write from-to in seconds of the film"):
                    film.draw(flash, part, [wrong], size=size)
            before = part.read_bytes()
            with contextlib.redirect_stderr(io.StringIO()) as said:
                film.draw(flash, part, ["0-.1", "1-1.2"], size=size)
            self.assertRegex(said.getvalue(), "2 of 9 pieces are drawn again\n")
            self.assertEqual(before, part.read_bytes())
            (self.tmp / "none.plan.json").write_text("[]")
            with self.assertRaisesRegex(ValueError, "draw all of it first"):
                film.draw(flash, self.tmp / "none.mov", [(0, .1)], size=size)

    def test_a_drawing_that_was_stopped_goes_on_only_with_the_same_program(self):
        import fxkit as fx
        size, path = (90, 160), self.tmp / "stopped.mov"
        film = self.film()
        film.draw(flash, path, size=size)
        good = frame_grey(path)
        for same in (True, False):
            parts = path.with_suffix(".parts")
            parts.mkdir()
            fx.render(scene, 0, 20, self.tmp / "other.mov", size)  # stands for a piece drawn before the break: another picture
            shutil.move(self.tmp / "other.mov", parts / "000000-000020.mp4")
            (parts / "000000-000020.json").write_text(json.dumps([[]] * 20))
            (parts / "made_of").write_text(film._made_of() if same else "an older program")
            film.draw(flash, path, size=size)
            self.assertEqual(same, frame_grey(path) != good)

    def test_a_rough_cut_is_as_long_as_the_film_and_can_be_heard_before_anything_is_drawn(self):
        import cv2
        import numpy as np
        import reel_timeline

        def not_prepared(c, at):
            raise FileNotFoundError("work/fx/beep/000001.jpg")
        film = flashing(None)
        film.hold("later", .6, not_prepared, why="test: *not* prepared yet")
        (self.tmp / "couple.csv").write_text((self.tmp / "captions.csv").read_text().replace("four,say", "four,wife"))  # the brand does not know her
        film.captions(self.tmp / "couple.csv")
        path = film.rough(self.tmp / "timeline.rough.v01.json", {"beep": "beep.mov"}, "brand.json", "couple.csv", output={"min_sec": 1})
        items = {x["id"]: x for x in json.loads(path.read_text(encoding="utf-8"))["sequence"]}
        self.assertEqual({"card": "still", "a": "clip", "b": "clip", "rest": "clip", "c": "clip", "slow": "clip", "later": "still"}, {k: x["type"] for k, x in items.items()})
        reason = cv2.imread(str(self.tmp / "work/rough/timeline.rough.v01/later.png"), 0)  # no text for `reel`, which would ask for time to read it
        self.assertGreater(np.ptp(reason), 100)
        self.assertEqual(("beep", 3.2, {"mode": "mute"}), tuple(items["rest"][k] for k in ("src", "in", "audio")))  # he only stops speaking
        reel_timeline.render(path, self.tmp / "rough.mp4", (180, 320))
        self.assertEqual(film.n, len(frame_grey(self.tmp / "rough.mp4")))
        late = beep_minus_flash(self.tmp / "rough.mp4")[:-1]  # the last one is no flash but the light card
        self.assertEqual(6, len(late))
        self.assertLess(max(map(abs, late)), 36, late)

    def test_a_sentence_cut_in_two_keeps_its_caption_in_the_drawn_film_too(self):
        """A pause taken out of the middle of a sentence. `reel render` counts both halves, and so must the captions that are drawn."""
        import reel_timeline
        from film import Film
        (self.tmp / "cut.csv").write_text("src,in,out,text,style\nbeep,0.2,1.2,one,say\nbeep,1.2,3.2,cut in two,say\nbeep,5,6,gone,say\nbeep,6,6.9,four,say\n")
        film = Film(speed=1.25)
        film.say("a", "beep", .2, 2.0, lambda c, at: None, why="test", section="hook")
        film.say("b", "beep", 2.6, 3.2, why="test: without the pause in the middle")
        film.say("c", "beep", 5.7, 6.9, why="test")
        film.captions(self.tmp / "cut.csv")
        t = reel_timeline.Timeline(film.rough(self.tmp / "timeline.cut.v01.json", {"beep": "beep.mov"}, "brand.json", "cut.csv", output={"min_sec": 1}))
        self.assertEqual(["one", "cut in two", "four"], [x[3] for x in film.rolling])
        self.assertEqual(["one", "cut in two", "four"], ["".join(c["plain"]) for c in t.cues])

    def test_a_pause_longer_than_the_footage_is_a_still_in_the_rough_cut(self):
        from film import Film
        film = Film()
        film.say("door", "short", 0, .5, lambda c, at: c.fill(.5), why="test", section="hook")
        film.hold("stays", 2, why="test: the last picture stays")
        make(self.tmp / "door.mp4", "color=gray:s=180x320:d=1", "sine=300:d=1")
        reel.normalize(self.tmp / "door.mp4", self.tmp / "short.mov")
        path = film.rough(self.tmp / "timeline.short.v01.json", {"short": "short.mov"}, "brand.json", output={"min_sec": 1})  # and without captions
        self.assertEqual(["clip", "still"], [x["type"] for x in json.loads(path.read_text(encoding="utf-8"))["sequence"]])

    def test_what_the_edit_file_cannot_take_is_named(self):
        film, sources = self.film(), {"beep": "beep.mov"}
        (self.tmp / "shown.json").write_text("[]")
        make(self.tmp / "plain.mp4", "color=gray:s=180x320:d=9", "sine=300:d=9")
        reel.normalize(self.tmp / "plain.mp4", self.tmp / "plain.mov")
        (self.tmp / "sfx").mkdir(exist_ok=True)
        for name in ("door", "pop"):
            ffmpeg("-f", "lavfi", "-i", "sine=1000:d=0.2", self.tmp / f"sfx/{name}.wav")

        def edit(**more):
            args = {"sources": sources, "brand": "brand.json", "captions": "captions.csv", "shown": "shown.json", "output": {"min_sec": 1}, **more}
            return film.edit(self.tmp / "timeline.named.v01.json", "plain.mov", **args)
        for more, message in (({"sfx": [("door", 1, -6)]}, 'sfx/door.wav is not made by sounds.py: say where it comes from, own={"door"'),
                              ({"sfx": [("pop", 1, -6), ("pop", 60, -6)]}, '"pop" at 60.00s begins after the end of the film'),
                              ({"room": "bep"}, 'room="bep" is not one of the sources: beep')):
            with self.assertRaises(ValueError) as e:
                edit(**more)
            self.assertIn(message, str(e.exception))
        with self.assertRaisesRegex(FileNotFoundError, "no.mov: no such file"):
            edit(sources={"beep": "no.mov"})
        listed = json.loads(edit(sfx=[("door", 1, -6), ("pop", 2, -6)], own={"door": "recorded in the hall"}).read_text(encoding="utf-8"))["sources"]
        self.assertEqual("recorded in the hall", listed["s_door"]["license"])
        self.assertIn("sounds.py", listed["s_pop"]["license"])

    def test_the_quiet_before_a_sentence_gets_no_level_of_its_own(self):
        """A real table: a line begins where the last one ends, some time before he says it. A piece ends somewhere in between."""
        from film import Film
        (self.tmp / "near.csv").write_text("src,in,out,text\nbeep,0,1.19,one\nbeep,1.19,2.5,two\nbeep,2.5,2.67,yes\nbeep,2.7,4,four\n")
        gains = {("beep", 1.19): 6, ("beep", 2.5): -6, ("beep", 2.7): 6}

        def cuts(*pieces):
            film = Film(speed=1.25)
            for i, (a, b) in enumerate(pieces):
                film.say(f"p{i}", "beep", a / 30, b / 30, lambda c, at: None, why="test")
            film.captions(self.tmp / "near.csv")
            film.voice["beep", 1.19] = 1.7, 2.4  # what `levels` measures: he says "two" from frame 51 to 72
            return [film._cuts(p, gains) for p in film.pieces]
        for a in range(20):  # the picture changes one frame after the next line has begun, then he goes on
            self.assertEqual([[(a, 0)], [(37, 6)]], cuts((a, 37), (37, 75)))
        for end in (40, 45, 50):  # he is quiet, and the film goes on with something else
            self.assertEqual([[(3, 0)]], cuts((3, end)))
        self.assertEqual([[(3, 0), (36, 6)]], cuts((3, 56)))  # here he begins to say it
        self.assertEqual([[(20, 0), (36, 6)]], cuts((20, 75)))
        self.assertEqual([[(33, 6)]], cuts((33, 75)))  # three frames of the line before
        self.assertEqual([[(60, 6)]], cuts((60, 100)))  # "yes" is too short to be a piece of its own
        self.assertEqual([[(40, 6)]], cuts((40, 48)))  # nothing but quiet

    def test_the_banner_stays_while_a_picture_melts_in(self):
        from film import Film

        def bar(c, at):
            c[:100] = 1
        film = Film()
        film.hold("a", 1, lambda c, at: c.fill(.2), why="test")
        film.hold("b", 1, lambda c, at: c.fill(.4), why="test", melt=.5)
        film.hold("end", 1, lambda c, at: c.fill(.4), why="test", melt=.5, bare=True)
        self.assertEqual([1, 1], [float(film.frame(f, bar)[50, 50, 0]) for f in (22, 29)])
        self.assertLess(film.frame(58, bar)[50, 50, 0], .6)  # this one has no banner

    def test_the_rough_cut_of_the_next_version_leaves_the_last_one_alone(self):
        import cv2
        from film import Film
        got = []
        for v, grey in ((1, .2), (2, .8)):
            film = Film()
            film.hold("card", 1, lambda c, at: c.fill(grey), why="test", section="hook")
            film.say("a", "beep", 0, 1, why="test")
            film.captions(self.tmp / "captions.csv")
            film.rough(self.tmp / f"timeline.next.v0{v}.json", {"beep": "beep.mov"}, "brand.json", "captions.csv", version=v, changes=["test"])
        for v in (1, 2):
            still = json.loads((self.tmp / f"timeline.next.v0{v}.json").read_text())["sources"]["still_card"]["path"]
            got.append(round(float(cv2.imread(str(self.tmp / still)).mean()) / 255, 1))
        self.assertEqual([.2, .8], got)

    def test_a_line_stays_until_the_line_after_the_next_begins(self):
        want = [(.5, 1.3, 2.1, "one", "say"), (1.3, 2.1, 3.2, "two *more*", "ask"), (2.1, 3.2, 5.5, "three", "say"), (3.2, 5.5, 5.5, "four", "say")]
        got = self.film().rolling
        self.assertEqual([w[3:] for w in want], [g[3:] for g in got])
        for w, g in zip(want, got):
            for x, y in zip(w[:3], g[:3]):
                self.assertAlmostEqual(x, y, delta=.02, msg=w[3])  # half a frame

    def test_a_line_too_wide_for_the_picture_is_named(self):
        (self.tmp / "wide.csv").write_text("src,in,out,text,style\nbeep,0.2,1.2,one,say\nbeep,1.2,2.2,fourteen letters｜and *more* than that,say\n")
        with contextlib.redirect_stderr(io.StringIO()) as said:
            self.film()
            self.assertEqual("", said.getvalue())
            flashing(None).captions(self.tmp / "wide.csv")
        self.assertRegex(said.getvalue(), r"make two rows of the table .*｜ breaks no line .*: fourteen letters and \*more\* than that\n")
        self.assertNotIn("one", said.getvalue())
        from film import _one_row
        self.assertEqual(["早安你好", "早安OK", "good morning", "*good* morning"], [_one_row(x) for x in ("早安｜你好", "早安｜OK", "good｜morning", "*good*｜morning")])

    def test_the_sounds_of_the_pictures_follow_the_list(self):
        import scenes
        from film import Film
        S = scenes.Style(FONT, *["#102030"] * 3, {"joke": ("#FF0000", "#FF0000", "dots")})
        film = Film(speed=1.25)
        film.say("any name", "beep", 0, 1, lambda c, at: None, why="test", small=True)
        film.hold("still", .5, why="test")
        film.say("other", "beep", 1.5, 2, scenes.layers(S.drop("a.png", 540, .3, said=2.5), S.letters("x", after=.4), S.letters("the picture is gone by then", after=50)), why="test", whip=(9, 0))
        film.say("goes on", "beep", 2, 3, why="test")
        with contextlib.redirect_stderr(io.StringIO()) as said:
            self.assertEqual([("whoosh", -.14, -11), ("pop", .4, -9), ("pop", .8, -9)], [(n, round(t - film.T["other"], 2), db) for n, t, db in film.cues()])
        self.assertRegex(said.getvalue(), r'^"other": what comes with "pop" is never seen, its time is 51\.\d+s and the picture ends at 2\.\d+s\n$')
        self.assertEqual([], film.cues("paper"))
        self.assertEqual([True, True, False, False], [p.small for p in film.pieces])
        film.say("later", "beep", 4, 5, S.drop("a.png", 540, .3, said=3.5), why="test: the word is said before the picture comes")
        self.assertEqual([("pop", film.T["later"], -9)], film.cues()[-1:])

    def test_the_sound_is_cut_only_where_its_level_changes(self):
        film, gains = self.film(), {("beep", .2): 3, ("beep", 1.2): 3.5, ("beep", 2.2): -4}
        a, b = (next(p for p in film.pieces if p.id == x) for x in "ab")
        self.assertEqual([(6, 3)], film._cuts(a, gains))
        self.assertEqual([(58, 3.5), (66, -4)], film._cuts(b, gains))
        self.assertEqual(film.pieces[1].at + (66 - 6) / 1.25, film._seen(b, 66))

    def test_every_line_gets_the_gain_that_makes_it_as_loud_as_the_others(self):
        ffmpeg("-f", "lavfi", "-i", "aevalsrc=if(lt(t\\,1)\\,0.02\\,0.2)*sin(2*PI*1000*t):s=48000:d=2", self.tmp / "two.wav")
        (self.tmp / "two.csv").write_text("src,in,out,text\nx,0,1,soft\nx,1,2,loud\n")
        film = self.film()
        film.captions(self.tmp / "two.csv")
        got = film.levels({"x": self.tmp / "two.wav"})
        self.assertAlmostEqual(20, got["x", 0] - got["x", 1], delta=.5)
        ffmpeg("-f", "lavfi", "-i", "aevalsrc=(0.001+0.2*between(t\\,0.5\\,1.2))*sin(2*PI*1000*t):s=48000:d=2", self.tmp / "late.wav")
        (self.tmp / "late.csv").write_text("src,in,out,text\nx,0.1,1.9,he waits before he speaks\n")
        film.captions(self.tmp / "late.csv")
        film.levels({"x": self.tmp / "late.wav"})
        self.assertEqual((.5, 1.2), tuple(round(x, 2) for x in film.voice["x", .1]))

    def test_the_sound_of_the_empty_room_is_found_and_goes_on_without_a_seam(self):
        import numpy as np
        import sounds
        from film import _sound, _steps, empty_room
        noise = np.random.default_rng(1).normal(0, 1, 6 * 48000)
        talk = noise * np.where((np.arange(len(noise)) / 48000 >= 3) & (np.arange(len(noise)) / 48000 < 4.4), .004, .1)
        sounds.save(self.tmp / "talk.wav", talk, .5)
        a, b = empty_room(self.tmp / "talk.wav", self.tmp / "sfx/room.wav", 5)
        self.assertTrue(3 <= a < b <= 4.4, (a, b))
        room = _sound(self.tmp / "sfx/room.wav", 48000)
        quiet = _steps(_sound(self.tmp / "talk.wav", 48000)[3 * 48000:int(4.4 * 48000)], 2400)
        self.assertEqual(5 * 48000, len(room))
        self.assertLess(abs(_steps(room, 2400) - quiet.mean()).max(), 1.5)
        sounds.save(self.tmp / "loud.wav", noise, .5)
        with self.assertRaisesRegex(ValueError, "no quiet moment"):
            empty_room(self.tmp / "loud.wav", self.tmp / "sfx/room.wav", 5)

    def test_a_pause_sounds_like_the_room_in_which_he_speaks(self):
        """The room is laid under a card. It has to be as loud as in the pauses of the footage, before and after the card."""
        import numpy as np
        import reel_timeline
        from film import Film, _sound, _steps
        import sounds
        t = np.arange(9 * 48000) / 48000
        talk = np.random.default_rng(2).normal(0, .003, len(t)) + .2 * np.sin(2 * np.pi * 700 * t) * (((t < 3) | (t > 6)) & (t % 1 < .7))
        sounds.save(self.tmp / "room.wav", talk, .3)
        make(self.tmp / "room.mov", "color=gray:s=180x320:r=30:d=9", None)
        ffmpeg("-i", self.tmp / "room.mov", "-i", self.tmp / "room.wav", "-c:v", "copy", "-c:a", "pcm_s16le", self.tmp / "room2.mov")
        reel.normalize(self.tmp / "room2.mov", self.tmp / "inroom.mov")
        (self.tmp / "room.csv").write_text("src,in,out,text,style\ntalk,0,2.7,one,say\ntalk,6,8.7,two,say\n")
        film = Film()
        film.say("a", "talk", 0, 4, lambda c, at: None, why="test: he is quiet from 2.7 s on", section="hook")
        film.hold("card", 2, lambda c, at: None, why="test")
        film.say("b", "talk", 6, 9, lambda c, at: None, why="test")
        film.captions(self.tmp / "room.csv")
        path = film.rough(self.tmp / "timeline.room.v01.json", {"talk": "inroom.mov"}, "brand.json", "room.csv", room="talk", output={"min_sec": 1})
        reel_timeline.render(path, self.tmp / "room.mp4", (180, 320))
        level = _steps(_sound(self.tmp / "room.mp4", 48000), 2400)
        natural, card = level[60:78].mean(), level[84:116].mean()
        self.assertLess(abs(natural - card), 3, (natural, card))

    def test_a_song_that_grows_goes_on_growing(self):
        """Its parts are made equally loud by `reel render`; the edit file gives back what the song does by itself."""
        import numpy as np
        import sounds
        t = np.arange(8 * 48000) / 48000
        sounds.save(self.tmp / "grows.wav", np.sin(2 * np.pi * 440 * t) * 10 ** ((3 * t - 24) / 20), .5)
        shutil.copyfile(self.tmp / "beep.mov", self.tmp / "fx.mov")
        film = self.film()
        song = film.song("grows.wav", "own", 0, film.n / 30, second=0, up=0, soft={"card": 0, "rest": 1, "c": 0})
        (self.tmp / "shown.json").write_text("[]")
        got = []
        with mock.patch.object(film, "_save", lambda *a: got.extend(a[6])), contextlib.suppress(Exception):
            film.edit(self.tmp / "timeline.v09.json", "fx.mov", {"beep": "beep.mov"}, "brand.json", "captions.csv", "shown.json", music=song)
        gains = [x["gain_db"] for x in got]
        middles = [(x["in"] + (x["until"] - x["at"]) / 2) for x in got]
        self.assertEqual(3, len(got))
        self.assertNotIn("whole", got[0])
        for i in (0, 1):
            self.assertAlmostEqual(3 * (middles[i + 1] - middles[i]) + (1 if i == 0 else -1), gains[i + 1] - gains[i], delta=1.5)

    def test_music_is_louder_where_nobody_speaks(self):
        parts = self.film().song("m.wav", "own", .5, 4.6, second=10, up=6, soft={"c": -3})
        self.assertEqual([0, 6, -3], [x["gain_db"] for x in parts])
        for x in parts:  # one song that goes on, in three pieces that overlap
            self.assertAlmostEqual(9.5, x["in"] - x["at"], places=3)
        self.assertEqual([(.5, 2.98), (2.82, 3.28), (3.12, 4.6)], [(x["at"], x["until"]) for x in parts])

    def test_a_list_that_cannot_be_a_film_is_refused(self):
        from film import Film
        film = Film()
        with self.assertRaisesRegex(ValueError, "picture"):
            film.hold("x", 1, why="test")
        film.hold("x", 1, lambda c, at: None, why="test")
        with self.assertRaisesRegex(ValueError, "why"):
            film.hold("y", 1)
        with self.assertRaisesRegex(ValueError, "two pieces"):
            film.hold("x", 1, why="test")
        with self.assertRaisesRegex(ValueError, "nobody"):
            film.on("x", .5)
        with self.assertRaisesRegex(ValueError, "no piece"):
            film.on("elsewhere", .5)
        film.say("a", "beep", 3.5, 6, why="test")
        self.assertEqual(1.5, film.on("a", 4))
        for second in (1, 3.4, 6.1, 20):
            with self.assertRaisesRegex(ValueError, "is not heard there, only 3.50 to 6.00"):
                film.on("a", second)

    def test_the_example_can_be_run_as_it_is_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            for todo in ("make", "look"):
                p = subprocess.run([sys.executable, str(FX / "example.py"), todo], cwd=tmp, env={**os.environ, "FX_FONT": FONT}, capture_output=True, text=True)
                self.assertEqual(0, p.returncode, p.stderr[-2000:])
            self.assertEqual((2160, 960), tuple(reel.probe(Path(tmp, "look.jpg"))["video"][k] for k in ("width", "height")))


if __name__ == "__main__":
    unittest.main()
