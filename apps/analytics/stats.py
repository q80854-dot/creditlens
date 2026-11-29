"""Statistical tests used to qualify descriptive findings (pure Python, no third-party dependency).

Every function is validated in tests/unit/test_stats.py against published reference values
(Newcombe 1998; standard chi-square / normal tables; Mann-Kendall worked examples).
All tests are two-sided unless stated. They quantify sampling uncertainty only: they do not establish causes,
and on large portfolios even tiny differences can be "significant" — effect sizes are always reported alongside.
"""
import math

Z95 = 1.959963984540054


# ---------------------------------------------------------------- distributions
def norm_sf(z: float) -> float:
    """P(Z > z) for the standard normal."""
    return 0.5 * math.erfc(z / math.sqrt(2))


def _gammainc_upper_reg(a: float, x: float) -> float:
    """Regularized upper incomplete gamma Q(a, x) (series for x < a+1, continued fraction otherwise)."""
    if x <= 0:
        return 1.0
    gln = math.lgamma(a)
    if x < a + 1:
        ap, s, d = a, 1.0 / a, 1.0 / a
        for _ in range(1000):
            ap += 1
            d *= x / ap
            s += d
            if abs(d) < abs(s) * 1e-15:
                break
        return max(0.0, 1.0 - s * math.exp(-x + a * math.log(x) - gln))
    b, c, d = x + 1 - a, 1e300, 1.0 / (x + 1 - a)
    h = d
    for i in range(1, 1000):
        an = -i * (i - a)
        b += 2
        d = an * d + b
        d = 1e-300 if abs(d) < 1e-300 else d
        c = b + an / c
        c = 1e-300 if abs(c) < 1e-300 else c
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1) < 1e-15:
            break
    return min(1.0, math.exp(-x + a * math.log(x) - gln) * h)


def chi2_sf(x: float, df: int) -> float:
    """P(X > x) for chi-square with df degrees of freedom."""
    return _gammainc_upper_reg(df / 2.0, x / 2.0)


# ---------------------------------------------------------------- proportions
def wilson(x: int, n: int, z: float = Z95):
    if n <= 0:
        return None, None
    p = x / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return max(0.0, centre - half), min(1.0, centre + half)


def two_proportions(x1: int, n1: int, x2: int, n2: int) -> dict | None:
    """Pooled two-proportion z-test of H0: p1 = p2, with Newcombe's hybrid score 95% CI for p1 - p2
    (method 10 in Newcombe 1998; better coverage than the Wald interval for small or extreme rates)."""
    if min(n1, n2) <= 0:
        return None
    p1, p2 = x1 / n1, x2 / n2
    pool = (x1 + x2) / (n1 + n2)
    se = math.sqrt(pool * (1 - pool) * (1 / n1 + 1 / n2))
    z = 0.0 if se == 0 else (p1 - p2) / se
    p = 1.0 if se == 0 else 2 * norm_sf(abs(z))
    l1, u1 = wilson(x1, n1)
    l2, u2 = wilson(x2, n2)
    d = p1 - p2
    lo = d - math.sqrt((p1 - l1) ** 2 + (u2 - p2) ** 2)
    hi = d + math.sqrt((u1 - p1) ** 2 + (p2 - l2) ** 2)
    return {"p1": p1, "p2": p2, "diff": d, "z": z, "p": p, "ci": (lo, hi)}


def chi_square_groups(groups) -> dict | None:
    """Chi-square test of homogeneity for event rates across groups: groups = [(events, n), ...] (2 x k table).
    Returns statistic, df, p, Cramér's V (effect size) and whether any expected count is < 5 (approximation warning)."""
    groups = [(e, n) for e, n in groups if n > 0]
    k = len(groups)
    if k < 2:
        return None
    E, N = sum(e for e, _ in groups), sum(n for _, n in groups)
    if E == 0 or E == N:
        return {"stat": 0.0, "df": k - 1, "p": 1.0, "cramers_v": 0.0, "small_expected": False, "k": k}
    stat, small = 0.0, False
    for e, n in groups:
        for obs, tot in ((e, E), (n - e, N - E)):
            exp = n * tot / N
            small |= exp < 5
            stat += (obs - exp) ** 2 / exp
    return {"stat": stat, "df": k - 1, "p": chi2_sf(stat, k - 1), "cramers_v": math.sqrt(stat / N), "small_expected": small, "k": k}


