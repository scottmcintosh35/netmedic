// The page of one device: what it is, what can be done with it, and a tab for everything that is known about it. Nothing is asked of the device here.
import {ago, api, button, can, choose, confirmButton, duration, errorLine, h, input, linked, linkButton, loading, marks, plural, poll, queryText, redraw, say, state, statusIcon, table, when} from "/api.js";
import {aboutDevice, testButton} from "/about.js";
import {launch} from "/advanced.js";
import {dropdown} from "/boards.js";
import {timeline} from "/charts.js";
import {addressTab, networkPanel} from "/devicenet.js";
import {badge, form, PIC, place, planText} from "/devices.js";
import {titled} from "/frame.js";
import {icon} from "/icons.js";
import {connectionList} from "/mapside.js";
import {portsPage} from "/ports.js";
import {aboutHere} from "/merakiparts.js";
import {ticketBox, ticketLink, tickets} from "/tickets.js";
import {amount, content, foot} from "/widgets.js";

const TABS = [["", "Overview"], ["performance", "Performance"], ["ports", "Interfaces"], ["connections", "Connections"], ["incidents", "Incidents"], ["diagnostics", "Diagnostics"], ["monitoring", "Monitoring"], ["tickets", "Tickets"], ["inventory", "Inventory"], ["maintenance", "Maintenance"], ["notes", "Notes"], ["history", "History"], ["addresses", "Addresses"]];
const ADDED = {manual: " by hand", csv: " from a CSV file", found: " by a scan", zabbix: " from Zabbix", netbox: " from NetBox", glpi: " from GLPI"};
const outside = (href, text) => h("a", {class: "button", href, target: "_blank", rel: "noopener noreferrer"}, icon("arrow", 18), h("span", null, text));
const panel = (title, ...inside) => h("section", {class: "panel"}, title && h("h2", null, title), ...inside);
const kv = rows => h("dl", {class: "kv"}, rows.filter(r => r[1]).map(([k, v]) => [h("dt", null, k), h("dd", null, v)]));
const own = (x, d) => x === d.may.me || d.may.all;                // may this person delete what x has written?

