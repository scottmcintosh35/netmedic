// The search in the log messages (syslog) that devices have sent, and the lines around an incident.
import {api, button, can, choose, errorLine, h, linkButton, monitorTabs, poll, queryText, redraw, state, statusIcon, table, when} from "/api.js";
import {extend, stateLine} from "/connections.js";

const HOUR = 3600, SPANS = [["1", "Last hour"], ["6", "Last 6 hours"], ["24", "Last day"], ["168", "Last 7 days"], ["720", "Last 30 days"], ["9600", "Everything"]];
const line = (r, where = true) => [h("span", {class: "nowrap"}, when(r.time)), h("span", {class: "row nowrap start"}, statusIcon(r.status, 18), r.word), ...(where ? [r.device ? h("a", {href: "#/devices/" + r.device}, r.name) : h("span", {class: "mono"}, r.name)] : []), h("div", {class: "stack tight"}, r.app && h("span", {class: "small dim mono"}, r.app), h("span", {class: "pre"}, r.text))];
/** The lines of an incident, for its page. link: to the whole log of that time. */
export const logLines = rows => table(["When", "Importance", "Device", "Message"], rows.map(r => line(r)));
export const logLink = (values, text = "Search the log of this time") => can("devices") && can("technical details") ? linkButton(text, "search", "#/logs" + queryText(values)) : null;

export async function logsPage(main, _, query) {
  const fixed = query.get("from") && query.get("to"), f = {q: query.get("q") || "", level: query.get("level") || "7", device: query.get("device") || "", span: "24"}, error = errorLine(), top = h("div"), filters = h("div", {class: "filters", role: "search"}), found = h("p", {class: "dim", role: "status"}), rows = h("div"), older = h("div", {class: "row"});
  let known = "", built = "", shown = [], back = false;          // back: somebody reads older lines, so the page stays as it is
  main.append(h("div", {class: "pagehead"}, h("h1", null, "Logs"), h("p", {class: "lead"}, "What devices have written into their logs, in one place.")), monitorTabs("logs"), error, top, h("section", {class: "panel"}, filters, found, rows, older));
  const failed = e => { if (e.status !== 401) error.textContent = e.message; }, again = () => { known = ""; back = false; load().catch(failed); };
  function build(d) {
    let wait;
    const search = h("input", {type: "search", id: "l-q", value: f.q, maxLength: 200, placeholder: "Words, device or address; -word leaves out", autocomplete: "off", oninput: () => { clearTimeout(wait); wait = setTimeout(() => { f.q = search.value.trim(); again(); }, 400); }});
    const pick = (key, label, options) => { const [e, box] = choose("l-" + key, label, options, f[key]); e.addEventListener("change", () => { f[key] = e.value; again(); }); return box; };
    redraw(filters, h("div", {class: "field grow"}, h("label", {htmlFor: "l-q"}, "Search"), search), pick("level", "Importance", [["7", "Everything"], ...[6, 5, 4, 3, 2].map(n => [String(n), d.levels[n][1] + " and above"])]), pick("device", "Device", [["", "All"], ...d.devices.map(([i, n]) => [String(i), n])]), fixed ? null : pick("span", "Time", SPANS));
  }
  const ask = (now, before) => api("/api/logs" + queryText({q: f.q, device: f.device, before, ...(fixed ? {from: query.get("from"), to: query.get("to")} : {from: Math.max(1, Math.floor(now - Number(f.span) * HOUR))})}) + `&level=${f.level}`);
  const draw = d => {
    redraw(rows, shown.length ? table(["When", "Importance", "Device", "Message"], shown.map(r => line(r))) : h("p", null, d.state.on ? "No message fits. New ones appear here by themselves." : "There are no messages."));
    redraw(older, d.more ? button("Older messages", "history", async ev => { const b = ev.currentTarget; b.disabled = true; back = true; try { const more = await ask(d.now, shown[shown.length - 1].id); shown = [...shown, ...more.lines]; draw(more); } catch (e) { b.disabled = false; failed(e); } }) : null, back && !fixed ? button("Back to the newest", "again", again) : null);
  };
  async function load(alive = () => true) {
    if (back) return;
    const d = await ask(Date.now() / 1000);
    if (!alive() || back) return;
    error.textContent = "";
    const devices = JSON.stringify(d.devices);
    if (devices !== built && !filters.contains(document.activeElement)) { built = devices; build(d); }
    const now = JSON.stringify([d.lines.map(r => r.id), d.total, d.state.on, d.state.error, f]);
    if (now === known) return;
    known = now; shown = d.lines;
    redraw(top, !d.state.on ? h("section", {class: "panel"}, h("p", null, "The receiver for log messages is turned off."), can("connections") && h("div", {class: "row"}, linkButton("Set it up", "settings", "#/settings/connections?show=logs"))) : d.state.error ? h("section", {class: "panel"}, stateLine(d.state, d.now)) : null);
    redraw(found, `${d.many ? "More than " : ""}${d.total.toLocaleString("en-US")} ${d.total === 1 ? "message" : "messages"}`, fixed ? [` from ${when(d.start)} to ${when(d.end)}. `, h("a", {href: "#/logs" + queryText({device: f.device})}, "Show the newest")] : null);
    draw(d);
  }
  state.leave = poll(load, 10000, failed);
}
extend("logs", async () => ({below: async d => [h("section", {class: "panel"}, h("p", null, d.on ? [`${d.info.accepted} kept and ${d.info.ignored} ignored since the start${d.info.connections ? `, over ${d.info.connections} open ${d.info.connections === 1 ? "connection" : "connections"}` : ""}. The file has ${(d.info.size / 1048576).toFixed(1)} MB. `, h("a", {href: "#/logs"}, "Search the messages")] : "After you turn it on, the messages are at Monitoring > Logs."), h("p", {class: "dim"}, "Syslog over UDP and plain TCP does not prove who sent a message, and it is not encrypted. TLS encrypts it. However it arrives, a message never opens an incident and never changes the state of a device. Passwords that NetMedic recognizes in a message are replaced before it is stored. The messages are not in the backups."))]}));
