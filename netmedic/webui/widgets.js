// How the widgets of a dashboard are drawn. The server answers with one of a few shapes, and each shape has one function here.
import {ago, bits, dayText, duration, h, percentText, s, statusIcon, statusText, ticks, when} from "/api.js";
import {icon} from "/icons.js";

/** How to reach IT. Only what somebody has filled in. */
export function contactLines(c, size = 18) {
  if (!c) return [];
  return [c.phone && h("p", null, icon("phone", size), h("a", {href: "tel:" + c.phone.replace(/[^\d+]/g, "")}, c.phone)), c.email && h("p", null, icon("mail", size), h("a", {href: "mailto:" + c.email}, c.email)),
    c.portal && h("p", null, icon("globe", size), h("a", {href: c.portal, target: "_blank", rel: "noopener noreferrer"}, "Support portal")), c.hours && h("p", null, icon("waiting", size), h("span", null, c.hours))].filter(Boolean);
}
const round = v => Math.abs(v) >= 100 ? String(Math.round(v)) : String(Math.round(v * 10) / 10);
/** A number with its unit, as people write it. */
export const amount = (v, unit) => v === null || v === undefined ? "–" : unit === "%" ? v > 90 && v < 100 ? percentText(v) : v > 0 && v < .05 ? "<0.1%" : round(v) + "%" : unit === "ms" ? round(v) + " ms" : unit === "bit/s" ? bits(v) : typeof v === "number" ? (Number.isInteger(v) ? v.toLocaleString() : round(v)) + (unit ? " " + unit : "") : String(v);
/** A time in words that grows older while the page is open: whoever shows it calls .tick(now) now and then. */
function live(words, now, title) { const e = h("time", {title}, words(now)); e.tick = t => { const text = words(t); if (text !== e.textContent) e.textContent = text; }; return e; }
/** A value of a table or a fact: text, a number with a unit, a time, a length of time, or a rate. */
function value(x, now) {
  if (x === null || x === undefined) return "–";
  if (typeof x !== "object") return String(x);
  if ("t" in x) return x.t ? live(t => ago(x.t, t) + (x.old ? ", not up to date" : ""), now, when(x.t)) : "never";
  if ("seconds" in x) return duration(x.seconds);
  if ("rate" in x) return x.rate === null || x.rate === undefined ? "–" : bits(x.rate);
  if ("v" in x) return amount(x.v, x.unit);
  return x.text || "";
}
/** The state of something: a picture whose shape differs, and a word for those who do not see it. */
const mark = (status, size = 20) => h("span", {class: "mark-" + status}, statusIcon(status === "maintenance" ? "maintenance" : status, size), h("span", {class: "offscreen"}, status === "maintenance" ? "Maintenance" : statusText(status)));
const nameOf = x => x.title || x.name || x.text;
const place = x => x.link ? h("a", {href: x.link, target: x.out ? "_blank" : null, rel: x.out ? "noopener noreferrer" : null}, nameOf(x)) : h("span", null, nameOf(x));

/** When it was: how long something lasts already, how long it lasted, when it happened, or until when it is good. */
function moment(x, now) {
  if (x.from) return (x.from <= now ? "until " + when(x.to, true) : when(x.from) + ", " + duration(x.to - x.from));
  if (x.days !== undefined) return x.days === null ? "" : x.days < 0 ? "Expired" : x.days === 0 ? "Expires today" : x.days === 1 ? "1 day left" : x.days + " days left";
  if (x.time) return live(t => ago(x.time, t), now, when(x.time));
  if (x.start && !x.end) return live(t => "for " + duration(Math.max(0, t - x.start)), now, "since " + when(x.start));
  return x.start ? live(t => ago(x.end, t) + ", " + duration(x.end - x.start), now, when(x.start) + " to " + when(x.end)) : "";
}

