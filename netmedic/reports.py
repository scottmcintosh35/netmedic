"""Reports: about one run in plain English or with everything, and how every report is written as text, table or printable page."""
import base64
import csv
import hashlib
import html
import io
import time

from . import reportdraw, results, settings
from .core import VERSION, human_time
from .privacy import Redactor

STYLE = """
:root{color-scheme:light}*{box-sizing:border-box}
body{margin:0;background:#eef1f5;color:#1b2430;font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:820px;margin:24px auto;background:#fff;border:1px solid #d5dbe3;border-radius:10px;padding:32px}
header{display:flex;justify-content:space-between;gap:16px;border-bottom:2px solid #1f5fbf;padding-bottom:14px;margin-bottom:20px}
h1{font-size:22px;margin:0}h2{font-size:16px;margin:24px 0 8px}header p{margin:2px 0 0;color:#566274}
.status{border-left:5px solid #7a8696;background:#f4f6f9;padding:12px 16px;border-radius:0 8px 8px 0}.status b{display:block;font-size:17px}
.healthy{border-color:#1a7f43}.attention{border-color:#b26a00}.problem{border-color:#c22f2f}
table{border-collapse:collapse;width:100%;font-size:13.5px}th,td{text-align:left;padding:6px 10px 6px 0;border-bottom:1px solid #e3e7ec;vertical-align:top;overflow-wrap:anywhere}
td{min-width:88px}td:first-child{min-width:150px}th{color:#566274;font-weight:600}.pairs th{width:200px}ul,ol{margin:0;padding-left:22px}li{margin:4px 0}
svg{max-width:100%;height:auto}td{font-variant-numeric:tabular-nums}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:12px/1.45 ui-monospace,Consolas,monospace;background:#f4f6f9;padding:12px;border-radius:8px}
.brand{display:flex;gap:16px;align-items:center}.brand img{max-width:180px;max-height:64px}.over{font-size:13px;letter-spacing:.02em}
.figures{display:flex;flex-wrap:wrap;gap:10px;margin:0}.figures div{flex:1 1 130px;border:1px solid #d5dbe3;border-radius:8px;padding:10px 12px}.figures dt{color:#566274;font-size:12.5px}.figures dd{margin:2px 0 0;font-size:20px;font-weight:650}.figures small{display:block;font-size:12px;font-weight:400;color:#566274}
figure{margin:0}figcaption,.note{color:#566274;font-size:12.5px;margin:4px 0 0}.key{list-style:none;display:flex;flex-wrap:wrap;gap:4px 20px;padding:0;margin:4px 0 0;font-size:13px}.key svg{margin-right:7px;vertical-align:middle}
.bars th{width:210px;color:#1b2430}.bars .bar{width:300px;vertical-align:middle}.bars .number{white-space:nowrap;font-weight:600}
.found{list-style:none;padding:0}.found li{border-left:4px solid #7a8696;padding:4px 0 4px 12px;margin:8px 0}.found li.healthy{border-color:#1a7f43}.found li.attention{border-color:#b26a00}.found li.problem{border-color:#c22f2f}
.part{border-top:2px solid #d5dbe3;padding-top:18px;font-size:19px;margin-top:36px}.wide{max-width:1180px}.wide td,.wide td:first-child{min-width:0}.wide table{font-size:12.5px}
footer{margin-top:28px;color:#566274;font-size:13px}button{font:inherit;padding:8px 16px;border:0;border-radius:8px;background:#1f5fbf;color:#fff;cursor:pointer}
button:focus-visible{outline:3px solid #9cc0ff;outline-offset:2px}
@page wide{size:landscape}
@media print{body{background:#fff;font-size:12.5px;line-height:1.45}h2{margin:16px 0 6px;font-size:14.5px}h1{font-size:20px}td,th{padding:4px 8px 4px 0;font-size:12px}figure>svg{width:auto;height:150px}.wide{page:wide}.part{break-before:page;border:0}section>h2{break-after:avoid}figure,.figures,.status{break-inside:avoid}*{print-color-adjust:exact;-webkit-print-color-adjust:exact}main{margin:0;border:0;padding:0;max-width:none}button{display:none}pre,table{page-break-inside:auto}tr,li{page-break-inside:avoid}}
@media(max-width:600px){main{margin:0;border:0;border-radius:0;padding:18px}header{flex-direction:column}}
"""


