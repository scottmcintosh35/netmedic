// The first steps after the installation: one question at a time, each of them can be skipped and changed later in the settings.
import {api, button, check, choose, confirmButton, errorLine, h, input, linkButton, msText, say, state, statusIcon, when} from "/api.js";
import {preferences} from "/frame.js";
import {icon} from "/icons.js";

const STEPS = [["Name", name], ["Time zone", clock], ["Monitoring", watch], ["Services", services], ["Notifications", messages], ["Storage", storage], ["Baseline", baseline], ["Test", finish]];
const save = async values => { const r = await api("/api/settings", {body: values}); state.me = await api("/api/session"); preferences.apply(); return r; };
const setState = async s => { await api("/api/setup", {body: {state: s}}); state.me.setup = s; };

/** Each step gets {box, v (the settings now), next} and returns what "Continue" has to do, or nothing. */
export async function setupPage(main, id) {
  const n = Math.min(STEPS.length, Math.max(1, Number(id) || 1)), [title, show] = STEPS[n - 1], error = errorLine(), box = h("div", {class: "stack"}), go = k => { location.hash = "#/setup/" + k; };
  const later = async ev => { ev.preventDefault(); try { if (state.me.setup === "open") await setState("later"); } catch { /* it asks again next time */ } location.hash = "#/"; };
  main.append(h("div", {class: "pagehead"}, h("h1", null, "Set up NetMedic"), h("p", {class: "lead"}, "Eight short steps. Every one can be skipped, and everything can be changed later in the settings.")),
    h("ol", {class: "wizardsteps", "aria-label": "Steps"}, STEPS.map(([t], i) => h("li", {class: i + 1 < n ? "past" : i + 1 === n ? "now" : null}, h("a", {href: "#/setup/" + (i + 1), "aria-label": `Step ${i + 1}: ${t}`, "aria-current": i + 1 === n ? "step" : null}, h("span", {class: "number"}, i + 1), h("span", null, t))))),
    h("p", {class: "dim onlysmall"}, `Step ${n} of ${STEPS.length}: ${title}`));
  const next = h("button", {class: "primary big", disabled: true}, n === STEPS.length ? "Finish" : "Continue"), form = h("form", {class: "panel wizard", novalidate: true}, box, error, h("div", {class: "row wizardbuttons"}, n > 1 && button("Back", "back", () => go(n - 1)), next, n < STEPS.length && button("Skip this step", null, () => go(n + 1), {class: "quiet"}), h("a", {href: "#/", class: "side", onclick: later}, "Do this later")));
  main.append(form);
  let act;
  try { const v = (await api("/api/settings")).values; act = await show(box, v, {error, next}); } catch (e) { if (e.status !== 401) error.textContent = e.message; }
  if (!form.isConnected) return;
  next.disabled = false;                             // not before: with a slow connection a click would get lost
  form.addEventListener("submit", async ev => {
    ev.preventDefault(); next.disabled = true; error.textContent = "";
    try { if (act) await act(); if (n === STEPS.length) { await setState("done"); location.hash = "#/"; say("NetMedic is set up"); } else go(n + 1); } catch (e) { error.textContent = e.message; next.disabled = false; }
  });
  const first = box.querySelector("input, select, textarea"); if (first) first.focus({preventScroll: true});
}

function name(box, v) {
  const [site, fSite] = input("z-name", "Name of this installation", v.site_name, "For example Main office. It is shown on the pages, in messages and in reports.", {maxLength: 60}), [text, fText] = input("z-text", "Description", v.site_text, "Optional, for example the address of the building.", {maxLength: 200}), [department, fDepartment] = input("z-department", "Department", v.site_department, "Optional.", {maxLength: 60});
  box.append(h("h2", {class: "big"}, "What is this place called?"), h("div", {class: "fields"}, fSite, fDepartment, fText));
  return () => save({site_name: site.value.trim(), site_text: text.value.trim(), site_department: department.value.trim()});
}

