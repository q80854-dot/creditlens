# 資安事件應變 Runbook（本機 PoC）

1. **發現異常**：資安中心告警（登入爆量、跨工作區拒絕、匯出量、稽核鏈失敗、掃描 FAIL、備份失敗）或使用者回報。
2. **保留證據**：記下 UTC 時間；先執行「驗證稽核 hash chain」與「匯出稽核摘要」；不得刪除日誌、DB 或備份。
3. **分類與通報責任人**：依嚴重度（CRITICAL 4h、HIGH 24h、MEDIUM 72h 期限，示意）指派處理人，於資安中心將告警轉為 TRIAGE。
4. **隔離**：停用帳號（自動撤銷 session）、重設 MFA；必要時 `docker compose stop app` 或停止 gunicorn；輪替 `secrets/` 內金鑰（`rm secrets/<name> && make secrets` 後重啟，DB 角色密碼需同步 `ALTER ROLE`）。
5. **修補／重建**：更新依賴（lockfile + 雜湊）、重建映像、重跑 `make test` 與 `make security`。
6. **驗證與復原**：`make backup-test` 流程還原到隔離 DB，核對列數/指標/稽核鏈後才切換；不覆蓋運作中 DB。
7. **事後報告**：根因、時間線、影響範圍（本 PoC 僅合成資料）、改善項目；告警轉 RESOLVED 並填寫說明。

禁止：直接清除證據、接觸任何真實銀行系統、假裝已通知監理。正式個資事故依適用法規與機構通報制度辦理，期限由法遵確認後填入。
