// The Live Terminal: a workspace with tabs and split panes next to what is known about the device.
// There is one workspace for each window. It goes on while other pages are open, and it ends with signing out.
import {ago, api, button, can, copy, duration, empty, errorLine, h, linkButton, loading, poll, redraw, say, state, when} from "/api.js";
import {badge} from "/devices.js";
import {icon} from "/icons.js";
import {guidedPane} from "/termguide.js";
import {link} from "/termlink.js";
import {divider, layout, small, tool} from "/termpanes.js";
import {connectionsPage, loginsPage, sessionsPage, sshPane, terminalTabs} from "/termssh.js";
import {store, stored} from "/frame.js";
import {readyPage} from "/termready.js";
import {prefs, THEMES} from "/termview.js";

const kept = {get: k => { try { return sessionStorage.getItem(k); } catch { return null; } }, set(k, v) { try { if (v) sessionStorage.setItem(k, v); else sessionStorage.removeItem(k); } catch { /* full, or a private window */ } }};
const mark = (what, id = "") => `term-${what}:${state.me.name}:${id}`;

// --- notes that are not saved yet: kept until they are, also when the page is loaded again ----------------------------------------------

const drafts = new Map();
addEventListener("beforeunload", ev => { if ([...drafts.values()].some(t => t.trim())) { ev.preventDefault(); ev.returnValue = ""; } });
const draftOf = id => drafts.get(id) ?? (kept.get(mark("note", id)) || "");
function draft(id, text) { if (text) drafts.set(id, text); else drafts.delete(id); kept.set(mark("note", id), text); }

// --- the side: what is known about the device of the pane that is used --------------------------------------------------------------------

