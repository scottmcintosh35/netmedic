// Changing a dashboard: adding, removing, moving and sizing widgets, with a pointer or only with the keyboard.
import {api, button, choose, errorLine, h, input, plural, say, state} from "/api.js";
import {boardGrid} from "/boardgrid.js";
import {dialog, filterChoices, filterField, kindsOf, listing} from "/boards.js";
import {icon} from "/icons.js";

const plain = w => ({id: w.id, kind: w.kind, title: w.title, w: w.w, h: w.h, filter: w.filter, options: w.options});
export function editBoard(main, b, d) {
  const kinds = kindsOf(d), {widths, heights, most} = d.catalog, error = errorLine();
  let list = b.data.widgets.map(w => structuredClone(w)), version = b.version, past = [], saved = "", next = 1 + Math.max(0, ...list.map(w => Number(w.id.slice(1))));
  const [name, nameField] = input("board-name", "Name", b.name, null, {maxLength: 60, required: true}), [every, everyField] = choose("board-every", "Refresh", d.every, b.data.refresh);
  every.value = b.data.refresh;
  const now = () => JSON.stringify([name.value.trim(), list.map(plain), Number(every.value)]), changed = () => now() !== saved;
  const undo = button("Undo", "back", () => { const x = past.pop(); if (x) { list = JSON.parse(x); draw(); say("Undone"); } }, {disabled: true}), save = button("Save", null, store, {class: "primary"});
  const place = h("p", {class: "dim small", id: "board-how"}, "Drag a widget by its handle, or focus the handle and use the arrow keys. Hold Shift with the arrow keys to change the size."), none = h("p", {class: "panel dim", hidden: true}, "Nothing here yet. Add the first widget.");
  const label = w => w.title || (kinds[w.kind] ? kinds[w.kind].label : w.kind), find = w => list.findIndex(x => x.id === w.id), keep = () => { past.push(JSON.stringify(list)); if (past.length > 60) past.shift(); };
  const grid = boardGrid({widgets: list, kinds, filter: b.data.filter, ask: body => api("/api/widgets", {body}), extra: tools, told: x => { if (x.error) error.textContent = x.error.message; }});
  grid.box.classList.add("editing");

  function draw(load) { grid.set(list); undo.disabled = !past.length; none.hidden = !!list.length; add.disabled = list.length >= most; for (const c of grid.cards.values()) { const t = c.tools.querySelector(".sizetext"); if (t) t.textContent = sizeText(c.w); } if (load) grid.load(); }
  const sizeText = w => `${w.w} × ${w.h}`;
  const where = w => `${label(w)}: place ${find(w) + 1} of ${list.length}`;
  function move(w, by) { const i = find(w), to = Math.max(0, Math.min(list.length - 1, i + by)); if (to === i) return say(by < 0 ? "It is the first one" : "It is the last one"); keep(); const [x] = list.splice(i, 1); list.splice(to, 0, x); draw(); say(where(w)); }
  function size(w, dw, dh) {
    const i = find(w), x = list[i], a = widths[Math.max(0, Math.min(widths.length - 1, widths.indexOf(x.w) + dw))], c = heights[Math.max(0, Math.min(heights.length - 1, heights.indexOf(x.h) + dh))];
    if (a === x.w && c === x.h) return say(dw + dh < 0 ? "It is as small as it can be" : "It is as large as it can be");
    keep(); list[i] = {...x, w: a, h: c}; draw(); say(`${label(x)}: ${a} of 12 columns wide, ${c} rows high`);
  }
  function remove(w) { const i = find(w); keep(); list.splice(i, 1); draw(); say(label(w) + " removed. Undo brings it back."); const to = list[Math.min(i, list.length - 1)]; (to ? grid.cards.get(to.id).tools.querySelector(".grip") : add).focus(); }
  function twice(w) { const i = find(w), x = {...structuredClone(list[i]), id: "w" + next++}; keep(); list.splice(i + 1, 0, x); draw(true); say("Copied"); }

  function tools(w0) {
    const w = () => list[find(w0)] || w0, name = () => label(w());
    const grip = h("button", {type: "button", class: "quiet square grip", title: "Move: drag it, or use the arrow keys", "aria-label": `Move ${name()}. Arrow keys move it, Shift and arrow keys change its size.`, onkeydown: ev => {
      const by = {ArrowLeft: [-1, 0], ArrowUp: [-1, 0], ArrowRight: [1, 0], ArrowDown: [1, 0]}[ev.key]; if (ev.key === "Delete") { ev.preventDefault(); return remove(w()); } if (!by) return;
      ev.preventDefault(); if (ev.shiftKey) size(w(), ev.key === "ArrowRight" ? 1 : ev.key === "ArrowLeft" ? -1 : 0, ev.key === "ArrowDown" ? 1 : ev.key === "ArrowUp" ? -1 : 0); else move(w(), by[0]);
    }, onpointerdown: ev => drag(ev, w())}, icon("grip", 18));
    const small = (pic, text, f) => h("button", {type: "button", class: "quiet square", title: text, "aria-label": `${text}: ${name()}`, onclick: f}, icon(pic, 17));
    const corner = h("span", {class: "corner", "aria-hidden": "true", title: "Change the size", onpointerdown: ev => stretch(ev, w())});
    queueMicrotask(() => { const c = grid.cards.get(w0.id); if (c && !c.box.querySelector(".corner")) c.box.append(corner); });
    return [small("back", "Move earlier", () => move(w(), -1)), small("arrow", "Move later", () => move(w(), 1)), small("minus", "Narrower", () => size(w(), -1, 0)), small("plus", "Wider", () => size(w(), 1, 0)), small("settings", "Settings", () => settings(w())), small("copy", "Copy", () => twice(w())), small("trash", "Remove", () => remove(w())), grip];
  }

  // --- with a pointer: the widget goes to where the pointer is, and the others make room -----------------------------
  function follow(ev, during, end) {
    if (ev.button) return; ev.preventDefault();
    // The window listens, not the handle: a handle that is moved to another place in the page loses the pointer.
    let x = ev.clientX, y = ev.clientY, going = true;
    const step = () => { if (!going) return; const edge = 70, top = 70; if (y < top + edge) scrollBy(0, -12); else if (y > innerHeight - edge) scrollBy(0, 12); during(x, y); requestAnimationFrame(step); };
    const mine = f => e => { if (e.pointerId === ev.pointerId) f(e); }, onmove = mine(e => { x = e.clientX; y = e.clientY; }), stop = ok => { going = false; removeEventListener("pointermove", onmove); removeEventListener("pointerup", up); removeEventListener("pointercancel", off); removeEventListener("keydown", esc, true); end(ok); };
    const up = mine(() => stop(true)), off = mine(() => stop(false)), esc = e => { if (e.key === "Escape") { e.preventDefault(); stop(false); } };
    addEventListener("pointermove", onmove); addEventListener("pointerup", up); addEventListener("pointercancel", off); addEventListener("keydown", esc, true);
    requestAnimationFrame(step);
  }
  function drag(ev, w) {
    const before = JSON.stringify(list), box = grid.cards.get(w.id).box; let last = "";
    box.classList.add("lifted");
    follow(ev, (x, y) => {
      const over = document.elementsFromPoint(x, y).map(e => e.closest && e.closest(".board > .card")).find(e => e && e !== box); if (!over) { last = ""; return; }
      const r = over.getBoundingClientRect(), after = r.width > grid.box.clientWidth * .7 ? y > r.top + r.height / 2 : x > r.left + r.width / 2, mark = over.dataset.id + after; if (mark === last) return; last = mark;
      const i = find(w), [one] = list.splice(i, 1), to = list.findIndex(q => q.id === over.dataset.id) + (after ? 1 : 0); list.splice(to, 0, one);
      if (to !== i) { (after ? over.after(box) : over.before(box)); }
    }, ok => { box.classList.remove("lifted"); const after = JSON.stringify(list); if (!ok) list = JSON.parse(before); else if (after !== before) past.push(before); draw(); if (ok && after !== before) say(where(w)); });
  }
  function stretch(ev, w) {
    const before = JSON.stringify(list), c = grid.cards.get(w.id), r = c.box.getBoundingClientRect(), style = getComputedStyle(grid.box), gap = parseFloat(style.columnGap), columns = style.gridTemplateColumns.split(" ").length, column = (grid.box.clientWidth + gap) / columns, row = parseFloat(style.gridAutoRows) + parseFloat(style.rowGap);
    const near = (all, v) => all.reduce((m, q) => Math.abs(q - v) < Math.abs(m - v) ? q : m);
    c.box.classList.add("lifted");
    follow(ev, (x, y) => {
      const a = columns === 12 ? near(widths, (x - r.left + gap) / column) : w.w, z = near(heights, (y - c.box.getBoundingClientRect().top + gap) / row), i = find(w); if (list[i].w === a && list[i].h === z) return;
      list[i] = {...list[i], w: a, h: z}; c.w = list[i]; c.box.dataset.w = a; c.box.dataset.h = z;
    }, ok => { c.box.classList.remove("lifted"); const after = JSON.stringify(list); if (!ok) list = JSON.parse(before); else if (after !== before) past.push(before); draw(); });
  }

  // --- settings of one widget ----------------------------------------------------------------------------------------------
  async function settings(w) {
    const about = kinds[w.kind] || {label: w.kind, text: "", filters: [], options: []}, bad = errorLine(); let lists;
    try { lists = await filterChoices(); } catch (e) { error.textContent = e.message; return; }
    const [title, titleField] = input("w-title", "Title", w.title, "Leave it empty for: " + about.label, {maxLength: 60, placeholder: about.label}), [wide, wideField] = choose("w-width", "Width", widths.map(x => [x, {3: "A quarter", 4: "A third", 6: "Half", 8: "Two thirds", 9: "Three quarters", 12: "Full width"}[x]]), w.w), [high, highField] = choose("w-height", "Height", heights.map(x => [x, x + " rows"]), w.h);
    wide.value = w.w; high.value = w.h;
    const filters = about.filters.map(k => filterField(k, w.filter[k], d.catalog, lists, "w-" + k, k === "range" || k === "severity" ? null : "As the dashboard")).filter(Boolean);
    const options = about.options.map(o => { const v = w.options[o.key] ?? o.default, [e, field] = o.kind === "text" ? input("w-o-" + o.key, o.label, v, null, {rows: 5, maxLength: 1000}) : choose("w-o-" + o.key, o.label, o.choices, v); if (o.kind !== "text") e.value = v; return {o, e, field}; });
    const box = dialog(about.label, h("form", {class: "stack", onsubmit: ev => {
      ev.preventDefault(); const filter = {}, chosen = {};
      for (const f of filters) { const v = f.value(); if (v !== undefined) filter[f.key] = v; } for (const k of Object.keys(w.filter)) if (!filters.some(f => f.key === k)) filter[k] = w.filter[k];
      for (const x of options) if (x.e.value !== x.o.default) chosen[x.o.key] = x.e.value;
      const after = {...w, title: title.value.trim(), w: Number(wide.value), h: Number(high.value), filter, options: chosen}; if (JSON.stringify(after) !== JSON.stringify(w)) { keep(); list[find(w)] = after; draw(true); } box.close();
    }}, h("p", {class: "dim"}, about.text), h("div", {class: "fields"}, titleField, options.map(x => x.field), wideField, highField), filters.length ? h("fieldset", null, h("legend", null, "Show only"), h("div", {class: "fields"}, filters.map(f => f.field))) : "", bad, h("div", {class: "row"}, h("button", {class: "primary"}, "Apply"), button("Cancel", null, () => box.close()))));
  }

  // --- adding ------------------------------------------------------------------------------------------------------------------
  const add = button("Add a widget", "plus", () => {
    const field = h("input", {type: "search", placeholder: "Find a widget", "aria-label": "Find a widget", autocomplete: "off", oninput: () => fill()}), rows = h("div", {class: "stack"}), count = h("p", {class: "dim small", role: "status"});
    const box = dialog("Add a widget", h("div", {class: "stack"}, field, count, rows), {class: "large"});
    let added = 0;
    const fill = () => {
      const words = field.value.trim().toLowerCase().split(/\s+/), fits = k => words.every(x => (k.label + " " + k.text + " " + k.section).toLowerCase().includes(x));
      rows.replaceChildren(...d.catalog.sections.map(sec => { const some = d.catalog.kinds.filter(k => k.section === sec && fits(k)); return some.length ? h("section", null, h("h3", null, sec), h("ul", {class: "kinds"}, some.map(k => h("li", null, icon(k.icon, 22), h("div", null, h("b", null, k.label), h("p", {class: "dim small"}, k.text)), h("button", {type: "button", "aria-label": "Add " + k.label, onclick: ev => { if (list.length >= most) { count.textContent = `A dashboard can have at most ${most} widgets.`; return; } keep(); list.push({id: "w" + next++, kind: k.id, title: "", w: k.size[0], h: k.size[1], filter: {}, options: {}}); draw(true); added++; count.textContent = `${plural(added, "widget")} added at the end of the dashboard.`; ev.currentTarget.textContent = "Added"; }}, "Add"))))) : null; }).filter(Boolean));
      if (!rows.childElementCount) rows.replaceChildren(h("p", {class: "dim"}, "No widget has these words."));
    };
    fill(); field.focus();
  });

  async function store() {
    error.textContent = ""; if (!name.value.trim()) { error.textContent = "Please give the dashboard a name."; name.focus(); return; }
    save.disabled = true;
    try { const x = await api("/api/boards/" + b.id, {body: {name: name.value.trim(), version, data: {widgets: list.map(plain), refresh: Number(every.value), filter: b.data.filter}}}); version = x.version; saved = now(); await listing(true); say("Saved"); location.hash = "#/boards/" + b.id; }
    catch (e) { save.disabled = false; error.replaceChildren(e.message, e.status === 409 ? h("button", {type: "button", onclick: () => location.reload()}, "Load it again") : ""); error.scrollIntoView({block: "center"}); }
  }
  const leave = ev => { if (changed()) { ev.preventDefault(); ev.returnValue = ""; } };
  const cancel = h("button", {type: "button", onclick: () => { if (changed() && !cancel.dataset.sure) { cancel.dataset.sure = "1"; cancel.textContent = "Throw the changes away?"; setTimeout(() => { delete cancel.dataset.sure; cancel.textContent = "Cancel"; }, 5000); return; } saved = now(); location.hash = "#/boards/" + b.id; }}, "Cancel");
  addEventListener("beforeunload", leave);
  main.append(h("h1", {class: "offscreen"}, "Change the dashboard " + b.name), h("div", {class: "editbar"}, h("div", {class: "row"}, nameField, everyField), h("div", {class: "row"}, add, undo, save, cancel)), place, b.shared ? h("p", {class: "hint"}, "This dashboard is shared: others see your changes as soon as you save them.") : "", error, none, grid.box);
  saved = now(); draw(true);
  const timer = setInterval(() => { if (!document.hidden) grid.load(); }, 60000);
  state.leave = () => { clearInterval(timer); removeEventListener("beforeunload", leave); grid.stop(); };
}
