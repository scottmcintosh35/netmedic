"""What can be watched, and what it means in plain words when it fails."""

# (key, name, icon) of what is watched without anybody naming it
BASIC = [("gateway", "Router", "gateway"), ("internet", "Internet", "internet"), ("dns", "Name lookup (DNS)", "dns")]
VIRTUAL = ("vcluster", "vnode", "vceph", "vstore", "vguest", "vbackup")          # clusters and what belongs to them, see virtwatch.py
CISCO = ("mdevice", "mwan", "mvpn")                       # what Cisco Meraki tells, see merakiwatch.py
VIRTUAL += CISCO                                       # all that is judged by what another system says about it
ORDER = dict({"gateway": 0, "internet": 1, "dns": 2, "port": 3, "service": 4, "device": 5, "site": 6}, **{k: 7 + n for n, k in enumerate(VIRTUAL)})
REPORTED = ("site", "port") + VIRTUAL                                # judged by reports and by reading a switch, not by tests of the monitoring
# What it means in plain words: (headline, meaning)
DOWN = {"gateway": ("The router does not answer", "Nothing outside the local network can be reached from this server."),
        "internet": ("The internet cannot be reached", "Websites and services outside your own network do not work from this server."),
        "dns": ("Names are not found", "Most websites and programs do not open, although the connection itself may work."),
        "service": ("%s does not answer", "It cannot be used from this network at the moment."),
        "device": ("%s does not answer", "It is switched off, disconnected or out of reach."),
        "port": ("%s has no connection", "Whatever is reached through this port of the switch is cut off, unless there is a second way."),
        "vcluster": ("The cluster %s has failed", "Guests may still run, but nothing can be started, moved or changed, and High Availability does not work."),
        "vnode": ("The node %s has failed", "Its guests are off until High Availability starts them elsewhere or the node is back."),
        "vceph": ("%s has a serious problem", "Guests on it may hang or lose access to their disks."),
        "vstore": ("%s is not available", "Whatever has its data there cannot work with it."),
        "vguest": ("%s has stopped", "What it offers cannot be used at the moment."),
        "vbackup": ("The backup server %s does not answer", "No new backups can be made, and none can be restored."),
        "mdevice": ("%s has no connection to Cisco Meraki", "It is switched off, disconnected, or its way to the internet does not work. Whatever is connected through it may be cut off."),
        "mwan": ("The internet uplink %s does not work", "If there is a second uplink, it takes over. Otherwise nothing outside can be reached from there."),
        "mvpn": ("The VPN of %s does not work", "The other locations cannot be reached through the VPN from there."),
        "site": ("%s does not report any more", "The network there, its internet connection, or only the NetMedic there may have failed.")}
SLOW = {"gateway": ("The connection to the router is poor", "Everything on this network may feel slow or stop for moments."),
        "internet": ("The internet connection is poor", "Pages load slowly, and calls may break up."),
        "dns": ("Name lookup is slow", "Websites need a moment longer before they begin to open."),
        "service": ("%s is slow", "It works, but it takes longer than usual."),
        "device": ("%s answers slowly", "It works, but it takes longer than usual."),
        "port": ("%s has problems", "It works, but it is overloaded or loses data."),
        "vcluster": ("The cluster %s has problems", "It works, but not completely."),
        "vnode": ("The node %s has problems", "It works, but its guests may be slow."),
        "vceph": ("%s reports a warning", "The data is available. Look at the warning before something else fails."),
        "vstore": ("%s is not available everywhere", "Some nodes cannot use it. Guests there may not start."),
        "vguest": ("%s has problems", "It works, but not as usual."),
        "vbackup": ("The backup server %s has problems", "Backups may be slower or fail."),
        "mdevice": ("%s reports a problem", "It works, but Cisco Meraki shows an alert for it."),
        "mwan": ("The internet uplink %s is poor", "Pages load slowly, and calls may break up."),
        "mvpn": ("The VPN of %s does not reach every location", "Some locations cannot be reached through the VPN."),
        "site": ("The connection to %s is poor", "Its reports arrive late.")}


def plain(kind, part, name):
    """(headline, meaning) of a problem for people who do not know the technical words."""
    head, meaning = (DOWN if kind == "down" else SLOW)[part]
    return head % name if "%s" in head else head, meaning
