"""1) SenseVoice event tag on short sliding windows; 2) 10 ms RMS envelope (dBFS) of a range.

usage: probe.py events FILE OFFSET START END WIN STEP
       probe.py rms FILE OFFSET START END
Times are source seconds; OFFSET is the source time of the file's first sample.
"""
import os
import sys
import numpy as np
import soundfile as sf

mode, path, off, a, b = sys.argv[1], sys.argv[2], *map(float, sys.argv[3:6])
audio, sr = sf.read(path, dtype="float32")

if mode == "rms":
    hop = sr // 100
    for t in np.arange(a, b, 0.01):
        i = int(round((t - off) * sr))
        seg = audio[i:i + hop]
        db = 20 * np.log10(np.sqrt(np.mean(seg ** 2)) + 1e-9)
        print(f"{t:.2f} {db:6.1f} " + "#" * max(0, int((db + 60) / 1.5)))
else:
    import sherpa_onnx
    M = os.environ.get("ASR_MODEL_DIR") or os.path.expanduser("~/.local/share/asr-models/sv")
    rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=f"{M}/model.int8.onnx", tokens=f"{M}/tokens.txt", num_threads=2, language="zh")
    win, step = map(float, sys.argv[6:8])
    for t in np.arange(a, b - win + 1e-6, step):
        i = int(round((t - off) * sr))
        s = rec.create_stream()
        s.accept_waveform(sr, audio[i:i + int(win * sr)])
        rec.decode_stream(s)
        r = s.result
        print(f"{t:5.2f}-{t + win:5.2f} event={r.event:14s} text={r.text}")
