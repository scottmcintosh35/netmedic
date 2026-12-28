// How the panes of the Live Terminal lie next to each other: tabs, and in each tab a tree of halves that can be resized.
import {button, h} from "/api.js";
import {icon} from "/icons.js";

const clamp = x => Math.min(.9, Math.max(.1, x));
export const tool = (text, name, onclick, props = {}) => h("button", {type: "button", class: "tw-tool", title: text, "aria-label": text, onclick, ...props}, icon(name, 18));

/** A bar between two things: drag it, or use the arrow keys. ratio is the share of the first one. */
export function divider(across, label, get, set) {
  const bar = h("div", {class: "tw-divider " + (across ? "tw-across" : "tw-down"), role: "separator", tabIndex: 0, "aria-orientation": across ? "vertical" : "horizontal", "aria-label": label, "aria-valuemin": 10, "aria-valuemax": 90});
  const change = x => { set(clamp(x)); bar.setAttribute("aria-valuenow", Math.round(get() * 100)); };
  bar.addEventListener("pointerdown", ev => {
    if (ev.button) return;
    ev.preventDefault(); bar.setPointerCapture(ev.pointerId); bar.classList.add("tw-moving");
    const r = bar.parentElement.getBoundingClientRect(), move = e => change(across ? (e.clientX - r.left) / r.width : (e.clientY - r.top) / r.height);
    const stop = () => { bar.removeEventListener("pointermove", move); bar.classList.remove("tw-moving"); };
    bar.addEventListener("pointermove", move); bar.addEventListener("pointerup", stop, {once: true}); bar.addEventListener("pointercancel", stop, {once: true});
  });
  bar.addEventListener("dblclick", () => change(.5));
  bar.addEventListener("keydown", ev => { const d = {ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1}[ev.key]; if (d) { ev.preventDefault(); change(get() + d * (ev.shiftKey ? .1 : .02)); } else if (ev.key === "Home") { ev.preventDefault(); change(.5); } });
  bar.setAttribute("aria-valuenow", Math.round(get() * 100));
  return bar;
}

