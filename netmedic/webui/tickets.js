// Tickets in Zoho Desk: a list, one ticket with its history and notes, the form in which a new one is read and changed before it is sent, and the box for other pages.
import {ago, api, button, can, check, choose, confirmButton, copy, errorLine, h, input, linkButton, linked, loading, monitorTabs, pager, plural, poll, queryText, redraw, say, state, statusIcon, table, when} from "/api.js";
import {extend, stateLine} from "/connections.js";
import {titled} from "/frame.js";
import {icon} from "/icons.js";

const outside = (href, text) => h("a", {class: "button", href, target: "_blank", rel: "noopener noreferrer"}, icon("arrow", 18), h("span", null, text));
const failure = error => e => { if (e.status !== 401) error.textContent = e.message; };
// An open ticket is neither good nor bad. Only one that could not be sent needs attention.
const sign = (t, n) => t.state === "there" && !t.closed ? icon("mail", n) : statusIcon(t.closed ? "healthy" : t.status, n);
export const ticketBadge = t => h("span", {class: "badge " + (t.closed ? "healthy" : t.state === "there" || t.status === "untested" ? "" : t.status)}, sign(t, 16), t.state_text);
const subject = t => t.subject.replace(/ \[NM-\w+\]$/, ""), title = t => (t.number ? `#${t.number} ` : "") + subject(t), person = t => t.assignee || (t.state === "there" ? "Nobody yet" : "–");
export const ticketsPage = (main, id, query) => id === "new" ? create(main, query) : id ? one(main, id) : list(main, query);
/** May this person see tickets at all? */
export const tickets = () => linked("desk") && can("technical details");
export const ticketLink = (kind, ref, text = "Create a ticket", props = {}) => linked("desk") && can("tickets") ? linkButton(text, "mail", "#/tickets/new" + queryText({kind, ref: String(ref)}), props) : null;
export const ticketTable = (rows, now) => table(["Ticket", "State", "Assigned to", "Last change"], rows.map(t => [h("span", null, h("a", {href: "#/tickets/" + t.id}, title(t)), h("span", {class: "dim small"}, h("br"), [t.auto ? "Created automatically" : `Created by ${t.who}`, t.priority && `priority ${t.priority}`].filter(Boolean).join(", "))),
  h("div", {class: "stack tight"}, ticketBadge(t), t.error && h("span", {class: "dim small"}, t.error)), person(t), h("span", {title: when(t.changed || t.created)}, ago(t.changed || t.created, now))]), {label: "Tickets"});

/** The tickets about one thing, on the page of that thing: a section that fills itself, or null. inside: it is a part of another section. */
export function ticketBox(kind, ref, inside) {
  if (!tickets()) return null;
  const error = errorLine(), rows = h("div"), row = h("div", {class: "row"}), more = h("div"), box = h("section", {class: inside ? "stack" : "panel", "data-tickets": kind}, h(inside ? "h3" : "h2", null, "Tickets"), error, rows, row, more), failed = failure(error);
  let blocked = null;
  const number = () => {
    const [e, f] = input("t-number", "Number of the ticket", "", "As Zoho Desk shows it, for example 1234.", {maxLength: 20, inputMode: "numeric"}), ok = h("button", {class: "primary"}, "Link it"), form = h("form", {class: "inset stack"}, f, h("div", {class: "row"}, ok, button("Cancel", null, () => more.replaceChildren())));
    form.addEventListener("submit", async ev => { ev.preventDefault(); ok.disabled = true; error.textContent = ""; try { await api("/api/tickets/link", {body: {kind, ref: String(ref), number: e.value}}); more.replaceChildren(); say("Linked"); await load(); } catch (x) { failed(x); ok.disabled = false; } });
    more.replaceChildren(form); e.focus();
  };
  async function load() {
    const d = await api("/api/tickets/about" + queryText({kind, ref: String(ref)}));
    redraw(rows, d.tickets.length ? ticketTable(d.tickets, d.now) : h("p", {class: "dim"}, "None yet."));
    if (d.blocked !== blocked) { blocked = d.blocked; redraw(row, d.may ? [blocked ? null : ticketLink(kind, ref), button("Link an existing ticket", "plus", number)] : null); }
  }
  load().catch(failed);
  box.refresh = () => load().catch(failed);
  return box;
}

