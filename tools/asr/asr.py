"""Run SenseVoice on WAV files (16 kHz mono) and print text, event and per-token times.

usage: asr.py OFFSET_SECONDS file.wav [OFFSET file.wav ...]
OFFSET is added to every token time so the output is in source-file seconds.
"""
import os
import sys
import sherpa_onnx
import soundfile as sf

M = os.environ.get("ASR_MODEL_DIR") or os.path.expanduser("~/.local/share/asr-models/sv")
rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
    model=f"{M}/model.int8.onnx", tokens=f"{M}/tokens.txt",
    num_threads=2, language="zh", use_itn=True)

args = sys.argv[1:]
for off, path in zip(args[0::2], args[1::2]):
    off = float(off)
    audio, sr = sf.read(path, dtype="float32")
    s = rec.create_stream()
    s.accept_waveform(sr, audio)
    rec.decode_stream(s)
    r = s.result
    print(f"== {path} (+{off:.3f}s) lang={r.lang} emotion={r.emotion} event={r.event}")
    print("text:", r.text)
    print(" ".join(f"{t}@{off + ts:.2f}" for t, ts in zip(r.tokens, r.timestamps)))
