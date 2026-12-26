// The status page inside NetMedic, and what its administrators change: who reads it, its services, and announcements.
import {api, button, can, check, choose, confirmButton, empty, errorLine, failure, h, input, linkButton, loading, poll, redraw, say, state, upper, when} from "/api.js";
import {dialog} from "/boards.js";
import {icon} from "/icons.js";
import {newsCard, stateBadge, statusView} from "/statusview.js";

const tabs = here => can("status page") ? h("nav", {class: "tabs", "aria-label": "Status page"}, [["", "As everybody sees it"], ["edit", "Set up"]].map(([k, t]) => h("a", {href: "#/status" + (k ? "/" + k : ""), "aria-current": k === here ? "page" : null}, t))) : "";
export function statusPage(main, id, query) {
  if (id === "edit" && can("status page")) return editPage(main, query);
  const box = h("div", {class: "statusinside"}, loading()), head = h("h1", null, "Service status");
  main.append(tabs(""), h("div", {class: "pagehead"}, head), box);
  state.leave = poll(async alive => {
    const d = await api("/api/public/status"); if (!alive()) return;
    head.textContent = d.title; redraw(box, statusView(d));
  }, 60000, e => { if (e.status === 401) return; if (!box.querySelector(".offers")) box.replaceChildren(e.status === 403 ? h("section", {class: "panel"}, empty("status", "There is no status page yet", "IT has not opened one."), h("p", null, linkButton("Is there a known outage?", "info", "#/known"))) : failure(e)); });
}

