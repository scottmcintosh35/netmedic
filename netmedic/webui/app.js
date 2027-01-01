// The frame around every page: signing in, the header, the menu and the address of each page.
import {$, api, can, failure, h, loading, state, waiting} from "/api.js";
import {drawTools, filesPage, loadTools, runPage, runsPage, toolsPage} from "/advanced.js";
import {mustPage} from "/account.js";
import {boardPage, boardsPage} from "/boards.js";
import {calendarPage} from "/calendar.js";
import {changesPage} from "/changes.js";
import {dependPage} from "/depend.js";
import {outagesPage} from "/outages.js";
import {homePage} from "/dashboard.js";
import {addressesPage} from "/addresses.js";
import {phonesPage} from "/phones.js";
import {devicesPage} from "/devices.js";
import {glpiPage} from "/glpi.js";
import {appName, applyBrand, closeAccount, drawMenu, frame, onChange, preferences, titled, toggleMenu, trail} from "/frame.js";
import {aboutPage, closeTip, helpPage} from "/help.js";
import {incidentsPage} from "/incidents.js";
import {healthPage, monitorPage} from "/monitor.js";
import {bell, noticesPage} from "/notices.js";
import {reportPage} from "/reports.js";
import {reportsPage} from "/reporting.js";
import {contactPage, knownPage} from "/known.js";
import {jobPage} from "/results.js";
import {listenForSearch} from "/search.js";
import {settingsPage} from "/settings.js";
import {setupPage} from "/setup.js";
import {solvePage} from "/simple.js";
import {sitesPage} from "/sites.js";
import {statusPage} from "/statuspage.js";
import {logsPage} from "/logs.js";
import {trafficPage} from "/traffic.js";
import {trapsPage} from "/traps.js";
import {mapPage} from "/map.js";
import {netboxPage} from "/netbox.js";
import {ticketsPage} from "/tickets.js";
import {virtualPage} from "/virt.js";
import {merakiPage} from "/meraki.js";
import {tracePage} from "/trace.js";
import {wazuhPage} from "/wazuh.js";
import {zabbixPage} from "/zabbix.js";
import {wallsPage} from "/walls.js";
import {warningsPage} from "/warnings.js";

export {preferences};

// --- signing in ---------------------------------------------------------------------------------------
let ticket = "";                                    // the password was right, the second step is missing
const only = id => { for (const x of ["login", "second", "must", "shell"]) $(x).hidden = x !== id; };
async function showLogin(expired) {
  state.leave(); state.leave = () => {}; closeTerminals(); closeTip(); closeAccount(); bell(false); state.me = null; if ($("finder").open) $("finder").close();
  only("login"); $("main").replaceChildren(); $("password").value = ""; ticket = "";
  $("login-error").textContent = expired ? "Your session has ended. Sign in again to continue where you were." : "";
  titled("Sign in");
  try { const d = await api("/api/session"); applyBrand(d.brand); titled("Sign in"); $("name-field").hidden = !d.accounts; $("sso").hidden = !d.sso; $("sso").textContent = "Sign in with " + d.sso; } catch (e) { $("login-error").textContent = e.message; }
  ($("name-field").hidden || $("name").value ? $("password") : $("name")).focus();
}
state.expired = () => { if ($("login").hidden && $("second").hidden) showLogin(true); };
state.again = () => { if ($("must").hidden) start().catch(() => {}); };
$("login").addEventListener("submit", async ev => {
  ev.preventDefault();
  const b = $("login").querySelector("button");
  b.disabled = true; $("login-error").textContent = "";
  try {
    const d = await api("/api/login", {body: {password: $("password").value, ...($("name-field").hidden ? {} : {name: $("name").value})}});
    if (d.ticket) { ticket = d.ticket; $("password").value = ""; only("second"); recovery(false); } else await start();
  }
  catch (e) { $("login-error").textContent = e.message; $("password").select(); }
  b.disabled = false;
});
function recovery(on) {
  $("code").value = $("second-error").textContent = ""; $("code").inputMode = on ? "text" : "numeric"; $("code-label").textContent = on ? "Recovery code" : "Number from your authenticator app";
  $("recovery").textContent = on ? "Use the app instead" : "I do not have my phone"; $("recovery").dataset.on = on ? "1" : ""; $("recovery-help").hidden = !on; $("code").focus();
}
$("recovery").addEventListener("click", () => recovery(!$("recovery").dataset.on));
$("second-back").addEventListener("click", () => showLogin());
$("second").addEventListener("submit", async ev => {
  ev.preventDefault();
  const b = $("second").querySelector("button.primary");
  b.disabled = true; $("second-error").textContent = "";
  try { await api("/api/login/second", {body: {ticket, code: $("code").value}}); ticket = ""; await start(); }
  catch (e) { if (e.again) { await showLogin(); $("login-error").textContent = e.message; } else { $("second-error").textContent = e.message; $("code").select(); } }
  b.disabled = false;
});
for (const b of [$("logout"), $("must-logout")]) b.addEventListener("click", async () => { try { await api("/api/logout", {method: "POST"}); } catch { /* the cookie is useless then as well */ } history.replaceState(null, "", "#/"); showLogin(); });

$("skip").addEventListener("click", ev => { ev.preventDefault(); $("main").focus(); });
$("search").addEventListener("input", drawTools);
$("search").addEventListener("keydown", ev => { if (ev.key === "Enter") { const a = $("toolnav").querySelector("a[data-tool]"); if (a) location.hash = a.getAttribute("href"); } });
onChange(() => route());

