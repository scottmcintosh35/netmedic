// What all systems together know about one device: the inventory of NetBox, the problems of Zabbix, its ports, its incidents, tickets and tests. And the same for an incident.
import {ago, api, button, can, confirmButton, dayText, duration, errorLine, h, linkButton, poll, redraw, say, solve, statusIcon, table, when} from "/api.js";
import {stateLine} from "/connections.js";
import {icon} from "/icons.js";
import {logLines, logLink} from "/logs.js";
import {problemTable} from "/zabbix.js";

const DAY = {year: "numeric", month: "long", day: "numeric"};
const outside = (href, text) => h("a", {class: "button", href, target: "_blank", rel: "noopener noreferrer"}, icon("arrow", 18), h("span", null, text));
const value = v => v ? h("span", {class: /^[0-9a-f]{2}(:[0-9a-f]{2}){5}$|^\d+(\.\d+){3}$/i.test(v) ? "pre addr" : "pre"}, v) : h("span", {class: "dim"}, "nothing");
const facts = rows => h("dl", {class: "kv"}, rows.map(([k, v]) => [h("dt", null, k), h("dd", null, v)]));
const NAME = {netbox: "NetBox", zabbix: "Zabbix", glpi: "GLPI"};
export const trapList = (rows, device) => h("ul", {class: "plainlist"}, rows.map(t => h("li", {class: "row nowrap start"}, statusIcon(t.severity, 18), h("span", null, h("a", {href: "#/traps?id=" + t.id}, t.title), device && [" from ", h("a", {href: "#/devices/" + t.device}, t.device_name)], h("span", {class: "dim"}, ` ${when(t.last || t.time)}${t.count > 1 ? `, ${t.count} times` : ""}`)))));

