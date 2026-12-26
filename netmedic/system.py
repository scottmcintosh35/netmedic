"""The page System Health: is NetMedic itself well? Each line has a state and says in plain words what it means."""
import os
import platform
import shutil
import time

from . import journal, kernel, settings, sites
from .core import VERSION
from .localtime import lasting

STARTED = time.time()
STALLED = 120                                          # the monitoring goes round every few seconds; after this it hangs
LITTLE, NO_SPACE = 1 << 30, 200 << 20
RANK = {"untested": 0, "healthy": 1, "attention": 2, "problem": 3}


def _size(n):
    return "%.1f GB" % (n / float(1 << 30)) if n >= 1 << 30 else "%.0f MB" % (n / float(1 << 20)) if n >= 10 << 20 else "%.1f MB" % (n / float(1 << 20))


def _many(n, word):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def _folder(path):
    total = 0
    for name in os.listdir(path) if os.path.isdir(path) else ():
        try:
            total += os.stat(os.path.join(path, name)).st_size
        except OSError:
            pass
    return total


def last_checks(monitor):
    """(when a scheduled test last ended, when one last had a good result). After a restart, the history knows it."""
    if not monitor.store:
        return None, None
    last, good = monitor.tested or 0, 0
    for t in monitor.store.all("SELECT id FROM target WHERE kind != 'site'"):
        for key, more in (("last", ""), ("good", " AND ok = 1")):
            r = monitor.store.one("SELECT time FROM sample WHERE target = ?%s ORDER BY time DESC LIMIT 1" % more, t["id"])
            if r and key == "last":
                last = max(last, r["time"])
            elif r:
                good = max(good, r["time"])
    return last or None, good or None


