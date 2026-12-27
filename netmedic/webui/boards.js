// The dashboards: choosing one, looking at it, and what can be done with it. boardedit.js changes one.
import {api, button, can, choose, empty, errorLine, failure, h, linkButton, loading, plural, say, state, when} from "/api.js";
import {boardGrid, freshness} from "/boardgrid.js";
import {editBoard} from "/boardedit.js";
import {icon} from "/icons.js";
import {titled} from "/frame.js";

let known = null;                                    // the answer of /api/boards, for the time that one page is open
export const listing = async again => { if (!known || again) known = await api("/api/boards"); return known; };
export const kindsOf = d => Object.fromEntries(d.catalog.kinds.map(k => [k.id, k]));
let choices = null;
export const filterChoices = async again => { if (!choices || again) choices = await api("/api/boards/choices"); return choices; };

/** A box above the page. The rest of the page rests until it is closed. */
export function dialog(title, content, props = {}) {
  const close = () => { d.close(); }, away = () => { if (d.open) close(); }, d = h("dialog", {class: "dialog " + (props.class || ""), "aria-label": title}, h("header", {class: "row spread nowrap"}, h("h2", {class: "big"}, title), h("button", {type: "button", class: "quiet square", "aria-label": "Close", onclick: () => close()}, icon("close", 20))), content);
  const back = document.activeElement;
  d.addEventListener("close", () => { d.remove(); removeEventListener("hashchange", away); if (back && back.isConnected) back.focus(); if (props.closed) props.closed(); });
  d.addEventListener("click", ev => { if (ev.target === d) { const r = d.getBoundingClientRect(); if (ev.clientX < r.left || ev.clientX > r.right || ev.clientY < r.top || ev.clientY > r.bottom) close(); } });
  document.body.append(d); d.showModal();
  addEventListener("hashchange", away);
  return {close, element: d};
}

/** Dashboards and wallboards belong together. */
export const boardTabs = here => can("wallboards") ? h("nav", {class: "tabs", "aria-label": "Dashboards"}, [["boards", "Dashboards"], ["walls", "Wallboards"]].map(([k, t]) => h("a", {href: "#/" + k, "aria-current": k === here ? "page" : null}, t))) : "";

