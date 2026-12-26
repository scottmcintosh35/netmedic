// The notification center, and the bell in the header that counts what is new.
import {$, ago, api, button, can, choose, dayText, errorLine, h, linkButton, pager, plural, poll, queryText, redraw, say, state, statusIcon, when} from "/api.js";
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

export async function noticesPage(main, _, query) {
  const f = {kind: "", severity: "", site: "", device: "", from: "", to: "", unread: "", page: 0}, error = errorLine(), rows = h("div", {class: "stack"}), filters = h("div", {class: "filters", role: "search"}), found = h("p", {class: "dim", role: "status"});
  for (const k of Object.keys(f)) if (query.get(k)) f[k] = k === "page" ? Number(query.get(k)) || 0 : query.get(k);
  const all = button("Mark all as read", "healthy", async () => { if (last) await send("/api/notices/read", {all: Math.max(0, ...last.notices.map(n => n.id), newest)}); }), admin = can("alerts");
  main.append(h("div", {class: "pagehead"}, h("h1", null, "Notifications"), h("p", {class: "lead"}, "Everything that happened, whether or not it was also sent as a message.")), error, h("section", {class: "panel"}, filters, h("div", {class: "row spread"}, found, h("div", {class: "row"}, all, admin && linkButton("Quiet hours and summaries", "settings", "#/settings/alerts"))), rows));
  let last = null, known = "", newest = 0, turn = 0, built = false;
  const seconds = (d, plus) => { if (!d) return ""; const [y, m, x] = d.split("-").map(Number); return Math.floor(new Date(y, m - 1, x + plus).getTime() / 1000); }, wanted = () => queryText({...f, from: seconds(f.from, 0), to: seconds(f.to, 1)});
  const go = page => { f.page = page; history.replaceState(null, "", "#/notices" + queryText(f)); load().catch(failed); }, failed = e => { if (e.status !== 401) error.textContent = e.message; };
  async function send(path, body) { error.textContent = ""; try { draw(await api(path, {body})); known = ""; await load(); } catch (e) { failed(e); } }
  function build(d) {
    built = true;
    const pick = (key, label, options) => { const [e, box] = choose("f-" + key, label, [["", "All"], ...options.map(([v, t]) => [String(v), t])], f[key]); e.addEventListener("change", () => { f[key] = e.value; go(0); }); return box; };
    const day = (key, label) => { const e = h("input", {type: "date", id: "f-" + key, value: f[key], onchange: () => { f[key] = e.value; go(0); }}); return h("div", {class: "field"}, h("label", {htmlFor: "f-" + key}, label), e); };
    const unread = h("input", {type: "checkbox", checked: f.unread === "1", onchange: () => { f.unread = unread.checked ? "1" : ""; go(0); }});
    filters.append(pick("kind", "Kind", d.kinds.filter(([k]) => can("technical details") || !["backup", "system"].includes(k))), pick("severity", "Severity", d.severities), ...(d.sites.length > 1 ? [pick("site", "Location", d.sites.map(x => [x.id, x.name]))] : []), ...(d.devices.length ? [pick("device", "Device", d.devices.map(x => [x.id, x.name]))] : []), day("from", "From"), day("to", "Until"), h("label", {class: "plaincheck"}, unread, "Only new ones"));
  }
  async function load(alive = () => true) {
    const mine = ++turn, d = await api("/api/notices" + wanted());
    if (!alive() || mine !== turn) return;
    error.textContent = ""; last = d; draw(d);
    if (!built) build(d);
    newest = Math.max(newest, ...d.notices.map(n => n.id));
    all.disabled = !d.unread;
    const now = JSON.stringify([d.notices, d.total, Math.floor(d.now / 60)]);
    if (now === known) return;
    known = now;
    found.textContent = d.total ? `${plural(d.total, "notification")}${d.unread ? ", " + d.unread + " new" : ""}` : "";
    const day = t => { const x = new Date(t * 1000); return `${x.getFullYear()}-${x.getMonth() + 1}-${x.getDate()}`; }, groups = [];
    for (const n of d.notices) { const g = groups[groups.length - 1]; if (g && g[0] === day(n.last)) g[1].push(n); else groups.push([day(n.last), [n]]); }
    redraw(rows, groups.length ? groups.map(([date, list]) => h("section", null, h("h2", {class: "dayname"}, date === day(d.now) ? "Today" : dayText(date)), h("ul", {class: "notices"}, list.map(n => item(n, d))))) : h("p", {class: "row nowrap start"}, statusIcon("healthy", 20), h("span", null, Object.entries(f).some(([k, v]) => v && k !== "page") ? "Nothing fits these filters." : "Nothing has happened yet.")), pager(d, go));
  }
  function item(n, d) {
    const read = () => { if (!n.read) api("/api/notices/read", {body: {ids: [n.id]}}).then(draw).catch(() => {}); };
    return h("li", {class: n.read ? "notice" : "notice new"}, statusIcon(n.severity, 22), h("div", null, h("div", {class: "row"}, h("h3", null, n.link ? h("a", {href: n.link, onclick: read}, n.title) : n.title), !n.read && h("span", {class: "badge running"}, "New"), n.count > 1 && h("span", {class: "badge"}, `${n.count} times`)),
      n.body && h("p", {class: "pre"}, n.body), n.detail && h("p", {class: "dim small mono"}, n.detail), h("p", {class: "dim small"}, `${when(n.last, true)} (${ago(n.last, d.now)})`, n.site_name && ` · ${n.site_name}`, n.acked && ` · Acknowledged${n.acked_by ? " by " + n.acked_by : ""}`),
      h("div", {class: "row small"}, h("button", {type: "button", class: "quiet", "aria-label": `${n.read ? "Mark as new" : "Mark as read"}: ${n.title}`, onclick: () => send("/api/notices/read", {ids: [n.id], read: !n.read})}, n.read ? "Mark as new" : "Mark as read"), can("incidents") && !n.acked && ["problem", "attention"].includes(n.severity) && h("button", {type: "button", class: "quiet", "aria-label": "Acknowledge: " + n.title, onclick: async () => { await send(`/api/notices/${n.id}/ack`, {}); say("Acknowledged"); }}, "Acknowledge"))));
  }
  const end = poll(load, 15000, failed);
  state.leave = end;
}
