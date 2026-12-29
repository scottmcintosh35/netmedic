"""The network ports of all assets of GLPI, with their IP addresses: read in long lists, and only read.

In GLPI, an IP address does not belong to an asset. It belongs to a network name, which belongs to a network port, which belongs to
the asset (IPAddress > NetworkName > NetworkPort). The new API does not tell the addresses of ports up to GLPI 12.0. The older one
(apirest.php, which GLPI 11 and 12 still have) puts all of that into its lists of assets, if one asks "with_networkports". So one
request brings the ports of many assets, and no GLPI agent is needed. If OAuth is the way in, this file opens the older API next to it.

What cannot be read is said in words, and what was known before stays: a failure never takes an address away.
"""
import time

from . import addresses, glpi_net
from .connections import Refused, patience, request, without
from .core import UserError
from .glpi_api import BUDGET, KINDS, Legacy, number, text

SIZE, FEW = 100, 40                                    # assets in one answer; in one request for named assets
TRIES, LONGEST = 3, 30                                 # so often is a question asked if GLPI does not answer; seconds that GLPI may ask to wait
LINKS = 100000                                         # rows of the VLANs of ports
RIGHT = "Give the profile of this user in GLPI the right to read \"Network equipment\" (Administration > Profiles > Assets). GLPI shows network ports only with it, also those of printers and phones"
TOKEN = "The addresses of network ports need the older API of GLPI besides OAuth. Turn it on at Setup > General > API, and enter the API token of the read-only user below"


class Cancelled(UserError):
    """Somebody has stopped it."""


class Ports(Legacy):
    """The older API, asked patiently. Every question here is a GET, so it can be asked again."""

    def __init__(self, s, stopped=lambda: False, wait=time.sleep):
        super().__init__(s)
        self.stopped, self.wait, self.requests = stopped, wait, 0

    def ask(self, url, **more):
        for left in reversed(range(TRIES)):
            if self.stopped():
                raise Cancelled("reading the network addresses was cancelled")
            self.requests += 1
            try:
                status, headers, answer = request(url, self.s["ca"], self.s["plain"], timeout=self.s.get("net_timeout") or 20, **more)
            except Refused:
                raise
            except UserError:
                if not left or more.get("method") not in (None, "GET"):
                    raise
                self.wait(TRIES - left)
                continue
            pause = patience(headers)
            if left and status in (429, 502, 503, 504) and (pause or 0) <= LONGEST:
                self.wait(pause if pause is not None else 2 * (TRIES - left))
                continue
            return status, headers, answer

    def named(self, kind, keys):
        """{number: row with its ports} of these assets. For a GLPI whose lists leave the ports out."""
        try:
            got = self.call("GET", "getMultipleItems", [q for n, k in enumerate(keys) for q in (("items[%d][itemtype]" % n, kind), ("items[%d][items_id]" % n, k))] + [("with_networkports", 1), ("get_hateoas", 0)])[0]
            out = {x["id"]: x for x in got if isinstance(x, dict) and "_networkports" in x and isinstance(x.get("id"), int)} if isinstance(got, list) else {}
        except Refused:
            out = {}
        for k in keys if not out else ():                  # one by one, as the last resort
            try:
                x = self.call("GET", "%s/%d" % (kind, k), [("with_networkports", 1), ("get_hateoas", 0)])[0]
            except Refused as e:
                if e.status in (401, 403):
                    raise
                continue
            if isinstance(x, dict) and x.get("id") == k:
                out[k] = x
        return out


def kinds(s):
    """The kinds of assets of GLPI in which the chosen categories are found."""
    return [k for k in s["kinds"] if k != "Monitor" and any(k in addresses.WHERE[g] for g in s["net_kinds"])]


def wanted(s):
    return bool(s["net_on"] and s["net_kinds"] and (s["net_ip"] or s["net_mac"]))


def fresh(info, s, now):
    """Were the ports read a short time ago, and without a problem? Then the next synchronization does not ask for them again."""
    old = (info or {}).get("addresses") or {}
    return bool(s["net_every"] and old.get("worked") and not old.get("problem") and old.get("setup") == setup(s) and 0 <= now - old["worked"] < s["net_every"] * 60 - 30)


def setup(s):
    """The settings that decide what is read."""
    return [sorted(s["net_kinds"]), sorted(s["kinds"]), s["net_ip"], s["net_mac"]]


