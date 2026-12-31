// What is new in 1.12.0 in a real browser: clusters, nodes, guests, High Availability, Ceph, backups and planning.
// Started by   node tests/browser.mjs --virtual [WORD]
import {widths} from "./widths.mjs";
const get = (p, path) => p.js(`return await (await fetch(${JSON.stringify("/api/" + path)})).json()`);
let ids = null;
async function known(p) {
  if (ids) return ids;
  const one = async (path, name) => { const r = (await get(p, "virtual/" + path)).rows.find(r => r.name === name); if (!r) throw new Error("there is no " + name); return r.id; };
  return ids = {cluster: await one("clusters", "main"), node: await one("nodes?q=node1&cluster=pve-1", "node1"), down: await one("nodes?q=node5", "node5"), ceph: (await get(p, "virtual/ceph")).rows[0].id, vm: await one("guests?q=web-1", "web-1"), lxc: await one("guests?q=books-1", "books-1")};
}
/** Every page that is looked at in six widths. */
export const pages = async p => { const x = await known(p); return ["virtual", "virtual/clusters", "virtual/clusters/" + x.cluster, "virtual/nodes", "virtual/nodes/" + x.node, "virtual/nodes/" + x.down, "virtual/vms", "virtual/guests/" + x.vm, "virtual/containers", "virtual/guests/" + x.lxc, "virtual/ha", "virtual/storage", "virtual/ceph", "virtual/backups", "virtual/protection", "virtual/tasks", "virtual/alerts", "virtual/history", "virtual/capacity", "virtual/review", "settings/connections?show=pve", "settings/connections?show=pbs", "settings/virtual", "map?virtual=1", "boards/virtual", "reports/virt-week", "reports/virt-backup", "reports/virt-ceph", "dependencies/" + encodeURIComponent("v:" + x.ceph)]; };
const SECRETS = /00000000-1111-2222-3333-444444444444/;

