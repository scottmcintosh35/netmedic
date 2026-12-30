// Settings: the connection to Cisco Meraki with its guide, and the limits of the warnings.
import {h} from "/api.js";
import {extend} from "/connections.js";
import {settingsForm} from "/settings.js";
import {abilitySummary} from "/merakisync.js";

const GUIDE = ["Sign in to the Meraki dashboard at dashboard.meraki.com as an administrator of the organization.", "Open Organization > Configure > Administrators and add an administrator only for NetMedic, with an e-mail address that somebody reads. Organization access: Read-only, for the whole organization and not only for single networks. A key can do exactly what its administrator can do, so this one can change nothing.",
  "Sign out, open the invitation that was sent to that address, and sign in as the new administrator. Turn on the second step there if your company asks for it. An administrator who signs in with single sign-on (SAML) cannot make a key.", "Open Organization > Configure > API & Webhooks, choose the tab \"API keys and access\", and choose Generate API Key. If the page says that the API is turned off for the organization, turn it on there.",
  "Copy the key now. Meraki shows it only once. If it is lost, make a new one and revoke the old one.", "Paste it below, choose Test Connection, and look at what the key may read. Then choose the organizations and networks, if you do not want all of them, and save."];
extend("meraki", async () => ({
  before: d => [h("details", {class: "panel", open: !d.on}, h("summary", null, "How to make a key that can only read, step by step"), h("ol", null, GUIDE.map(x => h("li", null, x))), h("p", {class: "dim"}, "The key is stored encrypted, is never shown again, and is not part of exports, reports or messages. NetMedic only sends questions (GET) and has no function that changes something at Cisco Meraki. Never send the key by e-mail or chat.")),
    d.on && h("p", null, h("a", {href: "#/meraki"}, "Open Cisco Meraki"), " · ", h("a", {href: "#/meraki/review"}, "Devices to check"), " · ", h("a", {href: "#/settings/meraki"}, "Limits of the warnings"), " · ", h("a", {href: "#/settings/connections"}, "Integration Health Center"))].filter(Boolean),
  below: d => d.on ? abilitySummary() : [],
}));
export async function merakiSettings(box) {
  box.append(await settingsForm(["meraki"]), h("section", {class: "panel"}, h("h2", null, "Set elsewhere"), h("ul", {class: "plainlist"}, h("li", null, h("a", {href: "#/settings/connections?show=meraki"}, "The connection"), ": the API key, the networks, how often it is read, and whether devices, uplinks and VPNs open incidents"), h("li", null, h("a", {href: "#/settings/alerts"}, "Alerts"), ": who is told about an incident"))));
}
