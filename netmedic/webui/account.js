// What everybody can do with their own account: a new password, the second step, and a look at their own sessions.
import {api, button, copy, errorLine, h, input, say, state} from "/api.js";
import {sessionTable} from "/access.js";
import {qrPicture} from "/qr.js";

/** A form for a new password. done: what happens afterwards. */
export function passwordForm(done, first) {
  const bad = errorLine(), save = h("button", {class: "primary"}, "Change the password"), [old, fOld] = input("p-old", "Present password", "", "", {type: "password", autocomplete: "current-password", required: true}), [fresh, fFresh] = input("p-new", "New password", "", `At least ${state.me.password_min} characters. A few words in a row are easy to remember and hard to guess.`, {type: "password", autocomplete: "new-password", required: true}), [again, fAgain] = input("p-again", "New password once more", "", "", {type: "password", autocomplete: "new-password", required: true});
  const form = h("form", {class: "stack", novalidate: true}, h("input", {type: "text", autocomplete: "username", value: state.me.name, hidden: true}), h("div", {class: "fields"}, fOld, fFresh, fAgain), !first && h("p", {class: "dim small"}, "Your other sessions end."), bad, h("div", {class: "row"}, save));
  form.addEventListener("submit", async ev => {
    ev.preventDefault(); bad.textContent = "";
    if (fresh.value !== again.value) { bad.textContent = "The new password is not the same in both fields."; again.focus(); return; }
    save.disabled = true;
    try { await api("/api/me/password", {body: {old: old.value, new: fresh.value}}); form.reset(); say("The password was changed"); done(); } catch (e) { bad.textContent = e.message; }
    save.disabled = false;
  });
  return form;
}

/** Connect an authenticator app, step by step. first: the password was just entered, so it is not asked for again. */
export function connectApp(box, done, first) {
  const bad = errorLine();
  if (first) begin(); else {
    const [password, fPassword] = input("s-password", "Your password", "", "To be sure that it is you.", {type: "password", autocomplete: "current-password"}), next = h("button", {class: "primary"}, "Continue");
    box.replaceChildren(h("form", {class: "stack", novalidate: true, onsubmit: ev => { ev.preventDefault(); begin(password.value); }}, fPassword, bad, h("div", {class: "row"}, next, button("Cancel", null, done)))); password.focus();
  }
  async function begin(password) {
    let d;
    try { d = await api("/api/me/second/begin", {body: password === undefined ? {} : {password}}); } catch (e) { bad.textContent = e.message; if (first) box.replaceChildren(bad); return; }
    const wrong = errorLine(), [code, fCode] = input("s-code", "The number that the app shows", "", "", {inputMode: "numeric", autocomplete: "one-time-code", maxLength: 9, class: "onetime"}), text = d.secret.match(/.{1,4}/g).join(" "), b = button("Copy the key", "copy", () => copy(d.secret, b)), save = h("button", {class: "primary"}, "Turn it on");
    const form = h("form", {class: "stack", novalidate: true}, h("ol", {class: "howto"}, h("li", null, "Open an authenticator app on your phone, such as Microsoft Authenticator, Google Authenticator or Aegis, and choose to add an account."),
      h("li", null, "Scan this picture with it.", h("div", {class: "qrbox"}, qrPicture(d.address, "QR code for the authenticator app"), h("details", null, h("summary", null, "I cannot scan it"), h("p", null, "Enter this key in the app instead. The kind is \"time based\"."), h("p", {class: "mono key"}, text), b))), h("li", null, "Enter the number that it shows now.", fCode)), wrong, h("div", {class: "row"}, save, !first && button("Cancel", null, done)));
    form.addEventListener("submit", async ev => {
      ev.preventDefault(); save.disabled = true; wrong.textContent = "";
      try { showCodes(box, (await api("/api/me/second/confirm", {body: {code: code.value}})).codes, done); } catch (e) { wrong.textContent = e.message; code.select(); save.disabled = false; }
    });
    box.replaceChildren(form); code.focus({preventScroll: true});
  }
}
/** The recovery codes are shown once. */
function showCodes(box, codes, done) {
  const b = button("Copy", "copy", () => copy(codes.join("\n"), b)), file = h("a", {class: "button", download: "netmedic-recovery-codes.txt", href: "data:text/plain;charset=utf-8," + encodeURIComponent(`Recovery codes of NetMedic for ${state.me.name}. Each works once.\n\n${codes.join("\n")}\n`)}, "Save as a file"), kept = h("button", {type: "button", class: "primary", onclick: done}, "I have kept them");
  box.replaceChildren(h("h3", {tabIndex: -1}, "Your recovery codes"), h("p", null, "If your phone is lost, each of these codes lets you in once. Keep them where you find them without the phone, for example in a password manager. They are not shown again."), h("ul", {class: "codes mono"}, codes.map(c => h("li", null, c))), h("div", {class: "row"}, b, file, kept));
  box.querySelector("h3").focus(); say("The second step is on");
}

