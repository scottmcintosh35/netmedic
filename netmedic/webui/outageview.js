// The page of one incident: what is probably behind it and why, what hangs on it, what people do about it, how it went, and what was changed before.
import {api, button, can, choose, confirmButton, duration, empty, errorLine, h, linkButton, loading, plural, queryText, redraw, state, statusIcon, table, when} from "/api.js";
import {testButton} from "/about.js";
import {explain} from "/help.js";
import {icon} from "/icons.js";
import {eventRows, guestLink, kindName, mark} from "/virtparts.js";

const BAD = {critical: "problem", high: "problem", medium: "attention", low: "info"}, NAMES = {critical: "Critical", high: "High", medium: "Medium", low: "Low"};
export const severityBadge = s => h("span", {class: "badge " + (BAD[s] || "")}, icon(s === "low" ? "info" : BAD[s] || "info", 16), NAMES[s] || s);
export const sureBadge = r => h("span", {class: "badge " + (r.confirmed ? "healthy" : "attention")}, icon(r.confirmed ? "check" : "help", 16), r.confirmed ? "Confirmed" : `Suspected, ${r.confidence}%`);
const STATE = {silent: ["problem", "Does not answer"], answers: ["healthy", "Answers"], expected: ["untested", "Not tested, but it depends on it"], cause: ["problem", "The cause"], works: ["healthy", "Not affected"]};
const page = id => id.startsWith("device:") ? "#/devices/" + id.slice(7) : id.startsWith("site:") ? "#/sites/" + id.slice(5) : "", linked = n => page(n.id) ? h("a", {href: page(n.id)}, n.name) : n.name;
const live = () => state.me.settings.terminal && can("solve") && state.me.here;

/** What is probably behind it. */
function cause(x, error) {
  if (!x.root_name) return null;
  const y = x.reasons.filter(r => r.for !== false), n = x.reasons.filter(r => r.for === false);
  return h("section", {class: "panel", id: "outage-cause"}, h("div", {class: "row spread start"}, h("h2", null, x.confirmed ? "Confirmed cause" : "Suspected cause"), h("span", {class: "row"}, sureBadge(x))),
    h("p", {class: "big"}, x.device ? h("a", {href: "#/devices/" + x.device}, x.root_name) : x.root_name, h("span", {class: "dim"}, ` (${x.root_kind})`)),
    h("p", null, x.confirmed ? "It was tested itself and does not answer." : "This is not confirmed. It is what the failed parts have in common. ", explain("How sure is this?", `${x.sure}: ${x.confidence} of 100. The number grows with what fits, such as neighbors that still answer, and falls with what does not.`)),
    h("div", {class: "stack"}, h("div", null, h("h3", null, "What speaks for it"), h("ul", {class: "good"}, y.map(r => h("li", null, statusIcon(r.for ? "healthy" : "info", 18), h("span", null, r.text))))), n.length ? h("div", null, h("h3", null, "What speaks against it"), h("ul", {class: "good"}, n.map(r => h("li", null, statusIcon("attention", 18), h("span", null, r.text))))) : null),
    x.steps.length ? [h("h3", null, "What to check"), h("ol", null, x.steps.map(s => h("li", null, s)))] : null,
    h("div", {class: "row"}, x.device && linkButton("Investigate it", "search", "#/devices/" + x.device, {class: "button primary"}), x.device && can("technical details") && linkButton("Trace Connection", "destination", "#/trace/" + x.device), x.address && testButton(x.address, x.root_name, e => { error.textContent = e.message; }, "Guided diagnostics"), x.device && live() && linkButton("Terminal", "tools", "#/terminal/" + x.device), linkButton("Show on the map", "map", "#/map" + queryText({incident: x.id})), x.root && linkButton("Its dependencies", "link", "#/dependencies/" + encodeURIComponent(x.root))));
}

