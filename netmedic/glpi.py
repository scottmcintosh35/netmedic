"""The connection to GLPI: which assets a company has, who uses them, and what is known about them.

NetMedic only reads GLPI; there is no code that could change anything there. What was read is compared with the list of devices
(matching.py), and fills in what is missing here (inventory.py). GLPI 11 is entered with "Connect to GLPI" (glpi_oauth.py),
older ones with the API token of a user. A password of GLPI is never asked for.
"""
import json
import re
import threading
import time
from urllib.parse import urlsplit

from . import addresses, glpi_api, glpi_import, glpi_net, glpi_oauth, glpi_ports, inventory, matching, repair, settings, unify
from .connections import MISSING, Refused, Service, host_of, without
from .core import UserError

EVERY = [(0, "Only by hand"), (60, "Hour"), (360, "6 hours"), (720, "12 hours"), (1440, "Day")]
AUTO = [("missing", "Fill in what is missing"), ("all", "Also replace what comes from a source that counts less"), ("off", "Change nothing by itself")]
BRING = [("update", "Update existing devices only"), ("found", "Import missing GLPI devices, as soon as a scan has found them"), ("all", "Import missing GLPI devices, even if never discovered")]
VERSION = [("auto", "Choose by itself: 2, or 3 where there is no 2"), ("2", "Version 2"), ("3", "Version 3 (GLPI 12 and newer)")]
FIRST = [("kind", "By kind: NetBox for switches, routers, access points and UPSs, GLPI for all others"), ("glpi", "GLPI"), ("netbox", "NetBox"), ("netmedic", "NetMedic: what the device itself reports with SNMP"), ("zabbix", "Zabbix")]
NET = [("name", "Device name", ("glpi", "netbox", "zabbix"), "As usual: a name is never replaced by itself"), ("ip", "Primary IP address", ("scan", "glpi", "netbox", "proxmox", "zabbix"), "As usual: where NetMedic sees the device, then GLPI"), ("ips", "Secondary IP addresses", ("glpi", "netbox", "proxmox", "zabbix"), "As usual: all of them, GLPI first"),
       ("mac", "Hardware address", ("scan", "glpi", "netbox", "proxmox", "zabbix"), "As usual: what NetMedic sees, then GLPI"), ("host", "Hostname", ("glpi", "netbox", "netmedic", "proxmox", "zabbix"), "As usual: GLPI, then what the device itself reports"),
       ("vlan", "VLAN", ("netmedic", "glpi", "proxmox"), "As usual: the switch, then Proxmox VE, then GLPI"), ("switch", "Connected switch and its port", ("netmedic", "glpi"), "As usual: the switch, then GLPI")]