export async function devicePage(main, id, query, part = "") {
  if (part === "interfaces") part = "ports";
  const here = TABS.some(t => t[0] === part) && (part !== "tickets" || tickets()) ? part : "", error = errorLine(), head = h("div", {class: "stack"}, loading()), editor = h("div"), body = h("div", {class: "stack", id: "device-tab"});
  let d = null, known = "", tab = null, open = true, whole = false;
  const failed = e => { if (e.status !== 401) error.textContent = e.message; };
  main.append(h("nav", {class: "crumbs", "aria-label": "Way back"}, h("a", {href: "#/devices"}, icon("back", 16), "All devices")), head, error, editor, body);

  async function change() {
    const all = await api("/api/devices?brief=1").catch(() => ({locations: [], departments: []}));
    place(editor, form(d.device, d.categories, {locations: all.locations, departments: all.departments}, async b => { await api("/api/devices/" + id, {body: b}); editor.replaceChildren(); await load(); }, () => editor.replaceChildren()));
  }
  function drawHead() {
    const x = d.device, target = x.address || x.ip, more = dropdown("More about " + x.name), item = (pic, text, href, props = {}) => h("a", {href, ...props}, icon(pic, 18), text), going = d.windows.find(w => w.now);
    const live = state.me.settings.terminal && can("solve"), quick = (name, text, pic) => !target ? null : live ? linkButton(text, pic, `#/terminal/${id}?run=${name}`) : can("tools") ? button(text, pic, () => launch(name, {host: target}).catch(failed)) : null;          // with the Live Terminal off, the same tool runs on its own page
    const link = name => d.systems.find(s => s.service === name), away = {target: "_blank", rel: "noopener noreferrer"};
    more.list.append(...[item("map", "Show on the map", "#/map/device:" + id), d.watched && item("pulse", "Time line", "#/monitor?period=7d&target=device:" + id), item("bell", "Notifications", "#/notices" + queryText({device: id})), item("compare", "What was changed", "#/changes/history" + queryText({device: id})), item("link", "Dependencies", "#/dependencies/device:" + id), link("glpi") && item("arrow", "Open in GLPI", link("glpi").link, away), link("desk") && item("arrow", `Open ${link("desk").text || "the ticket"} in Zoho Desk`, link("desk").link, away),
      h("div", {class: "menuline"}, confirmButton("Delete this device", "Delete it with its history?", async () => { try { await api("/api/devices/" + id, {method: "DELETE"}); say("Deleted"); location.hash = "#/devices"; } catch (e) { failed(e); } }))].filter(Boolean));
    const rarer = [linkButton("Add note", "pencil", `#/devices/${id}/notes?write=1`), d.may.maintenance && linkButton("Schedule maintenance", "calendar", `#/devices/${id}/maintenance?plan=1`), linkButton("View history", "history", `#/devices/${id}/history`), d.may.report && linkButton("Generate report", "report", "#/reports/device?device=" + id),
      link("netbox") && outside(link("netbox").link, "Open in NetBox"), link("zabbix") && outside(link("zabbix").link, "Open in Zabbix"), button("Change", "settings", change), more.wrap].filter(Boolean);
    for (const x of rarer) x.classList.add("rarer");
    const all = button("More actions", "plus", () => { whole = true; all.parentNode.classList.add("whole"); rarer[0].focus(); }, {class: "allactions"});          // only on a phone: the page itself comes sooner
    redraw(head, h("div", {class: "row spread start"}, h("div", {class: "iconhead"}, h("span", {class: "bubble"}, icon(PIC[x.category] || "cube", 28)), h("div", null, h("h1", null, x.name), h("p", {class: "dim"}, [d.kind, x.text].filter(Boolean).join(" · ")))),
      h("div", {class: "row"}, badge(x), going && h("span", {class: "badge maintenance"}, statusIcon("maintenance", 16), "Maintenance"), d.counts.incidents ? h("a", {class: "badge problem", href: `#/devices/${id}/incidents`}, statusIcon("problem", 16), plural(d.counts.incidents, "open incident")) : null, x.important && h("span", {class: "badge running"}, "Important"))),
      d.badges.length ? h("div", {id: "about-marks"}, marks(d.badges)) : null,
      h("div", {class: "row quick" + (whole ? " whole" : ""), role: "group", "aria-label": "What you can do"}, live && linkButton("Terminal", "tools", "#/terminal/" + id),
        quick("ping", "Ping", "pulse"), quick("trace", "Traceroute", "map"), x.category === "phone" && can("technical details") && linkButton("Diagnose Phone", "phone", "#/phones?phone=" + id), can("technical details") && linkButton("Trace Connection", "destination", "#/trace/" + id), d.network.url && outside(d.network.url, "Web interface"),
        linkButton("Monitoring", "pulse", "#/devices/" + id + "/performance"),
        link("glpi") && outside(link("glpi").link, "GLPI"),
        target && d.may.test && testButton(target, x.name, failed, "Diagnostics", {class: "primary"}), d.may.ticket && ticketLink("device", id), ...rarer, all),
      h("label", {class: "tabchoice"}, h("span", null, "Show"), h("select", {id: "device-show", onchange: ev => { location.hash = `#/devices/${id}${ev.target.value ? "/" + ev.target.value : ""}`; }}, TABS.filter(t => t[0] !== "tickets" || tickets()).map(([key, text]) => h("option", {value: key, selected: key === here}, text)))),
      h("nav", {class: "tabs devicetabs", "aria-label": x.name}, TABS.filter(t => t[0] === "tickets" ? tickets() : t[0] !== "addresses" || here === "addresses").map(([key, text]) => { const n = {incidents: d.counts.incidents, tickets: d.counts.tickets, notes: d.counts.notes}[key]; return h("a", {href: `#/devices/${id}${key ? "/" + key : ""}`, "aria-current": key === here ? "page" : null}, text, n ? h("span", {class: "count"}, String(n)) : null); })));
  }
  async function load() {
    const x = await api("/api/device/" + id);
    if (!open) return;
    const now = JSON.stringify({...x, now: 0, checked: 0, up: Math.floor((x.up || 0) / 60)}), first = !d;
    d = x; error.textContent = "";
    if (now !== known) { known = now; titled(d.device.name); if (!head.querySelector(".menubox:not([hidden])")) drawHead(); }
    if (first) { tab = SHOW[here]({id, d, query, body, failed, load, change}) || {}; body.append(...(tab.parts || []).filter(Boolean)); }
    if (tab.draw) tab.draw(d);
  }
  const stop = poll(async alive => { if (alive()) await load(); }, 15000, failed);
  state.leave = () => { open = false; stop(); if (tab && tab.stop) tab.stop(); };
}

