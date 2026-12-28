"""The guided side of the Live Terminal: a fixed list of read-only diagnostics, what their results mean, and what to do next.

Nobody types a command here. A tool of the list becomes one run of NetMedic, like those of the page "Runs": it can be stopped,
is stored as the settings say, and shows up in the history of the device.
"""
import re
import os
import shutil

from . import settings
from .core import UserError
from .termstore import number

# id: what the button says, what it is for, the command, its values for an address, {option: (label, default, least, most)}
TOOLS = {
    "ping": ("Ping", "Does the device answer, how fast, and is anything lost?", "ping", lambda ip, o: {"targets": ip, "count": str(o["count"])}, {"count": ("How many", 10, 1, 100)}),
    "watch": ("Ping for longer", "Catches faults that come and go.", "ping", lambda ip, o: {"targets": ip, "count": str(o["minutes"] * 60), "interval": "1"}, {"minutes": ("Minutes", 5, 1, 60)}),
    "trace": ("Traceroute", "Which routers are on the way, and where does it end?", "trace", lambda ip, o: {"target": ip}, {}),
    "mtr": ("Path quality", "Where on the way does the loss begin?", "mtr", lambda ip, o: {"target": ip, "count": str(o["count"])}, {"count": ("Rounds", 20, 5, 100)}),
    "check": ("Full diagnosis", "Route, answer and the way back: why can this device not be reached?", "check", lambda ip, o: {"target": ip}, {}),
    "ports": ("Open ports", "Do the services of the device answer? Web, SSH, SIP and the like.", "port", lambda ip, o: {"target": ip, "ports": "22,23,80,443,5060,5061,8080,8443"}, {}),
    "port": ("One port", "Is one TCP port open, closed or filtered?", "port", lambda ip, o: {"target": ip, "ports": str(o["port"])}, {"port": ("Port", 443, 1, 65535)}),
    "route": ("Route", "Which way does the server take to the device?", "route", lambda ip, o: {"target": ip}, {}),
    "arp": ("ARP", "Is the address used by exactly one device? Only in the same network.", "arp", lambda ip, o: {"ip": ip}, {}),
    "mtu": ("Packet size", "Do large packets get through?", "mtu", lambda ip, o: {"target": ip}, {}),
    "name": ("Name", "Which name does DNS know for this address?", "dns", lambda ip, o: {"name": ip}, {}),
    "storage": ("Free space", "Is there room for the monitoring on the server?", None, None, {}),
}
SERVER = ("storage", "ping", "route")                     # what can be asked without a device
MAX_STEPS = 10
BUILT_IN = [("quick", "Quick check", ["ping", "ports"]), ("path", "Where is it slow?", ["ping", "trace", "mtr"]), ("offline", "Device is offline", ["route", "arp", "ping", "check"]), ("phone", "Phone has bad calls", [["ping", {"count": 50}], "mtr", ["port", {"port": 5060}]])]
MEANS = {
    "trace": {"ok": ("The way to the device is complete.", ["If it is still slow, run Path quality to see where the delay comes from."]),
              "bad": ("The trace did not reach the device. The last address that answered is as far as the way is known.", ["Look at the router after the last hop that answered.", "Many firewalls hide themselves from traces: if Ping works, the way is fine."])},
    "mtr": {"ok": ("Nothing is lost on the way to the device.", ["If users still see drops, let Ping for longer run while it happens."]),
            "bad": ("Data is lost before it reaches the device.", ["Start at the first hop from which on every later one loses data too: the fault is there or on the cable before it.", "A single hop with loss in the middle is usually only busy, and harmless."])},
    "check": {"ok": ("The device can be reached from the server.", ["If one person cannot reach it, the fault is between that person and the network, not at the device."]),
              "bad": ("Something between the server and the device does not work. The lines marked as a problem say what.", ["Start with the first problem from the top: later ones often follow from it.", "Check the power, the cable and the port of the switch."])},
    "ports": {"ok": ("These services of the device answer.", ["Open the web interface if 80 or 443 is open."]),
              "bad": ("None of the usual services answers.", ["\"Closed\" means that the device is there, but the service is off.", "\"Filtered\" means that a firewall drops the request, or the device is off."])},
    "port": {"ok": ("The port is open: the service accepts connections.", ["If the service still does not work, the fault is in the service, not in the network."]),
             "bad": ("The port does not accept connections.", ["\"Closed\": the device is there, but the service is not running.", "\"Filtered\": a firewall drops the request, or the device is off. Run Ping next."])},
    "route": {"ok": ("The server knows a way to this address. That alone does not prove that the device answers.", ["Run Ping next."]),
              "bad": ("The server has no way to this address.", ["Check the default gateway and the VLAN of the server."])},
    "arp": {"ok": ("Exactly one device answers for this address.", ["Compare the hardware address with the one in the device information."]),
            "bad": ("ARP did not give a clean answer.", ["It only works for devices in the same network as the server.", "Two hardware addresses mean that two devices use the same address: give one of them another."])},
    "mtu": {"ok": ("Large packets get through as they should.", []), "bad": ("Large packets do not get through.", ["Look for a VPN or tunnel on the way, and lower its packet size (MTU)."])},
    "name": {"ok": ("DNS has a name for this address.", ["If it is not the name of this device, the record is out of date."]), "bad": ("DNS has no name for this address. The device works without one.", ["Add a PTR record if you want names in traces and logs."])},
}


def describe(server=False):
    """What the page needs for its buttons."""
    return [{"id": k, "label": t[0], "text": t[1], "options": [{"id": o, "label": v[0], "default": v[1], "min": v[2], "max": v[3]} for o, v in t[4].items()]} for k, t in TOOLS.items() if (k in SERVER if server else k != "storage")]


