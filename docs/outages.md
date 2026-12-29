# Outages, dependencies and the history of changes

New in 1.11.0. If a switch fails, everything behind it stops answering as well. NetMedic makes one outage of that, says what is behind it and how sure it is, and shows what was changed before.

* [How the cause is found](#how-the-cause-is-found)
* [Dependencies](#dependencies)
* [The page Outages](#the-page-outages)
* [Work with an outage](#work-with-an-outage)
* [Messages: what is held back, and what never is](#messages-what-is-held-back-and-what-never-is)
* [History of changes](#history-of-changes)
* [Reports, also by email](#reports-also-by-email)
* [Settings](#settings)
* [Limits](#limits)

## How the cause is found

1. The monitoring tests each part by itself, as before. That never changes, whatever is grouped.
2. When several parts are down, NetMedic looks at what they depend on, and which device explains them all.
3. If nobody watches this device, NetMedic tests it once now and then. It only asks whether it answers.
4. **Confirmed** means that NetMedic has tested the cause itself and it did not answer. Everything else is **suspected**, with a confidence in percent and the evidence for and against.

A device that has two ways to the network counts as affected only when both are gone. A correlation is no proof: the page says what speaks for a cause, and you decide.

## Dependencies

**Outages → Dependencies.** NetMedic reads them from what it knows already:

| From | What |
|---|---|
| SNMP | Which device is at which port of a switch, neighbors (LLDP and CDP), access points and phones behind them |
| [Proxmox VE](virtualization.md) | On which node a guest runs now, which storage its disks are on, which nodes and disks belong to Ceph. A guest that moves is moved here as well. |
| NetBox | Cables, and on which computer a virtual machine runs |
| Zabbix, GLPI | Which device it is, its location and department. Not what it is connected to |
| The [network map](network-map.md) | Connections entered by hand |
| Saved services | The server on which a service runs |

**Power and storage are only known from entries by hand**, such as which UPS feeds which switch.

Administrators (permission *Edit the network map*) can add a dependency, change one, or press **This is wrong** to turn off one that was found. What is entered by hand counts more than what was found, and survives every synchronization.

* **How**: network, power, host, service and so on. A UPS and a switch can both be entered for the same device.
* **If there are several**: *all* means that it stops when this one fails. *One of several is enough* is for redundant ways.
* A circle is refused. A UPS that is reached through the switch it feeds is none: to have power and to be reached are two things.
* If such a UPS and its switch are both silent, NetMedic looks at what else the UPS feeds. Only if that is silent too does it suspect the UPS, and it says why it cannot be certain.
* The page of a single part shows what it depends on, what would stop with it, and its single points of failure.

## The page Outages

What is going on now, what was over in the last seven days, everything, and what was planned. It can be searched, sorted and filtered by severity, technician, location, department, kind of device and time. Choose the columns under **Columns**. The browser remembers filters and columns. **Export CSV** gives what the filters show.

The figures at the top: outages now, parts affected, and the average time until an outage was noticed, acknowledged and over.

## Work with an outage

* **Acknowledge**, **Assign to me** or somebody else, change how bad it is, write notes, enter the solution, open it again.
* **Investigate it** opens the device behind it. **Guided diagnostics** tests it. **Terminal** opens the [Live Terminal](../LIVE-TERMINAL.md), if it is on and you may use it. **Show on the map** marks the cause and the connections that are cut.
* A ticket in Zoho Desk can be created, or an existing one linked.
* **Something does not belong together?** takes parts out, or puts the outage into another one. NetMedic does not undo what somebody did by hand.
* **Course** lists what happened: failures, messages, what people did, changes in the network, recovery.
* **Show changes before this outage** lists changes of the last 15 minutes, hour, 6 or 24 hours, or a time of your own. Changes at the cause come first. A change shortly before an outage is a hint, not a cause.

## Messages: what is held back, and what never is

* One cause gives one message, which lists what else is affected, and one message when all of it works again.
* A failure that does not depend on the cause **always** gets its own message.
* If the cause is only suspected and the confidence is below your limit, nothing is grouped.
* What is still down some minutes after its cause works again becomes an outage of its own.
* A part that comes and goes stays one outage marked as unstable.
* During a [maintenance window](administrator-guide.md#alerts) there is no message and no escalation.
* **Escalation** tells other people when nobody has acknowledged an outage in time, in up to two steps. It is off until you turn it on.
* Tickets by themselves are set up with [Zoho Desk](connections.md#zoho-desk): one for each outage, not for each device.

## History of changes

**What Changed? → History of changes** is a list that can be searched, filtered and saved as CSV or JSON.

**Recorded** if a source reports it: addresses, hardware addresses, names, ports, VLANs, port of an access point, speed and duplex, PoE, firmware, manufacturer and model, location, department, details from GLPI, DNS and gateway, devices added and removed, restarts, settings of the monitoring and connections, what administrators did, virtual machines that moved to another host, backup and storage problems that Zabbix reports.

* **Observed** means that two readings differ. Who did it is not known, and NetMedic does not guess.
* **Done in NetMedic** means that somebody changed it here. The name is the one of the account.
* A record counts as removed only after several complete readings without it. A reading that failed never removes anything. When the settings of a connection change what is read, NetMedic starts to compare anew.
* The time is that of the reading that showed the change. It may have happened since the reading before.

## Reports, also by email

**Reports** has three new ones: *Outage report*, *Network changes* and *Infrastructure health summary*. Like all others they can be printed or saved as PDF, web page, text, CSV and JSON.

**Reports → Sent regularly** sends any report every day, every Monday or on the first of each month, with the files that you choose, to your usual receivers or others. It needs [email](administrator-guide.md#alerts) and the permission to manage alerts. Private details are hidden as set under **Settings → Privacy**. The PDF is made by the browser, so an email brings the web page instead, which prints the same.

## Settings

**Settings → Outages and changes.** Each has an explanation next to it.

| Setting | At first |
|---|---|
| Look for the common cause | on |
| Parts that must fail together before something above them is suspected | 2 |
| Failures belong together if they begin within | 10 minutes |
| How sure NetMedic must be before it names a cause | 60 % |
| One message for one cause; one message when everything works again | on |
| Still down after its cause works again becomes an outage of its own | after 5 minutes |
| Unstable | 4 failures in 60 minutes; quiet for 10 minutes ends it |
| Escalation | off |
| Keep changes for | 365 days |
| A record counts as removed | after 3 complete readings |

How many failed or good tests in a row count, and maintenance windows, are set where they always were: **Settings → Monitoring** and **Settings → Alerts**.

## Limits

* **There is no connection to the Meraki dashboard.** NetMedic reads Meraki devices over SNMP, like others. Which client is connected to which access point over Wi-Fi is therefore not known; the port at which the access point hangs is.
* Dependencies are as good as what the sources report. Without SNMP, NetBox or entries by hand, NetMedic knows no network and cannot find a common cause.
* Another location finds its causes itself. Its outages appear here without a tree.
* The history of changes begins with the update. Nothing from before is made up.
* A change that begins and ends between two readings is not seen.
* The connections were tested with simulated systems, not with real ones.
