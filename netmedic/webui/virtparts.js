// What the pages about the virtualization and about Cisco Meraki have in common: bars, lists with filters, curves, and the notes about values that are old.
import {advanced, ago, api, bits, button, choose, duration, empty, errorLine, h, linkButton, loading, msText, pager, plural, poll, queryText, redraw, s, size, state, statusIcon, table, when} from "/api.js";
import {trend} from "/charts.js";
import {store, stored} from "/frame.js";
import {chosenFilters, kit} from "/tablekit.js";

const HEALTH = [["problem", "Problem"], ["attention", "Attention"], ["healthy", "Healthy"], ["untested", "Not known"]];
export const none = v => v === null || v === undefined || v === "";
const digits = v => v >= 100 || v % 1 === 0 ? String(Math.round(v)) : v.toFixed(1);
export const pct = v => none(v) ? "–" : (v > 0 && v < .1 ? "<0.1" : digits(v)) + "%";
export const bytes = v => none(v) ? "–" : size(Math.max(0, v));
export const rate = v => none(v) ? "–" : size(Math.max(0, v)) + "/s";
export const unitText = unit => ({"%": pct, B: bytes, "B/s": rate, ms: msText, x: v => v.toFixed(1) + " times", "/s": v => digits(v) + "/s", W: v => digits(v) + " W", "kbit/s": v => bits(v * 1000)})[unit] || (v => digits(v));
/** A share as a bar with its number. It gets another color, and a sign of its own, from the two limits on. */
export function bar(v, more = "", warn = 80, bad = 92) {
  if (none(v)) return "–";
  const level = v >= bad ? "problem" : v >= warn ? "attention" : "healthy";
  return h("span", {class: "vbar"}, h("span", {class: "row nowrap spread"}, h("b", null, pct(v)), level !== "healthy" && statusIcon(level, 15)), s("svg", {viewBox: "0 0 100 6", preserveAspectRatio: "none", "aria-hidden": "true"}, s("rect", {class: "vtrack", width: 100, height: 6, rx: 1}), s("rect", {class: "vfill " + level, width: Math.min(100, Math.max(0, v)), height: 6, rx: 1})), more && h("span", {class: "dim small barnote"}, more));
}
export const mark = (status, text) => h("span", {class: "badge " + (status === "untested" ? "" : status)}, statusIcon(status, 16), text);
/** The state of a row. What was read too long ago says so. */
export const stateOf = r => h("span", null, mark(r.status, r.state), r.stale && h("span", {class: "dim small"}, h("br"), "Old values"));
export const outside = (url, text = "Open in Proxmox") => url ? h("a", {class: "button", href: url, target: "_blank", rel: "noopener noreferrer"}, text) : null;
export const guestLink = r => h("a", {href: "#/virtual/guests/" + r.id}, r.name);
export const kindName = t => t === "lxc" ? "Container" : "Virtual machine";
export const sure = v => v === null || v === undefined ? "Not known" : v ? "Yes" : "No";
export const fact = (k, v, help) => none(v) ? null : h("div", null, h("dt", null, k, help || null), h("dd", null, v));
export const facts = (...rows) => h("dl", {class: "facts"}, rows);
export const tile = (title, value, more, status) => h("article", {class: "tile"}, h("p", {class: "dim"}, title), h("p", {class: "big row nowrap start"}, status && status !== "healthy" && statusIcon(status, 22), h("span", {class: "grow"}, value)), more && h("div", {class: "dim small"}, more));
export const panel = (title, text, ...kids) => h("section", {class: "panel"}, h("h2", null, title), text && h("p", {class: "dim"}, text), ...kids);

