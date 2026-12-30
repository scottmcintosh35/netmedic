"""How the networks of Cisco Meraki are, how that is worked out, and what should be looked at first.

Three things are kept apart: a failure that was seen, information that is missing, and a network with nothing in it. Only the first is a problem.
"Healthy" is only said about something whose status was read lately.
"""
from .merakialerts import order as by_weight

UP = ("online", "alerting")
RULES = ["A network counts as a problem if one of its devices is offline, or if none answers.", "It needs attention if an uplink does not work, a pair of appliances is not complete, or Cisco Meraki shows an alert for a device.",
         "It is healthy only if the status of every device was read lately. If something is missing, it is shown as not known.", "Devices that were not connected for more than a week are inactive. They are shown, but do not make a network unhealthy.",
         "Networks without alerts are shown and read, but do not count. You choose them in the settings of the connection."]


def verdict(view, net):
    """{"key", "status", "short", "text", "steps"} of one network, with what it rests on. key: ok, empty, nodata, old, or what is wrong."""
    devs = [p for p in view.parts("dev") if p["data"]["net"] == net]
    state = lambda p: p["live"].get("status")          # noqa: E731
    say = lambda key, status, short, text, **more: dict({"key": key, "status": status, "short": short, "text": text, "link": "#/meraki/devices?net=%s" % net}, **more)          # noqa: E731
    if not devs:
        if not view.stale(view.refs("net")[net]["data"]["org"], "devices")[0]:
            return say("nodata", "untested", "No data available", "The devices of this network were not read yet.")
        return say("empty", "untested", "No devices", "Cisco Meraki has no device in this network, so there is nothing to watch.")
    if all(state(p) is None for p in devs):
        return say("nodata", "untested", "No data available", "The status of its devices was not read yet, or the API key may not read it.")
    if view.stale(devs[0]["data"]["org"], "status")[1]:
        return say("old", "untested", "Not up to date", "Cisco Meraki has not been read for a while, so nobody can say how this network is now.")
    off, mx, used = [p for p in devs if state(p) == "offline"], [p for p in devs if p["data"]["type"] == "appliance" and state(p) != "dormant"], [p for p in devs if state(p) != "dormant"]
    if not used:
        return say("inactive", "untested", "Inactive", "No device of this network was connected for more than a week.")
    if off and len(off) == len(used):
        return say("down", "problem", "Nothing answers", "Cisco Meraki has lost every device of this network at once. That is most likely its internet connection or its power. From outside, nobody can tell whether the network inside still works.", score=100, step="Check the internet connection and the power of this location.")
    pair = next((p for p in view.pairs() if p["netref"] == net), None)
    known = pair and pair["known"]
    if known:                                              # somebody has said that this one is off on purpose
        ids = {m["id"] for m in pair["members"] if m["raw"] not in UP}
        off = [p for p in off if p["id"] not in ids]
        mx = [p for p in mx if p["id"] not in ids]
    if mx and all(state(p) == "offline" for p in mx):
        return say("appliance", "problem", "The appliance is offline", "Other devices of this network still reach Cisco Meraki, so there is a way to the internet that does not lead through the appliance. Look at the appliance and its power.", score=95, step="Check the power and the cables of the appliance.", link="#/meraki/devices/%d" % mx[0]["id"])
    if off:
        return say("offline", "problem", "%d offline" % len(off), "The internet connection works: other devices of this network reach Cisco Meraki. The problem is inside, at %s." % ", ".join(p["name"] for p in off[:3]) + ("" if len(off) <= 3 else " and %d more." % (len(off) - 3)), score=80, step="Check the power and the cable of %s." % off[0]["name"], link="#/meraki/devices/%d" % off[0]["id"] if len(off) == 1 else "#/meraki/devices?net=%s&health=problem" % net)
    bad = [(p, u) for p in mx if state(p) in UP for u in p["live"].get("uplinks") or [] if u["status"] in ("failed", "connecting")]
    if bad:
        return say("uplink", "attention", "An uplink does not work", "%s of %s does not work, and the network is still connected through the other uplink. Ask the provider of this line." % (bad[0][1]["port"].upper(), bad[0][0]["name"]), score=70, step="Ask the provider of this line, and check the cable of %s." % bad[0][1]["port"].upper(), link="#/meraki/devices/%d" % bad[0][0]["id"])
    if pair and not known and pair["status"] in ("attention", "problem"):
        return say("pair", pair["status"], pair["state"], pair["text"], score=65, step="Look at the pair of appliances.", link="#/meraki/appliances")
    if mx and any(not p["live"].get("uplinks") and not view.stale(p["data"]["org"], "uplinks")[0] for p in mx if state(p) in UP):
        return say("nodata", "untested", "Uplinks not known", "All devices are connected, but the state of the internet uplinks could not be read. So NetMedic does not call this network healthy.")
    if any(state(p) == "alerting" for p in used):
        return say("alerts", "attention", "Alerts", "Everything is connected. Cisco Meraki shows alerts for some devices.", score=40, link="#/meraki/alerts?net=%s" % net)
    if any(state(p) in (None, "unknown") for p in used):
        return say("nodata", "untested", "Not complete", "The status of some devices is not known.")
    return say("ok", "healthy", "Healthy", "All devices are connected%s." % (", and the uplinks work" if mx else "") + (" A known exception: %s." % pair["state"].lower() if known else ""))


