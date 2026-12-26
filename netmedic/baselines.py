"""Known good baselines: how the network looked and how fast it was while it worked, and what is different now.

A baseline is one file in the folder "baselines" of the data folder, readable only for its owner. It holds the same
configuration as `netmedic snapshot`, a few measurements, and which saved services answered. Deleting the monitoring
history does not touch it.
"""
import ipaddress
import json
import os
import re
import secrets
import time
from concurrent.futures import ThreadPoolExecutor

from . import cmd_history, monitoring, profiles, settings
from .core import UserError

MAX = 30
VIRTUAL = re.compile(r"^(veth|br-[0-9a-f]{12}$|docker|cali|cni|flannel|cilium|lxc|vnet|tap|fwbr|fwpr|fwln|virbr|podman)")
RANK = {"problem": 0, "attention": 1, "info": 2}
MEASURED = {"gateway_ms": ("The router answers more slowly", "Everything on this network may feel slower. Wi-Fi, a busy router or a bad cable are the usual reasons.", 10),
            "internet_ms": ("The internet connection answers more slowly", "Pages and programs react later. The line may be busy, or the provider uses another way.", 20),
            "dns_ms": ("Name lookup takes longer", "Websites need a moment longer before they begin to open.", 50)}


# --- measuring and saving ---------------------------------------------------------------------------------

def measure(folder):
    """One short test of every part, at the same time: {"parts": {...}, "services": {id: {"name", "ok", "ms"}}}."""
    s, services = settings.current(), profiles.load(folder)
    parts = ["gateway"] + ([] if s["offline"] else ["internet", "dns"])

    def one(job):
        try:
            return monitoring.CHECKS[job]() if job in monitoring.CHECKS else monitoring.check_service(services[job])
        except (OSError, UserError, ValueError) as e:
            return {"ok": False, "words": str(e), "ms": None, "loss": None, "jitter": None, "skip": False}
    jobs = parts + list(services)
    with ThreadPoolExecutor(12) as pool:
        done = dict(zip(jobs, pool.map(one, jobs)))
    keep = lambda r: {k: r[k] for k in ("ok", "ms", "loss", "jitter", "skip")}
    return {"parts": {k: keep(done[k]) for k in parts}, "services": {k: dict(keep(done[k]), name=services[k]["name"]) for k in services}}


def troubles(measured):
    """What speaks against calling this network healthy."""
    s, out = settings.current(), []
    for key, r in measured["parts"].items():
        if r["ok"] is False:
            out.append(monitoring.plain("down", key, "")[0])
        elif (r["loss"] or 0) >= s["loss_bad_percent"]:
            out.append("Data is lost on the way to the %s" % {"gateway": "router"}.get(key, key))
    return out + ["%s does not answer" % r["name"] for r in measured["services"].values() if r["ok"] is False]


