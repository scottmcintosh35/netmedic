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
  const fitted = fitting(name, again), mine = () => all.filter(c => chosen.includes(c[0]));
  return {
    chooser: h("details", null, h("summary", null, "Columns"), boxes, h("div", {class: "row"}, choice("Usual columns", usual), choice("All columns", all.map(c => c[0])), fitted.tools), fitted.note),
    /** sort: "name" or "-name"; turn(sort) loads the table in another order. */
    heads: (sort, turn) => mine().map(([, text, , o = {}]) => o.sort ? {text, num: o.num, sort: sort === o.sort ? "ascending" : sort === "-" + o.sort ? "descending" : "none", onsort: () => turn(sort === "-" + o.sort ? o.sort : sort === o.sort ? "-" + o.sort : o.first === "up" ? o.sort : "-" + o.sort)} : {text, num: o.num}),
    cells: row => mine().map(c => c[2](row)),
    has: k => chosen.includes(k),
    look: () => [chosen.length > 7 && "wide", fitted.look()].filter(Boolean).join(" "),
    sized: box => fitted.sized(box, mine().map(c => c[0])),
    busy: fitted.busy,
  };
}

/** Columns that can be made wider and narrower: with the mouse or a finger, or with the arrow keys. A double click fits a column to its content.
    The widths stay in this browser. Once one was changed, every column keeps its width, and the last one takes what is left. */
function sizes(name) {
  const key = "widths-" + name, LEAST = 56, MOST = 900, USUAL = 150, fit = n => Math.round(Math.max(LEAST, Math.min(MOST, n)));
  let widths = {}, busy = false, all = () => {};
  try { for (const [k, n] of Object.entries(JSON.parse(stored(key)) || {})) if (Number.isFinite(n)) widths[k] = fit(n); } catch { widths = {}; }
  const keep = () => store(key, JSON.stringify(widths));
  return {
    busy: () => busy,
    /** Every column as wide as its content, but none so wide that it pushes the others away. */
    fit: () => all(),
    reset() { widths = {}; keep(); },
    /** box: what table() gives; keys: which column is which. */
    apply(box, keys) {
      const t = box.querySelector("table"), heads = [...t.querySelectorAll("thead th")], cols = h("colgroup", null, keys.map(() => h("col")));
      t.prepend(cols);
      const show = () => {
        const on = Object.keys(widths).length > 0, last = keys.length - 1;
        t.classList.toggle("sized", on);
        keys.forEach((k, i) => { cols.children[i].style.width = on && i < last ? (widths[k] || USUAL) + "px" : ""; });
        t.style.setProperty("--sized", on ? keys.reduce((n, k) => n + (widths[k] || USUAL), 0) + "px" : "auto");
      };
      /** From the first change on, the others stay as they are now. */
      const freeze = () => { const now = heads.map(e => Math.ceil(e.getBoundingClientRect().width)); keys.forEach((k, i) => { widths[k] = widths[k] || fit(now[i]); }); };
      const put = (k, n) => { widths[k] = fit(n); show(); };
      const content = i => { t.classList.add("measured"); const n = Math.ceil(heads[i].getBoundingClientRect().width) + 1; t.classList.remove("measured"); return Math.min(n, 600); };
      heads.slice(0, -1).forEach((th, i) => {
        const k = keys[i], text = th.textContent.replace(/[▲▼]/g, "").trim();
        const grip = h("button", {type: "button", class: "colgrip", title: "Drag to resize, double-click to fit", "aria-label": `Width of the column ${text}: left and right arrow keys change it, Enter fits it to its content`});
        grip.addEventListener("pointerdown", ev => {
          if (ev.button) return;
          ev.preventDefault(); grip.focus({preventScroll: true}); grip.setPointerCapture(ev.pointerId);
          const from = ev.clientX, was = th.getBoundingClientRect().width, before = {...widths}; let moved = false; busy = true;
          const move = e => { if (!moved && Math.abs(e.clientX - from) < 3) return; if (!moved) { moved = true; freeze(); } put(k, was + e.clientX - from); };
          const end = e => { busy = false; for (const [n, f] of [["pointermove", move], ["pointerup", end], ["pointercancel", end], ["lostpointercapture", end]]) grip.removeEventListener(n, f); if (e.type === "pointercancel") { widths = before; show(); } else if (moved) keep(); };
          for (const [n, f] of [["pointermove", move], ["pointerup", end], ["pointercancel", end], ["lostpointercapture", end]]) grip.addEventListener(n, f);
        });
        const whole = () => { freeze(); put(k, content(i)); keep(); };
        grip.addEventListener("dblclick", whole);
        grip.addEventListener("keydown", ev => {
          const step = {ArrowLeft: -16, ArrowRight: 16}[ev.key];
          if (step) { ev.preventDefault(); freeze(); put(k, widths[k] + step); keep(); } else if (ev.key === "Enter") { ev.preventDefault(); whole(); }
        });
        th.append(grip);
      });
      all = () => { const wide = heads.map((_, i) => Math.min(content(i), 340)); keys.forEach((k, i) => { widths[k] = fit(wide[i]); }); show(); keep(); };
      show();
      return box;
    },
  };
}

/** All texts in a cell, each for itself: compact rows show only the first line. */
const words = e => [...e.childNodes].flatMap(n => n.nodeType === 3 ? [n.textContent.trim()] : words(n)).filter(Boolean);

/** Widths and compact rows for one list: the buttons for them, and what they do to its table. dense: whether its rows can be compact. */
export function fitting(name, again, dense = true) {
  const widths = sizes(name), key = "compact-" + name, small = (text, onclick) => h("button", {type: "button", class: "small", onclick}, text);
  const compact = h("input", {type: "checkbox", class: "compactrows", checked: stored(key) === "1", onchange: () => { store(key, compact.checked ? "1" : ""); again(); }});
  return {
    tools: [small("Fit to content", () => widths.fit()), small("Reset the widths", () => { widths.reset(); again(); }), dense && h("label", {class: "plaincheck"}, compact, "Compact rows")],
    note: h("p", {class: "dim small"}, "Drag the line at the right of a heading to change the width of a column. Double-click it to fit the content. Your choice stays in this browser."),
    look: () => dense && compact.checked ? "tight" : "",
    /** box: what table() gives; keys: which column is which. */
    sized(box, keys) {
      if (dense && compact.checked) for (const td of box.querySelectorAll("tbody td")) td.title = words(td).join(" ");
      return widths.apply(box, keys);
    },
    busy: widths.busy,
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
