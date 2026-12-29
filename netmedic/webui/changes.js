// "What Changed?": the network now compared with a time when it was known to be good.
import {ago, api, badge, button, can, confirmButton, errorLine, h, monitorTabs, say, state, statusIcon, table, when} from "/api.js";
import {explain} from "/help.js";
import {changeTabs, historyPart} from "/changelog.js";
import {addressPart} from "/devicenet.js";
import {icon} from "/icons.js";

const SIGN = {problem: "problem", attention: "attention", info: "info"};

export async function changesPage(main, part, query) {
  if (part === "history" && can("devices")) {
    main.append(h("div", {class: "pagehead"}, h("h1", null, "What Changed?"), h("p", {class: "lead"}, "Each difference that NetMedic has seen, and each change that somebody has made here. Who has made an observed change is not known.")), monitorTabs("changes"), changeTabs("changes/history"));
    return historyPart(main, query);
  }
  if (part === "addresses" && can("devices")) {
    main.append(h("div", {class: "pagehead"}, h("h1", null, "What Changed?"), h("p", {class: "lead"}, "Which device has or had an IP address, since when, and why it changed.")), monitorTabs("changes"), changeTabs("changes/addresses"));
    return addressPart(main, query);
  }
  const error = errorLine(), result = h("div", {class: "stack"}), saved = h("div", {class: "stack"}), tech = can("baselines");
  main.append(h("div", {class: "pagehead"}, h("h1", null, "What Changed?"), h("p", {class: "lead"}, "NetMedic compares the network now with a known good baseline: a picture of the network that was saved while everything worked.")), monitorTabs("changes"), changeTabs("changes"), error, result, saved);
  let list = [], chosen = query.get("baseline"), turn = 0;

  async function load() {
    list = await api("/api/baselines");
    drawSaved();
  }
  async function compare() {
    const mine = ++turn, good = list.find(b => b.id === chosen) || list.find(b => b.healthy);
    if (!good) {
      result.replaceChildren(h("section", {class: "panel"}, h("div", {class: "state untested"}, statusIcon("untested", 40), h("div", null, h("p", {class: "verdict"}, "There is no known good baseline yet"), h("p", {class: "dim"}, tech ? "Save one now if the network works. Later, NetMedic can tell you what is different." : "A technician can save one while the network works.")))));
      return;
    }
    result.replaceChildren(h("section", {class: "panel"}, h("p", {class: "current row nowrap", role: "status"}, statusIcon("running", 22), "Looking at the network now. This takes a few seconds.")));
    let d;
    try { d = await api("/api/changes?baseline=" + good.id); } catch (e) { if (mine === turn) { result.replaceChildren(); if (e.status !== 401) error.textContent = e.message; } return; }
    if (mine !== turn) return;
    say(d.headline);
    const show = c => h("li", {class: "changeitem " + c.severity}, icon(SIGN[c.severity], 22), h("div", null, h("b", null, c.title), h("p", null, c.text), c.detail && h("p", {class: "dim mono small"}, c.detail)));
    const weighty = d.changes.filter(c => c.severity !== "info"), minor = d.changes.filter(c => c.severity === "info");
    result.replaceChildren(h("section", {class: "panel verdictbox " + d.status}, h("div", {class: "state " + d.status}, statusIcon(d.status, 40), h("div", null, h("p", {class: "verdict"}, d.headline), h("p", null, d.text))),
      h("p", {class: "dim"}, `Compared with "${d.baseline.name}", saved ${when(d.baseline.created)} (${ago(d.baseline.created, d.time)}).`, !d.baseline.healthy && " The network was not healthy at that time."),
      d.broken.length ? h("div", null, h("h2", null, "Not working right now"), h("ul", {class: "good"}, d.broken.map(x => h("li", null, statusIcon("problem", 20), h("span", null, x))))) : null,
      h("div", {class: "row"}, button("Compare again", "again", () => compare()), h("a", {class: "button", href: "#/"}, icon("heart", 18), h("span", null, "Run a guided test")))),
      ...(weighty.length ? [h("section", {class: "panel"}, h("h2", null, "Important changes"), h("ul", {class: "changelist"}, weighty.map(show)))] : []),
      ...(minor.length ? [h("section", {class: "panel"}, h("h2", null, "Changes that are usually harmless"), h("ul", {class: "changelist"}, minor.map(show)))] : []),
      ...(d.notes.length ? [h("section", {class: "panel"}, h("h2", null, "Please note"), h("ul", null, d.notes.map(n => h("li", null, n))))] : []));
  }

  function drawSaved() {
    const name = h("input", {id: "b-name", maxLength: 60, autocomplete: "off", placeholder: "For example: after the new router"}), bad = h("div"), save = h("button", {class: "primary"}, "Save the network as it is now");
    const form = h("form", {class: "stack"}, h("div", {class: "field"}, h("label", {htmlFor: "b-name"}, "Name"), name), bad, h("div", {class: "row"}, save));
    const store = async anyway => {
      save.disabled = true; bad.replaceChildren(h("p", {class: "row nowrap", role: "status"}, statusIcon("running", 20), "Testing first, to make sure that the network is healthy…"));
      try { const b = await api("/api/baselines", {body: {name: name.value, anyway}}); chosen = null; await load(); say("Saved"); if (b.healthy) compare(); }
      catch (e) { bad.replaceChildren(h("p", {class: "error", role: "alert"}, e.message), e.status === 409 ? h("div", {class: "row"}, h("p", {class: "dim"}, "It is better to save it when everything works. A baseline saved now is marked and never used as the last good one."), button("Save it anyway", null, () => store(true))) : ""); }
      save.disabled = false;
    };
    form.addEventListener("submit", ev => { ev.preventDefault(); store(false); });
    const actions = b => h("div", {class: "row"}, h("button", {type: "button", "aria-label": "Compare with " + b.name, onclick: () => { chosen = b.id; compare(); scrollTo(0, 0); }}, "Compare"),
      tech && confirmButton("Delete", "Delete for good?", async () => { try { await api("/api/baselines/" + b.id, {method: "DELETE"}); if (chosen === b.id) chosen = null; await load(); } catch (e) { error.textContent = e.message; } }, {"aria-label": "Delete " + b.name}));
    saved.replaceChildren(...(tech ? [h("section", {class: "panel"}, h("div", {class: "sectionhead flush"}, h("h2", null, "Save a known good baseline"), explain("Known good baseline")), h("p", {class: "dim"}, "Do this while everything works, and again after each planned change. It holds the addresses, routes, DNS servers, firewall state and test results of this server, and stays on it."), form)] : []),
      ...(list.length ? [h("section", {class: "panel"}, h("h2", null, "Saved baselines"), table(["Name", "Saved", "Network then", "Actions"], list.map(b => [h("span", null, h("b", null, b.name), b.author && h("span", {class: "dim"}, h("br"), "by " + b.author)), when(b.created), b.healthy ? badge("healthy") : h("span", null, badge("attention"), b.problems.length ? h("span", {class: "dim small"}, h("br"), b.problems.join("; ")) : null), actions(b)]), {label: "Saved baselines"}))] : []));
  }
  await load();
  await compare();
}
