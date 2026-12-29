// The network map: what is on it, what is chosen, and the tools above it. mapdraw.js draws, mapside.js says more about one thing.
import {api, button, can, choose, empty, errorLine, failure, h, linkButton, loading, plural, queryText, say, state, when} from "/api.js";
import {ask, dropdown} from "/boards.js";
import {store, stored} from "/frame.js";
import {icon} from "/icons.js";
import {PICTURE, mapView} from "/mapdraw.js";
import {addConnection, addThing, connectionList, sidePanel} from "/mapside.js";

const EVERY = 30, MANY = 150;                        // seconds between two looks; from this many devices on, the groups are folded at first
const WORDS = [["", "Lines without text"], ["speed", "Speed on the lines"], ["traffic", "Traffic on the lines"]];

export async function mapPage(main, id, query) {
  main.classList.add("full");
  const error = errorLine(), fresh = h("p", {class: "freshness", role: "status"}), canvas = h("div", {class: "mapbox"}, loading("Drawing the map…")), side = h("aside", {class: "mapside panel", "aria-label": "Details", hidden: true}), tools = h("div", {class: "maptools"}), key = h("details", {class: "mapkey"}), list = h("div", {class: "maplist", hidden: true});
  const stage = h("div", {class: "mapstage"}, canvas, side);
  main.append(h("div", {class: "boardhead"}, h("div", null, h("h1", null, "Network map"), fresh), tools), error, stage, list, key);
  let d = null, view = null, picked = null, timer = 0, gone = false, lateSince = 0;
  const S = {group: query.get("group") ?? stored("map-group") ?? null, words: stored("map-words") || "", off: new Set((stored("map-off") || "").split(",").filter(Boolean)), incident: query.get("incident") || "", plain: (stored("map-plain") ?? (state.mode === "simple" ? "1" : "")) === "1", closed: null, listed: false, guests: query.get("virtual") === "1" || stored("map-guests") === "1", hosts: new Set()};
  const folds = () => "map-folded-" + S.group;
  const remember = () => { try { sessionStorage.setItem(folds(), JSON.stringify([...S.closed])); } catch { /* private window */ } };
  function folded() {
    try { const x = JSON.parse(sessionStorage.getItem(folds())); if (Array.isArray(x)) return new Set(x); } catch { /* the first time */ }
    return new Set(S.group && d.nodes.length > MANY ? d.nodes.map(n => (n[S.group] || "").toLowerCase()) : []);
  }
  /** Guests and datastores are a layer of their own: hundreds of them would hide the network. What is a device of the list, or in trouble, is always there. */
  const inner = n => n.layer === "guests" && n.id.startsWith("v:"), hosted = () => {
    const guests = new Set(d.nodes.filter(n => n.layer === "guests").map(n => n.id)), of = new Map();
    for (const e of d.edges) if (e.way === "host") { if (guests.has(e.b)) of.set(e.b, e.a); else if (guests.has(e.a)) of.set(e.a, e.b); }
    return of;
  };
  let hosts = new Map();
  const wanted = () => d.nodes.filter(n => !S.off.has(n.kind) && (!inner(n) || S.guests || n.status === "problem" || S.hosts.has(hosts.get(n.id))));
  function shown() { const nodes = wanted(), ids = new Set(nodes.map(n => n.id)); return [nodes, d.edges.filter(e => ids.has(e.a) && ids.has(e.b))]; }
  function draw(fit) {
    const [nodes, edges] = shown(), kinds = Object.fromEntries(d.kinds);
    if (!nodes.length) { if (view) view.end(); view = null; canvas.replaceChildren(empty("map", "Nothing to show", "All kinds of devices are switched off. Switch one on above.")); return; }
    if (!view) view = mapView(canvas, {chosen: choose_, moved, fold});
    view.draw(nodes, edges, {group: S.group, closed: S.closed, saved: d.places, words: S.words, kinds});
    canvas.classList.toggle("plain", S.plain);
    if (fit) view.fit(); lightUp(); if (picked) view.select(picked);
    if (S.listed) list.replaceChildren(connectionList(d, wanted(), S.plain, x => { S.listed = false; both(); go(x); }));
  }
  function lightUp() { const c = d.incidents.find(x => String(x.id) === S.incident); if (view) view.highlight(c ? new Set(c.nodes) : null, c && c.suspect); }
  function choose_(what) { picked = what; panel(); }
  function panel() {
    side.hidden = !picked; stage.classList.toggle("sided", !!picked); if (!picked) return side.replaceChildren();
    const content = sidePanel(d, picked, {plain: S.plain, go, guests: id => { const n = d.nodes.filter(x => inner(x) && hosts.get(x.id) === id).length; return n && !S.guests ? {n, open: S.hosts.has(id), turn() { if (!S.hosts.delete(id)) S.hosts.add(id); draw(); panel(); }} : null; }, close: () => { const was = picked; choose_(null); if (view) { view.select(null); if (was.node) view.focus(was.node); } }, changed: () => look(true), error});
    if (!content) { picked = null; return panel(); }
    side.replaceChildren(content);
  }
  /** Show one thing: open its group, switch its kind on, bring it into view. */
  function go(id) {
    const n = d.nodes.find(x => x.id === id); if (!n) return; let again = false;
    if (inner(n) && !S.guests && n.status !== "problem") { if (hosts.has(id)) S.hosts.add(hosts.get(id)); else { S.guests = true; bar(); } again = true; } if (S.off.delete(n.kind)) { store("map-off", [...S.off].join(",")); again = true; bar(); } if (S.group && S.closed.delete((n[S.group] || "").toLowerCase())) { remember(); again = true; }
    if (again) draw(); picked = {node: id}; view.select(picked); panel(); view.goTo(id); say(`${n.name}. ${n.state}`);
  }
  function fold(k) { if (!S.closed.delete(k)) S.closed.add(k); remember(); draw(); }
  let waiting = {}, sending = 0;
  /** Somebody has moved things: remembered for this account a moment later, so that ten key presses are one message. */
  function moved(places) { Object.assign(d.places, places); Object.assign(waiting, places); clearTimeout(sending); sending = setTimeout(keep, 700); }
  async function keep() { const x = waiting; waiting = {}; clearTimeout(sending); if (!Object.keys(x).length) return; try { await api("/api/map/layout", {body: {group: S.group, places: x}}); if (!d.arranged) { d.arranged = "own"; bar(); } } catch (e) { error.textContent = "Where you moved it to could not be kept. " + e.message; } }

  async function look(all) {
    clearTimeout(timer);
    try {
      const x = await api("/api/map" + queryText({group: S.group || "", have: d && !all ? d.mark : ""}), {patience: 20000}); if (gone) return;
      if (S.group === null) {                         // nobody has chosen yet: a large network is easier to read by location, if there are not hundreds of them
        const places = new Set(x.nodes.map(n => n.location)).size; S.group = x.nodes.length > MANY && !x.arranged && places > 2 && places <= 40 ? "location" : ""; if (S.group) return look(true);
      }
      lateSince = 0; error.textContent = ""; fresh.classList.remove("late"); fresh.replaceChildren(icon("healthy", 16), `As of ${when(x.now, true)}`);
      if (x.nodes) { const first = !d; d = x; hosts = hosted(); if (Object.keys(waiting).length) Object.assign(d.places, waiting); if (!S.closed) S.closed = folded(); bar(); legend(); draw(first); panel(); if (first && id) go(id); if (first && id && query.get("connect") && d.may) addConnection(d, id, () => look(true)); if (first && query.get("find")) go(query.get("find")); }
    } catch (e) {
      if (e.status === 401 || gone) return; if (!d) { canvas.replaceChildren(failure(e, () => look(true))); return; }
      lateSince = lateSince || d.now; fresh.classList.add("late"); fresh.replaceChildren(icon("attention", 16), `Not up to date: this is from ${when(lateSince, true)}. ${e.message}`);
    }
    if (!gone) timer = setTimeout(tick, EVERY * 1000);
  }
  const tick = () => { if (document.hidden) { timer = 0; return; } look(); }, back = () => { if (!document.hidden && !timer) look(); };
  document.addEventListener("visibilitychange", back);

  function both() { canvas.hidden = S.listed; stage.hidden = S.listed; list.hidden = !S.listed; bar(); if (S.listed) list.replaceChildren(connectionList(d, wanted(), S.plain, x => { S.listed = false; both(); go(x); })); else draw(); }
  function finder() {
    const box = h("div", {class: "mapfind"}), out = h("ul", {class: "found", hidden: true, role: "listbox", "aria-label": "Devices that fit"}), field = h("input", {type: "search", id: "map-find", placeholder: "Find a device", "aria-label": "Find a device on the map", autocomplete: "off", spellcheck: false, role: "combobox", "aria-expanded": "false", "aria-controls": "map-found"});
    out.id = "map-found"; let at = -1, hits = [];
    const mark = n => { at = n; [...out.children].forEach((x, i) => x.setAttribute("aria-selected", i === n)); if (hits[n]) field.setAttribute("aria-activedescendant", "map-hit-" + n); else field.removeAttribute("aria-activedescendant"); };
    const shut = () => { out.hidden = true; field.setAttribute("aria-expanded", "false"); }, take = n => { if (!hits[n]) return; shut(); field.value = ""; go(hits[n].id); };
    field.addEventListener("input", () => {
      const q = field.value.trim().toLowerCase(); hits = q ? d.nodes.filter(n => [n.name, n.address, n.location, n.department].some(t => (t || "").toLowerCase().includes(q))).sort((a, b) => !a.name.toLowerCase().startsWith(q) - !b.name.toLowerCase().startsWith(q) || a.name.localeCompare(b.name)).slice(0, 8) : [];
      out.replaceChildren(...(hits.length ? hits.map((n, i) => h("li", {id: "map-hit-" + i, role: "option", onclick: () => take(i)}, icon(PICTURE[n.kind] || "cube", 18), h("span", null, h("b", null, n.name), h("small", {class: "dim"}, [n.location, S.plain ? "" : n.address].filter(Boolean).join(", "))))) : q ? [h("li", {class: "dim", role: "option", "aria-disabled": "true"}, "Nothing on the map fits.")] : []));
      out.hidden = !q; field.setAttribute("aria-expanded", !!q); mark(hits.length ? 0 : -1);
    });
    field.addEventListener("keydown", ev => { if (ev.key === "ArrowDown" || ev.key === "ArrowUp") { ev.preventDefault(); if (hits.length) mark((at + (ev.key === "ArrowDown" ? 1 : hits.length - 1)) % hits.length); } else if (ev.key === "Enter") take(at); else if (ev.key === "Escape" && !out.hidden) { ev.stopPropagation(); shut(); } });
    field.addEventListener("blur", () => setTimeout(shut, 200)); box.append(icon("search", 18), field, out); return box;
  }
  const find = finder(), more = dropdown("More for this map");
  const setGroup = g => { keep().then(() => { S.group = g; S.closed = null; store("map-group", g); d.places = {}; look(true).then(() => view && view.fit()); }); };
  function bar() {
    const field = (id, label, options, now, change) => { const [e, box] = choose(id, label, options, now); e.addEventListener("change", () => change(e.value)); box.querySelector("label").classList.add("offscreen"); box.classList.add("inline"); return box; }, active = document.activeElement && document.activeElement.id;
    const present = d.kinds.filter(([k]) => d.nodes.some(n => n.kind === k)), count = k => d.nodes.filter(n => n.kind === k).length;
    const filter = h("details", {class: "mapfilter", open: !!tools.querySelector(".mapfilter[open]")}, h("summary", {class: "button", id: "map-filter"}, icon("filter", 18), S.off.size ? `Shown: ${plural(present.filter(([k]) => !S.off.has(k)).length, "kind")}` : "All kinds"), h("div", {class: "menubox"}, h("fieldset", null, h("legend", {class: "offscreen"}, "Kinds of devices that are shown"),
      present.map(([k, t]) => h("label", {class: "pickone"}, h("input", {type: "checkbox", id: "map-kind-" + k, checked: !S.off.has(k), onchange: ev => { if (ev.target.checked) S.off.delete(k); else S.off.add(k); store("map-off", [...S.off].join(",")); draw(); bar(); }}), icon(PICTURE[k], 18), h("span", null, t), h("span", {class: "dim"}, count(k))))), S.off.size ? button("Show all kinds", null, () => { S.off.clear(); store("map-off", ""); draw(); bar(); }) : null));
    filter.addEventListener("keydown", ev => { if (ev.key === "Escape") { filter.open = false; filter.querySelector("summary").focus(); } });
    const act = f => async () => { more.toggle(false); error.textContent = ""; try { await f(); } catch (e) { error.textContent = e.message; } }, title = () => `Network map, ${when(d.now)}`, name = () => "network-map-" + new Date(d.now * 1000).toISOString().slice(0, 10), pictured = f => act(async () => { if (!view) throw new Error("There is nothing on the map to save."); if (S.listed) { S.listed = false; both(); } await f(); });
    more.list.replaceChildren(h("div", {class: "links"}, [
      d.may && button("Add a connection", "plus", act(() => addConnection(d, picked && picked.node, () => look(true)))), d.may && button("Add something else", "cube", act(() => addThing(d, null, () => look(true)))),
      button("Arrange automatically", "again", act(() => d.arranged === "own" ? ask("Arrange everything automatically?", "Where you moved things to is forgotten. What others see does not change.", "Arrange", async () => { waiting = {}; await api("/api/map/layout", {body: {group: S.group}}); await look(true); view.fit(); }) : view.fit())),
      d.may && button("Save this arrangement for everybody", "people", act(() => ask("Use your arrangement for everybody?", "Everybody who has not moved anything sees it like this. It replaces the arrangement that was there before.", "Save for everybody", async () => { await keep(); await api("/api/map/layout", {body: {group: S.group, places: d.places, shared: true}}); await look(true); say("Saved for everybody"); }))),
      button("Save as a picture (PNG)", "download", pictured(() => view.asPng(title(), name()))), button("Save as a drawing (SVG)", "download", pictured(() => view.asSvg(title(), name()))), button("Print", "print", pictured(() => { const undo = view.print(); addEventListener("afterprint", undo, {once: true}); print(); }))].filter(Boolean)));
    tools.replaceChildren(find, field("map-group", "Group by", d.groups.map(([k, t]) => [k, k ? "By " + t.toLowerCase() : t]), S.group, setGroup), S.plain ? "" : field("map-words", "On the lines", WORDS, S.words, w => { S.words = w; store("map-words", w); draw(); }),
      d.incidents.length ? field("map-incident", "Affected by", [["", "Highlight an incident"], ...d.incidents.map(c => [String(c.id), c.title])], S.incident, v => { S.incident = v; lightUp(); const c = d.incidents.find(x => String(x.id) === v); if (c) say(c.nodes.length ? `${plural(c.nodes.length, "part")} of the map affected` : "Nothing on the map belongs to this incident"); }) : "",
      filter, d.nodes.some(inner) ? h("button", {type: "button", id: "map-guests", "aria-pressed": S.guests, title: "Virtual machines, containers and datastores", onclick: () => { S.guests = !S.guests; store("map-guests", S.guests ? "1" : "0"); bar(); if (S.listed) both(); else draw(true); }}, icon("app", 18), `Guests (${d.nodes.filter(inner).length})`) : "", h("button", {type: "button", id: "map-plain", "aria-pressed": S.plain, onclick: () => { S.plain = !S.plain; store("map-plain", S.plain ? "1" : "0"); if (S.plain) S.words = ""; else S.words = stored("map-words") || ""; bar(); legend(); if (S.listed) both(); else draw(); panel(); }}, icon("heart", 18), "Plain English"),
      h("button", {type: "button", id: "map-listed", "aria-pressed": S.listed, onclick: () => { S.listed = !S.listed; both(); }}, icon("details", 18), "As a list"), more.wrap);
    if (active && active !== "map-find" && document.activeElement === document.body) { const e = document.getElementById(active); if (e) e.focus(); }
  }
  const zoomer = h("div", {class: "zoomer", role: "group", "aria-label": "Zoom"}, [["Zoom in", "plus", () => view && view.zoom(1.3)], ["Zoom out", "minus", () => view && view.zoom(1 / 1.3)], ["Show everything", "full", () => view && view.fit()]].map(([t, i, f]) => h("button", {type: "button", class: "square", "aria-label": t, title: t, onclick: f}, icon(i, 20))));
  stage.append(zoomer);
  function legend() {
    const line = (b, t, x) => h("li", null, h("span", {class: "mapline b-" + b, "aria-hidden": "true"}), h("span", null, h("b", null, t), " ", x)), used = new Set(d.edges.map(e => e.basis));
    const lone = d.loose ? h("p", null, S.plain ? `${plural(d.loose, "device")} ${d.loose === 1 ? "has" : "have"} no line, because nothing says how ${d.loose === 1 ? "it is" : "they are"} connected.` : `The connection of ${plural(d.loose, "device")} is not known. ` + (d.sources.snmp ? "A switch that is read with SNMP shows what is plugged in to it." : "NetMedic learns connections from switches that it reads with SNMP, from NetBox, and from what administrators enter here.")) : null;
    key.replaceChildren(h("summary", null, "What the lines mean"), h("ul", {class: "bases"}, d.bases.filter(b => used.has(b[0])).map(b => line(...b))), ...[lone, !S.plain && can("settings") && !d.sources.snmp && !d.sources.netbox ? linkButton("Connect switches or NetBox", "settings", "#/settings/connections") : null].filter(Boolean));
    if (!d.edges.length) key.open = true;
  }
  state.leave = () => { gone = true; clearTimeout(timer); if (Object.keys(waiting).length) keep(); document.removeEventListener("visibilitychange", back); if (view) view.end(); };
  await look(true);
}
