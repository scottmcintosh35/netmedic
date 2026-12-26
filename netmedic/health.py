"""The network health score: 100 points minus an explained deduction for everything that was measured and is not right.

Each part has a weight. A part that was not tested is left out and named; it never counts as failed. The weights of the
tested parts are scaled to 100. Afterwards a limit applies, so that a good average cannot hide a failure:
at most 49 with any problem, at most 20 when the cable, the address, the router or the internet is down.
There is no score when less than half of the applicable weight was tested, or when the basic connection was not tested.
"""
from . import settings

PARTS = [("link", "Network connection", 15), ("errors", "Interface errors", 5), ("gateway", "Router", 20), ("internet", "Internet access", 20), ("dns", "Name lookup", 10),
         ("latency", "Delay (latency)", 10), ("loss", "Packet loss", 10), ("services", "Websites and services", 10)]
LIMIT_PROBLEM, LIMIT_DOWN = 49, 20
DOWN = {"LINK_NONE", "LINK_OFF", "LINK_NO_CARRIER", "ADDR_NONE", "ADDR_DHCP_FAILED", "ROUTE_NONE", "GATEWAY_DOWN", "INTERNET_DOWN"}
ERRORS = {"LINK_ERRORS", "LINK_ERRORS_NOW", "LINK_DROPS"}


def between(value, good, poor):
    """0 up to `good`, 1 from `poor`, and a straight line between them."""
    return 0.0 if value <= good else 1.0 if value >= poor else (value - good) / float(poor - good)


def score(findings, measured, offline=False, limits=None):
    """{"score", "grade", "deductions", "untested", "limit"...}, or {"score": None, "why": ...}."""
    s = limits or settings.current()
    problems = [i for i in findings if i["severity"] in ("bad", "warn")]

    def tested(*groups):
        return any(i["code"].split("_")[0] in groups and i["severity"] in ("ok", "warn", "bad") for i in findings)

    def worst(match):
        mine = [i for i in problems if match(i["code"])]
        return max(mine, key=lambda i: i["severity"] == "bad", default=None)

    def by_severity(match):
        i = worst(match)
        return (0.0, None) if not i else (1.0 if i["severity"] == "bad" else 0.4, i["text"])
    parts = {}
    if tested("LINK", "ADDR"):
        parts["link"] = by_severity(lambda c: c.startswith(("LINK_", "ADDR_")) and c not in ERRORS)
        parts["errors"] = by_severity(lambda c: c in ERRORS)
    if tested("GATEWAY", "ROUTE") or any(i["code"] == "GATEWAY_SILENT" for i in findings):
        parts["gateway"] = by_severity(lambda c: c.startswith(("GATEWAY_", "ROUTE_")))
    if tested("INTERNET"):
        parts["internet"] = by_severity(lambda c: c in ("INTERNET_DOWN", "INTERNET_WEB_BLOCKED", "PORTAL_FOUND", "MTU_BLACK_HOLE"))
    if tested("DNS"):
        lost, why = by_severity(lambda c: c.startswith("DNS_") and c != "DNS_SLOW")
        took = measured.get("dns_ms")
        slow = between(took, s["dns_good_ms"], s["dns_warn_ms"]) if took is not None else 0.0
        parts["dns"] = (lost, why) if lost >= slow else (slow, "a lookup takes %.0f ms; good is up to %d ms" % (took, s["dns_good_ms"]))
    where, took = ("internet", measured.get("internet_ms")) if measured.get("internet_ms") is not None else ("router", measured.get("gateway_ms"))
    if took is not None:
        good, poor = (s["latency_good_ms"], s["latency_warn_ms"]) if where == "internet" else (min(10, s["gateway_warn_ms"] - 1), s["gateway_warn_ms"])
        lost = between(took, good, poor)
        parts["latency"] = (lost, "%.0f ms to the %s; good is up to %d ms" % (took, where, good) if lost else None)
    losses = [(measured[k], w) for k, w in (("internet_loss", "internet"), ("gateway_loss", "router")) if measured.get(k) is not None]
    if losses:
        value, where = max(losses)
        lost = between(value, 0, s["loss_bad_percent"])
        parts["loss"] = (lost, "%.0f%% of the packets to the %s are lost" % (value, where) if lost else None)
    if tested("WEB", "SERVICE"):
        parts["services"] = by_severity(lambda c: c.startswith(("WEB_", "SERVICE_", "TLS_")))

    applicable = [(k, l, w) for k, l, w in PARTS if not (offline and k in ("internet", "dns", "services") and k not in parts)]
    weight, whole = sum(w for k, _, w in applicable if k in parts), sum(w for _, _, w in applicable)
    untested = [l for k, l, _ in applicable if k not in parts]
    if "link" not in parts or weight < whole / 2.0 and not any(i["code"] in DOWN for i in problems):
        return {"score": None, "why": "Not enough was tested for a score.", "untested": untested}
    exact, deductions = 100.0, []
    for key, label, w in applicable:
        lost, why = parts.get(key, (0.0, None))
        if lost:
            points = 100.0 * w / weight * lost
            exact -= points
            deductions.append({"part": label, "points": round(points, 1), "why": why})
    down = next((i for i in problems if i["code"] in DOWN and i["severity"] == "bad"), None)
    bad = next((i for i in problems if i["severity"] == "bad"), None)
    limit = LIMIT_DOWN if down else LIMIT_PROBLEM if bad else 100
    if exact > limit:
        deductions.append({"part": "Limit", "points": round(exact - limit, 1), "why": "with this failure the score can be at most %d: %s" % (limit, (down or bad)["text"])})
        exact = limit
    value = int(round(max(0.0, exact)))
    return {"score": value, "grade": "good" if value >= 90 and not any(lost >= 0.4 for lost, _ in parts.values()) else "fair" if value >= 50 else "poor", "deductions": deductions, "untested": untested, "tested_weight": weight, "applicable_weight": whole}


