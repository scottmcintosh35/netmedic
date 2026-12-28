// What SSH needs, and how to get HTTPS in front of NetMedic. Works over plain HTTP: it explains, and opens nothing.
import {api, button, check, copy, errorLine, h, input, linkButton, loading, redraw, say} from "/api.js";
import {icon} from "/icons.js";
import {small} from "/termpanes.js";
import {save} from "/termview.js";

const ask = (action, more = {}) => api("/api/terminal", {body: {action, scheme: location.protocol.replace(":", ""), ...more}});
const LEVEL = {ok: "healthy", warn: "attention", bad: "problem"}, WORDS = {ok: "Ready", warn: "Look at this", bad: "Missing"};

/** Does the output arrive at once? A proxy that collects it would leave the terminal empty. */
async function flows() {
  const stop = new AbortController(), late = setTimeout(() => stop.abort(), 5000);
  try {
    const r = await fetch(`/api/terminal/stream?page=${[...crypto.getRandomValues(new Uint8Array(16))].map(x => x.toString(16).padStart(2, "0")).join("")}`, {signal: stop.signal});
    if (!r.ok) return null;
    await r.body.getReader().read();
    return {level: "ok", title: "Live output", text: "It arrives at once."};
  } catch { return {level: "bad", title: "Live output", text: "Nothing arrived within 5 seconds. A proxy between the browser and NetMedic collects the answers. For nginx: proxy_buffering off;"}; } finally { clearTimeout(late); stop.abort(); }
}

