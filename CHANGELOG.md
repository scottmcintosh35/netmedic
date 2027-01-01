# Changelog

## Unreleased

* **Settings → Connections → Log messages**: log messages can also be received encrypted over TLS, and over TCP without encryption. Both are off until an administrator turns them on, and UDP works as before. TLS needs a certificate that you paste; senders can be required to show one as well.

## 1.21.1

* **Monitoring → Traffic**: the graph stays empty where no report arrived, such as before the receiver was turned on. It showed 0 there, as if there had been no traffic. The page also says since when it has counted.
* Access points are marked in the list, with a note that a wireless network can hide many devices behind one.

## 1.21.0

* **Monitoring → Traffic** shows which devices use how much of the network, over time and by kind, such as web, shared files or email. Firewalls, routers and switches report it by themselves with NetFlow 5 or 9, IPFIX or sFlow 5. It is off until an administrator turns it on, and it needs one more open port (UDP 2055).
* The page of a device says with which addresses it was connected, and over which service. Only administrators see that, unless they allow it to others with a role of its own, and looking at it is written into the access log. It can be turned off.
* NetMedic never sees the content of a connection. The amounts are kept for 31 days and the connections for 7. They are in a file with a limit of its own, and not in the backups.

## 1.20.0

* **Cisco Meraki → Configuration**: NetMedic can keep copies of the configuration of firewalls, switches and wireless networks, and shows what was changed, line by line. It is off until an administrator turns it on, reads once a day, and never changes anything.
* The change log of Cisco Meraki is read every hour. It says who has changed what, and when.
* **What Changed?** and the page of an incident show changes of the configuration that were made before it.
* Copies are stored encrypted. Passwords and keys are left out: NetMedic only says that one was changed. Only administrators see the configuration, unless they allow it to others with a role of its own.

## 1.19.0

* **Monitoring → Logs**: NetMedic can receive the log messages (syslog) of switches, firewalls, access points and servers, and search all of them in one place by words, device, importance and time. It is off until an administrator turns it on.
* An incident shows the most important log messages of the affected devices, from 10 minutes before it to 10 minutes after it.
* Passwords that NetMedic recognizes in a message are replaced before it is stored. The file has a limit of its own and is not in the backups.

## 1.18.0

* **Devices → Phones** lists the telephones with their extension, switch port, VLAN and power, and shows which of them have a fault or missing details. The switch port comes from Cisco Meraki or from switches that are read with SNMP.
* Extensions are read from names such as "EXT. 2235", "x2235" or "Reception - 2235". Add rules of your own, correct an extension by hand, and mark shared ones.
* **Diagnose Phone** checks the inventory, the connection, the switch port, the power, the VLAN and the rest of the network, and says what to do next. What could not be checked is named and never counts as good.
* **Voice networks**: NetMedic measures the answer time and the lost pings of the phones in them, keeps them for 31 days, and warns when a phone is slow, loses packets or is missed. Several phones with the same trouble give one warning, with the switch that they share.
* A support report for the telephone provider, with a preview, and with addresses and names left out if you want. NetMedic sends nothing by itself.
* New reports: **Telephone directory and inventory**, **Telephone problems and gaps**, **Telephone availability and connection**. New widget: **Telephones**.
* NetMedic is not connected to the telephone system. Registrations, calls and their quality are shown as not known.

## 1.17.0

* **Devices → Addresses** shows how full each network is, which addresses are free, and who has the others. Write down which ones a DHCP server gives out or which are kept, and get a warning before a network is full. Nothing is changed on a router or DHCP server.
* Warranty: the dates of purchase and warranty and the supplier come from GLPI, if the user of NetMedic may read them. They are on the page of the device, in the column **Warranty until**, and in the new **Warranty and age report**. Prices are not taken over.
* Printers that are read with SNMP show their toner, ink, drums and paper. A warning tells when toner or ink runs low.
* New widgets: **Free addresses** and **Printer supplies**.

## 1.16.0

* Devices: **Save this view** keeps the search, the filters, the order and the columns under a name, and one click shows them again. The views stay in the browser.
* Devices: the tiles above the list open the devices that they count.
* Wazuh: the columns can be resized and fitted to their content.
* Wazuh: the same problem on several computers gives one notice with the number of computers, not one for each.

## 1.15.2

* The columns of the lists of devices, outages and changes, and of the lists for virtualization and Cisco Meraki can be resized: drag the line at the right of a heading, double-click it to fit the content, or use the arrow keys. **Fit to content** does it for all columns, **Reset the widths** goes back.
* **Compact rows** show each device in one line; point at a cell to read the rest. Widths and rows stay in the browser.
* Wazuh: the same problem on several computers is one row with the number of computers. All of them can be acknowledged or muted at once. **One row per computer** shows the earlier view.
* Wazuh: mute for 24 hours, 7 days, 30 days or until it gets worse. Muted problems now leave the **Active** view, which says how many are not shown.
* Wazuh: after the first refresh, only the half hours with new alerts are read, not all 24 hours.
* Wazuh: an alert that cannot be read no longer stops the refresh. It is left out, and the page says how many there were.
* The page of an outage left out the tree of what depends on what when it was the first page opened after a start.
* `Build-NetMedic.ps1` expected version 1.13.2 and stopped after building the image.

## 1.15.1

