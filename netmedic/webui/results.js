// One run: live progress, then the result in plain English, with the technical part folded away.
import {advanced, api, badge, button, can, confirmButton, copy, errorLine, h, lasted, linkButton, msText, plural, say, state, statusIcon, statusText, table, upper, when} from "/api.js";
import {formLink, launch, star} from "/advanced.js";
import {delayChart, diagram, ring} from "/charts.js";
import {explain} from "/help.js";
import {icon} from "/icons.js";
import {aboutHere} from "/merakiparts.js";
import {ticketBox} from "/tickets.js";

const MARK = {ok: "✔", warn: "!", bad: "✖", info: "·", skip: "–"}, SAY = {ok: "OK", warn: "Warning", bad: "Problem", info: "", skip: "Not tested"};
const ACRONYMS = new Set(["IP", "MAC", "MTU", "TTL", "MOS", "RTT", "TLS", "OID", "VLAN", "PID", "RX", "TX", "DNS", "TCP", "UDP", "ID", "AS", "MSS", "CA"]);
const heading = t => t ? upper(t.split(" ").map(w => ACRONYMS.has(w) ? w : w.toLowerCase()).join(" ")) : "";
const SURE = {confirmed: "Confirmed: this was measured directly.", likely: "Likely: this is the usual reason for what was seen.", possible: "Possible: this is one of several reasons.", unknown: "Unknown: the test cannot tell; more information is needed."};

export function runsTable(jobs, remove) {
  if (!jobs.length) return h("p", {class: "dim"}, "Nothing here yet.");
  const headers = ["Test", "Result", "Finding", "Started"];
  if (remove) headers.push("Actions");
  return table(headers, jobs.map(j => [h("a", {class: j.problem ? null : "mono", href: "#/job/" + j.id, "data-key": j.id}, j.title), badge(j.status), j.headline || j.verdict || "–", h("span", {class: "nobr"}, when(j.started, true)), ...(remove ? [j.ended ? confirmButton("Delete", "Delete for good?", () => remove(j), {"aria-label": "Delete " + j.title}) : ""] : [])]), {label: "Runs"});
}

/** One event of the technical output. plain collects the same as text. */
export function renderEvent(out, e, plain) {
  if (e.t === "head") { plain.push("", e.text); out.append(h("h3", null, e.text)); }
  else if (e.t === "item") {
    plain.push(`  ${MARK[e.severity] || "·"} ${e.text}`, ...(e.hint ? e.hint.split("\n").map(x => "      " + x) : []));
    out.append(h("div", {class: "item " + e.severity}, h("b", {"aria-hidden": "true"}, MARK[e.severity] || "·"), h("span", null, SAY[e.severity] && h("span", {class: "offscreen"}, SAY[e.severity] + ": "), e.text), e.hint ? h("small", null, e.hint) : null));
  } else if (e.t === "table") {
    const rows = [e.headers, ...e.rows.map(r => r.map(c => c[0]))], w = e.headers.map((_, i) => Math.max(...rows.map(r => (r[i] || "").length)));
    plain.push(...rows.map(r => "  " + r.map((c, i) => c.padEnd(w[i])).join("  ").trimEnd()));
    if (e.more) plain.push(`  … and ${e.more} more`);
    out.append(e.rows.length ? h("div", {class: "scroll", tabIndex: 0, role: "region", "aria-label": "Table"}, h("table", null, h("thead", null, h("tr", null, e.headers.map(x => h("th", {scope: "col"}, heading(x))))),
      h("tbody", null, e.rows.map(r => h("tr", null, r.map(([v, style]) => h("td", {class: (style ? "s-" + style : "") + (v.length > 44 ? " long" : "")}, v))))))) : h("p", {class: "dim"}, "None"), e.more ? h("p", {class: "dim"}, `… and ${e.more} more`) : "");
  } else if (e.t === "pairs") {
    plain.push(...e.rows.map(([k, v]) => `  ${k}: ${v}`));
    out.append(h("dl", {class: "kv"}, e.rows.flatMap(([k, v]) => [h("dt", null, k), h("dd", null, v)])));
  } else if (e.t === "line") {
    plain.push(e.text);
    let pre = out.lastElementChild;
    if (!pre || pre.tagName !== "PRE") { if (!e.text.trim()) return; pre = h("pre"); out.append(pre); }
    pre.append(h("span", {class: e.style ? "s-" + e.style : null}, e.text + "\n"));
  }
}
export function scoreDetails(x) {
  if (x.score === null) return h("p", {class: "dim"}, x.why, x.untested.length ? " Not tested: " + x.untested.join(", ") + "." : "");
  return h("div", {class: "scoredetails"}, h("p", null, "The score starts at 100. Points are taken off for each tested part that is not right."),
    x.deductions.length ? h("ul", null, x.deductions.map(d => h("li", null, h("b", null, `${d.part}: −${d.points}`), d.why ? " (" + d.why + ")" : d.part === "Limit" ? " (a failure limits the score)" : ""))) : h("p", null, "Nothing was taken off."),
    x.untested.length ? h("p", {class: "dim"}, "Not tested, and not counted: " + x.untested.join(", ") + ".") : null, h("p", null, h("a", {href: "#/help?q=health+score"}, "How the score is calculated")));
}

