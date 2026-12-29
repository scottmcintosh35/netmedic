"""What the connections to Proxmox VE and Proxmox Backup Server have in common, and the list of them.

There can be any number: each cluster and each backup server is a connection of its own, with its own addresses, token and
timing. NetMedic only reads. ask() is the only way to the other side, and it can send nothing but GET.
"""
import json
import os
import re
import threading
import time
from urllib.parse import quote, urlencode

from . import journal, notices, settings
from .connections import Refused, Service, host_of, patience, request, web_address, without
from .core import UserError
from .netbox import lines
from .privacy import safe_note
from .termstore import Vault
from .virtstore import FILE, Virt

TOKEN = re.compile(r"^[^\s:/!@=]+(?:@[A-Za-z][A-Za-z0-9._-]+)![A-Za-z][A-Za-z0-9._-]+$")
MOST = 50                                                  # connections of one kind
AWAY = (502, 503, 504, 595, 596, 599)                      # another node may still answer
ACCESS = [("read", "label", "line", "", "Name", "As it is shown here, for example Production or Test.", None),
          ("read", "on", "flag", False, "Use this connection", "NetMedic only reads. It never starts, stops, moves, changes or deletes anything there.", None),
          ("read", "urls", "text", "", "Addresses", "", None),
          ("read", "user", "line", "", "API token ID", "For example netmedic@pve!monitoring. The guide shows how to make it, step by step.", None),
          ("read", "secret", "secret", "", "Secret of the API token", "It is shown only once when the token is made. NetMedic stores it encrypted.", None),
          ("read", "ca", "pem", "", "Certificate of the authority", "", None),
          ("read", "place", "line", "", "Location", "Where these servers are, as in your list of devices. It is used for incidents and filters.", None)]


def text(v, n=200):
    return safe_note(re.sub(r"\s+", " ", str(v if v is not None else "")))[:n].strip()


def exact(v, n=200):
    """An identifier such as a UPID: exactly as it is, but without anything that does not belong in one line."""
    return re.sub(r"[\x00-\x20\x7f]", "", str(v if v is not None else ""))[:n]


def number(v, default=None):
    """A number of the other side, or default. It sends some as text."""
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (int, float)):
        return v if v == v and abs(v) < 1e300 else default
    try:
        return float(v) if "." in v or "e" in v.lower() else int(v)
    except (TypeError, ValueError, AttributeError):
        return default


def rows(v):
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def record(v):
    return v if isinstance(v, dict) else {}


