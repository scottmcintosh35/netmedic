# Live Terminal

A workspace for troubleshooting in the browser: guided diagnostics that explain their results, SSH sessions with your devices, and next to them what NetMedic knows about the device.

It is **off by default**. An administrator turns it on under **Settings → Server → Diagnostics → Enable Live Terminal**. SSH has a switch of its own below it.

| | Guided diagnostics | SSH |
|---|---|---|
| Who | Everybody who may run guided tests. For devices, the account must be allowed to see devices. | Full administrators. Saved connections must also be shared with them |
| Over HTTP | Works | Refused. It needs HTTPS |
| What can be typed | Nothing: only buttons and numbers within limits | Everything that the account on the device may do |

* [Upgrade and build](#upgrade-and-build)
* [Local Shell and Quick SSH](#local-shell-and-quick-ssh)
* [The workspace](#the-workspace)
* [Guided diagnostics](#guided-diagnostics)
* [SSH connections](#ssh-connections)
* [Security](#security)
* [If something does not work](#if-something-does-not-work)

## Upgrade and build

Make a backup under **Settings → Backup**, set `NETMEDIC_VERSION` of the stack to `1.21.0`, and update the stack in Portainer with **Re-pull image** on. Keep the `data` volume. Everything stays as it is, and the Live Terminal stays as you had set it. As after every restart, everybody signs in again. The first login or connection that you store makes the files `terminal.db` and `terminal.key` in the data folder.

**To go back**, set `NETMEDIC_VERSION` to the earlier version. 1.9.1 knows everything that is stored. 1.9.0 does not know the stored connections and leaves their files alone; they are there again when you return.

**To build the image on a Windows PC** instead, extract the source and run `./Build-NetMedic.ps1` in PowerShell. It builds the image, checks the version and the SSH client, and writes `netmedic-1.21.0.tar` next to the folder. If scripts are not allowed there, use these commands in the folder with the `Dockerfile`:

```powershell
docker build --tag ghcr.io/scottmcintosh35/netmedic:local-1.21.0 .
docker run --rm ghcr.io/scottmcintosh35/netmedic:local-1.21.0 --version
docker save --output "$env:USERPROFILE\Downloads\netmedic-1.21.0.tar" ghcr.io/scottmcintosh35/netmedic:local-1.21.0
```

In Portainer, import the TAR under **Images**, set `NETMEDIC_VERSION` of the stack to `local-1.21.0`, and redeploy with **Re-pull image** off. Images with other tags stay, so you can go back to them.

## Local Shell and Quick SSH

Both require a full administrator on HTTPS with Live Terminal and SSH enabled. Use **+** in the workspace to choose a session.

* **Quick SSH** opens a known private device with a non-root username and port. Compare the fingerprint with the device console before accepting it each time. Enter the password in the terminal. NetMedic saves no connection, host key or password. For automatic checks against a pinned host key, use a saved connection.
* **Local Shell** opens interactive Bash in a separate Linux container. Type commands such as `ip route`, `dig example.org` or `ssh user@vm-name`. They run from the companion network. The container has its own filesystem and network interfaces. It cannot manage the Docker host directly.

### Turn on Local Shell

1. Use the updated `compose.yaml` with the same 1.21.0 image for both services. Add `COMPOSE_PROFILES=shell` to the stack environment and redeploy. With Docker Compose, run `docker compose --profile shell up -d`. Verify that the **shell** service starts and becomes healthy. If the stack manager ignores profiles, deploy the same compose file with the shell service's `profiles` line removed.
2. In **Settings → Server → Diagnostics**, enable Live Terminal, SSH and **Allow Local Shell in the Live Terminal**. Save and reload over trusted HTTPS. Keep the unencrypted backend port private.
3. Select **Local Shell** on the toolbar. Check **Default in Advanced** to start there when opening a fresh Advanced workspace in this browser. Restored tabs and explicit device actions take priority. Right-click with no selection to paste, or use Ctrl+Shift+V.

**Only enable this for trusted administrators.** Every full administrator with terminal access can run arbitrary commands from the companion. Manual network commands, including SSH, are independent of NetMedic's device list, blocked addresses and username checks. Restrict outbound traffic with your network firewall before enabling. Leave the feature off if those controls are required and cannot be enforced separately.

The companion has no published ports, Docker socket, application data volume or vault credentials. Its supervisor passes a terminal through a private Unix socket. Sessions have separate unprivileged Linux accounts and temporary homes but share a container and network. Do not use this for mutually untrusted users. Session limits and sign-out apply. The audit log records opening and closing, not every command. Exit ends the shell and discards its home. Disable the setting and stop the companion to retire it.

## The workspace

Open **Live Terminal** in the menu, or **Terminal** on the page of a device.

* **Tabs**: **+** opens another one. Double-click a tab, or press F2 on it, to give it a name.
* **Halves**: the two split buttons put another terminal next to a terminal or below it. Drag the border between them, or select it and use the arrow keys. A double-click makes both the same size.
* **The device at the side**: address, hardware address, manufacturer, model, who it is assigned to, location, monitoring, notes and the latest diagnostics. It follows the terminal that you use. Its border can be moved too, and the button at the top left hides it.
* **Notes** are kept in the window until you save them, also when you open another page or load it again. The browser warns before it closes a window with an unsaved note.
* **At the top right**: size of the text, five color themes, connecting again by itself, and full screen. While it is full screen, hold Esc to leave it.
* **Each terminal** can be searched (Ctrl+Shift+F), copied, cleared and downloaded. 20,000 lines are kept.
* **Keyboard**: Shift+F6 leaves a terminal, because Tab belongs to the device while you type there. Ctrl+Shift+C and Ctrl+Shift+V copy and paste. Addresses of web pages open with Ctrl and a click.

You can open other pages of NetMedic meanwhile: the terminals go on. After loading the page again, tabs, halves and SSH sessions are back; the output of guided diagnostics is under **Runs**.

## Guided diagnostics

| Button | What it answers |
|---|---|
| Ping, Ping for longer | Does the device answer, how fast, and is anything lost? |
| Traceroute, Path quality | Which way does it go, and where does it get slow or lose data? |
| Full diagnosis | Where between the server and the device is the fault? |
| Open ports, One port | Does the service answer? |
| Route, ARP, Packet size, Name | For network administrators |
| Free space | Only for the server: is there room for the monitoring? |

The output appears line by line in colors. Below it stands what it means and what to do next. **Stop** ends it at once, **Restart** does the last one again, and **Repeat** does it again after 30 seconds to 15 minutes, as long as the window is open.

**Presets** do several diagnostics one after the other. Four are there: Quick check, Where is it slow?, Device is offline, Phone has bad calls. **New preset** makes your own; an administrator can share one with everybody.

**TXT** and **PDF** save the results. The PDF is made in your browser and knows the letters of Western European languages; others become a question mark there, but not in the TXT.

**Attach to a ticket** needs Zoho Desk and the permission for tickets. It offers the open tickets of this device and a new one. Only the last 16,000 characters are sent, the contact does not see them, and known passwords and internal addresses are masked. Names of devices are not.

## SSH connections

You need **HTTPS**. In an SSH session you type passwords and commands that change a device. Over HTTP, everybody in between could read them or take over the session, so NetMedic never opens SSH there, and there is no setting for it.

**SSH setup** in the Live Terminal shows administrators what is ready and what is missing, writes the texts that turn on HTTPS with Caddy, and finds and trusts the proxy. It works over HTTP, and also while the Live Terminal is off. By hand: [HTTPS](docs/administrator-guide.md#https). Then turn on **Allow saved SSH connections in the Live Terminal** in the settings.

1. **Make an account on the device** that may do only what you need. `root` is refused.
2. **Live Terminal → Logins and keys → Add a login.** The safest is **New key, made here**: the private half never leaves the server. Copy the public key from the list to the account on the device. You can also store a key that you have, or a password. For a key with a passphrase, leave the passphrase empty if you want to be asked each time.
3. **Connections → Add a connection.** Choose the device, the user name and the login. Without a login, the device asks for the password each time. A folder, shorter time limits and who may use it are optional.
4. **Test.** NetMedic says whether the device answers, shows its key, and tries the login. Compare the key with the device itself, and confirm it once. From then on NetMedic only talks to exactly this device. If the key ever changes, it refuses until you confirm the new one.
5. **Connect**, from the list or from the workspace.

The star marks favorites, and **Used recently** holds the last five. **Active sessions** shows all open sessions with whoever opened them, and ends them.

**When a session ends**: after 10 minutes without typing and after one hour in all (both can be changed in the settings, and made shorter for a connection), when its page is gone for more than a minute, when you sign out, and as soon as the account, the connection, the login or the setting is changed. After a lost connection NetMedic connects again by itself, five times at most, unless the device asks for a password or has refused the login.

At most 16 sessions are open at the same time, 8 of them for one person.

### Profiles in a folder of the server

The profiles of 1.9.0 still work and appear in the list under **Folder of the server**. They cannot be changed in the browser. Mount the folder read-only:

```yaml
      - /opt/netmedic-ssh:/etc/netmedic-ssh:ro
```

It holds `profiles.json`, for each profile an encrypted key `NAME.key` with permissions 0600, and `known_hosts` with the keys of the devices. All values here are examples:

```json
[{"name": "lab-linux", "device": 42, "ip": "192.168.50.20", "port": 22, "user": "diagnostics", "operators": ["named-admin"]}]
```

## Security

* **Quick SSH and saved connections block direct access to the NetMedic server.** Its own addresses, the gateway of a Docker network and local addresses are refused, so nobody gets from here to the host of the containers. NetMedic cannot know every other way to that host, for example an address on another device that is forwarded to it: enter such addresses under **Addresses that SSH may never reach**.
* **Stored logins are encrypted** (Fernet: AES-128 with HMAC-SHA256). No page and no answer of the server contains them again. The key is the file `terminal.key` in the data folder. Whoever has the whole data folder has both, so protect it. To keep the key elsewhere, give NetMedic a file with at least 32 characters, for example as a Docker secret, **before** you store the first login:

  ```yaml
      environment:
        NETMEDIC_VAULT_KEY_FILE: /run/secrets/netmedic_vault
  ```

  If this key is lost, all logins have to be entered again.
* **A shared password can be learned.** Whoever may use a stored password can make a connection to a device of their own and receive it there. Share passwords only with people whom you would tell them. A key does not have this problem.
* **Only a terminal**: forwarding of ports, agents and X11, and the configuration files of SSH are turned off.
* **The access log** records every session, test, change and end with name, address and device. What is typed and shown is not recorded. The device may keep a history of its own.
* **In a backup**, connections and presets are always included. Logins are included only if you ask for passwords, and such a backup always needs a password of its own. With it, the logins also work on another server.

## If something does not work

| What you see | What to do |
|---|---|
| SSH needs HTTPS | Open **SSH setup**. It says what is missing. Behind a reverse proxy, open NetMedic with `https://`; the proxy has to pass on `X-Forwarded-For` and `X-Forwarded-Proto`, and NetMedic has to trust it. |
| NetMedic cannot find out its own addresses | SSH is refused on purpose, because NetMedic could not tell whether an address is its own server. Something stops the container from asking the Linux kernel (Netlink), usually a stricter seccomp or AppArmor profile, or a sandbox such as gVisor. Use the normal profile of Docker; `compose.yaml` works as it is. |
| 16 or 8 SSH sessions are open | Close one under **Active sessions**. |
| Test the connection first | Open **Connections**, press **Test** and confirm the key of the device. |
| The key of the device has changed | The device was reset or replaced, or something else answers at its address. Find out which before you confirm the new key. |
| The device refused this login | Check the user name, and that the public key is in the account on the device. |
| The login has to be entered again | The key of the logins was changed or lost, for example after restoring a backup without a password. |
| The terminal stays empty | A reverse proxy must not collect the answers. For nginx: `proxy_buffering off;` |

xterm.js 6.0.0 and its add-ons are included unchanged under the MIT license: `netmedic/webui/xterm-license.txt`. Nothing is loaded from other servers.
