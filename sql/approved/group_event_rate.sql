-- template: group_event_rate | metric_version: m-2026.11-v2 | read-only, aggregate-only
-- M12. Unit = OPEN account at as_of with known dpd. Event = dpd >= 30 at as_of.
-- {group_expr} is chosen from a fixed server-side allowlist (never user text).
WITH acct AS (
    SELECT l.loan_key, l.product, l.origination_date, l.customer_key, s.dpd,
           ((extract(year FROM s.snapshot_month_end)::int - extract(year FROM l.origination_date)::int) * 12
             + extract(month FROM s.snapshot_month_end)::int - extract(month FROM l.origination_date)::int) AS mob
    FROM analytics.v_monthly_snapshot s
    JOIN analytics.v_loan l ON l.dataset_id = s.dataset_id AND l.loan_key = s.loan_key
    WHERE s.dataset_id = %(dataset_id)s AND s.snapshot_month_end = %(as_of)s
      AND s.account_state = 'OPEN' AND s.dpd IS NOT NULL
), cust AS (
    SELECT customer_key, verified_monthly_income AS inc, monthly_debt_payment AS pay
    FROM analytics.v_customer_monthly_snapshot
    WHERE dataset_id = %(dataset_id)s AND snapshot_month_end = %(as_of)s
), hist AS (
    SELECT s.loan_key, max(s.dpd) AS max_prior_dpd, count(s.dpd) AS known_months
    FROM analytics.v_monthly_snapshot s
    WHERE s.dataset_id = %(dataset_id)s AND s.snapshot_month_end < %(as_of)s
      AND s.snapshot_month_end >= (%(as_of)s::date - interval '6 months')
    GROUP BY s.loan_key
)
SELECT {group_expr} AS group_key, a.product,
       count(*) AS n,
       count(*) FILTER (WHERE a.dpd >= 30) AS events
FROM acct a
LEFT JOIN cust c ON c.customer_key = a.customer_key
LEFT JOIN hist h ON h.loan_key = a.loan_key
GROUP BY 1, 2
ORDER BY 1, 2
