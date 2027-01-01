"""Copies of the configuration that Cisco Meraki has for firewalls, switches and wireless networks, and what was changed when.

It is off until an administrator turns it on, and it only reads. Each part is asked for once a day and kept when it is different from
the copy before. The change log of Meraki, which also says who did it, is read every hour. Copies lie encrypted in meraki.db. A password or
key is never in them: in its place is a fingerprint, so that NetMedic can say that it was changed, and nothing else.
"""
import difflib
import hashlib
import hmac
import json
import re
import secrets as random

from .core import UserError
from .logs import HIDDEN, SECRET
from .merakistore import DAY, HOUR

ROUND, WEEK, BACK, PAGE = 120, 7 * DAY, 30 * DAY, 100      # requests of one round; until something that does not exist here is asked for again; how far back the change log is read the first time; entries of a page
AGAIN = 600                                                # seconds until somebody can have everything read again
MARK = "\u0000secret:"                                     # begins what stands in the place of a secret
# (name, whose: "net", "dev" or "org", what it needs there, address, words)
PARTS = [
    ("fw3", "net", "appliance", "/appliance/firewall/l3FirewallRules", "Firewall rules, outgoing"), ("fwin", "net", "appliance", "/appliance/firewall/inboundFirewallRules", "Firewall rules, incoming"), ("fw7", "net", "appliance", "/appliance/firewall/l7FirewallRules", "Firewall rules for applications"),
    ("cell", "net", "appliance", "/appliance/firewall/cellularFirewallRules", "Firewall rules for the cellular uplink"), ("forward", "net", "appliance", "/appliance/firewall/portForwardingRules", "Port forwarding"), ("nat1", "net", "appliance", "/appliance/firewall/oneToOneNatRules", "1:1 NAT"),
    ("natn", "net", "appliance", "/appliance/firewall/oneToManyNatRules", "1:Many NAT"), ("services", "net", "appliance", "/appliance/firewall/firewalledServices", "Services of the appliance that can be reached from outside"), ("appliance", "net", "appliance", "/appliance/settings", "Settings of the appliance"),
    ("vlans", "net", "appliance", "/appliance/vlans", "VLANs and DHCP"), ("lan", "net", "appliance", "/appliance/singleLan", "Network without VLANs"), ("mxports", "net", "appliance", "/appliance/ports", "Ports of the appliance"), ("routes", "net", "appliance", "/appliance/staticRoutes", "Static routes"),
    ("vpn", "net", "appliance", "/appliance/vpn/siteToSiteVpn", "VPN between locations"), ("bgp", "net", "appliance", "/appliance/vpn/bgp", "BGP"), ("content", "net", "appliance", "/appliance/contentFiltering", "Content filter"), ("intrusion", "net", "appliance", "/appliance/security/intrusion", "Intrusion detection"),
    ("malware", "net", "appliance", "/appliance/security/malware", "Protection against malware"), ("shaping", "net", "appliance", "/appliance/trafficShaping/rules", "Traffic rules"), ("bandwidth", "net", "appliance", "/appliance/trafficShaping/uplinkBandwidth", "Bandwidth of the uplinks"),
    ("choice", "net", "appliance", "/appliance/trafficShaping/uplinkSelection", "Choice of the uplink"),
    ("switch", "net", "switch", "/switch/settings", "Settings of the switches"), ("stp", "net", "switch", "/switch/stp", "Spanning tree"), ("mtu", "net", "switch", "/switch/mtu", "MTU"), ("policies", "net", "switch", "/switch/accessPolicies", "Access policies of the ports"),
    ("acl", "net", "switch", "/switch/accessControlLists", "Access lists of the switches"), ("qos", "net", "switch", "/switch/qosRules", "Priority rules (QoS)"), ("lag", "net", "switch", "/switch/linkAggregations", "Bundled ports"), ("dhcp", "net", "switch", "/switch/dhcpServerPolicy", "DHCP servers that are allowed"),
    ("storm", "net", "switch", "/switch/stormControl", "Storm control"), ("ospf", "net", "switch", "/switch/routing/ospf", "OSPF"),
    ("ssids", "net", "wireless", "/wireless/ssids", "Wireless networks"), ("radio", "net", "wireless", "/wireless/settings", "Settings of the access points"), ("groups", "net", None, "/groupPolicies", "Group policies"), ("syslog", "net", None, "/syslogServers", "Log servers"),
    ("ports", "dev", "switch", "", "Switch ports"), ("interfaces", "dev", "switch", "/switch/routing/interfaces", "Routed interfaces"), ("swroutes", "dev", "switch", "/switch/routing/staticRoutes", "Static routes"),
    ("peers", "org", "appliance", "/appliance/vpn/thirdPartyVPNPeers", "VPN to other manufacturers"), ("vpnfw", "org", "appliance", "/appliance/vpn/vpnFirewallRules", "Firewall rules of the VPN")]
