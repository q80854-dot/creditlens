"""Server-rendered SVG charts. Every interpolated value is a number or an escaped label;
no user-controlled markup. Presentation attributes (fill/stroke) are used because the CSP
forbids inline style attributes."""
from django.utils.html import escape
from django.utils.safestring import mark_safe

PALETTE = ["#14283F", "#0F8A8A", "#C98A0B", "#7A4E9E", "#B23A48"]


PALETTE_WIDE = ["#14283F", "#0F8A8A", "#C98A0B", "#7A4E9E", "#B23A48", "#4F7CAC", "#6B8E23", "#8C564B", "#D17A22", "#2E8B57",
                "#5D6D7E", "#9C6644"]


def line_chart(labels, series, width=760, height=240, y_fmt=lambda v: f"{v * 100:.1f}%", title="走勢圖", highlight=None,
               reference=None):
    """series: list of (name, [values or None]). None => gap (not plotted as 0).
    highlight: set of series names drawn thicker; reference: (name, values) drawn dashed grey."""
    pad_l, pad_r, pad_t, pad_b = 56, 34, 16 + 14 * ((len(series) + (1 if reference else 0)) // 7), 36
    if reference:
        series = list(series) + [reference]
    vals = [v for _, s in series for v in s if v is not None]
    vmax = max(vals) if vals else 1
    vmax = vmax * 1.15 if vmax > 0 else 1
    n = max(len(labels), 2)
    x = lambda i: pad_l + (width - pad_l - pad_r) * i / (n - 1)  # noqa: E731
    y = lambda v: pad_t + (height - pad_t - pad_b) * (1 - v / vmax)  # noqa: E731
    parts = [f'<svg viewBox="0 0 {width} {height}" class="chart" role="img" aria-label="{escape(title)}">',
             f"<title>{escape(title)}</title>"]
    for k in range(5):
        v = vmax * k / 4
        parts.append(f'<line x1="{pad_l}" x2="{width - pad_r}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="#E3E8EE" stroke-width="1"/>')
        parts.append(f'<text x="{pad_l - 6}" y="{y(v) + 4:.1f}" text-anchor="end" font-size="11" fill="#4A5868">{escape(y_fmt(v))}</text>')
    step = max(1, -(-len(labels) // 9))
    for i, lab in enumerate(labels):
        if i % step == 0 and (i == len(labels) - 1 or len(labels) - 1 - i >= step or i == 0):
            parts.append(f'<text x="{x(i):.1f}" y="{height - 12}" text-anchor="middle" font-size="11" fill="#4A5868">{escape(lab)}</text>')
    pal = PALETTE if len(series) <= len(PALETTE) else PALETTE_WIDE
    for si, (name, s) in enumerate(series):
        is_ref = reference is not None and si == len(series) - 1
        color = "#8A96A3" if is_ref else pal[si % len(pal)]
        sw = 3.6 if highlight and name in highlight else (1.6 if highlight else 2.2)
        dash = ' stroke-dasharray="6 4"' if is_ref else ""
        seg = []
        for i, v in enumerate(s):
            if v is None:
                if len(seg) > 1:
                    parts.append(f'<polyline fill="none" stroke="{color}" stroke-width="{sw}"{dash} points="{" ".join(seg)}"/>')
                seg = []
                continue
            seg.append(f"{x(i):.1f},{y(v):.1f}")
            parts.append(f'<circle cx="{x(i):.1f}" cy="{y(v):.1f}" r="2.6" fill="{color}"><title>{escape(name)} {escape(labels[i])}: {escape(y_fmt(v))}</title></circle>')
        if len(seg) > 1:
            parts.append(f'<polyline fill="none" stroke="{color}" stroke-width="{sw}"{dash} points="{" ".join(seg)}"/>')
    lx, ly = pad_l, 2
    for si, (name, _) in enumerate(series):
        is_ref = reference is not None and si == len(series) - 1
        w = 14 + 8 * len(str(name)) + 22
        if lx + w > width - pad_r:
            lx, ly = pad_l, ly + 14
        parts.append(f'<rect x="{lx}" y="{ly}" width="10" height="10" fill="{"#8A96A3" if is_ref else pal[si % len(pal)]}"/>'
                     f'<text x="{lx + 14}" y="{ly + 9}" font-size="11" fill="#14283F">{escape(name)}</text>')
        lx += w
    parts.append("</svg>")
    return mark_safe("".join(parts))  # nosec B703 B308 - all values escaped/numeric above


def bar_chart(items, width=760, height=220, y_fmt=lambda v: f"{v * 100:.1f}%", title="長條圖"):
    """items: list of (label, value or None)."""
    pad_l, pad_r, pad_t, pad_b = 56, 16, 12, 40
    vals = [v for _, v in items if v is not None]
    vmax = (max(vals) * 1.15) if vals and max(vals) > 0 else 1
    n = max(len(items), 1)
    bw = (width - pad_l - pad_r) / n
    parts = [f'<svg viewBox="0 0 {width} {height}" class="chart" role="img" aria-label="{escape(title)}"><title>{escape(title)}</title>']
    for k in range(5):
        v = vmax * k / 4
        yy = pad_t + (height - pad_t - pad_b) * (1 - v / vmax)
        parts.append(f'<line x1="{pad_l}" x2="{width - pad_r}" y1="{yy:.1f}" y2="{yy:.1f}" stroke="#E3E8EE"/>'
                     f'<text x="{pad_l - 6}" y="{yy + 4:.1f}" text-anchor="end" font-size="11" fill="#4A5868">{escape(y_fmt(v))}</text>')
    for i, (lab, v) in enumerate(items):
        cx = pad_l + bw * i + bw * 0.15
        if v is None:
            parts.append(f'<text x="{cx + bw * 0.35:.1f}" y="{height - pad_b - 4}" text-anchor="middle" font-size="10" fill="#8A96A3">N/A</text>')
        else:
            h = (height - pad_t - pad_b) * v / vmax
            parts.append(f'<rect x="{cx:.1f}" y="{height - pad_b - h:.1f}" width="{bw * 0.7:.1f}" height="{h:.1f}" fill="#0F8A8A">'
                         f'<title>{escape(lab)}: {escape(y_fmt(v))}</title></rect>')
        lstep = max(1, -(-len(items) // 10))
        if i % lstep == 0:
            parts.append(f'<text x="{cx + bw * 0.35:.1f}" y="{height - 22}" text-anchor="middle" font-size="10" fill="#4A5868">{escape(lab[:10])}</text>')
    parts.append("</svg>")
    return mark_safe("".join(parts))  # nosec B703 B308 - escaped/numeric only


def stacked_bar(rows, keys, colors, width=760, height=200, title="分布"):
    """rows: list of (label, {key: share 0..1 or None}); horizontal 100% stacked bars."""
    pad_l, pad_r, bar_h, gap = 110, 16, 26, 12
    height = 30 + len(rows) * (bar_h + gap)
    parts = [f'<svg viewBox="0 0 {width} {height}" class="chart" role="img" aria-label="{escape(title)}"><title>{escape(title)}</title>']
    lx = pad_l
    for k, c in zip(keys, colors, strict=True):
        parts.append(f'<rect x="{lx}" y="2" width="10" height="10" fill="{c}"/><text x="{lx + 14}" y="11" font-size="11" fill="#14283F">{escape(k)}</text>')
        lx += 14 + 8 * len(k) + 24
    for i, (label, shares) in enumerate(rows):
        y = 24 + i * (bar_h + gap)
        parts.append(f'<text x="{pad_l - 8}" y="{y + bar_h * 0.65:.1f}" text-anchor="end" font-size="12" fill="#14283F">{escape(label)}</text>')
        x = float(pad_l)
        span = width - pad_l - pad_r
        for k, c in zip(keys, colors, strict=True):
            v = shares.get(k)
            if v is None:
                continue
            w = span * float(v)
            parts.append(f'<rect x="{x:.1f}" y="{y}" width="{w:.1f}" height="{bar_h}" fill="{c}"><title>{escape(label)} {escape(k)}: {float(v) * 100:.2f}%</title></rect>')
            x += w
    parts.append("</svg>")
    return mark_safe("".join(parts))  # nosec B703 B308 - escaped/numeric only
