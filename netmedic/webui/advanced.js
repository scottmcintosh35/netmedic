// Advanced mode: every tool with its form, favorites, files, snapshots and all runs.
import {api, can, confirmButton, errorLine, h, size, state, table, upper, when} from "/api.js";
import {icon} from "/icons.js";
import {renderEvent, runsTable} from "/results.js";

const PROBLEMS = [["My network is broken or slow", "doctor"], ["Find where loss or delay starts", "mtr"], ["Is a port open?", "port"],
  ["Names do not resolve", "dns"], ["Large transfers hang", "mtu"], ["Who is on my subnet?", "sweep"], ["Check a certificate", "tls"],
  ["Which switch port am I on?", "lldp"], ["Catch an intermittent fault", "monitor"], ["Make a report for a ticket", "report"]];

export async function loadTools() {
  const d = await api("/api/commands");
  state.groups = d.groups; state.commands = Object.fromEntries(d.commands.map(c => [c.name, c]));
  state.favorites = await api("/api/favorites");
}
export async function launch(command, values) {
  const job = await api("/api/jobs", {body: {command, values}});
  location.hash = "#/job/" + job.id;
}
export const formLink = f => { const v = new URLSearchParams(f.values).toString(); return "#/run/" + f.command + (v ? "?" + v : ""); };

// --- the list of tools ----------------------------------------------------------------------------
const matches = (c, q) => q.split(/\s+/).every(w => [c.name, c.help, c.group, c.about, ...c.when].join(" ").toLowerCase().includes(w));
export function drawTools() {
  const nav = document.getElementById("toolnav"), search = document.getElementById("search");
  if (!nav) return;
  const q = search.value.trim().toLowerCase(), here = location.hash.split("?")[0], groups = [];
  const link = (href, text, tip, tool) => h("a", {href, title: tip, "data-tool": tool, "aria-current": here === href ? "page" : null}, text);
  if (!q && state.favorites.length) groups.push(h("h2", null, "Favorites"), ...state.favorites.map(f => { const a = link(formLink(f), f.title, f.title); if (Object.keys(f.values).length) a.removeAttribute("aria-current"); return a; }));
  for (const g of state.groups) {
    const found = Object.values(state.commands).filter(c => c.group === g.name && (!q || matches(c, q)));
    if (found.length) groups.push(h("h2", null, g.name === "Help" ? "Reference" : g.name), ...found.map(c => link("#/run/" + c.name, c.name, c.help, "1")));
  }
  nav.replaceChildren(...(groups.length ? groups : [h("p", {class: "dim"}, "No tool matches.")]));
}

// --- favorites: a tool by itself, or a tool with everything filled in ------------------------------
const same = v => JSON.stringify(Object.entries(v).filter(([, x]) => x !== "" && x !== false).map(([k, x]) => [k, String(x)]).sort());
const starred = (command, values) => state.favorites.some(f => f.command === command && same(f.values) === same(values));
export function star(command, values, {text, error, done} = {}) {
  const what = Object.keys(values).length ? "this run" : command, label = h("span", {class: text ? null : "offscreen"});
  const b = h("button", {type: "button", class: "star" + (text ? "" : " only"), onclick: async () => {
    b.disabled = true;
    try { state.favorites = await api("/api/favorites", {body: {command, values, on: !starred(command, values)}}); if (error) error.textContent = ""; }
    catch (e) { if (error) error.textContent = e.message; }
    b.disabled = false; draw(); drawTools();
    if (done) done();
  }}, icon("star", 18), label);
  function draw() {
    const on = starred(command, values), tip = on ? `Remove ${what} from the favorites` : `Add ${what} to the favorites`;
    b.setAttribute("aria-pressed", on); b.title = tip; label.textContent = text ? on ? "In favorites" : "Add to favorites" : tip;
  }
  draw();
  return b;
}
export function favoritesTable(run, error, redraw) {
  if (!state.favorites.length) return h("p", {class: "dim"}, "None yet. Press the star next to a tool, or after a run to keep it with everything filled in. ", h("a", {href: "#/tools"}, "See all tools"));
  return table(null, state.favorites.map(f => {
    const c = state.commands[f.command], ready = c.fields.every(x => x.kind !== "secret" && (!x.required || f.values[x.dest])) && !Object.values(f.values).some(v => String(v).includes("[hidden]"));
    return [h("div", {class: "row nowrap"}, star(f.command, f.values, {error, done: redraw}), h("a", {class: "mono", href: formLink(f)}, f.title)), h("span", {class: "dim"}, upper(c.help)),
      ready ? h("button", {type: "button", "aria-label": "Run " + f.title, onclick: () => run(f.command, f.values)}, "Run") : h("a", {class: "button", href: formLink(f)}, "Open")];
  }), {label: "Favorites", class: "favorites"});
}
export function quickCheck(go) {
  const target = h("input", {id: "quick", placeholder: "Host, host:port or web address", required: true, autocomplete: "off", spellcheck: false, autocapitalize: "off"});
  return h("form", {class: "panel", onsubmit: ev => { ev.preventDefault(); go("check", {target: target.value.trim()}); }}, h("label", {htmlFor: "quick", class: "h2"}, "What can't you reach?"),
    h("div", {class: "ask"}, target, h("button", {class: "primary"}, "Check it")),
    h("div", {class: "row"}, PROBLEMS.map(([text, c]) => c === "doctor" ? h("button", {type: "button", onclick: () => go("doctor", {})}, text) : h("a", {class: "button", href: "#/run/" + c}, text))));
}