/** Tabs with panes. A pane is {box, title, focus(), close(), alive}. fresh(): a pane in which one chooses what to open. picked(pane): another one is used now. */
export function layout({fresh, picked, changed}) {
  const strip = h("div", {class: "tw-tabs scroll", role: "group", "aria-label": "Terminals"}), stage = h("div", {class: "tw-stage"}), box = h("div", {class: "tw-layout"}, strip, stage), tabs = [];
  let now = null, serial = 0;
  const leaves = n => n.pane ? [n] : [...leaves(n.a), ...leaves(n.b)], all = () => tabs.flatMap(t => leaves(t.root).map(l => l.pane));
  const tabOf = pane => tabs.find(t => leaves(t.root).some(l => l.pane === pane));
  function draw(n) {
    if (n.pane) return n.pane.box;
    const a = h("div", {class: "tw-half"}, draw(n.a)), b = h("div", {class: "tw-half"}, draw(n.b)), put = x => { n.ratio = x; a.style.flexGrow = x; b.style.flexGrow = 1 - x; };
    put(n.ratio);
    return h("div", {class: "tw-split " + (n.across ? "tw-row" : "tw-column")}, a, divider(n.across, "Move the border between two terminals", () => n.ratio, x => { put(x); changed(); }), b);
  }
  function show() {
    for (const t of tabs) { t.view.hidden = t !== now; t.view.replaceChildren(draw(t.root)); }
    header();
  }
  const nameOf = t => t.name || t.current.title() || "Terminal";
  function header() {
    strip.replaceChildren(...tabs.map(t => h("span", {class: "tw-tab" + (t === now ? " tw-on" : "")},
      h("button", {type: "button", class: "tw-name", "aria-pressed": String(t === now), title: "Double-click, or press F2, to give it another name", onclick: () => pick(t.current), ondblclick: () => rename(t), onkeydown: ev => { if (ev.key === "F2") { ev.preventDefault(); rename(t); } }}, h("i", {class: "tw-dot " + (leaves(t.root).some(l => l.pane.alive()) ? "tw-live" : ""), "aria-hidden": "true"}), h("span", null, nameOf(t)), leaves(t.root).length > 1 && h("span", {class: "dim small"}, String(leaves(t.root).length))),
      h("button", {type: "button", class: "tw-close", title: "Close " + nameOf(t), "aria-label": "Close " + nameOf(t), onclick: () => shut(t)}, icon("close", 14)))), tool("New tab", "plus", () => add(fresh())));
  }
  function rename(t) {
    const spot = strip.children[tabs.indexOf(t)], field = h("input", {value: nameOf(t), maxLength: 40, class: "tw-rename", "aria-label": "Name of the tab"});
    let done = false;
    const end = keep => { if (done) return; done = true; if (keep) t.name = field.value.trim(); header(); changed(); strip.children[tabs.indexOf(t)]?.firstChild.focus(); };
    field.addEventListener("keydown", ev => { ev.stopPropagation(); if (ev.key === "Enter") end(true); else if (ev.key === "Escape") end(false); });
    field.addEventListener("blur", () => end(true));
    spot.replaceChildren(field); field.focus(); field.select();
  }
  function pick(pane, focus = true) {
    const t = tabOf(pane);
    if (!t) return;
    const other = now !== t;
    now = t; t.current = pane;
    for (const p of all()) p.box.classList.toggle("tw-current", p === pane);
    if (other) show(); else header();
    picked(pane);
    if (focus) pane.focus();
  }
  function add(pane, name = "", focus = true) {
    const t = {id: ++serial, name, root: {pane}, current: pane, view: h("div", {class: "tw-view"})};
    tabs.push(t); stage.append(t.view); now = null; pick(pane, focus); changed();
    return pane;
  }
  function split(pane, across, other = fresh()) {
    const t = tabOf(pane), leaf = leaves(t.root).find(l => l.pane === pane);
    Object.assign(leaf, {pane: undefined, across, ratio: .5, a: {pane}, b: {pane: other}}); delete leaf.pane;
    show(); pick(other); changed();
    return other;
  }
  function swap(pane, other) {                           // the chooser becomes what was chosen
    const t = tabOf(pane), leaf = leaves(t.root).find(l => l.pane === pane);
    leaf.pane = other; if (t.current === pane) t.current = other;
    show(); pick(other); changed();
  }
  function remove(pane) {
    const t = tabOf(pane);
    if (!t) return;
    pane.close();
    if (t.root.pane) { tabs.splice(tabs.indexOf(t), 1); t.view.remove(); if (now === t) now = null; }
    else {
      const parent = (function find(n) { return n.pane ? null : n.a.pane === pane || n.b.pane === pane ? n : find(n.a) || find(n.b); })(t.root), rest = parent.a.pane === pane ? parent.b : parent.a;
      for (const k of Object.keys(parent)) delete parent[k];
      Object.assign(parent, rest);
      if (t.current === pane) t.current = leaves(t.root)[0].pane;
    }
    if (!tabs.length) return void add(fresh());
    if (!now) pick((tabs[tabs.length - 1]).current); else { show(); pick(now.current); }
    changed();
  }
  const shut = t => { for (const l of leaves(t.root)) remove(l.pane); };
  return {box, add, split, swap, remove, pick, all, header, current: () => now && now.current, tabs: () => tabs, size: () => tabs.length,
    /** What to remember, and how to make it again. */
    keep: f => tabs.map(t => ({name: t.name, on: t === now, tree: (function walk(n) { return n.pane ? {leaf: f(n.pane), on: n.pane === t.current} : {across: n.across, ratio: n.ratio, a: walk(n.a), b: walk(n.b)}; })(t.root)})),
    restore(saved, f) {
      for (const s of saved) {
        let current = null;
        const root = (function walk(n) { if (n.leaf !== undefined) { const pane = f(n.leaf); if (pane && (n.on || !current)) current = pane; return pane && {pane}; } const a = walk(n.a), b = walk(n.b); return a && b ? {across: n.across, ratio: clamp(n.ratio), a, b} : a || b; })(s.tree);
        if (!root) continue;
        const t = {id: ++serial, name: s.name, root, current, view: h("div", {class: "tw-view"})};
        tabs.push(t); stage.append(t.view); if (s.on || !now) now = t;
      }
      if (now) { const pane = now.current; now = null; pick(pane, false); }
    }};
}
export const small = (text, name, onclick, props = {}) => button(text, name, onclick, {...props, class: "tw-small " + (props.class || "")});
