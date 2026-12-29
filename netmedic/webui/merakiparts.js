// What the pages about Cisco Meraki have in common.
import {api, bits, empty, errorLine, h, linkButton, statusIcon, when} from "/api.js";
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
export function onDemand(title, text, path, make, label = "Ask now") {
  const box = h("div", {class: "stack"}), error = errorLine(), b = h("button", {type: "button", onclick: async () => {
    b.disabled = true; error.textContent = ""; b.textContent = "Asking…";
    try { box.replaceChildren(...[make(await api(path))].flat(3).filter(Boolean)); } catch (e) { error.textContent = e.message; }
    b.disabled = false; b.textContent = box.childNodes.length ? "Ask again" : label;
  }}, label);
  return panel(title, text, h("div", {class: "row"}, b), error, box);
}
export const eventList = (events, most = 10) => events.length ? h("ul", {class: "plainlist"}, events.slice(0, most).map(e => h("li", {class: "row nowrap start"}, statusIcon(e.severity === "information" ? "healthy" : e.severity, 18), h("span", null, h("b", null, e.what + ": "), e.link ? h("a", {href: e.link}, e.name) : e.name, ". ", e.text, h("span", {class: "dim small"}, h("br"), when(e.time)))))) : h("p", {class: "dim"}, "Nothing has happened since NetMedic began to watch.");
export const alertList = alerts => alerts.length ? h("ul", {class: "plainlist"}, alerts.map(a => h("li", {class: "row nowrap start"}, statusIcon(a.severity === "information" ? "untested" : a.severity, 18), h("span", null, h("b", null, a.name), a.text && a.text !== a.name ? ". " + a.text : "", h("span", {class: "dim small"}, h("br"), a.start ? "Since " + when(a.start) + " · " : "", a.net, a.devices.map(d => [" · ", h("a", {href: "#/meraki/devices/" + d.id + (d.port ? "?port=" + encodeURIComponent(d.port) : "")}, d.name + (d.port ? ", port " + d.port : ""))])))))) : h("p", {class: "dim"}, "Cisco Meraki reports no problem.");
export const usage = r => none(r.usage) ? "–" : h("span", {title: `Received ${bytes((r.recv || 0) * 1000)}, sent ${bytes((r.sent || 0) * 1000)}`}, bytes(r.usage * 1000));
export const missing = () => empty("search", "This page does not exist", "", linkButton("To the overview", null, "#/meraki"));
