"use strict";
// Everything shown here may come from the network under test, so text is only ever set with textContent.
const $ = id => document.getElementById(id);
const MARK = {ok: "✔", warn: "!", bad: "✖", info: "·", skip: "–"};
const PROBLEMS = [["My network is broken or slow", "doctor"], ["Find where loss or delay starts", "mtr"], ["Is a port open?", "port"],
  ["Names do not resolve", "dns"], ["Large transfers hang", "mtu"], ["Who is on my subnet?", "sweep"], ["Check a certificate", "tls"],
  ["Which switch port am I on?", "lldp"], ["Catch an intermittent fault", "monitor"], ["Make a report for a ticket", "report"]];
let commands = {}, groups = [], leave = () => {};

function h(tag, props, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "class") e.className = v;
    else if (k in e && k !== "list" && k !== "form") e[k] = v;
    else e.setAttribute(k, v);
  }
  e.append(...kids.flat().filter(k => k !== null && k !== undefined && k !== false));
  return e;
}
function s(tag, attrs, text) {
  const e = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs || {})) e.setAttribute(k, v);
  if (text !== undefined) e.textContent = text;
  return e;
}
async function api(path, options = {}) {
  const init = {method: options.method || "GET", headers: {}, credentials: "same-origin"};
  if (init.method !== "GET") init.headers["X-Netmedic"] = "1";
  if (options.file) init.body = options.file;
  else if (init.method === "POST") init.body = JSON.stringify(options.body || {});
  let r;
  try { r = await fetch(path, init); } catch { throw new Error("The netmedic server does not answer"); }
  const data = await r.json().catch(() => ({}));
  if (r.status === 401 && path !== "/api/login") { showLogin(); throw new Error("Please sign in"); }
  if (!r.ok) throw new Error(data.error || "Error " + r.status);
  return data;
}
const size = n => { for (const u of ["B", "KiB", "MiB", "GiB", "TiB"]) { if (n < 1024 || u === "TiB") return (u === "B" ? n : n.toFixed(1)) + " " + u; n /= 1024; } };
const bits = n => { for (const u of ["bit/s", "kbit/s", "Mbit/s", "Gbit/s"]) { if (n < 1000 || u === "Gbit/s") return (n < 10 && u !== "bit/s" ? n.toFixed(1) : Math.round(n)) + " " + u; n /= 1000; } };
const when = t => { const d = new Date(t * 1000); return (d.toDateString() === new Date().toDateString() ? "" : d.toLocaleDateString() + " ") + d.toLocaleTimeString(); };
const lasted = x => x < 60 ? x.toFixed(x < 10 ? 1 : 0) + " s" : x < 3600 ? Math.floor(x / 60) + " min " + Math.floor(x % 60) + " s" : Math.floor(x / 3600) + " h " + Math.floor(x % 3600 / 60) + " min";
const upper = t => t[0].toUpperCase() + t.slice(1);
const ACRONYMS = new Set(["IP", "MAC", "MTU", "TTL", "MOS", "RTT", "TLS", "OID", "VLAN", "PID", "RX", "TX", "DNS", "TCP", "UDP", "ID", "AS", "MSS", "CA"]);
const heading = t => t ? upper(t.split(" ").map(w => ACRONYMS.has(w) ? w : w.toLowerCase()).join(" ")) : "";

// --- signing in ---------------------------------------------------------------------------------
function showLogin() {
  leave(); leave = () => {};
  $("shell").hidden = true; $("login").hidden = false; $("password").focus();
}
$("login").addEventListener("submit", async ev => {
  ev.preventDefault();
  const button = ev.target.querySelector("button");
  button.disabled = true; $("login-error").textContent = "";
  try { await api("/api/login", {method: "POST", body: {password: $("password").value}}); $("password").value = ""; await start(); }
  catch (e) { $("login-error").textContent = e.message; }
  button.disabled = false;
});
$("logout").addEventListener("click", async () => { try { await api("/api/logout", {method: "POST"}); } catch {} showLogin(); });

function theme(set) {
  const dark = matchMedia("(prefers-color-scheme: dark)").matches;
  let t = localStorage.getItem("theme") || (dark ? "dark" : "light");
  if (set) { t = t === "dark" ? "light" : "dark"; localStorage.setItem("theme", t); }
  document.documentElement.dataset.theme = t;
  $("theme").textContent = t === "dark" ? "Light mode" : "Dark mode";
}
$("theme").addEventListener("click", () => theme(true));
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => theme());
theme();

