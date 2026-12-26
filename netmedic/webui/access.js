// Who may use NetMedic: accounts, roles, directories, single sign-on, rules, open sessions and the access log.
import {ago, api, button, check, choose, confirmButton, copy, errorLine, h, input, linkButton, pager, plural, queryText, say, statusIcon, table, when} from "/api.js";

const PARTS = [["", "People", people], ["roles", "Roles", roles], ["directory", "Active Directory and LDAP", directory], ["sso", "Single sign-on", single], ["rules", "Rules", rules], ["sessions", "Sessions", sessions], ["log", "Access log", log]];
const KEPT = "It is stored. Leave this empty to keep it. For another server or account it has to be entered again.", FRESH = "It is stored on this server and never shown again.";
const HOW = {main: "Main password", own: "Account of NetMedic", directory: "Directory", sso: "Single sign-on"};

export async function access(box, query) {
  const here = PARTS.find(([id]) => id === (query.get("show") || "")) || PARTS[0], error = errorLine(), body = h("div", {class: "stack"});
  box.append(h("nav", {class: "tabs second", "aria-label": "Accounts and access"}, PARTS.map(([id, text]) => h("a", {href: "#/settings/accounts" + (id ? "?show=" + id : ""), "aria-current": id === here[0] ? "page" : null}, text))), error, body);
  try {
    const d = await api("/api/access");
    if (d.damaged) error.textContent = "The file with the roles and rules is damaged. The main password and the accounts work; everything else has to be set up again here.";
    await here[2](body, d, query);
  } catch (e) { if (e.status !== 401) error.textContent = e.message; }
}

