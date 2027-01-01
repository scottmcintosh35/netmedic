"""What NetMedic reads from Cisco Meraki, and how often.

Each job is one kind of information. What exists for a whole organization is asked for the whole organization; only clients,
stacks, the links between devices and the results of wireless connections have to be asked for each network. A job that does
not work leaves everything as it was read before, and the others go on.

The addresses and fields are those of the OpenAPI description of Cisco (github.com/meraki/openapi, version 1.77.0).
"""
import datetime
import re
import time

from . import devices, merakialerts, merakiports, merakiradio
from .merakiports import speed
from .connections import Refused, without
from .core import UserError
from .merakistore import DAY, HOUR, SERVICE
from .merakitext import described
from .virtual import exact, number, record, rows, text

# (name, seconds between two readings or None for each round or the name of the setting with the minutes, asked for: "org" or "net", what it needs in the network or None, the words for people)
JOBS = [("networks", HOUR, "org", None, "Networks"), ("devices", HOUR, "org", None, "Devices"), ("status", None, "org", None, "Status of the devices"), ("addresses", HOUR, "org", None, "Public addresses"), ("ports", HOUR, "org", "switch", "Settings of the switch ports"),
        ("portstatus", None, "org", "switch", "Status of the switch ports"), ("portuse", None, "org", "switch", "Traffic and power of the switch ports"), ("neighbours", HOUR, "org", "switch", "Neighbours at the switch ports (LLDP, CDP)"),
        ("stacks", 6 * HOUR, "net", "switch", "Switch stacks"), ("links", HOUR, "net", "switch|appliance", "Links between the devices"), ("uplinks", None, "org", "appliance", "Internet uplinks"), ("quality", None, "org", "appliance", "Delay and loss of the uplinks"),
        ("usage", HOUR, "org", "appliance", "Traffic of the uplinks"), ("vpn", None, "org", "appliance", "VPN connections"), ("radio", HOUR, "org", "wireless", "Wireless networks and channels"), ("wireless", None, "org", "wireless", "Clients of the access points"),
        ("channels", HOUR, "org", "wireless", "Use of the channels"), ("cables", HOUR, "org", "wireless", "Cables of the access points"), ("success", HOUR, "net", "wireless", "Results of wireless connections"), ("delays", HOUR, "net", "wireless", "Wireless delay"),
        ("clients", "clients", "net", None, "Clients"), ("alerts", None, "org", None, "Alerts of Cisco Meraki"), ("alertlog", HOUR, "org", None, "Alerts that are over"), ("firmware", 6 * HOUR, "org", None, "Firmware updates"), ("licences", 6 * HOUR, "org", None, "Licenses"), ("packets", "packets", "org", "switch", "Errors of the switch ports"), ("failures", "failures", "net", "wireless", "Failed wireless connections"), ("signals", "signals", "org", "wireless", "Signal of the wireless clients"), ("spare", HOUR, "net", "appliance", "High availability"), ("vlans", 6 * HOUR, "net", "appliance", "VLANs"), ("lan", 6 * HOUR, "net", "appliance", "Addresses inside the network"),
        ("changelog", HOUR, "org", None, "Change log of the configuration"), ("configs", None, "org", None, "Copies of the configuration")]
WORDS = {j[0]: j[4] for j in JOBS}
CONFIGS = ("changelog", "configs")                         # only if somebody has turned it on
MUST = ("networks", "devices", "status")                   # without these a round has failed
MOST = 12                                                  # devices or clients that are asked one by one in one round
FULL = DAY                                                 # so often all settings of the ports are read, and not only what was changed


def reason(status):
    """What a status of the API says about one kind of information: is it not permitted, not offered, or did it only not work now?"""
    return "denied" if status in (401, 403) else "unsupported" if status in (400, 404) else "limited" if status == 429 else "failed"


def pause(s, name, every=300):
    """Seconds between two readings of a kind of information with these settings, 0 for never."""
    p = next((j[1] for j in JOBS if j[0] == name), None)
    return s[p] * 60 if isinstance(p, str) else p or every