def reduced(card, s):
    """A network card with only what the settings want to know."""
    return dict(card, ips=card["ips"] if s["net_ip"] else [], mac=card["mac"] if s["net_mac"] else "")


def look(s, stopped=lambda: False, progress=lambda *a: None, only=None, most=None, guard=None):
    """Read the ports. Returns {"cards": {ref: [card]}, "errors": {kind: words}, "seen": {kind: how many assets}, "denied", "vlans", "requests", "version", "user"}.
    only: {ref} of the assets that are used here. most: so many of each kind are enough, for a test. Raises UserError if the older API cannot be used at all."""
    out = {"cards": {}, "errors": {}, "seen": {}, "denied": False, "vlans": None}
    if not s["user_token"]:
        raise Refused(TOKEN, code="token")
    with Ports(s, stopped) as c:
        if guard:
            guard(c, s)
        todo, end = kinds(s), time.monotonic() + BUDGET * 4
        for n, kind in enumerate(todo):
            progress("Reading the ports of: %s" % dict(KINDS)[kind].lower(), n, len(todo))
            try:
                rows = c.pages(kind, more=[("with_networkports", 1)], size=min(SIZE, most or SIZE), **({"most": most} if most else {}))
                use = {k: x for k, x in rows.items() if not number(x.get("is_deleted")) and not number(x.get("is_template")) and (only is None or "%s:%d" % (kind, k) in only)}
                bare = [k for k, x in use.items() if "_networkports" not in x]
                for at in range(0, len(bare), FEW):
                    if time.monotonic() > end:
                        out["errors"][kind] = "GLPI took too long; %d assets were left for the next time" % (len(bare) - at)
                        break
                    use.update(c.named(kind, bare[at:at + FEW]))
            except Cancelled:
                raise
            except Refused as e:
                out["errors"][kind] = "This user may not read %s in GLPI" % dict(KINDS)[kind].lower() if e.status in (401, 403) else without(e, *c.secrets())
                continue
            except UserError as e:
                out["errors"][kind] = without(e, *c.secrets())
                continue
            out["seen"][kind], none = len(use), 0
            for k, x in use.items():
                got = c._ports(x.get("_networkports")) if "_networkports" in x else None
                if got is None:
                    none += 1
                    continue
                out["cards"]["%s:%d" % (kind, k)] = got
            if use and none == len(use):
                out["denied"] = True
                out["errors"].setdefault(kind, "This user may read %s, but not their network ports" % dict(KINDS)[kind].lower())
        if out["cards"] and not most:
            progress("Reading VLANs", len(todo), len(todo))
            out["vlans"] = vlans(c, out["cards"])
        places(out["cards"])
        out.update(requests=c.requests, version=c.version, user=c.user)
    return out


def vlans(c, cards):
    """Add the VLANs to the cards. Returns how many ports have one, or None if this user may not read them: that is only a pity."""
    try:
        rows = c.pages("NetworkPort_Vlan", most=LINKS, size=1000)
        names = c.pages("Vlan", most=LINKS, size=1000) if rows else {}
    except Cancelled:
        raise
    except UserError:
        return None
    by, n = {}, 0
    for x in rows.values():
        v = names.get(x.get("vlans_id")) or {}
        if v:
            by.setdefault(number(x.get("networkports_id")), []).append([number(v.get("tag")), text(v.get("name"), 60), bool(number(x.get("tagged")))])
    for card in (card for some in cards.values() for card in some if card.get("port") in by):
        card["vlans"], n = sorted(by[card["port"]])[:20], n + 1
    return n


def places(cards):
    """Which port of a switch is at the other end of a cable, as GLPI has it written down."""
    whose = {card["port"]: (ref, card["name"]) for ref, some in cards.items() for card in some if card.get("port")}
    for ref, some in cards.items():
        for card in some:
            far = whose.get(card.get("far"))
            if far and far[0].startswith("NetworkEquipment:") and far[0] != ref:
                card["at"] = list(far)


