-- template: first_payment_default | metric_version: m-2026.11-v3 | read-only, aggregate-only
-- M11 First-payment delinquency PROXY (month-end snapshots only, therefore labelled "proxy").
-- window W0..W2 = the 3 month-ends starting with the month of the first due date.
-- event   = any window month with (OPEN and dpd >= 30) or CHARGED_OFF.
-- known   = window observed continuously from W0 through W2 (dpd known), OR a terminal state / a confirmed event
--           reached inside the continuously observed part of the window (an observed event is final).  eligible (denominator) = known.
-- matured = W2 <= as_of (v3: an early event or closure no longer makes an unfinished window "known").  unknown = matured but not known (gaps / missing dpd) — never a non-event.
-- immature = window not finished at as_of (excluded; positives must not be counted before negatives can be).
WITH fd AS (
    SELECT s.loan_key, min(s.first_due_date) AS first_due
    FROM analytics.v_monthly_snapshot s
    WHERE s.dataset_id = %(dataset_id)s AND s.first_due_date IS NOT NULL
      AND s.snapshot_month_end <= %(as_of)s          -- no look-ahead
    GROUP BY s.loan_key
), win AS (
    SELECT l.loan_key, l.product,
           (date_trunc('month', l.origination_date) + interval '1 month - 1 day')::date AS cohort,
           (date_trunc('month', fd.first_due) + interval '1 month - 1 day')::date AS w0,
           (date_trunc('month', fd.first_due) + interval '3 month - 1 day')::date AS w2
    FROM analytics.v_loan l JOIN fd ON fd.loan_key = l.loan_key
    WHERE l.dataset_id = %(dataset_id)s
      AND (%(product)s = 'ALL' OR l.product = %(product)s)
      AND l.origination_date <= %(as_of)s
      AND (date_trunc('month', l.origination_date) + interval '1 month - 1 day')::date
          >= (SELECT first_month_end FROM analytics.v_dataset WHERE id = %(dataset_id)s)
), obs AS (
    SELECT w.loan_key, s.account_state, s.dpd,
           ((extract(year FROM s.snapshot_month_end)::int - extract(year FROM w.w0)::int) * 12
             + extract(month FROM s.snapshot_month_end)::int - extract(month FROM w.w0)::int) AS k
    FROM win w
    JOIN analytics.v_monthly_snapshot s ON s.dataset_id = %(dataset_id)s AND s.loan_key = w.loan_key
    WHERE s.snapshot_month_end BETWEEN w.w0 AND w.w2 AND s.snapshot_month_end <= %(as_of)s
      AND NOT (s.account_state = 'OPEN' AND s.dpd IS NULL)
), ranked AS (
    SELECT o.*, (row_number() OVER (PARTITION BY o.loan_key ORDER BY o.k) - 1)::int AS rn FROM obs o
), per_loan AS (
    SELECT w.loan_key, w.product, w.cohort, w.w2,
           coalesce(max(r.k) FILTER (WHERE r.k = r.rn), -1) AS complete_through,
           min(r.k) FILTER (WHERE r.account_state <> 'OPEN') AS terminal_k,
           min(r.k) FILTER (WHERE (r.account_state = 'OPEN' AND r.dpd >= 30) OR r.account_state = 'CHARGED_OFF') AS event_k
    FROM win w LEFT JOIN ranked r ON r.loan_key = w.loan_key
    GROUP BY w.loan_key, w.product, w.cohort, w.w2
), flags AS (
    SELECT p.*,
           -- only cohorts whose whole window has passed are evaluated: counting early events of an unfinished window
           -- (before its non-events can be known) would bias the rate upward
           (p.w2 <= %(as_of)s AND (p.complete_through >= 2 OR (p.terminal_k IS NOT NULL AND p.terminal_k <= p.complete_through)
                OR (p.event_k IS NOT NULL AND p.event_k <= p.complete_through))) AS known,
           (p.w2 <= %(as_of)s) AS matured
    FROM per_loan p
)
SELECT cohort, product,
       count(*) AS loans,
       count(*) FILTER (WHERE known) AS eligible,
       count(*) FILTER (WHERE known AND event_k IS NOT NULL AND event_k <= complete_through) AS events,
       count(*) FILTER (WHERE matured AND NOT known) AS unknown,
       count(*) FILTER (WHERE NOT matured) AS immature
FROM flags
GROUP BY cohort, product
ORDER BY cohort, product