/** What the cause hangs on, and what hangs on it. */
export function tree(t) {
  const row = (n, more) => h("span", {class: "treenode"}, statusIcon((STATE[n.state] || STATE.works)[0], 18), h("span", null, h("b", null, linked(n)), h("span", {class: "dim small"}, ` ${n.kind_text}${n.location ? ", " + n.location : ""} · ${(STATE[n.state] || STATE.works)[1]}`), more));
  const branch = (n, depth) => h("li", null, n.children.length ? h("details", {open: depth < 2 && n.children.length <= 30}, h("summary", null, row(n, h("span", {class: "dim small"}, ` · ${n.children.length + n.more} below it`))), h("ul", null, n.children.map(k => branch(k, depth + 1)), n.more ? h("li", {class: "dim"}, `And ${n.more} more`) : null)) : row(n));
  return h("div", {class: "deptree"}, t.up.length ? [h("p", {class: "dim"}, "On the way to it, from the outside in"), h("ol", {class: "wayup"}, t.up.map(u => h("li", null, row(u, u.others.length ? h("span", {class: "dim small"}, `, or another way over ${u.others.join(", ")}`) : null))))] : null, h("ul", null, branch(t.down, 0)));
}
function below(d, x) {
  const failed = d.affected.filter(p => p.kind === "down"), back = failed.filter(p => p.end).length;
  const n = {silent: 0, answers: 0, expected: 0}; for (const a of x.affected) n[a.state]++;
  return h("section", {class: "panel"}, h("h2", null, "What depends on it"),
    h("p", null, x.total ? `${plural(x.total, "part")}: ${n.silent} did not answer${n.expected ? `, ${n.expected} not tested` : ""}${n.answers ? `, ${n.answers} answered all the same` : ""}.` : "Nothing else depends on it, as far as is known."),
    h("dl", {class: "kv"}, [["Recovery", failed.length > 1 ? [`${back} of ${failed.length} that failed in a test of the monitoring work again`] : []], ["Services for people", x.services], ["Locations", x.places], ["Departments", x.departments]].filter(r => r[1].length).map(([k, v]) => [h("dt", null, k), h("dd", null, v.join(", "))])),
    x.tree ? h("details", {open: true}, h("summary", null, "As a tree"), tree(x.tree)) : null,
    x.affected.length ? h("details", null, h("summary", null, "As a table"), table(["Name", "Kind", "Location", "Department", "State", "Actions"], x.affected.map(a => [linked(a), a.kind_text, a.location || "–", a.department || "–", h("span", {class: "row nowrap"}, statusIcon(STATE[a.state][0], 18), STATE[a.state][1]), a.id.startsWith("device:") ? h("span", {class: "row"}, linkButton("Investigate", "search", "#/devices/" + a.id.slice(7), {class: "button small", "aria-label": "Investigate " + a.name}), live() && linkButton("Terminal", "tools", "#/terminal/" + a.id.slice(7), {class: "button small", "aria-label": "Terminal for " + a.name})) : ""]), {label: "What depends on it"})) : null);
}

/** What it means for clusters: every guest with its own state, storage, backups, and what else was reported. */
function machines(d, v) {
  const n = v.count, parts = [[n.down, "still down", "problem"], [n.unknown, "not known", "untested"], [n.recovered, "started elsewhere by High Availability", "healthy"], [n.moved, "moved to another node", "healthy"], [n.back, d.end ? "ran again" : "run again", "healthy"], [n.off, "stopped on purpose", "untested"], [n.untouched, "went on running", "healthy"]].filter(p => p[0]);
  const said = (title, rows) => rows.length ? h("div", null, h("h3", null, title), h("ul", {class: "plainlist"}, rows.map(r => h("li", {class: "row nowrap start"}, statusIcon(r.status, 18), h("span", null, r.link ? h("a", {href: r.link}, r.text) : r.text))))) : null;
  return h("section", {class: "panel", id: "outage-virtual"}, h("h2", null, "Virtual machines and containers"),
    v.nodes.some(x => x.maintenance) && h("p", {class: "notebox"}, "The node is in maintenance: this was planned."),
    v.total ? h("p", null, `${plural(v.vms, "virtual machine")} and ${plural(v.lxcs, "container")} belong to this incident.`) : h("p", null, "No guest belongs to this incident."),
    parts.length ? h("div", {class: "row"}, parts.map(([k, text, status]) => mark(status, `${k} ${text}`))) : null,
    v.total ? h("details", {open: v.total <= 12 || n.down > 0}, h("summary", null, "Each of them"), table(["Guest", "Kind", "State", "Node", "Down for"], v.guests.map(g => [guestLink(g), kindName(g.type), h("span", {class: "row nowrap"}, statusIcon(g.status, 18), g.text), g.before && g.before !== g.node ? `${g.node}, before: ${g.before}` : g.node || "–", g.since ? duration((g.end || d.now) - g.since) : "–"]), {label: "Guests of this incident"}), v.total > v.guests.length ? h("p", {class: "dim"}, `The first ${v.guests.length} of ${v.total}.`) : null) : null,
    said("Storage", v.storage), said("Backups", v.backup), said("Warnings at about the same time", v.alerts.map(a => ({status: a.severity, text: a.title, link: a.link}))),
    v.events.length ? h("details", null, h("summary", null, "What the cluster did"), eventRows(v.events, 30)) : null);
}

