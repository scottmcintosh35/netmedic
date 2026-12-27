"""The connection to NetBox: the inventory of a company, and where it differs from what NetMedic sees in the network.

NetBox says what a device is and where it belongs; NetMedic says what is really there. NetMedic only reads NetBox. If an
administrator allows it, one entry can be corrected at a time: somebody sees both sides, confirms it, and the entry is read
again before it is changed. NetMedic never deletes anything in NetBox and never changes anything there by itself.
"""
import csv
import hashlib
import io
import ipaddress
import json
import re
import time
from urllib.parse import urlencode

from . import devices, unify
from .connections import MISSING, Refused, Service, host_of, patience, request, without
from .core import UserError
from .privacy import safe_note

STATES = [("active", "Active"), ("planned", "Planned"), ("staged", "Staged"), ("failed", "Failed"), ("inventory", "Inventory"), ("offline", "Offline"), ("decommissioning", "Decommissioning")]
COMPARED = [("address", "Address"), ("location", "Site"), ("department", "Tenant"), ("serial", "Serial number"), ("status", "State"), ("name", "Name")]
WORDS = dict(COMPARED, address="Address", location="Location", department="Department")
FIELDS = [
    ("read", "on", "flag", False, "Use NetBox", "NetMedic reads your inventory. It changes nothing there.", None),
    ("read", "url", "address", "", "Address of NetBox", "As in the browser, for example https://netbox.example.com.", None),
    ("read", "token", "secret", "", "API token for reading", "Made in NetBox at your user menu > API Tokens. Leave \"Write enabled\" off there. Its user needs to view devices, sites, tenants, roles and IP addresses.", None),
    ("read", "every", "choice", 60, "Synchronize every", "", [(15, "15 minutes"), (30, "30 minutes"), (60, "1 hour"), (180, "3 hours"), (360, "6 hours"), (720, "12 hours"), (1440, "day")]),
    ("read", "ca", "pem", "", "Certificate of your own certificate authority", "Only if the certificate of NetBox was issued inside your company. Paste it as text (PEM).", None),
    ("read", "plain", "flag", False, "Allow an address without encryption (http://)", "The token can then be read on the way. Use it only in a protected network.", None),
    ("what", "vms", "flag", True, "Also virtual machines", "", None),
    ("what", "sites", "text", "", "Only these sites", "One in each line, by name. Empty: all.", None),
    ("what", "tenants", "text", "", "Only these tenants", "One in each line, by name. Empty: all.", None),
    ("what", "roles", "text", "", "Only these roles", "One in each line, by name. Empty: all.", None),
    ("what", "tags", "text", "", "Only with these tags", "One in each line, by name. An entry needs all of them. Empty: all.", None),
    ("what", "statuses", "many", [], "Only in these states", "None chosen: all.", STATES),
    ("compare", "compare", "flag", True, "Look for differences", "After each synchronization. Nothing is changed by it.", None),
    ("compare", "silent", "choice", 30, "An entry may be outdated when its device was not seen for", "", [(7, "7 days"), (14, "14 days"), (30, "30 days"), (60, "60 days"), (90, "90 days"), (180, "180 days")]),
    ("compare", "fields", "many", [k for k, _ in COMPARED if k != "name"], "Compare", "The names often differ on purpose, for example \"File server\" and \"srv-files-1\".", COMPARED),
    ("compare", "skip", "many", [], "Do not report as missing in NetBox", "Many companies keep workstations in GLPI, or nowhere. Devices of these kinds are still compared if NetBox has an entry for them.", devices.CATEGORIES),
    ("write", "write", "flag", False, "Allow corrections in NetBox", "One at a time, and only after somebody has seen both sides and confirmed it.", None),
    ("write", "write_token", "secret", "", "API token for writing", "Another one than above, with \"Write enabled\". Its user needs the right to change devices, virtual machines, interfaces and IP addresses, but none to delete.", None),
]
GROUPS = [("read", "Reading", "Works with NetBox 4.0 and newer."), ("what", "What is read", "Without a choice, everything that the token may see."), ("compare", "Comparing", "The differences are at Devices > NetBox."),
          ("write", "Writing", "Changes your inventory. It is off until you allow it, needs a token of its own, and the permission \"Approve changes in NetBox and import from it\".")]
KINDS = [("differs", "Different"), ("undocumented", "Not in NetBox"), ("outdated", "Outdated entry"), ("conflict", "Address conflict"), ("missing", "Not in NetMedic"), ("unclear", "Not clear")]
STAGES = [("open", "Open"), ("rejected", "Left as it is"), ("done", "Corrected"), ("solved", "Gone by itself")]
PLACES = {"device": "dcim/devices", "vm": "virtualization/virtual-machines", "ip": "ipam/ip-addresses", "site": "dcim/sites", "region": "dcim/regions", "tenant": "tenancy/tenants", "role": "dcim/device-roles", "type": "dcim/device-types", "nic": "dcim/interfaces"}
NAMED = {"device": "devices", "vm": "virtual machines", "ip": "IP addresses", "site": "sites", "region": "regions", "tenant": "tenants", "role": "device roles", "type": "device types", "nic": "interfaces", "mac": "hardware addresses"}
SHARED = ("anycast", "vip", "vrrp", "hsrp", "glbp", "carp")          # roles of an address that more than one device may have
MANY, PAGE, SEEN = 20000, 50, 86400


def number(text):
    m = re.match(r"^v?(\d+)\.(\d+)", str(text or ""))
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


def nic_speed(x):
    """Bits per second that NetBox gives for an interface: as entered, otherwise from its type, such as 10gbase-x-sfpp."""
    if isinstance(x.get("speed"), int) and x["speed"] > 0:
        return x["speed"] * 1000.0                         # NetBox has kbit/s
    m = re.match(r"^(\d+(?:\.\d+)?)(g?)base-", str(_value(x.get("type")) or ""))
    return float(m.group(1)) * (1e9 if m.group(2) else 1e6) if m else None


def lines(text):
    return list(dict.fromkeys(x.strip() for x in text.split("\n") if x.strip()))


def same(a, b):
    return " ".join(str(a or "").split()).casefold() == " ".join(str(b or "").split()).casefold()


def same_place(ours, r):
    """"Main office, server room" is the site "Main office"."""
    return same(ours, r["site"]) or bool(r["site"]) and re.search(r"(?<!\w)%s(?!\w)" % re.escape(r["site"].casefold()), ours.casefold()) is not None or bool(r["room"]) and same(ours, r["room"])


def day(t):
    return time.strftime("%Y-%m-%d", time.localtime(t))


