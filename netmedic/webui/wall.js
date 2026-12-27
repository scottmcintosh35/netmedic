// The page of a wallboard. It has no menu and nobody is signed in at it: the screen is connected once with a code, and then goes on by itself.
import {$, api, duration, h, say, state, when} from "/api.js";
import {boardGrid} from "/boardgrid.js";
import {icon} from "/icons.js";

const root = document.documentElement, stage = $("stage"), main = $("main"), controls = $("controls");
state.expired = () => {};                             // nobody can sign in here
const LINES = {normal: 640, large: 540, huge: 450}, HEAD = 60, GAP = 12, ROW = 52;
let conf = null, first = null, slides = [], at = 0, turned = 0, paused = false, shift = 0, good = 0, failed = null, stale = "", alarms = [], heard = new Set(), going = 0, sound = null;
const PATIENCE = 15000;                                // milliseconds; after that the screen says that it has no connection
const now = () => Date.now() / 1000 + shift, sleep = ms => new Promise(r => setTimeout(r, ms));

// --- connecting -----------------------------------------------------------------------------------------------------
async function begin(why) {
  const mine = ++going;
  for (const s of slides) s.grid.stop(); slides = []; conf = null;
  while (mine === going) {
    try { const c = await api("/api/wall/state", {patience: PATIENCE}); if (mine !== going) return; if (first && first !== c.version) return location.reload(); first = c.version; return show(c); }
    catch (e) {
      if (e.status === 401) return pair(mine, why);
      main.replaceChildren(sheet("NetMedic does not answer", h("p", null, "The wallboard goes on by itself as soon as it answers again."))); await sleep(5000);
    }
  }
}
function sheet(title, ...content) { root.dataset.theme = "dark"; scale("normal"); controls.hidden = true; return h("div", {class: "wallsheet"}, h("img", {src: "/icon.svg", alt: ""}), h("h1", null, title), content); }
async function pair(mine, why) {
  while (mine === going) {
    let c;
    try { c = await api("/api/wall/code", {body: {}, patience: PATIENCE}); } catch (e) { main.replaceChildren(sheet("This screen cannot be connected now", h("p", null, e.message))); await sleep(10000); continue; }
    main.replaceChildren(sheet(why || "Connect this screen", h("p", null, "In NetMedic, open Dashboards, then Wallboards, choose a wallboard, and type this code:"), h("p", {class: "code", "aria-label": "Code " + c.code.split("").join(" ")}, c.code), h("p", {class: "dim"}, `The code can be used once, until ${when(c.until, true)}. After that a new one appears here.`)));
    const end = Date.now() + (c.until - c.now) * 1000 - 5000;
    while (mine === going && Date.now() < end) { await sleep(2500); try { await api("/api/wall/state", {patience: PATIENCE}); return begin(); } catch { /* not yet */ } }
  }
}

