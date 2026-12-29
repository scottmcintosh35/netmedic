// The ports of a Meraki switch as a picture, everything about one port, and the list of all ports.
import {$, api, h, plural, queryText, redraw, statusIcon, table, when} from "/api.js";
import {portCharts} from "/charts.js";
import {icon} from "/icons.js";
import {store, stored} from "/frame.js";
import {detailed, fact, facts, none, panel, seen} from "/virtparts.js";
import {clientLink, kbit, list, mono, onDemand, outside, portLink, watts} from "/merakiparts.js";

const LOOK = {connected: ["healthy", "Connected"], warning: ["attention", "Connected, with a warning"], fault: ["problem", "Error"], empty: ["untested", "Disconnected"], off: ["stopped", "Turned off"], unknown: ["waiting", "Not known"]};
const badge = {connected: "healthy", warning: "attention", fault: "problem"};
export const portState = p => h("span", {class: "badge " + (badge[p.look] || "")}, statusIcon(LOOK[p.look][0], 16), p.state);
const vlanText = p => p.trunk ? [p.vlan ? `Native ${p.vlan}` : "No native VLAN", p.allowed && `allowed: ${p.allowed}`].filter(Boolean).join(", ") : [p.vlan && String(p.vlan), p.voice && `voice ${p.voice}`].filter(Boolean).join(", ") || "–";
const describe = p => [`Port ${p.port}`, p.name, p.state, p.uplink && "uplink", p.trunk && "trunk", p.power && "gives power" + (none(p.watts) ? "" : ", " + watts(p.watts)), p.speed, p.clients.length ? p.clients.map(c => c.name).slice(0, 3).join(" and ") : p.near && p.near.name, ...p.errors, ...p.warnings].filter(Boolean).join(", ");
const short = p => { const m = /(\d+)\D*$/.exec(p.port); return m ? m[1] : p.port.slice(-4); };
const marks = () => [["uplink", "Uplink", h("span", {class: "uplinkmark"})], ["trunk", "Trunk", h("span", {class: "trunkmark"}, "T")], ["power", "Gives power (PoE)", icon("bolt", 14)]];

