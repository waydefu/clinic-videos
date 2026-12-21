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

## 參考來源（2026-12-21 讀取）

- FFmpeg 濾鏡文件（trim、concat、loudnorm、ebur128、silencedetect、blackdetect、tonemap、fps）：https://ffmpeg.org/ffmpeg-filters.html
- FFmpeg 6.1 行為：Ubuntu noble 的 ffmpeg(1) man page（https://manpages.ubuntu.com/manpages/noble/man1/ffmpeg.1.html）與 FFmpeg `n6.1.1` 原始碼（`fftools/ffprobe.c`、`libavformat/avformat.h`、`libavfilter/af_loudnorm.c`、`f_ebur128.c`）
- Apple TN3145 HDR video metadata：https://developer.apple.com/documentation/technotes/tn3145-hdr-video-metadata
- Instagram 圖形 API Reel 規格：https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media
- Meta 播放端響度處理：https://engineering.fb.com/2023/04/11/video-engineering/high-quality-audio-xhe-aac-codec-meta/
- GitHub Actions ubuntu-24.04 映像沒有預裝 ffmpeg：https://github.com/actions/runner-images/blob/main/images/ubuntu/Ubuntu2404-Readme.md
