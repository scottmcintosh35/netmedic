"""What each command does, when to use it, how to read its result, and examples.

One source for `netmedic COMMAND -h` and for the browser interface. In the examples {gateway} and {iface}
stand for this host's own; the browser fills them in, the command line shows typical values.
"""
import argparse
import shlex

TYPICAL = {"gateway": "192.168.1.1", "iface": "eth0"}

GUIDE = {
    "doctor": {
        "about": "Tests this server's whole network in order: cable, IP address, routing, gateway, internet, MTU, DNS, TCP, web and clock. "
                 "It then names the first failure, which is usually the cause of all the later ones. Start here when you do not know what is wrong.",
        "when": ["Nothing works, or everything is slow", "You have just changed something and want to be sure all is well", "You want proof that the network is healthy"],
        "read": [("START HERE", "the one problem to fix first; run doctor again afterwards"),
                 ("✔", "this layer works"), ("!", "works, but deserves a look"), ("skipped", "could not be tested because an earlier step failed")],
        "examples": [("doctor", "Test everything, including the internet"),
                     ("doctor --offline", "An isolated network: test only the local part and contact nothing outside"),
                     ("doctor --name intranet.example.com", "Test DNS and HTTPS with your own site instead of www.google.com")]},
    "solve": {
        "about": "Guided tests for people who know the problem, but not the network: no internet, a slow connection, a website, printer, shared folder, VPN or application that does not open, "
                 "calls that break up, a connection that keeps dropping. The browser interface offers the same tests as large buttons. Without a problem it lists them.",
        "when": ["You want an answer in plain English", "You do not know which of the other commands fits"],
        "read": [("START HERE", "the main finding; the lines above it show how it was found"), ("health score", "100 minus an explained deduction for everything that is not right")],
        "examples": [("solve", "List the problems"), ("solve internet", "The internet does not work: where does it stop?"), ("solve website https://example.com/login", "One page does not open"),
                     ("solve printer 192.168.1.50", "Is the printer there, and does it accept print jobs?"), ("solve drops --minutes 5", "Watch the connection for five minutes and record every interruption")]},
    "check": {
        "about": "Finds out why one host, port or website cannot be reached. It follows the same steps a connection takes: look up the name, choose a route, "
                 "reach the host, open the port, then TLS and HTTP. It stops at the step that fails and tells you what to do.",
        "when": ["One site or server is unreachable while others work", "An application says \"connection refused\" or \"timed out\"", "You need to know whether the network, a firewall or the server is to blame"],
        "read": [("refused", "the server is up, but nothing listens on that port"), ("silently dropped", "a firewall blocks the port"),
                 ("no answer at all", "the host is down or the path is cut; the trace shows where"), ("cannot resolve", "a DNS problem, not a connection problem")],
        "examples": [("check example.com:443", "Can this server open a connection to port 443?"),
                     ("check https://example.com/login", "A full web address: also tests the certificate and the web server's answer"),
                     ("check {gateway}", "Only a host: tests the name, the route and ping"),
                     ("check 10.0.0.5:3389", "Why does Remote Desktop to this machine not connect?")]},
    "links": {
        "about": "Lists every network interface with its state, speed, duplex, MTU, errors and addresses. Give one interface to see its driver, vendor, link settings and every counter.",
        "when": ["You want to see which interface is up and which address it has", "A connection is slower than the cable should allow", "You suspect a bad cable, port or transceiver"],
        "read": [("no carrier", "no cable, or the other end is off"), ("half", "half duplex: a speed setting does not match the switch"),
                 ("ERRS", "damaged packets: suspect the cable, the port or the SFP"), ("DROPS", "packets thrown away, often because of overload")],
        "examples": [("links", "All interfaces in one table"), ("links {iface}", "Everything about one interface")]},
    "watch": {
        "about": "Shows live traffic per interface, refreshed every second, with new errors and drops. It runs until you stop it or for the number of samples you choose.",
        "when": ["You want to know whether the line is full right now", "You are moving a cable and want to see whether the errors stop"],
        "read": [("RX / TX", "received / sent"), ("NEW ERRS", "errors since the last sample; anything but 0 is happening right now")],
        "examples": [("watch", "Every interface, until you stop it"), ("watch {iface} -n 60", "One interface for a minute"), ("watch {iface} -t 10", "One line every 10 seconds, for longer observation")]},
    "neigh": {
        "about": "Shows the devices this server has recently talked to on its own network: IP address, MAC address, vendor and state. This is the ARP table, and its IPv6 equivalent.",
        "when": ["You need the MAC address behind an IP address", "One device on the same network cannot be reached", "You suspect ARP spoofing"],
        "read": [("REACHABLE / STALE", "the device has answered; STALE only means not recently"), ("FAILED / INCOMPLETE", "nobody answers for that address: the device is off, in another VLAN, or the address is wrong"),
                 ("locally administered", "a virtual machine, a container, or a phone with a random MAC address")],
        "examples": [("neigh", "All neighbours"), ("neigh -i {iface}", "Only those on one interface")]},
    "arp": {
        "about": "Asks the local network \"who has this IP address?\" and lists every device that answers. Two answers mean two devices use the same address. "
                 "It also finds devices that ignore ping, because no device on a network can ignore ARP and still work.",
        "when": ["A device drops off now and then, as with an IP address conflict", "You want to be sure an address is free before you use it", "A device does not answer ping and you want to know whether it is there"],
        "read": [("one MAC address", "exactly one device has this address: good"), ("DUPLICATE IP", "two devices fight over the address; find both MACs on your switch"),
                 ("no answer", "nobody on this network uses the address")],
        "examples": [("arp {gateway}", "Does more than one device claim to be the gateway?"), ("arp 192.168.1.50", "Is this address free?"), ("arp {gateway} -c 20", "Ask 20 times, to catch a conflict that comes and goes")]},
    "lldp": {
        "about": "Listens for the announcements that managed switches send, and tells you the name of the switch, the port and the VLAN this server is plugged into. It sends nothing itself. "
                 "Switches announce themselves only every 30 to 60 seconds, so give it a minute.",
        "when": ["You need to know which switch port to look at", "You are documenting a rack or checking the cabling"],
        "read": [("connected to", "the name of the switch"), ("port", "the port on the switch"), ("nothing heard", "LLDP/CDP is off on the switch, or this is a virtual machine and its virtual switch does not pass it on")],
        "examples": [("lldp", "Listen for up to 65 seconds"), ("lldp -i {iface}", "Listen on one interface"), ("lldp -t 130", "Wait longer, for switches that announce rarely")]},
    "dhcp": {
        "about": "Asks for an address the way a new device would, and lists every DHCP server that offers one, with the address, gateway and DNS servers it hands out. It never takes the lease, so nothing changes.",
        "when": ["Devices get no address, or one from the wrong range", "You suspect that somebody connected a home router", "You want to see which DNS servers and gateway DHCP hands out"],
        "read": [("one server", "normal"), ("2 servers", "fine for a planned failover pair; otherwise one is a rogue, and its MAC address helps you find it"),
                 ("no DHCP server answered", "server down or out of addresses, wrong VLAN, or a missing relay")],
        "examples": [("dhcp", "Who hands out addresses here?"), ("dhcp -i {iface}", "Ask on one interface"), ("dhcp --timeout 15", "Wait longer for a slow server or relay")]},
    "route": {
        "about": "Shows where this server sends its traffic. Without a target it lists the routing table and points out mistakes; with a target it shows the exact gateway, interface and source address that would be used.",
        "when": ["Traffic leaves through the wrong interface or VPN", "The server has more than one network and replies go astray", "You want to check a new static route"],
        "read": [("next hop", "the router the traffic goes to first"), ("source address", "the address the other side sees"), ("default", "the route for everything that has no route of its own")],
        "examples": [("route", "The routing table, checked for mistakes"), ("route 8.8.8.8", "Which way does traffic to this address go?"),
                     ("route 10.20.0.5 -S 192.168.1.10", "The same, but as if sent from another address of this server"), ("route --all", "Every routing table, including those of VPNs and policy routing")]},
    "ping": {
        "about": "Sends small packets and measures how many come back and how long they take. It reports loss, average and worst times, jitter, and an estimate of voice call quality. "
                 "Several targets run at the same time, so you can compare them.",
        "when": ["You want to know whether a host answers, and how fast", "Calls or video break up", "You want to compare the gateway with the internet to see which part is slow"],
        "read": [("LOSS", "0% is normal; steady loss of 1% or more is felt in calls and slows transfers"), ("P95", "95 of 100 answers were at least this fast: better than the average for judging how it feels"),
                 ("JITTER", "how much the time varies; over 30 ms is bad for calls"), ("MOS", "estimated call quality: above 4 is good, below 3.5 is poor")],
        "examples": [("ping {gateway}", "Is the local network fine?"), ("ping {gateway} 1.1.1.1 example.com -c 50", "Compare near and far: the first one with loss shows where the trouble starts"),
                     ("ping 1.1.1.1 -c 300 -t 0.2", "One minute at 5 packets a second, to measure small losses"), ("ping 10.0.0.5 -s 1472 --df", "Do full-size 1500-byte packets get through?"),
                     ("ping 10.0.0.5 --dscp 46", "Marked as voice, to test your QoS rules")]},
    "trace": {
        "about": "Lists every router between this server and a target, with the time to each. It can send ICMP, UDP or TCP; TCP to the real port shows the path that the service itself takes, which firewalls often treat differently.",
        "when": ["A target is unreachable and you want to see where the path ends", "You want to know which providers or VPNs traffic passes through", "Ping is blocked, but a web server should answer"],
        "read": [("HOP", "one router; 1 is your gateway"), ("*", "that router did not answer in time; harmless when later hops do answer"),
                 ("MS", "three measurements; a jump that stays high for all later hops shows where the delay starts")],
        "examples": [("trace example.com", "The path to a site"), ("trace example.com --tcp -p 443", "The path of real HTTPS traffic, through firewalls that block ping"),
                     ("trace 1.1.1.1 --asn", "Also show which company owns each hop"), ("trace 10.20.0.5 -n", "Faster, without looking up names")]},
    "mtr": {
        "about": "Repeats a trace many times and keeps the loss and delay of every hop. It then says at which hop real loss begins, and ignores routers that are merely too busy to answer.",
        "when": ["A connection is slow or drops now and then", "You need evidence for your internet provider", "Ping shows loss and you want to know where"],
        "read": [("loss that continues to the last row", "real: the fault is at the hop where it starts, or just before it"), ("loss at one hop only", "not a fault: that router answers traces slowly but forwards normally"),
                 ("WORST", "a high value here with a low average means short bursts of delay")],
        "examples": [("mtr 1.1.1.1", "20 rounds: enough for a clear fault"), ("mtr example.com -c 200", "200 rounds: finds loss of about 1%, and makes good evidence for a provider"),
                     ("mtr example.com --tcp -p 443", "The same with real HTTPS connections"), ("mtr 1.1.1.1 --asn", "Also show who owns each hop")]},
    "mtu": {
        "about": "Finds the largest packet that reaches a target without being split. It detects MTU black holes, where large packets vanish without an error: small things work while downloads, VPNs and logins hang.",
        "when": ["Websites start to load and then hang", "SSH connects, but freezes when there is a lot of output", "You have a VPN, PPPoE or tunnel and want the right MTU"],
        "read": [("1500", "normal for Ethernet"), ("1492 / 1420 / 1400", "typical for PPPoE and VPNs: fine as long as it is reported"), ("MTU BLACK HOLE", "a fault; the result includes the three usual ways to fix it")],
        "examples": [("mtu 1.1.1.1", "The largest packet on the way to the internet"), ("mtu 10.20.0.5", "The largest packet through a VPN to this server"), ("mtu 10.0.0.5 --max 9000", "Do jumbo frames work all the way?")]},
    "sweep": {
        "about": "Pings every address of a subnet and lists the devices that are in use, with name, MAC address and vendor. On the server's own network it also finds devices that ignore ping. The limit is a /16.",
        "when": ["You want to know what is connected to a network", "You are looking for a device whose address you do not know", "You need a free address"],
        "read": [("SEEN BY ping", "the device answers ping"), ("ARP only", "the device is there but ignores ping"), ("VENDOR", "the maker of the network card, when it is known")],
        "examples": [("sweep", "This server's own subnet"), ("sweep 192.168.10.0/24", "Another subnet that this server can reach"), ("sweep 10.0.0.0/22 -n", "A larger one, without looking up names")]},
    "subnet": {
        "about": "A subnet calculator. It shows the network, netmask, usable range and broadcast address, splits a network into smaller ones, joins several into fewer, and tells whether an address belongs to a network. It sends nothing.",
        "when": ["You are planning addresses or VLANs", "You need a netmask or wildcard for a router or an access list", "Two networks may overlap"],
        "read": [("usable", "how many devices fit"), ("wildcard", "the inverted netmask that Cisco access lists use")],
        "examples": [("subnet 192.168.10.0/24", "Range, netmask and broadcast"), ("subnet 10.0.0.0/22 --split 24", "Divide a /22 into /24 networks"),
                     ("subnet 10.0.0.0/22 --contains 10.0.3.77", "Is this address inside?"), ("subnet 10.0.0.0/24 10.0.1.0/24", "Summarise several networks and check them for overlap")]},
    "port": {
        "about": "Tries to connect to one or many ports and tells open, closed and filtered apart. That difference matters: closed means the server answered \"no\", filtered means a firewall said nothing. Without a port it tries about 50 common ones.",
        "when": ["You want to know whether a service is reachable from here", "You want to check a firewall rule", "You want to see what a device offers"],
        "read": [("open", "a service is listening and reachable"), ("closed", "the host is reachable, but nothing listens on that port"), ("filtered", "no answer: a firewall drops it, or the host is down"),
                 ("open|filtered", "UDP only: silence, which can mean either")],
        "examples": [("port example.com:443", "One port"), ("port {gateway}", "The common ports of a device"), ("port 10.0.0.5 22,80,443,3389 --all", "A few ports, also listing the closed ones"),
                     ("port 10.0.0.5 1-1024", "A whole range"), ("port 10.0.0.5:22 --banner", "Also read which software answers"), ("port {gateway}:53 --udp", "A UDP port, here DNS")]},
    "sockets": {
        "about": "Lists the services that listen on this server and its current connections, with round-trip time and retransmissions for each. It warns about typical trouble, such as programs that do not close connections.",
        "when": ["You want to know which ports this server offers", "A program cannot start because its port is taken", "You want to see which connection is slow or losing packets"],
        "read": [("0.0.0.0 or ::", "reachable from every network"), ("127.0.0.1", "reachable only from the server itself"), ("RETRANS", "packets sent again on that connection: loss on its path"),
                 ("CLOSE_WAIT", "many of these mean a program does not close its connections")],
        "examples": [("sockets", "Services and connections"), ("sockets --listening", "Only the services"), ("sockets --established", "Only the connections, with their quality"), ("sockets -p 443", "Everything about one port")]},
    "tcp": {
        "about": "Reads the kernel's own TCP and UDP counters, since the start and for the last few seconds, and explains the ones that matter: retransmissions, full queues, lost datagrams. It also lists the kernel's network settings.",
        "when": ["Everything is slow, but ping looks fine", "A busy server refuses or loses connections", "You want to know whether this server or the network is the bottleneck"],
        "read": [("SINCE BOOT", "the total; old trouble stays visible here"), ("LAST … S", "what is happening now"), ("RetransSegs", "packets sent again because of loss"),
                 ("ListenOverflows", "connections lost because a program accepted them too slowly")],
        "examples": [("tcp", "Measure for 3 seconds"), ("tcp -t 60", "Measure for a minute while the problem is happening")]},
    "firewall": {
        "about": "Reads this server's firewall (nftables, iptables, ufw, firewalld) and lists the rules that have really blocked something, with their hit counters. It only reads, and changes nothing. It cannot see firewalls elsewhere on the path.",
        "when": ["A port is filtered and you want to know whether this server blocks it", "You want to see which rule is responsible"],
        "read": [("PACKETS", "how often the rule blocked something; try the connection again and see which one goes up"), ("never matched", "the rule exists but was not the reason"),
                 ("connection tracking", "when this table is full, new connections fail")],
        "examples": [("firewall", "What has been blocked?"), ("firewall --all", "Also list blocking rules that never matched"), ("firewall --rules", "The complete rule set")]},
    "listen": {
        "about": "Opens a port on this server and reports every connection that arrives. Connect to it from the other side: if it shows up here, the network and the firewalls let it through, whatever the real service does.",
        "when": ["You want to prove whether a firewall lets a port through before the service is installed", "You and the firewall team disagree about where traffic stops"],
        "read": [("a line with an address", "the connection arrived, from that address"), ("nothing arrived", "something on the way drops it")],
        "examples": [("listen 8443", "Wait for connections; then run \"port\" or a browser on the other side"), ("listen 8443 -c 1", "Stop after the first one"), ("listen 5060 --udp -t 60", "A UDP port, for one minute")]},
    "perf": {
        "about": "Measures the real speed between two machines that both run netmedic, in both directions, and how much the delay grows while the line is busy. Start it as the server on one machine, then run it on the other. "
                 "It does not talk to iperf.",
        "when": ["Copying files is slower than it should be", "Calls stutter whenever somebody uploads", "You want to accept a new line, Wi-Fi link or VPN"],
        "read": [("upload / download", "seen from the machine where you run it"), ("under load", "if this delay is much higher than when idle, a router queues too much (bufferbloat)"),
                 ("retransmits", "a few are normal; many point to loss")],
        "examples": [("perf --server", "Step 1, on the first machine"), ("perf 10.0.0.5", "Step 2, on the second one, with the address of the first"),
                     ("perf 10.0.0.5 -t 30", "30 seconds in each direction, for a steadier figure"), ("perf 10.0.0.5 --udp 20M", "UDP at 20 Mbit/s: shows loss and jitter, as calls and video would feel them")]},
    "dns": {
        "about": "Looks up a name, or an address in reverse, and shows the answer, its lifetime and which server gave it. It can also compare your DNS servers with public ones, or follow the lookup from the root servers down to find the broken link.",
        "when": ["A name does not resolve, or resolves to the wrong address", "Some people see the old address after a change", "You want to check mail (MX), TXT or other records"],
        "read": [("NOERROR", "the server answered"), ("NXDOMAIN", "the name does not exist, according to this server"), ("SERVFAIL", "this DNS server has a problem finding it"),
                 ("TTL", "for how many seconds others may keep the old answer")],
        "examples": [("dns example.com", "The address of a name"), ("dns example.com MX", "The mail servers of a domain"), ("dns 8.8.8.8", "Reverse: the name of an address"), ("dns example.com -s 1.1.1.1", "Ask one particular DNS server"),
                     ("dns example.com --compare", "Do your DNS servers and public ones agree?"), ("dns example.com --trace", "Follow the delegation from the root, to find a broken one")]},
    "http": {
        "about": "Fetches a web page and shows how long each part took: name lookup, connection, TLS, waiting for the server, download. That tells you whether the network or the web server is slow. It follows redirects.",
        "when": ["A website is slow and you want to know why", "A website shows an error, or redirects in circles", "You want to test one server behind a load balancer"],
        "read": [("DNS, TCP connect, TLS handshake", "slow here: DNS or the network"), ("wait for first byte", "slow here: the web server or its application"), ("status", "200 is fine, 3xx is a redirect, 4xx means the request was refused, 5xx is a fault in the server")],
        "examples": [("http https://example.com/", "Time a page"), ("http https://example.com/ --headers", "Also show what the server sends in its headers"),
                     ("http https://example.com/ --ip 10.0.0.5", "The same site, but from this server: tests one machine behind a load balancer"), ("http https://{gateway}/ --insecure", "The page of a device that has its own certificate")]},
    "tls": {
        "about": "Checks the certificate of a server: which names it covers, when it expires, who issued it and whether it is trusted. It also tells which TLS versions the server accepts.",
        "when": ["Browsers warn about a certificate", "You want to know when a certificate expires", "Old clients can no longer connect"],
        "read": [("days left", "renew in time; netmedic warns when it gets close"), ("not trusted", "self-signed, an unknown issuer, or a missing intermediate certificate"), ("mismatch", "the certificate is for another name"),
                 ("obsolete", "TLS 1.0 and 1.1 should be switched off")],
        "examples": [("tls example.com", "The certificate of a website"), ("tls mail.example.com:993", "Of a mail server (IMAPS)"), ("tls mail.example.com:25 --starttls smtp", "Of a server that starts TLS later"),
                     ("tls 10.0.0.5 --sni www.example.com", "What would this machine show for that name?")]},
    "ntp": {
        "about": "Compares this server's clock with time servers. A wrong clock breaks logins, certificates and one-time codes, and makes logs hard to compare. It only measures and does not set the clock.",
        "when": ["Logins or two-factor codes fail for no clear reason", "Certificates are \"not yet valid\"", "You want to test your own time server"],
        "read": [("behind / ahead", "under a second is fine; Kerberos and Active Directory fail beyond 5 minutes"), ("stratum", "the distance from a reference clock; 1 to 4 is normal")],
        "examples": [("ntp", "Compare with public time servers"), ("ntp {gateway}", "Does the router serve the right time?"), ("ntp dc1.example.com dc2.example.com", "Compare your own time servers")]},
    "snmp": {
        "about": "Asks a switch, router or other device for its name, uptime and the state, speed and error counters of all its ports. It only reads. It needs what is set on the device: a user name with passwords (SNMP version 3), or the read community (versions 1 and 2c, which send it unprotected).",
        "when": ["You want to see a switch's port errors without logging in to it", "You found the switch port with lldp and want its counters", "You want to test SNMP before adding a device to monitoring"],
        "read": [("IN ERR", "damaged packets received: a bad cable, port or transceiver"), ("OUT DISC", "packets dropped because the port is overloaded"), ("no answer", "wrong community, SNMP is off, or an access list on the device blocks this server"), ("refuses the password", "version 3 says what is wrong: the user, the password for signing in, or the encryption")],
        "examples": [("snmp 192.168.1.2", "The device and all its ports, with the community \"public\""), ("snmp 192.168.1.2 -c monitoring", "With another community"), ("snmp 192.168.1.2 -u netmedic --auth sha256 --priv aes", "Version 3, signed and encrypted; the passwords come from $NETMEDIC_SNMP_AUTH and $NETMEDIC_SNMP_PRIV"),
                     ("snmp 192.168.1.2 1.3.6.1.2.1.1", "List everything below one OID, here the system group")]},
    "whois": {
        "about": "Looks up who a domain, IP address or network number (AS) is registered to, and whom to contact about it. It asks the public registries, so it needs internet access.",
        "when": ["An unknown address shows up in your logs", "You want to know when a domain expires", "You need the abuse contact of a network"],
        "read": [("OrgName, netname", "who holds the address"), ("Registry Expiry Date", "when the domain must be renewed"), ("abuse", "where to report an attack")],
        "examples": [("whois example.com", "Who runs this domain, and until when?"), ("whois 8.8.8.8", "Who owns this address?"), ("whois AS15169", "Who owns this network number?"), ("whois example.com --full", "The complete record")]},
    "capture": {
        "about": "Records the packets that pass this server, shows each one in plain words, and lists the problems it finds at the end. It can save them as a file for Wireshark. "
                 "Filters keep out what you do not need. Captures can contain private data, so handle the files with care.",
        "when": ["You need to see what really happens between two machines", "A program fails and nobody knows whether its packets even leave", "Somebody asks for a packet capture"],
        "read": [("[S]", "a connection request"), ("[SA]", "it was accepted"), ("[R]", "it was refused or cut off"), ("[S] again and again", "no answer: a firewall, or the host is down"), ("Problems found", "what netmedic noticed, worst first")],
        "examples": [("capture -t 30", "Everything for 30 seconds"), ("capture -t 60 host 192.168.1.50", "Only traffic with one machine"), ("capture -t 60 dns", "Only name lookups"),
                     ("capture -t 60 -w fault.pcap host 192.168.1.50 and port 443", "One service, saved for Wireshark"), ("capture -t 60 not port 8787 and not port 22", "Everything except this page and SSH")]},
    "pcap": {
        "about": "Reads a capture file, from netmedic, tcpdump or Wireshark, and lists the faults in it: loss, refused or unanswered connections, resets, DNS errors, duplicate addresses. It saves you from scrolling through thousands of packets.",
        "when": ["Somebody sent you a capture", "You want a first opinion before you open Wireshark"],
        "read": [("no answer", "connection requests that nobody answered: a firewall, or the host is down"), ("retransmissions", "loss on the path; the worst connection is named"), ("zero window", "the receiving program is too slow, so it is not the network")],
        "examples": [("pcap fault.pcap", "Find the faults in a file"), ("pcap fault.pcap host 192.168.1.50", "Look only at one machine"), ("pcap fault.pcap --print dns", "Also list every DNS packet")]},
    "monitor": {
        "about": "Tests several targets every few seconds for as long as you like and writes down each outage with its start and length. If you list the targets from near to far, it tells you which part of the path failed. In the browser it keeps running when you close the page, for up to 24 hours.",
        "when": ["The network fails now and then, never while you are looking", "You need times and durations for your provider", "You want to watch a server during maintenance"],
        "read": [("is DOWN / is back", "the start and end of an outage"), ("UP", "the share of successful tests"), ("never failed, so the fault lies beyond it", "the nearest target was fine, so the trouble is further away")],
        "examples": [("monitor", "The gateway, the internet and DNS, until you stop it"), ("monitor {gateway} 1.1.1.1 example.com:443 --log outages.csv", "From near to far, with every result saved for a spreadsheet"),
                     ("monitor https://example.com/ -t 30", "A website, every 30 seconds"), ("monitor dns:example.com dns:example.com@1.1.1.1", "Your DNS server compared with a public one"), ("monitor 10.0.0.5:443 --time 3600", "One service for an hour")]},
    "snapshot": {
        "about": "Saves the server's present network configuration: interfaces, addresses, routes, DNS, listening services, kernel settings and a fingerprint of the firewall. Take one while everything works; \"diff\" later shows what changed.",
        "when": ["The network works, and you want something to compare with after a fault", "Before an update, a change or maintenance"],
        "read": [("saved", "it can now be chosen in \"diff\"")],
        "examples": [("snapshot", "Save as \"baseline\", which diff uses by itself"), ("snapshot before-update", "Save under a name of your own")]},
    "diff": {
        "about": "Compares a saved snapshot with the network as it is now, or with a second snapshot, and lists every difference. \"It worked yesterday\" becomes a list of what is different today.",
        "when": ["Something stopped working and nobody changed anything", "You want to see what an update really changed"],
        "read": [("removed", "was there before and is gone: look at this first"), ("changed", "the old value and the new one"), ("added", "new since the snapshot")],
        "examples": [("diff", "What changed since \"baseline\"?"), ("diff before-update", "What changed since that snapshot?"), ("diff before-update after-update", "The difference between two snapshots"), ("diff --explain", "The changes, and what they mean in plain words")]},
    "history": {
        "about": "Shows what the monitoring of the browser interface has recorded: how much of the time each part was available, how fast it was, and every outage. Monitoring is turned on in the browser, under Settings.",
        "when": ["You want the uptime for a script or a ticket", "The browser interface is not at hand"],
        "read": [("AVAILABLE", "the share of the watched time without an outage; planned maintenance does not count"), ("OUTAGES", "several failed tests in a row; a single failed test is not an outage")],
        "examples": [("history", "The last 24 hours"), ("history --period 30d", "The last 30 days"), ("history --report month --back 1", "The report of last month"), ("history --data /data --json", "From another data folder, for a program")]},
    "report": {
        "about": "Runs doctor and seven other tools and puts everything into one text file that you can attach to a ticket. With \"Hide private details\", public addresses, MAC addresses and the host name are replaced by placeholders.",
        "when": ["You open a ticket with a provider or vendor", "A colleague should look at the problem later"],
        "read": [("saved", "the file is ready; read it once before you send it to anybody")],
        "examples": [("report", "Everything about this server"), ("report example.com:443 --redact", "Also test one target, and hide private details"), ("report --offline", "Without contacting the internet")]},
    "cheat": {
        "about": "A collection of the standard Linux commands for network work, by topic, to copy and use in a terminal. It only shows them and runs nothing.",
        "when": ["You know what you want to do, but not the exact command", "You work on a machine without netmedic"],
        "read": [],
        "examples": [("cheat", "Every topic"), ("cheat capture", "tcpdump recipes"), ("cheat firewall", "nftables, iptables, ufw and firewalld")]},
    "tools": {
        "about": "Lists which of the usual network programs (tcpdump, nmap, iperf3 and so on) are installed here, and how to install the others. netmedic itself needs none of them.",
        "when": ["You need a specialist's tool next"], "read": [], "examples": [("tools", "What is installed?")]},
    "web": {
        "about": "Starts the browser interface on this server. Everybody who signs in can scan and capture traffic from here, so keep it on a trusted network.",
        "when": ["You prefer a browser to a terminal", "Colleagues without shell access should be able to test"], "read": [],
        "examples": [("web", "Only for a browser on this machine: http://127.0.0.1:8787"), ("web --bind 0.0.0.0", "For other computers too"), ("web --bind 0.0.0.0 --cert server.pem --key server.key", "With HTTPS")]},
    "completion": {
        "about": "Prints the bash completion script, so that the Tab key completes commands and options.", "when": [], "read": [],
        "examples": [("completion", "Load it with:  source <(netmedic completion)")]},
}

