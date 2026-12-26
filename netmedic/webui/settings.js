// Settings: what each visitor may choose for this browser, and for administrators the settings of the server.
import {api, button, can, confirmButton, errorLine, h, plural, say, state, table} from "/api.js";
import {preferences} from "/app.js";
import {icon} from "/icons.js";
import {backup, system} from "/system.js";
import {alerts, monitoring} from "/watching.js";

const TABS = [["", "This browser", null], ["server", "Server", "settings"], ["monitoring", "Monitoring", "monitoring"], ["alerts", "Alerts", "alerts"], ["services", "Saved services", "services"], ["accounts", "Accounts", "accounts"], ["backup", "Backup", "backup"], ["system", "System health", "system"]];
export function settingsPage(main, tab, query) {
  const tabs = TABS.filter(([, , need]) => !need || can(need)), here = tabs.find(([id]) => id === (tab || "")) || tabs[0], box = h("div", {class: "stack"});
  main.append(h("div", {class: "pagehead"}, h("h1", null, "Settings")), tabs.length > 1 && h("nav", {class: "tabs", "aria-label": "Settings"}, tabs.map(([id, text]) => h("a", {href: "#/settings" + (id ? "/" + id : ""), "aria-current": id === here[0] ? "page" : null}, text))) || "", box);
  ({"": personal, server, monitoring, alerts, services, accounts, backup, system})[here[0]](box, query);
}
function personal(box) {
  const pick = (legend, name, options, now, set) => h("fieldset", null, h("legend", null, legend), h("div", {class: "choices inline"}, options.map(([v, t, x]) => h("label", {class: "choice"}, h("input", {type: "radio", name, value: v, checked: v === now, onchange: () => { set(v); say(t); }}), h("span", null, h("b", null, t), x && h("span", {class: "dim"}, x))))));
  box.append(h("section", {class: "panel"}, h("h2", null, "How NetMedic looks here"), h("p", {class: "dim"}, "Stored in this browser only."),
    can("tools") ? pick("Interface", "mode", [["simple", "Simple", "Choose a problem, get a plain answer"], ["advanced", "Advanced", "All tools and technical details"]], state.mode, preferences.mode) : null,
    pick("Theme", "theme", [["system", "Same as the device"], ["light", "Light"], ["dark", "Dark"]], preferences.theme(), preferences.setTheme)),
    h("section", {class: "panel"}, h("h2", null, "Your account"), h("dl", {class: "kv"}, h("dt", null, "Signed in as"), h("dd", null, state.me.name), h("dt", null, "Access"), h("dd", null, state.me.role_text)), can("settings") ? null : h("p", {class: "dim"}, "Other settings can be changed by an administrator.")));
}