* Show local device names and addresses while slower status and integration details load. Reuse inventory results for up to 15 seconds and reduce repeated GLPI matching and sorting.
* Choose the initial map layout in one request, preserve saved positions and retry once after a temporary startup failure.
* Reduce repeated work when many Meraki clients share one port.

## 1.15.0

* Add optional Local Shell for full administrators over HTTPS. Open Bash in a separate container without creating a saved connection. Advanced users can make this their default in a fresh workspace.
* Add Quick SSH for known private devices, right-click paste and full-width terminals when the device panel is hidden.
* See [Local Shell setup and network access](LIVE-TERMINAL.md#local-shell-and-quick-ssh) before enabling the companion.

## 1.14.1

* Restore the Devices list when Meraki or unknown integration badges are present. Unrecognized device states display as unknown.
* Group matching VMware Guest API alerts across rules per agent and vulnerability alerts by affected software. Expand a group to review individual rules and ticket actions.
* Add exact agent and severity filters, sortable results, Windows event details, agent and vulnerability summaries, inventory links and Wazuh refresh progress.

## 1.14.0

* Optional [Wazuh integration](docs/wazuh.md) with a verified HTTPS indexer connection. Repeated alerts share one problem per agent, with count, rule level, time range, acknowledgment and a 24-hour mute.
* Search active, recurring, authentication and quiet problems. Optional agent and vulnerability views use separate read permissions.
* Review possible device and Proxmox guest matches, open a Zoho Desk draft and enable local high-severity notices. A failed search keeps the last successful alert snapshot.

## 1.13.2

* Wireless diagnostics use the leading client's own failure reasons for advice and show the overall reason separately. Equal counts no longer single out one client.
* Single failures and grouped results now share MAC search and minimum-count filters. The live view applies the threshold before limiting the display to 300 events.
* Unrecognized wireless failure steps appear as Unknown with the available event detail. Older records retain their original classification until refreshed.
* The report about failed wireless connections gives the same advice as the pages: about the leading client's own reason.
* The Early warnings page failed to load when there was a warning from measured Meraki values, such as one client that causes most of the failures.
* Charts in reports say when nothing happened in a period, and distinguish that from missing data.

## 1.13.1

The pages about Cisco Meraki now say what is wrong, why, and what to check. All data and settings stay as they are. The guide: [Cisco Meraki](docs/meraki.md).

### Corrected

* **The connection was called disconnected although data came in.** One kind of information that the key may not read, such as licenses, no longer counts as a failure of the whole connection.
* **HTML in alerts.** Texts of Cisco Meraki are shown without markup, and links only lead to its documentation.
* **Alerts that were over for months looked like open ones.**
* **The signal of wireless clients was empty** without a reason, and one client without a value could stop the others. A missing value is now explained, and never counted as weak. In the history of a client, the strength of the signal was shown as the distance to the noise.
* **The load of a port** added both directions. They are separate now, each with its peak.
* **Who is affected** at an access point opened the whole network.
* **"Many devices cannot connect"** was also said when a single device caused nearly all failures.
* A network without devices, or with devices that are not used, was counted as broken.
* Internal, public and other addresses of appliances were mixed up.
* The report about devices and firmware failed if the key may not read licenses.
* `Build-NetMedic.ps1` compared the version of the new image with an old one, and stopped.

### New

* **Failed wireless connections**: which client, access point, wireless network and reason, over up to 90 days, with filters that stay when you go back. If one client causes most of it, NetMedic says so. Each failing client has a page, also if nobody knows it.
* **Findings** for ports, access points and clients: what was recognized, measurements, causes, checks, how certain it is, and whether it gets worse. They are also on the pages and in the history of your devices, after guided tests, at outages, in Network Repair, tickets and reports.
* **Switch ports**: a link that fell back to a lower speed, is almost full, has errors or goes up and down; and both ends of the cable of an access point side by side.
* **Alerts** can be acknowledged and suppressed for a time, with notes and history. A pair of appliances whose spare is not in use can be marked as a known exception.
* **Synchronization**: how the connection is, what was read when, what the key may read, and a log.
* **Manufacturers of network cards** come from the lists of the IEEE that are part of NetMedic, for all devices. No hardware address is sent anywhere.
* **Names of clients** come from the best source, and the page says which. Possible assets of GLPI are shown with what speaks for them; nothing is joined by a guess.
* An overview whose parts can be chosen, and two reports: alerts, and failed wireless connections.

### Good to know

* NetMedic still only reads. It never blocks a client, changes a password or tests a cable.
* It reads more than before: errors of ports, failed connections and signals, in small portions. Three settings say how often; 0 turns one off.
* The first time, failed connections of one week are read.
* It was tested with a simulated Meraki. What your models and firmware really send, above all the signal, has to be seen with them. See [Limits](docs/meraki.md#limits).

## 1.13.0

NetMedic reads Cisco Meraki, finds everything with one search, and shows the known way from a device to the internet. All data and settings stay as they are. The guide, with the steps to make a key that can only read: [Cisco Meraki](docs/meraki.md).

### New

* **Cisco Meraki**: organizations, networks, security appliances with their spare, switches, switch ports, access points, clients, VLANs, VPN connections, internet uplinks, firmware, licenses and events. NetMedic only reads, and has no function that could change something there.
* **A picture of each switch** with its ports, for 8 to 48 ports, SFP ports and stacks: what is connected, turned off, faulty, gives power, or is an uplink or trunk. A port shows its settings, its clients, traffic, power, neighbors and history. A computer behind a desk phone is not shown as if it were plugged into the switch.
* **Port history**: where a device was connected before, and what happened at a port, also at *What Changed?*
* **Wireless**: how busy access points and channels are, and at which step devices fail to connect.
* **Incidents** for Meraki devices, internet uplinks and VPN connections, with dependencies; a failure of the internet is told apart from one inside. Early warnings with limits that you can change.
* **Meraki devices are joined with your devices** by serial number or hardware address, also through GLPI and NetBox. What is not certain waits for somebody.
* **Trace Connection** on the page of each device, on the map, at outages and in the search: each step with port, speed, VLAN, source and how certain it is. It works without Meraki as well.
* **The search** finds clients, ports, VLANs and virtual machines too, takes a hardware address in any form, and offers the next steps below each hit.
* **Integration Health Center**: how much of the API is used, and for each kind of information when it was read.
* A dashboard *Cisco Meraki* with six widgets, and four reports.

### Corrected

* The steps for building the image on Windows by hand saved an image with the tag of the version before.

### Good to know

* Cisco Meraki is off until an administrator connects it. Nothing is read before.
* The API of Meraki does not tell everything, for example how much power a switch could deliver. See [Limits](docs/meraki.md#limits).
* 1.12.1 cannot read a backup that contains Cisco Meraki. Make a backup before the update, for the way back.
* It was tested with a simulated Meraki, not with a real one.

## 1.12.1

Devices from GLPI now get the addresses that GLPI knows, also those that were imported before. All data and settings stay as they are; nothing has to be imported again. The guide: [Network addresses and repair](docs/network-repair.md).

### Corrected

* **Printers and other devices without an IP address.** With *Connect to GLPI*, only phones got the addresses at their network ports. A printer came with its hardware address and without its IP address, and no later synchronization filled it in. Now all kinds of equipment are looked up, and devices that are here already are completed. They keep their number, history, notes and connections.

### New

* **Network Address Synchronization** in the settings of GLPI replaces the setting for phones, which is taken over: which kinds of devices, what is read, what is filled in by itself.
* **Devices → GLPI → Network Repair** shows what is missing or contradicts, previews every repair, does many at once, says what was skipped and why, and undoes a whole batch.
* **Static networks**: in networks with fixed addresses that you name, an IP address may say which imported device a scan has found. It happens by itself only after your permission. *Static phones* works as before.
* **Network Information** on the page of a device: all addresses with interface, subnet, gateway, VLAN and switch port, each with its source; the primary address can be chosen, and the web address.
* **History of addresses** for each device, and a search for who had an address, at *What Changed?*
* More fields in **Which source counts more**: name, addresses, host name, VLAN and switch.
* *Connection health* shows for each kind of device how many addresses are known, and says so if GLPI lets the user read assets but not their network ports.

### Good to know

* An address from GLPI never makes a device *online*. Only an answer from the network does.
* GLPI tells the IP addresses of ports only with its older API. With *Connect to GLPI*, you also need the API token of the read-only user, as for the phones before.
* If you had turned the setting for phones on, the addresses of all kinds of devices are read from now on. The kinds can be chosen in the settings.
* NetMedic still changes nothing in GLPI.
* It was tested with a simulated GLPI. See [Limits](docs/network-repair.md#limits).

## 1.12.0

NetMedic now knows Proxmox VE clusters, Ceph and Proxmox Backup Server. It only reads there. All data and settings stay as they are. The guide, with the steps to make a token: [Virtualization](docs/virtualization.md).

### New

* **Several clusters, single servers and backup servers**, each with addresses for failover, an API token that is stored encrypted, its own authority, location and intervals. The test names every right that is missing. SSH is not needed.
* **Virtualization** in the menu: clusters, nodes, virtual machines, containers, High Availability, storage, Ceph, backups, tasks, alerts, curves and capacity planning, over all clusters or one.
* **One incident for a failed node.** It lists every guest: still down, started elsewhere by High Availability, runs again. It says what the failure means for storage and backups. Planned moves, shutdowns in Proxmox and maintenance are no incidents.
* **Warnings** for load, disks and storage that fill up, High Availability that gives up, is stuck or moves a guest again and again, and a cluster without quorum.
* **Ceph in plain words**: each warning with its meaning and what to look at. Raw space and really usable space are kept apart.
* **Backup protection**: which guest has a good and recent backup, by policies that you can change. A verified backup is not a tested restore, and the page says so.
* **Capacity planning**: when something will be full, whether the guests of the largest node fit elsewhere, and guests that got far too much or too little. Estimates are called estimates.
* **Thirteen reports**, also by email, **ten widgets** and a dashboard *Virtualization*. Guests are a layer of the network map that can be opened node by node.
* Guests are joined with devices from GLPI, NetBox and Zabbix, never made twice. What is not clear, you decide.

### Good to know

* Nothing new runs until you connect a cluster. The new file `virt.db` is made then; no other file is converted.
* No new package, port or right for the container is needed. The server of NetMedic has to reach port 8006 of the nodes and 8007 of the backup servers.
* A backup of NetMedic with a connection to Proxmox cannot be restored in 1.11.0 or earlier.
* It was tested with simulated clusters, not with real ones. See [Limits](docs/virtualization.md#limits).

## 1.11.0

NetMedic now finds what is behind several failures, and remembers what was changed in the network. All data and settings stay as they are. There is no version 1.10. The guide: [Outages](docs/outages.md).

### New

* **One outage for one cause.** If a switch fails, you get one outage about the switch with everything behind it, not one for each device. NetMedic says what is confirmed, what it only suspects, how sure it is, and why.
* **Dependencies** come from SNMP, NetBox, saved services and the network map. Administrators can add, change and turn off each. Redundant ways count, circles are refused.
* **Outages**: a page with search, filters, columns to choose, technicians, severity, tickets and export. Each outage has a tree, a course of events, steps to check, and a mark on the map. It can be taken apart, put together and opened again.
* **Fewer messages**: one for one cause, and one when everything works again. Unrelated failures always get their own. Unstable parts stay one outage. An escalation can tell others if nobody reacts; it is off at first.
* **History of changes**: addresses, ports, VLANs, firmware, locations, virtual machines, settings and more, with the value before and after and where it is known from. An outage shows what was changed before it.
* **Three reports**: outages, network changes, and the health of the infrastructure from month to month. **Any report can come by email** every day, week or month.
* **Integration Health Center** under Settings → Connections: duration, records, changes, access, certificate and the last synchronizations of each connection, and what helps if it does not work.
* Three widgets: outages and their causes, how fast outages are solved, and the latest changes.

### Good to know

* The search for a common cause is on after the update. Turn it off under **Settings → Outages and changes** if you want messages as before.
* The databases get new tables and keep their format. Going back to 1.9.2 needs only the version of the stack; it ignores the new tables. See [Upgrading](docs/administrator-guide.md#upgrading).
* No new package, port or right for the container is needed. Nothing new writes to another system.
* What does not work yet is listed under [Limits](docs/outages.md#limits). Above all: there is no connection to the Meraki dashboard, only SNMP.

## 1.9.2

A maintenance release: safer, clearer, and easier to set up. All data and settings stay as they are.

### New

* **SSH setup** in the Live Terminal. It shows what is ready for SSH and what is missing, explains why SSH needs HTTPS, writes the texts that turn on HTTPS with Caddy, and trusts the proxy with one button. It works over HTTP. See [HTTPS](docs/administrator-guide.md#https).
* [compose.https.yaml](compose.https.yaml), a second small stack for HTTPS, and [Caddyfile.example](Caddyfile.example).
* Any page that needs longer than a moment now says that it is loading.

### Safer

* When NetMedic cannot read the routes of the server, it refuses SSH. Before, it did so only when it could not read the addresses.
* In a container with several Docker networks, the address of the host in each of them is refused for SSH.
* Ten SSH sessions opened at the same moment could exceed the limit of eight for one person.
* Over HTTPS the session cookie is only for this one address and never sent without encryption.

### Corrected

* HTTPS through a proxy was not recognized for a browser on the server itself.
* Signing in over HTTP failed after somebody had used HTTPS on the same server in the same browser.
* Addresses, dates and buttons in tables are no longer broken in the middle. The many tabs of the settings and of a device fit into one line, and are a list on a phone. The bar for saving takes less room there, and the page of a device shows the usual actions first.
* "Did not answer just now" no longer has a green check mark.
* "What Changed?" has the same name everywhere, and the path above the page no longer says the same name twice.
* Messages about SSH say what to do next.

### Good to know

* Going back to 1.9.1 needs only the version of the stack. The [guide](docs/administrator-guide.md#upgrading) now also says how to copy the whole data volume and bring it back.

## 1.9.1

The Live Terminal is now a complete workspace. It is still off until an administrator turns it on, and SSH still needs HTTPS. Setup: [Live Terminal](LIVE-TERMINAL.md).

### New

* **A real terminal** with all colors and interactive programs (xterm.js, included, nothing is loaded from elsewhere). Tabs with names, halves next to each other and below each other, borders to drag, full screen, size of the text, five color themes, search, copy, paste, clear and download.
* **The device next to the terminal**: addresses, manufacturer, model, who it is assigned to, location, monitoring, notes and the latest diagnostics. A note that is not saved yet is not lost.
* **SSH connections** are made in the browser: folders, favorites, recently used, a test, time limits, and who may use them. Logins are stored encrypted, and NetMedic can make the keys. Administrators see all open sessions and can end them.
* **Guided diagnostics** show their output while they run, explain the result and say what to do next. Stop, restart, repeat, presets of your own, TXT and PDF, and attaching the result to a Zoho Desk ticket that exists already.
* **On the page of a device**: Terminal, Ping, Traceroute, Web interface, Monitoring, GLPI, Diagnostics and Create a ticket, also while the Live Terminal is off (without Terminal).

### Corrected

* The size of the terminal is passed on to the device.
* A slow session no longer holds up the others.
* A session is not lost by loading the page again or by a short interruption, and none stays behind when its page is gone.

### Good to know

* The profiles of 1.9.0 in a folder of the server still work.
* Backups now also hold connections, presets and, if you ask for passwords, the encrypted logins. A backup with them cannot be restored in 1.9.0; one without them can.
* Going back to 1.9.0 needs only the version of the stack. It leaves the new files alone.

## 1.9.0

* Optional Live Terminal, device shortcuts, guided checks and private Zoho Desk attachments.
* SSH profiles require an administrator, HTTPS, a pinned host key and an encrypted identity. See [setup](LIVE-TERMINAL.md).


## 1.8.5

* Preview and select static VoIP phone matches across pages. Review and undo batches in Changes.
* Optionally trust one private voice subnet for future discoveries after review. See [phone setup](PHONE-SETUP.md).

## 1.8.4

* Imported GLPI phones can be matched to a new discovery from Confirmed matches.
* Optional phone address lookup supplements OAuth with read-only legacy port data. IP-only matches require review.
* See [phone setup](PHONE-SETUP.md) for deployment and rollback.

## 1.8.3

Importing from GLPI works while everything else goes on. The files keep their format, and you can go back to 1.8.2.

### Corrected

* **The import from GLPI** stopped again and again with "Something has changed in the meantime. Look at the numbers again." One sign was made of all assets together, and any change made it worthless: a scan that found a device, an address that changed, or a synchronization.
  Now each asset has a sign of its own. It is compared right before the asset is entered; what has changed is skipped, with the reason, and all others are imported.
* **An import and a synchronization** can no longer decide about the same asset at the same time. A machine that a scan has found since the last synchronization does not get a second entry.
* **A scan** could stop with an error if an import entered the same machine at the same moment.
* **Twice in GLPI**: when several assets are the same machine, only one of them becomes a device, also if somebody has marked all of them.
* An asset whose device is ignored in NetMedic is no longer offered.

### Added

* **[The preview](docs/connections.md#import-assets)** lists all devices, and each can be left out. **Refresh preview** keeps the choice. The button for confirming is at the top, at the bottom, and in a bar that stays in sight and says how many are selected.
* **Progress** of an import, which goes on when somebody leaves the page, and a **summary**: imported, matched already, skipped, duplicates and failed, with the reasons.
* **Only devices with network information**, for one import or as a setting.

### Changed

* **A device under New that clearly belongs to an asset becomes a known one by itself**, if the settings say that missing GLPI devices are imported. Until now this waited as well if *Preview changes before importing* was on, which is the default. It can be undone, and what was undone stays so.

## 1.8.2

Assets of GLPI become devices without a scan. The files keep their format, and you can go back to 1.8.1, see [Upgrading](docs/administrator-guide.md#upgrading).

### Added

* **[Import from GLPI](docs/connections.md#import-assets)** at *Devices → GLPI → Import*: choose categories (computers, servers, laptops, printers, switches, routers, firewalls, access points, phones, other equipment), see the preview, import. An imported device is neither watched nor scanned because of that.
  Whatever is unclear, twice in GLPI, or was removed here before waits for a decision.
* **Reconciliation**: for each category how many assets GLPI has, how many are imported, matched, missing, to review, twice, in conflict, without network information or never discovered, and why some were skipped. It also explains why GLPI counts more assets than NetMedic uses: trash, templates, and what the settings leave out.
* **A later scan** that finds an imported device joins both, if it clearly is the same one. This can be turned off.
* **Undo** for a whole import and for each joining. A device that somebody has worked with since then, or that was seen, stays.
* **Hardware addresses of all assets** with the new API of GLPI (from version 2.2): NetMedic asks for the network ports with GraphQL. The OAuth client needs the scope `graphql` for it: tick it at the existing client, and press **Connect to GLPI** again. Without it everything works as before.
* **IP addresses** with the new API (from version 2.3) for assets with a GLPI agent; on request also from the inventories of the agents.
* **Version of the new API**: a setting chooses between 2 and 3, and *Test Connection* says which ones GLPI offers.
* **States** for devices: *Never seen*, *Inventory only* and *Awaiting network discovery*, besides Online and Offline.
* **Columns** in the list of devices: 14 to choose from, each can be sorted, with a link to the asset in GLPI. The choice stays in the browser.
* **Look for it now** on the page of a device that was never seen.
* Up to 10,000 devices instead of 5,000.

### Changed

* *Put found devices into the list of devices* is now a choice with three steps. Whoever had it turned on keeps what they had.
* A device that was never seen is called *Never seen* instead of *Not known*.

## 1.8.1

Corrections. Nothing has to be converted: files, settings and backups keep the format of 1.8.0, and you can go back to it at any time.

### Corrected

* **Connect to GLPI** did not work: after signing in, NetMedic said that GLPI "has no API of version 2 there; that needs GLPI 11 or newer". It asked for the version at an address that GLPI 11 and 12 do not have, without the access it had just got, and took the answer 401 for a missing API.
  Now it asks at the right address, and sends the access with it. The OAuth client in GLPI, its client ID and its secret stay as they are: press **Connect to GLPI** again. The way with an API token was not affected.
* **GLPI 12**: NetMedic looks which versions of the API are offered. It takes version 2 if it is there, as in GLPI 11 and 12, and otherwise version 3. What it reads is the same in both.
* **Errors of GLPI** each have their own words: not signed in (401), not allowed, turned off or without the scope `api` (403), not there (404), too many requests (429), and trouble in GLPI itself (500 and above). Only 404 means that the API is missing.
* *Test Connection* without an access says so if GLPI wants a sign-in before it tells its version.
* **Ending the server**: a signal to end that came while a request was just being taken could get lost, and a container was then ended the hard way after 10 seconds.
* The page for signing in shows your own name and logo from the first moment.

## 1.8.0

A new look, dashboards, wallboards, a network map, reports, a status page, and GLPI. What is new is optional; nothing is shared or public until somebody does it. Files and settings of 1.7.1 go on without a step in between, and you can go back, see
[Upgrading](docs/administrator-guide.md#upgrading).

### Added

* **A new look** for every page: a menu at the side, a search at the top, clearer colors, light and dark, from a phone to a television. Everything can be done with the keyboard, and nothing is said by color alone.
* **Technician mode**, between Simple and Advanced: open incidents, known outages, reported problems, tickets and devices on one page. A mode only changes what is shown, never what an account may do.
* **Simple mode** starts with twelve common problems, and says before a test whether the problem is known already.
* **[Dashboards](docs/dashboards.md)** from 51 widgets, with six templates. Drag them, change their size, filter by location, department, kind and period, share them, export and import them.
* **[Wallboards](docs/wallboards.md)** for televisions: several dashboards in turn, a banner and a sound for incidents, night mode. A screen is connected with a code that is good for 10 minutes, can only read, and can be disconnected at any time. There is no password or key in its address.
* **[Network map](docs/network-map.md)** from the neighbors that switches report, their address tables, NetBox, and what you enter. Each line says how it is known. It shows what lies behind a device, and can be saved as SVG and PNG.
* **[Service status page](docs/status-page.md)** in plain words, with announcements and planned maintenance. Private until you open it, then for everybody who can sign in, or for everybody. Internal addresses are refused in it.
* **Search** on every page with Ctrl+K: devices, incidents, tickets, problems in Zabbix, places, services, tools and help, limited to what the account may see.
* **[Reports](docs/administrator-guide.md#reports)**: eleven kinds with summary, findings, recommended actions, and how complete the data is. For printing and PDF, as text, CSV and JSON, without private details if you want.
* **[Branding](docs/branding.md)**: name, logos, color, how to reach IT, lines for reports. A color that would be hard to read is made darker or lighter.
* **The page of a device** has twelve tabs, from performance to history, notes with name and time, and everything you can do with it at the top.
* **Notifications**: what belongs together is one entry with its first cause. Entries can be put off, and everybody chooses what the bell counts.
* **Permissions** for sharing dashboards, wallboards, the map, the status page and branding, for own roles.
* **Backups** contain all of this, and warn before a status page would become public.
* The list of devices takes up to 5,000 entries instead of 2,000. Numbers are in [How large it can get](docs/administrator-guide.md#how-large-it-can-get).
* **GLPI** 9.5 and newer: NetMedic knows which device is which asset, who uses it, its model, serial number, operating system, memory and more. Optional, off until an administrator turns it on, and it only reads. See [GLPI](docs/connections.md#glpi).
  * **Connect to GLPI** for GLPI 11: you sign in at GLPI, and NetMedic gets an access that it renews by itself (OAuth 2.0 with PKCE). NetMedic never sees a password of GLPI. The redirect URI that GLPI needs is in the settings, to be copied. Older versions work with an API token.
  * NetMedic refuses a GLPI user who could change assets.
  * **Reconcile with GLPI** on the page of devices and after a scan: confirmed and possible matches, missing information, conflicts, devices that GLPI does not know, assets that nobody has seen lately. Both sides next to each other, a preview before anything is changed, and a way back for each value.
  * Devices are joined by themselves only if the hardware address, the serial number or the exact name belongs to one machine alone, never because of an IP address or a similar name.
  * What somebody entered by hand always counts most. For all else you choose, field by field, whether GLPI, NetBox, Zabbix or the device itself counts more.
  * The page of a device shows each value with its source and when it was read, and badges for GLPI, NetBox, Zabbix, SNMP and tickets.
  * Who uses a device is shown only to people with the new permission for it, and can be left out altogether.
* **NetBox**: kinds of devices, such as workstations, that are not reported as missing there.

### Changed

* Reports have a page of their own in the menu, and dashboards and the map too. Every address of 1.7.1 still works.
* What is new is stored in a file of its own, `dash.db`.

### Corrected

* **Steps that were not tested** were missing in the technical result: "skipped, because names do not resolve" was in the page, but outside of what can be seen. This was so since 1.3.0.
* A command that was stopped in its first moment could run on for 12 seconds, or show an error of Python.

## 1.7.1

Corrections, and quicker pages with many devices and a long history. Nothing has to be converted: files, settings and backups keep the format of 1.7.0, and you can go back to it at any time.

### Corrected

* **An outage that was none.** When the server itself could not test, because its network was off or a sandbox forbids what a test needs, monitoring recorded an outage of the router or the internet. Now it records nothing for that time and says why.
* **Servers that hide their network settings** (Netlink), such as some containers and services with restrictions: guided tests did not start, "no route" was reported although there was one, and pages ended without an answer. Now everything that does not need these settings works, and the rest says what is missing. See
  [Restricted servers](docs/administrator-guide.md#restricted-servers).
* **SNMP settings** were stored and then answered with an error. Now they are checked first, and only stored when they can be used.
* **Locations** without a report were still "Online" for up to five minutes, and after a restart of the main NetMedic all of them were "Offline" for a moment. There are now seven states, the same on every page: online, degraded, delayed reporting, offline, unknown, monitoring disabled, maintenance. When a location
  counts as late is a setting.
* **Availability** is counted in one place for all pages and reports, so they agree. Today is part of the last 30 days of a location; an outage over midnight counts once; what nobody watched counts neither as good nor as bad, and is shown; an outage that goes on after maintenance counts from its end; days are counted again after a change of the time zone.
* **Maintenance** can be chosen for a location.
* **Slow and broken answers of other systems.** A server that sends its answer one byte at a time could keep a connection, a webhook, a sign-in or a location report busy for hours. Every exchange now has an end.
* **Zoho Desk**: an answer that could not be understood counted as "no tickets yet", so that a second ticket was possible after a broken connection.
* A test that was deleted at the moment it ended could come back after a restart.
* The setup assistant lost a click on "Continue" that came before the step was loaded, on a slow connection.

### Quicker

* Every answer waited 40 milliseconds for nothing.
* Monitoring, calendar, locations, system health and early warnings read only what they need. Numbers are in [How large it can get](docs/administrator-guide.md#how-large-it-can-get).
* With many watched devices that do not answer, all are still tested in time, and NetMedic ends at once instead of after some seconds.

## 1.7.0

NetMedic works together with Zabbix, NetBox and Zoho Desk, and shows the ports and the health of devices over SNMP. All of it is optional, off until an administrator turns it on, and only reads until more is allowed.
See the new guide [Connections](docs/connections.md).

### Added

* **Ports and health.** A picture of a switch with one square for each port: connected, free, warning, fault, uplink. With speed, traffic, use, errors, VLAN, power and what is connected, and a history for up to 90 days. Uptime, processor, memory,
  temperature, fans, power supplies, and the batteries of UPSs. Important uplinks are watched like services. Standard objects, and profiles for Cisco, Meraki, Ubiquiti, APC, Eaton, Dell and Synology.
* **SNMP version 3**, signed and encrypted, with saved access that is never shown again; also for `netmedic snmp`.
* **SNMP traps**: a receiver with filters, a searchable list, and plain words for common messages.
* **Zabbix** 6.0 and newer: problems with explanations, the way from a problem to a test, import of hosts with a preview. If allowed: acknowledging, and sending measurements to Zabbix, with a template.
* **NetBox** 4.0 and newer: inventory, import with a preview, and a list of differences, undocumented devices, outdated entries and address conflicts. If allowed, with a token of its own: corrections, one at a time, never deleting.
* **Zoho Desk**: tickets from results, incidents, devices and problems, read before they are sent, without passwords and internal addresses. Their state in NetMedic, private notes, and if you want a note on recovery and automatic tickets with limits.
* **One page for each device** with inventory, monitoring, ports, incidents, tickets, traps and tests; incidents show the same from their side.
* Four new **permissions**, a list of every change in another system, and new words and topics in the help.

### Changed

* Backups contain the connections; their tokens only in an encrypted backup with passwords. 1.6.0 cannot restore a backup with connections. See [Upgrading](docs/administrator-guide.md#upgrading) before going back.
* `compose.yaml` names the one permission that receiving traps on port 162 needs. It is not turned on.

## 1.6.0

People can sign in with the account that they already have, and you decide more precisely who may do what. All of it is off until an administrator turns it on; accounts and the main password
work as before. See [Upgrading](docs/administrator-guide.md#upgrading).

### Added

* **Active Directory and LDAP.** People use their name and password of the directory, and their groups decide the role, including groups in groups. Several servers, only over checked and encrypted connections, and a test that explains
  each step. Whoever is disabled or loses the group is signed out within minutes. Passwords are neither stored nor logged.
* **Single sign-on** with OpenID Connect: Microsoft Entra ID, Keycloak, Authentik and others.
* **A second step** with an authenticator app for accounts of NetMedic, with a QR code, recovery codes, and a rule for whom it is a must.
* **Own roles** beside the three that exist, and accounts that are limited to certain **locations**.
* **Accounts** can be blocked, end on a date, and have to choose a new password. Everybody can change their own password.
* **Sessions**: who is signed in, from where, and a button to end it. Everybody sees their own.
* **Rules** for the length of passwords and sessions, for wrong tries, and for trusted proxies.
* **Access log**: who signed in, who was refused and why, who changed what. With search and export.

### Changed

* **Settings → Accounts** is now **Accounts and access**, and **This browser** is now **You**.
* Backups contain the own roles and ways to sign in. 1.5.0 cannot restore a backup made by 1.6.0; older backups can be restored in 1.6.0.
* In 1.5.0 and earlier, accounts with a limit, an own role or a second step do not work, so that nobody gets in without them.

## 1.5.0

NetMedic now looks after several locations, keeps a list of your devices, warns before some things fail, and can be backed up and restored. All of it is
optional; what contacts others or sends something is off until an administrator turns it on. See [Upgrading](docs/administrator-guide.md#upgrading).

### Added

* **Incidents.** A confirmed outage opens one by itself, together with everything that failed because of it. Technicians acknowledge it, add notes and enter the
  solution. With a search, a mark for recurring ones, and a printable report.
* **Early warnings**: certificates 30, 14, 7, 3 and 1 day before they expire; delay, packet loss and name lookup that get worse from day to day; network connections that
  became slower or have errors; interruptions that come back; differences from the baseline. Each says whether it was read or observed, and marks estimates as such.
* **A speed test at intervals**, if you want it, with a file and an amount of data that you choose.
* **Devices**: a list with categories, locations, notes, maintenance history, and when each was first and last seen. By hand, as CSV, or from a scan of the networks that you
  allow. Important ones are watched, with the hours in which they are expected to be on.
* **Several locations**: other installations report to a main one, signed and once a minute. Their states, scores and values stand side by side, with
  whether an outage affects one location or several, and which values are old.
* **Notifications** in one list, with filters, a bell, read and acknowledged marks. **Quiet hours**, and a **daily or weekly summary**.
* **Calendar**: a color and a sign for each day, with the uptime and downtime of the month, and what happened on each day.
* **Backup and restore**: by hand or by schedule, without passwords or encrypted, with a check, a preview of what would change, and a safety backup first.
* **Setup assistant** for a new installation, and **System Health** for NetMedic itself.
* The webhook format JSON has new events: `warning`, `unknown device`, `unexpected`, `summary`, and `location` for events of other locations.

### Corrected

* The first test after an outage no longer counts as a poor connection. The line comes back in the middle of it, so it loses packets.
* "null" no longer appears under the size of the history in the settings.
* On a phone, no tab is cut off.

### Changed

* The history file has a new format. It is converted at the first start, after a copy was made. 1.4.0 cannot read it, and leaves it untouched.
* The Docker image contains the Python package `cryptography` for encrypted backups and is about 116 MB instead of 78 MB. The single file still needs only Python; encrypted
  backups need the package on the server.

## 1.4.0

NetMedic can now watch the network by itself, remember what happened, and tell you. All of it is optional: until an administrator
turns monitoring on, nothing is tested in the background and nothing is recorded.

### Added

* **Monitoring** of the router, the internet, name lookup and the saved services, every 30 seconds to 15 minutes. The history is
  kept in a small SQLite file and survives restarts and updates.
* **A page for everybody** that says in one sentence whether the network works, with uptime, number and length of the interruptions, and a
  **timeline** that shows when each problem began and ended. Periods: 1 hour, 24 hours, 7, 30 and 90 days.
* **Graphs** of delay, packet loss, jitter, DNS response time and availability, each with a table of its values.
* **Known good baselines**: save how the network looks while it works. **What Changed?** compares it with the network of now, and explains
  every difference in plain English, the most important first. In a terminal: `netmedic diff --explain`.
* **Messages** by email or webhook (Slack, Mattermost, Google Chat, Discord, Teams, ntfy, or JSON with a signature) when something fails and when
  it works again. One cause makes one message; unstable connections are held back; **maintenance windows** keep planned work quiet.
* **Weekly and monthly health reports**, in the browser, as a file, or by email.
* **Settings** for all of it: what is watched, when something counts as down, how long the history is kept, and how large it may become.
* `netmedic history` prints uptime, interruptions and reports in a terminal.
* Tests in a real browser: every page at five widths, in both modes, light and dark.

### Corrected

* A router that was just switched off is no longer mistaken for one that only ignores ping. The system's address table still lists it
  for up to a minute, so `doctor`, the guided tests and `monitor` now ask for the router itself.
* A printer that does not answer is recognized in about 3 seconds instead of 12, because its ports are tested at the same time.
* On the home page nothing moves any more just when you are about to press something.

## 1.3.0

A new browser interface for people who are not network engineers, and more careful diagnoses. The command line keeps
every command, option and exit code. See [Upgrading](docs/administrator-guide.md#upgrading).

### Added

* **Simple mode**, the start for new visitors: choose a problem, watch the test, read the answer. **Advanced mode** keeps
  every tool. Both are one click apart, and the browser remembers the choice.
* **Ten guided tests** for common problems, and one more card that prepares a report for IT. In a terminal: `netmedic solve`.
* **Results in plain English**: what is wrong, what it means, what you can do, when to contact IT. Technical details stay one click away.
* **Live progress** with real steps, elapsed time and Cancel. A test goes on when the page is closed.
* **A diagram** of the way to the destination, with the failing part marked.
* **Health score** from 0 to 100. Every deduction is explained, and the thresholds can be changed.
* **Saved services** that people test by name, without seeing the address.
* **Reports** for the reader or for a technician: copy, text, JSON, web page, print or PDF, with a preview and private details hidden.
* **Accounts** with three levels: standard user, technician, administrator. The server checks every request.
* **Settings** in the browser: DNS policy, offline mode, thresholds, privacy, how long runs are kept.
* **Help** with search, a glossary of network words, and explanations next to them. It works without the internet.
* Runs are kept across a restart.
* `--json` has new keys: `status`, `status_text`, `confidence`, `headline`, `findings` with stable codes, and more. The old keys are unchanged.

### Corrected

* `check` tests the page that you entered. It used to drop the path and the query and test the start page.
* Status codes are judged in one place for `check`, `monitor`, `doctor` and the guided tests. A missing page or a refused one is no longer "OK";
  a page that asks you to sign in is.
* Warnings are visible in the browser as "Attention Needed". They used to look like a success, because the exit code is 0.
* A name that exists but has no address is no longer a working DNS answer.
* A failed `check` no longer asks 1.1.1.1 by itself. Internal names stay inside unless a technician asks for a comparison.
* Every address of a destination is tested. One dead address behind a working one is now found.
* The home page follows changes of gateway, DNS servers and interfaces without a reload, and keeps the interface you picked.
* A test that could not finish is "Incomplete" and says what is missing. It is no longer shown as healthy.
* Passwords, tokens and sensitive parts of web addresses are removed before a run is shown, stored, logged or reported.
* `monitor` no longer reports an interruption when the router merely ignores ping.

### Changed

* `check URL` ends with exit code 1 when that page is missing (404 or 410) or the server reports an error (5xx).
* `check` accepts a web address with a path, and shows it without its secrets.

## 1.2.0

* Descriptions, examples and a sample result for every tool; favorites.

## 1.1.0

The first published version: the command line toolkit, the browser interface, the container image and the Portainer stack.
