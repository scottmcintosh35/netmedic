"""Who is this client? Its name and where the name comes from, its manufacturer, and which assets of GLPI it may be.

Only the same hardware address, or a person, joins a client with an asset. A manufacturer, a location, an address or a kind of device is
never enough: then the asset is shown as a possible match with what speaks for it, and somebody decides."""
import re

from . import inventory, makers, matching, unify
from .core import UserError

NAMED = {"mine": "Entered in NetMedic", "device": "List of devices in NetMedic", "glpi": "GLPI", "meraki": "Cisco Meraki", "host": "The device itself (LLDP or CDP)", "maker": "Manufacturer of the network card", "mac": "Hardware address", "raw": "Number at Cisco Meraki"}
SURE = {"confirmed": "Confirmed", "high": "High", "medium": "Medium", "low": "Low"}
GUESS = {"printer": ("canon", "brother", "xerox", "kyocera", "lexmark", "ricoh", "seiko", "zebra", "konica", "sharp", "oki", "toshiba"), "phone": ("yealink", "polycom", "grandstream", "snom", "mitel", "avaya", "gigaset"), "camera": ("axis", "hangzhou", "zhejiang", "hanwha", "mobotix", "avigilon"), "workstation": ("dell", "lenovo", "asustek", "intel", "liteon", "azurewave", "microsoft")}
KIND = {"printer": "printer or copier", "phone": "desk phone", "camera": "camera", "workstation": "computer"}
MOST = 8


def first(words):
    """The first word of a company, which is the same however the rest is written."""
    return re.sub(r"[^a-z0-9]", "", (words or "").lower().split(" ")[0]) if words else ""


def guess(mac, maker=""):
    """What kind of device it may be, only from the manufacturer: (category, words) or ("", "")."""
    m = first(makers.name(mac) or maker)
    kind = next((k for k, names in GUESS.items() if m in names), "")
    return kind, "Possibly a %s, because of the manufacturer" % KIND[kind] if kind else ""


def near(a, b):
    """Two addresses of one manufacturer right beside each other are often the cable and the wireless card of one device."""
    a, b = makers.clean(a), makers.clean(b)
    return bool(a and b) and a != b and a[:6] == b[:6] and abs(int(a, 16) - int(b, 16)) <= 4


