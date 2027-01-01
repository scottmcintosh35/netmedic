// The device inventory: what is there, what it is, when it was last seen, and what was done to it.
import {$, ago, api, button, can, check, choose, deviceTabs, errorLine, h, input, linkButton, linked, marks, plural, poll, queryText, redraw, say, state, statusIcon, table, upper, when} from "/api.js";
import {columns} from "/columns.js";
import {devicePage} from "/device.js";
import {reconcile} from "/glpi.js";
import {icon} from "/icons.js";
import {views} from "/views.js";

export const PIC = {server: "server", workstation: "browser", laptop: "browser", printer: "printer", switch: "local", router: "gateway", access_point: "gateway", phone: "phone", ups: "heart", storage: "archive", camera: "app", other: "cube"};
const STATE = {online: ["healthy", "healthy", "Online"], offline: ["problem", "problem", "Offline"], resting: ["untested", "stopped", "Off, as expected"], never: ["untested", "untested", "Never seen"], inventory: ["untested", "archive", "Inventory only"], awaiting: ["untested", "waiting", "Awaiting network discovery"], located: ["untested", "archive", "Address known"], first: ["untested", "waiting", "Awaiting first check"], unknown: ["untested", "untested", "Not known"]}, DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
export const badge = d => { const [cls, pic, text] = Array.isArray(STATE[d.status]) ? STATE[d.status] : STATE.unknown; return h("span", {class: "badge " + cls, title: d.status_text}, icon(pic, 16), text); };
export const planText = p => p ? `${p.days.length === 7 ? "Every day" : p.days.map(x => DAYS[x]).join(", ")}, ${p.from} to ${p.to}` : "Always";
export const devicesPage = (main, id, query, part) => id && /^\d+$/.test(id) ? devicePage(main, id, query, part) : list(main, query);

/** The form for a new or a known device. */
export function form(d, categories, places, save, cancel) {
  const bad = errorLine(), b = h("button", {class: "primary"}, "Save device"), plan = d.schedule || {days: [0, 1, 2, 3, 4], from: "08:00", to: "18:00", strict: false}, hint = (id, values) => h("datalist", {id}, values.map(v => h("option", {value: v})));
  const [name, fName] = input("d-name", "Name", d.name || "", "What people call it, for example Printer 2nd floor.", {required: true, maxLength: 80}), [category, fCategory] = choose("d-category", "Kind", categories, d.category || "other"), [where, fWhere] = input("d-address", "Address", d.address || "", "An IP address or a host name. Without it, the device is only a note in the list.", {maxLength: 253}), [mac, fMac] = input("d-mac", "Hardware address (MAC)", d.mac || "", "Optional. It finds the device again when its IP address changes.", {maxLength: 40}),
    [text, fText] = input("d-text", "Description", d.text || "", "", {maxLength: 200}), [location, fLocation] = input("d-location", "Location", d.location || "", "", {maxLength: 60, "list": "d-locations"}), [department, fDepartment] = input("d-department", "Department", d.department || "", "", {maxLength: 60, "list": "d-departments"}), [notes, fNotes] = input("d-notes", "Notes", d.notes || "", "For example the serial number, the contract, or where the key is.", {rows: 3, maxLength: 2000}),
    [important, fImportant] = check("d-important", "Important: watch it all the time", !!d.important, "It is then tested like a service, and an outage becomes an incident."), [tell, fTell] = check("d-tell", "Send messages about it", d.tell !== false, "Only for important devices. The notification center shows outages in any case."), [limited, fLimited] = check("d-limited", "It is only on at certain times", !!d.schedule, "Outside of them, being off is normal and nobody is told."),
    [from, fFrom] = input("d-from", "From", plan.from, "", {type: "time"}), [to, fTo] = input("d-to", "Until", plan.to, "", {type: "time"}), [strict, fStrict] = check("d-strict", "Tell when it is on at other times", !!plan.strict, "In the notification center."), days = DAYS.map((_, i) => h("input", {type: "checkbox", checked: plan.days.includes(i)}));
  const times = h("div", {class: "wide fields"}, h("fieldset", {class: "wide"}, h("legend", null, "Days on which it is on"), h("div", {class: "checks"}, DAYS.map((t, i) => h("label", {class: "plaincheck"}, days[i], t)))), fFrom, fTo, h("div", {class: "wide"}, fStrict)), sync = () => { times.hidden = !limited.checked; };
  fNotes.classList.add("wide"); limited.addEventListener("change", sync); sync();
  const f = h("form", {class: "panel", novalidate: true}, h("h2", null, d.id ? d.state === "new" ? "Name this device" : "Change the device" : "Add a device"), h("div", {class: "fields"}, fName, fCategory, fWhere, fMac, fText, fLocation, fDepartment, fNotes, h("div", {class: "wide"}, fImportant), h("div", {class: "wide"}, fTell), h("div", {class: "wide"}, fLimited), times), hint("d-locations", places.locations), hint("d-departments", places.departments), bad, h("div", {class: "row"}, b, button("Cancel", null, cancel)));
  f.addEventListener("submit", async ev => {
    ev.preventDefault(); b.disabled = true; bad.textContent = "";
    const body = {name: name.value.trim(), category: category.value, address: where.value.trim(), mac: mac.value.trim(), text: text.value.trim(), location: location.value.trim(), department: department.value.trim(), notes: notes.value.trim(), important: important.checked, tell: tell.checked, schedule: limited.checked ? {days: days.flatMap((e, i) => e.checked ? [i] : []), from: from.value.slice(0, 5), to: to.value.slice(0, 5), strict: strict.checked} : null};
    try { await save(body); say("Saved"); } catch (e) { bad.textContent = e.message; b.disabled = false; }
  });
  f.first = name;
  return f;
}
export const place = (box, f) => { box.replaceChildren(f); f.scrollIntoView({block: "start"}); f.first.focus({preventScroll: true}); };