function list(main, query) {
  const f = {q: query.get("q") || "", state: query.get("state") || "open", device: query.get("device") || "", page: 0}, error = errorLine(), top = h("section", {class: "panel"}), filters = h("div", {class: "filters", role: "search"}), found = h("p", {class: "dim", role: "status"}), rows = h("div"), failed = failure(error);
  let known = "", wait;
  const again = () => { f.page = 0; known = ""; load().catch(failed); }, search = h("input", {type: "search", id: "t-q", value: f.q, placeholder: "Number, subject, person or reference", autocomplete: "off", oninput: () => { clearTimeout(wait); wait = setTimeout(() => { f.q = search.value.trim(); again(); }, 300); }});
  const [pick, fPick] = choose("t-state", "State", [["open", "Open"], ["unsent", "Not sent yet"], ["closed", "Closed"], ["all", "All"]], f.state);
  pick.addEventListener("change", () => { f.state = pick.value; again(); });
  filters.append(h("div", {class: "field grow"}, h("label", {htmlFor: "t-q"}, "Search"), search), fPick);
  main.append(h("div", {class: "pagehead"}, h("h1", null, "Tickets"), h("p", {class: "lead"}, "What was reported to Zoho Desk from here, and how far it is.")), monitorTabs("tickets"), error, top, h("section", {class: "panel"}, filters, found, rows));
  async function load(alive = () => true) {
    const d = await api("/api/tickets" + queryText(f));
    if (!alive()) return;
    error.textContent = "";
    const now = JSON.stringify([d.tickets, d.state, f, Math.floor(d.now / 60)]);
    if (now === known) return;
    known = now;
    redraw(top, stateLine(d.state, d.now), d.state.error && d.state.worked ? h("p", {class: "dim"}, "What you see below is from the last successful synchronization.") : null);
    redraw(found, plural(d.total, "ticket"), f.device && [" about one device. ", h("a", {href: "#/tickets"}, "Show all")]);
    redraw(rows, d.tickets.length ? ticketTable(d.tickets, d.now) : h("p", null, f.q || f.state !== "open" ? "Nothing fits." : "No open ticket. Make one from an incident, a device, a warning or the result of a test."), pager(d, p => { f.page = p; known = ""; load().catch(failed); }));
  }
  state.leave = poll(load, 15000, failed);
}

let pending = null;
export function attachGuided(id, text) {
  pending = {id: String(id), text: text.slice(-16000)};
  location.hash = "#/tickets/new" + queryText({kind: "device", ref: String(id), guided: "1"});
}
async function create(main, query) {
  const report = query.has("guided") && pending && pending.id === query.get("ref") ? pending.text : "";
  pending = null;
  const kind = query.get("kind") || "", ref = query.get("ref") || "", error = errorLine(), box = h("div", {class: "stack"}, loading());
  main.append(h("div", {class: "pagehead"}, h("h1", null, "New ticket"), h("p", {class: "lead"}, "Read it, change what you like, then send it.")), error, box);
  let d;
  try { d = await api("/api/tickets/draft" + queryText({kind, ref})); } catch (e) { box.replaceChildren(); return failure(error)(e); }
  if (d.same.length) return box.replaceChildren(h("section", {class: "panel"}, h("p", {class: "row nowrap start"}, statusIcon("attention", 20), h("b", null, "There is an open ticket about this already.")), ticketTable(d.same, d.now), h("p", {class: "dim"}, "Open it to add a note. This way, nobody works on the same problem twice.")));
  const [subject, fSubject] = input("t-subject", "Subject", d.subject, `NetMedic adds its reference [${d.mark}], so that the ticket is found again.`, {maxLength: 230, spellcheck: true}), [text, fText] = input("t-text", "Description", d.text, d.hides ? "Internal addresses were replaced by words such as PRIVATE-IP-1. Passwords and tokens are always taken out." : "Passwords and tokens are always taken out.", {rows: 20, maxLength: 30000, spellcheck: true});
  const free = (id, label, now, options) => { const [e, f] = input(id, label, now, "", {maxLength: 200}); const names = h("datalist", {id: id + "-list"}, options.map(([v]) => h("option", {value: v}))); e.setAttribute("list", id + "-list"); f.append(names); return [e, f]; };
  const [priority, fPriority] = free("t-priority", "Priority", d.priority, d.choices.priority), [category, fCategory] = free("t-category", "Category", d.category, d.choices.category), [agent, fAgent] = choose("t-agent", "Assigned to", [["", "As the rules of Zoho Desk decide"], ...d.choices.agent], d.agent), [email, fEmail] = input("t-email", "Email address of the contact", d.email, "", {type: "email", maxLength: 200});
  const [attach, fAttach] = check("t-attach", "Attach the report", d.attach && d.report, "A page with the details, without internal addresses. The contact does not see it."), send = h("button", {class: "primary"}, icon("mail", 18), h("span", null, "Send to Zoho Desk"));
  const [include, field] = check("guided-attach", "Attach guided results privately", true, "Review the output below before sending.");
  fSubject.classList.add("wide"); fText.classList.add("wide");
  const form = h("form", {class: "stack", novalidate: true}, d.others.length ? h("section", {class: "panel"}, h("p", {class: "row nowrap start"}, statusIcon("untested", 20), h("span", null, "There are open tickets about the same device. Is one of them about this?")), ticketTable(d.others, d.now)) : null,
    h("section", {class: "panel"}, h("p", {class: "dim"}, `About: ${d.title}. Department in Zoho Desk: ${d.department}.`), h("div", {class: "fields"}, fSubject, fText, fPriority, fCategory, fAgent, fEmail, d.report ? fAttach : null, report && field, report && h("pre", {class:"wide"}, report)), h("div", {class: "row"}, send, button("Cancel", null, () => history.back()))));
  form.addEventListener("submit", async ev => {
    ev.preventDefault(); send.disabled = true; error.textContent = "";
    try { const x = await api("/api/tickets", {body: {kind, ref, mark: d.mark, subject: subject.value, text: text.value, agent: agent.value, priority: priority.value, category: category.value, email: email.value, attach: d.report && attach.checked, ...(report && include.checked ? {terminal: report} : {})}}); say(x.ticket.state === "there" ? "The ticket was created" : "The ticket is waiting"); location.replace("#/tickets/" + x.ticket.id); }
    catch (e) { failure(error)(e); send.disabled = false; error.scrollIntoView({block: "center"}); }
  });
  box.replaceChildren(form);
}

