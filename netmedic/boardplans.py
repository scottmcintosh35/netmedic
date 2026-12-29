"""The eight dashboards that come with NetMedic. They can be used as they are, or copied and changed."""

W = lambda kind, w=None, h=None, title="", filter=None, **options: {"kind": kind, "w": w, "h": h, "title": title, "filter": filter or {}, "options": options}          # noqa: E731
PLANS = [
    {"id": "simple", "name": "Simple", "text": "For everybody: does it work, what is known already, and where to get help.", "icon": "heart", "refresh": 60, "widgets": [
        W("health", 8, 3, "Is everything working?"), W("contact", 4, 3), W("known", 8, 3), W("request", 4, 3), W("help", 12, 4, "What can we help you with?"), W("runs", 12, 4, "Your recent tests")]},
    {"id": "helpdesk", "name": "Help Desk", "text": "For the people who answer the phone: what is broken, where, and what was reported.", "icon": "headset", "refresh": 30, "widgets": [
        W("incidents", 6, 4), W("tickets", 6, 4), W("affected", 6, 4), W("reported", 6, 4), W("recoveries", 6, 4), W("find", 6, 2), W("known", 6, 2, "Maintenance and interruptions"), W("help", 12, 3)]},
    {"id": "network", "name": "Network Administrator", "text": "For the network team: load, losses, ports, and what the devices report.", "icon": "switch", "refresh": 30, "widgets": [
        W("health", 6, 3), W("score", 3, 3), W("internet", 3, 3), W("switches", 8, 4), W("warnings", 4, 4, "Infrastructure warnings"), W("traffic", 6, 4, "Network utilization"), W("bandwidth", 6, 4), W("latency", 6, 4), W("loss", 6, 4), W("interfaces", 12, 4),
        W("traps", 6, 4, "SNMP events"), W("zabbix", 6, 4)]},
    {"id": "sites", "name": "Multi-Site", "text": "For several offices: how each location is doing, side by side.", "icon": "sites", "refresh": 60, "widgets": [
        W("sites", 12, 5, by="department"), W("compare", 12, 4, "Comparison"), W("siteuptime", 6, 4), W("affected", 6, 4, "Current outages"), W("lastseen", 6, 4, "Last successful communication"), W("outages", 6, 4)]},
    {"id": "management", "name": "Management", "text": "For the monthly meeting: availability, incidents and how fast they were solved.", "icon": "chart", "refresh": 300, "widgets": [
        W("health", 6, 3), W("score", 3, 3), W("recovery", 3, 3), W("uptime", 6, 4), W("totals", 6, 4, filter={"range": "90d"}), W("reliability", 12, 4), W("latency", 6, 4, "Response time over 90 days", {"range": "90d"}), W("departments", 6, 4), W("calendar", 4, 5), W("siteuptime", 8, 5)]},
    {"id": "servers", "name": "Server Room", "text": "For the room with the machines: servers, power, temperature and storage.", "icon": "server", "refresh": 30, "widgets": [
        W("incidents", 6, 4, "Critical infrastructure incidents", what="critical"), W("availability", 6, 4, "Important servers", {"group": "server"}), W("devices", 6, 4, "Network equipment", {"group": "network"}, show="all"), W("ups", 6, 4), W("temperatures", 6, 4), W("storage", 6, 4)]},
    {"id": "virtual", "name": "Virtualization", "text": "For Proxmox: clusters, guests, High Availability, Ceph, storage and backups.", "icon": "server", "refresh": 30, "widgets": [
        W("virtual", 12, 5), W("vguests", 4, 4), W("vbackups", 4, 4), W("vha", 4, 4), W("vceph", 4, 4), W("vnodes", 4, 4), W("vstorage", 4, 4), W("vload", 6, 4), W("vevents", 6, 4), W("vcapacity", 6, 4), W("vload", 6, 4, "Memory of the clusters", what="memory")]},
    {"id": "meraki", "name": "Cisco Meraki", "text": "For Meraki: devices, internet uplinks, VPN, switch ports and access points.", "icon": "wifi", "refresh": 60, "widgets": [
        W("mstate", 4, 4), W("mwan", 4, 4), W("mvpn", 4, 4), W("mports", 6, 4), W("mwifi", 6, 4), W("mevents", 6, 4), W("mwifi", 6, 4, "Use of the wireless channels", what="busy")]},
]
BY_ID = {p["id"]: p for p in PLANS}


def widgets_of(plan, kinds, clean):
    """The widgets of a plan that somebody may use, ready to be stored. kinds: their ids."""
    out = []
    for w in plan["widgets"]:
        if w["kind"] in kinds:
            out.append(clean({k: v for k, v in w.items() if v is not None}, len(out) + 1))
    return out
