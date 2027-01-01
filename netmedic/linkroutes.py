"""The addresses under /api/ of the connections to other systems, of switch ports and of traps. See endpoints.py for how they are called."""
import re

from . import about, desk, glpi_import, incidents, inventory, linkhealth, netbox, netinfo, netrules, repair
from . import ports as portpages
from .connections import MISSING
from .core import UserError
from .permissions import allowed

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
    if c.method == "GET" and rest == "/health":
        c.need("technical details")
        return {"now": c.now, "rows": linkhealth.view(links, c.now), "may": allowed(c.who, "connections")}
    c.need("connections")
    if c.method == "POST" and rest in ("/new/pve", "/new/pbs"):
        return dict(links.virtual.add(rest[-3:], c.body(LONG)).view(), now=c.now)
    if c.method == "POST" and rest in ("/try/pve", "/try/pbs"):
        return {"steps": links.virtual.blank(rest[-3:]).try_settings(c.body(LONG))}
    if c.method == "GET" and rest in ("/new/pve", "/new/pbs"):
        return dict(links.virtual.blank(rest[-3:]).view(), now=c.now)
    m = re.match(r"^/([a-z]+(?:-\d{1,4})?)(?:/([a-z]+)(?:/([0-9a-f]{8}))?)?$", rest)
    x = m and links.named(m.group(1))
    if not x:
        return MISSING
    what, key, page = m.group(2), m.group(3), lambda: dict(x.view(), now=c.now)
    if not what:
        if c.method == "POST":
            x.save(c.body(LONG))
        elif c.method == "DELETE" and x.name[:4] in ("pve-", "pbs-"):
            links.virtual.remove(x)
            return {"gone": True}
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
    page = lambda: about.ports(c.app.links, portpages.page(ports, device, may))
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


def _logs(c, rest):
    c.need("devices")
    c.need("technical details")
    if c.method != "GET" or rest:
        return MISSING
    return c.app.links.logs.search(c.get("q"), c.number("device"), c.number("level", 7, 0, 7), c.number("from", None, 0, 1 << 40), c.number("to", None, 0, 1 << 40), c.number("before", None, 1), c.now)


def _traffic(c, rest):
    """How much each device uses, and for those who may see it, with whom it was connected."""
    c.need("devices")
    c.need("technical details")
    x, may = c.app.links.traffic, allowed(c.who, "conversations")
    if c.method != "GET" or rest not in ("", "/one", "/names"):
        return MISSING
    if rest == "/names":
        c.need("conversations")
        return {"names": x.lookup(c.get("ips")[:2000].split(","))}
    hours, via = c.number("hours", 24, 1, 9600), c.get("via")[:60]
    if rest == "/one":
        d = x.one(c.app, c.now, c.get("ip")[:60], hours, via, may)
        if d["peers"]:
            x.note(c.who["name"], d["ip"], c.now)
        return d
    return x.overview(c.app, c.now, hours, via, c.get("q")[:200], may)


def _zabbix(c, rest):
    """The problems of Zabbix. Reading needs the technical details, acknowledging a permission of its own."""
    c.need("technical details")
    c.store()
    z, m = c.app.links.services["zabbix"], re.match(r"^/(widget|\d{1,20})$", rest)
    _sure(z.on, "the connection to Zabbix is turned off")
    if c.method == "GET" and not rest:
        return z.search(c.get("q"), c.number("least", 0, 0, 5), c.get("state"), c.number("device"), c.number("days", None, 1, 5000), c.number("page", 0, 0, 100000), c.now)
    if not m:
        return MISSING
    if c.method == "GET":
        return z.widget() if m.group(1) == "widget" else z.detail(m.group(1))
    if c.method == "POST" and m.group(1) != "widget":
        c.need("zabbix")
        body = c.body()
        _sure(isinstance(body, dict) and set(body) == {"acknowledge"})
        z.acknowledge(c.who["name"], m.group(1), body["acknowledge"], c.now)
        return z.detail(m.group(1))
    return MISSING