/** The picture and the panel below it. d: the page of the device. Returns {face, detail, update(d)}. */
export function switchFace(d, query) {
  const face = h("section", {class: "panel"}), detail = h("section", {class: "panel", id: "port", tabIndex: -1, hidden: true}); let chosen = query.get("port") || null, shown = null;
  const small = p => h("button", {type: "button", class: "port " + p.look + (p.uplink ? " uplink" : ""), "data-port": p.port, title: describe(p), "aria-label": describe(p), "aria-pressed": String(p.port === chosen), onclick: () => { chosen = p.port === chosen ? null : p.port; shown = null; history.replaceState(null, "", `#/meraki/devices/${d.id}` + queryText({port: chosen || ""})); draw(); if (chosen) { detail.focus({preventScroll: true}); detail.scrollIntoView({block: "nearest", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth"}); } }},
    h("span", {class: "portnumber"}, short(p)), p.look === "empty" ? h("span", {class: "portempty"}) : statusIcon(LOOK[p.look][0], 15), p.uplink && h("span", {class: "uplinkmark", "aria-hidden": "true"}), p.power && h("span", {class: "powermark", "aria-hidden": "true"}, icon("bolt", 12)), p.trunk && h("span", {class: "trunkmark", "aria-hidden": "true"}, "T"));
  function draw() {
    const by = Object.fromEntries(d.rows.map(p => [p.id, p])), count = k => d.rows.filter(p => p.look === k).length, item = (k, text) => h("li", null, h("span", {class: "portkey " + k}, k === "empty" ? null : statusIcon(LOOK[k][0], 13)), text);
    const members = d.stacked && h("nav", {class: "row", "aria-label": "Stack"}, h("b", null, `Stack ${d.stacked.name}:`), d.stacked.members.map(m => h("a", {class: "button small", href: "#/meraki/devices/" + m.id, "aria-current": m.id === d.id ? "page" : null}, statusIcon(m.status, 16), m.name, m.role && h("span", {class: "dim"}, ` (${m.role})`))));
    redraw(face, h("div", {class: "row spread"}, h("h2", null, plural(d.rows.length, "port")), h("p", {class: "dim"}, [`${d.used} connected`, count("fault") && plural(count("fault"), "error"), count("warning") && plural(count("warning"), "warning"), d.powered && `${d.powered} give power`].filter(Boolean).join(", "))), members, d.read_ports[1] && h("p", {class: "row nowrap start"}, statusIcon("attention", 18), h("span", null, d.read_ports[0] ? `The state of the ports is from ${when(d.read_ports[0])}.` : "The state of the ports was not read yet.")),
      h("div", {class: "faceplate"}, d.face.map(b => h("div", {class: "portblock"}, h("h3", null, b.name), h("div", {class: "portrow", role: "group", "aria-label": b.name}, b.rows[0].map((_, i) => h("div", {class: "portcolumn"}, b.rows.map(r => r[i]).filter(x => x !== undefined).map(x => small(by[x])))))))),
      h("ul", {class: "legend"}, item("connected", "Connected"), item("empty", "Disconnected"), item("off", "Turned off"), item("warning", "Warning"), item("fault", "Error"), item("unknown", "Not known"), marks().map(([, text, e]) => h("li", null, h("span", {class: "portkey plain"}, e), text))), chosen ? null : h("p", {class: "dim"}, "Choose a port to see what is connected to it."),
      h("details", {id: "port-table", open: !!($("port-table") || {}).open}, h("summary", null, "Show all ports as a table"), table(["Port", "State", "Speed", "VLAN", {text: "Power", num: true}, "Connected"], d.rows.map(p => [h("span", null, h("a", {href: `#/meraki/devices/${d.id}?port=${encodeURIComponent(p.port)}`, onclick: ev => { ev.preventDefault(); chosen = p.port; shown = null; draw(); detail.scrollIntoView({block: "nearest"}); }}, p.port), p.name && h("span", {class: "dim small"}, h("br"), p.name)), portState(p), p.speed || "–", vlanText(p), watts(p.watts), there(p)]), {label: "Ports"})));
    if (chosen) open().catch(e => { if (e.status !== 401) { detail.hidden = false; detail.replaceChildren(h("p", {class: "error"}, e.message)); } }); else { detail.hidden = true; detail.replaceChildren(); shown = null; }
  }
  async function open() {
    const port = chosen, p = await api(`/api/meraki/devices/${d.id}/port` + queryText({port})); if (port !== chosen) return;
    detail.hidden = false;
    if (shown !== port) { shown = port; const top = h("div", {class: "stack"}); detail.top = top; detail.replaceChildren(top, traffic(d.id, p), packets(d.id, port), past(p)); }
    redraw(detail.top, about(p));
  }
  draw();
  return {face, detail, update: x => { d = x; draw(); }};
}
const there = p => p.clients.length ? h("span", null, p.clients.slice(0, 3).map((c, i) => [i ? ", " : "", clientLink(c)]), p.count > 3 && ` and ${p.count - 3} more`) : p.near && p.near.name ? p.near.name : "–";

const BASIS = {verified: ["healthy", "Confirmed"], inferred: ["untested", "Probable"]};
/** The panel about one port. */
function about(p) {
  const direct_ = p.clients.filter(c => c.basis === "verified"), poe = p.poe === false ? "Turned off" : p.power ? "Gives power" + (none(p.watts) ? "" : `, ${watts(p.watts)} on average`) : p.poe ? "Ready, nothing takes power" : "Not known";
  return [h("div", {class: "row spread start"}, h("div", null, h("h2", {class: "big"}, `Port ${p.port}${p.name ? ": " + p.name : ""}`), h("div", {class: "row"}, portState(p), p.uplink && h("span", {class: "badge running"}, "Uplink"), p.trunk && h("span", {class: "badge"}, "Trunk"), p.power && h("span", {class: "badge"}, icon("bolt", 14), "Gives power"))), outside(p.switchurl)),
    p.errors.length + p.warnings.length > 0 && h("ul", {class: "plainlist"}, p.errors.map(t => h("li", {class: "row nowrap start"}, statusIcon("problem", 20), t)), p.warnings.map(t => h("li", {class: "row nowrap start"}, statusIcon("attention", 20), t))),
    h("h3", null, "What is connected"), p.leads && h("p", null, "This cable leads to ", h("a", {href: "#/meraki/devices/" + p.leads.id}, p.leads.name), p.leads.port && `, port ${p.leads.port}`, h("span", {class: "dim"}, `. Both devices say so (${p.leads.how || "LLDP"}).`)),
    p.clients.length ? h("ul", {class: "plainlist portclients"}, p.clients.map(c => h("li", {class: "inset"}, h("div", {class: "row spread"}, h("b", null, clientLink(c)), h("span", {class: "badge " + (c.basis === "verified" ? "healthy" : ""), title: c.why}, statusIcon(BASIS[c.basis][0], 15), c.basis === "verified" ? "Directly here" : c.behind ? `Probably behind ${c.behind}` : "Seen here")), c.basis !== "verified" && h("p", {class: "dim small"}, c.why),
      facts(fact("Address", c.ip && mono(c.ip)), fact("Hardware address", mono(c.mac)), fact("VLAN", c.vlan), fact("Used by", c.user), fact("Manufacturer", c.maker), fact("Last seen", c.last && seen(c.last, Date.now() / 1000)), c.device && fact("In the list of devices", h("a", {href: "#/devices/" + c.device}, c.device_name))))), p.clients.length > 1 && !direct_.length && h("li", {class: "dim small"}, "Several devices use this port. Meraki does not say which one is plugged in.")) : !p.leads && h("p", {class: "dim"}, p.status === "connected" ? "Something is plugged in, but it has not sent anything that names it." : "Nothing."),
    p.count > p.clients.length && h("a", {href: `#/meraki/clients?at=${p.switchid}`}, `All ${p.count}`),
    h("h3", null, "The port"), facts(fact("Setting", p.on === false ? "Turned off in Meraki" : "Turned on"), fact("State", p.state), fact("Speed", p.speed || (p.status === "connected" ? "Not reported" : null)), fact("Duplex", p.duplex && (/half/i.test(p.duplex) ? "Half: only one direction at a time" : p.duplex[0].toUpperCase() + p.duplex.slice(1))), fact("Set speed", p.negotiation), fact("Kind", p.trunk ? "Trunk: carries several VLANs" : p.type === "access" ? "Access: one VLAN for one device" : p.type), fact(p.trunk ? "Native VLAN" : "VLAN", p.vlan), fact("Voice VLAN", p.voice || (p.trunk ? null : "None")), fact("Allowed VLANs", p.trunk ? p.allowed : null), fact("Power over Ethernet", poe),
      fact("Traffic", p.kbps && `${kbit(p.kbps[0])} (sent ${kbit(p.kbps[1])}, received ${kbit(p.kbps[2])})`), fact("Tags", p.tags.join(", ")), fact("Spanning Tree", p.stp.join(", ")), fact("Access rule", detailed() && p.policy), fact("Seen in this state since", p.since && when(p.since))),
    p.near && [h("h3", null, "What the other side says about itself"), facts(fact("By", p.near.how), fact("Name", p.near.name), fact("Its port", p.near.port), fact("Address", p.near.ip && mono(p.near.ip)), fact("Hardware address", p.near.chassis && mono(p.near.chassis)), fact("Kind", p.near.able), fact("Description", p.near.about), fact("Its VLAN", p.near.vlan))]].flat(3).filter(Boolean);
}
/** Traffic over time. Meraki keeps it, so it is asked for when somebody opens this. */
function traffic(id, p) {
  const plot = h("div", {class: "stack tight"}), values = h("div"), box = h("div", {class: "stack"}), error = h("p", {class: "error"}); let range = stored("meraki-port-range") || "24h";
  const spans = h("span", {class: "segments", role: "group", "aria-label": "Time"}, [["24h", "24 hours"], ["7d", "7 days"], ["30d", "30 days"]].map(([k, t]) => h("button", {type: "button", "aria-pressed": k === range, onclick: ev => { range = k; store("meraki-port-range", k); for (const b of spans.children) b.setAttribute("aria-pressed", b === ev.currentTarget); load(); }}, t)));
  async function load() {
    error.textContent = "";
    try {
      const d = await api(`/api/meraki/devices/${id}/use` + queryText({port: p.port, range})), points = d.points.map(x => ({t: x.t, input: none(x.down) ? null : x.down * 1000, output: none(x.up) ? null : x.up * 1000, used: p.mbit && !none(x.total) ? Math.min(100, x.total / p.mbit / 10) : null, errors: null, discards: null}));
      if (points.length < 2) { plot.replaceChildren(h("p", {class: "dim"}, "Meraki has no values for this port yet.")); return; }
      portCharts(plot, values, {points, start: points[0].t, end: points[points.length - 1].t + d.step, step: d.step, gap: 2.5 * d.step, name: "Port " + p.port, limit: 80});
      const most = Math.max(...d.points.map(x => x.watts || 0)); if (most > 0) plot.append(h("p", {class: "dim"}, `Power in this time: at most ${watts(most)} on average over ${d.step < 3600 ? Math.round(d.step / 60) + " minutes" : Math.round(d.step / 3600) + " hours"}.`));
    } catch (e) { if (e.status !== 401) error.textContent = e.message; }
  }
  const e = h("details", {ontoggle: () => { if (e.open && !plot.childNodes.length) load(); }}, h("summary", null, "Traffic and power over time"), h("div", {class: "row"}, spans), error, plot, h("details", {ontoggle: load}, h("summary", null, "Show as a table"), values)); box.append(e); return box;
}
const packets = (id, port) => onDemand("Packet errors", "Counted by the switch in the last day. Meraki does not send this with the rest, so it is asked for now.", `/api/meraki/devices/${id}/packets` + queryText({port}), d => {
  const bad = d.rows.filter(r => r.bad); if (!d.rows.length) return h("p", {class: "dim"}, "The switch has counted nothing.");
  return [h("p", {class: "row nowrap start"}, statusIcon(bad.length ? "attention" : "healthy", 20), h("span", null, bad.length ? `${bad.map(r => `${r.name}: ${r.total}`).join(", ")}. Often a bad cable, a bad plug, or a different duplex setting at both ends.` : "No errors, no CRC errors and no collisions.")), table(["What", {text: "Total", num: true}, {text: "Sent", num: true}, {text: "Received", num: true}], d.rows.map(r => [r.bad ? h("b", null, r.name) : r.name, r.total ?? "–", r.sent ?? "–", r.recv ?? "–"]), {label: "Packets"})];
});
const sign = {connected: "healthy", disconnected: "untested", moved: "attention"};
export const portEvents = (events, where) => h("ul", {class: "plainlist"}, events.map(e => h("li", {class: "row nowrap start"}, statusIcon(sign[e.kind] || "untested", 16), h("span", null, h("b", null, e.what), where && e.switchid ? [" at ", portLink(e.switchid, e.port, `${e.switch}, port ${e.port}`)] : "", e.name || e.mac ? [": ", e.device ? h("a", {href: "#/devices/" + e.device}, e.name) : e.name || e.mac] : "", e.before || e.after ? h("span", null, " ", e.before && ["from ", h("span", {class: "mono"}, e.before), " "], e.after && ["to ", h("span", {class: "mono"}, e.after)]) : "", h("span", {class: "dim small"}, h("br"), when(e.time), e.mac && e.name && e.name !== e.mac ? " · " + e.mac : "")))));
export const seatTable = (seats, now) => table(["Device", "Address", "From", "Until"], seats.map(s => [h("span", null, s.device ? h("a", {href: "#/devices/" + s.device}, s.name) : s.name, h("span", {class: "dim small"}, h("br"), s.mac)), mono(s.ip), when(s.start), s.now ? h("b", null, "Now") : seen(s.end || s.last, now)]), {label: "Who was connected"});
const past = p => panel("History of this port", "", p.seats.length ? [h("h3", null, "Who was connected"), seatTable(p.seats.slice(0, 30), Date.now() / 1000)] : h("p", {class: "dim"}, "Nobody yet, since NetMedic began to write it down."), p.history.length > 0 && [h("h3", null, "What changed"), portEvents(p.history.slice(0, 40))]);

// --- all ports --------------------------------------------------------------------------------------------------------
const LOOKS = [["connected", "Connected"], ["empty", "Disconnected"], ["off", "Turned off"], ["errors", "With a problem"], ["poe", "Giving power"], ["uplink", "Uplinks"], ["trunk", "Trunks"], ["unknown", "Not known"]];
export const portsPage = (box, query) => list(box, query, {name: "meraki-ports", path: "ports", label: "Switch ports", word: "port", hint: "Switch, name, device or address", file: true, health: false, filters: [["look", "State", () => LOOKS], ["vlan", "VLAN", d => [...new Set(d.rows.flatMap(r => [r.vlan, r.voice]).filter(Boolean))].sort((a, b) => a - b).map(v => [String(v), String(v)])]], columns: [
  ["name", "Port", r => h("span", null, portLink(r.switchid, r.port, `${r.switch}, port ${r.port}`), r.name && h("span", {class: "dim small"}, h("br"), r.name)), {sort: "name"}], ["status", "State", r => h("span", null, portState(r), r.errors.concat(r.warnings).slice(0, 2).map(t => h("span", {class: "small"}, h("br"), t))), {sort: "status"}], ["clients", "Connected", there], ["speed", "Speed", r => h("span", null, r.speed || "–", /half/i.test(r.duplex) && h("span", {class: "small"}, h("br"), "Half duplex")), {sort: "speed", num: true}],
  ["vlan", "VLAN", vlanText], ["traffic", "Traffic", r => kbit(r.traffic), {sort: "traffic", num: true}], ["watts", "Power", r => watts(r.watts), {sort: "watts", num: true}], ["type", "Kind", r => r.uplink ? "Uplink" : r.trunk ? "Trunk" : r.type || "–", {off: !detailed()}], ["since", "In this state since", r => r.since ? when(r.since) : "–", {sort: "since", off: true}], ["net", "Network", r => r.net, {off: true}]]});