// --- pieces ---------------------------------------------------------------------------------------------
/** A form that saves itself: read() gives what is sent to path, and then() gets the answer. */
function saving(path, kids, read, text = "Save", then = () => {}, more = []) {
  const bad = errorLine(), done = h("span", {class: "saved", role: "status"}), save = h("button", {class: "primary"}, text), form = h("form", {class: "stack", novalidate: true}, kids, h("div", {class: "savebar"}, save, more, done, bad));
  form.addEventListener("input", () => { done.textContent = ""; });
  form.addEventListener("submit", async ev => {
    ev.preventDefault(); save.disabled = true; bad.textContent = done.textContent = "";
    try { const d = await api(path, {body: read()}); done.textContent = "Saved"; await then(d); } catch (e) { bad.textContent = e.message; }
    save.disabled = false;
  });
  return form;
}
const lines = e => e.value.split(/[\n,;]+/).map(x => x.trim()).filter(Boolean);
const placeText = (d, sites) => !sites ? "All" : sites.map(x => (d.locations.find(l => l.id === x) || {name: "Location " + x + " (deleted)"}).name).join(", ");
/** Which locations somebody may see: [read, element]. With a single location there is nothing to choose. */
function places(d, sites, name, compact) {
  if (d.locations.length < 2 && !sites) return [() => null, null];
  const all = h("input", {type: "checkbox", checked: !sites, onchange: draw}), each = d.locations.map(l => [l.id, h("input", {type: "checkbox", checked: !sites || sites.includes(l.id), onchange: draw}), l.name]), summary = h("summary"), list = h("div", {class: "checks column"});
  list.append(h("label", {class: "plaincheck"}, all, "All locations, also new ones"), ...each.map(([, e, t]) => h("label", {class: "plaincheck"}, e, t)));
  function draw() { for (const [, e] of each) e.disabled = all.checked; const n = each.filter(x => x[1].checked).length; summary.textContent = all.checked ? "All locations" : n === 1 ? each.find(x => x[1].checked)[2] : plural(n, "location"); }
  draw();
  const read = () => all.checked ? null : each.filter(x => x[1].checked).map(x => x[0]);
  return [read, compact ? h("details", {class: "places", "aria-label": name}, summary, list) : h("fieldset", {class: "wide"}, h("legend", null, name), list, h("small", null, "Whoever is limited to other locations sees their incidents and calendar, but no tests, devices or monitoring of this one."))];
}
/** Rows of "this group gets this role": [read, element]. */
function groupRows(d, rows, fields, empty) {
  const list = h("div", {class: "grouprows"}), all = [];
  function add(g, focus) {
    const parts = fields.map(([key, label, holder]) => { const e = h("input", {value: g[key] || "", placeholder: holder, "aria-label": label, autocomplete: "off", spellcheck: false, class: key === "name" ? null : "mono"}); return [key, e]; });
    const role = h("select", {"aria-label": "Role"}, d.roles.map(r => h("option", {value: r.id, selected: r.id === (g.role || "standard")}, r.label))), [where, whereBox] = places(d, g.sites, "Locations", true);
    const row = h("div", {class: "grouprow"}, parts.map(p => p[1]), role, whereBox, h("div", {class: "row small"}, h("button", {type: "button", "aria-label": "Move up", title: "Move up", onclick: () => { const i = all.indexOf(item); if (i > 0) { all.splice(i, 1); all.splice(i - 1, 0, item); draw(); row.querySelector("button").focus(); } }}, "Up"),
      h("button", {type: "button", onclick: () => { all.splice(all.indexOf(item), 1); draw(); }}, "Remove")));
    const item = {row, read: () => { const sites = where(); return {...Object.fromEntries(parts.map(([k, e]) => [k, e.value.trim()])), role: role.value, ...(sites ? {sites} : {})}; }};
    all.push(item); draw(); if (focus) parts[0][1].focus();
  }
  const draw = () => list.replaceChildren(...(all.length ? all.map(x => x.row) : [h("p", {class: "dim"}, empty)]));
  rows.forEach(g => add(g)); draw();
  return [() => all.map(x => x.read()).filter(g => fields.some(([k]) => g[k])), h("div", {class: "stack tight"}, list, h("div", null, button("Add a group", "plus", () => add({}, true))))];
}
/** What a test has found, one line for each step. */
const steps = (d, list) => h("ul", {class: "plainlist"}, list.map(x => h("li", {class: "row nowrap start"}, statusIcon(x.ok ? "healthy" : "problem", 20), h("span", null, x.text, x.role_text ? h("b", null, `. Role: ${x.role_text}${x.sites ? ", only " + placeText(d, x.sites) : ""}`) : null))));
function tester(d, path, read, extra) {
  const out = h("div", {role: "status"}), b = button("Test it", "play", async () => {
    b.disabled = true; out.replaceChildren(h("p", {class: "dim"}, "Testing…"));
    try { out.replaceChildren(steps(d, (await api(path, {body: read()})).steps)); } catch (e) { out.replaceChildren(h("p", {class: "error"}, e.message)); }
    b.disabled = false;
  });
  return h("section", {class: "panel"}, h("h2", null, "Test"), h("p", {class: "dim"}, "With what is entered above, saved or not. Nothing is changed."), h("div", {class: "row bottom"}, extra, b), out);
}

