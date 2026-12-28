// One terminal on the page: xterm.js, its colors and its search. The program comes from this server and is loaded only here.
import {h} from "/api.js";
import {store, stored} from "/frame.js";

const ansi = (black, red, green, yellow, blue, magenta, cyan, white, ...bright) => ({black, red, green, yellow, blue, magenta, cyan, white, brightBlack: bright[0], brightRed: bright[1], brightGreen: bright[2], brightYellow: bright[3], brightBlue: bright[4], brightMagenta: bright[5], brightCyan: bright[6], brightWhite: bright[7]});
const DARK = ansi("#1b2636", "#ff8b87", "#55c97e", "#f0b340", "#6aa9f7", "#c0a2f7", "#4fc3b8", "#dfe5ee", "#74829a", "#ffaba8", "#83e7bc", "#ffd080", "#9cc6fb", "#d9c6fb", "#83dcd3", "#ffffff");
const LIGHT = ansi("#0f1c33", "#b72a2a", "#137a3d", "#8f5700", "#1b5fc1", "#6b3fb5", "#0b7a75", "#52607a", "#59667a", "#9a1f1f", "#0e6331", "#744700", "#154c9b", "#563292", "#085f5b", "#0f1c33");
export const THEMES = {
  netmedic: ["NetMedic dark", {background: "#0b1424", foreground: "#dfe5ee", cursor: "#6aa9f7", selectionBackground: "#2d5487", ...DARK}],
  light: ["NetMedic light", {background: "#ffffff", foreground: "#0f1c33", cursor: "#1b5fc1", selectionBackground: "#b9d3f5", ...LIGHT}],
  black: ["High contrast", {background: "#000000", foreground: "#ffffff", cursor: "#ffff00", selectionBackground: "#3a5fae", ...DARK, black: "#000000", white: "#ffffff"}],
  green: ["Green on black", {background: "#06120a", foreground: "#7df0a0", cursor: "#7df0a0", selectionBackground: "#1f5a33", ...DARK}],
  solarized: ["Solarized dark", {background: "#002b36", foreground: "#93a1a1", cursor: "#93a1a1", selectionBackground: "#0f4a59", ...ansi("#073642", "#dc322f", "#859900", "#b58900", "#268bd2", "#d33682", "#2aa198", "#eee8d5", "#586e75", "#cb4b16", "#859900", "#b58900", "#268bd2", "#6c71c4", "#2aa198", "#fdf6e3")}],
};
const views = new Set();
export const prefs = {
  size: () => { const n = Number(stored("term-size")); return n >= 9 && n <= 28 ? n : 14; },
  theme: () => THEMES[stored("term-theme")] ? stored("term-theme") : "netmedic",
  again: () => stored("term-again") !== "off",          // connect again by itself after a lost connection
  set(key, value) { store("term-" + key, String(value)); for (const v of views) v.dress(); },
};

// The security policy of this page forbids style elements and style attributes in the text of a page, and it stays that way.
// xterm.js makes both. So it gets a document that hands them to the browser as objects, which the policy allows.
function sheet() {
  const e = Document.prototype.createElement.call(document, "span"), rules = new CSSStyleSheet();
  e.hidden = true;
  document.adoptedStyleSheets = [...document.adoptedStyleSheets, rules];
  Object.defineProperty(e, "textContent", {set: text => rules.replaceSync(text), get: () => ""});
  e.remove = () => { document.adoptedStyleSheets = document.adoptedStyleSheets.filter(s => s !== rules); Element.prototype.remove.call(e); };
  return e;
}
function make(tag, ...more) {
  if (tag === "style") return sheet();
  const e = Document.prototype.createElement.call(document, tag, ...more);
  if (tag === "span") e.setAttribute = (k, v) => { if (k === "style") e.style.cssText = v; else Element.prototype.setAttribute.call(e, k, v); };
  return e;
}
const strict = () => new Proxy(document, {get(real, k) { if (k === "createElement") return make; const v = Reflect.get(real, k, real); return typeof v === "function" ? v.bind(real) : v; }, set(real, k, v) { real[k] = v; return true; }});