class Baselines:
    def __init__(self, data):
        self.data, self.folder = data, os.path.join(data, "baselines")

    def _read(self, key):
        try:
            if not re.match(r"^[0-9a-f]{12}$", key):
                raise ValueError
            with open(os.path.join(self.folder, key + ".json"), encoding="utf-8") as f:
                b = json.load(f)
            if b["id"] != key or not isinstance(b["config"], dict) or not isinstance(b["measured"], dict) or not isinstance(b["created"], (int, float)):
                raise ValueError
            return b
        except FileNotFoundError:
            raise UserError("that baseline no longer exists")
        except (OSError, ValueError, KeyError, TypeError):
            raise UserError("that baseline cannot be read")

    def list(self):
        """Newest first, without the configuration. Damaged files are left out."""
        out = []
        for name in os.listdir(self.folder) if os.path.isdir(self.folder) else ():
            if name.endswith(".json"):
                try:
                    b = self._read(name[:-5])
                    out.append({k: b.get(k) for k in ("id", "name", "created", "author", "healthy", "problems")})
                except UserError:
                    pass
        return sorted(out, key=lambda b: -b["created"])

    def latest(self):
        """The last one that was saved while everything worked."""
        return next((b for b in self.list() if b["healthy"]), None)

    def save(self, name, author, anyway=False):
        """Save the present network. If it is not healthy, only with `anyway`; it is then not used as the last good one."""
        if not isinstance(name, str) or len(name) > 60 or re.search(r"[\x00-\x1f\x7f]", name):
            raise UserError("the name must be one line of at most 60 characters")
        if len(self.list()) >= MAX:
            raise UserError("there are already %d baselines; delete one first" % MAX)
        measured = measure(self.data)
        found = troubles(measured)
        if found and not anyway:
            return None, found
        b = {"id": secrets.token_hex(6), "name": name.strip() or "Known good", "created": time.time(), "author": author, "healthy": not found, "problems": found, "config": cmd_history.take_snapshot(), "measured": measured}
        os.makedirs(self.folder, mode=0o700, exist_ok=True)
        settings.write_json(os.path.join(self.folder, b["id"] + ".json"), b)
        return b, found

    def delete(self, key):
        self._read(key)
        os.unlink(os.path.join(self.folder, key + ".json"))

    def changes(self, key=None):
        """What is different now from this baseline, or from the last healthy one."""
        first = key or (self.latest() or {}).get("id")
        if not first:
            raise UserError("There is no known good baseline yet. Save one while the network works.")
        b = self._read(first)
        with ThreadPoolExecutor(1) as pool:
            now = pool.submit(measure, self.data)
            config = cmd_history.take_snapshot()
            measured = now.result()
        found = explain(cmd_history.compare(b["config"], config)) + compare_measured(b["measured"], measured)
        found.sort(key=lambda c: RANK[c["severity"]])
        notes = []
        if b["config"].get("host") != config["host"]:
            notes.append("The baseline comes from a server with another name.")
        if b["config"].get("root") != config["root"]:
            notes.append("NetMedic had other permissions then, so the firewall and the programs that accept connections were not compared.")
        worst = found[0]["severity"] if found else "healthy"
        weighty = [c for c in found if c["severity"] != "info"]
        broken = troubles(measured)
        head = ("Nothing has changed" if not found else "Nothing important has changed") if not weighty else "%d important change%s" % (len(weighty), "" if len(weighty) == 1 else "s")
        text = ("The network looks like it did when this baseline was saved." if not broken else "The network is set up as it was, but it does not work properly now. The reason is probably outside this server.") if not weighty else \
            "Look at the first one first: it is the most likely reason if something stopped working." if broken else "The network works. If one of these changes was not planned, find out who made it."
        return {"baseline": {k: b.get(k) for k in ("id", "name", "created", "author", "healthy", "problems")}, "time": time.time(), "status": {"info": "healthy"}.get(worst, worst), "headline": head, "text": text, "changes": found, "notes": notes, "working": not broken, "broken": broken}


# --- explaining ---------------------------------------------------------------------------------------------

def _change(severity, title, text, detail="", what=""):
    return {"severity": severity, "title": title, "text": text, "detail": detail, "what": what}


def _arrow(c):
    show = lambda v: "none" if v in (None, "") else "yes" if v is True else "no" if v is False else str(v)
    return "%s: %s → %s" % (c["item"], show(c["old"]), show(c["new"])) if c["change"] == "changed" else "%s: %s%s" % ("new" if c["change"] == "added" else "gone", c["item"], " (%s)" % (c["new"] or c["old"]) if isinstance(c["new"] or c["old"], str) and (c["new"] or c["old"]) != "present" else "")


