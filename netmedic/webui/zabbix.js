// The problems of Zabbix: a list, one problem in plain words with what to do, and the settings page's import of hosts.
import {ago, api, button, can, choose, duration, errorLine, h, input, linkButton, monitorTabs, pager, plural, poll, queryText, redraw, say, solve, state, statusIcon, table, when} from "/api.js";
import {extend, stateLine} from "/connections.js";
import {icon} from "/icons.js";

const outside = (href, text) => h("a", {class: "button", href, target: "_blank", rel: "noopener noreferrer"}, icon("arrow", 18), h("span", null, text));
export const levelBadge = p => h("span", {class: "badge " + (p.end ? "healthy" : p.status === "untested" ? "" : p.status)}, statusIcon(p.end ? "healthy" : p.status, 16), p.level);
const stateWords = (p, now) => p.end ? `Over${p.cut ? " (its check was turned off or deleted)" : ""}, lasted ${duration(p.end - p.start)}` : `For ${duration(now - p.start)}`;
const seenWords = p => p.acked ? "Acknowledged" : p.end ? "Nobody acknowledged it" : "Not acknowledged";
export const zabbixPage = (main, id, query) => id ? one(main, id) : list(main, query);

/** Problems as a table, also for the page of a device and of an incident. */
export const problemTable = (rows, now, device = true) => table(["Problem", ...(device ? ["Device"] : []), "Since", "State"], rows.map(p => [h("div", {class: "stack tight"}, h("div", {class: "row nowrap start"}, statusIcon(p.end ? "healthy" : p.status, 20), h("span", null, h("a", {href: "#/zabbix/" + p.event}, p.name), h("span", {class: "dim small"}, h("br"), p.level))), h("p", {class: "dim small"}, p.means)),
  ...(device ? [p.device ? h("a", {href: "#/devices/" + p.device}, p.device_name) : p.host || "–"] : []), h("span", {title: ago(p.start, now)}, when(p.start)), h("span", null, stateWords(p, now), h("br"), h("span", {class: "dim small"}, [seenWords(p), p.suppressed && "hidden by maintenance in Zabbix"].filter(Boolean).join(", ")), (p.cases || []).length ? h("span", {class: "small"}, h("br"), h("a", {href: "#/incidents/" + p.cases[0].id}, "Incident here")) : null)]), {label: "Problems in Zabbix", class: "wideleft"});

function list(main, query) {
  const f = {q: query.get("q") || "", state: query.get("state") || "active", least: query.get("least") || "0", device: query.get("device") || "", page: 0}, error = errorLine(), top = h("section", {class: "panel"}), filters = h("div", {class: "filters", role: "search"}), found = h("p", {class: "dim", role: "status"}), rows = h("div");
  let known = "", built = false, wait;
  main.append(h("div", {class: "pagehead"}, h("h1", null, "Problems in Zabbix"), h("p", {class: "lead"}, "What Zabbix has found, in plain words.")), monitorTabs("zabbix"), error, top, h("section", {class: "panel"}, filters, found, rows));
  const failed = e => { if (e.status !== 401) error.textContent = e.message; }, again = () => { f.page = 0; known = ""; load().catch(failed); };
  function build(d) {
    built = true;
    const search = h("input", {type: "search", id: "z-q", value: f.q, placeholder: "Problem or device", autocomplete: "off", oninput: () => { clearTimeout(wait); wait = setTimeout(() => { f.q = search.value.trim(); again(); }, 300); }}), pick = (key, label, options) => { const [e, box] = choose("z-" + key, label, options, f[key]); e.addEventListener("change", () => { f[key] = e.value; again(); }); return box; };
    filters.append(h("div", {class: "field grow"}, h("label", {htmlFor: "z-q"}, "Search"), search), pick("state", "State", [["active", "Active now"], ["past", "Over"], ["all", "All"]]), pick("least", "Severity", [["0", "All"], ...d.levels.slice(1).map(([k, t]) => [String(k), k === 5 ? t : `${t} and higher`])]));
  }
  async function load(alive = () => true) {
    const d = await api("/api/zabbix" + queryText(f));
    if (!alive()) return;
    error.textContent = "";
    if (!built) build(d);
    const now = JSON.stringify([d.problems, d.state, f, Math.floor(d.now / 60)]);
    if (now === known) return;
    known = now;
    redraw(top, stateLine(d.state, d.now), d.state.error && d.state.worked ? h("p", {class: "dim"}, "What you see below is from the last successful synchronization.") : null);
    redraw(found, plural(d.total, "problem"), f.device && [" of one device. ", h("a", {href: "#/zabbix"}, "Show all")]);
    redraw(rows, d.problems.length ? problemTable(d.problems, d.now) : h("p", null, f.q || f.least !== "0" ? "Nothing fits." : f.state === "active" ? d.state.worked ? "Zabbix reports no problem now." : "Nothing has been read yet." : "None."), pager(d, p => { f.page = p; known = ""; load().catch(failed); }));
  }
  state.leave = poll(load, 15000, failed);
}

