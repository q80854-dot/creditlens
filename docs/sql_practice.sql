-- CreditLens SQL 練習題（唯讀）。資料為合成資料 seed=42；結果與 docs/SQL_GUIDE.md 一致。
-- 開啟方式：雙擊「SQL練習.bat」，或 docker compose exec -u postgres -e PGOPTIONS="-c default_transaction_read_only=on" db psql -d creditlens
\pset footer off
-- Q1 資料有哪些月份、幾筆
SELECT snapshot_month_end, count(*) AS rows FROM monthly_snapshot WHERE dataset_id = (SELECT id FROM dataset WHERE name = 'synthetic-portfolio') GROUP BY snapshot_month_end ORDER BY snapshot_month_end DESC LIMIT 3;
-- Q2 as_of 各產品 OPEN 帳戶數與本金
SELECT l.product, count(*) AS open_accounts, sum(s.principal_balance) AS open_balance
FROM monthly_snapshot s JOIN loan l ON l.dataset_id = s.dataset_id AND l.loan_key = s.loan_key
WHERE s.dataset_id = (SELECT id FROM dataset WHERE name = 'synthetic-portfolio') AND s.snapshot_month_end = '2026-10-31' AND s.account_state = 'OPEN'
GROUP BY l.product ORDER BY l.product;
-- Q3 30+ DPD 件數比率（分母只算 dpd 已知）
SELECT l.product,
       count(*) FILTER (WHERE s.dpd >= 30) AS dpd30,
       count(*) FILTER (WHERE s.dpd IS NOT NULL) AS known,
       round(100.0 * count(*) FILTER (WHERE s.dpd >= 30) / NULLIF(count(*) FILTER (WHERE s.dpd IS NOT NULL), 0), 2) AS rate30_pct
FROM monthly_snapshot s JOIN loan l ON l.dataset_id = s.dataset_id AND l.loan_key = s.loan_key
WHERE s.dataset_id = (SELECT id FROM dataset WHERE name = 'synthetic-portfolio') AND s.snapshot_month_end = '2026-10-31' AND s.account_state = 'OPEN'
GROUP BY l.product ORDER BY rate30_pct DESC;
-- Q4 CASE WHEN 分桶
SELECT CASE WHEN dpd IS NULL THEN 'UNKNOWN' WHEN dpd = 0 THEN 'CURRENT' WHEN dpd < 30 THEN '1-29'
            WHEN dpd < 60 THEN '30-59' WHEN dpd < 90 THEN '60-89' ELSE '90+' END AS bucket, count(*) AS accounts
FROM monthly_snapshot WHERE dataset_id = (SELECT id FROM dataset WHERE name = 'synthetic-portfolio') AND snapshot_month_end = '2026-10-31' AND account_state = 'OPEN'
GROUP BY 1 ORDER BY 1;
-- Q5 撥款季別 30+ 比率（找異常批次）
SELECT to_char(l.origination_date, 'YYYY-"Q"Q') AS cohort_q, count(*) AS n,
       round(100.0 * avg(CASE WHEN s.dpd >= 30 THEN 1 ELSE 0 END), 2) AS rate30_pct
FROM monthly_snapshot s JOIN loan l ON l.dataset_id = s.dataset_id AND l.loan_key = s.loan_key
WHERE s.dataset_id = (SELECT id FROM dataset WHERE name = 'synthetic-portfolio') AND s.snapshot_month_end = '2026-10-31' AND s.account_state = 'OPEN' AND s.dpd IS NOT NULL AND l.product = 'PERSONAL_LOAN'
GROUP BY 1 HAVING count(*) >= 30 ORDER BY rate30_pct DESC LIMIT 5;
-- Q6 Roll rate：本月 vs 下月 自我 JOIN（LEFT JOIN 保留下月缺資料）
SELECT CASE WHEN t.dpd = 0 THEN 'CURRENT' WHEN t.dpd < 30 THEN '1-29' ELSE '30+' END AS from_state,
       CASE WHEN n.loan_key IS NULL THEN 'UNKNOWN' WHEN n.account_state <> 'OPEN' THEN n.account_state
            WHEN n.dpd = 0 THEN 'CURRENT' WHEN n.dpd < 30 THEN '1-29' ELSE '30+' END AS to_state,
       count(*) AS accounts
FROM monthly_snapshot t
LEFT JOIN monthly_snapshot n ON n.dataset_id = t.dataset_id AND n.loan_key = t.loan_key AND n.snapshot_month_end = '2026-10-31'
WHERE t.dataset_id = (SELECT id FROM dataset WHERE name = 'synthetic-portfolio') AND t.snapshot_month_end = '2026-09-30' AND t.account_state = 'OPEN' AND t.dpd IS NOT NULL
GROUP BY 1, 2 ORDER BY 1, 2;
-- Q7 window function：每筆貸款上個月 dpd（LAG）—只看 5 列
SELECT loan_key, snapshot_month_end, dpd, lag(dpd) OVER (PARTITION BY dataset_id, loan_key ORDER BY snapshot_month_end) AS prev_dpd
FROM monthly_snapshot WHERE dataset_id = (SELECT id FROM dataset WHERE name = 'synthetic-portfolio') AND loan_key = 'SYN-L000003' ORDER BY snapshot_month_end LIMIT 5;
-- Q8 JOIN 重複計算陷阱：客戶收入被貸款筆數放大
SELECT 'wrong: join then sum' AS how, sum(c.monthly_verified_income) AS total_income
FROM customer c JOIN loan l ON l.dataset_id = c.dataset_id AND l.customer_key = c.customer_key
WHERE c.dataset_id = (SELECT id FROM dataset WHERE name = 'synthetic-portfolio')
UNION ALL
SELECT 'right: customer table only', sum(monthly_verified_income) FROM customer WHERE dataset_id = (SELECT id FROM dataset WHERE name = 'synthetic-portfolio');
-- Q9 CTE：DBR proxy 中位數（收入缺漏/0 排除並另計）
WITH c AS (SELECT verified_monthly_income AS inc, unsecured_balance AS ub FROM customer_monthly_snapshot WHERE dataset_id = (SELECT id FROM dataset WHERE name = 'synthetic-portfolio') AND snapshot_month_end = '2026-10-31')
SELECT count(*) AS customers, count(*) FILTER (WHERE inc IS NULL OR inc = 0) AS na_income,
       round(percentile_cont(0.5) WITHIN GROUP (ORDER BY ub / inc) FILTER (WHERE inc > 0)::numeric, 2) AS median_dbr
FROM c;
-- Q10 資料品質：前月 OPEN、本月卻沒有快照（缺月）
SELECT count(*) AS open_last_month, count(*) FILTER (WHERE n.loan_key IS NULL) AS missing_this_month
FROM monthly_snapshot p LEFT JOIN monthly_snapshot n
  ON n.dataset_id = p.dataset_id AND n.loan_key = p.loan_key AND n.snapshot_month_end = '2026-09-30'
JOIN loan l ON l.dataset_id = p.dataset_id AND l.loan_key = p.loan_key
WHERE p.dataset_id = (SELECT id FROM dataset WHERE name = 'synthetic-portfolio') AND p.snapshot_month_end = '2026-08-31' AND p.account_state = 'OPEN' AND l.product = 'MORTGAGE';
