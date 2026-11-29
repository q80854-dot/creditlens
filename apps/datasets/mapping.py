"""External single-table import with explicit field mapping (spec F02 「欄位映射」).

Input: ONE CSV where each row is one loan at one month-end (the common shape of ad-hoc test files).
The analyst maps source columns to CreditLens fields; the file is converted into the four v1 schema files and
then goes through the SAME validation + atomic publish pipeline as every other import.

Safety rules:
- whole-file PII scan BEFORE anything else: any cell that looks like real personal data rejects the whole file
  (nothing stored, temp file deleted, no value echoed);
- columns whose HEADER looks like personal data (name / national ID / phone / address / e-mail / birthday /
  account or card number) can never be mapped and are dropped;
- source customer / loan identifiers are replaced by synthetic keys (SYN-C… / SYN-L…) in order of first
  appearance; the correspondence lives only in memory during conversion and is never stored;
- every transformation (date format, month-end alignment, thousand separators, defaults, value maps,
  excluded rows) is recorded on the import job and shown to the user — nothing is changed silently;
- the uploaded file is kept in the isolated staging dir for at most 1 hour and deleted after conversion.
"""
import csv
import io
import os
import re
import time
import unicodedata
import uuid
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.conf import settings

from .importer import ImportRejected, _has_control, _sniff
from .schemas import header

TTL_SECONDS = 3600
ENCODINGS = {"utf-8-sig": "UTF-8（含／不含 BOM）", "cp950": "Big5（Excel 繁體中文預設「CSV（逗號分隔）」）"}
DATE_FORMATS = {"%Y-%m-%d": "2026-01-31", "%Y/%m/%d": "2026/1/31", "%Y%m%d": "20260131", "%Y-%m": "2026-01（僅年月）",
                "%Y/%m": "2026/1（僅年月）"}
PII_HEADER = re.compile(r"(姓名|名字|客戶名稱|戶名|聯絡人|身分證|身份證|居留證|證號|護照|統一編號|統編|電話|手機|行動|市話|聯絡方式|住址|地址|"
                        r"電子郵件|郵件|信箱|e-?mail|生日|出生|帳號|卡號|"
                        r"\bname\b|full_?name|first_?name|last_?name|phone|mobile|\btel\b|address|birth|dob|ssn|national_?id|passport|"
                        r"account_?no|card_?no)", re.I)
# Content detection also finds identifiers EMBEDDED in free text (e.g. a phone number inside a remark), which the
# anchored strict-import patterns would miss (found by an end-to-end test with fake data).
_B, _E = r"(?<![A-Za-z0-9])", r"(?![A-Za-z0-9])"
PII_VALUE = re.compile("|".join([
    _B + r"09\d{8}" + _E, _B + r"09\d{2}-\d{3}-\d{3}" + _E,        # mobile, also embedded in free text
    r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",                # e-mail
    _B + r"[A-Z][A-D89]\d{8}" + _E,                                   # resident certificate formats
    _B + r"\d{3,4}-\d{6,8}" + _E,                                     # landline / account-like
]))
_NID = re.compile(_B + r"([A-Z])([12]\d{8})" + _E)
_NID_CODE = dict(zip("ABCDEFGHJKLMNPQRSTUVXYWZIO", range(10, 36), strict=True))


def _valid_national_id(letter: str, digits: str) -> bool:
    """Taiwan national ID checksum: real IDs always pass, so requiring it removes false positives on ordinary
    codes such as L100000001 while still catching genuine identifiers."""
    code = _NID_CODE[letter]
    total = code // 10 + (code % 10) * 9 + sum(int(d) * w for d, w in zip(digits[:8], range(8, 0, -1), strict=True)) + int(digits[8])
    return total % 10 == 0


def looks_personal(v: str) -> bool:
    v = v.strip()
    if PII_VALUE.search(v):
        return True
    return any(_valid_national_id(m.group(1), m.group(2)) for m in _NID.finditer(v))

