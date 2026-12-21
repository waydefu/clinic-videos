# reel：單一訪談直式短片的剪輯流水線

`tools/reel.py` 把一支訪談剪成 1080×1920、30fps 的直式短片（Reels），並自動檢查常見錯誤。只用 Python 標準函式庫和 `ffmpeg`／`ffprobe`。

第一版只做機械性的三件事：素材預檢、照剪輯表粗剪、自動品管。品牌卡、字幕燒進畫面、配樂、動畫、調色還沒有。

## 需要什麼

- Python 3.10 以上
- `ffmpeg`、`ffprobe`（需要 `libx264`、`zscale`、`loudnorm`、`ebur128`、`silencedetect`）；Ubuntu 24.04：`sudo apt-get install ffmpeg`

## 素材放哪裡

真實素材、剪輯表、成品一律放在 `cases/<案名>/`。這個資料夾被 git 忽略，`scripts/check-repo.sh` 也會擋下任何誤加進去的檔案。**病患的影像、聲音、姓名、病歷、對話紀錄都不能進倉庫。**

## 流程

### 1. 預檢

```sh
python3 tools/reel.py probe cases/案名/訪談原片.mov
```

印出解析度（已依旋轉換算成實際看到的方向）、幀率、是否可變幀率（VFR）、是否 HDR、色彩位元數、音訊格式，以及 `needs_normalize`：還不能直接剪的原因。

### 2. 做工作檔

```sh
python3 tools/reel.py normalize cases/案名/訪談原片.mov cases/案名/work.mov
```

轉成固定 30fps、SDR Rec.709、8-bit、48 kHz 立體聲的工作檔（音訊保持無損 PCM）。HDR 素材會先做色調映射。之後所有剪點都以工作檔的時間為準；`cut` 會拒絕還沒轉過的檔案。

### 3. 寫剪輯表（Paper Edit）

`cases/案名/edit.csv`，用試算表編輯也可以，但要存成「CSV UTF-8」（Excel 的一般「CSV」在繁中 Windows 會存成 Big5，程式會拒收）：

```csv
source,in,out,subtitle
work.mov,00:31.20,00:37.84,他整晚都在打呼｜我完全睡不著
work.mov,04:40.10,04:44.00,平常都有在準備全馬跟鐵人三項
```

- `source`：工作檔路徑，相對於這個 CSV。
- `in`／`out`：原片時間，可寫秒數、`MM:SS.sss` 或 `HH:MM:SS.sss`。會對齊到整數格。
- `subtitle`：這一段的字幕；`｜` 是換行，最多兩行。留空就不出字幕。
- 其他欄位（例如 `note`）會被忽略，可以拿來寫故事功能或保留理由。

### 4. 粗剪

```sh
python3 tools/reel.py cut cases/案名/edit.csv -o cases/案名/out/粗剪_v01.mp4 --zoom 1.2 --loudnorm
```

- `--zoom`：所有段落共用同一個放大倍率與裁切位置，避免人物在剪點之間忽大忽小。`--dx`、`--dy` 調整裁切中心（畫面寬、高的比例）。
- `--size 1440x2560`：輸出 2K；預設 1080×1920。
- `--loudnorm`：兩趟量測，把整體響度調到 −15 LUFS-I，峰值目標 −1.5 dBTP。AAC 編碼後峰值可能再升高，是否合格以 `qc` 量到的 −1.0 dBTP 為準。如果 FFmpeg 只能用壓縮動態的方式調整，`qc` 會提醒。
- 產出三個檔：影片、同名 `.srt` 字幕、同名 `.cuts.json`（每個剪點在成片的時間，給品管用）。

### 5. 品管

```sh
python3 tools/reel.py qc cases/案名/out/粗剪_v01.mp4
```

| 檢查 | 不合格的條件 |
| --- | --- |
| spec | 尺寸不對（看剪點檔記的尺寸，或 `--size`），或不是 30fps、H.264、yuv420p、SAR 1:1、Rec.709 色彩標記、AAC 48 kHz 立體聲 |
| frames | 影格數和剪輯表算出來的不一樣 |
| av_sync | 影像和聲音長度相差超過 1 格＋50 ms |
| loudness / true_peak | 不在 −15 ±0.5 LUFS-I，或峰值高於 −1.0 dBTP |
| silence_at_cuts | 剪點前後 0.5 秒內有 0.6 秒以上的無聲（掉字、尾音被切掉的典型症狀） |
| subtitles | 超過兩行、單行超過 14 個全形字寬、時間重疊或超出片長 |

另外幾項只提醒、不判不合格，要人確認：剪點以外的長靜音、黑畫面、響度校正退回動態模式。

合格只代表機器檢查得到的項目沒問題。每個剪點前後各一秒仍要實際聽過（報告最後一行列出所有剪點時間），手機直式、靜音和有聲各看一次。

結束碼：0＝合格，1＝品管不合格，2＝輸入錯誤（訊息會說哪一行、哪裡錯）。

## 測試

```sh
python3 -m unittest tests/test_reel.py -v
```

測試只用 ffmpeg 產生的合成畫面和音調。
