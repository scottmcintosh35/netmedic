// Settings > Connections: other systems, how NetMedic signs in there, and what it may do. A stored password never comes back to this page.
import {ago, api, button, check, choose, confirmButton, errorLine, h, input, linkButton, plural, say, state, statusIcon, table, when} from "/api.js";
import {preferences} from "/app.js";
import {icon} from "/icons.js";

const PARTS = {
  zabbix: ["Zabbix", "gauge", "Show its problems here, take over its hosts, and send the measurements of NetMedic to it."],
  netbox: ["NetBox", "archive", "Take over devices from your inventory, and see where it differs from what is really there."],
  desk: ["Zoho Desk", "mail", "Make tickets from incidents and test results, and see how far they are."],
  snmp: ["SNMP", "local", "Read the ports and the health of switches, routers, UPSs and servers."],
  traps: ["SNMP traps", "bell", "Receive messages that devices send by themselves."],
};
const EXTRA = {};
/** Another module adds something to the page of one connection. more(d, reload) gives elements. */
export const extend = (name, more) => { EXTRA[name] = more; };
export const stepList = steps => h("ul", {class: "plainlist", role: "status"}, steps.map(x => h("li", {class: "row nowrap start"}, statusIcon(x.ok === true ? "healthy" : x.ok === false ? "problem" : "untested", 20), h("span", null, x.text))));
export const stateBadge = x => h("span", {class: "badge " + (x.status === "untested" ? "" : x.status)}, statusIcon(x.status, 16), x.text);
/** When it last worked, and what is wrong if it does not. */
export const stateLine = (x, now) => h("div", {class: "stack tight"}, h("div", {class: "row"}, stateBadge(x), x.worked ? h("span", {class: "dim", title: when(x.worked)}, `${x.id === "traps" ? "Last message" : "Last successful"}: ${ago(x.worked, now)}`) : x.on && x.status !== "healthy" ? h("span", {class: "dim"}, "It has not worked yet") : null), x.error && h("p", {class: "error"}, x.error));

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
    if (f.kind === "secret") {
      const [e, box] = input(id, f.label, "", f.help, {type: "password", autocomplete: "new-password", maxLength: 1000, placeholder: f.set ? "Stored. Leave it empty to keep it." : ""}), drop = h("input", {type: "checkbox", onchange: () => { e.disabled = drop.checked; }});
      if (f.set) box.append(h("label", {class: "plaincheck small"}, drop, "Delete the stored one"));
      read[f.key] = () => drop.checked ? null : e.value; return box;
    }
    if (f.kind === "pem" || f.kind === "text") { const [e, box] = input(id, f.label, f.value, f.help, {rows: f.kind === "pem" ? 4 : 3, class: f.kind === "pem" ? "mono" : null, placeholder: f.kind === "pem" ? "-----BEGIN CERTIFICATE-----" : ""}); if (f.kind === "pem") box.classList.add("wide"); read[f.key] = () => e.value.trim(); return box; }
    if (Array.isArray(f.value)) { const [e, box] = input(id, f.label, f.value.join("\n"), f.help, {rows: 3}); read[f.key] = () => e.value.split(/\n/).map(x => x.trim()).filter(Boolean); return box; }
    const [e, box] = input(id, f.label, f.value, f.help, {type: {number: "number", address: "url", url: "url"}[f.kind] || "text", ...(f.range ? {min: f.range[0], max: f.range[1]} : {}), ...(f.kind === "address" ? {placeholder: "https://"} : {})});
    read[f.key] = () => f.kind === "number" ? e.value === "" ? f.default : Number(e.value) : e.value.trim();
    return box;
  };
  const groups = d.groups.map(([g, title, text]) => { const mine = d.fields.filter(f => f.group === g); return mine.length ? h("section", {class: "panel", "data-group": g}, h("h2", null, title), text && h("p", {class: "dim"}, text), h("div", {class: "fields"}, mine.map(field)), after[g] || null) : null; }).filter(Boolean);
  return {groups, read: () => Object.fromEntries(Object.entries(read).map(([k, f]) => [k, f()]))};
}

