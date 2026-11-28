"""Fresh imports have no planner statistics, which can push analytics past the 5 s timeout.
The runtime role cannot ANALYZE (not owner) — by design. This SECURITY DEFINER function, owned by the
migration role, refreshes statistics for a FIXED list of tables only (no arguments, pinned search_path)."""
from django.db import migrations

SQL = """
CREATE OR REPLACE FUNCTION refresh_planner_stats() RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  ANALYZE public.dataset; ANALYZE public.customer; ANALYZE public.loan;
  ANALYZE public.monthly_snapshot; ANALYZE public.customer_monthly_snapshot;
END $$;
REVOKE ALL ON FUNCTION refresh_planner_stats() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION refresh_planner_stats() TO creditlens_app;
"""


class Migration(migrations.Migration):
    dependencies = [("core", "0001_security_controls")]
    operations = [migrations.RunSQL(SQL, reverse_sql="DROP FUNCTION IF EXISTS refresh_planner_stats()")]
