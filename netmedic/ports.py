"""Switch ports and the health of devices, read with SNMP at intervals: traffic, errors, links that come and go, and warnings.

An administrator saves how to sign in (a profile) and chooses for each device whether it is read. A port that is marked as
important, or that was recognized as an uplink, is a part of the monitoring: when it loses its link, that is an outage like any
other. Everything else becomes a warning. Ports that nobody uses are left alone.
"""
import json
import os
import re
import secrets
import threading
import time
from collections import deque

from . import journal, kernel, mibs, notices, probe, snmp
from .connections import Service, without
from .core import UserError
from .settings import host_name, write_json
from .snmp import SnmpError

INTERVALS = [(30, "30 seconds"), (60, "1 minute"), (300, "5 minutes"), (900, "15 minutes")]
OWN_INTERVALS = [(0, "As in the settings")] + INTERVALS + [(-1, "Only when somebody opens the page")]
LAYOUTS = [("auto", "Automatic"), ("one", "One row"), ("two", "Two rows: 1 above 2"), ("halves", "Two rows: the first half above the second")]
ROLES = [("", "Recognize it by itself"), ("uplink", "Uplink to another switch or router"), ("access", "Ordinary port")]
IMPORTANT = [(0, "Only if it is an uplink"), (1, "Yes"), (2, "No")]
FIELDS = [
    ("read", "on", "flag", False, "Read devices with SNMP", "Only the devices for which it is turned on in the list of devices. NetMedic only reads; it cannot change a device.", None),
    ("read", "every", "choice", 60, "Read each device every", "A shorter time shows short peaks and needs more of the processor of a switch.", INTERVALS),
    ("read", "timeout", "number", 2, "Wait for an answer (seconds)", "", (1, 15)),
    ("read", "tries", "number", 3, "Ask so many times", "SNMP messages can get lost.", (1, 6)),
    ("read", "keep", "number", 30, "Keep the traffic of ports for (days)", "About 5 MB for a switch with 48 ports in use in 30 days.", (2, 400)),
    ("warn", "uplinks", "flag", True, "Watch recognized uplinks by themselves", "An uplink is a port behind which another switch or router introduces itself. If it loses its link, that is an outage.", None),
    ("warn", "high", "number", 85, "Warn when a watched port is used more than (%)", "On average over 5 minutes. Each port can have a value of its own.", (10, 100)),
    ("warn", "errors", "number", 100, "Warn from so many transmission errors in 15 minutes", "", (1, 1000000)),
    ("warn", "discards", "number", 5000, "Warn from so many discarded packets in 15 minutes", "For uplinks and watched ports. A few are normal when many devices send at once.", (1, 10000000)),
    ("warn", "flaps", "number", 6, "Unstable: the link changed so many times in an hour", "", (3, 100)),
    ("warn", "cpu", "number", 90, "Warn when the processor of a device is busier than (%)", "On average over 5 readings.", (10, 100)),
    ("warn", "memory", "number", 95, "Warn when the memory is fuller than (%)", "", (10, 100)),
    ("warn", "hot", "number", 80, "Warn when a device is hotter than (°C)", "Only for sensors without a limit of their own.", (20, 150)),
    ("warn", "supply", "number", 10, "Warn when the toner or ink of a printer is below (%)", "0: only when it is empty. Paper is shown, but never reported.", (0, 50)),
    ("warn", "send", "flag", True, "Send these warnings by email or webhook as well", "If one of them is set up. Outages of important ports follow the settings for alerts.", None),
]
PERIODS = {"1h": ("1 hour", 3600, 0), "24h": ("24 hours", 86400, 900), "7d": ("7 days", 7 * 86400, 1800), "30d": ("30 days", 30 * 86400, 7200), "90d": ("90 days", 90 * 86400, 21600)}
FULL, SLOT, LEAST = 600, 900, 5                        # seconds: between two readings of what seldom changes; of one stored point; and a switch counts anew only every few seconds, so a shorter time says nothing
PROFILE = {"name": "", "version": "3", "community": "", "user": "", "auth": "sha256", "auth_password": "", "priv": "aes", "priv_password": "", "context": ""}
SECRET = ("community", "auth_password", "priv_password")
SETUP = {"on": True, "profile": "", "address": "", "port": 161, "every": 0, "vendor": "", "layout": "auto", "tell": True}
MAX_PROFILES = 50
DOWN = {2: "", 3: "in a test", 4: "", 5: "waiting", 6: "nothing is plugged in", 7: "what it needs is down"}


# --- arithmetic --------------------------------------------------------------------------------------------------------------------

def restarted(before, now, seconds):
    """Did a device start again between two readings of its clock (hundredths of a second, 32 bits)?"""
    if before is None or now is None or now >= before:
        return False
    return before + (seconds + 60) * 100 < mibs.WRAP       # else the clock only began anew after 497 days


def moved(before, now, seconds, wide, speed):
    """Bytes between two values of a counter, or None if nobody can say: it was set back, or it may have gone round more than once."""
    if before is None or now is None or seconds <= 0:
        return None
    most = speed / 8.0 * seconds * 1.2 if speed else None
    n = now - before
    if wide:
        return n if n >= 0 and (most is None or n <= max(most, 10 ** 7)) else None
    if most is None or most >= mibs.WRAP:
        return n if n >= 0 and most is None and seconds < 120 else None
    if n < 0:
        n += mibs.WRAP
    return n if n <= max(most, 10 ** 7) else None


def grown(before, now):
    """How much a counter of errors grew. One that is smaller than before was set back."""
    return None if before is None or now is None or now < before else now - before


def rate_text(bits):
    for unit in ("bit/s", "kbit/s", "Mbit/s", "Gbit/s"):
        if bits < 1000 or unit == "Gbit/s":
            return ("%.1f %s" if bits < 10 and unit != "bit/s" else "%.0f %s") % (bits, unit)
        bits /= 1000.0


def faceplate(rows, layout="auto"):
    """How the ports are drawn: [{"name", "rows": [[id or None, ...], ...]}], one block for each unit and module. rows: [{"id", "name", "index"}]."""
    blocks, order = {}, []
    for r in rows:
        at = mibs.spot(r["name"])
        key = at[:3] if at else ("", 0, 9999)
        if key not in blocks:
            blocks[key] = []
            order.append((min([x["index"] for x in rows if (mibs.spot(x["name"]) or ("", 0, 9999, 0))[:3] == key]), key))
        blocks[key].append((at[3] if at else r["index"], r))
    units = {k[1] for k in blocks}
    out = []
    for _, key in sorted(order, key=lambda o: (o[1][1], o[0])):
        ports = [r["id"] for _, r in sorted(blocks[key], key=lambda x: (x[0], x[1]["index"]))]
        first = min(n for n, _ in blocks[key])
        two = layout in ("two", "halves") or layout == "auto" and len(ports) > 8
        if not two:
            lines = [ports]
        elif layout == "halves":
            half = (len(ports) + 1) // 2
            lines = [ports[:half], ports[half:]]
        else:                                              # as on most switches: 1 above 2; those that count from 0 have 0 above 1
            lines = [ports[::2], ports[1::2]]
        name = " ".join(x for x in ("Unit %d" % key[1] if len(units) > 1 else "", "module %d" % key[2] if key[2] and key[2] != 9999 and len({k[2] for k in blocks if k[1] == key[1]}) > 1 else "") if x)
        out.append({"name": name[:1].upper() + name[1:], "first": first, "rows": lines})
    return out


