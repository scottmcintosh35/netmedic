// The help page, and the small "i" buttons that explain a word where it is used.
import {$, api, can, errorLine, h, state, upper} from "/api.js";
import {contactLines} from "/widgets.js";
import {icon} from "/icons.js";

export async function glossary() {
  if (!state.glossary) state.glossary = await api("/api/help");
  return state.glossary;
}
let open = null;
export function closeTip(focus) {
  if (!open) return;
  open.box.remove(); open.button.setAttribute("aria-expanded", "false");
  if (focus) open.button.focus();
  open = null;
}
addEventListener("keydown", ev => { if (ev.key === "Escape") closeTip(true); });
addEventListener("click", ev => { if (open && !open.box.contains(ev.target) && !open.button.contains(ev.target)) closeTip(); });
addEventListener("resize", () => closeTip());
/** An information icon for a word of the glossary, or for a text of its own. */
export function explain(word, text) {
  const b = h("button", {type: "button", class: "tipbutton", "aria-label": "What does " + word + " mean?", "aria-expanded": "false", onclick: async ev => {
    ev.stopPropagation(); ev.preventDefault();
    if (open && open.button === b) return closeTip();
    closeTip();
    let what = text;
    if (!what) try { const g = (await glossary()).glossary.find(x => x.word === word); what = g && g.short; } catch { return; }
    const box = h("div", {class: "popover", role: "status"}, h("b", null, word), h("p", null, what || "No explanation is available."), h("a", {href: "#/help?q=" + encodeURIComponent(word)}, "Read more"));
    b.after(box); b.setAttribute("aria-expanded", "true"); open = {button: b, box};
    const r = box.getBoundingClientRect(), over = r.right - document.documentElement.clientWidth + 12;
    if (over > 0) box.style.marginLeft = -over + "px";
  }}, icon("info", 16));
  return b;
}
export async function helpPage(main, _, query) {
  const search = h("input", {type: "search", id: "help-search", value: query.get("q") || "", placeholder: "For example DNS or packet loss", autocomplete: "off"}), found = h("p", {class: "dim", role: "status"}), box = h("div", {class: "stack"}), error = errorLine();
  main.append(h("div", {class: "pagehead"}, h("h1", null, "Help"), h("p", {class: "lead"}, "What NetMedic does, and what the words mean. Everything here works without the internet.")),
    h("div", {class: "field wide"}, h("label", {htmlFor: "help-search"}, "Search the help"), search), found, error, box);
  let d;
  try { d = await glossary(); } catch (e) { error.textContent = e.message; return; }
  if (!main.contains(box)) return;
  function draw() {
    const words = search.value.trim().toLowerCase().split(/\s+/).filter(Boolean), hit = (...t) => words.every(w => t.join(" ").toLowerCase().includes(w));
    const topics = d.topics.filter(t => hit(t.title, t.text)), terms = d.glossary.filter(g => hit(g.word, g.short, g.long, g.wrong)), tools = (d.tools || []).filter(t => hit(t.name, t.about, ...t.when)), n = topics.length + terms.length + tools.length;
    terms.sort((a, b) => (b.word.toLowerCase() === words.join(" ")) - (a.word.toLowerCase() === words.join(" ")));
    found.textContent = words.length ? (n ? `${n} found` : "Nothing found. Try another word.") : "";
    box.replaceChildren(...[
      topics.length && h("section", {class: "panel"}, h("h2", null, "How NetMedic works"), topics.map(t => h("details", {class: "fold", open: words.length > 0 && n < 6}, h("summary", null, t.title), h("p", null, t.text)))),
      terms.length && h("section", {class: "panel"}, h("h2", null, "Network words"), h("div", {class: "glossary"}, terms.map(g => h("details", {class: "fold", open: words.length > 0 && terms.length < 4}, h("summary", null, h("b", null, g.word), h("span", {class: "dim"}, g.short)),
        h("p", null, g.long), h("p", null, h("b", null, "When something is wrong: "), g.wrong))))),
      tools.length && can("tools") && h("section", {class: "panel"}, h("h2", null, "Tools for technicians"), tools.map(t => h("details", {class: "fold", open: words.length > 0 && tools.length < 4}, h("summary", null, h("b", {class: "mono"}, t.name)), h("p", null, t.about), t.when.length && h("p", {class: "dim"}, "Use it when: " + t.when.map(upper).join("; ") + "."),
        h("p", null, h("a", {href: "#/run/" + t.name}, "Open " + t.name)))))].filter(Boolean));
  }
  search.addEventListener("input", draw); draw();
}

/** What this is and who made it. A name and logo of the organization change nothing here. */
export function aboutPage(main) {
  const b = state.brand, own = b && b.name !== "NetMedic", lines = contactLines(b && b.contact), contact = state.me.contact, row = ([k, v]) => [h("dt", null, k), h("dd", null, v)];
  main.append(h("div", {class: "pagehead iconhead"}, h("img", {src: "/icon.svg", alt: "", width: 52, height: 52}), h("div", null, h("h1", null, "About NetMedic"), h("p", {class: "lead"}, own ? `${b.name} is NetMedic ${state.me.version}, set up for ${b.organization || "your organization"}.` : "Network troubleshooting in plain English."))),
    h("section", {class: "panel"}, h("h2", null, "This program"), h("dl", {class: "kv"}, [["Name", "NetMedic"], ["Version", state.me.version], ["License", "MIT License. Copyright (c) 2026 Scott McIntosh"], ["Source code", h("a", {href: "https://github.com/scottmcintosh35/netmedic", target: "_blank", rel: "noopener noreferrer"}, "github.com/scottmcintosh35/netmedic")], ["Runs on", state.me.host && h("span", {class: "mono"}, state.me.host)]].filter(r => r[1]).map(row)),
      h("p", {class: "dim"}, "The program is provided as it is, without warranty. It loads nothing from the internet to show its pages, and it sends no information about you to anybody.")),
    ...(lines.length ? [h("section", {class: "panel"}, h("h2", null, b.organization ? `IT support of ${b.organization}` : "IT support"), h("div", {class: "support"}, lines))] : []),
    h("section", {class: "panel"}, h("h2", null, "Where the tests come from"), h("p", null, "Every test and every measurement is made by the server that runs NetMedic, or by the NetMedic of another location. None of them measures your own computer or its Wi-Fi.")));
}
