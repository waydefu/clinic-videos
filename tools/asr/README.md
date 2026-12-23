# 語音辨識與剪點小工具

2026-12-20／21 實際剪片時用過的小程式。上傳時只把模型位置、輸入檔和檔案起點改成參數，計算方式沒動。方法與實測見 [DESIGN](../../docs/DESIGN.md) 第 10 節。

固定指令已經做好：逐字稿用 `reel transcribe`，成片回聽用 `reel relisten`（[PRODUCER](../../docs/PRODUCER.md)）。它們用這裡的 `worker.py`，環境用 `python3 tools/asr/setup.py` 安裝。下表其他程式是手動找接點時的零件。

## 檔案

| 檔案 | 做什麼 | 用法 |
|---|---|---|
| `asr.py` | 整段辨識，印出文字和每個字的起點秒數 | `asr.py 起點秒 檔.wav [起點秒 檔.wav ...]` |
| `probe.py events` | 短窗口滑動辨識，用來找笑聲 | `probe.py events 檔 檔案起點秒 開始 結束 0.6 0.1` |
| `probe.py rms` | 每 10 毫秒的音量，用來找字與字之間最安靜處 | `probe.py rms 檔 檔案起點秒 開始 結束` |
| `scan_cut.py` | 逐毫秒找最不明顯的接點（波形、音量、頻譜、停頓、節拍） | `scan_cut.py 檔.wav 檔案起點秒 交叉淡化秒 A起 A迄 B起 B迄 前字結束 後字開始 目標停頓 一拍秒數` |
| `join_check.py` | 量接點附近的音量凹陷和頻譜跳動 | `join_check.py 檔.wav 接點秒 [標籤]` |

## 環境

- Python 3.12.3；`sherpa-onnx==2.0.4`、`numpy` 2.5.5、`soundfile` 0.14.0（只裝預先編好的套件）。
- 模型 `sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09`，從 k2-fsa/sherpa-onnx 的 GitHub 發行頁下載。
- 壓縮檔 SHA-256：`7305f7905bfcf77fa0b39388a313f3da35c68d971661a65475b56fb2162c8e63`
- 在 PRoot 解壓要加 `--no-same-permissions --no-same-owner`。

辨識用的聲音先轉成 16 kHz 單聲道：

```bash
ffmpeg -v error -nostdin -threads 1 -ss 起點 -t 長度 -i 影片 -vn -ac 1 -ar 16000 -c:a pcm_s16le -y 輸出.wav
```

`scan_cut.py` 要 48 kHz 立體聲 WAV。

模型預設放在 `~/.local/share/asr-models/sv`（要有 `model.int8.onnx` 和 `tokens.txt`），放別處就設環境變數 `ASR_MODEL_DIR`。程式用裝了上述套件的 Python 執行，例如 `~/.local/share/asr-venv/bin/python -I tools/asr/asr.py 0 輸出.wav`。

## 寫成固定指令時要改的地方

1. 輸出是給人看的文字，要改成 JSON 才好接後面的檢查。
2. `asr.py` 的 `use_itn=True` 會把數字和標點正規化；`probe.py` 沒開。逐字對稿時要注意兩者文字可能不同。
3. 沒有自動化測試，參數錯誤時只會直接報 Python 例外。

## 已知限制

- `event` 標籤在實際素材上一律是 `Speech`，不能用來找笑聲。有用的是短窗口的文字：笑聲會變成「好好好」「呵呵」。那也可能是真的在說「好」，要對照前後文。
- 只有每個字的起點，沒有結束時間；字尾要用音量曲線找。
- 語言標籤可能標錯（中文測試檔會標成 `yue`），文字仍正確。
- 辨識正確不代表聽起來自然，最後仍要人聽。
- 逐字稿屬於受訪者資料，不貼進 issue、PR 或倉庫。