export async function boardsPage(main, id, query) {
  if (id) return boardPage(main, id, query);
  main.append(boardTabs("boards"), h("div", {class: "pagehead"}, h("h1", null, "Dashboards"), h("p", {class: "dim"}, "Put together what you want to see at a glance. A dashboard shows what NetMedic has measured already; opening it starts no test.")));
  const box = h("div", {class: "stack"}, loading()), error = errorLine();
  main.append(error, box);
  const draw = d => { known = d; state.me.board = d.default; box.replaceChildren(...gallery(d, error, draw)); };
  try { draw(await listing(true)); } catch (e) { box.replaceChildren(failure(e, () => { main.replaceChildren(); boardsPage(main); })); }
}
function gallery(d, error, draw) {
  const act = (path, body) => async () => { error.textContent = ""; try { draw(await api(path, {body})); } catch (e) { error.textContent = e.message; error.scrollIntoView({block: "center"}); } };
  const make = body => async () => { error.textContent = ""; try { const b = await api("/api/boards", {body}); known = null; location.hash = `#/boards/${b.id}?edit=1`; } catch (e) { error.textContent = e.message; } };
  const file = h("input", {type: "file", accept: ".json,application/json", class: "offscreen", tabIndex: -1, "aria-hidden": "true", onchange: async () => {
    error.textContent = "";
    try { let text; try { text = JSON.parse(await file.files[0].text()); } catch { throw new Error("This file is not a dashboard of NetMedic."); } const b = await api("/api/boards/import", {body: {file: text}}); known = null; if (b.lost.length) state.boardNote = `This version of NetMedic does not know ${plural(b.lost.length, "widget")} of the file: ${b.lost.join(", ")}.`; location.hash = "#/boards/" + b.id; }
    catch (e) { error.textContent = e.message; } file.value = "";
  }});
  const star = key => { const on = d.default === String(key); return h("button", {type: "button", class: "quiet" + (on ? " chosen" : ""), "aria-pressed": on, onclick: act("/api/boards/default", {id: on ? "" : String(key)})}, icon("home", 17), h("span", null, on ? "Opens first" : "Open first")); };
  const card = (b, pic, text, ...more) => h("article", {class: "panel boardcard"}, h("h3", null, icon(pic, 22), h("a", {href: "#/boards/" + b.id}, b.name)), h("p", {class: "dim small"}, text), h("div", {class: "row small"}, more));
  const said = b => [b.locked && "locked", b.asked && "waiting for approval", "changed " + when(b.changed, true)].filter(Boolean).join(", ");
  return [
    h("section", {class: "stack"}, h("div", {class: "row spread"}, h("h2", {class: "big"}, "Your dashboards"), h("div", {class: "row"}, button("Import a file", "upload", () => file.click()), file, button("New dashboard", "plus", make({}), {class: "primary"}))),
      d.boards.length ? h("div", {class: "boardcards"}, d.boards.map(b => card(b, "board", said(b)[0].toUpperCase() + said(b).slice(1), star(b.id), h("a", {class: "button quiet", href: `#/boards/${b.id}?edit=1`}, icon("pencil", 17), "Change")))) : h("div", {class: "panel"}, empty("board", "You have no dashboard of your own yet", "Start with an empty one, or open one of the templates below and make it yours."))),
    d.asked.length ? h("section", {class: "stack"}, h("h2", {class: "big"}, "Waiting for your approval"), h("div", {class: "boardcards"}, d.asked.map(b => card(b, "people", `Offered by ${b.owner || "somebody"}, for ${b.audience === "everybody" ? "everybody" : "people who see technical details"}`, linkButton("Look at it", "arrow", "#/boards/" + b.id), button("Share it", "healthy", act(`/api/boards/${b.id}/share`, {on: true, audience: b.audience})), button("Decline", "close", act(`/api/boards/${b.id}/share`, {on: false})))))) : null,
    d.shared.length ? h("section", {class: "stack"}, h("h2", {class: "big"}, "Shared with you"), h("div", {class: "boardcards"}, d.shared.map(b => card(b, "people", b.audience === "everybody" ? "Shared with everybody" : "Shared with people who see technical details", star(b.id))))) : null,
    h("section", {class: "stack"}, h("div", {class: "sectionhead"}, h("h2", {class: "big"}, "Templates"), h("p", {class: "dim"}, "Ready to use. Make one yours to change it.")), h("div", {class: "boardcards"}, d.plans.map(p => card(p, p.icon, p.text, star(p.id), button("Make it mine", "copy", make({plan: p.id}), {class: "quiet"}))))),
  ].filter(Boolean);
}

const LABELS = {site: "NetMedic location", place: "Place", department: "Department", device: "Device", group: "Device group", service: "Service", severity: "Severity", range: "Time range"};
/** The choices for one filter, or nothing if there is nothing to choose from. */
export function filterField(key, now, catalog, lists, id, none) {
  const rows = {site: lists.sites, place: lists.places.map(x => [x, x]), department: lists.departments.map(x => [x, x]), device: lists.devices, group: catalog.groups, service: lists.services, severity: catalog.severities, range: catalog.ranges}[key];
  if (key === "site" ? rows.length < 2 && now === undefined : !rows.length && now === undefined) return null;
  const all = {range: "As in each widget", severity: "Everything"}[key] || "All", known = rows.some(([v]) => v === now), [e, field] = choose(id, LABELS[key], [["", none || all], ...(now !== undefined && !known ? [[now, "No longer there"]] : []), ...rows], now ?? "");
  e.value = now ?? "";
  return {key, element: e, field, value: () => e.value === "" ? undefined : key === "site" || key === "device" ? Number(e.value) : e.value};
}
const fromQuery = q => Object.fromEntries(Object.keys(LABELS).filter(k => q.get(k)).map(k => [k, k === "site" || k === "device" ? Number(q.get(k)) : q.get(k)]));

