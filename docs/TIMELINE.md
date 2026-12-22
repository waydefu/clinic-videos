# 剪輯清單檔與品牌設定（格式第 1 版，規格草案）

剪輯清單檔記下「這支片怎麼剪」：用哪些素材、哪一段、多快、蓋什麼字卡、配什麼聲音，以及每個決定的理由。輸出程式照清單檔組出 ffmpeg 指令，品管程式也照它檢查。修改影片＝改清單檔，不改程式。

品牌設定記下「這個客戶的東西長什麼樣」：字型、顏色、版型、各種預設值，以及業主說過的偏好。

兩者都用 JSON：Python 標準函式庫就能讀，和 `reel.py` 一樣不需要額外套件；也方便比對兩個版本差在哪。

**狀態**：本文件是規格，輸出程式還沒照它實作。`reel cut` 目前讀的是較簡單的 CSV 剪輯表（[reel](reel.md)）；除了每段的字幕文字（見文末「還沒決定的」），CSV 能表達的，清單檔都能表達。

## 時間怎麼寫

- **素材時間**：`in`、`out` 寫素材本身的秒數（就是語音辨識給的時間），輸出時對齊到素材的整數格。
- **成片時間**：字卡、配樂、音效要放在成片的哪裡，用「錨點」指定：`{"item": "<段落 id>", "at": 1.2}` 表示「那一段開始後 1.2 秒（成片時間）」。前面的段落變長變短時，錨在後面段落上的東西會跟著移動，不必重算。
- `at` 可以是負數，表示在那一段開始之前，例如讓配樂提早一點進來。
- 也可以直接寫成片的秒數（數字），只建議用在片頭。

## 剪輯清單檔：`timeline.vNN.json`

```json
{
  "format": "clinic-videos/timeline@1",
  "case": "example",
  "version": 3,
  "parent": 2,
  "changes": [
    {"feedback": "F04", "what": "問句卡後面改接去背畫面，原本接的回答片段拿掉"}
  ],
  "brief": "brief.md",
  "brand": "../_brands/example/brand.json",
  "output": {"fps": 30, "speed": 1.25, "loudness_lufs": -15, "true_peak_dbtp": -1.5},
  "sources": {
    "film":  {"path": "work/interview.mov", "sha256": "…"},
    "photo": {"path": "stills/hold.png",    "sha256": "…", "made_by": "stills/make_hold.py"},
    "pop":   {"path": "../_brands/example/assets/pop.wav", "sha256": "…"}
  },
  "sequence": [
    {"id": "q", "section": "hook", "type": "card", "component": "question_card",
     "frames": 60, "params": {"text": "真的有差嗎？"},
     "why": "業主選的鉤子方案 B（F02）"},
    {"id": "pose", "section": "hook", "type": "clip", "src": "film", "in": 6.10, "out": 8.10,
     "speed": 1.0, "audio": {"mode": "follow", "fade_in": 0.067, "fade_out": 0.15},
     "why": "原片的去背畫面；這段只有配樂、沒有字幕，原速播放"},
    {"id": "b1", "section": "body", "type": "clip", "src": "film", "in": 0.0, "out": 5.033,
     "why": "開頭自我介紹；5.06 起是笑聲，剪在笑聲前唯一的無聲處"},
    {"id": "b2", "section": "body", "type": "clip", "src": "film", "in": 8.4, "out": 86.1,
     "audio": {"mode": "follow", "fade_in": 0.067},
     "why": "訪談主體"},
    {"id": "b3", "section": "body", "type": "clip", "src": "film", "in": 86.1, "out": 90.4,
     "fit": 1.253, "audio": {"mode": "cut", "crossfade_next": 0.12},
     "why": "對話截圖捲動太慢，畫面壓到成片約 1.25 秒；聲音不變速，直接接下一段"},
    {"id": "b4", "section": "cta", "type": "clip", "src": "film", "in": 90.4, "out": 97.0,
     "why": "片尾卡"}
  ],
  "cover": [
    {"src": "photo", "over": {"item": "b1", "from": 3.067, "to": 5.033},
     "why": "原本這裡是去背畫面，已搬到片頭；聲音照舊"}
  ],
  "overlays": [],
  "audio": {
    "music": [
      {"src": "film", "in": 6.3, "out": 6.9, "at": {"item": "b1", "at": -0.08},
       "gain_db": 3, "fade_in": 0.12, "fade_out": 0.15,
       "why": "片頭接正片的地方墊一小段原片配樂，避免聲音斷掉"}
    ],
    "sfx": [
      {"src": "pop", "at": {"item": "q", "at": 0.15}}
    ]
  },
  "captions": {"mode": "burned_in_source"}
}
```

### 欄位