// --- server settings ------------------------------------------------------------------------------
/** A form with some groups of settings. special: {key: {read, element}} replaces the usual field of a setting. */
export async function settingsForm(groups, special = {}, saved = () => {}) {
  const error = errorLine(), done = h("span", {class: "saved", role: "status"}), read = {}, form = h("form", {class: "stack", novalidate: true}), d = await api("/api/settings"), mine = d.fields.filter(f => groups.includes(f.group));
  function field(f) {
    if (special[f.key]) { const x = special[f.key](d.values[f.key]); read[f.key] = x.read; return x.element; }
    const id = "s-" + f.key, v = d.values[f.key], help = f.help ? h("small", {id: id + "-help"}, f.help) : null, about = f.help ? id + "-help" : null;
    if (f.kind === "flag") { const e = h("input", {type: "checkbox", id, checked: v, "aria-describedby": about}); read[f.key] = () => e.checked; return h("div", {class: "check"}, e, h("label", {htmlFor: id}, f.label), help); }
    if (f.kind === "many") {
      const boxes = f.choices.map(([k, t]) => [k, h("input", {type: "checkbox", checked: v.includes(k)}), t]); read[f.key] = () => boxes.filter(b => b[1].checked).map(b => b[0]);
      return h("fieldset", {class: "wide"}, h("legend", null, f.label), h("div", {class: "checks"}, boxes.map(([, e, t]) => h("label", {class: "plaincheck"}, e, t))), help);
    }
    let e, list = null;
    if (f.kind === "choice") { e = h("select", {id, "aria-describedby": about}, f.choices.map(([k, t]) => h("option", {value: k, selected: k === v}, t))); read[f.key] = () => e.value; }
    else if (Array.isArray(v)) { e = h("textarea", {id, rows: 3, value: v.join("\n"), spellcheck: false, "aria-describedby": about}); read[f.key] = () => e.value.split(/[\s,;]+/).filter(Boolean); }
    else { const zones = f.kind === "zone" && Intl.supportedValuesOf && h("datalist", {id: id + "-list"}, Intl.supportedValuesOf("timeZone").map(z => h("option", {value: z}))); if (zones) list = zones;
      e = h("input", {id, type: {number: "number", time: "time", url: "url"}[f.kind] || "text", ...(zones ? {"list": id + "-list"} : {}), value: v, spellcheck: false, "aria-describedby": about, ...(f.range ? {min: f.range[0], max: f.range[1]} : {}), placeholder: String(f.default ?? "")}); read[f.key] = () => f.kind === "number" ? e.value === "" ? f.default : Number(e.value) : e.value.trim(); }
    return h("div", {class: "field"}, h("label", {htmlFor: id}, f.label), e, help, list);
  }
  const save = h("button", {class: "primary"}, "Save settings");
  function draw() {
    form.replaceChildren(...d.groups.filter(g => groups.includes(g.name)).map(g => h("section", {class: "panel"}, h("h2", null, g.label), h("div", {class: "fields"}, mine.filter(f => f.group === g.name).map(field)))),
      h("div", {class: "savebar"}, save, button("Restore defaults", null, () => { for (const f of mine) d.values[f.key] = f.default; draw(); done.textContent = "The defaults are filled in. Press Save settings to use them."; }), done, error));
  }
  draw();
  form.addEventListener("input", () => { done.textContent = ""; });
  form.addEventListener("submit", async ev => {
    ev.preventDefault(); save.disabled = true; error.textContent = done.textContent = "";
    try { await api("/api/settings", {body: Object.fromEntries(Object.entries(read).map(([k, f]) => [k, f()]))}); state.me = await api("/api/session"); preferences.apply(); done.textContent = "Saved"; saved(); }
    catch (e) { error.textContent = e.message; }
    save.disabled = false;
  });
  return form;
}
async function server(box) {
  let form;
  try { form = await settingsForm(["general", "diagnostics", "limits", "privacy"]); } catch (e) { box.append(h("p", {class: "error"}, e.message)); return; }
  const count = h("p", {class: "dim"});
  const wipe = confirmButton("Delete all stored runs", "Delete all of them for good?", async () => { try { const x = await api("/api/history", {method: "DELETE"}); count.textContent = plural(x.deleted, "run") + " deleted."; } catch (e) { count.textContent = e.message; } });
  box.append(form, h("section", {class: "panel"}, h("h2", null, "Setup assistant"), h("p", null, "The questions of the first start, one after the other. What is set now stays unless you change it."), h("div", {class: "row"}, h("a", {class: "button", href: "#/setup"}, "Start the assistant"))), h("section", {class: "panel"}, h("h2", null, "Stored runs"), h("p", null, "Results of finished tests are kept on the server as set under Privacy."), h("div", {class: "row"}, wipe, count)));
}

