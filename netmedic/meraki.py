"""The connection to Cisco Meraki, with the Dashboard API. NetMedic only reads there.

One API key reaches every organization of its administrator, so this is one connection with a choice of organizations and
networks. The key lies encrypted on the disk, is never shown again, and only goes to addresses of Cisco Meraki.
"""
import os
import re
import threading
import time

from . import journal, merakiconf, merakifind, merakisync, merakiwatch
from .connections import Service, host_of, without
from .core import UserError
from .meraki_api import BASE, Api, Budget, at_home
from .merakilog import Log
from .merakiread import WORDS, Reader, reason, ref_of
from .merakistore import DAY, FILE, SERVICE, Store
from .termstore import Vault
from .virtual import record, rows, text

PATIENCE = 3                                               # seconds that somebody waits for a page
KEY = re.compile(r"^[A-Za-z0-9._~+/=-]{20,200}$")
FIELDS = [("access", "on", "flag", False, "Use Cisco Meraki", "NetMedic only reads. It never changes a setting, restarts a device or turns off a port.", None),
          ("access", "key", "secret", "", "API key", "Made in the Meraki dashboard by an administrator who may only read. NetMedic stores it encrypted and never shows it again.", None),
          ("access", "url", "address", BASE, "Address of the API", "Only for Canada, China, India and the US government it is another one, such as https://api.meraki.ca/api/v1.", None),
          ("access", "ca", "pem", "", "Certificate of the authority", "Only if a firewall of your company looks into encrypted connections.", None),
          ("scope", "orgs", "picks", [], "Organizations", "Without a choice, all that the key sees.", None),
          ("scope", "nets", "picks", [], "Networks", "Without a choice, all networks of these organizations.", None),
          ("scope", "quiet", "picks", [], "Networks without alerts", "They stay visible and are read, but open no incidents and warnings, and do not count for the overall health.", None),
          ("scope", "empties", "flag", False, "Count networks without devices", "Normally a network without devices, or one whose devices were not used for more than a week, does not influence the overall health.", None),
          ("scope", "places", "rules", [], "Locations", "Which location in NetMedic a Meraki network belongs to.", None),
          ("timing", "every", "number", 5, "Read the status every (minutes)", "Meraki itself renews most of it every five minutes.", (2, 120)),
          ("timing", "clients", "number", 10, "Read the clients every (minutes)", "One request for each network, or more in large ones. 0: never.", (0, 1440)),
          ("timing", "packets", "number", 60, "Read the packet errors of the switch ports every (minutes)", "One request for each switch, at most 12 at once. Switches with a problem come first, the others follow twice a day. 0: only when somebody asks.", (0, 1440)),
          ("timing", "failures", "number", 30, "Read failed wireless connections every (minutes)", "Two requests for each network with access points. 0: never.", (0, 1440)),
          ("timing", "signals", "number", 60, "Read the signal of wireless clients every (minutes)", "One request or more for each client, at most 12 clients at once. 0: only when somebody asks.", (0, 1440)),
          ("timing", "rate", "number", 4, "Requests per second at most", "Meraki allows 10 for each organization, for all programs together.", (1, 8)),
          ("configs", "configs", "flag", False, "Keep copies of the configuration", "Firewall rules, VLANs, VPN, switch ports, wireless networks and more, once a day. NetMedic only reads them and cannot put them back.", None),
          ("configs", "conf_days", "number", 365, "Keep older copies and the change log for (days)", "The newest copy of each part always stays.", (30, 3650)),
          ("list", "incidents", "flag", True, "Watch devices, internet uplinks and VPNs", "They get incidents, messages and dependencies like everything else that NetMedic watches.", None),
          ("list", "auto_add", "flag", False, "Add new Meraki devices to the list of devices by itself", "Only those that clearly do not exist there yet. Devices that exist are always joined by serial number or hardware address, and what is not clear waits for you under Cisco Meraki, Devices to check.", None),
          ("history", "port_days", "number", 90, "Keep the history of the ports for (days)", "Where devices were connected, and what changed at a port. Links that go up and down are kept for 30 days at most.", (7, 730)),
          ("history", "fail_days", "number", 90, "Keep failed wireless connections for (days)", "By the hour, for each client and access point.", (7, 180)),
          ("history", "days", "number", 400, "Keep measured values for (days)", "Internet uplinks, access points and power. By the hour for two weeks, then by the day.", (30, 1500))]
