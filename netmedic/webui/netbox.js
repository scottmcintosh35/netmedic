// NetBox: where the inventory differs from what NetMedic sees, both sides of one difference and what to do about it, and the entries that were read.
import {api, button, choose, confirmButton, deviceTabs, errorLine, h, input, pager, plural, poll, queryText, redraw, say, state, statusIcon, table, when} from "/api.js";
import {extend, stateLine} from "/connections.js";
import {icon} from "/icons.js";
import {importTable, pairTable} from "/importer.js";

const LOOK = {conflict: "problem", differs: "attention", outdated: "attention", unclear: "attention", undocumented: "untested", missing: "untested"};
const outside = (href, text) => h("a", {class: "button", href, target: "_blank", rel: "noopener noreferrer"}, icon("arrow", 18), h("span", null, text));
const value = v => v ? h("span", {class: "pre"}, v) : h("span", {class: "dim"}, "nothing");
export const netboxPage = (main, id, query) => id === "inventory" ? inventory(main, query) : id ? one(main, id) : list(main, query);

function frame(main, here, lead) {
  main.append(h("div", {class: "pagehead"}, h("h1", null, "NetBox"), h("p", {class: "lead"}, lead)), deviceTabs("netbox"), h("nav", {class: "tabs second", "aria-label": "NetBox"}, [["netbox", "Differences"], ["netbox/inventory", "Inventory"]].map(([k, t]) => h("a", {href: "#/" + k, "aria-current": k === here ? "page" : null}, t))));
}
const failure = error => e => { if (e.status !== 401) error.textContent = e.message; };

function list(main, query) {
  const f = {q: query.get("q") || "", kind: query.get("kind") || "", state: query.get("state") || "open", device: query.get("device") || "", page: 0}, error = errorLine(), top = h("section", {class: "panel"}), counts = h("div", {class: "row"}), filters = h("div", {class: "filters", role: "search"}), found = h("p", {class: "dim row spread", role: "status"}), rows = h("div");
  let known = "", built = false, wait;
  frame(main, "netbox", "Where your inventory and the network differ. Nothing is changed until somebody decides it here.");
  main.append(error, top, h("section", {class: "panel"}, filters, found, rows));
  const failed = failure(error), again = () => { f.page = 0; known = ""; load().catch(failed); };
  function build(d) {
    built = true;
    const search = h("input", {type: "search", id: "n-q", value: f.q, placeholder: "Name or value", autocomplete: "off", oninput: () => { clearTimeout(wait); wait = setTimeout(() => { f.q = search.value.trim(); again(); }, 300); }}), pick = (key, label, options) => { const [e, box] = choose("n-" + key, label, options, f[key]); e.addEventListener("change", () => { f[key] = e.value; again(); }); return box; };
    filters.append(h("div", {class: "field grow"}, h("label", {htmlFor: "n-q"}, "Search"), search), pick("kind", "Kind", [["", "All"], ...d.kinds]), pick("state", "State", d.stages));
  }
  async function load(alive = () => true) {
    const d = await api("/api/netbox" + queryText(f));
    if (!alive()) return;
    error.textContent = "";
    if (!built) build(d);
    const now = JSON.stringify([d.findings, d.state, d.counts, f, Math.floor(d.now / 60)]);
    if (now === known) return;
    known = now;
    redraw(counts, d.kinds.filter(([k]) => d.counts[k]).map(([k, t]) => h("span", {class: "badge " + (LOOK[k] === "untested" ? "" : LOOK[k])}, statusIcon(LOOK[k], 16), `${d.counts[k]} ${t}`)));
    redraw(top, stateLine(d.state, d.now), (d.state.info.hidden || []).length ? h("p", {class: "dim"}, `The token may not read: ${d.state.info.hidden.join(", ")}.`) : null, d.state.info.cut ? h("p", {class: "error"}, "NetBox has more entries than NetMedic reads. Choose sites, tenants or tags in the settings.") : null, counts);
    redraw(found, h("span", null, plural(d.total, "difference"), f.device && [" of one device. ", h("a", {href: "#/netbox"}, "Show all")]), d.total ? h("a", {class: "button", href: "/api/netbox/export" + queryText({q: f.q, kind: f.kind, state: f.state}), download: "netbox-differences.csv"}, icon("download", 18), h("span", null, "Export CSV")) : null);
    redraw(rows, d.findings.length ? table(["What", "Device or entry", "NetMedic", "NetBox", ...(f.state === "open" ? [] : ["Decided"])], d.findings.map(x => [h("span", {class: "row nowrap start"}, statusIcon(LOOK[x.kind], 20), h("span", null, h("a", {href: "#/netbox/" + x.id}, x.kind === "differs" ? x.field : x.title), h("span", {class: "dim small"}, h("br"), x.kind === "differs" ? "Different" : x.field))), x.name, value(x.ours), value(x.theirs), ...(f.state === "open" ? [] : [h("span", null, x.result || x.stage, h("span", {class: "dim small"}, h("br"), [x.by, x.decided && when(x.decided)].filter(Boolean).join(", ")))])]), {label: "Differences"})
      : h("p", {class: "row"}, d.compares && d.state.worked && f.state === "open" && !f.q && !f.kind ? [statusIcon("healthy", 20), "Your inventory and the network agree."] : !d.compares ? "Comparing is turned off in the settings." : d.state.worked ? "Nothing fits." : "Nothing has been read yet."), pager(d, p => { f.page = p; known = ""; load().catch(failed); }));
  }
  state.leave = poll(load, 15000, failed);
}

