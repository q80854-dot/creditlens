# CreditLens — 消費金融授信資料分析與資安治理平台

> Claude Code 主開發規格（可直接執行）｜v1.0｜2026-11-28｜繁體中文
> 專案性質：獨立金融科技作品集、銀行情境研究 PoC；非安泰銀行委託、非銀行正式系統、非自動授信工具。
> 優先順序：資料安全 > 數據正確 > 可重現 > 功能完整 > 視覺效果。

## 0. 給 Claude Code 的最高優先指令

You are the lead software engineer, financial risk analytics engineer, security engineer, and QA engineer for CreditLens. Implement a working, local-first, security-by-design research MVP. Do not merely output plans or UI mockups. Build, run, test, and document the application in the current authorized repository. All security gates are mandatory; do not bypass them to meet the schedule. Never use real customer data, bank credentials, or production systems. No automated lending decisions or individual credit scoring in the MVP. Report only evidence-backed results.

- 若為空 repository，建立全新專案；若已有程式碼，先檢查 git status、README、相依套件與測試，不覆蓋使用者未提交的變更。不沿用 Taiwan Signal 的金鑰、帳密或資料庫。
- 先建立 `CLAUDE.md`（濃縮本文件第 0、3、8、11、14 節的硬性約束，並引用本文件），`docs/IMPLEMENTATION_PLAN.md`、`docs/THREAT_MODEL.md`、`docs/STATUS.md`；再依 P0→P1→P2 實作。此文件為唯一驗收基準；若需偏離，記錄 ADR（architecture decision record）、原因與影響。
- 在授權工作目錄內直接建立、修改程式碼及執行本機測試；不僅提供範例。不要自動公開 repo、部署、推送、連接真實銀行、下載不明二進位檔、執行遠端安裝腳本、停用驗證或擴大工具權限。不得使用 `--dangerously-skip-permissions`。相依套件只由可信套件來源取得，固定版本並記錄雜湊；不得擅自將程式、報表或資料送往第三方。
- Claude Code 只接觸原始碼、合成 fixtures、公開資料說明；`data/raw/`、`secrets/`、`.env`、備份、掃描報告的敏感版本不可作為 AI 輸入。`.gitignore` 與 Claude 工具拒絕規則只是輔助，不是安全邊界；真正隔離依 OS 帳號、容器掛載、網路與權限。
- 每完成一個模組，執行測試並更新 STATUS：需求 ID、檔案、命令、實際結果、證據路徑、未完成項。不得捏造測試、數據、模型結果、合規程度或效能。不可跳過失敗測試以宣稱完成。
- 若時間不足，刪減 P1/P2 功能，不刪減 P0 安全門檻。若 P0 失敗，禁止宣稱可發布；輸出可修復清單。沒有工具或網路時明確標 `NOT RUN`，不可當 PASS。
- 所有 UI、錯誤訊息、報表用繁體中文；程式、欄位、測試名稱採英文。金額預設 TWD；日期以 Asia/Taipei 展示，儲存 UTC 或明確的業務日期。

## 1. 專案背景與研究定位

安泰銀行公開的 2027 學期實習職缺「消費金融授信 客戶資料分析」強調 SQL、數理統計、資料探勘、辨識風險族群。安泰銀行官網公司治理資訊另披露 2024 年董事會通過資訊安全管理政策、同年 12 月取得 ISO 27001:2022 證書。這支持作品應同時展示金融分析與資訊安全治理能力，而非只有 AI 對話或漂亮圖表。[R01–R02]

**注意：** 無法取得該銀行內部 SOP、真實資料、風險門檻、系統架構、模型或證書最新有效範圍；以下為獨立設計與銀行實務參考，不可使用安泰商標或宣稱安泰認可、導入或採用。研究對象主要為個人信貸、信用卡；房貸先支援基本組合分析（LTV 可選）。

核心問題：哪些貸款批次/產品的逾期表現改變？哪些群組出現財務負擔或還款行為變動？資料品質是否足夠？能否從可重現的 SQL/統計結果形成有證據的報告？如何防止資料外洩與分析遭竄改？

### 1.1 範圍與優先級

| ID | 功能 | 優先級 | 第一日目標 |
|---|---|---|---|
| F01 | 登入、權限、隔離、審計 | P0 | 真實後端強制，非 UI 假功能 |
| F02 | 合成資料、CSV 匯入、資料品質、欄位映射 | P0 | 可重現、原子提交、可追溯 |
| F03 | 授信組合總覽、篩選、資料時間點 | P0 | 真實 SQL 聚合 |
| F04 | 客群統計分析與樣本量檢核 | P0 | 群組級、非個人評分 |
| F05 | Vintage、Roll Rate、DPD、Cure | P0 | 明確分母、缺漏處理 |
| F06 | DBR、償債比與壓力測試 | P0 | 組合/情境統計 |
| F07 | 早期預警工作台 | P0 | 群組及資料品質異常、人工作業 |
| F08 | SQL 工作台 | P0 | 白名單參數化分析模板，無任意 SQL |
| F09 | 報告與 CSV 匯出 | P0 | 聚合、權限、抑制小群組、稽核 |
| F10 | 資安中心、掃描、測試、復原 | P0 | 實際證據、禁止假綠燈 |
| F11 | XLSX 安全匯入/匯出 | P1 | 不安全則停用；CSV 可替代 |
| F12 | UCI 研究、Logistic Regression、模型評估 | P1 | 離線研究、僅聚合結果 |
| F13 | LightGBM、群組解釋、PSI、進階統計 | P2 | 驗證後再加入 |
| F14 | PDF 報告、雙人覆核、外部 SIEM/SSO | P2 | 正式環境規劃 |
| F15 | IFRS 9 ECL 情境框架、生成式 AI | P2 | 預設關閉，非正式用途 |

非目標：真實聯徵串接、個人申貸核准/拒絕/定價/額度或催收名單、自動信用評分、外部 LLM 接收客戶資料、正式銀行核心帳務串接、聲稱獲得金融級認證。禁止使用敏感或代理特徵做個人授信判斷。P0 僅允許合成資料，無真實個資模式切換按鈕。

## 2. 使用角色與工作流程

四種角色互斥或明確授權，不自動合併；資料域 workspace 必須獨立控管，不能因知道 ID 就讀取。使用者、資料集、分析、報表、事件都附 workspace_id。

| 角色 | 權限 |
|---|---|
| Analyst | 自己 workspace 的聚合分析、匯入合成資料、建立研究報告草稿；不可管理帳號或讀資安日誌 |
| Risk Reviewer | 同 workspace 檢視分析、處理群組事件、匯出受控聚合報告；不可改原始資料 |
| Security Auditor | 讀取授權範圍的稽核事件、資安證據、匯出稽核摘要；不可讀客戶原始資料 |
| System Admin | 建立/停用帳號、授權與系統配置；不能預設讀業務資料，不能刪稽核紀錄 |

流程：登入 → 選擇 workspace → 選資料版本 → 品質檢查 → 組合分析 → 找出群組變動 → 研究/人工覆核 → 產出聚合報表 → 全程紀錄。MVP 不含單客戶檢視頁、客戶名單下載或對個別客戶標紅。群組預警只用於研究及組合監控，不觸發個人處置。

## 3. 技術架構（預設決策）