# --- access --------------------------------------------------------------------------------------------------------------------------------

def clean_profile(data, old=None):
    """A way to sign in, as it is stored. Empty passwords keep the old ones, as long as the user name is the same."""
    if not isinstance(data, dict) or set(data) - set(PROFILE):
        raise UserError("bad request")
    base, out = old or PROFILE, {}
    for k in PROFILE:
        v = data.get(k, "" if k in SECRET else base[k])        # a secret that is not sent is filled in below, if it still belongs to the same user
        if v is None and k in SECRET:
            v = ""
        if not isinstance(v, str) or len(v) > 128 or re.search(r"[\x00-\x1f\x7f]", v):
            raise UserError("%s must be one line of text" % k.replace("_", " "))
        out[k] = v if k in SECRET else v.strip()
    same = old and (old["version"] == "3") == (out["version"] == "3") and (out["version"] != "3" or old["user"] == out["user"])
    for k in SECRET:
        if not out[k] and same and data.get(k, "") is not None:
            out[k] = old[k]
    if not 0 < len(out["name"]) <= 60:
        raise UserError("give the access a name of at most 60 characters")
    if out["version"] not in snmp.VERSIONS:
        raise UserError("bad choice for the version")
    if out["version"] != "3":
        if not out["community"]:
            raise UserError("enter the community")
        return dict(PROFILE, name=out["name"], version=out["version"], community=out["community"], auth="", priv="")
    out["community"] = ""
    if not out["user"] or len(out["user"].encode()) > 32:
        raise UserError("enter the user name, at most 32 characters")
    if out["auth"] not in [""] + list(snmp.AUTH) or out["priv"] not in [""] + list(snmp.PRIV):
        raise UserError("bad choice for signing in or encryption")
    if not out["auth"]:
        out.update(auth_password="", priv="", priv_password="")
    if not out["priv"]:
        out["priv_password"] = ""
    if out["priv"] == "aes256" and snmp.AUTH[out["auth"]][2] < 24:
        raise UserError("AES-256 needs SHA-256 or longer for signing in; with a shorter hash, manufacturers do it in different ways")
    for k, on, words in (("auth_password", out["auth"], "signing in"), ("priv_password", out["priv"], "encryption")):
        if on and len(out[k]) < 8:
            raise UserError("the password for %s must have at least 8 characters" % words)
    if out["priv"] and not snmp.Cipher:
        raise UserError(snmp.NEEDS_LIBRARY)
    return out


def shown(key, p):
    """A profile as the browser may see it."""
    safe = not p["priv"] if p["version"] == "3" else True
    return dict({k: v for k, v in p.items() if k not in SECRET}, id=key, community_set=bool(p["community"]), auth_password_set=bool(p["auth_password"]), priv_password_set=bool(p["priv_password"]),
                hint="" if not safe else "Without encryption, everybody on the way can read along." if p["version"] == "3" else "Versions 1 and 2c send the community unprotected. Use version 3 where the device knows it.")


def clean_setup(data, old, profiles):
    """How one device is read."""
    if not isinstance(data, dict) or set(data) - set(SETUP):
        raise UserError("bad request")
    out = dict(old or SETUP, **data)
    for k in ("on", "tell"):
        if not isinstance(out[k], bool):
            raise UserError("bad request")
    if out["profile"] not in profiles:
        raise UserError("choose how to sign in")
    if not isinstance(out["address"], str) or not out["address"].strip():
        raise UserError("enter the address of the device")
    out["address"] = host_name(out["address"])
    if isinstance(out["port"], bool) or not isinstance(out["port"], int) or not 0 < out["port"] < 65536:
        raise UserError("the port must be a number from 1 to 65535")
    for k, choices in (("every", OWN_INTERVALS), ("vendor", mibs.VENDORS), ("layout", LAYOUTS)):
        if isinstance(out[k], bool) or out[k] not in [c[0] for c in choices]:
            raise UserError("bad choice")
    return out


# --- the work in the background ------------------------------------------------------------------------------------------------------------------

class Live:
    """What is known about one device between two readings. It is lost at a restart, and the first reading after it only begins to count."""

    def __init__(self):
        self.lock, self.due, self.time, self.ticks, self.full, self.wall = threading.Lock(), 0.0, None, None, 0.0, 0.0
        self.last, self.misses, self.recent, self.loads = {}, {}, {}, {"cpu": deque(maxlen=5), "memory": deque(maxlen=5)}
        self.names, self.bridge, self.vendor, self.busy = {}, {}, None, False


