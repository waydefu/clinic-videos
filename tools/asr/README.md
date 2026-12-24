# 本機語音辨識

`reel` 的 `transcribe`、`relisten`、`voices`、`second-ear`、`pieces` 要先在這裡裝套件和模型。安裝時要連網路。辨識全在這台電腦上做，聲音不上傳。

```bash
python3 tools/asr/setup.py             # 平常用的
python3 tools/asr/setup.py --dialect   # 再加聽得懂台語的模型，second-ear 和 pieces 要用
```

| 裝什麼 | 放哪裡 | 大小 |
| --- | --- | --- |
| Python 環境：`sherpa-onnx` 2.0.4、`numpy`、`opencc-python-reimplemented` 0.1.7 | `~/.local/share/asr-venv` | 約 200 MB |
| 聽寫模型 SenseVoice `int8-2024-07-17` | `~/.local/share/asr-models/sv` | 下載 163 MB |
| 分辨聲音的模型 CAM++ | `~/.local/share/asr-models/voice` | 28 MB |
| 台語也聽得懂的模型 FireRedASR2（只有 `--dialect` 才裝） | `~/.local/share/asr-models/dialect` | 下載 841 MB，解開 1.2 GB |

- 模型從 k2-fsa/sherpa-onnx 的 GitHub 發行頁下載，用 SHA-256 核對。
- 可以重跑：缺什麼補什麼；`sv` 裡如果是別版模型，會換成上表這一版。
- 換位置用環境變數 `ASR_VENV`、`ASR_MODEL_DIR`（指 `sv` 資料夾，另外兩個放它旁邊）。`ASR_PYTHON` 指定跑辨識的 Python。
- `worker.py` 由 `tools/reel_listen.py` 呼叫：讀一個 JSON 要求，回一個 JSON。要求有三種：聲音轉文字、聲紋、簡繁轉換。

不用較新的 `2025-09-09` 版：沒有標點，錯字也比較多，量過的數字見 [DESIGN](../../docs/DESIGN.md) §10。

已知限制：

- 出來的是草稿。名字、數字、同音字、專業詞要懂內容的人看過。
- 有標點的地方會分行，所以字幕草稿有很短的行，要自己併。
- 每個字只有開始時間，沒有結束時間。剪點要用 `reel joints` 看音量。
- 台語模型只給文字，不給時間。兩個模型都不能當證據，聽不清的話請會的人聽。
- 不會標出笑聲。
- 逐字稿是受訪者的資料，不貼進 issue、PR 或倉庫。