function one(main, id) {
  const error = errorLine(), head = h("div", {class: "pagehead"}, h("h1", null, "Ticket")), box = h("section", {class: "panel verdictbox"}, loading()), about = h("section", {class: "panel"}), log = h("div"), text = h("textarea", {id: "t-note", rows: 3, maxLength: 10000, "aria-describedby": "t-note-help"}), send = h("button", {class: "primary"}, "Add the note"), failed = failure(error);
  const form = h("form", {class: "stack tight", hidden: true}, h("div", {class: "field wide"}, h("label", {htmlFor: "t-note"}, "Private note"), text, h("small", {id: "t-note-help"}, "Zoho Desk shows it with your name to technicians, not to the contact.")), h("div", {class: "row"}, send)), notes = h("section", {class: "panel"}, h("h2", null, "History"), form, log);
  let known = "";
  main.append(h("nav", {class: "crumbs", "aria-label": "Way back"}, h("a", {href: "#/tickets"}, icon("back", 16), "All tickets")), head, error, box, about, notes);
  const act = async (body, said) => { error.textContent = ""; try { draw(await api("/api/tickets/" + id, {body})); say(said); return true; } catch (e) { failed(e); return false; } };
  form.addEventListener("submit", async ev => { ev.preventDefault(); send.disabled = true; if (await act({note: text.value}, "Added")) text.value = ""; send.disabled = false; });
  function draw(d) {
    const t = d.ticket, now = JSON.stringify(t) + Math.floor(d.now / 60);
    if (now === known) return;
    known = now; titled(title(t));
    redraw(head, h("h1", null, subject(t)), h("p", {class: "dim"}, t.number ? `Ticket #${t.number} in Zoho Desk` : "Not in Zoho Desk"));
    box.className = "panel verdictbox " + (t.closed ? "healthy" : t.state === "there" || ["untested", "running"].includes(t.status) ? "" : t.status);
    redraw(box, h("div", {class: "row"}, ticketBadge(t), t.auto && h("span", {class: "badge"}, "Created automatically")), t.error && h("p", {class: "error"}, t.error), t.state === "waiting" && h("p", null, "It is sent by itself as soon as Zoho Desk can be reached.", t.next > d.now && ` Next try: ${when(t.next)}.`), t.state === "unsure" && h("p", null, "The connection broke while it was sent. NetMedic looks in Zoho Desk whether it is there, before it sends anything again."),
      h("dl", {class: "kv"}, [["Assigned to", person(t)], ["Priority", t.priority], ["Created", `${when(t.created)} by ${t.who}`], ["Last change", t.changed && when(t.changed)], ["Read from Zoho Desk", t.checked && t.state === "there" && ago(t.checked, d.now)]].filter(r => r[1]).map(([k, v]) => [h("dt", null, k), h("dd", null, v)])),
      h("div", {class: "row"}, t.link && outside(t.link, "Open in Zoho Desk"), d.may && t.state === "there" && button("Read the state now", "again", ev => { ev.currentTarget.disabled = true; act({look: true}, "Read").finally(() => { known = ""; }); }), d.may && ["waiting", "failed"].includes(t.state) && confirmButton("Do not send it", "Withdraw this ticket?", () => act({withdraw: true}, "Withdrawn"))));
    redraw(about, h("h2", null, "What it is about"), h("ul", {class: "plainlist"}, t.about.map(a => h("li", null, h("span", {class: "dim"}, a.kind_text + ": "), a.link ? h("a", {href: a.link}, a.text || "open") : a.text)), t.devices.filter(([k]) => !t.about.some(a => a.kind === "device" && a.link.endsWith("/" + k))).map(([k, n]) => h("li", null, h("span", {class: "dim"}, "Device: "), h("a", {href: "#/devices/" + k}, n)))),
      t.text && h("details", null, h("summary", null, t.state === "there" ? "The text that was sent" : "The text"), h("p", {class: "pre"}, t.text)));
    redraw(log, h("ul", {class: "plainlist"}, t.log.map(x => h("li", null, h("span", {class: "dim small"}, `${when(x.time)}, ${x.who}`), h("br"), h("b", null, x.action), x.text && x.action !== "Ticket created" ? h("span", {class: "pre"}, h("br"), x.text) : null))));
    form.hidden = !d.may || t.state !== "there"; notes.hidden = form.hidden && !t.log.length;
  }
  state.leave = poll(async alive => { const d = await api("/api/tickets/" + id); if (alive()) draw(d); }, 15000, failed);
}

