// Devices > Addresses: how full each network is, which addresses are free, and who has the others.
import {ago, api, button, choose, confirmButton, deviceTabs, errorLine, h, input, loading, redraw, say, state, statusIcon, table, when} from "/api.js";

const LIMITS = [["0", "No warning"], ["80", "80%"], ["85", "85%"], ["90", "90%"], ["95", "95%"], ["100", "Only when none is left"]];
/** The state of an address: the sign in its square, so that nobody has to tell colors apart. */
const SIGN = {used: "●", listed: "○", left: "◌", twice: "!", pool: "D", kept: "K", own: "R", free: ""};
const share = v => v === null ? "–" : Math.round(v) + "%";

export async function addressesPage(main, id, query) {
  const error = errorLine(), body = h("div", {class: "stack"}, loading()), editor = h("div");
  let net = query.get("net") || "", block = 0, turn = 0;
  state.leave = () => { turn = -1; };
  main.append(h("div", {class: "pagehead"}, h("h1", null, "Addresses"), h("p", {class: "lead"}, "How full each network is, and which addresses are free.")), ...[deviceTabs("addresses")].filter(Boolean), error, editor, body);
  const failed = e => { if (e.status !== 401) error.textContent = e.message; };
  /** One request at a time counts: a late answer to an older question is thrown away. */
  async function load() {
    const mine = ++turn;
    error.textContent = "";
    try { const d = await api("/api/plan" + (net ? `?net=${encodeURIComponent(net)}&block=${block}` : "")); if (mine === turn) (net ? drawOne : drawAll)(d); }
    catch (e) { if (mine === turn) { body.replaceChildren(net ? button("All networks", "back", () => open("")) : ""); failed(e); } }
  }
  const open = to => { net = to; block = 0; editor.replaceChildren(); history.replaceState(null, "", "#/addresses" + (net ? "?net=" + encodeURIComponent(net) : "")); return load().then(() => { const e = body.querySelector("h2"); if (e) e.focus({preventScroll: true}); }); };
  const named = n => n.name || n.subnet, bar = (value, text) => { const i = h("i"); i.style.width = Math.min(100, value || 0) + "%"; return h("div", {class: "meter", role: "img", "aria-label": `${text}: ${share(value)}`}, i); };

  function drawAll(d) {
    redraw(body, h("section", {class: "panel"}, h("div", {class: "row spread"}, h("h2", {tabIndex: -1}, "Networks"), d.may && button("Add a network", "plus", () => edit(null), {class: "primary"})),
      d.networks.length ? table(["Network", "State", "Free", "Fixed addresses taken", "Given out automatically"], d.networks.map(n => [
        h("span", null, h("a", {href: "#/addresses?net=" + encodeURIComponent(n.subnet), onclick: ev => { ev.preventDefault(); open(n.subnet); }}, named(n)), n.name && h("span", {class: "dim small"}, h("br"), n.subnet)),
        h("span", {class: "row nowrap start"}, statusIcon(n.status, 18), n.text), h("b", null, n.count.free.toLocaleString()), h("span", null, share(n.count.share), bar(n.count.share, "Fixed addresses taken")),
        n.count.pool ? h("span", null, `${n.count.pool_used} of ${n.count.pool}`, bar(n.count.pool_share, "Given out automatically")) : "–"]), {label: "Networks"})
        : h("p", null, "No network is known yet. ", d.may ? "Add one here, or name the networks that NetMedic may scan in the settings." : "An administrator can add one."),
      h("p", {class: "dim"}, "Networks that are scanned, and those with fixed addresses, appear here by themselves. ", d.last ? `The last scan was ${ago(d.last, d.now)}. ` : "No scan has run since NetMedic was started. ", "\"Free\" means that nobody knows a device there. Make sure before you use an address: a device can hide from scans.")));
  }

  function drawOne(d) {
    const n = d.network, c = n.count, detail = h("p", {role: "status", class: "dim"}, "Choose an address to see who has it.");
    const said = x => [h("b", {class: "mono"}, x.ip), ": " + d.words[x.state], ...x.who.flatMap(w => [x.who.length > 1 ? "; " : ". ", w.id ? h("a", {href: "#/devices/" + w.id}, w.name) : w.name, w.last ? ` (last seen ${when(w.last)})` : ""])];
    const count = Object.entries(d.words).map(([k, text]) => [k, text, d.cells.filter(x => x.state === k).length]).filter(x => x[2]);
    const copy = ip => button(ip, "copy", async () => { try { await navigator.clipboard.writeText(ip); say(ip + " was copied"); } catch { say("The browser does not allow copying."); } }, {class: "small", "aria-label": "Copy " + ip});
    const to = (b, text) => h("button", {type: "button", disabled: b < 0 || b >= d.blocks, onclick: () => { block = b; load(); }}, text);
    redraw(body, h("section", {class: "panel"}, h("div", {class: "row spread"}, h("h2", {tabIndex: -1}, n.name ? `${n.name} (${n.subnet})` : n.subnet), h("div", {class: "row"}, button("All networks", "back", () => open("")), d.may && button(n.saved ? "Change" : "Set up", "pencil", () => edit(n)),
      d.may && n.saved && confirmButton("Delete", "Delete what was written down about this network?", async () => { try { await api("/api/plan?net=" + encodeURIComponent(n.subnet), {method: "DELETE"}); say("Deleted"); await open(""); } catch (e) { failed(e); } }))),
      h("p", {class: "row start"}, statusIcon(n.status, 20), h("b", null, n.text)),
      h("dl", {class: "facts"}, [["Free", `${c.free.toLocaleString()} of ${c.fixed.toLocaleString()} fixed addresses`], ["Given out automatically", c.pool ? `${c.pool_used} of ${c.pool} are taken by devices that NetMedic knows` : "Nothing was written down"], ["Kept", c.kept], ["Taken, but not seen lately", c.listed], ["Used by several devices", c.twice]].filter(x => x[1] !== 0).map(([k, v]) => [h("dt", null, k), h("dd", null, v)]))),
    h("section", {class: "panel"}, h("h2", null, "Next free addresses"), d.free.length ? h("div", {class: "row"}, d.free.map(copy)) : h("p", null, "None is free."), h("p", {class: "dim"}, "Nobody knows a device there. Make sure before you use one: send a ping, and look at the device that gives out addresses.")),
    h("section", {class: "panel"}, h("h2", null, "All addresses"), h("div", {class: "row"}, count.map(([k, text, m]) => h("span", null, h("span", {class: "addresscell " + k, "aria-hidden": "true"}, SIGN[k]), ` ${text}: ${m}`))), d.blocks > 1 && h("nav", {class: "row", "aria-label": "Parts of the network"}, to(block - 1, "Back"), h("span", null, `Part ${d.block + 1} of ${d.blocks}`), to(block + 1, "Next")),
      detail, h("div", {class: "addressgrid", role: "group", "aria-label": "Addresses"}, d.cells.map(x => h("button", {type: "button", class: "addresscell " + x.state, title: `${x.ip}: ${d.words[x.state]}${x.who.length ? ", " + x.who.map(w => w.name).join(", ") : ""}`, "aria-label": `${x.ip}: ${d.words[x.state]}`, onclick: () => detail.replaceChildren(...said(x))}, h("span", {class: "small"}, x.ip.split(".").pop()), h("span", {"aria-hidden": "true"}, SIGN[x.state]))))));
  }

  function edit(n) {
    const bad = errorLine(), save = h("button", {class: "primary"}, "Save"), x = n || {name: "", subnet: "", pool: "", kept: "", warn: 90};
    const [name, fName] = input("ap-name", "Name", x.name, "Such as Office or Printers.", {maxLength: 60}), [subnet, fSubnet] = input("ap-net", "Network", x.subnet, "Such as 192.168.50.0/24.", {required: true, maxLength: 40, readOnly: !!n}), [warn, fWarn] = choose("ap-warn", "Warn when this much is taken", LIMITS, String(n && !n.saved ? 90 : x.warn));
    const [pool, fPool] = input("ap-pool", "Given out automatically (DHCP)", x.pool, "One range in each line, such as 192.168.50.100-192.168.50.199. NetMedic does not offer them as free.", {rows: 3, maxLength: 4000}), [kept, fKept] = input("ap-kept", "Kept for something", x.kept, "Addresses or ranges that nobody should use, one in each line.", {rows: 3, maxLength: 4000});
    const form = h("form", {class: "panel", novalidate: true}, h("h2", {tabIndex: -1}, n ? "Set up " + named(n) : "Add a network"), h("div", {class: "fields"}, fName, fSubnet, fPool, fKept, fWarn), h("p", {class: "dim"}, "This is only written down in NetMedic. Nothing is changed on a router or DHCP server."), bad, h("div", {class: "row"}, save, button("Cancel", null, () => editor.replaceChildren())));
    form.addEventListener("submit", async ev => {
      ev.preventDefault(); save.disabled = true; bad.textContent = "";
      try { await api("/api/plan", {body: {name: name.value.trim(), subnet: subnet.value.trim(), pool: pool.value, kept: kept.value, warn: Number(warn.value)}}); say("Saved"); editor.replaceChildren(); await load(); } catch (e) { bad.textContent = e.message; save.disabled = false; }
    });
    editor.replaceChildren(form); form.scrollIntoView({block: "start"}); (n ? pool : name).focus({preventScroll: true});
  }
  await load();
}