// --- navigation ---------------------------------------------------------------------------------
$("menu").addEventListener("click", () => { const open = $("side").classList.toggle("open"); $("menu").setAttribute("aria-expanded", open); });
$("search").addEventListener("input", drawNav);
$("search").addEventListener("keydown", ev => { if (ev.key === "Enter") { const a = $("nav").querySelector("a[data-tool]"); if (a) location.hash = a.getAttribute("href"); } });
function drawNav() {
  const q = $("search").value.trim().toLowerCase(), here = location.hash.split("?")[0] || "#/";
  const link = (href, text, tip, tool) => h("a", {href, title: tip, "data-tool": tool, "aria-current": here === href ? "page" : null}, text);
  const out = q ? [] : [link("#/", "Overview"), link("#/runs", "Runs"), link("#/files", "Files and snapshots")];
  for (const g of groups) {
    const found = Object.values(commands).filter(c => c.group === g.name && (!q || (c.name + " " + c.help + " " + g.name).toLowerCase().includes(q)));
    if (found.length) out.push(h("h2", null, g.name === "Help" ? "Reference" : g.name), ...found.map(c => link("#/run/" + c.name, c.name, c.help, "1")));
  }
  $("nav").replaceChildren(...(out.length ? out : [h("p", {class: "dim"}, "No tool matches.")]));
}
function route() {
  leave(); leave = () => {};
  const [path, query] = location.hash.slice(2).split("?"), [page, id] = path.split("/");
  $("side").classList.remove("open"); $("menu").setAttribute("aria-expanded", "false");
  drawNav();
  const main = $("main");
  main.replaceChildren();
  scrollTo(0, 0);
  const show = {"": overview, run: runPage, job: jobPage, runs: runsPage, files: filesPage}[page] || overview;
  show(main, id, new URLSearchParams(query || ""));
  document.title = (id && page === "run" ? id : {runs: "Runs", files: "Files", job: "Run"}[page] || "Overview") + " - netmedic";
  main.focus({preventScroll: true});
}
addEventListener("hashchange", () => { if (!$("shell").hidden) route(); });
async function start() {
  const d = await api("/api/commands");
  groups = d.groups; commands = Object.fromEntries(d.commands.map(c => [c.name, c]));
  $("login").hidden = true; $("shell").hidden = false;
  route();
}
async function launch(command, values) {
  const job = await api("/api/jobs", {method: "POST", body: {command, values}});
  sessionStorage.setItem("values-" + job.id, JSON.stringify(command === "snmp" ? {...values, community: undefined} : values));
  location.hash = "#/job/" + job.id;
}

