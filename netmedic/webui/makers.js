// Settings: the lists of the IEEE that name the manufacturer of a network card. A hardware address never leaves the server.
import {api, button, confirmButton, errorLine, h, say, when} from "/api.js";

export function makersPanel() {
  const error = errorLine(), body = h("div", {class: "stack"}), file = h("input", {type: "file", id: "mk-file", accept: ".csv,text/csv", onchange: async () => { const f = file.files[0]; if (f) await run(() => api("/api/makers/file", {file: f}), "The list is used now"); file.value = ""; }});
  const run = async (work, done) => { error.textContent = ""; for (const b of body.querySelectorAll("button")) b.disabled = true; try { draw(await work()); if (done) say(done); } catch (e) { error.textContent = e.message; for (const b of body.querySelectorAll("button")) b.disabled = false; } };
  const day = t => new Date(t + "T12:00:00").toLocaleDateString();
  const draw = d => body.replaceChildren(...[h("dl", {class: "facts"}, [["Lists from", day(d.date)], ["Source", d.source === "included" ? "Came with NetMedic" : "Updated here, " + when(d.updated)], ["Large blocks (MA-L)", d.count["MA-L"].toLocaleString()], ["Medium blocks (MA-M)", d.count["MA-M"].toLocaleString()], ["Small blocks (MA-S)", d.count["MA-S"].toLocaleString()]].map(([k, v]) => h("div", null, h("dt", null, k), h("dd", null, v)))),
    d.old && h("p", {class: "dim"}, "The lists are more than a year old. New devices may show \"Unknown manufacturer\"."),
    h("div", {class: "row"}, confirmButton("Download newer lists", `Load them from ${d.site}?`, () => run(() => api("/api/makers/download", {body: {}}), "Updated"), {class: ""}), d.source === "updated" && button("Use the lists of NetMedic again", "again", () => run(() => api("/api/makers/back", {body: {}}), "Done"))),
    h("div", {class: "field"}, h("label", {htmlFor: "mk-file"}, "Or choose a file"), file, h("small", null, "oui.csv, mam.csv or oui36.csv, as the IEEE offers them. For a server without internet access."))].filter(Boolean));
  run(() => api("/api/makers"));
  return h("section", {class: "panel"}, h("h2", null, "Manufacturers of network cards"), h("p", {class: "dim"}, "NetMedic names the manufacturer of a device from the public registration lists of the IEEE. They are stored here, and no hardware address is ever sent out. A download only fetches the lists. The manufacturer is a hint and never proves which device it is."), error, body);
}
