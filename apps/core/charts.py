"""Server-rendered SVG charts. Every interpolated value is a number or an escaped label;
no user-controlled markup. Styling comes from classes in static/css/app.css or presentation
attributes, because the CSP forbids inline style attributes and inline <style>.

Design rules (validated categorical palette, fixed slot order; 2px lines; ringed markers;
recessive grid; legend for >= 2 series plus direct end labels when <= 4; native <title>
tooltips on enlarged hit targets; every chart has a table view on its page)."""
import math

from django.utils.html import escape
from django.utils.safestring import mark_safe

# Validated (light surface #fff): adjacent CVD dE >= 11.8, normal-vision dE >= 20.5. Slots in fixed order, never cycled
# past 8 (callers with > 8 series fold or the palette repeats with dashed strokes as a secondary channel).
PALETTE = ["#257DE0", "#F47230", "#00B894", "#F2A600", "#EE7FAC", "#008A17", "#6A4CE2", "#EC4647"]
PALETTE_WIDE = PALETTE
REFERENCE = "#7A8694"
BAR = "#1F6FB2"


def _nice_ticks(vmax, n=4):
    """Round axis maximum and step (1/2/2.5/5 x 10^k) so gridlines land on readable values."""
    if vmax <= 0:
        return 1.0, [0.0, 0.25, 0.5, 0.75, 1.0]
    raw = vmax / n
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    top = step * math.ceil(vmax / step - 1e-9)
    return top, [step * k for k in range(int(round(top / step)) + 1)]


def _ink_on(hex_color):
    """Text colour with sufficient contrast on a filled mark."""
    r, g, b = (int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5))
    lum = sum(w * (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4) for w, c in zip((0.2126, 0.7152, 0.0722), (r, g, b), strict=True))
    return "#14283F" if lum > 0.28 else "#FFFFFF"


def _svg_open(width, height, title, extra=""):
    return [f'<svg viewBox="0 0 {width} {height}" class="chart{extra}" role="img" aria-label="{escape(title)}">',
            f"<title>{escape(title)}</title>"]


