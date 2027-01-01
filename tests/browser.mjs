#!/usr/bin/env node
// Every page in a real browser: what people click on, six screen widths in all three modes, both themes, and nothing loaded from outside.
//   node tests/browser.mjs [--links | --look | --outage | --virtual | --meraki] [WORD in the test name, or !WORD that is not in it]
// --links: the pages of Zabbix, NetBox, Zoho Desk, SNMP and traps instead, against simulated ones (browser_links.mjs).
// --look: dashboards, wallboards, the network map, the page of a device and the status page (browser_look.mjs), with the same simulated systems.
// --outage: outages, the history of changes and dependencies (browser_outage.mjs), with a switch that has failed.
// --virtual: clusters, guests, Ceph and backups (browser_virtual.mjs), with a node that has failed.
// --meraki: Cisco Meraki (browser_meraki.mjs), with a printer that has moved and an access point that has failed.
// Needs Node 22 and Chrome, Chromium or Edge; no packages. It starts a NetMedic of its own with made-up history on this
// computer. NETMEDIC_URL uses a running one instead (password in NETMEDIC_PASSWORD), CHROME another browser, and
// SCREENSHOTS a folder for pictures of the pages, and PART=2/3 runs only the second third of the tests. NETMEDIC_SIM is the folder of the data of a running one with --links.
// SLOW=400 makes every answer 400 ms slower, as on a busy computer.
import {spawn, spawnSync} from "node:child_process";
import {createHmac} from "node:crypto";
import {existsSync, mkdirSync, mkdtempSync, renameSync, rmSync, writeFileSync} from "node:fs";
import {createServer} from "node:http";
import {tmpdir} from "node:os";
import {dirname, join} from "node:path";
import {fileURLToPath} from "node:url";
import {SEE} from "./browser_see.mjs";
import terminal, {PAGES as TERMINAL} from "./browser_terminal.mjs";

