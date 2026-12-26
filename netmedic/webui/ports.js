// The ports of a switch as a picture, the details and the history of one port, and the health of a device.
import {$, ago, api, bits, button, check, choose, confirmButton, duration, errorLine, h, input, linkButton, plural, poll, redraw, say, state, statusIcon, table, upper, when} from "/api.js";
import {portCharts} from "/charts.js";
import {stepList} from "/connections.js";
import {icon} from "/icons.js";
import {ticketBox} from "/tickets.js";

const LOOK = {connected: ["healthy", "Connected"], warning: ["attention", "Connected, with a warning"], fault: ["problem", "Fault"], empty: ["untested", "Not connected"], off: ["stopped", "Turned off in the switch"]};
const nothing = "Not reported";
const portNumber = p => { const m = /(\d+)\D*$/.exec(p.name); return m ? m[1] : p.name.slice(0, 4); };
const vlanText = (p, names) => p.vlan || p.tagged.length ? [p.vlan && `${p.vlan}${names[p.vlan] ? ` (${names[p.vlan]})` : ""}`, p.tagged.length && `tagged: ${p.tagged.slice(0, 12).join(", ")}${p.tagged.length > 12 ? ` and ${p.tagged.length - 12} more` : ""}`].filter(Boolean).join("; ") : p.trunk ? "Trunk" : null;
const shownName = p => p.note || p.alias || "";
const describe = p => [`Port ${p.name}`, shownName(p), LOOK[p.look][1], p.uplink && "uplink", p.speed_text, ...p.words].filter(Boolean).join(", ");

