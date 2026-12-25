// Drawings: traffic, delay over time, and the way from the server to the destination.
import {bits, h, lasted, msText, s, statusText, when} from "/api.js";
import {shape} from "/icons.js";

const nice = v => { const u = 10 ** Math.floor(Math.log10(v)); return [1, 2, 5, 10].map(m => m * u).find(m => m >= v); };
function hover(box, svg, W, tip, move, out) {
  svg.addEventListener("pointermove", ev => { box.dataset.hover = "1"; tip.hidden = false; const x = move((ev.clientX - svg.getBoundingClientRect().left) * W / svg.clientWidth); tip.style.left = Math.max(0, x + 12 + tip.offsetWidth > W ? x - 12 - tip.offsetWidth : x + 12) + "px"; });
  svg.addEventListener("pointerleave", () => { delete box.dataset.hover; tip.hidden = true; out(); });
}

/** Received and sent over the last three minutes. data: [{t, a, b}] */
export function trafficChart(box, tableBox, data) {
  if (box.dataset.hover) return;                 // do not move the picture under the pointer
  const W = Math.max(280, box.clientWidth), H = 190, L = 78, R = 12, T = 10, B = 24;
  if (data.length < 2) { box.replaceChildren(h("p", {class: "dim"}, "Measuring…")); return; }
  const max = nice(Math.max(1000, ...data.map(p => Math.max(p.a, p.b)))), last = data[data.length - 1], end = last.t;
  const x = t => W - R - (end - t) / 180 * (W - L - R), y = v => T + (1 - v / max) * (H - T - B);
  const svg = s("svg", {viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `Received ${bits(last.a)}, sent ${bits(last.b)}`});
  for (const f of [0, .5, 1]) svg.append(s("line", {class: "grid", x1: L, x2: W - R, y1: y(max * f), y2: y(max * f)}), s("text", {x: L - 8, y: y(max * f) + 4, "text-anchor": "end"}, bits(max * f)));
  for (const back of W < 460 ? [180, 0] : [180, 120, 60, 0]) svg.append(s("text", {x: x(end - back), y: H - 5, "text-anchor": back ? back === 180 ? "start" : "middle" : "end"}, back ? back / 60 + " min ago" : "now"));
  for (const [k, c] of [["a", "l1"], ["b", "l2"]]) svg.append(s("path", {class: c, d: data.map((p, i) => (i ? "L" : "M") + x(p.t).toFixed(1) + " " + y(p[k]).toFixed(1)).join("")}));
  const cross = s("g", {visibility: "hidden"}), line = s("line", {class: "cross", y1: T, y2: H - B}), d1 = s("circle", {class: "d1", r: 5}), d2 = s("circle", {class: "d2", r: 5});
  cross.append(line, d1, d2); svg.append(cross);
  const tip = h("div", {class: "tip", hidden: true});
  hover(box, svg, W, tip, px => {
    const p = data.reduce((m, q) => Math.abs(x(q.t) - px) < Math.abs(x(m.t) - px) ? q : m), at = x(p.t);
    cross.setAttribute("visibility", "visible"); line.setAttribute("x1", at); line.setAttribute("x2", at);
    d1.setAttribute("cx", at); d1.setAttribute("cy", y(p.a)); d2.setAttribute("cx", at); d2.setAttribute("cy", y(p.b));
    tip.replaceChildren(h("div", {class: "dim"}, when(p.t, true)), h("div", null, h("i", {class: "key k1"}), h("b", null, bits(p.a)), " received"), h("div", null, h("i", {class: "key k2"}), h("b", null, bits(p.b)), " sent"));
    return at;
  }, () => cross.setAttribute("visibility", "hidden"));
  box.replaceChildren(svg, tip);
  if (tableBox.closest("details").open) tableBox.replaceChildren(h("table", null, h("thead", null, h("tr", null, h("th", null, "Time"), h("th", {class: "num"}, "Received"), h("th", {class: "num"}, "Sent"))),
    h("tbody", null, data.slice(-15).reverse().map(p => h("tr", null, h("td", null, when(p.t, true)), h("td", {class: "num"}, bits(p.a)), h("td", {class: "num"}, bits(p.b)))))));
}