# Explanations of options that say the same thing everywhere; "command.option" is for one command.
OPTIONS = {
    "iface": "network interface to use; needed only when this server has several networks",
    "timeout": "seconds to wait for an answer", "interval": "seconds between two rounds", "target": "name or IP address",
    "udp": "UDP instead of TCP", "port": "port number", "max_hops": "give up after this many routers", "queries": "how often each hop is asked",
    "ttl": "how many routers a packet may pass", "arp.ip": "IP address on this server's own network", "arp.count": "how often to ask",
    "watch.interval": "seconds between two samples", "watch.iface": "leave empty for all of them", "neigh.iface": "show only this interface", "ping.targets": "one or more names or IP addresses, separated by spaces",
    "ping.interval": "seconds between two packets", "doctor.ntp": "time server to compare the clock with", "check.port": "not needed if it is part of the target",
    "route.target": "leave empty to see the whole table", "subnet.split": "divide into networks of this size, for example 26", "subnet.contains": "tell whether this address is inside",
    "port.parallel": "how many ports to try at the same time", "sockets.port": "show only this port", "sockets.limit": "show at most this many connections",
    "listen.port": "port to open on this server", "perf.target": "address of the machine that runs the server side", "perf.port": "port of the test; the same on both sides",
    "dns.tcp": "ask over TCP instead of UDP", "http.url": "web address; https:// may be left out", "http.method": "GET, HEAD, POST and so on", "http.no_follow": "stop at the first answer",
    "tls.starttls": "for mail and FTP servers that begin without encryption", "ntp.servers": "leave empty for public time servers", "snmp.v1": "for very old devices", "snmp.target": "name or IP address of the device",
    "whois.query": "for example example.com, 8.8.8.8 or AS15169", "whois.full": "do not shorten the answer", "capture.count": "stop after this many packets", "pcap.file": "capture file in pcap or pcapng format",
    "pcap.top": "how many conversations to list", "snapshot.name": "letters, digits, dot, dash and underscore", "diff.old": "the earlier snapshot", "report.output": "file to write",
}


