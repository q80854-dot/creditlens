# 資料字典與指標定義（metric_version `m-2026.11-v3`）

> **v3 變更（2026-11-29 第二輪審查）**：M11 首期逾期只評估「觀察窗已結束」（W2 ≤ as_of）的貸款；v2 會把未結束觀察窗中「提早發生的事件」算進來，而尚未能確認的非事件不算，使未成熟批次的比率被高估。
>
> **v2 變更（2026-11-29，分析審查發現）**：M08 Vintage 與 M11 首期逾期 proxy 中，**已確認的 30+／轉銷事件視為吸收狀態**——事件發生後即使之後缺月，該貸款仍留在分子與分母（v1 會把它移入「未知」，使累計率被低估、且可能下降）。M11 的首期到期日只取 as_of 以前的快照（避免前視）。其他指標定義不變。

金額 `NUMERIC(18,2)` TWD；利率 `NUMERIC(9,6)`（0.05 = 5%）；日期以 UTC/業務日期儲存、Asia/Taipei 顯示；快照為**月末狀態**。所有業務表含 `workspace_id`（FORCE RLS），子表以複合 FK 綁定同一 `dataset_id + workspace_id`。

## 資料表

| 表 | 主要欄位與約束 |
|---|---|
| `workspace` / `membership` | 工作區；成員角色（ANALYST / RISK_REVIEWER / SECURITY_AUDITOR），unique(workspace,user) |
| `dataset` | id, version, sha256（四檔雜湊合成）, seed, schema_version, status, as_of_date, first_month_end, row_counts, file_hashes, source_declaration；unique(workspace,source,sha256,schema_version) |
| `customer` | customer_key `SYN-C\d{6,7}`, monthly_verified_income（可空）, income_as_of_date, unsecured_balance, monthly_debt_payment；非負 |
| `loan` | loan_key `SYN-L\d{6,7}`, customer_key（複合 FK）, product PERSONAL_LOAN/CREDIT_CARD/MORTGAGE, origination_date, original_amount（信用卡為額度）, annual_rate, rate_type FIXED/FLOATING/UNKNOWN, term_months, collateral_value/valuation_date, currency=TWD |
| `monthly_snapshot` | loan_key, snapshot_month_end（CHECK 月末）, principal_balance, remaining_term_months, current_annual_rate, amount_due, amount_paid, dpd（可空 = 缺漏）, account_state OPEN/CLOSED/CHARGED_OFF, first_due_date, payment_due_date |
| `customer_monthly_snapshot` | customer_key, snapshot_month_end, verified_monthly_income, unsecured_balance, monthly_debt_payment, card_limit, card_balance（客戶層，DBR 來源，不由貸款 join 累計） |
| `import_job` + `stg_*` | 匯入暫存（同欄位）；發布後清除 |
| `metric_run` | template, as_of, metric_version, filter_json, result_hash, actor |
| `alert` | rule_id, group_key, rule_version, observation_month, severity, evidence_json（聚合）, status, reviewer, reason；unique(dataset,group_key,rule_version,observation_month) |
| `report` | report_type, status DRAFT/APPROVED, content（聚合 CSV）, content_hash, expires_at（7 日）, download_count |
| `audit_event` | ts_utc, actor（不透明 UUID）, workspace, action, resource, decision, outcome, request_id, reason_code, meta（範圍/計數）, prev_hash, event_hash |
| `security_evidence` / `security_alert` | 控制證據（PASS/FAIL/NOT_RUN/NA）；資安告警（OPEN→TRIAGE→CONTAINED→RESOLVED） |

## CSV 匯入合約 v1（固定 header，未知欄位拒絕）

`customers.csv`、`loans.csv`、`monthly_snapshots.csv`、`customer_monthly_snapshots.csv`，欄位同上表（不含 workspace/dataset）。樣板可於「資料集」頁下載。UTF-8（可含 BOM）；單檔 ≤25 MiB／250,000 列／欄位 256 字元；全批 ≤100 MiB；解析 30 秒。日期 1900–2100。數值不接受負號、指數、千分位、公式字元。疑似真實個資（身分證/居留證/手機/email/帳號樣式）→ 整批拒絕、不回顯、不保存。交叉檢查：孤立 FK、撥款前快照、終態後重開、擔保缺估值日、客戶快照超出範圍、撥款晚於 as_of。

