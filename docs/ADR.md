# Architecture Decision Records（偏離規格或規格未定之決策）

| ADR | 決策 | 原因 | 影響 / 殘餘風險 |
|---|---|---|---|
| ADR-001 | 本機開發用 PostgreSQL 16 叢集僅開 unix socket（`listen_addresses=''`）；Docker Compose 另行提供 | 開發容器內 Docker 可用但測試以本機叢集較快；兩者皆實測 | 兩種部署都驗證（pytest 對本機叢集；`container_check.sh` 對 compose） |
| ADR-002 | 匯入暫存改用批次參數化 INSERT，不用 COPY | PostgreSQL 在啟用 RLS 的表上拒絕 `COPY FROM` | 速度較慢（10k 客戶約 30 秒），換取 RLS WITH CHECK 一律生效 |
| ADR-003 | 新增 `refresh_planner_stats()` SECURITY DEFINER 函式（固定表清單、無參數、固定 search_path），發布後呼叫 | runtime 角色依設計不能 ANALYZE；剛匯入資料無統計會使分析超過 5 秒 timeout（測試發現） | runtime 角色權限未擴大到任意 DDL/維護 |
| ADR-004 | 預警 A1/A2 另加「事件數 ≥ 10」 | 低基準率的年輕批次（如 0.06%→0.71%、約 8 件）會大量誤報 | 比規格更嚴格；可能延後極早期訊號；參數版本化 `rules-2026.11-v2`（v2 調整嚴重度計算） |
| ADR-005 | `Referrer-Policy: same-origin`（規格寫 no-referrer） | E2E 實測：`no-referrer` 使 Chromium 表單 POST 送出 `Origin: null`，Django CSRF Origin 檢查拒絕，所有表單失效 | 跨站仍不送 referrer（保留隱私目的）；同站請求可驗證 Origin |
| ADR-006 | TOTP 種子以 Fernet（cryptography 套件）加密存 DB，金鑰在 `secrets/mfa_fernet_key` | 規格要求 seed 機密保存且不自製加密；使用成熟函式庫 | 金鑰與 DB 同機（本機 demo）；正式環境需 KMS |
| ADR-007 | Docker 映像離線安裝：主機先 `pip download --require-hashes` 至 `wheelhouse/`，build 時 `--no-index --require-hashes` | 沙盒出站代理 TLS 重新終止，容器內 pip 無法驗證；不得停用 TLS 驗證 | 依賴下載與執行期分離，雜湊二次驗證 |
| ADR-008 | runtime 映像移除 pip/setuptools 與 libsqlite3；保留 Debian 12 基底 | Trivy：pip 內附套件與 sqlite 帶 Critical/High；Debian 13 基底 HIGH 更多（59） | 剩餘 Debian 上游未修補 CVE 以補償控制接受（僅本機 demo），見 STATUS |
| ADR-009 | 50k 客戶規模驗證以測試程式直接匯入並暫時放寬單檔上限 | 50k 客戶月快照約 60 萬列，超過 P0 網頁單檔 25 萬列合約 | 網頁上傳上限不變；大型匯入於正式環境需分檔或批次設計 |
| ADR-010 | Alert/Report 狀態欄位僅授予欄位級 UPDATE；已發布資料、稽核、證據表以觸發器禁止 UPDATE/DELETE | 防止 runtime 竄改 | 資料保留清除需 owner 角色並設定 `app.maintenance`（受控維護路徑） |
| ADR-011 | 系統層表（membership、security_alert、audit_event）不套 RLS，由應用層限縮範圍 | 授權判斷本身需在選定 workspace 前讀取 membership；稽核員需跨其授權工作區 | 已有測試確保業務表全數 FORCE RLS |
| ADR-012 | 外部檔案「欄位對應匯入」（F02 欄位映射）：單一 CSV（一列 = 貸款 × 月）→ 轉為四檔 → 同一驗證/發布流程；匯入限額 3→10 次/時 | 規格 F02 要求欄位映射（原未實作）；面試現場需處理外部檔案並允許重試 | 全檔個資樣式掃描整份拒絕；個資欄位名不可對應；原始編號轉合成代號且對照不保存；暫存 ≤1 小時、轉換後刪除；所有轉換記錄於匯入批次與資料集 |
| ADR-013 | 「排除驗證失敗的列」為**明確選項**（預設關閉） | 現場示範時需在列出錯誤後仍能分析 | 預設仍整份拒絕；勾選後資料集標註「部分匯入」與排除列數，不冒充完整 |
| ADR-014 | UCI 真實資料的逾期遷移（Roll Rate）僅在離線研究流程計算、聚合呈現 | 規格要求公開資料不匯入 P0 客戶表 | PAY 編碼 -2/0 的假設與「不可能轉移」比例皆公開揭露 |
| ADR-015 | 外部檔案對應匯入：個資欄位（依欄位名稱或內容樣式偵測）**於上傳當下自動整欄刪除**，其餘欄位照常匯入；原「整份拒絕」改為「欄位層級資料最小化」 | 使用者決定（2026-11-29）：面試現場檔案可能附帶姓名/Email/電話/身分證，不應導致無法分析；但**不儲存、不遮罩保留**任何個資（遮罩後仍可識別、分析不需要） | 個資只在單次請求記憶體中存在，暫存檔改寫時已移除；格式錯誤列內容一律丟棄僅留列號；無法以欄位移除或移除後無可分析欄位 → 整份拒絕並刪除；客戶編號若為身分證亦被移除（不以證號產生代號）；四檔標準匯入路徑仍維持整份拒絕 |
| ADR-016 | 大檔匯入（命令列 `import_large`／`大檔匯入.bat`）：超過網頁上限（25 MiB／25 萬列）的單一表格外部檔，由本機操作者以命令列匯入 | 面試或研究可能拿到 5–10 萬名客戶的檔案（實測 5 萬名 = 100 MiB、60 萬列）；網頁上限是 P0 資安合約，不放寬 | 與網頁對應匯入**相同流程**（編碼判斷 → 個資欄位移除 → 個資樣式掃描 → 轉換 → 完整驗證 → 原子發布 → 稽核 `import.large_*`，channel=cli）；只能讀唯讀掛載的 `large_import/` 內 `.csv`；帳號須為該工作區有效 Analyst；放寬的上限只在該行程內、用完即還原，硬上限 150 萬列／300 MiB（約 10 萬名客戶 × 18 個月，實測記憶體 5.8 GB）；容器同樣唯讀根目錄、cap_drop ALL、無外網。100 萬名客戶實測 10 項分析中 6 項超過 5 秒逾時，**不支援**，需「匯入時預先彙總」的架構（未實作），見 `docs/SCALE_GUIDE.md` |
