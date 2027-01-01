"""The receiver for log messages (syslog) that switches, firewalls and servers send by themselves, and the search in them.

It is off until an administrator turns it on. The messages are in a file of their own, logs.db, which is not in the backups and never grows
beyond the size that was chosen. A message is a hint and no proof: anybody who can reach the port can send one under a false address. So
it never opens an incident and never changes the state of a device.
"""
import os
import re
import shutil
import threading
import time

from . import journal, streams, termstore
from .connections import clean
from .core import UserError
from .receiver import Receiver
from .store import Database

LEVELS = ["Emergency", "Alert", "Critical", "Error", "Warning", "Notice", "Information", "Debug"]
STATUS = ["problem", "problem", "problem", "problem", "attention", "healthy", "healthy", "healthy"]
PAGE, MOST, LONGEST, SPARE = 100, 10000, 2000, 500 << 20          # lines of a page; counted at most; characters of a line; bytes of the disk that stay free
TABLES = ["""
CREATE TABLE line (id INTEGER PRIMARY KEY, time REAL NOT NULL, source TEXT NOT NULL, device INTEGER, born REAL, level INTEGER NOT NULL, host TEXT NOT NULL, app TEXT NOT NULL, text TEXT NOT NULL);
CREATE INDEX line_time ON line (time);
CREATE INDEX line_device ON line (device, time);
"""]
FIELDS = [
    ("logs", "on", "flag", False, "Receive log messages over UDP", "Messages (syslog) that switches, firewalls, access points and servers send by themselves. This is what almost every device can do.", None),
    ("logs", "listen", "line", "0.0.0.0", "Listen at this address", "0.0.0.0 is every IPv4 address of this server, :: is IPv6 as well.", None),
    ("logs", "port", "number", 5514, "UDP port", "Usual is 514. Ports below 1024 need a right that the container does not have by default; use 5514 then and enter that port in the devices, or see the guide.", (1, 65535)),
    ("stream", "tls", "flag", False, "Receive over TLS", "Encrypted. It works with UDP turned on or off, and needs a certificate and its private key.", None),
    ("stream", "tls_port", "number", 6514, "Port for TLS", "TCP. Usual is 6514.", (1, 65535)),
    ("stream", "cert", "pem", "", "Certificate of this server", "As text (PEM), with the ones in between below it if there are any. Devices check it to know that they reach NetMedic, so it has the name or address that you enter there. The guide shows how to make one.", None),
    ("stream", "key", "key", "", "Private key of the certificate", "As text (PEM), without a password. NetMedic stores it encrypted and never shows it again.", None),
    ("stream", "clients", "pem", "", "Only accept senders with a certificate of this authority", "Optional. Paste the certificate of the authority as text (PEM). Without it, every sender may connect over TLS, within the rules below.", None),
    ("stream", "tcp", "flag", False, "Receive over TCP without encryption", "For devices that know TCP but not TLS. Fewer messages get lost than with UDP, but others in the network can read them.", None),
    ("stream", "tcp_port", "number", 5514, "Port for TCP without encryption", "It may have the same number as the UDP port.", (1, 65535)),
    ("keep", "known", "flag", True, "Only from devices in the list", "Messages from other addresses are ignored.", None),
    ("keep", "least", "choice", "6", "Keep", "", [("7", "Everything, also messages for finding errors"), ("6", "Information and above"), ("5", "Notices and above"), ("4", "Warnings and above"), ("3", "Errors and above")]),
    ("keep", "skip", "numbers", [], "Devices whose messages are ignored", "", None),
    ("keep", "days", "number", 14, "Keep for", "days", (1, 400)),
    ("keep", "size", "number", 500, "Use at most", "MB of the disk. The oldest messages are deleted first.", (20, 50000)),
]
HIDDEN = "(hidden)"
# A password that a device writes into its log does not belong on a page. The second form is that of a configuration: "secret 5 $1$…".
SECRET = re.compile(r"(?i)(?<![a-z0-9_-])([a-z0-9_-]{0,40}(?:password|passwd|passphrase|pwd|secret|psk|community|token|api[_-]?key)[\"']?\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;&]+)")
STORED = re.compile(r"(?i)\b((?:password|secret|key)\s+[0-9]\s+)(\S+)")
PRI = re.compile(r"^<(\d{1,3})>\s?")
MERAKI = re.compile(r"^1 (\d{9,11}\.\d+) (\S+) (\S+) ?")
NEW = re.compile(r"^1 (?:-|\d{4}-\d\d-\d\dT\S+) (\S{1,255}) (\S{1,48}) (\S{1,128}) (\S{1,32}) ")
OLD = re.compile(r"^(?:[A-Z][a-z]{2} [ \d]\d \d\d:\d\d:\d\d|\d{4}-\d\d-\d\dT\S+) (\S+) ")
TAG = re.compile(r"^([\w./-]{1,48})(?:\[\d{1,10}\])?: ?")
CISCO = re.compile(r"^(?:\d+: )?(?:(\S+): )?(?:[*.]?[A-Z][a-z]{2} [ \d]\d (?:\d{4} )?\d\d:\d\d:\d\d(?:\.\d+)?(?: [A-Z]{2,5})?: )?%([A-Z0-9_][A-Z0-9_-]{0,60}-[0-7]-[A-Z0-9_]{1,60}): ?")