// --- overview -----------------------------------------------------------------------------------
function overview(main) {
  const error = h("p", {class: "error", role: "alert"});
  const target = h("input", {placeholder: "Host, host:port or URL", "aria-label": "Host, host:port or URL", required: true, autocomplete: "off", spellcheck: false});
  const go = async (c, v) => { try { await launch(c, v); } catch (e) { error.textContent = e.message; } };
  const facts = h("dl", {class: "facts"}), picker = h("select", {"aria-label": "Interface"});
  const plot = h("div", {class: "chart"}), samples = h("div", {class: "scroll"}), ifaces = h("div", {class: "scroll"}), recent = h("div", {class: "scroll"});
  const all = h("button", {class: "quiet", hidden: true}, "");
  main.append(
    h("form", {class: "panel", onsubmit: ev => { ev.preventDefault(); go("check", {target: target.value}); }},
      h("h1", null, "What can't you reach?"),
      h("div", {class: "ask"}, target, h("button", {class: "primary"}, "Check it")), error,
      h("div", {class: "row"}, PROBLEMS.map(([text, c]) => c === "doctor"
        ? h("button", {type: "button", onclick: () => go("doctor", {})}, text) : h("a", {class: "button", href: "#/run/" + c}, text)))),
    h("section", {class: "panel"},
      h("div", {class: "row spread"}, h("h2", null, "Traffic"), picker), facts,
      h("div", {class: "row"}, h("span", null, h("i", {class: "key k1"}), "Received"), h("span", null, h("i", {class: "key k2"}), "Sent")),
      plot, h("details", null, h("summary", null, "Show as a table"), samples)),
    h("section", {class: "panel"}, h("div", {class: "row spread"}, h("h2", null, "Interfaces"), all), ifaces),
    h("section", {class: "panel"}, h("h2", null, "Recent runs"), recent));
  const history = {};
  let chosen = null, last = null, showAll = false, timer = null, alive = true, n = 0;
  const redraw = () => { if (chosen) drawChart(plot, samples, history[chosen] || []); };
  picker.addEventListener("change", () => { chosen = picker.value; redraw(); });
  all.addEventListener("click", () => { showAll = !showAll; drawIfaces(last); });
  function drawIfaces(d) {
    const extra = d.links.filter(l => l.member && l.kind === "veth");
    all.hidden = !extra.length;
    all.textContent = showAll ? "Hide container interfaces" : `Show ${extra.length} container interfaces`;
    const rows = d.links.filter(l => showAll || !extra.includes(l));
    ifaces.replaceChildren(h("table", null, h("thead", null, h("tr", null, ["Name", "State", "Addresses", "Received", "Sent", "Errors"].map((t, i) => h("th", {class: i > 2 ? "num" : null}, t)))),
      h("tbody", null, rows.map(l => h("tr", null, h("td", {class: "mono"}, l.name), h("td", null, h("span", {class: "chip " + (l.up ? "ok" : "")}, l.up ? "✔ up" : "– down")),
        h("td", {class: "mono"}, l.addresses.join(", ") || "–"), h("td", {class: "num"}, size(l.rx_bytes)), h("td", {class: "num"}, size(l.tx_bytes)),
        h("td", {class: "num" + (l.errors ? " s-bad" : "")}, l.errors))))));
  }
  async function tick() {
    if (!alive) return;
    if (!document.hidden) try {
      const d = await api("/api/overview");
      if (!alive) return;
      $("host").textContent = d.host + " · version " + d.version;
      for (const l of d.links) {
        const before = last && last.links.find(x => x.name === l.name), list = history[l.name] = history[l.name] || [], dt = last && d.time - last.time;
        if (before && l.rx_bytes >= before.rx_bytes && l.tx_bytes >= before.tx_bytes) list.push({t: d.time, a: (l.rx_bytes - before.rx_bytes) * 8 / dt, b: (l.tx_bytes - before.tx_bytes) * 8 / dt});
        if (list.length > 90) list.shift();
      }
      if (!last) {
        const names = d.links.filter(l => !l.loopback && !(l.member && l.kind === "veth")).map(l => l.name);
        chosen = d.gateway_iface || names[0];
        picker.replaceChildren(...names.map(x => h("option", {value: x, selected: x === chosen}, x)));
        facts.replaceChildren(...[["Gateway", d.gateway || "none"], ["DNS", d.dns.join(", ") || "none"], ["Privileges", d.root ? "full" : "limited: some tools need root"]]
          .map(([k, v]) => h("div", null, h("dt", null, k), h("dd", null, v))));
      }
      last = d; drawIfaces(d); redraw();
      if (n++ % 5 === 0) { const jobs = await api("/api/jobs"); recent.replaceChildren(runsTable(jobs.slice(0, 6))); }
      if (error.dataset.poll) { error.textContent = ""; delete error.dataset.poll; }
    } catch (e) { if (alive) { error.textContent = e.message; error.dataset.poll = "1"; } }
    timer = setTimeout(tick, 2000);
  }
  leave = () => { alive = false; clearTimeout(timer); };
  tick();
}
function drawChart(box, tableBox, data) {
  if (box.dataset.hover) return;                 // do not move the picture under the pointer
  const W = Math.max(280, box.clientWidth), H = 190, L = 78, R = 12, T = 10, B = 24;
  if (data.length < 2) { box.replaceChildren(h("p", {class: "dim"}, "Measuring…")); return; }
  const top = Math.max(1000, ...data.map(p => Math.max(p.a, p.b))), unit = 10 ** Math.floor(Math.log10(top)), max = [1, 2, 5, 10].map(m => m * unit).find(m => m >= top);
  const span = 180, end = data[data.length - 1].t;
  const x = t => W - R - (end - t) / span * (W - L - R), y = v => T + (1 - v / max) * (H - T - B);
  const svg = s("svg", {viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `Received ${bits(data[data.length - 1].a)}, sent ${bits(data[data.length - 1].b)}`});
  for (const f of [0, .5, 1]) svg.append(s("line", {class: "grid", x1: L, x2: W - R, y1: y(max * f), y2: y(max * f)}), s("text", {x: L - 8, y: y(max * f) + 4, "text-anchor": "end"}, bits(max * f)));
  for (const ago of W < 460 ? [180, 0] : [180, 120, 60, 0]) svg.append(s("text", {x: x(end - ago), y: H - 5, "text-anchor": ago ? ago === 180 ? "start" : "middle" : "end"}, ago ? ago / 60 + " min ago" : "now"));
  for (const [k, c] of [["a", "l1"], ["b", "l2"]]) svg.append(s("path", {class: c, d: data.map((p, i) => (i ? "L" : "M") + x(p.t).toFixed(1) + " " + y(p[k]).toFixed(1)).join("")}));
  const cross = s("g", {visibility: "hidden"}), line = s("line", {class: "cross", y1: T, y2: H - B}), d1 = s("circle", {class: "d1", r: 5}), d2 = s("circle", {class: "d2", r: 5});
  cross.append(line, d1, d2); svg.append(cross);
  const tip = h("div", {class: "tip", hidden: true});
  svg.addEventListener("pointermove", ev => {
    const px = (ev.clientX - svg.getBoundingClientRect().left) * W / svg.clientWidth, p = data.reduce((m, q) => Math.abs(x(q.t) - px) < Math.abs(x(m.t) - px) ? q : m);
    box.dataset.hover = "1"; cross.setAttribute("visibility", "visible"); tip.hidden = false;
    line.setAttribute("x1", x(p.t)); line.setAttribute("x2", x(p.t));
    d1.setAttribute("cx", x(p.t)); d1.setAttribute("cy", y(p.a)); d2.setAttribute("cx", x(p.t)); d2.setAttribute("cy", y(p.b));
    tip.replaceChildren(h("div", {class: "dim"}, when(p.t)), h("div", null, h("i", {class: "key k1"}), h("b", null, bits(p.a)), " received"), h("div", null, h("i", {class: "key k2"}), h("b", null, bits(p.b)), " sent"));
    const left = x(p.t) + 12 + tip.offsetWidth > W ? x(p.t) - 12 - tip.offsetWidth : x(p.t) + 12;
    tip.style.left = Math.max(0, left) + "px";
  });
  svg.addEventListener("pointerleave", () => { delete box.dataset.hover; cross.setAttribute("visibility", "hidden"); tip.hidden = true; });
  box.replaceChildren(svg, tip);
  if (tableBox.closest("details").open) tableBox.replaceChildren(h("table", null, h("thead", null, h("tr", null, h("th", null, "Time"), h("th", {class: "num"}, "Received"), h("th", {class: "num"}, "Sent"))),
    h("tbody", null, data.slice(-15).reverse().map(p => h("tr", null, h("td", null, when(p.t)), h("td", {class: "num"}, bits(p.a)), h("td", {class: "num"}, bits(p.b)))))));
}

