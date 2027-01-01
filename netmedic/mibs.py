"""What can be read from a device with SNMP: its identity, its ports, its health. Only reading; nothing here knows how to write.

Standard objects (MIB-II, IF-MIB, EtherLike, BRIDGE, Q-BRIDGE, LLDP, POWER-ETHERNET, ENTITY, HOST-RESOURCES, UPS-MIB,
Printer-MIB) are used wherever a device has them. What only the manufacturer describes is read by a profile. No device has everything: what it does
not report is listed as missing and never guessed.
"""
import re

from .snmp import SnmpError, text

SYS, IF, IFX = "1.3.6.1.2.1.1.", "1.3.6.1.2.1.2.2.1.", "1.3.6.1.2.1.31.1.1.1."
BRIDGE, POE, LLDP, ENTITY, SENSOR, HOST, UPS = "1.3.6.1.2.1.17.", "1.3.6.1.2.1.105.1.", "1.0.8802.1.1.2.1.", "1.3.6.1.2.1.47.1.1.1.1.", "1.3.6.1.2.1.99.1.1.1.", "1.3.6.1.2.1.25.", "1.3.6.1.2.1.33.1."
CISCO, APC, EATON, SYNOLOGY, IDRAC, UBNT, UCD = "1.3.6.1.4.1.9.9.", "1.3.6.1.4.1.318.1.1.1.", "1.3.6.1.4.1.534.1.", "1.3.6.1.4.1.6574.", "1.3.6.1.4.1.674.10892.5.", "1.3.6.1.4.1.41112.1.6.3.", "1.3.6.1.4.1.2021.4."
VENDORS = [("", "Find out by itself"), ("standard", "Only standard objects"), ("cisco", "Cisco"), ("meraki", "Cisco Meraki"), ("ubiquiti", "Ubiquiti"), ("apc", "APC"), ("eaton", "Eaton"), ("dell", "Dell"), ("synology", "Synology")]
MAKERS = {9: "cisco", 29671: "meraki", 41112: "ubiquiti", 10002: "ubiquiti", 318: "apc", 534: "eaton", 674: "dell", 6574: "synology"}
WRAP = 2 ** 32
# What a page can show, and what to call it when a device does not report it
PARTS = [("ports", "Ports"), ("counters", "Traffic counters"), ("duplex", "Duplex"), ("vlans", "VLANs"), ("poe", "Power over Ethernet"), ("neighbours", "Neighbours (LLDP or CDP)"), ("addresses", "Hardware addresses behind each port"), ("cpu", "Processor"), ("memory", "Memory"),
         ("temperature", "Temperature"), ("fan", "Fans"), ("power", "Power supplies"), ("battery", "Battery (UPS)")]
PRINTER, NO_PRINTERS = "1.3.6.1.2.1.43.", ("cisco", "meraki", "ubiquiti", "apc", "eaton", "synology")          # those are not asked for toner
PORT_TYPES = {6, 26, 62, 69, 117}                      # Ethernet in all its kinds
NOT_PORTS = re.compile(r"(?i)^(vlan|vl\d|loopback|lo\d*$|null|nu\d|stack|cpu|bluetooth|unrouted|port-?channel|po\d|bond|lag|trk|ae\d|br-|br\d|bridge|virbr|veth|docker|tun|tap|sit|wg|ovs|cali|flannel|irb|mgmt_vlan|app|ap\d)")


# --- identity ------------------------------------------------------------------------------------------------------------------