function about(bench) {
  const box = h("aside", {class: "tw-side", "aria-label": "About the device"}), facts = h("div", {class: "stack"}), writer = h("div"), past = h("div");
  let id = -1, note = null;
  box.append(facts, writer, past);
  const outside = (href, text) => h("a", {class: "button tw-small", href, target: "_blank", rel: "noopener noreferrer"}, icon("arrow", 16), h("span", null, text));
  function draw(d) {
    const x = d.device, row = k => (d.rows.find(r => r.key === k) || {}).value, link_ = name => d.systems.find(s => s.service === name), ip = x.ip || x.address, watched = x.status === "online" || x.status === "offline";
    const list = [["IP address", ip, true], ["MAC address", x.mac, true], ["Manufacturer", row("maker") || x.vendor], ["Model", row("model")], ["Assigned to", row("user")], ["Location", row("location") || x.location], ["Monitoring", x.status_text || x.text], ["Up", d.up ? duration(d.up) : ""], ["Seen", d.checked ? ago(d.checked, d.now) : ""]];
    redraw(facts, h("div", {class: "stack tight"}, h("h2", null, h("a", {href: "#/devices/" + x.id}, x.name)), h("div", {class: "row"}, badge(x), h("span", {class: "dim small"}, d.kind)), !watched && h("p", {class: "dim small"}, "The monitoring does not watch this device.")),
      h("dl", {class: "kv tw-facts"}, list.flatMap(([k, v, mono]) => [h("dt", null, k), h("dd", {class: mono ? "mono" : ""}, v || "–")])), d.device.notes && h("p", {class: "pre tw-always"}, d.device.notes),
      h("div", {class: "row"}, /^\d+(\.\d+){3}$/.test(ip || "") && outside("https://" + ip, "Web interface"), link_("glpi") && outside(link_("glpi").link, "GLPI"), h("a", {class: "button tw-small", href: `#/devices/${x.id}/performance`}, icon("pulse", 16), h("span", null, "Monitoring")), d.may.ticket && h("a", {class: "button tw-small", href: `#/tickets/new?kind=device&ref=${x.id}`}, icon("mail", 16), h("span", null, "Create ticket"))));
    redraw(note.list, d.remarks.length ? h("ul", {class: "plainlist"}, d.remarks.slice(0, 5).map(r => h("li", null, h("span", {class: "dim small"}, `${when(r.time)}, ${r.who}`), h("br"), h("span", {class: "pre"}, r.text)))) : null, d.remarks.length > 5 && h("a", {href: `#/devices/${x.id}/notes`}, "All notes"));
  }
  function notes(key) {
    const text = h("textarea", {id: "tw-note", rows: 4, maxLength: 2000, value: draftOf(key), placeholder: "What you see, and what you tried"}), hint = h("small", {role: "status"}), save = h("button", {class: "tw-small"}, "Save note"), list = h("div"), wrong = errorLine();
    const tell = () => { hint.textContent = text.value.trim() ? "Not saved yet. It is kept in this window until you save it." : "Everybody who may see the devices can read it. Do not write passwords here."; save.disabled = !text.value.trim(); };
    text.addEventListener("input", () => { draft(key, text.value); tell(); });
    const form = h("form", {class: "stack tight", onsubmit: async ev => {
      ev.preventDefault(); const sent = text.value; save.disabled = true; wrong.textContent = "";
      try { await api(`/api/device/${key}/notes`, {body: {text: sent}}); if (text.value === sent) { text.value = ""; draft(key, ""); } say("Note saved"); load(undefined, 0).catch(fail); } catch (e) { wrong.textContent = e.message; }
      tell();
    }}, h("label", {htmlFor: "tw-note"}, h("b", null, "Troubleshooting notes")), text, hint, wrong, h("div", {class: "row"}, save));
    tell(); writer.replaceChildren(form, list);
    return {list};
  }
  async function load(alive = () => true, most = 3000) {
    const key = id;
    if (!key || key < 0) return;
    const [d, runs] = await Promise.all([bench.device(key, most), api(`/api/device/${key}/history?kind=test`).catch(() => ({rows: []}))]);
    if (key !== id || !alive()) return;
    draw(d);
    redraw(past, h("h3", null, "Recent diagnostics"), runs.rows.length ? h("ul", {class: "plainlist tw-runs"}, runs.rows.slice(0, 8).map(r => h("li", null, r.link ? h("a", {href: r.link}, r.title) : r.title, h("br"), h("span", {class: "dim small"}, `${r.text} ${ago(r.time, d.now)}`)))) : h("p", {class: "dim small"}, "None yet."));
  }
  const fail = e => { if (e.status !== 401) redraw(facts, h("p", {class: "error"}, e.message)); };
  return {box, load, show(device) {
    if (device.id === id) return;
    id = device.id; past.replaceChildren();
    if (!id) { note = null; writer.replaceChildren(); redraw(facts, h("h2", null, "NetMedic server"), h("p", null, "The computer or container that NetMedic runs on. Open a device to see what is known about it."), can("devices") && linkButton("Choose a device", "server", "#/devices", {class: "button tw-small"})); return; }
    redraw(facts, h("h2", null, device.name), loading()); note = notes(id); load().catch(fail);
  }, fail};
}

// --- the workspace ------------------------------------------------------------------------------------------------------------------------

let bench = null;
/** Signing out: everything that is open ends, and nothing of it stays on the page. */
export function closeTerminals() { if (bench) { bench.end(); bench = null; } drafts.clear(); }

