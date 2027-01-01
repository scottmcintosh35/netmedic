# Administrator guide

For whoever installs NetMedic and looks after it. Installation itself is in the [README](../README.md); what users see is in the
[quick start](quick-start.md). These have guides of their own: [dashboards](dashboards.md), [wallboards](wallboards.md), [network map](network-map.md), [branding](branding.md), [service status page](status-page.md),
and [connections](connections.md) to Zabbix, NetBox, GLPI, Zoho Desk and SNMP.

* [First steps](#first-steps)
* [The three modes](#the-three-modes)
* [Search](#search)
* [Accounts and permissions](#accounts-and-permissions)
* [Active Directory and LDAP](#active-directory-and-ldap)
* [Single sign-on](#single-sign-on)
* [HTTPS](#https)
* [Saved services](#saved-services)
* [Monitoring](#monitoring)
* [Incidents](#incidents)
* [Outages, dependencies and the history of changes](outages.md)
* [Calendar](#calendar)
* [Early warnings](#early-warnings)
* [Baselines and What Changed?](#baselines-and-what-changed)
* [Devices](#devices)
* [Connections](#connections)
* [Several locations](#several-locations)
* [Notifications](#notifications)
* [Reports](#reports)
* [Alerts](#alerts)
* [Settings](#settings)
* [DNS policy](#dns-policy)
* [Isolated networks](#isolated-networks)
* [Restricted servers](#restricted-servers)
* [Guided tests](#guided-tests)
* [Results](#results)
* [Health score](#health-score)
* [Privacy and reports](#privacy-and-reports)
* [Backup and restore](#backup-and-restore)
* [System Health](#system-health)
* [How large it can get](#how-large-it-can-get)
* [Data](#data)
* [Upgrading](#upgrading)
* [Troubleshooting](#troubleshooting)
* [For developers](#for-developers)

## First steps

Sign in with the main password. Whoever has it is the administrator. After a new installation, NetMedic then opens the **setup assistant**: eight short
steps for the name of the installation, the time zone, monitoring, important services, notifications, storage, a first baseline, and a test of all of it.
Every step can be skipped, and everything can be changed later. An installation that was used before does not open it by itself; it is under
**Settings → System health → Start the assistant**.

Without the assistant:

1. **Settings → Server**: enter a name for this installation and the time zone. Reports, the calendar and quiet hours use that zone.
2. **Settings → Saved services**: add the website, printer, file server and VPN that people ask about most.
3. **Settings → Accounts and access**: add an account for everybody else, usually as **Standard user**, or connect your [directory](#active-directory-and-ldap).
4. **Settings → Server**: on a network without internet access, see [Isolated networks](#isolated-networks).
5. Optional: turn on [monitoring](#monitoring), save a [baseline](#baselines-and-what-changed) while everything works, and set up [alerts](#alerts).
6. Optional: enter how to reach IT, your logo and your color under **Settings → [Branding](branding.md)**, and open a [status page](status-page.md) for everybody.

## The three modes

Everybody chooses at the top of the page how much to see, and the browser remembers it. **A mode is not a permission**: it only changes what is shown. What an account may do is decided on the server, see below.

| Mode | For | Shows |
|---|---|---|
| Simple | Everybody | "How can we help you today?" with twelve common problems. Before a test starts, NetMedic says whether the problem is known already: from the monitoring, and from your [announcements](status-page.md#announcements). |
| Technician | The help desk | Open incidents, known outages, reported problems, tickets, device search, and the guided tests with technical details one click away |
| Advanced | Network engineers | Everything: also the 34 tools, live traffic, files and snapshots |

![Advanced mode, dark: the state of the network, problems, tickets, and every tool in the menu](advanced.jpg)

*All pictures show example data: made-up devices, names and addresses.*

A new visitor starts in Simple mode, unless you choose another one under **Settings → Server → Interface for new visitors**.

The menu at the side can be folded up. On a phone it opens with the button at the top left.

## Search

**Ctrl+K**, or **/**, or the field at the top opens the search from every page. It finds:

* devices, by name, IP address, hardware address, serial number, asset tag, manufacturer, model, location, department, and the text of their entries in NetBox, GLPI and Zabbix;
* incidents by name or number, tickets by subject or number, problems in Zabbix;
* clients, devices, ports and VLANs of [Cisco Meraki](meraki.md#search), and virtual machines also by their number;
* locations, departments, saved services, diagnostic tools, and the articles of the help.

A hardware address may be written in any form: with colons, hyphens, dots, spaces, or without anything. Below a hit are the next steps that your account may use, such as Ping, Trace connection or Create ticket.

Several words have to fit all. Each hit says why it was found. **Only what the own account may see is searched**; the user of a device, for example, is found only by people with the permission for it.
What somebody has searched for is kept in that browser only, not on the server.

## Accounts and permissions

| | Standard user | Technician | Administrator |
|---|---|---|---|
| Guided tests and saved services | yes | yes | yes |
| Public websites they enter themselves | yes, unless switched off | yes | yes |
| Internal addresses they enter themselves | only approved ones | yes | yes |
| Runs | their own | everybody's | everybody's |
| Addresses of saved services, technical details | no | yes | yes |
| Reports | standard, private details always hidden | both kinds | both kinds |
| Monitoring, incidents, calendar, early warnings, locations, notifications | yes, without addresses and notes | yes | yes |
| Health reports, What Changed? | yes, without addresses | yes | yes |
| Dashboards of their own, shared dashboards | yes, with what the account shows | yes | yes |
| Reports about the network | yes, without addresses | yes | yes |
| Acknowledging incidents, notes, solutions | no | yes | yes |
| Network map, the page of a device with notes | no | yes | yes |
| Devices, System Health | no | yes | yes |
| Problems of Zabbix, inventory of NetBox, assets of GLPI and who uses them, ports, traps, log messages, tickets | no | yes | yes |
| Acknowledging in Zabbix, creating tickets and notes in Zoho Desk, if allowed in the settings | no | yes | yes |
| Saving and deleting baselines | no | yes | yes |
| [Copies of the configuration](meraki.md#copies-of-the-configuration) of Cisco Meraki | no | no | yes |
| [Traffic](connections.md#traffic-by-device): how much each device uses | no | yes | yes |
| Traffic: with which addresses each device was connected | no | no | yes |
| All tools, captures, files, snapshots, favorites | no | yes | yes |
| Settings, monitoring, alerts, saved services, accounts, locations, backups, deleting the history, connections, corrections in NetBox, taking over from GLPI | no | no | yes |
| Sharing dashboards, wallboards, entering connections on the map, the status page and announcements, branding | no | no | yes |

The server checks this for every request. Each line of the last row is a permission of its own, so that an [own role](#own-roles) can have, for example, only announcements.

* The main password (`NETMEDIC_PASSWORD`) always works and is the administrator. Leave the name empty, or enter `administrator`.
* As long as there are no accounts, signing in works as in earlier versions.
* A new password, a block, the end of an account and its deletion sign that person out at once. A new role or limit applies from the next click.
* Passwords have at least 10 characters. Only a salted hash is stored (PBKDF2-SHA256, 600,000 rounds).
* A session ends after 12 hours without use, and when NetMedic restarts. Repeated wrong passwords have to wait. Both can be set under [Rules](#rules).

A standard user cannot reach internal addresses through NetMedic, unless you save them as a service or enter them under
**Approved test destinations**. That also holds for a name that points to an internal address, and for a website that forwards to one.

Everything below is optional and in **Settings → Accounts and access**. Until you change something there, signing in works as before.

### People

For each account you can set a **last day**, **block** it, limit it to certain **locations**, and have the person **choose a new password** when signing in. New accounts have to, unless you untick it: then only that person knows it.

Whoever is limited to other locations sees the state, the incidents and the calendar of those, and nothing about this installation: no tests, devices, monitoring, name or addresses.

### Own roles

Under **Roles** you make roles between the three that exist, for example a help desk that may work on incidents but not use the tools. What a permission needs is ticked with it. Accounts, backups and the setup
assistant stay with administrators, because each of them would let somebody give themselves every other right.

### Second step

After the password, NetMedic asks for a number from an authenticator app (TOTP, RFC 6238: Microsoft Authenticator, Google Authenticator, Aegis and others). Everybody with an account of NetMedic can turn it on under
**Settings → You**. Under **Rules** you decide whether administrators or everybody have to; whoever has no app connected yet does it at the next click.

* The app needs the right time, and so does the server. A number may be 30 seconds early or late, and works once.
* There are ten **recovery codes** for a lost phone. Each works once. If those are gone too, an administrator presses **Remove second step** under **People**.
* It concerns accounts of NetMedic. For people of a directory or a provider, the rules there apply. **The main password never needs a second step**: it is the way in when all else fails. Make it long, keep it in a
  safe place, and use accounts for daily work.

### Rules

| Rule | Default | |
|---|---|---|
| Second step | nobody has to | Or administrators, or everybody. |
| Wrong tries before one has to wait | 5 | Counted for a name at one address. Three times as many for a name from everywhere, four times as many for an address. The wait begins with 30 seconds and doubles up to 15 minutes. Tries from another address never hold up the main password. |
| Shortest password | 10 | For new passwords, 10 to 64. |
| Sign out after hours without use | 12 | 1 to 168. |
| A session lasts at most | no limit | In hours, up to 720. |
| Keep the access log for | 365 days | 30 to 3650, and at most 200,000 entries. |
| Trusted proxies | none | Behind a reverse proxy, every visitor seems to have its address. Enter the address of the proxy, and NetMedic believes what it says in `X-Forwarded-For`. Enter nothing that visitors could use themselves. |

### Sessions and the access log

**Sessions** shows who is signed in, how, from where and since when, and ends a session. That person can sign in again; to keep them out, block them.

The **access log** shows who signed in, who was refused and why, and who changed what. It names the settings that were changed, not their values, and never a password. A name that nobody has is not recorded, because people
sometimes type their password there. It can be searched and exported as CSV, and nobody can change or empty it in the browser. It is `access.db` in the data folder and is not part of a backup.

## Active Directory and LDAP

People sign in with the name and password that they use for Windows, and their groups decide what they may do. **Settings → Accounts and access → Active Directory and LDAP.** Set up [HTTPS](#https) first.

1. In the directory, make an ordinary account for NetMedic that may do nothing but read, for example `netmedic@example.com`. It needs no special rights.
2. Enter the **servers** by the names in their certificates, not by address, for example `dc1.example.com`. With several, the next one is asked if one does not answer. **LDAPS** uses port 636, **StartTLS** port 389; add another port after
   a colon. There is no way without encryption.
3. If your certificates come from an authority of your own, paste **its certificate** (PEM). For Windows: `certutil -ca.cert ca.cer`, then `certutil -encode ca.cer ca.pem`. A domain controller answers on port 636 only once it has a certificate.
4. **Where to search**: the top of the domain, such as `DC=example,DC=com`, or the part with the people who may use NetMedic.
5. Choose a role for at least one **group**, by its full name (DN), for example `CN=IT-Support,OU=Groups,DC=example,DC=com`. In Windows, `Get-ADGroup IT-Support` shows it. Groups in groups count. Whoever is in several gets the role of
   the first one in the list. **Whoever is in none does not get in.**
6. **Test it**, with the name of somebody if you like. Each step says whether it works and, if not, why. Then turn it on and save.

People can enter `sam`, `sam@example.com` or `EXAMPLE\sam`. For OpenLDAP, FreeIPA and others choose **Another LDAP directory**; there the name is the attribute `uid`, unless you enter another one.

* The password is handed to the directory once and forgotten. It is not stored and not logged.
* **When somebody leaves**: every 15 minutes NetMedic checks everybody who is signed in. Whoever was disabled or deleted, whose account has ended, or who has lost the group is signed out then. A Windows account that is locked after wrong passwords cannot sign in, but stays signed in where it is. If no server of the directory answers, people who are signed in may stay for
  up to 4 hours; both can be changed.
* An account of NetMedic with the same name goes first.
* A second step for Windows accounts is not possible this way. Use single sign-on for that.

## Single sign-on

A button on the sign-in page leads to your provider, where people sign in with everything that it demands, such as a second step. NetMedic never sees the password. It uses OpenID Connect; SAML and Kerberos are not supported.
NetMedic has to be reached with an `https://` address, see [HTTPS](#https), and its server has to reach the provider.

**Microsoft Entra ID**

1. In the Entra admin center: **App registrations → New registration**. Choose accounts in this organizational directory only, and as redirect URI of the kind **Web** the address that NetMedic shows, for example `https://netmedic.example.com/sso/answer`.
2. **Certificates & secrets → New client secret**. Copy its *value* now, not its ID, and note when it ends: single sign-on stops on that day.
3. **Token configuration → Add groups claim → Security groups**.
4. In NetMedic: address of the provider `https://login.microsoftonline.com/TENANT-ID/v2.0` with the *Directory (tenant) ID*, the *Application (client) ID*, and the secret. As groups enter their **object IDs**.

Microsoft leaves the groups out for people who are in more than 200 of them; NetMedic then refuses them and says so in the access log. **App roles** avoid that: make them under **App roles**, assign groups to them, enter `roles` as the claim, and the
value of each app role instead of an object ID.

**Keycloak**: a client with **Client authentication** on, the redirect URI, and a mapper of the kind *Group Membership* with the claim name `groups` that is added to the ID token. The address is `https://login.example.com/realms/NAME`; a group is
written as Keycloak sends it, usually with its path, such as `/it`. **Authentik and others** work the same way, if they send groups or roles.

* If you do not know what the provider sends, let somebody try: the access log shows the groups that came with a refusal.
* NetMedic asks the provider only when somebody signs in. **Whoever leaves can therefore stay until the session ends**, 8 hours unless you change it. To be sure, block the name under **People** and it ends at once.
* Signing out of NetMedic does not sign out at the provider.

## HTTPS

Without it, passwords travel readable from the browser to NetMedic, and single sign-on and SSH in the [Live Terminal](../LIVE-TERMINAL.md) do not work. Everything else works over HTTP, also the guided diagnostics.

**The easy way: Live Terminal → SSH setup.** This page for administrators asks for the name of the server, writes the texts for Portainer, and checks afterwards whether everything is right. It adds Caddy, a free program, as a second small stack. The stack of NetMedic is not changed. By hand it is the same:

1. In Portainer: **Stacks → Add stack**, name `netmedic-https`, **Web editor**, paste [compose.https.yaml](../compose.https.yaml), add the variable `NETMEDIC_NAME` with the name or the address of the server, and **Deploy the stack**. If another program uses port 443, enter for example `192.168.50.10:8443`.
2. Open `https://` and this name. The browser warns, because it does not know the certificate that Caddy has made. In your own network you can continue.
3. Sign in, open **Live Terminal → SSH setup**, and press **Trust this proxy**. Then sign in once more.
4. To remove the warning, copy the root certificate to the computers of the administrators: `docker cp netmedic-caddy:/data/caddy/pki/authorities/local/root.crt netmedic-root.crt`. On Windows: open it, **Install Certificate**, **Local Machine**, **Trusted Root Certification Authorities**.
5. When HTTPS works for everybody, set `NETMEDIC_BIND` to `127.0.0.1` in the stack of NetMedic. The old address without encryption is then closed for other computers.

To undo it, set `NETMEDIC_BIND` back to `0.0.0.0` and delete the stack `netmedic-https`.

**A proxy that you have already**: for Caddy see [Caddyfile.example](../Caddyfile.example). nginx needs these lines, with your own certificate:

```nginx
location / {
    proxy_pass http://127.0.0.1:8787;
    proxy_http_version 1.1;
    proxy_set_header Host $http_host;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_buffering off;
    proxy_read_timeout 1h;
}
```

Then enter the address of the proxy under **Rules → Trusted proxies**. NetMedic believes `X-Forwarded-For` and `X-Forwarded-Proto` only from there.

**A certificate of its own**, without a proxy: mount the files and set `NETMEDIC_CERT` and `NETMEDIC_KEY` to their paths, or use `netmedic web --cert FILE --key FILE`.

## Saved services

**Settings → Saved services → Add a service.** Start from a template, or choose the kind:

| Kind | Tested |
|---|---|
| Website or web application | name, connection, certificate, the page and its status; optional: expected status such as `200, 401` or `200-299`, and a text that has to be on the page |
| Server program (TCP port) | name, connection to the port |
| Device that answers ping | name, ping |
| Network printer | name, ping, the usual printing ports 9100, 631 and 515, or the port that you enter |
| Shared folder or file server | name, ping, port 445 or the port that you enter |
| Phone system | name, delay, jitter and lost packets |
| VPN server | name, ping, port (TCP or UDP), optional: systems behind the VPN |

**Instructions** are shown to people who test the service, for example whom to call. Never enter a password there or in an address;
addresses with a password are refused.

Saved services are kept in `services.json` in the data folder. An entry looks like this:

```json
{"id": "0123456789ab", "name": "Company Website", "category": "Websites", "icon": "globe", "type": "website",
 "address": "https://intranet.example.com/", "expected": "200", "contains": "Welcome", "checks": ["ping", "tls", "http"],
 "timeout": 5, "instructions": "Call the help desk if it is down."}
```

## Monitoring

**Settings → Monitoring → Watch the network all the time.** From then on NetMedic tests by itself, and the **Monitoring** page shows the
result to everybody who may sign in. Standard users see names and times, but no addresses.

![Monitoring: uptime, and a timeline of the interruptions](monitoring.jpg)

* **What is tested.** The router (10 pings), the first internet address that answers (10 pings, or a TCP connection where ping is blocked), one name lookup,
  the saved services, and the [devices](#devices) that are marked as important. In offline mode the internet and public names are left out.
* **When something is down.** After 3 failed tests in a row. The interruption then counts from the first of them, and ends with the first
  good test of at least 2 in a row. After a failure NetMedic looks again after 15 seconds instead of a full minute.
* **When something is slow.** When the average of the last 5 tests is above a [threshold](#thresholds) for delay, jitter or packet loss. Loss in a single
  test is not enough, and the tests at the edges of an interruption are not counted.
* **Uptime** is the share of the watched time without an interruption. Time in which NetMedic did not run is a gap; it counts neither
  as up nor as down. Interruptions during [maintenance](#alerts) are shown, but do not lower the uptime. See [How availability is counted](#how-availability-is-counted).
* **Resources.** Measured in the container with 13 watched parts and a test every minute: 0.03 seconds of processor time per minute, no additional memory, and about 5 KB
  of traffic per minute, plus what the services themselves need. The history of 6 parts over 90 days takes about 4 MB.
* **From where.** Everything is measured from the NetMedic server. "Uptime" is what this server could reach.

An interruption shorter than the time between two tests is not seen. To look for very short ones, use the guided test **My Connection
Keeps Dropping**, which tests every second, or `netmedic monitor`, which tests every 2 seconds.

If the server itself cannot test, because its network is off or it [may not](#restricted-servers), nothing is recorded: that is a gap and no outage. The Monitoring page says so.

Only one NetMedic may record into a data folder. A second one says so on its Monitoring page and records nothing.

In a terminal, `netmedic history --data FOLDER` prints the same numbers: `--period 7d`, `--report month --back 1`, `--json`.
In the container: `docker exec netmedic netmedic history`.

### How availability is counted

All pages, the calendar, the locations and the reports use the same calculation:

* **Only time that was watched counts.** 23 good hours and one hour without NetMedic are 100 % of 23 hours, not 96 %. When less than 90 % of the time was watched, the number says so, for example "watched 71% of the time".
* **Planned maintenance does not count**, neither as up nor as down. An outage that goes on afterwards counts from the end of the maintenance.
* **Each second counts once**, also when several parts failed at the same time or an outage lasted over midnight.
* **100 % means that nothing was missing.** Everything else is rounded down: one minute in a month is 99.99 %, never 100 %.
* **Today belongs to it**, up to now.

A day gets a color in the [calendar](#calendar) when at least half of it was watched. For a new time zone, the days are counted again as far back as the detailed history reaches; older ones stay as they were.

### Health reports

The week (from Monday) and the month are summarized as soon as they are over, and stay even when the detailed history is deleted. They are under
**Reports → Finished weeks and months**, and can be sent by email, see [Alerts](#alerts). All other reports are made when you ask for them, see [Reports](#reports).

### Settings of the monitoring

| Setting | Key | Default | |
|---|---|---|---|
| Watch the network all the time | `monitor` | off | NetMedic then tests by itself and records the results. It needs very little processor time and traffic. |
| Test every | `monitor_interval` | 1 minute | After a failure, NetMedic looks again sooner. Choices: `30`, `60`, `300`, `900`. |
| What is watched | `monitor_parts` | all | In offline mode, the internet and public names are left out. Choices: `gateway`, `internet`, `dns`, `services`, `devices`. |
| Saved services that are not watched | `monitor_skip` | none |  |
| Down after this many failed tests in a row | `monitor_fail_after` | `3` | A higher number ignores short hiccups. 1 to 20. |
| Working again after this many good tests in a row | `monitor_recover_after` | `2` | 1 to 20. |
| Judge slowness over this many tests | `monitor_slow_after` | `5` | Delay, jitter and packet loss are averaged over them and compared with the thresholds of the server settings. 2 to 60. |

| Setting | Key | Default | |
|---|---|---|---|
| Keep the history for (days) | `monitor_days` | `90` | Every single test is kept for 2 days, and quarter-hour values after that. 7 to 1100. |
| Size of the history at most (MB) | `monitor_max_mb` | `200` | If it grows larger, the oldest part is deleted. 10 to 5000. |
| Keep weekly and monthly reports for (months) | `report_months` | `24` | 1 to 120. |

NetMedic cleans up once an hour. **Settings → Monitoring** also shows the size of the history, and deletes it with its reports on request; baselines and settings are kept.

## Incidents

**Monitoring → Incidents.** NetMedic opens an incident by itself when an outage is confirmed, and notes when it began, when the part worked again, and how
long it lasted. What failed for the same reason is one incident: if the router fails, the internet and the services behind it are its affected parts. If the
same part fails again within ten minutes, the incident goes on.

* **Acknowledge** tells the others that somebody takes care of it. **Notes** are kept with name and time. The **solution** closes it.
* **Recurring** marks a part with three or more incidents in 30 days.
* The search looks in names, and for technicians also in notes, solutions and technical reasons. It can be limited by state, location, part and time.
* **Report** opens the [report](#reports) about this incident. Notes are only in it for technicians.

Common causes, dependencies, technicians and escalation have a guide of their own: [Outages](outages.md).

Incidents are kept as long as the monthly reports (`report_months`), also when the detailed history has been deleted. Interruptions that were recorded
before the update to 1.5.0 appear as incidents too.

## Calendar

**Monitoring → Calendar** has one color and one sign for each day:

| | |
|---|---|
| Green | No interruption, and nothing was slow. |
| Yellow | Something was slow, or a new early warning appeared. |
| Red | A confirmed outage outside maintenance. |
| Gray | Less than half of the day was watched, so NetMedic does not judge it. |

Above it stand the uptime and the total downtime of the month. Choose a day to see its incidents and how fast everything was. With several locations,
choose the location first. A day begins and ends in the chosen time zone.

## Early warnings

**Monitoring → Early warnings** lists signs that something may fail soon. It reads what was recorded anyway; only the certificates and the optional speed test
need connections of their own.

| | When it warns | Based on |
|---|---|---|
| Certificates of saved websites | 30, 14, 7, 3 and 1 day before they expire, and when they have expired | read |
| Delay, packet loss, name lookup | when each of the last days was worse than each of the first ones, over 7 to 14 days | observed |
| Speed of a network connection of this server | when it runs slower than usual, for example 100 instead of 1000 Mbit/s | read |
| Transmission errors | when new ones were counted in each of the last three hours | observed |
| Interruptions that come back | after three in seven days; it says so if most begin at the same time of day | observed |
| Ports and health of devices, if SNMP is on | errors, too much traffic, a link that keeps changing or got slower, a hot device, a fan, power supply or battery that fails | read or observed |
| Baseline | when the network differs in an important point from the last known good baseline | read |
| Speed test, if turned on | when the last two results are less than half of the usual one | observed |

Every warning says which of the two it is. If a value has been rising steadily for ten days or more, NetMedic also says when it would reach its limit. That is an
**estimate** and is marked as one: it assumes that things go on as before, and they may not.

**Hide** removes a warning from the list until it gets worse, or its reason goes and comes back.

**The speed test** is off. It downloads a file for up to 8 seconds, never more than the amount that you set, and keeps nothing of it. Choose a file near you, best
from your provider. No address is entered in advance, and NetMedic contacts none by itself.

| Setting | Key | Default | |
|---|---|---|---|
| Look for early signs of trouble | `early` | on | Only while the network is watched. It mostly reads what was recorded anyway. |
| What is looked at | `early_checks` | all | Choices: `certificates`, `trends`, `links`, `recurring`, `baseline`. |
| Warn before a certificate expires | `cert_days` | all | Each step gives a new notification. Choices: `30`, `14`, `7`, `3`, `1`. |
| Measure the speed of the internet connection at intervals | `speed_on` | off | It downloads a file for up to 8 seconds. Others may notice that on a slow line, and it counts towards a data limit. |
| Address of a large file for the speed test | `speed_url` | empty | Best from your own provider, 10 MB or more. A public test by Cloudflare: https://speed.cloudflare.com/__down?bytes=50000000 |
| Measure every | `speed_every` | 24 hours | Choices: `6`, `12`, `24`. |
| Data for one speed test at most (MB) | `speed_mb` | `50` | 2 to 1000. |

## Baselines and What Changed?

A known good baseline holds the network configuration of the server (addresses, routes, DNS servers, MAC address of the router, firewall, open ports), a few measured
values, and which saved services answered. Technicians and administrators save one on the page **What Changed?** while everything works. If something does not
work at that moment, NetMedic says so and asks before it saves; such a baseline is not used automatically.

The comparison takes a few seconds and lists what is different, the most important first, each with what it means and what to do. Changes that are
normal (container interfaces, a new address from DHCP in the same network, small differences in speed) are left out or shown as information.
Standard users see the result without addresses.

The second tab, **History of changes**, lists every change that NetMedic has seen or that somebody made here: [the guide](outages.md#history-of-changes).

Save a new baseline after every planned change. Up to 30 are kept. A baseline shows what is different, not who changed it, and it does not
restore anything.

## Devices

**Devices** is a list of what is in the network: name, category, address, hardware address, location, department, notes, and a maintenance history.
Technicians keep it.

* **Add** a device by hand, or **import** a table as CSV. The page first shows what would be added and changed. The columns are `name`, `description`,
  `category`, `address`, `mac`, `location`, `department`, `important`, `messages`, `expected days`, `expected from`, `expected to` and `notes`; only `name` is
  needed. Many other headings are understood too, for example those of an export from NetBox. **Export** writes the same columns.
* **First and last seen.** NetMedic sends one small message to each device every 15 minutes and notes when it was there. A device whose hardware address is known is
  followed when its IP address changes.
* **Important** devices are watched like services: with incidents, uptime and messages. Choose for each whether a message is sent.
* **Expected hours.** A device that may be off at night is "off, as expected" then, and that is no outage. If it is on although it should be off, the notifications say so.
* **Scan.** An administrator enters the networks that may be scanned, and starts a scan or lets it run at intervals. Without that, nothing is ever scanned.
  Devices that a scan finds are "new" until somebody names or ignores them; if nobody does, they are forgotten 30 days after they were last there. After the first scan, a new device is a notification.

**The page of a device** brings together what is known about it, in tabs: overview, performance, interfaces, connections, incidents, diagnostics, monitoring, tickets, inventory, maintenance, notes and history. From there you run a test, create a ticket, write a note,
plan maintenance or make a report. Details are in [One page for each device](connections.md#one-page-for-each-device).

A device that does not answer ping but is in the same network counts as there if it answers for its hardware address. A device behind a router that does not
answer ping is "unknown", because silence proves nothing.

Devices can also come from Zabbix and NetBox, GLPI can fill in who uses them and what they are, and a switch can show its ports: see [Connections](#connections).

| Setting | Key | Default | |
|---|---|---|---|
| Look which devices are there | `device_look` | Every 15 minutes | One small test message to each device in the list. Important devices are watched all the time. Choices: `0`, `15`, `60`. |
| Networks that may be scanned for devices | `device_networks` | empty | For example 192.168.1.0/24. Only enter networks that you are responsible for: a scan sends a message to every address in them. At most 4096 addresses in each. |
| Scan them by itself | `device_scan` | Never, only when somebody starts it | Choices: `0`, `1`, `6`, `24`. |
| Tell when a scan finds an unknown device | `device_unknown` | on | In the notification center. |

### Free addresses

**Devices → Addresses** lists the networks that NetMedic scans, those with fixed addresses from GLPI, and those that an administrator adds (private IPv4 networks from /16 to /30). Open one to see every address, and the next free ones.

| State | Meaning |
|---|---|
| In use | A device was seen there within 30 days |
| Taken, but not seen lately | It is in the list of devices or in GLPI, but nobody has seen it for 30 days |
| Was in use until lately | A device had it within the last 30 days and has another one now |
| Several devices | More than one device was seen there |
| Given out automatically, Kept | What an administrator has written down with **Set up** |
| Free | Nobody knows a device there |

"Free" is no promise: a device can hide from scans. Send a ping and look at the DHCP server before you use an address. NetMedic does not read a DHCP server, and it changes nothing there. With a limit under **Set up**, an early warning comes when that much is taken.

### Phones

**Devices → Phones** shows every device of the kind "Phone". Phones come from GLPI, or you enter them like any other device. NetMedic needs no access to the telephone system, and it never signs in to a phone. So it cannot know if an extension is registered or if calls work, and it says so.

1. **Voice networks** (administrators): enter the network of your phones, such as 192.168.50.0/24, its voice VLAN and its gateway. While monitoring is on, each phone in it gets three pings at the interval that you choose. Phones in no voice network are listed, but not measured.
2. **Extensions**: NetMedic reads them from names such as "EXT. 2235", "x2235" or "Reception - 2235". If yours look different, add a rule: an example with `#` for the extension and `*` for any other text, such as `TEL-# *`. An extension can also be entered by hand. Mark those that several phones have on purpose as shared.
3. **Telephone provider** (administrators): who helps when it is not the network. This goes into the support report.

**The switch port** comes from Cisco Meraki, or from switches that are read with SNMP. With SNMP, a port with more than four devices behind it is not taken as the port of a phone, because another switch may be in between. After a phone was unplugged, its last port is shown.

**Diagnose Phone** takes a few seconds and changes nothing:

| Step | What is looked at |
|---|---|
| Inventory | GLPI, the extension, the addresses, another device with the same address |
| Network connection | Pings, answer time, loss, other phones in the same network, the gateway |
| Switch port | The switch, the link, errors, how often the link came and went |
| Power over Ethernet | Whether the port gives power, and how much. A phone with a power supply of its own is no fault |
| VLAN | Whether phone and port are in the VLAN of the voice network |
| Rest of the network | Other phones at the same switch, current outages |

A check that was not possible says so and never counts as passed. A phone that only ignores pings is not called faulty.

**Early warnings** come when a phone answers slowly or loses packets within an hour, and when one that used to answer was missed at three looks in a row. A phone that never answers pings gives no warning. Three or more phones of a network with the same trouble give one warning.

**Write a support report** makes a text for your telephone provider from a new diagnosis. Read it, change it, then copy it, save it, print it or open it in your mail program. Addresses, switch names and VLANs are left out unless you want them in it; names can be left out too. NetMedic sends nothing by itself.

**To go back to 1.17.0**, set `NETMEDIC_VERSION` to `1.17.0`. Everything goes on. Extensions, voice networks and measurements are not shown there, and are back when you return.

## Connections

NetMedic can work together with **Zabbix** (problems, hosts, measurements), **NetBox** (inventory), **GLPI** (assets), **Zoho Desk** (tickets), and with switches, UPSs and servers over **SNMP** (ports, health, traps). All of it is optional and off, and each reads only until
you allow more. How to set it up, what it needs in the other system, and what it can and cannot do is in a guide of its own: **[Connections](connections.md)**.

## Several locations

One NetMedic can show the state of others. Each location needs its own installation; one of them is the **main NetMedic**.

1. On the main NetMedic: **Locations → Add a location**. Enter a name and the address at which the other one reaches it, best one with `https://`.
2. Copy the **connection code**. It is shown once, and it contains the key of that location: treat it like a password.
3. On the other NetMedic: **Locations → Report to a main NetMedic**, paste the code, **Connect**. It sends a first report at once, and says so if that fails.

From then on the location sends a report every minute. **Only the location opens connections**, so nothing has to be opened in its firewall; the main NetMedic has to
be reachable from there, for example over your VPN. Do not make it reachable from the whole internet.

**What the page shows.** For each location the state, a health score for the last 24 hours (the one on the home page is for the last health check), the values of the last day and week, open incidents, and when the last report arrived;
all of them side by side; and whether an outage affects **one location or several**.

| State | Meaning |
|---|---|
| Online | It reports, and everything that is watched there works. |
| Degraded | It reports a problem, or something slow. |
| Delayed reporting | No report for more than 3 minutes. The values are marked as old. No message is sent. |
| Offline | No report for more than 5 minutes. That is an incident and a message. NetMedic cannot know whether the location itself has failed or only its connection, and says so. |
| Unknown | It has never reported, or it has no results yet. |
| Monitoring disabled | It reports, but monitoring is turned off there. |
| Maintenance | A planned maintenance is going on, here for this location or there for everything. What it reports is shown, and nothing is sent. |

After a restart of the main NetMedic nobody could report for a while. The time until "Offline" then begins with the start. For maintenance of a location, choose it under **Settings → Alerts → Maintenance**.

**How it is protected**

* Every report is signed with the key (HMAC-SHA256 over location, time and content), and so is every answer. A changed, repeated or forged report is refused.
* With `https://`, nobody can read the reports either. A certificate that you made yourself works: the connection code contains its fingerprint. After renewing such a certificate,
  make a new code.
* With `http://`, reports cannot be forged, but they can be read on the way. The location only uses it after you have allowed that.
* A report holds names, states, times and numbers. It holds no addresses, no notes, no accounts and no error texts.
* A location can only send its report. It cannot read anything from the main NetMedic, and the main one cannot start anything at the location.
* **Make a new code** makes the old one worthless at once. **Remove** also deletes the incidents and the calendar of that location here.

The clocks of the two servers may differ by 10 minutes at most. Up to 100 locations are possible. The main NetMedic keeps their incidents and
calendar in its own history; notes and solutions that you write there stay there.

| Setting | Key | Default | |
|---|---|---|---|
| Name of this installation | `site_name` | empty | For example Main office. It is shown on the pages and in messages. |
| Description | `site_text` | empty | For example the address of the building. It is shown on the page Locations. |
| Department | `site_department` | empty |  |
| A location counts as reporting late after so many minutes without a report | `site_late_after` | `3` | Its values are shown as old from then on, and no message is sent. 2 to 1440, at most the number below. |
| A location counts as offline after so many minutes without a report | `site_offline_after` | `5` | Each location reports once a minute. 3 to 1440. |
| When something stops working at another location | `alert_sites` | on | Turn this off if the locations send their own messages. |

## Notifications

The bell at the top opens the list of everything that happened: outages, recoveries, early warnings, unknown devices, backups, summaries. It works without
email or webhook, and holds nothing back. It can be filtered by kind, severity, location, department, device and date, by what is new, and by what still goes on.

* **What belongs together is one entry**: an outage, everything that failed because of it, and its end. The entry says what was the first cause, and leads to the incident, the device and the ticket.
* **Read** is personal. **Acknowledge** counts for everybody, and also acknowledges the incident that belongs to it.
* **Put off** hides an entry for an hour up to a week, only for you. After that it is new again. The list **Put off** shows what waits, and brings it back sooner.
* **What I follow** chooses which kinds, which severity and which locations the bell counts, only for you. Everything stays in the history, and **Also what I do not follow** shows it.
* During planned maintenance nothing is reported about what it covers.
* The same thing again within an hour is counted in the first entry instead of making another one.
* Notifications are deleted together with the detailed history.

**Quiet hours** hold back email and webhook messages, for example at night and on weekends. They are sent when the quiet hours are over; a problem that began and ended
in the meantime makes no message. You can let outages through.

**Summaries** tell every morning, or every Monday, how the last day or week was: uptime, incidents, open warnings. They are off until you turn them on.

| Setting | Key | Default | |
|---|---|---|---|
| Keep quiet at certain times | `quiet` | off | Messages then wait until the time is over. The notification center shows everything at once. |
| From | `quiet_from` | `22:00` |  |
| Until | `quiet_to` | `07:00` |  |
| Also all day on Saturday and Sunday | `quiet_weekend` | off |  |
| Send messages about outages even then | `quiet_urgent` | off | Everything else waits. |
| Daily summary | `digest_daily` | off | In the notification center, and as a message if email or a webhook is turned on. |
| Weekly summary, on Mondays | `digest_weekly` | off |  |
| Time of the summaries | `digest_time` | `08:00` |  |

## Reports

**Reports** makes them from what was recorded; it starts no test. Choose one, then the period and what it is about.

![A report with letterhead, findings and recommended actions](report.jpg)

| Report | Answers | Who |
|---|---|---|
| Executive network summary | How well did it work, what went wrong, what should be done? | everybody |
| Daily health report | How was this one day? | everybody |
| Weekly performance report | How fast was it, at which hours was it slow, and compared with the week before? | everybody |
| Monthly availability report | How much of the time did everything work, day by day? | everybody |
| Incident report | What happened in one incident, or in all of a period? | everybody |
| Location health report | How is one location? | everybody |
| Device health report | How is one device, or all important ones? | technicians |
| Network inventory report | What do we have, where, and what is missing in the list? | technicians |
| Warranty and age report | Which warranties end soon or are over, and how old are the devices? Needs GLPI | technicians |
| Telephone directory and inventory | Which phone has which extension, where is it, and where is it plugged in? | technicians |
| Telephone problems and gaps | Which phones have a fault, a double extension or missing details? | technicians |
| Telephone availability and connection | How often did the phones answer, how fast, and how many pings were lost? | technicians |
| Certificate expiration report | Which certificates have to be renewed, and when? | everybody |
| SNMP interface report | Which ports are busy, faulty or unstable? | technicians, with SNMP |
| Outage report | How often did something fail, how fast was it noticed and solved, what is unreliable, and how long was which location or department down? | technicians |
| Network changes | What was changed, when, and where is it known from? | technicians |
| Infrastructure health summary | Does it get better or worse from month to month? | technicians |
| Support ticket summary | How many tickets, how urgent, what is open? | technicians, with Zoho Desk |

* **Sent regularly**, below the list, sends any of them by [email](outages.md#reports-also-by-email).
* Each begins with a summary in plain English, the important findings, and what to do about them. Actions are only recommended for what was really found.
* Each says **how complete it is**: what share of the time was watched. If too little is known, it says so instead of giving a verdict.
* **Print or save as PDF** opens a page made for paper; the browser saves it as PDF. There are also a web page, text, a spreadsheet (CSV) if there is a table, and JSON.
* **Add the technical part** adds reasons and addresses. **Hide private details** replaces addresses, serial numbers and names of persons. Standard users always get the version without them.
* Logo, color and lines at the top and bottom come from [Branding](branding.md).

## Alerts

**Settings → Alerts.** Alerts are messages by email or webhook. They need monitoring to be on. Enter a channel, press **Save**, then **Send a test message**.

**Email.** A mail server with STARTTLS (port 587) or TLS (port 465). Without encryption no password is accepted. Changing the server or the user
name asks for the password again.

**Webhook.** Choose what the receiver understands:

| Format | What is sent |
|---|---|
| Slack, Mattermost or Google Chat | `{"text": "..."}` |
| Discord | `{"content": "..."}`; mentions are switched off |
| Microsoft Teams (workflow) | a message with an adaptive card, for the workflow "Post to a channel when a webhook request is received" |
| Plain text | the text, and the title in the header `Title`, as ntfy understands it |
| JSON | see below |

```json
{"source": "netmedic", "version": "1.7.1", "host": "server1", "time": 1798761600.0, "title": "NetMedic: The router does not answer", "text": "...",
 "events": [{"event": "problem", "kind": "down", "target": "Router", "part": "gateway", "start": 1798761540.0, "end": null, "also_affected": ["Internet"]}]}
```

`event` is `problem`, `reminder` or `recovered`, with `kind` `down` or `slow`; or `warning`, `unknown device`, `unexpected` (a device is on although it should be off), `summary` or `test`,
which have fields of their own. An event from another location also has `location`. Times are seconds since 1970. With a **secret**, the header
`X-Netmedic-Signature` is `sha256=` and the HMAC-SHA256 of the body in hexadecimal. The receiver has to answer with a 2xx status; redirects are not followed.

**What keeps the number of messages low**

* **One cause, one message.** If the router fails, the internet and every service behind it fail too. You get one message about the router, which names the
  rest. Before a service is blamed, NetMedic tests the router, the internet and the name lookup again.
* Problems that begin within a few seconds of each other are one message.
* **At most 4 messages per hour about the same part.** The last one says that further ones are held back.
* **Wait before the first message** ignores problems that end by themselves sooner.
* **Maintenance windows**: once, daily or weekly, for everything, for some parts or for a location; or **Start maintenance now**. Tests go on, messages do not. A
  problem that is still there when the window ends is reported then.
* A recovery is only reported for a problem that was reported.

If a message cannot be delivered, because the internet itself is down for example, NetMedic tries again for a day, at growing intervals up to an hour. The list **Recent
messages** shows what was sent, what waits, and why.

| Setting | Key | Default | |
|---|---|---|---|
| When something stops working | `alert_down` | on |  |
| When a connection is slow or loses data | `alert_slow` | off |  |
| When it works again | `alert_recovery` | on | Only for problems that a message was sent about. |
| Wait before the first message (minutes) | `alert_after` | `0` | Problems that end sooner are recorded, but no message is sent. 0 to 1440. |
| Messages about the same part per hour at most | `alert_max` | `4` | Keeps an unstable connection from filling your inbox. 1 to 60. |
| When there is an early warning | `alert_warnings` | off | For example, a certificate that expires soon. |
| When a scan finds an unknown device | `alert_devices` | off | For important devices, you choose in the list of devices. |
| Remind while a problem lasts, every (hours) | `alert_remind` | `0` | 0 sends no reminders. 0 to 168. |
| Send the weekly report by email | `alert_weekly` | off |  |
| Send the monthly report by email | `alert_monthly` | off |  |

Channels and maintenance windows are kept in `alerts.json`, which only the user that runs NetMedic can read. It contains the password of the mailbox, because NetMedic has to sign in with it:
use an account that can do nothing but send. The settings page never shows the password, the secret or the webhook address again, only whether they are set, and the host of the webhook.

## Settings

**Settings → Server.** The settings of [monitoring](#settings-of-the-monitoring), [alerts](#alerts), [devices](#devices), [locations](#several-locations) and [backups](#backup-and-restore) are on their own pages. All are kept in `settings.json` in the data folder, where only changed ones are written, with the keys below.
The server checks each value; a damaged one falls back to its default.

### General

| Setting | Key | Default | |
|---|---|---|---|
| Interface for new visitors | `mode` | Simple | Everybody can switch; the browser remembers it. Choices: `simple`, `technician`, `advanced`. |
| Theme for new visitors | `theme` | Same as the device | Choices: `system`, `light`, `dark`. |
| Time zone | `timezone` | empty | For example America/Chicago. Empty: each visitor's own time zone; in reports, the server's. |
| Date and time format | `time_format` | Same as the device | Choices: `local`, `24`, `12`. |
| Time limit of one connection test (seconds) | `timeout` | `5` | Used by guided tests and saved services without their own limit. 1 to 30. |
| Connection stability test | `duration` | 1 minute | The length that is suggested first. Choices: `60`, `300`, `900`, `1800`. |

### Diagnostics

| Setting | Key | Default | |
|---|---|---|---|
| Offline mode | `offline` | off | Test only the local network. Health checks and guided tests contact nothing on the internet, and no public DNS server is asked. |
| Which DNS servers may be asked | `dns_policy` | Public servers only when a technician asks for them | Applies to every tool. Names are never sent to public servers automatically unless you choose "Allow public DNS comparison". Choices: `ask`, `internal`, `approved`, `public`, `offline`. |
| Approved DNS servers | `dns_approved` | empty | Addresses. Used with "Approved DNS servers only". |
| Internal DNS servers | `dns_internal` | empty | Asked as well when a name in an internal domain does not resolve. |
| Internal domains | `internal_domains` | empty | For example corp.example.com. Names in them are never sent to public DNS servers. |
| Addresses that prove internet access | `internet_targets` | `1.1.1.1`, `8.8.8.8` | On an internal network, enter servers that should always answer. |
| TCP port to try on them | `internet_port` | `443` | 1 to 65535. |
| Website that proves name lookup and HTTPS | `test_name` | `www.google.com` | On an internal network, enter an internal site. |
| Address that reveals a captive portal | `portal_url` | `http://connectivitycheck.gstatic.com/generate_204` | It must answer with status 204 and no content. |
| Time server | `ntp` | `pool.ntp.org` |  |
| Parts of the complete health check | `health_checks` | all but saved services | Cable, address, routing and gateway are always tested. Choices: `internet`, `ipv6`, `dns`, `transport`, `web`, `clock`, `services`. |
| Show the network health score | `score` | on |  |
| Websites that standard users may test | `website_access` | Any public website | Internal addresses always have to be approved below. Choices: `public`, `approved`. |
| Approved test destinations | `approved` | empty | Names, *.example.com, addresses or networks such as 10.0.5.0/24 that standard users may enter themselves. |
| Enable Live Terminal | `terminal` | off | [Live Terminal](../LIVE-TERMINAL.md): guided, read-only diagnostics for everybody who may run guided tests, also without HTTPS. |
| Allow saved SSH connections in the Live Terminal | `terminal_ssh` | off | Only for administrators, only over HTTPS, and only to known devices. |
| End an SSH session after so many minutes without typing | `terminal_idle` | `10` | 1 to 240. A connection can have a shorter time of its own. |
| End every SSH session after so many minutes | `terminal_longest` | `60` | 5 to 1440. |
| Keep an SSH session for so many seconds when its page is gone | `terminal_grace` | `60` | So that a reload does not end it. Signing out ends it at once. |
| Addresses that SSH may never reach | `terminal_blocked` | empty | For example another address of the Docker host. The server of NetMedic itself is always refused. |

### Thresholds

| Setting | Key | Default | |
|---|---|---|---|
| Delay to the internet: good up to (ms) | `latency_good_ms` | `80` | 1 to 5000. |
| Delay to the internet: warn above (ms) | `latency_warn_ms` | `200` | 1 to 5000. |
| Delay to the router: warn above (ms) | `gateway_warn_ms` | `50` | 1 to 5000. |
| Jitter: warn above (ms) | `jitter_warn_ms` | `30` | 1 to 1000. |
| Packet loss: a problem from (%) | `loss_bad_percent` | `5` | Anything above 0 is a warning. 1 to 100. |
| Name lookup: good up to (ms) | `dns_good_ms` | `100` | 1 to 5000. |
| Name lookup: warn above (ms) | `dns_warn_ms` | `300` | 1 to 5000. |
| Certificate: warn before it expires (days) | `cert_warn_days` | `14` | 1 to 365. |
| Home page: a result is current for (minutes) | `fresh_minutes` | `60` | Older results are shown as "Not tested". 1 to 10080. |

### Privacy

| Setting | Key | Default | |
|---|---|---|---|
| Hide private details in reports | `redact_reports` | on | Public addresses, MAC addresses and the host name. Reports of standard users always hide them. |
| What is stored about a run | `store_output` | Result and technical output | Passwords, tokens and sensitive parts of web addresses are never stored. Choices: `full`, `summary`, `none`. |
| Delete stored runs after (days) | `history_days` | `30` | 1 to 3650. |
| Stored runs at most | `history_runs` | `200` | 10 to 2000. |
| Delete captures, logs and report files after (days) | `file_days` | `0` | 0 keeps them until somebody deletes them. 0 to 3650. |

An example `settings.json` for a company network:

```json
{
 "dns_policy": "internal",
 "dns_internal": ["10.0.0.53"],
 "internal_domains": ["corp.example.com"],
 "website_access": "approved",
 "approved": ["*.example.com", "10.0.5.0/24"],
 "timezone": "America/Chicago"
}
```

The command line uses the same settings when `NETMEDIC_SETTINGS` names the file, or `NETMEDIC_DATA` names the data folder.
In the container that is already so.

## DNS policy

| Choice | What is asked |
|---|---|
| Public servers only when a technician asks for them | The default. The servers of this system, and public ones only for `dns --compare`, `--trace` or a server that somebody names. |
| Internal DNS only | Only private addresses, the servers of this system and your internal DNS servers. |
| Approved DNS servers only | Only the servers on your list. |
| Allow public DNS comparison | A public server is also asked by itself when a public name does not resolve. |
| Offline | No public servers at all. |

Internal names are never sent to a public server automatically, whatever you choose. Internal means: a name without a dot, a
name in an internal domain or in a search domain of the server, and endings such as `.local`, `.lan`, `.internal` and `.home.arpa`.

## Isolated networks

The interface needs nothing from the internet: no fonts, scripts or images from elsewhere. For the tests, choose one:

* **Offline mode**: only cable, address, router and local services are tested. Internet, public DNS and websites count as "not tested",
  never as failed.
* **Your own targets**: enter servers of your network under *Addresses that prove internet access*, *Website that proves name lookup*,
  *Address that reveals a captive portal* and *Time server*. Then the complete check runs against them.

## Restricted servers

Some containers, sandboxes and services forbid programs to read the network settings of the system (*Netlink*). **Settings → System health** then has a line "Network settings of this server: Cannot be read".

| Works | Does not work there |
|---|---|
| guided tests, health checks, monitoring, ping, ports, DNS, websites, certificates, SNMP, all connections, incidents, reports | the state of cable, address and router of this server; the commands `route`, `neigh`, `links`, `mtu`, `watch`, `snapshot`, `arp`; What Changed? |

What cannot be looked at counts as "not tested", never as failed. The commands say why and end with exit code 2.

The `compose.yaml` of NetMedic allows it. If you see the line anyway:

* **Docker with a seccomp profile of your own**: allow `socket` for the family `AF_NETLINK` (16), as the standard profile does.
* **A systemd service**: `RestrictAddressFamilies=` has to contain `AF_NETLINK` beside `AF_INET`, `AF_INET6` and `AF_UNIX`.
* **gVisor, some hosted containers**: they offer only a part or nothing of it, and it cannot be turned on. Use a normal container or a virtual machine if you need these parts.

Without the privilege `NET_RAW`, ping works only where the system lets everybody send it (`net.ipv4.ping_group_range`). Without `NET_ADMIN`, the firewall cannot be read. The result names what is missing.

## Guided tests

| Test | In a terminal | What it does |
|---|---|---|
| My internet is not working | `netmedic solve internet` | Cable, address, router, internet, name lookup and websites, in that order. |
| My internet is slow | `netmedic solve slow` | Delay, jitter and loss to the router and the internet, packet size, name lookup, and a website. |
| I cannot access a website | `netmedic solve website URL` | The name, all of its addresses, the port, the certificate and the page. |
| My email is not working | `netmedic solve email HOST` | The mail server on its usual ports, or the webmail page. |
| My printer is not working | `netmedic solve printer HOST` | The printer and its printing ports. |
| I cannot access a shared folder | `netmedic solve share HOST` | The file server and port 445. |
| My connection keeps dropping | `netmedic solve drops --minutes 5` | Watches the router, the internet and name lookup, and records interruptions. |
| My phone calls are breaking up | `netmedic solve calls` | Delay, jitter and loss with small packets, and an estimate of the call quality. |
| My VPN is not connecting | `netmedic solve vpn HOST` | The VPN server, and the systems behind it if you saved them. |
| I cannot access an application | `netmedic solve app HOST:PORT` | The program, or a saved service with `--service "NAME"`. |
| Run a complete health check | `netmedic solve health` | Everything, with the health score. |

Reports for IT are made from a finished run. No test signs in anywhere, changes anything, or scans a network.

## Results

| Status | Meaning | Exit code |
|---|---|---|
| Healthy | Everything that was tested works. | 0 |
| Attention Needed | It works, with a warning. | 0 |
| Problem Detected | Something does not work. | 1 |
| Incomplete | A needed part could not be tested. | 0 or 1 |
| Stopped | Canceled. | 0 or 1 |
| Unable to Run | Wrong input, or a missing privilege. | 2 |

The exit codes are those of earlier versions. Scripts that need the difference read `status` from `--json`.

How sure a finding is: **Confirmed** was measured directly. **Likely** is the usual reason for what was seen. **Possible** is one of
several reasons. **Unknown** means that the tests do not tell.

How answers of web servers are judged, everywhere in NetMedic:

| Answer | Judged as |
|---|---|
| 2xx, 3xx | working |
| 401, 407 | working: it asks you to sign in |
| 403 | warning: access denied |
| 404, 410 and other 4xx | problem if you entered that page, otherwise a warning |
| 429 | warning: too many requests |
| 5xx | problem on the server |

For a saved website, the expected status that you entered is used instead.

## Health score

The score starts at 100. Each part has a weight:

| Part | Weight |
|---|---|
| Network connection | 15 |
| Interface errors | 5 |
| Router | 20 |
| Internet access | 20 |
| Name lookup | 10 |
| Delay | 10 |
| Packet loss | 10 |
| Websites and services | 10 |

1. A part that was not tested is left out and named, and never counts as failed. The weights of the others are scaled to 100.
2. A failure costs the whole weight of its part, a warning 40 percent of it.
3. Delay, packet loss and slow name lookup cost more the worse they are: nothing up to the "good" limit, everything from the "warn" limit,
   and a share in between. For packet loss the range goes from 0 to the limit for a problem.
4. With any failure the score is at most **49**. When the cable, the address, the router or the internet is down, it is at most **20**.
5. There is no score when less than half of the weight was tested, or the basic connection was not tested.

Example: everything is tested and works, but the delay to the internet is 140 ms. Good is up to 80 ms and the warning starts at 200 ms, so
half of the 10 points for delay are taken off: `100 - 10 x (140 - 80) / (200 - 80) = 95`.

The clock and IPv6 have no weight of their own: a warning about them is shown next to the score, and a failure limits it.

A score from 90 is good, unless a part has a warning; from 50 it is fair; below that it is poor. The result page lists every deduction.

## Privacy and reports

Removed always, before anything is shown again, stored, logged or put into a report: passwords and names in web addresses, values of
sensitive parts such as `token=` or `key=`, long random parts of a path, cookies, and authorization headers. The test itself uses the
address as it was entered.

Hidden in reports while **Hide private details** is on: public addresses, MAC addresses, and the names of the server and of tested public
hosts. They become `PUBLIC-IP-1`, `MAC-1`, `HOST-1`, and stay the same within one report. Private addresses such as 10.0.0.1 are hidden
in the standard report too, but stay in the technician report, because IT needs them. Read the preview before you share a report: no program recognizes every secret, for example in a description that
somebody typed.

## Backup and restore

**Settings → Backup.** A backup is one file with everything that people entered: settings, saved services, devices with their maintenance history, locations, maintenance windows,
baselines, accounts, own roles with the ways to sign in, connections, favorites, branding with its pictures, dashboards and wallboards, what was entered and arranged on the network map, the status page with its announcements, and notes about devices. The monitoring history with incidents, notifications and stored runs can be added; tickets, the traffic of ports, traps and the list of changes in other systems belong to it. Captures, the access log and the main password are never in it.

**Passwords are left out** unless you ask for them: those of accounts and their second step, the account for the directory, the secret of single sign-on, the mailbox and the webhook, the keys of locations, the tokens and passwords of connections, and the screens of wallboards, which then have to be connected again. Who uses a device, as GLPI says, is left out as well. A backup with them must be encrypted.

**Encryption** is done by the Python package [cryptography](https://cryptography.io) (scrypt and Fernet), with a password of at least 12 characters. The Docker image contains it. The
single file needs it on the server, for example `apt install python3-cryptography`; without it everything else works, and encrypted backups say what is missing. An encrypted
backup may have up to 200 MB. **Nobody can open it without the password**, so keep that somewhere else.

**By schedule**: every day or every Monday, always without passwords. Old ones are deleted as set. If one fails, there is a notification, and NetMedic tries again within an hour.

Backups are kept in the folder `backups` in the data folder. If that disk fails, they are gone too: download one from time to time, or put the folder on another disk with the environment variable
`NETMEDIC_BACKUPS`. In `compose.yaml`:

```yaml
    environment:
      NETMEDIC_BACKUPS: /backups
    volumes:
      - data:/data
      - /mnt/other-disk/netmedic:/backups
```

**To restore**, choose a backup or upload one. NetMedic checks every file in it, refuses a damaged one or one from a newer version, and shows **what would change** before anything happens. Choose the
parts that you want. If the status page would become public with it, the preview warns you. The present state is saved as a **safety backup** first; if the restore fails half way, that is put back by itself. The last five safety backups stay on the server and cannot be
downloaded, because they contain the passwords. After restoring a backup without passwords, the ones that are in use now are kept where they still fit; the page names what has to be entered again.

| Setting | Key | Default | |
|---|---|---|---|
| Make a backup by itself | `backup_every` | Never | Without passwords. It is kept on this server; copy it elsewhere from time to time, or put the folder for backups on another disk. Choices: `0`, `1`, `7`. |
| At | `backup_time` | `02:30` |  |
| With the monitoring history | `backup_history` | off | The backup becomes much larger. |
| How many of them are kept | `backup_keep` | `14` | The oldest are deleted. Backups that you make by hand stay. 1 to 365. |

Copying the whole data folder works too: stop NetMedic first, or leave out `monitor.db`.

## System Health

**Settings → System health**, also for technicians, shows how NetMedic itself is: version, how long it has been running, whether monitoring works and when the last test was, size of the database, free disk
space, the last backup, the locations, and its own errors and warnings of the last 60 days. The same errors are in the log of the container. For a check from outside, `/healthz` answers without signing in.

## How large it can get

Measured for 1.8.0 with made-up devices and a history of 30 days on one ordinary computer. The time is that of the server for the first person who asks, in milliseconds; what somebody else has just asked for is quicker.

| | 100 devices | 500 | 1,000 | 5,000 |
|---|---|---|---|---|
| Home | 2 | 2 | 2 | 2 |
| List of devices, one page | 2 | 5 | 10 | 44 |
| Page of a device | 3 | 10 | 21 | 94 |
| Search | 7 | 11 | 15 | 31 |
| Network map | 31 | 54 | 83 | 322 |
| Dashboard for network administrators | 39 | 65 | 80 | 253 |
| Dashboard for the management | 96 | 91 | 87 | 119 |
| Executive network summary | 48 | 53 | 59 | 104 |
| Network inventory report | 15 | 73 | 145 | 534 |
| Memory of the program | 55 MB | 58 MB | 60 MB | 85 MB |

In the browser, the map of 5,000 devices opened in 0.3 seconds; saving all of it as one picture took 2.6 seconds. A wallboard that ran for five hours on an accelerated clock needed 1.5 instead of 1.3 MB of memory at the end, with the same number of timers.

The list takes up to 5,000 devices. On a small server everything takes longer; a test from the network itself, such as looking which devices are there, depends on how many answer.

### Clusters

Measured for 1.12.0 with 3 simulated clusters (20 nodes, 500 guests, 150 disks of Ceph), 2 backup servers with 5 datastores and 830 groups of backups, together with 5,000 devices, 300 of them watched:

| | |
|---|---|
| Read a cluster of 12 nodes, 330 guests and 100 disks | 1.2 seconds, in the background |
| Read a backup server | 0.1 to 0.2 seconds, in the background |
| Overview, list of guests, page of a guest, Ceph, backup protection | 70 to 110 ms |
| Capacity planning over 90 days | 54 ms |
| Dashboard *Virtualization* | 141 ms |
| `virt.db` with 14 days of hours and 90 days | 124 MB |
| Memory of the program | 108 MB |

### Cisco Meraki

Measured with a simulated network of 100 switches with 48 ports, 100 access points and 5,000 clients (clients and failures: almost 7,000 clients and 6,000 failing devices):

| | |
|---|---|
| Overview | 0.1 seconds |
| Search of the clients | 0.2 seconds |
| Failed wireless connections | 0.4 seconds |
| Page of a switch, search for everything, Trace Connection | 0.2 seconds |
| Each widget | below 0.2 seconds |

How long a synchronization takes depends on Meraki and on the limit of requests per second. It runs in the background. The Integration Health Center shows how long it took, and how many requests were made.

### From 1.7.0 to 1.7.1

Measured with 1,000 devices, 200 of them watched, 10 locations and a history of 60 days (70 MB) on one ordinary computer, both versions with the same data and one after the other. The time is that until the whole answer has arrived, on the server itself:

| | 1.7.0 | 1.7.1 |
|---|---|---|
| Small answers, such as the bell or the settings | 44 ms | below 1 ms |
| Monitoring, 24 hours | 36 ms | 8 ms |
| Monitoring, 30 days | 134 ms | 126 ms |
| Calendar | 80 ms | 6 ms |
| Locations | 144 ms | 53 ms |
| System health | 148 ms | 3 ms |
| Everything about one device | 52 ms | 9 ms |
| Early warnings, in the background | 139 ms | 116 ms |
| Tidying up, once an hour | 54 ms | 7 ms |

Memory stayed at about 50 MB, also over 40,000 results in a row. `python3 tests/measure.py --devices 1000 --watched 200` measures it on your own computer, with made-up data in a folder of its own.

## Data

Everything is in the data folder: `/data` in the container (the `data` volume), or the folder given with `--data`. The files are readable only for the user that runs NetMedic.

| File | Contents |
|---|---|
| `settings.json` | changed settings |
| `services.json` | saved services |
| `accounts.json` | names, roles, limits and password hashes, **with the secrets of the second step** |
| `access.json` | own roles, rules, blocked names, and the settings of the directory and of single sign-on, **with their password and secret** |
| `access.db` | the access log (SQLite) |
| `favorites.json` | favorites |
| `terminal.db` | the SSH connections, presets and favorites of the Live Terminal, and its logins, encrypted (SQLite) |
| `terminal.key` | the key of these logins, unless `NETMEDIC_VAULT_KEY_FILE` names another file. **Whoever has both files has the logins.** |
| `password` | the main password, only if NetMedic made it up |
| `history/` | stored runs |
| `monitor.db` | the monitoring history, incidents, notifications, devices, locations **with their keys**, reports and messages (SQLite). `monitor.lock` next to it is empty. |
| `monitor-before-1.5.0.db` | a copy of `monitor.db` from before the upgrade, deleted after 30 days |
| `baselines/` | known good baselines |
| `alerts.json` | mail server, webhook and maintenance windows, **with their password and secret** |
| `reporting.json` | the main NetMedic that this one reports to, **with the key** |
| `zabbix.json`, `netbox.json`, `glpi.json`, `desk.json`, `snmp.json`, `traps.json`, `logs.json`, `traffic.json` | the connections, **with their tokens and passwords**; each only when it is used |
| `connect.db` | what was read from other systems, **with the names of users from GLPI**, what was taken over from GLPI, tickets, ports with their traffic, traps, and the list of changes (SQLite); only when a connection is used |
| `logs.db` | the log messages of devices (SQLite); only when they are received. It is not in the backups, and never grows beyond the size in the settings |
| `traffic.db` | which device used how much, and with whom it was connected (SQLite); only when reports about the traffic are received. It is not in the backups, and never grows beyond the size in the settings |
| `dash.db` | branding with its pictures, dashboards, wallboards with a hash of each screen, the network map, the status page, notes about devices, what each person follows and has put off, and values of processor, memory and temperature for 31 days (SQLite) |
| `setup.json` | whether the setup assistant is done |
| `backups/` | backups |
| `files/` | captures, logs and report files |
| `netmedic/snapshots/` | snapshots |

In Docker the folder is a volume, so it survives restarts, updates and a new container. `docker compose down -v`, or removing the volume in Portainer,
deletes it. If `monitor.db` is ever damaged, NetMedic keeps it under another name, begins a new one, and everything else goes on.

## Upgrading

From 1.7.1 or any earlier version, nothing has to be converted by hand. Everything that is stored stays where it is.

1. **Portainer**: open the stack, **Pull and redeploy**, turn on **Re-pull image and redeploy**, then **Update**.
   **Compose**: `docker compose pull && docker compose up -d`.
   **Single file**: replace the file, or run `sudo sh install.sh` from the new version, and restart `netmedic web`.
2. Reload the page in the browser and sign in with the same password as before.
3. What you turned on before stays on, and everything new that contacts somebody or sends something is off: speed test, scans, scheduled backups, summaries, quiet hours, other locations, connections.

**Coming from 1.13.0**: nothing has to be done. `meraki.db` gets additional tables at the first start and keeps its format; nothing that is there is converted. The first synchronization takes a little longer, because failed wireless connections of the last week are read. Alerts that were over long ago move to *Historical*.

**Coming from 1.12.1**: nothing has to be done, and no file is converted. [Cisco Meraki](meraki.md) is off, and has an entry in the menu only after somebody has connected it; until then nothing new runs. The file `meraki.db` is made with the first connection. New for everybody: **Trace Connection** on the page of a device, and next steps below the hits of the search.

**Coming from 1.11.0**: nothing has to be done, and no file is converted. There is a new entry in the menu only after you have connected a [Proxmox cluster or backup server](virtualization.md); until then nothing new runs. The file `virt.db` is made with the first connection.

**Coming from 1.9.2 or any 1.8 or 1.9**: nothing has to be done. `monitor.db`, `dash.db` and `connect.db` get additional tables at the first start and keep their format; nothing that is there is converted. The first reading of each connection is the beginning of the history of changes, so it reports no changes. The search for a common cause is on; the escalation is off.

**Coming from 1.7.1**: nothing has to be done. What you will notice:

* The pages look different: a menu at the side, a search at the top, new colors. Every address that you had saved still works.
* There is a third mode, **Technician**. Whoever used Simple or Advanced stays there.
* Reports have a page of their own in the menu. Those of finished weeks and months are still there, with the same numbers.
* There is a new file, `dash.db`. `monitor.db` keeps its format, and `connect.db` gets three new tables, which 1.7.1 ignores.
* The status page is private, no screen is connected and nothing is shared until somebody does it. GLPI is off.

**Coming from 1.7.0**: nothing has to be done, and all files keep their format. Availability of the last days can differ a little from before, because it is [counted more exactly](#how-availability-is-counted); days older than the detailed history keep their old numbers.

**Coming from 1.6.0**: nothing changes until you turn on a connection. The history keeps its format.

**Coming from 1.5.0**: the history keeps its format, accounts keep their passwords, and everything new for signing in is off. Everybody has to sign in again once, as after every restart.

**Coming from 1.4.0 or earlier**: at the first start NetMedic brings `monitor.db` to the new format in one step, after making a copy of it (`monitor-before-1.5.0.db`). If that fails, the old file is unchanged and the Monitoring page says why.
The early warnings and the look at devices from the list run while monitoring is on. The image is larger than before (about 116 instead of 78 MB), because of the package for encrypted backups.

What you may notice, coming from 1.2.0 or earlier:

* The home page starts in Simple mode. Press **Advanced** at the top, or change the start for everybody in the settings.
* `netmedic check URL` now tests exactly that page. It ends with exit code 1 when the page is missing or the server reports an error.
* Runs that an older version showed are not taken over, because it kept them only in memory.

**Before an upgrade**: make a backup under **Settings → Backup** and download it. For a copy of everything, including the key of the stored SSH logins, stop the container and copy the volume. Portainer shows its name under **Volumes**; for a stack called `netmedic` it is `netmedic_data`:

```sh
docker stop netmedic
docker run --rm -v netmedic_data:/data:ro -v "$PWD:/copy" alpine tar czf /copy/netmedic-data.tar.gz -C /data .
docker start netmedic
```

Keep this file in a safe place: whoever has it can read the stored logins. **To bring it back**, stop the container, and write it into the volume. This replaces everything that is stored now:

```sh
docker stop netmedic
docker run --rm -v netmedic_data:/data -v "$PWD:/copy:ro" alpine sh -c 'find /data -mindepth 1 -delete && tar xzf /copy/netmedic-data.tar.gz -C /data'
docker start netmedic
```

**To go back to an earlier version**, set `NETMEDIC_VERSION` of the stack to it, for example `1.11.0`, and update the stack with **Re-pull image** on. The volume stays. What to know about each version:

**To go back to 1.13.0**, set `NETMEDIC_VERSION` to `1.13.0`. Everything goes on. Failed connections, findings, and what was decided about alerts and clients are not shown there, and are back when you return. The settings that 1.13.0 does not know are ignored there, and have their usual values again after the return.

**To go back to 1.12.1**, set `NETMEDIC_VERSION` to `1.12.1`. Everything goes on. Cisco Meraki is not read there, and its files (`meraki.json`, `meraki.db`) stay in the volume for your return. Incidents of Meraki devices that are open end there, because nobody watches them. A dashboard shows an empty place where a widget about Meraki was. 1.12.1 cannot read a backup that contains Cisco Meraki; use one that was made before the update.

**To go back to 1.12.0**, set `NETMEDIC_VERSION` to `1.12.0`. Everything goes on, and no address is lost. The history of addresses, trusted networks and web addresses of devices are not shown there, and are back when you return. Phones still get their addresses from GLPI there; other equipment keeps those that it has. 1.12.0 may refuse a backup made by 1.12.1 that contains trusted networks or addresses from GLPI; so make a backup before the update, and keep it.

**To go back to 1.11.0**, set `NETMEDIC_VERSION` to `1.11.0`. Everything goes on. Clusters and backup servers are not read there, and their files (`pve-*.json`, `pbs-*.json`, `virt.db`, `protection.json`, `virtual.json`) stay in the volume for your return. Incidents of clusters that are open end there, because nobody watches them. Dashboards show empty places where the new widgets are. 1.11.0 cannot restore a backup made by 1.12.0 that contains a connection to Proxmox; one without can be restored.

**To go back to 1.9.2**, set `NETMEDIC_VERSION` to `1.9.2`. Everything goes on. Dependencies entered by hand, the history of changes, technicians and severities of outages and regular reports are not shown there, and are back when you return. What happened in between is missing in the history of changes. A dashboard shows an empty place where 1.9.2 does not know the widget.

**To go back to 1.9.1**, set `NETMEDIC_VERSION` to `1.9.1`. Everything goes on, also the stored SSH connections and logins.

**To go back to 1.9.0**, set `NETMEDIC_VERSION` to `1.9.0`. Everything goes on. 1.9.0 leaves the stored SSH connections alone, and they are there again after the next upgrade. It cannot restore a backup that contains them.

**To go back to 1.8.2**, set `NETMEDIC_VERSION` to `1.8.2`. Everything goes on, with the mistakes named in the [changelog](../CHANGELOG.md). 1.8.2 cannot restore the connections of a backup made by 1.8.3 while *Import only devices with network information* was turned on.

**To go back to 1.8.1**, set `NETMEDIC_VERSION` to `1.8.1`. Everything goes on, and imported devices stay in the list. 1.8.1 looks for all devices whose hardware address it knows, also for imported ones, and calls those that it has never seen *Not known*. It cannot undo an import; if you want to, do that first. It also cannot restore a backup of 1.8.2 or 1.8.3 that contains imported devices.

**To go back to 1.8.0**, set `NETMEDIC_VERSION` to `1.8.0`. Everything goes on, but **Connect to GLPI** does not work there.

**To go back to 1.7.1**, set `NETMEDIC_VERSION` to `1.7.1`. Everything goes on. Dashboards, wallboards, branding, map, status page and notes about devices are not shown there, and GLPI is not used; values that were taken over into name, kind, location, department and description stay. All of it is back when you return.
Own roles go on without the permissions that 1.7.1 does not know; if you change something under **Accounts and access** there, give them again later. Whoever had chosen Technician mode sees Simple mode there.
1.7.1 cannot restore a backup made by 1.8.0 that contains something of GLPI, branding, dashboards, wallboards, the map, the status page or notes about devices, or kinds of devices that are not reported as missing in NetBox.

**To go back to 1.7.0**, set `NETMEDIC_VERSION` to `1.7.0`. Everything goes on, with the mistakes named in the [changelog](../CHANGELOG.md).

**To go back to 1.6.0**, set `NETMEDIC_VERSION` to `1.6.0`. History, accounts and settings go on. The connections are not used there, and are back when you return, with everything they had stored. Two things to know about backups: 1.6.0 cannot restore a
backup made by 1.7.0 or 1.7.1 that contains connections, or devices that came from Zabbix or NetBox. And as long as such devices are in the list, a backup made by 1.6.0 itself cannot be restored in 1.6.0; 1.7.0 can.

**To go back to 1.5.0**, set `NETMEDIC_VERSION` to `1.5.0`. The history goes on. That version knows no own roles, limits, blocks, last days and second steps. So that nobody gets in without them, **accounts with any of these do not work there**, and people of a
directory or with single sign-on cannot sign in. They are back when you return to 1.6.0 or later, unless you change an account in 1.5.0 meanwhile: that writes the list without them. A backup made by 1.6.0 or later cannot be restored in 1.5.0.

**To go back to 1.4.0**: set `NETMEDIC_VERSION` to `1.4.0`. The same holds for accounts, and everything else works except the monitoring history: 1.4.0 says that it was written by a newer version, leaves it alone, and records nothing.
It is complete again when you return. To record in 1.4.0 meanwhile, stop NetMedic, move `monitor.db` (and `monitor.db-wal`, if there is one) elsewhere, and rename `monitor-before-1.5.0.db` to `monitor.db`; what was recorded since the upgrade is then missing.
If you save settings in 1.4.0, those that only later versions know are lost. In 1.3.0 there is no monitoring, and in 1.2.0 there are no accounts either, only the main password.

## Troubleshooting

| You see | Reason and remedy |
|---|---|
| "Your session has ended" | 12 hours without use, a restart, or a changed account. Sign in again; you return to the same page. |
| Nobody can sign in with an account | `accounts.json` is damaged. The main password still works; save the accounts again. |
| "Wrong name or password", but both are right | **Access log** says why: blocked, ended, not in a group, or an expired Windows password. The sign-in page does not, because it would help somebody who is guessing. |
| The directory test: "authority that is not known" | Paste the certificate of the authority that signed the certificate of the server, not that of the server. |
| The directory test: "another name" | Enter the server by the name that is in its certificate. |
| A number from the app is always wrong | The clock of the phone or of the server is off. Turn on automatic time on both. |
| Single sign-on: "NetMedic has no role for you" | The access log shows the groups that the provider sent. Compare them with the list, letter by letter. |
| The provider complains about the redirect URI | Register the address that NetMedic shows, including `https://` and the port. |
| Everybody has the same address in the access log | NetMedic is behind a proxy. Enter it under **Rules → Trusted proxies**. |
| Forgotten main password | Set a new `NETMEDIC_PASSWORD` and deploy again. A made up one is in the file `password` in the data folder. |
| "... is not an approved destination" for a standard user | Save it as a service, or add it to **Approved test destinations**. |
| A test is "Incomplete" | The result names what is missing. Often it is a privilege: the container needs `NET_RAW` and `NET_ADMIN`. |
| "NetMedic may not read the network settings of its own server" | The system forbids it. See [Restricted servers](#restricted-servers). |
| "Not Tested" on the home page | No current result. Run the health check. Results count as current for 60 minutes, and only while the router and DNS servers stay the same. |
| Monitoring has gaps | NetMedic was not running or was stopped then. A gap counts neither as up nor as down. |
| "The history was written by a newer version of NetMedic" | An older version is running on the data of a newer one. Update it, or see [Upgrading](#upgrading). |
| A location is "Delayed reporting" again and again | Its connection drops reports, or its server is very busy. The number of minutes is a setting on the page **Locations**. |
| A location is offline, but works | Its NetMedic cannot reach the main one. Its page **Locations** says why: the address, the certificate, the clock, or a code that was replaced. |
| "The clocks of the two servers differ" | Turn on time synchronization (NTP) on both. |
| No early warning although something gets slower | A trend needs at least 7 days that were watched for more than half, and a clear difference between the first and the last days. |
| "Encrypted backups need the Python package cryptography" | Install it on the server (`apt install python3-cryptography`, `dnf install python3-cryptography`), or use the Docker image. |
| A phone or laptop is often "offline" | It sleeps. Do not mark it as important, or enter its expected hours. |
| Times are wrong by some hours | Choose the time zone under **Settings → Server**. With Python 3.8, which knows no time zones, the zone of the server (`TZ`) is used. |
| "Another NetMedic already watches with this data folder" | Two of them use the same folder. Stop one, or give it a folder of its own. |
| An interruption, but no message | Open **Settings → Alerts → Recent messages**. Otherwise it was maintenance or a quiet hour, had a reported cause, was over before the waiting time, or the limit per hour was reached. |
| Many short interruptions of one service | Raise **Down after this many failed tests in a row**, or the time limit of that service. |
| Everything changed in "What Changed?" | The baseline is from another server or from before a planned change. Save a new one. |
| Healthy here, but a user has a problem | NetMedic tests from its server. Check the Wi-Fi, cable, VPN program and browser of that user. |
| Everything on Docker Desktop looks odd | There NetMedic sees Docker's virtual machine. Use a Linux server. |
| The page looks broken after an upgrade | Reload it without the cache (Ctrl+Shift+R). |
| A widget says "Nothing is watched yet" | Monitoring is off, or nothing that is watched fits its filters. Turn it on under **Monitoring**, or mark a device as important. |
| A dashboard leaves out widgets | The account does not show what is in them. The page says how many. |
| "This dashboard was changed somewhere else in the meantime" | Two people or two tabs changed it. Load it again, then make your change once more. |
| A wallboard says "Not up to date" | NetMedic answers, but its values are old. The yellow line says why, usually because monitoring is off. |
| A wallboard says "No connection" | The screen does not reach NetMedic. It goes on by itself as soon as it does. |
| A wallboard makes no sound | Browsers want one click at the screen first: **Allow the sound**. |
| The screen of a wallboard turns itself off | Browsers prevent that only over `https://`. Turn off the screen saver of that computer. |
| The code of a screen does not work | It is good for 10 minutes and once. The screen shows the next one. |
| The network map has hardly any lines | Nothing says how the devices are connected. See [Where the lines come from](network-map.md#where-the-lines-come-from). |
| The status page shows "Unknown" | Nothing is watched for that service, or monitoring is off or has just begun. |
| "... is an address of the internal network" when posting an announcement | Everybody reads that page, so NetMedic refuses internal addresses in it. |
| The chosen color looks different | It would have been hard to read, so it was made darker or lighter. See [Branding](branding.md). |
| A logo is refused | Only PNG, JPEG and GIF up to 512 KB. Export an SVG as PNG. |
| Something about Zabbix, NetBox, GLPI, Zoho Desk, SNMP or traps | See [When something does not work](connections.md#when-something-does-not-work) in the guide for connections. |
| No live progress behind a proxy | The proxy must not buffer. NetMedic asks for that with `X-Accel-Buffering: no`; also allow long responses. |

## For developers

Python 3.8 or later and the standard library, nothing else; `cryptography` is optional, for encrypted backups and encrypted SNMPv3. The browser part is plain ES modules without a build step.

| Module | Job |
|---|---|
| `results.py` | statuses, confidence, findings with stable codes, judging HTTP answers |
| `explanations.py` | the plain English for every code |
| `diagnose.py` | `doctor` and `check` |
| `workflows.py` | guided tests |
| `health.py` | the score |
| `profiles.py`, `settings.py` | services, settings |
| `permissions.py`, `access.py` | accounts; own roles, rules and the ways to sign in |
| `signin.py`, `totp.py`, `accesslog.py` | sessions and waits, the second step, the access log |
| `directory.py`, `ldap.py`, `ber.py`, `sso.py` | Active Directory and LDAP, OpenID Connect |
| `monitoring.py`, `store.py` | testing at intervals, deciding what is down, the SQLite file |
| `alerts.py` | what is worth a message, maintenance, email and webhook |
| `incidents.py`, `daybook.py`, `notices.py` | incidents, calendar, notifications with quiet hours and summaries |
| `uptime.py` | the one calculation of availability |
| `workers.py`, `timelimit.py` | threads that do not hold up the end of the program; an end for every exchange with another system |
| `early.py` | early warnings and the speed test |
| `devices.py`, `sites.py` | device list and scans, other locations and their signed reports |
| `backup.py`, `journal.py`, `system.py`, `wizard.py` | backups, own errors, System Health, setup assistant |
| `connections.py`, `linkroutes.py` | what all connections share: settings, secrets, requests, waiting, the list of changes, `connect.db`; their addresses in the web interface |
| `zabbix.py`, `zabbix_words.py`, `zabbix_template.yaml` | Zabbix, explanations of its problems, the template |
| `netbox.py`, `desk.py`, `tickettext.py` | NetBox; Zoho Desk, and the words of a ticket |
| `glpi.py`, `glpi_api.py`, `glpi_net.py`, `glpi_oauth.py`, `glpi_import.py` | GLPI: settings and rounds, both of its APIs, ports and addresses, Connect to GLPI, importing assets |
| `matching.py`, `inventory.py` | which asset is which device; comparing, taking over, undoing |
| `snmp.py`, `mibs.py`, `ports.py`, `traps.py` | the protocol, what devices report and the profiles of manufacturers, ports with their history, the receiver of traps |
| `receiver.py`, `logs.py`, `streams.py` | what the receivers have in common, the log messages with their search, receiving them over TCP and TLS |
| `virtual.py`, `proxmox.py`, `cephread.py`, `pbs.py`, `virtstore.py` | connections to clusters and backup servers, what is read from them, explanations for Ceph, `virt.db` |
| `virtevents.py`, `virtwatch.py`, `virtout.py` | what happened and whether somebody ordered it; what is watched, warnings, devices and map; what an incident means for guests |
| `protect.py`, `virtplan.py`, `virtview.py`, `virtroutes.py` | which guests have a good backup; capacity; what the pages show; their addresses |
| `reportvirt.py`, `widgetsvirt.py` | their reports and widgets |
| `flows.py`, `traffic.py` | reading NetFlow, IPFIX and sFlow; who uses how much, `traffic.db` |
| `merakiconf.py` | copies of the configuration of Cisco Meraki, what is different between them, and its change log |
| `meraki.py`, `meraki_api.py`, `merakiread.py`, `merakistore.py` | the connection to Cisco Meraki, its requests, what is read when, `meraki.db` |
| `merakisync.py`, `merakihealth.py`, `merakiha.py`, `merakialerts.py`, `merakitext.py` | how the connection is, how the networks are, pairs of appliances, alerts and their texts without markup |
| `merakifind.py`, `merakiports.py`, `merakifail.py`, `merakiradio.py`, `merakiwho.py` | findings, switch ports, failed wireless connections, signals, names and possible assets of clients |
| `merakiwatch.py`, `merakilog.py`, `merakiview.py`, `merakiroutes.py`, `reportmeraki.py`, `widgetsmeraki.py`, `tracing.py` | what is watched, the history of ports, what the pages show, their addresses, reports, widgets, Trace Connection |
| `makers.py`, `makers.gz` | manufacturers of network cards, from the public lists of the IEEE |
| `unify.py`, `about.py`, `profile.py` | which entries belong to which device, and the page that shows them together, with its history and notes |
| `dashstore.py`, `lookroutes.py`, `lookbackup.py` | `dash.db`; the addresses of dashboards, wallboards, map, branding and status page; their part of a backup |
| `boards.py`, `boardplans.py` | dashboards with sharing, export and import; the templates |
| `widgets.py`, `widgetsnet.py`, `widgetslink.py`, `widgetsown.py` | what a widget is, and all of them: network, connections, the rest |
| `wallboards.py`, `branding.py`, `statuspage.py`, `known.py` | screens and what they may see; name, logo and readable colors; the page for everybody; what is known before a test |
| `topology.py`, `finder.py`, `bell.py` | the network map, the search, notifications as one entry for one matter |
| `reporting.py`, `reportnet.py`, `reportdev.py`, `reportdraw.py` | what all reports share, the eleven kinds, their charts |
| `summaries.py`, `baselines.py`, `localtime.py` | health reports, What Changed?, time zones |
| `privacy.py`, `reports.py`, `history.py` | removing secrets, reports, stored runs |
| `web.py`, `endpoints.py` | the server, which runs every test as a separate process; the addresses of the newer pages |
| `webui/` | the page: `dashboard.js`, `simple.js`, `advanced.js`, `results.js`, `reports.js`, `settings.js`, `monitor.js`, `changes.js`, `watching.js`, `incidents.js`, `calendar.js`, `warnings.js`, `notices.js`, `devices.js`, `sites.js`, `system.js`, `setup.js`, `help.js`, `access.js`, `account.js`, `qr.js`, `connections.js`, `zabbix.js`, `netbox.js`, `glpi.js`, `tickets.js`, `ports.js`, `traps.js`, `about.js`, `importer.js`; the frame with menu and search `frame.js`, `search.js`, `icons.js`; `boards.js`, `boardgrid.js`, `boardedit.js`, `widgets.js`; `walls.js` and the page of a screen `wall.html`, `wall.js`; `map.js`, `mapdraw.js`, `mapmany.js`, `mapside.js`, `maplayout.js`;
`device.js`, `branding.js`, `reporting.js`, `known.js`, `techhome.js`, `statusview.js`, `statuspage.js` and the page for everybody `status.html`, `status.js`; and shared parts |

To add an explanation, add its code to `explanations.py`; a test fails for a code without one.
