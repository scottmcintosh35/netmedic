// The frame around every page: what the browser remembers, the menu at the side, the line that says where you are, the menu of the account, and the name and logo of the organization.
import {$, advanced, can, h, linked, say, state} from "/api.js";
import {icon} from "/icons.js";
import {contactLines} from "/widgets.js";

const dark = matchMedia("(prefers-color-scheme: dark)"), wide = matchMedia("(min-width: 1200px)"), root = document.documentElement;
export const stored = k => { try { return localStorage.getItem(k); } catch { return null; } };
export const store = (k, v) => { try { localStorage.setItem(k, v); } catch { /* private window */ } };
export const MODES = [["simple", "Simple", "Choose a problem, get a plain answer"], ["technician", "Technician", "Devices, incidents, tickets and guided tests; details when you want them"], ["advanced", "Advanced", "All tools and technical details"]];
let changed = () => {};                              // what the page does when the interface changes
export const preferences = {
  theme: () => stored("theme") || (state.me ? state.me.settings.theme : "system"),
  setTheme(t) { store("theme", t); preferences.apply(); },
  mode(m) { store("mode", m); state.mode = m; frame(); changed(); },
  apply() {
    const t = preferences.theme(), shown = t === "system" ? dark.matches ? "dark" : "light" : t, other = shown === "dark" ? "Use the light theme" : "Use the dark theme";
    root.dataset.theme = shown;
    $("theme").replaceChildren(icon(shown === "dark" ? "sun" : "moon", 20)); $("theme").setAttribute("aria-label", other); $("theme").title = other;
    for (const b of document.querySelectorAll("#theme-choice button")) b.setAttribute("aria-pressed", b.dataset.themeChoice === t);
    if (state.me) state.mode = can("tools") ? stored("mode") || state.me.settings.mode : "simple";
    logos();
  },
};
export const onChange = f => { changed = f; };
dark.addEventListener("change", preferences.apply);
$("theme").addEventListener("click", () => preferences.setTheme(root.dataset.theme === "dark" ? "light" : "dark"));
for (const b of document.querySelectorAll("#theme-choice button")) b.addEventListener("click", () => preferences.setTheme(b.dataset.themeChoice));
for (const b of document.querySelectorAll("#mode button")) b.addEventListener("click", () => { if (b.dataset.mode !== state.mode) { preferences.mode(b.dataset.mode); say(MODES.find(m => m[0] === b.dataset.mode)[1] + " mode"); } });

// --- the name and logo of the organization -----------------------------------------------------------------
export const appName = () => (state.brand && state.brand.name) || "NetMedic";
export const titled = text => { document.title = text ? text + " - " + appName() : appName(); };
function logos() {
  const b = state.brand, own = b && b.logo[root.dataset.theme];
  for (const e of document.querySelectorAll("img[data-logo]")) { const src = own || "/icon.svg"; if (e.getAttribute("src") !== src) e.src = src; e.classList.toggle("own", !!own); }
}
export function applyBrand(brand) {
  if (brand !== undefined) state.brand = brand;
  const b = state.brand, sheet = $("brand-css"), mark = "/brand.css?" + (b && b.colors ? encodeURIComponent(b.colors.light.accent + b.colors.dark.accent) : "");
  for (const e of document.querySelectorAll("[data-app]")) e.textContent = appName();
  $("welcome").textContent = (b && b.welcome) || "Network troubleshooting in plain English"; $("welcome").classList.add("pre");
  if (sheet.getAttribute("href") !== mark) sheet.setAttribute("href", mark);
  $("favicon").href = (b && b.favicon) || "/icon.svg"; if (b && b.favicon) $("favicon").removeAttribute("type"); else $("favicon").type = "image/svg+xml";
  const lines = contactLines(b && b.contact); $("login-support").replaceChildren(...(lines.length ? [h("b", null, b.organization ? `IT support of ${b.organization}` : "IT support"), ...lines] : []));
  logos();
}

