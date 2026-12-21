# 設計決定與實測

`tools/reel.py` 為什麼這樣做。前四項沿用之前在同一台機器上做影片自動剪輯時實測過的結論；數字都附日期，硬體或版本變了要重新量。

## 1. 每段長度切齊整數格，整條音軌一次重算

- **做法**：剪輯表的 `in`／`out` 各自換算成最近的影格（剛好在兩格正中間時取後一格；30fps 下每端最多差 1/60 秒），段長是兩者相減。出點以影像軌的長度檢查，不用整個檔案的長度：聲音軌比畫面長時，超出的部分會變成定格畫面。每段的聲音先補靜音（`apad`）再截到剛好等於該段影格的長度（`atrim`），最後整條一起接（`concat`），整支片只編一次 AAC。
- **原因**：每段各自編成 AAC 再接起來時，每段都會多出編碼器的前置空白（priming），段數一多，聲音就一點一點落後畫面。段落長度不是整數格時，畫面只能取整格，聲音卻照原長度，也會累積誤差。
- **怎麼驗證**：`qc` 比對影格數是否等於剪輯表算出的值，以及影像、聲音長度差是否不超過 1 格＋50 ms。

## 2. 剪點只取自工作檔

- **做法**：`cut` 只接受 `normalize` 轉過的工作檔（固定 30fps、SDR Rec.709、8-bit、48 kHz 立體聲），其他檔案直接拒絕並說明原因。
- **原因**：手機原片常是可變幀率（VFR）、帶旋轉資訊或 HDR。在這種檔案上讀到的秒數換成影格會漂移，所以先固定下來，剪點才有共同基準。這也是剪輯工作流「素材預檢」一節的要求。
- **VFR 怎麼判斷**：`r_frame_rate` 在 FFmpeg 原始碼註解裡明寫只是猜測，所以 `probe` 掃每個封包的時間戳，相鄰間隔的最大、最小值相差超過 1/4 格才算 VFR。
- **旋轉**：FFmpeg 6.1 只把旋轉放在 `side_data_list` 的 Display Matrix，舊的 `tags.rotate` 已經讀不到；轉檔時預設自動轉正，不要自己再加 `transpose`，否則會轉兩次。
- **HDR**：`color_transfer` 是 `smpte2084`（PQ）或 `arib-std-b67`（HLG），或帶有 Dolby Vision 設定紀錄，就判定為 HDR。iPhone 的 Dolby Vision 8.4 會標成 HLG，FFmpeg 當一般 HLG 解碼。

## 3. HDR 手機片用 CPU 做色調映射，不用 GPU

- **做法**：`zscale` 轉線性光 → `tonemap=hable` → `zscale` 轉回 Rec.709，全部在 CPU 上做。FFmpeg 官方文件只給了最簡單的範例（`tonemap=clip`）；這條較長的寫法來自社群，是在下面的實拍素材上驗證過才採用。輸入的傳遞函數、原色、矩陣都明確寫出（`tin=`、`pin=bt2020`、`min=bt2020nc`），不靠檔案標記。
- **實測**（2026-12-06，iPhone 1080p30 HEVC Main10 HLG，10 秒）：

  | 做法 | 速度 | 畫面 |
  | --- | --- | --- |
  | CPU `zscale`＋`tonemap=hable` | 約 17–21 fps | 自然、邊緣乾淨，採用 |
  | GPU `libplacebo` | 約 26 fps | 人物動作時邊緣出現錯位區塊，不能交件 |
  | 只轉色域、不做色調映射 | 約 50 fps | 亮部過曝、膚色偏橘 |

  GPU 的錯位用同一段 5 秒對照過，換編碼器也一樣，問題出在 GPU 色調映射本身（ARM64 Android 手機上的 Vulkan 驅動，機制未查明）。整體 SSIM 只掉約 0.01，所以要放大人物邊緣才看得出來。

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

  合成畫面比真實拍攝好壓縮，實際素材會慢一些。依 2K 的數字推估，89 秒的成片大約 1–2 分鐘。手機硬體編碼雖然快很多（4K 約 100 fps），但多了素材路徑限制和背景程序管理的風險，這個長度用不到。

## 6. 響度校正：兩趟，而且要確認真的是線性模式

- 第一趟量測，第二趟把量到的值傳回 `loudnorm`，讓它整體等比例調整（linear）。只有在調整後峰值不超過上限、音量起伏不超過 LRA 上限時才會是線性；否則 FFmpeg **不會報錯**，而是安靜地改用會壓縮動態的 dynamic 模式。`cut` 會讀第二趟的結果，`qc` 遇到 dynamic 會提醒。
- **踩過的坑**（2026-12-21）：`loudnorm` 把量測值剛好等於 0 視為「沒有提供」。測試用的穩定音調量出 LRA＝0.00，第二趟就退回 dynamic。現在傳入前會把 0 換成 0.01。
- −15 LUFS 是本專案剪輯工作流定的目標，**不是平台的官方規定**：Meta 沒有公布 Reels 的響度目標，響度交給播放端依中繼資料調整。

## 7. 交付規格

