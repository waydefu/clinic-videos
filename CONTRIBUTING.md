# 參與貢獻

1. 較大的改動先開 issue，談好範圍再寫程式。
2. 從 `main` 開分支，一個 PR 只做一件事。
3. 開啟提交前和推送前的檢查：`git config core.hooksPath .githooks`。它在本機擋下誤加的私人檔案；CI 要推上去之後才看得到，那時已經公開了。
4. 執行 `bash scripts/check-repo.sh && bash tests/check-repo.test.sh && python3 -m unittest discover -s tests`（後者需要 ffmpeg），把結果寫進 PR。
5. CI 的 `final-gate` 通過後，由維護者決定是否合併。

安全漏洞請照 [SECURITY.md](SECURITY.md) 私下回報。

送出貢獻，表示你有權提供這些內容，並同意以本專案的授權釋出：程式碼用 [MIT](LICENSE)，`content/` 用 [CC BY 4.0](content/LICENSE)。第三方的程式、圖片或資料，請寫明來源和授權。
