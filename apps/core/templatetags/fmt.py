import re
from decimal import Decimal

from django import template
from django.utils import timezone

register = template.Library()
NA = "N/A"


@register.filter
def pct(v, digits=2):
    if v is None or v == "":
        return NA
    return f"{Decimal(str(v)) * 100:.{int(digits)}f}%"


@register.filter
def num(v, digits=0):
    if v is None or v == "":
        return NA
    d = int(digits)
    return f"{Decimal(str(v)):,.{d}f}"


@register.filter
def twd(v):
    if v is None:
        return NA
    return f"NT$ {Decimal(str(v)):,.0f}"


@register.filter
def ratio_x(v, digits=2):
    if v is None:
        return NA
    return f"{Decimal(str(v)):.{int(digits)}f}"


@register.filter
def pp(v):
    if v is None:
        return NA
    v = Decimal(str(v))
    return f"{'+' if v > 0 else ''}{v:.2f} pp"


@register.filter
def taipei(dt):
    if dt is None:
        return ""
    return timezone.localtime(dt).strftime("%Y-%m-%d %H:%M:%S (台北)")


@register.filter
def taipei_short(dt):
    if dt is None:
        return ""
    return timezone.localtime(dt).strftime("%m-%d %H:%M")


@register.filter
def ym(d):
    return d.strftime("%Y-%m") if d else ""


@register.filter
def get(d, key):
    try:
        return d.get(key)
    except AttributeError:
        return None


@register.filter
def heat(v):
    """CSS class bucket for heatmap cells (CSP forbids inline styles)."""
    if v is None:
        return "heat-na"
    x = float(v)
    for i, edge in enumerate([0.005, 0.01, 0.02, 0.03, 0.05, 0.08, 0.12, 0.2]):
        if x < edge:
            return f"heat-{i}"
    return "heat-8"


@register.filter
def short(v, n=12):
    return str(v)[: int(n)]


@register.filter
def heatn(v):
    """Neutral (blue) sequential scale for transition shares, where a high value is not 'bad'."""
    if v is None:
        return "heat-na"
    x = float(v)
    for i, edge in enumerate([0.01, 0.05, 0.15, 0.3, 0.5, 0.7, 0.9]):
        if x < edge:
            return f"heatn-{i}"
    return "heatn-7"


@register.filter
def twd_yi(v):
    """Headline amount in 億元 (exact figure is shown alongside)."""
    if v is None:
        return NA
    d = Decimal(str(v))
    return f"NT$ {d / Decimal(100_000_000):,.2f} 億" if abs(d) >= 100_000_000 else f"NT$ {d:,.0f}"


PRODUCT_NAMES = {"ALL": "全部產品", "PERSONAL_LOAN": "個人信貸", "CREDIT_CARD": "信用卡", "MORTGAGE": "房貸"}


@register.filter
def product(code):
    """Display name of a product code (one vocabulary on every page)."""
    return PRODUCT_NAMES.get(code, code)


@register.filter
def pfmt(p):
    """p-value in the conventional form (p < 0.001 rather than 0.000)."""
    if p is None:
        return NA
    p = float(p)
    return "p < 0.001" if p < 0.001 else f"p = {p:.3f}"


@register.filter
def qval(q):
    if q is None:
        return NA
    q = float(q)
    return "< 0.001" if q < 0.001 else f"{q:.3f}"


@register.filter
def ppslope(v):
    """A per-period change of a rate, shown in percentage points."""
    if v is None:
        return NA
    return f"{float(v) * 100:+.3f} 個百分點"


@register.filter
def ppdiff(v):
    """A difference of two proportions (0.0523) shown as +5.23 個百分點."""
    if v is None:
        return NA
    return f"{float(v) * 100:+.2f} 個百分點"


ROLE_NAMES = {"ANALYST": "分析師", "RISK_REVIEWER": "風險覆核", "SECURITY_AUDITOR": "資安稽核", "SYSTEM_ADMIN": "系統管理員"}


@register.filter
def role_zh(code):
    return ROLE_NAMES.get(code, code)


