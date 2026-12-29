"""The pages about Cisco Meraki: what was read, in the form that the browser shows.

Lists and pictures come from the file, so they also work while Meraki cannot be reached, and then say how old they are. Only
details that Meraki keeps itself (traffic of a port, packets, events, signals) are asked when somebody looks at them.
"""
import re

from . import inventory, merakiwatch, unify, virtview
from .core import UserError
from .merakilog import WORDS
from .merakiread import moment, ref_of, speed
from .merakistore import DAY, HOUR, port_order
from .virtual import number, record, rows, text

PLAIN = ("Port disconnected", "Port disabled")             # these say the same as the state of the port
LOOKS = {"connected": "Connected", "warning": "Connected, with a warning", "fault": "Error", "empty": "Disconnected", "off": "Turned off in Meraki", "unknown": "Not known"}
RANGES = {"24h": DAY, "7d": 7 * DAY, "30d": 30 * DAY, "90d": 90 * DAY, "1y": 365 * DAY}
METRICS = {"appliance": [("wan1.delay", "WAN1: delay", "ms"), ("wan1.loss", "WAN1: loss", "%"), ("wan1.down", "WAN1: received", "kbit/s"), ("wan1.up", "WAN1: sent", "kbit/s"), ("wan2.delay", "WAN2: delay", "ms"), ("wan2.loss", "WAN2: loss", "%"), ("wan2.down", "WAN2: received", "kbit/s"), ("wan2.up", "WAN2: sent", "kbit/s"),
                         ("cellular.delay", "Cellular: delay", "ms"), ("cellular.loss", "Cellular: loss", "%")],
           "wireless": [("clients", "Clients", ""), ("busy2.4", "2.4 GHz: channel in use", "%"), ("busy5", "5 GHz: channel in use", "%"), ("busy6", "6 GHz: channel in use", "%"), ("failed", "Tries to connect that failed", "%"), ("delay", "Wireless delay", "ms")],
           "switch": [("watts", "Power for connected devices", "W")]}
FIBER = re.compile(r"^MS4[125]\d", re.I)                   # aggregation switches: all of their ports are for modules


