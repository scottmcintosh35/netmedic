// Where the things on the network map are drawn. Only arithmetic: no page, no server, so that it can be tested alone.
export const NODE = {w: 166, h: 60}, CELL = {w: 186, h: 104}, HEAD = 46, PAD = 18;
const ORDER = {internet: 0, firewall: 1, router: 2, core: 3, switch: 4, hypervisor: 5, cluster: 4, container: 7, access_point: 5, storage: 6, server: 6, backup: 6, vm: 7, ups: 7, site: 8, other: 8, phone: 9, printer: 9, camera: 9, workstation: 10}, SURE = {verified: 0, defined: 1, inferred: 2, unknown: 3};
const byOrder = (a, b) => (ORDER[a.kind] ?? 8) - (ORDER[b.kind] ?? 8) || a.name.localeCompare(b.name) || (a.id < b.id ? -1 : 1);

/** Blocks {w, h, put(x, y, way)} side by side, in as many rows as look well. each(block, x, y, row): called when their places are known. */
function rows(blocks, gapX, gapY, ratio = 1.7, each = (b, x, y) => b.put(x, y)) {
  const area = blocks.reduce((n, b) => n + (b.w + gapX) * (b.h + gapY), 0), limit = Math.max(Math.sqrt(area * ratio), ...blocks.map(b => b.w));
  let x = 0, y = 0, high = 0, wide = 0, row = 0; const at = [];
  for (const b of blocks) {
    if (x && x + b.w > limit) { x = 0; y += high + gapY; high = 0; row++; }
    at.push([b, x, y, row]); x += b.w + gapX; wide = Math.max(wide, x - gapX); high = Math.max(high, b.h);
  }
  return {w: wide, h: y + high, put: (px, py, ...more) => { for (const [b, bx, by, r] of at) each(b, px + bx, py + by, r, px, ...more); }};
}
const one = (id, at) => ({id, w: NODE.w, h: NODE.h, put: (x, y) => at.set(id, {x: x + NODE.w / 2, y: y + NODE.h / 2})}), GAP = 30, BUS = 14;
/** Nodes and the lines between them, from the internet down to the devices. Writes the places into "at" and the way of a line, where it runs around others, into "ways". Returns [the block, the nodes without any line]. */
function tree(nodes, links, at, ways, ratio) {
  const by = new Map(nodes.map(n => [n.id, n])), near = new Map(nodes.map(n => [n.id, []]));
  for (const l of links) if (l.a !== l.b && near.has(l.a) && near.has(l.b)) { near.get(l.a).push([l.b, SURE[l.basis]]); near.get(l.b).push([l.a, SURE[l.basis]]); }
  const free = new Set(nodes.map(n => n.id)), parts = [], loose = [];
  for (const n of [...nodes].sort((a, b) => byOrder(a, b) || near.get(b.id).length - near.get(a.id).length)) {
    if (!free.has(n.id)) continue;
    if (!near.get(n.id).length) { free.delete(n.id); loose.push(n); continue; }
    const kids = new Map(), queue = [n.id]; free.delete(n.id);
    for (let i = 0; i < queue.length; i++) {
      const mine = near.get(queue[i]).filter(([x]) => free.has(x)).sort((a, b) => a[1] - b[1] || byOrder(by.get(a[0]), by.get(b[0]))).map(([x]) => x).filter((x, k, all) => all.indexOf(x) === k);
      kids.set(queue[i], mine); for (const x of mine) { free.delete(x); queue.push(x); }
    }
    const blocks = new Map();
    for (const id of queue.reverse()) {                 // from the last to the first: every child is ready before its parent
      const all = kids.get(id), leaves = all.filter(x => !kids.get(x).length), below = all.filter(x => kids.get(x).length).map(x => blocks.get(x));
      // The lines go down from the parent, along above the row, and beside a column to the rows further down: never behind another device.
      const leaf = (b, x, y, row, left, start) => { b.put(x, y); const c = x + NODE.w / 2, g = x - 10; ways.set(b.id, {to: id, points: row ? [...start, [g, start.at(-1)[1]], [g, y - 13], [c, y - 13], [c, y]] : [...start, [c, start.at(-1)[1]], [c, y]]}); };
      if (leaves.length) below.push({...rows(leaves.map(x => one(x, at)), CELL.w - NODE.w, 26, leaves.length > 4 ? 5 : 20, leaf), grid: true});
      if (!below.length) { blocks.set(id, one(id, at)); continue; }
      const under = rows(below, 34, 56, below.length > 6 ? 3 : 20, (b, x, y, row, left, px, py) => {
        const start = [[px, py], [px, py + BUS]], c = x + b.w / 2; if (row) start.push([left - 17, py + BUS], [left - 17, y - GAP + BUS]);
        if (b.grid) b.put(x, y, start); else { b.put(x, y); ways.set(b.id, {to: id, points: [...start, [c, start.at(-1)[1]], [c, y]]}); }
      }), w = Math.max(NODE.w, under.w), top = NODE.h + GAP;
      blocks.set(id, {id, w, h: top + under.h, put: (x, y) => { at.set(id, {x: x + w / 2, y: y + NODE.h / 2}); under.put(x + (w - under.w) / 2, y + top, x + w / 2, y + NODE.h); }});
    }
    parts.push(blocks.get(n.id));
  }
  return [parts.length ? rows(parts, 56, 60, ratio) : {w: 0, h: 0, put() {}}, loose];
}
const grid = (list, at, ratio = 3) => rows(list.map(n => one(n.id, at)), CELL.w - NODE.w, 20, ratio);
const RANKS = ["problem", "attention", "untested", "maintenance", "healthy"];
export const worst = list => RANKS.find(s => list.includes(s)) || "untested";

