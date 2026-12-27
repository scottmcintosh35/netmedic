// "How can we help you today?": the cards, and the one form that each problem needs.
import {api, badge, can, errorLine, h, loading, solve, state, when} from "/api.js";
import {icon} from "/icons.js";
import {knownBefore} from "/known.js";

const REPORT = {id: "report", title: "Create a report for IT", icon: "report", short: "Puts a test result into a report that you can send."};
const KNOWN = {id: "known", href: "#/known", title: "Is there a known outage?", icon: "info", short: "Shows what IT and the monitoring know already."};
const CONTACT = {id: "contact", href: "#/contact", title: "Contact IT support", icon: "user", short: "Shows how to reach the people who can help."};
const FIRST = ["internet", "slow", "website", "email", "printer", "share", "calls", "vpn", "app"], LATER = ["drops", "report"];
const problems = () => [...state.me.workflows, REPORT];
/** The twelve questions, in the order in which they are asked, and below them two more that fewer people need. */
export function problemCards(props = {}) {
  const all = Object.fromEntries(problems().map(w => [w.id, w])), card = w => h("li", null, h("a", {class: "problemcard", "data-problem": w.id, href: w.href || "#/solve/" + w.id}, h("span", {class: "bubble"}, icon(w.icon, 28)), h("span", null, h("b", null, w.title), h("span", {class: "dim"}, w.short))));
  return h("div", {class: "stack"}, h("ul", {class: "problems " + (props.class || "")}, [...FIRST.map(k => all[k]), KNOWN, all.health, CONTACT].filter(Boolean).map(card)),
    h("p", {class: "dim morehelp"}, "Also: ", LATER.map((k, i) => [i ? " · " : "", h("a", {href: "#/solve/" + k}, all[k].title)])));
}
/** Where a test runs. Nobody should think that it looks at their own computer. */
export const banner = () => h("aside", {class: "where"}, icon("server", 20), h("p", null, h("b", null, "Testing from: "), "the NetMedic server ", h("span", {class: "mono"}, state.me.host), state.me.site_name ? ` at ${state.me.site_name}` : "", h("br"), "These tests measure the server's network connection. Your computer may have a different connection."));
/** Is this saved service the email? Its picture or its name says so. */
const mail = x => x.icon === "mail" || /mail/i.test(x.name + " " + x.category);

