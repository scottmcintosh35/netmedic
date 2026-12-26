// The frame around every page: signing in, the header, the menu and the address of each page.
import {$, advanced, api, can, h, say, state} from "/api.js";
import {drawTools, filesPage, loadTools, runPage, runsPage, toolsPage} from "/advanced.js";
import {changesPage} from "/changes.js";
import {homePage} from "/dashboard.js";
import {closeTip, helpPage} from "/help.js";
import {icon} from "/icons.js";
import {healthPage, monitorPage} from "/monitor.js";
import {reportPage} from "/reports.js";
import {jobPage} from "/results.js";
import {settingsPage} from "/settings.js";
import {solvePage} from "/simple.js";

const dark = matchMedia("(prefers-color-scheme: dark)");
const stored = k => { try { return localStorage.getItem(k); } catch { return null; } }, store = (k, v) => { try { localStorage.setItem(k, v); } catch { /* private window */ } };
export const preferences = {
  theme: () => stored("theme") || (state.me ? state.me.settings.theme : "system"),
  setTheme(t) { store("theme", t); preferences.apply(); },
  mode(m) { store("mode", m); state.mode = m; frame(); route(); },
  apply() {
    const t = preferences.theme(), shown = t === "system" ? dark.matches ? "dark" : "light" : t;
    document.documentElement.dataset.theme = shown;
    $("theme").replaceChildren(icon(shown === "dark" ? "sun" : "moon", 20));
    $("theme").setAttribute("aria-label", shown === "dark" ? "Use the light theme" : "Use the dark theme"); $("theme").title = $("theme").getAttribute("aria-label");
    if (state.me) state.mode = can("tools") ? stored("mode") || state.me.settings.mode : "simple";
  },
};
dark.addEventListener("change", preferences.apply);
$("theme").addEventListener("click", () => preferences.setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark"));

// --- signing in ---------------------------------------------------------------------------------------
async function showLogin(expired) {
  state.leave(); state.leave = () => {}; closeTip(); state.me = null;
  $("shell").hidden = true; $("login").hidden = false; $("main").replaceChildren(); $("password").value = "";
  $("login-error").textContent = expired ? "Your session has ended. Sign in again to continue where you were." : "";
  document.title = "Sign in - NetMedic";
  try { $("name-field").hidden = !(await api("/api/session")).accounts; } catch (e) { $("login-error").textContent = e.message; }
  ($("name-field").hidden || $("name").value ? $("password") : $("name")).focus();
}
state.expired = () => { if ($("login").hidden) showLogin(true); };
$("login").addEventListener("submit", async ev => {
  ev.preventDefault();
  const b = $("login").querySelector("button");
  b.disabled = true; $("login-error").textContent = "";
  try { await api("/api/login", {body: {password: $("password").value, ...($("name-field").hidden ? {} : {name: $("name").value})}}); await start(); }
  catch (e) { $("login-error").textContent = e.message; $("password").select(); }
  b.disabled = false;
});
for (const b of [$("logout"), $("side-logout")]) b.addEventListener("click", async () => { try { await api("/api/logout", {method: "POST"}); } catch { /* the cookie is useless then as well */ } history.replaceState(null, "", "#/"); showLogin(); });

// --- header and menu -----------------------------------------------------------------------------------
$("logout").prepend(icon("user", 18)); $("side-logout").prepend(icon("user", 20)); $("open-settings").prepend(icon("settings", 18)); $("menu").append(icon("menu", 22));
$("menu").addEventListener("click", () => toggleMenu(!$("side").classList.contains("open")));
function toggleMenu(open) { $("side").classList.toggle("open", open); $("menu").setAttribute("aria-expanded", open); $("menu").replaceChildren(icon(open ? "close" : "menu", 22)); if (open) { const a = $("side").querySelector("a, input"); if (a) a.focus(); } }
addEventListener("keydown", ev => { if (ev.key === "Escape" && $("side").classList.contains("open")) { toggleMenu(false); $("menu").focus(); } });
$("skip").addEventListener("click", ev => { ev.preventDefault(); $("main").focus(); });
$("search").addEventListener("input", drawTools);
$("search").addEventListener("keydown", ev => { if (ev.key === "Enter") { const a = $("toolnav").querySelector("a[data-tool]"); if (a) location.hash = a.getAttribute("href"); } });
for (const b of document.querySelectorAll("#mode button")) b.addEventListener("click", () => { if (b.dataset.mode !== state.mode) { preferences.mode(b.dataset.mode); say(b.dataset.mode === "simple" ? "Simple mode" : "Advanced mode"); } });
function frame() {
  const me = state.me;
  $("host").textContent = me.host; $("host").title = "The server that runs the tests"; $("version").textContent = "Version " + me.version; $("side-host").textContent = `${me.host}, version ${me.version}`;
  $("mode").hidden = !can("tools"); $("logout").title = `Signed in as ${me.name}`;
  for (const b of document.querySelectorAll("#mode button")) b.setAttribute("aria-pressed", b.dataset.mode === state.mode);
  $("shell").dataset.mode = advanced() ? "advanced" : "simple"; $("tools").hidden = !advanced();
}
function drawMenu(page) {
  const links = advanced() ? [["", "Home", "home"], ["solve", "Guided tests", "heart"], ["monitor", "Monitoring", "pulse"], ["changes", "What Changed?", "compare"], ["runs", "Runs", "history"], ["files", "Files and snapshots", "folder"], ["tools", "All tools explained", "tools"], ["help", "Help", "help"], ["settings", "Settings", "settings"]]
    : [["", "Home", "home"], ["monitor", "Monitoring", "pulse"], ["runs", can("all runs") ? "Runs" : "My tests", "history"], ["help", "Help", "help"], ["settings", "Settings", "settings"]];
  $("nav").replaceChildren(...links.map(([p, text, pic]) => h("a", {href: "#/" + p, class: p === "settings" ? "onlysmall" : null, "aria-current": page === p || p === "monitor" && (page === "health" || page === "changes" && !advanced()) ? "page" : null}, icon(pic, 20), h("span", null, text))));
  drawTools();
}

// --- pages ------------------------------------------------------------------------------------------------
const PAGES = {"": ["Home", homePage], solve: ["Guided tests", solvePage], job: ["Result", jobPage], report: ["Report", reportPage], runs: ["Runs", runsPage], help: ["Help", helpPage], settings: ["Settings", settingsPage], monitor: ["Monitoring", monitorPage], changes: ["What Changed?", changesPage], health: ["Health report", healthPage],
  tools: ["All tools", toolsPage, "tools"], run: ["Tool", runPage, "tools"], files: ["Files", filesPage, "files"]};
let first = true;
function route() {
  state.leave(); state.leave = () => {}; closeTip();
  const [path, query] = (location.hash.slice(2) || "").split("?"), [page, id] = path.split("/"), main = $("main");
  if (!(page in PAGES)) { history.replaceState(null, "", "#/"); return route(); }
  const [title, show, need] = PAGES[page];
  toggleMenu(false); drawMenu(page);
  // Each page gets an element of its own, so that a slow answer for the page before cannot write into this one.
  const box = h("div", {class: "page", "data-page": page || "home"});
  main.replaceChildren(box); scrollTo(0, 0);
  document.title = (page === "run" ? id : title) + " - NetMedic";
  if (need && !can(need)) box.append(h("h1", null, "Your account may not open this page"), h("p", null, h("a", {href: "#/"}, "Return Home")));
  else Promise.resolve(show(box, id, new URLSearchParams(query || ""))).catch(e => { if (e.status !== 401) box.append(h("p", {class: "error", role: "alert"}, e.message)); });
  if (!first && !box.contains(document.activeElement)) main.focus({preventScroll: true});
  first = false;
}
addEventListener("hashchange", () => { if (!$("shell").hidden) route(); });
async function start() {
  const me = await api("/api/session");
  if (!me.role) return showLogin();
  state.me = me; state.glossary = null; preferences.apply();
  if (can("tools")) await loadTools(); else state.favorites = [];
  $("login").hidden = true; $("shell").hidden = false; $("password").value = "";
  frame(); route();
}
preferences.apply();
start().catch(e => { showLogin().then(() => { $("login-error").textContent = e.message; }); });
