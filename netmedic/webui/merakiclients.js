// What is connected with Cisco Meraki: the clients, where each of them was before, failed connections and the event log.
import {api, errorLine, h, input, linkButton, loading, pager, plural, queryText, redraw, state, statusIcon, table, when} from "/api.js";
import {trend} from "/charts.js";
import {bytes, fact, facts, mark, none, nothingYet, panel, seen, staleNote} from "/virtparts.js";
import {clientLink, eventList, list, mono, onDemand, portLink, usage} from "/merakiparts.js";
import {portEvents} from "/merakiswitch.js";

const where = r => r.atid ? r.wired && r.port ? portLink(r.atid, r.port, `${r.at}, port ${r.port}`) : h("a", {href: "#/meraki/devices/" + r.atid}, r.at) : "–";
export function clientsPage(box, query) {
  if (query.get("mac")) return clientPage(box, query.get("net") || "", query.get("mac"));
  const at = query.get("at");
  return list(box, query, {name: "meraki-clients", path: "clients", label: "Clients", word: "client", hint: "Name, address, hardware address or manufacturer", file: true, sort: "name", health: [["healthy", "Connected now"], ["untested", "Not connected now"]], fixed: at ? {at} : {}, above: () => at && h("p", null, "Only what is connected to one device. ", h("a", {href: "#/meraki/clients"}, "Show all")),
    filters: [["way", "How", () => [["wired", "By cable"], ["wireless", "Wireless"]]], ["vlan", "VLAN", d => [...new Set(d.rows.map(r => r.vlan).filter(Boolean))].sort((a, b) => a - b).map(v => [String(v), String(v)])]], columns: [["name", "Client", r => h("span", null, clientLink(r), h("span", {class: "dim small"}, h("br"), r.mac)), {sort: "name"}], ["status", "State", r => mark(r.status, r.state), {sort: "status"}], ["ip", "Address", r => mono(r.ip), {sort: "ip"}], ["at", "Connected to", r => h("span", null, where(r), r.ssid && h("span", {class: "dim small"}, h("br"), r.ssid)), {sort: "at"}], ["vlan", "VLAN", r => r.vlan || "–", {sort: "vlan", num: true}],
      ["usage", "Used in the last day", usage, {sort: "usage", num: true}], ["maker", "Manufacturer", r => r.maker || "–", {sort: "maker"}], ["last", "Last seen", r => r.last ? when(r.last) : "–", {sort: "last"}], ["user", "Used by", r => r.user || "–", {off: true}], ["os", "System", r => r.os || "–", {off: true}], ["known", "In the list of devices", r => r.device ? h("a", {href: "#/devices/" + r.device}, r.device_name) : "–", {off: true}], ["net", "Network", r => r.net, {off: true}]]});
}
async function clientPage(box, net, mac) {
  const error = errorLine(), body = h("div", {class: "stack"}, loading()); box.replaceChildren(...box.querySelectorAll(".tabs"), error, body);
  let d; try { d = await api("/api/meraki/clients/one" + queryText({net, mac})); } catch (e) { if (e.status !== 401) error.textContent = e.message; body.replaceChildren(h("p", null, h("a", {href: "#/meraki/clients"}, "All clients"))); return; }
  redraw(body, staleNote(d), h("div", {class: "pagehead"}, h("h1", null, d.name), h("div", {class: "row"}, mark(d.status, d.state), h("span", {class: "dim"}, d.wired ? "By cable" : "Wireless")), h("div", {class: "row"}, linkButton("Trace Connection", "destination", "#/trace/client" + queryText({net, mac})))),
    panel("Where it is", "", facts(fact("Connected to", where(d)), fact("Wireless network", d.ssid), fact("Address", d.ip && mono(d.ip)), fact("Hardware address", mono(d.mac)), fact("VLAN", d.vlan), fact("Used by", d.user), fact("Manufacturer", d.maker), fact("System", d.os), fact("Received in the last day", none(d.recv) ? null : bytes(d.recv * 1000)), fact("Sent in the last day", none(d.sent) ? null : bytes(d.sent * 1000)), fact("First seen", d.first && when(d.first)), fact("Last seen", d.last && when(d.last)), fact("Network", d.net), d.device && fact("In the list of devices", h("a", {href: "#/devices/" + d.device}, d.device_name)))),
    !d.wired && onDemand("Signal and connections", "The signal of the last day, and when the client connected, moved to another access point or failed. Meraki keeps this; it is asked for when you want it.", "/api/meraki/clients/one" + queryText({net, mac, wireless: 1}), wireless),
    panel("Where it was", "Written down since the connection to Cisco Meraki was made.", d.seats.length ? table(["Connected to", "Address", "VLAN", "From", "Until"], d.seats.map(s => [s.atid ? s.port ? portLink(s.atid, s.port, `${s.at}, port ${s.port}`) : h("a", {href: "#/meraki/devices/" + s.atid}, s.at) : s.at, mono(s.ip), s.vlan || "–", when(s.start), s.now ? h("b", null, "Now") : when(s.end)]), {label: "Where it was"}) : h("p", {class: "dim"}, "Nothing yet.")),
    d.changes.length > 0 && panel("What changed", "", portEvents(d.changes, true)));
}
function wireless(d) {
  const chart = h("div", {class: "chart"}), good = d.points.filter(p => !none(p.snr)), roams = d.events.filter(e => e.kind === "roam").length, bad = d.events.filter(e => e.severity === "problem").length;
  setTimeout(() => { if (good.length > 1) trend(chart, good.map(p => ({t: p.t, v: p.snr})), v => `${Math.round(v)} dB`, "Signal to noise"); });
  return [facts(fact("Signal to noise now", none(d.snr) ? "Not known" : h("span", {class: "row nowrap start"}, statusIcon(d.snr < d.limit ? "attention" : "healthy", 18), `${d.snr} dB${d.snr < d.limit ? ", weak" : ""}`)), fact("Signal", none(d.rssi) ? null : `${d.rssi} dBm`), fact("Moved to another access point", plural(roams, "time")), fact("Failed", plural(bad, "time"))), good.length > 1 && [h("h3", null, "Signal to noise"), chart],
    d.events.length > 0 && table(["When", "What", "Access point", "Band", {text: "Channel", num: true}], d.events.slice(0, 100).map(e => [when(e.time), h("span", {class: "row nowrap start"}, statusIcon(e.severity, 16), e.what), e.ap || "–", e.band ? `${e.band} GHz` : "–", e.channel ?? "–"]), {label: "Connections"})];
}
// --- one network at a time ---------------------------------------------------------------------------------------------
/** A page about one network, chosen above. extra(d): more filters. */
async function byNetwork(box, query, path, page, make, extra = () => []) {
  const error = errorLine(), above = h("div", {class: "filters"}), note = h("div"), body = h("div", {class: "stack"}, loading()), f = Object.fromEntries(["net", "kind", "q"].map(k => [k, query.get(k) || ""])); box.append(error, note, above, body); let turn = 0;
  const { choices, ready, ...first } = await api("/api/meraki/networks");
  if (!ready) { redraw(body, nothingYet(first, "meraki")); return; }
  redraw(note, staleNote(first)); if (!f.net && choices.nets.length) f.net = choices.nets[0][0];
  const go = async () => {
    const mine = ++turn; error.textContent = ""; history.replaceState(null, "", `#/meraki/${page}` + queryText(f));
    if (!body.childNodes.length) body.append(loading("Asking Cisco Meraki…"));
    try { const d = await api(path + queryText(f)); if (mine !== turn || !body.isConnected) return; redraw(body, make(d)); redraw(above, pick("net", "Network", choices.nets, false), extra(d, f, go)); } catch (e) { if (mine !== turn) return; if (e.status !== 401) error.textContent = e.message; body.replaceChildren(); redraw(above, pick("net", "Network", choices.nets, false)); }
  };
  const pick = (k, label, options) => h("label", {class: "field"}, h("span", null, label), h("select", {id: "mn-" + k, onchange: ev => { f[k] = ev.target.value; f.kind = ""; go(); }}, options.map(([v, t]) => h("option", {value: v, selected: v === f[k]}, t))));
  await go();
}
const KINDS = {appliance: "Security appliances", switch: "Switches", wireless: "Wireless", camera: "Cameras", cellularGateway: "Cellular"};
export const eventsPage = (box, query) => byNetwork(box, query, "/api/meraki/events", "events", d => [d.message && h("p", null, d.message), d.rows.length ? table(["When", "What", "Device", "Client", "Details"], d.rows.map(e => [when(e.time), h("span", null, h("b", null, e.text || e.type), e.category && h("span", {class: "dim small"}, h("br"), e.category)), e.atid ? h("a", {href: "#/meraki/devices/" + e.atid}, e.at) : e.at || "–", e.device ? h("a", {href: "#/devices/" + e.device}, e.client) : e.client || "–", e.more.join(", ") || "–"]), {label: "Events"}) : h("p", {class: "dim"}, "Meraki has no such event."), panel("What NetMedic noticed", "In all networks.", eventList(d.own, 20))],
  (d, f, go) => { const [q, b] = input("mn-q", "Search in the last 200", f.q, "", {type: "search"}); q.addEventListener("change", () => { f.q = q.value.trim(); go(); }); return [h("label", {class: "field"}, h("span", null, "Kind"), h("select", {id: "mn-kind", onchange: ev => { f.kind = ev.target.value; go(); }}, d.kinds.map(k => h("option", {value: k, selected: k === d.kind}, KINDS[k])))), b]; });
