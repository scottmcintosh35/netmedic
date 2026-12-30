"""Pairs of security appliances: what is configured, what was observed, and what only follows from it.

Cisco Meraki tells which appliance is configured as the primary and the spare one. It does not tell in the API which of them carries
the traffic. That is worked out here from evidence, is always called inferred, and stays unknown if the evidence is missing or contradicts itself.
NetMedic never causes a failover and changes nothing.
"""
from . import merakiwatch
from .core import UserError

LONGEST = 366 * 86400
LATELY = 24 * 3600                                         # a failover is news for this long
UP = ("online", "alerting")
UPLINK = {"active": ("healthy", "Active"), "ready": ("healthy", "Ready"), "failed": ("problem", "Failed"), "connecting": ("attention", "Connecting"), "not connected": ("untested", "Not connected")}


def evidence(members, vpn):
    """Which one carries the traffic: ({serial: reason}, serial or None). members: parts of appliances, vpn: the VPN of the network."""
    found, up = {}, [m for m in members if m["live"].get("status") in UP]
    if len(up) == 1 and len(members) > 1:
        return {up[0]["ref"]: "It is the only one that Cisco Meraki has a connection to"}, up[0]["ref"]
    if not up:
        return {}, None
    if vpn and vpn["live"].get("serial") in {m["ref"] for m in up} and vpn["live"].get("status") in ("online", "", None):
        found[vpn["live"]["serial"]] = "It answers for the VPN of this network"
    works = [m for m in up if merakiwatch.carries(m)]
    if len(works) == 1:
        s = works[0]["ref"]
        found[s] = (found[s] + ", and only it has an active uplink") if s in found else "Only it has an active uplink"
    return found, next(iter(found)) if len(found) == 1 else None          # two different answers are none


def addresses(d, q, lan=None, spare=None):
    """Every address of a device with what it is. One kind never stands in for another."""
    out = []

    def add(kind, ip, about="", how=""):
        if ip and not any(x["kind"] == kind and x["ip"] == ip for x in out):
            out.append({"kind": kind, "ip": ip, "about": about, "how": {"static": "Fixed", "dynamic": "DHCP", "dhcp": "DHCP", "pppoe": "PPPoE"}.get(str(how).lower(), "")})
    ways = [w for w in d.get("ways") or [] if isinstance(w, dict)]
    for w in ways:
        port = str(w.get("port") or "").upper()
        kind = "Management" if port.startswith("MAN") else port if port.startswith(("WAN", "CELL")) and d["type"] in ("appliance", "cellularGateway") else "Management"
        add(kind, w.get("ip"), "VLAN %s" % w["vlan"] if w.get("vlan") else "", w.get("how"))
    for u in q.get("uplinks") or []:
        add(u["port"].upper(), u.get("ip"), "", u.get("how"))
    if d["type"] == "appliance":
        for x in lan or []:
            add("LAN", x["ip"], x["about"])
        add("LAN", d.get("ip"), "As reported for the device")
        for n in ("wan1", "wan2"):
            if spare and spare.get(n):
                add("Virtual IP %s" % n.upper(), spare[n], "Shared by both appliances")
    elif not any(x["kind"] == "Management" for x in out):
        add("Management", d.get("ip"))
    for u in q.get("uplinks") or []:
        if u.get("public") and u["public"] != u.get("ip"):
            add("Public %s" % u["port"].upper(), u["public"], "As seen from the internet")
    seen = {x["ip"] for x in out}
    for w in ways:
        if w.get("public") and w["public"] not in seen:
            add("Public", w["public"], "As seen from the internet")
    add("Public", d.get("public") if d.get("public") not in {x["ip"] for x in out} else "", "As seen from the internet")
    return out[:40]


