"""A simulated GLPI for tests: the older API (apirest.php), the new one (api.php/v2) and OAuth, as far as NetMedic talks to them.

It follows the public documentation and the public source of GLPI 10, 11 and 12; it was not compared with a running GLPI. Nothing
leaves this computer, and every name, number, token and password here is made up.

Which addresses the new API has is as in ApiController.php and Router.php of GLPI 11.0.0 to 12.0.3: "/api.php/" tells the versions
to everybody. "/api.php/v2/" is no address of its own there: without an access it answers with 401, and with one with 404.
"""
import base64
import hashlib
import json
import re
import secrets
import time
from urllib.parse import parse_qs, urlencode, urlsplit

from sim_services import Site

APP, TOKEN = "app-token-for-tests-0123456789abcdef", "user-token-for-tests-0123456789abcdef"
CLIENT, SECRET = "client-0123456789abcdef", "client-secret-for-tests-0123456789"
NAMES = {"computer": "Computer", "networkequipment": "NetworkEquipment", "printer": "Printer", "phone": "Phone", "peripheral": "Peripheral", "monitor": "Monitor"}
LISTS = {"users_id": "User", "groups_id": "Group", "manufacturers_id": "Manufacturer", "states_id": "State", "locations_id": "Location", "entities_id": "Entity", "suppliers_id": "Supplier", "operatingsystems_id": "OperatingSystem", "operatingsystemversions_id": "OperatingSystemVersion", "deviceprocessors_id": "DeviceProcessor"}


