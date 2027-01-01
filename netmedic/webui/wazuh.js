import {api, button, can, errorLine, h, loading, monitorTabs, poll, redraw, state, table, when} from "/api.js";
import {stateLine} from "/connections.js";
import {ticketLink} from "/tickets.js";

import {store, stored} from "/frame.js";
import {fitting} from "/tablekit.js";
import {across, severity, ranks, problems, matches, contains, vulnerabilities} from "/wazuhrows.js";
const badge = (text, style = "") => h("span", {class: "badge " + style}, text);
const link = (href, text) => h("a", {href}, text);
const number = n => n.toLocaleString();
const size = 50;
const WORSE = 4102444800;          // wazuh.py: muted until it gets worse
const MUTES = [["day", "24 hours"], ["week", "7 days"], ["month", "30 days"], ["worse", "Until it gets worse"]];

export function wazuhPage(main, id, query) {
  let selected = Number(query.get("problem")), tab = selected ? "All" : "Active", page = 0, data, revision = 0;
  const error = errorLine(), summary = h("div", {class: "stack"}, loading()), list = h("div", {class: "stack"});
  const search = h("input", {type: "search", placeholder: "Agent, rule, account, IP or CVE", "aria-label": "Search Wazuh",
    oninput: () => { selected = page = 0; draw(); }});
  const tabs = h("nav", {class: "row", "aria-label": "Wazuh views"});
  let sort = 0, descending = true, agentNames = new Map(), inventory = new Map();
  let single = stored("wazuh-rows") === "computer";
  const joined = rows => single ? problems(rows) : across(rows), hushed = r => r.muted > data.now;
  /** The widths of the columns: of the problems, the agents and the vulnerabilities, each for itself. */
  const fits = Object.fromEntries(["problems", "agents", "vulnerabilities"].map(k => { const x = fitting("wazuh-" + k, () => draw(), false); return [k, {...x, box: h("details", null, h("summary", null, "Columns"), h("div", {class: "row"}, x.tools), x.note)}]; }));
  const dragging = () => Object.values(fits).some(x => x.busy());
  const reset = () => { selected = page = 0; draw(); };
  const options = pairs => pairs.map(([value, label]) => h("option", {value}, label));
  const picker = (name, pairs) => h("select", {"aria-label": name, onchange: reset}, options(pairs));
  const agent = picker("Exact agent", []), level = picker("Severity", [["", "All severities"], ["urgent", "High or critical"],
    ...Object.keys(ranks).map(k => [k, k])]);
  const group = picker("Group vulnerabilities by", [["agent", "By computer"], ["software", "By software"], ["cve", "By CVE"], ["severity", "By severity"]]);
  const status = picker("Agent status", [["", "All agents"], ["active", "Connected"], ["disconnected", "Disconnected"]]);
  function view(t, clear = false, filter = "") {
    if (clear) {
      search.value = agent.value = status.value = "";
      if (t === "Agents") status.value = filter;
      level.value = t === "Agents" ? "" : filter;
    }
    tab = t;
    sort = tab === "Agents" ? 4 : tab === "Vulnerabilities" ? 1 : 0;
    descending = true;
    reset();
  }
  const controls = h("div", {class: "stack", hidden: true}, tabs, h("div", {class: "filters"}, search, agent, level, status, group,
    button("Clear filters", null, () => view(tab, true))));
  const progress = h("div", {role: "status"});
  main.append(h("div", {class: "pagehead"}, h("h1", null, "Wazuh"), h("p", {class: "lead"}, "Repeated alerts appear together, and the same problem on several computers is one row. Expand it to investigate.")),
    monitorTabs("wazuh"), error, summary, controls, list);

  /** Details that make their content when they are opened, and stay open when the list is drawn again. */
  function fold(id, title, fill) {
    const box = h("div", {class: "stack tight"}), open = !!list.querySelector("#" + id + "[open]");
    const make = () => { if (!box.childElementCount) box.append(...fill()); };
    if (open) make();
    return h("details", {id, open, ontoggle: ev => { if (ev.currentTarget.open) make(); }}, h("summary", null, title), box);
  }
  /** Acknowledging and muting, for one problem or for all that a row stands for. */
  function actions(rows, id) {
    if (!can("incidents")) return null;
    const all = rows.length > 1 ? " all " + rows.length : "", acked = rows.every(r => r.ack), muted = rows.every(hushed);
    return [button((acked ? "Undo acknowledgment" : "Acknowledge") + (all && (acked ? " of" + all : all)), null, () => act(rows, acked ? "undo" : "ack")),
      muted ? button("Resume notices", null, () => act(rows, "resume")) : fold("mute-" + id, "Mute" + all + "…", () => [
        h("div", {class: "row"}, MUTES.map(([until, text]) => button(text, null, () => act(rows, "mute", until), {class: "small"}))),
        h("p", {class: "dim small"}, "Muted problems leave the Active view and send no notices. A higher level always ends it. “Until it gets worse” also ends when there are three times as many alerts in 24 hours, and at least 20 more.")])];
  }
  async function act(rows, action, until = "day") {
    const turn = ++revision;
    try {
      const fresh = await api("/api/wazuh/many", {body: {ids: rows.map(r => r.id), action, until}});
      if (turn === revision) render(fresh);
    } catch (e) { error.textContent = e.message; }
  }
  function problem(r) {
    const title = h("summary", null, [r.title, r.provider, r.events.length && "Event " + r.events.join(", "), r.app, r.code].filter(Boolean).join(" · "));
    const detail = h("details", {open: selected === r.id || !!list.querySelector("#wz-" + r.id + "[open]"), id: "wz-" + r.id}, title,
      h("div", {class: "stack tight"}, h("p", null, ["Rule " + r.rule, r.provider, r.events.length && "Event IDs " + r.events.join(", "), r.account, r.source, r.detail].filter(Boolean).join(" · ")),
        h("p", null, "First in window · ", when(r.first)), h("p", null, r.advice),
        h("div", {class: "row"}, r.guest && link("#/virtual/guests/" + r.guest, "Possible Proxmox guest"),
          r.device && link("#/devices/" + r.device, "Possible inventory match"),
          actions([r], r.id), ticketLink("wazuh", r.id))));
    return [badge(severity(r.level) + " · " + r.level, r.level >= 12 ? "problem" : r.level >= 7 ? "attention" : ""),
      [h("b", null, r.name), h("div", {class: "dim small"}, r.ip || "Agent " + r.agent)], detail, number(r.count), when(r.last),
      h("div", {class: "stack tight"}, r.quiet ? "Quiet" : "Active", r.ack && badge("Acknowledged by " + r.ack),
        hushed(r) && badge(r.muted >= WORSE ? "Muted until it gets worse" : "Muted until " + when(r.muted)))];
  }
  function agentLink(id, name) {
    const device = inventory.get(id);
    return device && can("devices") ? h("a", {href: "#/devices/" + device, title: "Possible inventory match"}, name) : name;
  }
  const counted = r => [r.quiet ? "Quiet" : "Active", ...["ack", "muted"].map(k => {
    const n = r.children.filter(c => k === "ack" ? c.ack : hushed(c)).length;
    return n ? badge(n + (k === "ack" ? " acknowledged" : " muted")) : null;
  })];
  /** What one computer has: a problem, or several that belong together. */
  function onAgent(r) {
    if (r.children.length < 2) return problem(r)[2];
    return fold("group-" + r.id, r.product ? r.product + " · " + r.children.length + " vulnerability findings" : r.title, () => [
      h("p", null, "First in window · ", when(r.first)), h("div", {class: "row"}, actions(r.children, "group-" + r.id)),
      ...r.children.map(child => h("div", {class: "panel"}, "Rule " + child.rule + " · Level " + child.level + " · " +
        number(child.count) + " occurrences · Last ", when(child.last), problem(child)[2]))]);
  }
  function aggregate(r) {
    const cells = problem(r.computers ? r.children[0] : r);
    if (r.computers) {
      const names = r.computers.map(c => c.name), title = [r.product || r.title, r.provider, r.events.length && "Event " + r.events.join(", "), r.app, r.code].filter(Boolean).join(" · ");
      cells[0] = badge(severity(r.level) + " · " + r.level, r.level >= 12 ? "problem" : r.level >= 7 ? "attention" : "");
      cells[1] = [h("b", null, r.name), h("div", {class: "dim small"}, names.slice(0, 3).join(", ") + (names.length > 3 ? " and " + (names.length - 3) + " more" : ""))];
      cells[2] = fold("all-" + r.id, title, () => [h("p", null, "First in window · ", when(r.first)), h("p", null, r.advice), h("div", {class: "row"}, actions(r.children, "all-" + r.id)),
        ...[...r.computers].sort((a, b) => b.level - a.level || b.count - a.count).map(c => h("div", {class: "oncomputer"}, h("p", null, h("b", null, agentLink(c.agent, c.name)), " · " + number(c.count) + " occurrences · Last ", when(c.last), " · ", counted(c)), onAgent(c)))]);
      cells[3] = number(r.count); cells[4] = when(r.last); cells[5] = counted(r);
      return cells;
    }
    cells[1] = [agentLink(r.agent, r.name), h("div", {class: "dim small"}, r.ip || "Agent " + r.agent)];
    if (r.children.length > 1) { cells[2] = onAgent(r); cells[5] = counted(r); }
    return cells;
  }
  function vulnerability(r) {
    // Materialize large package lists only on demand.
    const box = h("div"), details = h("details", {ontoggle: () => {
      if (!details.open || box.childElementCount) return;
      for (const d of r.details) {
        const cve = d.reference ? h("a", {href: d.reference,
          target: "_blank", rel: "noopener noreferrer"}, d.cve) : d.cve;
        box.append(h("p", null, agentLink(d.agent, d.name), " · ", cve, " · ",
          [d.severity, d.product, d.version, d.score && "CVSS " + d.score, d.detected].filter(Boolean).join(" · ")));
      }
    }}, h("summary", null, r.label), box);
    return [details, r.severity, r.cves.size, r.hosts.size];
  }
  function draw() {
    if (!data || !data.state.on) return;
    const opts = ["Active", "Recurring", "Authentication", "Windows", "Acknowledged", "Muted", "Snapshot", "History", "All"];
    const extra = data.extra;
    if (extra.agents) opts.push("Agents");
    if (extra.vulns) opts.push("Vulnerabilities");
    if (!opts.includes(tab)) return view("Active");
    const agents = tab === "Agents", vulns = tab === "Vulnerabilities";
    group.hidden = !vulns;
    status.hidden = !agents;
    level.hidden = agents;
    redraw(tabs, opts.map(t => button(t, null, () => view(t),
      {"aria-pressed": String(tab === t), class: tab === t ? "primary" : "quiet"})));
    const q = search.value.trim().toLowerCase(), exact = agent.value;
    const source = agents ? extra.agents : vulns ? extra.vulns : null;
    if (source?.error) return redraw(list, h("p", {class: "error"}, source.error));
    let rows, headers, keys, row;
    if (agents) {
      rows = source.rows.filter(r => (!exact || exact === r.agent) && (!status.value || status.value === r.status) &&
        contains(q, [r.name, r.agent, r.ip, r.version, r.status]));
      headers = ["Agent", "ID", "Last reported status", "Version", "Observed"];
      keys = [r => r.name, r => r.agent, r => r.status, r => r.version, r => r.at];
      row = r => [[agentLink(r.agent, r.name), r.ambiguous && badge("Ambiguous match")], r.agent, r.status, r.version || "–", when(r.at)];
    } else if (vulns) {
      rows = vulnerabilities(source.rows, group.value, exact, q, level.value);
      headers = ["Vulnerability group", "Highest severity", "CVEs", "Affected agents"];
      keys = [r => r.label, r => ranks[r.severity] || 0, r => r.cves.size, r => r.hosts.size];
      row = vulnerability;
    } else {
      const visible = r => {
        if (selected) return selected === r.id;
        if (!matches(r, exact, q)) return false;
        switch (tab) {
          case "Active": return !r.quiet && !hushed(r);
          case "History": return r.quiet;
          case "Authentication": return r.current && r.category === tab;
          case "Windows": return r.current && r.provider;
          case "Acknowledged": return r.ack;
          case "Muted": return hushed(r);
          case "Snapshot": return r.current;
          case "Recurring": return r.current;
          default: return true;
        }
      };
      rows = joined(data.rows.filter(visible)).filter(r => (tab !== "Recurring" || r.count > 1) &&
        (!level.value || (level.value === "urgent" ? r.level >= 12 : severity(r.level) === level.value)));
      headers = ["Severity", "Agent", "Problem", "Occurrences", "Last seen", "Status", "First seen", "Rule", "Provider", "Category"];
      keys = [r => r.level, r => r.name, r => r.product || r.title, r => r.count, r => r.last, r => r.quiet,
        r => r.first, r => r.rule, r => r.provider, r => r.category];
      row = r => [...aggregate(r), when(r.first), [...new Set(r.children.map(c => c.rule))].join(", "), r.provider || "–", r.category];
    }
    const key = keys[sort], collate = new Intl.Collator(undefined, {numeric: true});
    rows.sort((a,b) => (descending ? -1 : 1) * (typeof key(a) === "number" ? key(a) - key(b) :
      collate.compare(String(key(a)), String(key(b)))) || (b.last || 0) - (a.last || 0));
    const heads = headers.map((text, i) => ({text, sort: i !== sort ? "none" : descending ? "descending" : "ascending",
      onsort: () => { descending = i === sort ? !descending : [0,3,4,6].includes(i); sort = i; page = 0; draw(); }}));
    page = Math.min(page, Math.max(0, Math.ceil(rows.length / size) - 1));
    const start = size * page, fit = fits[agents ? "agents" : vulns ? "vulnerabilities" : "problems"];
    const quietly = tab === "Active" && !selected ? data.rows.filter(r => !r.quiet && hushed(r)).length : 0;
    redraw(list, !source && h("div", {class: "row spread"}, h("span", {class: "segments", role: "group", "aria-label": "What is one row"}, [[false, "One row per problem"], [true, "One row per computer"]].map(([k, text]) =>
      h("button", {type: "button", "aria-pressed": single === k, onclick: () => { single = k; store("wazuh-rows", k ? "computer" : ""); page = 0; render(data); }}, text))),
      quietly > 0 && button(number(quietly) + " muted, not shown here", null, () => view("Muted", true), {class: "small"})),
      source?.skipped > 0 && h("p", {class: "dim"}, number(source.skipped) + " entries could not be read and were left out."),
      h("div", {class: "row"}, h("p", {class: "dim", role: "status"}, rows.length ? (start + 1) + "–" + Math.min(start + size, rows.length) + " of " + number(rows.length) : "No matching results"),
      page > 0 && button("Previous", null, () => { page--; draw(); }), start + size < rows.length && button("Next", null, () => { page++; draw(); })),
      rows.length > 0 && fit.box,
      rows.length > 0 && fit.sized(table(heads, rows.slice(start, start + size).map(row), {label: "Wazuh " + tab, class: source ? "" : "wazuhlist"}), headers),
      !source && h("p", {class: "dim small"}, "Counts cover each problem’s last recorded 24-hour window. Quiet does not confirm recovery."));
  }
  function showProgress(s) {
    const p = s.progress || {};
    progress.textContent = s.busy ? "Synchronizing · " + (p.stage || "starting") + " · " + number(p.processed || 0) + " records" :
      p.seconds != null ? "Last refresh took " + p.seconds + " s" + (s.info?.read != null ? " and read " + number(s.info.read) + " alerts" : "") : "";
  }
  async function refresh(ev) {
    ev.currentTarget.disabled = true;
    const turn = ++revision;
    try {
      progress.textContent = "Requesting refresh…";
      await api("/api/connections/wazuh/now", {body: {}});
      const fresh = await api("/api/wazuh");
      if (turn === revision) render(fresh);
    } catch (e) {
      error.textContent = e.message;
      progress.textContent = "";
      if (refreshButton) refreshButton.disabled = false;
    }
  }
  const refreshButton = can("connections") && button("Synchronize now", "again", refresh);
  function render(d) {
    data = d;
    error.textContent = "";
    const s = d.state, shown = d.rows.filter(r => !r.quiet && !hushed(r)), active = joined(shown), current = joined(d.rows.filter(r => r.current));
    agentNames = new Map();
    inventory = new Map();
    for (const r of [...d.rows, ...(d.extra.agents?.rows || [])]) {
      agentNames.set(r.agent, r.name);
      if (r.device && !inventory.has(r.agent)) inventory.set(r.agent, r.device);
      if (r.ambiguous || (r.device && inventory.get(r.agent) !== r.device)) inventory.set(r.agent, null);
    }
    for (const v of d.extra.vulns?.rows || []) {
      for (const [id, name] of Object.entries(v.hosts)) if (!agentNames.has(id)) agentNames.set(id, name);
    }
    const prior = agent.value;
    if (prior && !agentNames.has(prior)) agentNames.set(prior, "Unavailable");
    agent.replaceChildren(...options([["", "All agents"], ...[...agentNames].map(([id, name]) => [id, name + " · " + id])
      .sort((a,b) => a[1].localeCompare(b[1]))]));
    agent.value = prior;
    const total = current.reduce((n, r) => n + r.count, 0);
    const metrics = [["Active problems", active.length, "Active"], ["High", active.filter(r => r.level >= 12 && r.level < 15).length, "Active", "High"],
      ["Critical", active.filter(r => r.level >= 15).length, "Active", "Critical"],
      ["Affected agents", new Set(shown.map(r => r.agent)).size, "Active"],
      ["Alerts in 24 hours", total, "Snapshot"], ["Repeated alerts", total - problems(d.rows.filter(r => r.current)).length, "Recurring"],
      ["Recurring problems", current.filter(r => r.count > 1).length, "Recurring"]];
    if (d.extra.agents && !d.extra.agents.error) {
      for (const [label, value] of [["Connected", "active"], ["Disconnected", "disconnected"]])
        metrics.push([label, d.extra.agents.rows.filter(r => r.status === value).length, "Agents", value]);
    }
    if (d.extra.vulns && !d.extra.vulns.error) metrics.push(["Current CVEs", d.extra.vulns.rows.length, "Vulnerabilities"]);
    if (refreshButton) refreshButton.disabled = s.busy;
    showProgress(s);
    redraw(summary, h("div", {class: "row"}, s.busy || (s.on && !s.worked && !s.error) ? badge(s.busy ? "Refreshing" : "Awaiting first refresh") : stateLine(s, d.now),
      s.on && refreshButton, progress, can("connections") && link("#/settings/connections?show=wazuh", "Wazuh settings"),
      d.dashboard && h("a", {href: d.dashboard, target: "_blank", rel: "noopener noreferrer"}, "Open Wazuh Dashboard")),
      !s.on && h("p", {class: "panel"}, "Wazuh is off. Connect a read-only indexer account in Settings → Connections."),
      s.on && h("div", {class: "row dim small"}, s.tried && "Last attempt " + when(s.tried), s.next && "Next refresh " + when(s.next),
        ...[["alerts", "Alerts"], ["agents", "Agents"], ["vulns", "Vulnerabilities"]].map(([k, label]) => {
          const source = d.extra[k], issue = k === "alerts" ? s.error : source?.error;
          return badge(label + " · " + (issue ? "Failed" : !s.worked ? "Pending" : k !== "alerts" && !source ? "Off" : "Last snapshot OK"), issue ? "attention" : "");
        })),
      s.on && s.worked && h("div", {class: "row"}, metrics.map(([name, value, t, filter]) =>
        h("button", {type: "button", class: "panel", onclick: () => {
          if (t === "Vulnerabilities") group.value = "cve";
          view(t, true, filter);
        }}, name, " · ", h("strong", null, number(value))))),
      s.on && s.worked && h("p", {class: "dim"}, "Last snapshot · ", when(s.worked), " · Minimum level ", d.minimum,
        s.error ? " · Refresh failed. Showing previous data." : ""),
      s.on && s.worked && s.info?.skipped > 0 && h("p", {class: "attention", id: "wz-skipped"}, number(s.info.skipped) + (s.info.skipped === 1 ? " alert" : " alerts") + " of the last 24 hours could not be read and are not counted here. " + s.info.why),
      Object.values(d.extra).some(x => x.error) && h("p", {class: "error"}, "An optional source failed. Open its tab for details."));
    controls.hidden = !s.on || !s.worked;
    if (controls.hidden) redraw(list); else draw();
  }
  // Poll only the small status response during a sync. Reload the snapshot on completion.
  let fetched = 0;
  state.leave = poll(async alive => {
    const turn = revision;
    if (dragging()) return;          // the next round shows what is new
    if (data && Date.now() - fetched < 60000) {
      const s = await api("/api/wazuh/status");
      if (!alive() || turn !== revision) return;
      if (s.busy || (!data.state.busy && s.on === data.state.on && s.tried === data.state.tried && s.worked === data.state.worked)) {
        data.state.busy = s.busy;
        if (refreshButton) refreshButton.disabled = s.busy;
        showProgress(s);
        return;
      }
    }
    const d = await api("/api/wazuh");
    if (alive() && turn === revision && !dragging()) { fetched = Date.now(); render(d); }
  }, 5000, e => { fetched = 0; error.textContent = e.message; });
}
