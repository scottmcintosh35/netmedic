"""Failed wireless connections: who fails, where, at which step and why, and whether one device causes most of it.

The failures are records of Cisco Meraki (failedConnections), added up by the hour. A share is only computed among records of the same time,
the same access point and the same meaning of "failed". The numbers of successful tries come from another statistic (connectionStats); where
the two do not agree, the page says so. A device that tries again and again with an old password looks the same as one that guesses:
nothing here calls it an attack."""
import re
from types import SimpleNamespace

from . import makers, merakiradio, merakiwho
from .core import UserError
from .merakifind import make, of, text_of
from .merakistore import DAY, HOUR

STEPS = {"unknown": "Unknown", "assoc": "Association", "auth": "Authentication", "dhcp": "Address (DHCP)", "dns": "Name lookup (DNS)"}
RANGES = {"24h": DAY, "7d": 7 * DAY, "30d": 30 * DAY, "90d": 90 * DAY}
GROUPS = {"client": "By client", "ap": "By access point", "ssid": "By wireless network", "reason": "By reason", "single": "Single failures"}
MANY = .5                                                  # above this share, one device is the reason
# reason: (words, what it means, causes, checks)
WHY = {
    "unknown": ("Unknown failure step", "Meraki did not identify a recognized connection step.", [],
                ["Review the wireless event log for this client and time."]),
    "psk": ("Wrong wireless password", "The device does not prove that it knows the password of the wireless network (WPA-PSK).", ["The password was changed, and the device still uses the old one that it has saved.", "The password was entered wrong on the device.", "The device does not support the kind of encryption of this network."],
            ["Check the client's saved wireless credentials: remove the wireless network on the device and enter the password again.", "Ask whether the password was changed at about the time of the first failure.", "Compare the encryption of the network (WPA2, WPA3) with what the device supports."]),
    "radius": ("Sign-in refused (802.1X, RADIUS)", "The device or its user was not accepted by the RADIUS server, or the server did not answer.", ["The password or certificate of the user or device has expired.", "The RADIUS server cannot be reached, or its shared secret is wrong. Then everybody fails.", "The device does not trust the certificate of the server."],
               ["Look into the log of the RADIUS server for this device.", "See whether other devices fail as well: if all do, begin with the server.", "Check until when the certificates are valid."]),
    "auth": ("Authentication failed", "The device was not let in.", ["The saved password is an old one.", "A rule or a sign-in page refuses the device."], ["Check the saved credentials of the device.", "Look at the access rules of this wireless network."]),
    "assoc": ("Association failed", "The device and the access point did not get as far as the password.", ["The device is too far away, or something disturbs the channel.", "The access point is full, or a minimum speed is set that the device does not reach.", "The device does not support a setting of this network."],
              ["Look at the signal of the device and at the use of the channel.", "Try it close to the access point.", "Compare the settings of the wireless network with the data sheet of the device."]),
    "dhcp": ("No address (DHCP)", "The device was let in but got no address.", ["The DHCP server does not answer in this VLAN.", "All addresses of the range are in use.", "The VLAN does not reach the access point."],
             ["Check whether other devices in this VLAN get an address.", "Look how many addresses of the range are free.", "Check that the port of the access point carries this VLAN."]),
    "dns": ("Names are not found (DNS)", "The device has an address, but no name server answers.", ["The name server that DHCP hands out cannot be reached.", "A firewall rule blocks the name lookup."], ["Look up a name in the same VLAN.", "Compare the name servers that DHCP hands out with those that should be used."]),
}


def reason(step, kind):
    """Which of the explanations fits."""
    if step == "auth":
        return "radius" if re.search(r"802\.?1x|radius|\beap\b", kind, re.I) else "psk" if re.search(r"psk|pre-?shared|passphrase|password|4-way|handshake|sae", kind, re.I) else "auth"
    return step if step in STEPS else "unknown"


def pct(share):
    """A share in %: never 100 unless it is all of them."""
    v = round(100.0 * share)
    return 99 if v == 100 and share < 1 else v


def often(n, first, last):
    """How often something happens, in words."""
    if n < 5 or not last > first:
        return ""
    gap = (last - first) / float(n - 1)
    return "about every %d seconds" % round(gap) if gap < 90 else "about every %d minutes" % round(gap / 60) if gap < 90 * 60 else "about every %d hours" % round(gap / 3600)