function clock(box, v) {
  const own = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC", known = Intl.supportedValuesOf ? Intl.supportedValuesOf("timeZone") : [], zones = [...new Set([own, v.timezone, "UTC", ...known].filter(Boolean))].sort(), now = h("p", {class: "current", role: "status"});
  const [zone, fZone] = choose("z-zone", "Time zone", zones.map(z => [z, z.replace(/_/g, " ")]), v.timezone || own, `This computer uses ${own.replace(/_/g, " ")}.`), [format, fFormat] = choose("z-format", "Date and time", [["local", "As on each device"], ["24", "2026-12-31 18:30:00"], ["12", "12/31/2026 6:30:00 PM"]], v.time_format);
  const show = () => { now.textContent = "There it is now " + new Date().toLocaleTimeString(undefined, {timeZone: zone.value, hour: "numeric", minute: "2-digit", weekday: "long", ...(format.value === "12" ? {hour12: true} : format.value === "24" ? {hourCycle: "h23"} : {})}) + "."; };
  zone.addEventListener("change", show); format.addEventListener("change", show); show();
  box.append(h("h2", {class: "big"}, "Which time zone is it in?"), h("p", {class: "dim"}, "Reports, the calendar, quiet hours and maintenance windows follow it."), h("div", {class: "fields"}, fZone, fFormat), now);
  return () => save({timezone: zone.value, time_format: format.value});
}

function watch(box, v) {
  const [on, fOn] = check("z-on", "Watch the network all the time", v.monitor || state.me.setup !== "done", "NetMedic tests by itself and shows when something failed, and for how long. Without this there are no incidents, warnings or calendar."), [every, fEvery] = choose("z-every", "Test every", [["30", "30 seconds"], ["60", "1 minute"], ["300", "5 minutes"], ["900", "15 minutes"]], String(v.monitor_interval), "One minute fits most networks.");
  const parts = [["gateway", "The router"], ["internet", "The internet"], ["dns", "Name lookup"], ["services", "Important services (next step)"], ["devices", "Important devices"]].map(([k, t]) => [k, h("input", {type: "checkbox", checked: v.monitor_parts.includes(k)}), t]), [offline, fOffline] = check("z-offline", "This network has no internet", v.offline, "Then nothing on the internet is contacted, and only the local network is tested."), [early, fEarly] = check("z-early", "Look for early signs of trouble", v.early, "For example certificates that expire soon, and connections that get slower week by week.");
  const more = h("div", {class: "stack"}, h("div", {class: "fields"}, fEvery), h("fieldset", null, h("legend", null, "What is watched"), h("div", {class: "checks"}, parts.map(([, e, t]) => h("label", {class: "plaincheck"}, e, t)))), fEarly), sync = () => { more.hidden = !on.checked; };
  on.addEventListener("change", sync); sync();
  box.append(h("h2", {class: "big"}, "Should NetMedic watch the network?"), fOn, fOffline, more);
  return () => save({monitor: on.checked, offline: offline.checked, monitor_interval: every.value, monitor_parts: parts.filter(p => p[1].checked).map(p => p[0]), early: early.checked});
}

async function services(box, _, {error}) {
  const d = await api("/api/services"), list = h("div"), kinds = d.types.filter(t => t.id !== "vpn"), [name, fName] = input("z-service", "Name", "", "What people call it, for example Company email.", {maxLength: 60}), [type, fType] = choose("z-type", "Kind", kinds.map(t => [t.id, t.label]), "website"), [address, fAddress] = input("z-address", "Address", "", "", {maxLength: 500}), [port, fPort] = input("z-port", "Port", "", "The number of the program on that server.", {type: "number", min: 1, max: 65535});
  const sync = () => { const t = kinds.find(x => x.id === type.value); fAddress.querySelector("label").textContent = t.address; address.placeholder = t.id === "website" ? "https://intranet.example.com/" : "server.example.com"; fPort.hidden = t.id === "website" || t.id === "host"; port.placeholder = t.port || ""; };
  type.addEventListener("change", sync); sync();
  let all = d.services;
  const draw = () => list.replaceChildren(all.length ? h("ul", {class: "plainlist"}, all.map(x => h("li", {class: "row spread"}, h("span", {class: "row nowrap"}, icon(x.icon, 20), h("b", null, x.name), h("span", {class: "dim mono small"}, x.address)), confirmButton("Remove", "Remove it?", async () => { try { await api("/api/services/" + x.id, {method: "DELETE"}); all = all.filter(y => y.id !== x.id); draw(); } catch (e) { error.textContent = e.message; } }, {"aria-label": "Remove " + x.name})))) : h("p", {class: "dim"}, "None yet."));
  const add = async () => {
    const t = kinds.find(x => x.id === type.value), body = {name: name.value.trim(), type: t.id, address: address.value.trim(), checks: t.checks, icon: {website: "globe", printer: "printer", share: "folder", phone: "phone"}[t.id] || "server"};
    if (!fPort.hidden) body.port = port.value || t.port || null;
    all = [...all, await api("/api/services", {body})]; name.value = address.value = port.value = ""; draw(); name.focus(); say("Added"); state.me = await api("/api/session");
  };
  draw();
  box.append(h("h2", {class: "big"}, "What must always work?"), h("p", {class: "dim"}, "Add the websites, printers and servers that people ask about. They are watched, and everybody can test them by name."), list, h("div", {class: "fields"}, fName, fType, fAddress, fPort), h("div", {class: "row"}, button("Add this service", "plus", async ev => { const b = ev.currentTarget; b.disabled = true; error.textContent = ""; try { await add(); } catch (e) { error.textContent = e.message; } b.disabled = false; })), h("p", {class: "dim small"}, "More choices, such as a VPN or the text that a page must contain, are in the settings under Saved services."));
  return async () => { if (name.value.trim() || address.value.trim()) await add(); };
}

