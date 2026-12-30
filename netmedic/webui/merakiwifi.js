// Wireless clients of Cisco Meraki: failed connections with filters and groups, the page of a client that fails, and how well clients are heard.
import {api, button, can, copy, errorLine, h, input, loading, pager, plural, queryText, redraw, say, state, statusIcon, table, when} from "/api.js";
import {trend} from "/charts.js";
import {dayField} from "/tablekit.js";
import {ticketLink} from "/tickets.js";
import {detailed, fact, facts, none, nothingYet, panel, staleNote} from "/virtparts.js";
import {clientLink, devLink, mono, onDemand, portLink} from "/merakiparts.js";

export const failLink = q => "#/meraki/failures" + queryText(q);
const tries = n => plural(n, "failed try").replace("trys", "tries");
const line = (...parts) => h("span", {class: "dim small"}, h("br"), parts.filter(Boolean).join(" · "));
/** A client that fails: to its page, also if nobody knows it. */
const who = r => h("span", null, h("a", {href: failLink({net: r.netref, mac: r.mac, one: "1"})}, r.name), line(r.name !== r.mac && r.mac, r.maker));
const share = r => `${r.n} (${r.share || "under 1"}%)`;

const KEYS = ["org", "net", "ap", "ssid", "mac", "q", "maker", "step", "reason", "least", "range", "from", "to", "by", "page"];
export function failuresPage(box, query) { return query.get("one") && query.get("mac") ? clientPage(box, query.get("net") || "", query.get("mac")) : list(box, query); }

