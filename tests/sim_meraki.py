"""A simulated Dashboard API of Cisco Meraki. Nothing leaves this computer.

Addresses, parameters, limits of the pages and fields follow the OpenAPI description that Cisco publishes (github.com/meraki/openapi,
version 1.77.0). Names, serial numbers and addresses are made up.
"""
import datetime
import re
import time

from sim_services import Site

KEY = "0123456789abcdef0123456789abcdef01234567"


def iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


class Meraki(Site):
    """What an administrator with this key sees."""

    def __init__(self, port=0, cert=None):
        self.key, self.limit, self.wait, self.broken, self.hidden = KEY, 0, "1", {}, []          # limit: so many requests get 429 first; broken: {pattern: status}; hidden: patterns that this key may not read
        self.orgs, self.nets, self.devices, self.stacks, self.clients, self.links, self.vpn, self.upgrades, self.vlans, self.alerts, self.spares, self.fails, self.signals = {}, {}, {}, {}, {}, {}, {}, [], {}, [], {}, {}, {}
        self.licence = {"status": "OK", "expirationDate": "Feb 8, 2030 UTC", "licensedDeviceCounts": {"MS": 10, "MR": 10}, "states": {"active": {"count": 20}, "expired": {"count": 0}, "expiring": {"count": 0}}}
        self.seats, self.plans = [], []
        self.conf, self.conf_asked, self.changes = {}, [], []
        self.admins, self.me, self.page = [{"email": "reader@example.com", "orgAccess": "read-only"}], {"name": "Reader", "email": "reader@example.com"}, None
        super().__init__(port, cert)
        self.url += "/api/v1"

    # --- making a network

    def org(self, ref, name, **more):
        self.orgs[ref] = dict({"id": ref, "name": name, "url": "https://n1.meraki.com/o/x%s/manage/organization/overview" % ref, "api": {"enabled": True}, "licensing": {"model": "co-term"}, "cloud": {"region": {"name": "North America"}}}, **more)
        return ref

    def net(self, ref, org, name, types=("appliance", "switch", "wireless")):
        self.nets[ref] = {"id": ref, "organizationId": org, "name": name, "productTypes": list(types), "timeZone": "America/Chicago", "tags": [], "url": "https://n1.meraki.com/%s/n/x/manage/usage/list" % ref, "notes": None}
        self.clients[ref] = []
        return ref

    def device(self, serial, net, name, kind, model, mac, ip, **more):
        self.devices[serial] = dict({"serial": serial, "networkId": net, "name": name, "productType": kind, "model": model, "mac": mac, "lanIp": ip, "firmware": {"switch": "switch-17-1-4", "wireless": "wireless-31-1-5", "appliance": "wired-19-1-4"}[kind], "address": "1 Example Street", "tags": ["sample"], "notes": "",
                                     "status": "online", "ports": {}, "uplinks": [], "ha": (False, "primary"), "ssids": [], "busy": {}, "tries": None, "public": ""}, **more)
        return self.devices[serial]

    def switch(self, serial, net, name, model, mac, ip, ports=24, sfp=4, **more):
        d = self.device(serial, net, name, "switch", model, mac, ip, **more)
        for n in range(1, ports + sfp + 1):
            d["ports"][str(n)] = {"name": "", "enabled": True, "poeEnabled": n <= ports, "type": "access" if n <= ports else "trunk", "vlan": 1, "voiceVlan": None, "allowedVlans": "all", "status": "Disconnected", "isUplink": False, "errors": ["Port disconnected"], "warnings": [], "speed": "", "duplex": "", "poe": False,
                                  "lldp": [], "cdp": [], "kbps": 0.0, "wh": 0.0, "crc": 0}
        return d

    def plug(self, serial, port, speed="1 Gbps", poe=False, kbps=20.0, watts=0.0, **more):
        """Something is connected at this port."""
        p = self.devices[serial]["ports"][str(port)]
        p.update(dict({"status": "Connected", "errors": [], "speed": speed, "duplex": "full", "poe": poe, "kbps": kbps, "wh": watts * 300 / 3600}, **more))
        return p

    def pull(self, serial, port):
        self.devices[serial]["ports"][str(port)].update(status="Disconnected", errors=["Port disconnected"], speed="", duplex="", poe=False, kbps=0.0, wh=0.0, lldp=[], cdp=[])

    def client(self, net, mac, name, ip="", serial="", port="", vlan="1", ssid=None, status="Online", **more):
        self.clients[net] = [c for c in self.clients[net] if c["mac"] != mac]
        now = time.time()
        self.clients[net].append(dict({"id": "k" + mac.replace(":", "")[-6:], "mac": mac, "ip": ip, "ip6": None, "description": name, "firstSeen": int(now - 9000), "lastSeen": int(now - 30), "manufacturer": "Example", "os": None, "user": None, "vlan": vlan, "ssid": ssid, "switchport": port or None, "status": status,
                                       "usage": {"sent": 138.0, "recv": 61.0, "total": 199.0}, "recentDeviceMac": self.devices.get(serial, {}).get("mac"), "recentDeviceSerial": serial or None, "recentDeviceName": self.devices.get(serial, {}).get("name"), "recentDeviceConnection": "Wireless" if ssid else "Wired"}, **more))

    def cable(self, net, a, aport, b, bport):
        self.links.setdefault(net, []).append((a, str(aport), b, str(bport)))

    # --- the answers

    def answer(self, method, path, query, headers, body):
        if method != "GET":
            return 405, {"errors": ["NetMedic must only read"]}, {}
        if headers.get("Authorization") != "Bearer " + self.key:
            return 401, {"errors": ["Invalid API key"]}, {}
        if self.limit:
            self.limit -= 1
            return 429, {"errors": ["API rate limit exceeded for organization"]}, {"Retry-After": self.wait} if self.wait else {}
        path = path.replace("/api/v1", "", 1)
        for pattern, status in self.broken.items():
            if re.search(pattern, path):
                return status, {"errors": ["Something went wrong"]}, {}
        if any(re.search(p, path) for p in self.hidden):
            return 403, {"errors": ["You do not have permission"]}, {}
        for pattern, name, most in self.places:
            m = re.match("^%s$" % pattern, path)
            if m:
                if m.groups() and m.group(1) not in self.orgs and m.group(1) not in self.nets and m.group(1) not in self.devices:
                    return 404, None, {}
                org = self.orgs.get(m.group(1)) if m.groups() else None
                if org and not org["api"]["enabled"]:
                    return 403, {"errors": ["Dashboard API is disabled for this organization"]}, {}
                got = getattr(self, "do_" + name)(query, *m.groups())
                if isinstance(got, tuple):
                    return got[0], got[1], {}
                return self.paged(path, got, query, most, name) if most else (200, got, {})
        return 404, None, {}

    WRAPPED = ("portstatus", "portuse", "neighbours", "radio", "wireless")

    def paged(self, path, got, query, most, name):
        per, at = int(query.get("perPage", [min(most, 1000)])[0]), int(query.get("startingAfter", ["0"])[0])
        if not 3 <= per <= most:
            return 400, {"errors": ["'perPage' must be between 3 and %d" % most]}, {}
        per = min(per, self.page or per)
        part, more = got[at:at + per], {}
        if at + per < len(got):
            keep = "&".join("%s=%s" % (k, v[0]) for k, v in query.items() if k not in ("perPage", "startingAfter"))
            more["Link"] = '<http://localhost:%d/api/v1%s?perPage=%d&startingAfter=0>; rel=first, <http://localhost:%d/api/v1%s?perPage=%d&startingAfter=%d%s>; rel=next' % (self.port, path, per, self.port, path, per, at + per, "&" + keep if keep else "")
        return 200, {"items": part, "meta": {"counts": {"items": {"total": len(got), "remaining": max(0, len(got) - at - per)}}}} if name in self.WRAPPED else part, more

    O, N, D = r"/organizations/([^/]+)", r"/networks/([^/]+)", r"/devices/([^/]+)"
    places = [("/organizations", "orgs", 9000), ("/administered/identities/me", "me", 0), (O + "/admins", "admins", 0), (O + "/networks", "networks", 100000), (O + "/devices", "devices", 5000), (O + "/devices/availabilities", "status", 1000), (O + "/devices/uplinks/addresses/byDevice", "addresses", 1000),
              (O + "/switch/ports/bySwitch", "ports", 50), (O + "/switch/ports/statuses/bySwitch", "portstatus", 20), (O + "/switch/ports/usage/history/byDevice/byInterval", "portuse", 50), (O + "/switch/ports/topology/discovery/byDevice", "neighbours", 20), (O + "/appliance/uplink/statuses", "uplinks", 1000),
              (O + "/devices/uplinksLossAndLatency", "quality", 0), (O + "/appliance/uplinks/usage/byNetwork", "usage", 0), (O + "/appliance/vpn/statuses", "vpn", 300), (O + "/wireless/ssids/statuses/byDevice", "radio", 500), (O + "/wireless/clients/overview/byDevice", "wireless", 1000),
              (O + "/wireless/devices/channelUtilization/byDevice", "channels", 1000), (O + "/wireless/devices/ethernet/statuses", "cables", 1000), (O + "/assurance/alerts", "alerts", 300), (O + "/firmware/upgrades", "firmware", 1000), (O + "/licenses/overview", "licences", 0), (O + "/licenses", "seats", 1000), ("/administered/licensing/subscription/subscriptions", "subscriptions", 1000), (N + "/clients", "clients", 5000), (N + "/switch/stacks", "stacks", 0),
              (N + "/topology/linkLayer", "links", 0), (N + "/appliance/vlans", "vlans", 0), (N + "/appliance/warmSpare", "spare", 0), (N + "/appliance/singleLan", "lan", 0), (N + "/wireless/devices/connectionStats", "success", 0), (N + "/wireless/devices/latencyStats", "delays", 0), (N + "/events", "events", 0), (D + "/switch/ports/statuses/packets", "packets", 0),
              (N + "/wireless/signalQualityHistory", "signal", 0), (N + r"/wireless/clients/([^/]+)/connectivityEvents", "roams", 1000), (N + "/wireless/failedConnections", "failures", 0), (N + "/wireless/clients/connectionStats", "attempts", 0)]

    places += [(N + r"/(appliance/(?:settings|ports|staticRoutes|contentFiltering|firewall/\w+|security/\w+|trafficShaping/\w+|vpn/siteToSiteVpn|vpn/bgp)|switch/(?:settings|stp|mtu|accessPolicies|accessControlLists|qosRules|linkAggregations|dhcpServerPolicy|stormControl|routing/ospf)|wireless/(?:ssids|settings)|groupPolicies|syslogServers)", "conf", 0),
               (D + r"/(switch/routing/(?:interfaces|staticRoutes))", "conf", 0), (O + r"/(appliance/vpn/(?:thirdPartyVPNPeers|vpnFirewallRules))", "conf", 0), (O + "/configurationChanges", "changelog", 100000)]

    def do_conf(self, q, ref, what):
        """What was set with m.conf[(network, address)]; anything else is not there."""
        self.conf_asked.append((ref, what))
        return self.conf.get((ref, what)) or (400, {"errors": ["This is not turned on here"]})

    def do_changelog(self, q, org):
        return [x for x in self.changes if x["org"] == org and x["ts"] >= q.get("t0", [""])[0]]

    def of(self, org, kind=None):
        return [d for d in self.devices.values() if self.nets[d["networkId"]]["organizationId"] == org and kind in (None, d["productType"])]

    def here(self, d):
        return {"name": d["name"], "serial": d["serial"], "mac": d["mac"], "network": {"id": d["networkId"], "name": self.nets[d["networkId"]]["name"]}, "model": d["model"]}

    def do_spare(self, q, net):
        """By itself as the uplinks say it; m.spares changes it."""
        mx = [d for d in self.devices.values() if d["networkId"] == net and d["productType"] == "appliance"]
        both = {d["ha"][1]: d["serial"] for d in mx if d["ha"][0]}
        out = {"enabled": bool(both.get("spare")), "primarySerial": both.get("primary") or (mx[0]["serial"] if mx else None), "spareSerial": both.get("spare"), "uplinkMode": "virtual", "wan1": {"ip": "203.0.113.9" if both.get("spare") else None, "subnet": "203.0.113.0/24"}, "wan2": {"ip": None, "subnet": None}}
        return dict(out, **self.spares.get(net, {}))

    def do_lan(self, q, net):
        return {"subnet": "192.168.50.0/24", "applianceIp": "192.168.50.1", "mandatoryDhcp": {"enabled": False}}

    def do_orgs(self, q):
        return list(self.orgs.values())

    def do_me(self, q):
        return self.me

    def do_admins(self, q, org):
        return self.admins

    def do_networks(self, q, org):
        return [n for n in self.nets.values() if n["organizationId"] == org]

    def do_devices(self, q, org):
        return [{k: d[k] for k in ("serial", "networkId", "name", "productType", "model", "mac", "lanIp", "firmware", "address", "tags", "notes")} for d in self.of(org)]

    def do_status(self, q, org):
        return [{"serial": d["serial"], "name": d["name"], "mac": d["mac"], "network": {"id": d["networkId"]}, "productType": d["productType"], "status": d["status"], "tags": d["tags"]} for d in self.of(org)]

    def do_addresses(self, q, org):
        return [dict(self.here(d), productType=d["productType"], uplinks=[{"interface": "man1", "addresses": [{"protocol": "ipv4", "assignmentMode": "static", "address": d["lanIp"], "gateway": "192.0.2.1", "public": {"address": d["public"] or "198.51.100.7"}, "vlan": {"id": "1"}}]}]) for d in self.of(org)]

    def do_ports(self, q, org):
        after = q.get("configurationUpdatedAfter")
        keys = ("name", "enabled", "poeEnabled", "type", "vlan", "voiceVlan", "allowedVlans")
        return [dict(self.here(d), ports=[dict({k: p[k] for k in keys}, portId=n, tags=[], linkNegotiation="Auto negotiate", accessPolicyType="Open", rstpEnabled=True, stpGuard="disabled") for n, p in d["ports"].items()]) for d in self.of(org, "switch") if not after or d.get("edited")]

    def do_portstatus(self, q, org):
        return [dict(self.here(d), ports=[dict({k: p[k] for k in ("enabled", "status", "isUplink", "errors", "warnings", "speed", "duplex")}, portId=n, spanningTree={"statuses": ["Forwarding"]}, poe={"isAllocated": p["poe"]}, securePort={"active": False, "authenticationStatus": "Disabled"}) for n, p in d["ports"].items()])
                for d in self.of(org, "switch") if d["status"] != "offline"]

    def do_portuse(self, q, org):
        now = time.time() // 300 * 300
        return [dict(self.here(d), ports=[{"portId": n, "intervals": [{"startTs": iso(now - 300 * i), "endTs": iso(now - 300 * i + 300), "data": {"usage": {"total": 1, "upstream": 1, "downstream": 0}}, "bandwidth": {"usage": {"total": p["kbps"], "upstream": p.get("out", p["kbps"] / 4), "downstream": p["kbps"] - p.get("out", p["kbps"] / 4)}}, "energy": {"usage": {"total": p["wh"]}}} for i in range(1, 4)]}
                                          for n, p in d["ports"].items()]) for d in self.of(org, "switch")]

    def do_neighbours(self, q, org):
        name = lambda rows: [{"name": k, "value": v} for k, v in rows]          # noqa: E731
        return [dict(self.here(d), ports=[{"portId": n, "lastUpdatedAt": iso(time.time() - 60), "lldp": name(p["lldp"]), "cdp": name(p["cdp"])} for n, p in d["ports"].items() if p["lldp"] or p["cdp"]]) for d in self.of(org, "switch")]

    def do_uplinks(self, q, org):
        return [{"networkId": d["networkId"], "serial": d["serial"], "model": d["model"], "lastReportedAt": iso(time.time() - 40), "highAvailability": {"enabled": d["ha"][0], "role": d["ha"][1]}, "uplinks": [{k: u.get(k) for k in ("interface", "status", "ip", "gateway", "publicIp", "primaryDns", "secondaryDns", "ipAssignedBy")} for u in d["uplinks"]]} for d in self.of(org, "appliance")]

    def do_quality(self, q, org):
        return [{"networkId": d["networkId"], "serial": d["serial"], "uplink": u["interface"], "ip": "192.0.2.253", "timeSeries": [{"ts": iso(time.time() - 60 * i), "lossPercent": u.get("loss", 0.0), "latencyMs": u.get("delay", 12.0)} for i in range(2, 7)]} for d in self.of(org, "appliance") for u in d["uplinks"] if u["status"] in ("active", "ready") and d["status"] != "offline"]

    def do_usage(self, q, org):
        return [{"networkId": d["networkId"], "name": self.nets[d["networkId"]]["name"], "byUplink": [{"serial": d["serial"], "interface": u["interface"], "sent": u.get("sent", 45000000), "received": u.get("received", 450000000)} for u in d["uplinks"]]} for d in self.of(org, "appliance")]

    def do_vpn(self, q, org):
        return [v for k, v in self.vpn.items() if self.nets[k]["organizationId"] == org]

    def do_radio(self, q, org):
        return [{"serial": d["serial"], "name": d["name"], "network": {"id": d["networkId"], "name": ""}, "basicServiceSets": [{"bssid": d["mac"], "ssid": {"name": s, "number": i, "enabled": True, "advertised": True}, "radio": {"band": b, "channel": c, "channelWidth": 20, "power": 18, "isBroadcasting": True, "index": "0"}} for i, (s, b, c) in enumerate(d["ssids"])]} for d in self.of(org, "wireless")]

    def do_wireless(self, q, org):
        n = {d["serial"]: sum(1 for cs in self.clients.values() for c in cs if c["recentDeviceSerial"] == d["serial"] and c["status"] == "Online") for d in self.of(org, "wireless")}
        return [{"network": {"id": d["networkId"]}, "serial": d["serial"], "counts": {"byStatus": {"online": n[d["serial"]]}}} for d in self.of(org, "wireless") if n[d["serial"]]]

    def do_channels(self, q, org):
        return [{"serial": d["serial"], "mac": d["mac"], "network": {"id": d["networkId"]}, "byBand": [{"band": b, "wifi": {"percentage": v - 2}, "nonWifi": {"percentage": 2.0}, "total": {"percentage": v}} for b, v in d["busy"].items()]} for d in self.of(org, "wireless")]

    def do_cables(self, q, org):
        return [{"serial": d["serial"], "name": d["name"], "network": {"id": d["networkId"]}, "power": {"mode": "full", "ac": {"isConnected": False}, "poe": {"isConnected": True}}, "ports": [{"name": "Ethernet 0", "poe": {"standard": "802.3at"}, "linkNegotiation": {"duplex": "full", "speed": d.get("cable", 1000)}}], "aggregation": {"enabled": False, "speed": 1000}} for d in self.of(org, "wireless")]

    def do_firmware(self, q, org):
        return [u for u in self.upgrades if self.nets[u["network"]["id"]]["organizationId"] == org]

    def do_alerts(self, q, org):
        want = [k for k, given in (("active", "true"), ("resolved", "false"), ("dismissed", "false")) if q.get(k, [given])[0] == "true"]
        kind = lambda a: "resolved" if a["resolvedAt"] else "dismissed" if a["dismissedAt"] else "active"          # noqa: E731
        return [a for a in self.alerts if self.nets[a["network"]["id"]]["organizationId"] == org and kind(a) in want and a["startedAt"] >= q.get("tsStart", [""])[0]]

    def do_licences(self, q, org):
        model = self.orgs[org]["licensing"]["model"]
        if model == "subscription":
            return 400, {"errors": ["Organization does not support this licensing model"]}
        return {"states": self.licence["states"], "licenseCount": 20, "licenseTypes": []} if model == "per-device" else self.licence

    def do_seats(self, q, org):
        return self.seats if self.orgs[org]["licensing"]["model"] == "per-device" else (400, {"errors": ["Organization does not support per-device licensing"]})

    def do_subscriptions(self, q):
        return self.plans if q.get("organizationIds[]", [""])[0] in self.orgs else (400, {"errors": ["'organizationIds' is required"]})

    def do_clients(self, q, net):
        return [dict(c, lastSeen=int(time.time() - 30)) if c["status"] == "Online" else c for c in self.clients[net]]

    def do_stacks(self, q, net):
        return [s for s in self.stacks.values() if s["net"] == net]

    def do_links(self, q, net):
        node = lambda s: {"derivedId": s, "mac": self.devices[s]["mac"], "type": "device", "root": False, "device": {"serial": s, "name": self.devices[s]["name"]}}          # noqa: E731
        end = lambda s, p: {"node": {"derivedId": s, "type": "device"}, "device": {"serial": s, "name": self.devices[s]["name"]}, "discovered": {"lldp": {"portId": p, "portDescription": "Port %s" % p}, "cdp": None}}          # noqa: E731
        found = self.links.get(net, [])
        return {"nodes": [node(s) for s in sorted({x for a, _, b, _ in found for x in (a, b)})], "links": [{"ends": [end(a, ap), end(b, bp)], "lastReportedAt": iso(time.time() - 100)} for a, ap, b, bp in found], "errors": []}

    def do_vlans(self, q, net):
        return self.vlans[net] if net in self.vlans else (400, {"errors": ["VLANs are not enabled for this network"]})

    def do_success(self, q, net):
        return [{"serial": d["serial"], "connectionStats": d["tries"]} for d in self.devices.values() if d["networkId"] == net and d["tries"]]

    def do_delays(self, q, net):
        return [{"serial": d["serial"], "latencyStats": {"bestEffortTraffic": {"avg": 14.2}, "voiceTraffic": {"avg": None}}} for d in self.devices.values() if d["networkId"] == net and d["productType"] == "wireless"]

    def do_events(self, q, net):
        if len(self.nets[net]["productTypes"]) > 1 and "productType" not in q:
            return 400, {"errors": ["productType is required"]}
        return {"message": None, "pageStartAt": iso(time.time() - 900), "pageEndAt": iso(time.time()), "events": [{"occurredAt": iso(time.time() - 500), "networkId": net, "type": "port_status", "description": "Port status change", "category": "switch", "clientId": None, "clientDescription": None, "clientMac": None, "deviceSerial": d["serial"], "deviceName": d["name"], "ssidNumber": None,
                                                                                                                                 "eventData": {"port": "3", "status": "down"}} for d in self.devices.values() if d["networkId"] == net and d["productType"] == q.get("productType", [d["productType"]])[0]]}

    def do_packets(self, q, serial):
        kinds = lambda p: [("Total", 112081), ("Broadcast", 900), ("CRC align errors", p["crc"]), ("Fragments", p.get("fragments", 0)), ("Collisions", 0), ("Topology changes", 1)]          # noqa: E731
        return [{"portId": n, "packets": [{"desc": k, "total": v, "sent": v, "recv": 0, "ratePerSec": {"total": v / 86400, "sent": 0, "recv": 0}} for k, v in kinds(p)]} for n, p in self.devices[serial]["ports"].items()]

    def do_signal(self, q, net):
        """Values by client number, hardware address or access point. self.signals: {one of them: [(snr, rssi, minutes ago)], or None for empty values}"""
        who = (q.get("clientId") or q.get("deviceSerial") or [""])[0]
        some, step, span = self.signals.get(who, "usual"), int(q["resolution"][0]), int(q["timespan"][0])
        if step not in (300, 600, 1200, 3600, 14400, 86400):
            return 400, {"errors": ["'resolution' is wrong"]}
        n = min(24, span // step)
        t = time.time()
        if some == "usual":
            return [{"startTs": iso(t - step * i), "endTs": iso(t - step * i + step), "snr": 30 - i % 5, "rssi": -60 - i % 7} for i in range(n, 0, -1)]
        if not some:
            return [{"startTs": iso(t - step * i), "endTs": iso(t - step * i + step), "snr": None, "rssi": None} for i in range(n, 0, -1)]
        return [{"startTs": iso(t - ago * 60 - step), "endTs": iso(t - ago * 60), "snr": snr, "rssi": rssi} for snr, rssi, ago in some if ago * 60 <= span]

    def do_roams(self, q, net, client):
        aps = [d for d in self.devices.values() if d["networkId"] == net and d["productType"] == "wireless"]
        return [{"occurredAt": iso(time.time() - 600 * (i + 1)), "band": "5", "ssidNumber": 0, "type": ("assoc", "roam")[i % 2], "subtype": "", "severity": "good", "durationMs": 20, "channel": 36, "rssi": 40, "eventData": {}, "deviceSerial": d["serial"]} for i, d in enumerate(aps * 2)]

    def fail(self, net, mac, serial, n, step="auth", type="WPA-PSK auth fail", ssid=0, last=300, every=80):
        """This device has failed to connect n times, the last time so many seconds ago."""
        t = time.time()
        self.fails.setdefault(net, []).extend({"ssidNumber": ssid, "vlan": 1, "clientMac": mac, "serial": serial, "radio": 0, "failureStep": step, "type": type, "ts": t - last - every * i} for i in range(n))

    def do_failures(self, q, net):
        t0, t1 = (datetime.datetime.strptime(q[k][0], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc).timestamp() for k in ("t0", "t1"))
        if t1 - t0 > 7 * 86400 + 1 or t0 < time.time() - 180 * 86400:
            return 400, {"errors": ["t1 can be a maximum of 7 days after t0"]}
        want = {"serial": q.get("serial"), "clientMac": q.get("clientId"), "ssidNumber": q.get("ssid")}
        return [dict(e, ts=iso(e["ts"])) for e in self.fails.get(net, []) if t0 <= e["ts"] < t1 and all(not v or str(e[k]) == v[0] for k, v in want.items())]

    def do_attempts(self, q, net):
        since, out = time.time() - float(q["timespan"][0]), {}
        for e in self.fails.get(net, []):
            if e["ts"] >= since:
                out.setdefault(e["clientMac"], {"assoc": 0, "auth": 0, "dhcp": 0, "dns": 0, "success": 0})[e["failureStep"]] += 1
        for c in self.clients[net]:
            if c["ssid"]:
                out.setdefault(c["mac"], {"assoc": 0, "auth": 0, "dhcp": 0, "dns": 0, "success": 0})["success"] += 6
        return [{"mac": m, "connectionStats": c} for m, c in out.items()]


SW1, SW2, SW3, AP1, AP2, MX1, MX2, MXB = "Q2AA-0001-0001", "Q2AA-0001-0002", "Q2AA-0001-0003", "Q2BB-0001-0001", "Q2BB-0001-0002", "Q2CC-0001-0001", "Q2CC-0001-0002", "Q2CC-0002-0001"
PHONE, PC, LAPTOP, PRINTER = "00:00:5e:00:53:a1", "00:00:5e:00:53:a2", "00:00:5e:00:53:a3", "00:00:5e:00:53:a4"


def sample(port=0):
    """Two organizations: a main office with a pair of appliances, a core switch, a stack, two access points, and a branch with a VPN."""
    m = Meraki(port)
    m.org("100", "Example Company")
    m.org("200", "Example Branches")
    m.net("N_1", "100", "Main office")
    m.net("N_2", "200", "Branch North", ("appliance",))
    wan = lambda n, status, ip: {"interface": "wan%d" % n, "status": status, "ip": ip, "gateway": "203.0.113.1", "publicIp": ip, "primaryDns": "192.0.2.53", "secondaryDns": None, "ipAssignedBy": "static"}          # noqa: E731
    m.device(MX1, "N_1", "Firewall A", "appliance", "MX105", "00:00:5e:00:53:01", "192.0.2.1", ha=(True, "primary"), uplinks=[wan(1, "active", "203.0.113.10"), wan(2, "ready", "203.0.113.20")])
    m.device(MX2, "N_1", "Firewall B", "appliance", "MX105", "00:00:5e:00:53:02", "192.0.2.2", ha=(True, "spare"), uplinks=[wan(1, "ready", "203.0.113.11"), wan(2, "ready", "203.0.113.21")])
    m.device(MXB, "N_2", "Branch firewall", "appliance", "MX68", "00:00:5e:00:53:03", "198.51.100.1", uplinks=[wan(1, "active", "203.0.113.30")])
    m.switch(SW1, "N_1", "Core switch", "MS425-16", "00:00:5e:00:53:11", "192.0.2.11", ports=0, sfp=16)
    m.switch(SW2, "N_1", "Floor 1", "MS225-24P", "00:00:5e:00:53:12", "192.0.2.12")
    m.switch(SW3, "N_1", "Floor 1 B", "MS225-24P", "00:00:5e:00:53:13", "192.0.2.13")
    m.device(AP1, "N_1", "AP Lobby", "wireless", "MR46", "00:00:5e:00:53:21", "192.0.2.21", ssids=[("Staff", "5", 36), ("Guests", "2.4", 6)], busy={"2.4": 62.0, "5": 21.0}, tries={"assoc": 1, "auth": 12, "dhcp": 2, "dns": 0, "success": 85})
    m.device(AP2, "N_1", "AP Hall", "wireless", "MR46", "00:00:5e:00:53:22", "192.0.2.22", ssids=[("Staff", "5", 44)], busy={"5": 9.0}, tries={"assoc": 0, "auth": 1, "dhcp": 0, "dns": 0, "success": 99})
    m.stacks["7001"] = {"id": "7001", "net": "N_1", "name": "Stack floor 1", "serials": [SW2, SW3], "isMonitorOnly": False, "members": [{"serial": SW2, "name": "Floor 1", "role": "active"}, {"serial": SW3, "name": "Floor 1 B", "role": "member"}]}
    m.plug(SW1, 16, "10 Gbps", isUplink=True, name="To the firewall", kbps=90000.0)
    m.plug(SW1, 1, "10 Gbps", name="Floor 1", lldp=[("System name", "Floor 1"), ("Port ID", "25"), ("Chassis ID", "00:00:5e:00:53:12"), ("System capabilities", "Bridge")])
    m.plug(SW2, 25, "10 Gbps", isUplink=True, name="Core", lldp=[("System name", "Core switch"), ("Port ID", "1"), ("Chassis ID", "00:00:5e:00:53:11")])
    m.plug(SW2, 12, poe=True, watts=3.2, name="Desk 12", vlan=10, voiceVlan=20, lldp=[("System name", "SIP-T54W"), ("Port ID", "00:00:5e:00:53:a1"), ("Chassis ID", PHONE), ("System capabilities", "Telephone, Bridge")])
    m.plug(SW2, 24, "100 Mbps", name="Printer hall", vlan=30)
    m.plug(SW2, 23, "1 Gbps", poe=True, watts=11.0, name="AP Lobby", type="trunk")
    m.plug(SW3, 23, "1 Gbps", poe=True, watts=10.0, name="AP Hall", type="trunk")
    m.devices[SW3]["ports"]["5"].update(enabled=False, status="Disabled", errors=["Port disabled"])
    m.devices[SW3]["ports"]["6"].update(errors=["Port disconnected"], warnings=[])
    m.cable("N_1", MX1, 3, SW1, 16)
    m.cable("N_1", SW1, 1, SW2, 25)
    m.cable("N_1", SW2, 23, AP1, 0)
    m.cable("N_1", SW3, 23, AP2, 0)
    m.client("N_1", PHONE, "SIP-T54W", "198.51.100.31", SW2, "12", "20")
    m.client("N_1", PC, "PC-RECEPTION", "192.0.2.120", SW2, "12", "10", user="d.reed")
    m.client("N_1", PRINTER, "PRN-HALL", "192.0.2.77", SW2, "24", "30")
    m.fail("N_1", LAPTOP, AP1, 3, type="802.1X auth fail")
    m.client("N_1", LAPTOP, "LAPTOP-7", "192.0.2.140", AP1, "", "40", "Staff")
    peer = lambda net, name, state="reachable": {"networkId": net, "networkName": name, "reachability": state, "priority": 1}          # noqa: E731
    m.vpn["N_1"] = {"networkId": "N_1", "networkName": "Main office", "deviceSerial": MX1, "deviceStatus": "online", "uplinks": [], "vpnMode": "hub", "exportedSubnets": [{"subnet": "192.0.2.0/24", "name": "Office"}], "merakiVpnPeers": [peer("N_2", "Branch North")], "thirdPartyVpnPeers": [{"name": "Supplier", "publicIp": "198.51.100.200", "reachability": "reachable"}]}
    m.vpn["N_2"] = {"networkId": "N_2", "networkName": "Branch North", "deviceSerial": MXB, "deviceStatus": "online", "uplinks": [], "vpnMode": "spoke", "exportedSubnets": [{"subnet": "198.51.100.0/24", "name": "Branch"}], "merakiVpnPeers": [peer("N_1", "Main office")], "thirdPartyVpnPeers": []}
    m.vlans["N_1"] = [{"id": 10, "name": "Office", "subnet": "192.0.2.0/24", "applianceIp": "192.0.2.1", "dhcpHandling": "Run a DHCP server"}, {"id": 20, "name": "Voice", "subnet": "198.51.100.0/26", "applianceIp": "198.51.100.2", "dhcpHandling": "Do not respond to DHCP requests"}]
    m.alerts.append({"id": "5001", "categoryType": "connectivity", "network": {"id": "N_1", "name": "Main office"}, "startedAt": iso(time.time() - 7000), "resolvedAt": None, "dismissedAt": None, "deviceType": "switch", "type": "vlan_mismatch", "title": "VLAN mismatch", "description": 'VLAN mismatch: the ports at both ends have different VLANs. <a href="https://documentation.meraki.com/MS/Port" target="_blank">How to resolve this error</a>', "severity": "warning", "scope": {"devices": [{"serial": SW3, "name": "Floor 1 B", "lldp": {"port": "9"}}]}})
    m.upgrades.append({"upgradeId": "900", "upgradeBatchId": "901", "network": {"id": "N_1", "name": "Main office"}, "status": "Scheduled", "time": iso(time.time() + 86400 * 5), "completedAt": None, "productTypes": "switch", "toVersion": {"id": "1", "shortName": "MS 17.2.1", "firmware": "switch-17-2-1", "releaseType": "stable"}, "fromVersion": {"id": "2", "shortName": "MS 17.1.4", "firmware": "switch-17-1-4", "releaseType": "stable"}})
    m.conf[("N_1", "appliance/firewall/l3FirewallRules")] = {"rules": [{"comment": "Guests stay outside", "policy": "deny", "protocol": "any", "srcCidr": "198.51.100.0/26", "destCidr": "192.0.2.0/24", "destPort": "Any"}, {"comment": "Default rule", "policy": "allow", "protocol": "Any", "srcCidr": "Any", "destCidr": "Any", "destPort": "Any"}]}
    m.conf[("N_1", "wireless/ssids")] = [{"number": 0, "name": "Staff", "enabled": True, "authMode": "psk", "encryptionMode": "wpa", "psk": "Example-Wifi-1", "radiusServers": [{"host": "192.0.2.50", "port": 1812, "secret": "Example-Radius"}]}, {"number": 1, "name": "Guests", "enabled": True, "authMode": "open"}]
    m.conf[("100", "appliance/vpn/thirdPartyVPNPeers")] = {"peers": [{"name": "Partner", "publicIp": "203.0.113.77", "secret": "Example-Tunnel", "privateSubnets": ["192.0.2.128/26"]}]}
    return m


if __name__ == "__main__":
    s = sample()
    print(s.url, KEY, flush=True)
    while True:
        time.sleep(3600)