class Glpi(Site):
    """asset() enters something; the attributes say how this GLPI is set up."""

    def __init__(self, port=0, version="10.0.18", api="2.3.0", cert=None):
        self.version, self.api = version, api              # api: the versions of the new one, as "2.3.0 3.0.0" for GLPI 12; "": a GLPI without it
        self.enabled, self.root_open, self.root_status, self.welcome, self.bad_token, self.scopes = True, True, None, ("",), 400, True          # root_open: are the versions told to everybody? welcome: where they are told
        self.questions = []                                # what was asked with GraphQL
        self.graphql, self.agents = True, {}               # is the scope "graphql" ticked at the OAuth client? {number of an agent: {"itemtype", "items_id", "remote_address", "file"}}
        self.legacy, self.need_app, self.by_token = True, False, True
        self.rights = {"computer": 1, "networking": 1, "printer": 1, "phone": 1, "peripheral": 1, "monitor": 1}
        self.tells_rights, self.forbidden, self.sessions = True, set(), {}
        self.tables, self.ports, self.next = {"Entity": {0: {"id": 0, "name": "Example Company", "completename": "Example Company"}}}, {}, 100
        self.nets, self.cables, self.names = {}, {}, {}    # {IP address: (netmask, gateway, name of the network)}; {number of a port: the one at the other end}; {number of a port: (network name, domain)}
        self.bare_lists, self.no_single, self.trouble = False, False, []          # do lists leave the ports out? may single assets not be read? answers that come before the right one: (part of the path, status, headers)
        self.redirects, self.grants, self.codes, self.tokens, self.refreshes = [], ["authorization_code"], {}, {}, {}
        self.person, self.consent, self.body_kinds = "netmedic", True, ("application/json", "application/x-www-form-urlencoded")
        super().__init__(port, cert)

    # --- entering things

    def number(self):
        self.next += 1
        return self.next

    def named(self, table, name, **more):
        """The number of a manufacturer, a location ("Main office > Floor 1") and so on. It is made if it is not there."""
        if not name:
            return 0
        rows = self.tables.setdefault(table, {})
        for i, x in rows.items():
            if name in (x.get("completename"), x["name"]):
                x.update(more)
                return i
        i = self.number()
        rows[i] = dict({"id": i, "name": name.split(" > ")[-1], "completename": name}, **more)
        return i

    def user(self, name, first="", last=""):
        return self.named("User", name, **({"firstname": first, "realname": last} if first or last else {}))

    def asset(self, kind, name, user=0, group="", maker="", model="", serial="", tag="", type="", status="In use", location="", entity="", os="", version="", cpus=(), memory=(), disks=(), nics=(), comment="", contact="", seen="2026-12-20 08:15:00", **more):
        """nics: [(name, mac, [addresses])] or with a kind of port in front, as "Wifi"."""
        low, i = kind.lower(), self.number()
        x = {"id": i, "name": name, "users_id": user, "groups_id": self.named("Group", group), "manufacturers_id": self.named("Manufacturer", maker), low + "models_id": self.named(kind + "Model", model), low + "types_id": self.named(kind + "Type", type), "states_id": self.named("State", status),
             "locations_id": self.named("Location", location), "entities_id": self.named("Entity", entity), "serial": serial, "otherserial": tag, "contact": contact, "comment": comment, "uuid": "", "is_deleted": 0, "is_template": 0, "date_mod": "2026-12-20 08:15:00"}
        if kind not in ("Monitor", "Peripheral"):
            x["last_inventory_update"] = seen
        self.tables.setdefault(kind, {})[i] = dict(x, **more)
        self.ports[(kind, i)] = [(("Ethernet",) + tuple(n)) if len(n) == 3 else tuple(n) for n in nics]
        part = lambda table, **row: self.tables.setdefault(table, {}).setdefault(self.number(), dict({"id": self.next, "itemtype": kind, "items_id": i, "is_deleted": 0}, **row))
        if os:
            part("Item_OperatingSystem", operatingsystems_id=self.named("OperatingSystem", os), operatingsystemversions_id=self.named("OperatingSystemVersion", version))
        for c in cpus:
            part("Item_DeviceProcessor", deviceprocessors_id=self.named("DeviceProcessor", c), nbcores=4)
        for m in memory:
            part("Item_DeviceMemory", size=m)
        for where, total in disks:
            part("Item_Disk", mountpoint=where, name=where, totalsize=total, freesize=total // 2)
        return i

    @staticmethod
    def plug(i, n=0):
        """The number of a network port: of asset i, its card n."""
        return i * 1000 + n

    def bought(self, kind, i, buy=None, warranty=None, months=0, supplier="", value="1234.5600"):
        """What GLPI calls financial information. The value is there to see that NetMedic leaves it alone."""
        n = self.number()
        self.tables.setdefault("Infocom", {})[n] = {"id": n, "itemtype": kind, "items_id": i, "buy_date": buy, "warranty_date": warranty, "warranty_duration": months, "suppliers_id": self.named("Supplier", supplier), "value": value, "order_number": "ORDER-77"}

    def vlan(self, port, tag, name, tagged=False):
        v = self.named("Vlan", name, tag=tag)
        n = self.number()
        self.tables.setdefault("NetworkPort_Vlan", {})[n] = {"id": n, "networkports_id": port, "vlans_id": v, "tagged": int(tagged)}

    def agent(self, kind, i, address="", **file):
        """A GLPI agent on this asset, and the address from which it reported. file: networks=[…] and whatever else is in its last inventory."""
        n = self.number()
        self.agents[n] = {"id": n, "name": "agent-%d" % n, "itemtype": kind, "items_id": i, "remote_address": address, "last_contact": "2026-12-20T08:15:00+00:00", "file": {"itemtype": kind, "deviceid": "agent-%d" % n, "content": file} if file else None}
        return n

    def change(self, kind, i, **new):
        self.tables[kind][i].update(new, date_mod="2026-12-21 08:%02d:%02d" % divmod(self.number(), 60))

    # --- answers

    def answer(self, method, path, query, headers, body):
        if path == "/favicon.ico":                         # for the browser tests
            return 204, None, {}
        if path.startswith(("/apirest.php", "/api.php/v1")):
            return self._legacy(method, path.split(".php/v1" if path.startswith("/api.php") else ".php", 1)[1].strip("/"), query, headers, body)
        m = re.match(r"^/api\.php(?:/(.*))?$", path)
        if m and self.api:
            rest, offered = (m.group(1) or "").strip("/"), sorted(self.api.split())
            v = re.match(r"^v(\d+(?:\.\d+)*)/(.*)$", rest)          # "v2" alone is not taken for a version, just as in GLPI
            asked = max([o for o in offered if v and o.startswith(v.group(1))] or offered[-1:])
            return self._modern(method, v.group(2) if v else rest, query, headers, body, asked)
        return 404, b"<html>Not found</html>", {"Content-Type": "text/html"}

    # the older API

    def _legacy(self, method, path, query, headers, body):
        no = lambda status, code, words: (status, [code, words + "; view documentation in your browser at http://glpi.example.com/apirest.php/#" + code], {})
        if not self.legacy:
            return 400, ["ERROR", "API disabled"], {}
        if self.need_app and headers.get("App-Token") != APP:
            return no(400, "ERROR_WRONG_APP_TOKEN_PARAMETER" if headers.get("App-Token") else "ERROR_APP_TOKEN_PARAMETERS_MISSING", "missing parameter(s): app_token")
        if method == "GET" and body:
            return no(400, "ERROR", "GET Request should not have json payload (http body)")
        if path == "initSession":
            sign = headers.get("Authorization") or ""
            if not self.by_token:
                return no(400, "ERROR_LOGIN_WITH_TOKEN_DISABLED", "login with user_token is disabled")
            if sign != "user_token " + TOKEN:
                return no(401, "ERROR_GLPI_LOGIN_USER_TOKEN", "parameter user_token seems invalid")
            key = secrets.token_hex(13)
            self.sessions[key] = {"all": False}
            return 200, {"session_token": key}, {}
        session = self.sessions.get(headers.get("Session-Token"))
        if session is None:
            return no(401 if headers.get("Session-Token") else 400, "ERROR_SESSION_TOKEN_INVALID" if headers.get("Session-Token") else "ERROR_SESSION_TOKEN_MISSING", "session_token seems invalid")
        if path == "killSession":
            del self.sessions[headers["Session-Token"]]
            return 200, None, {}
        if path == "changeActiveEntities" and method == "POST":
            session["all"] = json.loads(body.decode()).get("entities_id") == "all"
            return 200, True, {}
        if path == "getGlpiConfig":
            return 200, {"cfg_glpi": {"version": self.version, "language": "en_GB"}}, {}
        if path == "getFullSession":
            return 200, {"session": dict({"glpiname": self.person, "glpifriendlyname": "NetMedic", "glpiID": 9}, **({"glpiactiveprofile": dict(self.rights, id=5, name="Read inventory")} if self.tells_rights else {}))}, {}
        for x in self.trouble:
            if x[0] in path:
                self.trouble.remove(x)
                return x[1], ["ERROR", "busy"], dict(x[2]) if len(x) > 2 else {}
        if path == "getMultipleItems" and "with_networkports" in query:
            out = []
            for n in range(1000):
                i = query.get("items[%d][items_id]" % n)
                if not i:
                    break
                kind, row = query["items[%d][itemtype]" % n][0], self.tables.get(query["items[%d][itemtype]" % n][0], {}).get(int(i[0]))
                out += [self._row(kind, row, [], not self.bare_lists)] if row else []
            return 200, out, {}
        m = re.match(r"^([A-Za-z]+)/(\d+)$", path)
        if m and method == "GET" and m.group(1) in NAMES.values() and int(m.group(2)) in self.tables.get(m.group(1), {}) and not self.no_single:
            return 200, self._row(m.group(1), self.tables[m.group(1)][int(m.group(2))], [], "with_networkports" in query), {}
        if path == "getMultipleItems":
            out = []
            for n in range(1000):
                i = query.get("items[%d][items_id]" % n)
                if not i:
                    break
                row = self.tables.get(query["items[%d][itemtype]" % n][0], {}).get(int(i[0]))
                out.append(dict(row) if row else {})
            return (200, out, {}) if "User" not in self.forbidden else no(403, "ERROR_RIGHT_MISSING", "You don't have permission to perform this action.")
        if method != "GET":
            return no(400, "ERROR_BAD_ARRAY", "this simulated GLPI is not written to")
        kind = next((t for t in list(NAMES.values()) + ["Location", "Entity", "Group", "Item_OperatingSystem", "Item_DeviceProcessor", "Item_DeviceMemory", "Item_Disk", "NetworkPort_Vlan", "Vlan", "Infocom"] if t.lower() == path.lower()), None)
        if not kind:
            return no(400, "ERROR_ITEMTYPE_NOT_FOUND_NOR_COMMONDBTM", "itemtype not found")
        if kind in self.forbidden:
            return no(403, "ERROR_RIGHT_MISSING", "You don't have permission to perform this action.")
        rows = [x for x in sorted(self.tables.get(kind, {}).values(), key=lambda x: x["id"]) if not x.get("is_deleted") and (session["all"] or not x.get("entities_id") or kind not in NAMES.values())]
        a, b = map(int, query.get("range", ["0-49"])[0].split("-"))
        if not rows:
            return 200, [], {}
        if a >= len(rows):
            return no(400, "ERROR_RANGE_EXCEED_TOTAL", "Provided range exceed total count of data: %d" % len(rows))
        keys = [v[0] for k, v in query.items() if k.startswith("add_keys_names")]
        out = [self._row(kind, x, keys, "with_networkports" in query and not self.bare_lists) for x in rows[a:b + 1]]
        return 206 if len(out) < len(rows) else 200, out, {"Content-Range": "%d-%d/%d" % (a, a + len(out) - 1, len(rows)), "Accept-Range": "%s 990" % kind}

    def _table(self, kind, key):
        return LISTS.get(key) or (kind + "Model" if key.endswith("models_id") else kind + "Type")

    def _row(self, kind, x, keys, ports):
        out = dict(x)
        if keys:
            names = {}
            for k in keys:
                if k in x:
                    r = self.tables.get(self._table(kind, k), {}).get(x[k])
                    names[k] = "" if not r else ("%s %s" % (r["realname"], r["firstname"]) if k == "users_id" and r.get("realname") else r["name"])
            out["_keys_names"] = names
        if ports:
            if "NetworkPort" in self.forbidden:
                out["_networkports"] = {"error": 401, "message": "You don't have permission to perform this action."}
            else:
                found = {}
                for n, (sort, name, mac, ips) in enumerate(self.ports.get((kind, x["id"]), [])):
                    port = self.plug(x["id"], n)
                    called, domain = self.names.get(port, ("", ""))
                    net = lambda ip: [dict(zip(("netmask", "gateway", "name"), self.nets[ip]), id=7)] if ip in self.nets else []          # noqa: E731
                    host = {"id": n + 1, "name": called, "fqdns_id": int(bool(domain)), "FQDN": {"id": 1, "name": domain, "fqdn": domain} if domain else [], "IPAddress": [{"id": 50 + i, "name": ip, "IPNetwork": net(ip)} for i, ip in enumerate(ips)]}
                    found.setdefault("NetworkPort" + sort, []).append({"netport_id": port, "networkports_id_opposite": self.cables.get(port), "logical_number": n, "name": name, "mac": mac, "comment": None, "NetworkName": host})
                out["_networkports"] = found or []
        return out

    # the new API

    def _modern(self, method, path, query, headers, body, api):
        no = lambda status, code, title, detail=None: (status, {"status": code, "title": title, "detail": detail}, {})
        sign = headers.get("Authorization") or ""
        t = self.tokens.get(sign[7:]) if sign.startswith("Bearer ") else None
        if sign and self.enabled and (not t or t["until"] < time.time()):          # also where nobody has to sign in
            return no(400, "ERROR_INVALID_PARAMETER", "Invalid OAuth token", "The access token could not be verified") if self.bad_token == 400 else no(self.bad_token, "ERROR_UNAUTHENTICATED", "You are not authenticated", "The Authorization header is missing or invalid")
        if not self.enabled and path != "token":
            return no(403, "ERROR_RIGHT_MISSING", "You don't have permission to perform this action.", "The High-Level API is disabled")
        if path in self.welcome and method == "GET":
            if self.root_status:
                return self.root_status, b"<html>Something else</html>", {"Content-Type": "text/html"}
            if t or self.root_open:
                return 200, {"message": "Welcome to GLPI API", "api_versions": [{"api_version": "1", "version": "1.0.0", "endpoint": self.url + "/api.php/v1"}] + [{"api_version": v[0], "version": v, "endpoint": self.url + "/api.php/v" + v[:3]} for v in self.api.split()]}, {}
        if path == "authorize":
            return self._authorize(method, query, body)
        if path == "token" and method == "POST":
            return self._token(headers, body)
        if not sign:
            return no(401, "ERROR_UNAUTHENTICATED", "You are not authenticated", "The Authorization header is missing or invalid")
        if not self.scopes:
            return no(403, "ERROR_RIGHT_MISSING", "You don't have permission to perform this action.", "You do not have the required scope(s) to access this endpoint.")
        if path == "GraphQL" and method == "POST":
            return self._graphql(t, body, api, no)
        if method != "GET":
            return no(405, "ERROR", "this simulated GLPI is not written to")
        m = re.match(r"^Inventory/Agent(?:/(\d+)/InventoryFile)?$", path)
        if m and api >= "2.3":
            if "Agent" in self.forbidden:
                return no(403, "ERROR_RIGHT_MISSING", "You don't have permission to perform this action.")
            if not m.group(1):
                return self._some([{k: v for k, v in x.items() if k != "file"} for x in self.agents.values()], query)
            x = self.agents.get(int(m.group(1)))
            return (200, x["file"], {}) if x and x["file"] else no(404, "ERROR_ITEM_NOT_FOUND", "Item not found")
        if path.lower() == "session":
            profile = {"id": 5, "name": "Read inventory", "interface": "central"}
            if self.tells_rights and api >= "2.2":
                profile["rights"] = dict(self.rights)
            return 200, {"current_time": "2027-01-15T08:00:00+00:00", "user_id": 9, "name": t["person"], "friendly_name": "NetMedic", "active_profile": profile, "active_entity": {"id": 0, "short_name": "Example Company", "complete_name": "Example Company", "recursive": 1}}, {}
        m = re.match(r"^Assets/([A-Za-z]+)(?:/(\d+)/(.+))?$", path)
        if m and m.group(1) in NAMES.values():
            kind = m.group(1)
            if kind in self.forbidden:
                return no(403, "ERROR_RIGHT_MISSING", "You don't have permission to perform this action.")
            if m.group(2):
                if m.group(3) == "Infocom":                    # one object, not a list; 404 if nothing was entered
                    x = next((x for x in self.tables.get("Infocom", {}).values() if (x["itemtype"], x["items_id"]) == (kind, int(m.group(2)))), None)
                    if "Infocom" in self.forbidden:
                        return no(403, "ERROR_RIGHT_MISSING", "You don't have permission to perform this action.")
                    return no(404, "ERROR_ITEM_NOT_FOUND", "Item not found") if not x else (200, {"id": x["id"], "itemtype": kind, "items_id": x["items_id"], "date_buy": x["buy_date"], "date_warranty": x["warranty_date"], "warranty_duration": x["warranty_duration"], "supplier": self._of("Supplier", x["suppliers_id"]), "value": x["value"], "order_number": x["order_number"]}, {})
                got = self._part(kind, int(m.group(2)), m.group(3), api)
                return no(404, "ERROR_ITEM_NOT_FOUND", "Item not found") if got is None else self._some(got, query)
            return self._some([self._shown(kind, x, api) for x in self.tables.get(kind, {}).values()], query)
        if path == "Dropdowns/Location" and "Location" not in self.forbidden:
            return self._some(list(self.tables.get("Location", {}).values()), query)
        if path == "Administration/User" and "User" not in self.forbidden:
            wanted = re.match(r"^id=in=\(([\d,]+)\)$", query.get("filter", [""])[0])
            return self._some([{"id": i, "username": x["name"], "realname": x.get("realname", ""), "firstname": x.get("firstname", "")} for i, x in self.tables.get("User", {}).items() if wanted and str(i) in wanted.group(1).split(",")], query)
        return no(403, "ERROR_RIGHT_MISSING", "You don't have permission to perform this action.") if path in ("Dropdowns/Location", "Administration/User") else no(404, "ERROR_ITEM_NOT_FOUND", "Item not found")

    def _graphql(self, t, body, api, no):
        """Only what NetMedic asks: a list of network ports. As in GLPI there is no IP address in it, and an unknown field is an error of the question."""
        if "graphql" not in t["scope"]:
            return no(403, "ERROR_RIGHT_MISSING", "You don't have permission to perform this action.", "You do not have the required scope(s) to access this endpoint.")
        q = json.loads(body.decode())["query"]
        self.questions.append(q)
        m = re.match(r'^\{ NetworkPort\(filter: "itemtype=in=\(([A-Za-z,]+)\)", sort: "id", start: (\d+), limit: (\d+)\) \{ ([a-z_ ]+) \} \}$', q)
        known = ["id", "name", "mac", "is_deleted"] + ["itemtype", "items_id", "instantiation_type"] * (api >= "2.2")
        if not m or set(m.group(4).split()) - set(known):
            return 200, {"errors": [{"message": "Cannot query field on type \"NetworkPort\"."}]}, {}
        if "NetworkPort" in self.forbidden:
            return 200, {"errors": [{"message": "You don't have permission to perform this action."}], "data": {"NetworkPort": None}}, {}
        rows = [{"id": i * 1000 + n, "itemtype": kind, "items_id": i, "name": name, "mac": mac, "instantiation_type": "NetworkPort" + sort, "is_deleted": False} for (kind, i), cards in sorted(self.ports.items()) if kind in m.group(1).split(",") for n, (sort, name, mac, _) in enumerate(cards)]
        a, n = int(m.group(2)), int(m.group(3))
        out = [{k: x[k] for k in m.group(4).split()} for x in rows[a:a + n]]
        return 200, {"data": {"NetworkPort": out}, "extensions": {"pagination": {"NetworkPort": {"start": a, "limit": n, "total_count": len(rows)}}}}, {"Content-Range": "%d-%d/%d" % (a, max(a + n - 1, 0), len(rows))}

    @staticmethod
    def _some(rows, query):
        if query.get("sort") == ["id"]:
            rows = sorted(rows, key=lambda x: x["id"])
        a, n = int(query.get("start", ["0"])[0]), int(query.get("limit", ["100"])[0])
        out = rows[a:a + n]
        return (206 if len(out) < len(rows) else 200), out, {"Content-Range": "%d-%d/%d" % (a, max(a, a + len(out) - 1), len(rows))}

    def _of(self, table, i, long=False):
        r = self.tables.get(table, {}).get(i)
        return dict({"id": i, "name": r["name"]}, **({"completename": r["completename"]} if long else {})) if r else None

    def _shown(self, kind, x, api):
        low, g = kind.lower(), self._of("Group", x["groups_id"])
        out = {k: x[k] for k in ("id", "name", "comment", "contact", "serial", "otherserial", "uuid")}
        out.update(status=self._of("State", x["states_id"]), location=self._of("Location", x["locations_id"]), entity=self._of("Entity", x["entities_id"], True), type=self._of(kind + "Type", x[low + "types_id"]), manufacturer=self._of("Manufacturer", x["manufacturers_id"]), model=self._of(kind + "Model", x[low + "models_id"]),
                   user=self._of("User", x["users_id"]), group=[g] if g else [], date_mod=x["date_mod"].replace(" ", "T") + "+00:00", is_deleted=bool(x["is_deleted"]), is_template=bool(x["is_template"]))
        if api >= "3" and out["user"]:                     # the one difference that matters here
            out["user"] = {"id": out["user"]["id"], "username": out["user"]["name"]}
        if api < "2.3":
            del out["is_template"]
        if "last_inventory_update" in x:
            out["last_inventory_update"] = x["last_inventory_update"].replace(" ", "T") + "+00:00"
        return out

    def _part(self, kind, i, part, api):
        mine = lambda table: [x for x in self.tables.get(table, {}).values() if x["itemtype"] == kind and x["items_id"] == i]
        if i not in self.tables.get(kind, {}):
            return None
        if part == "OSInstallation" and api >= "2.2":
            return [{"id": x["id"], "operatingsystem": self._of("OperatingSystem", x["operatingsystems_id"]), "version": self._of("OperatingSystemVersion", x["operatingsystemversions_id"]), "is_deleted": False} for x in mine("Item_OperatingSystem")]
        if part == "Component/Processor":
            return [{"id": x["id"], "processor": self._of("DeviceProcessor", x["deviceprocessors_id"]), "nbcores": x["nbcores"]} for x in mine("Item_DeviceProcessor")]
        if part == "Component/Memory":
            return [{"id": x["id"], "size": x["size"]} for x in mine("Item_DeviceMemory")]
        if part == "Component/NetworkCard":
            return [{"id": n + 1, "network_card": {"id": n + 1, "name": name}, "mac": mac} for n, (_, name, mac, _) in enumerate(self.ports.get((kind, i), []) if kind == "Computer" else [])]          # GLPI knows the parts of other assets only if somebody enters them
        if part == "Volume" and api >= "2.3":
            return [{"id": x["id"], "name": x["name"], "mount_point": x["mountpoint"], "total_size": x["totalsize"], "free_size": x["freesize"]} for x in mine("Item_Disk")]
        return None

    # OAuth

    def _authorize(self, method, query, body):
        """The page on which somebody allows the access. Here the browser of a test has signed in already; a POST with "accept" or "deny" is the answer, as in GLPI."""
        q = {k: v[0] for k, v in query.items()}
        if q.get("client_id") != CLIENT or q.get("redirect_uri") not in self.redirects:
            return 401, {"error": "invalid_client", "error_description": "Client authentication failed"}, {}
        if q.get("response_type") != "code" or not re.match(r"^[A-Za-z0-9._~-]{43,128}$", q.get("code_challenge", "")) or q.get("code_challenge_method") != "S256":
            return 400, {"error": "invalid_request", "hint": "Check the `code_challenge` parameter"}, {}
        back = lambda **more: (302, None, {"Location": q["redirect_uri"] + "?" + urlencode(dict(more, state=q["state"]))})
        if "api" not in q.get("scope", "").split():
            return back(error="invalid_scope", error_description="The requested scope is invalid, unknown, or malformed")
        said = parse_qs(body.decode()) if method == "POST" else {}
        if not said:
            return 200, b"""<!DOCTYPE html><html lang="en"><head><title>Simulated GLPI</title></head><body><h1>Simulated GLPI</h1><p>NetMedic wants to use the API as netmedic.</p><form method="post"><button name="accept" value="1">Authorize</button> <button name="deny" value="1">Refuse</button></form></body></html>""", {"Content-Type": "text/html"}
        if "deny" in said:
            return back(error="access_denied", error_description="The resource owner or authorization server denied the request.", hint="The user denied the request")
        code = secrets.token_hex(200)
        self.codes[code] = {"until": time.time() + 600, "redirect": q["redirect_uri"], "challenge": q["code_challenge"], "person": self.person, "scope": [s for s in q["scope"].split() if s == "api" or s == "graphql" and self.graphql]}          # GLPI drops what is not ticked, without a word
        return back(code=code)

    def _token(self, headers, body):
        kind = (headers.get("Content-Type") or "").split(";")[0]
        f = {} if kind not in self.body_kinds else json.loads(body.decode()) if kind == "application/json" else {k: v[0] for k, v in parse_qs(body.decode()).items()}
        no = lambda status, code, hint="", words="": (status, dict({"error": code, "error_description": words or code}, **({"hint": hint} if hint else {})), {})
        grant = f.get("grant_type")
        if grant not in ("authorization_code", "refresh_token", "client_credentials", "password"):
            return no(400, "unsupported_grant_type", "Check that all required parameters have been provided")
        if f.get("client_id") != CLIENT or f.get("client_secret") != SECRET:
            return no(401, "invalid_client", words="Client authentication failed")
        if grant != "refresh_token" and grant not in self.grants:
            return no(400, "unauthorized_client")
        if grant == "authorization_code":
            c = self.codes.pop(f.get("code"), None)
            if not c or c["until"] < time.time():
                return no(400, "invalid_grant", "Authorization code has been revoked")
            if f.get("redirect_uri") != c["redirect"]:
                return no(400, "invalid_request", "Invalid redirect URI")
            if base64.urlsafe_b64encode(hashlib.sha256(str(f.get("code_verifier")).encode()).digest()).rstrip(b"=").decode() != c["challenge"]:
                return no(400, "invalid_grant", "Failed to verify `code_verifier`.")
            person = c["person"], c["scope"]
        elif grant == "refresh_token":
            person = self.refreshes.pop(f.get("refresh_token"), None)          # each one works once
            if not person:
                return no(400, "invalid_grant", "Token has been revoked", "The refresh token is invalid.")
        else:
            return no(400, "invalid_grant")
        access, refresh = "eyJ" + secrets.token_hex(300), secrets.token_hex(300)
        self.tokens[access], self.refreshes[refresh] = {"until": time.time() + 3600, "person": person[0], "scope": person[1]}, person
        return 200, {"token_type": "Bearer", "expires_in": 3600, "access_token": access, "refresh_token": refresh}, {}

    def expire(self):
        """An hour has passed."""
        for t in self.tokens.values():
            t["until"] = 0

    def allow(self, address, answer="accept"):
        """What the browser of an administrator does at GLPI: it opens the page and presses a button. Returns the address to which it is sent back."""
        u = urlsplit(address)
        with self.lock:
            _, _, more = self._authorize("POST", parse_qs(u.query), (answer + "=1").encode())
        return more.get("Location")


def example(glpi):
    """An inventory as a small company may have it."""
    dana, sam, kim = glpi.user("dreed", "Dana", "Reed"), glpi.user("sfox", "Sam", "Fox"), glpi.user("klane", "Kim", "Lane")
    pc = glpi.asset("Computer", "PC-ACCT-10 (Dana Reed)", user=dana, group="Accounting", maker="Example Computers", model="Micro 7010", serial="EXC7010A", tag="A-0110", type="Mini PC", location="Main office > Floor 2 > Accounting", os="Windows 11 Pro", version="23H2", cpus=["Example CPU i5-12500T"], memory=[8192, 8192], disks=[("C:", 487424)], contact="dreed",
                    nics=[("Ethernet", "00:00:5e:00:53:10", ["192.0.2.110"]), ("Wifi", "Wi-Fi", "00:00:5e:00:53:11", ["192.0.2.111"]), ("ExampleVPN Virtual Adapter", "00:00:5e:00:53:fe", ["198.51.100.7"])])
    laptop = glpi.asset("Computer", "NB-SALES-04", user=sam, group="Sales", maker="Example Computers", model="Latitude 5440", serial="EXL5440B", tag="A-0204", type="Laptop", location="Main office > Floor 1", os="Windows 11 Pro", version="23H2", cpus=["Example CPU i7-1365U"], memory=[16384], disks=[("C:", 974848)], contact="sfox",
                        nics=[("Wifi", "Wi-Fi", "00:00:5e:00:53:20", ["192.0.2.120"]), ("ExampleVPN Virtual Adapter", "00:00:5e:00:53:fe", [])])
    server = glpi.asset("Computer", "srv-files-1.example.com", group="IT", maker="Example Computers", model="PowerRack 750", serial="EXR750C", type="Rack Mount Chassis", location="Main office > Server room", os="Windows Server 2022 Standard", cpus=["Example Xeon 4314"] * 2, memory=[32768] * 4, disks=[("C:", 204800), ("D:", 7864320)], nics=[("LAN 1", "00:00:5e:00:53:30", ["192.0.2.30"]), ("LAN 2", "00:00:5e:00:53:31", [])])
    printer = glpi.asset("Printer", "PRN-F2", group="Accounting", maker="Example Print", model="LaserPro 400", serial="EXP400D", location="Main office > Floor 2", nics=[("Management", "00:00:5e:00:53:40", ["192.0.2.140"])])
    switch = glpi.asset("NetworkEquipment", "SW-CORE-1", group="IT", maker="Example Networks", model="ES-48", serial="EXS48E", type="Switch", location="Main office > Server room", nics=[("Management", "00:00:5e:00:53:01", ["192.0.2.2"])])
    phone = glpi.asset("Phone", "TEL-101", user=kim, group="Sales", maker="Example Voice", model="V45", serial="EXV45F", location="Main office > Floor 1", nics=[("LAN", "00:00:5e:00:53:50", ["192.0.2.150"])])
    return {"pc": pc, "laptop": laptop, "server": server, "printer": printer, "switch": switch, "phone": phone}
