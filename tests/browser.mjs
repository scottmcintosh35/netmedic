#!/usr/bin/env node
// Every page in a real browser: what people click on, five screen widths in both modes, and nothing loaded from outside.
//   node tests/browser.mjs [WORD in the test name, or !WORD that is not in it]
// Needs Node 22 and Chrome, Chromium or Edge; no packages. It starts a NetMedic of its own with made-up history on this
// computer. NETMEDIC_URL uses a running one instead (password in NETMEDIC_PASSWORD), CHROME another browser, and
// SCREENSHOTS a folder for pictures of the pages.
import {spawn, spawnSync} from "node:child_process";
import {existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync} from "node:fs";
import {createServer} from "node:http";
import {tmpdir} from "node:os";
import {dirname, join} from "node:path";
import {fileURLToPath} from "node:url";

const ROOT = dirname(dirname(fileURLToPath(import.meta.url))), PASSWORD = process.env.NETMEDIC_PASSWORD || "local-test-only", SAM = "local-test-sam-1", sleep = ms => new Promise(r => setTimeout(r, ms));
const WIDTHS = [375, 768, 1024, 1366, 1920], own = !process.env.NETMEDIC_URL, port = 8700 + process.pid % 90, URL_ = process.env.NETMEDIC_URL || `http://127.0.0.1:${port}`, work = mkdtempSync(join(tmpdir(), "netmedic-browser-"));
const found = [process.env.CHROME, "google-chrome", "chromium", "chromium-browser", "/usr/bin/google-chrome", "C:/Program Files/Google/Chrome/Application/chrome.exe", "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
  .filter(Boolean).find(p => /[\\/]/.test(p) ? existsSync(p) : spawnSync("sh", ["-c", "command -v " + p]).status === 0);
if (!found) { console.error("no Chrome, Chromium or Edge was found; set CHROME to its path"); process.exit(2); }

// --- the server and the browser -----------------------------------------------------------------------------
let server, received = [];
const hook = createServer((q, r) => { let b = ""; q.on("data", x => { b += x; }); q.on("end", () => { received.push(b); r.end(); }); });
if (own) {
  const env = {...process.env, NETMEDIC_PASSWORD: PASSWORD, PYTHONDONTWRITEBYTECODE: "1"}, seeded = spawnSync("python3", [join(ROOT, "tests/seed_history.py"), join(work, "data")], {env, encoding: "utf8"});
  if (seeded.status) { console.error(seeded.stderr); process.exit(2); }
  server = spawn("python3", ["-m", "netmedic", "web", "-p", String(port), "--data", join(work, "data")], {cwd: ROOT, env, stdio: ["ignore", "ignore", "inherit"]});
  await new Promise(r => hook.listen(0, "127.0.0.1", r));
}
const browser = spawn(found, ["--headless=new", "--remote-debugging-port=0", "--user-data-dir=" + join(work, "profile"), "--no-first-run", "--no-default-browser-check", "--disable-background-timer-throttling", "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows", ...(process.getuid && process.getuid() === 0 ? ["--no-sandbox"] : []), "about:blank"], {stdio: ["ignore", "ignore", "pipe"]});
const debug = await new Promise((resolve, reject) => { let text = ""; browser.stderr.on("data", x => { text += x; const m = text.match(/DevTools listening on ws:\/\/([^/]+)/); if (m) resolve("http://" + m[1]); }); browser.on("exit", () => reject(new Error("the browser ended: " + text.slice(-400)))); setTimeout(() => reject(new Error("the browser did not start: " + text.slice(-400))), 20000); });
const finish = async code => { if (server) server.kill(); browser.kill(); hook.close(); await sleep(400); try { rmSync(work, {recursive: true, force: true, maxRetries: 5}); } catch { /* the browser still holds a file */ } process.exit(code); };

/** A window of its own, with its own cookies. */
async function open({width = 1366, height = 900, dark = false, session = true} = {}) {
  const made = await (await fetch(debug + "/json/version")).json(), root = new WebSocket(made.webSocketDebuggerUrl);
  await new Promise(r => { root.onopen = r; });
  let n = 0;
  const wait = new Map(), errors = [], outside = [], call = (method, params = {}, sessionId) => new Promise((ok, no) => { wait.set(++n, [ok, no, method]); root.send(JSON.stringify({id: n, method, params, sessionId})); });
  root.onmessage = m => {
    const d = JSON.parse(m.data), w = wait.get(d.id);
    if (w) { wait.delete(d.id); if (d.error) w[1](new Error(w[2] + ": " + d.error.message)); else w[0](d.result); }
    else if (d.method === "Runtime.exceptionThrown") errors.push(d.params.exceptionDetails.exception?.description || d.params.exceptionDetails.text);
    else if (d.method === "Log.entryAdded" && d.params.entry.level === "error" && !/status of (401|400|403|409)/.test(d.params.entry.text)) errors.push(d.params.entry.text);
    else if (d.method === "Network.requestWillBeSent" && !d.params.request.url.startsWith(URL_) && !/^(data|about):/.test(d.params.request.url)) outside.push(d.params.request.url);
  };
  const {browserContextId} = await call("Target.createBrowserContext"), {targetId} = await call("Target.createTarget", {url: "about:blank", browserContextId}), {sessionId} = await call("Target.attachToTarget", {targetId, flatten: true}), cmd = (method, params) => call(method, params, sessionId);
  for (const x of ["Runtime", "Log", "Network", "Page"]) await cmd(x + ".enable");
  await cmd("Emulation.setDeviceMetricsOverride", {width, height, deviceScaleFactor: 1, mobile: width < 700});
  await cmd("Emulation.setEmulatedMedia", {features: [{name: "prefers-color-scheme", value: dark ? "dark" : "light"}]});
  const page = {cmd, errors, outside,
    async js(text) {
      const r = await cmd("Runtime.evaluate", {expression: `(async () => {const wait = ms => new Promise(r => setTimeout(r, ms)), $ = x => document.querySelector(x), $$ = x => [...document.querySelectorAll(x)]; ${text}\n})()`, awaitPromise: true, returnByValue: true});
      if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
      return r.result.value;
    },
    /** Wait until an expression is true in the page. While only a part of the page has arrived, it may fail; that counts as not yet true. */
    async until(expression, what = expression, seconds = 15) {
      let last = "";
      for (const end = Date.now() + seconds * 1000; Date.now() < end; await sleep(80)) try { if (await page.js(`return !!(${expression})`)) return; last = ""; } catch (e) { last = ` Last error: ${e.message}`; }
      throw new Error(`waited ${seconds} s for ${what}.${last} The page says: ${(await page.js('return document.body.innerText')).slice(0, 500)}`);
    },
    go: async hash => { await page.js(`location.hash = ${JSON.stringify("#/" + hash)}; await wait(60)`); },
    /** Click like a person: with the mouse, in the middle of the element. */
    async click(selector, text) {
      const find = `$$(${JSON.stringify(selector)}).find(e => e.getClientRects().length && ${text ? `e.textContent.trim().includes(${JSON.stringify(text)})` : "true"})`;
      await page.until(find, `${selector} ${text || ""}`);
      const p = await page.js(`const e = ${find}; e.scrollIntoView({block: "center"}); await wait(60); const r = e.getBoundingClientRect(); return {x: r.left + r.width / 2, y: r.top + r.height / 2}`);
      for (const type of ["mouseMoved", "mousePressed", "mouseReleased"]) await cmd("Input.dispatchMouseEvent", {type, ...p, button: type === "mouseMoved" ? "none" : "left", clickCount: type === "mouseMoved" ? 0 : 1});
      await sleep(40);
    },
    fill: (selector, value) => page.js(`const e = $(${JSON.stringify(selector)}); if (!e) throw new Error("no field " + ${JSON.stringify(selector)}); e.focus(); e.value = ${JSON.stringify(value)}; e.dispatchEvent(new Event("input", {bubbles: true})); e.dispatchEvent(new Event("change", {bubbles: true}))`),
    text: (selector = "#main") => page.js(`return ($(${JSON.stringify(selector)}) || {innerText: ""}).innerText`),
    async signIn(name, password) { if (name) await page.fill("#name", name); await page.fill("#password", password); await page.click("#login button"); await page.until('!$("#shell").hidden', "the page after signing in"); },
    async shot(name) { if (!process.env.SCREENSHOTS) return; mkdirSync(process.env.SCREENSHOTS, {recursive: true}); const {data} = await cmd("Page.captureScreenshot", {format: "png", captureBeyondViewport: true}); writeFileSync(join(process.env.SCREENSHOTS, name + ".png"), Buffer.from(data, "base64")); },
    close: () => { root.close(); }};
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
if (main.length < 60 || /undefined|NaN|\\[object/.test(main)) bad.push("odd text: " + (main.match(/.{0,40}(undefined|NaN|\\[object).{0,20}/) || [main.slice(0, 80)])[0]);
for (const e of $$("#main .error")) if (e.textContent) bad.push("error: " + e.textContent);
for (const e of $$("#top *, #main *")) {
  if (!e.getClientRects().length || e.closest(".scroll, .offscreen, svg") || e.id === "skip") continue;
  const r = e.getBoundingClientRect(), name = e.tagName + "." + (e.className.baseVal ?? e.className) + " " + (e.textContent || "").trim().slice(0, 40), css = getComputedStyle(e);
  if (r.width && (r.right > W + 1 || r.left < -1)) bad.push("outside the window: " + name);
  if (e.scrollWidth > e.clientWidth + 1 && css.overflowX !== "visible" && e.clientWidth && !["INPUT", "SELECT", "TEXTAREA"].includes(e.tagName) && e.id !== "host") bad.push("cut off: " + name);
  if (e.matches("button, a.button, input:not([type=radio]):not([type=checkbox]), select") && (r.height < 24 || r.width < 24)) bad.push("too small to touch: " + name);
  if (e.matches("button, a, input, select, textarea") && !e.closest("label") && !(e.getAttribute("aria-label") || e.textContent.trim() || (e.labels && e.labels.length) || e.title) && e.type !== "file") bad.push("no name for screen readers: " + name);
}
for (const e of $$("#main svg text")) { const r = e.getBoundingClientRect(); if (r.width && (r.right > W + 1 || r.left < -1)) bad.push("label outside the window: " + e.textContent); }
const k = $$("#top > *").filter(e => e.getClientRects().length).map(e => e.getBoundingClientRect());
for (let i = 1; i < k.length; i++) if (k[i].left < k[i - 1].right - 1 && k[i].top < k[i - 1].bottom - 1) bad.push("the header overlaps");
const ids = $$("[id]").map(e => e.id), twice = ids.filter((x, i) => ids.indexOf(x) !== i); if (twice.length) bad.push("the same id twice: " + twice.slice(0, 3)); return bad.slice(0, 6);`;

let jobs = [];
const TESTS = {
  async "a wrong password is refused, the right one opens Home"() {
    const p = await open({session: false});
    await p.fill("#password", "not the password"); await p.click("#login button");
    await p.until('$("#login-error").textContent.length > 5', "an error");
    must(await p.js('return $("#shell").hidden'), "the page opened with a wrong password");
    await p.signIn(null, PASSWORD); await p.until('$(".problemcard") && $(".problemcard").getClientRects().length', "the problem cards");
    has(await p.text(), "What problem are you experiencing?", "Status of each part");
    await p.click("#logout"); await p.until('!$("#login").hidden', "the sign-in page again");
    return p;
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
  async "monitoring: from turning it on to a graph"() {
    const p = await open(), values = (await post(p, "/api/settings", {monitor: false})).data;
    must(values.values, "the settings could not be changed");
    await p.go("monitor"); await p.until('$(".verdict")', "the state"); has(await p.text(".summary"), "Monitoring is turned off");
    await p.click("button", "Turn on monitoring"); await p.until('$(".summary .dim") && $(".summary").innerText.includes("Tested every")', "monitoring");
    has(await p.text(), "When it worked, and when it did not", "Company Email", "Interruptions and slow periods");
    for (const [label, key] of [["1 hour", "1h"], ["7 days", "7d"], ["30 days", "30d"], ["90 days", "90d"], ["24 hours", "24h"]]) {
      await p.click(".segments button", label); await p.until(`$('.segments [aria-pressed="true"]').textContent === "${label}" && location.hash.includes("${key}")`, label);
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
  async "a standard user sees plain results and no addresses"() {
    const a = await open(); await post(a, "/api/accounts", {name: "Sam", role: "standard", password: SAM}); a.close();
    const p = await open({session: false}); await p.until('!$("#name-field").hidden', "the field for the name"); await p.signIn("Sam", SAM);
    must(await p.js('return $("#mode").hidden && !$$("#nav a").some(a => a.textContent.includes("Files"))'), "the tools are offered");
    for (const page of ["monitor", "changes", "settings"]) {
      await p.go(page); await sleep(700);
      const t = await p.text(); must(!/\b\d{1,3}(\.\d{1,3}){3}\b/.test(t), `an address on ${page}: ${t.match(/.{0,40}\b\d{1,3}(\.\d{1,3}){3}\b.{0,20}/)}`); must(!/Turn on monitoring|Save the network|Delete/.test(t), "something that Sam may not do on " + page);
    }
    must(!(await p.js('return $$(".tabs a").map(a => a.textContent).join()')).includes("Alerts"), "the alert settings are offered");
    for (const [path, method] of [["/api/alerts", "GET"], ["/api/monitor", "DELETE"], ["/api/settings", "POST"]]) must((await p.js(`return (await fetch("${path}", {method: "${method}", headers: {"X-Netmedic": "1"}, ${method === "POST" ? 'body: "{}"' : ""}})).status`)) === 403, path + " is open to Sam");
    const b = await open({session: false}); await b.signIn("administrator", PASSWORD); await post(b, "/api/accounts/Sam", null, "DELETE"); b.close();
    return p;
  },
  async "the keyboard is enough"() {
    const p = await open({width: 390, height: 844}), key = async (k, code, text) => { for (const type of ["keyDown", "keyUp"]) await p.cmd("Input.dispatchKeyEvent", {type, key: k, windowsVirtualKeyCode: code, ...(text && type === "keyDown" ? {text} : {})}); await sleep(50); };
    await p.js('document.activeElement.blur(); $("#skip").focus()'); await key("Enter", 13, "\r"); must(await p.js('return document.activeElement.id === "main"'), "the link to the content does not work");
    await p.js('$("#menu").focus()'); await key("Enter", 13, "\r"); must(await p.js('return $("#side").classList.contains("open") && $("#side").contains(document.activeElement)'), "the menu does not open with the keyboard");
    await key("Escape", 27); must(await p.js('return !$("#side").classList.contains("open") && document.activeElement.id === "menu"'), "Escape does not close the menu");
    await p.go("monitor"); await p.until('$(".segments button")', "the periods"); await p.js('$$(".segments button")[2].focus()'); await key("Enter", 13, "\r"); await p.until('$(".segments [aria-pressed=true]").textContent === "7 days"', "7 days"); await sleep(300);
    must(await p.js('return document.activeElement.textContent === "7 days"'), "the focus was lost when the period changed");
    return p;
  },
};
const PAGES = ["", "solve", "solve/website", "solve/printer", "solve/drops", "solve/report", "monitor?period=24h", "monitor?period=90d", "health/month-now", "changes", "runs", "help", "help?q=dns", "settings", "settings/server", "settings/monitoring", "settings/alerts", "settings/services", "settings/accounts", "tools", "run/ping", "run/mtu", "files"];
for (const [n, width] of WIDTHS.entries()) for (const mode of ["simple", "advanced"]) TESTS[`every page at ${width} pixels, ${mode}${n % 2 ? ", dark" : ""}`] = async () => {
  const p = await open({width, dark: n % 2 === 1}), bad = [];
  await p.js(`localStorage.setItem("mode", "${mode}")`); await p.cmd("Page.reload"); await p.until('$("#shell") && !$("#shell").hidden', "the page");
  for (const page of [...PAGES, ...jobs.flatMap(j => ["job/" + j]), "report/" + jobs[0]]) {
    if (mode === "simple" && /^(tools|run|files)/.test(page)) continue;
    await p.go(page); await p.until('!$("#main").innerText.includes("Loading…") && !$("#main .i-running") && $("#main").innerText.length > 40', page, 25); await sleep(150);
    for (const x of await p.js(LAYOUT)) bad.push(`${page || "home"}: ${x}`);
    if ([375, 1366].includes(width)) await p.shot(`${width}-${mode}-${page.replace(/\W+/g, "-") || "home"}`);
  }
  must(!bad.length, bad.join("\n    "));
  return p;
};

// --- running them ------------------------------------------------------------------------------------------------
const start = Date.now(), word = process.argv[2] || "", names = Object.keys(TESTS).filter(n => word[0] === "!" ? !n.includes(word.slice(1)) : n.includes(word)), failed = [], passed = [];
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
  const first = await open(); await post(first, "/api/settings", {monitor: true, internet_targets: ["127.0.0.1"], test_name: "localhost"});
  for (const x of [{problem: "website", target: "http://127.0.0.1:9/old-page?token=abc"}, {problem: "health"}]) jobs.push((await post(first, "/api/solve", x)).data.id);
  jobs.push((await post(first, "/api/jobs", {command: "ping", values: {targets: "127.0.0.1", count: "3"}})).data.id); await first.until(`(await (await fetch("/api/jobs")).json()).filter(j => ${JSON.stringify(jobs)}.includes(j.id)).every(j => j.ended || j.status !== "running")`, "the sample tests", 90); first.close();
  const wide = names.filter(n => n.startsWith("every page")), flows = names.filter(n => !n.startsWith("every page"));
  for (const n of flows) await run(n);                        // one after the other: they change the settings
  for (let i = 0; i < wide.length; i += 5) await Promise.all(wide.slice(i, i + 5).map(run));
} catch (e) { failed.push("starting"); console.log("FAIL  " + e.message); }
console.log(`\n${passed.length} passed, ${failed.length} failed, ${names.length - passed.length - failed.filter(n => names.includes(n)).length} not run in ${((Date.now() - start) / 1000).toFixed(0)} s`);
await finish(failed.length ? 1 : 0);