為一天開發優先採 Python Django 5.2 LTS（選當時最新受支援修補版本）單體架構 + Django templates + 本地靜態 CSS/JS + PostgreSQL 受支援穩定版本。圖表可用本地打包的 Chart.js/ECharts 或 SVG，禁止 CDN；依賴精簡。不需要先做 Next.js/FastAPI 雙服務，也不需要 Kubernetes。P1 以 pandas、scikit-learn 離線研究。若環境不支援 Docker/Postgres，SQLite 僅做本機合成資料開發替代，明列 RLS/並行/權限測試未通過，不能宣稱同等安全。

```text
Browser (loopback only) --> Django (session auth / CSRF / validation / RBAC)
                               |--> analytics services + approved SQL templates
                               |--> import staging + schema validation
                               |--> report generation + audit
                               |--> PostgreSQL (private network; restricted roles)
                               |--> encrypted backup / external audit sink [future]
Offline research worker (P1) --> approved public dataset --> aggregate metrics only
External AI / bank system / public network: DENIED by default
```

- Docker Compose：僅 app 綁定 `127.0.0.1:8000`；DB 不發布 port；runtime 非 root、read-only rootfs（必要可寫目錄獨立掛載）、cap_drop ALL、no-new-privileges、資源上限、無 Docker socket；內部網路無外連，驗證 DNS/HTTP egress 阻擋。建置期間下載依賴與執行期間分開。
- DB migration role 與 runtime role 分離；runtime 無 DDL、superuser、BYPASSRLS、角色管理。business tables workspace 隔離；PostgreSQL 使用 FORCE RLS（runtime 非 owner），交易內 SET LOCAL workspace context，缺 context 預設拒絕，連線池不洩漏 context；應用層也須過濾與驗權。審計 append role、查詢角色、管理遷移角色分開；不宣稱 RLS 能抵抗已掌控 app 的攻擊者。
- 本機合成環境可使用 loopback HTTP，明示非加密傳輸，不對外開放；若任何非 loopback 連線，必須 TLS、MFA/SSO、額外安全審查且禁止由 Claude 自行啟用。資料庫正式部署要求 TLS 驗證、KMS 管理的加密磁碟與備份。P0 不在程式自製加密。
- 統計以 SQL 為主；匯入批次交易；金額 Decimal / NUMERIC，不使用 float 存金額。以資料版本、分析時間點、指標定義版本確保可重算。

建議結構：
```text
creditlens/
  CLAUDE.md
  README.md
  manage.py
  config/{settings,urls}.py
  apps/{accounts,datasets,portfolio,analytics,alerts,reports,audit,security}/
  templates/ static/
  sql/approved/                 # reviewed read-only templates
  scripts/{seed_demo,security_check,backup_restore_test}/
  tests/{unit,integration,security,e2e}/
  docs/{IMPLEMENTATION_PLAN,THREAT_MODEL,DATA_DICTIONARY,API,STATUS,SECURITY_RUNBOOK,MODEL_CARD,DEMO,COMPLIANCE_MAP}.md
  artifacts/{test-results,security,benchmarks}/  # sanitized evidence only
  data/{raw,staging}/            # ignored, runtime isolated
  .env.example .gitignore Dockerfile compose.yaml
  requirements.in requirements.lock
  .github/workflows/ci.yml
```

## 4. 資料治理與資料模型

### 4.1 資料來源

1. `SYNTHETIC`：P0 預設 10,000 虛構客戶、約 12,000 筆貸款、12–18 個月快照（依實際生成數量呈現），固定 seed=42，另產生 50,000 客戶壓測 fixture（P1）。不生成真實姓名、身分證號、電話、地址、帳號。用 `SYN-C000001` 等不可對應真人的 ID。生成器包含正常、季節性、提前結清、缺失值測試、產品差異、批次逾期變動；測試用異常資料與展示正常資料分離。不得把生成機制當成金融實證。
2. `PUBLIC_RESEARCH`：UCI Default of Credit Card Clients（台灣 2005 年資料、30,000 筆、23 項特徵、次月違約標籤）[R03]。P1 經授權/來源與 checksum 檢查後，以獨立研究目錄離線處理；不匯入 P0 客戶表。依授權保存 attribution；排除 ID、性別、教育、婚姻、年齡等非必要欄位及可識別組合；不可假裝具有信貸/房貸的 DBR、收入或長期時間序列。若網路無法取用，明確標 unavailable，不替換假數據冒充實驗。下載舊 XLS 僅走研究專用離線流程，不開放在通用上傳端點。
3. `PUBLIC_BANK_AGGREGATE`：安泰銀行公開全行/消金匯總資料（可選 P2），需記錄來源、報表日、發布日、單位、全行或產品口徑，不與個別合成資料 join，不當真實訓練樣本。

資料分級：公開(Public)、內部(Internal：專案原始碼/操作文件)、機密(Confidential：分析報告、稽核、假名化金融資料)、高度機密(Restricted：真實客戶金融個資、憑證、金鑰；P0 禁止接收)。即使合成資料也用與金融資料相同的安全流程展示。不能靠 CSV 內容判定是否真實，須有來源聲明、嚴格欄位 allowlist 與本機隔離；若出現疑似真實個資，拒絕匯入、不回顯、不保存，通知使用者勿上傳。不得對真實銀行做掃描或使用其客戶資料。

### 4.2 核心 schema（實作 migration + constraints）

每張業務表：`workspace_id UUID NOT NULL`、`created_at`、適當 FK/UNIQUE/INDEX；同 workspace/dataset 以複合 FK 或服務層 + DB 約束防跨版本連結。以下為必要欄位，可補欄位但需更新資料字典。

| 表 | 主鍵/必要欄位與約束 |
|---|---|
| workspace | id UUID, name, status |
| membership | workspace_id, user_id, role, active; unique(workspace,user) |
| dataset | id, workspace_id, source_type, name, version, sha256, seed, schema_version, status, as_of_date, imported_by, row_count, unique(workspace,source,sha256,schema_version) |
| customer | dataset_id, customer_key, monthly_verified_income nullable, income_as_of_date, unsecured_balance nullable, monthly_debt_payment nullable; unique(dataset,customer_key); nonnegative 金額；缺值非零 |
| loan | dataset_id, loan_key, customer_key, product enum PERSONAL_LOAN/CREDIT_CARD/MORTGAGE, origination_date, original_amount, annual_rate nullable, rate_type enum FIXED/FLOATING/UNKNOWN, term_months nullable, collateral_value nullable, collateral_valuation_date nullable, currency TWD; unique(dataset,loan_key) |
| monthly_snapshot | dataset_id, loan_key, snapshot_month_end, principal_balance, remaining_term_months nullable, current_annual_rate nullable, amount_due, amount_paid, dpd, account_state enum OPEN/CLOSED/CHARGED_OFF, first_due_date nullable, payment_due_date nullable; unique(dataset,loan_key,snapshot_month_end) |
| customer_monthly_snapshot | dataset_id, customer_key, snapshot_month_end, verified_monthly_income, unsecured_balance, monthly_debt_payment, card_limit nullable, card_balance nullable; unique(dataset,customer_key,snapshot_month_end) |
| import_job | dataset_id nullable, id, status, schema_version, safe_error_codes, received_rows, accepted_rows, rejected_rows, input_hash, started_at, ended_at |
| metric_run | id, dataset_id, as_of_date, metric_version, filter_json validated, result_hash, actor_id, created_at |
| alert | id, dataset_id, metric_run_id, group_key, rule_version, observation_month, severity, evidence_json aggregate, status, reviewer_id, reviewed_at; unique(dataset,group_key,rule_version,observation_month) |
| report | id, dataset_id, metric_run_id, title, status, created_by, approved_by nullable, content_hash, expires_at |
| audit_event | id, ts_utc, actor_id pseudonymous, workspace_id nullable, action, resource_type, resource_id opaque, decision, outcome, request_id, reason_code, prev_hash, event_hash |
| security_evidence | id, control_id, status PASS/FAIL/NOT_RUN/NA, executed_at, tool_version, sanitized_artifact_path, checksum, limitations |

