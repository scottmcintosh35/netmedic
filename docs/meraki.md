# Cisco Meraki

New in 1.13.0. NetMedic reads your Cisco Meraki organizations and shows switches with every port, access points, security appliances, internet uplinks, VPN connections and clients in one place. It remembers where each device was connected, and shows the known way from a device to the internet.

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

If something is refused, everything else goes on. The Integration Health Center names what the key may not read.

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
| Alerts, firmware, licenses | `/organizations/{id}/assurance/alerts`, `/firmware/upgrades`, `/licenses/overview` |
| Only when somebody opens the page | `/devices/{serial}`, `/devices/{serial}/switch/ports/statuses/packets`, `/networks/{id}/events`, `/wireless/failedConnections`, `/wireless/signalQualityHistory`, `/wireless/clients/{id}/connectivityEvents` |

## The pages

**Cisco Meraki** in the menu appears when it is connected. It is for people who may see technical details and devices.

| Page | Shows |
|---|---|
| Overview | devices online and offline, clients, ports, power, internet uplinks, VPN, updates, licenses; and for each network whether a failure is in the internet or inside |
| Organizations, Networks | each with its devices and clients |
| All devices, Security appliances, Switches, Access points | lists with filters for organization, network, location and state |
| Switch ports | every port of every switch, for example all with errors, all uplinks or one VLAN |
| Clients | everything that is connected: where, address, VLAN, manufacturer, and who uses it if your account may see that |
| VLANs, VPN, Internet uplinks, Firmware, Events | what Meraki says about them; NetMedic notes changes itself |
| Port history | where a device was connected before, and what happened at a port |
| Performance | curves of uplinks, access points and power, up to a year |

**A switch** is drawn with its ports. The color and a sign say how a port is: connected, disconnected, turned off, warning, error, not known; a lightning bolt means that it gives power, a blue corner is an uplink, and **T** a trunk. The same is in a table below it. Choose a port to see its settings, what is connected, traffic, power, neighbors and history. **Ask now** reads the counted packets, errors and drops of this port at that moment.

**An access point** shows its clients, channels and how busy they are, and at which step devices fail to connect: joining, signing in, getting an address, or resolving names. Under **Signal of the clients**, choose **Ask now** to read the signal of the 20 clients that use the most.

**A pair of appliances** shows which one is meant to work, which one is the spare, and which one carries the traffic. Meraki does not say the last one directly: NetMedic concludes it from the uplinks and the VPN, and says so.

All lists can be searched, sorted and saved as a CSV file, and columns can be chosen. There are also a dashboard *Cisco Meraki* with six widgets for your own dashboards and wallboards, and four reports: devices and firmware, switch ports, internet uplinks and VPN, wireless network.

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

## Incidents and warnings

Meraki devices, internet uplinks and VPN connections get incidents, messages and dependencies like everything else. If a switch fails, the devices behind it do not get an incident each. **Watch devices, internet uplinks and VPNs** in the settings of the connection turns this off.

Early warnings tell of ports with errors, busy access points and channels, devices that cannot connect, a spare appliance that is missing or has taken over, and licenses that end. An uplink that loses packets or is slow counts as a problem of this uplink. The limits are at **Settings → Cisco Meraki**.

* **If Cisco Meraki itself cannot be reached**, nothing counts as failed. What was read last stays and is marked as old.
* During an update of the firmware that Meraki has announced, a device that is offline is no surprise and causes no incident.

## Requests and limits of the API

Meraki allows 10 requests a second for each organization, for all programs together. NetMedic uses at most 4; that can be changed. It asks for whole organizations wherever that is possible, reads long lists page by page, and asks for what changes rarely only every hour or every six hours. When Meraki asks it to wait, NetMedic waits exactly as long. After failures the pauses get longer. Two synchronizations never run at the same time.

**Settings → Connections → Integration Health Center** shows how many requests were made in the last 24 hours, how often NetMedic had to wait, and for each kind of information when it was last read and whether that worked.

## Where it is stored

| File in the data folder | Contains |
|---|---|
| `meraki.json` | the settings; the key is encrypted |
| `terminal.key` | the key for the stored secrets, the same as for the Live Terminal |
| `meraki.db` | what was read, the history of ports, measured values and events |

The key is never shown again, and is not in answers to the browser, logs, reports or files that you save. A [backup of NetMedic](administrator-guide.md#backup-and-restore) without a password contains neither the key nor the names of people who are signed in at devices. After a restore on another server, enter the key again. With a password, both are in the encrypted file.

Names of people from Meraki are only shown to accounts that may see who uses a device.

## Limits

* **It was tested with a simulated Meraki, not with a real one.** Addresses, fields and limits were taken from the description of the API that Cisco publishes (version 1.77.0). Start with one network.
* Most values of Meraki are up to five minutes old, and clients can be older. **Ask now** and the live parts of the pages are newer.
* The API does not tell how much power a switch could deliver. NetMedic shows the average power that it calculates from the energy, and how many ports give power, but no percentage.
* Dropped packets and CRC counts are only told for one switch at a time. They are read when somebody opens a port; warnings about CRC errors come from Meraki for all switches.
* The signal of wireless clients is only told for one client at a time, so it is read when somebody asks, for 20 clients at most.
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
| there are no clients | Is **Read the clients every** set to 0? Is client tracking turned on in the Meraki network? |