export async function jobPage(main, id, query) {
  let job, source, clock, gone = false;
  state.leave = () => { gone = true; if (source) source.close(); clearInterval(clock); };
  try { job = await api("/api/jobs/" + id); } catch (e) { if (e.status !== 401) main.append(h("h1", null, e.message), h("p", null, h("a", {href: "#/"}, "Return Home"))); return; }
  if (gone) return;
  if (query.get("then") === "report" && job.ended && job.status !== "unable") { location.replace("#/report/" + id); return; }
  const w = job.problem && state.me.workflows.find(x => x.id === job.problem), error = errorLine(), plain = [], steps = [], series = [];
  const skew = Date.now() / 1000 - job.now, now = () => Date.now() / 1000 - skew;       // this computer's clock against the server's
  const status = h("span"), time = h("span", {class: "dim"}), live = h("section", {class: "panel", "aria-label": "Progress", hidden: true}), answer = h("div", {class: "stack"}), out = h("div", {class: "out"}), chart = h("div", {class: "stack tight"});
  const technical = h("details", {class: "panel technical", open: !job.problem || advanced() && !w, id: "technical"}, h("summary", null, icon("details", 18), "Technical output"), out);
  main.append(h("nav", {class: "crumbs", "aria-label": "Way back"}, h("a", {href: "#/"}, icon("back", 16), "Home")), h("div", {class: "pagehead"}, h("div", {class: "row"}, h("h1", {class: job.problem ? null : "mono"}, job.title), status, time)), error, live, answer);
  if (can("technical details")) main.append(technical);
  const head = () => { status.replaceChildren(badge(job.status)); time.textContent = job.ended ? `${when(job.started)}, took ${lasted(Math.max(0, job.ended - job.started))}` : lasted(Math.max(0, now() - job.started)); document.title = `${statusText(job.status)}: ${job.title} - NetMedic`; };

  // --- while it runs
  const list = h("ol", {class: "steps"}), current = h("p", {class: "current", role: "status"}), bar = h("progress", {hidden: true, "aria-label": "Progress of this step"}), barText = h("p", {class: "dim"}), picture = h("div");
  const stopping = "Stopping… The test finishes its current step.";
  const cancel = button("Cancel Test", "stop", async ev => { cancel.disabled = true; current.textContent = stopping; try { await api(`/api/jobs/${id}/stop`, {method: "POST"}); } catch (e) { error.textContent = e.message; cancel.disabled = false; } }, {class: "danger"});
  live.append(h("div", {class: "row spread"}, current, cancel), bar, barText, picture, list, chart, h("p", {class: "dim"}, "You can close this page. The test goes on, and you find the result under " + (can("tools") ? "Runs" : "My tests") + "."));
  const STATE = {done: "Completed", running: "Running", waiting: "Waiting", skipped: "Skipped"};
  function drawSteps() {
    list.replaceChildren(...steps.map(x => { const st = x.state === "done" ? {bad: "problem", warn: "attention"}[x.severity] || "done" : x.state;
      return h("li", {class: "step " + st, "aria-current": x.state === "running" ? "step" : null}, statusIcon(st, 20), h("span", null, x.label), h("span", {class: "dim"}, STATE[x.state] + (st === "problem" ? ": problem found" : st === "attention" ? ": needs attention" : ""))); }));
    const run = steps.find(x => x.state === "running"), n = steps.filter(x => x.state !== "waiting").length;
    if (!cancel.disabled) current.textContent = run ? `Step ${n} of ${steps.length}: ${run.label}` : steps.length && n === steps.length ? "Putting the result together…" : "Starting…";
    if (steps.some(x => x.stage)) {
      const order = ["host", "local", "gateway", "internet", "dns", "destination"], worst = {bad: 3, warn: 2, ok: 1}, found = {};
      for (const x of steps) if (x.stage) { const now = found[x.stage] = found[x.stage] || {id: x.stage, status: "waiting", n: 0, on_path: x.stage !== "dns"};
        if (x.state === "running") now.status = "running"; else if (x.state === "done" && now.status !== "running" && (worst[x.severity] || 0) > now.n) { now.n = worst[x.severity] || 0; now.status = {bad: "problem", warn: "attention", ok: "healthy"}[x.severity] || "waiting"; } }
      if (!found.host) found.host = {id: "host", status: "healthy", on_path: true};
      diagram(picture, order.filter(x => found[x]).map(x => found[x]));
    }
  }
  if (!job.ended) { live.hidden = false; current.textContent = "Starting…"; clock = setInterval(head, 500); }
  head();

  // --- afterwards
  async function finish(noOutput) {
    let d;
    try { d = await api(`/api/jobs/${id}/result`); } catch (e) { if (e.status !== 401) error.textContent = e.message; return; }
    if (gone) return;
    const was = !live.hidden;
    job = d.run; head(); live.hidden = true;
    if (query.get("then") === "report" && job.status !== "unable" && job.status !== "stopped") { location.replace("#/report/" + id); return; }
    answer.replaceChildren(...(d.result ? resultView(d, {job, plain, error, w, again}) : toolView(job, plain, error, again)));
    if (d.result && !["stopped", "unable"].includes(job.status)) answer.append((job.values && job.values.target && aboutHere({address: job.values.target})) || "", ticketBox("run", id) || "");
    if (noOutput) out.replaceChildren(h("p", {class: "dim"}, "The output of this run was not stored."));
    else if (!out.children.length) out.append(h("p", {class: "dim"}, job.stopped ? "Stopped before there was any output." : "No output."));
    if (was) { say(`${statusText(job.status)}. ${job.headline || ""}`); scrollTo(0, 0); }
    for (const f of answer.querySelectorAll("[data-draw]")) f.dispatchEvent(new Event("draw"));
  }
  const again = async b => { b.disabled = true; try { const j = await api(`/api/jobs/${id}/again`, {method: "POST"}); location.hash = "#/job/" + j.id; } catch (e) { error.textContent = e.message; b.disabled = false; } };
  let queue = [], timer = null;
  const flush = () => { timer = null; for (const e of queue) renderEvent(out, e, plain); queue = []; };
  let drawn = 0;
  source = new EventSource(`/api/jobs/${id}/events`);
  source.onopen = () => { if (error.dataset.stream) { error.textContent = ""; delete error.dataset.stream; } };
  source.onmessage = async m => {
    const e = JSON.parse(m.data);
    if (e.t === "plan") { steps.length = 0; steps.push(...e.steps.map(x => ({state: "waiting", severity: null, ...x}))); drawSteps(); }
    else if (e.t === "step") { const x = steps.find(y => y.id === e.id); if (x) { x.state = e.state; x.severity = e.severity || null; bar.hidden = true; barText.textContent = ""; if (!live.hidden) drawSteps(); } }
    else if (e.t === "progress") { bar.hidden = false; bar.max = e.total; bar.value = e.done; barText.textContent = e.note || ""; }
    else if (e.t === "sample") { series.push(e); if (!live.hidden && Date.now() - drawn > 900) { drawn = Date.now(); delayChart(chart, series); } }
    else if (e.t === "done") { source.close(); clearInterval(clock); clearTimeout(timer); flush(); await finish(e.no_output); }
    else if (e.t !== "result") { queue.push(e); if (!timer) timer = setTimeout(flush, 80); }
  };
  source.onerror = async () => {
    if (gone || job.ended && source.readyState !== EventSource.CLOSED) return;
    error.dataset.stream = "1"; error.textContent = "The connection to NetMedic was interrupted. The test goes on; reconnecting…";
    try { await api("/api/session").then(x => { if (!x.role) state.expired(); }); } catch { return; }      // signed out, or not reachable
    if (source.readyState === EventSource.CLOSED && !gone) { error.textContent = "The connection to NetMedic was lost. Reload this page to see the result."; }
  };
}

