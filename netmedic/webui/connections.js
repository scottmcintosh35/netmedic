// Settings > Connections: other systems, how NetMedic signs in there, and what it may do. A stored password never comes back to this page.
import {ago, api, button, check, choose, confirmButton, duration, errorLine, h, input, linkButton, loading, plural, say, state, statusIcon, table, when} from "/api.js";
import {preferences} from "/frame.js";
import {icon} from "/icons.js";

const PARTS = {
  wazuh: ["Wazuh", "shield", "Group repeated alerts by agent and problem, with optional agent and vulnerability snapshots."],
  zabbix: ["Zabbix", "gauge", "Show its problems here, take over its hosts, and send the measurements of NetMedic to it."],
  netbox: ["NetBox", "archive", "Take over devices from your inventory, and see where it differs from what is really there."],
  glpi: ["GLPI", "folder", "Compare your devices with the assets of your company, and take over who uses them, their model and their serial number."],
  pve: ["Proxmox VE", "server", "See your clusters, nodes, virtual machines, containers and Ceph. NetMedic only reads."],
  pbs: ["Proxmox Backup Server", "history", "See your backups, and which guest has none. NetMedic only reads."],
  meraki: ["Cisco Meraki", "wifi", "See your switches with every port, access points, firewalls, internet uplinks and clients. NetMedic only reads."],
  desk: ["Zoho Desk", "mail", "Make tickets from incidents and test results, and see how far they are."],
  snmp: ["SNMP", "local", "Read the ports and the health of switches, routers, UPSs and servers."],
  traps: ["SNMP traps", "bell", "Receive messages that devices send by themselves."],
  logs: ["Log messages", "report", "Receive the logs (syslog) of switches, firewalls and servers, and search all of them in one place."],
  traffic: ["Traffic by device", "chart", "Receive reports about the traffic (NetFlow, IPFIX, sFlow) and see which devices use the most."],
};
const EXTRA = {};
/** Another module adds something to the page of one connection. more() gives {before, below: (d, reload) => elements, after: (d, read, act) => {group: element}}. */
export const extend = (name, more) => { EXTRA[name] = more; };
export const stepList = steps => h("ul", {class: "plainlist", role: "status"}, steps.map(x => h("li", {class: "row nowrap start"}, statusIcon(x.ok === true ? "healthy" : x.ok === false ? "problem" : "untested", 20), h("span", null, x.text))));
export const stateBadge = x => h("span", {class: "badge " + (x.status === "untested" ? "" : x.status)}, statusIcon(x.status, 16), x.text);
/** When it last worked, and what is wrong if it does not. */
export const stateLine = (x, now) => h("div", {class: "stack tight"}, h("div", {class: "row"}, stateBadge(x), x.worked ? h("span", {class: "dim", title: when(x.worked)}, `${["traps", "logs", "traffic"].includes(x.id) ? "Last message" : "Last successful"}: ${ago(x.worked, now)}`) : x.on && x.status !== "healthy" ? h("span", {class: "dim"}, "It has not worked yet") : null), x.error && h("p", {class: "error"}, x.error));