/** What cannot be read now, above every page. It never hides what is still known. */
export const staleNote = d => (d.stale || []).length ? h("div", {class: "notebox attention", role: "status"}, d.stale.map(x => h("p", {class: "row nowrap start"}, statusIcon("attention", 20), h("span", null, h("b", null, x.title ? `${x.name}: ${x.title}. ` : x.name + " cannot be read now. "), x.about && x.about + " ", x.worked ? `What you see is from ${when(x.worked)}. ` : x.title ? "" : "It has never worked. ", x.error || "", d.may && [" ", h("a", {href: "#/settings/connections?show=" + x.id.split("-")[0]}, "Look at the connection")])))) : d.sync && d.sync.progress && d.sync.progress.first ? h("p", {class: "row nowrap start", role: "status"}, statusIcon("running", 20), h("span", null, h("b", null, `${d.sync.text}, ${d.sync.progress.percent}%. `), `${d.sync.about} Now: ${d.sync.progress.operation}.`)) : null;
export function nothingYet(d, kind = "pve") {
  const what = {pve: "Proxmox VE", pbs: "Proxmox Backup Server", meraki: "Cisco Meraki"}[kind], begun = kind === "meraki" && d.on;
  if (begun) return h("section", {class: "panel"}, empty("waiting", d.sync ? d.sync.text : "The first reading is not finished yet", "NetMedic asks slowly, so that it does not take the requests away from other programs. In a large organization this takes a few minutes."));
  return h("section", {class: "panel"}, empty("server", `${what} is not connected yet`, d.may ? "NetMedic only reads. The guide shows how to make a key that can do nothing else." : "An administrator can connect it under Settings > Connections.", d.may && linkButton("Set up a connection", "settings", "#/settings/connections?show=" + kind), linkButton("Read the guide", "help", "#/help?q=" + (kind === "meraki" ? "Cisco%20Meraki" : "virtualization"))));
}

export const eventRows = (events, most = 8) => events.length ? h("ul", {class: "plainlist virtevents"}, events.slice(0, most).map(e => h("li", {class: "row nowrap start"}, statusIcon(e.severity === "information" ? e.expected === 0 ? "attention" : "healthy" : e.severity, 18),
  h("span", null, h("b", null, e.what + ": "), e.part ? h("a", {href: "#/virtual/part/" + e.part}, e.name) : e.name, ". ", e.text, h("span", {class: "dim small"}, h("br"), when(e.time), e.cluster && e.cluster !== e.name ? ` · ${e.cluster}` : "", e.expected === 0 ? " · Nobody ordered it" : e.expected === 1 ? " · Ordered" : ""))))) : h("p", {class: "dim"}, "Nothing has happened.");
export const taskRows = (rows, now, label = "Tasks") => rows.length ? table(["Task", "Where", "By", "Began", {text: "Took", num: true}, "Result"], rows.map(t => [t.what, h("span", null, t.node || t.cluster, t.node && h("span", {class: "dim small"}, h("br"), t.cluster)), t.user, when(t.start), t.seconds === null ? duration(Math.max(0, now - t.start)) + " so far" : duration(Math.max(1, t.seconds)),
  h("span", {class: "row nowrap start"}, statusIcon(t.status === "running" ? "waiting" : t.status, 18), h("span", null, t.status === "running" ? "Running" : t.status === "healthy" ? "It worked" : t.text))]), {label}) : h("p", {class: "dim"}, "None.");

/** The same where there is little room. */
export const taskList = (rows, now) => rows.length ? h("ul", {class: "plainlist"}, rows.map(t => h("li", {class: "row nowrap start"}, statusIcon(t.status === "running" ? "waiting" : t.status, 18), h("span", {class: "grow"}, h("b", null, t.what), t.status === "running" ? ": running" : t.status === "healthy" ? "" : ": " + t.text, h("span", {class: "dim small"}, h("br"), `${when(t.start)} · ${duration(Math.max(1, t.seconds === null ? now - t.start : t.seconds))} · ${t.node || t.cluster}${t.user ? " · " + t.user : ""}`))))) : h("p", {class: "dim"}, "None.");

/** The curves of one part. metrics: [[key, name, unit]] */
export function curves(id, metrics, first, area = "virtual") {
  const chart = h("div", {class: "chart"}), rest = h("div"), error = errorLine(), ranges = [["24h", "24 hours"], ["7d", "7 days"], ["30d", "30 days"], ["90d", "90 days"], ["1y", "One year"]];
  let metric = metrics.some(m => m[0] === first) ? first : metrics[0][0], range = stored("virt-range") || "7d", turn = 0;
  const [pick, field] = choose(`c-${id}`, "What", metrics.map(m => [m[0], m[1]]), metric); pick.addEventListener("change", () => { metric = pick.value; load(); });
  const spans = h("span", {class: "segments", role: "group", "aria-label": "Time"}, ranges.map(([k, t]) => h("button", {type: "button", "aria-pressed": k === range, onclick: ev => { range = k; store("virt-range", k); for (const b of spans.children) b.setAttribute("aria-pressed", b === ev.currentTarget); load(); }}, t)));
  async function load() {
    const mine = ++turn;
    try {
      const d = await api(`/api/${area}/history` + queryText({part: id, metric, range})); if (mine !== turn || !chart.isConnected) return;
      error.textContent = ""; const text = unitText(d.unit), values = d.points.map(p => p.v);
      if (d.points.length < 2) { redraw(chart, h("p", {class: "dim"}, "There are not enough values for a curve yet. NetMedic keeps one for each hour, from the moment on when the connection was made.")); redraw(rest); return; }
      trend(chart, d.points, text, `${d.name}, ${d.label}`);
      redraw(rest, facts(fact("Mean", text(values.reduce((a, b) => a + b, 0) / values.length)), fact("Highest", text(Math.max(...d.points.map(p => p.top)))), fact("Lowest mean", text(Math.min(...values))), fact("Each point is", d.step > 3600 ? "one day" : "one hour")),
        h("details", null, h("summary", null, "As a table"), h("div", {class: "scroll tall"}, table(["When", {text: "Mean", num: true}, {text: "Highest", num: true}], [...d.points].reverse().map(p => [when(p.t), text(p.v), text(p.top)]), {label: d.label}))));
    } catch (e) { if (e.status !== 401) error.textContent = e.message; }
  }
  setTimeout(load);
  return h("section", {class: "panel", "data-curves": id}, h("div", {class: "row spread"}, h("h2", null, "Performance over time"), spans), field, error, chart, rest);
}

