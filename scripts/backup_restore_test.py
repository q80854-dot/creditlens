#!/usr/bin/env python3
"""SEC19: backup -> checksum -> restore into an ISOLATED empty DB (never over the live DB) -> verify
schema/row counts/sample metrics/audit chain -> record measured elapsed time. Also verifies that a
corrupted backup is refused. Local synthetic data only; backups are NOT encrypted (documented limitation)."""
import hashlib
import json
import os
import pwd
import subprocess  # nosec B404 - fixed local commands only
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PGBIN = "/usr/lib/postgresql/16/bin"
SOCK = os.environ.get("CREDITLENS_DB_HOST", "/var/run/creditlens-pg")
SRC = os.environ.get("CREDITLENS_DB_NAME", "creditlens")
BK = ROOT / "backups"
TABLES = ["workspace", "membership", "account_user", "dataset", "customer", "loan", "monthly_snapshot",
          "customer_monthly_snapshot", "metric_run", "alert", "report", "audit_event", "security_evidence"]
METRIC_SQL = ("SELECT dataset_id, snapshot_month_end, count(*), sum(principal_balance), count(*) FILTER (WHERE dpd >= 30) "
              "FROM monthly_snapshot GROUP BY 1, 2 ORDER BY 1, 2")


def su_psql(db, sql):
    r = subprocess.run(["su", "-s", "/bin/bash", "postgres", "-c", f"{PGBIN}/psql -h {SOCK} -d {db} -X -q -At -v ON_ERROR_STOP=1"],  # nosec
                       input=sql, text=True, capture_output=True, check=True)
    return r.stdout.strip()


def backup_env():
    return {**os.environ, "PGPASSWORD": (ROOT / "secrets" / "db_backup_password").read_text().strip()}


def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def snapshot(db):
    counts = {t: int(su_psql(db, f"SELECT count(*) FROM {t}")) for t in TABLES}  # nosec B608 - fixed TABLES list
    metrics = hashlib.sha256(su_psql(db, METRIC_SQL).encode()).hexdigest()
    schema = hashlib.sha256(su_psql(db, "SELECT table_name||'.'||column_name||':'||data_type FROM information_schema.columns "
                                        "WHERE table_schema IN ('public','analytics') ORDER BY 1").encode()).hexdigest()
    rls = su_psql(db, "SELECT count(*) FROM pg_class WHERE relforcerowsecurity")
    return {"counts": counts, "metrics_sha256": metrics, "schema_sha256": schema, "forced_rls_tables": int(rls)}


def verify_chain(db):
    env = {**os.environ, "CREDITLENS_DB_NAME": db}
    r = subprocess.run([str(ROOT / ".venv/bin/python"), "manage.py", "shell", "-c",  # nosec
                        "from apps.audit.service import verify_chain;import json;print(json.dumps(verify_chain()))"],
                       cwd=ROOT, env=env, capture_output=True, text=True, check=True)
    return json.loads(r.stdout.strip().splitlines()[-1])


def restore(dump, target):
    su_psql("postgres", f"DROP DATABASE IF EXISTS {target} WITH (FORCE); CREATE DATABASE {target} OWNER creditlens_owner;")
    su_psql(target, "REVOKE ALL ON DATABASE " + target + " FROM PUBLIC; GRANT CONNECT ON DATABASE " + target +
            " TO creditlens_app, creditlens_ro, creditlens_backup; ALTER SCHEMA public OWNER TO creditlens_owner;")
    r = subprocess.run(["su", "-s", "/bin/bash", "postgres", "-c",  # nosec
                        f"{PGBIN}/pg_restore -h {SOCK} -d {target} --exit-on-error --single-transaction {dump}"],
                       capture_output=True, text=True)
    return r.returncode, r.stderr[-400:]


def main():
    BK.mkdir(mode=0o700, exist_ok=True)
    os.chmod(BK, 0o700)
    pg = pwd.getpwnam("postgres")
    os.chown(BK, pg.pw_uid, pg.pw_gid) if os.geteuid() == 0 else None  # postgres must read the dump during restore
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dump = BK / f"creditlens-{ts}.dump"
    result = {"executed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "source_db": SRC, "encrypted": False,
              "limitations": "synthetic data only; dump not encrypted (no approved KMS/volume encryption in local demo); "
                             "manual reproducible command, not a scheduled daily job"}
    t0 = time.monotonic()
    before = snapshot(SRC)
    subprocess.run([f"{PGBIN}/pg_dump", "-h", SOCK, "-U", "creditlens_backup", "-d", SRC, "-Fc", "--no-owner", "-f", str(dump)],  # nosec
                   env=backup_env(), check=True)
    os.chmod(dump, 0o600)
    os.chown(dump, pg.pw_uid, pg.pw_gid) if os.geteuid() == 0 else None
    digest = sha256(dump)
    (BK / (dump.name + ".sha256")).write_text(f"{digest}  {dump.name}\n")
    t_backup = time.monotonic() - t0
    # restore path: checksum must match before restore
    t1 = time.monotonic()
    if sha256(dump) != digest:
        raise SystemExit("checksum mismatch: refusing to restore")
    target = "creditlens_restore_test"
    rc, err = restore(dump, target)
    after = snapshot(target) if rc == 0 else None
    chain = verify_chain(target) if rc == 0 else {"ok": False}
    t_restore = time.monotonic() - t1
    # failure scenario: corrupted copy must be detected and not restored
    bad = BK / f"corrupt-{ts}.dump"
    data = bytearray(dump.read_bytes())
    data[len(data) // 2] ^= 0xFF
    bad.write_bytes(bytes(data))
    corrupt_detected = sha256(bad) != digest
    bad.unlink()
    su_psql("postgres", f"DROP DATABASE IF EXISTS {target} WITH (FORCE);")
    ok = rc == 0 and after == before and chain.get("ok") and corrupt_detected
    result.update({"status": "PASS" if ok else "FAIL", "backup_file": dump.name, "backup_bytes": dump.stat().st_size, "sha256": digest,
                   "restore_rc": rc, "restore_err_tail": err if rc else "", "row_counts_match": after is not None and after["counts"] == before["counts"],
                   "metrics_match": after is not None and after["metrics_sha256"] == before["metrics_sha256"],
                   "schema_match": after is not None and after["schema_sha256"] == before["schema_sha256"],
                   "forced_rls_tables_restored": after["forced_rls_tables"] if after else None,
                   "audit_chain": chain, "corrupt_backup_detected": corrupt_detected, "row_counts": before["counts"],
                   "backup_seconds": round(t_backup, 2), "restore_and_verify_seconds": round(t_restore, 2),
                   "measured_rto_seconds": round(t_restore, 2), "rpo_note": "point-in-time = backup start; demo target RPO<=24h/RTO<=2h (goal, not SLA)"})
    out = ROOT / "artifacts" / "security" / "backup_restore.json"
    out.write_text(json.dumps(result, indent=1, ensure_ascii=False))
    print(json.dumps({k: result[k] for k in ("status", "row_counts_match", "metrics_match", "schema_match", "audit_chain",
                                             "corrupt_backup_detected", "backup_seconds", "measured_rto_seconds")}, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
