"""Optional monitoring: test the network at intervals, record it, and notice when something fails, slows down or recovers.

It is a single thread of the browser interface that starts small tests in a few worker threads. Nothing runs until an
administrator turns it on. A target counts as down after several failed tests in a row; the outage then begins at the
first of them. Time in which nobody watched counts neither as up nor as down.
"""
import errno
import fcntl
import ipaddress
import os
import queue
import socket
import threading
import time
from collections import deque

from . import devices, dns, incidents, journal, kernel, notices, probe, profiles, settings, workflows
from .alerts import Alerts
from .cmd_link import is_there
from .core import CannotTest, UserError
from .early import Early
from .sites import Sites
from .uptime import availability, share
from .parts import BASIC, ORDER, REPORTED, VIRTUAL, plain
from .store import FILE, Store, StoreError
from .workers import Workers

# key: (label, length, seconds per point of a graph; 0 = every single test)
PERIODS = {"1h": ("1 hour", 3600, 0), "24h": ("24 hours", 86400, 300), "7d": ("7 days", 7 * 86400, 1800), "30d": ("30 days", 30 * 86400, 7200), "90d": ("90 days", 90 * 86400, 21600)}
PINGS = 10
RESUME = 1800                                          # an outage goes on after a restart if NetMedic was away for less than this
# --- the tests ------------------------------------------------------------------------------------------
# ok None: this cannot tell whether the target works. skip: it must not be tested now. unable: this server cannot do the test, whatever the network is like.

OWN = (errno.EMFILE, errno.ENFILE, errno.ENOMEM, errno.EAFNOSUPPORT)          # errors of this server, which say nothing about the target


def _result(ok, words, ms=None, loss=None, jitter=None, ip=None, skip=False, unable=False):
    return {"ok": ok, "words": words, "ms": ms, "loss": loss, "jitter": jitter, "ip": ip, "skip": skip or unable, "unable": unable}


def failed_test(e):
    """The result of a test that ended with this error: a failure of the target, or of this server."""
    if isinstance(e, (kernel.Blocked, CannotTest)) or isinstance(e, OSError) and e.errno in OWN:
        return _result(None, str(e), unable=True)
    return _result(False, str(e))


def check_gateway(answered=False):
    """answered: this router has answered ping before."""
    route = next((r for r in sorted(kernel.routes(), key=lambda r: (r["family"], r["metric"])) if r["dst"] == "default"), None)
    if not route:
        return _result(None, "there is no default route")
    gw = route["gateway"]
    if not gw:
        return _result(None, "the default route needs no router")
    st = probe.ping(gw, PINGS, 0.1, 1.0)
    if st.received:
        return _result(True, "%s answers" % gw, st.avg, st.loss, st.jitter, gw)
    known = kernel.neighbour(gw)
    there = bool(known and known["mac"]) and is_there(gw, route["iface"])       # does it only ignore ping?
    if there or there is None and not answered:            # not certain: believe it only of a router that never answered ping
        return _result(True, "%s is present and ignores ping" % gw, ip=gw)
    return _result(None if not known else False, "%s does not answer%s" % (gw, " (%s)" % "; ".join(st.errors[:1]) if st.errors else ""), loss=100.0, ip=gw)


def check_internet():
    s, tried = settings.current(), []
    for ip in s["internet_targets"][:3]:
        try:
            st = probe.ping(ip, PINGS, 0.1, 1.5)
        except CannotTest:                                 # no permission for ping: a connection proves as much
            st = probe.PingStats(ip)
        if st.received:
            return _result(True, "%s answers" % ip, st.avg, st.loss, st.jitter, ip)
        r = probe.tcp_check(ip, s["internet_port"], 3.0)
        if r["state"] in ("open", "closed"):
            return _result(True, "%s answers over TCP; ping is blocked" % ip, r["ms"], ip=ip)
        tried.append(ip)
    return _result(False, "no answer from %s" % ", ".join(tried), loss=100.0)


def check_dns():
    name, servers = settings.current()["test_name"], [ip for ip, _ in dns.resolvers()]
    allowed = [ip for ip in servers if dns.permitted(ip)]
    if not allowed:
        return _result(None, "no DNS server is set up" if not servers else "the DNS policy does not allow asking %s" % ", ".join(servers), skip=bool(servers))
    failed = []
    for ip in allowed[:3]:
        _, usable, words, took = dns.ask_address(ip, name, 2.0, 1)
        if usable:
            return _result(True, "%s answers%s" % (ip, "; %s" % "; ".join(failed) if failed else ""), took, ip=ip)
        failed.append("%s: %s" % (ip, words))
    return _result(False, "; ".join(failed))


