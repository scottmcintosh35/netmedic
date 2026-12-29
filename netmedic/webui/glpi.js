// GLPI: which asset belongs to which device, both sides next to each other, what would be taken over, and undoing it. And the way to connect to GLPI in the settings.
import {ago, api, button, can, choose, confirmButton, copy, deviceTabs, errorLine, h, linkButton, loading, pager, plural, poll, queryText, redraw, say, state, statusIcon, table, when} from "/api.js";
import {extend, stateLine} from "/connections.js";
import {importPage} from "/glpiimport.js";
import {networksPage} from "/glpinets.js";
import {repairPage} from "/glpirepair.js";
import {icon} from "/icons.js";

const outside = (href, text) => h("a", {class: "button", href, target: "_blank", rel: "noopener noreferrer"}, icon("arrow", 18), h("span", null, text));
const value = v => v ? h("span", {class: "pre"}, v) : h("span", {class: "dim"}, "nothing");
const failure = error => e => { if (e.status !== 401) error.textContent = e.message; };
export const glpiPage = (main, id, query) => id === "phones" ? phones(main) : id === "networks" ? networksPage(main) : id === "repair" ? repairPage(main, query) : id === "history" ? past(main, query) : id === "import" ? importPage(main, query) : id === "pair" ? pair(main, query) : list(main, query);
/** From the list of devices: read GLPI again, and show the comparison. Whoever may not change anything sees the last one. */
export async function reconcile() { if (can("glpi")) await api("/api/glpi/now", {body: {}}); location.hash = "#/glpi"; }

export function frame(main, here, lead) {
  main.append(h("div", {class: "pagehead"}, h("h1", null, "GLPI"), h("p", {class: "lead"}, lead)), deviceTabs("glpi") || "", h("nav", {class: "tabs second", "aria-label": "GLPI"}, [["glpi", "Compare"], ["glpi/import", "Import"], ["glpi/repair", "Network Repair"], ...(can("glpi") && can("connections") ? [["glpi/networks", "Static networks"], ["glpi/phones", "Static phones"]] : []), ["glpi/history", "Changes"]].map(([k, t]) => h("a", {href: "#/" + k, "aria-current": k === here ? "page" : null}, t))));
}

// --- what would change, and doing it --------------------------------------------------------------------------------------
/** Ask what a wish would do, show it, and carry it out only after a click. done() afterwards. */
async function look(box, body, done) {
  const error = errorLine(), title = h("h2", {tabIndex: -1}, "Preview"), panel = (...kids) => { box.replaceChildren(h("section", {class: "panel", "data-preview": ""}, title, ...kids)); box.scrollIntoView({block: "nearest"}); title.focus({preventScroll: true}); };
  const d = await api("/api/glpi/preview", {body}), close = button(d.values ? "Cancel" : "Close", null, () => box.replaceChildren());
  if (!d.values) return panel(h("p", null, `Nothing to change: ${d.asked === 1 ? "this device has" : `all ${plural(d.asked, "device")} have`} everything already, or another source counts more.`), h("div", {class: "row"}, close));
  const go = button(`Take over ${plural(d.values, "value")}`, "archive", async () => {
    go.disabled = close.disabled = true; error.textContent = "";
    try {
      const x = await api("/api/glpi/apply", {body: {...body, stamp: d.stamp}}), undo = button("Undo", "history", async () => { undo.disabled = true; try { told(panel, await api("/api/glpi/undo", {body: {batch: x.batch}})); await done(); } catch (e) { error.textContent = e.message; } });
      title.textContent = "Done"; panel(h("p", {class: "row nowrap start", role: "status"}, statusIcon("healthy", 20), h("span", null, `${plural(x.values, "value")} taken over at ${plural(x.devices, "device")}.`, x.left ? ` ${x.left} were changed by somebody in the meantime and stay as they are.` : "")), error, h("div", {class: "row"}, x.batch && undo, h("a", {class: "button", href: "#/glpi/history"}, "Show the changes"))); say("Done"); await done();
    } catch (e) { error.textContent = e.message; go.disabled = close.disabled = false; }
  }, {class: "primary"});
  panel(h("p", null, `${plural(d.values, "value")} would change at ${plural(d.devices, "device")}: `, d.fields.map(([t, n]) => `${t} (${n})`).join(", "), ". Nothing has been changed yet."), table(["Device", "Asset in GLPI", "What changes"], d.rows.map(r => [h("b", null, r.name), r.asset, h("ul", {class: "plainlist"}, r.changes.map(c => h("li", null, h("span", {class: "dim"}, c.label + ": "), value(c.ours), " → ", h("b", null, c.theirs))))]), {label: "Preview"}),
    d.devices > d.rows.length ? h("p", {class: "dim"}, `Only the first ${d.rows.length} are shown, but all ${d.devices} are changed. Choose fewer at a time to see each one.`) : null, error, h("div", {class: "row"}, go, close));
}
export const told = (panel, x) => panel(h("p", {class: "row nowrap start", role: "status"}, statusIcon("healthy", 20), h("span", null, `${plural(x.values, "change")} undone.`)), x.kept.length ? [h("p", null, "These were changed again since then, and stay as they are:"), h("ul", null, x.kept.map(t => h("li", null, t)), x.more ? h("li", null, `and ${x.more} more`) : null)] : null);

