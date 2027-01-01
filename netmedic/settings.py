"""Settings that an administrator can change in the browser. One JSON file; without it, the defaults below apply.

The command line reads the same file when NETMEDIC_SETTINGS names it, or when NETMEDIC_DATA has a settings.json.
"""
import ipaddress
import json
import os
import re
from urllib.parse import urlsplit

from .core import UserError

HOST = re.compile(r"^(?=.{1,253}$)(?:[A-Za-z0-9_](?:[A-Za-z0-9_-]{0,61}[A-Za-z0-9])?\.)*[A-Za-z0-9_](?:[A-Za-z0-9_-]{0,61}[A-Za-z0-9])?\.?$")
CHECKS = [("internet", "Internet access"), ("ipv6", "IPv6"), ("dns", "Name lookup"), ("transport", "TCP and connection tracking"), ("web", "Websites and captive portal"),
          ("clock", "Clock"), ("services", "Saved services")]

EARLY = [("certificates", "Certificates of saved websites that expire soon"), ("trends", "Delay, packet loss and name lookup that get worse over days"), ("links", "Speed and errors of the network connections of this server"),
         ("recurring", "Interruptions that come back again and again"), ("baseline", "Differences from the last known good baseline")]
PARTS = [("gateway", "Router"), ("internet", "Internet"), ("dns", "Name lookup"), ("services", "Saved services"), ("devices", "Important devices")]

GROUPS = [("general", "General"), ("diagnostics", "Diagnostics"), ("limits", "Thresholds"), ("privacy", "Privacy"),
          ("monitoring", "Monitoring"), ("early", "Early warnings"), ("devices", "Devices"), ("sites", "Locations"), ("storage", "How long the history is kept"), ("backup", "Backups by schedule"), ("alerts", "When to send a message"),
          ("quiet", "Quiet hours"), ("digest", "Summaries"), ("outages", "Finding the common cause"), ("flapping", "Parts that come and go"), ("escalation", "When nobody reacts"), ("changes", "History of changes"), ("virtual", "Virtualization"), ("meraki", "Cisco Meraki")]
# What the history of changes can record: (key, label)
CHANGES = [("address", "IP and hardware addresses"), ("name", "Names of devices"), ("port", "Which switch port a device uses"), ("vlan", "VLANs of ports"), ("wireless", "Which access point a device uses"), ("link", "Speed and duplex of ports, and ports turned on or off"), ("poe", "Power over Ethernet"), ("config", "Configuration of the network in Cisco Meraki"),
           ("firmware", "Firmware versions"), ("model", "Manufacturer, model and serial number"), ("place", "Location and department"), ("inventory", "Other details of the inventory (GLPI and NetBox)"), ("dns", "Name lookup of saved services"), ("gateway", "Router and way to the internet"),
           ("device", "Devices added or removed"), ("restart", "Restarts"), ("monitoring", "What is watched, and how"), ("connection", "Connections to other systems"), ("admin", "Other settings of NetMedic"), ("vm", "Virtual machines that move to another host"), ("backup", "State of backups"), ("storage", "State of storage")]
