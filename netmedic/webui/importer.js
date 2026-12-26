// Taking over records of another system into the list of devices, and which record belongs to which device. Used by Zabbix and NetBox.
import {api, button, errorLine, h, input, linkButton, plural, redraw, say, table} from "/api.js";

/** What an import would do, with a choice for each record. send({rows, location, department}) carries it out. */
export function importTable(box, d, word, help, send) {
  const kinds = Object.fromEntries(d.categories), rows = d.rows.map(r => ({...r, box: h("input", {type: "checkbox", checked: r.do === "new" && !r.off || r.do === "join", disabled: r.do === "known", "aria-label": "Take over " + r.name}), pick: r.do === "ask" ? h("select", {"aria-label": "Which device is " + r.name}, h("option", {value: ""}, "A new device"), r.choices.map(([k, t]) => h("option", {value: k}, t))) : null}));
  const [location_, fLocation] = input("i-location", "Location of new devices", "", help, {maxLength: 60}), [department, fDepartment] = input("i-department", "Department of new devices", "", help, {maxLength: 60}), bad = errorLine();
  const what = r => r.do === "known" ? h("span", null, "Already joined with ", h("a", {href: "#/devices/" + r.device}, r.device_name)) : r.do === "join" ? h("span", null, "Is joined with ", h("a", {href: "#/devices/" + r.device}, r.device_name), h("span", {class: "dim"}, ` (${r.why})`)) : r.do === "ask" ? h("span", null, "More than one device fits: ", r.pick) : "New device";
  const cancel = button("Cancel", null, () => box.replaceChildren()), go = button("Import", "archive", async () => {
    go.disabled = true; bad.textContent = "";
    try {
      const x = await send({location: location_.value.trim(), department: department.value.trim(), rows: rows.filter(r => r.box.checked).map(r => ({ref: r.ref, device: r.do === "join" ? r.device : r.pick && r.pick.value ? Number(r.pick.value) : null}))});
      box.replaceChildren(h("p", {class: "saved", role: "status"}, `Done: ${x.added} added, ${x.joined} joined with devices that were there.`), x.skipped.length ? h("ul", {class: "plainlist"}, x.skipped.map(t => h("li", null, t))) : "", h("div", {class: "row"}, linkButton("Show the devices", "server", "#/devices"))); say("Imported");
    } catch (e) { bad.textContent = e.message; go.disabled = false; }
  }, {class: "primary", disabled: !rows.some(r => r.do !== "known")});
  const n = rows.filter(r => r.do === "known").length;
  box.replaceChildren(h("div", {class: "stack"}, h("h3", {tabIndex: -1}, `Preview: ${plural(rows.length, word)}`), h("p", {class: "dim"}, "Nothing has been changed yet. Joining changes nothing in the device; it only connects the two.", n ? ` ${n} of them ${n === 1 ? "is" : "are"} there already.` : ""),
    rows.length ? table(["Take over", "Name", "Address", "Kind", "What happens"], rows.slice(0, 500).map(r => [r.box, h("span", null, h("b", null, r.name), h("span", {class: "dim small"}, h("br"), [r.about, r.off && "not in use there"].filter(Boolean).join(" · "))), h("span", {class: "mono"}, r.address || "–"), kinds[r.category], what(r)]), {label: "Preview"}) : h("p", null, "Nothing fits."), rows.length > 500 && h("p", {class: "dim"}, "Only the first 500 are shown, but all that are marked are taken over. Choose fewer at a time to see each one."),
    rows.length ? h("div", {class: "fields"}, fLocation, fDepartment) : null, bad, h("div", {class: "row"}, rows.length ? go : null, cancel)));
  box.querySelector("h3").focus({preventScroll: true});
}

/** Which record is which device, with a way to correct it. */
export function pairTable(name, word, title) {
  const body = h("div", null, h("p", {class: "dim"}, "Loading…")), error = errorLine();
  let open = false;
  async function load() {
    const [d, all] = await Promise.all([api(`/api/connections/${name}/hosts`), api("/api/devices")]), known = all.devices.filter(x => x.state === "known").map(x => [String(x.id), x.name]);
    const pick = x => h("select", {"aria-label": "Device for " + x.name, onchange: async ev => { const v = ev.currentTarget.value; error.textContent = ""; try { await api(`/api/connections/${name}/link`, {body: {ref: x.ref, device: v ? Number(v) : null}}); say("Saved"); await load(); } catch (y) { error.textContent = y.message; } }}, h("option", {value: ""}, "None"), known.map(([k, t]) => h("option", {value: k, selected: k === String(x.device)}, t)));
    redraw(body, d.rows.length ? table([word[0].toUpperCase() + word.slice(1), "Address", "Device in NetMedic"], d.rows.slice(0, 500).map(x => [h("span", null, h("a", {href: x.link, target: "_blank", rel: "noopener noreferrer"}, x.name), h("span", {class: "dim small"}, h("br"), x.about)), h("span", {class: "mono"}, x.address || "–"), h("div", {class: "stack tight"}, pick(x), x.how && h("span", {class: "dim small"}, x.how))]), {label: title}) : h("p", null, "Nothing was read yet."), d.rows.length > 500 ? h("p", {class: "dim"}, "Only the first 500 are shown.") : null);
  }
  return h("details", {class: "panel", ontoggle: ev => { if (ev.currentTarget.open && !open) { open = true; load().catch(e => { error.textContent = e.message; }); } }}, h("summary", null, title), h("p", {class: "dim"}, "NetMedic joins them by itself where the hardware address, the address or the name fits exactly one device. You can correct it here."), error, body);
}