// --- the lists ------------------------------------------------------------------------------------------------------------
const HELP = {confirmed: "The hardware address, the serial number or the full name belongs to exactly one device and one asset, or somebody has joined them.", possible: "Something fits, but it is not enough to be sure. Look at both sides, and decide.", missing: "Confirmed matches where GLPI knows something that is missing here.", conflict: "Both sides say something different, or the signs contradict each other. NetMedic changes nothing here by itself.",
  absent: "Devices in your network that no asset of GLPI belongs to.", unseen: "Assets that NetMedic has not seen in the network lately, or never.", synced: "Devices that got information from GLPI, and when it was last confirmed."};
function list(main, query) {
  const f = {kind: query.get("kind") || "confirmed", q: query.get("q") || "", page: 0}, error = errorLine(), top = h("section", {class: "panel"}), kinds = h("div", {class: "segments", role: "group", "aria-label": "List"}), bar = h("div"), found = h("p", {class: "dim row spread", role: "status"}), rows = h("div"), preview = h("div"), about = h("p", {class: "dim"}), picked = new Set();
  const search = h("input", {type: "search", id: "g-q", value: f.q, autocomplete: "off", placeholder: "Name, model, serial number, place or person"});
  let known = "", wait, d = null, wish = null;
  frame(main, "glpi", "Compare your devices with the assets in GLPI, and take over what is missing here.");
  main.append(error, top, preview, h("section", {class: "panel"}, kinds, about, h("div", {class: "filters", role: "search"}, h("div", {class: "field grow"}, h("label", {htmlFor: "g-q"}, "Search"), search)), bar, found, rows));
  const change = async more => { Object.assign(f, {page: 0}, more); picked.clear(); known = ""; error.textContent = ""; history.replaceState(null, "", "#/glpi" + queryText({kind: f.kind === "confirmed" ? "" : f.kind, q: f.q})); try { await load(); } catch (e) { failure(error)(e); } };
  search.addEventListener("input", () => { clearTimeout(wait); wait = setTimeout(() => change({q: search.value.trim()}), 250); });
  const act = async (path, body, text) => { error.textContent = ""; try { await api("/api/glpi/" + path, {body}); say(text); known = ""; await load(); } catch (e) { failure(error)(e); } };
  /** Which values, and at which devices. It keeps its answers while the list below redraws itself. */
  function wishes() {
    const [mode, fMode] = choose("g-mode", "What is taken over", d.modes, "missing"), all = d.fields.map(([k, t]) => [k, h("input", {type: "checkbox", checked: d.chosen.includes(k) && k !== "name", onchange: () => { touched = true; }}), t]), n = h("span");
    let touched = false;
    const go = which => async ev => { const b = ev.currentTarget, fields = all.filter(x => x[1].checked).map(x => x[0]); b.disabled = true; error.textContent = ""; try { await look(preview, {devices: which(), mode: mode.value, ...(touched ? {fields} : {})}, async () => { known = ""; await load(); }); } catch (e) { failure(error)(e); } b.disabled = false; };
    const some = h("button", {type: "button", onclick: go(() => [...picked])}, n), every = button("Preview for all confirmed", "compare", go(() => "all"));
    wish = {count: () => { n.textContent = picked.size ? `Preview for ${plural(picked.size, "marked device")}` : "Preview for marked devices"; some.disabled = !picked.size; every.hidden = !d.counts.confirmed; }};
    bar.replaceChildren(h("div", {class: "inset stack"}, h("div", {class: "row bottom"}, fMode, some, every), h("details", {id: "g-fields"}, h("summary", null, "Choose the fields"), h("div", {class: "checks"}, all.map(([, e, t]) => h("label", {class: "plaincheck"}, e, t))))));
  }
  function draw() {
    const s = d.state, i = s.info || {}, joined = d.rows.some(r => r.joined);
    redraw(top, h("div", {class: "row spread"}, stateLine(s, d.now), h("div", {class: "row"}, d.may && button("Reconcile with GLPI", "again", async ev => { ev.currentTarget.disabled = true; await act("now", {}, "Asked for new data"); }, {class: "primary"}), can("connections") && linkButton("Settings", "settings", "#/settings/connections?show=glpi"))),
      i.assets !== undefined && h("p", {class: "dim"}, `${plural(i.assets, "asset")} read`, i.left_out ? `, ${i.left_out} left out by the settings` : "", i.hidden && i.hidden.length ? `. The GLPI user may not read: ${i.hidden.join(", ")}` : "", i.waiting ? `. The details of ${plural(i.waiting, "asset")} follow with the next round` : "", "."));
    redraw(kinds, d.kinds.map(([k, t]) => h("button", {type: "button", "aria-pressed": f.kind === k, onclick: () => change({kind: k})}, `${t} (${d.counts[k]})`)));
    about.textContent = HELP[f.kind];
    if (d.may && joined && !wish) wishes();
    bar.hidden = !d.may || !joined;
    if (wish) wish.count();
    redraw(found, h("span", null, `${d.total} found`), pager(d, page => { f.page = page; known = ""; load().catch(failure(error)); }));
    const here = x => x ? h("span", null, h("a", {href: "#/devices/" + x.id}, x.name), h("span", {class: "dim small"}, h("br"), [x.ip || x.address, x.mac].filter(Boolean).join(" · ") || "no address", h("br"), x.last ? `seen ${ago(x.last, d.now)}` : "never seen")) : h("span", {class: "dim"}, "No device");
    const there = a => a ? h("span", null, h("b", null, a.name), h("span", {class: "dim small"}, h("br"), [a.maker, a.model].filter(Boolean).join(" "), h("br"), [a.serial && "Serial " + a.serial, a.user].filter(Boolean).join(" · "))) : h("span", {class: "dim"}, "No asset");
    const both = r => "#/glpi/pair" + queryText({device: r.device && r.device.id, ref: r.asset && r.asset.ref}), called = r => (r.device || r.asset).name;
    const mark = r => h("input", {type: "checkbox", checked: picked.has(r.device.id), "aria-label": "Mark " + r.device.name, onchange: ev => { if (ev.currentTarget.checked) picked.add(r.device.id); else picked.delete(r.device.id); wish.count(); }});
    const what = r => r.synced ? h("span", {title: when(r.synced)}, "Confirmed " + ago(r.synced, d.now)) : r.text || h("span", {class: "row nowrap start"}, statusIcon("healthy", 18), "They belong together");
    const buttons = r => h("div", {class: "row"}, r.device && r.asset || d.may ? h("a", {class: "button", href: both(r), "aria-label": `${r.device && r.asset ? "Compare" : r.asset ? "Choose the device" : "Choose the asset"}: ${called(r)}`}, r.device && r.asset ? "Compare" : r.asset ? "Choose the device" : "Choose the asset") : null,
      d.may && r.joined && r.asset.kind === "Phone" && !r.device.last && f.kind === "confirmed" ?
        h("a", {class: "button", href: "#/glpi/pair" + queryText({ref: r.asset.ref, discovery: 1})}, "Match discovery") : null,
      d.may && f.kind === "possible" && r.asset.kind !== "Phone" ? [h("button", {type: "button", "aria-label": `The same: ${r.device.name}`, onclick: () => act("link", {ref: r.asset.ref, device: r.device.id}, "Joined")}, "The same"), h("button", {type: "button", "aria-label": `Not the same: ${r.device.name}`, onclick: () => act("ignore", {device: r.device.id, ref: r.asset.ref, on: true}, "Saved")}, "Not the same")] : null);
    const marks = d.may && joined;
    redraw(rows, d.rows.length ? table([...(marks ? ["Mark"] : []), "Device", "Asset in GLPI", "What about it", "Actions"], d.rows.map(r => [...(marks ? [r.joined ? mark(r) : ""] : []), here(r.device), there(r.asset), what(r), buttons(r)]), {label: "Devices and assets", class: marks ? "marked" : ""}) : h("p", null, f.q ? "Nothing fits." : s.worked ? "Nothing here." : "GLPI has not been read yet."));
  }
  async function load(alive = () => true) {
    const x = await api("/api/glpi" + queryText(f));
    if (!alive()) return;
    if (x.page && !x.rows.length) { f.page = 0; return load(alive); }
    const now = JSON.stringify([x.rows, x.counts, x.state, x.total, Math.floor(x.now / 60)]);
    if (now !== known) { known = now; d = x; draw(); }
  }
  state.leave = poll(load, 10000, failure(error));
}