class Who:
    def __init__(self, view):
        self.v, self.db = view, view.db
        self.links = view.x.links
        self.glpi = self.links.services.get("glpi")
        self.known = {}

    def once(self, key, make):
        return self.v.once(("who", key), make)

    def assets(self):
        return self.once("assets", lambda: matching.Assets(self.glpi.assets() if self.glpi and self.glpi.on else {}))

    def joined(self):
        """{ref of GLPI: device}"""
        return self.once("joined", lambda: unify.linked(self.links, "glpi")[0])

    def said(self, kind):
        """What people have decided: {hardware address: value}."""
        return self.once(("said", kind), lambda: {k: r["value"] for k, r in self.db.remarks(kind, self.v.now).items()} if self.db else {})

    def asset(self, mac):
        """The asset that this hardware address belongs to for certain: (ref, how) or (None, "")."""
        a, chosen = self.assets(), self.said("asset").get(mac)
        if chosen in a.all:
            return chosen, "chosen by a person"
        refs = a.hard.get(mac, set())
        if len(refs) == 1:
            ref = next(iter(refs))
            if "%s %s" % (mac, ref) not in self.said("notasset"):
                return ref, "same hardware address"
        return None, ""

    def device(self, mac):
        """The device of NetMedic: with this address, or with another network card of the same asset."""
        d = self.v.own().get(mac)
        if d:
            return d
        ref, _ = self.asset(mac)
        n = ref and self.joined().get(ref)
        return self.once("devices", lambda: {d["id"]: d for d in self.v.own_rows()}).get(n) if n else None

    def name(self, mac, said="", ref="", heard=""):
        """{"name", "from", "raw"}: the best name there is, and who says so. said: the description at Meraki; heard: what the device calls itself."""
        key = (mac, said, heard)
        got = self.known.get(key)
        if got is None:
            got = self.known[key] = self._name(mac, said, ref, heard)
        return got

    def _name(self, mac, said, ref, heard):
        raw = [x for x in dict.fromkeys((said, ref)) if x and x != mac and not makers.telling(x)]
        say = lambda name, how: {"name": name, "from": how, "from_text": NAMED[how], "raw": raw}          # noqa: E731
        mine = self.said("name").get(mac)
        if mine:
            return say(mine, "mine")
        d = self.v.own().get(mac) or self.device(mac)
        if d and makers.telling(d["name"]):
            return say(d["name"], "device")
        a, _ = self.asset(mac)
        if a and self.assets().all[a]["name"]:
            return say(self.assets().all[a]["name"], "glpi")
        if makers.telling(said):
            return say(said, "meraki")
        if makers.telling(heard):
            return say(heard, "host")
        maker = makers.name(mac)
        if maker:
            kind = guess(mac)[0]
            return say("%s %s (%s)" % (maker, KIND[kind].split(" ")[0] if kind else "device", mac[-5:]), "maker")
        return say(mac, "mac") if mac else say(ref or "Not known", "raw")

    def possible(self, mac, name="", ip="", place="", kind=""):
        """[{"ref", "name", "sure", "score", "why", "no", ...}]: assets that this may be, the best first. place: where it is or tries to connect."""
        a, refused, found = self.assets(), self.said("notasset"), []
        sure, how = self.asset(mac)
        maker, short = first(makers.name(mac)), matching.host(name)[0] if makers.telling(name) else ""
        kind = kind or guess(mac)[0]
        for ref, x in a.all.items():
            if "%s %s" % (mac, ref) in refused and ref != sure:
                continue
            why, no, score = [], [], 0
            macs = {n["mac"] for n in x["nics"] if n["mac"]}
            if ref == sure:
                why.append("Chosen by a person" if "person" in how else "Same hardware address")
                score = 100
            else:
                if mac in macs:
                    why.append("GLPI knows this hardware address, but more than one asset has it, or it is a made-up one")
                    score += 45
                if any(near(mac, m) for m in macs):
                    why.append("Its hardware address is right beside one of this asset. Often these are the cable and the wireless card of one device")
                    score += 40
                if short and short in {h for h, _ in a.hosts(x)}:
                    why.append("Same name: %s" % short)
                    score += 50 if matching.telling(short) else 15
                if maker and len(maker) > 1 and maker == first(x["maker"]):
                    why.append("Same manufacturer: %s" % x["maker"])
                    score += 20
                if ip and any(ip in n["ips"] for n in x["nics"]):
                    why.append("GLPI last saw it at %s, but addresses change" % ip)
                    score += 15
                if place and x["location"] and (place.lower() in x["location"].lower() or x["location"].lower() in place.lower()):
                    why.append("Same location: %s" % x["location"])
                    score += 15
                theirs = inventory.kind_of(x)
                if kind and theirs == kind:
                    why.append("Same kind of device")
                    score += 5
                if len(why) < 2 and score < 40:            # one hint alone means nothing
                    continue
                if macs - {mac} and not any(near(mac, m) for m in macs):
                    no.append("GLPI knows other hardware addresses for it: %s" % ", ".join(sorted(macs)[:3]))
                    score -= 10
                elif not macs:
                    no.append("GLPI has no network card for it. It may be recorded as connected with USB, or not completely")
            if score >= 30:
                level = "confirmed" if ref == sure else "high" if score >= 70 else "medium" if score >= 45 else "low"
                found.append({"ref": ref, "name": x["name"], "maker": x["maker"], "model": x["model"], "serial": x["serial"], "location": x["location"], "department": x.get("department", ""), "kind": inventory.kind_of(x), "sure": level, "sure_text": SURE[level], "score": score, "why": why, "no": no, "device": self.joined().get(ref), "url": self.glpi.link(ref)})
        return sorted(found, key=lambda m: (-m["score"], m["name"].lower()))[:MOST]

    def decide(self, mac, what, who, body):
        """name: a name for this client; asset: it is this asset, or it is not; note: something worth to know."""
        now = self.v.now
        if what == "note":
            words = str(body.get("text") or "").strip()
            if not words or set(body) - {"text"}:
                raise UserError("write something first")
            self.db.say("client", mac, who, now, words)
        elif what == "name":
            name = " ".join(str(body.get("name") or "").split())[:80]
            if set(body) - {"name"}:
                raise UserError("bad request")
            self.db.decide("name", mac, "named" if name else "name removed", who, now, value=name, text=name, drop=not name)
        elif what == "asset":
            ref, yes = str(body.get("ref") or ""), body.get("yes")
            if set(body) - {"ref", "yes"} or ref not in self.assets().all or not isinstance(yes, bool):
                raise UserError("this asset does not exist in GLPI any more")
            name = self.assets().all[ref]["name"]
            if yes:
                self.db.decide("asset", mac, "it is this asset", who, now, value=ref, text=name)
                self.db.write(("DELETE FROM remark WHERE kind = 'notasset' AND ref = ?", ("%s %s" % (mac, ref),)))
            else:
                if self.said("asset").get(mac) == ref:
                    self.db.write(("DELETE FROM remark WHERE kind = 'asset' AND ref = ?", (mac,)))
                self.db.write(("INSERT OR REPLACE INTO remark (kind, ref, value, who, time) VALUES ('notasset', ?, '', ?, ?)", ("%s %s" % (mac, ref), who, now)), ("INSERT INTO word (time, who, kind, ref, what, text) VALUES (?, ?, 'asset', ?, 'it is not this asset', ?)", (now, who, mac, name)))
        else:
            raise UserError("bad request")
        self.v.kept.clear()
        self.known.clear()
