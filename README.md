# clinic-videos（診所影片）

用程式剪輯診所衛教與受訪短片的工具，以及這些影片的腳本與分鏡。

把素材、業主要求和往期影片交給代理團隊，代理照 [docs/WORKFLOW.md](docs/WORKFLOW.md) 剪到成片；人只在開工前核對一次、最後看成片。`tools/reel.py` 負責機械的部分：素材預檢、本機語音辨識、照剪輯清單檔輸出有版型、字幕、配樂的直式短片、自動品管。用法見 [docs/reel.md](docs/reel.md)，設計決定與實測見 [docs/DESIGN.md](docs/DESIGN.md)。

## 目錄

| 路徑 | 放什麼 |
| --- | --- |
| `docs/` | 文件，從 [INDEX](docs/INDEX.md) 找 |
| `tools/` | 剪輯程式：`reel.py`（入口）、`reel_timeline.py`（輸出成片）、`reel_listen.py`（語音）、`reel_study.py`（學參考片）、`reel_checks.py`（檢查規則）、`reel_fonts.py`（讀字型）；`asr/` 安裝語音模型，`fx/` 畫特效片 |
| `templates/` | 品牌設定與剪輯清單檔的範本 |
| `.claude/` | Claude Code 的 `/clinic-film`、`/study-film` 指令，和工作流 `film-review`、`study-films` |
| `scripts/` | 倉庫檢查（`check-repo.sh`） |
| `.githooks/` | 提交前、推送前自動跑倉庫檢查 |
| `governance/` | GitHub 標籤和主分支規則的設定檔 |
| `tests/` | 測試 |
| `content/` | 影片腳本、分鏡、字幕（目前只有授權檔） |
| `cases/` | 各案的真實素材、剪輯清單檔與成品，**不進 git** |
| `output/` | 其他產出的影片，不進 git |

## 檢查

```sh
bash scripts/check-repo.sh && bash tests/check-repo.test.sh
python3 -m unittest discover -s tests   # 需要 ffmpeg 和 Python 3.11 以上
```

每份複本先照 [CONTRIBUTING](CONTRIBUTING.md) 第 3 點開啟提交前和推送前的檢查。

倉庫檢查會確認必要檔案齊全、範本欄位都已填寫，並擋下誤提交的影音檔、`.env`、`cases/` 裡的檔案、`docs/` 與 `content/` 以外的圖片、字幕和剪輯表、捷徑（symlink），以及超過 5 MB 的檔案。沒見過的檔案種類（例如 `.zip`、`.xlsx`、`.txt`）一律先擋，真的需要時再加進 `scripts/check-repo.sh` 的清單。推送前和 PR 會再檢查每一個 commit，加了又刪掉的檔案也抓得到；範本欄位和必要檔案只看最後的內容。

## 授權

- 程式碼（`content/` 以外的檔案）：[MIT](LICENSE)。
- `content/` 內的腳本、字幕與媒體：[CC BY 4.0](content/LICENSE)，註明出處即可使用、改編、商用；有修改要寫明。署名例如：「clinic-videos（waydefu），CC BY 4.0（https://creativecommons.org/licenses/by/4.0/），已修改」。
- 第三方素材（音樂、字型、圖片）依各自的授權，放進來時寫明來源。
- 倉庫裡不得放真實病患的影像、聲音、姓名、病歷或對話紀錄；這些只放在 `cases/`（git 忽略）或另外的私人空間。測試一律用合成素材。

## 回報問題

- 一般問題：開 [issue](https://github.com/waydefu/clinic-videos/issues/new/choose)。
- 安全漏洞：照 [SECURITY.md](SECURITY.md) 私下回報。
