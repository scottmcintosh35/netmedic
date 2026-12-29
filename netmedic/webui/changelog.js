// The history of changes: what was different from one moment to the next, and where that is known from.
import {api, button, can, choose, empty, errorLine, h, linkButton, loading, pager, plural, queryText, redraw, state, table, when} from "/api.js";
import {icon} from "/icons.js";
import {chosenFilters, dayField, kit} from "/tablekit.js";

const KEYS = ["q", "kind", "basis", "source", "severity", "location", "department", "device", "from", "to", "sort", "page"], SIGN = {problem: "problem", attention: "attention", information: "info"};
export const changeTabs = here => can("devices") ? h("nav", {class: "tabs second", "aria-label": "What Changed?"}, [["changes", "Compared with a good time"], ["changes/history", "History of changes"], ["changes/addresses", "Addresses"]].map(([p, t]) => h("a", {href: "#/" + p, "aria-current": p === here ? "page" : null}, t))) : "";

export async function historyPart(main, query) {
  const {f, keep} = chosenFilters("changes", KEYS, query), error = errorLine(), filters = h("div", {class: "filters", role: "search"}), above = h("div"), rows = h("div", {class: "stack"}, loading("Reading the history…"));
  let d = null, turn = 0, wait = null, lists = "";
  const failed = e => { if (e.status !== 401) error.textContent = e.message; }, go = (later = 0) => { f.page = ""; clearTimeout(wait); wait = setTimeout(() => load().catch(failed), later); };
  const cols = kit("changes", [
    ["what", "What", r => h("span", {class: "row nowrap start"}, icon(SIGN[r.severity], 18), h("span", null, h("b", null, r.device ? h("a", {href: "#/devices/" + r.device}, r.name) : r.name || "NetMedic"), h("span", {class: "dim small"}, h("br"), r.part), r.text && h("span", {class: "dim small"}, h("br"), r.text))), {sort: "name", first: "up"}],
    ["before", "Before", r => r.before || "–", {}],
    ["after", "After", r => r.after ? h("b", null, r.after) : "–", {}],
    ["time", "When", r => when(r.time), {sort: "time"}],
    ["source", "Known from", r => h("span", null, r.source_text, h("span", {class: "dim small"}, h("br"), r.basis === "observed" ? "Observed" : "Done in NetMedic")), {sort: "source", first: "up"}],
    ["who", "Who", r => r.who || h("span", {class: "dim"}, "Not known"), {sort: "who", first: "up"}],
    ["incidents", "Outage at that time", r => (r.incidents || []).length ? r.incidents.map((n, i) => [i > 0 && ", ", h("a", {href: "#/incidents/" + n}, "No. " + n)]) : "–", {}],
    ["location", "Location", r => r.location || "–", {sort: "location", first: "up", off: true}],
    ["department", "Department", r => r.department || "–", {off: true}],
    ["kind", "Kind", r => r.kind_text, {sort: "kind", first: "up", off: true}],
  ], () => draw());
  const save = kind => h("a", {class: "button", download: "changes." + kind, "data-file": kind}, icon("download", 18), h("span", null, kind.toUpperCase())), files = [save("csv"), save("json")];
  main.append(error, h("section", {class: "panel"}, filters, above, rows));
  function build() {
    const c = d.choices, same = list => list.map(x => [x, x]), search = h("input", {type: "search", id: "h-q", value: f.q, placeholder: "Device, value, port or person", autocomplete: "off", oninput: () => { f.q = search.value.trim(); go(300); }}), pick = (k, label, options) => { const [e, box] = choose("h-" + k, label, [["", "All"], ...options], f[k]); e.addEventListener("change", () => { f[k] = e.value; go(); }); return box; };
    filters.replaceChildren(...[h("div", {class: "field grow"}, h("label", {htmlFor: "h-q"}, "Search"), search), pick("kind", "Kind", c.kinds), pick("basis", "Observed or done here", c.bases), pick("source", "Known from", c.sources), pick("severity", "Weight", c.severities), c.locations.length && pick("location", "Location", same(c.locations)), c.departments.length && pick("department", "Department", same(c.departments)), dayField("h-from", "From", Number(f.from), false, v => { f.from = v; go(); }), dayField("h-to", "Until", Number(f.to), true, v => { f.to = v; go(); })].filter(Boolean));
  }
  const filtered = () => KEYS.some(k => f[k] && !["sort", "page"].includes(k));
  function draw() {
    redraw(above, h("div", {class: "row spread"}, h("span", {role: "status"}, plural(d.total, "change"), f.device && [" of ", h("b", null, (d.rows.find(r => String(r.device) === f.device) || {name: "one device"}).name)]), h("span", {class: "row"}, filtered() ? button("Clear the filters", "close", () => { for (const k of KEYS) if (k !== "sort") f[k] = ""; build(); go(); }, {class: "small"}) : null, files)));
    redraw(rows, d.rows.length ? [cols.chooser, table(cols.heads(f.sort || "-time", sort => { f.sort = sort; go(); }), d.rows.map(cols.cells), {label: "History of changes", class: cols.wide() ? "wide" : ""}), pager(d, p => { f.page = p; load().catch(failed); })]
      : filtered() ? empty("search", "Nothing fits", "Try fewer words, another kind or a longer time.") : empty("compare", "Nothing has changed yet", "From now on, NetMedic compares what it reads with what it has read before, and writes the difference down here.", can("alerts") && linkButton("What is recorded", "settings", "#/settings/outages")));
  }
  async function load() {
    const mine = ++turn, x = await api("/api/trail" + queryText({...f, page: Number(f.page) || ""})); if (mine !== turn) return;
    d = x; error.textContent = ""; keep("changes/history"); for (const a of files) a.href = "/api/trail/export" + queryText({...f, page: "", format: a.dataset.file});
    const have = JSON.stringify(d.choices); if (have !== lists) { lists = have; if (!filters.contains(document.activeElement)) build(); } draw();
  }
  state.leave = () => clearTimeout(wait);
  await load();
}
