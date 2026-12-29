// Reports that are sent by email regularly: a list on the page Reports, and a form for each entry.
import {api, button, check, choose, confirmButton, empty, errorLine, h, input, plural, redraw, say, state, table, when} from "/api.js";
import {dialog} from "/boards.js";

const nameOf = (list, id) => (list.find(x => x[0] === id) || ["", id])[1];

function editor(x, d, done) {
  const bad = errorLine(), save = button(x.id ? "Save" : "Add", null, null, {type: "submit", class: "primary"}), rest = h("div", {class: "fields"});
  const [kind, fKind] = choose("mail-kind", "Report", d.kinds.map(k => [k.id, k.label]), x.kind), [at, fAt] = input("mail-at", "Time", x.at || "07:00", "", {type: "time", required: true});
  const [to, fTo] = input("mail-to", "To", (x.to || []).join("\n"), d.usual.length ? "One address per line. Empty: the usual recipients of messages." : "One address per line.", {rows: 3});
  const boxes = d.forms.map(([k, t]) => [k, ...check("mail-" + k, t, (x.forms || ["html"]).includes(k))]), [on, fOn] = check("mail-on", "Send it", x.on !== false);
  let every = null, site = null;
  const shape = () => {
    const k = d.kinds.find(q => q.id === kind.value), was = every ? every.value : x.every || "month", where = site ? site.value : x.site === null || x.site === undefined ? "" : String(x.site);
    const [e, fEvery] = choose("mail-every", "How often", d.every.filter(q => k.every.includes(q[0])), k.every.includes(was) ? was : k.every[k.every.length - 1]); every = e;
    const [w, fSite] = choose("mail-site", "Location", [["", "All locations"], ...d.sites.map(s => [String(s.id), s.name])], k.sites ? where : ""); site = w;
    for (const [id, e2, f] of boxes) if (id === "csv") { f.hidden = !k.csv; if (!k.csv) e2.checked = false; }
    redraw(rest, fEvery, fAt, k.sites && d.sites.length ? fSite : null);
  };
  kind.addEventListener("change", shape); shape();
  const form = h("form", {class: "stack"}, fKind, rest, h("fieldset", null, h("legend", null, "Files"), h("div", {class: "stack"}, boxes.map(b => b[2]))), fTo, fOn, bad, h("div", {class: "row"}, save, button("Cancel", null, () => box.close())));
  const box = dialog(x.id ? "Change the regular report" : "Send a report regularly", form);
  form.addEventListener("submit", async ev => {
    ev.preventDefault(); bad.textContent = ""; save.disabled = true;
    try {
      const body = {kind: kind.value, every: every.value, at: at.value, forms: boxes.filter(b => b[1].checked).map(b => b[0]), to: to.value, site: site.value === "" ? null : Number(site.value), on: on.checked};
      done(await api("/api/mailings" + (x.id ? "/" + x.id : ""), {body})); box.close(); say("Saved");
    } catch (e) { bad.textContent = e.message; save.disabled = false; }
  });
}

/** The panel "Sent regularly". */
export async function mailingPart(box) {
  const error = errorLine();
  const act = async (path, options, text) => { error.textContent = ""; try { draw(await api("/api/mailings/" + path, options)); say(text); } catch (e) { if (e.status !== 401) error.textContent = e.message; } };
  const how = r => r.error ? h("span", {class: "error"}, r.error) : r.sent ? when(r.sent) : h("span", {class: "dim"}, "Not yet");
  const draw = d => redraw(box, h("section", {class: "panel", id: "mailings"}, h("div", {class: "row spread"}, h("h2", null, "Sent regularly"), button("Send a report regularly", "plus", () => editor({}, d, draw))),
    d.email ? null : h("p", null, "Email is turned off. ", state.me.can.includes("alerts") && h("a", {href: "#/settings/alerts"}, "Set up email"), " first; until then nothing is sent."), error,
    d.rows.length ? table(["Report", "When", "To", "Last sent", "Actions"], d.rows.map(r => [h("span", null, h("b", null, r.label), h("span", {class: "dim small"}, h("br"), [r.site_name, r.forms.map(f => nameOf(d.forms, f)).join(", ")].filter(Boolean).join(" · "))),
      h("span", null, nameOf(d.every, r.every) + ", " + r.at, h("span", {class: "dim small"}, h("br"), r.on ? "Next: " + when(r.next) : "Turned off")), r.to.length ? plural(r.to.length, "address") : "The usual recipients", how(r),
      h("div", {class: "row"}, button("Change", null, () => editor(r, d, draw), {class: "small"}), button("Send now", null, () => act(r.id + "/send", {body: {}}, "It is on its way"), {class: "small", disabled: !d.email}), confirmButton("Remove", "Remove it?", () => act(String(r.id), {method: "DELETE"}, "Removed"), {class: "small"}))]))
      : empty("notes", "Nothing is sent regularly", "Any report can come by email every day, every Monday or every month.")));
  draw(await api("/api/mailings"));
}