# (group, key, kind, default, label, help, choices or (lowest, highest))
SCHEMA = [
    ("general", "site_name", "line", "", "Name of this installation", "For example Main office. It is shown on the pages and in messages.", None),
    ("general", "site_text", "line", "", "Description", "For example the address of the building. It is shown on the page Locations.", None),
    ("general", "site_department", "line", "", "Department", "", None),
    ("general", "mode", "choice", "simple", "Interface for new visitors", "Everybody can switch; the browser remembers it.", [("simple", "Simple"), ("technician", "Technician"), ("advanced", "Advanced")]),
    ("general", "theme", "choice", "system", "Theme for new visitors", "", [("system", "Same as the device"), ("light", "Light"), ("dark", "Dark")]),
    ("general", "timezone", "zone", "", "Time zone", "For example America/Chicago. Empty: each visitor's own time zone; in reports, the server's.", None),
    ("general", "time_format", "choice", "local", "Date and time format", "", [("local", "Same as the device"), ("24", "2026-12-31 18:30:00"), ("12", "12/31/2026 6:30:00 PM")]),
    ("general", "timeout", "number", 5, "Time limit of one connection test (seconds)", "Used by guided tests and saved services without their own limit.", (1, 30)),
    ("general", "duration", "choice", 60, "Connection stability test", "The length that is suggested first.", [(60, "1 minute"), (300, "5 minutes"), (900, "15 minutes"), (1800, "30 minutes")]),
    ("diagnostics", "terminal", "flag", False, "Enable Live Terminal", "Guided, read-only diagnostics for everybody who may run guided tests, also without HTTPS. Interactive SSH is separate.", None),
    ("diagnostics", "terminal_ssh", "flag", False, "Allow saved SSH connections in the Live Terminal", "Includes Quick SSH. Only for administrators, only over HTTPS, and only to known devices. Live Terminal > SSH setup shows what is still missing.", None),
    ("diagnostics", "terminal_shell", "flag", False, "Allow Local Shell in the Live Terminal", "Requires the isolated shell companion, saved SSH enabled, HTTPS and full administrator access. Shell commands can reach the companion network independently of SSH address restrictions.", None),
    ("diagnostics", "terminal_idle", "number", 10, "End an SSH session after so many minutes without typing", "A connection can have a shorter time of its own.", (1, 240)),
    ("diagnostics", "terminal_longest", "number", 60, "End every SSH session after so many minutes", "A connection can have a shorter time of its own.", (5, 1440)),
    ("diagnostics", "terminal_grace", "number", 60, "Keep an SSH session for so many seconds when its page is gone", "So that a reload or a short interruption does not end it. Signing out always ends it at once.", (15, 900)),
    ("diagnostics", "terminal_blocked", "addresses", [], "Addresses that SSH may never reach", "One in each line, for example the address of the Docker host. The server of NetMedic itself is always blocked.", None),
    ("diagnostics", "offline", "flag", False, "Offline mode", "Test only the local network. Health checks and guided tests contact nothing on the internet, and no public DNS server is asked.", None),
    ("diagnostics", "dns_policy", "choice", "ask", "Which DNS servers may be asked", "Applies to every tool. Names are never sent to public servers automatically unless you choose \"Allow public DNS comparison\".",
     [("ask", "Public servers only when a technician asks for them"), ("internal", "Internal DNS only"), ("approved", "Approved DNS servers only"), ("public", "Allow public DNS comparison"), ("offline", "Offline: no public servers at all")]),
    ("diagnostics", "dns_approved", "addresses", [], "Approved DNS servers", "Addresses. Used with \"Approved DNS servers only\".", None),
    ("diagnostics", "dns_internal", "addresses", [], "Internal DNS servers", "Asked as well when a name in an internal domain does not resolve.", None),
    ("diagnostics", "internal_domains", "domains", [], "Internal domains", "For example corp.example.com. Names in them are never sent to public DNS servers.", None),
    ("diagnostics", "internet_targets", "addresses", ["1.1.1.1", "8.8.8.8"], "Addresses that prove internet access", "On an internal network, enter servers that should always answer.", None),
    ("diagnostics", "internet_port", "number", 443, "TCP port to try on them", "", (1, 65535)),
    ("diagnostics", "test_name", "host", "www.google.com", "Website that proves name lookup and HTTPS", "On an internal network, enter an internal site.", None),
    ("diagnostics", "portal_url", "url", "http://connectivitycheck.gstatic.com/generate_204", "Address that reveals a captive portal", "It must answer with status 204 and no content.", None),
    ("diagnostics", "ntp", "host", "pool.ntp.org", "Time server", "", None),
    ("diagnostics", "health_checks", "many", [c[0] for c in CHECKS if c[0] != "services"], "Parts of the complete health check", "Cable, address, routing and gateway are always tested.", CHECKS),
    ("diagnostics", "score", "flag", True, "Show the network health score", "", None),
    ("diagnostics", "website_access", "choice", "public", "Websites that standard users may test", "Internal addresses always have to be approved below.", [("public", "Any public website"), ("approved", "Only approved destinations")]),
    ("diagnostics", "approved", "destinations", [], "Approved test destinations", "Names, *.example.com, addresses or networks such as 10.0.5.0/24 that standard users may enter themselves.", None),
    ("limits", "latency_good_ms", "number", 80, "Delay to the internet: good up to (ms)", "", (1, 5000)),
    ("limits", "latency_warn_ms", "number", 200, "Delay to the internet: warn above (ms)", "", (1, 5000)),
    ("limits", "gateway_warn_ms", "number", 50, "Delay to the router: warn above (ms)", "", (1, 5000)),
    ("limits", "jitter_warn_ms", "number", 30, "Jitter: warn above (ms)", "", (1, 1000)),
    ("limits", "loss_bad_percent", "number", 5, "Packet loss: a problem from (%)", "Anything above 0 is a warning.", (1, 100)),
    ("limits", "dns_good_ms", "number", 100, "Name lookup: good up to (ms)", "", (1, 5000)),
    ("limits", "dns_warn_ms", "number", 300, "Name lookup: warn above (ms)", "", (1, 5000)),
    ("limits", "cert_warn_days", "number", 14, "Certificate: warn before it expires (days)", "", (1, 365)),
    ("limits", "fresh_minutes", "number", 60, "Home page: a result is current for (minutes)", "Older results are shown as \"Not tested\".", (1, 10080)),
    ("privacy", "redact_reports", "flag", True, "Hide private details in reports", "Public addresses, MAC addresses and the host name. Reports of standard users always hide them.", None),
    ("privacy", "store_output", "choice", "full", "What is stored about a run", "Passwords, tokens and sensitive parts of web addresses are never stored.", [("full", "Result and technical output"), ("summary", "Result only"), ("none", "Nothing: forget runs at a restart")]),
    ("privacy", "history_days", "number", 30, "Delete stored runs after (days)", "", (1, 3650)),
    ("privacy", "history_runs", "number", 200, "Stored runs at most", "", (10, 2000)),
    ("privacy", "file_days", "number", 0, "Delete captures, logs and report files after (days)", "0 keeps them until somebody deletes them.", (0, 3650)),
    ("monitoring", "monitor", "flag", False, "Watch the network all the time", "NetMedic then tests by itself and records the results. It needs very little processor time and traffic.", None),
    ("monitoring", "monitor_interval", "choice", 60, "Test every", "After a failure, NetMedic looks again sooner.", [(30, "30 seconds"), (60, "1 minute"), (300, "5 minutes"), (900, "15 minutes")]),
    ("monitoring", "monitor_parts", "many", [p[0] for p in PARTS], "What is watched", "In offline mode, the internet and public names are left out.", PARTS),
    ("monitoring", "monitor_skip", "ids", [], "Saved services that are not watched", "", None),
    ("monitoring", "monitor_fail_after", "number", 3, "Down after this many failed tests in a row", "A higher number ignores short hiccups.", (1, 20)),
    ("monitoring", "monitor_recover_after", "number", 2, "Working again after this many good tests in a row", "", (1, 20)),
    ("monitoring", "monitor_slow_after", "number", 5, "Judge slowness over this many tests", "Delay, jitter and packet loss are averaged over them and compared with the thresholds of the server settings.", (2, 60)),
    ("early", "early", "flag", True, "Look for early signs of trouble", "Only while the network is watched. It mostly reads what was recorded anyway.", None),
    ("early", "early_checks", "many", [c[0] for c in EARLY], "What is looked at", "", EARLY),
    ("early", "cert_days", "many", ["30", "14", "7", "3", "1"], "Warn before a certificate expires", "Each step gives a new notification.", [(str(d), "%d day%s" % (d, "" if d == 1 else "s")) for d in (30, 14, 7, 3, 1)]),
    ("early", "speed_on", "flag", False, "Measure the speed of the internet connection at intervals", "It downloads a file for up to 8 seconds. Others may notice that on a slow line, and it counts towards a data limit.", None),
    ("early", "speed_url", "url", "", "Address of a large file for the speed test", "Best from your own provider, 10 MB or more. A public test by Cloudflare: https://speed.cloudflare.com/__down?bytes=50000000", "optional"),
    ("early", "speed_every", "choice", 24, "Measure every", "", [(6, "6 hours"), (12, "12 hours"), (24, "24 hours")]),
    ("early", "speed_mb", "number", 50, "Data for one speed test at most (MB)", "", (2, 1000)),
    ("devices", "device_look", "choice", 15, "Look which devices are there", "One small test message to each device in the list. Important devices are watched all the time.", [(0, "Never"), (15, "Every 15 minutes"), (60, "Every hour")]),
    ("devices", "device_networks", "networks", [], "Networks that may be scanned for devices", "For example 192.168.1.0/24. Only enter networks that you are responsible for: a scan sends a message to every address in them. At most 4096 addresses in each.", None),
    ("devices", "device_scan", "choice", 0, "Scan them by itself", "", [(0, "Never, only when somebody starts it"), (1, "Every hour"), (6, "Every 6 hours"), (24, "Every day")]),
    ("devices", "device_unknown", "flag", True, "Tell when a scan finds an unknown device", "In the notification center.", None),
    ("sites", "site_late_after", "number", 3, "A location counts as reporting late after so many minutes without a report", "Its values are shown as old from then on, and no message is sent. Each location reports once a minute.", (2, 1440)),
    ("sites", "site_offline_after", "number", 5, "A location counts as offline after so many minutes without a report", "This is an outage: it appears under Incidents, and a message is sent if you want messages.", (3, 1440)),
    ("storage", "monitor_days", "number", 90, "Keep the history for (days)", "Every single test is kept for 2 days, and quarter-hour values after that.", (7, 1100)),
    ("storage", "monitor_max_mb", "number", 200, "Size of the history at most (MB)", "If it grows larger, the oldest part is deleted.", (10, 5000)),
    ("storage", "report_months", "number", 24, "Keep weekly and monthly reports for (months)", "", (1, 120)),
    ("backup", "backup_every", "choice", 0, "Make a backup by itself", "Without passwords. It is kept on this server; copy it elsewhere from time to time, or put the folder for backups on another disk.", [(0, "Never"), (1, "Every day"), (7, "Every week, on Monday")]),
    ("backup", "backup_time", "time", "02:30", "At", "", None),
    ("backup", "backup_history", "flag", False, "With the monitoring history", "The backup becomes much larger.", None),
    ("backup", "backup_keep", "number", 14, "How many of them are kept", "The oldest are deleted. Backups that you make by hand stay.", (1, 365)),
    ("alerts", "alert_down", "flag", True, "When something stops working", "", None),
    ("alerts", "alert_slow", "flag", False, "When a connection is slow or loses data", "", None),
    ("alerts", "alert_recovery", "flag", True, "When it works again", "Only for problems that a message was sent about.", None),
    ("alerts", "alert_warnings", "flag", False, "When there is an early warning", "For example, a certificate that expires soon.", None),
    ("alerts", "alert_devices", "flag", False, "When a scan finds an unknown device", "For important devices, you choose in the list of devices.", None),
    ("alerts", "alert_sites", "flag", True, "When something stops working at another location", "Turn this off if the locations send their own messages.", None),
    ("alerts", "alert_after", "number", 0, "Wait before the first message (minutes)", "Problems that end sooner are recorded, but no message is sent.", (0, 1440)),
    ("alerts", "alert_max", "number", 4, "Messages about the same part per hour at most", "Keeps an unstable connection from filling your inbox.", (1, 60)),
    ("alerts", "alert_remind", "number", 0, "Remind while a problem lasts, every (hours)", "0 sends no reminders.", (0, 168)),
    ("quiet", "quiet", "flag", False, "Keep quiet at certain times", "Messages then wait until the time is over. The notification center shows everything at once.", None),
    ("quiet", "quiet_from", "time", "22:00", "From", "", None),
    ("quiet", "quiet_to", "time", "07:00", "Until", "", None),
    ("quiet", "quiet_weekend", "flag", False, "Also all day on Saturday and Sunday", "", None),
    ("quiet", "quiet_urgent", "flag", False, "Send messages about outages even then", "Everything else waits.", None),
    ("digest", "digest_daily", "flag", False, "Daily summary", "In the notification center, and as a message if email or a webhook is turned on.", None),
    ("digest", "digest_weekly", "flag", False, "Weekly summary, on Mondays", "", None),
    ("digest", "digest_time", "time", "08:00", "Time of the summaries", "", None),
    ("alerts", "alert_weekly", "flag", False, "Send the weekly report by email", "", None),
    ("alerts", "alert_monthly", "flag", False, "Send the monthly report by email", "", None),
]
SCHEMA += [
    ("outages", "outage_detect", "flag", True, "Look for the common cause of several failures", "If 48 devices stop answering because their switch is off, you get one incident about the switch, not 48. Each device is still tested and recorded by itself.", None),
    ("outages", "outage_least", "number", 2, "How many parts must fail together before NetMedic suspects something above them", "Only for causes that nobody watches. A watched switch that does not answer is always the cause of what hangs on it.", (2, 50)),
    ("outages", "outage_window", "number", 10, "Failures belong together if they begin within (minutes)", "A longer time finds slow failures, for example when batteries run empty, but may join things that have nothing to do with each other.", (1, 60)),
    ("outages", "outage_confidence", "number", 60, "How sure NetMedic must be before it names a cause (%)", "Below this, the failures stay separate incidents and each of them is told. A suspicion is always shown as one.", (30, 95)),
    ("outages", "outage_suppress", "flag", True, "Send one message for one cause", "Nothing is hidden: the message lists what else is affected. Failures that do not depend on the cause always get their own message.", None),
    ("outages", "recovery_together", "flag", True, "Tell that it is over only when everything works again", "One message for the whole incident instead of one for each part.", None),
    ("outages", "outage_grace", "number", 5, "What is still down so many minutes after its cause works again becomes an incident of its own", "So a device that did not come back after a power failure is not overlooked. 0: never.", (0, 240)),
    ("flapping", "flap_count", "number", 4, "A part counts as unstable after so many failures", "They stay one incident instead of many short ones.", (3, 50)),
    ("flapping", "flap_minutes", "number", 60, "Within (minutes)", "", (10, 1440)),
    ("flapping", "flap_quiet", "number", 10, "It counts as working again when it was quiet for (minutes)", "Only for unstable parts. The message that it works again waits until then.", (1, 240)),
    ("escalation", "escalate_after", "number", 0, "First step: tell somebody else when nobody has acknowledged an incident for (minutes)", "0 turns it off. A maintenance window stops it.", (0, 10080)),
    ("escalation", "escalate_to", "emails", [], "First step: email addresses", "Empty: the usual receivers. The webhook gets the message as well.", None),
    ("escalation", "escalate_again", "number", 0, "Second step after (minutes)", "Counted from the beginning of the incident as well. 0 turns it off.", (0, 10080)),
    ("escalation", "escalate_again_to", "emails", [], "Second step: email addresses", "", None),
    ("escalation", "escalate_least", "choice", "high", "Only for incidents that are at least", "NetMedic estimates how bad an incident is from what has failed and how much depends on it. Everybody who may work on incidents can change that.", [("critical", "Critical"), ("high", "High"), ("medium", "Medium"), ("low", "Low, so all of them")]),
    ("changes", "change_kinds", "many", [k[0] for k in CHANGES], "What is recorded", "Only what a source reports: SNMP, NetBox, GLPI, Zabbix, the scan of the network, and what people change in NetMedic.", CHANGES),
    ("changes", "change_tell", "many", [], "What appears in the notification center", "Each kind that you choose here gives an entry when it changes. Several changes at the same time are one entry.", CHANGES),
    ("changes", "change_mail", "flag", False, "Send these also by email and webhook", "Only what is chosen above.", None),
    ("virtual", "virt_cpu", "number", 90, "Node: warn when the processors are busier than (%)", "On average over more than an hour.", (10, 100)),
    ("virtual", "virt_memory", "number", 92, "Node: warn when the memory is fuller than (%)", "On average over more than an hour.", (10, 100)),
    ("virtual", "virt_wait", "number", 20, "Node: warn when processors wait for disks longer than (%)", "Proxmox calls it I/O delay.", (1, 100)),
    ("virtual", "virt_storage", "number", 85, "Storage, pool or datastore: warn when it is fuller than (%)", "", (10, 99)),
    ("virtual", "virt_osd", "number", 80, "Disk of Ceph: warn when it is fuller than (%)", "Ceph itself warns at 85% and stops writing at 95%.", (10, 94)),
    ("virtual", "virt_stuck", "number", 15, "High Availability: a guest is stuck after (minutes)", "For example, while it is being moved.", (2, 1440)),
    ("virtual", "virt_flaps", "number", 3, "High Availability: warn after so many unexpected moves in 24 hours", "", (2, 50)),
    ("virtual", "virt_backup", "flag", True, "Warn about guests without a good backup", "It follows the policies on the page Backup protection. It needs a connection to Proxmox Backup Server.", None),
    ("virtual", "virt_hours", "number", 14, "Keep values of each hour for (days)", "", (2, 90)),
    ("virtual", "virt_long", "number", 730, "Keep values of each day for (days)", "Needed for forecasts and long reports.", (30, 1900)),
    ("virtual", "virt_tasks", "number", 90, "Keep the tasks for (days)", "", (7, 730)),
    ("meraki", "meraki_delay", "number", 150, "Internet uplink: poor when the delay is longer than (ms)", "As the appliance measures it, on average over five minutes.", (10, 2000)),
    ("meraki", "meraki_loss", "number", 5, "Internet uplink: poor when more is lost than (%)", "On average over five minutes.", (1, 100)),
    ("meraki", "meraki_clients", "number", 40, "Access point: warn when it has more clients than", "", (5, 500)),
    ("meraki", "meraki_busy", "number", 65, "Access point: warn when a channel is busier than (%)", "On average over an hour. Above that, everybody on this channel waits.", (10, 100)),
    ("meraki", "meraki_failed", "number", 20, "Access point: warn when more tries to connect fail than (%)", "In the last 24 hours, and only with at least 20 tries.", (1, 100)),
    ("meraki", "meraki_snr", "number", 20, "Wireless client: the signal is weak below (dB)", "The distance between signal and noise. For calls, 25 dB and more is good.", (5, 50)),
    ("meraki", "meraki_port_busy", "number", 80, "Switch port: almost full above (%)", "Each direction for itself, because a cable carries both at once.", (30, 100)),
    ("meraki", "meraki_port_minutes", "number", 30, "Switch port: warn after it was almost full for (minutes)", "Short peaks are normal.", (5, 720)),
    ("meraki", "meraki_crc", "number", 100, "Switch port: warn after so many damaged packets in 24 hours", "CRC errors and fragments, if they are also more than 0.02% of all packets.", (1, 1000000)),
    ("meraki", "meraki_flaps", "number", 8, "Switch port: warn when the link changes more often in 24 hours than", "Going up and going down count once each. A computer that is turned on and off makes some changes a day.", (2, 500)),
    ("meraki", "meraki_repeat", "number", 50, "Wireless client: warn after so many failed tries in 24 hours", "One device that tries again and again, for example with an old password.", (10, 100000)),
    ("meraki", "meraki_licence", "number", 60, "Warn before licenses end (days)", "When they have ended, Cisco Meraki turns the devices off after a while.", (7, 365)),
    ("changes", "change_days", "number", 365, "Keep the changes for (days)", "Longer than the measurements, because they need little space.", (7, 3650)),
    ("changes", "change_gone", "number", 3, "A record counts as removed after so many complete readings without it", "One reading that failed or stopped in the middle never removes anything.", (2, 20)),
]
DEFAULTS = {key: default for _, key, _, default, _, _, _ in SCHEMA}


