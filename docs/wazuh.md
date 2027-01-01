# Wazuh in NetMedic

## Connect the indexer

1. In Wazuh, provision a dedicated read-only account for search and scrolling on `wazuh-alerts-*`. Allow it to clear its own temporary search contexts. Leave write and administrative access disabled.
2. In NetMedic open **Settings → Connections → Wazuh**. Enter the HTTPS indexer URL including its port (typically 9200), username and password. The browser dashboard address goes in the optional dashboard field. The Wazuh manager API is a different service.
3. Use a hostname on the indexer certificate. For a private CA, paste its public PEM certificate. Never paste a private key. The NetMedic container needs DNS and network access to that endpoint. No change to NetMedic’s listening port or reverse proxy is required. Use a secure administrative connection when entering credentials.
4. Keep the minimum level at 7 and the interval at 15 minutes for the first sync. Press **Test Connection**. This checks search access. The first full sync also checks pagination and data formats.
5. Enable Wazuh, save and open **Monitoring → Wazuh**. Check the last successful time. Compare the alert count with Discover using the same time window and minimum level across all managers. The page refreshes every minute. **Synchronize now** in the settings requests a new search.
6. Optionally grant read access to `wazuh-monitoring-*` for agent statuses and `wazuh-states-vulnerabilities-*` for current vulnerabilities. Enable each source separately. Missing access or incompatible fields appear on that tab. The monitoring view shows the latest observation per agent in the last day. Agents with no observations are absent. Vulnerabilities are grouped by CVE and affected agent.

A 401 indicates rejected credentials. For 403, check the index permissions and scroll permissions. For a missing index, verify the deployment's index names. If a certificate fails, fix the CA or hostname. Do not turn off TLS verification.

If a host-networked installation already uses a local SSH forward to a loopback-only indexer, keep that forward in place. For example, use `https://127.0.0.1:19200` when the forward listens there and the indexer certificate covers 127.0.0.1. Keep the issuing CA configured.

## Review the dashboard

Choose **Exact agent** to isolate a computer by its agent ID. Keyword search also matches provider names and other visible fields. Select a column heading to sort. Select a count to open its view. **Synchronize now** requests a refresh for authorized administrators. The progress count starts over for each source.

Matching Guest API alerts across rules and vulnerability alerts for the same software share a display row per agent and snapshot state. Expand the row to see each rule, acknowledge it, mute it or open its ticket. Existing ticket links stay valid. The Vulnerabilities tab groups current findings by computer, software, severity or CVE. Valid CVE links open NVD in a separate tab only when clicked. A new successful refresh populates the additional fields after upgrading.

**One row per problem** shows the same problem on several computers as one row with the number of computers. The rule, provider, event, application, account, source and file have to be the same. Expand the row to see each computer. **Acknowledge all** and **Mute all** apply to the computers listed at that moment, so a computer that is affected later still appears. **One row per computer** goes back to the earlier view. The choice stays in the browser.

## Work a problem

Each refresh rebuilds a rolling 24-hour snapshot. The first one after a start or after a change of the settings reads all alerts. Later ones ask Wazuh how many alerts there are in each half hour and read only the half hours whose number has changed. If the server cannot count like that, everything is read each time. Documents are counted once by index and document ID. Repeating the same search does not add to the count. The problem key uses agent ID, rule, provider, event family, description and selected context such as account, source, service, file and CVE. Different record numbers and timestamps do not split a problem. The grouping is heuristic. Inspect the events in Discover before taking corrective action.

For example, matching Windows vmStatsProvider events 257 and 259 reporting that the VMware Guest API is unavailable share one row. On a guest migrated to Proxmox, review residual tools and performance providers. NetMedic does not change the VM, uninstall software or assume that the current host runs VMware.

Expand a problem to see the first occurrence in its recorded window, the relevant event IDs and suggested checks. Follow a possible guest or inventory match only after confirming identity. Matching uses a unique exact name or address. Conflicting results are left unlinked. A device's existing NetMedic record provides further inventory and monitoring context. The dashboard link opens the configured Wazuh landing page. Search there by agent, rule and time for raw logs.

Technicians with technical detail access can read findings. Incident managers can acknowledge or mute them locally. Acknowledgment keeps the row visible. A mute lasts 24 hours, 7 days, 30 days or until the problem gets worse. Muted problems leave the **Active** view, which says how many are not shown, and send no notices. A higher level clears both. A mute until it gets worse also ends when there are at least three times as many alerts in 24 hours as when it was muted, and at least 20 more. New events after a quiet interval reopen the problem on the next observed transition. Optional high and critical notices go to NetMedic's local notification list, one for each problem with the number of computers that have it. A Zoho Desk ticket opens as a draft when configured and authorized. Check existing tickets before sending.

## Data and limits

Raw logs remain in Wazuh. NetMedic stores grouped findings including names, addresses and selected event details in its connections database. Protect that volume and its history backups. The password is stored encrypted with the existing vault. Deleting the connection clears its local issue and optional source tables. Existing notices, backups and tickets have independent retention.

Quiet means the successful snapshot no longer has recent matching activity. It does not prove resolution. Changing the level filter can move problems into history. Older groups retain their last window count for up to 30 days since their last event. Refresh failures preserve the last alert snapshot. Review data freshness before relying on totals.

A full search reads up to 600,000 documents per source, 1,000 at a time, with a limit of 25,000 distinct alert groups per snapshot. Above those limits a refresh fails visibly. An alert without a valid agent, rule, level or time is left out, and the page says how many there were and why. If none can be read, the refresh fails and the last snapshot stays. Monitor memory and indexer load before including low-severity events. No automatic remediation, ticket submission, Wazuh rule changes or source event deletion takes place.