def _own_style(brand):
    return "header{border-color:%s}button{background:%s;color:%s}" % (brand["accent"], brand["accent"], brand["accent_text"]) if brand and brand.get("accent") else ""


def policy(brand=None):
    """What a report may load: nothing but its own styles, the picture inside of it, and the script behind its print button."""
    styles = " ".join("'sha256-%s'" % base64.b64encode(hashlib.sha256(x.encode()).digest()).decode() for x in (STYLE, _own_style(brand)) if x)
    return "default-src 'none'; style-src %s; script-src 'self'; %sbase-uri 'none'; form-action 'none'; frame-ancestors 'none'" % (styles, "img-src data:; " if brand and brand.get("logo") else "")


CSP = policy()
MEASURED = [("link_mbit", "Speed of the network cable", "%d Mbit/s"), ("link_errors", "Errors on the network cable since the start", "%d"), ("gateway_ms", "Delay to the router", "%.1f ms"), ("gateway_loss", "Lost on the way to the router", "%.1f%%"),
            ("gateway_jitter_ms", "Jitter to the router", "%.1f ms"), ("internet_ms", "Delay to the internet", "%.0f ms"), ("internet_loss", "Lost on the way to the internet", "%.1f%%"), ("internet_jitter_ms", "Jitter to the internet", "%.1f ms"),
            ("dns_ms", "Name lookup", "%.0f ms"), ("web_ms", "Test website", "%.0f ms"), ("target_ms", "Delay to the destination", "%.1f ms"), ("target_loss", "Lost on the way to the destination", "%.1f%%"),
            ("target_jitter_ms", "Jitter to the destination", "%.1f ms"), ("connect_ms", "Opening the connection", "%.1f ms"), ("first_byte_ms", "First answer of the page", "%.0f ms"), ("page_ms", "Complete page", "%.0f ms"),
            ("page_status", "Status of the page", "%d"), ("mos", "Estimated call quality (1 to 4.4)", "%.1f")]


def report_id(run):
    return "NM-%s-%s" % (time.strftime("%Y%m%d", time.gmtime(run["started"])), run["id"][:6].upper())


def when(seconds, config=None):
    """A time in the administrator's time zone and format; without a zone, in the server's."""
    s, zone = config or settings.current(), ""
    if seconds is None:
        return "-"
    stamp = time.localtime(seconds)
    if s["timezone"]:
        try:
            import datetime
            import zoneinfo                                # Python 3.9 and later; before that the server's zone is used
            t = datetime.datetime.fromtimestamp(seconds, zoneinfo.ZoneInfo(s["timezone"]))
            stamp, zone = t.timetuple(), t.tzname()
        except (ImportError, OSError, ValueError, LookupError):
            pass
    pattern = "%m/%d/%Y %I:%M:%S %p" if s["time_format"] == "12" else "%Y-%m-%d %H:%M:%S"
    return "%s %s" % (time.strftime(pattern, stamp), zone or time.strftime("%Z", stamp))


def public_result(result, names=()):
    """A result as a standard user may see it: plain words and measured values, no addresses, commands or configuration."""
    if not result:
        return None
    findings = [{k: i[k] for k in ("severity", "status", "code", "category", "title", "explanation", "actions", "confidence", "contact_it", "stage", "time")} for i in result["findings"]]
    out = {k: result.get(k) for k in ("schema", "kind", "problem", "target", "started", "ended", "status", "status_text", "confidence", "headline", "meaning", "actions", "when", "contact_it", "failures",
                                      "warnings", "measurements", "steps", "limits", "watched", "call")}
    health = result.get("health")
    if health:
        # a deduction quotes technical text; the part and the points are enough here
        out["health"] = dict(health, deductions=[{"part": d["part"], "points": d["points"], "why": None} for d in health.get("deductions", [])])
    else:
        out["health"] = None
    out["findings"] = findings
    out["stages"] = [dict({k: s[k] for k in ("id", "label", "what", "status", "summary", "findings", "on_path")}, name=s["name"] if s["id"] == "destination" else None) for s in result["stages"]]
    return Redactor(names, internal=True).tree(out)


