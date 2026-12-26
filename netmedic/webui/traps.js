// SNMP traps: what devices have reported by themselves, in plain words, with a search.
import {ago, api, can, choose, errorLine, h, linkButton, monitorTabs, pager, plural, poll, queryText, redraw, state, statusIcon, table, when} from "/api.js";
import {stateLine} from "/connections.js";

export async function trapsPage(main, _, query) {
  const f = {q: query.get("q") || "", severity: query.get("severity") || "", category: query.get("category") || "", device: query.get("device") || "", days: "", page: 0}, one = query.get("id"), error = errorLine(), top = h("div"), filters = h("div", {class: "filters", role: "search"}), rows = h("div"), found = h("p", {class: "dim", role: "status"});
  let known = "", built = false;
  main.append(h("div", {class: "pagehead"}, h("h1", null, "Traps"), h("p", {class: "lead"}, "Messages that devices have sent by themselves.")), monitorTabs("traps"), error, top, h("section", {class: "panel"}, filters, found, rows));
  const failed = e => { if (e.status !== 401) error.textContent = e.message; }, again = () => { f.page = 0; known = ""; load().catch(failed); };
  function build(d) {
    built = true;
    let wait;
    const search = h("input", {type: "search", id: "t-q", value: f.q, placeholder: "Device, address or text", autocomplete: "off", oninput: () => { clearTimeout(wait); wait = setTimeout(() => { f.q = search.value.trim(); again(); }, 300); }}), pick = (key, label, options) => { const [e, box] = choose("t-" + key, label, [["", "All"], ...options.map(([k, t]) => [String(k), t])], f[key]); e.addEventListener("change", () => { f[key] = e.value; again(); }); return box; };
    filters.append(h("div", {class: "field grow"}, h("label", {htmlFor: "t-q"}, "Search"), search), pick("severity", "Importance", d.severities), pick("category", "Kind", d.categories), pick("device", "Device", d.devices), pick("days", "Time", [[1, "Last day"], [7, "Last 7 days"], [30, "Last 30 days"]]));
  }
  const detail = t => h("details", {class: "small"}, h("summary", null, "Technical details"), h("dl", {class: "kv"}, [["Number of the event", h("span", {class: "mono"}, t.oid)], ["Sent by", h("span", {class: "mono"}, t.source)], ["Version", t.version], ...(t.detail.values || []).map(([k, v]) => [h("span", {class: "mono"}, k), h("span", {class: "mono"}, String(v))])].map(([k, v]) => [h("dt", null, k), h("dd", null, v)])));
  async function load(alive = () => true) {
    const d = await api("/api/traps" + (one ? queryText({id: one}) : queryText(f)));
    if (!alive()) return;
    if (!built && !one) build(d);
    const now = JSON.stringify([d.traps, d.state, f, Math.floor(d.now / 60)]);
    if (now === known) return;
    known = now;
    redraw(top, !d.state.on ? h("section", {class: "panel"}, h("p", null, "The receiver is turned off."), can("connections") && h("div", {class: "row"}, linkButton("Settings", "settings", "#/settings/connections?show=traps"))) : d.state.error ? h("section", {class: "panel"}, stateLine(d.state, d.now)) : null);
    redraw(found, one ? h("a", {href: "#/traps"}, "Show all") : plural(d.total, "message"));
    redraw(rows, d.traps.length ? table(["What", "Device", "When", "How often"], d.traps.map(t => [h("div", {class: "stack tight"}, h("div", {class: "row nowrap start"}, statusIcon(t.severity, 20), h("b", null, t.title)), h("p", null, t.text), h("div", {class: "row small"}, t.planned && h("span", {class: "badge"}, "During maintenance"), t.incident && h("a", {href: "#/incidents/" + t.incident}, "Belongs to an incident")), detail(t)), t.name ? h("a", {href: "#/devices/" + t.device}, t.name) : h("span", {class: "mono"}, t.source), h("span", {title: when(t.last)}, when(t.last), h("span", {class: "dim"}, ` (${ago(t.last, d.now)})`)), t.count > 1 ? `${t.count} times` : "Once"]), {label: "Traps", class: "wideleft"}) : h("p", null, f.q || f.severity || f.category || f.device || f.days ? "Nothing fits." : "Nothing has arrived yet."), pager(d, p => { f.page = p; known = ""; load().catch(failed); }));
  }
  state.leave = poll(load, 15000, failed);
}