// --- what is shown ----------------------------------------------------------------------------------------------------
/** The page is drawn at a fixed size and enlarged as a whole, so that everything can be read from the same distance on every screen. */
let room = {width: 1138, height: 640};
function scale(size) {
  const lines = LINES[size], f = Math.min(innerHeight / lines, innerWidth / (lines * 1.5)); room = {width: innerWidth / f, height: innerHeight / f};
  stage.style.width = room.width + "px"; stage.style.height = room.height + "px"; stage.style.transform = `scale(${f})`;
}
/** Which widget goes where. What does not fit on one screen goes to the next. */
function pages(widgets, rows, narrow) {
  const out = []; let page = null, used, row, col;
  const free = (r, c, w, high) => { for (let y = r; y < r + high; y++) for (let x = c; x < c + w; x++) if (used.has(y * 12 + x)) return false; return true; };
  const fresh = () => { page = {places: [], rows: 0}; out.push(page); used = new Set(); row = 0; col = 0; };
  for (const w of widgets) {
    const wide = narrow ? w.w <= 4 ? 6 : 12 : w.w, high = Math.min(rows, w.h);
    if (!page) fresh();
    for (;;) {
      while (col + wide > 12 || row + high <= rows && !free(row, col, wide, high)) { if (col + wide > 12) { col = 0; row++; } else col++; }
      if (row + high <= rows) break;
      fresh();
    }
    for (let y = row; y < row + high; y++) for (let x = col; x < col + wide; x++) used.add(y * 12 + x);
    page.places.push({w, row, col, wide, high}); page.rows = Math.max(page.rows, row + high); col += wide;
  }
  return out;
}
const parts = {};
function show(c) {
  conf = c; shift = c.now - Date.now() / 1000; state.me = {settings: c.settings, can: [], links: []}; root.dataset.theme = c.theme; document.title = c.name; scale(c.size);
  const b = c.brand, logo = b.wall.logo ? b.logo[c.theme] || "/icon.svg" : "", rows = Math.max(4, Math.floor((room.height - HEAD - 2 * GAP + GAP) / (ROW + GAP)));
  if (b.favicon) $("favicon").href = b.favicon;
  Object.assign(parts, {title: h("h1"), dots: h("p", {class: "dots", role: "img"}), link: h("p", {class: "signal", role: "status"}), time: h("p", {class: "walltime"}), alarm: h("div", {class: "alarm", role: "alert", hidden: true}), late: h("div", {class: "outofdate", role: "alert", hidden: true}), frame: h("div", {class: "slides"})});
  slides = c.boards.flatMap(board => { const all = pages(board.widgets, rows, room.width < 900); return all.map((p, n) => {
    const grid = boardGrid({widgets: p.places.map(x => x.w), kinds: c.kinds, still: true, told: told, ask: body => ask({board: board.key, only: body.widgets.map(w => w.id), have: body.have})});
    grid.box.style.gridTemplateRows = `repeat(${Math.max(p.rows, rows - 2)}, minmax(0, 1fr))`; grid.box.hidden = true;
    for (const x of p.places) grid.cards.get(x.w.id).box.style.gridArea = `${x.row + 1} / ${x.col + 1} / span ${x.high} / span ${x.wide}`;
    parts.frame.append(grid.box);
    return {grid, name: board.name, page: n + 1, of: all.length, every: board.refresh, loaded: 0};
  }); });
  main.replaceChildren(h("header", {class: "wallhead"}, h("div", {class: "who"}, logo && h("img", {src: logo, alt: ""}), h("div", null, b.wall.name && (b.organization || b.own) ? h("p", {class: "org"}, b.organization || b.name) : "", parts.title)), parts.dots, parts.link, c.clock ? parts.time : ""), parts.alarm, parts.late, parts.frame);
  if (!slides.length) parts.frame.replaceChildren(h("div", {class: "wallsheet"}, h("h2", null, "This wallboard has nothing to show"), h("p", null, "Its dashboards were deleted, or hold only widgets that are not allowed for it.")));
  at = Math.min(at, Math.max(0, slides.length - 1)); buttons(); turn(0); clock(); wake();
}
async function ask(body) {
  let d;
  try { d = await api("/api/wall/widgets", {body, patience: PATIENCE}); } catch (e) { if (e.status === 401 && conf) begin("This screen was disconnected"); throw e; }
  shift = d.now - Date.now() / 1000; stale = d.stale; ring(d.alarms);
  if (conf && d.mark !== conf.mark) setTimeout(begin, 0);
  return d;
}
function told({at: when, error}) { if (error) failed = failed || {error, since: Date.now()}; else { failed = null; good = when; } line(); }
function line() {
  if (!conf) return;
  const old = good ? now() - good : 0;
  parts.link.className = "signal " + (failed ? "bad" : stale ? "old" : "good");
  parts.link.replaceChildren(icon(failed ? "problem" : stale ? "attention" : "healthy", 18), h("span", null, h("b", null, failed ? "No connection" : stale ? "Not up to date" : "Connected"), h("span", null, good ? "Updated " + when(good, true) : "No values yet")));
  const words = failed && Date.now() - failed.since > 10000 ? [h("b", null, "This is outdated. "), `NetMedic does not answer${good ? `; everything here is from ${when(good, true)}, ${duration(old)} ago` : ""}. The wallboard goes on by itself.`] : stale ? [h("b", null, "This may be outdated. "), stale] : null;
  parts.late.hidden = !words; if (words) { const text = words.map(w => w.textContent || w).join(""); if (parts.late.dataset.text !== text) { parts.late.dataset.text = text; parts.late.replaceChildren(icon("attention", 22), h("p", null, words)); } }
  parts.frame.classList.toggle("outdated", !!words);
}
function turn(by) {
  if (!slides.length) return;
  slides[at].grid.box.hidden = true; at = (at + by + slides.length) % slides.length; turned = Date.now();
  const x = slides[at]; x.grid.box.hidden = false; parts.title.textContent = x.name;
  parts.dots.replaceChildren(...(slides.length > 8 ? [h("b", null, `${at + 1} / ${slides.length}`)] : slides.length > 1 ? slides.map((_, n) => h("i", {class: n === at ? "now" : ""})) : [])); parts.dots.setAttribute("aria-label", `Page ${at + 1} of ${slides.length}`);
  if (Date.now() - x.loaded > 5000) load(x);
}
/** Between two refreshes: is NetMedic still there? Otherwise a screen that asks once in five minutes would say "Connected" for as long. */
let felt = 0;
async function feel() {
  felt = Date.now();
  try { await api("/api/wall/here", {patience: 8000}); if (failed) load(slides[at]); }
  catch (e) { if (e.status === 401 && conf) begin("This screen was disconnected"); else { failed = failed || {error: e, since: Date.now()}; line(); } }
}
function load(x) { felt = Date.now(); x.loaded = Date.now(); return x.grid.load(); }
/** Once a second: the clock, the next page, and new values when it is time for them. */
function clock() {
  if (!conf) return;
  if (conf.clock) { const zone = conf.settings.timezone ? {timeZone: conf.settings.timezone} : {}, d = new Date(now() * 1000), f = conf.settings.time_format; parts.time.replaceChildren(h("b", null, d.toLocaleTimeString(undefined, {...zone, hour: "2-digit", minute: "2-digit", ...(f === "24" ? {hourCycle: "h23"} : f === "12" ? {hour12: true} : {})})), h("span", null, d.toLocaleDateString(undefined, {...zone, weekday: "long", day: "numeric", month: "long"}))); }
  line();
  if (document.hidden || !slides.length) return;
  const x = slides[at], next = slides[(at + 1) % slides.length], left = conf.seconds * 1000 - (Date.now() - turned);
  if (!failed && Date.now() - x.loaded > x.every * 1000) load(x); else if (Date.now() - felt > (failed ? 5000 : 10000)) feel();
  if (paused || slides.length < 2) return;
  if (left < 3000 && !failed && Date.now() - next.loaded > 10000) load(next);
  if (left <= 0) turn(1);
}
setInterval(clock, 1000);

