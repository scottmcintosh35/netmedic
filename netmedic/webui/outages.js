// Outages: what is going on, what is probably behind it, how much is affected, and who takes care of it.
import {api, button, choose, duration, empty, errorLine, h, linkButton, linked, loading, monitorTabs, pager, plural, poll, queryText, redraw, state, statusIcon, table, when} from "/api.js";
import {explain} from "/help.js";
import {icon} from "/icons.js";
import {stateBadge} from "/incidents.js";
import {severityBadge, sureBadge} from "/outageview.js";
import {chosenFilters, dayField, kit} from "/tablekit.js";

const KEYS = ["view", "q", "severity", "location", "department", "category", "assignee", "from", "to", "sort", "page"];
const some = (list, n = 2) => list.length ? list.slice(0, n).join(", ") + (list.length > n ? ` and ${list.length - n} more` : "") : "–";

export async function outagesPage(main, _, query) {
  const {f, keep} = chosenFilters("outages", KEYS, query), error = errorLine(), sums = h("div", {class: "tiles four"}, loading()), filters = h("div", {class: "filters", role: "search"}), found = h("div"), rows = h("div", {class: "stack"});
  let d = null, turn = 0, wait = null, known = "", lists = "";
  const failed = e => { if (e.status !== 401) error.textContent = e.message; }, go = (later = 0) => { f.page = ""; clearTimeout(wait); wait = setTimeout(() => load().catch(failed), later); };
  const lasted = r => r.end ? duration(r.end - r.start) : duration(d.now - r.start) + " so far", cols = kit("outages", [
    ["name", "What", r => h("span", {class: "row nowrap start"}, statusIcon(r.end ? "healthy" : "problem", 20), h("span", null, h("a", {href: "#/incidents/" + r.id}, r.title), h("span", {class: "dim small"}, h("br"), `No. ${r.id}`, r.flaps > 0 && `, came and went ${plural(r.flaps, "time")}`))), {sort: "name", first: "up"}],
    ["cause", "Cause", r => h("span", null, h("b", null, r.cause), r.sure && [h("br"), sureBadge(r)]), {}],
    ["severity", "How bad", r => r.severity ? severityBadge(r.severity) : "–", {sort: "severity", first: "up"}],
    ["total", "Affected", r => r.total ? plural(r.total, "part") : "–", {sort: "total"}],
    ["places", "Locations", r => some(r.places), {}],
    ["departments", "Departments", r => some(r.departments), {off: true}],
    ["start", "Began", r => h("span", null, when(r.start), !cols.has("duration") && h("span", {class: "dim small"}, h("br"), lasted(r))), {sort: "start"}],
    ["duration", "Lasted", r => lasted(r), {sort: "duration", off: true}],
    ["state", "State", r => stateBadge(r), {off: true}],
    ["assignee", "Technician", r => h("span", null, r.assignee || h("span", {class: "dim"}, "Nobody"), !r.acked && !r.end && h("span", {class: "dim small"}, h("br"), "Not acknowledged")), {sort: "assignee", first: "up"}],
    ["tickets", "Tickets", r => r.tickets.length ? h("span", null, r.tickets.map((t, i) => [i > 0 && ", ", h("a", {href: "#/tickets/" + t.id}, t.number || "Waiting")])) : "–", {off: !linked("desk")}],
  ], () => draw());
  main.append(h("div", {class: "row spread top"}, h("div", {class: "pagehead"}, h("h1", null, "Outages"), h("p", {class: "lead"}, "Failures with the same cause are one outage. NetMedic says what it knows, what it only suspects, and how much depends on it.")), h("div", {class: "row actions"}, linkButton("Dependencies", "link", "#/dependencies"), h("a", {class: "button", id: "o-export", download: "outages.csv"}, icon("download", 18), h("span", null, "Export CSV")))), monitorTabs("outages"), error, sums, h("section", {class: "panel"}, filters, found, rows));

  function build() {
    const search = h("input", {type: "search", id: "o-q", value: f.q, placeholder: "Name, note, solution, place or number", autocomplete: "off", oninput: () => { f.q = search.value.trim(); go(300); }}), pick = (k, label, options, none = "All") => { const [e, box] = choose("o-" + k, label, [["", none], ...options], f[k]); e.addEventListener("change", () => { f[k] = e.value; go(); }); return box; }, same = list => list.map(x => [x, x]);
    filters.replaceChildren(h("div", {class: "field grow"}, h("label", {htmlFor: "o-q"}, "Search"), search), pick("severity", "How bad", d.severities), pick("assignee", "Technician", [["-", "Nobody yet"], ...same(d.people)]), ...[d.locations.length && pick("location", "Location", same(d.locations)), d.departments.length && pick("department", "Department", same(d.departments)), d.categories.length && pick("category", "Kind of device", d.categories)].filter(Boolean),
      dayField("o-from", "From", Number(f.from), false, v => { f.from = v; go(); }), dayField("o-to", "Until", Number(f.to), true, v => { f.to = v; go(); }));
  }
  const filtered = () => KEYS.some(k => f[k] && !["view", "sort", "page"].includes(k));
  function draw() {
    const s = d.sum, view = f.view || "active", tile = (t, v, more) => h("article", {class: "tile"}, h("p", {class: "dim"}, t), h("p", {class: "big"}, v), more && h("p", {class: "dim small"}, more)), time = v => v === null ? "–" : duration(v);
    redraw(sums, tile("Going on now", s.active, s.new ? `${s.new} not acknowledged` : s.active ? "All acknowledged" : "Everything works"), tile("Parts affected", s.affected, s.places ? "At " + plural(s.places, "location") : ""), tile("Over in the last 7 days", s.recent), tile("Average time until it works again", time(s.recover), `Last 30 days. Noticed after ${time(s.detect)}, acknowledged after ${time(s.react)}`));
    redraw(found, h("div", {class: "row spread"}, h("span", {class: "segments", role: "group", "aria-label": "Which outages"}, [...d.views, ["planned", "Planned"]].map(([k, t]) => h("button", {type: "button", "aria-pressed": view === k, onclick: () => { f.view = k === "active" ? "" : k; go(); }}, t))), h("span", {class: "row"}, h("span", {role: "status"}, plural(d.total, "outage")), filtered() ? button("Clear the filters", "close", () => { for (const k of KEYS) if (k !== "view" && k !== "sort") f[k] = ""; build(); go(); }, {class: "small"}) : null)));
    redraw(rows, d.rows.length ? [cols.chooser, cols.sized(table(cols.heads(f.sort || "-start", sort => { f.sort = sort; go(); }), d.rows.map(cols.cells), {label: "Outages", class: cols.look()})), pager(d, page => { f.page = page; load().catch(failed); })]
      : filtered() ? empty("search", "Nothing fits", "Try fewer words, another view or a longer time.") : !d.watching ? empty("pulse", "Monitoring is turned off", "Outages are found by the monitoring.", linkButton("Turn it on", "settings", "#/settings/monitoring")) : empty("healthy", view === "active" ? "No outage at the moment" : "There was none", view === "active" ? "Everything that is watched answers." : "They appear here by themselves."));
  }
  async function load(alive = () => true) {
    const mine = ++turn, x = await api("/api/outages" + queryText({...f, page: Number(f.page) || ""})); if (!alive() || mine !== turn) return;
    error.textContent = ""; keep("outages"); document.getElementById("o-export").href = "/api/outages/export" + queryText({...f, page: ""});
    const now = JSON.stringify({...x, now: Math.floor(x.now / 60)}), have = JSON.stringify([x.people, x.locations, x.departments, x.categories]); if (now === known || cols.busy()) return;
    known = now; d = x; if (have !== lists) { lists = have; if (!filters.contains(document.activeElement)) build(); } draw();
  }
  main.append(h("p", {class: "dim small"}, "Cause ", explain("Cause", "What everything else depends on that has failed. NetMedic calls it confirmed only when it was tested itself and does not answer."), " · Confidence ", explain("Confidence", "How well the observations fit to that cause, from 0 to 100 %. The reasons are listed in the outage.")));
  const stop = poll(load, 15000, failed); state.leave = () => { stop(); clearTimeout(wait); };
}