def identify(s, wanted=""):
    """{"name", "text", "object", "uptime", "place", "vendor"}; uptime in seconds, ticks as the device counts them."""
    got = s.get(*[SYS + x for x in ("1.0", "2.0", "3.0", "5.0", "6.0")] + ["1.3.6.1.6.3.10.2.1.3.0"])
    ticks = got.get(SYS + "3.0")
    if ticks is None and not got:
        raise SnmpError("level", "%s answers, but shows nothing: check which part of its data (view) this access may read" % s.ip)
    number = got.get(SYS + "2.0") or ""
    m = re.match(r"^1\.3\.6\.1\.4\.1\.(\d+)", number)
    words, vendor = text(got.get(SYS + "1.0")) or "", wanted
    if not vendor:
        vendor = MAKERS.get(int(m.group(1)) if m else 0, "")
        if not vendor and re.search(r"(?i)unifi|edgeswitch|\bUSW-|\bubnt\b", words):
            vendor = "ubiquiti"
        elif not vendor and (not m or m.group(1) == "8072") and s.get(SYNOLOGY + "1.5.1.0"):
            vendor = "synology"                            # these call themselves a Linux machine
    age = got.get("1.3.6.1.6.3.10.2.1.3.0")                # the clock of version 3 does not start over after 497 days, as the usual one does
    uptime = None if ticks is None else ticks / 100.0
    if uptime is not None and isinstance(age, int) and age > uptime + 60 and abs((age * 100 - ticks + WRAP // 2) % WRAP - WRAP // 2) < 30000:
        uptime = float(age)
    return {"name": text(got.get(SYS + "5.0")) or "", "text": words[:300], "object": number, "ticks": ticks, "uptime": uptime, "place": text(got.get(SYS + "6.0")) or "", "vendor": vendor or "standard"}


def hardware(s, who):
    """{"maker", "model", "serial", "version"} as far as the device tells them."""
    out, v = {}, who["vendor"]
    take = lambda **oids: out.update({k: str(text(x)).strip()[:100] for k, x in zip(oids, map(s.get(*oids.values()).get, oids.values())) if x not in (None, b"")})
    if v == "apc":
        out["maker"] = "APC"
        take(model=APC + "1.1.1.0", version=APC + "1.2.1.0", serial=APC + "1.2.3.0")
    elif v == "eaton":
        take(maker=EATON + "1.1.0", model=EATON + "1.2.0", version=EATON + "1.3.0", serial=EATON + "1.6.0")
    elif v == "synology":
        out["maker"] = "Synology"
        take(model=SYNOLOGY + "1.5.1.0", serial=SYNOLOGY + "1.5.2.0", version=SYNOLOGY + "1.5.3.0")
    elif v == "dell":
        out["maker"] = "Dell"
        take(model=IDRAC + "1.3.12.0", serial=IDRAC + "1.3.2.0", version=IDRAC + "1.1.8.0")
    elif v == "ubiquiti":
        out["maker"] = "Ubiquiti"
        take(model=UBNT + "3.0", version=UBNT + "6.0")
    if not out.get("model"):
        t = s.columns(*[ENTITY + c for c in ("5", "7", "9", "10", "11", "12", "13", "2")])
        kinds = t[ENTITY + "5"]
        # the first whole device: a chassis, or a module where there is none; in a stack all have the same version
        for i in sorted(kinds, key=lambda i: ({3: 0, 11: 2, 9: 1}.get(kinds[i], 3), int(i))):
            read = lambda c: str(text(t[ENTITY + c].get(i)) or "").strip()[:100]
            if kinds[i] in (3, 9) and (read("13") or read("11")):
                for key, value in (("model", read("13") or read("2")), ("serial", read("11")), ("version", read("10") or read("9")), ("maker", read("12"))):
                    if value and not out.get(key):
                        out[key] = value
                break
    if not out.get("model"):
        take(maker=UPS + "1.1.0", model=UPS + "1.2.0", version=UPS + "1.3.0")
    if not out.get("maker") and v not in ("standard",):
        out["maker"] = dict(VENDORS).get(v)
    return out


# --- ports ------------------------------------------------------------------------------------------------------------------------

QUICK = {"admin": IF + "7", "oper": IF + "8", "change": IF + "9", "in_discards": IF + "13", "in_errors": IF + "14", "out_discards": IF + "19", "out_errors": IF + "20", "speed": IF + "5", "in32": IF + "10", "out32": IF + "16",
         "in64": IFX + "6", "out64": IFX + "10", "mbit": IFX + "15", "reset": IFX + "19"}


def counters(s):
    """What changes all the time: {ifIndex: {...}}. Traffic counters have 64 bits where the device has them; "wide" says so."""
    t, out = s.columns(*QUICK.values()), {}
    for name, root in QUICK.items():
        for i, v in t[root].items():
            if i.isdigit() and isinstance(v, int):
                out.setdefault(int(i), {})[name] = v
    for r in out.values():
        r["wide"] = "in64" in r and "out64" in r
        r["in"], r["out"] = (r.get("in64"), r.get("out64")) if r["wide"] else (r.get("in32"), r.get("out32"))
        mbit = r.get("mbit") or 0
        r["speed"] = mbit * 1000000 if mbit else r.get("speed") if r.get("speed") and r["speed"] < WRAP - 1 else None         # bits per second
        for k in ("in64", "out64", "in32", "out32", "mbit"):
            r.pop(k, None)
    return {i: r for i, r in out.items() if "oper" in r}


def spot(name):
    """(kind, unit, module, number) of a port, read from its name: Gi1/0/12, ge-0/0/12, Ethernet1/12, "Slot: 0 Port: 12", port12, eth0. None if it has no number."""
    m = re.search(r"(?i)slot:?\s*(\d+)\s*port:?\s*(\d+)", name)
    if m:
        return "", int(m.group(1)), 0, int(m.group(2))
    m = re.match(r"^(.*?)[\s_-]*(\d+(?:[/:.]\d+)*)\s*$", name.strip())
    if not m:
        return None
    kind, numbers = m.group(1).strip().lower(), [int(x) for x in re.split(r"[/:.]", m.group(2))]
    if len(numbers) >= 3:
        return kind, numbers[0], numbers[1], numbers[2] if len(numbers) == 3 else numbers[2] * 100 + numbers[3]
    return (kind, numbers[0], 0, numbers[1]) if len(numbers) == 2 else (kind, 0, 0, numbers[0])


def names(s):
    """What seldom changes: {ifIndex: {"name", "label", "alias", "type", "mac", "port": is it a socket that one can touch?}}."""
    t, out = s.columns(IF + "2", IF + "3", IF + "6", IFX + "1", IFX + "18", IFX + "17"), {}
    for i, label in list(t[IF + "2"].items()) + [(i, v) for i, v in t[IFX + "1"].items() if i not in t[IF + "2"]]:
        if not i.isdigit():
            continue
        label, short, alias, mac = str(text(label) or ""), str(text(t[IFX + "1"].get(i)) or ""), text(t[IFX + "18"].get(i)) or "", t[IF + "6"].get(i)
        name = (short or label).strip()[:60] or "Port %s" % i
        real = t[IFX + "17"].get(i)                        # ifConnectorPresent: 1 yes, 2 no
        plug = t[IF + "3"].get(i) in PORT_TYPES and not NOT_PORTS.match(name) and not NOT_PORTS.match(label) and real != 2
        out[int(i)] = {"name": name, "label": label.strip()[:100], "alias": str(alias).strip()[:100], "type": t[IF + "3"].get(i), "mac": ":".join("%02x" % b for b in mac) if isinstance(mac, bytes) and len(mac) == 6 else None, "port": plug}
    seen = {}
    for i in sorted(out):                                  # the name is what a port is known by later, so it has to be unique
        n = out[i]["name"]
        seen[n] = seen.get(n, 0) + 1
        if seen[n] > 1:
            out[i]["name"] = "%s (%d)" % (n[:50], i)
    return out


def duplex(s):
    return {int(i): {2: "half", 3: "full"}.get(v) for i, v in s.columns("1.3.6.1.2.1.10.7.2.1.19").popitem()[1].items() if i.isdigit()}


def _bits(b):
    """The numbers of the ports in a bitmap: the first bit is port 1."""
    return {8 * n + i + 1 for n, x in enumerate(b if isinstance(b, bytes) else b"") for i in range(8) if x & 0x80 >> i}


def bridge_ports(s):
    """{number of the bridge port: ifIndex}."""
    return {int(k): v for k, v in s.columns(BRIDGE + "1.4.1.2").popitem()[1].items() if k.isdigit() and isinstance(v, int)}


def vlans(s, who, bridge):
    """{ifIndex: {"vlan": the untagged one, "tagged": [...]}}, and {number: name}."""
    out, t = {}, s.columns(*[BRIDGE + "7.1.4." + x for x in ("5.1.1", "3.1.1", "2.1.4", "2.1.5", "3.1.2", "3.1.4")])
    called = {int(k): str(text(v))[:60] for k, v in t[BRIDGE + "7.1.4.3.1.1"].items() if k.isdigit()}
    for p, v in t[BRIDGE + "7.1.4.5.1.1"].items():
        if p.isdigit() and int(p) in bridge:
            out[bridge[int(p)]] = {"vlan": v, "tagged": []}
    # the present membership is indexed by time and VLAN, the configured one by VLAN alone
    member, plain = {int(k.rsplit(".", 1)[1]): v for k, v in t[BRIDGE + "7.1.4.2.1.4"].items() if "." in k}, {int(k.rsplit(".", 1)[1]): v for k, v in t[BRIDGE + "7.1.4.2.1.5"].items() if "." in k}
    if not member:
        member, plain = ({int(k): v for k, v in t[BRIDGE + "7.1.4.3.1." + c].items() if k.isdigit()} for c in ("2", "4"))
    for vlan, bits in member.items():
        for p in _bits(bits) - _bits(plain.get(vlan, b"")):
            if p in bridge and bridge[p] in out:
                out[bridge[p]]["tagged"].append(vlan)
    if who["vendor"] == "cisco" and not out:               # Catalyst switches have tables of their own
        t = s.columns(CISCO + "68.1.2.2.1.2", CISCO + "46.1.3.1.1.4", CISCO + "46.1.6.1.1.14")
        called = {int(k.split(".")[-1]): str(text(v))[:60] for k, v in t[CISCO + "46.1.3.1.1.4"].items()}
        out = {int(i): {"vlan": v, "tagged": []} for i, v in t[CISCO + "68.1.2.2.1.2"].items() if i.isdigit() and v}
        for i, v in t[CISCO + "46.1.6.1.1.14"].items():
            if v == 1 and i.isdigit():
                out[int(i)] = {"vlan": None, "tagged": [], "trunk": True}
    for r in out.values():
        r["tagged"] = sorted(r["tagged"])
    return out, called


def poe(s, who, ports):
    """{ifIndex: {"state", "watts"}} and {"budget", "used", "status"} of the whole device. ports: names()."""
    t = s.columns(POE + "1.1.3", POE + "1.1.6", POE + "3.1.1.2", POE + "3.1.1.3", POE + "3.1.1.4", CISCO + "402.1.2.1.9") if who["vendor"] in ("cisco",) else s.columns(POE + "1.1.3", POE + "1.1.6", POE + "3.1.1.2", POE + "3.1.1.3", POE + "3.1.1.4")
    out, where = {}, {}
    for i, p in sorted(ports.items()):
        at = p["port"] and spot(p["name"])
        if at:
            where.setdefault((at[1], at[3]), i)
            where.setdefault((None, at[3]), i)
    units = {k.split(".")[0] for k in t[POE + "1.1.6"]}
    for k, v in t[POE + "1.1.6"].items():
        group, _, n = k.partition(".")
        if not n.isdigit():
            continue
        # The standard does not say how this number belongs to a port. Usual are its ifIndex, and its number on the unit.
        i = int(n) if int(n) in ports and ports[int(n)]["port"] and int(n) not in {w[1] for w in where if w[0] is None} else where.get((int(group), int(n))) or (where.get((None, int(n))) if len(units) == 1 else None)
        if i is None:
            continue
        watts = t.get(CISCO + "402.1.2.1.9", {}).get(k)
        on = t[POE + "1.1.3"].get(k) != 2
        out[i] = {"state": "off" if not on or v == 1 else {2: "ready", 3: "delivering", 4: "fault", 5: "test", 6: "fault"}.get(v, "unknown"), "watts": round(watts / 1000.0, 1) if isinstance(watts, int) and v == 3 else None}
    main, budget = {}, t[POE + "3.1.1.2"]
    if any(budget.values()):
        used, state = t[POE + "3.1.1.4"], t[POE + "3.1.1.3"]
        main = {"budget": sum(v for v in budget.values() if v), "used": sum(v for v in used.values() if v), "status": "problem" if 3 in state.values() else "healthy", "units": len(budget)}
    return out, main


def neighbours(s, who):
    """{ifIndex or name of the port: {"name", "port", "text", "address", "kind": "uplink", "phone", "access point" or "device"}} from LLDP and CDP."""
    base, out = LLDP + "4.1.1.", {}
    t = s.columns(*[base + c for c in ("5", "7", "8", "9", "10", "12")] + [LLDP + "3.7.1.2", LLDP + "3.7.1.3"])
    local = {k: (t[LLDP + "3.7.1.2"].get(k), v) for k, v in t[LLDP + "3.7.1.3"].items()}
    where = {}
    for k in s.columns(LLDP + "4.2.1.3").popitem()[1] if t[base + "9"] or t[base + "7"] else ():       # time.port.index.subtype.length.address
        p = k.split(".")
        if len(p) == 9 and p[3:5] == ["1", "4"]:
            where.setdefault(".".join(p[:3]), ".".join(p[5:]))
    for k in sorted(set(t[base + "9"]) | set(t[base + "7"])):
        p = k.split(".")
        if len(p) != 3:
            continue
        kind, name = local.get(p[1], (None, None))
        name = text(name) or ""
        caps = t[base + "12"].get(k) or b"\0"
        c = caps[0] if isinstance(caps, bytes) and caps else 0
        port = text(t[base + "7"].get(k)) or ""
        chassis = t[base + "5"].get(k)
        out.setdefault((int(p[1]), str(name), kind), {"name": str(text(t[base + "9"].get(k)) or text(chassis) or "")[:100], "port": str(port if isinstance(port, str) and not re.match(r"^([0-9a-f]{2}:){5}", port) else text(t[base + "8"].get(k)) or port)[:60], "text": str(text(t[base + "10"].get(k)) or "")[:200],
                       "address": where.get(k), "mac": text(chassis) if isinstance(chassis, bytes) and len(chassis) == 6 else None, "kind": "access point" if c & 0x10 else "phone" if c & 0x04 else "uplink" if c & 0x28 else "device", "by": "LLDP"})
    if who["vendor"] in ("cisco", "meraki"):
        base = CISCO + "23.1.2.1.1."
        t = s.columns(*[base + c for c in ("4", "6", "7", "8", "9")])
        for k, name in t[base + "6"].items():
            i = k.split(".")[0]
            caps, a = t[base + "9"].get(k), t[base + "4"].get(k)
            c = int.from_bytes(caps, "big") if isinstance(caps, bytes) else 0
            platform = str(text(t[base + "8"].get(k)) or "")
            out.setdefault((int(i), None, "index"), {"name": str(text(name))[:100], "port": str(text(t[base + "7"].get(k)) or "")[:60], "text": platform[:200], "address": ".".join(map(str, a)) if isinstance(a, bytes) and len(a) == 4 else None, "mac": None,
                           "kind": "phone" if c & 0x80 else "access point" if re.match(r"(?i)^(cisco )?air-|^meraki mr", platform) else "uplink" if c & 0x09 else "device", "by": "CDP"})
    return out


def to_ports(found, ports, bridge):
    """Neighbours by ifIndex. LLDP counts ports in its own way: it may use the name, the number of the bridge port, or the ifIndex."""
    out, named = {}, {}
    for i, p in ports.items():
        for n in (p["name"], p["label"], p["mac"]):
            named.setdefault(n, i)
    for (number, name, kind), x in found.items():
        i = number if kind == "index" else named.get(name) or (int(name) if name and name.isdigit() and int(name) in ports else None) or bridge.get(number) or (number if number in ports else None)
        if i is not None and i not in out:
            out[i] = x
    return out


def learned(s, who, bridge, vlan_numbers=()):
    """{ifIndex: [hardware addresses]} that a switch has seen on each port."""
    out = {}

    def read(q, bridge):
        got, n = q.columns(BRIDGE + "7.1.2.2.1.2", BRIDGE + "4.3.1.2"), 0
        for root, parts in ((BRIDGE + "7.1.2.2.1.2", 7), (BRIDGE + "4.3.1.2", 6)):
            for k, p in got[root].items():
                b = k.split(".")
                if len(b) == parts and p in bridge:
                    mac, n = ":".join("%02x" % int(x) for x in b[-6:]), n + 1
                    if mac not in out.setdefault(bridge[p], []):
                        out[bridge[p]].append(mac)
            if n:
                break
    read(s, bridge)
    if not out and who["vendor"] == "cisco":               # Catalyst switches keep one table for each VLAN and show it to a community or context of its own
        for v in list(vlan_numbers)[:60]:
            if v in range(1002, 1006):
                continue
            access = dict(s.access, context="vlan-%d" % v) if s.version == 3 else dict(s.access, community="%s@%d" % (s.access.get("community", ""), v))
            try:
                with type(s)(s.ip, access, s.port, s.timeout, 1) as q:
                    read(q, bridge_ports(q))
            except SnmpError:
                if not out:
                    break                                  # it does not know this way at all
    return out


# --- health ---------------------------------------------------------------------------------------------------------------------------

def item(group, key, name, value=None, unit="", status="healthy", words=""):
    """One line of the health of a device. status: healthy, attention, problem, or untested if nobody can say."""
    return {"group": group, "key": key, "name": str(name)[:80], "value": value, "unit": unit, "status": status, "text": words}


def health(s, who):
    """[item] of everything that this device tells about itself."""
    out = {"cisco": _cisco, "apc": _apc, "eaton": _eaton, "dell": _dell, "synology": _synology}.get(who["vendor"], lambda s: [])(s)
    have = {x["group"] for x in out}
    if "cpu" not in have or "memory" not in have or "disk" not in have:
        out += [x for x in _host(s) if x["group"] not in have]
    if not {"temperature", "fan"} <= have:
        out += [x for x in _sensors(s) if x["group"] not in have]
    if "battery" not in have:
        out += _ups(s)
    if who["vendor"] not in NO_PRINTERS:
        out += _printer(s)
    return out


def level(now, most, unit):
    """(percent or None, status, words) as the Printer-MIB counts: -3 is "some is left", -2 is "unknown". The box for used toner tells how much room it has left, so less is worse there as well."""
    if not isinstance(now, int) or now in (-1, -2) or now < -3:
        return None, "untested", "Unknown"
    if now == -3:
        return None, "healthy", "Some is left"
    if unit == 19 and not (isinstance(most, int) and most > 0):
        most = 100                                         # it counts in percent
    if not isinstance(most, int) or most <= 0:
        return (0, "healthy", "") if now == 0 else (None, "healthy", "Some is left")
    return min(100, round(100.0 * now / most)), "healthy", ""


def _printer(s):
    """Printer-MIB, RFC 3805: toner, ink and drums, and the paper in the trays."""
    a, b = PRINTER + "11.1.1.", PRINTER + "8.2.1."
    t, out = s.columns(*[a + c for c in ("4", "6", "7", "8", "9")]), []
    order = lambda i: [int(n) for n in i.split(".")]          # noqa: E731
    for i, v in sorted(t[a + "9"].items(), key=lambda x: order(x[0]))[:24]:
        name = str(text(t[a + "6"].get(i)) or "Supply %s" % i.split(".")[-1]).strip("\x00 ")
        share, status, words = level(v, t[a + "8"].get(i), t[a + "7"].get(i))
        if t[a + "4"].get(i) == 4:
            name, words = name + " (room left)", words.replace("Some is left", "Has room left")
        out.append(item("supply", "supply:" + i, name, share, "%" if share is not None else "", status, words))
    if not out:
        return out
    t = s.columns(*[b + c for c in ("2", "8", "9", "10", "13", "18")])
    for i, v in sorted(t[b + "10"].items(), key=lambda x: order(x[0]))[:12]:
        if t[b + "2"].get(i) == 5:                         # the tray for single sheets is empty nearly always
            continue
        share, status, words = level(v, t[b + "9"].get(i), None)
        out.append(item("paper", "paper:" + i, str(text(t[b + "13"].get(i)) or text(t[b + "18"].get(i)) or "Tray %s" % i.split(".")[-1]).strip("\x00 "), share, "%" if share is not None else "", "attention" if share == 0 else status, "Empty" if share == 0 else words))
    return out


def _host(s):
    out, t = [], s.columns(HOST + "3.3.1.2", *[HOST + "2.3.1." + c for c in "23456"])
    load = [v for v in t[HOST + "3.3.1.2"].values() if isinstance(v, int)]
    if load:
        out.append(item("cpu", "cpu", "Processor", round(sum(load) / len(load)), "%"))
    col = lambda c: t[HOST + "2.3.1." + c]
    used = lambda i: col("6").get(i) or 0
    ram = next((i for i, v in col("2").items() if v == HOST + "2.1.2" and col("5").get(i)), None)
    if ram:
        spare = sum(used(i) for i, v in col("3").items() if re.match(r"(?i)^(memory buffers|cached memory)$", str(text(v))) and col("4").get(i) == col("4").get(ram))       # Linux gives these back when programs need them
        out.append(item("memory", "memory", "Memory", round(100.0 * max(0, used(ram) - spare) / col("5")[ram]), "%"))
    for i, v in sorted(col("2").items(), key=lambda x: int(x[0])):
        if v == HOST + "2.1.4" and (col("5").get(i) or 0) * (col("4").get(i) or 0) > 10 ** 8:
            name = str(text(col("3").get(i)) or i)
            if not re.match(r"^/(run|dev|proc|sys|tmp|snap)\b", name) and len([x for x in out if x["group"] == "disk"]) < 12:
                share = round(100.0 * used(i) / col("5")[i])
                out.append(item("disk", "disk:" + name, name, share, "%", "problem" if share >= 98 else "attention" if share >= 92 else "healthy", "Almost full" if share >= 92 else ""))
    if not ram:
        got = s.get(*[UCD + x + ".0" for x in ("5", "6", "14", "15")])
        if got.get(UCD + "5.0"):
            out.append(item("memory", "memory", "Memory", round(100.0 * max(0, got[UCD + "5.0"] - sum(got.get(UCD + x + ".0") or 0 for x in ("6", "14", "15"))) / got[UCD + "5.0"]), "%"))
    return out


def _sensors(s):
    """ENTITY-SENSOR-MIB: temperatures and fans."""
    out, t = [], s.columns(*[SENSOR + c for c in "12345"])
    kinds = t[SENSOR + "1"]
    if not any(v in (8, 10) for v in kinds.values()):
        return out
    called = s.columns(ENTITY + "7", ENTITY + "2")
    for i, kind in sorted(kinds.items(), key=lambda x: int(x[0])):
        v, state = t[SENSOR + "4"].get(i), t[SENSOR + "5"].get(i)
        if kind not in (8, 10) or not isinstance(v, int) or len(out) >= 40:
            continue
        name = text(called[ENTITY + "7"].get(i)) or text(called[ENTITY + "2"].get(i)) or "Sensor %s" % i
        v = v * 10.0 ** (3 * ((t[SENSOR + "2"].get(i) or 9) - 9)) / 10 ** (t[SENSOR + "3"].get(i) or 0)
        if state == 2:
            continue
        broken = state == 3
        out.append(item("temperature", "temperature:" + i, name, None if broken else round(v, 1), "°C", "untested" if broken else "healthy", "The sensor does not work" if broken else "") if kind == 8 else
                   item("fan", "fan:" + i, name, None if broken else round(v), "rpm", "untested" if broken else "problem" if v == 0 else "healthy", "The sensor does not work" if broken else "Does not turn" if v == 0 else ""))
    return out


def _state(table, v):
    """(status, words) of a number that a manufacturer uses."""
    return table.get(v, ("untested", "Unknown state %s" % v))


CISCO_STATES = {1: ("healthy", ""), 2: ("attention", "Warning"), 3: ("problem", "Critical"), 4: ("problem", "Shut down"), 5: ("untested", "Not present"), 6: ("problem", "Does not work")}


def _cisco(s):
    env = CISCO + "13.1."
    t, out = s.columns(*[env + x for x in ("3.1.2", "3.1.3", "3.1.6", "4.1.2", "4.1.3", "5.1.2", "5.1.3")] + [CISCO + "109.1.1.1.1.8", CISCO + "109.1.1.1.1.12", CISCO + "109.1.1.1.1.13", CISCO + "48.1.1.1.2", CISCO + "48.1.1.1.5", CISCO + "48.1.1.1.6"]), []
    load = [v for v in t[CISCO + "109.1.1.1.1.8"].values() if isinstance(v, int)]
    if load:
        out.append(item("cpu", "cpu", "Processor, average of 5 minutes", max(load), "%"))
    used, free = t[CISCO + "109.1.1.1.1.12"], t[CISCO + "109.1.1.1.1.13"]
    share = [100.0 * used[i] / (used[i] + free[i]) for i in used if used[i] and free.get(i)]
    if not share:                                          # older ones: pools of memory
        name, used, free = t[CISCO + "48.1.1.1.2"], t[CISCO + "48.1.1.1.5"], t[CISCO + "48.1.1.1.6"]
        share = [100.0 * used[i] / (used[i] + free[i]) for i in used if used[i] and free.get(i) and re.search(r"(?i)processor", str(text(name.get(i))))]
    if share:
        out.append(item("memory", "memory", "Memory", round(max(share)), "%"))
    for group, names, states, values, unit in (("temperature", "3.1.2", "3.1.6", "3.1.3", "°C"), ("fan", "4.1.2", "4.1.3", None, ""), ("power", "5.1.2", "5.1.3", None, "")):
        for i, v in sorted(t[env + states].items(), key=lambda x: int(x[0])):
            if v == 5:
                continue                                   # an empty slot
            status, words = _state(CISCO_STATES, v)
            out.append(item(group, "%s:%s" % (group, i), text(t[env + names].get(i)) or "%s %s" % (group, i), t[env + values].get(i) if values else None, unit, status, words))
    return out


OUTPUT = {"online": ("healthy", "Mains power"), "battery": ("problem", "Runs on battery"), "bypass": ("attention", "Bypass: the devices are not protected"), "boost": ("healthy", "Mains power, voltage is raised"), "trim": ("healthy", "Mains power, voltage is lowered"), "off": ("problem", "The output is off"), "test": ("healthy", "Self-test")}


def _output(state):
    status, words = OUTPUT.get(state, ("untested", "Unknown state"))
    return dict(item("power", "output", "Power for the devices", None, "", status, words), state=state)


def _battery(charge, seconds, status, words, temperature=None, load=None, volts=None):
    out = [item("battery", "battery", "Battery", None, "", status, words)]
    if isinstance(charge, int) and 0 <= charge <= 100:
        out.append(item("battery", "charge", "Charge", charge, "%"))
    if isinstance(seconds, (int, float)) and 0 <= seconds < 10 ** 7:
        out.append(item("battery", "runtime", "Time that the battery lasts", round(seconds / 60.0), "min"))
    if isinstance(temperature, int) and 0 < temperature < 200:
        out.append(item("temperature", "temperature:battery", "Battery temperature", temperature, "°C"))
    if isinstance(load, int) and 0 <= load <= 300:
        out.append(item("power", "load", "Load", load, "%", "problem" if load > 100 else "attention" if load >= 90 else "healthy", "Overloaded" if load > 100 else "Almost at its limit" if load >= 90 else ""))
    if isinstance(volts, (int, float)) and 0 <= volts < 1000:
        out.append(item("power", "input", "Input voltage", round(volts), "V"))
    return out


def _apc(s):
    g = s.get(*[APC + x for x in ("2.1.1.0", "2.2.1.0", "2.2.2.0", "2.2.3.0", "2.2.4.0", "3.2.1.0", "4.1.1.0", "4.2.3.0")])
    if g.get(APC + "4.1.1.0") is None:
        return []
    state = {2: "online", 3: "battery", 4: "boost", 12: "trim", 6: "bypass", 9: "bypass", 10: "bypass", 16: "bypass", 7: "off", 8: "off", 5: "off", 11: "off", 13: "online", 14: "online", 15: "test", 28: "test"}.get(g[APC + "4.1.1.0"])
    bad = g.get(APC + "2.2.4.0") == 2
    status, words = ("attention", "Replace the battery") if bad else _state({1: ("untested", "Unknown"), 2: ("healthy", "Good"), 3: ("problem", "Almost empty"), 4: ("problem", "Faulty"), 5: ("problem", "No battery")}, g.get(APC + "2.1.1.0"))
    left = g.get(APC + "2.2.3.0")
    return [_output(state)] + _battery(g.get(APC + "2.2.1.0"), left / 100.0 if isinstance(left, int) and left != WRAP - 1 else None, status, words, g.get(APC + "2.2.2.0"), g.get(APC + "4.2.3.0"), g.get(APC + "3.2.1.0"))


def _eaton(s):
    g = s.get(*[EATON + x for x in ("2.1.0", "2.4.0", "2.5.0", "4.1.0", "4.5.0", "3.4.1.2.1")])
    if g.get(EATON + "4.5.0") is None:
        return []
    state = {3: "online", 8: "online", 9: "online", 10: "online", 12: "online", 5: "battery", 4: "bypass", 11: "bypass", 6: "boost", 7: "trim", 2: "off"}.get(g[EATON + "4.5.0"])
    status, words = _state({1: ("healthy", "Charging"), 2: ("attention", "Discharging"), 3: ("healthy", "Good"), 4: ("healthy", "Good"), 5: ("untested", "Unknown"), 6: ("problem", "Disconnected"), 7: ("healthy", "Being tested"), 8: ("attention", "Check the battery")}, g.get(EATON + "2.5.0"))
    return [_output(state)] + _battery(g.get(EATON + "2.4.0"), g.get(EATON + "2.1.0"), status, words, None, g.get(EATON + "4.1.0"), g.get(EATON + "3.4.1.2.1"))


def _ups(s):
    """UPS-MIB, RFC 1628."""
    g = s.get(*[UPS + x for x in ("2.1.0", "2.3.0", "2.4.0", "2.7.0", "4.1.0", "3.3.1.3.1", "4.4.1.5.1")])
    if g.get(UPS + "4.1.0") is None:
        return []
    state = {3: "online", 4: "bypass", 5: "battery", 6: "boost", 7: "trim", 2: "off"}.get(g[UPS + "4.1.0"])
    status, words = _state({1: ("untested", "Unknown"), 2: ("healthy", "Good"), 3: ("problem", "Almost empty"), 4: ("problem", "Empty or faulty")}, g.get(UPS + "2.1.0"))
    left = g.get(UPS + "2.3.0")
    return [_output(state)] + _battery(g.get(UPS + "2.4.0"), left * 60 if isinstance(left, int) else None, status, words, g.get(UPS + "2.7.0"), g.get(UPS + "4.4.1.5.1"), g.get(UPS + "3.3.1.3.1"))


DELL_STATES = {1: ("untested", "Unknown"), 2: ("untested", "Unknown"), 3: ("healthy", ""), 4: ("attention", "Warning"), 5: ("problem", "Critical"), 6: ("problem", "Failed")}
DELL_PROBES = {1: ("untested", "Unknown"), 2: ("untested", "Unknown"), 3: ("healthy", ""), 4: ("attention", "Too high"), 5: ("problem", "Far too high"), 6: ("problem", "Far too high"), 7: ("attention", "Too low"), 8: ("problem", "Far too low"), 9: ("problem", "Far too low"), 10: ("problem", "Failed")}


def _dell(s):
    """The iDRAC of a server. Dell switches have only the standard objects."""
    whole = s.get(IDRAC + "2.1.0").get(IDRAC + "2.1.0")
    if whole is None:
        return []
    out = [item("system", "system", "Whole server", None, "", *_state(DELL_STATES, whole))]
    t = s.columns(*[IDRAC + x for x in ("4.600.12.1.5", "4.600.12.1.8", "4.700.12.1.5", "4.700.12.1.6", "4.700.12.1.8", "4.700.20.1.5", "4.700.20.1.6", "4.700.20.1.8")])
    for group, table, states, value, unit in (("power", "4.600.12.1.", DELL_STATES, None, ""), ("fan", "4.700.12.1.", DELL_PROBES, "6", "rpm"), ("temperature", "4.700.20.1.", DELL_PROBES, "6", "°C")):
        for i, v in sorted(t[IDRAC + table + "5"].items(), key=lambda x: [int(n) for n in x[0].split(".")]):
            n = t[IDRAC + table + "6"].get(i) if value else None
            status, words = _state(states, v)
            out.append(item(group, "%s:%s" % (group, i), text(t[IDRAC + table + "8"].get(i)) or "%s %s" % (group, i), round(n / 10.0, 1) if group == "temperature" and isinstance(n, int) else n, unit, status, words))
    return out


RAID = {1: ("healthy", "Normal"), 11: ("problem", "Degraded: a disk is missing or broken"), 12: ("problem", "Crashed")}
DISK = {1: ("healthy", "Normal"), 2: ("healthy", "Ready, not in use"), 3: ("attention", "Not initialized"), 4: ("problem", "The system partition has failed"), 5: ("problem", "Crashed")}


def _synology(s):
    good, b = {1: ("healthy", ""), 2: ("problem", "Failed")}, SYNOLOGY
    g, out = s.get(*[b + x for x in ("1.1.0", "1.2.0", "1.3.0", "1.4.1.0", "1.4.2.0")]), []
    for oid, group, key, name in (("1.1.0", "system", "system", "Whole system"), ("1.3.0", "power", "power", "Power supply"), ("1.4.1.0", "fan", "fan:system", "System fan"), ("1.4.2.0", "fan", "fan:cpu", "Processor fan")):
        if g.get(b + oid) is not None:
            out.append(item(group, key, name, None, "", *_state(good, g[b + oid])))
    if isinstance(g.get(b + "1.2.0"), int):
        out.append(item("temperature", "temperature", "System temperature", g[b + "1.2.0"], "°C"))
    t = s.columns(*[b + x for x in ("2.1.1.2", "2.1.1.5", "2.1.1.6", "3.1.1.2", "3.1.1.3")])
    for i, v in t[b + "3.1.1.3"].items():
        out.append(item("storage", "raid:" + i, text(t[b + "3.1.1.2"].get(i)) or "Volume", None, "", *RAID.get(v, ("attention", "Being repaired or changed"))))
    for i, v in t[b + "2.1.1.5"].items():
        out.append(item("storage", "drive:" + i, text(t[b + "2.1.1.2"].get(i)) or "Disk", t[b + "2.1.1.6"].get(i), "°C", *_state(DISK, v)))
    return out