/** A list with a search, filters, columns that can be chosen, and pages. o: {area, name, path, columns, filters, lead, extra, more, kind, wrap} */
export async function listPage(box, query, o) {
  const cloud = o.area === "meraki", area = o.area || "virtual", short = o.name.replace(/^(virt|meraki)-/, "");
  const keys = ["q", ...(cloud ? ["org", "net"] : ["cluster"]), "place", "health", ...(o.filters || []).map(f => f[0]), "sort", "page"], {f, keep} = chosenFilters(o.name, keys, query), error = errorLine(), note = h("div"), above = h("div", {class: "stack"}), search = h("div", {class: "filters", role: "search"}), found = h("div", {class: "dim", role: "status"}), rows = h("div", {class: "stack"}, loading());
  let d = null, turn = 0, wait = null, lists = "", known = "";
  const failed = e => { if (e.status !== 401) error.textContent = e.message; }, go = (later = 0) => { f.page = ""; clearTimeout(wait); wait = setTimeout(() => load().catch(failed), later); }, cols = kit(o.name, o.columns, () => draw());
  box.append(error, note, above, search, found, rows);
  function build() {
    const q = h("input", {type: "search", id: "v-q", value: f.q, placeholder: o.hint || "Name, number, address or tag", autocomplete: "off", oninput: () => { f.q = q.value.trim(); go(300); }}), c = d.choices;
    const pick = (k, label, options, least = 2) => { if (options.length < least && !f[k]) return null; const [e, b] = choose("v-" + k, label, [["", "All"], ...options], f[k]); e.addEventListener("change", () => { f[k] = e.value; go(); }); return b; }, same = l => l.map(x => [x, x]);
    search.replaceChildren(...[h("div", {class: "field grow"}, h("label", {htmlFor: "v-q"}, "Search"), q), cloud ? pick("org", "Organization", c.orgs) : pick("cluster", o.kind === "any" ? "System" : "Cluster", o.kind === "any" ? [...c.clusters, ...c.servers] : c.clusters), cloud && pick("net", "Network", c.nets), pick("place", "Location", same(c.places)), o.health !== false && pick("health", "State", o.health || c.health || HEALTH), ...(o.filters || []).map(([k, label, options]) => { const l = options(d); return l && pick(k, label, l, 1); })].filter(Boolean));
  }
  const filtered = () => keys.some(k => f[k] && !["sort", "page"].includes(k));
  function draw() {
    redraw(note, staleNote(d));
    if (o.above) redraw(above, o.above(d, reload));
    const file = o.file ? h("a", {class: "button small", id: "v-file", href: `/api/${area}/${o.path}/export` + queryText({...o.fixed, ...f, page: ""}), download: ""}, "Table (CSV)") : null;
    redraw(found, h("div", {class: "row spread"}, h("span", null, plural(d.total, o.word || "entry")), file));
    redraw(rows, d.rows.length ? [cols.chooser, cols.sized(table(cols.heads(f.sort || o.sort || "name", sort => { f.sort = sort; go(); }), d.rows.map(cols.cells), {label: o.label, class: cols.look()})), pager(d, page => { f.page = page; load().catch(failed); })]
      : filtered() ? empty("search", "Nothing fits", "Try fewer words or another filter.", button("Clear the filters", null, () => { for (const k of keys) f[k] = ""; build(); go(); })) : empty(o.icon || "server", o.empty || "There is nothing here", o.emptyText || "As soon as something is reported, it appears here."));
  }
  const reload = () => load().catch(failed);
  async function load(alive = () => true) {
    const mine = ++turn, x = await api(`/api/${area}/${o.path}` + queryText({...o.fixed, ...f, page: Number(f.page) || ""})); if (!alive() || mine !== turn) return;
    error.textContent = ""; keep(area + "/" + short);
    if (cloud && !x.ready) { search.replaceChildren(); redraw(found); redraw(rows, nothingYet(x, "meraki")); return; }
    if (cloud) { /* there is only one connection */ } else if (o.kind === "pbs" ? !x.pbs : o.kind === "any" ? !x.pve && !x.pbs : !x.pve) { search.replaceChildren(); redraw(found); redraw(rows, nothingYet(x, o.kind === "pbs" ? "pbs" : "pve")); return; }
    const now = JSON.stringify({...x, now: Math.floor(x.now / 60)}), have = JSON.stringify([x.choices, x.kinds, x.types]); if (now === known || cols.busy()) return; known = now;
    d = x; if (have !== lists) { lists = have; if (!search.contains(document.activeElement)) build(); } draw();
  }
  try { await load(); } catch (e) { failed(e); redraw(rows); }
  const stop = poll(load, 30000, failed); state.leave = () => { stop(); clearTimeout(wait); };
}

