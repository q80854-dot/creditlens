-- template: ltv_utilization | metric_version: m-2026.11-v2 | read-only, aggregate-only
-- M06 LTV = mortgage principal / collateral valuation (N/A without valuation). M07 utilization = card balance / limit, limit > 0 only (not capped at 100%%).
WITH m AS (
    SELECT s.principal_balance / NULLIF(l.collateral_value, 0) AS ltv, l.collateral_value IS NULL OR l.collateral_value = 0 AS na
    FROM analytics.v_loan l JOIN analytics.v_monthly_snapshot s ON s.dataset_id = l.dataset_id AND s.loan_key = l.loan_key
    WHERE l.dataset_id = %(dataset_id)s AND s.snapshot_month_end = %(as_of)s AND s.account_state = 'OPEN' AND l.product = 'MORTGAGE'
), u AS (
    SELECT card_balance / NULLIF(card_limit, 0) AS util, card_limit IS NULL OR card_limit = 0 AS na
    FROM analytics.v_customer_monthly_snapshot
    WHERE dataset_id = %(dataset_id)s AND snapshot_month_end = %(as_of)s AND (card_limit IS NOT NULL OR card_balance IS NOT NULL)
)
SELECT 'LTV' AS metric, count(*) AS n, count(*) FILTER (WHERE na) AS na_count,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY ltv) AS median, percentile_cont(0.9) WITHIN GROUP (ORDER BY ltv) AS p90,
       count(*) FILTER (WHERE ltv > 0.8) AS over_threshold, 0.8 AS threshold
FROM m
UNION ALL
SELECT 'UTILIZATION', count(*), count(*) FILTER (WHERE na),
       percentile_cont(0.5) WITHIN GROUP (ORDER BY util), percentile_cont(0.9) WITHIN GROUP (ORDER BY util),
       count(*) FILTER (WHERE util > 1.0), 1.0
FROM u