function one(main, id) {
  const error = errorLine(), head = h("div", {class: "pagehead"}, h("h1", null, "Problem")), box = h("section", {class: "panel verdictbox"}, h("p", {class: "dim"}, "Loading…")), said = h("div"), text = h("textarea", {id: "z-ack", rows: 2, maxLength: 1500, "aria-describedby": "z-ack-help"}), send = h("button", {class: "primary"}, "Acknowledge in Zabbix");
  const form = h("form", {class: "stack tight", hidden: true}, h("div", {class: "field wide"}, h("label", {htmlFor: "z-ack"}, "What do you do about it?"), text, h("small", {id: "z-ack-help"}, "Zabbix shows this text with your name. The problem stays open there until its measurements are good again.")), h("div", {class: "row"}, send)), notes = h("section", {class: "panel"}, h("h2", null, "Notes in Zabbix"), said, form);
  let known = "";
  main.append(h("nav", {class: "crumbs", "aria-label": "Way back"}, h("a", {href: "#/zabbix"}, icon("back", 16), "All problems in Zabbix")), head, error, box, notes);
  form.addEventListener("submit", async ev => { ev.preventDefault(); send.disabled = true; error.textContent = ""; try { draw(await api("/api/zabbix/" + id, {body: {acknowledge: text.value}})); text.value = ""; say("Sent to Zabbix"); } catch (e) { error.textContent = e.message; } send.disabled = false; });
  function draw(d) {
    const p = d.problem, target = p.host_data.address || "", now = JSON.stringify(d.problem) + Math.floor(d.now / 60);
    if (now === known) return;
    known = now; document.title = p.name + " - NetMedic";
    redraw(head, h("h1", null, p.name), h("p", {class: "dim"}, [p.host, "Zabbix"].filter(Boolean).join(" · ")));
    box.className = "panel verdictbox " + (p.end ? "healthy" : p.status === "untested" ? "" : p.status);
    const test = p.test && can("solve") ? button("Test it from here", "play", async ev => { const b = ev.currentTarget; b.disabled = true; try { await solve({problem: p.test, ...(["app", "website"].includes(p.test) && target ? {target} : {}), note: `Zabbix: ${p.name}`.slice(0, 900)}); } catch (e) { error.textContent = e.message; b.disabled = false; } }, {class: "primary"}) : null, needs = ["app", "website"].includes(p.test) && !target;
    redraw(box, h("div", {class: "row"}, levelBadge(p), h("span", null, stateWords(p, d.now)), p.suppressed && h("span", {class: "badge"}, "Maintenance in Zabbix")), h("h2", null, "What does it mean?"), h("p", null, p.means), h("h2", null, "What to do"), h("p", null, p.todo),
      h("dl", {class: "kv"}, [["Began", when(p.start)], ["Ended", p.end && when(p.end)], ["Device", p.device ? h("a", {href: "#/devices/" + p.device}, p.device_name) : p.host], ["Address", target && h("span", {class: "mono"}, target)], ["Measured", p.values], ["Acknowledged", p.acked ? "Yes" : "Not yet"], ["Before this", p.before ? `${p.before} times in 30 days` : "Not in the last 30 days"], ["Host groups", (p.host_data.groups || []).join(", ")]].filter(r => r[1]).map(([k, v]) => [h("dt", null, k), h("dd", null, v)])),
      p.cases.length ? h("p", null, "Incident in NetMedic at the same time: ", p.cases.map((c, i) => [i ? ", " : "", h("a", {href: "#/incidents/" + c.id}, `${c.name}, ${when(c.start)}`)])) : null,
      h("div", {class: "row"}, !needs && test, p.link && outside(p.link, "Open in Zabbix"), p.host_link && outside(p.host_link, "The host in Zabbix"), h("span", {id: "z-more", class: "row"})));
    redraw(said, p.said.length ? h("ul", {class: "plainlist"}, p.said.map(n => h("li", null, h("span", {class: "dim small"}, [n.who, when(n.time)].filter(Boolean).join(", ")), h("br"), h("span", {class: "pre"}, n.text || (n.did & 2 ? "Acknowledged" : "Changed"))))) : h("p", {class: "dim"}, "None yet."));
    form.hidden = !d.may || !can("zabbix") || !!p.end; send.textContent = p.acked ? "Add the note in Zabbix" : "Acknowledge in Zabbix";
  }
  state.leave = poll(async alive => { const d = await api("/api/zabbix/" + id); if (alive()) draw(d); }, 15000, e => { if (e.status !== 401) error.textContent = e.message; });
}

