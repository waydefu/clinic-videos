# reel：單一訪談直式短片的剪輯流水線

`tools/reel.py` 把一支訪談剪成 1080×1920、30fps 的直式短片（Reels），並自動檢查常見錯誤。只用 Python 標準函式庫和 `ffmpeg`／`ffprobe`。

有兩種用法：

- **做成片**：`render` 照剪輯清單檔和品牌設定，輸出有版型、字幕、字卡、輔助畫面、配樂的成片並自動品管。格式見 [TIMELINE](TIMELINE.md)，整個流程見 [WORKFLOW](WORKFLOW.md)。
- **只要粗剪**：`cut` 照一張簡單的 CSV 剪接，沒有字和配樂。下面第 3、4 步說的是這個。

特效片（去背、淺景深、3D 示意）的畫面另外畫，再交給 `render`，見 [FX](FX.md)。

兩種都先做第 1、2 步。另外三個指令：`transcribe`（本機語音辨識，產生字幕表草稿）、`relisten`（把成片再辨識一次，和字幕比對）、`sheet`（把影片排成一張總覽圖）。前兩個要先執行一次 `python3 tools/asr/setup.py`；聲音不會離開這台電腦。`transcribe` 的輸出檔名已經有同名的 `.csv` 時，會停下來報錯（結束碼 2）、什麼都不辨識，舊檔原封不動；要重做就換一個名字，或加 `--force` 蓋掉。

學參考片和找接點用的：

| 指令 | 做什麼 |
| --- | --- |
| `study 影片 -o 資料夾` | 量剪接點、最久沒變化的一段、聲音底噪，排出每 0.5 秒一格的總覽圖。用法見 [STUDY](STUDY.md) |
| `voices` | 用聲紋判斷每句是誰說的，找出標錯人的句子 |
| `pieces timeline.vNN.json` | 把剪輯清單裡每一段有聲音的地方單獨聽一次（兩個模型都聽），找剪點留下的半個字、多出來的「哦」和切掉的字。有字幕表就自動比對頭尾，沒有就列出來讓人對（只有環境音的段落，其中一個模型常會寫「嗯」，另一個是空的，不算）。要先跑 `python3 tools/asr/setup.py --dialect`，一支片約 1–2 分鐘 |
| `second-ear` | 用聽得懂台語的模型再聽一次，列出兩邊不同的句子（先跑 `python3 tools/asr/setup.py --dialect`） |

`render --check` 的 `reading_time` 會列出停留太短、來不及讀的字，寫出還差幾秒；門檻見 [TIMELINE](TIMELINE.md)。`cut_points` 會指出切在字中間、旁邊又更安靜的接點，並給建議秒數。

## 需要什麼

- Python 3.10 以上
- `ffmpeg`、`ffprobe`（需要 `libx264` 和 `zscale` 等濾鏡，一般發行版的完整版都有）；Ubuntu 24.04：`sudo apt-get install ffmpeg`

## 素材放哪裡

真實素材、剪輯表、成品一律放在 `cases/<案名>/`。這個資料夾被 git 忽略，`scripts/check-repo.sh` 也會擋下任何誤加進去的檔案，而且只放行倉庫本來就有的檔案種類。**病患的影像、聲音、姓名、病歷、對話紀錄都不能進倉庫。** 這是公開倉庫，CI 發現時檔案已經推上去了，所以每份複本先開啟提交前和推送前的檢查，擋在本機：

```sh
git config core.hooksPath .githooks
```

## 流程

### 1. 預檢

```sh
python3 tools/reel.py probe cases/案名/訪談原片.mov
```

印出解析度（已依旋轉換算成實際看到的方向）、幀率、是否可變幀率（VFR）、是否 HDR、色彩、音訊格式，以及 `needs_normalize`（要先轉檔的原因）和 `made_by_normalize`。只有 `made_by_normalize` 是 `true`、`needs_normalize` 又是空的，才能直接剪；其他檔案都先做第 2 步。

### 2. 做工作檔

