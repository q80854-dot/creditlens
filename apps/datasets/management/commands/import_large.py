"""Large-file import for the single-table external format (ADR-016).

The web upload keeps its P0 contract (25 MiB / 250,000 rows / 30 s). Files above that (e.g. 50,000-100,000
customers x 18 months) are imported here by the local operator, through the SAME pipeline as the web
"field-mapping import": encoding detection -> personal-data column removal at intake (ADR-015) -> PII pattern
scan -> conversion -> full validation -> atomic publish -> audit. Only the size/time limits are raised, in this
process only, up to fixed hard caps. Nothing is printed except counts, column NAMES and error codes (never values).

    python manage.py import_large check  FILE --user analyst_a            # dry run: report only, nothing imported
    python manage.py import_large import FILE --user analyst_a --name X   # import
"""
import shutil
import time
import uuid
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from apps.accounts.models import Membership, Role, User
from apps.audit import service as audit
from apps.core.db import workspace_context
from apps.datasets import importer
from apps.datasets import mapping as M
from apps.datasets.models import MappingTemplate

IMPORT_ROOT = Path("/import")            # read-only bind mount in the `bigimport` compose service
HARD_MAX_ROWS = 1_500_000                # ~125,000 customers x 12 months (~7 GB RAM peak); above this a database-side bulk design is needed
HARD_MAX_BYTES = 300 * 1024 * 1024
OPTION_KEYS = ("date_format", "thousands", "rate_unit", "align_month_end")


LIMITS = {"IMPORT_MAX_ROWS": HARD_MAX_ROWS, "IMPORT_MAX_FILE_BYTES": HARD_MAX_BYTES,
          "IMPORT_MAX_BATCH_BYTES": 3 * HARD_MAX_BYTES, "IMPORT_PARSE_TIMEOUT_SECONDS": 3600}


class _raised_limits:
    """Raise the import limits for this command only and restore them afterwards (never leaks to the web path)."""
    def __enter__(self):
        self.saved = {k: getattr(settings, k) for k in LIMITS}
        for k, v in LIMITS.items():
            setattr(settings, k, v)

    def __exit__(self, *exc):
        for k, v in self.saved.items():
            setattr(settings, k, v)
        return False


def _resolve(path_arg: str, root: Path) -> Path:
    p = (root / path_arg).resolve() if not Path(path_arg).is_absolute() else Path(path_arg).resolve()
    if root.resolve() not in p.parents or not p.is_file() or p.suffix.lower() != ".csv":
        raise CommandError("只能匯入匯入資料夾內的 .csv 檔案。")
    return p


