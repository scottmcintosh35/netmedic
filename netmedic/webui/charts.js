// Drawings: traffic, delay over time, and the way from the server to the destination.
import {bits, duration, h, lasted, msText, percentText, s, statusText, ticks, when} from "/api.js";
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

const clip = (t, p) => Math.min(p.end, Math.max(p.start, t));
/** One part over time: a calm line while it worked, tall marks where it was down, low ones where it was slow. */
export function timeline(box, t, period) {
  const W = Math.max(240, box.clientWidth), H = 34, x = v => (clip(v, period) - period.start) / (period.end - period.start) * W, mark = (cls, a, b, y, height, least) => { const w = Math.max(least, x(b) - x(a)); return s("rect", {class: cls, x: Math.min(W - w, x(a)).toFixed(1), y, width: w.toFixed(1), height, rx: Math.min(2, w / 2)}); };
  const down = t.events.filter(e => e.kind === "down"), svg = s("svg", {viewBox: `0 0 ${W} ${H}`, height: H, role: "img", "aria-label": `${t.name}: ${t.uptime === null ? "nothing recorded" : percentText(t.uptime) + " available"}. ${down.length ? down.slice(0, 5).map(e => `Down from ${when(e.start)} ${e.end ? "to " + when(e.end) : "until now"}`).join(". ") : "No interruption"}`});
  svg.append(s("line", {class: "t-none", x1: 0, x2: W, y1: H / 2, y2: H / 2}));
  for (const [a, b] of t.watched) svg.append(mark("t-up", a, b, 13, 8, 1));
  for (const [a, b] of t.planned) svg.append(mark("t-planned", a, b, 9, 16, 2));
  for (const e of t.events.filter(e => e.kind === "slow")) svg.append(mark("t-slow", e.start, e.end || period.end, 9, 16, 3));
  for (const e of down) svg.append(mark(e.planned ? "t-planned" : "t-down", e.start, e.end || period.end, 2, 30, 3));
  const tip = h("div", {class: "tip", hidden: true}), cross = s("line", {class: "cross", y1: 0, y2: H, visibility: "hidden"});
  svg.append(cross);
  hover(box, svg, W, tip, px => {
    const at = period.start + px / W * (period.end - period.start), near = 5 / W * (period.end - period.start), inside = e => at >= e.start - near && at <= (e.end || period.end) + near, e = down.find(inside) || t.events.find(inside), on = list => list.some(([a, b]) => at >= a && at <= b), px2 = Math.min(W, Math.max(0, px));
    cross.setAttribute("x1", px2); cross.setAttribute("x2", px2); cross.setAttribute("visibility", "visible");
    tip.replaceChildren(...(e ? [h("b", null, e.kind === "slow" ? "Slow or losing data" : e.planned ? "Down, during maintenance" : "Down"), h("div", null, "from " + when(e.start)), h("div", null, e.end ? "to " + when(e.end) : "until now"), h("div", {class: "dim"}, duration((e.end || period.end) - e.start))]
      : [h("div", {class: "dim"}, when(at)), h("b", null, on(t.planned) ? "Planned maintenance" : on(t.watched) ? "Working" : "Nobody watched")]));
    return px2;
  }, () => cross.setAttribute("visibility", "hidden"));
  box.replaceChildren(svg, tip);
}
export function timeAxis(box, period) {
  const W = Math.max(240, box.clientWidth), svg = s("svg", {viewBox: `0 0 ${W} 22`, height: 22, "aria-hidden": "true"});
  axis(svg, period, 0, W, 0, 18, W);
  box.replaceChildren(svg);
}
function axis(svg, period, left, right, top, y, W) {
  for (const {t, text} of ticks(period.start, period.end, W < 420 ? 4 : 8)) {
    const at = left + (t - period.start) / (period.end - period.start) * (right - left);
    if (at - left > 22 && right - at > 22) svg.append(s("line", {class: "grid", x1: at, x2: at, y1: top, y2: y - 13}), s("text", {x: at, y, "text-anchor": "middle"}, text));
  }
}

