"""Widgets for everybody who needs help, and about NetMedic itself: tests, contacts, changes, its server and its backups."""
import os
import shutil
from urllib.parse import quote

from . import branding, results, workflows
from .monitoring import PERIODS
from .widgets import off, widget
from .widgetsnet import MINUTE_TEXT

GOOD, WARN = 75, 90                                    # percent of memory, disk or processor from which it is worth a look, and from which it is a problem


# --- for everybody --------------------------------------------------------------------------------------------------------

@widget("help", "Common troubleshooting options", "For everybody", "Buttons that begin a guided test.", need="solve", size=(12, 3), icon="wrench",
        options=[{"key": "show", "label": "Show", "kind": "choice", "choices": [["common", "The most common ones"], ["all", "All guided tests"]], "default": "common"}])
def shortcuts(r, f, o):
    common = ("internet", "slow", "website", "email", "printer", "share", "health")
    return {"shape": "actions", "actions": [{"title": w["title"], "text": w["short"], "icon": w["icon"], "link": "#/solve/" + w["id"]} for w in workflows.WORKFLOWS if o["show"] == "all" or w["id"] in common], "link": None}


@widget("runs", "Recent diagnostic results", "For everybody", "The last tests that people have run, with their result.", need="solve", size=(6, 4), filters=("severity",), icon="history")
def runs(r, f, o):
    everything = r.may("all runs")
    rows = [j for j in sorted((j for j in list(r.app.jobs.values()) if j.ended and j.result and (everything or j.owner == r.who["name"])), key=lambda j: -j.ended) if not f.get("severity") or j.status == "problem" or f["severity"] == "attention" and j.status == "attention"]
    return {"shape": "list", "rows": [dict(_run(r, j), time=j.ended) for j in rows[:20]], "total": len(rows), "empty": "No test has been run yet.", "link": "#/runs"}


def _run(r, j):
    s = j.summary(r.technical)
    return {"status": j.status if j.status in ("healthy", "attention", "problem") else "untested", "title": s["title"], "text": s["headline"] or results.STATUS.get(j.status, ""), "note": j.owner if r.people and r.may("all runs") else "", "link": "#/job/" + j.id}


@widget("reported", "Recently reported problems", "Incidents and warnings", "Guided tests of the last days that found something, with what the person wrote.", need="all runs", size=(6, 4), filters=("range",), icon="user")
def reported(r, f, o):
    period = f.get("range", "7d")
    rows = sorted((j for j in list(r.app.jobs.values()) if j.ended and j.problem and j.result and j.status in ("problem", "attention") and j.ended > r.now - PERIODS[period][1]), key=lambda j: -j.ended)
    return {"shape": "list", "rows": [dict(_run(r, j), time=j.ended, text=(j.note if r.technical else "") or (j.result or {}).get("headline") or "") for j in rows[:20]], "total": len(rows), "good": True, "empty": "Nobody has reported a problem in %s." % MINUTE_TEXT[period], "note": "In %s." % MINUTE_TEXT[period], "link": "#/runs"}


def _brand(r):
    return branding.public(r.app.look.db) if r.app.look.usable() else {}


@widget("contact", "Contact IT", "For everybody", "How to reach your IT department.", need="read", here=False, size=(4, 3), icon="phone")
def contact(r, f, o):
    b = _brand(r)
    rows = [[k, b[k]] for k in ("phone", "email", "portal", "hours") if b.get(k)]
    return {"shape": "contact", "rows": rows, "text": b.get("organization") or ""} if rows else off("How to reach IT has not been entered yet.", "#/settings/branding" if r.may("branding") else None, "Enter it")


@widget("request", "Submit a support ticket", "For everybody", "The way to a new ticket: the support portal, or an email.", need="read", here=False, size=(4, 3), icon="mail")
def request(r, f, o):
    b, actions = _brand(r), []
    if b.get("portal"):
        actions.append({"title": "Open the support portal", "text": "It opens in a new tab.", "icon": "globe", "link": b["portal"], "out": True})
    if b.get("email"):
        actions.append({"title": "Write an email", "text": b["email"], "icon": "mail", "link": "mailto:%s?subject=%s" % (quote(b["email"], "@"), quote("I need help"))})
    if r.may("tickets") and r.service("desk"):
        actions.append({"title": "Tickets", "text": "From an incident, a device or a test result.", "icon": "mail", "link": "#/tickets"})
    if not actions:
        return off("There is no support portal and no email address yet.", "#/settings/branding" if r.may("branding") else None, "Enter them")
    return {"shape": "actions", "actions": actions, "note": "The result of a guided test helps IT to find the cause." if r.may("solve") and r.who.get("here", True) else ""}


@widget("note", "Text", "For everybody", "A note of your own, for example who is on duty.", here=False, size=(4, 2), icon="pencil", options=[{"key": "text", "label": "Text", "kind": "text", "default": ""}])
def note(r, f, o):
    return {"shape": "text", "text": o["text"]} if o["text"].strip() else off("There is no text yet. Edit this widget to write one.")


# --- NetMedic itself --------------------------------------------------------------------------------------------------------

def _memory():
    """(total, available) in bytes, or None where the system does not tell."""
    try:
        with open("/proc/meminfo") as f:
            rows = dict(line.split(":", 1) for line in f if ":" in line)
        return tuple(int(rows[k].split()[0]) * 1024 for k in ("MemTotal", "MemAvailable"))
    except (OSError, KeyError, ValueError, IndexError):
        return None


