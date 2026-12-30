// GLPI > Network Repair: which devices lack an address that GLPI knows, what contradicts, and putting it right after a preview.
import {ago, api, button, can, choose, confirmButton, duration, errorLine, h, linkButton, pager, plural, poll, queryText, redraw, say, state, statusIcon, table} from "/api.js";
import {frame, told} from "/glpi.js";
import {icon} from "/icons.js";
import {kit} from "/tablekit.js";

const TILES = [["assets", "Assets in GLPI", {}], ["complete", "Complete", {flag: "complete"}], ["missing_ip", "Without IP address", {flag: "missing_ip"}], ["missing_mac", "Without hardware address", {flag: "missing_mac"}], ["conflict", "Conflicting addresses", {flag: "conflict"}], ["multiple", "Several addresses", {flag: "multiple"}],
  ["duplicate", "Found twice", {flag: "duplicate"}], ["repair", "Can be repaired", {state: "repair"}], ["review", "To review", {state: "review"}], ["fixed", "Repaired", {}], ["cannot", "Cannot be repaired", {state: "cannot"}], ["ignored", "Ignored", {state: "ignored"}]];
const WHAT = [["missing", "Without an address"], ["missing_ip", "Without IP address"], ["missing_mac", "Without hardware address"], ["conflict", "Conflicting addresses"], ["multiple", "Several addresses"], ["duplicate", "Found twice"], ["complete", "Complete"]];
const SIGN = {repair: "attention", review: "attention", cannot: "untested", ok: "healthy", ignored: "stopped"}, WORD = {repaired: "Repaired", skipped: "Skipped", failed: "Failed"};
const path = "/api/glpi/network", mono = v => v ? h("span", {class: "mono addr"}, v) : h("span", {class: "dim"}, "–");
const failure = error => e => { if (e.status !== 401) error.textContent = e.message; };

