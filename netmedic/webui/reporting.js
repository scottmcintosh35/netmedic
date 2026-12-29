// The reports: which there are, what each is about, and a preview that shows exactly what is printed or saved.
import {api, can, check, choose, errorLine, failure, h, loading, queryText, state, when} from "/api.js";
import {icon} from "/icons.js";
import {mailingPart} from "/mailings.js";
import {section} from "/reports.js";

export async function reportsPage(main, id, query) {
  return id ? onePage(main, id, query) : listPage(main);
}

async function listPage(main) {
  const cards = h("ul", {class: "reportcards"}, h("li", null, loading())), done = h("div"), mail = h("div");
  main.append(h("div", {class: "pagehead"}, h("h1", null, "Reports"), h("p", {class: "lead"}, "Choose what you want to know. Each report is made from what was recorded, says how complete that is, and can be printed or saved.")), cards, mail, done);
  const d = await api("/api/reports");
  cards.replaceChildren(...d.kinds.map(k => h("li", null, h("a", {class: "reportcard", href: "#/reports/" + k.id}, icon(k.icon, 26), h("span", null, h("b", null, k.label), h("span", {class: "dim small"}, k.text))))));
  if (!state.me.here) return;
  if (can("alerts")) mailingPart(mail).catch(e => { if (e.status !== 401) mail.replaceChildren(failure(e)); });
  const list = (await api("/api/monitor/reports")).filter(r => !r.running), day = t => when(t).split(/[ ,]/)[0];
  done.replaceChildren(h("section", {class: "panel"}, h("h2", null, "Finished weeks and months"), h("p", {class: "dim"}, "NetMedic makes these by itself. Their numbers stay, also after the single values were deleted."),
    list.length ? h("ul", {class: "plainlist"}, list.slice(0, 24).map(r => h("li", null, h("a", {href: "#/health/" + r.id}, r.title), h("span", {class: "dim"}, ` ${day(r.start)} to ${day(r.end - 1)}`)))) : h("p", null, "There is none yet. The first one comes when a week is over.")));
}

