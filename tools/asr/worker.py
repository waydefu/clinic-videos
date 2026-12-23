"""The part of the listening commands that needs installed packages. It runs in its own Python (see setup.py).

Reads one JSON request on stdin and writes one JSON answer on stdout. Nothing leaves this computer.
  {"op": "hear", "audio": "x.f32", "chunks": [[first_sample, last_sample], ...]}  16 kHz, one channel, 32-bit floats
      -> {"chunks": [{"text": "...", "tokens": [["字", seconds], ...]}, ...]}      seconds count from the start of the audio
      "model": "dialect" listens with the larger model that also knows Taiwanese; it gives text without times
  {"op": "voices", "audio": "x.f32", "spans": [[first_sample, last_sample], ...]} -> {"prints": [[numbers], ...]}
  {"op": "convert", "to": "s2tw" or "t2s", "texts": [...]} -> {"texts": [...]}
"""
import json
import os
import sys


def place(kind):
    """The folder of a model: sv (every day), dialect (knows Taiwanese), voice (who is speaking)."""
    main_one = os.environ.get("ASR_MODEL_DIR") or os.path.expanduser("~/.local/share/asr-models/sv")
    folder = main_one if kind == "sv" else os.path.join(os.path.dirname(main_one), kind)
    if not os.path.isdir(folder):
        extra = " --dialect" if kind == "dialect" else ""
        sys.exit(f"the model is not installed ({folder}): run `python3 tools/asr/setup.py{extra}` once")
    return lambda name: os.path.join(folder, name)


def hear(q):
    import numpy as np
    import sherpa_onnx
    if q.get("model") == "dialect":
        at = place("dialect")
        rec = sherpa_onnx.OfflineRecognizer.from_fire_red_asr(
            encoder=at("encoder.int8.onnx"), decoder=at("decoder.int8.onnx"), tokens=at("tokens.txt"), num_threads=4)
    else:
        at = place("sv")
        rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=at("model.int8.onnx"), tokens=at("tokens.txt"), num_threads=2, language="zh", use_itn=True)
    audio = np.fromfile(q["audio"], dtype="<f4")
    out = []
    for a, b in q["chunks"]:
        s = rec.create_stream()
        s.accept_waveform(16000, audio[a:b])
        rec.decode_stream(s)
        out.append({"text": s.result.text,
                    "tokens": [[t, round(a / 16000 + at, 3)] for t, at in zip(s.result.tokens, s.result.timestamps)]})
    return {"chunks": out}


def voices(q):
    import numpy as np
    import sherpa_onnx
    get = sherpa_onnx.SpeakerEmbeddingExtractor(
        sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=place("voice")("campplus.onnx"), num_threads=2))
    audio = np.fromfile(q["audio"], dtype="<f4")
    out = []
    for a, b in q["spans"]:
        s = get.create_stream()
        s.accept_waveform(16000, audio[a:b])
        s.input_finished()
        v = np.array(get.compute(s))
        out.append([round(float(x), 5) for x in v / (np.linalg.norm(v) or 1)])
    return {"prints": out}


def convert(q):
    import opencc
    c = opencc.OpenCC(q["to"])
    return {"texts": [c.convert(t) for t in q["texts"]]}


if __name__ == "__main__":
    request = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    answer = {"hear": hear, "voices": voices, "convert": convert}[request["op"]](request)
    sys.stdout.buffer.write(json.dumps(answer, ensure_ascii=False).encode("utf-8"))
