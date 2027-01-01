// Talking to the server, building elements, and what the pages share.
// Everything shown may come from the network under test, so text is only ever set with textContent.
import {icon} from "/icons.js";

export const state = {me: null, commands: {}, groups: [], favorites: [], leave: () => {}, expired: () => {}, again: () => {}, glossary: null, mode: "simple", brand: null};
export const $ = id => document.getElementById(id);
export function h(tag, props, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "class") e.className = v;
    else if (k in e && k !== "list" && k !== "form") e[k] = v;
    else e.setAttribute(k, v);
  }
  e.append(...kids.flat(3).filter(k => k !== null && k !== undefined && k !== false && k !== ""));
  return e;
}
export function s(tag, attrs, ...kids) {
  const e = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs || {})) if (v !== null && v !== undefined && v !== false) e.setAttribute(k, v);
  e.append(...kids.filter(k => k !== null && k !== undefined));
  return e;
}
/** How many answers the page is still waiting for. */
export const waiting = {count: 0};
export async function api(path, options = {}) {
  waiting.count++;
  try { return await ask(path, options); } finally { waiting.count--; }
}
async function ask(path, options) {
  const init = {method: options.method || (options.body || options.file ? "POST" : "GET"), headers: {}, credentials: "same-origin"};
  if (init.method !== "GET") init.headers["X-Netmedic"] = "1";
  if (options.file) init.body = options.file;
  else if (init.method === "POST") init.body = JSON.stringify(options.body || {});
  const silent = () => Object.assign(new Error("The NetMedic server does not answer. Check your connection to it."), {offline: true});
  let r, data, late = null;
  if (options.patience) { const c = new AbortController(); init.signal = c.signal; late = setTimeout(() => c.abort(), options.patience); }   // a server that hangs is as bad as one that is off
  try {
    try { r = await fetch(path, init); } catch { throw silent(); }
    data = options.text ? await r.text() : await r.json().catch(() => { if (init.signal && init.signal.aborted) throw silent(); return {}; });
  } finally { clearTimeout(late); }
  if (r.status === 401 && !path.startsWith("/api/login")) { state.expired(); throw Object.assign(new Error("Please sign in"), {status: 401}); }
  if (!r.ok) {
    let text = data.error;
    if (options.text) try { text = JSON.parse(data).error; } catch { text = ""; }
    if (data.must) state.again();                 // the rules have changed: something has to be done first
    throw Object.assign(new Error(upper(text) || "Error " + r.status), {status: r.status, again: !!data.again});
  }
  return data;
}
export const can = what => !!state.me && state.me.can.includes(what);
export const advanced = () => state.mode === "advanced" && can("tools");
/** Technician mode shows details when they are asked for; it changes what is shown first, never what somebody may do. */
export const technician = () => state.mode === "technician" && can("tools");

const unfolded = new Set();
/** A technical detail: always there in Advanced mode, one click away in Technician mode, and left out in Simple mode. */
export const technicalLine = text => !text ? null : advanced() ? h("p", {class: "dim small"}, upper(text)) : technician() ? h("details", {class: "techline", open: unfolded.has(text), ontoggle: ev => { if (ev.target.open) unfolded.add(text); else unfolded.delete(text); }}, h("summary", null, "Technical details"), h("p", {class: "dim small"}, upper(text))) : null;