const MEASURES = [["ms", v => msText(v)], ["loss", v => (v > 0 && v < 1 ? v.toFixed(2) : v.toFixed(v < 10 ? 1 : 0)) + "%"], ["jitter", v => msText(v)], ["ok", v => percentText(v)]];
const TITLE = {ms: {gateway: "Delay to the router", internet: "Delay to the internet (latency)", dns: "Time to look up a name (DNS response time)", service: "Response time"}, loss: "Packet loss", jitter: "Jitter: how much the delay varies", ok: "Availability"};
/** One value over days or weeks, for example the speed of the line. points: [{t, v}] */
export function trend(box, points, text, name) {
  const W = Math.max(260, box.clientWidth), H = 190, L = 86, R = 10, T = 10, B = 26, start = points[0].t, end = points[points.length - 1].t, max = nice(Math.max(...points.map(p => p.v), 1)), x = t => L + (t - start) / Math.max(1, end - start) * (W - L - R), y = v => T + (1 - v / max) * (H - T - B);
  const svg = s("svg", {viewBox: `0 0 ${W} ${H}`, height: H, role: "img", "aria-label": `${name}: from ${text(Math.min(...points.map(p => p.v)))} to ${text(Math.max(...points.map(p => p.v)))}, last ${text(points[points.length - 1].v)}`});
  for (const f of [0, .5, 1]) svg.append(s("line", {class: "grid", x1: L, x2: W - R, y1: y(max * f), y2: y(max * f)}), s("text", {x: L - 8, y: y(max * f) + 4, "text-anchor": "end"}, text(max * f)));
  axis(svg, {start, end}, L, W - R, H - B, H - 6, W);
  svg.append(s("path", {class: "l1", d: points.map((p, i) => (i ? "L" : "M") + x(p.t).toFixed(1) + " " + y(p.v).toFixed(1)).join("")}));
  const cross = s("line", {class: "cross", y1: T, y2: H - B, visibility: "hidden"}), dot = s("circle", {class: "d1", r: 4.5, visibility: "hidden"}), tip = h("div", {class: "tip", hidden: true}); svg.append(cross, dot);
  hover(box, svg, W, tip, px => {
    const p = points.reduce((m, q) => Math.abs(x(q.t) - px) < Math.abs(x(m.t) - px) ? q : m), at = x(p.t);
    for (const [k, v] of [["x1", at], ["x2", at], ["visibility", "visible"]]) cross.setAttribute(k, v);
    for (const [k, v] of [["cx", at], ["cy", y(p.v)], ["visibility", "visible"]]) dot.setAttribute(k, v);
    tip.replaceChildren(h("div", {class: "dim"}, when(p.t)), h("b", null, text(p.v)));
    return at;
  }, () => { cross.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); });
  box.replaceChildren(svg, tip);
}