def plain_findings(result):
    seen, out = set(), []
    for i in sorted(result["findings"], key=lambda i: {"bad": 0, "warn": 1}.get(i["severity"], 2)):
        if i["severity"] in ("bad", "warn") and i["title"] not in seen:
            seen.add(i["title"])
            out.append("%s: %s. %s" % (results.STATUS[i["status"]], i["title"], i["explanation"]))
    good = list(dict.fromkeys(i["title"] for i in result["findings"] if i["severity"] == "ok"))
    return [x.strip() for x in out], good


def output_text(events):
    """The technical output of a run as plain text, like in a terminal."""
    out, marks = [], {"ok": "+", "warn": "!", "bad": "X", "info": ".", "skip": "-"}
    for e in events or ():
        kind = e.get("t")
        if kind == "head":
            out += ["", e["text"]]
        elif kind == "item":
            out.append("  %s %s" % (marks.get(e["severity"], " "), e["text"]))
            out += ["      " + h for h in (e.get("hint") or "").split("\n") if h]
        elif kind == "line":
            out.append(e["text"])
        elif kind == "pairs":
            width = max([len(str(k)) for k, _ in e["rows"]] or [0])
            out += ["  %s  %s" % (str(k).ljust(width), v) for k, v in e["rows"]]
        elif kind == "table":
            rows = [e["headers"]] + [[str(c[0]) for c in r] for r in e["rows"]]
            widths = [max(len(str(r[i])) for r in rows) for i in range(len(e["headers"]))]
            out += ["  " + "  ".join(str(c).ljust(w) for c, w in zip(r, widths)).rstrip() for r in rows]
    return "\n".join(out).strip("\n")