// --- the form of one command -------------------------------------------------------------------
async function runPage(main, name, preset) {
  const c = commands[name];
  if (!c) { main.append(h("h1", null, "There is no such tool")); return; }
  const values = Object.fromEntries(preset), inputs = {}, error = h("p", {class: "error", role: "alert"});
  let interfaces = [], stored = {files: [], snapshots: []};
  const kinds = new Set(c.fields.map(f => f.kind));
  let gone = false; leave = () => { gone = true; };
  try {
    if (kinds.has("iface")) interfaces = (await api("/api/overview")).links;
    if (kinds.has("file") || kinds.has("snapshot")) stored = await api("/api/files");
  } catch (e) { error.textContent = e.message; }
  if (gone) return;
  function field(f) {
    const id = "f-" + f.dest, v = values[f.dest];
    if (f.kind === "flag") {
      const e = inputs[f.dest] = h("input", {type: "checkbox", id, checked: v === "true"});
      return h("div", {class: "check"}, e, h("label", {htmlFor: id}, f.label), f.help ? h("small", null, upper(f.help)) : null);
    }
    let e;
    const choose = options => h("select", {id}, options.map(([val, text]) => h("option", {value: val, selected: val === (v ?? "")}, text)));
    if (f.kind === "select") e = choose(f.choices);
    else if (f.kind === "iface") e = choose([["", "Automatic"], ...interfaces.map(l => [l.name, l.name + (l.up ? "" : " (down)")])]);
    else if (f.kind === "file") {
      const caps = stored.files.filter(x => /\.(pcap|pcapng|cap)$/.test(x.name));
      e = choose(caps.length ? caps.map(x => [x.name, x.name]) : [["", "No captures yet"]]);
    } else if (f.kind === "snapshot") e = choose([["", f.dest === "old" ? "baseline" : "The network right now"], ...stored.snapshots.filter(x => f.dest !== "old" || x !== "baseline").map(x => [x, x])]);
    else e = h("input", {id, type: f.kind === "number" ? "number" : f.kind === "secret" ? "password" : "text", step: f.integer ? "1" : "any", required: f.required, value: v ?? "",
      placeholder: f.default !== null ? String(f.default) : "", autocomplete: "off", spellcheck: false});
    inputs[f.dest] = e;
    return h("div", {class: "field" + (f.positional && f.required && f.kind === "text" ? " wide" : "")}, h("label", {htmlFor: id}, f.label), e, f.help ? h("small", null, upper(f.help)) : null);
  }
  const first = c.fields.filter(f => f.main), more = c.fields.filter(f => !f.main), button = h("button", {class: "primary"}, "Run");
  const moreBox = more.length ? h("details", {open: more.some(f => values[f.dest])}, h("summary", null, "More options"), h("div", {class: "fields"}, more.map(field))) : null;
  const upload = kinds.has("file") ? h("a", {href: "#/files"}, "Upload a capture file") : null;
  main.append(h("div", null, h("h1", null, name), h("p", {class: "dim"}, upper(c.help))),
    h("form", {class: "panel", onsubmit: async ev => {
      ev.preventDefault();
      const out = {};
      for (const [k, e] of Object.entries(inputs)) { const v = e.type === "checkbox" ? e.checked : e.value.trim(); if (v) out[k] = v; }
      button.disabled = true; error.textContent = "";
      try { await launch(name, out); } catch (e) { error.textContent = e.message; button.disabled = false; }
    }}, first.length ? h("div", {class: "fields"}, first.map(field)) : h("p", null, "Nothing to fill in: just run it."), upload, moreBox, error, h("div", {class: "row"}, button)));
  const focus = main.querySelector(".fields input[type=text]");
  if (focus && focus.required) focus.focus();
}

