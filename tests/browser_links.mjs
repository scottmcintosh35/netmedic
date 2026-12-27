// The pages of the connections in a real browser: ports, Zabbix, NetBox, GLPI, Zoho Desk and traps, against simulated ones.
// Started by   node tests/browser.mjs --links [WORD]
export const PAGES = ["glpi", "glpi?kind=possible", "glpi?kind=missing", "glpi?kind=conflict", "glpi?kind=absent", "glpi?kind=unseen", "glpi?kind=synced", "glpi/history", "glpi/pair?bothsides", "glpi/pair?onlyasset", "settings/connections?show=glpi", "devices?show=new", "", "zabbix", "zabbix?state=past", "zabbix/problem", "netbox", "netbox/difference", "netbox/inventory", "traps", "tickets", "tickets?state=all", "tickets/1", "tickets/new?kind=case&ref=5", "devices", "devices/1", ...["performance", "ports", "ports?port=busy", "connections", "incidents", "diagnostics", "monitoring", "tickets", "inventory", "maintenance?plan=1", "notes", "history"].map(x => "devices/1/" + x), "devices/ups/ports", "devices/storage/ports", "devices/7", "devices/7/ports", "incidents/4", "incidents/1", "warnings", "settings/connections", ...["zabbix", "netbox", "desk", "snmp", "traps"].map(x => "settings/connections?show=" + x), "settings/system", "settings/backup"];
const SECRETS = /test-refresh|sign-in-secret|encrypt-secret|test-community|user-token-for-tests|client-secret-for-tests/;