// --- people -----------------------------------------------------------------------------------------------
async function people(box, d) {
  const error = errorLine(), list = h("div"), editor = h("div"), others = h("div");
  let a;
  box.append(h("section", {class: "panel"}, h("div", {class: "row spread"}, h("h2", null, "Accounts of NetMedic"), button("Add an account", "plus", () => edit({}), {class: "primary"})),
    h("p", {class: "dim"}, "Without accounts, everybody who knows the main password is an administrator. The main password always works and needs no second step, so keep it for emergencies."), error, list), editor, others);
  const label = id => (d.roles.find(r => r.id === id) || {label: "A role that no longer exists"}).label, today = new Date().toLocaleDateString("en-CA");
  async function load() {
    try { a = await api("/api/accounts"); } catch (e) { error.textContent = e.message; return; }
    error.textContent = a.damaged ? "The file with the accounts is damaged. Only the main password works until you save an account again." : "";
    const marks = x => [x.blocked && h("span", {class: "badge problem"}, "Blocked"), x.until && h("span", {class: "badge " + (x.until < today ? "problem" : "")}, (x.until < today ? "Ended " : "Until ") + x.until), x.second && h("span", {class: "badge healthy"}, "Second step"), x.change && h("span", {class: "badge"}, "Has to choose a password"), x.sites && h("span", {class: "badge"}, "Only " + placeText(d, x.sites))].filter(Boolean);
    list.replaceChildren(table(["Name", "Role", "Details", "Actions"], [["administrator", "Administrator (the main password)", "", ""], ...a.accounts.map(x => [x.name, label(x.role), h("div", {class: "row marks"}, marks(x)), h("div", {class: "row"},
      h("button", {type: "button", "aria-label": "Change " + x.name, onclick: () => edit(x)}, "Change"), x.second && confirmButton("Remove second step", "Remove it now?", async () => { await send({...more(x), second: false}, x.name + " can sign in with the password alone now"); }, {"aria-label": "Remove the second step of " + x.name}),
      confirmButton("Delete", "Delete for good?", async () => { try { await api("/api/accounts/" + encodeURIComponent(x.name), {method: "DELETE"}); } catch (e) { error.textContent = e.message; return; } load(); }, {"aria-label": "Delete " + x.name}))])], {label: "Accounts"}));
  }
  const more = x => ({name: x.name, role: x.role, sites: x.sites || null, until: x.until || "", blocked: !!x.blocked, change: !!x.change});
  async function send(body, words) { try { await api("/api/accounts", {body}); say(words); await load(); } catch (e) { error.textContent = e.message; } }
  function edit(x) {
    const bad = errorLine(), save = h("button", {class: "primary"}, "Save account"), [name, fName] = input("a-name", "Name", x.name || "", x.name ? "" : "What this person enters to sign in.", {required: true, maxLength: 40, disabled: !!x.name}), [role, fRole] = choose("a-role", "Role", d.roles.map(r => [r.id, r.label]), x.role || "standard", " "),
      [password, fPassword] = input("a-password", "Password", "", `At least ${d.rules.password_min} characters.${x.name ? " Leave it empty to keep the present one." : ""}`, {type: "password", autocomplete: "new-password"}), [until, fUntil] = input("a-until", "Last day", x.until || "", "Empty: no end. After this day the account no longer works.", {type: "date"}),
      [change, fChange] = check("a-change", "Has to choose a new password when signing in", x.name ? x.change : true, "Then only this person knows it."), [blocked, fBlocked] = check("a-blocked", "Blocked", x.blocked, "Cannot sign in, and open sessions end now."), [where, fWhere] = places(d, x.sites, "Locations");
    const about = () => { fRole.querySelector("small").textContent = (d.roles.find(r => r.id === role.value) || {}).help || ""; };
    role.addEventListener("change", about); about();
    const form = h("form", {class: "panel", novalidate: true}, h("h2", null, x.name ? "Change " + x.name : "Add an account"), h("div", {class: "fields"}, fName, fRole, fPassword, fUntil, fChange, x.name && fBlocked, fWhere), bad, h("div", {class: "row"}, save, button("Cancel", null, () => editor.replaceChildren())));
    form.addEventListener("submit", async ev => {
      ev.preventDefault(); save.disabled = true; bad.textContent = "";
      try { await api("/api/accounts", {body: {name: name.value.trim(), role: role.value, sites: where(), until: until.value, blocked: blocked.checked, change: change.checked, ...(password.value ? {password: password.value} : {})}}); editor.replaceChildren(); say("Saved"); await load(); } catch (e) { bad.textContent = e.message; save.disabled = false; }
    });
    editor.replaceChildren(form); form.scrollIntoView({block: "start"}); (x.name ? role : name).focus({preventScroll: true});
  }
  function drawBlocked() {
    if (!d.directory.on && !d.sso.on && !d.blocked.length) { others.replaceChildren(); return; }
    const bad = errorLine(), [name, fName] = input("b-name", "Name", "", "As it stands in the list of sessions, for example sam@example.com.", {maxLength: 200}), set = async (n, on) => { try { d = await api("/api/access/block", {body: {name: n, on}}); say(on ? "Blocked" : "Released"); drawBlocked(); } catch (e) { bad.textContent = e.message; } };
    others.replaceChildren(h("section", {class: "panel"}, h("h2", null, "People from a directory or single sign-on"), h("p", null, "They have no account here: their groups decide what they may do. A name can still be blocked for this NetMedic alone."),
      d.blocked.length ? table(["Blocked name", "Actions"], d.blocked.map(n => [h("span", {class: "mono"}, n), h("button", {type: "button", "aria-label": "Release " + n, onclick: () => set(n, false)}, "Release")]), {label: "Blocked names"}) : h("p", {class: "dim"}, "Nobody is blocked."),
      h("form", {class: "stack tight", novalidate: true, onsubmit: ev => { ev.preventDefault(); set(name.value.trim(), true); }}, fName, bad, h("div", null, h("button", null, "Block this name")))));
  }
  await load(); drawBlocked();
}

