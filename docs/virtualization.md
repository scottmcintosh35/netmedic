# Virtualization: Proxmox VE, Ceph and Proxmox Backup Server

New in 1.12.0. NetMedic reads your Proxmox clusters, Ceph and backup servers, shows them in one place, warns before something fails, and says what a failure means for your guests. "Guest" means a virtual machine or a container.

**NetMedic only reads.** It sends nothing but questions to Proxmox. It has no button and no code that starts, stops, moves, repairs or deletes anything there.

* [Connect a Proxmox VE cluster](#connect-a-proxmox-ve-cluster)
* [Connect a Proxmox Backup Server](#connect-a-proxmox-backup-server)
* [The rights that are needed](#the-rights-that-are-needed)
* [The pages](#the-pages)
* [Are my guests protected?](#are-my-guests-protected)
* [Incidents, messages and planned work](#incidents-messages-and-planned-work)
* [Guests and your list of devices](#guests-and-your-list-of-devices)
* [Capacity planning](#capacity-planning)
* [Reports, widgets and the map](#reports-widgets-and-the-map)
* [Settings](#settings)
* [Where it is stored, and backups of NetMedic](#where-it-is-stored-and-backups-of-netmedic)
* [Limits](#limits)
* [When something does not work](#when-something-does-not-work)

![All clusters on one page](virtualization.jpg)

*All pictures show example data: made-up clusters, names and addresses.*

## Connect a Proxmox VE cluster

Each cluster is a connection of its own, and so is each server without a cluster. Up to 50 are possible.

**In Proxmox VE**, in the browser:

1. **Datacenter → Permissions → Users → Add.** User name `netmedic`, realm *Proxmox VE authentication server*. Any long password: nobody signs in with it.
2. **Datacenter → Permissions → API Tokens → Add.** User `netmedic@pve`, token ID `monitoring`. Leave **Privilege Separation** on. **Copy the secret now**; it is shown only once.
3. **Datacenter → Permissions → Add → User Permission.** Path `/`, user `netmedic@pve`, role `PVEAuditor`, **Propagate** on.
4. **Datacenter → Permissions → Add → API Token Permission.** Path `/`, token `netmedic@pve!monitoring`, role `PVEAuditor`, **Propagate** on.

Steps 3 and 4 are both needed: a token never may more than its user. You can do the same on the command line of one node:

```sh
pveum user add netmedic@pve
pveum user token add netmedic@pve monitoring --privsep 1
pveum acl modify / --users netmedic@pve --roles PVEAuditor
pveum acl modify / --tokens 'netmedic@pve!monitoring' --roles PVEAuditor
```

**In NetMedic**: **Settings → Connections → Proxmox VE → Add a cluster.**

1. **Addresses**: one for each node, each in a line of its own, for example `https://192.0.2.11:8006`. If one does not answer, NetMedic uses the next one. With only one address, NetMedic is blind while that node is down.
2. **API token ID**: `netmedic@pve!monitoring`. **Secret**: what you have copied.
3. **Certificate of the authority**: Proxmox makes its own authority. Copy it from **Datacenter → a node → System → Certificates → pve-root-ca.pem**, or from the file `/etc/pve/pve-root-ca.pem`. Leave the field empty if your nodes have a certificate that computers accept anyway.
4. **Test Connection** says for each step whether it works: every address, the certificate, the token, and each right.
5. Turn on **Use this connection** and save. The first reading begins at once.

The name or address that you enter has to be in the certificate of the node. The certificates that Proxmox makes contain the name of the node and its address. **There is no switch to skip the check of the certificate.**

NetMedic needs no SSH, no root password and nothing installed on the nodes. The server of NetMedic must reach port 8006 of the nodes.

## Connect a Proxmox Backup Server

Each backup server is a connection of its own. One token can see all of its datastores and namespaces, or only some.

**In Proxmox Backup Server**:

1. **Configuration → Access Control → User Management → Add.** User `netmedic`, realm `pbs`.
2. **API Token → Add.** User `netmedic@pbs`, token name `monitoring`. **Copy the secret now.**
3. **Permissions → Add → User Permission.** Path `/`, user `netmedic@pbs`, role `Audit`, **Propagate** on.
4. **Permissions → Add → API Token Permission.** Path `/`, token `netmedic@pbs!monitoring`, role `Audit`, **Propagate** on.

Or on its command line:

```sh
proxmox-backup-manager user create netmedic@pbs
proxmox-backup-manager user generate-token netmedic@pbs monitoring
proxmox-backup-manager acl update / Audit --auth-id netmedic@pbs
proxmox-backup-manager acl update / Audit --auth-id 'netmedic@pbs!monitoring'
```

**In NetMedic**: **Settings → Connections → Proxmox Backup Server → Add a backup server.** The address looks like `https://backup.example.net:8007`. The rest is as above.

A backup server makes its own certificate without an authority. Paste the certificate itself under **Certificate of the authority**: it is in the file `/etc/proxmox-backup/proxy.pem`. It contains only the **name** of the server, not its address, so enter the name here, and make sure that the server of NetMedic can look it up. Or give the backup server a certificate of your own authority.

To show only one datastore, give the role `Audit` on `/datastore/NAME` instead of `/`, and on `/system` for the state of the server. Datastores can also be chosen in the form.

## The rights that are needed

| System | Role | Path | For |
|---|---|---|---|
| Proxmox VE | `PVEAuditor` | `/` with Propagate | everything on the pages |
| Proxmox Backup Server | `Audit` | `/` with Propagate | everything on the pages |

What single rights are for, if you want to make a role of your own in Proxmox VE:

| Right | Without it |
|---|---|
| `Sys.Audit` on `/` | no state of nodes, tasks, Ceph and High Availability. This one is required. |
| `VM.Audit` on `/vms` | no guests |
| `Datastore.Audit` on `/storage` | no storage |
| `VM.GuestAgent.Audit` on `/vms` | addresses inside of virtual machines stay unknown. The role contains it from Proxmox VE 9 on. Proxmox VE 8 asks for `VM.Monitor` instead, which may do more than read; NetMedic works without it. |

**Test Connection** and the Integration Health Center name each right that is missing, and what is not shown because of it. Never give the token more than these.

In NetMedic, adding and changing connections needs the permission *Set up connections*. The pages need *Technical details* and *Devices*, which technicians have. Policies of backups need *Set up connections* as well, and joining guests with devices needs *Manage the list of devices*. Whoever may only see other locations sees nothing of the virtualization of this one. Changes to the settings are in the access log.

## The pages

**Virtualization** in the menu appears as soon as a connection is on.

| Page | Shows |
|---|---|
| Overview | all clusters together: nodes, guests, load, storage, backups, warnings, what happened last |
| Clusters, Nodes | health, quorum, load, versions, disks, networks, failed tasks, curves. "If this node fails" says which guests would stop, and which of them High Availability would start again. |
| Virtual machines, LXC containers | a list to search, filter, sort and save as CSV. A guest has a page with addresses, disks, networks, snapshots, backups, High Availability, moves and curves. |
| High Availability | what it cares for, its manager, rules, moves in 30 days, and which of them nobody ordered |
| Storage, Ceph | how full, health, disks by node, placement groups, pools. Each warning of Ceph is explained in plain words, with what to look at. **What depends on it** shows what a failure would take along. |
| Backups, Backup protection | servers, datastores, jobs, and [whether each guest is protected](#are-my-guests-protected) |
| Tasks, Alerts | failed and running tasks; what is wrong now |
| Historical performance, Capacity planning | curves up to a year, and [when something will be full](#capacity-planning) |

* Filters, columns and the order of lists are remembered in the browser.
* Simple mode shows less, Advanced mode more.
* **Open in Proxmox** leads to the same part in Proxmox. You sign in there yourself.
* "Raw space" of Ceph counts all copies. "Really usable" is what is there for your data, estimated from the number of copies.
* Values that could not be read lately are marked as old. They are never replaced by a guess.

![Ceph, with each warning explained](ceph.jpg)

![Ceph, with each warning explained](ceph.jpg)

## Are my guests protected?

**Virtualization → Backup protection** puts every guest next to its backups on all backup servers.

![Which guest has a good backup](backup-protection.jpg)

![Which guest has a good backup](backup-protection.jpg)

| Status | Means |
|---|---|
| Protected | The last backup worked and is recent enough. If the policy asks for a verification, it is recent as well. |
| Overdue | The last good backup is older than the policy allows. |
| Failed | The last try failed. |
| Never backed up | No backup server knows a backup. |
| Verification failed | A backup is damaged. |
| Verification overdue | It was not verified for longer than the policy allows. |
| Excluded | The policy says that it needs no backup. |
| Unknown | The backup server cannot be read, or the match is not clear. |

> **A verified backup is not a tested restore.** Verification only says that the data is intact. Whether a guest starts again from its backup is only known after you have tried it.

**Policies** say how old a backup and its verification may be. *Critical*, *Standard production*, *Development*, *Test* and *Excluded* are there; their limits can be changed, and you can add your own. A guest gets its policy from a rule (tag, pool, name or cluster), or by hand on its page. Without either, it is *Standard production*.

**Which backup belongs to which guest.** Two clusters often use the same number for different guests. NetMedic therefore looks at which storage a cluster writes to, and at the name in the notes of the backup. If more than one guest fits, it does not guess: the backup is listed under **Not clear**, and you decide. Backups of guests that no longer exist are listed as orphaned.

It also names guests whose backup suddenly has another size or takes much longer, and tasks that do not come to an end.

## Incidents, messages and planned work

NetMedic watches clusters, nodes, Ceph, storage, backup servers and guests, and uses the [outages](outages.md) of 1.11.0 for them:

* A node fails: **one** incident and one message, not one for each guest. The page of the incident lists every guest: still down, started elsewhere by High Availability, runs again. It also says what it means for storage and backups, and which warnings came at the same time.
![One incident for a failed node](virtual-outage.jpg)

![One incident for a failed node](virtual-outage.jpg)

* A guest that High Availability has started elsewhere is recovered, the others stay part of the incident until they run.
* A guest stops, and nobody ordered it in Proxmox: an incident. By default this is watched for guests that start with their node or belong to High Availability; you can choose all or none.

**Planned is not failed.** Whoever stops, moves or shuts down a guest in Proxmox VE causes no incident, and neither does a node in maintenance mode. A shutdown from *inside* of a guest cannot be told apart from a crash, because Proxmox only sees that it is off.

**Warnings** come for load, storage and disks that fill up, disks that report a fault, guests that High Availability has given up on or that are stuck, a guest that is moved again and again, a manager of High Availability that does not report, guests without a good backup, and jobs that failed. Moves that nobody ordered, failed moves and the loss of quorum are told at once.

A test cluster that shall be shown but stay quiet: turn off **Open incidents for this cluster** in its settings.

## Guests and your list of devices

NetMedic never adds guests to the list of devices by itself. A guest or node is joined with a device that is there already, from GLPI, NetBox, Zabbix or entered by hand, if the hardware address, the address or the full name is the same. If more than one fits, nothing is joined: **Virtualization → Review** lists it, and you decide. There you can also add guests as devices.

* A guest that moves to another node stays the same guest, with its whole history.
* The same number in two clusters means two guests.
* A number that was used again after a guest was deleted is a new guest. NetMedic notices it by the identifier inside of its configuration.

## Capacity planning

For 7, 30, 90 days or a year: a straight line through the values of each day, and when it will reach your limit. It is **an estimate**, and the page says so. Without enough days, or if the values jump too much, it gives no date and says why.

* *If the largest node fails*: whether the memory of the others is enough for its guests, and how much to keep free.
* Guests that got much more than they use, and guests that use all they have.
* "Processor" is compared with the threads of the node, not with the number that was given to guests.

## Reports, widgets and the map

**Reports** has thirteen new ones: health of the clusters, nodes, virtual machines, containers, High Availability, Ceph, storage, backup compliance, failed backup and verification jobs, availability, capacity, a weekly summary and a monthly health report. All can be printed or saved as PDF, web page, text, CSV and JSON, and [sent regularly by email](outages.md#reports-also-by-email).

**Dashboards** has a template *Virtualization* and ten widgets. They also work on wallboards whose screens may show devices. A widget can be limited to one cluster by its name.

**Network map**: clusters, nodes, storage, Ceph and backup servers are on the map. **Guests** shows or hides all of them, and **Show its guests** those of one node. Guests with a problem are always shown.

## Settings

**Settings → Virtualization** has the limits of the warnings and how long values are kept.

| Setting | At first |
|---|---|
| Warn at: processor, memory, I/O delay of a node | 90 %, 92 %, 20 % |
| Warn at: storage, disk of Ceph | 85 %, 80 % |
| A guest is stuck in High Availability after | 15 minutes |
| Warn after unexpected moves in 24 hours | 3 |
| Keep values of each hour, of each day | 14 days, 730 days |
| Keep tasks | 90 days |

Each connection has its own: read the state every 2 minutes (Proxmox VE) or 5 minutes (Backup Server), the details every 30 or 20 minutes, ask the QEMU Guest Agent or not, which guests are watched.

**What NetMedic asks for.** A cluster of 12 nodes, 330 guests and 100 disks of Ceph is read in about one second. Details of guests are read in turns. Two rounds of one connection never overlap. After a failure NetMedic waits longer each time, up to an hour, and no connection holds up another one or the rest of NetMedic.

## Where it is stored, and backups of NetMedic

| File in the data folder | Contains |
|---|---|
| `pve-1.json`, `pbs-1.json` and so on | the settings of each connection; the secret of the token is encrypted |
| `terminal.key` | the key of the stored secrets, the same as for the logins of the Live Terminal. It is made when the first secret is stored. |
| `protection.json` | your policies and rules |
| `virtual.json` | the last number that was given to a connection |
| `virt.db` | what was read, its history, tasks and events |

A [backup of NetMedic](administrator-guide.md#backup-and-restore) contains the connections, the policies, which guest has which policy, and pairs that you decided by hand; with the history also `virt.db`. **Without a password, a backup contains no secrets**: after a restore on another server, enter them again, and turn the connections on. With a password they are inside of the encrypted file. The safety backup that NetMedic makes before each restore stays on the server; the secrets of clusters and backup servers are encrypted in it.

## Limits

* **It was tested with simulated clusters and backup servers, not with real ones.** The addresses, fields and rights of the interface were taken from the source code of Proxmox VE 8 and 9 and of Proxmox Backup Server 3 and 4. Start with a test cluster.
* Proxmox VE does not say who made a server, how warm it is, or how many packets its ports lose. NetMedic takes that from SNMP, GLPI and NetBox when the node is joined with a device.
* It does not say how fast a single pool of Ceph is, only Ceph as a whole.
* The health of Corosync is seen by the quorum and by which nodes are reached. Single links of Corosync are not reported.
* The tasks of a backup server do not name the namespace. If the same number is backed up in several namespaces, a failed task cannot be assigned to one of them for certain.
* Addresses inside of a virtual machine need the QEMU Guest Agent there.
* A shutdown from inside of a guest looks like a failure, see [above](#incidents-messages-and-planned-work).
* While a node does not answer, nobody knows for certain what its guests do. NetMedic counts those that should run as down.
* Dependencies that were entered by hand for a cluster or storage belong to the file `virt.db`. After a restore without the history on another server, check them.
* Clusters of other locations that report to this NetMedic are not shown here. Connect them directly.

## When something does not work

| The test says | Look at |
|---|---|
| does not answer | Is the port open for the server of NetMedic (8006, or 8007 for a backup server)? |
| something about the certificate | Paste the authority `pve-root-ca.pem`, for a backup server its `proxy.pem`. Is the name or address that you entered in the certificate? That of a backup server contains only its name. Is the clock right? |
| does not accept the API token | The ID has the form `user@realm!name`. Was the secret copied completely? Has the token or its user expired? |
| a right is missing | Was the role given to the user **and** to the token, with **Propagate** on? |
| the secret cannot be stored | The encryption is missing. The Docker image contains it; for the single file install the package `cryptography`. |
| guests have no addresses | Is the QEMU Guest Agent installed and turned on in the options of the guest? With Proxmox VE 8, see [the rights](#the-rights-that-are-needed). |
| another system answers at these addresses | The addresses belong to another cluster than before. What was read from the old one was deleted. |

**Settings → Connections → Integration Health Center** shows for each connection when it was read last and next, how long it took, how many records, the certificate, missing rights and the last errors. **Synchronize now** does not wait for the next time.