export default ({open, post, must, has, sleep, sim}) => {
  const get = (p, path) => p.js(`return await (await fetch(${JSON.stringify("/api/" + path)})).json()`);
  const settings = async (p, name) => { await p.go("settings/connections?show=" + name); await p.until(`$("#k-${name}-on")`, "the settings of " + name); };
  const device = async (p, name) => { const d = (await get(p, "devices")).devices.find(d => d.name === name); must(d, "there is no device " + name); return d.id; };
  const face = (p, n) => p.js(`const e = $$("#main .port[data-port]")[${n}]; return {look: e.className, label: e.getAttribute("aria-label") || e.textContent, id: e.dataset.port}`);
  /** Read the switch again and wait until a port has another look. */
  const again = async (p, n, look) => { for (let i = 0; i < 12; i++) { await p.click("#read-now"); await p.until('!$("#read-now").disabled', "the end of the reading"); await sleep(400); if ((await face(p, n)).look.includes(look)) return; await sleep(1500); } must(false, `port ${n + 1} is not "${look}" but ${JSON.stringify(await face(p, n))}`); };
  const port = async (p, n) => { await p.js(`$$("#main .port[data-port]")[${n}].scrollIntoView({block: "center"})`); const {id} = await face(p, n); await p.click(`.port[data-port="${id}"]`); await p.until('$("#port h2")', "the details of the port"); return id; };

  return {
    async "connections: the list, a test, and what a wrong token says"() {
      const p = await open(); await p.go("settings/connections"); await p.until('$$("#main .panel, #main .card").length >= 5', "the list");
      has(await p.text(), "Zabbix", "NetBox", "GLPI", "Zoho Desk", "SNMP traps", "3 devices are read", "Everything here is optional");
      for (const name of ["zabbix", "netbox", "glpi", "desk"]) {
        await settings(p, name);
        must(await p.js('return $$("#main input[type=password]").every(e => !e.value) && $$("#main input[type=password]").some(e => /Stored/.test(e.placeholder))'), name + ": a stored secret is in the page, or nothing says that there is one");
        await p.click("button", "Test Connection"); await p.until('$$("h2").some(e => e.textContent === "Result of the test")', "the result of " + name, 30); await p.until('!$$("#main .i-running").some(e => !e.closest("details:not([open])"))', "the end of the test", 30);
        const steps = await p.js('return $$("#main ul[role=status] li").map(e => [e.querySelector("svg").getAttribute("class"), e.innerText])'); must(steps.length >= 2 && !steps.some(([c]) => /problem/.test(c)), name + ": " + JSON.stringify(steps));
      }
      await settings(p, "zabbix"); await p.fill("#k-zabbix-token", "not-the-token"); await p.click("button", "Test Connection");
      await p.until('/does not accept|not valid|wrong|token/i.test(($("#main").innerText.split("Result of the test")[1] || ""))', "an explanation of the wrong token", 30); await p.shot("links-wrong-token");
      await p.go("settings/connections"); await sleep(300); await settings(p, "zabbix"); has(await p.text(), "Connected");             // only tried, not saved
      return p;
    },
    async "ports: the picture of a switch, a port and its history"() {
      const p = await open(), id = await device(p, "Server room switch"); await p.go(`devices/${id}/ports`); await p.until('$$("#main .port[data-port]").length === 26', "26 ports");
      must((await face(p, 0)).look.includes("connected") && (await face(p, 11)).look.includes("off"), "the looks are wrong: " + JSON.stringify([await face(p, 0), await face(p, 11)]));
      must(await p.js('return $$("#main .port[data-port]").every(e => /, (Connected|Not connected|Warning|Fault|Turned off)/.test(e.getAttribute("aria-label")) && e.querySelector("svg, .portempty"))'), "a port says its state by its colour only");
      const keys = await p.js('return $$(".portkey").map(e => Math.round(e.getBoundingClientRect().height))'); must(keys.length === 6 && keys.every(n => n === keys[0]), "the marks of the legend differ in size: " + keys);
      has(await p.text(), "Connected", "Not connected", "Warning", "Fault", "Uplink", "Processor", "Temperature", "Power for connected devices", "What this device does not report");
      await port(p, 2); await p.until('$$("#port svg.lines, #port .chart svg").length >= 3', "the graphs"); has(await p.text("#port"), "Port Gi1/0/3", "Speed", "1 Gbit/s", "Full", "VLAN", "Traffic", "Errors and discarded packets");
      for (const t of ["1 hour", "7 days", "30 days", "24 hours"]) { await p.click("#port .segments button", t); await p.until(`$('#port .segments [aria-pressed="true"]').textContent === "${t}"`, t); }
      await p.click("#port summary", "Show as a table"); await p.until('$$("#port .tall tbody tr, #port table tbody tr").length > 60', "the values as a table"); await p.shot("links-port");
      must((await p.js("return location.hash")).includes("port="), "the port is not in the address"); await p.cmd("Page.reload"); await p.until('$("#port h2") && $("#port h2").textContent.includes("Gi1/0/3")', "the same port after loading the page again");
      await p.js('const e = $$("#main .port[data-port]")[4]; e.focus()'); for (const type of ["keyDown", "keyUp"]) await p.cmd("Input.dispatchKeyEvent", {type, key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, ...(type === "keyDown" ? {text: "\r"} : {})});
      await p.until('$("#port h2").textContent.includes("Gi1/0/5")', "another port with the keyboard");
      await p.click("summary", "Show all ports as a table"); await p.until('$$("#port-table tbody tr").length === 26', "all ports as a table");
      return p;
    },
    async "ports: a cable is pulled out, and an important port becomes a fault"() {
      const p = await open(), id = await device(p, "Server room switch"); await p.go(`devices/${id}/ports`); await p.until('$$("#main .port[data-port]").length === 26', "26 ports"); await p.until('!$("#read-now").disabled', "the button");
      await sim("plug 6 0"); await again(p, 5, "empty"); must(!(await face(p, 5)).look.includes("fault"), "an unused port is a fault");
      await port(p, 7); await p.click("#port summary", "What NetMedic does with this port"); await p.until('$("#n-important")', "the settings of the port");
      const yes = await p.js('return [...$("#n-important").options].map(o => [o.value, o.textContent])'); await p.fill("#n-note", "Cash desk"); await p.fill("#n-important", (yes.find(([, t]) => /^(Yes|Always)/.test(t)) || yes[1])[0]); await p.click("#port form button.primary"); await p.until('$("#port h2").textContent.includes("Cash desk")', "the new description");
      await sim("plug 8 0"); await again(p, 7, "fault"); has((await face(p, 7)).label, "ault"); await p.shot("links-fault");
      await p.go(`devices/${id}`); await p.until('$("[data-about=ports]") && $("[data-about=ports]").innerText.includes("Cash desk")', "the fault on the page of the device");
      await sim("plug 6 1", "plug 8 1"); await p.go(`devices/${id}/ports`); await p.until('$$("#main .port[data-port]").length === 26', "26 ports"); await again(p, 7, "connected"); await again(p, 5, "connected");
      return p;
    },
    async "ports: a UPS runs on its battery"() {
      const p = await open(), id = await device(p, "UPS server room"); await p.go(`devices/${id}/ports`); await p.until('$("#main").innerText.includes("Health")', "the health"); has(await p.text(), "100%");
      await sim("battery"); await p.click("#read-now"); await p.until('/battery/i.test($("#main").innerText) && $("#main").innerText.includes("64%")', "the battery"); has(await p.text(), "17 min"); await p.shot("links-battery"); await sim("power"); await p.click("#read-now"); await p.until('$("#main").innerText.includes("100%")', "the mains power");
      return p;
    },
    async "Zabbix: from a problem to a guided test and an acknowledgment"() {
      const p = await open(); await p.go("zabbix"); await p.until('$$("#main td a").length >= 3', "the problems"); has(await p.text(), "Nginx: Service is down", "A website or web server does not answer as it should.", "Not acknowledged");
      await p.click("#main td a", "Nginx: Service is down"); await p.until('$("#main").innerText.includes("What does it mean?")', "one problem"); has(await p.text(), "What does it mean?", "What to do", "Before this", "Tickets");
      must(await p.js('return $$("#main a[target=_blank]").length >= 2 && $$("#main a[target=_blank]").every(a => a.rel.includes("noopener"))'), "the links to Zabbix are missing or not safe"); must(!/close/i.test(await p.js('return $$("#main button").map(b => b.textContent).join()')), "there is a button that closes a problem");
      await p.fill("#z-ack", "I restart the web server"); await p.click("button", "Acknowledge in Zabbix"); await p.until('$("#main").innerText.includes("I restart the web server") && !/Acknowledged\\s*Not yet/.test($("#main").innerText)', "the acknowledgment"); await p.shot("links-zabbix-problem");
      await p.click("button", "Test it from here"); await p.until('location.hash.startsWith("#/job/")', "the guided test"); has(JSON.stringify(await get(p, "jobs")), "192.0.2.120");
      return p;
    },
    async "Zabbix and NetBox: importing shows first what will happen"() {
      const p = await open(), before = (await get(p, "devices")).devices.length;
      await settings(p, "zabbix"); await p.click("button", "Choose host groups"); await p.until('$$("legend").some(e => e.textContent === "Host groups")', "the host groups"); await p.click("label", "Servers"); await p.click("button", "Show the preview");
      await p.until('$$("h3").some(e => e.textContent.startsWith("Preview"))', "the preview"); has(await p.text(), "srv-app-2", "File server"); must((await get(p, "devices")).devices.length === before, "the preview already changed something"); await p.shot("links-import");
      await p.click("button", "Import"); await p.until('/imported|was added|were added|added/i.test($("#main").innerText)', "the import"); const after = (await get(p, "devices")).devices; must(after.length === before + 1 && after.some(d => d.name === "srv-app-2"), `${before} devices became ${after.length}`);
      await settings(p, "netbox"); await p.click("button", "Show the preview"); await p.until('$$("h3").some(e => e.textContent.startsWith("Preview"))', "the preview of NetBox"); has(await p.text(), "ap-warehouse", "srv-books-1");
      return p;
    },
    async "NetBox: a difference is corrected only after a second click"() {
      const p = await open(); await p.go("netbox"); await p.until('$$("#main td a").length > 8', "the differences"); has(await p.text(), "Address conflict", "Not in NetBox", "Not in NetMedic", "Not clear");
      await p.click("#main td a", "Serial number"); await p.until('$$("h2").some(e => e.textContent === "Both sides")', "both sides"); has(await p.text(), "What do you want to do?", "SIM1234ABCD", "SN-SW-0001", "After that");
      const log = async () => (await get(p, "connections/netbox/changes")).changes.length, n = await log(), b = "#main button";
      await p.click(b, "Correct NetBox"); await sleep(500); must(await log() === n, "one click was enough"); await p.shot("links-netbox-sides");
      await p.js('const e = $$("#main button").find(e => e.getClientRects().length && /NetBox/.test(e.textContent) && /\\?|Yes|Change/.test(e.textContent)); if (!e) throw new Error("no question: " + $$("#main button").map(e => e.textContent)); e.click()');
      await p.until('$("#main").innerText.includes("Corrected")', "the correction"); must(await log() === n + 1, "it is not in the list of changes");
      await p.go("netbox"); await p.until('$$("#main td a").length > 5', "the differences"); await p.click("#main td a", "Address conflict"); await p.until('$$("h2").some(e => e.textContent === "Both sides")', "the conflict"); await p.click("button", "Leave it as it is"); await p.until('$("#main").innerText.includes("Left as it is")', "the decision"); await p.click("button", "Open it again"); await p.until('$$("button").some(e => e.textContent.includes("Leave it as it is"))', "open again");
      has(await p.js('return await (await fetch("/api/netbox/export?state=open")).text()'), "ap-warehouse"); return p;
    },
    async "Zoho Desk: a ticket is read and changed before it is sent, and only once"() {
      const p = await open(), cid = (await get(p, "incidents")).incidents.find(c => c.title === "The router does not answer").id; await p.go("incidents/" + cid); await p.until('$("[data-tickets] a, [data-tickets] button")', "the tickets of the incident"); await p.click("[data-tickets] a, [data-tickets] button", "Create a ticket"); await p.until('$("#t-text")', "the form");
      const text = await p.js('return $("#t-text").value'); has(text, "What was found", "Location: Main office"); must(!/192\.0\.2\.|password/i.test(text), "an internal address is in the text: " + text); await p.shot("links-ticket-new");
      await p.fill("#t-subject", "The router was off for a while"); await p.fill("#t-text", text + "\n\nThe power supply was replaced."); await p.click("button", "Send to Zoho Desk"); await p.until('/^#\\/tickets\\/\\d+$/.test(location.hash) && $("#main").innerText.includes("Ticket #")', "the ticket"); has(await p.text(), "The router was off for a while", "Open");
      await p.fill("#t-note", "The new power supply works."); await p.click("button", "Add the note"); await p.until('$("#main").innerText.includes("The new power supply works.")', "the note"); must(!/close/i.test(await p.js('return $$("#main button").map(b => b.textContent).join()')), "there is a button that closes a ticket"); await p.shot("links-ticket");
      await p.go("tickets/new?kind=case&ref=" + cid); await p.until('/already/.test($("#main").innerText)', "the hint that there is a ticket"); must(!await p.js('return $$("#main button").some(b => /Send to Zoho/.test(b.textContent))'), "a second ticket can be sent");
      await p.go("incidents/" + cid); await p.until('$("[data-tickets]").innerText.includes("The router was off for a while")', "the ticket at the incident"); return p;
    },
    async "a device: what each system says, joined and separated by hand"() {
      const p = await open(), id = await device(p, "Server room switch"), phone = await device(p, "Reception phone"); await p.go("devices/" + id); await p.until('$("[data-about=ports]")', "the page"); has(await p.text(), "EX-24P", "NetBox", "Ports and health", " of 26 connected", "Rack location");
      await p.go(`devices/${id}/monitoring`); await p.until('$("[data-about=monitoring]")', "Zabbix"); has(await p.text(), "Interface Gi1/0/12(): Link down"); await p.go(`devices/${id}/tickets`); await p.until('$("[data-tickets]")', "the tickets"); await p.go(`devices/${id}/inventory`); await p.until('$("[data-about=inventory]")', "NetBox");
      await p.click("summary", "Compare with NetMedic"); await p.until('$("#about-pairs table")', "both sides"); await p.shot("links-device");
      await p.go(`devices/${phone}/monitoring`); await p.until('$("#about-zabbix")', "a choice"); const ref = await p.js('return [...$("#about-zabbix").options].find(o => o.textContent.includes("prn-label") || o.value).value'); await p.fill("#about-zabbix", ref); await p.click("[data-about=monitoring] button", "Join"); await p.until('$("[data-about=monitoring]").innerText.includes("chosen by hand")', "the joined entry");
      await p.click("[data-about=monitoring] button", "Not this one"); await sleep(200); must((await p.text("[data-about=monitoring]")).includes("chosen by hand"), "one click was enough"); await p.click("[data-about=monitoring] button", "Separate it"); await p.until('$("#about-zabbix")', "separated again");
      await p.click("button", "Run diagnostics"); await p.until('location.hash.startsWith("#/job/")', "the guided test"); return p;
    },
    async "traps: a message of a switch arrives and is found"() {
      const p = await open(); await p.go("traps"); await p.until('$$("#main tbody tr").length >= 2', "the messages"); const n = await p.js('return $$("#main tbody tr").length'); has(await p.text(), "Runs on its battery", "3 times");
      await sim("trap"); await sleep(1200); await p.cmd("Page.reload"); await p.until(`$$("#main tbody tr").length > ${n}`, "the new message", 25); has(await p.text(), "ink"); await p.shot("links-traps");
      await p.fill("#t-q", "mains"); await p.until('$$("#main tbody tr").length === 1', "the search"); has(await p.text(), "Mains power is back"); return p;
    },
    async "GLPI: connect to it with a browser, and refuse it first"() {
      const p = await open(), client = async () => { await settings(p, "glpi"); await p.fill("#k-glpi-client_id", "client-0123456789abcdef"); await p.fill("#k-glpi-client_secret", "client-secret-for-tests-0123456789"); };
      const go = async button => { await p.click("button", "Connect to GLPI"); await p.until('/Simulated GLPI/.test(document.title)', "the page of GLPI"); must(!/secret|verifier/.test(await p.js("return location.href")), "a secret is in the address"); await p.click("button", button); await p.until('$("h1") && /NetMedic is connected|did not work/.test(document.body.innerText)', "the way back"); };
      await client(); const own = await p.js("return location.origin"), uri = () => p.js('return $("#k-glpi-redirect").value');
      must(await uri() === own + "/api/connections/glpi/callback", "the redirect address is wrong: " + await uri()); await p.fill("#k-glpi-address", "https://netmedic.example.com/"); must(await uri() === "https://netmedic.example.com/api/connections/glpi/callback", "the redirect address does not follow: " + await uri());
      await p.click("button", "Connect to GLPI"); await p.until('/open NetMedic at https:\\/\\/netmedic.example.com/i.test($("#main").innerText)', "why that cannot work"); await p.fill("#k-glpi-address", own); await p.click("button", "Copy"); await p.until('$$("button").some(b => /Copied|Copying failed/.test(b.textContent))', "copying"); await p.shot("links-glpi-settings");
      await go("Refuse"); has(await p.text("body"), "This did not work", "refused in GLPI"); await p.click("a", "Continue"); await p.until('$("#k-glpi-redirect")', "the settings again"); has(await p.text(), "Not connected yet"); must(await p.js('return $("#k-glpi-client_id").value') === "client-0123456789abcdef", "the settings were not kept");
      await go("Authorize"); await p.shot("links-glpi-back"); has(await p.text("body"), "NetMedic is connected to GLPI"); await p.click("a", "Continue"); await p.until('$("#k-glpi-redirect") && /NetMedic has access to GLPI/.test($("#main").innerText)', "the access");
      must(p.outside.every(u => /^http:\/\/localhost:\d+\/(api\.php\/v2\/authorize|favicon\.ico$)/.test(u)), "it went somewhere else: " + p.outside); p.outside.length = 0;
      /** The page is not drawn again by itself, so look again until the synchronization is done. */
      const shown = async (words, what) => { for (let i = 0; i < 20; i++) { await sleep(700); await p.go("settings/connections"); await p.until('$$("#main .linkcards li").length', "the list"); await settings(p, "glpi"); await p.until('$("#k-glpi-redirect")', "the settings"); if ((await p.text()).includes(words)) return; } must(false, "waited for " + what + ". The page says: " + (await p.text()).slice(-900)); };
      await p.fill("#k-glpi-api", "v2"); await p.click("button", "Save settings"); await p.until('$(".saved") && /Saved/.test($(".saved").textContent)', "saving"); await shown("new API 2.3.0", "what was read with the new API"); has(await p.text(), "Can only read assets"); await sim("glpi"); await p.click("button", "Test Connection"); await p.until('/with the new API in version 2.3.0/.test($("#main").innerText)', "the test after an hour", 30);
      await p.click("button", "Disconnect"); await sleep(150); await p.click("button", "Take the access away"); await p.until('/Not connected yet/.test($("#main").innerText)', "the end of the access"); await p.fill("#k-glpi-api", "auto"); if (!await p.js('return $("#k-glpi-on").checked')) await p.click("label", "Use GLPI"); await p.click("button", "Save settings"); await p.until('$(".saved") && /Saved/.test($(".saved").textContent)', "saving"); await shown("older API", "the first way again"); return p;
    },
    async "GLPI: a possible match is confirmed, a value taken over and undone"() {
      const p = await open(); await p.go("devices"); await p.click("button", "Reconcile with GLPI"); await p.until('$$("#main .segments button").length === 7 && $$("#main tbody tr").length', "the comparison"); await p.click(".segments button", "Possible matches"); await p.until('/PRN-WAREHOUSE/.test($("#main").innerText)', "the printer"); has(await p.text(), "addresses change"); await p.shot("links-glpi-possible");
      await p.click("tbody a", "Compare"); await p.until('$$("h2").some(e => e.textContent === "Both sides")', "both sides"); has(await p.text(), "It is not certain", "Network cards in GLPI"); await p.click("button", "Yes, they belong together"); await p.until('/They belong together\\./.test($("#main").innerText)', "the match"); has(await p.text(), "EXP400D", "taken over from GLPI", "entered by hand"); await p.shot("links-glpi-pair");
      await p.js('$$("input[type=checkbox]").find(e => e.getAttribute("aria-label") === "Take over: Department").click()'); await p.click("button", "Preview"); await p.until('$("[data-preview]")', "the preview"); has(await p.text("[data-preview]"), "Logistics", "Shipping", "Nothing has been changed yet"); must((await get(p, "devices")).devices.find(d => d.name === "Label printer").department === "Logistics", "the preview has changed something");
      await p.click("button", "Take over 1 value"); await p.until('/1 value taken over/.test($("[data-preview]").innerText)', "the end"); must((await get(p, "devices")).devices.find(d => d.name === "Label printer").department === "Shipping", "nothing was taken over");
      await p.click("[data-preview] button", "Undo"); await p.until('/1 value undone/.test($("[data-preview]").innerText)', "undoing"); must((await get(p, "devices")).devices.find(d => d.name === "Label printer").department === "Logistics", "it was not undone");
      await p.go("glpi/history"); await p.until('$$("#main details").length >= 2', "the changes"); has(await p.text(), "Undone"); await p.click("summary", "by administrator"); await p.shot("links-glpi-history"); return p;
    },
    async "GLPI: a preview for all devices, and the page of one"() {
      const p = await open(); await p.go("glpi?kind=conflict"); await p.until('/PC-FRONT-2/.test($("#main").innerText)', "the conflict"); has(await p.text(), "Both say something else about", "Department"); await p.go("glpi"); await p.until('$("#g-mode")', "the choice"); await p.fill("#g-mode", "force"); await p.click("button", "Preview for all confirmed"); await p.until('$("[data-preview]")', "the preview"); has(await p.text("[data-preview]"), "PC-FRONT-2", "Sales", "Marketing", "Nothing has been changed yet"); await p.shot("links-glpi-preview"); await p.click("[data-preview] button", "Cancel"); must(!await p.js('return !!$("[data-preview]")'), "the preview is still there");
      await p.fill("#g-q", "EXC7010A"); await p.until('$$("#main tbody tr").length === 1', "the search for a serial number"); await p.fill("#g-q", "dana"); await p.until('$$("#main tbody tr").length === 1 && /Dana Reed/.test($("#main tbody").innerText)', "the search for a person");
      await p.go("devices"); await p.until('$$("#main [data-mark=glpi]").length >= 3', "the badges"); await p.fill("#d-q", "pc-5 dana"); await p.until('$$("#main tbody tr").length === 1', "the search for a model"); await p.shot("links-glpi-devices"); await p.click("tbody a", "Front office PC 1"); await p.until('$(".devicetabs")', "the page of the device"); await p.click(".devicetabs a", "Inventory"); await p.until('$("[data-about=asset] table")', "the section of GLPI");
      has(await p.text("#about-marks"), "GLPI Verified", "NetBox Verified"); has(await p.text("[data-about=asset]"), "GLPI Asset Information", "Dana Reed", "EXC7010A", "Example CPU i5-12500T", "16 GB", "Windows 11 Pro 23H2", "Last inventory: 2026-12-20"); must(await p.js('const a = $$("[data-about=asset] a").find(a => a.textContent === "Open in GLPI"); return /front\\/computer\\.form\\.php\\?id=\\d+$/.test(a.href) && a.rel.includes("noreferrer")'), "the way to GLPI is wrong"); await p.shot("links-glpi-device"); return p;
    },
    async "GLPI: a technician sees it, and changes nothing"() {
      const p = await open(); await post(p, "/api/accounts", {name: "Tara", role: "technician", password: "local-test-tara-1"}); const t = await open({session: false}); await t.until('!$("#name-field").hidden', "the field for the name"); await t.signIn("Tara", "local-test-tara-1");
      await t.go("glpi"); await t.until('$$("#main tbody tr").length >= 3', "the matches"); must(!await t.js('return $$("#main tbody input, #g-mode, #main button").some(e => e.matches("input, #g-mode") || /Reconcile|Preview|same/.test(e.textContent))'), "there are buttons that may not be used"); has(await t.text(), "Dana Reed"); await t.click("tbody a", "Compare"); await t.until('$$("h2").some(e => e.textContent === "Both sides")', "both sides"); must(!await t.js('return $$("#main button").some(e => /Preview|belong|Separate|Leave/.test(e.textContent))'), "a technician can change a match");
      must(!t.errors.length, "script errors: " + t.errors.slice(0, 3).join(" | ")); t.close(); await p.js('await fetch("/api/accounts/Tara", {method: "DELETE", headers: {"X-Netmedic": "1"}})'); return p;
    },
    async "connections: who may do what"() {
      const p = await open(); await post(p, "/api/accounts", {name: "Lena", role: "standard", password: "local-test-lena-1"}); await post(p, "/api/accounts", {name: "Theo", role: "technician", password: "local-test-theo-1"});
      const s = await open({session: false}); await s.until('!$("#name-field").hidden', "the field for the name"); await s.signIn("Lena", "local-test-lena-1"); await s.until('$(".problemcard")', "the problem cards");
      must(!/Zabbix|NetBox|GLPI|Tickets|Traps/.test(await s.text("body")), "a standard user sees the connections"); must(!s.errors.length, "script errors: " + s.errors.slice(0, 3).join(" | ")); s.close();
      const t = await open({session: false}); await t.until('!$("#name-field").hidden', "the field for the name"); await t.signIn("Theo", "local-test-theo-1"); await t.go("zabbix"); await t.until('$$("#main td a").length >= 3', "the problems for a technician"); await t.go("settings/connections"); await sleep(500); must(!/API token|client secret/i.test(await t.text()), "a technician sees the settings of the connections"); must(!t.errors.length, "script errors: " + t.errors.slice(0, 3).join(" | ")); t.close();
      for (const path of ["session", "connections", "connections/zabbix", "connections/netbox", "connections/desk", "connections/snmp", "connections/glpi", "glpi", "glpi/history", "zabbix", "netbox", "tickets"]) must(!SECRETS.test(JSON.stringify(await get(p, path))), "a secret is in the answer of " + path);
      await p.js('for (const x of ["Lena", "Theo"]) await fetch("/api/accounts/" + x, {method: "DELETE", headers: {"X-Netmedic": "1"}})'); return p;
    },
    async "Zoho Desk is not there for a while, and the ticket waits"() {
      const p = await open(); await sim("wait 60"); const id = await device(p, "File server"); await p.go(`tickets/new?kind=device&ref=${id}`); await p.until('$("#t-subject")', "the form"); await p.fill("#t-subject", "The disk of the file server is almost full"); await p.click("button", "Send to Zoho Desk");
      await p.until('$("#main").innerText.includes("Waiting to be sent") && $("#main").innerText.includes("Next try")', "the ticket that waits", 20); await p.shot("links-ticket-waits"); await p.click("button", "Do not send it"); await sleep(200); await p.click("button", "Withdraw"); await p.until('/withdrawn|not sent/i.test($("#main").innerText)', "the withdrawn ticket"); await sim("wait 0"); return p;
    },
    async "a connection that is turned off disappears everywhere"() {
      const p = await open(); await settings(p, "zabbix"); await p.click("label", "Use Zabbix"); await p.click("button", "Save settings"); await p.until('/Turned off|is off/i.test($("#main").innerText)', "off"); await p.cmd("Page.reload"); await p.until('$("#shell") && !$("#shell").hidden', "the page"); await p.go(""); await p.until('$(".problemcard")', "the start page"); must(!/Zabbix/.test(await p.text("body")), "Zabbix is still on the start page");
      await p.go(`devices/${await device(p, "Server room switch")}/monitoring`); await p.until('$("#main").innerText.includes("Monitoring by NetMedic")', "the device"); await sleep(600); must(!await p.js('return !!$("[data-about=monitoring]")'), "Zabbix is still on the page of a device");
      await settings(p, "zabbix"); must(!await p.js('return $("#k-zabbix-on").checked'), "it is still on"); await p.click("label", "Use Zabbix"); await p.click("button", "Save settings"); await p.until('/Connected/.test($("#main").innerText)', "on again, with the stored token", 25); return p;
    },
  };
};

/** The pages with the numbers that they have here. */
export const pages = async p => {
  const x = await p.js('const j = async a => (await fetch("/api/" + a)).json(), d = (await j("devices")).devices, id = n => d.find(x => x.name === n).id, sw = id("Server room switch"); return {problem: (await j("zabbix")).problems[0].event, difference: (await j("netbox")).findings[0].id, ups: id("UPS server room"), storage: id("Backup storage"), busy: (await j(`ports/${sw}`)).ports.find(p => p.name === "Te1/1/1").id, ...await (async () => { const r = (await j("glpi")).rows[0], u = (await j("glpi?kind=unseen")).rows.find(r => !r.device); return {bothsides: `device=${r.device.id}&ref=${r.asset.ref}`, onlyasset: `ref=${u.asset.ref}`}; })()}');
  return PAGES.map(a => a.replace(/problem|difference|busy|bothsides|onlyasset|\bups\b|storage/, m => x[m]));
};