def _structured(text):
    """The text without the structured data of the newer form: "-", or [name key="value"], where a value may contain \\]."""
    if text.startswith("-"):
        return text[1:].lstrip()
    m = re.match(r"^(?:\[(?:[^\]\\\"]|\"(?:[^\"\\]|\\.)*\")*\])+", text)
    return text[m.end():].lstrip() or m.group(0) if m else text


def read(data):
    """{"level", "host", "app", "text"} of one message. The known forms are taken apart; of anything else the whole text is kept."""
    text = data[:8192].decode("utf-8", "replace").lstrip("\ufeff")
    text = re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]+", " ", text).strip()          # also what would turn the direction of the writing around
    m = PRI.match(text)
    level, host, app = 5, "", ""                           # without a number, the standard says: a notice
    if m and int(m.group(1)) < 192:
        level, text = int(m.group(1)) & 7, text[m.end():]
    for form in (MERAKI, NEW, CISCO, OLD):
        m = form.match(text)
        if not m:
            continue
        rest = text[m.end():]
        if form is MERAKI:
            host, app = m.group(2), m.group(3)
        elif form is NEW:
            host, app, rest = m.group(1), m.group(2), _structured(rest).lstrip("\ufeff")
        elif form is CISCO:
            host, app = m.group(1) or "", m.group(2)
        else:
            host, tag = m.group(1), TAG.match(rest)
            if tag:
                app, rest = tag.group(1), rest[tag.end():]
        text = rest
        break
    text = STORED.sub(r"\1" + HIDDEN, SECRET.sub(r"\1" + HIDDEN, text))
    return {"level": level, "host": "" if host == "-" else host[:255], "app": "" if app == "-" else app[:64], "text": text.strip()[:LONGEST]}


class File(Database):
    file, schema, tables, words = "logs.db", 1, TABLES, "The file with the log messages"