class Command(BaseCommand):
    help = "大檔匯入（單一表格外部檔案；與網頁欄位對應匯入相同的驗證流程）"

    def add_arguments(self, parser):
        parser.add_argument("mode", choices=["check", "import"])
        parser.add_argument("file", help="匯入資料夾內的 CSV 檔名")
        parser.add_argument("--user", required=True, help="執行匯入的分析師帳號（需為該工作區 Analyst）")
        parser.add_argument("--workspace", default="", help="工作區名稱（預設：該帳號唯一的 Analyst 工作區）")
        parser.add_argument("--name", default="", help="資料集名稱（英數、空白、- 與 _，最長 60 字）")
        parser.add_argument("--template", default="", help="網頁上儲存的欄位對應範本名稱（不填則自動對應）")
        parser.add_argument("--exclude-invalid-rows", action="store_true", help="排除驗證失敗的列（資料集會標註為部分匯入）")
        parser.add_argument("--root", default=str(IMPORT_ROOT), help=argparse_hidden())

    def handle(self, *args, **o):
        with _raised_limits():
            self._handle(o)

    def _handle(self, o):
        src = _resolve(o["file"], Path(o["root"]))
        user = User.objects.filter(username=o["user"], is_active=True).first()
        if not user:
            raise CommandError("找不到此帳號。")
        mships = Membership.objects.filter(user=user, role=Role.ANALYST, active=True).select_related("workspace")
        if o["workspace"]:
            mships = mships.filter(workspace__name=o["workspace"])
        mships = list(mships)
        if len(mships) != 1:
            raise CommandError("此帳號需在指定（或唯一）的工作區具有 Analyst 角色。請用 --workspace 指定。")
        ws = mships[0].workspace
        name = (o["name"] or "").strip()
        if o["mode"] == "import" and (not name or len(name) > 60 or not all(ch.isalnum() or ch in "-_ " for ch in name)):
            raise CommandError("資料集名稱僅允許英數、空白、- 與 _，最長 60 字（--name）。")
        size = src.stat().st_size
        self.stdout.write(f"檔案：{src.name}（{size / 2**20:,.1f} MiB）")
        started = time.monotonic()
        with src.open("rb") as fh:
            token = M.save_upload(fh, size)
        out = Path(settings.STAGING_DIR) / f"conv-{uuid.uuid4().hex}"
        try:
            with workspace_context(ws.pk):
                self._run(o, ws, user, token, out, name, started)
        except importer.ImportRejected as e:
            audit.record("import.large_rejected", actor=user, workspace_id=ws.pk, resource_type="import_job", outcome="FAILURE",
                         reason_code=e.code, meta={"channel": "cli", "errors": len(e.errors)})
            self._report_errors(e)
            raise CommandError(f"未匯入：{M.explain(e.code)[0]}（{e.code}）") from None
        finally:
            M.discard(token)
            shutil.rmtree(out, ignore_errors=True)

    def _run(self, o, ws, user, token, out, name, started):
        enc = M.detect_encoding(token)
        removed = M.strip_pii(token, enc)          # rewrites the staged copy as UTF-8 without personal-data columns
        hdr, _ = M._rows(M._read_text(token, "utf-8-sig"))
        if o["template"]:
            tpl = MappingTemplate.objects.filter(workspace=ws, name=o["template"]).first()
            if not tpl:
                raise CommandError("找不到此對應範本（請先在網頁「外部檔案對應匯入」儲存）。")
            mapping = {f: c for f, c in (tpl.config.get("mapping") or {}).items() if c in hdr}
            opts = {k: tpl.config[k] for k in OPTION_KEYS if k in tpl.config}
            value_maps = tpl.config.get("value_maps") or M.DEFAULT_VALUE_MAPS
            source = f"範本「{tpl.name}」"
        else:
            det = M.detect_options(token, "utf-8-sig")
            mapping = M.suggest(hdr)
            opts = {k: det[k] for k in OPTION_KEYS if det.get(k) is not None}
            value_maps = M.DEFAULT_VALUE_MAPS
            source = "自動對應（與網頁建議相同）"
            for line in det["evidence"]:
                self.stdout.write(f"  判斷依據：{line}")
        cfg = {"encoding": "utf-8-sig", "orig_encoding": enc, "removed_pii": removed, "mapping": mapping, "value_maps": value_maps,
               "date_format": opts.get("date_format") or "%Y-%m-%d", "thousands": bool(opts.get("thousands")),
               "rate_unit": opts.get("rate_unit") or "decimal", "align_month_end": bool(opts.get("align_month_end", True)),
               "exclude_invalid_rows": o["exclude_invalid_rows"]}
        self.stdout.write(f"編碼：{M.ENCODINGS[enc]}；欄位對應來源：{source}")
        for f, label, req, _ in M.FIELDS:
            self.stdout.write(f"  {'*' if req else ' '} {label:<12} ← {mapping.get(f) or '（未對應）'}")
        if removed:
            self.stdout.write(f"已移除個資欄位 {len(removed)} 個：{'、'.join(r['name'] for r in removed)}（不匯入、不儲存）")
        res = M.convert(token, cfg, out)
        self.stdout.write(f"檢查結果：共 {res['total_rows']:,} 列；可匯入 {res['rows']:,} 列；排除 {res['excluded']:,} 列；"
                          f"客戶 {res['customers']:,} 位、貸款 {res['loans']:,} 筆、{res['n_months']} 個月"
                          f"（{res['first_month']:%Y-%m}～{res['last_month']:%Y-%m}）")
        self._report_counts(res.get("error_counts") or {})
        if o["mode"] == "check":
            audit.record("import.large_checked", actor=user, workspace_id=ws.pk, resource_type="import_job",
                         meta={"channel": "cli", "rows": res["rows"], "excluded": res["excluded"]})
            self.stdout.write(self.style.SUCCESS(f"只做檢查，沒有匯入任何資料。耗時 {time.monotonic() - started:,.0f} 秒。"))
            return
        with connection.cursor() as cur:
            cur.execute("SET statement_timeout = '1800s'")   # this CLI session only: bulk publish of up to millions of rows
        ds = importer.import_directory(ws.pk, name, res["paths"], user, transformations=res["notes"] + ["大檔匯入（命令列）"],
                                       rejected_rows=res["excluded"])
        audit.record("import.large_imported", actor=user, workspace_id=ws.pk, resource_type="dataset", resource_id=str(ds.pk),
                     meta={"channel": "cli", "rows": res["rows"], "excluded": res["excluded"]})
        self.stdout.write(self.style.SUCCESS(f"已匯入並發布：{ds.name} v{ds.version}（雜湊 {ds.sha256[:12]}），"
                                             f"耗時 {time.monotonic() - started:,.0f} 秒。請到網站「資料集」選用。"))

    def _report_counts(self, counts):
        for code, n in sorted(counts.items(), key=lambda kv: -kv[1]):
            what, fix = M.explain(code)
            self.stdout.write(f"  錯誤 {code}：{n:,} 列｜{what}｜怎麼修：{fix}")

    def _report_errors(self, e):
        counts = getattr(e, "error_counts", None)
        if not counts:
            counts = {}
            for x in (getattr(e, "all_errors", None) or e.errors):
                counts[x.get("code")] = counts.get(x.get("code"), 0) + 1
        self._report_counts(counts)


def argparse_hidden():
    import argparse
    return argparse.SUPPRESS
