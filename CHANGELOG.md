# Changelog

## 1.4.0

NetMedic can now watch the network by itself, remember what happened, and tell you. All of it is optional: until an administrator
turns monitoring on, nothing is tested in the background and nothing is recorded.

### Added

* **Monitoring** of the router, the internet, name lookup and the saved services, every 30 seconds to 15 minutes. The history is
  kept in a small SQLite file and survives restarts and updates.
* **A page for everybody** that says in one sentence whether the network works, with uptime, number and length of the interruptions, and a
  **timeline** that shows when each problem began and ended. Periods: 1 hour, 24 hours, 7, 30 and 90 days.
* **Graphs** of delay, packet loss, jitter, DNS response time and availability, each with a table of its values.
* **Known good baselines**: save how the network looks while it works. **What Changed?** compares it with the network of now, and explains
  every difference in plain English, the most important first. In a terminal: `netmedic diff --explain`.
* **Messages** by email or webhook (Slack, Mattermost, Google Chat, Discord, Teams, ntfy, or JSON with a signature) when something fails and when
  it works again. One cause makes one message; unstable connections are held back; **maintenance windows** keep planned work quiet.
* **Weekly and monthly health reports**, in the browser, as a file, or by email.
* **Settings** for all of it: what is watched, when something counts as down, how long the history is kept, and how large it may become.
* `netmedic history` prints uptime, interruptions and reports in a terminal.
* Tests in a real browser: every page at five widths, in both modes, light and dark.

### Corrected

* A router that was just switched off is no longer mistaken for one that only ignores ping. The system's address table still lists it
  for up to a minute, so `doctor`, the guided tests and `monitor` now ask for the router itself.
* A printer that does not answer is recognized in about 3 seconds instead of 12, because its ports are tested at the same time.
* On the home page nothing moves any more just when you are about to press something.

## 1.3.0

A new browser interface for people who are not network engineers, and more careful diagnoses. The command line keeps
every command, option and exit code. See [Upgrading](docs/administrator-guide.md#upgrading).

### Added

* **Simple mode**, the start for new visitors: choose a problem, watch the test, read the answer. **Advanced mode** keeps
  every tool. Both are one click apart, and the browser remembers the choice.
* **Ten guided tests** for common problems, and one more card that prepares a report for IT. In a terminal: `netmedic solve`.
* **Results in plain English**: what is wrong, what it means, what you can do, when to contact IT. Technical details stay one click away.
* **Live progress** with real steps, elapsed time and Cancel. A test goes on when the page is closed.
* **A diagram** of the way to the destination, with the failing part marked.
* **Health score** from 0 to 100. Every deduction is explained, and the thresholds can be changed.
* **Saved services** that people test by name, without seeing the address.
* **Reports** for the reader or for a technician: copy, text, JSON, web page, print or PDF, with a preview and private details hidden.
* **Accounts** with three levels: standard user, technician, administrator. The server checks every request.
* **Settings** in the browser: DNS policy, offline mode, thresholds, privacy, how long runs are kept.
* **Help** with search, a glossary of network words, and explanations next to them. It works without the internet.
* Runs are kept across a restart.
* `--json` has new keys: `status`, `status_text`, `confidence`, `headline`, `findings` with stable codes, and more. The old keys are unchanged.

### Corrected

* `check` tests the page that you entered. It used to drop the path and the query and test the start page.
* Status codes are judged in one place for `check`, `monitor`, `doctor` and the guided tests. A missing page or a refused one is no longer "OK";
  a page that asks you to sign in is.
* Warnings are visible in the browser as "Attention Needed". They used to look like a success, because the exit code is 0.
* A name that exists but has no address is no longer a working DNS answer.
* A failed `check` no longer asks 1.1.1.1 by itself. Internal names stay inside unless a technician asks for a comparison.
* Every address of a destination is tested. One dead address behind a working one is now found.
* The home page follows changes of gateway, DNS servers and interfaces without a reload, and keeps the interface you picked.
* A test that could not finish is "Incomplete" and says what is missing. It is no longer shown as healthy.
* Passwords, tokens and sensitive parts of web addresses are removed before a run is shown, stored, logged or reported.
* `monitor` no longer reports an interruption when the router merely ignores ping.

### Changed

* `check URL` ends with exit code 1 when that page is missing (404 or 410) or the server reports an error (5xx).
* `check` accepts a web address with a path, and shows it without its secrets.

## 1.2.0

* Descriptions, examples and a sample result for every tool; favorites.

## 1.1.0

The first published version: the command line toolkit, the browser interface, the container image and the Portainer stack.
