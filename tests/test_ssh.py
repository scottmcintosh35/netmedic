#!/usr/bin/env python3
"""The Live Terminal with the real OpenSSH client, over HTTPS: signing in, resizing, reconnecting, refusing.

The device is pretended by ssh_device.py, in a network namespace of its own. Needs root, or a system where ordinary users may have namespaces; ip, unshare, openssl and the OpenSSH
client, and the Python packages cryptography and asyncssh; is skipped elsewhere.
"""
import base64
import http.client
import json
import os
import re
import shutil
import signal
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
INSIDE, PASSWORD, DEVICE, US = "NETMEDIC_SSH_LAB", "correct horse battery", "192.168.77.2", "192.168.77.1"
LOGIN = "only-for-this-test"
PROGRAM = [os.environ["NETMEDIC_PROGRAM"]] if os.environ.get("NETMEDIC_PROGRAM") else [sys.executable, "-m", "netmedic"]          # the finished single file, or the source


APART = ["unshare", "-n"] if not os.geteuid() else ["unshare", "-r", "-n"]          # an ordinary user is root only inside, where the system allows that


def missing():
    for name in ("unshare", "nsenter", "ip", "openssl", "ssh", "ssh-keygen"):
        if not shutil.which(name):
            return "needs " + name
    if not os.environ.get(INSIDE) and subprocess.run(APART + ["ip", "link", "add", "v0", "type", "veth", "peer", "name", "v1"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
        return "this computer allows no network of its own here; run it as root"
    try:
        import asyncssh  # noqa: F401
        import cryptography  # noqa: F401
    except ImportError as e:
        return str(e)
    return ""


def run(*args, **more):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE, **more).stdout.decode()


class Stream(threading.Thread):
    """What a page does: read the stream, and keep what each session has said."""

    def __init__(self, page, cookie, ssh=""):
        super().__init__(daemon=True)
        self.out, self.at, self.over, self.jobs, self.explained = {}, {}, {}, {}, {}
        self.c = http.client.HTTPSConnection(US, 8443, timeout=40, context=ssl._create_unverified_context())
        self.c.connect()
        self.sock = self.c.sock
        self.c.request("GET", "/api/terminal/stream?page=%s&ssh=%s" % (page, ssh), headers={"Cookie": cookie})
        self.r = self.c.getresponse()
        self.start()

    def run(self):
        try:
            for line in self.r:
                if not line.startswith(b"data: "):
                    continue
                e = json.loads(line[6:].decode())
                if "d" in e:
                    self.out[e["s"]] = self.out.get(e["s"], b"") + base64.b64decode(e["d"])
                    self.at[e["s"]] = e["at"]
                elif "end" in e:
                    self.over[e["s"]] = e["end"]
                elif "explain" in e:
                    self.explained[e["j"]] = e["explain"]
                elif "e" in e:
                    self.jobs.setdefault(e["j"], []).append(e["e"])
        except (OSError, ValueError, AttributeError, http.client.HTTPException):
            pass

    def wait(self, sid, text, seconds=15):
        end = time.time() + seconds
        while time.time() < end:
            if text in self.out.get(sid, b""):
                return
            time.sleep(0.02)
        raise AssertionError("%r is not in %r" % (text, self.out.get(sid, b"")[-600:]))

    def until(self, where, key, seconds=20):
        end = time.time() + seconds
        while time.time() < end and key not in where:
            time.sleep(0.02)
        return where.get(key)

    def leave(self):
        try:
            self.sock.shutdown(2)
        except OSError:
            pass
        self.join(5)


@unittest.skipUnless(os.environ.get(INSIDE), "runs in a network of its own")
class SSH(unittest.TestCase):
    maxDiff = 2000

    @classmethod
    def setUpClass(cls):
        cls.cookie, cls.dir = None, tempfile.mkdtemp()
        d = cls.dir
        run("ip", "link", "set", "lo", "up")
        cls.holder = subprocess.Popen(["unshare", "-n", "sh", "-c", "echo ready; exec sleep 900"], stdout=subprocess.PIPE)
        cls.holder.stdout.readline()
        run("ip", "link", "add", "v0", "type", "veth", "peer", "name", "v1", "netns", str(cls.holder.pid))
        run("ip", "addr", "add", US + "/24", "dev", "v0")
        run("ip", "link", "set", "v0", "up")
        for a in (["ip", "link", "set", "lo", "up"], ["ip", "addr", "add", DEVICE + "/24", "dev", "v1"], ["ip", "link", "set", "v1", "up"]):
            run("nsenter", "-t", str(cls.holder.pid), "-n", *a)
        for name, words in (("host1", ""), ("host2", ""), ("locked", "a passphrase")):
            run("ssh-keygen", "-q", "-t", "ed25519", "-N", words, "-f", os.path.join(d, name))
        open(d + "/authorized", "w").close()
        cls.serve("host1")
        run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", d + "/key.pem", "-out", d + "/cert.pem", "-days", "2", "-subj", "/CN=lab", stderr=subprocess.DEVNULL)
        os.makedirs(d + "/data")
        cls.server = subprocess.Popen(PROGRAM + ["web", "-p", "8443", "--bind", US, "--data", d + "/data", "--cert", d + "/cert.pem", "--key", d + "/key.pem"], env=dict(os.environ, NETMEDIC_PASSWORD=PASSWORD, PYTHONPATH=ROOT), stdout=subprocess.DEVNULL)
        for _ in range(100):
            try:
                cls.call("GET", "/healthz")
                break
            except OSError:
                time.sleep(0.1)
        cls.cookie = cls.sign_in()
        cls.device = cls.ok("POST", "/api/devices", {"name": "Lab switch", "category": "switch", "address": DEVICE})["id"]
        cls.ok("POST", "/api/settings", {"terminal": True, "terminal_ssh": True, "terminal_grace": 15})

    @classmethod
    def sign_in(cls, name=""):
        return cls.call("POST", "/api/login", dict({"password": PASSWORD}, **({"name": name} if name else {})))[2].getheader("Set-Cookie").split(";")[0]

    @classmethod
    def serve(cls, key):
        cls.sshd = subprocess.Popen(["nsenter", "-t", str(cls.holder.pid), "-n", sys.executable, os.path.join(HERE, "ssh_device.py"), DEVICE, os.path.join(cls.dir, key), cls.dir + "/authorized", LOGIN], stdout=subprocess.PIPE)
        assert cls.sshd.stdout.readline() == b"ready\n"

    @classmethod
    def swap(cls, key):
        cls.sshd.kill()
        cls.sshd.communicate()
        cls.serve(key)

    @classmethod
    def tearDownClass(cls):
        cls.server.send_signal(signal.SIGTERM)
        cls.server.wait(15)
        cls.sshd.kill()
        cls.sshd.communicate()
        cls.holder.kill()
        cls.holder.communicate()
        shutil.rmtree(cls.dir)

    @classmethod
    def call(cls, method, path, body=None, cookie=None):
        c = http.client.HTTPSConnection(US, 8443, timeout=60, context=ssl._create_unverified_context())
        cookie = cookie or cls.cookie
        c.request(method, path, None if body is None else json.dumps(body), dict({"X-Netmedic": "1"}, **({"Cookie": cookie} if cookie else {})))
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, json.loads(data.decode()) if data[:1] in (b"{", b"[") else data, r

    @classmethod
    def ok(cls, method, path, body=None, cookie=None):
        status, data, _ = cls.call(method, path, body, cookie)
        assert status < 300, (status, data)
        return data

    def ask(self, action, cookie=None, **more):
        return self.ok("POST", "/api/terminal", dict(more, action=action), cookie)

    def refused(self, action, words, cookie=None, **more):
        status, data, _ = self.call("POST", "/api/terminal", dict(more, action=action), cookie)
        self.assertGreaterEqual(status, 400, data)
        self.assertRegex(data["error"], words)

    def children(self):
        """The programs that NetMedic runs now. ps ends with 1 when there is none."""
        return subprocess.run(["ps", "-o", "args", "--ppid", str(self.server.pid)], stdout=subprocess.PIPE).stdout.decode()

    def login(self, name, **more):
        return self.ask("login", name=name, people=["administrator"], **more)["id"]

    def connection(self, name, credential=None, **more):
        key = self.ask("connection", **dict({"name": name, "folder": "Lab", "device": self.device, "port": 22, "user": "diag", "credential": credential, "people": ["administrator"]}, **more))["id"]
        self.refused("open", "test the connection first", connection=key, page="0" * 32)
        found = self.ask("test", id=key)
        self.assertEqual(found["key"]["state"], "new")
        self.refused("trust", "test the connection again", id=key, print="SHA256:wrong")
        self.ask("trust", id=key, print=self.ask("test", id=key)["key"]["print"])
        return key

    def open(self, key, page, cookie=None):
        return self.ask("open", cookie, connection=key, page=page, rows=30, cols=100)["session"]["id"]

    def type(self, sid, text, cookie=None):
        self.ask("input", cookie, session=sid, data=text)

    def test_quick_ssh(self):
        page = "d" * 32
        before = self.ask("connections")["connections"]
        stream = Stream(page, self.cookie)
        try:
            sid = self.open("quick:%d:%s:diag:22" % (self.device, DEVICE), page)
            stream.wait(sid, b"yes/no")
            self.type(sid, "yes\r")
            stream.wait(sid, b"assword:")
            self.type(sid, LOGIN + "\r")
            stream.wait(sid, b"$ ")
            self.type(sid, "exit\r")
            self.assertEqual(stream.until(stream.over, sid), "ended")
            self.assertEqual(before, self.ask("connections")["connections"])
        finally:
            stream.leave()

    def test_password(self):
        key, page = self.connection("With a password", self.login("Password", kind="password", password=LOGIN)), "1" * 32
        steps = self.ask("test", id=key)["steps"]
        self.assertEqual([x["level"] for x in steps], ["ok", "ok", "ok"], steps)
        s = Stream(page, self.cookie)
        sid = self.open(key, page)
        s.wait(sid, b"$ ")
        self.type(sid, "size\rterm\rsay gr\u00fcn\r")
        s.wait(sid, b"[30 x 100]")
        s.wait(sid, b"[xterm-256color]")
        s.wait(sid, "[gr\u00fcn]".encode())
        self.ask("resize", session=sid, rows=41, cols=133)
        time.sleep(0.3)
        self.type(sid, "size\r")
        s.wait(sid, b"[41 x 133]")
        self.type(sid, "sleep\r")
        time.sleep(0.3)
        self.type(sid, "\x03")
        s.wait(sid, b"[interrupted]")
        self.assertNotIn(LOGIN, self.children())
        self.assertNotIn(LOGIN, json.dumps(self.ask("connections")))
        for name in os.listdir(self.dir + "/data"):
            path = os.path.join(self.dir, "data", name)
            if os.path.isfile(path):
                with open(path, "rb") as f:
                    self.assertNotIn(LOGIN.encode(), f.read(), name)
        self.type(sid, "exit\r")
        self.assertEqual(s.until(s.over, sid), "ended")
        s.leave()

    def test_flood_and_stalled_input(self):
        """Much output, input that nobody reads, and another session next to it that stays quick."""
        key, page = self.connection("Flood", self.login("Flood", kind="password", password=LOGIN)), "2" * 32
        s = Stream(page, self.cookie)
        a, b = self.open(key, page), self.open(key, page)
        s.wait(a, b"$ ")
        s.wait(b, b"$ ")
        self.type(a, "stall\r")
        for _ in range(5):
            self.type(a, "x" * 20000)
        began = time.time()
        self.type(b, "say quick\r")
        s.wait(b, b"[quick]")
        self.assertLess(time.time() - began, 2)
        s.wait(a, b"[still 8]")
        self.ask("close", session=a)                       # before the pretended device, which has only one thread, looks at all these letters
        self.type(b, "seq 200000\r")
        s.wait(b, b"[end]", 60)
        numbers = [int(x) for x in re.findall(rb"(?m)^(\d+)\r$", s.out[b])]
        self.assertEqual(numbers == list(range(1, 200001)), True, "output was lost or mixed up: %d lines" % len(numbers))
        self.ask("close", session=b)
        s.leave()

    def test_reconnect(self):
        key, page = self.connection("Again", self.login("Again", kind="password", password=LOGIN)), "3" * 32
        s = Stream(page, self.cookie)
        sid = self.open(key, page)
        s.wait(sid, b"$ ")
        at = s.at[sid]
        s.leave()                                          # the browser loses contact
        self.type(sid, "say meanwhile\r")
        time.sleep(1)
        again = Stream(page, self.cookie, "%s:%d" % (sid, at))
        again.wait(sid, b"[meanwhile]")
        self.assertNotIn(b"Lab switch", again.out[sid])
        fresh = Stream("4" * 32, self.cookie, "%s:0" % sid)          # another tab takes it over, with everything from the beginning
        fresh.wait(sid, b"[meanwhile]")
        self.assertIn(b"Lab switch", fresh.out[sid])
        again.leave()
        fresh.leave()
        there = lambda: [x for x in self.ask("sessions")["sessions"] if x["id"] == sid]
        end = time.time() + 45                             # now nobody watches it: after the grace of 15 s it is gone, and ssh with it
        self.assertTrue(there())
        while time.time() < end and there():
            time.sleep(0.5)
        self.assertFalse(there())
        time.sleep(1)
        self.assertNotIn("HostKeyAlias=netmedic-%d " % key, self.children())

    def test_keys(self):
        made = self.ask("login", name="Made here", kind="key", make=True, people=["administrator"])
        public = next(x["public"] for x in made["logins"] if x["id"] == made["id"])
        with open(self.dir + "/authorized", "a") as f, open(self.dir + "/locked.pub") as g:
            f.write(public + "\n" + g.read())
        page, key = "5" * 32, self.connection("Made key", made["id"])
        self.assertEqual(self.ask("test", id=key)["steps"][-1]["title"], "The sign-in works")
        with open(self.dir + "/locked") as f:
            private = f.read()
        self.refused("login", "does not fit", name="x", kind="key", key=private, passphrase="wrong one", people=["administrator"])
        self.refused("login", "public half", name="x", kind="key", key=public, people=["administrator"])
        stored = self.connection("Stored passphrase", self.login("Locked, stored", kind="key", key=private, passphrase="a passphrase"))
        self.assertEqual(self.ask("test", id=stored)["steps"][-1]["title"], "The sign-in works")
        s = Stream(page, self.cookie)
        asks = self.open(self.connection("Asks", self.login("Locked, asks", kind="key", key=private)), page)
        s.wait(asks, b"Enter passphrase")
        self.type(asks, "a passphrase\r")
        s.wait(asks, b"$ ")
        typed = self.open(self.connection("Types it"), page)          # no stored login at all
        s.wait(typed, b"assword:")
        self.type(typed, LOGIN + "\r")
        s.wait(typed, b"$ ")
        for sid in (asks, typed):
            self.ask("close", session=sid)
        s.leave()

    def test_wrong_login_and_changed_key(self):
        page, s = "6" * 32, Stream("6" * 32, self.cookie)
        bad = self.connection("Wrong", self.login("Wrong", kind="password", password="not the right one"))
        self.assertIn("refused this login", self.ask("test", id=bad)["steps"][-1]["text"])
        self.assertEqual(s.until(s.over, self.open(bad, page)), "lost")
        good = self.connection("Swapped", self.login("Swapped", kind="password", password=LOGIN))
        self.swap("host2")
        try:
            self.assertEqual(self.ask("test", id=good)["key"]["state"], "changed")
            sid = self.open(good, page)
            s.wait(sid, b"REMOTE HOST IDENTIFICATION HAS CHANGED")
            self.assertEqual(s.until(s.over, sid), "lost")
        finally:
            self.swap("host1")
            s.leave()

    def test_who_may(self):
        login = self.login("Mine", kind="password", password=LOGIN)
        key, page = self.connection("Mine", login), "7" * 32
        for name, role in (("Ada", "administrator"), ("Tom", "technician")):
            self.ok("POST", "/api/accounts", {"name": name, "role": role, "password": PASSWORD})
        ada, tom = self.sign_in("Ada"), self.sign_in("Tom")
        for action, more in (("connections", {}), ("sessions", {}), ("open", {"connection": key, "page": page}), ("login", {"name": "x", "kind": "password", "password": "x", "people": ["Tom"]}), ("terminate", {"session": "x"})):
            self.refused(action, "only for administrators", tom, **more)
        self.assertNotIn("Mine", json.dumps(self.ask("connections", ada)["connections"]))
        self.refused("open", "not shared with you", ada, connection=key, page=page)
        self.refused("connection-delete", "not shared with you", ada, id=key)
        everything = {"name": "Mine", "folder": "Lab", "device": self.device, "port": 22, "user": "diag", "credential": login, "people": ["administrator", "ada"]}
        self.ask("connection", id=key, **everything)
        self.refused("open", "stored login", ada, connection=key, page=page)          # the login is a second lock
        self.refused("connection", "stored login", ada, id=key, **dict(everything, user="other"))
        self.ask("login", id=login, name="Mine", kind="password", people=["administrator", "ada"])
        s = Stream(page, ada)
        sid = self.open(key, page, ada)
        s.wait(sid, b"$ ")
        self.refused("input", "unavailable", session=sid, data="x")          # not even an administrator types for somebody else
        self.assertTrue([x for x in self.ask("sessions")["sessions"] if x["id"] == sid and x["who"] == "Ada" and not x["own"]])
        self.ask("terminate", session=sid)
        self.assertEqual(s.until(s.over, sid), "terminated")
        sid = self.open(key, page, ada)                    # taking back what was shared ends what is open
        s.wait(sid, b"$ ")
        self.ask("connection", id=key, **dict(everything, people=["administrator"]))
        self.assertEqual(s.until(s.over, sid), "changed")
        s.leave()
        other = self.sign_in()                             # signing out ends everything at once
        sid = self.open(key, "9" * 32, other)
        self.ok("POST", "/api/logout", {}, other)
        time.sleep(3)
        self.assertFalse([x for x in self.ask("sessions")["sessions"] if x["id"] == sid])
        log = json.dumps(self.ok("GET", "/api/access/log?q=SSH"))
        for words in ("SSH session requested", "SSH session terminated", "Key of a device confirmed", "SSH login added", "authorization changed"):
            self.assertIn(words, log)
        self.assertNotIn(LOGIN, log)

    def usage(self):
        """What the server holds: open files, threads, memory in KiB, and programs."""
        with open("/proc/%d/status" % self.server.pid) as f:
            s = dict(line.split(":", 1) for line in f)
        return len(os.listdir("/proc/%d/fd" % self.server.pid)), int(s["Threads"]), int(s["VmRSS"].split()[0]), self.children().count("HostKeyAlias")

    def test_many_at_once_and_nothing_is_left(self):
        key = self.connection("Many", self.login("Many", kind="password", password=LOGIN))

        def round_(n):
            page = "%032x" % (0xc0000 + n)
            s, found = Stream(page, self.cookie), []
            tries = [threading.Thread(target=lambda: found.append(self.call("POST", "/api/terminal", {"action": "open", "connection": key, "page": page, "rows": 24, "cols": 80}))) for _ in range(10)]
            for t in tries:
                t.start()
            for t in tries:
                t.join()
            sids = [data["session"]["id"] for status, data, _ in found if status == 200]
            self.assertEqual(len(sids), 8, "ten at the same moment, and eight are allowed for one person")
            self.assertTrue(all("Active sessions" in data["error"] for status, data, _ in found if status != 200))
            for i, sid in enumerate(sids):
                s.wait(sid, b"$ ", 30)
                self.ask("resize", session=sid, rows=20 + i, cols=90 + i)
                self.type(sid, "say only-%d\r" % i)
            for i, sid in enumerate(sids):                 # each has its own size and its own output
                s.wait(sid, b"[only-%d]" % i)
                self.type(sid, "size\r")
                s.wait(sid, b"[%d x %d]" % (20 + i, 90 + i))
                self.assertEqual(set(re.findall(rb"\[only-\d\]", s.out[sid])), {b"[only-%d]" % i}, "something of another session")
            for i, sid in enumerate(sids):                 # half of them are closed here, half by the device
                self.type(sid, "exit\r") if i % 2 else self.ask("close", session=sid)
            for sid in sids[1::2]:                         # a page that closed one itself is not told again
                self.assertEqual(s.until(s.over, sid), "ended")
            s.leave()

        def settled():
            end = time.time() + 20
            while time.time() < end and self.usage()[3]:
                time.sleep(0.2)
            time.sleep(2)
            return self.usage()

        for n in range(2):                                 # the first rounds fill what is kept for later
            round_(n)
        first = settled()
        for n in range(2, 2 + int(os.environ.get("ROUNDS", 4))):
            round_(n)
        last, end = settled(), time.time() + 30             # that a page has gone away is noticed by the next sign of life, every 10 seconds
        while time.time() < end and (last[0] > first[0] or last[1] > first[1]):
            time.sleep(1)
            last = self.usage()
        print("files, threads, KiB, ssh: %s -> %s" % (first, last), file=sys.stderr)
        self.assertEqual(last[3], 0, "ssh goes on although every session is over")
        self.assertLessEqual(last[0], first[0], "open files are left")
        self.assertLessEqual(last[1], first[1], "threads are left")
        self.assertLess(last[2], first[2] + 12 * 1024, "memory grows")
        run_ = subprocess.run(["ps", "-eo", "ppid,stat,args"], stdout=subprocess.PIPE).stdout.decode()
        self.assertFalse([x for x in run_.splitlines() if x.split()[0] == str(self.server.pid) and x.split()[1].startswith("Z")], "dead programs that nobody has collected")

    def test_never_the_server(self):
        own = self.ok("POST", "/api/devices", {"name": "Myself", "category": "server", "address": US})["id"]
        c = {"name": "Self", "folder": "", "port": 22, "user": "diag", "credential": None, "people": ["administrator"]}
        self.refused("connection", "server that NetMedic runs on", device=own, **c)
        self.refused("connection", "root is not possible", device=self.device, **dict(c, user="Root"))
        self.refused("connection", "choose a device", device=0, **c)
        self.ok("POST", "/api/settings", {"terminal_blocked": [DEVICE]})
        try:
            self.refused("connection", "has blocked SSH", device=self.device, **c)
        finally:
            self.ok("POST", "/api/settings", {"terminal_blocked": []})

    def test_turned_off(self):
        key, page = self.connection("Off", self.login("Off", kind="password", password=LOGIN)), "a" * 32
        s = Stream(page, self.cookie)
        sid = self.open(key, page)
        s.wait(sid, b"$ ")
        self.ok("POST", "/api/settings", {"terminal_ssh": False})
        try:
            self.assertEqual(s.until(s.over, sid), "changed")
            self.refused("open", "turned off", connection=key, page=page)
        finally:
            self.ok("POST", "/api/settings", {"terminal_ssh": True})
            s.leave()

    def test_guided(self):
        page, s = "b" * 32, Stream("b" * 32, self.cookie)
        job = self.ask("run", device=self.device, tool="ping", options={"count": 3}, page=page)["job"]
        found = s.until(s.explained, job)
        self.assertEqual(found["level"], "ok", found)
        self.assertIn("All 3 pings answered", found["title"])
        self.assertTrue(any(e["t"] == "line" for e in s.jobs[job]))
        rows = self.ok("GET", "/api/device/%d/history?kind=test" % self.device)["rows"]
        self.assertTrue([r for r in rows if job in (r["link"] or "")], "the run belongs to the history of the device")
        job = self.ask("run", device=self.device, tool="ports", page=page)["job"]
        self.assertEqual(s.until(s.explained, job)["level"], "ok")
        s.leave()


if __name__ == "__main__":
    why = missing()
    if why:
        print("skipped: " + why)
        sys.exit(0)
    if not os.environ.get(INSIDE):
        sys.exit(subprocess.call(APART + [sys.executable] + sys.argv, env=dict(os.environ, **{INSIDE: "1"})))
    unittest.main()
