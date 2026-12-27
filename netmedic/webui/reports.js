// The preview of a report. What is shown here is exactly what gets copied, downloaded or printed.
import {api, button, can, copy, errorLine, h, loading, state, statusIcon, table} from "/api.js";
import {icon} from "/icons.js";
import {content} from "/widgets.js";

export async function reportPage(main, id) {
  const tech = can("technical details"), error = errorLine(), page = h("article", {class: "panel paper reportpaper"}, loading()), choice = {type: "user", hide: tech ? state.me.settings.redact_reports : true, output: false};
  const path = (format, more = "") => `/api/jobs/${id}/report?type=${choice.type}&hide=${choice.hide ? 1 : 0}${choice.output && choice.type === "technician" ? "&output=1" : ""}&format=${format}${more}`;
  const download = (text, format) => h("a", {class: "button", "data-format": format}, icon("download", 18), h("span", null, text)), files = [download("Text file", "text"), download("JSON", "json"), download("Web page", "html")];
  const print = h("a", {class: "button", target: "_blank", rel: "noopener"}, icon("print", 18), h("span", null, "Print or save as PDF"));
  const note = h("textarea", {id: "report-note", rows: 2, maxLength: 1000}), save = button("Save description", null, async () => { try { await api(`/api/jobs/${id}/note`, {body: {note: note.value}}); error.textContent = ""; await draw(); } catch (e) { error.textContent = e.message; } });
  const option = (label, help, key, props = {}) => { const box = h("input", {type: "checkbox", id: "o-" + key, checked: choice[key], onchange: () => { choice[key] = box.checked; draw(); }, ...props}); return h("div", {class: "check"}, box, h("label", {htmlFor: "o-" + key}, label), h("small", null, help)); };
  const output = option("Include the technical output", "Everything the test printed.", "output");
  const kinds = tech && h("fieldset", null, h("legend", null, "Who is it for?"), h("div", {class: "choices inline"}, [["user", "Standard report", "Plain English"], ["technician", "Technician report", "Codes, configuration and measurements"]].map(([v, t, x]) => h("label", {class: "choice"}, h("input", {type: "radio", name: "kind", value: v, checked: v === choice.type, onchange: () => { choice.type = v; draw(); }}), h("span", null, h("b", null, t), h("span", {class: "dim"}, x))))));
  main.append(h("nav", {class: "crumbs", "aria-label": "Way back"}, h("a", {href: "#/job/" + id}, icon("back", 16), "Back to the result")), h("div", {class: "pagehead"}, h("h1", null, "Report for IT"), h("p", {class: "lead"}, "Read the report before you share it. What you see below is what will be sent.")), error,
    h("section", {class: "panel", "aria-label": "Options"}, kinds, h("details", null, h("summary", null, "Describe the problem in your own words"), h("div", {class: "field wide"}, h("label", {htmlFor: "report-note"}, "Your description (no passwords)"), note), h("div", {class: "row"}, save)),
      tech ? h("div", {class: "fields"}, option("Hide private details", "Public addresses, MAC addresses and names of this server are replaced by placeholders. Passwords and tokens are always removed.", "hide"), output) : h("p", {class: "dim"}, "Addresses, device numbers and the name of the server are replaced by placeholders. Passwords and tokens are never included."),
      h("div", {class: "row"}, button("Copy for IT", "copy", async ev => { const b = ev.currentTarget; try { copy(await api(path("copy"), {text: true}), b); } catch (e) { error.textContent = e.message; } }, {class: "primary"}), print, files)), page);
  let turn = 0;
  async function draw() {
    const mine = ++turn;
    output.hidden = choice.type !== "technician";
    print.href = path("html") + "&print=1";
    for (const f of files) f.href = path(f.dataset.format, "&download=1");
    let r;
    try { r = await api(path("json")); } catch (e) { if (mine === turn && e.status !== 401) { error.textContent = e.message; page.replaceChildren(h("a", {href: "#/"}, "Return Home")); } return; }
    if (mine !== turn) return;
    error.textContent = "";
    page.replaceChildren(h("header", null, h("h2", null, r.title), h("p", {class: "dim mono"}, r.id)), ...r.sections.map(section), h("footer", {class: "dim"}, `Made by NetMedic ${r.version}.` + (r.hidden ? " Private details are replaced by placeholders." : "")));
  }
  try { note.value = (await api("/api/jobs/" + id)).note || ""; } catch { /* draw() reports it */ }
  await draw();
}
/** A weekly report has one small box for each day; its height tells good from bad, as well as its color. */
function days(x) {
  return [h("div", {class: "daygrid"}, x.rows.map(r => h("div", null, h("span", null, r.name), h("ul", null, r.cells.map((c, i) => h("li", {class: "day " + c.status, title: `${x.days[i]}: ${c.text}`}, h("span", {class: "offscreen"}, `${x.days[i]}: ${c.text}`))))))),
    h("p", {class: "dim small"}, `From ${x.days[0]} to ${x.days[x.days.length - 1]}, one box for each day. Tall and green: no interruption. Lower: a part of the day was missing. Flat line: not watched.`)];
}
export function section(s) {
  const body = {pairs: () => h("dl", {class: "kv"}, s.rows.flatMap(([k, v]) => [h("dt", null, k), h("dd", null, String(v))])), status: () => h("div", {class: "verdictbox flat " + s.status}, h("div", {class: "state"}, statusIcon(s.status, 26), h("div", null, h("b", null, s.label), h("p", null, s.text)))),
    days: () => days(s), list: () => h("ul", null, s.rows.map(x => h("li", null, x))), steps: () => h("ol", null, s.rows.map(x => h("li", null, x))), part: () => null, figures: () => h("dl", {class: "figures"}, s.rows.map(f => h("div", null, h("dt", null, f.label), h("dd", null, f.text, f.note ? h("small", null, f.note) : "")))), found: () => h("ul", {class: "foundlist"}, s.rows.map(f => h("li", {class: f.status}, statusIcon(f.status, 20), h("span", null, h("b", null, f.label + ": "), f.text)))),
    chart: () => [h("div", {class: "cardbody reportchart"}, content(s.data, 0)), s.data.note ? h("p", {class: "dim small"}, s.data.note) : ""], text: () => h("p", null, s.text), pre: () => h("pre", {class: "output", tabIndex: 0}, s.text), table: () => s.rows.length ? table(s.headers, s.rows.map(r => r.map(c => h("span", {class: "pre"}, String(c ?? "–")))), {label: s.title}) : h("p", null, s.empty || "Nothing.")}[s.type];
  return h("section", {class: s.type === "part" ? "partline-top" : null}, s.title && h(s.type === "part" ? "h2" : "h3", null, s.title), body(), s.type === "status" && s.more ? h("p", null, s.more) : null, s.note ? h("p", {class: "dim small"}, s.note) : null);
}