const zabbixList = rows => rows.length ? h("ul", {class: "plainlist"}, rows.map(x => h("li", {class: "row nowrap start"}, statusIcon(x.status, 20), h("span", null, "Zabbix: ", h("a", {href: "#/zabbix/" + x.event}, x.name), h("span", {class: "dim"}, ` since ${when(x.start)}`))))) : null;
export async function portsPage(main, id, query) {
  const error = errorLine(), body = h("div", {class: "stack"}, h("p", {class: "dim"}, "Loading…")), editor = h("div"), face = h("section", {class: "panel"}), detail = h("section", {class: "panel", id: "port", tabIndex: -1, hidden: true}), rest = h("div", {class: "stack"}), head = h("div");
  let d = null, chosen = Number(query.get("port")) || null, period = "24h", known = "", shown = null;
  main.append(head, error, editor, body);
  const failed = e => { if (e.status !== 401) error.textContent = e.message; };
  const send = async (path, options) => { error.textContent = ""; try { draw(await api(`/api/ports/${id}${path}`, options)); return true; } catch (e) { failed(e); return false; } };
  const setup = () => { const f = setupForm(d, async b => { draw(await api("/api/ports/" + id, {body: b})); editor.replaceChildren(); await send("/read", {body: {}}); }, () => editor.replaceChildren(), async () => { if (await send("", {method: "DELETE"})) { editor.replaceChildren(); say("It is not read any more"); } }); editor.replaceChildren(f); f.scrollIntoView({block: "start"}); f.first.focus({preventScroll: true}); };

  function draw(x) {
    d = x;
    const now = JSON.stringify({...d, now: Math.floor(d.now / 30), tried: 0});
    if (now === known) return;
    known = now; document.title = `${d.device.name}: ports - NetMedic`;
    redraw(head, h("div", {class: "stack"}, h("nav", {class: "crumbs", "aria-label": "Way back"}, h("a", {href: "#/devices"}, icon("back", 16), "All devices")), h("div", {class: "pagehead"}, h("h1", null, d.device.name)), h("nav", {class: "tabs", "aria-label": d.device.name}, h("a", {href: "#/devices/" + id}, "Overview"), h("a", {href: `#/devices/${id}/ports`, "aria-current": "page"}, "Ports and health"))));
    if (!d.ready) {
      redraw(body, h("section", {class: "panel"}, h("h2", null, "Nothing is read from this device yet"), h("p", null, "With SNMP, NetMedic can show the ports of a switch, their traffic and errors, and the health of a device such as temperature, fans and batteries. It only reads and cannot change the device."),
        !d.may ? h("p", {class: "dim"}, "An administrator can set this up.") : h("div", {class: "row"}, button("Set up", "settings", setup, {class: "primary"}))));
      return;
    }
    const i = d.identity, facts = [["Manufacturer", i.maker], ["Model", i.model], ["Serial number", i.serial && h("span", {class: "mono"}, i.serial)], ["Firmware", i.version], ["Running for", i.uptime !== null && i.uptime !== undefined ? duration(i.uptime) : null], ["Name in the device", i.name], ["Place in the device", i.place]].filter(r => r[1]);
    const bar = h("section", {class: "panel"}, h("div", {class: "row spread start"}, h("div", {class: "stack tight"}, h("div", {class: "row"}, h("span", {class: "badge " + (!d.on ? "" : d.error ? "problem" : d.worked ? "healthy" : "")}, statusIcon(!d.on ? "untested" : d.error ? "problem" : d.worked ? "healthy" : "untested", 16), !d.on ? "Reading is turned off" : d.error ? "Cannot be read now" : d.worked ? "Read" : "Not read yet"), d.worked ? h("span", {class: "dim", title: when(d.worked)}, `Last reading: ${ago(d.worked, d.now)}`) : null), d.error && h("p", {class: "error"}, d.error), d.error && d.worked ? h("p", {class: "dim"}, "What you see below is from the last successful reading.") : null, d.moved ? h("p", {class: "hint"}, "The address of the device in the list was changed. It is still read at the old one; change that here if it is right.") : null),
      h("div", {class: "row"}, d.on && button("Read now", "again", async ev => { ev.currentTarget.disabled = true; await send("/read", {body: {}}); say("Read"); }, {id: "read-now"}), d.may && button("Settings", "settings", setup))), facts.length ? h("dl", {class: "kv"}, facts.map(([k, v]) => [h("dt", null, k), h("dd", null, v)])) : null);
    redraw(body, bar, (d.problems || []).some(x => !x.port) ? h("section", {class: "panel"}, h("h2", null, "Problems in Zabbix"), zabbixList(d.problems.filter(x => !x.port))) : null, d.ports.length ? face : null, d.ports.length ? detail : null, health(d), rest);
    if (d.ports.length) { drawFace(); drawPort(); }
    redraw(rest, d.events.length ? h("section", {class: "panel"}, h("h2", null, "What happened"), h("ul", {class: "plainlist"}, d.events.slice(0, 15).map(e => h("li", null, h("span", {class: "dim small"}, when(e.time)), h("br"), e.text)))) : null, d.missing.length && d.worked ? h("section", {class: "panel"}, h("h2", null, "What this device does not report"), h("p", null, d.missing.join(", ") + "."), h("p", {class: "dim"}, "Not every device offers every value over SNMP, and sometimes the access may only see a part. NetMedic shows nothing in place of a missing value.")) : null);
  }
  const small = p => {
    const [st] = LOOK[p.look], b = h("button", {type: "button", class: "port " + p.look + (p.uplink ? " uplink" : ""), "data-port": p.id, title: describe(p), "aria-label": describe(p), "aria-pressed": String(p.id === chosen), onclick: () => { chosen = p.id === chosen ? null : p.id; history.replaceState(null, "", `#/devices/${id}/ports${chosen ? "?port=" + chosen : ""}`); shown = null; drawFace(); drawPort(); if (chosen) { detail.scrollIntoView({block: "nearest"}); } }},
      h("span", {class: "portnumber"}, portNumber(p)), p.look === "empty" ? h("span", {class: "portempty"}) : statusIcon(st, 15), p.uplink && h("span", {class: "uplinkmark", "aria-hidden": "true"}));
    return b;
  };
  function drawFace() {
    const by = Object.fromEntries(d.ports.map(p => [p.id, p])), count = k => d.ports.filter(p => p.look === k).length, item = (k, text) => h("li", null, h("span", {class: "portkey " + k}, k === "uplink" ? h("span", {class: "uplinkmark"}) : k === "empty" ? null : statusIcon(LOOK[k][0], 13)), text);
    const parts = d.blocks.map(b => { const columns = b.rows[0].map((_, i) => b.rows.map(r => r[i]).filter(x => x !== undefined && x !== null)); return h("div", {class: "portblock"}, b.name && h("h3", null, b.name), h("div", {class: "portrow", role: "group", "aria-label": b.name || "Ports"}, columns.map(c => h("div", {class: "portcolumn"}, c.map(x => small(by[x])))))); });
    redraw(face, h("div", {class: "row spread"}, h("h2", null, plural(d.ports.length, "port")), h("p", {class: "dim"}, [`${count("connected") + count("warning")} connected`, count("warning") && `${count("warning")} with a warning`, count("fault") && plural(count("fault"), "fault")].filter(Boolean).join(", "))), h("div", {class: "faceplate"}, parts),
      h("ul", {class: "legend"}, item("connected", "Connected"), item("empty", "Not connected"), item("warning", "Warning"), item("fault", "Fault"), item("off", "Turned off"), item("uplink", "Uplink")), chosen ? null : h("p", {class: "dim"}, "Choose a port to see its details and its history."),
      h("details", {id: "port-table", open: !!($("port-table") || {}).open}, h("summary", null, "Show all ports as a table"), table(["Port", "State", "Speed", {text: "In", num: true}, {text: "Out", num: true}, {text: "Used", num: true}, "VLAN", "Connected to"], d.ports.map(p => [h("span", null, h("b", null, p.name), shownName(p) && h("span", {class: "dim small"}, h("br"), shownName(p))), h("span", {class: "row nowrap start"}, statusIcon(LOOK[p.look][0], 18), h("span", null, p.look_text, p.uplink && ", uplink")), p.speed_text ? p.speed_text + (p.duplex === "half" ? ", half duplex" : "") : "–", p.input === null || p.input === undefined ? "–" : bits(p.input), p.output === null || p.output === undefined ? "–" : bits(p.output), p.used === null || p.used === undefined ? "–" : p.used + "%", vlanText(p, d.vlans) || "–", there(p) || "–"]), {label: "Ports"})));
  }
  const there = p => p.near && p.near.name ? `${p.near.name}${p.near.port ? ", port " + p.near.port : ""}` : p.devices.length ? h("span", null, p.devices.map((x, i) => [i ? ", " : "", h("a", {href: "#/devices/" + x.id}, x.name)])) : p.behind ? p.behind > 1 ? plural(p.behind, "device") + " that are not in the list" : "A device that is not in the list" : null;
  function drawPort() {
    const p = d.ports.find(x => x.id === chosen);
    detail.hidden = !p;
    if (!p) { detail.replaceChildren(); shown = null; return; }
    if (shown !== p.id) {
      shown = p.id;
      const plot = h("div", {class: "stack tight"}, h("p", {class: "dim"}, "Loading…")), values = h("div"), choice = h("div", {class: "segments", role: "group", "aria-label": "Time"}), top = h("div", {class: "stack"}), past = h("div");
      detail.parts = {top, load: async () => {
        const x = await api(`/api/ports/${id}/${p.id}?period=${period}`);
        if (shown !== p.id) return;
        redraw(choice, x.periods.map(([k, t]) => h("button", {type: "button", "aria-pressed": String(k === period), onclick: () => { period = k; detail.parts.load().catch(failed); }}, t)));
        const cur = d.ports.find(q => q.id === p.id) || p;
        portCharts(plot, values, {...x, limit: cur.high || d.limits.high, name: cur.name});
        redraw(past, x.events.length ? [h("h3", null, "What happened at this port"), h("ul", {class: "plainlist"}, x.events.slice(0, 20).map(e => h("li", null, h("span", {class: "dim small"}, when(e.time)), h("br"), e.text)))] : null);
      }};
      const data = h("details", {ontoggle: () => detail.parts.load().catch(failed)}, h("summary", null, "Show as a table"), values);
      detail.replaceChildren(top, h("div", {class: "row spread"}, h("h3", null, "History"), choice), plot, data, past, ticketBox("port", p.id, true) || "", portForm(p));
      detail.parts.load().catch(failed);
    }
    const missing = k => d.missing.includes(k) ? nothing + " by this device" : null, watched = p.counts ? "Yes: if it loses its link, that is an outage" : p.watch ? "Yes, for its load and errors" : "No";
    const rows = [["State", p.look_text + (p.since ? `, since ${when(p.since)}` : "")], ["Description in the switch", p.alias || "None"], ["Speed", p.speed_text || (p.up ? nothing : "No connection")], ["Duplex", p.duplex ? p.duplex === "full" ? "Full" : "Half: only one direction at a time" : missing("Duplex") || (p.up ? nothing : "No connection")], ["Now", p.input === null || p.input === undefined ? p.up ? "The second reading will show it" : "Nothing" : `${bits(p.input)} in, ${bits(p.output)} out`], ["Used, average of 5 minutes", p.used === null || p.used === undefined ? "–" : p.used + "%"],
      ["Errors in 15 minutes", String(p.errors ?? "–")], ["Discarded in 15 minutes", String(p.discards ?? "–")], ["VLAN", vlanText(p, d.vlans) || missing("VLANs") || nothing], ["Power over Ethernet", p.poe ? {delivering: p.poe.watts === null ? "Supplies a device" : `Supplies a device with ${p.poe.watts} W`, ready: "Ready, nothing takes power", off: "Turned off", fault: "Fault", test: "Test", unknown: "Unknown"}[p.poe.state] : missing("Power over Ethernet") || "Not at this port"],
      ["Connected to", there(p) ? h("span", null, there(p), p.near && p.near.address && h("span", {class: "mono"}, ` ${p.near.address}`), p.near && h("span", {class: "dim"}, ` (${p.near.kind}, says ${p.near.by})`)) : p.up ? "Not known" : "Nothing"], ["In NetBox", p.netbox && h("span", null, h("a", {href: p.netbox.link, target: "_blank", rel: "noopener noreferrer"}, p.netbox.name), [p.netbox.text || p.netbox.label, p.netbox.vlan && `VLAN ${p.netbox.vlan}`, p.netbox.far && `cable to ${p.netbox.far}`].filter(Boolean).map(t => ", " + t))], ["Hardware addresses behind it", p.macs.length ? h("span", {class: "mono"}, p.macs.join(", ")) : p.behind ? String(p.behind) : missing("Hardware addresses behind each port") || "None seen"], ["Watched", watched], ["Counters", p.wide === undefined ? null : p.wide ? null : "Only 32 bits: at high speed, traffic may be missing"]].filter(r => r[1]);
    redraw(detail.parts.top, h("div", {class: "row spread start"}, h("div", null, h("h2", {class: "big"}, `Port ${p.name}${shownName(p) ? ": " + shownName(p) : ""}`), h("div", {class: "row"}, h("span", {class: "badge " + {connected: "healthy", warning: "attention", fault: "problem"}[p.look]}, statusIcon(LOOK[p.look][0], 16), p.look_text), p.uplink && h("span", {class: "badge running"}, "Uplink"))), h("div", {class: "row actions"}, h("button", {type: "button", class: "square", "aria-label": "Close the details", onclick: () => { chosen = null; history.replaceState(null, "", `#/devices/${id}/ports`); drawFace(); drawPort(); const b = face.querySelector(`[data-port="${p.id}"]`); if (b) b.focus(); }}, icon("close", 20)))),
      p.words.length ? h("ul", {class: "plainlist"}, p.words.map(w => h("li", {class: "row nowrap start"}, statusIcon(p.look === "fault" ? "problem" : "attention", 20), h("span", null, w)))) : null, zabbixList((d.problems || []).filter(x => x.port === p.id)), h("dl", {class: "kv"}, rows.map(([k, v]) => [h("dt", null, k), h("dd", null, v)])));
  }
  function portForm(p) {
    const bad = errorLine(), ok = h("button", {class: "primary"}, "Save"), [note, fNote] = input("n-note", "Own description", p.note, "Used here instead of the one in the switch.", {maxLength: 200}), [role, fRole] = choose("n-role", "Kind of port", d.choices.roles, p.role), [important, fImportant] = choose("n-important", "Is it an outage when it loses its link?", d.choices.important.map(([k, t]) => [String(k), t]), String(p.important), "Ports that nobody uses stay silent."), [high, fHigh] = input("n-high", "Warn when more is used than (%)", p.high || "", `Empty: ${d.limits.high}% as in the settings.`, {type: "number", min: 10, max: 100}), [watch, fWatch] = check("n-watch", "Watch its load and errors", p.watch, "Uplinks are always watched.");
    const f = h("form", {class: "stack", novalidate: true}, h("div", {class: "fields"}, fNote, fRole, fImportant, fHigh, fWatch), bad, h("div", {class: "row"}, ok));
    f.addEventListener("submit", async ev => { ev.preventDefault(); ok.disabled = true; bad.textContent = ""; try { draw(await api(`/api/ports/${id}/${p.id}`, {body: {note: note.value.trim(), role: role.value, important: Number(important.value), high: Number(high.value) || 0, watch: watch.checked}})); say("Saved"); bad.replaceChildren(); ok.textContent = "Saved"; setTimeout(() => { ok.textContent = "Save"; }, 1500); } catch (e) { bad.textContent = e.message; } ok.disabled = false; });
    return h("details", null, h("summary", null, "What NetMedic does with this port"), f);
  }
  state.leave = poll(async alive => { const x = await api("/api/ports/" + id); if (!alive()) return; draw(x); if (shown && detail.parts) await detail.parts.load(); }, 15000, failed);
}

