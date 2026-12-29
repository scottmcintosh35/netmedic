// Incidents: an outage and everything that failed with it, what was done about it, and the history of all of them.
import {$, advanced, api, button, can, confirmButton, duration, errorLine, h, linkButton, loading, monitorTabs, pager, plural, poll, queryText, redraw, say, state, statusIcon, table, upper, when} from "/api.js";
import {aboutCase} from "/about.js";
import {titled} from "/frame.js";
import {icon} from "/icons.js";
import {outageParts} from "/outageview.js";
import {ticketBox} from "/tickets.js";

const STATE = {open: ["problem", "problem", "Still going on"], recovered: ["running", "healthy", "Recovered"], resolved: ["healthy", "healthy", "Resolved"]};
export const stateBadge = i => { const [cls, pic, text] = i.planned ? ["untested", "stopped", "Planned maintenance"] : STATE[i.state]; return h("span", {class: "badge " + cls}, icon(pic, 16), text); };
export const incidentsPage = (main, id, query) => id ? one(main, id) : list(main, query);

async function list(main, query) {
  const f = {q: "", state: "", site: "", days: "", part: "", page: 0}, error = errorLine(), again = h("div"), found = h("p", {class: "dim", role: "status"}), rows = h("div", {class: "stack"}), only = h("div");
  for (const k of Object.keys(f)) if (query.get(k)) f[k] = k === "page" ? Number(query.get(k)) || 0 : query.get(k);
  const field = (key, label, options) => { const e = h("select", {id: "i-" + key, onchange: () => { f[key] = e.value; go(0); }}, options.map(([v, t]) => h("option", {value: v, selected: String(v) === f[key]}, t))); return h("div", {class: "field"}, h("label", {htmlFor: "i-" + key}, label), e); };
  const search = h("input", {type: "search", id: "i-q", value: f.q, placeholder: can("technical details") ? "A name, a note or a number" : "For example internet", autocomplete: "off"}), sites = h("div", {class: "field", hidden: true});
  search.addEventListener("input", () => { clearTimeout(search.timer); search.timer = setTimeout(() => { f.q = search.value.trim(); go(0); }, 300); });
  main.append(h("div", {class: "pagehead"}, h("h1", null, "Incidents"), h("p", {class: "lead"}, "When something stops working, NetMedic opens an incident. What fails because of it is part of the same one.")), monitorTabs("incidents"), error, again,
    h("section", {class: "panel"}, h("div", {class: "filters", role: "search"}, h("div", {class: "field grow"}, h("label", {htmlFor: "i-q"}, "Search"), search), field("state", "State", [["", "All"], ["open", "Still going on"], ["new", "Not acknowledged"], ["recovered", "Recovered"], ["resolved", "Resolved"]]), sites,
      field("days", "Time", [["", "Any time"], ["1", "Last 24 hours"], ["7", "Last 7 days"], ["30", "Last 30 days"], ["90", "Last 90 days"], ["365", "Last year"]])), only, found, rows));
  let known = "", turn = 0;
  const go = page => { f.page = page; history.replaceState(null, "", "#/incidents" + queryText(f)); load().catch(failed); }, failed = e => { if (e.status !== 401) error.textContent = e.message; };
  async function load(alive = () => true) {
    const mine = ++turn, d = await api("/api/incidents" + queryText(f));
    if (!alive() || mine !== turn) return;
    error.textContent = "";
    const now = JSON.stringify([d.incidents, d.recurring, d.total, Math.floor(d.now / 60)]);
    if (now === known) return;
    known = now;
    if (d.sites.length > 1 && sites.hidden) { const e = h("select", {id: "i-site", onchange: () => { f.site = e.value; go(0); }}, h("option", {value: ""}, "All"), d.sites.map(x => h("option", {value: x.id, selected: String(x.id) === f.site}, x.name))); sites.append(h("label", {htmlFor: "i-site"}, "Location"), e); sites.hidden = false; }
    const several = d.sites.length > 1, name = f.part && (d.recurring.find(r => r.root === f.part) || d.incidents[0] || {}).name;
    redraw(only, f.part ? h("p", {class: "row"}, "Only: ", h("b", null, name || "one part"), h("button", {type: "button", onclick: () => { f.part = f.site = ""; if ($("i-site")) $("i-site").value = ""; go(0); }}, "Show all")) : null);
    redraw(again, d.recurring.length && !f.part ? h("section", {class: "panel"}, h("div", {class: "sectionhead flush"}, h("h2", null, "What keeps coming back"), h("p", {class: "dim"}, `At least ${Math.min(...d.recurring.map(r => r.n), 3)} times in ${d.recurring[0].days} days. A single cause is likely.`)),
      h("ul", {class: "plainlist"}, d.recurring.slice(0, 6).map(r => h("li", {class: "row spread"}, h("span", null, h("b", null, r.name), r.site && r.site_name ? " at " + r.site_name : "", h("span", {class: "dim"}, ` · ${plural(r.n, "time")}, ${duration(r.seconds)} in total, last ${when(r.last)}`)), h("a", {href: "#/incidents" + queryText({part: r.root, site: several ? String(r.site) : ""}), onclick: ev => { ev.preventDefault(); f.part = r.root; f.site = several ? String(r.site) : ""; if ($("i-site")) $("i-site").value = f.site; go(0); }}, "Show them"))))) : null);
    found.textContent = d.total ? plural(d.total, "incident") : "";
    redraw(rows, d.incidents.length ? table(["What", ...(several ? ["Location"] : []), "Began", "Lasted", "State"], d.incidents.map(i => [h("span", {class: "row nowrap start"}, statusIcon(i.planned ? "stopped" : i.state === "open" ? "problem" : "healthy", 20), h("span", null, h("a", {href: "#/incidents/" + i.id}, i.title), h("span", {class: "dim small"}, h("br"), `No. ${i.id}`, i.affected.length > 1 && `, ${i.affected.length} parts affected`, i.notes > 0 && can("incidents") && `, ${plural(i.notes, "note")}`, i.repeat > 2 && `, ${i.repeat} times in 30 days`))),
      ...(several ? [i.site_name] : []), when(i.start), i.end ? duration(i.end - i.start) : i.asof ? "Going on at the last report" : duration(d.now - i.start) + " so far", h("span", {class: "stack tight"}, stateBadge(i), !i.acked && !i.planned && !i.end ? h("span", {class: "dim small"}, "Not acknowledged") : null)]), {label: "Incidents"})
      : h("p", {class: "row nowrap start"}, f.q || f.state || f.days || f.part || f.site ? "Nothing fits. Try fewer words or another time." : [statusIcon("healthy", 20), h("span", null, "There has been no incident. They appear here by themselves once the network is watched.")]), pager(d, go));
  }
  const stop = poll(load, 15000, failed);
  state.leave = () => { stop(); clearTimeout(search.timer); };
}

