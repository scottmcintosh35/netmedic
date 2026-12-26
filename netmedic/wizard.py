"""The first steps after an installation. The page asks its questions with the usual addresses for settings, services and
so on; here is only what it needs besides: whether it was finished, and the test of the whole configuration."""
import concurrent.futures
import json
import os
import shutil
import time

from . import kernel, localtime, monitoring, settings
from .core import UserError

STATES = ("open", "later", "done")                     # open: shown by itself after signing in; later: a line on the home page reminds of it
SIGNS = ("settings.json", "services.json", "accounts.json", "access.json", "alerts.json", "favorites.json", "monitor.db", "reporting.json")
MAX_SERVICES = 30


class Wizard:
    def __init__(self, data):
        """Has to be made before anything else writes to the data folder: that is how a fresh installation is told from an update."""
        self.path, self.state = os.path.join(data, "setup.json"), "done"
        try:
            with open(self.path, encoding="utf-8") as f:
                state = json.load(f)["state"]
            self.state = state if state in STATES else "done"
        except FileNotFoundError:
            used = any(os.path.exists(os.path.join(data, n)) for n in SIGNS) or any(os.path.isdir(os.path.join(data, n)) and os.listdir(os.path.join(data, n)) for n in ("history", "baselines", "files"))
            if not used:
                self.set("open")
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def set(self, state):
        if state not in STATES:
            raise UserError("bad request")
        try:
            settings.write_json(self.path, {"state": state, "time": time.time()})
        except UserError:
            if state == "done":
                raise
        self.state = state

    def view(self):
        return {"state": self.state, "zone": localtime.zone_name(), "now": time.time()}


def test(app):
    """Does everything work as it is set up now? Real tests, nothing is assumed."""
    s, services = settings.current(), sorted(app.services().values(), key=lambda x: x["name"].lower())
    work = [("gateway", "Router", monitoring.check_gateway)] + ([] if s["offline"] else [("internet", "Internet", monitoring.check_internet), ("dns", "Name lookup", monitoring.check_dns)])
    work += [("service", x["name"], lambda x=x: monitoring.check_service(x)) for x in services[:MAX_SERVICES]]
    rows = []
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        for (kind, name, _), f in [(w, pool.submit(w[2])) for w in work]:
            try:
                r = f.result()
                rows.append({"kind": kind, "name": name, "status": "healthy" if r["ok"] else "problem" if r["ok"] is False else "untested", "text": r["words"], "ms": r["ms"]})
            except Exception as e:                     # one test that cannot run must not hide the others
                rows.append({"kind": kind, "name": name, "status": "untested", "text": str(e) if isinstance(e, (UserError, kernel.Blocked)) else type(e).__name__, "ms": None})
    if len(services) > MAX_SERVICES:
        rows.append({"kind": "service", "name": "%d more services" % (len(services) - MAX_SERVICES), "status": "untested", "text": "only the first %d are tested here" % MAX_SERVICES, "ms": None})

    def add(kind, name, status, text):
        rows.append({"kind": kind, "name": name, "status": status, "text": text, "ms": None})
    m, a = app.monitor, app.monitor.alerts
    add("monitoring", "Monitoring", "problem" if m.problem else "healthy" if s["monitor"] else "untested", m.problem or ("NetMedic watches the network by itself" if s["monitor"] else "turned off; NetMedic tests only when somebody starts a test"))
    on = [n for n, c in (("email", a.email), ("webhook", a.webhook)) if c["on"]]
    add("alerts", "Messages", "healthy" if on else "untested", "sent by %s; send a test message to be sure" % " and ".join(on) if on else "nobody gets a message; problems are shown in the notification center")
    free = shutil.disk_usage(app.data).free
    add("storage", "Storage", "healthy" if free > 1 << 30 else "attention", "%.1f GB are free" % (free / float(1 << 30)))
    known = app.baselines.latest()
    add("baseline", "Known good baseline", "healthy" if known else "untested", "\"%s\" is stored" % known["name"] if known else "none is stored yet")
    return {"rows": rows, "status": "problem" if any(r["status"] == "problem" for r in rows) else "attention" if any(r["status"] == "attention" for r in rows) else "healthy", "time": time.time()}
