// The status page as everybody reads it. The page inside NetMedic and the one without signing in are drawn here, so they never differ.
import {dayText, duration, h, percentText, plural, when} from "/api.js";
import {icon} from "/icons.js";
import {contactLines} from "/widgets.js";

const PICTURE = {operational: "healthy", slow: "attention", partial: "attention", major: "problem", maintenance: "maintenance", unknown: "untested"};
const WHOLE = {operational: "Everything works", slow: "Some services are slower than usual", partial: "A service does not work completely", major: "A service does not work", maintenance: "Planned maintenance is going on", unknown: "The state of a service is not known at the moment"};
const KIND = {incident: ["problem", "Problem"], maintenance: ["maintenance", "Planned maintenance"], information: ["info", "Information"]};
export const stateBadge = (state, words) => h("span", {class: "badge " + PICTURE[state]}, icon(PICTURE[state], 16), words[state]);
const list = names => names.length > 1 ? names.slice(0, -1).join(", ") + " and " + names[names.length - 1] : names[0] || "";

/** One announcement, with what IT has added since. more: buttons for whoever may change it. */
export function newsCard(a, now, more) {
  const [look, word] = KIND[a.kind], over = a.end !== null && a.end <= now;
  const time = a.start > now ? `Begins ${when(a.start)}${a.end ? `, lasts ${duration(a.end - a.start)}` : ""}` : over ? `${when(a.start)}, over after ${duration(a.end - a.start)}` : `Since ${when(a.start)}${a.end ? `, until ${when(a.end)}` : ""}`;
  return h("article", {class: `newscard shows-${over ? "over" : look}`, "data-news": a.id}, h("div", {class: "row spread"}, h("p", {class: "newskind"}, icon(over ? "healthy" : look, 18), over ? word + ", over" : a.start > now ? word + ", to come" : word), more || null), h("h3", null, a.title),
    a.offers.length ? h("p", {class: "dim"}, (a.kind === "information" ? "About: " : "Affects: ") + list(a.offers)) : null, a.text ? h("p", {class: "pre"}, a.text) : null,
    a.expected && !over ? h("p", {class: "expected"}, icon("waiting", 18), h("span", null, a.expected > now ? ["IT expects it to work again: ", h("b", null, when(a.expected))] : `It was expected to work again ${when(a.expected)}. IT is still working on it.`)) : null,
    a.updates.length ? h("ol", {class: "updates"}, a.updates.map(u => h("li", null, h("b", null, when(u.time)), h("p", {class: "pre"}, u.text)))) : null,
    h("p", {class: "dim small"}, time, a.link ? [" · ", h("a", {href: a.link}, "The incident")] : null));
}

function days(o, period) {
  const bad = o.days.filter(([, v]) => v !== null && v < 100).length, seen = o.days.filter(([, v]) => v !== null).length;
  if (!seen) return h("p", {class: "dim small"}, "There is no history yet.");
  const cls = v => v === null ? "none" : v === 100 ? "good" : v >= 99 ? "fair" : "bad";
  return h("div", {class: "uptime"}, h("div", {class: "updays", role: "img", "aria-label": `${percentText(o.uptime)} available in ${period} days. ${bad ? `Interruptions on ${plural(bad, "day")}.` : "No interruption."}`},
      o.days.map(([d, v]) => h("i", {class: cls(v), title: `${dayText(d, {day: "numeric", month: "long"})}: ${v === null ? "not watched" : percentText(v) + " available"}`}))),
    h("p", {class: "upends dim small"}, h("span", null, `${period} days ago`), h("b", null, percentText(o.uptime) + " available"), h("span", null, "Today")));
}

/** Everything between the heading and the foot. */
export function statusView(d) {
  const running = d.news.filter(a => a.start <= d.now), soon = d.news.filter(a => a.start > d.now), nothing = !d.offers.length && !d.news.length;
  const planned = [...soon.filter(a => a.kind === "maintenance").map(a => ({start: a.start, end: a.end, offers: a.offers, title: a.title, text: a.text})), ...d.planned.map(p => ({...p, title: "Planned maintenance"}))].sort((a, b) => a.start - b.start);
  const past = [...d.past.map(p => ({time: p.start, node: h("li", null, h("span", {class: "mark-" + (p.end ? "untested" : "problem")}, icon(p.end ? "healthy" : "problem", 18)), h("div", null, h("b", null, `${list(p.offers)} ${p.offers.length > 1 ? "were" : "was"} ${p.whole ? "not available" : "partly not available"}`), h("p", {class: "dim small"}, `${when(p.start)}, ${p.end ? "for " + duration(p.end - p.start) : "still going on"}`, p.link ? [" · ", h("a", {href: p.link}, "The incident")] : null)))})),
    ...d.over.map(a => ({time: a.start, node: h("li", {class: "wide"}, newsCard(a, d.now))}))].sort((a, b) => b.time - a.time);
  return [nothing ? h("section", {class: "panel"}, h("p", null, "There is nothing on this page yet.")) : null,
    d.offers.length ? h("section", {class: "panel statushead shows-" + PICTURE[d.state], "aria-label": "The state now"}, icon(PICTURE[d.state], 40), h("div", null, h("h2", null, WHOLE[d.state]), h("p", {class: "dim"}, "Last updated " + when(d.now)))) : null,
    d.intro ? h("p", {class: "pre"}, d.intro) : null,
    [...running, ...soon.filter(a => a.kind !== "maintenance")].map(a => newsCard(a, d.now)),
    d.offers.length ? h("section", {class: "panel", "aria-label": "Services"}, h("h2", null, "Services"), h("ul", {class: "offers"}, d.offers.map(o => h("li", {"data-offer": o.id}, h("div", {class: "offerline"}, h("span", {class: "bubble"}, icon(o.icon, 22)), h("div", {class: "offername"}, h("b", null, o.name), o.text ? h("span", {class: "dim"}, o.text) : null), stateBadge(o.state, d.states)), o.days.length ? days(o, d.period) : null)))) : null,
    planned.length ? h("section", {class: "panel", "aria-label": "Planned maintenance"}, h("h2", null, "Planned maintenance"), h("ul", {class: "events"}, planned.map(p => h("li", null, h("span", {class: "mark-maintenance"}, icon("maintenance", 18)), h("div", null, h("b", null, p.title), h("p", null, `${when(p.start)}, for ${duration(p.end - p.start)}${p.start <= d.now ? " (going on now)" : ""}`), p.offers.length ? h("p", {class: "dim small"}, "Affects: " + list(p.offers)) : null, p.text ? h("p", {class: "pre dim small"}, p.text) : null))))) : null,
    d.past.length || d.over.length ? h("section", {class: "panel", "aria-label": "What happened lately"}, h("h2", null, `The last ${d.period} days`), h("ul", {class: "events"}, past.map(p => p.node))) : null,
    contactPanel(d.contact)].flat().filter(Boolean);
}
const contactPanel = c => { const lines = contactLines(c, 20); return lines.length ? h("section", {class: "panel statuscontact", "aria-label": "Contact support"}, h("h2", null, "Do you need help?"), h("div", {class: "contactlines"}, lines), c.portal || c.email ? h("p", null, h("a", {class: "button primary", href: c.portal || "mailto:" + c.email, target: c.portal ? "_blank" : null, rel: c.portal ? "noopener noreferrer" : null}, icon("mail", 18), h("span", null, "Contact support"))) : null) : null; };
