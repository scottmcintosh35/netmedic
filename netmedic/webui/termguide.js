// The guided side of the Live Terminal: diagnostics with one click, their output as it comes, and what it means.
import {api, button, can, confirmButton, h, input, linkButton, say, state, when} from "/api.js";
import {icon} from "/icons.js";
import {pdf} from "/pdf.js";
import {small} from "/termpanes.js";
import {around, clean, fileName, save} from "/termview.js";
import {attachGuided} from "/tickets.js";

const CODE = {ok: "32", warn: "33", bad: "31", head: "1;36", dim: "90", good: "32"}, MARK = {ok: "✔", warn: "!", bad: "✖", info: "·", skip: "–"};
const colored = (text, level) => CODE[level] ? `\x1b[${CODE[level]}m${text}\x1b[0m` : text, line = (text, level = "") => ({text, level, shown: colored(text, level)});

/** One event of a run as lines: {text, level, shown}. shown has the colors of the terminal in it. */
export function linesOf(e) {
  if (e.t === "head") return [line(""), line(clean(e.text), "head")];
  if (e.t === "line") return e.text.trim() ? [line(clean(e.text), e.style || "")] : [];
  if (e.t === "item") return [line(`  ${MARK[e.severity] || "·"} ${clean(e.text)}`, e.severity === "info" || e.severity === "skip" ? "" : e.severity), ...(e.hint ? e.hint.split("\n").map(x => line("      " + clean(x), "dim")) : [])];
  if (e.t === "pairs") return e.rows.map(([k, v]) => line(`  ${clean(k)}: ${clean(v)}`));
  if (e.t !== "table" || !e.rows.length) return [];
  const used = e.headers.map((_, i) => e.rows.some(r => !["", "-", "–"].includes(r[i][0])));          // a column without anything in it only takes room
  e = {...e, headers: e.headers.filter((_, i) => used[i]), rows: e.rows.map(r => r.filter((_, i) => used[i]))};
  const w = e.headers.map((x, i) => Math.max(x.length, ...e.rows.map(r => clean(r[i][0]).length))), fill = (t, i) => i === w.length - 1 ? t : t.padEnd(w[i]);
  const worst = r => ["bad", "warn", "ok"].find(s => r.some(c => c[1] === s)) || "";
  return [line("  " + e.headers.map(fill).join("  "), "dim"), ...e.rows.map(r => ({text: "  " + r.map((c, i) => fill(clean(c[0]), i)).join("  ").trimEnd(), level: worst(r), shown: "  " + r.map((c, i) => colored(fill(clean(c[0]), i), c[1])).join("  ")})), ...(e.more ? [line(`  … and ${e.more} more`, "dim")] : [])];
}