class Virtual(Service):
    """One cluster, one single node, or one backup server."""
    kind, where, writes = "", ("urls", "user"), False
    needs = {"on": ("secret",)}
    scheme, port, sort = "", 0, ""                         # of the header with the token; the usual port; what it is, in a sentence
    under = "/api2/json"

    def __init__(self, links, n):
        self.name, self.n = "%s-%d" % (self.kind, n), n
        self.at, self.ends, self.hidden, self.lost = 0, {}, [], 0
        self.vault = Vault(links.data)
        super().__init__(links)

    @property
    def title(self):
        return "%s: %s" % (self.sort, self.set["label"]) if getattr(self, "set", None) and self.set.get("label") else "%s %d" % (self.sort, self.n)

    @property
    def store(self):
        return self.links.virtual.db

    # --- settings: the secret lies encrypted on the disk

    def inward(self, stored):
        s = stored.get("secret")
        return dict(stored, secret=self.vault.open(s["sealed"])) if isinstance(s, dict) else stored

    def outward(self, values):
        return dict(values, secret={"sealed": self.vault.seal(values["secret"])}) if values.get("secret") else values

    def check(self, s):
        s["urls"] = "\n".join(dict.fromkeys(self.address(x) for x in lines(s["urls"])))
        if len(lines(s["urls"])) > 20:
            raise UserError("there can be at most 20 addresses")
        if s["user"] and not TOKEN.match(s["user"]):
            raise UserError("the API token ID looks like user@realm!name, for example netmedic@pve!monitoring")
        if s["on"] and not (s["urls"] and s["user"] and s["secret"]):
            raise UserError("%s needs an address, the ID of an API token and its secret" % self.sort)
        return s

    def address(self, v):
        """An address as people enter it: with or without https:// and the port."""
        v = v.strip()
        if "://" not in v:
            v = "https://" + v
        v = re.sub(r"/(?:#.*|api2.*)?$", "", web_address(re.sub(r"[?#].*$", "", v), "the address"))
        if not v.lower().startswith("https://") and host_of(v) not in ("localhost", "127.0.0.1", "::1"):
            raise UserError("%s is only reached over https://" % self.sort)
        rest = v.split("://", 1)[1]
        return v if re.search(r":\d+$", rest) or v.startswith("http://") else "%s:%d" % (v, self.port)

    def addresses(self, s=None):
        return lines((s or self.set)["urls"])

    def address_now(self):
        """The address that answered last."""
        a = self.addresses()
        return a[self.at % len(a)] if a else ""

    def every(self):
        return self.set["every"] * 60

    # --- talking to it

    def ask(self, path, query=None, s=None, needed=True, only=None):
        """What is under data at this address. The next address is tried when one does not answer.

        needed False: None instead of an error when the token may not read it or it does not exist there."""
        s = s or self.set
        ends = self.addresses(s)
        if not ends:
            raise UserError("enter an address")
        first, last = self.at if s is self.set else 0, None
        for i in range(len(ends)):
            n = (first + i) % len(ends)
            if only is not None and n != only:
                continue
            try:
                status, headers, answer = request("%s%s%s%s" % (ends[n], self.under, path, "?" + urlencode(query) if query else ""), s["ca"], method="GET", headers={"Authorization": self.token(s)})
                if status in AWAY and len(ends) > 1 and only is None and "/nodes/" not in path:
                    raise UserError("%s answers with status %d" % (host_of(ends[n]), status))
            except Refused:
                raise
            except UserError as e:
                self.ends[ends[n]] = (time.time(), without(e, s["secret"]))
                last = e
                continue
            self.ends[ends[n]] = (time.time(), "")
            if s is self.set:
                self.at = n
            if status == 200 and isinstance(answer, dict) and "data" in answer:
                return answer["data"]
            said = without(record(answer).get("message") or getattr(headers, "reason", "") or "", s["secret"], s["user"])
            if status == 401:
                raise Refused("%s does not accept the API token; check its ID and secret, and whether it has expired" % host_of(ends[n]), 401)
            if status == 403:
                if not needed:
                    self.miss(path)
                    return None
                raise Refused("the API token may not read %s; it needs the role for reading (%s)" % (path, said or "status 403"), 403)
            if not needed:
                return None
            raise Refused("%s answers with status %d%s" % (host_of(ends[n]), status, ": " + said if said else "") if status != 200 else "%s does not answer like %s; is the address right?" % (host_of(ends[n]), self.sort), status, patience(headers))
        raise last or UserError("no address answers")

    def token(self, s):
        raise NotImplementedError

    def miss(self, path):
        """Something that the token may not read, in the words of the settings."""
        what = re.sub(r"/(nodes|datastore)/[^/]+", r"/\1", path)
        if what not in self.hidden:
            self.hidden.append(what)

    # --- the test of the settings

    def try_settings(self, data):
        s, steps = self.cleaned(dict(data, on=False)), []
        say = lambda ok, words: steps.append({"ok": ok, "text": words})          # noqa: E731
        if not s["urls"]:
            raise UserError("enter an address")
        if not s["user"] or not s["secret"]:
            say(False, "The API token is missing.")
            return steps
        good = 0
        for n, a in enumerate(self.addresses(s)):
            try:
                v = record(self.ask("/version", s=s, only=n))
                say(True, "%s %s answers at %s, its certificate is valid, and it accepts the token." % (self.sort, text(v.get("version"), 20), host_of(a)))
                good += 1
            except UserError as e:
                say(False, "%s." % without(e, s["secret"]).rstrip("."))
        if good:
            try:
                self.try_more(s, say)
            except UserError as e:
                say(False, "%s." % without(e, s["secret"]).rstrip("."))
            if good < len(self.addresses(s)):
                say(None, "NetMedic uses the addresses that work. The others are only needed when one fails.")
        return steps

    def rights(self, s, say, wanted, reading):
        """Compare the rights of the token with those that it needs. wanted: {right: what is missing without it}."""
        got = record(self.ask("/access/permissions", s=s, needed=False))
        have = {p for path in got.values() for p, yes in record(path).items() if yes is not None}
        if not have:
            say(False, "The token has no rights at all. Give it the role for reading on /. If \"Privilege Separation\" is on, the token needs a permission of its own, not only its user.")
            return
        for right, words in wanted.items():
            if right not in have:
                say(None, "The right %s is missing. %s" % (right, words))
            elif right not in record(got.get("/")):
                say(None, "The right %s is only given for a part (%s). NetMedic does not see the rest." % (right, ", ".join(sorted(p for p, all_ in got.items() if right in record(all_))[:3])))
        if all(right in record(got.get("/")) for right in wanted):
            say(True, "It has every right that NetMedic needs.")
        more = sorted(p for p in have if not reading(p))
        if more:
            say(None, "This token may do more than read (%s). NetMedic never uses that, but a token that can only read is safer." % ", ".join(more[:4] + ["and %d more" % (len(more) - 4)] * (len(more) > 4)))

    def maybe(self, path, query=None):
        """Something that is good to have. None if it is not there, not allowed, or does not come now."""
        if self.lost > 3:
            return None                                    # this round has waited long enough
        try:
            return self.ask(path, query, needed=False, only=self.at % max(1, len(self.addresses())))
        except Refused:
            return None
        except UserError:
            self.lost += 1
            return None

    def moved(self):
        """Other addresses or another token. Whether it is another system shows when it answers, see same_system()."""
        self.at, self.ends, self.hidden = 0, {}, []

    def same_system(self, name, nodes, now):
        """Behind the addresses is another system than before: nothing that was read from the old one is true any more."""
        old = self.store.parts("cluster", self.name)
        if old and old[0]["data"].get("names") and nodes and old[0]["name"] != name and not set(nodes) & set(old[0]["data"]["names"]):
            journal.note(self.title, "Another system answers at these addresses now. What was read from the one before was deleted.", "warning")
            self.links.virtual.forget(self.name)

    def forget(self):
        super().forget()
        db = self.links.db if self.links.used() else None
        if db:
            db.write(*[("DELETE FROM %s WHERE %s = ?" % t, (self.name,)) for t in (("link", "service"), ("remote", "service"), ("service", "name"), ("sync_round", "service"), ("certificate", "service"))])
        self.links.virtual.forget(self.name)

    def for_backup(self, private, sealed=False):
        """sealed: the secret as it lies on the disk, for a file that stays on this server."""
        out = super().for_backup(private)
        return self.outward(out) if sealed else out

    def fitting(self, stored):
        if isinstance(stored.get("secret"), dict):
            try:
                stored = self.inward(stored)
            except (UserError, KeyError, ValueError, TypeError, AttributeError):          # made with another key: somebody has to enter it again
                stored = dict({k: v for k, v in stored.items() if k != "secret"}, left_out=list(stored.get("left_out", [])) + ["secret"])
        return super().fitting(stored)

    def restore(self, stored):
        try:
            super().restore(stored)
        except UserError:                                  # this server cannot keep the secret: everything else is taken over
            super().restore(dict(stored, on=False, secret=""))
            journal.note(self.title, "The secret of the API token could not be stored here. Enter it again.", "warning")

    def marks(self):
        """{record: a mark of its content} without the values that are always different."""
        v = self.links.virtual
        return {(r["kind"], r["id"]): hash((r["name"], r["data"])) for r in v.db.all("SELECT kind, id, name, data FROM part WHERE service = ? AND gone IS NULL", self.name)} if v.used() else {}

    def view(self):
        return dict(super().view(), kind=self.kind, ends=[{"url": a, "tried": self.ends.get(a, (None, ""))[0], "error": self.ends.get(a, (None, ""))[1], "used": a == self.address_now() and bool(self.ends.get(a))} for a in self.addresses()])

    @staticmethod
    def part_of(path):
        return quote(str(path), safe="")


