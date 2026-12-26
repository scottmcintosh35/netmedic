// The notification center: one line for one matter, and the bell in the header that counts what is new.
import {$, ago, api, button, can, check, choose, dayText, duration, errorLine, h, linkButton, pager, plural, poll, queryText, redraw, say, state, statusIcon, when} from "/api.js";
import {dialog, dropdown} from "/boards.js";
import {icon} from "/icons.js";

let stop = null;
function draw(c) {
  $("bell").hidden = false;
  $("bell").replaceChildren(icon("bell", 20), ...(c.unread ? [h("span", {class: "count" + (c.problems ? " problem" : ""), "aria-hidden": "true"}, c.unread > 99 ? "99+" : c.unread)] : []));
  $("bell").setAttribute("aria-label", c.unread ? plural(c.unread, "new notification") : "Notifications"); $("bell").title = $("bell").getAttribute("aria-label");
}
export function bell(on) {
  if (stop) stop();
  stop = on ? poll(async alive => { const c = await api("/api/notices/count"); if (alive()) draw(c); }, 30000, () => { $("bell").hidden = true; }) : null;
}

const HOURS = [[1, "For 1 hour"], [4, "For 4 hours"], [24, "Until tomorrow"], [72, "For 3 days"], [168, "For 1 week"]], ROLE = {cause: "First cause", symptom: "Followed from it", end: "The end"};
const FLAGS = [["unread", "Only new ones"], ["open", "Only what still goes on"], ["all", "Also what I do not follow"]];