// --- the menu at the side -------------------------------------------------------------------------------------
$("menu").append(icon("menu", 22)); $("collapse").prepend(icon("sidebar", 20)); $("find").prepend(icon("search", 18));
$("open-settings").prepend(icon("settings", 18)); $("open-help").prepend(icon("help", 18)); $("open-about").prepend(icon("info", 18)); $("logout").prepend(icon("leave", 18));
export function toggleMenu(open) {
  $("side").classList.toggle("open", open); $("veil").hidden = !open; $("menu").setAttribute("aria-expanded", open); $("menu").replaceChildren(icon(open ? "close" : "menu", 22));
  if (open) { const a = $("nav").querySelector("a"); if (a) a.focus(); }
}
$("menu").addEventListener("click", () => toggleMenu(!$("side").classList.contains("open")));
$("veil").addEventListener("click", () => toggleMenu(false));
addEventListener("keydown", ev => { if (ev.key === "Escape" && $("side").classList.contains("open")) { toggleMenu(false); $("menu").focus(); } });
function narrow(on) {
  $("shell").classList.toggle("narrow", on); $("collapse").setAttribute("aria-pressed", on);
  const text = on ? "Show the names in the menu" : "Collapse the menu"; $("collapse").querySelector("span").textContent = text; $("collapse").title = on ? text : "";
  for (const a of $("nav").querySelectorAll("a")) a.title = on ? a.textContent : "";
}
$("collapse").addEventListener("click", () => { const on = !$("shell").classList.contains("narrow"); store("menu", on ? "narrow" : "wide"); narrow(on); });

/** The pages in the menu: [heading, [address, name, icon]...]. What somebody may not open is not in it; the server refuses it in any case. */
function pages() {
  const me = state.me, live = me.settings.terminal && ["terminal", "Live Terminal", "tools"];
  if (!me.here) return [["", ["sites", "Locations", "destination"], can("incidents") && ["outages", "Outages", "attention"], ["incidents", "Incidents", "pulse"], ["calendar", "Calendar", "calendar"], ["reports", "Reports", "report"], ["boards", "Dashboards", "board"], me.status && ["status", "Service status", "healthy"]], ["More", ["help", "Help", "help"], ["settings", "Settings", "settings"]]];
  const tech = state.mode === "technician" && can("tools"), full = advanced(), locations = (me.locations || can("sites")) && ["sites", "Locations", "destination"], devices = can("devices") && ["devices", "Devices", "server"], map = devices && ["map", "Network map", "map"], tickets = linked("desk") && can("technical details") && ["tickets", "Tickets", "mail"];
  const virtual = can("devices") && ((me.links || []).some(x => /^p[vb][es]-/.test(x)) || can("connections")) && ["virtual", "Virtualization", "app"], cloud = can("devices") && can("technical details") && ((me.links || []).includes("meraki") || can("connections")) && ["meraki", "Cisco Meraki", "wifi"];
  const security = can("technical details") && ((me.links || []).includes("wazuh") || can("connections")) && ["wazuh", "Wazuh", "shield"];
  const over = [["", "Home", "home"], ["boards", "Dashboards", "board"], me.status && ["status", "Service status", "healthy"]], watch = ["Monitoring", ["monitor", "Monitoring", "pulse"]], more = ["More", ["help", "Help", "help"], ["settings", "Settings", "settings"]];
  if (!tech && !full) return [["", ...over, ["monitor", "Monitoring", "pulse"], locations, devices, map, virtual, cloud, security, ["reports", "Reports", "report"], live, ["runs", can("all runs") ? "Runs" : "My tests", "history"]], more];
  return [["", ...over], [...watch, can("incidents") && ["outages", "Outages", "attention"], ["incidents", "Incidents", "bell"], tickets, locations, devices, map, virtual, cloud, security, ["reports", "Reports", "report"]], ["Diagnostics", live, ["solve", "Guided tests", "heart"], ["runs", "Runs", "history"], full && ["files", "Files and snapshots", "folder"], full && ["tools", "All tools explained", "tools"]], more];
}
const PARENT = {trace: "devices", health: "reports", changes: "monitor", warnings: "monitor", calendar: "monitor", traps: "monitor", logs: "monitor", traffic: "monitor", wazuh: "monitor", zabbix: "monitor", incidents: "monitor", outages: "monitor", dependencies: "outages", tickets: "monitor", netbox: "devices", glpi: "devices", setup: "settings", job: "runs", report: "runs", run: "tools", about: "help", known: "", contact: "help", start: "", walls: "boards"};
export function drawMenu(page) {
  const groups = pages().map(([head, ...links]) => [head, ...links.filter(Boolean)]).filter(g => g.length > 1), all = groups.flatMap(g => g.slice(1)).map(x => x[0]), here = all.includes(page) ? page : PARENT[page];
  $("nav").replaceChildren(...groups.flatMap(([head, ...links]) => [head && h("h2", null, head), ...links.map(([p, text, pic]) => h("a", {href: "#/" + p, "aria-current": here === p ? "page" : null}, icon(pic, 20), h("span", null, text)))]).filter(Boolean));
  narrow(stored("menu") === "narrow");
}

