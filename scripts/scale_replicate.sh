#!/usr/bin/env bash
# Query-scale test ONLY (test DB): build a 1,000,000-customer dataset by copying the newest 100,000-customer scale
# dataset 10 times with new synthetic keys (SYN-C/SYN-L + 7 digits). Measures whether the approved analytics
# templates still finish within the 5 s statement timeout. The copies are identical in distribution, so this tests
# query cost, not analytical findings. Usage: bash scripts/scale_replicate.sh [factor=10]
set -euo pipefail
F="${1:-10}"
DB=creditlens_test
SOCK=/var/run/creditlens-pg
PSQL="/usr/lib/postgresql/16/bin/psql -h $SOCK -X -q -v ON_ERROR_STOP=1 -d $DB"
su -s /bin/bash postgres -c "$PSQL" <<SQL
\timing on
BEGIN;
CREATE TEMP TABLE src AS SELECT id, workspace_id FROM dataset WHERE name LIKE 'scale-100000%' ORDER BY created_at DESC LIMIT 1;
CREATE TEMP TABLE dst AS SELECT gen_random_uuid() AS id, workspace_id FROM src;
INSERT INTO dataset (id, workspace_id, source_type, name, version, sha256, seed, schema_version, status, as_of_date, first_month_end,
                     imported_by, row_count, row_counts, file_hashes, source_declaration, created_at, notes)
SELECT dst.id, d.workspace_id, d.source_type, 'scale-replica-x$F', d.version, left('replica' || d.sha256, 64), d.seed, d.schema_version,
       d.status, d.as_of_date, d.first_month_end, 'scale-replicate', d.row_count * $F, '{}'::jsonb, '{}'::jsonb, d.source_declaration, now(),
       jsonb_build_array('query-scale test: ' || $F || ' copies of a 100,000-customer synthetic dataset with new keys')
FROM dataset d JOIN src ON d.id = src.id CROSS JOIN dst;
INSERT INTO customer (customer_key, monthly_verified_income, income_as_of_date, unsecured_balance, monthly_debt_payment, created_at, workspace_id, dataset_id)
SELECT 'SYN-C' || lpad((r * 100000 + substring(c.customer_key from 6)::int)::text, 7, '0'), c.monthly_verified_income, c.income_as_of_date,
       c.unsecured_balance, c.monthly_debt_payment, now(), dst.workspace_id, dst.id
FROM customer c JOIN src ON c.dataset_id = src.id CROSS JOIN dst CROSS JOIN generate_series(0, $F - 1) r;
INSERT INTO loan (loan_key, customer_key, product, origination_date, original_amount, annual_rate, rate_type, term_months, collateral_value,
                  collateral_valuation_date, currency, created_at, dataset_id, workspace_id)
SELECT 'SYN-L' || lpad((r * 200000 + substring(l.loan_key from 6)::int)::text, 7, '0'),
       'SYN-C' || lpad((r * 100000 + substring(l.customer_key from 6)::int)::text, 7, '0'), l.product, l.origination_date, l.original_amount,
       l.annual_rate, l.rate_type, l.term_months, l.collateral_value, l.collateral_valuation_date, l.currency, now(), dst.id, dst.workspace_id
FROM loan l JOIN src ON l.dataset_id = src.id CROSS JOIN dst CROSS JOIN generate_series(0, $F - 1) r;
INSERT INTO monthly_snapshot (loan_key, snapshot_month_end, principal_balance, remaining_term_months, current_annual_rate, amount_due, amount_paid,
                              dpd, account_state, first_due_date, payment_due_date, created_at, dataset_id, workspace_id)
SELECT 'SYN-L' || lpad((r * 200000 + substring(s.loan_key from 6)::int)::text, 7, '0'), s.snapshot_month_end, s.principal_balance,
       s.remaining_term_months, s.current_annual_rate, s.amount_due, s.amount_paid, s.dpd, s.account_state, s.first_due_date, s.payment_due_date,
       now(), dst.id, dst.workspace_id
FROM monthly_snapshot s JOIN src ON s.dataset_id = src.id CROSS JOIN dst CROSS JOIN generate_series(0, $F - 1) r;
INSERT INTO customer_monthly_snapshot (customer_key, snapshot_month_end, verified_monthly_income, unsecured_balance, monthly_debt_payment,
                                       card_limit, card_balance, created_at, workspace_id, dataset_id)
SELECT 'SYN-C' || lpad((r * 100000 + substring(s.customer_key from 6)::int)::text, 7, '0'), s.snapshot_month_end, s.verified_monthly_income,
       s.unsecured_balance, s.monthly_debt_payment, s.card_limit, s.card_balance, now(), dst.workspace_id, dst.id
FROM customer_monthly_snapshot s JOIN src ON s.dataset_id = src.id CROSS JOIN dst CROSS JOIN generate_series(0, $F - 1) r;
SELECT 'replica dataset ' || id FROM dst;
COMMIT;
ANALYZE customer; ANALYZE loan; ANALYZE monthly_snapshot; ANALYZE customer_monthly_snapshot;
SQL