def _interface(c):
    name, _, field = c["item"].rpartition(" ") if c["change"] == "changed" else (c["item"], "", "")
    old, new = c["old"], c["new"]
    if c["change"] == "removed":
        return _change("problem", "The network connection %s is gone" % name, "The adapter was removed, renamed, or its driver no longer works.")
    if c["change"] == "added":
        return _change("info", "There is a new network connection: %s" % name, "An adapter, a VPN or a virtual network was added.")
    if field == "carrier":
        return _change("problem", "%s has no connection any more" % name, "The cable is unplugged or broken, the other end is off, or the Wi-Fi is out of reach.") if old and not new else _change("info", "%s is connected now" % name, "It had no connection when the baseline was saved.")
    if field == "up":
        return _change("problem", "%s was turned off" % name, "Somebody or some program disabled this network connection.") if old and not new else _change("info", "%s was turned on" % name, "It was off when the baseline was saved.")
    if field == "speed":
        if isinstance(old, int) and isinstance(new, int):
            return _change("attention", "%s has become slower: %d instead of %d Mbit/s" % (name, new, old), "Often a damaged cable or plug, or another port on the switch.") if new < old else _change("info", "%s has become faster: %d instead of %d Mbit/s" % (name, new, old), "It is connected to a faster port now.")
        return None                                        # unknown while the cable is out, which has its own line
    if field == "duplex":
        return _change("attention", "%s can no longer send and receive at the same time" % name, "The two ends of the cable did not agree. This causes errors and slow transfers.") if new == "half" else None
    if field == "mtu":
        return _change("attention", "The largest packet size of %s was changed" % name, "If it does not fit the rest of the way, small requests work but large transfers hang.")
    if field == "mac":
        return _change("attention", "%s has another hardware address" % name, "The adapter was replaced, or the virtual machine was made anew. An address reserved for it in the router may no longer apply.")
    return _change("attention", "%s was connected differently" % name, "It was added to, or taken out of, a bridge or a group of connections.")


def _addresses(cs):
    """Address changes of each interface, with old and new put together."""
    out, by = [], {}
    for c in cs:
        iface, _, net = c["item"].partition(" ")
        by.setdefault((iface, ":" in net), {"added": [], "removed": []})[c["change"]].append(net)
    for (iface, six), x in by.items():
        gone, new = x["removed"], x["added"]
        detail = "%s: %s → %s" % (iface, ", ".join(gone) or "none", ", ".join(new) or "none")
        net = lambda a: str(ipaddress.ip_interface(a.split("/")[0] + "/64").network)
        if six and gone and new and {net(a) for a in gone} == {net(a) for a in new}:
            out.append(_change("info", "%s has a new IPv6 address in the same network" % iface, "This is normal: such addresses change by themselves for privacy.", detail))
        elif gone and new:
            out.append(_change("attention", "The network address of %s changed" % iface, "Other computers, and rules in a firewall, may still use the old address.", detail))
        elif gone:
            out.append(_change("attention" if six else "problem", "%s lost %s" % (iface, "an IPv6 address" if six else "a network address"), "The router may no longer hand out addresses, or the setting was removed.", detail))
        else:
            out.append(_change("info", "%s has an additional network address" % iface, "An address was added since the baseline.", detail))
    return out


def _routes(cs):
    out, first = [], [c for c in cs if c["item"].startswith("default ")]
    if first:
        detail = "; ".join(_arrow(c) for c in first)
        gone, there = [c for c in first if c["change"] == "removed"], [c for c in first if c["change"] != "removed"]
        out.append(_change("problem", "The way to the internet is gone", "The server no longer knows a router for traffic to other networks (no default route).", detail) if gone and not there else
                   _change("attention", "Traffic leaves through another router or connection", "The default route is different. That is right after a planned change of the router or line, and a common reason for trouble otherwise.", detail))
    other = [c for c in cs if c not in first]
    if any(c["change"] == "removed" for c in other):
        out.append(_change("attention", "Known ways to other networks are missing", "Systems in those networks may not be reachable. If an address or a connection changed as well, this follows from it.", "; ".join(_arrow(c) for c in other)))
    elif other:
        out.append(_change("info", "Ways to other networks were added or changed", "Usually because of a VPN, a new address or a container network.", "; ".join(_arrow(c) for c in other)))
    return out