/** Who takes care of it, how bad it is, and what belongs together. */
function work(d, x, send) {
  const me = state.me.name, people = [...new Set([...x.people, x.assignee].filter(Boolean))], [who, fWho] = choose("o-who", "Technician", [["", "Nobody yet"], ...people.map(p => [p, p === me ? p + " (you)" : p])], x.assignee || ""), [bad, fBad] = choose("o-bad", "How bad is it?", [...(x.severity ? [] : [["", "Not estimated yet"]]), ...x.severities], x.severity || "", x.severity_by ? `Decided by ${x.severity_by}.` : "Estimated by NetMedic from what has failed. You can change it.");
  who.addEventListener("change", () => send({assign: who.value || null})); bad.addEventListener("change", () => bad.value && send({severity: bad.value}));
  const down = d.affected.filter(p => p.kind === "down" && !p.end && x.down.includes(p.key)), boxes = down.map(p => [p.key, h("input", {type: "checkbox"}), p.name]), [into, fInto] = x.open.length ? choose("o-into", "It belongs to", x.open.map(o => [o.id, `No. ${o.id}: ${o.title}`]), x.open[0].id) : [];
  return h("section", {class: "panel", id: "outage-work"}, h("h2", null, "Who takes care of it"), h("div", {class: "fields"}, fWho, fBad),
    h("div", {class: "row"}, x.assignee !== me && x.people.includes(me) ? button("Assign to me", "user", () => send({assign: me})) : null, d.state === "resolved" ? confirmButton("Open it again", "Open it again?", () => send({reopen: true})) : null),
    x.here && !d.end && (down.length > 1 || into) ? h("details", null, h("summary", null, "Something does not belong together?"), h("div", {class: "stack"},
      down.length > 1 ? h("fieldset", null, h("legend", null, "Take parts out"), h("div", {class: "checks"}, boxes.map(([, e, t]) => h("label", {class: "plaincheck"}, e, t))), h("small", null, "They become an incident of their own, and NetMedic does not put them back."), h("div", {class: "row"}, button("Take them out", "splitright", () => { const keys = boxes.filter(b => b[1].checked).map(b => b[0]); if (keys.length) send({apart: keys}); }))) : null,
      into ? h("div", {class: "stack tight"}, fInto, h("small", null, "Everything of this incident moves there, with its notes."), h("div", {class: "row"}, confirmButton("Put it there", "Really put them together?", () => send({into: Number(into.value)})))) : null)) : null);
}

const SIGN = {began: "problem", detected: "search", joined: "link", split: "splitdown", cause: "search", acknowledged: "user", assigned: "user", severity: "attention", message: "mail", escalation: "bell", note: "pencil", ticket: "mail", change: "compare", works: "healthy", recovered: "healthy", resolved: "check", reopened: "again"};
const course = x => h("section", {class: "panel", id: "outage-course"}, h("h2", null, "Course"), h("ol", {class: "course"}, x.course.map(e => h("li", {class: "row nowrap start"}, icon(SIGN[e.kind] || "info", 18), h("span", null, h("span", {class: "dim small"}, when(e.time), e.who && ", " + e.who), h("br"), e.kind === "change" && h("b", null, "Changed: "), h("span", {class: "pre"}, e.text), e.link && [" ", h("a", {href: e.link}, "Open")])))));