TITLE = {p[0]: p[4] for p in PARTS}
PORT = {"port": "port", "label": "name", "enabled": "enabled", "type": "type", "vlan": "vlan", "voice": "voiceVlan", "allowed": "allowedVlans", "poe": "poeEnabled", "link": "linkNegotiation", "policy": "accessPolicyType", "guard": "stpGuard", "rstp": "rstpEnabled", "tags": "tags"}
NAMED = re.compile(r"(secret|passw|pass ?phrase|psk|pre-?shared|communit|token|credential|(^|[a-z_ -])key$|^key\b)", re.I)          # what a field or a page of the change log is called that holds a secret
MOVING = {"uptime", "lastSeen", "updatedAt", "configurationUpdatedAt"}          # would make every copy a new one


def words(key):
    """"voiceVlan" as "voice VLAN"."""
    out = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", str(key)).split()
    return " ".join(w.upper() if w.lower() in ("vlan", "ip", "dns", "vpn", "mtu", "stp", "rstp", "poe", "nat", "dhcp", "url", "id", "ssid", "psk", "acl", "qos", "cidr", "wan", "lan", "bgp", "ospf", "mac") else w if w.isupper() else w.lower() for w in out)


class Salt:
    """Makes the fingerprints. Without the key nobody can try out which password it was."""

    def __init__(self, key):
        self.key = key.encode()

    def mark(self, v):
        return hmac.new(self.key, json.dumps(v, sort_keys=True).encode(), hashlib.sha256).hexdigest()[:32]


def cleaned(v, salt, depth=0):
    """The same without secrets and without what moves by itself."""
    if depth > 20:
        return None
    if isinstance(v, dict):
        return {str(k)[:200]: MARK + salt.mark(x) if NAMED.search(str(k)) and not isinstance(x, bool) and x not in (None, "", [], {}) else cleaned(x, salt, depth + 1) for k, x in v.items() if k not in MOVING}
    if isinstance(v, list):
        return [cleaned(x, salt, depth + 1) for x in v]
    return SECRET.sub(lambda m: m.group(1) + HIDDEN, v)[:20000] if isinstance(v, str) else v


def _said(v):
    if isinstance(v, str) and v.startswith(MARK):
        return HIDDEN
    return "none" if v is None or v == "" else {True: "yes", False: "no"}[v] if isinstance(v, bool) else " ".join(str(v).split())


def _flat(v):
    return not isinstance(v, (dict, list)) or isinstance(v, list) and all(not isinstance(x, (dict, list)) for x in v)


def _one(v):
    return ", ".join(_said(x) for x in v) or "none" if isinstance(v, list) else _said(v)


def _marks(v):
    """The fingerprints in a value, for comparing; they are never shown."""
    return [x for x in (v if isinstance(v, list) else [v]) if isinstance(x, str) and x.startswith(MARK)]


def lines(v, level=0):
    """[(text, fingerprints)]: a configuration as people can read it, each rule in one line."""
    pad, out = "  " * level, []
    if isinstance(v, dict):
        for k, x in v.items():
            if _flat(x):
                out.append(("%s%s: %s" % (pad, words(k), _one(x)), _marks(x)))
            else:
                out += [("%s%s:%s" % (pad, words(k), "" if x else " none"), [])] + lines(x, level + 1)
    elif isinstance(v, list):
        for x in v:
            if isinstance(x, dict) and all(_flat(y) for y in x.values()):
                out.append(("%s- %s" % (pad, "; ".join("%s: %s" % (words(k), _one(y)) for k, y in x.items())), [m for y in x.values() for m in _marks(y)]))
            elif isinstance(x, (dict, list)):
                inner = lines(x, level + 1)
                out += [(pad + "- " + inner[0][0].strip(), inner[0][1])] + inner[1:] if inner else []
            else:
                out.append((pad + "- " + _said(x), _marks(x)))
    else:
        out.append((pad + _said(v), _marks(v)))
    return out