def _address(text):
    try:
        return str(ipaddress.ip_address(text))
    except ValueError:
        raise UserError("%s is not an IP address" % text[:60])


def host_name(text, what="host name"):
    text = text.strip().strip("[]")
    try:
        return str(ipaddress.ip_address(text))
    except ValueError:
        pass
    if not text.isascii():
        try:
            text = text.encode("idna").decode()
        except UnicodeError:
            raise UserError("%s is not a valid %s" % (text[:60], what))
    if not HOST.match(text) or re.match(r"^[\d.]+$", text):
        raise UserError("%s is not a valid %s" % (text[:60] or "An empty text", what))
    return text.rstrip(".").lower()


def _destination(text):
    if "/" in text:
        try:
            return str(ipaddress.ip_network(text, strict=False))
        except ValueError:
            raise UserError("%s is not a network such as 10.0.5.0/24" % text[:60])
    if text.startswith("*."):
        return "*." + host_name(text[2:])
    return host_name(text)


def _own_network(text):
    try:
        net = ipaddress.ip_network(text, strict=False)
    except ValueError:
        raise UserError("%s is not a network such as 192.168.1.0/24" % text[:60])
    if net.version != 4 or net.num_addresses > 4096:
        raise UserError("%s is too large to scan; the limit is a /20 with 4096 addresses" % text[:60])
    if net.is_global or net.is_multicast or net.is_loopback:
        raise UserError("%s is not a private network" % text[:60])
    return str(net)