// --- one device and one asset -----------------------------------------------------------------------------------------------
const WORDS = {missing: ["attention", "Missing here"], update: ["attention", "Newer in GLPI"], weaker: ["attention", "GLPI counts more"], differs: ["problem", "Different"], other: ["untested", "Another name"], ignored: ["untested", "Left as it is"], same: ["healthy", "Same"], only: ["untested", "Only here"]};
async function pair(main, query) {
  const device = Number(query.get("device")) || null, ref = query.get("ref") || "", error = errorLine(), body = h("div", {class: "stack"}, loading()), preview = h("div");
  main.append(h("nav", {class: "crumbs", "aria-label": "Way back"}, h("a", {href: "#/glpi"}, icon("back", 16), "Compare with GLPI")), error);
  if (!device || !ref) return pick(main, device, ref, error, query.has("discovery"));
  main.append(body, preview);
  const act = async (path, b, text) => { error.textContent = ""; try { const r = await api("/api/glpi/" + path, {body: b}); say(text); if (r.device && r.device !== device) { location.hash = "#/glpi/pair" + queryText({device: r.device, ref}); return; } await load(); } catch (e) { failure(error)(e); } };
  async function load() {
    const d = await api("/api/glpi/pair" + queryText({device, ref})), marked = new Set(), take = button("Preview", "compare", async () => { take.disabled = true; error.textContent = ""; try { await look(preview, {devices: [device], mode: "force", fields: [...marked]}, load); } catch (e) { failure(error)(e); } take.disabled = !marked.size; }, {disabled: true});
    const label = x => x.source === "GLPI" ? "taken over from GLPI" : x.source === "Entered by hand" ? "entered by hand" : x.source === "Found by a scan" ? "found by a scan" : "from " + x.source, may = d.may && d.joined, first = r => r.first ? ` For this, ${r.first} counts most.` : "";
    const side = (r, k) => k === "ours" ? h("span", null, value(r.ours), r.ours && r.source ? h("span", {class: "dim small"}, h("br"), label(r)) : null, r.others.map(([s, v]) => h("span", {class: "dim small"}, h("br"), `${s}: ${v}`))) : value(r.theirs);
    const mark = r => !["same", "only"].includes(r.state) ? h("input", {type: "checkbox", "aria-label": "Take over: " + r.label, onchange: ev => { if (ev.currentTarget.checked) marked.add(r.field); else marked.delete(r.field); take.disabled = !marked.size; }}) : "";
    const state_ = r => h("div", {class: "stack tight"}, h("span", {class: "row nowrap start", title: r.state === "weaker" || r.state === "differs" ? first(r).trim() : null}, statusIcon(WORDS[r.state][0], 18), WORDS[r.state][1]), may && ["weaker", "differs", "other", "missing", "update"].includes(r.state) && r.field !== "state" ? h("button", {type: "button", class: "small", "aria-label": `Leave it as it is: ${r.label}`, onclick: () => act("ignore", {device, field: r.field, on: true}, "Saved")}, "Leave it as it is") : may && r.state === "ignored" && r.field !== "state" ? h("button", {type: "button", class: "small", "aria-label": `Show the difference again: ${r.label}`, onclick: () => act("ignore", {device, field: r.field, on: false}, "Saved")}, "Show it again") : null);
    document.title = `${d.device.name} and ${d.asset.host} - NetMedic`;
    redraw(body, h("div", {class: "pagehead"}, h("h1", null, `${d.device.name} and ${d.asset.name}`), h("p", {class: "row nowrap start"}, statusIcon(d.joined ? "healthy" : d.against ? "problem" : "attention", 20), h("span", null, d.joined ? "They belong together." : d.refused ? "Somebody has said that they do not belong together." : "It is not certain that they belong together."))),
      d.review && h("p", {class: "panel"}, "Verify " + d.device.ip + " on the handset or in the phone system. Confirming keeps the imported phone and merges this discovery. IP addresses can change."),
      d.against && h("p", {class: "error"}, d.against), d.taken && h("p", null, "This asset belongs to ", h("a", {href: "#/devices/" + d.taken.id}, d.taken.name), " at the moment."),
      h("section", {class: "panel"}, h("h2", null, "What speaks for it"), d.signs.length ? h("ul", {class: "plainlist"}, d.signs.map(([sure, t]) => h("li", {class: "row nowrap start"}, statusIcon(sure ? "healthy" : "untested", 18), h("span", null, t)))) : h("p", {class: "dim"}, d.joined ? "Somebody has joined them by hand, or the signs have changed since." : "Nothing. Neither the hardware address nor the serial number, the name or the address fits."),
        h("div", {class: "row"}, d.may && !d.joined && d.taken && d.asset.kind === "Phone" && d.device.state === "new" && !d.review ? h("span", {class: "dim"}, "This phone or discovery is already in use. Check its records before linking.") : d.may && !d.joined ? button("Yes, they belong together", "healthy", () => act("link", d.review ? {ref, device, review: d.review} : {ref, device}, "Joined"), {class: "primary"}) : null, d.may && !d.joined && !d.refused ? button("No, they do not", null, () => act("ignore", {device, ref, on: true}, "Saved")) : null, d.may && d.refused ? button("They may belong together after all", null, () => act("ignore", {device, ref, on: false}, "Saved")) : null, d.may && d.joined ? confirmButton("Separate them", "Separate them?", () => act("ignore", {device, ref, on: true}, "Separated")) : null, d.asset.link && outside(d.asset.link, "Open in GLPI"), linkButton("Open the device", "server", "#/devices/" + device))),
      h("section", {class: "panel"}, h("h2", null, "Both sides"), table([...(may ? ["Take over"] : []), "", "NetMedic", "GLPI", "State"], d.rows.map(r => [...(may ? [mark(r)] : []), h("b", null, r.label), side(r, "ours"), side(r, "theirs"), state_(r)]), {label: "Both sides", class: may ? "marked" : ""}), may ? h("div", {class: "row"}, take, h("span", {class: "dim"}, "Mark what should be taken over from GLPI. You see first what will happen.")) : null, !d.people && h("p", {class: "dim small"}, "Who uses a device is only shown to technicians and administrators.")),
      d.network.length ? h("section", {class: "panel"}, h("h2", null, "Network cards in GLPI"), table(["Name", "Hardware address", "Addresses", ""], d.network.map(n => [n.name || "–", h("span", {class: "mono"}, n.mac || "–"), h("span", {class: "mono"}, n.ips.join(", ") || "–"), n.here ? h("span", {class: "row nowrap start"}, statusIcon("healthy", 18), "This is the one NetMedic sees") : n.virtual ? h("span", {class: "dim"}, "Virtual or made up; it proves nothing") : ""]), {label: "Network cards"})) : "",
      h("p", null, h("a", {href: "#/glpi/history?device=" + device}, "What was taken over at this device")));
  }
  try { await load(); } catch (e) { body.replaceChildren(); failure(error)(e); }
}
/** Only one side is known: choose the other one. */
async function pick(main, device, ref, error, discovery) {
  if (!device && !ref) { location.replace("#/glpi"); return; }
  const [names, choices] = ref ? [ref, (await api("/api/devices?brief=1")).devices.filter(x => discovery ? x.state === "new" : x.state !== "ignored").map(x => [String(x.id), [x.name, x.address || x.ip].filter(Boolean).join(" – ")])] : await api("/api/about/" + device).then(d => [d.name, d.asset ? d.asset.choices : []]);
  const go = button("Compare them", "compare", () => { const v = box.value && choices.find(([, t]) => t === box.value); if (!v) { error.textContent = "Choose an entry of the list."; box.focus(); return; } location.hash = "#/glpi/pair" + queryText(ref ? {device: v[0], ref} : {device, ref: v[0]}); }, {class: "primary"});
  const box = h("input", {id: "g-other", autocomplete: "off", list: "g-others", placeholder: discovery ? "Search by scanned IP address" : "Begin to type a name"});
  main.append(h("div", {class: "pagehead"}, h("h1", null, ref ? "Which device is it?" : `Which asset is ${names}?`)), h("section", {class: "panel"}, choices.length ? [h("div", {class: "field"}, h("label", {htmlFor: "g-other"}, ref ? "Device" : "Asset in GLPI"), box, h("datalist", {id: "g-others"}, choices.map(([, t]) => h("option", {value: t})))), h("p", {class: "dim"}, "Nothing is joined yet. You see both sides first."), h("div", {class: "row"}, go)] : h("p", null, ref ? "The list of devices is empty." : "Every asset of GLPI belongs to a device already.")));
}