def _grade(v):
    return "problem" if v >= WARN else "attention" if v >= GOOD else "healthy"


@widget("system", "System resource usage", "NetMedic itself", "Processor, memory and disk of the computer that runs NetMedic.", need="system", size=(4, 3), icon="server")
def system(r, f, o):
    size, rows, memory = lambda n: "%.1f GB" % (n / float(1 << 30)), [], _memory()
    try:
        load, count = os.getloadavg()[1], os.cpu_count() or 1
        share = 100.0 * load / count
        rows.append({"name": "Processor", "value": round(min(100, share), 1), "status": _grade(share), "text": "load %.2f on %d core%s, 5 minutes" % (load, count, "" if count == 1 else "s")})
    except OSError:
        pass
    if memory and memory[0]:
        used = memory[0] - memory[1]
        rows.append({"name": "Memory", "value": round(100.0 * used / memory[0], 1), "status": _grade(100.0 * used / memory[0]), "text": "%s of %s" % (size(used), size(memory[0]))})
    disk = shutil.disk_usage(r.app.data)
    rows.append({"name": "Disk", "value": round(100.0 * disk.used / disk.total, 1), "status": _grade(100.0 * disk.used / disk.total), "text": "%s free of %s" % (size(disk.free), size(disk.total))})
    return {"shape": "bars", "unit": "%", "max": 100, "rows": rows, "note": "Of the whole computer, not only of NetMedic.", "link": "#/system"}


@widget("backup", "Last successful backup", "NetMedic itself", "When NetMedic was last backed up, and when the next backup is due.", need="system", size=(4, 3), icon="archive")
def backup(r, f, o):
    b, every = r.app.backups, r.s["backup_every"]
    made = r.shared(("backup",), 20, b.last)
    old = made and r.now - made > (max(2 * every, every + 2) if every else 90) * 86400
    status = "problem" if b.error and every else "untested" if not made else "attention" if old else "healthy"
    facts = [["Schedule", "Off" if not every else "Every day" if every == 1 else "Every %d days" % every]]
    return {"shape": "status", "status": status, "title": {"problem": "The scheduled backup failed", "untested": "There is no backup yet", "attention": "The last backup is old", "healthy": "The last backup worked"}[status], "text": b.error or "", "facts": ([["Made", {"t": made}]] if made else []) + facts, "link": "#/settings/backup" if r.may("backup") else "#/system"}


@widget("changes", "Configuration changes", "NetMedic itself", "What was changed: in NetMedic, in connected systems, and at the devices.", need="devices", size=(6, 4), filters=("range",), icon="edit")
def changes(r, f, o):
    period = f.get("range", "7d")
    since, rows, sources = r.now - PERIODS[period][1], [], []
    who = lambda name: name if r.people else ""
    if r.links.used():
        titles = {x.name: x.title for x in r.links.all()}
        for x in r.links.db.all("SELECT * FROM change WHERE time > ? AND service != 'desk' ORDER BY id DESC LIMIT 50", since):
            rows.append({"status": "healthy" if x["ok"] else "attention", "title": "%s: %s" % (titles.get(x["service"], x["service"]), x["action"]), "text": x["target"], "note": ("" if x["ok"] else "Did not work. ") + who(x["who"]), "time": x["time"], "link": "#/netbox" if x["service"] == "netbox" else None})
        for x in r.links.db.all("SELECT id, last, title, device, source FROM trap WHERE last > ? AND category = 'config' ORDER BY last DESC LIMIT 50", since):
            rows.append({"status": "healthy", "title": x["title"], "text": r.device_names().get(x["device"]) or (x["source"] if r.technical else "A device"), "note": "SNMP trap", "time": x["last"], "link": "#/traps/%d" % x["id"]})
        for x in r.links.db.all("SELECT device, time, text FROM nic_event WHERE time > ? AND kind = 'speed' ORDER BY id DESC LIMIT 50", since):
            rows.append({"status": "healthy", "title": "The speed of a port changed", "text": "%s, %s" % (r.device_names().get(x["device"], "A device"), x["text"]), "time": x["time"], "link": "#/devices/%d?show=ports" % x["device"]})
    for x in r.store.all("SELECT severity, title, first FROM warning WHERE kind = 'baseline' AND first > ? ORDER BY first DESC LIMIT 20", since):
        rows.append({"status": x["severity"], "title": x["title"], "text": "Compared with the known good baseline", "time": x["first"], "link": "#/changes"})
    if r.may("accounts"):                              # the access log is only for administrators
        for action in ("settings", "access"):
            for x in r.app.log.search(action=action, start=since)["events"]:
                rows.append({"status": "healthy", "title": x["text"], "text": x["detail"], "note": who(x["name"]), "time": x["last"], "link": "#/settings/accounts?show=log"})
        sources.append("the settings of NetMedic")
    rows.sort(key=lambda x: -x["time"])
    return {"shape": "list", "rows": rows[:30], "total": len(rows), "empty": "No change was recorded in %s." % MINUTE_TEXT[period], "note": "In %s: %s." % (MINUTE_TEXT[period], ", ".join(sources + ["connected systems", "messages of the devices", "the baseline"])), "link": None}