/** The devices without a line have a frame of their own, so that nobody takes them for the end of one. */
export const LOOSE = " loose";
function blocksFor(nodes, links, group, closed, ratio, inner, side) {
  const at = new Map(), boxes = [], where = new Map(), ways = new Map(), top = [];
  const frame = (key, name, list, inside, wide) => {
    const shut = closed.has(key), t = shut ? {w: 200, h: 34, put() {}} : inside(), w = Math.max(t.w, wide) + 2 * PAD, h = t.h + HEAD + PAD, box = {key, name, w, h, closed: shut, nodes: list, x: 0, y: 0}; boxes.push(box);
    if (shut) for (const n of list) where.set(n.id, box);
    return {w, h, put: (x, y) => { box.x = x; box.y = y; t.put(x + (w - t.w) / 2, y + HEAD); }};
  };
  let outside = nodes, main = null;
  if (group) {
    const groups = new Map(); outside = [];
    for (const n of nodes) {
      const name = n[group] || ""; if (n.fixed || n.kind === "site" || !name && n.stranger) { outside.push(n); continue; }
      const key = name.toLowerCase(); if (!groups.has(key)) groups.set(key, {key, name: name || `No ${group} entered`, nodes: []}); groups.get(key).nodes.push(n);
    }
    const first = g => Math.min(...g.nodes.map(n => ORDER[n.kind] ?? 8)), list = [...groups.values()].sort((a, b) => !a.key - !b.key || first(a) - first(b) || b.nodes.length - a.nodes.length || a.name.localeCompare(b.name));
    const blocks = list.map(g => frame(g.key, g.name, g.nodes, () => { const mine = new Set(g.nodes.map(n => n.id)), [t, loose] = tree(g.nodes, links.filter(l => mine.has(l.a) && mine.has(l.b)), at, ways, inner); return loose.length ? t.w ? rows([t, grid(loose, at, inner)], 34, 34, inner) : grid(loose, at, inner * 1.6) : t; }, 210));
    if (blocks.length) main = rows(blocks, 44, 50, side ? ratio * .7 : ratio * 1.2);
  }
  const [t, loose] = tree(outside, links, at, ways, ratio), linked = new Set(links.flatMap(l => [l.a, l.b])), alone = group ? loose.filter(n => !linked.has(n.id)) : loose, others = group ? loose.filter(n => linked.has(n.id)) : [];
  if (t.w) top.push(t); if (others.length) top.push(grid(others, at, side ? 2 : 20));
  if (alone.length) top.push(frame(LOOSE, "Connection not known", alone, () => grid(alone, at, side ? 1 : Math.max(3, ratio * 1.6)), 260));
  // Everything below one another, or the rest beside the groups (without groups: beside the connected devices).
  const stack = (list, down) => { const w = down ? Math.max(...list.map(p => p.w)) : list.reduce((n, p) => n + p.w + 60, -60), h = down ? list.reduce((n, p) => n + p.h + 60, -60) : Math.max(...list.map(p => p.h));
    return {w, h, put: (x, y) => { for (const p of list) { p.put(down ? x + (w - p.w) / 2 : x, y); if (down) y += p.h + 60; else x += p.w + 60; } }}; };
  const all = main ? side && top.length ? stack([main, stack(top, true)], false) : stack([...top, main], true) : top.length ? stack(top, !side) : {w: 0, h: 0, put() {}};
  return {...all, at, boxes, where, ways};
}
/**
 * nodes, links: as the server sends them. group: "", "location" or "department". closed: the names of the groups that are folded.
 * saved: {id: [x, y]} of what somebody has moved. ratio: how much wider than high the room is.
 * Returns {at: Map of the places, boxes: [{key, name, x, y, w, h, closed, nodes}], links: [{...link, from, to, all}], ways: Map}: the lines between what is drawn.
 */