/** Speed, loss, jitter and availability of one part, each with its own scale under the same time axis. d: the answer of /api/monitor/series. */
export function historyCharts(box, tableBox, d) {
  const points = d.points.map(p => ({...p, at: clip(p.t + d.step / 2, d), ok: 100 * (1 - p.failed / p.tests)}));
  if (points.length < 2) { box.replaceChildren(h("p", {class: "dim"}, "There are not enough results in this time for a graph yet.")); tableBox.replaceChildren(); return; }
  const W = Math.max(260, box.clientWidth), L = 62, R = 10, x = t => L + (clip(t, d) - d.start) / (d.end - d.start) * (W - L - R), shown = MEASURES.filter(([k]) => k === "ok" || points.some(p => p[k] !== null));
  const rows = shown.map(([key, text], n) => {
    const last = n === shown.length - 1, H = last ? 122 : 104, T = 8, B = last ? 26 : 8, known = points.filter(p => p[key] !== null), limit = key === "ok" ? null : d.limits[key], band = key === "ms" && points.some(p => p.high !== p.low);
    const most = Math.max(...known.map(p => band ? p.high : p[key])), max = key === "ok" ? 100 : key === "loss" ? Math.min(100, nice(Math.max(1, most))) : nice(Math.max(1, most)), y = v => T + (1 - v / max) * (H - T - B), title = key === "ms" ? TITLE.ms[d.kind] : TITLE[key];
    const svg = s("svg", {viewBox: `0 0 ${W} ${H}`, height: H, role: "img", "aria-label": `${d.name}, ${title}: ${key === "ok" ? "lowest " + text(Math.min(...known.map(p => p.ok))) : "highest " + text(most)}`});
    for (const f of [0, .5, 1]) svg.append(s("line", {class: "grid", x1: L, x2: W - R, y1: y(max * f), y2: y(max * f)}), s("text", {x: L - 8, y: y(max * f) + 4, "text-anchor": "end"}, key === "ok" || key === "loss" ? max * f + "%" : max * f + " ms"));
    for (const [a, b] of d.downs) svg.append(s("rect", {class: "downarea", x: x(a), y: T, width: Math.max(2, x(b) - x(a)), height: H - T - B}));
    const parts = [];                             // a new piece after every hole, so that nothing is drawn where nobody measured
    for (const p of points) { if (p[key] === null) { parts.push([]); continue; } const piece = parts[parts.length - 1]; if (!piece || piece.length && p.t - piece[piece.length - 1].t > d.gap) parts.push([p]); else piece.push(p); }
    const line = (piece, k) => piece.map((p, i) => (i ? "L" : "M") + x(p.at).toFixed(1) + " " + y(p[k]).toFixed(1)).join("");
    for (const piece of parts.filter(q => q.length)) {
      if (band) svg.append(s("path", {class: "band", d: line(piece, "high") + "L" + [...piece].reverse().map(p => x(p.at).toFixed(1) + " " + y(p.low).toFixed(1)).join("L") + "Z"}));
      svg.append(s("path", {class: "l1", d: line(piece, key) + (piece.length === 1 ? "h.1" : "")}));
    }
    if (limit && limit <= max) svg.append(s("line", {class: "limit", x1: L, x2: W - R, y1: y(limit), y2: y(limit)}), s("text", {x: W - R, y: y(limit) - 4, "text-anchor": "end"}, `warns above ${limit}${key === "loss" ? "%" : " ms"}`));
    if (last) axis(svg, d, L, W - R, H - B, H - 6, W);
    const cross = s("line", {class: "cross", y1: T, y2: H - B, visibility: "hidden"}), dot = s("circle", {class: "d1", r: 4.5, visibility: "hidden"}); svg.append(cross, dot);
    const mean = known.reduce((a, p) => a + p[key] * p.tests, 0) / known.reduce((a, p) => a + p.tests, 0);
    return {key, text, y, svg, cross, dot, band, wrap: h("div", {class: "chart"}, h("div", {class: "chartname"}, h("b", null, title), h("span", {class: "dim"}, "average " + text(mean))), svg)};
  });
  const tip = h("div", {class: "tip", hidden: true});
  for (const r of rows) hover(box, r.svg, W, tip, px => {
    const p = points.reduce((m, q) => Math.abs(x(q.at) - px) < Math.abs(x(m.at) - px) ? q : m), at = x(p.at);
    for (const o of rows) {
      o.cross.setAttribute("x1", at); o.cross.setAttribute("x2", at); o.cross.setAttribute("visibility", "visible");
      o.dot.setAttribute("visibility", p[o.key] === null ? "hidden" : "visible"); if (p[o.key] !== null) { o.dot.setAttribute("cx", at); o.dot.setAttribute("cy", o.y(p[o.key])); }
    }
    tip.replaceChildren(h("div", {class: "dim"}, when(p.t) + (d.step ? ", " + duration(d.step) : "")), ...rows.map(o => h("div", null, h("b", null, p[o.key] === null ? "no value" : o.text(p[o.key])), " " + {ms: "time", loss: "lost", jitter: "jitter", ok: "available"}[o.key], o.band && p.ms !== null ? h("span", {class: "dim"}, ` (${msText(p.low)} to ${msText(p.high)})`) : "")));
    tip.style.top = r.wrap.offsetTop + "px";
    return at;
  }, () => { for (const o of rows) { o.cross.setAttribute("visibility", "hidden"); o.dot.setAttribute("visibility", "hidden"); } });
  box.replaceChildren(...rows.map(r => r.wrap), h("ul", {class: "legend"}, h("li", null, h("i", {class: "key k1"}), d.step ? "average of " + duration(d.step) : "each test"), rows.some(r => r.band) ? h("li", null, h("i", {class: "mark band"}), "from the fastest to the slowest") : "", d.downs.length ? h("li", null, h("i", {class: "mark downarea"}), "down") : ""), tip);
  if (tableBox.closest("details").open) tableBox.replaceChildren(h("div", {class: "scroll tall", tabIndex: 0, role: "region", "aria-label": "Values"}, h("table", null, h("thead", null, h("tr", null, h("th", null, "When"), rows.map(o => h("th", {class: "num"}, {ms: "Time", loss: "Lost", jitter: "Jitter", ok: "Available"}[o.key])))),
    h("tbody", null, [...points].reverse().map(p => h("tr", null, h("td", null, when(p.t)), rows.map(o => h("td", {class: "num"}, p[o.key] === null ? "–" : o.text(p[o.key])))))))));
}