# (kind of part, name, weight, is a failure so weighty that the limit applies)
WATCHED = [("gateway", "Router", 25, True), ("internet", "Internet access", 25, True), ("dns", "Name lookup", 15, True), ("service", "Websites and services", 20, True), ("device", "Important devices", 15, False)]


def watched_score(parts, now):
    """The score of a location, from what its monitoring says: what is wrong now, and what failed within the last 24 hours.

    parts: [{"part", "name", "status", "day": percent available in 24 hours or None}]. Of each kind, the worst part counts."""
    found = {}
    for key, label, weight, _ in WATCHED:
        mine = []
        for p in parts:
            if p["part"] != key or p["status"] == "untested" and p["day"] is None:
                continue
            current = {"problem": 1.0, "attention": 0.4}.get(p["status"], 0.0)
            past = 0.5 * between(100 - p["day"], 0.0, 2.0) if p["day"] is not None else 0.0          # half an hour without it: half of the points
            mine.append((current, "%s does not answer" % p["name"] if current == 1 else "%s is slow or loses data" % p["name"]) if current >= past and current else (past, "%s was available for %.2f%% of the last 24 hours" % (p["name"], p["day"]) if past else None))
        if mine:
            found[key] = max(mine, key=lambda x: x[0])
    untested = [label for key, label, _, _ in WATCHED if key not in found]
    if not found:
        return {"score": None, "why": "Nothing was measured yet.", "untested": untested, "deductions": []}
    weight, exact, deductions = sum(w for k, _, w, _ in WATCHED if k in found), 100.0, []
    for key, label, w, _ in WATCHED:
        lost, why = found.get(key, (0.0, None))
        if lost:
            exact -= 100.0 * w / weight * lost
            deductions.append({"part": label, "points": round(100.0 * w / weight * lost, 1), "why": why})
    down = [k for k, _, _, weighty in WATCHED if weighty and k in found and found[k][0] == 1]
    limit = LIMIT_DOWN if "gateway" in down or "internet" in down else LIMIT_PROBLEM if down else 100
    if exact > limit:
        deductions.append({"part": "Limit", "points": round(exact - limit, 1), "why": "while this lasts, the score can be at most %d" % limit})
        exact = limit
    value = int(round(max(0.0, exact)))
    return {"score": value, "grade": "good" if value >= 90 and not any(lost >= 0.4 for lost, _ in found.values()) else "fair" if value >= 50 else "poor", "deductions": deductions, "untested": untested}