// --- the tabs: each returns {parts, draw(d) for new values of the head, stop} --------------------------------------------------------------------

function overview({id, failed, load}) {
  const facts = h("div"), now = h("div"), notes = h("div"), net = networkPanel(id, load), [others, stop] = aboutDevice(id, ["ports"]);
  const security = h("div");
  if (linked("wazuh") && can("technical details")) {
    api("/api/wazuh/device/" + id).then(rows => {
      if (rows.length) redraw(security, panel("Possible Wazuh matches", rows.map(r =>
        h("p", null, h("a", {href: "#/wazuh?problem=" + r.id}, "Level " + r.level + " · " + r.title)))));
    }).catch(() => { security.textContent = "Wazuh matches unavailable."; });
  }
  return {parts: [h("div", {class: "widgets"}, h("div", {class: "stack"}, now, security, aboutHere({device: id}), others), h("div", {class: "stack"}, facts, net.box, notes))], stop, draw(d) {
    net.draw(d);
    const target_ = x => x.address || x.ip || x.mac, lookFor = x => button("Look for it now", "search", async ev => { const b = ev.currentTarget; b.disabled = true; try { say((await api(`/api/devices/${id}/look`, {body: {}, patience: 30000})).said || "Done"); await load(); } catch (e) { failed(e); b.disabled = false; } });
    const x = d.device, target = x.address || x.ip, next = d.windows.find(w => !w.now), going = d.windows.find(w => w.now);
    redraw(facts, panel("About this device", h("table", {class: "aboutrows"}, h("thead", {class: "offscreen"}, h("tr", null, ["What", "Value", "Known from"].map(t => h("th", {scope: "col"}, t)))), h("tbody", null, [...d.rows, ...(x.vendor ? [{label: "Maker of the network card", value: x.vendor}] : [])].map(r => h("tr", null, h("th", {scope: "row"}, r.label), h("td", {class: r.mono && r.value ? "mono" : null}, r.value || h("span", {class: "dim"}, "Not known")), h("td", {class: "dim small"}, r.source)))))));
    redraw(now, panel("Now", h("p", {class: "row nowrap start"}, statusIcon(x.status_text === "Did not answer just now" ? "attention" : {online: "healthy", offline: "problem"}[x.status] || "untested", 22), h("span", null, h("b", null, x.status_text))), !x.last && target_(x) ? h("div", {class: "row"}, lookFor(x)) : null,
      kv([["Last successful check", d.checked ? h("span", {title: when(d.checked)}, ago(d.checked, d.now) + (d.checked_by ? `, ${d.checked_by}` : "")) : "Never"], ["Running for", d.up !== null ? h("span", null, duration(d.up), h("span", {class: "dim"}, d.up_from === "Monitoring" ? " (reachable without an interruption)" : " (says the device)")) : h("span", {class: "dim"}, "Not known")], ["Expected to be on", planText(x.schedule)], ["Maintenance", going ? `${going.name}, until ${when(going.end)}` : next ? `${next.name}, ${when(next.start)}` : "None is planned"],
        ["First seen", x.first ? when(x.first) : "Never"], ["Last seen", x.last ? `${when(x.last)} (${ago(x.last, d.now)})` : "Never"], ["Added", when(x.created) + (ADDED[x.source] || "")], ["Messages", x.important ? x.tell ? "Sent when it fails" : "Not sent" : "Only for important devices"]])));
    redraw(notes, x.notes ? panel("Notes", h("p", {class: "pre"}, x.notes)) : null);
  }};
}