/** Delay of every watched part, one row each with its own scale; a test without an answer is a red mark. series: [{at, ms: {name: value or null}}] */
export function delayChart(box, series, total) {
  if (box.dataset.hover) return;
  if (series.length < 2) { box.replaceChildren(h("p", {class: "dim"}, "Measuring…")); return; }
  const names = Object.keys(series[0].ms), W = Math.max(260, box.clientWidth), L = 62, R = 10, end = Math.max(total || 0, series[series.length - 1].at), x = t => L + t / end * (W - L - R);
  const rows = names.map((name, n) => {
    const H = n === names.length - 1 ? 104 : 84, T = 8, B = n === names.length - 1 ? 26 : 6, values = series.map(p => p.ms[name]), known = values.filter(v => v !== null && v !== undefined);
    const max = nice(Math.max(1, ...known)), y = v => T + (1 - v / max) * (H - T - B), failed = values.length - known.length;
    const svg = s("svg", {viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `${name}: ${known.length ? "delay up to " + msText(Math.max(...known)) : "no answer"}, ${failed} of ${values.length} tests without an answer`});
    for (const f of [0, 1]) svg.append(s("line", {class: "grid", x1: L, x2: W - R, y1: y(max * f), y2: y(max * f)}), s("text", {x: L - 8, y: y(max * f) + 4, "text-anchor": "end"}, f ? max + " ms" : "0"));
    let d = "", pen = false;
    for (const p of series) { const v = p.ms[name]; if (v === null || v === undefined) { pen = false; svg.append(s("line", {class: "gap", x1: x(p.at), x2: x(p.at), y1: T, y2: H - B})); } else { d += (pen ? "L" : "M") + x(p.at).toFixed(1) + " " + y(v).toFixed(1); if (!pen) d += "h.1"; pen = true; } }
    svg.append(s("path", {class: "l1", d}));
    if (n === names.length - 1) for (const f of [0, .5, 1]) svg.append(s("text", {x: x(end * f), y: H - 6, "text-anchor": f ? f === 1 ? "end" : "middle" : "start"}, f ? lasted(end * f) : "start"));
    const cross = s("line", {class: "cross", y1: T, y2: H - B, visibility: "hidden"}); svg.append(cross);
    return {name, svg, cross, failed, wrap: h("div", {class: "chart"}, h("div", {class: "chartname"}, h("b", null, name), h("span", {class: "dim"}, known.length ? `now ${msText(values[values.length - 1])}` : "", failed ? ` · ${failed} without an answer` : "")), svg)};
  });
  const tip = h("div", {class: "tip", hidden: true});
  for (const r of rows) hover(box, r.svg, W, tip, px => {
    const p = series.reduce((m, q) => Math.abs(x(q.at) - px) < Math.abs(x(m.at) - px) ? q : m);
    for (const o of rows) { o.cross.setAttribute("x1", x(p.at)); o.cross.setAttribute("x2", x(p.at)); o.cross.setAttribute("visibility", "visible"); }
    tip.replaceChildren(h("div", {class: "dim"}, "after " + lasted(p.at)), ...names.map(n => h("div", null, n + ": ", h("b", null, p.ms[n] === null || p.ms[n] === undefined ? "no answer" : msText(p.ms[n])))));
    return x(p.at);
  }, () => { for (const o of rows) o.cross.setAttribute("visibility", "hidden"); });
  box.replaceChildren(...rows.map(r => r.wrap), rows.some(r => r.failed) ? h("p", {class: "dim small"}, h("i", {class: "key gapkey"}), "a test without an answer") : "", tip);
}