// --- one run, live ------------------------------------------------------------------------------
function chip(j) {
  if (!j.ended) return h("span", {class: "chip run"}, "Running");
  if (j.stopped) return h("span", {class: "chip"}, "– Stopped");
  return h("span", {class: "chip " + ({0: "ok", 1: "bad"}[j.code] || "warn")}, {0: "✔ OK", 1: "✖ Problem found"}[j.code] || "! Could not run");
}
async function jobPage(main, id) {
  let job, source, clock, gone = false;
  leave = () => { gone = true; if (source) source.close(); clearInterval(clock); };
  try { job = await api("/api/jobs/" + id); } catch (e) { main.append(h("h1", null, e.message), h("p", null, h("a", {href: "#/"}, "Back to the overview"))); return; }
  if (gone) return;
  const values = JSON.parse(sessionStorage.getItem("values-" + id) || "null"), status = h("span"), time = h("span", {class: "dim"}), out = h("section", {class: "panel out", "aria-live": "off"});
  const error = h("p", {class: "error", role: "alert"}), bar = h("div", {class: "row"});
  const plain = [];
  const query = () => new URLSearchParams(Object.entries(values || {}).filter(([, v]) => v !== undefined)).toString();
  function controls() {
    status.replaceChildren(chip(job));
    time.textContent = lasted(Math.max(0, (job.ended || Date.now() / 1000 - skew) - job.started));
    bar.replaceChildren(...[
      !job.ended && h("button", {class: "danger", onclick: async ev => { ev.target.disabled = true; ev.target.textContent = "Stopping…"; try { await api(`/api/jobs/${id}/stop`, {method: "POST"}); } catch (e) { error.textContent = e.message; } }}, "Stop"),
      job.ended && values && h("button", {class: "primary", onclick: () => launch(job.command, values).catch(e => { error.textContent = e.message; })}, "Run again"),
      h("a", {class: "button", href: "#/run/" + job.command + (values ? "?" + query() : "")}, values ? "Change options" : "New run"),
      job.ended && job.file && job.code !== 2 && h("a", {class: "button", href: "/api/files/" + encodeURIComponent(job.file), download: job.file}, "Download " + job.file),
      job.ended && job.command === "capture" && job.file && h("button", {onclick: () => launch("pcap", {file: job.file}).catch(e => { error.textContent = e.message; })}, "Analyse the capture"),
      job.ended && h("button", {onclick: ev => copy(plain.join("\n"), ev.target)}, "Copy as text")].filter(Boolean));
  }
  const skew = Date.now() / 1000 - job.now;      // this computer's clock against the server's
  main.append(h("div", {class: "row"}, h("h1", null, job.title), status, time), bar, error, out);
  controls();
  if (!job.ended) clock = setInterval(() => { time.textContent = lasted(Math.max(0, Date.now() / 1000 - skew - job.started)); }, 500);
  const waiting = h("p", {class: "dim"}, "Waiting for the first result…");
  out.append(waiting);
  let queue = [], timer = null;
  function flush() {
    timer = null;
    const atEnd = innerHeight + scrollY > document.body.scrollHeight - 80;
    waiting.remove();
    for (const e of queue) render(out, e, plain);
    queue = [];
    if (atEnd && !job.ended) scrollTo(0, document.body.scrollHeight);
  }
  source = new EventSource(`/api/jobs/${id}/events`);
  source.onmessage = async m => {
    const e = JSON.parse(m.data);
    if (e.t !== "done") { queue.push(e); if (!timer) timer = setTimeout(flush, 60); return; }
    source.close(); clearInterval(clock); clearTimeout(timer);
    try { job = await api("/api/jobs/" + id); } catch { return; }
    if (gone) return;
    flush(); controls();
    if (!out.children.length) out.append(h("p", {class: "dim"}, job.stopped ? "Stopped before there was a result." : "No output."));
  };
  source.onerror = () => { if (source.readyState === EventSource.CLOSED && !job.ended) error.textContent = "The connection to netmedic was lost. Reload the page."; };
}
function render(out, e, plain) {
  if (e.t === "head") { plain.push("", e.text); out.append(h("h2", null, e.text)); }
  else if (e.t === "item") {
    plain.push(`  ${MARK[e.severity] || "·"} ${e.text}`, ...(e.hint ? e.hint.split("\n").map(x => "      " + x) : []));
    out.append(h("div", {class: "item " + e.severity}, h("b", {"aria-label": {ok: "OK", warn: "Warning", bad: "Problem"}[e.severity] || ""}, MARK[e.severity] || "·"), h("span", null, e.text), e.hint ? h("small", null, e.hint) : null));
  } else if (e.t === "table") {
    const rows = [e.headers, ...e.rows.map(r => r.map(c => c[0]))], w = e.headers.map((_, i) => Math.max(...rows.map(r => (r[i] || "").length)));
    plain.push(...rows.map(r => "  " + r.map((c, i) => c.padEnd(w[i])).join("  ").trimEnd()));
    out.append(e.rows.length ? h("div", {class: "scroll"}, h("table", null, h("thead", null, h("tr", null, e.headers.map(x => h("th", null, heading(x))))),
      h("tbody", null, e.rows.map(r => h("tr", null, r.map(([v, style]) => h("td", {class: (style ? "s-" + style : "") + (v.length > 44 ? " long" : "")}, v))))))) : h("p", {class: "dim"}, "None"));
  } else if (e.t === "pairs") {
    plain.push(...e.rows.map(([k, v]) => `  ${k}: ${v}`));
    out.append(h("dl", {class: "kv"}, e.rows.flatMap(([k, v]) => [h("dt", null, k), h("dd", null, v)])));
  } else {
    plain.push(e.text);
    let pre = out.lastElementChild;
    if (!pre || pre.tagName !== "PRE") { if (!e.text.trim()) return; pre = h("pre"); out.append(pre); }
    pre.append(h("span", {class: e.style ? "s-" + e.style : null}, e.text + "\n"));
  }
}
async function copy(text, button) {
  try { await navigator.clipboard.writeText(text.trim()); }
  catch {                                         // the clipboard API is missing on plain http
    const t = h("textarea", {value: text.trim()}); document.body.append(t); t.select(); document.execCommand("copy"); t.remove();
  }
  const old = button.textContent; button.textContent = "Copied"; setTimeout(() => { button.textContent = old; }, 1500);
}

