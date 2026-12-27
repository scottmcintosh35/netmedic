// The preview of an import from GLPI: what would happen to each asset, confirming it, how far it is, and what came of it.
// Every asset has a mark from the server. When the import is confirmed, each one is compared with its own mark, so what else changes in the meantime does not matter.
import {api, button, confirmButton, errorLine, h, linkButton, pager, plural, redraw, say, statusIcon, table} from "/api.js";
import {told} from "/glpi.js";

const PAGE = 50, SURE = ["new", "adopt"];
const OUTCOMES = [["imported", "Imported", "healthy"], ["matched", "Matched already", "healthy"], ["skipped", "Skipped", "attention"], ["duplicate", "Duplicates", "attention"], ["failed", "Failed", "problem"]];

/** box: where the preview goes. changed(done): the numbers of the page are other ones now; done: because of an import. alive(): is the page still open? */
export function previewer(box, changed, alive) {
  let names = new Map(), wish = null, rows = new Map(), picked = new Set(), page = 0, room = 0, news = [], lost = [], busy = false;
  const error = errorLine();
  const show = (title, ...kids) => { const head = h("h2", {tabIndex: -1}, title); box.replaceChildren(h("section", {class: "panel", "data-import": ""}, head, ...kids)); box.scrollIntoView({block: "nearest"}); head.focus({preventScroll: true}); };
  const ask = () => api("/api/glpi/import/preview", {body: {groups: wish.groups, network: wish.network, refs: [...new Set([...wish.refs, ...rows.keys()])]}, patience: 60000});
  const close = () => { wish = null; rows = new Map(); picked = new Set(); box.replaceChildren(); };

  /** wish: {groups, refs, network}. Everything that comes back is marked at first. */
  async function open(want) {
    wish = want; rows = new Map(); page = 0; news = []; lost = []; error.textContent = "";
    const x = await ask(); if (!alive()) return;
    rows = new Map(x.rows.filter(r => r.free).map(r => [r.ref, r])); picked = new Set(rows.keys()); room = x.room;
    if (!rows.size) { show("Nothing to import", h("p", null, "These assets are devices already, or GLPI no longer has them."), h("div", {class: "row"}, button("Close", null, close))); changed(); return; }
    draw(true);
  }

  /** Look again, and keep what is marked. Only what cannot be imported any more, or needs a decision now, loses its mark. */
  async function refresh() {
    if (busy) return;
    busy = true; error.textContent = ""; tell();
    try {
      const x = await ask(); if (!alive() || !wish) return;
      const old = rows;
      lost = x.gone.filter(ref => old.has(ref)).map(ref => ({name: old.get(ref).name, why: "GLPI no longer has it, or the settings leave it out"})); news = [];
      rows = new Map();
      for (const r of x.rows) {
        const was = old.get(r.ref);
        if (r.free) rows.set(r.ref, r);
        if (!was) { if (r.free) news.push(r.ref); }
        else if (!r.free) lost.push({name: r.name, why: `It belongs to the device ${r.device ? r.device.name : ""} already`});
        else if (picked.has(r.ref) && !SURE.includes(r.do) && SURE.includes(was.do)) { picked.delete(r.ref); lost.push({name: r.name, why: `${r.text}: ${r.why}`}); }
      }
      picked = new Set([...picked].filter(ref => rows.has(ref))); room = x.room; draw(); say(`Preview refreshed, ${plural(picked.size, "device")} selected`); changed();
    } catch (e) { if (e.status !== 401) error.textContent = e.message; } finally { busy = false; tell(); }
  }

  async function confirm() {
    if (busy || !picked.size) return;
    busy = true; error.textContent = ""; tell();
    try {
      const x = await api("/api/glpi/import", {body: {assets: Object.fromEntries([...picked].map(ref => [ref, rows.get(ref).mark]))}, patience: 60000});
      names = new Map([...rows.values()].map(r => [r.ref, r.name])); busy = false; follow(x);
    } catch (e) { busy = false; tell(); if (e.status !== 401) error.textContent = e.message; }          // everything stays marked
  }

  // --- what the preview shows
  let goes = [], counts = [], list = null;
  const go = () => { const b = button("", "archive", confirm, {class: "primary", "data-confirm": ""}); goes.push(b); return b; };
  function tell() {
    for (const b of goes) { b.disabled = busy || !picked.size; b.lastChild.textContent = `Confirm import (${picked.size})`; }
    for (const c of counts) c.textContent = `${plural(picked.size, "device")} selected`;
    for (const b of box.querySelectorAll("[data-again]")) b.disabled = busy;
  }
  function draw(first) {
    goes = []; counts = [];
    const count = props => { const c = h("b", props); counts.push(c); return c; }, notes = h("div"), all = [...rows.values()];
    list = h("div");
    const kinds = {}; for (const r of all) kinds[r.group] = (kinds[r.group] || 0) + 1;
    redraw(notes, lost.length ? h("div", {"data-lost": ""}, h("p", {class: "row nowrap start"}, statusIcon("attention", 20), h("span", null, `${plural(lost.length, "asset")} ${lost.length === 1 ? "is" : "are"} no longer selected:`)), h("ul", null, lost.slice(0, 20).map(x => h("li", null, h("b", null, x.name), ` – ${x.why}`)), lost.length > 20 ? h("li", null, `and ${lost.length - 20} more`) : null)) : null,
      news.length ? h("p", {class: "row start", "data-news": ""}, h("span", null, `${plural(news.length, "asset")} can be imported since then, and ${news.length === 1 ? "is" : "are"} not selected.`), button(news.length === 1 ? "Select it" : "Select them", null, () => { for (const ref of news) picked.add(ref); news = []; draw(); })) : null,
      picked.size > room ? h("p", {class: "error"}, `The list of devices has room for ${room} more. The rest will be skipped.`) : null);
    const kids = [h("p", null, Object.entries(kinds).map(([k, n]) => `${k}: ${n}`).join(", "), "."), h("p", {class: "dim"}, "Each becomes an entry in the list of devices, with what GLPI knows about it. NetMedic neither watches nor scans it because of that. Nothing changes in GLPI, and the import can be undone. Each asset is checked once more when you confirm; one that has changed or was matched in the meantime is skipped, and the others are imported."),
      h("div", {class: "row"}, go(), count({}), button("Select all", null, () => { for (const r of rows.values()) picked.add(r.ref); news = []; draw(); }), button("Select none", null, () => { picked.clear(); draw(); })), notes, list, h("div", {class: "row"}, go()), error,
      h("div", {class: "savebar", role: "group", "aria-label": "Import"}, count({role: "status"}), go(), button("Refresh preview", "again", refresh, {"data-again": ""}), button("Cancel", null, close, {"data-again": ""}))];
    if (first) show("Preview of the import", ...kids); else { const panel = box.querySelector("[data-import]"); if (!panel) return; redraw(panel, panel.firstChild, ...kids); }
    some(); tell();
  }
  function some() {
    const all = [...rows.values()], pages = Math.ceil(all.length / PAGE); page = Math.min(page, Math.max(0, pages - 1));
    const mark = r => h("input", {type: "checkbox", checked: picked.has(r.ref), "aria-label": "Import " + r.name, onchange: ev => { if (ev.currentTarget.checked) picked.add(r.ref); else picked.delete(r.ref); tell(); }});
    redraw(list, table(["Import", "Device", "Kind", "Network", "What happens"], all.slice(page * PAGE, (page + 1) * PAGE).map(r => [mark(r), h("span", null, h("b", null, r.name), h("span", {class: "dim small"}, h("br"), [r.maker, r.model, r.location].filter(Boolean).join(" · "))), r.category, r.network.length ? h("span", {class: "mono small"}, r.network.join(", ")) : h("span", {class: "dim"}, "Not known"),
      r.do === "adopt" ? `${r.device.name}, found by a scan, gets its name and its information` : r.do === "new" ? "A new entry in the list" : h("span", {class: "row nowrap start"}, statusIcon("attention", 18), h("span", null, `A new entry, although: ${r.text}`, r.why ? h("span", {class: "dim small"}, h("br"), r.why) : null))]), {label: "Preview", class: "marked"}), pager({page, pages}, n => { page = n; some(); }));
  }

  // --- the import itself
  const numbers = x => h("ul", {class: "row plainlist", "data-counts": ""}, OUTCOMES.map(([k, t, sign]) => h("li", {class: "row nowrap start", "data-count": k}, statusIcon(x[k] ? sign : "untested", 18), h("span", null, h("b", null, String(x[k])), " " + t))));
  /** Show how far an import is, until it is done. */
  async function follow(x) {
    wish = null;
    const bar = h("progress", {max: x.total, value: x.done, "aria-label": "How far the import is"}), words = h("p", {role: "status"}), sums = h("div"), bad = errorLine();
    show("Importing", bar, words, sums, bad, h("p", {class: "dim"}, "You can leave this page; the import goes on."));
    while (alive()) {
      bar.value = x.done; words.textContent = `${x.done} of ${plural(x.total, "asset")} checked`; redraw(sums, numbers(x));
      if (!x.running) { finished(x); return; }
      await new Promise(r => setTimeout(r, 400));
      if (!alive()) return;
      try { const d = await api("/api/glpi/import/run", {patience: 20000}); bad.textContent = ""; if (!d.run || d.run.id !== x.id) { bad.textContent = "NetMedic was started again in the meantime. What was imported until then is at Changes, and can be undone there."; changed(); return; } x = d.run; } catch (e) { if (e.status === 401) return; bad.textContent = e.message; }
    }
  }
  function finished(x) {
    const bad = errorLine(), undo = confirmButton("Undo the import", `Take back ${plural(x.imported, "device")}?`, async () => { try { told((...kids) => show("Undone", ...kids), await api("/api/glpi/undo", {body: {batch: x.batch}, patience: 120000})); changed(); } catch (e) { bad.textContent = e.message; } });
    const left = x.total - x.imported, word = Object.fromEntries(OUTCOMES.map(([k, t]) => [k, t]));
    show(x.imported ? "Imported" : "Nothing was imported", h("p", {class: "row nowrap start", role: "status"}, statusIcon(x.failed ? "problem" : x.imported ? "healthy" : "attention", 20), h("span", null, `${x.imported} of ${plural(x.total, "device")} imported.`)), numbers(x),
      left ? [h("h3", null, "Why the others were not"), h("ul", {class: "plainlist"}, x.reasons.map(([k, text, n]) => h("li", null, h("b", null, n), ` ${word[k].toLowerCase()} – ${text}`))), h("details", {open: x.rows.length <= 10}, h("summary", null, "One by one"), table(["Asset", "Result", "Why"], x.rows.map(r => [names.get(r.ref) || r.name, word[r.outcome], r.why]), {label: "Not imported"}), left > x.rows.length ? h("p", {class: "dim"}, `${x.rows.length} of ${left} are shown.`) : null)] : null,
      bad, h("div", {class: "row"}, x.batch && undo, linkButton("Show the devices", "server", "#/devices"), linkButton("Show the changes", "history", "#/glpi/history"), button("Close", null, close)));
    say(`${x.imported} imported`); changed(true);
  }
  return {open, follow};
}
