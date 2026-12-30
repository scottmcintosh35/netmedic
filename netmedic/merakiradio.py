"""How well an access point hears a client, and why there is no value if there is none.

Cisco Meraki keeps the signal as a history (signalQualityHistory), and its values may be null. A missing value stays missing: it is
never zero and never a weak signal."""
from .merakistore import DAY, HOUR
from .virtual import number, rows

STATES = {"ok": "Measured", "old": "No recent measurement", "waiting": "Waiting for data", "denied": "Insufficient permissions", "unsupported": "Unsupported by this model", "away": "API temporarily unavailable", "none": "Measurement unavailable"}
FRESH = 2 * HOUR


def quality(snr, limit):
    """In words, from the distance between signal and noise."""
    return ("", "") if snr is None else ("attention", "Weak") if snr < limit else ("healthy", "Fair") if snr < 25 else ("healthy", "Good") if snr < 40 else ("healthy", "Excellent")


def trouble(e):
    """What a failed request means: (state, words)."""
    status = getattr(e, "status", 0) or 0
    if status in (401, 403):
        return "denied", "The API key may not read the signal. The account needs reading access to the whole organization."
    if status in (400, 404):
        return "unsupported", "Cisco Meraki does not offer the signal for this network or client."
    return "away", "Cisco Meraki did not answer this question now (%s). Try again later." % e


def last_of(got, moment):
    """The newest value of a history: {"snr", "rssi", "at"}, or None if all of them are empty."""
    found = [{"snr": number(s.get("snr")), "rssi": number(s.get("rssi")), "at": moment(s.get("endTs")) or moment(s.get("startTs"))} for s in rows(got) if number(s.get("snr")) is not None or number(s.get("rssi")) is not None]
    return max(found, key=lambda s: s["at"] or 0) if found else None


def measure(ask, c, ap, now, moment, whole=None):
    """The newest measurement of a client. ask(path, query) raises UserError; c: the client; ap: its access point or None;
    whole: a place to remember whether an access point has any measurement at all. Returns {"state", "why", "snr", "rssi", "at"}."""
    path, blank = "/networks/%s/wireless/signalQualityHistory" % c["net"], {"snr": None, "rssi": None, "at": None}
    try:
        got = None
        for who, span, step in ((c["ref"], FRESH, 300), (c["ref"], DAY, 3600), (c["mac"], DAY, 3600)):          # finer first, then longer, then by the hardware address
            got = last_of(ask(path, {"clientId": who, "timespan": span, "resolution": step}), moment) if who else None
            if got:
                break
        if got and got["at"] and now - got["at"] <= FRESH + HOUR:
            return dict(got, state="ok", why="")
        if got:
            return dict(got, state="old", why="The last measurement is older than two hours. The client sends little, or it was away.")
        if c.get("first") and now - c["first"] < HOUR / 2:
            return dict(blank, state="waiting", why="This client is new here. Cisco Meraki needs some minutes for the first value.")
        if ap:
            whole = {} if whole is None else whole
            if ap["ref"] not in whole:
                whole[ap["ref"]] = bool(last_of(ask(path, {"deviceSerial": ap["ref"], "timespan": DAY, "resolution": 3600}), moment))
            if not whole[ap["ref"]]:
                return dict(blank, state="unsupported", why="Cisco Meraki has no measurement for any client of this access point in the last day (%s, firmware %s). It answered, but without values, so the model or its firmware probably does not send them." % (ap["data"].get("model") or "model not known", ap["data"].get("firmware") or "not known"))
        return dict(blank, state="none", why="Cisco Meraki answered, but without a value for this client. Other clients of this access point have one.")
    except Exception as e:                                 # noqa: BLE001  one client must not stop the others
        from .core import UserError
        if not isinstance(e, UserError):
            raise
        state, why = trouble(e)
        return dict(blank, state=state, why=why)


def place(ap, ssid):
    """(band, channel) of a client if there is no doubt: its network is sent on one band only."""
    found = {(r["band"], r["channel"]) for r in (ap or {"live": {}})["live"].get("radio") or [] if r["ssid"] == ssid and r["band"]}
    return next(iter(found)) if len(found) == 1 else ("", None)