def built_in():
    return [{"id": k, "name": name, "steps": steps_of([x if isinstance(x, list) else [x, {}] for x in steps])} for k, name, steps in BUILT_IN]


def step_of(tool, given):
    if not isinstance(tool, str) or tool not in TOOLS or not isinstance(given, dict) or set(given) - set(TOOLS[tool][4]):
        raise UserError("unknown diagnostic")
    return [tool, {k: number(given.get(k, v[1]), v[0], v[2], v[3]) for k, v in TOOLS[tool][4].items()}]


def steps_of(steps):
    """The steps of a preset: [[tool, options]...]."""
    if not isinstance(steps, list) or not 0 < len(steps) <= MAX_STEPS or any(not isinstance(s, (list, tuple)) or len(s) != 2 for s in steps):
        raise UserError("a preset has 1 to %d diagnostics" % MAX_STEPS)
    return [step_of(*s) for s in steps]


def request(tool, given, ip, server=False):
    """(command, values) of a run. Every value is made here; from the page come only numbers within their limits."""
    tool, options = step_of(tool, given)
    if server and tool not in SERVER or not server and tool == "storage":
        raise UserError("choose a device for this diagnostic")
    make = TOOLS[tool][3]                                  # nothing is started for the storage
    return TOOLS[tool][2], make(ip, options) if make else {}


def storage():
    disk = shutil.disk_usage(settings.path() if settings.path() and os.path.exists(settings.path()) else "/")
    free = disk.free * 100 / disk.total
    level = "ok" if free >= 15 else "warn" if free >= 5 else "bad"
    return {"level": level, "title": "%.1f%% of the storage is free" % free, "meaning": "There is enough room for the monitoring." if level == "ok" else "When the storage is full, NetMedic cannot record anything any more.",
            "next": [] if level == "ok" else ["Delete old captures under Files and snapshots.", "Shorten how long the history is kept, under Settings > Monitoring."]}


def _cell(events, column, row=0):
    for e in events:
        if e.get("t") == "table" and column in e.get("headers", ()) and len(e["rows"]) > row:
            return e["rows"][row][e["headers"].index(column)][0]
    return ""


def _ping(events):
    lost, ms = re.match(r"^([\d.]+)% \((\d+)/(\d+)\)", _cell(events, "LOSS")), re.match(r"^([\d.]+) ms", _cell(events, "AVG"))
    if not lost:
        return None
    share, gone, sent, slow = float(lost.group(1)), int(lost.group(2)), int(lost.group(3)), float(ms.group(1)) if ms else None
    jitter = re.match(r"^([\d.]+) ms", _cell(events, "JITTER"))
    if share >= 100:
        return "bad", "No answer to %d pings" % sent, "The device is off, not connected, has another address now, or does not answer pings at all.", ["Check the power, the cable and the light at the port of the switch.", "Run Full diagnosis to see how far the way is open.", "Some firewalls block ping: run Open ports before you call it an outage."]
    if share > 0:
        return "warn" if share < 5 else "bad", "%d of %d pings were lost" % (gone, sent), "The device is there, but data gets lost on the way. Calls break up and pages load slowly.", ["Run Path quality to see where the loss begins.", "Replace the network cable, or try another port of the switch.", "With Wi-Fi: move closer to the access point and compare."]
    if slow > 100:
        return "warn", "All pings answered, but slowly: %.0f ms" % slow, "Nothing is lost, but every answer takes long. Within a building, a few milliseconds are normal.", ["Run Traceroute to see where the delay begins.", "Look for a large download or backup that fills the line."]
    if jitter and float(jitter.group(1)) > 30:
        return "warn", "All pings answered, but unevenly", "The time of the answers varies by %s ms. Calls can sound choppy." % jitter.group(1), ["Let Ping for longer run while the problem happens.", "Check whether calls have priority (QoS) on the way."]
    return "ok", "All %d pings answered, %.1f ms on average" % (sent, slow or 0), "The connection to the device is good.", ["If something still does not work, the service is the next suspect: run Open ports."]


def explain(tool, job, events):
    """A finished run in plain English: {"level", "title", "meaning", "next"}."""
    if job.stopped:
        return {"level": "warn", "title": "Stopped", "meaning": "The diagnostic did not finish, so it proves nothing.", "next": ["Run it again when you want a result."]}
    if job.timed_out or job.code not in (0, 1):
        why = next((e["text"] for e in events or () if e.get("t") == "item" and e.get("severity") == "bad"), "")
        return {"level": "bad", "title": "The server could not do this", "meaning": why or "The diagnostic could not run.", "next": ["Check the network permissions of the container: NET_RAW and NET_ADMIN, as in the compose file."]}
    if tool in ("ping", "watch"):
        found = _ping(events or [])
        if found:
            return dict(zip(("level", "title", "meaning", "next"), found))
    severities = [e.get("severity") for e in events or () if e.get("t") == "item"]
    good = "bad" not in severities and job.code == 0
    if tool in ("ports", "port"):
        states = [r[e["headers"].index("STATE")][0] for e in events or () if e.get("t") == "table" and "STATE" in e["headers"] for r in e["rows"]]
        good = "open" in states if states else good
    text = [e["text"] for e in events or () if e.get("t") == "item" and e.get("severity") in (("ok",) if good else ("bad", "warn"))]
    meaning, after = MEANS.get(tool, {"ok": ("", []), "bad": ("", [])})["ok" if good else "bad"]
    level = "ok" if good and "warn" not in severities else "warn" if good or tool in ("name", "arp") else "bad"
    return {"level": level, "title": (text[-1] if good else text[0])[:200] if text else {"ok": "Finished without a problem", "warn": "Finished, with something to look at", "bad": "A problem was found"}[level], "meaning": meaning, "next": list(after)}
