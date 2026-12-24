# 剪輯清單檔與品牌設定（格式第 1 版）

剪輯清單檔記下「這支片怎麼剪」：用哪些素材、哪一段、蓋什麼、放什麼字、配什麼聲音，以及每個決定的理由。品牌設定記下「這個客戶的東西長什麼樣」。修改影片＝改清單檔，不改程式。

`reel render` 照這兩份檔案輸出成片並自動品管；指令、輸出的檔案和每一項檢查見 [reel](reel.md)。兩者都用 JSON；範本在 [templates/](../templates/)。

## 座標與時間

- 位置和大小一律以 **1080×1920** 為準，輸出別的尺寸時自動換算。`x`、`y` 是字或圖的**中心點**。
- `in`、`out`、`cover.over` 是**素材**的秒數（語音辨識給的就是這個），對齊到整數格。
- `at` 是**成片**的位置：`{"item": "段落 id", "at": 1.2}` 是那一段開始後 1.2 秒，前面變長變短時會跟著移動；直接寫數字是成片的秒數，只建議用在片頭。

## 剪輯清單檔：`timeline.vNN.json`

欄位拼錯會直接報錯，不會默默略過。任何物件都可以加 `note`。

| 欄位 | 必填 | 意思 |
| --- | --- | --- |
| `format` | 是 | 固定 `clinic-videos/timeline@1` |
| `version` | 是 | 要和檔名的 `vNN` 相同。同一案做另一個開頭時，檔名寫 `timeline.hookB.v01.json` |
| `changes` | 第 2 版起 | 這一版處理了什麼 |
| `case`、`parent`、`brief` | 否 | 只給人看 |
| `brand` | 是 | `brand.json` 的路徑 |
| `output` | 否 | `use`：`organic`（預設）、`meta_ads`、`youtube_ads`，決定安全區；`speed`：全片速度 0.5–2；`min_sec`、`max_sec`：允許的長度（不寫就是 3 和 900 秒） |
| `sources` | 是 | 每個檔案的 `path`、`sha256`（指紋，用 `render --check --pin` 寫入）、`license`、`made_by`（畫面是哪個程式畫的，見 [FX](FX.md)）。影片要是 `reel normalize` 做的工作檔；指紋不符就不輸出 |
| `sequence` | 是 | 畫面主線，第一段要是 `hook` |
| `cover` | 否 | 換掉一段畫面、聲音照舊 |
| `overlays` | 否 | 疊上去的字和圖 |
| `frame` | 否 | 這支片自己的版型：`image` 換掉品牌的版型圖；`texts` 是版型上的字（標語、療程名稱），`full` 的段落不出現 |
| `audio` | 否 | `music`、`sfx` |
| `captions` | 是 | `mode`：`none`、`burned_in_source`（素材本來就有字；可以加 `shown`：畫面上有哪些字的 JSON，`[{"text", "start", "end"}]`，秒數以成片計，只給檢查用；再加 `file`：口白的字幕表，只用來分辨哪些字有人唸，不會畫出來）、`generate`（加 `file`：字幕表，會畫出來） |
| `qc_allow` | 否 | 刻意的設計：`[{"check": "repeated_shots", "why": "片頭預告"}]`，把那項品管降成提醒；能放行的檢查見 [reel](reel.md) |

### `sequence`：段落

每段都要有 `id`、`section`（`hook`、`body`、`cta`）、`type`、`why`。`full: true` 表示不套版型，例如片尾卡。

| `type` | 欄位 |
| --- | --- |
| `clip` | `src`、`in`、`out`；`speed`（蓋過全片速度）；`framing`；`audio` |
| `card` | `sec` 或 `frames`；`background`（顏色）或 `image`；`texts` |
| `still` | `src`、`sec` 或 `frames`；`framing`；`texts` |

- `framing`：`zoom`（1 以上）、`dx`、`dy`（畫面寬高的比例，正數往右、往下看）、`push`（這一段裡慢慢再推近多少，0.08 是 8%）。
- `audio`：`mode`（`follow` 或 `mute`）、`gain_db`、`lead`（聲音比畫面早幾秒進來）、`tail`（聲音比畫面晚幾秒結束）。
- **接續的段落**：後一段的 `src` 相同、`in` 等於前一段的 `out`、速度也相同，就視為同一段話：聲音不斷、不掉格。用這個方法換框，不必動聲音。中間不能加 `lead`、`tail`，否則同一句會播兩次（程式會拒絕）。
- 其他剪點的聲音固定交叉淡化 2 格。