def web_url(text, schemes=("http", "https")):
    try:
        u = urlsplit(text)
        port = u.port
    except ValueError:
        raise UserError("%s is not a valid web address" % text[:60])
    if u.scheme.lower() not in schemes or not u.hostname or port == 0 or u.username or u.password or re.search(r"[\s\x00-\x1f\x7f]", text):
        raise UserError("%s is not a valid web address (it must start with http:// or https:// and contain no password)" % text[:60])
    host_name(u.hostname)
    return text


def _clean(kind, value, extra, label):
    if kind == "flag":
        if not isinstance(value, bool):
            raise UserError("%s must be on or off" % label)
        return value
    if kind == "choice":
        for v, _ in extra:
            if str(v) == str(value) and not isinstance(value, bool):
                return v
        raise UserError("bad choice for %s" % label)
    if kind == "many":
        if not isinstance(value, list) or any(v not in [c[0] for c in extra] for v in value):
            raise UserError("bad choice for %s" % label)
        return [c[0] for c in extra if c[0] in value]
    if kind == "number":
        try:
            number = float(value)
            if isinstance(value, bool) or number != int(number):
                raise ValueError
        except (TypeError, ValueError, OverflowError):
            raise UserError("%s must be a whole number" % label)
        if not extra[0] <= number <= extra[1]:
            raise UserError("%s must be between %d and %d" % (label, extra[0], extra[1]))
        return int(number)
    if kind == "emails":
        value = [v for v in re.split(r"[\s,;]+", value) if v] if isinstance(value, str) else value
        if not isinstance(value, list) or len(value) > 20 or not all(isinstance(v, str) and re.match(r"^[^@\s,;<>\x00-\x1f]{1,64}@[A-Za-z0-9.-]{1,190}$", v) for v in value):
            raise UserError("%s: enter addresses such as it@example.com, one in each line" % label)
        return list(dict.fromkeys(value))
    if kind == "ids":
        if not isinstance(value, list) or len(value) > 1000 or not all(isinstance(v, str) and re.match(r"^[0-9a-f]{12}$", v) for v in value):
            raise UserError("bad choice for %s" % label)
        return list(dict.fromkeys(value))
    if kind in ("addresses", "domains", "destinations", "networks"):
        if isinstance(value, str):
            value = re.split(r"[\s,;]+", value.strip())
        if not isinstance(value, list) or len(value) > 100 or not all(isinstance(v, str) for v in value):
            raise UserError("%s must be a list" % label)
        convert = {"addresses": _address, "domains": lambda t: host_name(t.lstrip("*").lstrip("."), "domain"), "destinations": _destination, "networks": _own_network}[kind]
        try:
            return list(dict.fromkeys(convert(v.strip()) for v in value if v.strip()))
        except UserError as e:
            raise UserError("%s: %s" % (label, e))
    if not isinstance(value, str) or len(value) > 500:
        raise UserError("%s must be text" % label)
    value = value.strip()
    if kind == "url" and extra == "optional" and not value:
        return value
    if kind == "line":
        if len(value) > 60 or re.search(r"[\x00-\x1f\x7f]", value):
            raise UserError("%s must be one line of at most 60 characters" % label)
        return value
    if kind == "time":
        m = re.match(r"^(\d\d?):(\d\d)$", value)
        if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
            raise UserError("%s must be a time such as 22:00" % label)
        return "%02d:%s" % (int(m.group(1)), m.group(2))
    if kind == "zone":
        if value and not re.match(r"^[A-Za-z][A-Za-z0-9_+-]*(/[A-Za-z0-9_+-]+){0,2}$", value):
            raise UserError("%s: use a name such as Europe/Berlin" % label)
        return value
    try:
        return web_url(value) if kind == "url" else host_name(value)
    except UserError as e:
        raise UserError("%s: %s" % (label, e))