// --- every tool, explained --------------------------------------------------------------------------
export function toolsPage(main) {
  const error = errorLine();
  main.append(h("div", {class: "pagehead"}, h("h1", null, "All tools explained"), h("p", {class: "lead"}, "Open a tool for examples and a sample result. Press the star to keep it in your favorites.")), error,
    ...state.groups.map(g => [g, Object.values(state.commands).filter(c => c.group === g.name)]).filter(([, list]) => list.length).map(([g, list]) => h("section", {class: "panel"},
      h("h2", null, g.name === "Help" ? "Reference" : g.name, g.note ? h("span", {class: "note"}, g.note) : null),
      h("div", {class: "cards"}, list.map(c => h("article", null, h("div", {class: "row spread"}, h("h3", null, h("a", {href: "#/run/" + c.name}, c.name)), star(c.name, {}, {error})),
        h("p", null, h("b", null, upper(c.help) + (/[.?]$/.test(c.help) ? "" : "."))), h("p", {class: "dim"}, c.about)))))));
}

// --- the form of one tool ---------------------------------------------------------------------------
export async function runPage(main, name, preset) {
  const c = state.commands[name];
  if (!c) { main.append(h("h1", null, "There is no such tool"), h("p", null, h("a", {href: "#/tools"}, "See all tools"))); return; }
  const values = Object.fromEntries(preset), inputs = {}, error = errorLine(), kinds = new Set(c.fields.map(f => f.kind));
  let here = {}, interfaces = [], stored = {files: [], snapshots: []}, gone = false;
  state.leave = () => { gone = true; };
  try {
    here = await api("/api/overview"); interfaces = here.links;
    if (kinds.has("file") || kinds.has("snapshot")) stored = await api("/api/files");
  } catch (e) { error.textContent = e.message; }
  if (gone) return;
  function field(f) {
    const id = "f-" + f.dest, v = values[f.dest], about = f.help ? id + "-help" : null;
    if (f.kind === "flag") {
      const e = inputs[f.dest] = h("input", {type: "checkbox", id, checked: v === "true", "aria-describedby": about});
      return h("div", {class: "check"}, e, h("label", {htmlFor: id}, f.label), f.help ? h("small", {id: about}, upper(f.help)) : null);
    }
    let e;
    const choose = options => h("select", {id, "aria-describedby": about}, options.map(([val, text]) => h("option", {value: val, selected: val === (v ?? "")}, text)));
    if (f.kind === "select") e = choose(f.choices);
    else if (f.kind === "iface") e = choose([["", "Automatic"], ...interfaces.map(l => [l.name, l.name + (l.up ? "" : " (down)")])]);
    else if (f.kind === "file") {
      const caps = stored.files.filter(x => /\.(pcap|pcapng|cap)$/.test(x.name));
      e = choose(caps.length ? caps.map(x => [x.name, x.name]) : [["", "No captures yet"]]);
    } else if (f.kind === "snapshot") e = choose([["", f.dest === "old" ? "baseline" : "The network right now"], ...stored.snapshots.filter(x => f.dest !== "old" || x !== "baseline").map(x => [x, x])]);
    else e = h("input", {id, type: f.kind === "number" ? "number" : f.kind === "secret" ? "password" : "text", step: f.integer ? "1" : "any", required: f.required, value: v ?? "",
      placeholder: f.default !== null ? String(f.default) : "", autocomplete: "off", spellcheck: false, "aria-describedby": about});
    inputs[f.dest] = e;
    return h("div", {class: "field" + (f.positional && f.required && f.kind === "text" ? " wide" : "")}, h("label", {htmlFor: id}, f.label), e, f.help ? h("small", {id: about}, upper(f.help)) : null);
  }
  const first = c.fields.filter(f => f.main), more = c.fields.filter(f => !f.main), run = h("button", {class: "primary"}, icon("play", 18), h("span", null, "Run"));
  main.append(h("div", {class: "pagehead"}, h("div", {class: "row"}, h("h1", null, name), star(name, {}, {text: true, error})), h("p", {class: "lead"}, upper(c.help) + (/[.?]$/.test(c.help) ? "" : ".")), h("p", null, c.about)),
    h("form", {class: "panel", onsubmit: async ev => {
      ev.preventDefault();
      const out = {};
      for (const [k, e] of Object.entries(inputs)) { const v = e.type === "checkbox" ? e.checked : e.value.trim(); if (v) out[k] = v; }
      run.disabled = true; error.textContent = "";
      try { await launch(name, out); } catch (e) { error.textContent = e.message; run.disabled = false; }
    }}, first.length ? h("div", {class: "fields"}, first.map(field)) : h("p", null, "Nothing to fill in: just run it."), kinds.has("file") ? h("a", {href: "#/files"}, "Upload a capture file") : null,
      more.length ? h("details", {open: more.some(f => values[f.dest])}, h("summary", null, "More options"), h("div", {class: "fields"}, more.map(field))) : null, error, h("div", {class: "row"}, run)),
    ...explainTool(c, here));
  const focus = main.querySelector(".fields input[type=text]");
  if (focus && focus.required) focus.focus();
}
function explainTool(c, here) {
  const out = [], own = t => t.replaceAll("{gateway}", here.gateway || "192.168.1.1").replaceAll("{iface}", here.gateway_iface || "eth0");
  if (c.examples.length) out.push(h("section", {class: "panel"}, h("div", null, h("h2", null, "Examples"), h("p", {class: "dim"}, "Fill in puts an example in the form above. Replace the addresses with your own, then press Run.")),
    h("ul", {class: "examples"}, c.examples.map(x => h("li", null, h("div", null, h("p", null, x.text), h("code", null, "netmedic " + own(x.run))),
      h("button", {type: "button", "aria-label": "Fill in: " + x.text, onclick: () => {
        const to = formLink({command: c.name, values: Object.fromEntries(Object.entries(x.values).map(([k, v]) => [k, own(String(v))]))});
        if (location.hash === to) dispatchEvent(new HashChangeEvent("hashchange")); else location.hash = to;
      }}, "Fill in"))))));
  if (c.when.length || c.read.length) out.push(h("section", {class: "panel two"}, c.when.length ? h("div", null, h("h2", null, "Use it when"), h("ul", null, c.when.map(w => h("li", null, w)))) : null,
    c.read.length ? h("div", null, h("h2", null, "How to read the result"), h("dl", {class: "terms"}, c.read.flatMap(([k, v]) => [h("dt", null, k), h("dd", null, upper(v))]))) : null));
  if (c.sample) {
    const box = h("div", {class: "out sample"});
    for (const e of c.sample.events) renderEvent(box, e, []);
    out.push(h("section", {class: "panel"}, h("div", null, h("h2", null, "Sample result"), h("p", {class: "dim"}, "Not from your network. This is what ", h("code", null, "netmedic " + c.sample.run), " showed in a test network.")), box));
  }
  return out;
}