# --- the help page -------------------------------------------------------------------------------------

# word: (short explanation, longer explanation, what it means when something is wrong)
GLOSSARY = {
    "Virtual machine": ("A computer that exists only as a program: several of them share one real computer.",
                        "The real computer is called a node or host. A container (LXC) is similar, but lighter: it shares the core of the operating system with its node.",
                        "If the node fails, all of its virtual machines stop with it, unless something starts them elsewhere."),
    "Cluster": ("Several servers that work together and are managed as one.",
                "Virtual machines can move from one node of a cluster to another while they run.",
                "If too many nodes fail or cannot see each other, the rest stops making changes, to be safe."),
    "Quorum": ("The majority: more than half of the nodes of a cluster see each other.",
               "Only with a majority may a cluster start or move something. That way, two halves never do the same thing at once.",
               "Without quorum, what runs goes on running, but nothing can be started, changed or recovered."),
    "High Availability": ("A cluster starts a virtual machine on another node when its own node has failed.",
                          "It takes some minutes, and the machine starts as after a power cut. It is no replacement for a backup.",
                          "If there is not enough room on the other nodes, or its disks are only on the failed node, it stays off."),
    "Ceph": ("Storage that is spread over the disks of several servers, with several copies of everything.",
             "A single disk is called an OSD. If one fails, Ceph makes the missing copies again on the others, by itself.",
             "If too many disks fail or they are full, writing stops for everything on it."),
    "Datastore": ("The place on a backup server where backups are stored.",
                  "The same data is stored only once, even if it is in many backups. This is called deduplication.",
                  "If it is full, new backups fail."),
    "Verification of a backup": ("The backup server reads a backup again and checks that nothing in it is damaged.",
                                 "It does not say whether a computer starts from it. Only a restore that was tried shows that.",
                                 "A damaged backup cannot be restored completely. A new one is needed."),
    "IP Address": ("The number by which a device is found on a network, like a phone number.",
                   "An older one looks like 192.168.1.20, a newer one like 2001:db8::20. Inside a company or home, addresses usually begin with 192.168., 10. or 172.16. to 172.31.; they are not visible from the internet.",
                   "Without an address, a device cannot talk to anybody. If two devices have the same one, both work only sometimes."),
    "DNS": ("The phone book of the network: it turns a name such as example.com into an address.",
            "DNS stands for Domain Name System. Before a website opens, the computer asks a DNS server for its address. Traffic does not pass through that server; it is only asked first.",
            "Websites do not open although the connection works. Programs that use a number address still work."),
    "DHCP": ("The service that hands out network addresses automatically.",
             "DHCP stands for Dynamic Host Configuration Protocol. A device asks for an address when it joins the network, and also learns its router and DNS server this way. Usually the router provides it.",
             "New devices get no address, or one that begins with 169.254. Nothing works on them until DHCP answers."),
    "Gateway": ("The device that passes traffic on to other networks, usually the router.",
                "Everything that is not on the local network is sent to the gateway. It is often the first address of the network, such as 192.168.1.1.",
                "Local devices such as printers may still work, but the internet and other offices cannot be reached."),
    "Subnet": ("A group of addresses that can talk to each other directly.",
               "It is written like 192.168.1.0/24, which covers 192.168.1.1 to 192.168.1.254. Devices in different subnets need a router between them.",
               "With a wrong subnet setting, some devices can be reached and others cannot."),
    "Router": ("Connects networks with each other, for example your office with the internet.",
               "It decides where each piece of data goes next. In a home or small office, one box is often router, switch, Wi-Fi access point and firewall at the same time.",
               "If it does not answer, nothing beyond your own network can be reached. Restarting it often helps."),
    "Switch": ("A box with many sockets that connects devices by cable within one network.",
               "It passes data only to the device that it is meant for. Small lights show which cables have a connection.",
               "If a switch loses power, every device connected to it is offline. A faulty socket affects only one cable."),
    "Firewall": ("A guard that decides which connections are allowed.",
                 "It can be part of the router, a separate device, or a program on a computer. It either refuses a connection or ignores it silently.",
                 "A device answers in general, but one program does not work. That is a typical sign of a firewall."),
    "Port": ("A number that says which program on a device is meant.",
             "The address leads to the device, the port to the program: 443 for secure websites, 445 for shared folders, 9100 for printers.",
             "An open port accepts connections. Closed means that the program is not running. No answer usually means that a firewall blocks it."),
    "Latency": ("The delay: how long data takes to go there and back. Also called ping.",
                "It is measured in thousandths of a second (ms). Below 80 ms feels immediate, above 200 ms feels slow. It has nothing to do with how much data fits through the line.",
                "Pages start slowly and people talk over each other in calls."),
    "Jitter": ("How much the delay changes from one moment to the next.",
               "Calls and video need data at a steady pace. A constant delay is better than one that jumps.",
               "Voices sound chopped or robotic. Weak Wi-Fi and full lines are the usual reasons."),
    "Packet Loss": ("The share of data that never arrives and has to be sent again.",
                    "Data travels in small pieces called packets. On a healthy network almost none are lost; even 1 or 2 percent can be noticed.",
                    "Pages stall, calls break up, downloads are slow. Typical causes: weak Wi-Fi, a damaged cable or an overloaded line."),
    "Bandwidth": ("How much data a line could carry at most, like the width of a road.",
                  "It is given in megabits per second (Mbit/s). The provider's contract names the bandwidth of the internet line.",
                  "Several people share it. One large download can make everything else slow."),
    "Throughput": ("How much data really gets through at the moment.",
                   "It is always somewhat less than the bandwidth, and much less when data is lost or the delay is long.",
                   "If it is far below the bandwidth, look for loss, a slow cable connection or a busy line."),
    "MTU": ("The size of the largest piece of data that fits through a connection.",
            "MTU stands for Maximum Transmission Unit. It is usually 1500 bytes, and less inside a VPN. Larger pieces have to be divided.",
            "If it is set wrong, small things work, but large pages, uploads or file transfers stop halfway."),
    "TCP": ("The way of sending data that makes sure everything arrives.",
            "TCP stands for Transmission Control Protocol. It opens a connection first, confirms what arrived and repeats what was lost. Websites, e-mail and file transfers use it.",
            "NetMedic can tell reliably whether a TCP service answers."),
    "UDP": ("The way of sending data that is fast, but does not check whether it arrives.",
            "UDP stands for User Datagram Protocol. Calls, video, DNS and many VPNs use it, because speed matters more than a repeated piece that comes too late.",
            "Many UDP services never answer a stranger, so a test often cannot say whether they are running."),
    "TLS": ("The encryption behind the lock symbol and https://.",
            "TLS stands for Transport Layer Security. A certificate proves that the website is the real one, and nobody on the way can read what is sent.",
            "An expired or untrusted certificate leads to a warning. Do not enter a password until it is clear why."),
    "VPN": ("A protected tunnel through the internet into another network, for example into the office.",
            "VPN stands for Virtual Private Network. With it, a computer at home can use printers, folders and programs of the company.",
            "First check whether the VPN server can be reached. If it can, the cause is usually the sign-in or the VPN program on your own computer."),
    "VLAN": ("Several separate networks on the same cables and switches.",
             "VLAN stands for Virtual Local Area Network. Companies use it to keep guests, phones and servers apart.",
             "A device in the wrong VLAN is connected, but cannot reach what it needs. IT can move it on the switch."),
    "MAC Address": ("The serial number of a network connection, given by its maker.",
                    "It looks like 00:1a:2b:3c:4d:5e and is only used inside the local network. The IP address may change, the MAC address normally stays.",
                    "IT uses it to find a device or to allow it on the network."),
    "Availability": ("The share of the time in which something worked, also called uptime.",
                     "99.9% of a month means that it was missing for about 43 minutes. NetMedic only counts the time in which it was watching, and leaves out planned maintenance.",
                     "Look at the timeline on the Monitoring page: one long interruption and many short ones have different reasons."),
    "Known good baseline": ("A picture of the network that was saved while everything worked.",
                            "It holds the addresses, routes, DNS servers and test results of the NetMedic server. \"What Changed?\" compares the network with it.",
                            "Without a baseline nobody can say what is different. Save one while the network works, and again after each planned change."),
    "Maintenance window": ("A time in which work on the network is planned.",
                           "NetMedic goes on testing, but sends no messages, and interruptions in this time do not count against the availability.",
                           "If you get messages during planned work, no window was set up, or it began too late."),
    "Webhook": ("An address on the internet or in your network that receives messages from programs.",
                "Chat programs such as Slack, Microsoft Teams and Discord offer them. NetMedic can send its alerts there.",
                "Send a test message from the alert settings. The answer shows whether the address is right and can be reached from the server."),
    "Certificate": ("The proof that a website is the one that its address names.",
                    "It is valid for a limited time, often 90 days, and has to be renewed before that. The TLS encryption of the website uses it.",
                    "When it has expired, browsers show a warning to everybody, although the website itself works. Renew it, or check why the automatic renewal did not."),
    "Incident": ("An outage, together with everything that failed because of it.",
                 "If the router fails, the internet and the websites fail too. That is one incident with several affected parts, not several incidents.",
                 "Technicians can acknowledge it, so that others know that somebody is working on it, and write down what the solution was."),
    "Quiet hours": ("Times in which NetMedic keeps its messages back.",
                    "The messages arrive when the quiet hours are over. The list of notifications shows everything at once, also during that time.",
                    "If a message came late, look whether the quiet hours were on. An administrator can let messages about outages through."),
    "SNMP": ("The language in which switches, printers and other devices tell how they are.",
             "SNMP stands for Simple Network Management Protocol. NetMedic asks, and the device answers with its ports, its traffic, its temperature and more. Version 3 signs and encrypts this, the older versions do not. NetMedic only reads.",
             "No answer usually means that the device does not allow the address of the NetMedic server, or that a password is wrong."),
    "Trap": ("A message that a device sends by itself when something happens.",
             "A switch can report a lost cable that way, and a UPS a power failure, without being asked. It is part of SNMP.",
             "A trap can get lost on the way, because nobody confirms it. That is why NetMedic also asks the devices itself."),
    "Uplink": ("The connection of a switch to the next switch or to the router.",
               "Everything that is connected to a switch uses it to reach the rest of the network.",
               "If it fails, all devices at that switch are cut off, although their own cables are fine."),
    "PoE": ("Power for a device through its network cable.",
            "PoE stands for Power over Ethernet. Phones, cameras and Wi-Fi access points often get their power this way from the switch, which can only give out a certain amount in total.",
            "If too many devices want power, the last ones stay off. If a phone or camera is dark, look at the power of its port."),
    "UPS": ("A box with a battery that keeps devices running for a while when the power fails.",
            "UPS stands for uninterruptible power supply. It gives time to shut down servers properly. Its battery has to be replaced every few years.",
            "When it runs on its battery, the time left counts. An old battery may last much shorter than shown."),
    "Trend": ("A change that goes on in the same direction for days.",
              "NetMedic compares the first days with the last ones. A single bad day is no trend.",
              "A trend was observed. What may come next is an estimate and is always marked as one."),
}
TOPICS = [
    ("What NetMedic tests", "NetMedic runs on a server, and every test starts from that server. It shows whether the network, the internet or a service works from there. Your own computer may be connected in another way, for example over Wi-Fi, "
                            "so a problem that only you have may not show up here."),
    ("How to use it", "Choose the card that fits your problem, fill in what is asked and start the test. At the end you see what is wrong, what it means and what you can do. If IT has to help, use \"Copy for IT\" and send them the text."),
    ("What the results mean", "Healthy: everything that was tested works. Attention Needed: it works, but something is not as it should be. Problem Detected: something does not work. Incomplete: not every part could be tested, so nothing is known about the rest. "
                              "Stopped: somebody ended the test early. Unable to Run: the test could not start, for example because of a typing mistake. Not Tested: there is no recent result."),
    ("How sure a result is", "Confirmed: it was measured directly. Likely: the usual reason for what was seen. Possible: one of several reasons. Unknown: the test cannot tell; more information is needed."),
    ("The health score", "The score starts at 100. Points are taken off for each part that is not right: network connection 15, interface errors 5, router 20, internet 20, name lookup 10, delay 10, packet loss 10, websites and services 10. A warning costs 40 percent of a part, a failure all of it; "
                         "delay, loss and name lookup cost more the worse they are. Parts that were not tested are left out and named. With any failure the score is at most 49, and at most 20 when the cable, the router or the internet is down. If too little was tested, there is no score."),
    ("Monitoring", "Monitoring is optional, and an administrator turns it on. NetMedic then tests the router, the internet, name lookup and the saved services by itself, for example every minute. The Monitoring page shows for the last hour up to the last 90 days when something was down, "
                   "for how long, and how fast it was. Something counts as down after several failed tests in a row, so that one lost answer is no alarm. A gap in a line means that nobody was watching."),
    ("Incidents", "An incident begins when an outage is confirmed, and ends by itself when the part works again. Everything that failed for the same reason is in one incident. Technicians can acknowledge it, add notes and write down the solution. \"Recurring\" means that the same part had three or more incidents in 30 days. "
                  "Every incident can be printed or saved as a report."),
    ("Notifications", "The bell at the top shows what happened, whether or not a message was sent. Reading is personal: what you have read stays unread for others. Acknowledging counts for everybody. The same thing again within an hour does not make a second entry; the first one is counted."),
    ("The calendar", "Each day has a color and a sign. Green: no interruption. Yellow: something was slow, or a new early warning appeared. Red: a confirmed outage. Gray: less than half of the day was watched, so NetMedic does not judge it. Planned maintenance does not make a day red. Choose a day to see what happened."),
    ("Early warnings", "Some faults announce themselves: a certificate that expires soon, a connection that gets slower from day to day, a damaged cable, an outage that comes back again and again. Each warning says what it is based on. \"Read\" was taken directly from the system or the certificate, \"observed\" was seen over several days, "
                       "and an estimate says what may happen if it goes on like this. An estimate can be wrong."),
    ("Several locations", "Other installations of NetMedic can report to this one, once a minute. The page Locations then shows them side by side, and says whether an outage affects one location or several. If no report arrives, that is said clearly: the location may be down, or only its connection. The last known values are then marked as old."),
    ("Devices", "Technicians keep a list of the devices in the network: what they are, where they stand, who looks after them, and what was repaired. Important devices are watched all the time, for others NetMedic notes when they were last there. A phone or laptop may sleep and look offline although nothing is wrong."),
    ("Connections to other systems", "An administrator can connect NetMedic with Zabbix, NetBox and Zoho Desk. The page of a device then also shows its entry in the inventory, its problems in Zabbix and its tickets. NetMedic only reads there until an administrator allows more. It never closes a problem in Zabbix, "
                                     "never deletes anything in NetBox, and never closes a ticket."),
    ("Ports of a switch", "NetMedic can ask switches about their ports with SNMP. Green: connected. Gray: nothing is connected, or the port is turned off. Amber: it works, but something is not right, for example errors or too much traffic. Red: a confirmed fault. A blue mark is an uplink, which leads to another switch or router. "
                          "Each square also has a sign, and there is a table with the same content. What a device does not report is named; nothing is guessed."),
    ("Virtualization", "An administrator can connect NetMedic with Proxmox VE clusters and Proxmox Backup Servers, under Settings, Connections. A guide there shows how to make a token that can only read. The menu then has the entry Virtualization: clusters, nodes, virtual machines, containers, storage, Ceph and backups. "
                       "NetMedic only reads. It never starts, stops, moves or deletes anything. If a node fails, you get one incident that lists every guest: still down, started elsewhere, or running again. Whoever stops a guest in Proxmox on purpose causes no incident."),
    ("Cisco Meraki", "An administrator can connect NetMedic with Cisco Meraki, under Settings, Connections. A guide there shows how to make an API key that can only read. The menu then has the entry Cisco Meraki: switches with a picture of their ports, access points, firewalls, internet uplinks, VPN connections and everything that is connected. "
                     "Green: connected. Gray: nothing is connected, or the port is turned off. Amber: a warning. Red: an error. A lightning bolt means that the port gives power. Choose a port to see what is there. NetMedic only reads; it never changes a setting and never restarts anything."),
    ("Wireless connections that fail", "The page Failed wireless connections says who could not connect, at which access point, and at which step. Often one device causes nearly all of it, because it tries again and again with an old password. Then the access point is fine: remove the wireless network on that device and enter the password again. If many devices fail for the same reason, look for something that they share, such as the server that hands out addresses. "
                                       "A failed attempt does not mean that somebody is attacking."),
    ("Trace Connection", "The button on the page of a device shows the known way from this device to the internet, for example computer, phone, switch, firewall, internet. For each step it says the port, the speed and the VLAN, where that is known from, and how certain it is. Confirmed means that a device or a system has reported it. Probable means that it follows from something else and may be wrong. "
                         "If nobody has said how it goes on, the way ends there. NetMedic never invents a connection."),
    ("Are the backups good?", "The page Backup protection compares every virtual machine and container with its backups. Protected means that the last backup worked and is recent enough for its policy. Policies say how old a backup may be; an administrator can change them. A verified backup is intact, but only a restore that was tried shows that it works."),
    ("Tickets", "Technicians can send what NetMedic has found to Zoho Desk as a ticket. The text is written for them, and they can change it before it is sent. If there is a ticket about the same problem already, NetMedic shows that one instead of making another. Passwords are always taken out."),
    ("What Changed?", "NetMedic compares the network with a known good baseline, and explains every difference in plain words, the most important one first. It shows what is different, not who changed it. If nothing is different although something does not work, the reason is probably outside this server."),
    ("Messages when something fails", "An administrator can have NetMedic send a message by email or to a chat when something stops working and when it works again. One cause makes one message: if the router fails, you are not told about everything behind it. Nothing is sent during planned maintenance, and quiet hours keep messages back until they are over."),
    ("Signing in", "You may have an account of NetMedic, use the account of your computer at work, or sign in with a button at your company's provider; an administrator decides which. Under Settings, You, you see where you are signed in. With an account of NetMedic you can change your password there and turn on a "
                   "second step: after the password, NetMedic then asks for a number from an app on your phone, so that a stolen password is not enough. Keep the recovery codes that you get, for the day when the phone is lost."),
    ("Private information", "Passwords and tokens in web addresses are never stored or shown. Reports for sharing hide public addresses, device numbers and the name of the server. You can read a report before you send it."),
]