FIELDS = [
    # key, label, required, kind
    ("customer_id", "客戶編號（將轉為合成代號）", True, "key"),
    ("loan_id", "貸款／帳戶編號（將轉為合成代號）", True, "key"),
    ("product", "產品別", True, "enum"),
    ("origination_date", "撥款日", True, "date"),
    ("snapshot_month", "資料月份（快照日）", True, "date"),
    ("principal_balance", "本金餘額（TWD）", True, "amount"),
    ("dpd", "逾期天數（空白 = 缺漏）", True, "int"),
    ("account_state", "帳戶狀態", False, "enum"),
    ("original_amount", "原始核貸金額／額度", False, "amount"),
    ("annual_rate", "年利率", False, "rate"),
    ("rate_type", "利率型態（固定／機動）", False, "enum"),
    ("term_months", "期數（月）", False, "int"),
    ("remaining_term_months", "剩餘期數（月）", False, "int"),
    ("amount_due", "本期應繳", False, "amount"),
    ("amount_paid", "本期實繳", False, "amount"),
    ("first_due_date", "首期到期日", False, "date"),
    ("collateral_value", "擔保品估值", False, "amount"),
    ("monthly_income", "客戶經確認月收入", False, "amount"),
    ("monthly_debt_payment", "客戶每月應償債額", False, "amount"),
    ("unsecured_balance", "客戶無擔保債務餘額", False, "amount"),
    ("card_limit", "信用卡額度", False, "amount"),
]
FIELD_KEYS = [f[0] for f in FIELDS]
# What each field is used for, in plain words (shown next to the mapping selector)
FIELD_USE = {
    "customer_id": "用來把同一位客戶的多筆貸款歸在一起；匯入後換成 SYN-C 代號。",
    "loan_id": "用來把同一筆貸款不同月份的資料串起來；換成 SYN-L 代號。",
    "product": "區分信用卡、房貸、個人信貸，各產品分開計算。",
    "origination_date": "決定屬於哪個撥款批次（Vintage、首期逾期）。",
    "snapshot_month": "這一列是哪個月底的狀態。",
    "principal_balance": "在外放款金額與金額加權逾期率。",
    "dpd": "判斷是否逾期；空白會列為「未知」，不當成正常。",
    "account_state": "正常／結清／轉銷；沒提供則視為正常（會記錄）。",
    "original_amount": "撥款金額；沒提供則用第一個月本金代入（會記錄）。",
    "annual_rate": "壓力測試計算升息後的月付金。",
    "rate_type": "只有機動利率會套用升息情境。",
    "term_months": "壓力測試的月付金計算。",
    "remaining_term_months": "壓力測試的月付金計算。",
    "amount_due": "保留欄位，目前不用於指標。",
    "amount_paid": "保留欄位，目前不用於指標。",
    "first_due_date": "首期逾期分析的起點。",
    "collateral_value": "房貸 LTV（貸款成數）。",
    "monthly_income": "DBR 與償債比的分母；沒有則顯示 N/A。",
    "monthly_debt_payment": "償債比的分子。",
    "unsecured_balance": "DBR 的分子。",
    "card_limit": "信用卡額度使用率。",
}
DEFAULT_VALUE_MAPS = {
    "product": {"PERSONAL_LOAN": "信貸,個人信貸,信用貸款,個貸,PL,PERSONAL_LOAN",
                "CREDIT_CARD": "信用卡,卡,CC,CARD,CREDIT_CARD", "MORTGAGE": "房貸,房屋貸款,購屋貸款,MTG,MORTGAGE"},
    "account_state": {"OPEN": "正常,繳款中,有效,未結清,OPEN,ACTIVE", "CLOSED": "結清,已結清,清償,CLOSED,PAID_OFF",
                      "CHARGED_OFF": "轉銷,呆帳,轉呆,CHARGED_OFF,WRITE_OFF"},
    "rate_type": {"FIXED": "固定,FIXED", "FLOATING": "機動,浮動,指數型,FLOATING,VARIABLE"},
}


class MappingError(Exception):
    pass


# ---------------------------------------------------------------- temp file handling
def _tmp_path(token: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}", token or ""):
        raise MappingError("BAD_TOKEN")
    return Path(settings.STAGING_DIR) / f"map-{token}.upload"


def purge_expired(now=None) -> int:
    now = now or time.time()
    n = 0
    for p in Path(settings.STAGING_DIR).glob("map-*.upload"):
        try:
            if now - p.stat().st_mtime > TTL_SECONDS:
                p.unlink()
                n += 1
        except FileNotFoundError:
            pass
    return n


def save_upload(fileobj, size: int) -> str:
    if size > settings.IMPORT_MAX_FILE_BYTES:
        raise ImportRejected("FILE_TOO_LARGE", status=413)
    if size == 0:
        raise ImportRejected("EMPTY_FILE")
    token = uuid.uuid4().hex
    p = _tmp_path(token)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as out:
        for chunk in iter(lambda: fileobj.read(1 << 16), b""):
            out.write(chunk)
    return token


def discard(token: str) -> None:
    try:
        _tmp_path(token).unlink()
    except (FileNotFoundError, MappingError):
        pass


def alive(token: str) -> bool:
    """Cheap check that the temp upload still exists and is within its TTL (no parsing)."""
    try:
        p = _tmp_path(token)
    except Exception:   # noqa: BLE001 - invalid token format
        return False
    return p.exists() and time.time() - p.stat().st_mtime <= TTL_SECONDS


def _read_text(token: str, encoding: str) -> str:
    if encoding not in ENCODINGS:
        raise ImportRejected("UNSUPPORTED_ENCODING")
    p = _tmp_path(token)
    if not p.exists() or time.time() - p.stat().st_mtime > TTL_SECONDS:
        discard(token)
        raise ImportRejected("UPLOAD_EXPIRED", status=404)
    raw = p.read_bytes()
    _sniff(raw[:4096])
    try:
        return raw.decode(encoding, errors="strict")
    except UnicodeDecodeError:
        raise ImportRejected("INVALID_ENCODING_" + ("UTF8" if encoding.startswith("utf") else "BIG5")) from None


