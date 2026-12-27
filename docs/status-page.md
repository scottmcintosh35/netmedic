# Service status page

One page that says in plain words which services work, what is known already and what is planned. It is for everybody who only wants to know "is it me, or is it down?".

![The status page](status.jpg)

*The picture shows example data.*

It is **private until you open it**. It never shows addresses, names of devices, numbers of incidents or error messages.

* [Set it up](#set-it-up)
* [Who may read it](#who-may-read-it)
* [Announcements](#announcements)
* [What the states mean](#what-the-states-mean)
* [Good to know](#good-to-know)

## Set it up

**Service status** in the menu, **Set up the status page**. This needs the permission **Publish the service status page and announcements**, which administrators have.

1. **Add a service** for each thing that people know by name, or take a suggestion: Internet, Email, File Servers, Accounting Software, Phone System, VPN, Internal Applications, Printing Services. NetMedic suggests one when something fitting is watched already.
2. Describe it in plain words, for example "Sending and receiving messages".
3. Choose **what belongs to it**: saved services, important devices, the internet connection, other locations. Its state then follows [monitoring](administrator-guide.md#monitoring) by itself.
4. Without anything that is watched, set the state by hand, for good or for a few hours.

Below it, choose the heading, an introduction, 7, 30 or 90 days of history, and whether the page shows how available each service was, what has failed lately, and planned maintenance.

## Who may read it

| Choice | |
|---|---|
| Only those who may change this page | The default. Set everything up, and look at it with **As everybody sees it**. |
| Everybody who can sign in | In the menu, under **Service status**. |
| Everybody who can open the address, without signing in | At `http://SERVER:8787/status`. That address shows this page and nothing else. |

The last one is meant for your own network. The advice in the [README](../README.md#keep-it-private) still holds: do not forward the port of NetMedic from the internet. If the page has to be public, let your reverse proxy pass on only what it needs:
`/status`, `/api/public/status`, `/icon.svg`, addresses that begin with `/brand/`, and those that end in `.css` or `.js`, which hold only the program of the page.

## Announcements

**New announcement**, for a problem, planned maintenance or information:

* What does not work, for whom, and what people can do meanwhile.
* Which services it affects, and how bad it is. The services then show it, also if monitoring sees nothing.
* When it is **expected to work again**, if you know it. NetMedic never estimates that. When the time has passed, the page says that IT is still working on it.
* If you like, the incident that belongs to it. Only people who may see incidents get the link.

**Add news** tells how it goes on, and ends it with **It works again: this is over**. Whoever starts a guided test about the same service sees the announcement first.

NetMedic refuses an announcement that contains an address of the internal network. It cannot recognize names of people or devices: read it once more before you post it.

## What the states mean

| State | When monitoring sets it |
|---|---|
| Operational | Everything that belongs to it answers. |
| Performance Issues | Something answers slowly or loses data. Can be switched off for each service. |
| Partial Outage | A part of what belongs to it does not answer. |
| Major Outage | Nothing that belongs to it answers. |
| Scheduled Maintenance | A maintenance window is going on, or an announced maintenance. |
| Unknown | It is not known: monitoring is off, has just begun, or nothing is watched. Never shown as "Operational". |

Each state has a symbol and a word, not only a color. Of what monitoring sees and what you announce, the worse one counts. What you set by hand counts more than both.

**Availability** is the average of what belongs to a service, [counted as everywhere](administrator-guide.md#how-availability-is-counted): planned maintenance is left out, and a day that nobody watched is gray, not green.

## Good to know

* The page says when it was last updated, and asks again by itself. If NetMedic does not answer, it says that what it shows is old.
* Telephone, email, support portal and hours come from [Branding](branding.md).
* Planned maintenance of the next 14 days is taken from the maintenance windows, without their names, only for the services concerned.
* Up to 50 services and 200 announcements. Services, announcements and settings are part of a [backup](administrator-guide.md#backup-and-restore). If restoring one makes the page public, the preview warns you.
