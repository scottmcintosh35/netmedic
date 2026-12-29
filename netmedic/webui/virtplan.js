// Virtualization: tasks, alerts, curves over a long time, and capacity planning.
import {choose, duration, h, linkButton, plural, redraw, s, state, statusIcon, table, when} from "/api.js";
import {store, stored} from "/frame.js";
import {chosenFilters} from "/tablekit.js";
import {bar, bytes, curves, eventRows, fact, facts, guestLink, listPage, livePage, mark, none, nothingYet, panel, pct} from "/virtparts.js";

export const tasksPage = (box, query) => listPage(box, query, {name: "virt-tasks", path: "tasks", kind: "any", label: "Tasks", word: "task", hint: "Kind, number of a guest, person or message", icon: "clipboard", empty: "No task is known yet", filters: [["node", "Node", d => d.choices.nodes], ["failed", "Result", () => [["1", "Failed"]]], ["open", "Now", () => [["1", "Still running"]]]],
  columns: [["what", "Task", r => r.what, {}], ["where", "Where", r => h("span", null, r.node || r.cluster, r.node && h("span", {class: "dim small"}, h("br"), r.cluster)), {}], ["result", "Result", r => h("span", {class: "row nowrap start"}, statusIcon(r.status === "running" ? "waiting" : r.status, 18), h("span", null, r.status === "running" ? "Running" : r.status === "healthy" ? "It worked" : r.text)), {}], ["start", "Began", r => when(r.start), {}], ["took", "Took", r => r.seconds === null ? "–" : duration(Math.max(1, r.seconds)), {num: true}], ["user", "By", r => r.user, {}]]});

export const alertsPage = box => livePage(box, "/alerts", d => {
  if (!d.pve && !d.pbs) return nothingYet(d);
  const l = d.limits;
  return [!d.watching && h("div", {class: "notebox attention"}, h("p", null, h("b", null, "The monitoring is turned off. "), "Clusters are read, but nobody is told when something fails. ", h("a", {href: "#/settings/monitoring"}, "Turn it on"))),
    panel("Failures", "Each has its own page, with its cause and everything that it affects.", d.cases.length ? h("ul", {class: "plainlist"}, d.cases.map(c => h("li", {class: "row nowrap start"}, statusIcon(c.planned ? "maintenance" : "problem", 20), h("span", null, h("a", {href: "#/incidents/" + c.id}, c.title), h("span", {class: "dim small"}, h("br"), `${c.text} Since ${when(c.time)}.`))))) : h("p", {class: "row"}, statusIcon("healthy", 20), "Nothing has failed.")),
    panel("Early warnings", "", d.warnings.length ? h("ul", {class: "plainlist"}, d.warnings.map(w => h("li", {class: "row nowrap start"}, statusIcon(w.severity, 20), h("span", null, h("a", {href: w.link || "#/warnings"}, w.title), h("span", {class: "dim small"}, h("br"), `${w.text} Since ${when(w.time)}.`))))) : h("p", {class: "row"}, statusIcon("healthy", 20), "None.")),
    panel("Happened without an order", "In the last 7 days.", eventRows(d.events, 30)),
    panel("When NetMedic warns", "", facts(fact("Processor", `${l.virt_cpu}%`), fact("Memory", `${l.virt_memory}%`), fact("I/O delay", `${l.virt_wait}%`), fact("Storage", `${l.virt_storage}%`), fact("Ceph disk", `${l.virt_osd}%`), fact("Stuck after", plural(l.virt_stuck, "minute")), fact("Moves in a day", l.virt_flaps)), d.may && h("div", {class: "row"}, linkButton("Change these limits", "settings", "#/settings/virtual")))];
});

export async function historyPage(box, query) {
  const {f, keep} = chosenFilters("virt-history", ["kind", "part"], query);
  await livePage(box, "/history", d => {
    if (!d.kinds.length) return nothingYet(d);
    const out = h("div"), k = d.kinds.find(x => x.kind === f.kind) || d.kinds[0], show = () => { const now = d.kinds.find(x => x.kind === kind.value), parts = now.parts; if (!parts.some(p => String(p[0]) === f.part)) f.part = String(parts[0][0]); redraw(which, ...parts.map(([i, t]) => h("option", {value: i, selected: String(i) === f.part}, t))); draw(now); };
    const draw = now => { keep("virtual/history"); redraw(out, curves(Number(f.part), now.metrics)); }, [kind, a] = choose("h-what", "Kind", d.kinds.map(x => [x.kind, x.label]), k.kind), [which, b] = choose("h-part", "Which", [], "");
    kind.addEventListener("change", () => { f.kind = kind.value; f.part = ""; show(); }); which.addEventListener("change", () => { f.part = which.value; draw(d.kinds.find(x => x.kind === kind.value)); }); f.kind = k.kind; show();
    return [h("div", {class: "fields"}, a, b), out, h("p", {class: "dim small"}, "Values of each hour are kept for two weeks, and those of each day for two years. Both can be changed under Settings > Virtualization.")];
  }, 3600000);
}