// --- all runs, and files ------------------------------------------------------------------------------
export function runsPage(main) {
  const box = h("div", {class: "panel"}), error = errorLine(), filter = h("select", {id: "runs-filter", onchange: () => draw()}, [["", "All results"], ["problem", "Problem Detected"], ["attention", "Attention Needed"], ["healthy", "Healthy"], ["other", "Everything else"]].map(([v, t]) => h("option", {value: v}, t)));
  main.append(h("div", {class: "pagehead"}, h("h1", null, can("tools") ? "Runs" : "My tests"), h("p", {class: "lead"}, "Earlier tests and their results.")), h("div", {class: "row"}, h("label", {htmlFor: "runs-filter"}, "Show"), filter), error, box);
  let alive = true, timer, jobs = null;
  state.leave = () => { alive = false; clearTimeout(timer); };
  function draw() {
    if (!jobs || box.contains(document.activeElement) && document.activeElement.dataset.sure) return;
    const f = filter.value, list = jobs.filter(j => !f || (f === "other" ? !["problem", "attention", "healthy"].includes(j.status) : j.status === f));
    const at = box.contains(document.activeElement) && document.activeElement.dataset.key;
    box.replaceChildren(runsTable(list, async j => { try { await api("/api/jobs/" + j.id, {method: "DELETE"}); jobs = jobs.filter(x => x !== j); draw(); } catch (e) { error.textContent = e.message; } }));
    if (at) { const e = box.querySelector(`[data-key="${at}"]`); if (e) e.focus(); }
  }
  let known = "";
  (async function tick() {
    if (!document.hidden) try { const d = await api("/api/jobs"); if (!alive) return; const now = JSON.stringify(d.map(j => [j.id, j.status])); if (now !== known) { known = now; jobs = d; draw(); } error.textContent = ""; } catch (e) { if (alive) error.textContent = e.message; }
    if (alive) timer = setTimeout(tick, 3000);
  })();
}
export function filesPage(main) {
  const error = errorLine(), files = h("div"), snaps = h("div"), run = (c, v) => launch(c, v).catch(e => { error.textContent = e.message; });
  const picker = h("input", {type: "file", accept: ".pcap,.pcapng,.cap", hidden: true, onchange: async () => {
    const f = picker.files[0];
    if (!f) return;
    const name = f.name.replace(/[^A-Za-z0-9_.-]+/g, "_").replace(/^[.-]+/, "").slice(-100);
    error.textContent = "Uploading…";
    try { await api("/api/files/" + encodeURIComponent(name), {method: "POST", file: f}); error.textContent = ""; } catch (e) { error.textContent = e.message; }
    picker.value = ""; draw();
  }});
  main.append(h("div", {class: "pagehead"}, h("h1", null, "Files and snapshots")), error,
    h("section", {class: "panel"}, h("div", {class: "row spread"}, h("h2", null, "Captures, reports and logs"), h("button", {type: "button", onclick: () => picker.click()}, "Upload a capture"), picker), files),
    h("section", {class: "panel"}, h("div", {class: "row spread"}, h("h2", null, "Snapshots of the network configuration"), h("a", {class: "button", href: "#/run/snapshot"}, "Take a snapshot")), snaps));
  async function draw() {
    let d;
    try { d = await api("/api/files"); } catch (e) { error.textContent = e.message; return; }
    files.replaceChildren(d.files.length ? table(["Name", {text: "Size", num: true}, "Saved", "Actions"], d.files.map(f => [h("a", {class: "mono", href: "/api/files/" + encodeURIComponent(f.name), download: f.name}, f.name), size(f.size), when(f.modified),
      h("div", {class: "row"}, /\.(pcap|pcapng|cap)$/.test(f.name) && h("button", {type: "button", onclick: () => run("pcap", {file: f.name})}, "Analyse"),
        confirmButton("Delete", "Delete for good?", async () => { try { await api("/api/files/" + encodeURIComponent(f.name), {method: "DELETE"}); } catch (e) { error.textContent = e.message; } draw(); }, {"aria-label": "Delete " + f.name}))]), {label: "Files"})
      : h("p", {class: "dim"}, "None yet. Captures, reports and monitoring logs are kept here."));
    snaps.replaceChildren(d.snapshots.length ? table(null, d.snapshots.map(n => [h("span", {class: "mono"}, n), h("button", {type: "button", onclick: () => run("diff", {old: n})}, "What changed since?")]), {label: "Snapshots"})
      : h("p", {class: "dim"}, "None yet. Take one while the network works; after a fault, compare against it."));
  }
  draw();
}