def check_service(service):
    if settings.current()["offline"] and workflows._is_outside(service):
        return _result(None, "offline mode: it is on the internet", skip=True)
    r = workflows.measure_service(service, 5)
    return _result(r["ok"], r["words"], r["ms"], r["loss"], r["jitter"], r["ip"], unable=r.get("unable", False))


CHECKS = {"gateway": check_gateway, "internet": check_internet, "dns": check_dns}


# --- arithmetic with time ---------------------------------------------------------------------------------

# --- one target ---------------------------------------------------------------------------------------------

class Target:
    def __init__(self, id, key, name, kind, icon, what=None):
        self.id, self.key, self.name, self.kind, self.icon, self.what = id, key, name, kind, icon, what       # what: the saved service or the device
        self.due, self.busy, self.misses, self.goods, self.first_miss, self.first_good = 0.0, False, 0, 0, None, None
        self.down, self.slow, self.window, self.last, self.time, self.worked = None, None, deque(), None, None, None
        self.ip, self.back = None, 0.0                     # the last known address; when it recovered (monotonic)
        self.begun, self.pinged = 0.0, None                # when its last finished test began; the address that has answered ping

    def state(self):
        if self.down:
            return "problem"
        if not self.last or self.last["skip"] or self.last["ok"] is None and not self.worked:
            return "untested"
        return "attention" if self.slow or self.misses else "healthy"


