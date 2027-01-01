# Network addresses and repair

New in 1.12.1. NetMedic takes the IP and hardware addresses that GLPI has at the network ports of all kinds of equipment, completes the devices that are in its list already, and shows what contradicts. It only reads in GLPI.

* [Turn it on](#turn-it-on)
* [What happens by itself](#what-happens-by-itself)
* [Network Repair, step by step](#network-repair-step-by-step)
* [Networks with fixed addresses](#networks-with-fixed-addresses)
* [One device](#one-device)
* [If addresses are missing](#if-addresses-are-missing)
* [Update and going back](#update-and-going-back)
* [Limits](#limits)

## Turn it on

GLPI tells the IP addresses of network ports only with its **older API**, also in GLPI 11 and 12. If you use **Connect to GLPI**, NetMedic uses both ways next to each other.

1. In GLPI, open **Setup → General → API**. Turn on the older API and *login with external token*. In the entry of the API client, allow the address of the NetMedic server.
2. The profile of the user for NetMedic needs the right to **read** the assets, and **Network equipment: read**. GLPI shows the network ports of all assets, also of printers, only with this second right. It needs no right to change anything.
3. In the settings of that user in GLPI, at *Remote access keys*, make an **API token**.
4. In NetMedic, open **Settings → Connections → GLPI**. Enter the token at **API token of the user**, and the application token if GLPI wants one. The connection with OAuth stays as it is.
5. At **Network Address Synchronization**, turn on **Read the addresses at the network ports in GLPI**.
6. Press **Test Connection**. It names each kind of asset, with the number of ports and addresses it could read.
7. Save, and press **Synchronize now**.

If you had turned on the setting for phones in an earlier version, all of this is done: the token stays, and the other kinds of equipment are read as well.

## What happens by itself

After each synchronization, also the one after a scan, NetMedic looks at each device that belongs to an asset:

| | |
|---|---|
| The device has no address, and GLPI has one | It is filled in, if no other device has it, neither here nor in GLPI. |
| The address came from GLPI, and GLPI has a new one | It is replaced, if the device was not seen since yesterday. |
| Somebody has entered an address by hand | It stays, always. |
| NetMedic has seen the device somewhere else | What was seen stays. |
| A scan has found the same machine as a second device | Both become one, if the hardware address or the serial number belongs to exactly one of each and nothing contradicts. The imported one stays, with everything it has. |
| Anything contradicts | Nothing happens. The device waits at Network Repair. |

Each of these can be turned off in the settings, or all together with **After each synchronization: Change nothing by itself**.

If a device has several addresses in GLPI, the primary one is chosen in this order: the interface with the hardware address that NetMedic knows, trusted networks, management interfaces, physical ones. Loopback, link-local, multicast, network and broadcast addresses never count. Docker bridges, tunnels and VPN adapters are left out. The interfaces of virtual machines and of management networks stay.

**An address from GLPI makes no device online.** It is *Address known* until something answers there. NetMedic only looks at such an address by itself if it is in a network that it may scan.

If reading the ports fails, all known addresses stay, and the synchronization is not called successful.

## Network Repair, step by step

**Devices → GLPI → Network Repair** has every device that belongs to an asset.

1. Look at the numbers at the top. A click on one shows its devices.
2. Search or filter the list. **Columns** shows more, such as manufacturer, department and hardware addresses. Drag the line at the right of a heading to resize a column, and turn on **Compact rows** to see more devices at once. Click a tile above the list, such as **Offline**, to see only those devices. **Save this view** keeps the search, the filters, the order and the columns under a name. Views stay in this browser.
3. Choose devices one by one, the whole page, or **Select all eligible**, which goes over all pages and keeps to the filters.
4. Press **Preview Repairs**. Nothing is changed yet. You see each change with its reason, and what would be left out.
5. If you like, let NetMedic check at once whether the repaired devices answer.
6. Press **Repair**, and confirm. Each device is looked at once more right before; if something has changed since the preview, it is skipped.
7. The report says what was repaired, skipped or failed, and why. **Undo this repair** takes everything back that nobody has changed since. It is also at **Changes**, later.

**To review** are devices where something contradicts: another serial number or hardware address, an address that two devices have, or a different address entered by hand. NetMedic says what it is. Correct it where it is wrong: in GLPI, or at the device. **Ignore the selected ones** hides a suggestion until one of the values changes.

Everybody who may see the devices can look at this page. Repairing needs the permission for GLPI, which administrators have.

## Networks with fixed addresses

Some devices have no hardware address in GLPI. Then only the IP address could say which one a scan has found, and that is a guess where addresses change. So it counts only in networks that you name.

1. Open **Devices → GLPI → Static networks**, and press **Add a network**.
2. Give it a name, such as *Printers*, and the network, for example `192.168.50.0/24`. It must be a private one.
3. Choose the kinds of devices and, if you like, locations. Leave out the part that a DHCP server gives out, at **Exceptions**.
4. Save, and press **Preview** in the list. You see each pair, and choose which belong together.
5. Only if every address in there is fixed: turn on **Join by itself**, and confirm the permission below it. It counts for what a scan finds from then on. A change of the network, the kinds or the conditions needs a new permission.

A pair is only proposed if both have the same address, nobody else has it, nothing contradicts, and the found device has no history of its own yet. **Static phones** is separate, and works as before.

## One device

**Network Information** on the page of a device shows its addresses, host name, interface, subnet, gateway, VLAN and switch port, each with where it is known from. If sources differ, both are shown. Which one counts is set at **Which source counts more**.

* **Change primary address**: monitoring, tests, the terminal and the map use this one. It stays until somebody changes it. SNMP keeps its address until somebody confirms the new one there. SSH compares the stored key of the device before it sends a login.
* **Web address**: if the web interface has another port or no HTTPS.
* **Address history**: every address the device had, when, why, and by whom.

**What Changed? → Addresses** finds the device that had an address, also a deleted one.

## If addresses are missing

| What NetMedic says | What to do |
|---|---|
| This user may read the assets, but not their network ports | Give the profile the right **Network equipment: read** in GLPI. |
| An API token is needed | Enter the API token of the user, next to Connect to GLPI. |
| The older API could not be used | Turn it on in GLPI, with *login with external token*, and allow the address of the NetMedic server. |
| The addresses of some kinds could not be read | Compare the rights of the profile. The others were read. |
| GLPI has no IP address for this asset | Enter it in GLPI: the asset, **Network ports**, the port, **Network name**, IP address. |
| GLPI takes too long | Choose more seconds at **Wait for an answer**, and read the ports less often at **Read the ports again after**. |

**Settings → Connections** shows for each kind of device how many addresses are known, missing or there twice.

## Update and going back

**Update.** Make a backup at **Settings → Backup**. Set `NETMEDIC_VERSION` of the stack to `1.12.1`, and update the stack with **Re-pull image** on. Keep the volume. The connection to GLPI, static phones and all devices stay. New tables are added at the start; nothing is converted. With the first synchronization, missing addresses are filled in. To see first what would happen, turn off **Fill in missing IP addresses by itself** before, or choose **Change nothing by itself**.

**Going back.** Set `NETMEDIC_VERSION` to the version before. See [the administrator guide](administrator-guide.md) for what to know about each version. Repairs stay when you go back; undo them before, at **Changes**, if you do not want them.

## Limits

* It was tested with a simulated GLPI, not with a real one.
* The new API of GLPI has no IP addresses of network ports up to version 12.0. Only the older API has them.
* The older API cannot say reliably which ports have changed. So all ports are read each time, in long lists. **Read the ports again after** makes it less often.
* Scanners, cameras, UPSs and storage have no kind of their own in GLPI. NetMedic knows them by their type and model there. Without a type, they count as other equipment.
* Who uses a device comes only from GLPI, so there is no order of sources for it.
* Trusted networks can have at most the size that the page names, and must be private.
* The history of addresses begins with this version. It is kept for two years, and the last address of each device for good. It is not part of a backup.
