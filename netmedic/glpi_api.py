"""Reading GLPI: its older API (v1, apirest.php) and the one that came with GLPI 11 (api.php, versions 2 and 3).

Both give the same here: a list of assets, each as one plain dictionary. Nothing in this file changes anything in GLPI.
The older API tells more: only there, a network port comes with its IP addresses. NetMedic therefore takes it first if it
has a token for it. What the new one tells about the network is in glpi_net.py. Neither way needs the password of a user: see glpi_oauth.py for the newer one.
"""
import datetime
import re
import time
from urllib.parse import urlencode

from . import glpi_net, unify
from .connections import Refused, host_of, patience, request, without
from .core import UserError
from .privacy import safe_note

KINDS = [("Computer", "Computers, laptops and servers"), ("NetworkEquipment", "Network equipment"), ("Printer", "Printers"), ("Phone", "Phones"), ("Peripheral", "Other devices"), ("Monitor", "Monitors")]
ONE = {"Computer": "Computer", "NetworkEquipment": "Network equipment", "Printer": "Printer", "Phone": "Phone", "Peripheral": "Device", "Monitor": "Monitor"}
MANY, PAGE = 20000, 200                                # assets of one kind; entries in one answer
PARTS = 200000                                         # rows of disks, memory and so on
BUDGET = 150                                           # seconds for the details of version 2 in one round; the rest comes in the next
# Adapters that say nothing about which machine it is: every computer with the same program has them.
VIRTUAL = re.compile(r"virtual(?!io)|vpn|tunnel|\btap\d*\b|\btun\d*\b|anyconnect|fortinet|globalprotect|pangp|wireguard|zerotier|tailscale|vethernet|\bveth|docker|\bbr-|virbr|vmnet|npcap|loopback|teredo|isatap|miniport|bluetooth|pseudo|wi-?fi direct", re.I)
# What manufacturers write where a serial number belongs.
NO_SERIAL = re.compile(r"^(?:0+|1234567890?|x+|n/?a|none|null|unknown|default( string)?|not (?:specified|applicable|available)|(?:system |chassis )?serial ?(?:number|no\.?)?|to be filled.*|o\.?e\.?m\.?|empty|invalid|[-. ]*)$", re.I)
MAJOR = ("2", "3")                                     # versions of the new API that NetMedic knows, the preferred one first: GLPI 12 has both, and what they tell about assets is the same
AWAY = ("disabled", "ERROR_LOGIN_WITH_TOKEN_DISABLED", "missing")          # this API is not there; the other one may be
RIGHTS, CHANGING = ("computer", "networking", "printer", "phone", "peripheral", "monitor"), 2 | 4 | 8 | 16 | 64 | 128 | 512 | 2048          # how GLPI names the rights to assets, and which bits are more than reading
WORDS = {
    "ERROR_GLPI_LOGIN_USER_TOKEN": "GLPI does not accept the API token of the user",
    "ERROR_WRONG_APP_TOKEN_PARAMETER": "GLPI does not know this application token",
    "ERROR_APP_TOKEN_PARAMETERS_MISSING": "GLPI wants an application token as well (Setup > General > API)",
    "ERROR_NOT_ALLOWED_IP": "GLPI does not let the address of the NetMedic server use its API; add it at Setup > General > API",
    "ERROR_LOGIN_WITH_TOKEN_DISABLED": "GLPI does not allow signing in to its API with a token; allow it at Setup > General > API",
}


def text(v, most=200):
    return safe_note(re.sub(r"\s+", " ", str(v if v is not None and v is not False else "")).strip())[:most]


def number(v):
    try:
        return max(0, int(float(v or 0)))
    except (TypeError, ValueError, OverflowError):
        return 0


def split_name(name):
    """("PC-ACCT-10", "Dana Reed") of "PC-ACCT-10 (Dana Reed)": the name of the machine, and what somebody wrote behind it."""
    m = re.match(r"^\s*([^()\[\]]*[^()\[\]\s])\s*[(\[]\s*(.*?)\s*[)\]]?\s*$", name or "")
    return (m.group(1), m.group(2)) if m else ((name or "").strip(), "")


def stamp(v):
    """A date of GLPI as "2027-01-15 08:30", or ""."""
    m = re.match(r"^(\d{4}-\d\d-\d\d)[T ](\d\d:\d\d)", str(v or ""))
    return "%s %s" % m.groups() if m and not m.group(1).startswith("0000") else ""


