-- template: data_quality | metric_version: m-2026.11-v2 | read-only, aggregate-only
-- M13. Each row: metric, product, month, numerator, denominator (explicit denominators).
WITH loans AS (
    SELECT loan_key, product, origination_date FROM analytics.v_loan WHERE dataset_id = %(dataset_id)s
), snaps AS (
    SELECT s.loan_key, s.snapshot_month_end AS m, s.account_state, s.dpd
    FROM analytics.v_monthly_snapshot s WHERE s.dataset_id = %(dataset_id)s AND s.snapshot_month_end <= %(as_of)s
), nx AS (
    SELECT loan_key, (m + interval '1 day' + interval '1 month' - interval '1 day')::date AS m_next
    FROM snaps WHERE account_state = 'OPEN' AND m < %(as_of)s
), prevnext AS (
    SELECT l.product, nx.m_next AS m, (x.loan_key IS NOT NULL) AS present
    FROM nx JOIN loans l ON l.loan_key = nx.loan_key
    LEFT JOIN snaps x ON x.loan_key = nx.loan_key AND x.m = nx.m_next
)
SELECT 'income_missing_or_zero' AS metric, 'ALL' AS product, NULL::date AS month,
       count(*) FILTER (WHERE monthly_verified_income IS NULL OR monthly_verified_income = 0) AS numerator, count(*) AS denominator
FROM analytics.v_customer WHERE dataset_id = %(dataset_id)s
UNION ALL
SELECT 'dpd_missing_open_rows', l.product, NULL, count(*) FILTER (WHERE s.dpd IS NULL), count(*)
FROM snaps s JOIN loans l ON l.loan_key = s.loan_key WHERE s.account_state = 'OPEN' GROUP BY l.product
UNION ALL
SELECT 'missing_month_after_open', product, m, count(*) FILTER (WHERE NOT present), count(*)
FROM prevnext GROUP BY product, m
ORDER BY 1, 2, 3
