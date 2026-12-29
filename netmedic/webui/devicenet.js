// The network information of one device: its addresses and where each is known from, what can be done with them, and which it had before.
import {ago, api, button, can, choose, copy, errorLine, h, input, linkButton, loading, pager, queryText, redraw, say, when} from "/api.js";
import {icon} from "/icons.js";

const BADGES = {conflict: ["attention", "Address conflict"], verified: ["healthy", "Network verified"], supplied: ["file", "GLPI supplied"], manual: ["user", "Manually assigned"], awaiting: ["waiting", "Awaiting discovery"], multiple: ["local", "Multiple addresses"], missing: ["attention", "Missing network information"], stale: ["history", "Stale information"]};
const mono = v => h("span", {class: "mono"}, v), blank = () => h("span", {class: "dim"}, "Not known");

export function networkPanel(id, load) {
  const box = h("section", {class: "panel", id: "network"}, h("h2", null, "Network Information")), inner = h("div", {class: "stack"}), editor = h("div"), error = errorLine();
  box.append(inner, error, editor);
  const failed = e => { if (e.status !== 401) error.textContent = e.message; };
  function draw(d) {
    const n = d.network, link = (d.systems.find(s => s.service === "glpi") || {}).link, others = list => list.length ? h("span", {class: "dim small"}, h("br"), list.map(([s, v]) => `${s} says ${v}`).join("; ")) : null;
    const rows = [["Primary IP address", n.ip && mono(n.ip), n.ip_source, n.observed && n.observed !== n.ip ? [["The network", n.observed]] : []], ["Other IP addresses", n.second.length ? h("ul", {class: "plainlist"}, n.second.map(x => h("li", null, mono(x.ip), h("span", {class: "dim small"}, " " + [x.interface, x.subnet, x.vlan && "VLAN " + x.vlan, x.source].filter(Boolean).join(" · "))))) : null, "", []],
      ["Hardware address", n.mac && h("span", {class: "mono mac"}, n.mac), n.mac_source, n.mac_others], ["Host name", n.host, n.host_source, n.host_others], ["Full name (FQDN)", n.fqdn, "", []], ["Interface", n.interface, n.interface && "GLPI", []], ["VLAN", n.vlan, n.vlan_source, n.vlan_others], ["Subnet", n.subnet && mono(n.subnet), n.subnet && "GLPI", []], ["Default gateway", n.gateway && mono(n.gateway), n.gateway && "GLPI", []],
      ["Connected switch", n.switch && (n.switch_id ? h("a", {href: "#/devices/" + n.switch_id}, n.switch) : n.switch), n.switch_source, n.switch_others], ["Switch port", n.port, n.port && n.switch_source, []]];
    const times = [["Last synchronization with GLPI", n.glpi ? n.synced : undefined], ["Last seen in the network", n.discovered], ["Last successful check", n.checked]];
    redraw(inner, h("p", {class: "row"}, h("b", {"data-state": n.state}, n.state_text), n.badges.map(k => h("span", {class: "badge" + (k === "conflict" ? " attention" : ""), "data-badge": k}, icon(BADGES[k][0], 15), BADGES[k][1]))),
      n.conflict || n.advice ? h("div", {class: "notebox attention"}, n.conflict ? h("p", null, h("b", null, n.conflict + ".")) : null, n.advice ? h("p", null, n.advice + ".") : null) : null, n.sync_problem ? h("p", {class: "dim"}, `The last synchronization of addresses did not work: ${n.sync_problem}.`) : null,
      h("table", {class: "aboutrows"}, h("thead", {class: "offscreen"}, h("tr", null, ["What", "Value", "Known from"].map(t => h("th", {scope: "col"}, t)))), h("tbody", null, rows.map(([k, v, from, more]) => h("tr", null, h("th", {scope: "row"}, k), h("td", null, v || blank(), others(more)), h("td", {class: "dim small"}, v ? from : ""))), times.filter(t => t[1] !== undefined).map(([k, t]) => h("tr", null, h("th", {scope: "row"}, k), h("td", null, t ? h("span", {title: when(t)}, ago(t, n.now)) : "Never"), h("td"))))),
      h("div", {class: "row", role: "group", "aria-label": "Network actions"}, n.ip && button("Copy IP address", "clipboard", ev => copy(n.ip, ev.currentTarget)), n.mac && button("Copy hardware address", "clipboard", ev => copy(n.mac, ev.currentTarget)), n.url && h("a", {class: "button", href: n.url, target: "_blank", rel: "noopener noreferrer"}, icon("arrow", 18), h("span", null, "Open web interface")),
        button("Change primary address", "pencil", () => primary(n)), button("Web address", "pencil", () => web(n)), linkButton("Address history", "history", `#/devices/${id}/addresses`),
        n.glpi && can("glpi") && button("Refresh from GLPI", "again", async ev => { const b = ev.currentTarget; b.disabled = true; error.textContent = ""; try { await api("/api/glpi/network/read", {body: {}}); say("GLPI is being read. This page shows it when it is done"); b.lastChild.textContent = "GLPI is being read"; } catch (e) { failed(e); b.disabled = false; } }),
        n.glpi && linkButton("Review network information", "compare", "#/glpi/repair" + queryText({q: d.device.name})), link && h("a", {class: "button", href: link, target: "_blank", rel: "noopener noreferrer"}, icon("arrow", 18), h("span", null, "Open the asset in GLPI"))));
  }
  function edit(title, fields, body, text) {
    const bad = errorLine(), save = h("button", {class: "primary"}, "Save"), form = h("form", {class: "inset stack", novalidate: true}, h("h3", null, title), fields, bad, h("div", {class: "row"}, save, button("Cancel", null, () => editor.replaceChildren())));
    form.addEventListener("submit", async ev => { ev.preventDefault(); save.disabled = true; bad.textContent = ""; try { await body(); editor.replaceChildren(); say(text); await load(); } catch (e) { bad.textContent = e.message; } save.disabled = false; });
    editor.replaceChildren(form); form.scrollIntoView({block: "nearest"}); (form.querySelector("select, input") || save).focus({preventScroll: true});
  }
  function primary(n) {
    const own = n.manual && !n.choose.some(x => x.ip === n.ip), [which, fWhich] = choose("p-which", "Address under which NetMedic looks for it", [["", "NetMedic finds it out"], ...n.choose.map(x => [x.ip, x.text ? `${x.ip} (${x.text})` : x.ip]), ["other", "Another one"]], !n.manual ? "" : own ? "other" : n.ip, "Monitoring, tests, the terminal and the map use it. A chosen address stays until somebody changes it."), [other, fOther] = input("p-other", "IP address", own ? n.ip : "", "", {maxLength: 60});
    const turn = () => { fOther.hidden = which.value !== "other"; }; which.addEventListener("change", turn); turn();
    edit("Change the primary address", [fWhich, fOther, h("p", {class: "dim"}, "SNMP keeps the address it was set up with, until you confirm the new one there. SSH goes to the new address, and compares the stored key of the device before it sends a login.")], () => api(`/api/device/${id}/primary`, {body: {address: which.value === "other" ? other.value.trim() || "?" : which.value}}), "Primary address changed");
  }
  function web(n) {
    const [url, fUrl] = input("p-url", "Address of the web interface", n.own_url, "With http:// or https://, and a port if it needs one. Empty: https:// and the IP address.", {maxLength: 300, placeholder: n.ip ? `https://${n.ip}` : "https://"});
    edit("Web interface", fUrl, () => api(`/api/device/${id}/web`, {body: {url: url.value.trim()}}), "Saved");
  }
  return {box, draw};
}