// --- earlier runs and files --------------------------------------------------------------------
function runsTable(jobs) {
  if (!jobs.length) return h("p", {class: "dim"}, "Nothing has been run yet.");
  return h("table", null, h("thead", null, h("tr", null, ["Run", "Result", "Finding", "Started"].map(t => h("th", null, t)))),
    h("tbody", null, jobs.map(j => h("tr", null, h("td", {class: "mono"}, h("a", {href: "#/job/" + j.id}, j.title)), h("td", null, chip(j)), h("td", null, j.verdict || ""), h("td", null, when(j.started))))));
}
async function runsPage(main) {
  const box = h("div", {class: "panel"}), scroll = h("div", {class: "scroll"});
  main.append(h("div", null, h("h1", null, "Runs"), h("p", {class: "dim"}, "The last 40 runs since netmedic was started.")), box);
  box.append(scroll);
  let alive = true, timer; leave = () => { alive = false; clearTimeout(timer); };
  (async function tick() {
    try { const jobs = await api("/api/jobs"); if (alive) scroll.replaceChildren(runsTable(jobs)); } catch (e) { if (alive) scroll.replaceChildren(h("p", {class: "error"}, e.message)); }
    if (alive) timer = setTimeout(tick, 3000);
  })();
}
async function filesPage(main) {
  const error = h("p", {class: "error", role: "alert"}), files = h("div", {class: "scroll"}), snaps = h("div", {class: "scroll"});
  const run = (c, v) => launch(c, v).catch(e => { error.textContent = e.message; });
  const picker = h("input", {type: "file", accept: ".pcap,.pcapng,.cap", hidden: true, onchange: async () => {
    const f = picker.files[0];
    if (!f) return;
    const name = f.name.replace(/[^A-Za-z0-9_.-]+/g, "_").replace(/^[.-]+/, "").slice(-100);
    error.textContent = "Uploading…";
    try { await api("/api/files/" + encodeURIComponent(name), {method: "POST", file: f}); error.textContent = ""; } catch (e) { error.textContent = e.message; }
    picker.value = ""; draw();
  }});
  main.append(h("h1", null, "Files and snapshots"), error,
    h("section", {class: "panel"}, h("div", {class: "row spread"}, h("h2", null, "Captures, reports and logs"), h("button", {onclick: () => picker.click()}, "Upload a capture"), picker), files),
    h("section", {class: "panel"}, h("div", {class: "row spread"}, h("h2", null, "Snapshots of the network configuration"), h("a", {class: "button", href: "#/run/snapshot"}, "Take a snapshot")), snaps));
  async function draw() {
    let d;
    try { d = await api("/api/files"); } catch (e) { error.textContent = e.message; return; }
    files.replaceChildren(d.files.length ? h("table", null, h("thead", null, h("tr", null, h("th", null, "Name"), h("th", {class: "num"}, "Size"), h("th", null, "Saved"), h("th", null, ""))),
      h("tbody", null, d.files.map(f => h("tr", null, h("td", {class: "mono"}, h("a", {href: "/api/files/" + encodeURIComponent(f.name), download: f.name}, f.name)), h("td", {class: "num"}, size(f.size)), h("td", null, when(f.modified)),
        h("td", null, h("div", {class: "row"}, /\.(pcap|pcapng|cap)$/.test(f.name) && h("button", {onclick: () => run("pcap", {file: f.name})}, "Analyse"),
          h("button", {class: "danger", onclick: async ev => {
            if (ev.target.dataset.sure) { try { await api("/api/files/" + encodeURIComponent(f.name), {method: "DELETE"}); } catch (e) { error.textContent = e.message; } draw(); }
            else { ev.target.dataset.sure = "1"; ev.target.textContent = "Delete for good?"; }
          }}, "Delete"))))))) : h("p", {class: "dim"}, "None yet. Captures, reports and monitoring logs are kept here."));
    snaps.replaceChildren(d.snapshots.length ? h("table", null, h("tbody", null, d.snapshots.map(n => h("tr", null, h("td", {class: "mono"}, n), h("td", null, h("button", {onclick: () => run("diff", {old: n})}, "What changed since?"))))))
      : h("p", {class: "dim"}, "None yet. Take one while the network works; after a fault, compare against it."));
  }
  draw();
}
start().catch(() => { if ($("login").hidden && $("shell").hidden) showLogin(); });
