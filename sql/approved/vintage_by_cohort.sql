-- template: vintage_by_cohort | metric_version: m-2026.11-v3 | read-only, aggregate-only
-- M08. MOB = month-end year/month difference, origination month = M0.
-- cumulative ever-30+ (or charged-off) rate: denominator = cohort loans whose status is observed
-- without gaps from M0 through MOB k (or that reached a terminal state or a confirmed 30+ event inside the
-- continuously observed range: ever-30+ is then settled, so later gaps do not remove the loan).
-- Missing months / missing dpd are NOT treated as normal; such loans are counted as cum_unknown.
-- current 30+ rate: OPEN with dpd known at MOB k. Cells after as_of (immature) are not produced.
WITH base AS (
    SELECT l.loan_key,
           (date_trunc('month', l.origination_date) + interval '1 month - 1 day')::date AS cohort,
           ((extract(year FROM s.snapshot_month_end)::int - extract(year FROM l.origination_date)::int) * 12
             + extract(month FROM s.snapshot_month_end)::int - extract(month FROM l.origination_date)::int) AS mob,
           s.account_state, s.dpd
    FROM analytics.v_loan l
    JOIN analytics.v_monthly_snapshot s ON s.dataset_id = l.dataset_id AND s.loan_key = l.loan_key
    WHERE l.dataset_id = %(dataset_id)s
      AND s.snapshot_month_end <= %(as_of)s
      AND (%(product)s = 'ALL' OR l.product = %(product)s)
      AND NOT (s.account_state = 'OPEN' AND s.dpd IS NULL)
), ranked AS (
    SELECT b.*, (row_number() OVER (PARTITION BY b.loan_key ORDER BY b.mob) - 1)::int AS rn FROM base b
), per_loan AS (
    SELECT l.loan_key,
           (date_trunc('month', l.origination_date) + interval '1 month - 1 day')::date AS cohort,
           coalesce(max(r.mob) FILTER (WHERE r.mob = r.rn), -1) AS complete_through,
           min(r.mob) FILTER (WHERE r.account_state <> 'OPEN') AS terminal_mob,
           min(r.mob) FILTER (WHERE r.account_state = 'CLOSED') AS closed_mob,
           min(r.mob) FILTER (WHERE (r.account_state = 'OPEN' AND r.dpd >= 30) OR r.account_state = 'CHARGED_OFF') AS first_event_mob
    FROM analytics.v_loan l
    LEFT JOIN ranked r ON r.loan_key = l.loan_key
    WHERE l.dataset_id = %(dataset_id)s
      AND l.origination_date <= %(as_of)s
      AND (%(product)s = 'ALL' OR l.product = %(product)s)
      AND (date_trunc('month', l.origination_date) + interval '1 month - 1 day')::date
          >= (SELECT first_month_end FROM analytics.v_dataset WHERE id = %(dataset_id)s)
    GROUP BY l.loan_key, l.origination_date
), known AS (
    SELECT p.*, CASE WHEN p.terminal_mob IS NOT NULL AND p.terminal_mob <= p.complete_through THEN 100000
                     -- a confirmed 30+ event is absorbing for "ever 30+": later gaps cannot undo it
                     WHEN p.first_event_mob IS NOT NULL AND p.first_event_mob <= p.complete_through THEN 100000
                     ELSE p.complete_through END AS known_through
    FROM per_loan p
), grid AS (
    SELECT k.cohort, g.mob, k.known_through, k.first_event_mob, k.closed_mob
    FROM known k
    CROSS JOIN LATERAL generate_series(0, ((extract(year FROM %(as_of)s::date)::int - extract(year FROM k.cohort)::int) * 12
                                     + extract(month FROM %(as_of)s::date)::int - extract(month FROM k.cohort)::int)) AS g(mob)
), cum AS (
    SELECT cohort, mob,
           count(*) AS cohort_n,
           count(*) FILTER (WHERE known_through >= mob) AS cum_known,
           count(*) FILTER (WHERE known_through >= mob AND first_event_mob <= mob) AS cum_events,
           count(*) FILTER (WHERE known_through >= mob AND closed_mob <= mob) AS cum_closed,
           count(*) FILTER (WHERE known_through < mob) AS cum_unknown
    FROM grid GROUP BY cohort, mob
), cur AS (
    SELECT cohort, mob,
           count(*) FILTER (WHERE account_state = 'OPEN') AS open_known,
           count(*) FILTER (WHERE account_state = 'OPEN' AND dpd >= 30) AS cur30
    FROM base GROUP BY cohort, mob
)
SELECT c.cohort, c.mob, c.cohort_n, c.cum_known, c.cum_events, c.cum_closed, c.cum_unknown,
       coalesce(u.open_known, 0) AS open_known, coalesce(u.cur30, 0) AS cur30
FROM cum c LEFT JOIN cur u ON u.cohort = c.cohort AND u.mob = c.mob
ORDER BY c.cohort, c.mob
