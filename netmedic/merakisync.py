"""How the synchronization with Cisco Meraki is: which state it is in, how far it is, what it has done, and what the API key may read.

A state is only called a failure if it is one. That the first reading is not finished, or that one kind of information is not
available, says nothing about the connection itself.
"""
import threading
import time

from .merakiread import CONFIGS, JOBS, MUST, WORDS, reason

# state: (healthy, attention, problem, untested; words; what it means)
STATES = {
    "off": ("untested", "Turned off", "NetMedic does not read Cisco Meraki."),
    "damaged": ("problem", "Settings damaged", "The settings cannot be read. Save them again."),
    "connecting": ("untested", "Connecting", "The connection was made. The first synchronization begins in a moment."),
    "initial": ("untested", "Initial synchronization", "NetMedic reads everything for the first time. The pages fill up as it goes on."),
    "synchronizing": ("healthy", "Synchronizing", "What is shown stays until the new values are complete."),
    "connected": ("healthy", "Connected", "Everything that was asked for has been read."),
    "warnings": ("attention", "Connected with warnings", "The connection works. Some information is not available to this API key or for this organization."),
    "partial": ("attention", "Partially synchronized", "The connection works. Some information could not be read this time; NetMedic tries again by itself."),
    "cached": ("attention", "Using cached information", "Cisco Meraki cannot be read at the moment. What you see was read before."),
    "refused": ("problem", "Authentication failed", "Cisco Meraki does not accept the API key. What was read before is still shown."),
    "disconnected": ("problem", "Disconnected", "Cisco Meraki cannot be reached, and nothing has been read yet.")}
BROKEN = ("cached", "refused", "disconnected")             # only these mean that nothing can be read
RESULTS = {"good": "Complete", "warnings": "Complete, with warnings", "partial": "Partial", "failed": "Failed", "stopped": "Stopped"}

# kind of information: (address, what is missing without it)
ABOUT = {"changelog": ("/organizations/{id}/configurationChanges", "Who has changed what in the dashboard, and when."), "configs": ("/networks/{id}/appliance/firewall/l3FirewallRules and about 40 others", "Copies of the settings, to see what was changed."),
         "networks": ("/organizations/{id}/networks", "Without it, nothing can be read."), "devices": ("/organizations/{id}/devices", "Without it, there are no devices."), "status": ("/organizations/{id}/devices/availabilities", "Without it, nobody knows which devices are online."),
         "addresses": ("/organizations/{id}/devices/uplinks/addresses/byDevice", "Management and public addresses."), "ports": ("/organizations/{id}/switch/ports/bySwitch", "Names, VLANs and settings of the ports."), "portstatus": ("/organizations/{id}/switch/ports/statuses/bySwitch", "Link, speed and errors of the ports."),
         "portuse": ("/organizations/{id}/switch/ports/usage/history/byDevice/byInterval", "Traffic and power of the ports."), "neighbours": ("/organizations/{id}/switch/ports/topology/discovery/byDevice", "What is connected to a port, by LLDP and CDP."), "stacks": ("/networks/{id}/switch/stacks", "Which switches form a stack."),
         "links": ("/networks/{id}/topology/linkLayer", "Connections between the devices."), "uplinks": ("/organizations/{id}/appliance/uplink/statuses", "State and addresses of the internet uplinks."), "quality": ("/organizations/{id}/devices/uplinksLossAndLatency", "Delay and losses of the internet uplinks."),
         "usage": ("/organizations/{id}/appliance/uplinks/usage/byNetwork", "Traffic of the internet uplinks."), "vpn": ("/organizations/{id}/appliance/vpn/statuses", "State of the VPN connections."), "radio": ("/organizations/{id}/wireless/ssids/statuses/byDevice", "Wireless networks, bands and channels."),
         "wireless": ("/organizations/{id}/wireless/clients/overview/byDevice", "Number of clients of each access point."), "channels": ("/organizations/{id}/wireless/devices/channelUtilization/byDevice", "How busy the channels are."), "cables": ("/organizations/{id}/wireless/devices/ethernet/statuses", "Speed and power of the cables of access points."),
         "success": ("/networks/{id}/wireless/devices/connectionStats", "How many tries to connect worked."), "delays": ("/networks/{id}/wireless/devices/latencyStats", "Wireless delay."), "clients": ("/networks/{id}/clients", "What is connected to the network."), "alerts": ("/organizations/{id}/assurance/alerts", "What Cisco Meraki itself finds wrong."),
         "firmware": ("/organizations/{id}/firmware/upgrades", "Planned and finished updates."), "licences": ("/organizations/{id}/licenses/overview and others, by licensing model", "Until when the licenses are valid."), "vlans": ("/networks/{id}/appliance/vlans", "Names and subnets of the VLANs."),
         "spare": ("/networks/{id}/appliance/warmSpare", "Which appliance is configured as primary, which as spare, and their virtual addresses."), "lan": ("/networks/{id}/appliance/singleLan", "Address of the appliance in a network without VLANs."), "alertlog": ("/organizations/{id}/assurance/alerts?resolved=true", "Alerts that are over, or were dismissed in the dashboard."),
         "failures": ("/networks/{id}/wireless/failedConnections", "Which devices could not connect, and why."), "packets": ("/devices/{serial}/switch/ports/statuses/packets", "CRC errors, collisions and fragments of the ports."), "signals": ("/networks/{id}/wireless/signalQualityHistory", "Signal of wireless clients.")}
