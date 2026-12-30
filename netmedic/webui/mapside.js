// The network map: what the panel at the side says about one thing, the connections as a list, and the forms for administrators.
import {api, badge, bits, button, can, choose, errorLine, h, input, linkButton, plural, say, statusIcon, when} from "/api.js";
import {ask, dialog} from "/boards.js";
import {icon} from "/icons.js";
import {PICTURE} from "/mapdraw.js";

const SURE = {verified: "This was measured.", defined: "Somebody has written this down.", inferred: "This is an assumption. It may be wrong.", unknown: "Which way it takes is not known."};
const nameOf = (d, id) => (d.nodes.find(n => n.id === id) || {name: "?"}).name;
const portText = (e, id) => (e.ports[id] || []).join(", ");
const speedText = e => e.speed ? bits(e.speed) : "";
/** How busy a connection is, or nothing: only what was measured. */
function trafficText(e) {
  if (e.input === null || e.input === undefined || e.output === null || e.output === undefined) return "";
  return `${bits(e.input)} received, ${bits(e.output)} sent` + (e.used !== null && e.used !== undefined ? ` (${e.used < 1 ? "under 1" : Math.round(e.used)}% of the speed)` : "");
}
const fact = (name, value) => value ? [h("dt", null, name), h("dd", null, value)] : [];
const sign = (d, b) => { const x = d.bases.find(y => y[0] === b); return h("span", {class: "basis b-" + b}, h("span", {class: "mapline b-" + b, "aria-hidden": "true"}), x ? x[1] : b); };