function performance({id, failed, change}) {
  let period = "24h", asTables = false, alive = true, d = null;
  const choice = h("div", {class: "segments", role: "group", "aria-label": "Time"}), tables = button("As tables", "table", () => { asTables = !asTables; tables.setAttribute("aria-pressed", asTables); draw(); }, {"aria-pressed": "false"}), top = h("div"), charts = h("div", {class: "perfs"}, loading()), rest = h("div", {class: "stack"});
  const load = async () => { const x = await api(`/api/device/${id}/performance?period=${period}`, {patience: 60000}); if (alive) { d = x; draw(); } };
  function draw() {
    redraw(choice, d.periods.map(([k, t]) => h("button", {type: "button", "aria-pressed": String(k === d.period), onclick: () => { period = k; load().catch(failed); }}, t)));
    if (d.line) {
      const line = h("div", {class: "chart"});
      redraw(top, panel("Availability", content({shape: "figures", figures: d.figures}, d.now), line, h("p", {class: "dim small"}, "Green: working. Red: down. Yellow: slow or losing data. Grey: maintenance. Dotted: nobody watched. Point at the line for the times.")));
      timeline(line, d.line, d.span);
    } else top.replaceChildren();
    redraw(charts, d.charts.map(c => h("section", {class: "panel perf", "data-chart": c.key}, h("div", {class: "row spread"}, h("h2", null, c.title), c.now !== undefined && c.now !== null ? h("b", {class: "num"}, amount(c.now, c.unit) + " now") : null), content(c.data, d.now, asTables), foot(c.data, d.now))));
    redraw(rest, d.power.length ? panel("Power and cooling", h("ul", {class: "plainlist"}, d.power.map(x => h("li", {class: "row nowrap start"}, statusIcon(x.status, 18), h("span", null, x.name, ": ", x.value !== null ? `${x.value} ${x.unit}` : x.text || {healthy: "Works", problem: "Fault", attention: "Warning"}[x.status] || "Not known"))))) : null,
      d.missing.length ? panel("What is not measured", h("ul", {class: "plainlist"}, d.missing.map(m => h("li", null, h("b", null, m.what), h("br"), h("span", {class: "dim"}, m.why), m.link === "change" ? h("div", {class: "row"}, button("Mark it as important", "settings", change)) : m.link === "snmp" ? h("div", {class: "row"}, linkButton("Set up SNMP", "local", `#/devices/${id}/ports`)) : null)))) : null);
  }
  const stop = poll(async ok => { if (ok()) await load(); }, 60000, failed);
  return {parts: [h("div", {class: "row spread"}, choice, tables), top, charts, rest], stop() { alive = false; stop(); }};
}

function connections({id, failed}) {
  const box = h("section", {class: "panel"}, loading()), me = "device:" + id;
  let known = "";
  const stop = poll(async alive => {
    const m = await api("/api/map" + (known ? "?have=" + known : ""));
    if (!alive() || !m.nodes) return;
    known = m.mark;
    const edges = m.edges.filter(e => e.a === me || e.b === me), ids = new Set(edges.flatMap(e => [e.a, e.b]));
    redraw(box, edges.length ? connectionList({...m, edges}, m.nodes.filter(n => ids.has(n.id)), false, key => { location.hash = key !== me && key.startsWith("device:") ? "#/devices/" + key.slice(7) : "#/map/" + key; })
      : [h("h2", null, "No connection is known"), h("p", {class: "dim"}, "NetMedic only shows a connection if a switch that is read with SNMP sees it, if NetBox has the cable, or if somebody has entered it.")], h("div", {class: "row"}, linkButton("Show on the map", "map", "#/map/" + me), m.may && linkButton("Enter a connection", "plus", `#/map/${me}?connect=1`)));
  }, 20000, failed);
  return {parts: [box], stop};
}

