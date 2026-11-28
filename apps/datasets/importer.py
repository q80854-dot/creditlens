"""Import pipeline: per-file validation -> staging (COPY) -> cross-file validation -> atomic publish.

Never echoes raw values; errors are (row, column, code). Never stores the original file or its
name. Any error rejects the whole file; publish is all-or-nothing in one transaction.
"""
import codecs
import csv
import hashlib
import io
import time
import unicodedata
from datetime import date

from django.conf import settings
from django.db import connection, transaction
from django.db.models import Max
from django.utils import timezone

from apps.audit import service as audit

from .models import Dataset, ImportJob
from .schemas import KINDS, PII_PATTERNS, SCHEMA_VERSION, SCHEMAS, FieldError, header

MAX_ERRORS = 50
_BAD_MAGIC = [b"PK\x03\x04", b"\xd0\xcf\x11\xe0", b"%PDF", b"\x1f\x8b", b"MZ", b"\x7fELF", b"Rar!", b"7z\xbc\xaf"]
_HTML_SNIFF = (b"<html", b"<!doc", b"<?xml", b"<script", b"<svg")


class ImportRejected(Exception):
    def __init__(self, code, errors=None, status=400):
        super().__init__(code)
        self.code = code
        self.errors = errors or []
        self.status = status


def safe_filename_ok(name: str) -> bool:
    if not name or len(name) > 128:
        return False
    if any(unicodedata.category(ch).startswith("C") for ch in name):
        return False  # control / format chars (incl. RTL override)
    if "/" in name or "\\" in name or name.startswith(".") or ".." in name:
        return False
    return name.lower().endswith(".csv") and name.count(".") == 1


def _sniff(head: bytes):
    if any(head.startswith(m) for m in _BAD_MAGIC):
        raise ImportRejected("FILE_TYPE_NOT_ALLOWED")
    low = head.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if any(low.startswith(m) for m in _HTML_SNIFF):
        raise ImportRejected("FILE_TYPE_NOT_ALLOWED")
    if b"\x00" in head:
        raise ImportRejected("BINARY_CONTENT")


def _has_control(v: str) -> bool:
    return any((ord(ch) < 32) or ch in "\x7f  " or unicodedata.category(ch) == "Cf" for ch in v)


def parse_file(kind: str, fileobj, size: int):
    """Returns (rows, sha256, row_count). Raises ImportRejected with safe errors."""
    if kind not in SCHEMAS:
        raise ImportRejected("UNKNOWN_SCHEMA")
    if size > settings.IMPORT_MAX_FILE_BYTES:
        raise ImportRejected("FILE_TOO_LARGE", status=413)
    if size == 0:
        raise ImportRejected("EMPTY_FILE")
    schema = SCHEMAS[kind]
    cols = schema["cols"]
    started = time.monotonic()
    h = hashlib.sha256()
    head = fileobj.read(4096)
    _sniff(head)
    fileobj.seek(0)

    def chunks():
        while True:
            b = fileobj.read(1 << 16)
            if not b:
                return
            h.update(b)
            yield b

    decoder = codecs.getincrementaldecoder("utf-8-sig")(errors="strict")

    def lines():
        buf = ""
        try:
            for b in chunks():
                buf += decoder.decode(b)
                *complete, buf = buf.split("\n")
                for ln in complete:
                    yield ln + "\n"
            buf += decoder.decode(b"", final=True)
        except UnicodeDecodeError:
            raise ImportRejected("INVALID_ENCODING_UTF8") from None
        if buf:
            yield buf

    reader = csv.reader(lines(), strict=True)
    errors = []
    rows = []
    seen = set()
    try:
        hdr = next(reader)
    except StopIteration:
        raise ImportRejected("EMPTY_FILE") from None
    except csv.Error:
        raise ImportRejected("MALFORMED_CSV") from None
    if hdr != header(kind):
        unknown = sorted(set(hdr) - set(header(kind)))
        raise ImportRejected("UNKNOWN_COLUMN" if unknown else "HEADER_MISMATCH",
                             [{"row": 1, "column": "header", "code": "UNKNOWN_COLUMN" if unknown else "HEADER_MISMATCH"}])
    ncol = len(cols)
    rownum = 1
    total_errors = 0
    try:
        for raw in reader:
            rownum += 1
            if rownum - 1 > settings.IMPORT_MAX_ROWS:
                raise ImportRejected("TOO_MANY_ROWS", status=413)
            if rownum % 2000 == 0 and time.monotonic() - started > settings.IMPORT_PARSE_TIMEOUT_SECONDS:
                raise ImportRejected("PARSE_TIMEOUT", status=400)
            if len(raw) != ncol:
                total_errors += 1
                if len(errors) < MAX_ERRORS:
                    errors.append({"row": rownum, "column": "*", "code": "COLUMN_COUNT"})
                continue
            out = []
            bad = False
            for col, v in zip(cols, raw, strict=True):
                code = None
                if len(v) > settings.IMPORT_MAX_FIELD_CHARS:
                    code = "FIELD_TOO_LONG"
                elif _has_control(v):
                    code = "CONTROL_CHARACTER"
                elif v != v.strip():
                    code = "LEADING_OR_TRAILING_SPACE"
                elif any(p.search(v) for p in PII_PATTERNS):
                    raise ImportRejected("PII_SUSPECTED", [{"row": rownum, "column": col.name, "code": "PII_SUSPECTED"}])
                elif v == "":
                    if col.required:
                        code = "REQUIRED"
                    else:
                        out.append(None)
                        continue
                if code is None:
                    try:
                        out.append(col.parse(v))
                        continue
                    except FieldError as e:
                        code = e.code
                bad = True
                total_errors += 1
                if len(errors) < MAX_ERRORS:
                    errors.append({"row": rownum, "column": col.name, "code": code})
            if bad:
                continue
            key = tuple(out[[c.name for c in cols].index(k)] for k in schema["unique"])
            if key in seen:
                total_errors += 1
                if len(errors) < MAX_ERRORS:
                    errors.append({"row": rownum, "column": ",".join(schema["unique"]), "code": "DUPLICATE_KEY"})
                continue
            seen.add(key)
            rows.append(out)
    except csv.Error:
        raise ImportRejected("MALFORMED_CSV", errors) from None
    if total_errors:
        raise ImportRejected("VALIDATION_FAILED", errors + ([{"row": None, "column": "*", "code": f"TOTAL_ERRORS_{total_errors}"}]
                                                           if total_errors > len(errors) else []))
    if not rows:
        raise ImportRejected("NO_DATA_ROWS")
    return rows, h.hexdigest(), len(rows)


