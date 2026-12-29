"""Which of the many addresses of an asset is the one under which NetMedic should look for it, and what kind of device an asset is.

Nothing here asks a system or changes anything. An asset may have several network cards, each with several addresses. One of them
becomes the primary address; the others stay known as secondary ones, together with their interface.
"""
import ipaddress
import re

from . import unify

GROUPS = [("computer", "Desktop computers"), ("laptop", "Laptops"), ("server", "Physical servers"), ("virtual", "Virtual servers and machines"), ("printer", "Printers"), ("scanner", "Network scanners"), ("switch", "Managed switches"), ("router", "Routers"),
          ("firewall", "Firewalls"), ("access_point", "Wireless access points"), ("phone", "VoIP phones"), ("camera", "IP cameras"), ("ups", "UPS systems"), ("storage", "Network storage"), ("other", "Other network equipment")]
NAMES = dict(GROUPS)
# In which kinds of assets of GLPI each category can be. Peripheral is what GLPI calls "Devices".
WHERE = {"computer": ("Computer",), "laptop": ("Computer",), "server": ("Computer",), "virtual": ("Computer",), "printer": ("Printer", "Peripheral"), "scanner": ("Printer", "Peripheral"), "switch": ("NetworkEquipment", "Peripheral"), "router": ("NetworkEquipment", "Peripheral"),
         "firewall": ("NetworkEquipment", "Peripheral"), "access_point": ("NetworkEquipment", "Peripheral"), "phone": ("Phone", "Peripheral"), "camera": ("Peripheral", "NetworkEquipment"), "ups": ("Peripheral", "NetworkEquipment"),
         "storage": ("Computer", "NetworkEquipment", "Peripheral"), "other": ("NetworkEquipment", "Peripheral")}
INFRA = ("switch", "router", "firewall", "access_point", "ups", "storage", "camera")
# The first that fits counts. Only for assets whose kind in GLPI does not say it already.
WORDS = [("scanner", r"scanner|scanning"), ("printer", r"print|copier|multifunction|\bmfp\b"), ("camera", r"camera|cctv|\bnvr\b|\bdvr\b|surveillance"), ("ups", r"\bups\b|uninterruptible|\bpdu\b"), ("firewall", r"firewall|\butm\b|fortigate|sonicwall|palo.?alto|\basa\b"),
         ("access_point", r"access.?point|\bw?aps?\d*\b|wireless|wi-?fi|wlan"), ("storage", r"storage|\bnas\b|\bsan\b|synology|qnap|netapp"), ("switch", r"switch|\bsw\d*\b"), ("router", r"router|gateway|\brtr?\d*\b"), ("phone", r"voip|\bip.?phone|\bsip\b|telephone")]
GUEST = re.compile(r"virtual|vmware|\bkvm\b|qemu|proxmox|hyper-?v|\bvm\b|\bxen\b|\blxc\b|openstack|bhyve", re.I)
# Interfaces that never lead to the machine itself: bridges of containers, tunnels, and what a system has inside.
INSIDE = re.compile(r"docker|\bveth(?!ernet)|\bbr-[0-9a-f]{6,}|virbr|vmnet|\bcni\d|flannel|cali[0-9a-f]{6}|npcap|teredo|isatap|miniport|bluetooth|wi-?fi direct|pseudo", re.I)
APART = re.compile(r"loopback|^lo\d*$|tunnel|\btap\d*\b|\btun\d*\b|vpn|anyconnect|fortinet|globalprotect|pangp|wireguard|\bwg\d|zerotier|tailscale", re.I)
MANAGEMENT = re.compile(r"\bmgmt\d*\b|\bmgt\b|management|\bfxp0\b|\bme0\b|^vlan ?1$|\boob\b", re.I)
BOARD = re.compile(r"\bilo\b|\bidrac\b|\bdrac\b|\bipmi\b|\bbmc\b|\bimm\b|\bxclarity\b", re.I)          # the small computer in a server that turns it on
AGENT = "agent"


def group(a):
    """The category of an asset, one of GROUPS, or "" for what has no network of its own."""
    from . import glpi_import
    kind, words = a["kind"], " ".join((a["type"], a["model"], a["maker"]))
    if kind == "Monitor":
        return ""
    said = lambda *texts: next((k for w in texts for k, pattern in WORDS if re.search(pattern, w, re.I)), "")
    if kind == "Computer":
        if GUEST.search(words):
            return "virtual"
        if said(a["type"], a["model"]) == "storage":
            return "storage"
        g = glpi_import.group_of(a)
        return g if g in ("server", "laptop") else "computer"
    if kind == "Printer":
        return "scanner" if re.search(r"scan", a["type"], re.I) and not re.search(r"print|copier|multi", a["type"], re.I) else "printer"
    if kind == "Phone":
        return "phone" if glpi_import.group_of(a) == "phone" else ""
    return said(a["type"], a["model"], a["host"] if kind == "NetworkEquipment" else "") or "other"


