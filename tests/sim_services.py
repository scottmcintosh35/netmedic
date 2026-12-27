"""Simulated servers for tests: Zabbix, NetBox and Zoho Desk, as far as NetMedic talks to them. Nothing leaves this computer.

The answers of Zabbix and NetBox were compared with real servers (Zabbix 6.0, 7.0 and 7.4, NetBox 4.x). Those of Zoho Desk
follow its public documentation. Every token and password here is made up.
"""
import http.server
import json
import re
import socket
import socketserver
import ssl
import struct
import threading
import time
from urllib.parse import parse_qs, urlsplit


class Site:
    """A small web server. answer(method, path, query, headers, body) -> (status, JSON or bytes or None, headers)."""

    def __init__(self, port=0, cert=None):
        """cert: a file with a certificate and its key, for https."""
        self.asked, self.down, self.lock = [], None, threading.RLock()          # down: a status that every request gets, as in an outage
        self.spoil = None                                  # a way to answer wrongly: see spoiled()
        site = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def handle_one(self):
                u, n = urlsplit(self.path), int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else b""
                with site.lock:
                    site.asked.append((self.command, u.path, parse_qs(u.query, keep_blank_values=True), dict(self.headers), body))
                    status, answer, more = (site.down, {"error": "down"}, {}) if site.down else site.answer(self.command, u.path, parse_qs(u.query, keep_blank_values=True), self.headers, body)
                if status == 0:                            # the connection breaks after the request has been carried out
                    self.close_connection = True
                    return self.connection.shutdown(socket.SHUT_RDWR)
                data = b"" if answer is None else answer if isinstance(answer, bytes) else json.dumps(answer).encode()
                if site.spoil:
                    return self.spoiled(site.spoil, data)
                self.send_response(status)
                for k, v in dict({"Content-Type": "application/json", "Content-Length": str(len(data))}, **more).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

            def spoiled(self, how, data):
                """hangs, drips, breaks off, or sends something else: (status, headers, bytes)."""
                self.close_connection = True
                if how == "hangs":
                    return time.sleep(3)
                status, more, wrong = how if isinstance(how, tuple) else (200, {}, data)
                self.send_response(status)
                for k, v in dict({"Content-Type": "application/json", "Content-Length": str(len(wrong) + 500 * (how in ("drips", "breaks off")))}, **more).items():
                    self.send_header(k, v)
                self.end_headers()
                try:
                    if how == "breaks off":
                        return self.wfile.write(wrong[:len(wrong) // 2])
                    for n in range(40 if how == "drips" else 0):
                        self.wfile.write(b" ")
                        time.sleep(0.15)
                    self.wfile.write(wrong)
                except OSError:
                    pass

            do_GET = do_POST = do_PATCH = do_DELETE = do_PUT = handle_one

            def log_message(self, *a):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.url = "http%s://127.0.0.1:%d" % ("s" if cert else "", self.port)
        if cert:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert)
            self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def answer(self, method, path, query, headers, body):
        raise NotImplementedError


class Zabbix(Site):
    """The API of Zabbix, and its trapper port."""
    TOKEN, WRITER = "test-token-zabbix-reader", "test-token-zabbix-writer"

    def __init__(self, version="7.0.33", port=0, trapper=0):
        self.version, self.groups, self.hosts, self.events, self.messages, self.items, self.values, self.targets, self.made, self.next = version, {}, {}, {}, {}, {}, [], None, 0, 100
        super().__init__(port)
        sim = self

        class Trapper(socketserver.BaseRequestHandler):
            def handle(self):
                head = self.request.recv(13)
                n, body = struct.unpack("<I", head[5:9])[0], b""
                while len(body) < n:
                    body += self.request.recv(65536)
                with sim.lock:
                    bad = sum(1 for v in json.loads(body.decode())["data"] if sim.take(v))
                    total = len(json.loads(body.decode())["data"])
                out = json.dumps({"response": "success", "info": "processed: %d; failed: %d; total: %d; seconds spent: 0.0001" % (total - bad, bad, total)}).encode()
                self.request.sendall(b"ZBXD\x01" + struct.pack("<II", len(out), 0) + out)

        self.trapper = socketserver.ThreadingTCPServer(("127.0.0.1", trapper), Trapper)
        self.trapper.daemon_threads = True
        self.trap_port = self.trapper.server_address[1]
        threading.Thread(target=self.trapper.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def close(self):
        super().close()
        self.trapper.shutdown()
        self.trapper.server_close()

    def new(self):
        self.next += 1
        return str(self.next)

    # --- what is in it

    def host(self, host, ip, group, name=None, template=None, **inventory):
        g = next((k for k, v in self.groups.items() if v == group), None) or self.new()
        self.groups[g] = group
        key = self.new()
        self.hosts[key] = {"hostid": key, "host": host, "name": name or host, "status": "0", "maintenance_status": "0", "description": "", "groups": [g], "template": template or "Generic", "interfaces": [{"ip": ip, "dns": "", "useip": "1", "main": "1", "type": "1", "available": "1"}] if ip else [],
                           "inventory": dict({k: "" for k in ("type", "vendor", "model", "serialno_a", "asset_tag", "location", "macaddress_a", "macaddress_b", "os")}, **inventory)}
        return key

    def problem(self, host, name, severity=4, ago=0.0, trigger=None, lasted=None):
        key, now = self.new(), time.time()
        self.events[key] = {"eventid": key, "objectid": trigger or self.new(), "clock": str(int(now - ago)), "name": name, "severity": str(severity), "acknowledged": "0", "r_eventid": "0", "suppressed": "0", "opdata": "", "host": host}
        self.messages[key] = []
        if lasted is not None:
            self.recover(key, now - ago + lasted)
        return key

    def recover(self, event, at=None):
        key = self.new()
        self.events[key] = {"eventid": key, "clock": str(int(at or time.time())), "recovery": True}
        self.events[event]["r_eventid"] = key

    def host_for_netmedic(self, name="NetMedic"):
        """A host with the template of NetMedic."""
        key = self.host(name, "", "Applications", template="NetMedic")
        self.items = {(name, "netmedic.version"), (name, "netmedic.targets")}
        return key

    # --- values

    def take(self, v):
        """Take one value. Returns why not."""
        if (v["host"], v["key"]) not in self.items:
            return "No permissions to referred object or it does not exist."
        self.values.append((v["key"], v["value"], v["clock"] + v.get("ns", 0) / 1e9))
        if v["key"] == "netmedic.targets":
            self.targets = json.loads(v["value"])
        return None

    def make_items(self):
        """The discovery rule has done its work."""
        host = next(iter(self.items))[0]
        self.items |= {(host, "netmedic.%s[%s]" % (k, t["{#KEY}"])) for t in self.targets for k in ("up", "ms", "loss")}

    # --- the API

    def answer(self, method, path, query, headers, body):
        if path == "/moved/api_jsonrpc.php":
            return 302, None, {"Location": "https://evil.example.test/"}
        if path != "/api_jsonrpc.php":
            return 404, b"<html>Not found</html>", {"Content-Type": "text/html"}
        q, new = json.loads(body.decode()), tuple(int(x) for x in self.version.split(".")[:2]) >= (6, 4)
        said = lambda **more: (200, dict({"jsonrpc": "2.0", "id": q["id"]}, **more), {})
        no = lambda text, code=-32602: said(error={"code": code, "message": "Invalid params." if code == -32602 else "Method not found.", "data": text})
        token = (headers.get("Authorization") or "").replace("Bearer ", "")
        if q["method"] == "apiinfo.version":
            return no('The "apiinfo.version" method must be called without authorization header.') if token and new else said(result=self.version)
        if not new:
            token = q.get("auth")
        elif self.version >= "7.2" and "auth" in q:
            return no('Invalid parameter "/": unexpected parameter "auth".')
        if token not in (self.TOKEN, self.WRITER):
            return no("Not authorized.")
        name, p = q["method"].replace(".", "_"), q["params"]
        if not hasattr(self, "api_" + name) or name == "history_push" and self.version < "7":
            return no('Incorrect method "%s".' % q["method"], -32601)
        try:
            return said(result=getattr(self, "api_" + name)(p, token))
        except PermissionError as e:
            return no(str(e))

    def _hosts(self, p):
        want = p.get("groupids")
        out = [h for h in self.hosts.values() if not want or set(want) & set(h["groups"])]
        names = (p.get("filter") or {}).get("host")
        return [h for h in out if not names or h["host"] in names]

    def api_host_get(self, p, _):
        found = self._hosts(p)
        if p.get("countOutput"):
            return str(len(found))
        return [dict({k: h[k] for k in ("hostid", "host", "name", "status", "maintenance_status", "description", "interfaces", "inventory")}, parentTemplates=[{"name": h["template"]}], **{"groups" if "selectGroups" in p else "hostgroups": [{"groupid": g, "name": self.groups[g]} for g in h["groups"]]}) for h in found]

    def api_hostgroup_get(self, p, _):
        names = (p.get("filter") or {}).get("name")
        return [{"groupid": k, "name": v} for k, v in self.groups.items() if not names or v in names]

    def _problems(self, p):
        hosts = {h["hostid"] for h in self._hosts({"groupids": p.get("groupids")})}
        return [e for e in self.events.values() if not e.get("recovery") and e["host"] in hosts and int(e["severity"]) in p.get("severities", range(6))]

    def api_problem_get(self, p, _):
        found = [e for e in self._problems(p) if e["r_eventid"] == "0"]
        return str(len(found)) if p.get("countOutput") else [{"eventid": e["eventid"]} for e in found]

    def api_event_get(self, p, _):
        if "eventids" in p and "value" not in p:
            found = [self.events[i] for i in p["eventids"] if i in self.events]
        else:
            found = [e for e in self._problems(p) if float(e["clock"]) >= p.get("time_from", 0)]
        out = []
        for e in found:
            x = {k: v for k, v in e.items() if k in p["output"]}
            if "selectHosts" in p and not e.get("recovery"):
                x["hosts"] = [{k: self.hosts[e["host"]][k] for k in ("hostid", "host", "name")}] if e["host"] in self.hosts else []
            if "select_acknowledges" in p and self.version < "7" or "selectAcknowledges" in p and self.version >= "7":
                x["acknowledges"] = self.messages.get(e["eventid"], [])
            out.append(x)
        return out

    def api_event_acknowledge(self, p, token):
        if token != self.WRITER:
            raise PermissionError('Incorrect value for field "action": no permissions to add problem comments.')
        for i in p["eventids"]:
            if p["action"] & 2:
                self.events[i]["acknowledged"] = "1"
            self.messages[i].insert(0, {"clock": str(int(time.time())), "message": p["message"], "action": str(p["action"])})
        return {"eventids": p["eventids"]}

    def api_discoveryrule_get(self, p, _):
        return [{"key_": "netmedic.targets"}] if any(self.hosts[i]["template"] == "NetMedic" for i in p["hostids"]) else []

    def api_history_push(self, p, _):
        return {"response": "success", "data": [{"error": why} if why else {"itemid": "1"} for why in (self.take(v) for v in p)]}


class NetBox(Site):
    """The API of NetBox. Every entry is kept as NetBox answers it."""
    READER, WRITER = "nbt_testreader01.test-token-netbox-reader", "nbt_testwriter01.test-token-netbox-writer"
    STATUS = {"active": "Active", "offline": "Offline", "planned": "Planned", "staged": "Staged", "failed": "Failed", "inventory": "Inventory", "decommissioning": "Decommissioning"}

    def __init__(self, version="4.7.8", port=0):
        self.version, self.next, self.unreadable, self.stamp, self.messages = version, 0, set(), 0, []
        self.tables = {k: {} for k in ("dcim/sites", "dcim/regions", "tenancy/tenants", "dcim/device-roles", "dcim/device-types", "dcim/devices", "virtualization/virtual-machines", "dcim/interfaces", "virtualization/interfaces", "ipam/ip-addresses", "ipam/prefixes", "dcim/mac-addresses")}
        super().__init__(port)

    def put(self, table, **x):
        self.next += 1
        self.stamp += 1
        x.update(id=self.next, last_updated="2026-01-02T03:04:%09.6fZ" % (self.stamp / 1000.0))
        self.tables[table][self.next] = x
        return x

    def named(self, table, name, **more):
        return next((x for x in self.tables[table].values() if x.get("name", x.get("model")) == name), None) or self.put(table, **dict({"model" if table == "dcim/device-types" else "name": name, "slug": re.sub(r"[^a-z0-9]+", "-", name.lower())}, **more))

    @staticmethod
    def brief(x):
        return x and {k: x[k] for k in ("id", "name", "model", "slug", "display", "manufacturer", "vid") if k in x}

    def device(self, name, address=None, site="Main office", tenant=None, role="Server", model="SRV-1", maker="Example Networks", vm=False, status="active", tags=(), **more):
        s = self.named("dcim/sites", site)
        x = {"name": name, "display": name, "site": self.brief(s), "tenant": self.brief(self.named("tenancy/tenants", tenant)) if tenant else None, "role": self.brief(self.named("dcim/device-roles", role)), "status": {"value": status, "label": self.STATUS[status]}, "serial": "", "primary_ip4": None, "tags": [{"id": 1, "name": t, "slug": t} for t in tags], "description": ""}
        if vm:
            x.update(cluster={"id": 1, "name": "Cluster 1"}, vcpus=2.0, memory=4096)
        else:
            x.update(device_type=self.brief(self.named("dcim/device-types", model, manufacturer={"id": 1, "name": maker})), location=None, rack=None, position=None, face=None, asset_tag=None)
        x = self.put("virtualization/virtual-machines" if vm else "dcim/devices", **dict(x, **more))
        if address:
            nic = self.nic(x, "eth0", vm)
            x["primary_ip4"] = {"id": self.address(address, nic, vm)["id"], "address": address}
        return x

    def nic(self, device, name, vm=False, **more):
        return self.put("virtualization/interfaces" if vm else "dcim/interfaces", **dict({"virtual_machine" if vm else "device": {"id": device["id"], "name": device["name"]}, "name": name, "label": "", "description": "", "enabled": True, "type": {"value": "1000base-t", "label": "1000BASE-T (1GE)"}, "connected_endpoints": None, "link_peers": [], "untagged_vlan": None, "tagged_vlans": []}, **more))

    def cable(self, a, b, label=""):
        """Connect two interfaces, as NetBox shows it at both ends."""
        for x, y in ((a, b), (b, a)):
            x.update(connected_endpoints=[{"id": y["id"], "name": y["name"], "device": y["device"]}], cable={"id": 1, "label": label})

    def _end(self, kind, n):
        x = self.tables["virtualization/interfaces" if kind == "virtualization.vminterface" else "dcim/interfaces"].get(n)
        return x and {k: x[k] for k in ("id", "name", "device", "virtual_machine") if k in x}

    def address(self, address, nic=None, vm=False, vrf=None, role=None, status="active"):
        kind = "virtualization.vminterface" if vm else "dcim.interface"
        return self.put("ipam/ip-addresses", address=address, vrf={"id": 1, "name": vrf} if vrf else None, status={"value": status, "label": status.title()}, role={"value": role, "label": role.upper()} if role else None, assigned_object_type=kind if nic else None, assigned_object_id=nic["id"] if nic else None,
                        assigned_object=self._end(kind, nic["id"]) if nic else None, dns_name="", description="")

    def mac(self, mac, nic):
        return self.put("dcim/mac-addresses", mac_address=mac.upper(), assigned_object_type="dcim.interface", assigned_object_id=nic["id"], assigned_object=self._end("dcim.interface", nic["id"]))

    # --- the API

    def answer(self, method, path, query, headers, body):
        if not path.startswith("/api/"):
            return 404, b"<html>Not found</html>", {"Content-Type": "text/html"}
        if not path.endswith("/"):
            return 301, None, {"Location": path + "/"}
        token = (headers.get("Authorization") or "").replace("Bearer ", "")
        if token not in (self.READER, self.WRITER):
            return 403, {"detail": "Invalid v2 token" if token else "Authentication credentials were not provided."}, {}
        m = re.match(r"^/api/([a-z-]+/[a-z-]+|status)/(?:(\d+)/)?$", path)
        if m and m.group(1) == "status":
            return 200, {"netbox-version": self.version, "plugins": {}}, {}
        if not m or m.group(1) not in self.tables:
            return 404, {"detail": "Not found."}, {}
        name, table = m.group(1), self.tables[m.group(1)]
        if name in self.unreadable or method != "GET" and token != self.WRITER:
            return 403, {"detail": "You do not have permission to perform this action."}, {}
        if method == "DELETE":
            raise AssertionError("NetMedic must never delete anything in NetBox")
        if m.group(2):
            x = table.get(int(m.group(2)))
            if not x:
                return 404, {"detail": "No object matches the given query."}, {}
            if method == "PATCH":
                if headers.get("If-Match") and headers["If-Match"] != self.etag(x):
                    return 412, {"detail": "Precondition failed."}, {}
                bad = self.change(name, x, json.loads(body.decode()))
                if bad:
                    return 400, bad, {}
            return 200, x, {"ETag": self.etag(x)}
        if method == "POST":
            x = self.put(name)
            bad = self.change(name, x, json.loads(body.decode()), True)
            if bad:
                del table[x["id"]]
                return 400, bad, {}
            return 201, x, {}
        return 200, self.listed(name, table, query), {}

    def listed(self, name, table, query):
        rows = list(table.values())
        for key, want in query.items():
            ids = {int(v) for v in want if v.isdigit()}
            if key in ("site_id", "tenant_id", "role_id", "device_id", "virtual_machine_id"):
                rows = [x for x in rows if (x.get(key[:-3]) or {}).get("id") in ids]
            elif key == "connected":
                rows = [x for x in rows if bool(x.get("connected_endpoints")) == (want == ["true"])]
            elif key == "status":
                rows = [x for x in rows if x["status"]["value"] in want]
            elif key == "tag":
                rows = [x for x in rows if set(want) <= {t["slug"] for t in x["tags"]}]
            elif key == "name__ie":
                rows = [x for x in rows if x["name"].lower() == want[0].lower()]
            elif key == "address":
                rows = [x for x in rows if x["address"].split("/")[0] == want[0].split("/")[0]]
            elif key == "contains":
                rows = [x for x in rows if __import__("ipaddress").ip_address(want[0]) in __import__("ipaddress").ip_network(x["prefix"])]
        n, at = min(1000, int(query.get("limit", ["50"])[0])), int(query.get("offset", ["0"])[0])
        out = rows[at:at + n]
        if "brief" in query:
            out = [self.brief(x) for x in out]
        return {"count": len(rows), "next": "http://evil.example.test/?offset=%d" % (at + n) if at + n < len(rows) else None, "previous": None, "results": out}

    @staticmethod
    def etag(x):
        return 'W/"%s"' % x["last_updated"]

    def change(self, name, x, body, new=False):
        """Do what a POST or PATCH asks for. Returns what is wrong with it."""
        self.messages.append(body.pop("changelog_message", None))
        links, bad = {"site": "dcim/sites", "tenant": "tenancy/tenants", "role": "dcim/device-roles", "device_type": "dcim/device-types", "device": "dcim/devices", "primary_ip4": "ipam/ip-addresses"}, {}
        if new and name == "dcim/devices":
            bad = {k: ["This field is required."] for k in ("device_type", "role", "site") if k not in body}
        if body.get("serial") == "refused":
            bad["serial"] = ["This serial is not allowed."]
        for k, v in body.items():
            if k in links and v is not None and v not in self.tables[links[k]]:
                bad[k] = ["Related object not found using the provided numeric ID: %s" % v]
        if "address" in body and any(a["address"].split("/")[0] == body["address"].split("/")[0] and not a.get("vrf") for a in self.tables["ipam/ip-addresses"].values() if a is not x and "address" in a):
            bad["address"] = ["Duplicate IP address found in global table: %s" % body["address"]]
        if bad:
            return bad
        if new and name == "dcim/devices":
            x.update(primary_ip4=None, tenant=None, tags=[], serial="", location=None, rack=None, display=body.get("name"))
        if new and name == "dcim/interfaces":
            x.update(label="", description="", enabled=True, untagged_vlan=None, tagged_vlans=[], connected_endpoints=None, link_peers=[])
        for k, v in body.items():
            if k == "primary_ip4":
                a = self.tables["ipam/ip-addresses"][v]
                x[k] = {"id": a["id"], "address": a["address"]}
            elif k in links and v is not None:
                x[k] = self.brief(self.tables[links[k]][v])
            elif k in ("status", "type"):
                x[k] = {"value": v, "label": self.STATUS.get(v, v)}
            else:
                x[k] = v
        if "assigned_object_id" in body:
            x["assigned_object"] = self._end(x["assigned_object_type"], x["assigned_object_id"])
        self.stamp += 1
        x["last_updated"] = "2026-01-02T03:05:%09.6fZ" % (self.stamp / 1000.0)
        return None


class Desk(Site):
    """Zoho Desk and the server that gives access to it, as their documentation describes them."""
    CLIENT, SECRET, CODE = "1000.TESTCLIENT", "test-secret-of-the-client", "1000.test-one-time-code"
    ORG, IT, SALES, ADA, BOB = "60001", "70001", "70002", "80001", "80002"

    def __init__(self, port=0):
        self.codes, self.refresh, self.tokens, self.tickets, self.comments, self.files, self.next, self.wait, self.broken, self.refuse, self.scopes, self.given = {self.CODE}, set(), {}, {}, [], [], 1000, None, 0, None, {"tickets", "basic", "agents"}, 0
        super().__init__(port)                             # wait: seconds that every request is told to wait; broken: how many tickets are made while the connection breaks; refuse: (status, errorCode, fields)

    def _token(self, form):
        get = lambda k: (form.get(k) or [""])[0]
        if get("client_id") != self.CLIENT:
            return 200, {"error": "invalid_client"}, {}
        if get("client_secret") != self.SECRET:
            return 200, {"error": "invalid_client_secret"}, {}
        self.given += 1
        token, out = "1000.test-access-%d" % self.given, {"api_domain": "https://www.zohoapis.example", "token_type": "Bearer", "expires_in": 3600}
        if get("grant_type") == "authorization_code":
            if get("code") not in self.codes:
                return 200, {"error": "invalid_code"}, {}
            self.codes.discard(get("code"))
            out["refresh_token"] = "1000.test-refresh-%d" % self.given
            self.refresh.add(out["refresh_token"])
        elif get("refresh_token") not in self.refresh:
            return 200, {"error": "invalid_code"}, {}
        self.tokens[token] = time.time() + 3600
        return 200, dict(out, access_token=token), {}

    def error(self, status, code, message, **more):
        return status, dict({"errorCode": code, "message": message}, **more), {}

    def answer(self, method, path, query, headers, body):
        if path == "/oauth/v2/token" and method == "POST":
            return self._token(parse_qs(body.decode()))
        if not path.startswith("/api/v1/"):
            return self.error(404, "URL_NOT_FOUND", "The URL given is wrong")
        if self.wait is not None:
            return 429, {"errorCode": "THRESHOLD_EXCEEDED", "message": "You have exceeded the number of requests"}, {"Retry-After": str(self.wait)}
        kind, _, token = (headers.get("Authorization") or "").partition(" ")
        if kind != "Zoho-oauthtoken" or self.tokens.get(token, 0) < time.time():
            return self.error(401, "INVALID_OAUTH", "The OAuth Token you provided is invalid.")
        path, get = path[7:], lambda k, d="": (query.get(k) or [d])[0]
        if path == "/organizations":
            return 200, {"data": [{"id": int(self.ORG), "companyName": "Example Company", "portalName": "example", "isDefault": True}]}, {}
        if headers.get("orgId") != self.ORG:
            return self.error(403, "OAUTH_ORG_MISMATCH", "The organization and the token do not match")
        if self.refuse and method == "POST":
            return self.error(self.refuse[0], self.refuse[1], "The data is invalid", errors=[{"fieldName": "/" + f, "errorType": "invalid"} for f in self.refuse[2]])
        if path == "/departments":
            return 200, {"data": [{"id": self.IT, "name": "IT support", "isDefault": True}, {"id": self.SALES, "name": "Sales"}]}, {}
        if path == "/agents":
            return (200, {"data": [{"id": self.ADA, "firstName": "Ada", "lastName": "Example", "emailId": "ada@example.com"}, {"id": self.BOB, "firstName": "", "lastName": "Bob", "emailId": "bob@example.com"}]}, {}) if "agents" in self.scopes else self.error(403, "SCOPE_MISMATCH", "No scope")
        if path == "/organizationFields":
            return 200, {"data": [{"apiName": "priority", "allowedValues": [{"value": v} for v in ("-None-", "High", "Medium", "Low")]}, {"apiName": "category", "allowedValues": [{"value": v} for v in ("Network", "Hardware")]}]}, {}
        if path == "/tickets" and method == "POST":
            return self._make(json.loads(body))
        if path == "/tickets":
            return 200, {"data": sorted(self.tickets.values(), key=lambda t: -int(t["id"]))[:int(get("limit", "10"))]}, {}
        if path == "/tickets/search":
            found = [t for t in self.tickets.values() if t["ticketNumber"] == get("ticketNumber")]
            return (200, {"data": found, "count": len(found)}, {}) if found else (204, None, {})
        m = re.match(r"^/tickets/(\d+)(/comments|/attachments)?$", path)
        t = m and self.tickets.get(m.group(1))
        if not t:
            return self.error(404, "URL_NOT_FOUND", "The URL given is wrong")
        if method == "GET" and not m.group(2):
            agent = {self.ADA: {"id": self.ADA, "firstName": "Ada", "lastName": "Example"}, self.BOB: {"id": self.BOB, "firstName": "", "lastName": "Bob"}}.get(t["assigneeId"])
            return 200, dict(t, assignee=agent), {}
        if method == "POST" and m.group(2) == "/comments":
            self.comments.append((t["id"], json.loads(body)))
            return 200, {"id": str(len(self.comments))}, {}
        if method == "POST" and m.group(2) == "/attachments":
            self.files.append((t["id"], get("isPublic"), headers.get("Content-Type"), body))
            return 200, {"id": str(len(self.files)), "name": "file"}, {}
        raise AssertionError("NetMedic must never do this: %s %s" % (method, path))

    def _make(self, d):
        if not d.get("subject") or d.get("departmentId") not in (self.IT, self.SALES) or not (d.get("contact") or {}).get("email"):
            return self.error(422, "INVALID_DATA", "The data is invalid", errors=[{"fieldName": "/subject", "errorType": "missing"}])
        self.next += 1
        now = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
        t = dict(d, id=str(9000000 + self.next), ticketNumber=str(self.next), webUrl="%s/support/example/ShowHomePage.do#Cases/dv/%d" % (self.url, 9000000 + self.next), status="Open", statusType="Open", priority=d.get("priority"), assigneeId=d.get("assigneeId"), createdTime=now, modifiedTime=now, closedTime=None)
        self.tickets[t["id"]] = t
        if self.broken:
            self.broken -= 1
            return 0, None, {}
        return 200, t, {}

    def change(self, number, **more):
        """Somebody works on a ticket in Zoho Desk."""
        t = next(t for t in self.tickets.values() if t["ticketNumber"] == str(number))
        t.update(more, modifiedTime=time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime()))
