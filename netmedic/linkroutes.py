"""The addresses under /api/ of the connections to other systems, of switch ports and of traps. See endpoints.py for how they are called."""
import re

from . import ports as portpages
from .core import UserError
from .permissions import allowed

MISSING = object()                                     # this address does not exist
LONG = 200000                                          # bytes of a request that may carry a certificate


def _sure(value, words="bad request"):
    if not value:
        raise UserError(words)
    return value


def _connections(c, rest):
    """The settings of every connection. Only for administrators, except the short list of how they are."""
    links = c.app.links
    if c.method == "GET" and not rest:
        c.need("technical details")
        return {"now": c.now, "connections": [x.state() for x in links.all()], "may": allowed(c.who, "connections")}
    c.need("connections")
    m = re.match(r"^/([a-z]+)(?:/([a-z]+)(?:/([0-9a-f]{8}))?)?$", rest)
    x = m and links.named(m.group(1))
    if not x:
        return MISSING
    what, key, page = m.group(2), m.group(3), lambda: dict(x.view(), now=c.now)
    if not what:
        if c.method == "POST":
            x.save(c.body(LONG))
        elif c.method == "DELETE":
            x.forget()
            links.wake()
        return page()
    if c.method == "POST" and what == "test" and not key and hasattr(x, "try_settings"):
        return {"steps": x.try_settings(c.body(LONG))}
    if c.method == "POST" and what == "now" and not key and x.name in links.services:
        c.body()
        _sure(x.on, "turn the connection on first")
        links.hurry(x)
        return page()
    if c.method == "GET" and what == "changes" and not key:
        return {"now": c.now, "changes": links.changes(x.name)}
    if x.name == "snmp" and what == "profiles":
        if c.method == "POST":
            saved = x.save_profile(key, c.body())
            return dict(page(), saved=saved)
        if c.method == "DELETE" and key:
            x.delete_profile(key)
            return page()
    if x.name == "snmp" and what == "try" and c.method == "POST" and not key:
        return {"steps": x.try_access(c.body())}
    return x.route(c, what, key) if hasattr(x, "route") else MISSING


def _ports(c, rest):
    """The ports and the health of one device. How NetMedic signs in there is only for administrators."""
    c.need("devices")
    c.store()
    ports, m = c.app.links.ports, re.match(r"^/(\d{1,12})(?:/(\d{1,12}|read))?$", rest)
    if not m:
        return MISSING
    device, what, may = int(m.group(1)), m.group(2), allowed(c.who, "connections")
    page = lambda: portpages.page(ports, device, may)
    if c.method == "GET" and not what:
        return page()
    if not what:
        c.need("connections")
        ports.configure(device, c.body() if c.method == "POST" else None)
        return page()
    _sure(ports.setups().get(device), "SNMP is not set up for this device")
    if what == "read":
        if c.method != "POST":
            return MISSING
        c.body()
        _sure(ports.on, "reading with SNMP is turned off in the settings")
        try:
            ports.read(device, True)
        except UserError:
            pass                                           # the page shows it
        return page()
    if c.method == "GET":
        return portpages.history(ports, device, int(what), c.get("period", "24h"), c.now)
    if c.method == "POST":
        ports.setup_port(int(what), c.body())
        return page()
    return MISSING


def _traps(c, rest):
    c.need("devices")
    if c.method != "GET" or rest:
        return MISSING
    return c.app.links.traps.search(c.get("q"), c.number("device"), c.get("severity"), c.get("category"), c.number("days", None, 1, 400), c.number("page", 0, 0, 100000), key=c.number("id"))


ROUTES = {"connections": _connections, "ports": _ports, "traps": _traps}
