// Trace Connection: the known way from a device to the internet, with where each piece is known from and how sure it is.
import {ago, api, bits, errorLine, h, linkButton, loading, poll, queryText, redraw, state, statusIcon, when} from "/api.js";
import {titled} from "/frame.js";
import {explain} from "/help.js";
import {icon} from "/icons.js";
import {PICTURE} from "/mapdraw.js";

const SIGN = {verified: "healthy", defined: "pencil", inferred: "help"};
export async function tracePage(main, id, query) {
  const client = id === "client", path = client ? "/api/trace/client" + queryText({net: query.get("net") || "", mac: query.get("mac") || ""}) : "/api/trace/" + encodeURIComponent(id || "").replace("%3A", ":"), error = errorLine(), body = h("div", {class: "stack"}, loading());
  main.append(h("div", {class: "pagehead"}, h("h1", null, "Trace Connection"), h("p", {class: "lead"}, "The known way from this device to the internet. Only what a system has reported or somebody has entered is shown.")), error, body);
  const failed = e => { if (e.status !== 401) { error.textContent = e.message; if (body.querySelector(".loading")) body.replaceChildren(); } };
  const load = async (alive = () => true) => { const d = await api(path); if (!alive()) return; error.textContent = ""; titled("Trace: " + d.hops[0].name); redraw(body, draw(d)); };
  try { await load(); } catch (e) { failed(e); }
  state.leave = poll(load, 30000, failed);
}
function draw(d) {
  const v = d.vlan, last = d.hops[d.hops.length - 1];
  return [d.problem ? h("p", {class: "row nowrap start verdict"}, statusIcon("problem", 26), h("span", null, d.problem.text)) : h("p", {class: "row nowrap start verdict"}, statusIcon(d.complete && !d.past ? "healthy" : "untested", 26), h("span", null, d.past ? "This device is not connected now. This is the way from the place where it was seen last." : d.complete ? "Everything on this way works, as far as it is measured." : d.hops.length > 1 ? `The way is known up to ${last.name}.` : "The way is not known.")),
    h("ol", {class: "tracepath", "aria-label": "The way"}, d.hops.map((n, i) => [hop(n, i === 0), n.link && step(n.link, i === 0 ? v : null, d.now)]), d.gap && h("li", {class: "tracegap"}, icon("help", 22), h("span", null, d.gap))),
    d.incidents.length > 0 && h("section", {class: "panel"}, h("h2", null, "Open incidents on this way"), h("ul", {class: "plainlist"}, d.incidents.map(c => h("li", {class: "row nowrap start"}, statusIcon("problem", 18), h("span", null, h("a", {href: "#/incidents/" + c.id}, c.title), h("span", {class: "dim small"}, h("br"), `Since ${when(c.start)}`, c.suspect && `. Probable cause: ${c.suspect}`)))))),
    h("ul", {class: "legend"}, h("li", null, h("i", {class: "traceline verified"}), "Confirmed: a device or Cisco Meraki has reported it"), h("li", null, h("i", {class: "traceline defined"}), "Written down: entered here or in NetBox"), h("li", null, h("i", {class: "traceline inferred"}), "Probable: it follows from something else and may be wrong")),
    h("div", {class: "row"}, d.map && linkButton("Show on the map", "map", "#/map/" + d.map), d.hops[0].page && linkButton("Back to the device", "back", d.hops[0].page))];
}
const hop = (n, first) => h("li", {class: "tracehop " + n.status}, h("span", {class: "bubble"}, icon(PICTURE[n.kind] || "cube", 24)), h("div", {class: "grow"}, h("b", null, n.page ? h("a", {href: n.page}, n.name) : n.name), h("div", {class: "dim small"}, [first ? "" : n.kind_text, n.address].filter(Boolean).join(" · "))), h("span", {class: "row nowrap start small"}, statusIcon(n.status, 18), h("span", null, n.state)));
function step(e, vlan, now) {
  const about = [["Port", [e.port_a, e.port_b].filter(Boolean).join(" to ")], ["Wireless network", e.ssid], ["Speed", e.speed && bits(e.speed) + (/half/i.test(e.duplex) ? ", half duplex" : "")], ["VLAN", vlan ? `${vlan.voice ? "Voice VLAN " : ""}${vlan.vlan}${vlan.name ? ` (${vlan.name})` : ""}${vlan.sure ? "" : ", as set at the port"}` : e.trunk ? "Several (trunk)" : e.vlan], ["Voice VLAN", !vlan && e.voice], ["Network", vlan && vlan.subnet], ["Power over Ethernet", e.power === null ? null : `${e.power} W`], ["Into the switch", e.recv === null ? null : bits(e.recv)], ["Out of the switch", e.sent === null ? null : bits(e.sent)], ["Load", e.used === null ? null : `${e.used}% in the busier direction`], ["Delay", e.delay === null ? null : Math.round(e.delay) + " ms"], ["Loss", e.loss === null ? null : e.loss + "%"], ["Source", e.source.join(", ")], ["Last checked", e.checked ? ago(e.checked, now) : null]].filter(x => x[1]);
  return h("li", {class: "tracestep " + e.basis}, h("div", {class: "stack tight"}, h("div", {class: "row"}, e.cls && h("b", null, e.cls), h("span", {class: "badge " + (e.basis === "verified" ? "healthy" : "")}, icon(SIGN[e.basis], 15), e.sure), explain("Why " + e.sure.toLowerCase(), e.why.join(" ")), e.status === "problem" || e.status === "attention" ? h("span", {class: "badge " + e.status}, statusIcon(e.status, 15), e.state) : null),
    h("dl", {class: "facts"}, about.map(([k, t]) => h("div", null, h("dt", null, k), h("dd", null, t)))), e.errors.map(t => h("p", {class: "row nowrap start small"}, statusIcon("attention", 16), t)), e.speeds && e.speeds.status === "attention" && h("p", {class: "row nowrap start small"}, statusIcon("attention", 16), h("span", null, e.speeds.text, " ", h("a", {href: "#/meraki/devices/" + e.speeds.ap_id}, "Compare both ends"))), e.clash && h("p", {class: "row nowrap start small"}, statusIcon("attention", 16), e.clash)));
}