/** Two rates over time. d: {points: [[time, a, b]], step, start, end, names: [a, b]}; a point is the average of the step that begins there, or null where nothing is known. */
export function rateChart(box, tableBox, d) {
  if (d.points.filter(p => p[1] !== null).length < 1 || d.points.length < 2) { box.replaceChildren(h("p", {class: "dim"}, "There is not enough for a graph yet.")); return; }
  const W = Math.max(280, box.clientWidth), H = 200, L = 78, R = 12, T = 10, B = 26, x = t => L + (clip(t, d) - d.start) / (d.end - d.start) * (W - L - R), all = d.points.map(([t, a, b]) => ({t, at: clip(t + d.step / 2, d), a, b})), points = all.filter(p => p.a !== null);
  const top = key => Math.max(...points.map(p => p[key])), max = nice(Math.max(1000, top("a"), top("b"))), y = v => T + (1 - v / max) * (H - T - B), svg = s("svg", {viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `${d.names[0]}: at most ${bits(top("a"))}. ${d.names[1]}: at most ${bits(top("b"))}`});
  for (const f of [0, .5, 1]) svg.append(s("line", {class: "grid", x1: L, x2: W - R, y1: y(max * f), y2: y(max * f)}), s("text", {x: L - 8, y: y(max * f) + 4, "text-anchor": "end"}, bits(max * f)));
  for (const [k, c] of [["a", "l1"], ["b", "l2"]]) svg.append(s("path", {class: c, d: all.map((p, i) => p.a === null ? "" : (i && all[i - 1].a !== null ? "L" : "M") + x(p.at).toFixed(1) + " " + y(p[k]).toFixed(1) + (i && all[i - 1].a !== null ? "" : "h.1")).join("")}));
  axis(svg, d, L, W - R, H - B, H - 6, W);
  const cross = s("g", {visibility: "hidden"}), line = s("line", {class: "cross", y1: T, y2: H - B}), d1 = s("circle", {class: "d1", r: 5}), d2 = s("circle", {class: "d2", r: 5}), tip = h("div", {class: "tip", hidden: true}); cross.append(line, d1, d2); svg.append(cross);
  hover(box, svg, W, tip, px => {
    const p = points.reduce((m, q) => Math.abs(x(q.at) - px) < Math.abs(x(m.at) - px) ? q : m), at = x(p.at); cross.setAttribute("visibility", "visible"); line.setAttribute("x1", at); line.setAttribute("x2", at);
    d1.setAttribute("cx", at); d1.setAttribute("cy", y(p.a)); d2.setAttribute("cx", at); d2.setAttribute("cy", y(p.b));
    tip.replaceChildren(h("div", {class: "dim"}, when(p.t) + ", " + duration(d.step)), h("div", null, h("i", {class: "key k1"}), h("b", null, bits(p.a)), " " + d.names[0].toLowerCase()), h("div", null, h("i", {class: "key k2"}), h("b", null, bits(p.b)), " " + d.names[1].toLowerCase())); return at;
  }, () => cross.setAttribute("visibility", "hidden"));
  box.replaceChildren(svg, tip, h("ul", {class: "legend"}, h("li", null, h("i", {class: "key k1"}), d.names[0]), h("li", null, h("i", {class: "key k2"}), d.names[1])));
  if (tableBox.closest("details").open) tableBox.replaceChildren(h("div", {class: "scroll tall", tabIndex: 0, role: "region", "aria-label": "Values"}, h("table", null, h("thead", null, h("tr", null, h("th", null, "From"), d.names.map(n => h("th", {class: "num"}, n)))), h("tbody", null, [...points].reverse().map(p => h("tr", null, h("td", null, when(p.t)), h("td", {class: "num"}, bits(p.a)), h("td", {class: "num"}, bits(p.b))))))));
}

