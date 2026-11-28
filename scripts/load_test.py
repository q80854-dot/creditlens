#!/usr/bin/env python
"""SEC18 loopback load + rate-limit test (authorized local server only). Prepares its own workspace,
10k-customer synthetic dataset and 5 analyst users in the TEST database, then drives the running server
(LOAD_BASE, default http://127.0.0.1:8001) over HTTP. Passwords are random and kept in memory only."""
import json
import os
import platform
import secrets
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings_test")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import django  # noqa: E402

django.setup()
from django.conf import settings  # noqa: E402

import http_client  # noqa: E402
from apps.accounts.models import Membership, Role, User, Workspace  # noqa: E402
from apps.datasets.importer import import_directory  # noqa: E402
from apps.datasets.synthetic import generate  # noqa: E402

http_client.BASE = os.environ.get("LOAD_BASE", "http://127.0.0.1:8001")
PAGES = ["/portfolio", "/analytics/vintage", "/analytics/roll-rate", "/analytics/segments?dimension=income_band",
         "/analytics/stress?income_shock=20&rate_shock=200", "/api/v1/portfolio", "/alerts"]


def p95(xs):
    xs = sorted(xs)
    return round(xs[int(0.95 * (len(xs) - 1))], 1) if xs else None


def login(username, password):
    c = http_client.Client()
    st, h, _ = c.post("/login", {"username": username, "password": password})
    if h.get("Location") != "/workspaces":
        raise RuntimeError(f"login failed: {st}")
    c.select_ws()
    return c


def main():
    ws = Workspace.objects.create(name=f"load-{int(time.time())}")
    with tempfile.TemporaryDirectory(dir=settings.STAGING_DIR) as tmp:
        import_directory(ws.pk, "load-10k", generate(Path(tmp), n_customers=10_000, extra_loans=2_000, seed=42), "load-harness", seed=42)
    creds = []
    for i in range(7):
        pw = secrets.token_urlsafe(18)
        u = User.objects.create_user(f"load_{ws.pk.hex[:6]}_{i}", pw)
        Membership.objects.create(user=u, workspace=ws, role=Role.ANALYST)
        creds.append((u.username, pw))
    res = {"server": http_client.BASE, "env": {"os": platform.platform(), "cpus": os.cpu_count(), "workers": 3, "dataset": "10k customers seed=42"}}
    # 1) single user sequential (warm)
    c = login(*creds[0])
    lat = {}
    for page in PAGES:
        c.req("GET", page)  # warm
        xs = []
        for _ in range(6):
            t = time.monotonic()
            st, _, _ = c.req("GET", page)
            xs.append((time.monotonic() - t) * 1000)
            if st != 200:
                raise RuntimeError(f"{page} -> {st}")
        lat[page] = {"p50_ms": round(statistics.median(xs), 1), "p95_ms": p95(xs)}
    res["single_user_warm"] = lat
    # 2) 5 concurrent analysts
    out, errs = [], []

    def worker(cred):
        cl = login(*cred)
        for k in range(8):
            page = PAGES[k % len(PAGES)]
            t = time.monotonic()
            st, _, _ = cl.req("GET", page)
            out.append((time.monotonic() - t) * 1000)
            if st >= 500 or st not in (200,):
                errs.append(st)
    threads = [threading.Thread(target=worker, args=(cr,)) for cr in creds[1:6]]
    t0 = time.monotonic()
    [t.start() for t in threads]
    [t.join() for t in threads]
    res["concurrent_5_users"] = {"requests": len(out), "p50_ms": round(statistics.median(out), 1), "p95_ms": p95(out),
                                 "max_ms": round(max(out), 1), "non_200": errs, "wall_s": round(time.monotonic() - t0, 1)}
    # 3) per-user read rate limit (60/min) — fresh user with an unused budget
    c = login(*creds[6])
    codes = [c.req("GET", "/api/v1/sql/templates")[0] for _ in range(75)]
    retry = c.req("GET", "/api/v1/sql/templates")[1].get("Retry-After")
    res["read_rate_limit"] = {"sent": 75, "ok_200": codes.count(200), "limited_429": codes.count(429), "first_429_at": codes.index(429) + 1 if 429 in codes else None,
                              "retry_after": retry, "other": sorted(set(codes) - {200, 429})}
    # 4) brute force on one account
    target = creds[5][0]
    bf = []
    for _ in range(30):
        st, _, _ = http_client.Client().post("/login", {"username": target, "password": "wrong-" + secrets.token_hex(6)})
        bf.append(st)
    st, _, _ = http_client.Client().post("/login", {"username": target, "password": creds[5][1]})
    res["brute_force"] = {"attempts": 30, "rejected_400": bf.count(400), "throttled_429": bf.count(429),
                          "correct_password_during_block": st, "first_429_at": bf.index(429) + 1 if 429 in bf else None}
    try:
        import resource
        res["harness_maxrss_mib"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    except (ImportError, OSError):
        res["harness_maxrss_mib"] = None
    gate = (res["concurrent_5_users"]["p95_ms"] < 5000 and not errs and res["read_rate_limit"]["first_429_at"] == 61
            and res["brute_force"]["correct_password_during_block"] == 429 and max(v["p95_ms"] for v in lat.values()) < 3000)
    res["status"] = "PASS" if gate else "FAIL"
    (ROOT / "artifacts" / "benchmarks" / "load_test.json").write_text(json.dumps(res, indent=1, ensure_ascii=False))
    print(json.dumps(res, ensure_ascii=False))
    return 0 if gate else 1


if __name__ == "__main__":
    sys.exit(main())
