// Devices > Phones: every telephone with its extension and its switch port, the diagnosis of one, and the voice networks.
import {ago, api, button, can, choose, confirmButton, deviceTabs, errorLine, h, input, loading, redraw, say, state, statusIcon, table} from "/api.js";
import {trend} from "/charts.js";
import {ticketLink} from "/tickets.js";

const VIEWS = [["", "Phones"], ["extensions", "Extensions"], ["networks", "Voice networks"]];
const FROM = {hand: "entered by hand", name: "from the name", glpi: "from the name in GLPI", text: "from the description", notes: "from the notes"};
/** Is it there? Only what a switch or a look has said counts. */
function standing(p, now) {
  const s = p.seat;
  if (s && s.online) return ["healthy", "Connected"];
  if (s && (s.link === "disconnected" || s.link === "disabled")) return ["problem", "Not connected"];
  if (p.last) return now - p.last < 1800 ? ["healthy", "Seen " + ago(p.last, now)] : ["untested", "Last seen " + ago(p.last, now)];
  return ["untested", "Never seen"];
}
const power = s => !s ? "–" : s.power ? (s.watts !== null && s.watts !== undefined ? s.watts + " W" : "On") : s.power === false ? "None" : "–";

export async function phonesPage(main, id, query) {
  const error = errorLine(), body = h("div", {class: "stack"}, loading()), answer = h("div");
  let view = query.get("view") || "", q = query.get("q") || "", flaw = query.get("flaw") || "", data = null, turn = 0, wanted = query.get("phone");
  state.leave = () => { turn = -1; };
  const failed = e => { if (e.status !== 401) error.textContent = e.message; };
  const views = h("div", {class: "segments", role: "group", "aria-label": "Show"});
  main.append(h("div", {class: "pagehead"}, h("h1", null, "Phones"), h("p", {class: "lead"}, "Which phone has which extension, where it is plugged in, and what is wrong with it.")), ...[deviceTabs("phones")].filter(Boolean), views, error, answer, body);
  const open = to => { view = to; answer.replaceChildren(); return load(); };
  const mark = () => history.replaceState(null, "", "#/phones" + (view || q || flaw ? "?" + new URLSearchParams(Object.entries({view, q, flaw}).filter(x => x[1])) : ""));

  async function load() {
    const mine = ++turn; error.textContent = ""; mark();
    redraw(views, ...VIEWS.filter(([k]) => k !== "networks" || can("settings")).map(([k, text]) => h("button", {type: "button", "aria-pressed": String(k === view), onclick: () => open(k)}, text)));
    try { const d = await api(view === "networks" ? "/api/phones/settings" : "/api/phones"); if (mine !== turn) return; data = d; (view === "networks" ? drawNets : view === "extensions" ? drawNumbers : drawPhones)(); }
    catch (e) { if (mine === turn) { body.replaceChildren(); failed(e); } }
  }
  const fits = p => (!flaw || p.flaws.includes(flaw)) && q.toLowerCase().split(/\s+/).every(w => [p.name, p.user, p.extension, p.address, p.mac, p.model, p.maker, p.location, p.department, p.seat ? p.seat.switch : ""].join(" ").toLowerCase().includes(w));

  function drawPhones() {
    const rows = h("div"), [search, fSearch] = input("ph-q", "Search", q, "", {type: "search", placeholder: "Extension, name, address or switch"});
    const some = Object.entries(data.flaws).map(([k, text]) => [k, text, data.phones.filter(p => p.flaws.includes(k)).length]).filter(x => x[2] || x[0] === flaw);
    const [only, fOnly] = choose("ph-flaw", "Show", [["", `All phones (${data.total})`], ...some.map(([k, text, n]) => [k, `${text} (${n})`])], flaw);
    const show = () => {
      const fit = data.phones.filter(fits);
      redraw(rows, fit.length ? table(["Extension", "Phone", "State", "Address", "Switch port", "VLAN", "Power", ""], fit.slice(0, 300).map(p => { const [st, text] = standing(p, data.now); return [
        h("b", null, p.extension || "–"), h("span", null, h("a", {href: "#/devices/" + p.id}, p.name), (p.user || p.model) && h("span", {class: "dim small"}, h("br"), [p.user, p.model].filter(Boolean).join(", "))),
        h("span", {class: "row nowrap start"}, statusIcon(st, 18), text), h("span", {class: "mono"}, p.address || "–"), p.seat ? h("span", null, h("a", {href: p.seat.switch_part ? "#/meraki/devices/" + p.seat.switch_part : `#/devices/${p.seat.switch_device}/ports`}, p.seat.switch), ", port " + p.seat.port) : "–",
        p.seat && p.seat.vlan || "–", power(p.seat), data.may.devices && h("div", {class: "row"}, button("Diagnose", "play", () => diagnose(p), {class: "small", "aria-label": "Diagnose " + p.name}), button("History", "chart", () => measured(p), {class: "small", "aria-label": "Answer times of " + p.name}))]; }), {label: "Phones"})
        : h("p", null, data.total ? "No phone fits." : "There is no phone in the list of devices yet. Import them from GLPI, or choose the kind \"Phone\" for a device."), fit.length > 300 && h("p", {class: "dim"}, `300 of ${fit.length} are shown. Search for the others.`));
    };
    search.addEventListener("input", () => { q = search.value.trim(); mark(); show(); }); only.addEventListener("change", () => { flaw = only.value; mark(); show(); });
    redraw(body, h("section", {class: "panel"}, h("h2", {tabIndex: -1}, "Phones"), h("div", {class: "filters", role: "search"}, fSearch, fOnly), rows), h("p", {class: "dim"}, `NetMedic is not connected to the telephone system. Not known: ${data.unknown.join(", ")}.`)); show();
    const one = wanted && data.phones.find(p => String(p.id) === wanted); wanted = ""; if (one) measured(one);
  }

  /** What the regular pings have shown. This is the way through the network, and the page says so. */
  async function measured(p, span = "24h") {
    const mine = turn; let d;
    try { d = await api(`/api/phones/quality?device=${p.id}&span=${span}`); } catch (e) { failed(e); return; }
    if (mine !== turn) return;
    const s = d.sum, ms = v => v === null ? "–" : v < 10 ? v.toFixed(1) + " ms" : Math.round(v) + " ms", share = v => v === null ? "–" : (v > 0 && v < 10 ? v.toFixed(1) : Math.round(v)) + "%", plots = [];
    const plot = (title, key, text) => { const points = d.slots.filter(x => x[key] !== null).map(x => ({t: x.t, v: x[key]})); if (points.length < 2) return []; const box = h("div", {class: "chart"}); plots.push(() => trend(box, points, text, title)); return [h("h3", null, title), box]; };
    redraw(answer, h("section", {class: "panel", id: "ph-quality"}, h("div", {class: "row spread"}, h("h2", {tabIndex: -1}, "Connection of " + p.name), h("div", {class: "row"}, data.may.devices && button("Diagnose", "play", () => diagnose(p)), button("Close", null, () => answer.replaceChildren()))),
      h("div", {class: "segments", role: "group", "aria-label": "Period"}, [["24h", "24 hours"], ["7d", "7 days"], ["30d", "30 days"]].map(([k, text]) => h("button", {type: "button", "aria-pressed": String(k === span), onclick: () => measured(p, k)}, text))),
      s.tests ? h("dl", {class: "facts"}, [["Answered", `${share(s.share)} of ${s.tests} looks`], ["Answer time", `${ms(s.ms)} on average, ${ms(s.ms_max)} at most`], ["Lost pings", share(s.loss)], ["Variation of the answer time", ms(s.variation)]].map(([k, v]) => [h("dt", null, k), h("dd", null, v)]))
        : h("p", null, p.net ? "Nothing was measured in this time. NetMedic looks at the interval of the voice network, while monitoring is on." : "This phone is in none of the voice networks that were entered, so it is not measured."),
      s.tests && !s.answered ? h("p", null, "It did not answer a single ping in this time. Many phones are set up that way, so this alone is no fault.") : null,
      ...plot("Answer time", "ms", ms), ...plot("Lost pings", "loss", share), h("p", {class: "dim"}, "Measured with pings. This shows the way through the network, not the quality of calls.")));
    for (const f of plots) f();
    answer.scrollIntoView({block: "start"}); answer.querySelector("h2").focus({preventScroll: true});
  }

  async function diagnose(p) {
    answer.replaceChildren(h("section", {class: "panel"}, h("h2", {tabIndex: -1}, "Diagnose " + p.name), loading("Looking at the phone, its switch port and the network…"))); answer.scrollIntoView({block: "start"});
    const mine = turn;
    try {
      const d = await api("/api/phones/diagnose", {body: {device: p.id}}); if (mine !== turn) return;
      const list = (title, some) => some.length ? [h("h3", null, title), h("ul", null, some.map(x => h("li", null, x)))] : [];
      redraw(answer, h("section", {class: "panel", id: "ph-result"}, h("div", {class: "row spread"}, h("h2", {tabIndex: -1}, "Diagnose " + d.phone.name), h("div", {class: "row"}, button("Check again", "again", () => diagnose(p)), button("Write a support report", "report", () => support(p)), button("Close", null, () => answer.replaceChildren()))),
        h("p", {class: "row start"}, statusIcon(d.status, 24), h("b", null, d.title)), h("p", null, d.text), h("h3", null, "What to do"), h("ol", null, d.steps.map(x => h("li", null, x))), ...list("Confirmed", d.confirmed), ...list("Possible", d.suspected),
        h("details", null, h("summary", null, `All ${d.checks.length} checks: ${d.passed.length} passed, ${d.open.length} could not be done`), table(["Step", "Check", "Result"], d.checks.map(c => [c.step, c.name, h("span", {class: "row nowrap start"}, statusIcon(c.status, 18), c.text)]), {label: "Checks"})),
        h("p", {class: "dim"}, `Not known, because NetMedic is not connected to the telephone system: ${d.unknown.join(", ")}.`)));
      answer.querySelector("h2").focus({preventScroll: true});
    } catch (e) { answer.replaceChildren(); failed(e); }
  }

  /** A text for the provider of the telephone service. It is shown here first, and nothing is sent by NetMedic. */
  function support(p) {
    const bad = errorLine(), out = h("div", {class: "stack"}), make = h("button", {class: "primary"}, "Write the report"), who = data.vendor.name || "the telephone provider";
    const [reason, fReason] = input("ps-reason", "What is the problem?", "", "Such as: no sound, cannot call out, the display is dark.", {rows: 2, maxLength: 4000}), [tried, fTried] = input("ps-tried", "What was tried already?", "", "", {rows: 2, maxLength: 4000}), [notes, fNotes] = input("ps-notes", "Notes", "", "", {rows: 2, maxLength: 4000});
    const net = h("input", {type: "checkbox", checked: true}), people = h("input", {type: "checkbox"});
    const form = h("form", {class: "panel", id: "ph-support", novalidate: true}, h("h2", {tabIndex: -1}, "Support report for " + p.name), h("div", {class: "fields"}, fReason, fTried, fNotes), h("label", {class: "plaincheck"}, net, " Leave out addresses, switch names and VLANs"), h("label", {class: "plaincheck"}, people, " Leave out names of people and phones"), bad, h("div", {class: "row"}, make, button("Cancel", null, () => answer.replaceChildren())), out);
    form.addEventListener("submit", async ev => {
      ev.preventDefault(); make.disabled = true; bad.textContent = "";
      try { preview(await api("/api/phones/support", {body: {device: p.id, reason: reason.value, tried: tried.value, notes: notes.value, hide_network: net.checked, hide_people: people.checked}})); } catch (e) { bad.textContent = e.message; }
      make.disabled = false;
    });
    function preview(r) {
      const [text, fText] = input("ps-text", "Read it before you pass it on. You can change it here.", r.text, "", {rows: 20}), subject = r.subject;
      const save = () => { const a = h("a", {href: URL.createObjectURL(new Blob([text.value], {type: "text/plain"})), download: "telephone-support-report.txt"}); a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000); };
      const copy = async () => { try { await navigator.clipboard.writeText(text.value); say("The report was copied"); } catch { text.select(); say("The browser does not allow copying. The text is selected: press Ctrl+C."); } };
      const paper = () => { const w = window.open("", "_blank"); if (!w) { say("The browser has blocked the window for printing."); return; } const page = w.document; page.title = subject; const e = page.createElement("pre"); e.textContent = text.value; page.body.append(e); w.focus(); w.print(); };
      const mail = () => { const short = text.value.length > 1500; location.href = `mailto:${encodeURIComponent(r.vendor.email)}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(short ? "(Paste the report here.)" : text.value)}`; if (short) { copy(); } };
      redraw(out, h("h3", null, "Preview"), r.may_be_service ? null : h("p", {class: "row start"}, statusIcon("attention", 20), `The cause seems to be in your own network, so ${who} may not be able to help.`), fText, h("div", {class: "row"}, button("Copy", "copy", copy), button("Save as text", "download", save), button("Print or save as PDF", "print", paper), button("Open as an email", "mail", mail), ticketLink("device", String(p.id))),
        h("p", {class: "dim"}, "NetMedic sends nothing by itself. The email opens in your own mail program; a long report is copied, so that you can paste it there. For a ticket, copy the report and paste it into the ticket."));
      text.scrollIntoView({block: "center"});
    }
    answer.replaceChildren(form); form.scrollIntoView({block: "start"}); reason.focus({preventScroll: true});
  }

  function drawNumbers() {
    const byId = new Map(data.phones.map(p => [p.id, p])), none = data.phones.filter(p => !p.extension);
    const person = p => h("span", null, h("a", {href: "#/devices/" + p.id}, p.name), h("span", {class: "dim small"}, p.extension ? ` (${FROM[p.extension_from] || ""})` : ""), " ", data.may.devices && button("Change", "pencil", () => number(byId.get(p.id)), {class: "small", "aria-label": "Change the extension of " + p.name}));
    redraw(body, h("section", {class: "panel"}, h("h2", {tabIndex: -1}, "Extensions"), data.extensions.length ? table(["Extension", "Phones", "Remark"], data.extensions.map(e => [h("b", null, e.extension), h("div", {class: "stack"}, e.phones.map(p => person(byId.get(p.id)))), e.twice ? h("span", {class: "row nowrap start"}, statusIcon("attention", 18), "On several phones") : e.phones.length > 1 ? "Shared" : ""]), {label: "Extensions"}) : h("p", null, "No extension is known yet."),
      h("p", {class: "dim"}, "This is what somebody has written down. It does not say that the extension is registered at the telephone system.")), none.length ? h("section", {class: "panel"}, h("h2", null, `Without an extension (${none.length})`), h("div", {class: "stack"}, none.slice(0, 100).map(person)), none.length > 100 && h("p", {class: "dim"}, "The first 100 are shown.")) : null);
  }

  function number(p) {
    const bad = errorLine(), [e, field] = input("ph-ext", "Extension", p.extension, "2 to 8 digits. Leave it empty if the phone has none.", {maxLength: 8, inputMode: "numeric"}), save = h("button", {class: "primary"}, "Save");
    const send = async extension => { bad.textContent = ""; try { await api("/api/phones/extension", {body: {device: p.id, extension}}); say("Saved"); answer.replaceChildren(); await load(); } catch (x) { bad.textContent = x.message; } };
    const form = h("form", {class: "panel", novalidate: true}, h("h2", null, "Extension of " + p.name), field, bad, h("div", {class: "row"}, save, p.extension_from === "hand" && button("Read it from the name again", "again", () => send(null)), button("Cancel", null, () => answer.replaceChildren())));
    form.addEventListener("submit", ev => { ev.preventDefault(); send(e.value.trim()); });
    answer.replaceChildren(form); form.scrollIntoView({block: "start"}); e.focus({preventScroll: true});
  }

  function drawNets() {
    const r = data.rules, bad = errorLine(), save = h("button", {class: "primary"}, "Save the rules");
    const [least, fLeast] = input("ph-least", "Fewest digits", r.least, "", {type: "number", min: 2, max: 8}), [most, fMost] = input("ph-most", "Most digits", r.most, "", {type: "number", min: 2, max: 8});
    const [own, fOwn] = input("ph-own", "Own rules", r.patterns.join("\n"), "One example in each line, with # for the extension and * for any other text, such as TEL-# *. \"EXT. 2235\", \"x2235\" and \"Reception - 2235\" are known already.", {rows: 3}), [shared, fShared] = input("ph-shared", "Shared extensions", r.shared.join(", "), "Extensions that several phones have on purpose.", {});
    const boxes = data.fields.map(([k, text]) => { const e = h("input", {type: "checkbox", checked: r.fields.includes(k)}); return [k, e, h("label", {class: "plaincheck"}, e, " " + text)]; });
    const form = h("form", {class: "panel", novalidate: true}, h("h2", null, "How extensions are written"), h("div", {class: "fields"}, fLeast, fMost, fOwn, fShared), h("fieldset", null, h("legend", null, "Look for them in"), boxes.map(b => b[2])), bad, h("div", {class: "row"}, save));
    form.addEventListener("submit", async ev => {
      ev.preventDefault(); bad.textContent = ""; save.disabled = true;
      try { data = await api("/api/phones/rules", {body: {least: Number(least.value), most: Number(most.value), fields: boxes.filter(b => b[1].checked).map(b => b[0]), patterns: own.value.split("\n").map(x => x.trim()).filter(Boolean), shared: shared.value.split(/[\s,;]+/).filter(Boolean)}}); say("Saved"); } catch (e) { bad.textContent = e.message; }
      save.disabled = false;
    });
    const remove = async n => { try { await api("/api/phones/net?net=" + encodeURIComponent(n.subnet), {method: "DELETE"}); say("Removed"); await load(); } catch (e) { failed(e); } };
    const past = n => { const x = data.day[n.subnet]; return !data.watching ? "Monitoring is off" : !x ? "Not measured yet" : `${x.phones} phones` + (x.ms === null ? ", none answers pings" : `, ${Math.round(x.ms)} ms, ${x.loss.toFixed(1)}% loss`); };
    redraw(body, h("section", {class: "panel"}, h("div", {class: "row spread"}, h("h2", {tabIndex: -1}, "Voice networks"), button("Add a voice network", "plus", () => edit(null), {class: "primary"})),
      data.nets.length ? table(["Name", "Network", "VLAN", "Gateway", "Warning", "Last 24 hours", ""], data.nets.map(n => [n.name, h("span", {class: "mono"}, n.subnet), n.vlan || "–", n.gateway || "–", `${n.slow} ms, ${n.loss}% loss`, past(n), h("div", {class: "row nowrap"}, button("Change", "pencil", () => edit(n), {class: "small", "aria-label": "Change " + n.name}), confirmButton("Remove", `Remove ${n.name}? The phones stay.`, () => remove(n)))]), {label: "Voice networks"}) : h("p", null, "None was entered yet. With one, NetMedic can say if a phone is in the right VLAN and where its gateway is.")), form, provider());
  }

  function provider() {
    const v = data.vendor, bad = errorLine(), some = [["name", "Name"], ["email", "Email address"], ["phone", "Telephone number"], ["account", "Customer number"]].map(([k, text]) => [k, ...input("pv-" + k, text, v[k], "", {maxLength: 120})]), save = h("button", {class: "primary"}, "Save the provider");
    const form = h("form", {class: "panel", novalidate: true}, h("h2", null, "Telephone provider"), h("p", {class: "dim"}, "Who helps when it is not the network. This goes into the support report. NetMedic never writes to them by itself."), h("div", {class: "fields"}, some.map(x => x[2])), bad, h("div", {class: "row"}, save));
    form.addEventListener("submit", async ev => { ev.preventDefault(); bad.textContent = ""; try { data = await api("/api/phones/vendor", {body: Object.fromEntries(some.map(([k, e]) => [k, e.value.trim()]))}); say("Saved"); } catch (e) { bad.textContent = e.message; } });
    return form;
  }

  function edit(n) {
    const x = n || data.empty, bad = errorLine(), save = h("button", {class: "primary"}, "Save"), whole = (k, text, hint) => input("pn-" + k, text, x[k], hint || "", {type: "number", min: 1});
    const [name, fName] = input("pn-name", "Name", x.name, "", {maxLength: 60, required: true}), [subnet, fSubnet] = input("pn-subnet", "Network", x.subnet, "Such as 192.168.50.0/24.", {maxLength: 40, required: true}), [vlan, fVlan] = input("pn-vlan", "Voice VLAN", x.vlan || "", "Leave it empty if you do not know it.", {type: "number", min: 1, max: 4094});
    const [gateway, fGateway] = input("pn-gateway", "Gateway", x.gateway, "", {maxLength: 40}), [every, fEvery] = choose("pn-every", "Look every", data.every.map(m => [String(m), m === 1 ? "1 minute" : m + " minutes"]), String(x.every)), [slow, fSlow] = whole("slow", "Warning at (ms)"), [slowest, fSlowest] = whole("slowest", "Critical at (ms)"), [loss, fLoss] = whole("loss", "Warning at (% loss)"), [lossy, fLossy] = whole("lossy", "Critical at (% loss)"), [without, fWithout] = input("pn-without", "Exceptions", x.without, "Addresses in this network that are no phones, one or one range in each line.", {rows: 2});
    const form = h("form", {class: "panel", novalidate: true}, h("h2", null, n ? "Change " + n.name : "Add a voice network"), h("div", {class: "fields"}, fName, fSubnet, fVlan, fGateway, fEvery, fSlow, fSlowest, fLoss, fLossy, fWithout), h("p", {class: "dim"}, "While monitoring is on, NetMedic sends three pings to each phone in this network at this interval. Nothing is changed at a switch."), bad, h("div", {class: "row"}, save, button("Cancel", null, () => answer.replaceChildren())));
    form.addEventListener("submit", async ev => {
      ev.preventDefault(); save.disabled = true; bad.textContent = "";
      try { await api("/api/phones/net" + (n ? "?net=" + encodeURIComponent(n.subnet) : ""), {body: {...x, name: name.value.trim(), subnet: subnet.value.trim(), vlan: vlan.value ? Number(vlan.value) : null, gateway: gateway.value.trim(), every: Number(every.value), slow: Number(slow.value), slowest: Number(slowest.value), loss: Number(loss.value), lossy: Number(lossy.value), without: without.value}}); say("Saved"); answer.replaceChildren(); await load(); }
      catch (e) { bad.textContent = e.message; save.disabled = false; }
    });
    answer.replaceChildren(form); form.scrollIntoView({block: "start"}); name.focus({preventScroll: true});
  }
  await load();
}
