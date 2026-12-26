// The home page of Technician mode: find a device, begin a guided test, and see what is open. Technical details are one click away.
import {api, can, errorLine, h, loading} from "/api.js";
import {boardGrid} from "/boardgrid.js";
import {kindsOf, listing} from "/boards.js";
import {icon} from "/icons.js";
import {problemCards} from "/simple.js";

// Which cards it shows, as far as this account and this installation have them: [kind, width, height, heading]
const CARDS = [["incidents", 6, 5, "Open incidents"], ["zabbix", 6, 5, "Problems in Zabbix"], ["tickets", 6, 5, "Open tickets"], ["apps", 6, 5, "Services"], ["runs", 6, 5, "Latest results"], ["reported", 6, 4, "Reported by people"], ["affected", 6, 4, "Affected locations"]];

export function technicianHome(main) {
  const field = h("input", {id: "find-device", type: "search", placeholder: "Name, address, serial number or location", autocomplete: "off", spellcheck: false}), box = h("div", null, loading()), error = errorLine();
  const find = can("devices") && h("section", {class: "panel"}, h("h2", null, "Find a device"), h("form", {class: "row nowrap findform", role: "search", onsubmit: ev => { ev.preventDefault(); if (field.value.trim()) location.hash = "#/devices?q=" + encodeURIComponent(field.value.trim()); }}, h("label", {class: "offscreen", htmlFor: "find-device"}, "Find a device"), field, h("button", {class: "primary"}, icon("search", 18), h("span", null, "Find"))));
  main.append(...[find, h("section", null, h("div", {class: "sectionhead"}, h("h2", null, "Guided tests"), h("p", {class: "dim"}, "Each one explains its result; the technical details are below it.")), problemCards({class: "compact"})), error, box].filter(Boolean));
  let grid = null, gone = false;
  listing().then(d => {
    if (gone) return;
    const kinds = kindsOf(d), widgets = CARDS.filter(([k]) => kinds[k]).map(([kind, w, hh, title], i) => ({id: "w" + (i + 1), kind, w, h: hh, title}));
    grid = boardGrid({widgets, kinds, ask: body => api("/api/widgets", {body}), told: x => { error.textContent = x.error && x.error.status !== 401 ? x.error.message : ""; }});
    box.replaceChildren(grid.box); grid.start();
  }).catch(e => { if (e.status !== 401) box.replaceChildren(h("p", {class: "error"}, e.message)); });
  return () => { gone = true; if (grid) grid.stop(); };
}
