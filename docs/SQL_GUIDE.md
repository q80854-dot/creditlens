# SQL 面試準備指南（用 CreditLens 自己的資料學）

> 本文所有查詢都**實際執行過**，結果數字與網站畫面一致（合成資料 seed=42，在 Linux 開發環境與全新 Docker 安裝上的資料集雜湊都是 `d2b00fcf0bc3`；若你電腦「資料集」頁顯示相同雜湊，跑出來的數字就會一樣）。
> 練習方式：Docker 啟動後雙擊 **`SQL練習.bat`**（唯讀模式，無法改到資料），把下面的查詢貼進去按 Enter。題目原檔：[`sql_practice.sql`](sql_practice.sql)。

**建議讀法（約 60 分鐘）**：第 1 節背熟 →第 2–4 節邊看邊在練習視窗執行 → 第 5 節陷阱一定要會講 → 第 6 節面試題至少讀兩遍。

---

## 1. 三十秒講法（面試官問「你的專案怎麼用 SQL？」）

> 「所有指標都是用 SQL 在 PostgreSQL 裡**聚合**算出來的，例如逾期率、Vintage、Roll Rate。
> 但我**刻意不開放任意 SQL**：系統只能執行 9 個事先審核過的唯讀查詢模板，參數只能從固定清單選，並用綁定參數傳入，所以沒有 SQL injection 的空間。
> 執行查詢的資料庫帳號只能讀分析用的檢視表，5 秒逾時、最多 1,000 列，而且資料庫層用 Row-Level Security 強制只看得到自己工作區的資料。
> 數字正確性方面，我另外用 Python 寫了一套獨立計算，和 SQL 結果逐格比對，在 5 萬名客戶規模下 0 不一致。」

## 2. 先認識資料表（最重要的觀念：**一列代表什麼**）

| 表 | 一列 = | 重要欄位 |
|---|---|---|
| `customer` | 一位客戶 | `customer_key`、`monthly_verified_income`（月收入） |
| `loan` | 一筆貸款 | `loan_key`、`customer_key`、`product`、`origination_date`（撥款日） |
| `monthly_snapshot` | **一筆貸款在某個月底的狀態** | `snapshot_month_end`、`principal_balance`、`dpd`（逾期天數）、`account_state` |
| `customer_monthly_snapshot` | 一位客戶在某個月底的狀態 | 收入、每月應償債額、無擔保債務 |

> 面試金句：「寫 SQL 前先確認資料的**粒度（grain）**，也就是一列代表什麼。一位客戶有多筆貸款、一筆貸款有很多個月，粒度搞錯就會重複計算。」

所有查詢都會加上 `dataset_id = (SELECT id FROM dataset WHERE name = 'synthetic-portfolio')`。這是**子查詢**：先找出示範資料集的 id，再只看那份資料。資料庫裡有兩個工作區的資料，不加這個條件，數字會混在一起（下面的練習視窗是管理者連線，看得到全部；在網站裡，Row-Level Security 會自動擋掉別的工作區）。

## 3. 五個核心語法（每個都配逾期資料的例子）

### 3.1 `SELECT … FROM … WHERE`：選欄位、選列
```sql
SELECT snapshot_month_end, count(*) AS rows
FROM monthly_snapshot
WHERE dataset_id = (SELECT id FROM dataset WHERE name = 'synthetic-portfolio')
GROUP BY snapshot_month_end
ORDER BY snapshot_month_end DESC
LIMIT 3;
```
結果：2026-10-31 有 10,735 列、2026-09-30 有 10,095 列、2026-08-31 有 9,730 列（含已結清、轉銷的列）。`ORDER BY … DESC` 由新到舊，`LIMIT 3` 只取 3 列。

### 3.2 `GROUP BY` + 聚合函數：分組統計
```sql
SELECT l.product, count(*) AS open_accounts, sum(s.principal_balance) AS open_balance
FROM monthly_snapshot s
JOIN loan l ON l.dataset_id = s.dataset_id AND l.loan_key = s.loan_key
WHERE s.dataset_id = (SELECT id FROM dataset WHERE name = 'synthetic-portfolio')
  AND s.snapshot_month_end = '2026-10-31' AND s.account_state = 'OPEN'
GROUP BY l.product
ORDER BY l.product;
```
結果：信用卡 4,708 個帳戶、房貸 1,749 個、信貸 4,191 個。`count(*)` 數列數，`sum()` 加總金額；SELECT 裡沒被聚合的欄位（product）一定要出現在 GROUP BY。

### 3.3 `JOIN`：把兩張表接起來
上一題就用了 JOIN：快照表沒有產品別，要用 `loan_key` 接到 `loan` 表拿 `product`。
- `JOIN`（INNER JOIN）：兩邊都有才保留。
- `LEFT JOIN`：左邊全部保留，右邊沒有就是 NULL（Roll Rate 會用到，見 4.1）。

