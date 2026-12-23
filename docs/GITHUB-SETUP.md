# GitHub 設定（公開倉庫）

檔案放進倉庫不會自動打開設定。由維護者照順序做，讀回結果後才填日期。

| 順序 | 設定 | 確認日期 |
| --- | --- | --- |
| 1 | 私下漏洞回報 | 2026-12-21 讀回 enabled |
| 2 | 標籤 | 2026-12-21 讀回 8 個全在 |
| 3 | Actions 唯讀權限 | 2026-12-21 讀回 read |
| 4 | 密碼掃描、推送攔截、Dependabot 警示 | 2026-12-21 讀回三項都開 |
| 5 | 主分支規則 | 2026-12-21 讀回生效（ruleset 30058382）；故意失敗的 PR 尚未試 |

公開前先看 `git log --format='%an <%ae>' | sort -u`：作者名稱和信箱會一起公開。

## 1. 私下漏洞回報
倉庫一公開就開。沒開之前，SECURITY.md 的連結不能用。
```sh
gh api -X PUT repos/waydefu/clinic-videos/private-vulnerability-reporting
gh api repos/waydefu/clinic-videos/private-vulnerability-reporting
```

## 2. 標籤
第一張 issue 之前建好，表單只會加上已存在的標籤。已經有的標籤會顯示錯誤並保持原樣。
```sh
jq -r '.labels[] | [.name, .color, .description] | @tsv' governance/labels.json |
while IFS="$(printf '\t')" read -r name color description; do
  gh label create "$name" --color "$color" --description "$description" -R waydefu/clinic-videos </dev/null
done
```

## 3. Actions 唯讀權限
```sh
gh api -X PUT repos/waydefu/clinic-videos/actions/permissions/workflow -f default_workflow_permissions=read -F can_approve_pull_request_reviews=false
```

## 4. 掃描與警示
到 Settings → Advanced Security，確認 Secret scanning、Push protection、Dependabot alerts 都開著。

## 5. 主分支規則
等 `final-gate` 在 GitHub 上成功一次再套用：
```sh
gh api -X POST repos/waydefu/clinic-videos/rulesets --input governance/ruleset-main.json
gh api repos/waydefu/clinic-videos/rules/branches/main
```
效果：必須走 PR、檢查要通過、對話要解決、只用 squash 合併，禁止強制推送和刪除。核准人數是 0，因為不能核准自己的 PR。要退回，就到 Settings → Rules 刪掉這條規則。
再用一個故意失敗的 PR 確認真的合併不了。

## 仍然擋不住的事
- AGENTS.md 和 PR 勾選清單只是約定。
- 推上去的檔案當下就公開了，CI 只擋得住合併。私人檔案要在本機就擋下（`git config core.hooksPath .githooks`，每份複本開一次）；萬一推了，刪掉檔案或分支不夠，要改寫歷史並請 GitHub 清除快取。
- PR 可以改掉自己的檢查；動到 `.github/` 或測試的 PR 要親自看。
- 有管理權限的帳號或 AI 可以改掉規則。給 AI 的憑證不要有管理權限。