- 預設 1080×1920；`--size 1440x2560` 輸出 2K。
- Instagram 圖形 API 的 Reel 規格（官方開發者文件）：MP4／MOV、moov 在檔頭、H.264 或 HEVC、closed GOP、4:2:0、23–60 fps、寬度上限 1920、建議 9:16、影像 VBR 最高 25 Mbps、聲音 AAC 最高 48 kHz、128 kbps，3 秒到 15 分鐘，300 MB 以內。`cut` 用 `+faststart`、碼率上限 20 Mbps、AAC 128 kbps 去對齊。
- 這是 API 上傳的規格。手機 App 上傳的官方說明頁是動態產生的，抓不到原文，沒有引用。
- 尚未驗證：API 文件要求「沒有 edit list」，而 MP4 預設會用 edit list 處理 AAC 的前置空白；關掉後聲音可能提前約 21 ms。實際上傳前要測。

## 8. 品管的判準

- **響度**：−15 LUFS-I ±0.5，True Peak ≤ −1.0 dBTP，AAC 編碼後量。`--loudnorm` 的峰值目標設 −1.5，多留 0.5 dB，因為 AAC 編碼後峰值可能升高；但這 0.5 dB 不保證夠（突波多的聲音實測升高超過 1 dB），所以最後以 `qc` 量到的值為準，不合格時再加限幅（`alimiter`）重做音軌。
- **剪點無聲**：剪點前後 0.5 秒內出現 0.6 秒以上低於 −45 dB 的聲音，判不合格。之前一支成片在約 7–8 秒處掉字，整體響度卻完全合格，所以要另外掃描。正常說話的換氣停頓通常短於 0.6 秒；門檻可用參數調整。
- **字幕寬度**：1080 寬、字級 68 px、左右留白後，一行約放得下 14 個全形字。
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
- **資源**：在手機上，一次只跑一支 ffmpeg（抽縮圖也算），編碼加 `-threads 4` 並調小 x264 預讀；預覽先出 1080×1920，定稿才出 2K。曾經同時跑 2K 編碼、另一支解碼和背景測試，記憶體耗盡，整個終端環境被系統結束。

### 候選工具（2026-12-21 查 GitHub、PyPI、Hugging Face）

| 類別 | 工具 | 授權 | 下載量／需求 | 備註 |
| --- | --- | --- | --- | --- |
| 語音辨識 | [SenseVoice](https://github.com/FunAudioLLM/SenseVoice)，經 [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) 執行 | 程式 MIT／Apache-2.0；模型 [FunASR Model License](https://github.com/modelscope/FunASR/blob/main/MODEL_LICENSE)（可使用、修改、分享，須註明出處） | int8 模型 165 MB，不需 PyTorch | 中文較強；會標出笑聲、背景音樂、咳嗽等事件。**已採用**（見下方實測） |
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
- 先用 ffmpeg 抽 16 kHz 單聲道 WAV，`num_threads=2`。幾段 3–10 秒的聲音辨識完，系統可用記憶體還有 5 GB 以上。
- **整段辨識**：每個字有起點時間，誤差約 0.05 秒，比對 10 毫秒的音量曲線就能把剪點放在字和字之間的安靜處。
- **事件標記沒用，文字有用**：整段的事件標籤一律是 `Speech`，不會標成笑聲。但用 0.6 秒的窗口、每 0.1 秒滑一次，笑聲會被轉成「好好好」「呵呵」這類字。哪幾個窗口出現這類字，笑聲就在那段時間。
- **修改後再辨識一次成品**：確認剪接處沒有殘留的笑聲，句首沒有上一個字的尾巴，句尾沒有被切斷，口吃也拿掉了。字幕動畫的出字時間也照每個字的時間來排。
- 實際抓到的錯誤有三個：①封面句的起點落在上一個字裡；②句尾切在最後兩個字中間；③口吃的半個字被聽成「跳針」。這三個都是只看音量曲線看不出來的。

## 參考來源（2026-12-21 讀取）

- FFmpeg 濾鏡文件（trim、concat、loudnorm、ebur128、silencedetect、blackdetect、tonemap、fps）：https://ffmpeg.org/ffmpeg-filters.html
- FFmpeg 6.1 行為：Ubuntu noble 的 ffmpeg(1) man page（https://manpages.ubuntu.com/manpages/noble/man1/ffmpeg.1.html）與 FFmpeg `n6.1.1` 原始碼（`fftools/ffprobe.c`、`libavformat/avformat.h`、`libavfilter/af_loudnorm.c`、`f_ebur128.c`）
- Apple TN3145 HDR video metadata：https://developer.apple.com/documentation/technotes/tn3145-hdr-video-metadata
- Instagram 圖形 API Reel 規格：https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media
- Meta 播放端響度處理：https://engineering.fb.com/2023/04/11/video-engineering/high-quality-audio-xhe-aac-codec-meta/
- GitHub Actions ubuntu-24.04 映像沒有預裝 ffmpeg：https://github.com/actions/runner-images/blob/main/images/ubuntu/Ubuntu2404-Readme.md