def build(run, kind="user", hide=True, output=False, names=(), events=None):
    """{"id", "title", "status", "sections": [...]}: what every format and the preview on the page show."""
    config, r, tech = settings.current(), run.get("result"), kind == "technician"
    status = run["status"]
    facts = [["Report ID", report_id(run)], ["Date and time", when(run["started"], config)], ["Tested from", "NetMedic server" if hide else "%s (NetMedic server)" % ((r or {}).get("host") or run.get("host") or "unknown")],
             ["Problem", (r or {}).get("problem") or run["title"]]]
    if r and r.get("target"):
        facts.append(["Tested", r["target"]])
    if run.get("note"):
        facts.append(["In the user's words", run["note"]])
    if run.get("ended"):
        facts.append(["Duration", human_time(run["ended"] - run["started"])])
    sections = [{"type": "pairs", "title": None, "rows": facts}]
    headline = r["headline"] if r else run.get("verdict") or ""
    sections.append({"type": "status", "title": "Overall result", "status": status, "label": results.STATUS[status], "text": headline, "more": r["meaning"] if r else ""})
    if r:
        trouble, good = plain_findings(r)
        if trouble:
            sections.append({"type": "list", "title": "What was found", "rows": trouble})
        if good:
            sections.append({"type": "list", "title": "What works", "rows": good})
        if r["actions"]:
            sections.append({"type": "steps", "title": "What you can do", "rows": r["actions"]})
        sections.append({"type": "text", "title": "Does IT need to help?", "text": ("Yes. " if r["contact_it"] else "Not at the moment. ") + r["when"]})
        if r.get("limits"):
            sections.append({"type": "list", "title": "What this test cannot see", "rows": r["limits"]})
        watched = r.get("watched")
        if watched and watched["interruptions"]:
            sections.append({"type": "table", "title": "Interruptions", "headers": ["Part", "Began", "Lasted"],
                             "rows": [[i["name"], when(i["start"], config), human_time(i["seconds"]) + (" (still going on)" if i["ongoing"] else "")] for i in watched["interruptions"]]})
    if tech:
        if r:
            sections.append({"type": "pairs", "title": "Diagnosis", "rows": [["Status", results.STATUS[status]], ["Confidence", results.CONFIDENCE[r["confidence"]]], ["Problems", str(r["failures"])], ["Warnings", str(r["warnings"])]] + (
                [["Root cause", "%s: %s" % (r["root_cause"]["code"], r["root_cause"]["text"])]] if r.get("root_cause") else []) + (
                [["Health score", "%d of 100" % r["health"]["score"]]] if r.get("health") and r["health"].get("score") is not None else [])})
            if r.get("health") and r["health"].get("deductions"):
                sections.append({"type": "table", "title": "Health score: deductions", "headers": ["Part", "Points", "Why"], "rows": [[d["part"], "-%g" % d["points"], d["why"]] for d in r["health"]["deductions"]]})
            measured = [[label, text % r["measurements"][k]] for k, label, text in MEASURED if r["measurements"].get(k) is not None]
            if measured:
                sections.append({"type": "pairs", "title": "Measured", "rows": measured})
            if watched:
                sections.append({"type": "table", "title": "While watching", "headers": ["Part", "Tests", "Failed", "Interruptions", "Average", "Highest"],
                                 "rows": [[t["name"], t["tests"], "%d (%.1f%%)" % (t["failed"], t["loss_percent"] or 0), t["interruptions"], "%.0f ms" % t["avg_ms"] if t["avg_ms"] is not None else "-", "%.0f ms" % t["max_ms"] if t["max_ms"] is not None else "-"]
                                          for t in watched["targets"]]})
            sections.append({"type": "table", "title": "Result codes", "headers": ["Code", "Status", "Confidence", "Technical finding", "Observed", "Expected"],
                             "rows": [[i["code"], results.STATUS[i["status"]] if i["severity"] != "info" else "Information", results.CONFIDENCE[i["confidence"]], i["text"] + ("\n" + i["fix"] if i["fix"] and i["severity"] in ("bad", "warn") else ""),
                                       i["observed"] or "-", i["expected"] or "-"] for i in r["findings"]]})
        net = run.get("network")
        if net:
            sections.append({"type": "pairs", "title": "Network configuration", "rows": [["Gateway", "%s on %s" % (net["gateway"], net["gateway_iface"]) if net.get("gateway") else "none"], ["DNS servers", ", ".join(net["dns"]) or "none"]] + [
                ["Interface " + l["name"], "%s, %s" % ("up" if l["up"] else "down", ", ".join(l["addresses"]) or "no address")] for l in net["links"]]})
        sections.append({"type": "pairs", "title": "Run", "rows": [["Command", "netmedic " + run["title"] if not run.get("problem") else "guided test: " + run["problem"]], ["Exit code", str(run.get("code"))], ["Started by", run.get("owner") or "-"], ["NetMedic", VERSION]]})
        if output and events:
            sections.append({"type": "pre", "title": "Technical output", "text": output_text(events)})
    report = {"id": report_id(run), "kind": kind, "title": "Technician report" if tech else "Network test report", "status": status, "status_text": results.STATUS[status], "hidden": bool(hide), "version": VERSION, "sections": sections}
    return Redactor(names, internal=not tech).tree(report) if hide else report


