"""What can be watched, and what it means in plain words when it fails."""

# (key, name, icon) of what is watched without anybody naming it
BASIC = [("gateway", "Router", "gateway"), ("internet", "Internet", "internet"), ("dns", "Name lookup (DNS)", "dns")]
ORDER = {"gateway": 0, "internet": 1, "dns": 2, "port": 3, "service": 4, "device": 5, "site": 6}
REPORTED = ("site", "port")                                # judged by reports and by reading a switch, not by tests of the monitoring
# What it means in plain words: (headline, meaning)
DOWN = {"gateway": ("The router does not answer", "Nothing outside the local network can be reached from this server."),
        "internet": ("The internet cannot be reached", "Websites and services outside your own network do not work from this server."),
        "dns": ("Names are not found", "Most websites and programs do not open, although the connection itself may work."),
        "service": ("%s does not answer", "It cannot be used from this network at the moment."),
        "device": ("%s does not answer", "It is switched off, disconnected or out of reach."),
        "port": ("%s has no connection", "Whatever is reached through this port of the switch is cut off, unless there is a second way."),
        "site": ("%s does not report any more", "The network there, its internet connection, or only the NetMedic there may have failed.")}
SLOW = {"gateway": ("The connection to the router is poor", "Everything on this network may feel slow or stop for moments."),
        "internet": ("The internet connection is poor", "Pages load slowly, and calls may break up."),
        "dns": ("Name lookup is slow", "Websites need a moment longer before they begin to open."),
        "service": ("%s is slow", "It works, but it takes longer than usual."),
        "device": ("%s answers slowly", "It works, but it takes longer than usual."),
        "port": ("%s has problems", "It works, but it is overloaded or loses data."),
        "site": ("The connection to %s is poor", "Its reports arrive late.")}


def plain(kind, part, name):
    """(headline, meaning) of a problem for people who do not know the technical words."""
    head, meaning = (DOWN if kind == "down" else SLOW)[part]
    return head % name if "%s" in head else head, meaning