function workspace() {
  const devices = new Map(), error = errorLine(), names = {0: "NetMedic server"};
  let shift = 0, late = 0, side = stored("term-side") !== "off", ended = false;
  const b = {owner: state.me.name, tool, error: text => { error.textContent = text; }, fail: e => { if (e.status !== 401) error.textContent = e.message; }, copy: (text, el) => copy(text, el),
    ask: (action, more = {}) => api("/api/terminal", {body: {action, ...more}, patience: 30000}), now: () => Date.now() / 1000 + shift, info: id => b.ask("info", {device: id}),
    /** What is known about a device. Whoever asks at the same moment gets the same answer; `most`: how old it may be, in ms. */
    device(id, most = 60000) {
      const old = devices.get(id);
      if (old && Date.now() - old.at < most) return old.answer;
      const answer = api("/api/device/" + id).then(d => { shift = d.now - Date.now() / 1000; names[id] = d.device.name; return d; });
      devices.set(id, {at: Date.now(), answer}); answer.catch(() => devices.delete(id));
      return answer;
    }};
  b.link = link(() => { for (const p of b.panes.all()) if (p.contact) p.contact(); });
  const of = async id => { if (!id) return {id: 0, name: names[0]}; const x = (await b.device(id)).device; return {id, name: x.name, ip: x.ip || x.address}; };
  const keep = () => { clearTimeout(late); late = setTimeout(() => { if (!ended) kept.set(mark("layout"), JSON.stringify(b.panes.keep(p => p.keep()))); }, 200); };

  /** A pane that shows nothing yet, or waits for what will be in it. */
  function blank(device, title, content) {
    const pane = {kind: "choose", device, title: () => title, alive: () => false, close() {}, focus: () => pane.box.querySelector("button:enabled, a, input")?.focus(), keep: () => ({kind: "choose", device}), box: h("section", {class: "tw-pane tw-choose", "aria-label": title}, content)};
    pane.box.addEventListener("focusin", () => { if (b.panes.current() !== pane) b.panes.pick(pane, false); });
    return pane;
  }
  function become(pane, making) {                        // the pane is replaced by what is being made
    pane.box.replaceChildren(loading());
    return making.then(next => { if (b.panes.all().includes(pane)) b.panes.swap(pane, next); else next.close(); return next; }, e => { pane.box.replaceChildren(h("p", {class: "error", role: "alert"}, e.message), h("div", {class: "row"}, small("Close", "close", () => b.panes.remove(pane)))); throw e; });
  }
  const start = (pane, making) => become(pane, making).catch(b.fail);
  b.keep = keep;
  const local = () => sshPane(b, {id: "shell", name: "Local Shell", device: 0, device_name: "Isolated container", ip: "", user: "shell", asks: true});
  b.openLocal = () => start(b.panes.add(blank({id: 0, name: names[0]}, "Local Shell", loading())), local());
  async function quick(pane, body, near) {
    redraw(body, loading());
    try {
      const {devices} = await b.ask("connections");
      const choices = h("select", {"aria-label": "Known device"}, devices.map(d => h("option", {value: d.id, selected: d.id === near.id}, d.name + " · " + d.ip)));
      const user = h("input", {"aria-label": "SSH username", placeholder: "Username", required: true, autocomplete: "off"});
      const port = h("input", {"aria-label": "SSH port", type: "number", min: 1, max: 65535, value: 22, required: true});
      const form = h("form", {class: "row"}, choices, user, port, h("button", {class: "primary", type: "submit"}, "Connect"));
      form.addEventListener("submit", ev => {
        ev.preventDefault();
        const d = devices.find(x => String(x.id) === choices.value), login = user.value.trim();
        if (d) start(pane, sshPane(b, {id: `quick:${d.id}:${d.ip}:${login}:${port.value}`, device: d.id, device_name: d.name, ip: d.ip, user: login, name: "Quick SSH", asks: true}));
      });
      redraw(body, h("h2", null, "Quick SSH"), devices.length ? [h("p", null, "Use a non-root account. Verify the host fingerprint before entering your password. No connection or password is saved."), form] : h("p", null, "Add a known device with a private IP address first."));
      if (b.panes.current() === pane) choices.focus();
    } catch (e) { redraw(body, h("p", {role: "alert"}, e.message)); }
  }
  /** Choose what to open in a new tab or in the other half. */
  function chooser() {
    const near = (b.panes && b.panes.current() || {}).device || {id: 0, name: names[0]}, body = h("div", {class: "stack"}, loading()), pane = blank(near, "New terminal", body);
    b.info(0).then(info => {
      const field = h("input", {type: "search", placeholder: "Device, connection or folder", "aria-label": "Find a connection"}), list = h("div", {class: "stack tight"}), all = info.connections || [], shown = new Set(b.panes.all().map(p => p.keep().session).filter(Boolean)), left = (info.sessions || []).filter(s => !shown.has(s.id));
      const open = c => h("button", {type: "button", class: "tw-offer", disabled: !!c.why, onclick: () => start(pane, sshPane(b, c))}, icon(c.favorite ? "star" : "lock", 18), h("span", null, h("b", null, c.name), h("br"), h("span", {class: "dim small"}, `${c.device_name || "No device"} · ${c.user}@${c.ip}`, c.why ? " · " + c.why : "")));
      const draw = () => { const words = field.value.toLowerCase(), order = c => (c.device === near.id ? 0 : c.favorite ? 1 : c.used ? 2 : 3), found = all.filter(c => [c.name, c.device_name, c.ip, c.folder, c.user].join(" ").toLowerCase().includes(words)).sort((x, y) => order(x) - order(y) || (y.used || 0) - (x.used || 0)).slice(0, 12); redraw(list, found.length ? found.map(open) : h("p", {class: "dim small"}, all.length ? "Nothing fits." : "There is no saved connection yet.")); };
      field.addEventListener("input", draw); draw();
      const why = !info.ssh.may ? null : !info.secure ? "SSH needs HTTPS. Guided diagnostics work without it." : !info.ssh.installed ? "The OpenSSH client is not installed on the server." : !info.ssh.on && !all.length ? "SSH connections are turned off in the settings." : "";
      redraw(body, h("h2", null, "What do you want to open here?"),
        info.ssh.may && h("div", {class: "row"},
          button("Local Shell", "server", () => start(pane, local()), {disabled: !info.ssh.shell}),
          button("Quick SSH", "lock", () => quick(pane, body, near), {disabled: !info.secure || !info.ssh.on || !info.ssh.installed}),
          !info.ssh.shell && h("span", {class: "dim small"}, "Local Shell needs HTTPS, SSH enabled, the shell companion and Allow Local Shell in Diagnostics.")),
        h("h3", null, "Guided diagnostics"), h("div", {class: "row"}, near.id ? button("Diagnostics of " + near.name, "pulse", () => start(pane, guidedPane(b, near)), {class: "primary"}) : null, button("Diagnostics of the server", "server", () => start(pane, guidedPane(b, {id: 0, name: names[0]})), {class: near.id ? "" : "primary"})),
        left.length ? h("div", {class: "stack tight"}, h("h3", null, "Your sessions that are still open"), left.map(s => h("button", {type: "button", class: "tw-offer", onclick: () => start(pane, resume(s, all))}, icon("lock", 18), h("span", null, h("b", null, s.name), h("br"), h("span", {class: "dim small"}, `${s.device_name} · since ${when(s.began)}`))))) : null,
        why === null ? null : h("div", {class: "stack tight"}, h("h3", null, "Saved connections"), why ? h("p", null, why) : [all.length > 6 && field, list], h("div", {class: "row"}, info.ssh.may && !info.secure && linkButton("Set up HTTPS", "lock", "#/terminal/setup", {class: "button tw-small"}), linkButton("Manage connections", "settings", "#/terminal/connections", {class: "button tw-small"}))));
      if (b.panes.current() === pane && !body.contains(document.activeElement) && pane.box.isConnected) pane.focus();
    }).catch(e => { redraw(body, h("p", {class: "error", role: "alert"}, e.message)); });
    return pane;
  }
  const resume = (s, all) => sshPane(b, all.find(c => c.id === s.connection) || {id: s.connection, name: s.name, device: s.device, device_name: s.device_name, ip: s.ip, user: s.user, asks: s.asks}, s);

  const known = about(b);
  b.panes = layout({fresh: chooser, picked: p => { known.show(p.device); lay(); }, changed: keep});

  // --- the bar above
  const bar = h("div", {class: "tw-bar", role: "toolbar", "aria-label": "Workspace"}), sized = h("span", {class: "tw-size", role: "status", "aria-label": "Font size"}), grow = n => { prefs.set("size", Math.min(28, Math.max(9, prefs.size() + n))); sized.textContent = prefs.size(); };
  const theme = h("select", {"aria-label": "Colors", title: "Colors", onchange: () => prefs.set("theme", theme.value)}, Object.entries(THEMES).map(([k, [name]]) => h("option", {value: k, selected: k === prefs.theme()}, name)));
  const again = h("input", {type: "checkbox", id: "tw-again", checked: prefs.again(), onchange: () => prefs.set("again", again.checked ? "on" : "off")});
  const box = h("div", {class: "tw-bench"}), left = h("div", {class: "tw-half tw-left"}, known.box), right = h("div", {class: "tw-half"}, error, b.panes.box);
  let ratio = Math.min(.6, Math.max(.15, Number(stored("term-ratio")) || .27));
  const put = x => { ratio = x; left.style.flexGrow = x; right.style.flexGrow = 1 - x; store("term-ratio", x.toFixed(3)); }, border = divider(true, "Move the border between the device and the terminals", () => ratio, put);
  const aside = tool("Show or hide the device", "sidebar", () => { side = !side; store("term-side", side ? "on" : "off"); lay(); }), lay = () => { const localTab = b.panes.current()?.connection?.id === "shell";
    aside.disabled = localTab;
    left.hidden = border.hidden = localTab || !side;
    right.style.flexGrow = left.hidden ? 1 : 1 - ratio;
    aside.setAttribute("aria-pressed", String(!left.hidden)); };
  const full = tool("Full screen", "full", async () => { try { if (document.fullscreenElement) await document.exitFullscreen(); else { await box.requestFullscreen(); if (navigator.keyboard && navigator.keyboard.lock) navigator.keyboard.lock(["Escape"]).catch(() => {}); } } catch { b.error("The browser does not allow full screen here."); } });
  box.addEventListener("fullscreenchange", () => { const on = document.fullscreenElement === box; full.setAttribute("aria-pressed", String(on)); full.title = on ? "Leave full screen (hold Esc)" : "Full screen"; });
  sized.textContent = prefs.size(); put(ratio); lay();
  bar.append(aside, h("span", {class: "tw-gap"}), tool("Smaller text", "minus", () => grow(-1)), sized, tool("Larger text", "plus", () => grow(1)), theme, h("span", {class: "plaincheck"}, again, h("label", {htmlFor: "tw-again"}, "Reconnect by itself")), full);
  box.append(bar, h("div", {class: "tw-main"}, left, border, right));

  return Object.assign(b, {box, known,
    /** Begin with what was open before the page was loaded again. */
    async begin(device) {
      let saved = [];
      try { saved = JSON.parse(kept.get(mark("layout")) || "[]"); } catch { /* begin anew */ }
      if (!saved.length && !can("accounts")) return;
      // Fetch once for the toolbar and the initial pane. Restoring saved SSH tabs needs all connections.
      const key = saved.length ? 0 : device, info = await b.info(key), all = info.connections || [], waiting = [];
      if (info.ssh.shell) {
        const first = h("input", {type: "checkbox", checked: stored(mark("default")) === "shell"});
        first.addEventListener("change", () => {
          store(mark("default"), first.checked ? "shell" : "guided");
          if (first.checked && state.mode === "advanced" && !b.panes.all().some(p => p.connection?.id === "shell")) b.openLocal();
        });
        bar.insertBefore(small("Local Shell", "server", b.openLocal), aside.nextSibling);
        bar.insertBefore(h("label", {class: "plaincheck small"}, first, "Default in Advanced"), bar.querySelector(".tw-gap"));
        b.defaultShell = () => first.checked && state.mode === "advanced";
      }
      if (!saved.length) return info;
      b.panes.restore(saved, k => {
        const c = k.kind === "ssh" && all.find(x => x.id === k.id), s = k.kind === "ssh" && (info.sessions || []).find(x => x.id === k.session);
        if (k.kind === "choose" || (k.kind === "ssh" && !c && !s)) return null;
        const pane = blank(k.device || {id: (c || s).device, name: (c || s).device_name}, k.kind === "ssh" ? (c || s).name : "Guided · " + k.device.name, loading());
        waiting.push([pane, () => k.kind === "ssh" ? s ? resume(s, all) : sshPane(b, c, null, true) : guidedPane(b, k.device, k.device.id === key ? info : null)]);
        return pane;
      });
      await Promise.all(waiting.map(([pane, make]) => become(pane, make()).catch(() => {})));
      return key === device ? info : null;
    },
    async guided(id, initial) {
      const there = b.panes.all().find(p => p.kind === "guided" && p.device.id === id);
      if (there) { b.panes.pick(there); return there; }
      return become(b.panes.add(blank({id, name: names[id] || "…"}, "Guided", loading())), of(id).then(d => guidedPane(b, d, initial)));
    },
    async connect(id, initial) {
      const info = initial || await b.info(0), c = (info.connections || []).find(x => String(x.id) === id);
      if (!c) throw new Error("This connection does not exist, or it is not shared with you.");
      if (c.why) throw new Error(c.why + ".");
      return become(b.panes.add(blank({id: c.device, name: c.device_name, ip: c.ip}, c.name, loading())), sshPane(b, c));
    },
    end() { ended = true; clearTimeout(late); for (const p of b.panes.all()) p.close(); b.link.end(); box.remove(); }});
}