async function editPage(main, query) {
  const error = errorLine(), box = h("div", {class: "stack"}, loading());
  main.append(tabs("edit"), h("div", {class: "pagehead"}, h("h1", null, "Set up the status page"), h("p", {class: "dim"}, "One page for everybody that says in plain words which services work. It never shows addresses, names of devices or numbers of incidents.")), error, box);
  let d;
  const draw = x => { d = x; redraw(box, reach(), offers(), news()); }, act = async (path, body, method) => { error.textContent = ""; try { draw(await api("/api/page" + path, {body, method})); } catch (e) { error.textContent = e.message; error.scrollIntoView({block: "center"}); } };
  try { draw(await api("/api/page")); } catch (e) { return box.replaceChildren(failure(e, () => { main.replaceChildren(); editPage(main, query); })); }
  if (query.get("incident")) announce(null, Number(query.get("incident")));

  function reach() {
    const v = d.conf, bad = errorLine(), [title, titleField] = input("sp-title", "Heading", v.title, null, {maxLength: 60, required: true}), [intro, introField] = input("sp-intro", "Introduction", v.intro, "Optional. A few words above the services.", {maxLength: 500, rows: 2});
    const [days, daysField] = choose("sp-days", "History", [[7, "7 days"], [30, "30 days"], [90, "90 days"]].map(([k, t]) => [String(k), t]), String(v.days)), [up, upField] = check("sp-uptime", "Show how available each service was", v.uptime), [past, pastField] = check("sp-history", "Show what has failed lately", v.history, "Only the names of the services and the times."), [plan, planField] = check("sp-planned", "Show planned maintenance", v.planned, "From the maintenance windows, without their names.");
    const warn = h("p", {class: "hint", hidden: v.audience !== "everyone"}, "Whoever can reach this server can then read the page at ", h("a", {href: "/status", target: "_blank"}, location.origin + "/status"), ". Nobody has to sign in, and it shows nothing but this page.");
    const form = h("form", {class: "stack", onsubmit: async ev => { ev.preventDefault(); bad.textContent = ""; try { draw(await api("/api/page", {body: {audience: form.querySelector("input[name=sp-who]:checked").value, title: title.value.trim(), intro: intro.value.trim(), days: Number(days.value), uptime: up.checked, history: past.checked, planned: plan.checked}})); state.me.status = true; say("Saved"); } catch (e) { bad.textContent = e.message; } }},
      h("fieldset", null, h("legend", null, "Who may read it?"), h("div", {class: "choices"}, d.audiences.map(([k, t]) => h("label", {class: "choice"}, h("input", {type: "radio", name: "sp-who", value: k, checked: k === v.audience, onchange: () => { warn.hidden = k !== "everyone"; }}), h("span", null, h("b", null, t)))))), warn,
      h("div", {class: "fields"}, titleField, daysField), introField, upField, pastField, planField, bad, h("div", {class: "row"}, h("button", {class: "primary"}, "Save")));
    return h("section", {class: "panel"}, h("h2", null, "The page"), form);
  }

  function offers() {
    const ids = d.offers.map(o => o.id), move = (i, by) => { const x = [...ids]; [x[i], x[i + by]] = [x[i + by], x[i]]; act("/offers/order", {ids: x}); }, names = Object.fromEntries(d.choices);
    return h("section", {class: "panel"}, h("div", {class: "row spread"}, h("h2", null, "Services"), button("Add a service", "plus", () => offer(null))),
      d.monitored ? null : h("p", {class: "hint"}, "The monitoring is turned off, so the state of the services is not known. ", h("a", {href: "#/monitor"}, "Turn it on")),
      d.offers.length ? h("ul", {class: "offers"}, d.offers.map((o, i) => h("li", {class: "setrow", "data-offer": o.id}, h("span", {class: "bubble"}, icon(o.icon, 20)), h("div", {class: "grow"}, h("b", null, o.name), h("span", {class: "dim small"}, o.parts.length ? "Watches: " + o.parts.slice(0, 4).map(([k]) => names[k] || "(no longer there)").join(", ") + (o.parts.length > 4 ? ` and ${o.parts.length - 4} more` : "") : "Nothing is watched for it; its state is set by hand"), o.set ? h("span", {class: "small"}, `Set by hand${o.until ? " until " + when(o.until) : ""}`) : null), stateBadge(o.state, d.states),
          h("button", {type: "button", class: "square quiet", disabled: !i, title: "Further up", "aria-label": `${o.name}: further up`, onclick: () => move(i, -1)}, icon("up", 18)), h("button", {type: "button", class: "square quiet", disabled: i === ids.length - 1, title: "Further down", "aria-label": `${o.name}: further down`, onclick: () => move(i, 1)}, icon("down", 18)),
          button("Change", "pencil", () => offer(o), {"aria-label": "Change " + o.name}), confirmButton("Remove", "Really remove?", () => act("/offers/" + o.id, undefined, "DELETE"), {"aria-label": "Remove " + o.name})))) : h("p", null, "There is no service yet."),
      d.suggested.length ? h("div", {class: "stack tight"}, h("h3", null, "Suggestions"), h("p", {class: "dim small"}, "These fit to what is watched already."), h("div", {class: "row"}, d.suggested.map(s => button("Add " + s.name, "plus", () => act("/offers", s))))) : null);
  }
  function offer(o) {
    const bad = errorLine(), [name, nameField] = input("so-name", "Name", o ? o.name : "", "As everybody calls it, for example: Email", {maxLength: 60, required: true}), [text, textField] = input("so-text", "Description", o ? o.text : "", "In plain words. Optional.", {maxLength: 200});
    const [pic, picField] = choose("so-icon", "Picture", d.pictures.map(p => [p, upper(p)]), o ? o.icon : "app"), mine = new Set(o ? o.parts.map(p => p[0]) : []), gone = [...mine].filter(k => !d.choices.some(c => c[0] === k)).map(k => [k, "(no longer there) " + k.split(":")[0]]);
    const picks = [...d.choices, ...gone].map(([k, t]) => { const e = h("input", {type: "checkbox", value: k, checked: mine.has(k)}); return h("label", null, e, h("span", null, t)); });
    const [slow, slowField] = check("so-slow", "Also say when it is slow", o ? o.slow : true), [set, setField] = choose("so-state", "State", [["", "As the monitoring sees it"], ...Object.entries(d.states)], o ? o.set : ""), [hours, hoursField] = choose("so-hours", "For how long", [[0, "Until somebody changes it"], [1, "1 hour"], [4, "4 hours"], [24, "1 day"], [168, "1 week"]].map(([k, t]) => [String(k), t]), "0");
    const sync = () => { hoursField.hidden = !set.value; }; set.addEventListener("change", sync); sync();
    const box = dialog(o ? "Change a service" : "Add a service", h("form", {class: "stack", onsubmit: async ev => { ev.preventDefault(); bad.textContent = "";
      const body = {name: name.value.trim(), text: text.value.trim(), icon: pic.value, slow: slow.checked, parts: picks.map(p => p.querySelector("input")).filter(e => e.checked).map(e => e.value)}; if (!o || set.value !== o.set || set.value && hours.value !== "0") Object.assign(body, {state: set.value, hours: set.value ? Number(hours.value) : 0});
      try { draw(await api("/api/page/offers" + (o ? "/" + o.id : ""), {body})); box.close(); say("Saved"); } catch (e) { bad.textContent = e.message; } }},
    h("div", {class: "fields"}, nameField, picField), textField, h("fieldset", null, h("legend", null, "What belongs to it?"), h("p", {class: "dim small"}, "If everything chosen here fails, it is a major outage; if only a part of it fails, a partial one."), picks.length ? h("div", {class: "partpick"}, picks) : h("p", null, "Nothing is watched yet.")), slowField, h("div", {class: "fields"}, setField, hoursField), bad, h("div", {class: "row"}, h("button", {class: "primary"}, "Save"), button("Cancel", null, () => box.close()))));
    name.focus();
  }

  function news() {
    const running = d.news, over = d.over.filter(a => !running.some(b => b.id === a.id)), tools = a => h("div", {class: "row"}, a.end === null || a.end > d.now ? button("Add news", "plus", () => update(a), {"aria-label": "Add news to " + a.title}) : null, button("Change", "pencil", () => announce(a), {"aria-label": "Change " + a.title}), confirmButton("Delete", "Really delete?", () => act("/news/" + a.id, undefined, "DELETE"), {"aria-label": "Delete " + a.title}));
    const card = a => h("div", {class: "stack tight"}, newsCard({...a, link: a.incident ? "#/incidents/" + a.incident : null}, d.now, tools(a)), h("p", {class: "dim small"}, `Posted by ${a.who}. Only you and other administrators of this page see this line.`));
    return h("section", {class: "panel"}, h("div", {class: "row spread"}, h("h2", null, "Announcements"), button("New announcement", "plus", () => announce(null), {class: "primary"})), running.length ? h("div", {class: "stack"}, running.map(card)) : h("p", null, "There is no announcement now."),
      over.length ? h("details", null, h("summary", null, `Earlier ones (${over.length})`), h("div", {class: "stack"}, over.map(card))) : null);
  }
  const local = t => { if (!t) return ""; const x = new Date(t * 1000); return new Date(x.getTime() - x.getTimezoneOffset() * 60000).toISOString().slice(0, 16); }, seconds = v => v ? Math.round(new Date(v).getTime() / 1000) : null;
  function announce(a, incident) {
    const bad = errorLine(), c = incident && d.cases.find(x => x.id === incident), [kind, kindField] = choose("sn-kind", "What is it?", d.kinds, a ? a.kind : "incident"), [impact, impactField] = choose("sn-impact", "How bad is it?", d.impacts, a && a.impact ? a.impact : "partial", "The services below show it."), [title, titleField] = input("sn-title", "Heading", a ? a.title : "", "For example: Email is not working", {maxLength: 120, required: true});
    const [text, textField] = input("sn-text", "Text", a ? a.text : "", "What does not work, for whom, and what can people do meanwhile? No addresses and no names of devices.", {maxLength: 2000, rows: 4}), picks = d.offers.map(o => { const e = h("input", {type: "checkbox", value: o.id, checked: !!a && a.ids.includes(o.id)}); return h("label", null, e, h("span", null, o.name)); });
    const time = (id, label, t, help) => input(id, label, local(t), help, {type: "datetime-local"}), [start, startField] = time("sn-start", "Begins", a ? a.start : c ? c.start : d.now, "In the time zone of this computer."), [end, endField] = time("sn-end", "Ends", a && a.end, null), [expected, expectedField] = time("sn-expected", "Expected to work again", a && a.expected, "Optional. Only if you know it.");
    const [about, aboutField] = choose("sn-incident", "Incident of the monitoring", [["", "None"], ...(a && a.incident && !d.cases.some(x => x.id === a.incident) ? [[String(a.incident), "Incident " + a.incident]] : []), ...d.cases.map(x => [String(x.id), `${x.name}, since ${when(x.start)}`])], a && a.incident ? String(a.incident) : incident ? String(incident) : "", "Only people who may see incidents get the link.");
    const sync = () => { endField.hidden = kind.value === "incident" && !(a && a.end); end.required = kind.value === "maintenance"; expectedField.hidden = kind.value !== "incident"; aboutField.hidden = impactField.hidden = kind.value !== "incident"; }; kind.addEventListener("change", sync); sync();
    const box = dialog(a ? "Change the announcement" : "New announcement", h("form", {class: "stack", onsubmit: async ev => { ev.preventDefault(); bad.textContent = "";
      const body = {kind: kind.value, ...(kind.value === "incident" ? {impact: impact.value} : {}), title: title.value.trim(), text: text.value.trim(), offers: picks.map(p => p.querySelector("input")).filter(e => e.checked).map(e => Number(e.value)), start: a && local(a.start) === start.value ? a.start : seconds(start.value) || Math.round(Date.now() / 1000), end: endField.hidden ? a ? a.end : null : seconds(end.value), expected: expectedField.hidden ? null : seconds(expected.value), incident: aboutField.hidden || !about.value ? null : Number(about.value)};
      try { draw(await api("/api/page/news" + (a ? "/" + a.id : ""), {body})); box.close(); say("The announcement is on the page"); } catch (e) { bad.textContent = e.message; } }},
    h("div", {class: "fields"}, kindField, impactField), titleField, textField, picks.length ? h("fieldset", null, h("legend", null, "Which services does it affect?"), h("div", {class: "partpick"}, picks), h("p", {class: "dim small"}, "None: it is for everybody.")) : null, h("div", {class: "fields"}, startField, endField, expectedField), aboutField, d.conf.audience === "private" ? h("p", {class: "hint"}, "The page is still private: only administrators of this page see the announcement.") : null, bad, h("div", {class: "row"}, h("button", {class: "primary"}, a ? "Save" : "Post it"), button("Cancel", null, () => box.close()))));
    title.focus();
  }
  function update(a) {
    const bad = errorLine(), [text, textField] = input("su-text", "What is new?", "", null, {maxLength: 1000, rows: 3}), [done, doneField] = check("su-done", a.kind === "incident" ? "It works again: this is over" : "This is over", false);
    const box = dialog("News about: " + a.title, h("form", {class: "stack", onsubmit: async ev => { ev.preventDefault(); bad.textContent = ""; try { draw(await api(`/api/page/news/${a.id}/update`, {body: {text: text.value.trim(), done: done.checked}})); box.close(); say("Saved"); } catch (e) { bad.textContent = e.message; } }}, textField, doneField, bad, h("div", {class: "row"}, h("button", {class: "primary"}, "Save"), button("Cancel", null, () => box.close()))));
    text.focus();
  }
}