/** What happened to the device, the newest first; kind: only this. */
function happened(id, kind, failed, words, choice) {
  const rows = h("div", null, loading()), pages = h("div", {class: "row"}), box = h("div", {class: "stack tight"}, rows, pages);
  let page = 0, only = kind, known = "";
  const line = x => h("li", {class: "row nowrap start", "data-kind": x.kind}, x.status ? statusIcon(x.status, 20) : icon({test: "play", note: "pencil", work: "tools", port: "local", trap: "mail", ticket: "mail", inventory: "file"}[x.kind] || "info", 20), h("span", {class: "grow"}, x.link ? h("a", {href: x.link}, x.title) : h("b", null, x.title), x.text && h("span", {class: "pre"}, h("br"), x.text), h("span", {class: "dim small"}, h("br"), when(x.time), x.open ? ", still going on" : x.end ? `, for ${duration(x.end - x.time)}` : "")));
  async function load() {
    const d = await api(`/api/device/${id}/history` + queryText({kind: only, page})), now = JSON.stringify({...d, now: 0});
    if (now === known) return;
    known = now;
    if (choice) redraw(choice, h("button", {type: "button", "aria-pressed": String(!only), onclick: () => pick("")}, "Everything"), d.kinds.map(([k, t]) => h("button", {type: "button", "aria-pressed": String(k === only), onclick: () => pick(k)}, t)));
    redraw(rows, d.rows.length ? h("ul", {class: "plainlist happened"}, d.rows.map(line)) : h("p", {class: "dim"}, page ? "There is nothing older." : words));
    redraw(pages, d.page ? button("Newer", null, () => { page--; load().catch(failed); }) : null, d.more ? button("Older", null, () => { page++; load().catch(failed); }) : null);
  }
  const pick = k => { only = k; page = 0; load().catch(failed); }, stop = poll(async alive => { if (alive() && !page) await load(); }, 30000, failed);
  return [box, stop];
}
const incidents = ({id, failed}) => { const [box, stop] = happened(id, "incident", failed, "No incident of this device is stored. Only devices that are watched can have incidents."); return {parts: [panel("Incidents", box)], stop}; };
const tests = ({id, d, failed}) => {
  const target = d.device.address || d.device.ip, [box, stop] = happened(id, "test", failed, "This device has not been tested yet."), tool = (name, text, pic, key = "target") => linkButton(text, pic, `#/run/${name}` + queryText({[key]: target}));
  return {parts: [panel("Test it", target ? [h("p", null, `The tests run on the NetMedic server ${state.me.host || ""}. They show how the device can be reached from there, not from the computer of the person who has a problem.`), h("div", {class: "row"}, d.may.test && testButton(target, d.device.name, failed, "Run diagnostics", {class: "primary"}), can("tools") && [tool("ping", "Ping", "gauge", "targets"), tool("trace", "Way to it", "map"), tool("port", "Open ports", "local")])] : h("p", {class: "dim"}, "It has no address, so it cannot be tested. Choose \"Change\" to enter one.")), panel("Tests so far", box)], stop};
};
const history = ({id, failed}) => { const choice = h("div", {class: "segments", role: "group", "aria-label": "What"}), [box, stop] = happened(id, "", failed, "Nothing has happened yet.", choice); return {parts: [choice, panel("History", box), h("div", {class: "row"}, linkButton("Address history", "local", `#/devices/${id}/addresses`))], stop}; };

function monitoring({id, failed, change}) {
  const box = h("div"), [others, stop] = aboutDevice(id, ["monitoring", "traps"]);
  return {parts: [box, others, linked("zabbix") ? null : h("p", {class: "dim"}, "Zabbix is not connected. ", can("connections") ? h("a", {href: "#/settings/connections?show=zabbix"}, "Connect it") : "")], stop, draw(d) {
    const x = d.device;
    redraw(box, panel("Monitoring by NetMedic", x.important ? h("p", {class: "row nowrap start"}, statusIcon(d.watched ? "healthy" : "untested", 20), h("span", null, d.watched ? "It is tested all the time." : "It is marked as important, but the monitoring is turned off or it has no address.")) : h("p", {class: "row nowrap start"}, statusIcon("untested", 20), h("span", null, "It is not tested all the time. NetMedic only looks for it when it looks through the network.")),
      kv([["Expected to be on", planText(x.schedule)], ["Messages", x.important ? x.tell ? "Sent when it fails" : "Not sent" : "Only for important devices"], ["Read with SNMP", d.interfaces ? "Yes" : "No"], ["Last successful check", d.checked ? ago(d.checked, d.now) : "Never"]]),
      h("div", {class: "row"}, d.watched && linkButton("Time line", "pulse", "#/monitor?period=7d&target=device:" + id), linkButton("Notifications", "bell", "#/notices" + queryText({device: id})), linked("logs") && can("technical details") && linkButton("Log messages", "report", "#/logs" + queryText({device: id})), linked("traffic") && can("technical details") && (x.ip || x.address) && linkButton("Traffic", "chart", "#/traffic" + queryText({ip: x.ip || x.address})), !x.important && button("Mark it as important", "settings", () => change().catch(failed)))));
  }};
}
const ticketsTab = ({id}) => ({parts: [ticketBox("device", id)]});
function inventory({id, failed}) {
  const box = h("div"), [others, stopOthers] = aboutDevice(id, ["asset", "inventory"]), [list, stopList] = happened(id, "inventory", failed, "Nothing was changed."), any = linked("netbox") || linked("glpi");
  return {parts: [box, others, any ? null : h("p", {class: "dim"}, "Neither NetBox nor GLPI is connected. ", can("connections") ? h("a", {href: "#/settings/connections"}, "Connect one") : ""), panel("Changes", list)], stop() { stopOthers(); stopList(); }, draw(d) {
    redraw(box, linked("glpi") ? null : panel("What is known", table(["", "Value", "Known from"], d.rows.map(r => [h("b", null, r.label), r.value || h("span", {class: "dim"}, "Not known"), h("span", {class: "dim"}, r.source || (r.value ? "The list of devices" : ""))]), {label: "What is known"})));
  }};
}

