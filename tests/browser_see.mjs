// Can everything be read? Runs inside the page (so no backticks in here): the contrast of every text against what is
// really behind it, in the light and in the dark theme, and texts that lie on top of each other.
export const SEE = `
const seen = [], doc = document.documentElement, before = doc.dataset.theme;
const parse = s => { const m = s.match(/[\\d.]+/g); if (!m) return [0, 0, 0, 0]; const v = m.map(Number); return s.startsWith("color(srgb") ? [v[0] * 255, v[1] * 255, v[2] * 255, v[3] ?? 1] : [v[0], v[1], v[2], v[3] ?? 1]; };
const over = (a, b) => { const n = a[3] + b[3] * (1 - a[3]); return n ? [0, 1, 2].map(i => (a[i] * a[3] + b[i] * b[3] * (1 - a[3])) / n).concat(n) : [0, 0, 0, 0]; };
const light = c => { const [r, g, b] = c.slice(0, 3).map(x => { x /= 255; return x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4; }); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
const ratio = (a, b) => { const x = light(a), y = light(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
const texts = [], walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
for (let n; (n = walk.nextNode());) {
  const e = n.parentElement;
  if (!n.data.trim() || !e || e.closest("script, style, option, .offscreen, #skip, [hidden], dialog:not([open])") || !e.getClientRects().length || !e.checkVisibility() || e.closest("details:not([open])") && !e.closest("summary")) continue;
  const css = getComputedStyle(e); if (css.visibility !== "visible") continue;
  const r = document.createRange(); r.selectNodeContents(n); const boxes = [...r.getClientRects()].filter(b => b.width > 1 && b.height > 1); if (boxes.length) texts.push([e, n.data.trim().slice(0, 40), boxes]);
}
for (const theme of ["light", "dark"]) {
  doc.dataset.theme = theme; await wait(260);
  const known = new Map(), behind = e => {
    if (known.has(e)) return known.get(e);
    const css = getComputedStyle(e); let c = parse(css.backgroundColor); if (css.backgroundImage !== "none") c = [0, 0, 0, -1];
    const up = c[3] >= 1 || c[3] < 0 ? c : over(c, e.parentElement ? behind(e.parentElement) : [255, 255, 255, 1]); known.set(e, up); return up;
  };
  for (const [e, text] of texts) {
    if (e.closest("button:disabled, [aria-disabled=true], fieldset:disabled, .paper, .reportpaper, .mapsvg, svg") || !/[\\p{L}\\p{N}]/u.test(text)) continue;
    const css = getComputedStyle(e), back = behind(e); if (back[3] < 0) continue;
    let dim = 1; for (let x = e; x; x = x.parentElement) dim *= Number(getComputedStyle(x).opacity);
    const ink = parse(css.color); ink[3] *= dim; const size = parseFloat(css.fontSize), big = size >= 24 || size >= 18.6 && Number(css.fontWeight) >= 700, got = ratio(over(ink, back), back);
    if (got < (big ? 3 : 4.5) - 0.02) seen.push(theme + ": hard to read (" + got.toFixed(1) + " to 1): " + e.tagName + "." + (e.className.baseVal ?? e.className) + " " + text);
  }
}
doc.dataset.theme = before;
// What lies in a box of its own with a background covers what is behind it: an open menu, a panel at the side.
const flat = texts.filter(([e]) => !e.closest("svg, .scroll, #finder, dialog")).flatMap(([e, text, boxes]) => boxes.map(b => ({e, text, l: b.left, r: b.right, t: b.top + b.height * 0.2, b: b.bottom - b.height * 0.2}))).filter(b => { for (let x = b.e; x && x !== document.body; x = x.parentElement) { const css = getComputedStyle(x); if (css.position === "fixed" || css.position === "sticky" || css.position === "absolute" && parse(css.backgroundColor)[3] === 1) return false; if (css.overflowY !== "visible" || css.overflowX !== "visible") { const r = x.getBoundingClientRect(); if (b.t >= r.bottom - 2 || b.b <= r.top + 2 || b.l >= r.right - 2 || b.r <= r.left + 2) return false; } } return true; }).sort((a, b) => a.t - b.t);
for (let i = 0; i < flat.length; i++) for (let j = i + 1; j < flat.length && flat[j].t < flat[i].b; j++) {
  const a = flat[i], b = flat[j]; if (a.e === b.e || a.e.contains(b.e) && a.text === b.text) continue;
  if (Math.min(a.r, b.r) - Math.max(a.l, b.l) > 3 && Math.min(a.b, b.b) - Math.max(a.t, b.t) > 2) seen.push("text on text: " + a.text + " / " + b.text);
}
return [...new Set(seen)].slice(0, 8);`;