// --- saved services ---------------------------------------------------------------------------------
async function services(box) {
  const error = errorLine(), list = h("div"), editor = h("div");
  let d;
  box.append(h("section", {class: "panel"}, h("div", {class: "row spread"}, h("h2", null, "Saved services"), button("Add a service", "plus", () => edit({}), {class: "primary"})), h("p", {class: "dim"}, "People choose these by name and never see the address. A saved service is an approved destination."), error, list), editor);
  async function load() {
    try { d = await api("/api/services"); } catch (e) { error.textContent = e.message; return; }
    const type = Object.fromEntries(d.types.map(t => [t.id, t.label]));
    list.replaceChildren(d.services.length ? table(["Name", "Kind", "Address", "Actions"], d.services.map(x => [h("span", {class: "row nowrap"}, icon(x.icon, 22), h("span", null, h("b", null, x.name), h("br"), h("span", {class: "dim"}, x.category))), type[x.type], h("span", {class: "mono"}, x.address + (x.port && x.type !== "website" ? ":" + x.port : "")),
      h("div", {class: "row"}, h("button", {type: "button", "aria-label": "Edit " + x.name, onclick: () => edit(x)}, "Edit"), h("button", {type: "button", "aria-label": "Test " + x.name, onclick: async () => { try { const j = await api("/api/solve", {body: {problem: {vpn: "vpn", website: "website", printer: "printer", share: "share", phone: "calls"}[x.type] || "app", service: x.id}}); location.hash = "#/job/" + j.id; } catch (e) { error.textContent = e.message; } }}, "Test"),
        confirmButton("Delete", "Delete for good?", async () => { try { await api("/api/services/" + x.id, {method: "DELETE"}); await fresh(); } catch (e) { error.textContent = e.message; } }, {"aria-label": "Delete " + x.name}))]), {label: "Saved services"})
      : h("p", null, "None yet. Add the systems that people ask about, such as a printer, the file server or the company website."));
  }
  const fresh = async () => { await load(); state.me = await api("/api/session"); };
  function edit(x) {
    const bad = errorLine(), val = (k, v) => x[k] ?? v ?? "", make = (k, label, help, props = {}) => { const e = h(props.rows ? "textarea" : "input", {id: "v-" + k, value: val(k), autocomplete: "off", "aria-describedby": help ? `v-${k}-help` : null, ...props}); return [e, h("div", {class: "field" + (props.wide ? " wide" : "")}, h("label", {htmlFor: "v-" + k}, label), e, help && h("small", {id: `v-${k}-help`}, help))]; };
    const choose = (k, label, options, now) => { const e = h("select", {id: "v-" + k}, options.map(([v, t]) => h("option", {value: v, selected: v === now}, t))); return [e, h("div", {class: "field"}, h("label", {htmlFor: "v-" + k}, label), e)]; };
    const [name, fName] = make("name", "Name", "What people call it.", {required: true, maxLength: 60}), [category, fCategory] = make("category", "Category", "", {maxLength: 40}), [description, fDescription] = make("description", "Description", "One line below the name.", {maxLength: 200}), [type, fType] = choose("type", "Kind of service", d.types.map(t => [t.id, t.label]), val("type", "website")),
      [address, fAddress] = make("address", "Address", "", {required: true, spellcheck: false, maxLength: 500}), [port, fPort] = make("port", "Port", "The number of the program on that server.", {type: "number", min: 1, max: 65535}), [protocol, fProtocol] = choose("protocol", "Protocol", [["tcp", "TCP"], ["udp", "UDP"]], val("protocol", "tcp")),
      [expected, fExpected] = make("expected", "Expected response", "Status numbers that are fine, such as 200, 401 or 200-299. Empty: any normal page or a sign-in.", {maxLength: 60}), [contains, fContains] = make("contains", "Text that the page must contain", "Optional.", {maxLength: 200}), [timeout, fTimeout] = make("timeout", "Time limit (seconds)", "Empty: the limit from the settings.", {type: "number", min: 1, max: 30}),
      [resources, fResources] = make("resources", "Systems behind the VPN", "One per line, host or host:port. They are tested as well, from this server.", {rows: 3, value: (x.resources || []).join("\n"), spellcheck: false}), [instructions, fInstructions] = make("instructions", "Instructions for people who test it", "For example whom to call.", {rows: 3, wide: true, maxLength: 1000});
    const icons = h("fieldset", {class: "wide"}, h("legend", null, "Icon"), h("div", {class: "iconpick"}, d.icons.map(n => h("label", {title: n}, h("input", {type: "radio", name: "icon", value: n, checked: n === val("icon", "app"), "aria-label": n}), icon(n, 24))))), checks = h("fieldset", {class: "wide"}, h("legend", null, "What to check"), h("div", {class: "checks"}));
    const template = !x.id && choose("template", "Start from", [["", "An empty form"], ...d.templates.map((t, i) => [String(i), t.name])], "");
    function sync() {
      const t = d.types.find(y => y.id === type.value);
      fAddress.querySelector("label").textContent = t.address; address.placeholder = t.id === "website" ? "https://intranet.example.com/" : "server.example.com";
      fPort.hidden = t.id === "website" || t.id === "host"; port.required = t.id === "tcp"; port.placeholder = t.port || "";
      fProtocol.hidden = fResources.hidden = t.id !== "vpn"; fExpected.hidden = fContains.hidden = t.id !== "website"; checks.hidden = !t.checks.length;
      checks.lastChild.replaceChildren(...t.checks.map(c => h("label", {class: "plaincheck"}, h("input", {type: "checkbox", name: "check", value: c, checked: !x.checks || x.type !== t.id || x.checks.includes(c)}), d.checks[c])));
    }
    type.addEventListener("change", sync);
    if (template) template[0].addEventListener("change", () => { const t = d.templates[template[0].value]; if (!t) return; name.value = t.name; category.value = t.category; type.value = t.type; port.value = t.port || ""; address.value = ""; expected.value = t.expected; const i = icons.querySelector(`input[value="${t.icon}"]`); if (i) i.checked = true; sync(); address.placeholder = t.address; address.focus(); });
    const save = h("button", {class: "primary"}, "Save service"), form = h("form", {class: "panel"}, h("h2", null, x.id ? "Edit " + x.name : "Add a service"), h("div", {class: "fields"}, template && template[1], fName, fCategory, fDescription, fType, fAddress, fPort, fProtocol, fExpected, fContains, fTimeout, checks, fResources, fInstructions, icons), bad, h("div", {class: "row"}, save, button("Cancel", null, () => editor.replaceChildren())));
    form.addEventListener("submit", async ev => {
      ev.preventDefault(); save.disabled = true; bad.textContent = "";
      const t = d.types.find(y => y.id === type.value), body = {name: name.value, category: category.value, description: description.value, type: t.id, address: address.value.trim(), timeout: timeout.value || null, instructions: instructions.value, icon: form.querySelector("input[name=icon]:checked").value, checks: [...form.querySelectorAll("input[name=check]:checked")].map(e => e.value)};
      if (x.id) body.id = x.id;
      if (!fPort.hidden) body.port = port.value || null;
      if (t.id === "website") Object.assign(body, {expected: expected.value, contains: contains.value});
      if (t.id === "vpn") Object.assign(body, {protocol: protocol.value, resources: resources.value.split(/[\s,;]+/).filter(Boolean)});
      try { await api("/api/services", {body}); editor.replaceChildren(); await fresh(); say("Saved"); } catch (e) { bad.textContent = e.message; save.disabled = false; }
    });
    editor.replaceChildren(form); sync(); form.scrollIntoView({block: "start"}); (template ? template[0] : name).focus({preventScroll: true});
  }
  await load();
}