/** A tool without a structured result: its output is the result. */
function toolView(job, plain, error, again) {
  const run = (c, v) => launch(c, v).catch(e => { error.textContent = e.message; }), stop = job.status === "stopped" || job.status === "incomplete";
  return [h("section", {class: "panel verdictbox " + job.status}, h("div", {class: "state"}, statusIcon(job.status, 34), h("div", null, h("p", {class: "verdict"}, statusText(job.status)), h("p", null, job.verdict || (stop ? "The run ended early." : "See the output below.")))), h("div", {class: "row"},
    button("Run Again", "again", ev => again(ev.currentTarget), {class: "primary"}), linkButton("Change options", "settings", formLink(job)),
    job.file && job.code !== 2 && h("a", {class: "button", href: "/api/files/" + encodeURIComponent(job.file), download: job.file}, icon("download", 18), h("span", null, "Download " + job.file)),
    job.command === "capture" && job.file && button("Analyse the capture", "chart", () => run("pcap", {file: job.file})),
    button("Copy output", "copy", ev => copy(plain.join("\n"), ev.currentTarget)), linkButton("Report", "report", "#/report/" + job.id), star(job.command, job.values, {text: true, error})))];
}

function resultView(d, {job, plain, error, w, again}) {
  const r = d.result, tech = can("technical details"), noted = r.findings.filter(f => f.severity === "bad" || f.severity === "warn"), good = [...new Set(r.findings.filter(f => f.severity === "ok").map(f => f.title))];
  const works = noted.length || r.status === "healthy", more = noted.filter((f, i) => f.title !== r.headline && noted.findIndex(x => x.title === f.title) === i);
  const get = b => api(`/api/jobs/${job.id}/report?format=copy`, {text: true}).then(t => copy(t, b)).catch(e => { error.textContent = e.message; });
  const details = h("details", {class: "panel technical", id: "details"}, h("summary", null, icon("details", 18), tech ? "Findings and measurements" : "More details"), detailsOf(r, d.network, tech));
  const actions = h("div", {class: "row actions"}, button("Run Again", "again", ev => again(ev.currentTarget), {class: "primary"}), button("Copy for IT", "copy", ev => get(ev.currentTarget)), linkButton("Download Report", "download", "#/report/" + job.id),
    button("View Technical Details", "details", () => { details.open = true; const t = document.getElementById("technical"); if (t) t.open = true; details.scrollIntoView({block: "start"}); details.querySelector("summary").focus({preventScroll: true}); }), linkButton("Return Home", "home", "#/"));
  const out = [h("section", {class: "panel verdictbox " + r.status}, h("div", {class: "state"}, statusIcon(r.status, 44), h("div", null, h("p", {class: "dim"}, "Result: ", h("b", null, statusText(r.status))), h("h2", {class: "verdict"}, r.headline))), actions),
    h("section", {class: "panel answers"},
      h("div", null, h("h2", null, noted.length ? "What is wrong?" : "What was found?"), h("p", null, r.headline + (/[.?!]$/.test(r.headline) ? "" : ".")), more.length ? h("ul", null, more.map(f => h("li", null, statusIcon(f.status, 18), h("span", null, h("b", null, f.title + ". "), f.explanation)))) : null),
      h("div", null, h("h2", null, "What does it mean?"), h("p", null, r.meaning), noted.length ? h("p", {class: "dim"}, SURE[r.confidence]) : null, r.contact_it ? h("p", {class: "contact"}, icon("user", 18), h("b", null, "IT should help with this.")) : null),
      r.actions.length ? h("div", null, h("h2", null, "What can I do?"), h("ol", null, r.actions.map(a => h("li", null, a)))) : null,
      h("div", null, h("h2", null, "When should I contact IT?"), h("p", null, r.when), h("p", {class: "dim"}, "Give them the report ID ", h("span", {class: "mono"}, job.report_id), "."))) ];
  if (r.watched && r.watched.targets.length) out.push(watchedView(r.watched));
  if (r.call && r.call.mos !== null && r.call.mos !== undefined) out.push(callView(r.call));
  if (r.stages.length) out.push(networkView(r, tech));
  if (r.health && state.me.settings.score && r.health.score !== null) out.push(h("section", {class: "panel"}, h("h2", null, "Network health score"), h("div", {class: "row top"}, ring(r.health.score, r.health.grade), scoreDetails(r.health))));
  else if (r.health && state.me.settings.score) out.push(h("section", {class: "panel"}, h("h2", null, "Network health score"), scoreDetails(r.health)));
  if (works && good.length && noted.length) out.push(h("details", {class: "panel"}, h("summary", null, statusIcon("healthy", 18), plural(good.length, "thing") + (good.length === 1 ? " works" : " work")), h("ul", {class: "good"}, good.map(g => h("li", null, statusIcon("healthy", 16), g)))));
  if (r.limits && r.limits.length) out.push(h("section", {class: "panel limits"}, h("h2", null, "What this test cannot see"), h("ul", null, r.limits.map(x => h("li", null, x)))));
  if (job.note) out.push(h("section", {class: "panel"}, h("h2", null, "Your description"), h("p", null, job.note)));
  out.push(details);
  return out;
}
function networkView(r, tech) {
  const box = h("div", {"data-draw": "1"}), side = h("div", {class: "stageinfo", "aria-live": "polite"}), first = r.stages.find(x => x.status === "problem") || r.stages.find(x => x.status === "attention");
  let chosen = first ? first.id : null;
  function pick(id) { chosen = id; draw(); }
  function draw() {
    diagram(box, r.stages, {selected: chosen, onselect: pick});
    const x = r.stages.find(y => y.id === chosen);
    if (!x) { side.replaceChildren(h("p", {class: "dim"}, "Select a part to see what it does and what was found there.")); return; }
    const found = x.findings.map(n => r.findings[n]).filter(f => f.severity !== "info"), todo = [...new Set(found.filter(f => f.severity === "bad" || f.severity === "warn").flatMap(f => f.actions))].slice(0, 4), seen = [...new Map(found.map(f => [f.title, f])).values()];
    side.replaceChildren(...[h("div", {class: "row"}, h("h3", null, x.label), badge(x.status)), x.name && h("p", {class: "mono"}, x.name), h("p", null, x.what), h("h4", null, "What was seen"), seen.length ? h("ul", null, seen.map(f => h("li", null, statusIcon(f.severity === "skip" ? "untested" : f.status, 18), h("span", null, f.title)))) : h("p", null, x.summary + "."),
      todo.length && [h("h4", null, "What to do next"), h("ol", null, todo.map(t => h("li", null, t)))], tech && found.length && h("details", null, h("summary", null, "Technical information"), found.map(f => h("div", {class: "tech"}, h("code", null, f.code), h("p", null, f.text), f.observed && h("p", {class: "dim"}, `Observed: ${f.observed}` + (f.expected ? `. Expected: ${f.expected}` : "")))))].flat().filter(Boolean));
  }
  box.addEventListener("draw", draw);
  let width = 0;
  new ResizeObserver(() => { if (box.clientWidth && Math.abs(box.clientWidth - width) > 4) { width = box.clientWidth; draw(); } }).observe(box);
  return h("section", {class: "panel"}, h("h2", null, "Where the problem is".replace("the problem is", first ? "the problem is" : "the test went")), h("p", {class: "dim"}, "From the NetMedic server to the destination. Select a part for details."), box, side);
}
function watchedView(x) {
  const chart = h("div", {class: "stack tight", "data-draw": "1"}), gaps = x.interruptions;
  const draw = () => { if (x.series && x.series.length > 1) delayChart(chart, x.series, x.seconds); };
  chart.addEventListener("draw", draw); let width = 0;
  new ResizeObserver(() => { if (chart.clientWidth && Math.abs(chart.clientWidth - width) > 4) { width = chart.clientWidth; draw(); } }).observe(chart);
  return h("section", {class: "panel"}, h("h2", null, "Stability"), h("p", null, `Watched for ${lasted(x.seconds)}: ${gaps.length ? plural(gaps.length, "interruption") : "no interruption"}.`), x.series && x.series.length > 1 && [h("p", {class: "dim"}, "Delay of each part over time. Lower is better."), chart],
    gaps.length ? table(["Part", "Began", "Lasted"], gaps.map(g => [g.name, when(g.start), lasted(g.seconds) + (g.ongoing ? " (still going on)" : "")]), {label: "Interruptions"}) : null,
    table(["Part", {text: "Tests", num: true}, {text: "Lost", num: true}, {text: "Interruptions", num: true}, {text: "Average delay", num: true}, {text: "Highest delay", num: true}], x.targets.map(t => [t.name, t.tests, `${(t.loss_percent || 0).toFixed(1)}%`, t.interruptions, msText(t.avg_ms), msText(t.max_ms)]), {label: "Every watched part"}));
}
function callView(c) {
  const word = c.mos >= 4 ? "Good" : c.mos >= 3.6 ? "Acceptable" : c.mos >= 3.1 ? "Poor" : "Bad";
  return h("section", {class: "panel"}, h("h2", null, "Estimated call quality"), h("p", null, h("b", null, `${word}: ${c.mos.toFixed(1)}`), " on a scale from 1 (unusable) to 4.4 (best possible)."),
    h("dl", {class: "facts big"}, [["Latency", msText(c.latency_ms)], ["Jitter", msText(c.jitter_ms)], ["Packet Loss", c.loss_percent === null || c.loss_percent === undefined ? "–" : c.loss_percent.toFixed(1) + "%"]].map(([k, v]) => h("div", null, h("dt", null, k, explain(k)), h("dd", null, v)))));
}
const MEASURED = {link_mbit: ["Speed of the network cable", v => v + " Mbit/s"], link_errors: ["Errors on the network cable", String], gateway_ms: ["Delay to the router", msText], gateway_loss: ["Lost on the way to the router", v => v + "%"], gateway_jitter_ms: ["Jitter to the router", msText],
  internet_ms: ["Delay to the internet", msText], internet_loss: ["Lost on the way to the internet", v => v + "%"], internet_jitter_ms: ["Jitter to the internet", msText], dns_ms: ["Name lookup", msText], web_ms: ["Test website", msText], target_ms: ["Delay to the destination", msText],
  target_loss: ["Lost on the way to the destination", v => v + "%"], target_jitter_ms: ["Jitter to the destination", msText], connect_ms: ["Opening the connection", msText], first_byte_ms: ["First answer of the page", msText], page_ms: ["Complete page", msText], page_status: ["Status of the page", String], mos: ["Estimated call quality", v => v.toFixed(1)]};
