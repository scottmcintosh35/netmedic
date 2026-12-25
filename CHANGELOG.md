# Changelog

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
