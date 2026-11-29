-- template: portfolio_monthly | metric_version: m-2026.11-v3 | read-only, aggregate-only
-- M01 active exposure (OPEN principal), M02/M03 DPD account/balance rates (denominator: OPEN with dpd known)
SELECT s.snapshot_month_end AS month,
       count(*) FILTER (WHERE s.account_state = 'OPEN')                                        AS open_accounts,
       coalesce(sum(s.principal_balance) FILTER (WHERE s.account_state = 'OPEN'), 0)           AS open_balance,
       count(*) FILTER (WHERE s.account_state = 'OPEN' AND s.dpd IS NOT NULL)                  AS dpd_known_accounts,
       coalesce(sum(s.principal_balance) FILTER (WHERE s.account_state = 'OPEN' AND s.dpd IS NOT NULL), 0) AS dpd_known_balance,
       count(*) FILTER (WHERE s.account_state = 'OPEN' AND s.dpd IS NULL)                      AS dpd_missing_accounts,
       count(*) FILTER (WHERE s.account_state = 'OPEN' AND s.dpd >= 1)                         AS dpd1_accounts,
       count(*) FILTER (WHERE s.account_state = 'OPEN' AND s.dpd >= 30)                        AS dpd30_accounts,
       count(*) FILTER (WHERE s.account_state = 'OPEN' AND s.dpd >= 60)                        AS dpd60_accounts,
       count(*) FILTER (WHERE s.account_state = 'OPEN' AND s.dpd >= 90)                        AS dpd90_accounts,
       coalesce(sum(s.principal_balance) FILTER (WHERE s.account_state = 'OPEN' AND s.dpd >= 30), 0) AS dpd30_balance,
       coalesce(sum(s.principal_balance) FILTER (WHERE s.account_state = 'OPEN' AND s.dpd >= 60), 0) AS dpd60_balance,
       coalesce(sum(s.principal_balance) FILTER (WHERE s.account_state = 'OPEN' AND s.dpd >= 90), 0) AS dpd90_balance,
       count(*) FILTER (WHERE s.account_state = 'CLOSED')                                      AS closed_in_month,
       count(*) FILTER (WHERE s.account_state = 'CHARGED_OFF')                                 AS charged_off_in_month
FROM analytics.v_monthly_snapshot s
JOIN analytics.v_loan l ON l.dataset_id = s.dataset_id AND l.loan_key = s.loan_key
WHERE s.dataset_id = %(dataset_id)s
  AND s.snapshot_month_end <= %(as_of)s
  AND (%(product)s = 'ALL' OR l.product = %(product)s)
GROUP BY s.snapshot_month_end
ORDER BY s.snapshot_month_end
