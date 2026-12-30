// The synchronization with Cisco Meraki: its state, what it is doing, its log, and what the API key may read.
import {ago, api, button, duration, errorLine, h, linkButton, plural, state, statusIcon, table, when} from "/api.js";
import {panel} from "/virtparts.js";

const STEP = 3000;
const mark = r => h("span", {class: "badge " + (r.status === "untested" ? "" : r.status)}, statusIcon(r.status, 16), r.text);
/** The state of the connection with the button to synchronize now. It renews itself while a synchronization runs. changed(): one has ended. */
export function syncBar(first, changed = () => {}) {
  const box = h("section", {class: "panel syncbar", "aria-label": "Connection to Cisco Meraki"}), error = errorLine(); let s = first.sync, now = first.now, timer = null;
  const draw = () => {
    const p = s.progress, times = [s.worked ? `Last successful synchronization ${ago(s.worked, now)}` : "No synchronization is complete yet", s.next && (s.next > now ? `next in ${duration(Math.max(1, Math.round(s.next - now)))}` : "next in a moment"), s.wait > 0 && `Cisco Meraki asked to wait ${s.wait} seconds`].filter(Boolean).join(" · ");
    box.replaceChildren(...[h("div", {class: "row spread"}, h("div", {class: "row"}, mark(s), h("span", {class: "dim", title: s.worked ? when(s.worked) : null}, times)), h("div", {class: "row"}, first.edit && s.key !== "off" && button(p || first.busy ? "Synchronizing…" : "Synchronize now", "again", order, {class: "small", disabled: Boolean(p || first.busy)}), h("a", {href: "#/meraki/sync"}, "Details"))),
      p && h("div", {class: "stack tight"}, h("progress", {max: 100, value: p.percent, "aria-label": "Progress of the synchronization"}), h("span", {class: "small"}, `${p.percent}%: ${p.operation}${p.place ? ", " + p.place : ""}`)), (s.error || !["connected", "synchronizing"].includes(s.key)) && h("p", {class: "small"}, s.about, s.error && ` ${s.error[0].toUpperCase()}${s.error.slice(1).replace(/\.$/, "")}.`), s.missing.length > 0 && !s.error && h("p", {class: "small"}, "Not available: ", s.missing.map(m => `${m.title} (${m.text.toLowerCase()})`).join(", "), "."), error].filter(Boolean));
  };
  async function look() {
    clearTimeout(timer); if (!box.isConnected) return;
    try { const d = await api("/api/meraki/sync?brief=1"), was = first.busy; if (!box.isConnected) return; s = d.sync; now = d.now; first = {...first, busy: d.busy}; draw(); if (was && !d.busy) changed(); if (d.busy) timer = setTimeout(look, STEP); } catch (e) { if (e.status !== 401) error.textContent = e.message; }
  }
  async function order(ev) { ev.currentTarget.disabled = true; error.textContent = ""; try { await api("/api/meraki/sync", {body: {}}); first = {...first, busy: true}; draw(); timer = setTimeout(look, 600); } catch (e) { draw(); error.textContent = e.message; } }
  draw(); if (first.busy) timer = setTimeout(look, STEP);
  return box;
}

const lines = rows => table(["What", "Where", "Result", {text: "Entries", num: true}, {text: "Took", num: true}], rows.map(x => [x.title, x.place || "–", h("span", null, mark({status: x.status, text: x.words}), x.text && h("span", {class: "small"}, h("br"), x.text)), x.got ?? "–", x.seconds < 1 ? "<1 s" : Math.round(x.seconds) + " s"]), {label: "What was read"});
export const abilityPanel = d => d.abilities.map(o => h("details", {class: "panel", "data-keep": "able-" + o.org, open: d.abilities.length === 1}, h("summary", null, h("b", null, o.org), `: ${o.good} of ${plural(o.rows.filter(r => !["none", "off"].includes(r.state)).length, "kind")} of information available`),
  h("p", null, "Licensing model: ", o.licensing), h("div", {class: "scroll"}, table(["Information", "State", "What it means"], [...o.rows].sort((a, b) => ["denied", "failed", "limited", "unsupported"].includes(b.state) - ["denied", "failed", "limited", "unsupported"].includes(a.state)).map(r => [h("span", null, r.title, r.needed && h("span", {class: "badge inline"}, "Required"), h("span", {class: "dim small"}, h("br"), r.about)), h("span", null, mark(r), r.worked && h("span", {class: "dim small"}, h("br"), when(r.worked))), h("span", {class: "small"}, r.help || "–", r.places.length > 0 && ` Concerns: ${r.places.join(", ")}.`, r.said && h("span", {class: "dim"}, h("br"), r.said), state.mode === "advanced" && h("span", {class: "mono dim"}, h("br"), r.address))]), {label: "What the API key may read"}))));

export async function syncPage(box) {
  const error = errorLine(), body = h("div", {class: "stack"}); box.append(error, body);
  const load = async () => {
    const d = await api("/api/meraki/sync"); if (!body.isConnected) return;
    const open = new Set([...body.querySelectorAll("details[open]")].map(e => e.dataset.keep));
    body.replaceChildren(syncBar(d, () => load().catch(e => { error.textContent = e.message; })),
      panel("Synchronizations", "What was read each time, and what did not work. Errors never contain the API key.", d.log.length ? h("div", {class: "stack tight"}, d.log.map(r => h("details", {"data-keep": "sync-" + r.id, open: open.has("sync-" + r.id)}, h("summary", null, h("span", {class: "row"}, mark(r), h("span", null, when(r.start)), h("span", {class: "dim"}, [r.first && "first one", `${Math.max(1, Math.round(r.seconds))} s`, plural(r.asked, "request"), r.failed > 0 && `${r.failed} not read`].filter(Boolean).join(" · ")))), r.error && h("p", {class: "row nowrap start"}, statusIcon("problem", 18), h("span", null, r.error)), r.lines.length ? h("div", {class: "scroll tall"}, lines(r.lines)) : h("p", {class: "dim"}, "Nothing was read.")))) : h("p", {class: "dim"}, "No synchronization has ended yet.")),
      h("h2", null, "What the API key may read"), ...abilityPanel(d), h("p", {class: "dim"}, `In the last 24 hours: ${plural(d.usage.day, "request")}, ${plural(d.usage.limited, "time")} at the limit of Cisco Meraki.`), d.may && linkButton("Settings of the connection", "settings", "#/settings/connections?show=meraki"));
    for (const e of body.querySelectorAll("details[data-keep]")) if (open.has(e.dataset.keep)) e.open = true;
  };
  await load();
}
/** The same in the settings of the connection. */
export async function abilitySummary() {
  const d = await api("/api/meraki/sync"); if (!d.abilities.length) return [];
  return [syncBar(d), panel("What the API key may read", "Reading access to the whole organization is enough. That a kind of information is not available does not disturb the rest.", ...abilityPanel(d), h("a", {href: "#/meraki/sync"}, "Log of the synchronizations"))];
}
