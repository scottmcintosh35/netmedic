// The status page for people who have not signed in. It shows only what an administrator has put on it.
import {$, api, h, loading, poll, state} from "/api.js";
import {statusView} from "/statusview.js";

const main = $("main"), dark = matchMedia("(prefers-color-scheme: dark)");
state.expired = () => {};                             // nobody is signed in here
let theme = "system";
function look(brand) {
  const shown = theme === "system" ? dark.matches ? "dark" : "light" : theme, own = brand && brand.logo[shown];
  document.documentElement.dataset.theme = shown;
  if (own && $("logo").getAttribute("src") !== own) $("logo").src = own;
  if (brand && brand.favicon) { $("favicon").removeAttribute("type"); $("favicon").href = brand.favicon; }
}
dark.addEventListener("change", () => look(state.brand)); look(null);
main.append(loading());
let before = "", good = false;
poll(async () => {
  const d = await api("/api/public/status");
  good = true; state.brand = d.brand; theme = d.settings.theme; state.me = {settings: d.settings, can: []};
  document.title = d.title + (d.brand && d.brand.organization ? " - " + d.brand.organization : ""); $("title").textContent = d.title;
  $("enter").textContent = d.signed ? "Open " + ((d.brand && d.brand.name) || "NetMedic") : "Sign in"; look(d.brand);
  const parts = statusView(d); main.replaceChildren(...parts);
  const now = d.offers.map(o => o.state).join(); if (before && now !== before) $("live").textContent = "The state of a service has changed."; before = now;
}, 60000, e => {
  if (e.status === 401 || e.status === 403) return main.replaceChildren(h("section", {class: "panel"}, h("h2", null, "This page is not open for everybody"), h("p", null, e.message), e.status === 401 ? h("p", null, h("a", {class: "button primary", href: "/#/status"}, "Sign in")) : null));
  const words = h("p", {class: "panel error", role: "alert"}, good ? "The page cannot be updated at the moment. What you see is from the time that it says." : e.message); words.id = "trouble";
  if (!good) main.replaceChildren(words); else if (!$("trouble")) main.prepend(words);
});
