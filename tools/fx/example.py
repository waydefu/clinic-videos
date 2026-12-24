#!/usr/bin/env python3
"""A short film that uses everything once, with a drawn person instead of footage. Copy it to cases/案名/fx/v1.py and change it.

Run it in the folder of the case (for a try: in an empty folder), with the Python of tools/fx/setup.py:
  example.py make                 stand-in footage and captions; a real film has its own, so leave this part out
  example.py rough                a rough cut before anything is drawn, to hear the joints: timeline.rough.v01.json for `reel render`
  example.py look [second ...]    single frames on one sheet: look.jpg
  example.py film [from-to ...]   draw the film and write timeline.v01.json for `reel render`; with seconds: draw only these again
  example.py edit                 after a change of music, sounds or levels only: write timeline.v01.json again
FX_FONT names the font file (one that has Chinese characters).
"""
import os
import sys
from pathlib import Path

REPO = next(p for p in Path(__file__).resolve().parents if (p / "tools/fx/film.py").is_file())
sys.path.insert(0, str(REPO / "tools/fx"))
import sounds
from film import *
from scenes import *

FONT = os.environ.get("FX_FONT", "fonts/bold.otf")
BAND = "#8DB091"
# One design for the whole film: warm and bright for jokes and questions, light and calm for facts. A sad story uses only the calm ones.
S = Style(FONT, ink="#1F4A38", paper="#FFF3DF", key="#F95F3E", top=150, bottom=1620, grounds={
    "joke": ("#FF6F4E", "#F95F3E", "rays"), "ask": ("#FFD154", "#FFC63A", "rays"), "fact": ("#FFF3DF", "#FBE8CB", "dots"), "calm": ("#BFE6E0", "#AEDDD6", "dots")})
TALK = Footage("work/fx/talk")  # made by prepare.py: every frame, and who is the person in it
VERSION, CHANGES = 1, []  # the next version: a copy of this file as v2.py with 2 here, and what is different; the first one stays as it was
FILM, SHOWN = f"work/fx/v{VERSION}.mov", f"work/fx/v{VERSION}.shown.json"


def alarm(c, at):
    """A scene of your own is a function like this one: strokes fly out at the word."""
    burst(c, 540, S.y(.42), since(at, said=3.4) / .3, "#FFD154", S.ink, r=520)


def end(c, at):
    c[:] = flat(S.paper)
    word("完", FONT, 300, S.ink).draw(c, 540, 900, one_by_one(at.u, 0))


# ---------------------------------------------------------------- the film: what is heard, for how long, what is seen, why

film = Film(speed=1.25)
film.say("cover", "talk", .2, .9, S.cover(TALK, "睡過頭", said=(.26, .45, .64)), why="封面：他本人，一行直排大字，由他自己說出來", section="hook")
film.say("three", "talk", .9, 2.6, S.full(TALK), why="開頭就說發生了什麼事", section="hook", fresh=True)
film.hold("stop", 2.6, S.stop(TALK, 2.4, "範例名字條"), why="定格：把他剪下來，名字條寫主題", section="hook", fresh=True)
film.hold("q1", 2.4, S.ask("你也*聽不到*", "鬧鐘嗎？"), why="問觀眾同一件事", whip=(190, 0))
film.say("deaf", "talk", 2.7, 3.8, layers(S.voice(TALK, louder=3.3), alarm), why="他沒聽到", whip=(190, 0))
film.hold("ring", 1.2, why="讓觀眾看完聲音的圖", rate=.3)
film.say("no", "talk", 4.0, 6.8, S.cutout(TALK, "joke", trail=("#BFE6E0", "#FFD154")), why="被問有沒有遲到")
film.hold("pages", 4.6, S.pages(("第一次", "響了"), ("第二次", "響了"), ("第三次", "響到", "沒電"), closing="三次都*沒醒*"), why="三次鬧鐘排在一起看", fresh=True, whip=(0, 150))
film.say("off", "talk", 7.0, 8.6, S.steps(TALK, "先請假"), why="答案")
film.hold("rest", .6, why="說完停一下", rate=.3)
film.hold("end", 2.2, end, why="片尾", section="cta", bare=True, melt=.6)
if Path("captions.csv").is_file():
    film.captions("captions.csv")


def top(c, at):
    """What lies over every picture: here two plain banners, then the captions."""
    c[:S.top] = c[S.bottom:] = bgr(BAND)
    word("範例影片", FONT, 60).draw(c, 540, 78)
    if at.id != "cover":  # its big letters are the words he says
        film.roll(c, at.t, FONT, y=S.y(.83))


def scene(t, f):
    """Drawing runs in several processes, so this has to be a plain function of the file."""
    return film.frame(f, top)


SAID = ((.2, .9, "睡過頭", "say"), (.9, 2.6, "今天早上鬧鐘響了*三次*", "say"), (2.7, 3.8, "我一次都沒聽到", "say"),
        (4.0, 5.2, "訪問者：所以你*遲到*了？", "ask"), (5.2, 6.8, "*沒有沒有*", "say"), (7.0, 8.6, "我前一天就先*請假*了", "say"))