export function arrange(nodes, links, {group = "", closed = new Set(), saved = {}, ratio = 1.8} = {}) {
  let best = null;                                       // several arrangements are worked out; the one that can be drawn largest in this room is taken
  for (const inner of group ? [1.2, 2.4, 5] : [0]) for (const side of [false, true]) {
    const x = blocksFor(nodes, links, group, closed, ratio, inner, side), size = Math.min(ratio / Math.max(1, x.w), 1 / Math.max(1, x.h)); if (!best || size > best.size * 1.03) best = {...x, size};
  }
  const {at, boxes, where, ways} = best; best.put(0, 0);
  for (const [id, p] of Object.entries(saved)) if (at.has(id)) { const old = at.get(id); if (Math.abs(old.x - p[0]) + Math.abs(old.y - p[1]) > 1) { at.set(id, {x: p[0], y: p[1]}); ways.delete(id); for (const [k, w] of ways) if (w.to === id) ways.delete(k); } }
  for (const b of boxes) {                               // a folded group has a place of its own; an open one is as large as what is in it
    if (b.closed) { const p = saved["group:" + b.key]; if (p) { b.x = p[0]; b.y = p[1]; } } else fit(b, at);
  }
  return {at, boxes, ways, links: join(links, where)};
}
export function fit(b, at) {
  const p = b.nodes.map(n => at.get(n.id)); if (!p.length) return;
  const x = Math.min(...p.map(q => q.x)) - NODE.w / 2 - PAD, y = Math.min(...p.map(q => q.y)) - NODE.h / 2 - HEAD, right = Math.max(...p.map(q => q.x)) + NODE.w / 2 + PAD, low = Math.max(...p.map(q => q.y)) + NODE.h / 2 + PAD;
  b.w = Math.max(210 + 2 * PAD, right - x); b.x = x - (b.w - (right - x)) / 2; b.y = y; b.h = low - y;
}
/** Lines that end in a folded group are drawn to the group, several of them as one. */
function join(links, where) {
  const out = new Map();
  for (const l of links) {
    const a = where.get(l.a), b = where.get(l.b); if (a && a === b) continue;
    const from = a ? "group:" + a.key : l.a, to = b ? "group:" + b.key : l.b, key = a || b ? [from, to].sort().join("|") : l.a + "|" + l.b, old = out.get(key);
    if (old) { old.all.push(l); if (SURE[l.basis] < SURE[old.basis]) old.basis = l.basis; old.health = worst(old.all.map(x => x.health)); } else out.set(key, {...l, from, to, all: [l]});
  }
  return [...out.values()];
}
/** The rectangle around everything: {x, y, w, h}. */
export function bounds({at, boxes}) {
  let x = Infinity, y = Infinity, right = -Infinity, low = -Infinity;
  for (const p of at.values()) { x = Math.min(x, p.x - NODE.w / 2); y = Math.min(y, p.y - NODE.h / 2); right = Math.max(right, p.x + NODE.w / 2); low = Math.max(low, p.y + NODE.h / 2); }
  for (const b of boxes) { x = Math.min(x, b.x); y = Math.min(y, b.y); right = Math.max(right, b.x + b.w); low = Math.max(low, b.y + b.h); }
  return x === Infinity ? {x: 0, y: 0, w: 1, h: 1} : {x, y, w: right - x, h: low - y};
}
