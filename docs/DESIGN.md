# 設計決定與實測

`tools/reel.py` 為什麼這樣做。前四項沿用之前在同一台機器上做影片自動剪輯時實測過的結論；數字都附日期，硬體或版本變了要重新量。

## 1. 每段長度切齊整數格，整條音軌一次重算

- **做法**：剪輯表的 `in`／`out` 各自換算成最近的影格（剛好在兩格正中間時取後一格；30fps 下每端最多差 1/60 秒），段長是兩者相減。出點以影像軌的長度檢查，不用整個檔案的長度：聲音軌比畫面長時，超出的部分會變成定格畫面。每段的聲音先補靜音（`apad`）再截到剛好等於該段影格的長度（`atrim`），整支片只編一次 AAC。
- **原因**：每段各自編成 AAC 再接起來時，每段都會多出編碼器的前置空白（priming），段數一多，聲音就一點一點落後畫面。段落長度不是整數格時，畫面只能取整格，聲音卻照原長度，也會累積誤差。
- **剪點的聲音**：每段前後各多取 1 格，和鄰段交叉淡化 2 格，中心對準剪點。這樣有淡變又不吃掉第一個、最後一個字。原本每段開頭、結尾各淡 8 毫秒，中間會凹下去。實測（2026-12-22）：除了片頭 8 毫秒的淡入、交疊處和片尾的淡出，其餘取樣和工作檔完全相同；接點的音量在 ±0.3 dB 內（從素材第 0 格開始的段落最多小 1 dB，因為前面沒有聲音可以交疊）。
- **連續的列算同一段**：同一個素材，這一列的入點就是上一列的出點時，只換字幕，不算剪點，也不淡變。長句拆成兩句字幕，不會在聲音上留下痕跡。
- **怎麼驗證**：`qc` 比對影格數是否等於剪輯表算出的值，以及影像、聲音的開頭與結尾是否對齊。測試用畫面上印編號的合成片，逐格核對成片。

## 2. 剪點只取自工作檔

- **做法**：`cut` 只接受 `normalize` 做的工作檔（固定 30fps、SDR Rec.709、8-bit、48 kHz 立體聲），其他檔案直接拒絕並說明原因。`normalize` 會在檔案的 comment 欄寫上版本記號 `reel working file 2`，`cut` 認這個記號；做法改到舊工作檔不能再用時，就把號碼加一。
- **為什麼要認記號**：檔案看起來合格還不夠。`cut` 讓同一個素材的連續段落共用一個解碼器（見 §11），前提是每個 GOP 都能獨立解碼（closed GOP）；開放式 GOP 的檔案格數正確、畫面卻是錯的（實測 210 格只有約 70 格正確），`qc` 看不出來。
- **原因**：手機原片常是可變幀率（VFR）、帶旋轉資訊或 HDR。在這種檔案上讀到的秒數換成影格會漂移，所以先固定下來，剪點才有共同基準。這也是剪輯工作流「素材預檢」一節的要求。
- **聲音對齊畫面**（2026-12-22）：手機的聲音常比畫面晚幾十毫秒才開始，錄音中斷時中間還會有洞。原本 `cut` 會把第一段的聲音提早同樣的長度；`.mov` 的 PCM 音軌存不下洞，洞之後的聲音全部提早，而長度檢查照樣合格。現在 `normalize` 和 `cut` 都用 `aresample=async=1:min_hard_comp=0.02:first_pts=0` 把缺的補成靜音。實測晚 28、250 毫秒，以及 0.08、0.4 秒的洞，誤差都在 1 毫秒內。門檻用 0.02：預設的 0.1 會漏掉短的洞；0.01 遇到時間戳抖動 12 毫秒以上的檔案，會在好的聲音裡補補刪刪。
- **原片不會被蓋掉**：`normalize` 的輸出檔已經存在、又不是這一版 `normalize` 做的，或 `cut` 的輸出檔已經存在、旁邊沒有同名的 `.cuts.json`，就拒絕寫入（要蓋掉得加 `--force`）；輸出和輸入是同一個檔案時一律拒絕。
- **不帶走手機的資訊**：原片的中繼資料（地點、標題、作者、章節）在工作檔與成片裡都會去掉。
- **VFR 怎麼判斷**：`r_frame_rate` 在 FFmpeg 原始碼註解裡明寫只是猜測，所以 `probe` 掃每個封包的時間戳，相鄰間隔的最大、最小值相差超過 1/4 格才算 VFR。
- **旋轉**：FFmpeg 6.1 只把旋轉放在 `side_data_list` 的 Display Matrix，舊的 `tags.rotate` 已經讀不到；轉檔時預設自動轉正，不要自己再加 `transpose`，否則會轉兩次。
- **HDR**：`color_transfer` 是 `smpte2084`（PQ）或 `arib-std-b67`（HLG），或帶有 Dolby Vision 設定紀錄，就判定為 HDR。iPhone 的 Dolby Vision 8.4 會標成 HLG，FFmpeg 當一般 HLG 解碼。檔案層沒寫傳遞函數時，先看第一格解碼後的標記；還是不知道、又是 BT.2020 色彩時，不猜，請使用者加 `--transfer hlg|pq|sdr`。
- **SDR 也要換算**（2026-12-22）：BT.601、Display P3、全範圍（full range）的檔案，原本只改標記、不換算數值，顏色會偏。現在依檔案的標記換算到 Rec.709；用已知顏色的合成圖實測，誤差 3／255 以內。