/** What the connected systems say about one device. parts: which of asset, inventory, ports, monitoring and traps. Returns [element, stop]. */
export function aboutDevice(id, parts) {
  const error = errorLine(), box = h("div", {class: "stack", id: "about"}), top = h("div", {class: "widgets"}), rest = h("div", {class: "stack"}), want = k => parts.includes(k);
  let known = "";
  box.append(error, top, rest);
  const failed = e => { if (e.status !== 401) error.textContent = e.message; };
  const join = async (service, ref, b) => { error.textContent = ""; if (b) b.disabled = true; try { known = ""; const x = await api("/api/about/" + id, {body: {service, ref}}); say("Saved"); if (x.moved) { location.hash = "#/devices/" + x.moved; return; } draw(x); } catch (e) { failed(e); if (b) b.disabled = false; } };
  const apart = service => confirmButton("Not this one", `Separate it from the entry in ${NAME[service]}?`, () => join(service, null));
  const choice = (service, d) => {
    const e = h("select", {id: "about-" + service, "aria-label": `Entry in ${NAME[service]}`}, h("option", {value: ""}, "Choose the entry"), d.choices.map(([v, t]) => h("option", {value: v}, t)));
    return [h("p", {class: "dim"}, `No entry in ${NAME[service]} clearly belongs to this device.`), d.choices.length ? h("div", {class: "row"}, e, button("Join", null, ev => e.value && join(service, e.value, ev.currentTarget))) : null];
  };
  const panel = (key, title, ...inside) => h("section", {class: "panel", "data-about": key}, h("h2", null, title), ...inside);
  const trouble = d => d.state.status === "healthy" ? null : stateLine(d.state, Date.now() / 1000);

  function inventory(d) {
    const r = d.joined;
    return panel("inventory", "NetBox", trouble(d), r ? [facts(r.rows), d.findings.length ? h("ul", {class: "plainlist"}, d.findings.map(f => h("li", {class: "row nowrap start"}, statusIcon("attention", 18), h("span", null, h("a", {href: "#/netbox/" + f.id}, f.text))))) : null,
      h("details", {id: "about-pairs"}, h("summary", null, "Compare with NetMedic"), table(["", "NetMedic", "NetBox"], r.pairs.map(([k, a, b, same]) => [h("span", {class: "row nowrap start"}, same === null ? null : statusIcon(same ? "healthy" : "attention", 16), k), value(a), value(b)]), {label: "Both sides"})),
      h("p", {class: "dim small"}, `${r.name} in NetBox (${r.how}).`), h("div", {class: "row"}, r.link && outside(r.link, "Open in NetBox"), apart("netbox"))] : choice("netbox", d));
  }
  /** What is known about the device itself, and where each part of it comes from. */
  function asset(d, now) {
    const a = d.asset, from = r => r.source === "Entered by hand" ? r.source : [r.source, r.synced && ago(r.synced, now)].filter(Boolean).join(", ");
    return panel("asset", "GLPI Asset Information", trouble(d), d.rows.length ? table(["", "Value", "Source"], d.rows.map(r => [h("b", null, r.label), h("span", null, value(r.ours), r.theirs && r.ours !== r.theirs && !["ignored", "same", "only"].includes(r.state) ? h("span", {class: "dim small"}, h("br"), "GLPI: " + r.theirs) : null), h("span", {class: "dim", title: r.synced ? when(r.synced) : null}, from(r))]), {label: "Asset information"}) : null,
      a ? [h("p", {class: "dim small"}, `${a.name} in GLPI (${d.joined ? d.joined.how : ""}).`, a.inventoried ? ` Last inventory: ${a.inventoried}.` : " GLPI does not say when it was last inventoried."), a.bought || a.warranty ? facts([["Bought", a.bought && dayText(a.bought, DAY)], ["Warranty until", a.warranty && (a.warranty === "forever" ? "No end" : dayText(a.warranty, DAY))], ["Supplier", a.supplier]].filter(r => r[1])) : null, d.conflicts.length ? h("p", {class: "row nowrap start"}, statusIcon("attention", 18), h("span", null, `GLPI says something else about: ${d.conflicts.join(", ")}.`)) : null, h("div", {class: "row"}, a.link && outside(a.link, "Open in GLPI"), linkButton("Compare both sides", "compare", `#/glpi/pair?device=${id}&ref=${encodeURIComponent(a.ref)}`), d.may && apart("glpi"))]
        : [d.open.length ? [h("p", null, "This may be the asset:"), h("ul", {class: "plainlist"}, d.open.map(x => h("li", null, h("a", {href: `#/glpi/pair?device=${id}&ref=${encodeURIComponent(x.ref)}`}, x.name), h("span", {class: "dim"}, " " + x.text))))] : null, d.may ? choice("glpi", d) : h("p", {class: "dim"}, "No entry in GLPI clearly belongs to this device.")]);
  }
  function ports(d) {
    if (!d.ready) return panel("ports", "Ports and health", h("p", {class: "dim"}, "Nothing is read from this device with SNMP."), h("div", {class: "row"}, linkButton("Set up", "settings", `#/devices/${id}/ports`)));
    const n = k => d.looks[k] || 0, all = Object.values(d.looks).reduce((a, b) => a + b, 0);
    return panel("ports", "Ports and health", d.error ? h("p", {class: "row nowrap start"}, statusIcon("problem", 20), h("span", null, d.error)) : null, h("p", {class: "dim small"}, "As the device itself says."), facts([...d.facts, ["Running for", d.uptime !== null && d.uptime !== undefined && duration(d.uptime)], ["Ports", all && `${n("connected") + n("warning")} of ${all} connected`]].filter(r => r[1])),
      d.bad.length || d.health.length ? h("ul", {class: "plainlist"}, d.bad.map(p => h("li", {class: "row nowrap start"}, statusIcon(p.look === "fault" ? "problem" : "attention", 18), h("span", null, h("a", {href: `#/devices/${id}/ports?port=${p.id}`}, `Port ${p.name}${p.label ? ` (${p.label})` : ""}`), ": ", p.words.join(" ") || (p.look === "fault" ? "Fault" : "Warning")))),
        d.health.map(x => h("li", {class: "row nowrap start"}, statusIcon(x.status, 18), h("span", null, `${x.name}: ${x.value === null || x.value === undefined ? x.text || "" : `${x.value} ${x.unit || ""}`}`)))) : d.worked && !d.error ? h("p", {class: "row"}, statusIcon("healthy", 20), "No port and no part reports a fault.") : null,
      h("div", {class: "row"}, linkButton("Show all ports", "local", `#/devices/${id}/ports`)));
  }
  const monitoring = (d, now) => panel("monitoring", "Zabbix", trouble(d), d.joined ? [d.joined.off ? h("p", {class: "row"}, statusIcon("untested", 20), "Zabbix does not watch this host at the moment.") : d.problems.length ? problemTable(d.problems, now, false) : d.state.worked ? h("p", {class: "row"}, statusIcon("healthy", 20), "Zabbix reports no problem now.") : null,
    d.past.length ? h("details", {id: "about-past"}, h("summary", null, `Earlier problems (${d.total})`), problemTable(d.past, now, false), d.total > d.past.length && h("p", null, h("a", {href: `#/zabbix?state=past&device=${id}`}, "Show all"))) : null,
    h("p", {class: "dim small"}, `${d.joined.name} in Zabbix (${[d.joined.how, d.joined.groups.length && `groups: ${d.joined.groups.join(", ")}`].filter(Boolean).join("; ")}).`), h("div", {class: "row"}, d.joined.link && outside(d.joined.link, "Open in Zabbix"), apart("zabbix"))] : choice("zabbix", d));

  function draw(d) {
    const now = JSON.stringify({...d, now: Math.floor(d.now / 60)});
    if (now === known) return;
    known = now;
    const open = [...box.querySelectorAll("details[open]")].map(e => e.id);
    redraw(top, want("asset") && d.asset && asset(d.asset, d.now), want("inventory") && d.inventory && inventory(d.inventory), want("ports") && d.ports && ports(d.ports));
    redraw(rest, want("monitoring") && d.monitoring && monitoring(d.monitoring, d.now), want("traps") && (d.traps || []).length ? panel("traps", "Messages from this device", trapList(d.traps), h("p", null, h("a", {href: "#/traps?device=" + id}, "Show all"))) : null);
    for (const e of open) { const x = e && document.getElementById(e); if (x) x.open = true; }
  }
  const stop = poll(async alive => { const d = await api("/api/about/" + id); if (alive() && !(document.activeElement && document.activeElement.matches("#about select"))) { error.textContent = ""; draw(d); } }, 30000, failed);
  return [box, stop];
}
/** Start the guided test of an address, for the page of a device. */
export const testButton = (target, name, failed, text = "Test it from here", props = {}) => target && can("solve") ? button(text, "play", async ev => { const b = ev.currentTarget; b.disabled = true; try { await solve({problem: "app", target, note: `Device: ${name}`.slice(0, 900)}); } catch (e) { failed(e); b.disabled = false; } }, props) : null;

