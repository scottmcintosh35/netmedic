#!/usr/bin/env python3
"""What keeps NetMedic quick with many devices and a long history. The times themselves are measured with tests/measure.py."""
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
from netmedic import devices, journal, settings, web, workers  # noqa: E402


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

    def get(self, path):
        self.con.request("GET", path, headers={"Cookie": self.cookie})
        r = self.con.getresponse()
        data = r.read()
        self.assertEqual(r.status, 200, (path, data[:200]))
        return json.loads(data)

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
