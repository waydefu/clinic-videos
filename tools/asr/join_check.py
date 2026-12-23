"""Compare loudness and spectral jump around a join. usage: join_check.py file.wav JOIN_S [label]"""
import sys
import numpy as np
import soundfile as sf

x, sr = sf.read(sys.argv[1], dtype="float64")
x = x.mean(1) if x.ndim > 1 else x
j = float(sys.argv[2]); hop = sr // 100; n = 1024
def frame(t):
    i = int(round(t * sr)); return x[i - n // 2: i + n // 2]
ts = np.arange(j - 0.25, j + 0.25, 0.01)
db = [20 * np.log10(np.sqrt((frame(t) ** 2).mean()) + 1e-9) for t in ts]
sp = [np.log1p(np.abs(np.fft.rfft(frame(t) * np.hanning(n)))[:300]) for t in ts]
flux = [0.0] + [float(np.sqrt(((sp[i] - sp[i - 1]) ** 2).mean())) for i in range(1, len(sp))]
k = int(np.argmin(abs(ts - j)))
near = slice(k - 3, k + 4)
print(f"{sys.argv[3] if len(sys.argv) > 3 else ''} join {j:.3f}s")
print(f"  min level within ±30 ms: {min(db[near]):.1f} dB; median level ±250 ms: {np.median(db):.1f} dB")
print(f"  max spectral jump within ±30 ms: {max(flux[near]):.3f}; median jump ±250 ms: {np.median(flux):.3f}")
