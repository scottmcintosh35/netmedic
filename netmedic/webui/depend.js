// Dependencies: what stops when something else stops. Found by the switches and the other systems, and corrected by hand where they are wrong.
import {api, badge, button, choose, confirmButton, empty, errorLine, failure, h, input, linkButton, loading, pager, plural, queryText, redraw, say, state, table, when} from "/api.js";
import {dialog} from "/boards.js";
import {explain} from "/help.js";
import {icon} from "/icons.js";

const at = id => "#/dependencies/" + encodeURIComponent(id), named = n => h("a", {href: at(n.id)}, n.name), wayText = (d, w) => (d.ways.find(x => x[0] === w) || ["", w])[1];
const basis = (d, b) => h("span", {class: "badge " + (b === "manual" ? "running" : b === "inferred" ? "attention" : "healthy")}, {manual: "Entered by hand"}[b] || (Array.isArray(d.bases) ? (d.bases.find(x => x[0] === b) || ["", b])[1] : (d.bases || {})[b]) || b);
let things = [];
const allThings = async () => { if (!things.length) things = (await api("/api/dependencies")).things || []; return things; };

/** Enter a dependency, or change one. start: {id, child, parent, way, need, note}. */
async function editor(start, d, done) {
  const all = await allThings(), by = new Map(all.map(t => [t[1].toLowerCase(), t[0]])), nameOf = id => (all.find(t => t[0] === id) || ["", ""])[1], bad = errorLine();
  const list = h("datalist", {id: "dep-things"}, all.map(t => h("option", {value: t[1]}))), [child, fChild] = input("dep-child", "This", nameOf(start.child), "", {list: "dep-things", required: true}), [parent, fParent] = input("dep-parent", "depends on", nameOf(start.parent), "", {list: "dep-things", required: true});
  const [way, fWay] = choose("dep-way", "How", d.ways, start.way || "network"), [need, fNeed] = choose("dep-need", "If there are several", d.needs, start.need || "all", "Redundant: it goes on working as long as one of them works."), [note, fNote] = input("dep-note", "Note", start.note || "", "For example how it is connected.", {maxLength: 200}), save = h("button", {class: "primary"}, "Save");
  const form = h("form", {class: "stack"}, list, h("div", {class: "fields"}, fChild, fParent, fWay, fNeed, fNote), bad, h("div", {class: "row"}, save, button("Cancel", null, () => box.close())));
  const box = dialog(start.id ? "Change the dependency" : "Add a dependency", form);
  form.addEventListener("submit", async ev => {
    ev.preventDefault(); bad.textContent = ""; const a = by.get(child.value.trim().toLowerCase()), b = by.get(parent.value.trim().toLowerCase());
    if (!a || !b) { bad.textContent = `"${a ? parent.value : child.value}" is not in the list. Choose a name from it.`; return; }
    save.disabled = true;
    try { await api("/api/dependencies" + (start.id ? "/" + start.id : ""), {body: {child: a, parent: b, way: way.value, need: need.value, off: false, note: note.value.trim()}}); box.close(); say("Saved"); done(); } catch (e) { bad.textContent = e.message; save.disabled = false; }
  });
}

export const dependPage = (main, id, query) => id ? one(main, decodeURIComponent(id)) : list(main, query);

async function list(main, query) {
  const f = {q: query.get("q") || "", hand: query.get("hand") || "", page: Number(query.get("page")) || 0}, error = errorLine(), tools = h("div", {class: "row actions"}), above = h("div"), rows = h("div", null, loading("Reading what depends on what…"));
  let turn = 0, wait = null; const failed = e => { if (e.status !== 401) error.textContent = e.message; };
  const search = h("input", {type: "search", id: "dep-q", value: f.q, placeholder: "Name, location or department", autocomplete: "off", oninput: () => { f.q = search.value.trim(); f.page = 0; clearTimeout(wait); wait = setTimeout(() => load().catch(failed), 300); }});
  main.append(h("div", {class: "row spread top"}, h("div", {class: "pagehead"}, h("h1", null, "Dependencies"), h("p", {class: "lead"}, "What stops when something else stops. NetMedic uses this to find the common cause of several failures.")), tools), error, h("section", {class: "panel"}, h("div", {class: "filters", role: "search"}, h("div", {class: "field grow"}, h("label", {htmlFor: "dep-q"}, "Search"), search)), above, rows));
  async function load() {
    const mine = ++turn, d = await api("/api/dependencies" + queryText({q: f.q, hand: f.hand, page: f.page})); if (mine !== turn) return;
    if (d.things) things = d.things; error.textContent = ""; history.replaceState(null, "", "#/dependencies" + queryText(f));
    const turnTo = v => { f.hand = v; f.page = 0; load().catch(failed); };
    redraw(tools, d.may && button("Add a dependency", "plus", () => editor({}, d, () => load().catch(failed)), {class: "primary"}), d.may && button("Find them again", "again", async ev => { const b = ev.currentTarget; b.disabled = true; try { await api("/api/dependencies/refresh", {body: {}}); await load(); say("Done"); } catch (e) { failed(e); } b.disabled = false; }), linkButton("Network map", "map", "#/map"));
    redraw(above, h("div", {class: "row spread"}, h("span", {class: "segments", role: "group", "aria-label": "Which dependencies"}, [["", "All"], ["1", "Entered by hand"]].map(([k, t]) => h("button", {type: "button", "aria-pressed": f.hand === k, onclick: () => turnTo(k)}, t))), h("span", {role: "status"}, d.total ? plural(d.total, "dependency") : "")), d.loose && !f.hand && !f.q ? h("p", {class: "hint"}, `Of ${plural(d.loose, "device")}, nobody knows how they are connected. SNMP on the switches or NetBox tells NetMedic, or enter it here. Their failures are not put together with others.`) : null);
    redraw(rows, d.rows.length ? table(["This", "depends on", "How", "Known from", ...(d.may ? ["Actions"] : [])], d.rows.map(r => [h("span", null, named(r.child), h("span", {class: "dim small"}, h("br"), r.child.location)), h("span", null, named(r.parent), r.need === "one" && h("span", {class: "dim small"}, h("br"), "One of several ways")), wayText(d, r.way), h("span", null, r.off ? h("span", {class: "badge"}, "Turned off") : basis(d, r.basis), h("span", {class: "dim small"}, h("br"), r.who ? `${r.who}, ${when(r.time)}. ` : "", r.why.slice(0, 2).join(" "))), ...(d.may ? [actions(d, r, () => load().catch(failed), error)] : [])]), {label: "Dependencies"})
      : f.q ? empty("search", "Nothing fits", "") : f.hand ? empty("link", "Nothing was entered by hand", "What NetMedic finds by itself is usually enough.") : empty("link", "Nothing is known yet", "NetMedic learns it from switches that answer to SNMP, from NetBox and from your saved services."), pager({...d}, p => { f.page = p; load().catch(failed); }));
  }
  state.leave = () => clearTimeout(wait);
  await load();
}
function actions(d, r, done, error) {
  const act = async f => { try { await f(); done(); say("Done"); } catch (e) { error.textContent = e.message; } }, id = x => typeof x === "string" ? x : x.id;
  if (r.id) return h("div", {class: "row"}, r.off ? null : button("Change", "pencil", () => editor({...r, child: id(r.child), parent: id(r.parent), note: r.note || ""}, d, done), {class: "small"}), confirmButton(r.off ? "Turn on again" : "Remove", "Are you sure?", () => act(() => api("/api/dependencies/" + r.id, {method: "DELETE"})), {class: "small danger"}));
  return h("div", {class: "row"}, confirmButton("This is wrong", "Turn it off?", () => act(() => api("/api/dependencies", {body: {child: id(r.child), parent: id(r.parent), way: r.way, need: r.need, off: true, note: ""}})), {class: "small"}));
}