def asset(kind, key, name, **more):
    """One asset as NetMedic keeps it."""
    shown = text(name)
    host, label = split_name(shown)
    out = {"ref": "%s:%d" % (kind, key), "kind": kind, "name": shown or "%s %d" % (ONE[kind], key), "host": host, "label": label, "user": "", "login": "", "comment": "", "maker": "", "model": "", "serial": "", "asset": "", "type": "", "status": "", "location": "", "department": "", "entity": "",
           "os": "", "os_version": "", "cpu": "", "memory": 0, "disks": [], "nics": [], "uuid": "", "inventoried": "", "changed": "", "bought": "", "warranty": "", "supplier": ""}
    out.update(more)
    if NO_SERIAL.match(out["serial"]):
        out["serial"] = ""
    return out


def bought(x, supplier=""):
    """{"bought", "warranty", "supplier"} of what GLPI calls financial information: dates as 2027-01-15, "forever" for a warranty without an end. Prices and budgets are not taken over."""
    day = lambda *keys: next((m.group(0) for m in (re.match(r"^(?!0000)\d{4}-\d\d-\d\d", str(x.get(k) or "")) for k in keys) if m), "")          # noqa: E731
    out, start = {"bought": day("buy_date", "date_buy") or day("delivery_date", "date_delivery") or day("use_date", "date_use"), "warranty": "", "supplier": text(supplier, 100)}, day("warranty_date", "date_warranty")
    months = x.get("warranty_duration")
    months = int(months) if isinstance(months, (int, str)) and re.match(r"^-?\d{1,4}$", str(months)) else 0
    if months == -1:
        out["warranty"] = "forever"
    elif start and months > 0:
        try:
            datetime.date(*map(int, start.split("-")))         # ValueError if there is no such day
            y, m = divmod(int(start[:4]) * 12 + int(start[5:7]) - 1 + months, 12)
            last = (datetime.date(y + (m + 1) // 12, (m + 1) % 12 + 1, 1) - datetime.timedelta(days=1)).day
            out["warranty"] = datetime.date(y, m + 1, min(last, int(start[8:]))).isoformat()
        except ValueError:
            pass
    return out


def nic(name, mac, ips=(), host="", kind=""):
    ips = [ip for ip in dict.fromkeys(unify.plain_ip(i) for i in ips) if ip and not ip.startswith(("169.254.", "fe80:"))]
    return {"name": text(name, 100), "mac": unify.clean_mac(str(mac or "")) or "", "ips": ips[:20], "host": text(host, 253).lower(), "kind": kind, "virtual": bool(VIRTUAL.search(str(name or "")))}


def cpus(found):
    """[(name, cores)] in one line: "2 x Example CPU 3.0 GHz"."""
    out = {}
    for name in found:
        out[name] = out.get(name, 0) + 1
    return ", ".join("%s%s" % ("%d x " % n if n > 1 else "", name) for name, n in out.items() if name)[:200]


def writable(profile, depth=0):
    """Which kinds of assets this profile may change, as GLPI describes it: a list of names. None: it does not say."""
    if not isinstance(profile, dict) or depth > 3:
        return None
    have = {k: v for k, v in profile.items() if k in RIGHTS and str(v).isdigit()}
    if have:
        return sorted(k for k, v in have.items() if int(v) & CHANGING)
    return next((x for x in (writable(v, depth + 1) for v in profile.values()) if x is not None), None)


class Client:
    """What both ways have in common. s: the settings."""
    word = ""

    def __init__(self, s):
        self.s, self.base, self.head, self.hidden, self.version, self.api, self.left = s, "", {}, [], "", "", 0
        self.denied, self.cut = [], False                  # kinds that may not be read; were there more than NetMedic reads?
        self.totals, self.total, self.offered, self.network = {}, 0, [], {}          # {kind: how many GLPI has, and why some are not used}; the versions that this GLPI has; what it says about the network, see glpi_net.py
        self.user, self.profile, self.may_change = "", "", None          # who NetMedic is there, and what this person could change: names, or None if GLPI does not say

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, *a):
        self.close()

    def close(self):
        pass

    def secrets(self):
        return [self.s[k] for k in ("app_token", "user_token", "client_secret", "refresh")] + [x for v in self.head.values() for x in (v, v.split(" ")[-1])]

    def refused(self, words, status, headers=None, code=""):
        return Refused(without(words, *self.secrets()), status, patience(headers) if headers else None, code)

    def ask(self, url, **more):
        return request(url, self.s["ca"], self.s["plain"], **more)

    def usable(self, kind, found):
        """[(kind, row)] without the trash and the templates of GLPI. Its own numbers count both, so they are written down."""
        trash = [x for x in found.values() if number(x.get("is_deleted"))]
        models = [x for x in found.values() if number(x.get("is_template")) and not number(x.get("is_deleted"))]
        rows = [(kind, x) for x in found.values() if not number(x.get("is_deleted")) and not number(x.get("is_template"))]
        self.totals[kind] = {"total": max(self.total, len(found)), "trash": len(trash), "templates": len(models), "read": len(rows)}
        self.cut = self.cut or len(found) >= MANY
        return rows

    def hide(self, what):
        if what not in self.hidden:
            self.hidden.append(what)


class Legacy(Client):
    """apirest.php: GLPI 9.5 and 10, and GLPI 11 where it is still turned on."""
    word = "v1"
    KEYS = ["users_id", "groups_id", "manufacturers_id", "states_id", "locations_id", "entities_id"]

    def open(self):
        s, head = self.s, {}
        if s["app_token"]:
            head["App-Token"] = s["app_token"]
        for n, path in enumerate(("/apirest.php", "/api.php/v1")):                             # the second one: GLPI 11
            self.base, self.head = s["url"] + path, dict(head, Authorization="user_token " + s["user_token"])
            try:
                answer, _ = self.call("GET", "initSession")
                if not isinstance(answer, dict) or not isinstance(answer.get("session_token"), str):
                    raise self.refused("%s does not answer like GLPI; is the address right?" % host_of(s["url"]), 0, code="missing")
                break
            except Refused as e:
                if e.code != "missing" or n:
                    raise
        self.head = dict(head, **{"Session-Token": answer["session_token"]})
        self.api = "1"
        for method, path, data in (("POST", "changeActiveEntities", {"entities_id": "all", "is_recursive": True}),):
            try:
                self.call(method, path, data=data)             # only for this session: otherwise GLPI shows the first entity alone
            except Refused:
                pass
        try:
            config = self.call("GET", "getGlpiConfig")[0]
            self.version = text(((config or {}).get("cfg_glpi") or {}).get("version"), 20) if isinstance(config, dict) else ""
        except (Refused, AttributeError):
            pass
        try:
            session = (self.call("GET", "getFullSession")[0] or {}).get("session") or {}
            self.user, profile = text(session.get("glpifriendlyname") or session.get("glpiname"), 100), session.get("glpiactiveprofile")
            self.profile, self.may_change = text(profile.get("name"), 100) if isinstance(profile, dict) else "", writable(profile)
        except (Refused, AttributeError):
            pass

    def close(self):
        if "Session-Token" in self.head:
            try:
                self.call("GET", "killSession")
            except UserError:
                pass

    def call(self, method, path, query=None, data=None):
        status, headers, answer = self.ask("%s/%s%s" % (self.base, path, "?" + urlencode(query) if query else ""), method=method, data=data, headers=self.head, **({} if data is not None else {"kind": "application/json"}))
        if status in (200, 206):
            if answer is None and path != "killSession":
                raise self.refused("%s does not answer like GLPI; is the address right?" % host_of(self.s["url"]), status, code="missing")
            return answer, headers
        code, said = (str(answer[0]), str(answer[1])) if isinstance(answer, list) and len(answer) > 1 else ("", "")
        said = said.split("; view documentation")[0]
        if "API disabled" in said:
            raise self.refused("the API of GLPI is turned off; turn it on at Setup > General > API", status, code="disabled")
        if not code and status == 404:
            raise self.refused("%s has no API of GLPI there; is the address right?" % host_of(self.s["url"]), status, code="missing")
        words = WORDS.get(code) or ("the user of NetMedic may not read this in GLPI (%s)" % path if status == 403 else "GLPI says: " + said if said else "%s answers with status %d" % (host_of(self.s["url"]), status))
        raise self.refused(words, status, headers, code)

    def pages(self, kind, keys=(), more=(), most=MANY, size=PAGE):
        """Every entry of one kind, with the names of what its numbers mean in "_keys_names"."""
        out, at, self.total = {}, 0, 0
        while len(out) < most:
            query = [("range", "%d-%d" % (at, at + size - 1)), ("get_hateoas", 0)] + [("add_keys_names[%d]" % i, k) for i, k in enumerate(keys)] + list(more)
            try:
                got, headers = self.call("GET", kind + "/", query)
            except Refused as e:
                if e.code == "ERROR_RANGE_EXCEED_TOTAL":
                    break
                raise
            if not isinstance(got, list):
                raise self.refused("GLPI answers in a way that NetMedic does not know (%s)" % kind, 0)
            out.update({x["id"]: x for x in got if isinstance(x, dict) and isinstance(x.get("id"), int)})
            at += size
            m = re.search(r"/(\d+)\s*$", headers.get("Content-Range") or "")
            self.total = int(m.group(1)) if m else len(out)
            if not got or at >= (self.total if m else 0):
                break
        return out

    def extra(self, kind, words, keys=(), most=PARTS):
        """The same for what is good to have: without the right to read it, it is only missing."""
        try:
            return self.pages(kind, keys, most=most, size=1000)
        except Refused as e:
            if e.status not in (400, 401, 403, 404):
                raise
            self.hide(words)
            return {}

    def count(self, kind):
        """How many there are, or None if that may not be read."""
        try:
            got, headers = self.call("GET", kind + "/", [("range", "0-0"), ("get_hateoas", 0)])
        except Refused as e:
            if e.code == "ERROR_RANGE_EXCEED_TOTAL":
                return 0
            if e.status in (400, 401, 403, 404):
                return None
            raise
        m = re.search(r"/(\d+)\s*$", headers.get("Content-Range") or "")
        return int(m.group(1)) if m else len(got or [])

    def _paths(self, kind, words):
        return {i: text(x.get("completename") or x.get("name"), 500) for i, x in self.extra(kind, words).items()}

    def _people(self, keys):
        """{number: "Dana Reed"} of those users to whom something is assigned, and of nobody else."""
        out, keys = {}, sorted(keys)
        for at in range(0, len(keys), 50):
            query = [q for n, k in enumerate(keys[at:at + 50]) for q in (("items[%d][itemtype]" % n, "User"), ("items[%d][items_id]" % n, k))]
            try:
                got = self.call("GET", "getMultipleItems", query + [("get_hateoas", 0)])[0]
            except Refused:
                return out                                 # the names as GLPI writes them have to do
            for x in got if isinstance(got, list) else ():
                if isinstance(x, dict) and isinstance(x.get("id"), int):
                    out[x["id"]] = text("%s %s" % (x.get("firstname") or "", x.get("realname") or ""))
        return out

    def read(self, kinds, before=None):
        """[asset] of these kinds. before: not needed here, because everything comes in long lists."""
        rows, self.denied, self.cut = [], [], False
        denied = self.denied
        for kind in kinds:
            low = kind.lower()
            keys = self.KEYS + [low + "types_id", low + "models_id"]
            try:
                found = self.pages(kind, keys, [("with_networkports", 1)])
            except Refused as e:
                if e.status not in (401, 403) and e.code != "ERROR_ITEMTYPE_NOT_FOUND_NOR_COMMONDBTM":
                    raise
                denied.append(kind)
                continue
            rows += self.usable(kind, found)
        if denied and len(denied) == len(kinds):
            raise UserError("the user of NetMedic may not read any assets in GLPI; give its profile the right to read them")
        for kind in denied:
            self.hide(dict(KINDS)[kind].lower())
        paths = {"locations_id": self._paths("Location", "locations"), "entities_id": self._paths("Entity", "entities"), "groups_id": self._paths("Group", "groups")}
        people = self._people({x["users_id"] for _, x in rows if isinstance(x.get("users_id"), int) and x["users_id"] > 0})
        out, bare = {}, False
        for kind, x in rows:
            names, low = x.get("_keys_names") if isinstance(x.get("_keys_names"), dict) else {}, kind.lower()

            def named(key):
                n = x.get(key)
                if isinstance(n, str) and not n.isdigit():
                    return text(n, 500)
                n = number(n)
                return (paths.get(key, {}).get(n) or text(names.get(key), 500)) if n or key == "entities_id" else ""
            ports = self._ports(x.get("_networkports"))
            bare = bare or ports is None
            a = asset(kind, x["id"], x.get("name"), user=people.get(x.get("users_id")) or named("users_id"), login=text(x.get("contact")), comment=text(x.get("comment"), 500), maker=named("manufacturers_id"), model=named(low + "models_id"), serial=text(x.get("serial")), asset=text(x.get("otherserial")),
                      type=named(low + "types_id"), status=named("states_id"), location=named("locations_id"), department=named("groups_id"), entity=named("entities_id"), uuid=text(x.get("uuid"), 60).lower(), inventoried=stamp(x.get("last_inventory_update")), changed=stamp(x.get("date_mod")), nics=ports or [])
            out[a["ref"]] = a
        if bare:
            self.hide("network ports")
        self._parts(out)
        return list(out.values())

    @staticmethod
    def _ports(ports):
        """The network cards of an asset, or None if they may not be read. GLPI sorts them by their kind."""
        if not isinstance(ports, dict) or "error" in ports:
            return [] if ports == [] else None
        out = []
        for kind, rows in ports.items():
            for p in rows.values() if isinstance(rows, dict) else rows if isinstance(rows, list) else ():
                if not isinstance(p, dict) or kind == "NetworkPortLocal":
                    continue
                if number(p.get("is_deleted")):
                    continue
                names, nets = p.get("NetworkName") or [], {}
                if isinstance(names, dict):
                    names = [names] if "IPAddress" in names or "name" in names else list(names.values())
                names = [v for v in names if isinstance(v, dict) and not number(v.get("is_deleted"))] if isinstance(names, list) else []
                addresses = []
                for named in names:
                    ips = named.get("IPAddress") or []
                    if isinstance(ips, dict):
                        ips = [ips] if "name" in ips else list(ips.values())
                    if isinstance(ips, list):
                        for i in (i for i in ips if isinstance(i, dict) and not number(i.get("is_deleted"))):
                            addresses.append(i.get("name"))
                            net = next((n for n in i.get("IPNetwork") or () if isinstance(n, dict)), None) if isinstance(i.get("IPNetwork"), list) else None
                            if net:
                                nets[unify.plain_ip(i.get("name"))] = [text(net.get("netmask"), 45), unify.plain_ip(net.get("gateway")), text(net.get("name"), 60)]
                named = names[0] if names else {}
                far = named.get("FQDN") if isinstance(named.get("FQDN"), dict) else {}
                card = nic(p.get("name"), p.get("mac"), addresses, ".".join(str(v) for v in (named.get("name"), far.get("fqdn")) if v), str(kind).replace("NetworkPort", "").lower())
                card.update({k: v for k, v in (("port", number(p.get("netport_id"))), ("far", number(p.get("networkports_id_opposite"))), ("nets", {ip: n for ip, n in nets.items() if ip in card["ips"]})) if v})
                out.append(card)
        return out[:600]

    def _parts(self, out):
        """Operating system, processors, memory and disks: lists of their own, each row with the asset that it belongs to."""
        whose = lambda x: out.get("%s:%s" % (x.get("itemtype"), x.get("items_id"))) if not number(x.get("is_deleted")) else None
        name = lambda x, k: text((x.get("_keys_names") or {}).get(k)) if number(x.get(k)) and isinstance(x.get("_keys_names"), dict) else ""
        for x in self.extra("Item_OperatingSystem", "operating systems", ("operatingsystems_id", "operatingsystemversions_id")).values():
            a = whose(x)
            if a:
                a.update(os=name(x, "operatingsystems_id"), os_version=name(x, "operatingsystemversions_id"))
        found = {}
        for x in self.extra("Item_DeviceProcessor", "processors", ("deviceprocessors_id",)).values():
            a = whose(x)
            if a:
                found.setdefault(a["ref"], []).append(name(x, "deviceprocessors_id"))
        for ref, names in found.items():
            out[ref]["cpu"] = cpus(names)
        for x in self.extra("Item_DeviceMemory", "memory").values():
            a = whose(x)
            if a:
                a["memory"] += number(x.get("size"))
        for x in self.extra("Item_Disk", "storage").values():
            a = whose(x)
            if a and number(x.get("totalsize")) and len(a["disks"]) < 24:
                a["disks"].append([text(x.get("mountpoint") or x.get("name") or x.get("device"), 60), number(x["totalsize"])])
        for x in self.extra("Infocom", "dates of purchase and warranty", ("suppliers_id",)).values():
            a = whose(x)
            if a:
                a.update(bought(x, name(x, "suppliers_id")))


class Modern(Client):
    """api.php with OAuth: GLPI 11 and newer. access(fresh): gives a token that is valid now, see glpi_oauth.py."""
    word = "v2"

    def __init__(self, s, access=None):
        super().__init__(s)
        self.access = access

    def hello(self):
        """The version of the API that is used here, of those that this GLPI offers.

        GLPI tells them at /api.php/, also to somebody who has not signed in. /api.php/v2/ is no address of its own in GLPI 11
        and 12: they answer with 401 there, and with 404 after signing in. It is only asked if the first one says nothing."""
        s, first = self.s, 0
        for path in ("/api.php/", "/api.php/v2/"):
            status, headers, hello = self._get(s["url"] + path)
            if status == 200 and isinstance(hello, dict) and isinstance(hello.get("api_versions"), list):
                break
            if status not in (200, 400, 404):
                raise self._trouble(status, headers, hello)
            first = first or status
        else:
            raise self._missing(first)
        offered = self.offered = [text(v.get("version"), 20) for v in hello["api_versions"] if isinstance(v, dict)]
        first = s.get("version", "auto")
        for major in sorted(MAJOR, key=lambda v: v != first):
            fitting = [v for v in offered if v.split(".")[0] == major]
            if fitting:
                self.api, self.base = max(fitting, key=lambda v: [number(p) for p in v.split(".")]), s["url"] + "/api.php/v" + major
                return self.api
        newer = ", ".join(text(v, 20) for v in offered if v.split(".")[0] not in ("", "1"))[:100]
        raise self.refused("this GLPI offers its API in version %s, but NetMedic knows only %s" % (newer, " and ".join(MAJOR)) if newer else "%s has no new API there; that needs GLPI 11 or newer" % host_of(s["url"]), status, code="missing")

    def awake(self):
        """Raises Refused if GLPI is not well. Asked without the access, before a refresh token is used: it works only once, and an answer that gets lost would cost the access for good."""
        status, headers, answer = self.ask(self.s["url"] + "/api.php/")
        well = status == 401 or isinstance(answer, dict) and (isinstance(answer.get("api_versions"), list) if status == 200 else "status" in answer or "title" in answer)
        if not well or status >= 500 or status == 429:
            raise self._missing(status) if status in (200, 404) else self._trouble(status, headers, answer)

    def _missing(self, status):
        host = host_of(self.s["url"])
        return self.refused("%s does not answer like GLPI; is the address right?" % host if status == 200 else "%s has no new API there (status %d); that needs GLPI 11 or newer. Is the address right?" % (host, status), status, code="missing")

    def _get(self, where, **more):
        """One request, with the access if there is one. GLPI answers with 400 "Invalid OAuth token" when its hour is over; then it is asked again, once, with a new one."""
        old = lambda status, answer: status == 401 or status == 400 and isinstance(answer, dict) and "token" in str(answer.get("title")).lower()
        status, headers, answer = self.ask(where, headers=self.head, **more)
        if self.head and old(status, answer):
            self.head = {"Authorization": "Bearer " + self.access(True)}
            status, headers, answer = self.ask(where, headers=self.head, **more)
            status = 401 if old(status, answer) else status
        return status, headers, answer

    def _trouble(self, status, headers, answer, path=""):
        """What it means that GLPI does not answer a question. Each status has its own reason: only 404 says that something is not there."""
        host, code = host_of(self.s["url"]), ""
        title, detail = [answer[k] if isinstance(answer, dict) and isinstance(answer.get(k), str) else "" for k in ("title", "detail")]
        if status == 401:
            code, words = "signin", "GLPI does not accept the access of NetMedic (status 401); press \"Connect to GLPI\" in the settings again" if self.head else "GLPI answers, but it tells nothing without signing in (status 401)"
        elif status == 403 and "disabled" in detail.lower():
            code, words = "disabled", "the new API of GLPI is turned off; turn it on at Setup > General > API"
        elif status == 403 and "scope" in detail.lower():
            code, words = "scope", "this OAuth client may not use the API; allow the scope \"api\" for it in GLPI"
        elif status == 403:
            words = "the user of NetMedic may not read this in GLPI (%s)" % path if path else "%s refuses its API to NetMedic (status 403); is the API turned on at Setup > General > API, and may the NetMedic server use it?" % host
        elif status == 429:
            words = "GLPI gets too many requests at the moment (status 429); try again later"
        elif status >= 500:
            words = "%s answers with status %d; something is wrong there, and the log of GLPI may say what" % (host, status)
        else:
            said = text("%s %s" % (title, detail))
            words = "GLPI says: " + said if said else "%s answers with status %d" % (host, status)
        return self.refused(words, status, headers, code)

    def at_least(self, *v):
        return tuple(number(p) for p in self.api.split("."))[:2] >= v

    def open(self):
        self.head = {"Authorization": "Bearer " + self.access(False)}          # first: a server may want it even for the question after the version
        self.hello()
        try:
            session = self.call("session")[0]
            profile = session.get("active_profile")
            self.user, self.profile, self.may_change = text(session.get("friendly_name") or session.get("name"), 100), text(profile.get("name"), 100) if isinstance(profile, dict) else "", writable(profile)
        except AttributeError:
            pass
        except Refused as e:
            if e.status not in (400, 403, 404) or e.code in ("scope", "disabled"):
                raise

    def call(self, path, query=None):
        """One request. This method knows nothing but GET, and the only other one is ask_ports() of glpi_net.py: this class cannot change anything."""
        status, headers, answer = self._get("%s/%s%s" % (self.base, path, "?" + urlencode(query) if query else ""))
        if status in (200, 206):
            return answer, headers
        raise self._trouble(status, headers, answer, path)

    def pages(self, path, more=(), most=MANY, size=PAGE):
        out, at, self.total = {}, 0, 0
        while len(out) < most:                             # sorted: without that, a list in parts may show an entry twice and another one never
            got, headers = self.call(path, [("start", at), ("limit", size), ("sort", "id")] + list(more))
            if not isinstance(got, list):
                raise self.refused("GLPI answers in a way that NetMedic does not know (%s)" % path, 0)
            out.update({x["id"]: x for x in got if isinstance(x, dict) and isinstance(x.get("id"), int)})
            at += size
            m = re.search(r"/(\d+)\s*$", headers.get("Content-Range") or "")
            self.total = int(m.group(1)) if m else len(out)
            if not got or (at >= self.total if m else len(got) < size):
                break
        return out

    def extra(self, path, words, more=()):
        try:
            return self.pages(path, more)
        except Refused as e:
            if e.status not in (400, 403, 404):
                raise
            self.hide(words)
            return {}

    def count(self, kind):
        try:
            got, headers = self.call("Assets/" + kind, [("start", 0), ("limit", 1)])
        except Refused as e:
            if e.status in (400, 403, 404):
                return None
            raise
        m = re.search(r"/(\d+)\s*$", headers.get("Content-Range") or "")
        return int(m.group(1)) if m else len(got or [])

    def read(self, kinds, before=None):
        """[asset]. before: {ref: asset} of the last time: the details of an asset are asked for again only when it was changed."""
        rows, self.denied, self.cut, before = [], [], False, before or {}
        denied = self.denied
        for kind in kinds:
            try:
                rows += self.usable(kind, self.pages("Assets/" + kind))
            except Refused as e:
                if e.status not in (403, 404):
                    raise
                denied.append(kind)
        if denied and len(denied) == len(kinds):
            raise UserError("the user of NetMedic may not read any assets in GLPI; give its profile the right to read them")
        for kind in denied:
            self.hide(dict(KINDS)[kind].lower())
        places = {i: text(x.get("completename") or x.get("name"), 500) for i, x in self.extra("Dropdowns/Location", "locations").items()}
        of = lambda x, k: x.get(k) if isinstance(x.get(k), dict) else {}
        wanted, people = sorted({of(x, "user")["id"] for _, x in rows if isinstance(of(x, "user").get("id"), int)}), {}
        for at in range(0, len(wanted), 100):
            found = self.extra("Administration/User", "users", [("filter", "id=in=(%s)" % ",".join(map(str, wanted[at:at + 100])))])
            people.update({i: text("%s %s" % (x.get("firstname") or "", x.get("realname") or "")) for i, x in found.items()})
            if not found:
                break
        out, end = [], time.time() + BUDGET
        self.gone, self.left = set(), 0
        cards, agents = glpi_net.ports(self, [k for k in kinds if k not in denied]), glpi_net.agents(self)
        for kind, x in rows:
            groups = x.get("group") if isinstance(x.get("group"), list) else [x.get("group")]
            place = of(x, "location")
            a = asset(kind, x["id"], x.get("name"), user=people.get(of(x, "user").get("id")) or text(of(x, "user").get("name") or of(x, "user").get("username")), login=text(x.get("contact")), comment=text(x.get("comment"), 500), maker=text(of(x, "manufacturer").get("name")), model=text(of(x, "model").get("name")), serial=text(x.get("serial")), asset=text(x.get("otherserial")),
                      type=text(of(x, "type").get("name")), status=text(of(x, "status").get("name")), location=places.get(place.get("id")) or text(place.get("completename") or place.get("name"), 500), department=next((text(g.get("completename") or g.get("name")) for g in groups if isinstance(g, dict)), ""),
                      entity=text(of(x, "entity").get("completename") or of(x, "entity").get("name"), 500), uuid=text(x.get("uuid"), 60).lower(), inventoried=stamp(x.get("last_inventory_update")), changed=str(x.get("date_mod") or "")[:25])
            old = before.get(a["ref"]) or {}
            agent = agents.get(a["ref"]) or {}
            same = old.get("complete") and old.get("changed") == a["changed"] and (not self.s.get("files") or not agent or old.get("filed") is not None)
            if same or kind != "Monitor" and time.time() >= end:
                a.update({k: old[k] for k in ("os", "os_version", "cpu", "memory", "disks") if k in old}, cards=old.get("cards", old.get("nics", [])), filed=old.get("filed") if self.s.get("files") else None, complete=bool(same))
                self.left += not same
            elif kind != "Monitor":
                self._parts(a, "Assets/%s/%d/" % (kind, x["id"]))
                a["filed"] = glpi_net.filed(self, agent["id"]) if self.s.get("files") and agent else None
            self._bought(a, old, "Assets/%s/%d/" % (kind, x["id"]), x["id"], end)
            a["nics"] = glpi_net.merged(a.get("filed") or [], cards.get(a["ref"], []), a.get("cards", []), agent.get("nics", []))
            out.append(a)
        return out

    def _list(self, path, part, words):
        """A list below one asset. An address that GLPI does not have is not asked for again."""
        if part in self.gone:
            return []
        try:
            got = self.call(path + part, [("start", 0), ("limit", 100)])[0]
            return [x for x in got if isinstance(x, dict) and not x.get("is_deleted")] if isinstance(got, list) else []
        except Refused as e:
            if e.status not in (400, 403, 404):
                raise
            self.gone.add(part)
            self.hide(words)
            return []

    def _bought(self, a, old, path, key, end):
        """Dates of purchase and warranty. To change them does not change the asset itself in GLPI, so they are read again once a week, not for all assets on the same day."""
        week = int(time.time() // 86400 + key) // 7
        a.update({k: old[k] for k in ("bought", "warranty", "supplier", "dated") if k in old})
        if old.get("dated") == week or "Infocom" in self.gone:
            return
        if time.time() >= end:
            self.left += bool(a.get("complete") or a["kind"] == "Monitor")          # otherwise it is counted already
            return
        try:
            got = self.call(path + "Infocom")[0]
        except Refused as e:
            if e.status not in (400, 403, 404):
                raise
            got = {}                                       # 404: nothing was entered for this asset
            if e.status != 404:
                self.gone.add("Infocom")
                self.hide("dates of purchase and warranty")
                return
        got = got if isinstance(got, dict) else {}
        a.update(bought(got, got["supplier"].get("name") if isinstance(got.get("supplier"), dict) else ""), dated=week)

    def _parts(self, a, path):
        name = lambda x, k: text(x[k].get("name") or x[k].get("designation")) if isinstance(x.get(k), dict) else ""
        system = self._list(path, "OSInstallation", "operating systems") if self.at_least(2, 2) else []
        if system:
            a.update(os=name(system[0], "operatingsystem"), os_version=name(system[0], "version"))
        a["cpu"] = cpus([name(x, "processor") for x in self._list(path, "Component/Processor", "processors")])
        a["memory"] = sum(number(x.get("size")) for x in self._list(path, "Component/Memory", "memory"))
        a["cards"] = [nic(name(x, "network_card"), x.get("mac")) for x in self._list(path, "Component/NetworkCard", "network cards")]
        if self.at_least(2, 3):
            a["disks"] = [[text(x.get("mount_point") or x.get("name") or x.get("device"), 60), number(x.get("total_size"))] for x in self._list(path, "Volume", "storage") if number(x.get("total_size"))][:24]
        a["complete"] = True


def ways(s):
    """Which of the two APIs these settings allow, the better one first: "v1", "v2"."""
    if s.get("net_on") and s["api"] == "auto" and s["client_id"] and s["client_secret"] and s["refresh"]:
        return ["v2"]                                      # the older API is asked for the ports with the same access
    return ["v1"] * bool(s["user_token"] and s["api"] != "v2") + ["v2"] * bool(s["client_id"] and s["client_secret"] and s["refresh"] and s["api"] != "v1")


def connect(s, access):
    """A client that is signed in. If the first way is not available at this server, the next one is tried."""
    ways_ = [Legacy(s) if w == "v1" else Modern(s, access) for w in ways(s)]
    if not ways_:
        raise UserError("NetMedic has no access to GLPI yet; %s" % ("enter the API token of a user" if s["api"] == "v1" else "press \"Connect to GLPI\" in the settings"))
    for n, c in enumerate(ways_):
        try:
            c.open()
            return c
        except Refused as e:
            if e.code not in AWAY or n == len(ways_) - 1:
                raise
