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
# Semantic encodings, identical on every page
PRODUCT_COLORS = {"信用卡": "#257DE0", "房貸": "#00B894", "個人信貸": "#6A4CE2"}
DPD_COLORS = {"30+": "#C77700", "60+": "#C2452D", "90+": "#7A1420"}               # severity ramp, light -> dark
DPD_BUCKET_COLORS = ["#E3E8EE", "#E8B04B", "#C77700", "#C2452D", "#7A1420"]     # CURRENT neutral, then severity
BAR = "#7FA6CC"       # neutral bars; the maximum is emphasised so the eye lands on it first
BAR_MAX = "#1F5E9E"


def _nice_ticks(vmax, n=4):
    """Round axis maximum and step (1/2/2.5/5 x 10^k) so gridlines land on readable values."""
    if vmax <= 0:
        return 1.0, [0.0, 0.25, 0.5, 0.75, 1.0]
    raw = vmax / n
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    top = step * math.ceil(vmax / step - 1e-9)
    return top, [step * k for k in range(int(round(top / step)) + 1)]


def _lum(hex_color):
    r, g, b = (int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return sum(w * (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4) for w, c in zip((0.2126, 0.7152, 0.0722), (r, g, b), strict=True))


def _contrast(a, b):
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _ink_on(hex_color):
    """Text colour with the higher WCAG contrast on a filled mark."""
    return max(("#14283F", "#FFFFFF"), key=lambda ink: _contrast(ink, hex_color))


def _svg_open(width, height, title, extra=""):
    return [f'<svg viewBox="0 0 {width} {height}" class="chart{extra}" role="img" aria-label="{escape(title)}">',
            f"<title>{escape(title)}</title>"]


def _text_w(s, px=11.5):
    """Approximate rendered width: CJK glyphs ~1 em, Latin/digits ~0.6 em."""
    return sum(px if ord(ch) >= 0x2E80 else px * 0.6 for ch in str(s))


MUTED = "#C3CBD4"


def line_chart(labels, series, width=1200, height=330, y_fmt=lambda v: f"{v * 100:.1f}%", title="走勢圖", highlight=None,
               reference=None, colors=None, dashed=None):
    """series: list of (name, [values or None]). None => gap (not plotted as 0).
    highlight: set of series names emphasised; with > 4 series the others are drawn muted grey and folded into one legend
    entry. reference: (name, values) drawn dashed grey. colors: optional fixed colours per series (semantic encodings)."""
    series = list(series)
    allser = series + ([reference] if reference else [])
    nref = len(allser) - 1 if reference else None
    names = [str(n) for n, _ in allser]
    fold = bool(highlight) and len(series) > 4
    direct = len(allser) <= 4 and len(labels) > 1

    def color(si):
        if si == nref:
            return REFERENCE
        if fold and allser[si][0] not in highlight:
            return MUTED
        if fold:
            return BAR_MAX if not colors else colors[si]   # the one emphasised series: strong, solid, never a repeated hue
        if colors and si < len(colors):
            return colors[si]
        return PALETTE[si % len(PALETTE)]

    def last_point(s):
        for i in range(len(s) - 1, -1, -1):
            if s[i] is not None:
                return s[i]
        return None

    # legend entries: (label, colour, dashed, bold)
    legend = []
    if len(allser) > 1:
        for si, nm in enumerate(names):
            if fold and si != nref and allser[si][0] not in highlight:
                continue
            legend.append((nm, color(si), si == nref or (bool(dashed) and allser[si][0] in dashed), bool(highlight) and allser[si][0] in highlight))
        if fold:
            others = sum(1 for si in range(len(series)) if allser[si][0] not in highlight)
            legend.append((f"其他 {others} 組", MUTED, False, False))
    rows, lx = (1 if legend else 0), 58
    for nm, *_ in legend:
        w = 34 + _text_w(nm, 12)
        if lx + w > width - 10:
            rows, lx = rows + 1, 58
        lx += w
    pad_l, pad_b = 58, 34
    pad_t = 16 + 18 * rows
    pad_r = 22
    if direct:
        lab_w = [_text_w(f"{nm} {y_fmt(last_point(s))}") for nm, s in allser if last_point(s) is not None]
        pad_r = 16 + min(max(lab_w, default=0), width * 0.3)
    vals = [v for _, s in allser for v in s if v is not None]
    if not vals:   # an empty plot looks like a bug: say why instead
        return mark_safe("".join(_svg_open(width, 120, title)) +  # nosec B703 B308 - constant text
                         f'<text class="legend" x="{width / 2:.0f}" y="64" text-anchor="middle">樣本不足（每點需至少 30 筆），此圖沒有可顯示的資料點。</text></svg>')
    top, ticks = _nice_ticks(max(vals))
    n = max(len(labels), 2)
    x = lambda i: pad_l + (width - pad_l - pad_r) * i / (n - 1)  # noqa: E731
    y = lambda v: pad_t + (height - pad_t - pad_b) * (1 - v / top)  # noqa: E731
    parts = _svg_open(width, height, title)
    for t in ticks:
        cls = "axis0" if t == 0 else "grid"
        parts.append(f'<line class="{cls}" x1="{pad_l}" x2="{width - pad_r:.1f}" y1="{y(t):.1f}" y2="{y(t):.1f}"/>'
                     f'<text class="tick" x="{pad_l - 8}" y="{y(t) + 4:.1f}" text-anchor="end">{escape(y_fmt(t))}</text>')
    if labels:   # pixel-based spacing, anchored on the latest period so it is always labelled
        need = max(_text_w(lab, 11) for lab in labels) + 14
        step = max(1, math.ceil(need / ((width - pad_l - pad_r) / max(n - 1, 1))))
        for i in range(len(labels) - 1, -1, -step):
            half = _text_w(labels[i], 11) / 2
            anchor = "end" if x(i) + half > width - 2 else ("start" if x(i) - half < 2 else "middle")   # never past the edge
            xx = min(x(i), width - 2.0) if anchor == "end" else max(x(i), 2.0) if anchor == "start" else x(i)
            parts.append(f'<text class="tick" x="{xx:.1f}" y="{height - 10}" text-anchor="{anchor}">{escape(labels[i])}</text>')

    order = sorted(range(len(allser)), key=lambda si: (bool(highlight) and allser[si][0] in highlight))  # emphasised on top
    ends = []
    for si in order:
        name, s = allser[si]
        c = color(si)
        is_ref = si == nref
        emph = bool(highlight) and name in highlight
        muted = fold and not emph and not is_ref
        is_dashed = bool(dashed) and name in dashed       # e.g. control limits: dashed, no point markers
        sw = 3.2 if emph else (1.2 if muted else (1.6 if highlight else 2))
        dash = ' stroke-dasharray="6 4"' if is_ref or is_dashed or (si >= len(PALETTE) and not muted and not emph) else ""
        sw = 1.4 if is_dashed else sw
        seg, last = [], None
        for i, v in enumerate(s):
            if v is None:
                if len(seg) > 1:
                    parts.append(f'<polyline class="ln" fill="none" stroke="{c}" stroke-width="{sw}"{dash} points="{" ".join(seg)}"/>')
                seg = []
                continue
            seg.append(f"{x(i):.1f},{y(v):.1f}")
            last = (i, v)
        if len(seg) > 1:
            parts.append(f'<polyline class="ln" fill="none" stroke="{c}" stroke-width="{sw}"{dash} points="{" ".join(seg)}"/>')
        for i, v in enumerate(s):
            if v is None:
                continue
            r = 4 if emph or (not highlight and len(labels) <= 24) else 2.6
            if not muted and not is_dashed and ((i, v) == last or emph or not highlight):
                parts.append(f'<circle cx="{x(i):.1f}" cy="{y(v):.1f}" r="{r}" fill="{c}" stroke="#fff" stroke-width="2"/>')
            parts.append(f'<circle class="hit" cx="{x(i):.1f}" cy="{y(v):.1f}" r="9" fill="transparent">'
                         f'<title>{escape(name)} · {escape(labels[i])}：{escape(y_fmt(v))}</title></circle>')
        if last is not None:
            ends.append([y(last[1]), x(last[0]), name, last[1], c, emph])
    if direct and ends:   # direct end labels, de-collided by nudging
        ends.sort(key=lambda e: e[0])
        for k in range(1, len(ends)):
            ends[k][0] = max(ends[k][0], ends[k - 1][0] + 14)
        for ly, lx_, name, v, _c, emph in ends:
            wt = ' font-weight="700"' if emph else ""
            text = f"{name} {y_fmt(v)}" if len(allser) > 1 else y_fmt(v)
            if lx_ + 8 + _text_w(text) > width:
                text = y_fmt(v)
            parts.append(f'<text class="endlab" x="{lx_ + 8:.1f}" y="{ly + 4:.1f}"{wt}>{escape(text)}</text>')
    elif highlight and ends:
        for ly, lx_, name, v, _c, emph in ends:
            if emph:
                anchor = "end" if lx_ + 8 + _text_w(f"{name} {y_fmt(v)}") > width else "start"
                parts.append(f'<text class="endlab" x="{lx_ + (8 if anchor == "start" else -8):.1f}" y="{ly - 8:.1f}" font-weight="700" '
                             f'text-anchor="{anchor}">{escape(name)} {escape(y_fmt(v))}</text>')
    lx, ly = pad_l, 6   # legend: line key + name in text ink (none for a single series; the heading names it)
    for nm, c, dsh, bold in legend:
        w = 34 + _text_w(nm, 12)
        if lx + w > width - 10:
            lx, ly = pad_l, ly + 18
        dash = ' stroke-dasharray="5 3"' if dsh else ""
        b = ' font-weight="700"' if bold else ""
        parts.append(f'<line x1="{lx}" x2="{lx + 18}" y1="{ly + 7}" y2="{ly + 7}" stroke="{c}" stroke-width="3" stroke-linecap="round"{dash}/>'
                     f'<text class="legend" x="{lx + 24}" y="{ly + 11}"{b}>{escape(nm)}</text>')
        lx += w
    parts.append("</svg>")
    return mark_safe("".join(parts))  # nosec B703 B308 - all values escaped/numeric above


def bar_chart(items, width=1200, height=280, y_fmt=lambda v: f"{v * 100:.1f}%", title="長條圖", emphasize=True):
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
    lstep = max(1, math.ceil((max((_text_w(lab, 10) for lab, _ in items), default=0) + 12) / bw))
    for i, (lab, v) in enumerate(items):
        w = min(bw - gap, 72.0)                       # a lone bar stays a bar, not a block
        x0 = pad_l + bw * i + (bw - w) / 2
        cx = x0 + w / 2
        if v is None:
            parts.append(f'<text class="na" x="{cx:.1f}" y="{base - 6}" text-anchor="middle">N/A</text>')
        else:
            h = (base - pad_t) * v / top
            r = min(4.0, w / 2, h)
            # rounded data-end, square at the baseline
            d = (f"M{x0:.1f},{base:.1f} L{x0:.1f},{base - h + r:.1f} Q{x0:.1f},{base - h:.1f} {x0 + r:.1f},{base - h:.1f} "
                 f"L{x0 + w - r:.1f},{base - h:.1f} Q{x0 + w:.1f},{base - h:.1f} {x0 + w:.1f},{base - h + r:.1f} L{x0 + w:.1f},{base:.1f} Z")
            parts.append(f'<path d="{d}" fill="{BAR_MAX if emphasize and i == vmax_item and len(vals) > 1 else BAR}"/>')
            parts.append(f'<rect class="hit" x="{pad_l + bw * i:.1f}" y="{pad_t}" width="{bw:.1f}" height="{base - pad_t:.1f}" fill="transparent">'
                         f'<title>{escape(lab)}：{escape(y_fmt(v))}</title></rect>')
            if i == vmax_item:
                parts.append(f'<text class="endlab" x="{cx:.1f}" y="{base - h - 6:.1f}" text-anchor="middle" font-weight="700">{escape(y_fmt(v))}</text>')
        if (len(items) - 1 - i) % lstep == 0:
            room = bw * lstep - 6          # never cut a label that fits; only shorten (with …) when it truly does not
            shown = lab
            while _text_w(shown, 10) > room and len(shown) > 2:
                shown = shown[:-2] + "…"
            parts.append(f'<text class="tick" x="{cx:.1f}" y="{height - 20}" text-anchor="middle">{escape(shown)}</text>')
    parts.append("</svg>")
    return mark_safe("".join(parts))  # nosec B703 B308 - escaped/numeric only


def stacked_bar(rows, keys, colors, width=1200, height=200, title="分布", tail=None, labels=None):
    """rows: list of (label, {key: share 0..1 or None}); horizontal 100% stacked bars, 2px surface gaps.
    tail: optional callable(shares) -> short text printed right of each bar (e.g. delinquent total)."""
    pad_l, pad_r, bar_h, gap = 116, (130 if tail else 16), 24, 14
    height = 34 + len(rows) * (bar_h + gap)
    parts = _svg_open(width, height, title)
    lx = pad_l
    names = dict(zip(keys, labels or keys, strict=True))     # display names may differ from the data keys
    for k, c in zip(keys, colors, strict=True):
        parts.append(f'<rect x="{lx}" y="4" width="11" height="11" rx="2" fill="{c}"/><text class="legend" x="{lx + 16}" y="14">{escape(names[k])}</text>')
        lx += 16 + _text_w(names[k], 12) + 24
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
                         f'<title>{escape(label)} {escape(names[k])}：{float(v) * 100:.2f}%</title></rect>')
            if w > 46:
                parts.append(f'<text class="inbar" fill="{_ink_on(c)}" x="{x + w / 2 - 1:.1f}" y="{yy + bar_h * 0.68:.1f}" text-anchor="middle">{float(v) * 100:.1f}%</text>')
            x += w
        if tail:
            parts.append(f'<text class="endlab" x="{width - pad_r + 10}" y="{yy + bar_h * 0.68:.1f}" font-weight="700">{escape(tail(shares))}</text>')
    parts.append("</svg>")
    return mark_safe("".join(parts))  # nosec B703 B308 - escaped/numeric only
