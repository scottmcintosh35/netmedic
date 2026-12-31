// The columns of the list of devices: everybody chooses their own, and sorts by one of them. The choice stays in this browser.
import {ago, h, when} from "/api.js";
import {stored, store} from "/frame.js";
import {icon} from "/icons.js";
import {sizes} from "/tablekit.js";

const mono = v => v ? h("span", {class: "mono addr"}, v) : "–";
/** What only GLPI says is marked: nobody has seen that address in the network. */
const told = v => h("span", null, mono(v), h("span", {class: "dim small"}, h("br"), "from GLPI"));
/** All texts in a cell, each for itself: compact rows show only the first line. */
const words = e => [...e.childNodes].flatMap(n => n.nodeType === 3 ? [n.textContent.trim()] : words(n)).filter(Boolean);
const fact = k => x => (x.facts && x.facts[k]) || "–";
const VERIFIED = {yes: ["healthy", "Verified"], review: ["attention", "To review"], no: ["untested", "Not in GLPI"]};
function verified(x) {
  const [pic, text] = VERIFIED[x.verified] || VERIFIED.no, link = x.glpi && x.glpi.link;
  return h("span", {class: "row nowrap start"}, icon(pic, 18), h("span", null, text, link ? [h("br"), h("a", {href: link, target: "_blank", rel: "noopener noreferrer", "aria-label": `Open ${x.name} in GLPI`}, "Open in GLPI")] : null));
}
/** [key, heading, what it shows, shown at first]; the name and the state have to know more, and come from the page. */
const COLUMNS = [["name", "Device", null, true], ["status", "State", null, true], ["user", "Assigned to", fact("user"), false], ["ip", "Address", x => x.address || x.ip ? mono(x.address || x.ip) : x.glpi && x.glpi.ip ? told(x.glpi.ip) : "–", true], ["mac", "Hardware address", x => x.mac ? mono(x.mac) : x.glpi && x.glpi.mac ? told(x.glpi.mac) : "–", false], ["maker", "Manufacturer", fact("maker"), false], ["model", "Model", fact("model"), false], ["serial", "Serial number", fact("serial"), false], ["asset", "Asset tag", fact("asset"), false],
  ["location", "Location", x => x.location || "–", true], ["department", "Department", x => x.department || "–", true], ["category", "Kind", null, false], ["verified", "GLPI", verified, false], ["last", "Last seen", (x, now) => x.last ? h("span", {title: when(x.last)}, ago(x.last, now)) : "Never", true]];
const KEY = "device-columns", TIGHT = "device-compact";

/** own: {name, status, category: x => what the cell shows}; more: {people, glpi}; again() after another choice. */
export function columns(own, more, again) {
  const all = COLUMNS.filter(([k]) => (k !== "verified" || more.glpi) && (k !== "user" || more.people)), known = all.map(c => c[0]);
  let chosen = (stored(KEY) || "").split(",").filter(k => known.includes(k));
  if (!chosen.length) chosen = all.filter(c => c[3] || more.glpi && c[0] === "verified").map(c => c[0]);
  if (!chosen.includes("name")) chosen.unshift("name");
  const save = () => { store(KEY, chosen.join(",")); again(); }, boxes = h("div", {class: "checks"});
  const fill = () => boxes.replaceChildren(...all.map(([k, text]) => h("label", {class: "plaincheck"}, h("input", {type: "checkbox", id: "d-col-" + k, checked: chosen.includes(k), disabled: k === "name", onchange: ev => { chosen = all.map(c => c[0]).filter(c => c === k ? ev.currentTarget.checked : chosen.includes(c)); save(); }}), text)));
  fill();
  const widths = sizes("devices"), compact = h("input", {type: "checkbox", id: "d-compact", checked: stored(TIGHT) === "1", onchange: () => { store(TIGHT, compact.checked ? "1" : ""); again(); }});
  const button = (text, keys) => h("button", {type: "button", class: "small", onclick: () => { chosen = known.filter(k => keys.includes(k)); fill(); save(); }}, text);
  return {
    chooser: h("details", {id: "d-columns"}, h("summary", null, "Columns"), boxes, h("div", {class: "row"}, button("Usual columns", COLUMNS.filter(c => c[3] || c[0] === "verified").map(c => c[0])), button("All columns", known), h("button", {type: "button", class: "small", onclick: () => widths.fit()}, "Fit to content"), h("button", {type: "button", class: "small", onclick: () => { widths.reset(); again(); }}, "Reset the widths"), h("label", {class: "plaincheck"}, compact, "Compact rows")), h("p", {class: "dim small"}, "Drag the line at the right of a heading to change the width of a column. Double-click it to fit the content. Your choice stays in this browser.")),
    /** f: {sort, order}; turn(key) sorts by another column, or the other way round. */
    heads: (f, turn) => all.filter(c => chosen.includes(c[0])).map(([k, text]) => ({text, sort: f.sort === k ? f.order === "down" ? "descending" : "ascending" : "none", onsort: () => turn(k)})),
    cells: (x, now) => all.filter(c => chosen.includes(c[0])).map(([k, , make]) => own[k] ? own[k](x) : make(x, now)),
    names: all.map(([k, text]) => [k, text]), look: () => [chosen.length > 7 && "wide", compact.checked && "tight"].filter(Boolean).join(" "),
    /** box: the table with these columns. */
    sized(box) {
      if (compact.checked) for (const td of box.querySelectorAll("tbody td")) td.title = words(td).join(" ");
      return widths.apply(box, all.map(c => c[0]).filter(k => chosen.includes(k)));
    },
    busy: widths.busy,
  };
}
