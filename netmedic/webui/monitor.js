// Monitoring: how things are now, when something failed, how fast it was, and the weekly and monthly reports.
import {advanced, api, button, can, duration, errorLine, h, linkButton, monitorTabs, percentText, shareText, plural, poll, say, state, statusIcon, statusText, table, upper, when} from "/api.js";
import {historyCharts, timeAxis, timeline} from "/charts.js";
import {explain} from "/help.js";
import {icon} from "/icons.js";
import {section} from "/reports.js";

const PIC = {gateway: "gateway", internet: "internet", dns: "dns"}, WORD = {gateway: "Gateway", dns: "DNS"};
const remember = {period: "24h", target: null, graphs: null};

export function monitorPage(main, _, query) {
  if (query.get("period")) remember.period = query.get("period");
  if (query.get("target")) { remember.target = query.get("target"); remember.graphs = true; }
  const error = errorLine(), now = h("section", {class: "panel summary", "aria-label": "Right now"}, h("p", {class: "dim"}, "Loading…")), periods = h("div", {class: "segments", role: "group", "aria-label": "Period"}), body = h("div", {class: "stack"});
  const rows = h("div", {class: "watchlist"}), legend = h("ul", {class: "legend"}), events = h("div"), graphs = h("div"), values = h("div"), picker = h("select", {id: "watch-target"}), reports = h("div");
  const folded = h("details", {class: "panel", open: remember.graphs ?? advanced(), ontoggle: ev => { remember.graphs = ev.target.open; if (ev.target.open) drawGraphs(); }}, h("summary", null, "Graphs of speed and availability"),
    h("div", {class: "stack"}, h("div", {class: "row"}, h("label", {htmlFor: "watch-target"}, "Show"), picker), graphs, h("details", {ontoggle: ev => { if (ev.target.open) drawGraphs(); }}, h("summary", null, "Show as a table"), values)));
  main.append(h("div", {class: "pagehead"}, h("h1", null, "Monitoring"), h("p", {class: "lead"}, `What NetMedic sees from the server ${state.me.host}, day and night.`)), monitorTabs("monitor"), error, now, body);
  let d = null, all = false, turn = 0, built = false;
  picker.addEventListener("change", () => { remember.target = picker.value; drawGraphs(); });

  async function load(alive = () => true) {
    const wanted = remember.period, mine = ++turn;
    let next;
    try { next = await api("/api/monitor?period=" + wanted); } catch (e) { if (e.status === 400 && wanted !== "24h") { remember.period = "24h"; return load(alive); } throw e; }
    if (!alive() || mine !== turn) return;
    d = next; error.textContent = "";
    draw();
    if (folded.open) await drawGraphs();
  }
  function choose(key) {
    remember.period = key; all = false;
    history.replaceState(null, "", "#/monitor?period=" + key);
    say("The last " + d.periods.find(p => p.key === key).label.replace("1 hour", "hour"));
    load().catch(failed);
  }
  function draw() {
    drawNow();
    if (!d.targets.length && !d.on) { body.replaceChildren(); built = false; return; }
    if (!built) {
      built = true;
      body.replaceChildren(h("div", {class: "row spread"}, h("h2", {class: "big"}, "Over time"), periods),
        h("section", {class: "panel"}, h("div", {class: "sectionhead flush"}, h("h3", null, "When it worked, and when it did not"), h("p", {class: "dim"}, "Each line is one part. Point at a mark to see when it began and ended.")), rows, legend), h("section", {class: "panel"}, h("h3", null, "Interruptions and slow periods"), events),
        folded,
        h("section", {class: "panel"}, h("h3", null, "Health reports"), reports));
      drawReports();
    }
    const at = periods.contains(document.activeElement);
    periods.replaceChildren(...d.periods.map(p => h("button", {type: "button", "aria-pressed": p.key === d.period.key, onclick: () => choose(p.key)}, p.label)));
    if (at) periods.querySelector('[aria-pressed="true"]').focus();
    drawRows(); drawEvents();
    const names = d.targets.map(t => t.key);
    if (!names.includes(remember.target)) remember.target = names.includes("internet") ? "internet" : names[0];
    if (picker.dataset.names !== names.join()) { picker.dataset.names = names.join(); picker.replaceChildren(...d.targets.map(t => h("option", {value: t.key, selected: t.key === remember.target}, t.name))); }
  }

  function drawNow() {
    const admin = can("monitoring"), every = d.interval < 60 ? d.interval + " seconds" : d.interval === 60 ? "minute" : d.interval / 60 + " minutes";
    const problem = d.problem && h("p", {class: "row nowrap start"}, statusIcon("attention", 20), h("span", null, d.problem));
    if (!d.on) {
      const start = h("button", {type: "button", class: "primary big", onclick: async () => { start.disabled = true; try { await api("/api/settings", {body: {monitor: true}}); say("Monitoring is on"); await new Promise(r => setTimeout(r, 700)); await load(); } catch (e) { error.textContent = e.message; start.disabled = false; } }}, icon("pulse", 18), h("span", null, "Turn on monitoring"));
      now.replaceChildren(h("div", {class: "summarymain"}, h("div", {class: "state untested"}, statusIcon("untested", 44), h("div", null, h("p", {class: "verdict"}, "Monitoring is turned off"), h("p", {class: "dim"}, "NetMedic tests only when somebody starts a test."))), problem,
        h("ul", {class: "good"}, ["Tests the router, the internet, name lookup and your saved services by itself, for example every minute", "Shows when something failed, for how long, and what share of the time it worked", "Can send a message by email or to a chat when something fails and when it works again", "Stays small: a few test packets each time, and everything is stored on this server only"].map(t => h("li", null, icon("arrow", 18), h("span", null, t)))),
        h("div", {class: "row"}, admin ? [start, linkButton("Choose what to watch", "settings", "#/settings/monitoring")] : h("p", null, "An administrator can turn it on in the settings."))));
      return;
    }
    const down = d.targets.filter(t => t.watched_now && t.status === "problem");
    now.replaceChildren(h("div", {class: "summarymain"}, h("div", {class: "state " + d.status}, statusIcon(d.status, 44), h("div", null, h("p", {class: "dim"}, "Right now"), h("p", {class: "verdict"}, d.headline))), d.text && h("p", null, d.text), problem, d.note && h("p", {class: "dim"}, d.note),
      down.length && down[0].since ? h("p", null, `Since ${when(down[0].since)} (${duration(d.now - down[0].since)}).`) : null,
      d.maintenance.map(m => h("p", {class: "row nowrap start"}, icon("tools", 18), h("span", null, `Planned maintenance until ${when(m.end, true)}: ${m.name}. No messages are sent, and this time does not count.`))),
      h("p", {class: "dim"}, d.running ? `Tested every ${every}.` : "", d.since ? ` The history begins ${when(d.since)}.` : ""),
      h("div", {class: "row"}, down.length ? [linkButton("See what changed", "compare", "#/changes", {class: "button primary"}), linkButton("Test it now", "heart", "#/")] : null, admin && linkButton("Settings", "settings", "#/settings/monitoring"))));
  }

  function drawRows() {
    if (rows.querySelector("[data-hover]")) return;            // do not move the picture under the pointer
    const wide = body.clientWidth > 760;
    rows.classList.toggle("wide-rows", wide);
    rows.replaceChildren(...d.targets.map(t => {
      const box = h("div", {class: "chart"}), st = t.watched_now ? t.status : "stopped";
      const numbers = t.uptime === null ? h("span", {class: "dim"}, t.planned.length ? "Only planned maintenance in this time" : t.watched.length ? "Watched since a moment ago" : "Nothing was recorded in this time") : [h("b", null, percentText(t.uptime)), " available", t.outages ? h("span", {class: "dim"}, ` · ${plural(t.outages, "interruption")}, ${duration(t.down_seconds)} in total`) : h("span", {class: "dim"}, t.down_seconds ? ` · down for ${duration(t.down_seconds)}` : " · no interruption"), shareText(t.share) && h("span", {class: "dim"}, " · " + shareText(t.share))];
      const row = h("article", {class: "watchrow"}, h("div", {class: "watchhead"}, icon(PIC[t.kind] || t.icon || "app", 22), h("div", null, h("div", {class: "row"}, h("h4", null, t.name), WORD[t.kind] && explain(WORD[t.kind]), h("span", {class: "badge " + (st === "stopped" ? "untested" : st)}, statusIcon(st, 16), st === "stopped" ? "No longer watched" : st === "healthy" ? "Working" : st === "problem" ? "Down" : st === "attention" ? "Unsteady" : "No result yet")),
        h("p", null, numbers), t.detail && t.status !== "healthy" && advanced() ? h("p", {class: "dim small"}, upper(t.detail)) : null)), box);
      box.draw = () => timeline(box, t, d.period);
      return row;
    }), h("div", {class: "watchrow axis"}, h("span"), h("div", {class: "chart"})));
    for (const box of rows.querySelectorAll(".watchrow:not(.axis) .chart")) box.draw();
    timeAxis(rows.querySelector(".axis .chart"), d.period);
    const kinds = d.targets.flatMap(t => t.events.map(e => e.kind)), item = (cls, text) => h("li", null, h("i", {class: "mark " + cls}), text);
    legend.replaceChildren(item("up", "Working"), item("down", "Down"), ...(kinds.includes("slow") ? [item("slow", "Slow or losing data")] : []), ...(d.targets.some(t => t.planned.length) ? [item("planned", "Planned maintenance")] : []), item("none", "Nobody watched"));
  }

  function drawEvents() {
    const list = all ? d.incidents : d.incidents.slice(0, 8), tech = can("technical details") && advanced();
    if (!d.incidents.length) { events.replaceChildren(h("p", {class: "row nowrap start"}, d.targets.some(t => t.uptime !== null) ? [statusIcon("healthy", 20), h("span", null, "None in this time.")] : h("span", {class: "dim"}, "Nothing was recorded in this time."))); return; }
    events.replaceChildren(table(["What", "Began", "Ended", "Lasted", "Note"], list.map(i => [h("span", {class: "row nowrap start"}, statusIcon(i.planned ? "stopped" : i.kind === "down" ? "problem" : "attention", 20), h("span", null, h("b", null, i.headline), !i.end && h("span", null, h("br"), i.meaning), tech && i.detail && h("span", {class: "dim small"}, h("br"), upper(i.detail)))),
      when(i.start), i.end ? when(i.end) : h("b", null, "Still going on"), duration((i.end || d.now) - i.start), h("span", {class: "pre"}, [i.planned && "Planned maintenance", i.cause && "Because of: " + i.cause, i.cut && "Nobody watched when it ended", i.told && "A message was sent"].filter(Boolean).join("\n") || "–")]), {label: "Interruptions and slow periods"}),
      ...(d.incidents.length > 8 ? [h("div", {class: "row"}, button(all ? "Show fewer" : `Show all ${d.incidents.length}`, null, () => { all = !all; drawEvents(); }), d.more ? h("span", {class: "dim"}, `${d.more} older ones are not listed. Choose a shorter period.`) : null)] : []));
  }

  let graphTurn = 0;
  async function drawGraphs() {
    if (!folded.open || !d || !remember.target || graphs.querySelector("[data-hover]") || !d.targets.length) return;
    const mine = ++graphTurn;
    try {
      const g = await api(`/api/monitor/series?period=${d.period.key}&target=${encodeURIComponent(remember.target)}`);
      if (mine === graphTurn && graphs.isConnected) historyCharts(graphs, values, g);
    } catch (e) { if (e.status !== 401) graphs.replaceChildren(h("p", {class: "dim"}, e.message)); }
  }

  async function drawReports() {
    try {
      const list = await api("/api/monitor/reports"), day = t => when(t).split(/[ ,]/)[0];
      reports.replaceChildren(list.length ? h("ul", {class: "plainlist"}, list.slice(0, 12).map(r => h("li", null, h("a", {href: "#/health/" + r.id}, r.title), h("span", {class: "dim"}, r.running ? ` This ${r.kind} so far` : ` ${day(r.start)} to ${day(r.end - 1)}`)))) : h("p", {class: "dim"}, "The first report will be here when something has been recorded."),
        h("p", {class: "dim small"}, "NetMedic makes a report by itself at the end of each week and month."));
    } catch (e) { reports.replaceChildren(h("p", {class: "dim"}, e.message)); }
  }

  const failed = e => { if (e.status !== 401) error.textContent = e.message; }, resized = () => { clearTimeout(resized.timer); resized.timer = setTimeout(() => { if (d && built) { drawRows(); drawGraphs(); } }, 200); };
  addEventListener("resize", resized);
  const stop = poll(load, 15000, failed);
  state.leave = () => { stop(); clearTimeout(resized.timer); removeEventListener("resize", resized); };
}

