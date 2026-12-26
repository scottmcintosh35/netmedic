"""What common problems of Zabbix mean in plain English, and what to do. The names are those of the templates that come with Zabbix."""
import re

# (pattern in the name of the problem, what it means, what to do, the guided test that helps)
WORDS = [(re.compile(p, re.I), means, todo, test) for p, means, todo, test in (
    (r"unavailable by icmp|icmp ping.*unavailable|is unreachable|host is down", "Zabbix gets no answer to its pings. The device is off, or the way to it is interrupted.", "Test the device from NetMedic. If it does not answer here either, check its power and its network cable.", "app"),
    (r"icmp.*(loss)|packet loss", "A part of the test packets to this device gets lost. Calls and remote sessions suffer first.", "Look for a damaged cable, an overloaded line or a bad Wi-Fi connection on the way to the device.", "app"),
    (r"icmp.*(response time|latency)|high (response time|latency)", "The device answers, but slowly.", "Check whether the line to it is overloaded, and whether the device itself is very busy.", "app"),
    (r"(zabbix )?agent.*(not available|unreachable|unavailable)|active checks are not available", "The Zabbix program on this machine does not report. The machine itself may still work.", "Test the machine from NetMedic. If it answers, start the service \"Zabbix agent\" there again and check that its firewall allows port 10050.", "app"),
    (r"no snmp data|snmp.*(not available|unreachable|timeout)", "The device does not answer to SNMP. It may be off, or its SNMP access was changed.", "Test whether the device answers at all. If it does, compare the SNMP user, password and allowed addresses in the device.", "app"),
    (r"(ipmi|jmx|proxy).*(not available|unavailable|unreachable)|has not been seen|last seen", "A helper that Zabbix needs to see this device does not answer.", "Check that this helper is running and can be reached.", "app"),
    (r"certificate.*(expire|invalid|not valid)|expires? (soon|in)", "The certificate of a website or service is no longer valid or will expire soon. Browsers will warn people or refuse the page.", "Renew the certificate on the server.", "website"),
    (r"(http|https|web|nginx|apache|iis).*(is down|unavailable|not available|not running|failed)|failed step|web scenario", "A website or web server does not answer as it should.", "Test the website from NetMedic: it shows at which step it fails.", "website"),
    (r"\bdns\b.*(down|fail|not)|unable to resolve", "Names of computers cannot be looked up. To people it looks as if the internet were down.", "Test the internet connection from NetMedic; it checks the name lookup as well.", "internet"),
    (r"(service|process|daemon).*(is down|not running|is not running|stopped)|is down on|number of processes.*0", "A program on this machine is not running, or does not answer.", "Start the service again, and look into its log for the reason.", "app"),
    (r"(mysql|mariadb|postgres|mssql|sql server|oracle|redis|mongo|rabbitmq|docker|kubernetes|exchange|ldap|smtp|imap|ssh|ftp|ntp)\b.*(down|unavailable|not available|failed)", "A service on this machine does not answer.", "Check whether it is running, and look into its log for the reason.", "app"),
    (r"(disk|space|fs \[|filesystem|volume|storage pool|datastore).*(critically low|is low|full|used|less than|free)|free disk space|out of (disk )?space", "A disk is almost full. When it is full, programs stop, and nothing can be saved any more.", "Delete or move what is not needed, such as old backups and logs, or enlarge the disk.", ""),
    (r"inode", "A disk has too many small files. Although there is space, nothing can be saved any more.", "Find folders with very many small files, such as sessions or mail queues, and clean them up.", ""),
    (r"disk.*(read|write|request|response|utili[sz]ation|overload|queue)", "The disks of this machine cannot keep up. Everything on it feels slow.", "Look which program reads or writes so much. Backups and virus scans are common reasons.", ""),
    (r"(raid|array|physical disk|virtual disk|disk \[|drive).*(fail|degraded|critical|not ok|warning|fault|error)", "A disk has failed or is about to fail. Often the data is still there, but without a reserve.", "Replace the disk soon, and check that the last backup is good.", ""),
    (r"cpu|processor|load average", "The processor of this machine is very busy. Programs on it react slowly.", "Look which program uses it. If it stays like this, the machine needs less work or more power.", ""),
    (r"swap", "The machine has too little memory and uses the much slower disk instead.", "Look which program uses the memory, or give the machine more.", ""),
    (r"memory", "The memory of this machine is almost full. Programs may become slow or be ended.", "Look which program uses it. Restarting that program helps for the moment.", ""),
    (r"(link down|interface.*down|port.*down|operational status.*(down|changed))", "A network port has lost its connection: the cable was pulled out, or the device at the other end is off.", "If something should be connected there, check the cable and the device at the other end.", ""),
    (r"lower speed|speed.*(changed|lower)|half.?duplex|duplex", "A network port works more slowly than before. A damaged cable is the usual reason.", "Replace the cable, and look at the port of the switch.", ""),
    (r"bandwidth|(inbound|outbound).*traffic|traffic is (too )?high", "A line or a port is almost fully used. Everything that goes through it becomes slow.", "Find out who sends or receives so much. Backups and updates are common reasons.", "slow"),
    (r"error rate|errors on|discard", "Data arrives damaged at a network port or is thrown away. The connection becomes slow and unreliable.", "Replace the cable or the transceiver, and check the port at the other end.", ""),
    (r"temperature|too hot|overheat", "The device is too hot. It may shut itself down, and its life becomes shorter.", "Check the fans, dust, and the air conditioning of the room.", ""),
    (r"\bfan\b", "A fan has a fault. Without it, the device overheats sooner or later.", "Have the fan or the device replaced.", ""),
    (r"power supply|\bpsu\b", "A power supply has a fault or no power. The device may run on its last one.", "Check its cable, then have the power supply replaced.", ""),
    (r"battery|on battery|\bups\b|mains|utility power|input voltage", "The UPS reports a problem with the power or with its battery.", "Check whether there is a power failure. If not, look at the display of the UPS; its battery may need to be replaced.", ""),
    (r"voltage", "A voltage in the device is outside of its limits.", "Check the power supply of the device.", ""),
    (r"has (just )?been restarted|has been restarted|uptime <|was restarted|has just been restarted", "The machine started again a short time ago.", "If nobody planned it, look for the reason: an update, a loss of power, or a crash.", ""),
    (r"time is out of sync|clock|\bntp\b", "The clock of this machine is wrong. Signing in and encrypted connections can fail because of it.", "Check that the machine gets its time from a time server.", ""),
    (r"passwd has been changed|checksum.*changed|failed login|brute|authentication fail", "Something that matters for security has changed or was tried.", "Ask who did it. If nobody knows, treat it as a security incident.", ""),
    (r"has (been )?changed|number of installed packages|new version", "Something about this machine is different from before. That is information, not a fault.", "Check that the change was planned.", ""),
    (r"backup|job.*(fail|error)", "A backup or another job has failed.", "Look into its log, and run it again. Without a good backup, data can be lost for good.", ""),
    (r"queue|busy|utilization of .*process|cache", "A program has more to do than it can manage, or its memory for this is too small.", "If it lasts, its settings or the machine need to be enlarged. Problems of Zabbix itself belong to its administrator.", ""),
    (r"no data|failed to fetch|nodata|not received", "Zabbix gets no new values, so it does not know how things are.", "Test whether the machine answers. If it does, check the program that delivers the values.", "app"),
    (r"response time|too long|slow quer|timeout", "Something answers, but too slowly.", "Test it from NetMedic to see whether the network or the server is slow.", "app"),
)]
GENERAL = "NetMedic does not know this kind of problem. It was set up in Zabbix, and the name says what was measured."


def explain(name):
    """{"means", "todo", "test", "known"} for the name of a problem."""
    for pattern, means, todo, test in WORDS:
        if pattern.search(name or ""):
            return {"means": means, "todo": todo, "test": test, "known": True}
    return {"means": GENERAL, "todo": "Open the problem in Zabbix to see its values and its description.", "test": "app", "known": False}
