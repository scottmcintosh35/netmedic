// What is known already: before a guided test, on a page of its own, and how to reach IT.
import {ago, api, can, duration, failure, h, linkButton, loading, plural, poll, redraw, state, when} from "/api.js";
import {icon} from "/icons.js";
import {contactLines} from "/widgets.js";

const LOOK = {incident: "problem", maintenance: "maintenance", information: "info"};
/** One thing that is known, in words for everybody. */
function row(x, now) {
  const time = x.kind === "maintenance" || x.until ? `Since ${when(x.since)}, until ${when(x.until)}` : `Since ${when(x.since)} (${duration(Math.max(0, now - x.since))})`;
  return h("li", {class: "knownrow", "data-known": x.kind}, h("span", {class: "mark-" + (x.kind === "information" ? "untested" : LOOK[x.kind])}, icon(LOOK[x.kind], 22)), h("div", null, h("b", null, x.title, x.place ? ` at ${x.place}` : ""), x.text ? h("p", {class: "pre"}, x.text) : null,
    x.offers.length ? h("p", {class: "dim small"}, "Affects: " + x.offers.join(", ")) : null, x.expected ? h("p", null, x.expected > now ? `IT expects it to work again ${when(x.expected)}.` : `It was expected to work again ${when(x.expected)}. IT is still working on it.`) : null,
    h("p", {class: "dim small"}, time, x.link ? [" · ", h("a", {href: x.link}, x.link.startsWith("#/incidents") ? "The incident" : "The status page")] : null)));
}
const rows = (list, now) => h("ul", {class: "plainlist"}, list.map(x => row(x, now)));
const freshness = d => !d.watched ? "The monitoring is turned off here, so only what IT has announced is known." : d.asof ? `Last looked at ${ago(d.asof, d.now)}.` : "The monitoring has only just begun.";

/** Above the form of a guided test. Returns {box, load(service)}. */
export function knownBefore(problem) {
  const box = h("section", {class: "panel knownbox", hidden: true, "aria-live": "polite", "aria-label": "Is it known already?"});
  let n = 0;
  async function load(service) {
    const mine = ++n;
    try {
      const d = await api(`/api/known?problem=${problem}${service ? "&service=" + encodeURIComponent(service) : ""}`);
      if (mine !== n) return;
      const near = d.rows.filter(x => x.near), far = d.rows.filter(x => !x.near), trouble = near.some(x => x.kind === "incident");
      box.hidden = false; box.classList.toggle("is-fine", !near.length);
      redraw(box, near.length ? [h("h2", null, trouble ? `We are aware of a problem that may affect ${d.subject}` : `This may have to do with ${d.subject}`), rows(near, d.now), trouble ? h("p", {class: "dim"}, "You do not have to do anything. You can run the test anyway; it shows more about your case.") : null]
          : h("p", {class: "row nowrap start"}, icon("healthy", 20), h("span", null, `No known problem affects ${d.subject} at the moment. `, h("span", {class: "dim"}, freshness(d)))),
        far.length ? h("details", null, h("summary", null, `${plural(far.length, "problem")} at other locations`), rows(far, d.now)) : null, d.others ? h("p", {class: "dim small"}, `${plural(d.others, "other matter")} ${d.others === 1 ? "is" : "are"} known: `, h("a", {href: "#/known"}, "see everything")) : null);
    } catch (e) { if (mine === n && e.status !== 401) { box.hidden = false; redraw(box, h("p", {class: "dim"}, "Whether a problem is known already could not be found out: " + e.message)); } }
  }
  return {box, load};
}

/** On the home page: only when something is known. ready() is called after the first answer. */
export const knownNow = (box, ready) => poll(async alive => {
  const d = await api("/api/known"); if (!alive()) return;
  const near = d.rows.filter(x => x.near && x.kind !== "information"), told = d.rows.filter(x => x.near && x.kind === "information"), all = [...near, ...told];
  redraw(box, all.length ? h("section", {class: "panel knownbox", "aria-label": "Known already"}, h("h2", null, near.some(x => x.kind === "incident") ? "We are aware of this already" : "Good to know"), rows(all.slice(0, 3), d.now), all.length > 3 ? h("p", null, h("a", {href: "#/known"}, `See all ${all.length}`)) : null) : null); ready();
}, 30000, () => ready());

/** "Is there a known outage?" */
export function knownPage(main) {
  const box = h("div", {class: "stack"}, loading());
  main.append(h("div", {class: "pagehead"}, h("h1", null, "Is there a known outage?"), h("p", {class: "lead"}, "What IT and the monitoring know at the moment, in plain words.")), box);
  state.leave = poll(async alive => {
    const d = await api("/api/known"); if (!alive()) return;
    const near = d.rows.filter(x => x.near), far = d.rows.filter(x => !x.near);
    redraw(box, h("section", {class: "panel knownbox" + (near.length ? "" : " is-fine")}, h("h2", null, near.length ? `Yes: ${plural(near.length, "matter")} ${near.length === 1 ? "is" : "are"} known` : "No outage is known at the moment"), near.length ? rows(near, d.now) : null, h("p", {class: "dim small"}, freshness(d))),
      far.length ? h("section", {class: "panel"}, h("h2", null, "At other locations"), rows(far, d.now)) : null,
      h("div", {class: "row"}, d.page ? linkButton("Status of all services", "healthy", "#/status") : null, linkButton("Something else does not work", "heart", "#/solve"), linkButton("Contact IT support", "phone", "#/contact")));
  }, 30000, e => { if (e.status !== 401 && box.querySelector(".loading")) box.replaceChildren(failure(e)); });
}

/** "Contact IT support" */
export function contactPage(main) {
  const c = state.brand && state.brand.contact, lines = contactLines(c, 20);
  main.append(h("div", {class: "pagehead"}, h("h1", null, "Contact IT support"), h("p", {class: "lead"}, state.brand && state.brand.organization ? `How to reach the IT support of ${state.brand.organization}.` : "How to reach your IT support.")),
    h("section", {class: "panel"}, lines.length ? h("div", {class: "contactlines"}, lines) : [h("p", null, "How to reach IT has not been entered yet."), can("branding") ? h("p", null, linkButton("Enter it", "pencil", "#/settings/branding")) : h("p", {class: "dim"}, "Ask the person who gave you access to this page.")]),
    can("solve") && state.me.here ? h("section", {class: "panel"}, h("h2", null, "What helps IT most"), h("ol", null, h("li", null, "Look whether the problem ", h("a", {href: "#/known"}, "is known already"), "."), h("li", null, "Run the ", h("a", {href: "#/solve"}, "guided test"), " that fits. It takes about a minute."), h("li", null, h("a", {href: "#/solve/report"}, "Create a report"), " from the result and send it along. It says what was tested, when, and what was found."))) : null);
}