/** Loads something, shows it, and does so again every half minute. make(d, reload) gives the elements. */
export async function livePage(box, path, make, ms = 30000, query = () => "", area = "virtual") {
  const error = errorLine(), body = h("div", {class: "stack"}, loading()); let known = "", wanted = false;
  const failed = e => { if (e.status !== 401) { error.textContent = e.message; if (!known) redraw(body); } };
  const load = async (alive = () => true) => {
    const d = await api(`/api/${area}` + path + query()); if (!alive()) return; error.textContent = "";
    const now = JSON.stringify({...d, now: Math.floor(d.now / 60)});
    if (now === known && !wanted || known && !wanted && body.contains(document.activeElement) && /^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement.tagName)) return;
    known = now; wanted = false; const open = [...body.querySelectorAll("details[open][data-keep]")].map(e => e.dataset.keep); body.replaceChildren(...[staleNote(d), ...[make(d, () => { wanted = true; return load(); })].flat(3)].filter(Boolean)); for (const e of body.querySelectorAll("details[data-keep]")) if (open.includes(e.dataset.keep)) e.open = true;
  };
  box.append(error, body); try { await load(); } catch (e) { failed(e); }
  const stop = poll(load, ms, failed); state.leave = stop;
}

/** The device that a guest or a node is, and how to say that it is another one. */
export function deviceBox(d, path, reload, area = "virtual") {
  const error = errorLine(), place = h("span"), x = d.linked, save = async device => { error.textContent = ""; try { await api(`/api/${area}/${path}/${d.id}/device`, {body: {device}}); await reload(); } catch (e) { error.textContent = e.message; } };
  const change = async () => { try { const list = (await api("/api/devices?brief=1")).devices.filter(y => y.state === "known"), [e, b] = choose("v-device", "Device", [["", "None of them"], ...list.map(y => [String(y.id), y.name])], x ? String(x.id) : ""); redraw(place, h("div", {class: "row"}, b, button("Save", null, () => save(e.value ? Number(e.value) : null), {class: "primary"}))); e.focus(); } catch (e) { error.textContent = e.message; } };
  return panel("The same device in NetMedic", x ? "" : "It is not joined with a device of your list. Joined, both share their place on the map, their incidents and their tickets.", x && facts(fact("Device", h("a", {href: "#/devices/" + x.id}, x.name)), fact("Address", x.address), fact("Location", x.location), fact("Department", x.department), x.why && fact("Joined by", x.why), (x.elsewhere || []).length > 0 && fact("Also in", h("span", null, x.elsewhere.map((y, i) => [i > 0 && ", ", y.url ? h("a", {href: y.url, target: "_blank", rel: "noopener noreferrer"}, y.name) : y.name])))),
    x && h("a", {href: "#/devices/" + x.id}, "Hardware, ports and more on the page of the device"), d.edit && h("div", {class: "row"}, button(x ? "Choose another one" : "Choose the device", null, change)), place, error);
}
export const seen = (t, now) => t ? h("span", {title: when(t)}, ago(t, now)) : "–";
export const detailed = () => state.mode !== "simple" || advanced();