def _rows(text: str):
    try:
        reader = csv.reader(io.StringIO(text, newline=""), strict=True)
        hdr = next(reader)
        rows = list(reader)
    except StopIteration:
        raise ImportRejected("EMPTY_FILE") from None
    except csv.Error:
        raise ImportRejected("MALFORMED_CSV") from None
    hdr = [unicodedata.normalize("NFC", h).strip() for h in hdr]
    if not hdr or any(not h or len(h) > 64 or _has_control(h) for h in hdr):
        raise ImportRejected("INVALID_HEADER")
    if len(set(hdr)) != len(hdr):
        raise ImportRejected("DUPLICATE_HEADER")
    if len(rows) > settings.IMPORT_MAX_ROWS:
        raise ImportRejected("TOO_MANY_ROWS", status=413)
    return hdr, rows


def _pii_scan(rows):
    """Defensive check after stripping: no PII-pattern value may remain anywhere."""
    for i, row in enumerate(rows, start=2):
        for v in row:
            if looks_personal(v):
                raise ImportRejected("PII_SUSPECTED", [{"row": i, "column": "*", "code": "PII_SUSPECTED"}])


def strip_pii(token: str, encoding: str) -> list:
    """Data minimisation at upload time (ADR-015). Columns whose HEADER looks like personal data, or whose CONTENT
    matches a personal-data pattern, are removed and the temp file is rewritten (UTF-8) without them, so personal
    data never persists beyond this request. Malformed rows (wrong column count) cannot be split safely: their
    content is discarded and they are kept only as an empty marker so validation still reports them by row number.
    Returns [{"name": header, "reason": "欄位名稱" | "內容樣式"}] (header names only, never values)."""
    text = _read_text(token, encoding)
    hdr, rows = _rows(text)
    if any(looks_personal(h) for h in hdr):
        # A header cell with a personal-data pattern means the first row is data (file without header row) or the header
        # itself carries personal data. Header names are shown and stored in the conversion notes, so reject outright.
        discard(token)
        raise ImportRejected("PII_IN_HEADER")
    removed = {}
    shown = {}
    for j, h in enumerate(hdr):
        mt = PII_HEADER.search(h)
        if mt:
            removed[j] = "欄位名稱"
            shown[j] = f"{mt.group(0)}類欄位"   # never the raw header (it may itself contain a name, e.g. 王小明電話)
    for r in rows:
        if len(r) != len(hdr):
            continue
        for j, v in enumerate(r):
            if j not in removed and v and looks_personal(v):
                removed[j] = "內容樣式"
    keep = [j for j in range(len(hdr)) if j not in removed]
    if not keep:
        discard(token)
        raise ImportRejected("NO_NON_PERSONAL_COLUMNS")
    p = _tmp_path(token)
    tmp = p.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow([hdr[j] for j in keep])
        for r in rows:
            w.writerow([r[j] for j in keep] if len(r) == len(hdr) else [""])   # malformed: content dropped, row kept as marker
    os.replace(tmp, p)
    return [{"name": shown.get(j, hdr[j]), "reason": removed[j]} for j in sorted(removed)]


def inspect(token: str, encoding: str) -> dict:
    """Header-level profile for the mapping form. Values are NOT echoed, except the distinct labels of
    short categorical columns (<= 20 distinct values, each <= 20 chars, non-numeric, PII-pattern-free)."""
    text = _read_text(token, encoding)
    hdr, rows = _rows(text)
    _pii_scan(rows)
    cols = []
    for j, h in enumerate(hdr):
        vals = [r[j].strip() for r in rows if j < len(r)]
        nonblank = [v for v in vals if v]
        distinct = sorted(set(nonblank))
        numeric = sum(1 for v in nonblank[:500] if re.fullmatch(r"-?[\d,]+(\.\d+)?%?", v))
        datey = sum(1 for v in nonblank[:500] if re.fullmatch(r"\d{4}[-/]\d{1,2}([-/]\d{1,2})?|\d{8}", v))
        sample = nonblank[:500] or [""]
        kind = "日期" if datey > len(sample) * 0.8 else ("數值" if numeric > len(sample) * 0.8 else "文字")
        labels = distinct if (kind == "文字" and 0 < len(distinct) <= 20 and all(len(x) <= 20 for x in distinct)) else None
        cols.append({"name": h, "kind": kind, "blank": len(vals) - len(nonblank), "distinct": len(distinct),
                     "labels": labels, "pii_header": False})   # PII columns were already stripped at upload
    return {"columns": cols, "rows": len(rows), "suggest": suggest(hdr)}


