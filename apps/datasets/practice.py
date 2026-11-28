"""Turn a synthetic v1 dataset (4 CSVs) into an 'interviewer-style' single-table CSV (synthetic only).
Used for practice files and for the field-mapping round-trip test."""
import csv
from datetime import date

PROD = {"PERSONAL_LOAN": "信貸", "CREDIT_CARD": "信用卡", "MORTGAGE": "房貸"}
STATE = {"OPEN": "正常", "CLOSED": "結清", "CHARGED_OFF": "轉銷"}
RTYPE = {"FIXED": "固定", "FLOATING": "機動", "UNKNOWN": ""}
HEADERS = ["分行代碼", "客戶編號", "貸款編號", "產品", "撥款日", "資料月份", "本金餘額", "逾期天數", "帳戶狀態", "核貸金額", "年利率",
           "利率型態", "期數", "剩餘期數", "本期應繳", "本期實繳", "首期到期日", "擔保品估值", "月收入", "每月應償債額",
           "無擔保債務餘額", "信用卡額度"]


def _read(p):
    with open(p, encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


SURNAMES = "陳林黃張李王吳劉蔡楊許鄭謝郭洪曾邱廖賴周"
GIVEN = "怡君雅婷家豪志明淑芬冠宇佳穎俊傑美玲宗翰欣怡承恩"


def fake_person(rnd):
    """FAKE personal fields for testing data-minimisation (random; not real people)."""
    name = rnd.choice(SURNAMES) + rnd.choice(GIVEN) + rnd.choice(GIVEN)
    email = f"user{rnd.randint(10000, 99999)}@example.com"
    phone = "09" + "".join(str(rnd.randint(0, 9)) for _ in range(8))
    nid = rnd.choice("ABCDEFGHJKLMNPQRSTUVXYWZIO") + rnd.choice("12") + "".join(str(rnd.randint(0, 9)) for _ in range(8))
    return name, email, phone, nid


def to_external(paths, out_path, style="clean", extra_rows=None, pii=False, fake_personal=False):
    loans = {r["loan_key"]: r for r in _read(paths["loans"])}
    csnap = {(r["customer_key"], r["snapshot_month_end"]): r for r in _read(paths["customer_monthly_snapshots"])}
    snaps = _read(paths["monthly_snapshots"])
    messy = style == "messy"

    def d(v, first_day=False):
        if not v:
            return ""
        x = date.fromisoformat(v)
        if first_day:
            x = x.replace(day=1)
        return f"{x.year}/{x.month}/{x.day}" if messy else x.isoformat()

    def amt(v):
        if not v:
            return ""
        return f"{float(v):,.2f}" if messy else v

    def rate(v):
        if not v:
            return ""
        return f"{float(v) * 100:.4f}".rstrip("0").rstrip(".") if messy else v

    rows = []
    for s in snaps:
        ln = loans[s["loan_key"]]
        c = csnap.get((ln["customer_key"], s["snapshot_month_end"]), {})
        cust = "CUST" + ln["customer_key"][5:]
        loan = "LN" + s["loan_key"][5:]
        rows.append([f"B{int(ln['loan_key'][5:]) % 37:03d}", cust, loan, PROD[ln["product"]], d(ln["origination_date"]),
                     d(s["snapshot_month_end"], first_day=messy), amt(s["principal_balance"]), s["dpd"], STATE[s["account_state"]],
                     amt(ln["original_amount"]), rate(s["current_annual_rate"]), RTYPE[ln["rate_type"]], ln["term_months"],
                     s["remaining_term_months"], amt(s["amount_due"]), amt(s["amount_paid"]), d(s["first_due_date"]),
                     amt(ln["collateral_value"]), amt(c.get("verified_monthly_income", "")), amt(c.get("monthly_debt_payment", "")),
                     amt(c.get("unsecured_balance", "")), amt(ln["original_amount"]) if ln["product"] == "CREDIT_CARD" else ""])
    hdr = list(HEADERS)
    if fake_personal:
        import random
        rnd = random.Random(20261129)  # nosec B311 - reproducible FAKE test data, not security-relevant
        people = {}
        hdr = hdr[:3] + ["客戶姓名", "Email", "手機", "身分證字號"] + hdr[3:] + ["備註"]
        for i, r in enumerate(rows):
            p = people.setdefault(r[1], fake_person(rnd))
            note = f"請改撥 {p[2]}" if i % 50 == 0 else ("已電聯" if i % 7 == 0 else "")
            rows[i] = r[:3] + list(p) + r[3:] + [note]
    if pii:
        hdr.insert(1, "身分證字號")
        for i, r in enumerate(rows):
            r.insert(1, f"A{1 if i % 2 else 2}{(i * 7919) % 10**8:08d}")   # FAKE national-ID-shaped values (format test only)
    rows.extend(extra_rows or [])
    with open(out_path, "w", newline="", encoding="cp950" if messy else "utf-8-sig") as fh:
        w = csv.writer(fh, lineterminator="\r\n")
        w.writerow(hdr)
        w.writerows(rows)
    return out_path


def messy_bad_rows():
    """Five deliberately invalid rows for practising error explanations."""
    base = ["B001", "CUST999001", "LN999001", "信貸", "2025/12/15", "2026/1/1", "50,000.00", "0", "正常", "100,000.00", "3.5", "固定",
            "36", "30", "3,000.00", "3,000.00", "2026/1/15", "", "45,000.00", "8,000.00", "120,000.00", ""]
    bad = []
    for col, val in [(6, "-1,000.00"), (5, "2026/13/1"), (3, "車貸"), (7, "abc"), (2, "")]:
        r = list(base)
        r[2] = r[2] + str(col) if col != 2 else ""
        r[col] = val
        bad.append(r)
    return bad