def view(app, now=None):
    now, s, m = now or time.time(), settings.current(), app.monitor
    rows = []

    def row(key, name, status, value, text="", link=None):
        rows.append({"key": key, "name": name, "status": status, "value": value, "text": text, "link": link})
    last, good = last_checks(m)
    ago = lambda t: "%s ago" % lasting(max(0, now - t)) if now - t >= 60 else "just now"
    # --- the monitoring
    targets = [t for t in m.targets.values() if t.kind != "site"]
    if m.problem:
        row("monitoring", "Monitoring service", "problem", "Does not work", m.problem, "#/monitor")
    elif not s["monitor"]:
        row("monitoring", "Monitoring service", "untested", "Turned off", "NetMedic tests only when somebody starts a test.", "#/settings/monitoring")
    elif not m.beat:
        row("monitoring", "Monitoring service", "untested", "Starting", "", "#/monitor")
    elif now - m.beat > STALLED:
        row("monitoring", "Monitoring service", "problem", "Does not answer", "It last went round %s. Restart NetMedic, and look at the messages below." % ago(m.beat), "#/monitor")
    else:
        row("monitoring", "Monitoring service", "healthy", "Running", "It watches %s." % _many(len(targets), "part"), "#/monitor")
    late = max(900, 3 * s["monitor_interval"])
    if s["monitor"] or last:
        behind = bool(s["monitor"] and last and now - last > late and now - STARTED > late)
        row("check", "Last scheduled check", "attention" if behind else "healthy" if s["monitor"] and last else "untested", ago(last) if last else "None yet", ("The last one with a good result: %s." % ago(good)) if good else "None had a good result in the last two days." if last else "", "#/monitor")
    why = kernel.blocked()
    if why:
        row("kernel", "Network settings of this server", "attention", "Cannot be read", "%s. The network cards, the router, the neighbours and which port of a switch leads here are not known, and these parts are not tested. Everything else goes on." % (why[:1].upper() + why[1:]))
    # --- the disk
    size = m.store.size() if m.store else None
    full = bool(size and size > .95 * s["monitor_max_mb"] * (1 << 20))
    row("database", "Database", "problem" if not m.store else "attention" if full else "healthy", _size(size) if size is not None else "Not available",
        "It has reached its limit of %d MB, so the oldest history is deleted before it is %d days old." % (s["monitor_max_mb"], s["monitor_days"]) if full else "The limit is %d MB." % s["monitor_max_mb"] if m.store else m.problem or "", "#/settings/monitoring")
    disk = shutil.disk_usage(app.data)
    row("storage", "Available storage", "problem" if disk.free < NO_SPACE else "attention" if disk.free < LITTLE else "healthy", _size(disk.free), "Free of %s on the disk of the data folder.%s" % (_size(disk.total), " Without free space, nothing can be recorded." if disk.free < LITTLE else ""), "#/settings/server")
    # --- backups
    b, every = app.backups, s["backup_every"]
    made = b.last()
    if b.error and every:
        row("backup", "Last successful backup", "problem", ago(made) if made else "Never", "The scheduled backup failed: %s" % b.error, "#/settings/backup")
    elif not made:
        row("backup", "Last successful backup", "untested", "Never", "The first one is made at the time that you set." if every else "Backups by schedule are turned off.", "#/settings/backup")
    else:
        old = now - made > (max(2 * every, every + 2) if every else 90) * 86400
        row("backup", "Last successful backup", "attention" if old else "healthy", ago(made), "That is long ago." if old else "" if every else "Backups by schedule are turned off.", "#/settings/backup")
    # --- the other locations
    there = [x for x in sites.view(m, s, True, False, now)["sites"] if not x["own"]] if m.store else []
    if there:
        lost = [x for x in there if x["stale"] or not x["seen"]]
        named = ", ".join("%s (%s)" % (x["name"], x["status_text"].lower() if x["seen"] else "never reported") for x in lost[:5]) + (" and %d more" % (len(lost) - 5) if len(lost) > 5 else "")
        row("sites", "Connected locations", "attention" if lost else "healthy", "%d of %d" % (len(there) - len(lost), len(there)), "No current report from %s." % named if lost else "All of them send their reports.", "#/sites")
    r = m.sites.state()
    if r["on"] or r["damaged"]:
        row("reporting", "Reports to the main NetMedic", "problem" if r["damaged"] else "attention" if r["error"] else "healthy" if r["last"] else "untested", ago(r["last"]) if r["last"] else "None yet", r["error"] or "", "#/sites")
    # --- other systems, if there are any
    for x in app.links.all():
        c = x.state()
        if c["on"] or x.damaged:
            row("link:" + x.name, x.title, c["status"], ago(c["worked"]) if c["worked"] else "None yet" if x.name == "traps" else "Never", c["error"] or c["text"] + ("" if c["text"].endswith(".") else "."), "#/settings/connections?show=" + x.name)
    # --- messages, and what went wrong
    if m.store and (m.alerts.email["on"] or m.alerts.webhook["on"]):
        lost = m.store.one("SELECT count(*) AS n FROM message WHERE sent IS NULL AND next IS NULL AND error IS NOT NULL AND created > ?", now - 7 * 86400)["n"]
        sent = m.store.one("SELECT max(sent) AS t FROM message")["t"]
        row("messages", "Email and webhook", "attention" if lost else "healthy", "%s not sent" % _many(lost, "message") if lost else "Ready", ("In the last 7 days. " if lost else "") + ("The last one was sent %s." % ago(sent) if sent else "Nothing has been sent yet."), "#/settings/alerts")
    entries = journal.entries(100)
    bad = [e for e in entries if e["last"] > now - 86400 and e["level"] != "info"]
    worst = "problem" if any(e["level"] == "error" for e in bad) else "attention" if bad else "healthy"
    row("journal", "Errors and warnings of NetMedic", worst, str(len(bad)) if bad else "None", "In the last 24 hours. They are listed below." if bad else "In the last 24 hours.")
    status = max((r["status"] for r in rows), key=RANK.get)
    return {"now": now, "status": status, "version": VERSION, "started": STARTED, "uptime": now - STARTED, "python": platform.python_version(), "system": "%s %s" % (platform.system(), platform.release()), "rows": rows, "journal": entries,
            "stored": {"runs": len([j for j in app.jobs.values() if j.ended]), "runs_size": _folder(app.history.folder), "files": len(app.files()), "files_size": _folder(app.folder), "backups": len(b.list()), "backups_size": _folder(b.folder)},
            "checked": {"last": last, "good": good}, "database": {"size": size, "limit": s["monitor_max_mb"] << 20, "since": m.store.oldest() if m.store else None}, "disk": {"free": disk.free, "total": disk.total}}