async function messages(box, v, {error}) {
  let d = await api("/api/alerts");
  const way = h("div", {class: "choices"}), done = h("p", {class: "saved", role: "status"}), now = d.email.on ? "email" : d.webhook.on ? "webhook" : "none", radio = (k, t, x) => h("label", {class: "choice"}, h("input", {type: "radio", name: "way", value: k, checked: k === now, onchange: () => sync()}), h("span", null, h("b", null, t), h("span", {class: "dim"}, x))), chosen = () => way.querySelector("input:checked").value;
  way.append(radio("none", "Only on these pages", "The bell at the top shows what happened."), radio("email", "Also by email", "NetMedic needs the data of a mail server."), radio("webhook", "Also to a chat or another program", "Through the address of a webhook, for example of Slack or Teams."));
  const e = d.email, w = d.webhook, [host, fHost] = input("z-host", "Mail server", e.host, "For example smtp.example.com."), [security, fSecurity] = choose("z-security", "Encryption", d.security, e.security), [port, fPort] = input("z-mailport", "Port", e.port, "", {type: "number", min: 1, max: 65535}), [user, fUser] = input("z-user", "User name", e.user, "Empty if the mail server needs none."), [password, fPassword] = input("z-password", "Password", "", e.password_set ? "A password is stored. Leave this empty to keep it." : "It is stored on this server and never shown again.", {type: "password", autocomplete: "new-password"}), [sender, fSender] = input("z-sender", "Sender address", e.sender, "", {type: "email"}), [to, fTo] = input("z-to", "Recipients", e.to.join("\n"), "One address per line.", {rows: 2});
  const [format, fFormat] = choose("z-receiver", "Receiver", d.formats, w.format), [url, fUrl] = input("z-url", "Address", "", w.url_set ? `An address at ${w.url_host} is stored. Leave this empty to keep it.` : "It often contains a secret, so it is never shown again.", {type: "url"});
  security.addEventListener("change", () => { port.value = {starttls: 587, tls: 465, none: 25}[security.value]; });
  const [quiet, fQuiet] = check("z-quiet", "Keep quiet at night", v.quiet, `Messages from ${v.quiet_from} to ${v.quiet_to} wait until the morning.`), [daily, fDaily] = check("z-daily", "A summary every morning", v.digest_daily), [weekly, fWeekly] = check("z-weekly", "A summary every Monday", v.digest_weekly);
  const mail = h("div", {class: "fields"}, fHost, fSecurity, fPort, fUser, fPassword, fSender, fTo), hook = h("div", {class: "fields"}, fFormat, fUrl);
  const store = async () => {
    const k = chosen();
    d = await api("/api/alerts", {body: {email: k === "email" ? {on: true, host: host.value.trim(), security: security.value, port: port.value, user: user.value.trim(), ...(password.value ? {password: password.value} : {}), sender: sender.value.trim(), to: to.value.split(/[\s,;]+/).filter(Boolean)} : {on: false}, webhook: k === "webhook" ? {on: true, format: format.value, ...(url.value.trim() ? {url: url.value.trim()} : {})} : {on: false}}});
    await save({quiet: quiet.checked, digest_daily: daily.checked, digest_weekly: weekly.checked});
  };
  const test = button("Save and send a test message", "mail", async () => { test.disabled = true; error.textContent = ""; done.textContent = "Sending…"; try { await store(); await api("/api/alerts/test", {body: {channel: chosen()}}); done.textContent = "The test message was sent. Look whether it has arrived."; } catch (x) { done.textContent = ""; error.textContent = x.message; } test.disabled = false; }), tester = h("div", {class: "row"}, test, done);
  const sync = () => { mail.hidden = chosen() !== "email"; hook.hidden = chosen() !== "webhook"; tester.hidden = chosen() === "none"; };
  sync();
  box.append(h("h2", {class: "big"}, "Who gets to know when something fails?"), way, mail, hook, tester, h("div", {class: "stack tight"}, fQuiet, fDaily, fWeekly));
  return store;
}