def add_up(rows, key):
    """{key: {"n", "first", "last", "macs": {mac: n}, "aps", "ssids", "why": {(step, type): n}}}"""
    out = {}
    for r in rows:
        g = out.setdefault(key(r), {"n": 0, "first": r["first"], "last": r["last"], "macs": {}, "aps": {}, "ssids": {}, "why": {}, "client_reasons": {}})
        g["n"] += r["n"]
        g["first"], g["last"] = min(g["first"], r["first"]), max(g["last"], r["last"])
        reasons = g["client_reasons"].setdefault(r["mac"], {})
        why = reason(r["step"], r["type"])
        reasons[why] = reasons.get(why, 0) + r["n"]
        for name, k in (("macs", r["mac"]), ("aps", r["serial"]), ("ssids", (r["net"], r["ssid"])), ("why", (r["step"], r["type"]))):
            g[name][k] = g[name].get(k, 0) + r["n"]
    return out


def top(d):
    return max(d.items(), key=lambda kv: kv[1]) if d else (None, 0)


def main_reason(g):
    by = {}
    for (step, kind), n in g["why"].items():
        by[reason(step, kind)] = by.get(reason(step, kind), 0) + n
    return top(by)


def focus(g):
    """Where the failures come from: {"kind": one, few, ssid, step or spread, "share", "macs"}. g: from add_up."""
    ranked = sorted(g["macs"].items(), key=lambda kv: -kv[1])
    one = ranked[0][1] / float(g["n"])
    if ranked[0][0] and one > MANY:
        return {"kind": "one", "why": top(g["client_reasons"][ranked[0][0]])[0], "share": one, "macs": [ranked[0][0]]}
    few = sum(n for _, n in ranked[:3]) / float(g["n"])
    if len(ranked) > 5 and few >= .8 or 1 < len(ranked) <= 3:
        return {"kind": "few", "share": few, "macs": [m for m, _ in ranked[:3]]}
    ssid, n = top(g["ssids"])
    if len(g["ssids"]) > 1 and n >= .8 * g["n"]:
        return {"kind": "ssid", "share": n / float(g["n"]), "macs": [], "ssid": ssid}
    why, n = main_reason(g)
    if n >= .8 * g["n"]:
        return {"kind": "step", "share": n / float(g["n"]), "macs": [], "why": why}
    return {"kind": "spread", "share": one, "macs": []}


def advice(g):
    """The reason that the advice is about: that of the client that causes most of the failures, otherwise the most frequent one of all."""
    return focus(g).get("why") or main_reason(g)[0]


def sentence(g, where="on this access point", called=None):
    """What stands out, in one or two sentences. called: a function for the names of the clients."""
    if not g or g["n"] < 5:
        return ""
    f, (why, _) = focus(g), main_reason(g)
    if f["kind"] == "one":
        step = {"unknown": "Review this client’s wireless event log", "psk": "Check the client's saved wireless credentials", "radius": "Check the account or certificate of this client", "auth": "Check the client's saved wireless credentials", "assoc": "Check the signal and the settings of this client", "dhcp": "Check why this client gets no address", "dns": "Check the name lookup of this client"}[f["why"]]
        return "%s accounts for %s%d%% of wireless connection failures %s. %s before troubleshooting the access point." % ("One client", "" if f["share"] == 1 else "approximately ", pct(f["share"]), where, step)
    if f["kind"] == "few":
        return "%d clients account for approximately %d%% of wireless connection failures %s. Begin with these clients." % (len(f["macs"]), pct(f["share"]), where)
    if f["kind"] == "ssid":
        return "Approximately %d%% of the failures %s concern one wireless network, with %d different clients. Check the settings of this network." % (pct(f["share"]), where, len(g["macs"]))
    if f["kind"] == "step":
        return "%d different clients fail %s, approximately %d%% of the time for the same reason: %s. This speaks for a common cause and not for a single client." % (len(g["macs"]), where, pct(f["share"]), WHY[why][0].lower())
    return "The failures %s are spread over %d clients and several reasons. No single client stands out." % (where, len(g["macs"]))