```sh
python3 tools/reel.py normalize cases/案名/訪談原片.mov cases/案名/work.mov
```

轉成固定 30fps、SDR Rec.709、8-bit、48 kHz 立體聲的工作檔（音訊保持無損 PCM）。HDR 素材會先做色調映射；聲音晚開始或中間有洞，會補成靜音，和畫面對齊；只有一邊有聲音時，複製到另一邊；原片的地點、標題等資訊不會帶過來。之後所有剪點都以工作檔的時間為準。

- `cut` 只收 `normalize` 做的工作檔。**2026-12-22 以前做的工作檔要用原片重做一次**（舊檔的聲音可能比畫面早）；同名的舊工作檔加 `--force` 才會蓋掉。
- 輸出檔已經存在、又不是這一版 `normalize` 做的，會拒絕寫入，避免蓋掉原片。
- `--transfer hlg|pq|sdr`：檔案沒寫清楚是哪一種 HDR 時，程式會請你指定；手機拍的多半是 `hlg`。
- 有疑慮的地方（爆音、只有一邊有聲音、不只一條音軌、原片有損壞）會印在 `reel: warning:` 開頭的行。

### 3. 寫剪輯表（Paper Edit）

`cases/案名/edit.csv`，用試算表編輯也可以，但要存成「CSV UTF-8」（Excel 的一般「CSV」在繁中 Windows 會存成 Big5，程式會拒收）：

```csv
source,in,out,subtitle
work.mov,00:31.20,00:37.84,他整晚都在打呼｜我完全睡不著
work.mov,04:40.10,04:44.00,平常都有在準備全馬跟鐵人三項
```

- `source`：工作檔路徑，相對於這個 CSV。
- `in`／`out`：工作檔的時間（和原片相同），可寫秒數、`MM:SS.sss` 或 `HH:MM:SS.sss`；秒不能超過 59；有寫小時時，分也不能超過 59。會對齊到整數格。
- `subtitle`：這一段的字幕；`｜` 是換行，最多兩行。留空就不出字幕。字幕裡有半形逗號時，整格要用雙引號包起來。
- 同一段話要換字幕時，拆成兩列，後一列的 `in` 等於前一列的 `out`：畫面和聲音不會斷，也不算剪點。
- 其他欄位（例如 `note`）會被忽略，可以拿來寫故事功能或保留理由。

### 4. 粗剪

```sh
python3 tools/reel.py cut cases/案名/edit.csv -o cases/案名/out/粗剪_v01.mp4 --zoom 1.2 --loudnorm
```

- `--zoom`：所有段落共用同一個放大倍率與裁切位置，避免人物在剪點之間忽大忽小。`--dx`、`--dy` 調整裁切中心（畫面寬、高的比例）。
- `--size 1440x2560`：輸出 2K；`--size 480x854`：預覽用，快約 2.5 倍；預設 1080×1920。
- `--loudnorm`：兩趟量測，把整體響度調到 −15 LUFS-I，峰值目標 −1.5 dBTP。AAC 編碼後峰值可能再升高，是否合格以 `qc` 量到的 −1.0 dBTP 為準。如果 FFmpeg 只能用壓縮動態的方式調整，`qc` 會提醒。
- 每個剪點的聲音自動交叉淡化 2 格；字幕在下一列開始前 2 格消失。
- `-o` 的檔案已經存在、旁邊又沒有同名的 `.cuts.json`，會拒絕寫入，因為那可能是原片（Android 手機錄的就是 `.mp4`）。確定可以蓋掉才加 `--force`。
- 產出三個檔：影片（一定是 `.mp4`）、同名 `.srt` 字幕、同名 `.cuts.json`（剪點時間、每段用了哪段素材、影片的指紋，給品管用）。
- 字幕要改就改 CSV 再剪一次。直接改過的 `.srt` 會在重剪時存成 `.srt.bak`（再改一次是 `.srt.bak2`，依此類推），不會不見，但也不會併回去。

### 5. 品管

```sh
python3 tools/reel.py qc cases/案名/out/粗剪_v01.mp4
```

