import {api, button, can, errorLine, h, loading, monitorTabs, poll, redraw, state, table, when} from "/api.js";
import {stateLine} from "/connections.js";
import {ticketLink} from "/tickets.js";

const severity = n => n >= 15 ? "Critical" : n >= 12 ? "High" : n >= 7 ? "Medium" : "Low";
const badge = (text, style = "") => h("span", {class: "badge " + style}, text);
const link = (href, text) => h("a", {href}, text);
const number = n => n.toLocaleString();
const size = 50;

export function wazuhPage(main, id, query) {
  let selected = Number(query.get("problem")), tab = selected ? "All" : "Active", page = 0, data, revision = 0;
  const error = errorLine(), summary = h("div", {class: "stack"}, loading()), list = h("div", {class: "stack"});
  const search = h("input", {type: "search", placeholder: "Agent, rule, account, IP or CVE", "aria-label": "Search Wazuh",
    oninput: () => { selected = page = 0; draw(); }});
  const tabs = h("nav", {class: "row", "aria-label": "Wazuh views"});
  const controls = h("div", {class: "stack", hidden: true}, tabs, search);
  main.append(h("div", {class: "pagehead"}, h("h1", null, "Wazuh"), h("p", {class: "lead"}, "Repeated alerts appear together for each agent. Expand a problem to investigate.")),
    monitorTabs("wazuh"), error, summary, controls, list);

  async function act(r, action) {
    const turn = ++revision;
    try {
      const fresh = await api("/api/wazuh/" + r.id, {body: {action}});
      if (turn === revision) render(fresh);
    } catch (e) { error.textContent = e.message; }
  }
  function problem(r) {
    const title = h("summary", null, r.title);
    const detail = h("details", {open: selected === r.id || !!list.querySelector("#wz-" + r.id + "[open]"), id: "wz-" + r.id}, title,
      h("div", {class: "stack tight"}, h("p", null, ["Rule " + r.rule, r.provider, r.events.length && "Event IDs " + r.events.join(", "), r.account, r.source, r.detail].filter(Boolean).join(" · ")),
        h("p", null, "First in window · ", when(r.first)), h("p", null, r.advice),
        h("div", {class: "row"}, r.guest && link("#/virtual/guests/" + r.guest, "Possible Proxmox guest"),
          r.device && link("#/devices/" + r.device, "Possible inventory match"),
          can("incidents") && button(r.ack ? "Undo acknowledgment" : "Acknowledge", null, () => act(r, r.ack ? "undo" : "ack")),
          can("incidents") && button(r.muted > data.now ? "Resume notices" : "Mute for 24 hours", null, () => act(r, r.muted > data.now ? "resume" : "mute")),
          ticketLink("wazuh", r.id))));
    return [badge(severity(r.level) + " · " + r.level, r.level >= 12 ? "problem" : r.level >= 7 ? "attention" : ""),
      [h("b", null, r.name), h("div", {class: "dim small"}, r.ip || "Agent " + r.agent)], detail, number(r.count), when(r.last),
      h("div", {class: "stack tight"}, r.quiet ? "Quiet" : "Active", r.ack && badge("Acknowledged by " + r.ack),
        r.muted > data.now && badge("Muted until " + when(r.muted)))];
  }
  function draw() {
    if (!data || !data.state.on) return;
    const opts = ["Active", "Recurring", "Authentication", "Acknowledged", "History", "All"];
    const extra = data.extra, kind = tab === "Agents" ? "agents" : tab === "Vulnerabilities" ? "vulns" : "";
    if (extra.agents) opts.push("Agents");
    if (extra.vulns) opts.push("Vulnerabilities");
    if (!opts.includes(tab)) tab = "Active";
    redraw(tabs, opts.map(t => button(t, null, () => { tab = t; selected = page = 0; draw(); },
      {"aria-pressed": tab === t ? "true" : "false", class: tab === t ? "primary" : "quiet"})));
    const q = search.value.trim().toLowerCase();
    let headers = ["Severity", "Agent", "Problem", "Occurrences", "Last seen", "Status"], row = problem;
    let rows = data.rows.filter(r => selected ? selected === r.id : tab === "Active" ? !r.quiet : tab === "History" ? r.quiet :
      tab === "Recurring" ? r.current && r.count > 1 : tab === "Authentication" ? r.current && r.category === tab : tab === "Acknowledged" ? r.ack : true);
    if (kind) {
      if (!extra[kind] || extra[kind].error) return redraw(list, h("p", {class: "error"}, extra[kind]?.error || "This source is disabled."));
      rows = extra[kind].rows;
      if (kind === "agents") {
        headers = ["Agent", "ID", "Last reported status", "Version", "Observed"];
        row = r => [r.name, r.agent, r.status, r.version || "–", when(r.at)];
      } else {
        headers = ["Vulnerability", "Severity", "Affected agents"];
        row = r => [r.cve, r.severity, h("details", null, h("summary", null, Object.keys(r.hosts).length), Object.values(r.hosts).join(", "))];
      }
    }
    if (q) rows = rows.filter(r => JSON.stringify(r).toLowerCase().includes(q));
    page = Math.min(page, Math.max(0, Math.ceil(rows.length / size) - 1));
    const start = size * page;
    redraw(list, h("div", {class: "row"}, h("p", {class: "dim", role: "status"}, rows.length ? (start + 1) + "–" + Math.min(start + size, rows.length) + " of " + number(rows.length) : "No matching results"),
      page > 0 && button("Previous", null, () => { page--; draw(); }), start + size < rows.length && button("Next", null, () => { page++; draw(); })),
      rows.length > 0 && table(headers, rows.slice(start, start + size).map(row), {label: "Wazuh " + tab}),
      !kind && h("p", {class: "dim small"}, "Counts cover each problem’s last recorded 24-hour window. Quiet means no recent event in the last successful search. It does not confirm recovery."));
  }
  function render(d) {
    data = d;
    error.textContent = "";
    const s = d.state, active = d.rows.filter(r => !r.quiet), current = d.rows.filter(r => r.current);
    const metrics = [["Active problems", active.length], ["High or critical", active.filter(r => r.level >= 12).length],
      ["Affected agents", new Set(active.map(r => r.agent)).size], ["Alerts in 24 hours", current.reduce((n, r) => n + r.count, 0)]];
    redraw(summary, h("div", {class: "row"}, stateLine(s, d.now),
      can("connections") && link("#/settings/connections?show=wazuh", "Wazuh settings"),
      d.dashboard && h("a", {href: d.dashboard, target: "_blank", rel: "noopener noreferrer"}, "Open Wazuh Dashboard")),
      !s.on && h("p", {class: "panel"}, "Wazuh is off. Connect a read-only indexer account in Settings → Connections."),
      s.on && !s.worked && h("p", null, "Waiting for the first successful refresh."),
      s.on && s.worked && h("div", {class: "row"}, metrics.map(([name, value]) => h("div", {class: "panel"}, h("div", {class: "dim"}, name), h("strong", null, number(value))))),
      s.on && s.worked && h("p", {class: "dim"}, "Last snapshot · ", when(s.worked), " · Minimum level ", d.minimum,
        s.error ? " · Refresh failed. Showing previous data." : ""),
      Object.values(d.extra).some(x => x.error) && h("p", {class: "error"}, "An optional source failed. Open its tab for details."));
    controls.hidden = !s.on || !s.worked;
    if (controls.hidden) redraw(list); else draw();
  }
  state.leave = poll(async alive => {
    const turn = revision, d = await api("/api/wazuh");
    if (alive() && turn === revision) render(d);
  }, 60000, e => { error.textContent = e.message; redraw(summary, "Refresh failed. Retrying automatically."); });
}
