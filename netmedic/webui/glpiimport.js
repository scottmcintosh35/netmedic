// GLPI > Import: which assets are devices here, what is missing and why, and bringing assets into the list of devices.
import {api, button, can, choose, errorLine, h, linkButton, pager, plural, poll, queryText, redraw, say, state, statusIcon, table} from "/api.js";
import {stateLine} from "/connections.js";
import {frame} from "/glpi.js";
import {previewer} from "/importpreview.js";

const NUMBERS = [["total", "In GLPI"], ["imported", "Imported"], ["matched", "Matched"], ["missing", "Missing here"], ["ready", "Can be imported"], ["review", "To review"], ["duplicates", "Twice in GLPI"], ["conflicts", "Conflicts"], ["no_network", "Without network data"], ["never", "Never discovered"], ["skipped", "Skipped"]];
const SIGN = {new: "attention", adopt: "attention", ask: "attention", double: "attention", imported: "healthy", matched: "healthy", skip: "untested"};
const failure = error => e => { if (e.status !== 401) error.textContent = e.message; };

export function importPage(main, query) {
  const f = {q: query.get("q") || "", group: query.get("group") || "", do: query.get("do") || "", page: 0}, error = errorLine(), top = h("section", {class: "panel"}), sums = h("section", {class: "panel"}), bring = h("section", {class: "panel"}), box = h("div"), filters = h("div", {class: "filters", role: "search"}), found = h("p", {class: "dim row spread", role: "status"}), bar = h("div", {class: "row"}), rows = h("div"), picked = new Set(), off = new Set();
  let d = null, known = "", wait, built = false, wired = false, open = true;
  const here = () => open;
  frame(main, "glpi/import", "Bring assets of GLPI into the list of devices, also those that no scan has found yet.");
  main.append(error, top, sums, bring, box, h("section", {class: "panel"}, h("h2", null, "The assets"), filters, found, bar, rows));
  const failed = failure(error), change = more => { Object.assign(f, {page: 0}, more); known = ""; error.textContent = ""; history.replaceState(null, "", "#/glpi/import" + queryText({q: f.q, group: f.group, do: f.do})); load().catch(failed); };
  const preview = previewer(box, done => { known = ""; if (done) picked.clear(); load(here).catch(failed); }, here), start = (b, wish) => { b.disabled = true; error.textContent = ""; preview.open(wish).catch(failed).finally(() => { b.disabled = false; }); };
  function build() {
    built = true;
    const search = h("input", {type: "search", id: "i-q", value: f.q, autocomplete: "off", placeholder: "Name, model, serial number, place or address", oninput: () => { clearTimeout(wait); wait = setTimeout(() => change({q: search.value.trim()}), 250); }}), pick = (key, label, options) => { const [e, all] = choose("i-" + key, label, [["", "All"], ...options], f[key]); e.addEventListener("change", () => change({[key]: e.value})); return all; };
    filters.append(h("div", {class: "field grow"}, h("label", {htmlFor: "i-q"}, "Search"), search), pick("group", "Category", d.groups.map(g => [g.key, g.name])), pick("do", "What about it", d.kinds));
  }
  function draw() {
    const s = d.state, t = d.total, w = d.settings, more = sums.querySelector("details[open]");
    redraw(top, h("div", {class: "row spread"}, stateLine(s, d.now), h("div", {class: "row"}, d.may && button("Read GLPI again", "again", async ev => { ev.currentTarget.disabled = true; try { await api("/api/glpi/now", {body: {}}); say("Asked for new data"); } catch (e) { failed(e); } }), can("connections") && linkButton("Settings", "settings", "#/settings/connections?show=glpi"))));
    const cell = (g, k) => g[k] ? k === "total" || k === "imported" || k === "matched" ? String(g[k]) : h("b", null, String(g[k])) : h("span", {class: "dim"}, "0");
    redraw(sums, h("h2", null, "GLPI and NetMedic side by side"), table(["Category", ...NUMBERS.map(([, text]) => ({text, num: true}))], [...d.groups.filter(g => g.total), {...t, name: "All", all: true}].map(g => [g.all ? h("b", null, g.name) : h("span", null, h("a", {href: "#/glpi/import?group=" + g.key, onclick: ev => { ev.preventDefault(); filters.querySelector("#i-group").value = g.key; change({group: g.key}); }}, g.name), g.chosen ? null : h("span", {class: "dim small"}, h("br"), "not chosen in the settings")), ...NUMBERS.map(([k]) => cell(g, k))]), {label: "Reconciliation", class: "numbers"}),
      d.reasons.length ? [h("h3", null, "Why assets were skipped"), h("ul", {class: "plainlist"}, d.reasons.map(([text, n]) => h("li", null, h("b", null, n), ` – ${text}`)))] : null,
      d.totals.length ? h("details", {id: "i-totals", open: !!more}, h("summary", null, "Why GLPI says other numbers"), h("p", null, "GLPI also counts what is in its trash, and its templates. Neither is a device, so NetMedic leaves both out. What entities or locations leave out is set in the settings."),
        table(["Kind", ...["GLPI says", "In the trash", "Templates", "Left out by the settings", "Used here"].map(text => ({text, num: true}))], [...d.totals, ...(d.totals.length > 1 ? [{name: "All", ...Object.fromEntries(["total", "trash", "templates", "outside", "used"].map(k => [k, d.totals.reduce((n, x) => n + x[k], 0)]))}] : [])].map(x => [x.name, x.total, x.trash, x.templates, x.outside, x.used]), {label: "Numbers of GLPI"}), d.totals.some(x => x.unknown) ? h("p", {class: "dim"}, "The rest was not read, because there are more than NetMedic reads.") : null) : null);
    const many = g => wired ? g.ready_network : g.ready, ready = d.groups.filter(g => g.ready), use = ready.filter(g => many(g) && !off.has(g.key)), n = use.reduce((sum, g) => sum + many(g), 0), all = button("Preview the import", "compare", ev => start(ev.currentTarget, {groups: use.map(g => g.key), refs: [], network: wired}), {class: "primary", disabled: !n});
    redraw(bring, h("h2", null, "Import"), !s.worked ? h("p", null, "GLPI has not been read yet.") : ready.length ? [h("p", null, `${plural(t.ready, "asset")} can be imported without a question.`, w.bring === "all" && !w.preview ? " The next synchronization does it by itself." : ""), d.may ? [h("div", {class: "checks"}, ready.map(g => h("label", {class: "plaincheck"}, h("input", {type: "checkbox", id: "i-use-" + g.key, checked: !off.has(g.key), onchange: ev => { if (ev.currentTarget.checked) off.delete(g.key); else off.add(g.key); draw(); }}), `${g.name} (${many(g)})`))), t.ready_network < t.ready || wired ? h("label", {class: "plaincheck"}, h("input", {type: "checkbox", id: "i-wired", checked: wired, onchange: ev => { wired = ev.currentTarget.checked; draw(); }}), `Only devices with network information (${t.ready_network} of ${t.ready})`) : null,
      n > d.room ? h("p", {class: "error"}, `The list of devices has room for ${d.room} more. The rest will be skipped.`) : null, h("div", {class: "row"}, all)] : null] : h("p", null, "Nothing is waiting. What needs a decision is in the list below."),
    t.review + t.duplicates ? h("p", {class: "row nowrap start"}, statusIcon("attention", 20), h("span", null, `${plural(t.review + t.duplicates, "asset")} ${t.review + t.duplicates === 1 ? "needs a decision. NetMedic does not import it by itself." : "need a decision. NetMedic does not import them by itself."}`)) : null);
    redraw(found, h("span", null, `${d.fit} found`), pager(d, page => { f.page = page; known = ""; load().catch(failed); }));
    list();
  }
  function list() {
    const free = r => d.may && !["imported", "matched"].includes(r.do), mark = r => h("input", {type: "checkbox", checked: picked.has(r.ref), "aria-label": "Mark " + r.name, onchange: ev => { if (ev.currentTarget.checked) picked.add(r.ref); else picked.delete(r.ref); tell(); }});
    const tell = () => redraw(bar, d.may ? button(picked.size ? `Preview ${plural(picked.size, "marked asset")}` : "Preview marked assets", "archive", ev => start(ev.currentTarget, {groups: [], refs: [...picked], network: false}), {disabled: !picked.size}) : null, picked.size ? button("Unmark all", null, () => { picked.clear(); list(); }) : null);
    tell();
    const what = r => h("span", {class: "row nowrap start"}, statusIcon(SIGN[r.do], 18), h("span", null, r.text, r.why ? h("span", {class: "dim small"}, h("br"), r.why) : null)), network = r => r.network;
    const act = r => h("div", {class: "row"}, r.device ? h("a", {class: "button", href: r.do === "ask" ? "#/glpi/pair" + queryText({device: r.device.id, ref: r.ref}) : "#/devices/" + r.device.id, "aria-label": `${r.do === "ask" ? "Compare" : "Open"} ${r.name}`}, r.do === "ask" ? "Compare" : "Open") : null, r.link ? h("a", {class: "button", href: r.link, target: "_blank", rel: "noopener noreferrer", "aria-label": `Open ${r.name} in GLPI`}, "GLPI") : null);
    redraw(rows, d.rows.length ? table([...(d.may ? ["Mark"] : []), "Asset in GLPI", "Category", "Network", "What about it", "Actions"], d.rows.map(r => [...(d.may ? [free(r) ? mark(r) : ""] : []), h("span", null, h("b", null, r.name), h("span", {class: "dim small"}, h("br"), [r.maker, r.model].filter(Boolean).join(" "), h("br"), [r.serial && "Serial " + r.serial, r.asset && "Tag " + r.asset, r.location].filter(Boolean).join(" · "))), r.group, network(r).length ? h("span", {class: "mono small"}, network(r).flatMap((x, i) => i ? [h("br"), x] : [x])) : h("span", {class: "dim"}, "Not known"), what(r), act(r)]), {label: "Assets", class: d.may ? "marked" : ""}) : h("p", null, d.state.worked ? "Nothing fits." : "GLPI has not been read yet."));
  }
  async function load(alive = () => true) {
    const x = await api("/api/glpi/import" + queryText(f), {patience: 60000});
    if (!alive()) return;
    if (x.run && x.may && !box.firstChild) preview.follow(x.run);
    if (x.page && !x.rows.length) { f.page = 0; return load(alive); }
    const now = JSON.stringify([x.rows, x.groups, x.state, x.fit, x.ready, x.settings, x.totals, Math.floor(x.now / 60)]);
    if (now !== known) { known = now; d = x; if (!built) build(); draw(); }
  }
  const stop = poll(load, 15000, failed);
  state.leave = () => { open = false; clearTimeout(wait); stop(); };
}