def possible(ip, mask="", v6=False):
    """Can a device be reached under this address? It returns the address in its usual form, or ""."""
    try:
        x = ipaddress.ip_address(str(ip or "").split("/")[0].split("%")[0].strip())
    except ValueError:
        return ""
    if x.is_loopback or x.is_unspecified or x.is_multicast or x.is_link_local or x.version == 6 and not v6 or x.version == 4 and (x.is_reserved or int(x) >> 24 == 0):
        return ""
    if mask and x.version == 4:
        try:
            net = ipaddress.ip_network("%s/%s" % (x, mask), strict=False)
        except ValueError:
            return str(x)
        if net.prefixlen < 31 and x in (net.network_address, net.broadcast_address):
            return ""
    return str(x)


def inside(card, a):
    """Is this interface one that never leads to the machine? Switches and routers are often managed at a loopback or a tunnel interface, so there it counts."""
    if INSIDE.search(card["name"]):
        return True
    return a["kind"] != "NetworkEquipment" and bool(APART.search(card["name"]))


def all_of(a, s, trusted=(), d=None):
    """[{"ip", "mac", "interface", "host", "mask", "gateway", "vlans", "at", "virtual", "why"}] of an asset: its addresses, the best one first. trusted: networks with static addresses for this category; d: its device, if there is one."""
    out, g = [], group(a)
    observed = unify.plain_ip(d["ip"]) if d and d["last"] else ""
    for n, card in enumerate(a["nics"]):
        away = inside(card, a)
        if away and s.get("net_novirtual", True):
            continue
        for m, raw in enumerate(card["ips"]):
            mask, gate, _ = (card.get("nets") or {}).get(raw) or ("", "", "")
            ip = possible(raw, mask, s.get("net_v6"))
            if not ip or any(x["ip"] == ip for x in out):
                continue
            x = ipaddress.ip_address(ip)
            static, board = any(x in net for net in trusted), bool(BOARD.search(card["name"]))
            manage = bool(MANAGEMENT.search(card["name"])) and g in INFRA
            mine = bool(d and d["mac"] and card["mac"] == d["mac"])
            why = "NetMedic sees the device there" if ip == observed else "its interface has the hardware address of the device" if mine else "it belongs to a management interface" if manage else "it is in a trusted static network" if static else "a GLPI agent has reported from there" if card["kind"] == AGENT else "it belongs to a virtual interface" if card["virtual"] else "it is the address of its network port in GLPI"
            out.append({"ip": ip, "mac": card["mac"], "interface": card["name"], "kind": card["kind"], "host": card["host"], "mask": mask, "gateway": gate, "vlans": card.get("vlans") or [], "at": card.get("at"), "virtual": card["virtual"], "why": why,
                        "rank": [ip != observed, x.version, s.get("net_prefer", True) and not mine, away, board and g != "other", not manage, card["virtual"], not static, card["kind"] == AGENT, n, m]})
    return sorted(out, key=lambda x: x["rank"])


def subnet(ip, mask):
    try:
        return str(ipaddress.ip_network("%s/%s" % (ip, mask), strict=False)) if ip and mask else ""
    except ValueError:
        return ""


def order(ip):
    """What a list is sorted by."""
    try:
        x = ipaddress.ip_address(ip)
        return (x.version, int(x), "")
    except ValueError:
        return (9, 0, str(ip or "").lower())


def parse(words, what="address"):
    """[(first, last)] of a text with addresses, ranges (192.0.2.10-192.0.2.20) and networks, one in each line or with commas. Raises ValueError."""
    out = []
    for w in (w.strip() for w in re.split(r"[\n,;]+", words or "") if w.strip()):
        if "-" in w:
            a, b = (ipaddress.ip_address(x.strip()) for x in w.split("-", 1))
            if a.version != b.version or a > b:
                raise ValueError("%s is no range of addresses" % w)
        else:
            net = ipaddress.ip_network(w, strict=False)
            a, b = net[0], net[-1]
        out.append((a, b))
    return out


def among(ip, ranges):
    x = ipaddress.ip_address(ip)
    return any(a.version == x.version and a <= x <= b for a, b in ranges)
