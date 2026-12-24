"""Tests for tools/reel.py itself: reading times and files, `probe`, `normalize`. Synthetic media only, never real footage."""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from reel_media import ffmpeg, make, reel

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
TONE = "sine=f=440:r=48000:d={seconds}"


class PureFunctions(unittest.TestCase):
    def test_describe_phone_hdr_rotated_vfr(self):
        j = {"format": {"duration": "12.5"}, "streams": [
            {"codec_type": "video", "codec_name": "hevc", "width": 1920, "height": 1080,
             "pix_fmt": "yuv420p10le", "r_frame_rate": "30/1", "avg_frame_rate": "2997/100",
             "color_transfer": "arib-std-b67", "color_primaries": "bt2020",
             "side_data_list": [{"side_data_type": "Display Matrix", "rotation": -90}]},
            {"codec_type": "audio", "codec_name": "aac", "sample_rate": "44100", "channels": 1}]}
        d = reel.describe(j, "phone.mov")
        v = d["video"]
        self.assertEqual((v["width"], v["height"], v["rotation"]), (1080, 1920, -90))
        self.assertTrue(v["hdr"] and v["ten_bit"] and v["vfr"])
        text = "; ".join(d["needs_normalize"])
        for word in ("variable frame rate", "rotation -90", "HDR (arib-std-b67)", "yuv420p10le",
                     "48 kHz stereo"):
            self.assertIn(word, text)

    def test_describe_working_file_is_clean(self):
        j = {"format": {"duration": "3"}, "streams": [
            {"codec_type": "video", "codec_name": "h264", "width": 1080, "height": 1920, "pix_fmt": "yuv420p",
             "r_frame_rate": "30/1", "avg_frame_rate": "30/1", "color_transfer": "bt709"},
            {"codec_type": "audio", "codec_name": "pcm_s16le", "sample_rate": "48000", "channels": 2}]}
        self.assertEqual(reel.describe(j)["needs_normalize"], [])

    def test_packet_jitter_overrides_frame_rate_guess(self):
        j = {"format": {"duration": "3"}, "streams": [
            {"codec_type": "video", "codec_name": "h264", "width": 1080, "height": 1920, "pix_fmt": "yuv420p",
             "r_frame_rate": "30/1", "avg_frame_rate": "30/1", "color_transfer": "bt709",
             "side_data_list": [{"side_data_type": "DOVI configuration record", "dv_profile": 8}]}]}
        self.assertFalse(reel.describe(j, jitter=0.001)["video"]["vfr"])
        d = reel.describe(j, jitter=0.05)
        self.assertTrue(d["video"]["vfr"] and d["video"]["dolby_vision"] and d["video"]["hdr"])

    def test_parse_time(self):
        self.assertEqual(reel.parse_time("4.5"), 4.5)
        self.assertEqual(reel.parse_time("01:11.2"), 71.2)
        self.assertEqual(reel.parse_time("1:02:03.5"), 3723.5)
        for bad in ("1m2s", "1:75", "1:60:00", "", "-1", "1e3", "1,5"):
            with self.subTest(bad=bad), self.assertRaises(reel.ReelError):
                reel.parse_time(bad)

    def test_srt(self):
        cues = reel.parse_srt("1\n00:00:01,000 --> 00:00:02,500\n第一行\n第二行\n\n")
        self.assertEqual((cues[0]["start"], cues[0]["end"], len(cues[0]["lines"])), (1.0, 2.5, 2))
        self.assertEqual(reel.fmt_srt_time(3723.5), "01:02:03,500")
        self.assertEqual(reel.fmt_srt_time(41 / 30), "00:00:01,366")  # rounding up would show the old line one frame on

    def test_missing_program_and_killed_program_are_explained(self):
        with self.assertRaisesRegex(reel.ReelError, "not found; install it"):
            reel.run(["no-such-program-here"])
        with self.assertRaisesRegex(reel.ReelError, "memory ran out"):
            reel.run([sys.executable, "-c", "import os; os.kill(os.getpid(), 9)"])

    def test_a_bug_in_reel_is_not_reported_as_a_failed_film(self):
        code = "import runpy, sys, reel; sys.argv = ['reel', 'probe', 'x']; import pathlib; " \
               "pathlib.Path.is_file = None; runpy.run_path(reel.__file__, run_name='__main__')"
        p = subprocess.run([sys.executable, "-c", code], cwd=Path(reel.__file__).parent, capture_output=True, text=True)
        self.assertEqual(p.returncode, 3, p.stderr)


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg/ffprobe not installed")
class MediaCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="reel-test-"))
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)


