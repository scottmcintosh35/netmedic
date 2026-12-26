// System Health: is NetMedic itself well? And backups: making, checking and restoring them.
import {$, ago, api, button, can, check, choose, confirmButton, duration, errorLine, h, loading, poll, redraw, say, size, state, statusIcon, statusText, table, when} from "/api.js";
import {applyBrand, preferences} from "/frame.js";
import {icon} from "/icons.js";
import {settingsForm} from "/settings.js";

const bytes = n => size(n).replace("iB", "B");             // as in the settings and in the rows from the server

export async function system(box) {
  const error = errorLine(), body = h("div", {class: "stack"}, loading());
  box.append(error, body);
  let known = "";
  function draw(d) {
    const now = JSON.stringify([d.rows, d.journal, d.stored]);
    if (now === known) return;
    known = now;
    const word = {healthy: "NetMedic works as it should", attention: "Something needs attention", problem: "Something is wrong with NetMedic itself", untested: "Nothing to report"}, level = {error: "problem", warning: "attention", info: "info"};
    redraw(body, h("section", {class: "panel verdictbox " + d.status}, h("div", {class: "state " + d.status}, statusIcon(d.status, 36), h("div", null, h("h2", {class: "verdict"}, word[d.status]), h("p", {class: "dim"}, `NetMedic ${d.version}, running for ${duration(d.uptime)} (since ${when(d.started)})`)))),
      h("section", {class: "panel"}, h("h2", null, "Each part"), h("ul", {class: "healthlist"}, d.rows.map(r => h("li", null, statusIcon(r.status, 22), h("div", null, h("b", null, r.name), h("span", {class: "offscreen"}, `: ${statusText(r.status)}`), r.text && h("p", {class: "dim small"}, r.text)), h("p", null, r.link ? h("a", {href: r.link}, r.value) : r.value))))),
      h("section", {class: "panel"}, h("h2", null, "What is stored"), table(["What", {text: "Number", num: true}, {text: "Size", num: true}], [["Monitoring history", d.database.since ? "since " + when(d.database.since) : "–", d.database.size === null ? "–" : bytes(d.database.size)], ["Finished runs", d.stored.runs, bytes(d.stored.runs_size)], ["Captures and other files", d.stored.files, bytes(d.stored.files_size)], ["Backups", d.stored.backups, bytes(d.stored.backups_size)]], {label: "What is stored"}), h("p", {class: "dim small"}, `${bytes(d.disk.free)} of ${bytes(d.disk.total)} are free. Runs with Python ${d.python} on ${d.system}.`)),
      h("section", {class: "panel"}, h("div", {class: "row spread"}, h("h2", null, "Errors and warnings of NetMedic"), d.journal.length && can("settings") ? confirmButton("Clear the list", "Clear it?", async () => { try { known = ""; draw(await api("/api/system/journal", {method: "DELETE"})); } catch (e) { error.textContent = e.message; } }) : null),
        d.journal.length ? h("ul", {class: "changelist"}, d.journal.map(e => h("li", {class: "changeitem " + level[e.level]}, icon(level[e.level], 20), h("div", null, h("p", null, e.text), h("p", {class: "dim small"}, `${e.source}, ${when(e.last)}`, e.count > 1 && `, ${e.count} times since ${when(e.time)}`))))) : h("p", {class: "row nowrap start"}, statusIcon("healthy", 20), h("span", null, "There were none."))));
  }
  state.leave = poll(async alive => { const d = await api("/api/system"); if (alive()) { error.textContent = ""; draw(d); } }, 15000, e => { if (e.status !== 401) error.textContent = e.message; });
}