// --- roles ------------------------------------------------------------------------------------------------
async function roles(box, d) {
  const error = errorLine(), list = h("div", {class: "stack"}), editor = h("div"), names = Object.fromEntries(d.permissions.map(p => [p.id, p.label]));
  box.append(h("div", {class: "row spread"}, h("p", {class: "dim"}, "The three roles of NetMedic do not change. Make your own for everything in between."), button("Add a role", "plus", () => edit({can: []}), {class: "primary"})), error, editor, list);
  const draw = () => list.replaceChildren(...d.roles.map(r => h("section", {class: "panel"}, h("div", {class: "row spread start"}, h("div", null, h("h2", null, r.label), r.help && h("p", {class: "dim"}, r.help)), r.own ? h("div", {class: "row"}, h("button", {type: "button", "aria-label": "Change " + r.label, onclick: () => edit(r)}, "Change"),
    confirmButton("Delete", "Delete for good?", async () => { try { d = await api("/api/access/roles/" + r.id, {method: "DELETE"}); error.textContent = ""; draw(); } catch (e) { error.textContent = e.message; error.scrollIntoView({block: "center"}); } }, {"aria-label": "Delete " + r.label})) : h("span", {class: "badge"}, "Built in")),
    h("details", {open: r.own}, h("summary", null, `May do ${r.can.length} of ${d.permissions.length} things`), h("ul", null, r.can.map(c => h("li", null, names[c])))))));
  function edit(r) {
    const bad = errorLine(), save = h("button", {class: "primary"}, "Save role"), [name, fName] = input("r-name", "Name", r.label || "", "For example Help desk.", {required: true, maxLength: 40}), [text, fText] = input("r-text", "Description", r.help || "", "Optional.", {maxLength: 200}), chosen = new Set(r.chosen || []);
    const boxes = d.permissions.filter(p => p.own).map(p => [p, h("input", {type: "checkbox", value: p.id, checked: p.always || chosen.has(p.id), disabled: p.always, onchange: ev => { chosen[ev.target.checked ? "add" : "delete"](p.id); sync(); }})]);
    /** What a permission needs to make sense comes along with it. */
    function sync() {
      const needed = new Set(), walk = id => (d.permissions.find(p => p.id === id).needs || []).forEach(n => { if (!needed.has(n)) { needed.add(n); walk(n); } });
      chosen.forEach(walk);
      for (const [p, e] of boxes) if (!p.always) { e.checked = chosen.has(p.id) || needed.has(p.id); e.disabled = needed.has(p.id); }
    }
    sync();
    const form = h("form", {class: "panel", novalidate: true}, h("h2", null, r.id ? "Change " + r.label : "Add a role"), h("div", {class: "fields"}, fName, fText), h("fieldset", null, h("legend", null, "This role may"), h("div", {class: "checks column"}, boxes.map(([p, e]) => h("label", {class: "plaincheck"}, e, p.label))),
      h("small", null, "Gray entries are part of every role, or come along with another one. Accounts, backups and the setup stay with administrators: with them, somebody could give themselves every other right.")), bad, h("div", {class: "row"}, save, button("Cancel", null, () => editor.replaceChildren())));
    form.addEventListener("submit", async ev => {
      ev.preventDefault(); save.disabled = true; bad.textContent = "";
      try { d = await api("/api/access/roles", {body: {...(r.id ? {id: r.id} : {}), name: name.value.trim(), text: text.value.trim(), can: [...chosen]}}); editor.replaceChildren(); error.textContent = ""; say("Saved"); draw(); } catch (e) { bad.textContent = e.message; save.disabled = false; }
    });
    editor.replaceChildren(form); form.scrollIntoView({block: "start"}); name.focus({preventScroll: true});
  }
  draw();
}

