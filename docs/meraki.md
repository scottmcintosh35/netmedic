# Cisco Meraki

New in 1.13.0, and much extended in 1.13.1. NetMedic reads your Cisco Meraki organizations and shows switches with every port, access points, security appliances, internet uplinks, VPN connections and clients in one place. It remembers where each device was connected, and shows the known way from a device to the internet.

**NetMedic only reads.** It sends only questions (`GET`) to Cisco Meraki. There is no function in it that changes a setting, turns a port off, restarts a device or switches power.

![A switch with its ports](meraki.jpg)

* [Make a key that can only read](#make-a-key-that-can-only-read)
* [Connect it](#connect-it)
* [What the key has to be allowed](#what-the-key-has-to-be-allowed)
* [The pages](#the-pages)
* [Meraki devices and your list of devices](#meraki-devices-and-your-list-of-devices)
* [Who is behind a port?](#who-is-behind-a-port)
* [Trace Connection](#trace-connection)
* [Search](#search)
* [Failed wireless connections](#failed-wireless-connections)
* [Signal of wireless clients](#signal-of-wireless-clients)
* [Findings: what is wrong and what to check](#findings-what-is-wrong-and-what-to-check)
* [Names and manufacturers](#names-and-manufacturers)
* [Copies of the configuration](#copies-of-the-configuration)
* [Incidents and warnings](#incidents-and-warnings)
* [Requests and limits of the API](#requests-and-limits-of-the-api)
* [Where it is stored](#where-it-is-stored)
* [Limits](#limits)
* [When something does not work](#when-something-does-not-work)

## Make a key that can only read

A key can do exactly what the administrator who made it can do. So make an administrator only for NetMedic who may only read.

1. Sign in at `dashboard.meraki.com` as an administrator of the organization.
2. Open **Organization → Configure → Administrators**, and add an administrator only for NetMedic, with an email address that somebody reads. **Organization access: Read-only.**
3. Sign out, open the invitation that was sent to that address, and sign in as the new administrator. Turn on the second step if your company asks for it.
4. Open **Organization → Configure → API & Webhooks**, choose the tab **API keys and access**, and choose **Generate API Key**. If the page says that the API is turned off for the organization, turn it on there.
5. Copy the key now. Meraki shows it **only once**.

Good to know:

* An administrator who signs in with single sign-on (SAML) cannot make a key.
* Each administrator can have two keys. To change the key, make the second one, enter it in NetMedic, test it, and then revoke the first one.
* The key reaches every organization of its administrator. For several organizations, add the same read-only administrator to each of them.
* Never send the key by email or chat. If it was seen by somebody, revoke it and make a new one.
* The names in the menu of Meraki change now and then. If one of them is missing, look for "API" in the search of the dashboard.

## Connect it

1. **Settings → Connections → Cisco Meraki**. Paste the key.
2. **Test Connection**. It says which organizations the key sees, whether it can only read, and for each kind of information whether it may be read.
3. Choose the organizations and networks. Without a choice, all are read.
4. Under **Locations**, say which location of NetMedic a Meraki network belongs to, if the names differ.
5. Turn on **Use Cisco Meraki**, and save.

The first reading takes from some seconds to a few minutes, depending on the number of networks. After that the status is read every 5 minutes and the clients every 10; both can be changed. **Synchronize Now** in the Integration Health Center reads at once.

The server of NetMedic needs a way to `https://api.meraki.com` (port 443). For Canada, China, India and the US government, change the address of the API in the settings.

## What the key has to be allowed

An administrator with **read-only access to the organization** may read everything that NetMedic asks for. With access to single networks only, Meraki refuses the questions about whole organizations, and most pages stay empty.

If something is refused, everything else goes on. **Cisco Meraki → Synchronization** shows for each kind of information whether the key may read it, when it was read last, and what helps if it does not work. A missing right to read licenses, for example, changes nothing else.

| Information | Address of the API (v1) |
|---|---|
| Organizations, networks, devices | `/organizations`, `/organizations/{id}/networks`, `/devices` |
| Status and addresses of devices | `/organizations/{id}/devices/availabilities`, `/devices/uplinks/addresses/byDevice` |
| Switch ports | `/organizations/{id}/switch/ports/bySwitch`, `/statuses/bySwitch`, `/usage/history/byDevice/byInterval`, `/topology/discovery/byDevice` |
| Stacks and links between devices | `/networks/{id}/switch/stacks`, `/networks/{id}/topology/linkLayer` |
| Internet uplinks | `/organizations/{id}/appliance/uplink/statuses`, `/devices/uplinksLossAndLatency`, `/appliance/uplinks/usage/byNetwork` |
| VPN, VLANs | `/organizations/{id}/appliance/vpn/statuses`, `/networks/{id}/appliance/vlans` |
| Access points | `/organizations/{id}/wireless/ssids/statuses/byDevice`, `/wireless/clients/overview/byDevice`, `/wireless/devices/channelUtilization/byDevice`, `/wireless/devices/ethernet/statuses`, `/networks/{id}/wireless/devices/connectionStats`, `/latencyStats` |
| Clients | `/networks/{id}/clients` |
| Failed wireless connections | `/networks/{id}/wireless/failedConnections`, `/wireless/clients/connectionStats` |
| Signal of wireless clients | `/networks/{id}/wireless/signalQualityHistory` |
| Errors of switch ports | `/devices/{serial}/switch/ports/statuses/packets` |
| Alerts, firmware, licenses | `/organizations/{id}/assurance/alerts`, `/firmware/upgrades`, `/licenses/overview` |
| Only when somebody opens the page | `/devices/{serial}`, `/networks/{id}/events`, `/wireless/clients/{id}/connectivityEvents` |

## The pages

**Cisco Meraki** in the menu appears when it is connected. It is for people who may see technical details and devices.

| Page | Shows |
|---|---|
| Overview | how everything is and why, what needs attention, devices, clients, ports, power, internet uplinks, VPN, failed wireless connections, updates and licenses. What is shown can be chosen |
| Synchronization | how the connection is, what was read when, what the key may read, and the log of the last synchronizations |
| Alerts | what Cisco Meraki and NetMedic have reported, what is acknowledged, suppressed, resolved or long over |
| Failed wireless connections | who could not connect, where, at which step and why |
| Organizations, Networks | each with its devices and clients |
| All devices, Security appliances, Switches, Access points | lists with filters for organization, network, location and state |
| Switch ports | every port of every switch, for example all with errors, all uplinks or one VLAN |
| Clients | everything that is connected: where, address, VLAN, manufacturer, and who uses it if your account may see that |
| VLANs, VPN, Internet uplinks, Firmware, Events | what Meraki says about them; NetMedic notes changes itself |
| Port history | where a device was connected before, and what happened at a port |
| Performance | curves of uplinks, access points and power, up to a year |

**A switch** is drawn with its ports. The color and a sign say how a port is: connected, disconnected, turned off, warning, error, not known; a lightning bolt means that it gives power, a blue corner is an uplink, and **T** a trunk. The same is in a table below it. Choose a port to see its settings, what is connected, traffic, power, neighbors and history. **Retrieve statistics** reads the counted packets, errors and drops of this port at that moment. Traffic into and out of the switch is shown separately, because a cable carries both at the same time.

**An access point** shows its clients, channels and how busy they are, and at which step devices fail to connect: joining, signing in, getting an address, or resolving names. **View affected clients** opens the failed connections of this access point only.

**A pair of appliances** shows which one is meant to work, which one is the spare, and which one carries the traffic. Meraki does not say the last one directly: NetMedic concludes it from the uplinks and the VPN, and says so.

All lists can be searched, sorted and saved as a CSV file, and columns can be chosen. There are also a dashboard *Cisco Meraki* with six widgets for your own dashboards and wallboards, and six reports: devices and firmware, switch ports, internet uplinks and VPN, wireless network, alerts, and failed wireless connections.

## Meraki devices and your list of devices

A Meraki device is joined with a device of your list if the **serial number** or the **hardware address** is the same. This also works through GLPI and NetBox: if GLPI knows the serial number of your device, that is enough. The device keeps its number, notes, incidents, tickets and history.

A similar name or the same IP address alone joins nothing. Such devices wait at **Cisco Meraki → Devices to check**, where you join them, add them as new, or ignore them. New devices are added by themselves only if you turn that on.

Other devices, such as printers and phones, are recognized by their hardware address when they are connected to a Meraki switch or access point. Their page then shows the port.

## Who is behind a port?

A computer that is plugged into a desk phone is seen at the same port as the phone. NetMedic therefore does not say that everything at a port is plugged into the switch:

* **Directly here**: it is the only device at the port, or it has introduced itself there with LLDP or CDP.
* **Probably behind …**: another device has introduced itself at the port, and this one is seen at the same port.
* Otherwise, NetMedic says that several devices are at the port, and that something may be in between.

## Trace Connection

The button **Trace Connection** is on the page of each device, on the network map, at outages, at each client and in the search. It shows the known way to the internet, for example computer → phone → switch, port 12 → core switch → firewall → internet. For each step you see the port, speed, VLAN, power, traffic, where that is known from, when it was last checked, and how certain it is:

| | |
|---|---|
| Confirmed | a device has introduced itself, or Cisco Meraki or a switch reports it |
| Written down | somebody has entered it here, or it is in NetBox |
| Probable | it follows from something else, and may be wrong |

**Nothing is invented.** If nobody has said how it goes on, the way ends there and the page says so. You can enter a missing connection on the [network map](network-map.md).

It also works without Cisco Meraki, with what SNMP, NetBox, Proxmox and your own entries say.

## Search

**Ctrl+K** also finds what only Meraki knows: clients, devices, ports and VLANs, and virtual machines by their number.

* A hardware address may be written with colons, hyphens, dots, spaces or without anything: `00:00:5e:00:53:a2`, `00-00-5E-00-53-A2`, `0000.5e00.53a2`, `00005e0053a2`.
* `Floor 2 port 12` finds a port, `vlan 20` a VLAN, `ext. 2235` everything with this number in its name.
* Below a hit are the next steps, as far as your account may use them: open it, GLPI, Cisco Meraki, Trace connection, Ping, Diagnostics, Monitoring, Terminal, Create ticket.

## Failed wireless connections

The page is below **Access points**, on the overview and behind the button **View affected clients** of an access point. It says first whether **one client causes most of the failures**, for example: *One client accounts for approximately 99% of wireless connection failures on this access point. Check the client's saved wireless credentials before troubleshooting the access point.*

![One client causes nearly all failures of an access point](meraki-failures.jpg)

* **Filters**: organization, network, access point, wireless network, client, hardware address, manufacturer, step, reason, time, and a smallest number of failures. The address of the page keeps them, so you can go back or send it to somebody.
* **Groups**: by client, access point, wireless network or reason, or each failure on its own. Every number leads to what is behind it.
* **How shares are counted**: only among records of the same time, the same access point and the same meaning of "failed". Successful attempts come from another statistic of Meraki. If the two do not agree, the page says so.

**A client that fails** has a page of its own, also if nobody knows it: *No matching inventory record. This device may have attempted to connect without completing authentication.* It shows when, where and why it fails, the manufacturer, assets of GLPI that it may be, and what to check. There you can give it a name, write a note, make a ticket, or save everything as a text file.

A device that tries again and again with an old password looks the same as one that guesses passwords. NetMedic does not call it an attack, and never blocks anything.

## Signal of wireless clients

On the page of an access point or client, **Retrieve statistics** reads the signal now. NetMedic also reads it by itself, a few clients at a time. If there is no value, you see why, and it is **never counted as a weak signal**:

| | |
|---|---|
| Waiting for data | the client is new here |
| No recent measurement | the last value is older than two hours; it is shown with its time |
| Unsupported by this model | Meraki has no value for any client of this access point |
| Insufficient permissions | the key may not read it |
| API temporarily unavailable | Meraki did not answer this time |
| Measurement unavailable | Meraki answered without a value for this client only |

## Findings: what is wrong and what to check

After each synchronization NetMedic compares what it has read. A finding says what was recognized, why it matters, the measurements, possible causes, what to check, since when, whether it gets better or worse, and **how certain it is**: confirmed, probable or possible. Examples: a port that fell back to a lower speed, a link that is almost full in one direction, errors on a cable, a link that goes up and down, both ends of a cable saying different speeds, one client that fails again and again.

Findings are on the pages of the Meraki device, port or client, on the page and in the history of a device of your list, after a guided test, in the preview of Network Repair, as evidence at outages, in tickets and in reports. Those that matter are early warnings.

## Names and manufacturers

The name of a client is the best one that is known, in this order: entered in NetMedic, GLPI, the description at Meraki, the name that the device gives itself, manufacturer and end of the hardware address, the hardware address. The page says where it comes from; the number at Meraki is in the Advanced mode.

**The manufacturer of a network card** comes from the public lists of the IEEE, which are part of NetMedic. No hardware address is sent anywhere. *Randomized address* means that a phone or computer has made it up; *Unknown manufacturer* that it is not in the lists. **Settings → Server → Manufacturers of network cards** shows how old the lists are. An administrator can download newer ones there, or choose files on a server without internet access.

**Assets of GLPI** are joined only if the hardware address is the same, or somebody has said so. Everything else is a *possible match* with what speaks for and against it. The same manufacturer, location or address is never enough. NetMedic writes nothing into GLPI.

## Copies of the configuration

New in 1.20.0. NetMedic can keep copies of the configuration and show what was changed in it. **It only reads.** It cannot change anything in the dashboard, and it cannot put an older copy back: you look at it here and enter it in the dashboard yourself.

It is off. An administrator turns it on under **Settings → Connections → Cisco Meraki → Keep copies of the configuration**. No new key is needed. Afterwards, **Cisco Meraki → Configuration** has:

* **What was changed**: when, where, what, and who. *Change log* comes from Cisco Meraki, with the time, the person, and the value before and after. It is read every hour, the first time for the last 30 days. *Copy* means that NetMedic found a difference between two copies. The change was then made at some time between them, and who made it is not known. The same change can appear as both.
* **Copies**: each part of the configuration with its copies. Choose two of them to see line by line what is different.

| Of | What is copied |
| --- | --- |
| Security appliances | firewall rules (outgoing, incoming, for applications, for the cellular uplink), port forwarding, NAT, services that can be reached from outside, VLANs and DHCP, ports, static routes, VPN between locations and to other manufacturers, BGP, content filter, intrusion detection, protection against malware, traffic rules, bandwidth and choice of the uplinks |
| Switches | ports, spanning tree, MTU, access policies, access lists, priority rules, bundled ports, allowed DHCP servers, storm control, OSPF, routed interfaces, static routes |
| Access points | wireless networks (SSIDs) and general settings |
| Networks | group policies, log servers |

Everything else in the dashboard is not copied. This is a help for finding a change, not a complete backup of the dashboard.

**How often.** Each part is read once a day and kept only if it is different. A part that is not turned on in a network is asked for once a week. NetMedic asks for at most 120 parts of an organization in one synchronization, within the [limit of requests](#requests-and-limits-of-the-api), so the first copies of a large organization take several synchronizations. **Read everything now** brings the next reading forward.

**Passwords and keys** are never kept: not the password of a wireless network, not the keys of RADIUS, VPN, BGP or OSPF. In their place is a fingerprint that only this server can make. So NetMedic can say *the password or key was changed*, and nothing else. NetMedic recognizes them by the name of the field. A password that somebody has written into a comment or a name cannot always be recognized.

**Who sees it.** Only administrators, because a configuration says how the network is protected. To allow it to others, give them an [own role](administrator-guide.md#own-roles) with *See copies of the configuration of firewalls and switches*. An account that is limited to some locations never sees it. **What Changed?** and the page of an incident tell everybody who may see them *that* something was changed and where, but not what.

**Where it is stored.** Encrypted in `meraki.db`, with the same key as the API key. Copies and the change log are kept for a year; the setting is next to the switch. The newest copy of each part always stays. A backup without a password does not contain them. On another server the copies of a backup cannot be read, unless the key file was taken along; new ones are made there.

If the key may not read something, the page names it, and everything else goes on.

## Incidents and warnings

Meraki devices, internet uplinks and VPN connections get incidents, messages and dependencies like everything else. If a switch fails, the devices behind it do not get an incident each. **Watch devices, internet uplinks and VPNs** in the settings of the connection turns this off.

Early warnings tell of ports with errors, busy access points and channels, devices that cannot connect, a spare appliance that is missing or has taken over, and licenses that end. An uplink that loses packets or is slow counts as a problem of this uplink. The limits are at **Settings → Cisco Meraki**.

* **If Cisco Meraki itself cannot be reached**, nothing counts as failed. What was read last stays and is marked as old.
* During an update of the firmware that Meraki has announced, a device that is offline is no surprise and causes no incident.

## Requests and limits of the API

Meraki allows 10 requests a second for each organization, for all programs together. NetMedic uses at most 4; that can be changed. It asks for whole organizations wherever that is possible, reads long lists page by page, and asks for what changes rarely only every hour or every six hours. When Meraki asks it to wait, NetMedic waits exactly as long. Errors of ports, failed connections and signals need a request for each switch, network or client. They are read less often and in small portions, and what has a problem comes first. How often is set at **Settings → Connections → Cisco Meraki**; 0 turns one of them off. After failures the pauses get longer. Two synchronizations never run at the same time.

**Settings → Connections → Integration Health Center** shows how many requests were made in the last 24 hours, how often NetMedic had to wait, and for each kind of information when it was last read and whether that worked.

## Where it is stored

| File in the data folder | Contains |
|---|---|
| `meraki.json` | the settings; the key is encrypted |
| `terminal.key` | the key for the stored secrets, the same as for the Live Terminal |
| `meraki.db` | what was read, the encrypted [copies of the configuration](#copies-of-the-configuration), the history of ports, measured values, events, failed connections (90 days), findings, and what people have decided or written about alerts and clients |
| `makers.gz` | newer lists of manufacturers, only if an administrator has loaded them |

The key is never shown again, and is not in answers to the browser, logs, reports or files that you save. A [backup of NetMedic](administrator-guide.md#backup-and-restore) without a password contains neither the key nor the names of people who are signed in at devices. After a restore on another server, enter the key again. With a password, both are in the encrypted file.

Names of people from Meraki are only shown to accounts that may see who uses a device.

## Limits

* **It was tested with a simulated Meraki, not with a real one.** Addresses, fields and limits were taken from the description of the API that Cisco publishes (version 1.77.0). Start with one network.
* Most values of Meraki are up to five minutes old, and clients can be older. **Retrieve statistics** and the live parts of the pages are newer.
* The API does not tell how much power a switch could deliver. NetMedic shows the average power that it calculates from the energy, and how many ports give power, but no percentage.
* Dropped packets and CRC counts are only told for one switch at a time. NetMedic reads at most 12 switches in each round, those with a problem first.
* The speeds that the other side of a cable offers, the result of a cable test and discarded packets are not told. NetMedic never starts a cable test, because it interrupts the port.
* The signal of wireless clients is only told for one client at a time. Some models and versions of the firmware give no values at all, although Meraki answers; NetMedic then says so. Whether that is so for your access points only shows with the real devices.
* Failed connections are told for the last 180 days at most, and for seven days in one answer. The first time, NetMedic reads one week. The reason is the one that the access point gives; the device itself is not asked.
* There is no history of failovers. NetMedic writes down those that it sees.
* Which appliance of a pair carries the traffic is concluded, not told.
* The history begins when NetMedic is connected. A device that was moved twice between two readings is seen only at the last place.
* Two devices at one port are only put in an order if LLDP or CDP shows it.
* Older models leave out some information. What is missing is named, and is not guessed.
* Cameras, sensors and cellular gateways are listed with their status, without pages of their own.
* Meraki networks of other locations that report to this NetMedic are not shown here. Connect them directly.

## When something does not work

| The test says | Look at |
|---|---|
| the key is not accepted | Was the whole key copied? Was it revoked? Is its administrator still active? |
| the API is turned off | Turn it on at **Organization → Configure → API & Webhooks**. |
| it may not read something | Has the administrator read-only access to the **organization**, and not only to single networks? |
| the key can also change something | It works, but use an administrator who may only read. NetMedic itself changes nothing. |
| it cannot be reached | May the server reach `api.meraki.com` on port 443? Is there a proxy or a firewall in between? |
| something about the certificate | If a firewall of your company looks into encrypted connections, paste its authority into the settings. |
| Meraki asks to wait | Another program uses the same limit. Lower **Requests per second at most**, or read less often. |
| failed connections or signals are missing | Look at **Cisco Meraki → Synchronization**: it says whether the key may read them. Is their time in the settings 0? |
| newer lists of manufacturers cannot be downloaded | May the server reach `standards-oui.ieee.org` on port 443? Otherwise choose the files. |
| there are no clients | Is **Read the clients every** set to 0? Is client tracking turned on in the Meraki network? |

## Verifying the 1.13.2 wireless fixes

1. Confirm the running version and check the last successful synchronization. Check that devices and uplinks still load with the existing read-only key even if license data is unavailable.
2. Open an access point's failed connections. Compare the most frequent reason overall with the leading client's own reasons. A client needs more than half of the recorded failures for individual advice.
3. Search with a MAC address with and without separators. Select a minimum count and compare grouped and single failures. Live events cover at most seven days and may have a different collection time from the hourly history.
4. Confirm that an unknown step shows event details without a password diagnosis. Review any inventory suggestions before linking a device.

For rollback, restore the previous image tag in the stack and redeploy with the same data volume. This patch adds no database migration. Save a backup before upgrading.
