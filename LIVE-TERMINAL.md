# NetMedic 1.9.0 • Live Terminal

## Upgrade from 1.8.5

Back up NetMedic and keep the old Docker tag available. Extract the ZIP to Downloads. From PowerShell in the extracted directory run `./Build-NetMedic.ps1` if local policy permits scripts. This builds, checks the release and SSH client, and exports netmedic-1.9.0.tar one folder above the script. On a PC where scripts are restricted use the individual commands below from the folder containing Dockerfile.

```powershell
docker build --tag ghcr.io/scottmcintosh35/netmedic:local-1.9.0 .
docker run --rm ghcr.io/scottmcintosh35/netmedic:local-1.9.0 --version
docker save --output "$env:USERPROFILE\Downloads\netmedic-1.9.0.tar" ghcr.io/scottmcintosh35/netmedic:local-1.9.0
```

Use a Windows Docker Desktop Linux engine matching the server architecture. In Portainer select the NetMedic Docker environment, import that TAR under Images, then edit the existing stack's NETMEDIC_VERSION to local-1.9.0. Keep the original data volume and re-pull off. Redeploy and verify 1.9.0. The local build does not publish an image or change Git. Use the previous local-1.8.5 tag to roll back. See PHONE-SETUP.md for the earlier phone workflow only.

## First run

1. An administrator opens Settings → Server → Diagnostics and checks **Enable Live Terminal**. Save and refresh. Leave this off to disable both modes.
2. Open Live Terminal for loopback ping or server storage. Standard users get these limited checks. Users with device permissions can open Devices → a known device → Terminal or Ping for a private IPv4 destination. A hostname-only record needs a known IP. Route checks the local routing decision. HTTPS port tests TCP 443. The Web interface shortcut assumes HTTPS.
3. Ping issues up to 12 individual checks. Stop prevents subsequent samples. One in-flight check may finish. Copy and download apply to guided output. Notes are saved separately in the device record. No command input is accepted in Guided.
4. With Zoho Desk configured and ticket permission, **Attach to Zoho draft** opens a new device ticket with the most recent 16,000 characters. Review the attachment and description before sending. NetMedic escapes HTML and masks recognized secrets and addresses. Device names can identify people. No SSH data is attached.
5. For HTTP deployments, guided checks are available but browser traffic is unencrypted. Use HTTPS before working with sensitive information. SSH is unavailable over plain HTTP.

## Optional administrator SSH

SSH sessions run on the remote device only. An operator must be a full administrator explicitly listed in a host-managed profile. Serve the whole app over HTTPS using NetMedic TLS or a trusted TLS proxy configured in NetMedic. Block direct access to the HTTP backend when using a proxy. No SSH access is enabled by the basic image upgrade alone.

On the Linux Docker host, prepare a root-controlled directory outside the source tree and NetMedic data volume, for example /opt/netmedic-ssh. Mount it read-only by adding the following list entry to the existing service volumes in the managed Compose source, keeping data:/data. For Git stacks this requires a change in the stack repository.

```yaml
      - /opt/netmedic-ssh:/etc/netmedic-ssh:ro
```

The directory holds three files for this example. Replace all sample values with the actual managed device ID from its NetMedic URL, its private IPv4 address, a dedicated nonprivileged remote account and the exact NetMedic sign-in names.

**profiles.json**

```json
[
  {"name":"lab-linux","device":42,"ip":"192.168.50.20","port":22,"user":"diagnostics","operators":["named-admin"]}
]
```

**lab-linux.key** is a dedicated, passphrase-encrypted OpenSSH key with permissions 0600 and readable by the container process. Only install its public key on the approved remote account. Use a unique profile name and key per operator. Disable remote sudo, forwarding and Docker privileges for that account. Keep the private key and passphrase out of Git, tickets, backups of NetMedic and the Docker build context.

**known_hosts** holds the verified OpenSSH public host key for each address. Verify fingerprints independently with the device owner. Use [address]:port for nonstandard ports. Missing or changed host keys cause connection failure. Never include a profile for the Docker host, a NAT alias to it or a privileged account. Restrict egress to managed endpoints with your network controls.

Open the device's Terminal and choose the profile. Click inside the console and enter the key passphrase only at the OpenSSH passphrase prompt. The server passes keystrokes to OpenSSH in memory. Use arrow keys for history when supported by the remote shell. Up to four sessions per sign-in, 16 total. Tabs are for the selected device. This is a text console (TERM=dumb), with a resizable output area and full-screen workspace. Full VT emulation, graphical programs, clipboard paste into SSH and remote terminal geometry changes are not included. For appliances that reject PTY allocation, a profile may include "pty":false. This can disable prompts, history and line editing.

NetMedic audits session requests and closure without recording keystrokes or transcripts. Remote systems may keep their own history. Local addresses and the literal root account are refused. Close sessions before navigating away. Idle input expires in 10 minutes, sessions end after one hour, and disconnected clients expire after 45 seconds. Turning the setting off closes sessions on the next cleanup cycle. Removing an operator from the profile revokes access on the next exchange.