/** what: {node}, {link}. o: {plain, go(id), close(), changed(), error}. Returns nothing if it is no longer on the map. */
export function sidePanel(d, what, o) {
  const head = (pic, title, sub) => h("header", {class: "row spread nowrap"}, h("div", {class: "row nowrap"}, icon(pic, 26), h("div", null, h("h2", {class: "big"}, title), sub && h("p", {class: "dim small"}, sub))), h("button", {type: "button", class: "quiet square", "aria-label": "Close the details", onclick: o.close}, icon("close", 20)));
  if (what.link) {
    const now = what.link.all.map(l => d.edges.find(e => e.a === l.a && e.b === l.b)).filter(Boolean); if (!now.length) return null;
    return h("div", {class: "stack"}, head("compare", now.length > 1 ? plural(now.length, "connection") : "Connection"), now.slice(0, 40).map(e => connection(d, e, null, o)), now.length > 40 ? h("p", {class: "dim"}, `And ${now.length - 40} more. The list shows all of them.`) : null);
  }
  const n = d.nodes.find(x => x.id === what.node); if (!n) return null;
  const mine = d.edges.filter(e => e.a === n.id || e.b === n.id), cases = d.incidents.filter(c => c.nodes.includes(n.id)), [type, key] = n.id.split(":"), kind = (d.kinds.find(k => k[0] === n.kind) || ["", "Device"])[1], hidden = d.hidden.filter(x => x.a === n.id || x.b === n.id), more = o.guests(n.id);
  return h("div", {class: "stack"}, head(PICTURE[n.kind] || "cube", n.name, kind),
    h("p", {class: "row small"}, badge(n.status), h("span", null, n.state)),
    h("dl", {class: "mapfacts"}, fact("Location", n.location), fact("Department", n.department), o.plain ? [] : fact("Address", n.address && h("span", {class: "mono"}, n.address)), o.plain ? [] : fact("Network card", n.maker), fact("Notes", n.text)),
    h("div", {class: "row"}, type === "device" ? linkButton("Open device", "arrow", "#/devices/" + key, {class: "button primary"}) : type === "site" ? linkButton("Open location", "arrow", "#/sites/" + key, {class: "button primary"}) : type === "internet" || type === "gateway" || type === "here" ? linkButton("Open monitoring", "pulse", "#/monitor") : null, can("technical details") && ["device", "m", "node"].includes(type) ? linkButton("Trace Connection", "destination", "#/trace/" + encodeURIComponent(n.id)) : null, n.meraki ? linkButton("Cisco Meraki", "wifi", "#/meraki/devices/" + n.meraki) : null, n.part ? linkButton("Virtualization", "app", "#/virtual/part/" + n.part) : null, type !== "near" && !n.stranger ? linkButton("Dependencies", "link", "#/dependencies/" + encodeURIComponent(n.id)) : null,
      d.may && type !== "internet" ? button("Add a connection", "plus", () => addConnection(d, n.id, o.changed)) : null, d.may && type === "device" ? button("Drawn as…", PICTURE[n.kind] || "cube", () => chooseKind(d, n, o.changed)) : null, d.may && n.own ? button("Change", "pencil", () => addThing(d, n, o.changed)) : null),
    more ? button(more.open ? "Hide its guests" : `Show its guests (${more.n})`, "app", more.turn, {id: "map-inner"}) : null,
    cases.length ? h("section", null, h("h3", null, "Open incidents"), h("ul", {class: "plainlist"}, cases.map(c => h("li", null, statusIcon("problem", 18), h("a", {href: "#/incidents/" + c.id}, c.title), h("span", {class: "dim small"}, " since " + when(c.start, true)))))) : null,
    h("section", {class: "stack tight"}, h("h3", null, mine.length ? plural(mine.length, "connection") : "Connection not known"), mine.length ? mine.slice(0, 60).map(e => connection(d, e, n.id, o)) : h("p", {class: "dim"}, "Nothing says how this is connected. That is no fault: a line is only drawn when there is a source for it.")),
    hidden.length ? h("section", {class: "stack tight"}, h("h3", null, "Marked as wrong"), hidden.map(x => hiddenRow(d, x, o.changed))) : null);
}
function hiddenRow(d, x, changed) {
  const error = errorLine();
  return h("div", {class: "small"}, `${nameOf(d, x.a)} and ${nameOf(d, x.b)}, marked by ${x.who} `, d.may ? button("Show it again", "back", async () => { try { await api("/api/map/edges/delete", {body: {a: x.a, b: x.b}}); changed(); } catch (e) { error.textContent = e.message; } }, {class: "quiet"}) : null, error);
}
/** One connection. from: the id of the end that somebody is looking at, or null for one that was chosen itself. */
function connection(d, e, from, o) {
  const other = from === e.a ? e.b : e.a, first = from || e.a, last = from ? other : e.b, entered = e.id !== null && e.id !== undefined, error = errorLine();
  const at = id => o.plain || !portText(e, id) ? null : h("span", {class: "mono small"}, portText(e, id)), name = id => h("button", {type: "button", class: "linklike", onclick: () => o.go(id)}, nameOf(d, id));
  return h("article", {class: "linkcard"},
    h("p", null, statusIcon(e.health, 18), " ", from ? [name(last)] : [name(first), at(first) && [" (", at(first), ")"], " and ", name(last), at(last) && [" (", at(last), ")"]]),
    o.plain ? h("p", {class: "small dim"}, `${SURE[e.basis]} ${e.health === "problem" || e.health === "attention" ? e.state : ""}`) : [
      h("dl", {class: "mapfacts small"}, from ? [fact("Port here", at(first)), fact("Port there", at(last))] : [], fact("Kind", sign(d, e.basis)), fact("Known from", h("ul", {class: "bare"}, e.why.map(w => h("li", null, w)))), fact("Text", e.label), fact("State", e.state), fact("Speed", speedText(e) + (e.documented && e.documented !== e.speed ? `, written down: ${bits(e.documented)}` : "")), fact("Traffic now", trafficText(e))),
      e.clash ? h("p", {class: "small warntext"}, icon("attention", 16), " ", e.clash) : null,
      d.may && ![e.a, e.b].some(id => d.nodes.find(n => n.id === id).stranger) ? h("div", {class: "row small"}, entered ? button("Change", "pencil", () => addConnection(d, e.a, o.changed, e), {class: "quiet"}) : null, button(entered ? "Remove it" : "This is wrong", "trash", () => ask(entered ? "Remove this connection?" : "Mark this connection as wrong?", entered ? "What was entered by hand is deleted. If something else says that the two are connected, the line stays." : "The line is not drawn any more, whatever says it is there. You can bring it back from either of the two devices.", entered ? "Remove it" : "It is wrong", async () => {
        if (entered) await api("/api/map/edges/delete", {body: {a: e.a, b: e.b}}); else await api("/api/map/edges", {body: {a: e.a, b: e.b, off: true}}); o.changed(); say(entered ? "Removed" : "Marked as wrong"); }), {class: "quiet"})) : null], error);
}