class Ports(Service):
    name, title, fields, where = "snmp", "SNMP", FIELDS, ()
    groups = [("read", "Reading devices", "NetMedic asks switches, routers, UPSs and servers about their ports and their health. It only reads."), ("warn", "Warnings", "They appear as early warnings and in the notification center.")]

    def __init__(self, links):
        self.profiles, self.live, self.agents, self.targets, self.told = {}, {}, None, [], None          # told: whoever keeps the health over time
        super().__init__(links)
        self.monitor, self.again, self.blind = links.monitor, False, None        # again: gather() has to be repeated; blind: why the own network cards are not known
        self.monitor.ports = lambda: self.targets if self.on else []

    # --- settings

    def load(self):
        super().load()
        self.profiles, self.agents = {}, None
        try:
            with open(self.path, encoding="utf-8") as f:
                for key, p in json.load(f).get("profiles", {}).items():
                    self.profiles[str(key)] = clean_profile(p) if snmp.Cipher or not p.get("priv") else dict(PROFILE, **p)
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError, TypeError, UserError):
            self.damaged = True

    def _write(self, s, profiles):
        write_json(self.path, dict({k: v for k, v in s.items() if v != {f[1]: f[3] for f in self.fields}[k]}, profiles=profiles))
        self.set, self.profiles, self.damaged = s, profiles, False

    def save(self, data):
        with self.lock:
            self._write(self.cleaned(data), self.profiles)
        self.follow()

    def for_backup(self, private):
        out = super().for_backup(private)
        out["profiles"] = {k: dict(p) if private else dict({x: v for x, v in p.items() if x not in SECRET}, left_out=[x for x in SECRET if p[x]]) for k, p in self.profiles.items()}
        return out

    def _profiles(self, stored):
        """({id: profile}, [names of those that cannot be used without their password]) of a backup."""
        out, missing = {}, []
        for key, p in stored.items():
            if not re.match(r"^[0-9a-f]{8}$", key):
                raise UserError("bad request")
            left, p, now = p.get("left_out", []), {k: v for k, v in p.items() if k != "left_out"}, self.profiles.get(key)
            if left and now and all(now[k] == p.get(k) for k in PROFILE if k not in SECRET + ("name",)):
                p.update({k: now[k] for k in left if k in SECRET})
                left = []
            if left:
                missing.append(str(p.get("name"))[:60])
            else:
                out[key] = clean_profile(p) if snmp.Cipher or not p.get("priv") else dict(PROFILE, **{k: str(v)[:128] for k, v in p.items() if k in PROFILE})
        return out, missing

    def fitting(self, stored):
        s, missing = super().fitting({k: v for k, v in stored.items() if k != "profiles"})
        return s, missing + self._profiles(stored.get("profiles", {}))[1]

    def differs(self, stored):
        return super().fitting({k: v for k, v in stored.items() if k != "profiles"})[0] != self.set or self._profiles(stored.get("profiles", {}))[0] != self.profiles

    def restore(self, stored):
        if stored is None:
            if os.path.exists(self.path):
                os.unlink(self.path)
            return self.load()
        self._write(super().fitting({k: v for k, v in stored.items() if k != "profiles"})[0], self._profiles(stored.get("profiles", {}))[0])

    def save_profile(self, key, data):
        with self.lock:
            if key and key not in self.profiles:
                raise UserError("that access no longer exists")
            if not key and len(self.profiles) >= MAX_PROFILES:
                raise UserError("there are already %d of them" % MAX_PROFILES)
            p = clean_profile(data, self.profiles.get(key))
            if any(k != key and x["name"].lower() == p["name"].lower() for k, x in self.profiles.items()):
                raise UserError("this name is already used")
            key = key or secrets.token_hex(4)
            self._write(self.set, dict(self.profiles, **{key: p}))
        for x in self.live.values():
            x.due = 0.0
        self.links.wake()
        return key

    def delete_profile(self, key):
        used = [d for d, a in self.setups().items() if a["profile"] == key]
        if used:
            raise UserError("%d device%s this access; choose another one for %s first" % (len(used), " uses" if len(used) == 1 else "s use", "it" if len(used) == 1 else "them"))
        with self.lock:
            if key not in self.profiles:
                raise UserError("that access no longer exists")
            self._write(self.set, {k: v for k, v in self.profiles.items() if k != key})

    def setups(self):
        """{number of the device: its setup}."""
        if self.agents is None:
            self.agents = {}
            if self.links.used():
                born = self.links.born()
                for r in self.links.db.all("SELECT device, born, setup FROM agent"):
                    if born.get(r["device"]) == r["born"]:
                        self.agents[r["device"]] = dict(SETUP, **json.loads(r["setup"]))
        return self.agents

    def configure(self, device, data):
        """Save how a device is read. None: do not read it any more, and forget what was read."""
        db, born = self.links.db, self.links.born()
        if device not in born:
            raise UserError("that device no longer exists")
        if data is None:
            self.gone(device)
        else:
            old = self.setups().get(device)
            new = dict(clean_setup({k: v for k, v in data.items() if k != "listed"} if isinstance(data, dict) else data, {k: v for k, v in (old or SETUP).items() if k != "listed"}, self.profiles), listed=(self.monitor.store.one("SELECT address FROM device WHERE id = ?", device) or {}).get("address") or "")
            db.write(("INSERT INTO agent (device, born, setup) VALUES (?, ?, ?) ON CONFLICT (device) DO UPDATE SET born = excluded.born, setup = excluded.setup, error = NULL, kind = NULL, fails = 0", (device, born[device], json.dumps(new))))
            self.setups()[device] = new
            self.live.pop(device, None)
        self.follow()

    def follow(self):
        """Apply what was just saved to the monitoring. It is saved already, so a failure here must not look as if it were not: it is noted and tried again."""
        try:
            self.gather()
        except (UserError, OSError) as e:
            self.again = True
            journal.note("SNMP", "the important ports could not be passed on to the monitoring yet: %s" % e, "warning")
        self.links.wake()

    def gone(self, device):
        """This device is not read any more, or does not exist any more."""
        db = self.links.db
        db.write(*[("DELETE FROM %s WHERE nic IN (SELECT id FROM nic WHERE device = ?)" % t, (device,)) for t in ("traffic", "traffic_slot")] + [("DELETE FROM %s WHERE device = ?" % t, (device,)) for t in ("nic_event", "nic", "agent")])
        self.setups().pop(device, None)
        self.live.pop(device, None)
        self._warn(device, {}, time.time())
        self.follow()

    def setup_port(self, nic, data):
        """What somebody chose for one port."""
        db = self.links.db
        r = db.one("SELECT * FROM nic WHERE id = ?", nic)
        if not r or not isinstance(data, dict) or set(data) - {"role", "watch", "important", "note", "high"}:
            raise UserError("that port no longer exists" if not r else "bad request")
        role, watch, important, note, high = data.get("role", r["role"]), data.get("watch", bool(r["watch"])), data.get("important", r["important"]), data.get("note", r["note"]), data.get("high", json.loads(r["setup"] or "{}").get("high", 0))
        if role not in [x[0] for x in ROLES] or not isinstance(watch, bool) or isinstance(important, bool) or important not in [x[0] for x in IMPORTANT] or not isinstance(note, str) or len(note) > 200 or re.search(r"[\x00-\x1f\x7f]", note):
            raise UserError("bad request")
        if isinstance(high, bool) or not isinstance(high, int) or high and not 10 <= high <= 100:
            raise UserError("the limit must be from 10 to 100 %, or 0 for the usual one")
        db.write(("UPDATE nic SET role = ?, watch = ?, important = ?, note = ?, setup = ? WHERE id = ?", (role, int(watch), important, note.strip(), json.dumps({"high": high}), nic)))
        self.follow()

    # --- which ports count

    def uplink(self, r, state):
        return r["role"] == "uplink" or not r["role"] and bool(state.get("uplink"))

    def is_important(self, r, state):
        return r["important"] == 1 or r["important"] == 0 and self.set["uplinks"] and self.uplink(r, state)

    def own_cards(self):
        """The network cards of this server. Without them, it is only not known which port leads here."""
        try:
            self.blind = None
            return kernel.links()
        except OSError as e:
            self.blind = str(e) if isinstance(e, kernel.Blocked) else e.strerror or str(e)
            return []

    def gather(self):
        """The important ports as targets of the monitoring, and what is connected to them."""
        out, behind = [], {}
        if self.on and self.links.used():
            store, setups = self.monitor.store, self.setups()
            devices = {d["id"]: d for d in store.all("SELECT id, name, mac, tell FROM device WHERE state = 'known'")} if store else {}
            macs = {d["mac"]: i for i, d in devices.items() if d["mac"]}
            own = {l["mac"] for l in self.own_cards() if l.get("mac")}
            where = {}
            for r in self.links.db.all("SELECT * FROM nic ORDER BY device, id"):
                setup, state = setups.get(r["device"]), json.loads(r["state"] or "{}")
                if not setup or not setup["on"] or r["device"] not in devices:
                    continue
                here = where.setdefault(r["device"], [])
                if own & set(state.get("macs", [])):
                    here.append(r["id"])
                if self.is_important(r, state):
                    key, words = "port:%d:%d" % (r["device"], r["id"]), r["note"] or state.get("alias")
                    out.append((key, ("%s, port %s%s" % (devices[r["device"]]["name"], r["name"], " (%s)" % words if words else ""))[:100], "port", "switch", {"tell": setup["tell"], "address": "", "device": r["device"], "nic": r["id"]}))
                    here.append((r["id"], key, [macs[m] for m in state.get("macs", []) if m in macs]))
            for rows in where.values():                    # only if this server is seen at another port of the same switch, it is clear which side is cut off
                mine = {x for x in rows if isinstance(x, int)}
                for x in rows:
                    if not isinstance(x, int) and mine and x[0] not in mine:
                        behind.update({d: x[1] for d in x[2]})
        self.targets, self.monitor.behind, self.again = out, behind, False

    # --- when

    def rest(self):
        if self.targets:
            self.targets, self.monitor.behind = [], {}

    def tick(self, s, now):
        mono = time.monotonic()
        if self.again or not self.targets and not self.live:
            self.gather()
        for n, (device, setup) in enumerate(self.setups().items()):
            if not setup["on"] or setup["every"] < 0:
                continue
            x = self.live.get(device)
            if not x:
                x = self.live[device] = Live()
                x.due = mono + n % 20 * 0.5                # not all at once
            if x.due <= mono and not x.busy:
                x.busy, x.due = True, mono + (setup["every"] or self.set["every"])
                self.links.submit(self._background, device, x)

    def _background(self, device, x):
        try:
            self.read(device)
        except UserError:
            pass                                           # it is noted with the device
        except Exception:
            journal.trouble("SNMP")
        finally:
            x.busy = False

    def hurry(self, device):
        """Something happened there: look again now."""
        x = self.live.get(device)
        if x and self.on:
            x.due = min(x.due, time.monotonic() + 1)
            self.links.wake()

    # --- reading

    def access(self, setup):
        p = self.profiles.get(setup["profile"])
        if not p:
            raise SnmpError("level", "the saved access for this device no longer exists; choose another one")
        return p

    def read(self, device, full=False):
        """Read one device now. Raises UserError if it does not answer; that is noted as well."""
        setup, x = self.setups().get(device), self.live.setdefault(device, Live())
        if not setup:
            raise UserError("SNMP is not set up for this device")
        with x.lock:
            now, db = time.time(), self.links.db
            try:
                with snmp.Snmp(probe.lookup(setup["address"]), self.access(setup), setup["port"], self.set["timeout"], self.set["tries"]) as s:
                    self._read(s, device, setup, x, now, full)
            except UserError as e:
                p = self.profiles.get(setup["profile"], {})
                text, kind = without(e, *[p.get(k) for k in SECRET]), getattr(e, "kind", "silent")
                r = db.one("SELECT fails, worked FROM agent WHERE device = ?", device) or {"fails": 0, "worked": None}
                fails = r["fails"] + 1
                db.write(("UPDATE agent SET tried = ?, error = ?, kind = ?, fails = ? WHERE device = ?", (now, text, kind, fails, device)))
                x.due = max(x.due, time.monotonic() + min(600, (max(setup["every"], 0) or self.set["every"]) * min(fails, 5)))
                self._unknown(device)
                if fails == 3 and r["worked"]:
                    self._silent(device, text, now)
                raise UserError(text)

    def _read(self, s, device, setup, x, now, full):
        who = mibs.identify(s, setup["vendor"] or x.vendor or "")
        x.vendor = who["vendor"]
        mono, db = time.monotonic(), self.links.db
        rows, seconds = mibs.counters(s), mono - x.time if x.time is not None else 0
        again = restarted(x.ticks, who["ticks"], seconds)
        soon = x.time is not None and not again and seconds < LEAST          # then the next reading measures from the one before
        old = db.one("SELECT * FROM agent WHERE device = ?", device)
        state = json.loads(old["state"] or "{}")
        earlier = json.loads(old["state"] or "{}")
        if not again and x.time is None and state.get("read") and who["uptime"] is not None and old["worked"]:
            again = who["uptime"] + 60 < now - state["read"] and who["uptime"] + 60 < (state["who"].get("uptime") or 0) + now - state["read"]          # it started again while NetMedic was away
        full = full or not x.names or again or now - x.full >= FULL or now < x.full or set(rows) - set(x.names)
        if full:
            x.names, x.bridge, x.full = mibs.names(s), mibs.bridge_ports(s), now
            slow = {"duplex": mibs.duplex(s)}
            slow["vlans"], state["vlans"] = mibs.vlans(s, who, x.bridge)
            slow["near"] = mibs.to_ports(mibs.neighbours(s, who), x.names, x.bridge)
            slow["macs"] = mibs.learned(s, who, x.bridge, state["vlans"])
            state["hardware"] = mibs.hardware(s, who)
        health = mibs.health(s, who)
        power, main = mibs.poe(s, who, x.names) if full or state.get("poe") or any(state.get("has", {}).get(k) for k in ("poe",)) else ({}, {})
        if full:
            have = {h["group"] for h in health}
            state["has"] = {"ports": any(p["port"] for p in x.names.values()), "counters": any(r.get("in") is not None for r in rows.values()), "duplex": any(slow["duplex"].values()), "vlans": bool(slow["vlans"]), "poe": bool(power or main), "neighbours": bool(slow["near"]), "addresses": bool(slow["macs"]),
                            "cpu": "cpu" in have, "memory": "memory" in have, "temperature": "temperature" in have, "fan": "fan" in have, "power": "power" in have, "battery": "battery" in have}
        state.update(who=who, health=health, poe=main, read=now)
        if self.told and health:
            self.told(device, old["born"], health, now)
        steps, events, found = [], [], {}
        if again:
            events.append((None, "restart", "The device was started again"))
        known = {r["name"]: r for r in db.all("SELECT * FROM nic WHERE device = ?", device)}
        for i, p in x.names.items():
            if p["name"] not in known:
                key = db.write(("INSERT INTO nic (device, name, ifindex, seen) VALUES (?, ?, ?, ?)", (device, p["name"], i, now)))
                known[p["name"]] = db.one("SELECT * FROM nic WHERE id = ?", key)
        judged, changed, history = [], False, []
        for i, c in rows.items():
            p = x.names.get(i)
            r = p and known.get(p["name"])
            if not r:
                continue
            st, up = json.loads(r["state"] or "{}"), c["oper"] == 1
            history.append((r, dict(st), st))
            prev = x.last.get(i) if not again else None
            before = st.get("oper")
            if full:
                v = slow["vlans"].get(i, {})
                st.update(label=p["label"], alias=p["alias"], type=p["type"], mac=p["mac"], port=p["port"], duplex=slow["duplex"].get(i) if up else None, vlan=v.get("vlan"), tagged=v.get("tagged", []), trunk=v.get("trunk", False))
                near, macs = slow["near"].get(i), slow["macs"].get(i, [])
                if up:                                     # what was there stays known while the link is down
                    was = st.get("uplink")
                    st["near"], st["macs"], st["behind"] = near, macs[:200], len(macs)
                    if near and near["kind"] == "uplink":
                        st["uplink"], st["uplink_seen"] = True, now
                    elif was and now - st.get("uplink_seen", 0) > 3600:
                        st["uplink"] = False
                    changed = changed or was != st.get("uplink")
            events_here = self._link(r, st, c, before, up, again, now, events)
            st.update(oper=c["oper"], admin=c.get("admin"), speed=c.get("speed") if up else None, wide=c["wide"], poe=power.get(i))
            focus = r["watch"] or self.uplink(r, st) or self.is_important(r, st)
            sums = x.recent.setdefault(r["id"], deque())
            if prev and soon:
                pass
            elif prev and c.get("reset") == prev.get("reset"):
                got = [moved(prev.get(k), c.get(k), seconds, c["wide"], c.get("speed")) for k in ("in", "out")]
                bad = [grown(prev.get(k), c.get(k)) for k in ("in_errors", "out_errors", "in_discards", "out_discards")]
                errors, discards = [sum(v for v in pair if v is not None) if any(v is not None for v in pair) else None for pair in (bad[:2], bad[2:])]
                bits = [None if g is None else g * 8 / seconds for g in got]
                sums.append((now, seconds, bits[0], bits[1], errors or 0, discards or 0))
                st.update(input=bits[0], output=bits[1], measured=now)
                if up or before == 1 or focus:
                    steps += self._sample(r["id"], now, seconds, got, bits, errors, discards, c.get("speed"), up)
            elif not prev:
                st.update(input=None, output=None)
            while sums and sums[0][0] < now - 900:
                sums.popleft()
            st.update(errors=sum(q[4] for q in sums), discards=sum(q[5] for q in sums))
            window = [q for q in sums if q[0] > now - 300 and q[2] is not None and q[3] is not None]
            top = max((sum(q[k] * q[1] for q in window) / sum(q[1] for q in window) for k in (2, 3)), default=0) if window else None
            st["used"] = round(100.0 * top / c["speed"], 1) if top is not None and c.get("speed") and up else None
            if st.get("port"):
                self._judge(device, r, st, up, focus, events_here, now, found)
            judged.append((r, st, up, c))
            steps.append(("UPDATE nic SET ifindex = ?, state = ?, seen = ? WHERE id = ?", (i, json.dumps(st), now, r["id"])))
        self._check_health(device, state, x, found)
        steps += [("INSERT INTO nic_event (device, nic, time, kind, text) VALUES (?, ?, ?, ?, ?)", (device, nic, now, kind, text)) for nic, kind, text in events]
        steps.append(("UPDATE agent SET tried = ?, worked = ?, error = NULL, kind = NULL, fails = 0, up = ?, state = ? WHERE device = ?", (now, now, who["uptime"], json.dumps(state), device)))
        db.write(*steps)
        if self.links.trail:
            trail = self.links.trail
            trail.safely(trail.switch, device, earlier, state, history, now)
            if again:
                trail.safely(trail.restarted, device, now, now - who["uptime"] if who["uptime"] is not None else None)
        if not soon:
            x.last, x.time, x.ticks = rows, mono, who["ticks"]
        if full or changed:
            self.gather()
        self._outages(device, setup, x, judged, now)
        self._warn(device, found, now)

    def _link(self, r, st, c, before, up, again, now, events):
        """Notice that a link came, went, or changed its speed. Returns how often that happened in the last hour."""
        name, moments = r["name"], [t for t in st.get("moments", []) if t > now - 3600]
        note = lambda kind, text: events.append((r["id"], kind, text))
        if before is not None and (before == 1) != up:
            if not again:
                note("up" if up else "down", "%s: link %s" % (name, "up, %s" % speed_text(c.get("speed")) if up else "down" + (", turned off in the configuration" if c.get("admin") == 2 else "")))
                moments.append(now)
            st["since"] = now
        elif before is not None and not again and c.get("change") and st.get("change") and c["change"] - st["change"] > 100:
            note("blip", "%s: the link was gone for a moment" % name if up else "%s: there was a link for a moment" % name)
            moments.append(now)
            st["since"] = now
        elif before == 1 and up and st.get("speed") and c.get("speed") and c["speed"] != st["speed"]:
            note("speed", "%s: %s instead of %s" % (name, speed_text(c["speed"]), speed_text(st["speed"])))
        if up and c.get("speed"):                          # the usual speed is the highest one that lasted for an hour; after a week, a lower one is accepted
            if c["speed"] != st.get("speed"):
                st["speed_since"] = now
            if not st.get("usual") or c["speed"] > st["usual"] and now - st.get("speed_since", now) >= 3600 or c["speed"] < st["usual"] and now - st.get("speed_since", now) > 7 * 86400:
                st["usual"] = c["speed"]
        st["moments"], st["change"] = moments[-100:], c.get("change")
        return len(moments)

    def _sample(self, nic, now, seconds, got, bits, errors, discards, speed, up):
        start = int(now // SLOT * SLOT)
        whole = got[0] is not None and got[1] is not None
        steps = [("INSERT OR REPLACE INTO traffic VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (nic, now, seconds, bits[0], bits[1], errors, discards, speed, int(up)))]
        steps.append(("INSERT OR IGNORE INTO traffic_slot VALUES (?, ?, 0, 0, 0, NULL, NULL, 0, 0, NULL, 0)", (nic, start)))
        steps.append(("UPDATE traffic_slot SET secs = secs + ?, input = input + ?, output = output + ?, top_in = max(ifnull(top_in, 0), ?), top_out = max(ifnull(top_out, 0), ?), errors = errors + ?, discards = discards + ?, speed = ifnull(?, speed), down = down + ? WHERE nic = ? AND start = ?",
                      (seconds if whole else 0, got[0] if whole else 0, got[1] if whole else 0, bits[0] or 0, bits[1] or 0, errors or 0, discards or 0, speed, 0 if up else seconds, nic, start)))
        return steps

    # --- what it means

    def _judge(self, device, r, st, up, focus, changes, now, found):
        """Problems of one port: for the picture, and as warnings."""
        words, name = [], self._called(device, r, st)
        link = "#/devices/%d/ports?port=%d" % (device, r["id"])

        def warn(key, title, text, basis="read", detail=None, level=0, severity="attention"):
            found["snmp:%d:%s:%d" % (device, key, r["id"])] = {"kind": "port", "severity": severity, "basis": basis, "title": title[:200], "text": text, "detail": detail, "link": link, "level": level, "device": device}
        if changes >= self.set["flaps"]:
            words.append("The link changed %d times in the last hour" % changes)
            warn("flap", "%s is unstable" % name, "The link came and went %d times in the last hour. Usual reasons are a damaged cable or plug, a device that restarts again and again, or a power-saving network card. Replace the cable first." % changes, "trend")
        if up and st["errors"] >= self.set["errors"]:
            words.append("%d transmission errors in 15 minutes" % st["errors"])
            warn("errors", "%s has transmission errors" % name, "The switch counted %d damaged packets in 15 minutes. A bad cable, plug or transceiver is the usual reason, or the two ends do not use the same duplex setting." % st["errors"], "trend")
        if up and st.get("duplex") == "half" and (st.get("speed") or 0) >= 10 ** 8:
            words.append("Half duplex: the two ends do not agree")
            if focus:
                warn("duplex", "%s uses half duplex" % name, "It can only send or receive, not both at once. One end is probably set to a fixed speed and the other one is not. Let both find the speed by themselves.")
        if up and focus and st["discards"] >= self.set["discards"]:
            words.append("%d packets were discarded in 15 minutes" % st["discards"])
            warn("discards", "%s discards packets" % name, "%d packets did not fit into the queue in 15 minutes. More arrives for this port than it can send." % st["discards"], "trend")
        limit = json.loads(r["setup"] or "{}").get("high") or self.set["high"]
        if up and st.get("used") is not None and st["used"] >= limit:
            words.append("%.0f%% of its speed is used" % st["used"])
            if focus:
                warn("busy", "%s is almost full" % name, "It carried %.0f%% of what it can on average in the last 5 minutes. Everything behind it may feel slow. Look at its graph: is it always so, or only now?" % st["used"], "trend")
        if up and focus and st.get("usual") and st.get("speed") and st["speed"] < st["usual"]:
            words.append("%s instead of %s" % (speed_text(st["speed"]), speed_text(st["usual"])))
            warn("speed", "%s has become slower" % name, "It runs at %s. Before, it was %s. Usually a cable or plug is damaged, or the other end was changed." % (speed_text(st["speed"]), speed_text(st["usual"])))
        fault = (st.get("poe") or {}).get("state") == "fault"
        if fault:
            words.append("The switch reports a fault of the power supply over this cable")
            warn("poe", "%s cannot supply its device with power" % name, "The switch reports a fault of Power over Ethernet. Try another cable, then another port.", severity="problem")
        down = not up and self.is_important(r, st)
        if down:
            words.insert(0, "No link, although this port is important")
        st["look"] = "fault" if down or fault else "off" if st["admin"] == 2 else "empty" if not up else "warning" if words else "connected"
        st["words"] = words

    def _called(self, device, r, st):
        d = self.monitor.store and self.monitor.store.one("SELECT name FROM device WHERE id = ?", device)
        words = r["note"] or st.get("alias")
        return "Port %s%s of %s" % (r["name"], " (%s)" % words if words else "", d["name"] if d else "a device")

    def _check_health(self, device, state, x, found):
        """Warnings about the device itself."""
        d = self.monitor.store and self.monitor.store.one("SELECT name FROM device WHERE id = ?", device)
        name, link, rows = d["name"] if d else "The device", "#/devices/%d/ports" % device, {h["key"]: h for h in state["health"]}

        def warn(key, severity, title, text, detail=None, level=0, basis="read"):
            found["snmp:%d:%s" % (device, key)] = {"kind": "health", "severity": severity, "basis": basis, "title": title[:200], "text": text, "detail": detail, "link": link, "level": level, "device": device}
        for h in state["health"]:
            if h["group"] in ("cpu", "memory"):
                x.loads[h["group"]].append(h["value"])
                v = x.loads[h["group"]]
                if len(v) == v.maxlen and sum(v) / len(v) >= self.set[h["group"]]:
                    h["status"], h["text"] = "attention", "Very busy" if h["group"] == "cpu" else "Almost full"
                    warn(h["group"], "attention", "%s: the %s is %s" % (name, "processor" if h["group"] == "cpu" else "memory", "very busy" if h["group"] == "cpu" else "almost full"), "%.0f%% on average over the last %d readings. The device may answer slowly or lose data." % (sum(v) / len(v), len(v)), basis="trend")
            elif h["group"] == "temperature" and h["status"] == "healthy" and isinstance(h["value"], (int, float)) and h["value"] >= self.set["hot"]:
                h["status"], h["text"] = "attention", "Hot"
            elif h["group"] == "supply" and isinstance(h["value"], (int, float)) and h["value"] <= self.set["supply"]:
                empty, room = h["value"] == 0, h["name"].endswith("(room left)")
                h["status"], h["text"] = "attention", ("Full" if room else "Empty") if empty else "Nearly full" if room else "Nearly empty"
                warn(h["key"], "attention", "%s: %s is %s" % (name, h["name"].replace(" (room left)", ""), h["text"].lower()), "%sHave a new one ready%s." % ("" if empty else "%d%% is left. " % h["value"], ", and change it" if empty else ""), level=int(empty))
            if h["group"] in ("cpu", "memory", "supply", "paper") or h["status"] not in ("attention", "problem"):
                continue
            if h["key"] == "output":
                left, charge = rows.get("runtime", {}).get("value"), rows.get("charge", {}).get("value")
                if h.get("state") == "battery":
                    low = left is not None and left < 10 or charge is not None and charge < 30
                    warn("output", "problem", "%s: power failure, it runs on its battery" % name, "%s%sShut down what is connected to it in good time." % ("The battery lasts for about %d more minutes. " % left if left is not None else "", "It is charged to %d%%. " % charge if charge is not None else ""), level=int(low))
                else:
                    warn("output", h["status"], "%s: %s" % (name, h["text"][:1].lower() + h["text"][1:]), "The UPS does not protect the connected devices now.")
            else:
                what = {"fan": "A fan that does not turn lets the device overheat.", "power": "If the device has a second power supply, it runs without a spare one now.", "temperature": "Check the fans and the air conditioning, and whether something blocks the air.", "battery": "Without a good battery, a power failure stops everything that is connected.",
                        "disk": "Delete something or make it larger. Programs fail when there is no space left.", "storage": "Replace the disk soon, and make sure that there is a current backup.", "system": "Look at the page of the device itself; it says what is wrong."}.get(h["group"], "")
                value = " (%s %s)" % (h["value"], h["unit"]) if h["value"] is not None and h["unit"] else ""
                warn(h["key"], h["status"], "%s: %s%s" % (name, h["name"], value), "%s. %s" % (h["text"] or "It reports a problem", what))
        main = state.get("poe") or {}
        if main.get("budget"):
            share = 100.0 * main["used"] / main["budget"]
            if main.get("status") == "problem":
                warn("poe", "problem", "%s: the power supply for connected devices has failed" % name, "Phones, cameras and access points that get their power from this switch may be off.")
            elif share >= 90:
                warn("poe", "attention", "%s: hardly any power is left for more devices" % name, "%d of %d W are used. A further device may not get any power." % (main["used"], main["budget"]))

    def _maintenance(self, device, now):
        return self.monitor.alerts.maintenance("device:%d" % device, now)

    def _warn(self, device, found, now):
        """Hand the warnings over; during maintenance nothing is announced or ended."""
        if not self.monitor.store or self._maintenance(device, now):
            return
        from . import settings
        s, setup = settings.current(), self.setups().get(device)
        self.monitor.early.put(("snmp:%d:" % device,), found, dict(s, alert_warnings=self.set["send"] and bool(setup and setup["tell"])), now)

    def _silent(self, device, text, now):
        """It answered before and does not any more. If the device itself is down, the monitoring says so already."""
        with self.monitor.lock:
            t = self.monitor.targets.get("device:%d" % device)
            if t and (t.down or t.misses):
                return
        d = self.monitor.store.one("SELECT name FROM device WHERE id = ?", device) if self.monitor.store else None
        old = {w["key"]: w for w in self.monitor.store.all("SELECT * FROM warning WHERE ended IS NULL AND kind IN ('port', 'health') AND key LIKE ?", "snmp:%d:%%" % device)} if self.monitor.store else {}
        found = {k: dict({f: w[f] for f in ("kind", "severity", "basis", "title", "text", "forecast", "detail", "link", "level")}, device=device) for k, w in old.items()}          # nobody knows whether those are over
        found["snmp:%d:silent" % device] = {"kind": "health", "severity": "attention", "basis": "read", "title": "%s cannot be read with SNMP any more" % (d["name"] if d else "A device"), "text": "Its ports and its health are unknown until it answers again.", "detail": text, "link": "#/devices/%d/ports" % device, "device": device}
        self._warn(device, found, now)

    def _unknown(self, device):
        """The state of its ports is not known now."""
        with self.monitor.lock:
            for t in self.monitor.targets.values():
                if t.kind == "port" and t.what["device"] == device and not t.down and t.last:
                    t.last = dict(t.last, skip=True)

    def _outages(self, device, setup, x, judged, now):
        """Tell the monitoring how its important ports are. A link counts as down when two readings in a row found it so."""
        gap = 3 * (max(setup["every"], 0) or self.set["every"]) + 120
        for r, st, up, c in judged:
            key = "port:%d:%d" % (device, r["id"])
            if up:
                x.misses.pop(r["id"], None)
            else:
                x.misses.setdefault(r["id"], []).append(now)
            with self.monitor.lock:
                t = self.monitor.targets.get(key)
                if not t or not self.monitor.store:
                    continue
                if up:
                    self.monitor.heard(t, True, now, now, "%s, %s" % (r["name"], speed_text(c.get("speed"))), gap)
                elif len(x.misses[r["id"]]) >= 2 or t.down:
                    self.monitor.heard(t, False, now, x.misses[r["id"]][0], "%s has no link%s" % (r["name"], "; it was turned off in the configuration of the switch" if c.get("admin") == 2 else "; %s" % DOWN[c["oper"]] if DOWN.get(c["oper"]) else ""), gap)
                else:
                    x.due = min(x.due, time.monotonic() + 10)      # look again soon

    # --- trying it out

    def try_access(self, data):
        """Test Connection: a saved profile or one that is being entered. Returns steps for the page; never a password."""
        if not isinstance(data, dict) or set(data) - {"id", "profile", "address", "port", "vendor"}:
            raise UserError("bad request")
        old = self.profiles.get(data.get("id") or "")
        p = clean_profile(dict(data["profile"], name=data["profile"].get("name") or "test"), old) if isinstance(data.get("profile"), dict) else old
        if not p:
            raise UserError("choose how to sign in")
        address, port = data.get("address"), data.get("port") or 161
        if not isinstance(address, str) or not address.strip() or isinstance(port, bool) or not isinstance(port, int) or not 0 < port < 65536 or data.get("vendor", "") not in dict(mibs.VENDORS):
            raise UserError("enter the address of a device to try it with")
        steps, step = [], lambda ok, text: steps.append({"ok": ok, "text": text})
        try:
            ip = probe.lookup(host_name(address))
            with snmp.Snmp(ip, p, port, self.set["timeout"], self.set["tries"]) as s:
                who = mibs.identify(s, data.get("vendor", ""))
                step(True, "%s answers and accepts the access%s" % (address.strip(), ", signed and encrypted" if p["priv"] else ", signed but not encrypted" if p["auth"] else ", without protection"))
                hard = mibs.hardware(s, who)
                step(True, "It is %s" % ", ".join(x for x in (who["name"], " ".join(x for x in (hard.get("maker"), hard.get("model")) if x), who["text"][:80]) if x))
                ports = [n for n in mibs.names(s).values() if n["port"]]
                step(bool(ports) or None, "%d ports" % len(ports) if ports else "It reports no ports")
                groups = sorted({h["group"] for h in mibs.health(s, who)})
                step(bool(groups) or None, "Health: %s" % ", ".join(groups) if groups else "It reports nothing about its health")
        except UserError as e:
            step(False, without(e, *[p[k] for k in SECRET]))
        return steps

    # --- in the end

    def clean_up(self, db, s, now, born):
        if born:
            for r in db.all("SELECT device, born FROM agent"):
                if born.get(r["device"]) != r["born"]:
                    self.gone(r["device"])
        keep = now - self.set["keep"] * 86400
        focus = [r["id"] for r in db.all("SELECT * FROM nic") if r["watch"] or self.uplink(r, json.loads(r["state"] or "{}")) or r["important"] == 1]
        db.write(("DELETE FROM traffic_slot WHERE start < ?", (keep,)), ("DELETE FROM traffic WHERE time < ?", (now - 90000,)), ("DELETE FROM traffic WHERE time < ? AND nic NOT IN (%s)" % (",".join(map(str, focus)) or "-1"), (now - 7200,)),
                 ("DELETE FROM nic_event WHERE time < ?", (keep,)), ("DELETE FROM nic WHERE seen < ? AND id NOT IN (SELECT nic FROM traffic_slot)", (keep,)))

    def forget(self):
        with self.lock:
            if os.path.exists(self.path):
                os.unlink(self.path)
        if self.links.used():
            for device in list(self.setups()):
                self.gone(device)
        self.load()

    def state(self):
        rows = self.links.db.all("SELECT * FROM agent") if self.links.used() else []
        mine = [r for r in rows if self.setups().get(r["device"], {}).get("on")]
        bad = [r for r in mine if r["error"]]
        status, words = ("problem", "The settings are damaged; save them again") if self.damaged else ("untested", "Turned off") if not self.on else ("untested", "No device is read yet") if not mine else ("attention", "%d of %d devices cannot be read" % (len(bad), len(mine))) if bad else ("healthy", "%d device%s read" % (len(mine), " is" if len(mine) == 1 else "s are"))
        return {"id": self.name, "title": self.title, "on": self.on, "status": status, "text": words, "worked": max([r["worked"] for r in mine if r["worked"]] or [None], key=lambda x: x or 0), "tried": None, "error": None, "next": None, "busy": False, "info": {"devices": len(mine)}}

    def view(self):
        store = self.monitor.store
        names = {d["id"]: d["name"] for d in store.all("SELECT id, name FROM device")} if store else {}
        rows = {r["device"]: r for r in self.links.db.all("SELECT device, worked, error FROM agent")} if self.links.used() else {}
        return dict(super().view(), blind=self.blind if self.setups() else None, profiles=[shown(k, p) for k, p in sorted(self.profiles.items(), key=lambda x: x[1]["name"].lower())], auth=[["", "None (not recommended)"]] + [[k, v[0]] for k, v in snmp.AUTH.items()], priv=[["", "None"]] + [[k, v[0]] for k, v in snmp.PRIV.items()], library=bool(snmp.Cipher),
                    devices=[dict(id=k, name=names.get(k, "?"), on=a["on"], profile=a["profile"], worked=rows.get(k, {}).get("worked"), error=rows.get(k, {}).get("error")) for k, a in sorted(self.setups().items(), key=lambda x: names.get(x[0], "").lower())])


def speed_text(speed):
    if not speed:
        return "speed unknown"
    return "%g Gbit/s" % (speed / 10.0 ** 9) if speed >= 10 ** 9 else "%g Mbit/s" % (speed / 10.0 ** 6)


# --- what the pages show -------------------------------------------------------------------------------------------------------------------------------

WORDS = {"connected": "Connected", "warning": "Connected, with a warning", "fault": "Fault", "empty": "Not connected", "off": "Turned off in the switch"}


def row(ports, r, devices=None):
    """One port for the page. devices: {hardware address: (number, name)}."""
    st = json.loads(r["state"] or "{}")
    near = st.get("near")
    known = [dict(id=devices[m][0], name=devices[m][1]) for m in st.get("macs", []) if devices and m in devices]
    macs = st.get("macs", [])
    return {"id": r["id"], "name": r["name"], "label": st.get("label"), "alias": st.get("alias"), "note": r["note"], "index": r["ifindex"], "mac": st.get("mac"), "port": bool(st.get("port")), "look": st.get("look") or ("connected" if st.get("oper") == 1 else "empty"), "look_text": WORDS[st.get("look") or ("connected" if st.get("oper") == 1 else "empty")],
            "words": st.get("words", []), "up": st.get("oper") == 1, "since": st.get("since"), "speed": st.get("speed"), "speed_text": speed_text(st["speed"]) if st.get("speed") else None, "duplex": st.get("duplex"), "input": st.get("input"), "output": st.get("output"), "used": st.get("used"), "errors": st.get("errors"), "discards": st.get("discards"),
            "vlan": st.get("vlan"), "tagged": st.get("tagged", []), "trunk": bool(st.get("trunk")), "poe": st.get("poe"), "near": near, "behind": st.get("behind", 0), "macs": macs[:5] if len(macs) <= 5 else [], "devices": known[:5] if len(macs) <= 5 else [], "uplink": ports.uplink(r, st), "role": r["role"], "watch": bool(r["watch"]), "important": r["important"],
            "counts": ports.is_important(r, st), "high": json.loads(r["setup"] or "{}").get("high", 0), "wide": st.get("wide"), "old": r["seen"]}


def _moved(d, setup):
    """Is the device somewhere else now than where SNMP reads? The access is never sent to a new address by itself: somebody has to confirm it."""
    if d["address"]:
        return d["address"] not in (setup["address"], setup.get("listed", d["address"]))
    from . import unify
    return bool(d["ip"] and unify.plain_ip(setup["address"]) and unify.plain_ip(setup["address"]) != d["ip"] and setup.get("listed"))


def page(ports, device, may):
    """Everything about the ports and the health of one device."""
    store, setup = ports.monitor.store, ports.setups().get(device)
    d = store.one("SELECT id, name, address, ip, category FROM device WHERE id = ?", device)
    if not d:
        raise UserError("that device no longer exists")
    out = {"now": time.time(), "device": d, "on": ports.on, "setup": {k: v for k, v in setup.items() if k != "listed"} if setup and may else None, "ready": bool(setup), "may": may, "choices": {"profiles": [[k, p["name"]] for k, p in ports.profiles.items()], "every": OWN_INTERVALS, "vendors": mibs.VENDORS, "layouts": LAYOUTS, "roles": ROLES, "important": IMPORTANT}}
    if not setup:
        return out
    db = ports.links.db
    a = db.one("SELECT * FROM agent WHERE device = ?", device)
    state = json.loads(a["state"] or "{}")
    known = {x["mac"]: (x["id"], x["name"]) for x in store.all("SELECT id, name, mac FROM device WHERE mac IS NOT NULL")}
    rows = [row(ports, r, known) for r in db.all("SELECT * FROM nic WHERE device = ? ORDER BY ifindex, id", device) if r["state"] and r["seen"] >= (state.get("read") or 0) - 1]
    real = [r for r in rows if r["port"]]
    who = state.get("who", {})
    out.update(tried=a["tried"], worked=a["worked"], error=a["error"], reading=bool(ports.live.get(device) and ports.live[device].busy), every=setup["every"] or ports.set["every"], moved=bool(may and _moved(d, setup)),
               identity=dict(state.get("hardware", {}), name=who.get("name"), text=who.get("text"), place=who.get("place"), uptime=who.get("uptime"), vendor=dict(mibs.VENDORS).get(who.get("vendor"), "")), health=state.get("health", []), poe=state.get("poe") or None, vlans=state.get("vlans", {}),
               missing=[label for key, label in mibs.PARTS if state.get("has") and not state["has"].get(key)], ports=real, others=[r for r in rows if not r["port"]], blocks=faceplate(real, setup["layout"]), limits={k: ports.set[k] for k in ("high", "errors", "discards", "flaps")},
               events=db.all("SELECT nic, time, kind, text FROM nic_event WHERE device = ? ORDER BY time DESC, id DESC LIMIT 50", device))
    return out


def history(ports, device, nic, period, now=None):
    """The graphs of one port."""
    now, db = now or time.time(), ports.links.db
    r = db.one("SELECT * FROM nic WHERE id = ? AND device = ?", nic, device)
    if not r or period not in PERIODS:
        raise UserError("that port no longer exists")
    _, length, step = PERIODS[period]
    start = now - length
    if not step:
        points = [{"t": p["time"], "secs": p["secs"], "input": p["input"], "output": p["output"], "top_in": p["input"], "top_out": p["output"], "errors": p["errors"], "discards": p["discards"], "speed": p["speed"], "down": 0 if p["up"] else p["secs"]} for p in db.all("SELECT * FROM traffic WHERE nic = ? AND time >= ? ORDER BY time", nic, start)]
        every = ports.setups().get(device, SETUP)["every"]
        gap = 3 * (max(every, 0) or ports.set["every"]) + 30
    else:
        points = db.all("SELECT start / ? * ? AS t, sum(secs) AS secs, sum(input) * 8 / nullif(sum(secs), 0) AS input, sum(output) * 8 / nullif(sum(secs), 0) AS output, max(top_in) AS top_in, max(top_out) AS top_out, sum(errors) AS errors, sum(discards) AS discards, max(speed) AS speed, sum(down) AS down "
                        "FROM traffic_slot WHERE nic = ? AND start >= ? GROUP BY 1 ORDER BY 1", step, step, nic, start - step)
        gap = 2.5 * step
    for p in points:
        p["used"] = round(100.0 * max(p["input"] or 0, p["output"] or 0) / p["speed"], 2) if p["speed"] and p["input"] is not None else None
    return {"id": nic, "start": start, "end": now, "step": step, "gap": gap, "period": period, "periods": [[k, v[0]] for k, v in PERIODS.items()], "points": points, "events": db.all("SELECT time, kind, text FROM nic_event WHERE nic = ? AND time >= ? ORDER BY time DESC, id DESC LIMIT 200", nic, start)}
