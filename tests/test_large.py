#!/usr/bin/env python3
"""What keeps NetMedic quick with many devices and a long history. The times themselves are measured with tests/measure.py."""
import gzip
import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import measure  # noqa: E402
from netmedic import devices, journal, privacy, settings, web, workers  # noqa: E402


class Pages(unittest.TestCase):
    """An installation with 300 devices, on a real web server."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.folder.cleanup)
        cls.addClassCleanup(os.environ.pop, "NETMEDIC_DATA", None)
        measure.fill(cls.folder.name, 300, 30, 9, 2, 60)
        cls.app = web.App(measure.PASSWORD, cls.folder.name)
        cls.addClassCleanup(cls.app.links.stop)
        with cls.app.monitor.lock:
            cls.app.monitor.sync(settings.current(), time.time())
        cls.server = web.Server(("127.0.0.1", 0), type("Handler", (web.Handler,), {"app": cls.app, "log_message": lambda *_: None}))
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)
        threading.Thread(target=cls.server.serve_forever, args=(0.05,), daemon=True).start()
        cls.con = http.client.HTTPConnection("127.0.0.1", cls.server.server_address[1])
        cls.addClassCleanup(cls.con.close)
        cls.con.request("POST", "/api/login", json.dumps({"password": measure.PASSWORD}), {"Content-Type": "application/json", "X-Netmedic": "1"})
        r = cls.con.getresponse()
        r.read()
        cls.cookie = r.getheader("Set-Cookie").split(";")[0]

    def get(self, path, status=200):
        self.con.request("GET", path, headers={"Cookie": self.cookie})
        r = self.con.getresponse()
        data = r.read()
        self.assertEqual(r.status, status, (path, data[:200]))
        return json.loads(data)

    def test_local_preview_and_sort_work(self):
        self.app.look.shelf.clear()
        with mock.patch("netmedic.inventory.decorate", side_effect=AssertionError):
            brief = self.get("/api/devices?brief=1")
            self.assertTrue(any(d["state"] == "known" for d in brief["devices"]))
        with mock.patch.object(devices, "sort_key", wraps=devices.sort_key) as make:
            page = self.get("/api/devices?page=0&sort=name")
            self.assertEqual(make.call_count, page["fit"])

    def test_first_map_returns_the_right_layout(self):
        def save(group, places):
            self.con.request("POST", "/api/map/layout", json.dumps({"group": group, "places": places}), {"Cookie": self.cookie, "X-Netmedic": "1"})
            r = self.con.getresponse()
            self.assertEqual(r.status, 200, r.read())

        for group, xy in (("location", [30, 40]), ("", [50, 60])):
            save(group, {"device:1": xy})
            self.addCleanup(save, group, {})
            first = self.get("/api/map?group=auto")
            self.assertEqual(first["group"], group)
            self.assertEqual(first["places"]["device:1"], xy)
            with mock.patch("netmedic.topology.places", side_effect=AssertionError):
                self.assertEqual(set(self.get("/api/map?group=auto&have=" + first["mark"])), {"now", "mark"})

    def test_the_list_of_devices_comes_in_pages(self):
        every = self.get("/api/devices")["devices"]
        known = [d["name"] for d in every if d["state"] == "known"]
        self.assertGreater(len(known), 200)
        first = self.get("/api/devices?page=0")
        self.assertEqual((len(first["devices"]), first["page"], first["pages"], first["fit"], first["pool"], first["counts"]["known"]), (100, 0, (len(known) + 99) // 100, len(known), len(known), len(known)))
        got = [d["name"] for n in range(first["pages"]) for d in self.get("/api/devices?page=%d" % n)["devices"]]
        self.assertEqual(got, known, "every device once, in the same order")
        self.assertEqual(self.get("/api/devices?page=9999")["page"], first["pages"] - 1, "after the last page comes the last page")
        one = every[7]
        for query in ("q=" + one["address"], "q=%s+%s" % (one["address"], one["name"].split()[-1])):
            self.assertIn(one["name"], [d["name"] for d in self.get("/api/devices?page=0&" + query)["devices"]])
        x = self.get("/api/devices?page=0&category=%s&location=%s" % (one["category"], one["location"].replace(" ", "+")))
        self.assertEqual([d["name"] for d in x["devices"]], [d["name"] for d in every if d["state"] == "known" and d["category"] == one["category"] and d["location"] == one["location"]][:100])
        self.assertEqual(x["counts"], first["counts"], "the numbers above the list are about all devices")
        self.assertEqual(self.get("/api/devices?page=0&q=no+such+thing")["devices"], [])
        for bad in ("status=odd", "show=odd", "category=odd"):
            self.get("/api/devices?page=0&" + bad, 400)

    def test_a_change_is_in_the_list_at_once(self):
        self.get("/api/devices?page=0")
        self.con.request("POST", "/api/devices", json.dumps({"name": "Aardvark", "category": "other"}), {"Cookie": self.cookie, "X-Netmedic": "1"})
        r = self.con.getresponse()
        key = json.loads(r.read())["id"]
        self.assertEqual(self.get("/api/devices?page=0")["devices"][0]["name"], "Aardvark")
        self.assertIn("Aardvark", [d["name"] for d in self.get("/api/devices?brief=1")["devices"]])
        self.con.request("DELETE", "/api/devices/%d" % key, headers={"Cookie": self.cookie, "X-Netmedic": "1"})
        self.con.getresponse().read()
        self.assertNotEqual(self.get("/api/devices?page=0")["devices"][0]["name"], "Aardvark")

    def test_the_number_of_queries_does_not_grow_with_the_rows(self):
        q = measure.Queries(self.app.monitor.store)
        self.addCleanup(lambda: self.app.monitor.store.__dict__.pop("all", None))
        for path, rows, most in (("/api/incidents", "incidents", 12), ("/api/about/1", "runs", 25), ("/api/devices", "devices", 6)):
            q.count = 0
            found = self.get(path)
            self.assertLessEqual(q.count, most, path)
            if rows != "runs":
                self.assertGreater(len(found[rows]), 40)

    def test_large_answers_are_sent_compressed(self):
        for path, small in (("/api/devices", False), ("/api/notices/count", True)):
            for wish in ("gzip, deflate", ""):
                self.con.request("GET", path, headers=dict({"Cookie": self.cookie}, **({"Accept-Encoding": wish} if wish else {})))
                r = self.con.getresponse()
                data = r.read()
                self.assertEqual(r.getheader("Content-Encoding"), "gzip" if wish and not small else None, (path, wish))
                self.assertEqual(int(r.getheader("Content-Length")), len(data))
                self.assertIn("devices" if not small else "unread", json.loads(gzip.decompress(data) if r.getheader("Content-Encoding") else data))

    def test_private_details_of_thousands_of_devices(self):
        """Until 1.7.1 each new address was compared with all before it: 6 seconds for 5,000 devices."""
        r, began = privacy.Redactor(internal=True), time.perf_counter()
        out = r.tree([["10.%d.%d.%d" % (n >> 14, n >> 7 & 127, n & 127 | 1), "02:00:00:00:%02x:%02x" % (n >> 8, n & 255)] for n in range(0, 10000, 2)])
        self.assertLess(time.perf_counter() - began, 3)
        self.assertEqual((out[0], out[4999]), (["PRIVATE-IP-1", "MAC-1"], ["PRIVATE-IP-5000", "MAC-5000"]))
        self.assertEqual(r("from 10.0.0.1 to 10.0.0.3"), "from PRIVATE-IP-1 to PRIVATE-IP-2")

    def test_an_answer_is_not_held_back(self):
        """Head and body are two writes. In 1.7.0 the second one waited 40 ms for the receipt of the first, with every single request."""
        times = []
        for _ in range(20):
            began = time.perf_counter()
            self.get("/api/notices/count")
            times.append(time.perf_counter() - began)
        self.assertLess(min(times), 0.03)

    def test_no_page_reads_the_whole_history(self):
        q = measure.Queries(self.app.monitor.store)
        self.addCleanup(lambda: self.app.monitor.store.__dict__.pop("all", None))
        for path in ("/api/status", "/api/monitor?period=24h", "/api/monitor?period=30d", "/api/monitor/series?target=gateway&period=24h", "/api/monitor/series?target=gateway&period=30d", "/api/incidents", "/api/calendar", "/api/devices", "/api/devices/1", "/api/about/1", "/api/sites", "/api/warnings", "/api/system", "/api/notices"):
            self.get(path)
        self.app.monitor.early._history(settings.current(), time.time())
        read = [(where, sql) for _, _, where, sql in q.plans() if where.split()[-1] in ("slot", "sample", "span", "s")]
        self.assertGreater(len(q.seen), 30)
        self.assertEqual(read, [])

    def test_tidying_up_does_not_read_it_either(self):
        db, seen = self.app.monitor.store, []
        with mock.patch.object(db, "write", lambda *steps: seen.extend(steps)):
            db.clean_up(time.time(), 5, 5000, 24)
        for sql, values in seen:
            if sql.startswith(("DELETE FROM slot", "DELETE FROM sample", "WITH")):
                plan = [r["detail"] for r in db.db.execute("EXPLAIN QUERY PLAN " + sql, values)]
                self.assertTrue(any("(target=? AND" in p for p in plan), plan)
        self.assertEqual(sum(s.startswith("WITH") for s, _ in seen), 2)

    def test_everybody_in_the_list_is_noted_at_once(self):
        m, written = self.app.monitor, []
        write = m.store.write
        with mock.patch.object(devices, "look", lambda d, *_: (d["id"] % 2 == 0, "", None, d["address"])), mock.patch.object(m.store, "write", lambda *steps: (written.append(len(steps)), write(*steps))[1]):
            m.devices._look(settings.current(), 5000.0)
        self.assertEqual((sum(written) - 1, len(written)), (270, 3))
        self.assertEqual(m.store.one("SELECT count(*) AS n FROM device WHERE checked = 5000 AND last = 5000")["n"], 135)

    def test_many_that_do_not_answer_do_not_hold_up_the_others(self):
        m, s = self.app.monitor, dict(settings.current(), monitor_interval=60)
        self.assertEqual(m.pool.limit, 8)
        with mock.patch.object(m, "_wanted", lambda s: [("service:%d" % n, "S%d" % n, "service", "", {"address": "x"}) for n in range(600)]), m.lock:
            m.sync(s, time.time())
            self.assertEqual(m.pool.limit, 54)
            self.assertLess(max(t.due for t in m.targets.values()) - time.monotonic(), 61, "all of them within the first round")
        with m.lock:
            m.sync(s, time.time())


class Workers(unittest.TestCase):
    def test_at_most_so_many_at_once(self):
        w, lock, now, most, done = workers.Workers(4, "test"), threading.Lock(), [0], [0], threading.Semaphore(0)

        def job():
            with lock:
                now[0] += 1
                most[0] = max(most[0], now[0])
            time.sleep(0.02)
            with lock:
                now[0] -= 1
            done.release()
        for _ in range(20):
            w.submit(job)
        for _ in range(20):
            self.assertTrue(done.acquire(timeout=5))
        self.assertEqual((most[0], w.threads), (4, 4))
        time.sleep(0.02)
        self.assertEqual(w.load, 0)
        w.stop()

    def test_an_error_ends_nothing(self):
        w, done = workers.Workers(1, "test"), threading.Event()
        with mock.patch.object(journal, "trouble") as noted:
            w.submit(lambda: 1 / 0)
            w.submit(done.set)
            self.assertTrue(done.wait(5))
        noted.assert_called_once_with("test")
        w.stop()

    def test_threads_without_work_go_and_come_back(self):
        with mock.patch.object(workers, "IDLE", 0.05):
            w, done = workers.Workers(3, "test"), threading.Semaphore(0)
            w.submit(done.release)
            self.assertTrue(done.acquire(timeout=5))
            for _ in range(100):
                if not w.threads:
                    break
                time.sleep(0.02)
            self.assertEqual(w.threads, 0)
            w.submit(done.release)
            self.assertTrue(done.acquire(timeout=5))
            w.stop()

    def test_the_program_ends_at_once(self):
        """In 1.7.0, everything that waited was still done first: minutes, with many devices that do not answer."""
        code = "import time\nfrom netmedic.workers import Workers\nw = Workers(2, 'x')\nfor _ in range(60): w.submit(time.sleep, 1)\nw.stop()\nw.submit(print, 'never')\n"
        began = time.monotonic()
        out = subprocess.run([sys.executable, "-c", code], cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))), stdout=subprocess.PIPE, timeout=50)
        self.assertLess(time.monotonic() - began, 5)
        self.assertEqual((out.returncode, out.stdout), (0, b""))


if __name__ == "__main__":
    unittest.main()