/** Which location a network of another system belongs to. */
function places(f, id, read) {
  const box = h("div", {class: "stack"}), rows = [], all = [...f.choices, ...f.value.filter(r => !f.choices.some(([k]) => k === r.net)).map(r => [r.net, r.net])];
  const add = r => { const net = h("select", {"aria-label": "Network"}, [["", "Choose…"], ...all].map(([k, t]) => h("option", {value: k, selected: k === r.net}, t))), place = h("input", {value: r.place, maxLength: 60, "aria-label": "Location"}), row = {read: () => ({net: net.value, place: place.value.trim()})};
    row.box = h("div", {class: "row"}, net, h("span", null, "belongs to"), place, button("Remove", null, () => { rows.splice(rows.indexOf(row), 1); row.box.remove(); })); rows.push(row); box.append(row.box); return net; };
  f.value.forEach(add); read[f.key] = () => rows.map(r => r.read()).filter(r => r.net || r.place);
  return h("div", {class: "field wide", id}, h("b", null, f.label), h("small", null, f.help), box, all.length ? h("div", {class: "row"}, button("Add a network", "plus", () => add({net: "", place: ""}).focus())) : h("p", {class: "dim"}, "There is nothing to choose from yet."));
}
/** Rules, one below the other: a condition, and what it sets. */
function rules(f, id, read) {
  const box = h("div", {class: "stack"}), rows = [], c = f.choices, name = Object.fromEntries(c.by);
  const lists = ["place", "department"].map(k => h("datalist", {id: `${id}-${k}`}, c[k].map(([v]) => h("option", {value: v})))), more = ["priority", "category"].map(k => h("datalist", {id: `${id}-${k}`}, c[k].map(([v]) => h("option", {value: v}))));
  const labelled = (text, e) => h("label", {class: "field"}, h("span", null, text), e);
  function add(r) {
    const by = h("select", null, c.by.map(([k, t]) => h("option", {value: k, selected: k === r.by}, t))), is = h("span"), agent = h("select", null, [["", "No change"], ...c.agent].map(([k, t]) => h("option", {value: k, selected: k === r.agent}, t))), priority = h("input", {value: r.priority, maxLength: 200, placeholder: "No change"}), category = h("input", {value: r.category, maxLength: 200, placeholder: "No change"}), row = {};
    priority.setAttribute("list", `${id}-priority`); category.setAttribute("list", `${id}-category`);
    let what;
    const sync = now => { what = by.value === "kind" ? h("select", {"aria-label": name.kind}, c.kind.map(([k, t]) => h("option", {value: k, selected: k === now}, t))) : h("input", {value: now, maxLength: 200, "aria-label": name[by.value]}); if (by.value !== "kind") what.setAttribute("list", `${id}-${by.value}`); is.replaceChildren(what); };
    by.addEventListener("change", () => sync("")); sync(r.is);
    row.read = () => ({by: by.value, is: what.value.trim(), agent: agent.value, priority: priority.value.trim(), category: category.value.trim()});
    row.box = h("div", {class: "inset stack", role: "group", "aria-label": "Rule"}, h("div", {class: "fields"}, labelled("If the", by), labelled("is", is), labelled("Assigned to", agent), labelled("Priority", priority), labelled("Category", category)), h("div", {class: "row"}, button("Remove this rule", null, () => { rows.splice(rows.indexOf(row), 1); row.box.remove(); })));
    rows.push(row); box.append(row.box);
    return by;
  }
  f.value.forEach(add);
  read[f.key] = () => rows.map(r => r.read());
  return h("div", {class: "field wide", id}, h("b", null, f.label), h("small", null, f.help), box, lists, more, h("div", {class: "row"}, button("Add a rule", "plus", () => add({by: "place", is: "", agent: "", priority: "", category: ""}).focus())));
}

