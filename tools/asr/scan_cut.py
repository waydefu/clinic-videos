"""1 ms scan for a seamless removal in a 48 kHz stereo WAV.

usage: scan_cut.py FILE OFFSET XF A_LO A_HI B_LO B_HI SYL_END NEXT_ON PAUSE_TARGET BEAT
Times are source seconds; OFFSET is the source time of the file's first sample.
Score: waveform NCC of the two crossfade windows, minus level and spectral mismatch, minus distance of the
resulting pause from PAUSE_TARGET, minus distance of the removed length from a whole number of beats.
"""
import sys
import numpy as np
import soundfile as sf

SR = 48000
x, sr = sf.read(sys.argv[1], dtype="float64")
if sr != SR or x.ndim != 2:
    sys.exit("need a 48 kHz stereo WAV")
T0 = float(sys.argv[2])
XF, alo, ahi, blo, bhi, syl_end, next_on, ptarget, beat = map(float, sys.argv[3:12])
W = int(XF * SR)
def win(t):
    i = int(round((t - T0) * SR)); return x[i - W // 2: i + W // 2]
def logspec(seg):
    return np.log1p(np.abs(np.fft.rfft(seg.mean(1) * np.hanning(len(seg))))[:400])
rows = []
for A in np.arange(alo, ahi + 1e-9, 0.001):
    a = win(A); sa = logspec(a); ra = np.sqrt((a ** 2).mean())
    for B in np.arange(blo, bhi + 1e-9, 0.001):
        b = win(B)
        ncc = (a * b).sum() / np.sqrt((a ** 2).sum() * (b ** 2).sum())
        lvl = abs(20 * np.log10(ra / np.sqrt((b ** 2).mean())))
        sd = np.sqrt(((sa - logspec(b)) ** 2).mean())
        pause = (A - syl_end) + (next_on - B)
        rem = B - A
        off_beat = abs(rem - beat * max(1, round(rem / beat)))
        score = ncc - 0.15 * lvl - 0.5 * sd - 0.3 * abs(pause - ptarget) / 0.04 - 0.3 * off_beat / 0.03
        rows.append((score, A, B, ncc, lvl, sd, pause, off_beat))
rows.sort(reverse=True)
print(f"crossfade {XF*1000:.0f} ms; top candidates:")
print(" score      A        B     removed  ncc   dLvl  specD  pause  offbeat")
for s, A, B, ncc, lvl, sd, p, ob in rows[:8]:
    print(f"{s:6.3f}  {A:.3f}  {B:.3f}   {B-A:.3f}  {ncc:5.2f}  {lvl:4.1f}  {sd:5.2f}  {p:.3f}  {ob:.3f}")