export function readyPage(main, tabs) {
  const error = errorLine(), result = h("section", {class: "panel stack", "aria-label": "Result"}, loading("Looking…")), guide = h("div", {class: "stack"}), failed = e => { if (e.status !== 401) error.textContent = e.message; };
  main.append(h("div", {class: "pagehead"}, h("h1", null, "SSH setup"), h("p", {class: "lead"}, "What is ready for SSH, what is missing, and how to turn on HTTPS.")), tabs, error, result, guide);

  function line(x) {
    const trust = x.trust && button("Trust this proxy", "healthy", async ev => {
      const b = ev.currentTarget; b.disabled = true; error.textContent = "";
      try { const now = (await api("/api/access")).rules.proxies; await api("/api/access/rules", {body: {proxies: [...now, x.trust]}}); say("Trusted. Sign in again."); location.reload(); } catch (e) { b.disabled = false; failed(e); }
    }, {class: "tw-small primary"});
    return h("li", {class: "tw-check"}, icon(LEVEL[x.level], 22), h("span", null, h("b", null, x.title), h("span", {class: "dim small"}, " · " + WORDS[x.level]), h("br"), x.text), trust || (x.settings && linkButton("Settings", "settings", "#/settings/server", {class: "button tw-small"})) || null);
  }
  async function look() {
    error.textContent = "";
    const d = await ask("ready"), live = d.checks.find(c => c.title === "Live Terminal").level === "ok" ? await flows() : null, all = [...d.checks, live].filter(Boolean), missing = all.filter(x => x.level === "bad").length;
    redraw(result, h("div", {class: "row spread"}, h("h2", {role: "status"}, missing ? missing === 1 ? "One thing is missing for SSH" : `${missing} things are missing for SSH` : "SSH is ready"), small("Look again", "again", () => look().catch(failed))),
      h("ul", {class: "plainlist"}, all.map(line)), !missing && h("div", {class: "row"}, linkButton("Go to the connections", "lock", "#/terminal/connections", {class: "button primary"})));
    if (!guide.firstChild) draw(d);
  }
  function text(title, words, file, note) {
    return h("div", {class: "stack tight"}, h("div", {class: "row spread"}, h("b", null, title), h("span", {class: "row"}, small("Copy", "copy", ev => copy(words, ev.currentTarget)), file && small("Download", "download", () => save(file, words, "text/plain;charset=utf-8")))), note && h("p", {class: "small dim"}, note), h("pre", {class: "tw-code", tabIndex: 0}, words));
  }
  function draw(d) {
    const [name, fName] = input("tr-name", "Name or address of the server", /^[\d.a-z-]+$/i.test(location.hostname) && location.hostname !== "localhost" ? location.hostname : "", "As people enter it in the browser. A name is better than an address.", {required: true, autocapitalize: "off", placeholder: "netmedic.example.com"});
    const [port, fPort] = input("tr-port", "Port for HTTPS", 443, "443 is usual. Choose 8443 if another program on this server uses 443.", {type: "number", min: 1, max: 65535, required: true}), [open, fOpen] = check("tr-public", "The server can be reached from the internet under this name", false);
    const wrong = errorLine(), steps = h("div");
    const form = h("form", {class: "stack", onsubmit: async ev => {
      ev.preventDefault(); wrong.textContent = "";
      try { show(await ask("https", {name: name.value.trim(), port: Number(port.value), public: open.checked})); } catch (e) { steps.replaceChildren(); wrong.textContent = e.message; }
    }}, h("div", {class: "fields"}, fName, fPort, fOpen), h("p", {class: "small dim"}, "Leave the last box empty for a server in your own network. Then Caddy makes the certificate itself."), wrong, h("div", {class: "row"}, h("button", {class: "primary"}, "Show the steps")));
    function show(f) {
      const step = (title, ...more) => h("li", null, h("h3", null, title), h("div", {class: "stack tight"}, ...more));
      redraw(steps, h("ol", {class: "tw-steps"},
        !f.volumes ? step("Start Caddy as a stack of its own", h("p", null, "In Portainer, choose Stacks and Add stack. Enter the name netmedic-https, choose Web editor, and paste this:"), text("Stack", f.stack, "compose.https.yaml"), h("p", null, "Then choose Deploy the stack. The stack of NetMedic is not touched. To undo this step, delete the new stack.")) : step("Add Caddy to the stack", h("p", null, "In Portainer, open the stack of NetMedic and choose Editor. Add this at the end of the part “services:”, with the same indentation as “netmedic:”."), text("Service", f.stack), h("p", null, "Add this line at the end of the part “volumes:”, next to “data:”."), text("Volume", f.volumes), h("p", null, "Then choose Update the stack. NetMedic and its data stay as they are.")),
        step("Open the new address", h("p", null, "Open ", h("a", {href: f.address, target: "_blank", rel: "noopener noreferrer"}, f.address), " and sign in."), f.root && h("p", null, "The browser warns once, because it does not know this certificate yet. In your own network you can continue. Step 4 removes the warning.")),
        step("Trust the proxy", h("p", null, "On the new address, come back to this page. It finds the proxy and offers a button to trust it. After that, SSH is unlocked for this address.")),
        f.root && step("Remove the warning (recommended)", text("On the server", f.root + "\n"), h("p", null, "Copy the file netmedic-root.crt to the computers of the administrators. On Windows, open it, choose Install Certificate, Local Machine, and the store “Trusted Root Certification Authorities”. Then restart the browser.")),
        step("Close the way without encryption", h("p", null, "Only when HTTPS works for everybody: set NETMEDIC_BIND to 127.0.0.1 in the stack and update it. The old http address then no longer works from other computers.", d.own_network && " In a Docker network of its own, remove the line “ports:” of NetMedic instead."))),
      h("details", null, h("summary", null, "I have Caddy already"), text("Caddyfile", f.caddyfile, "Caddyfile", "The same as a file. Everything that nginx or another proxy needs is in the administrator guide.")));
    }
    redraw(guide, !d.secure && h("section", {class: "panel stack"}, h("h2", null, "Why does SSH need HTTPS?"), h("p", null, "In an SSH session you type passwords and commands that change a device. Over HTTP, everybody in between could read them, or take over the session. So NetMedic never opens SSH without encryption, and there is no setting for it. Guided diagnostics only read and work without it.")),
      h("details", {class: "panel", open: !d.secure}, h("summary", null, h("b", null, "Turn on HTTPS with Caddy")), h("div", {class: "stack"}, h("p", null, "Caddy is a free program that adds the encryption. It runs as a second container next to NetMedic. NetMedic itself stays as it is, and the old address goes on until you close it."), form, steps)));
  }
  look().catch(e => { result.replaceChildren(); failed(e); });
}
