#!/usr/bin/env python
"""P1 offline research benchmark — UCI "Default of Credit Card Clients" (Taiwan, 2005; CC BY 4.0).

Historical cross-sectional benchmark ONLY. Not trained on / applied to CreditLens portfolio data, not a credit
decision model, outputs aggregate metrics only (no per-customer scores). Run:
    .venv-research/bin/python -I research/uci_default/run.py data/raw/uci/uci_350.zip
"""
import hashlib
import io
import json
import platform
import subprocess  # nosec B404 - git rev-parse only
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import sklearn
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, log_loss, roc_auc_score, roc_curve
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parents[2]
EXPECTED_SHA256 = "56c885f84457f6680f8438f02bfcdac9579323d8a94465ee5f26e32baa727602"  # recorded at first download 2026-11-28 (UCI publishes no checksum)
SEED = 42
EXCLUDED = ["ID", "SEX", "EDUCATION", "MARRIAGE", "AGE"]          # identifier + sensitive/proxy attributes (spec §6)
LABEL = "default payment next month"
MAX_ENTRY_BYTES = 20 * 2**20


def load(zip_path: Path) -> pd.DataFrame:
    raw = zip_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != EXPECTED_SHA256:
        sys.exit(f"checksum mismatch ({digest}); refusing to use the file")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        infos = z.infolist()
        if len(infos) != 1 or "/" in infos[0].filename or ".." in infos[0].filename or not infos[0].filename.endswith(".xls"):
            sys.exit("unexpected archive layout")
        if infos[0].file_size > MAX_ENTRY_BYTES or infos[0].file_size > 20 * max(infos[0].compress_size, 1):
            sys.exit("archive entry too large / suspicious compression ratio")
        data = z.read(infos[0])                                   # in memory only, never extracted to disk
    df = pd.read_excel(io.BytesIO(data), header=1, engine="xlrd")  # legacy XLS: research-only path (spec §4.1)
    return df, digest


def ks_stat(y, p):
    fpr, tpr, _ = roc_curve(y, p)
    return float(np.max(tpr - fpr))


def calib(y, p, bins=10):
    q = np.quantile(p, np.linspace(0, 1, bins + 1))
    idx = np.clip(np.searchsorted(q, p, side="right") - 1, 0, bins - 1)
    out = []
    for b in range(bins):
        m = idx == b
        out.append({"bin": b + 1, "n": int(m.sum()), "mean_pred": round(float(p[m].mean()), 4), "observed": round(float(y[m].mean()), 4)})
    return out


def lift_top(y, p, frac=0.1):
    k = int(len(p) * frac)
    top = np.argsort(-p)[:k]
    return float(y[top].mean() / y.mean())


def bootstrap_auc(y, p, n=1000, seed=SEED):
    rng = np.random.default_rng(seed)
    vals = []
    for _ in range(n):
        i = rng.integers(0, len(y), len(y))
        if y[i].min() != y[i].max():
            vals.append(roc_auc_score(y[i], p[i]))
    return [round(float(np.percentile(vals, 2.5)), 4), round(float(np.percentile(vals, 97.5)), 4)]