def supply(g, c, assets, before, now):
    """Add the ports to the assets, and say how it went: the "addresses" of the state of the connection. before: {ref: asset} of the last time; what cannot be read now is taken from there. Never raises because of GLPI."""
    s, start, by = g.set, time.monotonic(), {a["ref"]: a for a in assets}
    group = {ref: addresses.group(a) for ref, a in by.items()}
    want = {ref for ref in by if group[ref] in s["net_kinds"]}
    old = (g.state().get("info") or {}).get("addresses") or {}
    out = {"on": True, "way": "older API", "time": now, "worked": old.get("worked"), "problem": "", "help": "", "cause": "", "errors": {}, "ports": 0, "names": 0, "ips": 0, "vlans": old.get("vlans"), "requests": 0, "setup": setup(s), "kept": False, "cached": False}
    if c.word == "v1":                                     # the lists of the assets had the ports in them
        ports = "network ports" in c.hidden
        got = {ref: a["nics"] for ref, a in by.items()} if not ports else {}
        out["worked"] = old.get("worked") if ports else now
        if ports:
            out.update(cause="permission", problem="This user may read the assets, but not their network ports", help=RIGHT)
        places(got)
    elif not g.anew and fresh(g.state().get("info"), s, now):
        got = {ref: a["ports"] for ref, a in before.items() if "ports" in a}
        out.update({k: old.get(k) for k in ("time", "worked", "vlans", "version", "user")}, cached=True)
    else:
        got = {}
        try:
            seen = look(s, g.cancelled, g.tell, want, guard=g.guard)
            got = seen["cards"]
            out.update({k: seen[k] for k in ("errors", "vlans", "requests", "version", "user")})
            if seen["denied"]:
                out.update(cause="permission", problem="This user may read the assets, but not their network ports", help=RIGHT)
            elif seen["errors"]:
                out.update(cause="part", problem="The addresses of some kinds of assets could not be read: %s" % "; ".join("%s (%s)" % (dict(KINDS)[k].lower(), words) for k, words in seen["errors"].items()), help="Compare the rights of the user in GLPI with those in the administrator guide, then synchronize again.")
            else:
                out["worked"] = now
        except Cancelled as e:
            out.update(cause="cancelled", problem=str(e).capitalize(), help="The addresses of the last time stay.")
        except UserError as e:
            code = getattr(e, "code", "")
            out.update(cause="token" if code == "token" else "older", problem=str(e) if code == "token" else "The older API could not be used: " + without(e, *c.secrets()), help="" if code == "token" else "Check at Setup > General > API that the older API and the sign-in with a token are on, and that the token below belongs to the read-only user.")
    for ref in want:
        a = by[ref]
        cards = got.get(ref)
        if cards is None:                                  # not answered this time: what was known stays, and says so
            cards = (before.get(ref) or {}).get("ports")
            out["kept"] = out["kept"] or bool(cards)
        if cards is None:
            continue
        a["ports"] = cards = [reduced(card, s) for card in cards]
        out["ports"] += len(cards)
        out["names"] += sum(1 for card in cards if card["host"])
        out["ips"] += sum(len(card["ips"]) for card in cards)
        a["nics"] = glpi_net.merged(a["nics"], [card for card in cards if card["mac"] or card["ips"]]) if c.word != "v1" else cards
    out["seconds"] = round(time.monotonic() - start, 1)
    return out


def tried(s, guard=None):
    """[(works, words)] for Test Connection: can the addresses be read, and if not, what is missing?"""
    try:
        got = look(s, most=20, guard=guard)
    except UserError as e:
        return [(False, "Network addresses, with the older API: %s" % without(e, s["user_token"], s["app_token"]))]
    out = [(True, "Network addresses: the older API accepts the token%s" % (" of " + got["user"] if got["user"] else ""))]
    for kind, n in got["seen"].items():
        some = [card for ref, cards in got["cards"].items() if ref.startswith(kind + ":") for card in cards]
        if kind not in got["errors"]:
            out.append((True if any(card["ips"] for card in some) else None, "%s: %d looked at, with %d ports, %d hardware addresses and %d IP addresses%s" % (
                dict(KINDS)[kind], n, len(some), sum(1 for card in some if card["mac"]), sum(len(card["ips"]) for card in some), "" if any(card["ips"] for card in some) or not n else ". GLPI has no IP addresses at the ports of these")))
    out += [(False, "%s: %s" % (dict(KINDS)[kind], words)) for kind, words in got["errors"].items()]
    if got["denied"]:
        out.append((False, RIGHT))
    return out
