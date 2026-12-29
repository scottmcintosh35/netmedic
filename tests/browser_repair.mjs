// Network Repair, networks with fixed addresses and the network information of a device, in a real browser. Part of   node tests/browser.mjs --links
export default ({open, post, must, has, sleep, sim, get, settings, device}) => {
  const text = "$(\"#main\").innerText", saved = "$(\".saved\") && /Saved/.test($(\".saved\").textContent)";
  const found = async (p, name) => (await get(p, "devices")).devices.find(d => d.name === name);
  const until = async (job, what) => { for (let i = 0; i < 80; i++) { if (await job()) return; await sleep(150); } must(false, what + " did not happen"); };
  const filling = async p => { await settings(p, "glpi"); await p.click("label", "Fill in missing IP addresses by itself"); await p.click("button", "Save settings"); await p.until(saved, "saving"); };

  return {
    async "GLPI: a printer that was imported without its address gets it, and the repair is undone"() {
      const p = await open();
      await filling(p);
      has(await p.text(), "Network Address Synchronization", "Preserve addresses that were entered by hand", "Leave out interfaces that do not lead to the device");
      await p.shot("links-glpi-net-settings");
      await sim("asset Printer PRN-LOBBY EXG7 192.0.2.191 00:00:5e:00:53:e1", "asset Printer PRN-CELLAR EXG8 192.0.2.192 00:00:5e:00:53:e2");
      await post(p, "/api/glpi/network/read", {});
      await until(async () => (await get(p, "glpi/import?q=PRN-CELLAR")).fit, "reading the new printers");
      const refs = (await get(p, "glpi/import?q=PRN-")).rows.filter(r => /LOBBY|CELLAR/.test(r.name)).map(r => r.ref);
      const wish = await post(p, "/api/glpi/import/preview", {groups: [], refs, network: false});
      await post(p, "/api/glpi/import", {assets: Object.fromEntries(wish.data.rows.map(r => [r.ref, r.mark]))});
      await until(() => found(p, "PRN-CELLAR"), "the import");
      const old = await found(p, "PRN-LOBBY");
      must(!old.ip && old.mac === "00:00:5e:00:53:e1", "the printer has an address already: " + JSON.stringify(old));

      await p.go("glpi/repair");
      await p.until("$(\"[data-sum=repair] b\") && Number($(\"[data-sum=repair] b\").textContent) >= 2", "the numbers");
      has(await p.text(), "Without IP address", "Can be repaired", "PRN-LOBBY", "Fill in the address 192.0.2.191");
      await p.shot("links-repair");
      await p.fill("#n-q", "prn-");
      await p.until("$$(\"#main tbody tr\").length < 6 && /PRN-LOBBY/.test($(\"#main tbody\").innerText)", "the search");
      must(await p.js("return $$(\"#main button\").find(b => b.textContent === \"Preview Repairs\").disabled"), "nothing is chosen, and there is a preview");
      await p.click("button", "Select all eligible");
      await p.until(`/2 devices selected/.test(${text})`, "the selection");
      await p.click("button", "Clear selection");
      await p.until(`!/devices selected/.test(${text})`, "no selection");
      await p.click("button", "Select this page");
      await p.click("button", "Preview Repairs");
      await p.until("$(\"[data-repair] [data-go]\")", "the preview");
      has(await p.text("[data-repair]"), "2 get an IP address", "Nothing has been changed yet", "can be undone");
      must(!(await found(p, "PRN-LOBBY")).ip, "the preview has changed something");
      await p.shot("links-repair-preview");
      await p.click("[data-go]");
      await sleep(150);
      await p.click("[data-repair] button", "Repair 2 devices now");
      await p.until("/^Repaired$/.test($(\"[data-repair] h2\").textContent)", "the repair");
      has(await p.text("[data-repair]"), "2 of 2 devices repaired, 0 skipped, 0 failed");
      await p.shot("links-repair-done");
      const now = await found(p, "PRN-LOBBY");
      must(now.id === old.id && now.ip === "192.0.2.191" && now.status === "located", "the printer is wrong: " + JSON.stringify(now));

      await p.go("devices/" + now.id);
      await p.until("$(\"#network [data-state]\")", "the network information");
      has(await p.text("#network"), "Address known", "GLPI supplied", "Awaiting discovery", "192.0.2.191", "00:00:5e:00:53:e1", "Never");
      must(!/Network verified|Online/.test(await p.text("#network")), "it is shown as verified");
      await p.shot("links-device-network");

      await p.go("glpi/repair?q=PRN-LOBBY");
      await p.until("$(\"[data-sum=fixed]\")", "the page");
      await p.click("button", "Undo it");
      await sleep(150);
      await p.click("button", "Undo the repair of 2 devices");
      await p.until(`/2 changes undone/.test(${text})`, "undoing");
      const back = await found(p, "PRN-LOBBY");
      must(back.id === old.id && !back.ip, "it was not undone: " + JSON.stringify(back));
      await p.fill("#n-state", "ignored");
      await p.until("$(\"#main tbody\") && /PRN-LOBBY/.test($(\"#main tbody\").innerText)", "what was undone is not proposed again");
      await filling(p);
      return p;
    },
    async "GLPI: a network with fixed addresses joins by itself only after a clear permission"() {
      const p = await open();
      await p.go("glpi/networks");
      await p.until(`/None yet/.test(${text})`, "the empty list");
      has(await p.text(), "Do not add a network in which devices get their addresses from DHCP", "Static phones");
      await p.click("button", "Add a network");
      await p.fill("#t-name", "Printers");
      await p.fill("#t-net", "192.168.50.0/24");
      await p.click("label", "Join by itself what a scan finds");
      has(await p.text("#main form"), "I am sure that the addresses in this network are fixed");
      await p.click("#main form button", "Save");
      await p.until("$(\"#main form .error\").textContent", "the question for the permission");
      await p.shot("links-networks-edit");
      await p.click("label", "I am sure that the addresses");
      await p.click("#main form button", "Save");
      await p.until("!$(\"#main form\") && $(\"#main tbody\") && /By itself/.test($(\"#main tbody\").innerText)", "the network");
      has(await p.text("#main tbody"), "Printers", "192.168.50.0/24", "Allowed by administrator");
      await p.click("button", "Preview");
      await p.until("$$(\"h2\").some(e => e.textContent === \"Printers: 0 pairs\")", "the pairs");
      await p.shot("links-networks");
      await p.click("tbody button", "Delete");
      await sleep(150);
      await p.click("tbody button", "Delete this network");
      await p.until(`/None yet/.test(${text})`, "deleting");
      return p;
    },
    async "a device: its primary address is chosen by hand, and the history knows the one before"() {
      const p = await open(), id = await device(p, "Front office PC 1"), {ip} = (await get(p, "device/" + id)).network;
      await p.go("devices/" + id);
      await p.until("$(\"#network [data-state]\")", "the network information");
      has(await p.text("#network"), "Primary IP address", "Hardware address", "Connected switch", "Last seen in the network");
      await p.click("#network button", "Change primary address");
      has(await p.text("#network form"), "SNMP and SSH keep the address");
      await p.fill("#p-which", "other");
      await p.fill("#p-other", "127.0.0.1");
      await p.click("#network form button", "Save");
      await p.until("/can be reached/.test($(\"#network form .error\").textContent)", "the refusal");
      await p.fill("#p-other", "192.0.2.211");
      await p.click("#network form button", "Save");
      await p.until("!$(\"#network form\") && /Manually assigned/.test($(\"#network\").innerText)", "the new address");
      has(await p.text("#network"), "192.0.2.211", "Entered by hand");
      await p.click("#network button", "Web address");
      await p.fill("#p-url", "http://192.0.2.211:8080/");
      await p.click("#network form button", "Save");
      await p.until("$$(\"#network a\").some(a => a.href === \"http://192.0.2.211:8080/\" && a.rel.includes(\"noreferrer\"))", "the web address");
      await p.shot("links-device-primary");
      await p.click("#network a", "Address history");
      await p.until(`/Chosen as the primary address/.test(${text})`, "the history");
      has(await p.text("#main tbody"), ip, "192.0.2.211", "administrator");
      await p.shot("links-device-addresses");
      await p.go("changes/addresses");
      await p.fill("#a-q", ip);
      await p.until("$(\"#main tbody\") && /Front office PC 1/.test($(\"#main tbody\").innerText)", "who had the address");
      await p.go("changes/addresses?q=192.0.2.211");
      await p.until(`/[12] found/.test(${text})`, "the search in the address of the page");
      await post(p, `/api/device/${id}/primary`, {address: ""});
      await post(p, `/api/device/${id}/web`, {url: ""});
      return p;
    },
  };
};
