"""Widgets about Cisco Meraki. They read what the pages under "Cisco Meraki" read, and ask Meraki nothing themselves."""
from . import merakisync
from .merakiview import View
from .widgets import RANK, off, widget, worst

SECTION, DETAILS = "Cisco Meraki", "technical details"
ONE = {"key": "network", "label": "Only this network (its name in Cisco Meraki; empty: all of them)", "kind": "text", "default": ""}
KIND = {"appliance": "Appliances", "switch": "Switches", "wireless": "Access points", "cellularGateway": "Cellular gateways", "camera": "Cameras", "sensor": "Sensors"}


def view(r, o):
    """(what is known, the filter, None), or (None, None, what to show instead)."""
    x, link = r.links.services["meraki"], "#/settings/connections?show=meraki" if r.may("connections") else None
    if "kinds" not in r.who and not r.may("devices"):
        return None, None, off("Your account does not show this.")
    if not x.on or not x.used():
        return None, None, off("Cisco Meraki is not connected.", link, "Set it up")
    d, name = r.once("meraki", lambda: View(r.app, r.now)), o.get("network", "").strip().lower()
    if not name:
        return d, {}, None
    ref = next((k for k, p in d.refs("net").items() if p["name"].lower() == name), None)
    return (d, {"net": ref}, None) if ref else (None, None, off("There is no network with the name %s." % o["network"].strip()[:60]))


def aged(d):
    s = d.x.state()
    return {"asof": s["worked"], "trouble": "%s. What you see is older." % s["text"] if merakisync.standing(d.x, d.now)["broken"] else ""}


@widget("mstate", "Meraki devices", SECTION, "How many appliances, switches and access points are online, and which are not.", need=DETAILS, size=(4, 4), options=[ONE], icon="wifi")
def devices(r, f, o):
    d, only, no = view(r, o)
    if no:
        return no
    rows = d.devices(only)
    bad = sorted((x for x in rows if x["status"] in ("problem", "attention")), key=lambda x: (RANK.get(x["status"], 2), x["name"].lower()))
    figures = []
    for t in sorted({x["type"] for x in rows}, key=lambda t: list(KIND).index(t) if t in KIND else 99):
        mine = [x for x in rows if x["type"] == t]
        down = sum(x["raw"] == "offline" for x in mine)
        figures.append({"label": KIND.get(t, t), "value": "%d of %d" % (sum(x["raw"] in ("online", "alerting") for x in mine), len(mine)), "status": "problem" if down else "healthy"})
    return dict({"shape": "list", "figures": figures[:4], "rows": [{"status": x["status"], "title": x["name"], "text": x["state"], "note": x["net"], "time": x["since"], "link": "#/meraki/devices/%d" % x["id"]} for x in bad[:20]], "total": len(bad), "good": bool(rows), "empty": "Every device is online." if rows else "No device is known yet.", "link": "#/meraki/devices"}, **aged(d))


@widget("mwan", "Internet uplinks (Meraki)", SECTION, "Each internet uplink with its delay and its losses, and whether the spare appliance is ready.", need=DETAILS, size=(4, 4), options=[ONE], icon="internet")
def uplinks(r, f, o):
    d, only, no = view(r, o)
    if no:
        return no
    rows = [u for u in d.uplinks(only) if u["raw"] != "not connected"]
    pairs = [p for p in d.pairs() if only.get("net") in (None, p["netref"])]
    said = lambda u: ", ".join(t for t in (u["state"], None if u["delay"] is None else "%.0f ms" % u["delay"], None if u["loss"] is None else "%g%% lost" % round(u["loss"], 1)) if t)          # noqa: E731
    out = [{"status": u["status"], "title": "%s, %s" % (u["name"], u["port"].upper()), "text": said(u), "note": u["net"], "link": "#/meraki/devices/%d" % u["id"] if "id" in u else "#/meraki/uplinks"} for u in rows]
    out += [{"status": p["status"], "title": "Spare appliance of %s" % p["net"], "text": p["state"], "note": "In use: %s" % p["on"] if p["on"] else "", "link": "#/meraki/appliances"} for p in pairs]
    up = sum(u["raw"] in ("active", "ready") for u in rows)
    return dict({"shape": "list", "status": worst([x["status"] for x in out]) if out else "untested", "figures": [{"label": "Working uplinks", "value": "%d of %d" % (up, len(rows)), "status": "healthy" if up == len(rows) else "problem"}] if rows else [], "rows": sorted(out, key=lambda x: (RANK.get(x["status"], 2), x["title"].lower()))[:20], "total": len(out), "empty": "No uplink is known yet.", "link": "#/meraki/uplinks"}, **aged(d))