def line_chart(labels, series, width=1200, height=330, y_fmt=lambda v: f"{v * 100:.1f}%", title="走勢圖", highlight=None,
               reference=None):
    """series: list of (name, [values or None]). None => gap (not plotted as 0).
    highlight: set of series names emphasised (others muted); reference: (name, values) drawn dashed grey."""
    series = list(series)
    allser = series + ([reference] if reference else [])
    names = [str(n) for n, _ in allser]
    direct = len(allser) <= 4 and len(labels) > 1
    pad_l, pad_t, pad_b = 58, 34, 34
    pad_r = 22 + (min(9, max(len(n) for n in names)) * 11 if direct and names else 0)
    # legend rows (HTML-like swatches across the top)
    rows, lx = 1, pad_l
    for n in names:
        w = 30 + 12 * min(len(n), 16)
        if lx + w > width - 10:
            rows, lx = rows + 1, pad_l
        lx += w
    pad_t = 14 + 18 * rows
    vals = [v for _, s in allser for v in s if v is not None]
    top, ticks = _nice_ticks(max(vals) if vals else 0)
    n = max(len(labels), 2)
    x = lambda i: pad_l + (width - pad_l - pad_r) * i / (n - 1)  # noqa: E731
    y = lambda v: pad_t + (height - pad_t - pad_b) * (1 - v / top)  # noqa: E731
    parts = _svg_open(width, height, title)
    for t in ticks:
        cls = "axis0" if t == 0 else "grid"
        parts.append(f'<line class="{cls}" x1="{pad_l}" x2="{width - pad_r}" y1="{y(t):.1f}" y2="{y(t):.1f}"/>'
                     f'<text class="tick" x="{pad_l - 8}" y="{y(t) + 4:.1f}" text-anchor="end">{escape(y_fmt(t))}</text>')
    step = max(1, -(-len(labels) // 9))
    last_i = len(labels) - 1
    for i, lab in enumerate(labels):
        if i == last_i or (i % step == 0 and last_i - i >= max(1, step * 2 // 3)):   # always label the latest period
            parts.append(f'<text class="tick" x="{x(i):.1f}" y="{height - 10}" text-anchor="middle">{escape(lab)}</text>')

    def color(si):
        if reference is not None and si == len(allser) - 1:
            return REFERENCE
        return PALETTE[si % len(PALETTE)]

    order = sorted(range(len(allser)), key=lambda si: (bool(highlight) and allser[si][0] in highlight))  # emphasised on top
    ends = []
    for si in order:
        name, s = allser[si]
        c = color(si)
        is_ref = reference is not None and si == len(allser) - 1
        emph = bool(highlight) and name in highlight
        sw = 3.2 if emph else (1.6 if highlight else 2)
        dash = ' stroke-dasharray="6 4"' if is_ref or (si >= len(PALETTE) and not is_ref) else ""
        op = "" if emph or not highlight or len(series) <= 4 else ' stroke-opacity="0.9"'
        seg, last = [], None
        for i, v in enumerate(s):
            if v is None:
                if len(seg) > 1:
                    parts.append(f'<polyline class="ln" fill="none" stroke="{c}" stroke-width="{sw}"{dash}{op} points="{" ".join(seg)}"/>')
                seg = []
                continue
            seg.append(f"{x(i):.1f},{y(v):.1f}")
            last = (i, v)
        if len(seg) > 1:
            parts.append(f'<polyline class="ln" fill="none" stroke="{c}" stroke-width="{sw}"{dash}{op} points="{" ".join(seg)}"/>')
        for i, v in enumerate(s):
            if v is None:
                continue
            r = 4 if emph or (not highlight and len(labels) <= 24) else 2.6
            if (i, v) == last or emph or not highlight:
                parts.append(f'<circle cx="{x(i):.1f}" cy="{y(v):.1f}" r="{r}" fill="{c}" stroke="#fff" stroke-width="2"/>')
            parts.append(f'<circle class="hit" cx="{x(i):.1f}" cy="{y(v):.1f}" r="9" fill="transparent">'
                         f'<title>{escape(name)} · {escape(labels[i])}：{escape(y_fmt(v))}</title></circle>')
        if last is not None:
            ends.append([y(last[1]), x(last[0]), name, last[1], c, emph])
    # direct end labels (de-collided by nudging, at most 4 series)
    if direct and ends:
        ends.sort(key=lambda e: e[0])
        for k in range(1, len(ends)):
            ends[k][0] = max(ends[k][0], ends[k - 1][0] + 14)
        for ly, lx_, name, v, _c, emph in ends:
            wt = ' font-weight="700"' if emph else ""
            parts.append(f'<text class="endlab" x="{lx_ + 8:.1f}" y="{ly + 4:.1f}"{wt}>{escape(name[:9])} {escape(y_fmt(v))}</text>')
    elif highlight and ends:
        for ly, lx_, name, v, _c, emph in ends:
            if emph:
                parts.append(f'<text class="endlab" x="{min(lx_ + 8, width - 4):.1f}" y="{ly - 8:.1f}" font-weight="700" '
                             f'text-anchor="{"end" if lx_ > width - pad_r - 60 else "start"}">{escape(name)} {escape(y_fmt(v))}</text>')
    # legend: line key + name in text ink
    lx, ly = pad_l, 6
    for si, name in enumerate(names):
        w = 30 + 12 * min(len(name), 16)
        if lx + w > width - 10:
            lx, ly = pad_l, ly + 18
        c = color(si)
        is_ref = reference is not None and si == len(allser) - 1
        dash = ' stroke-dasharray="5 3"' if is_ref else ""
        bold = ' font-weight="700"' if highlight and name in highlight else ""
        parts.append(f'<line x1="{lx}" x2="{lx + 18}" y1="{ly + 7}" y2="{ly + 7}" stroke="{c}" stroke-width="3" stroke-linecap="round"{dash}/>'
                     f'<text class="legend" x="{lx + 24}" y="{ly + 11}"{bold}>{escape(name)}</text>')
        lx += w
    parts.append("</svg>")
    return mark_safe("".join(parts))  # nosec B703 B308 - all values escaped/numeric above


def bar_chart(items, width=1200, height=280, y_fmt=lambda v: f"{v * 100:.1f}%", title="長條圖"):
    """items: list of (label, value or None). None is labelled N/A (never drawn as 0)."""
    pad_l, pad_r, pad_t, pad_b = 58, 16, 22, 40
    vals = [v for _, v in items if v is not None]
    top, ticks = _nice_ticks(max(vals) if vals else 0)
    n = max(len(items), 1)
    bw = (width - pad_l - pad_r) / n
    gap = max(2.0, bw * 0.22)
    base = height - pad_b
    parts = _svg_open(width, height, title)
    for t in ticks:
        yy = pad_t + (base - pad_t) * (1 - t / top)
        parts.append(f'<line class="{"axis0" if t == 0 else "grid"}" x1="{pad_l}" x2="{width - pad_r}" y1="{yy:.1f}" y2="{yy:.1f}"/>'
                     f'<text class="tick" x="{pad_l - 8}" y="{yy + 4:.1f}" text-anchor="end">{escape(y_fmt(t))}</text>')
    vmax_item = max(range(len(items)), key=lambda i: items[i][1] if items[i][1] is not None else -1) if vals else None
    lstep = max(1, -(-len(items) // 10))
    for i, (lab, v) in enumerate(items):
        x0 = pad_l + bw * i + gap / 2
        w = bw - gap
        cx = x0 + w / 2
        if v is None:
            parts.append(f'<text class="na" x="{cx:.1f}" y="{base - 6}" text-anchor="middle">N/A</text>')
        else:
            h = (base - pad_t) * v / top
            r = min(4.0, w / 2, h)
            # rounded data-end, square at the baseline
            d = (f"M{x0:.1f},{base:.1f} L{x0:.1f},{base - h + r:.1f} Q{x0:.1f},{base - h:.1f} {x0 + r:.1f},{base - h:.1f} "
                 f"L{x0 + w - r:.1f},{base - h:.1f} Q{x0 + w:.1f},{base - h:.1f} {x0 + w:.1f},{base - h + r:.1f} L{x0 + w:.1f},{base:.1f} Z")
            parts.append(f'<path d="{d}" fill="{BAR}"/>')
            parts.append(f'<rect class="hit" x="{pad_l + bw * i:.1f}" y="{pad_t}" width="{bw:.1f}" height="{base - pad_t:.1f}" fill="transparent">'
                         f'<title>{escape(lab)}：{escape(y_fmt(v))}</title></rect>')
            if i == vmax_item:
                parts.append(f'<text class="endlab" x="{cx:.1f}" y="{base - h - 6:.1f}" text-anchor="middle" font-weight="700">{escape(y_fmt(v))}</text>')
        if i % lstep == 0:
            parts.append(f'<text class="tick" x="{cx:.1f}" y="{height - 20}" text-anchor="middle">{escape(lab[:10])}</text>')
    parts.append("</svg>")
    return mark_safe("".join(parts))  # nosec B703 B308 - escaped/numeric only


def stacked_bar(rows, keys, colors, width=1200, height=200, title="分布"):
    """rows: list of (label, {key: share 0..1 or None}); horizontal 100% stacked bars, 2px surface gaps."""
    pad_l, pad_r, bar_h, gap = 116, 16, 24, 14
    height = 34 + len(rows) * (bar_h + gap)
    parts = _svg_open(width, height, title)
    lx = pad_l
    for k, c in zip(keys, colors, strict=True):
        parts.append(f'<rect x="{lx}" y="4" width="11" height="11" rx="2" fill="{c}"/><text class="legend" x="{lx + 16}" y="14">{escape(k)}</text>')
        lx += 16 + 9 * len(k) + 24
    span = width - pad_l - pad_r
    for i, (label, shares) in enumerate(rows):
        yy = 28 + i * (bar_h + gap)
        parts.append(f'<text class="rowlab" x="{pad_l - 10}" y="{yy + bar_h * 0.68:.1f}" text-anchor="end">{escape(label)}</text>')
        x = float(pad_l)
        for k, c in zip(keys, colors, strict=True):
            v = shares.get(k)
            if v is None:
                continue
            w = span * float(v)
            if w <= 0:
                continue
            parts.append(f'<rect x="{x:.1f}" y="{yy}" width="{max(w - 2, 0.5):.1f}" height="{bar_h}" rx="2" fill="{c}">'
                         f'<title>{escape(label)} {escape(k)}：{float(v) * 100:.2f}%</title></rect>')
            if w > 46:
                parts.append(f'<text class="inbar" fill="{_ink_on(c)}" x="{x + w / 2 - 1:.1f}" y="{yy + bar_h * 0.68:.1f}" text-anchor="middle">{float(v) * 100:.1f}%</text>')
            x += w
    parts.append("</svg>")
    return mark_safe("".join(parts))  # nosec B703 B308 - escaped/numeric only