金額 `NUMERIC(18,2)`，利率 `NUMERIC(9,6)`（0.05 表示 5%），DPD 非負整數；日期語意明確，快照為月末狀態，不使用資料觀察日以後的資料。CHARGED_OFF/CLOSED 終態後不容許 OPEN（如需重整另建明確事件）。負本金/日期逆序/孤立 FK/非月末等錯誤不可悄悄修正。credit card 的額度、餘額與分期口徑需另行定義，避免與 loan 餘額重複加總。客戶層 DBR、償債額從 customer snapshot 取，不能由每筆貸款 join 後重複累計。客戶缺 income 或 income=0，DBR/Debt-service ratio 標 N/A 並納入資料品質，不以無限或 0 代替。

### 4.3 匯入合約

P0 CSV UTF-8（允許 BOM），四個明確 schema：customers、loans、monthly_snapshots、customer_monthly_snapshots。由 wizard 逐檔提交 staging，確認同一批次後原子發布。固定 header、欄位數、型別、上限；未知欄位拒絕。資料集版本發布後不可原地改，修正建立新版本。單一檔案上限 25 MiB/250,000 列/欄位 256 字元；全批 100 MiB，解析 timeout 30 秒，可依本機環境更嚴格。禁止壓縮檔、宏、HTML、二進位檔、路徑名稱控制字元。檔名由 server UUID 產生，原始檔名不記錄、不在 webroot，暫存最短時間並清除；只保留 hash/統計/必要結構化資料。匯入錯誤顯示 row number、欄位與錯誤碼，不能回顯原始值。重複檔案 idempotent；整批錯誤 rollback；不得部分成功冒充完整。XLSX P1 限無巨集、無外部連結、無公式輸入、限制解壓大小/ratio/entry/工作表/儲存格、惡意檔掃描可用才開放；不支援 XLS/XLSM。公式字元不執行。

## 5. 金融統計與分析規格

所有圖表必附：dataset/version、as_of、產品/分群、指標分母、樣本量、缺漏、單位、定義版本、合成/歷史研究標記。零分母顯示 N/A，不可顯示 0%；未成熟資料留白。金額加權與件數比率分開。指標必用獨立 fixture 做手算測試。

| ID | 指標 | 公式/定義 |
|---|---|---|
| M01 | Active exposure | 月末 OPEN 本金餘額總和；不是 EAD、不是放款核准額 |
| M02 | 30+/60+/90+ DPD account rate | OPEN 且 dpd≥門檻的帳戶數 / 同期有效 OPEN 帳戶數；dpd 缺失另計 |
| M03 | DPD balance rate | 同門檻帳戶本金 / 有效 OPEN 本金；與 account rate 分開 |
| M04 | DBR | 適用範圍的無擔保債務總餘額 / 經確認平均月收入；研究資料無法判斷法規排除時標 `proxy`；不得當正式 DBR22 合規判斷 |
| M05 | Debt service ratio | 每月應償債金額 / 經確認月收入；不含生活費，清楚區別總債務/年收入等其他 DTI 口徑 |
| M06 | LTV | 房貸本金 / 可用估值；無估值 N/A，需估值日 |
| M07 | Credit utilization | 同口徑卡債餘額 / 信用額度；僅限額度>0；超過100%可為真實情境不直接截斷 |
| M08 | Vintage | 撥款月份 × MOB（月末年月差，撥款月=M0）；分別呈現當月30+ DPD 比率與累計曾30+ 事件率，明確標示分母（當期有效開放帳戶 vs 已成熟且可確認事件/狀態的原始 cohort）；不可將缺月視為正常 |
| M09 | Roll Rate | t→t+1月同帳戶狀態遷移數 / t期該來源狀態數；狀態 CURRENT、1–29、30–59、60–89、90+、CLOSED、CHARGED_OFF、UNKNOWN；缺下一期資料列 UNKNOWN，不得自動視為結清；每來源列合計100%（容許四捨五入） |
| M10 | Cure Rate | t期 OPEN 且 dpd≥1、t+1期 OPEN 且 dpd=0 的數 / t期有效逾期數；UNKNOWN單列揭露 |
| M11 | First payment delinquency proxy | 首期到期後指定觀察窗內是否 dpd≥30；只含具首期到期日及完整觀察資料者；若僅月快照無法確認，標 proxy 或 N/A |
| M12 | Group event rate | 固定群組事件數 / 有效樣本；報告 count、Wilson 95% CI、與基準之百分點差和相對倍數；樣本<30預設抑制 |
| M13 | Data quality | 缺失、重複、無效、缺月、資料陳舊比例；每個明確分母 |
| M14 | PSI (P2) | Σ (p_actual - p_ref) ln(p_actual/p_ref)，固定基準 bins、含 missing bin，零值平滑方案版本化；門檻為示意而非監理標準 |

不將 90+ DPD 直接稱為台灣法定逾放比 NPL；NPL 依法規與帳務分類另定。DBR22 需正式環境核對現行金管會規範、債務範圍及例外。沒有授信申請與核准資料時不得展示 Approval Rate；沒有損失認列資料時不得展示真實 bad debt/ECL。信用貸款、信用卡、房貸可依產品單獨比較，不混用定義。

### 5.1 SQL 工作台（F08）

六個核准模板：portfolio_monthly、dpd_by_product、vintage_by_cohort、roll_rate、group_event_rate、data_quality；另外 DBR/償債比分布可做同類模板。展示唯讀 SQL 與綁定參數（無真實個資），使用 Django ORM 或 parameterized SQL；group_by/排序欄位為固定 enum；所有查詢強制 workspace、dataset、as_of、聚合最小樣本。禁止 arbitrary SQL、自由文字 SQL 轉譯、執行多語句、DDL/DML、外部連線、檔案存取。DB role 只能查核准 schema/view，statement_timeout 3–5 秒、最大 1,000 聚合列、分頁。不可因隱藏 UI 就視為安全。

### 5.2 群組分析與早期預警（F04/F07）

分析維度限產品、撥款 cohort、月齡、收入/負債負擔區間、還款歷史區間（研究性聚合）。拒絕性別、族群、宗教、健康、婚姻等欄位與地理代理風險判斷。預設群組最少 n=30；敏感交叉表做小群組與互補抑制，拒絕任意組合/差分查詢，聚合查詢頻率限制；不能宣稱閾值提供完整匿名保障。