## 指標定義

| ID | 定義 | 分母／缺漏處理 |
|---|---|---|
| M01 | Active exposure = 月末 OPEN 本金總和 | 非 EAD、非核准額 |
| M02 | 30+/60+/90+ DPD 件數比率 = OPEN 且 dpd≥門檻 / OPEN 且 dpd 已知 | dpd 缺漏另計；零分母 N/A |
| M03 | DPD 餘額比率 = 同門檻本金 / OPEN 且 dpd 已知本金 | 與件數率分開 |
| M04 | DBR proxy = 無擔保債務餘額 / 經確認月收入（倍數） | 收入缺漏或 0 → N/A；非 DBR22 合規判斷；示意門檻 22 |
| M05 | 償債比 = 每月應償債額 / 經確認月收入 | 同上；示意門檻 50% |
| M06 | LTV = 房貸本金 / 估值 | 無估值 N/A；示意門檻 80% |
| M07 | 額度使用率 = 卡債餘額 / 額度 | 僅額度>0；不截斷 100% |
| M08 | Vintage：撥款月×MOB（月末年月差，撥款月=M0）。累計 = 曾 30+ 或轉銷 / 自 M0 起連續可確認（或於可確認區間內終態）之帳戶；當期 = MOB 月末 OPEN 30+ / OPEN dpd 已知 | 缺月或 dpd 缺漏 → 未知；未成熟格不產生；觀察期前撥款（左截斷）排除 |
| M09 | Roll rate：t 期 OPEN → t+1 同帳戶狀態 / t 期來源狀態數 | 下一期無資料或 dpd 缺漏 → UNKNOWN，不視為結清；列和 100% |
| M10 | Cure = t 期逾期且 t+1 OPEN dpd=0 / t 期逾期且 t+1 狀態已知 | UNKNOWN 另列 |
| M11 | 首期逾期 proxy：首期到期月起連續 3 個月末內 30+ 或轉銷 | 觀察窗完整（或窗內可確認終態）才入分母；不完整 → 未知；未結束 → 未成熟 |
| M12 | 群組事件率：as_of 月末 OPEN 且 30+ / OPEN dpd 已知；Wilson 95% CI；與基準百分點差、相對倍數 | n<30 抑制；單一抑制 → 互補抑制；產品篩選差分防護；基準 0 → 倍數 N/A |
| M13 | 資料品質：收入缺漏或 0 / 客戶；dpd 缺漏 / OPEN 列；缺月 = 前月 OPEN 而當月無快照 / 前月 OPEN | 均列分子分母；as_of 距今 >60 天標陳舊 |
| F06 | 壓力：收入 ×(1−s)，s∈{10,20,30}%；FLOATING 且具利率/剩餘期數/本金者月付差 = A(P,r+Δ,n) − A(P,r,n)，A=P·i/(1−(1+i)^−n)，i=r/12，i=0 時 P/n；Δ∈{100,200} bps | 固定利率不重新定價；缺參數計數不模擬 |

不將 90+ 稱為法定逾放比；無核准/損失資料，不展示 Approval Rate、bad debt、ECL。

## 預警規則 `rules-2026.11-v4`（示意參數，非任何銀行政策）
A1 產品/撥款季 30+ 件數率較前月 +≥2pp、n≥100、事件≥10；A2 ≥ 前 3 月**合併基準**（Σ事件/Σn，且每個基準月 n≥30）1.5 倍（基準>0、n≥100、事件≥10；v4 起只評估撥款滿 6 個月的批次）；A3 缺月率或收入缺漏率 >5%（分母≥100）；A4 惡化遷移比例 >6%（n≥100）。評估最近 3 個觀察月，去重。嚴重度：差距 ≥5pp 或（倍數 ≥2 且差距 ≥2pp）為 HIGH；差距 <1pp 為 LOW；其餘 MEDIUM（A1、A2 皆同時看差距與倍數）。v3 變更（2026-11-29 分析審查）：A1 嚴重度補上倍數；A2 基準由三個月比率的簡單平均改為合併比率，並要求每個基準月樣本 ≥30，避免小樣本雜訊使基準過低而誤報 HIGH。
