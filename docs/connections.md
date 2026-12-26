# Connections: Zabbix, NetBox, Zoho Desk and SNMP

For the administrator who connects NetMedic with other systems. The rest is in the [administrator guide](administrator-guide.md).

* [What they have in common](#what-they-have-in-common)
* [Zabbix](#zabbix)
* [NetBox](#netbox)
* [One page for each device](#one-page-for-each-device)
* [Zoho Desk](#zoho-desk)
* [SNMP: ports and health](#snmp-ports-and-health)
* [What each manufacturer offers](#what-each-manufacturer-offers)
* [SNMP traps](#snmp-traps)
* [Firewall and container](#firewall-and-container)
* [What was tested, and what was not](#what-was-tested-and-what-was-not)
* [When something does not work](#when-something-does-not-work)

![A switch: one square for each port](ports.jpg)

## What they have in common

**Settings → Connections** has one page for each of them. All are optional and off, and each works without the others.

NetBox stays the place for the inventory, Zabbix the place for monitoring. NetMedic adds the tests, and shows what belongs together.

| | Reads | Writes, only if you allow it |
|---|---|---|
| Zabbix | problems, hosts, host groups | acknowledges a problem when somebody presses the button; sends the measurements of NetMedic |
| NetBox | devices, virtual machines, addresses, sites, regions, tenants, roles, interfaces | corrects one entry when somebody has confirmed it |
| Zoho Desk | its own tickets, departments, technicians | tickets and private notes |
| SNMP | ports and health of devices | nothing; NetMedic has no way to change a device |

* **Test Connection** tries what you entered, before you save it, and names each step that works or fails.
* **Passwords and tokens** are stored in files in the data folder that only the user of NetMedic can read. They are never shown again, and are not in logs, reports or answers to the browser. When you
  change the address of a system, enter its token again: a stored one is never sent to another address.
* **HTTPS** is checked, always. For a certificate of your own authority, paste the certificate of the authority as text (PEM). There is no switch to skip the check. An address with `http://` has to be allowed on purpose.
* **When a system cannot be reached**, the pages show what was read last and since when it fails. NetMedic tries again after 1, 2, 5, 10, 30 and then every 60 minutes, or later if the system asks for that. Nothing else waits for it.
* **Slow and broken answers** end after a limit, also when a system sends its answer drop by drop. An answer that NetMedic does not understand counts as an error, never as "there is nothing".
* **What NetMedic changed there** at the bottom of a page lists every change: when, who, what, before, after, and whether it worked. The [access log](administrator-guide.md#sessions-and-the-access-log) has it too.

| Permission | Built-in role | For |
|---|---|---|
| Set up connections: Zabbix, NetBox, Zoho Desk, SNMP | Administrator | settings, tokens, reading a device with SNMP, traps |
| Approve changes in NetBox and import from it | Administrator | deciding about differences |
| Acknowledge problems in Zabbix | Technician | the button on a problem |
| Create tickets in Zoho Desk and write notes to them | Technician | tickets |
| Manage the list of devices | Technician | names and importance of ports, joining a device with its entry |

Technicians see problems, inventory, ports and tickets. Standard users see none of it. [Own roles](administrator-guide.md#own-roles) can be made of these permissions.

## Zabbix

Works with Zabbix 6.0 and newer.

**To read**

1. In Zabbix, make a user for NetMedic with the role *User role*, and give its group the permission *Read* for the host groups that you want to see.
2. Make an API token for that user: **Users → API tokens** (6.0: **Administration → General → API tokens**).
3. In NetMedic, enter the address and the token, press **Test Connection**, then turn on **Use Zabbix** and save.

**Monitoring → Zabbix** then shows the problems with severity, duration, and whether somebody has acknowledged them; also those that are over, with their end. A problem has a page of its own: what it means in plain
words, what to do, the values, notes from Zabbix, the incident of NetMedic at the same time, links to the problem and to the host, and **Test it from here**, which starts the guided test that fits.
The explanations cover common problems, for example a host that does not answer, a full disk, a busy processor, an interface without a link, a certificate, a stopped service. For others the page says that it does not know them.

**Import hosts** (at the end of the settings page): choose host groups and look at the preview. For each host it says whether it is new, belongs to a device that is in the list, or is not clear. Only what you tick is taken over.
NetMedic remembers the number of the host, so another import does not make it twice, even if it was renamed.

A host belongs to a device if the hardware address, the address or the name is the same. If more than one fits, NetMedic does not guess; on the page of the device you can join them by hand, or part them.

**To acknowledge problems**, turn on **Technicians may acknowledge problems**. They write a text, and Zabbix shows it with their name in front. Its user needs a role that may acknowledge problems; a separate token for it is possible.
NetMedic never acknowledges by itself, and it cannot close a problem.

**To send measurements to Zabbix**

1. On the settings page, download the template (`netmedic-zabbix-template.yaml`), and import it in Zabbix: **Data collection → Templates → Import** (6.0: **Configuration → Templates**).
2. Make a host, for example `NetMedic`, with the template *NetMedic*. It needs no interface.
3. In NetMedic, enter the name of that host, choose the way, and turn on **Send the measurements of NetMedic to Zabbix**.

| Way | Needs |
|---|---|
| Over the API | Zabbix 7.0 or newer. The user of the token needs access to the host (*Read-write* is enough), and a role that does not forbid the method `history.push`. |
| To the trapper port | Any version. Port 10051 of the Zabbix server or proxy, without encryption and without a token. |

The items accept values from everywhere. To allow only NetMedic, enter its address under **Allowed hosts** in the items; for the way over the API, enter the address of the Zabbix web server as well.

Once a minute NetMedic sends whether each watched part works, its response time and its packet loss. Zabbix finds the parts by itself. Triggers for an outage, for lost data, and for the case that nothing arrives any more are in the template.
Problems of that host are not shown in NetMedic, because it knows them already.

![A problem of Zabbix, explained](zabbix.jpg)

## NetBox

Works with NetBox 4.0 and newer.

**To read**

1. In NetBox, make a user for NetMedic with the right to **view**: devices, device types, device roles, interfaces, sites, regions, tenants, IP addresses; and virtual machines with their interfaces, if you want those.
2. Make an API token for that user, with **Write enabled** off. Both kinds of tokens work, those that begin with `nbt_` and the older ones.
3. In NetMedic, enter the address and the token, press **Test Connection**, which names each kind that the token may not see. Then turn on **Use NetBox** and save.

Under **What is read** you can limit it to certain sites, tenants, roles, tags and states. **Devices → NetBox → Inventory** shows devices and machines, addresses, sites, regions, tenants and roles, each with a link to its entry.

**Import devices** works like the import from Zabbix: a preview, then only what you tick. The site becomes the location, the tenant becomes the department. NetMedic remembers the number of the entry in NetBox,
so nothing is made twice.

**Devices → NetBox → Differences** lists what does not fit together:

| | |
|---|---|
| Different | Address, site, tenant, serial number or state differ. Which of them are compared can be chosen, also the name. The serial number is the one that the device reports with SNMP. |
| Not in NetBox | NetMedic knows a device that has no entry, or a scan has found one. |
| Outdated entry | NetBox calls a device active, but it was not seen for 30 days (can be changed). |
| Address conflict | Two entries, or an entry and another device, have the same address. Addresses that are shared on purpose (anycast, VIP, VRRP, HSRP, GLBP, CARP) are left out. |
| Not in NetMedic | An active entry with an address has no device here. |
| Not clear | More than one entry fits a device. |

Each has a page with both sides next to each other, and what you can do: take the value over into NetMedic, leave it as it is, or correct NetBox. What you leave as it is comes back only when one of the values changes.
**Export** writes the list as CSV.

**To write to NetBox**, turn on **Allow corrections in NetBox**, and enter a second token: with **Write enabled**, of a user that may *add* and *change* devices, virtual machines, interfaces and IP addresses, and may *view* prefixes. Do not give it the right
to delete; NetMedic never deletes. Without this token, nothing can be written.

* Only a person with the permission writes, one entry at a time, after seeing what is there now and what will be there.
* Right before writing, NetMedic reads the entry again. If somebody has changed it meanwhile, nothing is written.
* A new address becomes the main address of the device. The old one stays in NetBox at its interface, so that nothing is lost; remove it there if it is wrong.
* A conflict is never solved by NetMedic. Find out which device really has the address.
* From NetBox 4.4, the name of the person is in the change log of NetBox too.

![A difference, with both sides](netbox.jpg)

## One page for each device

The page of a device in **Devices** brings together what is known about it: the entry in NetBox with manufacturer, model, serial number, asset tag, rack, place and links; the state in Zabbix and its problems there; its ports and health;
incidents; tickets; messages (traps); and the last tests. **Test it from here** starts a guided test for this device.

An incident shows the same from its side: problems that Zabbix reported at the same time, the entries of the affected devices, traps in that time, and the ticket.

![One device: inventory, monitoring, incidents and tickets together](device.jpg)

## Zoho Desk

NetMedic signs in with OAuth 2.0 as a *self client*. It gets an access of its own; your password stays with Zoho.

1. Open the API console of Zoho for your region, for example `https://api-console.zoho.com`, and choose **Add Client → Self Client**.
2. In **Settings → Connections → Zoho Desk**, choose the region, and enter the client ID and the client secret.
3. In the console, choose **Generate Code**, and enter as the scope what the page of NetMedic shows. Choose 10 minutes, and select your Zoho Desk.
4. Paste the code into NetMedic, turn on **Use Zoho Desk**, and save at once.
5. Choose the organization, the department for new tickets, and enter an email address as the contact. Zoho Desk needs a contact for every ticket, and may send its usual messages about tickets there.

From then on NetMedic renews its access by itself. You end it in the API console, or in the Zoho account under **Security**.

The scope is `Desk.tickets.READ,Desk.tickets.CREATE,Desk.tickets.UPDATE,Desk.basic.READ,Desk.agents.READ`. None of these allows deleting. If the list of technicians stays empty, the access lacks `Desk.agents.READ`; everything else works without it.

Regions: `zoho.com`, `zoho.eu`, `zoho.in`, `zoho.com.au`, `zoho.jp`, `zohocloud.ca`, `zoho.sa`. The region of the United Kingdom is not in the list, because the address of Zoho Desk there could not be confirmed.

**Defaults**: who gets a ticket, its category, and its priority for outages and for the rest. **Rules** decide differently for a location, a department or a kind of device; the first one that fits counts.

**Creating a ticket.** The button **Create a ticket** is on results of tests, incidents, devices, ports with a fault, early warnings and problems of Zabbix. NetMedic writes the subject and the description:
what does not work, since when, where, what was found, what to do next, the entry in NetBox, and the problem in Zabbix. You read it, change what you like, and then send it.

* Passwords and tokens are always taken out. Internal addresses are replaced by words such as `PRIVATE-IP-1`, unless you allow them in the settings.
* The report can be attached as a page, without internal addresses, and not visible to the contact.
* The subject ends with a reference such as `[NM-1A2B3C]`. If the connection breaks while a ticket is sent, NetMedic looks for that reference before it sends anything again.
* **One problem, one ticket.** If there is an open ticket about the same incident, or about the same problem in Zabbix, NetMedic shows it instead of making another one. **Link an existing ticket** joins an incident with a ticket that somebody made in Zoho Desk.

**Tickets** in the menu under Monitoring lists them with number, state, priority, technician and last change, and a link. The page of a ticket has its history, and a field for private notes. Incidents and devices show theirs. The start page
shows the open ones, if you like.

**Note on recovery** (off): 10 minutes after the problem is over, NetMedic writes one private note with the end and the duration. **It never closes a ticket.**

**Automatic tickets** (off):

| Setting | Default | |
|---|---|---|
| For | outages only | Or also urgent warnings such as a power failure, or all warnings. |
| Also for problems of Zabbix | none | From a severity on, if NetMedic has no incident for it. |
| Only after so many minutes | 10 | What is over before gets no ticket. |
| Put failures at one location into one ticket if they come within so many minutes | 15 | Failures of the same device always belong together. |
| At most so many tickets in one hour | 5 | What comes on top is added to the newest one. |
| Never for | none | Devices, services and locations. |

Only what begins after you turned it on counts. During [maintenance](administrator-guide.md#alerts) nothing is sent. If five or more separate failures come at once, they become one ticket about a widespread outage. Right before
sending, NetMedic looks once more whether the problem is still there; if not, the ticket is dropped, and the list says so.

If Zoho Desk cannot be reached or asks to wait, tickets wait in NetMedic and are sent later.

![Reading a ticket before it is sent](ticket.jpg)

## SNMP: ports and health

1. **Settings → Connections → SNMP → Add access**: how NetMedic signs in. One access can serve many devices. Use version 3 with encryption where a device knows it. With versions 1 and 2c, everybody on the way can read the community.
2. Enter the address of a device there and press **Test Connection**.
3. Turn on **Read devices with SNMP** and save.
4. Open a device in **Devices**, choose **Ports and health → Set up**, and choose the access.

In the device, allow **reading only**, and only from the address of NetMedic.

| Version 3 | Supported |
|---|---|
| Signing in | MD5, SHA-1, SHA-224, SHA-256, SHA-384, SHA-512 |
| Encryption | AES-128; AES-256 together with SHA-256 or longer |

DES and 3DES are not offered, because they are not safe any more. AES-256 with MD5 or SHA-1 is not either: manufacturers do it in different ways that do not fit together. Encryption is done by the package
[cryptography](https://cryptography.io). The Docker image has it; for the single file, install it on the server, for example `apt install python3-cryptography`.

**The picture of the ports.** Green is connected, gray is not connected or turned off, amber is a warning, red is a confirmed fault, and a blue mark is an uplink. Each square also has a sign and a text, and there is a table with the same content.
The order can be set for each device: one row, 1 above 2, or the first half above the second; stacks and modules get blocks of their own. Choose a port to see its speed, duplex, traffic now and for up to 90 days, how much of it is used,
errors, discarded packets, VLAN, power, what is connected, the interface in NetBox, and what happened.

What a device does not report is listed as *What this device does not report*. NetMedic shows nothing in place of a missing value.

**Uplinks** are recognized by what the other end says about itself (LLDP or CDP): a switch or router. You can also decide it for a port.

**What is watched**

* A recognized uplink, and every port that you mark as important, is watched like a service. If it loses its link, that is an outage with an incident, a message, and if you want a ticket. When the whole switch is gone, that is one incident, not one for each port.
* Warnings: a port that is used too much, transmission errors, discarded packets, a link that keeps changing, a slower speed than before, half duplex, a hot device, a fan or power supply that fails, a UPS on battery, a full disk.
  They are in **Monitoring → Early warnings**, and can be sent as messages.
* Ports that nobody uses are left alone. An access port that loses its link is no fault, because computers are turned off; mark it as important if it matters.
* If a device restarts or its counters begin again, NetMedic sees that and does not count wrong traffic. It uses counters with 64 bits where a device has them.

| Setting | Default | |
|---|---|---|
| Read each device every | 1 minute | 30 seconds to 15 minutes; can differ for each device. |
| Wait for an answer, ask so many times | 2 seconds, 3 times | |
| Keep the traffic of ports for | 30 days | About 5 MB for a switch with 48 ports in use. These are averages of 15 minutes; every single value is kept for a day for uplinks and watched ports, and for two hours for the others. |
| Warn when a watched port is used more than | 85 % | On average over 5 minutes; can differ for each port. |
| Warn from so many errors, discards in 15 minutes | 100, 5000 | |
| Unstable: the link changed so many times in an hour | 6 | |
| Warn from: processor, memory, temperature | 90 %, 95 %, 80 °C | Limits that the device has itself are used too. |

On the command line: `netmedic snmp SWITCH -u USER --auth sha256 --priv aes`. Give the passwords in the environment variables `NETMEDIC_SNMP_AUTH` and `NETMEDIC_SNMP_PRIV`, so that they are not in the history of the shell.

## What each manufacturer offers

NetMedic asks for standard objects wherever a device has them: MIB-II and IF-MIB (ports, traffic), EtherLike (duplex), BRIDGE and Q-BRIDGE (hardware addresses, VLANs), POWER-ETHERNET (PoE), LLDP (neighbours), ENTITY and ENTITY-SENSOR
(model, serial number, temperature, fans), HOST-RESOURCES (processor, memory, disks) and UPS-MIB (batteries). Where these are not enough, a profile adds what only the manufacturer describes. It is recognized by itself, or chosen for the device.

| Profile | Adds to the standard | Limits |
|---|---|---|
| Cisco | processor, memory, temperature, fans and power supplies; VLANs of Catalyst switches; neighbours over CDP; watts for each PoE port | On older Catalyst switches, the hardware addresses of a VLAN need a context for each VLAN (version 3) and may be missing. |
| Cisco Meraki | neighbours over CDP | Only SNMP of the device itself, which has to be allowed in the Meraki dashboard and offers mostly ports and traffic. SNMP of the Meraki cloud is not supported. |
| Ubiquiti | model and version of UniFi access points | UniFi switches offer ports and traffic; health and PoE depend on the model and its version. |
| APC | the whole state of a UPS: battery, charge, time left, load, voltage, temperature | With a network management card. Rack PDUs show only the standard. |
| Eaton | the state of a UPS: battery, charge, time left, load, voltage | With a network card. |
| Dell | iDRAC of a server: state, temperature, fans, power supplies, service tag | Switches from Dell offer what is in the standard. |
| Synology | state, temperature, fans, power supply, disks, volumes, model, DSM version | |
| Only standard objects | nothing | For devices that react badly to other questions. |

What a device really answers depends on its model, its version and what the access may see.

## SNMP traps

Traps are messages that devices send by themselves. The receiver is optional and off.

1. **Settings → Connections → Traps**: choose the address and the UDP port, and turn it on. See [Firewall and container](#firewall-and-container) about port 162.
2. In the devices, enter the address of NetMedic and that port as the destination for traps. For version 3, use the user and passwords of a saved access.

Versions 1, 2c and 3 are received, and informs of version 2c are confirmed. Informs of version 3 are not supported; use traps there. If another program already uses the port, the page names it.

**Monitoring → Traps** lists them, with a search and filters for device, severity, kind and time. NetMedic explains common ones in plain words: a lost link, a restart, a power failure, an empty battery, a fan, a changed configuration, a lost
routing neighbour, and others from Cisco and APC. Unknown ones are shown with their number and values.

* Only devices in the list are accepted, unless you allow others. Kinds, severities and devices can be left out.
* The same message within 10 minutes is one line with a count. More than 120 in a minute from one sender are ignored.
* A trap never makes an incident by itself, because anybody could send one. It appears at the incident of the device that it belongs to, and serious ones are in the notification center, except during maintenance.

## Firewall and container

| Way | Port | For |
|---|---|---|
| NetMedic → devices | UDP 161 | SNMP |
| devices → NetMedic | UDP 162, or the one that you choose | traps |
| NetMedic → Zabbix | TCP 443, or that of its address | reading, acknowledging, sending over the API |
| NetMedic → Zabbix server or proxy | TCP 10051 | only for sending to the trapper port |
| NetMedic → NetBox | TCP 443, or that of its address | |
| NetMedic → Zoho | TCP 443 to `accounts.` and `desk.` of your region | for example `accounts.zoho.com` and `desk.zoho.com` |

The container uses the network of the server, so nothing has to be published. No connection needs a change of `compose.yaml`, with one exception: **a UDP port below 1024 for traps**. Either use a port such as 1162 in NetMedic
and in the devices, or allow the container to use low ports:

```yaml
    cap_add: [NET_RAW, NET_ADMIN, NET_BIND_SERVICE]
```

In Portainer, change this in the stack (**Editor**; a stack from Git has to be detached from it first), then update it. Without Docker, `netmedic web` needs root or `CAP_NET_BIND_SERVICE` for that.

If the firewall of the server is on, open the port there as well, for example `ufw allow from 192.168.1.0/24 to any port 162 proto udp`.

## What was tested, and what was not

| | Tested with |
|---|---|
| Zabbix | real servers 6.0, 7.0 and 7.4, and a simulated one |
| NetBox | real servers 4.0 and 4.7, and a simulated one |
| SNMP | the real agent and trap sender of Net-SNMP 5.9 on Linux, with every way of signing in and both encryptions in the table above, though not every combination of them; and simulated switches, a UPS and a NAS |
| Expired tokens, refused access, limits on requests, broken, empty and endless answers | the simulated servers of all three systems, and simulated SNMP devices |
| Zoho Desk | **only a simulated server**, made after the documentation of Zoho. No real account was used. |
| Devices of Cisco, Meraki, Ubiquiti, APC, Eaton, Dell and Synology | **only simulated**, after the published descriptions. No real device was available. |

If a device shows something wrong or nothing at all, choose *Only standard objects* for it, and please report it.

## When something does not work

| You see | Reason and remedy |
|---|---|
| "authority that is not known" | Paste the certificate of the authority that signed the certificate of the server, not that of the server. |
| "sends us to another address" | Enter the address that is in the browser after signing in, with `https://` and the path, for example `/zabbix`. |
| Zabbix shows no problems | The user of the token may see no host group, or the severity in the settings is too high. |
| Zabbix does not take the measurements | The host has another technical name, lacks the template, or **Allowed hosts** in the items excludes NetMedic. It can take a minute until Zabbix knows a new item. |
| NetBox: "not clear" | More than one entry fits. Open it and choose. |
| Zoho Desk: the one-time code is refused | It is older than the time that you chose, or was used once. Make a new one, and save right after. |
| Zoho Desk asks for a new code | The access was ended in Zoho, or somebody removed the client. |
| SNMP: no answer | The device does not allow the address of NetMedic, SNMP is off, a firewall blocks UDP 161, or with versions 1 and 2c the community is wrong: devices do not answer then. |
| SNMP: a wrong password for encryption looks like no answer | Many devices simply ignore such a message. Enter both passwords again. |
| A switch shows ports, but no VLANs or neighbours | The access may see only a part (*view*), or the device does not offer them. |
| Traps do not arrive | Look at the state in the settings, then at the firewall. `netmedic capture "udp port 162"` shows whether anything reaches the server. Then check whether the sender is in the list of devices. |