const figures = (rows, now) => rows && rows.length ? h("dl", {class: "figures"}, rows.map(f => h("div", {class: f.status && f.status !== "untested" ? "is-" + f.status : null}, h("dt", null, f.status && f.status !== "untested" && f.status !== "healthy" ? statusIcon(f.status, 15) : "", f.label), h("dd", null, f.text || ("seconds" in f ? duration(f.seconds) : amount(f.value, f.unit)))))) : null;
const facts = (rows, now) => rows && rows.length ? h("dl", {class: "facts"}, rows.map(([k, v]) => h("div", null, h("dt", null, k), h("dd", {class: v && v.status ? "is-" + v.status : null}, value(v, now))))) : null;
const nothing = d => h("p", {class: "nothing"}, d.good ? statusIcon("healthy", 20) : "", h("span", null, d.empty));

const DRAW = {
  status: (d, now) => [h("div", {class: "state is-" + d.status}, mark(d.status, 44), h("div", null, h("p", {class: "words"}, d.title), d.since && d.status !== "healthy" ? h("p", {class: "dim"}, live(t => "for " + duration(Math.max(0, t - d.since)), now, "since " + when(d.since))) : "", d.text ? h("p", {class: "dim"}, d.text) : "")), facts(d.facts, now)],
  score: d => [h("div", {class: "scorebox is-" + d.status}, dial(d), h("div", null, h("p", {class: "words"}, statusIcon(d.status, 20), d.words), d.text ? h("p", {class: "dim"}, d.text) : "")), d.why.length ? h("ul", {class: "why"}, d.why.map(t => h("li", null, t))) : h("p", {class: "dim"}, "Nothing takes points away."), d.missing.length ? h("p", {class: "dim small"}, "Not measured: " + d.missing.join(", ") + ".") : ""],
  figures: (d, now) => [figures(d.figures, now), d.text ? h("p", null, d.text) : ""],
  list: (d, now) => [figures(d.figures, now), d.rows.length ? h("ul", {class: "rows"}, d.rows.map(x => h("li", null, x.icon ? icon(x.icon, 20) : mark(x.status), h("div", null, h("p", null, place(x)), x.text || x.note ? h("p", {class: "dim small"}, [x.text, x.note].filter(Boolean).join(" · ")) : ""), h("span", {class: "when"}, x.value ? value(x.value, now) : moment(x, now))))) : nothing(d), d.total > d.rows.length ? h("p", {class: "dim small more"}, `${d.rows.length} of ${d.total} are shown.`) : ""],
  bars: (d, now) => [figures(d.figures, now), d.rows.length ? h("ul", {class: "bars"}, d.rows.map(x => {
    const fill = h("i"), part = v => Math.max(0, Math.min(100, v / (d.max || 1) * 100)) + "%"; fill.style.width = part(x.value || 0);
    const top = x.top ? h("b") : ""; if (top) top.style.left = part(x.top);
    return h("li", null, h("span", {class: "name"}, x.state ? mark(x.state, 16) : x.status && x.status !== "healthy" && x.status !== "untested" ? mark(x.status, 16) : "", place(x)), h("span", {class: "amount"}, amount(x.value, d.unit)), h("span", {class: "track" + (x.status ? " is-" + x.status : "")}, fill, top), x.text || lack(x) ? h("span", {class: "dim small"}, [x.text, lack(x)].filter(Boolean).join(" · ")) : "");
  })) : nothing(d)],
  tiles: (d, now) => { const groups = [...new Set(d.tiles.map(t => t.group || ""))]; return d.tiles.length ? h("div", {class: "tilegroups"}, groups.map(g => { const some = d.tiles.filter(t => (t.group || "") === g), one = h("section", null, g ? h("h4", null, g) : "", h("ul", {class: "statetiles"}, some.map(t => h("li", {class: "is-" + t.status}, h("p", {class: "tilehead"}, mark(t.status), h("b", null, place(t))), h("p", null, t.words), t.text ? h("p", {class: "dim small"}, t.text) : "", t.share !== undefined && t.share !== null ? meter(t.share, t.status) : "", facts(t.facts, now), t.old ? h("p", {class: "old small"}, icon("snooze", 15), t.asof ? "Values from " + when(t.asof, true) : "No values yet") : "")))); one.style.flex = `${some.length} 1 ${some.length * 240}px`; return one; })) : nothing(d); },
  table: (d, now) => d.rows.length ? h("div", {class: "scroll", tabIndex: 0, role: "region", "aria-label": "Table"}, h("table", {class: "cardlike"}, h("thead", null, h("tr", null, d.head.map(t => h("th", {scope: "col"}, t)))), h("tbody", null, d.rows.map(r => h("tr", null, r.map((x, i) => h("td", {"data-label": d.head[i], class: x.status ? "is-" + x.status : null}, x.status ? mark(x.status, 16) : "", x.link ? place(x) : value(x, now)))))))) : nothing(d),
  days: d => { const lead = Array.from({length: d.weekday}, () => h("span", {class: "blank"})); return [h("p", {class: "row spread"}, h("b", null, dayText(d.month + "-1", {month: "long", year: "numeric"})), h("span", {class: "dim"}, d.uptime === null ? "" : percentText(d.uptime) + " available")), h("div", {class: "minimonth"}, ["M", "T", "W", "T", "F", "S", "S"].map(t => h("span", {class: "head", "aria-hidden": "true"}, t)), lead,
    d.days.map(x => { const words = x.future ? "still to come" : d.labels[x.status], n = Number(x.date.slice(8)); return x.future ? h("span", {class: "miniday future"}, n) : h("a", {class: `miniday is-${x.status}${x.today ? " today" : ""}`, href: "#/calendar?day=" + x.date, title: `${dayText(x.date)}: ${words}`, "aria-label": `${dayText(x.date)}: ${words}`}, n, x.status === "problem" ? h("i", {"aria-hidden": "true"}, "×") : x.status === "attention" ? h("i", {"aria-hidden": "true"}, "!") : ""); }))]; },
  actions: d => h("div", {class: "actions"}, d.actions.map(a => h("a", {class: "action", href: a.link, target: a.out ? "_blank" : null, rel: a.out ? "noopener noreferrer" : null}, icon(a.icon, 26), h("span", null, h("b", null, a.title), a.text ? h("span", {class: "dim small"}, a.text) : "")))),
  contact: d => h("div", {class: "contactlines"}, d.text ? h("p", {class: "words"}, d.text) : "", contactLines(Object.fromEntries(d.rows), 20)),
  find: d => { const field = h("input", {type: "search", placeholder: d.text, "aria-label": "Find a device", autocomplete: "off"}); return h("form", {class: "row nowrap findform", role: "search", onsubmit: ev => { ev.preventDefault(); if (field.value.trim()) location.hash = d.link + encodeURIComponent(field.value.trim()); }}, field, h("button", {class: "primary"}, "Find")); },
  text: d => h("p", {class: "pre owntext"}, d.text),
  off: d => h("div", {class: "offbox"}, h("p", null, d.text), d.link && d.button ? h("a", {class: "button", href: d.link}, d.button) : ""),
  failed: d => h("p", {class: "row nowrap start"}, statusIcon("attention", 20), h("span", null, d.text)),
};
const lack = x => x.share !== undefined && x.share !== null && x.share < .9 ? `watched ${x.share < .01 ? "less than 1" : Math.floor(x.share * 100)}% of the time` : "";
function meter(share, status) { const i = h("i"); i.style.width = Math.max(0, Math.min(100, share)) + "%"; return h("span", {class: "track is-" + status}, i); }
function dial(d) {
  const r = 42, long = Math.PI * r * 1.5, svg = s("svg", {viewBox: "0 0 100 100", class: "dial", role: "img", "aria-label": `${d.value} of 100`});
  for (const [cls, part] of [["back", 1], ["fill", d.value / 100]]) svg.append(s("circle", {class: cls, cx: 50, cy: 50, r, transform: "rotate(135 50 50)", "stroke-dasharray": `${(long * part).toFixed(1)} 400`}));
  svg.append(s("text", {x: 50, y: 58, "text-anchor": "middle"}, String(d.value)));
  return svg;
}