# what became of a kind of information: (level, words)
ABLE = {"works": ("healthy", "Available"), "empty": ("healthy", "Available, no entries"), "waiting": ("untested", "Not read yet"), "off": ("untested", "Turned off in the settings"), "none": ("untested", "Not needed: there are no such devices"), "denied": ("attention", "Not permitted"),
        "unsupported": ("untested", "Not supported here"), "limited": ("attention", "Rate limit reached"), "failed": ("attention", "Failed, tried again")}


def explain(state, name, error=""):
    """What to do about a kind of information that is not available."""
    if state == "denied":
        if name == "licences":
            return "Cisco Meraki does not show the licenses to this API key. Reading access to the whole organization is needed for them, not only to single networks. If the account already has it, Cisco Meraki may withhold them from this kind of access; NetMedic cannot tell which. Everything else works without them, and full rights are not needed. The licenses are in the dashboard under Organization, License info."
        return "The account of this API key needs reading access (Read-only) to the whole organization. Full rights are not needed."
    if state == "unsupported":
        if name == "licences":
            return "The licensing model of this organization does not offer this information through the API."
        return "Cisco Meraki does not offer this for this organization or network, for example because the function is not turned on or the devices are too old. Nothing has to be done."
    if state == "limited":
        return "Too many requests came from all programs of this organization together. NetMedic waits as long as Cisco Meraki says, and goes on by itself."
    if state == "failed":
        return "NetMedic tries again at the next synchronization."
    return ""


class Progress:
    """One synchronization while it runs, and its log."""

    def __init__(self, first):
        self.lock, self.start, self.first = threading.Lock(), time.time(), first
        self.name, self.place, self.org, self.orgs, self.done, self.total, self.failed, self.lines = "", "", 0, 1, 0, 0, 0, []

    def plan(self, org, orgs, total):
        with self.lock:
            self.org, self.orgs, self.done, self.total = org, max(1, orgs), 0, total

    def begin(self, name, place):
        with self.lock:
            self.name, self.place = name, place

    def end(self, state, name, place, seconds, now, got=None, words=""):
        """state: "good", or one of ABLE."""
        with self.lock:
            self.done += 1
            self.failed += state != "good"
            self.lines.append((now, state, name, place[:120], got, round(seconds, 2), str(words)[:300]))

    def view(self, now):
        with self.lock:
            share = (self.org + (min(1.0, self.done / self.total) if self.total else 0)) / self.orgs
            return {"operation": WORDS.get(self.name, self.name) or "Organizations", "place": self.place, "percent": min(99, int(100 * share)), "since": self.start, "seconds": round(max(0, now - self.start)), "first": self.first}