/** The part of the settings page about the own account. */
export async function accountPanels(box) {
  const me = state.me, own = me.how === "own", panel = (title, ...kids) => { const p = h("section", {class: "panel"}, h("h2", null, title), ...kids); box.append(p); return p; };
  const from = {main: "The main password", own: "An account of NetMedic", directory: "Your account of the directory", sso: "Single sign-on"}[me.how];
  panel("Your account", h("dl", {class: "kv"}, h("dt", null, "Signed in as"), h("dd", null, me.label ? `${me.label} (${me.name})` : me.name), from && h("dt", null, "With"), from && h("dd", null, from), h("dt", null, "Role"), h("dd", null, me.role_text)),
    me.how === "main" ? h("p", {class: "dim"}, "The main password is set where NetMedic is started, not here.") : !own ? h("p", {class: "dim"}, "Your password and your groups are managed where your account is, not in NetMedic.") : null);
  if (own) {
    const word = panel("Password"), open = button("Change the password", null, () => { word.lastChild.remove(); const f = passwordForm(() => { f.replaceWith(h("p", {class: "saved", role: "status"}, "Changed. Your other sessions have ended.")); }); word.append(f); f.querySelector("input:not([hidden])").focus(); });
    word.append(h("div", null, open));
    const second = h("div", {class: "stack"}); panel("Second step", h("p", null, "After the password, NetMedic asks for a number from an app on your phone. A stolen password is then not enough."), second);
    await drawSecond(second);
  }
  const error = errorLine(), list = h("div"), sessions = panel("Your sessions", error, list), load = async () => {
    try { list.replaceChildren(sessionTable(await api("/api/me/sessions"), async x => { try { await api("/api/me/sessions/" + x.id, {method: "DELETE"}); say("Ended"); } catch (e) { error.textContent = e.message; } load(); })); } catch (e) { error.textContent = e.message; }
  };
  sessions.querySelector("h2").after(h("p", {class: "dim"}, "Where you are signed in. End what you do not know, and then change your password."));
  await load();
}
async function drawSecond(box) {
  const error = errorLine();
  let d;
  try { d = await api("/api/me/second"); } catch (e) { box.replaceChildren(h("p", {class: "error"}, e.message)); return; }
  const back = () => drawSecond(box);
  if (!d.on) { box.replaceChildren(h("p", null, h("span", {class: "badge"}, "Off")), h("div", null, button("Set it up", null, () => connectApp(box, back), {class: "primary"}))); return; }
  /** Something that needs the password once more. */
  const ask = (text, path, then) => {
    const [password, fPassword] = input("s-password", "Your password", "", "", {type: "password", autocomplete: "current-password"}), go = h("button", {class: "primary"}, text), form = h("form", {class: "stack", novalidate: true}, fPassword, error, h("div", {class: "row"}, go, button("Cancel", null, back)));
    form.addEventListener("submit", async ev => { ev.preventDefault(); go.disabled = true; error.textContent = ""; try { then(await api(path, {body: {password: password.value}})); } catch (e) { error.textContent = e.message; go.disabled = false; } });
    box.replaceChildren(form); password.focus();
  };
  box.replaceChildren(h("p", {class: "row"}, h("span", {class: "badge healthy"}, "On"), h("span", {class: d.codes < 3 ? "stale" : "dim"}, d.codes === 1 ? "1 recovery code left" : `${d.codes} recovery codes left`)), h("div", {class: "row"}, button("Make new recovery codes", null, () => ask("Make new codes", "/api/me/second/codes", x => showCodes(box, x.codes, back))),
    d.needed ? h("span", {class: "dim"}, "Your administrator demands a second step, so it cannot be turned off.") : button("Turn it off", null, () => ask("Turn it off", "/api/me/second/off", back))));
}

/** What has to be done before anything else: a new password, or the second step. */
export function mustPage(box, again) {
  const inner = h("div", {class: "stack"}), password = state.me.must === "password";
  box.replaceChildren(h("div", {class: "brand"}, h("img", {src: "/icon.svg", alt: "", width: 40, height: 40}), h("h1", null, password ? "Choose your own password" : "Set up the second step")),
    h("p", null, password ? "Your administrator gave you a password for the beginning. Choose one that only you know." : "Your administrator has decided that a password alone is not enough here. You need an authenticator app on your phone; it takes about a minute."), inner);
  if (password) inner.append(passwordForm(again, true)); else connectApp(inner, again, true);
}