class Monitor:
    """Watches, records, and hands problems to the alerts. All of its state belongs to `lock`."""

    def __init__(self, data):
        self.data, self.lock, self.queue = data, threading.RLock(), queue.Queue()
        self.targets, self.running, self.problem, self.store, self.held = {}, False, None, None, None
        self.side = None                                   # threads for slow work, so that the tests never wait for it
        self.basic, self.pool, self.synced, self.cleaned, self.stopping, self.thread = None, None, 0.0, 0.0, False, None
        self.chores = []                                   # what else has to be looked at every few seconds: called with (settings, now); each may return the seconds until it wants to be called again
        self.ports, self.behind = lambda: [], {}           # the important ports of switches, as _wanted() lists targets, and {number of a device: key of the port to which it is connected}
        self.beat, self.tested, self.told = None, None, 0.0       # when the loop last went round, and when a test last ended
        self.on, self.alerts, self.early = False, Alerts(data), Early(self)          # on: the network of this installation is watched
        self.mind = None                                   # finds out what belongs together, see outages.py; set by the program around it
        self.trail = None                                  # writes down what has changed, see trail.py; set there as well
        self.virtual = lambda: []                          # clusters, nodes and guests that are watched, in the same way
        self.awaited = frozenset                           # gives the numbers of imported devices that a scan may still find; set by the connections
        self.devices, self.sites = devices.Devices(self), Sites(self)
        self.open_store()

    def open_store(self):
        """Without a usable file there is no monitoring; everything else works as before."""
        try:
            self.store, self.problem = Store(self.data), None
        except (UserError, OSError) as e:
            self.store, self.problem = None, str(e)
            journal.note("history", e)
        if self.store and self.store.note:
            journal.note("history", self.store.note, "warning")
        self.alerts.store = self.store
        journal.use(self.store)

    def start(self):
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        self.alerts.start()

    def stop(self):
        self.stopping = True
        self.queue.put(None)
        if self.thread:
            self.thread.join(3)
        for x in (self.basic, self.pool, self.side):
            if x:
                x.stop()
        self.alerts.stop()

    def refresh(self):
        """Settings or services were changed: apply them now."""
        self.synced = 0.0
        self.early.refresh()
        self.queue.put(None)

    def _run(self):
        while not self.stopping:
            wait = 5.0
            try:
                wait = self.tick()
                self.beat = time.time()
            except StoreError as e:
                self.failed(e)
            except Exception as e:                         # one bad answer must not end the monitoring
                self.problem = "Monitoring had an internal error: %s" % type(e).__name__
                journal.trouble("monitoring")
            try:
                got = self.queue.get(timeout=wait)
                while got:
                    self.finished(*got)
                    got = self.queue.get_nowait()
            except queue.Empty:
                pass
            except StoreError as e:
                self.failed(e)

    def swap(self, path):
        """Another history file takes the place of the present one."""
        with self.lock:
            where = os.path.join(self.data, FILE)
            if self.store:
                self.store.close()
            os.replace(path, where)
            self.targets, self.running, self.on = {}, False, False
            self.open_store()
            self.refresh()
            if not self.store:
                raise UserError(self.problem)

    def failed(self, e):
        """The history cannot be written: say so on the pages, and note it once."""
        if self.problem != str(e):
            journal.note("history", e)
        self.problem = str(e)

    # --- what to watch ----------------------------------------------------------------------------------

    def _wanted(self, s):
        out = [("site:%d" % r["id"], r["name"], "site", "site", None) for r in self.store.all("SELECT id, name FROM site")] if self.store else []
        out += self.ports() + self.virtual()
        if not s["monitor"]:
            return out
        out += [(key, name, key, icon, None) for key, name, icon in BASIC if key in s["monitor_parts"] and not (s["offline"] and key != "gateway")]
        if "services" in s["monitor_parts"]:
            out += [("service:" + i, x["name"], "service", x["icon"], x) for i, x in profiles.load(self.data).items() if i not in s["monitor_skip"]]
        if "devices" in s["monitor_parts"]:
            out += [("device:%d" % d["id"], d["name"], "device", d["category"], d) for d in devices.watched(self.store)]
        return out

    def _claim(self):
        """Only one NetMedic may write to a data folder."""
        if self.held is None:
            f = open(os.path.join(self.data, "monitor.lock"), "w")
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                f.close()
                return False
            self.held = f
        return True

    def sync(self, s, now):
        """Follow the settings, the saved services, the devices and the locations."""
        if not s["monitor"] and not self.sites.reporting["on"] and not self.ports() and not self.virtual() and not (self.store and self.store.one("SELECT 1 AS x FROM site LIMIT 1")):
            if self.running:
                for t in list(self.targets.values()):
                    self._drop(t, now, False)
                self.running = self.on = False
            return
        if not self.store:
            self.open_store()
            if not self.store:
                return
        if not self._claim():
            self.problem = "Another NetMedic already watches with this data folder. Only one of them records."
            return
        first, self.running, self.on, wanted = not self.running, True, s["monitor"], self._wanted(s)
        if first:
            self.basic, self.pool, self.side = self.basic or Workers(3, "monitoring"), self.pool or Workers(8, "monitoring"), self.side or Workers(3, "background")
            self.problem = None
        self.pool.limit = min(128, max(8, 4 + 5 * len(wanted) // s["monitor_interval"]))          # a device that does not answer keeps a thread busy for up to 5 seconds
        for key in set(self.targets) - {w[0] for w in wanted}:
            self._drop(self.targets[key], now, s["monitor"] or key.startswith(("site:", "port:") + tuple(k + ":" for k in VIRTUAL)))
        opened = {(i["target"], i["kind"]): i for i in self.store.all("SELECT * FROM incident WHERE end IS NULL")} if first else {}
        for n, (key, name, kind, icon, what) in enumerate(wanted):
            t = self.targets.get(key)
            if not t:
                t = self.targets[key] = Target(self.store.target(key, name, kind, icon, now), key, name, kind, icon)
                t.due = time.monotonic() + n * min(0.3, s["monitor_interval"] / float(len(wanted)))
                for trouble in ("down", "slow"):
                    i = opened.pop((t.id, trouble), None)
                    if i and now - i["seen"] <= RESUME and i["seen"] <= now:
                        setattr(t, trouble, i)
                    elif i:
                        self._end(i, i["seen"], True)
            elif (t.name, t.icon) != (name, icon):
                self.store.target(key, name, kind, icon, now)
            if t.what and t.what["address"] != what["address"]:
                t.ip = None
            t.name, t.icon, t.what = name, icon, what
        for i in opened.values():                          # its target is no longer watched
            self._end(i, i["seen"], True)

    def _drop(self, t, now, gone):
        for i in (t.down, t.slow):
            if i:
                self._end(i, i["seen"], True)
        if gone:
            self.store.remove(t.id, now)
        self.targets.pop(t.key, None)

    # --- one round ---------------------------------------------------------------------------------------

    def tick(self):
        """Start what is due. Returns the seconds to sleep."""
        s, now, mono = settings.current(), time.time(), time.monotonic()
        waits = [w for w in [chore(s, now) for chore in self.chores] if w]
        with self.lock:
            if not self.synced or mono - self.synced > 10:
                self.synced = mono
                self.sync(s, now)
            if not self.running:
                return min(waits + [30.0 if not s["monitor"] else 10.0])
            for t in self.targets.values():
                if not t.busy and t.due <= mono and t.kind not in REPORTED:
                    t.busy, t.due = True, mono + s["monitor_interval"]
                    (self.basic if t.kind in CHECKS else self.pool).submit(self._test, t)
            if self.mind:
                self.mind.tick(s, now)
            self.alerts.tick(self, s, now)
            if mono - self.told > 60 or not self.told:
                self.told = mono
                notices.digest(self, self.alerts, s, now)
            if self.on:
                self.early.tick(s, now)
                self.devices.tick(s, now)
            self.sites.tick(s, now)
            if mono - self.cleaned > 3600 or not self.cleaned:
                self.cleaned = mono
                from . import daybook, summaries
                daybook.make_due(self.store, now)          # before anything old is deleted
                self.store.clean_up(now, s["monitor_days"], s["monitor_max_mb"], s["report_months"])
                summaries.make_due(self.store, self.alerts, now)
            return min([1.0 if self.alerts.waiting else 5.0] + [max(0.05, t.due - mono) for t in self.targets.values() if not t.busy and t.kind not in REPORTED])

    def _test(self, t):
        began = time.time()
        try:
            r = check_service(t.what) if t.kind == "service" else devices.check(t.what) if t.kind == "device" else check_gateway(t.pinged is not None) if t.kind == "gateway" else CHECKS[t.kind]()
        except (OSError, UserError, dns.DnsError, ValueError) as e:
            r = failed_test(e)
        except Exception as e:
            journal.trouble("test of %s" % t.kind)
            r = _result(None, "internal error: %s" % type(e).__name__, skip=True)
        self.queue.put((t, r, time.time(), began))

    def finished(self, t, r, now, began=None):
        """Record one result and decide what it means."""
        with self.lock:
            t.busy, t.begun, self.tested = False, began or now, now
            if self.targets.get(t.key) is not t:           # dropped while the test was running
                return
            s, mono = settings.current(), time.monotonic()
            if t.kind == "gateway" and r["ip"] and (r["ms"] is not None or r["ip"] != t.ip):
                t.pinged = r["ip"] if r["ms"] is not None else None        # another router may be one that ignores ping
            if self.trail and t.kind in ("gateway", "service") and r["ip"] and r["ip"] != t.ip:
                self.trail.safely(self.trail.tested, t, r, now)
            t.last, t.time, t.ip = r, now, r["ip"] or t.ip
            if t.kind == "device":
                self.devices.noticed(t, r, now, s)
                if r.get("rest"):                              # it may be off now: that is no outage, and one that was there ends openly
                    if t.down:
                        self._end(t.down, now, True)
                    t.down, t.misses, t.goods = None, 0, 0
            if r["ok"] is None and not r["skip"] and t.worked is None:
                t.worked = bool(self.store.one("SELECT 1 AS x FROM slot WHERE target = ? AND tests > failed LIMIT 1", t.id))
            if r["skip"] or r["ok"] is None and not t.worked:
                return                                     # nothing is known, so nothing is recorded
            ok, planned = bool(r["ok"]), bool(self.alerts.maintenance(t.key, now))
            self.store.add(t.id, now, ok, r["ms"], r["loss"], r["jitter"], planned, 2 * s["monitor_interval"] + 90)
            if self.problem and not self.problem.startswith("Another"):
                self.problem = None                        # it could be written again
            if ok:
                t.worked, t.misses, t.goods = True, 0, t.goods + 1
                if t.goods == 1:
                    t.first_good = now
                if t.down and t.goods >= s["monitor_recover_after"]:
                    self._end(t.down, t.first_good, False)
                    t.down, t.back = None, mono
                    t.window.clear()                       # it came back in the middle of a test, whose lost packets belong to the outage
            else:
                t.goods, t.misses = 0, t.misses + 1
                if t.misses == 1:
                    t.first_miss, t.why = now, r["words"]
                    for u in self.upstream(t):             # is something on the way there the cause? Do not wait for its turn
                        u.due = min(u.due, mono)
                if t.down:
                    t.down["seen"] = now
                    self.store.write(("UPDATE incident SET seen = ? WHERE id = ?", (now, t.down["id"])))
                elif t.misses >= s["monitor_fail_after"]:
                    if t.slow:
                        self._end(t.slow, t.first_miss, False)
                        t.slow = None
                    t.down = self._begin(t, "down", t.first_miss, now, t.why, planned)
            self._judge_speed(t, r, ok, s, now, planned)
            if t.misses and not t.down or t.down and t.goods:
                t.due = min(t.due, mono + 15)              # not decided yet: look again soon
            elif t.down:
                t.due = min(t.due, mono + 60)

    def heard(self, t, ok, now, since, words, gap=900, poor="", planned=False):
        """Another location, or a port of a switch: a report arrived, or none has for too long. It is judged by its reports instead of tests. poor: it works, but not well."""
        planned = planned or bool(self.alerts.maintenance(t.key, now))
        t.last, t.time, t.worked, t.begun = _result(ok, words), now, True, now
        self.store.add(t.id, now, ok, planned=planned, gap=gap)
        if ok and t.down:
            self._end(t.down, now, False)
            t.down = None
        elif not ok and not t.down:
            t.down = self._begin(t, "down", since, now, words, planned)
        elif not ok:
            t.down["seen"] = now
            self.store.write(("UPDATE incident SET seen = ? WHERE id = ?", (now, t.down["id"])))
        if t.slow and (not ok or not poor):
            self._end(t.slow, now, False)
            t.slow = None
        elif t.slow:
            t.slow["seen"] = now
            self.store.write(("UPDATE incident SET seen = ? WHERE id = ?", (now, t.slow["id"])))
        elif ok and poor:
            t.slow = self._begin(t, "slow", now, now, poor, planned)

    def _judge_speed(self, t, r, ok, s, now, planned):
        """Is it slow or lossy, on average over the last tests? One lost packet alone says nothing. A phone may doze: devices are not judged."""
        if t.kind == "device":
            return
        t.window.append((now, r))
        while len(t.window) > s["monitor_slow_after"]:
            t.window.popleft()
        if t.down or not ok or len(t.window) < s["monitor_slow_after"]:
            return
        mean = lambda k: (lambda v: sum(v) / len(v) if v else None)([x[k] for _, x in t.window if x["ok"] and x[k] is not None])
        delay, loss, jitter = mean("ms"), mean("loss"), mean("jitter")
        limit = {"gateway": s["gateway_warn_ms"], "internet": s["latency_warn_ms"], "dns": s["dns_warn_ms"]}.get(t.kind)
        why = []
        if limit and delay is not None and delay > limit:
            why.append("%.0f ms on average, more than %d ms" % (delay, limit))
        if loss is not None and loss >= s["loss_bad_percent"] and sum(1 for _, x in t.window if x["ok"] and x["loss"]) > 1:      # lost in one test only: a moment, or the beginning of an outage
            why.append("%.0f%% of the test packets were lost" % loss)
        if t.kind in ("gateway", "internet") and jitter is not None and jitter > s["jitter_warn_ms"]:
            why.append("jitter of %.0f ms, more than %d ms" % (jitter, s["jitter_warn_ms"]))
        if why and not t.slow:
            t.slow = self._begin(t, "slow", t.window[0][0], now, "; ".join(why), planned)
        elif why:
            t.slow["seen"] = now
            self.store.write(("UPDATE incident SET seen = ? WHERE id = ?", (now, t.slow["id"])))
        elif t.slow:
            self._end(t.slow, now, False)
            t.slow = None

    def _begin(self, t, kind, start, now, detail, planned):
        i = {"target": t.id, "kind": kind, "start": start, "end": None, "seen": now, "detail": (detail or "")[:300], "cause": None, "planned": int(planned), "cut": 0, "alerted": None, "reminded": None, "recovered": None, "cid": None, "noticed": None, "cleared": None}
        i["id"] = self.store.write(("INSERT INTO incident (target, kind, start, seen, detail, planned) VALUES (?, ?, ?, ?, ?, ?)", (t.id, kind, start, now, i["detail"], int(planned))))
        if kind == "down":
            incidents.begin(self.store, i, t, self.mind.again(t, now) if self.mind else incidents.AGAIN)
        return i

    def _end(self, i, when, cut):
        i["end"], i["cut"] = max(when, i["start"]), int(cut)
        self.store.write(("UPDATE incident SET end = ?, cut = ? WHERE id = ?", (i["end"], int(cut), i["id"])))
        incidents.settle(self.store, i["cid"])

    # --- what depends on what -------------------------------------------------------------------------------

    def upstream(self, t):
        """The watched parts that traffic to this target has to pass, nearest first."""
        if t.kind == "gateway":
            return []
        keys = {"internet": ["gateway"], "dns": ["gateway", "internet"], "site": ["gateway", "internet"], "port": ["device:" + t.key.split(":")[1]] if t.kind == "port" else None}.get(t.kind, [] if t.kind in VIRTUAL else None)
        if keys is None:
            try:
                ip = ipaddress.ip_address((t.ip or "").split("%")[0])
                keys = ["gateway", "internet"] if ip.is_global else ["gateway"] if kernel.route_get(str(ip))["gateway"] else []
            except (ValueError, OSError):
                keys = ["gateway", "internet"]
            host = workflows.split_target(t.what["address"])[0] if t.what and t.what["address"] else t.ip or ""
            try:
                ipaddress.ip_address(host)
            except ValueError:
                keys.append("dns")
            if t.kind == "device" and self.behind.get(int(t.key[7:])):
                keys.insert(0, self.behind[int(t.key[7:])])
        if self.mind:
            keys = self.mind.above(t, keys, settings.current())
        return [self.targets[k] for k in keys if k in self.targets]

    def cause(self, t, s, since=0.0):
        """(the part whose failure explains this one or None, is it too early to tell?). A test of that part from before the problem says nothing."""
        slack, mono = 2 * s["monitor_interval"] + 30, time.monotonic()
        ways = self.upstream(t)
        for u in ways:
            if u.down:
                return u, False
        last = self.mind.together(t) if self.mind and s["outage_detect"] else None
        if last:
            return last, False
        ways = [u for u in ways if u.kind != "port" or time.time() - since < 240]          # a switch that cannot be read any more must not hold back anything
        return None, any(u.misses or u.begun < since or mono - u.back < slack and u.back for u in ways)

    def blame(self, t, i, s):
        """Like cause(), for the open problem i of t. What is found is written down, and both become one incident."""
        by_hand = self.mind.hand(i) if self.mind else None
        u, early = (None, False) if by_hand else self.cause(t, s, i["start"])
        if not u and self.mind:
            first = self.mind.leader(t, i)                 # it stands for all that belong to one incident
            if first or by_hand:
                return first, False
        if u and u.down["start"] > i["start"] + 900:       # it failed long after this: something else must be wrong here
            return None, False
        if u and i["cause"] != u.key:
            i["cause"] = u.key
            self.store.write(("UPDATE incident SET cause = ? WHERE id = ?", (u.key, i["id"])))
        if u and i["kind"] == "down":
            incidents.join(self.store, i, u.down)
        return u, early

    # --- what the pages show -----------------------------------------------------------------------------------

    def names(self):
        """{number: name} of the locations. 0 is this installation; it needs no name while it is the only one."""
        others = {r["id"]: r["name"] for r in self.store.all("SELECT id, name FROM site ORDER BY name COLLATE NOCASE")} if self.store else {}
        out = {0: settings.current()["site_name"] or ("This location" if others else None)}
        out.update(others)
        return out

    def overall(self):
        """(status, headline, text) of everything that is watched, for a person without technical knowledge."""
        if not self.on:
            return "untested", "Monitoring is turned off", "NetMedic tests only when somebody starts a test."
        order = sorted((t for t in self.targets.values() if t.kind != "site"), key=lambda t: (ORDER[t.kind], t.name.lower()))
        down, slow = [t for t in order if t.down], [t for t in order if t.slow]
        if down:
            head, meaning = plain("down", down[0].kind, down[0].name)
            more = [t.name for t in down[1:]]
            return "problem", head, meaning + (" Also affected: %s." % ", ".join(more) if more else "")
        if slow:
            return ("attention",) + plain("slow", slow[0].kind, slow[0].name)
        unable = [t for t in order if t.last and t.last.get("unable")]
        if unable and not any(t.state() != "untested" for t in order):
            return "untested", "Nothing can be tested from this server", "%s This says nothing about the network." % sentence(unable[0].last["words"])
        if not any(t.state() != "untested" for t in order):
            return "untested", "The first results will be here in a moment" if order else "Nothing is being watched", "" if order else "Choose in the settings what should be watched."
        if any(t.misses for t in order):
            return "attention", "Something did not answer just now", "NetMedic is testing it again to make sure."
        if unable:
            return "healthy", "Everything that can be tested works", "This server cannot test: %s. %s" % (", ".join(t.name for t in unable), sentence(unable[0].last["words"]))
        return "healthy", "Everything works", "Every part that is watched answers."

    def view(self, period, technical, now=None):
        """The monitoring page for one period."""
        now, s = now or time.time(), settings.current()
        label, length, _ = PERIODS[period]
        start = now - length
        with self.lock:
            status, head, text = self.overall()
            out = {"now": now, "on": s["monitor"], "running": self.on, "problem": self.problem, "note": self.store.note if self.store else None, "interval": s["monitor_interval"], "host": socket.gethostname(),
                   "period": {"key": period, "label": label, "start": start, "end": now}, "periods": [{"key": k, "label": v[0]} for k, v in PERIODS.items()], "status": status, "headline": head, "text": text,
                   "targets": [], "incidents": [], "since": None, "days": s["monitor_days"], "size": None, "maintenance": self.alerts.windows_now(now)}
            if not self.store:
                return out
            live = {t.id: t for t in self.targets.values()}
            why = {t.id: (t.down or t.slow or {}).get("detail") or (t.last["words"] if t.last else "") for t in live.values()}
            state = {t.id: (t.state(), t.time, (t.down or t.slow or {}).get("start"), t.last) for t in live.values()}
        out.update(since=self.store.oldest(), size=self.store.size())
        spans, found, means, by = self.store.spans(start, now), self.store.incidents(start, now), self.store.averages(start, now), {}
        for i in found:
            by.setdefault(i["target"], []).append(i)
        for t in self.store.all("SELECT * FROM target WHERE kind != 'site' ORDER BY id"):
            if t["id"] not in live and t["id"] not in spans:
                continue                                   # no longer watched, and nothing in this period
            mine = by.get(t["id"], [])
            watched, planned = spans.get(t["id"], ([], []))
            downs = [(max(start, i["start"]), i["end"] or now) for i in mine if i["kind"] == "down"]
            percent, seen, lost = availability(watched, downs)
            mean, (st, tested, since, last) = means.get(t["id"], {}), state.get(t["id"], ("untested", None, None, None))
            real = [i for i in mine if i["kind"] == "down" and not i["planned"]]
            row = {"key": t["key"], "name": t["name"], "kind": t["kind"], "icon": t["icon"], "watched_now": t["id"] in live, "status": st, "tested": tested, "since": since, "uptime": percent, "watched_seconds": round(seen), "share": share(seen + sum(b - a for a, b in planned), length),
                   "down_seconds": round(lost), "outages": len(real), "longest": round(max([(i["end"] or now) - i["start"] for i in real] or [0])), "ms": mean.get("ms"), "loss": mean.get("loss"), "jitter": mean.get("jitter"),
                   "watched": [[round(a), round(b)] for a, b in merge(watched, length / 400.0)], "planned": [[round(a), round(b)] for a, b in merge(planned, length / 400.0)],
                   "events": [{"kind": i["kind"], "start": i["start"], "end": i["end"], "planned": bool(i["planned"])} for i in reversed(mine)][-400:]}
            if technical:
                row["detail"] = why.get(t["id"]) or None
            out["targets"].append(row)
        out["targets"].sort(key=lambda r: (not r["watched_now"], ORDER[r["kind"]], r["name"].lower()))
        names = {t["key"]: t["name"] for t in out["targets"]}
        for i in found[:200]:
            head, meaning = plain(i["kind"], i["part"], i["name"])
            out["incidents"].append(dict({"id": i["id"], "cid": i["cid"], "key": i["key"], "name": i["name"], "kind": i["kind"], "headline": head, "meaning": meaning, "start": i["start"], "end": i["end"], "planned": bool(i["planned"]),
                                          "cut": bool(i["cut"]), "cause": names.get(i["cause"]), "told": bool(i["alerted"])}, **({"detail": i["detail"]} if technical else {})))
        out["more"] = max(0, len(found) - 200)
        return out

    def series(self, key, period, now=None):
        """The values for the graphs of one target."""
        now, s = now or time.time(), settings.current()
        t = self.store and self.store.one("SELECT * FROM target WHERE key = ?", key)
        if not t:
            raise UserError("that is not being watched")
        _, length, step = PERIODS[period]
        limit = {"gateway": s["gateway_warn_ms"], "internet": s["latency_warn_ms"], "dns": s["dns_warn_ms"]}.get(t["kind"])
        return {"key": key, "name": t["name"], "kind": t["kind"], "start": now - length, "end": now, "step": step, "gap": max(2.5 * step, 2 * s["monitor_interval"] + 90), "limits": {"ms": limit, "loss": s["loss_bad_percent"], "jitter": s["jitter_warn_ms"]},
                "points": [{k: round(v, 3) if isinstance(v, float) else v for k, v in p.items()} for p in self.store.series(t["id"], now - length, now, step)],
                "downs": [[i["start"], i["end"] or now] for i in self.store.incidents(now - length, now, t["id"]) if i["kind"] == "down"]}

    def cards(self, now):
        """What monitoring knows for the cards of the home page: {card: (status, words, time)}."""
        with self.lock:
            if not self.on:
                return {}
            s, out = settings.current(), {}
            by = {t.key: t for t in self.targets.values() if t.time and now - t.time < 3 * s["monitor_interval"] + 60 and t.state() != "untested"}
            for key, good in (("gateway", "The router answers"), ("internet", "The internet can be reached"), ("dns", "Names are found")):
                t = by.get(key)
                if t:
                    st = t.state()
                    out[key] = (st, good if st == "healthy" else plain("down" if t.down else "slow", t.kind, t.name)[0] if t.down or t.slow else "The last test got no answer; it is tested again", t.time)
            if "gateway" in out and out["gateway"][0] != "problem":
                out["network"] = ("healthy", "The local network works", out["gateway"][2])
            t = by.get("internet") or (by.get("gateway") if s["offline"] else None)
            if t and t.last["ok"] and t.last["ms"] is not None:
                limit = s["latency_warn_ms"] if t.key == "internet" else s["gateway_warn_ms"]
                out["latency"] = ("healthy" if t.last["ms"] <= limit else "attention", ("%.1f" if t.last["ms"] < 10 else "%.0f") % t.last["ms"] + " ms to the %s" % ("internet" if t.key == "internet" else "router"), t.time)
            lost = [x["loss"] for t in by.values() if t.key in ("gateway", "internet") for _, x in t.window if x["loss"] is not None]
            if lost and any(k in by for k in ("gateway", "internet")):
                worst = max((lambda v: sum(v) / len(v) if v else 0)([x["loss"] for _, x in t.window if x["loss"] is not None]) for t in by.values() if t.key in ("gateway", "internet"))
                out["loss"] = ("healthy" if not worst else "attention" if worst < s["loss_bad_percent"] else "problem", "%.1f%% lost" % worst if worst else "Nothing lost", max(t.time for t in by.values()))
            basic = [t for t in by.values() if t.key in ("gateway", "internet")]
        if basic and self.store:
            ids, spans = {t.id for t in basic}, self.store.spans(now - 3600, now)
            seen = max([sum(b - a for a, b in spans.get(i, ([], []))[0]) for i in ids] or [0])
            if seen >= 300:
                found = [i["target"] for i in self.store.incidents(now - 3600, now) if i["kind"] == "down"]
                gaps = max(found.count(i) for i in ids)
                out["stability"] = ("problem" if gaps else "healthy", "%s in %d min" % ("%d interruption%s" % (gaps, "" if gaps == 1 else "s") if gaps else "No interruption", round(seen / 60.0)), max(t.time for t in basic))
        return out

    def forget(self):
        """Delete everything that was recorded. Baselines are files of their own and stay."""
        with self.lock:
            if self.store:
                self.store.clear()
                self.targets, self.running, self.on = {}, False, False
                self.refresh()


def sentence(words):
    return words[:1].upper() + words[1:] + ("" if words.endswith(".") else ".")


def merge(spans, hole):
    """Join spans whose hole is too small to be seen in the picture."""
    out = []
    for a, b in spans:
        if out and a - out[-1][1] <= hole:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out