/** On the home page: how many problems there are, and the worst of them. */
export async function zabbixWidget(box) {
  const d = await api("/api/zabbix/widget"), n = Object.values(d.counts).reduce((a, b) => a + b, 0);
  redraw(box, h("section", {class: "panel", "aria-label": "Zabbix"}, h("div", {class: "row spread"}, h("h2", null, "Zabbix"), h("a", {href: "#/zabbix"}, "Show all")), d.state.status === "healthy" ? null : stateLine(d.state, Date.now() / 1000),
    n ? h("div", {class: "row"}, [...d.levels].reverse().filter(([k]) => d.counts[k]).map(([k, t]) => { const look = k > 3 ? "problem" : k > 1 ? "attention" : ""; return h("span", {class: "badge " + look}, statusIcon(look || "untested", 16), `${d.counts[k]} ${t}`); })) : d.state.worked ? h("p", {class: "row"}, statusIcon("healthy", 20), "Zabbix reports no problem now.") : null,
    n ? h("ul", {class: "plainlist"}, d.problems.map(p => h("li", {class: "row nowrap start"}, statusIcon(p.status, 18), h("span", null, h("a", {href: "#/zabbix/" + p.event}, p.name), h("span", {class: "dim"}, ` ${p.device_name || p.host}, for ${duration(Date.now() / 1000 - p.start)}`))))) : null));
}

