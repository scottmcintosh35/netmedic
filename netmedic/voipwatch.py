"""How well the phones are reachable: a few pings at the interval of their voice network, half hours for the history, and early warnings.

Only phones in a voice network that an administrator has entered are asked, and only while monitoring is on. What is measured here is the way
through the network, not the quality of calls. A phone that never answers pings is no faulty phone: only one that used to answer is missed.
"""
import ipaddress
import time
from concurrent.futures import ThreadPoolExecutor

from . import devices, journal, kernel, unify, voip
from .core import UserError

SLOT, KEEP, PINGS = 1800, 31 * 86400, 3
SPANS = {"24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400}
MISSED, LEAST, MANY = 3, 4, 3          # tests without an answer until a phone is missed; tests that an average needs; phones with the same trouble that make one warning


def summary(rows):
    """The numbers of some half hours together. What was never measured is None."""
    t = {k: sum(r[k] for r in rows) for k in ("tests", "answered", "gone", "pings", "lost", "ms_sum", "var_sum")}
    tops = [r["ms_max"] for r in rows if r["ms_max"] is not None]
    return {"tests": t["tests"], "answered": t["answered"], "gone": t["gone"], "ms": t["ms_sum"] / t["answered"] if t["answered"] else None, "ms_max": max(tops, default=None), "variation": t["var_sum"] / t["answered"] if t["answered"] else None,
            "loss": 100.0 * t["lost"] / t["pings"] if t["pings"] else None, "share": 100.0 * t["answered"] / t["tests"] if t["tests"] else None}


def quality(store, device, span, now):
    """What was measured for one phone."""
    if span not in SPANS:
        raise UserError("unknown period")
    d = store.one("SELECT created FROM device WHERE id = ? AND category = 'phone'", device)
    if not d:
        raise UserError("that phone no longer exists")
    rows = store.all("SELECT * FROM phone_slot WHERE device = ? AND born = ? AND start > ? ORDER BY start", device, d["created"], now - SPANS[span])
    return {"now": now, "span": span, "sum": summary(rows), "slots": [dict(summary([r]), t=r["start"]) for r in rows]}


class Watch:
    """Asks the phones of each voice network at its interval, and keeps the warnings."""

    def __init__(self, app):
        self.app, self.due, self.busy, self.silent, self.cleaned = app, {}, False, {}, 0

    def tick(self, s, now):
        store = self.app.monitor.store
        if not store or self.busy:
            return
        nets = voip.nets(store) if s["monitor"] else []
        if not nets:
            if self.due:
                self.due, self.silent = {}, {}
                self.app.monitor.early.put(("phones:",), {}, s, now)          # nobody looks any more, so nothing is claimed any more
            return
        self.due = {n["subnet"]: self.due.get(n["subnet"], now + 20) for n in nets}
        ready = [n for n in nets if self.due[n["subnet"]] <= now]
        if not ready:
            return
        for n in ready:
            self.due[n["subnet"]] = now + n["every"] * 60
        self.busy = True
        self.app.monitor.side.submit(self._run, ready, nets, s)

    def _run(self, ready, nets, s):
        try:
            now = time.time()
            self.measure(ready, now)
            self.app.monitor.early.put(("phones:",), self.warnings(nets, now), s, now)
            if now - self.cleaned > 86400:
                self.cleaned = now
                self.app.monitor.store.write(("DELETE FROM phone_slot WHERE start < ? OR device NOT IN (SELECT id FROM device)", (now - KEEP,)), ("DELETE FROM phone_ext WHERE device NOT IN (SELECT id FROM device)", ()))
        except Exception:
            journal.trouble("phones")
        finally:
            self.busy = False

    def measure(self, nets, now):
        """One round for the phones of these networks."""
        store, where, table, start = self.app.monitor.store, voip.Nets(nets), kernel.attempt(kernel.neighbours), int(now // SLOT * SLOT)
        rows = [d for d in store.all("SELECT * FROM device WHERE category = 'phone' AND state = 'known'") if where.of(d["ip"] or d["address"])[0] or where.of(d["address"])[0]]

        def one(d):
            try:
                return None if self.app.monitor.stopping else devices.look(d, table, PINGS)
            except (OSError, UserError):
                return None                                # it could not be tested, which says nothing about the phone
        with ThreadPoolExecutor(16) as pool:
            found = list(pool.map(one, rows))
        steps = []
        for d, r in zip(rows, found):
            if r is None:
                continue
            there, _, st, ip = r
            good = bool(there and st and st.received)
            there = there and True
            self.silent[d["id"]] = 0 if there else self.silent.get(d["id"], 0) + 1
            steps.append(("INSERT OR IGNORE INTO phone_slot VALUES (?, ?, ?, 0, 0, 0, 0, 0, 0, NULL, 0)", (d["id"], d["created"], start)))
            steps.append(("UPDATE phone_slot SET born = ?, tests = tests + 1, answered = answered + ?, gone = gone + ? WHERE device = ? AND start = ?", (d["created"], int(good), int(there is False), d["id"], start)))
            if good:
                steps.append(("UPDATE phone_slot SET pings = pings + ?, lost = lost + ?, ms_sum = ms_sum + ?, ms_max = max(ifnull(ms_max, 0), ?), var_sum = var_sum + ? WHERE device = ? AND start = ?",
                              (st.sent, st.sent - st.received, st.avg, max(st.rtts), st.jitter or 0, d["id"], start)))
            if there:
                steps.append(devices.seen(store, d, ip, now))
        for n in range(0, len(steps), 400):
            store.write(*steps[n:n + 400])

    def warnings(self, nets, now):
        """{key: warning}. Phones with the same trouble in the same network are one warning."""
        store, where = self.app.monitor.store, voip.Nets(nets)
        rows, slots = {d["id"]: d for d in store.all("SELECT * FROM device WHERE category = 'phone' AND state = 'known'")}, {}
        for r in store.all("SELECT * FROM phone_slot WHERE start > ?", now - 86400 - SLOT):
            if r["device"] in rows and r["born"] == rows[r["device"]]["created"]:
                slots.setdefault(r["device"], []).append(r)
        found = {n["subnet"]: {"gone": [], "slow": [], "loss": []} for n in nets}
        for key, some in slots.items():
            d = rows[key]
            n = where.of(d["ip"] or d["address"])[0] or where.of(d["address"])[0]
            if not n:
                continue
            day, hour = summary(some), summary([r for r in some if r["start"] > now - 3600 - SLOT])
            if self.silent.get(key, 0) >= MISSED:
                if day["answered"] >= LEAST and not d["important"] and devices.expected(devices.schedule_of(d), now):          # a watched phone has an incident of its own
                    found[n["subnet"]]["gone"].append((d, None, False))
                continue
            if hour["answered"] >= LEAST:
                if hour["ms"] >= n["slow"]:
                    found[n["subnet"]]["slow"].append((d, hour["ms"], hour["ms"] >= n["slowest"]))
                if hour["loss"] >= n["loss"]:
                    found[n["subnet"]]["loss"].append((d, hour["loss"], hour["loss"] >= n["lossy"]))
        out = {}
        gone = {d["id"] for some in found.values() for d, _, _ in some["gone"]}
        places = self._places(now, gone) if len(gone) >= MANY else {}
        for n in nets:
            for kind, some in found[n["subnet"]].items():
                if len(some) >= MANY:
                    out["phones:%s:%s" % (kind, n["subnet"])] = self._many(kind, n, some, places)
                else:
                    for d, value, bad in some:
                        out["phones:%s:%d" % (kind, d["id"])] = self._one(kind, n, d, value, bad)
        return out

    def _places(self, now, gone):
        """{device: switch} of the phones that are missed, and how many phones each switch has."""
        some = [p for p in voip.phones(self.app, now, False) if p["seat"]]
        return {"of": {p["id"]: p["seat"]["switch"] for p in some if p["id"] in gone}, "offline": {p["seat"]["switch"] for p in some if p["seat"]["switch_status"] == "problem"}}

    def _one(self, kind, n, d, value, bad):
        title = {"gone": "%s does not answer any more", "slow": "%s answers slowly", "loss": "%s loses packets"}[kind] % d["name"]
        text = {"gone": "This phone answered before, but not at the last %d looks. Diagnose Phone shows its switch port and its power." % MISSED,
                "slow": "%.0f ms on average within the last hour. The limit for %s is %d ms." % (value or 0, n["name"], n["slow"]), "loss": "%.0f%% of the pings were lost within the last hour. The limit for %s is %d%%." % (value or 0, n["name"], n["loss"])}[kind]
        return {"kind": "health", "severity": "problem" if bad else "attention", "basis": "measured", "title": title, "text": text, "link": "#/phones?phone=%d" % d["id"], "device": d["id"]}

    def _many(self, kind, n, some, places):
        names = ", ".join(d["name"] for d, _, _ in some[:5]) + (" and %d more" % (len(some) - 5) if len(some) > 5 else "")
        title = {"gone": "%d phones do not answer any more: %s", "slow": "%d phones answer slowly: %s", "loss": "%d phones lose packets: %s"}[kind] % (len(some), n["name"])
        text = "%s. " % names
        if kind == "gone":
            at = {places["of"].get(d["id"]) for d, _, _ in some} if places else {None}
            one = next(iter(at)) if len(at) == 1 else None
            text += "All of them are connected to the switch %s%s, so look there first." % (one, ", which is offline" if one in places["offline"] else "") if one else "They are connected to several switches, or nobody knows where. Look at what they have in common: the gateway, the VLAN, the switch in front of them."
        else:
            text += "Look at what they have in common: the switch, its uplink, and the gateway."
        return {"kind": "health", "severity": "problem" if kind == "gone" or any(bad for _, _, bad in some) else "attention", "basis": "measured", "title": title, "text": text, "link": "#/phones", "level": 1}


def networks(store, now):
    """{network: {"phones", "ms", "loss", "share"}} of the last 24 hours, for the list of voice networks."""
    where, out = voip.Nets(voip.nets(store)), {}
    rows = {d["id"]: d for d in store.all("SELECT id, ip, address, created FROM device WHERE category = 'phone' AND state = 'known'")}
    for r in store.all("SELECT * FROM phone_slot WHERE start > ?", now - 86400):
        d = rows.get(r["device"])
        n = d and d["created"] == r["born"] and (where.of(d["ip"] or d["address"])[0] or where.of(d["address"])[0])
        if n:
            out.setdefault(n["subnet"], []).append(r)
    return {k: dict(summary(some), phones=len({r["device"] for r in some})) for k, some in out.items()}