SAYS = {"scan": "What NetMedic sees in the network", "glpi": "GLPI", "netbox": "NetBox", "netmedic": "NetMedic: read with SNMP", "proxmox": "Proxmox VE", "zabbix": "Zabbix"}
NET_EVERY = [(0, "Each synchronization"), (360, "6 hours"), (720, "12 hours"), (1440, "Day"), (10080, "Week")]
TIMEOUTS = [(10, "10 seconds"), (20, "20 seconds"), (40, "40 seconds"), (60, "60 seconds"), (120, "2 minutes")]
FIELDS = [
    ("read", "on", "flag", False, "Use GLPI", "NetMedic reads your assets. It cannot change anything there.", None),
    ("read", "url", "address", "", "Address of GLPI", "As in the browser, for example https://glpi.example.com.", None),
    ("read", "api", "choice", "auto", "Which API", "GLPI 11 and 12 have both. The older one tells the IP addresses of all assets, the new one only of those with a GLPI agent.", [("auto", "Choose by itself"), ("v2", "The new one, with Connect to GLPI (GLPI 11 and newer)"), ("v1", "The older one, with an API token (GLPI 9.5 and newer)")]),
    ("read", "version", "choice", "auto", "Version of the new API", "GLPI 12 offers 2 and 3. Both tell the same about assets and their network.", VERSION),
    ("read", "strict", "flag", True, "Accept only a GLPI user who cannot change assets", "NetMedic looks at the profile of this user, and refuses it if it has more than the right to read.", None),
    ("read", "ca", "pem", "", "Certificate of your own certificate authority", "Only if the certificate of GLPI was issued inside your company. Paste it as text (PEM).", None),
    ("read", "plain", "flag", False, "Allow an address without encryption (http://)", "The access can then be read on the way. Use it only in a protected network.", None),
    ("oauth", "address", "address", "", "Address of NetMedic", "The one under which you open this page.", None),
    ("oauth", "client_id", "pick", "", "Client ID", "GLPI shows it after you have saved the OAuth client.", "free"),
    ("oauth", "client_secret", "secret", "", "Client secret", "GLPI shows it only once.", None),
    ("oauth", "refresh", "kept", "", "Access to GLPI", "", None),
    ("token", "user_token", "secret", "", "API token of the user", "In GLPI in the settings of that user, at Remote access keys > API token.", None),
    ("token", "app_token", "secret", "", "Application token", "Only if GLPI wants one: Setup > General > API, in the entry of the API client.", None),
    ("sync", "every", "choice", 360, "Synchronize every", "", EVERY),
    ("sync", "after_scan", "flag", True, "Also after each scan of the network", "So that a device that was just found gets its details at once.", None),
    ("net", "net_on", "flag", False, "Read the addresses at the network ports in GLPI", "For all categories below, in long lists, and without a GLPI agent. GLPI tells these addresses only with its older API. If you use Connect to GLPI, also enter the API token of the read-only user above; both ways are then used side by side.", None),
    ("net", "net_kinds", "many", [k for k, _ in addresses.GROUPS], "For these categories", "NetMedic looks at the type and model in GLPI to tell them apart. Turned off: the ports of this category are not read, and its devices are not filled in.", addresses.GROUPS),
    ("net", "net_ip", "flag", True, "Read IP addresses", "The IP addresses at the network names of the ports.", None),
    ("net", "net_mac", "flag", True, "Read hardware addresses", "The MAC addresses of the ports. By them, a device is recognized when a scan finds it.", None),
    ("net", "net_fill_ip", "flag", True, "Fill in missing IP addresses by itself", "Only where a device clearly belongs to its asset, and no other device has the address. Turned off: Devices > GLPI > Network Repair shows what is missing, and you decide.", None),
    ("net", "net_fill_mac", "flag", True, "Fill in missing hardware addresses by itself", "Under the same conditions.", None),
    ("net", "net_existing", "flag", True, "Also for devices that were imported before", "Each synchronization completes them. They keep their number, history, notes and everything else. Turned off: only at the moment of an import.", None),
    ("net", "associate", "flag", True, "Reconcile matching network discoveries by itself", "When a scan finds a device that clearly is an imported one, both become one device. Otherwise somebody decides. It can be undone.", None),
    ("net", "net_review", "flag", True, "Show conflicting addresses for review", "When GLPI and NetMedic contradict each other, the device waits at Network Repair. Turned off: the present address stays, and nobody is asked.", None),
    ("net", "net_prefer", "flag", True, "Prefer the interface whose hardware address is verified", "If a device has several addresses in GLPI, the one of the interface that NetMedic knows becomes the primary one.", None),
    ("net", "net_manual", "flag", True, "Preserve addresses that were entered by hand", "They are never replaced by themselves in any case. Turned off: Network Repair also offers to replace them, one by one.", None),
    ("net", "net_v6", "flag", False, "Include IPv6 addresses", "Link-local ones are always left out.", None),
    ("net", "net_second", "flag", True, "Include secondary interfaces", "The page of a device then shows all its addresses with their interfaces, and not only the primary one.", None),
    ("net", "net_novirtual", "flag", True, "Leave out interfaces that do not lead to the device", "Such as Docker bridges, loopback, tunnels and VPN adapters. Other virtual interfaces stay, for example those of virtual machines and of management networks.", None),
    ("net", "net_every", "choice", 0, "Read the ports again after", "Between that, NetMedic uses what it has read before. The ports take the most time with thousands of assets.", NET_EVERY),
    ("net", "net_timeout", "choice", 20, "Wait for an answer of GLPI for", "A question without an answer is asked up to three times. Choose more if GLPI is slow.", TIMEOUTS),
    ("what", "kinds", "many", [k for k, _ in glpi_api.KINDS if k != "Monitor"], "Kinds of assets", "", glpi_api.KINDS),
    ("what", "files", "flag", False, "Also read the IP addresses in the inventories of the GLPI agents", "Only with the new API. GLPI gives the whole last inventory of a computer, also with names of users and programs. NetMedic keeps nothing of it but the network cards.", None),
    ("what", "entities", "text", "", "Only these entities", "One in each line, by name, with everything below it. Empty: all that the user may see.", None),
    ("what", "locations", "text", "", "Only these locations", "One in each line, by name, with everything below it. Empty: all.", None),
    ("use", "auto", "choice", "missing", "After each synchronization", "Only for devices that clearly belong to an asset. What somebody has entered by hand is never replaced.", AUTO),
    ("use", "fields", "many", [k for k, _ in inventory.LABELS if k != "text"], "What is taken over", "Without Assigned user, NetMedic keeps no names of users from GLPI. The description of an asset may contain anything, also about persons; everybody who sees the devices can read it here.", inventory.LABELS),
    ("use", "department", "choice", "group", "Department", "", [("group", "The group of the asset"), ("entity", "The entity of the asset")]),
    ("use", "silent", "choice", 30, "An asset was not seen lately after", "", [(7, "7 days"), (14, "14 days"), (30, "30 days"), (60, "60 days"), (90, "90 days"), (180, "180 days")]),
    ("bring", "bring", "choice", "update", "Which devices get into the list", "This is about what happens by itself. In doubt, NetMedic never does it: such assets wait until somebody has looked at them. By hand, Devices > GLPI > Import works in any case.", BRING),
    ("bring", "groups", "many", glpi_import.USUAL, "Asset categories to import", "", glpi_import.GROUPS),
    ("bring", "preview", "flag", True, "Preview changes before importing", "No device is added until somebody has seen it at Devices > GLPI > Import. Without it, each synchronization adds what is clear. A device that a scan has found needs no preview.", None),
    ("bring", "network", "flag", False, "Import only devices with network information", "An asset is skipped if GLPI knows neither a hardware address nor an IP address of it.", None),
] + [("first", "first_" + k, "choice", "kind", label, "", [("kind", usual)] + [(x, SAYS[x]) for x in some]) for k, label, some, usual in NET] + [("first", "first_" + k, "choice", "kind", dict(inventory.LABELS)[k], "", FIRST) for k in inventory.SHARED]
GROUPS = [("read", "Reading", "Works with GLPI 9.5 and newer. Make a user of its own for NetMedic in GLPI. Its profile needs the right to read computers, network equipment, printers, phones and devices, and nothing else."),
          ("oauth", "Connect to GLPI (GLPI 11 and newer)", "Make an OAuth client in GLPI at Setup > OAuth Clients, with the grant \"Authorization Code\" and the scopes \"api\" and \"graphql\" (it tells the hardware addresses of network ports; without it, NetMedic knows only those of computers), and enter the redirect address below there. Then press Connect to GLPI, and sign in there as the user made for NetMedic. NetMedic never sees a password."),
          ("token", "API token (GLPI 9.5 and newer)", "The other way in, for a GLPI without OAuth. Turn the older API on in GLPI at Setup > General > API. With OAuth, this is only needed for the addresses of network ports, below."),
          ("net", "Network Address Synchronization", "Which IP and hardware addresses NetMedic takes from the network ports in GLPI. An address from GLPI never makes a device online: that takes an answer from the network. Trusted networks with fixed addresses are entered at Devices > GLPI > Static networks."),
          ("sync", "When", ""), ("what", "What is read", ""), ("use", "What NetMedic does with it", "Every change is noted at Devices > GLPI, and can be undone there."),
          ("bring", "Devices that are only in GLPI", "An imported device is only entered in the list. NetMedic neither watches nor scans it because of that, and never calls it offline before it has seen it."),
          ("first", "Which source counts more", "When several systems know something about the same device. What was entered in NetMedic by hand always counts most. Who uses a device, its processor, memory, storage and entity come only from GLPI. An address that somebody has entered, and one where NetMedic sees the device now, are not replaced by this.")]
