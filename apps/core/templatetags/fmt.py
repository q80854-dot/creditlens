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
