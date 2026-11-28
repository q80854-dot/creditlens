"""Derived analytics (insights.py) must be exact re-presentations of approved-template results."""
from decimal import Decimal

import pytest

from apps.accounts.models import Role
from apps.analytics import engine as E
from apps.analytics import insights as I
from apps.datasets.importer import import_directory
from apps.datasets.synthetic import generate
from tests import factories as F

pytestmark = pytest.mark.fin


@pytest.fixture(scope="module")
def demo(django_db_blocker, tmp_path_factory):
    with django_db_blocker.unblock():
        ws = F.workspace()
        paths = generate(tmp_path_factory.mktemp("ins"), n_customers=6000, extra_loans=1200, seed=42)
        ds = import_directory(ws.pk, "ins", paths, "test", seed=42)
        return ws, F.ctx_for(ds)


def test_vintage_curves_are_composition_consistent_and_exact(demo):
    _, ctx = demo
    rows, _ = E.vintage(ctx, "PERSONAL_LOAN", min_n=0)
    mobs, series, counts = I.vintage_curves(ctx, "PERSONAL_LOAN")
    by_q = {}
    for r in rows:
        q = f"{r['cohort'].year}-Q{(r['cohort'].month - 1) // 3 + 1}"
        by_q.setdefault(q, {}).setdefault(r["cohort"], {})[r["mob"]] = r
    for q, vals in series:
        common = min(max(c) for c in by_q[q].values())
        for m, v in enumerate(vals):
            if m > common:
                assert v is None                                   # never extends past full-quarter maturity
            elif v is not None:
                ev = sum(c[m]["cum_events"] for c in by_q[q].values())
                kn = sum(c[m]["cum_known"] for c in by_q[q].values())
                assert v == Decimal(ev) / Decimal(kn) and kn >= 30 and counts[q][m] == (ev, kn)


def test_deviation_screen_finds_injected_batch_anomaly(demo):
    _, ctx = demo
    _, series, counts = I.vintage_curves(ctx, "PERSONAL_LOAN")
    worst, gap, mob = I.most_deviating(series, counts)
    assert worst == "2025-Q4" and gap > 0 and mob is not None                         # generator injects deterioration in PL 2025-10..12


def test_deviation_screen_finds_nothing_without_anomaly(tmp_path):
    ws = F.workspace()
    paths = generate(tmp_path / "clean", n_customers=6000, extra_loans=1200, seed=42, anomaly=False)
    ctx = F.ctx_for(import_directory(ws.pk, "clean", paths, "test", seed=42))
    _, series, counts = I.vintage_curves(ctx, "PERSONAL_LOAN")
    worst, _, _ = I.most_deviating(series, counts)
    assert worst != "2025-Q4"                                      # no false attribution to the (now normal) batch


def test_roll_trend_matches_roll_rate(demo):
    _, ctx = demo
    trend = I.roll_trend(ctx, "PERSONAL_LOAN")
    assert [t["month"] for t in trend] == ctx.months[:-1]
    for t in trend[-3:]:
        res, _ = E.roll_rate(ctx, t["month"], "PERSONAL_LOAN")
        assert t["cure"] == res["cure"]["rate"] and t["deterioration"] == res["deterioration"]["rate"]
        row = next(m for m in res["matrix"] if m["from"] == "CURRENT")
        cnt = {c["to"]: c["count"] for c in row["cells"]}
        known = row["total"] - cnt["UNKNOWN"]
        bad = sum(cnt[k] for k in ("1-29", "30-59", "60-89", "90+", "CHARGED_OFF"))
        assert t["current_to_delinquent"] == Decimal(bad) / Decimal(known)


def test_segment_trend_respects_suppression(demo):
    _, ctx = demo
    months, series = I.segment_trend(ctx, "cohort_quarter", "PERSONAL_LOAN")
    for m_i, m in enumerate(months):
        res, _ = E.segments(ctx, "cohort_quarter", "PERSONAL_LOAN", m)
        shown = {r["label"]: r["rate"] for r in res["rows"]}
        for name, vals in series:
            assert vals[m_i] == shown.get(name)                    # suppressed cells stay None


