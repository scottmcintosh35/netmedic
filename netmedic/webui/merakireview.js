// Which devices of Cisco Meraki are the same as devices in the list, and what has to be decided by somebody.
import {api, button, empty, errorLine, h, input, plural, table} from "/api.js";
import {livePage} from "/virtparts.js";
import {typeName} from "/merakiparts.js";

export async function reviewPage(box) {
  const error = errorLine(), done = h("p", {class: "saved", role: "status"}), body = h("div", {class: "stack"}); box.append(error, done, body);
  let show = "", word = "", place = "", department = "";
  await livePage(body, "/review", (d, reload) => {
    if (!d.edit) return empty("lock", "Your account may not change devices", "");
    const text = {ask: "Not certain", new: "Not in the list", join: "Will be joined"}, count = k => d.rows.filter(r => r.do === k).length, chosen = new Map();
    if (!show) show = Object.keys(text).find(count) || "ask";
    const rows = d.rows.filter(r => r.do === show && (!word || (r.name + " " + r.address + " " + r.about + " " + r.ref).toLowerCase().includes(word.toLowerCase())));
    const send = async list => { error.textContent = done.textContent = ""; try { const x = await api("/api/meraki/review/import", {body: {rows: list.map(([r, device]) => ({ref: r.ref, device})), location: place, department}}); done.textContent = `${plural(x.added, "device")} added, ${x.joined} joined.` + (x.skipped.length ? " Left out: " + x.skipped.slice(0, 5).join("; ") : ""); await reload(); } catch (e) { error.textContent = e.message; } };
    const [q, qb] = input("mr-q", "Search", word, "", {type: "search"}); q.addEventListener("change", () => { word = q.value.trim(); q.blur(); reload(); });
    const [l, lb] = input("mr-place", "Location of the new ones", place, "Empty: the location of the Meraki network.", {maxLength: 60}), [e, eb] = input("mr-dep", "Department", department, "", {maxLength: 60}); l.addEventListener("input", () => { place = l.value.trim(); }); e.addEventListener("input", () => { department = e.value.trim(); });
    const cell = r => r.do === "ask" ? h("select", {"aria-label": "Device for " + r.name, onchange: ev => { if (ev.target.value) chosen.set(r, Number(ev.target.value)); else chosen.delete(r); }}, h("option", {value: ""}, "Choose…"), r.choices.map(([k, t]) => h("option", {value: k}, t))) : r.device ? h("span", null, h("a", {href: "#/devices/" + r.device}, r.device_name), h("span", {class: "dim small"}, h("br"), r.why)) : h("label", {class: "plaincheck"}, h("input", {type: "checkbox", "aria-label": "Add " + r.name, onchange: ev => { if (ev.target.checked) chosen.set(r, null); else chosen.delete(r); }}), "Add it");
    return [h("p", null, `${d.joined} of ${d.total} Meraki devices are joined with a device in your list. NetMedic joins them by itself when the serial number or the hardware address is the same. A name or an address alone is not enough: then you decide here. Nothing is added twice, and nothing is changed at Cisco Meraki, in GLPI or in NetBox.`), h("span", {class: "segments", role: "group", "aria-label": "Which"}, Object.keys(text).map(k => h("button", {type: "button", "aria-pressed": k === show, onclick: () => { show = k; reload(); }}, `${text[k]} (${count(k)})`))), h("div", {class: "filters"}, qb, show === "new" && lb, show === "new" && eb),
      rows.length ? [table(["Name", "What", "Address", "Device in NetMedic"], rows.slice(0, 200).map(r => [h("a", {href: "#/meraki/devices/" + r.id}, r.name), h("span", null, r.about || typeName(r.category), h("span", {class: "dim small"}, h("br"), r.ref)), r.address || "–", cell(r)]), {label: text[show]}), rows.length > 200 && h("p", {class: "dim"}, `The first 200 of ${rows.length}. Search for others.`),
        show !== "join" && h("div", {class: "row"}, button(show === "ask" ? "Join the chosen ones" : "Add the chosen ones", null, () => chosen.size ? send([...chosen]) : (error.textContent = "Choose at least one."), {class: "primary"}), show === "new" && button("Choose all shown", null, () => { for (const x of body.querySelectorAll("td input[type=checkbox]")) if (!x.checked) x.click(); })), show === "join" && h("p", {class: "dim"}, "These are joined with the next reading.")] : empty("healthy", "Nothing here", show === "ask" ? "Everything is clear." : "")];
  }, 60000, () => "", "meraki");
}