SYNONYMS = {
    "customer_id": ["客戶編號", "客戶代號", "客戶id", "customer_id", "cust_id", "customer", "客戶"],
    "loan_id": ["貸款編號", "帳戶編號", "放款編號", "契約編號", "loan_id", "account_id", "loan"],
    "product": ["產品", "產品別", "商品", "product", "product_type"],
    "origination_date": ["撥款日", "撥貸日", "核撥日", "開戶日", "origination_date", "open_date", "orig_date"],
    "snapshot_month": ["資料月份", "資料日期", "快照日", "觀察月", "月份", "snapshot_month", "as_of", "month", "snapshot_date"],
    "principal_balance": ["本金餘額", "放款餘額", "餘額", "principal_balance", "balance", "outstanding"],
    "dpd": ["逾期天數", "dpd", "days_past_due", "逾期日數"],
    "account_state": ["帳戶狀態", "狀態", "status", "account_state", "state"],
    "original_amount": ["核貸金額", "原始金額", "撥款金額", "額度", "original_amount", "loan_amount", "limit_amount"],
    "annual_rate": ["年利率", "利率", "annual_rate", "interest_rate", "rate"],
    "rate_type": ["利率型態", "利率類型", "rate_type"],
    "term_months": ["期數", "貸款期數", "term_months", "term"],
    "remaining_term_months": ["剩餘期數", "remaining_term_months", "remaining_term"],
    "amount_due": ["本期應繳", "應繳金額", "amount_due"],
    "amount_paid": ["本期實繳", "實繳金額", "amount_paid"],
    "first_due_date": ["首期到期日", "首期應繳日", "first_due_date"],
    "collateral_value": ["擔保品估值", "鑑價", "估值", "collateral_value"],
    "monthly_income": ["月收入", "經確認月收入", "monthly_income", "income"],
    "monthly_debt_payment": ["每月應償債額", "月付總額", "monthly_debt_payment", "debt_payment"],
    "unsecured_balance": ["無擔保債務餘額", "無擔保餘額", "unsecured_balance"],
    "card_limit": ["信用卡額度", "卡片額度", "card_limit"],
}


def suggest(hdr):
    out = {}
    low = {h.lower().replace(" ", ""): h for h in hdr if not PII_HEADER.search(h)}
    for f, names in SYNONYMS.items():
        for n in names:
            if n.lower() in low:
                out[f] = low[n.lower()]
                break
    return out


# ---------------------------------------------------------------- auto-detection (suggestions only; the user confirms)
def detect_encoding(token: str) -> str:
    """UTF-8 first (strict); otherwise Big5/CP950 (Excel's default for Traditional Chinese). Never guesses beyond these."""
    p = _tmp_path(token)
    if not p.exists():
        raise ImportRejected("UPLOAD_EXPIRED", status=404)
    raw = p.read_bytes()
    for enc in ("utf-8-sig", "cp950"):
        try:
            raw.decode(enc, errors="strict")
            return enc
        except UnicodeDecodeError:
            continue
    raise ImportRejected("UNKNOWN_ENCODING")