// --- drawings that need to know how much room there is ------------------------------------------------------------------
const nice = v => { const u = 10 ** Math.floor(Math.log10(v)); return [1, 2, 2.5, 5, 10].map(m => m * u).find(m => m >= v * .999); };
const last = points => { for (let i = points.length - 1; i >= 0; i--) if (points[i][1] !== null) return points[i][1]; return null; };
function pointer(box, svg, W, tip, move, out) {
  svg.addEventListener("pointermove", ev => { tip.hidden = false; const x = move((ev.clientX - svg.getBoundingClientRect().left) * W / svg.clientWidth); tip.style.left = Math.max(0, x + 12 + tip.offsetWidth > W ? x - tip.offsetWidth - 12 : x + 12) + "px"; });
  svg.addEventListener("pointerleave", () => { tip.hidden = true; out(); });
}
/** Up to four values over time under one scale. Nothing is drawn where nobody measured. */
function lines(box, d) {
  const W = Math.max(220, box.clientWidth), H = Math.max(84, box.clientHeight), text = v => amount(v, d.unit), all = d.series.flatMap(x => x.points.map(p => p[1])).filter(v => v !== null), most = Math.max(...all, 0);
  const max = d.unit === "%" ? Math.min(100, nice(Math.max(1, most))) : nice(Math.max(d.unit === "bit/s" ? 1000 : 1, most)), L = 14 + 7 * Math.max(...[0, .5, 1].map(f => text(max * f).length)), R = 10, T = 10, B = 24, span = Math.max(1, d.end - d.start);
  const x = t => L + (Math.min(d.end, Math.max(d.start, t)) - d.start) / span * (W - L - R), y = v => T + (1 - v / max) * (H - T - B);
  const svg = s("svg", {viewBox: `0 0 ${W} ${H}`, height: H, role: "img", "aria-label": d.series.map(q => `${q.name}: up to ${text(Math.max(...q.points.map(p => p[1] ?? 0)))}, now ${text(last(q.points))}`).join(". ")});
  for (const f of H < 150 ? [0, 1] : [0, .5, 1]) svg.append(s("line", {class: "grid", x1: L, x2: W - R, y1: y(max * f), y2: y(max * f)}), s("text", {x: L - 7, y: y(max * f) + 4, "text-anchor": "end"}, text(max * f)));
  for (const {t, text: words} of ticks(d.start, d.end, W < 420 ? 3 : 6)) if (x(t) - L > 20 && W - R - x(t) > 20) svg.append(s("text", {x: x(t), y: H - 5, "text-anchor": "middle"}, words));
  if (d.limit && d.limit <= max) svg.append(s("line", {class: "limit", x1: L, x2: W - R, y1: y(d.limit), y2: y(d.limit)}), s("text", {x: W - R, y: y(d.limit) < 18 ? y(d.limit) + 13 : y(d.limit) - 4, "text-anchor": "end"}, "warns above " + text(d.limit)));
  const dots = [];
  d.series.forEach((q, n) => {
    let path = "", before = null;
    for (const [t, v] of q.points) { if (v === null) { before = null; continue; } path += (before !== null && t - before <= (d.gap || 1e9) ? "L" : "M") + x(t).toFixed(1) + " " + y(v).toFixed(1); if (before === null) path += "h.1"; before = t; }
    svg.append(s("path", {class: "l" + (n + 1), d: path}));
    const dot = s("circle", {class: "d" + (n + 1), r: 4.5, visibility: "hidden"}); dots.push(dot);
  });
  const cross = s("line", {class: "cross", y1: T, y2: H - B, visibility: "hidden"}), tip = h("div", {class: "tip", hidden: true}), times = [...new Set(d.series.flatMap(q => q.points.map(p => p[0])))].sort((a, b) => a - b), at = d.series.map(q => new Map(q.points)); svg.append(cross, ...dots);
  if (times.length) pointer(box, svg, W, tip, px => {
    const t = times.reduce((m, q) => Math.abs(x(q) - px) < Math.abs(x(m) - px) ? q : m), pos = x(t);
    for (const [k, v] of [["x1", pos], ["x2", pos], ["visibility", "visible"]]) cross.setAttribute(k, v);
    at.forEach((m, n) => { const v = m.get(t); dots[n].setAttribute("visibility", v === null || v === undefined ? "hidden" : "visible"); if (v !== null && v !== undefined) { dots[n].setAttribute("cx", pos); dots[n].setAttribute("cy", y(v)); } });
    tip.replaceChildren(h("div", {class: "dim"}, when(t)), ...d.series.map((q, n) => h("div", null, h("i", {class: "key k" + (n + 1)}), h("b", null, at[n].get(t) === null || at[n].get(t) === undefined ? "no value" : text(at[n].get(t))), " " + q.name)));
    return pos;
  }, () => { cross.setAttribute("visibility", "hidden"); dots.forEach(e => e.setAttribute("visibility", "hidden")); });
  box.replaceChildren(svg, tip);
}
const label = r => r.label ? r.label : r.month ? dayText(r.month + "-1", {month: "short"}) : dayText(r.date, {day: "numeric", month: "short"});
/** Upright bars, one for each day, week or month. low: the scale begins just below the smallest one, and says so. */
function columns(box, d) {
  const W = Math.max(220, box.clientWidth), H = Math.max(84, box.clientHeight), n = d.rows.length, values = d.rows.map(r => r.value ?? 0), text = v => amount(v, d.unit), least = Math.min(...values), base = d.low && least > 90 ? Math.floor(Math.min(least, 99.9) * 10 - .5) / 10 : 0;
  const max = d.unit === "%" ? 100 : nice(Math.max(4, ...values)), L = 14 + 7 * Math.max(text(max).length, text(base).length), R = 6, T = 20, B = 24, room = (W - L - R) / n, wide = Math.max(3, Math.min(46, room - 2)), y = v => T + (1 - (v - base) / (max - base)) * (H - T - B), each = Math.ceil(n / Math.max(1, Math.floor((W - L) / 58)));
  const svg = s("svg", {viewBox: `0 0 ${W} ${H}`, height: H, role: "img", "aria-label": d.rows.map(r => `${label(r)}: ${text(r.value)}`).join(", ")});
  for (const v of [base, max]) svg.append(s("line", {class: "grid", x1: L, x2: W - R, y1: y(v), y2: y(v)}), s("text", {x: L - 7, y: y(v) + 4, "text-anchor": "end"}, text(v)));
  const tip = h("div", {class: "tip", hidden: true});
  // Bars begin at zero. Where the scale does not, points and a line are honest, bars are not.
  if (base) svg.append(s("path", {class: "l1", d: d.rows.map((r, i) => (i ? "L" : "M") + (L + room * (i + .5)).toFixed(1) + " " + y(r.value).toFixed(1)).join("")}));
  d.rows.forEach((r, i) => {
    const x = L + room * i + (room - wide) / 2, top = y(r.value), high = Math.max(r.value > base ? 2 : 0, H - B - top), q = Math.min(4, wide / 2, high);
    if (base) svg.append(s("circle", {class: "d1", cx: x + wide / 2, cy: top, r: 5}));
    else if (high) svg.append(s("path", {class: "column", d: `M${x} ${H - B}v${-(high - q)}q0 ${-q} ${q} ${-q}h${wide - 2 * q}q${q} 0 ${q} ${q}v${high - q}z`}));
    if (n <= 8 && room > 44) svg.append(s("text", {class: "over", x: x + wide / 2, y: Math.max(12, H - B - high - (base ? 11 : 5)), "text-anchor": "middle"}, text(r.value)));
    if ((n - 1 - i) % each === 0) svg.append(s("text", {x: x + wide / 2, y: H - 5, "text-anchor": "middle"}, label(r)));
  });
  pointer(box, svg, W, tip, px => { const i = Math.max(0, Math.min(n - 1, Math.floor((px - L) / room))), r = d.rows[i]; tip.replaceChildren(h("div", {class: "dim"}, (r.week ? "Week from " : "") + (r.label || (r.month ? dayText(r.month + "-1", {month: "long", year: "numeric"}) : dayText(r.date)))), h("b", null, text(r.value)), r.incidents !== undefined ? h("div", null, `${r.incidents} incident${r.incidents === 1 ? "" : "s"}`) : "", lack(r) ? h("div", null, lack(r)) : ""); return L + room * i; }, () => {});
  box.replaceChildren(svg, tip);
}
const CHARTS = {lines, columns};
const watcher = new ResizeObserver(all => { for (const e of all) { const f = e.target.redraw, size = Math.round(e.contentRect.width) + "x" + Math.round(e.contentRect.height); if (f && e.target.isConnected && e.contentRect.width && e.target.dataset.size !== size) { e.target.dataset.size = size; f(); } } });

