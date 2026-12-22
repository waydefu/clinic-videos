"""Do `normalize` and `cut` keep the right frames, in sync, without damage? Measured on the finished film."""
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from reel_media import BEEPS, FLASHES, NUMBERS, SMALL, beep_minus_flash, edit, ffmpeg, frame_numbers, make, reel, samples

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
TONE = "sine=f=440:r=48000:d={seconds}"


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg/ffprobe not installed")
class MediaCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="reel-test-"))
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)

    def cut(self, name, *rows, **options):
        out = self.tmp / f"{name}.mp4"
        meta = reel.cut(edit(self.tmp / f"{name}.csv", *rows), out, size=options.pop("size", SMALL), **options)
        return out, meta


class Frames(MediaCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        raw = make(cls.tmp / "raw.mov", NUMBERS, TONE, "-crf", "10", "-c:a", "pcm_s16le", seconds=8)
        for ext in ("mov", "mkv"):
            reel.normalize(raw, cls.tmp / f"w.{ext}")

    def test_every_frame_is_the_one_asked_for(self):
        # out of order, repeated, one frame long, from the very first and to the very last frame, two sources
        want = [(60, 75), (0, 9), (100, 101), (30, 60), (0, 4), (230, 240), (30, 40), (7, 8)]
        for ext in ("mov", "mkv"):
            with self.subTest(ext=ext):
                rows = [f"w.{ext},{a / 30:.4f},{b / 30:.4f}," for a, b in want]
                rows.insert(4, f"w.{'mkv' if ext == 'mov' else 'mov'},1.0,1.2,")
                out, meta = self.cut(f"frames_{ext}", *rows)
                numbers = [k for a, b in [*want[:4], (30, 36), *want[4:]] for k in range(a, b)]
                self.assertEqual(frame_numbers(out), numbers)
                self.assertEqual(meta["frames"], len(numbers))

    def test_sources_take_turns(self):
        """Files of different kinds, sizes and quality, and takes of one frame, must not shift what follows."""
        raw = self.tmp / "raw.mov"
        if not (self.tmp / "exact.mov").exists():
            reel.normalize(raw, self.tmp / "exact.mov", crf=0)  # another H.264 profile
            make(self.tmp / "big.mp4", NUMBERS.replace("s=180x320", "s=360x640"), TONE, "-c:a", "aac", seconds=2)
            reel.normalize(self.tmp / "big.mp4", self.tmp / "big.mov")
            ffmpeg("-i", self.tmp / "w.mkv", "-map", "0", "-c", "copy", self.tmp / "rewrapped.mov")  # another time base
        for other in ("w.mkv", "exact.mov", "big.mov", "rewrapped.mov"):
            with self.subTest(other=other):
                rows, want = [], []
                for k in range(8):
                    a, n = 5 * k, 1 + k % 3
                    rows += [f"w.mov,{(100 + a) / 30:.4f},{(110 + a) / 30:.4f},", f"{other},{a / 30:.4f},{(a + n) / 30:.4f},"]
                    want += [*range(100 + a, 110 + a), *range(a, a + n)]
                out, meta = self.cut(f"turns_{other.replace('.', '_')}", *rows)
                self.assertEqual(frame_numbers(out), want)
                self.assertEqual(meta["frames"], len(want))

    def test_consecutive_takes_of_one_source_share_an_input(self):
        """One decoder per row needed 2.7 GB for 40 rows, more than a phone has free."""
        rows = [f"w.mov,{k * 0.15:.2f},{k * 0.15 + 0.1:.2f}," for k in range(40)]
        real, commands = reel.run, []
        with mock.patch.object(reel, "run", lambda cmd, **kw: commands.append(cmd) or real(cmd, **kw)):
            out, _ = self.cut("many", *rows)
        encode = next(c for c in commands if c[0] == "ffmpeg" and str(out.with_name(".many.part.mp4")) in c)
        self.assertEqual(encode.count("concat"), 1)
        self.assertEqual(encode.count("-vn"), 40)
        self.assertEqual(encode[len(encode) - encode[::-1].index("-threads")], "4")  # the encoder's own limit
        self.assertEqual(len(frame_numbers(out)), 40 * 3)

    def test_rows_that_carry_on_are_one_take(self):
        """Splitting a sentence into two subtitles must not leave a mark in the film."""
        one, meta1 = self.cut("one", "w.mov,1.0,3.0,")
        two, meta2 = self.cut("two", "w.mov,1.0,2.0,前半", "w.mov,2.0,3.0,後半")
        self.assertEqual(meta2["cuts"], [])
        self.assertEqual(samples(one), samples(two))
        self.assertEqual(frame_numbers(one), frame_numbers(two))
        self.assertEqual(len(reel.parse_srt(two.with_suffix(".srt").read_text(encoding="utf-8"))), 2)

    def test_the_sound_does_not_dip_or_click_at_a_cut(self):
        out, meta = self.cut("tone", "w.mov,1.0,2.0,", "w.mov,3.0,4.0,")  # 440 Hz: the same phase at whole seconds
        s, at = samples(out), round(meta["cuts"][0] * 48000)
        steady = max(abs(x) for x in s[at - 24000:at - 12000])
        around = s[at - 2400:at + 2400]
        self.assertLess(max(map(abs, around)), steady * 1.5)
        for k in range(0, 4800, 480):  # every 10 ms
            self.assertGreater(max(map(abs, around[k:k + 480])), steady * 0.7)

    def test_subtitles_end_before_the_next_row_and_never_show_late(self):
        out, _ = self.cut("srt", "w.mov,1.0,1.7,一", "w.mov,2.0,2.7,二", "w.mov,3.0,3.7,三")
        text = out.with_suffix(".srt").read_text(encoding="utf-8")
        times = re.findall(r"\d\d:\d\d:(\d\d),(\d{3})", text)
        self.assertEqual([int(s) * 1000 + int(ms) for s, ms in times], [0, 633, 700, 1333, 1400, 2100])

    def test_subtitles_changed_by_hand_are_kept(self):
        rows = ["w.mov,1.0,2.0,原來的字"]
        out, _ = self.cut("hand", *rows)
        srt = out.with_suffix(".srt")
        self.assertEqual(self.cut("hand", *rows)[1]["warnings"], [])
        srt.write_text(srt.read_text(encoding="utf-8").replace("原來", "改過"), encoding="utf-8")
        self.assertIn("hand.srt.bak", " ".join(self.cut("hand", *rows)[1]["warnings"]))
        self.assertIn("改過", out.with_suffix(".srt.bak").read_text(encoding="utf-8"))
        self.assertIn("原來", srt.read_text(encoding="utf-8"))
        srt.write_text("第二次改", encoding="utf-8")
        self.assertIn("hand.srt.bak2", " ".join(self.cut("hand", *rows)[1]["warnings"]))
        self.assertIn("改過", out.with_suffix(".srt.bak").read_text(encoding="utf-8"))

    def test_cut_list_describes_this_very_file(self):
        out, _ = self.cut("meta", "w.mov,1.0,2.0,一", "w.mov,4.0,5.0,二")
        meta = json.loads(out.with_suffix(".cuts.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["sha256"], hashlib.sha256(out.read_bytes()).hexdigest())
        self.assertEqual((meta["frames"], meta["cuts"], meta["size"]), (60, [1.0], list(SMALL)))
        self.assertNotIn(str(self.tmp), json.dumps(meta["segments"]))

    def test_preview_size_and_names_ffmpeg_could_misread(self):
        shutil.copy(self.tmp / "w.mov", self.tmp / "10:30 訪談's.mov")
        out, _ = self.cut("-預覽 v1:2", "10:30 訪談's.mov,1.0,2.0,", "w.mov,1.0,2.0,", size=reel.SIZES["480x854"])
        self.assertEqual(frame_numbers(out), [*range(30, 60)] * 2)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.tmp)  # as a bare name, "10:30..." would be read as a protocol and "-..." as an option
        self.assertTrue(reel.probe(Path("10:30 訪談's.mov"))["made_by_normalize"])
        video = reel.probe(Path(out.name))["video"]
        self.assertEqual((video["width"], video["height"]), (480, 854))

    def test_framing_past_the_edge_is_reported(self):
        self.assertEqual(self.cut("edge0", "w.mov,1,2,", zoom=1.5, dx=0.1, dy=-0.1)[1]["warnings"], [])
        self.assertIn("--dx 0.4", " ".join(self.cut("edge1", "w.mov,1,2,", zoom=1.5, dx=0.4)[1]["warnings"]))
        for options in ({"zoom": 0.9}, {"zoom": float("nan")}, {"dx": 0.6}, {"crf": 60}):
            with self.subTest(options=options), self.assertRaisesRegex(reel.ReelError, "must be|fractions"):
                self.cut("never", "w.mov,1,2,", **options)

    def test_footage_is_never_written_over(self):
        before = (self.tmp / "w.mov").read_bytes()
        with self.assertRaisesRegex(reel.ReelError, "must be an .mp4"):
            reel.cut(edit(self.tmp / "self.csv", "w.mov,1,2,"), self.tmp / "w.mov")
        os.link(self.tmp / "w.mov", self.tmp / "alias.mp4")
        with self.assertRaisesRegex(reel.ReelError, "also an input"):
            reel.cut(edit(self.tmp / "self.csv", "w.mov,1,2,"), self.tmp / "alias.mp4")
        with self.assertRaisesRegex(reel.ReelError, "also an input"):
            reel.normalize(self.tmp / "raw.mov", self.tmp / "raw.mov")
        shutil.copy(self.tmp / "raw.mov", self.tmp / "phone.mp4")  # Android phones record .mp4
        with self.assertRaisesRegex(reel.ReelError, "may be original footage"):
            reel.cut(edit(self.tmp / "self.csv", "w.mov,1,2,"), self.tmp / "phone.mp4", size=SMALL)
        self.assertEqual((self.tmp / "phone.mp4").read_bytes(), (self.tmp / "raw.mov").read_bytes())
        reel.cut(edit(self.tmp / "self.csv", "w.mov,1,2,"), self.tmp / "phone.mp4", size=SMALL, force=True)
        reel.cut(edit(self.tmp / "self.csv", "w.mov,1,2,"), self.tmp / "phone.mp4", size=SMALL)  # its own film
        shutil.copy(self.tmp / "raw.mov", self.tmp / "other.mov")
        with self.assertRaisesRegex(reel.ReelError, "may be original footage"):
            reel.normalize(self.tmp / "raw.mov", self.tmp / "other.mov")
        self.assertEqual((self.tmp / "other.mov").read_bytes(), (self.tmp / "raw.mov").read_bytes())
        reel.normalize(self.tmp / "raw.mov", self.tmp / "other.mov", force=True)
        reel.normalize(self.tmp / "raw.mov", self.tmp / "other.mov")  # a working file can be made again
        self.assertEqual((self.tmp / "w.mov").read_bytes(), before)

    def test_only_working_files_are_cut(self):
        """A file that merely looks right can have an open GOP, and then wrong pictures come out."""
        looks_right = self.tmp / "looks_right.mov"
        ffmpeg("-i", self.tmp / "w.mov", "-c", "copy", "-map_metadata", "-1", looks_right)
        self.assertEqual(reel.probe(looks_right)["needs_normalize"], [])
        with self.assertRaisesRegex(reel.ReelError, "not made by this version"):
            self.cut("no", "looks_right.mov,1,2,")

    def test_nothing_is_left_behind_when_it_is_stopped(self):
        out = self.tmp / "stopped.mp4"
        out.write_bytes(b"the film from before")
        with self.assertRaises(KeyboardInterrupt), reel.part_file(out) as tmp:
            tmp.write_bytes(b"half a film")
            raise KeyboardInterrupt
        self.assertEqual([p.name for p in self.tmp.iterdir() if "stopped" in p.name], ["stopped.mp4"])
        self.assertEqual(out.read_bytes(), b"the film from before")

    @unittest.skipUnless(hasattr(signal, "SIGHUP"), "no SIGHUP here")
    def test_a_closed_terminal_stops_the_work_cleanly(self):
        big = make(self.tmp / "long.mp4", "testsrc2=s=720x1280:r=30:d={seconds}", TONE, "-c:a", "aac", seconds=30)
        p = subprocess.Popen([sys.executable, reel.__file__, "normalize", big, self.tmp / "hup_w.mov"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_DFL))
        until = time.monotonic() + 20
        while p.poll() is None and not list(self.tmp.glob(".hup_w*")) and time.monotonic() < until:
            time.sleep(0.05)
        p.send_signal(signal.SIGHUP)
        self.assertEqual(p.wait(20), 129)
        self.assertEqual([f.name for f in self.tmp.iterdir() if "hup_w" in f.name], [])


class Sync(MediaCase):
    """The phone's sound may start late or have a hole; the working file and the film must still line up."""

    def check(self, name, sound_filter, ext):
        raw = make(self.tmp / f"{name}.mp4", FLASHES, BEEPS, "-af", sound_filter, "-c:a", "aac")
        work = self.tmp / f"{name}.{ext}"
        reel.normalize(raw, work)
        out, _ = self.cut(f"{name}_{ext}_film", f"{work.name},0,2.8,", f"{work.name},3.2,5.9,")
        late = beep_minus_flash(out)
        self.assertEqual(len(late), 6)
        self.assertLess(max(map(abs, late)), 2.0, f"sound is late by (ms): {late}")

    def test_sound_starts_with_the_picture(self):
        self.check("plain", "anull", "mov")

    def test_sound_starts_late(self):
        self.check("late", "atrim=start=0.25", "mov")
        self.check("late2", "atrim=start=0.04", "mkv")

    def test_sound_has_a_hole(self):
        self.check("hole", "aselect='not(between(t,1.7,2.2))'", "mov")
        self.check("small_hole", "aselect='not(between(t,1.7,1.76))'", "mkv")

    def test_sound_ends_long_before_the_picture(self):
        raw = make(self.tmp / "short.mp4", FLASHES, BEEPS, "-af", "atrim=end=3", "-c:a", "aac")
        reel.normalize(raw, self.tmp / "short.mov")
        out, meta = self.cut("short_film", "short.mov,4.5,5.5,", "short.mov,1,2.5,")
        self.assertAlmostEqual(len(samples(out)), meta["frames"] * 1600, delta=1024)  # AAC packets are 1024 long
        late, = beep_minus_flash(out)  # the flash at 1.5 s; the one at 4.5 s had already begun
        self.assertLess(abs(late), 2.0)


class Normalize(MediaCase):
    def picture(self, name, filters, *options, ext="mp4", size="64x64", **keep):
        ffmpeg("-f", "lavfi", "-i", f"color=0xE0A88A:s={size}:r=30:d=0.4,format=gbrp,"
               f"setparams=range=pc:color_primaries=bt709:color_trc=bt709:colorspace=gbr,{filters}", *options,
               self.tmp / f"{name}.{ext}")
        return self.tmp / f"{name}.{ext}"

    def colour(self, film):
        return tuple(ffmpeg("-i", film, "-vf", "scale=1:1:flags=area:in_color_matrix=bt709:in_range=tv,format=rgb24",
                            "-frames:v", "1", "-f", "rawvideo", "-"))

    def assertSkin(self, got):
        for x, want in zip(got, (0xE0, 0xA8, 0x8A)):
            self.assertLessEqual(abs(x - want), 5, f"{got}")

    def test_colours_survive(self):
        cases = {"709": ("zscale=m=bt709:r=tv,format=yuv420p", []),
                 "601": ("zscale=m=smpte170m:p=smpte170m:r=tv,format=yuv420p", []),
                 "full": ("zscale=m=bt709:r=pc,format=yuvj420p", []),
                 "p3": ("zscale=m=bt709:p=smpte432:r=tv,format=yuv420p", [])}
        for name, (filters, options) in cases.items():
            with self.subTest(source=name):
                src = self.picture(name, filters, "-c:v", "libx264", "-crf", "4", *options)
                r = reel.normalize(src, self.tmp / f"{name}_w.mov")
                self.assertEqual(r["result"]["needs_normalize"], [])
                self.assertSkin(self.colour(self.tmp / f"{name}_w.mov"))

    def test_hdr_is_tone_mapped_and_unclear_colour_is_asked_about(self):
        hlg = "zscale=t=arib-std-b67:p=bt2020:m=bt2020nc:r=tv:npl=203,format=yuv420p10le"
        encode = ["-c:v", "libx264", "-crf", "8"]
        named = self.picture("hlg", hlg, *encode)
        self.assertTrue(reel.probe(named)["video"]["hdr"])
        reel.normalize(named, self.tmp / "hlg_w.mov")
        want = self.colour(self.tmp / "hlg_w.mov")
        self.assertTrue(want[0] > want[1] > want[2])
        unnamed = self.picture("unnamed", hlg + ",setparams=color_trc=unknown", *encode)
        with self.assertRaisesRegex(reel.ReelError, "--transfer hlg"):
            reel.normalize(unnamed, self.tmp / "unnamed_w.mov")
        reel.normalize(unnamed, self.tmp / "unnamed_w.mov", transfer="hlg")
        self.assertEqual(self.colour(self.tmp / "unnamed_w.mov"), want)

    def test_dolby_vision_uses_the_ordinary_picture_inside(self):
        v = {"dolby_vision": True, "color_transfer": "unknown", "color_primaries": "unknown", "color_space": "unknown",
             "pix_fmt": "yuv420p10le", "full_range": False, "avg_frame_rate": "30", "r_frame_rate": "30",
             "pixel_aspect": "1:1", "width": 1080, "height": 1920}
        for base, word in ((1, "tin=smpte2084"), (4, "tin=arib-std-b67"), (2, "format=yuv420p")):
            self.assertIn(word, reel.picture_filters({**v, "dolby_vision_base": base}))
        with self.assertRaisesRegex(reel.ReelError, "Dolby Vision"):
            reel.picture_filters({**v, "dolby_vision_base": 0})

    def test_frames_are_dropped_before_and_repeated_after_the_slow_colour_step(self):
        v = {"dolby_vision": False, "dolby_vision_base": None, "color_transfer": "arib-std-b67", "pixel_aspect": "1:1",
             "color_primaries": "bt2020", "color_space": "bt2020nc", "pix_fmt": "yuv420p10le", "full_range": False,
             "width": 1080, "height": 1920}
        self.assertTrue(reel.picture_filters({**v, "avg_frame_rate": "60", "r_frame_rate": "60"}).startswith("fps=30,"))
        self.assertTrue(reel.picture_filters({**v, "avg_frame_rate": "24", "r_frame_rate": "24"}).endswith(",fps=30"))

    def test_pixels_become_square(self):
        src = self.picture("wide", "setsar=4/3,format=yuv420p", "-c:v", "libx264", size="96x72")
        v = reel.normalize(src, self.tmp / "wide_w.mov")["result"]["video"]
        self.assertEqual((v["width"], v["height"], v["pixel_aspect"]), (128, 72, "1:1"))

    def test_odd_sizes(self):
        ffmpeg("-f", "lavfi", "-i", "testsrc=s=61x81:r=30:d=0.5", "-c:v", "libx264", "-pix_fmt", "yuv444p",
               self.tmp / "odd.mkv")
        v = reel.normalize(self.tmp / "odd.mkv", self.tmp / "odd_w.mov")["result"]["video"]
        self.assertEqual((v["width"], v["height"]), (60, 80))

    def test_cover_picture_is_not_the_film(self):
        ffmpeg("-f", "lavfi", "-i", TONE.format(seconds=1), "-f", "lavfi", "-i", "color=red:s=64x64:r=1:d=1",
               "-map", "0", "-map", "1", "-c:v", "mjpeg", "-frames:v", "1", "-disposition:v:0", "attached_pic",
               self.tmp / "cover.m4a")
        self.assertIn("no video stream", reel.probe(self.tmp / "cover.m4a")["needs_normalize"])
        with self.assertRaisesRegex(reel.ReelError, "no video stream"):
            reel.qc(self.tmp / "cover.m4a")

    def test_second_audio_track_is_reported(self):
        ffmpeg("-f", "lavfi", "-i", "color=gray:s=64x64:r=30:d=1", "-f", "lavfi", "-i", "anullsrc=d=1", "-f", "lavfi",
               "-i", TONE.format(seconds=1), "-map", "0", "-map", "1", "-map", "2", self.tmp / "two.mov")
        self.assertIn("2 audio tracks", " ".join(reel.normalize(self.tmp / "two.mov", self.tmp / "two_w.mov")["warnings"]))

    def test_private_tags_stay_behind(self):
        raw = make(self.tmp / "tags.mov", "color=gray:s=64x64:r=30:d={seconds}", TONE, "-c:a", "aac",
                   "-movflags", "use_metadata_tags", "-metadata", "title=somebody", "-metadata",
                   "com.apple.quicktime.location.ISO6709=+00.0000+000.0000/", "-metadata:s:a", "title=somebody",
                   seconds=1.2)
        self.assertIn("somebody", json.dumps(reel.ffprobe(raw)))
        reel.normalize(raw, self.tmp / "tags_w.mov")
        out, _ = self.cut("tags_film", "tags_w.mov,0,1,")
        for film in (self.tmp / "tags_w.mov", out):
            text = json.dumps(reel.ffprobe(film))
            self.assertNotIn("somebody", text)
            self.assertNotIn("ISO6709", text)

    def test_one_dead_microphone_channel_is_filled(self):
        raw = make(self.tmp / "left.mov", "color=gray:s=64x64:r=30:d={seconds}", TONE, "-af", "pan=stereo|c0=c0",
                   "-c:a", "pcm_s16le", seconds=1.2)
        r = reel.normalize(raw, self.tmp / "left_w.mov")
        self.assertIn("only the left channel", " ".join(r["warnings"]))
        right = ffmpeg("-i", self.tmp / "left_w.mov", "-af", "pan=mono|c0=c1", "-f", "s16le", "-")
        self.assertGreater(max(right), 0)

    def test_doubtful_footage_is_reported(self):
        raw = make(self.tmp / "clip.mov", "testsrc2=s=64x64:r=30:d={seconds}", TONE, "-af", "volume=30dB",
                   "-c:a", "pcm_s16le", seconds=2)
        self.assertIn("clipped", " ".join(reel.normalize(raw, self.tmp / "clip_w.mov")["warnings"]))
        data = bytearray(raw.read_bytes())
        at = data.index(b"mdat") + 2000
        data[at:at + 3000] = bytes(b ^ 0x5a for b in data[at:at + 3000])
        (self.tmp / "hurt.mov").write_bytes(data)
        self.assertIn("damaged", " ".join(reel.normalize(self.tmp / "hurt.mov", self.tmp / "hurt_w.mov")["warnings"]))

    def test_chapters_stay_behind(self):
        (self.tmp / "ch.txt").write_text(";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=900\ntitle=somebody\n")
        raw = make(self.tmp / "ch0.mp4", "color=gray:s=64x64:r=30:d={seconds}", TONE, "-c:a", "aac", seconds=1)
        ffmpeg("-i", raw, "-i", self.tmp / "ch.txt", "-map_chapters", "1", "-c", "copy", self.tmp / "ch.mp4")
        self.assertIn(b"somebody", (self.tmp / "ch.mp4").read_bytes())
        reel.normalize(self.tmp / "ch.mp4", self.tmp / "ch_w.mov")
        self.assertNotIn(b"somebody", (self.tmp / "ch_w.mov").read_bytes())

    def test_dx_moves_the_crop_right(self):
        raw = make(self.tmp / "ramp.mov", "nullsrc=s=180x320:r=30:d={seconds},geq=lum='X':cb=128:cr=128", TONE,
                   "-c:a", "pcm_s16le", seconds=1)
        reel.normalize(raw, self.tmp / "ramp_w.mov")
        middle = [ffmpeg("-i", self.cut(f"dx{k}", "ramp_w.mov,0,1,", zoom=2, dx=dx)[0], "-vf", "scale=1:1:flags=area",
                         "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-")[0]
                  for k, dx in enumerate((-0.2, 0, 0.2))]
        self.assertEqual(middle, sorted(set(middle)))

    def test_transport_stream_timestamps_are_read(self):
        """ffprobe prints a comma after each time in .ts files; without a time the VFR test silently passed."""
        ts = make(self.tmp / "cam.ts", "testsrc2=s=64x64:r=30:d={seconds}", TONE, "-c:a", "aac", seconds=2)
        self.assertIsNotNone(reel.pts_jitter(ts))
        self.assertIn("picture starts at", " ".join(reel.probe(ts)["needs_normalize"]))


if __name__ == "__main__":
    unittest.main()