def benjamini_hochberg(pvals):
    """Benjamini-Hochberg adjusted p-values (q-values): controls the expected false discovery rate when many
    groups or months are compared at once. Returns a list aligned with the input."""
    m = len(pvals)
    order = sorted(range(m), key=lambda i: pvals[i])
    q = [0.0] * m
    prev = 1.0
    for rank in range(m, 0, -1):
        i = order[rank - 1]
        prev = min(prev, pvals[i] * m / rank)
        q[i] = prev
    return q


# ---------------------------------------------------------------- time series
def mann_kendall(values) -> dict | None:
    """Mann-Kendall monotonic trend test (non-parametric, no normality assumption) with tie correction and
    continuity correction, plus Sen's slope (median of pairwise slopes) as the size of the trend per period."""
    xs = [(i, float(v)) for i, v in enumerate(values) if v is not None]
    n = len(xs)
    if n < 4:
        return None
    s = 0
    slopes = []
    for a in range(n - 1):
        for b in range(a + 1, n):
            diff = xs[b][1] - xs[a][1]
            s += (diff > 0) - (diff < 0)
            slopes.append(diff / (xs[b][0] - xs[a][0]))
    ties = {}
    for _, v in xs:
        ties[v] = ties.get(v, 0) + 1
    var = (n * (n - 1) * (2 * n + 5) - sum(t * (t - 1) * (2 * t + 5) for t in ties.values())) / 18
    z = 0.0 if s == 0 or var == 0 else (s - 1) / math.sqrt(var) if s > 0 else (s + 1) / math.sqrt(var)
    slopes.sort()
    m = len(slopes)
    sen = slopes[m // 2] if m % 2 else (slopes[m // 2 - 1] + slopes[m // 2]) / 2
    return {"s": s, "z": z, "p": 2 * norm_sf(abs(z)), "n": n, "sen_slope": sen, "var": var,
            "direction": "上升" if s > 0 else "下降" if s < 0 else "無"}


def p_chart(events, ns, baseline=None):
    """Shewhart p-chart for monthly proportions with varying sample sizes: centre = pooled rate, limits = centre ±
    3·sqrt(p̄(1-p̄)/n_i). Signals (Western Electric / Nelson): a point beyond 3σ; 8 consecutive points on one side
    of the centre; 6 consecutive increases. Returns per-point limits and a list of signals."""
    pts = [(e, n) for e, n in zip(events, ns, strict=True)]
    # Phase-I baseline: the centre line is estimated on a declared reference window (e.g. after a warm-up, excluding the
    # month being judged); only points from the window start onward are evaluated for signals.
    ref = range(len(pts)) if baseline is None else range(*baseline.indices(len(pts)))
    start = ref.start if len(ref) else 0
    tot_n = sum(pts[i][1] for i in ref if pts[i][0] is not None and pts[i][1])
    tot_e = sum(pts[i][0] for i in ref if pts[i][0] is not None and pts[i][1])
    if not tot_n:
        return None
    pbar = tot_e / tot_n
    out, signals = [], []
    for i, (e, n) in enumerate(pts):
        if e is None or not n:
            out.append({"p": None, "ucl": None, "lcl": None})
            continue
        sd = math.sqrt(pbar * (1 - pbar) / n)
        p = e / n
        out.append({"p": p, "ucl": min(1.0, pbar + 3 * sd), "lcl": max(0.0, pbar - 3 * sd)})
        if i < start:
            continue
        if p > pbar + 3 * sd:
            signals.append((i, "above"))
        elif p < pbar - 3 * sd:
            signals.append((i, "below"))
    run_side, run_len, inc = 0, 0, 0
    for i, o in enumerate(out):
        if o["p"] is None or i < start:
            run_len, inc = 0, 0
            continue
        side = 1 if o["p"] > pbar else -1 if o["p"] < pbar else 0
        run_len = run_len + 1 if side == run_side and side != 0 else (1 if side else 0)
        run_side = side
        if run_len == 8:
            signals.append((i, "run_above" if side > 0 else "run_below"))
        if i and out[i - 1]["p"] is not None and o["p"] > out[i - 1]["p"]:
            inc += 1
            if inc == 5:   # 6 points, 5 consecutive increases
                signals.append((i, "trend_up"))
        else:
            inc = 0
    signals.sort(key=lambda s_: s_[0])
    return {"centre": pbar, "points": out, "signals": signals, "baseline": (start, ref.stop if len(ref) else 0)}


def fmt_p(p: float) -> str:
    if p is None:
        return "N/A"
    if p < 0.001:
        return "p < 0.001"
    return f"p = {p:.3f}"


# ---------------------------------------------------------------- exact / paired / autocorrelation-robust variants
def _log_comb(n, k):
    return math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)