// --- the health of a device --------------------------------------------------------------------------------------------------
const GROUP = {cpu: "Processor", memory: "Memory", temperature: "Temperature", fan: "Fans", power: "Power", battery: "Battery", disk: "Storage space", storage: "Disks", system: "System"};
const valueText = x => x.value === null || x.value === undefined ? x.text || {healthy: "Works", untested: "Unknown"}[x.status] || "" : x.unit === "min" ? duration(x.value * 60) : `${x.value} ${x.unit}`.replace(" %", "%");
const meter = (x, name) => { const bar = h("i"); bar.style.width = Math.max(0, Math.min(100, x.value)) + "%"; return h("div", {class: "meter " + x.status, role: "img", "aria-label": `${name}: ${x.value}%`}, bar); };
export function health(d) {
  if (!d.health.length && !d.poe) return null;
  const by = {};
  for (const x of d.health) (by[x.group] ||= []).push(x);
  const worst = l => ["problem", "attention", "healthy"].find(k => l.some(x => x.status === k)) || "untested";
  const line = x => h("li", {class: "healthline"}, statusIcon(x.status, 18), h("span", {class: "grow"}, x.name), h("span", {class: "num"}, h("b", null, valueText(x)), x.value !== null && x.text && h("span", {class: "dim"}, ` ${x.text}`)), x.unit === "%" && ["cpu", "memory", "disk", "battery", "power"].includes(x.group) && x.value !== null ? meter(x, x.name) : null);
  const card = ([g, l]) => {
    const many = l.length > 6 && worst(l) === "healthy", hot = g === "temperature" ? `, highest ${Math.max(...l.map(x => x.value ?? -99))} °C` : "";
    return h("section", {class: "panel healthcard", "data-health": g}, h("h3", {class: "row"}, statusIcon(worst(l), 20), GROUP[g] || upper(g)), many ? h("details", null, h("summary", null, `All ${l.length} work${hot}`), h("ul", {class: "plainlist"}, l.map(line))) : h("ul", {class: "plainlist"}, l.map(line)));
  };
  const cards = Object.entries(by).map(card);
  if (d.poe && d.poe.budget) { const used = Math.round(100 * d.poe.used / d.poe.budget), st = d.poe.status === "problem" ? "problem" : used >= 90 ? "attention" : "healthy"; cards.push(h("section", {class: "panel healthcard", "data-health": "poe"}, h("h3", {class: "row"}, statusIcon(st, 20), "Power for connected devices"), h("p", null, h("b", null, `${d.poe.used} of ${d.poe.budget} W`), ` used, ${Math.max(0, d.poe.budget - d.poe.used)} W left`), meter({value: used, status: st}, "Power over Ethernet"))); }
  return h("section", {class: "stack", "aria-label": "Health"}, h("h2", null, "Health"), h("div", {class: "healthcards"}, cards));
}

