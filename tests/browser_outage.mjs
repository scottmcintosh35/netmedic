// What is new in 1.11.0 in a real browser: outages, the history of changes and what depends on what.
// Started by   node tests/browser.mjs --outage [WORD]
import {widths} from "./widths.mjs";
const get = (p, path) => p.js(`return await (await fetch(${JSON.stringify("/api/" + path)})).json()`);
let ids = null;
async function known(p) {
  if (ids) return ids;
  const now = (await get(p, "outages?q=Access")).rows[0], old = (await get(p, "outages?view=recent&q=Access")).rows[0], device = (await get(p, "devices")).devices.find(d => d.name.startsWith("Access switch"));
  return ids = {now: now.id, old: old.id, device: device.id};
}
/** Every page that is looked at in six widths. */
export const pages = async p => { const x = await known(p); return ["outages", "outages?view=recent", "outages?view=planned&q=nothing", "incidents/" + x.now, "incidents/" + x.old, "reports/outages", "reports/changes", "reports/infrastructure", "changes", "changes/history", "changes/history?q=nothing-like-this", "dependencies", "dependencies?hand=1", "dependencies/device%3A" + x.device, "settings/outages", "map?incident=" + x.now]; };

export default ({open, post, must, has, sleep}) => {
  const advanced = async (p, mode = "advanced") => { await p.js(`localStorage.setItem("mode", "${mode}")`); await p.js("window.before = true"); await p.cmd("Page.reload"); await p.until('!window.before && $("#shell") && !$("#shell").hidden', "the page"); return p; };
  return {
    async "lists: columns are resized, rows get compact, and both are kept"() { const p = await advanced(await open()); for (const x of ["outages", "changes/history"]) await widths(p, must, x); return p; },
    async "outages: found, filtered, sorted, remembered"() {
      const p = await advanced(await open()), x = await known(p);
      await p.click("#side a", "Outages"); await p.until('$$("#main tbody tr").length', "the table");
      has(await p.text(), "Access switch 2nd floor does not answer", "Confirmed", "High", "9 parts", "2nd floor", "Nobody", "Going on now");
      await p.click(".segments button", "7 days"); await p.until('location.hash.includes("view=recent") && $("#main tbody a[href=\\"#/incidents/' + x.old + '\\"]")', "the one before");
      await p.fill("#o-q", "power supply"); await p.until('$$("#main tbody tr").length === 1', "found by its solution"); await p.go("incidents"); await p.until('$("#main h1").textContent === "Incidents"', "another page");
      await p.go("outages"); await p.until('$("#o-q") && $("#o-q").value === "power supply" && location.hash.includes("recent")', "the filter is remembered"); await p.click("#main button", "Clear the filters"); await p.until('$$("#main tbody tr").length > 1', "all of them");
      await p.click("#main thead button", "Affected"); await p.until('$$("#main tbody tr")[0].innerText.includes("9 parts")', "sorted"); await p.js('$$("#main details summary")[0].click()'); await p.click("#main .plaincheck", "Departments"); await p.until('$("#main thead").innerText.includes("Departments")', "one more column"); await p.shot("outage-list");
      const r = await p.js('const r = await fetch($("#o-export").href); return [r.status, await r.text()]'); must(r[0] === 200 && r[1].includes("Access switch 2nd floor"), "the file: " + r); await p.click(".segments button", "Going on"); await p.until(`$('#main a[href="#/incidents/${x.now}"]')`, "the one that goes on"); return p;
    },
    async "an outage: its cause, what hangs on it, who takes it, and what was changed before"() {
      const p = await advanced(await open()), x = await known(p); await p.go("incidents/" + x.now); await p.until('$("#outage-course")', "the page");
      const text = await p.text(); has(text, "Confirmed cause", "What speaks for it", "What to check", "On the way to it", "Server room switch", "Phone 207", "Not tested, but it depends on it", "Departments", "Sales", "Course");
      await p.shot("outage-one"); await p.fill("#o-who", "administrator"); await p.until('$("#outage-course").innerText.includes("Given to administrator")', "who takes it"); await p.fill("#o-bad", "critical"); await p.until('$("#outage-course").innerText.includes("How bad it is: critical")', "how bad it is"); await p.click("#main button", "Acknowledge"); await p.until('$("#outage-course").innerText.includes("Takes care of it")', "acknowledged");
      must(!(await p.text("#outage-before")).includes("same time"), "the changes are there before anybody asked"); await p.click("#main button", "Show changes before this outage"); await p.until('$$("#outage-before tbody tr").length >= 2', "the changes"); has(await p.text("#outage-before"), "does not mean that one of them was the cause", "VLAN of port Gi1/0/24", "On the way to it", "by Ada", "Observed; nobody is known"); must(!(await p.text("#outage-before")).includes("Firmware"), "that was hours ago");
      await p.click("#outage-before button", "24 hours"); await p.until('$("#outage-before").innerText.includes("Firmware")', "a longer time"); await p.fill("#o-hours", "2"); await p.click("#outage-before form button"); await p.until('!$("#outage-before").innerText.includes("Firmware") && $("#outage-before tbody")', "a time of one's own"); await p.shot("outage-changes");
      await p.click("#outage-cause a", "Show on the map"); await p.until('$(".node.source") && $$(".link.struck").length > 5 && $$(".node.dim").length', "the map with the cause", 25); await p.shot("outage-map"); return p;
    },
    async "an outage that is over is opened again"() {
      const p = await advanced(await open()), x = await known(p); await p.go("incidents/" + x.old); await p.until('$("#outage-work")', "the page"); has(await p.text(), "The power supply was loose."); await p.click("#main button", "Open it again"); await p.click("#main button", "Open it again?"); await p.until('$("#outage-course").innerText.includes("Opened it again")', "opened again");
      await p.fill("#n-solve", "The power supply was loose."); await p.click("#main button", "Save solution"); await p.until('$("#outage-course").innerText.includes("Entered the solution")', "solved again"); return p;
    },
    async "parts are taken out and put back by hand"() {
      const p = await advanced(await open()), x = await known(p); await p.go("incidents/" + x.now); await p.until('$("#outage-work")', "the page"); await p.until('[...$$("#outage-work summary")].some(e => e.textContent.includes("belong together"))', "the parts that are down", 40);
      await p.click("#outage-work summary"); await p.click("#outage-work .plaincheck", "Phone 203"); await p.click("#outage-work button", "Take them out"); await p.until('$("#outage-course").innerText.includes("Phone 203 was taken out by hand")', "taken out");
      const other = (await get(p, "incidents/" + x.now)).outage.open.find(o => o.title.includes("Phone 203")); must(other, "the new incident"); await p.go("incidents/" + other.id); await p.until(`$("#main h1").textContent.includes("Phone 203") && $("#outage-work summary")`, "the new incident"); await p.click("#outage-work summary"); await p.fill("#o-into", String(x.now));
      await p.click("#outage-work button", "Put it there"); await p.click("#outage-work button", "Really"); await p.until(`location.hash === "#/incidents/${x.now}" && $("#outage-course") && $("#outage-course").innerText.includes("Phone 203 was put here by hand")`, "back again"); return p;
    },
    async "the history of changes"() {
      const p = await advanced(await open()); await p.go("changes"); await p.click(".tabs.second a", "History of changes"); await p.until('$$("#main tbody tr").length > 2', "the history"); has(await p.text(), "Firmware", "15.2(4)", "15.2(7)", "Observed", "Not known", "Ada", "Done in NetMedic");
      await p.fill("#h-kind", "firmware"); await p.until('$$("#main tbody tr").length === 1', "only firmware"); await p.shot("outage-history"); has(await p.text("#main tbody"), "Access switch 2nd floor");
      for (const kind of ["csv", "json"]) { const r = await p.js(`const r = await fetch($('a[data-file="${kind}"]').href); return [r.status, await r.text()]`); must(r[0] === 200 && r[1].includes("15.2(7)"), kind + ": " + r); }
      const d = (await get(p, "devices")).devices.find(d => d.name === "Access point hallway"), full = (await get(p, "device/" + d.id)).device; await p.click("#main button", "Clear the filters"); await post(p, "/api/devices/" + d.id, {name: d.name, category: full.category, address: full.address, mac: full.mac || "", text: "", location: "3rd floor", department: "Sales", notes: "", important: true, tell: true, schedule: null});
      await p.fill("#h-q", "3rd floor"); await p.until('$$("#main tbody tr").length === 1 && $("#main tbody").innerText.includes("admin")', "what somebody has just changed, with their name"); return p;
    },
    async "dependencies: looked at, entered, refused in a circle, and turned off"() {
      const p = await advanced(await open()), x = await known(p); await p.go("dependencies"); await p.until('$$("#main tbody tr").length > 5', "the list"); await p.click("#main button", "Add a dependency"); await p.until('$("#dep-things") && $$("#dep-things option").length > 5', "the names");
      await p.fill("#dep-child", "Server room switch"); await p.fill("#dep-parent", "Phone 203"); await p.click("dialog.dialog button.primary"); await p.until('$("dialog.dialog .error").textContent.includes("circle")', "why it cannot be"); await p.shot("outage-circle");
      await p.fill("#dep-child", "Phone 208"); await p.fill("#dep-parent", "Phone 207"); await p.fill("#dep-way", "power"); await p.click("dialog.dialog button.primary"); await p.until('!$("dialog.dialog")', "saved"); await p.click(".segments button", "Entered by hand"); await p.until('$$("#main tbody tr").length === 1', "the entry"); has(await p.text("#main tbody"), "Phone 208", "Phone 207", "Power");
      await p.click("#main tbody button", "Remove"); await p.click("#main tbody button", "Are you sure?"); await p.until('$("#main").innerText.includes("Nothing was entered by hand")', "removed"); await p.go("dependencies/device%3A" + x.device); await p.until('$("#main").innerText.includes("What would stop with it")', "one part"); has(await p.text(), "Server room switch", "9 parts would stop", "Phone 201"); await p.shot("outage-depend"); return p;
    },
    async "a report that is sent regularly"() {
      const p = await advanced(await open()); await p.go("reports"); await p.until('$("#mailings")', "the panel"); has(await p.text("#mailings"), "Sent regularly", "Nothing is sent regularly", "Email is turned off");
      await p.click("#mailings button", "Send a report regularly"); await p.until('$("#mail-kind")', "the form"); await p.fill("#mail-kind", "outages"); await p.fill("#mail-every", "week"); await p.fill("#mail-to", "no address"); await p.click("dialog.dialog button.primary");
      await p.until('$("dialog.dialog .error").textContent.includes("email addresses")', "what is wrong"); await p.fill("#mail-to", "boss@example.com"); await p.click("dialog.dialog .check, dialog.dialog label", "Spreadsheet"); await p.shot("outage-mailing"); await p.click("dialog.dialog button.primary"); await p.until('!$("dialog.dialog")', "saved");
      has(await p.text("#mailings"), "Outage report", "Web page, Spreadsheet (CSV)", "Every Monday, 07:00", "1 address", "Not yet"); await p.click("#mailings button", "Remove"); await p.click("#mailings button", "Remove it?"); await p.until('$("#mailings").innerText.includes("Nothing is sent regularly")', "removed");
      for (const id of ["outages", "changes", "infrastructure"]) { await p.go("reports/" + id); await p.until('$(".reportpaper h2") && !$(".reportpaper.waits")', id); has(await p.text(".reportpaper"), "Summary", "What this report is based on"); }
      await p.go("reports/outages?period=30d"); await p.until('$(".reportpaper").innerText.includes("Downtime by location")', "the outages"); await p.shot("outage-report"); return p;
    },
    async "settings"() {
      const p = await advanced(await open()); await p.go("settings/outages"); await p.until('$("#s-outage_window")', "the settings"); has(await p.text(), "Finding the common cause", "When nobody reacts", "History of changes", "Set elsewhere"); await p.fill("#s-outage_window", "15"); await p.fill("#s-escalate_to", "boss@example.com"); await p.click("#main button", "Save settings"); await p.until('$(".savebar .saved").textContent === "Saved"', "saved");
      const v = (await get(p, "settings")).values; must(v.outage_window === 15 && v.escalate_to[0] === "boss@example.com", "what is stored"); await p.shot("outage-settings"); return p;
    },
  };
};
