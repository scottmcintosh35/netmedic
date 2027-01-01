# Dashboards

A dashboard puts what you want to see at a glance on one page. It shows what NetMedic has measured already: opening one starts no test and contacts nothing.
Everybody who can sign in may have dashboards of their own, and each widget shows only what the own account may see.

![The dashboard for network administrators](dashboard.jpg)

*The picture shows example data.*

* [Templates](#templates)
* [A dashboard of your own](#a-dashboard-of-your-own)
* [Filters](#filters)
* [Sharing](#sharing)
* [Export and import](#export-and-import)
* [All widgets](#all-widgets)
* [Good to know](#good-to-know)

## Templates

**Dashboards** in the menu lists seven that are ready to use:

| Template | For |
|---|---|
| Simple | Everybody: does the network work, what is known already, common tests, how to reach IT |
| Help Desk | Open incidents and tickets, affected locations, reported problems, device search, recoveries |
| Network Administrator | Health, switches, traffic, response time, packet loss, interfaces, SNMP traps, problems in Zabbix |
| Multi-Site | All locations: state, comparison, availability, outages, last reports |
| Management | Availability, incidents, average recovery time, reliability and trends, departments |
| Server Room | Important servers, network equipment, UPS batteries, temperatures, storage alerts |
| Virtualization | [Proxmox](virtualization.md): clusters, guests, High Availability, Ceph, storage, backups, forecast |
| Cisco Meraki | [Cisco Meraki](meraki.md): devices, internet uplinks, VPN, switch ports, access points |

A template cannot be changed. **Make it mine** makes a copy of it that you can. A widget of a connection that is not set up says so; remove it from your copy if you do not need it.

## A dashboard of your own

**Dashboards → New dashboard**, empty or from a template. Then **Change**:

| To | Do this |
|---|---|
| Add a widget | **Add a widget**, and choose from the list. It can be searched. |
| Move one | Drag it by its handle, or press the arrows in its corner. With the keyboard: go to the handle, then use the arrow keys. |
| Resize it | Drag its lower right corner, or press **+** and **−**. With the keyboard: hold **Shift** with the arrow keys. |
| Set it up | **Settings** at the widget: its own title, its width and height, filters, and options such as the kind of diagram. |
| Copy or remove it | The buttons at the widget. **Undo** brings it back. |
| Rename the dashboard | The field **Name** at the top. |

**Save** keeps the changes, **Cancel** throws them away. If somebody has changed the same dashboard elsewhere meanwhile, NetMedic says so instead of overwriting it.

The button with the three dots also offers:

| | |
|---|---|
| Open it first | It then opens instead of the home page, only for you. |
| Full screen | Without the menu. Press Esc to come back. |
| Copy it | A second one that you can change without touching the first. |
| Lock it | Protects it against changes by accident, until you unlock it. |
| Reset it | Back to how it was when it was made. |
| Delete it | For good. Save it as a file first if you may need it again. |

On a phone the widgets are below each other, in the order of the dashboard.

## Filters

**Filter** at the top applies to every widget that knows it: location, department, group of devices, severity and period. It is in the address of the page, so that a link shows the same. A widget can also have filters of its own, for example one device or one service; these come first.
How often the values are refreshed is a setting of the dashboard, from 15 seconds to only by hand. In a tab that nobody looks at, nothing is asked for; when you come back, it is brought up to date at once.

## Sharing

A shared dashboard is a **copy**, so that what others see does not change while you are still working on yours.

1. The button with the three dots, **Share it**: with everybody, or only with people who see technical details.
2. An administrator, or somebody with the permission **Share dashboards with others**, looks at it and approves it. Whoever has that permission shares at once.
3. Others find it under **Dashboards → Shared with you**. To renew the copy, share it again.

Whoever may approve can also change, lock or delete a shared dashboard. Everybody sees in it only what the own account shows. Widgets that it does not show are left out, and the page says how many.

## Export and import

**Save as a file** writes a dashboard as JSON: which widgets it has, where, and with what settings. It never contains what was measured. **Import a file** makes a new dashboard of it, also in another NetMedic.
Widgets that this version does not know are left out and named, and filters for devices or services that are not there are taken off.

## All widgets

| Section | Widgets |
|---|---|
| Overview | Overall network health, Network health score, Internet connectivity, Network availability |
| Incidents and warnings | Active incidents, Recent outages, Recent recoveries, Current warnings, Scheduled maintenance, Certificate expiration, Recently reported problems |
| Performance | Latency, Packet loss, Jitter, DNS performance, Application health, Network traffic, Bandwidth utilization, Interface performance |
| Locations | Location status, Multi-site comparison, Site availability, Affected locations, Last reports, Department summaries |
| Devices and ports | Device availability, Device inventory summary, Device search, SNMP switch health, Switch port utilization, UPS battery status, Device temperatures, Printer supplies, Free addresses, Telephones |
| Connected systems | Recent SNMP traps, Zabbix problems, NetBox discrepancies, Zoho Desk open tickets, Storage alerts |
| Virtualization | Clusters, Load of the nodes, Virtual machines and containers, Load of the clusters, High Availability, Ceph, Storage of clusters and backups, Backups of guests, Changes in the clusters, Capacity forecast |
| Cisco Meraki | Meraki devices, Internet uplinks, VPN connections, Switch ports, Wireless, Changes at Meraki |
| History | Network health calendar, Monthly uptime, Incident totals, Average recovery time, Service reliability |
| For everybody | Known interruptions, Common troubleshooting options, Recent diagnostic results, Contact IT, Submit a support ticket, Text |
| NetMedic itself | System resource usage, Last successful backup, Configuration changes |

**What a widget says when there is nothing to show.** "Nothing is watched yet" means that monitoring is off or covers nothing that fits. A connection that is off says so, and leads administrators to its settings.
A value that is old is marked as such. NetMedic never fills a gap with a guess.

## Good to know

* Up to 50 dashboards for each person and 40 widgets for each dashboard.
* The numbers are those of [monitoring](administrator-guide.md#how-availability-is-counted) and of the [reports](administrator-guide.md#reports), counted in the same way.
* To show dashboards on a television: [Wallboards](wallboards.md).