def detect_options(token: str, encoding: str) -> dict:
    """Suggest date format, thousands separator, rate unit and month-end alignment from the data itself.
    Returns {"date_format", "thousands", "rate_unit", "align_month_end", "evidence": [plain-language reasons]}.
    Only counts and formats are reported, never values."""
    hdr, rows = _rows(_read_text(token, encoding))
    sug = suggest(hdr)
    col = {f: hdr.index(c) for f, c in sug.items()}
    out = {"date_format": None, "thousands": False, "rate_unit": "decimal", "align_month_end": True, "evidence": []}

    def values(f, limit=2000):
        j = col.get(f)
        if j is None:
            return []
        return [r[j].strip() for r in rows[:limit] if j < len(r) and r[j].strip()]
    dates = values("snapshot_month") + values("origination_date")
    if dates:
        for fmt, label in DATE_FORMATS.items():
            ok = 0
            for v in dates:
                try:
                    datetime.strptime(v, fmt)
                    ok += 1
                except ValueError:
                    pass
            if ok == len(dates):
                out["date_format"] = fmt
                out["evidence"].append(f"日期欄位的 {len(dates):,} 個值都符合「{label}」格式。")
                break
        if out["date_format"] is None:
            best = max(DATE_FORMATS, key=lambda fmt: sum(1 for v in dates if _parses(v, fmt)))
            n = sum(1 for v in dates if _parses(v, best))
            out["date_format"] = best
            out["evidence"].append(f"日期欄位多數（{n:,}/{len(dates):,}）符合「{DATE_FORMATS[best]}」；其餘會在檢查時列為錯誤。")
        snaps = [v for v in values("snapshot_month") if _parses(v, out["date_format"])]
        not_end = sum(1 for v in snaps if (d := datetime.strptime(v, out["date_format"]).date()) != _month_end(d))
        if not_end:
            out["evidence"].append(f"資料月份有 {not_end:,} 個值不是月底（例如寫成月初）：建議勾選「對齊至當月月底」。")
    nums = [v for f in ("principal_balance", "original_amount", "monthly_income") for v in values(f)]
    if any(re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", v) for v in nums):
        out["thousands"] = True
        out["evidence"].append("金額欄位含千分位逗號（如 1,234,567）：已建議勾選「數值含千分位」。")
    rates = values("annual_rate")
    if rates:
        pct_sign = sum(1 for v in rates if v.endswith("%"))
        over1 = sum(1 for v in rates if not v.endswith("%") and _num(v) is not None and _num(v) > 1)
        if over1 > len(rates) * 0.5:
            out["rate_unit"] = "percent"
            out["evidence"].append("利率多數大於 1（例如 3.5 代表 3.5%）：已建議單位選「百分比」。")
        elif pct_sign:
            out["evidence"].append(f"利率有 {pct_sign:,} 個值帶 % 符號：系統一律除以 100，不需另外設定。")
    return out


def _parses(v, fmt):
    try:
        datetime.strptime(v, fmt)
        return True
    except ValueError:
        return False


def _num(v):
    try:
        return Decimal(v.replace(",", ""))
    except (InvalidOperation, ValueError):
        return None


# Plain-language meaning and fix for every rejection / validation code (shown with errors; never the raw value).
LARGE_FILE_HINT = "超過網頁上限的大檔（約 1.3 萬名客戶 × 18 個月以上），請改用專案資料夾中的「大檔匯入.bat」（相同驗證流程，說明見 docs/SCALE_GUIDE.md）。"
ERROR_HELP = {
    "INVALID_AMOUNT": ("金額不是有效的非負數字", "檢查是否有負數、文字或多餘符號；有千分位逗號請勾選「數值含千分位」。系統不會自動改成 0 或取絕對值。"),
    "INVALID_DATE": ("日期無法用選定的格式讀取", "確認上方「日期格式」與檔案一致；或修正不存在的日期（例如 13 月、2 月 30 日）。"),
    "DATE_OUT_OF_RANGE": ("日期不在 1900–2100 年之間", "通常是打錯年份（例如 9999 或 0026），請修正來源資料。"),
    "UNMAPPED_VALUE": ("產品／狀態／利率型態的值不在對應清單中", "在「值對應」中把這個寫法加到正確的類別（用逗號分隔）；系統不會把未知值歸到任何類別。"),
    "INVALID_INTEGER": ("應為整數的欄位（逾期天數、期數）不是整數", "移除文字或小數，改成整數天數或期數（例如 30.5 改為 30）。"),
    "INVALID_RATE": ("利率不是數字", "移除文字；百分比可寫 3.5% 或 3.5（並選單位「百分比」）。"),
    "RATE_OUT_OF_RANGE": ("利率小於 0 或大於 100%", "確認單位：若檔案寫 3.5 代表 3.5%，請選「百分比」。"),
    "REQUIRED": ("必要欄位是空白", "客戶編號、貸款編號、產品、撥款日、資料月份、本金餘額每列都必須有值。"),
    "COLUMN_COUNT": ("這一列的欄位數和標題列不同", "通常是內容含未加引號的逗號或換行，請在 Excel 重新另存 CSV。"),
    "FIELD_TOO_LONG_OR_CONTROL": ("欄位太長或含控制字元", "移除不可見字元或過長內容。"),
    "NOT_MAPPED": ("必要欄位沒有指定對應的來源欄", "在「欄位對應」中選擇對應欄位。"),
    "NOT_MONTH_END": ("資料月份不是月底", "勾選「對齊至當月月底」，或在來源改為月底日期。"),
    "DUPLICATE_KEY": ("同一筆貸款在同一個月出現兩次", "刪除重複列，或確認貸款編號與月份是否對應錯誤。"),
    "LOAN_ATTRIBUTES_INCONSISTENT": ("同一筆貸款在不同月份的客戶、產品或撥款日不一致", "確認貸款編號是否重複使用，或對應錯欄位。"),
    "PII_SUSPECTED": ("內容疑似含個資且無法以欄位為單位安全移除", "移除含姓名、電話、身分證等內容的欄位後再上傳。"),
    "PII_IN_HEADER": ("第一列疑似含個資（可能缺少標題列）", "確認第一列是欄位名稱，而不是資料。"),
    "INVALID_ENCODING_UTF8": ("檔案不是 UTF-8 編碼", "改選 Big5，或選「自動判斷」。"),
    "INVALID_ENCODING_BIG5": ("檔案不是 Big5 編碼", "改選 UTF-8，或選「自動判斷」。"),
    "UNKNOWN_ENCODING": ("無法判斷檔案編碼（不是 UTF-8 也不是 Big5）", "在 Excel 用「另存新檔 → CSV UTF-8」重新存檔。"),
    "MALFORMED_CSV": ("CSV 格式損壞（引號未成對等）", "在 Excel 重新另存為 CSV。"),
    "EMPTY_FILE": ("檔案是空的", "確認選對檔案。"),
    "INVALID_HEADER": ("標題列有空白欄名或過長欄名", "每一欄都要有名稱，且不超過 64 字。"),
    "DUPLICATE_HEADER": ("有兩個欄位名稱相同", "把重複的欄名改成不同名稱。"),
    "TOO_MANY_ROWS": ("資料列數超過網頁上限（25 萬列）", "先篩選需要的期間；或" + LARGE_FILE_HINT),
    "REQUIRED_FIELDS_NOT_MAPPED": ("有必要欄位尚未對應", "見錯誤表中的欄位，於「欄位對應」選擇來源欄。"),
    "COLUMN_MAPPED_TWICE": ("同一個來源欄被對應到兩個欄位", "每個來源欄只能用一次。"),
    "INVALID_MAPPING": ("對應的欄位不存在於檔案中", "重新選擇對應欄位（可能套用了不同格式的範本）。"),
    "NO_VALID_ROWS": ("沒有任何一列通過檢查", "先依錯誤表修正來源資料。"),
    "VALIDATION_FAILED": ("部分資料列有錯誤，整份未匯入", "依錯誤表修正；或在確認可接受後勾選「排除驗證失敗的列」（會被標註為部分匯入）。"),
    "SNAPSHOT_NOT_MONTH_END": ("資料月份不是月底", "勾選「對齊至當月月底」。"),
    "DUPLICATE_LOAN_MONTH": ("同一筆貸款在同一個月出現兩次", "刪除重複列。"),
    "NO_NON_PERSONAL_COLUMNS": ("移除個資欄位後沒有可分析的欄位", "確認檔案內容。"),
    "UPLOAD_EXPIRED": ("上傳的暫存檔已過期（1 小時）", "重新上傳。"),
    "BAD_FILENAME": ("檔名不符合要求", "使用 .csv 副檔名、避免特殊字元。"),
    "FILE_TOO_LARGE": ("檔案超過網頁大小上限（25 MiB）", LARGE_FILE_HINT),
    "BAD_TOKEN": ("暫存檔代碼無效", "重新上傳檔案。"),
    "UNKNOWN_COLUMN": ("標準匯入檔含有未定義的欄位", "下載欄位範本，只保留範本中的欄位。"),
    "HEADER_MISMATCH": ("標準匯入檔的欄位名稱或順序不符", "下載欄位範本，依範本的欄位順序存檔。"),
    "MISSING_FILE": ("標準匯入缺少必要的檔案", "四個檔案（客戶、貸款、月快照、客戶月快照）都要上傳。"),
    "MISSING_FILES": ("標準匯入缺少必要的檔案", "四個檔案都要上傳。"),
}


def explain(code: str):
    if code.startswith("TOTAL_ERRORS_"):
        return ("錯誤總數", "只列出前 50 筆；請下載完整錯誤清單。")
    return ERROR_HELP.get(code, ("未分類錯誤", "請聯絡系統管理員並提供錯誤碼。"))


# ---------------------------------------------------------------- conversion
def _month_end(d: date) -> date:
    nxt = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return date.fromordinal(nxt.toordinal() - 1)


class Converter:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.notes = []
        self.maps = {}
        for f in ("product", "account_state", "rate_type"):
            m = {}
            for target, src in cfg.get("value_maps", {}).get(f, {}).items():
                for s in str(src).split(","):
                    s = s.strip()
                    if s:
                        m[s.upper()] = target
            self.maps[f] = m

    def date(self, v, field):
        v = v.strip()
        if not v:
            return None
        fmt = self.cfg["date_format"]
        try:
            d = datetime.strptime(v, fmt).date()
        except ValueError:
            raise MappingError("INVALID_DATE") from None
        if not 1900 <= d.year <= 2100:
            raise MappingError("DATE_OUT_OF_RANGE")
        return d

    def amount(self, v):
        v = v.strip()
        if not v:
            return None
        v = self._strip_thousands(v, "INVALID_AMOUNT")
        if not re.fullmatch(r"\d{1,16}(\.\d+)?", v):
            raise MappingError("INVALID_AMOUNT")
        return Decimal(v).quantize(Decimal("0.01"))

    def _strip_thousands(self, v, code):
        """Only well-formed digit groups are accepted (1,234,567.89); '1,2,3' or '12,34.5' are rejected, never guessed."""
        if "," not in v:
            return v
        if not self.cfg.get("thousands") or not re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", v):
            raise MappingError(code)
        return v.replace(",", "")

    def rate(self, v):
        v = v.strip()
        has_pct = v.endswith("%")
        v = v[:-1].strip() if has_pct else v
        if not v:
            return None
        try:
            r = Decimal(v)
        except InvalidOperation:
            raise MappingError("INVALID_RATE") from None
        if has_pct or self.cfg.get("rate_unit") == "percent":   # "0.5%" always means 0.005, whatever the unit setting
            r = r / 100
        if r < 0 or r > 1:
            raise MappingError("RATE_OUT_OF_RANGE")
        return r.quantize(Decimal("0.000001"))

    def int(self, v):
        v = v.strip()
        if not v:
            return None
        v = self._strip_thousands(v, "INVALID_INTEGER")
        if not re.fullmatch(r"\d{1,5}", v):
            raise MappingError("INVALID_INTEGER")
        return int(v)

    def enum(self, v, field):
        v = v.strip()
        if not v:
            return None
        t = self.maps[field].get(v.upper())
        if t is None:
            raise MappingError("UNMAPPED_VALUE")
        return t


def convert(token: str, cfg: dict, out_dir: Path) -> dict:
    """Returns {"paths": {kind: Path}, "notes": [...], "excluded": n, "errors": [...]} or raises ImportRejected."""
    text = _read_text(token, cfg["encoding"])
    hdr, rows = _rows(text)
    _pii_scan(rows)
    mapping = {f: c for f, c in cfg["mapping"].items() if c}
    for f, c in mapping.items():
        if f not in FIELD_KEYS or c not in hdr:
            raise ImportRejected("INVALID_MAPPING")
        if PII_HEADER.search(c):
            raise ImportRejected("PII_COLUMN_NOT_MAPPABLE")
    missing = [f for f, _, req, _ in FIELDS if req and f not in mapping]
    if missing:
        raise ImportRejected("REQUIRED_FIELDS_NOT_MAPPED", [{"row": None, "column": f, "code": "NOT_MAPPED"} for f in missing])
    if len(set(mapping.values())) != len(mapping):
        raise ImportRejected("COLUMN_MAPPED_TWICE")
    conv = Converter(cfg)
    idx = {f: hdr.index(c) for f, c in mapping.items()}
    kinds = {f: k for f, _, _, k in FIELDS}
    notes = [f"編碼：{ENCODINGS[cfg.get('orig_encoding', cfg['encoding'])]}", f"日期格式：{DATE_FORMATS[cfg['date_format']]}"]
    removed = cfg.get("removed_pii") or []
    if removed:
        by_name = sum(1 for r in removed if r["reason"] == "欄位名稱")
        notes.append(f"已移除個資欄位 {len(removed)} 個（{'、'.join(r['name'] for r in removed)}；依欄位名稱 {by_name} 個、依內容樣式 "
                     f"{len(removed) - by_name} 個）：上傳時即刪除，不匯入、不儲存、不顯示內容")
    if cfg.get("thousands"):
        notes.append("數值移除千分位逗號")
    if cfg.get("rate_unit") == "percent":
        notes.append("利率以百分比輸入，已除以 100")
    dropped = [h for h in hdr if h not in mapping.values()]
    if dropped:
        notes.append(f"未對應欄位 {len(dropped)} 個：不匯入、不儲存")
    errors, parsed, excluded = [], [], 0   # errors keeps every error (row/column/code only, never values)
    for i, r in enumerate(rows, start=2):
        if len(r) != len(hdr):
            errors.append({"row": i, "column": "*", "code": "COLUMN_COUNT"})
            excluded += 1
            continue
        rec, bad = {}, False
        for f, j in idx.items():
            v = r[j]
            if len(v) > settings.IMPORT_MAX_FIELD_CHARS or _has_control(v):
                errors.append({"row": i, "column": f, "code": "FIELD_TOO_LONG_OR_CONTROL"})
                bad = True
                continue
            try:
                k = kinds[f]
                rec[f] = (v.strip() if k == "key" else conv.date(v, f) if k == "date" else conv.amount(v) if k == "amount"
                          else conv.int(v) if k == "int" else conv.rate(v) if k == "rate" else conv.enum(v, f))
            except MappingError as e:
                errors.append({"row": i, "column": f, "code": e.args[0]})
                bad = True
        for f in ("customer_id", "loan_id", "product", "origination_date", "snapshot_month", "principal_balance"):
            if not bad and rec.get(f) in (None, ""):
                errors.append({"row": i, "column": f, "code": "REQUIRED"})
                bad = True
        if bad:
            excluded += 1
            continue
        parsed.append((i, rec))
    from collections import Counter
    error_counts = dict(Counter(e["code"] for e in errors))
    if errors and not cfg.get("exclude_invalid_rows"):
        ex = ImportRejected("VALIDATION_FAILED", errors[:50] + ([{"row": None, "column": "*", "code": f"TOTAL_ERRORS_{len(errors)}"}]
                                                                if len(errors) > 50 else []))
        ex.all_errors, ex.error_counts, ex.total_rows = errors[:5000], error_counts, len(rows)   # for the downloadable list
        raise ex
    if excluded:
        notes.append(f"依使用者選擇排除驗證失敗之資料列 {excluded} 列（資料集標註為部分匯入）")
    if not parsed:
        raise ImportRejected("NO_VALID_ROWS", errors[:50])

    # month-end alignment (explicit option; recorded)
    moved = 0
    for _, rec in parsed:
        me = _month_end(rec["snapshot_month"])
        if me != rec["snapshot_month"]:
            if not cfg.get("align_month_end"):
                raise ImportRejected("SNAPSHOT_NOT_MONTH_END", [{"row": None, "column": "snapshot_month", "code": "NOT_MONTH_END"}])
            moved += 1
        rec["snapshot_month"] = me
    if moved:
        notes.append(f"資料月份對齊至當月月底：{moved} 列")

    # synthetic keys in order of first appearance (correspondence never stored)
    ckey, lkey = {}, {}
    for _, rec in parsed:
        ckey.setdefault(rec["customer_id"], f"SYN-C{len(ckey) + 1:06d}")
        lkey.setdefault(rec["loan_id"], f"SYN-L{len(lkey) + 1:06d}")
    if len(ckey) > 9_999_999 or len(lkey) > 9_999_999:
        raise ImportRejected("TOO_MANY_KEYS")
    notes.append(f"客戶 {len(ckey):,} 位、貸款 {len(lkey):,} 筆之原始編號已轉為合成代號（對照不保存）")

    loans, snaps, cmonth, cust = {}, {}, {}, {}
    defaults = set()
    for i, rec in parsed:
        lk, ck = lkey[rec["loan_id"]], ckey[rec["customer_id"]]
        attrs = (ck, rec["product"], rec["origination_date"])
        if lk in loans and loans[lk]["attrs"] != attrs:
            raise ImportRejected("LOAN_ATTRIBUTES_INCONSISTENT", [{"row": i, "column": "loan_id", "code": "LOAN_ATTRIBUTES_INCONSISTENT"}])
        L = loans.setdefault(lk, {"attrs": attrs, "first_month": rec["snapshot_month"], "first_bal": rec["principal_balance"],
                                  "orig": None, "rate": None, "rate_type": None, "term": None, "coll": None})
        if rec["snapshot_month"] < L["first_month"]:
            L["first_month"], L["first_bal"] = rec["snapshot_month"], rec["principal_balance"]
        for src, dst in (("original_amount", "orig"), ("annual_rate", "rate"), ("rate_type", "rate_type"), ("term_months", "term"),
                         ("collateral_value", "coll")):
            if rec.get(src) is not None and L[dst] is None:
                L[dst] = rec[src]
        key = (lk, rec["snapshot_month"])
        if key in snaps:
            raise ImportRejected("DUPLICATE_LOAN_MONTH", [{"row": i, "column": "loan_id,snapshot_month", "code": "DUPLICATE_KEY"}])
        state = rec.get("account_state")
        if state is None:
            state = "OPEN"
            defaults.add("帳戶狀態未提供：視為 OPEN")
        due, paid = rec.get("amount_due"), rec.get("amount_paid")
        if due is None or paid is None:
            defaults.add("本期應繳／實繳未提供：以 0 填入（未用於任何指標）")
        snaps[key] = [lk, rec["snapshot_month"].isoformat(), str(rec["principal_balance"]),
                      "" if rec.get("remaining_term_months") is None else str(rec["remaining_term_months"]),
                      "" if rec.get("annual_rate") is None else str(rec["annual_rate"]),
                      str(due if due is not None else Decimal("0.00")), str(paid if paid is not None else Decimal("0.00")),
                      "" if rec.get("dpd") is None else str(rec["dpd"]), state,
                      rec["first_due_date"].isoformat() if rec.get("first_due_date") else "", ""]
        cm = cmonth.setdefault((ck, rec["snapshot_month"]), {"inc": None, "pay": None, "ub": None, "limit": None, "cbal": None})
        for src, dst in (("monthly_income", "inc"), ("monthly_debt_payment", "pay"), ("unsecured_balance", "ub")):
            if rec.get(src) is not None:
                cm[dst] = rec[src]
        if rec["product"] == "CREDIT_CARD" and state == "OPEN":
            if rec.get("card_limit") is not None:   # balance and limit over the SAME cards, else utilisation is inflated
                cm["limit"] = (cm["limit"] or 0) + rec["card_limit"]
                cm["cbal"] = (cm["cbal"] or 0) + rec["principal_balance"]
            else:
                defaults.add("部分信用卡未提供額度：該卡不納入額度使用率（餘額與額度只計同一組卡片）")
        c = cust.setdefault(ck, {"month": None})
        if c["month"] is None or rec["snapshot_month"] >= c["month"]:
            c.update(month=rec["snapshot_month"], inc=cm["inc"], pay=cm["pay"], ub=cm["ub"])
    for _, L in loans.items():
        if L["orig"] is None:
            L["orig"] = L["first_bal"]
            defaults.add("原始核貸金額未提供：以該貸款第一個月本金餘額代入")
    notes.extend(sorted(defaults))
    if not any(f in mapping for f in ("monthly_income", "monthly_debt_payment", "unsecured_balance")):
        notes.append("未提供客戶收入／負債：DBR 與償債比將顯示 N/A")

    out_dir.mkdir(parents=True, exist_ok=True)

    def write(kind, rows_):
        p = out_dir / f"{kind}.csv"
        with open(p, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh, lineterminator="\n")
            w.writerow(header(kind))
            w.writerows(rows_)
        return p

    def s(x):
        return "" if x is None else str(x)

    paths = {
        "customers": write("customers", [[ck, s(c.get("inc")), "", s(c.get("ub")), s(c.get("pay"))] for ck, c in cust.items()]),
        "loans": write("loans", [[lk, L["attrs"][0], L["attrs"][1], L["attrs"][2].isoformat(), s(L["orig"]), s(L["rate"]),
                                  L["rate_type"] or ("UNKNOWN"), s(L["term"]), s(L["coll"]),
                                  L["first_month"].isoformat() if L["coll"] is not None else "", "TWD"] for lk, L in loans.items()]),
        "monthly_snapshots": write("monthly_snapshots", list(snaps.values())),
        "customer_monthly_snapshots": write("customer_monthly_snapshots",
                                            [[ck, m.isoformat(), s(v["inc"]), s(v["ub"]), s(v["pay"]), s(v["limit"]),
                                              s(v["cbal"]) if v["limit"] is not None else ""] for (ck, m), v in cmonth.items()]),
    }
    n_unknown = sum(1 for L in loans.values() if L["rate_type"] is None)
    if n_unknown:
        notes.append(f"利率型態{'未對應' if 'rate_type' not in mapping else '空白'}之貸款 {n_unknown:,} 筆：標記 UNKNOWN（壓力測試不模擬）")
    months = sorted({rec["snapshot_month"] for _, rec in parsed})
    products = sorted({rec["product"] for _, rec in parsed})
    return {"paths": paths, "notes": notes, "excluded": excluded, "errors": errors[:50], "all_errors": errors[:5000],
            "error_counts": error_counts, "rows": len(parsed), "total_rows": len(rows), "customers": len(ckey), "loans": len(lkey),
            "first_month": months[0], "last_month": months[-1], "n_months": len(months), "products": products}
