// The health calendar: one square for each day, and what happened on it.
import {api, choose, dayText, duration, errorLine, h, monitorTabs, percentText, plural, queryText, shareText, state, statusIcon, table, when} from "/api.js";
import {historyCharts} from "/charts.js";
import {icon} from "/icons.js";
import {stateBadge} from "/incidents.js";

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"], WORD = {healthy: "healthy", attention: "with warnings", problem: "with an outage", untested: "without enough data"};

export async function calendarPage(main, _, query) {
  const error = errorLine(), title = h("h2", {class: "big", role: "status"}), body = h("div", {class: "stack"}), detail = h("div", {class: "stack"}), tools = h("div", {class: "row"});
  let month = /^\d{4}-\d\d$/.test(query.get("month") || "") ? query.get("month") : "", site = query.get("site") || "", day = /^\d{4}-\d\d-\d\d$/.test(query.get("day") || "") ? query.get("day") : "", turn = 0;
  if (day && !month) month = day.slice(0, 7);
  main.append(h("div", {class: "pagehead"}, h("h1", null, "Network health calendar"), h("p", {class: "lead"}, "How each day went. Choose a day to see what happened.")), monitorTabs("calendar"), error, tools, body, detail);
  const keep = () => history.replaceState(null, "", "#/calendar" + queryText({month, day, site}));
  const step = (to, name, pic) => h("button", {type: "button", class: "square", "aria-label": name, title: name, disabled: !to, onclick: () => { month = to; day = ""; detail.replaceChildren(); load(name); }}, icon(pic, 20));
  async function load(focus) {
    const mine = ++turn;
    let d;
    try { d = await api("/api/calendar" + queryText({month, site})); } catch (e) { if (e.status !== 401) error.textContent = e.message; return; }
    if (mine !== turn || !main.isConnected) return;
    error.textContent = ""; month = d.month; keep();
    title.textContent = dayText(month, {month: "long", year: "numeric"}) + (state.me.here || d.sites.length > 1 ? "" : ", " + d.sites[0].name);
    const pick = d.sites.length > 1 && choose("c-site", "Location", d.sites.map(x => [String(x.id), x.name]), String(d.site));
    if (pick) pick[0].addEventListener("change", () => { site = pick[0].value; day = ""; detail.replaceChildren(); load(); });
    tools.replaceChildren(step(d.earlier, "Earlier month", "back"), title, step(d.later, "Later month", "arrow"), ...(pick ? [h("div", {class: "side"}, pick[1])] : []));
    if (focus) { const b = [...tools.querySelectorAll("button")].find(b => b.getAttribute("aria-label") === focus && !b.disabled) || tools.querySelector("button:not(:disabled)"); if (b) b.focus(); }
    const cells = [...Array(d.weekday).fill(null), ...d.days], weeks = [];
    while (cells.length % 7) cells.push(null);
    for (let i = 0; i < cells.length; i += 7) weeks.push(cells.slice(i, i + 7));
    const cell = x => { if (!x) return h("td", {class: "none"}); const n = Number(x.date.slice(8)); if (x.future) return h("td", null, h("span", {class: "calday future"}, n));
      const more = x.status === "problem" ? (x.down ? duration(x.down) : "") : x.status === "attention" ? (x.slow ? "slow" : plural(x.warnings, "warning")) : "";
      return h("td", null, h("button", {type: "button", class: "calday " + x.status, "aria-pressed": x.date === day, "aria-label": `${dayText(x.date)}: ${d.labels[x.status]}${x.down ? ", down for " + duration(x.down) : ""}`, "data-day": x.date, onclick: () => open(x.date)}, h("span", {class: "row nowrap spread"}, h("b", null, n), statusIcon(x.status, 18)), h("span", {class: "small calnote"}, more, x.today && !more ? "today" : ""))); };
    const r = d.reporting;
    body.replaceChildren(...(r && !r.current ? [h("p", {class: "row nowrap start"}, statusIcon("untested", 20), h("span", null, h("b", null, `${r.name}: ${r.status_text}. `), r.seen ? `The last report is from ${when(r.seen)}. What happened afterwards is not known here.` : "It has never reported."))] : []), h("div", {class: "tiles four"}, fact("Available", percentText(d.uptime), d.uptime !== null && shareText(d.share)), fact("Down in total", d.watched ? d.down ? duration(d.down) : "0 min" : "–"), fact("Incidents", d.incidents), fact("Watched", d.watched ? duration(d.watched) : "–")),
      h("section", {class: "panel"}, h("table", {class: "calendar"}, h("caption", {class: "offscreen"}, title.textContent), h("thead", null, h("tr", null, DAYS.map(x => h("th", {scope: "col"}, x)))), h("tbody", null, weeks.map(w => h("tr", null, w.map(cell))))),
        h("ul", {class: "legend"}, Object.keys(WORD).map(k => h("li", null, statusIcon(k, 18), `${plural(d.count[k], "day")} ${WORD[k]}`))), h("p", {class: "dim small"}, "Green: nothing that is watched was interrupted. Yellow: something was slow, or an early warning appeared. Red: a confirmed outage. Gray: less than half of the day was watched. Planned maintenance does not count.")));
    if (day) await open(day, true);
  }
  const fact = (name, value, more) => h("article", {class: "tile"}, h("p", {class: "dim"}, name), h("p", {class: "big"}, String(value)), more && h("p", {class: "dim small"}, more));
  async function open(date, first) {
    const mine = ++turn;
    day = date; keep();
    for (const b of body.querySelectorAll("[data-day]")) b.setAttribute("aria-pressed", b.dataset.day === date);
    let d;
    try { d = await api("/api/calendar/" + date + queryText({site})); } catch (e) { if (e.status !== 401) error.textContent = e.message; return; }
    if (mine !== turn || !detail.isConnected) return;
    const chart = h("div", {class: "stack tight"}), values = h("div"), numbers = h("details", {ontoggle: () => d.series && historyCharts(chart, values, d.series)}, h("summary", null, "Show as a table"), values), head = h("h2", {tabIndex: -1}, dayText(date));
    detail.replaceChildren(h("section", {class: "panel verdictbox " + d.status}, h("div", {class: "state " + d.status}, statusIcon(d.status, 32), h("div", null, head, h("p", null, d.label))), h("p", {class: "dim"}, d.watched ? `Available ${percentText(d.uptime)} of the time that was watched (${duration(d.watched)})${d.down ? ", down for " + duration(d.down) : ""}${d.slow ? ", " + plural(d.slow, "slow period") : ""}.${d.down && !d.outages ? " It was missing after planned maintenance." : ""}${shareText(d.share) ? ` Only ${shareText(d.share).replace("watched ", "").replace(" of the time", "")} of the day was watched; nothing is known about the rest.` : ""}` : "Nothing was watched on this day."),
      d.warnings.length ? [h("h3", null, "New early warnings"), h("ul", null, d.warnings.map(w => h("li", null, w)))] : null),
      h("section", {class: "panel"}, h("h3", null, "Incidents"), d.incidents.length ? h("ul", {class: "plainlist"}, d.incidents.map(i => h("li", {class: "row spread"}, h("span", null, h("a", {href: "#/incidents/" + i.id}, i.title), h("span", {class: "dim"}, ` ${duration((i.end || d.now) - i.start)}`)), stateBadge(i)))) : h("p", {class: "dim"}, "None on this day.")),
      ...(d.parts.length ? [h("section", {class: "panel"}, h("h3", null, "Each part"), table(["Part", {text: "Available", num: true}, {text: "Down", num: true}], d.parts.map(p => [h("b", null, p.name), percentText(p.uptime), p.down ? duration(p.down) : "–"]), {label: "Each part"}))] : []), ...(d.series ? [h("section", {class: "panel"}, h("h3", null, d.series.name + " on this day"), chart, numbers)] : []));
    if (d.series) historyCharts(chart, values, d.series);
    if (!first) { head.focus({preventScroll: true}); detail.scrollIntoView({block: "nearest"}); }
  }
  state.leave = () => { turn++; };
  await load();
}