const FIELDS = ["period", "date", "from", "to", "site", "device", "incident", "group", "place", "department", "hide", "appendix"];
async function onePage(main, id, query) {
  const f = Object.fromEntries(FIELDS.map(k => [k, query.get(k) || ""])), error = errorLine(), fields = h("div", {class: "fields"}, loading()), page = h("article", {class: "panel paper reportpaper", "aria-live": "polite"}, loading()), head = h("div", {class: "pagehead"});
  const file = (text, format, name = "download") => h("a", {class: "button", "data-format": format}, icon(name, 18), h("span", null, text)), print = h("a", {class: "button primary", target: "_blank", rel: "noopener"}, icon("print", 18), h("span", null, "Print or save as PDF"));
  const files = [file("Web page", "html"), file("Text file", "text"), file("Spreadsheet (CSV)", "csv"), file("JSON", "json")];
  main.append(h("nav", {class: "crumbs", "aria-label": "Way back"}, h("a", {href: "#/reports"}, icon("back", 16), "All reports")), head, error, h("section", {class: "panel", "aria-label": "Options"}, fields, h("div", {class: "row"}, print, files)), page);
  const d = await api("/api/reports?for=" + encodeURIComponent(id)), k = d.kinds.find(x => x.id === id);
  if (!k) { head.append(h("h1", null, "Reports")); fields.replaceChildren(h("p", null, "This report does not exist, or your account may not see it, or it needs a connection that is not set up.")); print.remove(); files.forEach(e => e.remove()); page.remove(); return; }
  head.append(h("h1", null, k.label), h("p", {class: "lead"}, k.text));
  if (k.periods.length && !k.periods.includes(f.period)) f.period = f.date ? "day" : f.from ? "custom" : k.periods[0];
  if (f.hide === "" && d.appendix) f.hide = d.hide ? "1" : "0";
  let turn = 0, wait = null;
  const changed = () => { clearTimeout(wait); wait = setTimeout(() => draw().catch(() => {}), 60); };
  const pick = (key, label, options, help) => { const [e, box] = choose("r-" + key, label, options, f[key], help); e.addEventListener("change", () => { f[key] = e.value; shape(); changed(); }); return box; };
  const day = (key, label) => { const e = h("input", {type: "date", id: "r-" + key, value: f[key], max: d.today, onchange: () => { f[key] = e.value; changed(); }}); return h("div", {class: "field"}, h("label", {htmlFor: "r-" + key}, label), e); };
  const boxes = {date: day("date", "Day"), from: day("from", "First day"), to: day("to", "Last day")};
  /** Which fields belong to the choices: the days only when somebody chooses them, the period not for a single incident. */
  function shape() { for (const [key, box] of Object.entries(boxes)) box.hidden = f.period !== (key === "date" ? "day" : "custom") || !!f.incident; if (about.period) about.period.hidden = !!f.incident; if (about.site) about.site.hidden = !!f.incident; }
  const named = (list, all) => [["", all], ...list.map(x => [x, x])], about = {};
  for (const a of k.asks) {
    if (a === "period") about.period = pick("period", "Period", k.periods.map(p => [p, d.periods[p]]));
    if (a === "site" && d.sites.length > 1) about.site = pick("site", "Location", [...(k.id === "location" ? [] : [["", "All locations"]]), ...d.sites.map(x => [String(x.id), x.name])]);
    if (a === "device") about.device = devicePick();
    if (a === "group") about.group = pick("group", "Kind", [["", "All kinds"], ["network", "Network equipment"], ...(d.categories || [])]);
    if (a === "place" && (d.locations || []).length) about.place = pick("place", "Location", named(d.locations, "All locations"));
    if (a === "department" && (d.departments || []).length) about.department = pick("department", "Department", named(d.departments, "All departments"));
    if (a === "incident") about.incident = pick("incident", "Incident", [["", "All of a period"], ...(d.incidents || []).map(x => [String(x.id), x.text]), ...(f.incident && !(d.incidents || []).some(x => String(x.id) === f.incident) ? [[f.incident, "Incident " + f.incident]] : [])]);
  }
  /** A list to choose from, or with very many devices a field that finds them by name. */
  function devicePick() {
    const all = d.devices || [], none = k.id === "device" ? "All important devices" : "All devices";
    if (all.length <= 300) return pick("device", "Device", [["", none], ...all.map(([n, name]) => [String(n), name])]);
    const twice = new Set(all.map(x => x[1]).filter((x, i, l) => l.indexOf(x) !== i)), text = ([n, name]) => twice.has(name) ? `${name} (${n})` : name, by = new Map(all.map(x => [text(x), String(x[0])])), now = all.find(x => String(x[0]) === f.device);
    const e = h("input", {type: "search", id: "r-device", value: now ? text(now) : "", placeholder: none, autocomplete: "off", onchange: () => { const n = by.get(e.value.trim()); if (e.value.trim() && !n) { error.textContent = "There is no device with this name."; return; } f.device = n || ""; changed(); }}), names = h("datalist", {id: "r-devices"});
    e.setAttribute("list", "r-devices");
    e.addEventListener("input", () => { const q = e.value.trim().toLowerCase(); names.replaceChildren(...(q ? [...by.keys()].filter(x => x.toLowerCase().includes(q)).slice(0, 40) : []).map(x => h("option", {value: x}))); });
    return h("div", {class: "field"}, h("label", {htmlFor: "r-device"}, "Device"), e, names);
  }
  const flags = d.appendix ? [["hide", "Hide private details", "Addresses, serial numbers and names of persons are left out or replaced. Passwords and tokens are never in a report."], ["appendix", "Add the technical part", "Technical reasons and addresses, for whoever works on it."]].map(([key, label, help]) => { const [e, box] = check("r-" + key, label, f[key] === "1", help); e.addEventListener("change", () => { f[key] = e.checked ? "1" : key === "hide" ? "0" : ""; changed(); }); return box; }) : [];
  fields.replaceChildren(...Object.entries(about).flatMap(([key, box]) => key === "period" ? [box, ...Object.values(boxes)] : [box]), ...flags);
  shape();
  async function draw() {
    const mine = ++turn, chosen = {...f}; error.textContent = "";
    if (f.period !== "day" || f.incident) chosen.date = "";
    if (f.period !== "custom" || f.incident) chosen.from = chosen.to = "";
    if (f.incident) chosen.period = chosen.site = "";
    if (f.period === "day" && !f.date && !f.incident || f.period === "custom" && !(f.from && f.to) && !f.incident) { page.replaceChildren(h("p", {class: "dim"}, f.period === "day" ? "Choose the day." : "Choose the first and the last day.")); return; }
    const text = queryText(chosen), path = (format, more = "") => `/api/reports/${id}${text || "?"}${text ? "&" : ""}format=${format}${more}`;
    history.replaceState(null, "", `#/reports/${id}${text}`);
    print.href = path("html", "&print=1");
    for (const e of files) e.href = path(e.dataset.format, "&download=1");
    page.classList.add("waits");
    try {
      const r = await api(path("json"));
      if (mine !== turn) return;
      files[2].hidden = !r.table;
      page.classList.toggle("wide", !!r.wide);
      const b = state.me.brand, logo = b && (b.logo.light || b.logo.dark) ? h("img", {class: "paperlogo", src: document.documentElement.dataset.theme === "dark" ? b.logo.dark || b.logo.light : b.logo.light || b.logo.dark, alt: b.organization || "Logo"}) : "";
      page.replaceChildren(h("header", null, logo, h("div", null, b && b.organization ? h("p", {class: "dim small"}, b.organization) : "", h("h2", null, r.title), h("p", {class: "dim mono"}, r.id))), ...r.sections.map(section), h("footer", {class: "dim"}, `Made by NetMedic ${r.version} on ${when(r.created)}.` + (r.hidden && can("technical details") ? " Private details are replaced by placeholders." : "")));
    } catch (e) { if (mine === turn && e.status !== 401) page.replaceChildren(failure(e, draw)); }
    finally { if (mine === turn) page.classList.remove("waits"); }
  }
  state.leave = () => { turn = -1; clearTimeout(wait); };
  await draw();
}