def compare(a, b, near=2):
    """[[sign, text]] of what is different: "+" new, "-" gone, " " the same around it, "…" left out. A line whose secret alone was changed says so."""
    a, b = lines(a), lines(b)
    keys = [[t + "\0" + ",".join(m) for t, m in x] for x in (a, b)]
    out = []
    for n, group in enumerate(difflib.SequenceMatcher(None, *keys, autojunk=False).get_grouped_opcodes(near)):
        if n:
            out.append(["…", ""])
        for tag, i, j, k, m in group:
            if tag == "equal":
                out += [[" ", t] for t, _ in a[i:j]]
                continue
            before = {t for t, x in a[i:j] if x}
            out += [["-", t] for t, _ in a[i:j]] + [["+", t + ("   [the password or key was changed]" if x and t in before else "")] for t, x in b[k:m]]
    return out


class Conf:
    """x: the connection to Cisco Meraki."""

    def __init__(self, x):
        self.x = x

    @property
    def on(self):
        return bool(self.x.on and self.x.set["configs"])

    def salt(self):
        """The key of the fingerprints, made with the first copy. If it cannot be read any more, a new one begins, and with it the comparison."""
        r = self.x.db.one("SELECT data FROM conf_key WHERE id = 1")
        if r:
            try:
                return Salt(self.x.vault.open(r["data"]))
            except UserError:
                pass
        key = random.token_hex(32)
        self.x.db.write(("INSERT OR REPLACE INTO conf_key VALUES (1, ?)", (self.x.vault.seal(key),)))
        return Salt(key)

    # --- reading, called by merakiread.Reader

    def places(self, r, org):
        """[(reference, kind, what there is)] of an organization."""
        nets = r.nets_of(org)
        kinds = {t for n in nets.values() for t in n["data"]["types"]}
        return [(org, "org", kinds)] + [(k, "net", set(n["data"]["types"])) for k, n in nets.items()] + [(k, "dev", {"switch"}) for k in r.known(org, "switch")]

    def due(self, r, org):
        """[(reference, part)] that have to be read now."""
        db, have = self.x.db, {}
        for c in db.all("SELECT place, part, tried, status FROM conf_read"):
            have[(c["place"], c["part"])] = c
        out = []
        for ref, kind, types in self.places(r, org):
            for p in PARTS:
                if p[1] == kind and (not p[2] or p[2] in types):
                    c = have.get((ref, p[0]))
                    status = c["status"] if c else 0
                    wait = WEEK if status in (400, 404) else DAY if status in (0, 403) else HOUR
                    if not c or not 0 <= r.now - c["tried"] < wait - 300:
                        out.append((c["tried"] if c else 0, ref, p))
        return [(ref, p) for _, ref, p in sorted(out, key=lambda x: (x[0], x[1]))]

    def read(self, r, org):
        """The job "configs": what is due, but not more than a part of it at once. Returns how many parts were read."""
        db, salt, got, asked, bad = self.x.db, self.salt(), 0, 0, 0
        for ref, (name, kind, _, path, _) in self.due(r, org):
            if asked >= ROUND or not self.on:
                break
            status = 0
            if name == "ports":                            # these were read already, for the pages about the ports
                data = [{b: p["data"].get(a) for a, b in PORT.items()} for p in db.ports_of(ref)]
                if not data:
                    continue
            else:
                asked += 1
                try:
                    data = r.api.ask("/%s/%s%s" % ({"net": "networks", "dev": "devices", "org": "organizations"}[kind], ref, path))
                except UserError as e:
                    status = getattr(e, "status", 0) or 0
                    bad = 0 if status in (400, 403, 404) else bad + 1
                    if status in (0, 401, 429) or bad >= 3:          # it concerns more than this part: the rest waits for the next round
                        raise
            if not status:
                self.keep(salt, org, ref, name, data, r.now)
                got += 1
            db.write(("INSERT INTO conf_read VALUES (?, ?, ?, ?, ?) ON CONFLICT (place, part) DO UPDATE SET tried = excluded.tried, worked = ifnull(excluded.worked, worked), status = excluded.status", (ref, name, r.now, None if status else r.now, status)))
        return got

    def keep(self, salt, org, ref, part, data, now):
        """Store a copy if it is another one than the last. Returns whether something was changed."""
        db, data = self.x.db, cleaned(data, salt)
        mark = salt.mark(data)
        last = db.one("SELECT id, mark FROM conf WHERE place = ? AND part = ? ORDER BY id DESC LIMIT 1", ref, part)
        if last and last["mark"] == mark:
            db.write(("UPDATE conf SET last = ? WHERE id = ?", (now, last["id"])))
            return False
        known = bool(last and self.opened(last["id"]) is not None)          # a copy that cannot be read any more is nothing to compare with
        db.write(("INSERT INTO conf (org, place, part, time, last, mark, begun, data) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (org, ref, part, now, now, mark, int(not known), self.x.vault.seal(data))))
        if known and not self.logged(org):                 # with the change log, What Changed has it from there, with the right time
            self.tell(now, self.name(ref), TITLE[part])
        return known

    def logged(self, org):
        r = self.x.db.one("SELECT worked, error FROM job WHERE scope = ? AND name = 'changelog'", org)
        return bool(r and r["worked"] and not r["error"])

    def tell(self, now, name, what):
        """What Changed says that there was a change, and not what it was: not everybody may see that."""
        if self.x.links.trail:
            self.x.links.trail.safely(lambda: self.x.links.trail.add(now, "config", what, None, "changed", "meraki", name=name, severity="attention", text="The details are under Cisco Meraki, Configuration, for those who may see them.", once=False))

    def read_log(self, r, org):
        """The job "changelog": what Meraki itself has written down."""
        from .merakiread import iso, moment, ref_of
        from .virtual import exact, rows, text
        db, salt = self.x.db, self.salt()
        since = db.one("SELECT worked FROM job WHERE scope = ? AND name = 'changelog'", org)
        since = since and since["worked"]
        start, got = max(r.now - 364 * DAY, since - HOUR) if since else r.now - BACK, 0
        for e in rows(r.api.rows("/organizations/%s/configurationChanges" % org, {"t0": iso(start)}, per=1000)):
            t = moment(e.get("ts"))
            if not t:
                continue
            page, label = text(e.get("page"), 120), text(e.get("label"), 200)
            hide = bool(NAMED.search(page) or NAMED.search(label))
            d = {"who": text(e.get("adminName"), 120), "mail": text(e.get("adminEmail"), 200), "page": page, "label": label, "ssid": text(e.get("ssidName"), 100), "net": text(e.get("networkName"), 100), "old": self.value(e.get("oldValue"), hide, salt), "new": self.value(e.get("newValue"), hide, salt)}
            mark = salt.mark([e.get("ts"), e.get("networkId"), e.get("adminId"), page, label, exact(str(e.get("oldValue")), 20000), exact(str(e.get("newValue")), 20000)])
            if db.one("SELECT id FROM conf_log WHERE org = ? AND mark = ?", org, mark):
                continue
            net = ref_of(e.get("networkId"))
            db.write(("INSERT INTO conf_log (org, place, time, mark, data) VALUES (?, ?, ?, ?, ?)", (org, net or org, t, mark, self.x.vault.seal(d))))
            got += 1
            if since:
                self.tell(t, d["net"] or self.name(org), " / ".join(x for x in (page, label) if x) or "Configuration")
        return got

    @staticmethod
    def value(v, hide, salt):
        """An old or new value of the change log: JSON in a text, or just a text."""
        if v in (None, ""):
            return None
        if hide:
            return HIDDEN
        if isinstance(v, str):
            try:
                v = json.loads(v)
            except ValueError:
                pass
        return "\n".join(t for t, _ in lines(cleaned(v, salt)))[:8000]

    # --- showing

    def opened(self, key):
        """The content of a copy, or None if it was made with another key."""
        r = self.x.db.one("SELECT data FROM conf WHERE id = ?", key)
        try:
            return self.x.vault.open(r["data"]) if r else None
        except UserError:
            return None

    def name(self, ref):
        for kind in ("net", "dev", "org"):
            p = self.x.db.by_ref(kind, gone=True).get(ref)
            if p:
                return p["name"]
        return ref

    def again(self, now):
        """Somebody wants everything to be read again."""
        if not self.on:
            raise UserError("turn on the copies of the configuration first")
        r = self.x.db.one("SELECT time FROM conf_wish WHERE id = 1")
        if r and 0 <= now - r["time"] < AGAIN:
            raise UserError("this was asked for a few minutes ago. It goes on by itself")
        self.x.db.write(("INSERT OR REPLACE INTO conf_wish VALUES (1, ?)", (now,)), ("UPDATE conf_read SET tried = 0 WHERE status NOT IN (400, 404)", ()), ("UPDATE job SET tried = 0 WHERE name = 'changelog'", ()))

    def view(self, now, place="", days=30, at=0):
        """What was changed, the newest first, and of what there are copies."""
        out = {"copies": self.on, "changes": [], "places": [], "days": days, "place": place, "more": False, "page": at, "logged": None, "choices": []}
        if not self.x.used():
            return out
        db = self.x.db
        names = {ref: (p["name"], kind) for kind in ("dev", "net", "org") for ref, p in db.by_ref(kind, gone=True).items()}
        called = lambda ref: names.get(ref, (ref, "net"))          # noqa: E731
        where, values = ("AND place = ?", [place]) if place else ("", [])
        found = [dict(r, basis="copy") for r in db.all("SELECT id, place, part, time FROM conf WHERE begun = 0 AND time >= ? %s ORDER BY time DESC LIMIT 5000" % where, now - days * DAY, *values)]
        found += [dict(r, basis="log") for r in db.all("SELECT id, place, time FROM conf_log WHERE time >= ? %s ORDER BY time DESC LIMIT 5000" % where, now - days * DAY, *values)]
        found.sort(key=lambda r: (-r["time"], -r["id"]))
        for r in found[at * PAGE:(at + 1) * PAGE]:
            x = {"id": r["id"], "basis": r["basis"], "time": r["time"], "place": r["place"], "name": called(r["place"])[0]}
            out["changes"].append(dict(x, title=TITLE.get(r["part"], r["part"])) if r["basis"] == "copy" else dict(x, **self.entry(r["id"])))
        groups = {}
        for r in db.all("SELECT place, part, count(*) AS n, max(id) AS id, max(last) AS last, max(CASE WHEN begun = 0 THEN time END) AS changed FROM conf GROUP BY place, part"):
            groups.setdefault(r["place"], []).append({"id": r["id"], "title": TITLE.get(r["part"], r["part"]), "copies": r["n"], "last": r["last"], "changed": r["changed"]})
        bad = {}
        for r in db.all("SELECT place, part, status FROM conf_read WHERE status != 0"):
            bad.setdefault(r["place"], []).append({"title": TITLE.get(r["part"], r["part"]), "status": r["status"]})
        kinds = {"net": 0, "dev": 1, "org": 2}
        out["places"] = sorted(({"ref": k, "name": called(k)[0], "kind": called(k)[1], "parts": sorted(groups.get(k, []), key=lambda p: p["title"]), "unread": sorted(bad.get(k, []), key=lambda p: p["title"])} for k in {*groups, *bad}), key=lambda p: (kinds[p["kind"]], p["name"].lower()))
        jobs = db.all("SELECT worked, error FROM job WHERE name = 'changelog'")
        return dict(out, more=len(found) > (at + 1) * PAGE, logged=None if not jobs else all(j["worked"] and not j["error"] for j in jobs), choices=[[k, called(k)[0]] for k in sorted({r["place"] for r in db.all("SELECT DISTINCT place FROM conf UNION SELECT DISTINCT place FROM conf_log")}, key=lambda k: called(k)[0].lower())])

    def entry(self, key):
        r = self.x.db.one("SELECT data FROM conf_log WHERE id = ?", key)
        try:
            d = self.x.vault.open(r["data"])
        except UserError:
            return {"title": "This entry was made with another key and cannot be read", "who": "", "old": None, "new": None}
        return {"title": " / ".join(x for x in (d["page"], d["ssid"], d["label"]) if x) or "Configuration", "who": d["who"] or d["mail"], "old": d["old"], "new": d["new"]}

    def one(self, key, against=None):
        """One copy: its text, the others of the same part, and what is different from the one before or from another one."""
        db = self.x.db
        r = db.one("SELECT id, place, part, time, last, begun FROM conf WHERE id = ?", key) if self.x.used() else None
        if not r:
            raise UserError("there is no such copy")
        every = db.all("SELECT id, time, last, begun FROM conf WHERE place = ? AND part = ? ORDER BY id DESC LIMIT 400", r["place"], r["part"])
        older = next((v["id"] for v in every if v["id"] < key), None)
        if against is not None and against not in [v["id"] for v in every]:
            raise UserError("these two copies are not of the same part")
        other, data = against or older, self.opened(key)
        before = self.opened(other) if other else None
        return {"id": key, "place": r["place"], "name": self.name(r["place"]), "title": TITLE.get(r["part"], r["part"]), "time": r["time"], "last": r["last"], "versions": every, "against": other,
                "text": None if data is None else "\n".join(t for t, _ in lines(data)), "changes": compare(before, data) if before is not None and data is not None else None}

    def clean_up(self, now):
        """Old copies go, but the last one of each part stays, and so does the one that was valid at the beginning of the time that is kept."""
        old = now - self.x.set["conf_days"] * DAY
        self.x.db.write(("DELETE FROM conf WHERE last < ? AND id NOT IN (SELECT max(id) FROM conf GROUP BY place, part)", (old,)), ("DELETE FROM conf_log WHERE time < ?", (old,)))
