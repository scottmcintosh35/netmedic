// The settings of the monitoring: what is watched, how long it is kept, who gets a message, and planned maintenance.
import {$, api, button, can, check, choose, confirmButton, errorLine, h, input, linkButton, redraw, say, size, statusIcon, table, when} from "/api.js";
import {settingsForm} from "/settings.js";

export async function monitoring(box) {
  const error = errorLine(), stored = h("section", {class: "panel"}, h("h2", null, "Stored history"));
  let services = [];
  try { services = (await api("/api/services")).services; } catch (e) { error.textContent = e.message; }
  const form = await settingsForm(["monitoring", "early", "devices", "sites", "storage"], {monitor_skip: skipped => {
    const boxes = services.map(x => [x.id, h("input", {type: "checkbox", checked: !skipped.includes(x.id)}), x.name]);
    return {read: () => boxes.filter(b => !b[1].checked).map(b => b[0]), element: h("fieldset", {class: "wide"}, h("legend", null, "Saved services that are watched"), boxes.length ? h("div", {class: "checks"}, boxes.map(([, e, t]) => h("label", {class: "plaincheck"}, e, t))) : h("p", {class: "dim"}, "None yet. ", h("a", {href: "#/settings/services"}, "Add a service"), " to watch it."))};
  }}, () => setTimeout(draw, 600));
  async function draw() {
    let m;
    try { m = await api("/api/monitor?period=1h"); } catch (e) { error.textContent = e.message; return; }
    redraw(stored, h("h2", null, "Stored history"), m.problem && h("p", {class: "row nowrap start"}, statusIcon("attention", 20), h("span", null, m.problem)),
      h("dl", {class: "kv"}, h("dt", null, "State"), h("dd", null, m.running ? "NetMedic is watching" : "Turned off"), h("dt", null, "Since"), h("dd", null, m.since ? when(m.since) : "Nothing is stored yet"), h("dt", null, "Size"), h("dd", null, m.size ? size(m.size) : "–"), h("dt", null, "Where"), h("dd", null, "monitor.db in the data folder of the server. In Docker that folder is a volume, so the history survives restarts and updates.")),
      h("div", {class: "row"}, linkButton("Open the monitoring page", "pulse", "#/monitor"), confirmButton("Delete the whole history", "Delete all of it for good?", async () => { try { await api("/api/monitor", {method: "DELETE"}); say("Deleted"); await draw(); } catch (e) { error.textContent = e.message; } })),
      h("p", {class: "dim small"}, "Deleting it also deletes the weekly and monthly reports. Known good baselines and settings stay."));
  }
  box.append(error, form, stored);
  await draw();
}

/** How failures are put together, who hears about them, and what the history of changes records. What belongs to it but is set elsewhere is named here too. */
export async function outageSettings(box) {
  const go = (href, title, text) => h("li", null, h("a", {href}, h("b", null, title)), h("br"), h("span", {class: "dim"}, text));
  box.append(await settingsForm(["outages", "flapping", "escalation", "changes"]),
    h("section", {class: "panel"}, h("h2", null, "Set elsewhere"), h("ul", {class: "plainlist"},
      go("#/settings/monitoring", "When a part counts as failed, and when as working again", "How many tests in a row must fail or succeed."), go("#/settings/alerts", "How long a message waits, quiet hours and maintenance windows", "During maintenance nothing is told, and the time does not count as an outage."),
      can("connections") && go("#/settings/connections", "Tickets that are created automatically", "In the connection to Zoho Desk. One outage gives one ticket."), go("#/dependencies", "What depends on what", "Look at it, and correct it where it is wrong."))));
}

