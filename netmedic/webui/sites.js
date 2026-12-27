// Several locations on one page: how each of them is, how they compare, and whether a problem concerns one or many.
import {ago, api, button, can, confirmButton, copy, duration, errorLine, h, input, msText, percentText, plural, poll, redraw, say, shareText, state, statusIcon, table, when} from "/api.js";
import {ring} from "/charts.js";
import {icon} from "/icons.js";

const LOOK = {online: ["healthy", "healthy"], degraded: ["attention", "attention"], delayed: ["attention", "waiting"], offline: ["problem", "problem"], unknown: ["untested", "untested"], disabled: ["untested", "stopped"], maintenance: ["untested", "tools"]};
const badge = x => h("span", {class: "badge " + LOOK[x.status][0]}, icon(LOOK[x.status][1], 16), x.status_text);

export async function sitesPage(main) {
  const error = errorLine(), editor = h("div"), spread = h("div", {class: "stack"}), cards = h("div", {class: "sitecards"}), compare = h("div"), join = h("div"), admin = can("sites"), left = new Set();
  let d = null, known = "", reporting = null;
  const failed = e => { if (e.status !== 401) error.textContent = e.message; };
  main.append(h("div", {class: "row spread top"}, h("div", {class: "pagehead"}, h("h1", null, "Locations"), h("p", {class: "lead"}, "Each location runs its own NetMedic and sends a short, signed report to this one every minute.")), admin && h("div", {class: "row actions"}, button("Add a location", "plus", () => add(), {class: "primary"}))), error, editor, spread, cards, compare, join);

  function draw() {
    const now = d.now, others = d.sites.filter(x => !x.own);
    const many = d.spread.filter(x => x.several), single = d.spread.filter(x => !x.several);
    redraw(spread, many.map(x => h("section", {class: "panel verdictbox problem"}, h("div", {class: "row nowrap start"}, statusIcon("problem", 24), h("div", null, h("h2", null, x.title), h("p", null, h("b", null, `${x.sites.length} locations: `), x.sites.join(", ")), h("p", {class: "dim"}, x.text))))),
      single.length ? h("section", {class: "panel verdictbox attention"}, h("h2", null, single.length === 1 ? "An outage at one location" : "Outages at one location each"), h("ul", {class: "plainlist tightlist"}, single.map(x => h("li", null, x.title.startsWith(x.sites[0]) ? h("b", null, x.title) : [h("b", null, x.sites[0] + ": "), x.title], h("p", {class: "dim small"}, x.text))))) : null,
      others.length && !d.spread.length ? h("p", {class: "row nowrap start"}, statusIcon(others.some(x => !x.current) ? "untested" : "healthy", 20), h("span", null, others.some(x => !x.current) ? "No location reports an outage. Not every location sends current results." : "No location has an outage.")) : null);
    redraw(cards, d.sites.map(x => {
      const old = !x.current && !x.own, live = x.current;
      return h("article", {class: "panel sitecard" + (old ? " old" : ""), "aria-label": x.name}, h("div", {class: "row spread start nowrap"}, h("div", null, h("h2", null, x.name), h("p", {class: "dim small"}, [x.own ? "This NetMedic" : "", x.department, x.text].filter(Boolean).join(" · "))), badge(x)),
        h("div", {class: "row nowrap siteinfo"}, x.score.score === null ? h("p", {class: "dim noscore"}, "No score") : ring(x.score.score, x.score.grade, 76), h("div", {class: "stack tight"}, h("p", null, x.words), !x.own && h("p", {class: old ? "stale" : "dim small"}, x.seen ? [x.stale ? h("b", null, "Old values. ") : "", `Last report ${ago(x.seen, now)} (${when(x.seen)})`] : "Waiting for the first report"))),
        x.open.length ? h("ul", {class: "plainlist tightlist"}, x.open.slice(0, 4).map(o => h("li", null, h("a", {href: "#/incidents/" + o.id}, o.title), h("span", {class: "dim"}, x.stale ? ` since ${when(o.start)}, at the last report` : [" for ", h("span", {class: "nobr"}, duration(now - o.start))])))) : null,
        x.parts.length ? h("ul", {class: "partline"}, x.parts.slice(0, 8).map(p => h("li", null, statusIcon(live || x.own ? p.status : "untested", 16), p.name))) : null,
        x.score.score !== null && x.score.deductions.length ? h("details", null, h("summary", null, `Why ${x.score.score} points for the last 24 hours`), h("ul", null, x.score.deductions.map(y => h("li", null, `${y.part}: −${y.points}. `, h("span", {class: "dim"}, y.why))))) : null,
        x.warnings.length ? h("p", {class: "row nowrap start"}, statusIcon("attention", 18), h("span", null, x.own ? h("a", {href: "#/warnings"}, plural(x.warnings.length, "early warning")) : [plural(x.warnings.length, "early warning"), ": ", x.warnings.slice(0, 3).join("; ")])) : null,
        h("div", {class: "row small"}, h("a", {href: "#/calendar" + (x.own ? "" : "?site=" + x.id)}, "Calendar"), h("a", {href: "#/incidents?site=" + x.id}, "Incidents"), h("a", {href: "#/reports/location?site=" + x.id}, "Report"), x.own ? admin && h("a", {href: "#/settings/server"}, "Change the name") : admin && [h("button", {type: "button", class: "quiet", "aria-label": "Change " + x.name, onclick: () => add(x)}, "Change"), h("button", {type: "button", class: "quiet", "aria-label": "New code for " + x.name, onclick: () => renew(x)}, "New code"), confirmButton("Remove", "Remove with its history?", async () => { try { await api("/api/sites/" + x.id, {method: "DELETE"}); say("Removed"); known = ""; await load(); state.me.locations -= 1; } catch (e) { failed(e); } }, {class: "quiet danger", "aria-label": "Remove " + x.name})]));
    }));
    drawCompare(); drawJoin();
  }
  function drawCompare() {
    if (d.sites.length < 2) { compare.replaceChildren(); return; }
    const shown = d.sites.filter(x => !left.has(x.id)), part = (x, k) => x.parts.filter(p => p.part === k), rel = x => x.current, available = (v, share) => h("span", {class: "stack tight"}, h("span", null, percentText(v)), v !== null && shareText(share) && h("span", {class: "dim small"}, shareText(share))), avail = (x, k) => { const p = part(x, k)[0]; return !p ? "–" : available(p.week, p.share); }, ms = (x, k) => { const p = part(x, k)[0]; return !p || !rel(x) ? "–" : msText(p.ms); };
    const rows = [["State", x => badge(x)], ["Health score, last 24 hours", x => x.score.score === null ? "–" : `${x.score.score} of 100`], ["Last report", x => x.own ? "–" : x.seen ? h("span", {class: x.stale ? "stale" : null}, ago(x.seen, d.now)) : "Never"], ["Available, last 30 days", x => available(x.month, x.month_share)], ["Down in total, last 30 days", x => x.month === null ? "–" : x.month_down ? duration(x.month_down) : "0 min"], ["Incidents, last 30 days", x => h("a", {href: `#/incidents?site=${x.id}&days=30`}, String(x.incidents))],
      ["Internet, last 7 days", x => avail(x, "internet")], ["Delay to the internet", x => ms(x, "internet")], ["Delay to the router", x => ms(x, "gateway")], ["Name lookup", x => ms(x, "dns")], ["Devices online", x => { const n = x.devices, all = n ? n.online + n.offline : 0; return all && rel(x) ? `${n.online} of ${all}` : "–"; }], ["Early warnings", x => rel(x) ? String(x.warnings.length) : "–"], ...(d.sites.some(x => x.version) ? [["NetMedic", x => x.version || "–"]] : [])].filter(([, f], i) => i < 8 || shown.some(x => f(x) !== "–"));
    redraw(compare, h("section", {class: "panel"}, h("div", {class: "sectionhead flush"}, h("h2", null, "Side by side"), h("p", {class: "dim"}, "The last 30 days are the days of the calendar, today included; the last 7 days end now. Values of a location that does not report are the last known ones.")),
      d.sites.length > 2 ? h("fieldset", null, h("legend", {class: "offscreen"}, "Locations to compare"), h("div", {class: "checks"}, d.sites.map(x => h("label", {class: "plaincheck"}, h("input", {type: "checkbox", checked: !left.has(x.id), onchange: ev => { if (ev.target.checked) left.delete(x.id); else left.add(x.id); drawCompare(); }}), x.name)))) : null,
      h("div", {class: "scroll", tabIndex: 0, role: "region", "aria-label": "Comparison"}, h("table", {class: "sidebyside"}, h("thead", null, h("tr", null, h("td"), shown.map(x => h("th", {scope: "col"}, x.name)))), h("tbody", null, rows.map(([name, f]) => h("tr", null, h("th", {scope: "row"}, name), shown.map(x => h("td", null, f(x))))))))));
  }

  function add(x) {
    const bad = errorLine(), save = h("button", {class: "primary"}, x ? "Save" : "Add and show the code"), [name, fName] = input("t-name", "Name", x ? x.name : "", "For example Berlin office.", {required: true, maxLength: 60}), [department, fDepartment] = input("t-department", "Department", x ? x.department : "", "Optional.", {maxLength: 60}), [text, fText] = input("t-text", "Description", x ? x.text : "", "Optional, for example the street or the person to call.", {maxLength: 200}),
      [address, fAddress] = input("t-address", "Address of this NetMedic", location.origin + "/", "As the other location reaches it, for example over the VPN. With https, nobody can read the reports on their way.", {type: "url", required: true});
    const f = h("form", {class: "panel", novalidate: true}, h("h2", null, x ? "Change " + x.name : "Add a location"), !x && h("p", {class: "dim"}, "You get a connection code. Enter it in the NetMedic of the other location, under Locations. Only the other location connects to this one, so nothing has to be opened in its firewall."), h("div", {class: "fields"}, fName, fDepartment, fText, !x && fAddress), bad, h("div", {class: "row"}, save, button("Cancel", null, () => editor.replaceChildren())));
    f.addEventListener("submit", async ev => {
      ev.preventDefault(); save.disabled = true; bad.textContent = "";
      const body = {name: name.value.trim(), department: department.value.trim(), text: text.value.trim()};
      try { if (x) { await api("/api/sites/" + x.id, {body}); editor.replaceChildren(); say("Saved"); } else { const r = await api("/api/sites", {body: {...body, address: address.value.trim()}}); state.me.locations += 1; code(body.name, r.code, address.value); } known = ""; await load(); } catch (e) { bad.textContent = e.message; save.disabled = false; }
    });
    open(f, name);
  }
  function renew(x) {
    const bad = errorLine(), save = h("button", {class: "primary"}, "Make a new code"), [address, fAddress] = input("t-address", "Address of this NetMedic", location.origin + "/", "", {type: "url", required: true}), f = h("form", {class: "panel", novalidate: true}, h("h2", null, "New code for " + x.name), h("p", null, "The old code stops working at once. The location reports again when the new code has been entered there."), h("div", {class: "fields"}, fAddress), bad, h("div", {class: "row"}, save, button("Cancel", null, () => editor.replaceChildren())));
    f.addEventListener("submit", async ev => { ev.preventDefault(); save.disabled = true; try { code(x.name, (await api("/api/sites/" + x.id, {body: {renew: true, address: address.value.trim()}})).code, address.value); } catch (e) { bad.textContent = e.message; save.disabled = false; } });
    open(f, address);
  }
  function code(name, text, address) {
    const e = h("textarea", {rows: 4, readOnly: true, class: "mono", value: text, id: "t-code"}), b = button("Copy the code", "copy", () => copy(text, b), {class: "primary"});
    const box = h("section", {class: "panel"}, h("h2", null, "The code for " + name), h("p", null, "In the NetMedic of ", h("b", null, name), ", open Locations and choose \"Report to a main NetMedic\". Paste this code there."), h("label", {htmlFor: "t-code"}, "Connection code"), e, h("p", {class: "row nowrap start"}, statusIcon("attention", 20), h("span", null, "It is shown only now. It contains the key of this location, so send it only over a way that you trust.")),
      /^http:/.test(address) && h("p", {class: "row nowrap start"}, statusIcon("attention", 20), h("span", null, "The address does not use https. Reports cannot be forged, but others in the network could read them.")), h("div", {class: "row"}, b, button("Done", null, () => editor.replaceChildren())));
    open(box, e); e.select();
  }
  function open(f, first) { editor.replaceChildren(f); f.scrollIntoView({block: "start"}); first.focus({preventScroll: true}); }

  function drawJoin() {
    if (!admin || !reporting) return;
    const r = reporting;
    if (join.querySelector("textarea") && join.contains(document.activeElement)) return;
    if (r.on) { redraw(join, h("section", {class: "panel"}, h("h2", null, "This NetMedic reports to a main one"), h("dl", {class: "kv"}, h("dt", null, "Address"), h("dd", {class: "mono"}, r.address), h("dt", null, "Way there"), h("dd", null, r.encrypted ? "Encrypted, and every report is signed" : "Not encrypted; every report is signed"), h("dt", null, "Last report"), h("dd", null, r.last ? `${when(r.last)} (${ago(r.last, d.now)})` : "None since the start")), r.error && h("p", {class: "row nowrap start"}, statusIcon("problem", 20), h("span", null, r.error)), h("div", {class: "row"}, confirmButton("Stop reporting", "Stop it?", async () => { try { reporting = await api("/api/sites/reporting", {method: "DELETE"}); drawJoin(); } catch (e) { failed(e); } })))); return; }
    if (join.querySelector("form")) return;
    const bad = errorLine(), [text, fText] = input("j-code", "Connection code", "", "It begins with NM1- and is made in the main NetMedic, under Locations.", {rows: 3}), plain = h("input", {type: "checkbox"}), plainRow = h("label", {class: "plaincheck", hidden: true}, plain, "Send the reports although the way is not encrypted"), save = h("button", {class: "primary"}, "Connect");
    fText.classList.add("wide");
    const f = h("form", {class: "stack", novalidate: true}, h("p", null, "The main NetMedic then shows how this location is: which parts work, incidents and early warnings. It cannot start tests or change anything here, and it gets no addresses, passwords or notes."), r.damaged && h("p", {class: "error"}, "The file with the connection is damaged. Enter the code again."), h("div", {class: "fields"}, fText), plainRow, bad, h("div", {class: "row"}, save));
    f.addEventListener("submit", async ev => { ev.preventDefault(); save.disabled = true; bad.textContent = ""; try { reporting = await api("/api/sites/reporting", {body: {code: text.value.trim(), plain: plain.checked}}); join.replaceChildren(); drawJoin(); say("Connected"); } catch (e) { bad.textContent = e.message; if (/not encrypted|begins with http:/.test(e.message)) plainRow.hidden = false; save.disabled = false; } });
    join.replaceChildren(h("details", {class: "panel"}, h("summary", null, "Report to a main NetMedic"), f));
  }
  async function load(alive = () => true) {
    const [x, r] = await Promise.all([api("/api/sites"), admin ? api("/api/sites/reporting") : null]);
    if (!alive()) return;
    d = x; reporting = r; error.textContent = "";
    const now = JSON.stringify([d.sites, d.spread, r]).replace(/"seen":[\d.]+|"last":[\d.]+|"tried":[\d.]+/g, "") + Math.floor(d.now / 30);
    if (now !== known) { known = now; draw(); }
  }
  state.leave = poll(load, 15000, failed);
}