def pair(view, net):
    """One pair, or None if the network has only one appliance and nothing else is configured."""
    n, base = view.refs("net")[net], view.base(net)
    members = [p for p in view.parts("dev") if p["data"]["type"] == "appliance" and p["data"]["net"] == net]
    said = n["data"].get("spare") or {}
    if len(members) < 2 and not (said.get("enabled") and said.get("primary") and said.get("second")):
        return None
    vpn = view.refs("vpn").get(net)
    why, on = evidence(members, vpn)
    configured = {said.get("primary"): "primary", said.get("second"): "spare"} if said.get("enabled") else {}
    enabled = said["enabled"] if "enabled" in said else any(m["live"].get("ha") for m in members)
    rows = []
    for m in members:
        role, told = configured.get(m["ref"]) or m["live"].get("role") or "", m["live"].get("status")
        r = view.device(m)
        work = "" if not enabled else "Active" if m["ref"] == on else "Standby" if on and told in UP else "Unknown" if told in UP else "Not available"
        rows.append(dict({k: r[k] for k in ("id", "name", "serial", "model", "status", "state", "raw", "since", "up", "firmware", "stale", "addresses")}, role=role if role in ("primary", "spare") else "", configured=bool(configured.get(m["ref"])), work=work, why=why.get(m["ref"], ""), reported=m["live"].get("reported"),
                         uplinks=[{"port": u["port"], "raw": u["status"], "status": "untested" if told not in UP else UPLINK.get(u["status"], ("untested", ""))[0], "state": "Not known now" if told not in UP else UPLINK.get(u["status"], ("", u["status"].capitalize()))[1], "ip": u.get("ip"), "public": u.get("public")} for u in m["live"].get("uplinks") or []]))
    rows.sort(key=lambda r: ({"primary": 0, "spare": 1}.get(r["role"], 2), r["name"].lower()))
    main, spare = next((r for r in rows if r["role"] == "primary"), None), next((r for r in rows if r["role"] == "spare"), None)
    moves = [e for e in view.events(500) if e["net"] == net and (e["kind"] == "failover" or e["part"] in {r["id"] for r in rows} and e["kind"] in ("offline", "online"))][:30]
    changed = next((e["time"] for e in moves if e["kind"] == "failover" and view.now - e["time"] < LATELY), None)
    double = next((a for a in view.alerts() if a["netref"] == net and "dual" in (a["name"] + " " + a["type"]).lower() and any(w in (a["name"] + " " + a["type"]).lower() for w in ("active", "master", "primary"))), None)
    names = [r["name"] for r in rows if r["raw"] not in UP]
    old = any(r["stale"] for r in rows) or any(r["raw"] is None for r in rows)
    bad = [(r["name"], u["port"].upper()) for r in rows if r["raw"] in UP for u in r["uplinks"] if u["raw"] in ("failed", "connecting")]
    if old:
        key, status, state, text = "unknown", "untested", "Unknown", "The state of both appliances was not read lately."
    elif not enabled:
        key, status, state, text = "off", "attention", "Redundancy not configured", "This network has two appliances, but high availability is not turned on. If one fails, the other does not take over by itself."
    elif double:
        key, status, state, text = "dual", "problem", "Dual active", "Cisco Meraki reports that both appliances are active at once. Check the connection between them on the LAN side: they must hear each other there."
    elif len(names) == len(rows):
        key, status, state, text = "down", "problem", "Both offline", "Cisco Meraki has no connection to either of them."
    elif len(rows) < 2:
        key, status, state, text = "degraded", "attention", "Redundancy degraded", "A pair is configured, but Cisco Meraki lists only one appliance in this network."
    elif spare and spare["raw"] not in UP:
        key, status, state, text = "spare", "attention", "Spare offline", "%s has no connection to Cisco Meraki. If %s fails, nothing takes over." % (spare["name"], main["name"] if main else "the other one")
    elif names:
        key, status, state, text = "degraded", "attention", "Redundancy degraded", "%s has no connection to Cisco Meraki, so there is no second appliance now." % names[0]
    elif spare and on == spare["serial"]:
        key, status, state, text = "failover", "attention", "Failover detected", "The spare appliance %s seems to carry the traffic instead of %s. Look at the uplinks and the events of the primary one." % (spare["name"], main["name"] if main else "the primary one")
    elif bad:
        key, status, state, text = "degraded", "attention", "Redundancy degraded", "%s of %s does not work." % (bad[0][1], bad[0][0])
    elif changed:
        key, status, state, text = "failover", "attention", "Failover detected", "The traffic moved between the appliances or their uplinks lately. Both are online now."
    elif not on:
        key, status, state, text = "healthy", "healthy", "Healthy", "Both are online. Which one is active cannot be told from what Cisco Meraki reports."
    else:
        key, status, state, text = "healthy", "healthy", "Healthy", "Both are online, and the second one can take over."
    known = view.db.remarks("ha", view.now).get(net)
    if known and known["value"] == key and status in ("attention", "problem"):          # it was said about this state; another one is news
        known = {"text": known["who"] and view.words_of(net, "ha"), "who": known["who"], "time": known["time"], "until": known["until"]}
    else:
        known = None
    return dict(base, id=n["id"], key=key, members=rows, on=next((r["name"] for r in rows if r["serial"] == on), None), inferred=bool(on), status=status, state=state, text=text, enabled=enabled, known=known, mode={"virtual": "Virtual IP addresses", "public": "Own address of each appliance"}.get(said.get("mode"), ""), virtual=[{"port": k.upper(), "ip": said[k]} for k in ("wan1", "wan2") if said.get(k)],
                read=said.get("read"), history=moves, note="The configured roles come from Cisco Meraki." + (" Which appliance is active is inferred: %s." % (why[on][0].lower() + why[on][1:]) if on else " Which appliance is active is unknown: " + ("the signs contradict each other." if len(why) > 1 else "there is not enough evidence.")) if enabled else "")


def pairs(view):
    return [p for p in (pair(view, n["ref"]) for n in view.parts("net")) if p]


def decide(view, key, what, who, body):
    """An administrator says that a state of a pair is known and wanted, for example a spare appliance that is unplugged on purpose."""
    p = next((p for p in view.pairs() if p["id"] == key), None)
    text, until = body.get("text", ""), body.get("until")
    if not p or set(body) - {"text", "until"} or not isinstance(text, str) or len(text) > 1000 or what not in ("known", "news"):
        raise UserError("bad request")
    if what == "news":
        view.db.decide("ha", p["netref"], "exception ended", who, view.now, text=text.strip(), drop=True)
        return
    if p["status"] not in ("attention", "problem"):
        raise UserError("there is nothing to explain: the pair is as it should be")
    if not text.strip():
        raise UserError("write why this is as it should be")
    if until is not None and (isinstance(until, bool) or not isinstance(until, (int, float)) or not view.now < until <= view.now + LONGEST):
        raise UserError("choose an end for this, at most one year from now")
    view.db.decide("ha", p["netref"], p["state"], who, view.now, p["key"], text.strip(), until)