export default ({open, post, must, has, sleep}) => {
  const start = async (hash, mode = "technician", o = {}) => { const p = await open(o); await p.js(`localStorage.setItem("mode", "${mode}")`); await p.js("window.before = true"); await p.cmd("Page.reload"); await p.until('!window.before && $("#shell") && !$("#shell").hidden', "the page"); await p.go(hash); return p; };
  return {
    async "lists: columns are resized, rows get compact, and both are kept"() { const p = await start("virtual"); for (const x of ["virtual/vms", "virtual/nodes", "virtual/storage", "virtual/tasks"]) await widths(p, must, x); return p; },
    async "virtualization: from the menu to a cluster, a node and a guest"() {
      const p = await start(""); await p.click("#side a", "Virtualization"); await p.until('$("#main").innerText.includes("Main cluster") || $("#main").innerText.includes("main")', "the overview");
      await p.until('$$("#main .tile").length > 4', "the numbers"); await p.shot("virtual-overview"); await p.click(".tabs a", "Clusters"); await p.until('location.hash.startsWith("#/virtual/clusters") && $$("#main a").some(a => a.textContent === "main")', "the clusters");
      await p.js('$$("#main a").find(a => a.textContent === "main").click()'); await p.until('/clusters\\/\\d+/.test(location.hash) && $("#main h1").textContent === "main"', "the cluster"); has(await p.text(), "node5"); await p.shot("virtual-cluster");
      await p.js('$$("#main a").find(a => a.textContent === "node1").click()'); await p.until('$("#main h1").textContent === "node1"', "the node"); await p.until('$$("#main .chart").length', "its curves"); await p.shot("virtual-node");
      const x = await known(p); await p.go("virtual/guests/" + x.vm); await p.until('$("#main h1").textContent === "web-1"', "the guest"); has(await p.text(), "Protected", "Network cards", "vmbr0", "An intact backup is not yet a tested restore"); await p.shot("virtual-guest"); return p;
    },
    async "guests: searched, filtered, sorted, and remembered"() {
      const p = await start("virtual/vms"); await p.until('$$("#main tbody tr").length > 10', "the list"); await p.shot("virtual-vms");
      await p.js('const e = $("#main input[type=search]"); e.focus(); e.value = "mail"; for (const t of ["input", "change"]) e.dispatchEvent(new Event(t, {bubbles: true}))'); await p.until('$$("#main tbody tr").length === 3 && location.hash.includes("q=mail")', "three guests");
      await p.go("virtual/ceph"); await p.until('$$(".vosd").length === 15', "another page"); await p.go("virtual/vms"); await p.until('$$("#main tbody tr").length === 3', "the search is remembered"); return p;
    },
    async "ceph: what a warning means and what to look at"() {
      const p = await start("virtual/ceph"); await p.until('$$(".vosd").length === 15', "the disks"); const text = await p.text(); has(text, "HEALTH_WARN", "What to look at", "Really usable", "Raw space", "12 of 15 up", "NetMedic never repairs"); await p.shot("virtual-ceph"); return p;
    },
    async "high availability, tasks, alerts and history"() {
      const p = await start("virtual/ha"); await p.until('$$("#main tbody tr").length > 3', "the guests"); has(await p.text(), "wiki-1", "vm:104"); await p.shot("virtual-ha");
      await p.go("virtual/tasks"); await p.until('$$("#main tbody tr").length', "the tasks"); has(await p.text(), "connection lost"); await p.go("virtual/alerts"); await p.until('$("#main").innerText.includes("Early warnings")', "the alerts"); has(await p.text(), "node5", "there is no backup"); await p.shot("virtual-alerts");
      await p.go("virtual/history"); await p.until('$("#h-what") && $$("#main .chart").length', "the curves"); await p.fill("#h-what", "node"); await p.until('$("#h-part").options.length === 8 && $$("#main .chart").length', "the nodes"); await p.shot("virtual-history"); return p;
    },
    async "backups: servers, protection, a policy for one guest and a rule"() {
      const p = await start("virtual/backups"), x = await known(p); await p.until('$("#main").innerText.includes("Datastores")', "the servers"); has(await p.text(), "offsite", "job failed: connection lost"); await p.shot("virtual-backups");
      await p.go("virtual/protection"); await p.until('$$("#main tbody tr").length > 10', "the guests"); has(await p.text(), "Never backed up", "Verification failed", "Overdue"); must((await p.js('return $("#main").textContent')).includes("old-shop"), "a backup without a guest"); await p.shot("virtual-protection");
      await p.click("#p-policies summary"); await p.click("#p-policies button", "Add a rule"); await p.js('const s = $$("#p-policies .row.inset").at(-1).querySelectorAll("select, input"); s[1].value = "test"; s[2].value = "excluded"'); await p.click("#p-policies button", "Save policies and rules");
      await p.until('[...$$(".vcount")].some(e => /Excluded\\s*8/.test(e.textContent))', "the rule works", 20); await p.go("virtual/guests/" + x.vm); await p.until('$("#g-policy")', "the policy"); await p.fill("#g-policy", "critical"); await sleep(600);
      const d = await get(p, "virtual/guests/" + x.vm); must(d.guard.policy === "critical", "the policy was not kept"); return p;
    },
    async "capacity: what happens without a node, and what is only an estimate"() {
      const p = await start("virtual/capacity"); await p.until('$("#main").innerText.includes("If the largest node fails")', "the page"); has(await p.text(), "What these estimates suppose", "Storage"); await p.click("#main .segments button", "90 days"); await p.until('location.hash.includes("90d") && $$(".vspark").length', "another time"); await p.shot("virtual-capacity"); return p;
    },
    async "a node or guest is joined with a device by a person"() {
      const p = await start("virtual/review"); await p.until('$$("#main .segments button").length === 5', "the page"); await p.click("#main .segments button", "Not in the list"); await p.until('$$("#main tbody tr").length > 5', "what is missing"); await p.shot("virtual-review");
      const n = (await get(p, "devices")).devices.length; await p.js('$("#main tbody input[type=checkbox]").click()'); await p.click("#main button", "Add the chosen ones"); await p.until('/1 device added/.test($("#main").innerText)', "it was added"); must((await get(p, "devices")).devices.length === n + 1, "one device more"); return p;
    },
    async "the settings: tested, added, changed and deleted, and the secret never comes back"() {
      const p = await start("settings/connections"); await p.until('$("#main").innerText.includes("Proxmox Backup Server")', "the list"); await p.go("settings/connections?show=pve"); await p.until('$("#main").innerText.includes("Main cluster")', "the clusters"); await p.shot("virtual-settings");
      await p.click("#main button", "Settings"); await p.until('$("#main form")', "the form"); must(!SECRETS.test(await p.js('return document.documentElement.outerHTML + JSON.stringify(await (await fetch("/api/connections/pve-1")).json())')), "the secret is in the page"); await p.shot("virtual-settings-one");
      await p.click("#main button", "Test Connection"); await p.until('$("#main").innerText.includes("Result of the test") && !$("#main .i-running")', "the result", 30); await p.click("#main button", "Synchronize Now"); await p.until('$("#main").innerText.includes("Asked for new data")', "it reads again");
      await p.click("#main button", "Back"); await p.click("#main button", "Add a cluster"); await p.until('$("#main").innerText.includes("PVEAuditor")', "the guide"); await p.shot("virtual-settings-new"); return p;
    },
    async "the map: guests are a layer of their own"() {
      const p = await start("map"); await p.until('$$(".node").length > 5', "the map", 25); const n = await p.js('return $$(".node").length'); await p.click("#map-guests"); await p.until(`$$(".node").length > ${n} + 20`, "the guests"); await p.shot("virtual-map"); await p.click("#map-guests"); await p.until(`$$(".node").length === ${n}`, "without them"); return p;
    },
    async "a failed node: one outage with everything on it"() {
      const p = await start("outages"); await p.until('$$("#main tbody tr").length', "the outages"); await p.js('$$("#main tbody a").find(a => /node5/.test(a.textContent)).click()'); await p.until('$("#outage-virtual")', "the outage"); await p.shot("virtual-outage"); const t = await p.text(); has(t, "node5"); has(t, "Started elsewhere by High Availability"); has(t, "Still down"); has(t, "Ceph"); return p;
    },
    async "a dashboard, a report, and what depends on a storage"() {
      const p = await start("boards/virtual"); await p.until('/node1/.test($("#main").innerText) && $$("#main .statetiles li").length > 1', "the widgets", 20); await sleep(600); await p.shot("virtual-board"); must(!/could not be read/.test(await p.text()), "a widget failed");
      await p.go("reports/virt-week"); await p.until('/main/.test($("#main").innerText) && $$("#main table").length > 0', "the report", 20); await p.shot("virtual-report");
      await p.go("virtual/storage"); await p.until('$$("#main tbody a").some(a => a.textContent === "What depends on it")', "the storage"); await p.js('$$("#main tbody a").find(a => a.textContent === "What depends on it").click()'); await p.until('location.hash.startsWith("#/dependencies/") && $("#main h1")', "the dependencies"); await sleep(500); await p.shot("virtual-dependencies"); return p;
    },
    async "dark, and on a phone"() {
      for (const [name, hash] of [["overview", "virtual"], ["ceph", "virtual/ceph"], ["capacity", "virtual/capacity"]]) { const p = await start(hash, "technician", {dark: true}); await p.until('$$("#main .panel, #main .tile").length > 1', name); await sleep(500); await p.shot("virtual-dark-" + name); p.close(); }
      const p = await start("virtual", "simple", {width: 390, height: 844}); await p.until('$$("#main .tile").length', "the overview"); await sleep(400); await p.shot("virtual-phone"); return p;
    },
  };
};