function one(main, id) {
  const error = errorLine(), head = h("div", {class: "pagehead"}, h("h1", null, "Difference")), box = h("section", {class: "panel"}, h("p", {class: "dim"}, "Loading…")), sides = h("section", {class: "panel"}), decide = h("section", {class: "panel"});
  main.append(h("nav", {class: "crumbs", "aria-label": "Way back"}, h("a", {href: "#/netbox"}, icon("back", 16), "All differences")), head, error, box, sides, decide);
  const act = async (body, b) => { error.textContent = ""; if (b) b.disabled = true; try { draw(await api("/api/netbox/" + id, {body})); say("Done"); window.scrollTo(0, 0); } catch (e) { error.textContent = e.message; if (b) b.disabled = false; error.scrollIntoView({block: "center"}); } };
  const steps = o => o.steps.length ? table(["What", "Now", "After that"], o.steps.map(([k, a, b]) => [k, value(a), h("b", null, value(b))]), {label: "What changes"}) : null;
  function option(o) {
    const card = (...inside) => h("div", {class: "inset stack"}, h("div", null, h("h3", null, o.label), h("p", {class: "dim"}, o.text)), ...inside);
    if (o.do === "create") return card(create(o.form));
    if (o.do === "link") { const e = h("select", {id: "nb-link", "aria-label": "Entry in NetBox"}, o.choices.map(([k, t]) => h("option", {value: k}, t))); return card(o.choices.length ? h("div", {class: "row"}, e, button(o.label, "healthy", ev => act({do: "link", ref: e.value}, ev.currentTarget), {class: "primary"})) : h("p", null, "No entry fits any more. Synchronize again.")); }
    return card(steps(o), h("div", {class: "row"}, o.do === "write" ? confirmButton(o.label, "Change this entry in NetBox?", () => act({do: "write"}), {class: "primary"}) : button(o.label, "healthy", ev => act({do: o.do}, ev.currentTarget), {class: "primary"})));
  }
  function create(f) {
    const [name, fName] = input("nb-name", "Name", f.name, "", {maxLength: 64}), pick = (key, label, rows, now) => choose("nb-" + key, label, [["", "Choose"], ...rows], now || ""), [type, fType] = pick("type", "Device type", f.types), [role, fRole] = pick("role", "Role", f.roles, f.role), [site, fSite] = pick("site", "Site", f.sites, f.site), [tenant, fTenant] = choose("nb-tenant", "Tenant", [["", "None"], ...f.tenants], f.tenant);
    const [serial, fSerial] = input("nb-serial", "Serial number", "", "", {maxLength: 50}), [address, fAddress] = input("nb-address", "Address", f.address, "It becomes the main address. If you know the size of the network, add it, for example /24.", {maxLength: 60}), [nic, fNic] = input("nb-nic", "Its interface", "Management", "Is entered as well, because NetBox needs one for the address.", {maxLength: 64});
    const go = confirmButton("Enter it in NetBox", "Make this entry in NetBox?", () => act({do: "create", name: name.value.trim(), type: type.value, role: role.value, site: site.value, tenant: tenant.value, serial: serial.value.trim(), address: address.value.trim(), interface: nic.value.trim()}), {class: "primary"});
    return h("div", {class: "stack"}, f.types.length ? null : h("p", {class: "error"}, "NetMedic does not know any device type of NetBox. The token needs to view them; then synchronize again."), h("div", {class: "fields"}, fName, fType, fRole, fSite, fTenant, fSerial, fAddress, fNic), h("div", {class: "row"}, go));
  }
  function draw(d) {
    const f = d.finding, closed = !["open", "rejected"].includes(f.state);
    document.title = f.name + " - NetMedic";
    redraw(head, h("h1", null, f.name), h("p", {class: "dim"}, [f.title, f.field].filter(Boolean).join(" · ")));
    redraw(box, h("div", {class: "row"}, h("span", {class: "badge " + (closed || f.state === "rejected" ? "" : LOOK[f.kind] === "untested" ? "" : LOOK[f.kind])}, statusIcon(f.state === "done" || f.state === "solved" ? "healthy" : f.state === "rejected" ? "untested" : LOOK[f.kind], 16), f.stage), h("span", {class: "dim"}, "Found " + when(f.first))), h("p", null, f.text), f.result ? h("p", null, h("b", null, f.result), h("span", {class: "dim"}, ` ${[f.by, when(f.decided)].filter(Boolean).join(", ")}`)) : null,
      h("div", {class: "row"}, d.device ? h("a", {class: "button", href: "#/devices/" + d.device.id}, icon("server", 18), h("span", null, "The device")) : null, d.record ? outside(d.record.link, "Open in NetBox") : f.link ? outside(f.link, "Open in NetBox") : null));
    sides.hidden = !d.sides.length;
    redraw(sides, h("h2", null, "Both sides"), table(["", "NetMedic", "NetBox", ""], d.sides.map(([k, a, b, same]) => [k, value(a), value(b), same === true ? h("span", {class: "row nowrap start"}, statusIcon("healthy", 16), "Same") : same === false ? h("span", {class: "row nowrap start"}, statusIcon("attention", 16), "Different") : ""]), {label: "Both sides"}));
    decide.hidden = closed;
    redraw(decide, h("h2", null, "What do you want to do?"), !d.may ? h("p", null, "Only somebody with the permission \"Approve changes in NetBox and import from it\" can decide this.") : [
      f.kind === "conflict" ? h("p", null, "NetMedic does not change addresses that two devices claim. Find out which device really has it, and correct it at its place.") : null, d.options.map(option), !d.writes && ["differs", "outdated", "undocumented"].includes(f.kind) ? h("p", {class: "dim"}, "NetMedic may not change anything in NetBox. An administrator can allow it in the settings.") : null,
      h("div", {class: "row"}, f.state === "rejected" ? button("Open it again", "again", ev => act({do: "reopen"}, ev.currentTarget)) : button("Leave it as it is", "stopped", ev => act({do: "reject"}, ev.currentTarget), {title: "It is not shown again until one of the values changes"}))]);
  }
  api("/api/netbox/" + id).then(draw, failure(error));
}