同名的 `.cuts.json` 和 `.srt` 會自動讀取；放在別處時用 `--cuts`、`--srt` 指定。找不到時，報告會寫 `NOT CHECKED`，不會當成合格。

| 檢查 | 不合格（FAIL） | 只提醒（WARN） |
| --- | --- | --- |
| `spec` | 尺寸不對（看剪點檔記的尺寸，或 `--size`），或不是固定 30fps、H.264、yuv420p、SAR 1:1、Rec.709、AAC 48 kHz 立體聲，或帶旋轉 | |
| `upload` | | 超出 Instagram API 的長度、大小、碼率，或索引不在檔頭 |
| `cut_list` | | 沒有剪點檔，或剪點檔不是這支影片的 |
| `decode`、`frames` | 解碼有錯誤（檔案損壞、沒複製完）；格數和剪輯表不同 | |
| `black_frames`、`frozen_picture` | | 黑畫面 0.1 秒以上、畫面停住 0.5 秒以上 |
| `short_shots` | 只有 1–2 格的鏡頭 | 3–5 格。離真正的剪點 5 格以內的，要有剪點檔才抓得到 |
| `flashing` | 一秒內閃爍超過 3 次 | |
| `repeated_shots` | 同一段素材用了兩次，重疊半秒以上 | 成片裡有兩處畫面相同，1.5 秒以上 |
| `av_sync` | 聲音和畫面的開頭或結尾相差超過 1 格＋50 ms | |
| `loudness`、`true_peak` | 不在 −15 ±0.5 LUFS-I；峰值高於 −1.0 dBTP | 響度校正退回動態模式（`loudnorm_mode`） |
| `channels` | 任何一段 2 秒只有一邊有聲音，或左右互相抵銷；完全沒聲音 | 左右相差 6 dB 以上 |
| `silence_at_cuts` | 剪點前後 0.5 秒內有 0.6 秒以上的靜音（比說話聲小 20 dB 以上；掉字、尾音被切掉的典型症狀） | 剪點旁只剩背景聲 |
| `silence_elsewhere`、`cuts_on_speech` | | 其他地方靜音 1 秒以上；剪點緊貼著聲音 |
| `subtitles` | 超過兩行、單行超過 14 個全形字寬、時間重疊或超出片長、檔案裡有讀不懂的段落 | 沒有字幕檔 |
| `subtitle_timing` | 每秒超過 11 個字 | 每秒超過 9 個字；短於 0.8 秒或長於 7 秒；兩句間隔不到 15 格、又不是剛好 2 格；離剪點差幾格沒對齊 |
| `subtitle_style` | 句號、行尾的逗號、中文旁邊的半形標點和括號、`...`、全形數字、`！？` 連用。半形引號不檢查 | |

- 刻意的設計：`--allow repeated_shots` 這類寫法把那一項降成提醒，可以重複寫。能這樣放行的有 `channels`、`flashing`、`repeated_shots`、`short_shots`、`silence_at_cuts`、`subtitle_style`、`subtitle_timing`；`reading_time` 只有 `render` 會檢查，寫在清單檔的 `qc_allow`。
- `--min-silence`、`--silence-drop`：調整靜音要多長、要比說話聲小多少才算。
- `--json`：輸出 JSON，給程式讀。

合格只代表機器檢查得到的項目沒問題，提醒也要逐項看過。報告會列出所有剪點時間，每個剪點前後各一秒仍要實際聽過（`cuts_on_speech` 列的先聽），手機直式、靜音和有聲各看一次。規則的出處見 [QUALITY](QUALITY.md)。

結束碼：0＝完成或合格，1＝品管不合格，2＝輸入錯誤或缺少工具（訊息會說哪個檔、哪一行、哪裡錯），3＝`reel` 自己的程式錯誤。

## 測試

```sh
python3 -m unittest discover -s tests
```

測試只用 ffmpeg 產生的合成畫面和聲音，約 1 分鐘。要快一點，可以分開同時跑各個檔案，例如 `python3 tests/test_reel_cut.py`。