def explain(changes):
    """Technical differences, as found by `netmedic diff`, in plain words."""
    out, groups, virtual = [], {}, 0
    for c in changes:
        device = c["item"].split(" ")[0] if c["what"] in ("interface", "address") else (re.search(r"dev (\S+)", str(c["new"] or c["old"])) or [None, ""])[1] if c["what"] == "route" else ""
        if VIRTUAL.match(device or ""):
            virtual += 1
        else:
            groups.setdefault(c["what"], []).append(c)
    get = lambda name: groups.get(name, [])
    details = lambda cs: "; ".join(_arrow(c) for c in cs)
    for c in get("interface"):
        x = _interface(c)
        if x:
            out.append(dict(x, detail=_arrow(c) if c["change"] == "changed" else ""))
    out += _addresses(get("address")) + _routes(get("route"))
    if get("gateway MAC"):
        real = [c for c in get("gateway MAC") if c["change"] == "changed"]
        if real:
            out.append(_change("attention", "Another device answers as the router", "The router was replaced, a second one took over, or some device pretends to be it. If nobody changed the router, have this checked.", details(real)))
    if get("nameserver"):
        out.append(_change("attention", "Names are looked up by other servers", "The list of DNS servers is different. If websites or internal names stopped working, look here first.", details(get("nameserver"))))
    if get("search domain"):
        out.append(_change("info", "Short names are completed differently", "The search domains changed. A name without dots may now lead somewhere else, or nowhere.", details(get("search domain"))))
    listening = get("listening")
    if any(c["change"] == "removed" for c in listening):
        gone = [c for c in listening if c["change"] == "removed"]
        out.append(_change("attention", "%s on this server no longer accept%s connections" % ("A program" if len(gone) == 1 else "%d programs" % len(gone), "s" if len(gone) == 1 else ""), "It was stopped, removed, or moved to another port.", details(gone)))
    if any(c["change"] != "removed" for c in listening):
        new = [c for c in listening if c["change"] != "removed"]
        out.append(_change("info", "%s on this server accept%s connections that did not before" % ("A program" if len(new) == 1 else "%d programs" % len(new), "s" if len(new) == 1 else ""), "Normal after installing or updating something. If nobody did, have it checked.", details(new)))
    for what, severity, title, text in (("firewall", "attention", "The firewall rules are different", "New rules may block connections that worked before. Container programs also change them by themselves."),
                                        ("sysctl", "attention", "Network settings of the system were changed", "Settings of the Linux kernel that decide how traffic is handled are different."),
                                        ("hosts file", "attention", "The local list of names was changed", "The file /etc/hosts decides about some names before any DNS server is asked."),
                                        ("rule", "attention", "The rules that choose a way for traffic were changed", "Usually by a VPN or a second internet connection. Some traffic may take another way now.")):
        if get(what):
            out.append(_change(severity, title, text, "" if what == "firewall" else details(get(what))))
    if virtual:
        out.append(_change("info", "Networks of containers or virtual machines changed", "This is normal whenever one of them is started or stopped.", "%d differences" % virtual))
    for c in out:
        c["detail"] = c["detail"][:1200]
    return sorted(out, key=lambda c: RANK[c["severity"]])


def compare_measured(old, new):
    out, a, b = [], old.get("parts", {}), new["parts"]
    for key in b:
        x, y = a.get(key), b[key]
        if not x or x["skip"] or y["skip"]:
            continue
        if x["ok"] and y["ok"] is False:
            out.append(_change("problem", *monitoring.plain("down", key, "") + ("It worked when the baseline was saved.",)))
            continue
        if x["ok"] is False and y["ok"]:
            out.append(_change("info", "%s works again" % {"gateway": "The router", "internet": "The internet connection", "dns": "Name lookup"}[key], "It did not work when the baseline was saved."))
        if key + "_ms" in MEASURED and x["ms"] is not None and y["ms"] is not None:
            title, text, least = MEASURED[key + "_ms"]
            if y["ms"] > 2 * x["ms"] and y["ms"] - x["ms"] >= least:
                out.append(_change("attention", title, text, "%.1f ms → %.1f ms" % (x["ms"], y["ms"])))
        if x["loss"] is not None and y["loss"] is not None and y["ok"] and y["loss"] - x["loss"] >= 10:
            out.append(_change("attention", "More data is lost on the way to the %s" % {"gateway": "router"}.get(key, key), "Calls break up and downloads stall when data is lost. Repeat the comparison: a single test can be bad luck.", "%.0f%% → %.0f%% lost" % (x["loss"], y["loss"])))
    for key, y in new["services"].items():
        x = old.get("services", {}).get(key)
        if x and x["ok"] and y["ok"] is False:
            out.append(_change("problem", "%s no longer answers" % y["name"], "It worked when the baseline was saved."))
        elif x and x["ok"] is False and y["ok"]:
            out.append(_change("info", "%s works again" % y["name"], "It did not answer when the baseline was saved."))
    return out