class Logs(Receiver):
    name, title, fields, where = "logs", "Log messages", FIELDS, ()
    groups = [("logs", "Receiver", "Enter the address of this server and the port as the syslog server in the devices. Over UDP, messages are sent without encryption and without a proof of who sent them."),
              ("stream", "Encrypted, and over TCP", "Both are off until you turn them on. Use TLS where your devices can."), ("keep", "What is kept", "")]
    per_minute, high, others = 6000, 5514, "rsyslog or another log server"
    needs = {"tls": ("key",)}

    def __init__(self, links, ports):
        self.file, self.guard, self.waiting, self.flushed, self.grown, self.full = None, threading.RLock(), [], 0.0, 0, None
        self.gate, self.vault, self.streams = threading.Lock(), termstore.Vault(links.data), streams.Streams(self)          # gate: messages come from two threads
        super().__init__(links, ports)

    # --- the settings: the private key lies encrypted on the disk

    @property
    def on(self):
        return any(self.set.get(k) for k in ("on", "tcp", "tls")) and not self.damaged

    def inward(self, stored):
        if not isinstance(stored.get("key"), dict):
            return stored
        try:
            return dict(stored, key=self.vault.open(stored["key"]["sealed"]))
        except (UserError, KeyError, TypeError, AttributeError):          # UDP still works; TLS says what is missing
            journal.note(self.title, "The private key of the certificate cannot be read any more. Enter it again.", "warning")
            return dict(stored, key="")

    def outward(self, values):
        if not values.get("key"):
            return values
        if not termstore.Fernet:
            raise UserError("Storing the private key needs the Python package \"cryptography\" on the server (python3-cryptography on Debian and Ubuntu). The Docker image contains it.")
        return dict(values, key={"sealed": self.vault.seal(values["key"])})

    def save(self, data):
        with self.lock:
            out = self.check(clean(self.fields, data, self.set))
            if out["tls"] and not (out["cert"] and out["key"]):
                raise UserError("TLS needs the certificate of this server and its private key")
            if out["cert"] and out["key"]:
                streams.context(out["cert"], out["key"], out["clients"])
            if out["tcp"] and out["tls"] and out["tcp_port"] == out["tls_port"]:
                raise UserError("TCP and TLS cannot use the same port")
            super().save(data)

    def for_backup(self, private, sealed=False):
        """sealed: the private key as it lies on the disk, for a file that stays on this server."""
        out = super().for_backup(private)
        return self.outward(out) if sealed else out

    def fitting(self, stored):
        if isinstance(stored.get("key"), dict):
            stored = self.inward(stored)
            if not stored["key"]:                          # made with another key of the vault: somebody has to enter it again
                stored = dict({k: v for k, v in stored.items() if k != "key"}, left_out=list(stored.get("left_out", [])) + ["key"])
        return super().fitting(stored)

    # --- the file

    def used(self):
        return bool(self.file) or os.path.exists(os.path.join(self.links.data, File.file))

    @property
    def db(self):
        with self.guard:
            if not self.file:
                self.file = File(self.links.data)
                if self.file.note_text:
                    journal.note(self.title, self.file.note_text, "warning")
            return self.file

    def tick(self, s, now):
        if self.set["on"]:
            super().tick(s, now)
        else:
            self.quiet()
            self.error = None
        self.streams.tick(self.set)

    def close(self):
        super().close()
        self.streams.close()
        with self.guard:
            self.flush()
            if self.file:
                self.file.close()
                self.file = None

    rest = close

    def forget(self):
        super().forget()
        with self.guard:
            self.waiting = []
            if self.file:
                self.file.close()
                self.file = None
            for end in ("", "-journal"):
                if os.path.exists(os.path.join(self.links.data, File.file + end)):
                    os.unlink(os.path.join(self.links.data, File.file + end))

    # --- what arrives

    def welcome(self, source, now):
        """May this address connect at all?"""
        with self.gate:
            d = self._device(source, now)
        return not (self.set["known"] and not d or d and d["id"] in self.set["skip"])

    def arrived(self, data, source, now, answer=None):
        with self.gate:
            self._take(data, source, now)

    def _take(self, data, source, now):
        if self._too_many(source, now):
            return self._ignore()
        d = self._device(source, now)
        if self.set["known"] and not d or d and d["id"] in self.set["skip"]:
            return self._ignore()
        r = read(data)
        if not r["text"] or r["level"] > int(self.set["least"]):
            return self._ignore()
        with self.guard:
            self.waiting.append((now, source, d and d["id"], d and d["created"], r["level"], r["host"], r["app"], r["text"]))
            self.seen.update(accepted=self.seen["accepted"] + 1, last=now)
            if len(self.waiting) >= 500:
                self.flush()

    def idle(self, now):
        if self.waiting and not 0 <= now - self.flushed < 1:
            self.flush()

    def flush(self):
        """Write what has arrived: many lines at once, because one transaction for each would be slow."""
        with self.guard:
            rows, self.waiting, self.flushed = self.waiting, [], time.time()
            if not rows:
                return
            if shutil.disk_usage(self.links.data).free < SPARE:
                if not self.full:
                    self.full = "The disk of the NetMedic server is almost full, so log messages are not kept."
                    journal.note(self.title, self.full, "warning")
                self.seen["ignored"] += len(rows)
                return
            self.full = None
            try:
                self.db.write(*[("INSERT INTO line (time, source, device, born, level, host, app, text) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", r) for r in rows])
            except UserError as e:
                self.full = str(e)
                self.seen["ignored"] += len(rows)
                raise
            self.grown += len(rows)
            if self.grown >= 5000:
                self.grown = 0
                self.shrink()

    def shrink(self):
        """Delete the oldest lines until the file is as small as it has to be."""
        most, db = self.set["size"] << 20, self.db
        for _ in range(50):
            size = db.size()
            if size <= most:
                break
            n = db.one("SELECT count(*) AS n FROM line")["n"]
            if not n:
                break
            db.write(("DELETE FROM line WHERE id IN (SELECT id FROM line ORDER BY id LIMIT ?)", (int(n * min(0.9, (size - most) / size + 0.05)) + 1,)))

    def clean_up(self, links, s, now, born):
        if not self.used():
            return
        self.db.write(("DELETE FROM line WHERE time < ?", (now - self.set["days"] * 86400,)))
        self.shrink()
        with self.db.lock:
            self.db.db.execute("PRAGMA incremental_vacuum").fetchall()

    # --- what the pages show

    def state(self):
        out, s = super().state(), self.streams
        if self.on:
            heard = (["UDP port %d" % self.set["port"]] if self.sock else []) + ["%s port %d" % x for x in sorted(s.ports.items())]
            wrong = ([self.error] if self.error else []) + list(s.errors.values())
            left = s.until and s.until - time.time()
            out.update(status="problem" if wrong else "healthy" if heard else "untested", text="Listening on " + ", ".join(heard) if heard else "Cannot listen" if wrong else "Starting", error=" ".join(wrong) or None)
            if self.full and not wrong:
                out.update(status="problem", text="Cannot be written", error=self.full)
            elif left is not None and left < streams.SOON and not wrong:
                out.update(status="problem" if left <= 0 else "attention", error="The certificate for TLS %s. Devices that check it refuse the connection then." % ("has expired" if left <= 0 else "expires in %d days" % (left // 86400)))
        return dict(out, info=dict(self.seen, connections=len(s.peers), size=self.db.size() if self.used() else 0))

    def _names(self):
        """{number: (name, when it was entered)}"""
        store = self.monitor.store
        return {d["id"]: (d["name"], d["created"]) for d in store.all("SELECT id, name, created FROM device")} if store else {}

    def search(self, q="", device=None, level=7, start=None, end=None, before=None, now=None):
        """The newest lines first. before: the number of the last line of the page before."""
        now = now or time.time()
        if len(q) > 200 or level not in range(8):
            raise UserError("bad request")
        start = now - 86400 if start is None else start
        out = {"now": now, "state": self.state(), "levels": list(enumerate(LEVELS)), "lines": [], "total": 0, "more": False, "start": start, "end": end, "devices": []}
        self.flush()
        if not self.used():
            return out
        names, where, values = self._names(), ["time >= ?"], [start]
        for field, v in (("time <= ?", end), ("level <= ?", level if level < 7 else None)):
            if v is not None:
                where.append(field)
                values.append(v)
        if device is not None:
            where.append("device = ? AND born = ?")
            values += [device, names.get(device, ("", -1))[1]]
        for word in q.split()[:8]:
            like, no = "%" + re.sub(r"([\\%_])", r"\\\1", word.lstrip("-") or word) + "%", word.startswith("-") and len(word) > 1
            hits = [str(i) for i, (n, _) in names.items() if word.lstrip("-").lower() in n.lower()]
            where.append("%s(text LIKE ? ESCAPE '\\' OR app LIKE ? ESCAPE '\\' OR host LIKE ? ESCAPE '\\' OR source LIKE ? ESCAPE '\\'%s)" % ("NOT " if no else "", " OR ifnull(device, -1) IN (%s)" % ",".join(hits) if hits else ""))
            values += [like] * 4
        total = self.db.one("SELECT count(*) AS n FROM (SELECT 1 FROM line WHERE %s LIMIT %d)" % (" AND ".join(where), MOST + 1), *values)["n"]
        if before is not None:
            where.append("id < ?")
            values.append(before)
        rows = self.db.all("SELECT * FROM line WHERE %s ORDER BY id DESC LIMIT %d" % (" AND ".join(where), PAGE + 1), *values)
        return dict(out, lines=[self._shown(r, names) for r in rows[:PAGE]], more=len(rows) > PAGE, total=min(total, MOST), many=total > MOST, devices=sorted(([i, n] for i, (n, _) in names.items() if self.db.one("SELECT 1 AS n FROM line WHERE device = ? LIMIT 1", i)), key=lambda x: x[1].lower()))

    @staticmethod
    def _shown(r, names):
        known = names.get(r["device"])
        mine = known and known[1] == r["born"]             # SQLite may give a number a second time
        return {"id": r["id"], "time": r["time"], "level": r["level"], "status": STATUS[r["level"]], "word": LEVELS[r["level"]], "device": r["device"] if mine else None, "name": known[0] if mine else r["host"] or r["source"], "source": r["source"], "app": r["app"], "text": r["text"]}

    def around(self, devices, start, end, most=20):
        """The most serious lines of these devices around an incident, in the order in which they arrived."""
        self.flush()
        if not self.used() or not devices:
            return []
        names = self._names()
        keys = [k for k in devices if k in names][:20]
        rows = self.db.all("SELECT * FROM line WHERE device IN (%s) AND time >= ? AND time <= ? AND level <= 5 ORDER BY level, id LIMIT %d" % (",".join("?" * len(keys)), most), *keys, start, end) if keys else []
        return sorted((self._shown(r, names) for r in rows if names[r["device"]][1] == r["born"]), key=lambda x: (x["time"], x["id"]))