async function list(box, query) {
  const f = Object.fromEntries(KEYS.map(k => [k, query.get(k) || ""])), error = errorLine(), note = h("div"), above = h("div", {class: "filters", role: "search"}), body = h("div", {class: "stack"}, loading()); let turn = 0, wait = 0, shape = "", single = null;
  box.append(error, note, above, body); state.leave = () => clearTimeout(wait);
  const here = more => failLink({...f, page: "", ...more});
  const pick = (k, label, options, all = "All") => h("label", {class: "field"}, h("span", null, label), h("select", {id: "wf-" + k, onchange: ev => { f[k] = ev.target.value; if (k === "org") f.net = f.ap = f.ssid = ""; if (k === "net") f.ap = f.ssid = ""; if (k === "range") f.from = f.to = ""; f.page = ""; go(); }}, (all === null ? [] : [["", all]]).concat(options).map(([v, t]) => h("option", {value: String(v), selected: String(v) === f[k]}, t))));
  const write = (k, label, props) => { const [e, field] = input("wf-" + k, label, f[k], "", {type: "search", ...props}); e.addEventListener("input", () => { clearTimeout(wait); wait = setTimeout(() => { f[k] = e.value.trim(); f.page = ""; go(); }, 350); }); return field; };
  function filters(d) {
    const now = JSON.stringify([d.choices, d.options, KEYS.filter(k => !["q", "mac", "maker", "least", "page"].includes(k)).map(k => f[k])]); if (now === shape) return; shape = now;
    const o = d.options, extra = ["mac", "maker", "reason", "least", "from", "to"].some(k => f[k]);
    redraw(above, d.choices.orgs.length > 1 && pick("org", "Organization", d.choices.orgs), pick("net", "Network", d.choices.nets), pick("ap", "Access point", o.aps), pick("ssid", "Wireless network", o.ssids), write("q", "Client", {placeholder: "Name or hardware address"}), pick("step", "Failed at", o.steps), f.from || f.to ? null : pick("range", "Time", o.ranges.map(([v, t]) => [v === "24h" ? "" : v, t]), null),
      h("details", {class: "wide", "data-keep": "wf-more", open: extra}, h("summary", null, "More filters"), h("div", {class: "filters"}, write("mac", "Hardware address"), write("maker", "Manufacturer"), pick("reason", "Reason", o.reasons), write("least", "At least so many failures", {type: "number", min: 1}), dayField("wf-from", "From", Number(f.from), false, v => { f.from = v; f.page = ""; go(); }), dayField("wf-to", "Until", Number(f.to), true, v => { f.to = v; f.page = ""; go(); }))),
      KEYS.some(k => f[k] && !["by", "page"].includes(k)) && h("a", {class: "button", href: "#/meraki/failures"}, "Clear all filters"));
  }
  const HEAD = {client: ["Client", "Access point", "Wireless network", "Failed at"], ap: ["Access point", "Clients", "Wireless network", "Failed at"], ssid: ["Wireless network", "Clients", "Access points", "Failed at"], reason: ["Failed at", "Reason", "Clients", "Access points"]};
  const mine = r => ({net: r.netref}), many = (n, text, q) => h("a", {href: here(q)}, `${n} ${text}`);
  const place = r => r.aps > 1 ? many(r.aps, "access points", {by: "ap", ...mine(r), mac: r.mac || f.mac}) : r.apid ? h("a", {href: "#/meraki/devices/" + r.apid}, r.ap) : r.ap, nets = r => r.ssids > 1 ? many(r.ssids, "networks", {by: "ssid", ...mine(r), mac: r.mac || f.mac}) : r.ssid_name, why = r => h("span", null, r.step, line(r.type || r.reason_text, r.reason_share < 100 && `${r.reason_share}% ${r.reason_text.toLowerCase()}`));
  const cells = {client: r => [who(r), place(r), nets(r), why(r)], ap: r => [r.apid ? h("a", {href: "#/meraki/devices/" + r.apid}, r.ap) : r.ap, many(r.clients, r.clients === 1 ? "client" : "clients", {by: "client", ap: r.apid}), nets(r), why(r)], ssid: r => [r.ssid_name, many(r.clients, r.clients === 1 ? "client" : "clients", {by: "client", net: r.netref, ssid: r.ssid}), many(r.aps, r.aps === 1 ? "access point" : "access points", {by: "ap", net: r.netref, ssid: r.ssid}), why(r)], reason: r => [r.step, h("span", null, r.type || r.reason_text, r.type && line(r.reason_text)), many(r.clients, r.clients === 1 ? "client" : "clients", {by: "client", step: r.stepid, reason: r.reason}), many(r.aps, r.aps === 1 ? "access point" : "access points", {by: "ap", step: r.stepid, reason: r.reason})]};
  const count = (r, by) => h("a", {href: here({...{client: {net: r.netref, mac: r.mac}, ap: {ap: r.apid}, ssid: {net: r.netref, ssid: r.ssid}, reason: {step: r.stepid, reason: r.reason}}[by], net: r.netref, by: "single"}), title: "Show the single failures"}, share(r));
  function rows(d) {
    if (d.by === "single") return single || h("div", {class: "stack"}, loading("Asking Cisco Meraki…"));
    return h("div", {class: "stack"}, table([...HEAD[d.by], {text: "Failures", num: true}, "First", "Last"], d.rows.map(r => [...cells[d.by](r), h("span", null, count(r, d.by), r.often && line(r.often)), when(r.first), when(r.last)]), {label: "Failed connections"}), pager(d, page => { f.page = page ? String(page) : ""; go(); }));
  }
  function empty(d) {
    if (d.read.off) return h("p", {class: "row nowrap start"}, statusIcon("untested", 20), h("span", null, "Reading failed connections is turned off in the settings of the connection."));
    if (!d.read.wireless) return h("p", {class: "row nowrap start"}, statusIcon("untested", 20), "There is no access point in this selection.");
    if (d.read.bad.length || !d.read.time) return h("p", {class: "row nowrap start"}, statusIcon("untested", 20), h("span", null, "No data available. The failed connections were not read yet, so nothing can be said about them."));
    return h("p", {class: "row nowrap start"}, statusIcon("healthy", 20), h("span", null, KEYS.some(k => f[k] && !["org", "net", "by", "range", "page"].includes(k)) ? "No failed connection fits these filters." : "No failed connection was recorded in this time."));
  }
  function draw(d) {
    const s = d.sum, t = d.tries, chart = h("div", {class: "chart"});
    const num = (label, value, q) => h("div", null, h("dt", null, label), h("dd", null, q ? h("a", {href: here(q)}, value) : value));
    redraw(body, d.read.bad.map(b => h("p", {class: "row nowrap start"}, statusIcon("attention", 20), h("span", null, h("b", null, b.net + ": "), "the failed connections cannot be read. ", b.text))), !s ? empty(d) : [
      h("section", {class: "panel"}, d.says && h("p", {class: "row nowrap start verdict"}, statusIcon("attention", 24), h("span", null, d.says)),
        h("dl", {class: "facts"}, t && [num("Connection attempts", t.total), num("Successful", t.success), num("Failed, by the statistics", `${t.failed} (${t.percent}%)`)], num("Failed, by the records", s.n, {by: "single", net: f.net || s.netref}), num("Clients", s.clients, {by: "client"}), num("Access points", s.aps, {by: "ap"}), num("Most frequent reason", `${s.reason_text} (${s.reason_share}%)`, {by: "reason"}), num("Most affected access point", s.ap, {ap: s.apid, by: "client"}), num("Most affected wireless network", s.ssid_name, {net: s.netref, ssid: s.ssid, by: "client"}), num("First", when(s.first)), num("Last", when(s.last))),
        d.notes.map(x => h("p", {class: "row nowrap start small"}, statusIcon("untested", 16), x)),
        h("details", {"data-keep": "wf-curve"}, h("summary", null, "Failures over time"), chart),
        h("p", {class: "dim small"}, `From ${when(d.window[0])} to ${when(d.window[1])}, to the hour. Records read ${d.read.time ? when(d.read.time) : "not yet"}. NetMedic keeps them for 90 days. Failed tries alone do not mean that somebody is attacking.`)),
      h("div", {class: "segments", role: "group", "aria-label": "Show"}, d.groups.map(([k, x]) => h("button", {type: "button", "aria-pressed": k === d.by, onclick: () => { f.by = k === "client" ? "" : k; f.page = ""; if (k === "single" && !f.net) f.net = s.netref; go(); }}, x))), rows(d)]);
    const points = d.curve.points.map(([x, n]) => ({t: x, v: n})), e = chart.closest("details"); if (e && points.length > 1) { const plot = () => { if (e.open && !chart.childNodes.length) trend(chart, points, v => String(Math.round(v)), "Failures"); }; e.addEventListener("toggle", plot); plot(); }
  }
  async function go() {
    const mine_ = ++turn; error.textContent = ""; history.replaceState(null, "", failLink(f)); single = null;
    try {
      const d = await api("/api/meraki/failures" + queryText(f)); if (mine_ !== turn || !body.isConnected) return;
      if (!d.ready) { redraw(body, nothingYet(d, "meraki")); return; }
      redraw(note, staleNote(d)); filters(d); draw(d);
      if (d.by === "single" && d.sum) {
        const x = await api("/api/meraki/failures/single" + queryText({...f, net: f.net || d.sum.netref})); if (mine_ !== turn) return;
        single = h("div", {class: "stack"}, table(["Time", "Client", "Access point", "Wireless network", "Failed at"], x.rows.map(r => [when(r.time), who(r), r.apid ? h("a", {href: "#/meraki/devices/" + r.apid}, r.ap) : r.ap || "–", r.ssid_name, h("span", null, r.step, line(r.type || r.reason_text))]), {label: "Single failures"}), h("p", {class: "dim small"}, x.total > x.rows.length ? `The newest ${x.rows.length} of ${x.total}. ` : "", `Cisco Meraki was asked for the time from ${when(x.from)} to ${when(x.to)}. It answers for at most seven days at once.`)); draw(d);
      }
    } catch (e) { if (mine_ !== turn) return; if (e.status !== 401) error.textContent = e.message; if (body.querySelector(".loading")) body.replaceChildren(); }
  }
  await go();
}