@widget("mvpn", "VPN connections (Meraki)", SECTION, "Which locations are reachable through the VPN.", need=DETAILS, size=(4, 3), options=[ONE], icon="vpn")
def tunnels(r, f, o):
    d, only, no = view(r, o)
    if no:
        return no
    rows = [t for t in d.tunnels(only) if t["peers"]]
    bad = [(t, q) for t in rows for q in t["peers"] if q["state"] == "unreachable"]
    every = sum(len(t["peers"]) for t in rows)
    return dict({"shape": "list", "figures": [{"label": "Reachable", "value": "%d of %d" % (every - len(bad), every), "status": "problem" if bad else "healthy"}] if every else [], "rows": [{"status": "problem", "title": q["name"], "text": "Not reachable from %s" % t["name"], "time": q.get("since"), "link": "#/meraki/vpn"} for t, q in bad[:20]], "total": len(bad), "good": bool(every),
                 "empty": "Every location is reachable." if every else "There are no VPN connections.", "link": "#/meraki/vpn"}, **aged(d))


@widget("mports", "Switch ports (Meraki)", SECTION, "Ports with errors or warnings, how many are free, and the power for connected devices.", need=DETAILS, size=(4, 4), options=[ONE], icon="switch")
def ports(r, f, o):
    d, only, no = view(r, o)
    if no:
        return no
    switches = d.devices(only, "switch")
    bad = [d.port(x["part"]) for x in sorted(d.ports(dict(only, look="errors")), key=lambda x: (x["status"] != "problem", x["order"]))]
    watts = [s["watts"] for s in switches if s["watts"] is not None]
    return dict({"shape": "list", "figures": [{"label": "In use", "value": "%d of %d" % (sum(s["used"] for s in switches), sum(s["ports"] for s in switches))}, {"label": "With a problem", "value": len(bad), "status": "attention" if bad else "healthy"}] + ([{"label": "Power for devices, on average", "value": round(sum(watts)), "unit": "W"}] if watts else []),
                 "rows": [{"status": "problem" if p["look"] == "fault" else "attention", "title": "%s, port %s" % (p["switch"], p["port"]), "text": ", ".join(p["errors"] + p["warnings"]) or p["state"], "note": p["name"], "link": "#/meraki/devices/%d?port=%s" % (p["switchid"], p["port"])} for p in bad[:20]], "total": len(bad), "good": bool(switches), "empty": "No port reports a problem." if switches else "No switch is known yet.", "link": "#/meraki/ports?look=errors"}, **aged(d))


@widget("mwifi", "Wireless (Meraki)", SECTION, "How busy the access points are.", need=DETAILS, size=(4, 4), icon="wifi",
        options=[{"key": "what", "label": "Show", "kind": "choice", "choices": [["clients", "Connected clients"], ["busy", "Use of the channel"]], "default": "clients"}, ONE])
def wireless(r, f, o):
    d, only, no = view(r, o)
    if no:
        return no
    rows, busy = d.devices(only, "wireless"), o["what"] == "busy"
    known = [a for a in rows if a["raw"] != "offline" and (a["busy"] is not None if busy else True)]
    bars = [{"name": a["name"], "value": round(a["busy"]) if busy else a["clients"], "status": a["status"] if not a["heavy"] else "attention", "text": ", ".join(a["heavy"]) or a["net"], "link": "#/meraki/devices/%d" % a["id"]} for a in known]
    top = 100 if busy else max([b["value"] for b in bars] + [1])
    return dict({"shape": "bars", "unit": "%" if busy else "", "max": top, "figures": [{"label": "Clients", "value": sum(a["clients"] for a in rows)}, {"label": "Offline", "value": sum(a["raw"] == "offline" for a in rows), "status": "problem" if any(a["raw"] == "offline" for a in rows) else "healthy"}] if rows else [],
                 "rows": sorted(bars, key=lambda b: (-b["value"], b["name"]))[:24], "empty": "No access point is known yet.", "link": "#/meraki/aps"}, **aged(d))


@widget("mevents", "Changes at Meraki", SECTION, "What NetMedic noticed lately: devices, uplinks, failovers, VPNs and firmware.", need=DETAILS, size=(6, 4), options=[ONE], icon="clock")
def events(r, f, o):
    d, only, no = view(r, o)
    if no:
        return no
    rows = [e for e in d.events(200) if only.get("net") in (None, e["net"])][:20]
    return dict({"shape": "list", "rows": [{"status": e["severity"] if e["severity"] in RANK else "untested", "title": e["name"], "text": e["text"] or e["what"], "time": e["time"], "link": e["link"]} for e in rows], "empty": "Nothing has happened yet.", "link": "#/meraki/events"}, **aged(d))