### 3.4 `CASE WHEN`：把數值分桶
```sql
SELECT CASE WHEN dpd IS NULL THEN 'UNKNOWN' WHEN dpd = 0 THEN 'CURRENT' WHEN dpd < 30 THEN '1-29'
            WHEN dpd < 60 THEN '30-59' WHEN dpd < 90 THEN '60-89' ELSE '90+' END AS bucket,
       count(*) AS accounts
FROM monthly_snapshot
WHERE dataset_id = (SELECT id FROM dataset WHERE name = 'synthetic-portfolio')
  AND snapshot_month_end = '2026-10-31' AND account_state = 'OPEN'
GROUP BY 1 ORDER BY 1;
```
結果：CURRENT 10,157、1-29 208、30-59 97、60-89 70、90+ 97、UNKNOWN 19。`GROUP BY 1` 表示用第 1 個欄位分組。**注意順序**：先判斷 `IS NULL`，缺漏的 dpd 不能被歸到任何逾期區間。

### 3.5 `FILTER` 與 `NULLIF`：算比率的正確寫法
```sql
SELECT l.product,
       count(*) FILTER (WHERE s.dpd >= 30)        AS dpd30,
       count(*) FILTER (WHERE s.dpd IS NOT NULL)  AS known,
       round(100.0 * count(*) FILTER (WHERE s.dpd >= 30)
             / NULLIF(count(*) FILTER (WHERE s.dpd IS NOT NULL), 0), 2) AS rate30_pct
FROM monthly_snapshot s
JOIN loan l ON l.dataset_id = s.dataset_id AND l.loan_key = s.loan_key
WHERE s.dataset_id = (SELECT id FROM dataset WHERE name = 'synthetic-portfolio')
  AND s.snapshot_month_end = '2026-10-31' AND s.account_state = 'OPEN'
GROUP BY l.product ORDER BY rate30_pct DESC;
```
結果：信貸 174/4,183 = **4.16%**、信用卡 1.62%、房貸 0.80%（和網站「組合總覽」一致）。
- `FILTER (WHERE …)`：只數符合條件的列，一次算出分子和分母。
- `NULLIF(x, 0)`：分母是 0 時變 NULL，結果是 NULL（畫面顯示 N/A），不會出錯，也不會假裝是 0%。
- `100.0` 而不是 `100`：避免整數除法把小數吃掉。

## 4. 三個進階技巧（Roll Rate、逐月比較、DBR）

### 4.1 自我 `LEFT JOIN`：Roll Rate（本月 → 下月）
```sql
SELECT CASE WHEN t.dpd = 0 THEN 'CURRENT' WHEN t.dpd < 30 THEN '1-29' ELSE '30+' END AS from_state,
       CASE WHEN n.loan_key IS NULL THEN 'UNKNOWN' WHEN n.account_state <> 'OPEN' THEN n.account_state
            WHEN n.dpd = 0 THEN 'CURRENT' WHEN n.dpd < 30 THEN '1-29' ELSE '30+' END AS to_state,
       count(*) AS accounts
FROM monthly_snapshot t
LEFT JOIN monthly_snapshot n
  ON n.dataset_id = t.dataset_id AND n.loan_key = t.loan_key AND n.snapshot_month_end = '2026-10-31'
WHERE t.dataset_id = (SELECT id FROM dataset WHERE name = 'synthetic-portfolio')
  AND t.snapshot_month_end = '2026-09-30' AND t.account_state = 'OPEN' AND t.dpd IS NOT NULL
GROUP BY 1, 2 ORDER BY 1, 2;
```
結果節錄：9 月正常的帳戶，10 月有 9,209 個仍正常、168 個變成 1–29、**57 個下月沒有資料 → UNKNOWN**。
> 面試重點：「為什麼用 LEFT JOIN？」因為用 INNER JOIN 時，下個月缺資料的帳戶會**直接消失**，分母變小、遷移率被高估。LEFT JOIN 讓它們留下來並標成 UNKNOWN，而且**我不把缺資料當成結清**。

### 4.2 Window function `LAG`：和上個月比較
```sql
WITH m AS (
  SELECT snapshot_month_end AS month,
         100.0 * count(*) FILTER (WHERE dpd >= 30) / NULLIF(count(*) FILTER (WHERE dpd IS NOT NULL), 0) AS rate30
  FROM monthly_snapshot
  WHERE dataset_id = (SELECT id FROM dataset WHERE name = 'synthetic-portfolio') AND account_state = 'OPEN'
  GROUP BY snapshot_month_end)
SELECT month, round(rate30, 2) AS rate30_pct,
       round(rate30 - lag(rate30) OVER (ORDER BY month), 2) AS change_pp
FROM m ORDER BY month DESC LIMIT 3;
```
結果：2026-10 **2.48%（−0.01 pp）**、2026-09 2.49%（+0.34 pp）、2026-08 2.15%（+0.35 pp）。和網站「重點摘要」一致。
- `WITH m AS (…)` 是 **CTE**：先算出一張暫時的表 m，再對它查詢，讓複雜查詢分段好讀。
- `lag(rate30) OVER (ORDER BY month)`：取「上一列」的值。window function 不會把列合併掉，這是它和 GROUP BY 的差別。

