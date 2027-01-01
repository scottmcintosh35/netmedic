// Cisco Meraki: copies of the configuration, what was changed in it and when. NetMedic only reads; an older copy can be looked at, not put back.
import {api, button, can, empty, errorLine, h, linkButton, plural, queryText, statusIcon, table, when} from "/api.js";
import {panel} from "/virtparts.js";
import {live} from "/merakiparts.js";

const DAYS = [["7", "7 days"], ["30", "30 days"], ["90", "90 days"], ["365", "1 year"]];
const SIGNS = {"+": ["new", "New"], "-": ["gone", "Before"], " ": ["same", ""], "…": ["same", ""]};
const address = o => "#/meraki/config" + queryText(o);
const go = o => { location.hash = address(o); };
/** What is different, line by line. The sign is there for everybody who does not see the colors. */
const difference = rows => h("div", {class: "confdiff", role: "region", tabIndex: 0, "aria-label": "What is different"}, rows.map(([sign, text]) => h("div", {class: SIGNS[sign][0]}, h("span", {class: "sign"}, sign === " " ? "" : sign, SIGNS[sign][1] && h("span", {class: "offscreen"}, SIGNS[sign][1] + ": ")), h("span", null, text))));
const pick = (id, label, value, choices, change) => h("div", {class: "field"}, h("label", {for: id}, label), h("select", {id, onchange: e => change(e.target.value)}, choices.map(([k, t]) => h("option", {value: k, selected: String(k) === String(value)}, t))));
const blocked = () => empty("lock", "Your account may not see configurations", "They say how the network is protected. An administrator can allow it with a role of its own, under Settings, Accounts and access.");

export function configPage(box, query) {
  if (!can("configurations")) { box.append(blocked()); return; }
  return query.get("copy") ? onePage(box, query) : allPage(box, query);
}

const valueBox = x => x.old === null && x.new === null ? "–" : h("details", {"data-keep": "log-" + x.id}, h("summary", null, "Before and after"), h("div", {class: "confpair"}, h("div", null, h("b", null, "Before"), h("pre", null, x.old ?? "none")), h("div", null, h("b", null, "After"), h("pre", null, x.new ?? "none"))));
const noted = p => p.status === 403 ? "The API key may not read it" : [400, 404].includes(p.status) ? "Not turned on or not offered here" : "Could not be read the last time";
function parts(p) {
  const bad = p.unread.filter(u => ![400, 404].includes(u.status)), none = p.unread.filter(u => [400, 404].includes(u.status));
  return h("details", {class: "panel", "data-keep": "conf-" + p.ref}, h("summary", null, h("b", null, p.name), `: ${plural(p.parts.length, "part")}`, bad.length > 0 && h("span", null, ", ", statusIcon("attention", 16), ` ${bad.length} not read`)),
    p.parts.length > 0 && table(["Part", "Last changed", "Last read", {text: "Copies", num: true}], p.parts.map(x => [h("a", {href: address({copy: x.id})}, x.title), x.changed ? when(x.changed) : "No change seen yet", when(x.last), x.copies]), {label: "Copies of " + p.name}),
    bad.length > 0 && h("ul", {class: "plainlist"}, bad.map(u => h("li", null, `${u.title}: ${noted(u)}`))), none.length > 0 && h("p", {class: "dim small"}, "Not turned on or not offered here: ", none.map(u => u.title).join(", "), "."));
}