/** The fields of a connection. Returns {groups: elements, read: () => values}. devices: [[id, name]] for lists of devices. */
export function fieldsForm(d, devices = [], after = {}) {
  const read = {};
  const list = (f, id) => {
    const boxes = f.choices.map(([k, t]) => [k, h("input", {type: "checkbox", checked: f.value.includes(k)}), t]); read[f.key] = () => boxes.filter(b => b[1].checked).map(b => b[0]);
    return h("fieldset", {class: "wide", id}, h("legend", null, f.label), h("div", {class: "checks"}, boxes.map(([, e, t]) => h("label", {class: "plaincheck"}, e, t))), f.help && h("small", null, f.help));
  };
  const many = (f, id) => {
    const boxes = devices.map(([k, t]) => [k, h("input", {type: "checkbox", checked: f.value.includes(k), onchange: () => count()}), t]), gone = f.value.filter(v => !devices.some(([k]) => k === v)), text = h("summary"), count = () => { const n = boxes.filter(b => b[1].checked).length; text.textContent = `${f.label}: ${n ? plural(n, "device") : "none"}`; };
    read[f.key] = () => [...boxes.filter(b => b[1].checked).map(b => b[0]), ...gone]; count();
    return h("details", {class: "wide", id}, text, devices.length ? h("div", {class: "checks scroll tall"}, boxes.map(([, e, t]) => h("label", {class: "plaincheck"}, e, t))) : h("p", {class: "dim"}, "The list of devices is empty."), f.help && h("small", null, f.help));
  };
  const field = f => {
    const id = `k-${d.id}-${f.key}`;
    if (f.kind === "flag") { const [e, box] = check(id, f.label, f.value, f.help); read[f.key] = () => e.checked; return box; }
    if (f.kind === "many") return list(f, id);
    if (f.kind === "numbers") return many(f, id);
    if (f.kind === "choice") { const [e, box] = choose(id, f.label, f.choices.map(([v, t]) => [String(v), t]), String(f.value), f.help); read[f.key] = () => (f.choices.find(([v]) => String(v) === e.value) || [f.value])[0]; return box; }
    if (f.kind === "pick" && f.free) {
      const [e, box] = input(id, f.label, f.value, f.help, {maxLength: 200}); e.setAttribute("list", id + "-list"); box.append(h("datalist", {id: id + "-list"}, f.choices.map(([v]) => h("option", {value: v})))); read[f.key] = () => e.value.trim(); return box;
    }
    if (f.kind === "pick") { const [e, box] = choose(id, f.label, [["", f.choices.length ? "Not chosen" : "Nothing to choose from yet"], ...(f.value && !f.choices.some(([v]) => v === f.value) ? [[f.value, f.value]] : []), ...f.choices], f.value, f.help); read[f.key] = () => e.value; return box; }
    if (f.kind === "picks") {
      const all = [...f.choices, ...f.value.filter(v => !f.choices.some(([k]) => k === v)).map(v => [v, v])], boxes = all.map(([k, t]) => [k, h("input", {type: "checkbox", checked: f.value.includes(k), onchange: () => count()}), t]), text = h("summary"), chosen = () => boxes.filter(b => b[1].checked).map(b => b[0]), count = () => { text.textContent = `${f.label}: ${chosen().length ? chosen().length + " chosen" : "none"}`; };
      read[f.key] = chosen; count();
      return h("details", {class: "wide", id}, text, all.length ? h("div", {class: "checks scroll tall"}, boxes.map(([, e, t]) => h("label", {class: "plaincheck"}, e, t))) : h("p", {class: "dim"}, "There is nothing to choose from yet."), f.help && h("small", null, f.help));
    }
    if (f.kind === "rules" && Array.isArray(f.choices)) return places(f, id, read);
    if (f.kind === "rules") return rules(f, id, read);
    if (f.kind === "secret" || f.kind === "key") {
      const [e, box] = input(id, f.label, "", f.help, {...(f.kind === "key" ? {rows: 4, class: "mono"} : {type: "password", autocomplete: "new-password", maxLength: 1000}), placeholder: f.set ? "Stored. Leave it empty to keep it." : f.kind === "key" ? "-----BEGIN PRIVATE KEY-----" : ""}), drop = h("input", {type: "checkbox", onchange: () => { e.disabled = drop.checked; }});
      if (f.set) box.append(h("label", {class: "plaincheck small"}, drop, "Delete the stored one"));
      if (f.kind === "key") box.classList.add("wide");
      read[f.key] = () => drop.checked ? null : e.value; return box;
    }
    if (f.kind === "pem" || f.kind === "text") { const [e, box] = input(id, f.label, f.value, f.help, {rows: f.kind === "pem" ? 4 : 3, class: f.kind === "pem" ? "mono" : null, placeholder: f.kind === "pem" ? "-----BEGIN CERTIFICATE-----" : ""}); if (f.kind === "pem") box.classList.add("wide"); read[f.key] = () => e.value.trim(); return box; }
    if (Array.isArray(f.value)) { const [e, box] = input(id, f.label, f.value.join("\n"), f.help, {rows: 3}); read[f.key] = () => e.value.split(/\n/).map(x => x.trim()).filter(Boolean); return box; }
    const [e, box] = input(id, f.label, f.value, f.help, {type: {number: "number", address: "url", url: "url"}[f.kind] || "text", ...(f.range ? {min: f.range[0], max: f.range[1]} : {}), ...(f.kind === "address" ? {placeholder: "https://"} : {})});
    read[f.key] = () => f.kind === "number" ? e.value === "" ? f.default : Number(e.value) : e.value.trim();
    return box;
  };
  const groups = d.groups.map(([g, title, text]) => { const mine = d.fields.filter(f => f.group === g); return mine.length ? h("section", {class: "panel", "data-group": g}, h("h2", null, title), text && h("p", {class: "dim"}, text), h("div", {class: "fields"}, mine.map(field)), after[g] || null) : null; }).filter(Boolean);
  /** Something new can be chosen: draw these fields again, with what is entered now. */
  const renew = other => { for (const f of other.fields.filter(x => x.kind === "picks" || x.kind === "rules" && Array.isArray(x.choices))) { const old = document.getElementById(`k-${d.id}-${f.key}`); if (old && f.choices.length) old.replaceWith(field({...f, value: read[f.key]()})); } };
  return {groups, renew, read: () => Object.fromEntries(Object.entries(read).map(([k, f]) => [k, f()]))};
}