## 3. HDR 手機片用 CPU 做色調映射，不用 GPU

- **做法**：`zscale` 轉線性光 → `tonemap=hable` → `zscale` 轉回 Rec.709，全部在 CPU 上做。FFmpeg 官方文件只給了最簡單的範例（`tonemap=clip`）；這條較長的寫法來自社群，是在下面的實拍素材上驗證過才採用。輸入的傳遞函數、原色、矩陣都明確寫出（`tin=`、`pin=bt2020`、`min=bt2020nc`），不靠檔案標記。
- **先降幀率再轉**（2026-12-22）：60fps 的素材先丟成 30fps 再做色調映射，輸出逐位元組相同，濾鏡的 CPU 時間少約三成。24、25fps 的素材相反，要轉完才補格。
- **實測**（2026-12-06，iPhone 1080p30 HEVC Main10 HLG，10 秒）：

  | 做法 | 速度 | 畫面 |
  | --- | --- | --- |
  | CPU `zscale`＋`tonemap=hable` | 約 17–21 fps | 自然、邊緣乾淨，採用 |
  | GPU `libplacebo` | 約 26 fps | 人物動作時邊緣出現錯位區塊，不能交件 |
  | 只轉色域、不做色調映射 | 約 50 fps | 亮部過曝、膚色偏橘 |

  GPU 的錯位用同一段 5 秒對照過，換編碼器也一樣，問題出在 GPU 色調映射本身（ARM64 Android 手機上的 Vulkan 驅動，機制未查明）。整體 SSIM 只掉約 0.01，所以要放大人物邊緣才看得出來。

- **已知偏差，還沒改**（2026-12-22）：`zscale` 預設用近似的 HLG 曲線，鮮豔的顏色會比原場景更飽和，膚色略偏暖（合成色塊差 6／255 以內）。第一個 `zscale` 加 `agamma=0` 就準確，但色調映射的 CPU 時間變約 2.7 倍。要先用實拍素材比較膚色，再在手機上量速度，才決定要不要改成預設。

## 4. 手機硬體解碼只用在 8-bit 4:2:0

- 在 Qualcomm 的硬體解碼器上，10-bit HDR、HEVC Rext、`gbrp` 這類格式會讓解碼器無限迴圈、不退出（2026-12-05 實測）。
- `reel` 只用 CPU 的 `libx264`，所以不受影響。之後如果要加手機硬體加速，只能開給 `yuv420p`／`yuvj420p` 的素材。

## 5. 速度：CPU 編 1080×1920 就夠快