const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
export async function alerts(box) {
  const error = errorLine(), channels = h("div", {class: "stack"}), windows = h("section", {class: "panel"}), log = h("section", {class: "panel"});
  let d = await api("/api/alerts"), m = await api("/api/monitor?period=1h");
  const off = m.on ? null : h("p", {class: "hint"}, "Monitoring is turned off, so there is nothing to send messages about. ", h("a", {href: "#/settings/monitoring"}, "Turn it on"));
  const form = await settingsForm(["alerts", "quiet", "digest"]);
  box.append(...[off].filter(Boolean), error, channels, form, windows, log);

  /** The form of one channel: save it, and send a test message with what is stored. */
  function channel(name, title, about, fields, body) {
    const bad = errorLine(), done = h("span", {class: "saved", role: "status"}), save = h("button", {class: "primary"}, "Save"), test = button("Send a test message", name === "email" ? "mail" : "bell", async () => {
      test.disabled = true; bad.textContent = ""; done.textContent = "Sending…";
      try { await api("/api/alerts/test", {body: {channel: name}}); done.textContent = "The test message was sent."; } catch (e) { done.textContent = ""; bad.textContent = e.message; }
      test.disabled = false;
    });
    const f = h("form", {class: "panel", novalidate: true}, h("h2", null, title), h("p", {class: "dim"}, about), h("div", {class: "fields"}, fields), bad, h("div", {class: "row"}, save, test, done));
    f.addEventListener("input", () => { done.textContent = ""; });
    f.addEventListener("submit", async ev => {
      ev.preventDefault(); save.disabled = true; bad.textContent = "";
      try { d = await api("/api/alerts", {body: name === "more" ? body() : {[name]: body()}}); drawChannels(); const e = $("saved-" + name); if (e) { e.textContent = "Saved"; say("Saved"); } } catch (e) { bad.textContent = e.message; save.disabled = false; }
    });
    done.id = "saved-" + name;
    if (name === "more") test.remove();
    return f;
  }
  function drawChannels() {
    const e = d.email, w = d.webhook, [eOn, fOn] = check("e-on", "Send messages by email", e.on), [host, fHost] = input("e-host", "Mail server", e.host, "The name of the SMTP server, for example smtp.example.com."), [security, fSecurity] = choose("e-security", "Encryption", d.security, e.security), [port, fPort] = input("e-port", "Port", e.port, "", {type: "number", min: 1, max: 65535}),
      [user, fUser] = input("e-user", "User name", e.user, "Empty if the mail server needs none."), [password, fPassword] = input("e-password", "Password", "", e.password_set ? "A password is stored. Leave this empty to keep it." : "It is stored on this server and never shown again.", {type: "password", autocomplete: "new-password"}), [sender, fSender] = input("e-sender", "Sender address", e.sender, "", {type: "email"}),
      [to, fTo] = input("e-to", "Recipients", e.to.join("\n"), "One address per line.", {rows: 3}), [verify, fVerify] = check("e-verify", "Check the certificate of the mail server", e.verify, "Turn this off only for a mail server of your own with a self-signed certificate.");
    security.addEventListener("change", () => { port.value = {starttls: 587, tls: 465, none: 25}[security.value]; });
    const [wOn, gOn] = check("w-on", "Send messages to a webhook", w.on), [format, gFormat] = choose("w-format", "Receiver", d.formats, w.format), [url, gUrl] = input("w-url", "Address", "", w.url_set ? `An address at ${w.url_host} is stored. Leave this empty to keep it.` : "It often contains a secret, so it is never shown again.", {type: "url", placeholder: w.url_set ? "" : "https://"}),
      [secret, gSecret] = input("w-secret", "Signing key", "", (w.secret_set ? "A key is stored. Leave this empty to keep it. " : "Optional. ") + "Your program can then check that a message comes from NetMedic (header X-Netmedic-Signature, HMAC-SHA256).", {type: "password", autocomplete: "new-password"}), [wVerify, gVerify] = check("w-verify", "Check the certificate of the receiver", w.verify);
    const [link, kLink] = input("m-link", "Address of this page", d.link, "Added to each message as a link, for example https://netmedic.example.com/#/monitor.", {type: "url"}), [details, kDetails] = check("m-details", "Include technical details", d.details, "Addresses and measurements. Leave it off if messages go to a service outside your company.");
    channels.replaceChildren(...(d.damaged ? [h("p", {class: "error"}, "The file with the alert settings is damaged. Check the settings below and save them again.")] : []),
      channel("email", "Email", "NetMedic hands the message to your mail server.", [h("div", {class: "wide"}, fOn), fHost, fSecurity, fPort, fUser, fPassword, fSender, fTo, h("div", {class: "wide"}, fVerify)],
        () => ({on: eOn.checked, host: host.value.trim(), security: security.value, port: port.value, user: user.value.trim(), ...(password.value ? {password: password.value} : {}), sender: sender.value.trim(), to: to.value.split(/[\s,;]+/).filter(Boolean), verify: verify.checked})),
      channel("webhook", "Webhook", "For chat programs and for programs of your own.", [h("div", {class: "wide"}, gOn), gFormat, gUrl, gSecret, h("div", {class: "wide"}, gVerify)], () => ({on: wOn.checked, format: format.value, ...(url.value.trim() ? {url: url.value.trim()} : {}), ...(secret.value ? {secret: secret.value} : {}), verify: wVerify.checked})),
      channel("more", "In every message", "Messages say in plain words what happened. They never contain passwords.", [kLink, kDetails], () => ({link: link.value.trim(), details: details.checked})));
  }

  function drawWindows() {
    const names = Object.fromEntries([...m.targets.map(t => [t.key, t.name]), ...d.sites.map(x => [x.key, "Location " + x.name])]), what = w => w.repeat === "once" ? "Once" : w.repeat === "daily" ? "Every day" : w.days.map(x => DAYS[x]).join(", "), length = n => n % 60 ? n + " min" : n / 60 + " h", now = Date.now() / 1000, editor = h("div");
    windows.replaceChildren(h("div", {class: "row spread"}, h("h2", null, "Maintenance windows"), h("div", {class: "row"}, button("Start maintenance now", "tools", () => edit({now: true})), button("Plan maintenance", "plus", () => edit({}), {class: "primary"}))),
      h("p", {class: "dim"}, `During maintenance NetMedic goes on testing, but sends no message, and the time does not count for availability. Times are in the time zone ${d.zone || "of the server"}.`),
      d.windows.length ? table(["Name", "When", "Lasts", "For", "Actions"], d.windows.map(w => [h("b", null, w.name), h("span", null, what(w), w.next && h("span", null, h("br"), w.next[0] <= now ? h("b", null, "Going on, until " + when(w.next[1], true)) : (w.repeat === "once" ? "" : "next: ") + when(w.next[0])), !w.next && h("span", {class: "dim"}, h("br"), "Over")), length(w.minutes), w.targets.length ? w.targets.map(t => names[t] || t).join(", ") : "Everything",
        h("div", {class: "row"}, w.next && h("button", {type: "button", "aria-label": "Edit " + w.name, onclick: () => edit(w)}, "Edit"), confirmButton(w.next && w.next[0] <= now ? "End now" : "Delete", "Are you sure?", async () => { try { d = await api("/api/alerts/windows/" + w.id, {method: "DELETE"}); drawWindows(); } catch (e) { error.textContent = e.message; } }, {"aria-label": "Delete " + w.name}))]), {label: "Maintenance windows"}) : h("p", null, "None is planned."), editor);
    function edit(w) {
      const bad = errorLine(), save = h("button", {class: "primary"}, w.now ? "Start now" : "Save"), [name, fName] = input("p-name", "Name", w.name || "", "For example: router update.", {maxLength: 60}), [repeat, fRepeat] = choose("p-repeat", "Repeat", d.repeat, w.repeat || "once"), [date, fDate] = input("p-date", "Begins", w.repeat === "once" ? w.start : "", "", {type: "datetime-local"}), [clock, fClock] = input("p-clock", "Begins at", w.repeat && w.repeat !== "once" ? w.start : "22:00", "", {type: "time"}),
        [minutes, fMinutes] = choose("p-minutes", "Lasts", [...new Set([15, 30, 60, 120, 240, 480, 720, 1440, w.minutes || 60])].sort((a, b) => a - b).map(n => [n, length(n)]), w.minutes || 60), days = DAYS.map((t, i) => h("input", {type: "checkbox", checked: (w.days || [5]).includes(i), value: i})), fDays = h("fieldset", {class: "wide"}, h("legend", null, "On"), h("div", {class: "checks"}, DAYS.map((t, i) => h("label", {class: "plaincheck"}, days[i], t)))),
        targets = [...m.targets.filter(t => t.watched_now).map(t => [t.key, t.name]), ...d.sites.map(x => [x.key, "Location " + x.name])].map(([key, name]) => [key, h("input", {type: "checkbox", checked: (w.targets || []).includes(key)}), name]), fTargets = h("fieldset", {class: "wide"}, h("legend", null, "Only for these parts"), h("div", {class: "checks"}, targets.map(([, e, t]) => h("label", {class: "plaincheck"}, e, t))), h("small", null, "Choose none for everything."));
      const sync = () => { fRepeat.hidden = !!w.now; fDate.hidden = !!w.now || repeat.value !== "once"; fClock.hidden = !!w.now || repeat.value === "once"; fDays.hidden = !!w.now || repeat.value !== "weekly"; fTargets.hidden = !targets.length; };
      repeat.addEventListener("change", sync);
      const f = h("form", {class: "stack editor", novalidate: true}, h("h3", null, w.now ? "Start maintenance now" : w.id ? "Edit " + w.name : "Plan maintenance"), h("div", {class: "fields"}, fName, fRepeat, fDate, fClock, fMinutes, fDays, fTargets), bad, h("div", {class: "row"}, save, button("Cancel", null, () => editor.replaceChildren())));
      f.addEventListener("submit", async ev => {
        ev.preventDefault(); save.disabled = true; bad.textContent = "";
        const chosen = targets.filter(t => t[1].checked).map(t => t[0]);
        try { d = await api("/api/alerts/windows", {body: {...(w.id ? {id: w.id} : {}), name: name.value.trim(), minutes: Number(minutes.value), targets: chosen, ...(w.now ? {now: true} : {repeat: repeat.value, start: repeat.value === "once" ? date.value.slice(0, 16) : clock.value.slice(0, 5), days: repeat.value === "weekly" ? days.filter(e => e.checked).map(e => Number(e.value)) : []})}}); drawWindows(); say("Saved"); }
        catch (e) { bad.textContent = e.message; save.disabled = false; }
      });
      editor.replaceChildren(f); sync(); name.focus();
    }
  }
  function drawLog() {
    log.replaceChildren(h("div", {class: "row spread"}, h("h2", null, "Messages"), button("Refresh", "again", async () => { try { d = await api("/api/alerts"); drawLog(); } catch (e) { error.textContent = e.message; } })),
      d.messages.length ? table(["When", "Message", "By", "State"], d.messages.map(x => [when(x.created), x.title.replace(/^NetMedic: /, ""), x.channel === "email" ? "Email" : "Webhook", x.sent ? h("span", {class: "row nowrap start"}, statusIcon("healthy", 18), "Sent") : h("span", {class: "row nowrap start"}, statusIcon(x.next ? "waiting" : "problem", 18), h("span", null, x.next ? x.tries ? "Will be tried again. " : "Waiting. " : "Not sent. ", x.error && h("span", {class: "dim"}, x.error)))]), {label: "Messages"}) : h("p", {class: "dim"}, "No message has been sent yet."));
  }
  drawChannels(); drawWindows(); drawLog();
}