class View:
    """One request. What several parts of a page need is read once."""

    def __init__(self, app, now, people=False):
        self.app, self.links, self.x, self.now, self.people, self.kept = app, app.links, app.links.services["meraki"], now, people, {}
        self.db = self.x.db if self.x.used() else None

    def once(self, key, make):
        if key not in self.kept:
            self.kept[key] = make()
        return self.kept[key]

    def parts(self, kind):
        return self.once(("parts", kind), lambda: self.db.parts(kind) if self.db else [])

    def refs(self, kind):
        return self.once(("refs", kind), lambda: {p["ref"]: p for p in self.parts(kind)})

    def part(self, key, *kinds):
        p = self.db.part(key) if self.db and key else None
        if not p or p["gone"] is not None or kinds and p["kind"] not in kinds:
            raise UserError("that does not exist any more")
        return p

    def net(self, ref):
        return self.refs("net").get(ref, {"name": "", "data": {"org": "", "types": [], "url": ""}})

    def linked(self):
        """{number of a part: device of NetMedic}"""
        return self.once("linked", lambda: {p["id"]: d for d, p in merakiwatch.joined(self.links).items()})

    def own(self):
        """{hardware address: device of NetMedic}"""
        return self.once("own", lambda: {d["mac"]: d for d in self.app.monitor.store.all("SELECT id, name, mac, category, location, department FROM device WHERE state = 'known' AND mac IS NOT NULL")} if self.app.monitor.store else {})

    def employees(self):
        """{device: who uses it}, only for those who may see it."""
        def make():
            if not self.people or not self.links.used():
                return {}
            return {r["device"]: r["value"] for r in self.links.db.all("SELECT device, born, value FROM fact WHERE field = 'user'") if self.links.born().get(r["device"]) == r["born"]}
        return self.once("employees", make)

    def base(self, ref):
        """Where something is: network, organization and location."""
        n = self.net(ref)
        return {"net": n["name"], "netref": ref, "org": self.refs("org").get(n["data"]["org"], {"name": ""})["name"], "orgref": n["data"]["org"], "place": self.x.place(ref)}

    def stale(self, scope, *jobs):
        """Is something older than it should be? (time of the last good reading, is that too old)"""
        found = self.once("jobs", lambda: {(r["scope"], r["name"]): r for r in self.db.all("SELECT * FROM job")} if self.db else {})
        times = [(found.get((scope, j)) or {}).get("worked") for j in jobs]
        if any(t is None for t in times):
            return None, True
        return min(times), self.now - min(times) > (3 * self.x.every() + 600 if jobs[0] in ("status", "portstatus", "uplinks") else 3 * HOUR)

    # --- rows

    def device(self, p):
        d, q = p["data"], p["live"]
        read, old = self.stale(d["org"], "status")
        status, words = merakiwatch.WORDS.get(q.get("status"), ("untested", "Not known"))
        out = dict(self.base(d["net"]), id=p["id"], serial=p["ref"], name=p["name"], type=d["type"], model=d["model"], mac=d["mac"], ip=d["ip"], public=d.get("public", ""), firmware=d["firmware"], address=d["address"], tags=d["tags"], status="untested" if old and status == "healthy" else status, state=words, raw=q.get("status"),
                   since=q.get("since"), up=q.get("up"), read=read, stale=old, device=self.linked().get(p["id"]))
        if d["type"] == "switch":
            ports = self.by_switch().get(p["ref"], [])
            looks = [look(x) for x in ports]
            out.update(ports=len(ports), used=sum(k in ("connected", "warning") or k == "fault" and x["live"].get("status") == "connected" for k, x in zip(looks, ports)), free=sum(k == "empty" for k in looks), errors=looks.count("fault") + looks.count("warning"), powered=sum(bool(x["live"].get("power")) for x in ports), watts=q.get("watts"),
                       stack=next((s["name"] for s in self.parts("stack") if p["ref"] in s["data"]["members"]), ""))
        if d["type"] == "wireless":
            busy = q.get("busy") or {}
            out.update(clients=q.get("clients"), busy=max((b["total"] for b in busy.values()), default=None), bands=busy, radio=q.get("radio") or [], failed=merakiwatch.failed(q), delay=q.get("delay"), heavy=[a[0] for a in merakiwatch.overloaded(q, self.limits())])
        if d["type"] == "appliance":
            out.update(uplinks=q.get("uplinks") or [], use=q.get("use") or {}, ha=q.get("ha"), role=q.get("role"), active=self.active(p))
        return out

    def limits(self):
        from . import settings
        return settings.current()

    def by_switch(self):
        def make():
            out = {}
            for p in self.parts("port"):
                out.setdefault(p["data"]["serial"], []).append(p)
            return out
        return self.once("by switch", make)

    def active(self, p):
        """Does this appliance of a pair carry the traffic now? The API does not say it; it follows from which one answers for the VPN, or has an active uplink. None: nobody can tell."""
        pair = [d for d in self.parts("dev") if d["data"]["type"] == "appliance" and d["data"]["net"] == p["data"]["net"]]
        if len(pair) < 2:
            return None
        vpn = self.refs("vpn").get(p["data"]["net"])
        if vpn and vpn["live"].get("serial") in {d["ref"] for d in pair}:
            return vpn["live"]["serial"] == p["ref"]
        works = [d for d in pair if merakiwatch.carries(d) and d["live"].get("status") in ("online", "alerting")]
        return works[0]["id"] == p["id"] if len(works) == 1 else None

    def port(self, p, clients=None):
        d, q, k = p["data"], p["live"], look(p)
        serial = d["serial"]
        dev = self.refs("dev").get(serial)
        there = (self.seats() if clients is None else clients).get((serial, d["port"]), [])
        return dict(self.base(dev["data"]["net"]) if dev else {}, id=p["id"], switch=dev and dev["name"], switchid=dev and dev["id"], port=d["port"], name=d.get("label") or "", tags=d.get("tags") or [], look=k, state=LOOKS[k], status=q.get("status"), on=d.get("enabled", q.get("on")), type=d.get("type") or "", vlan=d.get("vlan"), voice=d.get("voice"), allowed=d.get("allowed") or "",
                    uplink=bool(q.get("uplink")), trunk=d.get("type") == "trunk", speed=q.get("speed") or "", mbit=(speed(q.get("speed")) or 0) / 1e6 or None, duplex=q.get("duplex") or "", poe=d.get("poe"), power=q.get("power"), watts=q.get("watts"), kbps=q.get("kbps"), traffic=(q.get("kbps") or [None])[0], errors=[e for e in q.get("errors") or [] if e not in PLAIN], warnings=q.get("warnings") or [],
                    near=q.get("near") and {n: q["near"].get(n) for n in ("name", "port", "ip", "about", "how")}, since=q.get("since"), clients=[self.who(c) for c in there[:6]], count=len(there))

    def seats(self):
        return self.once("seats", lambda: merakiwatch.neighbours(self.db, self.now) if self.db else {})

    def who(self, c):
        """A client in a few words."""
        d = self.own().get(c["mac"])
        return {"mac": c["mac"], "name": d["name"] if d else c["name"] or c["mac"], "ip": c["ip"], "device": d and d["id"], "category": d and d["category"], "vlan": c["vlan"], "net": c.get("net")}

    def client(self, c):
        d, dev = self.own().get(c["mac"]), self.refs("dev").get(c["serial"])
        return dict(self.base(c["net"]), mac=c["mac"], name=c["name"] or c["mac"], ip=c["ip"], vlan=c["vlan"], ssid=c["ssid"], wired=bool(c["wired"]), online=bool(c["online"]), status="healthy" if c["online"] else "untested", state="Connected" if c["online"] else "Not connected now", first=c["first"], last=c["last"], maker=c["maker"], os=c["os"],
                    sent=c["sent"], recv=c["recv"], usage=(c["sent"] or 0) + (c["recv"] or 0) if c["sent"] is not None or c["recv"] is not None else None, at=dev and dev["name"], atid=dev and dev["id"], port=c["port"], device=d and d["id"], device_name=d and d["name"], user=(c["user"] or self.employees().get(d["id"] if d else 0, "")) if self.people else "")

    # --- lists

    def choices(self):
        orgs = [[p["ref"], p["name"]] for p in self.parts("org")]
        nets = [[p["ref"], p["name"]] for p in self.parts("net")]
        by = lambda x: x[1].lower()          # noqa: E731
        return {"orgs": sorted(orgs, key=by), "nets": sorted(nets, key=by), "places": sorted({self.x.place(p["ref"]) for p in self.parts("net")} - {""}, key=str.lower)}

    def fits(self, r, f, *fields):
        if f.get("org") and r.get("orgref") != f["org"] or f.get("net") and r.get("netref") != f["net"] or f.get("place") and r.get("place") != f["place"] or f.get("health") and r.get("status") != f["health"]:
            return False
        q = (f.get("q") or "").lower().split()
        if not q:
            return True
        hay = " ".join(str(r.get(k) or "") if not isinstance(r.get(k), list) else " ".join(map(str, r[k])) for k in fields).lower()
        bare = re.sub(r"[^0-9a-f]", "", str(r.get("mac") or "").lower())
        joined = re.sub(r"[^0-9a-f]", "", "".join(q))
        whole = len(joined) >= 6 and re.match(r"^[0-9a-f:. -]+$", " ".join(q)) and joined in bare          # a hardware address, however it is written
        return bool(whole) or all(w in hay for w in q)

    def devices(self, f, kind=None):
        wanted = [p for p in self.parts("dev") if kind in (None, p["data"]["type"])]
        return [r for r in map(self.device, wanted) if self.fits(r, f, "name", "serial", "model", "mac", "ip", "public", "firmware", "address", "tags", "net")]

    def ports(self, f):
        """Ports of all switches. Rows are made only for the page that is shown; what decides about it is looked at before."""
        devs, out, seats = self.refs("dev"), [], self.seats()
        for p in self.parts("port"):
            dev = devs.get(p["data"]["serial"])
            if not dev:
                continue
            k = look(p)
            d, q = p["data"], p["live"]
            want = f.get("look")
            if want and not (k == want or want == "poe" and q.get("power") or want == "uplink" and q.get("uplink") or want == "trunk" and d.get("type") == "trunk" or want == "errors" and k in ("fault", "warning")):
                continue
            if f.get("vlan") and str(f["vlan"]) not in (str(d.get("vlan")), str(d.get("voice"))):
                continue
            there = seats.get((d["serial"], d["port"]), [])
            r = dict(self.base(dev["data"]["net"]), part=p, name=dev["name"], order=(dev["name"].lower(), port_order(d["port"])), text=" ".join([dev["name"], "port " + d["port"], d.get("label") or "", " ".join(d.get("tags") or []), (q.get("near") or {}).get("name") or ""] + ["%s %s %s" % (c["name"], c["mac"], c["ip"]) for c in there]),
                     status={"fault": "problem", "warning": "attention", "connected": "healthy"}.get(k, "untested"), speed=speed(q.get("speed")), traffic=(q.get("kbps") or [None])[0], watts=q.get("watts"), since=q.get("since"))
            if self.fits(r, f, "text", "net"):
                out.append(r)
        return out

    def client_page(self, f, sort, at, size=virtview.PAGE):
        """The clients. There can be many thousands, so the file does the search."""
        cond, values = ["1"], []
        if f.get("health"):
            cond.append("online = %d" % (f["health"] == "healthy"))
        if f.get("way") in ("wired", "wireless"):
            cond.append("wired = %d" % (f["way"] == "wired"))
        if f.get("vlan"):
            cond.append("vlan = ?")
            values.append(f["vlan"])
        nets = [p["ref"] for p in self.parts("net") if (not f.get("net") or p["ref"] == f["net"]) and (not f.get("org") or p["data"]["org"] == f["org"]) and (not f.get("place") or self.x.place(p["ref"]) == f["place"])]
        cond.append("net IN (%s)" % ",".join("?" * len(nets)))
        values += nets
        if f.get("at"):
            cond.append("serial = ?")
            values.append(self.part(int(f["at"]), "dev")["ref"] if str(f["at"]).isdigit() else "")
        for w in (f.get("q") or "").lower().split()[:6]:
            like = "%" + re.sub(r"([\\%_])", r"\\\1", w) + "%"
            bare = re.sub(r"[^0-9a-f]", "", w)
            named = [m for m, d in self.own().items() if w in d["name"].lower()][:300]
            fields = ["name", "ip", "maker", "os", "ssid", "vlan"] + ["user"] * self.people
            part = " OR ".join("%s LIKE ? ESCAPE '\\'" % k for k in fields)
            values += [like] * len(fields)
            if len(bare) >= 4 and re.match(r"^[0-9a-f:.-]+$", w):
                part += " OR replace(mac, ':', '') LIKE ?"
                values.append("%" + bare + "%")
            if named:
                part += " OR mac IN (%s)" % ",".join("?" * len(named))
                values += named
            cond.append("(%s)" % part)
        key = sort.lstrip("-")
        column = {"name": "name COLLATE NOCASE", "ip": "ip", "vlan": "CAST(vlan AS INTEGER)", "last": "last", "usage": "ifnull(sent, 0) + ifnull(recv, 0)", "maker": "maker COLLATE NOCASE", "status": "online", "ssid": "ssid", "at": "serial, CAST(port AS INTEGER)"}.get(key)
        if not column:
            raise UserError("bad request")
        down = " DESC" if sort.startswith("-") != (key == "status") else ""
        where = " AND ".join(cond)
        total = self.db.one("SELECT count(*) AS n FROM client WHERE " + where, *values)["n"] if self.db and nets else 0
        found = self.db.all("SELECT * FROM client WHERE %s ORDER BY %s%s, mac LIMIT ? OFFSET ?" % (where, column, down), *(values + [size, at * size])) if total else []
        return {"rows": [self.client(c) for c in found], "total": total, "page": at, "pages": -(-total // size)}

    # --- pages

    def networks(self, f):
        out, count = [], {}
        for p in self.parts("dev"):
            c = count.setdefault(p["data"]["net"], {"devices": 0, "offline": 0, "alerting": 0})
            c["devices"] += 1
            c["offline"] += p["live"].get("status") in ("offline", "dormant")
            c["alerting"] += p["live"].get("status") == "alerting"
        clients = {r["net"]: r["n"] for r in self.db.all("SELECT net, count(*) AS n FROM client WHERE online = 1 GROUP BY net")} if self.db else {}
        for p in self.parts("net"):
            c = count.get(p["ref"], {"devices": 0, "offline": 0, "alerting": 0})
            say = self.verdict(p["ref"])
            r = dict(self.base(p["ref"]), **c, id=p["id"], name=p["name"], types=p["data"]["types"], tags=p["data"]["tags"], url=p["data"]["url"], clients=clients.get(p["ref"], 0), status=say["status"], state=say["short"], text=say["text"])
            if self.fits(r, f, "name", "org", "tags"):
                out.append(r)
        return out

    def verdict(self, net):
        """Is it the internet, or something inside? {"status", "short", "text"} of one network, with what it rests on."""
        devs = [p for p in self.parts("dev") if p["data"]["net"] == net]
        state = lambda p: p["live"].get("status")          # noqa: E731
        off, mx = [p for p in devs if state(p) == "offline"], [p for p in devs if p["data"]["type"] == "appliance"]
        ways = [u for p in mx if state(p) in ("online", "alerting") for u in p["live"].get("uplinks") or []]
        bad = [u for u in ways if u["status"] in ("failed", "connecting")]
        if not devs or all(state(p) is None for p in devs):
            return {"status": "untested", "short": "Nothing known yet", "text": ""}
        if self.stale(devs[0]["data"]["org"], "status")[1]:
            return {"status": "untested", "short": "Old values", "text": "Cisco Meraki has not been read for a while, so nobody can say how this network is now."}
        if off and len(off) == len([p for p in devs if state(p) != "dormant"]):
            return {"status": "problem", "short": "Nothing answers", "text": "Cisco Meraki has lost every device of this network at once. That is most likely its internet connection or its power. From outside, nobody can tell whether the network inside still works."}
        if mx and all(state(p) == "offline" for p in mx):
            return {"status": "problem", "short": "The appliance is offline", "text": "Other devices of this network still reach Cisco Meraki, so there is a way to the internet that does not lead through the appliance. Look at the appliance and its power."}
        if off:
            return {"status": "problem", "short": "%d offline" % len(off), "text": "The internet connection works: other devices of this network reach Cisco Meraki. The problem is inside, at %s." % ", ".join(p["name"] for p in off[:3])}
        if bad:
            return {"status": "attention", "short": "An uplink does not work", "text": "%s does not work, and the network is still connected through the other uplink. Ask the provider of this line." % bad[0]["port"].upper()}
        if any(state(p) == "alerting" for p in devs):
            return {"status": "attention", "short": "Alerts", "text": "Everything is connected. Cisco Meraki shows alerts for some devices."}
        return {"status": "healthy", "short": "It works", "text": "All devices are connected, and the uplinks work."}

    def organizations(self, f):
        out = []
        for p in self.parts("org"):
            nets = [n for n in self.parts("net") if n["data"]["org"] == p["ref"]]
            devs = [d for d in self.parts("dev") if d["data"]["org"] == p["ref"]]
            read, old = self.stale(p["ref"], "status")
            off = sum(d["live"].get("status") == "offline" for d in devs)
            r = {"id": p["id"], "name": p["name"], "orgref": p["ref"], "url": p["data"]["url"], "networks": len(nets), "devices": len(devs), "offline": off, "licence": p["data"].get("licence"), "licensing": p["data"].get("licensing", ""), "region": p["data"].get("region", ""), "read": read, "stale": old,
                 "status": "untested" if old else "problem" if off else "healthy", "state": "Old values" if old else "%d offline" % off if off else "All connected"}
            if self.fits(r, {k: v for k, v in f.items() if k not in ("net", "place")}, "name"):
                out.append(r)
        return out

    def uplinks(self, f):
        out, limits = [], self.limits()
        for p in self.parts("dev"):
            if p["data"]["type"] not in ("appliance", "cellularGateway"):
                continue
            gone = p["live"].get("status") not in ("online", "alerting")
            for u in p["live"].get("uplinks") or []:
                works = u["status"] in ("active", "ready")
                poor = works and ((u.get("loss") or 0) >= limits["meraki_loss"] or (u.get("delay") or 0) >= limits["meraki_delay"])
                use = (p["live"].get("use") or {}).get(u["port"]) or [None, None]
                r = dict(self.base(p["data"]["net"]), id=p["id"], name=p["name"], port=u["port"], raw=u["status"], status="untested" if gone or u["status"] == "not connected" else "attention" if poor else "healthy" if works else "problem", state="Not known, the appliance is offline" if gone else {"active": "In use", "ready": "Ready", "failed": "Failed", "connecting": "Connecting", "not connected": "Nothing connected"}.get(u["status"], u["status"]),
                         ip=u["ip"], public=u["public"], gateway=u["gateway"], dns=u["dns"], loss=u.get("loss"), delay=u.get("delay"), to=u.get("to"), measured=u.get("measured"), down=use[0], up=use[1], since=u.get("since"), role=p["live"].get("role") if p["live"].get("ha") else "")
                if self.fits(r, f, "name", "port", "ip", "public", "net"):
                    out.append(r)
        return out

    def pairs(self):
        """The pairs of appliances: [{"net", "members", "active", "spare_ok", "text"}]."""
        out = []
        for n in self.parts("net"):
            members = [self.device(p) for p in self.parts("dev") if p["data"]["type"] == "appliance" and p["data"]["net"] == n["ref"]]
            if len(members) < 2:
                continue
            spare = next((m for m in members if m["role"] == "spare"), None)
            on = next((m for m in members if m["active"]), None)
            ready = [m for m in members if m["raw"] in ("online", "alerting")]
            enabled = any(m["ha"] for m in members)
            status, words = ("attention", "High availability is not turned on") if not enabled else ("problem", "Neither of them is online") if not ready else ("attention", "%s is offline, so there is no spare one now" % next(m["name"] for m in members if m not in ready)) if len(ready) < len(members) else \
                ("attention", "The spare appliance carries the traffic") if on and spare and on["id"] == spare["id"] else ("healthy", "Both are online")
            out.append(dict(self.base(n["ref"]), members=members, on=on and on["name"], status=status, state=words, history=[e for e in self.events(200) if e["kind"] == "failover" and e["net"] == n["ref"]][:20]))
        return out

    def tunnels(self, f):
        out = []
        for p in self.parts("vpn"):
            peers, bad = p["live"].get("peers") or [], [q for q in p["live"].get("peers") or [] if q["state"] == "unreachable"]
            r = dict(self.base(p["data"]["net"]), id=p["id"], name=p["name"], mode={"hub": "Hub", "spoke": "Spoke", "none": "Turned off", "off": "Turned off"}.get(p["data"]["mode"], p["data"]["mode"]), subnets=p["data"]["subnets"], peers=peers, bad=len(bad), status="untested" if not peers else "problem" if len(bad) == len(peers) else "attention" if bad else "healthy",
                     state="No other locations" if not peers else "Nothing is reachable" if len(bad) == len(peers) else "%d of %d not reachable" % (len(bad), len(peers)) if bad else "All %d reachable" % len(peers), hay=" ".join(q["name"] for q in peers))
            if self.fits(r, f, "name", "hay"):
                out.append(r)
        return out

    def vlans(self, f):
        ports, out = {}, []
        devs = self.refs("dev")
        for p in self.parts("port"):
            dev = devs.get(p["data"]["serial"])
            for k in ("vlan", "voice"):
                if dev and p["data"].get(k) and p["data"].get("type") != "trunk":
                    c = ports.setdefault((dev["data"]["net"], str(p["data"][k])), {"vlan": 0, "voice": 0})
                    c[k] += 1
        clients = {(r["net"], r["vlan"]): r["n"] for r in self.db.all("SELECT net, vlan, count(*) AS n FROM client WHERE online = 1 GROUP BY net, vlan")} if self.db else {}
        have = {(p["data"]["net"], str(p["data"]["vlan"])): p for p in self.parts("vlan")}
        for net, vlan in sorted(set(ports) | set(have) | {k for k in clients if k[1] and k[0] in self.refs("net")}, key=lambda k: (k[0], int(k[1]) if k[1].isdigit() else 0)):
            p, c = have.get((net, vlan)), ports.get((net, vlan), {"vlan": 0, "voice": 0})
            r = dict(self.base(net), vlan=int(vlan) if vlan.isdigit() else None, name=p["name"] if p else "VLAN %s" % vlan, subnet=p["data"]["subnet"] if p else "", gateway=p["data"]["ip"] if p else "", dhcp=p["data"]["dhcp"] if p else "", ports=c["vlan"], voice=c["voice"], clients=clients.get((net, vlan), 0), known=bool(p))
            if self.fits(r, dict(f, health=""), "name", "vlan", "subnet", "gateway"):
                out.append(r)
        return out

    def firmware(self, f):
        versions = {}
        for r in self.devices(f):
            v = versions.setdefault((r["type"], r["firmware"] or "Not known"), {"type": r["type"], "firmware": r["firmware"] or "Not known", "devices": 0, "models": set(), "names": []})
            v["devices"] += 1
            v["models"].add(r["model"])
            v["names"].append(r["name"])
        plans = [dict(self.base(p["data"]["net"]), id=p["id"], name=p["name"], state=p["data"]["status"], status={"completed": "healthy", "scheduled": "attention", "started": "running"}.get(p["data"]["status"].lower(), "untested"), time=p["data"]["time"], done=p["data"]["done"], types=p["data"]["types"], to=p["data"]["to"], before=p["data"]["before"], kind=p["data"]["kind"]) for p in self.parts("upgrade")]
        plans = [r for r in plans if self.fits(dict(r, status=""), dict(f, health=""), "name", "to", "types")]
        plans.sort(key=lambda r: (r["state"].lower() == "completed", -(r["time"] or 0)))
        return {"versions": sorted((dict(v, models=sorted(v["models"]), names=sorted(v["names"])[:8]) for v in versions.values()), key=lambda v: (v["type"], v["firmware"])), "plans": plans[:200], "licences": [{"name": p["name"], "licence": p["data"].get("licence"), "url": p["data"]["url"]} for p in self.parts("org")]}

    def events(self, most=50, since=0, part=None):
        """What NetMedic has noticed: devices, uplinks, VPNs, firmware."""
        if not self.db:
            return []
        found = self.db.all("SELECT * FROM event WHERE time > ? %s ORDER BY time DESC, id DESC LIMIT ?" % ("AND part = %d" % part if part else ""), since, most)
        names = {"offline": "Offline", "online": "Online again", "alerting": "Alert", "uplink down": "Uplink failed", "uplink up": "Uplink works again", "uplink change": "Another uplink", "vpn down": "VPN failed", "vpn up": "VPN works again", "failover": "Failover", "firmware": "Firmware"}
        every = {p["id"]: p for k in ("dev", "vpn") for p in self.parts(k)}
        return [{"id": e["id"], "time": e["time"], "kind": e["kind"], "what": names.get(e["kind"], e["kind"]), "name": e["name"], "text": e["text"], "severity": e["severity"], "part": e["part"], "link": "#/meraki/devices/%d" % e["part"] if every.get(e["part"], {}).get("kind") == "dev" else "#/meraki/vpn" if e["part"] in every else None, "net": every.get(e["part"], {"data": {}})["data"].get("net")} for e in found]

    def overview(self, f):
        devs = [r for r in self.devices({k: f.get(k) for k in ("org", "net", "place")}) if not f.get("type") or r["type"] == f["type"]]
        nets = {r["netref"] for r in devs} if f.get("net") or f.get("place") or f.get("org") else set(self.refs("net"))
        count = lambda *raw: sum(r["raw"] in raw for r in devs)          # noqa: E731
        clients = {r["wired"]: r["n"] for r in self.db.all("SELECT wired, count(*) AS n FROM client WHERE online = 1 AND net IN (%s) GROUP BY wired" % ",".join("?" * len(nets)), *nets)} if self.db and nets else {}
        switches = [r for r in devs if r["type"] == "switch"]
        ups, vpns = ([r for r in rows_ if r["netref"] in nets] for rows_ in (self.uplinks({}), self.tunnels({})))
        real = [u for u in ups if u["raw"] != "not connected"]
        plans = [p for p in self.parts("upgrade") if p["data"]["status"].lower() in ("scheduled", "started") and p["data"]["net"] in nets]
        ends = [(p["data"]["licence"]["end"], p["name"]) for p in self.parts("org") if (p["data"].get("licence") or {}).get("end") and (not f.get("org") or p["ref"] == f["org"])]
        aps = [r for r in devs if r["type"] == "wireless"]
        sums = {"devices": len(devs), "online": count("online", "alerting"), "offline": count("offline"), "alerting": count("alerting"), "dormant": count("dormant"), "clients": sum(clients.values()), "wired": clients.get(1, 0), "wireless": clients.get(0, 0), "ports": sum(r["ports"] for r in switches), "used": sum(r["used"] for r in switches), "free": sum(r["free"] for r in switches), "errors": sum(r["errors"] for r in switches),
                "powered": sum(r["powered"] for r in switches), "watts": round(sum(r["watts"] or 0 for r in switches), 1) if any(r["watts"] is not None for r in switches) else None, "wans": len(real), "wans_up": sum(u["raw"] in ("active", "ready") and u["status"] != "untested" for u in real), "vpns": sum(len(v["peers"]) for v in vpns), "vpns_up": sum(len(v["peers"]) - v["bad"] for v in vpns),
                "upgrades": len(plans), "next": min((p["data"]["time"] for p in plans if p["data"]["time"]), default=None), "licence": min(ends) if ends else None}
        states = sorted((r for r in devs if r["status"] in ("problem", "attention")), key=lambda r: (r["status"] != "problem", r["name"].lower()))
        return {"sums": sums, "nets": [r for r in self.networks({k: f.get(k) for k in ("org", "net", "place")}) if r["netref"] in nets], "bad": states[:12], "bad_total": len(states), "uplinks": real[:12], "events": [e for e in self.events(60) if not e["net"] or e["net"] in nets][:10], "alerts": self.alerts(nets)[:10], "warnings": self.warnings(), "pairs": [p for p in self.pairs() if p["netref"] in nets],
                "busiest": sorted((r for r in aps if r["clients"] and r["raw"] != "offline"), key=lambda r: -r["clients"])[:6], "types": sorted({r["type"] for r in map(lambda p: {"type": p["data"]["type"]}, self.parts("dev"))}), "choices": self.choices()}

    def alerts(self, nets=None):
        """What Cisco Meraki itself finds wrong."""
        devs = self.refs("dev")
        out = []
        for p in self.parts("alert"):
            d = p["data"]
            if nets is None or d["net"] in nets:
                about = [(devs[s], port) for s, port in zip(d["serials"], d["ports"] + [""] * len(d["serials"])) if s in devs]
                out.append(dict(self.base(d["net"]), id=p["id"], name=p["name"], text=d["text"], severity={"critical": "problem", "warning": "attention"}.get(d["severity"], "information"), start=d["start"], devices=[{"id": x["id"], "name": x["name"], "port": port} for x, port in about]))
        return sorted(out, key=lambda a: (a["severity"] != "problem", -(a["start"] or 0)))

    def warnings(self):
        store = self.app.monitor.store
        return [{"title": w["title"], "text": w["text"], "severity": w["severity"], "link": w["link"], "first": w["first"]} for w in (store.all("SELECT * FROM warning WHERE ended IS NULL AND key LIKE 'meraki:%' ORDER BY first DESC") if store else [])]

    # --- one device

    def one(self, key):
        p = self.part(key, "dev")
        d, q, r = p["data"], p["live"], self.device(p)
        ports = self.db.ports_of(p["ref"])
        r.update(ways=d.get("ways") or [], events=self.events(20, part=p["id"]), alerts=[a for a in self.alerts() if any(x["id"] == p["id"] for x in a["devices"])], metrics=[m for m in METRICS.get(d["type"], []) if self.db.one("SELECT 1 AS x FROM series WHERE part = ? AND metric = ?", p["id"], m[0])], online=self.db.one("SELECT count(*) AS n FROM client WHERE serial = ? AND online = 1", p["ref"])["n"], linked=self.joined(p),
                 upgrade=next((u for u in self.firmware({"net": d["net"]})["plans"] if u["state"].lower() in ("scheduled", "started") and d["type"] in u["types"].lower()), None))
        if ports:
            rows_, stack = [self.port(x) for x in ports], next((s for s in self.parts("stack") if p["ref"] in s["data"]["members"]), None)
            r.update(face=face(d["model"], rows_), rows=rows_, read_ports=self.stale(d["org"], "portstatus"), stacked=stack and {"name": stack["name"], "members": [{"id": x["id"], "name": x["name"], "serial": s, "role": stack["data"]["roles"].get(s, ""), "status": merakiwatch.WORDS.get(x["live"].get("status"), ("untested", ""))[0]} for s in stack["data"]["members"] for x in [self.refs("dev").get(s)] if x]})
        if d["type"] == "wireless":
            step = merakiwatch.failed(q)
            r.update(cable=q.get("cable") or [], feed=q.get("feed", ""), fed=q.get("fed", ""), tries=q.get("tries"), worst=merakiwatch.worst_step(q) if step else "", uplink=self.above(p))
        if d["type"] == "appliance":
            r.update(pair=next((x for x in self.pairs() if x["netref"] == d["net"]), None), vpn=next((v for v in self.tunnels({}) if v["netref"] == d["net"]), None), verdict=self.verdict(d["net"]))
        return r

    def above(self, p):
        """The port that an access point is connected with."""
        devs = self.refs("dev")
        w = self.db.one("SELECT b, bport FROM wire WHERE a = ? ORDER BY seen DESC LIMIT 1", p["ref"])
        d = w and devs.get(w["b"])
        port = d and self.refs("port").get("%s/%s" % (w["b"], w["bport"]))
        return {"id": d["id"], "name": d["name"], "port": w["bport"], "speed": port["live"].get("speed") if port else "", "watts": port["live"].get("watts") if port else None} if d else None

    def joined(self, p):
        """The device of NetMedic that this is."""
        d, store = self.linked().get(p["id"]), self.app.monitor.store
        x = store.one("SELECT id, name, address, ip, location, department FROM device WHERE id = ?", d) if d and store else None
        how = self.links.db.one("SELECT how FROM link WHERE service = 'meraki' AND ref = ?", p["ref"]) if x else None
        return x and {"id": x["id"], "name": x["name"], "address": x["address"] or x["ip"] or "", "location": x["location"], "department": x["department"], "why": unify.HOW.get(how["how"], "") if how else ""}

    def one_port(self, key, port, days=30):
        """Everything about one port that is known here. Traffic and packets are asked for separately."""
        dev = self.part(key, "dev")
        p = self.refs("port").get("%s/%s" % (dev["ref"], port))
        if not p:
            raise UserError("that port does not exist any more")
        r, log = self.port(p), self.x.log.of_port(dev["ref"], port, self.now, days)
        there = self.seats().get((dev["ref"], port), [])
        wired = bool(self.db.one("SELECT 1 AS x FROM wire WHERE a = ? AND aport = ?", dev["ref"], port))
        full = {c["mac"]: c for c in self.db.all("SELECT * FROM client WHERE serial = ? AND port = ?", dev["ref"], port)}
        r["clients"] = []
        for c in there:
            basis, why, between = merakiwatch.relation(c, [o for o in there if o["mac"] != c["mac"]], p, wired)
            r["clients"].append(dict(self.client(full[c["mac"]]), basis=basis, why=why, behind=next((self.who(o)["name"] for o in there if o["mac"] == between), None)))
        far = self.db.one("SELECT * FROM wire WHERE a = ? AND aport = ? ORDER BY seen DESC LIMIT 1", dev["ref"], port)
        other = far and self.refs("dev").get(far["b"])
        r.update(leads=other and {"id": other["id"], "name": other["name"], "port": far["bport"], "how": far["how"], "seen": far["seen"]}, near=p["live"].get("near"), stp=p["live"].get("stp") or [], policy=p["data"].get("policy"), negotiation=p["data"].get("link"), guard=p["data"].get("guard"), read=self.stale(dev["data"]["org"], "portstatus"), history=self.told(log["events"]), seats=[self.seat(s) for s in log["seats"]])
        return r

    def told(self, events):
        """Events at ports in words."""
        devs, out = self.refs("dev"), []
        place = lambda t: "%s, port %s" % (devs.get(t.partition("/")[0], {"name": t.partition("/")[0]})["name"], t.partition("/")[2]) if "/" in t else t          # noqa: E731
        for e in events:
            d = devs.get(e["serial"])
            mine = self.own().get(e["mac"]) if e["mac"] else None
            a, b = (place(e["before"]), place(e["after"])) if e["kind"] == "moved" else (e["before"], e["after"])
            out.append({"time": e["time"], "kind": e["kind"], "what": WORDS.get(e["kind"], e["kind"]), "switch": d and d["name"], "switchid": d and d["id"], "port": e["port"], "mac": e["mac"], "name": mine["name"] if mine else e["name"], "device": mine and mine["id"], "before": a, "after": b})
        return out

    def seat(self, s):
        d, mine = self.refs("dev").get(s["serial"]), self.own().get(s["mac"])
        return {"mac": s["mac"], "name": mine["name"] if mine else s["name"] or s["mac"], "device": mine and mine["id"], "user": self.employees().get(mine["id"], "") if mine else "", "ip": s["ip"], "vlan": s["vlan"], "ssid": s["ssid"], "wired": bool(s["wired"]), "at": d["name"] if d else s["serial"], "atid": d and d["id"], "port": s["port"], "start": s["start"], "end": s["end"], "last": s["last"], "now": s["end"] is None}

    def port_log(self, f, kind, days, at):
        """The history of all ports, searched by hardware address, address, name of the device, person or switch."""
        q, db = (f.get("q") or "").strip(), self.db
        if not db:
            return {"seats": [], "events": [], "kinds": [], "total": 0, "page": 0, "pages": 0}
        kinds = [[k, w] for k, w in WORDS.items()]
        if kind and kind not in WORDS:
            raise UserError("unknown kind")
        macs, ips = self.meant(q)
        devs = [p["ref"] for p in self.parts("dev") if (not f.get("net") or p["data"]["net"] == f["net"]) and (not f.get("org") or p["data"]["org"] == f["org"]) and (not f.get("place") or self.x.place(p["data"]["net"]) == f["place"])]
        limited = any(f.get(k) for k in ("net", "org", "place"))
        cond, values = ["time >= ?"], [self.now - days * DAY]
        if kind:
            cond.append("kind = ?")
            values.append(kind)
        if limited:
            cond.append("serial IN (%s)" % ",".join("?" * len(devs)))
            values += devs
        if q:
            like = "%" + re.sub(r"([\\%_])", r"\\\1", q) + "%"
            named = [p["ref"] for p in self.parts("dev") if q.lower() in p["name"].lower()]
            part = ["name LIKE ? ESCAPE '\\'", "before = ?", "after = ?"]
            values += [like, q, q]
            for column, wanted in (("mac", macs), ("serial", named)):
                if wanted:
                    part.append("%s IN (%s)" % (column, ",".join("?" * len(wanted))))
                    values += wanted
            cond.append("(%s)" % " OR ".join(part))
        where, size = " AND ".join(cond), virtview.PAGE
        total = db.one("SELECT count(*) AS n FROM happen WHERE " + where, *values)["n"]
        events = db.all("SELECT * FROM happen WHERE %s ORDER BY time DESC, id DESC LIMIT ? OFFSET ?" % where, *(values + [size, at * size]))
        seats = [self.seat(s) for s in self.x.log.places(macs, ips, q, 200) if not limited or s["serial"] in devs] if q else []
        return {"events": self.told(events), "seats": seats[:100], "kinds": kinds, "total": total, "page": at, "pages": -(-total // size), "days": self.x.set["port_days"], "begun": db.one("SELECT min(start) AS t FROM seat")["t"]}

    def meant(self, q):
        """(hardware addresses, addresses) of the devices that somebody means with a name, a person, an extension or an address."""
        bare, words = re.sub(r"[\s:.-]", "", q.lower()), q.lower()
        if not q:
            return [], []
        if re.match(r"^[0-9a-f]{12}$", bare):
            return [":".join(bare[i:i + 2] for i in range(0, 12, 2))], []
        users = self.employees()
        macs = [m for m, d in self.own().items() if words in d["name"].lower() or words in str(users.get(d["id"], "")).lower()]
        if self.people:
            like = "%" + re.sub(r"([\\%_])", r"\\\1", q) + "%"
            macs += [r["mac"] for r in self.db.all("SELECT DISTINCT mac FROM client WHERE user LIKE ? ESCAPE '\\' LIMIT 300", like)]
        return list(dict.fromkeys(macs))[:400], [q] if re.match(r"^[0-9a-fA-F:.]+$", q) and unify.plain_ip(q) else []

    def curve(self, key, metric, span):
        p = self.part(key, "dev")
        m = next((m for m in METRICS.get(p["data"]["type"], []) if m[0] == metric), None)
        if not m or span not in RANGES:
            raise UserError("unknown curve")
        step = HOUR if RANGES[span] <= 14 * DAY else DAY
        points = self.db.curve(p["id"], metric, self.now - RANGES[span], self.now + 1)
        return {"name": p["name"], "label": m[1], "unit": m[2], "step": step, "points": [{"t": t, "v": round(v, 2), "top": round(top, 2)} for t, v, top in points]}

    # --- what is only known by Meraki itself

    def port_use(self, key, port, span):
        """Traffic and power of one port over time."""
        dev, spans = self.part(key, "dev"), {"24h": (DAY, 1200), "7d": (7 * DAY, 14400), "30d": (30 * DAY, 86400)}
        if span not in spans:
            raise UserError("unknown range")
        time_, step = spans[span]
        got = self.x.live("/organizations/%s/switch/ports/usage/history/byDevice/byInterval" % dev["data"]["org"], {"serials[]": dev["ref"], "timespan": time_, "interval": step, "perPage": 50}, 240, rows=True)
        points = []
        for p in rows(got[0].get("ports")) if got else ():
            if ref_of(p.get("portId")) == port:
                for i in rows(p.get("intervals")):
                    t, end, use = moment(i.get("startTs")), moment(i.get("endTs")), record(record(i.get("bandwidth")).get("usage"))
                    wh = number(record(record(i.get("energy")).get("usage")).get("total"))
                    if t:
                        points.append({"t": t, "total": number(use.get("total")), "up": number(use.get("upstream")), "down": number(use.get("downstream")), "watts": round(wh * 3600 / (end - t), 2) if wh is not None and end and end > t else None})
        return {"points": sorted(points, key=lambda p: p["t"]), "step": step}

    def packets(self, key, port):
        """The counters of one port over the last day."""
        dev = self.part(key, "dev")
        got = self.x.live("/devices/%s/switch/ports/statuses/packets" % dev["ref"], {"timespan": DAY}, 120)
        for p in rows(got):
            if ref_of(p.get("portId")) == port:
                return {"rows": [{"name": text(x.get("desc"), 60), "total": number(x.get("total")), "sent": number(x.get("sent")), "recv": number(x.get("recv")), "bad": bool(re.search(r"error|fragment|collision|drop|discard", str(x.get("desc")), re.I)) and bool(number(x.get("total")))} for x in rows(p.get("packets"))]}
        return {"rows": []}

    def direct(self, key):
        """The page of this device in the dashboard, as Meraki itself says it."""
        from .merakiread import link
        p = self.part(key, "dev")
        try:
            url = link(record(self.x.live("/devices/%s" % p["ref"], keep=6 * HOUR)).get("url"))
        except UserError:
            url = ""
        return {"url": url or self.net(p["data"]["net"])["data"]["url"], "exact": bool(url)}

    def signals(self, key):
        """How well an access point hears its clients. One question for each client, so only the 20 that use most, and only when somebody asks."""
        p, out, limit = self.part(key, "dev"), [], self.limits()["meraki_snr"]
        found = self.db.all("SELECT * FROM client WHERE serial = ? AND online = 1 AND wired = 0 ORDER BY ifnull(sent, 0) + ifnull(recv, 0) DESC LIMIT 20", p["ref"])
        for c in found:
            s = self.signal(c)
            out.append(dict(self.client(c), snr=s["snr"], rssi=s["rssi"], weak=s["snr"] is not None and s["snr"] < limit))
        return {"rows": sorted(out, key=lambda r: (r["snr"] is None, r["snr"] or 0)), "limit": limit, "total": p["live"].get("clients")}

    def signal(self, c, span=2 * HOUR, step=300):
        got = [s for s in rows(self.x.live("/networks/%s/wireless/signalQualityHistory" % c["net"], {"clientId": c["ref"], "timespan": span, "resolution": step}, 240)) if number(s.get("snr")) is not None]
        last = got[-1] if got else {}
        return {"snr": number(last.get("snr")), "rssi": number(last.get("rssi")), "points": [{"t": moment(s.get("startTs")), "snr": number(s.get("snr")), "rssi": number(s.get("rssi"))} for s in got if moment(s.get("startTs"))]}

    def one_client(self, net, mac):
        c = self.db.one("SELECT * FROM client WHERE net = ? AND mac = ?", net, mac) if self.db else None
        if not c or net not in self.refs("net"):
            raise UserError("Meraki does not know this client any more")
        r = self.client(c)
        r["seats"] = [self.seat(s) for s in self.x.log.places([mac], limit=60)]
        r["changes"] = self.told(self.db.all("SELECT * FROM happen WHERE mac = ? ORDER BY time DESC LIMIT 60", mac))
        return r

    def wireless(self, net, mac):
        """Signal, roaming and failed tries of a wireless client."""
        c = self.db.one("SELECT * FROM client WHERE net = ? AND mac = ?", net, mac) if self.db else None
        if not c or c["wired"] or net not in self.refs("net"):
            raise UserError("Meraki does not know this wireless client any more")
        devs, names = self.refs("dev"), {"assoc": "Connected", "disassoc": "Disconnected", "auth": "Signed in", "deauth": "Signed out", "dns": "Name lookup", "dhcp": "Address (DHCP)", "roam": "Moved to another access point", "connection": "Connection", "sticky": "Stays at a far access point"}
        events = [{"time": moment(e.get("occurredAt")), "what": names.get(e.get("type"), text(e.get("type"), 40)), "kind": text(e.get("type"), 20), "severity": {"bad": "problem", "warn": "attention"}.get(e.get("severity"), "healthy"), "band": text(e.get("band"), 5), "channel": number(e.get("channel")), "snr": number(e.get("rssi")), "ap": devs[e["deviceSerial"]]["name"] if e.get("deviceSerial") in devs else text(e.get("deviceSerial"), 40)}
                  for e in rows(self.x.live("/networks/%s/wireless/clients/%s/connectivityEvents" % (net, c["ref"]), {"timespan": DAY, "perPage": 200, "sortOrder": "descending"}, 120))]
        return dict(self.signal(c, DAY, 3600), events=[e for e in events if e["time"]], limit=self.limits()["meraki_snr"])

    def failures(self, net):
        """Tries to connect that failed in one network in the last day, the devices with most of them first."""
        if net not in self.refs("net"):
            raise UserError("choose a network")
        devs, by, steps = self.refs("dev"), {}, {"assoc": "Connecting", "auth": "Signing in", "dhcp": "Address (DHCP)", "dns": "Name lookup"}
        got = rows(self.x.live("/networks/%s/wireless/failedConnections" % net, {"timespan": DAY}, 240))
        for e in got:
            mac = unify.clean_mac(str(e.get("clientMac") or "")) or ""
            r = by.setdefault((mac, ref_of(e.get("serial")), str(e.get("failureStep"))), {"n": 0, "last": 0, "type": text(e.get("type"), 80)})
            r["n"] += 1
            r["last"] = max(r["last"], moment(e.get("ts")) or 0)
        names = {c["mac"]: c["name"] for c in self.db.all("SELECT mac, name FROM client WHERE net = ?", net)}
        out = [{"mac": m, "name": self.own()[m]["name"] if m in self.own() else names.get(m) or m, "device": self.own()[m]["id"] if m in self.own() else None, "ap": devs[s]["name"] if s in devs else s, "apid": devs[s]["id"] if s in devs else None, "step": steps.get(step, step), "text": r["type"], "n": r["n"], "last": r["last"]} for (m, s, step), r in by.items()]
        return {"rows": sorted(out, key=lambda r: -r["n"])[:100], "total": len(got)}

    def net_events(self, net, kind, words):
        """The event log of one network. Meraki keeps it; NetMedic does not copy it."""
        n = self.refs("net").get(net)
        if not n:
            raise UserError("choose a network")
        kinds = [t for t in n["data"]["types"] if t in ("appliance", "switch", "wireless", "camera", "cellularGateway")]
        if kind and kind not in kinds or not kinds:
            raise UserError("this network has no such devices")
        query = {"productType": kind or kinds[0], "perPage": 200}
        got = record(self.x.live("/networks/%s/events" % net, query, 60))
        devs, out = {p["ref"]: p for p in self.parts("dev")}, []
        for e in rows(got.get("events")):
            d, more = devs.get(ref_of(e.get("deviceSerial"))), record(e.get("eventData"))
            mac = unify.clean_mac(str(e.get("clientMac") or "")) or ""
            r = {"time": moment(e.get("occurredAt")), "type": text(e.get("type"), 80), "text": text(e.get("description"), 200), "category": text(e.get("category"), 60), "at": d["name"] if d else text(e.get("deviceName"), 80), "atid": d and d["id"], "client": self.own()[mac]["name"] if mac in self.own() else text(e.get("clientDescription"), 80) or mac, "device": self.own()[mac]["id"] if mac in self.own() else None,
                 "more": ["%s: %s" % (text(k, 40).replace("_", " "), text(v, 80)) for k, v in list(more.items())[:8] if v not in (None, "") and (self.people or not re.search(r"identity|user", str(k), re.I))]}
            if all(w in " ".join([r["text"], r["type"], r["category"], r["at"], r["client"], mac] + r["more"]).lower() for w in (words or "").lower().split()):
                out.append(r)
        return {"rows": out, "kinds": kinds, "kind": query["productType"], "message": text(got.get("message"), 200)}

    # --- devices to check

    def review(self):
        """Which devices of Meraki are not joined with a device of NetMedic yet, and what may fit."""
        out = [r for r in unify.plan(self.links, "meraki", merakiwatch.things(self.x))["rows"] if r["do"] != "known"] if self.db and self.links.monitor.store else []
        rank, parts = {"ask": 0, "join": 1, "new": 2}, self.refs("dev")
        return {"rows": sorted((dict(r, id=parts[r["ref"]]["id"]) for r in out if r["ref"] in parts), key=lambda r: (rank[r["do"]], r["name"].lower())), "joined": len(self.linked()), "total": len(parts), "sources": inventory.SOURCES["meraki"]}


def look(p):
    """What the picture shows for a port."""
    d, q = p["data"], p["live"]
    if not q.get("status"):
        return "unknown"
    if q["status"] == "disabled" or d.get("enabled") is False or q.get("on") is False:
        return "off"
    if [e for e in q.get("errors") or [] if e not in PLAIN]:
        return "fault"
    if q["status"] == "connected":
        return "warning" if q.get("warnings") else "connected"
    return "empty" if q["status"] == "disconnected" else "unknown"


def face(model, ports):
    """The ports as they are on the device: [{"name", "rows": [[numbers of parts]]}]. Two rows with 1 above 2, as Meraki builds them; small ones have a single row.
    How many of them are sockets for cables follows from the name of the model; the rest are for modules."""
    plain, other = [p for p in ports if str(p["port"]).isdigit()], [p for p in ports if not str(p["port"]).isdigit()]
    m = re.search(r"-(\d{1,2})", model or "")
    n = int(m.group(1)) if m else len(plain)
    copper = plain if not m or n >= len(plain) else plain[:n]
    fiber = plain[len(copper):]
    blocks = []

    def add(name, part, single):
        if part:
            ids = [p["id"] for p in part]
            blocks.append({"name": name, "rows": [ids] if single else [ids[0::2], ids[1::2]]})
    if len(copper) <= 10:
        add("Uplink ports" if FIBER.match(model or "") else "Ports", copper, True)
    else:
        for i in range(0, len(copper), 12):
            part = copper[i:i + 12]
            add("SFP+ ports" if FIBER.match(model or "") else "Ports %s to %s" % (part[0]["port"], part[-1]["port"]), part, False)
    add("SFP and uplink ports", fiber, len(fiber) <= 4)
    slots = {}
    for p in other:                                        # such as 1_C9300-NM-8X_1: the module of a Catalyst switch
        slots.setdefault("_".join(str(p["port"]).split("_")[:-1]) or "More ports", []).append(p)
    for name, part in slots.items():
        add("Module %s" % name.partition("_")[2] if "_" in name else name, part, len(part) <= 4)
    return blocks


def devices_csv(rows_):
    return virtview.table(["Name", "Type", "Model", "Serial number", "Hardware address", "Address", "Public address", "Firmware", "Network", "Organization", "Location", "Status"], [[r["name"], r["type"], r["model"], r["serial"], r["mac"], r["ip"], r["public"], r["firmware"], r["net"], r["org"], r["place"], r["state"]] for r in rows_])


def clients_csv(rows_, people):
    return virtview.table(["Name", "Hardware address", "Address", "VLAN", "Wireless network", "Connected to", "Port", "Network", "Manufacturer", "Last seen", "Status"] + ["User"] * people, [[r["name"], r["mac"], r["ip"], r["vlan"], r["ssid"], r["at"], r["port"], r["net"], r["maker"], virtview.stamp(r["last"]), r["state"]] + [r["user"]] * people for r in rows_])


def ports_csv(rows_):
    return virtview.table(["Switch", "Port", "Name", "Status", "Type", "VLAN", "Voice VLAN", "Allowed VLANs", "Speed", "Duplex", "Power (W, average)", "Errors", "Connected devices", "Neighbor", "Network"],
                          [[r["switch"], r["port"], r["name"], r["state"], r["type"], r["vlan"], r["voice"], r["allowed"], r["speed"], r["duplex"], r["watts"], "; ".join(r["errors"] + r["warnings"]), "; ".join("%s (%s)" % (c["name"], c["mac"]) for c in r["clients"]), (r["near"] or {}).get("name"), r["net"]] for r in rows_])