const VIEWS = {
  record: ["Devices and machines", ["Name", "Address", "What it is", "Where", "Belongs to"], r => [name(r), h("span", {class: "mono"}, r.address || "–"), h("span", null, [r.role, [r.maker, r.model].filter(Boolean).join(" ")].filter(Boolean).join(", ") || "–", r.serial || r.asset ? h("span", {class: "dim small"}, h("br"), [r.serial && "Serial number " + r.serial, r.asset && "asset tag " + r.asset].filter(Boolean).join(", ")) : null), h("span", null, [r.site, r.room, r.rack && `rack ${r.rack}${r.position ? `, unit ${r.position}` : ""}`, r.cluster && "cluster " + r.cluster].filter(Boolean).join(", ") || "–"), r.department || "–"]],
  ip: ["IP addresses", ["Address", "Used by", "State"], r => [name(r, r.address), h("span", null, r.owner_name || "–", r.dns && h("span", {class: "dim small"}, h("br"), r.dns)), [r.status, r.role, r.vrf && "VRF " + r.vrf].filter(Boolean).join(", ")]],
  site: ["Sites", ["Name", "Region", "Address"], r => [name(r), r.region || "–", h("span", {class: "pre"}, r.address || "–")]],
  region: ["Regions", ["Name", "Part of"], r => [name(r), r.above || "–"]],
  tenant: ["Tenants", ["Name", "Group"], r => [name(r), r.group || "–"]],
  role: ["Roles", ["Name", "Description"], r => [name(r), r.text || "–"]],
};
const name = (r, text) => h("span", null, h("a", {href: r.link, target: "_blank", rel: "noopener noreferrer"}, text || r.name), r.state && r.state !== "Active" && h("span", {class: "badge inline"}, r.state), r.device ? h("span", {class: "small"}, h("br"), "Device here: ", h("a", {href: "#/devices/" + r.device}, r.device_name)) : null);
function inventory(main, query) {
  const f = {kind: VIEWS[query.get("kind")] ? query.get("kind") : "record", q: query.get("q") || "", page: 0}, error = errorLine(), top = h("section", {class: "panel"}), filters = h("div", {class: "filters", role: "search"}), rows = h("div"), found = h("p", {class: "dim", role: "status"});
  let wait;
  frame(main, "netbox/inventory", "What NetBox knows. NetMedic only shows it; each name opens the entry there.");
  const failed = failure(error), again = () => { f.page = 0; load().catch(failed); }, search = h("input", {type: "search", id: "n-iq", value: f.q, placeholder: "Name, address, model or serial number", autocomplete: "off", oninput: () => { clearTimeout(wait); wait = setTimeout(() => { f.q = search.value.trim(); again(); }, 300); }}), [kind, fKind] = choose("n-ikind", "Show", Object.entries(VIEWS).map(([k, [t]]) => [k, t]), f.kind);
  kind.addEventListener("change", () => { f.kind = kind.value; again(); });
  filters.append(h("div", {class: "field grow"}, h("label", {htmlFor: "n-iq"}, "Search"), search), fKind);
  main.append(error, top, h("section", {class: "panel"}, filters, found, rows));
  async function load(alive = () => true) {
    const d = await api("/api/netbox/records" + queryText(f));
    if (!alive() || d.kind !== f.kind) return;
    error.textContent = "";
    const [, columns, row] = VIEWS[d.kind];
    redraw(top, stateLine(d.state, d.now)); redraw(found, `${d.total} found`);
    redraw(rows, d.rows.length ? table(columns, d.rows.map(row), {label: VIEWS[d.kind][0]}) : h("p", null, d.state.worked ? "Nothing fits." : "Nothing has been read yet."), pager(d, p => { f.page = p; load().catch(failed); }));
  }
  state.leave = poll(load, 60000, failed);
}