def fisher_exact(x1: int, n1: int, x2: int, n2: int) -> float:
    """Two-sided Fisher exact test for a 2x2 table (sum of probabilities of tables no more likely than the observed).
    Used instead of the z-test when an expected event count is below 5."""
    k, n = x1 + x2, n1 + n2
    lo, hi = max(0, k - n2), min(k, n1)

    def lp(a):
        return _log_comb(n1, a) + _log_comb(n2, k - a) - _log_comb(n, k)
    obs = lp(x1)
    return min(1.0, sum(math.exp(lp(a)) for a in range(lo, hi + 1) if lp(a) <= obs + 1e-9))


def compare_proportions(x1: int, n1: int, x2: int, n2: int) -> dict | None:
    """z-test when every expected count is >= 5, otherwise Fisher's exact test (the z approximation is invalid then)."""
    t = two_proportions(x1, n1, x2, n2)
    if t is None:
        return None
    pool = (x1 + x2) / (n1 + n2)
    small = min(n1 * pool, n2 * pool, n1 * (1 - pool), n2 * (1 - pool)) < 5
    if small:
        t = {**t, "p": fisher_exact(x1, n1, x2, n2), "method": "Fisher 精確檢定"}
    else:
        t = {**t, "method": "兩比例 z 檢定"}
    return t


def mcnemar_exact(b: int, c: int) -> float:
    """Exact (binomial) McNemar test for paired data: b = moved in, c = moved out among the SAME units.
    H0: moving in and moving out are equally likely."""
    m = b + c
    if m == 0:
        return 1.0
    k = max(b, c)
    tail = sum(math.exp(_log_comb(m, i) + m * math.log(0.5)) for i in range(k, m + 1))
    return min(1.0, 2 * tail)


def mann_kendall_hr(values) -> dict | None:
    """Mann-Kendall with the Hamed & Rao (1998) variance correction for serial correlation: autocorrelations of the
    ranks of the detrended series that are significant at 5% inflate Var(S). Monthly portfolio rates are autocorrelated
    (largely the same accounts every month), so the plain test is too optimistic."""
    base = mann_kendall(values)
    if base is None:
        return None
    xs = [(i, float(v)) for i, v in enumerate(values) if v is not None]
    n = len(xs)
    det = [v - base["sen_slope"] * i for i, v in xs]
    order = sorted(range(n), key=lambda j: det[j])
    ranks = [0.0] * n
    for r, j in enumerate(order, start=1):
        ranks[j] = float(r)
    mean = sum(ranks) / n
    den = sum((r - mean) ** 2 for r in ranks)
    factor = 1.0
    bound = Z95 / math.sqrt(n)
    for k in range(1, n - 2):
        rho = sum((ranks[t] - mean) * (ranks[t + k] - mean) for t in range(n - k)) / den if den else 0.0
        if abs(rho) > bound:
            factor += 2 / (n * (n - 1) * (n - 2)) * (n - k) * (n - k - 1) * (n - k - 2) * rho
    factor = max(factor, 1e-9)
    s = base["s"]
    var = base["var"] * factor
    z = 0.0 if s == 0 or var <= 0 else ((s - 1) if s > 0 else (s + 1)) / math.sqrt(var)
    return {**base, "z": z, "p": 2 * norm_sf(abs(z)), "var": var, "factor": factor, "method": "Mann-Kendall（Hamed-Rao 自我相關校正）"}
