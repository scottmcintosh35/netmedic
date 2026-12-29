// Tables that can be sorted by a click on a heading, whose columns can be chosen, and filters that this browser remembers.
import {h, queryText} from "/api.js";
import {store, stored} from "/frame.js";

/** all: [[key, text, make(row), {sort, num, off}]]. The first column is always there. again() draws the table once more. */
export function kit(name, all, again) {
  const key = "columns-" + name, usual = all.filter(c => !(c[3] || {}).off).map(c => c[0]);
  let chosen = (stored(key) || "").split(",").filter(k => all.some(c => c[0] === k));
  if (!chosen.length) chosen = usual;
  if (!chosen.includes(all[0][0])) chosen.unshift(all[0][0]);
  const boxes = h("div", {class: "checks"}), save = () => { store(key, chosen.join(",")); again(); };
  const fill = () => boxes.replaceChildren(...all.map(([k, text], i) => h("label", {class: "plaincheck"}, h("input", {type: "checkbox", checked: chosen.includes(k), disabled: i === 0, onchange: ev => { chosen = all.map(c => c[0]).filter(c => c === k ? ev.currentTarget.checked : chosen.includes(c)); save(); }}), text)));
  const choice = (text, keys) => h("button", {type: "button", class: "small", onclick: () => { chosen = keys; fill(); save(); }}, text);
  fill();
  const mine = () => all.filter(c => chosen.includes(c[0]));
  return {
    chooser: h("details", null, h("summary", null, "Columns"), boxes, h("div", {class: "row"}, choice("Usual columns", usual), choice("All columns", all.map(c => c[0])), h("span", {class: "dim"}, "Your choice stays in this browser."))),
    /** sort: "name" or "-name"; turn(sort) loads the table in another order. */
    heads: (sort, turn) => mine().map(([, text, , o = {}]) => o.sort ? {text, num: o.num, sort: sort === o.sort ? "ascending" : sort === "-" + o.sort ? "descending" : "none", onsort: () => turn(sort === "-" + o.sort ? o.sort : sort === o.sort ? "-" + o.sort : o.first === "up" ? o.sort : "-" + o.sort)} : {text, num: o.num}),
    cells: row => mine().map(c => c[2](row)),
    has: k => chosen.includes(k),
    wide: () => chosen.length > 7,
  };
}

/** What somebody has chosen above a table. It is in the address of the page, and without one there the last choice of this browser counts. */
export function chosenFilters(name, keys, query) {
  const kept = new URLSearchParams([...query.keys()].length ? query : stored("filters-" + name) || ""), f = Object.fromEntries(keys.map(k => [k, kept.get(k) || ""]));
  return {f, keep(page) { const text = queryText({...f, page: ""}); store("filters-" + name, text.slice(1)); history.replaceState(null, "", "#/" + page + queryText({...f, page: Number(f.page) || ""})); }};
}

/** A choice of a day at the beginning or the end of a time, as seconds. */
export const dayField = (id, label, seconds, end, changed) => {
  const day = seconds ? new Date(seconds * 1000) : null, pad = n => String(n).padStart(2, "0");
  const e = h("input", {id, type: "date", value: day ? `${day.getFullYear()}-${pad(day.getMonth() + 1)}-${pad(day.getDate())}` : "", onchange: () => { const [y, m, d] = e.value.split("-").map(Number); changed(e.value ? String(Math.floor(new Date(y, m - 1, d, end ? 23 : 0, end ? 59 : 0, end ? 59 : 0).getTime() / 1000)) : ""); }});
  return h("div", {class: "field"}, h("label", {htmlFor: id}, label), e);
};
