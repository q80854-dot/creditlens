# CreditLens — Claude Code 工作約束（硬性）

權威規格：`docs/SPEC.md`（唯一驗收基準）。偏離須寫入 `docs/ADR.md`。進度與證據：`docs/STATUS.md`。

## 最高優先（規格 §0）
- 優先順序：資料安全 > 數據正確 > 可重現 > 功能完整 > 視覺效果。
- 只用合成資料（SYNTHETIC）；不得使用真實客戶資料、銀行帳密、正式系統；不做個人授信決策/評分/催收名單。
- 不得捏造測試、數據、模型結果、合規程度或效能；沒跑就標 `NOT RUN`，不可當 PASS；不得跳過失敗測試宣稱完成。
- 不自動公開 repo、不部署、不連銀行、不下載不明二進位、不執行遠端安裝腳本、不停用驗證、不擴大工具權限、不使用 `--dangerously-skip-permissions`。
- `data/raw/`、`secrets/`、`.env`、備份、未清理掃描報告不可作為 AI 輸入。`.gitignore` 不是安全邊界。
- UI/錯誤/報表繁體中文；程式/欄位/測試英文；金額 TWD；顯示 Asia/Taipei、儲存 UTC。
- 時間不足刪 P1/P2，不刪 P0 安全門檻；P0 失敗禁止宣稱可發布。

## 架構約束（§3）
- Django 5.2 LTS 單體 + PostgreSQL 16；無 CDN；圖表為伺服器端 SVG；無前端 JS。
- DB 角色分離：`creditlens_owner`（migration）、`creditlens_app`（runtime，無 DDL/superuser/BYPASSRLS）、`creditlens_ro`（analytics 唯讀 view，5s timeout）、`creditlens_backup`（BYPASSRLS，僅備份）。
- 業務表 FORCE RLS；交易內 `set_config('app.workspace_id', …, true)`；缺 context = 拒絕；應用層仍逐一驗權。
- 金額 NUMERIC(18,2)、利率 NUMERIC(9,6)；不得用 float 存金額。
- app 只綁 127.0.0.1；DB 不發布 port；容器非 root、唯讀 rootfs、cap_drop ALL、no-new-privileges、無外連。

## 資安硬性規格（§8）摘要
- Argon2id、密碼 ≥15 字、登入節流、通用錯誤；Admin/Auditor 強制 TOTP、復原碼雜湊單次；session 閒置 15 分／絕對 8 小時、角色異動撤銷。
- 每個 view 必須使用 `apps/accounts/authz.py` 的裝飾器之一（測試會檢查）；HTTP 方法檢查在授權/限流之前。
- 只允許 `sql/approved/` 核准模板；參數走固定 allowlist + 綁定參數；禁止任意 SQL。
- 稽核 append-only + hash chain；敏感操作稽核失敗時 fail closed。
- 匯出僅聚合、最小群組 n=30、互補/差分抑制、公式注入防護、浮水印、重新驗證、理由、限額。

## 驗收矩陣（§11）與交付（§14）
- SEC01–SEC25 每項需 test_id/command/expected/actual/status/evidence/commit；見 `docs/STATUS.md` 與資安中心。
- 本機展示最高只能宣稱 `LOCAL_SYNTHETIC_DEMO_READY`，不是 production-ready。

## 常用命令
`make setup` · `make db` · `make seed` · `make test` · `make security` · `make run` · `make backup-test` · `make docker-up`