// --- the banner and the sound ---------------------------------------------------------------------------------------------
function ring(list) {
  alarms = list; const fresh = list.filter(a => !heard.has(a.id)); heard = new Set(list.map(a => a.id));
  if (conf.sound && fresh.length) beep();
  parts.alarm.hidden = !list.length; if (!list.length) { delete parts.alarm.dataset.text; return; }
  const a = list[0], text = JSON.stringify([a.id, list.length, Math.floor((now() - a.start) / 60)]); if (parts.alarm.dataset.text === text) return; parts.alarm.dataset.text = text;
  parts.alarm.replaceChildren(...[icon("problem", 30), h("div", null, h("p", {class: "big"}, a.title), h("p", null, [a.text, "for " + duration(Math.max(0, now() - a.start)), list.length > 1 && `and ${list.length - 1} more: ${list.slice(1, 4).map(x => x.title).join(", ")}`].filter(Boolean).join(" · "))),
    conf.quiet ? h("button", {type: "button", onclick: quiet}, "Acknowledge") : null].filter(Boolean));
}
async function quiet() { const ids = alarms.map(a => a.id); try { await api("/api/wall/quiet", {body: {incidents: ids}, patience: PATIENCE}); ring([]); heard = new Set(ids); say("Acknowledged"); } catch (e) { say(e.message); } }
function beep() {
  try {
    sound = sound || new AudioContext(); if (sound.state === "suspended") { sound.resume(); buttons(); if (sound.state === "suspended") return; }
    for (const [n, tone] of [[0, 660], [1, 880], [2, 660]]) { const o = sound.createOscillator(), g = sound.createGain(), t = sound.currentTime + n * .28; o.frequency.value = tone; g.gain.setValueAtTime(0, t); g.gain.linearRampToValueAtTime(conf.volume / 200, t + .02); g.gain.linearRampToValueAtTime(0, t + .24); o.connect(g).connect(sound.destination); o.start(t); o.stop(t + .26); }
  } catch { /* this browser plays no sounds */ }
}

// --- the few buttons: they appear when somebody moves the mouse -----------------------------------------------------------------
function buttons() {
  if (!conf) return; controls.hidden = false;
  const b = (name, text, f) => h("button", {type: "button", title: text, "aria-label": text, onclick: f}, icon(name, 22)), mute = conf.sound && (!sound || sound.state === "suspended");
  controls.replaceChildren(...[slides.length > 1 && b("back", "Previous page", () => turn(-1)), slides.length > 1 && b(paused ? "play" : "stop", paused ? "Go on by itself" : "Stay on this page", () => { paused = !paused; turned = Date.now(); buttons(); }), slides.length > 1 && b("arrow", "Next page", () => turn(1)),
    b("full", "Full screen", full), conf.sound && h("button", {type: "button", onclick: async () => { sound = sound || new AudioContext(); await sound.resume(); beep(); buttons(); }}, icon(mute ? "mute" : "volume", 22), mute ? "Allow the sound" : "Test the sound")].filter(Boolean));
  root.classList.toggle("asks", !!mute);               // a browser plays a sound only after somebody has clicked once: this button stays until then
}
function full() { if (document.fullscreenElement) document.exitFullscreen(); else root.requestFullscreen().catch(() => {}); }
let idle; const awake = () => { root.classList.add("moved"); clearTimeout(idle); idle = setTimeout(() => root.classList.remove("moved"), 4000); };
for (const e of ["pointermove", "pointerdown", "keydown"]) addEventListener(e, awake);
addEventListener("keydown", ev => { if (!conf || ev.target.closest?.("button")) return; if (ev.key === "ArrowRight") turn(1); else if (ev.key === "ArrowLeft") turn(-1); else if (ev.key === " ") { ev.preventDefault(); paused = !paused; turned = Date.now(); buttons(); } else if (ev.key === "f") full(); });
let lock = null; async function wake() { try { if (navigator.wakeLock && !document.hidden && (!lock || lock.released)) lock = await navigator.wakeLock.request("screen"); } catch { /* not over plain http, or the battery is low */ } }
document.addEventListener("visibilitychange", () => { if (!document.hidden && conf) { wake(); clock(); } });
let sized; addEventListener("resize", () => { clearTimeout(sized); sized = setTimeout(() => { if (conf) { const c = conf; for (const s of slides) s.grid.stop(); show(c); } else scale("normal"); }, 200); });
begin();