def validate(changes, base=None):
    """Apply `changes` to `base` (default: the defaults). Raises UserError and changes nothing if anything is wrong."""
    if not isinstance(changes, dict):
        raise UserError("bad request")
    out = dict(DEFAULTS if base is None else base)
    known = {row[1]: row for row in SCHEMA}
    for key, value in changes.items():
        if key not in known:
            raise UserError("unknown setting: %s" % str(key)[:60])
        _, _, kind, _, label, _, extra = known[key]
        out[key] = _clean(kind, value, extra, label)
    for low, high, what in (("latency_good_ms", "latency_warn_ms", "delay"), ("dns_good_ms", "dns_warn_ms", "name lookup")):
        if out[low] >= out[high]:
            raise UserError("the \"good\" limit for %s must be below the \"warn\" limit" % what)
    if out["site_late_after"] > out["site_offline_after"]:
        raise UserError("a location must not count as offline before it counts as reporting late")
    if not out["internet_targets"]:
        raise UserError("enter at least one address that proves internet access")
    if out["speed_on"] and not out["speed_url"]:
        raise UserError("enter the address of a file for the speed test")
    if out["dns_policy"] == "approved" and not out["dns_approved"]:
        raise UserError("enter at least one approved DNS server, or choose another DNS policy")
    return out