function maintenance({id, d: first, query, failed, load}) {
  const plans = h("div"), editor = h("div"), log = h("div"), entry = h("textarea", {id: "l-text", rows: 2, maxLength: 1000}), save = h("button", {class: "primary"}, "Add entry");
  const writer = h("form", {class: "stack tight"}, h("div", {class: "field wide"}, h("label", {htmlFor: "l-text"}, "What was done?"), entry), h("div", {class: "row"}, save));
  writer.addEventListener("submit", async ev => { ev.preventDefault(); save.disabled = true; try { await api(`/api/devices/${id}/log`, {body: {text: entry.value}}); entry.value = ""; say("Added"); await load(); } catch (e) { failed(e); } save.disabled = false; });
  function plan(name) {
    const bad = errorLine(), ok = h("button", {class: "primary"}, "Save"), soon = new Date(Date.now() + 3600000), two = n => String(n).padStart(2, "0"), local = `${soon.getFullYear()}-${two(soon.getMonth() + 1)}-${two(soon.getDate())}T${two(soon.getHours())}:00`;
    const [title, fTitle] = input("w-name", "Name", ("Maintenance: " + name).slice(0, 60), "", {required: true, maxLength: 60}), [begin, fBegin] = choose("w-begin", "Begins", [["now", "Now"], ["later", "At a time that I choose"]], "later"), [date, fDate] = input("w-date", "Date and time", local, `In the time zone of the server${first.zone ? ", " + first.zone : ""}.`, {type: "datetime-local", required: true}), [minutes, fMinutes] = choose("w-minutes", "Lasts", [15, 30, 60, 120, 240, 480, 1440].map(n => [n, n < 60 ? n + " min" : n / 60 + " h"]), 60);
    begin.addEventListener("change", () => { fDate.hidden = begin.value === "now"; });
    const f = h("form", {class: "panel", novalidate: true}, h("h2", null, "Schedule maintenance"), h("p", {class: "dim"}, "During it, NetMedic sends no message about this device, and the time does not count for its availability."), h("div", {class: "fields"}, fTitle, fBegin, fDate, fMinutes), bad, h("div", {class: "row"}, ok, button("Cancel", null, () => editor.replaceChildren())));
    f.addEventListener("submit", async ev => { ev.preventDefault(); ok.disabled = true; bad.textContent = ""; try { await api("/api/alerts/windows", {body: {name: title.value.trim(), minutes: Number(minutes.value), targets: ["device:" + id], ...(begin.value === "now" ? {now: true} : {repeat: "once", start: date.value.slice(0, 16)})}}); editor.replaceChildren(); say("Saved"); await load(); } catch (e) { bad.textContent = e.message; ok.disabled = false; } });
    editor.replaceChildren(f); f.scrollIntoView({block: "nearest"}); title.focus({preventScroll: true});
  }
  if (query.get("plan") && first.may.maintenance) setTimeout(() => plan(first.device.name));
  return {parts: [editor, plans, panel("Maintenance history", log, writer)], draw(d) {
    redraw(plans, panel(null, h("div", {class: "row spread"}, h("h2", null, "Planned maintenance"), d.may.maintenance && button("Schedule maintenance", "plus", () => plan(d.device.name))), d.windows.length ? h("ul", {class: "plainlist"}, d.windows.map(w => h("li", {class: "row spread start"}, h("span", {class: "row nowrap start"}, statusIcon(w.now ? "maintenance" : "waiting", 20), h("span", null, h("b", null, w.name), h("br"), h("span", {class: "dim"}, w.now ? `Going on, until ${when(w.end)}` : `${when(w.start)}, for ${duration(w.end - w.start)}`, w.repeat !== "once" && ", repeated", w.everything && ", for everything"))),
      d.may.maintenance && !w.everything && w.repeat === "once" ? confirmButton(w.now ? "End now" : "Cancel it", "Are you sure?", async () => { try { await api("/api/alerts/windows/" + w.id, {method: "DELETE"}); await load(); } catch (e) { failed(e); } }, {"aria-label": (w.now ? "End " : "Cancel ") + w.name}) : null))) : h("p", {class: "dim"}, "None is planned."), d.may.maintenance ? h("p", {class: "dim small"}, "Repeated ones, and ones for several devices, are made in ", h("a", {href: "#/settings/alerts"}, "Settings, Alerts"), ".") : null));
    redraw(log, d.log.length ? h("ul", {class: "plainlist"}, d.log.map(x => h("li", {class: "row spread start"}, h("span", null, h("span", {class: "dim small"}, `${when(x.time)}, ${x.author}`), h("br"), h("span", {class: "pre"}, x.text)), own(x.author, d) ? confirmButton("Delete", "Delete this entry?", async () => { try { await api(`/api/devices/${id}/log/${x.id}`, {method: "DELETE"}); await load(); } catch (e) { failed(e); } }, {"aria-label": "Delete the entry of " + when(x.time)}) : null))) : h("p", {class: "dim"}, "Nothing has been written down yet."));
  }};
}