def test_key_facts_numbers_trace_to_engine(demo):
    _, ctx = demo
    facts = I.key_facts(ctx)
    rows, _ = E.portfolio(ctx)
    text = " ".join(f["text"] for f in facts)
    assert f"{rows[-1]['rate30_accounts'] * 100:.2f}%" in text
    assert {f["metric"] for f in facts} >= {"M01", "M02", "M12", "M11"}
    seg, _ = E.segments(ctx, "cohort_quarter")
    m12 = next(f for f in facts if f["metric"] == "M12")
    top = max((r for r in seg["rows"] if not r["suppressed"]), key=lambda r: r["pp_diff"])
    assert top["label"] in m12["text"] and f"{top['rate'] * 100:.2f}%" in m12["text"]


def test_enhanced_pages_render_for_analyst(demo):
    ws, _ = demo
    c = F.logged_in(F.user(Role.ANALYST, ws), ws)
    for path in ["/portfolio", "/analytics/vintage?product=PERSONAL_LOAN", "/analytics/roll-rate?product=PERSONAL_LOAN",
                 "/analytics/segments?dimension=cohort_quarter&product=PERSONAL_LOAN", "/analytics/quality"]:
        r = c.get(path)
        assert r.status_code == 200, path
    assert "2025-Q4" in c.get("/analytics/vintage?product=PERSONAL_LOAN").content.decode()
    r = c.post("/analytics/sql", {"template": "first_payment_default", "product": "PERSONAL_LOAN"})
    assert r.status_code == 200 and "result_hash" in r.content.decode()


def test_deviation_screen_ignores_zero_event_groups():
    series = [("A", [Decimal(0), Decimal(0)]), ("B", [Decimal(0), Decimal(0)])]
    counts = {"A": [(0, 700), (0, 700)], "B": [(0, 600), (0, 600)]}
    assert I.most_deviating(series, counts) == (None, None, None)


def test_research_page_is_aggregate_only(demo):
    import json
    from pathlib import Path
    ws, _ = demo
    res = json.loads(Path("research/results/uci_logreg.json").read_text())
    assert set(res["dataset"]) >= {"license", "attribution", "sha256_zip"} and res["dataset"]["license"] == "CC BY 4.0"
    assert not {"ID", "SEX", "EDUCATION", "MARRIAGE", "AGE"} & set(res["design"]["features"])
    assert all(c["n"] >= 100 for c in res["calibration_deciles"])            # only large aggregate bins
    assert "predictions" not in json.dumps(res) and len(json.dumps(res)) < 20000
    c = F.logged_in(F.user(Role.ANALYST, ws), ws)
    page = c.get("/research").content.decode()
    assert "ROC-AUC" in page and str(res["test_metrics"]["roc_auc"]) in page
    assert F.logged_in(F.user(Role.SECURITY_AUDITOR, ws), ws).get("/research").status_code in (302, 403)


def test_uci_roll_research_rows_sum_to_one_and_page_shows_it(demo):
    import json
    from decimal import Decimal
    from pathlib import Path
    ws, _ = demo
    r = json.loads(Path("research/results/uci_roll.json").read_text())
    assert r["data_quality"]["transition_pairs"] == 5 * r["dataset"]["accounts"]
    for m in r["pooled_matrix"]:
        if not m["suppressed"]:
            assert abs(sum(Decimal(str(c["pct"])) for c in m["cells"]) - 1) <= Decimal("0.0005") * 4
            assert sum(c["count"] for c in m["cells"]) == m["n"]
    page = F.logged_in(F.user(Role.ANALYST, ws), ws).get("/research").content.decode()
    assert "真實公開資料的逾期遷移" in page and "不可能的轉移" in page
