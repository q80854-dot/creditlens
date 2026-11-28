# 桌上演練紀錄（SEC22）— 模擬，非實際事件

> 限制：以下為本 PoC 作者與 Claude Code 依 `SECURITY_RUNBOOK.md` 進行之文件化推演；**無經營階層、SOC、法遵或真實通報對象參與**，正式治理未完成。演練僅限防禦流程，未製作任何攻擊工具。

| # | 情境 | 偵測 | 隔離 | 證據保全 | 修復 / 復原 | 責任人（PoC） | 限制 |
|---|---|---|---|---|---|---|---|
| 1 | 帳號失竊 + 批量匯出 | 資安中心 `EXPORT_VOLUME`（1 小時 ≥5 次或觸發限額）、`report.downloaded` 稽核 | Admin 停用帳號（撤銷所有 session）、重設 MFA | 匯出稽核事件（actor、報表 ID、理由、內容雜湊）、驗證 hash chain | 重設密碼/MFA、檢視匯出內容皆為聚合；更新限額 | 專案擁有者 | 無 DLP、無受管端點 |
| 2 | 供應鏈漏洞 + 可能外連 | pip-audit / Trivy 新 CVE；`SECURITY_SCAN_FAIL` 告警 | `docker compose stop app`；compose 網路已阻擋 DNS/NAT 外連 | 保存掃描報告、映像 digest、SBOM | 更新 lockfile 雜湊 → 重建離線 wheelhouse → 重掃 → 重新部署 | 專案擁有者 | 無 KEV/EPSS 自動情資 |
| 3 | 資料庫破壞 / 不可用 | 健康檢查失敗、應用 503（稽核不可寫時 fail closed） | 停止 app，避免部分寫入 | 保留 DB log 與最後備份 checksum | `scripts/backup_restore_test.py` 流程：checksum → 隔離還原 → 核對列數/指標/稽核鏈 → 切換（實測還原+驗證約 2–3 秒，合成資料規模） | 專案擁有者 | 備份未加密、無異地/不可變備份 |
| 4 | AI 產生大量漏洞利用（自動化掃描/注入嘗試） | 速率限制 429、`CROSS_WORKSPACE_DENIES`、登入失敗爆量告警 | 節流自動生效；必要時停服務 | 稽核拒絕事件（無原始參數值） | 以 fuzz 套件與 ZAP 回歸測試確認防護；修補後重跑 | 專案擁有者 | 無 WAF/網路層 DDoS 防護 |

演練結論：PoC 具偵測、隔離與復原的最小能力；正式環境需實際人員、通報 SLA（依法遵確認，不寫死法定時限）與 BCP。