def path():
    explicit = os.environ.get("NETMEDIC_SETTINGS")
    return explicit or (os.path.join(os.environ["NETMEDIC_DATA"], "settings.json") if os.environ.get("NETMEDIC_DATA") else None)


_cache = (None, None, None)


def current():
    """The settings in force. A damaged value falls back to its default instead of stopping every command."""
    global _cache
    where = path()
    try:
        st = os.stat(where) if where else None
    except OSError:
        st = None
    if not st:
        return dict(DEFAULTS)
    stamp = (st.st_mtime_ns, st.st_size, st.st_ino)
    if _cache[:2] == (where, stamp):
        return dict(_cache[2])
    out = dict(DEFAULTS)
    try:
        with open(where, encoding="utf-8") as f:
            stored = json.load(f)
        for key, value in stored.items() if isinstance(stored, dict) else ():
            try:
                out = validate({key: value}, out)
            except UserError:
                if key in ("dns_policy", "latency_good_ms", "latency_warn_ms", "dns_good_ms", "dns_warn_ms", "speed_on", "site_late_after", "site_offline_after"):
                    try:                               # these depend on one another: try them together
                        out = validate({k: v for k, v in stored.items() if k in DEFAULTS}, out)
                    except UserError:
                        pass
    except (OSError, ValueError):
        pass
    _cache = (where, stamp, out)
    return dict(out)


