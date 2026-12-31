// The SSH side of the Live Terminal: a session in a pane, and the pages where administrators keep connections, logins and open sessions.
import {ago, api, button, can, choose, confirmButton, copy, empty, errorLine, h, input, linkButton, loading, plural, poll, redraw, say, state, table, when} from "/api.js";
import {icon} from "/icons.js";
import {small} from "/termpanes.js";
import {around, clock, fileName, prefs, save} from "/termview.js";

const typedLines = new Map();                         // {connection: what was typed there}; kept until this window is closed
const PROMPT = /^.{0,120}?[$#>%❯]\s+(?=\S)/;
const ENDS = {ended: "Ended by the device", lost: "Connection lost", closed: "Closed", idle: "Closed: nothing was typed", longest: "Closed: the longest time is over", page: "Closed: the page was gone for too long", signout: "Closed: signed out", changed: "Closed: something was changed", terminated: "Ended by an administrator", off: "NetMedic was stopped", moved: "Open in another window", gone: "This session is over"};
const WAITS = [2, 5, 10, 20, 30];

/** c: a connection as the server lists it. open: a session that is open already, to go on with. */
export async function sshPane(bench, c, open = null, quiet = false) {
  const ephemeral = c.id === "shell" || String(c.id).startsWith("quick:");
  const device = {id: c.device, name: c.device_name, ip: c.ip};
  let session = open, began = open ? Date.now() - Math.max(0, bench.now() - open.began) * 1000 : 0, typed = Date.now() - (open ? open.idle * 1000 : 0), queue = "", sending = false, tries = 0, clockwork = 0, wait = 0, gone = false, size = [24, 80], how = "";
  const pane = {kind: "ssh", device, connection: c, title: () => `${c.name} · ${c.device_name || c.ip}`, focus: () => pane.view && pane.view.term.focus(), alive: () => !!session, keep: () => ({kind: "ssh", id: c.id, session: session && session.id}),
    close() { gone = true; clearInterval(clockwork); clearTimeout(wait); if (session) { const id = session.id; session = null; bench.link.drop(id); bench.ask("close", {session: id}).catch(() => {}); } if (pane.view) pane.view.end(); }};
  const past = h("div"), frame = around(bench, pane, {kind: "ssh", download: () => save(fileName(c.name, "txt"), pane.view.text(), "text/plain;charset=utf-8"), extra: [bench.tool("Paste", "clipboard", () => paste()), ...(ephemeral ? [] : [bench.tool("What was typed here", "history", () => history())])]}), bar = h("div", {class: "tw-ended", hidden: true});
  pane.box = frame.box; frame.over.append(past, bar);

  const tick = () => {
    if (!session) return;
    const now = Date.now(), left = session.idle_limit - (now - typed) / 1000, all = session.longest - (now - began) / 1000, least = Math.min(left, all);
    frame.time.textContent = clock((now - began) / 1000) + (least < 60 ? ` · closes in ${Math.max(0, Math.ceil(least))} s${left < all ? " unless you type" : ""}` : "");
    frame.time.classList.toggle("tw-soon", least < 60);
  };
  const connected = () => { frame.state(bench.link.on ? `Connected as ${c.user}` : "NetMedic does not answer; reconnecting…", bench.link.on ? "live" : "wait"); bench.panes.header(); };
  pane.contact = () => { if (session) connected(); };

  async function pump() {                                // one request at a time, so that nothing overtakes anything
    if (sending) return;
    sending = true;
    while (queue && session) {
      let n = Math.min(queue.length, 8000);
      if (n < queue.length && queue.charCodeAt(n - 1) >= 0xd800 && queue.charCodeAt(n - 1) < 0xdc00) n--;          // never cut a letter in two
      const data = queue.slice(0, n), id = session.id;
      queue = queue.slice(n);
      try { await bench.ask("input", {session: id, data}); }
      catch (e) {
        if (e.offline && session) { queue = ""; bench.error("What you typed last may not have arrived."); await new Promise(f => setTimeout(f, 1000)); }
        else { queue = ""; if (session) bench.fail(e); }
      }
    }
    sending = false;
  }
  function input_(data) {
    if (!session) { if (data === "\r" && !bar.hidden) connect(); return; }
    if (!ephemeral && data.includes("\r") && data.length < 3) remember(pane.view.line());
    typed = Date.now(); queue += data; pump();
  }
  function remember(line) {                              // what the device has shown, so never a password
    const text = PROMPT.test(line) ? line.replace(PROMPT, "").trim() : "";
    if (!text) return;
    const list = (typedLines.get(c.id) || []).filter(x => x !== text);
    list.push(text); typedLines.set(c.id, list.slice(-300));
  }
  function history() {
    if (past.firstChild) { past.replaceChildren(); return pane.focus(); }
    const field = h("input", {type: "search", placeholder: "Find a command", "aria-label": "Find a command"}), list = h("div", {class: "tw-past"});
    const draw = () => { const words = field.value.toLowerCase(), found = (typedLines.get(c.id) || []).filter(x => x.toLowerCase().includes(words)).reverse().slice(0, 60); list.replaceChildren(...(found.length ? found.map(x => h("button", {type: "button", class: "mono", onclick: () => { past.replaceChildren(); pane.focus(); pane.view.term.paste(x); }}, x)) : [h("p", {class: "dim small"}, "Nothing yet. Commands are listed here after a prompt such as $, # or >, until you close this window.")])); };
    field.addEventListener("input", draw); field.addEventListener("keydown", ev => { if (ev.key === "Escape") { ev.stopPropagation(); past.replaceChildren(); pane.focus(); } });
    past.replaceChildren(h("div", {class: "tw-form stack tight"}, h("div", {class: "row nowrap"}, field, bench.tool("Close the list", "close", () => { past.replaceChildren(); pane.focus(); })), h("p", {class: "dim small"}, "A click writes the command at the prompt; you press Enter.")
      , list)); draw(); field.focus();
  }
  async function paste() {
    let text = "";
    try { text = await navigator.clipboard.readText(); } catch { return bench.error("The browser does not let this page read the clipboard. Click into the terminal and press Ctrl+V."); }
    ask(text);
  }
  function ask(text) {
    const lines = text.trimEnd().split(/\r?\n/).length, go = () => { past.replaceChildren(); pane.focus(); pane.view.term.paste(text); };
    if (!text) return;
    if (!/[\r\n]/.test(text) || pane.view.term.modes.bracketedPasteMode) return go();
    past.replaceChildren(h("div", {class: "tw-form stack tight", role: "alertdialog", "aria-label": "Paste several lines"}, h("b", null, `Paste ${plural(lines, "line")}? The device runs each of them at once.`), h("pre", null, text.slice(0, 1500)), h("div", {class: "row"}, button("Paste", "clipboard", go, {class: "primary"}), button("Cancel", null, () => { past.replaceChildren(); pane.focus(); }))));
    past.querySelector("button").focus();
  }

  function over(reason, text) {
    if (!session) return;
    const lasted = (Date.now() - began) / 1000; session = null; queue = "";
    frame.state(ENDS[reason] || "Closed", reason === "ended" || reason === "closed" ? "" : "bad"); frame.time.textContent = "lasted " + clock(lasted); frame.time.classList.remove("tw-soon");
    pane.view.term.write(`\r\n\x1b[0m\x1b[90m${text}\x1b[0m\r\n`);
    bench.panes.header();
    if (lasted > 15) tries = 0;
    const byItself = ["lost", "page"].includes(reason) && prefs.again() && !c.asks && lasted > 5 && tries < WAITS.length;          // not after a refused login: devices lock accounts
    if (!byItself) return offer(text);
    let left = WAITS[tries++];
    const count = () => { if (gone || session) return; if (left <= 0) return connect(); offer(`${text} Connecting again in ${left} s.`, true); left--; wait = setTimeout(count, 1000); };
    count();
  }
  function offer(text, waiting) {
    bar.hidden = false;
    bar.replaceChildren(h("span", null, text), h("span", {class: "row"}, small(waiting ? "Now" : "Connect again", "again", connect, {class: "primary"}), waiting && small("Do not", null, () => { clearTimeout(wait); offer(text.replace(/ Connecting again.*/, "")); }), how && linkButton("Check the connection", "settings", "#/terminal/connections?edit=" + c.id, {class: "button tw-small"})));
  }
  const listen = fresh => bench.link.session(session.id, fresh, {bytes: (b, cut) => { if (cut) pane.view.term.write("\r\n\x1b[33m[older output is not kept]\x1b[0m\r\n"); pane.view.term.write(b); }, over});
  async function connect() {
    if (session || gone) return;
    clearTimeout(wait); bar.hidden = true; how = ""; frame.state("Connecting…", "wait"); frame.time.textContent = "";
    try {
      const r = await bench.ask("open", {connection: c.id, page: bench.link.page, rows: size[0], cols: size[1]});
      if (gone) { bench.ask("close", {session: r.session.id}).catch(() => {}); return; }
      session = r.session; bench.keep(); began = typed = Date.now(); connected(); listen(true); resized(...size);
    } catch (e) { frame.state("Not connected", "bad"); how = typeof c.id === "number" ? "yes" : ""; offer(e.message); if (e.status !== 401 && !e.offline) return; bench.fail(e); }
  }
  function resized(rows, cols) { size = [rows, cols]; if (session) bench.ask("resize", {session: session.id, rows, cols}).catch(() => {}); }

  await frame.open({typed: input_, sized: resized, paste});
  frame.body.addEventListener("contextmenu", ev => {
    if (ev.shiftKey || !session || pane.view.term.hasSelection()) return;
    ev.preventDefault();
    paste();
  });
  pane.view.term.textarea.addEventListener("paste", ev => { const text = ev.clipboardData?.getData("text/plain") || ""; if (/[\r\n]/.test(text) && !pane.view.term.modes.bracketedPasteMode) { ev.preventDefault(); ev.stopImmediatePropagation(); ask(text); } }, true);
  size = [pane.view.term.rows, pane.view.term.cols]; clockwork = setInterval(tick, 1000);
  if (session) { connected(); listen(false); resized(...size); } else if (quiet) { frame.state("Not connected"); offer("This session is over."); } else setTimeout(connect);
  return pane;
}

// --- the pages for administrators ------------------------------------------------------------------------------------------------------

const TABS = [["", "Workspace"], ["connections", "Connections"], ["logins", "Logins and keys"], ["sessions", "Active sessions"], ["setup", "SSH setup"]];
export const terminalTabs = here => can("accounts") ? h("nav", {class: "tabs", "aria-label": "Live Terminal"}, TABS.map(([k, t]) => h("a", {href: "#/terminal" + (k && "/" + k), "aria-current": k === here ? "page" : null}, t))) : null;
const ask = (action, more = {}) => api("/api/terminal", {body: {action, ...more}, patience: 70000});
const LEVEL = {ok: "healthy", warn: "attention", bad: "problem", info: "information"};

/** What has to be right before anything here works. */
function hints(d) {
  const out = [];
  if (!d.secure) out.push(["lock", "SSH needs HTTPS. You can look at everything here, but only add, test and open connections over HTTPS.", linkButton("Set up HTTPS", "settings", "#/terminal/setup")]);
  if (!d.on) out.push(["attention", "Saved SSH connections are turned off.", linkButton("Settings", "settings", "#/settings/server")]);
  if (!d.installed) out.push(["problem", "The OpenSSH client is not installed on the server of NetMedic. The Docker image contains it.", null]);
  if (!d.storing) out.push(["attention", "Logins cannot be stored here, because the Python package cryptography is missing. Connections that ask each time work.", null]);
  if (d.problem) out.push(["problem", d.problem, null]);
  return out.map(([pic, text, more]) => h("div", {class: "tw-hint"}, icon(pic, 22), h("span", null, text), more));
}
const people = (d, now, id) => {
  const names = [...new Set([...d.administrators, d.me, ...now.filter(x => x !== "*")])].filter(x => !x.startsWith("~")), all = h("input", {type: "checkbox", id: id + "-all", checked: now.includes("*")}), boxes = names.map((n, i) => [n, h("input", {type: "checkbox", id: `${id}-${i}`, checked: now.includes(n)})]);
  const dim = () => { for (const [, b] of boxes) b.disabled = all.checked; };
  all.addEventListener("change", dim); dim();
  return [() => all.checked ? ["*"] : boxes.filter(([, b]) => b.checked).map(([n]) => n), h("fieldset", {class: "field wide"}, h("legend", null, "Who may use it"), h("div", {class: "checks"}, h("span", {class: "plaincheck"}, all, h("label", {htmlFor: all.id}, "Every administrator")), boxes.map(([n, b]) => h("span", {class: "plaincheck"}, b, h("label", {htmlFor: b.id}, n)))), h("small", null, "Whoever may use it may also change it."))];
};

export function connectionsPage(main, query) {
  const error = errorLine(), top = h("div", {class: "stack"}), editor = h("div"), list = h("div", {class: "stack"}, loading()), search = h("input", {type: "search", id: "tw-q", placeholder: "Name, device, address, user or folder", autocomplete: "off"}), failed = e => { if (e.status !== 401) error.textContent = e.message; };
  let d = null;
  main.append(h("div", {class: "pagehead"}, h("h1", null, "SSH connections"), h("p", {class: "lead"}, "Each one belongs to a device, and only the administrators that you choose can open it.")), terminalTabs("connections"), error, top, editor, h("div", {class: "row bottom"}, h("div", {class: "field"}, h("label", {htmlFor: "tw-q"}, "Search"), search), button("Add a connection", "plus", () => edit(null), {class: "primary"})), list);
  search.addEventListener("input", draw);
  const take = x => { d = x; error.textContent = ""; draw(); };
  const act = f => async ev => { const b = ev && ev.currentTarget; if (b) b.disabled = true; error.textContent = ""; try { await f(); } catch (e) { failed(e); } if (b) b.disabled = false; };

  function row(c) {
    const result = h("div"), star = h("button", {type: "button", class: "tw-tool", "aria-pressed": String(c.favorite), title: c.favorite ? "Remove from the favorites" : "Add to the favorites", "aria-label": `Favorite: ${c.name}`, onclick: act(async () => { await ask("favorite", {id: c.id, on: !c.favorite}); c.favorite = !c.favorite; draw(); })}, icon("star", 18));
    return h("li", {class: "tw-connection", "data-connection": String(c.id)}, h("div", {class: "tw-what"}, c.host ? h("span", {class: "tw-tool"}, icon("folder", 18)) : star, h("span", null, h("b", null, c.name), h("br"), h("span", {class: "dim small"}, c.device_name ? h("a", {href: "#/devices/" + c.device}, c.device_name) : "No device", h("span", {class: "mono"}, ` ${c.user}@${c.ip || "?"}${c.port === 22 ? "" : ":" + c.port}`), ` · ${c.login || (c.kind === "ask" ? "asks for the password" : "asks for the passphrase")}`, c.used ? ` · used ${ago(c.used, d.now)}` : ""), c.why && h("span", {class: "small tw-why"}, h("br"), c.why))),
      h("div", {class: "row"}, !c.why && d.secure && linkButton("Connect", "play", `#/terminal/${c.device}?connect=${encodeURIComponent(c.id)}`, {class: "button tw-small primary"}), !c.host && [small("Test", "pulse", act(() => test(c, result)), {"aria-label": "Test " + c.name}), small("Change", "pencil", () => edit(c), {"aria-label": "Change " + c.name}), confirmButton("Delete", "Delete it?", act(async () => take(await ask("connection-delete", {id: c.id}))), {class: "danger tw-small", "aria-label": "Delete " + c.name})]), result);
  }
  function draw() {
    redraw(top, hints(d));
    const words = search.value.toLowerCase().split(/\s+/).filter(Boolean), found = d.connections.filter(c => words.every(w => [c.name, c.device_name, c.ip, c.user, c.folder].join(" ").toLowerCase().includes(w)));
    const group = (title, rows, open = true) => rows.length ? h("details", {class: "panel tw-folder", open}, h("summary", null, h("b", null, title), h("span", {class: "dim small"}, " " + rows.length)), h("ul", {class: "plainlist"}, rows.map(row))) : null, folders = [...new Set(found.map(c => c.folder))].sort((a, b) => (a === "") - (b === "") || a.localeCompare(b));
    redraw(list, !d.connections.length ? empty("lock", "No connection yet", "Add one for a device. You confirm the key of the device once, and from then on NetMedic only talks to exactly that device.") : !found.length ? h("p", null, "Nothing fits.") : [!words.length && group("Favorites", found.filter(c => c.favorite)), !words.length && group("Used recently", found.filter(c => c.used).sort((a, b) => b.used - a.used).slice(0, 5), false), ...folders.map(f => group(f || "Without a folder", found.filter(c => c.folder === f)))]);
  }
  async function test(c, box) {
    box.replaceChildren(loading("Testing…"));
    let r;
    try { r = await ask("test", {id: c.id}); } catch (e) { box.replaceChildren(h("p", {class: "error", role: "alert"}, e.message)); return; }
    const key = r.key && r.key.state !== "same" && h("div", {class: "tw-key stack tight"}, h("p", null, "The device shows this key: ", h("code", null, r.key.print)), r.key.before && h("p", null, "Confirmed before: ", h("code", null, r.key.before)), h("p", {class: "small dim"}, `Compare it with the device itself, at its console or in its web interface. On Linux: ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`),
      h("div", {class: "row"}, (r.key.state === "changed" ? confirmButton("It really has a new key", "Trust the new key?", act(() => trust()), {}) : button("It is the same, confirm it", "healthy", act(() => trust()), {class: "primary"}))));
    const trust = async () => { await ask("trust", {id: c.id, print: r.key.print}); say("Confirmed"); take(await ask("connections")); const li = list.querySelector(`[data-connection="${c.id}"]`); if (li) await test(d.connections.find(x => x.id === c.id), li.lastElementChild); };
    box.replaceChildren(h("div", {class: "tw-form stack tight", role: "status"}, h("ul", {class: "plainlist"}, r.steps.map(x => h("li", {class: "row nowrap start"}, icon(LEVEL[x.level], 20), h("span", null, h("b", null, x.title), h("br"), h("span", {class: "small"}, x.text))))), key || null));
  }
  function edit(c, device = 0) {
    const v = c || {name: "", folder: "", device, port: 22, user: "", credential: null, people: [d.me], idle: 0, longest: 0}, now = d.devices.find(x => x.id === v.device), label = x => `${x.name} (${x.ip})`;
    const [name, fName] = input("tc-name", "Name", v.name, "", {maxLength: 60, required: true}), [folder, fFolder] = input("tc-folder", "Folder", v.folder, "For example the building. Empty: none.", {maxLength: 60, list: "tc-folders"}), [where, fWhere] = input("tc-device", "Device", now ? label(now) : "", "Begin to type its name. Only known devices with a private address.", {list: "tc-devices", required: true});
    const [user, fUser] = input("tc-user", "User name on the device", v.user, "Not root.", {maxLength: 64, required: true, autocapitalize: "off"}), [port, fPort] = input("tc-port", "Port", v.port, "", {type: "number", min: 1, max: 65535}), logins = d.logins.filter(x => x.usable || x.id === v.credential);
    const [login, fLogin] = choose("tc-login", "Login", [["", "Ask for the password each time"], ...logins.map(x => [String(x.id), `${x.name} (${x.kind === "key" ? "key" : "password"})`]), ...(v.credential && !logins.some(x => x.id === v.credential) ? [[String(v.credential), "Stored by somebody else"]] : [])], v.credential ? String(v.credential) : "", "Stored under Logins and keys.");
    const [idle, fIdle] = input("tc-idle", "End after so many minutes without typing", v.idle, `0: as in the settings (${d.limits.idle}).`, {type: "number", min: 0, max: 1440}), [longest, fLongest] = input("tc-longest", "End after so many minutes in all", v.longest, `0: as in the settings (${d.limits.longest}).`, {type: "number", min: 0, max: 1440}), [who, fWho] = people(d, v.people, "tc-who");
    const wrong = errorLine(), ok = h("button", {class: "primary"}, c ? "Save" : "Save and test"), form = h("form", {class: "panel stack", onsubmit: async ev => {
      ev.preventDefault(); wrong.textContent = "";
      const x = d.devices.find(y => label(y) === where.value.trim()) || d.devices.find(y => y.name.toLowerCase() === where.value.trim().toLowerCase());
      if (!x) { wrong.textContent = "Choose a device from the list."; where.focus(); return; }
      ok.disabled = true;
      try {
        const r = await ask("connection", {...(c ? {id: c.id} : {}), name: name.value, folder: folder.value, device: x.id, port: Number(port.value), user: user.value.trim(), credential: login.value ? Number(login.value) : null, people: who(), idle: Number(idle.value), longest: Number(longest.value)});
        editor.replaceChildren(); take(r); say("Saved");
        const mine = d.connections.find(y => y.id === r.id), li = list.querySelector(`[data-connection="${r.id}"]`);
        if (li) { li.scrollIntoView({block: "center"}); if (!mine.trusted && d.on) await test(mine, li.lastElementChild); }
      } catch (e) { wrong.textContent = e.message; ok.disabled = false; }
    }}, h("h2", null, c ? `Change ${c.name}` : "Add a connection"), h("div", {class: "fields"}, fName, fWhere, fUser, fLogin, fFolder, fPort, fIdle, fLongest, fWho), h("datalist", {id: "tc-devices"}, d.devices.map(x => h("option", {value: label(x)}))), h("datalist", {id: "tc-folders"}, [...new Set(d.connections.map(x => x.folder).filter(Boolean))].map(f => h("option", {value: f}))), wrong, h("div", {class: "row"}, ok, button("Cancel", null, () => editor.replaceChildren())));
    editor.replaceChildren(form); (c ? name : device ? name : where).focus(); form.scrollIntoView({block: "nearest"});
  }
  ask("connections").then(x => { take(x); const c = d.connections.find(y => String(y.id) === query.get("edit")); if (c) edit(c); else if (query.get("new") !== null) edit(null, Number(query.get("new"))); }).catch(e => { list.replaceChildren(); failed(e); });
}

export function loginsPage(main) {
  const error = errorLine(), top = h("div", {class: "stack"}), editor = h("div"), list = h("div", {class: "stack"}, loading()), failed = e => { if (e.status !== 401) error.textContent = e.message; };
  let d = null;
  main.append(h("div", {class: "pagehead"}, h("h1", null, "Logins and keys"), h("p", {class: "lead"}, "Passwords, private keys and passphrases are stored encrypted. No page ever shows them again.")), terminalTabs("logins"), error, top, h("div", {class: "row"}, button("Add a login", "plus", () => edit(null), {class: "primary"})), editor, list);
  const take = x => { d = x; error.textContent = ""; draw(); };
  function draw() {
    redraw(top, hints(d));
    redraw(list, d.logins.length ? table(["Name", "Kind", "Public key", "May be used by", ""], d.logins.map(x => [h("span", null, h("b", null, x.name), h("br"), h("span", {class: "dim small"}, "Changed " + ago(x.changed, d.now), x.broken ? h("span", {class: "tw-why"}, " · has to be entered again") : "")), x.kind === "key" ? x.asks ? "Key, asks for its passphrase" : "Key" : "Password",
      x.public ? h("span", {class: "stack tight"}, h("code", {class: "small"}, x.print), small("Copy the public key", "copy", ev => copy(x.public + " netmedic", ev.currentTarget))) : "–", x.people.includes("*") ? "Every administrator" : x.people.join(", ") || "Nobody",
      h("div", {class: "row"}, small("Change", "pencil", () => edit(x), {"aria-label": "Change " + x.name}), confirmButton("Delete", "Delete it?", async () => { try { take(await ask("login-delete", {id: x.id})); } catch (e) { failed(e); } }, {class: "danger tw-small", "aria-label": "Delete " + x.name}))]), {label: "Logins"}) : empty("lock", "No login yet", "Without one, a connection asks for the password each time. The safest way is a key that NetMedic makes: it never leaves the server."));
  }
  function edit(x) {
    const [name, fName] = input("tl-name", "Name", x ? x.name : "", "For example: network admin of the switches.", {maxLength: 60, required: true}), [kind, fKind] = choose("tl-kind", "Kind", [["make", "New key, made here (safest)"], ["key", "Private key that I have"], ["password", "Password"]], x ? x.kind : "make"), [who, fWho] = people(d, x ? x.people : [d.me], "tl-who");
    const [key, fKey] = input("tl-key", "Private key", "", x ? "Leave it empty to keep the stored one." : "Paste the file, or choose it below. Format: OpenSSH.", {rows: 5, class: "mono"}), [words, fWords] = input("tl-words", "Passphrase of the key", "", "Empty: if the key needs one, the terminal asks each time.", {type: "password", autocomplete: "new-password"}), [password, fPassword] = input("tl-password", "Password", "", x ? "Leave it empty to keep the stored one." : "", {type: "password", autocomplete: "new-password"});
    const file = h("input", {type: "file", "aria-label": "File with the private key", onchange: async () => { const f = file.files[0]; if (f && f.size < 20000) key.value = await f.text(); else if (f) wrong.textContent = "That file is too large for a key."; file.value = ""; }}), wrong = errorLine(), ok = h("button", {class: "primary"}, "Save"), own = h("div", {class: "stack wide"}, fKey, file, fWords);
    const show = () => { own.hidden = kind.value !== "key"; fPassword.hidden = kind.value !== "password"; };
    kind.addEventListener("change", show); show();
    editor.replaceChildren(h("form", {class: "panel stack", autocomplete: "off", onsubmit: async ev => {
      ev.preventDefault(); ok.disabled = true; wrong.textContent = "";
      const body = {name: name.value, kind: kind.value === "password" ? "password" : "key", people: who(), ...(x ? {id: x.id} : {}), ...(kind.value === "make" ? {make: true} : kind.value === "key" ? {key: key.value, passphrase: words.value} : {password: password.value})};
      try { const r = await ask("login", body); key.value = words.value = password.value = ""; editor.replaceChildren(); take(r); say("Saved"); if (kind.value === "make") editor.replaceChildren(h("div", {class: "tw-hint"}, icon("information", 22), h("span", null, "Now put the public key onto the devices: copy it from the list and add it to the account that NetMedic uses there."))); } catch (e) { wrong.textContent = e.message; ok.disabled = false; }
    }}, h("h2", null, x ? "Change " + x.name : "Add a login"), h("div", {class: "fields"}, fName, fKind, fPassword, own, fWho), h("p", {class: "small dim"}, "Whoever may use a stored password could also send it to a device of their own. Share passwords only with people whom you would tell them; keys do not have this problem."), wrong, h("div", {class: "row"}, ok, button("Cancel", null, () => editor.replaceChildren()))));
    name.focus();
  }
  ask("connections").then(take).catch(e => { list.replaceChildren(); failed(e); });
}

export function sessionsPage(main) {
  const error = errorLine(), list = h("div", {class: "stack"}, loading()), failed = e => { if (e.status !== 401) error.textContent = e.message; };
  main.append(h("div", {class: "pagehead"}, h("h1", null, "Active sessions"), h("p", {class: "lead"}, "Every open SSH session of this NetMedic, with whoever opened it. Each one is in the access log.")), terminalTabs("sessions"), error, list);
  let known = "";
  async function load(alive = () => true) {
    const d = await ask("sessions");
    if (!alive()) return;
    error.textContent = "";
    const now = JSON.stringify([d.sessions.map(x => [x.id, x.watched, Math.floor(x.idle / 30)]), Math.floor(d.now / 30)]);
    if (now === known) return;
    known = now;
    redraw(list, d.sessions.length ? [table(["Who", "Connection", "Began", "State", ""], d.sessions.map(x => [h("span", null, h("b", null, x.who), x.own ? " (you)" : "", h("br"), h("span", {class: "dim small mono"}, x.address)), h("span", null, x.name, h("br"), h("span", {class: "dim small"}, h("a", {href: "#/devices/" + x.device}, x.device_name), h("span", {class: "mono"}, ` ${x.user}@${x.ip}`))), h("span", {title: when(x.began)}, ago(x.began, d.now)), x.watched ? x.idle < 60 ? "In use" : `Nothing typed for ${Math.floor(x.idle / 60)} min` : "Its page is gone; ends soon",
      confirmButton("End", "End this session?", async () => { try { await ask("terminate", {session: x.id}); known = ""; await load(); say("Ended"); } catch (e) { failed(e); } }, {class: "danger tw-small", "aria-label": `End the session of ${x.who} to ${x.device_name}`})]), {label: "Active sessions"}), h("p", {class: "dim small"}, `At most ${d.most} at the same time.`)] : empty("lock", "No open session", "Sessions appear here as soon as somebody connects."));
  }
  state.leave = poll(load, 4000, failed);
}