/** One dashboard. home: it stands in for the start page. */
export async function boardPage(main, id, query, home) {
  const wait = loading(); main.append(wait);
  let b, d;
  try { [b, d] = await Promise.all([api("/api/boards/" + encodeURIComponent(id)), listing()]); }
  catch (e) { if (e.status === 401) return; wait.remove(); return main.append(h("h1", null, "Dashboard"), h("div", {class: "panel"}, e.offline ? failure(e, () => { main.replaceChildren(); boardPage(main, id, query, home); }) : empty("board", "This dashboard is not there", e.message, linkButton("All dashboards", "board", "#/boards")))); }
  wait.remove(); main.classList.add("full"); titled(b.name);
  if (query.get("edit") && b.may && !b.locked) return editBoard(main, b, d);
  const kinds = kindsOf(d), error = errorLine(), fresh = h("p", {class: "freshness", role: "status"}), used = [...new Set(b.data.widgets.flatMap(w => kinds[w.kind] ? kinds[w.kind].filters : []))].filter(k => k !== "device" && k !== "service");
  const filter = {...b.data.filter, ...fromQuery(query)}, note = state.boardNote; state.boardNote = "";
  const grid = boardGrid({widgets: b.data.widgets, kinds, filter, every: b.data.refresh, ask: body => api("/api/widgets", {body}), told: x => { fresh.classList.toggle("late", !!x.error); fresh.replaceChildren(...freshness(x)); }});
  const row = h("div", {class: "filterrow", hidden: true}), count = () => Object.keys(filter).length;
  const more = button("Filter", "status", async () => { row.hidden = !row.hidden; more.setAttribute("aria-expanded", !row.hidden); if (!row.hidden) await fields(); }, {"aria-expanded": false});
  const badgeOf = () => { more.querySelector("span").textContent = count() ? `Filter (${count()})` : "Filter"; };
  async function fields() {
    if (row.childElementCount) return;
    try {
      const lists = await filterChoices(), made = used.map(k => filterField(k, filter[k], d.catalog, lists, "f-" + k)).filter(Boolean);
      for (const f of made) f.element.addEventListener("change", () => { const v = f.value(); if (v === undefined) delete filter[f.key]; else filter[f.key] = v; badgeOf(); const q = new URLSearchParams(Object.entries(filter)).toString(); history.replaceState(null, "", location.hash.split("?")[0] + (q ? "?" + q : "")); grid.narrow(filter); });
      row.replaceChildren(...made.map(f => f.field), h("p", {class: "dim small wide"}, "The filter applies to every widget that knows it. A filter that a widget has of its own comes first."));
    } catch (e) { row.replaceChildren(h("p", {class: "error"}, e.message)); }
  }
  badgeOf(); if (count()) { row.hidden = false; more.setAttribute("aria-expanded", true); fields(); }
  main.append(h("div", {class: "boardhead"}, h("div", null, h("h1", null, b.name), fresh), h("div", {class: "row"},
      used.length ? more : null, h("button", {type: "button", class: "square", title: "Refresh now", "aria-label": "Refresh now", onclick: () => grid.load()}, icon("again", 19)),
      b.plan ? button("Make it mine", "copy", async () => { try { const x = await api("/api/boards", {body: {plan: b.id}}); known = null; location.hash = `#/boards/${x.id}?edit=1`; } catch (e) { error.textContent = e.message; } }) : b.may && !b.locked ? linkButton("Change", "pencil", `#/boards/${b.id}?edit=1`) : null, menu(main, b, d, error))),
    ...[row, error, note && h("p", {class: "hint"}, note), b.locked && !b.plan && h("p", {class: "dim small row nowrap start"}, icon("lock", 16), "Locked: it cannot be changed by accident."), b.hidden ? h("p", {class: "dim small"}, `${plural(b.hidden, "widget")} ${b.hidden === 1 ? "is" : "are"} left out, because your account does not show ${b.hidden === 1 ? "it" : "them"}.`) : null,
      b.data.widgets.length ? grid.box : h("div", {class: "panel"}, empty("board", "This dashboard is empty", "Add the first widget.", b.may && !b.locked ? linkButton("Add widgets", "plus", `#/boards/${b.id}?edit=1`) : null))].filter(Boolean));
  if (b.data.widgets.length) grid.start();
  state.leave = () => grid.stop();
}

