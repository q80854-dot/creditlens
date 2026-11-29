import csv
import hashlib
import io
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from apps.alerts.models import Alert
from apps.analytics import engine as E
from apps.analytics.models import MetricRun
from apps.analytics.views import workbench_rows
from apps.core.csvsafe import write_csv
from apps.core.errors import AppError

from .models import Report

REPORT_TYPES = {
    "portfolio_monthly": "組合月度走勢",
    "dpd_by_product": "產品別逾期",
    "vintage_by_cohort": "Vintage",
    "roll_rate": "Roll Rate 遷移矩陣",
    "group_event_rate": "分群事件率",
    "data_quality": "資料品質",
    "dbr_stress": "DBR／償債比壓力測試",
    "first_payment_default": "首期逾期 proxy",
    "alerts_summary": "早期預警摘要",
}
RETENTION_DAYS = 7
FORBIDDEN_COLUMNS = {"customer_key", "loan_key", "monthly_verified_income", "verified_monthly_income", "unsecured_balance",
                     "monthly_debt_payment", "principal_balance", "card_balance", "card_limit"}


def build(ctx, report_type, raw_params, actor, title):
    if report_type not in REPORT_TYPES:
        raise AppError(400, "UNKNOWN_REPORT_TYPE", "未知的報表類型。")
    if report_type == "alerts_summary":
        cols = ["rule_id", "group_key", "observation_month", "severity", "status", "n", "observed_rate", "baseline_rate", "diff_pp"]
        rows = []
        for a in Alert.objects.filter(workspace_id=ctx.workspace_id, dataset=ctx.dataset).order_by("observation_month", "rule_id"):
            ev = a.evidence_json
            rows.append({"rule_id": a.rule_id, "group_key": a.group_key, "observation_month": a.observation_month, "severity": a.severity,
                         "status": a.status, "n": ev.get("n"), "observed_rate": ev.get("observed_rate"),
                         "baseline_rate": ev.get("baseline_rate"), "diff_pp": ev.get("diff_pp")})
        params = {"dataset_id": ctx.dataset.id}
    else:
        allowed = set(E.TEMPLATES[report_type].params)
        cols, rows, params = workbench_rows(ctx, report_type, {k: v for k, v in raw_params.items() if k in allowed and v})
    if FORBIDDEN_COLUMNS & set(cols):
        raise AppError(400, "NON_AGGREGATE_COLUMN", "報表不可包含客戶層明細欄位。")
    suppressed = sum(1 for r in rows if r.get("suppressed") or r.get("accounts") == "抑制")
    rh = E.result_hash(report_type, params, rows)
    run = MetricRun.objects.create(workspace_id=ctx.workspace_id, dataset=ctx.dataset, template=f"report:{report_type}",
                                   as_of_date=params.get("as_of") or ctx.dataset.as_of_date, metric_version=E.METRIC_VERSION,
                                   filter_json={k: str(v) for k, v in params.items() if k != "dataset_id"}, result_hash=rh,
                                   row_count=len(rows), actor_id=str(actor.pk))
    now = timezone.now()
    rep = Report(workspace_id=ctx.workspace_id, dataset=ctx.dataset, metric_run=run, report_type=report_type, title=title,
                 created_by=str(actor.pk), row_count=len(rows), suppressed_cells=suppressed,
                 params={k: str(v) for k, v in params.items() if k != "dataset_id"}, expires_at=now + timedelta(days=RETENTION_DAYS),
                 content="", content_hash="")
    body = write_csv([], cols, rows)
    rep.content = body
    rep.content_hash = hashlib.sha256(body.encode()).hexdigest()
    rep.save(force_insert=True)
    return rep


COLUMN_LABELS = {
    "month": "月份", "product": "產品", "open_accounts": "還款中帳戶數", "open_balance": "還款中本金", "dpd_known_accounts": "逾期天數已知帳戶數",
    "dpd_missing_accounts": "逾期天數缺漏帳戶數", "dpd30_accounts": "逾期30天以上帳戶數", "rate30_accounts": "逾期30天以上件數比率",
    "rate30_balance": "逾期30天以上金額比率", "rate60_accounts": "逾期60天以上件數比率", "rate90_accounts": "逾期90天以上件數比率",
    "rate90_balance": "逾期90天以上金額比率", "cohort": "撥款月", "mob": "帳齡（月）", "cum_known": "狀態可確認帳戶數", "cum_unknown": "狀態未知帳戶數",
    "cum_rate": "累計曾逾期30天以上比率", "open_known": "當月還款中且逾期天數已知帳戶數", "cur_rate": "當月逾期30天以上比率",
    "from_state": "上月狀態", "to_state": "本月狀態", "accounts": "帳戶數", "row_pct": "列百分比", "label": "群組", "n_display": "樣本數",
    "events": "事件數", "rate": "比率", "ci_low": "95%信賴區間下限", "ci_high": "95%信賴區間上限", "pp_diff": "與基準差（百分點）",
    "rel": "相對倍數", "p_value": "p值", "q_value": "校正後q值", "suppressed": "抑制原因", "metric": "指標", "numerator": "分子",
    "denominator": "分母", "n": "樣本數", "na_income": "收入缺漏數", "dbr_median": "DBR中位數", "dbr_p90": "DBR第90百分位",
    "dbr_over_share": "DBR超過門檻比例", "dsr_median": "償債比中位數", "dsr_p90": "償債比第90百分位", "dsr_over_share": "償債比超過門檻比例",
    "dbr_s_median": "情境DBR中位數", "dsr_s_median": "情境償債比中位數", "dsr_s_over_share": "情境償債比超過門檻比例",
    "floating_loans_simulated": "模擬之機動利率貸款數", "floating_loans_missing_params": "缺參數未模擬貸款數", "loans": "貸款數",
    "eligible": "可評估數", "unknown": "未知數", "immature": "未成熟數", "na_count": "缺漏數", "median": "中位數", "p90": "第90百分位",
    "over_share": "超過門檻比例", "threshold": "門檻",
}


def export_text(rep: Report, actor) -> str:
    """Watermarked export. Header lines are prefixed with '#' and passed through the formula-safe writer."""
    wm = [
        ["# CreditLens 研究報告（合成資料，僅供研究）— SYNTHETIC / RESEARCH ONLY — 非授信決策依據"],
        [f"# report_id={rep.pk}", f"type={rep.report_type}", f"dataset={rep.dataset.name} v{rep.dataset.version}",
         f"dataset_sha256={rep.dataset.sha256}"],
        [f"# metric_version={rep.metric_run.metric_version}", f"metric_run={rep.metric_run_id}", f"params={rep.params}"],
        [f"# content_sha256={rep.content_hash}", f"rows={rep.row_count}", f"suppressed_cells={rep.suppressed_cells}",
         f"min_group_n={settings.MIN_GROUP_SIZE}"],
        [f"# exported_by={actor.pk}", f"exported_at_utc={timezone.now().isoformat(timespec='seconds')}",
         f"N/A=分母為零或資料缺漏；抑制=樣本<{settings.MIN_GROUP_SIZE}或互補/差分抑制"],
    ]
    cols = next(csv.reader(io.StringIO(rep.content)), [])
    if cols:   # Chinese name of every column, in column order (the machine-readable header row stays unchanged)
        wm.append(["# 欄位中文名稱：" + "；".join(f"{c}={COLUMN_LABELS.get(c, c)}" for c in cols)])
    head = write_csv([], [x for x in wm[0]], [])
    for line in wm[1:]:
        head += write_csv([], line, [])
    return head + rep.content