// --- Settings > Connections > NetBox
extend("netbox", async () => ({below: async d => d.on ? [d.worked ? await importer() : h("section", {class: "panel"}, h("h2", null, "Import devices"), h("p", {class: "dim"}, "After the first synchronization you can take over devices here.")), pairTable("netbox", "entry", "Which entry is which device?")] : []}));
async function importer() {
  const c = await api("/api/connections/netbox/choices"), box = h("div"), error = errorLine(), picks = {}, one = (key, label, values) => { const [e, f] = choose("ni-" + key, label, [["", "All"], ...values.map(v => [v, v])], ""); picks[key] = e; return f; };
  const vms = h("input", {type: "checkbox", id: "ni-vms", checked: true}), go = button("Show the preview", "arrow", async () => {
    go.disabled = true; error.textContent = "";
    const want = {vms: vms.checked, ...Object.fromEntries(Object.entries(picks).filter(([, e]) => e.value).map(([k, e]) => [k, e.value]))};
    try { importTable(box, await api("/api/connections/netbox/preview", {body: want}), "entry", "Empty: as in NetBox.", body => api("/api/connections/netbox/import", {body: {want, ...body}})); } catch (e) { error.textContent = e.message; }
    go.disabled = false;
  }, {class: "primary"});
  return h("section", {class: "panel"}, h("h2", null, "Import devices"), h("p", {class: "dim"}, "Take over entries of NetBox into the list of devices. The site becomes the location, and the tenant becomes the department. You see first what will happen."), h("div", {class: "fields"}, one("site", "Site", c.sites), one("tenant", "Tenant", c.tenants), one("role", "Role", c.roles), one("tag", "Tag", c.tags), one("state", "State", c.states), h("div", {class: "check"}, vms, h("label", {htmlFor: "ni-vms"}, "Also virtual machines"))), h("div", {class: "row"}, go), error, box);
}
