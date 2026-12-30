"""The drawings of a report as SVG, for paper: what matters is written next to its mark, because nobody can point at paper.

The data has the same shapes as the widgets of a dashboard (see widgets.py): lines, columns and bars.
"""
import datetime
import math

from . import localtime

COLORS = ("#257de0", "#f47230", "#00b894", "#f2a600")        # the same order as in the browser
INK, FAINT, GRID = "#1b2430", "#566274", "#d5dbe3"
WIDE = 760


def _short(v):
    return "%d" % round(v) if abs(v) >= 100 or v == int(v) else ("%.1f" % v if abs(v) >= 1 else "%.2f" % v).rstrip("0").rstrip(".")


def amount(v, unit=""):
    """A number with its unit, as people write it."""
    if v is None:
        return "-"
    if unit == "%":
        if 0 < v < 0.05:
            return "<0.1%"
        if 90 < v < 100:
            return ("%.3f" % v if v > 99.99 else "%.2f" % v).rstrip("0").rstrip(".") + "%"
        return _short(v) + "%"
    if unit == "bit/s":
        from .ports import rate_text
        return rate_text(v)
    if isinstance(v, int) and not unit:
        return "{:,}".format(v)
    return _short(v) + (" " + unit if unit else "")


def _nice(v):
    u = 10.0 ** math.floor(math.log10(v))
    return next(m * u for m in (1, 2, 2.5, 5, 10) if m * u >= v * 0.999)


def label_of(row):
    """What stands below a column: an hour, a day or a month."""
    if row.get("label"):
        return row["label"]
    d = datetime.date(*[int(x) for x in (row.get("date") or row["month"] + "-01").split("-")])
    return d.strftime("%b %Y") if row.get("month") else "%s %d" % (d.strftime("%b"), d.day)


def said(d):
    """The same in words: for the text file, and for whoever cannot see the drawing."""
    unit = d.get("unit", "")
    if d["shape"] == "lines":
        out = []
        for q in d["series"]:
            v = [p[1] for p in q["points"] if p[1] is not None]
            out.append("%s: %s" % (q["name"], "on average %s, lowest %s, highest %s" % (amount(sum(v) / len(v), unit), amount(min(v), unit), amount(max(v), unit)) if v else "not measured"))
        return out
    if d["shape"] == "columns":
        rows = d["rows"]
        if not any(x["value"] is not None for x in rows):
            return ["No data available for this period."]
        # Compact long count charts, but keep measured zeros and gaps distinct.
        if len(rows) > 12 and not unit and all(x["value"] is not None for x in rows):
            rows = [x for x in rows if x["value"]]
            if not rows:
                return ["No events recorded during this period."]
        return ["%s: %s" % (label_of(x), amount(x["value"], unit)) for x in rows]
    return ["%s: %s" % (x["name"], amount(x["value"], unit)) + (" (%s)" % x["text"] if x.get("text") else "") for x in d["rows"]]


def _text(x, y, words, e, anchor="start", color=FAINT, size=12, weight=""):
    return '<text x="%.1f" y="%.1f" text-anchor="%s" font-size="%d" fill="%s"%s>%s</text>' % (x, y, anchor, size, color, ' font-weight="600"' if weight else "", e(words))


def _svg(high, parts, name, e):
    return '<svg viewBox="0 0 %d %d" width="%d" height="%d" role="img" aria-label="%s" font-family="inherit">%s</svg>' % (WIDE, high, WIDE, high, e(name), "".join(parts))