// --- one client that fails --------------------------------------------------------------------------------------------
async function clientPage(box, net, mac) {
  const error = errorLine(), body = h("div", {class: "stack"}, loading()), q = queryText({net, mac}); box.append(error, body);
  const send = async (what, more, done) => { error.textContent = ""; try { await api("/api/meraki/who/" + what, {body: {mac, ...more}}); say(done); await load(); } catch (e) { error.textContent = e.message; } };
  async function load() {
    let d; try { d = await api("/api/meraki/failures/one" + q); } catch (e) { if (e.status !== 401) error.textContent = e.message; redraw(body, h("p", null, h("a", {href: failLink({net})}, "All failed connections"))); return; }
    draw(d);
  }
  function draw(d) {
    const s = d.sum, may = can("devices"), found = h("div"), chart = h("div", {class: "chart"});
    const search = async ev => { const b = ev.currentTarget; b.disabled = true; try { const x = await api("/api/search" + queryText({q: mac})), rows = x.groups.flatMap(g => g.rows.map(r => h("li", null, h("span", {class: "dim"}, g.label + ": "), r.link ? h("a", {href: r.link}, r.title || r.name) : r.title || r.name))); redraw(found, rows.length ? h("ul", {class: "plainlist"}, rows) : h("p", {class: "row nowrap start"}, statusIcon("untested", 18), "Nothing in NetMedic has this hardware address. That fits a device that has never got into the network.")); } catch (e) { error.textContent = e.message; } b.disabled = false; };
    const [name, nameBox] = input("wc-name", "Name in NetMedic", d.manual ? d.name : "", "For example: Label printer at the entrance. Leave it empty to remove the name.", {maxLength: 80}), [text, textBox] = input("wc-note", "Note", "", "", {rows: 2, maxLength: 2000});
    redraw(body, h("div", {class: "row spread start"}, h("div", {class: "pagehead"}, h("h1", null, d.name), h("div", {class: "row"}, h("span", {class: "badge" + (d.known && d.known.online ? " healthy" : "")}, d.known ? d.known.online ? "Connected now" : "Was connected before" : "Never seen as connected"), h("span", {class: "dim"}, `Name from: ${d.from}`))),
      h("div", {class: "row"}, button("Copy hardware address", "copy", ev => copy(mac, ev.currentTarget)), s && ticketLink("warning", d.ticket), h("a", {class: "button", href: "/api/meraki/failures/text" + q, download: ""}, "Export diagnostic information"))),
      !d.inventory && h("p", {class: "row nowrap start"}, statusIcon("untested", 20), h("span", null, "No matching inventory record. This device may have attempted to connect without completing authentication.")),
      d.findings.some(x => x.kind !== "client") && panel("What NetMedic found", "", h("ul", {class: "plainlist"}, d.findings.filter(x => x.kind !== "client").map(x => h("li", {class: "row nowrap start"}, statusIcon(x.severity === "information" ? "untested" : x.severity, 18), h("span", null, h("a", {href: x.link}, x.title), line(x.text)))))),
      s && h("div", {class: "vtwo"}, panel("What it means", "", h("p", null, d.means), h("h3", null, "What to check"), h("ol", {class: "plainsteps"}, d.checks.map(t => h("li", null, t))), h("details", null, h("summary", null, "Possible causes"), h("ul", null, d.causes.map(t => h("li", null, t))))),
        panel("Failed tries", "", facts(fact("In all records", String(s.n)), fact("In the last 24 hours", String(d.day ? d.day.n : 0)), fact("It tries", d.day && d.day.often), fact("First", when(s.first)), fact("Last", when(s.last)), d.tries && fact("Successful in 24 hours", String(d.tries.success)), d.tries && fact("Last successful", d.tries.good ? when(d.tries.good) : "None since NetMedic reads them")), h("h3", null, "Reasons"), table(["Failed at", "Reason", {text: "Failures", num: true}, "Last"], d.reasons.map(r => [r.step, r.type || r.reason_text, share(r), when(r.last)]), {label: "Reasons"}), h("details", {ontoggle: ev => { if (ev.target.open && !chart.childNodes.length && d.curve.points.length > 1) trend(chart, d.curve.points.map(([t, v]) => ({t, v})), v => String(Math.round(v)), "Failures"); }}, h("summary", null, "The last 7 days"), chart))),
      h("div", {class: "vtwo"}, panel("The device", "", facts(fact("Hardware address", mono(d.mac)), fact("Manufacturer", d.maker), fact("Possible kind", d.kind), fact("Network", d.net), fact("Location", d.place), s && fact("Wireless networks", d.nets.join(", ")), d.known && fact("Last address", d.known.ip && mono(d.known.ip)), d.signal && fact("Signal", none(d.signal.snr) ? d.signal.state_text : `${d.signal.snr} dB, ${d.signal.quality.toLowerCase()}`), d.device && fact("In the list of devices", h("a", {href: "#/devices/" + d.device}, d.device_name)), detailed() && d.raw.length > 0 && fact("Other identifiers", d.raw.join(", "))), h("p", {class: "dim small"}, d.card.about),
        h("div", {class: "row"}, button("Search NetMedic", "search", search), d.glpi_search && h("a", {class: "button", href: d.glpi_search, target: "_blank", rel: "noopener noreferrer"}, "Search GLPI"), d.known && h("a", {class: "button", href: "#/meraki/clients" + q}, "Client page")), found),
        s && panel("Where it tries", "", table(["Access point", "Wireless network", {text: "Failures", num: true}, "Last"], d.places.map(r => [r.apid ? h("a", {href: "#/meraki/devices/" + r.apid}, r.ap) : r.ap, r.ssid_name, share(r), when(r.last)]), {label: "Access points"}), h("a", {href: failLink({net, mac, by: "single", range: "7d"})}, "Show the single failures"))),
      d.glpi && panel("Assets of GLPI that it may be", "NetMedic never joins them by itself unless the hardware address is the same. Somebody who knows the device decides.", d.matches.length ? h("div", {class: "stack"}, d.matches.map(m => h("article", {class: "finding"}, h("div", {class: "row spread start"}, h("h3", null, m.url ? h("a", {href: m.url, target: "_blank", rel: "noopener noreferrer"}, m.name) : m.name), h("span", {class: "badge" + (m.sure === "confirmed" ? " healthy" : ""), title: "How certain it is"}, m.sure_text)), facts(fact("Manufacturer", m.maker), fact("Model", m.model), fact("Serial number", m.serial), fact("Location", m.location), fact("Department", m.department)), h("ul", null, m.why.map(t => h("li", null, t)), m.no.map(t => h("li", {class: "dim"}, t))),
        may && h("div", {class: "row"}, m.sure !== "confirmed" && button("It is this one", "link", () => send("asset", {ref: m.ref, yes: true}, "Saved")), button("It is not", "close", () => send("asset", {ref: m.ref, yes: false}, "Saved")))))) : h("p", {class: "dim"}, "No asset fits. Either it is not recorded in GLPI, or its record has no hardware address, manufacturer or location that could be compared.")),
      d.seats.length > 0 && panel("Where it was connected", "", table(["Connected to", "Address", "From", "Until"], d.seats.map(x => [x.atid ? x.port ? portLink(x.atid, x.port, `${x.at}, port ${x.port}`) : devLink({id: x.atid, name: x.at}) : x.at, mono(x.ip), when(x.start), x.now ? h("b", null, "Now") : when(x.end)]), {label: "Where it was connected"})),
      panel("Name and notes", "", d.words.length > 0 && h("ul", {class: "plainlist"}, d.words.map(w => h("li", null, w.text || w.what, line(w.what !== "note" && w.what, w.who, when(w.time))))), may && h("div", {class: "vtwo"}, h("div", {class: "stack tight"}, nameBox, h("div", {class: "row"}, button("Save name", null, () => send("name", {name: name.value}, "Saved")))), h("div", {class: "stack tight"}, textBox, h("div", {class: "row"}, button("Add note", null, () => text.value.trim() && send("note", {text: text.value}, "Note added")))))));
  }
  await load();
}