def moment(v):
    """A time of the API as seconds, or None."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v) if 0 < v < 1e11 else None
    m = re.match(r"^(\d{4})-(\d\d)-(\d\d)[T ](\d\d):(\d\d):(\d\d)(\.\d+)?\s*(?:Z|UTC|\+00:?00)?$", str(v or "").strip(), re.I)
    if not m:
        return None
    try:
        return datetime.datetime(*map(int, m.groups()[:6]), tzinfo=datetime.timezone.utc).timestamp()
    except ValueError:
        return None


def mac_of(v):
    try:
        return devices.clean_mac(str(v or "")) or ""
    except UserError:
        return ""


def ref_of(v, n=80):
    """A serial number, a number of a network or of a port: only signs that belong into one."""
    v = exact(v, n)
    return v if re.match(r"^[A-Za-z0-9_.:/ -]+$", v) else ""


def pairs(v):
    """[{"name": "System name", "value": "x"}] as {"system name": "x"}."""
    return {text(x.get("name"), 60).lower(): text(x.get("value"), 200) for x in rows(v) if x.get("value") not in (None, "")}


def neighbour(lldp, cdp):
    """What is at the other end of a cable, in the same words for both protocols: {"name", "port", "chassis", "ip", "about", "able", "how"}, or None."""
    def first(d, *keys):
        return next((d[k] for k in keys if d.get(k)), "")
    out = {"name": first(lldp, "system name") or first(cdp, "system name", "device id"), "port": first(lldp, "port id", "port description") or first(cdp, "port id"), "chassis": mac_of(first(lldp, "chassis id")) or mac_of(first(cdp, "device id")),
           "ip": first(lldp, "management address") or first(cdp, "management address", "address"), "about": first(lldp, "system description") or first(cdp, "platform"), "able": first(lldp, "system capabilities") or first(cdp, "capabilities"),
           "vlan": first(lldp, "port vlan", "management vlan") or first(cdp, "native vlan")}
    return dict(out, how=" and ".join(["LLDP"] * bool(lldp) + ["CDP"] * bool(cdp))) if any(out.values()) else None


def tried(got):
    """The records of failed connections in our words."""
    out = []
    for e in rows(got):
        t, step = moment(e.get("ts")), text(e.get("failureStep"), 80).lower()
        if t:
            kind = text(e.get("type"), 80)
            if step not in ("assoc", "auth", "dhcp", "dns"):
                kind = " / ".join(filter(None, (step, kind)))[:80]
                step = "unknown"
            out.append({"time": t, "mac": mac_of(e.get("clientMac")) or "", "serial": ref_of(e.get("serial")), "ssid": int(number(e.get("ssidNumber"), -1)), "step": step, "type": kind})
    return out


class Reader:
    """One round. meraki: the connection; api: the client; db: the store."""

    def __init__(self, meraki, api, db, now, progress):
        self.x, self.api, self.db, self.now, self.s, self.progress = meraki, api, db, now, meraki.set, progress
        self.notes, self.did, self.later, self.silent, self.stopped = [], 0, 0, 0, False          # later: Meraki wants to be left alone for so many seconds; silent: requests in a row without any answer
        self.orgs, self.nets = [], {}

    # --- which jobs are due

    def due(self, scope, name, every):
        if isinstance(every, str):
            every = self.s[every] * 60
            if not every:
                return False
        r = self.db.one("SELECT tried, worked, status, error FROM job WHERE scope = ? AND name = ?", scope, name)
        if not r:
            return True
        if r["status"] in (400, 401, 403, 404):            # not allowed or not there: that will not be different in five minutes
            every = max(every or 0, 6 * HOUR)
        elif r["error"]:                                   # it only did not work the last time
            every = None
        return not 0 <= self.now - r["tried"] < (every or 1) - 30

    def job(self, scope, name, work, *args):
        """One kind of information. Returns None if it worked, or what was wrong. Raises only what concerns everything."""
        place = (self.db.by_ref("org").get(scope) or self.db.by_ref("net").get(scope) or {"name": ""})["name"]
        self.progress.begin(name, place)
        t = time.monotonic()
        try:
            got = work(*args)
        except UserError as e:
            status, words = getattr(e, "status", 0) or 0, without(e, self.s["key"])
            if status == 401:                              # is it the key, or only this one address?
                self.api.ask("/organizations")
            self.db.note_job(scope, name, self.now, words, status)
            self.progress.end(reason(status), name, place, time.monotonic() - t, self.now, words=words)
            self.notes.append("%s: %s" % (WORDS[name], words))
            self.silent = 0 if status else self.silent + 1
            if self.silent >= 3:                           # there is nobody any more
                raise
            return e
        self.silent = 0
        self.db.note_job(scope, name, self.now, got=got)
        self.progress.end("good", name, place, time.monotonic() - t, self.now, got=got)
        self.did += 1
        return None

    def tasks(self, org):
        """What is due in this organization: [(scope, name, arguments)]."""
        out, nets = [], self.nets_of(org)
        kinds = {t for n in nets.values() for t in n["data"]["types"]}
        for name, every, scope, needs, _ in JOBS:
            want = set(needs.split("|")) if needs else set()
            if name in ("networks", "devices") or name in CONFIGS and not self.x.conf.on or name == "configs" and not self.x.conf.due(self, org):
                continue
            if scope == "org" and (not want or want & kinds) and self.due(org, name, every):
                out.append((org, name, (org,)))
            elif scope == "net":
                out += [(ref, name, (org, ref)) for ref, n in nets.items() if (not want or want & set(n["data"]["types"])) and self.due(ref, name, every)]
        return out

    def round(self, stop=lambda: False):
        """Everything that is due. One organization or one kind of information that does not work does not stop the others."""
        self.organizations()
        fallen = []
        for i, org in enumerate(self.orgs):
            bad = None
            self.progress.plan(i, len(self.orgs), 0)
            for name in ("networks", "devices"):
                if stop():
                    self.stopped = True
                    return
                if self.due(org, name, HOUR):
                    bad = bad or self.job(org, name, getattr(self, "do_" + name), org)
            self.nets.pop(org, None)
            todo = self.tasks(org) if getattr(bad, "status", 0) != 429 else []
            self.progress.plan(i, len(self.orgs), len(todo))
            for scope, name, args in todo:
                if stop():
                    self.stopped = True
                    return
                e = self.job(scope, name, getattr(self, "do_" + name), *args)
                if e and name in MUST:
                    bad = bad or e
                if getattr(e, "status", 0) == 429:         # the limit is that of the organization: asking on would only make it worse. What is left is due again next time.
                    self.later = max(self.later, getattr(e, "wait", None) or 0)
                    break
            if bad:
                fallen.append(bad)
        if fallen and len(fallen) == len(self.orgs):       # without devices and their status nothing can be said about any of them
            raise fallen[0]

    def organizations(self):
        got = {}
        for x in self.api.rows("/organizations"):
            ref = ref_of(x.get("id"))
            if ref:
                got[ref] = {"name": text(x.get("name"), 100) or ref, "url": link(x.get("url")), "api": record(x.get("api")).get("enabled") is not False, "licensing": text(record(x.get("licensing")).get("model"), 40), "region": text(record(record(x.get("cloud")).get("region")).get("name"), 60)}
        if not got:
            raise UserError("this API key sees no organization; its administrator needs access to one")
        self.x.seen = {k: v["name"] for k, v in got.items()}
        chosen = [k for k in got if not self.s["orgs"] or k in self.s["orgs"]]
        if not chosen:
            raise UserError("the API key does not see any of the chosen organizations any more")
        closed = [got[k]["name"] for k in chosen if not got[k]["api"]]
        if closed:
            self.notes.append("The API is turned off for %s" % ", ".join(closed))
        self.orgs = [k for k in chosen if got[k]["api"]]
        if not self.orgs:
            raise Refused("the API is turned off for %s; turn it on in the dashboard under Organization, API & Webhooks" % ", ".join(closed), 403)
        old = {p["ref"]: p["data"] for p in self.db.parts("org")}
        self.db.keep(SERVICE, "org", {k: (got[k]["name"], dict(old.get(k, {}), **got[k]), {}) for k in chosen}, self.now, patience=1)

    def nets_of(self, org):
        if org not in self.nets:
            self.nets[org] = {k: p for k, p in self.db.by_ref("net").items() if p["data"]["org"] == org}
        return self.nets[org]

    def known(self, org, kind=None):
        """{serial number: device} of this organization."""
        return {k: d for k, d in self.db.by_ref("dev").items() if d["data"]["org"] == org and kind in (None, d["data"]["type"])}

    def path(self, org, rest):
        return "/organizations/%s%s" % (org, rest)

    # --- what there is

    def do_networks(self, org):
        out, names, old = {}, {}, {p["ref"]: p["data"] for p in self.db.parts("net")}
        for x in self.api.rows(self.path(org, "/networks"), per=1000):
            ref = ref_of(x.get("id"))
            if ref:
                names[ref] = text(x.get("name"), 120) or ref
                if not self.s["nets"] or ref in self.s["nets"]:
                    out[ref] = (names[ref], {"spare": old.get(ref, {}).get("spare"), "lan": old.get(ref, {}).get("lan"), "org": org, "types": sorted(text(t, 40) for t in x.get("productTypes") or [] if isinstance(t, str)), "tags": tags(x), "zone": text(x.get("timeZone"), 60), "url": link(x.get("url"))}, {})
        self.x.networks[org] = names
        self.db.keep(SERVICE, "net", out, self.now, within={p["ref"] for p in self.db.parts("net") if p["data"]["org"] == org}, patience=1)
        self.nets.pop(org, None)
        return len(out)

    def do_devices(self, org):
        out, old, nets = {}, self.known(org), self.nets_of(org)
        for x in self.api.rows(self.path(org, "/devices"), per=1000):
            ref, net = ref_of(x.get("serial")), ref_of(x.get("networkId"))
            if not ref or net not in nets:
                continue
            before = old.get(ref, {"data": {}, "live": {}})
            data = dict(before["data"], org=org, net=net, type=text(x.get("productType"), 40) or "other", model=text(x.get("model"), 60), mac=mac_of(x.get("mac")), ip=text(x.get("lanIp"), 45), firmware=text(x.get("firmware"), 80), address=text(x.get("address"), 200), tags=tags(x), url=link(x.get("url")))
            out[ref] = (text(x.get("name"), 100) or ref, data, before["live"])
            if before["data"].get("firmware") and before["data"]["firmware"] != data["firmware"]:
                self.x.event(self.now, "firmware", out[ref][0], "%s now runs %s; before that it was %s." % (out[ref][0], data["firmware"] or "another version", before["data"]["firmware"]), part=before["id"])
        self.db.keep(SERVICE, "dev", out, self.now, within=set(old), patience=2)
        return len(out)

    def update(self, org, found, kind=None, data=False):
        """Write new values to devices that are known. found: {serial number: {key: value}}."""
        have = self.known(org, kind)
        out = {k: (d["name"], dict(d["data"], **found.get(k, {})) if data else d["data"], d["live"] if data else dict(d["live"], **found.get(k, {}))) for k, d in have.items() if k in found}
        self.db.keep(SERVICE, "dev", out, self.now, complete=False)
        return len(out)

    def do_status(self, org):
        have, out = self.known(org), {}
        for x in self.api.rows(self.path(org, "/devices/availabilities"), per=1000):
            ref = ref_of(x.get("serial"))
            if ref in have:
                state, was = text(x.get("status"), 20).lower() or "unknown", have[ref]["live"]
                out[ref] = {"status": state, "since": was.get("since") if was.get("status") == state else self.now, "read": self.now, "up": self.now if state in ("online", "alerting") else was.get("up")}
        self.x.fell(have, out, self.now)
        return self.update(org, out)

    def do_addresses(self, org):
        out = {}
        for x in self.api.rows(self.path(org, "/devices/uplinks/addresses/byDevice"), per=1000):
            found = [{"port": text(u.get("interface"), 20), "ip": text(a.get("address"), 45), "gateway": text(a.get("gateway"), 45), "how": text(a.get("assignmentMode"), 20), "public": text(record(a.get("public")).get("address"), 45), "vlan": text(record(a.get("vlan")).get("id"), 10)}
                     for u in rows(x.get("uplinks")) for a in rows(u.get("addresses"))][:12]
            out[ref_of(x.get("serial"))] = {"ways": found, "public": next((a["public"] for a in found if a["public"]), "")}
        return self.update(org, out, data=True)

    # --- switches

    def do_ports(self, org):
        """The settings of the ports. Once a day all of them, otherwise only of switches that were changed."""
        scope = org + ":all"
        full = self.due(scope, "ports", FULL)
        since = self.db.one("SELECT worked FROM job WHERE scope = ? AND name = 'ports'", org)
        query = {} if full or not since or not since["worked"] else {"configurationUpdatedAfter": iso(since["worked"] - 600)}
        have, out, got = self.port_parts(org), {}, 0
        for x in self.api.rows(self.path(org, "/switch/ports/bySwitch"), query, per=50):
            serial = ref_of(x.get("serial"))
            if serial not in self.switches:
                continue
            got += 1
            for p in rows(x.get("ports")):
                port = ref_of(p.get("portId"))
                if not port:
                    continue
                old = have.get("%s/%s" % (serial, port), {"data": {}, "live": {}})
                data = dict(old["data"], serial=serial, port=port, label=text(p.get("name"), 120), tags=tags(p), enabled=p.get("enabled") is not False, poe=bool(p.get("poeEnabled")), type=text(p.get("type"), 20), vlan=number(p.get("vlan")), voice=number(p.get("voiceVlan")),
                            allowed=text(p.get("allowedVlans"), 400), link=text(p.get("linkNegotiation"), 60), policy=text(p.get("accessPolicyType"), 60), guard=text(p.get("stpGuard"), 30), rstp=bool(p.get("rstpEnabled")))
                out["%s/%s" % (serial, port)] = (data["label"] or "Port %s" % port, data, old["live"])
        self.x.log.settings(have, out, self.now)
        self.db.keep(SERVICE, "port", out, self.now, complete=not query, within=set(have), patience=2)
        if not query:
            self.db.note_job(scope, "ports", self.now, got=len(out))
        return got

    def port_parts(self, org):
        self.switches = self.known(org, "switch")
        return {k: p for k, p in self.db.by_ref("port").items() if p["data"]["serial"] in self.switches}

    def do_portstatus(self, org):
        have, out, got = self.port_parts(org), {}, 0
        for x in self.api.rows(self.path(org, "/switch/ports/statuses/bySwitch"), per=20):
            serial = ref_of(x.get("serial"))
            if serial not in self.switches:
                continue
            got += 1
            for p in rows(x.get("ports")):
                port = ref_of(p.get("portId"))
                if not port:
                    continue
                ref = "%s/%s" % (serial, port)
                old = have.get(ref) or {"name": "Port %s" % port, "data": {"serial": serial, "port": port}, "live": {}}
                was, state = old["live"], text(p.get("status"), 20).lower() or "unknown"
                live = dict(was, status=state, on=p.get("enabled") is not False, uplink=bool(p.get("isUplink")), errors=[text(e, 100) for e in p.get("errors") or [] if isinstance(e, str)][:12], warnings=[text(e, 100) for e in p.get("warnings") or [] if isinstance(e, str)][:12],
                            speed=text(p.get("speed"), 20), duplex=text(p.get("duplex"), 10), power=record(p.get("poe")).get("isAllocated"), stp=[text(e, 40) for e in record(p.get("spanningTree")).get("statuses") or [] if isinstance(e, str)][:4],
                            since=was.get("since") if was.get("status") == state else self.now)
                bits, best = speed(live["speed"]), was.get("best")
                if bits:
                    if not best or bits >= best["speed"] or self.now - best["time"] > 90 * DAY:
                        live["best"] = {"speed": bits, "time": self.now}
                    if (was.get("ran") or live["speed"]) != live["speed"]:          # also when it had no link in between
                        live["speedat"] = self.now
                    live["ran"] = live["speed"]
                out[ref] = (old["name"], old["data"], live)
        self.x.log.status(have, out, self.now)
        self.db.keep(SERVICE, "port", out, self.now, complete=False)
        return got

    def do_portuse(self, org):
        """Traffic and energy of the last quarter of an hour. The API tells the energy, so the power is an average."""
        from . import settings
        have, out, total, spans, limit = self.port_parts(org), {}, {}, [], settings.current()["meraki_port_busy"]
        for x in self.api.rows(self.path(org, "/switch/ports/usage/history/byDevice/byInterval"), {"timespan": 1200, "interval": 300}, per=50):
            serial = ref_of(x.get("serial"))
            for p in rows(x.get("ports")) if serial in self.switches else ():
                old = have.get("%s/%s" % (serial, ref_of(p.get("portId"))))
                if not old:
                    continue
                kbps, watts, top = [], [], old["live"].get("useat") or 0
                for i in rows(p.get("intervals")):
                    use, wh = record(record(i.get("bandwidth")).get("usage")), number(record(record(i.get("energy")).get("usage")).get("total"))
                    a, b = moment(i.get("startTs")), moment(i.get("endTs"))
                    if number(use.get("total")) is not None:
                        kbps.append((number(use.get("total")), number(use.get("upstream"), 0), number(use.get("downstream"), 0)))
                        if a and a > (old["live"].get("useat") or 0):          # each part of the time counts once for the history
                            top = max(top, a)
                            spans.append((old["ref"], int(a // HOUR * HOUR), 1, kbps[-1][2], kbps[-1][2], kbps[-1][1], kbps[-1][1], wh * 3600 / (b - a) if wh is not None and b and b > a else None))
                    if wh is not None and a and b and b > a:
                        watts.append(wh * 3600 / (b - a))
                live = dict(old["live"], kbps=[round(sum(k[n] for k in kbps) / len(kbps), 1) for n in range(3)] if kbps else None, watts=round(sum(watts) / len(watts), 2) if watts else None, useat=top)
                most = merakiports.load(live)["most"]
                live["full"] = None if most is None or most < limit else old["live"].get("full") or self.now
                out[old["ref"]] = (old["name"], old["data"], live)
                if live["watts"]:
                    total[serial] = total.get(serial, 0) + live["watts"]
        self.db.keep(SERVICE, "port", out, self.now, complete=False)
        self.db.write(*[("INSERT INTO span (port, hour, n, down, downtop, up, uptop, watts) VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (port, hour) DO UPDATE SET n = n + 1, down = down + excluded.down, downtop = max(downtop, excluded.downtop), up = up + excluded.up, uptop = max(uptop, excluded.uptop), watts = max(ifnull(watts, 0), ifnull(excluded.watts, 0))", x) for x in spans])
        self.update(org, {k: {"watts": round(total.get(k, 0), 1)} for k in {p.partition("/")[0] for p in out}})
        self.db.measure({(self.switches[k]["id"], "watts"): v for k, v in total.items()}, self.now)
        return len(out)

    def do_packets(self, org):
        """The counters of the ports over the last day. One question for each switch, so ports with a problem come first, and the others take turns."""
        have, out, asked = self.port_parts(org), {}, 0
        found = {r["part"] for r in self.db.all("SELECT DISTINCT part FROM finding WHERE ended IS NULL AND port != ''")}
        every = self.s["packets"] * 60
        due = sorted((not (d["id"] in found), d["live"].get("counted") or 0, k) for k, d in self.switches.items() if d["live"].get("status") in ("online", "alerting") and self.now - (d["live"].get("counted") or 0) >= (every if d["id"] in found else max(every, DAY / 2)) - 60)
        done, wrong = {}, None
        for _, _, serial in due[:MOST]:
            try:
                got = rows(self.api.ask("/devices/%s/switch/ports/statuses/packets" % serial, {"timespan": DAY}))
            except UserError as e:
                if getattr(e, "status", 0) not in (400, 404):
                    wrong = e                              # what was read before it is kept
                    break
                got = []                                   # this switch does not count; the others may
            asked, done[serial] = asked + 1, {"counted": self.now}
            for p in got:
                old, n = have.get("%s/%s" % (serial, ref_of(p.get("portId")))), {text(x.get("desc"), 60).lower(): number(x.get("total")) for x in rows(p.get("packets"))}
                if old and n:
                    pick = lambda w: next((v for k, v in n.items() if w in k), None)          # noqa: B023, E731
                    out[old["ref"]] = (old["name"], old["data"], dict(old["live"], pk={"time": self.now, "total": n.get("total"), "crc": pick("crc"), "fragments": pick("fragment"), "collisions": pick("collision"), "topology": pick("topology")}))
        self.db.keep(SERVICE, "port", out, self.now, complete=False)
        hour = int(self.now // HOUR * HOUR)
        self.db.write(*[("INSERT INTO span (port, hour, n, down, downtop, up, uptop, packets, crc, collisions, fragments) VALUES (?, ?, 0, 0, 0, 0, 0, ?, ?, ?, ?) ON CONFLICT (port, hour) DO UPDATE SET packets = excluded.packets, crc = excluded.crc, collisions = excluded.collisions, fragments = excluded.fragments", (k, hour) + tuple(v[2]["pk"][f] for f in ("total", "crc", "collisions", "fragments"))) for k, v in out.items() if any(v[2]["pk"][f] for f in ("crc", "collisions", "fragments"))])
        self.update(org, done)
        if wrong:
            raise wrong
        return asked

    def do_neighbours(self, org):
        have, out = self.port_parts(org), {}
        for x in self.api.rows(self.path(org, "/switch/ports/topology/discovery/byDevice"), {"timespan": DAY}, per=20):
            serial = ref_of(x.get("serial"))
            for p in rows(x.get("ports")):
                old = have.get("%s/%s" % (serial, ref_of(p.get("portId"))))
                if old:
                    near = neighbour(pairs(p.get("lldp")), pairs(p.get("cdp")))
                    out[old["ref"]] = (old["name"], old["data"], dict(old["live"], near=near and dict(near, time=moment(p.get("lastUpdatedAt")) or self.now)))
        for ref, old in have.items():                      # nobody at the other end has said anything for a day
            if ref not in out and old["live"].get("near"):
                out[ref] = (old["name"], old["data"], dict(old["live"], near=None))
        self.db.keep(SERVICE, "port", out, self.now, complete=False)
        return sum(1 for v in out.values() if v[2]["near"])

    def do_stacks(self, org, net):
        out = {}
        for x in self.api.rows("/networks/%s/switch/stacks" % net):
            ref = ref_of(x.get("id"))
            if ref:
                out[ref] = (text(x.get("name"), 100) or ref, {"org": org, "net": net, "members": [ref_of(s) for s in x.get("serials") or [] if ref_of(s)], "roles": {ref_of(m.get("serial")): text(m.get("role"), 20) for m in rows(x.get("members")) if m.get("role")}}, {})
        self.db.keep(SERVICE, "stack", out, self.now, within={p["ref"] for p in self.db.parts("stack") if p["data"]["net"] == net}, patience=1)
        return len(out)

    def do_links(self, org, net):
        """Which port is connected with which, as the devices tell each other."""
        got = record(self.api.ask("/networks/%s/topology/linkLayer" % net))
        nodes, out = {str(n.get("derivedId")): n for n in rows(got.get("nodes"))}, {}
        for x in rows(got.get("links")):
            ends = []
            for e in rows(x.get("ends"))[:2]:
                node, said = nodes.get(str(record(e.get("node")).get("derivedId")), {}), record(e.get("discovered"))
                lldp, cdp, told = record(said.get("lldp")), record(said.get("cdp")), record(node.get("discovered"))
                mac = mac_of(node.get("mac"))
                ends.append((ref_of(record(e.get("device")).get("serial")) or ("mac:" + mac if mac else ""), port_of(lldp.get("portId") or lldp.get("portDescription") or cdp.get("portId")),
                             text(record(e.get("device")).get("name") or record(node.get("device")).get("name") or record(told.get("lldp")).get("systemName") or record(told.get("cdp")).get("deviceId"), 100), " and ".join(["LLDP"] * bool(lldp) + ["CDP"] * bool(cdp)) or "LLDP or CDP"))
            if len(ends) == 2 and ends[0][0] and ends[1][0]:
                for a, b in ((ends[0], ends[1]), (ends[1], ends[0])):          # from both sides, so that nobody has to look twice
                    out[(net, a[0], a[1], b[0], b[1])] = (b[2], b[3], moment(x.get("lastReportedAt")) or self.now)
        self.db.write(("DELETE FROM wire WHERE net = ?", (net,)), *[("INSERT OR REPLACE INTO wire VALUES (?, ?, ?, ?, ?, ?, ?, ?)", k + v) for k, v in out.items()])
        return len(out) // 2

    # --- appliances

    def do_uplinks(self, org):
        have, out = self.known(org, "appliance"), {}
        for x in self.api.rows(self.path(org, "/appliance/uplink/statuses"), per=1000):
            ref, ha = ref_of(x.get("serial")), record(x.get("highAvailability"))
            if ref in have:
                was = {u["port"]: u for u in have[ref]["live"].get("uplinks") or []}
                ups = [{"port": text(u.get("interface"), 20).lower(), "status": text(u.get("status"), 30).lower() or "unknown", "ip": text(u.get("ip"), 45), "gateway": text(u.get("gateway"), 45), "public": text(u.get("publicIp"), 45), "dns": [text(u.get(k), 45) for k in ("primaryDns", "secondaryDns") if u.get(k)], "how": text(u.get("ipAssignedBy"), 20)}
                       for u in rows(x.get("uplinks"))][:8]
                for u in ups:
                    old = was.get(u["port"], {})
                    u.update({k: old[k] for k in ("loss", "delay", "to", "measured") if k in old}, since=old.get("since") if old.get("status") == u["status"] else self.now)
                out[ref] = {"uplinks": ups, "ha": bool(ha.get("enabled")), "role": text(ha.get("role"), 20).lower(), "reported": moment(x.get("lastReportedAt"))}
        self.x.uplinks(have, out, self.now)
        wans = self.db.by_ref("wan")
        for ref, new in out.items():                       # one of each uplink that has worked at some time; a socket that was never used is no uplink
            for u in new["uplinks"]:
                key = "%s/%s" % (ref, u["port"])
                if u["status"] in ("active", "ready") or key in wans:
                    wans[key] = dict(name="%s, %s" % (have[ref]["name"], u["port"].upper()), data={"org": org, "net": have[ref]["data"]["net"], "serial": ref, "port": u["port"]}, live=u)
        self.db.keep(SERVICE, "wan", {k: (w["name"], w["data"], w["live"]) for k, w in wans.items() if w["data"]["serial"] in have}, self.now, within={k for k, w in wans.items() if w["data"]["org"] == org}, patience=1)
        return self.update(org, out)

    def do_quality(self, org):
        """Loss and delay of the last five minutes, as the appliances measure them themselves."""
        have, values = self.known(org, "appliance"), {}
        got = self.api.ask(self.path(org, "/devices/uplinksLossAndLatency"))
        for x in rows(got):
            series = rows(x.get("timeSeries"))
            loss, delay = [number(t.get("lossPercent")) for t in series], [number(t.get("latencyMs")) for t in series]
            loss, delay = [v for v in loss if v is not None], [v for v in delay if v is not None]
            if loss or delay:
                values.setdefault((ref_of(x.get("serial")), text(x.get("uplink"), 20).lower()), []).append((sum(loss) / len(loss) if loss else None, sum(delay) / len(delay) if delay else None, text(x.get("ip"), 45)))
        out, points = {}, {}
        for ref, d in have.items():
            ups = [dict(u) for u in d["live"].get("uplinks") or []]
            for u in ups:
                # several destinations: a way to the internet works if one of them is reached well
                best = min(values.get((ref, u["port"]), []), key=lambda v: (v[0] if v[0] is not None else 101, v[1] or 9e9), default=None)
                if best:
                    u.update(loss=best[0] and round(best[0], 1) or best[0], delay=best[1] and round(best[1], 1), to=best[2], measured=self.now)
                    points.update({(d["id"], u["port"] + ".loss"): best[0], (d["id"], u["port"] + ".delay"): best[1]})
            out[ref] = {"uplinks": ups}
        self.db.measure(points, self.now)
        self.update(org, out)
        return len(values)

    def alert(self, x):
        """One alert, with texts that contain no markup."""
        about = [d for d in rows(record(x.get("scope")).get("devices")) if ref_of(d.get("serial"))][:20]
        title, words, links = described(x.get("title") or str(x.get("type") or "").replace("_", " ").capitalize(), x.get("description"))
        return {"net": ref_of(record(x.get("network")).get("id")), "type": text(x.get("type"), 80), "category": text(x.get("categoryType"), 40).lower(), "kind": text(x.get("deviceType"), 40) or text((about or [{}])[0].get("productType"), 40), "severity": text(x.get("severity"), 20).lower(), "title": title or "Alert", "text": words, "links": links,
                "serials": [ref_of(d["serial"]) for d in about], "ports": [port_of(record(d.get("lldp")).get("port")) for d in about], "start": moment(x.get("startedAt")), "resolved": moment(x.get("resolvedAt")), "dismissed": moment(x.get("dismissedAt"))}

    def do_alerts(self, org):
        """What Cisco Meraki itself finds wrong at the moment."""
        nets, found = self.nets_of(org), {}
        for x in self.api.rows(self.path(org, "/assurance/alerts"), {"suppressAlertsForOfflineNodes": "true"}, per=300):
            a, ref = self.alert(x), ref_of(x.get("id"))
            if ref and a["net"] in nets:
                found[ref] = a
        merakialerts.keep(self.db, org, found, self.now, {k for k, d in self.known(org).items() if d["live"].get("status") in ("offline", "dormant")})
        self.db.keep(SERVICE, "alert", {k: (a["title"], {"org": org, "net": a["net"], "type": a["type"], "text": a["text"], "severity": a["severity"], "start": a["start"], "serials": a["serials"], "ports": a["ports"]}, {}) for k, a in found.items()}, self.now, within={p["ref"] for p in self.db.parts("alert") if p["data"]["org"] == org}, patience=1)
        return len(found)

    def do_alertlog(self, org):
        """Alerts that are over, or that somebody has dismissed in the dashboard. The first time those of a month, later those since the last time."""
        r = self.db.one("SELECT worked FROM job WHERE scope = ? AND name = 'alertlog'", org)
        since, nets, found = self.now - 30 * DAY if not r or not r["worked"] else min(self.now - 7 * DAY, r["worked"] - HOUR), self.nets_of(org), {}
        for kind in ("resolved", "dismissed"):
            for x in self.api.rows(self.path(org, "/assurance/alerts"), {"active": "false", kind: "true", "tsStart": iso(since)}, per=300):
                a, ref = self.alert(x), ref_of(x.get("id"))
                if ref and a["net"] in nets and (a["resolved"] or a["dismissed"]):
                    found[ref] = a
        merakialerts.keep(self.db, org, found, self.now, complete=False)
        return len(found)

    def do_usage(self, org):
        """What went over each uplink in the last hour, as an average in kbit/s."""
        have, out, points = self.known(org, "appliance"), {}, {}
        for x in rows(self.api.ask(self.path(org, "/appliance/uplinks/usage/byNetwork"), {"timespan": HOUR})):
            for u in rows(x.get("byUplink")):
                ref, port = ref_of(u.get("serial")), text(u.get("interface"), 20).lower()
                if ref in have:
                    down, up = number(u.get("received"), 0) * 8 / HOUR / 1000, number(u.get("sent"), 0) * 8 / HOUR / 1000
                    out.setdefault(ref, {"use": {}})["use"][port] = [round(down, 1), round(up, 1)]
                    points.update({(have[ref]["id"], port + ".down"): down, (have[ref]["id"], port + ".up"): up})
        self.db.measure(points, self.now)
        return self.update(org, out)

    def do_vpn(self, org):
        nets, out = self.nets_of(org), {}
        have = self.db.by_ref("vpn")
        for x in self.api.rows(self.path(org, "/appliance/vpn/statuses"), per=300):
            ref = ref_of(x.get("networkId"))
            if ref not in nets:
                continue
            was = {p["key"]: p for p in have.get(ref, {}).get("live", {}).get("peers", [])}
            peers = [{"key": "net:" + ref_of(p.get("networkId")), "name": text(p.get("networkName"), 100), "state": text(p.get("reachability"), 20).lower() or "unknown", "own": True} for p in rows(x.get("merakiVpnPeers"))]
            peers += [{"key": "ip:" + text(p.get("name"), 80), "name": text(p.get("name"), 100), "ip": text(p.get("publicIp"), 60), "state": text(p.get("reachability"), 20).lower() or "unknown", "own": False} for p in rows(x.get("thirdPartyVpnPeers"))]
            for p in peers:
                p["since"] = was.get(p["key"], {}).get("since") if was.get(p["key"], {}).get("state") == p["state"] else self.now
            out[ref] = (nets[ref]["name"], {"org": org, "net": ref, "mode": text(x.get("vpnMode"), 20), "subnets": [text(s.get("subnet"), 60) for s in rows(x.get("exportedSubnets"))][:200]}, {"serial": ref_of(x.get("deviceSerial")), "status": text(x.get("deviceStatus"), 20).lower(), "peers": peers[:1000]})
        self.x.tunnels(have, out, self.now)
        self.db.keep(SERVICE, "vpn", out, self.now, within={k for k, p in have.items() if p["data"]["org"] == org}, patience=1)
        return len(out)

    def do_vlans(self, org, net):
        try:
            got = self.api.rows("/networks/%s/appliance/vlans" % net)
        except Refused as e:
            if e.status != 400:                            # VLANs are not turned on in this network: then there are none
                raise
            got = []
        out = {"%s/%s" % (net, number(x.get("id"))): (text(x.get("name"), 100) or "VLAN %s" % x.get("id"), {"org": org, "net": net, "vlan": number(x.get("id")), "subnet": text(x.get("subnet"), 50), "ip": text(x.get("applianceIp"), 45), "dhcp": text(x.get("dhcpHandling"), 60)}, {}) for x in got if number(x.get("id")) is not None}
        self.db.keep(SERVICE, "vlan", out, self.now, within={p["ref"] for p in self.db.parts("vlan") if p["data"]["net"] == net}, patience=1)
        return len(out)

    def note(self, net, **more):
        """Write something new to what is known about a network."""
        p = self.db.by_ref("net").get(net)
        if p:
            self.db.keep(SERVICE, "net", {net: (p["name"], dict(p["data"], **more), p["live"])}, self.now, complete=False)
            self.nets.pop(p["data"]["org"], None)

    def do_spare(self, org, net):
        """Which appliance is configured as the primary one and which as the spare one."""
        x = record(self.api.ask("/networks/%s/appliance/warmSpare" % net))
        one = lambda k: text(record(x.get(k)).get("ip"), 45) if x.get("uplinkMode") == "virtual" else ""          # noqa: E731
        self.note(net, spare={"enabled": bool(x.get("enabled")), "primary": ref_of(x.get("primarySerial")), "second": ref_of(x.get("spareSerial")), "mode": text(x.get("uplinkMode"), 20), "wan1": one("wan1"), "wan2": one("wan2"), "read": self.now})
        return int(bool(x.get("enabled")))

    def do_lan(self, org, net):
        """The address of the appliance inside a network without VLANs. With VLANs, each of them has its own."""
        if any(p["data"]["net"] == net for p in self.db.parts("vlan")):
            self.note(net, lan=None)
            return 0
        x = record(self.api.ask("/networks/%s/appliance/singleLan" % net))
        self.note(net, lan={"ip": text(x.get("applianceIp"), 45), "subnet": text(x.get("subnet"), 50)})
        return int(bool(x.get("applianceIp")))

    # --- the configuration

    def do_changelog(self, org):
        return self.x.conf.read_log(self, org)

    def do_configs(self, org):
        return self.x.conf.read(self, org)

    # --- access points

    def do_radio(self, org):
        out = {}
        for x in self.api.rows(self.path(org, "/wireless/ssids/statuses/byDevice"), per=500):
            found = []
            for b in rows(x.get("basicServiceSets")):
                ssid, radio = record(b.get("ssid")), record(b.get("radio"))
                if ssid.get("enabled") is not False and radio.get("isBroadcasting") is not False:
                    found.append({"ssid": text(ssid.get("name"), 60), "n": number(ssid.get("number")), "band": text(radio.get("band"), 5), "channel": number(radio.get("channel")), "width": number(radio.get("channelWidth")), "power": number(radio.get("power"))})
            out[ref_of(x.get("serial"))] = {"radio": found[:60]}
        return self.update(org, out, "wireless")

    def do_wireless(self, org):
        have = self.known(org, "wireless")
        out = {k: {"clients": 0} for k in have}            # an access point without clients is left out of the answer
        for x in self.api.rows(self.path(org, "/wireless/clients/overview/byDevice"), per=1000):
            ref = ref_of(x.get("serial"))
            if ref in out:
                out[ref] = {"clients": number(record(record(x.get("counts")).get("byStatus")).get("online"), 0)}
        self.db.measure({(have[k]["id"], "clients"): v["clients"] for k, v in out.items()}, self.now)
        return self.update(org, out, "wireless")

    def do_channels(self, org):
        have, out, points = self.known(org, "wireless"), {}, {}
        for x in self.api.rows(self.path(org, "/wireless/devices/channelUtilization/byDevice"), {"timespan": 7200, "interval": 3600}, per=1000):
            ref, bands = ref_of(x.get("serial")), {}
            for b in rows(x.get("byBand")):
                band, share = text(b.get("band"), 5), {k: number(record(b.get(name)).get("percentage")) for k, name in (("total", "total"), ("wifi", "wifi"), ("other", "nonWifi"))}
                if band and share["total"] is not None:
                    bands[band] = share
            if ref in have:
                out[ref] = {"busy": bands}
                points.update({(have[ref]["id"], "busy" + band): v["total"] for band, v in bands.items()})
        self.db.measure(points, self.now)
        return self.update(org, out, "wireless")

    def do_cables(self, org):
        out = {}
        for x in self.api.rows(self.path(org, "/wireless/devices/ethernet/statuses"), per=1000):
            power = record(x.get("power"))
            out[ref_of(x.get("serial"))] = {"cable": [{"name": text(p.get("name"), 30), "speed": number(record(p.get("linkNegotiation")).get("speed")), "duplex": text(record(p.get("linkNegotiation")).get("duplex"), 10), "poe": text(record(p.get("poe")).get("standard"), 20)} for p in rows(x.get("ports"))][:4],
                                            "feed": text(power.get("mode"), 20), "fed": "PoE" if record(power.get("poe")).get("isConnected") else "Power supply" if record(power.get("ac")).get("isConnected") else ""}
        return self.update(org, out, "wireless")

    def do_success(self, org, net):
        """How many tries to connect worked in the last day, and at which step the others failed."""
        out, points, have = {}, {}, self.known(org, "wireless")
        for x in self.api.rows("/networks/%s/wireless/devices/connectionStats" % net, {"timespan": DAY}):
            ref, c = ref_of(x.get("serial")), record(x.get("connectionStats"))
            n = {k: number(c.get(k), 0) for k in ("assoc", "auth", "dhcp", "dns", "success")}
            if ref in have:
                out[ref] = {"tries": n}
                if sum(n.values()):
                    points[(have[ref]["id"], "failed")] = 100.0 * (sum(n.values()) - n["success"]) / sum(n.values())
        self.db.measure(points, self.now)
        return self.update(org, out, "wireless")

    def do_failures(self, org, net):
        """Each failed try, added up by the hour. The last hours are read again, because records come late. The first time, the last week is read, one day after the other."""
        r = self.db.one("SELECT worked FROM job WHERE scope = ? AND name = 'failures'", net)
        start = max(self.now - 7 * DAY, (r["worked"] if r and r["worked"] else 0) - 3 * HOUR)
        ends, n = [self.now], 0
        while ends[-1] - DAY > start:
            ends.append((ends[-1] - DAY) // HOUR * HOUR)
        for i, end in enumerate(ends):                     # the newest day first: it is there even if an older one cannot be read
            a = int((ends[i + 1] if i + 1 < len(ends) else start) // HOUR * HOUR)
            found = {}
            for e in tried(self.api.ask("/networks/%s/wireless/failedConnections" % net, {"t0": iso(a), "t1": iso(end)})):
                if a <= e["time"] and (e["time"] < end or i == 0):
                    x = found.setdefault((int(e["time"] // HOUR * HOUR), e["serial"], e["mac"], e["ssid"], e["step"], e["type"]), [0, e["time"], e["time"]])
                    x[0], x[1], x[2] = x[0] + 1, min(x[1], e["time"]), max(x[2], e["time"])
            self.db.write(("DELETE FROM fail WHERE net = ? AND hour >= ? AND hour < ?", (net, a, end if i else self.now + DAY)), *[("INSERT OR REPLACE INTO fail (hour, net, serial, mac, ssid, step, type, n, first, last) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (k[0], net) + k[1:] + tuple(x)) for k, x in found.items()])
            n += len(found)
        good = {r["mac"]: r["good"] for r in self.db.all("SELECT mac, good FROM attempt WHERE net = ?", net)}
        steps = []
        for x in rows(self.api.ask("/networks/%s/wireless/clients/connectionStats" % net, {"timespan": DAY})):
            mac, c = mac_of(x.get("mac")), record(x.get("connectionStats"))
            if mac:
                ok = int(number(c.get("success"), 0))
                steps.append(("INSERT OR REPLACE INTO attempt (net, mac, time, failed, success, good) VALUES (?, ?, ?, ?, ?, ?)", (net, mac, self.now, int(sum(number(c.get(k), 0) for k in ("assoc", "auth", "dhcp", "dns"))), ok, self.now if ok else good.get(mac))))
        if steps:
            self.db.write(*steps)
        return n

    def do_signals(self, org):
        """How well the clients are heard. One question or more for each client, so only some in each round: those that have failed before the others, then the oldest values."""
        aps, every = self.known(org, "wireless"), self.s["signals"] * 60
        have = {(r["net"], r["mac"]): r for r in self.db.all("SELECT * FROM signal")}
        bad = {r["mac"] for r in self.db.all("SELECT mac FROM finding WHERE ended IS NULL AND mac != ''")}
        due = []
        for c in self.db.all("SELECT * FROM client WHERE online = 1 AND wired = 0"):
            old, ap = have.get((c["net"], c["mac"])), aps.get(c["serial"])
            wait = 0 if not old else every if old["state"] in ("ok", "waiting", "away") else 12 * HOUR if old["state"] in ("unsupported", "denied") else 3 * every
            if ap and (not old or self.now - old["time"] >= wait - 60):
                due.append((c["mac"] not in bad, old["time"] if old else 0, c["mac"], c, ap))
        whole, points, n = {}, {}, 0
        for _, _, _, c, ap in sorted(due, key=lambda x: x[:3])[:MOST]:
            m = merakiradio.measure(self.api.ask, c, ap, self.now, moment, whole)
            self.db.write(("INSERT OR REPLACE INTO signal (net, mac, time, state, why, snr, rssi, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (c["net"], c["mac"], self.now, m["state"], m["why"], m["snr"], m["rssi"], m["at"])))
            n += 1
            if m["state"] in ("denied", "away"):           # it would be the same for the others
                break
        for r in self.db.all("SELECT c.serial, avg(s.snr) AS snr FROM signal s JOIN client c ON c.net = s.net AND c.mac = s.mac WHERE s.state = 'ok' AND c.online = 1 AND s.time > ? GROUP BY c.serial", self.now - DAY):
            if r["serial"] in aps:
                points[(aps[r["serial"]]["id"], "snr")] = r["snr"]
        self.db.measure(points, self.now)
        return n

    def do_delays(self, org, net):
        out, points, have = {}, {}, self.known(org, "wireless")
        for x in self.api.rows("/networks/%s/wireless/devices/latencyStats" % net, {"timespan": DAY, "fields": "avg"}):
            ref, c = ref_of(x.get("serial")), record(x.get("latencyStats"))
            got = [number(record(c.get(k)).get("avg")) for k in ("bestEffortTraffic", "backgroundTraffic", "videoTraffic", "voiceTraffic")]
            if ref in have and any(v is not None for v in got):
                out[ref] = {"delay": next(v for v in got if v is not None)}
                points[(have[ref]["id"], "delay")] = out[ref]["delay"]
        self.db.measure(points, self.now)
        return self.update(org, out, "wireless")

    # --- clients

    def do_clients(self, org, net):
        r = self.db.one("SELECT worked FROM job WHERE scope = ? AND name = 'clients'", net)
        first = not (r and r["worked"])
        span = DAY if first else min(DAY, max(2 * HOUR, self.now - r["worked"] + HOUR))
        got = []
        for x in self.api.rows("/networks/%s/clients" % net, {"timespan": int(span)}, per=5000):
            mac = mac_of(x.get("mac"))
            if mac:
                use, how = record(x.get("usage")), text(x.get("recentDeviceConnection"), 20).lower()
                got.append({"mac": mac, "ref": ref_of(x.get("id")), "name": text(x.get("description"), 100), "user": text(x.get("user"), 100), "ip": text(x.get("ip"), 45), "vlan": text(x.get("vlan"), 20), "ssid": text(x.get("ssid"), 60), "wired": int(how != "wireless" if how else not x.get("ssid")),
                            "serial": ref_of(x.get("recentDeviceSerial")), "port": port_of(x.get("switchport")), "online": int(str(x.get("status")).lower() == "online"), "first": moment(x.get("firstSeen")), "last": moment(x.get("lastSeen")), "maker": text(x.get("manufacturer"), 80), "os": text(x.get("os") or x.get("deviceTypePrediction"), 80),
                            "sent": number(use.get("sent")), "recv": number(use.get("recv"))})
        self.x.log.clients(net, got, self.now, first)
        return len(got)

    # --- once in a while

    def do_firmware(self, org):
        nets, out = self.nets_of(org), {}
        for x in self.api.rows(self.path(org, "/firmware/upgrades"), per=1000):
            net, ref = ref_of(record(x.get("network")).get("id")), ref_of(x.get("upgradeId"))
            if ref and net in nets:
                to, was, kinds = record(x.get("toVersion")), record(x.get("fromVersion")), x.get("productTypes")
                out[ref] = (nets[net]["name"], {"org": org, "net": net, "status": text(x.get("status"), 30), "time": moment(x.get("time")), "done": moment(x.get("completedAt")), "types": text(", ".join(map(str, kinds)) if isinstance(kinds, list) else kinds, 100), "to": text(to.get("shortName") or to.get("firmware"), 60), "before": text(was.get("shortName") or was.get("firmware"), 60),
                                                "kind": text(to.get("releaseType"), 30)}, {})
        self.db.keep(SERVICE, "upgrade", out, self.now, within={p["ref"] for p in self.db.parts("upgrade") if p["data"]["org"] == org}, patience=1)
        return len(out)

    def do_licences(self, org):
        """Until when the licenses are valid. Each of the three licensing models has addresses of its own, and answers for the others with an error."""
        p = self.db.by_ref("org")[org]
        model = p["data"].get("licensing") or ""
        got = self.subscriptions(org) if model == "subscription" else self.overview(org, model)
        self.db.keep(SERVICE, "org", {org: (p["name"], dict(p["data"], licence=got), p["live"])}, self.now, complete=False)
        return 1 if got["status"] or got["end"] or got["states"] or got["subscriptions"] else 0

    def overview(self, org, model):
        try:
            got = record(self.api.ask(self.path(org, "/licenses/overview")))
        except Refused as e:
            if e.status in (400, 404) and not model:       # the model is not told: perhaps it is the other one
                return self.subscriptions(org)
            raise
        states = {k: number(record(v).get("count")) for k, v in record(got.get("states")).items() if k in ("active", "expired", "expiring", "unused")}
        out = {"model": model or ("per-device" if states else "co-term"), "status": text(got.get("status"), 60), "end": day_of(got.get("expirationDate")), "states": states, "devices": {text(k, 40): number(v) for k, v in list(record(got.get("licensedDeviceCounts")).items())[:60]}, "subscriptions": []}
        if out["model"] == "per-device" and not out["end"]:          # each device has a date of its own; the first one counts. The keys of the licenses are not kept.
            ends = [moment(x.get("expirationDate")) for x in self.api.rows(self.path(org, "/licenses"), per=1000) if text(x.get("state"), 20) in ("active", "expiring")]
            out["end"] = min((t for t in ends if t), default=None)
        return out

    def subscriptions(self, org):
        rank = {"out_of_compliance": 0, "expired": 1, "canceled": 2, "inactive": 3, "active": 4}
        found = [{"name": text(x.get("name"), 100) or text(x.get("type"), 40), "status": text(x.get("status"), 30).lower(), "start": moment(x.get("startDate")), "end": moment(x.get("endDate"))} for x in self.api.rows("/administered/licensing/subscription/subscriptions", {"organizationIds[]": org}, per=1000)]
        live = [s for s in found if s["status"] not in ("canceled", "expired", "inactive")]
        return {"model": "subscription", "status": {"out_of_compliance": "Out of compliance"}.get(min((s["status"] for s in live or found), key=lambda v: rank.get(v, 5), default=""), "OK" if live else "No active subscription" if found else ""), "end": min((s["end"] for s in live if s["end"]), default=None), "states": {}, "devices": {}, "subscriptions": found[:40]}


def port_of(v):
    """The number of a port as the switch counts: "Port 20" and "20 / Uplink" are 20."""
    v = text(v, 80)
    m = re.match(r"^(?:port\s+)?(\d+)(?:\s*/.*)?$", v, re.I)
    return m.group(1) if m else ref_of(v)


def tags(x):
    v = x.get("tags")
    return sorted({text(t, 60) for t in (v if isinstance(v, list) else str(v or "").split()) if t})[:40]


def link(v):
    """An address of the dashboard that may become a link on a page, or an empty text."""
    v = str(v or "")
    return v if re.match(r"^https://([a-z0-9-]+\.)*(meraki\.(com|ca|cn|in)|gov-meraki\.com)/[^\s\"'<>\\]*$", v, re.I) and len(v) <= 500 else ""


def iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def day_of(v):
    """"Feb 8, 2020 UTC" as seconds, or None."""
    m = re.match(r"^([A-Z][a-z]{2})[a-z]* (\d{1,2}), (\d{4})", str(v or ""))
    names = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
    if m and m.group(1) in names:
        try:
            return datetime.datetime(int(m.group(3)), names.index(m.group(1)) + 1, int(m.group(2)), tzinfo=datetime.timezone.utc).timestamp()
        except ValueError:
            return None
    return moment(v)