const change = (before, after) => before === after ? h("span", {class: "dim"}, "Unchanged") : h("span", null, before ? mono(before) : h("span", {class: "dim"}, "None"), " → ", after ? h("b", {class: "mono"}, after) : h("span", {class: "dim"}, "None"));
function rowsOf(d, named) {
  return h("div", {class: "scroll"}, h("table", {"aria-label": "Address history", class: "wide"}, h("thead", null, h("tr", null, [...(named ? ["Device"] : []), "When", "IP address", "Hardware address", "Known from", "Who", "Why", "Verified"].map(t => h("th", {scope: "col"}, t)))),
    h("tbody", null, d.rows.map(r => h("tr", null, named ? h("td", null, r.there ? h("a", {href: "#/devices/" + r.device}, r.name) : h("span", null, r.name, h("span", {class: "dim small"}, h("br"), "no longer in the list"))) : null, [when(r.time), change(r.ip_before, r.ip_after), change(r.mac_before, r.mac_after), r.source_text, r.who || "NetMedic", h("span", null, r.reason || "–", r.batch ? h("span", {class: "dim small"}, h("br"), "Batch " + r.batch) : null), r.verified ? "Seen in the network" : "Not checked"].map(c => h("td", null, c)))))));
}

/** The tab of a device with the addresses it had. */
export function addressTab({id, failed}) {
  const rows = h("div", null, loading());
  let page = 0;
  async function load() {
    const d = await api(`/api/device/${id}/addresses` + queryText({page}));
    redraw(rows, d.rows.length ? rowsOf(d, false) : h("p", {class: "dim"}, "No address is known yet."), pager(d, p => { page = p; load().catch(failed); }));
  }
  load().catch(failed);
  return {parts: [h("section", {class: "panel"}, h("h2", null, "Address history"), h("p", {class: "dim"}, "Each change of the address or the hardware address, with its reason. ", h("a", {href: "#/changes/addresses"}, "Search all devices for an address")), rows)]};
}

/** What Changed? > Addresses: which device had this address? */
export function addressPart(main, query) {
  const error = errorLine(), rows = h("div"), search = h("input", {type: "search", id: "a-q", value: query.get("q") || "", autocomplete: "off", placeholder: "192.168.50.20", maxLength: 60, oninput: () => { clearTimeout(wait); page = 0; wait = setTimeout(() => load().catch(failed), 300); }});
  let page = 0, wait, turn = 0;
  const failed = e => { if (e.status !== 401) error.textContent = e.message; };
  main.append(error, h("section", {class: "panel"}, h("div", {class: "filters", role: "search"}, h("div", {class: "field grow"}, h("label", {htmlFor: "a-q"}, "IP or hardware address, or its beginning"), search)), rows));
  async function load() {
    const q = search.value.trim(), mine = ++turn;
    history.replaceState(null, "", "#/changes/addresses" + queryText({q}));
    if (!q) return redraw(rows, h("p", {class: "dim"}, "Find out which device has or had an address, also if the device was deleted."));
    const d = await api("/api/addresses" + queryText({q, page}));
    if (mine !== turn) return;
    error.textContent = "";
    redraw(rows, h("p", {class: "dim", role: "status"}, `${d.total} found`), d.rows.length ? rowsOf(d, true) : h("p", null, "No device is known to have had this address since this history began."), pager(d, p => { page = p; load().catch(failed); }));
  }
  load().catch(failed);
}
