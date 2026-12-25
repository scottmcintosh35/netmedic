# Administrator guide

For whoever installs NetMedic and looks after it. Installation itself is in the [README](../README.md); what users see is in the
[quick start](quick-start.md).

* [First steps](#first-steps)
* [Accounts and permissions](#accounts-and-permissions)
* [Saved services](#saved-services)
* [Settings](#settings)
* [DNS policy](#dns-policy)
* [Isolated networks](#isolated-networks)
* [Guided tests](#guided-tests)
* [Results](#results)
* [Health score](#health-score)
* [Privacy and reports](#privacy-and-reports)
* [Data and backup](#data-and-backup)
* [Upgrading](#upgrading)
* [Troubleshooting](#troubleshooting)
* [For developers](#for-developers)

## First steps

1. Sign in with the main password. Whoever has it is the administrator.
2. **Settings → Saved services**: add the website, printer, file server and VPN that people ask about most.
3. **Settings → Accounts**: add an account for everybody else, usually as **Standard user**.
4. **Settings → Server**: on a network without internet access, see [Isolated networks](#isolated-networks).

## Accounts and permissions

| | Standard user | Technician | Administrator |
|---|---|---|---|
| Guided tests and saved services | yes | yes | yes |
| Public websites they enter themselves | yes, unless switched off | yes | yes |
| Internal addresses they enter themselves | only approved ones | yes | yes |
| Runs | their own | everybody's | everybody's |
| Addresses of saved services, technical details | no | yes | yes |
| Reports | standard, private details always hidden | both kinds | both kinds |
| All tools, captures, files, snapshots, favorites | no | yes | yes |
| Settings, saved services, accounts, deleting the history | no | no | yes |

The server checks this for every request. Simple and Advanced mode only change what is shown; they are not a permission.

* The main password (`NETMEDIC_PASSWORD`) always works and is the administrator. Leave the name empty, or enter `administrator`.
* As long as there are no accounts, signing in works as in earlier versions.
* Changing the password or role of an account, or deleting it, signs that person out at once.
* Passwords have at least 10 characters. Only a salted hash is stored (PBKDF2-SHA256, 600,000 rounds).
* A session ends after 12 hours without use, and when NetMedic restarts. Repeated wrong passwords have to wait.

A standard user cannot reach internal addresses through NetMedic, unless you save them as a service or enter them under
**Approved test destinations**. That also holds for a name that points to an internal address, and for a website that forwards to one.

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

## Settings

**Settings → Server.** They are kept in `settings.json` in the data folder, where only changed ones are written, with the keys below.
The server checks each value; a damaged one falls back to its default.

### General

| Setting | Key | Default | |
|---|---|---|---|
| Interface for new visitors | `mode` | Simple | Everybody can switch; the browser remembers it. Choices: `simple`, `advanced`. |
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

## Guided tests

| Test | In a terminal | What it does |
|---|---|---|
| My Internet Is Not Working | `netmedic solve internet` | Cable, address, router, internet, name lookup and websites, in that order. |
| My Internet Is Slow | `netmedic solve slow` | Delay, jitter and loss to the router and the internet, packet size, name lookup, and a website. |
| I Cannot Access a Website | `netmedic solve website URL` | The name, all of its addresses, the port, the certificate and the page. |
| I Cannot Connect to a Printer | `netmedic solve printer HOST` | The printer and its printing ports. |
| I Cannot Access a Shared Folder | `netmedic solve share HOST` | The file server and port 445. |
| My Connection Keeps Dropping | `netmedic solve drops --minutes 5` | Watches the router, the internet and name lookup, and records interruptions. |
| My Phone Calls Are Breaking Up | `netmedic solve calls` | Delay, jitter and loss with small packets, and an estimate of the call quality. |
| I Cannot Connect to My VPN | `netmedic solve vpn HOST` | The VPN server, and the systems behind it if you saved them. |
| I Cannot Access an Application | `netmedic solve app HOST:PORT` | The program, or a saved service with `--service "NAME"`. |
| Run a Complete Health Check | `netmedic solve health` | Everything, with the health score. |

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

## Data and backup

Everything is in the data folder: `/data` in the container (the `data` volume), or the folder given with `--data`.

| File | Contents |
|---|---|
| `settings.json` | changed settings |
| `services.json` | saved services |
| `accounts.json` | names, levels and password hashes |
| `favorites.json` | favorites |
| `password` | the main password, only if NetMedic made it up |
| `history/` | stored runs |
| `files/` | captures, logs and report files |
| `netmedic/snapshots/` | snapshots |

To back it up, copy the folder. The files are readable only for the user that runs NetMedic.

## Upgrading

From 1.2.0 or 1.1.0, nothing has to be converted. Password, favorites, files and snapshots stay where they are.

1. **Portainer**: open the stack, **Pull and redeploy**, turn on **Re-pull image and redeploy**, then **Update**.
   **Compose**: `docker compose pull && docker compose up -d`.
   **Single file**: replace the file, or run `sudo sh install.sh` from the new version, and restart `netmedic web`.
2. Reload the page in the browser and sign in with the same password as before.
3. Optional: add accounts, services and settings.

What you may notice:

* The home page starts in Simple mode. Press **Advanced** at the top, or change the start for everybody in the settings.
* `netmedic check URL` now tests exactly that page. It ends with exit code 1 when the page is missing or the server reports an error.
* Runs that an older version showed are not taken over, because it kept them only in memory.

To go back, deploy the old version again: set `NETMEDIC_VERSION` to `1.2.0`. It ignores the new files. Accounts do not exist there, only the main password.

## Troubleshooting

| You see | Reason and remedy |
|---|---|
| "Your session has ended" | 12 hours without use, a restart, or a changed account. Sign in again; you return to the same page. |
| Nobody can sign in with an account | `accounts.json` is damaged. The main password still works; save the accounts again. |
| Forgotten main password | Set a new `NETMEDIC_PASSWORD` and deploy again. A made up one is in the file `password` in the data folder. |
| "... is not an approved destination" for a standard user | Save it as a service, or add it to **Approved test destinations**. |
| A test is "Incomplete" | The result names what is missing. Often it is a privilege: the container needs `NET_RAW` and `NET_ADMIN`. |
| "Not Tested" on the home page | No current result. Run the health check. Results count as current for 60 minutes, and only while the router and DNS servers stay the same. |
| Healthy here, but a user has a problem | NetMedic tests from its server. Check the Wi-Fi, cable, VPN program and browser of that user. |
| Everything on Docker Desktop looks odd | There NetMedic sees Docker's virtual machine. Use a Linux server. |
| The page looks broken after an upgrade | Reload it without the cache (Ctrl+Shift+R). |
| No live progress behind a proxy | The proxy must not buffer. NetMedic asks for that with `X-Accel-Buffering: no`; also allow long responses. |

## For developers

Python 3.8 or later and the standard library, nothing else. The browser part is plain ES modules without a build step.

| Module | Job |
|---|---|
| `results.py` | statuses, confidence, findings with stable codes, judging HTTP answers |
| `explanations.py` | the plain English for every code |
| `diagnose.py` | `doctor` and `check` |
| `workflows.py` | guided tests |
| `health.py` | the score |
| `profiles.py`, `settings.py`, `permissions.py` | services, settings, accounts |
| `privacy.py`, `reports.py`, `history.py` | removing secrets, reports, stored runs |
| `web.py` | the server; it runs every test as a separate process |
| `webui/` | the page: `dashboard.js`, `simple.js`, `advanced.js`, `results.js`, `reports.js`, `settings.js`, `help.js` and shared parts |

To add an explanation, add its code to `explanations.py`; a test fails for a code without one.
