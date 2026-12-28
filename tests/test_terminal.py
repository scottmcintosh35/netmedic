#!/usr/bin/env python3
"""The Live Terminal without a network: who may do what, what is stored and how, the program behind a session, and guided diagnostics.

test_ssh.py does the same with the real SSH client and a device."""
import hashlib
import http.client
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from test_web import PASSWORD, Base  # noqa: E402

from netmedic import guided, sshclient, termstore  # noqa: E402
from netmedic import terminal as t  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from netmedic.permissions import person  # noqa: E402

WEBUI = Path(t.__file__).parent / "webui"
KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIO" + "a" * 41
CLIENT = os.access("/usr/bin/ssh-keygen", os.X_OK)                           # not in the slim Python images
SECRET = "only-for-this-test"


class Web(Base):
    """Over HTTP: guided diagnostics work, and everything of SSH is refused."""

    def post(self, body, cookie=None):
        status, data, _ = self.call("POST", "/api/terminal", body, cookie or self.cookie)
        return status, json.loads(data)

    def settings(self, **values):
        self.assertEqual(self.call("POST", "/api/settings", values, self.cookie)[0], 200)

    def test_1_off_by_default(self):
        self.assertEqual(self.post({"action": "info"})[0], 400)
        self.assertEqual(self.call("GET", "/api/terminal/stream?page=" + "a" * 32, cookie=self.cookie)[0], 400)
        self.assertEqual(self.call("POST", "/api/terminal", {"action": "info"})[0], 401)
        self.assertEqual(self.call("GET", "/api/terminal/stream?page=" + "a" * 32)[0], 401)

    def test_2_http(self):
        self.settings(terminal=True)
        for who, role in (("Sam", "standard"), ("Tom", "technician"), ("Ada", "administrator")):
            self.assertEqual(self.call("POST", "/api/accounts", {"name": who, "role": role, "password": who + " long password"}, self.cookie)[0], 200)
        sam, tom, ada = (self.sign_in(n, n + " long password") for n in ("Sam", "Tom", "Ada"))
        device = json.loads(self.call("POST", "/api/devices", {"name": "Printer", "category": "printer", "address": "192.168.55.5"}, self.cookie)[1])["id"]
        info = self.post({"action": "info"})[1]
        self.assertEqual((info["secure"], info["ssh"]["on"], info["connections"], info["sessions"]), (False, False, [], []))
        self.assertIn("storage", [x["id"] for x in info["tools"]])
        for cookie in (sam, tom):
            status, info = self.post({"action": "info"}, cookie)
            self.assertEqual((status, info["ssh"]["may"], info["connections"], info["sessions"]), (200, False, [], []))
            for action in ("connections", "sessions", "terminate", "open", "input", "connection", "login", "test", "trust"):
                self.assertEqual(self.post({"action": action, "session": "x"}, cookie)[0], 400, action)
        info = self.post({"action": "info", "device": device}, sam)[1]
        self.assertEqual((info["ip"], bool(info["problem"])), ("", True), "without the right to see devices, not even its address")
        self.assertEqual(self.post({"action": "run", "tool": "ping", "device": device, "page": "a" * 32}, sam)[0], 400)
        self.assertEqual(self.post({"action": "connections"}, ada)[0], 200)
        self.settings(terminal_ssh=True)
        for action in ("open", "input", "connection", "connection-delete", "favorite", "login", "login-delete", "test", "trust"):
            status, answer = self.post({"action": action, "id": 1, "connection": 1}, ada)
            self.assertEqual((status, "HTTPS" in answer["error"]), (400, True), (action, answer))
        for body in ({"action": "run", "tool": "shell"}, {"action": "run", "tool": "ping", "options": {"x": 1}}, {"action": "run", "tool": "ping", "options": {"count": "1; id"}}, {"action": ["run"]}, {}, {"action": "run", "tool": "ping", "page": "../x"}):
            self.assertEqual(self.post(body)[0], 400, body)
        self.assertEqual(self.call("GET", "/api/terminal/stream?page=%s&ssh=x:1" % ("a" * 32), cookie=self.cookie)[0], 400)
        self.assertEqual(self.call("POST", "/api/terminal", json.dumps({"action": "info"}), self.cookie, headers={})[0], 403, "from another site")

    def stream(self, page):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        self.addCleanup(c.close)
        c.request("GET", "/api/terminal/stream?page=" + page, headers={"Cookie": self.cookie})
        r = c.getresponse()
        self.assertEqual(r.getheader("Content-Type"), "text/event-stream")
        return (json.loads(x[6:].decode()) for x in iter(r.readline, b"") if x.startswith(b"data: "))

    def test_3_guided(self):
        self.settings(terminal=True)
        page = "b" * 32
        events = self.stream(page)
        self.assertEqual(next(events), {"hello": True})
        self.assertIn("storage is free", self.post({"action": "run", "tool": "storage", "page": page})[1]["result"]["title"])
        status, answer = self.post({"action": "run", "tool": "ping", "options": {"count": 1}, "page": page})
        self.assertEqual(status, 200, answer)
        mine = []
        for e in events:
            if e.get("j") == answer["job"]:
                mine.append(e)
                if e.get("done"):
                    break
        self.assertEqual(set(mine[-1]["explain"]), {"level", "title", "meaning", "next"})
        self.assertEqual([e["n"] for e in mine[:-1]], sorted({e["n"] for e in mine[:-1]}), "everything once, in order")
        job = self.post({"action": "run", "tool": "ping", "options": {"count": 50}, "page": page})[1]["job"]
        self.assertEqual(self.call("POST", "/api/jobs/%s/stop" % job, {}, self.cookie)[0], 200)
        self.assertTrue(next(e for e in events if e.get("j") == job and e.get("done"))["explain"]["level"] in ("warn", "bad"))

    def test_4_presets(self):
        self.settings(terminal=True)
        presets = lambda cookie=None: [p for p in self.post({"action": "info"}, cookie)[1]["presets"] if not isinstance(p["id"], str)]
        self.assertEqual(self.call("POST", "/api/accounts", {"name": "Eve", "role": "technician", "password": PASSWORD}, self.cookie)[0], 200)
        eve = self.sign_in("Eve", PASSWORD)
        self.assertEqual(self.post({"action": "preset", "name": "Mine", "shared": False, "steps": [["ping", {"count": 5}], ["ports", {}]]}, eve)[0], 200)
        self.assertEqual((len(presets(eve)), len(presets())), (1, 0))
        self.assertEqual(self.post({"action": "preset", "name": "For all", "shared": True, "steps": [["ping", {}]]}, eve)[0], 400, "only administrators share")
        self.assertEqual(self.post({"action": "preset", "name": "For all", "shared": True, "steps": [["ping", {}]]})[0], 200)
        both = presets(eve)
        self.assertEqual(sorted((p["name"], p["own"]) for p in both), [("For all", False), ("Mine", True)])
        self.assertEqual(self.post({"action": "preset-delete", "id": next(p["id"] for p in both if not p["own"])}, eve)[0], 400)
        self.assertEqual(self.post({"action": "preset-delete", "id": next(p["id"] for p in both if p["own"])}, eve)[0], 200)
        for steps in ([], [["shell", {}]], [["ping", {"count": 10 ** 9}]], "x", [["ping", {}]] * 11):
            self.assertEqual(self.post({"action": "preset", "name": "x", "shared": False, "steps": steps})[0], 400, steps)


