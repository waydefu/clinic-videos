"""Does `qc` fail films that are wrong, and pass one that is right? Every film here is made from synthetic media."""
import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from reel_media import SMALL, detail, edit, ffmpeg, make, reel, results

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
# Bursts of noise like syllables over a quiet room; nothing at all from 6.0 to 7.2 s, only the room.
TALK = ("anoisesrc=r=48000:d={seconds}:a=0.4:c=pink:seed=3,highpass=f=300,lowpass=f=5000,"
        "volume='if(between(t,6,7.2),0.004,"
        "if(lt(mod(t,0.5),0.3),1,0.02))':eval=frame,aformat=channel_layouts=stereo")
PICTURE = "testsrc2=s=180x320:r=30:d={seconds},hue=h=20*t"


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg/ffprobe not installed")
class Films(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="reel-test-"))
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        raw = make(cls.tmp / "raw.mov", PICTURE, TALK, "-c:a", "pcm_s16le", seconds=9)
        reel.normalize(raw, cls.tmp / "w.mov")
        cls.good = cls.make_cut("good", "w.mov,0.0,2.4,慢慢吸氣", "w.mov,2.9,5.4,再慢慢吐氣")

    @classmethod
    def make_cut(cls, name, *rows, **options):
        out = cls.tmp / f"{name}.mp4"
        reel.cut(edit(cls.tmp / f"{name}.csv", *rows), out, size=SMALL, loudnorm=True, **options)
        return out

    def qc(self, film, **options):
        near = {k: film.with_suffix(s) for k, s in (("cuts_json", ".cuts.json"), ("srt", ".srt"))}
        return reel.qc(film, **{**{k: p for k, p in near.items() if p.is_file()}, "size": SMALL, **options})

    def damaged(self, name, *options, source=None):
        """The good film run through ffmpeg once more, with the cut list and subtitles of the good one."""
        out = self.tmp / f"{name}.mp4"
        ffmpeg("-i", source or self.good, *options, *([] if "-c" in options else reel.REC709), "-movflags",
               "+faststart", out)
        return reel.qc(out, self.good.with_suffix(".cuts.json"), self.good.with_suffix(".srt"), size=SMALL)

    def assertFails(self, report, *checks):
        got = results(report)
        self.assertEqual([c for c in got if got[c] == "FAIL"], list(checks), json.dumps(report["checks"], indent=1))
        self.assertFalse(report["ok"])

    def test_a_good_film_passes_without_a_warning(self):
        r = self.qc(self.good)
        worse = {c["check"]: c["detail"] for c in r["checks"] if c["result"] != "PASS"}
        self.assertEqual((r["ok"], worse), (True, {}))
        self.assertEqual(r["warnings"], 0)

    def test_silence_at_a_cut_over_room_tone(self):
        """The room is far above digital silence; a fixed -45 dB threshold never fired on real recordings."""
        film = self.make_cut("pause", "w.mov,4.0,6.9,", "w.mov,1.0,3.0,")
        r = self.qc(film)
        self.assertFails(r, "silence_at_cuts")
        self.assertIn("near cut 2.90", detail(r, "silence_at_cuts"))
        self.assertTrue(self.qc(film, allow=["silence_at_cuts"])["ok"])
        self.assertTrue(self.qc(film, min_silence=1.5)["ok"])

    def test_sound_problems(self):
        audio = ["-c:v", "copy", "-c:a", "aac", "-b:a", "128k"]
        r = self.damaged("left", "-af", "pan=stereo|c0=1.414*c0", *audio)
        self.assertEqual(results(r)["channels"], "FAIL")
        r = self.damaged("phase", "-af", "pan=stereo|c0=c0|c1=-1*c0", *audio)
        self.assertEqual(results(r)["channels"], "FAIL")
        # one side dies half-way: over the whole film that looked like a pause
        r = self.damaged("dies", "-filter_complex", "[0:a]channelsplit[l][r];[r]volume=0:enable='gt(t,2.5)'[q];"
                         "[l][q]amerge=2[a]", "-map", "0:v", "-map", "[a]", *audio)
        self.assertEqual(results(r)["channels"], "FAIL")
        r = self.damaged("late", "-itsoffset", "0.3", "-i", str(self.good), "-map", "0:v", "-map", "1:a", *audio)
        self.assertEqual(results(r)["av_sync"], "FAIL")
        r = self.damaged("mute", "-af", "volume=0", *audio)
        self.assertEqual((results(r)["channels"], results(r)["loudness"]), ("FAIL", "FAIL"))
        self.assertIsNone(r["loudness"]["true_peak_dbtp"])
        r = self.damaged("no_sound", "-map", "0:v", "-c", "copy")
        self.assertEqual(results(r)["sound"], "FAIL")

    def test_picture_problems(self):
        x264 = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-c:a", "copy"]
        r = self.damaged("flash", "-vf", "drawbox=c=white:t=fill:enable='eq(n,20)'", *x264)
        self.assertFails(r, "short_shots")
        self.assertIn("1 frame(s) at 0.67s", detail(r, "short_shots"))
        r = self.damaged("strobe", "-vf", "drawbox=c=white:t=fill:enable='between(t,1,2.5)*lt(mod(n,6),3)'", *x264)
        self.assertIn("flashing", [c for c, x in results(r).items() if x == "FAIL"])
        r = self.damaged("freeze", "-vf", "loop=loop=30:size=1:start=20,setpts=N/30/TB,trim=end_frame=134", *x264)
        self.assertEqual(results(r)["frozen_picture"], "WARN")
        r = self.damaged("tail", "-vf", "drawbox=c=black:t=fill:enable='gte(n,144)'", *x264)
        self.assertIn("4.80-4.90s", detail(r, "black_frames"))
        r = self.damaged("black", "-vf", "drawbox=c=black:t=fill:enable='between(t,1,1.5)'", *x264)
        self.assertEqual(results(r)["black_frames"], "WARN")

    def test_file_problems(self):
        x264 = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-c:a", "copy"]
        self.assertFails(self.damaged("turned", "-c", "copy", source=self.rotated()), "spec")
        r = self.damaged("vfr", "-vf", "select='not(between(n,40,49))'", "-fps_mode", "vfr", *x264)
        self.assertIn("constant frame rate", detail(r, "spec"))
        self.assertEqual(results(r)["frames"], "FAIL")
        half = self.tmp / "half.mp4"
        half.write_bytes(self.good.read_bytes()[:self.good.stat().st_size // 2])
        r = reel.qc(half, size=SMALL)
        self.assertEqual((results(r)["decode"], r["ok"]), ("FAIL", False))
        # the good film is untouched, but the cut list no longer belongs to the file
        r = self.damaged("again", *x264)
        self.assertEqual((results(r)["cut_list"], r["ok"]), ("WARN", True))

    def rotated(self):
        out = self.tmp / "rotated.mp4"
        ffmpeg("-display_rotation", "90", "-i", self.good, "-c", "copy", out)
        return out

    def test_a_hole_in_the_sound_is_silence(self):
        """Joining clips can leave a gap that exists only in the timestamps; a player plays it as silence."""
        out = self.tmp / "hole.mp4"
        ffmpeg("-i", self.good, "-c:v", "copy", "-af", "aselect='not(between(t,1.6,2.4))'", "-c:a", "aac", "-b:a", "128k",
               out)
        r = reel.qc(out, self.good.with_suffix(".cuts.json"), size=SMALL)
        self.assertEqual(results(r)["silence_at_cuts"], "FAIL")

    def test_a_cover_picture_in_front_is_not_the_film(self):
        ffmpeg("-f", "lavfi", "-i", "color=red:s=64x64:r=1:d=1", "-frames:v", "1", self.tmp / "cover.jpg")
        ffmpeg("-i", self.good, "-i", self.tmp / "cover.jpg", "-map", "0", "-map", "1", "-c", "copy",
               "-disposition:v:1", "attached_pic", "-movflags", "+faststart", self.tmp / "cover.mp4")
        data = (self.tmp / "cover.mp4").read_bytes()
        moov, udta = data.index(b"moov") - 4, data.index(b"udta") - 4  # move the cover in front of the tracks
        trak, size = data.index(b"trak", moov) - 4, int.from_bytes(data[udta:udta + 4], "big")
        data = data[:trak] + data[udta:udta + size] + data[trak:udta] + data[udta + size:]
        (self.tmp / "cover.mp4").write_bytes(data)
        first = reel.probe(self.tmp / "cover.mp4")["video"]["codec"]
        r = reel.qc(self.tmp / "cover.mp4", self.good.with_suffix(".cuts.json"), size=SMALL)
        self.assertEqual((first, results(r)["frames"]), ("h264", "PASS"))

    def test_edit_mistakes(self):
        film = self.make_cut("twice", "w.mov,0.0,1.225,", "w.mov,3.0,4.225,", "w.mov,0.0,1.225,")
        r = self.qc(film)
        self.assertFails(r, "repeated_shots")
        self.assertIn("rows 1 and 3 share 1.23s", detail(r, "repeated_shots"))
        film.with_suffix(".cuts.json").unlink()
        self.assertIn(results(reel.qc(film, size=SMALL))["cut_list"], "WARN")
        film = self.make_cut("stray", "w.mov,0.0,2.225,", "w.mov,5.0,5.0334,", "w.mov,3.0,5.0,")
        self.assertIn("short_shots", [c for c, x in results(self.qc(film)).items() if x == "FAIL"])

    def test_subtitle_files(self):
        def srt(text, encoding="utf-8"):
            path = self.tmp / "try.srt"
            path.write_bytes(text.encode(encoding))
            return results(self.qc(self.good, srt=path))
        one = "1\n00:00:00,000 --> 00:00:02,000\n{}\n\n"
        self.assertEqual(srt(one.format("慢慢吸氣"))["subtitles"], "PASS")
        self.assertEqual(srt(one.format("慢慢吸氣").replace("\n", "\r\n"))["subtitles"], "PASS")
        self.assertEqual(srt("")["subtitles"], "PASS")
        self.assertEqual(srt("文字\n沒有時間\n")["subtitles"], "FAIL")
        self.assertEqual(srt(one.format("上行\n\n下行"))["subtitles"], "FAIL")
        self.assertEqual(srt(one.format("慢慢吸氣").replace("02,000", "09,000"))["subtitles"], "FAIL")
        self.assertEqual(srt(one.format("一" * 14 + "\n" + "二" * 14))["subtitle_timing"], "FAIL")
        self.assertEqual(srt(one.format("慢慢吸氣。"))["subtitle_style"], "FAIL")
        for encoding in ("utf-16", "cp950"):
            with self.subTest(encoding=encoding), self.assertRaisesRegex(reel.ReelError, "not UTF-8"):
                srt(one.format("慢慢吸氣"), encoding)

    def test_limits_are_the_documented_ones(self):
        self.assertEqual((reel.LOUD_I, reel.LOUD_TOL, reel.LOUD_TP), (-15.0, 0.5, -1.0))

    def test_wrong_format(self):
        x264 = ["-c:v", "libx264", "-preset", "ultrafast"]
        for name, options, word in (
                ("mono", ["-c:v", "copy", "-c:a", "aac", "-ac", "1"], "audio"),
                ("untagged", [*x264, "-c:a", "copy", "-colorspace", "smpte170m"], "color"),
                ("p422", [*x264, "-pix_fmt", "yuv422p", "-c:a", "copy"], "pix_fmt"),
                ("wide", [*x264, "-vf", "setsar=4/3", "-c:a", "copy"], "sar"),
                ("mpeg4", ["-c:v", "mpeg4", "-q:v", "2", "-c:a", "copy"], "codec")):
            out = self.tmp / f"{name}.mp4"
            ffmpeg("-i", self.good, *reel.REC709, *options, "-movflags", "+faststart", out)
            with self.subTest(name):
                self.assertIn(word, detail(self.qc(out), "spec").partition("wrong: ")[2])

    def test_reminders(self):
        def warns(film, check, **options):
            self.assertEqual(results(self.qc(film, **options)).get(check), "WARN", check)
        audio = ["-c:v", "copy", "-c:a", "aac", "-b:a", "128k"]
        ffmpeg("-i", self.good, "-c", "copy", "-t", "2.5", self.tmp / "index.mp4")
        text = detail(self.qc(self.tmp / "index.mp4"), "upload")
        self.assertIn("index at the end", text)
        self.assertIn("3 s to 15 min", text)
        warns(self.tmp / "index.mp4", "upload")
        self.assertEqual(results(self.damaged("side", "-af", "pan=stereo|c0=c0|c1=0.4*c1", *audio))["channels"], "WARN")
        self.assertEqual(results(self.damaged("loud", "-af", "volume=12dB", *audio))["true_peak"], "FAIL")
        r, levels = reel.Report([]), [-20.0] * 100 + [-36.0] * 50 + [-20.0] * 100  # a word is gone, music goes on
        reel.check_sound(r, {"integrated_lufs": -15.0, "true_peak_dbtp": -2.0, "left": levels, "right": levels,
                             "mono": levels}, {"cuts": [2.0]}, 5.0, 0.6, 20.0, 0.5)
        self.assertIn("only background", detail({"checks": r.checks}, "silence_at_cuts"))
        warns(self.make_cut("dead_air", "w.mov,3.0,8.0,"), "silence_elsewhere")
        warns(self.make_cut("syllable", "w.mov,0.0,2.1,", "w.mov,3.1,5.0,"), "cuts_on_speech")
        warns(self.make_cut("three", "w.mov,0.0,2.4,", "w.mov,5.0,5.1,", "w.mov,2.9,4.4,"), "short_shots")
        film = self.make_cut("same", "w.mov,0.0,2.0,", "w.mov,3.0,5.0,", "w.mov,0.0,2.0,")
        film.with_suffix(".cuts.json").unlink()
        warns(film, "repeated_shots")
        meta = json.loads(self.good.with_suffix(".cuts.json").read_text(encoding="utf-8"))
        meta["loudnorm"]["normalization_type"] = "dynamic"
        (self.tmp / "dyn.json").write_text(json.dumps(meta))
        warns(self.good, "loudnorm_mode", cuts_json=self.tmp / "dyn.json")
        (self.tmp / "overlap.srt").write_text("1\n00:00:00,000 --> 00:00:02,000\n一\n\n2\n00:00:01,000 --> 00:00:03,000\n二\n",
                                              encoding="utf-8")
        self.assertIn("overlaps", detail(self.qc(self.good, srt=self.tmp / "overlap.srt"), "subtitles"))

    def test_command_line(self):
        def run(*args):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = reel.main(["qc", *map(str, args)])
            return code, out.getvalue(), err.getvalue()
        code, out, _ = run(self.good)  # the cut list and the subtitles next to the film are found
        self.assertEqual((code, "NOT CHECKED" in out, "QC: PASS" in out), (0, False, True))
        self.assertIn("a machine cannot tell", out)
        code, out, _ = run(self.good, "--json")
        self.assertEqual(json.loads(out)["file"], str(self.good))
        self.assertEqual(run(self.good, "--size", "1080x1920")[0], 1)
        for option in ("--cuts", "--srt"):
            code, _, err = run(self.good, option, self.tmp / "gone")
            self.assertEqual((code, "file not found" in err), (2, True))
        broken = self.tmp / "broken.cuts.json"
        for text in ("{}", "[1]", "not json", '{"frames": 3, "cuts": ["a"]}'):
            broken.write_text(text)
            code, _, err = run(self.good, "--cuts", broken)
            self.assertEqual((code, "not a cut list" in err), (2, True), text)


if __name__ == "__main__":
    unittest.main()