// --- Settings > Connections > Zabbix
extend("zabbix", async () => ({
  after: d => ({send: h("div", {class: "stack tight"}, d.send && d.send.on ? h("p", {class: "row nowrap start"}, statusIcon(d.send.error ? "problem" : d.send.worked ? "healthy" : "untested", 18), h("span", null, d.send.error || (d.send.info.waiting ? "Zabbix knows the list and is making the items. The first values follow in a few minutes." : d.send.worked ? `Last sent ${ago(d.send.worked, d.now)}: ${plural(d.send.info.sent, "value")}${d.send.info.refused ? `, ${d.send.info.refused} refused` : ""}` : "Nothing was sent yet"))) : null,
    h("div", {class: "row"}, h("a", {class: "button", href: "/api/connections/zabbix/template", download: "netmedic-zabbix-template.yaml"}, icon("download", 18), h("span", null, "Download the template"))))}),
  below: async d => d.on ? [importer(), hosts()] : [],
}));
function importer() {
  const box = h("div"), error = errorLine(), start = button("Choose host groups", "plus", async () => {
    start.disabled = true; error.textContent = "";
    try {
      const {groups} = await api("/api/connections/zabbix/groups"), boxes = groups.map(g => [g.id, h("input", {type: "checkbox"}), g.name]), next = button("Show the preview", "arrow", async () => { next.disabled = true; error.textContent = ""; try { await preview(boxes.filter(b => b[1].checked).map(b => b[0])); } catch (e) { error.textContent = e.message; } next.disabled = false; }, {class: "primary"});
      box.replaceChildren(groups.length ? h("fieldset", null, h("legend", null, "Host groups"), h("div", {class: "checks scroll tall"}, boxes.map(([, e, t]) => h("label", {class: "plaincheck"}, e, t)))) : h("p", null, "The token may not see any host group with hosts."), h("div", {class: "row"}, groups.length ? next : null, button("Cancel", null, () => box.replaceChildren())));
    } catch (e) { error.textContent = e.message; }
    start.disabled = false;
  });
  async function preview(groups) {
    const d = await api("/api/connections/zabbix/preview", {body: {groups}}), kinds = Object.fromEntries(d.categories), rows = d.rows.map(r => ({...r, box: h("input", {type: "checkbox", checked: r.do === "new" && !r.off || r.do === "join", disabled: r.do === "known", "aria-label": "Take over " + r.name}), pick: r.do === "ask" ? h("select", {"aria-label": "Which device is " + r.name}, h("option", {value: ""}, "A new device"), r.choices.map(([k, t]) => h("option", {value: k}, t))) : null}));
    const [location_, fLocation] = input("zi-location", "Location of new devices", "", "Empty: as in the inventory of Zabbix.", {maxLength: 60}), [department, fDepartment] = input("zi-department", "Department of new devices", "", "", {maxLength: 60}), bad = errorLine(), what = r => r.do === "known" ? h("span", null, "Already joined with ", h("a", {href: "#/devices/" + r.device}, r.device_name)) : r.do === "join" ? h("span", null, "Is joined with ", h("a", {href: "#/devices/" + r.device}, r.device_name), h("span", {class: "dim"}, ` (${r.why})`)) : r.do === "ask" ? h("span", null, "More than one device fits: ", r.pick) : "New device";
    const go = button("Import", "archive", async () => { go.disabled = true; bad.textContent = ""; try { const x = await api("/api/connections/zabbix/import", {body: {groups, location: location_.value.trim(), department: department.value.trim(), rows: rows.filter(r => r.box.checked).map(r => ({ref: r.ref, device: r.do === "join" ? r.device : r.pick && r.pick.value ? Number(r.pick.value) : null}))}}); box.replaceChildren(h("p", {class: "saved", role: "status"}, `Done: ${x.added} added, ${x.joined} joined with devices that were there.`), x.skipped.length ? h("ul", {class: "plainlist"}, x.skipped.map(t => h("li", null, t))) : "", h("div", {class: "row"}, linkButton("Show the devices", "server", "#/devices"))); say("Imported"); } catch (e) { bad.textContent = e.message; go.disabled = false; } }, {class: "primary"});
    box.replaceChildren(h("h3", {tabIndex: -1}, `Preview: ${plural(rows.length, "host")}`), h("p", {class: "dim"}, "Nothing has been changed yet. Joining changes nothing in the device; it only connects it with the host."), rows.length ? table(["Take over", "Host", "Address", "Kind", "What happens"], rows.map(r => [r.box, h("span", null, h("b", null, r.name), h("span", {class: "dim small"}, h("br"), [r.groups.join(", "), r.off && "turned off in Zabbix"].filter(Boolean).join(" · "))), h("span", {class: "mono"}, r.address || "–"), kinds[r.category], what(r)]), {label: "Hosts"}) : h("p", null, "There are no hosts in these groups."), h("div", {class: "fields"}, fLocation, fDepartment), bad, h("div", {class: "row"}, go, button("Cancel", null, () => box.replaceChildren())));
    box.querySelector("h3").focus({preventScroll: true});
  }
  return h("section", {class: "panel"}, h("div", {class: "row spread"}, h("h2", null, "Import hosts"), start), h("p", {class: "dim"}, "Take over hosts of Zabbix into the list of devices. You see first what will happen."), error, box);
}
function hosts() {
  const body = h("div", null, h("p", {class: "dim"}, "Loading…")), error = errorLine();
  let open = false;
  async function load() {
    const [d, all] = await Promise.all([api("/api/connections/zabbix/hosts"), api("/api/devices")]), known = all.devices.filter(x => x.state === "known").map(x => [String(x.id), x.name]);
    redraw(body, d.hosts.length ? table(["Host", "Address", "Device in NetMedic"], d.hosts.slice(0, 500).map(x => { const e = h("select", {"aria-label": "Device for " + x.name, onchange: async () => { error.textContent = ""; try { await api("/api/connections/zabbix/link", {body: {ref: x.ref, device: e.value ? Number(e.value) : null}}); say("Saved"); await load(); } catch (y) { error.textContent = y.message; } }}, h("option", {value: ""}, "None"), known.map(([k, t]) => h("option", {value: k, selected: k === String(x.device)}, t))); return [h("span", null, h("a", {href: x.link, target: "_blank", rel: "noopener noreferrer"}, x.name), h("span", {class: "dim small"}, h("br"), x.groups.join(", "))), h("span", {class: "mono"}, x.address || "–"), h("div", {class: "stack tight"}, e, x.how && h("span", {class: "dim small"}, x.how))]; }), {label: "Hosts of Zabbix"}) : h("p", null, "None yet."));
  }
  return h("details", {class: "panel", ontoggle: ev => { if (ev.currentTarget.open && !open) { open = true; load().catch(e => { error.textContent = e.message; }); } }}, h("summary", null, "Which host is which device?"), h("p", {class: "dim"}, "NetMedic joins them by itself where the hardware address, the address or the name fits exactly one device. You can correct it here."), error, body);
}