async function list(main, query) {
  const f = Object.fromEntries(["q", "category", "status", "location", "department", "show", "verified", "sort", "order", "page"].map(k => [k, query.get(k) || ""])), error = errorLine(), counts = h("div", {class: "tiles four"}), rows = h("div"), editor = h("div"), found = h("p", {class: "dim", role: "status"}), scan = h("section", {class: "panel"});
  const own = {}, cols = columns(own, {people: can("people"), glpi: linked("glpi")}, () => draw());
  const kept = ["q", "category", "status", "location", "department", "show", "verified", "sort", "order"];
  /** Other filters at once; what is not named is cleared. */
  const set = to => { for (const k of kept) f[k] = to[k] || ""; for (const k of ["category", "status", "verified", "sort"]) { const e = $("d-f-" + k); if (e) e.value = f[k]; } if ($("d-q")) $("d-q").value = f.q; if ($("d-place")) delete $("d-place").dataset.all; go(); };
  const mine = views("devices", kept, () => ({f, columns: cols.chosen()}), v => { cols.choose(v.columns); known = ""; set(v.f); });
  let d = null, known = "", built = false, turn = 0, wait = null;
  /** What the server looks for, and what the address of this page says: the same. */
  const wanted = () => queryText({...f, page: Number(f.page) || ""}), go = (later = 0) => { f.page = ""; clearTimeout(wait); wait = setTimeout(() => load().catch(failed), later); }, failed = e => { if (e.status !== 401) error.textContent = e.message; };
  const filters = h("div", {class: "filters", role: "search"}), importer = h("input", {type: "file", accept: ".csv,text/csv", class: "offscreen", id: "d-file", tabIndex: -1, "aria-label": "CSV file"});
  const compare = () => linked("glpi") ? button("Reconcile with GLPI", "compare", async ev => { const b = ev.currentTarget; b.disabled = true; error.textContent = ""; try { await reconcile(); } catch (e) { error.textContent = e.message; b.disabled = false; } }) : null;
  const add = x => place(editor, form(x, d.categories, d, async body => { const r = await api("/api/devices" + (x.id ? "/" + x.id : ""), {body}); editor.replaceChildren(); known = ""; await load(); if (!x.id) say(r.name + " was added"); }, () => editor.replaceChildren()));
  main.append(h("div", {class: "row spread top"}, h("div", {class: "pagehead"}, h("h1", null, "Devices"), h("p", {class: "lead"}, "What is in your network, and when it was last seen.")), h("div", {class: "row actions"}, button("Add a device", "plus", () => d && add({}), {class: "primary"}), compare(), button("Import CSV", "archive", () => importer.click()), h("a", {class: "button", href: "/api/devices/export", download: "devices.csv"}, icon("download", 18), h("span", null, "Export CSV")), importer)), deviceTabs("devices") || "", error, editor, counts, h("section", {class: "panel"}, mine.box, filters, found, rows), scan);
  importer.addEventListener("change", async () => { const file = importer.files[0]; importer.value = ""; if (!file) return; try { if (file.size > 1500000) throw new Error("The file is too large."); await preview(await file.text(), file.name); } catch (e) { error.textContent = e.message; } });
  async function preview(csv, name) {
    error.textContent = "";
    const r = await api("/api/devices/import", {body: {csv, apply: false}}), bad = errorLine(), ok = button("Import now", "archive", async () => { ok.disabled = true; try { const x = await api("/api/devices/import", {body: {csv, apply: true}}); editor.replaceChildren(h("p", {class: "saved", role: "status"}, `Done: ${x.added} added, ${x.changed} changed.`)); known = ""; await load(); } catch (e) { bad.textContent = e.message; ok.disabled = false; } }, {class: "primary"});
    const box = h("section", {class: "panel"}, h("h2", {tabIndex: -1}, "Import " + name), h("p", null, `${plural(r.added, "new device")}, ${r.changed} changed, ${r.same} without a change.`), r.errors.length ? [h("p", {class: "row nowrap start"}, statusIcon("problem", 20), h("b", null, "Nothing can be imported before these lines are corrected:")), h("ul", {class: "plainlist"}, r.errors.map(x => h("li", null, h("b", null, `Line ${x.line}: `), x.error)))] : h("p", {class: "dim"}, "Nothing has been changed yet. Devices that are missing in the file stay as they are."), bad, h("div", {class: "row"}, r.errors.length || !(r.added + r.changed) ? null : ok, button("Cancel", null, () => editor.replaceChildren())));
    editor.replaceChildren(box); box.scrollIntoView({block: "start"}); box.querySelector("h2").focus({preventScroll: true});
  }
  function build() {
    built = true;
    const search = h("input", {type: "search", id: "d-q", value: f.q, placeholder: "Name, address, model, person or note", autocomplete: "off", oninput: () => { f.q = search.value; go(200); }}), pick = (key, label, options, none = "All") => { const [e, box] = choose("d-f-" + key, label, [["", none], ...options], f[key]); e.addEventListener("change", () => { f[key] = e.value; go(); }); return box; };
    filters.append(h("div", {class: "field grow"}, h("label", {htmlFor: "d-q"}, "Search"), search), pick("category", "Kind", d.categories), pick("status", "State", [...d.statuses, ["important", "Important only"], ["unseen", "Never seen yet, for any reason"]]), ...(linked("glpi") ? [pick("verified", "GLPI", [["yes", "Verified"], ["review", "To review"], ["no", "Not in GLPI"]])] : []), h("div", {class: "field", id: "d-place"}), pick("sort", "Sort by", cols.names, "Important first"));
  }
  function draw() {
    const n = d.counts;
    redraw(counts, [["Devices", n.known, {}], ["Online", n.online, {status: "online"}], ["Offline", n.offline, {status: "offline"}], ["Found by a scan, not named yet", n.new, {show: "new"}], ...(n.unseen ? [["Never seen yet", n.unseen, {status: "unseen"}]] : [])].map(([t, v, to]) =>
      h("button", {type: "button", class: "tile", title: "Show them in the list", "aria-pressed": String(kept.every(k => ["sort", "order"].includes(k) || (f[k] || "") === (to[k] || ""))), onclick: () => set({...to, sort: f.sort, order: f.order})}, h("span", {class: "dim"}, t), h("span", {class: "big"}, v))));
    mine.draw();
    const all = [...d.locations.map(x => ["location", x]), ...d.departments.map(x => ["department", x])], box = $("d-place");
    if (box && box.dataset.all !== all.join("|")) { box.dataset.all = all.join("|"); const e = h("select", {id: "d-f-place", onchange: () => { const [k, x] = all[e.value] || []; f.location = f.department = ""; if (k) f[k] = x; go(); }}, h("option", {value: ""}, "All"), all.map(([k, x], i) => h("option", {value: i, selected: x === f[k]}, `${upper(k)}: ${x}`))); box.replaceChildren(h("label", {htmlFor: "d-f-place"}, "Location or department"), e); box.hidden = !all.length; }
    const fit = d.devices, kinds = Object.fromEntries(d.categories);
    const tab = (key, text) => h("button", {type: "button", "aria-pressed": f.show === key, onclick: () => { f.show = key; go(); }}, text);
    redraw(found, h("span", {class: "row spread"}, h("span", {class: "segments", role: "group", "aria-label": "List"}, tab("", "Known"), tab("new", `New (${n.new})`), ...(n.ignored || f.show === "ignored" ? [tab("ignored", `Ignored (${n.ignored})`)] : [])), h("span", null, d.fit === d.pool ? plural(d.pool, "device") : `${d.fit} of ${d.pool} devices`)));
    const seen = x => x.last ? h("span", {title: when(x.last)}, ago(x.last, d.now)) : "Never", what = x => h("span", {class: "row nowrap start"}, icon(PIC[x.category] || "cube", 22), h("span", null, h("a", {href: "#/devices/" + x.id}, x.name), x.important && h("span", {class: "badge running inline"}, "Important"), h("span", {class: "dim small"}, h("br"), [kinds[x.category], x.facts && [x.facts.maker, x.facts.model].filter(Boolean).join(" "), x.facts && x.facts.user, x.text].filter(Boolean).join(" · ")), marks(x.badges)));
    Object.assign(own, {name: what, status: badge, category: x => kinds[x.category]});
    const change = async (x, to) => { try { await api(`/api/devices/${x.id}/state`, {body: {state: to}}); known = ""; await load(); } catch (e) { error.textContent = e.message; } };
    redraw(rows, !fit.length ? h("p", null, d.pool ? "Nothing fits." : f.show === "new" ? "No unknown device was found. Scans are set up below." : f.show ? "None." : "None yet. Add the first device by hand, import a CSV file, or let a scan find what is there.")
      : f.show ? table(["Device", "Address", "First seen", "Last seen", "Actions"], fit.map(x => [what(x), h("span", {class: "mono"}, x.address || x.ip || "–", h("br"), h("span", {class: "dim"}, [x.mac, x.vendor].filter(Boolean).join(" "))), x.first ? when(x.first) : "–", seen(x), h("div", {class: "row"}, h("button", {type: "button", "aria-label": "Name " + x.name, onclick: () => add(x)}, "Name it"), x.state === "new" ? h("button", {type: "button", "aria-label": "Ignore " + x.name, onclick: () => change(x, "ignored")}, "Ignore") : h("button", {type: "button", "aria-label": "No longer ignore " + x.name, onclick: () => change(x, "new")}, "No longer ignore"))]), {label: "Devices"})
      : [cols.chooser, cols.sized(table(cols.heads(f, sorted), fit.map(x => cols.cells(x, d.now)), {label: "Devices", class: cols.look()}))], turnPages());
    const s = d.scan, every = s.every ? ` NetMedic scans by itself every ${s.every === 1 ? "hour" : s.every + " hours"}.` : "";
    redraw(scan, h("h2", null, "Find devices in the network"), h("p", null, s.networks.length ? ["A scan sends one small message to every address in ", h("b", null, s.networks.join(", ")), "." + every] : "A scan can find what is there. Because it sends a message to every address, an administrator first has to enter the networks that may be scanned."),
      s.running ? h("p", {class: "row", role: "status"}, statusIcon("running", 18), "A scan is running…") : s.last && linked("glpi") ? h("div", {class: "row"}, h("span", {class: "dim"}, `Last scan: ${when(s.last.time || s.last)}${s.last.found === undefined ? "" : `, ${plural(s.last.found, "device")} answered`}.`), compare()) : s.last ? h("p", {class: "dim"}, `Last scan: ${when(s.last.time || s.last)}${s.last.found === undefined ? "" : `, ${plural(s.last.found, "device")} answered`}.`) : null, s.error && h("p", {class: "error"}, s.error),
      !d.watching ? h("p", {class: "dim"}, "Monitoring is turned off. Without it, nobody looks whether the devices are there. ", h("a", {href: "#/monitor"}, "See how to turn it on")) : null,
      s.allowed && h("div", {class: "row"}, s.networks.length && d.watching ? button("Scan now", "again", async ev => { ev.currentTarget.disabled = true; error.textContent = ""; try { await api("/api/devices/scan", {body: {}}); known = ""; await load(); } catch (e) { error.textContent = e.message; } }, {disabled: s.running}) : null, linkButton(s.networks.length ? "Settings" : "Enter the networks", "settings", "#/settings/monitoring")));
  }
  const sorted = k => { const e = $("d-f-sort"); if (e) e.value = k; f.order = f.sort === k && f.order !== "down" ? "down" : ""; f.sort = k; go(); };
  /** Pages of a long list: with their numbers, and the way to the first and the last one. */
  function turnPages() {
    if (d.pages < 2) return null;
    const to = (page, text) => h("button", {type: "button", disabled: page < 0 || page >= d.pages || page === d.page, onclick: () => { f.page = String(page); load().then(() => { filters.scrollIntoView({block: "start"}); say(`Page ${d.page + 1} of ${d.pages}`); }).catch(failed); }}, text);
    return h("nav", {class: "row", "aria-label": "Pages of the list"}, d.pages > 2 && to(0, "First"), to(d.page - 1, "Back"), h("span", null, `Page ${d.page + 1} of ${d.pages}`), to(d.page + 1, "Next"), d.pages > 2 && to(d.pages - 1, "Last"));
  }
  // A slow integration must not hide the local inventory. Only preview the unfiltered first page.
  async function quickList(mine) {
    if (mine !== turn || d) return;
    const local = await api("/api/devices?brief=1", {patience: 5000});
    if (mine !== turn || d) return;
    const first = local.devices.filter(x => x.state === "known").slice(0, 100);
    if (!first.length) return;
    redraw(found, "Showing local records while status and integrations load…");
    redraw(rows, table(["Device", "Address"], first.map(x => [
      h("a", {href: "#/devices/" + x.id}, x.name), x.address || x.ip || "–"
    ]), {label: "Local devices"}));
  }
  async function load(alive = () => true) {
    const mine = ++turn;
    let early, x;
    if (!d && !Object.values(f).some(Boolean)) {
      early = setTimeout(() => quickList(mine).catch(() => {}), 450);
    }
    try {
      x = await api("/api/devices?" + new URLSearchParams({...f, page: Number(f.page) || 0}));
    } catch (e) {
      if (mine !== turn || !alive()) return;
      if (!d) { turn++; found.textContent = "Could not load the full inventory. Retrying shortly."; }
      throw e;
    } finally { clearTimeout(early); }
    if (!alive() || mine !== turn) return;
    d = x; f.page = d.page ? String(d.page) : ""; if (!built) build(); error.textContent = "";
    if (location.hash.split("?")[0] === "#/devices") history.replaceState(null, "", "#/devices" + wanted());
    const now = JSON.stringify([d.devices, d.counts, d.fit, d.scan, d.watching, wanted(), Math.floor(d.now / 60)]);
    if (now !== known && !cols.busy()) { draw(); known = now; }          // not while somebody drags a column; the next round shows it
  }
  const stop = poll(load, 10000, failed);
  state.leave = () => { turn = -1; clearTimeout(wait); stop(); };
}
