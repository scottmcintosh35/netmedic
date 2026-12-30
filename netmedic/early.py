"""Early warnings: signs that something may fail soon, found in what the monitoring recorded.

Every warning says what it rests on: "read" (a date in a certificate, the speed of a cable), or "trend" (values that rose
over days). What may come next is kept apart from both, in a field of its own, and is called an estimate. Nothing here
decides whether something works: that is what the monitoring does.
"""
import http.client
import ipaddress
import ssl
import time
from urllib.parse import urlsplit

from . import journal, kernel, localtime, notices, probe, profiles, reports, settings, workflows
from .cmd_app import http_error, tls_inspect
from .core import VERSION, UserError
from .timelimit import Whole

EVERY = {"links": 300, "history": 3600, "certificates": 6 * 3600, "baseline": 6 * 3600}
TECHNICAL = ("links", "baseline", "port", "health", "virtual", "meraki")          # kinds that standard users do not see
BASIS = {"read": "Read from the system, the device or the certificate", "trend": "Observed over several days", "measured": "Inferred from measurements"}
DAYS = 14                                              # how far back a trend is looked for
# part: (what it is called, smallest rise in ms, smallest ratio)
RISES = {"gateway": ("The delay to the router", 2, 1.5), "internet": ("The delay to the internet", 8, 1.3), "dns": ("The time for name lookup", 15, 1.5), "service": ("The response time of %s", 50, 1.4), "device": ("The delay to %s", 5, 1.5)}
LOST = {"gateway": "on the way to the router", "internet": "on the way to the internet", "service": "on the way to %s", "device": "on the way to %s"}


# --- arithmetic -------------------------------------------------------------------------------------------------

