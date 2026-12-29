"""What the new API of GLPI tells about the network: hardware addresses and IP addresses.

No address of the new API lists the network ports of an asset (GLPI 11.0 to 12.0). Its GraphQL part does, from version 2.2 on, with
their hardware addresses but without IP addresses. It knows questions only: there is no way to change anything with it. The OAuth
client needs the scope "graphql" for it, besides "api". IP addresses come from two other places, both from version 2.3 on:
the list of the GLPI agents says from which address each one has reported, and the last inventory of an agent has the addresses of
every network card. That file also names users and programs, so it is only read if an administrator wants it, and nothing else of it is kept.
"""
import re

from . import unify
from .connections import Refused

SIZE = 500                                             # ports in one answer
MOST = 200000
SCOPE = "the OAuth client in GLPI does not have the scope \"graphql\". Tick it there as well, and press \"Connect to GLPI\" again"


def ask_ports(c, kinds, start, size):
    """([port], how many there are). The only request that is not a GET, and it is a question too."""
    where = "%s/GraphQL" % c.base
    question = "{ NetworkPort(filter: \"itemtype=in=(%s)\", sort: \"id\", start: %d, limit: %d) { id itemtype items_id name mac instantiation_type is_deleted } }" % (",".join(k for k in kinds if re.match(r"^[A-Za-z]+$", k)), start, size)
    status, headers, answer = c._get(where, data={"query": question})
    if status not in (200, 206):
        raise c._trouble(status, headers, answer, "GraphQL")
    got = (answer.get("data") or {}).get("NetworkPort") if isinstance(answer, dict) else None
    if not isinstance(got, list):
        raise c.refused("GLPI does not tell the network ports", 403)
    m = re.search(r"/(\d+)\s*$", headers.get("Content-Range") or "")
    pages = ((answer.get("extensions") or {}).get("pagination") or {}).get("NetworkPort") or {}
    return [x for x in got if isinstance(x, dict)], int(m.group(1)) if m else pages.get("total_count") if isinstance(pages.get("total_count"), int) else None


def ports(c, kinds):
    """{ref: [network card]} of all assets of these kinds. What cannot be read is only missing; c.network says why."""
    from .glpi_api import nic
    out, at, kinds = {}, 0, [k for k in kinds if k != "Monitor"]
    if not kinds:
        return out
    if not c.at_least(2, 2):
        c.network["ports"] = "This version of the API does not tell to which asset a network port belongs"
        return out
    try:
        while at < MOST:
            rows, total = ask_ports(c, kinds, at, SIZE)
            for x in rows:
                if not x.get("is_deleted") and x.get("instantiation_type") != "NetworkPortLocal":
                    n = nic(x.get("name"), x.get("mac"), (), "", str(x.get("instantiation_type") or "").replace("NetworkPort", "").lower())
                    if n["mac"]:
                        out.setdefault("%s:%s" % (x.get("itemtype"), x.get("items_id")), []).append(n)
            at += SIZE
            if not rows or (at >= total if total is not None else len(rows) < SIZE):
                break
        c.network["ports"] = ""
    except Refused as e:
        if e.status not in (400, 403, 404):
            raise
        c.network["ports"] = SCOPE if e.code == "scope" else "the user of NetMedic may not read them, or this GLPI does not have them"
        c.hide("network ports")
    return {ref: n[:600] for ref, n in out.items()}


def agents(c):
    """{ref: {"id", "nics"}} of the assets on which a GLPI agent runs. An address that several of them have is one of a router on the way, and says nothing."""
    from .glpi_api import nic, number
    if not c.at_least(2, 3):
        c.network["agents"] = "Only version 2.3 of the API and newer ones tell the addresses of the agents"
        return {}
    try:
        rows = [x for x in c.pages("Inventory/Agent").values() if x.get("itemtype") and number(x.get("items_id"))]
        c.network["agents"] = ""
    except Refused as e:
        if e.status not in (400, 403, 404):
            raise
        c.network["agents"] = "the user of NetMedic may not read the agents"
        return {}
    at = [unify.plain_ip(x.get("remote_address")) for x in rows]
    return {"%s:%d" % (x["itemtype"], number(x["items_id"])): {"id": x["id"], "nics": [nic("GLPI agent", "", [ip], "", "agent")] if ip and at.count(ip) == 1 else []} for x, ip in zip(rows, at)}


def filed(c, agent):
    """The network cards in the last inventory of an agent, or [] if there is none that can be read. Everything else in it is dropped here."""
    from .glpi_api import nic
    if "InventoryFile" in c.gone:
        return []
    try:
        got = c.call("Inventory/Agent/%d/InventoryFile" % agent)[0]
    except Refused as e:
        if e.status not in (400, 403, 404):
            raise
        if e.status == 403:
            c.gone.add("InventoryFile")
            c.hide("inventory files")
        return []
    inside = got.get("content") if isinstance(got, dict) else None
    rows = inside.get("networks") if isinstance(inside, dict) else None
    out = []
    for x in rows if isinstance(rows, list) else ():
        if isinstance(x, dict):
            n = nic(x.get("description"), x.get("mac") or x.get("macaddr"), [x.get("ipaddress"), x.get("ipaddress6")], "", str(x.get("type") or "")[:20].lower())
            n["virtual"] = n["virtual"] or x.get("virtualdev") in (True, 1, "1")
            if n["mac"] and n["ips"] or n["mac"] and not n["virtual"]:
                out.append(n)
    return merged(out)[:100]


def merged(*lists):
    """The same card from several places is one card. An address without a card stays apart: which one it belongs to is not known."""
    out, by = [], {}
    for n in (n for rows in lists for n in rows):
        old = by.get(n["mac"]) if n["mac"] else None
        if old:
            old["ips"] = list(dict.fromkeys(old["ips"] + n["ips"]))[:20]
            old["virtual"], old["name"], old["host"], old["kind"] = old["virtual"] or n["virtual"], old["name"] or n["name"], old["host"] or n["host"], old["kind"] or n["kind"]
            old.update({k: n[k] for k in ("port", "far", "nets", "vlans", "at") if k in n and k not in old})
        elif n["mac"] or not set(n["ips"]) <= {ip for x in out for ip in x["ips"]}:
            out.append(dict(n))
            by[n["mac"]] = out[-1]
    return out


def tried(c, kinds):
    """[(works, words)] for Test Connection: what this GLPI tells about the network."""
    out, kinds = [], [k for k in kinds if k != "Monitor"]
    if c.at_least(2, 2) and kinds:
        try:
            out.append((True, "Network ports with their hardware addresses: %s" % ask_ports(c, kinds, 0, 1)[1]))
        except Refused as e:
            if e.status not in (400, 403, 404):
                raise
            out.append((None, "Hardware addresses are only known of the network cards of computers: %s" % (SCOPE if e.code == "scope" else "the user of NetMedic may not read network ports")))
    else:
        out.append((None, "This version of the API tells hardware addresses only of the network cards of an asset"))
    try:
        if not c.at_least(2, 3):
            raise Refused("", 404)
        c.call("Inventory/Agent", [("start", 0), ("limit", 1)])
        out.append((True, "IP addresses of assets with a GLPI agent are available here. In this mode the new API does not tell them of others."))
    except Refused as e:
        if e.status not in (400, 403, 404):
            raise
        out.append((None, "The new API only provides IP addresses through GLPI agents%s. Devices are found by hardware address, serial number and host name" % (", which this user may not read (right: Agent)" if c.at_least(2, 3) else ", from version 2.3 on")))
    return out