def as_text(report):
    out = ["NetMedic: %s" % report["title"], "=" * 60]
    for s in report["sections"]:
        out += ["", s["title"].upper()] if s["title"] else []
        if s["type"] == "pairs":
            width = max(len(k) for k, _ in s["rows"])
            out += ["%s  %s" % (k.ljust(width), str(v).replace("\n", "\n" + " " * (width + 2))) for k, v in s["rows"]]
        elif s["type"] == "status":
            out += [x for x in ("%s: %s" % (s["label"], s["text"]) if s["text"] else s["label"], s["more"]) if x]
        elif s["type"] == "list":
            out += ["- " + x for x in s["rows"]]
        elif s["type"] == "steps":
            out += ["%d. %s" % (n, x) for n, x in enumerate(s["rows"], 1)]
        elif s["type"] in ("text", "pre"):
            out.append(s["text"])
        elif s["type"] == "figures":
            out += ["- %s: %s" % (f["label"], f["text"]) + (" (%s)" % f["note"] if f.get("note") else "") for f in s["rows"]]
        elif s["type"] == "found":
            out += ["- %s: %s" % (f["label"], f["text"]) for f in s["rows"]]
        elif s["type"] == "chart":
            out += ["- " + x for x in reportdraw.said(s["data"])] + ([s["data"]["note"]] if s["data"].get("note") else [])
        elif s["type"] == "days":
            for r in s["rows"]:
                bad = ["%s (%s)" % (d, c["text"]) for d, c in zip(s["days"], r["cells"]) if c["status"] not in ("healthy", "untested")]
                out.append("- %s: %s" % (r["name"], "interruptions on " + ", ".join(bad) if bad else "no interruption on any day" if any(c["status"] == "healthy" for c in r["cells"]) else "not watched"))
        elif s["type"] == "table":
            for r in s["rows"]:
                out.append("- " + "; ".join("%s: %s" % (h, str(c).replace("\n", " / ")) for h, c in zip(s["headers"], r) if c not in ("-", "", None)))
            out += [s["empty"]] if not s["rows"] and s.get("empty") else []
        out += [s["note"]] if s.get("note") else []
    return "\n".join(out) + "\n"


def as_csv(report):
    """The main table of a report for a spreadsheet. A text that a spreadsheet would take for a formula gets an apostrophe in front."""
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\r\n")
    for row in [report["values"]["headers"]] + report["values"]["rows"]:
        w.writerow(["" if c is None else "'" + c if isinstance(c, str) and c[:1] in ("=", "+", "-", "@", "\t", "\r") else c for c in row])
    return "\ufeff" + out.getvalue()


def for_it(run, result, report):
    """Short text for an e-mail or a ticket: enough for IT to find the run and to understand it."""
    codes = [i["code"] for i in (result or {}).get("findings", []) if i["severity"] in ("bad", "warn")]
    facts = dict(report["sections"][0]["rows"])
    lines = ["NetMedic result %s" % report["id"], "%s, %s" % (facts["Date and time"], facts["Tested from"]), "Problem: %s" % facts["Problem"]]
    lines += ["%s: %s" % (k, facts[k]) for k in ("Tested", "In the user's words") if k in facts]
    status = report["sections"][1]
    lines += ["Result: %s%s" % (status["label"], ". " + status["text"] if status["text"] else ""), status["more"]]
    lines += ["Codes: " + ", ".join(dict.fromkeys(codes))] if codes else []
    return "\n".join(x for x in lines if x) + "\n"


DAY_COLORS = {"healthy": "#1a7f43", "attention": "#d98a00", "problem": "#c22f2f", "untested": "#d5dbe3"}


def _days(s, e):
    """One small box for each day; its height tells good from bad too, so that it also works without colors."""
    n, rows = len(s["days"]), []
    for r in s["rows"]:
        boxes = "".join('<rect x="%d" y="%d" width="14" height="%d" rx="2" fill="%s"><title>%s: %s</title></rect>' % (
            i * 17, {"healthy": 0, "attention": 6, "problem": 12, "untested": 20}[c["status"]], {"healthy": 24, "attention": 18, "problem": 12, "untested": 4}[c["status"]], DAY_COLORS[c["status"]], e(d), e(c["text"]))
            for i, (d, c) in enumerate(zip(s["days"], r["cells"])))
        bad = ", ".join("%s %s" % (d, c["text"]) for d, c in zip(s["days"], r["cells"]) if c["status"] in ("attention", "problem"))
        rows.append('<tr><th scope="row">%s</th><td><svg viewBox="0 0 %d 24" width="%d" height="24" role="img" aria-label="%s">%s</svg></td></tr>' % (e(r["name"]), n * 17, n * 17, e(bad or "no interruption"), boxes))
    return '<table class="pairs">%s</table><p>From %s to %s, one box for each day. Full green: no interruption. Shorter, orange: under 1%% of the day down. Short, red: more than that. Gray line: not watched.</p>' % ("".join(rows), e(s["days"][0]), e(s["days"][-1]))