class Virtuals:
    """All clusters and backup servers, and the file with what was read from them."""

    def __init__(self, links):
        from . import virtwatch                            # they need the readers, which need this file
        from .protect import Rules
        self.links, self.lock, self._db = links, threading.RLock(), None
        links.virtual = self
        self.app = None                                    # set by web.py
        self.rules, self.watch = Rules(links.data), virtwatch.Watch(self)
        self.find()

    def classes(self):
        from .pbs import Pbs
        from .proxmox import Pve
        return {"pve": Pve, "pbs": Pbs}

    def find(self):
        """The connections that are stored. Their files say which there are."""
        for name in sorted(os.listdir(self.links.data) if os.path.isdir(self.links.data) else ()):
            m = re.match(r"^(pve|pbs)-(\d{1,4})\.json$", name)
            if m and name[:-5] not in self.links.services:
                x = self.classes()[m.group(1)](self.links, int(m.group(2)))
                self.links.services[x.name] = x

    def all(self, kind=None):
        return sorted((x for x in self.links.services.values() if isinstance(x, Virtual) and kind in (None, x.kind)), key=lambda x: (x.kind != "pve", x.n))

    def add(self, kind, data, name=None):
        """A new connection. Its number is never one that was used before."""
        with self.lock:
            if len(self.all(kind)) >= MOST:
                raise UserError("there can be at most %d of them" % MOST)
            used = [x.n for x in self.all(kind)] + [int(r["service"].split("-")[1]) for r in (self.db.all("SELECT DISTINCT service FROM part WHERE service LIKE ?", kind + "-%") if self.used() else ())]
            n = max(used + [self.last(kind)]) + 1 if name is None else int(name.split("-")[1])
            x = self.classes()[kind](self.links, n)
            if data is not None:
                x.save(data)
            self.links.services = dict(self.links.services, **{x.name: x})
            settings.write_json(os.path.join(self.links.data, "virtual.json"), dict(self.numbers(), **{kind: max(n, self.last(kind))}))
            return x

    def blank(self, kind):
        """A connection that does not exist yet, for its form and its test."""
        return self.classes()[kind](self.links, 0)

    def numbers(self):
        try:
            with open(os.path.join(self.links.data, "virtual.json"), encoding="utf-8") as f:
                d = json.load(f)
            return {k: v for k, v in d.items() if k in ("pve", "pbs") and isinstance(v, int)}
        except (OSError, ValueError, AttributeError):
            return {}

    def last(self, kind):
        return self.numbers().get(kind, 0)

    def remove(self, x):
        x.forget()
        self.links.services = {k: v for k, v in self.links.services.items() if k != x.name}
        self.watch.stale = True
        self.links.wake()

    # --- what the rest of NetMedic hears

    def changed(self, x, now):
        """A round has stored something new."""
        from . import virtwatch
        virtwatch.join(self, x.name, now)
        if self.app:
            self.app.depends.dirty()
        self.watch.stale = True

    def announce(self, x, now, severity, title, words, tag, link):
        """Something happened that people should hear of although nothing is down."""
        m = self.links.monitor
        with m.lock:
            if not m.store:
                return
            notices.add(m.store, now, "warning", severity, title, words, link=link, tag=tag, technical=True)
            s = settings.current()
            if s["alert_warnings"] and m.alerts.channels():
                m.alerts.queue("warning", "NetMedic: " + title, "%s.\n%s%s" % (title, words, m.alerts.signature()), now, [{"event": "warning", "kind": "virtual", "severity": severity, "title": title}], quiet=s)

    # --- the file

    def used(self):
        return bool(self._db) or os.path.exists(os.path.join(self.links.data, FILE))

    @property
    def db(self):
        with self.lock:
            if not self._db:
                self._db = Virt(self.links.data)
                if self._db.note_text:
                    journal.note("virtualization", self._db.note_text, "warning")
            return self._db

    def close(self):
        with self.lock:
            if self._db:
                self._db.close()
                self._db = None

    def reload(self):
        """Files were replaced by a restore."""
        self.close()
        self.rules.load()
        here = {f[:-5] for f in os.listdir(self.links.data)}
        self.links.services = {k: x for k, x in self.links.services.items() if not isinstance(x, Virtual) or k in here}
        self.find()
        self.watch.stale = True

    # --- backups

    def for_backup(self):
        """What belongs to the clusters and backup servers besides their settings, or None if there is nothing. Guests are named by their cluster and number, because the numbers of parts are only true in one file."""
        if not self.all() and not os.path.exists(self.rules.path):
            return None
        out = {"rules": self.rules.set, "numbers": self.numbers(), "policies": [], "pairs": []}
        if self.used():
            out["policies"] = self.db.all("SELECT p.service, p.ref, y.policy, y.who, y.time FROM policy y JOIN part p ON p.id = y.part ORDER BY p.service, p.ref")
            out["pairs"] = self.db.all("SELECT g.service AS cluster, g.ref AS guest, b.service AS server, b.ref AS backup, x.yes, x.who, x.time FROM pairing x JOIN part g ON g.id = x.guest JOIN part b ON b.id = x.grp ORDER BY 1, 2, 3, 4")
        return out

    def checked(self, d):
        """The same after a look at every value."""
        def row(r, texts):
            if set(r) != set(texts) | {"time"} | ({"yes"} if "guest" in texts else set()) or any(not isinstance(r[k], str) or len(r[k]) > 300 for k in texts) or isinstance(r["time"], bool) or not isinstance(r["time"], (int, float)) or r.get("yes", 0) not in (0, 1):
                raise ValueError("bad value")
            return dict(r)
        if set(d) != {"rules", "numbers", "policies", "pairs"} or any(k not in ("pve", "pbs") or isinstance(n, bool) or not isinstance(n, int) or not 0 <= n < 10000 for k, n in d["numbers"].items()):
            raise ValueError("bad value")
        return {"rules": self.rules.clean(d["rules"]), "numbers": dict(d["numbers"]), "policies": [row(r, ("service", "ref", "policy", "who")) for r in d["policies"]], "pairs": [row(r, ("cluster", "guest", "server", "backup", "who")) for r in d["pairs"]]}

    def absent(self, name, stored=None):
        """A connection of a backup that does not exist here."""
        m = re.match(r"^(pve|pbs)-([1-9]\d{0,3})$", name)
        if not m:
            return None
        x = self.classes()[m.group(1)](self.links, int(m.group(2)))
        if stored and isinstance(stored.get("label"), str):
            x.set = dict(x.set, label=stored["label"][:60])
        return x

    def restore(self, content):
        """Take over what a backup has. One that is not in it is turned off, and what is known about it stays. A backup from before 1.12.0 knows nothing about them, and changes nothing."""
        if "virtual" not in content:
            return
        d, services = content["virtual"], content["services"]
        for x in self.all():
            if x.name in services:
                x.restore(services[x.name])
            elif x.set.get("on"):
                x.keep(dict(x.set, on=False))
        for name, stored in services.items():
            x = self.absent(name) if name not in self.links.services else None
            if x:
                x.restore(stored)
                self.links.services = dict(self.links.services, **{name: x})
        settings.write_json(os.path.join(self.links.data, "virtual.json"), {k: max([d["numbers"].get(k, 0), self.last(k)] + [x.n for x in self.all(k)]) for k in ("pve", "pbs")})
        self.rules.save(d["rules"])
        if self.used():
            ids = {(p["service"], p["kind"], p["ref"]): p["id"] for p in self.db.all("SELECT id, service, kind, ref FROM part WHERE kind IN ('guest', 'bgroup')")}
            own = [(ids.get((r["service"], "guest", r["ref"])), r["policy"], r["who"], r["time"]) for r in d["policies"]]
            pairs = [(ids.get((r["cluster"], "guest", r["guest"])), ids.get((r["server"], "bgroup", r["backup"])), r["yes"], r["who"], r["time"]) for r in d["pairs"]]
            self.db.write(("DELETE FROM policy", ()), ("DELETE FROM pairing", ()), *[("INSERT OR REPLACE INTO policy (part, policy, who, time) VALUES (?, ?, ?, ?)", r) for r in own if r[0]], *[("INSERT OR REPLACE INTO pairing VALUES (?, ?, ?, ?, ?)", r) for r in pairs if r[0] and r[1]])

    def swap(self, path):
        """The file of a backup takes the place of the present one."""
        with self.lock:
            self.close()
            where = os.path.join(self.links.data, FILE)
            for end in ("-wal", "-shm"):
                if os.path.exists(where + end):
                    os.unlink(where + end)
            os.replace(path, where)
            self.watch.stale = True

    def clean_up(self, s, now):
        from . import virtwatch
        virtwatch.clean_up(self, s, now)

    def forget(self, name):
        if self.used():
            self.db.forget(name)