def _netbox(c, rest):
    """The differences to NetBox. Reading is part of the list of devices, deciding needs a permission of its own."""
    c.need("devices")
    c.store()
    n, m = c.app.links.services["netbox"], re.match(r"^/(?:(export|records)|([0-9a-f]{12}))$", rest)
    _sure(n.on, "the connection to NetBox is turned off")
    may = allowed(c.who, "netbox")
    if c.method == "GET" and (not rest or m and m.group(1) == "export"):
        kind, state = c.get("kind"), c.get("state", "open")
        _sure(kind in ("",) + tuple(k for k, _ in netbox.KINDS) and state in ("",) + tuple(k for k, _ in netbox.STAGES))
        if m:
            return c.handler.send_file("netbox-differences.csv", "text/csv; charset=utf-8", n.export(q=c.get("q"), kind=kind, state=state).encode())
        return dict(n.search(c.get("q"), kind, state, c.number("device"), c.number("page", 0, 0, 100000), c.now), may=may)
    if not m:
        return MISSING
    if c.method == "GET" and m.group(1):
        return n.inventory(c.get("kind", "record"), c.get("q"), c.number("page", 0, 0, 100000), c.now)
    if c.method == "POST" and m.group(2):
        c.need("netbox")
        n.decide(c.who["name"], m.group(2), c.body(), c.now)
    elif c.method != "GET":
        return MISSING
    return n.detail(m.group(2), may)


def _glpi(c, rest):
    """Comparing with GLPI. Looking is part of the list of devices; taking something over needs a permission of its own, and so do the names of persons."""
    c.need("devices")
    c.store()
    links, people, may = c.app.links, allowed(c.who, "people"), allowed(c.who, "glpi")
    g, who = links.services["glpi"], c.who["name"]
    if c.method == "GET" and rest == "/history":
        return dict(inventory.history(links, people, c.number("page", 0, 0, 100000), c.number("device")) if links.used() else {"batches": [], "total": 0, "page": 0, "pages": 0}, now=c.now, may=may)
    if c.method == "POST" and rest == "/undo":             # also when the connection is turned off
        c.need("glpi")
        return inventory.undo(links, who, c.body(), c.now)
    _sure(g.on, "the connection to GLPI is turned off")
    if rest.startswith("/phones"):
        from . import phone_match
        c.need("glpi")
        c.need("connections")
        if c.method == "GET" and rest == "/phones":
            return phone_match.status(links)
        if c.method == "POST" and rest in ("/phones/preview", "/phones/apply", "/phones/disable"):
            return phone_match.process(links, who, rest.split("/")[-1], c.body(2 << 20), people, c.now)
    if rest.startswith(("/network", "/rules")) or rest == "/cancel":
        return _addresses(c, rest, links, g, who, people, may)
    if c.method == "GET" and not rest:
        return dict(inventory.search(links, c.get("kind", "confirmed"), c.get("q"), c.number("page", 0, 0, 100000), people, c.now), may=may, people=people)
    if c.method == "GET" and rest == "/pair":
        return dict(inventory.pair(links, c.number("device"), c.get("ref"), people, c.now), may=may, people=people)
    if c.method == "GET" and rest == "/import":
        return dict(glpi_import.page(links, people, c.now, c.get("q"), c.get("group"), c.get("do"), c.number("page", 0, 0, 100000)), may=may, people=people)
    if c.method == "GET" and rest == "/import/run":
        c.need("glpi")
        return dict(run=glpi_import.shown(g.importing), now=c.now)
    if c.method == "POST" and rest == "/import/preview":
        c.need("glpi")
        return glpi_import.preview(links, people, c.body(2 << 20), c.now)
    if c.method == "POST" and rest == "/import":
        c.need("glpi")
        return glpi_import.launch(links, who, c.body(2 << 20), c.now)
    if c.method == "POST" and rest in ("/preview", "/apply", "/ignore", "/link", "/now"):
        c.need("glpi")
        body = c.body(1 << 20)
        if rest == "/preview":
            return inventory.preview(links, body, people, c.now)[0]
        if rest == "/apply":
            return inventory.apply(links, who, body, c.now)
        if rest == "/now":
            links.hurry(g)
        elif rest == "/link":
            return {"ok": True, "device": inventory.associate(links, who, body, c.now)}
        else:
            inventory.ignore(links, who, body, c.now)
        return {"ok": True}
    return MISSING


