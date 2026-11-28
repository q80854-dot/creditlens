"""Database-level security controls (spec 3 / 4.2 / 8.6):
- composite FKs: child rows cannot reference another workspace's / dataset version's rows
- FORCE row-level security on every business table, deny when no workspace context
- published data immutable; audit_event append-only (grants + triggers)
- least-privilege grants for creditlens_app (runtime), creditlens_ro (analytics views), creditlens_backup
Roles are created by scripts/dev_db.sh (owner role has no CREATEROLE).
"""
from django.db import migrations

BUSINESS = ["dataset", "customer", "loan", "monthly_snapshot", "customer_monthly_snapshot", "import_job",
            "stg_customer", "stg_loan", "stg_monthly_snapshot", "stg_customer_monthly_snapshot",
            "metric_run", "alert", "report"]
PUBLISHED = ["customer", "loan", "monthly_snapshot", "customer_monthly_snapshot"]
STAGING = ["stg_customer", "stg_loan", "stg_monthly_snapshot", "stg_customer_monthly_snapshot"]

sql = []
sql.append("""
CREATE OR REPLACE FUNCTION app_ws() RETURNS uuid LANGUAGE sql STABLE AS
$$ SELECT NULLIF(current_setting('app.workspace_id', true), '')::uuid $$;

ALTER TABLE dataset ADD CONSTRAINT dataset_id_ws_uniq UNIQUE (id, workspace_id);
ALTER TABLE import_job ADD CONSTRAINT import_job_id_ws_uniq UNIQUE (id, workspace_id);
ALTER TABLE metric_run ADD CONSTRAINT metric_run_id_ws_uniq UNIQUE (id, workspace_id);
""")
for t in PUBLISHED + ["metric_run", "alert", "report"]:
    sql.append(f"ALTER TABLE {t} ADD CONSTRAINT {t}_ds_ws_fk FOREIGN KEY (dataset_id, workspace_id) REFERENCES dataset(id, workspace_id);")
for t in STAGING:
    sql.append(f"ALTER TABLE {t} ADD CONSTRAINT {t}_job_ws_fk FOREIGN KEY (job_id, workspace_id) REFERENCES import_job(id, workspace_id) ON DELETE CASCADE;")
for t in ["alert", "report"]:
    sql.append(f"ALTER TABLE {t} ADD CONSTRAINT {t}_run_ws_fk FOREIGN KEY (metric_run_id, workspace_id) REFERENCES metric_run(id, workspace_id);")
sql.append("""
ALTER TABLE loan ADD CONSTRAINT loan_customer_fk FOREIGN KEY (dataset_id, customer_key) REFERENCES customer(dataset_id, customer_key);
ALTER TABLE monthly_snapshot ADD CONSTRAINT snap_loan_fk FOREIGN KEY (dataset_id, loan_key) REFERENCES loan(dataset_id, loan_key);
ALTER TABLE customer_monthly_snapshot ADD CONSTRAINT csnap_customer_fk FOREIGN KEY (dataset_id, customer_key) REFERENCES customer(dataset_id, customer_key);
ALTER TABLE monthly_snapshot ADD CONSTRAINT snap_month_end_chk
  CHECK (snapshot_month_end = (date_trunc('month', snapshot_month_end) + interval '1 month - 1 day')::date);
ALTER TABLE customer_monthly_snapshot ADD CONSTRAINT csnap_month_end_chk
  CHECK (snapshot_month_end = (date_trunc('month', snapshot_month_end) + interval '1 month - 1 day')::date);
ALTER TABLE monthly_snapshot ADD CONSTRAINT snap_dpd_range_chk CHECK (dpd IS NULL OR dpd <= 3650);
ALTER TABLE loan ADD CONSTRAINT loan_rate_range_chk CHECK (annual_rate IS NULL OR annual_rate <= 1);
ALTER TABLE customer ADD CONSTRAINT customer_key_fmt_chk CHECK (customer_key ~ '^SYN-C[0-9]{6,7}$');
ALTER TABLE loan ADD CONSTRAINT loan_key_fmt_chk CHECK (loan_key ~ '^SYN-L[0-9]{6,7}$');

CREATE OR REPLACE FUNCTION forbid_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_TABLE_NAME <> 'audit_event' AND current_user = 'creditlens_owner'
     AND current_setting('app.maintenance', true) = 'retention_purge' THEN
    RETURN OLD;  -- documented retention purge, owner role only (scripts/retention.py)
  END IF;
  RAISE EXCEPTION 'immutable table %: % not allowed', TG_TABLE_NAME, TG_OP USING ERRCODE = '42501';
END $$;
""")
for t in PUBLISHED:
    sql.append(f"CREATE TRIGGER {t}_immutable BEFORE UPDATE OR DELETE ON {t} FOR EACH ROW EXECUTE FUNCTION forbid_mutation();")
