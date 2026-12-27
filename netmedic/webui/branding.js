// Settings > Branding: the name, the logo, the color and how to reach IT, with a preview that shows both themes.
import {api, button, check, confirmButton, errorLine, failure, h, input, loading, redraw, say} from "/api.js";
import {applyBrand} from "/frame.js";
import {contactLines} from "/widgets.js";

export async function brandingTab(box) {
  const wait = loading(); box.append(wait);
  let d;
  try { d = await api("/api/brand"); } catch (e) { wait.replaceWith(failure(e, () => { box.replaceChildren(); brandingTab(box); })); return; }
  wait.remove(); draw(box, d);
}
function draw(box, d) {
  const v = d.values, error = errorLine(), done = h("span", {class: "saved", role: "status"}), fields = {}, preview = h("div", {class: "brandpreview"}), uploads = h("div", {class: "uploads"}), uploadError = errorLine();
  const text = (key, label, help, props) => { const [e, f] = input("b-" + key, label, v[key], help, props); fields[key] = () => e.value; return f; }, flag = (key, label, help) => { const [e, f] = check("b-" + key, label, v[key], help); fields[key] = () => e.checked; return f; };
  const color = h("input", {type: "color", id: "b-pick", "aria-label": "Choose the color", value: v.accent || "#1b5fc1"}), [accent, fAccent] = input("b-accent", "Main color", v.accent, "For buttons, links and marks, for example #1b5fc1. A color that would be hard to read is made darker or lighter by itself. Empty: the color of NetMedic.", {maxLength: 7, placeholder: "#1b5fc1"});
  fields.accent = () => accent.value.trim(); color.addEventListener("input", () => { accent.value = color.value; show(); }); fAccent.insertBefore(h("div", {class: "row nowrap"}, color, accent), fAccent.lastElementChild);
  const values = () => Object.fromEntries(Object.entries(fields).map(([k, f]) => [k, typeof f() === "string" ? f().trim() : f()]));
  const form = h("form", {class: "stack", novalidate: true},
    h("section", {class: "panel"}, h("h2", null, "Name and color"), h("div", {class: "fields"}, text("organization", "Name of the organization", "It appears on the page for signing in, in reports and on the status page.", {maxLength: 80}), text("app_name", "Name of this application", "Instead of NetMedic, for example IT Network Center. The page About always names NetMedic and its version.", {maxLength: 40, placeholder: "NetMedic"}), fAccent, h("div", {class: "wide"}, text("welcome", "Welcome text for signing in", "Everybody who opens the address can read it, also without signing in.", {rows: 2, maxLength: 300})))),
    h("section", {class: "panel"}, h("h2", null, "How to reach IT"), h("p", {class: "dim"}, "People see this when they need help. Leave empty what you do not have. It is also shown on the page for signing in."), h("div", {class: "fields"}, text("phone", "Telephone", "", {maxLength: 60, type: "tel"}), text("email", "Email", "", {maxLength: 254, type: "email"}), text("portal", "Address of the support portal", "It has to begin with http:// or https://.", {maxLength: 500, type: "url"}), text("hours", "When somebody is there", "For example Monday to Friday, 8 to 17", {maxLength: 120}))),
    h("section", {class: "panel"}, h("h2", null, "Reports and wallboards"), h("div", {class: "fields"}, text("report_header", "Line at the top of reports", "", {maxLength: 160}), h("div", {class: "wide"}, text("report_footer", "Text at the end of reports", "", {rows: 2, maxLength: 400})), flag("wall_logo", "Show the logo on wallboards"), flag("wall_name", "Show the name of the organization on wallboards"))),
    h("div", {class: "savebar"}, h("button", {class: "primary"}, "Save branding"), confirmButton("Reset everything", "Remove name, logos and color?", async () => { try { d = await api("/api/brand", {method: "DELETE"}); applyBrand(d.public); box.replaceChildren(); draw(box, d); say("The branding was reset"); } catch (e) { error.textContent = e.message; } }), done, error));
  box.append(h("section", {class: "panel"}, h("h2", null, "Preview"), h("p", {class: "dim"}, "This is how it will look. Nothing changes for others before you save."), preview), form,
    h("section", {class: "panel"}, h("h2", null, "Pictures"), h("p", {class: "dim"}, "PNG, JPEG or GIF with at most 512 KB. A transparent PNG, about 400 pixels wide, looks best. Pictures are used as soon as they are uploaded."), uploadError, uploads));
  let turn = 0, timer = 0;
  async function show() {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const mine = ++turn;
      try { const x = await api("/api/brand/try", {body: values()}); if (mine === turn) { error.textContent = ""; paint(x.values, x.colors); } } catch (e) { if (mine === turn && e.status !== 401) error.textContent = e.message; }
    }, 250);
  }
  function paint(x, colors) {
    const contact = contactLines(x, 16);
    redraw(preview, ["light", "dark"].map(theme => {
      const name = x.app_name || "NetMedic", src = d.public.logo[theme] || "/icon.svg", b = h("span", {class: "button primary"}, "Run a test"), a = h("span", {class: "samplelink"}, "A link"), e = h("div", {class: "preview", "data-theme": theme, "aria-label": theme === "light" ? "Preview, light" : "Preview, dark", role: "img"}, h("header", null, h("img", {src, alt: "", height: 30}), h("b", null, name)), h("div", null, h("b", null, x.organization || "Your organization"), h("p", {class: "pre"}, x.welcome || "Network troubleshooting in plain English"), h("div", {class: "row"}, b, a), contact.length ? h("div", {class: "support"}, contact) : null));
      if (colors) { e.style.setProperty("--accent", colors[theme].accent); e.style.setProperty("--accent-text", colors[theme].text); e.style.setProperty("--accent-soft", colors[theme].soft); }
      return e;
    }));
  }
  function pictures() {
    redraw(uploads, d.assets.map(x => {
      const file = h("input", {type: "file", accept: x.name === "favicon" ? ".png,.ico,.gif" : ".png,.jpg,.jpeg,.gif", class: "offscreen", tabIndex: -1, "aria-hidden": "true", onchange: async () => {
        const f = file.files[0]; if (!f) return;
        uploadError.textContent = "";
        try { d = await api("/api/brand/" + x.name, {file: f}); applyBrand(d.public); pictures(); show(); say(x.label + " uploaded"); } catch (e) { uploadError.textContent = `${x.label}: ${e.message}`; }
        file.value = "";
      }});
      return h("div", {class: "upload"}, h("b", null, x.label), h("div", {class: "pictureframe"}, x.mark ? h("img", {src: `/brand/${x.name}?${x.mark}`, alt: x.label}) : h("span", {class: "small"}, "None")), file,
        h("div", {class: "row"}, button(x.mark ? "Replace" : "Upload", "upload", () => file.click(), {"aria-label": `${x.mark ? "Replace" : "Upload"}: ${x.label}`}), x.mark && button("Remove", null, async () => { try { d = await api("/api/brand/" + x.name, {method: "DELETE"}); applyBrand(d.public); pictures(); show(); } catch (e) { uploadError.textContent = e.message; } }, {class: "quiet", "aria-label": "Remove: " + x.label})));
    }));
  }
  form.addEventListener("input", () => { done.textContent = ""; show(); });
  form.addEventListener("submit", async ev => { ev.preventDefault(); error.textContent = done.textContent = ""; try { d = await api("/api/brand", {body: values()}); applyBrand(d.public); done.textContent = "Saved"; paint(d.values, d.public.colors); } catch (e) { error.textContent = e.message; } });
  paint(v, d.public.colors); pictures();
}
