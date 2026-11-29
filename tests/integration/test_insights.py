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
    worst, _, mob = I.most_deviating(series, counts)
    # the descriptive screen always names SOME candidate; what matters is that nothing survives the formal test
    # negative control for the formal test: whatever the screen picks on clean data must NOT survive BH correction
    mobs, series2, counts2 = I.vintage_curves(ctx, "PERSONAL_LOAN")
    t = I.deviation_test(series2, counts2, worst, mobs.index(mob)) if worst else None
    assert t is None or t["q"] >= 0.05, t
    from apps.analytics import summary as S
    assert S.build(ctx)["hot_groups"] == []                         # the manager summary reports no anomalous batch
    from apps.alerts import rules
    with F.in_ws(ws):
        rules.evaluate(ctx, "test")
        from apps.alerts.models import Alert
        assert not Alert.objects.filter(dataset=ctx.dataset, rule_id="A2", severity="HIGH").exists()   # no HIGH A2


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


def test_summary_plain_language_traces_to_engine(demo):
    """主管摘要: every headline number comes from the engine, and wording follows the documented thresholds."""
    from apps.analytics import summary as S
    ws, ctx = demo
    s = S.build(ctx)
    rows, _ = E.portfolio(ctx)
    cur = rows[-1]
    text = " ".join(s["headline"])
    assert f"{cur['rate30_accounts'] * 100:.2f}%" in text and f"{cur['open_accounts']:,} 個帳戶" in text
    assert S.per100(cur["rate30_accounts"]) in text
    top = s["hot_groups"][0]
    assert top["label"] == "個人信貸" and top["group"] == "2025-Q4"        # the planted anomaly in the demo data
    assert all(g["rate"] > g["base"] for g in s["hot_groups"])
    c = F.logged_in(F.user(Role.ANALYST, ws), ws)
    page = c.get("/summary").content.decode()
    assert "先講結論" in page and "怎麼看這張圖" in page and "名詞解釋" in page and "SYN-C" not in page


def test_plain_language_helpers():
    from apps.analytics import summary as S
    assert S.per100(Decimal("0.0254")) == "每 100 個帳戶約有 2.5 個"
    assert S.per100(Decimal("0.0004")) == "每 1,000 個帳戶約有 0.4 個"
    assert S.per100(None) == "樣本不足，不顯示"
    assert S.trend_word(Decimal("0.05")) == ("大致持平", "flat")
    assert S.trend_word(Decimal("0.5")) == ("上升", "bad")              # direction only: no significance claim
    assert S.trend_word(Decimal("-0.2")) == ("下降", "good")
    assert S.trend_word(Decimal("0.5"), higher_is_worse=False) == ("上升", "good")


def test_statistical_qualification_on_demo(demo):
    """The planted 2025-Q4 personal-loan anomaly must survive multiple-comparison correction; the tests must be
    computed from the same visible numbers the page shows."""
    from apps.analytics import stats as ST
    from apps.analytics import summary as S
    _, ctx = demo
    seg, _ = E.segments(ctx, "cohort_quarter", "PERSONAL_LOAN")
    q4 = next(r for r in seg["rows"] if r["label"] == "2025-Q4")
    b = seg["baseline"]
    direct = ST.two_proportions(q4["events"], q4["n"], b["events"] - q4["events"], b["n"] - q4["n"])
    assert q4["p_value"] == direct["p"] and q4["q_value"] >= q4["p_value"] and q4["significant"]
    assert seg["chi2"]["p"] < 0.05 and 0 < seg["chi2"]["cramers_v"] < 1
    mobs, curves, counts = I.vintage_curves(ctx, "PERSONAL_LOAN")
    worst, gap, mob = I.most_deviating(curves, counts)
    t = I.deviation_test(curves, counts, worst, mobs.index(mob))
    assert worst == "2025-Q4" and t["q"] < 0.05 and t["ci"][0] > 0 and t["m"] > 10
    s = S.build(ctx)
    kinds = [x["method"] for x in s["tests"]]
    assert any("McNemar" in k for k in kinds) and any("Mann-Kendall" in k for k in kinds) and any("管制圖" in k for k in kinds)
    # only the planted anomaly survives the corrected comparison (seasoned peers, exact test, joint BH)
    assert [(g["product"], g["group"]) for g in s["hot_groups"]][:1] == [("PERSONAL_LOAN", "2025-Q4")]


def test_change_wording_follows_paired_test():
    """Month-over-month wording follows the paired McNemar test on account flows; without a test, no '顯著' claim."""
    from apps.analytics import summary as S
    prev = {"rate30_accounts": Decimal("0.0224")}
    cur = {"rate30_accounts": Decimal("0.0254")}
    w, tone, d, _ = S.change_words(cur, prev, None)
    assert "顯著" not in w and "明顯" not in w
    w, tone, d, _ = S.change_words(cur, prev, {"in": 61, "out": 60, "p": 1.0})
    assert "隨機波動" in w and tone == "flat"
    w, tone, d, _ = S.change_words(cur, prev, {"in": 91, "out": 60, "p": 0.014})
    assert w == "顯著變差" and tone == "bad"
