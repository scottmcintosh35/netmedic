# Connections: Zabbix, NetBox, GLPI, Zoho Desk and SNMP

For the administrator who connects NetMedic with other systems. The rest is in the [administrator guide](administrator-guide.md).

* [What they have in common](#what-they-have-in-common)
* Proxmox VE and Proxmox Backup Server: [Virtualization](virtualization.md)
* [Cisco Meraki](meraki.md)
* [Zabbix](#zabbix)
* [NetBox](#netbox)
* [GLPI](#glpi)
* [One page for each device](#one-page-for-each-device)
* [Zoho Desk](#zoho-desk)
* [SNMP: ports and health](#snmp-ports-and-health)
* [What each manufacturer offers](#what-each-manufacturer-offers)
* [SNMP traps](#snmp-traps)
* [Log messages](#log-messages)
* [Traffic by device](#traffic-by-device)
* [Firewall and container](#firewall-and-container)
* [What was tested, and what was not](#what-was-tested-and-what-was-not)
* [When something does not work](#when-something-does-not-work)

![A switch: one square for each port](ports.jpg)

*All pictures show example data: made-up devices, names and addresses.*

## What they have in common

**Settings → Connections** has one page for each of them. All are optional and off, and each works without the others.

NetBox stays the place for the network, GLPI the place for the assets and who uses them, Zabbix the place for monitoring. NetMedic adds the tests, and shows what belongs together.

| | Reads | Writes, only if you allow it |
|---|---|---|
| Zabbix | problems, hosts, host groups | acknowledges a problem when somebody presses the button; sends the measurements of NetMedic |
| NetBox | devices, virtual machines, addresses, sites, regions, tenants, roles, interfaces | corrects one entry when somebody has confirmed it |
| GLPI | computers, network equipment, printers, phones, other devices, monitors | nothing; NetMedic has no way to change GLPI |
| Zoho Desk | its own tickets, departments, technicians | tickets and private notes |
| [Proxmox VE, Proxmox Backup Server](virtualization.md) | clusters, nodes, guests, Ceph, backups | nothing; NetMedic has no way to change them |
| [Cisco Meraki](meraki.md) | organizations, networks, devices, switch ports, clients, uplinks, VPN, firmware | nothing; NetMedic has no way to change them |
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
| Set up connections: Zabbix, NetBox, GLPI, Zoho Desk, SNMP | Administrator | settings, tokens, reading a device with SNMP, traps, log messages, traffic |
| Approve changes in NetBox and import from it | Administrator | deciding about differences |
| Take over information about devices from GLPI | Administrator | confirming matches, taking values over, undoing it |
| See who uses a device, as GLPI says | Technician | the assigned user, and the description of an asset |
| Acknowledge problems in Zabbix | Technician | the button on a problem |
| Create tickets in Zoho Desk and write notes to them | Technician | tickets |
| Manage the list of devices | Technician | names and importance of ports, joining a device with its entry |

Technicians see problems, inventory, assets, ports and tickets. Standard users see none of it. [Own roles](administrator-guide.md#own-roles) can be made of these permissions.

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

**Workstations that NetBox does not know.** Many companies keep them only in GLPI. Choose their kinds under **Do not report as missing in NetBox**, and they are no longer listed as "Not in NetBox". Where GLPI knows such a device, the list says so.

![A difference, with both sides](netbox.jpg)

## GLPI

Works with GLPI 9.5 and newer. NetMedic reads the assets, finds out which device is which asset, and fills in what is missing in its own list: who uses a device, model, serial number, asset tag, operating system, processor, memory, storage, location, department, state.
It only reads: there is no code in NetMedic that could change anything in GLPI.

**In GLPI, make a user for NetMedic**

Make a *profile* that has only the right to **read** computers, network equipment, printers, phones and devices (and monitors, if you want those), and a user with this profile who may see the entities that you need, with the entities below them.

What NetMedic may do in GLPI is decided by the profile of this user. The scope `api` of an OAuth client is no limit: it opens the whole API, with all that the user may do. So NetMedic looks at the profile, and **refuses a user who could change assets**
(**Accept only a GLPI user who cannot change assets**, on from the start). If GLPI does not say what the profile may do, *Test Connection* tells you, and you have to look at it yourself.

**GLPI 11 and newer: Connect to GLPI**

1. In GLPI, turn on the API at **Setup → General → API**. NetMedic knows versions 2 and 3 of it; GLPI 12 offers both.
2. In NetMedic, open **Settings → Connections → GLPI**, enter the address of GLPI, and check **Address of NetMedic**: it is the one in your browser. Below it is the **Redirect URI**, which ends with `/api/connections/glpi/callback`. Press **Copy**.
3. In GLPI, make a client at **Setup → OAuth Clients**: grant **Authorization Code**, scopes **api** and **graphql**, and as redirect URI the copied text, exactly as it is. GLPI shows the client ID and the client secret; the secret only once.
4. Enter both in NetMedic and press **Connect to GLPI**. GLPI opens. Sign in **as the user for NetMedic**, not as yourself, and allow the access. If GLPI already knows you in this browser, sign out there first, or use a private window for both.
5. GLPI sends you back, and NetMedic begins to read.

**A client that was made before 1.8.2** stays as it is: tick **graphql** at it in GLPI, and press **Connect to GLPI** again. Without that scope everything works, but NetMedic knows hardware addresses only of computers. *Test Connection* says so.

![Connect to GLPI, with the redirect URI to copy](glpi-connect.jpg)

NetMedic never sees or stores a password of GLPI. It keeps the client secret and a *refresh token*, with which it gets a new access for about an hour at a time. GLPI replaces the refresh token each time, and it ends after a month without use: if NetMedic was off that long, or somebody has
deleted the client, press **Connect to GLPI** again; what was read stays.

The way back needs **HTTPS** at NetMedic as well (see [HTTPS](administrator-guide.md#https)), or anybody on the way could read the code; the page warns about it. `http://localhost` is fine. For a GLPI with a certificate of your own authority, paste the certificate of the authority.
It is used for reading, for getting the access, and nowhere else. Your browser needs to know the authority too.

**Older versions: an API token**

Turn on the older API at **Setup → General → API**, with *login with external token*, and allow the address of the NetMedic server in the entry of the API client. The API token of the user is in the settings of that user, under *Remote access keys*. Enter it, and the application token if GLPI wants one.
GLPI 11 and 12 have this API too, and it tells the most about the network.

**What each API tells about the network**

| | Hardware addresses | IP addresses |
|---|---|---|
| Older API | of all network ports | of all network ports |
| New API 2.2 and newer, scopes `api` and `graphql` | of all network ports | see the next line |
| New API 2.3 and newer | | the one from which a GLPI agent has reported; with **Also read the IP addresses in the inventories of the GLPI agents**, those of every network card of that computer. The user needs the right to read agents |
| New API without `graphql`, or 2.0 and 2.1 | of the network cards of computers | none |

**Warranty.** NetMedic also reads the dates of purchase and warranty and the supplier (in GLPI: the tab **Management** of an asset). For this, the profile of its user needs the right to *read* "Financial and administrative information". Without it, only these dates are missing. Prices, budgets and order numbers are not stored. With the new API, the dates are read again once a week.

No version of the new API up to 12.0 has the IP address of a network port. We looked through all addresses and data types of GLPI 11.0.4, 12.0.1 and 12.0.3. An inventory of an agent also names users and programs, so it is read only if you want it; NetMedic keeps nothing of it but the network cards.

**Version 2 or 3?** GLPI 12 offers both. They tell the same about assets and their network, so NetMedic takes 2, which GLPI 11 has as well, and 3 where there is no 2. **Version of the new API** chooses another one.

**What is read** can be limited to kinds of assets, entities and locations, each by its name and with everything below it. **Synchronize every** is six hours at first, and after each scan of the network; **Synchronize now** and **Reconcile with GLPI** do it at once.

### Network addresses of all assets

**Network Address Synchronization** in the settings reads the ports of desktops, laptops, servers, virtual machines, printers, scanners, switches, routers, firewalls, access points, phones, cameras, UPSs, storage and other equipment, with their IP and hardware addresses, names, subnets, gateways and VLANs. It completes devices that are here already, and never needs a GLPI agent. With *Connect to GLPI*, also enter the API token of the same read-only user. The guide, with repairs, networks with fixed addresses and troubleshooting: [Network addresses and repair](network-repair.md).

### Which device is which asset

| | Joined by itself, if nothing speaks against it |
|---|---|
| Hardware address | the same, and really that of the machine: not that of a virtual card, not one that a phone or a VPN made up, and not one that several assets have |
| Serial number | the same, at one asset and one device only |
| Host name | exactly the same, at one asset and one device only, and not a name such as `printer1` or `localhost` that many have |

If two signs contradict each other, or only a similar name or the IP address fits, it is a **possible match**: NetMedic shows what speaks for it and what against it, and somebody decides. A decision stays. An IP address joins nothing, except in a [network that you have declared fixed](network-repair.md#networks-with-fixed-addresses).
A name in GLPI such as `PC-ACCT-10 (Dana Reed)` counts as the computer `PC-ACCT-10` and its user.

### Reconcile with GLPI

The button is on the page **Devices** and in the results of a scan. It reads GLPI again and shows these lists:

| | |
|---|---|
| Confirmed matches | The device and its asset belong together. |
| Possible matches | Somebody has to say so first. **Compare** shows both sides, **Choose the asset yourself** finds any other. |
| Information is missing | GLPI knows something that is missing here. |
| Conflicts | GLPI says something else. |
| Not in GLPI | The network has it, GLPI does not. |
| Not seen lately | An asset without a device, or whose device was not there for a while. |
| Filled in from GLPI | What was taken over. |

![Both sides next to each other](glpi.jpg)

For one device, some that you mark, or all confirmed ones: fill in only what is missing, also replace what comes from a source that counts less, or take over everything that differs, in all fields or in those that you choose. **Preview** shows each value before and after; nothing is changed until you
press the button below it. **Leave it as it is** ends a difference until one of the values changes.

**Changes** has every value that was taken over: when, by whom, before, after. Each one can be undone, or all of one time together. If somebody has changed the value meanwhile, it stays, and NetMedic says so. What was undone is not filled in again by itself, until GLPI says something new.

### Import assets

**Devices → GLPI → Import** enters assets in the list of devices, also those that no scan has found.

![How many assets are here, what is missing, and the import](glpi-import.jpg)

At the top are the numbers for each category. Every asset is counted once, as imported, matched, or missing. Of the missing ones, some can be imported, some need a decision, and some are skipped; the reasons are below the table.

1. Leave the categories ticked that you want, and press **Preview the import**. With **Only devices with network information**, assets are left out if GLPI knows neither a hardware address nor an IP address of them. Nothing has been changed yet.
2. The preview lists every device. Take the tick away where you do not want it. **Refresh preview** looks again and keeps your choice: what can no longer be imported is named with the reason, and what is new can be added with one click.
3. Press **Confirm import**, at the top, at the bottom, or in the bar that stays in sight. You see how far it is, and may leave the page; it goes on.
4. At the end you see how many were imported, matched already, skipped, duplicates, or failed, and why.
5. **Undo the import** removes the devices again, also later at **Changes**. A device stays if it was seen in the network since then, or if somebody has changed it, written about it or uses it elsewhere. NetMedic names those.

![The preview, with the bar for confirming](glpi-preview.jpg)

**Synchronizations and scans may go on meanwhile.** Each asset is compared with what the preview has shown of it, right before it is entered, and nothing else matters. It is skipped if its name, serial number, category or hardware address has changed, if it is no longer in GLPI, or if it needs a decision now. If a scan has found it since then, or the same
machine is a device already, there is no second entry. All others are imported.

**Preview marked assets**, above the list of assets, is for single ones, also for those that NetMedic would leave alone:

| | |
|---|---|
| To review | Something fits a device here, but it is not certain. **Compare** shows both. |
| Twice in GLPI | Two assets have the same serial number, hardware address or name. Only one of them can become a device. |
| Skipped | The category is not chosen, nothing says that it has a network connection, it has neither a name nor a number, it was removed or undone here before, its device is ignored here, or somebody has said that it belongs to no device. |

**What an import does, and what not.** The device gets its name, its kind and what is chosen at **What is taken over**. An IP address of GLPI is filled in as *GLPI supplied*, if [Network Address Synchronization](network-repair.md) is on; it may be an old one, so a scan that sees the device elsewhere replaces it. The device is **not watched and not looked for**, and GLPI is not changed.

**States.** A device that NetMedic has never seen is not called offline: *Awaiting network discovery* if the next scan can recognize it, *Inventory only* if not, and *Never seen* if somebody has looked for it. **Look for it now** on its page does that once, and NetMedic looks for it from then on.

**When a scan finds it**, both become one device, if it clearly is the same one: the entry in the list stays, with all that people have written, and gets the address. If two found devices fit, somebody has to decide. Such a joining can be undone at **Changes**.

What happens **by itself** is set at **Settings → Connections → GLPI**, *Devices that are only in GLPI*. Importing by hand works in any case.

| | |
|---|---|
| Which devices get into the list | *Update existing devices only* (at first), *Import missing GLPI devices, as soon as a scan has found them*, or *even if never discovered*. With the second or third, a device under **New** that clearly belongs to an asset becomes a known one at the next synchronization, with its name. That can be undone at **Changes**. It does not happen if **After each synchronization** says *Change nothing by itself* |
| Asset categories to import | All but mobile phones and equipment without a sign of a network connection |
| Preview changes before importing | On at first: no device is added until somebody has seen it. Without it, each synchronization adds what is clear, and never what needs a decision |
| Import only devices with network information | Off at first |
| Automatically associate future network discoveries | On at first |

**Why GLPI says other numbers.** *Test Connection* shows the totals of GLPI. With the new API they include the **trash** and the **templates**, and NetMedic uses neither. Entities and locations in the settings leave out more. *Why GLPI says other numbers* shows each of them for each kind.

### By itself, and what counts more

After each synchronization NetMedic fills in what is missing at devices that **clearly belong to an asset**, and nothing else. This can be extended or turned off (**After each synchronization**).

* **What somebody entered by hand** in NetMedic always counts most. It is replaced only when somebody takes the other value over.
* For all else, **Which source counts more** decides, field by field: NetBox for switches, routers, access points and UPSs and GLPI for all others at first, or always one of GLPI, NetBox, Zabbix, or what the device itself reports. If a source counts less, its value is shown next to the other one, as a conflict.
* Devices that a scan has found stay "new" until somebody names them, unless you choose at **Which devices get into the list** that missing devices are imported.

The page of a device shows it under **GLPI Asset Information**, with the source of each value and when it was read, and badges: *GLPI Verified*, *NetBox Verified*, *Zabbix Monitored*, *SNMP Enabled*, *Zoho Desk Ticket*. The search in **Devices** finds a user, a model or a serial number too.

![What GLPI knows about a device, and where each value comes from](asset.jpg)

### Who may see it

The assigned user is shown only to people with the permission **See who uses a device**, and is left out of the answers of the server for everybody else, also in names such as `PC-ACCT-10 (Dana Reed)`. The description of an asset is treated the same in all comparisons, and is not kept unless you choose it. If you do, it becomes the description of the device, which everybody sees who sees the devices.
NetMedic puts the assigned user into no ticket, message or health report, and into a backup only if that is encrypted and has the passwords.

If you do not want names of persons at all, untick **Assigned user** under **What is taken over**. From the next synchronization on, NetMedic keeps none of them, and those that it had taken over are gone too, also from the list of changes.

## One page for each device

The page of a device in **Devices** brings together what is known about it. Each value says where it comes from.

| Tab | Shows |
|---|---|
| Overview | State, last successful check, how long it has been running, manufacturer, model, serial number, asset tag, location, department, rack |
| Performance | Availability, response time, lost data, traffic; processor, memory, temperature and battery if the device reports them over SNMP. From one hour to 90 days; processor, memory and temperature for 31 days |
| Interfaces | Its ports and health, see [SNMP](#snmp-ports-and-health) |
| Connections | What it is connected to, and where that is known from, see [Network map](network-map.md) |
| Incidents | Its outages, and problems that Zabbix reported |
| Diagnostics | The last tests, and new ones |
| Monitoring | Whether it is watched and how; its entry in Zabbix |
| Tickets | In Zoho Desk, only if that is set up |
| Inventory | The entries in NetBox and GLPI |
| Maintenance | Planned maintenance, and what was done |
| Notes | What people write down, with name and time |
| History | All of it in the order in which it happened |

At the top: **Terminal** (if the [Live Terminal](../LIVE-TERMINAL.md) is on), **Ping**, **Traceroute**, **Web interface**, **Monitoring**, **GLPI**, **Diagnostics**, **Create a ticket**, **Add note**, **Schedule maintenance**, **View history**, **Generate report**, and the ways to NetBox, Zabbix and Zoho Desk. What an account may not do is not shown. NetMedic shows only what was measured or entered; what a device does not report is left out, not guessed.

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
* Printers that know the Printer-MIB show toner, ink, drums and the paper in the trays. A warning comes at 10%, or the limit that you choose; paper is never reported. Some printers only say that "some is left".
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

## Log messages

Most switches, firewalls, access points and servers can send their log to another computer (syslog). NetMedic can receive it and search everything in one place. The receiver is optional and off.

1. **Settings → Connections → Log messages**: turn it on. The usual port is UDP 514, but the container may not use ports below 1024; 5514 works without any change.
2. Open that port in the firewall of the server. See [Firewall and container](#firewall-and-container).
3. In each device, enter the address of NetMedic and the port as its syslog server. In Cisco Meraki, this is at **Network-wide → General → Reporting**. NetMedic changes nothing in your devices.

**Monitoring → Logs** shows the newest first. Search for words, a device or an address; a minus before a word leaves out what has it, such as `interface -up`. Filters are there for importance, device and time. An incident shows the most important messages of the affected devices, from
10 minutes before it to 10 minutes after it, with a link to the whole log of that time.

* Only devices in the list are accepted, unless you allow others. A device is recognized by the address from which it sends. If another log server passes messages on, they all count as messages of that server.
* Syslog over UDP and plain TCP is not encrypted and does not prove who sent a message. Use them only in a network that you trust, or use [TLS](#encrypted-log-messages-tls). However it arrives, a message never opens an incident and never changes the state of a device.
* The time is when a message arrived, because the clocks of devices are often wrong.
* Passwords, communities and keys are replaced by "(hidden)" before a message is stored, if NetMedic recognizes them, as in `password=…`. This cannot find every one. Names and addresses in messages stay.
* Messages are kept for 14 days and up to 500 MB, whatever comes first; both can be changed. They are not in the backups. Nothing is stored while less than 500 MB of the disk are free. More than 6000 messages in a minute from one sender are dropped.
* **Delete the settings** also deletes all stored messages. To keep them, only turn the receiver off.

### Encrypted log messages (TLS)

NetMedic can also receive log messages over TLS, and over TCP without encryption. Both are off. UDP goes on working next to them, or can be turned off.

1. Get a certificate for the name or address of NetMedic that the devices use: from the certificate authority of your company, or make one yourself. This makes one for 2 years; replace the name and the address:

   ```sh
   openssl req -x509 -newkey rsa:2048 -nodes -days 730 -keyout logs.key -out logs.pem \
     -subj "/CN=netmedic.example.com" -addext "subjectAltName=DNS:netmedic.example.com,IP:192.0.2.10"
   ```

2. **Settings → Connections → Log messages → Encrypted, and over TCP**: turn on **Receive over TLS**, and paste the text of `logs.pem` as the certificate and that of `logs.key` as its private key. Then delete `logs.key`, or keep it in a safe place.
3. Open TCP port 6514 in the firewall of the server.
4. In each device, choose TLS, the address of NetMedic and port 6514, and let it trust the authority of your company, or `logs.pem` itself if you made it yourself.

* TLS 1.2 or newer is needed. Some old devices only know earlier versions or ways of encrypting, and cannot connect.
* **Who sent it**: paste the certificate of an authority at **Only accept senders with a certificate of this authority**, and a sender without one is refused. NetMedic still recognizes the device by its address, not by the name in its certificate.
* The private key is stored encrypted and never shown again. This needs the Python package `cryptography`, which the Docker image contains. A backup has the key only if you include passwords.
* Replace the certificate before it ends: NetMedic says so here from 30 days before. Paste the new one with its key; only the connections are made again.
* Up to 200 connections are possible at the same time, and 10 from one address. An address that is not in the list of devices is refused at once, unless you allow others. A sender has 10 seconds to set up the encryption.
* Messages are divided by their length (octet counting) or by the end of the line; NetMedic recognizes which. Of a message, 8192 bytes are read. The limit of 6000 messages in a minute counts for everything that one sender sends, in whatever way.
* Why a device could not connect is in the journal of NetMedic, for example that it does not trust the certificate.

## Traffic by device

New in 1.21.0. Firewalls, routers and many switches can report who sends how much to whom. NetMedic receives these reports and shows which devices fill the connection. The receiver is optional and off.

1. **Settings → Connections → Traffic by device**: turn it on. The port is UDP 2055 for all kinds of reports.
2. Open that port in the firewall of the server. See [Firewall and container](#firewall-and-container).
3. In your firewall, router or switch, enter the address of NetMedic and the port as the collector for NetFlow 5 or 9, IPFIX or sFlow 5. In Cisco Meraki, a network with a security appliance has this at **Network-wide → General → Reporting**, as *NetFlow traffic reporting*. NetMedic changes nothing in your devices.

The first numbers appear after a few minutes. NetFlow 9 and IPFIX describe their records only every few minutes, and until then NetMedic cannot read them.

**Monitoring → Traffic** shows what came from the internet and went to it, the devices by their traffic, and what it is for. Choose a device to see it over time and with whom it was connected. Choose an address on the internet to see which of your devices were connected with it. The page of a device has a link to its traffic.

**What is kept, and who sees it**

| | Kept for | Who |
|---|---|---|
| how much each device received and sent, by the hour and by kind | 31 days | technicians and administrators |
| with which addresses it was connected, how much and over which port, by the hour | 7 days | administrators, or an [own role](administrator-guide.md#own-roles) with *See with which addresses each device was connected* |

* **No content.** The reports have addresses, ports and amounts. NetMedic does not see pages, messages or files.
* **Connections say much about people.** Find out which rules your organization has for that, and tell people if these rules ask for it. **Also keep who was connected with whom** turns this part off, and what was kept of it is deleted at once. Whoever looks at the connections of an address is written into the access log, once an hour for each address.
* **Names.** A device has the name that belongs to its address now. Where a DHCP server gives out addresses, it may have been another device before. *Look up the names* asks your name server for the addresses on the internet, and only when you press it. The name often belongs to a hosting company and not to the website.
* **What it is for** is concluded from the port alone. Port 443 counts as web, also if a backup or a video call goes over it.
* **Between two of your own devices**, the amount counts for both: one has sent it, the other has received it. So the sum of all devices is larger than what went over the network.
* **Access points** can stand for many phones and laptops. Some wireless networks, often those for guests, hide their devices behind the address of the access point; Cisco Meraki calls it NAT mode. The firewall then sees only the access point. Which device it was is in Cisco Meraki at **Network-wide → Clients**.
* **Gaps in the graph** are times without any report: before the receiver was turned on, or while NetMedic or the sender was off.
* **Two senders.** The firewall and a switch may both report the same packet. NetMedic never adds up what different senders say: for each device, the largest number counts. With **Seen by** you choose one of them. A device whose traffic goes partly over one sender and partly over another shows too little.
* **Samples.** sFlow, and NetFlow on some devices, count only one of many packets. NetMedic multiplies and says that the numbers are estimates.
* **Inside your network**, only traffic is counted that passes a device that reports it. Two computers at the same switch often do not appear.
* Private addresses count as yours. Enter other networks that belong to you in the settings. What goes between two addresses that are not yours is left out.
* The reports are not encrypted and do not prove who sent them. Use this only in a network that you trust. So traffic never opens an incident. Only devices in the list are accepted, unless you allow others.
* The file has up to 1000 MB; the oldest connections are deleted first. It is not in the backups. Nothing is stored while less than 500 MB of the disk are free. For an address with very many partners in one hour, such as during a scan, the 200 largest are kept one by one and the rest as one sum.
* **Delete the settings** also deletes everything that was counted. To keep it, only turn the receiver off.

Tested with packets that were made after the published descriptions, not with real devices.

## Firewall and container

| Way | Port | For |
|---|---|---|
| NetMedic → devices | UDP 161 | SNMP |
| devices → NetMedic | UDP 162, or the one that you choose | traps |
| devices → NetMedic | UDP 5514, or the one that you choose | log messages |
| devices → NetMedic | TCP 6514 for TLS, TCP 5514 without encryption, or the ones that you choose | log messages, only if you turn this on |
| devices → NetMedic | UDP 2055, or the one that you choose | reports about the traffic |
| NetMedic → Zabbix | TCP 443, or that of its address | reading, acknowledging, sending over the API |
| NetMedic → Zabbix server or proxy | TCP 10051 | only for sending to the trapper port |
| NetMedic → NetBox | TCP 443, or that of its address | |
| NetMedic → GLPI | TCP 443, or that of its address | |
| your browser → GLPI, and back to NetMedic | as usual | only for *Connect to GLPI*; GLPI itself never has to reach NetMedic |
| NetMedic → Zoho | TCP 443 to `accounts.` and `desk.` of your region | for example `accounts.zoho.com` and `desk.zoho.com` |

The container uses the network of the server, so nothing has to be published. No connection needs a change of `compose.yaml`, with one exception: **a port below 1024 for traps or log messages**. Either use a port such as 1162 or 5514 in NetMedic
and in the devices, or allow the container to use low ports:

```yaml
    cap_add: [NET_RAW, NET_ADMIN, NET_BIND_SERVICE]
```

In Portainer, change this in the stack (**Editor**; a stack from Git has to be detached from it first), then update it. Without Docker, `netmedic web` needs root or `CAP_NET_BIND_SERVICE` for that.

If the firewall of the server is on, open the port there as well, for example `ufw allow from 192.168.1.0/24 to any port 162 proto udp` for traps, and the same with 5514 for log messages. For those over TLS: `ufw allow from 192.168.1.0/24 to any port 6514 proto tcp`.

## What was tested, and what was not

| | Tested with |
|---|---|
| Zabbix | real servers 6.0, 7.0 and 7.4, and a simulated one |
| NetBox | real servers 4.0 and 4.7, and a simulated one |
| SNMP | the real agent and trap sender of Net-SNMP 5.9 on Linux, with every way of signing in and both encryptions in the table above, though not every combination of them; and simulated switches, a UPS and a NAS |
| Expired tokens, refused access, limits on requests, broken, empty and endless answers | the simulated servers of all four systems, and simulated SNMP devices |
| GLPI | **only a simulated server** with both APIs and the sign-in, made after the documentation and the public source of GLPI 10, 11 and 12. No real GLPI was used. |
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
| GLPI: "could change computers" | The profile of the user has more than the right to read. If you signed in as yourself, sign out of GLPI, and connect again as the user for NetMedic. |
| GLPI shows an error about the redirect URI | It has to be the same in GLPI and in NetMedic, letter by letter, with the port and without a `/` at the end. |
| GLPI: "this answer does not belong to an attempt of this browser" | You came back to another address of NetMedic than the one you began at, or it took longer than 10 minutes. Open NetMedic at **Address of NetMedic** and begin again. |
| GLPI: "no longer accepts the access" | A month without use, or the client was deleted. Press **Connect to GLPI** again. |
| GLPI: "the new API of GLPI is turned off" | Turn the API on at **Setup → General → API**. |
| GLPI: "no new API there (status 404)" | GLPI is older than 11: use the API token. Or the address is not that of GLPI, or a proxy in front of it does not let `/api.php/` through. |
| GLPI: "tells nothing without signing in (status 401)" | Nothing is wrong. Press **Connect to GLPI**; the version is known after that. |
| GLPI: "does not accept the access of NetMedic (status 401)" | Press **Connect to GLPI** again. If it stays, a proxy in front of GLPI may remove the header `Authorization`. |
| GLPI: "refuses its API to NetMedic (status 403)" | A proxy or a firewall in front of GLPI does not let the NetMedic server use `/api.php/`. |
| GLPI: "allow the scope" | Add the scope **api** to the OAuth client in GLPI, and connect again. |
| GLPI: "too many requests" (429), or status 500 and above | GLPI or a proxy in front of it has the trouble. NetMedic keeps its access and tries again by itself. |
| GLPI: "has no API of version 2 there" | A mistake of NetMedic 1.8.0, also with GLPI 11 and 12. Update to 1.8.1 and press **Connect to GLPI** again; the OAuth client stays. |
| GLPI: assets are missing | The user may not see their entity, or not the entities below it; or the settings limit what is read. |
| Zoho Desk: the one-time code is refused | It is older than the time that you chose, or was used once. Make a new one, and save right after. |
| Zoho Desk asks for a new code | The access was ended in Zoho, or somebody removed the client. |
| SNMP: no answer | The device does not allow the address of NetMedic, SNMP is off, a firewall blocks UDP 161, or with versions 1 and 2c the community is wrong: devices do not answer then. |
| SNMP: a wrong password for encryption looks like no answer | Many devices simply ignore such a message. Enter both passwords again. |
| A switch shows ports, but no VLANs or neighbours | The access may see only a part (*view*), or the device does not offer them. |
| Traps do not arrive | Look at the state in the settings, then at the firewall. `netmedic capture "udp port 162"` shows whether anything reaches the server. Then check whether the sender is in the list of devices. |