預警規則：A1 產品/批次30+ DPD 比率較前月增加 ≥2 percentage points 且 n≥100；A2 相較固定3月基準增幅達1.5倍（基準>0、n≥100）；A3 缺月/收入缺漏率>5%（資料品質警示）；A4 逾期遷徙惡化比例超出可配置門檻。全部是演示參數，固定版本與有效日，禁止解讀為安泰政策。輸出 group_key、n、觀察/基準、差異、CI、規則版本、資料時間；不要產生個別客戶名單。去重且可追蹤 open→investigating→resolved/dismissed，須覆核理由，稽核變更；不直接觸發授信或催收。

### 5.3 壓力測試（F06）

收入衝擊 -10/-20/-30%；浮動利率情境 +100/+200 bps（僅標記浮動且有必要參數的產品；無資料不模擬）；輸出群組原始/情境償債比中位數、P90、超過示意門檻的比例、缺資料比。分期本息公式 P*r/(1-(1+r)^(-n))，r=年利率/12，r=0 時 P/n；不得把所有既有貸款重新定價。壓力測試不等於違約機率或因果分析。

## 6. 機器學習研究（P1/P2；不是生產決策）

- UCI 公開資料只做歷史研究 benchmark。目標為資料集既有次月違約標籤；先 Logistic Regression（pipeline: impute + scale + fit），不加入未來資訊；ID、性別、教育、婚姻、年齡、其他敏感欄位排除於訓練。不得把標籤或洩漏欄位放入特徵。
- 該資料為單一觀察期的橫截面，不虛構時間切分；固定 seed、stratified train/validation/test 60/20/20，前處理只在 train fit，超參數只看 validation，test 一次性評估；註明不能驗證跨期或安泰實際外推。合成 longitudinal 資料如做研究則以觀察日期切分、按客戶隔離且避免標籤窗重疊；不同資料集絕不混訓。
- 評估 ROC-AUC、PR-AUC、Brier、log loss、calibration bins、KS、lift、class prevalence、bootstrap CI（可選），輸出 aggregate only，對照 base-rate baseline；無保證勝率、不得手工美化結果。模型圖表不得回傳單個客戶預測或 SHAP 個案。
- P2 比較 LightGBM 與 logistic；聚合特徵解釋非因果；模型卡列資料年代、樣本、特徵排除、資料漂移、偏差與公平性限制；公平性評估若需敏感欄位，必須在正式授權、隔離的治理流程進行，P0/P1 不做敏感欄位個別分析或宣稱公平性通過。
- 保存 code commit、data hash、split seed、model config、實際結果、時間、環境；不從未知來源載入 pickle/joblib。模型 artifact 不對外服務；外部 LLM、agent、RAG、網路呼叫全部預設禁用。未來若加 AI，只允許經審核的聚合資訊、資料防洩漏與 prompt injection 測試，不讓 AI 有 SQL、檔案、匯出或核貸權限；需人工確認，禁止直接產生授信結論。

## 7. UI/UX 與路由

設計：專業銀行內部工作台；深海軍藍 #14283F、白/淡灰、青綠重點、琥珀警示。留白、清楚字體、表格對齊、圖表可辨識；不用大面積漸層、玻璃特效、過多卡片；不得用安泰銀行 logo。顏色搭配文字/圖示，達 WCAG AA 目標，鍵盤操作、焦點狀態、圖表表格替代。1280×800 桌面優先，手機可檢視聚合圖表但限制敏感操作。所有畫面有 loading、empty、error、no permission、data stale 狀態。

| 路由 | 功能/驗收 |
|---|---|
| /login | 安全登入、MFA、通用錯誤，不透露帳號是否存在 |
| /portfolio | 組合 KPI、月度走勢、產品結構、資料版本/時間、件數/金額切換 |
| /datasets | 匯入 wizard、schema 樣板、品質摘要、版本/hash，不顯示原始個資 |
| /analytics/segments | 分群表、CI、樣本量、基準、缺值/抑制 |
| /analytics/vintage | heatmap、累計/當期切換、MOB 同口徑比較 |
| /analytics/roll-rate | matrix、列和、UNKNOWN、cure、產品篩選 |
| /analytics/stress | 情境滑桿、參數假設、前後分布、缺值 |
| /analytics/sql | 已核准模板、參數與 SQL 預覽、聚合結果 |
| /alerts | 群組事件列表、詳情、覆核狀態與原因 |
| /reports | 生成/下載受控聚合 CSV，來源、定義與報告 hash |
| /security | 依角色顯示登入/拒絕事件、掃描結果、控制證據、最近復原測試 |
| /research (P1) | 公開資料來源、模型評估、限制，無個案分數 |
| /admin/accounts | 帳號與權限管理；自訂最小介面，關閉未使用的 Django admin |

API 可採同源 JSON endpoints `/api/v1/...`：portfolio、segments、vintage、roll-rate、stress、sql/templates、imports、alerts、reports、security/evidence。所有讀寫共用服務層授權；GET 無狀態修改；POST 使用 CSRF；workspace、dataset、resource 必須後端驗證。統一錯誤 `{code,message,request_id}`；不回 stack trace、SQL、路徑、秘密。HTTP 400/401/403/404/409/413/429/503 正確使用；跨域 ID 使用一致 404/403 策略，避免枚舉。OpenAPI/介面文件不得暴露在非開發網路。

## 8. 資安硬性規格（Security by Design，全部 P0 除非標註）

### 8.1 威脅模型與信任邊界

資產：客戶/貸款資料、分析結果、帳號、session、DB credentials、模型與規則、報表、備份、稽核紀錄、CI/CD。威脅者：外部未授權者、被盜帳號、內部越權、惡意上傳者、遭入侵套件/服務、錯誤配置、具工具權限的 AI agent。依 STRIDE 分析 spoofing/tampering/repudiation/information disclosure/DoS/elevation of privilege。將 browser→app→DB、import→staging→published、report→download、dev→CI→runtime 列入 DFD；各邊界預設拒絕，記錄責任人與殘餘風險。

| 威脅 | 控制 | 驗證 |
|---|---|---|
| 帳密外洩/暴力嘗試 | Argon2id、MFA、登入節流、session 撤銷 | SEC01–03 |
| IDOR/BOLA、跨 workspace | 服務層物件授權、RLS、拒絕預設 | SEC04–05 |
| SQLi、XSS、CSRF | 綁定參數、模板跳脫、CSP、CSRF | SEC06–08 |
| 惡意檔案、解析器 DoS | allowlist、限制、staging、無執行 | SEC09–11 |
| 匯出外洩、差分推斷 | 聚合限制、最小群組、審計、rate limit | SEC12–13 |
| 秘密洩漏、依賴污染 | lockfile、SBOM、SCA、secret scan | SEC14–15 |
| 日誌竄改、權限濫用 | append-only DB role、hash chain、外部錨定規劃 | SEC16–17 |
| 過載、資料損毀 | 限額、timeout、備份與復原 | SEC18–19 |
| 外部 AI、SSRF、資料傳輸 | 無外連、無 URL fetch、工具隔離 | SEC20 |
| 監控失效、事故應變 | 證據、事件告警、桌上演練 | SEC21–22 |

### 8.2 身分、權限、Session（S01）

