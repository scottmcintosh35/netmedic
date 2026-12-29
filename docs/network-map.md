# Network map

**Network map** draws the devices from your list and how they are connected, as far as something or somebody says so. It never guesses, and drawing it sends nothing into the network: it uses only what NetMedic knows already.

![The network map, grouped by location](map.jpg)

*The picture shows example data.*

* [Where the lines come from](#where-the-lines-come-from)
* [Find your way](#find-your-way)
* [Arrange it](#arrange-it)
* [Enter connections](#enter-connections)
* [Save and print](#save-and-print)
* [Good to know](#good-to-know)

## Where the lines come from

| Line | Meaning | Source |
|---|---|---|
| Verified | It was measured. | A device has introduced itself at a port of a switch (LLDP, CDP), or the switch sees exactly this one device at that port. Needs [SNMP](connections.md#snmp-ports-and-health). |
| Written down | Somebody has entered it. | Here, or in [NetBox](connections.md#netbox): a cable, or on which computer a virtual machine runs. |
| Inferred | An assumption. It may be wrong. | A port of a switch has the name of the device; a switch sees several devices at one port; the router of this server leads to the internet. |
| Way not known | Both ends exchange data, but nobody knows which way it takes. | Another location sends its reports to this NetMedic. |

Each kind has a line of its own, not only a color, and the details of a connection name every source. If two sources do not agree, for example because NetBox says port 3 and the switch says port 7, the map shows what was measured and says that they differ.

**A device without a line is no fault.** It means that nothing says how it is connected. The page says how many there are. To see more lines: connect your switches with SNMP, connect NetBox, or enter them by hand.

## Find your way

* **Zoom** with the wheel, with two fingers, or with the buttons; **move** the map by dragging it. **Show everything** fits it to the screen.
* **Find a device** goes to it. The arrow keys go from one device to the next, and Enter opens its details.
* **Group by** location or department. A press on a group folds it up or opens it. A network with many devices begins grouped.
* **All kinds** switches kinds of devices off, for example workstations and phones.
* **On the lines** shows the speed or the traffic, if a switch with SNMP measures it. If another speed is written down, for example in NetBox, the details show both.
* **Highlight an incident** marks everything that belongs to an open incident. The state of each device is always shown, as a symbol and a color.
* **Plain English** leaves out addresses and ports and says in sentences what is connected to what.
* **As a list** shows the same as a table, also for screen readers.

Select a device to see its state, incidents and connections, and to open its page. Select a line to see its ports, speed, traffic, and where it is known from.

## Arrange it

Drag devices to where you want them, or move the selected one with **Shift** and the arrow keys. The arrangement is kept for you, one for each way of grouping. **Arrange automatically** goes back to the drawing that NetMedic makes.

Whoever has the permission **Edit the network map** can save an arrangement **for everybody**. It is what everybody sees who has not moved anything.

## Enter connections

With the permission **Edit the network map**, which administrators have:

* **Add a connection** between two devices, with a text and a speed if you like.
* **Add something else** that is not in the list of devices, for example the box of your provider. NetMedic does not measure it, and the map says so.
* **Drawn as…** changes the picture of a device. Its category in the list of devices stays as it is.
* **This is wrong** takes away a line that something else reports. It can be brought back from either of the two devices.

What you enter is marked as written down by you. If the device is deleted later, its lines go too, and never to another device that gets the same number.

From an [outage](outages.md) or a device, **Show on the map** marks the cause and the connections that are cut. **Dependencies** in the details of a device shows what would stop with it.

## Save and print

**Save as a picture (PNG)**, **Save as a drawing (SVG)** and **Print** take the whole map as it is now, with its groups and filters, also what is outside of the window. A file has the colors of the theme that you use; for paper, choose the light one. Such a file shows how your network is built. Think about who gets it.

## Good to know

* The map is brought up to date by itself while you look at it.
* It needs the permission for devices, which technicians and administrators have. Whoever is limited to other locations does not see it, because it shows this network.
* It was measured with 5,000 invented devices: it opened in 0.3 seconds. Only what is in view is drawn. Saving all of them as one PNG takes a few seconds; SVG is better for very large maps.
