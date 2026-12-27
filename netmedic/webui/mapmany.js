// A network map with more than some hundred things. With details only what is in the window is drawn; from far away everything is one shape for each state.
import {s} from "/api.js";
import {NODE} from "/maplayout.js";

export const LOTS = 400;                              // so many are drawn with name, picture and state at the same time
const W = NODE.w / 2, H = NODE.h / 2, SIGNS = 150, LOUD = ["problem", "attention"];

/** The part of the drawing that is in the window: {x, y, right, low}, with a margin around it as a share of the window. */
export function frame({w, h}, k, ox, oy, margin = 0) { const mx = w * margin, my = h * margin; return {x: (-ox - mx) / k, y: (-oy - my) / k, right: (w + mx - ox) / k, low: (h + my - oy) / k}; }
export const covers = (big, small) => big.x <= small.x && big.y <= small.y && big.right >= small.right && big.low >= small.low;
const near = (p, f) => p.x + W > f.x && p.x - W < f.right && p.y + H > f.y && p.y - H < f.low;
export const within = (list, at, f) => list.filter(n => near(at.get(n.id), f));
/** Does a line between two things touch the window? A little too many do no harm. */
export function crosses(a, b, f) { return !!a && !!b && Math.min(a.x, b.x) - W < f.right && Math.max(a.x, b.x) + W > f.x && Math.min(a.y, b.y) - H < f.low && Math.max(a.y, b.y) + H > f.y; }
/** The thing at a place of the drawing, or null. From far away it does not have to be hit exactly. */
export function hit(list, at, x, y, slack) {
  let best = null, least = Infinity;
  for (const n of list) { const p = at.get(n.id), dx = Math.max(0, Math.abs(p.x - x) - W), dy = Math.max(0, Math.abs(p.y - y) - H), d = Math.hypot(dx, dy); if (d <= slack && d < least) { least = d; best = n.id; } }
  return best;
}
/** Everything from far away. mark(status, x, y, size) draws the sign of a state, so that nobody needs the color. */
export function crowd(mark) {
  const lines = s("g"), tiles = s("g"), signs = s("g"), g = s("g", {class: "crowd"}, lines, tiles, signs); let made = null, zoomed = 0, loud = [];
  const put = (layer, parts) => layer.replaceChildren(...[...parts].map(([name, d]) => s("path", {class: name, d: d.join("")}))), into = (parts, name, d) => { if (!parts.has(name)) parts.set(name, []); parts.get(name).push(d); };
  return {g,
    clear() { if (made) { made = null; for (const x of [lines, tiles, signs]) x.replaceChildren(); } },
    draw(list, at, links, wire, lit, k, stamp) {
      if (made !== stamp) {
        made = stamp; zoomed = 0; const a = new Map(), b = new Map(), dim = on => lit && !on ? " dim" : "";
        for (const l of links) into(a, `far-line s-${l.health}` + dim(lit && lit.has(l.from) && lit.has(l.to)), wire(l).d);
        for (const n of list) { const p = at.get(n.id); into(b, `far-tile s-${n.status}` + dim(lit && lit.has(n.id)), `M${p.x - W} ${p.y - H}h${NODE.w}v${NODE.h}h${-NODE.w}z`); }
        put(lines, a); put(tiles, b); loud = LOUD.flatMap(x => list.filter(n => n.status === x && (!lit || lit.has(n.id)))).slice(0, SIGNS);
      }
      if (zoomed !== k) { zoomed = k; signs.replaceChildren(...loud.map(n => { const p = at.get(n.id); return mark(n.status, p.x, p.y, Math.max(20, 15 / k)); })); }
    }};
}