RIGHT = {"computer": "computers", "networking": "network equipment", "printer": "printers", "phone": "phones", "peripheral": "devices", "monitor": "monitors"}
FOREVER = 10 * 365 * 86400


def lines(text):
    return list(dict.fromkeys(" ".join(x.split()).casefold() for x in text.split("\n") if x.strip()))


def below(path, wanted):
    """Is "Main office > Floor 2" this place, or a part of it? wanted: of lines(); a name alone fits at every level."""
    parts = [" ".join(p.split()).casefold() for p in path.split(">")]
    ways = {" > ".join(parts[:n]) for n in range(1, len(parts) + 1)} | set(parts)
    return any(re.sub(r"\s*>\s*", " > ", w) in ways for w in wanted)


class Glpi(Service):
    name, title, fields, groups, where = "glpi", "GLPI", FIELDS, GROUPS, ("url",)

    def __init__(self, links):
        self.scanned = None                                # the scan of the network after which GLPI was read
        self.deciding = threading.RLock()                  # which device is which asset is decided by one at a time. Take it before the lock of the list of devices
        self.repairing, self.planned = None, None          # the last repair that somebody has started, and the last plan of the page, see repair.py
        self.anew = False                                  # the ports are read again, even if they were read a short time ago
        self.progress, self.stopped = None, False          # how far the synchronization is; somebody wants it to end
        self.importing = None                              # the last import that somebody has started, see glpi_import.begin()
        super().__init__(links)
        self.access = glpi_oauth.Access(self)

    # --- settings

    def check(self, s):
        s["url"] = re.sub(r"/(?:apirest\.php|api\.php(?:/v[\d.]+)?)$", "", s["url"])
        if s["address"] and urlsplit(s["address"]).path not in ("", "/"):
            raise UserError("the address of NetMedic is only the beginning, such as https://netmedic.example.com")
        if s["on"] and not s["url"]:
            raise UserError("GLPI needs its address")
        if s["on"] and not s["kinds"]:
            raise UserError("choose at least one kind of asset")
        return s

    def load(self):
        super().load()
        self.older(self.stored())

    def stored(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                out = json.load(f)
            return out if isinstance(out, dict) else {}
        except (OSError, ValueError):
            return {}

    def older(self, stored, into=None):
        """Up to version 1.8.1 there was one switch for what is a choice now. It worked without a preview, so it still does."""
        if stored.get("adopt") is True and "bring" not in stored:
            (self.set if into is None else into).update(bring="found", preview=False)
        out = self.set if into is None else into           # up to version 1.12.0 only the addresses of phones were read, or, with the older API alone, all of them
        if "net_on" not in stored and (stored.get("phone_ips") is True or self.reads_all(out)):
            out["net_on"] = True

    @staticmethod
    def reads_all(s):
        return bool(s.get("url") and not s.get("client_id") and glpi_api.ways(s) == ["v1"])

    def outward(self, values):
        """If somebody has turned the ports off, that is written down where an update would turn them on. And the old name stays in the file, so that 1.12.0 still reads the phones after going back."""
        if values.get("net_on") and values.get("client_id"):
            values = dict(values, phone_ips=True)
        return dict(values, net_on=False) if not values.get("net_on") and self.reads_all({f[1]: values.get(f[1], f[3]) for f in self.fields}) else values

    def for_backup(self, private):
        return dict(super().for_backup(private), **({} if self.set["net_on"] or not self.reads_all(self.set) else {"net_on": False}))

    def cleaned(self, data):
        if isinstance(data, dict) and "phone_ips" in data:          # the name of this setting up to version 1.12.0
            data = dict({k: v for k, v in data.items() if k != "phone_ips"}, **({} if "net_on" in data else {"net_on": data["phone_ips"]}))
        out, old = super().cleaned(data), self.set
        if isinstance(data, dict) and "net_on" not in data and not old["url"] and self.reads_all(out):
            out["net_on"] = True                           # a new connection with the older API alone tells all addresses, as ever
        if out["client_id"] != old["client_id"]:           # another client: its secret and its access are other ones too
            out["refresh"] = ""
            if not (isinstance(data.get("client_secret"), str) and data["client_secret"].strip()):
                out["client_secret"] = ""
        if out["on"] and not glpi_api.ways(out) and not (old["on"] and (out["url"], out["client_id"], out["api"]) == (old["url"], old["client_id"], old["api"])):
            raise UserError("NetMedic has no access to GLPI yet; press \"Connect to GLPI\", or enter the API token of a user" if out["api"] != "v1" else "enter the API token of a user")
        return out

    def fitting(self, stored):
        out, missing = super().fitting({k: v for k, v in stored.items() if k not in ("adopt", "phone_ips")})
        self.older(stored, out)
        if self.set["refresh"] and (out["url"], out["client_id"]) == (self.set["url"], self.set["client_id"]):
            out["refresh"] = self.set["refresh"]           # GLPI replaces it each time, so the one in a backup is worth nothing any more
        if not glpi_api.ways(out):
            out["on"] = False
        return out, missing

    def begin(self, data, session, who):
        """An administrator has pressed "Connect to GLPI". data: the settings on the page, which are stored first. Returns what Access.begin() does."""
        with self.lock:
            s = self.cleaned(dict(data, on=False))
            self.keep(dict(s, on=self.on and bool(glpi_api.ways(s))))          # it is turned on when the access is there
            s = self.set
        if s["api"] == "v1":
            raise UserError("the settings say that NetMedic uses the older API; choose another one")
        return self.access.begin(s, session, who)

    def look_at(self, token):
        """Who is this in GLPI, and may this user do no more than read?"""
        c = glpi_api.Modern(dict(self.set), lambda fresh: token if not fresh else self._refused())
        c.open()
        self.guard(c, self.set)

    @staticmethod
    def _refused():
        raise UserError("GLPI does not accept the access that it has just given")

    def connected(self, refresh, who):
        with self.lock:
            self.keep(self.check(dict(self.set, refresh=refresh, on=True)))
        self.links.audit("settings", "Connected to GLPI", who, host_of(self.set["url"]))
        self.links.hurry(self)

    def renew(self, new, old):
        """GLPI has replaced the refresh token, or no longer accepts it (new is "")."""
        with self.lock:
            if self.set["refresh"] == old:                 # not with keep(): that would ask for the next round at once
                out, first = dict(self.set, refresh=new), {f[1]: f[3] for f in self.fields}
                settings.write_json(self.path, self.outward({k: v for k, v in out.items() if v != first[k]}))
                self.set = out

    def disconnect(self, who):
        """Forget the access. GLPI keeps its side until the client is deleted there or the access runs out."""
        with self.lock:
            out = dict(self.set, refresh="")
            self.keep(dict(out, on=out["on"] and bool(glpi_api.ways(out))))
        self.links.audit("settings", "Access to GLPI deleted", who, host_of(self.set["url"]))

    @staticmethod
    def guard(c, s):
        """Read-only is enforced on both sides: NetMedic sends nothing but questions, and it refuses a user who could do more."""
        if s["strict"] and c.may_change:
            raise UserError("the GLPI user%s could change %s, because of the profile%s. Use a user whose profile may only read. If you are still signed in to GLPI as somebody else, sign out there first" % (
                " " + c.user if c.user else "", " and ".join([", ".join(RIGHT[k] for k in c.may_change[:-1])] * (len(c.may_change) > 1) + [RIGHT[c.may_change[-1]]]), " " + c.profile if c.profile else ""))

    def view(self):
        s = self.set
        out = super().view()
        if not s["url"]:                                   # a new connection: it is proposed, and everybody can see it and turn it off
            for f in out["fields"]:
                f["value"] = True if f["key"] == "net_on" else f["value"]
        return dict(out, callback=glpi_oauth.CALLBACK, redirect=glpi_oauth.redirect(s), connected=bool(s["refresh"]), protected=not s["address"] or glpi_oauth.protected(s))

    def try_settings(self, data):
        """Test Connection: what works, step by step."""
        s, steps, step = self.cleaned(dict(data, on=False)), [], lambda ok, text: steps.append({"ok": ok, "text": text})
        if not s["url"]:
            raise UserError("enter the address of GLPI")
        same = (s["url"], s["client_id"], s["refresh"]) == (self.set["url"], self.set["client_id"], self.set["refresh"])
        if not same:
            s["refresh"] = ""
        c = None
        try:
            if not glpi_api.ways(s):
                try:
                    step(True, "GLPI answers, with the new API in version %s" % glpi_api.Modern(s).hello())
                except Refused as e:
                    if e.code != "signin":
                        raise
                    step(None, "%s. Its version will be known after that" % e)
                step(False, "NetMedic has no access yet: %s" % ("enter the API token of a user" if s["api"] == "v1" else "press \"Connect to GLPI\", or enter the API token of a user"))
                return steps
            c = glpi_api.connect(s, self.access.token)
            step(True, "Signed in to GLPI%s%s, with the %s API%s" % (" " + c.version if c.version else "", " as " + c.user if c.user else "", "older" if c.word == "v1" else "new", " in version " + c.api if c.word == "v2" else ""))
            if c.may_change is None:
                step(None, "GLPI does not say what the profile of this user may do. Check that it has only the right to read")
            elif c.may_change:
                step(False if s["strict"] else None, "The profile %s may also change %s in GLPI. NetMedic never does, but a user who can only read is safer" % (c.profile, ", ".join(RIGHT[k] for k in c.may_change)))
            else:
                step(True, "The profile %s can only read assets" % c.profile)
            if len([v for v in c.offered if v.split(".")[0] in glpi_api.MAJOR]) > 1:
                step(None, "This GLPI offers its API in the versions %s. NetMedic uses %s; they tell the same about assets, and another one can be chosen above" % (" and ".join(v for v in c.offered if v.split(".")[0] in glpi_api.MAJOR), c.api))
            for kind in s["kinds"]:
                n, words = c.count(kind), dict(glpi_api.KINDS)[kind]
                step(n is not None, "%s: %s" % (words, "%d" % n if n is not None else "this user may not read them"))
            step(None, "These are the numbers of GLPI. With the new API they include the trash and the templates, which NetMedic does not use. Devices > GLPI > Import shows after a synchronization what was left out, and why")
            if c.word == "v2":
                for ok, words in glpi_net.tried(c, s["kinds"]):
                    step(ok, "New API: " + words)
            if glpi_ports.wanted(s):
                for ok, words in glpi_ports.tried(s, self.guard):
                    step(ok, words)
        except UserError as e:
            step(False, without(e, *self.access.hidden(s)))
        finally:
            if c:
                c.close()
        return steps

    # --- in the background

    def every(self):
        return self.set["every"] * 60 or FOREVER

    def due(self, now):
        if self.set["every"]:
            return super().due(now)
        if not self.on or self.busy:
            return False
        r = self.links.db.one("SELECT next FROM service WHERE name = ?", self.name)          # by hand: only when somebody asks, and once at the beginning
        return not r or not r["next"]

    def also(self, now):
        last = getattr(self.links.monitor.devices, "last_scan", None)
        if last and last != self.scanned:
            self.scanned = last
            if self.set["after_scan"]:
                self.links.db.write(("UPDATE service SET next = NULL WHERE name = ?", (self.name,)))

    # --- how far it is, and stopping it

    def tell(self, text, n=0, of=0):
        self.progress = {"text": text, "n": n, "of": of, "since": (self.progress or {}).get("since") or time.time()}

    def cancelled(self):
        return self.stopped or self.links.monitor.stopping

    def cancel(self, who):
        if not self.busy:
            raise UserError("nothing is being synchronized now")
        self.stopped = True
        self.links.audit("data", "Synchronization with GLPI cancelled", who, "")

    def run(self):
        self.stopped = False
        try:
            return super().run()
        finally:
            self.progress, self.stopped, self.planned, self.anew = None, False, None, False

    def state(self):
        out = super().state()
        told = (out.get("info") or {}).get("addresses") or {}
        if self.on and self.set["net_on"] and out["status"] == "healthy" and told.get("problem"):
            out.update(status="attention", text="The assets were read, but not all network addresses")
        return out

    def moved(self):
        super().moved()
        self.links.db.write(("DELETE FROM phone_rule", ()), ("DELETE FROM net_rule", ()))

    def round(self, now):
        s, db = self.set, self.links.db
        self.tell("Reading the assets")
        c, before = glpi_api.connect(s, self.access.token), self.assets()
        try:
            self.guard(c, s)
            assets = c.read(s["kinds"], before if c.word == "v2" else None)
        finally:
            c.close()
        entities, places = lines(s["entities"]), lines(s["locations"])
        mine = [a for a in assets if (not entities or below(a["entity"], entities)) and (not places or below(a["location"], places))]
        if assets and not mine:
            raise UserError("none of the %d assets belongs to the chosen entities and locations; are their names right?" % len(assets))
        told = glpi_ports.supply(self, c, mine, before, now) if glpi_ports.wanted(s) else None
        if told:
            phones = [a for a in mine if a["kind"] == "Phone" and any(n["ips"] for n in a["nics"])]
            c.network.update(phone_count=len(phones), phones="Phones with port IP addresses: %d" % len(phones) if phones else "No phone IP addresses returned. Check network port access and phone records in GLPI.")
            if told["problem"] and not phones and any(a["kind"] == "Phone" for a in mine):
                c.hide("phone IP addresses")
        if self.cancelled():
            raise UserError("the synchronization was cancelled; what was known before stays")
        self.tell("Comparing with the list of devices")
        self.unwanted(mine, s["fields"], now)
        chosen = {a["ref"] for a in mine}
        keep = [("record", a["ref"], a["name"], a) for a in mine] + [("other", a["ref"], a["host"], {}) for a in assets if a["ref"] not in chosen]
        with self.deciding:                                # an import goes on before or after this, not in the middle
            db.write(("DELETE FROM remote WHERE service = 'glpi'", ()), *[("INSERT OR REPLACE INTO remote VALUES ('glpi', ?, ?, ?, ?, ?)", (kind, ref, name[:300], json.dumps(data), now)) for kind, ref, name, data in keep])
            if not c.cut:                                  # an asset that GLPI no longer has. The device keeps what it got from it
                seen = tuple(k + ":" for k in s["kinds"] if k not in c.denied)
                there = {a["ref"] for a in assets}
                gone = [r["ref"] for r in db.all("SELECT ref FROM link WHERE service = 'glpi'") if r["ref"].startswith(seen) and r["ref"] not in there]
                db.write(*[("DELETE FROM link WHERE service = 'glpi' AND ref = ?", (ref,)) for ref in gone])
            self.again = self.again or bool(c.left)        # the new API is asked for each asset; what did not fit into this round comes next
            matching.join(self.links, now)
            glpi_import.automatic(self.links, now)
            if s["associate"] and not c.cut and not c.left and "Phone" not in c.denied:
                from . import netrules, phone_match
                phone_match.automatic(self.links, now)
                netrules.automatic(self.links, now, repair.fresh_batch())
            filled = inventory.automatic(self.links, now)
            if told:
                told["filled"] = repair.automatic(self.links, now)
        if told:
            told["groups"] = repair.statistics(self.links, now)
        found = inventory.Book(self.links, now).counts()
        kinds = {}
        for a in assets:
            kinds.setdefault(a["kind"], []).append(a["ref"] in chosen)
        for kind, t in c.totals.items():
            t.update(outside=kinds.get(kind, []).count(False), used=kinds.get(kind, []).count(True))
        return {"addresses": told, "totals": c.totals, "offered": [v for v in c.offered if v.split(".")[0] in glpi_api.MAJOR], "network": c.network, "version": c.version, "api": c.api, "way": c.word, "user": c.user, "profile": c.profile, "reads_only": None if c.may_change is None else not c.may_change, "assets": len(mine), "left_out": len(assets) - len(mine), "linked": found["confirmed"], "possible": found["possible"], "conflicts": found["conflict"],
                "filled": filled, "hidden": c.hidden, "waiting": c.left, "cut": c.cut}

    def unwanted(self, assets, fields, now):
        """What the settings do not want of persons is not kept either, also not from earlier times. The list of changes still says that there was something."""
        if "text" not in fields:
            for a in assets:
                a["comment"] = ""
        if "user" not in fields:
            for a in assets:
                a.update(name=a["host"], label="", user="", login="")
            self.links.db.write(("DELETE FROM fact WHERE field = 'user' AND source = 'glpi'", ()), ("DELETE FROM ignored WHERE field = 'user'", ()),
                                ("UPDATE enrich SET before = '', after = '', fact = NULL, undone_by = CASE WHEN undone IS NULL THEN 'NetMedic' ELSE undone_by END, undone = coalesce(undone, ?) WHERE field = 'user'", (now,)))

    # --- what was read

    def assets(self):
        """{ref: asset} as the last synchronization read them."""
        return {r["ref"]: unify.stored_json(r["data"]) for r in self.links.db.all("SELECT ref, data FROM remote WHERE service = 'glpi' AND kind = 'record'")} if self.links.used() else {}

    def link(self, ref):
        """The page of an asset in GLPI."""
        kind, _, n = ref.partition(":")
        return "%s/front/%s.form.php?id=%s" % (self.set["url"], kind.lower(), n) if kind in glpi_api.ONE and n.isdigit() and self.set["url"] else ""

    def things(self):
        """For choosing an asset. The name of a person is not in there."""
        return [{"ref": a["ref"], "name": a["host"], "address": next((ip for n in a["nics"] for ip in n["ips"]), "")} for a in self.assets().values()]

    def route(self, c, what, key):
        if c.method == "POST" and what == "connect" and not key:
            body = c.body(200000)
            if not isinstance(body, dict) or set(body) != {"settings", "origin"} or not isinstance(body["origin"], str):
                raise UserError("bad request")
            where = str((body["settings"] if isinstance(body["settings"], dict) else {}).get("address") or "").strip().rstrip("/")
            if where and body["origin"].lower() != where.lower():
                raise UserError("open NetMedic at %s and press Connect to GLPI there; GLPI sends your browser back to that address" % where[:200])
            go, cookie = self.begin(body["settings"], c.handler.session_token(), c.who["name"])
            c.handler.send_json({"go": go}, (("Set-Cookie", c.handler.short_cookie(glpi_oauth.COOKIE, cookie, glpi_oauth.CALLBACK, glpi_oauth.MINUTES * 60)),))
            return None
        if c.method == "POST" and what == "disconnect" and not key:
            c.body()
            self.disconnect(c.who["name"])
            return dict(self.view(), now=c.now)
        return MISSING

    def clean_up(self, db, s, now, born):
        old = min(now - s["monitor_days"] * 86400, now - 730 * 86400)
        db.write(("DELETE FROM enrich WHERE time < ? AND field != 'import'", (old,)))
        if born:
            for table in ("fact", "ignored"):
                db.write(*[("DELETE FROM %s WHERE device = ? AND born = ?" % table, (r["device"], r["born"])) for r in db.all("SELECT DISTINCT device, born FROM " + table) if born.get(r["device"]) != r["born"]])
