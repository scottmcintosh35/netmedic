// Who uses how much of the network, from the reports (NetFlow, IPFIX, sFlow) that firewalls and switches send.
import {ago, api, button, can, choose, empty, errorLine, h, linkButton, monitorTabs, poll, queryText, redraw, size, state, table, when} from "/api.js";
import {rateChart} from "/charts.js";
import {extend, stateLine} from "/connections.js";

const SPANS = [["1", "Last hour"], ["6", "Last 6 hours"], ["24", "Last day"], ["168", "Last 7 days"], ["720", "Last 30 days"]];
const HIDDEN = "An access point can stand for many phones and laptops. Some wireless networks, often those for guests, hide their devices behind the address of the access point (Cisco Meraki calls it NAT mode). The reports then name only the access point.";
const share = (v, all) => !all ? "–" : v / all < .01 ? "<1%" : Math.round(100 * v / all) + "%";
const tile = (title, value, more) => h("article", {class: "tile"}, h("p", {class: "dim"}, title), h("p", {class: "big"}, value), more && h("p", {class: "dim small"}, more));
const panel = (title, text, ...kids) => h("section", {class: "panel"}, h("h2", null, title), text && h("p", {class: "dim"}, text), ...kids);

export async function trafficPage(main, _, query) {
  const ip = query.get("ip") || "", f = {hours: query.get("hours") || "24", via: query.get("via") || "", q: query.get("q") || ""}, error = errorLine(), top = h("div"), filters = h("div", {class: "filters", role: "search"}), body = h("div", {class: "stack"}), names = {};
  const to = more => "#/traffic" + queryText({...f, ...more}), failed = e => { if (e.status !== 401) error.textContent = e.message; };
  let known = "", built = "", charts = [], wait;
  main.append(h("div", {class: "pagehead"}, h("h1", null, "Traffic"), h("p", {class: "lead"}, "Which devices use how much of the network, as your firewall or switches report it. NetMedic never sees the content.")), monitorTabs("traffic"), error, top, filters, body);
  function build(d) {
    const [s, sb] = choose("t-hours", "Time", SPANS, f.hours), [v, vb] = choose("t-via", "Seen by", [["", "All, the largest value counts"], ...d.vias.map(x => [x.ip, x.name])], f.via);
    s.addEventListener("change", () => { f.hours = s.value; again(); }); v.addEventListener("change", () => { f.via = v.value; again(); });
    const q = h("input", {type: "search", id: "t-q", value: f.q, maxLength: 200, placeholder: "Name or address", autocomplete: "off", oninput: () => { clearTimeout(wait); wait = setTimeout(() => { f.q = q.value.trim(); again(); }, 400); }});
    redraw(filters, ip ? null : h("div", {class: "field grow"}, h("label", {htmlFor: "t-q"}, "Search"), q), sb, d.vias.length > 1 && vb);
  }
  /** A graph that is drawn as soon as the page has its width, with the same numbers as a table. */
  const graph = (title, text, points, d, words) => {
    const box = h("div", {class: "chart"}), values = h("div"), draw = () => rateChart(box, values, {points, step: d.step, start: d.start, end: d.now, names: words}); charts.push(draw);
    return panel(title, text, box, h("details", {ontoggle: draw, "data-keep": "values"}, h("summary", null, "As a table"), values));
  };
  const nameOf = r => h("span", null, h("a", {href: to({ip: r.ip, q: ""})}, r.name), r.name !== r.ip && h("span", {class: "dim small mono"}, h("br"), r.ip), r.point && h("span", {class: "dim small"}, " Access point"));
  const note = d => h("p", {class: "dim small"}, `Since ${when(d.since)}. `, d.since > d.start && "Nothing was counted before. ", d.vias.some(x => x.sampled && (!f.via || x.ip === f.via)) && "Some senders report only a sample of the packets; these numbers are estimates. ", "A name is the one that has the address now; earlier it may have been another device. What traffic is for is only concluded from the port.");
  const kinds = rows => { const all = rows.reduce((a, r) => a + r[1] + (r[2] || 0), 0); return table(["Kind", {text: "Amount", num: true}, {text: "Share", num: true}], rows.map(r => [r[0], size(r[1] + (r[2] || 0)), share(r[1] + (r[2] || 0), all)]), {label: "Kinds of traffic"}); };

  function overview(d) {
    const all = d.devices.reduce((a, r) => a + r.down + r.up, 0);
    return [h("div", {class: "tiles"}, tile("From the internet", size(d.sums[0])), tile("To the internet", size(d.sums[1])), tile("Inside your network", size(d.sums[2]), "Only what passes a device that reports it")),
      graph("Internet", "", d.curve, d, ["From the internet", "To the internet"]),
      panel("Devices", d.total > d.devices.length ? `The ${d.devices.length} largest of ${d.total}.` : "", d.devices.length ? table(["Device", {text: "Received", num: true}, {text: "Sent", num: true}, {text: "Share", num: true}, "Mostly"], d.devices.map(r => [nameOf(r), size(r.down), size(r.up), share(r.down + r.up, all), r.kind]), {label: "Devices by traffic"}) : h("p", null, f.q ? "No device fits." : "Nothing was counted in this time."), d.devices.some(r => r.point) && h("p", {class: "dim small"}, HIDDEN), note(d)),
      d.kinds.length > 0 && panel("What it is for", "The sum of all devices. What goes from one of your devices to another counts for both.", kinds(d.kinds))];
  }
  function peers(d) {
    if (!d.may) return panel("Connected with", "", h("p", null, "Your account may not see with whom a device was connected. An administrator can allow it with a role of its own."));
    if (!d.talk) return panel("Connected with", "", h("p", null, "This is not kept. An administrator can turn it on in the settings of the connection."));
    const rows = d.peers.rows, outside = rows.filter(r => r.ip && !r.inside && !r.name && !(r.ip in names)).map(r => r.ip);
    const look = async e => { const b = e.currentTarget; b.disabled = true; error.textContent = ""; try { const got = await api("/api/traffic/names" + queryText({ips: [...new Set(outside)].slice(0, 30).join(",")})); Object.assign(names, got.names); known = ""; await load(); } catch (x) { b.disabled = false; failed(x); } };
    return panel("Connected with", d.peers.total > rows.length ? `The ${rows.length} largest of ${d.peers.total}.` : "", rows.length ? table(["With", "Service", {text: d.inside ? "Received" : "The device received", num: true}, {text: d.inside ? "Sent" : "The device sent", num: true}], rows.map(r => [
      r.ip ? h("span", null, h("a", {href: to({ip: r.ip, q: ""})}, r.name || names[r.ip] || r.ip), (r.name || names[r.ip]) && h("span", {class: "dim small mono"}, h("br"), r.ip)) : r.name, r.service || "–", size(r.down), size(r.up)]), {label: "Connected with"}) : h("p", null, "No connection was seen in this time."),
      outside.length > 0 && h("div", {class: "row"}, button("Look up the names", "search", look), h("span", {class: "dim small"}, "Asks your name server for the largest 30 without a name. The name often belongs to a hosting company.")));
  }
  function one(d) {
    return [h("p", null, h("a", {href: to({})}, "All devices")), h("div", {class: "row spread"}, h("h2", {class: "big"}, d.name, d.name !== d.ip && h("span", {class: "dim mono"}, " " + d.ip)), d.device && linkButton("The device", "server", "#/devices/" + d.device)),
      d.inside && h("div", {class: "tiles"}, tile("Received", size(d.down)), tile("Sent", size(d.up))), d.point && h("div", {class: "notebox", role: "note"}, h("p", null, HIDDEN)), d.inside ? graph("Over time", "", d.curve, d, ["Received", "Sent"]) : h("p", null, "This address is outside of your network. Below is which of your devices were connected with it."),
      d.kinds.length > 0 && panel("What it is for", "", kinds(d.kinds)), peers(d), note(d)];
  }
  async function load(alive = () => true) {
    const d = await api((ip ? "/api/traffic/one" : "/api/traffic") + queryText({...f, ip}));
    if (!alive()) return;
    error.textContent = "";
    const senders = JSON.stringify(d.vias.map(v => [v.ip, v.name]));
    if (senders !== built && d.ready && !filters.contains(document.activeElement)) { built = senders; build(d); }
    redraw(top, d.state.on && d.ready && d.state.error ? h("section", {class: "panel"}, stateLine(d.state, d.now)) : null);
    const now = JSON.stringify({...d, now: Math.floor(d.now / 60), state: [d.state.on, d.state.text], vias: senders, names, f});
    if (now === known || known && body.querySelector("[data-hover]")) return;
    known = now; charts = [];
    if (!d.ready) { redraw(body, d.state.on ? empty("waiting", d.state.error ? "The reports cannot be received" : "No report has arrived yet", d.state.error || `NetMedic is ready (${d.state.text}). Enter the address of this server in your firewall or switch. The first numbers appear a few minutes later. ${d.state.info.ignored ? d.state.info.ignored + " packets were ignored; perhaps their sender is not in the list of devices." : ""}`) :
      empty("chart", "The traffic is not counted", "Your firewall or switches can report who uses how much. The receiver for it is turned off.", can("connections") && linkButton("Set it up", "settings", "#/settings/connections?show=traffic"))); return; }
    const open = [...body.querySelectorAll("details[open][data-keep]")].length > 0;
    redraw(body, !d.state.on && h("div", {class: "notebox attention", role: "status"}, h("p", null, "The receiver is turned off. What was counted before is still here.")), ...(ip ? one(d) : overview(d)));
    if (open) for (const e of body.querySelectorAll("details[data-keep]")) e.open = true;
    for (const draw of charts) draw();
  }
  const again = () => { known = ""; load().catch(failed); }, wide = () => charts.forEach(draw => draw());
  window.addEventListener("resize", wide);
  const stop = poll(load, 30000, failed);
  state.leave = () => { stop(); window.removeEventListener("resize", wide); };
}
extend("traffic", async () => ({below: async d => [h("section", {class: "panel"}, h("p", null, d.on ? [`${d.info.accepted} reports counted and ${d.info.ignored} ignored since the start. The file has ${(d.info.size / 1048576).toFixed(1)} MB. `, h("a", {href: "#/traffic"}, "Show the traffic")] : "After you turn it on, the numbers are at Monitoring, Traffic."),
  d.on && d.info.strange && h("p", null, "At least one packet could not be read: ", d.info.strange, "."), d.worked && h("p", {class: "dim"}, "Last report ", ago(d.worked, Date.now() / 1000), "."))]}));
