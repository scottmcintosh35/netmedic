"""The history of the switch ports: what is different between two readings, and where a device was connected before.

Meraki tells how things are. When something changed between two readings, the time of the second one is written down, so it is
exact to a few minutes. The first reading of a switch or a network is the beginning and no change.
"""
from .merakistore import DAY

WORDS = {"link": "Link", "speed": "Speed", "power": "Power over Ethernet", "enabled": "Port turned on or off", "vlan": "VLAN", "voice": "Voice VLAN", "type": "Port type", "allowed": "Allowed VLANs", "label": "Port name", "poe": "Setting of Power over Ethernet",
         "errors": "Errors", "uplink": "Uplink", "moved": "Moved to another port", "address": "IP address", "client_vlan": "VLAN of the device"}
KEPT = {"enabled": "enabled", "vlan": "vlan", "voice": "voice", "type": "type", "allowed": "allowed", "label": "label", "poe": "poe"}          # settings whose change is written down
MOST = 20000                                               # rows of one search
YES = {True: "on", False: "off", None: ""}


def said(v):
    return YES[v] if v is None or isinstance(v, bool) else str(v)


class Log:
    def __init__(self, db):
        """db: a function that returns the store."""
        self._db = db

    @property
    def db(self):
        return self._db()

    def put(self, events):
        """events: [(time, kind, serial, port, mac, name, before, after)]"""
        if events:
            self.db.write(*[("INSERT INTO happen (time, kind, serial, port, mac, name, before, after) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", e[:5] + tuple(str(x)[:200] for x in e[5:])) for e in events])

    def settings(self, have, out, now):
        """have: {ref: part}, out: {ref: (name, data, live)}"""
        events = []
        for ref, (_, data, _) in out.items():
            old = have.get(ref, {}).get("data") or {}
            for kind, key in KEPT.items():
                if key in old and old[key] != data[key]:
                    events.append((now, kind, data["serial"], data["port"], "", "", said(old[key]), said(data[key])))
        self.put(events)

    def status(self, have, out, now):
        events = []
        for ref, (_, data, live) in out.items():
            old = have.get(ref, {}).get("live") or {}
            if not old.get("status"):
                continue
            add = lambda kind, a, b: events.append((now, kind, data["serial"], data["port"], "", "", said(a), said(b)))          # noqa: B023, E731
            if old["status"] != live["status"]:
                add("link", old["status"], live["status"])
                if live["status"] == "connected" and old.get("ran") and live["speed"] and old["ran"] != live["speed"]:
                    add("speed", old["ran"], live["speed"])          # it came back with another speed
            elif live["status"] == "connected":
                if old.get("speed") != live["speed"] or old.get("duplex") != live["duplex"]:
                    add("speed", "%s %s" % (old.get("speed") or "?", old.get("duplex") or ""), "%s %s" % (live["speed"] or "?", live["duplex"]))
                if old.get("power") is not None and live["power"] is not None and old["power"] != live["power"]:
                    add("power", old["power"], live["power"])
            if old.get("uplink") is not None and old["uplink"] != live["uplink"]:
                add("uplink", old["uplink"], live["uplink"])
            was, now_ = set(old.get("errors") or []) - {"Port disconnected", "Port disabled"}, set(live["errors"]) - {"Port disconnected", "Port disabled"}          # these say the same as the state
            if was != now_:
                add("errors", ", ".join(sorted(was)), ", ".join(sorted(now_)))
        self.put(events)

    def clients(self, net, got, now, first=False):
        """Compare the clients of one network with those of the last reading. A device that is connected somewhere has one open seat."""
        db = self.db
        have = {c["mac"]: c for c in db.all("SELECT * FROM client WHERE net = ?", net)}
        seats = {}
        for r in db.all("SELECT * FROM seat WHERE net = ? AND end IS NULL ORDER BY id", net):
            seats[r["mac"]] = r
        steps, events, seen, going = [], [], set(), []
        for c in {c["mac"]: c for c in got}.values():
            mac, old, seat = c["mac"], have.get(c["mac"]), seats.get(c["mac"])
            seen.add(mac)
            steps.append(("INSERT OR REPLACE INTO client (net, mac, ref, name, user, ip, vlan, ssid, wired, serial, port, online, first, last, maker, os, sent, recv) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                          (net, mac, c["ref"], c["name"], c["user"], c["ip"] or (old or {}).get("ip", ""), c["vlan"], c["ssid"], c["wired"], c["serial"], c["port"], c["online"], c["first"], c["last"], c["maker"], c["os"], c["sent"], c["recv"])))
            last = min(now, c["last"] or now)
            if not c["online"]:
                if seat:
                    steps.append(("UPDATE seat SET last = ?, end = ? WHERE id = ?", (max(last, seat["start"]), max(last, seat["start"]), seat["id"])))
                continue
            if not c["serial"]:
                continue                                   # Meraki does not know where it is
            there = (c["serial"], c["port"])
            if seat and (seat["serial"], seat["port"]) == there:
                going.append(seat["id"])
                if c["ip"] and c["ip"] != seat["ip"] or c["vlan"] != seat["vlan"] or c["name"] != seat["name"]:
                    steps.append(("UPDATE seat SET ip = ?, vlan = ?, name = ?, ssid = ? WHERE id = ?", (c["ip"] or seat["ip"], c["vlan"], c["name"], c["ssid"], seat["id"])))
                    if c["wired"] and c["vlan"] and seat["vlan"] and c["vlan"] != seat["vlan"]:
                        events.append((now, "client_vlan", there[0], there[1], mac, c["name"], seat["vlan"], c["vlan"]))
            else:
                if seat:
                    steps.append(("UPDATE seat SET end = max(last, start) WHERE id = ?", (seat["id"],)))
                steps.append(("INSERT INTO seat (net, mac, serial, port, wired, ip, name, vlan, ssid, start, last) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (net, mac, c["serial"], c["port"], c["wired"], c["ip"], c["name"], c["vlan"], c["ssid"], (c["first"] or now) if first else now, now)))
                if old and old["serial"] and c["wired"] and old["wired"] and (old["serial"], old["port"]) != there:
                    events.append((now, "moved", there[0], there[1], mac, c["name"], "%s/%s" % (old["serial"], old["port"]), "%s/%s" % there))
            if old and old["ip"] and c["ip"] and old["ip"] != c["ip"]:
                events.append((now, "address", c["serial"], c["port"], mac, c["name"], old["ip"], c["ip"]))
        steps += [("UPDATE seat SET last = ? WHERE id IN (%s)" % ",".join(map(str, going[i:i + 500])), (now,)) for i in range(0, len(going), 500)]
        for mac, seat in seats.items():                    # not in the list of the last hours any more
            if mac not in seen:
                steps.append(("UPDATE seat SET end = last WHERE id = ?", (seat["id"],)))
        steps += [("UPDATE client SET online = 0 WHERE net = ? AND mac = ?", (net, mac)) for mac, c in have.items() if mac not in seen and c["online"]]
        if steps:
            db.write(*steps)
        self.put(events if not first else [])

    # --- questions

    def of_port(self, serial, port, now, days=30, limit=200):
        """What happened at a port, and who was there."""
        db, since = self.db, now - days * DAY
        return {"events": db.all("SELECT * FROM happen WHERE serial = ? AND port = ? AND time >= ? ORDER BY time DESC, id DESC LIMIT ?", serial, port, since, limit),
                "seats": db.all("SELECT * FROM seat WHERE serial = ? AND port = ? AND last >= ? ORDER BY end IS NOT NULL, start DESC LIMIT ?", serial, port, since, limit)}

    def places(self, macs=(), ips=(), words="", limit=300):
        """Where devices were, the newest first. macs, ips: exactly these; words: part of the name that Meraki shows."""
        cond, values = [], []
        for column, wanted in (("mac", macs), ("ip", ips)):
            wanted = list(wanted)[:500]
            if wanted:
                cond.append("%s IN (%s)" % (column, ",".join("?" * len(wanted))))
                values += wanted
        if words:
            cond.append("name LIKE ? ESCAPE '\\'")
            values.append("%" + words.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        return self.db.all("SELECT * FROM seat WHERE %s ORDER BY end IS NOT NULL, last DESC LIMIT ?" % " OR ".join(cond), *values, min(limit, MOST)) if cond else []
