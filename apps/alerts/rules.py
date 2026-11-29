"""Early-warning rules A1-A4 (group/portfolio level only; demonstration parameters, NOT bank policy)."""
import hashlib
import json
from decimal import Decimal

from django.db import IntegrityError, transaction

from apps.analytics import engine as E
from apps.analytics.models import MetricRun
from apps.audit import service as audit
from apps.datasets.synthetic import add_months

from .models import Alert

RULESET = {
    "version": "rules-2026.11-v4",
    "effective_from": "2026-11-01",
    "note": "示範參數，非任何銀行之政策或門檻",
    "severity": "A1/A2：差距 ≥5pp，或（倍數 ≥2 且差距 ≥2pp）→ HIGH；差距 <1pp → LOW；其餘 MEDIUM（v2：避免低基準率時僅因倍數高而誇大；v3：A1 也納入倍數；v4：A2 不評估撥款未滿 6 個月的批次，避免把新批次的自然熟成誤報為異常）",
    "A1": {"desc": "30+ DPD 件數比率較前月增加 ≥ 2 個百分點且 n ≥ 100（另需事件數 ≥ 10，見 ADR-004）", "pp": Decimal("2"), "min_n": 100, "min_events": 10},
    "A2": {"desc": "30+ DPD 件數比率 ≥ 前 3 月合併基準（Σ事件/Σn，每個基準月 n ≥ 30）之 1.5 倍（基準 > 0、n ≥ 100、事件數 ≥ 10，見 ADR-004；只評估撥款滿 6 個月的批次）",
           "ratio": Decimal("1.5"), "min_n": 100, "baseline_months": 3, "baseline_min_n": 30, "min_events": 10, "min_mob": 6},
    "A3": {"desc": "缺月率或收入缺漏率 > 5%（資料品質警示）", "rate": Decimal("0.05"), "min_den": 100},
    "A4": {"desc": "逾期遷徙惡化比例（往更差狀態移動 / 已知遷移）> 6%", "rate": Decimal("0.06"), "min_n": 100},
}


def severity(diff_pp, relative=None):
    """Combine absolute (pp) and relative change so tiny base rates are not over-ranked by ratio alone."""
    d = float(diff_pp)
    if d >= 5 or (relative is not None and float(relative) >= 2 and d >= 2):
        return "HIGH"
    if d < 1:
        return "LOW"
    return "MEDIUM"


def _seasoned(group_label, month, min_mob):
    """True when the origination quarter ended at least `min_mob` months before `month`. Younger cohorts rise mechanically
    (an account cannot be 30+ before its second month), so comparing them with their own younger past is not a signal."""
    try:
        y, q = str(group_label).split("-Q")
        qe_y, qe_m = int(y), int(q) * 3
    except ValueError:
        return True
    return (month.year - qe_y) * 12 + month.month - qe_m >= min_mob


def _f(v):
    return None if v is None else float(v)


def _group_rates(ctx, month):
    """{(product, cohort_quarter|'ALL'): (n, events)} for OPEN accounts with known dpd at month."""
    _, rows, _ = E.execute(ctx, "group_event_rate", {"dimension": "cohort_quarter", "as_of": month})
    from django.conf import settings
    min_n = settings.MIN_GROUP_SIZE
    out = {}
    for r in rows:
        out[(r["product"], r["group_key"])] = (r["n"], r["events"])
        n, e = out.get((r["product"], "ALL"), (0, 0))
        out[(r["product"], "ALL")] = (n + r["n"], e + r["events"])
    # Same differencing guard as the segment pages: alert evidence must not expose a cell whose group (or product total)
    # has a 1..min_n-1 cell in another product, or ALL minus this evidence would reveal the small cell.
    small_groups = {g for (p, g), (n, _) in out.items() if g != "ALL" and 0 < n < min_n}
    small_product = any(0 < n < min_n for (p, g), (n, _) in out.items() if g == "ALL")
    return {k: v for k, v in out.items()
            if not ((k[1] != "ALL" and k[1] in small_groups) or (k[1] == "ALL" and small_product))}