def taken(db, since, until=None, **at):
    """Records of the time, added up: [{"net", "serial", "mac", "ssid", "step", "type", "n", "first", "last"}]."""
    cond, values = ["hour >= ?"], [int(since // HOUR * HOUR)]
    if until:
        cond.append("hour < ?")
        values.append(until)
    for k, v in at.items():
        cond.append("%s = ?" % k)
        values.append(v)
    return db.all("SELECT net, serial, mac, ssid, step, type, sum(n) AS n, min(first) AS first, max(last) AS last FROM fail WHERE %s GROUP BY net, serial, mac, ssid, step, type" % " AND ".join(cond), *values)


def ssids(devs):
    """{(network, number): name} as the access points send them."""
    out = {}
    for p in devs:
        for r in p["live"].get("radio") or ():
            if r.get("n") is not None and r["ssid"]:
                out[(p["data"]["net"], r["n"])] = r["ssid"]
    return out


def ssid_name(names, net, n):
    return names.get((net, n)) or ("Not known" if n < 0 else "SSID number %d" % n)


# --- what is recognized after each synchronization -----------------------------------------------------------------------------------

def findings(x, s, now):
    from .merakiview import View
    db, out = x.db, {}
    rows = taken(db, now - DAY)
    if not rows:
        return out
    devs = db.by_ref("dev")
    names, who = ssids(devs.values()), merakiwho.Who(View(SimpleNamespace(monitor=x.links.monitor, links=x.links), now))
    called = lambda m: who.name(m)["name"]          # noqa: E731
    page = lambda net, **q: "#/meraki/failures?" + "&".join("%s=%s" % kv for kv in [("net", net)] + sorted(q.items()))          # noqa: E731
    covered = set()
    for serial, g in add_up(rows, lambda r: r["serial"]).items():
        ap = devs.get(serial)
        if not ap or g["n"] < 20:
            continue
        t = ap["live"].get("tries") or {}
        total = sum(t.values())
        share = 100.0 * (total - t.get("success", 0)) / total if total >= 20 else None
        if (share is None or share < s["meraki_failed"]) and g["n"] < s["meraki_repeat"]:
            continue
        f, (why, _) = focus(g), main_reason(g)
        failed = total - t.get("success", 0)
        same = not total or abs(failed - g["n"]) <= max(5, .25 * max(failed, g["n"]))
        one = f["kind"] == "one"
        overall = why
        if one:
            why = f["why"]
            covered.add((ap["data"]["net"], f["macs"][0]))
        net, (sid, sn) = ap["data"]["net"], top(g["ssids"])
        out["wifi:" + serial] = (make("wifi", "%s: %s" % (ap["name"], "one client causes most of the failed connections" if one else "many wireless connections fail"), sentence(g), "Each failed try takes time on the channel that all clients share. As long as others connect without trouble, the access point itself is probably fine." if one else WHY[why][1], "attention", "probable",
                                      measured=[("Failed, by the records", g["n"]), ("Failed, of all tries", "%.1f%% (%d of %d)" % (share, failed, total) if share is not None else "Not known"), ("Clients that failed", len(g["macs"])), ("Client with most failures", "%s, %s (%d failures, %d%%)" % (called(top(g["macs"])[0]), top(g["macs"])[0], top(g["macs"])[1], pct(top(g["macs"])[1] / float(g["n"])))),
                                                ("Most frequent reason overall", WHY[overall][0]), ("Leading client's most frequent reason", WHY[why][0]) if one else None, ("Wireless network", "%s (%d%%)" % (ssid_name(names, *sid), pct(sn / float(g["n"])))), ("Clients connected now", ap["live"].get("clients")), ("Time", "The last 24 hours, to the hour"), None if same else ("Uncertain", "The statistics of Cisco Meraki count %d failures and its records %d. The shares are computed from the records." % (failed, g["n"]))],
                                      causes=WHY[why][2], checks=WHY[why][3], affected=[called(m) for m in sorted(g["macs"], key=lambda m: -g["macs"][m])[:10]], value=g["n"], begun=g["first"], link=page(net, ap=ap["id"])), {"part": ap["id"], "net": net, "mac": f["macs"][0] if one else ""})
    for (net, mac), g in add_up(rows, lambda r: (r["net"], r["mac"])).items():
        if g["n"] < s["meraki_repeat"] or not mac:
            continue
        why, n = main_reason(g)
        seen = db.one("SELECT failed, success FROM attempt WHERE net = ? AND mac = ? AND time > ?", net, mac, now - DAY)
        notes = [("Tries again", often(g["n"], g["first"], g["last"])), ("Successful in the last 24 hours", seen["success"] if seen else None)]
        roams = "It fails at %d access points. It moves around, or hears several of them equally well." % len(g["aps"]) if len(g["aps"]) >= 3 else ""
        out["client:%s:%s" % (net, mac)] = (make("client", "%s cannot connect to the wireless network" % called(mac) if not seen or not seen["success"] else "%s fails again and again to connect" % called(mac), "%d failed tries in the last 24 hours. %s%s" % (g["n"], WHY[why][1], " " + roams if roams else ""), "The device does not work without the network, and it goes on trying by itself.", "information" if (net, mac) in covered else "attention", "probable",
                                                 measured=[("Hardware address", mac), ("Manufacturer", makers.words(mac)), ("Failed", g["n"])] + notes + [("Reason", "%s (%d%% of its failures)" % (WHY[why][0], pct(n / float(g["n"])))), ("Access points", ", ".join(devs[a]["name"] for a in g["aps"] if a in devs)), ("Wireless network", ", ".join(ssid_name(names, *k) for k in g["ssids"]))],
                                                 causes=WHY[why][2], checks=WHY[why][3], affected=[called(mac)], value=g["n"], begun=g["first"], link="#/meraki/failures?net=%s&mac=%s&one=1" % (net, mac)), {"net": net, "mac": mac})
    for (net, sid), g in add_up(rows, lambda r: (r["net"], r["ssid"])).items():
        why, n = main_reason(g)
        if len(g["macs"]) >= 5 and len(g["aps"]) >= 2 and n >= .7 * g["n"] and top(g["macs"])[1] < MANY * g["n"] and g["n"] >= s["meraki_repeat"]:
            out["ssid:%s:%d" % (net, sid)] = (make("ssid", "Wireless network %s: %s" % (ssid_name(names, net, sid), WHY[why][0].lower()), "%d clients failed at %d access points in the last 24 hours, approximately %d%% of the time for the same reason." % (len(g["macs"]), len(g["aps"]), pct(n / float(g["n"]))), "Many clients at several access points speak for something that they share, and not for a single device.", "problem" if why in ("dhcp", "dns", "radius") else "attention", "probable",
                                                    measured=[("Failed", g["n"]), ("Clients", len(g["macs"])), ("Access points", ", ".join(devs[a]["name"] for a in g["aps"] if a in devs)), ("Reason", WHY[why][0])], causes=WHY[why][2], checks=WHY[why][3], affected=[called(m) for m in g["macs"]][:10], value=g["n"], begun=g["first"], link=page(net, ssid=sid)), {"net": net})
    return out


# --- the pages ----------------------------------------------------------------------------------------------------------------------

KEYS = ("net", "org", "ap", "ssid", "mac", "q", "maker", "step", "reason", "least", "range", "from", "to", "by", "page")


class Failures:
    def __init__(self, view):
        self.v, self.db, self.who = view, view.db, view.who_is()
        self.names = ssids(view.parts("dev"))

    def window(self, f):
        """(from, to, is it the last 24 hours)"""
        now, number = self.v.now, lambda k: float(f[k]) if re.match(r"^\d{9,11}$", f.get(k) or "") else None
        a, b = number("from"), number("to")
        if a or b:
            b = min(b or now, now)
            a = max(a or b - 7 * DAY, now - 180 * DAY)
            if a >= b:
                raise UserError("the first day has to be before the last one")
            return a, b, False
        span = f.get("range") or "24h"
        if span not in RANGES:
            raise UserError("unknown range")
        return now - RANGES[span], now, span == "24h"

    def matches(self, mac, q):
        q = (q or "").strip().lower()
        if not q or q in self.name(mac)["name"].lower():
            return True
        bare = re.sub(r"[^0-9a-f]", "", q)
        return len(bare) >= 4 and re.fullmatch(r"[0-9a-f:. -]+", q) and bare in mac.lower().replace(":", "")

    @staticmethod
    def minimum(rows, f):
        least = int(f["least"]) if re.fullmatch(r"[0-9]{1,7}", f.get("least") or "") else 0
        if least <= 1:
            return rows
        totals = {}
        for row in rows:
            key = (row["net"], row["mac"])
            totals[key] = totals.get(key, 0) + row.get("n", 1)
        return [row for row in rows if totals[row["net"], row["mac"]] >= least]

    def rows(self, f):
        """The records that fit, added up."""
        a, b, day = self.window(f)
        ap = self.v.part(int(f["ap"]), "dev") if str(f.get("ap") or "").isdigit() else None
        nets = {p["ref"] for p in self.v.parts("net") if (not f.get("net") or p["ref"] == f["net"]) and (not f.get("org") or p["data"]["org"] == f["org"])}
        at = {}
        if ap:
            at["serial"] = ap["ref"]
        if f.get("mac"):
            v = makers.clean(f["mac"])
            at["mac"] = ":".join(v[i:i + 2] for i in range(0, 12, 2)) if v else "none"
        if re.match(r"^\d{1,3}$", f.get("ssid") or ""):
            at["ssid"] = int(f["ssid"])
        if f.get("step") in STEPS:
            at["step"] = f["step"]
        out = []
        for r in taken(self.db, a, b, **at):
            if r["net"] not in nets or f.get("reason") and reason(r["step"], r["type"]) != f["reason"] or f.get("maker") and f["maker"].lower() not in makers.words(r["mac"]).lower():
                continue
            if self.matches(r["mac"], f.get("q")):
                out.append(r)
        return self.minimum(out, f), a, b, day, ap

    def name(self, mac):
        c = self.clients().get(mac)
        return self.who.name(mac, c["name"] if c else "", c["ref"] if c else "")

    def clients(self):
        return self.v.once("fail clients", lambda: {c["mac"]: c for c in self.db.all("SELECT * FROM client ORDER BY last")})

    def client(self, mac):
        n, d = self.name(mac), self.who.device(mac)
        return {"mac": mac, "name": n["name"], "from": n["from_text"], "maker": makers.words(mac), "random": makers.find(mac)["state"] == "random", "device": d and d["id"], "device_name": d and d["name"]}

    def group(self, key, g, by, total):
        devs = self.v.refs("dev")
        why, n = main_reason(g)
        step, kind = top(g["why"])[0]
        r = {"n": g["n"], "share": pct(g["n"] / float(total)), "first": g["first"], "last": g["last"], "clients": len(g["macs"]), "aps": len(g["aps"]), "often": often(g["n"], g["first"], g["last"]) if len(g["macs"]) == 1 else "",
             "reason": why, "reason_text": WHY[why][0], "reason_share": pct(n / float(g["n"])), "step": STEPS.get(step, step), "type": kind}
        (net, sid), _ = top(g["ssids"])
        r.update(ssid=sid, ssid_name=ssid_name(self.names, net, sid), net=self.v.net(net)["name"], netref=net, ssids=len(g["ssids"]))
        dev = devs.get(top(g["aps"])[0])
        r.update(ap=dev["name"] if dev else top(g["aps"])[0] or "–", apid=dev and dev["id"])
        if by == "client":
            r.update(self.client(key[1]))
        elif by == "reason":
            r.update(step=STEPS.get(key[0], key[0]), type=key[1], reason=reason(*key), reason_text=WHY[reason(*key)][0], stepid=key[0])
        return r

    def tries(self, rows, f, ap, day):
        """Successful and failed tries by the statistics of Meraki, only where they speak of the same: 24 hours, and an access point or whole networks."""
        if not day or any(f.get(k) for k in ("ssid", "mac", "q", "maker", "step", "reason", "least")):
            return None
        nets = {p["ref"] for p in self.v.parts("net") if (not f.get("net") or p["ref"] == f["net"]) and (not f.get("org") or p["data"]["org"] == f["org"])}
        some = [ap] if ap else [p for p in self.v.parts("dev") if p["data"]["type"] == "wireless" and p["data"]["net"] in nets]
        got = [p["live"]["tries"] for p in some if p["live"].get("tries")]
        if not got:
            return None
        total, good = sum(sum(t.values()) for t in got), sum(t["success"] for t in got)
        return {"total": total, "success": good, "failed": total - good, "percent": round(100.0 * (total - good) / total, 1) if total else None, "aps": len(got), "of": len(some)}

    def page(self, f, at=0, size=50):
        by = f.get("by") or "client"
        if by not in GROUPS:
            raise UserError("bad request")
        rows, a, b, day, ap = self.rows(f)
        whole = add_up(rows, lambda r: 0).get(0)
        keys = {"client": lambda r: (r["net"], r["mac"]), "ap": lambda r: r["serial"], "ssid": lambda r: (r["net"], r["ssid"]), "reason": lambda r: (r["step"], r["type"]), "single": lambda r: 0}
        groups = sorted(add_up(rows, keys[by]).items(), key=lambda kv: -kv[1]["n"]) if by != "single" else []
        t = self.tries(rows, f, ap, day)
        where = "on this access point" if ap else "in this network" if f.get("net") else "in all networks"
        notes, jobs = [], self.jobs(f)
        if t and whole and abs(t["failed"] - whole["n"]) > max(5, .25 * max(t["failed"], whole["n"])):
            notes.append("The statistics of Cisco Meraki count %d failed tries and its single records %d in about the same time. Shares are computed from the records alone." % (t["failed"], whole["n"]))
        if t and t["aps"] < t["of"]:
            notes.append("For %d of %d access points there are no statistics yet." % (t["of"] - t["aps"], t["of"]))
        out = {"by": by, "groups": [list(x) for x in GROUPS.items()], "rows": [self.group(k, g, by, whole["n"]) for k, g in groups[at * size:(at + 1) * size]], "total": len(groups), "page": at, "pages": -(-len(groups) // size), "window": [a, b, day], "tries": t, "notes": notes, "read": jobs, "says": sentence(whole, where) if whole and not f.get("mac") else "",
               "sum": whole and dict(self.group(None, whole, "", whole["n"]), macs=[dict(self.client(m), n=n, share=pct(n / float(whole["n"]))) for m, n in sorted(whole["macs"].items(), key=lambda kv: -kv[1])[:3]]), "curve": self.curve(f, rows, a, b), "at": ap and {"id": ap["id"], "name": ap["name"]}}
        out["options"] = {"aps": sorted(([p["id"], p["name"]] for p in self.v.parts("dev") if p["data"]["type"] == "wireless" and (not f.get("net") or p["data"]["net"] == f["net"])), key=lambda x: x[1].lower()), "ssids": sorted({(n, name) for (net, n), name in self.names.items() if not f.get("net") or net == f["net"]}), "steps": list(STEPS.items()), "reasons": [[k, w[0]] for k, w in WHY.items()], "ranges": [["24h", "24 hours"], ["7d", "7 days"], ["30d", "30 days"], ["90d", "90 days"]]}
        return out

    def jobs(self, f):
        """When the records were read, and why not if they were not."""
        from .merakisync import explain
        from .merakiread import reason as means
        nets = [p for p in self.v.parts("net") if "wireless" in p["data"]["types"] and (not f.get("net") or p["ref"] == f["net"]) and (not f.get("org") or p["data"]["org"] == f["org"])]
        jobs = {r["scope"]: r for r in self.db.all("SELECT scope, worked, status, error FROM job WHERE name = 'failures'")}
        bad = [(p["name"], means(jobs[p["ref"]]["status"]), jobs[p["ref"]]["error"]) for p in nets if p["ref"] in jobs and jobs[p["ref"]]["error"]]
        times = [jobs[p["ref"]]["worked"] for p in nets if p["ref"] in jobs and jobs[p["ref"]]["worked"]]
        return {"wireless": len(nets), "time": min(times) if times else None, "waiting": [p["name"] for p in nets if p["ref"] not in jobs][:10], "bad": [{"net": n, "text": explain(k, "failures") or words} for n, k, words in bad[:5]], "off": not self.v.x.set["failures"]}

    def curve(self, f, rows, a, b):
        """Failures over time, with the same filters."""
        step = HOUR if b - a <= 2 * DAY else 6 * HOUR if b - a <= 8 * DAY else DAY
        if not rows:
            return {"step": step, "points": []}
        keep = {(r["net"], r["serial"], r["mac"], r["ssid"], r["step"], r["type"]) for r in rows}
        start, out = int(a // step * step), {}
        for r in self.db.all("SELECT * FROM fail WHERE hour >= ? AND hour < ?", int(a // HOUR * HOUR), b):
            if (r["net"], r["serial"], r["mac"], r["ssid"], r["step"], r["type"]) in keep:
                k = int(r["hour"] // step * step)
                out[k] = out.get(k, 0) + r["n"]
        return {"step": step, "points": [[t, out.get(t, 0)] for t in range(start, int(b) + 1, step)]}

    def single(self, f):
        """The single failures, asked for now. Meraki answers for one network and at most seven days."""
        if not f.get("net") or f["net"] not in self.v.refs("net"):
            raise UserError("choose a network to see the single failures")
        from .merakiread import iso, tried
        a, b, _ = self.window(f)
        a = max(a, b - 7 * DAY + 60)
        ap = self.v.part(int(f["ap"]), "dev") if str(f.get("ap") or "").isdigit() else None
        q = {"t0": iso(a // 300 * 300), "t1": iso(b // 300 * 300)}
        if ap:
            q["serial"] = ap["ref"]
        if f.get("mac") and not makers.clean(f["mac"]):
            return {"rows": [], "total": 0, "from": a, "to": b}
        if makers.clean(f.get("mac")):
            v = makers.clean(f["mac"])
            q["clientId"] = ":".join(v[i:i + 2] for i in range(0, 12, 2))
        if re.match(r"^\d{1,3}$", f.get("ssid") or ""):
            q["ssid"] = f["ssid"]
        devs, out = self.v.refs("dev"), []
        for e in tried(self.v.x.live("/networks/%s/wireless/failedConnections" % f["net"], q, 240)):
            if f.get("step") and e["step"] != f["step"] or f.get("reason") and reason(e["step"], e["type"]) != f["reason"] or f.get("maker") and f["maker"].lower() not in makers.words(e["mac"]).lower():
                continue
            if not self.matches(e["mac"], f.get("q")):
                continue
            if any(k in q and str(q[k]) != str(e[field]) for k, field in (("serial", "serial"), ("clientId", "mac"), ("ssid", "ssid"))):
                continue
            e["net"] = f["net"]
            out.append(e)
        events = self.minimum(out, f)
        out = []
        for e in events:
            d = devs.get(e["serial"])
            out.append(dict(self.client(e["mac"]), time=e["time"], ap=d["name"] if d else e["serial"], apid=d and d["id"], ssid_name=ssid_name(self.names, f["net"], e["ssid"]), step=STEPS.get(e["step"], e["step"]), type=e["type"], reason_text=WHY[reason(e["step"], e["type"])][0], netref=f["net"]))
        out.sort(key=lambda r: -r["time"])
        return {"rows": out[:300], "total": len(out), "from": a, "to": b}

    def one(self, net, mac):
        """Everything about a client that fails, also if Meraki does not know it as a client."""
        if net not in self.v.refs("net"):
            raise UserError("choose a network")
        rows = taken(self.db, self.v.now - 180 * DAY, net=net, mac=mac)
        g, day = add_up(rows, lambda r: 0).get(0), add_up(taken(self.db, self.v.now - DAY, net=net, mac=mac), lambda r: 0).get(0)
        c = self.db.one("SELECT * FROM client WHERE net = ? AND mac = ?", net, mac)
        seats = [self.v.seat(s) for s in self.v.x.log.places([mac], limit=20)]
        if not g and not c and not seats:
            raise UserError("no failed connection of this hardware address was read")
        t, dev = self.db.one("SELECT * FROM attempt WHERE net = ? AND mac = ?", net, mac), self.who.device(mac)
        base, kind = self.v.base(net), merakiwho.guess(mac)
        n = self.name(mac)
        matches = self.who.possible(mac, n["name"] if n["from"] in ("mine", "meraki", "host") else "", c["ip"] if c else "", base["place"] or base["net"], kind[0])
        sig = self.db.one("SELECT * FROM signal WHERE net = ? AND mac = ?", net, mac)
        limit = self.v.limits()["meraki_snr"]
        out = dict(self.client(mac), **base, card=makers.view(mac), kind=kind[1], raw=n["raw"], known=c and dict(online=bool(c["online"]), last=c["last"], ip=c["ip"], ssid=c["ssid"]), inventory=bool(dev or matches and matches[0]["sure"] == "confirmed"), matches=matches, glpi=bool(self.who.glpi and self.who.glpi.on), glpi_search="%s/front/search.php?globalsearch=%s" % (self.who.glpi.set["url"], mac) if self.who.glpi and self.who.glpi.on and self.who.glpi.set.get("url") else "", manual=bool(self.who.said("name").get(mac)),
                   seats=seats, words=self.db.words(mac, "client", "name", "asset"), findings=[x for x in of(self.db, mac=mac)], tries=t and {"failed": t["failed"], "success": t["success"], "time": t["time"], "good": t["good"]}, signal=sig and dict(sig, state_text=merakiradio.STATES[sig["state"]], quality=merakiradio.quality(sig["snr"], limit)[1]))
        if g:
            by = lambda key, rows_: sorted(add_up(rows_, key).items(), key=lambda kv: -kv[1]["n"])          # noqa: E731
            why = main_reason(day or g)[0]
            out.update(sum=self.group(None, g, "", g["n"]), day=day and self.group(None, day, "", day["n"]), reasons=[self.group(k, x, "reason", g["n"]) for k, x in by(lambda r: (r["step"], r["type"]), rows)], places=[self.group(k, x, "ap", g["n"]) for k, x in by(lambda r: r["serial"], rows)], nets=sorted({ssid_name(self.names, net, r["ssid"]) for r in rows}),
                       curve=self.curve({}, rows, self.v.now - 7 * DAY, self.v.now), means=WHY[why][1], causes=WHY[why][2], checks=self.checks(why, out, day or g))
            from .merakifind import number
            out["ticket"] = number("client:%s:%s" % (net, mac))
        return out

    def checks(self, why, out, g):
        first = []
        if not out["inventory"]:
            first.append("Find the device: its manufacturer is %s, and it tries at %s." % (out["maker"], " and ".join(sorted(self.v.refs("dev")[a]["name"] for a in g["aps"] if a in self.v.refs("dev"))[:3]) or "an access point that is not known"))
        return first + WHY[why][3] + ["If nobody knows the device, ask at the location before anything is blocked. Failed tries alone do not mean that somebody is attacking."]

    def short(self, f):
        """For the overview: the last 24 hours in all networks."""
        if not self.db:
            return None
        rows = taken(self.db, self.v.now - DAY)
        f = {k: f[k] for k in ("org", "net") if f.get(k)}
        nets = {p["ref"] for p in self.v.parts("net") if (not f.get("net") or p["ref"] == f["net"]) and (not f.get("org") or p["data"]["org"] == f["org"])}
        g = add_up([r for r in rows if r["net"] in nets], lambda r: 0).get(0)
        read = self.jobs(f)
        if not read["wireless"]:
            return None
        t = self.tries([], f, None, True)
        return {"read": read["time"], "bad": bool(read["bad"]), "sum": g and self.group(None, g, "", g["n"]), "says": sentence(g, "in this network" if f.get("net") else "in all networks") if g else "", "tries": t, "clients": [dict(self.client(m), n=n, share=pct(n / float(g["n"])), netref=next(r["net"] for r in rows if r["mac"] == m and r["net"] in nets)) for m, n in sorted(g["macs"].items(), key=lambda kv: -kv[1])[:5]] if g else []}

    def text(self, net, mac):
        """What is known about a failing client, to pass on. No password and no key is in there, because NetMedic does not have them."""
        from . import reports
        d, when = self.one(net, mac), reports.when
        out = ["Failed wireless client", "Made by NetMedic: %s" % when(self.v.now), "", "Name: %s (%s)" % (d["name"], d["from"]), "Hardware address: %s" % mac, "Manufacturer: %s" % d["maker"], "Network: %s" % d["net"]]
        if not d["inventory"]:
            out.append(NOBODY)
        if d.get("sum"):
            out += ["", "Failed tries: %d, from %s to %s" % (d["sum"]["n"], when(d["sum"]["first"]), when(d["sum"]["last"])), "In the last 24 hours: %d" % (d["day"]["n"] if d["day"] else 0), "Wireless networks: %s" % ", ".join(d["nets"])]
            out += ["", "Reasons:"] + ["- %s, %s: %d" % (r["step"], r["type"] or r["reason_text"], r["n"]) for r in d["reasons"]] + ["", "Access points:"] + ["- %s: %d" % (r["ap"], r["n"]) for r in d["places"]]
            out += ["", "What it means: %s" % d["means"], "", "Possible causes:"] + ["- " + t for t in d["causes"]] + ["", "What to check:"] + ["- " + t for t in d["checks"]]
        for x in d["findings"]:
            out += ["", "Finding: "] + text_of(x)
        if d["matches"]:
            out += ["", "Assets of GLPI that it may be:"] + ["- %s (%s): %s" % (m["name"], m["sure_text"], "; ".join(m["why"])) for m in d["matches"]]
        if d["words"]:
            out += ["", "Notes:"] + ["- %s, %s: %s" % (when(w["time"]), w["who"], w["text"] or w["what"]) for w in d["words"]]
        return "\n".join(out) + "\n"


NOBODY = "No matching inventory record. This device may have attempted to connect without completing authentication."
