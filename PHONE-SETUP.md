# NetMedic 1.8.5 — Static VoIP phones

## Upgrade the existing Portainer stack

Back up NetMedic and note your current image tag. Copy the ZIP to the Docker host running NetMedic. From the folder containing the ZIP run

```sh
unzip netmedic-1.8.5.zip
cd netmedic-1.8.5
docker build -t ghcr.io/scottmcintosh35/netmedic:local-1.8.5 .
docker run --rm ghcr.io/scottmcintosh35/netmedic:local-1.8.5 --version
```

In Portainer open Stacks → netmedic → Edit stack settings. Set NETMEDIC_VERSION to local-1.8.5. Keep the existing data volume, Git source, ports and other settings. Redeploy with image re-pulling off. Verify the version in the sidebar. This tag exists only on the host where you built it.

## Review a static voice subnet

1. With GLPI phone lookup enabled, synchronize GLPI and check that phone IPs were read. Use recent scan results. The Static phones page requires permissions for devices, GLPI changes and connection settings.
2. Open Devices → GLPI → Static phones. Enter the dedicated voice subnet, for example `172.16.64.0/24`, then choose **Preview phones**. Review against current PBX assignments. A reused address can point at the wrong handset.
3. Select individual pairs or select all across pages and clear any exceptions. Confirm the displayed count. A changed pair is skipped. Only imported VoIP phones waiting for discovery qualify. The scan must be under 24 hours old and the IP unique in the visible GLPI inventory and local device list.
4. Optionally enable automatic matching at confirmation. This replaces the single trusted subnet only if every selected merge succeeds. It applies on subsequent complete GLPI syncs to discoveries created after approval. Existing unchecked entries stay available for manual review. Keep automatic association enabled in GLPI settings.
5. Check Devices → GLPI → Changes to review or undo a batch. Disable automatic matching separately on Static phones. Undo can skip records changed since the merge. Disable the rule before reassigning addresses or changing the GLPI inventory scope.

## Try one existing phone first

1. Verify the current IP of the extension on the handset or in the PBX. Check that the scan result is recent.
2. Under Devices → GLPI → Compare → Confirmed matches search for the extension. For an imported phone that has never been seen, choose **Match discovery**.
3. Search by IP, select the New device, choose **Compare them** and verify both records. Only then select **Yes, they belong together**. If either record is already in use, review it before proceeding.
4. Check that the original phone now shows its scanned address, and the duplicate has left New. Review the merge under GLPI → Changes.

## Optional address lookup across phones

The manual workflow needs no new credentials. For suggestions across phones, use HTTPS for NetMedic and GLPI before entering tokens. The GLPI server must support and allow the older API. Keep the existing OAuth connection and select the new API explicitly. Under Settings → Connections → GLPI → API token, enable **Read the addresses at the network ports in GLPI** (up to 1.12.0: *Read phone IP addresses from GLPI network ports*; an update takes it over). Use the same read-only integration user's API token and the application token if required. Keep the read-only check enabled. Use Test Connection, then Save settings and Synchronize now. Check **Network addresses** under *What was read*.

NetMedic uses the older API only for the addresses in this mode, since 1.12.1 of all kinds of assets. It asks for lists of records with their network ports, tries single records when a list omits them, and uses only assets already selected through OAuth. An unavailable lookup does not block the regular OAuth sync. The Inventory/Agent permission is unnecessary for this lookup. Missing addresses, duplicate IPs and DHCP changes require verification.

Open Devices → GLPI → Compare → Possible matches. Search by extension or IP and choose Compare. Verify the current address before approving each match. A GLPI address alone is informational and does not establish that the phone is online.

## Rollback

Disable automatic matching in Static phones. For an upgrade from 1.8.4, keep the existing phone lookup credentials. Restore the prior image in the same stack and redeploy with the original volume. Changing images does not undo approved merges. Review Changes or restore the backup if needed.
