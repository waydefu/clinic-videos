"""Synthetic media for the reel tests, and ways to measure a film without trusting reel itself."""
import array
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import reel  # noqa: E402

SMALL = (180, 320)
# Eight bars at the top carry the frame number in binary; the moving pattern below makes the encoder use references.
NUMBERS = (f"nullsrc=s={SMALL[0]}x{SMALL[1]}:r=30:d={{seconds}},geq=lum='if(lt(Y,64),"
           "if(mod(floor(N/pow(2,floor(X*8/W))),2),200,40),100+50*sin((X+N*3)/9)*cos(Y/17+N/5))':cb=128:cr=128")
# A white flash and a beep start together at 0.5, 1.5, 2.5 ... seconds.
FLASHES = ("color=black:s=180x320:r=30:d={seconds},"
           "drawbox=c=white:t=fill:enable='lt(mod(t+0.5,1),0.05)'")
BEEPS = ("aevalsrc='if(lt(mod(t+0.5\\,1)\\,0.05)\\,0.5*sin(2*PI*1000*t)\\,0.0005*sin(2*PI*200*t))'"
         ":s=48000:d={seconds}")


def ffmpeg(*args) -> bytes:
    p = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-y", *map(str, args)],
                       capture_output=True, timeout=60)
    if p.returncode:
        raise AssertionError(p.stderr.decode("utf-8", "replace")[-2000:])
    return p.stdout


def make(path: Path, picture: str, sound: str | None, *options, seconds: float = 6) -> Path:
    inputs = [x for g in (picture, sound) if g for x in ("-f", "lavfi", "-i", g.format(seconds=seconds))]
    ffmpeg(*inputs, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", *options, path)
    return path


def edit(path: Path, *rows: str, header: str = "source,in,out,subtitle") -> Path:
    path.write_text("\n".join([header, *rows]) + "\n", encoding="utf-8")
    return path


def frame_numbers(film: Path) -> list[int]:
    """Which source frame every frame of the film shows."""
    grey = ffmpeg("-i", film, "-vf", "scale=8:10:flags=area", "-f", "rawvideo", "-pix_fmt", "gray", "-")
    return [sum((grey[i + bit] > 120) << bit for bit in range(8)) for i in range(0, len(grey), 80)]


def samples(film: Path, *filters: str) -> array.array:
    return array.array("h", ffmpeg("-i", film, "-map", "0:a:0", "-ac", "1", "-ar", "48000",
                                   *(["-af", ",".join(filters)] if filters else []), "-f", "s16le", "-"))


def beep_minus_flash(film: Path) -> list[float]:
    """Milliseconds by which the sound is late, at every flash. 0 = in sync."""
    grey = ffmpeg("-i", film, "-vf", "scale=2:2", "-f", "rawvideo", "-pix_fmt", "gray", "-")[::4]
    flashes = [k / 30 for k in range(1, len(grey)) if grey[k] > 120 >= grey[k - 1]]
    beeps, last = [], -48000
    for k, x in enumerate(samples(film, "highpass=f=600")):
        if abs(x) > 1500:
            if k - last > 9600:
                beeps.append(k / 48000)
            last = k
    return [round(min((b - f for b in beeps), key=abs, default=9) * 1000, 1) for f in flashes]


def results(report: dict) -> dict[str, str]:
    return {c["check"]: c["result"] for c in report["checks"]}


def detail(report: dict, check: str) -> str:
    return next(c["detail"] for c in report["checks"] if c["check"] == check)