// --- what was taken over ------------------------------------------------------------------------------------------------------
function past(main, query) {
  const f = {device: query.get("device") || "", page: 0}, error = errorLine(), box = h("div", {class: "stack"}), out = h("div");
  let known = "";
  frame(main, "glpi/history", "What was imported or taken over from GLPI, when, and by whom. Each change can be undone.");
  main.append(error, out, box);
  const undo = async body => { error.textContent = ""; try { told((...kids) => { out.replaceChildren(h("section", {class: "panel"}, h("h2", null, "Undone"), ...kids)); }, await api("/api/glpi/undo", {body})); say("Undone"); known = ""; await load(); } catch (e) { failure(error)(e); } };
  async function load(alive = () => true) {
    const d = await api("/api/glpi/history" + queryText(f)), now = JSON.stringify([d.batches, d.total]);
    if (!alive() || now === known) return;
    known = now;
    const open = new Set([...box.querySelectorAll("details[open]")].map(e => e.id));
    redraw(box, f.device ? h("p", null, "Only one device. ", h("a", {href: "#/glpi/history"}, "Show all")) : null, d.batches.length ? d.batches.map(b => h("details", {class: "panel", id: "g-" + b.batch, open: open.has("g-" + b.batch)}, h("summary", null, `${when(b.time)}: ${plural(b.values, "value")} at ${plural(b.devices, "device")}, by ${b.who}`, b.undone ? h("span", {class: "badge inline"}, statusIcon("stopped", 16), b.undone === b.values ? "Undone" : `${b.undone} undone`) : null),
      table(["Device", "Field", "Before", "After", "Actions"], b.rows.map(r => [h("a", {href: "#/devices/" + r.device}, r.name), r.label, value(r.before), value(r.after), r.undone ? h("span", {class: "dim"}, `Undone by ${r.undone_by}, ${when(r.undone)}`) : d.may ? confirmButton("Undo", "Undo it?", () => undo({ids: [r.id]}), {"aria-label": `Undo ${r.label} of ${r.name}`}) : ""]), {label: "Changes"}),
      b.values > b.rows.length ? h("p", {class: "dim"}, `Only the first ${b.rows.length} are shown.`) : null, d.may && b.undone < b.values ? h("div", {class: "row"}, confirmButton("Undo all of it", `Undo ${plural(b.values - b.undone, "value")}?`, () => undo({batch: b.batch}))) : null)) : h("p", null, "Nothing has been taken over yet."), pager(d, page => { f.page = page; known = ""; load().catch(failure(error)); }));
  }
  state.leave = poll(load, 15000, failure(error));
}

