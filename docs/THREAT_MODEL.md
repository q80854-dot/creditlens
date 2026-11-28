# 威脅模型（STRIDE）— CreditLens 本機合成資料 PoC

範圍：本機 loopback 部署（gunicorn 或 Docker Compose）+ PostgreSQL 16，僅合成資料。不含正式銀行環境。

## 資產
合成客戶/貸款資料、分析結果與報表、帳號與 MFA 種子、session、DB 憑證與 Django SECRET_KEY、指標定義與規則、稽核紀錄、備份、CI/CD 與依賴。

## 資料流與信任邊界（DFD）
```text
[Browser] --(B1: loopback HTTP, 未加密)--> [Django app: session/CSRF/RBAC/驗證]
   [Django app] --(B2: unix socket / internal net, runtime role + RLS context)--> [PostgreSQL]
   [Django app] --(B3: analytics role, 唯讀 view, 5s timeout)--> [PostgreSQL analytics.*]
[Upload] --(B4: 限額 streaming temp file)--> [staging tables] --(B5: 交叉驗證 + 原子交易)--> [published tables]
[Report] --(B6: 重新驗證 + 理由 + 限額 + 稽核)--> [CSV download]
[Dev] --(B7: lockfile hashes)--> [build: wheelhouse 離線安裝] --> [runtime image 非 root/唯讀]
[Backup role, BYPASSRLS] --(B8)--> [pg_dump 0600, checksum] --> [隔離 DB 還原驗證]
外部 AI / 銀行系統 / 公網 egress：預設拒絕（無程式路徑；compose 無 DNS/NAT）
```
每個邊界預設拒絕；責任人（PoC）：專案擁有者（作品集作者）。

## STRIDE 分析

| 類別 | 威脅 | 控制 | 驗證 | 殘餘風險 |
|---|---|---|---|---|
| S 偽冒 | 帳密外洩、暴力嘗試、session 劫持 | Argon2id、≥15 字、節流+指數退避、Admin/Auditor TOTP、session 輪替與撤銷、HttpOnly/SameSite=Strict | SEC01–03、load_test brute force | TOTP 非抗釣魚；loopback HTTP 無 TLS |
| T 竄改 | 改資料、改稽核、改已發布版本 | 已發布表與稽核表觸發器+權限禁止 UPDATE/DELETE、hash chain、資料版本雜湊 | SEC05、SEC16、SEC17 | DB superuser 可重建整條鏈（僅能偵測部分竄改） |
| R 否認 | 否認匯出/覆核 | append-only 稽核含 actor/request_id/理由；敏感操作稽核失敗 fail closed | SEC17 fail-closed 測試 | 無外部 WORM 錨定（P2） |
| I 資訊外洩 | IDOR/跨工作區、SQLi、匯出明細、差分推斷、錯誤訊息洩漏 | 服務層授權 + FORCE RLS、核准模板 + 綁定參數、聚合/抑制、通用錯誤 | SEC04–06、SEC12–14、IDOR sweep、ZAP | 閾值抑制非完整匿名保證 |
| D 阻斷 | 大檔、解析器 DoS、昂貴查詢、暴力請求 | 上傳/列數/欄位/時間上限、statement_timeout、1000 列上限、每使用者速率限制 | SEC10、SEC18、fuzz | 本機限流不是 DDoS 防護 |
| E 提權 | 自我提權、Admin 讀業務資料、角色混用 | 角色互斥、禁止自改權限、Admin 無業務存取、重新驗證、HTTP 方法先檢查 | SEC03–04 | 無 PAM/破窗流程（P2） |

## 威脅者
外部未授權者、被盜帳號、內部越權者、惡意上傳者、遭入侵套件、錯誤配置、具工具權限的 AI agent（本專案開發過程中 Claude Code 僅接觸原始碼與合成 fixture）。

## 不在範圍 / 正式環境待補
TLS/HSTS、KMS 與加密備份、企業 IdP/WebAuthn、DLP/受管端點、SIEM/SOC、WORM、獨立滲透測試、BCP、供應商審查（SEC23/SEC24）。