def _addresses(c, rest, links, g, who, people, may):
    """Repairing network information, and the networks with fixed addresses. Looking is part of the list of devices; everything else needs the permission for GLPI, and the networks that of the connections as well."""
    asked = lambda: dict({k: c.get(k) for k in ("q", "state", "flag", "group", "location", "sort", "order")}, high=c.get("high") == "1", page=c.number("page", 0, 0, 100000))          # noqa: E731
    if c.method == "GET" and rest == "/network":
        return dict(repair.page(links, asked(), c.now), may=may)
    if c.method == "GET" and rest == "/network/export":
        return c.handler.send_file("netmedic-network-repair.csv", "text/csv; charset=utf-8", repair.export(links, asked(), c.now).encode())
    c.need("glpi")
    if c.method == "GET" and rest == "/network/pick":
        return repair.pick(links, asked(), c.now)
    if c.method == "GET" and rest == "/network/run":
        return {"run": repair.progress(g.repairing), "now": c.now}
    if c.method == "POST" and rest == "/network/preview":
        return repair.preview(links, c.body(2 << 20), c.now)
    if c.method == "POST" and rest == "/network/repair":
        return repair.launch(links, who, c.body(2 << 20), c.now)
    if c.method == "POST" and rest == "/network/stop":
        c.body()
        if g.repairing and g.repairing["running"]:
            g.repairing["stop"] = True
        return {"ok": True}
    if c.method == "POST" and rest == "/network/ignore":
        return repair.ignore(links, who, c.body(2 << 20), c.now)
    if c.method == "POST" and rest == "/network/read":
        c.body()
        netinfo.again(links, who)
        return {"ok": True}
    if c.method == "POST" and rest == "/cancel":
        c.body()
        g.cancel(who)
        return {"ok": True}
    m = re.match(r"^/rules(?:/(\d{1,9})(?:/(preview|apply))?)?$", rest)
    if not m:
        return MISSING
    c.need("connections")
    key, what = int(m.group(1)) if m.group(1) else None, m.group(2)
    if c.method == "GET" and not key:
        return dict(netrules.view(links), now=c.now)
    if c.method == "GET" and what == "preview":
        return netrules.preview(links, key, people, c.now)
    if c.method == "POST" and what == "apply":
        return netrules.apply(links, who, key, c.body(2 << 20), c.now)
    if c.method == "POST" and not what:
        netrules.save(links, who, c.body(1 << 20), c.now, key)
        return dict(netrules.view(links), now=c.now)
    if c.method == "DELETE" and key and not what:
        netrules.delete(links, who, key)
        return dict(netrules.view(links), now=c.now)
    return MISSING