async function one(main, id) {
  const error = errorLine(), head = h("div", {class: "pagehead"}, h("h1", null, "Incident " + id)), summary = h("section", {class: "panel verdictbox"}, loading()), affected = h("section", {class: "panel"}), notes = h("section", {class: "panel"}), earlier = h("section", {class: "panel"}), staff = can("incidents");
  const path = (format, more = "") => `/api/incidents/${encodeURIComponent(id)}?format=${format}${more}`, file = (text, format) => h("a", {class: "button", href: path(format, "&download=1")}, icon("download", 18), h("span", null, text)), print = h("div", {class: "row"}, h("a", {class: "button", target: "_blank", rel: "noopener", href: path("html", "&print=1")}, icon("print", 18), h("span", null, "Print or save as PDF")), file("Web page", "html"), file("Text file", "text"), file("JSON", "json"));
  main.append(h("nav", {class: "crumbs", "aria-label": "Way back"}, h("a", {href: "#/incidents"}, icon("back", 16), "All incidents"), staff && h("a", {href: "#/outages"}, icon("attention", 16), "Outages")), head, error, summary);
  const send = async (body, method = "POST", more = "") => { error.textContent = ""; try { const x = await api(`/api/incidents/${encodeURIComponent(id)}${more}`, method === "POST" ? {body} : {method}); if (x.moved) location.hash = "#/incidents/" + body.into; else show(x); return true; } catch (e) { error.textContent = e.message; return false; } };
  // The forms stay as they are while the rest of the page is refreshed, so that nobody loses what they are typing.
  const writer = (key, label, text, help, name) => { const e = h("textarea", {id: key, rows: 3, maxLength: 5000, "aria-describedby": key + "-help"}), b = h("button", {class: "primary"}, text), f = h("form", {class: "stack tight"}, h("div", {class: "field wide"}, h("label", {htmlFor: key}, label), e, h("small", {id: key + "-help"}, help)), h("div", {class: "row"}, b)); f.addEventListener("submit", async ev => { ev.preventDefault(); b.disabled = true; if (await send({[name]: e.value})) { e.value = ""; say("Saved"); } b.disabled = false; }); return f; };
  const noteList = h("div"), solution = h("div"), noteForm = writer("n-note", "Add a note", "Save note", "What was found, what was tried, who was called.", "note"), solveForm = writer("n-solve", "What was the cause, and what solved it?", "Save solution", "It is found again by the search when the same thing happens once more.", "resolution");
  const outage = outageParts(send);
  let known = "";
  function show(d) {
    const now = JSON.stringify([d, 0]).replace(/"now":[\d.]+/, "") + Math.floor(d.now / 60);
    if (now === known) return;
    known = now; titled(d.title); outage.update(d);
    redraw(head, h("h1", null, d.title), h("p", {class: "dim"}, `Incident ${d.id}`, d.site_name && ` · ${d.site_name}`));
    summary.className = "panel verdictbox " + (d.planned ? "" : d.state === "open" ? "problem" : "healthy");
    redraw(summary, h("div", {class: "row"}, stateBadge(d), d.repeat > 1 && !d.planned && h("a", {class: "badge attention", href: "#/incidents" + queryText({days: "30", q: d.name})}, statusIcon("attention", 16), `${d.repeat} times in 30 days`)), !d.end && h("p", null, d.meaning),
      h("dl", {class: "kv"}, [["Began", when(d.start)], ["Works again since", d.end ? when(d.end) + (d.cut ? " (nobody watched when it ended)" : "") : "Not yet"], [d.end ? "Lasted" : d.asof ? "Lasted at least" : "Lasts for", d.asof ? h("span", null, duration(Math.max(0, d.asof - d.start)), h("span", {class: "dim"}, ` (the location does not report; its last report is from ${when(d.asof)})`)) : duration((d.end || d.now) - d.start)], ["Location", d.site_name], ["Acknowledged", d.planned ? null : d.acked ? when(d.acked) + (d.acked_by ? " by " + d.acked_by : "") : "Nobody has yet"]].filter(r => r[1]).map(([k, v]) => [h("dt", null, k), h("dd", null, v)])),
      h("div", {class: "row"}, staff && !d.acked && !d.planned && button("Acknowledge", "user", ev => { ev.currentTarget.disabled = true; send({acknowledge: true}); }, {class: "primary", title: "Tell the others that somebody takes care of it"}), !d.site && h("a", {class: "button", href: "#/monitor?period=" + (d.now - d.start < 86400 ? "24h" : d.now - d.start < 6 * 86400 ? "7d" : "30d")}, icon("pulse", 18), h("span", null, "See it on the time line")), !d.site && d.state === "open" && h("a", {class: "button", href: can("devices") ? "#/changes/history" : "#/changes"}, icon("compare", 18), h("span", null, "What changed?")), d.state === "open" && !d.planned && can("status page") && linkButton("Post an announcement", "info", "#/status/edit?incident=" + d.id)));
    redraw(affected, h("h2", null, d.affected.length > 1 ? "What failed" : "The part that failed"), table(["Part", "Began", "Ended", "Lasted"], d.affected.map(p => [h("span", {class: "row nowrap start"}, statusIcon(p.kind === "slow" ? "attention" : "problem", 18), h("span", null, h("b", null, p.name), p.kind === "slow" && " (slow or losing data)", p.detail && advanced() && h("span", {class: "dim small"}, h("br"), upper(p.detail)))), when(p.start), p.end ? when(p.end) : h("b", null, "Still going on"), duration((p.end || d.now) - p.start)]), {label: "What failed"}),
      d.elsewhere.length ? [h("h3", null, "At the same time at other locations"), h("ul", {class: "plainlist"}, d.elsewhere.map(x => h("li", null, h("a", {href: "#/incidents/" + x.id}, x.site_name || "This location"), h("span", {class: "dim"}, ` ${x.name}, from ${when(x.start)}${x.end ? " to " + when(x.end) : " until now"}`)))), h("p", {class: "dim"}, "Look for a cause that these locations share, such as the provider.")] : null,
      d.reported.length ? [h("h3", null, "What the location recorded itself in this time"), h("ul", {class: "plainlist"}, d.reported.map(x => h("li", null, h("a", {href: "#/incidents/" + x.id}, x.name), h("span", {class: "dim"}, ` from ${when(x.start)}${x.end ? " to " + when(x.end) : " until now"}`))))] : null);
    if (staff) {
      redraw(noteList, d.note_list.length ? h("ul", {class: "plainlist"}, d.note_list.map(n => h("li", {class: "row spread start"}, h("span", null, h("span", {class: "dim small"}, `${n.author}, ${when(n.time)}`), h("span", {class: "pre"}, h("br"), n.text)), n.author === state.me.name || can("accounts") ? confirmButton("Delete", "Delete this note?", () => send(null, "DELETE", "/notes/" + n.id), {"aria-label": `Delete the note of ${n.author}`}) : null))) : h("p", {class: "dim"}, "No note yet."));
      redraw(solution, d.resolution ? h("div", {class: "verdictbox flat healthy"}, h("b", null, "Solution"), h("p", {class: "pre"}, d.resolution), h("p", {class: "dim small"}, `${d.resolved_by}, ${when(d.resolved)}`)) : null);
      solveForm.hidden = d.state === "open" || d.planned; solveForm.querySelector("label").textContent = d.resolution ? "Change the solution" : "What was the cause, and what solved it?";
    }
    redraw(earlier, h("h2", null, "Earlier incidents of the same part"), h("ul", {class: "plainlist"}, d.earlier.map(x => h("li", null, h("a", {href: "#/incidents/" + x.id}, when(x.start)), h("span", {class: "dim"}, ` ${x.end ? duration(x.end - x.start) : "still going on"}`), x.resolution && h("p", {class: "pre"}, "Solution then: " + x.resolution)))));
    earlier.hidden = !d.earlier.length;
    if (!affected.isConnected) { if (staff) notes.append(h("h2", null, "Notes and solution"), solution, noteList, noteForm, solveForm); summary.after(...[...outage.parts, affected, aboutCase(id), d.planned ? null : ticketBox("case", id), staff && notes, earlier, h("section", {class: "panel"}, h("h2", null, "Report"), h("p", {class: "dim"}, "Everything on this page, ready to print or to send."), print, h("p", null, h("a", {href: "#/reports/incident?incident=" + encodeURIComponent(id)}, "Report with findings and recommended actions")))].filter(Boolean)); }
  }
  const stop = poll(async alive => { const d = await api("/api/incidents/" + encodeURIComponent(id)); if (alive()) show(d); }, 15000, e => { if (e.status !== 401) error.textContent = e.message; });
  state.leave = stop;
}