/** The same as on the map, in words: for a screen reader, for printing, and for everybody who likes a list better. */
export function connectionList(d, nodes, plain, go) {
  const ids = new Set(nodes.map(n => n.id)), edges = d.edges.filter(e => ids.has(e.a) && ids.has(e.b)), linked = new Set(edges.flatMap(e => [e.a, e.b])), lone = nodes.filter(n => !linked.has(n.id)), by = new Map(d.nodes.map(n => [n.id, n]));
  const name = id => h("button", {type: "button", class: "linklike", onclick: () => go(id)}, by.get(id).name), rank = {problem: 0, attention: 1}, sorted = [...edges].sort((x, y) => (rank[x.health] ?? 2) - (rank[y.health] ?? 2) || by.get(x.a).name.localeCompare(by.get(y.a).name) || by.get(x.b).name.localeCompare(by.get(y.b).name));
  const rows = plain ? sorted.map(e => h("tr", null, h("td", null, name(e.a), " is connected to ", name(e.b), "."), h("td", null, SURE[e.basis]), h("td", null, badge(e.health)))) :
    sorted.map(e => h("tr", null, h("td", null, name(e.a), portText(e, e.a) && h("div", {class: "mono small dim"}, portText(e, e.a))), h("td", null, name(e.b), portText(e, e.b) && h("div", {class: "mono small dim"}, portText(e, e.b))), h("td", null, badge(e.health), h("div", {class: "small dim"}, e.state)), h("td", null, sign(d, e.basis), h("div", {class: "small dim"}, e.why.join(" "))), h("td", null, speedText(e) || "–"), h("td", null, trafficText(e) || "–")));
  const heads = plain ? ["Connection", "How sure is this?", "State"] : ["One end", "Other end", "State", "Known from", "Speed", "Traffic now"];
  return h("div", {class: "stack"}, h("h2", {class: "big"}, plural(edges.length, "connection")),
    edges.length ? h("div", {class: "scroll", tabIndex: 0, role: "region", "aria-label": "Connections"}, h("table", {class: "grid"}, h("thead", null, h("tr", null, heads.map(t => h("th", {scope: "col"}, t)))), h("tbody", null, rows))) : h("p", {class: "dim"}, "No connection is known yet."),
    lone.length ? [h("h2", {class: "big"}, `Connection not known (${lone.length})`), h("ul", {class: "lonelist"}, lone.map(n => h("li", null, statusIcon(n.status, 16), " ", name(n.id))))] : null);
}

