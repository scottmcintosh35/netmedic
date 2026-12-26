"""Simulated servers for tests: Zabbix, NetBox and Zoho Desk, as far as NetMedic talks to them. Nothing leaves this computer.

The answers of Zabbix and NetBox were compared with real servers (Zabbix 6.0, 7.0 and 7.4, NetBox 4.x). Those of Zoho Desk
follow its public documentation. Every token and password here is made up.
"""
import http.server
import json
import re
import socketserver
import struct
import threading
import time
from urllib.parse import parse_qs, urlsplit


class Site:
    """A small web server. answer(method, path, query, headers, body) -> (status, JSON or bytes or None, headers)."""

    def __init__(self, port=0):
        self.asked, self.down, self.lock = [], None, threading.RLock()          # down: a status that every request gets, as in an outage
        site = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def handle_one(self):
                u, n = urlsplit(self.path), int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else b""
                with site.lock:
                    site.asked.append((self.command, u.path, parse_qs(u.query, keep_blank_values=True), dict(self.headers), body))
                    status, answer, more = (site.down, {"error": "down"}, {}) if site.down else site.answer(self.command, u.path, parse_qs(u.query, keep_blank_values=True), self.headers, body)
                data = b"" if answer is None else answer if isinstance(answer, bytes) else json.dumps(answer).encode()
                self.send_response(status)
                for k, v in dict({"Content-Type": "application/json", "Content-Length": str(len(data))}, **more).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PATCH = do_DELETE = do_PUT = handle_one

            def log_message(self, *a):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.url = "http://127.0.0.1:%d" % self.port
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