// --- Active Directory and LDAP ----------------------------------------------------------------------------------
async function directory(box, d) {
  const c = d.directory, [on, fOn] = check("d-on", "People can sign in with their name and password of the directory", c.on, "Accounts of NetMedic and the main password go on working."), [kind, fKind] = choose("d-kind", "Kind", c.kinds, c.kind), [security, fSecurity] = choose("d-security", "Encryption", c.securities, c.security, "Passwords are never sent without encryption."),
    [servers, fServers] = input("d-servers", "Servers", c.servers.join("\n"), "One per line, as their certificate names them. If one does not answer, the next one is asked.", {rows: 2, placeholder: "dc1.example.com\ndc2.example.com"}), [ca, fCa] = input("d-ca", "Certificate of your authority", c.ca, "Only if the servers have certificates of your own authority: its certificate as text (PEM).", {rows: 5, placeholder: "-----BEGIN CERTIFICATE-----"}),
    [user, fUser] = input("d-user", "Account that NetMedic uses", c.user, " "), [password, fPassword] = input("d-password", "Its password", "", c.password_set ? KEPT : FRESH, {type: "password", autocomplete: "new-password"}),
    [base, fBase] = input("d-base", "Where to search", c.base, "The top of your directory, or the part with the people who may use NetMedic.", {placeholder: "DC=example,DC=com"}), [groupsBase, fGroupsBase] = input("d-groups-base", "Where the groups are", c.groups_base, "Empty: the same place."), [login, fLogin] = input("d-login", "Attribute with the name", c.login, "What people enter to sign in: usually uid, sometimes mail."),
    [recheck, fRecheck] = input("d-recheck", "Check again every (minutes)", c.recheck, "Whoever was disabled or lost their group is signed out at the next check.", {type: "number", min: 5, max: 1440}), [grace, fGrace] = input("d-grace", "Without the directory for up to (minutes)", c.grace, "If no server answers, people who are signed in may stay this long.", {type: "number", min: 0, max: 10080}),
    [readGroups, groupBox] = groupRows(d, c.groups, [["dn", "Full name of the group", "CN=IT-Support,OU=Groups,DC=example,DC=com"]], "No group yet. Without one, nobody from the directory gets in."), [who, fWho] = input("d-who", "Name of somebody (optional)", "", "Shows which role this person would get. A password is not needed.");
  const sync = () => { const ad = kind.value === "ad"; fGroupsBase.hidden = fLogin.hidden = ad; user.placeholder = ad ? "netmedic@example.com" : "cn=netmedic,dc=example,dc=com"; fUser.querySelector("small").textContent = ad ? "An ordinary account that may do nothing but read. It needs no special rights." : "The full name (DN) of an account that may read people and groups. Empty if anybody may read them."; };
  kind.addEventListener("change", sync); sync();
  const read = () => ({on: on.checked, kind: kind.value, security: security.value, servers: lines(servers), ca: ca.value, user: user.value.trim(), ...(password.value ? {password: password.value} : {}), base: base.value.trim(), groups_base: groupsBase.value.trim(), login: login.value.trim(), recheck: Number(recheck.value), grace: Number(grace.value), groups: readGroups()});
  const open = location.protocol !== "https:" && !["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
  if (open) box.append(h("section", {class: "panel verdictbox attention"}, h("p", {class: "row nowrap start"}, statusIcon("attention", 20), h("span", null, h("b", null, "This page was opened without encryption (http). "), "NetMedic talks to the directory encrypted, but on the way from the browser to NetMedic a password could be read by others in the network. Set up HTTPS before people enter passwords of the directory here; the administrator guide says how."))));
  box.append(saving("/api/access/directory", [h("section", {class: "panel"}, h("h2", null, "Active Directory and LDAP"), h("p", null, "People use the name and password that they know. NetMedic passes the password on to your directory once, over an encrypted connection, and forgets it."), fOn),
    h("section", {class: "panel"}, h("h2", null, "Connection"), h("div", {class: "fields"}, fKind, fSecurity, fServers, fUser, fPassword, fBase, fGroupsBase, fLogin), h("details", {open: !!c.ca}, h("summary", null, "Certificate of your own authority"), h("div", {class: "folded"}, fCa))),
    h("section", {class: "panel"}, h("h2", null, "Which group gets which role"), h("p", {class: "dim"}, "Groups in groups count as well. Whoever is in several gets the role of the first one here, so put the strongest at the top."), groupBox),
    h("section", {class: "panel"}, h("h2", null, "When somebody leaves"), h("div", {class: "fields"}, fRecheck, fGrace))], read, "Save directory", x => { d = x; password.value = ""; if (d.directory.password_set) fPassword.querySelector("small").textContent = KEPT; }), tester(d, "/api/access/directory/test", () => ({directory: read(), name: who.value.trim()}), fWho));
}

// --- single sign-on ---------------------------------------------------------------------------------------------
async function single(box, d) {
  const c = d.sso, [on, fOn] = check("o-on", "Show the button on the sign-in page", c.on, "Accounts of NetMedic and the main password go on working."), [kind, fKind] = choose("o-kind", "Provider", c.kinds, c.kind), [label, fLabel] = input("o-label", "Name on the button", c.label, "Sign in with …", {maxLength: 40}),
    [issuer, fIssuer] = input("o-issuer", "Address of the provider", c.issuer, " ", {type: "url"}), [client, fClient] = input("o-client", "Client ID", c.client, " "), [secret, fSecret] = input("o-secret", "Client secret", "", c.secret_set ? KEPT : FRESH, {type: "password", autocomplete: "new-password"}),
    [address, fAddress] = input("o-address", "Address of this NetMedic", c.address || (location.protocol === "https:" ? location.origin : ""), "As people open it. It has to be an https address.", {type: "url", placeholder: "https://netmedic.example.com"}), [claim, fClaim] = input("o-claim", "Claim with the groups", c.claim, " "), [hours, fHours] = input("o-hours", "A session lasts at most (hours)", c.hours, "NetMedic does not ask the provider in between, so somebody who has left could stay this long.", {type: "number", min: 1, max: 168}),
    [ca, fCa] = input("o-ca", "Certificate of your authority", c.ca, "Only for a provider of your own with a certificate of your own authority (PEM).", {rows: 5, placeholder: "-----BEGIN CERTIFICATE-----"}), [readGroups, groupBox] = groupRows(d, c.groups, [["value", "Group as the provider sends it", "Object ID or name"], ["name", "Your note", "Your note, such as IT"]], "No group yet. Without one, nobody gets in this way.");
  const back = h("code", {class: "mono"}), copyBack = button("Copy", "copy", () => copy(back.textContent, copyBack));
  const words = (f, t) => { f.querySelector("small").textContent = t; }, sync = () => {
    const ms = kind.value === "entra"; back.textContent = (address.value.trim().replace(/\/+$/, "") || "https://netmedic.example.com") + c.answer; label.placeholder = ms ? "Microsoft" : "your company account"; issuer.placeholder = ms ? "https://login.microsoftonline.com/YOUR-TENANT-ID/v2.0" : "https://login.example.com/realms/office";
    words(fIssuer, ms ? "With the ID of your own tenant (Directory ID)." : "The issuer. At Keycloak it ends with /realms/ and the name of the realm."); words(fClient, ms ? "The Application ID of the app registration." : "The name under which you registered NetMedic there.");
    words(fClaim, ms ? "groups: the object IDs of groups. roles: the app roles, which also work for people in more than 200 groups." : "Usually groups. A path such as realm_access.roles works as well.");
  };
  kind.addEventListener("change", sync); address.addEventListener("input", sync); sync();
  const read = () => ({on: on.checked, kind: kind.value, label: label.value.trim(), issuer: issuer.value.trim(), client: client.value.trim(), ...(secret.value ? {secret: secret.value} : {}), address: address.value.trim(), claim: claim.value.trim(), hours: Number(hours.value), ca: ca.value, groups: readGroups()});
  box.append(saving("/api/access/sso", [h("section", {class: "panel"}, h("h2", null, "Single sign-on"), h("p", null, "People sign in at your provider, with everything that it demands, such as a second step. NetMedic never sees their password. It uses OpenID Connect."), fOn),
    h("section", {class: "panel"}, h("h2", null, "Provider"), h("div", {class: "fields"}, fKind, fLabel, fAddress, fIssuer, fClient, fSecret, fClaim, fHours), h("p", {class: "row"}, "Register this redirect URI at the provider: ", back, copyBack), h("details", {open: !!c.ca}, h("summary", null, "Certificate of your own authority"), h("div", {class: "folded"}, fCa))),
    h("section", {class: "panel"}, h("h2", null, "Which group gets which role"), h("p", {class: "dim"}, "Whoever is in several gets the role of the first one here. If you do not know what the provider sends, let somebody try: the access log then shows their groups."), groupBox)], read, "Save single sign-on", x => { d = x; secret.value = ""; if (d.sso.secret_set) fSecret.querySelector("small").textContent = KEPT; }), tester(d, "/api/access/sso/test", () => ({sso: read()})));
}

// --- rules -----------------------------------------------------------------------------------------------------
async function rules(box, d) {
  const r = d.rules, number = (key, label, help) => { const [e, f] = input("u-" + key, label, r[key], help, {type: "number", min: d.limits[key][0], max: d.limits[key][1]}); return [key, e, f]; };
  const numbers = [number("idle_hours", "Sign out after (hours without use)", "Closing the browser does not end a session."), number("max_hours", "A session lasts at most (hours)", "0: no limit, as long as it is used."), number("tries", "Wrong tries before one has to wait", "The wait begins with 30 seconds and doubles up to 15 minutes. It never keeps out the main password from another address."),
    number("password_min", "Shortest password", "For new passwords of accounts here. Length protects better than special characters."), number("log_days", "Keep the access log for (days)", "At least 30.")], [second, fSecond] = choose("u-second", "Second step", d.second, r.second, "A number from an authenticator app after the password. Whoever has to and has none yet sets it up at the next click. It concerns accounts of NetMedic; a directory or a provider has rules of its own."),
    [proxies, fProxies] = input("u-proxies", "Trusted proxies", r.proxies.join("\n"), "Only if people reach NetMedic through a proxy: its address or network, one per line, such as 172.18.0.0/16. Then the log and the waits use the address of the visitor.", {rows: 2});
  const row = keys => h("div", {class: "fields"}, numbers.filter(([k]) => keys.includes(k)).map(x => x[2]));
  box.append(saving("/api/access/rules", [h("section", {class: "panel"}, h("h2", null, "Signing in"), h("div", {class: "fields"}, fSecond, numbers.filter(([k]) => ["tries", "password_min"].includes(k)).map(x => x[2]), fProxies)), h("section", {class: "panel"}, h("h2", null, "Sessions and records"), row(["idle_hours", "max_hours", "log_days"]))],
    () => ({...Object.fromEntries(numbers.map(([k, e]) => [k, Number(e.value)])), second: second.value, proxies: lines(proxies)}), "Save rules", x => { d = x; }));
}

// --- sessions ---------------------------------------------------------------------------------------------------
/** A table of sessions with a button to end each of them. Used here and on the page about the own account. */
export function sessionTable(d, end, names) {
  return table([...(names ? ["Name", "Role"] : []), "Signed in with", d.sessions.some(x => x.address) ? "Browser and address" : "Browser", "Last used", "Actions"], d.sessions.map(x => [...(names ? [h("span", null, x.name, x.own ? h("span", {class: "badge running inline"}, "You") : null), x.role_text] : []), HOW[x.how] || x.how, h("span", null, x.browser, x.address && [h("br"), h("span", {class: "dim mono small"}, x.address)]),
    h("span", {title: "Since " + when(x.began)}, ago(x.seen, d.now)), x.own ? h("span", {class: "dim"}, "This session") : confirmButton("End", "End it now?", () => end(x), {"aria-label": `End the session of ${x.name}, ${x.browser}`})]), {label: "Sessions"});
}
async function sessions(box) {
  const error = errorLine(), list = h("div");
  box.append(h("section", {class: "panel"}, h("div", {class: "row spread"}, h("h2", null, "Who is signed in"), button("Refresh", null, load)), h("p", {class: "dim"}, "Whoever is signed out here can sign in again. To keep somebody out, block them under People."), error, list));
  async function load() {
    try { list.replaceChildren(sessionTable(await api("/api/access/sessions"), async x => { try { await api("/api/access/sessions/" + x.id, {method: "DELETE"}); say("Ended"); } catch (e) { error.textContent = e.message; } load(); }, true)); } catch (e) { error.textContent = e.message; }
  }
  await load();
}

// --- access log --------------------------------------------------------------------------------------------------
async function log(box, _, query) {
  const error = errorLine(), out = h("div", {class: "stack"}), found = h("span", {class: "dim", role: "status"}), [text, fText] = input("l-text", "Search", query.get("q") || "", "A name, an address or a word.", {type: "search", maxLength: 200}), [action, fAction] = choose("l-action", "What", [["", "Everything"]], ""), [span, fSpan] = choose("l-span", "When", [["", "The whole log"], ["1", "Last 24 hours"], ["7", "Last 7 days"], ["30", "Last 30 days"]], ""), save = linkButton("Export for a spreadsheet", "download", "#", {download: "netmedic-access-log.csv"});
  let page = 0, timer, turn = 0;
  box.append(h("section", {class: "panel"}, h("div", {class: "row spread"}, h("h2", null, "Access log"), save), h("p", {class: "dim"}, "Who signed in, who was refused and why, and who changed what. Passwords and values are never in it. It cannot be changed or emptied here."), h("div", {class: "fields"}, fText, fAction, fSpan), error, found, out));
  const wanted = () => ({q: text.value.trim(), action: action.value, from: span.value ? Math.floor(Date.now() / 1000) - span.value * 86400 : ""});
  async function load() {
    const mine = ++turn;
    let d;
    try { d = await api("/api/access/log" + queryText({...wanted(), page})); } catch (e) { error.textContent = e.message; return; }
    if (mine !== turn || !box.isConnected) return;
    error.textContent = ""; found.textContent = d.total ? plural(d.total, "entry").replace("entrys", "entries") : "Nothing found.";
    save.href = "/api/access/log" + queryText({...wanted(), format: "csv"});
    if (action.options.length < 2) action.append(...d.actions.map(([v, t]) => h("option", {value: v}, t)));
    const names = Object.fromEntries(d.actions), look = {refused: "problem", signin: "healthy"};
    out.replaceChildren(d.events.length ? table(["Time", "Who", "What", "Details"], d.events.map(x => [h("span", {class: "nobr"}, when(x.last)), h("span", null, x.name || h("span", {class: "dim"}, "Unknown"), h("br"), h("span", {class: "dim small"}, [x.how_text, x.address].filter(Boolean).join(", "))),
      h("span", null, h("span", {class: "badge " + (look[x.action] || "")}, names[x.action]), x.text === names[x.action] ? null : [h("br"), x.text], x.count > 1 ? h("b", null, ` (${x.count} times)`) : null), h("span", {class: "small"}, x.detail)]), {label: "Access log", class: "logtable"}) : "", pager(d, n => { page = n; load(); }) || "");
  }
  const again = () => { page = 0; clearTimeout(timer); timer = setTimeout(load, 250); };
  text.addEventListener("input", again); action.addEventListener("change", again); span.addEventListener("change", again);
  await load();
}