const RANGE = [["7d", "7 days"], ["30d", "30 days"], ["90d", "90 days"], ["1y", "One year"]];
/** What the forecast says, in words. */
function outlook(r) {
  if (r.state === "reached") return mark(r.now >= 95 ? "problem" : "attention", "Already reached");
  if (r.state === "few") return h("span", {class: "dim"}, `Not enough data: ${r.count} of ${r.need} days`);
  if (r.state === "calm") return mark("healthy", "Not within three years");
  if (r.state === "scattered") return h("span", {class: "dim"}, "The values go up and down too much");
  return h("span", null, mark(r.days <= 30 ? "problem" : r.days <= 90 ? "attention" : "healthy", `In about ${plural(r.days, "day")}`), h("span", {class: "dim small"}, h("br"), r.fit >= .8 ? "Steady growth" : "Rough estimate"));
}
const spark = l => { if (l.length < 2) return "–"; const v = l.map(p => p[1]), a = Math.min(...v), b = Math.max(...v, a + 1); return s("svg", {class: "vspark", viewBox: "0 0 100 28", role: "img", "aria-label": `From ${pct(v[0])} to ${pct(v[v.length - 1])}`}, s("path", {class: "l1", d: l.map((p, i) => `${i ? "L" : "M"}${(100 * i / (l.length - 1)).toFixed(1)} ${(25 - 22 * (p[1] - a) / (b - a)).toFixed(1)}`).join("")})); };
export async function capacityPage(box, query) {
  let range = query.get("range") || stored("virt-plan") || "30d"; let reload = () => {};
  if (!RANGE.some(r => r[0] === range)) range = "30d";
  const spans = h("span", {class: "segments", role: "group", "aria-label": "Time that is looked at"}, RANGE.map(([k, t]) => h("button", {type: "button", "aria-pressed": k === range, onclick: ev => { range = k; store("virt-plan", k); for (const b of spans.children) b.setAttribute("aria-pressed", b === ev.currentTarget); history.replaceState(null, "", "#/virtual/capacity?range=" + k); reload(); }}, t)));
  box.append(h("div", {class: "row spread"}, spans, h("a", {href: "#/reports/virt-capacity"}, "Report")));
  await livePage(box, "/capacity", (d, again) => {
    reload = again; if (!d.pve && !d.pbs) return nothingYet(d);
    const guests = (list, words) => list.length ? table(["Guest", {text: "Threads", num: true}, {text: "Used (mean, highest)", num: true}, {text: "Memory", num: true}, {text: "Used (mean, highest)", num: true}, "What stands out"], list.slice(0, 40).map(g => [h("span", null, guestLink(g), h("span", {class: "dim small"}, h("br"), `${g.node}, ${g.cluster}`)), g.cores ?? "–", `${pct(g.cpu)}, ${pct(g.cpu_top)}`, bytes(g.maxmem), `${pct(g.memory)}, ${pct(g.memory_top)}`, g.text]), {label: words}) : h("p", {class: "dim"}, `None. A guest is only looked at after ${plural(d.guests.least, "day")} with values.`);
    return [panel("If the largest node fails", "Would all guests still fit on the other nodes?", d.failure.length ? h("div", {class: "vcards"}, d.failure.map(x => h("div", {class: "inset stack tight"}, h("div", {class: "row spread"}, h("h3", null, x.cluster), mark(x.status, x.status === "healthy" ? "They fit" : x.fits ? "They fit, but it gets tight" : "They do not fit")), h("p", null, `Without ${x.node}, the memory of the others would be ${pct(x.after)} full${none(x.cpu_after) ? "" : `, and their processors ${pct(x.cpu_after)} busy`}.`), !x.quorum && h("p", {class: "row nowrap start"}, statusIcon("problem", 18), h("span", null, "The rest would have no majority, so nothing could be started there. That needs a third vote.")), bar(x.after, "", 80, 90),
      facts(fact("Keep free as a reserve", bytes(x.reserve)), fact("Free now", bytes(x.free)), x.missing > 0 && fact("Missing", bytes(x.missing)), fact("Memory given to guests", pct(x.assigned)), fact("Threads given for each real one", x.cpus))))) : h("p", {class: "dim"}, "This needs a cluster with at least two nodes.")),
      panel("When limits are reached", "Estimated from the past, if it goes on like that. The limits are those of the early warnings.", d.rows.length ? table(["What", "Now", "Development", {text: "Limit", num: true}, {text: "Growth", num: true}, "Reached"], d.rows.map(r => [h("span", null, h("a", {href: r.link}, r.name), h("span", {class: "dim small"}, h("br"), r.kind, r.cluster !== r.name && `, ${r.cluster}`)), bar(r.now), spark(r.trend), pct(r.limit), none(r.day) || r.state === "few" ? "–" : `${r.day >= 0 ? "+" : "−"}${Math.abs(r.day * 30).toFixed(1)} points a month`, outlook(r)]), {label: "Forecast"}) : h("p", {class: "dim"}, "Nothing is known yet.")),
      panel("Guests that may have too much", "They hardly use what they were given. Smaller, they would make room for others.", guests(d.guests.large, "Too much")), panel("Guests that may have too little", "They use nearly everything that they have, nearly all the time.", guests(d.guests.small, "Too little")),
      h("details", {class: "panel", "data-keep": "why", open: state.mode !== "simple"}, h("summary", null, "What these estimates suppose"), h("ul", null, d.assumptions.map(x => h("li", null, x))))];
  }, 300000, () => "?range=" + range);
}
