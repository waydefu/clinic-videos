# 品質定義

「做得好」分三層，每一層由不同的方式判斷。工作流的每一關檢查哪些項目，以本文件為準。

| 層 | 意思 | 誰判斷 |
| --- | --- | --- |
| 1. 不出錯 | 沒有技術上的硬傷，也沒有剪壞的地方 | 機器擋下，人只看機器標出的項目 |
| 2. 有質感 | 精緻，而且和品牌一致 | 機器把可疑處標出來，人判斷；判斷結果寫回品牌設定 |
| 3. 有效 | 觀眾停下來，而且看完 | 上線前只能依平台官方的創作建議判斷；有成效數據後再修正 |

**來源的分級**：「官方」是平台或軟體廠商的正式文件；「標準」是 Netflix、W3C、EBU 這類業界規範；「廠商」是業者的部落格或研究，參考用；「推論」是本專案自己的判斷。查證日期是 2026-12-21，標 ＊ 的列在 2026-12-22 重讀原文更正過；網址列在文末。

## 1. 不出錯

狀態欄：「已有」表示程式已經在做，括號裡是 `reel qc` 的檢查名稱（見 [reel](reel.md)）；「部分」表示機器只抓得到一部分；「待做」表示規格已定、還沒實作。「提醒」是指標出來給人看，不判不合格。

