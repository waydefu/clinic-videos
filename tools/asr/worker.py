"""The part of `reel transcribe` and `reel relisten` that needs installed packages. It runs in its own Python (see setup.py).

Reads one JSON request on stdin and writes one JSON answer on stdout. Nothing leaves this computer.
  {"op": "hear", "audio": "x.f32", "chunks": [[first_sample, last_sample], ...]}  16 kHz, one channel, 32-bit floats
      -> {"chunks": [{"text": "...", "tokens": [["字", seconds], ...]}, ...]}      seconds count from the start of the audio
  {"op": "convert", "to": "s2tw" or "t2s", "texts": [...]} -> {"texts": [...]}
"""
import json
import os
import sys


def hear(q):
    import numpy as np
    import sherpa_onnx
    model = os.environ.get("ASR_MODEL_DIR") or os.path.expanduser("~/.local/share/asr-models/sv")
    rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=os.path.join(model, "model.int8.onnx"), tokens=os.path.join(model, "tokens.txt"),
        num_threads=2, language="zh", use_itn=True)
    audio = np.fromfile(q["audio"], dtype="<f4")
    out = []
    for a, b in q["chunks"]:
        s = rec.create_stream()
        s.accept_waveform(16000, audio[a:b])
        rec.decode_stream(s)
        out.append({"text": s.result.text,
                    "tokens": [[t, round(a / 16000 + at, 3)] for t, at in zip(s.result.tokens, s.result.timestamps)]})
    return {"chunks": out}


def convert(q):
    import opencc
    c = opencc.OpenCC(q["to"])
    return {"texts": [c.convert(t) for t in q["texts"]]}


if __name__ == "__main__":
    request = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    answer = {"hear": hear, "convert": convert}[request["op"]](request)
    sys.stdout.buffer.write(json.dumps(answer, ensure_ascii=False).encode("utf-8"))