GROUPS = [("access", "Access", "Make an API key in the dashboard of Meraki. The guide shows it step by step."), ("scope", "What is read", "Press Test Connection first; then the organizations and networks can be chosen."), ("timing", "How often", ""), ("configs", "Configuration", "The copies lie encrypted on this server. Passwords and keys are left out of them. Who may see them is a permission of its own, which only administrators have at first."), ("list", "Devices of NetMedic", ""), ("history", "How long it is kept", "")]
# What the test asks for: (address, what it needs in the network, the words)
PROBES = [("/devices/availabilities", None, "the status of the devices"), ("/switch/ports/statuses/bySwitch", "switch", "the switch ports"), ("/appliance/uplink/statuses", "appliance", "the internet uplinks"), ("/appliance/vpn/statuses", "appliance", "the VPN connections"),
          ("/wireless/clients/overview/byDevice", "wireless", "the access points"), ("/assurance/alerts", None, "the alerts"), ("/firmware/upgrades", None, "the firmware updates")]
SOON = 20                                                  # seconds after a synchronization in which nobody can order another one


class Meraki(Service):
    name, title, fields, groups, where, writes = SERVICE, "Cisco Meraki", FIELDS, GROUPS, ("url",), False
    needs = {"on": ("key",)}

    def __init__(self, links):
        self.vault, self.budget, self._db, self.files = Vault(links.data), Budget(), None, threading.RLock()
        self.log, self.seen, self.networks, self.answers, self.running = Log(lambda: self.db), {}, {}, {}, None
        self.conf = merakiconf.Conf(self)
        super().__init__(links)
        self.watch = merakiwatch.Watch(self)

    # --- settings: the key lies encrypted on the disk

    def inward(self, stored):
        s = stored.get("key")
        return dict(stored, key=self.vault.open(s["sealed"])) if isinstance(s, dict) else stored

    def outward(self, values):
        return dict(values, key={"sealed": self.vault.seal(values["key"])}) if values.get("key") else values

    def for_backup(self, private, sealed=False):
        """sealed: the key as it lies on the disk, for a file that stays on this server."""
        out = super().for_backup(private)
        return self.outward(out) if sealed else out

    def fitting(self, stored):
        if isinstance(stored.get("key"), dict):
            try:
                stored = self.inward(stored)
            except (UserError, KeyError, ValueError, TypeError, AttributeError):          # sealed on another server: somebody has to enter it again
                stored = dict({k: v for k, v in stored.items() if k != "key"}, left_out=list(stored.get("left_out", [])) + ["key"])
        return super().fitting(stored)

    def restore(self, stored):
        try:
            super().restore(stored)
        except UserError:                                  # this server cannot keep the key: everything else is taken over
            super().restore(dict(stored, on=False, key=""))
            journal.note(self.title, "The API key could not be stored here. Enter it again.", "warning")

    def check(self, s):
        s["url"] = s["url"] or BASE
        if not re.search(r"/api/v1$", s["url"]) and at_home(s["url"]) and not re.search(r"^https?://[^/]+/.", s["url"]):
            s["url"] += "/api/v1"
        if not at_home(s["url"]):
            raise UserError("the address must be one of Cisco Meraki, such as %s" % BASE)
        if s["key"] and not KEY.match(s["key"]):
            raise UserError("this does not look like an API key of Cisco Meraki; copy it again, without spaces")
        for r in s["places"]:
            if set(r) != {"net", "place"} or not ref_of(r["net"]) or not r["place"].strip():
                raise UserError("choose a network and a location in each row")
        if s["on"] and not s["key"]:
            raise UserError("Cisco Meraki needs an API key")
        return s

    def picks(self, key):
        if key == "orgs":
            return sorted(([k, n] for k, n in dict({p["ref"]: p["name"] for p in self.parts("org")}, **self.seen).items()), key=lambda x: x[1].lower())
        if key in ("nets", "quiet", "places"):
            names = {p["ref"]: p["name"] for p in self.parts("net")}
            for found in self.networks.values():
                names.update(found)
            return sorted(([k, n] for k, n in names.items()), key=lambda x: x[1].lower())
        return []

    def loud(self, net):
        """May this network raise alerts?"""
        return net not in self.set.get("quiet", [])

    def place(self, net):
        """The location in NetMedic that a network of Meraki belongs to."""
        return next((r["place"].strip() for r in self.set["places"] if r["net"] == net), "")

    def api(self, s=None):
        return Api(s or self.set, self.budget if s is None else None)

    def live(self, path, query=None, keep=60, rows=False):
        """Ask now, for somebody who looks at a page. The answer is kept for a moment, so that several people or a reload do not ask again."""
        key, now = (path, tuple(sorted((k, str(v)) for k, v in (query or {}).items()))), time.monotonic()
        with self.files:
            for k in [k for k, (until, _) in self.answers.items() if until < now]:
                del self.answers[k]
            if key in self.answers:
                return self.answers[key][1]
        if not self.on:
            raise UserError("the connection to Cisco Meraki is turned off")
        if self.budget.ahead() > PATIENCE:
            raise UserError("Cisco Meraki has asked NetMedic to wait; try again in %d seconds" % (self.budget.ahead() + 1))
        api = Api(self.set, self.budget, PATIENCE)
        try:
            got = api.rows(path, query) if rows else api.ask(path, query)
        except UserError as e:
            x = UserError(without(e, self.set["key"]))
            x.status = getattr(e, "status", 0) or 0
            raise x
        with self.files:
            self.answers[key] = (now + keep, got)
        return got

    # --- the file

    def used(self):
        return bool(self._db) or os.path.exists(os.path.join(self.links.data, FILE))

    @property
    def db(self):
        with self.files:
            if not self._db:
                self._db = Store(self.links.data)
                if self._db.note_text:
                    journal.note(self.title, self._db.note_text, "warning")
            return self._db

    def close(self):
        with self.files:
            if self._db:
                self._db.close()
                self._db = None

    def parts(self, kind):
        return self.db.parts(kind) if self.used() else []

    def swap(self, path):
        """The file of a backup takes the place of the present one."""
        with self.files:
            self.close()
            where = os.path.join(self.links.data, FILE)
            for end in ("-wal", "-shm"):
                if os.path.exists(where + end):
                    os.unlink(where + end)
            os.replace(path, where)

    def moved(self):
        super().moved()
        self.seen, self.networks = {}, {}
        if self.used():
            self.db.forget()

    def forget(self):
        super().forget()
        if self.used():                                    # also when connect.db does not exist
            self.db.forget()

    def clean_up(self, db, s, now, born):
        if self.used():
            self.db.clean_up(now, 15, self.set["days"], self.set["port_days"], self.set["fail_days"])
            self.conf.clean_up(now)

    # --- the test of the settings

    def try_settings(self, data):
        s, steps = self.cleaned(dict(data, on=False)), []
        say = lambda ok, words: steps.append({"ok": ok, "text": words})          # noqa: E731
        if not s["key"]:
            say(False, "The API key is missing.")
            return steps
        api = Api(s)
        try:
            found = [x for x in api.rows("/organizations") if ref_of(x.get("id"))]
        except UserError as e:
            say(False, "%s." % str(e).rstrip("."))
            return steps
        say(True, "%s answers, its certificate is valid, and it accepts the API key." % host_of(s["url"]))
        self.seen = {ref_of(x["id"]): text(x.get("name"), 100) for x in found}
        if not found:
            say(False, "The key sees no organization. Its administrator needs access to one, with the right to read.")
            return steps
        chosen = [x for x in found if not s["orgs"] or ref_of(x["id"]) in s["orgs"]]
        if not chosen:
            say(False, "The key does not see any of the chosen organizations.")
        me = record(self.quiet(api, "/administered/identities/me"))
        for x in chosen[:20]:
            self.try_org(api, x, me, say)
        if len(chosen) > 20:
            say(None, "Only the first 20 of %d organizations were tested." % len(chosen))
        return steps

    @staticmethod
    def quiet(api, path, query=None):
        try:
            return api.ask(path, query)
        except UserError:
            return None

    def try_org(self, api, x, me, say):
        org, name = ref_of(x["id"]), text(x.get("name"), 100)
        if record(x.get("api")).get("enabled") is False:
            say(False, "%s: the API is turned off. Turn it on in the dashboard under Organization, API & Webhooks." % name)
            return
        try:
            nets = api.rows("/organizations/%s/networks" % org, per=1000)
        except UserError as e:
            say(False, "%s: %s." % (name, str(e).rstrip(".")))
            return
        self.networks[org] = {ref_of(n.get("id")): text(n.get("name"), 120) for n in nets if ref_of(n.get("id"))}
        types, missing = {t for n in nets for t in n.get("productTypes") or [] if isinstance(t, str)}, {}
        say(True, "%s: the key sees %d network%s." % (name, len(nets), "" if len(nets) == 1 else "s"))
        for path, needs, words in PROBES:
            if needs and needs not in types:
                continue
            try:
                api.ask("/organizations/%s%s" % (org, path), {"perPage": 4})
            except UserError as e:
                if getattr(e, "status", 0) == 429:
                    raise
                missing.setdefault(reason(getattr(e, "status", 0)), []).append(words)
        if missing.get("denied"):
            say(None, "%s: it may not read %s. Those pages stay empty; everything else works. The account of this key needs the right to read the whole organization. Full rights are not needed." % (name, ", ".join(missing["denied"])))
        if missing.get("unsupported"):
            say(None, "%s: Cisco Meraki does not offer %s for this organization. Everything else works." % (name, ", ".join(missing["unsupported"])))
        if missing.get("failed"):
            say(None, "%s: %s could not be read just now. This is probably a passing fault of Cisco Meraki; NetMedic tries again at each synchronization." % (name, ", ".join(missing["failed"])))
        self.try_licences(api, org, name, text(record(x.get("licensing")).get("model"), 40), say)
        mine = next((a for a in rows(self.quiet(api, "/organizations/%s/admins" % org)) if me.get("email") and a.get("email") == me["email"]), None)
        if mine and mine.get("orgAccess") == "full":
            say(None, "%s: this key could also change settings. NetMedic never does, but a key of an administrator with the right to read is safer." % name)

    @staticmethod
    def try_licences(api, org, name, model, say):
        """The licenses are asked at the address of their model, and that they cannot be read is no fault of the connection."""
        try:
            if model == "subscription":
                api.ask("/administered/licensing/subscription/subscriptions", {"organizationIds[]": org, "perPage": 3})
            else:
                api.ask("/organizations/%s/licenses/overview" % org)
        except UserError as e:
            why = reason(getattr(e, "status", 0))
            if why == "limited":
                raise
            say(None, "%s: the licenses could not be read (%s). %s" % (name, merakisync.ABLE[why][1].lower(), merakisync.explain(why, "licences")))

    # --- the watched parts, and the devices of NetMedic

    def also(self, now):
        self.watch.tick(now)

    def rest(self):
        """It is turned off: nothing of it is watched any more."""
        self.watch.rest()

    # --- reading

    def state(self):
        """As for every connection, but with the words of merakisync.standing."""
        out = super().state()
        if self.on or self.damaged:
            d = merakisync.standing(self, time.time())
            out.update(status=d["status"], text=d["text"])
        return out

    def run(self):
        self.later = 0
        super().run()
        if self.later:                                     # Meraki has asked for more time than there is between two synchronizations
            r = self.links.db.one("SELECT tried, next, error FROM service WHERE name = ?", self.name)
            if r and r["next"] and not r["error"] and r["next"] < r["tried"] + self.later:
                self.links.db.write(("UPDATE service SET next = ? WHERE name = ?", (r["tried"] + self.later, self.name)))

    def order(self, now):
        """Somebody wants a synchronization now. Raises UserError if there cannot be one yet."""
        if not self.on:
            raise UserError("turn the connection to Cisco Meraki on first")
        wait = self.budget.ahead()
        if wait > PATIENCE:
            raise UserError("Cisco Meraki has asked NetMedic to wait. The synchronization begins by itself in %d seconds" % (wait + 1))
        r = self.links.db.one("SELECT tried FROM service WHERE name = ?", self.name)
        if self.busy:
            return                                         # one is running: a second one beside it would only use up requests
        if r and r["tried"] and 0 <= now - r["tried"] < SOON:
            raise UserError("the last synchronization is only a few seconds old; try again in a moment")
        self.links.hurry(self)

    def round(self, now):
        db, t = self.db, time.time()
        r = self.links.db.one("SELECT worked FROM service WHERE name = ?", self.name)
        p = self.running = merakisync.Progress(not (r and r["worked"]))
        r = Reader(self, self.api(), db, now, p)
        asked, error = 0, None
        try:
            r.round(lambda: not self.on)
        except UserError as e:
            error = e
            raise
        except Exception as e:
            error = UserError("internal error: %s" % type(e).__name__)
            raise
        finally:
            use = self.budget.take()
            asked = use["asked"]
            db.note_asked(use, now)
            merakisync.close(db, p, time.time(), asked, without(error, self.set["key"]) if error else None, getattr(error, "status", 0) or 0, r.stopped)
            self.later = r.later
        n = lambda kind: db.one("SELECT count(*) AS n FROM part WHERE kind = ? AND gone IS NULL", kind)["n"]          # noqa: E731
        self.changed(now)
        return {"organizations": len(r.orgs), "networks": n("net"), "devices": n("dev"), "ports": n("port"), "clients": db.one("SELECT count(*) AS n FROM client WHERE online = 1")["n"], "seconds": round(time.time() - t, 1), "notes": r.notes[:20]}

    def changed(self, now):
        """A round has stored something new."""
        merakiwatch.join(self, now)
        try:
            merakifind.refresh(self, now)
        except Exception:                                  # a finding is a help; the values themselves are there without it
            journal.trouble("Cisco Meraki")
        self.watch.stale = True
        if self.links.trail:
            self.links.trail.safely(self.links.trail.meraki, self, now)

    def marks(self):
        return {(r["kind"], r["ref"]): hash((r["name"], r["data"])) for r in self.db.all("SELECT kind, ref, name, data FROM part WHERE gone IS NULL")} if self.used() else {}

    # --- what happened between two readings

    def event(self, now, kind, name, words, severity="information", part=None):
        self.db.happened(SERVICE, now, kind, name, words, severity, part)

    def fell(self, have, out, now):
        """Devices that do not answer any more, or do so again."""
        for ref, new in out.items():
            old, d = have[ref]["live"].get("status"), have[ref]
            if old and old != new["status"]:
                bad, was = new["status"] in ("offline", "dormant"), old in ("offline", "dormant")
                if bad and not was:
                    self.event(now, "offline", d["name"], "Meraki has no connection to %s." % d["name"], "problem", d["id"])
                elif was and not bad:
                    self.event(now, "online", d["name"], "Meraki has a connection to %s again." % d["name"], part=d["id"])
                elif new["status"] == "alerting":
                    self.event(now, "alerting", d["name"], "%s is online and reports a problem." % d["name"], "attention", d["id"])

    def uplinks(self, have, out, now):
        for ref, new in out.items():
            d, was = have[ref], {u["port"]: u for u in have[ref]["live"].get("uplinks") or []}
            for u in new["uplinks"]:
                old = was.get(u["port"], {}).get("status")
                if not old or old == u["status"]:
                    continue
                works = lambda v: v in ("active", "ready")          # noqa: E731
                if works(old) and not works(u["status"]):
                    self.event(now, "uplink down", d["name"], "%s of %s: %s." % (u["port"].upper(), d["name"], u["status"]), "problem", d["id"])
                elif works(u["status"]) and not works(old):
                    self.event(now, "uplink up", d["name"], "%s of %s works again (%s)." % (u["port"].upper(), d["name"], u["status"]), part=d["id"])
                elif u["status"] == "active":
                    self.event(now, "uplink change", d["name"], "%s now carries the traffic of %s." % (u["port"].upper(), d["name"]), "attention", d["id"])

    def tunnels(self, have, out, now):
        for ref, (name, _, live) in out.items():
            was = {p["key"]: p["state"] for p in have.get(ref, {}).get("live", {}).get("peers", [])}
            for p in live["peers"]:
                old = was.get(p["key"])
                if old and old != p["state"] and "unreachable" in (old, p["state"]):
                    down = p["state"] == "unreachable"
                    self.event(now, "vpn down" if down else "vpn up", name, "The VPN from %s to %s %s." % (name, p["name"], "does not work" if down else "works again"), "problem" if down else "information", have[ref]["id"])
            gone, here = have.get(ref, {}).get("live", {}).get("serial"), live["serial"]
            if gone and here and gone != here:             # another appliance of a pair answers for the network
                names = {k: d["name"] for k, d in self.db.by_ref("dev", gone=True).items() if k in (gone, here)}
                self.event(now, "failover", name, "%s has taken over from %s." % (names.get(here, here), names.get(gone, gone)), "attention", have[ref]["id"])

    # --- for the pages

    def usage(self, now):
        """How much of the API was used: {"day": requests, "limited", "waited", "hours": [[time, requests, refused]]}."""
        found = self.db.all("SELECT * FROM asked WHERE hour >= ? ORDER BY hour", now - DAY) if self.used() else []
        return {"day": sum(r["n"] for r in found), "bad": sum(r["bad"] for r in found), "limited": sum(r["limited"] for r in found), "waited": round(sum(r["waited"] for r in found)), "hours": [[r["hour"], r["n"], r["bad"]] for r in found]}

    def jobs(self):
        """What was read when, for the Health Center: one row for each kind of information."""
        out = {}
        for r in self.db.all("SELECT * FROM job WHERE scope NOT LIKE '%:all'") if self.used() else ():
            j = out.setdefault(r["name"], {"name": r["name"], "title": WORDS.get(r["name"], r["name"]), "worked": None, "failed": 0, "error": "", "refused": False, "places": 0, "got": 0, "state": "works"})
            j["places"] += 1
            j["got"] += r["got"] or 0
            if r["error"]:
                j.update(failed=j["failed"] + 1, error=r["error"], refused=j["refused"] or r["status"] in (401, 403), state=reason(r["status"]))
            if r["worked"]:
                j["worked"] = min(j["worked"] or r["worked"], r["worked"])
        return [out[k] for k in WORDS if k in out]