| 規則 | 門檻 | 來源 | 怎麼檢查 | 狀態 |
| --- | --- | --- | --- | --- |
| 輸出規格＊ | 9:16、H.264、方形像素、立體聲 AAC；預設 1080×1920、2K 為 1440×2560；30 fps 固定幀率、yuv420p、48 kHz | 官方 [M1]（比例、編碼、方形像素、2K）、[I1]（4:2:0、23–60 fps、最高 48 kHz）；1080×1920 與剛好 30 fps 是本專案的選擇 | `ffprobe` | 已有（`spec`） |
| 上傳限制 | 3 秒到 15 分鐘、300 MB、畫面 25 Mbps、聲音 128 kbps 以內（量到超過 135 kbps 才提醒，編碼會有小幅誤差），索引在檔頭 | 官方 [I1] | `ffprobe`、讀檔頭 | 已有，提醒（`upload`） |
| 檔案沒有損壞、沒有少格 | 從頭到尾解碼沒有錯誤；格數等於剪輯表算出來的 | 推論 | 完整解碼一次 | 已有（`decode`、`frames`） |
| 聲音和畫面對齊 | 開頭與結尾都相差不超過 1 格＋50 ms | 推論 | `ffprobe` | 已有（`av_sync`）；只看音軌起訖，看不出嘴型 |
| 整體響度 | −15 LUFS-I ±0.5，峰值 ≤ −1.0 dBTP | 推論（見 [DESIGN](DESIGN.md) §6）；YouTube 是 −14 LUFS、−1 dBTP [B1 p601]，Meta 沒有公布 | `ebur128` | 已有（`loudness`、`true_peak`） |
| 兩邊都有聲音 | 左右相差 20 dB 以上，或混成單聲道後互相抵銷，不合格；相差 6 dB 以上提醒 | 推論 | 左、右、單聲道各量說話音量，整支片一次、每 2 秒一段再一次 | 已有（`channels`） |
| 剪點不掉字 | 剪點前後 0.5 秒內沒有 0.6 秒以上的靜音；比說話聲小 20 dB 以上就算靜音 | 推論（見 [DESIGN](DESIGN.md) §8） | 每 20 毫秒量一次音量 | 已有（`silence_at_cuts`）；底下有配樂時只能提醒 |
| 剪點不切到半個字＊ | 剪點不落在任何一個字的發音中間；成品重新辨識一次，字句完整 | 推論 | 剪點左右 40–80 毫秒有沒有聲音；語音辨識只給每個字的起點，單靠它分不出字中間，做法見 [DESIGN](DESIGN.md) §10 | 部分：緊貼聲音的剪點會提醒（`cuts_on_speech`），`relisten` 重新辨識後和字幕比對 |
| 剪接點的聲音要淡變＊ | 每個聲音剪點交叉淡化 2 格 | 推論；教材的練習用過 2 格淡出 [B2 p254]，[A1] 沒有給格數 | `cut` 固定這樣接 | 已有（`cut`）；清單檔的檢查待做 |
| 安全區（投放廣告） | 上方至少 14%、下方約 35%、左右約 6% 不放文字、logo 和重要元素；1080×1920 為上 269、下 672、左右各 65 px | 官方 [M1] | 字卡座標對照遮罩；燒進畫面的字用 OCR | 已有：`render` 拒絕輸出超出範圍的字；版型圖和素材裡的字要人看 |
| 安全區（YouTube 直式廣告）＊ | 上 288、下 672、左 48、右 192 px（1080×1920） | 官方 [Y1]，已對照 PDF 圖面 | 同上 | 已有：`render` 拒絕輸出超出範圍的字；版型圖和素材裡的字要人看 |
| 對白字幕：行數與字數 | 最多 2 行，一行放得下就用一行；每行上限 16 字。本專案字級下，一行約 14 個全形字寬，以 14 為準 | 標準 [N1]；14 字見 [DESIGN](DESIGN.md) §8 | 讀字幕檔 | 已有（`subtitles`） |
| 對白字幕：速度＊ | 每秒超過 9 個字提醒，超過 11 個字不合格；標點不算，兩個數字或字母算一個字 | 標準 [N1]：9 是翻譯字幕的上限；11 是同語言（SDH）字幕的上限，本專案的字幕和說的話是同一種語言 | 字數 ÷ 顯示秒數 | 已有（`subtitle_timing`） |
| 對白字幕：標點＊ | 用全形標點；不用句號；行尾不放逗號、頓號；`！？` 不重複也不並用；刪節號只用一個 `…`（U+2026，不用 `⋯` 或連續句點）；數字用半形，不和中文數字混用；問句要有問號 | 標準 [N1]。例外：縮寫的句點、對話的連字號用半形 | 規則比對 | 部分（`subtitle_style`）：問號和數字混用要人看 |
| 對白字幕：時間＊ | 每句 0.8 到 7 秒；兩句之間隔 2 格，或隔 15 格以上；起點對齊換鏡頭的那一格，結尾在換鏡頭前 2 格 | 標準 [N2] | 字幕檔＋剪點 | 已有，提醒（`subtitle_timing`） |
| 每段字都來得及讀 | 沒有人唸的字：短於 2.0 秒或每秒超過 4.5 個字提醒，短於 1.0 秒或每秒超過 9 個字不合格。有人唸的字幕：速度同上，短於 1.2 秒提醒 | 2.0 秒和 4.5 個字是自訂（來自審片意見）；1.0、1.2 秒和沒人唸的 9 個字也是自訂；字幕的 9 和 11 個字見上面 [N1] | 清單檔的字、字幕表、特效片的 `shown` | 已有（`render` 的 `reading_time`，見 [TIMELINE](TIMELINE.md)）；素材裡沒有列進 `shown` 的字要人看 |
| 閃爍＊ | 任何一秒內閃爍不超過 3 次。一次閃爍＝相對亮度一升一降各 0.1 以上，且暗的一側低於 0.8；面積達到任一 341×256 區塊的四分之一才算 | 標準 [W1]；以手機上 360 px 寬觀看換算 | 縮小成 18×32 格後逐格算亮度 | 已有（`flashing`）；大面積紅色閃爍要人看 |
| 閃一格的畫面＊ | 1–2 格的鏡頭不合格，3–5 格提醒 | 標準 [S1]（沒有給格數，格數是推論） | 畫面跳進又跳出＋剪輯表的段長 | 已有（`short_shots`） |
| 黑畫面、停住的畫面＊ | 不能有，除非是刻意設計 | 推論 | `blackdetect`、`freezedetect` | 已有，提醒（`black_frames`、`frozen_picture`） |
| 同一個鏡頭重複出現 | 不能有，除非是刻意設計 | 推論（2026-12 的一支片曾漏掉這個錯） | 剪輯表有沒有用到同一段素材；成片畫面互相比對 | 已有（`repeated_shots`）：同一段素材用兩次半秒以上不合格，畫面相同只提醒；放大過的重複只能從剪輯表看出來 |
| 剪輯清單檔本身 | 每一段都在素材範圍內、每個剪輯決定都寫了理由、引用的檔案存在且指紋相符 | 推論 | 讀清單檔，見 [TIMELINE](TIMELINE.md) | 已有（`render --check`） |

刻意的設計可以用 `--allow <檢查名稱>` 降成提醒，理由寫進審片紀錄。

**這套對白字幕規則只管「把說的話打出來」的字幕。** 強調重點用的大字、問句卡、標語不套用；這些依品牌設定。

## 2. 有質感

這一層的官方文件多半只給做法、不給數字。有數字的列在這裡；沒有數字的，由品牌設定提供預設值，再依業主意見調整（見下一節）。

