// The search in the header (Ctrl+K). The server finds only what this person may see; what somebody searched for stays in this browser.
import {$, ago, api, can, h, linked, queryText, say, state} from "/api.js";
import {stored, store} from "/frame.js";
import {has, icon} from "/icons.js";

const box = $("finder"), field = $("finder-text"), list = $("finder-list"), RECENT = 6, OFTEN = 6;
let turn = 0, timer = 0, at = -1, back = null;
const key = name => `${name}:${state.me ? state.me.name : ""}`;          // two people may share a browser
const read = name => { try { const x = JSON.parse(stored(key(name)) || "[]"); return Array.isArray(x) ? x : []; } catch { return []; } }, write = (name, x) => store(key(name), JSON.stringify(x));
$("finder-close").append(icon("close", 20)); document.querySelector(".finderbar").prepend(icon("search", 22));
function openFinder(text = "") {
  if (!state.me || $("shell").hidden || box.open) return;
  back = document.activeElement; field.value = text; box.showModal(); field.focus(); field.select(); look();
}
$("finder-close").addEventListener("click", () => box.close());
box.addEventListener("close", () => { turn++; clearTimeout(timer); if (back && back.isConnected) back.focus(); });
box.addEventListener("click", ev => { if (ev.target === box) box.close(); });
/** The button in the header, Ctrl+K and "/" open it. */
export function listenForSearch() {
  $("find").addEventListener("click", () => openFinder());
  addEventListener("keydown", ev => {
    if ((ev.ctrlKey || ev.metaKey) && !ev.altKey && !ev.shiftKey && ev.key.toLowerCase() === "k") { ev.preventDefault(); openFinder(); }
    else if (ev.key === "/" && !box.open && !ev.ctrlKey && !ev.metaKey && !ev.altKey && !(ev.target instanceof Element && ev.target.closest("input, textarea, select, [contenteditable]"))) { ev.preventDefault(); openFinder(); }
  });
}
const hits = () => [...list.querySelectorAll(".hit")];
function choose(n) {
  const all = hits(); at = all.length ? (n + all.length) % all.length : -1;
  all.forEach((e, i) => e.setAttribute("aria-selected", i === at));
  if (at >= 0) { field.setAttribute("aria-activedescendant", all[at].id); all[at].scrollIntoView({block: "nearest"}); } else field.removeAttribute("aria-activedescendant");
}
field.addEventListener("keydown", ev => {
  if (ev.key === "ArrowDown" || ev.key === "ArrowUp") { ev.preventDefault(); choose(at < 0 && ev.key === "ArrowUp" ? -1 : at + (ev.key === "ArrowDown" ? 1 : -1)); }
  else if (ev.key === "Enter") { ev.preventDefault(); const e = hits()[Math.max(0, at)]; if (e) e.click(); }
});
field.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(look, 160); });
/** Remember what was opened, and how often. */
function opened(r) {
  const text = field.value.trim(), often = read("often"), old = often.find(x => x.key === r.key);
  if (text.length > 1) write("searches", [text, ...read("searches").filter(x => x.toLowerCase() !== text.toLowerCase())].slice(0, RECENT));
  if (r.key) write("often", [{key: r.key, title: r.title, text: "", link: r.link, icon: r.icon, n: (old ? old.n : 0) + 1, t: Date.now()}, ...often.filter(x => x.key !== r.key)].sort((a, b) => b.n - a.n || b.t - a.t).slice(0, 30));
  box.close();
}
const PIC = {firewall: "firewall", switch: "switch", router: "gateway", access_point: "wifi", workstation: "browser", laptop: "laptop", storage: "archive", camera: "camera", ups: "battery", phone: "phone", printer: "printer", server: "server", other: "cube"};
let n = 0;
/** What can be done with it right here. Only what this account may do; the server checks it again. */
function actions(r) {
  const a = r.acts || {}, live = state.me.settings.terminal && can("solve"), away = {target: "_blank", rel: "noopener noreferrer"}, go = (text, href, more) => h("a", {href, onclick: () => opened(r), ...more}, text), all = [
    a.device && go("Open", "#/devices/" + a.device), a.glpi && go("GLPI", a.glpi, away), (a.meraki || a.at) && go("Cisco Meraki", "#/meraki/devices/" + (a.meraki || a.at.part) + (a.at && a.at.port && !a.meraki ? "?port=" + encodeURIComponent(a.at.port) : "")), (a.trace || a.device) && can("technical details") && go("Trace connection", "#/trace/" + (a.trace || a.device)),
    a.address && (live && a.device ? go("Ping", `#/terminal/${a.device}?run=ping`) : can("tools") && go("Ping", "#/run/ping?host=" + encodeURIComponent(a.address))), a.address && can("solve") && go("Diagnostics", "#/solve/app?target=" + encodeURIComponent(a.address)), a.device && go("Monitoring", `#/devices/${a.device}/performance`), a.device && live && go("Terminal", "#/terminal/" + a.device), a.device && linked("desk") && can("tickets") && go("Create ticket", "#/tickets/new" + queryText({kind: "device", ref: a.device}))].filter(Boolean);
  return all.length > 1 || all.length && !a.device ? h("div", {class: "hitactions", role: "group", "aria-label": "Actions for " + r.title}, all) : null;
}
const hit = (r, now) => { const acts = actions(r); return acts ? h("div", {class: "hitbox"}, line(r, now), acts) : line(r, now); };
const line = (r, now) => h("a", {class: "hit", href: r.link, role: "option", id: "hit-" + ++n, "aria-selected": "false", tabIndex: -1, onclick: () => opened(r)}, h("span", {class: "bubble"}, icon(PIC[r.icon] || (has(r.icon) ? r.icon : "cube"), 20)),
  h("span", null, h("b", null, r.title), (r.text || r.why) && h("small", null, [r.text, ...(r.why || []), r.time && ago(r.time, now)].filter(Boolean).join(" · "))));