sql.append("""
CREATE TRIGGER audit_event_append_only BEFORE UPDATE OR DELETE ON audit_event FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
CREATE TRIGGER audit_event_no_truncate BEFORE TRUNCATE ON audit_event FOR EACH STATEMENT EXECUTE FUNCTION forbid_mutation();
CREATE TRIGGER security_evidence_append_only BEFORE UPDATE OR DELETE ON security_evidence FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
""")
for t in BUSINESS:
    sql.append(f"""
ALTER TABLE {t} ENABLE ROW LEVEL SECURITY;
ALTER TABLE {t} FORCE ROW LEVEL SECURITY;
CREATE POLICY {t}_ws_isolation ON {t} FOR ALL USING (workspace_id = app_ws()) WITH CHECK (workspace_id = app_ws());""")

# ---------------------------------------------------------------- grants
sql.append("""
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM creditlens_app, creditlens_ro, creditlens_backup;
GRANT USAGE ON SCHEMA public TO creditlens_app, creditlens_backup;
GRANT SELECT ON django_migrations, django_content_type, auth_permission TO creditlens_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON django_session, account_user, account_totp, account_recovery_code,
      rate_bucket, workspace, membership, security_alert TO creditlens_app;
GRANT SELECT, INSERT ON audit_event, security_evidence TO creditlens_app;
GRANT SELECT, INSERT ON customer, loan, monthly_snapshot, customer_monthly_snapshot, metric_run TO creditlens_app;
GRANT SELECT, INSERT ON dataset TO creditlens_app;
GRANT UPDATE (status) ON dataset TO creditlens_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON import_job, stg_customer, stg_loan, stg_monthly_snapshot,
      stg_customer_monthly_snapshot TO creditlens_app;
GRANT SELECT, INSERT ON alert, report TO creditlens_app;
GRANT UPDATE (status, reviewer_id, reviewed_at, review_reason) ON alert TO creditlens_app;
GRANT UPDATE (status, approved_by, approved_at, download_count) ON report TO creditlens_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO creditlens_app;
GRANT EXECUTE ON FUNCTION app_ws() TO creditlens_app, creditlens_ro;

GRANT SELECT ON ALL TABLES IN SCHEMA public TO creditlens_backup;
GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO creditlens_backup;

-- analytics schema: definer-rights views (owner is subject to FORCE RLS, so workspace isolation applies)
CREATE SCHEMA analytics;
REVOKE ALL ON SCHEMA analytics FROM PUBLIC;
CREATE VIEW analytics.v_dataset AS SELECT id, workspace_id, as_of_date, first_month_end, status FROM dataset;
CREATE VIEW analytics.v_customer AS SELECT workspace_id, dataset_id, customer_key, monthly_verified_income,
  unsecured_balance, monthly_debt_payment FROM customer;
CREATE VIEW analytics.v_loan AS SELECT workspace_id, dataset_id, loan_key, customer_key, product, origination_date,
  original_amount, annual_rate, rate_type, term_months, collateral_value, collateral_valuation_date FROM loan;
CREATE VIEW analytics.v_monthly_snapshot AS SELECT workspace_id, dataset_id, loan_key, snapshot_month_end,
  principal_balance, remaining_term_months, current_annual_rate, amount_due, amount_paid, dpd, account_state,
  first_due_date FROM monthly_snapshot;
CREATE VIEW analytics.v_customer_monthly_snapshot AS SELECT workspace_id, dataset_id, customer_key, snapshot_month_end,
  verified_monthly_income, unsecured_balance, monthly_debt_payment, card_limit, card_balance FROM customer_monthly_snapshot;
GRANT USAGE ON SCHEMA analytics TO creditlens_ro, creditlens_backup;
GRANT SELECT ON ALL TABLES IN SCHEMA analytics TO creditlens_ro, creditlens_backup;
""")


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0001_initial"), ("audit", "0001_initial"), ("datasets", "0001_initial"),
        ("analytics", "0001_initial"), ("alerts", "0001_initial"), ("reports", "0001_initial"),
        ("security", "0001_initial"), ("sessions", "0001_initial"), ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]
    operations = [migrations.RunSQL("\n".join(sql), reverse_sql=migrations.RunSQL.noop)]