- 使用 Django 內建 auth/session、Argon2id（可信套件；參數依環境調校）優先；密碼至少15字元、允許長密碼與貼上、不做任意週期強迫變更；拒絕常見弱密碼；禁止明文、可逆密碼儲存、預設 admin/admin。首次 bootstrap 互動輸入或一次性隨機憑證，禁止日誌印出。
- System Admin、Security Auditor 強制 TOTP MFA（可信維護中的套件，不自製演算法）；其他角色同樣支援，正式環境要求全員 MFA/企業 IdP。TOTP seed 機密保存，復原碼單次使用且雜湊，禁止重放；若第一日無法安全實作 MFA，不啟用管理介面或遠端登入，標記 release gate FAIL。正式優先 WebAuthn/FIDO2 等抗釣魚方式；TOTP 非抗釣魚。
- 登入失敗每帳號/來源限制，例如 5 次/5 分鐘 + 指數退避，避免利用硬鎖帳號 DoS；通用錯誤、防帳號枚舉；異常登入告警。可信 proxy 設定明確，不信任任意 X-Forwarded-For。
- Cookie HttpOnly、SameSite=Lax/Strict（依流程）、正式 TLS 下 Secure；session ID 登入、權限升級時輪替；閒置15分鐘、絕對8小時（示意政策），logout/改密碼/停權/角色異動時撤銷既有 session，敏感管理及匯出操作重新驗證；不用 localStorage 儲存憑證。MFA 成功前 session 不授予正常資源。
- 所有 endpoint 逐一驗證 authenticated、active、role、membership、object scope、dataset version。管理者非全資料超級使用者；破窗權限 P2 需工單/雙人核准/時效/完整日誌。權限異動記 actor、target opaque ID、old/new role、reason；禁止自己提權。

### 8.3 Web/API 防護（S02）

- DEBUG=False；明確 ALLOWED_HOSTS、CSRF_TRUSTED_ORIGINS；同源且不開 wildcard CORS；unsafe methods CSRF token + Origin 驗證；框架安全 middleware 正確排序。XSS：context-aware escaping、不使用 innerHTML/mark_safe 注入使用者值；不拼接 SQL、HTML、shell command；不得 eval 使用者輸入。
- CSP 預設 `default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'`，script/style 只本地可信資源、必要 nonce；不開 unsafe-eval；X-Content-Type-Options nosniff、Referrer-Policy no-referrer、Permissions-Policy 禁不必要 API。HTTPS profile 啟用 HSTS，loopback HTTP 不假稱已啟用 TLS。
- Auth 頁面、報表、API 使用 Cache-Control: no-store；禁 Service Worker/第三方追蹤/字體/分析 SDK。所有請求有 request_id，錯誤通用且不顯示 stack trace、DB 內容或 secrets。
- API 限制 body、page size、filter allowlist、排序與日期範圍；每使用者/來源限額（例如讀取 60/min、匯入 3/hour、匯出 5/hour，並以壓測調校）；429 + Retry-After。昂貴分析以 timeout、並行限制、交易與取消機制防資源耗盡。不要透過使用者傳入的 URL 下載資料，不提供代理或 webhook 轉送。正式 DDoS 需網路層防護，本機 rate limit 不是 DDoS 保證。

### 8.4 資料與檔案安全（S03）

- 分類、目的限制、最小蒐集、來源聲明、版本紀錄；只接受 synthetic schema，拒收非必要欄位及疑似個資。所有畫面/匯出維持聚合，不回傳原始資料；任何報表不可含客戶 ID、收入/負債明細、原始 row、真實帳號、自由文字備註。分析群組小樣本/互補抑制與重複查詢限制見 5.2。
- 上傳端依 4.3 驗證內容、大小、編碼、型別；副檔名和 MIME 不能單獨判定安全；路徑由 server 控制；禁止 symlink、可執行檔、archive、遠端資源。CSV 公式內容如 `=`, `+`, `-`, `@`、Tab/CR 等開頭需依欄位型別嚴格驗證；匯出時由可信 CSV writer、字串採公式注入防護（包括前置空白/控制字元與 Unicode 變體）；數值欄位以數值格式輸出，絕不將資料拼成公式。XLSX/PDF optional 不允許 HTML 外連或 JavaScript。
- P0 不設原始檔下載 endpoint、不從公開 URL 服務匯出；下載需每次重新驗權，短期有效，不可猜測 ID，Content-Disposition 安全檔名。報表標 watermark（Synthetic/Research、actor opaque、timestamp、report id），內容 hash，匯出含查詢範圍、筆數、理由、結果；限制批量匯出及報表總量。P2 真實環境須雙人核准、DLP、水印、受管端點/VDI、禁止外部儲存。
- 資料留存預設：暫存檔最長1小時，失敗立即清除；合成報表7日、稽核事件90日、合成資料集30日（僅 MVP 政策，不代表銀行法定期限）。維護命令 dry-run、依 scope、留刪除證據、備份同步到期；稽核留存不由普通 admin 刪除。正式期限依法遵/契約/保全需求設定，須有 legal hold、資料主體權利程序、刪除/匿名化證據。
- 正式環境傳輸 TLS 1.2+（優先1.3）、靜態資料/備份以核准的 AES-256 等成熟加密與 KMS/envelope encryption、金鑰與資料分離，rotation、access audit、復原演練。P0 若無經核准的主機/volume 加密，明確標 encryption-at-rest NOT_RUN，不宣稱完成；只能合成資料本機測試，禁止真實資料與遠端發布。

### 8.5 秘密、環境、網路（S04）

- `.env.example` 只有 placeholder；秘密透過環境或受限 secret file 注入，檔案權限最小，避免在命令列歷史、log、截圖、URL、error、git、CI artifact 曝露。Django SECRET_KEY 必須隨機、不同環境分離；DB service account 最小權限、無共用帳號。正式環境 secret manager/KMS、憑證到期告警、輪替撤銷、非人類身分清冊。發現洩漏須撤銷/輪替、檢查範圍，不能只刪 commit。
- 預設本機 loopback、DB 不對 host、公網 ingress 和 egress 關閉；列出所有監聽點、容器、網路、服務、版本、EoS 與資產 owner。禁止預設遠端 SSH/debug/admin、未知插件。開發、測試、正式使用不同帳號/DB/金鑰/資料。CI 只 synthetic fixture；外部 AI 不可讀取 secrets/data/log/backup。不得將真實客戶資料送入 Claude Code、聊天式 AI、公共 SaaS 或第三方 API。
- 正式零信任：企業 IdP、MFA、受管裝置與健康檢查、網段/微分段、內部加密、雙向身份/服務憑證、持續驗證、邊界內外掃描、集中監控；僅本機 demo 不等於零信任完整落地。

### 8.6 稽核、監控、資安中心（S05）

必須記錄：登入成功/失敗/MFA、logout、權限拒絕、跨 workspace 嘗試、帳號/角色變動、匯入成功/失敗、查詢模板與參數範圍（非原始值）、資料版本發布、規則修改、事件覆核、報表生成/下載、資料清除、設定修改、掃描與復原結果。欄位：UTC ts、actor opaque ID、workspace、action、resource type/id、decision、outcome、request_id、reason code。禁止密碼/OTP/金鑰/session token/raw customer rows/raw SQL parameters；IP 如保留需目的限制，MVP 可截斷/假名化。JSON structured log，CR/LF 等控制字元安全編碼。

稽核 DB 權限 append-only（runtime 不得 UPDATE/DELETE），同一資料鏈以序列/transaction lock 避免並行分叉；canonical JSON + prev_hash → SHA-256，驗證鏈；此設計只能偵測部分竄改，不能防止掌握 DB superuser 的人重建整條鏈。P2 定期將 signed digest 發送至獨立 WORM/外部可信儲存、集中 SIEM。若稽核寫入失敗，敏感修改/匯出須 fail closed，讀取依風險限制並告警。