/** On the home page: how many tickets are open, and the newest of them. */
export async function ticketsWidget(box) {
  const d = await api("/api/tickets/widget"), now = Date.now() / 1000;
  redraw(box, h("section", {class: "panel", "aria-label": "Tickets"}, h("div", {class: "row spread"}, h("h2", null, "Tickets"), h("a", {href: "#/tickets"}, "Show all")), d.state.status === "healthy" ? null : stateLine(d.state, now),
    d.open || d.waiting ? h("div", {class: "row"}, h("span", {class: "badge"}, icon("mail", 16), `${d.open} open`), d.free ? h("span", {class: "badge attention"}, statusIcon("attention", 16), `${d.free} not assigned`) : null, d.waiting ? h("span", {class: "badge running"}, statusIcon("running", 16), `${d.waiting} waiting to be sent`) : null) : h("p", {class: "row"}, statusIcon("healthy", 20), "No open ticket."),
    d.tickets.length ? h("ul", {class: "plainlist"}, d.tickets.map(t => h("li", {class: "row nowrap start"}, sign(t, 18), h("span", null, h("a", {href: "#/tickets/" + t.id}, title(t)), h("span", {class: "dim"}, ` ${t.state_text}, ${t.assignee || "not assigned"}, ${ago(t.created, now)}`))))) : null));
}

// --- Settings > Connections > Zoho Desk
extend("desk", async () => ({
  before: d => h("details", {class: "panel", open: !d.connected}, h("summary", null, d.connected ? "How the access was made" : "How to give NetMedic access"), h("ol", null,
    h("li", null, "Open the API console of Zoho, for example ", h("b", null, "https://api-console.zoho.com"), " (with the end of your region), and choose Add Client > Self Client."), h("li", null, "Copy the client ID and the client secret into the fields below."),
    h("li", null, "Choose Generate Code there and enter these permissions as the scope: ", h("code", {class: "wrap"}, d.scopes), " ", button("Copy", null, ev => copy(d.scopes, ev.currentTarget))), h("li", null, "Choose a duration of 10 minutes, press Create, choose your Zoho Desk, and copy the code into the field below. Then save at once.")),
    h("p", {class: "dim"}, "The access belongs to the Zoho user who made the code. You can end it at any time in the Zoho account at Security or in the API console.")),
}));