def main(zip_path):
    df, digest = load(Path(zip_path))
    df = df.rename(columns={"PAY_0": "PAY_1"}) if "PAY_0" in df.columns else df
    if LABEL not in df.columns:
        sys.exit("label column missing")
    y = df[LABEL].astype(int).to_numpy()
    X = df.drop(columns=[c for c in EXCLUDED if c in df.columns] + [LABEL])
    features = list(X.columns)
    if set(EXCLUDED) & set(features) or LABEL in features:   # explicit check (asserts vanish under python -O)
        sys.exit("sensitive/identifier column or label leaked into features")
    X_tmp, X_test, y_tmp, y_test = train_test_split(X, y, test_size=0.2, stratify=y, random_state=SEED)
    X_train, X_val, y_train, y_val = train_test_split(X_tmp, y_tmp, test_size=0.25, stratify=y_tmp, random_state=SEED)  # 60/20/20
    search = []
    best = None
    for C in [0.001, 0.01, 0.1, 1.0, 10.0]:
        pipe = Pipeline([("impute", SimpleImputer(strategy="median")), ("scale", StandardScaler()),
                         ("lr", LogisticRegression(C=C, max_iter=2000, random_state=SEED))])
        pipe.fit(X_train, y_train)                                  # preprocessing fitted on TRAIN only
        auc = roc_auc_score(y_val, pipe.predict_proba(X_val)[:, 1])
        search.append({"C": C, "val_roc_auc": round(float(auc), 4)})
        if best is None or auc > best[0]:
            best = (auc, C, pipe)
    _, C, model = best
    p = model.predict_proba(X_test)[:, 1]                           # test set evaluated ONCE with the chosen C
    prev_train = float(y_train.mean())
    base = np.full_like(p, prev_train)
    coefs = dict(zip(features, model.named_steps["lr"].coef_[0].round(4).tolist(), strict=True))
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=ROOT).stdout.strip()  # nosec
    res = {
        "dataset": {"name": "UCI Default of Credit Card Clients (id 350)", "url": "https://archive.ics.uci.edu/dataset/350/default+of+credit+card+clients",
                    "license": "CC BY 4.0", "attribution": "Yeh, I-C. (2009). Default of Credit Card Clients [Dataset]. UCI Machine Learning Repository. https://doi.org/10.24432/C55S3H",
                    "period": "Taiwan, 2005 (single cross-section)", "sha256_zip": digest, "rows": int(len(df)),
                    "label": LABEL, "prevalence_all": round(float(y.mean()), 4)},
        "design": {"split": "stratified 60/20/20 train/validation/test", "seed": SEED, "rows_train_val_test": [len(y_train), len(y_val), len(y_test)],
                   "excluded_columns": EXCLUDED, "features": features, "pipeline": "median impute -> standard scale -> logistic regression (L2)",
                   "hyperparameter_search_on_validation": search, "chosen_C": C,
                   "no_time_split_reason": "single observation period; cross-period or bank-specific generalisation cannot be validated"},
        "test_metrics": {"roc_auc": round(float(roc_auc_score(y_test, p)), 4), "roc_auc_bootstrap_95ci": bootstrap_auc(y_test, p),
                         "pr_auc": round(float(average_precision_score(y_test, p)), 4), "brier": round(float(brier_score_loss(y_test, p)), 4),
                         "log_loss": round(float(log_loss(y_test, p)), 4), "ks": round(ks_stat(y_test, p), 4),
                         "lift_top_decile": round(lift_top(y_test, p), 3), "prevalence_test": round(float(y_test.mean()), 4)},
        "baseline_base_rate": {"roc_auc": 0.5, "pr_auc": round(float(y_test.mean()), 4), "brier": round(float(brier_score_loss(y_test, base)), 4),
                               "log_loss": round(float(log_loss(y_test, base)), 4)},
        "calibration_deciles": calib(y_test, p),
        "standardized_coefficients": coefs,
        "limitations": ["historical 2005 Taiwan credit-card data; not representative of any current bank portfolio",
                        "calibration is poor in the lowest-score decile (see calibration table): "
                        "predicted probabilities must not be read as default probabilities without recalibration",
                        "association, not causation; coefficients are not individual explanations",
                        "no fairness evaluation (sensitive attributes deliberately excluded; formal governance required)",
                        "not a credit decision tool; no individual scores are stored or displayed"],
        "environment": {"python": platform.python_version(), "sklearn": sklearn.__version__, "pandas": pd.__version__, "commit": commit,
                        "executed_at": datetime.now(timezone.utc).isoformat(timespec="seconds")},
    }
    out = ROOT / "research" / "results" / "uci_logreg.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(res, indent=1, ensure_ascii=False))
    print(json.dumps({k: res[k] for k in ("test_metrics", "baseline_base_rate")}, ensure_ascii=False))
    print("chosen C", C, "features", len(features))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "data/raw/uci/uci_350.zip"))