class Rules(unittest.TestCase):
    def test_folder_of_the_server(self):
        """The profiles that an administrator of the server keeps in a folder, as in 1.9.0."""
        with tempfile.TemporaryDirectory() as folder, patch.object(t, "ROOT", Path(folder)):
            p = dict(name="demo", ip="172.16.64.5", device=23, operators=["Ada"], user="ops", port=22)

            def save(**change):
                (t.ROOT / "profiles.json").write_text(json.dumps([dict(p, **change)]))
            save()
            admin = person("Ada", "administrator")
            for who in (person("Sam", "administrator"), person("Ada", "technician"), person("Ada", "administrator", sites=[0])):
                self.assertFalse(t.profiles(who, 23, p["ip"]))
            self.assertFalse(t.profiles(admin, 24, p["ip"]))
            self.assertFalse(t.profiles(admin, 23, "172.16.64.6"))
            self.assertTrue(t.profiles(admin, 23, p["ip"]))
            save(user="root")
            self.assertFalse(t.profiles(admin, 23, p["ip"]))

    @unittest.skipUnless(CLIENT, "needs the OpenSSH client")
    def test_key_of_the_folder_needs_a_passphrase(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(t, "ROOT", Path(folder)):
            p = dict(name="demo", ip="192.168.50.5", device=23, operators=["Ada"], user="ops", port=22)
            (t.ROOT / "known_hosts").touch()
            for password in ("", "test-only"):
                subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-f", str(t.ROOT / "demo.key"), "-N", password], check=True)
                if password:
                    args = t.command(p)
                    self.assertIn("-oStrictHostKeyChecking=yes", args)
                    self.assertIn(p["ip"], args)
                else:
                    self.assertRaises(UserError, t.command, p)
                (t.ROOT / "demo.key").unlink()
                (t.ROOT / "demo.key.pub").unlink()

    def test_never_the_server(self):
        for ip in ("127.0.0.1", "0.0.0.0", "169.254.169.254", "224.0.0.1"):
            self.assertRaises(UserError, sshclient.refuse, ip)
        self.assertRaises(UserError, sshclient.refuse, "192.168.50.9", ["192.168.50.9"])
        sshclient.refuse("192.168.50.9", ["192.168.50.10"])

    def test_never_the_host_of_the_containers(self):
        """The gateway of a Docker network is the server itself. On the network of the server, the gateway is a router, which is a device like others."""
        with tempfile.TemporaryDirectory() as d:
            for name, uevent, hardware in (("veth", "INTERFACE=veth\n", False), ("card", "INTERFACE=card\n", True), ("br0", "DEVTYPE=bridge\nINTERFACE=br0\n", False)):
                os.makedirs(os.path.join(d, name, "device") if hardware else os.path.join(d, name))
                with open(os.path.join(d, name, "uevent"), "w") as f:
                    f.write(uevent)
            blank = {"family": 4, "dst": "default", "gateway": None, "iface": None, "nexthops": []}
            for name, container, refused in (("veth", True, True), ("veth", False, False), ("card", True, False), ("br0", True, False)):
                for route in (dict(blank, gateway="192.168.50.254", iface=name), dict(blank, nexthops=[{"gateway": "192.168.50.254", "iface": name}])):
                    with patch.object(sshclient, "NET", d), patch.object(sshclient, "CONTAINER", (d if container else d + "/none",)), patch.object(sshclient.kernel, "routes", return_value=[route]):
                        self.assertEqual(sshclient._bridge_gateway(), {"192.168.50.254"} if refused else set(), (name, container))
                        if refused:
                            self.assertRaisesRegex(UserError, "host of the containers", sshclient.refuse, "192.168.50.254")
                        else:
                            sshclient.refuse("192.168.50.254")
        for r in sshclient.kernel.routes():                # the real ones have these fields
            self.assertLessEqual({"gateway", "iface", "nexthops"}, set(r))

    def test_arguments(self):
        args = sshclient.arguments("192.168.50.5", 2222, "ops", "/x/known", alias="netmedic-1")
        text = " ".join(args)
        for word in ("StrictHostKeyChecking=yes", " -a ", " -x ", "ClearAllForwardings=yes", "PermitLocalCommand=no"):
            self.assertIn(word, text)
        self.assertIn("-F", text, "no configuration file is read")

    def test_explained(self):
        job = SimpleNamespace(stopped=False, timed_out=False, code=0)
        ping = lambda loss, avg: [{"t": "table", "headers": ["TARGET", "LOSS", "AVG", "JITTER"], "rows": [[["x", ""], [loss, ""], [avg, ""], ["1.0 ms", ""]]]}]
        for loss, avg, level in (("0.0% (0/10)", "2.0 ms", "ok"), ("0.0% (0/10)", "200.0 ms", "warn"), ("10.0% (1/10)", "2.0 ms", "bad"), ("100.0% (10/10)", "-", "bad")):
            found = guided.explain("ping", job, ping(loss, avg))
            self.assertEqual(found["level"], level, found)
            self.assertTrue(found["meaning"] and found["next"])
        self.assertEqual(guided.explain("ping", SimpleNamespace(stopped=True, timed_out=False, code=1), [])["title"], "Stopped")

    def test_every_tool_exists(self):
        from netmedic.web import build_argv
        for tool in guided.TOOLS:
            command, values = guided.request(tool, {}, "" if tool == "storage" else "192.168.50.5", tool == "storage")
            if command:
                self.assertIn("192.168.50.5", " ".join(build_argv(command, values, "/tmp")[0]), tool)


@unittest.skipUnless(termstore.Fernet, "needs the package cryptography")
class Store(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.s = termstore.TermStore(self.dir.name)
        self.ada, self.bob = person("Ada", "administrator"), person("Bob", "administrator")

    def fill(self, s=None):
        s = s or self.s
        login = s.save_credential(self.ada, None, "Switches", "password", {"password": SECRET}, "", False, ["ada"], 1000)
        key = s.save_connection(self.ada, None, s.clean({"name": "Core", "folder": "Main", "port": 22, "user": "ops", "people": ["ada"], "idle": 0, "longest": 0}), 5, 900.0, login, 1000)
        s.trust(key, KEY)
        s.mark(self.ada, key, favorite=True)
        s.save_preset(self.ada, "Look", True, [["ping", {"count": 5}]], 1000)
        return login, key

    def test_encrypted(self):
        login, _ = self.fill()
        self.assertEqual(self.s.vault.open(self.s.credentials()[login]["secret"]), {"password": SECRET})
        for f in Path(self.dir.name).iterdir():
            self.assertNotIn(SECRET.encode(), f.read_bytes(), f.name)
            self.assertEqual(stat.S_IMODE(f.stat().st_mode) & 0o077, 0, f.name)
        with tempfile.TemporaryDirectory() as other, patch.dict(os.environ, NETMEDIC_VAULT_KEY_FILE=other + "/key"):
            Path(other, "key").write_text("short")
            self.assertRaises(UserError, termstore.Vault(self.dir.name).seal, {"password": "x"})
            Path(other, "key").write_text("a long enough passphrase for the vault, from Docker")
            v = termstore.Vault(self.dir.name)
            self.assertEqual(v.open(v.seal({"password": "x"})), {"password": "x"})
            self.assertFalse(v.readable(self.s.credentials()[login]["secret"]), "another key opens nothing")

    def test_another_address_forgets_the_key(self):
        _, key = self.fill()
        old = self.s.connection(key)
        self.assertEqual(old["hostkey"], KEY)
        same = {k: old[k] for k in ("name", "folder", "port", "user", "people", "idle", "longest")}
        self.s.save_connection(self.ada, old, self.s.clean(dict(same, name="Other name")), 5, 900.0, old["credential"], 2000)
        self.assertEqual(self.s.connection(key)["hostkey"], KEY)
        self.s.save_connection(self.ada, self.s.connection(key), self.s.clean(dict(same, port=2222)), 5, 900.0, old["credential"], 2000)
        self.assertFalse(self.s.connection(key)["hostkey"])

    def test_wrong_values(self):
        good = {"name": "x", "folder": "", "port": 22, "user": "ops", "people": [], "idle": 0, "longest": 0}
        for wrong in ({"user": "root"}, {"user": "-oProxyCommand=id"}, {"user": "a b"}, {"port": 0}, {"port": True}, {"name": ""}, {"name": "x\ny"}, {"people": "ada"}, {"idle": -1}):
            self.assertRaises(UserError, self.s.clean, dict(good, **wrong))

    def test_forgotten(self):
        _, key = self.fill()
        self.s.forget_person("Ada")
        self.assertFalse(termstore.in_list(self.ada, self.s.connection(key)["people"]), "a new account of the same name gets nothing")
        self.assertFalse(self.s.marks(self.ada))
        self.s.forget_device(5)
        self.assertFalse(self.s.connections())

    def test_there_and_back(self):
        login, key = self.fill()
        for private, portable, other_key, readable in ((True, True, True, True), (True, False, True, False), (True, False, False, True), (False, False, True, False)):
            x = self.s.checked(json.loads(json.dumps(self.s.for_backup(private, portable))))
            self.assertNotIn(SECRET, json.dumps(x))
            with tempfile.TemporaryDirectory() as folder:
                if not other_key:
                    Path(folder, "terminal.key").write_bytes(Path(self.dir.name, "terminal.key").read_bytes())
                    os.chmod(folder + "/terminal.key", 0o600)
                new = termstore.TermStore(folder)
                self.assertEqual(new.lost(x), [] if readable else ["Switches"], (private, portable, other_key))
                new.replace(x)
                self.assertEqual(new.connection(key)["hostkey"], KEY)
                token = new.credentials()[login]["secret"]
                self.assertEqual(new.vault.open(token) if readable else token, {"password": SECRET} if readable else "")
        for ruin in (lambda x: x["connections"][0].update(user="root"), lambda x: x["presets"][0].update(steps='[["shell", {}]]'), lambda x: x.pop("marks"), lambda x: x["connections"][0].update(hostkey="x\nEvil"), lambda x: x["connections"].append(x["connections"][0])):
            x = json.loads(json.dumps(self.s.for_backup(True)))
            ruin(x)
            self.assertRaises((ValueError, KeyError, TypeError, UserError), self.s.checked, x)

    @unittest.skipUnless(CLIENT, "needs the OpenSSH client")
    def test_keys(self):
        private, public = sshclient.new_key()[:2]
        self.assertIn("PRIVATE KEY", private)
        self.assertTrue(public.startswith("ssh-ed25519 "))
        self.assertFalse([f for f in os.listdir("/tmp") if f.startswith("netmedic-key")], "no key stays on the disk")


class Session(unittest.TestCase):
    """The program behind a session, with a harmless one in place of ssh."""

    def client(self, *args):
        self.ended = []
        c = sshclient.Client(list(args), dict(os.environ, TERM="xterm"), (), (24, 80), self.ended.append)
        self.addCleanup(c.close, "closed")
        return c

    def until(self, f, seconds=10):
        end = time.time() + seconds
        while time.time() < end:
            if f():
                return
            time.sleep(0.02)
        self.fail("this did not happen")

    def test_typing_and_size(self):
        c = self.client("/bin/sh")
        c.write("stty size\n")
        self.until(lambda: b"24 80" in c.since(0)[1])
        c.resize(41, 133)
        c.write("stty size\n")
        self.until(lambda: b"41 133" in c.since(0)[1])
        for size in (("a", 80), (True, 80), (None, None), (24.5, 80)):
            self.assertRaises(UserError, c.resize, *size)
        c.write("exit 3\n")
        self.until(lambda: c.ended is not None)
        self.until(lambda: self.ended == [c])

    def test_nobody_reads(self):
        """Much input for a program that takes none: the session stays usable, and ends at once."""
        c = self.client("/bin/sh", "-c", "stty raw -echo; echo ready; sleep 60")
        self.until(lambda: b"ready" in c.since(0)[1])
        began = time.time()
        with self.assertRaises(UserError):
            for _ in range(100):
                c.write("x" * 8000)
        c.close("closed")
        self.until(lambda: c.ended is not None)
        self.assertLess(time.time() - began, 5)

    def test_flood(self):
        """Everything arrives in order; of what nobody has fetched, the newest part is kept."""
        c = self.client("/bin/sh", "-c", "i=0; while [ $i -lt 300000 ]; do echo $i; i=$((i+1)); done; echo end")
        self.until(lambda: c.ended is not None, 40)
        start, data = c.since(0)
        self.assertGreater(start, 0)
        self.assertLessEqual(len(data), 2 << 20)
        while True:                                        # it comes in pieces
            more = c.since(start + len(data))[1]
            if not more:
                break
            data += more
        lines = data.decode().split("\r\n")[1:-2]
        self.assertEqual(lines, [str(i) for i in range(int(lines[0]), 300000)])


class Library(unittest.TestCase):
    def test_xterm_is_what_was_published(self):
        """The files of xterm.js are bundled unchanged, with their licenses. After an update these sums are new."""
        for name, digest in XTERM.items():
            self.assertEqual(hashlib.sha256((WEBUI / name).read_bytes()).hexdigest(), digest, name)
        self.assertIn("Permission is hereby granted", (WEBUI / "xterm-license.txt").read_text())


XTERM = {
    "xterm-fit.mjs": "2d87e1bddc73be9111de8beee5370c3bb7aac9c94e18e6f245f02ca741ef1769",
    "xterm-links.mjs": "cce9cc1905c4d369dfa70ef0ed1eea12700754818a6c480d1fd94895dddd1a25",
    "xterm-search.mjs": "3ea90162233f867b938cd29b8ad98f589643436bbb5445bd11b825dc99ff0c04",
    "xterm.mjs": "b336ec65a086c056d4804b3d4c2347da5663d3f23c3f25be866467bd8857ad59",
    "xterm.css": "854a7c0fb70e8b1a083c16797ab827299fb18744f5ad34f227b48337e33293c6",
}

if __name__ == "__main__":
    unittest.main()