def as_html(report, brand=None):
    """One self-contained page. It loads nothing but, when it is opened from the server, the small script behind its print button. brand: from branding.letterhead()."""
    e = lambda x: html.escape(str("-" if x is None else x)).replace("\n", "<br>")
    out = []
    for s in report["sections"]:
        out.append("<section>" + ("<h2>%s</h2>" % e(s["title"]) if s["title"] else ""))
        if s["type"] == "pairs":
            out.append('<table class="pairs">%s</table>' % "".join('<tr><th scope="row">%s</th><td>%s</td></tr>' % (e(k), e(v)) for k, v in s["rows"]))
        elif s["type"] == "status":
            out.append('<div class="status %s"><b>%s%s</b>%s</div>' % (s["status"], e(s["label"]), ": " + e(s["text"]) if s["text"] else "", e(s["more"])))
        elif s["type"] in ("list", "steps"):
            tag = "ul" if s["type"] == "list" else "ol"
            out.append("<%s>%s</%s>" % (tag, "".join("<li>%s</li>" % e(x) for x in s["rows"]), tag))
        elif s["type"] == "text":
            out.append("<p>%s</p>" % e(s["text"]))
        elif s["type"] == "pre":
            out.append("<pre>%s</pre>" % html.escape(s["text"]))
        elif s["type"] == "days":
            out.append(_days(s, e))
        elif s["type"] == "part":
            out[-1] = '<section><h2 class="part">%s</h2>' % e(s["title"])
        elif s["type"] == "figures":
            out.append('<dl class="figures">%s</dl>' % "".join("<div><dt>%s</dt><dd>%s%s</dd></div>" % (e(f["label"]), e(f["text"]), "<small>%s</small>" % e(f["note"]) if f.get("note") else "") for f in s["rows"]))
        elif s["type"] == "found":
            out.append('<ul class="found">%s</ul>' % "".join('<li class="%s"><b>%s:</b> %s</li>' % (f["status"], e(f["label"]), e(f["text"])) for f in s["rows"]))
        elif s["type"] == "chart":
            out.append(reportdraw.draw(s["data"], e))
        elif s["type"] == "table" and not s["rows"]:
            out.append("<p>%s</p>" % e(s.get("empty") or "Nothing."))
        elif s["type"] == "table":
            out.append("<table><thead><tr>%s</tr></thead><tbody>%s</tbody></table>" % ("".join('<th scope="col">%s</th>' % e(h) for h in s["headers"]), "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % e(c) for c in r) for r in s["rows"])))
        out.append(('<p class="note">%s</p>' % e(s["note"]) if s.get("note") else "") + "</section>")
    b = brand or {}
    logo = '<img src="data:%s;base64,%s" alt="%s">' % (b["logo"][0], base64.b64encode(b["logo"][1]).decode(), e(b.get("organization") or "Logo")) if b.get("logo") else ""
    over = " · ".join(x for x in (b.get("organization"), b.get("header")) if x)
    return ('<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>%s %s</title><style>%s</style>%s</head><body><main%s>'
            '<header><div class="brand">%s<div>%s<h1>%s</h1><p>%s</p></div></div><div id="print"></div></header>%s<footer>%sMade by NetMedic %s%s.%s</footer></main><script src="/print.js"></script></body></html>\n') % (
        e(report["title"]), e(report["id"]), STYLE, "<style>%s</style>" % _own_style(b) if _own_style(b) else "", ' class="wide"' if report.get("wide") else "", logo, '<p class="over">%s</p>' % e(over) if over else "", e(report["title"]), e(report["id"]), "".join(out),
        e(b["footer"]) + "<br>" if b.get("footer") else "", e(report["version"]), " on " + e(when(report["created"])) if report.get("created") else "", " Private details are replaced by placeholders." if report["hidden"] else "")
