// What is new in 1.13.0 in a real browser: the pages about Cisco Meraki, the picture of a switch, searching and tracing.
// Started by   node tests/browser.mjs --meraki [WORD]
import {widths} from "./widths.mjs";
const get = (p, path) => p.js(`return await (await fetch(${JSON.stringify("/api/" + path)})).json()`);
let ids = null;
async function known(p) {
  if (ids) return ids;
  const one = async name => { const r = (await get(p, "meraki/devices?q=" + encodeURIComponent(name))).rows.find(r => r.name === name); if (!r) throw new Error("there is no " + name); return r.id; };
  return ids = {core: await one("Core switch"), floor: await one("Floor 1"), big: await one("Floor 2"), small: await one("Meeting room"), ap: await one("AP Lobby"), down: await one("AP Hall"), mx: await one("Firewall A"), devices: Object.fromEntries((await get(p, "devices?brief=1")).devices.map(d => [d.name, d.id]))};
}
const LAPTOP = "00:00:5e:00:53:d1", KEY = /0123456789abcdef0123456789abcdef01234567/;
/** Every page that is looked at in six widths. */
export const pages = async p => { const x = await known(p), lap = (await get(p, "meraki/clients?q=LAPTOP-7")).rows[0]; return ["phones", "phones?view=extensions", "phones?view=networks", "boards/meraki", "reports/meraki-wan", "trace/client?net=" + encodeURIComponent(lap.netref) + "&mac=" + lap.mac, "meraki", "meraki/organizations", "meraki/networks", "meraki/devices", "meraki/devices/" + x.big + "?port=3", "meraki/devices/" + x.floor + "?port=12", "meraki/devices/" + x.core, "meraki/devices/" + x.small, "meraki/devices/" + x.ap, "meraki/devices/" + x.mx, "meraki/appliances", "meraki/switches", "meraki/ports", "meraki/aps", "meraki/clients", `meraki/clients?net=N_1&mac=${encodeURIComponent(lap.mac)}`, "meraki/vlans", "meraki/vpn", "meraki/uplinks", "meraki/firmware", "meraki/events", "meraki/portlog?q=printer", "meraki/history", "meraki/failures", "meraki/review", "settings/connections?show=meraki", "settings/meraki"]; };