export function repairPage(main, query) {
  const f = {q: query.get("q") || "", state: query.get("state") || "", flag: query.get("flag") || "", group: query.get("group") || "", location: query.get("location") || "", high: query.get("high") === "1" ? 1 : 0, sort: query.get("sort") || "state", order: query.get("order") || "", page: 0};
  const error = errorLine(), top = h("section", {class: "panel"}), box = h("div"), filters = h("div", {class: "filters", role: "search"}), found = h("p", {class: "dim row spread", role: "status"}), bar = h("div", {class: "row"}), chosen = h("b", {role: "status"}), rows = h("div"), more = h("div"), picked = new Map();
  let d = null, known = "", wait, built = false, open = true;
  frame(main, "glpi/repair", "Fill in the network information that is missing at devices which belong to an asset of GLPI. Nothing is deleted or imported again.");
  main.append(error, top, box, h("section", {class: "panel"}, h("h2", null, "The devices"), filters, found, bar, more, rows));
  const failed = failure(error), wish = () => ({q: f.q, state: f.state, flag: f.flag, group: f.group, location: f.location, high: f.high, sort: f.sort, order: f.order});
  const change = extra => { Object.assign(f, {page: 0}, extra); known = ""; error.textContent = ""; history.replaceState(null, "", "#/glpi/repair" + queryText({...wish(), sort: f.sort === "state" ? "" : f.sort})); for (const k of ["state", "flag", "group", "location"]) { const e = main.querySelector("#n-" + k); if (e) e.value = f[k]; } load().catch(failed); };
  const show = (title, ...kids) => { const t = h("h2", {tabIndex: -1}, title); box.replaceChildren(h("section", {class: "panel", "data-repair": ""}, t, ...kids)); box.scrollIntoView({block: "nearest"}); t.focus({preventScroll: true}); };
  const again = () => { known = ""; return load().catch(failed); }, close = () => box.replaceChildren();

  const cols = kit("network-repair", [
    ["name", "Device", r => h("span", null, h("a", {href: "#/devices/" + r.device}, h("b", null, r.name)), h("span", {class: "dim small"}, h("br"), r.category)), {sort: "name", first: "up"}],
    ["maker", "Manufacturer", r => r.maker || "–", {sort: "maker", first: "up", off: true}], ["model", "Model", r => r.model || "–", {sort: "model", first: "up", off: true}], ["location", "Location", r => r.location || "–", {sort: "location", first: "up"}], ["department", "Department", r => r.department || "–", {sort: "department", first: "up", off: true}],
    ["now_ip", "IP here", r => mono(r.now_ip), {sort: "now_ip", first: "up"}], ["glpi_ip", "IP in GLPI", r => r.glpi_ips.length ? h("span", null, mono(r.glpi_ip || r.glpi_ips[0]), r.glpi_ips.length > 1 ? h("span", {class: "dim small", title: r.glpi_ips.join(", ")}, h("br"), `and ${r.glpi_ips.length - 1} more`) : null) : mono(""), {sort: "glpi_ip", first: "up"}], ["found_ip", "Discovered IP", r => mono(r.found_ip), {}],
    ["now_mac", "MAC here", r => mono(r.now_mac), {sort: "now_mac", first: "up", off: true}], ["glpi_mac", "MAC in GLPI", r => mono(r.glpi_mac), {sort: "glpi_mac", first: "up", off: true}],
    ["confidence", "Sure", r => r.confidence + "%", {sort: "confidence", num: true}],
    ["text", "Proposed action", r => h("span", {class: "row nowrap start"}, statusIcon(SIGN[r.state], 18), h("span", null, r.text || r.state_text, r.conflict ? [h("br"), h("b", {class: "small"}, r.conflict)] : null, r.why ? h("span", {class: "dim small"}, h("br"), r.why) : null, r.other ? [h("br"), h("a", {class: "small", href: "#/devices/" + r.other.id}, "Open " + r.other.name)] : null)), {sort: "state", first: "up"}],
  ], () => list());

  function build() {
    built = true;
    const search = h("input", {type: "search", id: "n-q", value: f.q, autocomplete: "off", placeholder: "Name, model, place, IP or hardware address", oninput: () => { clearTimeout(wait); wait = setTimeout(() => change({q: search.value.trim()}), 250); }}), pick = (key, label, options) => { const [e, all] = choose("n-" + key, label, [["", "All"], ...options], f[key]); e.addEventListener("change", () => change({[key]: e.value})); return all; };
    filters.append(...[h("div", {class: "field grow"}, h("label", {htmlFor: "n-q"}, "Search"), search), pick("state", "State", d.states), pick("flag", "What about it", WHAT), d.groups.length > 1 && pick("group", "Category", d.groups), d.locations.length && pick("location", "Location", d.locations.map(x => [x, x])),
      h("label", {class: "plaincheck wide"}, h("input", {type: "checkbox", id: "n-high", checked: !!f.high, onchange: ev => change({high: ev.currentTarget.checked ? 1 : 0})}), `Only those that are at least ${d.high}% sure`)].filter(Boolean));
    more.append(cols.chooser);
  }
  function draw() {
    const x = d.read, s = d.sums;
    redraw(top, h("div", {class: "row spread"}, d.sync || d.busy ? h("span", {class: "row nowrap", role: "status"}, statusIcon("running", 20), h("span", null, (d.sync ? d.sync.text : "GLPI is being read") + (d.sync && d.sync.of ? ` (${d.sync.n} of ${d.sync.of})` : ""))) : h("span", {class: "row nowrap"}, statusIcon(!x ? "untested" : x.problem ? "attention" : "healthy", 20), h("span", null, !d.on ? "The addresses at the ports are not read from GLPI" : !x ? "The addresses have not been read yet" : x.problem || `Addresses read ${ago(x.worked, d.now)}`)),
      h("div", {class: "row"}, d.may && (d.sync || d.busy ? button("Cancel", "stopped", async ev => { ev.currentTarget.disabled = true; try { await api("/api/glpi/cancel", {body: {}}); say("Asked to stop"); } catch (e) { failed(e); } }) : button("Read the addresses again", "again", async ev => { ev.currentTarget.disabled = true; try { await api(path + "/read", {body: {}}); say("Asked for new data"); setTimeout(() => again(), 800); } catch (e) { failed(e); } })), can("connections") && linkButton("Settings", "settings", "#/settings/connections?show=glpi"))),
      x && x.problem ? h("div", {class: "notebox attention"}, h("p", null, x.help), x.kept ? h("p", null, "What was read before stays as it is.") : null) : null, !d.on ? h("p", null, "Turn on Network Address Synchronization in the settings of the connection. It reads only.") : null,
      d.sync && d.sync.of ? h("progress", {max: d.sync.of, value: d.sync.n, "aria-label": "How far the synchronization is"}) : null,
      h("div", {class: "sumtiles"}, TILES.map(([k, text, to]) => { const n = h("b", null, String(s[k])), inner = [n, h("span", {class: "dim small"}, text)]; return Object.keys(to).length && s[k] ? h("button", {type: "button", class: "sumtile", "data-sum": k, onclick: () => change({q: "", state: "", flag: "", group: "", location: "", ...to})}, inner) : h("div", {class: "sumtile", "data-sum": k}, inner); })),
      d.last ? h("p", {class: "row"}, h("span", {class: "dim"}, `The last repair: ${plural(d.last.devices, "device")}, ${ago(d.last.time, d.now)}, by ${d.last.who}.`), d.may && confirmButton("Undo it", `Undo the repair of ${plural(d.last.devices, "device")}?`, () => undo(d.last.batch)), h("a", {href: "#/glpi/history"}, "All changes")) : null);
    redraw(found, h("span", null, `${d.fit} found`), h("span", {class: "row"}, h("a", {class: "button", download: "netmedic-network-repair.csv", href: path + "/export" + queryText(wish())}, icon("download", 18), h("span", null, "Export CSV")), pager(d, page => { f.page = page; known = ""; load().catch(failed); })));
    list();
  }
  function tell() { chosen.textContent = picked.size ? `${plural(picked.size, "device")} selected` : ""; for (const b of bar.querySelectorAll("[data-some]")) b.disabled = !picked.size; }
  async function every(extra) { error.textContent = ""; try { const x = await api(path + "/pick" + queryText({...wish(), ...extra}), {patience: 60000}); for (const [k, m] of Object.entries(x.marks)) picked.set(k, m); list(); say(`${x.count} selected`); if (!x.count) error.textContent = "Nothing in this list can be repaired without a decision."; } catch (e) { failed(e); } }
  function list() {
    const act = (text, name, job, props) => button(text, name, async ev => { const b = ev.currentTarget; b.disabled = true; await job(); b.disabled = false; tell(); }, props);
    if (d.may) redraw(bar, act("Repair all eligible", "tools", async () => { const x = await api(path + "/pick", {patience: 60000}).catch(failed); if (x && x.count) await look(x.marks); else if (x) error.textContent = "Nothing can be repaired without a decision at the moment."; }, {class: "primary", disabled: !d.sums.repair}), act("Preview Repairs", "compare", () => look(Object.fromEntries(picked)), {"data-some": ""}),
      act("Select all eligible", null, () => every({})), act("Only missing addresses", null, () => every({flag: "missing"})), act("Only high confidence", null, () => every({high: 1})), act("Select this page", null, async () => { for (const r of d.rows) if (r.can) picked.set(String(r.device), r.mark); list(); }), act("Clear selection", null, async () => { picked.clear(); list(); }, {"data-some": ""}),
      act(f.state === "ignored" ? "Show the selected ones again" : "Ignore the selected ones", null, async () => { try { const x = await api(path + "/ignore", {body: {marks: Object.fromEntries(picked), on: f.state !== "ignored"}}); picked.clear(); say(`${x.count} changed`); await again(); } catch (e) { failed(e); } }, {"data-some": ""}), chosen);
    const box_ = r => r.can || r.state === "ignored" || r.state === "review" ? h("input", {type: "checkbox", checked: picked.has(String(r.device)), "aria-label": "Select " + r.name, onchange: ev => { if (ev.currentTarget.checked) picked.set(String(r.device), r.mark); else picked.delete(String(r.device)); tell(); }}) : "";
    const sort = (f.order === "down" ? "-" : "") + f.sort, turn = s => change({sort: s.replace("-", ""), order: s[0] === "-" ? "down" : ""});
    redraw(rows, d.rows.length ? table([...(d.may ? ["Select"] : []), ...cols.heads(sort, turn)], d.rows.map(r => [...(d.may ? [box_(r)] : []), ...cols.cells(r)]), {label: "Network repair", class: d.may ? "marked" : ""}) : h("p", null, d.sums.linked ? "Nothing fits." : "No device belongs to an asset of GLPI yet. Import the assets first."));
    tell();
  }

  /** What would happen, in numbers and one by one; nothing happens before the click on the button in there. */
  async function look(marks) {
    if (!Object.keys(marks).length) return;
    try {
      const x = await api(path + "/preview", {body: {marks}, patience: 60000}), bad = errorLine(), test = h("input", {type: "checkbox", id: "n-check"});
      const go = confirmButton(`Repair ${plural(x.count, "device")}`, `Repair ${plural(x.count, "device")} now?`, async () => { try { await follow(await api(path + "/repair", {body: {marks: x.marks, check: test.checked}, patience: 60000})); } catch (e) { bad.textContent = e.message; } }, {class: "primary", "data-go": ""});
      const sum = [[x.ips, "get an IP address"], [x.macs, "get a hardware address"], [x.joins, "are joined with a device that a scan has found"], [x.replaced, "already have an IP address, which is replaced"], [x.low, `are less than ${d.high}% sure`], [x.skipped, "are left out"]].filter(r => r[0]);
      show("Preview of the repair", x.count ? h("ul", {class: "plainlist"}, sum.map(([n, t]) => h("li", null, h("b", null, n), " " + t))) : h("p", null, "None of the chosen devices can be repaired."),
        x.count ? [h("p", {class: "dim"}, "Nothing has been changed yet. Each device is checked once more right before its repair; one that has changed in the meantime is skipped. All devices keep their number, name, history, notes and connections. The whole repair can be undone."), h("label", {class: "plaincheck"}, test, "Check at once whether the repaired devices answer"),
          h("details", {open: x.count <= 20}, h("summary", null, "One by one"), table(["Device", "What happens", "Why", {text: "Sure", num: true}], x.rows.map(r => [h("b", null, r.name), r.text, r.why || "–", r.confidence + "%"]), {label: "Preview of the repair"}), x.count > x.rows.length ? h("p", {class: "dim"}, `Only the first ${x.rows.length} are shown, but all ${x.count} are repaired.`) : null)] : null,
        x.cloud.length ? h("details", null, h("summary", null, `Cisco Meraki shows a problem at ${plural(new Set(x.cloud.map(c => c[0])).size, "device")}`), h("ul", {class: "plainlist"}, x.cloud.map(([name, text]) => h("li", null, h("b", null, name), " – " + text)))) : null,
        x.gone.length ? h("details", {open: !x.count}, h("summary", null, `Why ${plural(x.skipped, "device")} would be left out`), h("ul", {class: "plainlist"}, x.gone.map(r => h("li", null, h("b", null, r.name), " – " + r.why_not)))) : null, bad, h("div", {class: "row"}, x.count ? go : null, button("Close", null, close)));
    } catch (e) { failed(e); }
  }
  async function follow(x) {
    const line = h("progress", {max: x.total, value: x.done, "aria-label": "How far the repair is"}), words = h("p", {role: "status"}), bad = errorLine();
    show("Repairing", line, words, bad, h("div", {class: "row"}, button("Cancel", "stopped", ev => { ev.currentTarget.disabled = true; api(path + "/stop", {body: {}}).catch(e => { bad.textContent = e.message; }); }), h("span", {class: "dim"}, "You can leave this page; the repair goes on.")));
    while (open) {
      line.value = x.done; words.textContent = x.done < x.total ? `${x.done} of ${plural(x.total, "device")} done` : x.running && x.check ? `Repaired. ${x.checked} checked so far` : "Nearly done";
      if (!x.running) { report(x); picked.clear(); await again(); return; }
      await new Promise(r => { setTimeout(r, 400); });
      if (!open) return;
      try { const r = (await api(path + "/run", {patience: 20000})).run; bad.textContent = ""; if (!r || r.id !== x.id) { bad.textContent = "NetMedic was started again in the meantime. What was repaired until then is at Changes."; return; } x = r; } catch (e) { if (e.status === 401) return; bad.textContent = e.message; }
    }
  }
  function report(x) {
    const others = x.rows.filter(r => r.outcome !== "repaired");
    show(x.repaired ? "Repaired" : "Nothing was repaired", h("p", {class: "row nowrap start", role: "status"}, statusIcon(x.failed ? "problem" : x.repaired ? "healthy" : "attention", 20), h("span", null, `${x.repaired} of ${plural(x.total, "device")} repaired, ${x.skipped} skipped, ${x.failed} failed, in ${duration(Math.max(1, x.ended - x.started))}.`)),
      x.check && x.checked ? h("p", null, `${x.answered} of ${plural(x.checked, "checked device")} answered. The others are not shown as online until they do.`) : null,
      x.reasons.length ? [h("h3", null, "Why the others were not"), h("ul", {class: "plainlist"}, x.reasons.map(([k, t, n]) => h("li", null, h("b", null, n), ` ${WORD[k].toLowerCase()} – ${t}`)))] : null,
      h("details", {open: others.length > 0 && x.rows.length <= 20}, h("summary", null, "One by one"), table(["Device", "Result", "What"], x.rows.map(r => [h("a", {href: "#/devices/" + r.device}, r.name), WORD[r.outcome], r.text]), {label: "Result of the repair"}), x.total > x.rows.length ? h("p", {class: "dim"}, `${x.rows.length} of ${x.total} are shown.`) : null),
      h("div", {class: "row"}, x.batch ? confirmButton("Undo this repair", `Undo the repair of ${plural(x.repaired, "device")}?`, () => undo(x.batch)) : null, linkButton("Show the changes", "history", "#/glpi/history"), button("Close", null, close)));
    say(`${x.repaired} repaired`);
  }
  async function undo(batch) { try { told((...kids) => show("Undone", ...kids, h("div", {class: "row"}, button("Close", null, close))), await api("/api/glpi/undo", {body: {batch}, patience: 120000})); await again(); } catch (e) { failed(e); } }

  async function load(alive = () => true) {
    const x = await api(path + queryText({...wish(), page: f.page}), {patience: 60000});
    if (!open || !alive()) return;
    if (x.run && x.run.running && x.may && !box.firstChild) follow(x.run);
    if (x.page && !x.rows.length) { f.page = 0; return load(alive); }
    const now = JSON.stringify([x.rows, x.sums, x.read, x.sync, x.busy, x.last, x.fit, x.on, Math.floor(x.now / 60)]);
    if (now === known) return;
    known = now; d = x; if (!built) build(); draw();
  }
  const stop = poll(load, 5000, failed);
  state.leave = () => { open = false; clearTimeout(wait); stop(); };
}