function detailsOf(r, network, tech) {
  const measured = Object.entries(MEASURED).filter(([k]) => r.measurements[k] !== null && r.measurements[k] !== undefined).map(([k, [label, f]]) => [label, f(r.measurements[k])]);
  const sure = x => upper(x), rows = r.findings.map(f => tech ? [f.severity === "info" ? "Information" : badge(f.severity === "skip" ? "untested" : f.status), h("code", null, f.code), [h("p", null, f.text), f.fix && (f.severity === "bad" || f.severity === "warn") && h("p", {class: "dim pre"}, f.fix)], f.observed || "–", f.expected || "–", sure(f.confidence)]
    : [f.severity === "info" ? "Information" : badge(f.severity === "skip" ? "untested" : f.status), f.category, f.title, sure(f.confidence), h("code", null, f.code)]);
  return h("div", {class: "stack"}, measured.length ? h("div", null, h("h3", null, "Measured"), h("dl", {class: "kv"}, measured.flatMap(([k, v]) => [h("dt", null, k), h("dd", null, v)]))) : null,
    h("div", null, h("h3", null, "Findings"), table(tech ? ["Status", "Code", "Finding", "Observed", "Expected", "Confidence"] : ["Status", "Part", "Finding", "Confidence", "Code"], rows, {label: "Findings"})),
    tech && network ? h("div", null, h("h3", null, "Network configuration at the start of the test"), h("dl", {class: "kv"}, [["Gateway", network.gateway ? `${network.gateway} on ${network.gateway_iface}` : "none"], ["DNS servers", network.dns.join(", ") || "none"],
      ...network.links.map(l => ["Interface " + l.name, `${l.up ? "up" : "down"}, ${l.addresses.join(", ") || "no address"}`])].flatMap(([k, v]) => [h("dt", null, k), h("dd", null, v)]))) : null);
}
