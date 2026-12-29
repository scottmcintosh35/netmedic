// Draws the network map as SVG: zooming, moving, dragging, the keyboard, and saving it as a picture. map.js decides what is on it.
import {bits, h, s} from "/api.js";
import {shape} from "/icons.js";
import {NODE, arrange, bounds, fit} from "/maplayout.js";
import {LOTS, covers, crosses, crowd, frame, hit, within} from "/mapmany.js";

export const PICTURE = {internet: "internet", firewall: "firewall", router: "router", core: "switch", switch: "switch", access_point: "wifi", server: "server", vm: "cube", hypervisor: "app", container: "app", cluster: "server", storage: "archive", backup: "history", workstation: "browser", printer: "printer", phone: "phone", ups: "battery", camera: "camera", site: "destination", other: "cube"};
const LINE = {verified: null, defined: "14 5", inferred: "6 6", unknown: "1.5 7"}, LEAST = .08, MOST = 3;
/** A name on at most two lines of the box. */
function split(text, most = 16) {
  const words = text.split(/\s+/), out = [""];
  for (let w of words) { while (w.length > most) { if (out.at(-1)) out.push(""); out[out.length - 1] = w.slice(0, most); w = w.slice(most); out.push(""); } const now = out.at(-1); if (!now || now.length + 1 + w.length <= most) out[out.length - 1] = now ? now + " " + w : w; else out.push(w); }
  const rows = out.filter(Boolean); return rows.length > 2 ? [rows[0], rows[1].slice(0, most - 1) + "…"] : rows;
}
/** A line around corners, which are a little round. */
function corners(points) {
  const p = points.filter((q, i) => !i || q[0] !== points[i - 1][0] || q[1] !== points[i - 1][1]); let d = `M${p[0]}`;
  for (let i = 1; i < p.length; i++) {
    const [x, y] = p[i], next = p[i + 1], [px, py] = p[i - 1]; if (!next) { d += `L${x} ${y}`; break; }
    const r = Math.min(9, Math.hypot(x - px, y - py) / 2, Math.hypot(next[0] - x, next[1] - y) / 2), unit = (qx, qy) => { const n = Math.hypot(qx - x, qy - y) || 1; return `${x + (qx - x) / n * r} ${y + (qy - y) / n * r}`; };
    d += `L${unit(px, py)}Q${x} ${y} ${unit(...next)}`;
  }
  return d;
}
const mark = (status, x, y, size = 20) => { const g = s("g", {class: "mark s-" + status, transform: `translate(${x} ${y})`}); g.append(s("circle", {r: size / 2 + 1.5, class: "ground"})); const i = shape(status); i.setAttribute("transform", `translate(${-size / 2} ${-size / 2}) scale(${size / 24})`); i.setAttribute("class", "glyph"); g.append(i); return g; };

/**
 * box: the element it is drawn into. chosen(what): something was selected ({node}, {link}, {group} or null). moved(places): somebody has dragged something. fold(key): a group was opened or closed.
 */
