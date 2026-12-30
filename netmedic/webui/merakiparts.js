// What the pages about Cisco Meraki have in common.
import {api, bits, can, empty, errorLine, h, linkButton, linked, queryText, redraw, statusIcon, table, when} from "/api.js";
import {bytes, curves, listPage, livePage, mark, none, nothingYet, panel} from "/virtparts.js";

export const AREA = "meraki";
export const TYPES = {appliance: ["firewall", "Security appliance", "Security appliances"], switch: ["switch", "Switch", "Switches"], wireless: ["wifi", "Access point", "Access points"], camera: ["camera", "Camera", "Cameras"], cellularGateway: ["phone", "Cellular gateway", "Cellular gateways"], sensor: ["thermometer", "Sensor", "Sensors"], systemsManager: ["laptop", "Device management", "Device management"]};
export const typeName = t => (TYPES[t] || ["cube", t])[1];
export const devLink = r => h("a", {href: "#/meraki/devices/" + r.id}, r.name);
export const portLink = (id, port, text) => h("a", {href: `#/meraki/devices/${id}?port=${encodeURIComponent(port)}`}, text || "Port " + port);
export const clientLink = c => h("a", {href: `#/meraki/clients?net=${encodeURIComponent(c.netref || c.net)}&mac=${encodeURIComponent(c.mac)}`}, c.name);
export const kbit = v => none(v) ? "–" : bits(v * 1000);
export const watts = v => none(v) ? "–" : (v < 10 ? v.toFixed(1) : Math.round(v)) + " W";
export const mono = t => t ? h("span", {class: "mono"}, t) : "–";
export const stateMark = r => h("span", null, mark(r.status, r.state), r.stale && h("span", {class: "dim small"}, h("br"), "Old values"));
export const list = (box, query, o) => listPage(box, query, {area: AREA, icon: "wifi", emptyText: "As soon as Cisco Meraki reports something, it appears here.", ...o});
export const live = (box, path, make, ms, query) => livePage(box, path, d => d.ready ? make(d) : nothingYet(d, "meraki"), ms, query, AREA);
/** The same with a way to load it again after a change. */
export const liveWith = (box, path, make, query) => livePage(box, path, (d, reload) => d.ready ? make(d, reload) : nothingYet(d, "meraki"), 30000, query, AREA);
export const curve = (id, metrics, first) => metrics.length ? curves(id, metrics, first, AREA) : null;
export const outside = (url, text = "Open in Cisco Meraki") => url ? h("a", {class: "button", href: url, target: "_blank", rel: "noopener noreferrer"}, text) : null;
/** The page of a device in the dashboard. Its address is asked for only now, because Meraki makes it. */
export function direct(id) {
  const place = h("span", {class: "row"}), b = h("button", {type: "button", onclick: async () => {
    b.disabled = true;
    try { const d = await api(`/api/meraki/devices/${id}/direct`); if (d.url) { const a = outside(d.url, d.exact ? "Open in Cisco Meraki" : "Open the network in Cisco Meraki"); place.replaceChildren(a); a.title = "Choose it if no new tab has opened"; a.focus(); window.open(d.url, "_blank", "noopener,noreferrer"); } else place.replaceChildren(h("span", {class: "dim"}, "Meraki has not named a page")); } catch (e) { place.replaceChildren(h("span", {class: "error"}, e.message)); }
  }}, "Open in Cisco Meraki");
  place.append(b); return place;
}
/** Asks Meraki for something when somebody wants to see it. make(d) gives the elements. */
export function onDemand(title, text, path, make, label = "Retrieve statistics") {
  const box = h("div", {class: "stack"}), error = errorLine(), b = h("button", {type: "button", onclick: async () => {
    b.disabled = true; error.textContent = ""; b.textContent = "Asking…";
    try { box.replaceChildren(...[make(await api(path))].flat(3).filter(Boolean)); } catch (e) { error.textContent = e.message; }
    b.disabled = false; b.textContent = box.childNodes.length ? "Ask again" : label;
  }}, label);
  return panel(title, text, h("div", {class: "row"}, b), error, box);
}
export const eventList = (events, most = 10) => events.length ? h("ul", {class: "plainlist"}, events.slice(0, most).map(e => h("li", {class: "row nowrap start"}, statusIcon(e.severity === "information" ? "healthy" : e.severity, 18), h("span", null, h("b", null, e.what + ": "), e.link ? h("a", {href: e.link}, e.name) : e.name, ". ", e.text, h("span", {class: "dim small"}, h("br"), when(e.time)))))) : h("p", {class: "dim"}, "Nothing has happened since NetMedic began to watch.");
/** Ways to the documentation of Cisco. The server lets only its own addresses through. */
export const docs = links => (links || []).map(k => h("a", {class: "small", href: k.url, target: "_blank", rel: "noopener noreferrer", title: k.text || null}, "View Meraki documentation"));
export const alertList = alerts => alerts.length ? h("ul", {class: "plainlist"}, alerts.map(a => h("li", {class: "row nowrap start"}, statusIcon(a.severity === "information" ? "untested" : a.severity, 18), h("span", null, h("b", null, a.source ? h("a", {href: "#/meraki/alerts/" + a.id}, a.name) : a.name), a.text && ". " + a.text, " ", docs(a.links), h("span", {class: "dim small"}, h("br"), a.start ? "Since " + when(a.start) + " · " : "", a.net, a.devices.map(d => [" · ", h("a", {href: "#/meraki/devices/" + d.id + (d.port ? "?port=" + encodeURIComponent(d.port) : "")}, d.name + (d.port ? ", port " + d.port : ""))])))))) : h("p", {class: "dim"}, "Cisco Meraki reports no problem.");
const SURE = {confirmed: "healthy", probable: "", possible: ""};
/** What NetMedic has recognized: what it is, why it matters, what it rests on, and what to check. */
export const findings = (rows, title = "What NetMedic found") => rows.length ? panel(title, "", h("div", {class: "stack"}, rows.map(f => h("article", {class: "finding " + f.severity},
  h("div", {class: "row spread start"}, h("h3", {class: "row nowrap start"}, statusIcon(f.severity === "information" ? "untested" : f.severity, 20), h("span", null, f.title)), h("span", {class: "row"}, h("span", {class: "badge " + SURE[f.sure], title: "How certain it is"}, f.sure_text), f.trend && h("span", {class: "badge" + (f.trend === "Getting worse" ? " attention" : "")}, f.trend))),
  h("p", null, f.text), f.why && h("p", {class: "dim"}, f.why),
  f.checks.length > 0 && [h("h4", null, "What to check"), h("ol", {class: "plainsteps"}, f.checks.map(t => h("li", null, t)))],
  h("details", null, h("summary", null, "Measurements and possible causes"), f.measured.length > 0 && h("dl", {class: "facts"}, f.measured.map(([k, v]) => h("div", null, h("dt", null, k), h("dd", null, String(v))))), f.causes.length > 0 && [h("h4", null, "Possible causes"), h("ul", null, f.causes.map(t => h("li", null, t)))], f.affected.length > 0 && h("p", null, h("b", null, "Affected: "), f.affected.join(", ")), h("p", {class: "dim small"}, "NetMedic only reads. It never changes anything in Cisco Meraki.")),
  h("p", {class: "dim small"}, `First detected ${when(f.begun)}, last detected ${when(f.last)}`))))) : null;