def overall(view, rows):
    """What to say about all networks together. rows: networks as merakiview shows them, with "key" and "quiet"."""
    empties = view.x.set.get("empties")
    out = {"counts": {}, "rules": RULES, "issues": issues(view, rows)}
    count = [r for r in rows if not r["quiet"] and (r["key"] not in ("empty", "inactive") or empties)]
    for name, test in (("healthy", lambda r: r["status"] == "healthy"), ("attention", lambda r: r["status"] == "attention"), ("problem", lambda r: r["status"] == "problem"), ("unknown", lambda r: r["status"] == "untested")):
        out["counts"][name] = sum(map(test, count))
    out["counts"].update(empty=sum(r["key"] == "empty" for r in rows), inactive=sum(r["key"] == "inactive" for r in rows), quiet=sum(r["quiet"] for r in rows), counted=len(count), all=len(rows))
    c, top = out["counts"], out["issues"][0] if out["issues"] else None
    lost = "%d network%s cannot be judged now, because information is missing." % (c["unknown"], "" if c["unknown"] == 1 else "s") if c["unknown"] else ""
    if not rows:
        out.update(status="untested", text="No network fits what you have chosen.")
    elif not count:
        out.update(status="untested", text="No network with devices is watched, so there is nothing to judge.")
    elif top and top["status"] in ("problem", "attention"):
        out.update(status=top["status"], text=top["title"] + ".")
    elif c["unknown"]:
        out.update(status="untested", text=lost if c["unknown"] == len(count) else "What is known is healthy. " + lost)
    else:
        out.update(status="healthy", text="All %d watched networks are healthy." % len(count) if len(count) > 1 else "%s is healthy." % count[0]["name"])
    out["lost"] = lost if top else ""
    return out


def issues(view, rows):
    """What somebody should do something about, the most important first."""
    out, loud = [], {r["netref"]: r for r in rows if not r["quiet"]}

    def add(score, status, title, text, step, link, net="", since=None):
        out.append({"score": score, "status": status, "title": title, "text": text, "step": step, "link": link, "net": net, "since": since})
    for r in loud.values():
        if r["status"] in ("problem", "attention") and r["key"] != "alerts":
            add(r["score"], r["status"], "%s: %s" % (r["name"], r["state"]), r["text"], r["step"], r["link"], r["name"])
    covered = {r["netref"] for r in loud.values() if r["key"] == "down"}
    for a in sorted((a for a in view.alarms().open() if a["state"] == "active" and a["netref"] in loud and a["severity"] != "information" and a["netref"] not in covered), key=by_weight)[:20]:
        add(75 if a["severity"] == "problem" else 45, a["severity"], a["name"] + (" at %s" % a["devices"][0]["name"] if a["devices"] else ""), a["text"], "Read the alert and its documentation." if a["links"] else "Look at the alert.", "#/meraki/alerts/%d" % a["id"], a["net"], a["start"])
    for w in view.warnings():
        if w["net"] is None or w["net"] in loud and w["net"] not in covered:
            add(72 if w["severity"] == "problem" else 50, w["severity"], w["title"], w["text"], w.get("step") or "", w["link"], since=w["first"])
    return sorted(out, key=lambda i: (-i["score"], i["title"].lower()))[:30]