def write_json(where, data):
    """Replace a file in one step, readable only for its owner."""
    part = "%s.%d.part" % (where, os.getpid())
    try:
        with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        os.replace(part, where)
    except OSError as e:
        raise UserError("cannot save %s: %s" % (os.path.basename(where), e.strerror))


def save(where, changes):
    out = validate(changes, current())
    write_json(where, {k: v for k, v in out.items() if v != DEFAULTS[k]})
    return out


def describe():
    """The settings page: everything but the values."""
    return {"groups": [{"name": g, "label": l} for g, l in GROUPS],
            "fields": [{"group": g, "key": k, "kind": kind, "default": d, "label": l, "help": h, "choices": [list(c) for c in x] if kind in ("choice", "many") else None,
                        "range": list(x) if kind == "number" else None} for g, k, kind, d, l, h, x in SCHEMA]}


def approved(host, ips=(), rules=None):
    """Is this destination on the administrator's list? All its addresses have to be, if the name itself is not."""
    rules = current()["approved"] if rules is None else rules
    host = host.lower().rstrip(".").strip("[]")
    nets = []
    for r in rules:
        if "/" in r:
            nets.append(ipaddress.ip_network(r))
        elif host == r or r.startswith("*.") and host.endswith(r[1:]):
            return True
    try:
        ips = [str(ipaddress.ip_address(host))]
    except ValueError:
        pass
    return bool(ips) and all(any(ipaddress.ip_address(ip.split("%")[0]) in n for n in nets) or ip in rules for ip in ips)