function allPage(box, query) {
  const place = query.get("place") || "", days = query.get("days") || "30", page = Number(query.get("page")) || 0, error = errorLine(); box.append(error);
  return live(box, "/config", d => {
    if (!d.copies && !d.places.length && !d.changes.length) return empty("history", "No copies of the configuration are kept", "NetMedic can read the settings of your firewalls, switches and wireless networks once a day and show what was changed. It is turned off.", can("connections") && linkButton("Turn it on in the settings", "settings", "#/settings/connections?show=meraki"));
    const now = async e => { const b = e.currentTarget; b.disabled = true; error.textContent = ""; try { await api("/api/meraki/config/now", {body: {}}); b.querySelector("span").textContent = "It is being read"; } catch (x) { b.disabled = false; error.textContent = x.message; } };
    const shown = d.places.filter(p => (!place || p.ref === place) && (p.parts.length || p.unread.some(u => ![400, 404].includes(u.status)))), names = {net: "Networks", dev: "Switches", org: "Organizations"};
    return [!d.copies && h("div", {class: "notebox attention", role: "status"}, h("p", null, "Copies are turned off at the moment. What was kept before is still here.")), d.logged === false && h("div", {class: "notebox attention", role: "status"}, h("p", null, "The change log of Cisco Meraki cannot be read. Without it, NetMedic finds a change only with the next daily copy and does not know who made it.")),
      h("div", {class: "row"}, pick("mc-place", "Where", place, [["", "Everywhere"], ...d.choices], v => go({place: v, days})), pick("mc-days", "Time", days, DAYS, v => go({place, days: v})), d.copies && button("Read everything now", "again", now)),
      panel("What was changed", "“Change log” comes from Cisco Meraki, with the time and the person. “Copy” means that NetMedic found a difference between two copies; the change was made at some time between them.", d.changes.length ? table(["When", "Where", "What", "Who", "Known from", "Details"], d.changes.map(x => [when(x.time), x.name, x.title, x.who || "Not known", x.basis === "log" ? "Change log" : "Copy", x.basis === "log" ? valueBox(x) : h("a", {href: address({copy: x.id})}, "What is different")]), {label: "Changes"}) : h("p", null, "No change is known in this time."),
        (page > 0 || d.more) && h("div", {class: "row"}, page > 0 && linkButton("Newer", null, address({place, days, page: page - 1 || ""})), d.more && linkButton("Older", null, address({place, days, page: page + 1})))),
      h("h2", null, "Copies"), h("p", {class: "dim"}, "Each part of the configuration is read once a day and kept when it is different. Passwords and keys are not kept."),
      shown.length ? Object.keys(names).filter(k => shown.some(p => p.kind === k)).map(k => h("div", {class: "stack"}, h("h3", null, names[k]), shown.filter(p => p.kind === k).map(parts))) : h("p", null, "The first copies are made with the next synchronization. With many devices this takes several of them.")];
  }, 60000, () => queryText({place, days, page: page || ""}));
}

function onePage(box, query) {
  const key = query.get("copy"), against = query.get("against") || "", path = `/config/${encodeURIComponent(key)}`;
  return live(box, path, d => {
    const at = v => when(v.time), others = d.versions.filter(v => v.id !== d.id), lost = "This copy was made with another key, for example on another server, and cannot be read here.";
    return [h("p", null, h("a", {href: address({place: d.place})}, "All changes here")), h("h2", {class: "big"}, `${d.title}: ${d.name}`), h("p", {class: "dim"}, `Seen first ${when(d.time)}, last ${when(d.last)}.`),
      h("div", {class: "row"}, pick("mc-copy", "Copy of", d.id, d.versions.map(v => [v.id, at(v)]), v => go({copy: v})), others.length > 0 && pick("mc-against", "Compared with", d.against || "", [...(d.against ? [] : [["", "Choose…"]]), ...others.map(v => [v.id, at(v)])], v => v && go({copy: d.id, against: v}))),
      d.text === null ? h("p", {class: "error"}, lost) : [
        panel("What is different", d.against ? `“+” is in the copy of ${when(d.time)}, “-” is in the one of ${at(d.versions.find(v => v.id === d.against))}.` : "", !d.against ? h("p", null, "This is the oldest copy. There is nothing before it to compare it with.") : d.changes === null ? h("p", null, "The other copy was made with another key and cannot be read here.") : d.changes.length ? difference(d.changes) : h("p", null, "These two copies are the same.")),
        h("details", {class: "panel", "data-keep": "conf-text", open: !d.against}, h("summary", null, h("b", null, "The whole copy")), h("pre", {class: "conftext"}, d.text || "Empty"))]];
  }, 60000, () => queryText({against}));
}