- 之前的實測（2026-12-04，Ubuntu 24.04 ARM64 PRoot，`libx264 -preset veryfast -crf 18`）：2K 每秒約 23 格。
- 這次的實測（2026-12-21，同一環境，合成畫面）：

  | 步驟 | 素材 | 時間 |
  | --- | --- | --- |
  | `normalize` | 60 秒 1080p | 13 秒 |
  | `cut --loudnorm` | 3 段共 45 秒 → 1080×1920 | 16 秒 |
  | `qc` | 45 秒成片 | 3 秒 |

  這是 2026-12-22 改版前的數字；改版後只在雲端機器上比過（§11），手機要重新量。合成畫面比真實拍攝好壓縮，實際素材會慢一些。依 2K 的數字推估，89 秒的成片大約 1–2 分鐘。手機硬體編碼雖然快很多（4K 約 100 fps），但多了素材路徑限制和背景程序管理的風險，這個長度用不到。

## 6. 響度校正：兩趟，而且要確認真的是線性模式

- 第一趟量測，第二趟把量到的值傳回 `loudnorm`，讓它整體等比例調整（linear）。只有在調整後峰值不超過上限、音量起伏不超過 LRA 上限時才會是線性；否則 FFmpeg **不會報錯**，而是安靜地改用會壓縮動態的 dynamic 模式。`cut` 會讀第二趟的結果，`qc` 遇到 dynamic 會提醒。
- **踩過的坑**（2026-12-21）：`loudnorm` 把量測值剛好等於 0 視為「沒有提供」。測試用的穩定音調量出 LRA＝0.00，第二趟就退回 dynamic。現在傳入前會把 0 換成 0.01。
- −15 LUFS 是本專案剪輯工作流定的目標，**不是平台的官方規定**：Meta 沒有公布 Reels 的響度目標，響度交給播放端依中繼資料調整。

## 7. 交付規格

- 預設 1080×1920；`--size 1440x2560` 輸出 2K。
- Instagram 圖形 API 的 Reel 規格（官方開發者文件）：MP4／MOV、moov 在檔頭、H.264 或 HEVC、closed GOP、4:2:0、23–60 fps、寬度上限 1920、建議 9:16、影像 VBR 最高 25 Mbps、聲音 AAC 最高 48 kHz、128 kbps，3 秒到 15 分鐘，300 MB 以內。`cut` 用 `+faststart`、碼率上限 20 Mbps、AAC 128 kbps 去對齊。
- 這是 API 上傳的規格。手機 App 上傳的官方說明頁是動態產生的，抓不到原文，沒有引用。
- 尚未符合：API 文件和 Meta 的 Reels 廣告頁都說檔案不要有 edit list，而 `cut` 的輸出有。只關掉它（`-use_editlist 0`）聲音會早約 45 毫秒，因為 B-frame 的延遲也靠它補（原本寫 21 毫秒，不對）；再加 `-bf 0` 可以對齊，但第一格會變長、平均幀率變成 29.79。所以維持原樣，實際上傳前要測。

## 8. 品管的判準