class NetBox(Service):
    name, title, fields, groups, writes, where = "netbox", "NetBox", FIELDS, GROUPS, True, ("url",)

    def __init__(self, links):
        self.hidden = []                                   # what the token may not read
        super().__init__(links)

    needs = {"on": ("token",), "write": ("write_token",)}

    def check(self, s):
        s["url"] = re.sub(r"/api$", "", s["url"])
        if s["on"] and not (s["url"] and s["token"]):
            raise UserError("NetBox needs its address and an API token")
        if s["write"] and not s["write_token"]:
            raise UserError("corrections need an API token of their own")
        if s["write_token"] and s["write_token"] == s["token"]:
            raise UserError("use another token for writing than for reading")
        return s

    def moved(self):
        self.links.db.write(("DELETE FROM finding", ()))
        super().moved()

    # --- talking to it

    def call(self, method, path, query=None, data=None, s=None, token=None, match=None):
        """(the answer, its headers). Raises Refused with an explanation when NetBox says no."""
        s = s or self.set
        token = token or s["token"]
        head = {"Authorization": ("Bearer " if token.startswith("nbt_") else "Token ") + token}
        if match:
            head["If-Match"] = match
        status, headers, answer = request("%s/api/%s/%s" % (s["url"], path, "?" + urlencode(query) if query else ""), s["ca"], s["plain"], method=method, data=data, headers=head)
        if status in (200, 201):
            if not isinstance(answer, dict):
                raise Refused("%s does not answer like NetBox; is the address right?" % host_of(s["url"]), status)
            return answer, headers
        said = without("; ".join(self._said(answer)), token, s["token"], s["write_token"])
        if status in (401, 403):
            words = "NetBox does not accept the API token" if status == 401 or re.search(r"token|credentials", said, re.I) else "the user of this API token may not do that in NetBox (%s)" % path
            if "expired" in said.lower():
                words = "the API token has expired; make a new one in NetBox"
        elif status == 412:
            words = "somebody has changed this entry in NetBox in the meantime; synchronize and look again"
        elif status == 400 and said:
            words = "NetBox says: " + said
        elif status == 404 and answer is not None and method == "GET" and path != "status":
            words = "that entry no longer exists in NetBox"
        else:
            words = "%s answers with status %d%s" % (host_of(s["url"]), status, "; is the address right?" if status in (400, 404) else "")
        raise Refused(words, status, patience(headers))

    @staticmethod
    def _said(answer):
        if not isinstance(answer, dict):
            return []
        return ["%s%s" % ("" if k in ("detail", "__all__", "non_field_errors") else k.replace("_", " ") + ": ", " ".join(str(x) for x in (v if isinstance(v, list) else [v]))) for k, v in answer.items()][:5]

    def pages(self, kind, query=(), size=250, s=None, needed=False, most=MANY):
        """All entries of one kind as {number: entry}. What the token may not read is noted, unless it is needed."""
        out, at = {}, 0
        path = "dcim/mac-addresses" if kind == "mac" else PLACES[kind]
        while True:
            try:
                answer, _ = self.call("GET", path, list(query) + [("limit", size), ("offset", at)], s=s)
            except Refused as e:
                if needed or e.status != 403 or "accept" in str(e):
                    raise
                if NAMED[kind] not in self.hidden:
                    self.hidden.append(NAMED[kind])
                return {}
            got = answer.get("results")
            if not isinstance(got, list):
                raise Refused("%s does not answer like NetBox; is the address right?" % host_of((s or self.set)["url"]))
            out.update({x["id"]: x for x in got if isinstance(x, dict) and isinstance(x.get("id"), int)})
            at += len(got)
            if not got or not answer.get("next") or len(out) >= most:
                return out

    def ask_version(self, s=None):
        answer, _ = self.call("GET", "status", s=s)
        v = safe_note(str(answer.get("netbox-version", "")))[:20]
        if not number(v)[0]:
            raise Refused("%s does not answer like NetBox; is the address right?" % host_of((s or self.set)["url"]))
        if number(v) < (4, 0):
            raise UserError("this is NetBox %s; NetMedic needs 4.0 or newer" % v)
        return v

    def _only(self, s, sites, tenants, roles):
        """The chosen sites, tenants, roles, tags and states as NetBox wants them."""
        out = []
        for key, word, known in (("sites", "site", sites), ("tenants", "tenant", tenants), ("roles", "role", roles)):
            for name in lines(s[key]):
                found = [i for i, x in known.items() if same(name, x["name"]) or same(name, x.get("slug"))]
                if not found:
                    raise UserError("NetBox has no %s called %s, or the token may not see it" % (word, name[:100]))
                out += [(word + "_id", i) for i in found]
        for name in lines(s["tags"]):
            out.append(("tag", re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-")))
        return out + [("status", x) for x in s["statuses"]]

    # --- reading

    def round(self, now):
        s, db, self.hidden = self.set, self.links.db, []
        version = self.ask_version()
        sites, tenants, roles, regions = (self.pages(k, size=500) for k in ("site", "tenant", "role", "region"))
        only = self._only(s, sites, tenants, roles)
        there = self.pages("device", only + [("exclude", "config_context")], needed=True)
        vm_only = [q for q in only if q != ("status", "inventory")]          # a virtual machine does not have this state
        vms = self.pages("vm", vm_only + [("exclude", "config_context")]) if s["vms"] and not (s["statuses"] == ["inventory"]) else {}
        ips = self.pages("ip", [("fields", "id,address,vrf,status,role,assigned_object_type,assigned_object_id,assigned_object,dns_name,description")], 1000)
        macs = self.pages("mac", size=1000) if number(version) >= (4, 2) else {}
        paths = self.pages("nic", [("connected", "true")] + [q for q in only if q[0] == "site_id"], 500)
        types = self.pages("type", [("fields", "id,model,manufacturer")], 500) if s["write"] else {}
        rows = [self.record("device", x) for x in there.values()] + [self.record("vm", x) for x in vms.values()]
        known, by_owner = {r["ref"]: r for r in rows}, {}
        for x in ips.values():
            owner = self.owner(x)
            if owner in known:
                by_owner.setdefault(owner, []).append(unify.plain_ip(x["address"]))
        for x in macs.values():
            owner, mac = self.owner(x), unify.clean_mac(x.get("mac_address"))
            if owner in known and mac:
                known[owner]["macs"].append(mac)
        for ref, r in known.items():
            r["addresses"] = sorted(({r["address"]} | set(by_owner.get(ref, []))) - {""})
            r["region"] = _name(sites.get(r["site_id"], {}).get("region"))
        keep = [("record", r["ref"], r["name"], r) for r in rows]
        keep += [("ip", "ip:%d" % i, unify.plain_ip(x["address"]), {"address": x["address"], "vrf": _name(x.get("vrf")), "status": _value(x.get("status")), "role": _value(x.get("role")), "owner": self.owner(x), "owner_name": self.owner_name(x), "dns": x.get("dns_name") or "", "text": safe_note(x.get("description") or "")[:200]}) for i, x in ips.items()]
        keep += [("site", "site:%d" % i, x["name"], {"region": _name(x.get("region")), "address": safe_note(x.get("physical_address") or "")[:300], "status": _label(x.get("status")), "text": safe_note(x.get("description") or "")[:300]}) for i, x in sites.items()]
        keep += [("region", "region:%d" % i, x["name"], {"above": _name(x.get("parent")), "text": safe_note(x.get("description") or "")[:300]}) for i, x in regions.items()]
        keep += [("tenant", "tenant:%d" % i, x["name"], {"group": _name(x.get("group")), "text": safe_note(x.get("description") or "")[:300]}) for i, x in tenants.items()]
        keep += [("role", "role:%d" % i, x["name"], {"text": safe_note(x.get("description") or "")[:300]}) for i, x in roles.items()]
        keep += [("type", "type:%d" % i, x["model"], {"maker": _name(x.get("manufacturer"))}) for i, x in types.items()]
        keep += [("path", "path:%d-%d" % ends, "", x) for ends, x in self.cables(paths).items()]
        if only:                                           # what the choice leaves out is documented all the same
            for kind in ("device", "vm"):
                keep += [("other", "%s:%d" % (kind, i), x.get("name") or "", {}) for i, x in self.pages(kind, [("brief", "true")], 1000).items() if "%s:%d" % (kind, i) not in known and x.get("name")]
        db.write(("DELETE FROM remote WHERE service = 'netbox' AND kind != 'nic'", ()), *[("INSERT OR REPLACE INTO remote VALUES ('netbox', ?, ?, ?, ?, ?)", (kind, ref, safe_note(name or "")[:300], json.dumps(data), now)) for kind, ref, name, data in keep])
        if not only and len(there) < MANY:
            db.write(("DELETE FROM link WHERE service = 'netbox' AND ref NOT IN (SELECT ref FROM remote WHERE service = 'netbox' AND kind = 'record')", ()))
        unify.join(self.links, "netbox", self.things(), now)
        self.read_ports(now)
        found = self.compare(now) if s["compare"] else self.drop()
        return {"version": version, "devices": len(there), "vms": len(vms), "addresses": len(ips), "sites": len(sites), "linked": len(unify.linked(self.links, "netbox")[0]), "open": found, "hidden": self.hidden, "chosen": bool(only), "cut": max(len(there), len(vms), len(ips)) >= MANY}

    @staticmethod
    def cables(nics):
        """{(interface, interface): what is written about it} for two interfaces that are connected, however many patch panels are in between. From NetBox's own search for the way."""
        out = {}
        for i, x in nics.items():
            for e in x.get("connected_endpoints") or []:
                here, there = x.get("device") or {}, e.get("device") if isinstance(e, dict) else None
                if not isinstance(there, dict) or not isinstance(there.get("id"), int) or not isinstance(e.get("id"), int) or not isinstance(here.get("id"), int):
                    continue                               # a provider's line or a socket for power
                out.setdefault((min(i, e["id"]), max(i, e["id"])), {"a": "device:%d" % here["id"], "port": safe_note(x.get("name") or "")[:60], "b": "device:%d" % there["id"], "far": safe_note(e.get("name") or "")[:60],
                                                                    "speed": nic_speed(x), "label": safe_note((x.get("cable") or {}).get("label") or "")[:80]})
        return out

    @staticmethod
    def owner(x):
        """Which device or virtual machine an address belongs to: "device:12", or ""."""
        a, kind = x.get("assigned_object") or {}, x.get("assigned_object_type")
        key = {"dcim.interface": "device", "virtualization.vminterface": "vm"}.get(kind)
        got = key and (a.get("device") if key == "device" else a.get("virtual_machine"))
        return "%s:%d" % (key, got["id"]) if isinstance(got, dict) and isinstance(got.get("id"), int) else ""

    @staticmethod
    def owner_name(x):
        a = x.get("assigned_object") or {}
        return safe_note(_name(a.get("device") or a.get("virtual_machine")))[:200]

    @staticmethod
    def record(kind, x):
        """A device or a virtual machine as NetMedic keeps it."""
        t = x.get("device_type") or {}
        words = lambda v, n=200: safe_note(str(v or ""))[:n]
        return {"ref": "%s:%d" % (kind, x["id"]), "kind": kind, "name": words(x.get("name") or x.get("display")), "address": unify.plain_ip((x.get("primary_ip4") or x.get("primary_ip") or {}).get("address", "")), "addresses": [], "macs": [], "status": _value(x.get("status")), "state": _label(x.get("status")),
                "site": _name(x.get("site")), "site_id": (x.get("site") or {}).get("id"), "room": _name(x.get("location")), "rack": _name(x.get("rack")), "position": x.get("position"), "face": _label(x.get("face")), "department": _name(x.get("tenant")), "role": _name(x.get("role")), "maker": _name(t.get("manufacturer")), "model": words(t.get("model")),
                "serial": words(x.get("serial")), "asset": words(x.get("asset_tag")), "platform": _name(x.get("platform")), "host": "device:%d" % x["device"]["id"] if kind == "vm" and isinstance(x.get("device"), dict) and x["device"].get("id") else None, "cluster": _name(x.get("cluster")), "cpus": x.get("vcpus"), "memory": x.get("memory"), "tags": [_name(t) for t in x.get("tags") or []][:20], "text": words(x.get("description"), 300), "changed": str(x.get("last_updated") or "")[:19]}

    def read_ports(self, now):
        """The interfaces of those devices whose ports NetMedic reads as well."""
        ports, whose = self.links.ports, unify.linked(self.links, "netbox")[1]
        wanted = [whose[d].split(":")[1] for d in (ports.setups() if ports and ports.on else {}) if whose.get(d, "").startswith("device:")]
        found = {}
        for i in range(0, len(wanted), 40):
            found.update(self.pages("nic", [("device_id", n) for n in wanted[i:i + 40]], 250))
        steps = []
        for i, x in found.items():
            ends = [e for e in (x.get("connected_endpoints") or x.get("link_peers") or []) if isinstance(e, dict)]
            far = ", ".join(" ".join(p for p in (_name(e.get("device")), e.get("name") or e.get("display") or "") if p) for e in ends)[:200]
            steps.append(("INSERT OR REPLACE INTO remote VALUES ('netbox', 'nic', ?, ?, ?, ?)", ("nic:%d" % i, x.get("name") or "", json.dumps({"device": "device:%d" % x["device"]["id"], "label": safe_note(x.get("label") or "")[:100], "text": safe_note(x.get("description") or "")[:200], "type": _label(x.get("type")), "on": x.get("enabled") is not False,
                          "vlan": _vlan(x.get("untagged_vlan")), "vlans": [_vlan(v) for v in x.get("tagged_vlans") or []][:100], "far": safe_note(far)}), now)))
        self.links.db.write(("DELETE FROM remote WHERE service = 'netbox' AND kind = 'nic'", ()), *steps)

    # --- what was read

    def rows(self, kind):
        return self.links.db.all("SELECT ref, name, data FROM remote WHERE service = 'netbox' AND kind = ? ORDER BY name COLLATE NOCASE", kind)

    def records(self):
        return {r["ref"]: unify.stored_json(r["data"]) for r in self.rows("record")}

    def thing(self, r):
        return {"ref": r["ref"], "name": r["name"], "names": [r["name"]], "addresses": r["addresses"], "macs": r["macs"], "address": r["address"], "about": ", ".join(x for x in (r["role"], r["site"], " ".join((r["maker"], r["model"])).strip()) if x), "off": r["status"] in ("offline", "decommissioning", "planned", "inventory"),
                "location": r["site"], "department": r["department"], "category": unify.category(r["role"], r["model"], r["platform"], r["name"]) if r["kind"] == "device" else "server"}

    def things(self):
        return [self.thing(r) for r in self.records().values()]

    def link(self, ref):
        kind, _, n = ref.partition(":")
        return "%s/%s/%s/" % (self.set["url"], PLACES[kind], n) if kind in PLACES else ""

    def nic_of(self, ref):
        """{name of a port as NetMedic writes it: the interface in NetBox} of one device."""
        out = {}
        for r in self.rows("nic"):
            d = unify.stored_json(r["data"])
            if d.get("device") == ref:
                out[port_key(r["name"])] = dict(d, name=r["name"], link=self.link(r["ref"]))
        return out

    # --- comparing

    def drop(self):
        self.links.db.write(("DELETE FROM finding WHERE state = 'open'", ()))
        return 0

    def compare(self, now):
        """Look for differences, and note what is new and what is gone. Changes neither side. Returns how many are open."""
        db, store, s = self.links.db, self.links.monitor.store, self.set
        if not store:
            return 0
        records, (joined, by_device) = self.records(), unify.linked(self.links, "netbox")
        there = {d["id"]: d for d in store.all("SELECT * FROM device WHERE state != 'ignored' ORDER BY id")}
        serials = {a["device"]: (unify.stored_json(a["state"]).get("hardware") or {}).get("serial") for a in db.all("SELECT device, state FROM agent")}
        found = {}

        def add(kind, field, device, ref, name, ours, theirs, text, *about):
            key = hashlib.sha256("|".join(str(x) for x in (kind, field, device or "", ref or "") + about).encode()).hexdigest()[:12]
            found[key] = (kind, device, ref, name[:200], field, safe_note(str(ours or ""))[:500], safe_note(str(theirs or ""))[:500], safe_note(text)[:1000])

        for ref, device in joined.items():
            d, r = there.get(device), records.get(ref)
            if d and r:
                for field, ours, theirs, text in self.differences(d, r, serials.get(device), now):
                    add("outdated" if ours.startswith("not seen") else "differs", field, device, ref, d["name"], ours, theirs, text)
        self._alone(there, records, joined, by_device, now, add)
        self._conflicts(there, records, joined, by_device, add)
        have, steps = {r["key"]: r for r in db.all("SELECT * FROM finding")}, []
        for key, x in found.items():
            old = have.get(key)
            if not old:
                steps.append(("INSERT INTO finding (key, kind, device, ref, name, field, ours, theirs, text, state, first, last) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)", (key,) + x + (now, now)))
            else:
                again = old["state"] == "solved" or old["state"] == "done" and (old["decided"] or 0) < now or old["state"] == "rejected" and (old["ours"], old["theirs"]) != (x[5], x[6])          # what somebody left as it is stays so until it changes
                steps.append(("UPDATE finding SET name = ?, ours = ?, theirs = ?, text = ?, last = ?%s WHERE key = ?" % (", state = 'open', decided = NULL, decided_by = NULL, result = NULL" if again else ""), (x[3], x[5], x[6], x[7], now, key)))
        steps += [("UPDATE finding SET state = 'solved', decided = ? WHERE key = ?", (now, k)) for k, r in have.items() if k not in found and r["state"] in ("open", "rejected")]
        if steps:
            db.write(*steps)
        return db.one("SELECT count(*) AS n FROM finding WHERE state = 'open'")["n"]

    def differences(self, d, r, serial, now):
        """[(field, ours, theirs, sentence)] of a device and its entry."""
        out, chosen, ip = [], self.set["fields"], unify.plain_ip(d["address"]) or unify.plain_ip(d["ip"])
        if "name" in chosen and not unify.names_of(d["name"], d["address"]) & unify.names_of(r["name"]):
            out.append(("name", d["name"], r["name"], "The device has another name in NetBox."))
        if "address" in chosen and ip and ip not in r["addresses"]:
            out.append(("address", ip, r["address"], "NetMedic reaches the device at %s, but %s." % (ip, "NetBox says %s" % r["address"] if r["address"] else "NetBox has no address for it")))
        elif "address" in chosen and not ip and not d["address"] and r["address"]:
            out.append(("address", "", r["address"], "NetMedic has no address for this device, so it cannot look whether it is there."))
        if "location" in chosen and r["site"] and not same_place(d["location"], r):
            out.append(("location", d["location"], r["site"], "The device is at another place in NetBox." if d["location"] else "NetBox knows where the device is."))
        if "department" in chosen and r["department"] and not same(d["department"], r["department"]):
            out.append(("department", d["department"], r["department"], "The device belongs to another department in NetBox." if d["department"] else "NetBox knows to whom the device belongs."))
        if "serial" in chosen and serial and not same(serial, r["serial"]):
            out.append(("serial", serial, r["serial"], "The device itself reports another serial number. Perhaps it was replaced." if r["serial"] else "The device reports its serial number, and NetBox does not have it."))
        if "status" in chosen and d["state"] == "known":
            seen = d["last"] or 0
            if r["status"] == "active" and d["checked"] and now - d["checked"] < 2 * SEEN and d["checked"] - (seen or d["created"]) > self.set["silent"] * SEEN:
                since = day(seen or d["created"])
                out.append(("status", "not seen since %s" % since, r["state"], "NetBox calls it active, but NetMedic has not seen the device since %s. Perhaps it no longer exists." % since))
            elif r["status"] in ("offline", "decommissioning") and seen > now - SEEN:
                out.append(("status", "in use", r["state"], "The device answers, but NetBox calls it %s." % r["state"].lower()))
        return out

    def _alone(self, there, records, joined, by_device, now, add):
        """Devices without an entry, and entries without a device."""
        lonely = {k: d for k, d in there.items() if k not in by_device and (d["state"] == "known" or (d["last"] or 0) > now - self.set["silent"] * SEEN)}
        free = [self.thing(r) for ref, r in records.items() if ref not in joined]
        _, unclear = unify.match(free, [d for d in lonely.values() if d["state"] == "known"])
        maybe = {}
        for ref, ids in unclear.items():
            for i in ids:
                maybe.setdefault(i, []).append(ref)
        outside = set().union(*[unify.names_of(r["name"]) for r in self.rows("other")] or [set()])
        taken = {r["name"]: unify.stored_json(r["data"]) for r in self.rows("ip")}
        glpi = self.links.services.get("glpi")
        assets, known = (glpi.assets(), unify.linked(self.links, "glpi")[1]) if glpi and glpi.on else ({}, {})
        for k, d in lonely.items():
            if d["category"] in self.set["skip"]:
                continue
            a = assets.get(known.get(k))
            also = " GLPI knows it as %s." % a["host"] if a else ""
            ip = unify.plain_ip(d["address"]) or unify.plain_ip(d["ip"])
            if k in maybe:
                add("unclear", "", k, None, d["name"], d["name"], ", ".join(records[r]["name"] for r in maybe[k][:5]), "More than one entry fits, or one entry fits more than one device. Choose which belong together.")
            elif unify.names_of(d["name"], d["address"]) & outside or ip and (taken.get(ip, {}).get("owner") or "") and taken[ip]["owner"] not in records:
                continue                                   # NetBox knows it; only the settings leave it out
            elif d["state"] == "known":
                add("undocumented", "", k, None, d["name"], ip or d["address"] or d["mac"] or "", "", "NetMedic knows this device, but NetBox has no entry for it." + also)
            else:
                add("undocumented", "", k, None, d["name"], ip or d["mac"] or "", "", "A scan has found this device. Nobody has given it a name yet, and NetBox has no entry for it." + also)
        for ref, r in records.items():
            if ref not in joined and ref not in unclear and r["status"] == "active" and r["address"]:
                add("missing", "", None, ref, r["name"], "", r["address"], "NetBox calls it active, but it is not in the list of devices, so NetMedic does not look after it.")

    def _conflicts(self, there, records, joined, by_device, add):
        """Addresses that two devices claim. Only for review: which one is right shows on site."""
        by_ip, users, all_of = {}, {}, {}
        for r in self.rows("ip"):
            d = unify.stored_json(r["data"])
            if d["status"] != "deprecated" and d["role"] not in SHARED:
                by_ip.setdefault((r["name"], d["vrf"]), []).append(dict(d, ref=r["ref"]))
                all_of.setdefault(r["name"], []).append(d)
        for k, d in there.items():
            ip = unify.plain_ip(d["address"]) or unify.plain_ip(d["ip"])
            if ip:
                users.setdefault(ip, []).append(k)
        for (ip, vrf), rows in by_ip.items():
            if len(rows) > 1:
                add("conflict", "address", None, rows[0]["ref"], ip, "", ", ".join(x["owner_name"] or "nobody" for x in rows), "NetBox has this address %d times%s." % (len(rows), " in the VRF " + vrf if vrf else ""), ip, vrf, "twice")
        for ip, ids in users.items():
            if len(ids) > 1:
                add("conflict", "address", ids[0], None, ip, ", ".join(there[i]["name"] for i in ids), "", "NetMedic has %d devices with this address. Perhaps one of them is entered twice." % len(ids), ip, "", "here")
            owners = [x for x in all_of.get(ip, []) if x["owner"]]
            for i in ids:
                mine = by_device.get(i)
                other = [x for x in owners if x["owner"] != mine and (mine or joined.get(x["owner"]) not in (None, i))]
                if other and not any(x["owner"] == mine for x in owners):
                    add("conflict", "address", i, other[0]["owner"], ip, there[i]["name"], ", ".join(x["owner_name"] for x in other), "%s uses this address, but NetBox gives it to %s." % (there[i]["name"], other[0]["owner_name"]), ip, "", "other")

    # --- what the pages show

    def search(self, q="", kind="", state="open", device=None, page=0, now=None, most=PAGE):
        db, where, values = self.links.db, ["1"], []
        for cond, v in (("kind = ?", kind), ("state = ?", state), ("device = ?", device)):
            if v:
                where.append(cond)
                values.append(v)
        if q:
            like = "%" + re.sub(r"([\\%_])", r"\\\1", q[:200]) + "%"
            where.append("(name LIKE ? ESCAPE '\\' OR ours LIKE ? ESCAPE '\\' OR theirs LIKE ? ESCAPE '\\')")
            values += [like] * 3
        cond = " AND ".join(where)
        total = db.one("SELECT count(*) AS n FROM finding WHERE " + cond, *values)["n"]
        order = "CASE kind %s END" % " ".join("WHEN '%s' THEN %d" % (k, i) for i, k in enumerate(("conflict", "differs", "outdated", "undocumented", "unclear", "missing")))
        rows = [self.shown(r) for r in db.all("SELECT * FROM finding WHERE %s ORDER BY %s, name COLLATE NOCASE, field LIMIT ? OFFSET ?" % (cond, order), *(values + [most, page * most]))]
        return {"now": now or time.time(), "findings": rows, "total": total, "page": page, "pages": (total + most - 1) // most, "kinds": KINDS, "stages": STAGES, "counts": {r["kind"]: r["n"] for r in db.all("SELECT kind, count(*) AS n FROM finding WHERE state = 'open' GROUP BY kind")}, "state": self.state(), "writes": self.set["write"], "compares": self.set["compare"]}

    def shown(self, r):
        return {"id": r["key"], "kind": r["kind"], "title": dict(KINDS).get(r["kind"], ""), "field": WORDS.get(r["field"], ""), "device": r["device"], "ref": r["ref"], "name": r["name"], "ours": r["ours"], "theirs": r["theirs"], "text": r["text"], "state": r["state"], "stage": dict(STAGES).get(r["state"], ""), "first": r["first"], "last": r["last"],
                "decided": r["decided"], "by": r["decided_by"], "result": r["result"], "link": self.link(r["ref"]) if r["ref"] else ""}

    def export(self, **more):
        """The differences as CSV. A text that a spreadsheet would take for a formula gets an apostrophe in front."""
        out = io.StringIO()
        w = csv.writer(out, lineterminator="\r\n")
        w.writerow(["kind", "name", "field", "NetMedic", "NetBox", "explanation", "state", "found", "decided", "by", "result", "link"])
        stamp = lambda t: time.strftime("%Y-%m-%d %H:%M", time.localtime(t)) if t else ""
        for r in self.search(most=100000, **more)["findings"]:
            row = [r["title"], r["name"], r["field"], r["ours"], r["theirs"], r["text"], r["stage"], stamp(r["first"]), stamp(r["decided"]), r["by"] or "", r["result"] or "", r["link"]]
            w.writerow(["'" + c if c[:1] in ("=", "+", "-", "@", "\t") else c for c in row])
        return "\ufeff" + out.getvalue()

    def inventory(self, kind="record", q="", page=0, now=None):
        """What was read, for looking something up."""
        if kind not in ("record", "ip", "site", "region", "tenant", "role"):
            raise UserError("bad request")
        db, joined = self.links.db, unify.linked(self.links, "netbox")[0]
        names = {d["id"]: d["name"] for d in self.links.monitor.store.all("SELECT id, name FROM device")}
        like = "%" + re.sub(r"([\\%_])", r"\\\1", q[:200]) + "%"
        cond = "service = 'netbox' AND kind = ? AND (name LIKE ? ESCAPE '\\' OR data LIKE ? ESCAPE '\\')"
        total = db.one("SELECT count(*) AS n FROM remote WHERE " + cond, kind, like, like)["n"]
        rows = []
        for r in db.all("SELECT ref, name, data FROM remote WHERE %s ORDER BY name COLLATE NOCASE LIMIT ? OFFSET ?" % cond, kind, like, like, PAGE, page * PAGE):
            d = unify.stored_json(r["data"])
            device = joined.get(d.get("owner") if kind == "ip" else r["ref"])
            rows.append(dict(d, ref=r["ref"], name=r["name"], link=self.link(r["ref"]), device=device if device in names else None, device_name=names.get(device)))
        return {"now": now or time.time(), "kind": kind, "rows": rows, "total": total, "page": page, "pages": (total + PAGE - 1) // PAGE, "counts": {r["kind"]: r["n"] for r in db.all("SELECT kind, count(*) AS n FROM remote WHERE service = 'netbox' GROUP BY kind")}, "state": self.state()}

    def pair(self, d, r, hardware=None):
        """Both sides next to each other: [[label, NetMedic, NetBox, is it the same or None if only one side knows it]]. hardware: what the device says about itself over SNMP."""
        hardware = hardware or {}
        serial = hardware.get("serial")
        ip, kinds = unify.plain_ip(d["address"]) or unify.plain_ip(d["ip"]) if d else "", dict(devices.CATEGORIES)
        rows = [("Name", d and d["name"], r and r["name"], d and r and bool(unify.names_of(d["name"], d["address"]) & unify.names_of(r["name"]))),
                ("Address", d and (ip or d["address"]), r and r["address"], d and r and (ip in r["addresses"] if ip else None)), ("Hardware address", d and d["mac"], r and ", ".join(r["macs"][:4]), d and r and (d["mac"] in r["macs"] if d["mac"] and r["macs"] else None)),
                ("Kind", d and kinds.get(d["category"]), r and r["role"], None), ("Location", d and d["location"], r and ", ".join(x for x in (r["site"], r["room"]) if x), d and r and (same_place(d["location"], r) if r["site"] else None)),
                ("Department", d and d["department"], r and r["department"], d and r and (same(d["department"], r["department"]) if r["department"] else None)), ("Serial number", serial, r and r["serial"], same(serial, r["serial"]) if serial and r else None),
                ("Manufacturer and model", " ".join(str(hardware.get(k) or "") for k in ("maker", "model")).strip(), r and " ".join((r["maker"], r["model"])).strip(), None), ("State", d and ("last seen " + day(d["last"]) if d["last"] else "never seen"), r and r["state"], None)]
        return [[label, a or "", b or "", ok if (a or "") or (b or "") else None] for label, a, b, ok in rows if a or b]

    def one(self, key):
        f = self.links.db.one("SELECT * FROM finding WHERE key = ?", key) if self.links.used() else None
        if not f:
            raise UserError("that difference no longer exists")
        return f

    def both(self, f):
        """(the device, its entry) that a difference is about; each may be None."""
        d = self.links.monitor.store.one("SELECT * FROM device WHERE id = ?", f["device"]) if f["device"] else None
        r = self.links.db.one("SELECT data FROM remote WHERE service = 'netbox' AND kind = 'record' AND ref = ?", f["ref"] or "")
        return d, unify.stored_json(r["data"]) if r else None

    def detail(self, key, may=False):
        """One difference with both sides, and what can be done about it."""
        f = self.one(key)
        d, r = self.both(f)
        a = self.links.db.one("SELECT state FROM agent WHERE device = ?", f["device"]) if f["device"] else None
        out = {"now": time.time(), "finding": self.shown(f), "sides": self.pair(d, r, unify.stored_json(a["state"]).get("hardware") if a else None) if d or r else [], "device": {"id": d["id"], "name": d["name"], "state": d["state"]} if d else None, "record": {"ref": r["ref"], "name": r["name"], "link": self.link(r["ref"])} if r else None, "options": [], "may": may, "writes": self.set["write"]}
        if f["state"] in ("open", "rejected"):
            out["options"] = self.options(f, d, r)
        return out

    def options(self, f, d, r):
        """[{"do", "label", "text", "steps": [[what, before, after]]}]: what somebody can decide. The first is what NetMedic would do."""
        out, field, label = [], f["field"], WORDS.get(f["field"], "")
        if f["kind"] in ("differs", "outdated") and d and r:
            after = {"status": "Active" if f["ours"] == "in use" else "Offline"}.get(field, f["ours"])
            write = {"do": "write", "label": "Correct NetBox", "text": "NetBox gets what NetMedic has found.", "steps": [[label, f["theirs"], after]]}
            take = {"do": "take", "label": "Take over from NetBox", "text": "Only the list of devices in NetMedic changes.", "steps": [[label, f["ours"], f["theirs"]]]}
            can_take = field in ("name", "address", "location", "department") and f["theirs"]
            can_write = self.set["write"] and f["ours"]
            measured = field in ("address", "serial", "status")
            out = [x for x, ok in ((write, can_write and measured), (take, can_take), (write, can_write and not measured)) if ok]
        elif f["kind"] == "undocumented" and d and d["state"] == "known" and self.set["write"]:
            out = [{"do": "create", "label": "Enter it in NetBox", "text": "NetBox gets a new entry for this device.", "steps": [], "form": self.form(d)}]
        elif f["kind"] == "missing" and r:
            t = self.thing(r)
            out = [{"do": "import", "label": "Take it over into NetMedic", "text": "The list of devices gets a new one.", "steps": [["Name", "", t["name"][:60]], ["Address", "", t["address"]], ["Location", "", t["location"]], ["Department", "", t["department"]]]}]
        elif f["kind"] == "unclear" and d:
            free = [x for x in self.records().values() if x["ref"] not in unify.linked(self.links, "netbox")[0]]
            fits = unify.match([self.thing(x) for x in free], [d])
            out = [{"do": "link", "label": "Join them", "text": "Nothing changes on either side. NetMedic only remembers that they belong together.", "steps": [], "choices": [[x["ref"], "%s (%s)" % (x["name"], x["address"] or x["site"] or "no address")] for x in free if x["ref"] in fits[0] or x["ref"] in fits[1]][:50]}]
        return out

    def form(self, d):
        """What a new entry needs, filled in as far as NetMedic can."""
        pick = lambda kind, words: [[r["ref"].split(":")[1], words(r)] for r in self.rows(kind)]
        roles, sites, tenants = pick("role", lambda r: r["name"]), pick("site", lambda r: r["name"]), pick("tenant", lambda r: r["name"])
        types = [[r["ref"].split(":")[1], " ".join((unify.stored_json(r["data"]).get("maker", ""), r["name"])).strip()] for r in self.rows("type")]
        fits = lambda rows, test: next((k for k, t in rows if test(t)), "")
        return {"name": d["name"], "address": unify.plain_ip(d["address"]) or unify.plain_ip(d["ip"]), "types": types, "roles": roles, "sites": sites, "tenants": tenants, "site": fits(sites, lambda t: same_place(d["location"], {"site": t, "room": ""}) if d["location"] else False), "tenant": fits(tenants, lambda t: same(t, d["department"])), "role": fits(roles, lambda t: unify.category(t) == d["category"] != "other")}

    # --- deciding

    def decide(self, who, key, body, now=None):
        """Somebody with the permission has seen both sides and decides. body: {"do": …} and what it needs."""
        now, f = now or time.time(), self.one(key)
        do = body.get("do") if isinstance(body, dict) else None
        needs = {"reject": set(), "reopen": set(), "take": set(), "write": set(), "import": set(), "link": {"ref"}, "create": {"name", "type", "role", "site", "tenant", "address", "interface", "serial"}}.get(do)
        if needs is None or set(body) - needs - {"do"}:
            raise UserError("bad request")
        with self.lock:
            f = self.one(key)
            if do == "reopen":
                if f["state"] != "rejected":
                    raise UserError("that difference was not left as it is")
                self.links.db.write(("UPDATE finding SET state = 'open', decided = NULL, decided_by = NULL, result = NULL WHERE key = ?", (key,)))
                return
            if f["state"] not in ("open", "rejected"):
                raise UserError("somebody has decided this already")
            d, r = self.both(f)
            if do == "reject":
                self._decided(key, who, "Left as it is", now, "rejected")
                self.links.audit("data", "Difference to NetBox left as it is", who, "%s, %s" % (f["name"], WORDS.get(f["field"], dict(KINDS)[f["kind"]])))
                return
            if do not in [o["do"] for o in self.options(f, d, r)]:
                raise UserError("that is not possible here; look at the difference again")
            result = getattr(self, "_" + do)(who, f, d, r, body, now)
            self._decided(key, who, result, now)
        self.links.hurry(self)

    def _decided(self, key, who, result, now, state="done"):
        self.links.db.write(("UPDATE finding SET state = ?, decided = ?, decided_by = ?, result = ? WHERE key = ?", (state, now, who, result[:500], key)))

    def _take(self, who, f, d, r, body, now):
        """Change the device in NetMedic to what NetBox says."""
        store, field = self.links.monitor.store, f["field"]
        have = {"name": d["name"], "address": unify.plain_ip(d["address"]) or unify.plain_ip(d["ip"]) or d["address"], "location": d["location"], "department": d["department"]}[field]
        if have != f["ours"]:
            raise UserError("the device was changed in the meantime; look again")
        limit = {"name": 60, "location": 60, "department": 60}.get(field, 253)
        data = {k: d[k] for k in devices.FIELDS}
        data.update(important=bool(d["important"]), tell=bool(d["tell"]), schedule=devices.schedule_of(d), **{field: f["theirs"][:limit]})
        devices.save(store, data, d["id"])
        self.links.db.note(now, "netbox", who, "Taken over into NetMedic", "%s: %s" % (d["name"], WORDS[field]), f["ours"], f["theirs"])
        self.links.audit("data", "Taken over from NetBox", who, "%s, %s: %s" % (d["name"], WORDS[field], f["theirs"]))
        return "NetMedic took over %s from NetBox" % (f["theirs"] or "nothing")

    def _import(self, who, f, d, r, body, now):
        rows = unify.plan(self.links, "netbox", [self.thing(r)])["rows"]
        out = unify.bring(self.links, "netbox", "NetBox", who, rows, {"rows": [{"ref": r["ref"], "device": rows[0].get("device")}]}, now)
        if out["skipped"]:
            raise UserError(out["skipped"][0])
        return "Taken over into the list of devices"

    def _link(self, who, f, d, r, body, now):
        if not isinstance(body.get("ref"), str) or body["ref"] not in self.records():
            raise UserError("choose the entry that belongs to the device")
        unify.choose(self.links, "netbox", body["ref"], d["id"], now)
        return "Joined by hand"

    # --- writing. Always one entry, with the token for it, and only when somebody has confirmed it.

    def _change(self, who, what, target, method, path, data, before, after, now, match=None):
        """One request that changes NetBox, and its line in the list of changes, whether it worked or not."""
        s = self.set
        if not (self.on and s["write"] and s["write_token"]):
            raise UserError("corrections in NetBox are turned off")
        if self._can_say:
            data = dict(data, changelog_message="NetMedic: %s" % who[:100])
        try:
            answer = self.call(method, path, data=data, token=s["write_token"], match=match)[0]
        except UserError as e:
            self.links.db.note(now, "netbox", who, what, target, before, after, False, without(e, s["token"], s["write_token"]))
            self.links.audit("data", what + " (failed)", who, target)
            raise
        self.links.db.note(now, "netbox", who, what, target, before, after)
        self.links.audit("data", what, who, "%s: %s" % (target, after if isinstance(after, str) else ", ".join("%s %s" % x for x in sorted(after.items()))))
        return answer

    @property
    def _can_say(self):
        """Can the reason be written into the history of NetBox? Since 4.4."""
        r = self.links.db.one("SELECT info FROM service WHERE name = 'netbox'")
        return number(unify.stored_json(r["info"] if r else None).get("version")) >= (4, 4)

    def _fresh(self, ref):
        """The entry as it is in NetBox at this moment: (the entry, as NetMedic keeps it, its mark or None)."""
        kind, n = ref.split(":")
        x, headers = self.call("GET", "%s/%s" % (PLACES[kind], n), token=self.set["write_token"])
        return x, self.record(kind, x), headers.get("ETag")

    def _write(self, who, f, d, r, body, now):
        """Correct one field of one entry."""
        raw, fresh, mark = self._fresh(f["ref"])
        field, kind, n = f["field"], *f["ref"].split(":")
        have = {"name": fresh["name"], "serial": fresh["serial"], "status": fresh["state"], "location": fresh["site"], "department": fresh["department"], "address": fresh["address"]}[field]
        if have != f["theirs"]:
            raise UserError("this entry was changed in NetBox in the meantime; synchronize and look again")
        if field == "address":
            return self._write_address(who, f, raw, fresh, now)
        after = f["ours"]
        if field == "status":
            data = {"status": "active" if f["ours"] == "in use" else "offline"}
            after = dict(STATES)[data["status"]]
        elif field in ("location", "department"):
            what = "site" if field == "location" else "tenant"
            found = [x["ref"].split(":")[1] for x in self.rows(what) if same(x["name"], f["ours"])]
            if len(found) != 1:
                raise UserError("NetBox has no %s called %s; make it there first" % (what, f["ours"]))
            data = {what: int(found[0])}
        else:
            data = {field: f["ours"]}
        self._change(who, "Entry corrected in NetBox", "%s: %s" % (fresh["name"], WORDS[field]), "PATCH", "%s/%s" % (PLACES[kind], n), data, f["theirs"], after, now, mark)
        return "NetBox now says %s" % after

    def _give(self, who, ip, near, owner, nic, now):
        """Give an address to an interface. Returns its number. near: the old address with its length, for the size of the network."""
        path, kind = PLACES["ip"], "virtualization.vminterface" if owner.startswith("vm:") else "dcim.interface"
        there = [x for x in self.call("GET", path, [("address", ip), ("limit", 50)], token=self.set["write_token"])[0].get("results", []) if not x.get("vrf")]
        for x in there:
            if self.owner(x) == owner:
                return x["id"]
        if any(x.get("assigned_object_id") for x in there):
            raise UserError("NetBox gives the address %s to %s; solve this conflict there first" % (ip, next(self.owner_name(x) or "something else" for x in there if x.get("assigned_object_id"))))
        to = {"assigned_object_type": kind, "assigned_object_id": nic}
        if there:
            return self._change(who, "Address assigned in NetBox", ip, "PATCH", "%s/%d" % (path, there[0]["id"]), to, "not assigned", owner, now)["id"]
        return self._change(who, "Address entered in NetBox", ip, "POST", path, dict(to, address="%s/%d" % (ip, self._length(ip, near)), status="active"), None, owner, now)["id"]

    def _length(self, ip, near):
        """The size of the network that an address is in: from the prefixes of NetBox, or as the old address had it."""
        a = ipaddress.ip_address(ip)
        try:
            found = [ipaddress.ip_network(x["prefix"]).prefixlen for x in self.call("GET", "ipam/prefixes", [("contains", ip), ("limit", 50)], token=self.set["write_token"])[0].get("results", []) if x.get("prefix")]
        except Refused:
            found = []
        if found:
            return max(found)
        try:
            net = ipaddress.ip_interface(near).network
            return net.prefixlen if a in net else a.max_prefixlen
        except ValueError:
            return a.max_prefixlen

    def _write_address(self, who, f, raw, fresh, now):
        """Give the entry another main address. The old address stays in NetBox and at its interface; somebody can remove it there."""
        kind, n = f["ref"].split(":")
        old = raw.get("primary_ip4") or raw.get("primary_ip") or {}
        token, nic = self.set["write_token"], None
        if old.get("id"):
            nic = self.call("GET", "%s/%d" % (PLACES["ip"], old["id"]), token=token)[0].get("assigned_object_id")
        if not nic:
            path = PLACES["nic"] if kind == "device" else "virtualization/interfaces"
            faces = self.call("GET", path, [("device_id" if kind == "device" else "virtual_machine_id", n), ("limit", 2)], token=token)[0].get("results", [])
            if len(faces) != 1:
                raise UserError("NetBox has %s for this device, so NetMedic cannot know which one has the address; enter it there" % ("no interface" if not faces else "more than one interface"))
            nic = faces[0]["id"]
        number_ = self._give(who, f["ours"], old.get("address") or "", f["ref"], nic, now)
        _, again, mark = self._fresh(f["ref"])
        if again["address"] != fresh["address"]:
            raise UserError("this entry was changed in NetBox in the meantime; synchronize and look again")
        self._change(who, "Entry corrected in NetBox", "%s: Address" % fresh["name"], "PATCH", "%s/%s" % (PLACES[kind], n), {"primary_ip6" if ":" in f["ours"] else "primary_ip4": number_}, f["theirs"], f["ours"], now, mark)
        return "NetBox now says %s%s" % (f["ours"], "; the old address %s is still at the interface" % f["theirs"] if f["theirs"] else "")

    def _create(self, who, f, d, r, body, now):
        """A new entry for a device that is not in NetBox."""
        token, known = self.set["write_token"], {k: {x["ref"].split(":")[1] for x in self.rows(k)} for k in ("type", "role", "site", "tenant")}
        text = lambda k, n: body.get(k, "").strip()[:n] if isinstance(body.get(k, ""), str) else ""
        name = text("name", 64)
        if not name or re.search(r"[\x00-\x1f\x7f]", name + text("serial", 50) + text("interface", 64)):
            raise UserError("the entry needs a name")
        for k, words in (("type", "device type"), ("role", "role"), ("site", "site")):
            if body.get(k) not in known[k]:
                raise UserError("choose the %s" % words)
        if body.get("tenant") and body["tenant"] not in known["tenant"]:
            raise UserError("choose the tenant from the list")
        ip = unify.plain_ip(text("address", 60))
        if body.get("address") and not ip:
            raise UserError("that is not an IP address")
        for kind in ("device", "vm"):
            twins = self.call("GET", PLACES[kind], [("name__ie", name), ("limit", 1)], token=token)[0].get("results") or []
            if twins:
                raise UserError("NetBox already has an entry called %s" % twins[0].get("name"))
        if ip:
            taken = [x for x in self.call("GET", PLACES["ip"], [("address", ip), ("limit", 50)], token=token)[0].get("results", []) if x.get("assigned_object_id") and not x.get("vrf")]
            if taken:
                raise UserError("NetBox gives the address %s to %s" % (ip, self.owner_name(taken[0]) or "something else"))
        data = {"name": name, "device_type": int(body["type"]), "role": int(body["role"]), "site": int(body["site"]), "status": "active"}
        if body.get("tenant"):
            data["tenant"] = int(body["tenant"])
        if text("serial", 50):
            data["serial"] = text("serial", 50)
        x = self._change(who, "Device entered in NetBox", name, "POST", PLACES["device"], data, None, data, now)
        ref = "device:%d" % x["id"]
        self.links.db.write(("INSERT OR REPLACE INTO remote VALUES ('netbox', 'record', ?, ?, ?, ?)", (ref, name, json.dumps(self.record("device", x)), now)))
        unify.choose(self.links, "netbox", ref, d["id"], now)
        if ip:
            try:
                nic = self._change(who, "Interface entered in NetBox", name, "POST", PLACES["nic"], {"device": x["id"], "name": text("interface", 64) or "Management", "type": "other"}, None, text("interface", 64) or "Management", now)
                number_ = self._give(who, ip, "", ref, nic["id"], now)
                self._change(who, "Entry corrected in NetBox", "%s: Address" % name, "PATCH", "%s/%d" % (PLACES["device"], x["id"]), {"primary_ip6" if ":" in ip else "primary_ip4": number_}, "", ip, now)
            except UserError as e:
                return "Entered in NetBox, but without its address: %s" % e
        return "Entered in NetBox"

    # --- the settings

    def try_settings(self, data):
        s, steps = self.cleaned(dict(data, on=False)), []
        say = lambda ok, text: steps.append({"ok": ok, "text": text})
        if not s["url"]:
            raise UserError("enter the address of NetBox")
        keep, self.hidden = self.hidden, []
        try:
            v = self.ask_version(s) if s["token"] else None
            if not s["token"]:
                say(False, "The API token is missing.")
                return steps
            say(True, "NetBox %s answers at %s and accepts the token." % (v, host_of(s["url"])))
            sites, tenants, roles = (self.pages(k, size=500, s=s) for k in ("site", "tenant", "role"))
            only = self._only(s, sites, tenants, roles)
            count = lambda kind, q: self.call("GET", PLACES[kind], list(q) + [("limit", 1)], s=s)[0].get("count", 0)
            n = count("device", only)
            say(True if n else None, "It may see %d device%s%s." % (n, "" if n == 1 else "s", " that fit your choice" if only else "") if n else "It may see no device%s." % (" that fits your choice" if only else ""))
            for kind, words in (("vm", "Without it, virtual machines are missing."), ("ip", "Without it, address conflicts are not found.")):
                try:
                    if kind != "vm" or s["vms"]:
                        n = count(kind, [q for q in only if q != ("status", "inventory")] if kind == "vm" else [])
                        say(True, "It may see %d %s." % (n, NAMED[kind]))
                except Refused as e:
                    if e.status != 403:
                        raise
                    say(None, "It may not read %s. %s" % (NAMED[kind], words))
            if self.hidden:
                say(None, "It may not read %s." % ", ".join(self.hidden))
            if s["write"]:
                self.call("GET", PLACES["device"], [("limit", 1)], s=s, token=s["write_token"])
                say(True, "The token for writing is accepted.")
                say(None, "Whether it may change entries shows with the first correction. Nothing was changed for this test.")
        except UserError as e:
            say(False, without(e, s["token"], s["write_token"]))
        finally:
            self.hidden = keep
        return steps

    # --- /api/connections/netbox/...

    def choices(self):
        """What can be chosen for an import, from the last synchronization."""
        rows = list(self.records().values())
        count = lambda key: sorted({r[key] for r in rows if r[key]}, key=str.lower)
        return {"sites": count("site"), "tenants": count("department"), "roles": count("role"), "states": count("state"), "tags": sorted({t for r in rows for t in r["tags"]}, key=str.lower), "total": len(rows), "state": self.state()}

    def preview(self, want):
        """What an import would do. want: {"site", "tenant", "role", "tag", "state", "vms"}; empty: all."""
        if not isinstance(want, dict) or set(want) - {"site", "tenant", "role", "tag", "state", "vms"} or any(not isinstance(v, bool if k == "vms" else str) for k, v in want.items()):
            raise UserError("bad request")
        keys = {"site": "site", "tenant": "department", "role": "role", "state": "state"}
        rows = [r for r in self.records().values() if all(not want.get(k) or r[f] == want[k] for k, f in keys.items()) and (not want.get("tag") or want["tag"] in r["tags"]) and (want.get("vms", True) or r["kind"] == "device")]
        return unify.plan(self.links, "netbox", [self.thing(r) for r in rows])

    def route(self, c, what, key):
        if key or what not in ("choices", "preview", "import", "hosts", "link"):
            return MISSING
        c.store()
        if not self.on:
            raise UserError("turn the connection to NetBox on first")
        if c.method == "GET" and what == "choices":
            return dict(self.choices(), now=c.now)
        if c.method == "GET" and what == "hosts":
            return {"now": c.now, "rows": unify.pairs(self.links, "netbox", self.things(), self.link)}
        if c.method == "POST" and what == "preview":
            return self.preview(c.body())
        if c.method == "POST" and what == "import":
            body = c.body(1 << 20)
            if not isinstance(body, dict) or set(body) - {"want", "rows", "location", "department"}:
                raise UserError("bad request")
            out = unify.bring(self.links, "netbox", "NetBox", c.who["name"], self.preview(body.get("want") or {})["rows"], body, c.now)
            self.links.hurry(self)
            return out
        if c.method == "POST" and what == "link":
            out = unify.pair_by_hand(self.links, "netbox", c.body(), c.now)
            self.compare(c.now) if self.set["compare"] else None
            return out
        return MISSING


def port_key(name):
    """GigabitEthernet1/0/3, Gi1/0/3 and gigabitethernet 1/0/3 are one port."""
    n = re.sub(r"[\s_-]+", "", (name or "").lower())
    m = re.match(r"^([a-z]*)([\d/.:]+)$", n)
    if not m:
        return n
    short = next((s for w, s in (("twentyfivegig", "twe"), ("hundredgig", "hu"), ("fortygig", "fo"), ("tengig", "te"), ("fivegig", "fi"), ("twogig", "tw"), ("gig", "gi"), ("fast", "fa"), ("ten", "te"), ("gi", "gi"), ("fa", "fa"), ("te", "te"), ("ethernet", "eth"), ("eth", "eth")) if m.group(1).startswith(w)), m.group(1))
    return short + m.group(2)


def _name(x):
    return safe_note(str((x or {}).get("name") or (x or {}).get("model") or (x or {}).get("display") or ""))[:200] if isinstance(x, dict) else ""


def _value(x):
    return x.get("value") or "" if isinstance(x, dict) else x or ""


def _label(x):
    return safe_note(str(x.get("label") or x.get("value") or ""))[:60] if isinstance(x, dict) else str(x or "")


def _vlan(x):
    return ("%s %s" % (x.get("vid", ""), x.get("name", ""))).strip()[:80] if isinstance(x, dict) else ""
