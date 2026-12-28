"""Is this NetMedic ready for SSH? What is right, what is missing, and the texts for an HTTPS proxy in front of it.

Nothing here opens anything: the rules for SSH are in terminal.py and sshclient.py. This only explains them, also over plain HTTP."""
import ipaddress
import os
import re

from . import settings, sshclient, termstore
from .core import UserError
from .signin import trusted

LOCAL = ("127.0.0.1", "::1", "localhost")
NAME = re.compile(r"(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$")


def _item(level, title, text, **more):
    return dict(more, level=level, title=title, text=text)


def https(app, handler, scheme):
    """How this visitor came. scheme: what the browser itself says, "https" or "http"; it only chooses the explanation and never opens anything."""
    peer, proto, title = handler.client_address[0].split("%")[0], handler.headers.get("X-Forwarded-Proto", "").strip().lower(), "HTTPS"
    peer = peer[7:] if peer.startswith("::ffff:") else peer
    if app.secure:
        return _item("ok", title, "This page is encrypted with the certificate of NetMedic.")
    if handler.over_https():
        return _item("ok", title, "This page is encrypted by a proxy that NetMedic trusts.")
    known = trusted(handler.client_address[0], app.access.rules["proxies"])
    if proto == "https" and not known:
        return _item("bad", title, "A proxy at %s says that this page is encrypted, but NetMedic does not trust it yet. If this is your proxy, trust it." % peer, trust=peer)
    if proto == "https":
        return _item("bad", title, "The trusted proxy does not say who the visitor is. It also has to pass on X-Forwarded-For.")
    if scheme == "https":
        return _item("bad", title, "The browser uses HTTPS, but the proxy in front of NetMedic does not say so. It has to pass on X-Forwarded-Proto and X-Forwarded-For.")
    return _item("bad", title, "This page came through your proxy, but without encryption. Open it with https:// at the beginning." if known and proto else "This page is not encrypted (http). Guided diagnostics work, SSH does not. The steps are below.")


def check(app, handler, scheme):
    """Everything that SSH needs, in the order in which it is best put right."""
    s, out = settings.current(), [https(app, handler, scheme)]
    out.append(_item("ok", "Live Terminal", "It is turned on.") if s["terminal"] else _item("bad", "Live Terminal", "It is turned off, also the guided diagnostics.", settings=True))
    out.append(_item("ok", "SSH connections", "They are allowed in the settings.") if s["terminal_ssh"] else _item("bad", "SSH connections", "They are turned off in the settings.", settings=True))
    out.append(_item("ok", "SSH program", "OpenSSH is installed on the server.") if sshclient.installed() else _item("bad", "SSH program", "The OpenSSH client is not installed on the server. The Docker image contains it."))
    lacking = app.terminal.problem or termstore.vault_problem(app.data)
    out.append(_item("warn", "Storing logins", lacking[:1].upper() + lacking[1:].rstrip(".") + ". Connections that ask for the password each time work.") if lacking else _item("ok", "Storing logins", "Passwords and keys are stored encrypted."))
    try:
        own, hosts = sshclient.own_addresses()
        out.append(_item("ok", "Protection of the server", "NetMedic knows its own addresses and refuses SSH to them."))
    except OSError as e:
        hosts = None
        out.append(_item("bad", "Protection of the server", sshclient.BLIND % e))
    if hosts and not s["terminal_blocked"]:
        out.append(_item("warn", "Address of the Docker host", "NetMedic runs in a Docker network of its own, so it cannot know every address of the Docker host. Enter them in the settings under “Addresses that SSH may never reach”.", settings=True))
    bind = handler.server.server_address[0]
    if out[0]["level"] == "ok" and not app.secure and bind not in LOCAL and not hosts:
        out.append(_item("warn", "The way without encryption", "NetMedic can still be opened without encryption at port %d. When HTTPS works for everybody, set NETMEDIC_BIND to 127.0.0.1 in the stack." % handler.server.server_address[1]))
    return {"ready": all(x["level"] != "bad" for x in out), "secure": out[0]["level"] == "ok", "checks": out, "own_network": bool(hosts), "port": handler.server.server_address[1]}


def files(name, port, public, own_network, inside):
    """The texts for Caddy. public: a certificate that every browser knows, for which the name has to be reachable from the internet."""
    name = (name if isinstance(name, str) else "").strip().lower().rstrip(".")
    try:
        name, address = str(ipaddress.IPv4Address(name)), True
    except ValueError:
        address = False
        if not NAME.match(name) or re.fullmatch(r"[\d.]+", name):
            raise UserError("Enter only the name or address of the server, for example netmedic.example.com, without https:// and without a port")
    if type(port) is not int or not 1 <= port <= 65535 or port == inside:
        raise UserError("The port for HTTPS must be a number from 1 to 65535, and not the one that NetMedic uses itself")
    if public and (address or port != 443 or "." not in name):
        raise UserError("A public certificate needs a full name, such as netmedic.example.com, and port 443")
    site, to = "https://" + name + ("" if port == 443 else ":%d" % port), ("netmedic" if own_network else "127.0.0.1") + ":%d" % inside
    ports = ("443:443", "80:80") if public else ("%d:%d" % (port, port),)
    stack = ["  caddy:", "    image: caddy:2", "    container_name: netmedic-caddy", "    restart: unless-stopped"]
    stack += ["    ports: [%s]" % ", ".join('"%s"' % p for p in ports)] if own_network else ["    network_mode: host"]
    stack += ["    command: caddy reverse-proxy --from %s --to %s%s" % (site, to, "" if public else " --internal-certs --disable-redirects"), "    volumes:", "      - caddy:/data"]
    caddyfile = ["{", "\tadmin off"] + ([] if public else ["\tauto_https disable_redirects"]) + (["\tdefault_sni " + name] if address else []) + ["}", "", site + " {"] + ([] if public else ["\ttls internal"]) + ["\treverse_proxy " + to, "}"]
    if not own_network:                                    # a stack of its own: that of NetMedic may come from Git, where nobody can edit it
        stack = ["services:"] + stack + ["", "volumes:", "  caddy:"]
    return {"address": site + "/", "stack": "\n".join(stack) + "\n", "volumes": "  caddy:\n" if own_network else None, "caddyfile": "\n".join(caddyfile) + "\n", "public": bool(public),
            "root": None if public else "docker cp netmedic-caddy:/data/caddy/pki/authorities/local/root.crt netmedic-root.crt"}
