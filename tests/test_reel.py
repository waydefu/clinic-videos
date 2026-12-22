"""Tests for tools/reel.py on synthetic media only (never real footage).

The source clip is 640x360 at 25 fps with a 440 Hz tone that goes silent between 4.0 s and 5.0 s,
so one edit can avoid the gap and another can put it right on a cut.
"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import reel  # noqa: E402

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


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
class Pipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="reel-test-"))
        cls.raw = cls.tmp / "raw.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-y",
                        "-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=8",
                        "-f", "lavfi", "-i", "sine=f=440:r=44100:d=8",
                        "-af", "volume='if(between(t,4,5),0,0.5)':eval=frame",
                        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-shortest", str(cls.raw)], check=True)
        cls.work = cls.tmp / "work.mov"
        reel.normalize(cls.raw, cls.work)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def edit(self, name, rows, header="source,in,out,subtitle"):
        p = self.tmp / name
        p.write_text(header + "\n" + "\n".join(rows) + "\n", encoding="utf-8")
        return p

    def test_normalize_makes_a_working_file(self):
        self.assertIn("frame rate 25.000 is not 30", "; ".join(reel.probe(self.raw)["needs_normalize"]))
        self.assertEqual(reel.probe(self.work)["needs_normalize"], [])

    def test_cut_then_qc_passes(self):
        e = self.edit("good.csv", ["work.mov,0.5,2.0,第一句", "work.mov,00:02.5,00:03.9,第二句｜換行",
                                   "work.mov,5.3,7.0,"])
        out = self.tmp / "good.mp4"
        meta = reel.cut(e, out, zoom=1.2, loudnorm=True)
        self.assertEqual(meta["frames"], 45 + 42 + 51)
        self.assertEqual(meta["loudnorm"]["normalization_type"], "linear")
        self.assertEqual(meta["cuts"], [1.5, 2.9])
        cues = reel.parse_srt(out.with_suffix(".srt").read_text(encoding="utf-8"))
        self.assertEqual([c["lines"] for c in cues], [["第一句"], ["第二句", "換行"]])
        self.assertAlmostEqual(cues[1]["start"], 1.5)
        r = reel.qc(out, out.with_suffix(".cuts.json"), out.with_suffix(".srt"))
        self.assertTrue(r["ok"], json.dumps(r["checks"], ensure_ascii=False))

    def test_qc_fails_on_silence_at_a_cut(self):
        e = self.edit("gap.csv", ["work.mov,3.0,4.8,", "work.mov,6.0,7.0,"])
        out = self.tmp / "gap.mp4"
        reel.cut(e, out, loudnorm=True)
        r = reel.qc(out, out.with_suffix(".cuts.json"))
        got = {c["check"]: c["result"] for c in r["checks"]}
        self.assertEqual(got["silence_at_cuts"], "FAIL")
        self.assertFalse(r["ok"])

    def test_qc_fails_without_loudness_and_on_long_subtitles(self):
        e = self.edit("loud.csv", ["work.mov,0.5,2.0,這一行字幕明顯太長了放不進手機畫面的寬度"])
        out = self.tmp / "loud.mp4"
        reel.cut(e, out)
        got = {c["check"]: c["result"] for c in reel.qc(out, out.with_suffix(".cuts.json"),
                                                        out.with_suffix(".srt"))["checks"]}
        self.assertEqual(got["loudness"], "FAIL")
        self.assertEqual(got["subtitles"], "FAIL")
        self.assertEqual(got["spec"], "PASS")

    def test_vfr_file_is_detected(self):
        vfr = self.tmp / "vfr.mkv"
        subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-y", "-f", "lavfi",
                        "-i", "testsrc2=s=320x240:r=30:d=3", "-vf", "select='not(between(n,30,39))'",
                        "-fps_mode", "vfr", "-c:v", "libx264", "-preset", "ultrafast", str(vfr)], check=True)
        self.assertTrue(reel.probe(vfr)["video"]["vfr"])
        self.assertFalse(reel.probe(self.work)["video"]["vfr"])

    def test_2k_size(self):
        e = self.edit("two_k.csv", ["work.mov,0.5,1.5,"])
        out = self.tmp / "two_k.mp4"
        meta = reel.cut(e, out, size=(1440, 2560), loudnorm=True)
        self.assertEqual(meta["size"], [1440, 2560])
        got = {c["check"]: c["result"] for c in reel.qc(out, out.with_suffix(".cuts.json"))["checks"]}
        self.assertEqual(got["spec"], "PASS")

    def test_edit_list_errors(self):
        cases = [(["work.mov,2.0,1.0,"], "must be after"),
                 (["raw.mp4,0,1,"], "reel normalize"),
                 (["work.mov,0,99,"], "past the end"),
                 (["missing.mov,0,1,"], "file not found")]
        for rows, msg in cases:
            with self.subTest(msg=msg), self.assertRaisesRegex(reel.ReelError, msg):
                reel.load_edit(self.edit("bad.csv", rows))
        # a comma or a quote in a subtitle must not cut the text short or swallow the next row
        for rows, msg in ((["work.mov,0,1,吸氣,吐氣"], "more values than columns"),
                          (['work.mov,0,1,"吸氣', "work.mov,1,2,吐氣"], "double quote"),
                          (["work.mov,0:75,1:20,"], "go up to 59")):
            with self.subTest(msg=msg), self.assertRaisesRegex(reel.ReelError, msg):
                reel.load_edit(self.edit("text.csv", rows))
        with self.assertRaisesRegex(reel.ReelError, "missing column"):
            reel.load_edit(self.edit("nocol.csv", ["work.mov,0"], header="source,in"))
        with self.assertRaisesRegex(reel.ReelError, "appear twice"):
            reel.load_edit(self.edit("twice.csv", ["work.mov,0,1,一,二"], header="source,in,out,subtitle,subtitle"))
        with self.assertRaisesRegex(reel.ReelError, "no value for out"):
            reel.load_edit(self.edit("short.csv", ["work.mov,1"]))
        big5 = self.tmp / "big5.csv"
        big5.write_bytes("source,in,out,subtitle\nwork.mov,0,1,呼吸\n".encode("cp950"))
        with self.assertRaisesRegex(reel.ReelError, "not UTF-8"):
            reel.load_edit(big5)

    def test_edit_list_as_spreadsheets_write_it(self):
        p = self.tmp / "sheet.csv"
        p.write_bytes("\ufeff Source ,In,OUT,Note,subtitle\r\nwork.mov,0,1,,\"一,二\"\r\n,,,,\r\nwork.mov,1:01,1:02,,\r\n"
                      .encode())
        with self.assertRaisesRegex(reel.ReelError, r"sheet.csv:4: .*past the end"):  # the line, not the row number
            reel.load_edit(p)
        p.write_bytes(p.read_bytes().replace(b"1:01,1:02", b"2,3"))
        self.assertEqual([(s["line"], s["frames"], s["subtitle"]) for s in reel.load_edit(p)],
                         [(2, 30, "一,二"), (4, 30, "")])

    def test_each_end_rounds_to_its_own_frame(self):
        segs = reel.load_edit(self.edit("round.csv", ["work.mov,0.05,0.50,", "work.mov,1.0167,2.0167,"]))
        # 0.05 s is frame 1.5 -> 2 and 0.50 s is frame 15: 13 frames ending exactly at 0.5 s
        self.assertEqual([(round(s["in"] * 30), s["frames"]) for s in segs], [(2, 13), (31, 30)])

    def test_out_is_checked_against_the_picture_not_the_file(self):
        for ext in ("mov", "mkv"):  # Matroska has no stream duration, only a DURATION tag
            with self.subTest(ext=ext):
                longa = self.tmp / f"longa.{ext}"
                subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-y",
                                "-f", "lavfi", "-i", "testsrc2=s=320x240:r=30:d=3",
                                "-f", "lavfi", "-i", "sine=f=440:r=48000:d=4",
                                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-g", "30",
                                "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                                "-metadata", f"comment={reel.WORK_MARK}",
                                "-c:a", "pcm_s16le", "-ac", "2", str(longa)], check=True)
                info = reel.probe(longa)
                self.assertEqual(info["needs_normalize"], [])
                self.assertAlmostEqual(info["video"]["duration"], 3.0, places=2)
                with self.assertRaisesRegex(reel.ReelError, "past the end of the picture"):
                    reel.load_edit(self.edit(f"longa_{ext}.csv", [f"longa.{ext},2.5,3.6,"]))

    def test_loudnorm_on_a_silent_cut_is_an_input_error(self):
        mute = self.tmp / "mute.mov"
        subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-y", "-f", "lavfi",
                        "-i", "testsrc2=s=320x240:r=30:d=2", "-c:v", "libx264", "-preset", "ultrafast",
                        "-pix_fmt", "yuv420p", str(self.tmp / "mute_raw.mp4")], check=True)
        reel.normalize(self.tmp / "mute_raw.mp4", mute)  # adds a silent track
        with self.assertRaisesRegex(reel.ReelError, "the cut is silent"):
            reel.cut(self.edit("mute.csv", ["mute.mov,0,1.5,"]), self.tmp / "mute.mp4", loudnorm=True)

    def test_loudnorm_threshold_at_its_default_stays_linear(self):
        real = reel.measure_loudness

        def at_default(segs):  # loudnorm reads measured_thresh=-70 as "not given"
            return {**real(segs), "input_thresh": "-70.00"}
        with mock.patch.object(reel, "measure_loudness", at_default):
            # 3 s or longer: loudnorm runs anything shorter in linear mode whatever it is given
            meta = reel.cut(self.edit("thr.csv", ["work.mov,0.0,3.9,"]), self.tmp / "thr.mp4", loudnorm=True)
        self.assertEqual(meta["loudnorm"]["normalization_type"], "linear")

    def test_qc_without_video_is_an_input_error(self):
        wav = self.tmp / "aonly.m4a"
        subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-y", "-f", "lavfi",
                        "-i", "sine=f=440:d=1", "-c:a", "aac", str(wav)], check=True)
        self.assertEqual(reel.main(["qc", str(wav)]), 2)

    def test_cli_exit_codes(self):
        self.assertEqual(reel.main(["cut", str(self.edit("e.csv", ["work.mov,2,1,"])),
                                    "-o", str(self.tmp / "x.mp4")]), 2)


if __name__ == "__main__":
    unittest.main()
