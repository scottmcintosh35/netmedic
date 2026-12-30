// Early warnings: what gets worse, what expires, and what is different from the last good state. An estimate always looks different from what was observed.
import {advanced, ago, api, can, errorLine, h, linkButton, loading, monitorTabs, poll, redraw, state, statusIcon, table, technicalLine, when} from "/api.js";
import {trend} from "/charts.js";
import {ticketLink} from "/tickets.js";

export async function warningsPage(main) {
  const error = errorLine(), box = h("div", {class: "stack"}, loading()), admin = can("monitoring");
  main.append(h("div", {class: "pagehead"}, h("h1", null, "Early warnings"), h("p", {class: "lead"}, "Signs that something may fail soon, before anybody notices it.")), monitorTabs("warnings"), error, box);
  let known = "";
  const failed = e => {
    if (e.status === 401) return;
    error.textContent = e.message;
    if (!known) redraw(box, h("p", {class: "dim"}, "Warnings could not be loaded. Retrying automatically."));
  };
  async function set(w, on) { error.textContent = ""; try { draw(await api("/api/warnings/" + w.id, {body: {dismissed: on}})); } catch (e) { failed(e); } }
  const card = (w, d) => h("li", {class: "panel warning " + (w.ended ? "" : w.severity)}, statusIcon(w.ended ? "healthy" : w.severity, 24), h("div", {class: "stack tight"}, h("div", {class: "row"}, h("h3", null, w.title), h("span", {class: "badge"}, w.basis_text)), h("p", null, w.text),
    w.forecast && h("p", {class: "forecast"}, h("b", null, "Estimate: "), w.forecast), technicalLine(w.detail), h("p", {class: "dim small"}, w.ended ? `From ${when(w.first)} to ${when(w.ended)}` : `Since ${when(w.first)}, last confirmed ${ago(w.last, d.now)}`, w.dismissed && !w.ended && ` · Set aside${w.dismissed_by ? " by " + w.dismissed_by : ""}`),
    h("div", {class: "row"}, w.link && w.link !== "#/warnings" && h("a", {href: w.link}, "Show the measurements"), !w.ended && ticketLink("warning", w.id, "Create a ticket", {"aria-label": `Create a ticket: ${w.title}`}), d.dismissible && !w.ended && h("button", {type: "button", class: "quiet", "aria-label": `${w.dismissed ? "Show again" : "Set aside"}: ${w.title}`, onclick: () => set(w, !w.dismissed)}, w.dismissed ? "Show again" : "Set aside"))));
  function draw(d) {
    const now = JSON.stringify([d.warnings, d.certificates, d.speed, d.on, d.monitoring, Math.floor(d.now / 300)]);
    if (now === known) return;
    known = now;
    const open = d.warnings.filter(w => !w.ended && !w.dismissed), aside = d.warnings.filter(w => !w.ended && w.dismissed), past = d.warnings.filter(w => w.ended), fold = (id, text, list) => list.length ? h("details", {class: "panel", id, open: !!(document.getElementById(id) || {}).open}, h("summary", null, `${text} (${list.length})`), h("ul", {class: "warnings"}, list.map(w => card(w, d)))) : null;
    redraw(box, !d.monitoring ? h("p", {class: "hint"}, "Monitoring is turned off, so there is nothing to compare. ", h("a", {href: "#/monitor"}, "See how to turn it on")) : !d.on ? h("p", {class: "hint"}, "Early warnings are turned off. ", admin && h("a", {href: "#/settings/monitoring"}, "Turn them on")) : null,
      open.length ? h("ul", {class: "warnings"}, open.map(w => card(w, d))) : d.monitoring && d.on ? h("section", {class: "panel"}, h("p", {class: "row nowrap start"}, statusIcon("healthy", 20), h("span", null, "There is no early warning. Trends need a few days of history before they can be seen."))) : null,
      fold("w-aside", "Set aside", aside), fold("w-past", "Over, within the last 30 days", past),
      d.certificates.length ? h("section", {class: "panel"}, h("h2", null, "Certificates of saved websites"), table(["Website", "Expires", "State"], d.certificates.map(c => { const left = c.expires === null ? null : Math.floor((c.expires - d.now) / 86400); return [h("span", null, h("b", null, c.name), c.issuer && advanced() && h("span", {class: "dim small"}, h("br"), "Issued by " + c.issuer)), c.expires ? when(c.expires) : "–",
        h("span", {class: "row nowrap start"}, statusIcon(left === null ? "untested" : left < 0 ? "problem" : left <= Math.max(...d.cert_days, 0) ? "attention" : "healthy", 18), h("span", null, left === null ? "Could not be read" + (c.error ? ": " + c.error : "") : left < 0 ? "Expired" : left === 0 ? "Expires within a day" : `${left} days left`))]; }), {label: "Certificates"}), h("p", {class: "dim small"}, d.cert_days.length ? `A warning appears ${[...d.cert_days].sort((a, b) => b - a).join(", ")} days before the end.` : "Warnings about certificates are turned off.")) : null,
      d.speed.length || d.speed_on ? speed(d) : null,
      h("p", {class: "dim small"}, "\"Observed\" means that NetMedic has measured it. An estimate only extends the line of the past weeks, and it can be wrong."), admin && h("div", {class: "row"}, linkButton("Choose what is looked at", "settings", "#/settings/monitoring")));
  }
  function speed(d) {
    const good = d.speed.filter(x => x.mbit !== null), plot = h("div", {class: "chart"}), bad = d.speed.filter(x => x.mbit === null), text = v => (v < 10 ? v.toFixed(1) : Math.round(v)) + " Mbit/s";
    if (good.length > 1) requestAnimationFrame(() => trend(plot, good.map(x => ({t: x.time, v: x.mbit})), text, "Speed of the internet connection")); else plot.append(h("p", {class: "dim"}, good.length ? `One result so far: ${text(good[0].mbit)}. The graph begins with the second one.` : "The first result will be here after the next test."));
    return h("section", {class: "panel"}, h("h2", null, "Speed of the internet connection"), plot, bad.length ? h("p", {class: "dim"}, `The last test that failed was on ${when(bad[bad.length - 1].time)}${bad[bad.length - 1].error ? ": " + bad[bad.length - 1].error : "."}`) : null,
      good.length > 1 && h("details", null, h("summary", null, "Show as a table"), h("div", {class: "scroll tall", tabIndex: 0, role: "region", "aria-label": "Speed tests"}, h("table", null, h("thead", null, h("tr", null, h("th", null, "When"), h("th", {class: "num"}, "Download"))), h("tbody", null, [...good].reverse().map(x => h("tr", null, h("td", null, when(x.time)), h("td", {class: "num"}, text(x.mbit)))))))));
  }
  state.leave = poll(async alive => { const d = await api("/api/warnings"); if (alive()) { error.textContent = ""; draw(d); } }, 30000, failed);
}