def evaluate(ctx, actor):
    months = ctx.months
    obs_months = months[-3:]
    findings = []
    rate_cache = {}

    def rates(m):
        if m not in rate_cache:
            rate_cache[m] = _group_rates(ctx, m)
        return rate_cache[m]

    a1, a2, a3, a4 = RULESET["A1"], RULESET["A2"], RULESET["A3"], RULESET["A4"]
    for m in obs_months:
        idx = months.index(m)
        cur = rates(m)
        prev = rates(months[idx - 1]) if idx >= 1 else {}
        base_months = months[max(0, idx - a2["baseline_months"]):idx]
        for key, (n, ev) in cur.items():
            rate = E.ratio(ev, n)
            product, group = key
            gk = f"{product}|{group}"
            if n >= a1["min_n"] and ev >= a1["min_events"] and key in prev and prev[key][0] >= a1["min_n"]:
                pr = E.ratio(prev[key][1], prev[key][0])
                diff = (rate - pr) * 100
                if diff >= a1["pp"]:
                    findings.append(("A1", gk, m, severity(diff, rate / pr if pr else None), {
                        "n": n, "events": ev, "observed_rate": _f(rate), "baseline_rate": _f(pr), "baseline_n": prev[key][0],
                        "diff_pp": _f(diff), "ci95": E.wilson(ev, n), "baseline_month": str(months[idx - 1])}))
            seasoned = group == "ALL" or _seasoned(group, m, a2["min_mob"])
            if seasoned and len(base_months) == a2["baseline_months"] and n >= a2["min_n"] and ev >= a2["min_events"]:
                bl = [rates(b).get(key, (0, 0)) for b in base_months]
                # pooled baseline (sum events / sum n); every baseline month must itself be a reliable sample
                if all(bn >= a2["baseline_min_n"] for bn, _ in bl):
                    base = E.ratio(sum(be for _, be in bl), sum(bn for bn, _ in bl))
                    if base and base > 0 and rate / base >= a2["ratio"]:
                        findings.append(("A2", gk, m, severity((rate - base) * 100, rate / base), {
                            "n": n, "events": ev, "observed_rate": _f(rate), "baseline_rate": _f(base),
                            "relative": _f(rate / base), "diff_pp": _f((rate - base) * 100), "ci95": E.wilson(ev, n),
                            "baseline_months": [str(b) for b in base_months], "baseline_n": sum(bn for bn, _ in bl)}))
    dq, _ = E.data_quality(ctx)
    for r in dq:
        if r["metric"] == "missing_month_after_open" and r["month"] in obs_months and (r["denominator"] or 0) >= a3["min_den"] \
                and r["rate"] is not None and r["rate"] > a3["rate"]:
            findings.append(("A3", f"{r['product']}|missing_month", r["month"], "MEDIUM", {
                "n": r["denominator"], "events": r["numerator"], "observed_rate": _f(r["rate"]), "threshold": _f(a3["rate"])}))
        if r["metric"] == "income_missing_or_zero" and r["rate"] is not None and r["rate"] > a3["rate"]:
            findings.append(("A3", "ALL|income_missing", months[-1], "MEDIUM", {
                "n": r["denominator"], "events": r["numerator"], "observed_rate": _f(r["rate"]), "threshold": _f(a3["rate"])}))
    for t in months[-4:-1]:
        for product in E.PRODUCTS[1:]:
            res, _ = E.roll_rate(ctx, t, product)
            d = res["deterioration"]
            if d["rate"] is not None and d["denominator"] >= a4["min_n"] and d["rate"] > a4["rate"]:
                findings.append(("A4", f"{product}|roll_deterioration", add_months(t, 1), "MEDIUM", {
                    "n": d["denominator"], "events": d["worse"], "observed_rate": _f(d["rate"]), "threshold": _f(a4["rate"]),
                    "from_month": str(t)}))

    evidence_hash = hashlib.sha256(json.dumps([(f[0], f[1], str(f[2]), f[4]) for f in findings], sort_keys=True,
                                              default=str).encode()).hexdigest()
    run = MetricRun.objects.create(workspace_id=ctx.workspace_id, dataset=ctx.dataset, template="alert_rules",
                                   as_of_date=ctx.dataset.as_of_date, metric_version=E.METRIC_VERSION,
                                   filter_json={"ruleset": RULESET["version"], "obs_months": [str(m) for m in obs_months]},
                                   result_hash=evidence_hash, row_count=len(findings), actor_id=str(getattr(actor, "pk", actor)))
    created = 0
    for rule, gk, month, sev, ev in findings:
        key = f"{rule}|{gk}"
        if Alert.objects.filter(dataset=ctx.dataset, group_key=key, rule_version=RULESET["version"], observation_month=month).exists():
            continue
        try:
            with transaction.atomic():
                Alert.objects.create(workspace_id=ctx.workspace_id, dataset=ctx.dataset, metric_run=run, rule_id=rule, group_key=key,
                                     rule_version=RULESET["version"], observation_month=month, severity=sev,
                                     evidence_json={**ev, "dataset_version": ctx.dataset.version, "dataset_sha256": ctx.dataset.sha256,
                                                    "metric_version": E.METRIC_VERSION, "rule": RULESET[rule]["desc"]})
                created += 1
        except IntegrityError:
            continue  # concurrent duplicate: unique constraint guarantees dedupe
    audit.record("alerts.evaluated", actor=actor, workspace_id=ctx.workspace_id, resource_type="metric_run", resource_id=str(run.pk),
                 meta={"findings": len(findings), "created": created, "ruleset": RULESET["version"]})
    return run, len(findings), created