def _copy_rows(table, colnames, rows, workspace_id, job_id, batch=1000):
    """Batched parameterised INSERT (COPY FROM is refused by PostgreSQL on RLS tables)."""
    cols = ["workspace_id", "job_id", "created_at", *colnames]
    now = timezone.now()
    ph_row = "(" + ",".join(["%s"] * len(cols)) + ")"
    with connection.cursor() as cur:
        for i in range(0, len(rows), batch):
            chunk = rows[i:i + batch]
            params = []
            for r in chunk:
                params.extend((workspace_id, job_id, now, *r))
            cur.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES " + ",".join([ph_row] * len(chunk)),  # nosec B608
                        params)


def stage_file(job: ImportJob, kind: str, fileobj, size: int):
    """Must be called inside workspace_context(job.workspace_id)."""
    if job.status != "STAGING":
        raise ImportRejected("JOB_NOT_STAGING", status=409)
    if sum(v for k, v in job.file_bytes.items() if k != kind) + size > settings.IMPORT_MAX_BATCH_BYTES:
        raise ImportRejected("BATCH_TOO_LARGE", status=413)
    rows, sha, n = parse_file(kind, fileobj, size)
    schema = SCHEMAS[kind]
    model_table = schema["table"]
    with transaction.atomic():
        with connection.cursor() as cur:
            cur.execute(f"DELETE FROM {model_table} WHERE job_id = %s", [job.id])  # nosec B608 - fixed table
        _copy_rows(model_table, header(kind), rows, job.workspace_id, job.id)
        job.file_hashes[kind] = sha
        job.file_rows[kind] = n
        job.file_bytes[kind] = size
        job.received_rows = sum(job.file_rows.values())
        job.save(update_fields=["file_hashes", "file_rows", "file_bytes", "received_rows"])
    return n, sha