let panes = 0;                                        // several panes can lie next to each other, and an id exists once
/** device: {id, name, ip} or {id: 0} for the server itself. */
export async function guidedPane(bench, device, initial) {
  const info = initial || await bench.info(device.id), facts = device.id ? await bench.device(device.id).catch(() => null) : null, log = [], tools = Object.fromEntries(info.tools.map(t => [t.id, t])), options = {}, name = device.id ? device.name : "NetMedic server";
  const number = ++panes;
  let turn = 0, job = null, last = null, wait = null, presets = info.presets;
  const pane = {kind: "guided", device, title: () => "Guided · " + name, focus: () => controls.querySelector("button:not([disabled])")?.focus(), alive: () => !!job, close() { stop(true); if (pane.view) pane.view.end(); }, keep: () => ({kind: "guided", device}), cleared() { log.length = 0; answer.replaceChildren(); }, run: ids => start(ids.map(id => [id, options[id] || {}])), preset(id) { const p = presets.find(x => String(x.id) === id); if (p) start(p.steps); }};
  const save_ = () => save(fileName(name, "txt"), text(), "text/plain;charset=utf-8"), text = () => log.map(l => l.text).join("\n").trim() + "\n";
  const frame = around(bench, pane, {kind: "guided", download: save_}), answer = h("div", {class: "tw-answer", "aria-live": "polite"}), controls = h("div", {class: "tw-controls"});
  pane.box = frame.box;
  const write = lines => { for (const l of lines) { log.push(l); pane.view.term.write(l.shown + "\r\n"); } if (log.length > 20000) log.splice(0, log.length - 20000); };
  const idle = () => { stopper.disabled = true; restart.disabled = !last; frame.state(wait ? "Waits to repeat" : "Ready", wait ? "wait" : ""); bench.panes.header(); };

  function explained(x) {
    const look = {ok: "healthy", warn: "attention", bad: "problem"}[x.level] || "untested";
    write([line(""), line(`  ${MARK[x.level] || "·"} ${clean(x.title)}`, x.level), ...(x.meaning ? [line("    " + clean(x.meaning))] : []), ...x.next.map(n => line("    > " + clean(n), "dim"))]);
    answer.replaceChildren(h("div", {class: "tw-card tw-is-" + x.level}, icon(look, 24), h("div", {class: "stack tight"}, h("b", null, x.title), x.meaning && h("p", null, x.meaning), x.next.length ? h("div", null, h("span", {class: "small"}, h("b", null, "What to do next")), h("ul", null, x.next.map(n => h("li", null, n)))) : null)));
  }
  async function one(tool, given, mine) {
    write([line(""), line(`› ${tools[tool].label} · ${name} · ${when(Date.now() / 1000)}`, "head")]);
    frame.state(tools[tool].label + " runs", "live");
    const r = await bench.ask("run", {device: device.id, tool, options: given, page: bench.link.page});
    if (r.result) { explained(r.result); return; }
    if (mine !== turn) { api(`/api/jobs/${r.job}/stop`, {body: {}}).catch(() => {}); return; }
    job = r.job; bench.panes.header();
    await new Promise(over => bench.link.job(r.job, {event: e => { if (mine === turn || job === r.job) write(linesOf(e)); }, done: x => { if (mine === turn || job === r.job) explained(x); over(); }}));
    if (job === r.job) job = null;
    if (mine !== turn && !job) idle();
  }
  async function start(steps) {
    if (job || wait) stop(true);
    const mine = ++turn;
    last = steps; stopper.disabled = false; restart.disabled = false; bench.error("");
    try { for (const [tool, given] of steps) { if (mine !== turn) return; if (tools[tool]) await one(tool, given, mine); } }
    catch (e) { if (mine === turn) { write([line("  ✖ " + clean(e.message), "bad")]); bench.fail(e); } }
    if (mine !== turn) return;
    const pause = Number(repeat.value);
    if (pause) wait = setTimeout(function again() { if (!bench.link.on) { wait = setTimeout(again, 2000); return; } wait = null; if (mine === turn) start(last); }, pause * 1000);
    idle(); if (wait) stopper.disabled = false;
  }
  function stop(quiet) {
    clearTimeout(wait); wait = null;
    const going = job;
    turn++;
    if (going) { api(`/api/jobs/${going}/stop`, {body: {}}).catch(() => {}); if (quiet) { bench.link.drop(going); job = null; } }
    else if (!quiet) write([line("  Stopped.", "warn")]);
    idle();
  }

  // --- the controls
  const stopper = small("Stop", "stop", () => stop(false), {disabled: true}), restart = small("Restart", "again", () => { if (last) start(last); }, {disabled: true});
  const repeat = h("select", {"aria-label": "Repeat"}, [["0", "Do not repeat"], ["30", "Repeat after 30 s"], ["60", "Repeat after 1 min"], ["300", "Repeat after 5 min"], ["900", "Repeat after 15 min"]].map(([v, t]) => h("option", {value: v}, t)));
  repeat.addEventListener("change", () => { if (wait) { clearTimeout(wait); wait = null; idle(); } });
  const chosen = h("select", {"aria-label": "Preset"}), form = h("div"), drop = h("span");
  const drawPresets = () => { const now = chosen.value; chosen.replaceChildren(...presets.filter(p => p.steps.some(s => tools[s[0]])).map(p => h("option", {value: String(p.id)}, p.name + (p.shared && !p.own ? " (shared)" : "")))); if (now) chosen.value = now; if (!chosen.value && chosen.options.length) chosen.selectedIndex = 0; mine(); };
  const mine = () => { const p = presets.find(x => String(x.id) === chosen.value); drop.replaceChildren(...(p && p.own ? [confirmButton("Delete preset", "Delete it?", async () => { try { presets = (await bench.ask("preset-delete", {id: p.id})).presets; drawPresets(); } catch (e) { bench.fail(e); } }, {class: "tw-small danger"})] : [])); };
  chosen.addEventListener("change", mine);
  function presetForm() {
    if (form.firstChild) return form.replaceChildren();
    const [field, box] = input("tw-preset-" + number, "Name of the preset", "", "", {maxLength: 60}), boxes = info.tools.map(t => [t, h("input", {type: "checkbox", id: `tw-p-${t.id}-${number}`, checked: !!last && last.some(s => s[0] === t.id)})]), share = h("input", {type: "checkbox", id: "tw-share-" + number});
    form.replaceChildren(h("form", {class: "tw-form stack", onsubmit: async ev => {
      ev.preventDefault();
      const steps = boxes.filter(([, b]) => b.checked).map(([t]) => [t.id, options[t.id] || {}]);
      try { presets = (await bench.ask("preset", {name: field.value, shared: share.checked, steps})).presets; form.replaceChildren(); drawPresets(); const p = presets.filter(x => x.own).find(x => x.name === field.value.trim()); if (p) { chosen.value = String(p.id); mine(); } say("Preset saved"); } catch (e) { bench.fail(e); }
    }}, box, h("fieldset", null, h("legend", null, "Diagnostics, one after the other"), h("div", {class: "checks"}, boxes.map(([t, b]) => h("span", {class: "plaincheck"}, b, h("label", {htmlFor: b.id}, t.label))))), can("settings") && h("span", {class: "plaincheck"}, share, h("label", {htmlFor: share.id}, "Everybody may use it")), h("div", {class: "row"}, h("button", {class: "primary"}, "Save preset"), button("Cancel", null, () => form.replaceChildren()))));
    field.focus();
  }
  const numbers = info.tools.flatMap(t => t.options.map(o => { const e = h("input", {type: "number", min: o.min, max: o.max, value: o.default, "data-option": `${t.id}-${o.id}`}); options[t.id] = {[o.id]: o.default}; e.addEventListener("change", () => { const n = Math.min(o.max, Math.max(o.min, Math.round(Number(e.value)) || o.default)); e.value = n; options[t.id] = {...options[t.id], [o.id]: n}; }); return h("label", {class: "tw-number"}, `${t.label}: ${o.label.toLowerCase()}`, e); }));
  controls.append(h("div", {class: "row tw-line", role: "group", "aria-label": "Diagnostics"}, info.tools.map((t, i) => small(t.label, null, () => start([[t.id, options[t.id] || {}]]), {title: t.text, "data-tool": t.id, class: i ? "" : "primary"}))),
    h("div", {class: "row tw-line"}, stopper, restart, repeat, chosen, small("Run preset", "play", () => { const p = presets.find(x => String(x.id) === chosen.value); if (p) start(p.steps); }), small("New preset", "plus", presetForm), drop, numbers.length ? h("details", {class: "tw-options"}, h("summary", null, "Options"), h("div", {class: "row"}, numbers)) : null), form);

  // --- what happens with the result
  const ticketBox = h("div"), bytes = () => pdf({title: "Guided diagnostics: " + name, facts: [["Device", name], ["Address", info.ip], ["Made", when(Date.now() / 1000)], ["By", state.me.name]], lines: log, letter: /^en-(US|CA)\b/.test(navigator.language)});
  const needs = f => () => { if (log.length) f(); else say("There is no result yet"); };
  async function ticket() {
    if (ticketBox.firstChild) return ticketBox.replaceChildren();
    const result = text().slice(-16000), there = await api(`/api/tickets/about?kind=device&ref=${device.id}`).then(d => d.tickets.filter(t => t.state === "there" && !t.closed)).catch(() => []);
    if (!there.length) return attachGuided(device.id, result);
    const note = h("p", {role: "status", class: "small"});
    ticketBox.replaceChildren(h("div", {class: "tw-form stack tight"}, h("b", null, "Attach the result to"), h("div", {class: "row"}, there.map(t => button(`${t.number ? "#" + t.number + " " : ""}${t.subject.replace(/ \[NM-\w+\]$/, "").slice(0, 60)}`, "mail", async ev => { const b = ev.currentTarget; b.disabled = true; note.textContent = "Sending…"; try { await api("/api/tickets/" + t.id, {body: {terminal: result}}); note.textContent = "Attached. The contact does not see it."; } catch (e) { note.textContent = e.message; b.disabled = false; } })), button("A new ticket", "plus", () => attachGuided(device.id, result)), button("Cancel", null, () => ticketBox.replaceChildren())), note));
  }
  const results = h("div", {class: "row tw-line"}, small("TXT", "download", needs(save_), {"aria-label": "Download the results as TXT"}), small("PDF", "download", needs(() => save(fileName(name, "pdf"), bytes(), "application/pdf")), {"aria-label": "Download the results as PDF"}), facts && facts.may.ticket ? small("Attach to a ticket", "mail", needs(() => ticket().catch(bench.fail))) : null, can("tools") || can("all runs") ? linkButton("All runs", "history", "#/runs", {class: "button tw-small"}) : null);
  frame.over.append(controls); frame.box.append(answer, results, ticketBox);
  await frame.open({});
  drawPresets(); frame.state("Ready");
  pane.view.term.write(colored("Read-only diagnostics. Choose one above; its result is explained below.", "dim") + "\r\n");
  if (info.problem) write([line("  ! " + info.problem, "warn")]);
  return pane;
}
