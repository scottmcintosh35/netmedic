// The device inventory: what is there, what it is, when it was last seen, and what was done to it.
import {$, advanced, ago, api, button, check, choose, confirmButton, deviceTabs, errorLine, h, input, linkButton, linked, loading, marks, plural, poll, queryText, redraw, say, state, statusIcon, table, when} from "/api.js";
import {aboutDevice, testButton} from "/about.js";
import {reconcile} from "/glpi.js";
import {titled} from "/frame.js";
import {icon} from "/icons.js";
import {portsPage} from "/ports.js";

const PIC = {server: "server", workstation: "browser", laptop: "browser", printer: "printer", switch: "local", router: "gateway", access_point: "gateway", phone: "phone", ups: "heart", storage: "archive", camera: "app", other: "cube"};
const STATE = {online: ["healthy", "healthy", "Online"], offline: ["problem", "problem", "Offline"], resting: ["untested", "stopped", "Off, as expected"], unknown: ["untested", "untested", "Not known"]}, DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const badge = d => { const [cls, pic, text] = STATE[d.status]; return h("span", {class: "badge " + cls, title: d.status_text}, icon(pic, 16), text); };
const planText = p => p ? `${p.days.length === 7 ? "Every day" : p.days.map(x => DAYS[x]).join(", ")}, ${p.from} to ${p.to}` : "Always";
export const devicesPage = (main, id, query, part) => id && /^\d+$/.test(id) ? part === "ports" ? portsPage(main, id, query) : one(main, id) : list(main, query);