export async function connections(box, query) {
  const wanted = query.get("show") || "", here = wanted in PARTS ? wanted : "", body = h("div", {class: "stack"}, loading()), error = errorLine();
  box.append(h("nav", {class: "tabs second", "aria-label": "Connections"}, [["", ["Overview"]], ...Object.entries(PARTS)].map(([id, [text]]) => h("a", {href: "#/settings/connections" + (id ? "?show=" + id : ""), "aria-current": id === here ? "page" : null}, text))), error, body);
  try { await (here === "pve" || here === "pbs" ? EXTRA[here](body) : here ? one(body, here) : overview(body)); } catch (e) { if (e.status !== 401) { error.textContent = e.message; body.replaceChildren(); } }
}
async function overview(box) {
  const d = await api("/api/connections/health"), known = Object.fromEntries(d.rows.map(x => [x.id, x])), worst = kind => { const mine = d.rows.filter(x => x.id.startsWith(kind + "-")); return mine.find(x => x.on && x.status === "problem") || mine.find(x => x.on && x.status === "attention") || mine.find(x => x.on) || {id: kind, on: mine.length > 0, status: "untested", text: "Turned off"}; }, used = d.rows.filter(x => x.on && x.syncs);
  known.pve = worst("pve"); known.pbs = worst("pbs");
  box.replaceChildren(h("p", null, "Everything here is optional and turned off until you set it up. NetMedic only reads from other systems until you allow it to write as well."),
    used.length ? h("section", {class: "panel", id: "linkhealth"}, h("h2", null, "Integration Health Center"), h("p", {class: "dim"}, "How each connection works right now, and what helps if it does not."), h("div", {class: "stack"}, used.map(x => healthOf(x, d, () => overview(box))))) : null,
    h("ul", {class: "linkcards"}, Object.entries(PARTS).filter(([id]) => known[id]).map(([id, [name, pic, text]]) => h("li", {class: "panel"}, h("div", {class: "row nowrap start"}, icon(pic, 26), h("div", {class: "stack tight grow"}, h("h2", null, name), h("p", {class: "dim"}, text), stateLine(known[id], d.now), h("div", {class: "row"}, linkButton(known[id].on ? "Settings" : "Set up", "settings", "#/settings/connections?show=" + id, {"aria-label": `${known[id].on ? "Settings" : "Set up"}: ${name}`}))))))));
}
/** GLPI: how complete the network information is, for each category. */
function addressNumbers(a) {
  const heads = [["assets", "Assets"], ["with_ip", "With IP"], ["with_mac", "With MAC"], ["missing_ip", "Without IP"], ["missing_mac", "Without MAC"], ["several", "Several interfaces"], ["ports", "Ports"], ["names", "Network names"], ["ips", "IP addresses"], ["same_ip", "Same IP twice"], ["same_mac", "Same MAC twice"], ["repaired", "Repaired"], ["review", "To review"]];
  return h("details", {open: !!a.problem, "data-addresses": ""}, h("summary", null, "Network addresses: ", a.problem || `read ${when(a.worked)}` + (a.seconds ? `, in ${duration(Math.max(1, a.seconds))}` : "")), a.kept ? h("p", null, "What was read before is still used.") : null,
    Object.keys(a.errors || {}).length ? h("ul", null, Object.entries(a.errors).map(([k, t]) => h("li", null, h("b", null, k), ": " + t))) : null, (a.groups || []).length ? table(["Category", ...heads.map(([, text]) => ({text, num: true}))], a.groups.map(g => [g.name, ...heads.map(([k]) => g[k])]), {label: "Network addresses", class: "numbers"}) : null,
    h("div", {class: "row"}, linkButton("Network Repair", "tools", "#/glpi/repair")));
}
/** Cisco Meraki: how much of the API is used, what was read when, and what is joined. */
function cloudNumbers(c, now) {
  const num = text => ({text, num: true}), u = c.usage, refused = c.jobs.filter(j => j.refused), old = c.jobs.filter(j => j.old || j.failed), n = v => v === null || v === undefined ? "–" : String(v);
  return h("details", {open: refused.length > 0, "data-cloud": ""}, h("summary", null, "Requests and what was read: ", old.length ? plural(old.length, "kind") + " of information not up to date" : "everything is up to date"),
    h("dl", {class: "facts"}, [["Organizations and networks", `${c.orgs}, ${c.nets}`], ["Devices", c.devices], ["Joined with devices of NetMedic", `${c.joined} of ${c.devices}`], ["Switch ports", c.ports], ["Clients online", c.clients], ["of them in the list of devices", c.known], ["Requests in 24 hours", u.day], ["Asked to wait", u.limited ? `${plural(u.limited, "time")}, ${duration(Math.max(1, u.waited))} in all` : "Never"], ["Requests that failed", u.bad], ["Limit of Meraki", c.wait > 0 ? `Waiting for ${Math.ceil(c.wait)} s` : "Not reached"]].map(([k, v]) => h("div", null, h("dt", null, k), h("dd", null, String(v))))),
    c.notes.length ? h("ul", null, c.notes.map(t => h("li", null, t))) : null,
    table(["Information", "Last read", num("Read for"), num("Entries"), "Result"], c.jobs.map(j => [j.title, j.worked ? ago(j.worked, now) : "Never", n(j.places), n(j.got), h("span", {class: "row nowrap start"}, statusIcon(j.failed ? "attention" : j.old ? "attention" : j.worked ? "healthy" : "untested", 18), h("span", null, j.refused ? `The key may not read this. ${j.error}` : j.failed ? j.error : j.old ? "Out of date" : j.worked ? "It worked" : "Not read yet"))]), {label: "What was read"}),
    h("div", {class: "row"}, linkButton("Devices to check", "compare", "#/meraki/review")));
}
/** One connection in the Integration Health Center. */
function healthOf(x, d, again) {
  const error = errorLine(), out = h("div"), n = v => v === null || v === undefined ? "–" : String(v), certificate = x.certificate;
  const facts = [["Last successful synchronization", x.worked ? when(x.worked) : "Never"], ["Next one", x.busy ? "Running now" : x.next ? when(x.next) : "Soon"], ["It took", x.seconds === null || x.seconds === undefined ? "–" : duration(Math.max(1, x.seconds))],
    ["Records read", n(x.got)], ["Changed by it", n(x.changed)], ["Access", h("span", null, x.access, h("span", {class: "dim small"}, x.writes ? " (reads and writes)" : " (reads only)"))],
    ["Certificate", certificate ? h("span", {class: "row nowrap"}, statusIcon(certificate.status, 18), h("span", null, certificate.text, certificate.end && h("span", {class: "dim small"}, h("br"), "until " + when(certificate.end) + (certificate.issuer ? ", from " + certificate.issuer : "")))) : "–"], ["Failures in a row", n(x.failures)]];
  const test = x.testable && button("Test Connection", "pulse", async ev => {
    const b = ev.currentTarget; b.disabled = true; error.textContent = ""; out.replaceChildren(h("p", {class: "row", role: "status"}, statusIcon("running", 18), "Trying…"));
    try { out.replaceChildren(stepList((await api(`/api/connections/${x.id}/test`, {body: {}})).steps)); } catch (e) { out.replaceChildren(); error.textContent = e.message; }
    b.disabled = false;
  }), sync = button("Synchronize Now", "again", async ev => {
    const b = ev.currentTarget; b.disabled = true; error.textContent = "";
    try { await api(`/api/connections/${x.id}/now`, {body: {}}); say("Asked for new data"); await new Promise(ok => { setTimeout(ok, 1500); }); if (b.isConnected) await again(); } catch (e) { error.textContent = e.message; b.disabled = false; }
  });
  return h("article", {class: "linkhealth stack", "data-link": x.id, "aria-label": x.title}, h("div", {class: "row spread"}, h("h3", null, x.title), h("span", {class: "row"}, x.stale && h("span", {class: "badge attention"}, "Out of date"), stateLine(x, d.now))),
    x.cause ? h("div", {class: "notebox attention"}, h("p", null, h("b", null, x.cause + ". "), x.error), h("ul", null, x.advice.map(a => h("li", null, a)))) : x.advice.length ? h("p", null, x.advice.join(" ")) : null,
    h("dl", {class: "facts"}, facts.map(([k, v]) => h("div", null, h("dt", null, k), h("dd", null, v)))),
    x.addresses ? addressNumbers(x.addresses) : null, x.cloud ? cloudNumbers(x.cloud, d.now) : null, d.may ? h("div", {class: "row"}, sync, test) : null, error, out,
    x.rounds.length ? h("details", null, h("summary", null, "The last synchronizations"), table(["When", {text: "Took", num: true}, {text: "Records", num: true}, {text: "Changed", num: true}, "Result"], x.rounds.map(r => [when(r.time), duration(Math.max(1, r.seconds)), n(r.got), n(r.changed), r.error ? h("span", {class: "error"}, r.error) : "It worked"]))) : null);
}
async function one(box, name) {
  let d = await api("/api/connections/" + name);
  const devices = d.fields.some(f => f.kind === "numbers") ? (await api("/api/devices?brief=1")).devices.filter(x => x.state === "known").map(x => [x.id, x.name]) : [];
  const more = EXTRA[name] ? await EXTRA[name]() : null;
  async function show(said) {
    const error = errorLine(), done = h("span", {class: "saved", role: "status"}, said || ""), out = h("div"), after = more && more.after ? more.after(d, () => form.read(), (job, text) => act(job, text)) : {}, form = fieldsForm(d, devices, after), save = h("button", {class: "primary"}, "Save settings"), head = h("section", {class: "panel"}, h("h2", null, PARTS[name][0]), h("p", {class: "dim"}, PARTS[name][2]), stateLine(d, d.now));
    const act = async (job, text) => { error.textContent = done.textContent = ""; save.disabled = true; try { d = await job(); state.me = await api("/api/session"); preferences.apply(); await show(text); say(text); } catch (e) { error.textContent = e.message; } save.disabled = false; };
    const test = d.testable && button("Test Connection", "pulse", async ev => {
      const b = ev.currentTarget; b.disabled = true; error.textContent = ""; out.replaceChildren(h("p", {class: "row", role: "status"}, statusIcon("running", 18), "Trying…"));
      try { out.replaceChildren(h("section", {class: "panel"}, h("h2", null, "Result of the test"), stepList((await api(`/api/connections/${name}/test`, {body: form.read()})).steps))); if (name === "meraki") form.renew(await api("/api/connections/" + name)); } catch (e) { out.replaceChildren(h("p", {class: "error", role: "alert"}, e.message)); }
      b.disabled = false;
    });
    const f = h("form", {class: "stack", novalidate: true}, form.groups, h("div", {class: "savebar"}, save, test, d.syncs && d.on ? button("Synchronize now", "again", () => act(async () => { await api(`/api/connections/${name}/now`, {body: {}}); await new Promise(ok => { setTimeout(ok, 1500); }); return api("/api/connections/" + name); }, "Asked for new data")) : null, d.on || d.fields.some(x => x.set) ? confirmButton("Delete the settings", ["traps", "logs"].includes(name) ? "Turn it off and delete them and all stored messages?" : "Turn it off and delete them?", () => act(() => api("/api/connections/" + name, {method: "DELETE"}), "Deleted")) : null, done, error));
    f.addEventListener("submit", ev => { ev.preventDefault(); act(() => api("/api/connections/" + name, {body: form.read()}), "Saved"); });
    f.addEventListener("input", ev => { done.textContent = ""; if (after.typed) after.typed(ev); });
    box.replaceChildren(head, more && more.before ? h("div", {class: "stack"}, await more.before(d, x => { d = x; return show("Saved"); })) : "", f, out, more && more.below ? h("div", {class: "stack"}, await more.below(d, x => { d = x; return show("Saved"); })) : "", d.writes ? await changes(name) : "");
  }
  await show();
}
/** Everything that NetMedic wrote to this system. */
async function changes(name) {
  const d = await api(`/api/connections/${name}/changes`);
  return h("details", {class: "panel"}, h("summary", null, `What NetMedic changed there (${d.changes.length})`), d.changes.length ? table(["When", "Who", "What", "Result"], d.changes.map(x => [when(x.time), x.who, h("span", null, h("b", null, x.action), h("br"), x.target, x.before || x.after ? h("span", {class: "dim small"}, h("br"), [x.before && "before: " + x.before, x.after && "after: " + x.after].filter(Boolean).join(" · ")) : null), h("span", {class: "row nowrap start"}, statusIcon(x.ok ? "healthy" : "problem", 18), h("span", null, x.ok ? "Done" : x.detail || "Failed"))]), {label: "Changes"}) : h("p", {class: "dim"}, "Nothing yet."));
}