// --- Settings > Connections > GLPI -----------------------------------------------------------------------------------------------
extend("glpi", async () => ({
  after: (d, read, act) => {
    const f = d.fields.find(x => x.key === "address"), uri = h("input", {id: "k-glpi-redirect", readOnly: true, class: "mono", "aria-describedby": "k-glpi-redirect-help", onfocus: ev => ev.currentTarget.select()}), error = errorLine(), warn = h("p", {class: "row nowrap start"}, statusIcon("attention", 20), h("span", null, "This address of NetMedic has no encryption (https://). The code that GLPI sends back could be read on the way. It is worth nothing without the client secret and a second value that stays on this server, but HTTPS is better."));
    if (!f.value) f.value = location.origin;
    const show = address => { const a = address.trim().replace(/\/+$/, ""); uri.value = a + d.callback; warn.hidden = !/^http:/i.test(a) || /^http:\/\/(localhost|127\.|\[::1\])/i.test(a); };
    show(f.value);
    const go = button(d.connected ? "Connect to GLPI again" : "Connect to GLPI", "arrow", async () => {
      go.disabled = true; error.textContent = "";
      try { location.href = (await api("/api/connections/glpi/connect", {body: {settings: read(), origin: location.origin}})).go; } catch (e) { error.textContent = e.message; go.disabled = false; }
    }, {class: "primary"});
    return {oauth: h("div", {class: "inset stack"}, h("div", {class: "field wide"}, h("label", {htmlFor: "k-glpi-redirect"}, "Redirect URI for the OAuth client in GLPI"), h("div", {class: "row nowrap"}, uri, button("Copy", null, ev => copy(uri.value, ev.currentTarget))), h("small", {id: "k-glpi-redirect-help"}, "Copy it into the OAuth client in GLPI exactly as it is.")), warn,
      h("p", {class: "row nowrap start"}, statusIcon(d.connected ? "healthy" : "untested", 20), h("span", null, d.connected ? `NetMedic has access to GLPI${d.info && d.info.user && d.info.way === "v2" ? ` as ${d.info.user}` : ""}. It renews it by itself.` : "Not connected yet.")), error,
      h("div", {class: "row"}, go, d.connected ? confirmButton("Disconnect", "Take the access away from NetMedic?", () => act(() => api("/api/connections/glpi/disconnect", {body: {}}), "Disconnected")) : null, h("span", {class: "dim"}, "It saves these settings, and opens GLPI."))),
      typed: ev => { if (ev.target.id === "k-glpi-address") show(ev.target.value); }};
  },
  below: async d => {
    const i = d.info || {};
    return d.on && i.assets !== undefined ? [h("section", {class: "panel"}, h("h2", null, "What was read"), h("dl", {class: "kv"}, [["Assets", `${i.assets}${i.left_out ? ` (${i.left_out} more are left out)` : ""}`], ["Belong to a device", String(i.linked)], ["To look at", `${i.possible} possible, ${plural(i.conflicts, "conflict")}`], ["GLPI", [i.version && "version " + i.version, i.way === "v1" ? "older API" : `new API ${i.api || ""}`].filter(Boolean).join(", ")], ["Signed in as", [i.user, i.profile && `profile ${i.profile}`].filter(Boolean).join(", ")],
      ["Network addresses", i.addresses && (i.addresses.problem || `Read ${ago(i.addresses.worked, d.now)}`)], ["Rights in GLPI", i.reads_only === true ? "Can only read assets" : i.reads_only === false ? "Could change assets. NetMedic never does, but a user who can only read is safer" : "GLPI does not say what this user may do. Check it in GLPI"], ["Not readable for this user", (i.hidden || []).join(", ")]].filter(r => r[1]).map(([k, v]) => [h("dt", null, k), h("dd", null, v)])), i.cut ? h("p", {class: "dim"}, "GLPI has more assets than NetMedic reads. Choose entities, locations or kinds above.") : null, h("div", {class: "row"}, linkButton("Compare with the devices", "compare", "#/glpi"), linkButton("Import assets", "archive", "#/glpi/import"), linkButton("Network Repair", "tools", "#/glpi/repair")))] : [];
  },
}));