### 4.3 中位數 `percentile_cont`：DBR proxy
```sql
WITH c AS (SELECT verified_monthly_income AS inc, unsecured_balance AS ub
           FROM customer_monthly_snapshot
           WHERE dataset_id = (SELECT id FROM dataset WHERE name = 'synthetic-portfolio') AND snapshot_month_end = '2026-10-31')
SELECT count(*) AS customers,
       count(*) FILTER (WHERE inc IS NULL OR inc = 0) AS na_income,
       round(percentile_cont(0.5) WITHIN GROUP (ORDER BY ub / inc) FILTER (WHERE inc > 0)::numeric, 2) AS median_dbr
FROM c;
```
結果：9,157 位客戶、314 位收入缺漏或為 0（另計為 N/A）、DBR 中位數 **3.20 倍**月收入。用中位數而不是平均，是因為負債比的分布右偏，少數極端值會把平均數拉高。

## 5. 五個陷阱（面試官最愛追問，一定要會講）

| 陷阱 | 錯誤做法 | 正確做法 | 本專案實例 |
|---|---|---|---|
| **JOIN 後重複計算** | 客戶表 JOIN 貸款表再加總收入 | 在正確的粒度（客戶表）加總 | 錯：648,062,800；對：556,643,900（**多算了 16%**，因為有兩筆貸款的客戶收入被算兩次） |
| **分母錯誤** | 逾期率分母用全部帳戶（含 dpd 缺漏） | 分母只用 dpd 已知的 OPEN 帳戶，缺漏另列 | 10,648 列中 dpd 已知 10,629（`count(*)` vs `count(dpd)`） |
| **NULL 當成 0** | `coalesce(dpd, 0)` | 缺漏另計；比率分母為 0 時用 `NULLIF` 顯示 N/A | 19 筆 dpd 缺漏不被算成正常 |
| **用到未來資料** | 算 9 月指標時用了 10 月才知道的資訊 | 一律 `snapshot_month_end <= as_of` | 測試證實：加入未來資料不會改變歷史結果 |
| **小樣本** | 只看比率不看 n | 同時呈現 n、信賴區間；n<30 抑制 | 2023-Q3 批次比率 11.36% 看似高，但 n 只有 88，95% 信賴區間約 6%–20%，很寬 |

缺月檢查（資料品質）也是同一個 LEFT JOIN 技巧：8 月 OPEN 的房貸有 1,577 筆，其中 **121 筆在 9 月沒有快照**（7.67%，網站「資料品質」頁的橘色格子）。

## 6. 面試常見題目與參考答案

**Q1. 請寫 SQL 算各產品的 30 天以上逾期率。**
答：見 3.5。邊寫邊講三件事：分母只算 dpd 已知的 OPEN 帳戶、用 `NULLIF` 防零分母、件數率與餘額率要分開。

**Q2. `COUNT(*)` 和 `COUNT(欄位)` 差在哪？**
答：`COUNT(*)` 數所有列；`COUNT(dpd)` 不數 dpd 是 NULL 的列。例如 10 月 OPEN 帳戶 10,648 列，`count(dpd)` 是 10,629，差的 19 列就是 dpd 缺漏。

**Q3. `WHERE` 和 `HAVING` 差在哪？**
答：`WHERE` 在分組**前**過濾列；`HAVING` 在分組**後**過濾群組。例如「只顯示樣本數 ≥ 30 的撥款季別」要用 `HAVING count(*) >= 30`：
```sql
SELECT to_char(l.origination_date, 'YYYY-"Q"Q') AS cohort_q, count(*) AS n,
       round(100.0 * avg(CASE WHEN s.dpd >= 30 THEN 1 ELSE 0 END), 2) AS rate30_pct
FROM monthly_snapshot s JOIN loan l ON l.dataset_id = s.dataset_id AND l.loan_key = s.loan_key
WHERE s.dataset_id = (SELECT id FROM dataset WHERE name = 'synthetic-portfolio')
  AND s.snapshot_month_end = '2026-10-31' AND s.account_state = 'OPEN' AND s.dpd IS NOT NULL AND l.product = 'PERSONAL_LOAN'
GROUP BY 1 HAVING count(*) >= 30 ORDER BY rate30_pct DESC LIMIT 5;
```
結果第一名：**2025-Q4，n=473，19.03%**，就是網站上找到的異常批次。小技巧：`avg(CASE WHEN 條件 THEN 1 ELSE 0 END)` 就是比例。