def rising(points, least, ratio):
    """Did a value rise over the days? points: [(day number, value)]. None, or {"from", "to", "days", "step", "slope"}.

    It counts only if every one of the last days was worse than every one of the first days, so that a single bad day is no
    trend. step: it rose at once and stayed there. slope: per day, the median of all pairs, which single days cannot move."""
    if len(points) < 7:
        return None
    n = max(2, len(points) // 3)
    first, last = [v for _, v in points[:n]], [v for _, v in points[-n:]]
    a, b = sum(first) / n, sum(last) / n
    if min(last) <= max(first) or b - a < least or b < a * ratio:
        return None
    pairs = [(x, y) for i, x in enumerate(points) for y in points[i + 1:]]
    slopes = sorted((y[1] - x[1]) / float(y[0] - x[0]) for x, y in pairs)
    order = sum((s > 0) - (s < 0) for s in slopes) / float(len(slopes))
    jump = max(y[1] - x[1] for x, y in zip(points, points[1:]))
    return {"from": a, "to": b, "days": points[-1][0] - points[0][0] + 1, "step": jump >= 0.6 * (b - a), "slope": slopes[len(slopes) // 2], "order": order}


def estimate(r, limit):
    """In how many days the value would reach the limit if it went on like this. None if that cannot be said honestly."""
    if not r or not limit or r["step"] or r["order"] < 0.6 or r["slope"] <= 0 or r["days"] < 10 or r["to"] >= limit:
        return None
    days = (limit - r["to"]) / r["slope"]
    return days if days <= 60 else None


def hours_of(times):
    """The three hours of the day in which most interruptions began, if they are at least 70 % and on several days: (from, to) or None."""
    parts = [localtime.parts(t) for t in times]
    best = max(range(24), key=lambda h: (sum((p.hour - h) % 24 < 3 for p in parts), sum(p.hour == h for p in parts)))
    inside = [p for p in parts if (p.hour - best) % 24 < 3]
    return (best, (best + 3) % 24) if len(inside) >= 3 and len(inside) >= 0.7 * len(parts) and len({p.date() for p in inside}) >= 3 else None


def download(url, seconds, limit):
    """Measure how fast a file arrives: {"mbit", "bytes", "ms"}. Nothing is kept. Raises UserError."""
    u, start = urlsplit(url), time.perf_counter()
    try:
        con = http.client.HTTPSConnection(u.hostname, u.port, timeout=10, context=ssl.create_default_context()) if u.scheme.lower() == "https" else http.client.HTTPConnection(u.hostname, u.port, timeout=10)
        with Whole(con, seconds + 30):
            con.request("GET", (u.path or "/") + ("?" + u.query if u.query else ""), headers={"User-Agent": "netmedic/%s" % VERSION, "Accept": "*/*", "Cache-Control": "no-cache"})
            r = con.getresponse()
            if r.status != 200:
                raise UserError("the server answered with status %d%s" % (r.status, "; enter the address that it leads to" if 300 <= r.status < 400 else ""))
            began, total, early, mark = time.perf_counter(), 0, 0, None
            while total < limit and time.perf_counter() - began < seconds:
                data = r.read(65536)
                if not data:
                    break
                total += len(data)
                if mark is None and time.perf_counter() - began >= 1:          # the first second is slower: the connection finds its speed
                    mark, early = time.perf_counter(), total
            end = time.perf_counter()
    except (OSError, http.client.HTTPException) as e:
        raise UserError(http_error(e))
    took, size = (end - mark, total - early) if mark and end - mark >= 1 else (end - began, total)
    if total < 1000000 or took <= 0:
        raise UserError("the file is too small for a measurement; it needs 1 MB or more")
    return {"mbit": size * 8 / took / 1e6, "bytes": total, "ms": (began - start) * 1000}


# --- finding ------------------------------------------------------------------------------------------------------

def trends(store, now, s):
    """{key: warning} from the quarter-hour values of the last two weeks. Only days that were watched for at least half count."""
    shift = localtime.offset(now)
    today, out, by = int((now + shift) // 86400), {}, {}
    for r in store.all("SELECT s.target, CAST((s.start + ?) / 86400 AS INTEGER) AS day, count(*) AS n, sum(ms_sum) / nullif(sum(ms_count), 0) AS ms, sum(loss_sum) / nullif(sum(loss_count), 0) AS loss FROM target t CROSS JOIN slot s ON s.target = t.id AND s.start > ? GROUP BY t.id, 2 ORDER BY t.id, 2", shift, now - (DAYS + 1) * 86400):
        if r["n"] >= 48 and r["day"] < today:
            by.setdefault(r["target"], []).append(r)
    limits = {"gateway": s["gateway_warn_ms"], "internet": s["latency_warn_ms"], "dns": s["dns_warn_ms"]}
    for t in store.all("SELECT * FROM target WHERE removed IS NULL"):
        days = by.get(t["id"], [])
        if t["kind"] not in RISES or not days or days[-1]["day"] < today - 2:
            continue
        what, least, ratio = RISES[t["kind"]]
        what = what % t["name"] if "%s" in what else what
        for field, unit, r, limit in (("ms", " ms", rising([(d["day"], d["ms"]) for d in days if d["ms"] is not None], least, ratio), limits.get(t["kind"])),
                                      ("loss", "%", rising([(d["day"], d["loss"]) for d in days if d["loss"] is not None], 0.5, 2) if t["kind"] in LOST else None, s["loss_bad_percent"])):
            if not r:
                continue
            show = lambda v: ("%.0f" if v >= 10 else "%.1f") % v + unit
            if field == "ms":
                title = "%s is growing" % what if not r["step"] else "%s has gone up" % what
                hint = {"gateway": "Common reasons are a busy or weak Wi-Fi, a tired router, or a bad cable.", "internet": "The line may be busier than before, or the provider may have a problem. Compare with a speed test, and ask the provider if it stays.",
                        "dns": "The DNS server may be overloaded, or further away than before."}.get(t["kind"], "The system may be busier than before, or its disk or memory may be running out.")
            else:
                where = LOST[t["kind"]] % t["name"] if "%s" in LOST[t["kind"]] else LOST[t["kind"]]
                title, hint = "More data is lost %s" % where, "A damaged cable, a bad plug or a weak Wi-Fi signal usually gets worse slowly. Calls suffer first."
            text = "It was %s on average at first and is %s now. NetMedic compared the first and the last days of a period of %d days. %s" % (show(r["from"]), show(r["to"]), r["days"], hint)
            days_left = estimate(r, limit)
            out["%s:%s" % (field, t["key"])] = {"kind": "trends", "severity": "attention", "basis": "trend", "title": title, "text": text, "link": "#/monitor?period=30d&target=%s" % t["key"],
                                                "forecast": None if days_left is None else "If it goes on like this, it reaches the limit of %d%s in about %s." % (limit, unit, "%d days" % max(1, round(days_left)) if days_left < 14 else "%d weeks" % round(days_left / 7.0))}
    return out


def recurring(store, now):
    out = {}
    rows = store.all("SELECT t.key, t.name, t.kind, i.start FROM incident i JOIN target t ON t.id = i.target WHERE i.kind = 'down' AND i.planned = 0 AND i.cause IS NULL AND i.start > ? AND t.removed IS NULL ORDER BY i.start", now - 7 * 86400)
    for key in dict.fromkeys(r["key"] for r in rows):
        mine = [r for r in rows if r["key"] == key]
        if len(mine) >= 3:
            name = {"gateway": "The router", "internet": "The internet connection", "dns": "Name lookup"}.get(mine[0]["kind"], mine[0]["name"])
            hours = hours_of([r["start"] for r in mine])
            text = "It worked again each time, but a fault that comes back seldom goes away by itself."
            if hours:
                text += " Most of them began between %02d:00 and %02d:00. Look for something that happens at that time, such as a backup, a restart or a timer." % hours
            out["recurring:" + key] = {"kind": "recurring", "severity": "attention", "basis": "trend", "title": "%s was interrupted %d times in 7 days" % (name, len(mine)), "text": text, "link": "#/incidents?part=%s" % key}
    return out


def certificates(store, now, s):
    """Warnings from the dates that were read last."""
    out, steps = {}, sorted((int(d) for d in s["cert_days"]), reverse=True)
    for c in store.all("SELECT * FROM certificate WHERE expires IS NOT NULL"):
        left = c["expires"] - now
        level = sum(left <= d * 86400 for d in steps) + (left <= 0)
        if not steps or not level:
            continue
        days, date = int(left // 86400), reports.when(c["expires"])
        title = "The certificate of %s %s" % (c["name"], "has expired" if left <= 0 else "expires today" if days == 0 else "expires in %d day%s" % (days, "" if days == 1 else "s"))
        out["certificate:" + c["key"]] = {"kind": "certificates", "severity": "problem" if left <= 3 * 86400 else "attention", "basis": "read", "level": level, "title": title, "link": "#/warnings",
                                          "text": "It %s valid until %s. %s Renew it, or check why the automatic renewal did not." % ("was" if left <= 0 else "is", date, "Browsers now warn everybody who opens it." if left <= 0 else "After that, browsers warn everybody who opens it."), "detail": "issued by %s" % c["issuer"] if c["issuer"] else None}
    return out


def physical(link):
    return link["kind"] is None and not link["loopback"] and link["hwtype"] == 1


def links(store, now, last):
    """{key: warning} about the cables of this server. last: {name: counters of the round before}, changed here. One row an hour is stored."""
    out = {}
    for l in kernel.links():
        if not physical(l):
            continue
        name, d, st = l["name"], kernel.nic_details(l["name"]), l["stats"]
        speed, duplex = (d["speed"], d["duplex"]) if l["carrier"] else (None, None)
        errors, packets = sum(st.get(k, 0) for k in ("rx_errors", "tx_errors")), st.get("rx_packets", 0) + st.get("tx_packets", 0)
        old = last.setdefault(name, {"errors": errors, "packets": packets, "time": now})
        if now - old["time"] >= 3600:
            store.write(("INSERT OR REPLACE INTO port VALUES (?, ?, ?, ?, ?, ?)", (name, now, speed, duplex, max(0, errors - old["errors"]), max(0, packets - old["packets"]))))      # less than before: the counters began anew
            last[name] = {"errors": errors, "packets": packets, "time": now}
        elif speed and not store.one("SELECT 1 AS x FROM port WHERE iface = ? AND speed IS NOT NULL", name):
            store.write(("INSERT OR REPLACE INTO port VALUES (?, ?, ?, ?, 0, 0)", (name, now, speed, duplex)))
        # The usual speed is the one that was seen most often in the last 30 days.
        usual = store.one("SELECT speed, count(*) AS n FROM port WHERE iface = ? AND speed IS NOT NULL AND time > ? GROUP BY speed ORDER BY n DESC, speed DESC LIMIT 1", name, now - 30 * 86400)
        if speed and usual and speed < usual["speed"]:
            out["link:" + name] = {"kind": "links", "severity": "attention", "basis": "read", "title": "The network connection %s has become slower" % name, "text": "It runs at %d Mbit/s now. Before, it was %d Mbit/s. Usually a cable or plug is damaged, or the other end was changed." % (speed, usual["speed"]), "link": "#/warnings"}
        rows = store.all("SELECT errors, packets FROM port WHERE iface = ? AND time > ? ORDER BY time DESC", name, now - 86400)
        recent = rows[:3]
        bad = [r for r in recent if r["errors"] >= 10 and r["errors"] > 1e-5 * r["packets"]]
        if len(recent) == 3 and len(bad) == 3:
            total = sum(r["errors"] for r in rows)
            out["errors:" + name] = {"kind": "links", "severity": "attention", "basis": "trend", "title": "The network connection %s has transmission errors" % name, "detail": "%d errors in the last %d hours" % (total, len(rows)), "link": "#/warnings",
                                     "text": "New errors were counted in each of the last three hours, %d in the last %d hours. A bad cable, plug or port is the usual reason. Replace the cable first." % (total, len(rows))}
    return out


def slower_line(store):
    """The last two speed tests against the usual result."""
    rows = store.all("SELECT mbit FROM speed WHERE mbit IS NOT NULL ORDER BY time DESC LIMIT 22")
    if len(rows) < 6:
        return None
    usual = sorted(r["mbit"] for r in rows[2:])[(len(rows) - 2) // 2]
    if max(rows[0]["mbit"], rows[1]["mbit"]) >= usual / 2:
        return None
    return {"kind": "speed", "severity": "attention", "basis": "trend", "title": "The internet connection is much slower than usual", "text": "The last two speed tests reached %.0f and %.0f Mbit/s. Usual are %.0f Mbit/s. Somebody may be using the line, or the provider has a problem." % (rows[1]["mbit"], rows[0]["mbit"], usual), "link": "#/warnings"}


# --- the work in the background ------------------------------------------------------------------------------------------

class Early:
    """Runs the checks at their times, in the threads of the monitoring, and keeps the list of warnings."""

    def __init__(self, monitor):
        self.monitor, self.due, self.busy, self.last = monitor, {}, set(), {}

    def refresh(self):
        """Settings or services were changed: look again soon."""
        self.due.clear()

    def tick(self, s, now):
        """Start what is due. The monitor holds its lock."""
        if not s["early"]:
            if not self.busy and self.due.get("off") is None:
                self.due["off"] = now
                self.monitor.store.write(("UPDATE warning SET ended = ? WHERE ended IS NULL AND kind NOT IN ('port', 'health', 'virtual', 'meraki')", (now,)))          # what a switch or UPS says about itself is a matter of its connection
            return
        self.due.pop("off", None)
        jobs = dict(EVERY, **({"speed": int(s["speed_every"]) * 3600} if s["speed_on"] and s["speed_url"] else {}))
        for n, (name, every) in enumerate(jobs.items()):
            if name not in self.due:                       # not all at once after a start; a speed test continues its rhythm
                before = self.monitor.store.one("SELECT max(time) AS t FROM speed")["t"] if name == "speed" else None
                self.due[name] = max(now + 60, before + every) if before else now + (20 + 15 * n if name != "speed" else 120)
            if self.due[name] <= now and name not in self.busy:
                self.due[name] = now + every
                self.busy.add(name)
                self.monitor.side.submit(self._run, name, s)

    def _run(self, name, s):
        try:
            getattr(self, "_" + name)(s, time.time())
        except UserError as e:
            journal.note("early warnings", "%s: %s" % (name, e), "warning")
        except Exception:
            journal.trouble("early warnings")
        finally:
            self.busy.discard(name)

    def _links(self, s, now):
        if kernel.blocked():
            return                                         # the page System health says so
        self.put(("link:", "errors:"), links(self.monitor.store, now, self.last) if "links" in s["early_checks"] else {}, s, now)

    def _history(self, s, now):
        store, on = self.monitor.store, s["early_checks"]
        self.put(("ms:", "loss:"), trends(store, now, s) if "trends" in on else {}, s, now, patience=2 * 86400)
        self.put(("recurring:",), recurring(store, now) if "recurring" in on else {}, s, now)
        self.put(("certificate:",), certificates(store, now, s) if "certificates" in on else {}, s, now)

    def _certificates(self, s, now):
        """Read the date of every website that is watched with its certificate."""
        store, keys = self.monitor.store, []
        for i, x in profiles.load(self.monitor.data).items() if "certificates" in s["early_checks"] else ():
            if x["type"] != "website" or not x["address"].lower().startswith("https:") or "tls" not in x["checks"]:
                continue
            key, u, error, expires, issuer = "service:" + i, urlsplit(x["address"]), None, None, None
            keys.append(key)
            if s["offline"] and workflows._is_outside(x):
                continue
            try:
                t = tls_inspect(probe.lookup(u.hostname), u.port or 443, u.hostname, 8.0)
                expires, issuer = t.get("not_after") and ssl.cert_time_to_seconds(t["not_after"]), t.get("issuer")
                error = None if expires else t.get("handshake_error") or "it sent no certificate that can be read"
            except (OSError, UserError, ValueError) as e:
                error = http_error(e) if isinstance(e, OSError) else str(e)
            old = store.one("SELECT * FROM certificate WHERE key = ?", key) or {}
            store.write(("INSERT OR REPLACE INTO certificate VALUES (?, ?, ?, ?, ?, ?)", (key, x["name"], expires or old.get("expires"), issuer or old.get("issuer"), now, error)))
        for c in store.all("SELECT key FROM certificate"):
            if c["key"] not in keys:
                store.write(("DELETE FROM certificate WHERE key = ?", (c["key"],)))
        self.put(("certificate:",), certificates(store, now, s) if "certificates" in s["early_checks"] else {}, s, now)

    def _baseline(self, s, now):
        from .baselines import Baselines
        base, found = Baselines(self.monitor.data), {}
        if "baseline" in s["early_checks"] and base.latest():
            d = base.changes()
            weighty = [c for c in d["changes"] if c["severity"] != "info"]
            if weighty:
                found["baseline"] = {"kind": "baseline", "severity": d["status"], "basis": "read", "title": "The network is different from the known good baseline", "link": "#/changes", "technical": True,
                                     "text": "%s since \"%s\" was saved: %s." % (d["headline"], d["baseline"]["name"], "; ".join(c["title"] for c in weighty[:5]))}
        self.put(("baseline",), found, s, now)

    def _speed(self, s, now):
        store, got, error = self.monitor.store, {}, None
        u = urlsplit(s["speed_url"])
        try:
            if s["offline"] and ipaddress.ip_address(probe.lookup(u.hostname).split("%")[0]).is_global:
                return
            got = download(s["speed_url"], 8, s["speed_mb"] << 20)
        except (OSError, UserError) as e:
            error = str(e)
        store.write(("INSERT OR REPLACE INTO speed VALUES (?, ?, ?, ?, ?)", (now, got.get("mbit"), got.get("ms"), got.get("bytes"), error)))
        line = slower_line(store)
        self.put(("speed",), {"speed": line} if line else {}, s, now)

    # --- the list ------------------------------------------------------------------------------------------------------------

    def put(self, prefixes, found, s, now, patience=0):
        """Compare what was found with the open warnings: new ones are announced, others go on or end. patience: seconds without a finding until it ends."""
        with self.monitor.lock:
            store = self.monitor.store
            if not store:
                return
            open_now = {w["key"]: w for w in store.all("SELECT * FROM warning WHERE ended IS NULL") if w["key"].startswith(prefixes)}
            for key, f in found.items():
                old, level = open_now.pop(key, None), f.get("level", 0)
                if not old and self.monitor.alerts.maintenance("device:%d" % f["device"] if f.get("device") else key.partition(":")[2], now):
                    continue                               # planned work: if it is still so afterwards, it is said then
                values = (f["severity"], f["basis"], f["title"], f["text"], f.get("forecast"), f.get("detail"), f.get("link"), level, now)
                if old:
                    worse = level > old["level"]
                    store.write(("UPDATE warning SET severity = ?, basis = ?, title = ?, text = ?, forecast = ?, detail = ?, link = ?, level = ?, last = ?" + (", dismissed = NULL, dismissed_by = NULL" if worse else "") + " WHERE id = ?", values + (old["id"],)))
                    if not worse:
                        continue
                else:
                    store.write(("INSERT INTO warning (severity, basis, title, text, forecast, detail, link, level, last, key, kind, first) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", values + (key, f["kind"], now)))
                body = f["text"] + (" Estimate: " + f["forecast"] if f.get("forecast") else "")
                notices.add(store, now, "warning", f["severity"], f["title"], body, f.get("detail"), link=f.get("link"), tag="warning:%s:%d" % (key, level), technical=f["kind"] in TECHNICAL, device=f.get("device"))
                alerts = self.monitor.alerts
                if s["alert_warnings"] and alerts.channels():
                    alerts.queue("warning", "NetMedic: " + f["title"], "%s.\n%s%s" % (f["title"], body, alerts.signature()), now, [{"event": "warning", "kind": f["kind"], "severity": f["severity"], "title": f["title"], "basis": f["basis"], "forecast": f.get("forecast")}], quiet=s)
            for w in open_now.values():
                if now - w["last"] >= patience:
                    store.write(("UPDATE warning SET ended = ? WHERE id = ?", (now, w["id"])))
                    if w["kind"] == "health" and w["severity"] == "problem":           # a power failure: people wait for the end of it
                        notices.add(store, now, "recovered", "healthy", "Over: " + w["title"], "It lasted from %s to %s." % (reports.when(w["first"]), reports.when(now)), link=w["link"], tag="end:" + w["key"], technical=True)


def dismiss(store, key, user, on, now):
    """Somebody knows about it: it is not shown among the open ones any more, until it gets worse or comes back."""
    if not isinstance(on, bool) or not store.one("SELECT 1 AS x FROM warning WHERE id = ?", key):
        raise UserError("that warning no longer exists")
    store.write(("UPDATE warning SET dismissed = ?, dismissed_by = ? WHERE id = ?", (now if on else None, user if on else None, key)))


def standing(store, technical):
    """How many warnings are open and not put aside."""
    return store.one("SELECT count(*) AS n FROM warning WHERE ended IS NULL AND dismissed IS NULL" + ("" if technical else " AND kind NOT IN ('%s')" % "', '".join(TECHNICAL)))["n"] if store else 0


def view(monitor, technical, now):
    """The page: open warnings, what is over, the certificates and the speed tests."""
    store, s = monitor.store, settings.current()
    rows = store.all("SELECT * FROM warning WHERE ended IS NULL OR ended > ? ORDER BY ended IS NOT NULL, dismissed IS NOT NULL, severity = 'problem' DESC, first DESC LIMIT 200", now - 30 * 86400)
    hide = {"key", "level"} | (set() if technical else {"detail", "dismissed_by"})
    out = [dict({k: v for k, v in w.items() if k not in hide}, basis_text=BASIS.get(w["basis"], "Source unknown")) for w in rows if technical or w["kind"] not in TECHNICAL]
    certs = [{k: v for k, v in c.items() if technical or k not in ("issuer", "error")} for c in store.all("SELECT name, expires, issuer, checked, error FROM certificate ORDER BY expires IS NULL, expires")]
    return {"now": now, "on": s["early"], "monitoring": monitor.on, "warnings": out, "certificates": certs, "cert_days": [int(d) for d in s["cert_days"]], "speed_on": bool(s["speed_on"] and s["speed_url"]), "dismissible": technical,
            "speed": store.all("SELECT time, mbit, ms" + (", error" if technical else "") + " FROM speed WHERE time > ? ORDER BY time", now - 90 * 86400)}
