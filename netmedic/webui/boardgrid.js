// The widgets of a dashboard side by side, and one request for all of them. The dashboards and the wallboards use it.
import {h, loading, poll, redraw, upper, when} from "/api.js";
import {icon} from "/icons.js";
import {content, foot, isChart} from "/widgets.js";

/** A soft edge shows that a card holds more than there is room for. */
const more = b => b.classList.toggle("more", b.scrollHeight - b.scrollTop - b.clientHeight > 6), walls = new WeakMap(), rooms = new ResizeObserver(all => { for (const e of all) { more(e.target); unseen(walls.get(e.target)); } });
/** On a wall nobody can scroll, so there the head of a card says how many entries it has no room for. The reasons of a score are not entries. */
function unseen(c) {
  const edge = c && c.body.getBoundingClientRect(); if (!edge || !edge.height) return;
  const n = [...c.body.querySelectorAll("ul:not(.why) > li, tbody tr")].filter(e => { const r = e.getBoundingClientRect(); return r.top + r.height / 2 > edge.bottom; }).length, d = c.data || {}, text = n ? `+${n + Math.max(0, (d.total || 0) - (d.rows || []).length)} more` : "";
  if (c.tools.textContent !== text) c.tools.replaceChildren(text && h("span", {class: "unseen"}, text));
}

/**
 * widgets: as they are stored. kinds: {id: about} of the catalog. ask(body): sends the request. every: seconds, 0 for only by hand.
 * extra(widget): more buttons for the head of a card. told({at, now, error}): after each try.
 */
export function boardGrid({widgets, kinds, ask, filter = {}, every = 60, extra, told = () => {}, still = false}) {
  const box = h("div", {class: "board"}), cards = new Map();
  let have = {}, stop = null, busy = null, again = false, last = 0, now = Date.now() / 1000;
  const name = w => w.title || (kinds[w.kind] ? kinds[w.kind].label : upper(w.kind));
  function card(w) {
    const about = kinds[w.kind] || {icon: "cube"}, head = h("h2", null, icon(about.icon, 18), h("span", null, name(w))), tools = h("div", {class: "cardtools"}), body = h("div", {class: "cardbody"}, loading()), end = h("div");
    const c = {w, data: null, tabled: false, body, end, tools, head, box: h("section", {class: "card", "aria-label": name(w), "data-kind": w.kind, "data-w": w.w, "data-h": w.h, "data-id": w.id}, h("header", null, head, tools), body, end)};
    cards.set(w.id, c); if (still) walls.set(body, c); draw(c); rooms.observe(body);
    return c;
  }
  function draw(c) {
    const d = c.data;
    if (!still) c.tools.replaceChildren(...[
      extra ? extra(c.w) : null,
      !extra && isChart(d) && (d.series || d.rows).length ? h("button", {type: "button", class: "quiet square", "aria-pressed": c.tabled, title: c.tabled ? "Show the drawing" : "Show the values as a table", "aria-label": (c.tabled ? "Show the drawing: " : "Show the values as a table: ") + name(c.w), onclick: () => { c.tabled = !c.tabled; draw(c); }}, icon(c.tabled ? "chart" : "table", 17)) : null,
      !extra && d && d.link && d.shape !== "off" && d.shape !== "find" ? h("a", {class: "square quiet button", href: d.link, title: "Open", "aria-label": "Open: " + name(c.w)}, icon("arrow", 18)) : null].flat().filter(Boolean));
    if (!d) return;
    c.box.dataset.shape = d.shape;
    redraw(c.body, content(d, now, c.tabled)); if (still) for (const a of c.body.querySelectorAll("a, button")) a.replaceWith(h("span", {class: a.className}, [...a.childNodes])); const parts = [c.body, ...c.body.querySelectorAll(":scope > .scroll")]; for (const b of parts) b.onscroll = () => more(b); requestAnimationFrame(() => { parts.forEach(more); unseen(walls.get(c.body)); }); c.end.replaceChildren(...[foot(d, now)].filter(Boolean));
  }
  /** Ask for the values. What the page shows already is not sent again. */
  async function load() {
    if (busy) { again = true; return busy; }
    busy = (async () => {
      do {
        again = false;
        if (!cards.size) { last = now = Date.now() / 1000; told({at: last, now}); break; }
        const asked = [...cards.values()].map(c => c.w), text = JSON.stringify(asked);
        const d = await ask({widgets: asked, filter, have});
        now = d.now;
        if (JSON.stringify([...cards.values()].map(c => c.w)) !== text) { again = true; continue; }   // it was changed in the meantime
        for (const [id, x] of Object.entries(d.widgets)) { const c = cards.get(id); if (c && x.data) { c.data = x.data; have[id] = x.mark; draw(c); } }
        for (const t of box.querySelectorAll("time")) if (t.tick) t.tick(now);
        last = now; box.classList.remove("outdated"); told({at: last, now});
      } while (again);
    })();
    try { await busy; } catch (e) { if (e.status !== 401) { if (last) box.classList.add("outdated"); told({at: last, now, error: e}); } } finally { busy = null; }
  }
  const api = {
    box, cards, name, load,
    /** Draw these widgets, in this order. What stays keeps what it shows. */
    set(list) {
      const old = new Map(cards); cards.clear();
      const kept = list.map(w => { const c = old.get(w.id); if (c && c.w.kind === w.kind) { const same = JSON.stringify([c.w.filter, c.w.options]) === JSON.stringify([w.filter, w.options]); c.w = w; if (!same) delete have[w.id]; cards.set(w.id, c); c.box.dataset.w = w.w; c.box.dataset.h = w.h; c.head.lastChild.textContent = name(w); c.box.setAttribute("aria-label", name(w)); return c; } delete have[w.id]; return card(w); });
      const at = box.contains(document.activeElement) ? document.activeElement : null;
      box.replaceChildren(...kept.map(c => c.box));
      if (at && at.isConnected) at.focus({preventScroll: true});
      for (const [id, c] of old) { if (!cards.has(id)) delete have[id]; if (cards.get(id) !== c) rooms.unobserve(c.body); }
    },
    redraw() { for (const c of cards.values()) draw(c); },
    narrow(f) { filter = f; have = {}; return load(); },
    start(seconds = every) { if (stop) stop(); every = seconds; if (seconds) stop = poll(load, seconds * 1000, () => {}); else { stop = null; load(); } },
    stop() { if (stop) stop(); stop = null; for (const c of cards.values()) rooms.unobserve(c.body); },
  };
  api.set(widgets);
  return api;
}
/** "Updated 12:03:10", or that it is not up to date, in words. */
export const freshness = ({at, error}) => error ? [icon("attention", 16), h("span", null, `${error.offline ? "NetMedic does not answer." : error.message} ${at ? "These values are from " + when(at, true) + "." : ""}`)] : [h("span", null, "Updated " + when(at, true))];