const SHORT = {host: "NetMedic Host", local: "Local Network", gateway: "Gateway", internet: "Internet", dns: "DNS", destination: "Destination"};
/** The way of a connection. stages: [{id, status, name}]. DNS hangs beside the way, because traffic does not pass through it. */
export function diagram(box, stages, {selected, onselect} = {}) {
  const way = stages.filter(x => x.on_path !== false), dns = stages.find(x => x.id === "dns"), width = box.clientWidth || 700, tall = width < 620;
  const keep = box.contains(document.activeElement) && document.activeElement.dataset.stage;
  const NW = tall ? Math.min(280, width - 4) : Math.min(148, (width - 8 - (way.length - 1) * 26) / way.length), NH = tall ? 58 : 112, GAP = tall ? 26 : Math.max(26, (width - 8 - way.length * NW) / Math.max(1, way.length - 1));
  const W = Math.max(260, width), place = {}, svg = s("svg", {class: "diagram", role: "group", "aria-label": "The way from this server to the destination"});
  way.forEach((x, i) => { place[x.id] = tall ? {x: 2, y: 2 + i * (NH + GAP)} : {x: 4 + i * (NW + GAP), y: 4}; });
  let H = tall ? 4 + way.length * NH + (way.length - 1) * GAP : NH + 8;
  const lines = s("g", {"aria-hidden": "true"});
  svg.append(lines);
  for (let i = 1; i < way.length; i++) {
    const a = place[way[i - 1].id], b = place[way[i].id], st = way[i].status === "untested" || way[i].status === "waiting" ? "untested" : way[i].status;
    lines.append(tall ? s("line", {class: "link " + st, x1: a.x + 28, x2: b.x + 28, y1: a.y + NH, y2: b.y}) : s("line", {class: "link " + st, x1: a.x + NW, x2: b.x, y1: a.y + NH / 2, y2: b.y + NH / 2}));
  }
  if (dns) {
    if (tall) { place.dns = {x: 2, y: H + 30}; lines.append(s("text", {class: "aside", x: 4, y: H + 20}, "Asked first, not on the way:")); H += 34 + NH; }
    else {
      const from = place[(way.find(x => x.id === "gateway") || way[0]).id], next = place[(way.find(x => x.id === "internet") || way[way.length - 1]).id], mid = Math.min(W - NW - 4, (from.x + next.x) / 2);
      place.dns = {x: Math.max(4, mid), y: NH + 44};
      lines.append(s("path", {class: "link aside-line", d: `M${from.x + NW / 2} ${4 + NH}V${NH + 24}H${place.dns.x + NW / 2}V${place.dns.y}`}));
      lines.append(s("text", {class: "aside", x: place.dns.x + NW + 10, y: place.dns.y + 20}, "Asked first for the address."), s("text", {class: "aside", x: place.dns.x + NW + 10, y: place.dns.y + 38}, "Traffic does not pass through it."));
      H = place.dns.y + NH + 6;
    }
  }
  for (const x of stages) {
    const p = place[x.id];
    if (!p) continue;
    const st = x.status || "untested", label = SHORT[x.id] || x.label;
    const node = s("g", {class: "node " + st + (selected === x.id ? " chosen" : ""), transform: `translate(${p.x} ${p.y})`, ...(onselect ? {role: "button", tabindex: 0, "aria-pressed": String(selected === x.id)} : {role: "img"}), "aria-label": `${label}: ${statusText(st)}`, "data-stage": x.id});
    node.append(s("rect", {class: "box", width: NW, height: NH, rx: 10}));
    const pic = s("g", {class: "pic", transform: tall ? "translate(16 17)" : `translate(${NW / 2 - 13} 13) scale(1.08)`}); pic.append(shape(x.id)); node.append(pic);
    const mark = s("g", {class: "mark", transform: tall ? `translate(${NW - 34} 18) scale(.92)` : `translate(${NW - 27} 7) scale(.8)`}); mark.append(shape(st === "done" ? "healthy" : st === "waiting" ? "untested" : st)); node.append(mark);
    node.append(...(tall ? [s("text", {class: "name", x: 54, y: 25}, label), s("text", {class: "state", x: 54, y: 43}, statusText(st))] : [s("text", {class: "name", x: NW / 2, y: 66, "text-anchor": "middle"}, label), s("text", {class: "state", x: NW / 2, y: 88, "text-anchor": "middle"}, statusText(st))]));
    if (onselect) { node.addEventListener("click", () => onselect(x.id)); node.addEventListener("keydown", ev => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); onselect(x.id); } }); }
    svg.append(node);
  }
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`); svg.setAttribute("width", W); svg.setAttribute("height", H);
  box.replaceChildren(svg);
  if (keep) { const again = [...svg.querySelectorAll("[data-stage]")].find(n => n.dataset.stage === keep); if (again) again.focus(); }
}

/** The health score as a ring with its number. */
export function ring(score, grade, size = 92) {
  const r = 40, around = 2 * Math.PI * r, svg = s("svg", {class: "ring " + grade, viewBox: "0 0 100 100", width: size, height: size, role: "img", "aria-label": `Health score ${score} of 100`});
  svg.append(s("circle", {class: "track", cx: 50, cy: 50, r}), s("circle", {class: "value", cx: 50, cy: 50, r, "stroke-dasharray": `${around * score / 100} ${around}`, transform: "rotate(-90 50 50)"}), s("text", {x: 50, y: 58, "text-anchor": "middle"}, String(score)));
  return svg;
}