| 規則 | 做法或數字 | 來源 | 機器能做的 |
| --- | --- | --- | --- |
| 聲音處理的順序 | 先辨識聲音種類，再處理人聲、配樂、音效，最後才調整體響度；每條音軌只放一種聲音 | 官方 [B3 p97] | 檢查處理順序 |
| 先去哼聲再降噪 | 有電源哼聲時先去除，再降噪；台灣市電 60 Hz | 官方 [B2 p413]、[A2] | 頻譜檢查 60／120 Hz 的尖峰 |
| 人聲大小 | 以峰值表計：平均約 −12 dB，正常範圍 −18 到 −9 dB | 官方 [B2 p346]、[B1 p537] | 逐段量峰值與 RMS |
| 配樂和背景音 | 最大聲處也要比最小聲的人聲小；書上範例：背景音約 −20 dBFS、配樂約 −18 dBFS | 官方 [B2 p363] | 分軌量峰值 |
| 有人說話時壓低配樂 | 自動壓低的預設是 2.7 dB，壓到 10 dB 被書上當成錯誤示範，「變化要細微」；手動調整的範例是沒人說話時把配樂拉高 8 到 11 dB | 官方 [B2 p585]、[B1 p564–565] | 比較有、無人聲時段的配樂大小 |
| 人聲加強別開到最大 | AI 人聲分離開滿會把環境感一起去掉，要調低才自然 | 官方 [B2 p421]、[A3] | 人聽 |
| 剪訪談：取句 | 每段只取幾秒；不能剪到曲解受訪者原意 | 官方 [B1 p46] | 人判斷；機器列出每段的前後文 |
| 剪訪談：別剪太緊 | 停頓也是說話的一部分；句子之間要留氣口 | 官方 [B2 p173]、[B1 p69–71] | 量句間停頓，標出過短的地方 |
| 贅字和停頓 | 刪掉「嗯、呃」和過長的停頓，刪完不能讓說話聽起來斷斷續續 | 官方 [B1 p381]；Premiere 有同類功能 [A4] | 語音辨識＋本專案的中文贅字表 |
| 跳接 | 同一個鏡頭被剪成前後兩段時，用輔助畫面蓋過去 | 官方 [B1 p89]、廠商 [A5] | 比對剪點前後畫面，找出沒被蓋住的跳接 |
| 聲音和畫面錯開切換 | 讓聲音比畫面早一點（J-cut）或晚一點（L-cut）；書上範例約 15 格到 1 秒 | 官方 [B1 p112、p208]、[A6] | 讀剪輯清單檔 |
| 文字動畫不要等速 | 等速移動看起來很機械，用緩入緩出 | 官方 [A7] | 檢查模板的動畫曲線 |
| 調色順序 | 先校正（白平衡、亮度），讓鏡頭之間一致，最後才做風格 | 官方 [B4 p34–36]、[A8] | 逐鏡頭量亮度與色偏，標出落差大的 |
| 亮度分布 | 暗部比黑點高約 5–10%；亮部遠低於 90% 的白點 | 官方 [B4 p39–40] | `signalstats` |
| 膚色 | 臉部最亮處落在亮度 50–75%；皮膚不可以比畫面其他地方更飽和；色相沒有單一標準 | 官方 [B4 p41、p161–162] | 偵測臉部後量亮度與飽和度 |
| 自動字幕前先拿掉音樂 | 辨識只聽人聲 | 官方 [C1] | 只對人聲軌做辨識 |
| 和品牌一致 | 字型、顏色、版型照品牌設定 | 推論 | 檢查模板參數 |

**觀眾分得出 AI 廣告。** 一份研究公司的調查發現，受試者憑直覺就認得出多數 AI 廣告，評價偏負面 [V1]（廠商研究，非同儕審查）。所以第 2 層不能省。

## 3. 有效（上線前）

| 規則 | 內容 | 來源 |
| --- | --- | --- |
| 開頭 | 前 3 秒講出主要訊息，前 6 秒內完成鉤子 | 官方 [T1] |
| 結構 | 鉤子 → 賣點 → 行動呼籲 | 官方 [T1] |
| 一支只講一件事 | brief 裡寫下「唯一要講的那句話」 | 推論，見 [WORKFLOW](WORKFLOW.md) |
| 預設開聲音看 | Meta 對音效的說法是「選用，但強烈建議」；同時配字幕，給不開聲音的人看 | 官方 [M1] |

## 品牌設定可調的項目

下列項目沒有任何官方文件給出數字，連教材也只舉範例。它們是風格選擇，不是對錯題，所以放在每個客戶的品牌設定（格式見 [TIMELINE](TIMELINE.md)），先用預設值，再依業主意見調整：

| 項目 | 預設值 | 預設值從哪來 |
| --- | --- | --- |
| 手機上的字最小多大 | 1080 寬時 68 px | 本專案目前的字幕字級 |
| 字卡進場、出場 | 進場 12 格；逐字跳出時每字間隔 0.2 秒、放大回彈 0.1 秒 | 教材範例 [B1 p95、p147]；2026-12 實際交件 |
| 聲音和畫面錯開多久 | 0.5 秒 | 教材範例區間的中間值 |
| 有人說話時壓低配樂幾 dB | 3 dB | 教材的自動壓低預設 2.7 dB |

