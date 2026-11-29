-- template: dbr_stress | metric_version: m-2026.11-v3 | read-only, aggregate-only
-- M04 DBR proxy = unsecured_balance / verified monthly income (multiples of monthly income; NOT a DBR22 compliance test)
-- M05 debt-service ratio = monthly debt payment / verified monthly income
-- F06 stress: income * (1 - income_shock); FLOATING loans only, with rate + remaining term + balance:
--     payment delta = A(P, r + shock, n) - A(P, r, n), A = P*i/(1-(1+i)^-n), i = r/12; i = 0 => P/n.
-- Customers with missing/zero income are N/A (counted), never 0 or infinity.
WITH c AS (
    SELECT customer_key, verified_monthly_income AS inc, unsecured_balance AS ub, monthly_debt_payment AS pay
    FROM analytics.v_customer_monthly_snapshot
    WHERE dataset_id = %(dataset_id)s AND snapshot_month_end = %(as_of)s
), fl AS (
    SELECT l.customer_key, s.principal_balance AS p, s.current_annual_rate AS r, s.remaining_term_months AS n
    FROM analytics.v_loan l
    JOIN analytics.v_monthly_snapshot s ON s.dataset_id = l.dataset_id AND s.loan_key = l.loan_key
    WHERE l.dataset_id = %(dataset_id)s AND s.snapshot_month_end = %(as_of)s AND s.account_state = 'OPEN'
      AND l.rate_type = 'FLOATING'
), shock AS (
    SELECT customer_key,
           sum(CASE WHEN r IS NULL OR n IS NULL OR n = 0 OR p <= 0 THEN 0
                    ELSE (CASE WHEN (r + %(rate_shock)s) = 0 THEN p / n
                               ELSE p * ((r + %(rate_shock)s) / 12) / (1 - power(1 + (r + %(rate_shock)s) / 12, -n)) END)
                       - (CASE WHEN r = 0 THEN p / n ELSE p * (r / 12) / (1 - power(1 + r / 12, -n)) END) END) AS delta,
           count(*) FILTER (WHERE r IS NULL OR n IS NULL OR n = 0) AS missing_params,
           count(*) FILTER (WHERE NOT (r IS NULL OR n IS NULL OR n = 0) AND p > 0) AS simulated
    FROM fl GROUP BY customer_key
), x AS (
    SELECT c.customer_key,
           CASE WHEN c.inc IS NULL OR c.inc = 0 THEN 'N/A' WHEN c.inc < 30000 THEN '1:<30k' WHEN c.inc < 50000 THEN '2:30-50k'
                WHEN c.inc < 80000 THEN '3:50-80k' ELSE '4:80k+' END AS band,
           CASE WHEN c.inc > 0 THEN c.ub / c.inc END AS dbr,
           CASE WHEN c.inc > 0 THEN c.pay / c.inc END AS dsr,
           CASE WHEN c.inc > 0 THEN c.ub / (c.inc * (1 - %(income_shock)s)) END AS dbr_s,
           CASE WHEN c.inc > 0 THEN (c.pay + coalesce(CASE WHEN %(rate_shock)s > 0 THEN sh.delta END, 0)) / (c.inc * (1 - %(income_shock)s)) END AS dsr_s,
           coalesce(sh.missing_params, 0) AS missing_params, coalesce(sh.simulated, 0) AS simulated,
           c.ub IS NULL OR c.pay IS NULL AS debt_missing
    FROM c LEFT JOIN shock sh ON sh.customer_key = c.customer_key
)
SELECT coalesce(band, 'ALL') AS band,
       count(*) AS n,
       count(*) FILTER (WHERE dbr IS NULL) AS na_income,
       count(*) FILTER (WHERE debt_missing) AS na_debt,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY dbr) AS dbr_median,
       percentile_cont(0.9) WITHIN GROUP (ORDER BY dbr) AS dbr_p90,
       count(*) FILTER (WHERE dbr > %(dbr_threshold)s) AS dbr_over,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY dsr) AS dsr_median,
       percentile_cont(0.9) WITHIN GROUP (ORDER BY dsr) AS dsr_p90,
       count(*) FILTER (WHERE dsr > %(dsr_threshold)s) AS dsr_over,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY dbr_s) AS dbr_s_median,
       percentile_cont(0.9) WITHIN GROUP (ORDER BY dbr_s) AS dbr_s_p90,
       count(*) FILTER (WHERE dbr_s > %(dbr_threshold)s) AS dbr_s_over,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY dsr_s) AS dsr_s_median,
       percentile_cont(0.9) WITHIN GROUP (ORDER BY dsr_s) AS dsr_s_p90,
       count(*) FILTER (WHERE dsr_s > %(dsr_threshold)s) AS dsr_s_over,
       sum(simulated) AS floating_loans_simulated,
       sum(missing_params) AS floating_loans_missing_params
FROM x
GROUP BY GROUPING SETS ((band), ())
ORDER BY 1