export default ({open, post, must, has, sleep}) => {
  const start = async (hash, mode = "technician", o = {}) => { const p = await open(o); await p.js(`localStorage.setItem("mode", "${mode}")`); await p.js("window.before = true"); await p.cmd("Page.reload"); await p.until('!window.before && $("#shell") && !$("#shell").hidden', "the page"); await p.go(hash); return p; };
  return {
    async "lists: columns are resized, rows get compact, and both are kept"() { const p = await start("meraki"); for (const x of ["meraki/devices", "meraki/clients", "meraki/ports"]) await widths(p, must, x); return p; },
    async "phones: extensions, a voice network, and the diagnosis of a phone"() {
      const p = await start("phones"); await p.until('/Reception phone/.test($("#main table").innerText)', "the phones"); const id = (await get(p, "phones")).phones.find(x => x.address === "198.51.100.31").id; has(await p.text("#main table"), "Floor 1", "port 12", "3.2 W", "Connected"); has(await p.text(), "not connected to the telephone system", "SIP registration");
      await p.click("#main .segments button", "Extensions"); await p.click(`#main span:has(> a[href="#/devices/${id}"]) button`, "Change"); await p.fill("#ph-ext", "22x"); await p.click("#main form button", "Save"); await p.until('/2 to 8 digits/.test($("#main form .error").innerText)', "the error"); await p.fill("#ph-ext", "2235"); await p.click("#main form button", "Save"); await p.until('/2235[^]*entered by hand/.test($("#main table").innerText)', "the extension"); await p.shot("phones-extensions");
      await p.click("#main .segments button", "Voice networks"); await p.click("#main button", "Add a voice network"); await p.fill("#pn-name", "Desk phones"); await p.fill("#pn-subnet", "198.51.100.0/24"); await p.fill("#pn-vlan", "30"); await p.click("#main form button", "Save"); await p.until('/Desk phones/.test(($("#main table") || {innerText: ""}).innerText)', "the voice network");
      await p.click("#main table button", "Change"); await p.fill("#pn-vlan", "20"); await p.click("#main form button", "Save"); await p.until('!$("#pn-vlan") && /\\b20\\b/.test($("#main table").innerText)', "the right VLAN");
      await p.fill("#ph-own", "TEL-#\n# #"); await p.click("#main button", "Save the rules"); await p.until('/a rule is an example/i.test($("#main form .error").innerText)', "the error about a rule"); await p.shot("phones-networks");
      await p.click("#main .segments button", "Phones"); await p.fill("#ph-q", "2235"); await p.click("#main table button", "Diagnose"); await p.until('$("#ph-result ol li")', "the result", 30); await p.click("#ph-result summary"); has(await p.text("#ph-result"), "What to do", "Inventory", "Power over Ethernet", "The phone is in VLAN 20, as expected.", "could not be done"); await p.shot("phones-diagnose");
      await p.go("phones?phone=" + id); await p.until('$$("#ph-quality svg path").length >= 2', "the answer times"); has(await p.text("#ph-quality"), "Lost pings", "not the quality of calls"); await p.shot("phones-history");
      return p;
    },
    async "meraki: device badges tolerate unknown sources"() {
      const p = await start("devices");
      await p.until('$("#d-q")', "device filters");
      const labels = await p.js(`const {marks} = await import(location.origin + "/api.js");
        const badges = marks(["glpi", "meraki", "future", "snmp"]);
        return [Array.from(badges.querySelectorAll("[data-mark]"), el => el.textContent), marks(["future"]) === null];`);
      must(labels[0].join("|") === "GLPI Verified|Cisco Meraki|SNMP Enabled" && labels[1], "unexpected device badges");
      return p;
    },
    async "meraki: from the menu to a switch and one of its ports"() {
      const p = await start(""); await p.click("#side a", "Cisco Meraki"); await p.until('$$("#main .mcard").length > 8', "the numbers"); has(await p.text(), "Main office", "AP Hall", "Firewall A", "Active (inferred)", "Configured primary", "VPN peers", "Next step", "How this is worked out"); await p.shot("meraki-overview");
      await p.click(".tabs a", "Switches"); await p.until('$$("#main tbody a").some(a => a.textContent === "Floor 2")', "the switches"); await p.shot("meraki-switches"); await p.click("#main tbody a", "Floor 2"); await p.until('$$("#main .port").length === 52', "52 ports"); has(await p.text(), "Uplink", "Trunk", "Gives power (PoE)", "Turned off", "Not known");
      must(await p.js('return $$("#main .port").every(b => /^Port \\S+, /.test(b.getAttribute("aria-label")))'), "every port says what it is"); await p.shot("meraki-switch");
      await p.click('.port[data-port="3"]'); await p.until('location.hash.includes("port=3") && !$("#port").hidden && $("#port").innerText.includes("Desk phone 3")', "the port"); has(await p.text(), "Directly connected", "Behind: Desk phone 3", "PC-203", "Voice VLAN", "Duplex", "Access: one VLAN"); await sleep(300); await p.shot("meraki-port");
      await p.js('$$("#port summary").find(s => s.textContent.startsWith("Traffic")).click()'); await p.until('$$("#port .chart svg").length', "the curve"); await p.click("#port button", "Retrieve statistics"); await p.until('$("#port").innerText.includes("No errors")', "the counters"); await p.click('.port[data-port="41"]'); await p.until('$("#port").innerText.includes("Half: only one direction")', "half duplex"); return p;
    },
    async "meraki: a port that fell back to a lower speed, and what the other end says"() {
      const p = await start("meraki/ports"); await p.until('$("#v-look")', "the ports"); await p.fill("#v-q", "AP Lobby"); await p.until('$$("#main tbody tr").length === 1', "the port of the access point"); await p.click("#main tbody a"); await p.until('$("#port") && !$("#port").hidden && $("#port .finding")', "the findings");
      has(await p.text(), "the link fell back to 100 Mbps", "almost full", "Connection speed mismatch detected.", "Status of the switch port", "Ethernet status of the access point", "Into the switch", "Out of the switch", "What to check", "never starts it"); await sleep(300); await p.shot("meraki-port-findings"); return p;
    },
    async "meraki: lists are searched, sorted and remembered, in any way of writing an address"() {
      const p = await start("meraki/clients"); await p.until('$$("#main tbody tr").length > 10', "the clients"); await p.fill("#v-q", "00-00-5E-00-61-04"); await p.until('$$("#main tbody tr").length === 1 && $("#main tbody").innerText.includes("PC-204")', "one client"); await p.click("#main tbody a", "PC-204"); await p.until('$("#main h1").textContent === "PC-204"', "the client"); has(await p.text(), "Where it was", "Floor 2, port 4"); await p.shot("meraki-client");
      await p.go("meraki/ports"); await p.until('$$("#main tbody tr").length > 10', "the ports"); await p.fill("#v-look", "errors"); await p.until('$("#main tbody") && $$("#main tbody tr").length === 3', "three with a problem"); has(await p.text(), "CRC", "half duplex"); await p.shot("meraki-ports"); return p;
    },
    async "meraki: where the printer was, and that it moved"() {
      const p = await start("meraki/portlog"); await p.until('$("#pl-q")', "the search"); await p.fill("#pl-q", "Hall printer"); await p.until('$$("#main tbody tr").length > 1', "two places"); has(await p.text(), "Floor 1, port 24", "Floor 1 B, port 7", "Now", "Hall printer"); await p.shot("meraki-portlog"); return p;
    },
    async "meraki: access points, signals, failed connections and a client that roams"() {
      const p = await start("meraki/aps"), x = await known(p); await p.until('$$("#main tbody tr").length === 2', "the access points"); await p.shot("meraki-aps"); await p.go("meraki/devices/" + x.ap); await p.until('$$("#main .tile").length > 3', "the access point"); has(await p.text(), "Floor 1, port 23"); await p.click("#main button", "Retrieve statistics"); await p.until('$$("#main table").some(t => /Signal to noise/i.test(t.innerText))', "the signals"); await sleep(300); await p.shot("meraki-ap");
      await p.go("meraki/failures"); await p.until('$("#wf-net")', "the failures"); await p.shot("meraki-failures"); await p.go("meraki/clients?q=LAPTOP-7"); await p.until('$$("#main tbody tr").length === 1', "the laptop"); await p.click("#main tbody a", "Laptop 7"); await p.until('$("#main h1").textContent === "Laptop 7"', "its page"); await p.click("#main button", "Retrieve statistics"); await p.until('$("#main").innerText.includes("Signal to noise (SNR)")', "its signal"); await p.shot("meraki-wireless"); return p;
    },
    async "meraki: one client causes the failures, from the access point to the client and back"() {
      const p = await start("meraki/aps"), x = await known(p); await p.go("meraki/devices/" + x.ap); await p.until('$("#main").innerText.includes("One client accounts for approximately 99%")', "the finding"); await p.click("#main a", "View affected clients");
      await p.until('$("#main .verdict") && $$("#main tbody tr").length === 6', "the clients of this access point"); has(await p.text(), "Check the client's saved wireless credentials before troubleshooting the access point.", "73.4%", "849 (99%)", "Wrong wireless password"); await p.until(`$("#wf-ap").value === "${x.ap}"`, "the access point is chosen"); await p.shot("meraki-failures-ap");
      await p.click("#main .segments button", "By reason"); await p.until('$("#main tbody").innerText.includes("DHCP timeout")', "the reasons"); await p.click("#main .segments button", "By access point"); await p.until('$$("#main tbody tr").length === 1', "the access point"); await p.click("#main .segments button", "By wireless network"); await p.until('$("#main thead").innerText.includes("Access points")', "the networks"); await p.click("#main .segments button", "Single failures"); await p.until('$$("#main tbody tr").length > 100', "the single failures");
      await p.click("#main .segments button", "By client"); await p.until('$$("#main tbody tr").length === 6', "the clients"); const before = await p.js("location.hash"); await p.js('$("#main tbody a").click()'); await p.until('$("#main").innerText.includes("No matching inventory record.")', "the client that nobody knows"); has(await p.text(), "Copy hardware address", "Export diagnostic information", "Search NetMedic", "WPA-PSK auth fail", "What to check"); await p.shot("meraki-failed-client");
      await p.click("#main button", "Search NetMedic"); await sleep(600); await p.fill("#wc-name", "Label printer"); await p.click("#main button", "Save name"); await p.until('$("#main h1").innerText === "Label printer"', "the new name"); await p.fill("#wc-note", "Asked at the entrance"); await p.click("#main button", "Add note"); await p.until('$("#main").innerText.includes("Asked at the entrance")', "the note");
      await p.js("history.back()"); await p.until('$$("#main tbody tr").length === 6 && $("#main tbody").innerText.includes("Label printer")', "the list again"); if (await p.js("location.hash") !== before) throw new Error("the filters are lost: " + await p.js("location.hash")); await p.fill("#wf-q", "nobody at all"); await p.until('$("#main").innerText.includes("No failed connection fits these filters.")', "nothing found"); return p;
    },
    async "meraki: the list of manufacturers in the settings"() {
      const p = await start("settings/server"); await p.until('$("#mk-file") && $("#main").innerText.includes("Came with NetMedic")', "the lists"); has(await p.text(), "Large blocks (MA-L)", "no hardware address is ever sent out"); await p.shot("meraki-makers"); return p;
    },
    async "meraki: appliances, uplinks, VPN, VLANs, firmware, events and curves"() {
      const p = await start("meraki/appliances"), x = await known(p); await p.until('$$("#main tbody tr").length === 3', "the appliances"); await p.shot("meraki-appliances"); await p.go("meraki/devices/" + x.mx); await p.until('$("#main").innerText.includes("Configured primary")', "the pair"); await p.until('$$("#main .chart svg").length', "the curves"); await p.shot("meraki-appliance");
      for (const [page, text] of [["uplinks", "203.0.113.10"], ["vpn", "not reachable"], ["vlans", "Voice"], ["firmware", "Versions in use"], ["events", "What NetMedic noticed"], ["networks", "Main office"], ["organizations", "Example Company"]]) { await p.go("meraki/" + page); await p.until(`$("#main").innerText.includes(${JSON.stringify(text)})`, page); await p.shot("meraki-" + page); }
      await p.go("meraki/history"); await p.until('$$("#main .chart svg").length', "the curves"); await p.fill("#mh-part", String(x.big)); await p.until('$("#main").innerText.includes("Power for connected devices") && $$("#main .chart svg").length', "the power"); await p.shot("meraki-history"); return p;
    },
    async "meraki: the state of the connection, its log and what the key may read"() {
      const p = await start("meraki/sync"); await p.until('$$("#main .syncbar").length && $$("#main table").length', "the state"); has(await p.text(), "Connected", "Last successful synchronization", "Synchronizations", "What the API key may read", "Example Company"); await p.js(`$$("#main details").forEach(e => { e.open = true; })`); has(await p.text(), "Licenses", "Status of the devices"); await p.shot("meraki-sync"); return p;
    },
    async "meraki: an alert is read, acknowledged, suppressed and shown again"() {
      const p = await start("meraki/alerts"); await p.until('$$("#main tbody tr").length', "the alerts"); has(await p.text(), "VLAN mismatch", "Needs attention", "Historical"); must(!/<a |href=/.test(await p.text()), "markup is shown"); await p.shot("meraki-alerts");
      await p.click("#main tbody a", "VLAN mismatch"); await p.until('$("#main h1").textContent === "VLAN mismatch" && $("#ma-text")', "the alert"); must(await p.js('return $$("#main a").some(a => a.textContent === "View Meraki documentation" && a.href.startsWith("https://documentation.meraki.com/") && a.rel.includes("noopener"))'), "the documentation");
      await p.fill("#ma-text", "Waits for a part"); await p.click("#main button", "Acknowledge"); await p.until('$("#main").innerText.includes("Waits for a part")', "the acknowledgement"); await p.shot("meraki-alert"); await p.go("meraki/alerts?state=acknowledged"); await p.until('$$("#main tbody tr").length === 1', "in its list");
      await p.click("#main tbody a", "VLAN mismatch"); await p.until('$("#ma-until")', "its page"); await p.click("#main button", "Suppress"); await p.click("#main button", "Hide it for this time?"); await p.until('$("#main").innerText.includes("Suppressed until")', "suppressed"); await p.click("#main button", "End the suppression"); await p.until('!$("#main").innerText.includes("Suppressed until")', "shown again"); await p.click("#main button", "Take the acknowledgement back"); await p.until('$$("#main button").some(b => b.textContent === "Acknowledge")', "active again"); return p;
    },
    async "meraki: devices to check, joined by hand and added"() {
      const p = await start("meraki/review"); await p.until('$$("#main tbody tr").length', "the list"); must(/\d of 10 Meraki devices are joined/.test(await p.text()), "how many are joined"); await p.shot("meraki-review"); await p.click("#main button", "Not in the list"); await p.until('$$("#main tbody input[type=checkbox]").length > 3', "the new ones"); await p.click("#main tbody input[type=checkbox]"); await p.click("#main button", "Add the chosen ones"); await p.until('$("#main").innerText.includes("1 device added")', "it was added"); return p;
    },
    async "meraki: the settings with their guide never show the key"() {
      const p = await start("settings/connections?show=meraki"); await p.until('$("#k-meraki-key")', "the fields"); must(await p.js('return /Stored/.test($("#k-meraki-key").placeholder) && !$("#k-meraki-key").value'), "the key is stored and not shown"); has(await p.text(), "Devices to check", "NetMedic only reads"); await p.shot("meraki-settings"); must(!KEY.test(JSON.stringify(await get(p, "connections/meraki"))), "the key is in the answer"); return p;
    },
    async "trace: from a search to the way to the internet, with what is certain and what is not"() {
      const p = await start(""); await p.click("#find"); await p.until('$("#finder-text").offsetParent', "the search"); await p.fill("#finder-text", "00 00 5e 00 61 04"); await p.until('$$(".hitactions a").length', "what can be done"); await p.shot("trace-search");
      await p.js('$$(".hitactions a").find(a => a.textContent === "Trace connection").click()'); await p.until('$$("#main .tracehop").length > 3', "the way"); has(await p.text(), "PC-204", "Probable", "Confirmed", "Floor 2", "Core switch", "Internet", "Last checked", "Cisco Meraki"); must(await p.js('return $$("#main .tracestep.inferred").length === 1'), "only the step to the phone is probable"); await p.shot("trace-pc");
      const lap = (await get(p, "meraki/clients?q=LAPTOP-7")).rows[0]; await p.go(`trace/client?net=${encodeURIComponent(lap.netref)}&mac=${lap.mac}`); await p.until('$$("#main .tracehop").length > 3 && $("#main").innerText.includes("AP Lobby")', "the wireless way"); has(await p.text(), "Wireless network"); await p.shot("trace-wireless");
      const d = (await get(p, "devices")).devices.find(d => d.name === "Hall printer"); await p.go("devices/" + d.id); await p.until('$$("#main .quick a").some(a => a.textContent.includes("Trace Connection"))', "the button"); await p.click("#main .quick a", "Trace Connection"); await p.until('$$("#main .tracehop").length > 2', "the way of the printer"); await p.shot("trace-printer"); return p;
    },
    async "meraki: a dashboard, a report and the Integration Health Center"() {
      const p = await start("boards/meraki"); await p.until('/Firewall A/.test($("#main").innerText) && /AP Hall/.test($("#main").innerText)', "the widgets", 20); await sleep(600); await p.shot("meraki-board"); must(!/could not be read/.test(await p.text()), "a widget failed");
      await p.go("reports/meraki-ports"); await p.until('/Floor 2/.test($("#main").innerText) && $$("#main table").length > 0', "the report", 20); await p.shot("meraki-report"); await p.go("settings/connections"); await p.until('$("[data-cloud]")', "the numbers of Meraki"); await p.js('$("[data-cloud]").open = true'); has(await p.text(), "Requests in 24 hours", "Status of the switch ports", "It worked", "Joined with devices of NetMedic"); await p.shot("meraki-health"); return p;
    },
    async "meraki: dark, and on a phone"() {
      const x = await known(await start("meraki")); let p;
      for (const [name, hash] of [["overview", "meraki"], ["switch", `meraki/devices/${x.big}?port=3`]]) { p = await start(hash, "technician", {dark: true}); await p.until('$$("#main .panel, #main .tile").length > 1', name); await sleep(500); await p.shot("meraki-dark-" + name); }
      for (const [name, hash] of [["overview", "meraki"], ["switch", `meraki/devices/${x.big}?port=3`], ["clients", "meraki/clients"]]) { p = await start(hash, "simple", {width: 390, height: 844}); await p.until('$$("#main .panel, #main .tile, #main tbody tr").length > 1', name); await sleep(500); await p.shot("meraki-phone-" + name); }
      must(!KEY.test(await p.js('return document.documentElement.innerHTML')), "the key is on the page"); return p;
    },
  };
};