/** What was changed before it began. That is all it says: nothing here claims that a change was the cause. */
function before(d, x) {
  const box = h("div"), error = errorLine(), first = h("button", {type: "button"}, icon("compare", 18), h("span", null, "Show changes before this outage"));
  let minutes = 60;
  async function load() {
    error.textContent = ""; redraw(box, loading("Reading the history of changes…"));
    try { draw(await api(`/api/outages/${d.id}/changes?minutes=${minutes}`)); } catch (e) { redraw(box); error.textContent = e.message; }
  }
  function draw(c) {
    const own = h("input", {type: "number", id: "o-hours", min: 1, max: 2160, value: Math.max(1, Math.round(minutes / 60)), "aria-label": "Hours before it began"}), fixed = x.windows.some(w => w[0] === minutes * 60);
    const rows = c.rows.map(r => [h("span", null, h("b", null, r.device ? h("a", {href: "#/devices/" + r.device}, r.name) : r.name || "NetMedic"), h("span", {class: "dim small"}, h("br"), r.part)), h("span", null, r.before && [h("span", {class: "dim"}, r.before), " → "], r.after || "–"), h("span", null, r.during ? "Since it began" : duration(r.apart) + " before", h("span", {class: "dim small"}, h("br"), when(r.time))), r.relation, h("span", null, r.source_text, h("span", {class: "dim small"}, h("br"), r.who ? "by " + r.who : "Observed; nobody is known"))]);
    redraw(box, h("div", {class: "row"}, h("span", {class: "segments", role: "group", "aria-label": "How long before it began"}, x.windows.map(([s, t]) => h("button", {type: "button", "aria-pressed": s === minutes * 60, onclick: () => { minutes = s / 60; load(); }}, t))), h("form", {class: "row", onsubmit: ev => { ev.preventDefault(); if (own.checkValidity() && own.value) { minutes = Number(own.value) * 60; load(); } }}, own, h("span", null, "hours"), h("button", {class: "small", "aria-pressed": !fixed}, "Show"))),
      h("p", {class: "hint"}, "These things happened at about the same time. That alone does not mean that one of them was the cause. What is closest to the cause of the outage comes first."),
      c.elsewhere ? h("p", null, "This happened at another location. Its history of changes is there.") : rows.length ? table(["What", "Change", "When", "Where", "Known from"], rows, {label: "Changes before this outage"}) : empty("compare", "No change is known", c.begun && c.begun < c.from ? "Nothing was recorded in this time. Try a longer one." : "NetMedic has not recorded changes for that long yet."),
      c.total > c.rows.length ? h("p", {class: "dim"}, `The closest ${c.rows.length} of ${c.total}. `, h("a", {href: "#/changes/history" + queryText({from: Math.floor(c.from), to: Math.ceil(c.to)})}, "Show all of them")) : null);
  }
  first.addEventListener("click", () => { first.hidden = true; load(); });
  return h("section", {class: "panel", id: "outage-before"}, h("h2", null, "What was changed before?"), h("div", {class: "row"}, first), error, box);
}

/** The sections for the page of an incident. update(d) puts new values into them; what somebody is just filling in stays. */
export function outageParts(send) {
  const why = h("div"), what = h("div"), guests = h("div"), who = h("div"), how = h("div", {class: "stack"}), error = errorLine(); let known = {}, changes = null;
  const put = (box, key, value, make) => { const now = JSON.stringify(value); if (known[key] === now || box.contains(document.activeElement) && box.querySelector("select:focus, input:focus")) return; known[key] = now; const open = [...box.querySelectorAll("details")].map(e => e.open); redraw(box, make()); [...box.querySelectorAll("details")].forEach((e, i) => { if (i in open && open.length === box.querySelectorAll("details").length) e.open = open[i]; }); };
  return {
    parts: [why, who, guests, what, how],
    update(d) {
      const x = d.outage; if (!x) return;
      put(why, "why", [x.root, x.confirmed, x.confidence, x.reasons, x.steps], () => [cause({...x, id: d.id}, error), error]);
      put(what, "what", [x.affected, x.tree, x.total, d.affected.map(p => p.end)], () => x.root_name && (x.total || x.tree) ? below(d, x) : null);
      put(guests, "guests", x.virtual, () => x.virtual ? machines(d, x.virtual) : null);
      put(who, "who", [x.assignee, x.severity, x.severity_by, x.people, x.open, x.down, d.state, d.affected.map(p => p.key)], () => d.planned ? null : work(d, x, send));
      if (!changes && can("technical details")) changes = before(d, x);
      put(how, "how", x.course, () => [course(x), changes]);
    },
  };
}
