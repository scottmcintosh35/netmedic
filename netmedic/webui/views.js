// Saved views of a list: its filters, its order and its columns under a name. They stay in this browser.
import {button, h, redraw} from "/api.js";
import {store, stored} from "/frame.js";

const MOST = 20, LONG = 40;

/** What is stored, without anything that is not a view: [{name, f: {key: text}, columns: [key]}]. */
export function readViews(text, keys) {
  let all = [];
  try { all = JSON.parse(text); } catch { /* nothing is stored, or it is damaged */ }
  const word = v => typeof v === "string" && v.length <= 200;
  return (Array.isArray(all) ? all : []).filter(v => v && word(v.name) && v.name.trim() && v.f && typeof v.f === "object").slice(0, MOST)
    .map(v => ({name: v.name.trim().slice(0, LONG), f: Object.fromEntries(keys.filter(k => word(v.f[k]) && v.f[k]).map(k => [k, v.f[k]])), columns: Array.isArray(v.columns) ? v.columns.filter(word) : []}));
}

/** keys: the filters that belong to a view. now(): {f, columns} as they are; open(view) shows one. draw() after every change of the list. */
export function views(name, keys, now, open) {
  const key = "views-" + name, box = h("div", {class: "row", role: "group", "aria-label": "Saved views", "data-views": name});
  let all = readViews(stored(key), keys), asking = false;
  const save = () => store(key, JSON.stringify(all)), plain = v => JSON.stringify([keys.map(k => v.f[k] || ""), [...v.columns].sort()]);
  function add(ev) {
    ev.preventDefault();
    const text = box.querySelector("input").value.trim(), old = all.findIndex(v => v.name.toLowerCase() === text.toLowerCase()); if (!text) return;
    const x = now(), view = {name: text, f: Object.fromEntries(keys.filter(k => x.f[k]).map(k => [k, x.f[k]])), columns: x.columns};
    if (old >= 0) all[old] = view; else all.push(view);
    asking = false; save(); draw(); [...box.querySelectorAll("button")].find(b => b.textContent === text)?.focus();
  }
  function draw() {
    if (asking && box.querySelector("form")) return;          // somebody is typing a name
    const here = plain(now()), at = all.findIndex(v => plain(v) === here);
    if (asking) {
      redraw(box, h("form", {class: "row", onsubmit: add}, h("input", {type: "text", maxLength: LONG, required: true, "aria-label": "Name of the view", placeholder: "Name, for example Offline printers"}), h("button", {class: "small primary"}, "Save view"), button("Cancel", null, () => { asking = false; box.replaceChildren(); draw(); }, {class: "small"}), h("span", {class: "dim small"}, "A view that has this name already is replaced.")));
      box.querySelector("input").focus(); return;
    }
    redraw(box, all.length > 0 && h("span", {class: "dim"}, "Views"), all.map((v, i) => button(v.name, null, () => open(v), {class: "small", "aria-pressed": String(i === at)})),
      at < 0 && all.length < MOST && button("Save this view", "plus", () => { asking = true; draw(); }, {class: "small quiet"}),
      at >= 0 && button("Delete this view", null, () => { all.splice(at, 1); save(); draw(); }, {class: "small quiet"}));
  }
  return {box, draw};
}
