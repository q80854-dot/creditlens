-- template: roll_rate | metric_version: m-2026.11-v1 | read-only, aggregate-only
-- M09/M10. Same-account transition t -> t+1. Source = OPEN at t. Missing t+1 row or missing dpd => UNKNOWN
-- (never assumed closed). Terminal states are destinations.
WITH t AS (
    SELECT s.loan_key, s.dpd
    FROM analytics.v_monthly_snapshot s
    JOIN analytics.v_loan l ON l.dataset_id = s.dataset_id AND l.loan_key = s.loan_key
    WHERE s.dataset_id = %(dataset_id)s AND s.snapshot_month_end = %(obs_month)s AND s.account_state = 'OPEN'
      AND (%(product)s = 'ALL' OR l.product = %(product)s)
), n AS (
    SELECT s.loan_key, s.dpd, s.account_state
    FROM analytics.v_monthly_snapshot s
    WHERE s.dataset_id = %(dataset_id)s AND s.snapshot_month_end = %(next_month)s
)
SELECT CASE WHEN t.dpd IS NULL THEN 'UNKNOWN' WHEN t.dpd = 0 THEN 'CURRENT' WHEN t.dpd < 30 THEN '1-29'
            WHEN t.dpd < 60 THEN '30-59' WHEN t.dpd < 90 THEN '60-89' ELSE '90+' END AS from_state,
       CASE WHEN n.loan_key IS NULL THEN 'UNKNOWN'
            WHEN n.account_state <> 'OPEN' THEN n.account_state
            WHEN n.dpd IS NULL THEN 'UNKNOWN' WHEN n.dpd = 0 THEN 'CURRENT' WHEN n.dpd < 30 THEN '1-29'
            WHEN n.dpd < 60 THEN '30-59' WHEN n.dpd < 90 THEN '60-89' ELSE '90+' END AS to_state,
       count(*) AS accounts
FROM t LEFT JOIN n ON n.loan_key = t.loan_key
GROUP BY 1, 2
ORDER BY 1, 2