def _times(start, end):
    """[(moment, words)] for the axis: hours of a day, otherwise days."""
    first, out = localtime.parts(start), []
    if end - start <= 36 * 3600:
        for n in range(0, 40, 4):
            t = localtime.moment(first.year, first.month, first.day, 0) + n * 3600
            if start <= t <= end:
                out.append((t, localtime.parts(t).strftime("%H:%M")))
        return out
    step = max(1, int(math.ceil((end - start) / 86400.0 / 8)))
    for n in range(0, int((end - start) // 86400) + 2, step):
        t = localtime.moment(first.year, first.month, first.day + n)
        if start <= t <= end:
            d = localtime.parts(t)
            out.append((t, "%s %d" % (d.strftime("%b"), d.day)))
    return out


def lines(d, e):
    high, unit = 210, d.get("unit", "")
    values = [p[1] for q in d["series"] for p in q["points"] if p[1] is not None]
    if not values:
        return "<p>Nothing was measured.</p>"
    top = _nice(max(1000 if unit == "bit/s" else 1, max(values)))
    top = min(100, top) if unit == "%" else top
    left, right, above, below = 16 + 7 * max(len(amount(top * f, unit)) for f in (0, 0.5, 1)), 12, 10, 26
    span = max(1.0, d["end"] - d["start"])
    x = lambda t: left + (min(d["end"], max(d["start"], t)) - d["start"]) / span * (WIDE - left - right)          # noqa: E731
    y = lambda v: above + (1 - min(v, top) / float(top)) * (high - above - below)          # noqa: E731
    out = []
    for f in (0, 0.5, 1):
        out.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="%s"/>' % (left, WIDE - right, y(top * f), y(top * f), GRID) + _text(left - 7, y(top * f) + 4, amount(top * f, unit), e, "end"))
    for t, words in _times(d["start"], d["end"]):
        if x(t) - left > 16 and WIDE - right - x(t) > 16:
            out.append(_text(x(t), high - 6, words, e, "middle"))
    if d.get("limit") and d["limit"] <= top:
        out.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="%s" stroke-dasharray="5 4"/>' % (left, WIDE - right, y(d["limit"]), y(d["limit"]), FAINT) + _text(WIDE - right, y(d["limit"]) - 4, "warns above " + amount(d["limit"], unit), e, "end"))
    for n, q in enumerate(d["series"][:4]):
        path, before = [], None
        for t, v in q["points"]:
            if v is None:
                before = None
                continue
            path.append("%s%.1f %.1f" % ("L" if before is not None and t - before <= (d.get("gap") or 1e9) else "M", x(t), y(v)) + ("h.1" if before is None else ""))
            before = t
        out.append('<path d="%s" fill="none" stroke="%s" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"%s/>' % ("".join(path), COLORS[n], ' stroke-dasharray="%s"' % ("7 3", "2 4", "9 3 2 3")[n - 1] if n else ""))
    return _svg(high, out, ". ".join(said(d)), e)


def columns(d, e):
    rows, unit, high = d["rows"], d.get("unit", ""), 180
    values = [r["value"] for r in rows if r["value"] is not None]
    if not values:
        return "<p>%s</p>" % e(d.get("empty") or "Nothing was measured.")
    least = min(values)
    base = math.floor(min(least, 99.9) * 10 - 0.5) / 10.0 if d.get("low") and least > 90 else 0
    top = 100 if unit == "%" else _nice(max(4 if not unit else 1, max(values)))
    left, right, above, below = 16 + 7 * max(len(amount(top, unit)), len(amount(base, unit))), 6, 20, 24
    room = (WIDE - left - right) / float(len(rows))
    wide, each = max(3.0, min(46.0, room - 2)), int(math.ceil(len(rows) / 12.0))
    y = lambda v: above + (1 - (v - base) / float(top - base)) * (high - above - below)          # noqa: E731
    out = ['<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="%s"/>' % (left, WIDE - right, y(v), y(v), GRID) + _text(left - 7, y(v) + 4, amount(v, unit), e, "end") for v in (base, top)]
    if base:                                               # bars begin at zero; where the scale does not, points and a line are honest, bars are not
        out.append('<path d="%s" fill="none" stroke="%s" stroke-width="2"/>' % ("".join("%s%.1f %.1f" % ("L" if i else "M", left + room * (i + 0.5), y(r["value"])) for i, r in enumerate(rows) if r["value"] is not None), COLORS[0]))
    for i, r in enumerate(rows):
        mid = left + room * (i + 0.5)
        if r["value"] is not None:
            tall = max(2.0 if r["value"] > base else 0.0, high - below - y(r["value"]))
            if base:
                out.append('<circle cx="%.1f" cy="%.1f" r="4.5" fill="%s"/>' % (mid, y(r["value"]), COLORS[0]))
            elif tall:
                q = min(4.0, wide / 2, tall)
                out.append('<path d="M%.1f %dv%.1fq0 %.1f %.1f %.1fh%.1fq%.1f 0 %.1f %.1fv%.1fz" fill="%s"/>' % (mid - wide / 2, high - below, -(tall - q), -q, q, -q, wide - 2 * q, q, q, q, tall - q, COLORS[0]))
            if r["value"] and room >= 7.5 * len(amount(r["value"], unit)):
                out.append(_text(mid, max(12, high - below - tall - (10 if base else 5)), amount(r["value"], unit), e, "middle", INK, 12, "600"))
        if (len(rows) - 1 - i) % each == 0:
            out.append(_text(mid, high - 6, label_of(r), e, "middle"))
    return _svg(high, out, ". ".join(said(d)), e)


def bars(d, e):
    """One line for each thing: its name, a bar, the number."""
    if not d["rows"]:
        return "<p>%s</p>" % e(d.get("empty") or "Nothing was measured.")
    top, out = float(d.get("max") or max([x["value"] or 0 for x in d["rows"]] + [1e-9])), []
    for x in d["rows"]:
        long = 0 if x["value"] is None else max(1.5 if x["value"] else 0, min(1.0, x["value"] / top) * 300)
        bar = '<rect width="300" height="12" rx="4" fill="#eef1f5"/>' + ('<rect width="%.1f" height="12" rx="%.1f" fill="%s"/>' % (long, min(4, long / 2), COLORS[0]) if long else "")
        out.append('<tr><th scope="row">%s</th><td class="bar"><svg viewBox="0 0 300 12" width="300" height="12" aria-hidden="true">%s</svg></td><td class="number">%s</td><td>%s</td></tr>' % (e(x["name"]), bar, e(amount(x["value"], d.get("unit", ""))), e(x.get("text") or "")))
    return '<table class="bars">%s</table>' % "".join(out)


def draw(d, e):
    """HTML of one drawing with what belongs to it. e: makes text safe for HTML."""
    out = {"lines": lines, "columns": columns, "bars": bars}[d["shape"]](d, e)
    if d["shape"] == "lines" and any(p[1] is not None for q in d["series"] for p in q["points"]):
        dash = ("", ' stroke-dasharray="7 3"', ' stroke-dasharray="2 4"', ' stroke-dasharray="9 3 2 3"')
        out += '<ul class="key">%s</ul>' % "".join('<li><svg viewBox="0 0 26 8" width="26" height="8" aria-hidden="true"><path d="M1 4H25" stroke="%s" stroke-width="2.5"%s/></svg>%s</li>' % (COLORS[n], dash[n], e(words)) for n, words in enumerate(said(d)[:4]))
    return "<figure>%s%s</figure>" % (out, "<figcaption>%s</figcaption>" % e(d["note"]) if d.get("note") else "")