/** Traffic, load and errors of one switch port under the same time axis. d: the answer of /api/ports/<device>/<port>, with name and limit. */
export function portCharts(box, tableBox, d) {
  if (box.dataset.hover) return;
  const half = p => d.step ? d.step / 2 : 0, points = d.points.map(p => ({...p, at: Math.min(d.end, Math.max(d.start, p.t + half(p)))}));
  if (points.length < 2) { box.replaceChildren(h("p", {class: "dim"}, "There are not enough readings in this time for a graph yet.")); tableBox.replaceChildren(); return; }
  const W = Math.max(260, box.clientWidth), L = 76, R = 10, x = t => L + (t - d.start) / (d.end - d.start) * (W - L - R), count = v => v === null ? "no value" : String(Math.round(v)), share = v => v === null ? "no value" : (v < 10 ? v.toFixed(1) : Math.round(v)) + "%", rate = v => v === null ? "no value" : bits(v);
  const shown = [{title: "Traffic", series: [["input", "in"], ["output", "out"]], text: rate, least: 1000}, {title: "Used part of its speed", series: [["used", "used"]], text: share, least: 10, limit: d.limit}, {title: "Errors and discarded packets", series: [["errors", "errors"], ["discards", "discarded"]], text: count, least: 10}].filter(r => r.series.some(([k]) => points.some(p => p[k] !== null)));
  if (!shown.length) { box.replaceChildren(h("p", {class: "dim"}, "This device does not report counters for this port.")); tableBox.replaceChildren(); return; }
  const rows = shown.map((r, n) => {
    const last = n === shown.length - 1, H = (n ? 96 : 150) + (last ? 18 : 0), T = 8, B = last ? 26 : 8, known = points.flatMap(p => r.series.map(([k]) => p[k]).filter(v => v !== null)), most = Math.max(...known, 0), max = r.text === share ? Math.min(100, nice(Math.max(r.least, most))) : nice(Math.max(r.least, most)), y = v => T + (1 - Math.min(v, max) / max) * (H - T - B);
    const svg = s("svg", {viewBox: `0 0 ${W} ${H}`, height: H, role: "img", "aria-label": `${d.name}, ${r.title}: highest ${r.text(most)}`});
    for (const f of [0, .5, 1]) svg.append(s("line", {class: "grid", x1: L, x2: W - R, y1: y(max * f), y2: y(max * f)}), s("text", {x: L - 8, y: y(max * f) + 4, "text-anchor": "end"}, r.text(max * f)));
    for (const p of points) if (p.down && p.down >= .5 * (d.step || p.secs)) { const long = d.step || p.secs, a = d.step ? p.t : p.t - long; svg.append(s("rect", {class: "downarea", x: x(Math.max(d.start, a)), y: T, width: Math.max(1.5, x(Math.min(d.end, a + long)) - x(Math.max(d.start, a))), height: H - T - B})); }
    r.series.forEach(([k], i) => {
      let d_ = "", before = null;
      for (const p of points) { if (p[k] === null) { before = null; continue; } d_ += (before && p.t - before.t <= d.gap ? "L" : "M") + x(p.at).toFixed(1) + " " + y(p[k]).toFixed(1); if (!before || p.t - before.t > d.gap) d_ += "h.1"; before = p; }
      svg.append(s("path", {class: "l" + (i + 1), d: d_}));
    });
    if (r.limit && r.limit <= max) svg.append(s("line", {class: "limit", x1: L, x2: W - R, y1: y(r.limit), y2: y(r.limit)}), s("text", {x: W - R, y: y(r.limit) - 4, "text-anchor": "end"}, `warns from ${r.limit}%`));
    if (last) axis(svg, d, L, W - R, H - B, H - 6, W);
    const cross = s("line", {class: "cross", y1: T, y2: H - B, visibility: "hidden"}), dots = r.series.map((_, i) => s("circle", {class: "d" + (i + 1), r: 4.5, visibility: "hidden"})); svg.append(cross, ...dots);
    return {...r, y, svg, cross, dots, wrap: h("div", {class: "chart"}, h("div", {class: "chartname"}, h("b", null, r.title), r.series.length > 1 ? r.series.map(([, t], i) => h("span", {class: "dim"}, h("i", {class: "key k" + (i + 1)}), t)) : h("span", {class: "dim"}, "highest " + r.text(most))), svg)};
  });
  const tip = h("div", {class: "tip", hidden: true}), hide = () => { for (const o of rows) for (const e of [o.cross, ...o.dots]) e.setAttribute("visibility", "hidden"); };
  for (const r of rows) hover(box, r.svg, W, tip, px => {
    const p = points.reduce((m, q) => Math.abs(x(q.at) - px) < Math.abs(x(m.at) - px) ? q : m), at = x(p.at);
    for (const o of rows) {
      o.cross.setAttribute("x1", at); o.cross.setAttribute("x2", at); o.cross.setAttribute("visibility", "visible");
      o.series.forEach(([k], i) => { o.dots[i].setAttribute("visibility", p[k] === null ? "hidden" : "visible"); if (p[k] !== null) { o.dots[i].setAttribute("cx", at); o.dots[i].setAttribute("cy", o.y(p[k])); } });
    }
    tip.replaceChildren(h("div", {class: "dim"}, when(p.t) + (d.step ? ", " + duration(d.step) : "")), ...rows.flatMap(o => o.series.map(([k, t], i) => h("div", null, o.series.length > 1 && h("i", {class: "key k" + (i + 1)}), h("b", null, o.text(p[k])), " " + t, d.step && k === "input" && p.top_in ? h("span", {class: "dim"}, ` (peak ${bits(p.top_in)})`) : "", d.step && k === "output" && p.top_out ? h("span", {class: "dim"}, ` (peak ${bits(p.top_out)})`) : ""))));
    tip.style.top = r.wrap.offsetTop + "px";
    return at;
  }, hide);
  box.replaceChildren(...rows.map(r => r.wrap), h("ul", {class: "legend"}, h("li", null, d.step ? "Each point is the average of " + duration(d.step) + "." : "Each point is one reading."), points.some(p => p.down) ? h("li", null, h("i", {class: "mark downarea"}), "no link") : ""), tip);
  if (tableBox.closest("details").open) tableBox.replaceChildren(h("div", {class: "scroll tall", tabIndex: 0, role: "region", "aria-label": "Values"}, h("table", null, h("thead", null, h("tr", null, h("th", null, "When"), rows.flatMap(o => o.series.map(([, t]) => h("th", {class: "num"}, t[0].toUpperCase() + t.slice(1)))))),
    h("tbody", null, [...points].reverse().slice(0, 500).map(p => h("tr", null, h("td", null, when(p.t)), rows.flatMap(o => o.series.map(([k]) => h("td", {class: "num"}, p[k] === null ? "–" : o.text(p[k]))))))))));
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