def describe_help(tools):
    """Everything on the help page. The explanations of the single tools are only for those who may use them."""
    out = {"glossary": [{"word": w, "short": s, "long": l, "wrong": x} for w, (s, l, x) in sorted(GLOSSARY.items(), key=lambda i: i[0].lower())], "topics": [{"title": t, "text": x} for t, x in TOPICS]}
    if tools:
        out["tools"] = [{"name": n, "about": g["about"], "when": g["when"]} for n, g in GUIDE.items() if n not in ("web", "completion", "tools", "solve", "history")]
    return out


def explain_options(command, parser):
    """Give every option that has no help text one of the shared explanations."""
    for a in parser._actions:
        if a.help is None:
            a.help = OPTIONS.get("%s.%s" % (command, a.dest)) or OPTIONS.get(a.dest)


def epilog(command):
    """Text below the options in `netmedic COMMAND -h`."""
    g = GUIDE[command]
    out = []
    if g["when"]:
        out += ["use it when:"] + ["  - " + w for w in g["when"]] + [""]
    if g["read"]:
        out += ["how to read the result:"] + ["  %s: %s" % r for r in g["read"]] + [""]
    out += ["examples:"]
    for run, text in g["examples"]:
        out += ["  netmedic " + run.format(**TYPICAL), "      " + text]
    return "\n".join(out)


