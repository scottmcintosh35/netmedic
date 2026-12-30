// One device that Cisco Meraki manages: a switch, an access point, a security appliance or something else.
import {h, linkButton, statusIcon, table, when} from "/api.js";
import {icon} from "/icons.js";
import {bar, deviceBox, fact, facts, mark, none, panel, pct, tile} from "/virtparts.js";
import {pairCard} from "/merakihome.js";
import {alertList, curve, direct, eventList, findings, kbit, liveWith, mono, portLink, speedPair, stateMark, TYPES, typeName, watts} from "/merakiparts.js";
import {switchFace} from "/merakiswitch.js";
import {failLink, signals} from "/merakiwifi.js";

export async function devicePage(box, id, query) {
  let face = null, charts = null, asked = null;
  await liveWith(box, "/devices/" + id, (d, reload) => {
    if (d.face && !face) face = switchFace(d, query); else if (face) face.update(d);
    charts ||= curve(d.id, d.metrics, {wireless: "clients", switch: "watts"}[d.type]);
    if (d.type === "wireless") asked ||= signals(d.id);
    const about = panel("Facts", "", facts(fact("Kind", typeName(d.type)), fact("Model", d.model), fact("Serial number", mono(d.serial)), fact("Hardware address", mono(d.mac)), fact("Firmware", d.firmware), fact("Last communication", d.up && when(d.up)), fact("In this state since", d.since && when(d.since)), fact("Last read", d.read && when(d.read)), fact("Street address", d.address), fact("Tags", d.tags.join(", "))),
      d.addresses.length > 0 && table(["Kind of address", "Address", "Details"], d.addresses.map(a => [a.kind, mono(a.ip), [a.about, a.how].filter(Boolean).join(", ") || "–"]), {label: "Addresses"}));
    return [h("div", {class: "row spread start"}, h("div", {class: "pagehead"}, h("h1", null, icon((TYPES[d.type] || ["cube"])[0], 28), " ", d.name), h("div", {class: "row"}, stateMark(d), h("span", {class: "dim"}, [...new Set([d.net, d.org, d.place])].filter(Boolean).join(" · ")))), h("div", {class: "row"}, d.device && linkButton("Trace Connection", "destination", "#/trace/" + d.device), direct(d.id))),
      d.upgrade && h("p", {class: "row nowrap start"}, statusIcon("attention", 20), h("span", null, `An update to ${d.upgrade.to || "another version"} is planned${d.upgrade.time ? " for " + when(d.upgrade.time) : ""}. It interrupts the connection for some minutes.`)),
      d.type === "switch" ? d.findings.length > 0 && panel("Ports that need a look", "", h("ul", {class: "plainlist"}, d.findings.map(f => h("li", {class: "row nowrap start"}, statusIcon(f.severity === "information" ? "untested" : f.severity, 18), h("a", {href: f.link}, f.title), h("span", {class: "badge"}, f.sure_text))))) : findings(d.findings), d.alerts.length > 0 && panel("Alerts of Cisco Meraki", "", alertList(d.alerts)), face && [face.face, face.detail], (KIND[d.type] || (() => []))(d, reload), charts, asked, h("div", {class: "vtwo"}, about, panel("Recent events", "", eventList(d.events, 15))), deviceBox(d, "devices", reload, "meraki")];
  });
}
const KIND = {switch: d => [h("div", {class: "tiles"}, tile("Ports in use", `${d.used} of ${d.ports}`, bar(d.ports ? 100 * d.used / d.ports : 0, "", 101, 101)), tile("Free ports", d.free, ""), tile("Power for devices", watts(d.watts), `${d.powered} ports, on average`), tile("Devices", h("a", {href: "#/meraki/clients?at=" + d.id}, d.online), "connected now"))], wireless: accessPoint, appliance};
function accessPoint(d) {
  const sum = d.tries && Object.entries(d.tries).filter(([k]) => k !== "success").reduce((n, [, v]) => n + v, 0);
  return [h("div", {class: "tiles"}, tile("Clients", h("a", {href: "#/meraki/clients?at=" + d.id}, d.clients ?? d.online), "connected now", d.heavy.includes("clients") ? "attention" : ""), Object.entries(d.bands).map(([b, x]) => tile(`${b} GHz: channel in use`, bar(x.total, "", 60, 80), none(x.wifi) ? "" : `${pct(x.wifi)} by Wi-Fi, ${pct(x.other)} by something else`)), !none(d.failed) && tile("Failed to connect", h("a", {href: failLink({net: d.netref, ap: d.id})}, pct(d.failed)), `${sum} of ${sum + d.tries.success} attempts in the last day`, d.failed >= 10 ? "attention" : ""), !none(d.delay) && tile("Wireless delay", Math.round(d.delay) + " ms", "on average")),
    d.heavy.length > 0 && h("p", {class: "row nowrap start"}, statusIcon("attention", 20), h("span", null, "This access point is probably overloaded. Another one nearby, other channels, or fewer wide channels may help.")), d.worst && h("p", {class: "row nowrap start"}, statusIcon("attention", 20), h("span", null, `Most tries fail ${d.worst}. `, h("a", {href: failLink({net: d.netref, ap: d.id})}, "View affected clients"))),
    h("div", {class: "vtwo"}, panel("Wireless networks", "", d.radio.length ? table(["Network", "Band", {text: "Channel", num: true}, "Width", {text: "Power", num: true}], d.radio.map(r => [r.ssid || "–", `${r.band} GHz`, r.channel ?? "–", r.width ? `${r.width} MHz` : "–", none(r.power) ? "–" : `${r.power} dBm`]), {label: "Wireless networks"}) : h("p", {class: "dim"}, "It does not send now, or this was not read yet.")),
      panel("How it is connected", "", d.uplink ? h("p", null, "With ", portLink(d.uplink.id, d.uplink.port, `${d.uplink.name}, port ${d.uplink.port}`), d.uplink.speed && `, ${d.uplink.speed}`, !none(d.uplink.watts) && `, takes ${watts(d.uplink.watts)}`) : h("p", {class: "dim"}, "Meraki does not say to which switch."), facts(d.cable.map((c, i) => fact(d.cable.length > 1 ? "Cable " + (i + 1) : "Cable", [c.speed && `${c.speed} Mbit/s`, c.duplex && c.duplex + " duplex"].filter(Boolean).join(", "))), fact("Power from", d.feed || d.fed)), d.uplink && d.uplink.sure !== "confirmed" && h("p", {class: "dim small"}, `${d.uplink.sure === "probable" ? "Probably there" : "Possibly there"}: ${d.uplink.reason}`), speedPair(d.speeds)))];
}
function appliance(d, reload) {
  const p = d.pair, v = d.vpn;
  return [p && pairCard(p, reload),
    panel("Internet uplinks", d.verdict.text, d.uplinks.length ? table(["Uplink", "State", "Public address", {text: "Delay", num: true}, {text: "Loss", num: true}, {text: "Received", num: true}, {text: "Sent", num: true}], d.uplinks.map(u => [h("b", null, u.port.toUpperCase()), mark({active: "healthy", ready: "healthy", failed: "problem", connecting: "attention"}[u.status] || "untested", {active: "In use", ready: "Ready", failed: "Failed", connecting: "Connecting", "not connected": "Nothing connected"}[u.status] || u.status), mono(u.public || u.ip), none(u.delay) ? "–" : Math.round(u.delay) + " ms", none(u.loss) ? "–" : pct(u.loss), kbit((d.use[u.port] || [])[0]), kbit((d.use[u.port] || [])[1])]), {label: "Internet uplinks"}) : h("p", {class: "dim"}, "Not known yet.")),
    v && v.peers.length > 0 && panel("VPN connections", v.state + ".", h("ul", {class: "plainlist"}, v.peers.map(x => h("li", {class: "row nowrap start"}, statusIcon(x.state === "unreachable" ? "problem" : x.state === "reachable" ? "healthy" : "untested", 16), h("span", null, x.name, x.third && h("span", {class: "dim"}, " (not Meraki)"))))))];
}
