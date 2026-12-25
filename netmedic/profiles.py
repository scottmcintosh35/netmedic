"""Services that an administrator has saved: what they are called, where they are, and how to test them.

Standard users choose one by its name and never see the address. The list lives next to the favorites, in
services.json, and is read by the browser interface and by `netmedic solve --service`.
"""
import json
import os
import re
import secrets

from .core import UserError
from .settings import host_name, web_url, write_json

# type: (label, what the address is, default port, the checks that make sense)
TYPES = {
    "website": ("Website or web application", "Web address", None, ["ping", "tls", "http"]),
    "tcp": ("Server program (TCP port)", "Host name or IP address", None, ["ping"]),
    "host": ("Device that answers ping", "Host name or IP address", None, []),
    "printer": ("Network printer", "Host name or IP address", None, ["ping"]),
    "share": ("Shared folder or file server", "Host name or IP address", 445, ["ping"]),
    "phone": ("Phone system", "Host name or IP address", None, []),
    "vpn": ("VPN server", "Host name or IP address", 443, ["ping"]),
}
CHECKS = {"ping": "Test messages (ping)", "tls": "Certificate", "http": "The page itself"}
ICONS = ["mail", "calculator", "printer", "folder", "server", "phone", "vpn", "cube", "archive", "chart", "globe", "app"]
# What the editor fills in for the usual services: (name, category, icon, type, port, example address, expected status)
TEMPLATES = [
    ("Company Email", "Communication", "mail", "website", None, "https://mail.example.com/", ""),
    ("Accounting Software", "Business", "calculator", "tcp", None, "accounting.example.com", ""),
    ("Network Printer", "Printing", "printer", "printer", None, "printer.example.com", ""),
    ("Shared Drive", "Files", "folder", "share", 445, "files.example.com", ""),
    ("File Server", "Files", "server", "share", 445, "files.example.com", ""),
    ("Phone System", "Communication", "phone", "phone", None, "pbx.example.com", ""),
    ("VPN", "Remote access", "vpn", "vpn", 443, "vpn.example.com", ""),
    ("Proxmox", "Infrastructure", "cube", "website", None, "https://proxmox.example.com:8006/", ""),
    ("Proxmox Backup Server", "Infrastructure", "archive", "website", None, "https://backup.example.com:8007/", ""),
    ("Zabbix", "Infrastructure", "chart", "website", None, "https://zabbix.example.com/", ""),
    ("Internal Website", "Websites", "globe", "website", None, "https://intranet.example.com/", ""),
]
MAX_SERVICES = 100
FIELDS = {"name", "description", "category", "icon", "type", "address", "port", "protocol", "expected", "contains", "timeout", "checks", "instructions", "resources"}


def _text(data, key, limit, required=False):
    v = data.get(key) or ""
    if not isinstance(v, str) or len(v) > limit or re.search(r"[\x00-\x09\x0b-\x1f\x7f]" if key == "instructions" else r"[\x00-\x1f\x7f]", v):
        raise UserError("%s must be text of at most %d characters" % (key, limit))
    if required and not v.strip():
        raise UserError("%s is required" % key)
    return v.strip()


def _number(data, key, low, high):
    v = data.get(key)
    if v in (None, ""):
        return None
    if isinstance(v, bool) or not re.match(r"^\d{1,6}$", str(v)) or not low <= int(v) <= high:
        raise UserError("%s must be a number from %d to %d" % (key, low, high))
    return int(v)


def split_resource(text):
    """host or host:port of a system behind a VPN."""
    m = re.match(r"^(\[[0-9A-Fa-f:.]+\]|[^:\s]+)(?::(\d{1,5}))?$", text)
    if not m or m.group(2) and not 0 < int(m.group(2)) < 65536:
        raise UserError("%s is not a host or host:port" % text[:60])
    return host_name(m.group(1)), int(m.group(2)) if m.group(2) else None