export const failuresPage = (box, query) => byNetwork(box, query, "/api/meraki/failures", "failures", d => d.rows.length ? [h("p", null, `${plural(d.total, "failed try").replace("trys", "tries")} in the last day.`), table(["Client", "Access point", "Where it failed", "Reason", {text: "Times", num: true}, "Last time"], d.rows.map(r => [h("span", null, r.device ? h("a", {href: "#/devices/" + r.device}, r.name) : r.name, h("span", {class: "dim small"}, h("br"), r.mac)), r.apid ? h("a", {href: "#/meraki/devices/" + r.apid}, r.ap) : r.ap || "–", r.step, r.text || "–", r.n, when(r.last)]), {label: "Failed connections"})] : h("p", {class: "row nowrap start"}, statusIcon("healthy", 20), "Nobody has failed to connect in the last day."));

// --- history of all ports ---------------------------------------------------------------------------------------------
export async function portLogPage(box, query) {
  const error = errorLine(), note = h("div"), body = h("div", {class: "stack"}, loading()), f = Object.fromEntries(["q", "kind", "days", "net", "page"].map(k => [k, query.get(k) || ""])); let turn = 0, wait = 0, built = false;
  const above = h("div", {class: "filters", role: "search"}); box.append(error, note, above, body);
  const pick = (k, label, options) => h("label", {class: "field"}, h("span", null, label), h("select", {id: "pl-" + k, onchange: ev => { f[k] = ev.target.value; f.page = ""; go(); }}, options.map(([v, t]) => h("option", {value: v, selected: v === f[k]}, t))));
  async function go() {
    const mine = ++turn; error.textContent = "";
    try {
      const d = await api("/api/meraki/portlog" + queryText(f)); if (mine !== turn) return; history.replaceState(null, "", "#/meraki/portlog" + queryText(f));
      if (!d.ready) { redraw(body, nothingYet(d, "meraki")); return; }
      if (!built) { built = true; const q = h("input", {type: "search", id: "pl-q", value: f.q, placeholder: "Name, person, address or hardware address", autocomplete: "off", oninput: () => { clearTimeout(wait); wait = setTimeout(() => { f.q = q.value.trim(); f.page = ""; go(); }, 300); }}); redraw(above, h("div", {class: "field grow"}, h("label", {htmlFor: "pl-q"}, "Which device or switch"), q), pick("kind", "What", [["", "Everything"], ...d.kinds]), pick("days", "Time", [["7", "7 days"], ["", "30 days"], ["90", "90 days"], ["365", "One year"]]), d.choices.nets.length > 1 && pick("net", "Network", [["", "All"], ...d.choices.nets])); }
      redraw(note, staleNote(d)); redraw(body, f.q && panel("Where it was connected", "", d.seats.length ? table(["Device", "Connected to", "Address", "From", "Until"], d.seats.map(s => [h("span", null, s.device ? h("a", {href: "#/devices/" + s.device}, s.name) : s.name, h("span", {class: "dim small"}, h("br"), [s.mac, s.user].filter(Boolean).join(" · "))), s.atid ? s.port ? portLink(s.atid, s.port, `${s.at}, port ${s.port}`) : h("a", {href: "#/meraki/devices/" + s.atid}, s.at) : s.at, mono(s.ip), when(s.start), s.now ? h("b", null, "Now") : seen(s.end || s.last, d.now)]), {label: "Where it was connected"}) : h("p", {class: "dim"}, "No device with this name or address was seen.")),
        panel(`What changed (${d.total})`, d.begun ? `Written down since ${when(d.begun)}, and kept for ${d.days} days.` : "", d.events.length ? portEvents(d.events, true) : h("p", {class: "dim"}, "Nothing fits."), pager(d, page => { f.page = page || ""; go(); })));
    } catch (e) { if (mine === turn && e.status !== 401) { error.textContent = e.message; redraw(body); } }
  }
  state.leave = () => clearTimeout(wait); await go();
}
