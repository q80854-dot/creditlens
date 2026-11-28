"""CSV export with formula-injection protection (OWASP CSV injection guidance).
Numeric cells are written as numbers; any text cell whose first meaningful char could start a
formula (= + - @, tab, CR, including full-width / leading-space / control-char variants) is prefixed
with an apostrophe so spreadsheet apps treat it as text."""
import csv
import io
import unicodedata
from datetime import date, datetime
from decimal import Decimal

_TRIGGERS = set("=+-@\t\r\n|%") | {"＝", "＋", "－", "＠", "﹢", "﹣", "−"}


def safe_cell(v):
    if v is None:
        return "N/A"
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, int | Decimal):
        return str(v)
    if isinstance(v, float):
        return repr(round(v, 10))
    if isinstance(v, date | datetime):
        return v.isoformat()
    s = str(v)
    stripped = "".join(ch for ch in s if not unicodedata.category(ch).startswith("C")).lstrip("  　")
    if s and (s[0] in _TRIGGERS or (stripped and stripped[0] in _TRIGGERS) or s != stripped):
        return "'" + s
    return s


def write_csv(header_lines, columns, rows) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
    for line in header_lines:
        w.writerow([safe_cell(x) for x in line])
    w.writerow([safe_cell(c) for c in columns])
    for r in rows:
        w.writerow([safe_cell(r.get(c)) for c in columns])
    return buf.getvalue()