// --- how it is read ------------------------------------------------------------------------------------------------------------------
function setupForm(d, save, cancel, stop) {
  const x = d.setup || {on: true, profile: (d.choices.profiles[0] || [""])[0], address: d.device.address || d.device.ip || "", port: 161, every: 0, vendor: "", layout: "auto", tell: true}, bad = errorLine(), out = h("div"), ok = h("button", {class: "primary"}, "Save and read");
  if (!d.choices.profiles.length) { const f = h("section", {class: "panel"}, h("h2", null, "First: how to sign in"), h("p", null, "NetMedic needs a saved access for this device, such as an SNMP user and its passwords."), h("div", {class: "row"}, linkButton("Add access", "plus", "#/settings/connections?show=snmp", {class: "button primary"}), button("Cancel", null, cancel))); f.first = f.querySelector("a"); return f; }
  const [profile, fProfile] = choose("a-profile", "Access", d.choices.profiles, x.profile, "How NetMedic signs in at the device."), [address, fAddress] = input("a-address", "Address", x.address, "", {maxLength: 253}), [port, fPort] = input("a-port", "Port", x.port, "", {type: "number", min: 1, max: 65535}), [every, fEvery] = choose("a-every", "Read it every", d.choices.every.map(([k, t]) => [String(k), t]), String(x.every)), [vendor, fVendor] = choose("a-vendor", "Manufacturer", d.choices.vendors, x.vendor, "It decides which values are asked for besides the standard ones."), [layout, fLayout] = choose("a-layout", "Picture of the ports", d.choices.layouts, x.layout), [on, fOn] = check("a-on", "Read this device", x.on), [tell, fTell] = check("a-tell", "Send messages about it", x.tell, "The notification center shows its problems in any case.");
  const test = button("Test Connection", "pulse", async () => { test.disabled = true; out.replaceChildren(h("p", {class: "row", role: "status"}, statusIcon("running", 18), "Trying…")); try { out.replaceChildren(stepList((await api("/api/connections/snmp/try", {body: {id: profile.value, address: address.value.trim(), port: Number(port.value) || 161, vendor: vendor.value}})).steps)); } catch (e) { out.replaceChildren(h("p", {class: "error", role: "alert"}, e.message)); } test.disabled = false; });
  const f = h("form", {class: "panel", novalidate: true}, h("h2", null, "Reading with SNMP"), !d.on ? h("p", {class: "hint"}, "Reading is turned off for all devices. ", h("a", {href: "#/settings/connections?show=snmp"}, "Turn it on")) : null, h("div", {class: "fields"}, fProfile, fAddress, fPort, fEvery, fVendor, fLayout, fOn, fTell), out, bad, h("div", {class: "row"}, ok, test, button("Cancel", null, cancel), d.setup ? confirmButton("Stop reading it", "Delete its ports and their history?", stop) : null));
  f.addEventListener("submit", async ev => { ev.preventDefault(); ok.disabled = true; bad.textContent = ""; try { await save({on: on.checked, tell: tell.checked, profile: profile.value, address: address.value.trim(), port: Number(port.value) || 0, every: Number(every.value), vendor: vendor.value, layout: layout.value}); say("Saved"); } catch (e) { bad.textContent = e.message; ok.disabled = false; } });
  f.first = profile;
  return f;
}