// --- words and numbers
export const size = n => { for (const u of ["B", "KiB", "MiB", "GiB", "TiB"]) { if (n < 1024 || u === "TiB") return (u === "B" ? n : n.toFixed(1)) + " " + u; n /= 1024; } };
export const bits = n => { for (const u of ["bit/s", "kbit/s", "Mbit/s", "Gbit/s"]) { if (n < 1000 || u === "Gbit/s") return (n < 10 && u !== "bit/s" ? n.toFixed(1) : Math.round(n)) + " " + u; n /= 1000; } };
export const msText = v => v === null || v === undefined ? "–" : (v < 10 ? v.toFixed(1) : Math.round(v)) + " ms";
const pad = n => String(n).padStart(2, "0");
/** A time in the zone and format that the administrator chose; without a choice, those of this browser. */
export function when(t, short) {
  if (!t) return "–";
  const d = new Date(t * 1000), {timezone, time_format: format} = state.me ? state.me.settings : {}, zone = timezone ? {timeZone: timezone} : {};
  try {
    const day = x => x.toLocaleDateString("en-CA", zone), today = day(d) === day(new Date());
    if (format === "local" || !format) return (today && short ? "" : d.toLocaleDateString(undefined, zone) + " ") + d.toLocaleTimeString(undefined, zone);
    const p = Object.fromEntries(new Intl.DateTimeFormat("en-US", {...zone, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: format === "12", ...(format === "24" ? {hourCycle: "h23"} : {})}).formatToParts(d).map(x => [x.type, x.value]));
    const time = `${p.hour}:${p.minute}:${p.second}`;
    return (today && short ? "" : format === "12" ? `${p.month}/${p.day}/${p.year} ` : `${p.year}-${p.month}-${p.day} `) + time + (format === "12" ? " " + p.dayPeriod : "");
  } catch { return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`; }
}
export function ago(t, now) {
  const x = Math.max(0, now - t);
  return x < 60 ? "just now" : x < 3600 ? Math.floor(x / 60) + " min ago" : x < 86400 ? Math.floor(x / 3600) + " h ago" : Math.floor(x / 86400) + (x < 172800 ? " day ago" : " days ago");
}
export const lasted = x => x < 60 ? x.toFixed(x < 10 ? 1 : 0) + " s" : x < 3600 ? Math.floor(x / 60) + " min " + Math.floor(x % 60) + " s" : Math.floor(x / 3600) + " h " + Math.floor(x % 3600 / 60) + " min";
/** How long something lasted, in words that are short and exact enough: 45 s, 12 min, 3 h 20 min, 2 days 4 h. */
export const duration = x => x < 60 ? Math.round(x) + " s" : x < 3600 ? Math.round(x / 60) + " min" : x < 86400 ? Math.floor(x / 3600) + " h" + (x % 3600 >= 60 ? " " + Math.floor(x % 3600 / 60) + " min" : "") : plural(Math.floor(x / 86400), "day") + (x % 86400 >= 3600 ? " " + Math.floor(x % 86400 / 3600) + " h" : "");
/** Availability. It is never rounded up to 100% when something was missing. */
export const percentText = v => v === null || v === undefined ? "–" : v === 100 ? "100%" : (v > 99.99 ? Math.floor(v * 1000) / 1000 : Math.floor(v * 100) / 100) + "%";
/** An availability is worth only as much as the time that was watched: say so when a good part of it is missing. */
export const shareText = v => v === null || v === undefined || v >= .9 ? "" : `watched ${v < .01 ? "less than 1" : Math.floor(v * 100)}% of the time`;
export const upper = t => t ? t[0].toUpperCase() + t.slice(1) : "";
export const plural = (n, word) => `${n} ${n === 1 ? word : word.replace(/([^aeiou])y$/, "$1ie") + "s"}`;

// --- small pieces that every page uses
const LABEL = {healthy: "Healthy", attention: "Attention Needed", problem: "Problem Detected", incomplete: "Incomplete", running: "Running", stopped: "Stopped", unable: "Unable to Run", untested: "Not Tested", waiting: "Waiting", done: "Completed", skipped: "Skipped"};
export const statusText = x => LABEL[x] || x;
export const statusIcon = (x, size = 20) => icon(x === "done" ? "healthy" : x === "skipped" ? "untested" : x, size);
export const badge = x => h("span", {class: "badge " + x}, statusIcon(x, 16), statusText(x));
/** While something is on its way, when there is nothing, and when something went wrong: the same on every page. */
export const loading = (text = "Loading…") => h("p", {class: "loading"}, icon("running", 20), text);
export const empty = (pic, title, text, ...more) => h("div", {class: "emptybox"}, icon(pic, 32), h("b", null, title), text && h("p", null, text), more.length ? h("div", {class: "row"}, more) : null);
export const failure = (e, again) => h("div", {class: "failure", role: "alert"}, h("p", {class: "error"}, e.message), h("p", null, e.offline ? "NetMedic may be starting again, or the way to it is interrupted. The page goes on by itself as soon as it answers." : "What you see may not be complete."), again && h("div", {class: "row"}, button("Try again", "again", again)));
export const errorLine = () => h("p", {class: "error", role: "alert"});
export const button = (text, name, onclick, props = {}) => h("button", {type: "button", onclick, ...props}, name && icon(name, 18), h("span", null, text));
export const linkButton = (text, name, href, props = {}) => h("a", {class: "button", href, ...props}, name && icon(name, 18), h("span", null, text));
export async function copy(text, b) {
  let ok = true;
  try { await navigator.clipboard.writeText(text.trim()); }
  catch {                                         // the clipboard API is missing on plain http
    const t = h("textarea", {value: text.trim(), class: "offscreen", "aria-hidden": "true"}); document.body.append(t); t.select(); ok = document.execCommand("copy"); t.remove(); b.focus();
  }
  const span = b.querySelector("span") || b, old = b.dataset.label || span.textContent;
  b.dataset.label = old; span.textContent = ok ? "Copied" : "Copying failed"; say(span.textContent);
  setTimeout(() => { span.textContent = old; }, 1800);
}
const zoneOf = () => state.me && state.me.settings.timezone ? {timeZone: state.me.settings.timezone} : {};
/** Labels for a time axis: whole hours or days of the reader's clock. Returns [{t, text}]. */
export function ticks(start, end, most) {
  const options = zoneOf(), fmt = new Intl.DateTimeFormat("en-US", {...options, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23"});
  const shift = t => { const p = Object.fromEntries(fmt.formatToParts(new Date(t * 1000)).map(x => [x.type, Number(x.value)])); return Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second) / 1000 - Math.floor(t); };
  const step = [300, 900, 1800, 3600, 10800, 21600, 43200, 86400, 172800, 432000, 864000, 1209600, 2592000].find(x => (end - start) / x <= most) || 5184000, out = [], hour12 = state.me && state.me.settings.time_format;
  for (let k = Math.ceil((start + shift(start)) / step); ; k++) {
    let t = k * step - shift(start); t = k * step - shift(t);
    if (t > end) return out;
    const d = new Date(t * 1000);
    if (t >= start) out.push({t, text: step < 86400 ? d.toLocaleTimeString(undefined, {...options, hour: "numeric", minute: "2-digit", ...(hour12 === "12" ? {hour12: true} : hour12 === "24" ? {hourCycle: "h23"} : {})}) : d.toLocaleDateString(undefined, {...options, month: "short", day: "numeric"})});
  }
}
/** Tell screen readers something that others see by itself. */
export function say(text) { const live = $("live"); live.textContent = ""; setTimeout(() => { live.textContent = text; }, 50); }
/** A second click confirms: no dialog to get used to, and no accident. */
export function confirmButton(text, sure, action, props = {}) {
  const b = h("button", {type: "button", class: "danger", onclick: () => {
    if (b.dataset.sure) { delete b.dataset.sure; b.textContent = text; action(); }
    else { b.dataset.sure = "1"; b.textContent = sure; setTimeout(() => { if (b.dataset.sure) { delete b.dataset.sure; b.textContent = text; } }, 5000); }
  }, ...props}, text);
  return b;
}
export function table(headers, rows, props = {}) {
  return h("div", {class: "scroll", tabIndex: 0, role: "region", "aria-label": props.label || "Table"}, h("table", {class: "cardlike " + (props.class || "")}, headers && h("thead", null, h("tr", null, headers.map(x => h("th", {scope: "col", class: x.num ? "num" : null, "aria-sort": x.sort || null}, x.onsort ? h("button", {type: "button", class: "sort", onclick: x.onsort, title: "Sort by " + x.text}, x.text, h("span", {"aria-hidden": "true"}, {ascending: " ▲", descending: " ▼"}[x.sort] || "")) : x.text ?? x)))),
    h("tbody", null, rows.map(r => h("tr", null, r.map((c, i) => c instanceof HTMLTableCellElement ? c : h("td", {"data-label": headers ? headers[i].text ?? headers[i] : null, class: headers && headers[i].num ? "num" : null}, c instanceof Node || Array.isArray(c) ? c : String(c ?? "–"))))))));
}
/** Put new content into a box that redraws itself, and leave the keyboard where it was. */
export function redraw(box, ...kids) {
  const all = () => [...box.querySelectorAll("a, button, input, select, summary, textarea")], at = box.contains(document.activeElement) ? all().indexOf(document.activeElement) : -1;
  box.replaceChildren(...kids.flat(3).filter(k => k !== null && k !== undefined && k !== false && k !== ""));
  if (at >= 0) { const e = all()[at]; if (e) e.focus({preventScroll: true}); }
}
/** Is this connection turned on, and may this person see it? */
export const linked = name => !!state.me && (state.me.links || []).includes(name);
/** The list of devices, and what other systems know about them. */
export const deviceTabs = here => can("devices") ? h("nav", {class: "tabs", "aria-label": "Devices"}, [["devices", "In the network"], ["addresses", "Addresses"], ["phones", "Phones"], ["glpi", "GLPI"], ["netbox", "NetBox"]].filter(([k]) => ["devices", "addresses", "phones"].includes(k) || linked(k)).map(([page, text]) => h("a", {href: "#/" + page, "aria-current": page === here ? "page" : null}, text))) : null;
/** Which other systems know a device. */
const MARKS = {meraki: ["wifi", "Cisco Meraki"], glpi: ["healthy", "GLPI Verified"], netbox: ["healthy", "NetBox Verified"], zabbix: ["pulse", "Zabbix Monitored"], snmp: ["local", "SNMP Enabled"], desk: ["mail", "Zoho Desk Ticket"]};
export function marks(list) {
  const known = Array.isArray(list) ? list.filter(k => typeof k === "string" && Object.prototype.hasOwnProperty.call(MARKS, k)) : [];
  return known.length ? h("span", {class: "marks"}, known.map(k => {
    const [pic, text] = MARKS[k];
    return h("span", {class: "badge", "data-mark": k}, icon(pic, 15), text);
  })) : null;
}
/** The pages about the monitoring belong together. */
export const monitorTabs = here => h("nav", {class: "tabs", "aria-label": "Monitoring"}, [["monitor", "Now"], can("incidents") && ["outages", "Outages"], ["incidents", "Incidents"], ["warnings", "Early warnings"], ["calendar", "Calendar"], ["changes", "What Changed?"], (linked("wazuh") || can("connections")) && can("technical details") && ["wazuh", "Wazuh"], linked("zabbix") && can("technical details") && ["zabbix", "Zabbix"], linked("traps") && can("devices") && ["traps", "Traps"], linked("logs") && can("devices") && can("technical details") && ["logs", "Logs"], linked("traffic") && can("devices") && can("technical details") && ["traffic", "Traffic"], linked("desk") && can("technical details") && ["tickets", "Tickets"]].filter(x => x && (!state.me || state.me.here || ["incidents", "calendar"].includes(x[0]))).map(([p, t]) => h("a", {href: "#/" + p, "aria-current": p === here ? "page" : null}, t)));
// Fields of a form: each gives [the element, the element with its label and help].
export const input = (id, label, value, help, props = {}) => { const e = h(props.rows ? "textarea" : "input", {id, value, autocomplete: "off", spellcheck: false, "aria-describedby": help ? id + "-help" : null, ...props}); return [e, h("div", {class: "field"}, h("label", {htmlFor: id}, label), e, help && h("small", {id: id + "-help"}, help))]; };
export const choose = (id, label, options, now, help) => { const e = h("select", {id, "aria-describedby": help ? id + "-help" : null}, options.map(([v, t]) => h("option", {value: v, selected: v === now}, t))); return [e, h("div", {class: "field"}, h("label", {htmlFor: id}, label), e, help && h("small", {id: id + "-help"}, help))]; };
export const check = (id, label, on, help) => { const e = h("input", {type: "checkbox", id, checked: on, "aria-describedby": help ? id + "-help" : null}); return [e, h("div", {class: "check"}, e, h("label", {htmlFor: id}, label), help && h("small", {id: id + "-help"}, help))]; };
/** A day such as 2027-01-15 in words. */
export const dayText = (date, options = {weekday: "long", day: "numeric", month: "long", year: "numeric"}) => { const [y, m, d] = date.split("-").map(Number); return new Date(y, m - 1, d || 1).toLocaleDateString(undefined, options); };
export const queryText = values => { const q = new URLSearchParams(Object.entries(values).filter(([, v]) => v !== "" && v !== null && v !== undefined && v !== 0 && v !== false)).toString(); return q ? "?" + q : ""; };
/** Earlier and later pages of a long list. */
export const pager = (d, go) => d.pages > 1 ? h("div", {class: "row"}, h("button", {type: "button", disabled: d.page < 1, onclick: () => go(d.page - 1)}, "Newer"), h("span", {class: "dim"}, `Page ${d.page + 1} of ${d.pages}`), h("button", {type: "button", disabled: d.page + 1 >= d.pages, onclick: () => go(d.page + 1)}, "Older")) : null;
export async function solve(request) {
  const job = await api("/api/solve", {body: request});
  location.hash = "#/job/" + job.id + (request.then ? "?then=" + request.then : "");
  return job;
}

/** Run `job` now and then every `ms`, and at once when somebody comes back to this tab. A tab in the background loads once and then rests. */
export function poll(job, ms, failed) {
  let timer, going = true, busy = false, first = true;
  async function tick() {
    if (!going || busy) return;
    clearTimeout(timer);
    if (first || !document.hidden) {
      first = false; busy = true;
      try { await job(() => going); } catch (e) { if (going) failed(e); }
      busy = false;
    }
    if (going) timer = setTimeout(tick, ms);
  }
  const back = () => { if (!document.hidden) tick(); };
  document.addEventListener("visibilitychange", back);
  tick();
  return () => { going = false; clearTimeout(timer); document.removeEventListener("visibilitychange", back); };
}