async function one(main, id) {
  const error = errorLine(), box = h("div", {class: "stack"}, loading());
  main.append(h("nav", {class: "crumbs", "aria-label": "Way back"}, h("a", {href: "#/dependencies"}, icon("back", 16), "All dependencies")), error, box);
  async function load() {
    let d; try { d = await api("/api/dependencies/" + encodeURIComponent(id)); } catch (e) { if (e.status !== 401) box.replaceChildren(failure(e, load)); return; }
    const n = d.node, again = () => load(), device = id.startsWith("device:") && id.slice(7), brief = (list, none) => list.length ? table(["Name", "Kind", "Location", "State"], list.map(x => [named(x), kind(x), x.location || "–", badge(x.status)]), {label: "Parts"}) : h("p", {class: "dim"}, none);
    redraw(box, h("div", {class: "row spread top"}, h("div", {class: "pagehead"}, h("h1", null, n.name), h("p", {class: "row"}, badge(n.status), h("span", {class: "dim"}, [kind(n), n.location, n.department].filter(Boolean).join(" · ")))), h("div", {class: "row actions"}, d.may && !id.startsWith("offer:") && button("Add a dependency", "plus", () => editor({child: id}, d, again), {class: "primary"}), device && linkButton("Open device", "server", "#/devices/" + device), linkButton("Show on the map", "map", "#/map/" + id))),
      h("section", {class: "panel"}, h("h2", null, "It depends on"), d.parents.length ? table(["What", "How", "Known from", ...(d.may ? ["Actions"] : [])], d.parents.map(r => [h("span", null, named(r.about), r.need === "one" && h("span", {class: "dim small"}, h("br"), "One of several ways")), r.way_text, h("span", null, h("span", {class: "badge"}, r.basis_text), h("span", {class: "dim small"}, h("br"), r.why.join(" "))), ...(d.may ? [actions(d, {...r, child: id, parent: r.parent}, again, error)] : [])]), {label: "It depends on"}) : h("p", {class: "dim"}, "Nothing that is known."),
        d.off.length ? [h("h3", null, "Turned off by hand"), h("ul", {class: "plainlist"}, d.off.map(r => h("li", {class: "row spread"}, h("span", null, named(r.about), h("span", {class: "dim"}, ` (${wayText(d, r.way)}), by ${r.who}`)), d.may && actions(d, {id: r.id, off: true}, again, error))))] : null),
      d.single.length ? h("section", {class: "panel"}, h("h2", null, "Single points of failure ", explain("Single points of failure", "If one of these fails, this part cannot be reached, because there is no other way.")), brief(d.single, "")) : null,
      h("section", {class: "panel"}, h("h2", null, "What would stop with it"), h("p", {class: "dim"}, d.lost_total ? `If it fails, ${plural(d.lost_total, "part")} would stop as well. What has a second way is not counted.` : "Nothing else, as far as is known."), d.lost.length ? brief(d.lost, "") : null, d.lost_total > d.lost.length ? h("p", {class: "dim"}, `And ${d.lost_total - d.lost.length} more.`) : null));
  }
  await load();
}
const kind = n => ({ap: "Access point", vm: "Virtual machine", business: "Service for people", service: "Saved service", site: "Location"})[n.kind] || (n.kind[0].toUpperCase() + n.kind.slice(1).replace(/_/g, " "));