def validate(data):
    """A clean service, or UserError. Nothing that the browser sent is stored unchecked."""
    if not isinstance(data, dict) or set(data) - FIELDS - {"id"}:
        raise UserError("bad request")
    kind = data.get("type")
    if kind not in TYPES:
        raise UserError("choose what kind of service this is")
    _, _, default_port, possible = TYPES[kind]
    out = {"name": _text(data, "name", 60, True), "description": _text(data, "description", 200), "category": _text(data, "category", 40) or "Other", "type": kind,
           "instructions": _text(data, "instructions", 1000), "timeout": _number(data, "timeout", 1, 30)}
    if data.get("icon") not in ICONS + [None, ""]:
        raise UserError("unknown icon")
    out["icon"] = data.get("icon") or "app"
    address = _text(data, "address", 500, True)
    checks = data.get("checks", possible)
    if not isinstance(checks, list) or any(c not in CHECKS for c in checks):
        raise UserError("unknown check")
    out["checks"] = [c for c in possible if c in checks]
    if kind == "website":
        if "://" not in address:
            address = "https://" + address
        out.update(address=web_url(address), port=None)
        if not out["checks"]:
            raise UserError("choose at least one check")
        expected = _text(data, "expected", 60)
        for part in re.split(r"[\s,]+", expected) if expected else ():
            m = re.match(r"^([1-5]\d\d)(?:-([1-5]\d\d))?$", part)
            if not m or m.group(2) and int(m.group(2)) < int(m.group(1)):
                raise UserError("expected response must be status numbers such as 200, 401 or 200-299")
        out.update(expected=expected, contains=_text(data, "contains", 200))
    else:
        out.update(address=host_name(address), port=_number(data, "port", 1, 65535) or default_port)
        if kind == "tcp" and not out["port"]:
            raise UserError("port is required for this kind of service")
    if kind == "vpn":
        if data.get("protocol") not in ("tcp", "udp", None, ""):
            raise UserError("protocol must be tcp or udp")
        out["protocol"] = data.get("protocol") or "tcp"
        resources = data.get("resources") or []
        if isinstance(resources, str):
            resources = [r for r in re.split(r"[\s,;]+", resources) if r]
        if not isinstance(resources, list) or len(resources) > 10 or not all(isinstance(r, str) for r in resources):
            raise UserError("internal systems: at most 10")
        for r in resources:
            split_resource(r)
        out["resources"] = resources
    return out


def path(folder):
    return os.path.join(folder, "services.json")


def load(folder):
    """{id: service}. Damaged entries are left out."""
    try:
        with open(path(folder), encoding="utf-8") as f:
            stored = json.load(f)
    except (OSError, ValueError):
        return {}
    out = {}
    for x in stored if isinstance(stored, list) else ():
        try:
            if re.match(r"^[0-9a-f]{12}$", x["id"]):
                out[x["id"]] = dict(validate(x), id=x["id"])
        except (UserError, KeyError, TypeError):
            pass
    return out


def _store(folder, services):
    write_json(path(folder), list(services.values()))
    return services


def save(folder, data):
    """Add a service, or replace the one with the same id."""
    services = load(folder)
    clean = validate(data)
    key = data.get("id") or None
    if key and key not in services:
        raise UserError("that service no longer exists")
    if not key and len(services) >= MAX_SERVICES:
        raise UserError("there are already %d services" % MAX_SERVICES)
    if any(s["name"].lower() == clean["name"].lower() and i != key for i, s in services.items()):
        raise UserError("there is already a service with this name")
    key = key or secrets.token_hex(6)
    services[key] = dict(clean, id=key)
    _store(folder, services)
    return services[key]


def delete(folder, key):
    services = load(folder)
    if key not in services:
        raise UserError("that service no longer exists")
    del services[key]
    _store(folder, services)


def public(service):
    """What a standard user may know about a service: not where it is."""
    return {k: service[k] for k in ("id", "name", "description", "category", "icon", "type", "instructions")}


def find(key):
    """The service for `netmedic solve --service`, by id or by name."""
    folder = os.environ.get("NETMEDIC_DATA")
    services = load(folder) if folder else {}
    for i, s in services.items():
        if key == i or key.lower() == s["name"].lower():
            return s
    raise UserError("there is no saved service %s%s" % (key, "" if folder else "; set NETMEDIC_DATA to the data folder of the browser interface"))


def describe():
    return {"types": [{"id": k, "label": v[0], "address": v[1], "port": v[2], "checks": v[3]} for k, v in TYPES.items()], "checks": CHECKS, "icons": ICONS,
            "templates": [dict(zip(("name", "category", "icon", "type", "port", "address", "expected"), t)) for t in TEMPLATES]}