**Q4. INNER JOIN 和 LEFT JOIN 什麼時候用？**
答：見 4.1 的 Roll Rate。需要保留「右邊沒有對應資料」的列時用 LEFT JOIN，否則缺資料的帳戶會消失，造成偏誤。

**Q5. 怎麼找重複資料？**
```sql
SELECT loan_key, snapshot_month_end, count(*) AS n
FROM monthly_snapshot
WHERE dataset_id = (SELECT id FROM dataset WHERE name = 'synthetic-portfolio')
GROUP BY loan_key, snapshot_month_end HAVING count(*) > 1;
```
結果：0 列。因為資料庫有唯一性約束，匯入時重複就會被拒絕，不靠事後清理。

**Q6. 怎麼取每筆貸款的「最新一筆」狀態？**
```sql
WITH r AS (
  SELECT loan_key, snapshot_month_end, account_state,
         row_number() OVER (PARTITION BY loan_key ORDER BY snapshot_month_end DESC) AS rn
  FROM monthly_snapshot WHERE dataset_id = (SELECT id FROM dataset WHERE name = 'synthetic-portfolio'))
SELECT account_state, count(*) AS loans FROM r WHERE rn = 1 GROUP BY account_state ORDER BY loans DESC;
```
結果：OPEN 10,711、CLOSED 747、CHARGED_OFF 172。`ROW_NUMBER() OVER (PARTITION BY … ORDER BY …)`：每筆貸款各自編號，最新的那一列 rn = 1。

**Q7. 什麼是 window function？跟 GROUP BY 差在哪？**
答：GROUP BY 會把多列合併成一列；window function 保留每一列，但可以參考同一組的其他列，例如上個月的值（`LAG`）、排名（`ROW_NUMBER`）、累計。見 4.2。

**Q8. 什麼是 SQL injection？你怎麼防？**
答：把使用者輸入直接拼進 SQL 字串，攻擊者就能塞入 `' OR 1=1 --` 改變查詢意思。我的做法：只允許核准模板、參數用固定清單驗證，並用**綁定參數**傳值（`%(product)s`），值永遠被當成資料而不是 SQL；另外執行帳號只有唯讀權限。測試裡有 3,000 組惡意參數全部被拒絕。

**Q9. 查詢很慢怎麼辦？**
答：先用 `EXPLAIN` 看執行計畫，確認有沒有用到索引（例如 `(dataset_id, loan_key, snapshot_month_end)`）。我在專案裡實際遇過：剛匯入的資料沒有統計資訊，資料庫選錯執行計畫，查詢超過 5 秒；解法是匯入後更新統計（ANALYZE）。

**Q10. Vintage 分析用 SQL 怎麼做？**
答（口述即可）：先算每筆貸款的 MOB（快照月份減撥款月份的月數差），再依「撥款月 × MOB」分組。累計逾期率的分母要排除觀察有缺月的帳戶，未成熟的格子留白。完整版在 `sql/approved/vintage_by_cohort.sql`，用到 CTE、`row_number()`、`generate_series()`。

## 7. 自我練習（答案在 `sql_practice.sql`）
1. 列出資料集最近 3 個月份與筆數。
2. 10 月各產品 OPEN 帳戶數與本金合計。
3. 10 月各產品 30+ 件數率（分母只算 dpd 已知）。
4. 10 月 OPEN 帳戶的 DPD 區間分布。
5. 個人信貸各撥款季別的 30+ 比率，只顯示 n ≥ 30。
6. 9 月 → 10 月的遷移矩陣（含 UNKNOWN）。
7. 用 `LAG` 看某筆貸款逐月 dpd 的變化。
8. 示範 JOIN 重複計算的錯誤與正確寫法。
9. DBR proxy 中位數與收入缺漏人數。
10. 房貸 8 月 OPEN、9 月卻缺快照的筆數。

**進階挑戰**：改寫第 3 題，同時算出 30+ **餘額**比率（提示：`sum(principal_balance) FILTER (WHERE dpd >= 30)`）。

## 8. 被問到不會的題目時
- 先講思路：「我會先確認資料粒度，再決定 JOIN 和分組，最後檢查分母和缺漏。」
- 承認並連結經驗：「這個函數我不常用，但我知道可以用 window function 或 CTE 解；在專案裡我用 LAG 處理過逐月比較。」
- 面試官通常更在意**你會不會檢查數字對不對**，而不是背語法。可以補一句：「我寫完 SQL 會用獨立的方法交叉驗證，像專案裡用 Python 逐格比對。」
