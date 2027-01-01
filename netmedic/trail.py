"""The history of changes: what was different from one moment to the next, where that is known from, and who did it if somebody did it here.

Two kinds of entries are never mixed. "observed": NetMedic saw another value than before. Who has changed it, and when exactly, is
not known, and the entry says nothing about that. "administrative": somebody who was signed in has changed it in NetMedic.

What was read last is kept (trail_state). A source that is read for the first time gives no entries: there is nothing to compare
it with. A record that is missing counts as removed only after several complete readings without it, so an interruption of
another system never looks as if devices had been taken away.
"""
import csv
import io
import json
import re
import time

from . import addresslog, journal, merakiwatch, notices, profiles, settings, unify, workflows
from .core import UserError
from .ports import speed_text
from .reports import when
from .settings import CHANGES

LABELS = dict(CHANGES)
BASIS = [("observed", "Observed"), ("administrative", "Done in NetMedic")]
SEVERITIES = [("problem", "Problem"), ("attention", "Attention"), ("information", "Information")]
SOURCES = {"list": "List of devices", "scan": "Look at the network", "snmp": "SNMP", "netbox": "NetBox", "glpi": "GLPI", "zabbix": "Zabbix", "proxmox": "Proxmox VE", "meraki": "Cisco Meraki", "test": "Tests of the monitoring", "person": "NetMedic", "netmedic": "NetMedic"}
MOST, PAGE = 500000, 50
# field of a record of another system: (kind of the change, how it is called)
FIELDS = {
    "netbox": {"name": ("name", "Name"), "address": ("address", "Main address"), "maker": ("model", "Manufacturer"), "model": ("model", "Model"), "serial": ("model", "Serial number"), "site": ("place", "Site"), "room": ("place", "Room"), "rack": ("place", "Rack"), "position": ("place", "Position in the rack"),
               "department": ("place", "Tenant"), "status": ("inventory", "Status"), "role": ("inventory", "Role"), "platform": ("inventory", "Platform"), "asset": ("inventory", "Asset tag"), "host": ("vm", "Host"), "cluster": ("vm", "Cluster"), "cpus": ("inventory", "Processors"), "memory": ("inventory", "Memory")},
    "glpi": {"name": ("name", "Name"), "maker": ("model", "Manufacturer"), "model": ("model", "Model"), "serial": ("model", "Serial number"), "location": ("place", "Location"), "department": ("place", "Department"), "entity": ("place", "Entity"), "status": ("inventory", "Status"), "type": ("inventory", "Type"), "asset": ("inventory", "Asset number"),
             "os": ("inventory", "Operating system"), "os_version": ("firmware", "Version of the operating system"), "memory": ("inventory", "Memory"), "ips": ("address", "Addresses"), "macs": ("address", "Hardware addresses")},
    "zabbix": {"name": ("name", "Name"), "address": ("address", "Address"), "maker": ("model", "Manufacturer"), "model": ("model", "Model"), "serial": ("model", "Serial number"), "location": ("place", "Location"), "off": ("monitoring", "Monitored by Zabbix"), "templates": ("monitoring", "Templates")},
}
OWN = {"name": ("name", "Name"), "address": ("address", "Address"), "mac": ("address", "Hardware address"), "location": ("place", "Location"), "department": ("place", "Department"), "category": ("inventory", "Kind"), "important": ("monitoring", "Watched all the time"), "tell": ("monitoring", "Messages about it"), "schedule": ("monitoring", "Expected hours")}
SILENT = {"escalate_to", "escalate_again_to", "speed_url"}               # settings whose value is not written down
STORED = re.compile(r"\b(backup|back-up|vzdump|veeam|snapshot)", re.I), re.compile(r"\b(disk|raid|volume|storage|smart|filesystem|osd|pool)", re.I)

# kind of an event at a port of Meraki: (kind of the change, how it is called, how much it means)
MERAKI = {"link": ("link", "Link", "attention"), "speed": ("link", "Speed", "attention"), "enabled": ("link", "Configuration", "attention"), "vlan": ("vlan", "VLAN", "attention"), "voice": ("vlan", "Voice VLAN", "attention"), "allowed": ("vlan", "Allowed VLANs", "attention"),
          "type": ("vlan", "Port type", "attention"), "label": ("name", "Name", "information"), "poe": ("poe", "Setting of Power over Ethernet", "attention"), "power": ("poe", "Power over Ethernet", "information"), "errors": ("link", "Errors", "attention"), "uplink": ("link", "Uplink", "attention")}


def words(v):
    """A value as people read it; None if there is none."""
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, (list, tuple)):
        return ", ".join(str(x) for x in v)[:300] or None
    return str(v)[:300] if v not in (None, "") else None