// --- SNMP: how to sign in at the devices -------------------------------------------------------------------------------
extend("snmp", async () => ({
  below: async (d, reload) => {
    const error = errorLine(), editor = h("div"), versions = {1: "Version 1", "2c": "Version 2c", 3: "Version 3"}, protect = p => p.version !== "3" ? "Not protected" : p.priv ? "Signed and encrypted" : p.auth ? "Signed, not encrypted" : "Not protected";
    const edit = p => { const f = profileForm(d, p, async (body, id) => { reload(await api("/api/connections/snmp/profiles" + (id ? "/" + id : ""), {body})); }, () => editor.replaceChildren()); editor.replaceChildren(f); f.scrollIntoView({block: "nearest"}); f.first.focus({preventScroll: true}); };
    return [h("section", {class: "panel"}, h("div", {class: "row spread"}, h("h2", null, "Saved access"), button("Add access", "plus", () => edit({}))), h("p", {class: "dim"}, "How NetMedic signs in at the devices. Use version 3 with encryption where a device knows it. A password is never shown again after it was saved."), error,
      d.profiles.length ? table(["Name", "Version", "Protection", "Actions"], d.profiles.map(p => [h("b", null, p.name), versions[p.version] + (p.user ? `, user ${p.user}` : ""), h("span", {class: "row nowrap start"}, statusIcon(p.priv ? "healthy" : "attention", 18), h("span", null, protect(p), p.hint && h("span", {class: "dim small"}, h("br"), p.hint))),
        h("div", {class: "row"}, h("button", {type: "button", "aria-label": "Change " + p.name, onclick: () => edit(p)}, "Change"), confirmButton("Delete", "Delete it?", async () => { error.textContent = ""; try { reload(await api("/api/connections/snmp/profiles/" + p.id, {method: "DELETE"})); } catch (e) { error.textContent = e.message; } }, {"aria-label": "Delete " + p.name}))]), {label: "Saved access"}) : h("p", null, "None yet. Add one, then choose it on the page of a device."), editor),
    h("section", {class: "panel"}, h("h2", null, "Devices that are read"), d.blind && h("p", {class: "row nowrap start"}, statusIcon("attention", 20), h("span", null, `The network cards of this server cannot be read: ${d.blind}. The devices are read as usual. Only an outage of devices behind a port is not linked to that port by itself.`)), d.devices.length ? table(["Device", "Access", "Last successful", "State"], d.devices.map(x => [h("a", {href: `#/devices/${x.id}/ports`}, x.name), (d.profiles.find(p => p.id === x.profile) || {name: "Deleted"}).name, x.worked ? ago(x.worked, d.now) : "Never", !x.on ? "Paused" : x.error ? h("span", {class: "row nowrap start"}, statusIcon("problem", 18), h("span", null, x.error)) : x.worked ? h("span", {class: "row nowrap start"}, statusIcon("healthy", 18), "Works") : "Not read yet"]), {label: "Devices"})
      : h("p", null, "None yet. Open a device in the ", h("a", {href: "#/devices"}, "list of devices"), " and choose \"Ports and health\"."))];
  },
}));
export function profileForm(d, p, save, cancel) {
  const bad = errorLine(), out = h("div"), ok = h("button", {class: "primary"}, "Save access"), stored = on => on ? "Stored. Leave it empty to keep it." : "", secret = (id, label, on, help) => input(id, label, "", help, {type: "password", autocomplete: "new-password", maxLength: 128, placeholder: stored(on)});
  const [name, fName] = input("p-name", "Name", p.name || "", "For example: Switches in the main office", {maxLength: 60}), [version, fVersion] = choose("p-version", "Version", [["3", "3 (signed and encrypted)"], ["2c", "2c (not protected)"], ["1", "1 (not protected, very old)"]], p.version || "3");
  const [community, fCommunity] = secret("p-community", "Community", p.community_set, "Whoever listens on the network can read it."), [user, fUser] = input("p-user", "User name", p.user || "", "", {maxLength: 32}), [auth, fAuth] = choose("p-auth", "Signing in", d.auth, p.auth ?? "sha256", "As set in the device. SHA-256 or longer is better than SHA-1 and MD5."), [authPassword, fAuthPassword] = secret("p-auth-password", "Password for signing in", p.auth_password_set, "At least 8 characters.");
  const [priv, fPriv] = choose("p-priv", "Encryption", d.library ? d.priv : d.priv.slice(0, 1), p.priv ?? (d.library ? "aes" : ""), d.library ? "Without it, everybody on the way can read along." : "The program library for encryption is missing on this server. The Docker image has it."), [privPassword, fPrivPassword] = secret("p-priv-password", "Password for encryption", p.priv_password_set, "At least 8 characters."), [context, fContext] = input("p-context", "Context", p.context || "", "Almost always empty.", {maxLength: 128});
  const [address, fAddress] = input("p-address", "Address of a device to try it with", "", "", {maxLength: 253}), [port, fPort] = input("p-port", "Port", 161, "", {type: "number", min: 1, max: 65535});
  const sync = () => { const three = version.value === "3"; fCommunity.hidden = three; for (const e of [fUser, fAuth, fContext]) e.hidden = !three; fAuthPassword.hidden = fPriv.hidden = !three || !auth.value; fPrivPassword.hidden = fPriv.hidden || !priv.value; };
  for (const e of [version, auth, priv]) e.addEventListener("change", sync);
  sync();
  const read = () => ({name: name.value.trim(), version: version.value, ...(version.value === "3" ? {user: user.value.trim(), auth: auth.value, auth_password: authPassword.value, priv: auth.value ? priv.value : "", priv_password: privPassword.value, context: context.value.trim()} : {community: community.value})});
  const test = button("Test Connection", "pulse", async () => {
    test.disabled = true; out.replaceChildren(h("p", {class: "row", role: "status"}, statusIcon("running", 18), "Trying…"));
    try { out.replaceChildren(stepList((await api("/api/connections/snmp/try", {body: {...(p.id ? {id: p.id} : {}), profile: read(), address: address.value.trim(), port: Number(port.value) || 161}})).steps)); } catch (e) { out.replaceChildren(h("p", {class: "error", role: "alert"}, e.message)); }
    test.disabled = false;
  });
  const f = h("form", {class: "inset stack", novalidate: true}, h("h3", null, p.id ? "Change " + p.name : "New access"), h("div", {class: "fields"}, fName, fVersion, fCommunity, fUser, fAuth, fAuthPassword, fPriv, fPrivPassword, fContext), h("div", {class: "row bottom"}, fAddress, h("div", {class: "narrow"}, fPort), test), out, bad, h("div", {class: "row"}, ok, button("Cancel", null, cancel)));
  f.addEventListener("submit", async ev => { ev.preventDefault(); ok.disabled = true; bad.textContent = ""; try { await save(read(), p.id); say("Saved"); } catch (e) { bad.textContent = e.message; ok.disabled = false; } });
  f.first = name;
  return f;
}
extend("traps", async () => ({below: async d => [h("section", {class: "panel"}, h("p", null, d.on ? [`${d.info.accepted} accepted and ${d.info.ignored} ignored since the start. `, h("a", {href: "#/traps"}, "Show the messages")] : "After you turn it on, the messages are at Monitoring > Traps."), h("p", {class: "dim"}, "Versions 1 and 2c do not prove who sent a message. So a trap never opens an incident by itself: it makes NetMedic look at the device at once, and that decides."))]}));