/** A button with three dots that opens a list of further actions. Returns {wrap, list, toggle}: what goes on the page, where the actions go, and what opens and closes it. */
export function dropdown(label) {
  const list = h("div", {class: "menubox boardmenu", hidden: true}), opener = h("button", {type: "button", class: "square", "aria-expanded": false, "aria-label": label, title: "More", onclick: () => toggle(list.hidden)}, icon("more", 20)), wrap = h("div", {class: "menuwrap"}, opener, list);
  const outside = ev => { if (!wrap.contains(ev.target)) toggle(false); }, toggle = on => { list.hidden = !on; opener.setAttribute("aria-expanded", on); if (on) { addEventListener("click", outside, true); const a = list.querySelector("button, a"); if (a) a.focus(); } else removeEventListener("click", outside, true); };
  wrap.addEventListener("keydown", ev => { if (ev.key === "Escape" && !list.hidden) { ev.stopPropagation(); toggle(false); opener.focus(); } });
  return {wrap, list, toggle};
}
/** Everything else that can be done with a dashboard. */
function menu(main, b, d, error) {
  const {wrap, list, toggle} = dropdown("More for this dashboard"), key = String(b.id), first = d.default === key;
  const again = () => { known = null; main.replaceChildren(); boardPage(main, b.id, new URLSearchParams(location.hash.split("?")[1] || "")); }, act = f => async () => { toggle(false); error.textContent = ""; try { await f(); } catch (e) { error.textContent = e.message; } };
  const post = (what, body) => api(`/api/boards/${b.id}/${what}`, {body});
  list.append(h("div", {class: "links"}, [
    button(first ? "Do not open it first" : "Open it first", "home", act(async () => { known = null; await api("/api/boards/default", {body: {id: first ? "" : key}}); state.me.board = first ? "" : key; say(first ? "Home opens first again" : "This dashboard opens first now"); again(); })),
    button("Full screen", "full", act(() => fullScreen(main))),
    !b.plan && button("Copy it", "copy", act(async () => { const x = await api("/api/boards", {body: {copy: b.id}}); known = null; location.hash = `#/boards/${x.id}?edit=1`; })),
    h("a", {class: "button", href: `/api/boards/${b.id}/export`, download: "", onclick: () => toggle(false)}, icon("download", 18), "Save as a file"),
    b.may && button(b.locked ? "Unlock it" : "Lock it", b.locked ? "unlock" : "lock", act(async () => { await post("lock", {on: !b.locked}); again(); })),
    b.may && !b.locked && b.mine && button(b.asked ? "Sharing: waiting for approval" : "Share it", "people", act(async () => shareBox(b, d, again))),
    b.may && !b.locked && button("Reset it", "back", act(async () => ask("Reset this dashboard?", "It goes back to how it was when it was made. What was changed since then is lost.", "Reset it", async () => { await post("reset"); again(); }))),
    b.may && !b.locked && button("Delete it", "trash", act(async () => ask("Delete this dashboard?", b.shared ? "Nobody will see this shared dashboard any more. This cannot be undone." : "This cannot be undone. Save it as a file first if you may need it again.", "Delete it", async () => { await api("/api/boards/" + b.id, {method: "DELETE"}); if (state.me.board === key) state.me.board = ""; known = null; location.hash = "#/boards"; })), {class: "danger"})]));
  return wrap;
}
export function ask(title, text, sure, action) {
  const error = errorLine(), box = dialog(title, [h("p", null, text), error, h("div", {class: "row"}, button(sure, null, async ev => { ev.currentTarget.disabled = true; try { await action(); box.close(); } catch (e) { error.textContent = e.message; } }, {class: "danger"}), button("Keep it", null, () => box.close()))]);
}
function shareBox(b, d, again) {
  const [who, field] = choose("share-who", "Who may see it", d.audiences, b.audience, "Everybody sees only what the own account shows, also in a shared dashboard."), error = errorLine();
  const send = on => async () => { try { await api(`/api/boards/${b.id}/share`, {body: {on, audience: who.value}}); box.close(); again(); } catch (e) { error.textContent = e.message; } };
  const box = dialog("Share this dashboard", [h("p", null, d.may_share ? "A copy of it is shared as it is now. You can go on changing yours; share it again to renew the copy." : b.asked ? "Somebody who may share dashboards has to approve it. Until then only you and they see it." : "Somebody who may share dashboards has to approve it first. After that a copy of it is there for others."), field, error,
    h("div", {class: "row"}, button(d.may_share ? "Share it" : b.asked ? "Ask again" : "Ask for approval", "people", send(true), {class: "primary"}), b.asked && button("Withdraw", null, send(false)))]);
}
function fullScreen(main) { document.documentElement.requestFullscreen().then(() => { document.documentElement.classList.add("fullscreen"); document.addEventListener("fullscreenchange", function off() { if (!document.fullscreenElement) { document.documentElement.classList.remove("fullscreen"); document.removeEventListener("fullscreenchange", off); } }); }, () => {}); }