// --- the forms -----------------------------------------------------------------------------------------------------------------------------
function form(title, fields, sure, send, changed, more) {
  const error = errorLine(), go = button(sure, null, () => {}, {type: "submit", class: "primary"});
  const box = dialog(title, h("form", {class: "stack", onsubmit: async ev => { ev.preventDefault(); go.disabled = true; error.textContent = ""; try { await send(); box.close(); changed(); } catch (e) { error.textContent = e.message; go.disabled = false; } }}, fields, error, h("div", {class: "row"}, go, button("Cancel", null, () => box.close()), more ? more(() => { box.close(); changed(); }, error) : null)));
}
/** A field in which the name of something on the map is typed; what is chosen counts, not the text. */
function whoField(d, id, label, now) {
  const all = d.nodes.filter(n => !n.stranger), text = n => all.filter(x => x.name === n.name).length > 1 ? `${n.name} (${n.address || n.location || n.id})` : n.name, [e, box] = input(id, label, now ? text(d.nodes.find(n => n.id === now)) : "", "Type a part of the name and choose from the list.", {required: true, maxLength: 200});
  const list = h("datalist", {id: id + "-names"}, all.map(n => h("option", {value: text(n)}))); e.setAttribute("list", list.id); box.append(list);
  return [() => { const t = e.value.trim().toLowerCase(), n = all.find(x => text(x).toLowerCase() === t); if (!n) throw new Error(`"${e.value.trim()}" is not on the map. Choose a name from the list.`); return n.id; }, box, e];
}
const SPEEDS = [["", "Not entered"], ["10", "10 Mbit/s"], ["100", "100 Mbit/s"], ["1000", "1 Gbit/s"], ["2500", "2.5 Gbit/s"], ["5000", "5 Gbit/s"], ["10000", "10 Gbit/s"], ["25000", "25 Gbit/s"], ["40000", "40 Gbit/s"], ["100000", "100 Gbit/s"]];
export function addConnection(d, from, changed, old) {
  const [a, one, first] = whoField(d, "edge-a", "One end", old ? old.a : from && !d.nodes.find(n => n.id === from)?.stranger ? from : null), [b, two, second] = whoField(d, "edge-b", "Other end", old ? old.b : null), mbit = old && old.speed ? String(old.speed / 1e6) : "";
  const [label, text] = input("edge-label", "Text", old ? old.label : "", "Optional, for example the number of the cable.", {maxLength: 80}), [speed, fast] = choose("edge-speed", "Speed", mbit && !SPEEDS.some(s => s[0] === mbit) ? [...SPEEDS, [mbit, mbit + " Mbit/s"]] : SPEEDS, mbit);
  if (old) first.disabled = second.disabled = true;
  form(old ? "Change this connection" : "Add a connection", [old ? null : h("p", null, "The map marks it as written down by you."), one, two, fast, text], old ? "Save" : "Add", () => api("/api/map/edges", {body: {a: a(), b: b(), label: label.value, speed: speed.value ? Number(speed.value) * 1e6 : null}}), changed);
}
export function addThing(d, old, changed) {
  const [name, one] = input("thing-name", "Name", old ? old.name : "", null, {required: true, maxLength: 60}), [kind, two] = choose("thing-kind", "What it is", d.kinds.filter(k => k[0] !== "site"), old ? old.kind : "other"), [place, three] = input("thing-place", "Location", old ? old.location : "", null, {maxLength: 60}), [part, four] = input("thing-department", "Department", old ? old.department : "", null, {maxLength: 60}), [text, five] = input("thing-text", "Notes", old ? old.text : "", null, {maxLength: 300, rows: 2});
  form(old ? "Change " + old.name : "Add something else", [old ? null : h("p", null, "For what is not in the list of devices, for example the box of your provider. NetMedic does not measure it."), one, two, three, four, five], old ? "Save" : "Add",
    () => api("/api/map/nodes" + (old ? "/" + old.id.split(":")[1] : ""), {body: {name: name.value, kind: kind.value, location: place.value, department: part.value, text: text.value}}), changed,
    old ? (done, error) => button("Take it off the map", "trash", async () => { try { await api("/api/map/nodes/" + old.id.split(":")[1], {method: "DELETE"}); done(); } catch (e) { error.textContent = e.message; } }, {class: "danger"}) : null);
}
function chooseKind(d, n, changed) {
  const [kind, field] = choose("node-kind", "What it is", [["", "Automatic: from NetBox and from the category"], ...d.kinds.filter(k => k[0] !== "site" && k[0] !== "internet")], n.chosen ? n.kind : "", "It only changes the map. The category in the list of devices stays as it is.");
  form("How is " + n.name + " drawn?", [field], "Save", () => api("/api/map/kind", {body: {node: n.id, kind: kind.value}}), changed);
}