### `cover`、`overlays`、`texts`

- `cover`：`src`（影片或圖）、`in`（影片從哪裡開始）、`over: {"item", "from", "to"}`（被蓋段落的素材秒數）、`framing`、`why`。
- `overlays` 的字：`type: "text"`、`text`、`style`、`at`、`sec`、`why`；可加 `x`、`y`、`vertical`（直排）、`reveal`（每隔幾秒出一個字）。圖：`type: "image"`、`src`、`at`、`sec`、`x`、`y`、`width`、`why`。
- `card`、`still`、`frame` 的 `texts`：`text`、`style`，可加 `x`、`y`、`vertical`、`reveal`、`from`、`sec`。
- 文字裡 `｜` 是換行，`*重點*` 會換成品牌的 `key` 樣式。

### `audio`

- `music`：`src`、`in`、`at`、`until`、`gain_db`、`fade_in`、`fade_out`、`loop`。大小是**相對於人聲**自動算的：品牌設定的 `music_below_db`，有人說話時再低 `duck_db`；`gain_db` 是這一首的微調。有字幕表、整支卻沒有一句話時，素材的聲音只當現場聲，音樂不會再被壓到它下面。音樂不夠長又沒有 `loop` 會報錯。
- `sfx`：`src`、`at`（要在片子裡）、`gain_db`、`sec`（最多用幾秒；不寫就放完整個檔，上限 30 秒）。
- 整支片最後調到 −15 LUFS，峰值不超過 −1 dBTP，不必自己設定。

### 字幕表（CSV）

```csv
src,in,out,text,style
talk,12.40,14.10,這是第一句範例字幕,say
talk,14.10,15.90,*重點*兩個字會換樣式,say
talk,16.20,17.00,這是訪問者的範例問句？,ask
```

時間是**素材**的秒數，所以段落搬動、變速、重剪時，字幕自動跟著走，不必改這張表。`reel transcribe` 會產生草稿。用試算表改的話，存成「CSV UTF-8」（繁中 Windows 的 Excel 選一般「CSV」會存成 Big5，程式不收）；字裡有半形逗號時，整格用雙引號包起來。欄位缺了、欄名不認得、引號沒關都會報錯並寫第幾行；只把字清空、秒數留著，就是不顯示那一句。

`src` 是清單檔 `sources` 裡的名稱；`style` 是品牌設定的文字樣式：`say` 受訪者、`ask` 訪問者、`key` 整句重點。（）裡補上的字和句首的「名字：」會顯示，但重新辨識比對時不算說過的話。同一個素材的字幕時間不能重疊。`generate` 會同時寫一份 `.srt`；`burned_in_source` 有給 `file` 時，寫的是 `.heard.srt`（說了什麼、在第幾秒）。

## 品牌設定：`brand.json`

路徑相對於 `brand.json` 所在的資料夾。

| 欄位 | 意思 |
| --- | --- |
| `colors` | 名字對應 `#RRGGBB`；其他地方可以寫名字 |
| `fonts` | 每個字型的 `path` 與 `license`。要用固定字重的字型檔，不收可變字型（variable font） |
| `text` | 文字樣式：`font`、`size`（字的高度，px）、`color`、`outline`、`outline_px`、`box`（底色）、`italic`、`x`、`y`、`y_ads`（投廣告時的位置）、`fade`（秒）、`max_width`。字幕用 `say`、`ask`，行內重點用 `key` |
| `frame` | `image`：1080×1920、中間透明的 PNG；`content`：畫面放在哪裡 `[x, y, 寬, 高]`；`background`：底色 |
| `audio` | `music_below_db`（預設 16）、`duck_db`（3）、`highpass_hz`（0＝不用） |
| `checks` | `max_same_picture_sec`：同一個鏡頭同一個框最多幾秒（6）；`required_text`：一定要出現 2 秒以上的字；`avoid`：業主不要的字 |
| `rules` | 業主說過的偏好：日期、原話、改了什麼。只給人和代理看 |

## 這個格式做不到的

`render` 的畫面只有直接切，字是整句出現，或用 `reveal` 一個一個出現。去背、貼紙動畫、逐字變色、調色、淡化轉場先用 [FX](FX.md) 畫好，再用 `cover` 蓋上去。