function notes({id, query, failed, load, change}) {
  const fixed = h("div"), list = h("div"), entry = h("textarea", {id: "r-text", rows: 3, maxLength: 2000}), save = h("button", {class: "primary"}, "Add note"), writer = h("form", {class: "stack tight"}, h("div", {class: "field wide"}, h("label", {htmlFor: "r-text"}, "New note"), entry, h("small", null, "Everybody who may see the devices can read it. Do not write passwords here.")), h("div", {class: "row"}, save));
  writer.addEventListener("submit", async ev => { ev.preventDefault(); save.disabled = true; try { await api(`/api/device/${id}/notes`, {body: {text: entry.value}}); entry.value = ""; say("Added"); await load(); } catch (e) { failed(e); } save.disabled = false; });
  if (query.get("write")) setTimeout(() => entry.focus());
  return {parts: [panel("Notes", writer, list), fixed], draw(d) {
    redraw(list, d.remarks.length ? h("ul", {class: "plainlist"}, d.remarks.map(x => h("li", {class: "row spread start"}, h("span", null, h("span", {class: "dim small"}, `${when(x.time)}, ${x.who}`), h("br"), h("span", {class: "pre"}, x.text)), own(x.who, d) ? confirmButton("Delete", "Delete this note?", async () => { try { await api(`/api/device/${id}/notes/${x.id}`, {method: "DELETE"}); await load(); } catch (e) { failed(e); } }, {"aria-label": "Delete the note of " + when(x.time)}) : null))) : h("p", {class: "dim"}, "No note yet."));
    redraw(fixed, panel(null, h("div", {class: "row spread"}, h("h2", null, "Always to know"), button("Change", "pencil", () => change().catch(failed))), d.device.notes ? h("p", {class: "pre"}, d.device.notes) : h("p", {class: "dim"}, "For example the contract, or where the key is. It is shown on the overview.")));
  }};
}

/** The ports have a page of their own that fills this tab. */
function ports({id, query, body}) {
  const leave = state.leave;
  portsPage(body, id, query);
  const stop = state.leave;
  state.leave = leave;
  return {stop};
}
const SHOW = {"": overview, performance, ports, connections, incidents, diagnostics: tests, monitoring, tickets: ticketsTab, inventory, maintenance, notes, history, addresses: addressTab};
