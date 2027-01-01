# netmedic

**1.21.0** • [Wazuh setup and grouped problems](docs/wazuh.md) • [Live Terminal: setup, SSH connections and building on Windows](LIVE-TERMINAL.md)


Network troubleshooting for a Linux server, in the browser or on the command line. Choose a problem, run the test, and read
in plain English what is wrong and what to do. If you want, NetMedic also watches the network all the time, at one location or several, tells you when
something fails, and warns before some of it does. Network engineers get 34 tools behind the same page.

![The home page in Simple mode](docs/simple.jpg)

*All pictures show example data: made-up devices, names and addresses.*

![The result of a test, with the failing part marked](docs/result.jpg)

![A dashboard for network administrators](docs/dashboard.jpg)

It needs Python 3.8+ and nothing else: no packages and no internet access (only [encrypted backups](docs/administrator-guide.md#backup-and-restore) and encrypted SNMPv3 need one, which the Docker image contains). It talks to the kernel
and the wire directly, so it works on minimal servers where `dig`, `mtr`, `tcpdump` and `nmap` are missing.

* **[Quick start](docs/quick-start.md)**: for everybody who has a problem and no networking knowledge.
* **[Administrator guide](docs/administrator-guide.md)**: accounts, Active Directory, single sign-on, services, monitoring, devices, locations, reports, alerts, backups, settings, upgrading, troubleshooting.
* **[Dashboards](docs/dashboards.md)**, **[Wallboards](docs/wallboards.md)**, **[Network map](docs/network-map.md)**, **[Service status page](docs/status-page.md)**, **[Branding](docs/branding.md)**.
* **[Outages](docs/outages.md)**: one outage for one cause, dependencies, and the history of changes.
* **[Virtualization](docs/virtualization.md)**: Proxmox VE clusters, Ceph and Proxmox Backup Server, with the steps to make a token that can only read.
* **[Cisco Meraki](docs/meraki.md)**: switches with every port, access points, firewalls, uplinks and clients, Trace Connection, with the steps to make a key that can only read.
* **[Connections](docs/connections.md)**: Zabbix, NetBox, GLPI, Zoho Desk, and switches, UPSs and servers over SNMP.
* **[Changelog](CHANGELOG.md)**: what is new in 1.21.0.

## Install with Portainer

Netmedic diagnoses the machine it runs on, so deploy it on the **Linux** server whose network you want to test
(Docker Standalone, x86-64 or ARM64). On Docker Desktop it would only see Docker's own virtual machine.

These steps are for Portainer 2.45, which saves the repository as a *source* first.

**1. Add the source**

1. In the left menu, under **App Delivery**, choose **Sources**, then **Add new**.
2. Enter:
   * Source Name: `netmedic`
   * Repository URL: `https://github.com/scottmcintosh35/netmedic`
3. Turn **Authentication** off, because the repository is public. Leave the other switches off too.
4. **Continue**, choose who may use the source, then **Create**.

**2. Deploy the stack**

1. Choose the environment, then **Stacks → Add stack**, and name it `netmedic`.
2. Choose **Git Repository** and enter:
   * Source: `netmedic`
   * Repository reference: `refs/heads/main`
   * Compose path: `compose.yaml` (not `compose.yml` or `docker-compose.yml`)
3. Under **Environment variables** add `NETMEDIC_PASSWORD` with a password of at least 10 characters.
4. **Deploy the stack**, then open `http://SERVER:8787` and sign in.

**Older Portainer** without **Sources** in the menu: skip part 1, and enter the repository URL in the stack form instead
of the source. **Without Git**, in any version: choose **Web editor** and paste the contents of
[compose.yaml](compose.yaml).

If the deployment fails with `no such file or directory`, the compose path is wrong. Delete the stack and add it again;
the source can stay.

| Variable | Default | |
|---|---|---|
| `NETMEDIC_PASSWORD` | made up | Left empty, a password is made up at the first start and printed in the container log. |
| `NETMEDIC_PORT` | `8787` | Choose another one if this port is taken. |
| `NETMEDIC_BIND` | `0.0.0.0` | One address of the server, to listen only there. |
| `NETMEDIC_VERSION` | `latest` | For example `1.21.0`, to stay on one version. |
| `TZ` | `UTC` | Time zone of the times in the output, for example `America/Chicago`. |

To update, open the stack, choose **Pull and redeploy**, turn on **Re-pull image and redeploy**, then **Update**. Without
the re-pull the old version can stay. A stack from the web editor has **Update the stack** on its **Editor** tab instead.

Everything that NetMedic stores, including the monitoring history, is in the `data` volume and stays there when the container is replaced. Without Portainer: `docker compose up -d`.
To use NetMedic over HTTPS, which SSH in the Live Terminal needs, add [compose.https.yaml](compose.https.yaml) as a second stack: see [HTTPS](docs/administrator-guide.md#https).
The command line is there too: `docker exec -it netmedic netmedic doctor`.

### In the browser

* A **setup assistant** asks for the name, the time zone, what to watch and whom to tell. Every step can be skipped.
* **Simple mode** asks "How can we help you today?", says what IT knows already, and then runs one of eleven guided tests. **Technician mode** adds devices, incidents and tickets.
  **Advanced mode** adds every tool, live traffic and files. Switch at the top of the page.
* **Dashboards** from 51 widgets: six are ready, for the help desk, the server room, several locations, the management and others; make your own by dragging, and share it.
* **Wallboards** show them on a television, one after the other, with a red banner for incidents. A screen is connected with a code, can only read, and says when it is out of date.
* **Network map**: how devices are connected, from your switches, from NetBox, or entered by hand. Each line says how it is known; nothing is guessed.
* **Service status page** in plain words for everybody, with announcements. Private until you open it.
* **Search** with Ctrl+K: devices, addresses, serial numbers, incidents, tickets, tools and help, as far as the account may see them.
* **Reports**: eleven kinds, for the management up to the ports of a switch, with findings, recommended actions, and how complete the data is. Printable, as PDF from the browser, CSV and JSON.
* **Branding**: name, logo and color of your organization, and how to reach IT.
* Everybody shares the main password until you add **accounts**. A standard user gets the guided tests and nothing else;
  a technician gets the tools; an administrator also changes the settings. **Roles of your own** fill the space between, and an account can be limited to certain locations.
* **Active Directory, LDAP and single sign-on** (Microsoft Entra ID, Keycloak and others): people use the account that they have, their groups decide the role, and whoever leaves loses access.
  Accounts of NetMedic can have a **second step** with an authenticator app. An **access log** shows who signed in, who was refused, and who changed what.
* Save your website, printer or VPN as a **service**, and people test it by name.
* Press ☆ to keep a tool in your favorites, or after a run to keep it with everything filled in.
* **Monitoring** is off until an administrator turns it on. Then one page shows what worked and what did not, for the last hour up to the last 90 days,
  and NetMedic can send an email or a chat message when something fails.
* What fails together is one **incident**, with notes, a solution and a printable report. A **calendar** shows good and bad days at a glance.
* **Early warnings** find certificates that expire soon, connections that get slower from day to day, damaged cables, and faults that come back.
* **What Changed?** compares the network with a baseline that you saved while everything worked.
* **Devices** is a list of what is in the network, by hand, from a CSV file, from Zabbix or NetBox, or from a scan of the networks that you allow.
* **Logs** of switches, firewalls and servers (syslog) in one place, with a search, and next to each incident.
* **Telephones** with their extension, switch port, VLAN and power, a guided diagnosis, and a support report for the telephone provider. No access to the telephone system is needed.
* **Ports of a switch**, drawn as they are: what is connected, how fast, how busy, with errors, VLAN and power; and the health of switches, UPSs and servers. Read with SNMP, encrypted with version 3. Devices can also report by themselves (traps).
* **Zabbix**: its problems, explained in plain words next to the incidents of NetMedic, and a test that starts from there. NetMedic can send its measurements back; a template is included.
* **NetBox**: the inventory next to the device, and a list of what does not fit reality. You decide about each difference.
* **GLPI**: which device is which asset, who uses it, its model, serial number and equipment. NetMedic fills in what is missing here, shows it before it changes anything more, and only reads GLPI. Assets that no scan has found can be [imported](docs/connections.md#import-assets), with a preview, and undone.
* **Zoho Desk**: a ticket from what was found, which you read before it is sent. One problem makes one ticket.
* **Locations**: other installations report to this one, signed, once a minute. You see whether an outage affects one location or several.
* **Backups** by hand or by schedule, without passwords or encrypted. Before a restore you see what would change.

![Monitoring: uptime, and a timeline of the interruptions](docs/monitoring.jpg)

![A switch: one square for each port, and the traffic of one of them](docs/ports.jpg)

![One device: inventory, monitoring, incidents and tickets together](docs/device.jpg)

![The network map, grouped by location](docs/map.jpg)

![A wallboard on a television](docs/wallboard.jpg)

![The status page for everybody](docs/status.jpg)

![What GLPI knows about a device, and where each value comes from](docs/asset.jpg)

![Locations side by side, and whether an outage affects one or several](docs/locations.jpg)

![The health calendar: one color for each day](docs/calendar.jpg)

![Active Directory: groups decide the role, and the test explains each step](docs/directory.jpg)

All of this is optional. What contacts others or sends something is off until an administrator turns it on, and other systems are only read until an administrator allows more.

Upgrading from 1.7.1 or earlier keeps everything that is stored: see [Upgrading](docs/administrator-guide.md#upgrading).

### Keep it private

Technicians and administrators can scan and capture traffic from that server. Use it on a trusted network, and do not forward its
port from the internet. The connection is plain HTTP; for [HTTPS](docs/administrator-guide.md#https) put it behind your reverse proxy and set
`NETMEDIC_BIND` to `127.0.0.1`, or mount a certificate and set `NETMEDIC_CERT` and `NETMEDIC_KEY` to its paths. Do that before people enter passwords of your directory; single sign-on needs it.

The container uses the server's network directly (`network_mode: host`), because that is what it tests. It gets two
privileges, `NET_RAW` and `NET_ADMIN` (packets, and reading the firewall), a read-only system, and no access to Docker.
In a container, `sockets` cannot name the programs behind connections, because it does not see the host's processes.

## Install without Docker

Download [the single file](https://github.com/scottmcintosh35/netmedic/releases/latest/download/netmedic), make it
executable and run it. Or from a copy of this repository:

```sh
sudo sh install.sh                      # for everyone, with bash completion
PREFIX=~/.local sh install.sh           # only for you, no root
sudo sh install.sh --uninstall
```

`sudo netmedic web` starts the browser interface on http://127.0.0.1:8787; add `--bind 0.0.0.0` to reach it from
other computers.

## Start here

```sh
netmedic doctor                         # what is wrong with my network?
netmedic check web.example.com:443      # why can't I reach this?
netmedic solve website https://web.example.com/page   # the same guided tests as in the browser
netmedic                                # a menu of common problems
```

`doctor` tests cable, address, routing, gateway, internet, MTU, DNS, TCP and web in that order. The first
failure is usually the cause of the later ones, so that is the one it tells you to fix.

## Symptom to command

| Symptom | Command |
|---|---|
| Nothing works | `netmedic doctor` |
| One site or server is unreachable | `netmedic check HOST:PORT` |
| Slow, or calls break up | `netmedic mtr HOST`, `netmedic ping HOST -c 100` |
| Small requests work, large transfers hang | `netmedic mtu HOST` |
| Names do not resolve, or resolve differently | `netmedic dns NAME --compare`, `--trace` |
| Is it the firewall? | `sudo netmedic firewall`; `netmedic listen 8443` on the server, `netmedic port SERVER:8443` on the client |
| Two devices with one IP | `sudo netmedic arp IP` |
| No address from DHCP, or a wrong one | `sudo netmedic dhcp` |
| Which switch port is this? | `sudo netmedic lldp` |
| Who is on this subnet? | `netmedic sweep` |
| Errors on a switch port | `netmedic snmp SWITCH -u USER --auth sha256 --priv aes`, or `-c COMMUNITY` for older versions |
| Slow link, bufferbloat | `netmedic perf -s` on one host, `netmedic perf HOST` on the other |
| Website is slow: network or server? | `netmedic http URL` |
| Certificate problems | `netmedic tls HOST` |
| It only fails sometimes | `netmedic monitor GATEWAY 1.1.1.1 HOST:PORT -l log.csv` |
| It worked yesterday | `netmedic snapshot` while it works, `netmedic diff --explain` when it does not |
| When was it down? | `netmedic history --period 7d`, if monitoring is on in the browser interface |
| Somebody sent a capture | `netmedic pcap FILE` |
| Open a ticket | `sudo netmedic report --redact` |

`netmedic` with `-h` lists every command. `netmedic COMMAND -h` explains one: what it does, when to use it, how to read
the result, and examples. The browser shows the same, with a sample result for every tool.
Also included: `links` `watch` `neigh` `route` `trace` `subnet` `sockets` `tcp` `ntp` `whois` `capture` `cheat` `tools` `web`.

## Good to know

* **Root.** Most commands do not need it. `arp`, `lldp`, `dhcp`, `capture` and reading firewall rules do.
* **Scripts.** Every command takes `--json`. Exit codes: 0 fine, 1 problem found, 2 could not run.
* **Containers and VRFs.** `sudo netmedic --netns NAME COMMAND` runs any command inside a network namespace.
* **What it contacts.** `doctor` uses 1.1.1.1, 8.8.8.8, www.google.com, Google's captive portal check and pool.ntp.org.
  Change them with options or in the settings, or use `--offline` on isolated networks. `--asn` asks Team Cymru; `--compare` asks
  public resolvers. Nothing else sends names to public DNS servers, unless an administrator allows it. Monitoring, once it is on, tests the same
  internet addresses, your saved services and devices; messages go only to the mail server and the webhook that you enter, reports only to the main NetMedic that you connect;
  names and passwords only to the directory that you enter, over an encrypted connection.
  Zabbix, NetBox, GLPI, Zoho Desk and devices with SNMP are contacted only after an administrator has entered them.
  The speed test is off and has no address until you enter one.
* **Secrets.** Passwords and tokens in web addresses are used for the test, but never shown, stored or reported.
* **It changes nothing.** No command alters the configuration of this host. `dhcp` never takes a lease.
* **Permission.** Use `sweep`, `port` and `capture` only on networks you are responsible for.

## Limits

* SNMP only reads. Encrypted SNMPv3 needs the Python package `cryptography`; signing in without encryption works without it.
* GLPI, Zoho Desk and devices of Cisco, Meraki, Ubiquiti, APC, Eaton, Dell and Synology were only tested with simulations: see
  [what was tested](docs/connections.md#what-was-tested-and-what-was-not).
* Single sign-on is OpenID Connect only; SAML and Kerberos are not supported.
* `capture` is written in Python and misses packets on busy links (it tells you when). On those, record with `tcpdump -w`
  and run `netmedic pcap` on the file.
* `perf` speaks its own protocol, not iperf's, and measures up to several Gbit/s.
* Silence from a UDP port cannot tell "open" from "blocked"; no tool can.
* DNS-over-TLS checks do not verify the resolver's certificate, and DNSSEC is reported as the resolver states it.

## Development

```sh
sh build.sh                 # makes dist/netmedic
python3 tests/run.py        # everything, in parallel; or: python3 tests/run.py Doctor
node tests/browser.mjs      # every page in a real browser; needs Node 22 and Chrome, Chromium or Edge
node tests/browser.mjs --links  # the same for the connections, with a simulated Zabbix, NetBox, GLPI, Zoho Desk and switches
node tests/browser.mjs --look   # the same for dashboards, wallboards, map, search, branding, reports and status page
sh tests/persistence.sh IMAGE   # what is stored survives a new container, an update and a step back; needs Docker
sh tests/directory.sh       # sign in with a real Samba domain controller, OpenLDAP and Keycloak in containers; needs Docker
python3 tests/make_samples.py   # record the sample results again, after changing what a tool prints
```

`tests/test_lab.py` builds a client, a switch, two routers and a fake internet in private network namespaces, breaks
them in known ways, and requires the right diagnosis. It needs no root and never touches the real network
(on Ubuntu 23.10 and later, unprivileged namespaces are restricted, so run it with sudo there).
