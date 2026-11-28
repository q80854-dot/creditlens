#!/usr/bin/env python
"""Create interviewer-style practice files in docs/practice/ (all SYNTHETIC; seed 2026)."""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django  # noqa: E402

django.setup()
from apps.datasets.practice import messy_bad_rows, to_external  # noqa: E402
from apps.datasets.synthetic import generate  # noqa: E402

out = ROOT / "docs" / "practice"
out.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory() as t:
    paths = generate(Path(t), n_customers=800, extra_loans=160, seed=2026, n_months=12)
    to_external(paths, out / "practice_1_clean_utf8.csv", "clean")
    to_external(paths, out / "practice_2_messy_big5.csv", "messy", extra_rows=messy_bad_rows())
    to_external(paths, out / "practice_3_contains_id_numbers.csv", "clean", pii=True)
with tempfile.TemporaryDirectory() as t:
    paths = generate(Path(t), n_customers=1500, extra_loans=300, seed=20261129, n_months=12)
    to_external(paths, out / "practice_4_fake_personal_fields.csv", "clean", fake_personal=True)
for p in sorted(out.glob("*.csv")):
    print(p.name, p.stat().st_size // 1024, "KiB")