function first() {
  const recent = read("searches"), often = read("often").slice(0, OFTEN);
  const forget = name => h("button", {type: "button", class: "quiet", onclick: () => { write(name, []); look(); field.focus(); }}, "Forget");
  list.replaceChildren(...[often.length && h("section", null, h("h2", null, "Opened often", forget("often")), often.map(r => hit(r))),
    recent.length && h("section", null, h("h2", null, "Searched lately", forget("searches")), recent.map(text => { const e = hit({title: text, link: "#", icon: "history"}); e.addEventListener("click", ev => { ev.preventDefault(); ev.stopImmediatePropagation(); field.value = text; look(); field.focus(); }, {capture: true}); return e; })),
    !recent.length && !often.length && h("div", {class: "emptybox"}, icon("search", 32), h("b", null, "What are you looking for?"), h("p", null, "Type a name, an address, a serial number, the number of an incident or ticket, or a word that you want explained."))].filter(Boolean));
  choose(-1); at = -1; for (const e of hits()) e.setAttribute("aria-selected", "false");
}
async function look() {
  const mine = ++turn, text = field.value.trim();
  if (text.length < 2 && !/^\d+$/.test(text)) return first();
  let d;
  try { d = await api("/api/search?q=" + encodeURIComponent(text)); } catch (e) { if (mine === turn && e.status !== 401) list.replaceChildren(h("p", {class: "error"}, e.message), h("p", null, h("button", {type: "button", onclick: look}, "Try again"))); else if (e.status === 401) box.close(); return; }
  if (mine !== turn || !box.open) return;
  const total = d.groups.reduce((a, g) => a + g.total, 0);
  list.replaceChildren(...(d.groups.length ? d.groups.map(g => h("section", {role: "group", "aria-label": g.label}, h("h2", null, `${g.label} (${g.total})`, g.all && h("a", {href: g.all, onclick: () => box.close()}, "Show all")), g.rows.map(r => hit(r, d.now))))
    : [h("div", {class: "emptybox"}, icon("search", 32), h("b", null, `Nothing found for "${text}"`), h("p", null, "Check the spelling, or use a part of the word. Only what your account may see is searched."))]));
  say(total ? total + " found" : "Nothing found"); choose(total ? 0 : -1);
}
