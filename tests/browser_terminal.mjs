// The Live Terminal in a real browser, over plain HTTP as many people use NetMedic at home: guided diagnostics, tabs, panes, notes.
// With real SSH sessions it is tested by test_ssh.py, without a browser.
export const PAGES = ["terminal", "terminal/1", "terminal/connections", "terminal/logins", "terminal/sessions", "terminal/setup"];

export default ({open, post, must, has, sleep}) => {
  const VISIBLE = '$$(".tw-view:not([hidden]) .tw-pane")';
  const ready = p => p.until(`${VISIBLE}.length && ${VISIBLE}.every(x => x.querySelector(".xterm-rows") || x.querySelector(".tw-offer, h2"))`, "the terminal");
  const run = async (p, name) => { await p.click(".tw-view:not([hidden]) [data-tool]", name); await p.until('$(".tw-view:not([hidden]) .tw-card")', "what the result means", 30); };
  const first = p => p.js('return (await (await fetch("/api/devices")).json()).devices.find(d => d.state === "known").id');
  const again = async (p, settings) => { await post(p, "/api/settings", settings); await p.js("window.before = true"); await p.cmd("Page.reload"); await p.until('!window.before && $("#shell") && !$("#shell").hidden', "the page"); };
  const warned = p => p.js('const e = new Event("beforeunload", {cancelable: true}); dispatchEvent(e); return e.defaultPrevented');

  return {
    async "terminal: off until an administrator turns it on, and then without SSH over HTTP"() {
      const p = await open(); await again(p, {terminal: false});
      await p.go("terminal"); await p.until('$("#main").innerText.includes("Live Terminal is off")', "that it is off");
      const id = await first(p); await p.go("devices/" + id); await p.until('$(".quick")', "the device");
      must(!/Terminal/.test(await p.text(".quick")), "a way to the terminal although it is off"); has(await p.text(".quick"), "Ping", "Traceroute", "Diagnostics", "Monitoring");
      await again(p, {terminal: true, terminal_ssh: true});
      await p.go("devices/" + id); await p.until('$(".quick a[href*=terminal]")', "the button"); has(await p.text(".quick"), "Terminal", "Ping", "Traceroute");
      await p.go("terminal/connections"); await p.until('$(".tw-hint")', "why SSH does not work"); has(await p.text(), "SSH needs HTTPS");
      await p.go("terminal/" + id); await ready(p); await p.until('$(".tw-facts")', "the device at the side");
      has(await p.text(".tw-side"), "IP address", "MAC address", "Manufacturer", "Model", "Assigned to", "Location", "Monitoring", "Troubleshooting notes", "Recent diagnostics");
      return p;
    },
    async "terminal: a check with its colors, what it means, and the files"() {
      const p = await open({script: 'window.saved = []; URL.createObjectURL = b => { b.arrayBuffer().then(x => saved.push([b.type, new TextDecoder("latin1").decode(x)])); return "about:blank#x"; }; HTMLAnchorElement.prototype.click = function () {}; window.blocked = 0; document.addEventListener("securitypolicyviolation", () => { blocked++; });'});
      await again(p, {terminal: true}); await p.go("terminal"); await ready(p); await run(p, "Ping");
      has(await p.text(".tw-card"), "pings answered", "What to do next"); await p.until('$(".xterm-rows .xterm-fg-2")', "something green");
      await p.click(".tw-pane .tw-line button", "TXT"); await p.click(".tw-pane .tw-line button", "PDF"); await p.until("saved.length === 2", "both files");
      const [txt, pdf] = await p.js("return saved");
      has(txt[1], "Ping", "pings answered"); must(!txt[1].includes("\x1b"), "codes of the terminal in the text");
      must(pdf[0] === "application/pdf" && pdf[1].startsWith("%PDF-1.4") && pdf[1].trimEnd().endsWith("%%EOF"), "not a PDF"); has(pdf[1], "Guided diagnostics: NetMedic server");
      // Real colors and strange text, straight into a terminal: the security policy must have nothing to stop, and nothing in the output becomes a part of the page.
      const found = await p.js(`const v = await import("/termview.js"), box = document.createElement("div"); box.className = "tw-screen"; $("#main").append(box); box.style.height = "200px";
        const t = await v.terminal(box, {label: "x", typed: () => {}}); t.term.write("\\x1b[38;2;1;200;3mgreen\\x1b[0m \\x1b[44mblue\\x1b[0m <img src=x onerror=alert(1)> \\x1b]0;title\\x07 end"); await wait(500);
        const s = [...box.querySelectorAll(".xterm-rows span")].find(e => e.textContent.includes("green")), out = [s && getComputedStyle(s).color, !!box.querySelector("img"), box.textContent.includes("<img src=x")]; t.end(); box.remove(); return [...out, blocked];`);
      must(/^rgb\(/.test(found[0]) && found[0] !== "rgb(223, 229, 238)", "the color is missing: " + found); must(!found[1] && found[2], "output became a part of the page"); must(found[3] === 0, found[3] + " times something was blocked");
      return p;
    },
    async "terminal: stop, tabs and halves, and all of it is there again after a reload"() {
      const p = await open(); await again(p, {terminal: true}); await p.go("terminal"); await ready(p);
      await p.js('const d = $(".tw-options"); d.open = true; const e = $("[data-option=ping-count]"); e.value = 100; e.dispatchEvent(new Event("change", {bubbles: true}))');
      await p.click("[data-tool=ping]"); await p.until('$(".tw-state").innerText.includes("runs")', "that it runs");
      await p.click(".tw-line button", "Stop"); await p.until('$(".tw-card") && $(".tw-card").innerText.includes("Stopped")', "that it was stopped");
      await p.click('[aria-label="Split: next to it"]'); await p.until('$(".tw-choose button.primary")', "the choice"); await p.click(".tw-choose button.primary"); await p.until(`${VISIBLE}.length === 2 && $$(".xterm-rows").length === 2`, "two halves");
      const width = () => p.js(`return ${VISIBLE}[0].getBoundingClientRect().width`), before = await width();
      await p.js('const d = $(".tw-view:not([hidden]) .tw-divider"); d.focus(); for (let i = 0; i < 5; i++) d.dispatchEvent(new KeyboardEvent("keydown", {key: "ArrowLeft", bubbles: true}))'); await sleep(300);
      must(await width() < before - 20, "the border does not move");
      await p.js('$(".tw-on .tw-name").dispatchEvent(new MouseEvent("dblclick", {bubbles: true}))'); await p.until('$(".tw-rename")', "the field for the name");
      await p.js('const e = $(".tw-rename"); e.value = "Router room"; e.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", bubbles: true}))'); has(await p.text(".tw-tabs"), "Router room");
      await p.click('[aria-label="New tab"]'); await p.until('$$(".tw-tab").length === 2', "the second tab"); await sleep(500);
      await p.js("window.before = true"); await p.cmd("Page.reload"); await p.until('!window.before && ($(".tw-tabs") && $(".tw-tabs").innerText.includes("Router room"))', "the tabs after the reload");
      await p.click(".tw-name", "Router room"); await p.until('$$(".tw-view:not([hidden]) .xterm-rows").length === 2', "the halves after the reload");
      return p;
    },
    async "terminal: a note is not lost before it is saved, and nothing stays after signing out"() {
      const p = await open(); await again(p, {terminal: true}); const id = await first(p); await p.go("terminal/" + id); await p.until('$("#tw-note")', "the notes");
      await p.fill("#tw-note", "Half of a thought"); await p.go("devices"); await sleep(300); await p.go("terminal/" + id); await p.until('$("#tw-note") && $("#tw-note").value === "Half of a thought"', "the note after another page");
      must(await warned(p), "no warning before leaving");
      await p.click(".tw-side button", "Save note"); await p.until('$("#tw-note").value === "" && $(".tw-side").innerText.includes("Half of a thought")', "the saved note"); must(!await warned(p), "a warning without a reason");
      await p.click("#account-button"); await p.click("#logout"); await p.until('!$("#login").hidden', "the sign-in page"); must(await p.js('return !$(".tw-bench")'), "the workspace is still there");
      return p;
    },
    async "terminal: the page SSH setup explains HTTPS over HTTP, also while the terminal is off"() {
      const p = await open(); await again(p, {terminal: false, terminal_ssh: false});
      await p.go("terminal/setup"); await p.until('$$(".tw-check").length >= 6', "the checks"); has(await p.text(), "are missing for SSH", "Why does SSH need HTTPS?");
      await again(p, {terminal: true, terminal_ssh: true}); await p.go("terminal/connections"); await p.until('$(".tw-hint a")', "the way to the page"); await p.click(".tw-hint a", "Set up HTTPS"); await p.until('location.hash === "#/terminal/setup" && $$(".tw-check").length >= 7', "the checks");
      has(await p.text(), "It arrives at once.", "This page is not encrypted");
      await p.fill("#tr-name", "https://wrong/"); await p.click("#main form button.primary"); await p.until('$$("#main form .error").some(e => e.textContent.includes("without https://"))', "what is wrong with the name");
      await p.fill("#tr-name", "netmedic.example.com"); await p.click("#main form button.primary"); await p.until('$$(".tw-steps > li").length === 5', "the steps"); has(await p.text(".tw-steps"), "caddy:2", "--from https://netmedic.example.com", "Trust the proxy");
      return p;
    },
    async "terminal: a preset of one's own"() {
      const p = await open(); await again(p, {terminal: true}); await p.go("terminal"); await ready(p);
      await p.click(".tw-line button", "New preset"); await p.fill("[id^=tw-preset]", "Morning look"); await p.click("[id^=tw-p-storage]"); await p.click(".tw-form button.primary"); await p.until('$$(".tw-line option").some(o => o.textContent === "Morning look")', "the preset");
      await p.click(".tw-line button", "Run preset"); await p.until('$(".tw-card") && $(".tw-card").innerText.includes("storage is free")', "its result");
      return p;
    },
  };
};