// --- pages ------------------------------------------------------------------------------------------------
/** Home, or the dashboard that somebody has chosen instead of it. */
const firstPage = (main, id, query) => state.me.board ? boardPage(main, state.me.board, query, true) : homePage(main);
import {closeTerminals, terminalPage} from "/terminal.js";
export const PAGES = {terminal: ["Live Terminal", terminalPage, "solve"], "": ["Home", firstPage], start: ["Home", homePage], boards: ["Dashboards", boardsPage], walls: ["Wallboards", wallsPage, "wallboards"], solve: ["Guided tests", solvePage], known: ["Known outages", knownPage], contact: ["Contact IT support", contactPage], status: ["Service status", statusPage], job: ["Result", jobPage], report: ["Report", reportPage], reports: ["Reports", reportsPage], runs: ["Runs", runsPage], help: ["Help", helpPage], settings: ["Settings", settingsPage], monitor: ["Monitoring", monitorPage], changes: ["What Changed?", changesPage], health: ["Health report", healthPage],
  virtual: ["Virtualization", virtualPage, "devices"], meraki: ["Cisco Meraki", merakiPage, "devices"], trace: ["Trace Connection", tracePage, "devices"], outages: ["Outages", outagesPage, "incidents"], dependencies: ["Dependencies", dependPage, "devices"], incidents: ["Incidents", incidentsPage], warnings: ["Early warnings", warningsPage], calendar: ["Health calendar", calendarPage], notices: ["Notifications", noticesPage], sites: ["Locations", sitesPage], devices: ["Devices", devicesPage, "devices"], addresses: ["Addresses", addressesPage, "devices"], phones: ["Phones", phonesPage, "devices"], map: ["Network map", mapPage, "devices"], traps: ["Traps", trapsPage, "devices"], logs: ["Logs", logsPage, "devices"], traffic: ["Traffic", trafficPage, "devices"], wazuh: ["Wazuh", wazuhPage, "technical details"], zabbix: ["Zabbix", zabbixPage, "technical details"], netbox: ["NetBox", netboxPage, "devices"], glpi: ["GLPI", glpiPage, "devices"], tickets: ["Tickets", ticketsPage, "technical details"], setup: ["Setup", setupPage, "setup"], about: ["About NetMedic", aboutPage],
  tools: ["All tools", toolsPage, "tools"], run: ["Tool", runPage, "tools"], files: ["Files", filesPage, "files"]};
const names = Object.fromEntries(Object.entries(PAGES).map(([k, v]) => [k, v[0]]));
let first = true;
function route() {
  state.leave(); state.leave = () => {}; closeTip();
  const [path, query] = (location.hash.slice(2) || "").split("?"), [page, id, part] = path.split("/"), main = $("main");
  if (!(page in PAGES)) { history.replaceState(null, "", "#/"); return route(); }
  if (!state.me.here && !["sites", "outages", "incidents", "calendar", "notices", "boards", "help", "about", "settings", "report", "reports", "known", "contact", "status"].includes(page)) { history.replaceState(null, "", "#/sites"); return route(); }
  const [title, show, need] = PAGES[page];
  toggleMenu(false); closeAccount(); drawMenu(page); drawTools();
  // Each page gets an element of its own, so that a slow answer for the page before cannot write into this one.
  const box = h("div", {class: "page", "data-page": page || "home"});
  main.replaceChildren(box); scrollTo(0, 0);
  titled(page === "run" ? id : title); trail(page, title, names, box, id && page !== "settings" && page !== "map" && page !== "setup" && !(page === "terminal" && id > 0));
  setTimeout(() => {                                // a slow answer: say so on every page that does not do it itself
    if (!box.isConnected || !waiting.count || box.querySelector(".loading")) return;
    const note = loading(); note.setAttribute("role", "status"); box.append(note);
    const look = setInterval(() => { if (!waiting.count || !box.isConnected) { note.remove(); clearInterval(look); } }, 100);
  }, 400);
  if (need && !can(need)) box.append(h("h1", null, "Your account may not open this page"), h("p", null, h("a", {href: "#/"}, "Return Home")));
  else Promise.resolve(show(box, id, new URLSearchParams(query || ""), part)).catch(e => { if (e.status !== 401) box.append(failure(e, route)); });
  if (!first && !box.contains(document.activeElement)) main.focus({preventScroll: true});
  first = false;
}
addEventListener("hashchange", () => { if (!$("shell").hidden) route(); });
async function start() {
  const me = await api("/api/session");
  if (!me.role) { applyBrand(me.brand); return showLogin(); }      // the name of the organization is there from the first moment on, not only after the next answer
  state.me = me; state.glossary = null; applyBrand(me.brand); preferences.apply();
  if (me.must) { state.leave(); state.leave = () => {}; $("password").value = ""; only("must"); document.title = appName(); mustPage($("must-page"), start); return; }
  if (can("tools") && me.here) await loadTools(); else state.favorites = [];
  only("shell"); $("password").value = "";
  if (me.setup === "open" && /^(#\/?)?$/.test(location.hash)) history.replaceState(null, "", "#/setup");         // a new installation: ask the first questions
  frame(); bell(true); route();
}
listenForSearch(); preferences.apply();
start().catch(e => { showLogin().then(() => { $("login-error").textContent = e.message; }); });
