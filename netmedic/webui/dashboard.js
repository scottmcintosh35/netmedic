// The home page. It shows what recent tests have found; what was not tested lately says so.
import {advanced, ago, api, badge, can, errorLine, h, linkButton, loading, plural, poll, redraw, size, solve, state, statusIcon, statusText, table, technician, when} from "/api.js";
import {favoritesTable, launch, quickCheck} from "/advanced.js";
import {ring, trafficChart} from "/charts.js";
import {explain} from "/help.js";
import {icon} from "/icons.js";
import {watchLine} from "/monitor.js";
import {runsTable, scoreDetails} from "/results.js";
import {knownNow} from "/known.js";
import {banner, problemCards} from "/simple.js";
import {technicianHome} from "/techhome.js";
import {ticketsWidget} from "/tickets.js";
import {zabbixWidget} from "/zabbix.js";

const CARD = {network: ["local"], internet: ["internet"], dns: ["dns", "DNS"], gateway: ["gateway", "Gateway"], latency: ["gauge", "Latency"], loss: ["chart", "Packet Loss"], stability: ["pulse"], website: ["browser"]};
export function homePage(main) {
  const error = errorLine(), go = (p, b) => { b.disabled = true; solve(p).catch(e => { error.textContent = e.message; b.disabled = false; }); }, tech = advanced(), simple = !tech && !technician(), stops = [];
  const summary = h("section", {class: "panel summary", "aria-label": "Network health"}, loading()), cards = h("div", {class: "tiles"}), extra = h("div", {class: "stack"});
  const parts = h("section", null, h("div", {class: "sectionhead"}, h("h2", null, "Status of each part"), h("p", {class: "dim"}, "From the latest tests on this server.")), cards);
  // Simple mode asks first. What is known already stands above the choices, and they wait for it a moment, so that nothing moves under a finger.
  const news = h("div"), cards12 = simple && problemCards(), ask = simple && h("section", {class: "askfirst", "aria-label": "Help"}, h("div", {class: "sectionhead"}, h("h2", {class: "big"}, "How can we help you today?"), h("p", {class: "dim"}, "Choose the one that fits best.")), news, cards12);
  if (simple) { cards12.hidden = true; const open = () => { cards12.hidden = false; }; setTimeout(open, 1200); stops.push(knownNow(news, open)); }
  // The rest appears together with the status, so that nothing moves under a finger; with a slow connection it does not wait.
  const rest = h("div", {class: "stack", hidden: true}), show = () => { rest.hidden = false; };
  setTimeout(show, 1500);
  const unfinished = ["open", "later"].includes(state.me.setup) && h("p", {class: "hint row spread"}, h("span", null, "NetMedic is not completely set up yet."), h("span", {class: "row"}, h("a", {href: "#/setup"}, "Continue the setup"), h("button", {type: "button", class: "quiet", onclick: async ev => { const p = ev.currentTarget.closest("p"); try { await api("/api/setup", {body: {state: "done"}}); state.me.setup = "done"; p.remove(); } catch (e) { error.textContent = e.message; } }}, "Do not remind me")));
  main.append(...[h("h1", {class: "offscreen"}, "Home"), banner(), unfinished, error, ...(simple ? [ask, summary, rest] : [summary, rest])].filter(Boolean));
  if (tech) rest.append(parts, extra);
  else if (simple) rest.append(parts);
  let detailsOpen = false;
  function draw(d) {
    const last = d.last, run = h("button", {type: "button", class: "primary big", onclick: ev => go({problem: "health"}, ev.currentTarget)}, icon("play", 18), h("span", null, "Run Complete Health Check"));
    const counts = d.overall === "untested" ? null : [d.problems ? h("span", {class: "count problem"}, statusIcon("problem", 16), plural(d.problems, "problem")) : h("span", {class: "count healthy"}, statusIcon("healthy", 16), "No problems"),
      d.warnings ? h("span", {class: "count attention"}, statusIcon("attention", 16), plural(d.warnings, "warning")) : h("span", {class: "count"}, "No warnings")];
    const scored = d.health && h("details", {class: "score", open: detailsOpen, ontoggle: ev => { detailsOpen = ev.target.open; }}, h("summary", {"aria-label": `Health score ${d.health.score} of 100. Show how it is calculated`}, ring(d.health.score, d.health.grade), h("span", {class: "scorelabel"}, "Health score"), h("span", {class: "dim small"}, "tested " + ago(d.health.time, d.now))), scoreDetails(d.health));
    const focus = summary.contains(document.activeElement) && document.activeElement.dataset.key;
    summary.replaceChildren(
      h("div", {class: "summarymain"}, h("div", {class: "state " + d.overall}, statusIcon(d.overall, 44), h("div", null, h("p", {class: "dim"}, "Network health"), h("p", {class: "verdict"}, statusText(d.overall)))),
        h("p", null, d.overall === "untested" ? "There is no recent test. Run the complete health check to see how the network is doing." : null, counts && h("span", {class: "counts"}, counts)),
        d.server && h("p", {class: "row nowrap start"}, statusIcon(d.server.status, 18), h("span", null, "On this server: ", d.server.run ? h("a", {href: "#/job/" + d.server.run}, d.server.value) : d.server.value)),
        h("p", {class: "dim"}, last ? `Last completed test: ${when(last.time)} (${ago(last.time, d.now)})` : "No test has been completed yet."),
        watchLine(d.monitor),
        d.offline && h("p", {class: "dim"}, "Offline mode: only the local network is tested."),
        h("div", {class: "row"}, run, last && last.run && linkButton("View Results", "report", "#/job/" + last.run),
          d.running.map(j => linkButton("Running: " + j.title, "running", "#/job/" + j.id, {class: "button live"})))),
      ...(scored ? [scored] : []));
    summary.querySelectorAll("button, a, summary").forEach((e, i) => { e.dataset.key = i; if (String(i) === focus) e.focus(); });
    const at = cards.contains(document.activeElement) && document.activeElement.dataset.key;
    cards.replaceChildren(...d.cards.map(c => h("article", {class: "tile " + c.status}, h("div", {class: "tilehead"}, icon(CARD[c.id][0], 22), h("h3", null, c.label), CARD[c.id][1] && explain(CARD[c.id][1])),
      badge(c.status), h("p", {class: "tilevalue"}, c.value || (c.status === "untested" ? "No recent test" : "")), c.time && h("p", {class: "dim small"}, ago(c.time, d.now), c.run && [" · ", h("a", {href: "#/job/" + c.run, "data-key": c.id, "aria-label": "Details: " + c.label}, "Details")], c.watched && [" · ", h("a", {href: "#/monitor", "data-key": c.id, "aria-label": "Monitoring: " + c.label}, "watched")]))));
    if (at) { const a = cards.querySelector(`[data-key="${at}"]`); if (a) a.focus(); }
  }
  const failed = e => { show(); if (e.status !== 401) { error.textContent = e.message; error.dataset.poll = "1"; } };
  stops.push(poll(async alive => {
    if (document.querySelector(".popover")) return;
    const d = await api("/api/status");
    if (!alive()) return;
    draw(d); show();
    if (error.dataset.poll) { error.textContent = ""; delete error.dataset.poll; }
  }, 5000, failed));
  // Of other systems, if an administrator wants them here.
  const widgets = h("div", {class: "widgets"}), shown = {zabbix: ["technical details", zabbixWidget], desk: ["technical details", ticketsWidget]};
  for (const name of technician() ? [] : state.me.widgets || []) if (shown[name] && can(shown[name][0])) { const box = h("div"); widgets.append(box); stops.push(poll(async () => { await shown[name][1](box); }, 30000, e => { if (e.status !== 401) redraw(box, h("section", {class: "panel"}, h("p", {class: "error"}, e.message))); })); }
  if (widgets.children.length) summary.after(widgets);
  if (tech) stops.push(liveNetwork(extra, error, failed));
  if (technician()) stops.push(technicianHome(rest));
  state.leave = () => stops.forEach(stop => stop());
}