/** The form for a new or a known device. */
function form(d, categories, places, save, cancel) {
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
const place = (box, f) => { box.replaceChildren(f); f.scrollIntoView({block: "start"}); f.first.focus({preventScroll: true}); };

async function list(main, query) {
  const f = {q: "", category: "", status: "", place: "", show: query.get("show") || ""}, error = errorLine(), counts = h("div", {class: "tiles four"}), rows = h("div"), editor = h("div"), found = h("p", {class: "dim", role: "status"}), scan = h("section", {class: "panel"});
  let d = null, known = "", built = false;
  const filters = h("div", {class: "filters", role: "search"}), importer = h("input", {type: "file", accept: ".csv,text/csv", class: "offscreen", id: "d-file", tabIndex: -1, "aria-label": "CSV file"}), places = () => ({locations: [...new Set(d.devices.map(x => x.location).filter(Boolean))].sort(), departments: [...new Set(d.devices.map(x => x.department).filter(Boolean))].sort()});
  const compare = () => linked("glpi") ? button("Reconcile with GLPI", "compare", async ev => { const b = ev.currentTarget; b.disabled = true; error.textContent = ""; try { await reconcile(); } catch (e) { error.textContent = e.message; b.disabled = false; } }) : null;
  const add = x => place(editor, form(x, d.categories, places(), async body => { const r = await api("/api/devices" + (x.id ? "/" + x.id : ""), {body}); editor.replaceChildren(); known = ""; await load(); if (!x.id) say(r.name + " was added"); }, () => editor.replaceChildren()));
  main.append(h("div", {class: "row spread top"}, h("div", {class: "pagehead"}, h("h1", null, "Devices"), h("p", {class: "lead"}, "What is in your network, and when it was last seen.")), h("div", {class: "row actions"}, button("Add a device", "plus", () => d && add({}), {class: "primary"}), compare(), button("Import CSV", "archive", () => importer.click()), h("a", {class: "button", href: "/api/devices/export", download: "devices.csv"}, icon("download", 18), h("span", null, "Export CSV")), importer)), deviceTabs("devices") || "", error, editor, counts, h("section", {class: "panel"}, filters, found, rows), scan);
  importer.addEventListener("change", async () => { const file = importer.files[0]; importer.value = ""; if (!file) return; try { if (file.size > 1500000) throw new Error("The file is too large."); await preview(await file.text(), file.name); } catch (e) { error.textContent = e.message; } });
  async function preview(csv, name) {
    error.textContent = "";
    const r = await api("/api/devices/import", {body: {csv, apply: false}}), bad = errorLine(), ok = button("Import now", "archive", async () => { ok.disabled = true; try { const x = await api("/api/devices/import", {body: {csv, apply: true}}); editor.replaceChildren(h("p", {class: "saved", role: "status"}, `Done: ${x.added} added, ${x.changed} changed.`)); known = ""; await load(); } catch (e) { bad.textContent = e.message; ok.disabled = false; } }, {class: "primary"});
    const box = h("section", {class: "panel"}, h("h2", {tabIndex: -1}, "Import " + name), h("p", null, `${plural(r.added, "new device")}, ${r.changed} changed, ${r.same} without a change.`), r.errors.length ? [h("p", {class: "row nowrap start"}, statusIcon("problem", 20), h("b", null, "Nothing can be imported before these lines are corrected:")), h("ul", {class: "plainlist"}, r.errors.map(x => h("li", null, h("b", null, `Line ${x.line}: `), x.error)))] : h("p", {class: "dim"}, "Nothing has been changed yet. Devices that are missing in the file stay as they are."), bad, h("div", {class: "row"}, r.errors.length || !(r.added + r.changed) ? null : ok, button("Cancel", null, () => editor.replaceChildren())));
    editor.replaceChildren(box); box.scrollIntoView({block: "start"}); box.querySelector("h2").focus({preventScroll: true});
  }
  function build() {
    built = true;
    const search = h("input", {type: "search", id: "d-q", placeholder: "Name, address, model, person or note", autocomplete: "off", oninput: () => { f.q = search.value; draw(); }}), pick = (key, label, options) => { const [e, box] = choose("d-f-" + key, label, [["", "All"], ...options], f[key]); e.addEventListener("change", () => { f[key] = e.value; draw(); }); return box; };
    filters.append(h("div", {class: "field grow"}, h("label", {htmlFor: "d-q"}, "Search"), search), pick("category", "Kind", d.categories), pick("status", "State", [["online", "Online"], ["offline", "Offline"], ["resting", "Off, as expected"], ["unknown", "Not known"], ["important", "Important only"]]), h("div", {class: "field", id: "d-place"}));
  }
  function draw() {
    const mine = d.devices.filter(x => x.state === "known"), fresh = d.devices.filter(x => x.state === "new"), ignored = d.devices.filter(x => x.state === "ignored"), n = k => mine.filter(x => x.status === k).length;
    redraw(counts, [["Devices", mine.length], ["Online", n("online")], ["Offline", n("offline")], ["Found by a scan, not named yet", fresh.length]].map(([t, v]) => h("article", {class: "tile"}, h("p", {class: "dim"}, t), h("p", {class: "big"}, v))));
    const all = [...new Set(mine.flatMap(x => [x.location && "Location: " + x.location, x.department && "Department: " + x.department]).filter(Boolean))].sort(), box = $("d-place");
    if (box && box.dataset.all !== all.join("|")) { box.dataset.all = all.join("|"); const e = h("select", {id: "d-f-place", onchange: () => { f.place = e.value; draw(); }}, h("option", {value: ""}, "All"), all.map(v => h("option", {value: v, selected: v === f.place}, v))); box.replaceChildren(h("label", {htmlFor: "d-f-place"}, "Location or department"), e); box.hidden = !all.length; }
    const words = f.q.trim().toLowerCase().split(/\s+/).filter(Boolean), pool = f.show === "new" ? fresh : f.show === "ignored" ? ignored : mine, kinds = Object.fromEntries(d.categories);
    const fit = pool.filter(x => words.every(w => [x.name, x.text, x.address, x.ip, x.mac, x.vendor, x.location, x.department, x.notes, kinds[x.category], ...Object.values(x.facts || {})].join(" ").toLowerCase().includes(w)) && (!f.category || x.category === f.category) && (!f.status || (f.status === "important" ? x.important : x.status === f.status)) && (!f.place || f.place === "Location: " + x.location || f.place === "Department: " + x.department));
    const tab = (key, text) => h("button", {type: "button", "aria-pressed": f.show === key, onclick: () => { f.show = key; history.replaceState(null, "", "#/devices" + queryText({show: key})); draw(); }}, text);
    redraw(found, h("span", {class: "row spread"}, h("span", {class: "segments", role: "group", "aria-label": "List"}, tab("", "Known"), tab("new", `New (${fresh.length})`), ...(ignored.length ? [tab("ignored", `Ignored (${ignored.length})`)] : [])), h("span", null, fit.length === pool.length ? plural(pool.length, "device") : `${fit.length} of ${pool.length} devices`)));
    const seen = x => x.last ? h("span", {title: when(x.last)}, ago(x.last, d.now)) : "Never", what = x => h("span", {class: "row nowrap start"}, icon(PIC[x.category] || "cube", 22), h("span", null, h("a", {href: "#/devices/" + x.id}, x.name), x.important && h("span", {class: "badge running inline"}, "Important"), h("span", {class: "dim small"}, h("br"), [kinds[x.category], x.facts && [x.facts.maker, x.facts.model].filter(Boolean).join(" "), x.facts && x.facts.user, x.text].filter(Boolean).join(" · ")), marks(x.badges)));
    const change = async (x, to) => { try { await api(`/api/devices/${x.id}/state`, {body: {state: to}}); known = ""; await load(); } catch (e) { error.textContent = e.message; } };
    redraw(rows, !fit.length ? h("p", null, pool.length ? "Nothing fits." : f.show === "new" ? "No unknown device was found. Scans are set up below." : f.show ? "None." : "None yet. Add the first device by hand, import a CSV file, or let a scan find what is there.")
      : f.show ? table(["Device", "Address", "First seen", "Last seen", "Actions"], fit.slice(0, 500).map(x => [what(x), h("span", {class: "mono"}, x.address || x.ip || "–", h("br"), h("span", {class: "dim"}, [x.mac, x.vendor].filter(Boolean).join(" "))), x.first ? when(x.first) : "–", seen(x), h("div", {class: "row"}, h("button", {type: "button", "aria-label": "Name " + x.name, onclick: () => add(x)}, "Name it"), x.state === "new" ? h("button", {type: "button", "aria-label": "Ignore " + x.name, onclick: () => change(x, "ignored")}, "Ignore") : h("button", {type: "button", "aria-label": "No longer ignore " + x.name, onclick: () => change(x, "new")}, "No longer ignore"))]), {label: "Devices"})
      : table(["Device", "State", "Address", "Where", "Last seen"], fit.slice(0, 500).map(x => [what(x), badge(x), h("span", {class: "mono"}, x.address || x.ip || "–"), [x.location, x.department].filter(Boolean).join(", ") || "–", seen(x)]), {label: "Devices"}), fit.length > 500 ? h("p", {class: "dim"}, "Only the first 500 are shown. Use the search.") : null);
    const s = d.scan, every = s.every ? ` NetMedic scans by itself every ${s.every === 1 ? "hour" : s.every + " hours"}.` : "";
    redraw(scan, h("h2", null, "Find devices in the network"), h("p", null, s.networks.length ? ["A scan sends one small message to every address in ", h("b", null, s.networks.join(", ")), "." + every] : "A scan can find what is there. Because it sends a message to every address, an administrator first has to enter the networks that may be scanned."),
      s.running ? h("p", {class: "row", role: "status"}, statusIcon("running", 18), "A scan is running…") : s.last && linked("glpi") ? h("div", {class: "row"}, h("span", {class: "dim"}, `Last scan: ${when(s.last.time || s.last)}${s.last.found === undefined ? "" : `, ${plural(s.last.found, "device")} answered`}.`), compare()) : s.last ? h("p", {class: "dim"}, `Last scan: ${when(s.last.time || s.last)}${s.last.found === undefined ? "" : `, ${plural(s.last.found, "device")} answered`}.`) : null, s.error && h("p", {class: "error"}, s.error),
      !d.watching ? h("p", {class: "dim"}, "Monitoring is turned off. Without it, nobody looks whether the devices are there. ", h("a", {href: "#/monitor"}, "See how to turn it on")) : null,
      s.allowed && h("div", {class: "row"}, s.networks.length && d.watching ? button("Scan now", "again", async ev => { ev.currentTarget.disabled = true; error.textContent = ""; try { d = await api("/api/devices/scan", {body: {}}); draw(); } catch (e) { error.textContent = e.message; } }, {disabled: s.running}) : null, linkButton(s.networks.length ? "Settings" : "Enter the networks", "settings", "#/settings/monitoring")));
  }
  async function load(alive = () => true) {
    const x = await api("/api/devices");
    if (!alive()) return;
    d = x; if (!built) build();
    const now = JSON.stringify([d.devices, d.scan, d.watching, Math.floor(d.now / 60)]);
    if (now !== known) { known = now; draw(); }
  }
  state.leave = poll(load, 10000, e => { if (e.status !== 401) error.textContent = e.message; });
}

async function one(main, id) {
  const error = errorLine(), head = h("div", {class: "pagehead"}, h("h1", null, "Device")), facts = h("section", {class: "panel"}, loading()), editor = h("div"), log = h("div"), [others, stopOthers] = aboutDevice(id);
  const entry = h("textarea", {id: "l-text", rows: 2, maxLength: 2000}), save = h("button", {class: "primary"}, "Add entry"), writer = h("form", {class: "stack tight"}, h("div", {class: "field wide"}, h("label", {htmlFor: "l-text"}, "What was done?"), entry), h("div", {class: "row"}, save));
  const history_ = h("section", {class: "panel"}, h("h2", null, "Maintenance history"), log, writer);
  main.append(h("nav", {class: "crumbs", "aria-label": "Way back"}, h("a", {href: "#/devices"}, icon("back", 16), "All devices")), head, error, facts, editor, others, history_);
  let known = "";
  const act = async (path, options) => { error.textContent = ""; try { show(await api(`/api/devices/${id}${path}`, options)); return true; } catch (e) { error.textContent = e.message; return false; } };
  writer.addEventListener("submit", async ev => { ev.preventDefault(); save.disabled = true; if (await act("/log", {body: {text: entry.value}})) { entry.value = ""; say("Added"); } save.disabled = false; });
  function show(d) {
    const now = JSON.stringify(d).replace(/"now":[\d.]+/, "") + Math.floor(d.now / 60);
    if (now === known) return;
    known = now; titled(d.name);
    const kind = Object.fromEntries(d.categories)[d.category], target = d.address || d.ip;
    redraw(head, h("div", {class: "iconhead"}, h("span", {class: "bubble"}, icon(PIC[d.category] || "cube", 28)), h("div", null, h("h1", null, d.name), h("p", {class: "dim"}, [kind, d.text].filter(Boolean).join(" · ")))), h("nav", {class: "tabs", "aria-label": d.name}, h("a", {href: "#/devices/" + id, "aria-current": "page"}, "Overview"), h("a", {href: `#/devices/${id}/ports`}, "Ports and health")));
    redraw(facts, h("div", {class: "row"}, badge(d), h("span", null, d.status_text), d.important && h("span", {class: "badge running"}, "Important")), h("dl", {class: "kv"}, [["Address", target && h("span", {class: "mono"}, target)], ["Hardware address", d.mac && h("span", null, h("span", {class: "mono"}, d.mac), d.vendor && ` (${d.vendor})`)], ["Location", d.location], ["Department", d.department], ["Expected to be on", planText(d.schedule)], ["First seen", d.first ? when(d.first) : "Never"], ["Last seen", d.last ? `${when(d.last)} (${ago(d.last, d.now)})` : "Never"], ["Added", when(d.created) + {manual: " by hand", csv: " from a CSV file", found: " by a scan", zabbix: " from Zabbix", netbox: " from NetBox"}[d.source]], ["Messages", d.important ? d.tell ? "Sent when it fails" : "Not sent" : "Only for important devices"], ["Notes", d.notes && h("span", {class: "pre"}, d.notes)]].filter(r => r[1]).map(([k, v]) => [h("dt", null, k), h("dd", null, v)])),
      h("div", {class: "row"}, testButton(target, d.name, e => { error.textContent = e.message; }), button("Change", "settings", async () => { const all = await api("/api/devices").catch(() => ({devices: []})), u = k => [...new Set(all.devices.map(x => x[k]).filter(Boolean))].sort(); place(editor, form(d, d.categories, {locations: u("location"), departments: u("department")}, async body => { show(await api("/api/devices/" + id, {body})); editor.replaceChildren(); }, () => editor.replaceChildren())); }), d.important && h("a", {class: "button", href: "#/monitor?period=7d&target=device:" + d.id}, icon("pulse", 18), h("span", null, "Time line")), target && advanced() && linkButton("Ping it", "gauge", "#/run/ping" + queryText({targets: target})), h("a", {class: "button", href: "#/notices" + queryText({device: d.id})}, icon("bell", 18), h("span", null, "Notifications")),
        confirmButton("Delete", "Delete it with its history?", async () => { try { await api("/api/devices/" + id, {method: "DELETE"}); say("Deleted"); location.hash = "#/devices"; } catch (e) { error.textContent = e.message; } })));
    redraw(log, d.log.length ? h("ul", {class: "plainlist"}, d.log.map(x => h("li", {class: "row spread start"}, h("span", null, h("span", {class: "dim small"}, `${when(x.time)}, ${x.author}`), h("br"), h("span", {class: "pre"}, x.text)), x.author === state.me.name || state.me.can.includes("accounts") ? confirmButton("Delete", "Delete this entry?", () => act("/log/" + x.id, {method: "DELETE"}), {"aria-label": "Delete the entry of " + when(x.time)}) : null))) : h("p", {class: "dim"}, "Nothing has been written down yet."));
  }
  const stop = poll(async alive => { const d = await api("/api/devices/" + id); if (alive()) show(d); }, 15000, e => { if (e.status !== 401) error.textContent = e.message; });
  state.leave = () => { stop(); stopOthers(); };
}
