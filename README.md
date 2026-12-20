# clinic-videos（診所影片）

用程式產生診所衛教與介紹短片的工具，以及這些影片的腳本與分鏡。

目前是起始階段：倉庫裡只有協作規則、授權和一個檢查腳本，還沒有產生影片的程式。

## 目錄

| 路徑 | 放什麼 |
| --- | --- |
| `scripts/` | 工具腳本；`scripts/check-repo.sh` 是倉庫檢查 |
| `tests/` | 測試 |
| `content/` | 影片腳本、分鏡、字幕（目前只有授權檔） |
| `output/` | 產出的影片，不進 git |

## 檢查

```sh
bash scripts/check-repo.sh && bash tests/check-repo.test.sh
```

檢查必要檔案是否齊全、範本欄位是否都已填寫，並擋下誤提交的影片檔、`.env` 與超過 5 MB 的檔案。

## 授權

- 程式碼（`content/` 以外的檔案）：[MIT](LICENSE)。
- `content/` 內的腳本、字幕與媒體：[CC BY 4.0](content/LICENSE)，註明出處即可使用、改編、商用；有修改要寫明。署名例如：「clinic-videos（waydefu），CC BY 4.0（https://creativecommons.org/licenses/by/4.0/），已修改」。
- 第三方素材（音樂、字型、圖片）依各自的授權，放進來時寫明來源。
- 影片裡不得出現真實病患的影像、聲音或可識別資料。

## 回報問題

- 一般問題：開 [issue](https://github.com/waydefu/clinic-videos/issues/new/choose)。
- 安全漏洞：照 [SECURITY.md](SECURITY.md) 私下回報。

更多文件見 [docs/INDEX.md](docs/INDEX.md)。
