// Setting up wallboards: which dashboards, for how long, what may be seen, and which screens are connected.
import {api, button, check, choose, confirmButton, empty, errorLine, failure, h, input, loading, plural, say, when} from "/api.js";
import {boardTabs, dialog} from "/boards.js";
import {icon} from "/icons.js";

export async function wallsPage(main) {
  const error = errorLine(), box = h("div", {class: "stack"}, loading());
  main.append(boardTabs("walls"), h("div", {class: "pagehead"}, h("h1", null, "Wallboards"), h("p", {class: "dim"}, "Dashboards on a television or a large monitor, one after the other. A screen is connected once with a code. After that it can only read, only its wallboard, and nobody is signed in at it.")), error, box);
  let d;
  const draw = x => { d = x; box.replaceChildren(...page()); }, act = (path, body, method) => async () => { error.textContent = ""; try { draw(await api(path, {body, method})); } catch (e) { error.textContent = e.message; error.scrollIntoView({block: "center"}); } };
  try { draw(await api("/api/walls")); } catch (e) { box.replaceChildren(failure(e, () => { main.replaceChildren(); wallsPage(main); })); }

  function page() {
    const add = button("New wallboard", "plus", () => edit(null), {class: "primary"});
    if (!d.walls.length) return [h("div", {class: "panel"}, empty("screen", "There is no wallboard yet", "Choose the dashboards for it first, then connect a screen.", add))];
    return [h("div", {class: "row"}, add), h("div", {class: "stack"}, d.walls.map(w => h("section", {class: "panel wallcard", "aria-label": w.name},
      h("div", {class: "row spread"}, h("h2", {class: "big"}, w.name), h("div", {class: "row"}, button("Change", "pencil", () => edit(w)), confirmButton("Delete", "Really delete?", act("/api/walls/" + w.id, undefined, "DELETE"), {"aria-label": "Delete " + w.name}))),
      h("p", null, `${w.shown.join(", ")}${w.shown.length > 1 ? `; ${w.data.seconds} seconds each` : ""}`),
      h("p", {class: "dim small"}, [w.data.sites ? plural(w.data.sites.length, "location") : "All locations", w.data.shows.length ? "also shows: " + d.shows.filter(([k]) => w.data.shows.includes(k)).map(([, t]) => t.toLowerCase()).join("; ") : "without devices, tickets, addresses and technical details"].join(" · ")),
      h("h3", null, "Screens"), w.screens.length ? h("ul", {class: "plainlist"}, w.screens.map(x => h("li", null, h("span", {class: "row nowrap start"}, icon(x.on ? "healthy" : "untested", 20), h("span", null, h("b", null, x.name || "Screen " + x.id), h("br"), h("span", {class: "dim small"}, `${x.browser} · ${x.on ? "on now" : "last seen " + when(x.seen)}`))), confirmButton("Remove", "Really remove?", act(`/api/walls/${w.id}/screens/${x.id}`, undefined, "DELETE"), {"aria-label": "Remove " + (x.name || "screen " + x.id)})))) : h("p", {class: "dim"}, "No screen is connected yet."),
      h("div", {class: "row"}, button("Connect a screen", "screen", () => connect(w)), button("Use this browser as a screen", "full", () => here(w))))))];
  }

  /** The screen gets the address of this page, so what holds here holds there. */
  const asleep = () => isSecureContext ? "" : h("p", {class: "dim small"}, "Without https://, a browser cannot keep the screen on. Turn off the screen saver and the sleep mode of that computer.");
  function connect(w) {
    const bad = errorLine(), [code, codeField] = input("wall-code", "The code on the screen", "", null, {class: "codefield", maxLength: 12, autocapitalize: "characters", required: true}), [name, nameField] = input("wall-screen", "Name of the screen", "", "Optional, for example: Help desk, left", {maxLength: 60});
    const box = dialog("Connect a screen", h("form", {class: "stack", onsubmit: async ev => { ev.preventDefault(); bad.textContent = ""; try { draw(await api(`/api/walls/${w.id}/screens`, {body: {code: code.value, name: name.value.trim()}})); box.close(); say("The screen is connected"); } catch (e) { bad.textContent = e.message; } }},
      h("p", null, "Open this address in the browser of the screen. It shows a code; type it here."), h("p", null, h("code", null, location.origin + "/wall")), codeField, nameField, asleep(), bad, h("div", {class: "row"}, h("button", {class: "primary"}, "Connect"), button("Cancel", null, () => box.close()))));
    code.focus();
  }
  function here(w) {
    const bad = errorLine(), [name, field] = input("wall-screen", "Name of the screen", "", "Optional", {maxLength: 60}), box = dialog("Use this browser as a screen", h("form", {class: "stack", onsubmit: async ev => { ev.preventDefault(); const tab = window.open("about:blank", "_blank"); try { draw(await api(`/api/walls/${w.id}/here`, {body: {name: name.value.trim()}})); box.close(); if (tab) tab.location = "/wall"; else location.href = "/wall"; } catch (e) { if (tab) tab.close(); bad.textContent = e.message; } }},
      h("p", null, "The wallboard opens in a new tab. You stay signed in here: on a screen that others can reach, sign out in this tab afterwards."), field, asleep(), bad, h("div", {class: "row"}, h("button", {class: "primary"}, "Open it"), button("Cancel", null, () => box.close()))));
  }

  function edit(w) {
    const v = w ? w.data : {boards: [(d.boards.find(b => b[0] === "helpdesk") || d.boards[0])[0]], seconds: 30, theme: "dark", size: "normal", banner: "critical", quiet: true, sound: false, volume: 50, clock: true, shows: [], sites: null}, bad = errorLine(), list = [...v.boards], steps = h("ol", {class: "wallorder"});
    const options = now => { const groups = [...new Set(d.boards.map(b => b[2]))].map(g => h("optgroup", {label: g}, d.boards.filter(b => b[2] === g).map(([k, t]) => h("option", {value: k, selected: k === now}, t)))); return d.boards.some(b => b[0] === now) ? groups : [h("option", {value: now, selected: true}, "(no longer there)"), ...groups]; };
    const fill = () => steps.replaceChildren(...list.map((k, i) => { const one = (pic, text, off, f) => h("button", {type: "button", class: "square quiet", disabled: off, title: text, "aria-label": `${text}: dashboard ${i + 1}`, onclick: () => { f(); fill(); }}, icon(pic, 18));
      return h("li", null, h("select", {"aria-label": `Dashboard ${i + 1}`, onchange: ev => { list[i] = ev.target.value; }}, options(k)), one("up", "Earlier", !i, () => { [list[i - 1], list[i]] = [list[i], list[i - 1]]; }), one("down", "Later", i === list.length - 1, () => { [list[i + 1], list[i]] = [list[i], list[i + 1]]; }), one("trash", "Leave out", list.length < 2, () => list.splice(i, 1))); }));
    fill();
    const [name, nameField] = input("wall-name", "Name", w ? w.name : "", null, {maxLength: 60, required: true}), [seconds, secondsField] = input("wall-seconds", "Seconds for each page", v.seconds, "5 to 3600. A dashboard that is too long for the screen becomes several pages.", {type: "number", min: 5, max: 3600, required: true}), [theme, themeField] = choose("wall-theme", "Colors", d.themes, v.theme), [size, sizeField] = choose("wall-size", "Size of the text", d.sizes, v.size, "It also follows the size of the screen."), [banner, bannerField] = choose("wall-banner", "Red banner for", d.banners, v.banner, "Open incidents that nobody has acknowledged."), [volume, volumeField] = input("wall-volume", "Volume, 0 to 100", v.volume, null, {type: "number", min: 0, max: 100, required: true}),
      [quiet, quietField] = check("wall-quiet", "The banner can be acknowledged at the screen", v.quiet, "That quiets this wallboard. The incident itself stays open."), [sound, soundField] = check("wall-sound", "Play a sound for new incidents", v.sound, "Browsers ask for one click at the screen before they play sounds."), [clock, clockField] = check("wall-clock", "Show date and time", v.clock);
    const shows = d.shows.map(([k, t]) => [k, ...check("wall-shows-" + k, t, v.shows.includes(k), {devices: "Names, states, ports, temperatures and batteries.", tickets: "Their titles can hold names of people.", details: "IP addresses and exact messages. Leave it off where visitors can see the screen."}[k])]), [only, onlyField] = check("wall-only", "Only some locations", !!v.sites), places = d.sites.map(([k, t]) => [k, ...check("wall-site-" + k, t, v.sites ? v.sites.includes(k) : true)]), placeBox = h("div", {class: "checks", hidden: !v.sites}, places.map(p => p[2]));
    only.addEventListener("change", () => { placeBox.hidden = !only.checked; });
    const box = dialog(w ? "Change the wallboard" : "New wallboard", h("form", {class: "stack", onsubmit: async ev => {
      ev.preventDefault(); bad.textContent = "";
      const data = {boards: list, seconds: Number(seconds.value), theme: theme.value, size: size.value, banner: banner.value, quiet: quiet.checked, sound: sound.checked, volume: Number(volume.value), clock: clock.checked, shows: shows.filter(x => x[1].checked).map(x => x[0]), sites: only.checked ? places.filter(x => x[1].checked).map(x => x[0]) : null};
      try { draw(await api("/api/walls" + (w ? "/" + w.id : ""), {body: {name: name.value.trim(), data}})); box.close(); say("Saved"); } catch (e) { bad.textContent = e.message; bad.scrollIntoView({block: "center"}); }
    }}, nameField, h("fieldset", null, h("legend", null, "Dashboards, in this order"), steps, h("div", {class: "row"}, button("Add a dashboard", "plus", () => { if (list.length < 20) { list.push(d.boards[0][0]); fill(); } }))), h("div", {class: "fields"}, secondsField, themeField, sizeField, bannerField),
      h("fieldset", null, h("legend", null, "What the screens may show"), h("p", {class: "dim small"}, "States, incidents, availability and response times are always shown. Names of people never are, except in titles of tickets."), h("div", {class: "stack"}, shows.map(x => x[2]))), d.sites.length > 1 ? h("fieldset", null, h("legend", null, "Locations"), onlyField, placeBox) : "",
      h("fieldset", null, h("legend", null, "At the screen"), h("div", {class: "stack"}, clockField, quietField, soundField, volumeField)), bad, h("div", {class: "row"}, h("button", {class: "primary"}, "Save"), button("Cancel", null, () => box.close()))), {class: "large"});
    if (!w) name.focus();
  }
}