const ROOT = dirname(dirname(fileURLToPath(import.meta.url))), PASSWORD = process.env.NETMEDIC_PASSWORD || "local-test-only", SAM = "local-test-sam-1", sleep = ms => new Promise(r => setTimeout(r, ms));
const WIDTHS = [375, 768, 1024, 1366, 1920, 2560], own = !process.env.NETMEDIC_URL, port = await new Promise(ok => { const x = createServer(); x.listen(0, "127.0.0.1", () => { const n = x.address().port; x.close(() => ok(n)); }); }), URL_ = process.env.NETMEDIC_URL || `http://127.0.0.1:${port}`, work = mkdtempSync(join(tmpdir(), "netmedic-browser-"));
const found = [process.env.CHROME, "google-chrome", "chromium", "chromium-browser", "/usr/bin/google-chrome", "C:/Program Files/Google/Chrome/Application/chrome.exe", "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
  .filter(Boolean).find(p => /[\\/]/.test(p) ? existsSync(p) : spawnSync("sh", ["-c", "command -v " + p]).status === 0);
if (!found) { console.error("no Chrome, Chromium or Edge was found; set CHROME to its path"); process.exit(2); }

// --- the server and the browser -----------------------------------------------------------------------------
const linked = ["--links", "--look", "--outage", "--virtual", "--meraki"].includes(process.argv[2]), data = process.env.NETMEDIC_SIM || join(work, "data");
let server, others, received = [];
const hook = createServer((q, r) => { let b = ""; q.on("data", x => { b += x; }); q.on("end", () => { received.push(b); r.end(); }); });
if (own) {
  const env = {...process.env, NETMEDIC_PASSWORD: PASSWORD, PYTHONDONTWRITEBYTECODE: "1"}, seeded = spawnSync("python3", [join(ROOT, "tests/seed_history.py"), join(work, "data")], {env, encoding: "utf8"});
  if (seeded.status) { console.error(seeded.stderr); process.exit(2); }
  if (linked) {                                              // the simulated systems; they say where Zoho Desk is
    others = spawn("python3", [join(ROOT, {"--outage": "tests/seed_outage.py", "--virtual": "tests/seed_virtual.py", "--meraki": "tests/seed_meraki.py"}[process.argv[2]] || "tests/seed_links.py"), data, "900"], {env, stdio: ["ignore", "pipe", "inherit"]});
    await new Promise((ok, no) => { let text = ""; others.stdout.on("data", x => { text += x; if (!/^ready$/m.test(text)) return; for (const [, k, v] of text.matchAll(/^(NETMEDIC_\w+)=(.*)$/gm)) env[k] = v; ok(); }); others.on("exit", () => no(new Error("the simulated systems did not start"))); });
  }
  server = spawn("python3", ["-m", "netmedic", "web", "-p", String(port), "--data", join(work, "data")], {cwd: ROOT, env, stdio: ["ignore", "ignore", "inherit"]});
  await new Promise(r => hook.listen(0, "127.0.0.1", r));
}
const browser = spawn(found, ["--headless=new", "--remote-debugging-port=0", "--user-data-dir=" + join(work, "profile"), "--no-first-run", "--no-default-browser-check", "--disable-background-timer-throttling", "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows", ...(process.getuid && process.getuid() === 0 ? ["--no-sandbox"] : []), "about:blank"], {stdio: ["ignore", "ignore", "pipe"]});
const debug = await new Promise((resolve, reject) => { let text = ""; browser.stderr.on("data", x => { text += x; const m = text.match(/DevTools listening on ws:\/\/([^/]+)/); if (m) resolve("http://" + m[1]); }); browser.on("exit", () => reject(new Error("the browser ended: " + text.slice(-400)))); setTimeout(() => reject(new Error("the browser did not start: " + text.slice(-400))), 20000); });
const finish = async code => { for (const x of [server, others]) if (x) x.kill(); browser.kill(); hook.close(); await sleep(400); try { rmSync(work, {recursive: true, force: true, maxRetries: 5}); } catch { /* the browser still holds a file */ } process.exit(code); };

/** A window of its own, with its own cookies. */
async function open({width = 1366, height = 900, dark = false, session = true, script = ""} = {}) {
  const made = await (await fetch(debug + "/json/version")).json(), root = new WebSocket(made.webSocketDebuggerUrl);
  await new Promise(r => { root.onopen = r; });
  let n = 0;
  const wait = new Map(), errors = [], outside = [], asked = [], call = (method, params = {}, sessionId) => new Promise((ok, no) => { wait.set(++n, [ok, no, method]); root.send(JSON.stringify({id: n, method, params, sessionId})); });
  root.onmessage = m => {
    const d = JSON.parse(m.data), w = wait.get(d.id);
    if (w) { wait.delete(d.id); if (d.error) w[1](new Error(w[2] + ": " + d.error.message)); else w[0](d.result); }
    else if (d.method === "Runtime.exceptionThrown") errors.push(d.params.exceptionDetails.exception?.description || d.params.exceptionDetails.text);
    else if (d.method === "Log.entryAdded" && d.params.entry.level === "error" && !/status of (401|400|403|409)/.test(d.params.entry.text)) errors.push(d.params.entry.text);
    else if (d.method === "Network.requestWillBeSent" && d.params.request.url.startsWith(URL_ + "/api/")) asked.push(d.params.request.method + " " + d.params.request.url.slice(URL_.length));
    else if (d.method === "Network.requestWillBeSent" && !d.params.request.url.startsWith(URL_) && !/^(data|about):/.test(d.params.request.url)) outside.push(d.params.request.url);
  };
  const {browserContextId} = await call("Target.createBrowserContext"), {targetId} = await call("Target.createTarget", {url: "about:blank", browserContextId}), {sessionId} = await call("Target.attachToTarget", {targetId, flatten: true}), cmd = (method, params) => call(method, params, sessionId);
  for (const x of ["Runtime", "Log", "Network", "Page"]) await cmd(x + ".enable");
  await cmd("Emulation.setDeviceMetricsOverride", {width, height, deviceScaleFactor: 1, mobile: width < 700});
  await cmd("Emulation.setEmulatedMedia", {features: [{name: "prefers-color-scheme", value: dark ? "dark" : "light"}]});
  const page = {cmd, errors, outside, asked,
    async js(text) {
      const r = await cmd("Runtime.evaluate", {expression: `(async () => {const wait = ms => new Promise(r => setTimeout(r, ms)), $ = x => document.querySelector(x), $$ = x => [...document.querySelectorAll(x)]; ${text}\n})()`, awaitPromise: true, returnByValue: true});
      if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
      return r.result.value;
    },
    /** Wait until an expression is true in the page. While only a part of the page has arrived, it may fail; that counts as not yet true. */
    async until(expression, what = expression, seconds = 15) {
      let last = "";
      for (const end = Date.now() + seconds * 1000; Date.now() < end; await sleep(80)) try { if (await page.js(`return !!(${expression})`)) return; last = ""; } catch (e) { last = ` Last error: ${e.message}`; }
      throw new Error(`waited ${seconds} s for ${what}.${last} ${errors.length ? " Script errors: " + errors.slice(0, 2).join(" | ") : ""} The page ${await page.js('const m = $("#main"); return location.hash + " says: " + (m && m.innerText.trim() || document.body.innerText).slice(0, 700)')}`);
    },
    go: async hash => { await page.js(`location.hash = ${JSON.stringify("#/" + hash)}; await wait(60)`); },
    /** Click like a person: with the mouse, in the middle of the element. */
    async click(selector, text) {
      const find = `$$(${JSON.stringify(selector)}).find(e => e.getClientRects().length && !e.disabled && ${text ? `e.textContent.trim().includes(${JSON.stringify(text)})` : "true"})`;
      await page.until(find, `${selector} ${text || ""}`);
      const p = await page.js(`let e, r, was; for (let i = 0; i < 20; i++) { e = ${find} || e; e.scrollIntoView({block: "center"}); await wait(60); r = e.getBoundingClientRect(); if (was && e.isConnected && was.left === r.left && was.top === r.top) break; was = r; } return {x: r.left + r.width / 2, y: r.top + r.height / 2}`);          // not while the page still moves it
      for (const type of ["mouseMoved", "mousePressed", "mouseReleased"]) await cmd("Input.dispatchMouseEvent", {type, ...p, button: type === "mouseMoved" ? "none" : "left", clickCount: type === "mouseMoved" ? 0 : 1});
      await sleep(40);
    },
    fill: async (selector, value) => { await page.until(`$(${JSON.stringify(selector)})`, "the field " + selector); return page.js(`const e = $(${JSON.stringify(selector)}); if (!e) throw new Error("no field " + ${JSON.stringify(selector)}); e.focus(); e.value = ${JSON.stringify(value)}; e.dispatchEvent(new Event("input", {bubbles: true})); e.dispatchEvent(new Event("change", {bubbles: true}))`); },
    text: (selector = "#main") => page.js(`return ($(${JSON.stringify(selector)}) || {innerText: ""}).innerText`),
    async signIn(name, password) { if (name) await page.fill("#name", name); await page.fill("#password", password); await page.click("#login button"); await page.until('!$("#shell").hidden', "the page after signing in"); },
    async shot(name) { if (!process.env.SCREENSHOTS) return; mkdirSync(process.env.SCREENSHOTS, {recursive: true}); const {data} = await cmd("Page.captureScreenshot", {format: "png", captureBeyondViewport: true}); writeFileSync(join(process.env.SCREENSHOTS, name.replace(/[^a-zA-Z0-9_.-]/g, "-") + ".png"), Buffer.from(data, "base64")); },
    close: () => { root.close(); }};
  if (script) await cmd("Page.addScriptToEvaluateOnNewDocument", {source: script});
  if (process.env.SLOW) await cmd("Network.emulateNetworkConditions", {offline: false, latency: Number(process.env.SLOW), downloadThroughput: -1, uploadThroughput: -1});          // every answer takes this many milliseconds longer: finds tests that only pass on a fast computer
  await cmd("Page.navigate", {url: URL_ + "/"});
  await page.until('$("#login") && (!$("#login").hidden || !$("#shell").hidden)', "the sign-in page");
  if (session) await page.signIn(null, PASSWORD);
  return page;
}
const post = (page, path, body, method = "POST") => page.js(`const r = await fetch(${JSON.stringify(path)}, {method: ${JSON.stringify(method)}, headers: {"X-Netmedic": "1"}, body: ${method === "DELETE" ? "undefined" : JSON.stringify(JSON.stringify(body))}}); return {status: r.status, data: await r.json()}`);
const must = (ok, text) => { if (!ok) throw new Error(text); }, has = (text, ...parts) => { for (const p of parts) must(text.includes(p), `"${p}" is missing in: ${text.slice(0, 700)}`); };

// --- what is looked for on every page ------------------------------------------------------------------------
const LAYOUT = `const bad = [], W = document.documentElement.clientWidth, main = $("#main").innerText;
$$("#main details").forEach(d => { d.open = true; }); await wait(150);
if (document.documentElement.scrollWidth > W) bad.push("scrolls sideways: " + document.documentElement.scrollWidth);
if (main.length < 60 || /undefined|NaN|\\[object|(^|\\n)(null|false|true)(\\n|$)/.test(main)) bad.push("odd text: " + (main.match(/.{0,40}(undefined|NaN|\\[object).{0,20}/) || main.match(/.*\\n(null|false|true)(\\n|$)/) || [main.slice(0, 80)])[0]);
for (const e of $$("#main .error")) if (e.textContent) bad.push("error: " + e.textContent);
for (const e of $$("#top *, #main *")) {
  if (!e.getClientRects().length || e.closest(".scroll, .offscreen, .xterm, svg") || e.id === "skip") continue;
  const r = e.getBoundingClientRect(), name = e.tagName + "." + (e.className.baseVal ?? e.className) + " " + (e.textContent || "").trim().slice(0, 40), css = getComputedStyle(e);
  if (r.width && (r.right > W + 1 || r.left < -1)) bad.push("outside the window: " + name + " (" + Math.round(r.left) + " to " + Math.round(r.right) + ", in " + (e.parentElement.className || e.parentElement.tagName) + ")");
  if (e.scrollWidth > e.clientWidth + 1 && css.overflowX !== "visible" && e.clientWidth && !["INPUT", "SELECT", "TEXTAREA"].includes(e.tagName) && e.id !== "host" && !(css.textOverflow === "ellipsis" && e.title === e.textContent)) bad.push("cut off: " + name);
  if (e.matches("button, a.button, input:not([type=radio]):not([type=checkbox]), select") && (r.height < 24 || r.width < 24)) bad.push("too small to touch: " + name);
  if (e.matches("button, a, input, select, textarea") && !e.closest("label") && !(e.getAttribute("aria-label") || e.textContent.trim() || (e.labels && e.labels.length) || e.title) && e.type !== "file") bad.push("no name for screen readers: " + name);
}
for (const e of $$("#main svg:not(.mapsvg) text")) { const r = e.getBoundingClientRect(); if (r.width && (r.right > W + 1 || r.left < -1)) bad.push("label outside the window: " + e.textContent); }
const k = $$("#top > *").filter(e => e.getClientRects().length).map(e => e.getBoundingClientRect());
for (let i = 1; i < k.length; i++) if (k[i].left < k[i - 1].right - 1 && k[i].top < k[i - 1].bottom - 1) bad.push("the header overlaps");
const ids = $$("[id]").map(e => e.id), twice = ids.filter((x, i) => ids.indexOf(x) !== i); if (twice.length) bad.push("the same id twice: " + twice.slice(0, 3)); return bad.slice(0, 6);`;

/** Let something happen in the simulated systems. */
const sim = async (...lines) => { const file = join(data, "sim-commands"); writeFileSync(file + ".new", lines.join("\n")); renameSync(file + ".new", file); for (let i = 0; existsSync(file); i++) { if (i > 80) throw new Error("the simulated systems do not answer"); await sleep(100); } };
let jobs = [], worst = "";
const links = linked && await import({"--look": "./browser_look.mjs", "--outage": "./browser_outage.mjs", "--virtual": "./browser_virtual.mjs", "--meraki": "./browser_meraki.mjs"}[process.argv[2]] || "./browser_links.mjs"), TESTS = {
  async "a wrong password is refused, the right one opens Home"() {
    const p = await open({session: false});
    await p.fill("#password", "not the password"); await p.click("#login button");
    await p.until('$("#login-error").textContent.length > 5', "an error");
    must(await p.js('return $("#shell").hidden'), "the page opened with a wrong password");
    await p.signIn(null, PASSWORD); await p.until('$(".problemcard") && $(".problemcard").getClientRects().length', "the problem cards");
    has(await p.text(), "How can we help you today?", "Status of each part");
    await p.click("#account-button"); await p.click("#logout"); await p.until('!$("#login").hidden', "the sign-in page again");
    return p;
  },
  async "on a phone: the settings from a list, and the rarer actions of a device behind one button"() {
    const p = await open({width: 390, height: 844}); await p.go("settings/server"); await p.until('$("#settings-show") && $("#settings-show").getClientRects().length', "the list"); must(!await p.js('return $(".manytabs").getClientRects().length'), "tabs and list at once");
    await p.js('const e = $("#settings-show"); e.value = "backup"; e.dispatchEvent(new Event("change"))'); await p.until('location.hash === "#/settings/backup" && $("#main").innerText.includes("backup")', "the backup page");
    const known = await p.js('return (await (await fetch("/api/devices")).json()).devices'), id = known.length ? known[0].id : (await post(p, "/api/devices", {name: "Phone page", category: "printer", address: "192.0.2.77"})).data.id, seen = '$$(".quick > *").filter(e => e.getClientRects().length)';
    await p.go("devices/" + id); await p.until('$(".quick")', "the device"); must(await p.js(`return ${seen}.length`) <= 8, "too many buttons");
    await p.click(".allactions"); await p.until(`${seen}.length > 8 && !$(".allactions").getClientRects().length`, "all actions"); await p.click(".quick .button", "Add note"); await p.until('location.hash.includes("/notes")', "the notes"); return p;
  },
  async "a guided test from the first click to the report"() {
    const p = await open({width: 390, height: 844});
    await p.click(".problemcard", "website"); await p.until('$("#main form")', "the form");
    await p.js('const e = $$("#main input").find(e => e.type === "text" || e.type === "url"); const l = $$("#main label").find(l => /Another|different|address/i.test(l.textContent) && l.querySelector("input[type=radio]")); if (l) l.querySelector("input").click();');
    await p.js('const e = $$("#main input").find(e => ["text", "url"].includes(e.type) && e.getClientRects().length); e.focus(); e.value = "http://127.0.0.1:9/"; e.dispatchEvent(new Event("input", {bubbles: true}))');
    await p.click("#main form button.primary"); await p.until('location.hash.startsWith("#/job/")', "the page of the test");
    await p.until('$("#main").innerText.includes("What is wrong?")', "a result", 60);
    has(await p.text(), "127.0.0.1:9", "Problem Detected", "the service is not running", "What does it mean?"); await p.shot("result-phone");
    await p.click("a, button", "Report"); await p.until('$(".paper h2")', "the report"); has(await p.text(".paper"), "Overall result");
    return p;
  },
  async "a step that was not tested says so"() {
    const p = await open(); await p.js('localStorage.setItem("mode", "advanced")'); await p.cmd("Page.reload"); await sleep(800); await p.go("run/doctor"); await p.until('$("#f-name")', "the form");
    await p.js('const e = $("#f-name"); e.value = "name-that-does-not-exist.example"; e.dispatchEvent(new Event("input", {bubbles: true})); $$("#main form button").find(b => b.textContent.trim() === "Run").click()');
    await p.until('location.hash.startsWith("#/job/") && / took /.test($("#main .pagehead").innerText)', "the end of the run", 90); await p.until('$(".item.skip")', "a step that was left out");          // the page of the tool has an example with such a step as well
    const [text, place, before] = await p.js('const e = $(".item.skip"), r = e.getBoundingClientRect(), b = e.previousElementSibling.getBoundingClientRect(); return [e.innerText, [r.left, r.top + scrollY, r.width], [b.left, b.bottom + scrollY]]');
    has(text, "skipped, because"); must(place[2] > 100 && place[0] >= before[0] - 1 && place[1] >= before[1] - 1, "the line is not below the one before it: " + JSON.stringify([place, before]));
    return p;
  },
  async "monitoring: from turning it on to a graph"() {
    const p = await open(), values = (await post(p, "/api/settings", {monitor: false})).data;
    must(values.values, "the settings could not be changed");
    await p.go("monitor"); await p.until('$(".verdict")', "the state"); has(await p.text(".summary"), "Monitoring is turned off");
    await p.click("button", "Turn on monitoring"); await p.until('$(".summary .dim") && $(".summary").innerText.includes("Tested every")', "monitoring");
    has(await p.text(), "When it worked, and when it did not", "Company Email", "Interruptions and slow periods");
    for (const [label, key] of [["1 hour", "1h"], ["7 days", "7d"], ["30 days", "30d"], ["90 days", "90d"], ["24 hours", "24h"]]) {
      await p.click("#main .segments button", label); await p.until(`$('#main .segments [aria-pressed="true"]').textContent === "${label}" && location.hash.includes("${key}")`, label);
    }
    must(await p.js('return $$(".watchrow:not(.axis) svg").length') >= 6, "a timeline is missing");
    const at = await p.js('const e = $(".t-down"); e.scrollIntoView({block: "center"}); await wait(50); const r = e.getBoundingClientRect(); return {x: r.left + r.width / 2, y: r.top + r.height / 2}');
    await p.cmd("Input.dispatchMouseEvent", {type: "mouseMoved", ...at}); await p.until('$$(".tip").some(t => !t.hidden && t.textContent.includes("Down"))', "the times of an outage");
    await p.cmd("Input.dispatchMouseEvent", {type: "mouseMoved", x: 2, y: 400});
    await p.click("summary", "Graphs of speed"); await p.until('$$("#main details .chart svg").length >= 4', "four graphs");
    has(await p.text("#main details"), "Delay to the internet", "Packet loss", "Jitter", "Availability");
    await p.js('const e = $("#watch-target"); e.value = "dns"; e.dispatchEvent(new Event("change"))'); await p.until('$("#main details").innerText.includes("DNS response time")', "the graph of the name lookup");
    await p.click("summary", "Show as a table"); await p.until('$$("#main .tall tbody tr").length > 100', "the values as a table");
    await p.shot("monitoring");
    await p.go(""); await p.until('$(".summary") && $(".summary").innerText.includes("Watched all the time")', "the line on the home page");
    return p;
  },
  async "a health report can be read and saved"() {
    const p = await open(); await p.go("monitor"); await p.click(".plainlist a", "Monthly network health report"); await p.until('$(".paper .daygrid")', "the report");
    has(await p.text(".paper"), "Overall result", "Availability", "Day by day", "How to read this");
    const kinds = await p.js('const out = []; for (const a of $$("#main a.button")) { const r = await fetch(a.getAttribute("href")); out.push([r.status, r.headers.get("Content-Type").split(";")[0], (await r.text()).length > 500]); } return out');
    must(JSON.stringify(kinds.map(k => k[1])) === '["text/html","text/html","text/plain","application/json"]' && kinds.every(k => k[0] === 200 && k[2]), "a download failed: " + JSON.stringify(kinds));
    await p.shot("health-report");
    return p;
  },
  async "What Changed? compares with a saved baseline"() {
    const p = await open(); await p.go("changes"); await p.until('$("#b-name")', "the form");
    await p.fill("#b-name", "Browser test"); await p.click("button", "Save the network as it is now");
    await p.until('$$("td").some(e => e.textContent.includes("Browser test")) || $$("button").some(b => b.textContent.includes("Save it anyway"))', "an answer", 40);
    if (await p.js('return $$("button").some(b => b.textContent.includes("Save it anyway"))')) { await p.click("button", "Save it anyway"); await p.until('$$("td").some(e => e.textContent.includes("Browser test"))', "the baseline", 40); }
    await p.click('button[aria-label="Compare with Browser test"]'); await p.until('$(".verdictbox .verdict")', "the comparison", 40);
    must(/changed|important change/.test(await p.text(".verdictbox")), "no result"); await p.shot("what-changed");
    await p.click('button[aria-label="Delete Browser test"]'); await p.click('button[aria-label="Delete Browser test"]'); await p.until('!$$("td").some(e => e.textContent.includes("Browser test"))', "its deletion");
    return p;
  },
  async "alerts: a webhook, its test message, and maintenance"() {
    const p = await open(); await p.go("settings/alerts"); await p.until('$("#w-url")', "the form");
    if (own) {
      await p.js('$("#w-on").click()'); await p.fill("#w-url", `http://127.0.0.1:${hook.address().port}/secret-path`); await p.js('$("#w-url").closest("form").requestSubmit()'); await p.until('$("#saved-webhook") && $("#saved-webhook").textContent === "Saved"', "saving");
      must(!(await p.js("return document.documentElement.outerHTML")).includes("secret-path"), "the page shows the secret address");
      await p.js('$$("#w-url")[0].closest("form").querySelector("button[type=button]").click()'); await p.until('$("#saved-webhook").textContent.includes("was sent")', "the test message"); has(received.join(""), "NetMedic: test message");
      await post(p, "/api/alerts", {webhook: {on: false}});
    }
    await p.click("button", "Start maintenance now"); await p.fill("#p-name", "Browser window"); await p.click(".editor button.primary"); await p.until('$$("td").some(e => e.textContent.includes("Going on"))', "the maintenance");
    await p.go("monitor"); await p.until('$(".summary").innerText.includes("Planned maintenance until")', "the note about it"); await p.go("settings/alerts");
    await p.click('button[aria-label="Delete Browser window"]'); await p.click('button[aria-label="Delete Browser window"]'); await p.until('!$$("td").some(e => e.textContent.includes("Browser window"))', "its end"); await p.shot("alerts");
    return p;
  },
  async "an incident: found, acknowledged, noted, solved and printed"() {
    const p = await open(); await p.go("incidents"); await p.until('$$("#main tbody tr").length > 5', "the list");
    await p.fill("#i-q", "disk was full"); await p.until('$$("#main tbody tr").length === 1', "the one with this note"); has(await p.text(), "Accounting System does not answer", "Resolved");
    await p.fill("#i-q", ""); await p.until('$$("#main tbody tr").length > 5', "all again"); await p.click("#main tbody a", "The router does not answer"); await p.until('$("#n-note")', "the incident");
    has(await p.text(), "What failed", "Lasted", "24 min", "Nobody has yet");
    await p.click("button", "Acknowledge"); await p.until('$("#main").innerText.includes("by administrator")', "who takes care of it");
    await p.fill("#n-note", "The plug was loose."); await p.click("button", "Save note"); await p.until('$(".plainlist .pre") && $("#main").innerText.includes("The plug was loose.")', "the note");
    await p.fill("#n-solve", "Fixed the plug."); await p.click("button", "Save solution"); await p.until('$(".verdictbox.flat") && $(".verdictbox.flat").innerText.includes("Fixed the plug.")', "the solution"); has(await p.text(), "Resolved");
    const got = await p.js('const out = []; for (const a of $$("#main a.button[href^=\\"/api/incidents\\"]")) { const r = await fetch(a.getAttribute("href")); out.push([r.status, (await r.text()).includes("Fixed the plug.")]); } return out'); must(got.length >= 3 && got.every(x => x[0] === 200 && x[1]), "a report is incomplete: " + JSON.stringify(got));
    await p.shot("incident"); return p;
  },
  async "notifications: the bell, the filters, read and acknowledged"() {
    const p = await open(), count = () => p.js('return Number(($("#bell .count") || {textContent: "0"}).textContent)'); await p.until('$("#bell .count")', "the number at the bell"); const before = await count();
    await p.click("#bell"); await p.until('$$(".notice").length > 5', "the notifications"); await p.shot("notifications");
    await p.click(".notice button", "Mark as read"); await p.until(`Number($("#bell .count").textContent) < ${before}`, "a smaller number"); await p.until('!$(".notice").classList.contains("new")', "that it is no longer new");
    await p.click(".notice button", "Acknowledge"); await p.until('$(".notices").innerText.includes("Acknowledged by administrator")', "the acknowledgement");
    await p.fill("#f-severity", "attention"); await p.until('$$(".notice").length && $$(".notice .i-problem, .notice .i-healthy").length === 0 && location.hash.includes("severity=attention")', "only warnings");
    await p.fill("#f-severity", ""); await p.until('$$(".notice").length > 5', "all"); await p.click("button", "Mark all as read"); await p.until('!$("#bell .count") || $("#bell .count").hidden', "no number at the bell");
    return p;
  },
  async "the calendar: months, days, and what happened on them"() {
    const p = await open(); await p.go("calendar?day=" + worst); await p.until('$$(".calday").length > 27 && $(".verdictbox")', "the month and the day"); has(await p.text(), "Available", "Down in total", "Confirmed outage", "Each part");
    const heading = await p.text("#main h2"); await p.click('button[aria-label="Earlier month"]'); await p.until(`$("#main h2").innerText !== ${JSON.stringify(heading)}`, "the month before");
    must(await p.js('return $$(".calday").every(b => b.getAttribute("aria-label").length > 12)'), "a day has no name for screen readers"); await p.click(".calday.healthy"); await p.until('$(".verdictbox.healthy")', "a good day");
    const berlin = await p.js('const e = $$("#main select option").find(o => o.textContent === "Berlin"); return e && [e.parentElement.id, e.value]'); must(berlin, "no other location is offered"); await p.fill("#" + berlin[0], berlin[1]); await p.until('location.hash.includes("site=")', "the location"); await p.shot("calendar");
    return p;
  },
  async "early warnings tell observations from estimates"() {
    const p = await open(); await p.go("warnings"); await p.until('$(".warning")', "the warnings"); has(await p.text(), "The response time of Company Email is growing", "Observed over several days", "expires in 12 days", "Speed of the internet connection");
    await p.click('button[aria-label^="Set aside: The response time"]'); await p.until('$(\'button[aria-label^="Show again: The response time"]\')', "it is put aside"); await p.click("#w-aside summary"); await p.click('button[aria-label^="Show again: The response time"]'); await p.until('$(\'button[aria-label^="Set aside: The response time"]\')', "it is back");
    await p.click(".warning a", "Show the measurements"); await p.until('location.hash.includes("target=service") && $$("#main details .chart svg").length >= 2', "the graph of this service"); return p;
  },
  async "devices: added, changed, imported from a table, and deleted"() {
    const p = await open(); await p.go("devices"); await p.until('$$("#main tbody tr").length > 5', "the devices"); await p.click("button", "Add a device"); await p.until('$("#d-name")', "the form");
    await p.fill("#d-name", "Test kiosk"); await p.fill("#d-address", "127.0.0.1"); await p.js('$("#d-name").closest("form").requestSubmit()'); await p.until('$$("#main tbody a").some(a => a.textContent === "Test kiosk") || $("#main h1").textContent === "Test kiosk"', "the new device");
    await p.go("devices"); await p.until('$$("#main tbody tr").length > 5', "the list"); 
    await p.js('const t = new DataTransfer(), e = $("#d-file"); t.items.add(new File(["name;category;address;location\\nTest scanner;printer;192.0.2.200;Archive\\nTest kiosk;workstation;127.0.0.1;Entrance\\n"], "list.csv", {type: "text/csv"})); e.files = t.files; e.dispatchEvent(new Event("change", {bubbles: true}))');
    await p.until('$$("#main button").some(b => b.textContent.includes("Import now"))', "what the import would do"); await p.shot("devices-import"); await p.click("button", "Import now"); await p.until('$$("#main tbody a").some(a => a.textContent === "Test scanner")', "the imported device");
    const csv = await p.js('return await (await fetch("/api/devices/export")).text()'); has(csv, "Test scanner", "Entrance");
    for (const name of ["Test scanner", "Test kiosk"]) { await p.go("devices"); await p.click("#main tbody a", name); await p.until(`$("#main h1").textContent === "${name}"`, name); await p.click(`[aria-label="More about ${name}"]`); await p.click("#main button", "Delete this device"); await p.click("#main button.danger", "Delete it with its history?"); await p.until('$$("#main tbody tr").length > 5', "the list again"); }
    must(!(await p.text()).includes("Test scanner"), "the device is still there"); return p;
  },
  async "locations: added, compared, and removed"() {
    const p = await open(); await p.go("sites"); await p.until('$$(".sitecard").length === 4', "the locations"); has(await p.text(), "The internet cannot be reached", "Vienna", "Old values.", "Side by side"); await p.shot("locations");
    await p.click(".checks label", "Lisbon"); await p.until('$$(".sidebyside thead th").length === 3', "three of them side by side");
    await p.click("button", "Add a location"); await p.fill("#t-name", "Test branch"); await p.click("button", "Add and show the code"); await p.until('$("#t-code")', "the code"); must(/^NM1-/.test(await p.js('return $("#t-code").value')), "no code");
    await p.click("button", "Done"); await p.until('$$(".sitecard").length === 5 && !$("#t-code")', "the new card"); has(await p.text(), "Waiting for the first report");
    await p.click('button[aria-label="Remove Test branch"]'); await p.click('button[aria-label="Remove Test branch"]'); await p.until('$$(".sitecard").length === 4', "its removal");
    const card = name => `$$(".sitecard").find(e => e.innerText.includes("${name}")).innerText`; must(/Offline|Delayed reporting/.test(await p.js("return " + card("Lisbon"))), "a silent location looks as if it reported"); has(await p.js("return " + card("Berlin")), "Online");
    await p.go("settings/alerts"); await p.click("button", "Start maintenance now"); await p.fill("#p-name", "New lines"); await p.click(".editor label", "Location Berlin"); await p.click(".editor button.primary"); await p.until('$$("td").some(e => e.textContent.includes("Going on"))', "the maintenance"); has(await p.text(), "Location Berlin");
    await p.go("sites"); await p.until(card("Berlin") + '.includes("Maintenance")', "the state of Berlin"); await p.shot("location-maintenance"); await p.go("settings/alerts");
    await p.click('button[aria-label="Delete New lines"]'); await p.click('button[aria-label="Delete New lines"]'); await p.until('!$$("td").some(e => e.textContent.includes("New lines"))', "its end"); return p;
  },
  async "no page asks the server for the same thing twice"() {
    const p = await open(), bad = [], many = [];
    for (const page of PAGES.filter(x => !x.startsWith("help?"))) {
      await p.go("help"); await sleep(120); p.asked.length = 0;
      await p.go(page); await p.until('!$("#main").innerText.includes("Loading…") && $("#main").innerText.length > 40', page, 25); await sleep(350);
      const twice = [...new Set(p.asked.filter((x, i) => p.asked.indexOf(x) !== i))];
      if (twice.length) bad.push(`${page || "home"}: ${twice.join(", ")}`);
      if (p.asked.length > 8) many.push(`${page || "home"}: ${p.asked.length} requests`);
    }
    must(!bad.length && !many.length, [...bad, ...many].join("\n    "));
    return p;
  },
  async "a page that stays open for a while asks calmly, and a page that was left asks for nothing"() {
    const p = await open(), out = [];
    for (const page of ["", "monitor?period=24h", "sites", "incidents", "devices", "notices"]) {
      await p.go(page); await sleep(1500); p.asked.length = 0; await sleep(4500);
      if (p.asked.length > 4) out.push(`${page || "home"}: ${p.asked.length} requests in 4.5 seconds: ${[...new Set(p.asked)].slice(0, 6).join(", ")}`);
    }
    await p.go("help"); await sleep(400); p.asked.length = 0; await sleep(6000);
    const left = p.asked.filter(x => !/notices\/count|session/.test(x)); if (left.length) out.push("pages that were left still ask: " + left.join(", "));
    must(!out.length, out.join("\n    "));
    return p;
  },
  async "a backup: made, checked, restored, and deleted"() {
    const p = await open(); await p.go("settings/backup"); await p.until('$("#b-password")', "the page"); await p.click("button", "Make a backup now"); await p.until('$$("#main tbody tr").length === 1', "the backup");
    const link = await p.js('const r = await fetch($("#main tbody a").getAttribute("href")); return [r.status, r.headers.get("Content-Type"), (await r.arrayBuffer()).byteLength]'); must(link[0] === 200 && link[2] > 1000, "the download: " + link);
    await post(p, "/api/settings", {site_name: "Changed name"}); await p.click("#main tbody button", "Check and restore"); await p.until('$(".restorelist")', "what would change"); has(await p.text(".restorelist"), "Name of this installation", "Main office"); await p.shot("restore");
    has(await p.text("#main"), "network map and the status page"); await p.js('$$(".restorelist > li").forEach(l => { const e = l.querySelector("input"); if (e.checked && !l.innerText.startsWith("Settings")) e.click(); })'); await p.click("button", "Restore the chosen parts"); await p.click("button", "Restore now?"); await p.until('$("#main").innerText.includes("The backup was restored")', "the end of it", 30);
    must((await p.js('return (await (await fetch("/api/settings")).json()).values.site_name')) === "Main office", "the name was not restored"); await p.until('$$("#main tbody tr").length === 2', "the safety backup"); has(await p.text(), "Made before a restore");
    const names = await p.js('return (await (await fetch("/api/backup")).json()).files.map(f => f.name)'); for (const n of names) await post(p, "/api/backup/files/" + n, null, "DELETE"); return p;
  },
  async "system health says how NetMedic itself is"() {
    const p = await open(); await p.go("settings/system"); await p.until('$$(".healthlist li").length > 5', "the parts"); has(await p.text(), "Monitoring service", "Database", "Available storage", "Last successful backup", "Connected locations", "2 of 3"); await p.shot("system-health");
    await p.click(".healthlist a", "2 of 3"); await p.until('$(".sitecard")', "the locations"); return p;
  },
  async "the setup assistant, from the name to the test"() {
    const p = await open({width: 390, height: 844}), before = (await p.js('return (await (await fetch("/api/settings")).json()).values')), next = async n => { await p.click(".wizardbuttons button.primary"); await p.until(`location.hash === "#/setup/${n}" && $(".wizardsteps .now .number").textContent === "${n}" && $(".wizard h2")`, "step " + n, 30); await sleep(250); };
    await post(p, "/api/setup", {state: "open"}); await p.go(""); await p.js("window.before = true"); await p.cmd("Page.reload"); await p.until('!window.before && (location.hash === "#/setup" && $("#z-name"))', "the assistant opens by itself");
    await p.fill("#z-name", "Test house"); await next(2); await p.fill("#z-zone", "Europe/Berlin"); has(await p.text(), "There it is now"); await next(3); must(await p.js('return $("#z-on").checked'), "monitoring is not suggested"); await next(4);
    await p.fill("#z-service", "Test page"); await p.fill("#z-address", URL_ + "/healthz"); await p.click("button", "Add this service"); await p.until('$(".wizard .plainlist") && $(".wizard .plainlist").innerText.includes("Test page")', "the service"); await next(5); await next(6); await next(7); await next(8);
    await p.until('$$(".healthlist li").length > 5', "the results of the test", 40); has(await p.text(".healthlist"), "Test page", "Router", "Storage"); await p.shot("setup-test"); await p.click(".wizardbuttons button.primary"); await p.until('$(".summary")', "the home page");
    const now = await p.js('const s = await (await fetch("/api/settings")).json(), i = await (await fetch("/api/session")).json(); return [s.values.site_name, s.values.timezone, i.setup]'); must(now.join() === "Test house,Europe/Berlin,done", "not everything was saved: " + now);
    await post(p, "/api/settings", {site_name: before.site_name, timezone: before.timezone}); const id = await p.js('return (await (await fetch("/api/services")).json()).services.find(s => s.name === "Test page").id'); await post(p, "/api/services/" + id, null, "DELETE"); return p;
  },
  async "a standard user sees plain results and no addresses"() {
    const a = await open(); await post(a, "/api/accounts", {name: "Sam", role: "standard", password: SAM}); a.close();
    const p = await open({session: false}); await p.until('!$("#name-field").hidden', "the field for the name"); await p.signIn("Sam", SAM);
    must(await p.js('return $("#mode").hidden && !$$("#nav a").some(a => a.textContent.includes("Files"))'), "the tools are offered");
    for (const page of ["monitor", "changes", "settings", "incidents", "incidents/4", "notices", "calendar?day=" + worst, "warnings", "sites"]) {
      await p.go(page); await sleep(700);
      const t = await p.text(); must(!/\b\d{1,3}(\.\d{1,3}){3}\b/.test(t), `an address on ${page}: ${t.match(/.{0,40}\b\d{1,3}(\.\d{1,3}){3}\b.{0,20}/)}`); must(!/Turn on monitoring|Save the network|Delete|Acknowledge$|Add a location|New code/m.test(t), "something that Sam may not do on " + page);
    }
    must(!(await p.js('return $$(".tabs a").map(a => a.textContent).join()')).includes("Alerts"), "the alert settings are offered");
    for (const [path, method] of [["/api/alerts", "GET"], ["/api/monitor", "DELETE"], ["/api/settings", "POST"], ["/api/devices", "GET"], ["/api/backup", "GET"], ["/api/system", "GET"], ["/api/setup", "GET"], ["/api/sites/reporting", "GET"]]) must((await p.js(`return (await fetch("${path}", {method: "${method}", headers: {"X-Netmedic": "1"}, ${method === "POST" ? 'body: "{}"' : ""}})).status`)) === 403, path + " is open to Sam");
    const b = await open({session: false}); await b.signIn("administrator", PASSWORD); await post(b, "/api/accounts/Sam", null, "DELETE"); b.close();
    return p;
  },
  async "the keyboard is enough"() {
    const p = await open({width: 390, height: 844}), key = async (k, code, text) => { for (const type of ["keyDown", "keyUp"]) await p.cmd("Input.dispatchKeyEvent", {type, key: k, windowsVirtualKeyCode: code, ...(text && type === "keyDown" ? {text} : {})}); await sleep(50); };
    await p.js('document.activeElement.blur(); $("#skip").focus()'); await key("Enter", 13, "\r"); must(await p.js('return document.activeElement.id === "main"'), "the link to the content does not work");
    await p.js('$("#menu").focus()'); await key("Enter", 13, "\r"); must(await p.js('return $("#side").classList.contains("open") && $("#side").contains(document.activeElement)'), "the menu does not open with the keyboard");
    await key("Escape", 27); must(await p.js('return !$("#side").classList.contains("open") && document.activeElement.id === "menu"'), "Escape does not close the menu");
    await p.go("monitor"); await p.until('$("#main .segments button")', "the periods"); await p.js('$$("#main .segments button")[2].focus()'); await key("Enter", 13, "\r"); await p.until('$("#main .segments [aria-pressed=true]").textContent === "7 days"', "7 days"); await sleep(300);
    must(await p.js('return document.activeElement.textContent === "7 days"'), "the focus was lost when the period changed");
    return p;
  },
};
const code = async (secret, ahead = 0) => {                       // what an authenticator app does (RFC 6238)
  const A = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567", bits = [...secret].map(c => A.indexOf(c).toString(2).padStart(5, "0")).join(""), key = Buffer.from(bits.match(/.{8}/g).map(b => parseInt(b, 2)));
  const step = Buffer.alloc(8); step.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000) + ahead)); const mac = createHmac("sha1", key).update(step).digest(), at = mac[19] & 15;
  return String((mac.readUInt32BE(at) & 0x7fffffff) % 1e6).padStart(6, "0");
};
Object.assign(TESTS, {
  async "an account from a first password to the second step and a lost phone"() {
    const admin = await open(), name = "Nora " + process.pid;
    await admin.go("settings/accounts"); await admin.click("#main button", "Add an account"); await admin.fill("#a-name", name); await admin.fill("#a-password", "given by an admin"); await admin.fill("#a-role", "technician");
    await admin.shot("access-account"); await admin.click("#main button", "Save account"); await admin.until(`$("#main table").innerText.includes(${JSON.stringify(name)})`, "the account in the list"); has(await admin.text(), "Has to choose a password");
    const p = await open({session: false, width: 390, height: 844});
    await p.until('!$("#name-field").hidden', "the field for the name"); await p.fill("#name", name); await p.fill("#password", "given by an admin"); await p.click("#login button.primary");
    await p.until('!$("#must").hidden && $("#p-old")', "the page for a new password"); must(await p.js('return $("#shell").hidden'), "the pages are open before the password was changed"); await p.shot("access-new-password");
    await p.fill("#p-old", "given by an admin"); await p.fill("#p-new", "four words in a row"); await p.fill("#p-again", "four words in row"); await p.click("#must button.primary"); await p.until('$("#must .error").textContent', "the difference");
    await p.fill("#p-again", "four words in a row"); await p.click("#must button.primary"); await p.until('!$("#shell").hidden', "the pages after the change");
    await p.go("settings"); await p.click("#main button", "Set it up"); await p.fill("#s-password", "four words in a row"); await p.click("#main button", "Continue"); await p.until('$("#main svg.qr")', "the QR code"); await p.shot("access-second-step");
    const secret = await p.js('return $("#main .key").textContent.replace(/ /g, "")');
    await p.fill("#s-code", await code(secret)); await p.click("#main button", "Turn it on"); await p.until('$$("#main .codes li").length === 10', "ten recovery codes"); const codes = await p.js('return $$("#main .codes li").map(e => e.textContent)'); await p.shot("access-codes");
    await p.click("#main button", "I have kept them"); await p.until('$("#main").innerText.includes("10 recovery codes left")', "the second step is on");
    await p.click("#account-button"); await p.click("#logout"); await p.until('!$("#login").hidden', "the sign-in page"); await p.fill("#name", name); await p.fill("#password", "four words in a row"); await p.click("#login button.primary");
    await p.until('!$("#second").hidden', "the second step"); await p.shot("access-login-second"); await p.fill("#code", "000000"); await p.click("#second button.primary"); await p.until('$("#second-error").textContent', "a wrong number is refused");
    await p.fill("#code", await code(secret, 1)); await p.click("#second button.primary"); await p.until('!$("#shell").hidden', "signed in with the app");
    await p.click("#account-button"); await p.click("#logout"); await p.until('!$("#login").hidden', "the sign-in page"); await p.fill("#name", name); await p.fill("#password", "four words in a row"); await p.click("#login button.primary"); await p.until('!$("#second").hidden', "the second step");
    await p.click("#recovery"); await p.fill("#code", codes[0]); await p.click("#second button.primary"); await p.until('!$("#shell").hidden', "signed in with a recovery code");
    await admin.go("settings/accounts?show=sessions"); await admin.until(`$("#main table") && $("#main table").innerText.includes(${JSON.stringify(name)})`, "the session"); await admin.shot("access-sessions");
    await admin.go("settings/accounts"); const row = `$$("#main tbody tr").find(r => r.innerText.includes(${JSON.stringify(name)}))`; await admin.until(row, "the account"); await admin.js(`const b = [...${row}.querySelectorAll("button")].find(b => b.textContent === "Remove second step"); b.click(); await wait(100); b.click()`);
    await admin.until(`![...${row}.querySelectorAll("button")].some(b => b.textContent === "Remove second step")`, "the second step is gone"); await p.js('await fetch("/api/status")'); await p.go("help"); await p.go("runs"); await p.until('!$("#login").hidden', "the session has ended");
    await p.fill("#name", name); await p.fill("#password", "four words in a row"); await p.click("#login button.primary"); await p.until('!$("#shell").hidden', "the password alone is enough again");
    await admin.go("settings/accounts?show=log"); await admin.fill("#l-text", name); await admin.until('$("#main .logtable") && $("#main .logtable").innerText.includes("recovery") && !$("#main .logtable").innerText.includes("Settings changed")', "the access log"); has(await admin.text(), "Turned on the second step", "Wrong number at the second step"); await admin.shot("access-log");
    must(!p.errors.length, "script errors: " + p.errors.slice(0, 3).join(" | ")); p.close(); await admin.js(`await fetch("/api/accounts/" + encodeURIComponent(${JSON.stringify(name)}), {method: "DELETE", headers: {"X-Netmedic": "1"}})`); return admin;
  },
  async "an own role, and the forms for directories, single sign-on and rules"() {
    const p = await open(), role = "Help desk " + process.pid;
    await p.go("settings/accounts?show=roles"); await p.click("#main button", "Add a role"); await p.fill("#r-name", role); await p.js('$("#main input[value=devices]").click()'); must(await p.js('const e = $$("#main input").find(e => e.value === "technical details"); return e.checked && e.disabled'), "what a permission needs does not come along"); await p.shot("access-role");
    await p.click("#main button", "Save role"); await p.until(`$$("#main h2").some(e => e.textContent === ${JSON.stringify(role)})`, "the role");
    await p.go("settings/accounts?show=directory"); await p.fill("#d-servers", "dc1.example.test"); await p.fill("#d-base", "DC=example,DC=test"); await p.fill("#d-user", "netmedic@example.test"); await p.fill("#d-password", "only for this test"); await p.js('$("#d-on").click()'); await p.click("#main button", "Save directory"); await p.until('/at least one group/.test($("#main form .savebar .error").textContent)', "without a group it cannot be turned on");
    await p.click("#main button", "Add a group"); await p.fill(".grouprow input", "CN=IT,DC=example,DC=test"); await p.js(`const s = $(".grouprow select"); s.value = [...s.options].find(o => o.textContent === ${JSON.stringify(role)}).value`); await p.js('$("#d-on").click()'); await p.click("#main button", "Save directory"); await p.until('$("#main .savebar .saved").textContent === "Saved"', "saved while it is off"); has(await p.text(), "It is stored. Leave this empty"); await p.shot("access-directory");
    for (const width of [375, 768, 1366]) { await p.cmd("Emulation.setDeviceMetricsOverride", {width, height: 900, deviceScaleFactor: 1, mobile: width < 700}); await sleep(200); const bad = await p.js(LAYOUT); must(!bad.length, `a filled form at ${width} pixels: ${bad.join(" | ")}`); await p.shot("access-directory-" + width); }
    await p.click("#main button", "Test it"); await p.until('$("#main .i-problem, #main [role=status] li")', "the test names the problem", 25); has(await p.text(), "dc1.example.test cannot be used");
    await p.js("window.before = true; location.reload()"); await p.until('!window.before && $("#d-servers") && $("#d-servers").value === "dc1.example.test"', "the settings after loading again"); must(await p.js('return $("#d-password").value === "" && $("#main").innerText.includes("It is stored. Leave this empty")'), "the stored password is not described, or it is shown");
    await p.go("settings/accounts?show=sso"); await p.fill("#o-address", "https://netmedic.example.test"); await p.until('$("#main code").textContent === "https://netmedic.example.test/sso/answer"', "the redirect address"); await p.fill("#o-issuer", "https://login.microsoftonline.com/common/v2.0"); await p.click("#main button", "Save single sign-on"); await p.until('/your own tenant/.test($("#main .savebar .error").textContent)', "the wrong tenant is explained"); await p.shot("access-sso");
    await p.go("settings/accounts?show=rules"); await p.fill("#u-idle_hours", "8"); await p.click("#main button", "Save rules"); await p.until('$("#main .savebar .saved").textContent === "Saved"', "the rules"); await p.fill("#u-idle_hours", "12"); await p.click("#main button", "Save rules"); await p.until('$("#main .savebar .saved").textContent === "Saved"', "the rules as before"); await p.shot("access-rules");
    await p.js('const post = b => fetch("/api/access/directory", {method: "POST", headers: {"X-Netmedic": "1"}, body: JSON.stringify(b)}); await post({groups: [], servers: [], user: "", password: null, base: ""})');
    await p.go("settings/accounts?show=roles"); await p.until(`$$("#main h2").some(e => e.textContent === ${JSON.stringify(role)})`, "the role"); await p.js(`const b = $$("#main button").find(b => b.getAttribute("aria-label") === "Delete " + ${JSON.stringify(role)}); b.click(); await wait(80); b.click()`); await p.until(`!$$("#main h2").some(e => e.textContent === ${JSON.stringify(role)})`, "the role is deleted");
    return p;
  },
  async "somebody who may only see another location"() {
    const p = await open(), site = await p.js('const r = await fetch("/api/sites", {method: "POST", headers: {"X-Netmedic": "1"}, body: JSON.stringify({name: "Far away", address: "http://127.0.0.1:1/"})}); const d = await r.json(); return d.id || JSON.stringify(d).slice(0, 300)'); must(Number(site) > 0, "the location was not made: " + site);
    await post(p, "/api/accounts", {name: "Bert", role: "technician", password: "local-test-bert-1", sites: [site]});
    const b = await open({session: false}); await b.until('!$("#name-field").hidden', "the field for the name"); await b.signIn("Bert", "local-test-bert-1"); await b.until('location.hash === "#/sites" && $("#main .sitecard")', "the locations"); has(await b.text(), "Far away");
    must(!/Main office|Berlin|Lisbon|Vienna/.test(await b.text("body")), "the location that this account may not see is shown"); must((await b.js('return $$("#nav a").map(a => a.textContent).join()')) === "Locations,Outages,Incidents,Calendar,Reports,Dashboards,Help,Settings", "the menu shows more: " + await b.text("#nav"));
    for (const x of ["monitor", "solve", "runs", "devices", ""]) { await b.go(x || "tools"); await b.until('location.hash === "#/sites"', "back to the locations from " + x); }
    for (const x of ["outages", "outages?view=all", "incidents", "calendar", "notices", "reports", "reports/monthly", "reports/daily", "reports/location", "settings", "help"]) { await b.go(x); await sleep(500); must(!/Main office|Berlin|Lisbon|Vienna/.test(await b.text("#main")), x + " shows a location that this account may not see"); const bad = await b.js(LAYOUT); must(!bad.length, x + ": " + bad.join(" | ")); await b.shot("access-elsewhere-" + x.replace("/", "-")); }
    must(!b.errors.length, "script errors: " + b.errors.slice(0, 3).join(" | ")); b.close();
    await p.js('for (const x of ["accounts/Bert", "sites/" + ' + site + ']) await fetch("/api/" + x, {method: "DELETE", headers: {"X-Netmedic": "1"}})'); return p;
  },
});
const PAGES = ["", "solve", "solve/website", "solve/printer", "solve/drops", "solve/report", "monitor?period=24h", "monitor?period=90d", "health/month-now", "changes", "runs", "help", "help?q=dns", "settings", "settings/server", "settings/monitoring", "settings/alerts", "settings/services", "settings/accounts", "settings/accounts?show=roles", "settings/accounts?show=directory", "settings/accounts?show=sso", "settings/accounts?show=rules", "settings/accounts?show=sessions", "settings/accounts?show=log", "settings/backup", "settings/system", "incidents", "incidents/3", "notices", "warnings", "calendar", "calendar?day=worst", "devices", "devices/2", "sites", ...[1, 2, 3, 4, 5, 6, 7, 8].map(n => "setup/" + n), "tools", "run/ping", "run/mtu", "files"];
if (!linked) { Object.assign(TESTS, terminal({open, post, must, has, sleep})); PAGES.push(...TERMINAL); }
if (linked) { for (const x of Object.keys(TESTS)) delete TESTS[x]; Object.assign(TESTS, links.default({open, post, must, has, sleep, sim})); if (process.argv[2] === "--look") Object.assign(TESTS, (await import("./browser_boards.mjs")).default({open, post, must, has, sleep, sim})); }
for (const [n, width] of WIDTHS.entries()) for (const mode of ["simple", "technician", "advanced"]) TESTS[`every page at ${width} pixels, ${mode}${n % 2 ? ", dark" : ""}`] = async () => {
  const p = await open({width, dark: n % 2 === 1}), bad = [];
  await p.js(`localStorage.setItem("mode", "${mode}")`); await p.js("window.before = true"); await p.cmd("Page.reload"); await p.until('!window.before && $("#shell") && !$("#shell").hidden', "the page");
  for (const page of linked ? await links.pages(p) : [...PAGES, ...jobs.flatMap(j => ["job/" + j]), "report/" + jobs[0]]) {
    if (mode === "simple" && /^(tools|run|files)/.test(page)) continue;
    await p.go(page.replace("worst", worst)); await p.until('!$("#main").innerText.includes("Loading…") && !$$("#main .i-running").some(e => !e.closest("details:not([open])")) && $("#main").innerText.length > 40', page, 25); await sleep(150);
    for (const x of [...await p.js(LAYOUT), ...await p.js(SEE)]) bad.push(`${page || "home"}: ${x}`);
    if ([375, 1366].includes(width)) await p.shot(`${width}-${mode}-${page.replace(/\W+/g, "-") || "home"}`);
  }
  must(!bad.length, bad.join("\n    "));
  return p;
};