export function mapView(box, {chosen, moved, fold}) {
  const lines = s("g", {class: "lines"}), areas = s("g", {class: "areas"}), heads = s("g", {class: "heads"}), things = s("g", {class: "things"}), all = crowd(mark), view = s("g", {class: "view"}, areas, all.g, lines, heads, things), hint = h("p", {class: "maphint", hidden: true});
  const svg = s("svg", {class: "mapsvg", role: "group", "aria-label": "Network map. Use the arrow keys to go from one device to the next, and Enter to select it.", tabindex: "0"}, view);
  box.replaceChildren(svg, hint);
  let k = 1, ox = 0, oy = 0, plan = {at: new Map(), boxes: [], links: [], ways: new Map()}, show = {}, picked = null, still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const nodes = new Map(), links = new Map(), groups = new Map();
  let every = [], part = null, whole = false, due = 0, least = LEAST, stamp = {};          // every: all that is on the map; part: what of it is drawn, if it is too much for drawing all of it
  const many = () => every.length > LOTS && !whole;
  const place = () => { view.setAttribute("transform", `translate(${ox} ${oy}) scale(${k})`); svg.classList.toggle("far", k < .36); if (many() && !due) due = requestAnimationFrame(() => { due = 0; look(); }); };
  const size = () => { const r = svg.getBoundingClientRect(); return {w: r.width || 1, h: r.height || 1, x: r.left, y: r.top}; };
  const spot = id => { const p = plan.at.get(id); if (p) return p; const b = id.startsWith("group:") && plan.boxes.find(b => "group:" + b.key === id); return b ? {x: b.x + b.w / 2, y: b.y + b.h / 2, w: b.w, h: b.h} : null; };

  /** The way of a line and the place for its words, worked out without asking the browser: it would have to lay out the page again for each line. */
  function wire(l) {
    const a = spot(l.from), b = spot(l.to), way = [l.from, l.to].map((x, i, both) => { const w = plan.ways.get(x); return w && w.to === both[1 - i] ? w : null; }).find(Boolean), half = (d, x1, y1, x2, y2) => ({d, x: (x1 + x2) / 2, y: (y1 + y2) / 2}); if (!a || !b) return {d: "", x: 0, y: 0};
    if (way) { const [x, y] = way.points.at(-1), [px, py] = way.points.at(-2), n = Math.hypot(x - px, y - py) || 1, back = Math.min(n / 2, 13) / n; return {d: corners(way.points), x: x + (px - x) * back, y: y + (py - y) * back}; }
    const [p, q] = a.y <= b.y ? [a, b] : [b, a], ph = (p.h || NODE.h) / 2, qh = (q.h || NODE.h) / 2, gap = q.y - qh - (p.y + ph);
    if (gap > 8) { const y1 = p.y + ph, y2 = q.y - qh, bend = Math.min(60, gap / 2); return half(`M${p.x} ${y1}C${p.x} ${y1 + bend} ${q.x} ${y2 - bend} ${q.x} ${y2}`, p.x, y1, q.x, y2); }
    const [u, v] = a.x <= b.x ? [a, b] : [b, a], x1 = u.x + (u.w || NODE.w) / 2, x2 = v.x - (v.w || NODE.w) / 2;
    return x2 > x1 ? half(`M${x1} ${u.y}L${x2} ${v.y}`, x1, u.y, x2, v.y) : half(`M${a.x} ${a.y}L${b.x} ${b.y}`, a.x, a.y, b.x, b.y);
  }
  function words(l) {
    if (l.all.length > 1) return l.all.length + " connections";
    if (show.words === "speed") return l.speed ? bits(l.speed) : ""; if (show.words !== "traffic" || l.input === null || l.input === undefined && l.output === undefined) return "";
    return l.used === null || l.used === undefined ? bits(Math.max(l.input || 0, l.output || 0)) : (l.used < 1 ? "under 1" : Math.round(l.used)) + "% used";
  }
  function dressLink(e, l) {
    const {d, x, y} = wire(l), bad = l.health === "problem" || l.health === "attention", text = words(l);
    e.g.setAttribute("class", `link b-${l.basis} s-${l.health}`); e.l = l;
    for (const p of e.paths) p.setAttribute("d", d);
    e.more.replaceChildren(...[bad ? mark(l.health, x, y) : null, text ? s("g", {class: "words", transform: `translate(${x} ${y + (bad ? 24 : 0)})`}, s("rect", {x: -(text.length * 3.6 + 7), y: -10, width: text.length * 7.2 + 14, height: 20, rx: 6}), s("text", {y: 4, "text-anchor": "middle"}, text)) : null].filter(Boolean));
  }
  function drawLink(l) {
    const paths = [s("path", {class: "hold"}), s("path", {class: "line", "stroke-dasharray": LINE[l.basis]})], more = s("g"), g = s("g", null, ...paths, more), e = {g, paths, more, l};
    g.addEventListener("click", ev => { ev.stopPropagation(); pick({link: e.l}); }); return e;
  }
  function dressNode(e, n) {
    const p = plan.at.get(n.id), text = split(n.name);
    e.n = n; e.g.setAttribute("class", `node s-${n.status} k-${n.kind}${n.stranger ? " stranger" : ""}`); e.g.setAttribute("transform", `translate(${p.x} ${p.y})`); e.g.setAttribute("aria-label", `${n.name}, ${show.kinds[n.kind] || n.kind}. ${n.state}`);
    const sign = text.join("|") + n.kind + n.status; if (e.sign === sign) return; e.sign = sign;
    const pic = shape(PICTURE[n.kind] || "cube"); pic.setAttribute("transform", `translate(${-NODE.w / 2 + 12} -14) scale(1.17)`); pic.setAttribute("class", "pic");
    e.g.replaceChildren(s("title", null, n.name), s("rect", {class: "tile", x: -NODE.w / 2, y: -NODE.h / 2, width: NODE.w, height: NODE.h, rx: 11}), pic, ...text.map((t, i) => s("text", {class: "name", x: -NODE.w / 2 + 48, y: text.length > 1 ? -3 + i * 17 : 5}, t)), ...(n.status === "untested" ? [] : [mark(n.status, NODE.w / 2 - 5, -NODE.h / 2 + 5)]));
  }
  function dressGroup(e, b) {
    e.b = b; for (const g of [e.g, e.top]) g.setAttribute("class", "area" + (b.closed ? " closed s-" + b.status : "")); if (!e.top.isConnected) heads.append(e.top); const r = e.rect; for (const [a, v] of [["x", b.x], ["y", b.y], ["width", b.w], ["height", b.h]]) r.setAttribute(a, v);
    e.head.setAttribute("transform", `translate(${b.x} ${b.y})`); e.head.setAttribute("aria-expanded", !b.closed); e.head.setAttribute("aria-label", `${b.name}, ${b.nodes.length} devices. ${b.closed ? "Folded" : "Open"}. Enter ${b.closed ? "opens" : "folds"} it.`);
    const fold = shape(b.closed ? "arrow" : "down"); fold.setAttribute("transform", "translate(12 11) scale(.9)"); fold.setAttribute("class", "pic");
    const most = Math.max(6, Math.floor((b.w - 90) / 8.6)), name = b.name.length > most ? b.name.slice(0, most - 1) + "…" : b.name;
    e.head.replaceChildren(s("title", null, b.name), s("rect", {class: "hold", width: b.w, height: 44, rx: 12}), fold, s("text", {class: "name", x: 40, y: 27}, name), s("text", {class: "count", x: b.w - 16, y: 27, "text-anchor": "end"}, b.nodes.length),
      ...(b.closed ? [s("text", {class: "said", x: 40, y: 58}, b.words)] : []), ...(b.closed && b.status !== "untested" ? [mark(b.status, b.w - 5, 5)] : []));
  }
  /** Bring what is drawn in line with "plan"; what is there already stays. */
  function sync(map, layer, list, key, make, dress, only) {
    const old = new Set(map.keys());
    for (const x of list) { const id = key(x); let e = map.get(id); const there = !!e; if (!e) { e = make(x); map.set(id, e); layer.append(e.g); } old.delete(id); if (!there || !only) dress(e, x); }
    for (const id of old) { const e = map.get(id); e.g.remove(); if (e.top) e.top.remove(); map.delete(id); }
  }
  function makeNode(n) { const g = s("g", {tabindex: "-1", role: "button"}); return drag({g, key: n.id}, () => pick({node: n.id})); }
  function makeGroup() { const rect = s("rect", {class: "field", rx: 14}), head = s("g", {class: "head", tabindex: "-1", role: "button"}), e = {g: s("g", null, rect), top: s("g", null, head), rect, head}; return drag(e, () => fold(e.b.key), head); }

  /** nodes, links: what is to be seen. opts: {group, closed, saved, words, kinds}. */
  function draw(list, wires, opts) {
    const r = size(); show = opts; plan = arrange(list, wires, {...opts, ratio: Math.min(3, Math.max(.6, r.w / r.h))});
    for (const b of plan.boxes) if (b.closed) { const bad = b.nodes.filter(n => n.status === "problem").length; b.status = ["problem", "attention", "healthy"].find(x => b.nodes.some(n => n.status === x)) || "untested"; b.words = bad ? `${bad} with a problem` : b.status === "attention" ? "Something needs attention" : b.status === "healthy" ? "No problem" : "Not measured"; }
    paint(list);
  }
  function paint(list) {
    if (list) every = list.filter(n => plan.at.has(n.id)); stamp = {}; part = null;
    sync(groups, areas, plan.boxes, b => b.key, makeGroup, dressGroup); if (many()) look(); else { all.clear(); hint.hidden = true; fill(every, plan.links); }
  }
  /** Too much for drawing all of it: with details only what is in the window and a little around it, or everything from far away. */
  function look() {
    const r = size(), now = frame(r, k, ox, oy); if (!many()) return;
    if (part && !part.far && covers(part, now) && (now.right - now.x) * 5 > part.right - part.x) return;
    const keep = new Set([picked && picked.node, ...[...nodes].filter(([, e]) => e.g === document.activeElement || e.g.classList.contains("held")).map(([id]) => id)]), again = !!part, far = within(every, plan.at, now).length > LOTS;
    let f = frame(r, k, ox, oy, .4); if (!far && within(every, plan.at, f).length > LOTS * 1.5) f = now;
    part = {...f, far}; hint.hidden = !far; if (far) hint.textContent = `${every.length.toLocaleString()} devices. Zoom in or select one to see the names.`;
    if (far) all.draw(every, plan.at, plan.links, wire, lit, k, stamp); else all.clear();
    fill(every.filter(n => keep.has(n.id) || !far && within([n], plan.at, f).length), far ? [] : plan.links.filter(l => crosses(spot(l.from), spot(l.to), f)), again);
  }
  function fill(seen, wires, only) {
    sync(links, lines, wires, l => l.from + "|" + l.to, drawLink, (e, l) => { e.paths[1].toggleAttribute("stroke-dasharray", !!LINE[l.basis]); if (LINE[l.basis]) e.paths[1].setAttribute("stroke-dasharray", LINE[l.basis]); dressLink(e, l); }, only); sync(nodes, things, seen, n => n.id, makeNode, dressNode, only);
    light(); const first = things.querySelector('[tabindex="0"]') || things.firstElementChild; if (first) first.setAttribute("tabindex", "0"); for (const e of groups.values()) e.head.setAttribute("tabindex", "0");
  }

  // --- selecting ------------------------------------------------------------------------------------------------------------------
  let lit = null, source = null;                   // what an incident touches, and what is probably behind it
  function light() {
    const near = new Set();
    if (picked && picked.node) for (const e of links.values()) if (e.l.from === picked.node || e.l.to === picked.node) { near.add(e.l.from); near.add(e.l.to); }
    for (const [id, e] of nodes) { const on = !!picked && picked.node === id; e.g.classList.toggle("picked", on); e.g.classList.toggle("dim", !!lit && !lit.has(id)); e.g.classList.toggle("source", source === id); e.g.setAttribute("aria-pressed", on); }
    for (const e of links.values()) { const x = e.l; e.g.classList.toggle("picked", !!picked && (picked.link ? x.from === picked.link.from && x.to === picked.link.to : x.from === picked.node || x.to === picked.node)); e.g.classList.toggle("dim", !!lit && !(lit.has(x.from) && lit.has(x.to))); e.g.classList.toggle("struck", !!source && lit.has(x.from) && lit.has(x.to)); }
    for (const e of groups.values()) for (const g of [e.g, e.top]) g.classList.toggle("dim", !!lit && !e.b.nodes.some(n => lit.has(n.id)));
  }
  function pick(what, quiet) { picked = what; light(); if (!quiet) chosen(what); }
  svg.addEventListener("click", ev => {
    if (slid) return; const r = size(), id = part && part.far && !ev.target.closest(".node, .link, .head") ? hit(every, plan.at, (ev.clientX - r.x - ox) / k, (ev.clientY - r.y - oy) / k, 12 / k) : null;
    if (id) { pick({node: id}); goTo(id); } else if (ev.target === svg) pick(null);
  });

  // --- zooming and moving -----------------------------------------------------------------------------------------------------------
  function zoom(f, x, y) { const r = size(); x = x ?? r.w / 2; y = y ?? r.h / 2; const n = Math.min(MOST, Math.max(least, k * f)); ox = x - (x - ox) * n / k; oy = y - (y - oy) * n / k; k = n; place(); }
  function fitAll() { const b = bounds(plan), r = size(), left = r.w > 600 ? 70 : 20, room = r.h - (every.length > LOTS ? 60 : 0), n = Math.min(1.25, (r.w - left - 20) / b.w, (room - 40) / b.h); least = Math.min(LEAST, n); k = n; ox = Math.max(left, (r.w - b.w * k) / 2) - b.x * k; oy = Math.max(20, (room - b.h * k) / 2) - b.y * k; place(); }
  function goTo(id, near = .8) { const p = spot(id), r = size(); if (!p) return; k = Math.max(k, near); ox = r.w / 2 - p.x * k; oy = r.h / 2 - p.y * k; if (!still) { view.classList.add("glide"); setTimeout(() => view.classList.remove("glide"), 350); } place(); }
  function reveal(id) { const p = spot(id), r = size(); if (!p) return; const x = p.x * k + ox, y = p.y * k + oy, m = 70; if (x < m || y < m || x > r.w - m || y > r.h - m) goTo(id, k); }
  svg.addEventListener("wheel", ev => { ev.preventDefault(); const r = size(); zoom(Math.exp(-ev.deltaY * (ev.deltaMode ? .05 : .0016)), ev.clientX - r.x, ev.clientY - r.y); }, {passive: false});
  const fingers = new Map(); let slid = false, grab = null;
  svg.addEventListener("pointerdown", ev => { if (ev.button) return; fingers.set(ev.pointerId, [ev.clientX, ev.clientY]); slid = false; if (fingers.size === 1 && !ev.target.closest(".node, .head")) grab = [ev.clientX, ev.clientY, ox, oy]; if (fingers.size === 2) { grab = null; if (held) held.stop(); } });
  addEventListener("pointermove", move); addEventListener("pointerup", lift); addEventListener("pointercancel", lift);
  function move(ev) {
    if (!fingers.has(ev.pointerId)) return; const before = [...fingers.values()].map(p => [...p]); fingers.set(ev.pointerId, [ev.clientX, ev.clientY]); const now = [...fingers.values()];
    if (now.length === 2) { const d = p => Math.hypot(p[0][0] - p[1][0], p[0][1] - p[1][1]) || 1, r = size(), x = (now[0][0] + now[1][0]) / 2, y = (now[0][1] + now[1][1]) / 2; ox += x - (before[0][0] + before[1][0]) / 2; oy += y - (before[0][1] + before[1][1]) / 2; zoom(d(now) / d(before), x - r.x, y - r.y); slid = true; }
    else if (held) held.move(ev); else if (grab) { const dx = ev.clientX - grab[0], dy = ev.clientY - grab[1]; if (!slid && Math.hypot(dx, dy) < 5) return; slid = true; svg.classList.add("sliding"); ox = grab[2] + dx; oy = grab[3] + dy; place(); }
  }
  function lift(ev) { if (!fingers.delete(ev.pointerId)) return; svg.classList.remove("sliding"); grab = null; if (held) held.end(); }

  // --- dragging a device or a whole group ---------------------------------------------------------------------------------------------
  let held = null;
  const step = v => Math.round(v / 4) * 4;
  /** Move by (dx, dy). Returns what has to be remembered: {id: [x, y]}. */
  function shift(e, start, dx, dy) {
    const out = {};
    const free = id => { plan.ways.delete(id); for (const [k, w] of plan.ways) if (w.to === id) plan.ways.delete(k); };
    if (!e.b) { const p = {x: step(start.x + dx), y: step(start.y + dy)}; plan.at.set(e.key, p); out[e.key] = [p.x, p.y]; free(e.key); }
    else if (e.b.closed) { e.b.x = step(start.x + dx); e.b.y = step(start.y + dy); out["group:" + e.b.key] = [e.b.x, e.b.y]; }
    else for (const [id, p] of start.all) { const q = {x: step(p.x + dx), y: step(p.y + dy)}; plan.at.set(id, q); out[id] = [q.x, q.y]; free(id); }
    for (const b of plan.boxes) if (!b.closed) fit(b, plan.at);
    paint(); return out;
  }
  const origin = e => e.b ? {x: e.b.x, y: e.b.y, all: e.b.closed ? [] : e.b.nodes.map(n => [n.id, plan.at.get(n.id)])} : plan.at.get(e.key);
  function drag(e, click, grip = e.g) {
    let done = false;
    grip.addEventListener("pointerdown", ev => {
      if (ev.button || fingers.size) return; const x = ev.clientX, y = ev.clientY, start = origin(e); let out = null; done = false;
      held = {move: m => { const dx = m.clientX - x, dy = m.clientY - y; if (!out && Math.hypot(dx, dy) < 6) return; done = true; e.g.classList.add("held"); out = shift(e, start, dx / k, dy / k); },
        end: () => { held = null; e.g.classList.remove("held"); if (out) moved(out); }, stop: () => { held = null; e.g.classList.remove("held"); if (out) shift(e, start, 0, 0); }};
    });
    grip.addEventListener("click", ev => { ev.stopPropagation(); if (done) { done = false; return; } click(); });
    grip.addEventListener("keydown", ev => {
      const by = {ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1]}[ev.key];
      if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); click(); } else if (by && ev.shiftKey) { ev.preventDefault(); ev.stopPropagation(); moved(shift(e, origin(e), by[0] * 24, by[1] * 24)); }
      else if (by && !e.b) { ev.preventDefault(); ev.stopPropagation(); toward(e.key, by); }
    });
    return e;
  }
  /** The next device in this direction. */
  function toward(from, [dx, dy]) {
    const p = from ? plan.at.get(from) : null; let best = null, far = Infinity;
    for (const [id, q] of plan.at) { if (id === from) continue; const x = p ? q.x - p.x : q.x, y = p ? q.y - p.y : q.y, along = x * dx + y * dy, off = Math.abs(x * dy) + Math.abs(y * dx); if (p && along <= 4) continue; const d = p ? along + off * 2.2 : q.y * 10 + q.x; if (d < far) { far = d; best = id; } }
    if (best) focus(best);
  }
  function focus(id) {
    if (!plan.at.has(id)) return; if (many() && !nodes.has(id)) { goTo(id, .6); look(); } const e = nodes.get(id); if (!e) return; for (const x of things.querySelectorAll('[tabindex="0"]')) x.setAttribute("tabindex", "-1"); e.g.setAttribute("tabindex", "0"); reveal(id); e.g.focus({preventScroll: true});
  }
  svg.addEventListener("keydown", ev => {
    const by = {ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1]}[ev.key];
    if (ev.key === "+" || ev.key === "=") zoom(1.25); else if (ev.key === "-") zoom(.8); else if (ev.key === "0") fitAll(); else if (ev.key === "Escape") pick(null); else if (by && ev.target === svg) toward(null, by); else return; ev.preventDefault();
  });

  // --- as a file ------------------------------------------------------------------------------------------------------------------------
  const KEEP = ["fill", "stroke", "stroke-width", "stroke-linecap", "stroke-linejoin", "stroke-dasharray", "opacity", "font-family", "font-size", "font-weight", "paint-order"];
  /** A copy that needs no style sheet, with only what can be seen, and a line that says what it is. */
  function file(title) {
    const b = bounds(plan), m = 30, copy = view.cloneNode(true), from = view.querySelectorAll("*"), to = copy.querySelectorAll("*"), ground = getComputedStyle(svg).backgroundColor, ink = getComputedStyle(svg).color, font = getComputedStyle(svg).fontFamily, w = b.w + 2 * m, high = b.h + 2 * m + 40;
    from.forEach((e, i) => { const c = to[i]; if (e.classList.contains("hold")) { c.dataset.gone = "1"; return; } if (/^(path|rect|circle|text)$/.test(e.tagName)) { const y = getComputedStyle(e); for (const p of KEEP) { const v = y.getPropertyValue(p); if (v && v !== "none" || p === "fill" || p === "stroke") c.setAttribute(p, v); } } });
    for (const c of copy.querySelectorAll("[data-gone]")) c.remove();
    for (const c of copy.querySelectorAll("*")) for (const a of ["class", "tabindex", "role", "aria-label", "aria-pressed", "aria-expanded"]) c.removeAttribute(a);
    copy.removeAttribute("class"); copy.setAttribute("transform", `translate(${m - b.x} ${m + 40 - b.y})`);
    const out = s("svg", {xmlns: "http://www.w3.org/2000/svg", viewBox: `0 0 ${Math.ceil(w)} ${Math.ceil(high)}`, width: Math.ceil(w), height: Math.ceil(high)}, s("title", null, title), s("rect", {width: "100%", height: "100%", fill: ground}), s("text", {x: m, y: 36, "font-size": 18, "font-weight": 600, "font-family": font, fill: ink}, title), copy);
    return {out, w, h: high};
  }
  const save = (blob, name) => { const a = h("a", {href: URL.createObjectURL(blob), download: name}); document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 10000); };
  /** For a picture and for paper everything has to be there, also what is outside of the window. */
  function complete(on) { if (every.length <= LOTS || whole === on) return; whole = on; paint(); }
  const copied = title => { complete(true); try { return file(title); } finally { complete(false); } };
  function asSvg(title, name) { save(new Blob([new XMLSerializer().serializeToString(copied(title).out)], {type: "image/svg+xml"}), name + ".svg"); }
  /** The page may not load pictures from anywhere, not even from itself as data. So the shapes are drawn one by one. */
  async function asPng(title, name) {
    const {out, w, h: high} = copied(title), f = Math.min(2, 12000 / w, 12000 / high), holder = h("div", {class: "offscreen", "aria-hidden": "true"}); out.style.position = "absolute"; holder.append(out); document.body.append(holder);
    try {
      const c = h("canvas"); c.width = Math.ceil(w * f); c.height = Math.ceil(high * f); const x = c.getContext("2d"), back = out.getScreenCTM().inverse();
      for (const e of out.querySelectorAll("rect, path, circle, text")) {
        const m = back.multiply(e.getScreenCTM()), n = a => Number(e.getAttribute(a) || 0), fill = e.getAttribute("fill"), stroke = e.getAttribute("stroke"), dash = e.getAttribute("stroke-dasharray");
        x.setTransform(m.a * f, m.b * f, m.c * f, m.d * f, m.e * f, m.f * f); x.globalAlpha = Number(e.getAttribute("opacity") ?? 1); x.lineWidth = parseFloat(e.getAttribute("stroke-width")) || 1; x.lineCap = e.getAttribute("stroke-linecap") || "butt"; x.lineJoin = e.getAttribute("stroke-linejoin") || "miter"; x.setLineDash(dash && dash !== "none" ? dash.split(/[ ,]+/).map(parseFloat) : []);
        if (e.tagName === "text") { x.font = `${e.getAttribute("font-weight") || 400} ${parseFloat(e.getAttribute("font-size")) || 14}px ${e.getAttribute("font-family") || "sans-serif"}`; x.textAlign = {middle: "center", end: "right"}[e.getAttribute("text-anchor")] || "left"; if (stroke && stroke !== "none") { x.lineJoin = "round"; x.strokeStyle = stroke; x.strokeText(e.textContent, n("x"), n("y")); } x.fillStyle = fill; x.fillText(e.textContent, n("x"), n("y")); continue; }
        const p = e.tagName === "path" ? new Path2D(e.getAttribute("d") || "") : new Path2D(); if (e.tagName === "circle") p.arc(n("cx"), n("cy"), n("r"), 0, 7); if (e.tagName === "rect") { const wide = e.getAttribute("width") === "100%" ? w : n("width"), tall = e.getAttribute("height") === "100%" ? high : n("height"); p.roundRect(n("x"), n("y"), wide, tall, n("rx")); }
        if (fill && fill !== "none") { x.fillStyle = fill; x.fill(p); } if (stroke && stroke !== "none") { x.strokeStyle = stroke; x.stroke(p); }
      }
      save(await new Promise((r, no) => c.toBlob(b => b ? r(b) : no(new Error("This map is too large for a picture. Save it as SVG.")), "image/png")), name + ".png");
    } finally { holder.remove(); }
  }
  place();
  return {svg, draw, zoom, fit: fitAll, goTo, focus, asSvg, asPng, select: what => pick(what, true), highlight: (set, from) => { lit = set; source = from || null; stamp = {}; if (many()) { part = null; look(); } else light(); }, print: () => { complete(true); const b = bounds(plan), keep = [k, ox, oy]; svg.setAttribute("viewBox", `${b.x - 20} ${b.y - 20} ${b.w + 40} ${b.h + 40}`); k = 1; ox = oy = 0; place(); return () => { svg.removeAttribute("viewBox"); [k, ox, oy] = keep; complete(false); place(); }; },
    end: () => { cancelAnimationFrame(due); removeEventListener("pointermove", move); removeEventListener("pointerup", lift); removeEventListener("pointercancel", lift); }};
}