// --- accounts -----------------------------------------------------------------------------------------
async function accounts(box) {
  const error = errorLine(), list = h("div"), bad = errorLine(), name = h("input", {id: "a-name", required: true, maxLength: 40, autocomplete: "off"}), password = h("input", {id: "a-password", type: "password", minLength: 10, autocomplete: "new-password", "aria-describedby": "a-password-help"}), role = h("select", {id: "a-role"}), help = h("small"), save = h("button", {class: "primary"}, "Save account");
  let d;
  const form = h("form", {class: "panel"}, h("h2", null, "Add or change an account"), h("div", {class: "fields"}, h("div", {class: "field"}, h("label", {htmlFor: "a-name"}, "Name"), name), h("div", {class: "field"}, h("label", {htmlFor: "a-role"}, "Access"), role, help),
    h("div", {class: "field"}, h("label", {htmlFor: "a-password"}, "Password"), password, h("small", {id: "a-password-help"}, "At least 10 characters. Leave it empty to keep the password of an existing account."))), bad, h("div", {class: "row"}, save));
  form.addEventListener("submit", async ev => {
    ev.preventDefault(); save.disabled = true; bad.textContent = "";
    try { await api("/api/accounts", {body: {name: name.value.trim(), role: role.value, ...(password.value ? {password: password.value} : {})}}); form.reset(); about(); await load(); say("Saved"); } catch (e) { bad.textContent = e.message; }
    save.disabled = false;
  });
  const about = () => { help.textContent = (d.roles.find(r => r.id === role.value) || {}).help || ""; };
  role.addEventListener("change", about);
  async function load() {
    try { d = await api("/api/accounts"); } catch (e) { error.textContent = e.message; return; }
    if (d.damaged) error.textContent = "The file with the accounts is damaged. Only the main password works until you save an account again.";
    if (!role.options.length) role.append(...d.roles.map(r => h("option", {value: r.id}, r.label)));
    about();
    const label = Object.fromEntries(d.roles.map(r => [r.id, r.label]));
    list.replaceChildren(table(["Name", "Access", "Actions"], [["administrator", "Administrator (the main password)", ""], ...d.accounts.map(a => [a.name, label[a.role], h("div", {class: "row"}, h("button", {type: "button", "aria-label": "Change " + a.name, onclick: () => { name.value = a.name; role.value = a.role; about(); password.focus(); }}, "Change"),
      confirmButton("Delete", "Delete for good?", async () => { try { await api("/api/accounts/" + encodeURIComponent(a.name), {method: "DELETE"}); } catch (e) { error.textContent = e.message; } load(); }, {"aria-label": "Delete " + a.name}))])], {label: "Accounts"}));
  }
  box.append(h("section", {class: "panel"}, h("h2", null, "Accounts"), h("p", {class: "dim"}, "Without accounts, everybody who knows the main password is an administrator. Once there is an account, the sign-in page also asks for a name."), error, list), form);
  await load();
}