// --- running them ------------------------------------------------------------------------------------------------
const [PART, OF] = (process.env.PART || "1/1").split("/").map(Number), start = Date.now(), word = process.argv[linked ? 3 : 2] || "", names = Object.keys(TESTS).filter(n => word[0] === "!" ? !n.includes(word.slice(1)) : n.includes(word)).filter((_, i) => i % OF === PART - 1), failed = [], passed = [];
async function run(name) {
  const t = Date.now();
  try {
    const p = await TESTS[name]();
    must(!p.errors.length, "script errors: " + p.errors.slice(0, 3).join(" | ")); must(!p.outside.length, "loaded from outside: " + p.outside.slice(0, 3)); p.close(); passed.push(name);
    console.log(`ok    ${name} (${((Date.now() - t) / 1000).toFixed(1)} s)`);
  } catch (e) { failed.push(name); console.log(`FAIL  ${name}\n    ${e.message}`); }
}
try {
  for (let i = 0; ; i++) { try { if ((await fetch(URL_ + "/healthz")).ok) break; } catch { /* not yet */ } if (i > 60) throw new Error("the server does not answer"); await sleep(250); }
  if (!linked) {
  const first = await open(); await post(first, "/api/settings", {monitor: true, internet_targets: ["127.0.0.1"], test_name: "localhost", terminal: true, terminal_ssh: true});
  for (const x of [{problem: "website", target: "http://127.0.0.1:9/old-page?token=abc"}, {problem: "health"}]) jobs.push((await post(first, "/api/solve", x)).data.id);
  worst = await first.js('const month = async m => (await fetch("/api/calendar" + (m ? "?month=" + m : ""))).json(), c = await month(), d = [...c.earlier ? (await month(c.earlier)).days : [], ...c.days], x = d.filter(x => x.status === "problem").pop() || d.filter(x => x.status).pop(); return x ? x.date : ""');
  jobs.push((await post(first, "/api/jobs", {command: "ping", values: {targets: "127.0.0.1", count: "3"}})).data.id); await first.until(`(await (await fetch("/api/jobs")).json()).filter(j => ${JSON.stringify(jobs)}.includes(j.id)).every(j => j.ended || j.status !== "running")`, "the sample tests", 90); first.close();
  }
  const wide = names.filter(n => n.startsWith("every page")), flows = names.filter(n => !n.startsWith("every page"));
  for (const n of flows) await run(n);                        // one after the other: they change the settings
  for (let i = 0; i < wide.length; i += 6) await Promise.all(wide.slice(i, i + 6).map(run));
} catch (e) { failed.push("starting"); console.log("FAIL  " + e.message); }
console.log(`\n${passed.length} passed, ${failed.length} failed, ${names.length - passed.length - failed.filter(n => names.includes(n)).length} not run in ${((Date.now() - start) / 1000).toFixed(0)} s`);
await finish(failed.length ? 1 : 0);