CROSS_CHECKS = [
    ("LOAN_CUSTOMER_FK_MISSING", """SELECT count(*) FROM stg_loan l WHERE l.job_id=%(j)s
        AND NOT EXISTS (SELECT 1 FROM stg_customer c WHERE c.job_id=%(j)s AND c.customer_key=l.customer_key)"""),
    ("SNAPSHOT_LOAN_FK_MISSING", """SELECT count(*) FROM stg_monthly_snapshot s WHERE s.job_id=%(j)s
        AND NOT EXISTS (SELECT 1 FROM stg_loan l WHERE l.job_id=%(j)s AND l.loan_key=s.loan_key)"""),
    ("CUSTOMER_SNAPSHOT_FK_MISSING", """SELECT count(*) FROM stg_customer_monthly_snapshot s WHERE s.job_id=%(j)s
        AND NOT EXISTS (SELECT 1 FROM stg_customer c WHERE c.job_id=%(j)s AND c.customer_key=s.customer_key)"""),
    ("SNAPSHOT_BEFORE_ORIGINATION", """SELECT count(*) FROM stg_monthly_snapshot s JOIN stg_loan l
        ON l.job_id=s.job_id AND l.loan_key=s.loan_key WHERE s.job_id=%(j)s
        AND s.snapshot_month_end < (date_trunc('month', l.origination_date) + interval '1 month - 1 day')::date"""),
    ("TERMINAL_STATE_REOPENED", """SELECT count(*) FROM (SELECT account_state, bool_or(account_state <> 'OPEN')
        OVER (PARTITION BY loan_key ORDER BY snapshot_month_end ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS prev_terminal
        FROM stg_monthly_snapshot WHERE job_id=%(j)s) x WHERE prev_terminal AND account_state = 'OPEN'"""),
    ("TERMINAL_STATE_CHANGED", """SELECT count(*) FROM (SELECT account_state, lag(account_state) OVER (PARTITION BY loan_key
        ORDER BY snapshot_month_end) AS prev FROM stg_monthly_snapshot WHERE job_id=%(j)s) x
        WHERE prev IN ('CLOSED','CHARGED_OFF') AND account_state <> prev"""),
    ("COLLATERAL_DATE_MISSING", """SELECT count(*) FROM stg_loan WHERE job_id=%(j)s AND collateral_value IS NOT NULL
        AND collateral_valuation_date IS NULL"""),
    ("CUSTOMER_SNAPSHOT_OUTSIDE_RANGE", """SELECT count(*) FROM stg_customer_monthly_snapshot c WHERE c.job_id=%(j)s
        AND (c.snapshot_month_end > (SELECT max(snapshot_month_end) FROM stg_monthly_snapshot WHERE job_id=%(j)s)
          OR c.snapshot_month_end < (SELECT min(snapshot_month_end) FROM stg_monthly_snapshot WHERE job_id=%(j)s))"""),
    ("ORIGINATION_AFTER_AS_OF", """SELECT count(*) FROM stg_loan WHERE job_id=%(j)s
        AND origination_date > (SELECT max(snapshot_month_end) FROM stg_monthly_snapshot WHERE job_id=%(j)s)"""),
]

PUBLISH = {
    "customer": ("stg_customer", "customer_key, monthly_verified_income, income_as_of_date, unsecured_balance, monthly_debt_payment"),
    "loan": ("stg_loan", "loan_key, customer_key, product, origination_date, original_amount, annual_rate, rate_type, "
                         "term_months, collateral_value, collateral_valuation_date, currency"),
    "monthly_snapshot": ("stg_monthly_snapshot", "loan_key, snapshot_month_end, principal_balance, remaining_term_months, "
                         "current_annual_rate, amount_due, amount_paid, dpd, account_state, first_due_date, payment_due_date"),
    "customer_monthly_snapshot": ("stg_customer_monthly_snapshot", "customer_key, snapshot_month_end, verified_monthly_income, "
                                  "unsecured_balance, monthly_debt_payment, card_limit, card_balance"),
}


def _purge_staging(job_id):
    with connection.cursor() as cur:
        for kind in KINDS:
            cur.execute(f"DELETE FROM {SCHEMAS[kind]['table']} WHERE job_id = %s", [job_id])  # nosec B608


def fail_job(job: ImportJob, codes, actor):
    """Called after the failing transaction rolled back; runs in its own transaction."""
    _purge_staging(job.id)
    job.status = "FAILED"
    job.safe_error_codes = sorted(set(codes))[:20]
    job.ended_at = timezone.now()
    job.save(update_fields=["status", "safe_error_codes", "ended_at"])
    audit.record("import.failed", actor=actor, workspace_id=job.workspace_id, resource_type="import_job",
                 resource_id=str(job.id), outcome="FAILURE", reason_code=job.safe_error_codes[0] if job.safe_error_codes else "",
                 meta={"codes": job.safe_error_codes})


