// Settings: the connections to Proxmox VE and Proxmox Backup Server. There can be any number of both.
import {api, button, confirmButton, errorLine, h, say, state, statusIcon} from "/api.js";
import {extend, fieldsForm, stateLine, stepList} from "/connections.js";
import {preferences} from "/frame.js";
import {settingsForm} from "/settings.js";

const GUIDE = {
  pve: ["In Proxmox VE, open Datacenter > Permissions > Users and add a user, for example netmedic with the realm \"Proxmox VE authentication server\". It needs no strong rights and nobody signs in with it.", "Open Datacenter > Permissions > API Tokens and add a token for this user, for example with the name monitoring. Leave \"Privilege Separation\" on. Copy the secret: it is shown only once.",
    "Open Datacenter > Permissions, choose Add > User Permission: path /, the new user, role PVEAuditor, Propagate on.", "Choose Add > API Token Permission: path /, the new token, role PVEAuditor, Propagate on. Both are needed, because a token never may more than its user.", "Enter the addresses of the nodes, the ID of the token (netmedic@pve!monitoring) and its secret below, and choose Test Connection."],
  pbs: ["In Proxmox Backup Server, open Configuration > Access Control > User Management and add a user, for example netmedic with the realm pbs.", "On the tab API Token, add a token for this user, for example with the name monitoring. Copy the secret: it is shown only once.", "On the tab Permissions, choose Add > User Permission: path /, the new user, role Audit, Propagate on.", "Choose Add > API Token Permission: path /, the new token, role Audit, Propagate on. Both are needed.", "Enter the address of the server, the ID of the token (netmedic@pbs!monitoring) and its secret below. The certificate that the server has made for itself contains only its name: enter the name, not the address, and paste the content of /etc/proxmox-backup/proxy.pem as the certificate. Then choose Test Connection."]};
const WORDS = {pve: ["Proxmox VE", "a cluster", "Each cluster is a connection of its own, and so is each server without a cluster."], pbs: ["Proxmox Backup Server", "a backup server", "Each backup server is a connection of its own. One token can see all of its datastores and namespaces, or only some."]};

const guide = (kind, open) => h("details", {class: "panel", open}, h("summary", null, "How to make a token that can only read, step by step"), h("ol", null, GUIDE[kind].map(x => h("li", null, x))), h("p", {class: "dim"}, kind === "pve" ? "The role PVEAuditor may read everything and change nothing. Without VM.GuestAgent.Audit, which it contains from Proxmox VE 9 on, addresses inside of virtual machines stay unknown. No SSH and no root password is needed." : "The role Audit may read everything and change nothing. To show only one datastore, give the role on /datastore/NAME instead, and on /system for the state of the server."));

async function several(box, kind) {
  const [name, one, about] = WORDS[kind], error = errorLine(), body = h("div", {class: "stack"}), list = async () => (await api("/api/connections")).connections.filter(x => x.id.startsWith(kind + "-"));
  async function overview(said) {
    const rows = await list(), now = Date.now() / 1000;
    body.replaceChildren(h("section", {class: "panel"}, h("div", {class: "row spread"}, h("h2", null, name), button("Add " + one, "plus", () => edit(null), {class: "primary"})), h("p", {class: "dim"}, about + " NetMedic only reads."), said && h("p", {class: "saved", role: "status"}, said),
      rows.length ? h("ul", {class: "plainlist"}, rows.map(x => h("li", {class: "row spread top"}, h("div", {class: "stack tight"}, h("h3", null, x.title.replace(/^[^:]*: /, "")), stateLine(x, now)), h("div", {class: "row"}, button("Settings", "settings", () => edit(x.id), {"aria-label": "Settings of " + x.title}))))) : h("p", null, `No connection yet. Add ${one} to begin.`),
      rows.length > 0 && h("p", null, h("a", {href: "#/settings/connections"}, "How the connections work: the Integration Health Center"))), guide(kind, !rows.length));
  }
  async function edit(id) {
    error.textContent = "";
    try {
      const d = await api("/api/connections/" + (id || "new/" + kind)), form = fieldsForm(d), problem = errorLine(), out = h("div"), done = h("span", {class: "saved", role: "status"}), save = h("button", {class: "primary"}, id ? "Save settings" : "Add it");
      const test = button("Test Connection", "pulse", async ev => {
        const b = ev.currentTarget; b.disabled = true; problem.textContent = ""; out.replaceChildren(h("p", {class: "row", role: "status"}, statusIcon("running", 18), "Trying…"));
        try { out.replaceChildren(h("section", {class: "panel"}, h("h2", null, "Result of the test"), stepList((await api(id ? `/api/connections/${id}/test` : "/api/connections/try/" + kind, {body: form.read()})).steps))); } catch (e) { out.replaceChildren(h("p", {class: "error", role: "alert"}, e.message)); }
        b.disabled = false;
      });
      const back = async text => { state.me = await api("/api/session"); preferences.apply(); await overview(text); say(text); }, act = async (job, text) => { problem.textContent = done.textContent = ""; save.disabled = true; try { await job(); await back(text); } catch (e) { problem.textContent = e.message; } save.disabled = false; };
      const f = h("form", {class: "stack", novalidate: true}, form.groups, h("div", {class: "savebar"}, save, test, id && d.on && button("Synchronize Now", "again", async () => { problem.textContent = ""; try { await api(`/api/connections/${id}/now`, {body: {}}); done.textContent = "Asked for new data"; } catch (e) { problem.textContent = e.message; } }), id && confirmButton("Delete this connection", "Delete it with its history?", () => act(() => api("/api/connections/" + id, {method: "DELETE"}), "Deleted")), button("Back", "back", () => overview()), done, problem));
      f.addEventListener("submit", ev => { ev.preventDefault(); act(() => api("/api/connections/" + (id || "new/" + kind), {body: form.read()}), id ? "Saved" : "Added. The first values appear within a minute."); });
      body.replaceChildren(h("section", {class: "panel"}, h("h2", null, id ? d.title : `Add ${one}`), id ? stateLine(d, d.now) : h("p", {class: "dim"}, "Nothing is changed there."), d.ends && d.ends.length > 1 ? h("ul", {class: "plainlist"}, d.ends.map(e => h("li", {class: "row nowrap start"}, statusIcon(e.error ? "problem" : e.tried ? "healthy" : "untested", 18), h("span", null, h("code", null, e.url), " ", e.used ? "In use" : e.error || (e.tried ? "It answers" : "In reserve"))))) : ""), ...[!id && guide(kind, true)].filter(Boolean), f, out);
      scrollTo(0, 0);
    } catch (e) { error.textContent = e.message; }
  }
  box.replaceChildren(error, body); await overview();
}
extend("pve", box => several(box, "pve"));
extend("pbs", box => several(box, "pbs"));

/** Settings > Virtualization: the limits of the early warnings, and how long values are kept. */
export async function virtualSettings(box) {
  box.append(await settingsForm(["virtual"]), h("section", {class: "panel"}, h("h2", null, "Set elsewhere"), h("ul", {class: "plainlist"}, h("li", null, h("a", {href: "#/settings/connections?show=pve"}, "Clusters"), ", ", h("a", {href: "#/settings/connections?show=pbs"}, "backup servers"), " and whether they open incidents"), h("li", null, h("a", {href: "#/virtual/protection"}, "Policies of the backups"), ": how old a backup may be"))));
}