export function solvePage(main, id, query) {
  if (!id) {
    main.append(h("div", {class: "pagehead"}, h("h1", null, "How can we help you today?"), h("p", {class: "lead"}, "Choose the one that fits best. Each test explains its result in plain English.")), problemCards());
    return;
  }
  const w = problems().find(x => x.id === id);
  if (!w) { main.append(h("h1", null, "There is no such test"), h("p", null, h("a", {href: "#/"}, "Return home"))); return; }
  main.append(h("nav", {class: "crumbs", "aria-label": "Way back"}, h("a", {href: "#/"}, icon("back", 16), "Home")), h("div", {class: "pagehead iconhead"}, h("span", {class: "bubble"}, icon(w.icon, 30)), h("div", null, h("h1", null, w.title), h("p", {class: "lead"}, w.short))));
  if (id === "report") return reportForm(main);
  const known = knownBefore(id), error = errorLine(), services = state.me.services.filter(x => w.types.includes(x.type) && (id !== "email" || mail(x))), chosen = query.get("service"), form = h("form", {class: "panel form"});
  const choice = (name, value, label, more, checked) => h("label", {class: "choice"}, h("input", {type: "radio", name, value, checked}), h("span", null, h("b", null, label), more && h("span", {class: "dim"}, more)));
  let target = null, typed = null, hint = null;
  if (services.length) {
    const first = services.find(x => x.id === chosen) || (w.input ? services[0] : null);
    hint = h("p", {class: "hint", hidden: true});
    form.append(h("fieldset", null, h("legend", null, w.input ? "What do you want to test?" : "What should be measured?"), h("div", {class: "choices"},
      !w.input && choice("what", "", "The internet connection", "Without a special destination", !first),
      services.map(x => h("label", {class: "choice"}, h("input", {type: "radio", name: "what", value: x.id, checked: x === first}), icon(x.icon, 24), h("span", null, h("b", null, x.name), h("span", {class: "dim"}, x.description || x.category)))),
      w.input && choice("what", "typed", "Something else", "Enter its address"))), hint);
  }
  if (w.input) {
    target = h("input", {id: "target", type: "text", placeholder: w.input.placeholder, autocomplete: "off", spellcheck: false, autocapitalize: "off", inputMode: "url", maxLength: 2000, value: query.get("target") || "", "aria-describedby": "target-help"});
    typed = h("div", {class: "field wide"}, h("label", {htmlFor: "target"}, w.input.label), target, h("small", {id: "target-help"}, w.input.help, !can("tools") && (id !== "website" || state.me.settings.website_access === "approved") ? " Only destinations that your administrator has approved can be tested." : ""));
    form.append(typed);
  }
  const what = () => { const e = form.querySelector("input[name=what]:checked"); return e ? e.value : w.input ? "typed" : ""; };
  function sync() {
    if (typed) { typed.hidden = what() !== "typed"; target.required = what() === "typed"; }
    const x = services.find(y => y.id === what());
    if (hint) { hint.hidden = !x || !x.instructions; hint.textContent = x ? x.instructions : ""; }
  }
  if (query.get("target") && typed && services.length) form.querySelector("input[value=typed]").checked = true;
  let asked = null;
  const ask = () => { const x = what(), service = x === "typed" ? "" : x; if (service !== asked) { asked = service; known.load(service); } };
  form.addEventListener("change", () => { sync(); ask(); });
  if (w.minutes) form.append(h("fieldset", null, h("legend", null, "How long should the connection be watched?"), h("div", {class: "choices inline"}, w.minutes.map(m => choice("minutes", m, m === 1 ? "1 minute" : m + " minutes", null, m * 60 === state.me.settings.duration))),
    h("p", {class: "dim"}, "Choose a longer time if the connection drops only now and then. You can close this page; the test goes on.")));
  const note = h("textarea", {id: "note", rows: 2, maxLength: 1000, placeholder: "For example: since this morning, only in the meeting room"});
  form.append(h("details", null, h("summary", null, "Describe the problem (optional)"), h("div", {class: "field wide"}, h("label", {htmlFor: "note"}, "Your description is added to the report for IT. Do not write passwords here."), note)));
  const start = h("button", {class: "primary big"}, icon("play", 18), h("span", null, "Start Test"));
  form.append(error, h("div", {class: "row"}, start, h("a", {class: "button", href: "#/"}, "Cancel")));
  form.addEventListener("submit", ev => {
    ev.preventDefault();
    const request = {problem: id}, x = what(), m = form.querySelector("input[name=minutes]:checked");
    if (x === "typed") request.target = target.value.trim(); else if (x) request.service = x;
    if (m) request.minutes = Number(m.value);
    if (note.value.trim()) request.note = note.value.trim();
    start.disabled = true; error.textContent = "";
    solve(request).catch(e => { error.textContent = e.message; start.disabled = false; });
  });
  main.append(banner(), known.box, form);
  sync(); ask();
  if (typed && !typed.hidden) target.focus();
}

/** A report needs a result: an earlier one, or a new health check. */
async function reportForm(main) {
  const error = errorLine(), form = h("form", {class: "panel form"}, loading());
  main.append(form);
  let jobs;
  try { jobs = (await api("/api/jobs")).filter(j => j.ended && j.problem && j.status !== "unable").slice(0, 6); } catch (e) { form.replaceChildren(h("p", {class: "error"}, e.message)); return; }
  if (!main.contains(form)) return;
  const note = h("textarea", {id: "note", rows: 3, maxLength: 1000, placeholder: "What does not work? Since when? Who else has the problem?"}), start = h("button", {class: "primary big"}, icon("report", 18), h("span", null, "Create Report"));
  form.replaceChildren(h("div", {class: "field wide"}, h("label", {htmlFor: "note"}, "Describe the problem in your own words (optional)"), note, h("small", null, "Do not write passwords here.")),
    h("fieldset", null, h("legend", null, "Which result should be in the report?"), h("div", {class: "choices"},
      h("label", {class: "choice"}, h("input", {type: "radio", name: "job", value: "", checked: !jobs.length}), h("span", null, h("b", null, "Run a complete health check now"), h("span", {class: "dim"}, "Best if you are not sure"))),
      jobs.map((j, i) => h("label", {class: "choice"}, h("input", {type: "radio", name: "job", value: j.id, checked: !i}), h("span", null, h("b", null, j.title), h("span", {class: "dim"}, when(j.started) + " "), badge(j.status)))))), error, h("div", {class: "row"}, start, h("a", {class: "button", href: "#/"}, "Cancel")));
  form.addEventListener("submit", async ev => {
    ev.preventDefault(); start.disabled = true; error.textContent = "";
    const job = form.querySelector("input[name=job]:checked").value, text = note.value.trim();
    try {
      if (!job) await solveThen(text);
      else { if (text) await api(`/api/jobs/${job}/note`, {body: {note: text}}); location.hash = "#/report/" + job; }
    } catch (e) { error.textContent = e.message; start.disabled = false; }
  });
}
async function solveThen(note) {
  const job = await api("/api/solve", {body: note ? {problem: "health", note} : {problem: "health"}});
  location.hash = `#/job/${job.id}?then=report`;
}