// --- backups ------------------------------------------------------------------------------------------------------
export async function backup(box) {
  const error = errorLine(), top = h("section", {class: "panel"}), work = h("div", {class: "stack"}), list = h("section", {class: "panel"}), importer = h("input", {type: "file", accept: ".zip,.nmb", class: "offscreen", tabIndex: -1, "aria-label": "Backup file", id: "b-file"});
  let d = await api("/api/backup");
  const form = await settingsForm(["backup"], {}, async () => { d = await api("/api/backup"); draw(); });
  box.append(error, top, work, list, form);
  const history = h("input", {type: "checkbox"}), secret = h("input", {type: "checkbox", disabled: !d.encryption}), password = h("input", {type: "password", id: "b-password", autocomplete: "new-password", maxLength: 200, "aria-describedby": "b-password-help"}), again = h("input", {type: "password", id: "b-again", autocomplete: "new-password", maxLength: 200}), lock = h("input", {type: "checkbox", disabled: !d.encryption}), fields = h("div", {class: "fields", hidden: true}, h("div", {class: "field"}, h("label", {htmlFor: "b-password"}, "Password for the backup"), password, h("small", {id: "b-password-help"}, "At least 12 characters. Without it, nobody can open the backup, and NetMedic does not store it.")), h("div", {class: "field"}, h("label", {htmlFor: "b-again"}, "The password once more"), again));
  const make = h("button", {class: "primary"}, icon("archive", 18), h("span", null, "Make a backup now")), busy = h("p", {role: "status", class: "saved"});
  const sync = () => { if (secret.checked) lock.checked = true; lock.disabled = !d.encryption || secret.checked; fields.hidden = !lock.checked; };
  secret.addEventListener("change", sync); lock.addEventListener("change", sync);
  const maker = h("form", {class: "stack", novalidate: true}, h("div", {class: "checks column"}, h("label", {class: "plaincheck"}, history, h("span", null, h("b", null, "With the monitoring history"), h("br"), h("span", {class: "dim"}, "Measurements, incidents, notifications and stored runs, the traffic of switch ports, and tickets. The file becomes much larger."))), h("label", {class: "plaincheck"}, lock, h("span", null, h("b", null, "Encrypt it"), h("br"), h("span", {class: "dim"}, d.encryption ? "With a password that you choose." : "Not possible here: the Python package \"cryptography\" is not installed on the server. The Docker image contains it."))),
    h("label", {class: "plaincheck"}, secret, h("span", null, h("b", null, "With passwords and keys"), h("br"), h("span", {class: "dim"}, "Of accounts, the mail server, the webhook, the locations and the connections to other systems. Only in an encrypted backup. The main password and captured traffic are never included.")))), fields, h("div", {class: "row"}, make, button("Open a backup file", "folder", () => importer.click()), importer), busy);
  maker.addEventListener("submit", async ev => {
    ev.preventDefault(); error.textContent = busy.textContent = "";
    if (lock.checked && password.value !== again.value) { error.textContent = "The two passwords are not the same."; return; }
    make.disabled = true; busy.textContent = "Working…";
    try { d = await api("/api/backup", {body: {history: history.checked, private: secret.checked, ...(lock.checked ? {password: password.value} : {})}}); password.value = again.value = ""; draw(); busy.textContent = "The backup is ready. Download it, so that it survives if this server fails."; } catch (e) { error.textContent = e.message; busy.textContent = ""; }
    make.disabled = false;
  });
  importer.addEventListener("change", async () => {
    const file = importer.files[0]; importer.value = ""; if (!file) return;
    error.textContent = ""; busy.textContent = "Uploading…";
    try { d = await api("/api/backup/upload", {file}); draw(); open(d.files.find(f => f.name === d.made)); } catch (e) { error.textContent = e.message; }
    busy.textContent = "";
  });
  top.append(h("h2", null, "Backups"), h("p", null, "A backup holds everything that people entered: settings, saved services, devices, locations, accounts and connections without their passwords, maintenance windows, baselines, branding, dashboards, wallboards, the network map and the status page."), maker);
  function draw() {
    redraw(list, h("h2", null, "Stored on this server"), h("p", {class: "dim"}, d.every ? d.error ? `The last scheduled backup failed: ${d.error}. NetMedic tries again within an hour.` : `The next scheduled backup is due ${when(d.next)}.` : "Backups by schedule are turned off. Turn them on below."),
      d.files.length ? table(["Backup", "Made", {text: "Size", num: true}, "Actions"], d.files.map(f => [h("span", null, h("b", null, f.kind_text), f.encrypted && h("span", {class: "badge running inline"}, "Encrypted"), !f.readable && h("span", {class: "badge problem inline"}, "Damaged"), h("span", {class: "dim small"}, h("br"), f.encrypted ? "What it contains is shown after its password was entered" : f.readable ? `${f.history ? "With history" : "Without history"}, NetMedic ${f.version}` : "It cannot be read")), h("span", {title: f.name}, when(f.time), h("span", {class: "dim small"}, h("br"), ago(f.time, d.now))), bytes(f.size),
        h("div", {class: "row"}, f.kind === "safety" ? null : h("a", {class: "button", href: "/api/backup/files/" + f.name, download: f.name, "aria-label": `Download the backup of ${when(f.time)}`}, icon("download", 18), h("span", null, "Download")), h("button", {type: "button", disabled: !f.readable, "aria-label": `Check and restore the backup of ${when(f.time)}`, onclick: () => open(f)}, "Check and restore"), confirmButton("Delete", "Delete for good?", async () => { try { d = await api("/api/backup/files/" + f.name, {method: "DELETE"}); draw(); } catch (e) { error.textContent = e.message; } }, {"aria-label": `Delete the backup of ${when(f.time)}`}))]), {label: "Backups"})
        : h("p", null, "None yet."), h("p", {class: "dim small"}, "Before each restore, NetMedic saves the present state by itself. Such a safety backup holds the passwords as well, so it stays on this server."));
  }
  async function open(f, key = "") {
    error.textContent = "";
    const show = x => { work.replaceChildren(x); x.scrollIntoView({block: "start"}); };
    if (f.encrypted && !key) {
      const p = h("input", {type: "password", id: "b-open", autocomplete: "off"}), g = h("form", {class: "panel"}, h("h2", null, "This backup is encrypted"), h("div", {class: "field"}, h("label", {htmlFor: "b-open"}, "Its password"), p), h("div", {class: "row"}, h("button", {class: "primary"}, "Open"), button("Cancel", null, () => work.replaceChildren())));
      g.addEventListener("submit", ev => { ev.preventDefault(); if (p.value) open(f, p.value); }); show(g); p.focus({preventScroll: true}); return;
    }
    show(h("section", {class: "panel"}, h("p", {class: "current row nowrap", role: "status"}, statusIcon("running", 22), "Checking every file in the backup…")));
    let x;
    try { x = await api("/api/backup/check", {body: {name: f.name, ...(key ? {password: key} : {})}}); } catch (e) { show(h("section", {class: "panel verdictbox problem"}, h("h2", null, "This backup cannot be used"), h("p", null, e.message), h("div", {class: "row"}, f.encrypted && button("Try another password", "again", () => open(f)), button("Close", null, () => work.replaceChildren())))); return; }
    const boxes = x.parts.map(p => [p, h("input", {type: "checkbox", checked: p.changes.length > 0 && p.part !== "history", disabled: !p.changes.length, "aria-label": "Restore: " + p.label})]), bad = errorLine(), any = x.parts.some(p => p.changes.length);
    const go = confirmButton("Restore the chosen parts", "Restore now?", async () => {
      const parts = boxes.filter(b => b[1].checked).map(b => b[0].part); bad.textContent = "";
      if (!parts.length) { bad.textContent = "Choose at least one part."; return; }
      go.disabled = true; go.textContent = "Restoring…";
      try { d = await api("/api/backup/restore", {body: {name: f.name, parts, ...(key ? {password: key} : {})}}); state.me = await api("/api/session"); applyBrand(state.me.brand); preferences.apply(); draw(); say("Restored");
        show(h("section", {class: "panel verdictbox healthy"}, h("h2", null, "The backup was restored"), h("p", null, `Restored: ${x.parts.filter(p => parts.includes(p.part)).map(p => p.label).join(", ")}.`), h("p", {class: "dim"}, "The state from before is in the list below, as \"Made before a restore\". Restore that one to undo this."), h("div", {class: "row"}, button("Close", null, () => work.replaceChildren())))); } catch (e) { bad.textContent = e.message; go.disabled = false; go.textContent = "Restore the chosen parts"; }
    }, {class: "primary danger-solid"});
    show(h("section", {class: "panel"}, h("h2", {tabIndex: -1}, "What restoring would change"), h("p", null, statusIcon("healthy", 18), ` The backup is complete and undamaged. It was made on ${when(x.created)} by NetMedic ${x.version}${x.site_name ? " of " + x.site_name : ""} on the server ${x.host}.`, x.version !== x.this_version && ` This is NetMedic ${x.this_version}; it can read it.`), x.notes.map(n => h("p", {class: "row nowrap start"}, statusIcon("attention", 18), h("span", null, n))),
      h("ul", {class: "restorelist"}, boxes.map(([p, e]) => h("li", null, h("label", {class: "plaincheck"}, e, h("b", null, p.label)), p.changes.length ? h("ul", null, p.changes.slice(0, 12).map(c => h("li", null, c)), p.changes.length > 12 && h("li", {class: "dim"}, `and ${p.changes.length - 12} more`)) : h("p", {class: "dim"}, "The same as now."), p.warnings.map(w => h("p", {class: "row nowrap start"}, statusIcon("attention", 18), h("span", null, w)))))),
      h("p", {class: "dim"}, "Nothing has been changed yet. Before the restore, NetMedic saves the present state. If something goes wrong, it puts everything back."), bad, h("div", {class: "row"}, any ? go : null, button("Cancel", null, () => work.replaceChildren()))));
    work.querySelector("h2").focus({preventScroll: true});
  }
  draw();
}