// --- where you are ---------------------------------------------------------------------------------------------------
let seen = null;
/** Home > Monitoring > Incidents > the name of the one. The last part is the heading of the page, as soon as there is one. */
export function trail(page, title, names, box, inner) {
  if (seen) seen.disconnect();
  const parts = [], last = h("span", {"aria-current": "page", title}, title);
  for (let p = PARENT[page]; p; p = PARENT[p]) parts.unshift([p, names[p]]);
  if (page && page !== "start" && state.me.here) parts.unshift(["", "Home"]);
  if (inner) parts.push([page, title]);
  $("trail").replaceChildren(h("ol", null, parts.map(([p, text]) => h("li", null, h("a", {href: "#/" + p}, text), icon("arrow", 14))), h("li", null, last)));
  if (!inner) return;
  last.textContent = "…";
  const look = () => { const x = box.querySelector("h1"), text = x && x.textContent.trim(); if (text && text !== last.textContent) last.textContent = last.title = text; const before = last.parentElement.previousElementSibling; if (before && text) before.hidden = text === title; };
  seen = new MutationObserver(look); seen.observe(box, {childList: true, subtree: true, characterData: true}); look();
}

// --- the menu of the account --------------------------------------------------------------------------------------------
const box = $("account"), opener = $("account-button");
export function closeAccount(focus) { if (box.hidden) return; box.hidden = true; opener.setAttribute("aria-expanded", "false"); if (focus) opener.focus(); }
opener.addEventListener("click", () => { if (!box.hidden) return closeAccount(); box.hidden = false; opener.setAttribute("aria-expanded", "true"); });
addEventListener("click", ev => { if (!$("who").contains(ev.target)) closeAccount(); });
box.addEventListener("click", ev => { if (ev.target.closest("a")) closeAccount(); });
addEventListener("keydown", ev => { if (ev.key === "Escape") closeAccount(true); });
const place = () => { if (wide.matches) { if ($("mode").parentElement !== $("top")) $("top").insertBefore($("mode"), $("theme")); } else $("mode-slot").append($("mode")); };
wide.addEventListener("change", place); place();

export function frame() {
  const me = state.me, name = me.label || me.name;
  $("side-host").replaceChildren(...[me.site_name && h("b", null, me.site_name), me.host && h("span", {class: "mono", title: "The server that runs the tests"}, me.host), h("span", null, "Version " + me.version)].filter(Boolean));
  $("mode").hidden = !can("tools"); $("who-name").textContent = name; $("who-role").textContent = me.role_text;
  opener.querySelector(".face").textContent = name.slice(0, 1).toUpperCase(); opener.querySelector(".label").textContent = name; opener.setAttribute("aria-label", "Account: " + name); opener.title = "Signed in as " + name;
  for (const b of document.querySelectorAll("#mode button")) b.setAttribute("aria-pressed", b.dataset.mode === state.mode);
  $("shell").dataset.mode = state.mode; $("tools").hidden = !advanced(); $("find").hidden = false;
}
