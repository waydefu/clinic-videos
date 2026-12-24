# GitHub 設定（公開倉庫）

檔案放進倉庫不會自動打開設定。下面都由維護者做，讀回結果後才填日期。

| 設定 | 怎麼做 | 確認日期 |
| --- | --- | --- |
| 私下漏洞回報（沒開之前，SECURITY.md 的連結不能用） | `gh api -X PUT repos/waydefu/clinic-videos/private-vulnerability-reporting` | 2026-12-21 讀回 enabled |
| 標籤（表單只會加上已存在的標籤） | 照 `governance/labels.json` 逐個 `gh label create 名稱 --color 色碼 --description 說明` | 2026-12-21 讀回 8 個全在 |
| Actions 唯讀權限 | `gh api -X PUT repos/waydefu/clinic-videos/actions/permissions/workflow -f default_workflow_permissions=read -F can_approve_pull_request_reviews=false` | 2026-12-21 讀回 read |
| 密碼掃描、推送攔截、Dependabot 警示 | 在 Settings 的 Advanced Security，三項都開 | 2026-12-21 讀回三項都開 |
| 主分支規則 | 見下 | 2026-12-21 讀回生效（ruleset 30058382）；故意失敗的 PR 尚未試 |

作者名稱和信箱會跟著提交一起公開：`git log --format='%an <%ae>' | sort -u`。

## 主分支規則

必須走 PR、`final-gate` 要通過、對話要解決、只用 squash 合併，禁止強制推送和刪除。核准人數是 0，因為不能核准自己的 PR。

```sh
gh api -X POST repos/waydefu/clinic-videos/rulesets --input governance/ruleset-main.json   # 套用；final-gate 要先成功過一次
gh api repos/waydefu/clinic-videos/rules/branches/main                                    # 讀回
```

要退回，就到 Settings 的 Rules 刪掉這條規則。還沒做的：用一個故意失敗的 PR 確認真的合併不了。

## 仍然擋不住的事

- AGENTS.md 和 PR 勾選清單只是約定。
- 推上去的檔案當下就公開了，CI 只擋得住合併。私人檔案要在本機就擋下（開啟方法見 [CONTRIBUTING](../CONTRIBUTING.md)）；萬一推了，刪掉檔案或分支不夠，要改寫歷史並請 GitHub 清除快取。
- PR 可以改掉自己的檢查；動到 `.github/` 或測試的 PR 要親自看。
- 有管理權限的帳號或 AI 可以改掉規則。給 AI 的憑證不要有管理權限。