// --- how well clients are heard ---------------------------------------------------------------------------------------
/** The value, or why there is none. A missing value is never a weak one. */
export const signalText = r => none(r.snr) ? h("span", null, r.signal_text, line(r.why)) : h("span", {class: "row nowrap start"}, statusIcon(r.signal === "old" ? "untested" : r.look, 16), h("span", null, r.signal === "old" ? r.signal_text : r.quality, r.signal === "old" && line(r.why)));
export const signals = id => onDemand("Signal of the clients", "How well this access point hears its clients. Cisco Meraki answers for one client at a time, so the 20 that use most are asked for.", `/api/meraki/devices/${id}/signals`, d => d.rows.length ? [table(["Client", "Address", "Wireless network", "Band and channel", {text: "Signal (RSSI)", num: true}, {text: "Signal to noise (SNR)", num: true}, "Quality", "Last measurement"], d.rows.map(r => [h("span", null, clientLink(r), line(r.name !== r.mac && r.mac, r.maker)), mono(r.ip), r.ssid || "–", r.band ? `${r.band} GHz, ${r.channel ?? "channel not known"}` : "Not known", none(r.rssi) ? "–" : `${r.rssi} dBm`, none(r.snr) ? "–" : `${r.snr} dB`, signalText(r), r.at ? when(r.at) : "–"]), {label: "Signal"}),
  h("p", {class: "dim"}, `Below ${d.limit} dB a connection is weak. The limit can be changed in Settings > Cisco Meraki. "Not known" at the band means that this network is sent on several bands and Cisco Meraki does not say which one the client uses.`)] : h("p", null, "No wireless client is connected now."), "Retrieve statistics");

/** For the overview: who fails, in all networks. */
export const failSummary = (w, q) => w && h("section", {class: "panel"}, h("h3", null, "Failed connections, last 24 hours"), !w.sum ? h("p", {class: "dim"}, w.read ? "None was recorded." : w.bad ? "No data available. The records cannot be read; see Synchronization." : "No data available yet.") : [w.says && h("p", null, w.says), facts(fact("Failures", h("a", {href: failLink(q)}, w.sum.n)), w.tries && fact("Of all attempts", none(w.tries.percent) ? null : `${w.tries.percent}%`), fact("Clients", h("a", {href: failLink({...q, by: "client"})}, w.sum.clients)), fact("Most frequent reason", h("a", {href: failLink({...q, by: "reason"})}, w.sum.reason_text)), fact("Most affected access point", h("a", {href: failLink({...q, ap: w.sum.apid})}, w.sum.ap))), table(["Client", {text: "Failures", num: true}], w.clients.map(r => [who(r), share(r)]), {label: "Clients with most failures"})], h("a", {href: failLink(q)}, "All failed connections"));