class Files(MediaCase):
    def test_footage_is_never_written_over(self):
        raw = make(self.tmp / "raw.mov", "testsrc2=s=64x64:r=30:d={seconds}", TONE, "-c:a", "pcm_s16le", seconds=1)
        before = raw.read_bytes()
        os.link(raw, self.tmp / "alias.mov")
        for same in (raw, self.tmp / "alias.mov"):
            with self.assertRaisesRegex(reel.ReelError, "also an input"):
                reel.normalize(raw, same)
        other = shutil.copy(raw, self.tmp / "other.mov")
        with self.assertRaisesRegex(reel.ReelError, "may be original footage"):
            reel.normalize(raw, other)
        self.assertEqual(other.read_bytes(), before)
        reel.normalize(raw, other, force=True)
        reel.normalize(raw, other)  # a working file can be made again
        self.assertEqual(raw.read_bytes(), before)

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
        big = make(self.tmp / "long.mp4", "testsrc2=s=720x1280:r=30:d={seconds}", TONE, "-c:a", "aac", seconds=12)
        p = subprocess.Popen([sys.executable, reel.__file__, "normalize", big, self.tmp / "hup_w.mov"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_DFL))
        until = time.monotonic() + 20
        while p.poll() is None and not list(self.tmp.glob(".hup_w*")) and time.monotonic() < until:
            time.sleep(0.05)
        p.send_signal(signal.SIGHUP)
        self.assertEqual(p.wait(20), 129)
        self.assertEqual([f.name for f in self.tmp.iterdir() if "hup_w" in f.name], [])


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

    def test_normalize_makes_a_working_file(self):
        raw = make(self.tmp / "raw.mp4", "testsrc2=s=640x360:r=25:d={seconds}", "sine=f=440:r=44100:d={seconds}", "-c:a", "aac", seconds=2)
        self.assertIn("frame rate 25.000 is not 30", "; ".join(reel.probe(raw)["needs_normalize"]))
        reel.normalize(raw, self.tmp / "work.mov")
        info = reel.probe(self.tmp / "work.mov")
        self.assertEqual((info["needs_normalize"], info["made_by_normalize"], info["video"]["vfr"]), ([], True, False))

    def test_vfr_file_is_detected(self):
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x240:r=30:d=3", "-vf", "select='not(between(n,30,39))'", "-fps_mode", "vfr",
               "-c:v", "libx264", "-preset", "ultrafast", self.tmp / "vfr.mkv")
        self.assertTrue(reel.probe(self.tmp / "vfr.mkv")["video"]["vfr"])

    def test_qc_without_video_is_an_input_error(self):
        ffmpeg("-f", "lavfi", "-i", "sine=f=440:d=1", "-c:a", "aac", self.tmp / "aonly.m4a")
        self.assertEqual(reel.main(["qc", str(self.tmp / "aonly.m4a")]), 2)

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
        text = json.dumps(reel.ffprobe(self.tmp / "tags_w.mov"))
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

    def test_transport_stream_timestamps_are_read(self):
        """ffprobe prints a comma after each time in .ts files; without a time the VFR test silently passed."""
        ts = make(self.tmp / "cam.ts", "testsrc2=s=64x64:r=30:d={seconds}", TONE, "-c:a", "aac", seconds=2)
        self.assertIsNotNone(reel.pts_jitter(ts))
        self.assertIn("picture starts at", " ".join(reel.probe(ts)["needs_normalize"]))


if __name__ == "__main__":
    unittest.main()