async function phones(main) {
  frame(main, "glpi/phones", "Join imported VoIP phones to recent discoveries on a dedicated static IP network.");
  const path = "/api/glpi/phones", error = errorLine(), info = h("div"), result = h("div", {role: "status"});
  const box = h("input", {id: "voice-net", placeholder: "172.16.64.0/24", autocomplete: "off"});
  const post = (action, body) => api(path + "/" + action, {body});
  let current;
  function show(s) {
    current = s;
    const disable = button("Disable automatic matching", null, async () => {
      try { show(await post("disable", {})); result.replaceChildren(); }
      catch (e) { failure(error)(e); }
    });
    redraw(info, h("div", {class: "row"}, s.subnet ? "Automatic matching " + (s.associate ? "enabled for " : "paused for ") + s.subnet : "Automatic static IP matching is off.", s.subnet && disable));
  }
  const preview = button("Preview phones", "compare", async () => {
    const subnet = box.value.trim();
    preview.disabled = box.disabled = true;
    result.replaceChildren();
    error.textContent = "";
    try {
      const {rows} = await post("preview", {subnet});
      if (!rows.length) { result.textContent = "No eligible pairs. Check the last GLPI sync, scan time and subnet."; return; }
      const auto = h("input", {type: "checkbox"});
      const selected = () => rows.filter((r, i) => checks[i].checked).map(r => r.mark);
      function update() {
        const n = selected().length;
        apply.disabled = !n;
        apply.textContent = "Confirm " + plural(n, "phone");
      }
      const checks = rows.map(r => h("input", {type: "checkbox", "aria-label": "Select " + r.ip, onchange: update}));
      const select = on => () => { checks.forEach(c => { c.checked = on; }); update(); };
      const apply = button("Confirm", null, async () => {
        const marks = selected();
        if (!marks.length) return;
        preview.disabled = box.disabled = true;
        result.inert = true;
        error.textContent = "";
        try {
          const x = await post("apply", {subnet, marks, auto: auto.checked});
          show(x);
          result.replaceChildren(h("p", null, "Joined " + x.count + " phones. Skipped " + x.skipped + " changed pairs. " +
            (x.batch ? "Batch " + x.batch + ". " : "") + (x.skipped ? "Review a fresh preview. Automatic settings were left unchanged." : "")),
            linkButton("Review or undo in Changes", "history", "#/glpi/history"));
        } catch (e) { failure(error)(e); }
        finally { result.inert = preview.disabled = box.disabled = false; }
      }, {class: "primary"});
      update();
      redraw(result, h("section", {class: "panel stack"}, h("h2", null, rows.length + " eligible pairs across all pages"),
        h("p", null, "Verify extension assignments against your phone system. Confirmation keeps the imported phone and removes the separate discovery."),
        current.associate && h("label", {class: "plaincheck"}, auto, "After successful confirmation, automatically join future discoveries on " + subnet + " during GLPI sync. This replaces any previous subnet rule."),
        h("div", {class: "row"}, button("Select all", null, select(true)), button("Clear selection", null, select(false)), apply),
        table(["Select", "GLPI phone", "Location", "Static IP", "Scanned MAC", "Last seen"], rows.map((r, i) => [checks[i], r.name, r.location || "—", r.ip, r.mac || "—", when(r.last)]), {label: "Static phone preview"})));
    } catch (e) { failure(error)(e); }
    finally { preview.disabled = box.disabled = false; }
  });
  box.oninput = () => result.replaceChildren();
  preview.disabled = true;
  main.append(error, h("section", {class: "panel stack"}, info, h("p", null, "Only unique addresses seen within 24 hours qualify. Shared addresses and conflicting hardware stay out of this batch. A static IP alone cannot verify a handset."),
    h("div", {class: "row bottom"}, h("div", {class: "field"}, h("label", {htmlFor: "voice-net"}, "Private voice subnet (/20 to /30)"), box), preview)), result);
  try { show(await api(path)); box.value = current.subnet || ""; preview.disabled = false; }
  catch (e) { failure(error)(e); }
}
