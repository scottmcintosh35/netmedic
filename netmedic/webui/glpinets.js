// GLPI > Static networks: in which networks an IP address belongs to one device for good, so that it may tell who a found device is.
import {api, button, choose, confirmButton, errorLine, h, input, linkButton, loading, plural, say, statusIcon, table, when} from "/api.js";
import {frame} from "/glpi.js";

const path = "/api/glpi/rules";
export async function networksPage(main) {
  const error = errorLine(), list = h("section", {class: "panel"}, loading()), editor = h("div"), result = h("div");
  let d;
  frame(main, "glpi/networks", "Networks in which every device has a fixed address. Only there may an IP address say which imported device a scan has found.");
  main.append(error, list, editor, result);
  const failed = e => { if (e.status !== 401) error.textContent = e.message; };
  const put = x => { d = x; draw(); };
  function draw() {
    const names = Object.fromEntries(d.categories), least = Object.fromEntries(d.least), ages = Object.fromEntries(d.ages);
    list.replaceChildren(h("div", {class: "row spread"}, h("h2", null, "Trusted networks"), button("Add a network", "plus", () => edit(null), {class: "primary"})), d.rules.length ? table(["Name", "Network", "Kinds of devices", "Locations", "Joining", "Conditions", "Last run", {text: "Joined", num: true}, "Actions"], d.rules.map(r => [h("b", null, r.name), h("span", {class: "mono"}, r.subnet), r.categories.length === d.categories.length ? "All" : r.categories.map(k => names[k]).join(", "), r.locations.length ? r.locations.join(", ") : "All",
      h("span", {class: "row nowrap start"}, statusIcon(!r.on ? "stopped" : r.auto ? "healthy" : "untested", 18), h("span", null, !r.on ? "Turned off" : r.auto ? "By itself" : "After a review", r.auto && r.who ? h("span", {class: "dim small"}, h("br"), `Allowed by ${r.who}, ${when(r.since)}`) : null)), h("span", {class: "small"}, least[r.least], h("br"), ages[r.age], r.without ? [h("br"), "With exceptions"] : null), r.last ? when(r.last) : "Never", r.matches,
      h("div", {class: "row"}, button("Preview", "compare", () => preview(r).catch(failed), {"aria-label": "Preview " + r.name}), button("Change", "pencil", () => edit(r), {"aria-label": "Change " + r.name}), confirmButton("Delete", "Delete this network?", async () => { try { put(await api(`${path}/${r.id}`, {method: "DELETE"})); say("Deleted"); } catch (e) { failed(e); } }, {"aria-label": "Delete " + r.name}))]), {label: "Trusted networks", class: "wide"})
      : h("p", null, "None yet. Do not add a network in which devices get their addresses from DHCP: there, an address belongs to somebody else tomorrow."),
    h("p", {class: "dim"}, "VoIP phones have a page of their own: ", h("a", {href: "#/glpi/phones"}, "Static phones"), d.phones.subnet ? `. It joins phones on ${d.phones.subnet} by itself.` : ". It works as before."));
  }
  function edit(r) {
    const x = r || d.empty, bad = errorLine(), save = h("button", {class: "primary"}, "Save"), all = x.categories.length ? x.categories : d.categories.map(c => c[0]);
    const [name, fName] = input("t-name", "Name", x.name, "Such as Printers, Servers, Security cameras, UPS or Management.", {required: true, maxLength: 60}), [net, fNet] = input("t-net", "Network", x.subnet, "A private network, with its size.", {required: true, maxLength: 50, placeholder: "192.168.50.0/24"}), kinds = d.categories.map(([k, t]) => [k, h("input", {type: "checkbox", checked: all.includes(k)}), t]), places = d.places.map(p => [p, h("input", {type: "checkbox", checked: x.locations.includes(p)})]);
    const [least, fLeast] = choose("t-least", "How sure must it be?", d.least.map(([v, t]) => [String(v), t]), String(x.least), "The address alone is the weakest sign. The same name, manufacturer or model add to it."), [age, fAge] = choose("t-age", "How old may the discovery be?", d.ages.map(([v, t]) => [String(v), t]), String(x.age), "An old one may be of a device that is gone."), [without, fWithout] = input("t-without", "Exceptions", x.without, "Addresses, ranges or networks that never count, one in each line. For example the part that a DHCP server gives out.", {rows: 3, maxLength: 4000, placeholder: "192.168.50.200-192.168.50.250"});
    const on = h("input", {type: "checkbox", checked: x.on}), auto = h("input", {type: "checkbox", id: "t-auto", checked: x.auto, onchange: () => { sure.hidden = !auto.checked; }}), approve = h("input", {type: "checkbox", id: "t-approve"}), sure = h("div", {class: "notebox attention stack tight", hidden: !x.auto}, h("p", null, "Then NetMedic joins an imported and a found device because of their IP address, without asking. That is only right if nobody else ever gets this address. Every joining is written down, and can be undone."), h("label", {class: "plaincheck"}, approve, "I am sure that the addresses in this network are fixed, and allow it"));
    const form = h("form", {class: "panel", novalidate: true}, h("h2", {tabIndex: -1}, r ? "Change " + r.name : "Add a network"), h("div", {class: "fields"}, fName, fNet, h("fieldset", {class: "wide"}, h("legend", null, "Kinds of devices"), h("div", {class: "checks"}, kinds.map(([, e, t]) => h("label", {class: "plaincheck"}, e, t)))), places.length ? h("details", {class: "wide", open: x.locations.length > 0}, h("summary", null, "Only at some locations"), h("div", {class: "checks scroll tall"}, places.map(([p, e]) => h("label", {class: "plaincheck"}, e, p))), h("small", null, "None chosen: at all of them.")) : null, fLeast, fAge, fWithout),
      h("label", {class: "plaincheck"}, on, "Use this network"), h("label", {class: "plaincheck"}, auto, "Join by itself what a scan finds from now on"), sure, bad, h("div", {class: "row"}, save, button("Cancel", null, () => editor.replaceChildren())));
    form.addEventListener("submit", async ev => {
      ev.preventDefault(); save.disabled = true; bad.textContent = "";
      const pick = (list, value) => (list.find(([v]) => String(v) === value) || [value])[0];
      try { put(await api(r ? `${path}/${r.id}` : path, {body: {name: name.value, subnet: net.value.trim(), categories: kinds.filter(k => k[1].checked).map(k => k[0]), locations: places.filter(p => p[1].checked).map(p => p[0]), on: on.checked, auto: auto.checked, least: pick(d.least, least.value), age: pick(d.ages, age.value), without: without.value, ...(approve.checked && auto.checked ? {approve: true} : {})}})); editor.replaceChildren(); say("Saved"); } catch (e) { bad.textContent = e.message; }
      save.disabled = false;
    });
    result.replaceChildren(); editor.replaceChildren(form); form.scrollIntoView({block: "nearest"}); name.focus({preventScroll: true});
  }
  async function preview(r) {
    error.textContent = ""; editor.replaceChildren(); result.replaceChildren(h("section", {class: "panel"}, loading()));
    const x = await api(`${path}/${r.id}/preview`, {patience: 60000}), bad = errorLine(), boxes = x.rows.map(q => [q, h("input", {type: "checkbox", "aria-label": "Select " + q.name, onchange: () => tell()})]), chosen = () => boxes.filter(b => b[1].checked).map(b => b[0].mark), all = on => () => { for (const b of boxes) b[1].checked = on; tell(); };
    const go = button("", "link", async () => {
      go.disabled = true; bad.textContent = "";
      try { const y = await api(`${path}/${r.id}/apply`, {body: {marks: chosen()}, patience: 60000}); put(await api(path)); result.replaceChildren(h("section", {class: "panel"}, h("h2", null, "Done"), h("p", {role: "status", class: "row nowrap start"}, statusIcon(y.count ? "healthy" : "attention", 20), h("span", null, `${plural(y.count, "device")} joined.`, y.skipped ? ` ${y.skipped} had changed since the preview, and were skipped.` : "")), h("div", {class: "row"}, linkButton("Review or undo in Changes", "history", "#/glpi/history")))); say("Done"); } catch (e) { bad.textContent = e.message; go.disabled = false; }
    }, {class: "primary"}), tell = () => { const n = chosen().length; go.disabled = !n; go.lastChild.textContent = "Join " + plural(n, "selected device"); };
    tell();
    const title = h("h2", {tabIndex: -1}, `${r.name}: ${plural(x.rows.length, "pair")}`);
    result.replaceChildren(h("section", {class: "panel"}, title, x.rows.length ? [h("p", null, "Left the imported device, which stays with everything it has. Right what a scan has found at the same address, which becomes part of it."), h("div", {class: "row"}, button("Select all", null, all(true)), button("Clear selection", null, all(false)), go), bad,
      table(["Select", "Imported device", "Location", "IP address", "Found as", "Hardware address", "Last seen", {text: "Sure", num: true}, "Why they belong together"], boxes.map(([q, e]) => [e, h("a", {href: "#/devices/" + q.device}, q.name), q.location || "–", h("span", {class: "mono"}, q.ip), q.found, h("span", {class: "mono"}, q.mac || "–"), q.last ? when(q.last) : "–", q.confidence + "%", q.why.join("; ")]), {label: "Pairs", class: "marked wide"})]
      : h("p", null, "No imported device fits a found one here. Both must have the same address, nothing may contradict, and nobody else may have the address."), h("div", {class: "row"}, button("Close", null, () => result.replaceChildren()))));
    title.focus({preventScroll: true}); result.scrollIntoView({block: "nearest"});
  }
  try { put(await api(path)); } catch (e) { list.replaceChildren(); failed(e); }
}