- **響度**：−15 LUFS-I ±0.5，True Peak ≤ −1.0 dBTP，AAC 編碼後量。`--loudnorm` 的峰值目標設 −1.5，多留 0.5 dB，因為 AAC 編碼後峰值可能升高；但這 0.5 dB 不保證夠（突波多的聲音實測升高超過 1 dB），所以最後以 `qc` 量到的值為準，不合格時再加限幅（`alimiter`）重做音軌。
- **剪點無聲**：剪點前後 0.5 秒內出現 0.6 秒以上的靜音，判不合格。之前一支成片在約 7–8 秒處掉字，整體響度卻完全合格，所以要另外掃描。正常說話的換氣停頓通常短於 0.6 秒（`--min-silence`）。
- **多小聲才算靜音**（2026-12-22 改）：比說話聲小 20 dB 以上（`--silence-drop`）。原本用固定的 −45 dB，但實際房間有底噪，合成測試裡底噪到 −65 dB，掉了一整秒的字也判合格。說話聲取較大聲那一半的平均，停頓不會把它拉低。底下有配樂時，掉字的地方仍有音樂聲，只能提醒「這裡只剩背景聲」。
- **畫面**：整支片解碼一次，縮成 18×32 的灰階小圖，再用這些小圖找閃一格的畫面、閃爍和重複的鏡頭。跳接、放大切換、快速蒙太奇和幾乎不動的人，用合成片驗證過不會被誤判成重複或閃格；淡入黑、擦除這類中間格也不算閃格；3 格的閃白轉場會提醒。60–90 秒的片，這幾項的計算約 2 秒（雲端 x86 機器）。
- **左右聲道**（2026-12-22）：整支片量一次不夠。右聲道後半段壞掉時，壞掉的部分會被當成停頓，結果仍是合格；現在再以 2 秒為一段逐段看，只看音量接近說話聲的段落。
- **聲音中間的洞**：片段直接相接時，洞可能只存在時間戳裡，播放時是靜音，直接解碼卻看不到。量音量前先把洞補成靜音。
- **字幕寬度**：1080 寬、字級 68 px、左右留白後，一行約放得下 14 個全形字。
- **沒查到就說沒查**：找不到剪點檔或字幕檔時，報告寫 `NOT CHECKED`，不寫合格；指定的檔案不存在就直接報錯。原本檔名打錯會變成「沒有無聲」而合格。
- 這些都只是機器檢查得到的部分。剪口實聽、手機上實看，仍由人做。

## 9. 參考過的開源工具（2026-12-21）