def stand_in(f):
    """One frame of a drawn person who opens and shuts his mouth, and the matte that prepare.py would find."""
    t, he = f / FPS, np.zeros((H // 2, W // 2, 4), np.float32)
    x, speaks = 540 + 8 * math.sin(2 * t), any(a <= t < b for a, b, _, who in SAID if who == "say")
    for s, px, py, sy in ((rounded(700, 900, 220, "#5B7F95"), 540, 1500, 1), (rounded(130, 200, 40, "#C99E79"), 540, 1020, 1), (disc(flat("#D9B08C", 8, 8), 150), x, 860, 1),
                          (disc(flat("#7A3B34", 8, 8), 34), x, 925, .25 + .75 * abs(math.sin(14 * t)) * speaks), (disc(flat("#2B2B2B", 8, 8), 13), x - 55, 835, 1),
                          (disc(flat("#2B2B2B", 8, 8), 13), x + 55, 835, 1)):
        put(he, s, px / 2, py / 2, .5, sy=sy)
    room = over(gradient([(0, "#E9E4DA"), (1, "#CFC7B8")], w=W // 2, h=H // 2), he)
    for name, picture_ in ((f"{f:06d}.jpg", room), (f"a_{f:06d}.png", he[..., 3])):
        cv2.imwrite(f"work/fx/talk/{name}", cv2.resize((picture_ * 255).astype(np.uint8), (W, H)))


def make(n=9 * FPS):
    """Stand-in footage with a hum instead of a voice, its caption table, a song and a brand file."""
    for folder in ("src", "out", "work/fx/talk"):
        Path(folder).mkdir(parents=True, exist_ok=True)
    Path("captions.csv").write_text("src,in,out,text,style\n" + "".join(f"talk,{a},{b},{x},{who}\n" for a, b, x, who in SAID), encoding="utf-8")
    with ProcessPoolExecutor() as pool:
        list(pool.map(stand_in, range(n), chunksize=10))

    def chord(t, *notes):
        return sum(np.sin(2 * np.pi * hz * k * t) / k ** 2 for hz in notes for k in (1, 2, 3))
    t = np.arange(48000 * n // FPS) / 48000
    loud = sum(((t >= a + .06) & (t < b - .06)) * (.5 if who == "say" else .25) for a, b, _, who in SAID) * np.abs(np.sin(14 * t)) ** .5
    sounds.save(Path("src/talk.wav"), loud * chord(t, 140, 280, 560) + .004 * np.random.default_rng(1).normal(0, 1, len(t)), .2)
    t = np.arange(48000 * 24) / 48000
    beat = t % .5
    sounds.save(Path("src/song.wav"), sum(((t // 2) % 4 == i) * chord(beat, *notes) for i, notes in enumerate(((262, 330, 392), (220, 262, 330), (175, 220, 262), (196, 247, 294))))
                * np.minimum(1, beat / .005) * np.exp(-5 * beat), .3)
    subprocess.run([*reel.FF, "-v", "error", "-framerate", str(FPS), "-i", "work/fx/talk/%06d.jpg", "-i", "src/talk.wav", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-vf", "scale=out_color_matrix=bt709:out_range=tv", *reel.REC709, "src/talk.mp4"], check=True)
    reel.normalize(Path("src/talk.mp4"), Path("work/talk.mov"), force=True)
    look = {"font": "f", "size": 66, "color": "#FFFFFF", "outline": S.ink, "outline_px": 5, "y": 1330}
    Path("brand.json").write_text(json.dumps({"format": "clinic-videos/brand@1", "name": "範例", "fonts": {"f": {"path": os.path.relpath(FONT), "license": "只在這台電腦上試跑"}},
                                              "text": {"say": look, "ask": look, "key": look}}, ensure_ascii=False), encoding="utf-8")


CUT = dict(sources={"talk": "work/talk.mov"}, brand="brand.json", captions="captions.csv", room="talk", version=VERSION,
           output={"min_sec": 5, "max_sec": 90}, **({"changes": CHANGES} if CHANGES else {}))


def edit():
    written(scene, film.n, SHOWN, film=FILM)  # tells the checks which words are on the picture, and when
    T, end_ = film.T, film.n / FPS
    film.edit(f"timeline.v{VERSION:02d}.json", FILM, shown=SHOWN, **CUT,
              music=film.song("src/song.wav", "自製", T["stop"], end_, second=0, soft={"end": 8}),  # its first beat falls on the moment he stops
              sfx=film.cues() + [("thump", film.on("deaf", 3.4), -6)])  # what the pictures bring along, and one more at the word that counts


if __name__ == "__main__":
    todo, rest = sys.argv[1] if len(sys.argv) > 1 else "", sys.argv[2:]
    if todo == "make":
        make()
    elif todo == "rough":
        film.rough(f"timeline.rough.v{VERSION:02d}.json", top=top, **CUT)
    elif todo == "look":
        show(scene, [float(x) for x in rest] or [(p.at + .6 * p.n) / FPS for p in film.pieces], "look.jpg")
    elif todo in ("film", "edit"):
        sounds.main(["sfx"])
        if todo == "film":
            film.draw(scene, FILM, rest)
        edit()
    else:
        sys.exit(__doc__)