| 欄位 | 必填 | 意思 |
| --- | --- | --- |
| `format` | 是 | 固定 `clinic-videos/timeline@1`；格式改版時換版號 |
| `version`、`parent` | 是 | 這一版的編號與它改自哪一版；檔名的 `vNN` 要和 `version` 相同 |
| `changes` | 第 2 版起必填 | 這一版處理了哪幾則業主意見（編號對應 brief 的修改紀錄） |
| `output.speed` | 否 | 全片速度，預設 1.0；變速不變調。單一段落可以用 `speed` 覆寫 |
| `sources` | 是 | 這一案用到的每個檔案；`sha256` 讓輸出紀錄追得到素材，素材被換掉時清單檔檢查會擋下。由程式加工出來的圖或聲音，用 `made_by` 寫明是哪支程式做的 |
| `sequence` | 是 | 畫面的主線，依序播放。每一段都要有 `id`、`section`（`hook`／`body`／`cta`）與 `why` |
| `cover` | 否 | 畫面蓋過去、聲音照舊：用來放輔助畫面蓋跳接，或換掉某一段的畫面 |
| `overlays` | 否 | 疊在畫面上的字卡、貼紙、標示；`component` 指元件，參數放 `params` |
| `audio.music`、`audio.sfx` | 否 | 配樂與音效。`duck_db` 不寫就用品牌設定的預設 |
| `captions.mode` | 是 | `none`、`burned_in_source`（素材本來就有字）、`generate`（由逐字稿產生，樣式照品牌設定） |

### 段落的種類

| `type` | 用途 | 長度怎麼定 |
| --- | --- | --- |
| `clip` | 素材裡的一段 | `in`～`out`，除以速度；或用 `fit` 直接指定成片秒數（已經是成片的長度，不再除以全片速度） |
| `card` | 程式產生的畫面，例如問句卡、片尾卡 | `frames`（成片格數），不受全片速度影響 |
| `still` | 一張圖片 | `frames` |

`clip` 的 `audio.mode`：`follow`（聲音跟著畫面變速，預設）、`cut`（聲音不變速，長度不夠就截掉，接下一段時交叉淡化）、`mute`。`audio.lead` 讓聲音比畫面早開始（J-cut），`audio.tail` 讓聲音延後結束（L-cut），單位都是秒。

輸出的最後一步一律是兩趟響度校正，目標取 `output.loudness_lufs` 與 `output.true_peak_dbtp`（[DESIGN](DESIGN.md) §6）。

段落之間預設直接切；`transition_in` 可指定 `{"type": "xfade", "sec": 0.3}`。不論哪一種切法，聲音一律至少做 2 格（0.067 秒）淡變（[QUALITY](QUALITY.md) §1）。

## 清單檔檢查

輸出前先檢查清單檔，不合格就不輸出：

1. `format` 版號認得；`version` 與檔名一致；第 2 版起有 `changes`。
2. 每個 `sources` 檔案存在，`sha256` 相符。
3. 每段的 `in`、`out` 在素材長度之內，`in` < `out`；`id` 不重複。
4. 每段都有 `why`；`section` 只能是 `hook`、`body`、`cta`。
5. 錨點指到存在的段落；`cover` 的時間在那一段的素材範圍內。
6. 配樂和字型在 brief 的授權表裡登記過。
7. 字卡與疊字的位置在安全區內（安全區依 brief 的「用途」選）。
8. 算出的總長度符合 brief；前 3 秒內有 `hook` 段落。

## 品牌設定：`brand.json`

```json
{
  "format": "clinic-videos/brand@1",
  "name": "example",
  "fonts": {
    "title":   {"path": "assets/fonts/title.ttf", "license": "SIL OFL 1.1"},
    "caption": {"path": "assets/fonts/caption.ttf", "license": "SIL OFL 1.1"}
  },
  "colors": {"bg": "#C3D1B4", "text": "#FFFFFF", "outline": "#68A091"},
  "frame": {"image": "assets/frame_2k.png", "content": [0, 236, 1440, 1801]},
  "safe_zone": {"ads": "meta_reels_ads", "organic": "meta_reels_ads"},
  "captions": {"font": "caption", "size_px_1080": 68, "color": "text", "outline": "outline", "max_chars": 14},
  "motion":   {"text_in_frames": 12, "stagger_sec": 0.2, "pop_scale": 1.25, "pop_sec": 0.1, "ease": "ease-out"},
  "audio":    {"cut_fade_frames": 2, "jl_sec": 0.5, "duck_db": 3, "music_peak_dbfs": -18, "bed_peak_dbfs": -20},
  "components": {
    "question_card": {"bg": "bg", "font": "title", "layout": "vertical", "size_px_1440": 215, "step_px_1440": 290}
  },
  "rules": [
    {"date": "2026-12-21", "said": "字不要太大，顏色不要太深", "change": "question_card 字級下修、描邊改淡色"}
  ]
}
```

- 顏色、字型在元件裡用名字引用，換品牌時只改上半部。
- `frame.content` 是版型裡可以放畫面的區域（x、y、寬、高，以 1440×2560 為準）。
- `safe_zone` 依用途選規則；有官方數字的是 Meta Reels 廣告和 YouTube 直式廣告（[QUALITY](QUALITY.md) §1），一般貼文先用 Meta 那一組。
- `rules` 是業主說過的風格偏好，附日期與原話；改設定時一併記下，之後的案子自動套用。
- 預設值的來源見 [QUALITY](QUALITY.md) 的「品牌設定可調的項目」。

## 還沒決定的

- 元件庫（`question_card` 這類）的介面：每個元件吃哪些參數、輸出逐格圖片還是由 ffmpeg 直接畫。
- 一支片做好幾個鉤子版本時，是複製整份清單檔，還是在清單檔裡列出替換規則。
- 由逐字稿產生字幕時，斷句的規則；以及人工改過的字幕文字放在清單檔的哪裡（CSV 是每列一個 `subtitle`）。