資安中心呈現：登入失敗率、拒絕/越權事件、匯出量、匯入拒絕、稽核完整性、依賴掃描與 secret scan、備份復原結果、資安控制測試狀態與最近執行時間；每項 PASS/FAIL/NOT RUN/NA，含證據、工具版本、限制。NA 需理由。無掃描資料不可顯示「安全100%」。告警例：短時間多次登入失敗、跨 workspace 連續拒絕、超量匯出、稽核鏈失敗、掃描 Critical/High、服務重啟、備份失敗。告警工作流 open/triage/contained/resolved，記錄責任人與時限；不要把資料放入通知內容。

### 8.7 安全開發與供應鏈（S06）

- 採 OWASP ASVS 5.0 相關 L2 控制作為檢核參考（不是通過 ASVS 認證），列 control→實作→test→evidence→status；遵循 OWASP 檔案上傳指引 [R10–R11]。
- requirements.lock 固定所有直接/遞迴依賴及 hash；套件來源清楚，避免不維護、typosquat 與不必要 SDK。容器 base image pin digest 或明確可重現 tag + digest；不在 build 放 secrets；定期更新與 rollback。產出 CycloneDX SBOM（工具可用才宣稱產出）；CI actions pin 完整 commit SHA，minimal GITHUB_TOKEN permissions、禁止不可信 PR 取得 secrets；不自動執行下載的指令。
- CI pipeline：format/lint → unit → PostgreSQL integration/RLS → security tests → dependency scan (pip-audit) → SAST (Bandit/Semgrep) → secret scan (Gitleaks) → container/image scan (Trivy/Grype，若適用) → SBOM → local DAST（例如 OWASP ZAP baseline，僅授權本機）→ test evidence。可用等效可信工具，記錄 version/config/exit code；掃描器不能代替人工驗證或滲透測試。
- 禁止 hardcoded secret、未修補可利用的 Critical/High、授權繞過、SQL injection、敏感匯出未授權。風險動態排序：對外曝險、已利用、可自動利用、控制權/資料影響，參考 CISA KEV/EPSS/CVSS（評分不是唯一依據）。Demo 對外未開放；正式修補 SLA 由銀行核定，建議已利用/重大對外漏洞立即隔離並24–72h內修復或補償控制，高風險7日內，其餘風險排序；這是專案提案而非法定期限。每個 issue 附 owner、severity、證據、修復、複測、到期日；無證據不得關閉。

### 8.8 事故應變、營運韌性與備份（S07）

建立 `docs/SECURITY_RUNBOOK.md`：發現異常 → 保留證據/UTC時間 → 分類與通報責任人 → 隔離服務與撤銷 session/key → 修補/重建 → 驗證與復原 → 事後報告/根因/改善。不得直接清除證據、任意接觸銀行系統或假裝已通知監理。正式個資事故依適用法規、機構通報制度與時限執行，法遵確認後填入，不自行寫死錯誤法定時限。

- 本機 synthetic DB 每日備份（MVP 以手動可重現命令示範）；限制檔案權限、獨立目錄、checksum、復原到隔離空 DB，不覆蓋運作中 DB；核對 schema、row counts、抽樣 metrics、audit chain。若無加密儲存僅限 synthetic；正式要求加密、分離帳號、不可變/異地備份、刪除保護與定期復原測試。
- 建議 demo RPO≤24h/RTO≤2h 為目標，不是實測；記實際 restore elapsed time 和復原時間點。正式由 BIA 定義。壓測/演練只在授權本機，禁止掃描或測試安泰/其他銀行。
- 桌上演練三例：帳號失竊與批量匯出、供應鏈漏洞與可能外連、資料庫破壞/不可用；另增加 AI 產生大量漏洞利用的情境（僅防禦流程模擬，不製作攻擊工具）。記錄偵測、隔離、證據、修復、復原及負責人。未有實際經營階層或 SOC，標記正式治理未完成。

## 9. 法規及安泰銀行資安治理對照

參考金管會金融業零信任指引、金融控股公司及銀行業內部控制及稽核制度實施辦法、金融機構資通安全防護基準（銀行公會列表 2025-02-12）、金融業 AI 指引、個資法與雲端委外規範 [R05–R09,R12–R14]。2026-11-26 金管會發布資安強化措施的報導指出，金融機構須於2026年底完成14項自評並提董事會；以下為依媒體報導重建的控制對照，不是官方自評表，正式用途應取得原文及現行版本。[R15–R16]

| 面向/控制 | MVP 對應 | 正式待補 |
|---|---|---|
| 1 對外連線清冊/關閉非必要服務 | loopback、port inventory、網路測試 | 全行資產清冊/曝險管理 |
| 2 已利用重大漏洞優先修補 | SCA、漏洞排序、release gate | KEV/情資接入、緊急修補流程 |
| 3 EoS 管理 | 版本/支援期限清冊 | 汰換及補償控制核准 |
| 4 管理介面最小授權/MFA | RBAC、TOTP、拒絕外部存取 | 企業 IdP/PAM/FIDO2 |
| 5 外部人員身分及閒置權限 | 禁外部存取、停權撤銷測試 | 委外身分審核及定期複核 |
| 6 非人類身分與金鑰 | DB role、secrets inventory | KMS/短效憑證、供應商治理 |
| 7 越權與個資查詢輸出 | RLS、聚合、下載權限測試 | DLP/端點管理、正式滲透測試 |
| 8 外洩衍生詐騙 | 無真實交易/客戶，MVP NA | 交易監控、客戶提醒 |
| 9 IOC 封鎖/回溯 | 日誌格式/事件流程演示 | F-ISAC/SOC 情資回溯 |
| 10 即時監控有效性 | 本機告警與合成事件測試 | 24/7 SOC/SIEM |
| 11 事件應變能力 | runbook、復原測試 | 實際人員、通報 SLA、BCP |
| 12 AI 攻擊情境演練 | 桌上演練腳本與記錄 | 經營階層與跨部門實際參與 |
| 13 零信任七要項 | 最小權限、MFA、網段隔離 | 裝置納管/健康檢查、TLS 全面、集中掃描監控 |
| 14 防禦性 AI | 先傳統工具掃描；不開外部 AI | 受控試點/模型風險審查 |

個資法在2025年有修正及部分條文施行日期另定的情況 [R08]；不得將舊第27條或新條文一律宣稱已生效。正式導入前由法遵核對現行施行狀態、銀行保密義務、保存/通知、資料跨境與作業委外規範。ISO 27001 是資訊安全管理系統驗證，安泰官網披露的驗證不代表本作品獲證，也不等於每個系統零漏洞。不得把上述對照當成法律意見、銀行核可或完整合規聲明。

## 10. 測試設計與金融驗算