/** One weekly or monthly report. */
export async function healthPage(main, id) {
  const page = h("article", {class: "panel paper"}, h("p", {class: "dim"}, "Loading…")), path = (format, more = "") => `/api/monitor/reports/${encodeURIComponent(id)}?format=${format}${more}`, file = (text, format) => h("a", {class: "button", href: path(format, "&download=1")}, icon("download", 18), h("span", null, text));
  main.append(h("nav", {class: "crumbs", "aria-label": "Way back"}, h("a", {href: "#/monitor"}, icon("back", 16), "Back to monitoring")), h("div", {class: "pagehead"}, h("h1", null, "Network health report")),
    h("div", {class: "row"}, h("a", {class: "button", target: "_blank", rel: "noopener", href: path("html", "&print=1")}, icon("print", 18), h("span", null, "Print or save as PDF")), file("Web page", "html"), file("Text file", "text"), file("JSON", "json")), page);
  const r = await api(path("json"));
  page.replaceChildren(h("header", null, h("h2", null, r.title), h("p", {class: "dim mono"}, r.id)), ...r.sections.map(section), h("footer", {class: "dim"}, `Made by NetMedic ${r.version}. ${statusText(r.status)}.`));
}
/** The line about monitoring on the home page. */
export function watchLine(m) {
  if (m.on) return [h("p", {class: "row nowrap start"}, statusIcon(m.status, 18), h("span", null, "Watched all the time: ", h("a", {href: "#/monitor", "data-key": "monitor"}, m.headline), m.problem && h("span", {class: "dim"}, " " + m.problem))),
    m.warnings ? h("p", {class: "row nowrap start"}, statusIcon("attention", 18), h("a", {href: "#/warnings", "data-key": "warnings"}, plural(m.warnings, "early warning"))) : null];
  if (m.problem) return h("p", {class: "row nowrap start"}, statusIcon("attention", 18), h("span", null, "Monitoring does not run: ", h("a", {href: "#/monitor"}, m.problem)));
  return can("monitoring") ? h("p", {class: "dim"}, "NetMedic can also watch the network by itself. ", h("a", {href: "#/monitor"}, "See how")) : null;
}