/** The values of a drawing as a table, for those who would rather read them. */
function asTable(d) {
  const rows = d.shape === "columns" ? d.rows.map(r => [label(r), amount(r.value, d.unit)]) : (() => { const at = d.series.map(q => new Map(q.points)), times = [...new Set(d.series.flatMap(q => q.points.map(p => p[0])))].sort((a, b) => b - a), step = Math.ceil(times.length / 60); return times.filter((_, i) => i % step === 0).map(t => [when(t), ...at.map(m => amount(m.get(t) ?? null, d.unit))]); })();
  return h("div", {class: "scroll", tabIndex: 0, role: "region", "aria-label": "Values"}, h("table", null, h("thead", null, h("tr", null, ["Time", ...(d.shape === "columns" ? ["Value"] : d.series.map(q => q.name))].map(t => h("th", {scope: "col"}, t)))), h("tbody", null, rows.map(r => h("tr", null, r.map(c => h("td", null, c)))))));
}

/** What stands inside of a card. tabled: show the values of a drawing as a table. */
export function content(d, now, tabled) {
  if (!(d.shape in CHARTS)) return [(DRAW[d.shape] || DRAW.failed)(d, now)].flat(4).filter(Boolean);
  if (d.shape === "columns" && !d.rows.length) return [nothing(d)];
  const box = h("div", {class: "chart fit"}), many = d.series && d.series.length > 1;
  box.redraw = () => CHARTS[d.shape](box, d); watcher.observe(box);
  return [figures(d.figures, now), many ? h("ul", {class: "legend"}, d.series.map((q, n) => h("li", null, h("i", {class: "key k" + (n + 1)}), q.name, d.figures && d.figures.length ? "" : h("b", null, amount(last(q.points), d.unit))))) : "", tabled ? asTable(d) : box].filter(Boolean);
}
export const isChart = d => !!d && d.shape in CHARTS;
/** Below the content: which time it is about, and how old the values are when they are not from now. */
export function foot(d, now) {
  const late = d.asof && now - d.asof > 900, words = [d.note, d.text && isChart(d) ? d.text : ""].filter(Boolean).join(" · ");
  return words || late || d.trouble ? h("p", {class: "cardfoot"}, late || d.trouble ? h("span", {class: "old"}, icon("snooze", 15), (d.trouble ? "The connection does not work now. " : "") + (d.asof ? "Values from " + when(d.asof, true) : "")) : "", words) : null;
}