業主每提出一次這類意見（例如「字不要太大，顏色不要太深」），就改這個客戶的設定，並在品牌設定的規則紀錄裡寫下日期與原話，下一支片自動套用。

## 參考來源（2026-12-21 讀取）

- [M1] Meta 廣告指南：Instagram Reels 影片廣告（官方；安全區、解析度、字幕與音效的說法已逐句核對）：https://www.facebook.com/business/ads-guide/update/video/instagram-reels
- [I1] Instagram 圖形 API：Reel 規格（官方開發者文件；網址見 [DESIGN](DESIGN.md) 的參考來源）
- [Y1] YouTube 直式影片廣告安全區（官方 PDF）：https://services.google.com/fh/files/helpcenter/ytadsafezones.pdf
- [T1] TikTok 廣告創意最佳做法（官方）：https://ads.tiktok.com/help/article/creative-best-practices?lang=en
- [N1] Netflix 繁體中文字幕風格指南（標準；第 I 節是翻譯字幕，第 II 節是同語言的 SDH 字幕；字數、速度、標點已逐句核對）：https://partnerhelp.netflixstudios.com/hc/en-us/articles/215994807
- [N2] Netflix 字幕時間指南（標準；以 24 fps 撰寫，30 fps 的半秒是 15 格）：https://partnerhelp.netflixstudios.com/hc/en-us/articles/360051554394-Timed-Text-Style-Guide-Subtitle-Timing-Guidelines
- [W1] W3C WCAG 2.2，Three Flashes or Below Threshold（標準）：https://www.w3.org/WAI/WCAG22/Understanding/three-flashes-or-below-threshold.html
- [S1] SVT 交件品管要求（標準，播出單位）：https://b2b.svt.se/program/komplett-leverans/technical-specifications/general-requirements-all-forms-of-delivery/quality-control-qc.html
- [B1] Blackmagic Design，*DaVinci Resolve 20 Editor's Guide*（官方教材；頁碼為 PDF 頁碼）：https://documents.blackmagicdesign.com/UserManuals/DaVinci-Resolve-20-Editors-Guide.pdf
- [B2] Blackmagic Design，*DaVinci Resolve 20 Fairlight Audio Post*（官方教材；PDF 頁碼）：https://documents.blackmagicdesign.com/UserManuals/DaVinci-Resolve-20-Fairlight-Audio-Post.pdf
- [B3] Blackmagic Design，*DaVinci Resolve 20 New Features Guide*（官方）：https://documents.blackmagicdesign.com/SupportNotes/DaVinci_Resolve_20_New_Features_Guide.pdf
- [B4] Blackmagic Design，*DaVinci Resolve 20 Colorist Guide*（官方教材；PDF 頁碼）：https://documents.blackmagicdesign.com/UserManuals/DaVinci-Resolve-20-Colorist-Guide.pdf
- [A1] Apple Final Cut Pro 使用手冊：交叉淡化（官方）：https://support.apple.com/guide/final-cut-pro/crossfade-audio-ver66d503b23/mac
- [A2] Apple Final Cut Pro 使用手冊：加強音訊（官方）：https://support.apple.com/guide/final-cut-pro/enhance-audio-verc1fab873/mac
- [A3] Adobe 社群官方公告：Premiere Pro 的 Enhance Speech：https://community.adobe.com/announcements-732/now-released-enhance-speech-in-premiere-pro-313485
- [A4] Adobe Premiere Pro 說明：Text-Based Editing、Detect and delete pauses（官方說明網站拒絕自動讀取，內容只取自搜尋摘要，未逐頁核對，網址未記錄）
- [A5] Adobe：跳接（廠商文章）：https://www.adobe.com/ca/creativecloud/video/discover/jump-cut.html
- [A6] Apple Final Cut Pro 使用手冊：分離剪輯（官方）：https://support.apple.com/guide/final-cut-pro/create-split-edits-ver1632d82c/mac
- [A7] Adobe Learn：After Effects 調整關鍵影格（官方）：https://www.adobe.com/learn/after-effects/web/adjusting-keyframes-dynamic-movement
- [A8] Adobe Learn：Premiere Pro 調色技巧（官方）：https://www.adobe.com/learn/premiere-pro/web/color-correction-techniques
- [C1] CapCut 說明：自動字幕（官方）：https://www.capcut.com/help/auto-captions-in-capcut
- [V1] NIQ：消費者對 AI 生成廣告的態度（廠商研究）：https://nielseniq.com/global/en/news-center/2024/niq-research-uncovers-hidden-consumer-attitudes-toward-ai-generated-ads/

**醫療廣告法規**：醫療類案件要投放廣告時，另外照 [MEDICAL-ADS-TW](MEDICAL-ADS-TW.md) 檢查（治療前後對比不得出現在廣告、患者分享要加警語等）。