建立獨立小型 fixture（不可從待測函式生成 expected）：
- 4筆 OPEN 帳戶，DPD 0/30/60/90，餘額100/200/300/400：30+件數率75%，30+餘額率90%，90+件數率25%，90+餘額率40%。另測 CLOSED 排除、缺 DPD 分母、零分母 N/A。
- 客戶無擔保債務600,000/月收入50,000→DBR proxy=12；月償債15,000→30%；收入減20%→40,000、DBR=15、償債比37.5%；兩筆貸款 join 不得重複計數。零/缺收入 N/A。
- 零利率本金120,000、12期→每月10,000；正利率測獨立 Decimal 公式及誤差範圍；浮動利率缺參數不可算。
- Roll Rate：t期3筆 CURRENT，次月 CURRENT/30–59/缺資料各1，三格各1/3；row sum=100%，缺資料 UNKNOWN。另測 CLOSED/CHARGED_OFF 終態、跳月、重複、無後續觀察窗口。
- Vintage：同一撥款 cohort 4筆、成熟且完整狀態，M1曾30+ 1筆→25%；M2新增1筆→累計50%；原本逾期已恢復不應降低累計值；尚未成熟留白，已知結清與未知分開。
- 研究分群：n=29抑制、n=30仍需互補/差分檢查；比較基準0時倍數 N/A；Wilson CI 應在0–1，事件率無法確認不納入分母。
- 資料輸入：錯誤 FK/跨 workspace/日期/負值/重複/非法欄位/超限/匯入中斷，無部分提交；同 hash 重匯結果一致。時間旅行測試：變更未來資料不應改變歷史 as_of 結果。UI、SQL、報表同一篩選結果一致。

## 11. 資安驗收矩陣（必須執行並保存結果）

只對自己的本機測試環境操作，使用合成 fixtures；不掃描安泰銀行，不使用真實憑證。以下是防禦驗證，不需要製作通用攻擊工具。每項 `test_id, command, expected, actual, status, evidence, commit`。標有「正式」者是後續環境門檻，其餘為 P0 demo gate；部分掃描工具缺失不得虛報，可標 NOT RUN，禁止將 demo 稱為完成安全驗收。

| ID | 驗證 | 期望結果 |
|---|---|---|
| SEC01 | 密碼儲存、登入節流、通用錯誤 | 無明文/帳號枚舉；節流有效 |
| SEC02 | MFA 前存取、錯誤OTP、重放、復原碼 | 一律拒絕不合法使用；復原碼單次 |
| SEC03 | session fixation、登出、逾時、停權、角色變更 | token 輪替與撤銷有效 |
| SEC04 | 未登入及不同角色直接呼叫所有 routes/API | 後端 deny-by-default，無資料洩露 |
| SEC05 | workspace A 查 workspace B 的 dataset/report/alert；DB 無 context、跨連線 context | 404/403、RLS 拒絕、無 cache/context 洩漏 |
| SEC06 | SQL 模板非法參數、未知模板/排序/多語句 | 不執行任意 SQL；限額/timeout 有效 |
| SEC07 | 使用者控制文字的 HTML/JS 顯示 | 文字安全跳脫、CSP 阻止未授權 script |
| SEC08 | 無/錯誤 CSRF、跨站 POST、CORS | 不修改狀態、不允許不可信 origin |
| SEC09 | 不合法 CSV 欄位/內容/編碼/檔案類型/路徑名稱 | 拒絕、無執行、無原始值回顯 |
| SEC10 | 超大上傳、超長欄位、多列/timeout | 413/400/受控 timeout，不拖垮服務 |
| SEC11 | 匯入 rollback、暫存清理、原檔直連 | 無半成品、無原檔下載、暫存清除 |
| SEC12 | 匯出角色、跨 workspace/過期 ID、直接下載 | 每次驗權、不含客戶明細，拒絕紀錄完整 |
| SEC13 | CSV formula injection、小群組、互補/差分 | 無公式執行；抑制或拒絕危險查詢 |
| SEC14 | secrets scan、DEBUG、cookie、headers、cache | 無可用秘密；本機/正式配置差異明示 |
| SEC15 | SCA/SAST/容器掃描/SBOM | 生成實際報告；無未修復可利用 Critical/High |
| SEC16 | app/普通 admin 修改刪除 audit、注入控制字元 | DB 拒絕、日誌安全編碼 |
| SEC17 | 測試稽核 hash chain 竄改、寫入失敗 | 能偵測；敏感操作 fail closed |
| SEC18 | 登入/分析/匯出負載與速率限制 | 429/timeout 正常；記 p95、錯誤率/資源 |
| SEC19 | 備份校驗、復原、失敗情境 | 隔離 DB 還原，資料數/metrics 一致，記 RTO |
| SEC20 | DB host port、非 loopback、網路外連、任意 URL | 不對外暴露、不允許 outbound、無 URL fetch |
| SEC21 | 注入合成拒絕/匯出/登入告警事件 | 資安中心出現真實事件、可追溯 |
| SEC22 | 三類事故與 AI 攻擊桌上情境 | 有記錄、責任人、復原與限制說明 |
| SEC23 | 正式 TLS、KMS/加密備份、企業 MFA/SSO | 正式門檻；本機未配置則 NOT RUN |
| SEC24 | 正式獨立滲透測試、DLP、SIEM、WORM、BCP | 正式門檻；未配置明列 |
| SEC25 | P1 XLSX 巨集、外鏈、壓縮超限、公式、掃描不可用 | 必須拒絕/關閉該功能，不可假裝通過 |

測試覆蓋率目標：核心金融公式與授權分支≥90%，整體≥80%（目標，不是實測），不能只追 coverage 百分比；所有關鍵權限與跨資料域矩陣必須逐案驗證。E2E 使用 Playwright（可用時）涵蓋登入→匯入→分析→群組事件→報表→審計；提供失敗路徑。若無瀏覽器測試工具記 NOT RUN，仍執行 Django integration test。

## 12. 效能、可靠性與容量

P0 資料10,000客戶；P1 50,000客戶與至少12月快照。基準測試先記 CPU/RAM/OS、DB版本、實際資料筆數、索引、併發量、warm/cold cache。目標：單人 dashboard p95<2s、聚合分析 p95<3s；5個並行分析 p95<5s、無未預期5xx；匯入25MiB在定義資源上限內完成或清楚拒絕。此為設計目標非既有成果。使用 pytest/簡單本地負載工具，僅 loopback，測 rate limit 是否符合預期；不以大量網路流量做外部壓測。

建立必要 indexes `(workspace_id,dataset_id,snapshot_month_end)`、`(dataset_id,loan_key,snapshot_month_end)`，檢查 EXPLAIN（非 raw customer dump）；避免 N+1、跨月無索引 join、未授權 cache，cache key 包含 workspace/dataset/version/filter/role 或 P0 不使用。交易原子性、匯入去重、重複 alert 不生成兩筆、失敗 report 不提供下載。

## 13. 一日實作路線（10小時目標，非保證）

| 時段 | 實作 | 出口條件 |
|---|---|---|
| 0:00–1:15 | 初始化、威脅模型、Django/Postgres、帳號/角色/MFA/隔離 | auth/deny/RLS 基礎測試 |
| 1:15–2:45 | schema、seed、CSV 匯入、品質與交易 | 資料版本可重現、非法資料拒絕 |
| 2:45–4:15 | SQL templates、KPI、分群、DBR與壓力測試 | 金融 fixture 測試通過 |
| 4:15–5:45 | Vintage、Roll Rate、Cure、圖表 | 同口徑驗算與缺月處理 |
| 5:45–6:45 | 群組預警、覆核、聚合報表 | 下載權限、匯出防護、事件去重 |
| 6:45–8:15 | 資安中心、headers、日誌、掃描、備份復原 | SEC 矩陣證據 |
| 8:15–9:15 | E2E/效能/跨 workspace/邊界測試、修復 | 無安全阻斷缺陷才可繼續 |
| 9:15–10:00 | README、展示腳本、證據與完成清單 | P0 狀態透明、可重現啟動 |