export async function terminalPage(main, id, query) {
  if (id === "setup") { if (can("accounts")) readyPage(main, terminalTabs("setup")); else main.append(h("h1", null, "Only administrators can open this page")); return; }
  main.classList.add("full");
  if (!state.me.settings.terminal) {
    main.append(h("div", {class: "pagehead"}, h("h1", null, "Live Terminal is off")), empty("lock", "Turned off by default", "An administrator can turn it on under Settings, Server, Diagnostics.", can("settings") && h("span", {class: "row"}, linkButton("Open the settings", "settings", "#/settings/server"), can("accounts") && linkButton("SSH setup", "lock", "#/terminal/setup"))));
    return;
  }
  const manage = {connections: connectionsPage, logins: loginsPage, sessions: sessionsPage}[id];
  if (manage) { if (can("accounts")) manage(main, query); else main.append(h("h1", null, "Only administrators can open this page")); return; }
  if (bench && bench.owner !== state.me.name) closeTerminals();
  const fresh = !bench, b = bench = bench || workspace(), key = /^\d+$/.test(id || "") ? Number(id) : 0;
  let shown = true;
  main.append(h("div", {class: "row spread"}, h("h1", null, "Live Terminal"), h("span", {class: "dim small tw-help"}, "Shift+F6 leaves a terminal · Ctrl+Shift+F searches")), ...[terminalTabs("")].filter(Boolean), b.box);
  const stop = poll(alive => b.known.load(alive), 15000, b.known.fail);
  state.leave = () => { shown = false; stop(); if (document.fullscreenElement) document.exitFullscreen().catch(() => {}); b.box.remove(); };
  b.error("");
  try {
    const initial = fresh ? await b.begin(query.get("connect") ? 0 : key) : null;
    if (!shown) return;
    const connect = query.get("connect"), run = query.get("ping") ? "ping" : query.get("run");
    if (connect || run) history.replaceState(null, "", "#/terminal" + (key ? "/" + key : ""));          // loading the page again does not run it again
    if (connect) await b.connect(connect, initial);
    else if (!key && !run && !b.panes.size() && b.defaultShell?.()) await b.openLocal();
    else if (run || !b.panes.size() || (key && !b.panes.all().some(p => p.device.id === key))) { const p = await b.guided(key, initial); if (run === "quick") p.preset("quick"); else if (run) p.run([run]); }
    else if (key && b.panes.current().device.id !== key) b.panes.pick(b.panes.all().find(p => p.device.id === key));
    else b.panes.current().focus();
  } catch (e) { b.fail(e); }
}