def parse(parser, argv, commands=None):
    """parse_args, but words may also follow an option: `pcap FILE --print dns`, `ping HOST -c 5 HOST2`.

    argparse gives a command's optional words away as empty at the first option, before Python 3.13 even when
    none were written yet, and then rejects the ones that follow."""
    args, extra = parser.parse_known_args(argv)
    words = [a for a in (commands[args.command]["parser"] if commands and getattr(args, "command", None) else parser)._actions if not a.option_strings]
    if any(w.startswith("-") for w in extra):
        words = []
    for w in list(extra):
        for a in words:
            value = getattr(args, a.dest, None)
            if a.nargs in ("*", "+"):
                setattr(args, a.dest, (value or []) + [w])
            elif a.nargs == "?" and value == a.default:
                try:
                    setattr(args, a.dest, a.type(w) if a.type else w)
                except ValueError:
                    parser.error("argument %s: invalid value: %r" % (a.dest, w))
            else:
                continue
            extra.remove(w)
            break
    if extra:
        parser.error("unrecognized arguments: %s" % " ".join(extra))
    return args


def form_values(parser, run, fields):
    """The browser form that belongs to an example: {option: value}, without what is left at its default."""
    args = parse(parser, shlex.split(run)[1:])
    kinds, values = {f["dest"]: f["kind"] for f in fields}, {}
    for a in parser._actions:
        value = getattr(args, a.dest, None)
        if a.dest not in kinds or kinds[a.dest] in ("file", "snapshot") or value in (None, False, [], a.default):
            continue
        values[a.dest] = True if kinds[a.dest] == "flag" else " ".join(value) if isinstance(value, list) else str(value)
    return values


class Formatter(argparse.RawDescriptionHelpFormatter):
    """Wrap each line on its own, keeping its indent."""

    def _fill_text(self, text, width, indent):
        import textwrap
        out = []
        for line in text.split("\n"):
            pad = " " * (len(line) - len(line.lstrip()))
            out.append(textwrap.fill(line.strip(), width, initial_indent=pad, subsequent_indent=pad + ("  " if pad and not line.strip().startswith("netmedic") else ""), break_on_hyphens=False) if line.strip() else "")
        return "\n".join(out)