時間不足先移除 XLSX、模型、PDF、AI、進階 UI；P0 模組若仍未完成則如實列出，必要時優先縮小到 CSV+核心 analytics+auth+audit。不得為趕時間關閉安全控制。P1/P2 只在 P0 全部驗收後繼續。

## 14. 交付物與發布門檻（Definition of Done）

交付：可運作程式碼、migration、合成資料生成器、四種 CSV schema/template、測試 fixtures、lockfile、Dockerfile/compose、README（安裝/啟動/停止/清除/重建/復原）、API/資料字典、指標定義、威脅模型、資安 runbook、法規對照、測試/掃描/SBOM/效能 evidence、demo guide、model card（僅若做 P1）、未完成清單及 ADR。建議提供 `make setup`, `make seed`, `make test`, `make security`, `make run`, `make backup-test` 或等效明確命令。不得在 repo 留下真實資料、secret 或可用預設憑證。

**本機展示 gate：** P0 功能實際可用、金融驗算通過、角色/跨域/匯入/匯出/審計安全測試通過，無未修復 Critical/High 可利用弱點；核心掃描與復原測試有證據。合成專用、loopback、禁止外部連線。若未通過，狀態 `DEVELOPMENT_ONLY / BLOCKED`，列原因，不可宣稱已完成安全驗收。即使通過也僅 `LOCAL_SYNTHETIC_DEMO_READY`，不是 production-ready。

**正式銀行 gate：** 真實資料使用合法授權/目的與保密審查；銀行 IT/資安/法遵/風控獨立審查、PIA/DPIA（依適用）、模型獨立驗證、公平性及人工監督、正式加密與 KMS、企業身分與受管裝置、資料/網路隔離、DLP、SOC/SIEM、PAM、獨立滲透測試與修復複測、營運持續/事故通報與供應商審查、變更核准。未獲明確授權不得開放公開網路或連入銀行環境。正式環境所需資安控制與人力不可能以一天代替。

Claude 最終回報格式：
```text
Release status: LOCAL_SYNTHETIC_DEMO_READY | DEVELOPMENT_ONLY | BLOCKED
Completed features: [Fxx, file paths, test evidence]
Financial validation: [Mxx, expected, actual]
Security controls: [SECxx, PASS/FAIL/NOT_RUN/NA, evidence, limitations]
Commands executed: [command, exit code]
Performance: [environment, load, measured results or NOT_RUN]
Remaining gaps: [severity, owner, reason, proposed fix]
Run instructions: [exact commands]
No production claims; no fabricated metrics.
```

## 15. 面試展示建議（5–8分鐘）

1. 說明對應安泰銀行公開職缺：SQL、資料探勘、風險客群分析，明示獨立作品及資料來源。
2. 登入並選合成資料版本；顯示缺失/異常拒絕與資料 hash。示範 SQL 模板與篩選變數。
3. Dashboard→Vintage→Roll Rate：找一個刻意生成的批次異常，顯示分母、樣本量、缺漏與對照基準；說明不是因果推論。
4. 分群預警→人工覆核→輸出聚合報表，展示該事件可追溯至查詢版本。強調不做自動授信。
5. 切換低權限帳號示範越權被拒、資安中心稽核、依賴掃描與復原實測。若模型研究未完成，坦白說明；不要用 mock 結果冒充實測。

作品亮點應是「可重現的銀行風險分析 + 可驗證的資料安全」，而不是宣稱比銀行內部系統更安全或模型高勝率。

## 16. 參考資料（2026-11-28 查詢）

[R01] 安泰銀行公開職缺，104 應徵分析：https://www.104.com.tw/jobs/apply/analysis/974da?jobsource=job_same_b ；職缺索引：https://www.104.com.tw/job/similar/9772o （職缺全文與後續狀態以銀行公告為準。）

[R02] 安泰銀行公司治理揭露（資訊安全政策、ISO 27001:2022）：https://www.entiebank.com.tw/entie/0.1.4.3

[R03] UCI Machine Learning Repository, Default of Credit Card Clients：https://archive.ics.uci.edu/dataset/350/default%2Bof%2Bcredit%2Bcard%2Bclients

[R04] OCC, Retail Lending, Comptroller's Handbook（Vintage/Roll Rate 歷史實務參考；不當作台灣法規或現行 OCC 唯一監理依據）：https://occ.treas.gov/publications-and-resources/publications/comptrollers-handbook/files/retail-lending/pub-ch-retail-lending.pdf ；2026 年另有新版 lending/portfolio handbook：https://www.occ.treas.gov/publications-and-resources/publications/comptrollers-handbook/files/lending-loan-portfolio-risk-management/index-lending-loan-portfolio.html

[R05] 金管會，金融業導入零信任架構參考指引：https://law.fsc.gov.tw/LawContent.aspx?id=GL003923

[R06] 金管會，金融控股公司及銀行業內部控制及稽核制度實施辦法：https://law.fsc.gov.tw/LawContent.aspx?id=FL049894

[R07] 銀行公會，會員重要規範列表（金融機構資通安全防護基準）：https://www.ba.org.tw/memberStandard/index?cid=13

[R08] 全國法規資料庫，個人資料保護法（確認各條施行狀態）：https://law.moj.gov.tw/LawClass/LawAll.aspx?Pcode=I0050021

[R09] 金管會，金融業運用人工智慧(AI)指引：https://www.fsc.gov.tw/websitedowndoc?file=chfsc%2F202408231741530.pdf&filedisplay=%E9%99%84%E4%BB%B6_%E9%87%91%E8%9E%8D%E6%A5%AD%E9%81%8B%E7%94%A8AI%E6%8C%87%E5%BC%95.pdf

[R10] OWASP ASVS：https://github.com/OWASP/ASVS

[R11] OWASP File Upload Cheat Sheet：https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html

[R12] 銀行公會，金融機構作業委外使用雲端服務自律規範：https://www.ba.org.tw/memberStandard/details?id=114

[R13] 金管會，金融資安行動方案2.0：https://www.fsc.gov.tw/websitedowndoc?file=chfsc%2F202212291809180.pdf&filedisplay=%E9%87%91%E8%9E%8D%E8%B3%87%E5%AE%89%E8%A1%8C%E5%8B%95%E6%96%B9%E6%A1%882.0_1227.pdf

[R14] 金管會提醒金融業強化前沿AI模型攻擊風險整備（行政院國家永續發展委員會轉載）：https://ncsd.ndc.gov.tw/Fore/News_detail/b0d14828-23ce-49ad-be2b-53b019348a71

[R15] 聯合報，2026-11-26，金融業資安強化措施及14項自評報導：https://udn.com/news/story/7239/9904008 （媒體報導，未取得官方自評原表。）

[R16] 中央社，2026-11-27，金融資安韌性與供應商聯防措施：https://www.cna.com.tw/news/afe/202611270238.aspx

本文件為工程規格與公開資料調查，不是已完成的軟體、測試或合規審查。公開來源僅支援背景和設計依據；所有架構、閾值、工時、測試目標為專案設計決策，須依實際環境驗證。