def close(db, p, now, asked, error=None, status=0, stopped=False):
    """The synchronization is over: write its log down. Returns the number of it."""
    bad = {line[1] for line in p.lines} - {"good"}
    result = "failed" if error else "stopped" if stopped else "partial" if bad & {"failed", "limited"} else "warnings" if bad else "good"
    with db.lock:
        n = (db.one("SELECT max(id) AS n FROM sync")["n"] or 0) + 1
        db.write(("INSERT INTO sync VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (n, p.start, max(now, p.start), result, status, str(error or "")[:300], sum(line[1] == "good" for line in p.lines), p.failed, asked, int(p.first))),
                 *[("INSERT INTO line VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (n, i) + line) for i, line in enumerate(p.lines)])
    return n


def standing(x, now):
    """The state of the connection, in the words for people: {"key", "status", "text", "about", "progress", "worked", "tried", "next", "error", "missing": [...], "wait"}."""
    r = (x.links.used() and x.links.db.one("SELECT * FROM service WHERE name = ?", x.name)) or {}
    run, there = x.running, x.used() and bool(x.db.one("SELECT 1 AS x FROM part WHERE kind = 'org' AND gone IS NULL"))
    worked, error = r.get("worked"), r.get("error")
    last = x.db.one("SELECT * FROM sync ORDER BY id DESC LIMIT 1") if x.used() else None
    jobs = [j for j in x.jobs() if j["failed"]] if there and x.on else []
    late = bool(worked and now - worked > 3 * x.every() + 600)
    refused = bool(error and (last and last["result"] == "failed" and last["status"] == 401 or "does not accept the api key" in error.lower()))
    if x.damaged:
        key = "damaged"
    elif not x.on:
        key = "off"
    elif x.busy and not refused:                           # after a refusal, only a synchronization that has worked says something else
        key = "synchronizing" if worked else "initial" if run and there else "connecting"
    elif error:
        key = "refused" if refused else "cached" if there else "disconnected"
    elif not worked:
        key = "connecting"
    elif late:
        key = "cached"
    else:
        key = "partial" if last and last["result"] == "partial" else "warnings" if jobs or last and last["result"] == "warnings" else "connected"
    status, words, about = STATES[key]
    if key == "cached" and late:                           # one that failed is no reason to worry; when nothing was read for a long time, it is
        status = "problem"
    if key == "cached" and not error:
        about = "The last synchronization is longer ago than it should be. What you see was read then."
    return {"key": key, "status": status, "text": words, "about": about, "broken": key in BROKEN, "progress": run.view(now) if run and x.busy else None, "worked": worked, "tried": r.get("tried"), "next": None if x.busy or not x.on else r.get("next") or now, "error": error or "", "wait": round(x.budget.ahead()) if x.budget.ahead() > 3 else 0,
            "missing": [{"name": j["name"], "title": j["title"], "state": j["state"], "text": ABLE[j["state"]][1], "help": explain(j["state"], j["name"])} for j in jobs], "every": x.every()}


def log(x, now):
    """The last synchronizations, with what each of them has done."""
    if not x.used():
        return []
    rows = x.db.all("SELECT * FROM sync ORDER BY id DESC LIMIT 20")
    lines = {}
    for r in x.db.all("SELECT * FROM line WHERE sync >= ? ORDER BY sync, n", rows[-1]["id"]) if rows else ():
        lines.setdefault(r["sync"], []).append({"time": r["time"], "state": r["state"], "title": WORDS.get(r["name"], r["name"]), "place": r["place"], "got": r["got"], "seconds": r["seconds"], "text": r["words"], "status": "healthy" if r["state"] == "good" else ABLE[r["state"]][0] if r["state"] in ABLE else "untested", "words": "Read" if r["state"] == "good" else ABLE.get(r["state"], ("", r["state"]))[1]})
    return [dict({k: r[k] for k in ("id", "start", "error", "done", "failed", "asked")}, seconds=round(r["end"] - r["start"], 1), first=bool(r["first"]), result=r["result"], text=RESULTS.get(r["result"], r["result"]), status={"good": "healthy", "failed": "problem", "stopped": "untested"}.get(r["result"], "attention"), lines=lines.get(r["id"], [])) for r in rows]


def abilities(x):
    """What the API key may read, for each organization: [{"org", "licensing", "rows": [...]}]."""
    if not x.used():
        return []
    db, out = x.db, []
    nets, have = {}, {(r["scope"], r["name"]): r for r in db.all("SELECT * FROM job")}
    for n in db.parts("net"):
        nets.setdefault(n["data"]["org"], []).append(n)
    for o in db.parts("org"):
        mine, rows = nets.get(o["ref"], []), []
        types = {t for n in mine for t in n["data"]["types"]}
        for name, every, scope, needs, words in JOBS:
            places = [o] if scope == "org" else [n for n in mine if not needs or set(needs.split("|")) & set(n["data"]["types"])]
            found = [(p, have[(p["ref"], name)]) for p in places if (p["ref"], name) in have]
            bad = [(p, r) for p, r in found if r["error"]]
            if needs and not set(needs.split("|")) & types:
                state = "none"
            elif isinstance(every, str) and not x.set.get(every) or name in CONFIGS and not x.set["configs"]:
                state = "off"
            elif not found:
                state = "waiting"
            elif bad:
                state = reason(bad[0][1]["status"])
            else:
                state = "works" if sum(r["got"] or 0 for _, r in found) else "empty"
            rows.append({"name": name, "title": words, "state": state, "status": ABLE[state][0], "text": ABLE[state][1], "needed": name in MUST, "about": ABOUT[name][1], "address": ABOUT[name][0], "help": explain(state, name), "said": bad[0][1]["error"] if bad else "", "places": [p["name"] for p, _ in bad][:10] if scope == "net" else [], "worked": min((r["worked"] for _, r in found if r["worked"]), default=None)})
        out.append({"org": o["name"], "licensing": MODELS.get(o["data"].get("licensing"), o["data"].get("licensing") or "Not told by the API"), "rows": rows, "good": sum(r["state"] in ("works", "empty") for r in rows), "bad": sum(r["state"] in ("denied", "limited", "failed", "unsupported") for r in rows)})
    return out


MODELS = {"co-term": "Co-termination: one end date for all licenses", "per-device": "Per device: each device has its own license", "subscription": "Subscription"}