export async function noticesPage(main, _, query) {
  const f = {kind: "", severity: "", place: "", department: "", device: "", from: "", to: "", unread: "", open: "", snoozed: "", all: "", page: 0}, error = errorLine(), rows = h("div", {class: "stack"}), filters = h("div", {class: "filters", role: "search"}), found = h("p", {class: "dim", role: "status"});
  for (const k of Object.keys(f)) if (query.get(k)) f[k] = k === "page" ? Number(query.get(k)) || 0 : query.get(k);
  const all = button("Mark all as read", "healthy", async () => { if (last) await send("/api/notices/read", {all: newest}); }), later = button("Put off", "waiting", () => { f.snoozed = f.snoozed ? "" : "1"; go(0); }, {"aria-pressed": false, hidden: true}), held = h("div");
  main.append(h("div", {class: "pagehead"}, h("h1", null, "Notifications"), h("p", {class: "lead"}, "Everything that happened, whether or not it was also sent as a message. What belongs together is one entry.")), error,
    h("section", {class: "panel"}, filters, h("div", {class: "row spread"}, found, h("div", {class: "row"}, all, later, button("What I follow", "settings", () => last && follow()), can("alerts") && linkButton("Quiet hours and summaries", "mail", "#/settings/alerts"))), rows, held));
  let last = null, known = "", newest = 0, turn = 0, built = false;
  const folds = new Set();
  const seconds = (d, plus) => { if (!d) return ""; const [y, m, x] = d.split("-").map(Number); return Math.floor(new Date(y, m - 1, x + plus).getTime() / 1000); }, wanted = () => queryText({...f, from: seconds(f.from, 0), to: seconds(f.to, 1)});
  const go = page => { f.page = page; history.replaceState(null, "", "#/notices" + queryText(f)); load().catch(failed); }, failed = e => { if (e.status !== 401) error.textContent = e.message; };
  async function send(path, body) { error.textContent = ""; try { draw(await api(path, {body})); known = ""; await load(); return true; } catch (e) { failed(e); return false; } }
  function build(d) {
    built = true;
    const pick = (key, label, options) => { if (f[key] && !options.some(([v]) => String(v) === f[key])) options = [...options, [f[key], f[key]]]; const [e, box] = choose("f-" + key, label, [["", "All"], ...options.map(([v, t]) => [String(v), t])], f[key]); e.addEventListener("change", () => { f[key] = e.value; go(0); }); return box; };
    const day = (key, label) => { const e = h("input", {type: "date", id: "f-" + key, value: f[key], onchange: () => { f[key] = e.value; go(0); }}); return h("div", {class: "field"}, h("label", {htmlFor: "f-" + key}, label), e); }, c = d.choices;
    filters.append(pick("kind", "Kind", d.kinds.filter(([k]) => can("technical details") || !["backup", "system"].includes(k))), pick("severity", "Severity", d.severities), ...(c.places.length ? [pick("place", "Location", c.places)] : []), ...(c.departments.length ? [pick("department", "Department", c.departments.map(x => [x, x]))] : []), ...(c.devices.length ? [pick("device", "Device", c.devices.map(x => [x.id, x.name]))] : []), day("from", "From"), day("to", "Until"),
      h("div", {class: "row flags"}, FLAGS.map(([key, text]) => { const e = h("input", {type: "checkbox", checked: f[key] === "1", id: "f-" + key, onchange: () => { f[key] = e.checked ? "1" : ""; go(0); }}); return h("label", {class: "plaincheck"}, e, text); })));
  }
  async function load(alive = () => true) {
    const mine = ++turn, d = await api("/api/notices/matters" + wanted());
    if (!alive() || mine !== turn) return;
    error.textContent = ""; last = d; draw(d);
    if (!built) build(d);
    newest = Math.max(newest, ...d.matters.map(m => Math.max(...m.ids)));
    all.disabled = !d.unread; later.hidden = !d.snoozed && !f.snoozed; later.setAttribute("aria-pressed", !!f.snoozed); later.lastChild.textContent = f.snoozed ? "Show the others" : `Put off (${d.snoozed})`;
    const own = d.wishes.off.length || d.wishes.least !== "healthy" || d.wishes.sites.length; $("f-all").closest("label").hidden = !own && !f.all;
    const now = JSON.stringify([d.matters, d.total, d.held, Math.floor(d.now / 60)]);
    if (now === known || rows.querySelector(".menubox:not([hidden])")) return;       // nobody loses the menu that they have opened
    known = now;
    found.textContent = d.total ? `${plural(d.total, "entry")}${d.unread ? ", " + d.unread + " new" : ""}` : "";
    const day = t => { const x = new Date(t * 1000); return `${x.getFullYear()}-${x.getMonth() + 1}-${x.getDate()}`; }, groups = [];
    for (const m of d.matters) { const g = groups[groups.length - 1]; if (g && g[0] === day(m.last)) g[1].push(m); else groups.push([day(m.last), [m]]); }
    redraw(rows, groups.length ? groups.map(([date, list]) => h("section", null, h("h2", {class: "dayname"}, date === day(d.now) ? "Today" : dayText(date)), h("ul", {class: "notices"}, list.map(m => item(m, d))))) : h("p", {class: "row nowrap start"}, statusIcon("healthy", 20), h("span", null, f.snoozed ? "Nothing is put off." : Object.entries(f).some(([k, v]) => v && k !== "page") ? "Nothing fits these filters." : "Nothing has happened yet.")), pager(d, go));
    redraw(held, d.held.total && !f.snoozed ? h("details", {class: "held"}, h("summary", null, `Held back because of planned maintenance: ${d.held.total} in the last ${d.held.days} days`), h("ul", {class: "plainlist"}, d.held.rows.map(x => h("li", null, h("a", {href: x.link}, x.title), h("span", {class: "dim"}, `${x.site_name ? " · " + x.site_name : ""} · ${when(x.start)}, ${x.end ? "for " + duration(x.end - x.start) : "still going on"}`))))) : null);
  }
  function item(m, d) {
    const body = {matters: [m.matter]}, read = () => { if (!m.read) api("/api/notices/read", {body: d.group ? body : {ids: m.ids}}).then(draw).catch(() => {}); }, link = m.incident ? m.incident.link : m.link, lasted = m.incident && m.incident.end && m.incident.end - m.incident.start;
    const {wrap, list, toggle} = dropdown("Put off: " + m.title), opener = wrap.querySelector("button"); opener.className = "quiet"; opener.replaceChildren(icon("waiting", 16), h("span", null, m.until ? "Put off until " + when(m.until) : "Put off")); list.classList.add("short");
    list.append(h("div", {class: "links"}, (m.until ? [[0, "Show it again now"]] : HOURS).map(([n, t]) => h("button", {type: "button", onclick: async () => { toggle(false); if (await send("/api/notices/snooze", {matter: m.matter, hours: n})) say(n ? "It comes back later" : "It is in the list again"); }}, t))));
    const more = m.ids.length > 1 && d.group ? h("details", {open: folds.has(m.matter), ontoggle: ev => { if (ev.currentTarget.open) folds.add(m.matter); else folds.delete(m.matter); }}, h("summary", null, `What was reported (${m.entries.length + m.more})`), h("ul", {class: "trail"}, m.entries.map(e => h("li", {class: e.role === "symptom" ? "symptom" : null}, statusIcon(e.severity, 16), h("div", null, h("div", {class: "row"}, h("b", null, e.title), e.role && h("span", {class: "badge"}, ROLE[e.role]), e.count > 1 && h("span", {class: "dim small"}, `${e.count} times`)), h("p", {class: "dim small"}, when(e.last, true)), e.body && h("p", {class: "pre small"}, e.body), e.detail && h("p", {class: "dim small mono"}, e.detail))))), m.more ? h("p", {class: "dim small"}, `and ${m.more} earlier`) : null) : null;
    return h("li", {class: (m.read ? "notice" : "notice new") + (m.open === false ? " over" : ""), "data-matter": m.matter}, statusIcon(m.severity, 22), h("div", null,
      h("div", {class: "row"}, h("h3", null, link ? h("a", {href: link, onclick: read}, m.title) : m.title), !m.read && h("span", {class: "badge running"}, "New"), m.open ? h("span", {class: "badge " + (m.severity === "problem" ? "problem" : "attention")}, "Still going on") : m.open === false ? h("span", {class: "badge healthy"}, icon("healthy", 14), lasted ? "Over after " + duration(lasted) : "Over") : null, m.count > 1 && h("span", {class: "badge"}, `${m.count} times`)),
      m.text && h("p", {class: "pre"}, m.text), m.detail && h("p", {class: "dim small mono"}, m.detail),
      m.symptoms.length ? h("p", {class: "small symptoms"}, h("b", null, "Followed from it: "), m.symptoms.map((s, i) => [i ? ", " : "", s.name, s.over ? h("span", {class: "dim"}, " (works again)") : ""]), m.symptoms_total > m.symptoms.length ? ` and ${m.symptoms_total - m.symptoms.length} more` : "") : null,
      h("p", {class: "dim small"}, `${when(m.last, true)} (${ago(m.last, d.now)})`, m.site_name && ` · ${m.site_name}`, m.acked && ` · Acknowledged${m.acked_by ? " by " + m.acked_by : ""}`),
      m.incident || m.device || m.tickets.length ? h("p", {class: "row small related"}, m.incident && h("a", {href: m.incident.link}, icon("attention", 15), `Incident ${m.incident.id}`), m.device && (can("devices") ? h("a", {href: m.device.link}, icon("cube", 15), m.device.name) : m.device.name), m.tickets.map(t => h("a", {href: t.link}, icon("mail", 15), `Ticket ${t.number ? "#" + t.number : "in preparation"}${t.closed ? " (closed)" : ""}`))) : null, more,
      h("div", {class: "row small"}, h("button", {type: "button", class: "quiet", "aria-label": `${m.read ? "Mark as new" : "Mark as read"}: ${m.title}`, onclick: () => send("/api/notices/read", {...(d.group ? body : {ids: m.ids}), read: !m.read})}, m.read ? "Mark as new" : "Mark as read"),
        can("incidents") && !m.acked && m.open !== false && ["problem", "attention"].includes(m.severity) && h("button", {type: "button", class: "quiet", "aria-label": "Acknowledge: " + m.title, onclick: async () => { if (await send("/api/notices/ack", {matter: m.matter})) say("Acknowledged"); }}, "Acknowledge"), wrap)));
  }
  /** What the bell counts and what is in the list, for this person only. */
  function follow() {
    const w = last.wishes, bad = errorLine(), [group, groupField] = check("w-group", "Put together what belongs together", w.group, "An outage, what failed because of it and its end are then one entry."), [least, leastField] = choose("w-least", "How bad must it be?", [["healthy", "Everything"], ["attention", "Attention and problems"], ["problem", "Only problems"]], w.least);
    const list = (values, on) => values.map(([v, t]) => { const e = h("input", {type: "checkbox", value: v, checked: on(v)}); return h("label", {class: "plaincheck"}, e, t); }), chosen = l => l.map(x => x.querySelector("input")), kinds = list(last.kinds, k => !w.off.includes(k)), sites = last.sites.length > 1 ? list(last.sites.map(x => [x.id, x.name]), k => !w.sites.length || w.sites.includes(k)) : [];
    const box = dialog("What I follow", h("form", {class: "stack", onsubmit: async ev => { ev.preventDefault(); bad.textContent = ""; const here = chosen(sites); if (here.length && !here.some(e => e.checked)) { bad.textContent = "Choose at least one location."; return; }
      try { draw(await api("/api/notices/wishes", {body: {group: group.checked, least: least.value, off: chosen(kinds).filter(e => !e.checked).map(e => e.value), sites: here.every(e => e.checked) ? [] : here.filter(e => e.checked).map(e => Number(e.value))}})); box.close(); say("Saved"); known = ""; go(0); } catch (e) { bad.textContent = e.message; } }},
    h("p", {class: "dim"}, "This is only for you: what the bell counts and what the list shows. Everything stays in the history. Which messages are sent by email is a setting for everybody."), groupField, leastField, h("fieldset", null, h("legend", null, "Kinds"), h("div", {class: "partpick"}, kinds)), sites.length ? h("fieldset", null, h("legend", null, "Locations"), h("div", {class: "partpick"}, sites)) : null, bad, h("div", {class: "row"}, h("button", {class: "primary"}, "Save"), button("Cancel", null, () => box.close()))));
  }
  state.leave = poll(load, 15000, failed);
}