function storage(box, v) {
  const [days, fDays] = choose("z-days", "Keep the measurements for", [...new Set([30, 90, 180, 365, 730, v.monitor_days])].sort((a, b) => a - b).map(n => [String(n), n % 365 ? n + " days" : n / 365 + (n === 365 ? " year" : " years")]), String(v.monitor_days), "Weekly and monthly reports and the calendar stay longer."), [mb, fMb] = input("z-mb", "Space for them at most (MB)", v.monitor_max_mb, "The oldest are deleted when it is full.", {type: "number", min: 10, max: 5000}), [runs, fRuns] = input("z-runs", "Keep the results of single tests for (days)", v.history_days, "", {type: "number", min: 1, max: 3650}), [every, fEvery] = choose("z-backup", "Make a backup by itself", [["0", "Never"], ["1", "Every day"], ["7", "Every week, on Monday"]], String(v.backup_every), "Of the settings and everything that people enter, without passwords. It is kept on this server.");
  box.append(h("h2", {class: "big"}, "How long should things be kept?"), h("div", {class: "fields"}, fDays, fMb, fRuns, fEvery));
  return () => save({monitor_days: Number(days.value), monitor_max_mb: Number(mb.value), history_days: Number(runs.value), backup_every: every.value});
}

async function baseline(box, _, {next, error}) {
  const known = h("div", {role: "status"}), result = h("div", {class: "stack tight"});
  const draw = async () => { const list = await api("/api/baselines"), good = list.find(b => b.healthy); known.replaceChildren(list.length ? h("p", {class: "row nowrap start"}, statusIcon(good ? "healthy" : "attention", 20), h("span", null, `Stored: ${list[0].name}, ${when(list[0].created)}.${good ? "" : " It was saved although the network did not look healthy, so it does not count as known good."}`)) : h("p", {class: "dim"}, "None is stored yet.")); };
  const make = async anyway => { b.disabled = next.disabled = true; error.textContent = ""; result.replaceChildren(h("p", {class: "current row nowrap"}, statusIcon("running", 22), "Looking at the network. This takes a few seconds.")); try { await api("/api/baselines", {body: {name: "After the installation", anyway}}); result.replaceChildren(); say("Saved"); await draw(); } catch (e) { result.replaceChildren(h("p", {class: "row nowrap start"}, statusIcon("attention", 20), h("span", null, e.message)), e.status === 409 ? button("Save it anyway", null, () => make(true)) : ""); } b.disabled = next.disabled = false; };
  const b = button("Save the network as it is now", "archive", () => make(false));
  box.append(h("h2", {class: "big"}, "Does the network work well right now?"), h("p", null, "Then save a picture of it. If something fails later, NetMedic compares the network with this picture and says in plain words what is different."), known, h("div", {class: "row"}, b), result);
  await draw();
}

async function finish(box, _, {next}) {
  const rows = h("ul", {class: "healthlist"}), line = h("p", {class: "current row nowrap", role: "status"}), again = button("Test again", "again", () => run());
  box.append(h("h2", {class: "big"}, "Does everything work?"), line, rows, h("div", {class: "row"}, again, linkButton("All settings", "settings", "#/settings/server")));
  async function run() {
    again.disabled = true; line.replaceChildren(statusIcon("running", 22), "Testing everything as it is set up now…"); rows.replaceChildren();
    try {
      const d = await api("/api/setup/test", {body: {}}), bad = d.rows.filter(r => r.status === "problem").length;
      line.replaceChildren(statusIcon(bad ? "problem" : "healthy", 22), bad ? `${bad} of ${d.rows.length} need a look. You can finish anyway.` : "Everything that is set up works.");
      rows.replaceChildren(...d.rows.map(r => h("li", null, statusIcon(r.status, 22), h("div", null, h("b", null, r.name), h("p", {class: "dim small"}, r.text)), h("p", null, r.ms !== null ? msText(r.ms) : ""))));
    } catch (e) { line.replaceChildren(statusIcon("problem", 22), e.message); }
    again.disabled = next.disabled = false;
  }
  run();
}