export async function connections(box, query) {
  const wanted = query.get("show") || "", here = wanted in PARTS ? wanted : "", body = h("div", {class: "stack"}, h("p", {class: "dim"}, "Loading…")), error = errorLine();
  box.append(h("nav", {class: "tabs second", "aria-label": "Connections"}, [["", ["Overview"]], ...Object.entries(PARTS)].map(([id, [text]]) => h("a", {href: "#/settings/connections" + (id ? "?show=" + id : ""), "aria-current": id === here ? "page" : null}, text))), error, body);
  try { await (here ? one(body, here) : overview(body)); } catch (e) { if (e.status !== 401) { error.textContent = e.message; body.replaceChildren(); } }
}
async function overview(box) {
  const d = await api("/api/connections"), known = Object.fromEntries(d.connections.map(x => [x.id, x]));
  box.replaceChildren(h("p", null, "Everything here is optional and turned off until you set it up. NetMedic only reads from other systems until you allow it to write as well."),
    h("ul", {class: "linkcards"}, Object.entries(PARTS).filter(([id]) => known[id]).map(([id, [name, pic, text]]) => h("li", {class: "panel"}, h("div", {class: "row nowrap start"}, icon(pic, 26), h("div", {class: "stack tight grow"}, h("h2", null, name), h("p", {class: "dim"}, text), stateLine(known[id], d.now), h("div", {class: "row"}, linkButton(known[id].on ? "Settings" : "Set up", "settings", "#/settings/connections?show=" + id, {"aria-label": `${known[id].on ? "Settings" : "Set up"}: ${name}`}))))))));
}
async function one(box, name) {
  let d = await api("/api/connections/" + name);
  const devices = d.fields.some(f => f.kind === "numbers") ? (await api("/api/devices")).devices.filter(x => x.state === "known").map(x => [x.id, x.name]) : [];
  const more = EXTRA[name] ? await EXTRA[name]() : null;
  async function show(said) {
    const error = errorLine(), done = h("span", {class: "saved", role: "status"}, said || ""), out = h("div"), after = more && more.after ? more.after(d) : {}, form = fieldsForm(d, devices, after), save = h("button", {class: "primary"}, "Save settings"), head = h("section", {class: "panel"}, h("h2", null, PARTS[name][0]), h("p", {class: "dim"}, PARTS[name][2]), stateLine(d, d.now));
    const act = async (job, text) => { error.textContent = done.textContent = ""; save.disabled = true; try { d = await job(); state.me = await api("/api/session"); preferences.apply(); await show(text); say(text); } catch (e) { error.textContent = e.message; } save.disabled = false; };
    const test = d.testable && button("Test Connection", "pulse", async ev => {
      const b = ev.currentTarget; b.disabled = true; error.textContent = ""; out.replaceChildren(h("p", {class: "row", role: "status"}, statusIcon("running", 18), "Trying…"));
      try { out.replaceChildren(h("section", {class: "panel"}, h("h2", null, "Result of the test"), stepList((await api(`/api/connections/${name}/test`, {body: form.read()})).steps))); } catch (e) { out.replaceChildren(h("p", {class: "error", role: "alert"}, e.message)); }
      b.disabled = false;
    });
    const f = h("form", {class: "stack", novalidate: true}, form.groups, h("div", {class: "savebar"}, save, test, d.syncs && d.on ? button("Synchronize now", "again", () => act(async () => { await api(`/api/connections/${name}/now`, {body: {}}); await new Promise(ok => { setTimeout(ok, 1500); }); return api("/api/connections/" + name); }, "Asked for new data")) : null, d.on || d.fields.some(x => x.set) ? confirmButton("Delete the settings", "Turn it off and delete them?", () => act(() => api("/api/connections/" + name, {method: "DELETE"}), "Deleted")) : null, done, error));
    f.addEventListener("submit", ev => { ev.preventDefault(); act(() => api("/api/connections/" + name, {body: form.read()}), "Saved"); });
    f.addEventListener("input", () => { done.textContent = ""; });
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
    h("section", {class: "panel"}, h("h2", null, "Devices that are read"), d.devices.length ? table(["Device", "Access", "Last successful", "State"], d.devices.map(x => [h("a", {href: `#/devices/${x.id}/ports`}, x.name), (d.profiles.find(p => p.id === x.profile) || {name: "Deleted"}).name, x.worked ? ago(x.worked, d.now) : "Never", !x.on ? "Paused" : x.error ? h("span", {class: "row nowrap start"}, statusIcon("problem", 18), h("span", null, x.error)) : x.worked ? h("span", {class: "row nowrap start"}, statusIcon("healthy", 18), "Works") : "Not read yet"]), {label: "Devices"})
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