class Trail:
    def __init__(self, app):
        self.app, self.monitor, self.links = app, app.monitor, app.links
        self.next, self.cleaned, self.last_person, self.settings, self.names = 0.0, 0.0, 0.0, dict(settings.current()), {}

    @property
    def store(self):
        return self.monitor.store

    # --- writing

    def add(self, now, kind, part, before, after, source, device=None, who="", severity="information", text="", name="", once=True):
        """One entry. device: a row of the list of devices, or its number. Without who, it is an observation."""
        store = self.store
        if not store or kind not in settings.current()["change_kinds"]:
            return None
        d = store.one("SELECT id, name, created, location, department FROM device WHERE id = ?", device) if isinstance(device, int) else device
        before, after = words(before), words(after)
        if once and after is not None:
            last = store.one("SELECT after, time FROM trail WHERE kind = ? AND part = ? AND device IS ? AND name = ? AND source = ? ORDER BY id DESC LIMIT 1", kind, part, d["id"] if d else None, name or (d["name"] if d else ""), source)
            if last and last["after"] == after:
                return None                                # two threads have seen the same
        return store.write(("INSERT INTO trail (time, kind, basis, source, device, born, name, part, before, after, who, location, department, severity, text) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (now, kind, "administrative" if who else "observed", source, d["id"] if d else None, d["created"] if d else None, name or (d["name"] if d else ""), part, before, after, who, d["location"] if d else "", d["department"] if d else "", severity, text[:500])))

    def known(self, source):
        return {r["ref"]: dict(r, data=json.loads(r["data"])) for r in self.store.all("SELECT * FROM trail_state WHERE source = ?", source)}

    def keep(self, source, rows, now):
        """rows: {ref: data}."""
        steps = [("INSERT OR REPLACE INTO trail_state VALUES (?, ?, ?, ?, 0)", (source, ref, json.dumps(data), now)) for ref, data in rows.items()]
        for i in range(0, len(steps), 1000):
            self.store.write(*steps[i:i + 1000])

    def value(self, source, ref, new, now):
        """Remember one value. Returns (was there one before, the one before)."""
        r = self.store.one("SELECT data FROM trail_state WHERE source = ? AND ref = ?", source, ref)
        old = json.loads(r["data"]) if r else None
        if not r or old != new:
            self.keep(source, {ref: new}, now)
        return bool(r), old

    def safely(self, what, *args):
        """A mistake here must never stop what is really being done."""
        try:
            if self.store:
                return what(*args)
        except UserError as e:
            journal.note("changes", e, "warning")
        except Exception:
            journal.trouble("changes")

    # --- the list of devices

    def devices(self, now, who="", all_fields=True):
        """Compare the list of devices with what it was. who: the person whose request has just been carried out."""
        store, source = self.store, "person" if who else "list"
        rows = {str(d["id"]): d for d in store.all("SELECT * FROM device")}
        old, new, first = self.known("device"), {}, not store.one("SELECT 1 AS x FROM trail_state WHERE source = 'device'") and not store.one("SELECT 1 AS x FROM trail_state WHERE source = 'begun' AND ref = 'device'")
        addresslog.sync(store, now, who)
        why, fields = addresslog.last(store), tuple(OWN) + ("state", "ip")
        many = 0
        for ref, d in rows.items():
            now_is, was = dict({k: d[k] for k in fields}, born=d["created"]), old.get(ref)
            if was and was["data"].get("born") != d["created"]:
                was = None
            if not was:
                new[ref] = now_is
                if not first and d["state"] == "known":
                    many += 1
                    self.add(now, "device", "Device", None, "added", source, d, who, text={"glpi": "It comes from GLPI.", "netbox": "It comes from NetBox.", "zabbix": "It comes from Zabbix."}.get(d["source"], ""))
                elif not first and d["state"] == "new":
                    self.add(now, "device", "Unknown device", None, "found", "scan", d, text="A scan of the network has found it. Nobody has given it a name yet.")
                continue
            before = was["data"]
            if before == now_is:
                continue
            keep = dict(now_is)
            for k in fields:
                if before.get(k) == now_is[k]:
                    continue
                told = why.get(d["id"], {"source": ""})
                repaired = k in ("ip", "mac") and told["source"] in ("glpi", "netbox", "zabbix", "proxmox", "merge", "undo") and told["%s_after" % k] == (now_is[k] or "") and not (k == "ip" and d["address"])
                if repaired:                               # it was filled in, joined or undone: then it is known by whom and why
                    if before.get(k) != now_is[k]:
                        self.add(now, "address", "IP address" if k == "ip" else "Hardware address", before.get(k), now_is[k] or "none", told["source"] if told["source"] in SOURCES else "netmedic", d, told["who"], text="%s%s" % (told["reason"], " (batch %s)" % told["batch"] if told["batch"] else ""), once=False)
                elif k == "ip":
                    if before.get(k) and now_is[k] and now_is[k] != d["address"]:
                        self.add(now, "address", "IP address", before[k], now_is[k], "scan", d)
                    elif not now_is[k] and before.get(k):
                        keep["ip"] = before[k]             # it was only forgotten because somebody has edited the device
                elif k == "mac" and not before.get(k):
                    self.add(now, "address", "Hardware address", None, now_is[k], "scan" if not who else source, d, who)
                elif k == "state":
                    if now_is[k] == "known" and before.get(k) != "known":
                        self.add(now, "device", "Device", before.get(k), "added", source, d, who)
                    elif now_is[k] == "ignored":
                        self.add(now, "device", "Device", None, "ignored from now on", source, d, who)
                elif not all_fields:
                    keep[k] = before.get(k)                # somebody is just changing it: their own request writes it down
                else:
                    kind, label = OWN[k]
                    a, b = (("yes" if x else "no") for x in (before.get(k), now_is[k])) if k in ("important", "tell") else (("set" if x else "none") for x in (before.get(k), now_is[k])) if k == "schedule" else (before.get(k), now_is[k])
                    if k == "schedule":
                        a, b = a, "changed" if a == b else b
                    self.add(now, kind, label, a, b, source, d, who, text="" if who else "It was changed in the list of devices. By whom was not recorded.", once=False)
            new[ref] = keep
        gone = [ref for ref, r in old.items() if ref not in rows or rows[ref]["created"] != r["data"].get("born")]
        for ref in gone:
            was = old[ref]["data"]
            if was.get("state") == "known":
                self.add(now, "device", "Device", None, "removed", source, dict(id=int(ref), created=was.get("born"), **{k: was.get(k) or "" for k in ("name", "location", "department")}), who, "attention")
        if gone:
            store.write(*[("DELETE FROM trail_state WHERE source = 'device' AND ref = ?", (r,)) for r in gone if r not in new])
        if new:
            self.keep("device", new, now)
        if first:
            self.keep("begun", {"device": True}, now)
        if new or gone:
            self.app.depends.dirty()

    # --- what people do in NetMedic

    def done(self, who, method, path, change, now=None):
        """Somebody has changed something here. change: (action, text, detail) as it is in the access log, or None."""
        now = now or time.time()
        self.last_person = time.monotonic()
        area = path.split("/")[2] if path.count("/") > 1 else ""
        if area in ("devices", "device", "about", "glpi", "netbox", "zabbix", "backup", "connections"):
            self.devices(now, who["name"])
        if area == "settings" or path in ("/api/backup/restore", "/api/setup"):
            self.compare_settings(now, who["name"])
        if not change or not change[1]:
            return
        action, text, detail = change
        if area in ("ports", "connections"):
            self.add(now, "connection", text, None, "changed" if method == "POST" else "deleted", "person", who=who["name"], text=detail, once=False)
        elif area in ("services", "alerts", "sites", "baselines"):
            self.add(now, "monitoring", text, None, "changed" if method == "POST" else "deleted", "person", who=who["name"], text=detail, once=False)
        elif area in ("map", "dependencies") or path == "/api/backup/restore":
            self.add(now, "admin", text, None, "changed" if method == "POST" else "deleted", "person", who=who["name"], text=detail, once=False)
        if area in ("devices", "map", "dependencies", "services", "ports", "page", "about", "connections", "glpi", "netbox"):
            self.app.depends.dirty()

    def compare_settings(self, now, who=""):
        new, rows = settings.current(), {r[1]: r for r in settings.SCHEMA}
        for k, r in rows.items():
            if self.settings.get(k) != new[k]:
                shown = (lambda v: None) if k in SILENT else lambda v: {str(a): b for a, b in r[6]}.get(str(v), v) if r[2] == "choice" else [dict(r[6]).get(x, x) for x in v] if r[2] == "many" else v
                kind = "monitoring" if r[0] in ("monitoring", "early", "devices", "limits", "outages", "flapping", "sites", "alerts") else "admin"
                self.add(now, kind, r[4], shown(self.settings.get(k)), shown(new[k]) if k not in SILENT else "changed", "person" if who else "netmedic", who=who, name="Settings", once=False)
        self.settings = dict(new)

    # --- other systems

    def read(self, service, now, info):
        """Another system was read completely. Compare it with the time before. Runs in the thread of that connection."""
        if service not in FIELDS:
            return
        db, fields = self.links.db, FIELDS[service]
        x, whose = self.links.services[service], unify.linked(self.links, service)[0]
        rows = {r["ref"]: dict(unify.stored_json(r["data"]), name=r["name"]) for r in db.all("SELECT ref, name, data FROM remote WHERE service = ? AND kind = ?", service, "host" if service == "zabbix" else "record")}
        names = {ref: r["name"] for ref, r in rows.items()}
        new = {}
        for ref, r in rows.items():
            if service == "glpi":
                r["ips"], r["macs"] = (sorted({v for n in r.get("nics") or [] for v in (n.get(k) if isinstance(n.get(k), list) else [n.get(k)]) if v}) for k in ("ips", "mac"))
            if service == "netbox" and r.get("host"):
                r["host"] = names.get(r["host"], r["host"])
            if service == "zabbix":
                r["off"] = not r.get("off")
            new[ref] = {k: r.get(k) for k in fields}
        scope = {k: v for k, v in x.set.items() if k not in x.secrets() and not k.startswith("auto_") and isinstance(v, (str, int, list, bool))}
        complete = not info.get("cut") and not info.get("hidden") and not info.get("denied")
        self.compare(service, new, now, scope, complete, whose, x.title)
        if service == "zabbix":
            self.problems(now)
        if service == "netbox":
            self.written_ports(now)
        self.app.depends.dirty()

    def compare(self, source, new, now, scope, complete, whose, title):
        """new: {ref: {field: value}}. scope: the settings that decide what is read; after a change of them, nothing is new or gone."""
        fields, s = FIELDS[source], settings.current()
        there, before = self.value(source + ":scope", "", scope, now)
        old, same = self.known(source), there and before == scope
        rows, limit = {}, 0
        for ref, r in new.items():
            was = old.get(ref)
            if not was:
                if same and old:
                    self.add(now, "device", "Record in %s" % title, None, "added", source, whose.get(ref), name="" if whose.get(ref) else r.get("name") or ref)
                rows[ref] = r
                continue
            for k, v in r.items():
                if k in ("ips", "macs") and not same:
                    continue                               # the settings decide which addresses are read; that is no change of the network
                if k in was["data"] and was["data"][k] != v and (was["data"][k] or v) and there:
                    limit += 1
                    kind, label = fields[k]
                    if k in ("host", "cluster") and not (was["data"][k] and v):
                        kind = "inventory"
                    self.add(now, kind, label, was["data"][k], v, source, whose.get(ref), name="" if whose.get(ref) else r.get("name") or ref, once=False)
            if was["data"] != r or was["missing"]:
                rows[ref] = r
        if rows:
            self.keep(source, rows, now)
        gone = [ref for ref in old if ref not in new]
        if not gone:
            return
        if not same:                                       # it is only no longer chosen
            self.store.write(*[("DELETE FROM trail_state WHERE source = ? AND ref = ?", (source, ref)) for ref in gone])
        elif complete and new:                             # an empty answer is more likely a mistake than an empty network
            for ref in gone:
                if old[ref]["missing"] + 1 >= s["change_gone"]:
                    self.store.write(("DELETE FROM trail_state WHERE source = ? AND ref = ?", (source, ref)))
                    self.add(now, "device", "Record in %s" % title, None, "removed", source, whose.get(ref), severity="attention", name="" if whose.get(ref) else old[ref]["data"].get("name") or ref, text="It was missing in %d complete readings." % s["change_gone"])
                else:
                    self.store.write(("UPDATE trail_state SET missing = missing + 1 WHERE source = ? AND ref = ?", (source, ref)))

    def written_ports(self, now):
        """The VLANs that NetBox has written down for the ports."""
        rows, old, new = self.links.db.all("SELECT ref, name, data FROM remote WHERE service = 'netbox' AND kind = 'nic'"), self.known("netbox:nic"), {}
        whose = unify.linked(self.links, "netbox")[0]
        for r in rows:
            d = unify.stored_json(r["data"])
            v = {"vlan": d.get("vlan"), "vlans": d.get("vlans")}
            was = old.get(r["ref"])
            if was and was["data"] != v:
                text = lambda x: ", ".join(str(i) for i in [x["vlan"]] * bool(x["vlan"]) + (x["vlans"] or [])) or "none"
                self.add(now, "vlan", "VLAN of port %s in the documentation" % r["name"], text(was["data"]), text(v), "netbox", whose.get(d.get("device")), once=False)
            if not was or was["data"] != v:
                new[r["ref"]] = v
        if new:
            self.keep("netbox:nic", new, now)

    def problems(self, now):
        """Problems of Zabbix about backups and storage: they are the only news about these that NetMedic gets from there."""
        there, last = self.value("zabbix:problems", "", now, now)
        if not there:
            return
        whose = unify.linked(self.links, "zabbix")[0]
        for p in self.links.db.all("SELECT * FROM problem WHERE start > ? OR end > ? ORDER BY start LIMIT 200", last - 3600, last - 3600):
            kind = "backup" if STORED[0].search(p["name"]) else "storage" if STORED[1].search(p["name"]) else None
            if kind:
                host = (unify.stored_json(p["data"]).get("hosts") or [{}])[0].get("name", "")
                state = "over" if p["end"] else "problem"
                was, old = self.value("zabbix:problem", p["event"], state, now)
                if old != state and (was or state == "problem"):
                    self.add(p["end"] or p["start"], kind, p["name"][:200], old and "problem", state, "zabbix", whose.get(p["host"]), name="" if whose.get(p["host"]) else host, severity="information" if p["end"] else "problem" if p["severity"] >= 4 else "attention", once=False)

    # --- what Cisco Meraki tells

    def meraki(self, x, now):
        """What was different since the last time at the switch ports, and what happened to devices. Links that go up and down are only written down for uplinks: the others come with every computer that is turned off."""
        db = x.db
        last = {t: db.one("SELECT ifnull(max(id), 0) AS n FROM " + t)["n"] for t in ("happen", "event")}
        there, before = self.value("meraki:last", "", last, now)
        if not there or before == last or any(before[t] > last[t] for t in last):          # the first reading, or another file
            return
        devs, ports = db.by_ref("dev", gone=True), db.by_ref("port")
        whose = {p["id"]: d for d, p in merakiwatch.joined(self.links).items()}
        store = self.store
        place = lambda text: "port %s of %s" % (text.partition("/")[2], devs.get(text.partition("/")[0], {"name": text.partition("/")[0]})["name"]) if text.partition("/")[2] else devs.get(text.rstrip("/"), {"name": text})["name"]          # noqa: E731
        for r in db.all("SELECT * FROM happen WHERE id > ? ORDER BY id LIMIT 2000", before["happen"]):
            d = devs.get(r["serial"])
            if r["mac"]:                                   # it is about a client: only devices of the list have a history here
                mine = store.one("SELECT id, name, created, location, department FROM device WHERE state = 'known' AND mac = ?", r["mac"])
                if mine and r["kind"] in ("moved", "client_vlan"):
                    a, b = (place(r["before"]), place(r["after"])) if r["kind"] == "moved" else (r["before"], r["after"])
                    self.add(now, "port" if r["kind"] == "moved" else "vlan", "Switch port" if r["kind"] == "moved" else "VLAN", a, b, "meraki", mine, once=False)
                continue
            kind, label, severity = MERAKI.get(r["kind"], (None, "", ""))
            uplink = (ports.get("%s/%s" % (r["serial"], r["port"])) or {"live": {}})["live"].get("uplink")
            if not d or not kind or r["kind"] == "link" and not uplink:
                continue
            self.add(now, kind, "%s of port %s" % (label, r["port"]), r["before"] or "none", r["after"] or "none", "meraki", whose.get(d["id"]), name="" if whose.get(d["id"]) else d["name"], severity=severity, once=False)
        for e in db.all("SELECT * FROM event WHERE id > ? AND kind IN ('firmware', 'failover', 'uplink change') ORDER BY id LIMIT 500", before["event"]):
            self.add(e["time"], "firmware" if e["kind"] == "firmware" else "gateway", {"firmware": "Firmware", "failover": "Active appliance"}.get(e["kind"], "Active uplink"), None, "changed", "meraki", whose.get(e["part"]), name="" if whose.get(e["part"]) else e["name"], severity=e["severity"], text=e["text"], once=False)

    # --- what a switch tells

    def switch(self, device, before, state, rows, now):
        """A switch or another device was read by SNMP. before, state: about the whole device; rows: [(port, before, now)]."""
        d = self.store.one("SELECT id, name, created, location, department FROM device WHERE id = ?", device)
        if not d:
            return
        old, new = before.get("hardware") or {}, state.get("hardware") or {}
        for k, kind, label in (("version", "firmware", "Firmware"), ("model", "model", "Model"), ("serial", "model", "Serial number")):
            if old.get(k) and new.get(k) and old[k] != new[k]:
                self.add(now, kind, label, old[k], new[k], "snmp", d, severity="attention" if kind == "firmware" else "information", once=False)
        was = {h["key"]: h for h in before.get("health") or [] if h["group"] in ("disk", "storage")}
        for h in state.get("health") or []:
            o = was.get(h["key"])
            if o and "untested" not in (o["status"], h["status"]) and o["status"] != h["status"]:
                say = lambda x: x.get("words") or {"healthy": "good"}.get(x["status"], x["status"])
                self.add(now, "storage", h["name"], say(o), say(h), "snmp", d, severity={"problem": "problem", "attention": "attention"}.get(h["status"], "information"), once=False)
        for r, a, b in rows:
            if a.get("oper") is not None and "vlan" in a:
                self.port(d, r["name"], a, b, now)
        self.places(d, rows, now)

    def port(self, d, name, a, b, now):
        add = lambda kind, label, x, y, **more: self.add(now, kind, "%s of port %s" % (label, name), x, y, "snmp", d, once=False, **more)
        if a.get("admin") in (1, 2) and b.get("admin") in (1, 2) and a["admin"] != b["admin"]:
            add("link", "Configuration", "on" if a["admin"] == 1 else "off", "on" if b["admin"] == 1 else "off", severity="attention" if b["admin"] == 2 else "information")
        if a.get("oper") == 1 == b.get("oper"):
            if a.get("speed") and b.get("speed") and a["speed"] != b["speed"]:
                add("link", "Speed", speed_text(a["speed"]), speed_text(b["speed"]), severity="attention" if b["speed"] < a["speed"] else "information")
            if a.get("duplex") and b.get("duplex") and a["duplex"] != b["duplex"]:
                add("link", "Duplex", a["duplex"], b["duplex"], severity="attention" if b["duplex"] == "half" else "information")
            x, y = ((s.get("near") or {}).get("name") for s in (a, b))
            if x and y and x != y:
                add("port", "Neighbor", x, y)
        if b.get("vlan") is not None and a.get("vlan") is not None and a["vlan"] != b["vlan"]:
            add("vlan", "VLAN", a["vlan"], b["vlan"], severity="attention")
        if a.get("vlan") is not None and b.get("vlan") is not None and sorted(a.get("tagged") or []) != sorted(b.get("tagged") or []):
            add("vlan", "Tagged VLANs", sorted(a.get("tagged") or []) or "none", sorted(b.get("tagged") or []) or "none", severity="attention")
        p, q = a.get("poe") or {}, b.get("poe") or {}
        if p.get("state") and q.get("state") and p["state"] != q["state"] and {p["state"], q["state"]} & {"off", "fault"}:
            add("poe", "Power over Ethernet", p["state"], q["state"], severity="attention" if q["state"] == "fault" else "information")
        elif p.get("watts") and q.get("watts") and abs(q["watts"] - p["watts"]) >= max(5, .5 * p["watts"]):
            add("poe", "Power over Ethernet", "%.1f W" % p["watts"], "%.1f W" % q["watts"])

    def places(self, d, rows, now):
        """Which port the devices of the list use. Only ports that do not lead to another switch say that."""
        seen = {}
        for r, _, st in rows:
            if st.get("oper") == 1 and not st.get("uplink") and not st.get("trunk") and st.get("macs") and (st.get("behind") or 0) <= 24:
                near = st.get("near") or {}
                for m in st["macs"]:
                    seen[m] = {"device": d["id"], "nic": r["id"], "text": "%s of %s" % (r["name"], d["name"]), "ap": near.get("name") if near.get("kind") == "access point" else None, "n": st.get("behind") or 1}
        if not seen:
            return
        macs, new = list(seen), {}
        for i in range(0, len(macs), 500):
            part = macs[i:i + 500]
            marks = ",".join("?" * len(part))
            old = {r["ref"]: r for r in self.store.all("SELECT * FROM trail_state WHERE source = 'mac' AND ref IN (%s)" % marks, *part)}
            for x in self.store.all("SELECT id, name, created, location, department, mac FROM device WHERE state = 'known' AND mac IN (%s)" % marks, *part):
                at, r = seen[x["mac"]], old.get(x["mac"])
                was = json.loads(r["data"]) if r else None
                if was and was["device"] != at["device"] and at["n"] > was["n"] and now - r["seen"] < 7200:
                    continue                               # another switch sees it among many others: there it only passes through
                if was and (was["device"], was["nic"]) != (at["device"], at["nic"]):
                    if at["ap"] or was.get("ap"):
                        if at["ap"] != was.get("ap"):
                            self.add(now, "wireless", "Access point", was.get("ap") or was["text"], at["ap"] or at["text"], "snmp", x, once=False, text="A switch has learned its hardware address at the port of this access point.")
                    else:
                        self.add(now, "port", "Switch port", was["text"], at["text"], "snmp", x, once=False)
                if not was or was != at or now - r["seen"] > 1800:
                    new[x["mac"]] = at
        if new:
            self.keep("mac", new, now)

    def restarted(self, device, now, since=None):
        self.add(since or now, "restart", "Restart", None, "started again", "snmp", device, severity="attention", once=False)

    # --- what the monitoring sees by itself

    def tested(self, t, r, now):
        """A test has worked: does the router, or a name, have another address than before?"""
        if not r.get("ip") or not r.get("ok"):
            return
        if t.kind == "gateway" and t.ip != r["ip"]:
            there, old = self.value("test", "gateway", r["ip"], now)
            if there and old != r["ip"]:
                self.add(now, "gateway", "Address of the router", old, r["ip"], "test", severity="attention", name="Router", once=False)
        elif t.kind == "service" and t.ip != r["ip"] and t.what:
            host = workflows.split_target(t.what["address"])[0]
            if unify.plain_ip(host):
                return
            row = self.store.one("SELECT data FROM trail_state WHERE source = 'dns' AND ref = ?", t.key)
            known = json.loads(row["data"]) if row else None
            if known and known["host"] == host and r["ip"] not in known["ips"]:          # names with several addresses take turns: only an address that was never there is news
                self.add(now, "dns", "Address of %s" % host, known["ips"][-1], r["ip"], "test", name=t.name, once=False)
            if not known or known["host"] != host or r["ip"] not in known["ips"]:
                self.keep("dns", {t.key: {"host": host, "ips": ((known["ips"] if known and known["host"] == host else []) + [r["ip"]])[-20:]}}, now)

    # --- in the background

    def tick(self, s, now):
        if not self.store or time.monotonic() < self.next or not self.monitor.side:
            return None
        self.next = time.monotonic() + 60
        self.monitor.side.submit(self.safely, self._round, s, now)
        return None

    def _round(self, s, now):
        self.devices(now, all_fields=time.monotonic() - self.last_person > 60 or not self.last_person)
        if s != self.settings and time.monotonic() - self.last_person > 60:
            self.compare_settings(now)                     # for example, the file was changed on the server
        b = self.app.backups
        state = "failed" if b.error else "good" if b.last() else None
        if state:
            there, old = self.value("netmedic", "backup", state, now)
            if there and old != state:
                self.add(now, "backup", "Backup of NetMedic", old, state, "netmedic", name="NetMedic", severity="problem" if state == "failed" else "information", text=b.error or "", once=False)
        self.tell(s, now)
        if now - self.cleaned > 3600:
            self.cleaned = now
            self.store.write(("DELETE FROM trail WHERE time < ?", (now - s["change_days"] * 86400,)), ("DELETE FROM trail WHERE id <= (SELECT max(id) FROM trail) - ?", (MOST,)), ("DELETE FROM trail_state WHERE source IN ('mac', 'zabbix:problem') AND seen < ?", (now - 90 * 86400,)))

    def tell(self, s, now):
        """Changes that somebody wants to hear about: one entry for all of the last minute."""
        top = self.store.one("SELECT ifnull(max(id), 0) AS n FROM trail")["n"]
        there, last = self.value("told", "", top, now)
        if not there or not s["change_tell"] or top <= last:
            return
        rows = self.store.all("SELECT * FROM trail WHERE id > ? AND id <= ? AND kind IN (%s) ORDER BY id" % ",".join("?" * len(s["change_tell"])), last, top, *s["change_tell"])
        if not rows:
            return
        lines = [sentence(r) for r in rows]
        title = lines[0] if len(rows) == 1 else "%d changes in the network" % len(rows)
        body = "\n".join(lines[:15]) + ("\nand %d more" % (len(lines) - 15) if len(lines) > 15 else "")
        bad = "problem" if any(r["severity"] == "problem" for r in rows) else "attention" if any(r["severity"] == "attention" for r in rows) else "healthy"
        devices = {r["device"] for r in rows}
        notices.add(self.store, now, "device", bad, title[:200], body, device=devices.pop() if len(devices) == 1 else None, link="#/changes/history", tag="changes:%d" % top, technical=True)
        alerts = self.monitor.alerts
        if s["change_mail"] and alerts.channels():
            alerts.queue("changes", "NetMedic: " + title[:200], body + alerts.signature(), now, [{"event": "change", "kind": r["kind"], "name": r["name"], "part": r["part"], "before": r["before"], "after": r["after"], "time": r["time"]} for r in rows[:50]], quiet=s)


def sentence(r):
    """One change in one line."""
    what = "%s: %s" % (r["name"], r["part"]) if r["name"] else r["part"]
    change = "%s, before: %s" % (r["after"], r["before"]) if r["before"] and r["after"] else r["after"] or ("none, before: %s" % r["before"] if r["before"] else "changed")
    return "%s: %s" % (what, change)


# --- for the pages ----------------------------------------------------------------------------------------------------

def shown(r, there=None):
    out = {k: r[k] for k in ("id", "time", "kind", "basis", "source", "name", "part", "before", "after", "who", "location", "department", "severity", "text")}
    return dict(out, kind_text=LABELS.get(r["kind"], r["kind"]), source_text=SOURCES.get(r["source"], r["source"]), device=r["device"] if r["device"] and (there is None or there.get(r["device"]) == r["born"]) else None)


SORTS = {"time": "t.time", "name": "t.name COLLATE NOCASE", "kind": "t.kind", "source": "t.source", "location": "t.location COLLATE NOCASE", "who": "t.who COLLATE NOCASE"}


def search(store, f, now, page=0, size=PAGE):
    """One page of the history. f: {"q", "kind", "basis", "source", "severity", "device", "location", "department", "start", "end", "sort"}."""
    where, values = ["1"], []
    if len(f.get("q") or "") > 200:
        raise UserError("bad request")
    for w in (f.get("q") or "").split()[:8]:
        like = "%" + w.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        cols = ("name", "part", "before", "after", "who", "location", "department", "text")
        where.append("(" + " OR ".join("t.%s LIKE ? ESCAPE '\\'" % c for c in cols) + ")")
        values += [like] * len(cols)
    for k, allowed in (("kind", LABELS), ("basis", dict(BASIS)), ("source", SOURCES), ("severity", dict(SEVERITIES))):
        if f.get(k):
            if f[k] not in allowed:
                raise UserError("bad request")
            where.append("t.%s = ?" % k)
            values.append(f[k])
    for k in ("location", "department"):
        if f.get(k):
            where.append("t.%s = ? COLLATE NOCASE" % k)
            values.append(f[k])
    if f.get("device"):
        where.append("t.device = ? AND t.born = (SELECT created FROM device WHERE id = t.device)")
        values.append(f["device"])
    for k, sign in (("start", ">="), ("end", "<=")):
        if f.get(k):
            where.append("t.time %s ?" % sign)
            values.append(f[k])
    sort = f.get("sort") or "-time"
    if sort.lstrip("-") not in SORTS:
        raise UserError("bad request")
    cond = " AND ".join(where)
    total = store.one("SELECT count(*) AS n FROM trail t WHERE " + cond, *values)["n"]
    rows = store.all("SELECT t.* FROM trail t WHERE %s ORDER BY %s %s, t.id DESC LIMIT %d OFFSET %d" % (cond, SORTS[sort.lstrip("-")], "DESC" if sort.startswith("-") else "", size, max(0, page) * size), *values)
    there = born(store, rows)
    out = [shown(r, there) for r in rows]
    related(store, out, now)
    return {"now": now, "total": total, "page": max(0, page), "pages": (total + size - 1) // size, "rows": out}


def born(store, rows):
    ids = sorted({r["device"] for r in rows if r["device"]})
    return {d["id"]: d["created"] for i in range(0, len(ids), 500) for d in store.all("SELECT id, created FROM device WHERE id IN (%s)" % ",".join(map(str, ids[i:i + 500])))}


def related(store, rows, now):
    """Incidents that touch the device of a change and began within an hour after it, or were going on. That is a fact about time, not about the cause."""
    timed = [r for r in rows if r["device"]]
    if not timed:
        return
    first, last = min(r["time"] for r in timed), max(r["time"] for r in timed)
    cases = store.all("SELECT c.id, c.root, c.start, c.end, o.suspect, o.data FROM cases c LEFT JOIN outage o ON o.cid = c.id WHERE c.site = 0 AND c.start <= ? AND ifnull(c.end, ?) >= ? ORDER BY c.start DESC LIMIT 300", last + 3600, now, first)
    if not cases:
        return
    touched = {c["id"]: {c["root"], c["suspect"]} | {a["id"] for a in unify.stored_json(c["data"] or "{}").get("affected", []) if a.get("state") == "silent"} for c in cases}
    for r in rows:
        key = "device:%s" % r["device"]
        r["incidents"] = [c["id"] for c in cases if key in touched[c["id"]] and c["start"] - 3600 <= r["time"] <= (c["end"] or now)][:3] if r["device"] else []


def choices(store):
    get = lambda k: [r[k] for r in store.all("SELECT DISTINCT %s FROM trail WHERE %s != '' ORDER BY %s COLLATE NOCASE LIMIT 500" % (k, k, k))]
    return {"kinds": CHANGES, "bases": BASIS, "severities": SEVERITIES, "sources": [[s, SOURCES.get(s, s)] for s in get("source")], "locations": get("location"), "departments": get("department"), "first": store.one("SELECT min(time) AS t FROM trail")["t"]}


def export(rows, kind):
    if kind == "json":
        return json.dumps({"changes": rows}, indent=1)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Time", "Device", "What", "Before", "After", "Kind", "Known from", "Observed or done here", "Who", "Location", "Department", "Severity", "Remark"])
    for r in rows:
        w.writerow([safe_cell(x) for x in (when(r["time"]), r["name"], r["part"], r["before"], r["after"], r["kind_text"], r["source_text"], dict(BASIS)[r["basis"]], r["who"] or "not known", r["location"], r["department"], r["severity"], r["text"])])
    return out.getvalue()


def safe_cell(v):
    """A spreadsheet must not take a text for a formula."""
    v = "" if v is None else str(v)
    return "'" + v if v[:1] in ("=", "+", "-", "@", "\t") else v


def around(app, c, o, before, now):
    """What has changed before and during an incident, what is closest to it first. before: seconds before its beginning."""
    store, g = app.monitor.store, app.depends.graph
    rows = store.all("SELECT * FROM trail WHERE time >= ? AND time <= ? ORDER BY time DESC LIMIT 1000", c["start"] - before, c["end"] or now)
    there = born(store, rows)
    suspect = (o or {}).get("suspect") or c["root"]
    data = unify.stored_json((o or {}).get("data") or "{}")
    affected, up = {a["id"] for a in data.get("affected", [])}, set(g.above(suspect)) if g and suspect in g.nodes else set()
    out = []
    for r in rows:
        x, key = shown(r, there), "device:%s" % r["device"]
        rank, relation = (0, "The suspected cause itself") if key == suspect else (1, "On the way to it") if key in up else (2, "One of the affected parts") if key in affected else (3, "The whole installation") if r["kind"] in ("gateway", "dns") else (3, "Configuration of the network") if r["kind"] == "config" else \
            (4, "At the same location") if r["location"] and r["location"] == data.get("place") else (5, "Somewhere else")
        out.append(dict(x, rank=rank, relation=relation, during=r["time"] >= c["start"], apart=abs(c["start"] - r["time"])))
    out.sort(key=lambda r: (r["rank"], r["during"], r["apart"]))
    return {"rows": out[:200], "total": len(out), "from": c["start"] - before, "to": c["end"] or now, "begun": store.one("SELECT min(time) AS t FROM trail")["t"]}