/** Both ends of the cable of an access point, side by side. */
export function speedPair(d) {
  if (!d) return null;
  const bad = d.status === "attention", sure = {confirmed: "Confirmed", probable: "Probable", possible: "Possible"}[d.sure];
  return h("div", {class: "stack tight"}, h("h3", null, "Speed at both ends"), h("p", {class: "row nowrap start"}, statusIcon(d.status, 20), h("span", null, d.text)),
    table(["Reported by", "Speed", "Duplex", "Read", "Source"], [[h("span", null, "Switch: ", portLink(d.switch.id, d.switch.port, `${d.switch.name}, port ${d.switch.port}`)), d.switch.text, d.switch.duplex || "–", d.switch.time ? when(d.switch.time) : "–", d.switch.source], ...d.ap.map(a => [h("span", null, "Access point: ", h("a", {href: "#/meraki/devices/" + d.ap_id}, d.ap_name), `, ${a.name}`), a.text, a.duplex || "–", a.time ? when(a.time) : "–", a.source])], {label: "Speed at both ends"}),
    h("p", {class: "dim small"}, `That they are connected: ${sure ? sure.toLowerCase() : "not known"}. ${d.reason}`), bad && d.notes.map(t => h("p", {class: "dim small"}, t)));
}
export const usage = r => none(r.usage) ? "–" : h("span", {title: `Received ${bytes((r.recv || 0) * 1000)}, sent ${bytes((r.sent || 0) * 1000)}`}, bytes(r.usage * 1000));
export const missing = () => empty("search", "This page does not exist", "", linkButton("To the overview", null, "#/meraki"));
/** What NetMedic has recognized about a device or address, for pages outside of this area: a section that fills itself, or null. q: {device} or {address} */
export function aboutHere(q) {
  if (!linked("meraki") || !can("technical details") || !can("devices")) return null;
  const box = h("div", {hidden: true});
  api("/api/meraki/about" + queryText(q)).then(d => { if (d.rows && d.rows.length) { box.hidden = false; redraw(box, findings(d.rows, "What Cisco Meraki shows")); } }).catch(() => {});          // the page is complete without it
  return box;
}