let parts = null;
function load() {
  if (!parts) {
    if (!document.querySelector('link[href="/xterm.css"]')) document.head.append(h("link", {rel: "stylesheet", href: "/xterm.css"}));
    parts = Promise.all(["/xterm.mjs", "/xterm-fit.mjs", "/xterm-search.mjs", "/xterm-links.mjs"].map(p => import(p))).then(all => Object.assign({}, ...all));
    parts.catch(() => { parts = null; });
  }
  return parts;
}
const follow = (ev, address) => { if ((ev.ctrlKey || ev.metaKey) && /^https?:\/\//i.test(address)) window.open(address, "_blank", "noopener,noreferrer"); };

/** A terminal in `box`. typed: what to do with input, or null if it only shows something. sized(rows, cols): the size has changed. leave: where the keyboard goes with Shift+F6. */
export async function terminal(box, {label, typed = null, sized = () => {}, leave = () => {}, find = () => {}, paste = () => {}}) {
  const {Terminal, FitAddon, SearchAddon, WebLinksAddon} = await load();
  const term = new Terminal({documentOverride: strict(), allowProposedApi: true, scrollback: 20000, convertEol: !typed, disableStdin: !typed, cursorBlink: !!typed, cursorInactiveStyle: typed ? "outline" : "none", minimumContrastRatio: 4.5, macOptionIsMeta: true, screenReaderMode: stored("term-reader") === "on",
    fontFamily: 'ui-monospace, "Cascadia Mono", "SF Mono", Menlo, Consolas, "DejaVu Sans Mono", monospace', fontSize: prefs.size(), theme: THEMES[prefs.theme()][1], linkHandler: {activate: follow}});
  const fit = new FitAddon(), search = new SearchAddon();
  term.loadAddon(fit); term.loadAddon(search); term.loadAddon(new WebLinksAddon(follow));
  document.createElement = make;                         // while it is being built, its scroll bar asks the real document
  try { term.open(box); } finally { delete document.createElement; }
  term._core._renderService._renderer.value._rowFactory._document = strict();          // it asks the real document for each piece of colored text; tests/browser_terminal.mjs notices if a new version changes this
  term.textarea.setAttribute("aria-label", `${label}. Shift+F6 leaves the terminal.`);
  if (!typed) term.write("\x1b[?25l");
  term.attachCustomKeyEventHandler(ev => {
    const key = ev.key.toLowerCase(), both = ev.ctrlKey && ev.shiftKey && !ev.altKey, act = f => { ev.preventDefault(); if (ev.type === "keydown") f(); return false; };
    if (ev.shiftKey && ev.key === "F6") return act(leave);
    if (both && key === "f") return act(find);
    if (both && key === "c") return act(() => { if (term.hasSelection()) navigator.clipboard?.writeText(term.getSelection()).catch(() => {}); });
    if (both && key === "v" && typed) return act(paste);
    if (!typed) return !["Tab", "Escape"].includes(ev.key);          // nothing to type here: the keys belong to the page
    return true;
  });
  box.addEventListener("keydown", ev => { if (typed) ev.stopPropagation(); });          // the shortcuts of the page rest while somebody types here
  if (typed) term.onData(typed);
  let late, told = "";
  const tell = () => { const now = term.rows + "x" + term.cols; if (now !== told) { told = now; sized(term.rows, term.cols); } };
  const refit = () => { if (box.clientWidth > 20 && box.clientHeight > 20) { try { fit.fit(); } catch { return; } clearTimeout(late); late = setTimeout(tell, 120); } };          // a hidden tab keeps its size
  const watch = new ResizeObserver(() => requestAnimationFrame(refit));
  watch.observe(box); refit();
  const view = {term, search, refit,
    dress() { term.options.fontSize = prefs.size(); term.options.theme = THEMES[prefs.theme()][1]; box.style.backgroundColor = THEMES[prefs.theme()][1].background; refit(); },
    text() {
      const b = term.buffer.active, out = [];
      for (let i = 0; i < b.length; i++) { const l = b.getLine(i), t = l.translateToString(true); if (l.isWrapped && out.length) out[out.length - 1] += t; else out.push(t); }
      return out.join("\n").trimEnd() + "\n";
    },
    /** The line with the cursor, as the device shows it. A password is not on it, because devices do not show it. */
    line() {
      const b = term.buffer.active; let y = b.baseY + b.cursorY, t = "";
      while (y > 0 && b.getLine(y)?.isWrapped) y--;
      for (; y <= b.baseY + b.cursorY; y++) t += b.getLine(y)?.translateToString(true) || "";
      return t;
    },
    end() { views.delete(view); watch.disconnect(); clearTimeout(late); term.dispose(); }};
  views.add(view); view.dress();
  return view;
}

/** Give a file to whoever sits here. */
export function save(name, content, type) {
  const href = URL.createObjectURL(new Blob([content], {type}));
  const a = h("a", {href, download: name}); document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(href), 4000);
}
export const fileName = (what, end) => { const d = new Date(), two = n => String(n).padStart(2, "0"); return `netmedic-${String(what).replace(/[^\w.-]+/g, "-").slice(0, 50)}-${d.getFullYear()}${two(d.getMonth() + 1)}${two(d.getDate())}-${two(d.getHours())}${two(d.getMinutes())}.${end}`; };

// --- a pane: a line with the state and the tools, the search, and the terminal below --------------------------------------------------

export const clean = text => String(text).replace(/[\x00-\x1f\x7f-\x9f]/g, " ");
export const clock = seconds => { const t = Math.max(0, Math.floor(seconds)), two = n => String(n).padStart(2, "0"); return (t >= 3600 ? Math.floor(t / 3600) + ":" : "") + two(Math.floor(t / 60) % 60) + ":" + two(t % 60); };

/** Everything around a terminal that all kinds of panes have. bench: the workspace. Returns {box, body, head, over, state(text, look), open(options)}. */
export function around(bench, pane, {kind, extra = [], download}) {
  const dot = h("i", {class: "tw-dot", "aria-hidden": "true"}), words = h("span", {role: "status"}), time = h("span", {class: "tw-time dim"}), tools = h("div", {class: "tw-tools", role: "toolbar", "aria-label": "Tools of this terminal"}), over = h("div", {class: "tw-over"}), body = h("div", {class: "tw-screen"}), count = h("span", {class: "dim small", role: "status"});
  const field = h("input", {type: "search", "aria-label": "Search in this terminal", placeholder: "Search", autocomplete: "off", spellcheck: false}), look = {decorations: {matchBackground: "#7a5b00", matchOverviewRuler: "#f0b340", activeMatchBackground: "#b35c00", activeMatchColorOverviewRuler: "#ff8b87"}};
  const next = back => { if (field.value) pane.view.search[back ? "findPrevious" : "findNext"](field.value, look); else { pane.view.search.clearDecorations(); count.textContent = ""; } };
  const finder = h("div", {class: "tw-find", hidden: true}, field, count, bench.tool("Previous match", "up", () => next(true)), bench.tool("Next match", "down", () => next(false)), bench.tool("Close the search", "close", () => close()));
  const close = () => { finder.hidden = true; pane.view.search.clearDecorations(); pane.focus(); }, find = () => { finder.hidden = false; field.focus(); field.select(); };
  field.addEventListener("input", () => next(false));
  field.addEventListener("keydown", ev => { if (ev.key === "Enter") { ev.preventDefault(); next(ev.shiftKey); } else if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); close(); } });
  const box = h("section", {class: "tw-pane", "data-kind": kind, "aria-label": pane.title()}, h("div", {class: "tw-head"}, h("span", {class: "tw-state"}, dot, words, time), tools), over, finder, body);
  box.addEventListener("focusin", () => { if (bench.panes.current() !== pane) bench.panes.pick(pane, false); });
  box.addEventListener("pointerdown", () => { if (bench.panes.current() !== pane) setTimeout(() => bench.panes.pick(pane, false)); });
  tools.append(...extra, bench.tool("Search (Ctrl+Shift+F)", "search", find), bench.tool("Copy the selection, or everything", "copy", ev => bench.copy(pane.view.term.getSelection() || pane.view.text(), ev.currentTarget)),
    bench.tool("Clear", "trash", () => { pane.view.term.clear(); if (pane.cleared) pane.cleared(); }), bench.tool("Download as text", "download", download), bench.tool("Split: next to it", "splitright", () => bench.panes.split(pane, true)), bench.tool("Split: below it", "splitdown", () => bench.panes.split(pane, false)), bench.tool("Close", "close", () => bench.panes.remove(pane)));
  return {box, body, over, tools, find, time,
    state(text, look = "") { words.textContent = text; dot.className = "tw-dot" + (look ? " tw-" + look : ""); },
    async open(options) {
      pane.view = await terminal(body, {label: pane.title(), leave: () => tools.querySelector("button").focus(), find, ...options});
      pane.view.search.onDidChangeResults(r => { count.textContent = !field.value ? "" : r.resultCount ? `${r.resultIndex + 1} of ${r.resultCount}` : "Nothing found"; });
      return pane.view;
    }};
}