| 工具 | 授權 | 做什麼 | 對本專案 |
| --- | --- | --- | --- |
| [auto-editor](https://github.com/WyattBlue/auto-editor) | Unlicense | 依靜音自動剪 | 借概念：之後可用靜音偵測建議剪點 |
| [OpenTimelineIO](https://github.com/AcademySoftwareFoundation/OpenTimelineIO) | Apache-2.0 | 剪輯決定交換格式 | 借概念：之後可選擇性匯出給剪輯軟體，不當核心依賴 |
| [whisper.cpp](https://github.com/ggml-org/whisper.cpp) | MIT | CPU 語音轉文字、可出 SRT | 最適合當選用的字幕草稿來源 |
| [ffmpeg-normalize](https://github.com/slhck/ffmpeg-normalize) | MIT | 包好的兩趟 loudnorm | 參考它處理邊界情況，不加依賴 |
| [editly](https://github.com/mifi/editly) | MIT | JSON 宣告式剪輯 | 借概念；要 Node、維護不活躍 |
| MLT／Shotcut／Kdenlive | LGPL-2.1／GPL-3.0 | 完整剪輯引擎 | 太重，略過 |
| MoviePy | MIT | Python 剪片 | 多一層抽象又較慢，略過 |
| Remotion | 自訂授權，非 OSI 開源（超過 3 人的公司要買授權） | React 產生影片 | 授權與技術棧都不合，略過 |
| WhisperX、stable-ts | BSD-2／MIT | 逐字時間對齊 | 前者要 PyTorch，後者已封存，略過 |

## 10. 代理聽不到聲音：怎麼找剪點（2026-12-21）

- **問題**：剪輯代理只讀得到文字和圖片，聽不到聲音。第一次實際剪片時，靠音量曲線和聲紋圖找一段笑聲，連錯三次：一次剪到只有背景音樂的空檔，一次剪到正在說的話，一次下刀太晚，笑聲開頭留在片裡。音量只分得出大小聲，分不出說話、笑聲和音樂；聲紋圖看得出形狀，認不出字。也沒辦法判斷一句話疊在音樂上是否聽得清楚。
- **目前可用的做法**：出一段「畫面上印原片時間」的短片給人聽，由人標出起訖秒數，代理再在那附近找最安靜的地方下刀。可靠，但每次修改都要人聽一次。
- **要補的能力**：本機語音辨識，拿到每個字的時間；最好也能標出笑聲、背景音樂這類聲音事件。真實素材含病患聲音，不用雲端語音服務。
- **資源**：在手機上，一次只跑一支 ffmpeg（抽縮圖也算），編碼用 `-threads 4`、解碼用 `-threads 2`（`reel` 已內建；`veryfast` 的預讀本來就短，不必再調）；預覽先出 480P（`--size 480x854`），定稿才出 2K。曾經同時跑 2K 編碼、另一支解碼和背景測試，記憶體耗盡，整個終端環境被系統結束。

### 候選工具（2026-12-21 查 GitHub、PyPI、Hugging Face）

| 類別 | 工具 | 授權 | 下載量／需求 | 備註 |
| --- | --- | --- | --- | --- |
| 語音辨識 | [SenseVoice](https://github.com/FunAudioLLM/SenseVoice)，經 [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) 執行 | 程式 MIT／Apache-2.0；模型 [FunASR Model License](https://github.com/modelscope/FunASR/blob/main/MODEL_LICENSE)（可使用、修改、分享，須註明出處） | int8 模型下載 165 MB、解壓約 237 MB，不需 PyTorch | 中文較強；會標出笑聲、背景音樂、咳嗽等事件。**已採用**（見下方實測） |
| 語音辨識 | [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | MIT | small 模型 486 MB＋套件約 60 MB | 通用、每字時間；ffmpeg-skill 的字幕功能用它 |
| 語音辨識 | [whisper.cpp](https://github.com/ggml-org/whisper.cpp) | MIT | 模型另載 | C++，ARM 上快，不需 Python |
| 語音辨識 | [whisperX](https://github.com/m-bain/whisperX) | BSD-2 | 需 PyTorch | 時間對齊最準，手機上太重 |
| 人聲處理 | [demucs](https://github.com/adefossez/demucs) | MIT | 需 PyTorch | 人聲與音樂分離；可救被音樂蓋住的句子，但慢 |
| 剪片技能 | [ffmpeg-skill](https://github.com/kajisho5/ffmpeg-skill) | MIT | npm 套件約 4 MB | 41 個本機工具：去空白與語氣詞、逐字動畫字幕、交付檢查。官方安裝會寫入 `~/.claude/skills/`，本機改放別處直接呼叫 |
| 剪片技能 | [agent-video-toolkit](https://github.com/digitalsamba/agent-video-toolkit) | MIT | — | 剪片、動畫、字幕工具合集 |
| 剪片技能 | [hyperframes](https://github.com/heygen-com/hyperframes) | Apache-2.0 | 需無頭瀏覽器 | 網頁技術做動態圖文；手機上偏重 |
| 代理剪輯器 | [video-use](https://github.com/browser-use/video-use) | MIT | 需 ElevenLabs 金鑰 | 照逐字稿剪、會標笑聲；**聲音要上傳雲端，不用** |
| 代理剪輯器 | [OpenChatCut](https://github.com/0xsline/OpenChatCut) | AGPL-3.0 | 桌面介面 | 多軌時間軸，AI 與人共用工具；手機上不實際 |
| 代理剪輯器 | [MakeMyClip editor](https://github.com/MakeMyClip/editor) | MIT | MCP | 會剪空白與重複句；很新，觀望 |
| 代理剪輯器 | [OpenCut](https://github.com/OpenCut-app/OpenCut) | MIT | 網頁 | 給 AI 的介面還在規劃 |
| 代理剪輯器 | [kinocut](https://github.com/KyaniteLabs/kinocut) | Apache-2.0 | MCP | 動畫依賴 Remotion（非 OSI 開源） |

### 別的代理怎麼做（2026-12-21，請 GPT 代理調查後逐項核對）

- **共同做法**：都靠逐字稿，不靠聽。先轉出每個字的時間碼，代理照逐字稿提剪輯建議，人看預覽核准，再輸出並複查。例：[chatgpt-video-editing-skills](https://github.com/Jaycheng1103/chatgpt-video-editing-skills)（MIT，繁中，給 Codex／ChatGPT 用）與 video-use，兩者都用 ElevenLabs 雲端轉寫，前者每次上傳前要使用者明確同意。
- **本專案不能照搬雲端轉寫**：病患聲音不出裝置。另外要記得，代理讀到的逐字稿和影格本身也會送進雲端模型的對話，所以逐字稿只拿來定位剪點，不貼進 issue、PR 或倉庫。
- **GPT 補充、已核對存在的工具**：

| 用途 | 工具 | 授權 | 大小 | 限制 |
| --- | --- | --- | --- | --- |
| 笑聲／非語音聲音 | sherpa-onnx 音訊標記：[zipformer-small](https://k2-fsa.github.io/sherpa/onnx/audio-tagging/pretrained_models.html)（壓縮檔 111 MB）、ced-tiny（28 MB） | 程式 Apache-2.0；權重授權未核實 | 見左 | 每個時間窗給一個分數，不給精確起訖；只當初篩，剪點仍要人確認 |
| 可懂度 | [pystoi](https://github.com/mpariente/pystoi) | MIT | 無模型 | 需要一條乾淨人聲當參考；分數不能取代人耳 |
| 人聲與音樂分離 | sherpa-onnx 的 Spleeter 兩軌版 | Spleeter 程式 MIT；轉換後權重未核實 | 35–48 MB | 原本針對歌曲，不保證能救回訪談 |
| 開場壓低配樂 | FFmpeg `sidechaincompress` | 隨 FFmpeg | 無模型 | 要有分開的人聲與音樂軌；混好的成片拆不開 |
| 逐字動畫字幕 | ASS 字幕的 `\k`、`\kf`、`\t` 標籤，經 libass 燒入 | ISC | 無模型 | 動畫照時間碼走，時間錯就跟著錯 |

- **GPT 的建議順序**：SenseVoice 轉逐字時間碼 → 音訊標記把疑似笑聲列成「待聽區間」，不自動剪 → 開場句出原版與壓低配樂版，請沒看過字幕的人用手機喇叭聽，複述第一句。代理負責定位、出片、列疑點，聽感由人確認。

### 實測：SenseVoice 找剪點（2026-12-21）

- 安裝：`python3 -m venv ~/.local/share/asr-venv`，裝 `sherpa-onnx==2.0.4`、`numpy`、`soundfile`（只用預先編好的套件）；模型 `sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09`，下載後先比對 GitHub 發行頁的 SHA-256。在 PRoot 裡解壓要加 `--no-same-permissions --no-same-owner`。
- **版本要選對**（2026-12-22 更正）：`2025-09-09` 是用粵語資料微調的版本，國語逐字稿會認錯語言、少標點。國語訪談改用原版 `sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17`。
- 先抽 16 kHz 單聲道 WAV：`ffmpeg -i work.mov -map 0:a:0 -ac 1 -af aresample=16000:async=1:first_pts=0 -c:a pcm_s16le x.wav`。少了 `first_pts=0`，聲音比畫面晚開始的檔案，每個字的時間都會偏掉同樣的長度。`num_threads=2`。
- **長片要切段**：一次辨識 3 分鐘要 1 GB 記憶體，5 分鐘在雲端機器上 1 分鐘內跑不完；切成 20 秒一段，記憶體固定約 400 MB。切在停頓處，不切在固定秒數，否則接點的字會壞。
- **整段辨識**：每個字只有起點時間，沒有終點，誤差通常約 0.05 秒，最多約 0.12 秒；真實訪談的句子，開始會太晚、結束會太早，最多約 0.2–0.3 秒（[PITFALLS](PITFALLS.md) §2.1）。單靠它分不出剪點是不是在字的中間（合成語音實測只抓到約七成），要再比對 10 毫秒的音量曲線，把剪點放在至少 40 毫秒的安靜處。人聲和背景相差不到約 20 dB 時，請人聽。
- **事件標記只能初篩，文字有用**：第一次用粵語版時，整段的事件標籤一律是 `Speech`，不會標成笑聲。原版模型標得出一部分（合成測試的 1.5 秒窗口約一半）。另外，用 0.6 秒的窗口、每 0.1 秒滑一次，笑聲會被轉成「好好好」「呵呵」這類字。哪幾個窗口出現這類字，笑聲就在那段時間。
- **修改後再辨識一次成品**：確認剪接處沒有殘留的笑聲，句首沒有上一個字的尾巴，句尾沒有被切斷，口吃也拿掉了。字幕動畫的出字時間也照每個字的時間來排。
- 實際抓到的錯誤有三個：①封面句的起點落在上一個字裡；②句尾切在最後兩個字中間；③口吃的半個字被聽成「跳針」。這三個都是只看音量曲線看不出來的。

## 11. 段落再多，記憶體也不跟著漲（2026-12-22）

- **問題**：原本每一列開一個輸入，每個輸入有自己的解碼器和緩衝。40 列的 1080P 片要 2.7 GB，超過手機平常能空出來的記憶體；記憶體不夠時，系統會直接結束整個終端環境（§10 發生過）。
- **做法**：連續的段落寫進一份 ffconcat 清單（`inpoint`／`outpoint`），共用一個輸入。不必是同一個素材，但副檔名、時間基準、寬高和 H.264 profile 要相同，不同的放進同一份清單，畫面會壞或尺寸不對。各組先縮放、裁切成一樣大再接。讀的時候用 `select=concatdec_select` 去掉入點之前的格。每段的兩端都往前半格：時間戳四捨五入後，剛好落在入點上的格有時會被丟掉。只有一格的段落單獨成一組時，`concat` 會把它的長度算成 0，所以接好後再編一次格號。聲音仍然一段一個輸入（只解聲音，很省）。
- **實測**（雲端 4 核 x86-64，合成畫面，含 `--loudnorm`；手機上還沒量）：

  | 工作 | 原本 | 現在 |
  | --- | --- | --- |
  | 40 段 → 1080×1920 | 2682 MB、29.7 秒 | 396 MB、23.5 秒 |
  | 40 段、兩個素材交替 → 1080×1920 | 2632 MB | 396 MB、33.9 秒 |
  | 40 段 → 1440×2560 | 3314 MB、28.7 秒 | 569 MB、28.7 秒 |
  | `qc` | 153 MB、4.6 秒 | 116 MB、5.0 秒 |

- **還是會漲的情況**：寬高不同的素材一直交替（例如直拍、橫拍輪流），每換一次就多一個輸入。40 段實測約 2.2 GB。
- **限制**：只有 closed GOP 的檔案可以這樣讀，所以 `cut` 只收 `normalize` 做的工作檔（§2）。

## 參考來源（2026-12-21 讀取）

- FFmpeg 濾鏡文件（trim、concat、loudnorm、ebur128、blackdetect、freezedetect、astats、acrossfade、aresample、tonemap、fps）：https://ffmpeg.org/ffmpeg-filters.html
- FFmpeg 6.1 行為：Ubuntu noble 的 ffmpeg(1) man page（https://manpages.ubuntu.com/manpages/noble/man1/ffmpeg.1.html）與 FFmpeg `n6.1.1` 原始碼（`fftools/ffprobe.c`、`libavformat/avformat.h`、`libavfilter/af_loudnorm.c`、`f_ebur128.c`）
- FFmpeg concat demuxer（ffconcat 清單、`inpoint`／`outpoint`、`concatdec_select`）：https://ffmpeg.org/ffmpeg-formats.html#concat-1
- Apple TN3145 HDR video metadata：https://developer.apple.com/documentation/technotes/tn3145-hdr-video-metadata
- Instagram 圖形 API Reel 規格：https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media
- Meta 播放端響度處理：https://engineering.fb.com/2023/04/11/video-engineering/high-quality-audio-xhe-aac-codec-meta/
- GitHub Actions ubuntu-24.04 映像沒有預裝 ffmpeg：https://github.com/actions/runner-images/blob/main/images/ubuntu/Ubuntu2404-Readme.md