def publish(job: ImportJob, actor) -> Dataset:
    """Cross-file validation + atomic publish. Must run inside workspace_context."""
    missing = [k for k in KINDS if k not in job.file_hashes]
    if missing:
        raise ImportRejected("MISSING_FILES", [{"row": None, "column": k, "code": "MISSING_FILE"} for k in missing])
    if not job.declared_synthetic:
        raise ImportRejected("SOURCE_DECLARATION_REQUIRED")
    combined = hashlib.sha256("|".join(f"{k}:{job.file_hashes[k]}" for k in KINDS).encode()).hexdigest()
    with transaction.atomic():
        with connection.cursor() as cur:
            # freshly staged rows have no planner statistics -> avoid O(n*m) nested-loop anti joins
            cur.execute("SET LOCAL enable_nestloop = off")
            errs = []
            for code, q in CROSS_CHECKS:
                cur.execute(q, {"j": job.id})
                n = cur.fetchone()[0]
                if n:
                    errs.append({"row": None, "column": "*", "code": code, "count": n})
            if errs:
                raise ImportRejected("CROSS_FILE_VALIDATION_FAILED", errs)
            existing = Dataset.objects.filter(workspace_id=job.workspace_id, source_type="SYNTHETIC", sha256=combined,
                                              schema_version=SCHEMA_VERSION).first()
            if existing:  # idempotent re-import
                _purge_staging(job.id)
                job.status, job.dataset, job.input_hash, job.ended_at = "PUBLISHED", existing, combined, timezone.now()
                job.accepted_rows = job.received_rows
                job.save()
                audit.record("import.duplicate_idempotent", actor=actor, workspace_id=job.workspace_id,
                             resource_type="dataset", resource_id=str(existing.id))
                return existing
            cur.execute("SELECT min(snapshot_month_end), max(snapshot_month_end) FROM stg_monthly_snapshot WHERE job_id=%s", [job.id])
            first_m, as_of = cur.fetchone()
            version = (Dataset.objects.filter(workspace_id=job.workspace_id, name=job.name).aggregate(v=Max("version"))["v"] or 0) + 1
            ds = Dataset.objects.create(
                workspace_id=job.workspace_id, name=job.name, version=version, sha256=combined, seed=job.seed,
                schema_version=SCHEMA_VERSION, as_of_date=as_of, first_month_end=first_m, imported_by=str(actor.pk if hasattr(actor, "pk") else actor),
                row_count=job.received_rows, row_counts=dict(job.file_rows), file_hashes=dict(job.file_hashes),
                notes=list(job.transformations or []),
                source_declaration=("使用者聲明：合成資料，不含真實個資（SYNTHETIC）"
                                    + ("；外部檔案欄位對應匯入" if job.transformations else ""))[:200])
            for target, (src, cols) in PUBLISH.items():
                # identifiers come only from the fixed PUBLISH dict above; values are bound parameters
                sql = (f"INSERT INTO {target} (workspace_id, dataset_id, created_at, {cols}) "  # nosec B608
                       f"SELECT workspace_id, %s, now(), {cols} FROM {src} WHERE job_id = %s")  # nosec B608
                cur.execute(sql, [ds.id, job.id])
            _purge_staging(job.id)
            job.status, job.dataset, job.input_hash, job.ended_at = "PUBLISHED", ds, combined, timezone.now()
            job.accepted_rows = job.received_rows
            job.save()
            audit.record("dataset.published", actor=actor, workspace_id=job.workspace_id, resource_type="dataset",
                         resource_id=str(ds.id), meta={"version": version, "rows": job.received_rows, "as_of": str(as_of)})
            transaction.on_commit(refresh_stats)
            return ds


def refresh_stats():
    """Planner statistics for freshly published rows (fixed-table SECURITY DEFINER function, see core/0002)."""
    with connection.cursor() as cur:
        cur.execute("SELECT refresh_planner_stats()")


def import_directory(workspace_id, name, paths: dict, actor, seed=None, transformations=None, rejected_rows=0) -> Dataset:
    """Used by seed_demo, the field-mapping import and tests: same validation path as the web wizard."""
    from apps.core.db import workspace_context
    with workspace_context(workspace_id):
        job = ImportJob.objects.create(workspace_id=workspace_id, name=name, actor_id=str(getattr(actor, "pk", actor)),
                                       declared_synthetic=True, seed=seed, transformations=list(transformations or []),
                                       rejected_rows=rejected_rows)
    try:
        with workspace_context(workspace_id):
            job = ImportJob.objects.get(pk=job.pk)
            for kind, p in paths.items():
                with open(p, "rb") as fh:
                    fh.seek(0, io.SEEK_END)
                    size = fh.tell()
                    fh.seek(0)
                    stage_file(job, kind, fh, size)
            return publish(job, actor)
    except ImportRejected as e:
        with workspace_context(workspace_id):
            fail_job(ImportJob.objects.get(pk=job.pk), [e.code] + [x["code"] for x in e.errors], actor)
        raise


_ = date