def _tickets(c, rest):
    """Tickets in Zoho Desk. Reading needs the technical details, making them and writing notes a permission of its own."""
    c.need("technical details")
    store, d = c.store(), c.app.links.services["desk"]
    _sure(d.on, "the connection to Zoho Desk is turned off")
    names, may = c.names if c.names.only is not None else None, allowed(c.who, "tickets")
    if rest in ("/draft", "/about", "", "/link") and (rest or c.method == "POST"):
        body = c.body(LONG) if c.method == "POST" else {"kind": c.get("kind"), "ref": c.get("ref")}
        _sure(isinstance(body, dict) and isinstance(body.get("ref"), str) and body.get("kind") in desk.tickettext.KINDS)
        kind, ref, run = body["kind"], body["ref"], None
        if kind == "run":
            job = c.app.jobs.get(ref)
            _sure(job and job.ended and (allowed(c.who, "all runs") or job.owner == c.who["name"]), "that run is no longer available")
            run = job.record()
        if kind == "case":
            _sure(re.match(r"^\d{1,12}$", ref))
            incidents.visible(store, int(ref), c.names)
        if c.method == "GET":
            if rest == "/about":
                return dict(d.related(kind, ref, c.now, run), may=may)
            c.need("tickets")
            return d.draft(kind, ref, c.now, run) if rest else MISSING
        c.need("tickets")
        if rest == "/link":
            _sure(set(body) == {"kind", "ref", "number"})
            return d.detail(d.link(c.who["name"], kind, ref, body["number"], c.now, run))
        return d.detail(d.create(c.who["name"], body, c.now, run)) if not rest else MISSING
    if c.method == "GET" and not rest:
        state = c.get("state", "open")
        _sure(state in ("open", "closed", "all", "unsent"))
        return dict(d.search(c.names, c.get("q"), state, c.number("device"), c.number("page", 0, 0, 100000), c.now), may=may)
    if c.method == "GET" and rest == "/widget":
        return d.widget(c.names)
    m = re.match(r"^/(\d{1,12})$", rest)
    if not m or c.method not in ("GET", "POST"):
        return MISSING
    tid = int(m.group(1))
    page = lambda: dict(d.detail(tid, names), may=may)
    if c.method == "POST":
        page()                                             # may this person see it?
        c.need("tickets")
        body = c.body()
        _sure(isinstance(body, dict) and len(body) == 1)
        if "note" in body:
            d.note(c.who["name"], tid, body["note"], c.now)
        elif "terminal" in body:
            d.attach(c.who["name"], tid, body["terminal"], c.now)
        elif body.get("look") is True:
            d.look_at(d.one(tid), c.now) if d.one(tid)["ref"] else None
        elif body.get("withdraw") is True:
            d.withdraw(c.who["name"], tid, c.now)
        else:
            _sure(False)
    return page()


def _about(c, rest):
    """Everything about one device, or what other systems knew at the time of an incident."""
    c.need("technical details")
    store, m = c.store(), re.match(r"^/(case/)?(\d{1,12})$", rest)
    if not m or c.method not in ("GET", "POST") or m.group(1) and c.method == "POST":
        return MISSING
    key = int(m.group(2))
    if m.group(1):
        incidents.visible(store, key, c.names)
        return about.case(c.app, key, c.now)
    c.need("devices")
    if c.method == "POST":
        body = c.body()
        if isinstance(body, dict) and body.get("service") == "glpi":
            c.need("glpi")
        now = about.choose(c.app, c.who, key, body, c.now)
        if now != key:
            return dict(about.device(c.app, c.who, now, c.now), moved=now)
    return about.device(c.app, c.who, key, c.now)


def _wazuh(c, rest):
    c.need("technical details")
    x = c.app.links.services["wazuh"]
    if c.method == "GET" and rest == "/status":
        return x.state()
    if c.method == "GET" and re.fullmatch(r"/device/[0-9]{1,15}", rest):
        c.need("devices")
        return x.page(c.now, True, int(rest.split("/")[-1]))["rows"]
    if c.method == "POST" and re.fullmatch(r"/([0-9]{1,15}|many)", rest):
        c.need("incidents")
        body = c.body()
        _sure(isinstance(body, dict))
        x.change(body.get("ids") if rest == "/many" else int(rest[1:]), body.get("action"), c.who["name"], c.now, body.get("until", "day"))
    elif rest or c.method != "GET":
        return MISSING
    return x.page(c.now, allowed(c.who, "devices"))


ROUTES = {"wazuh": _wazuh, "about": _about, "connections": _connections, "ports": _ports, "traps": _traps, "logs": _logs, "traffic": _traffic, "zabbix": _zabbix, "netbox": _netbox, "glpi": _glpi, "tickets": _tickets}