/** Advanced mode: what this server's network is doing right now, refreshed every two seconds. */
function liveNetwork(main, error, failed) {
  const go = (c, v) => launch(c, v).catch(e => { error.textContent = e.message; }), facts = h("dl", {class: "facts"}), picker = h("select", {id: "iface-picker"});
  const plot = h("div", {class: "chart"}), samples = h("div", {class: "scroll"}), ifaces = h("div"), recent = h("div"), all = h("button", {type: "button", class: "quiet", hidden: true}, ""), stars = h("div");
  const drawStars = () => stars.replaceChildren(favoritesTable(go, error, drawStars));
  drawStars();
  main.append(quickCheck(go), h("section", {class: "panel"}, h("h2", null, "Favorites"), stars),
    h("section", {class: "panel"}, h("div", {class: "row spread"}, h("h2", null, "Traffic"), h("div", {class: "row"}, h("label", {htmlFor: "iface-picker"}, "Interface"), picker)), facts,
      h("div", {class: "row"}, h("span", null, h("i", {class: "key k1"}), "Received"), h("span", null, h("i", {class: "key k2"}), "Sent")), plot, h("details", null, h("summary", null, "Show as a table"), samples)),
    h("section", {class: "panel"}, h("div", {class: "row spread"}, h("h2", null, "Interfaces"), all), ifaces),
    h("section", {class: "panel"}, h("div", {class: "row spread"}, h("h2", null, "Recent runs"), h("a", {href: "#/runs"}, "All runs")), recent));
  const history = {};
  let chosen = null, picked = false, last = null, showAll = false, n = 0, known = "";
  const redraw = () => { if (chosen) trafficChart(plot, samples, history[chosen] || []); };
  picker.addEventListener("change", () => { chosen = picker.value; picked = true; redraw(); });
  all.addEventListener("click", () => { showAll = !showAll; drawIfaces(last); });
  function drawIfaces(d) {
    const more = d.links.filter(l => l.member && l.kind === "veth");
    all.hidden = !more.length; all.textContent = showAll ? "Hide container interfaces" : `Show ${plural(more.length, "container interface")}`;
    ifaces.replaceChildren(table(["Name", "State", "Addresses", {text: "Received", num: true}, {text: "Sent", num: true}, {text: "Errors", num: true}], d.links.filter(l => showAll || !more.includes(l)).map(l => [h("span", {class: "mono"}, l.name),
      h("span", {class: "badge " + (l.up ? "healthy" : "untested")}, statusIcon(l.up ? "healthy" : "untested", 16), l.up ? "Up" : "Down"), h("span", {class: "mono"}, l.addresses.join(", ") || "–"), size(l.rx_bytes), size(l.tx_bytes), h("span", {class: l.errors ? "s-bad" : null}, l.errors)]), {label: "Interfaces"}));
  }
  /** Gateway, DNS and the list of interfaces can change at any time; the interface that somebody picked stays while it exists. */
  function drawFacts(d) {
    const names = d.links.filter(l => !l.loopback && !(l.member && l.kind === "veth")).map(l => l.name);
    if (!names.includes(chosen)) picked = false;
    if (!picked) chosen = names.includes(d.gateway_iface) ? d.gateway_iface : names[0] || null;
    const now = JSON.stringify([names, d.gateway, d.gateway_iface, d.dns, d.root, chosen]);
    if (now === known) return;
    known = now;
    picker.replaceChildren(...names.map(x => h("option", {value: x, selected: x === chosen}, x)));
    facts.replaceChildren(...[["Gateway", d.gateway ? `${d.gateway} on ${d.gateway_iface}` : d.blocked ? "not known" : "none"], ["DNS", d.dns.join(", ") || "none"], ["Privileges", d.root ? "full" : "limited: some tools need root"]].map(([k, v]) => h("div", null, h("dt", null, k), h("dd", null, v))));
  }
  return poll(async alive => {
    const d = await api("/api/overview");
    if (!alive()) return;
    for (const l of d.links) {
      const before = last && last.links.find(x => x.name === l.name), list = history[l.name] = history[l.name] || [], dt = last && d.time - last.time;
      if (before && l.rx_bytes >= before.rx_bytes && l.tx_bytes >= before.tx_bytes) list.push({t: d.time, a: (l.rx_bytes - before.rx_bytes) * 8 / dt, b: (l.tx_bytes - before.tx_bytes) * 8 / dt});
      if (list.length > 90) list.shift();
    }
    last = d; drawFacts(d); drawIfaces(d); redraw();
    if (n++ % 5 === 0) { const jobs = await api("/api/jobs"); if (alive()) recent.replaceChildren(runsTable(jobs.slice(0, 6))); }
  }, 2000, failed);
}