STATE_NAMES = {"CURRENT": "正常", "1-29": "逾期 1–29 天", "30-59": "逾期 30–59 天", "60-89": "逾期 60–89 天", "90+": "逾期 90 天以上",
               "CLOSED": "已結清", "CHARGED_OFF": "已轉銷", "UNKNOWN": "未知（無資料）", "OPEN": "還款中"}
DECISION_NAMES = {"ALLOW": "允許", "DENY": "拒絕"}
OUTCOME_NAMES = {"SUCCESS": "成功", "FAILURE": "失敗"}
STATUS_NAMES = {"PASS": "通過", "FAIL": "未通過", "NOT_RUN": "未執行", "NA": "不適用"}  # nosec B105 - status display labels, not credentials
ACTION_NAMES = {
    "auth.login_success": "登入成功", "auth.login_failed": "登入失敗", "auth.login_throttled": "登入被節流", "auth.logout": "登出",
    "auth.reauth": "重新驗證", "auth.mfa_success": "MFA 驗證成功", "auth.mfa_failed": "MFA 驗證失敗", "access.denied": "存取被拒",
    "rate.limited": "超過速率限制", "workspace.selected": "選擇工作區", "dataset.selected": "選擇資料集", "query.executed": "執行查詢",
    "report.created": "建立報表", "report.approved": "核准報表", "report.downloaded": "下載報表", "report.export_rate_limited": "匯出超過上限",
    "import.file_staged": "上傳匯入檔", "import.file_rejected": "匯入檔被拒", "import.published": "發布資料集", "import.map_uploaded": "上傳對應匯入檔",
    "import.map_converted": "對應匯入完成", "import.map_rejected": "對應匯入被拒", "import.map_checked": "匯入前檢查",
    "import.map_errors_downloaded": "下載匯入錯誤清單", "import.map_template_saved": "儲存對應範本", "import.map_template_deleted": "刪除對應範本",
    "import.map_cancelled": "取消對應匯入", "alerts.evaluated": "評估預警規則", "alert.transitioned": "變更預警狀態",
    "security.chain_verified": "驗證稽核鏈", "security.evidence_recorded": "記錄資安證據", "audit.summary_exported": "匯出稽核摘要",
    "account.role_changed": "變更角色", "account.created": "建立帳號", "account.password_changed": "變更密碼", "research.viewed": "檢視研究",
}


@register.filter
def state_zh(code):
    return STATE_NAMES.get(code, code)


@register.filter
def decision_zh(code):
    return DECISION_NAMES.get(code, code)


@register.filter
def outcome_zh(code):
    return OUTCOME_NAMES.get(code, code)


@register.filter
def status_zh(code):
    return STATUS_NAMES.get(code, code)


@register.filter
def action_zh(code):
    return ACTION_NAMES.get(code, code)


CODE_NAMES = {"DRAFT": "草稿", "APPROVED": "已核准", "EXPIRED": "已過期", "OPEN": "未處理", "TRIAGE": "分類中", "CONTAINED": "已控制",
              "RESOLVED": "已解決", "INVESTIGATING": "調查中", "DISMISSED": "已排除", "CONFIRMED": "已確認", "ACKNOWLEDGED": "已確認收到",
              "HIGH": "高", "MEDIUM": "中", "LOW": "低", "CRITICAL": "嚴重", "PUBLISHED": "已發布", "ARCHIVED": "已封存",
              "STAGING": "暫存中", "FAILED": "失敗", "REJECTED": "已拒絕", "NEW": "新建立", "SYNTHETIC": "合成資料"}


@register.filter
def code_zh(code):
    """Chinese name with the system code kept in parentheses (codes are what logs, APIs and tests use)."""
    name = CODE_NAMES.get(code)
    return f"{name}（{code}）" if name else code


GROUP_PARTS = {"roll_deterioration": "遷移惡化", "missing_month": "缺月", "income_missing": "收入缺漏", "ALL": "全部"}


@register.filter
def group_zh(key):
    """'A2|PERSONAL_LOAN|2025-Q4' -> '個人信貸｜2025-Q4' (rule prefix dropped; codes shown in Chinese)."""
    parts = [x for x in str(key).split("|") if not re.fullmatch(r"A\d", x)]
    return "｜".join(PRODUCT_NAMES.get(x, GROUP_PARTS.get(x, x)) for x in parts)