/** What other systems knew at the time of an incident: a section that fills itself, or null if there are none. */
export function aboutCase(id) {
  if (!can("technical details")) return null;
  const box = h("section", {class: "panel", hidden: true, "data-about": "case"});
  api("/api/about/case/" + id).then(d => {
    const known = d.devices.filter(x => x.record);
    box.hidden = !(d.problems.length || d.traps.length || known.length || d.logs);
    redraw(box, h("h2", null, "What other systems know"), d.problems.length ? [h("h3", null, "Problems in Zabbix at the same time"), problemTable(d.problems, d.now)] : null, d.traps.length ? [h("h3", null, "Messages from the devices"), trapList(d.traps, true)] : null,
      d.logs ? [h("h3", null, "From the logs"), d.logs.lines.length ? [h("p", {class: "dim"}, "The most important messages of the affected devices, from 10 minutes before the incident to 10 minutes after it."), logLines(d.logs.lines)] : h("p", null, "The affected devices have sent no notice or warning in this time."), h("div", {class: "row"}, logLink({from: d.logs.from, to: d.logs.to}))] : null,
      known.length ? [h("h3", null, "From the inventory"), h("ul", {class: "plainlist"}, known.map(x => h("li", null, h("a", {href: "#/devices/" + x.id}, x.name), h("span", {class: "dim"}, ` ${[x.record, x.where].filter(Boolean).join(". ")}`))))] : null);
  }).catch(() => {});                                      // the page of the incident is complete without it
  return box;
}
