"""How NetMedic asks the Dashboard API of Cisco Meraki.

ask() is the only way to the other side, and it can send nothing but GET. The API allows ten requests a second for each
organization, and all programs of a company share them. So NetMedic keeps a distance between its requests, and when the
API asks to wait, everything waits as long as it says.
"""
import re
import threading
import time
from urllib.parse import urlencode, urljoin, urlsplit

from .connections import LOCAL, Refused, host_of, patience, request, without
from .core import UserError

BASE = "https://api.meraki.com/api/v1"
# The regions that Cisco names in its documentation. The key goes nowhere else, also when the API sends us on.
HOMES = ("meraki.com", "meraki.ca", "meraki.cn", "meraki.in", "gov-meraki.com")
TRIES, PAUSES, LONGEST = 5, (1, 2, 4, 8, 16), 60           # tries for one request; seconds between them without Retry-After; the longest wait within a round
PAGES = 500                                                # pages of one list: a guard against an answer that never ends


def at_home(url):
    """Does this address belong to Cisco Meraki, over https? For tests also to this computer."""
    host, scheme = host_of(url).lower().rstrip("."), urlsplit(url).scheme.lower()
    return host in LOCAL or scheme == "https" and any(host == h or host.endswith("." + h) for h in HOMES)


def next_page(headers):
    """The address of the next page out of the header Link, or None."""
    for part in (headers.get("Link") or "").split(","):
        m = re.match(r"^\s*<([^>]+)>\s*;(.*)$", part)
        if m and re.search(r'\brel\s*=\s*"?next"?\b', m.group(2)):
            return m.group(1)
    return None


class Budget:
    """The distance between requests, for all threads together, and what the requests came to."""

    def __init__(self):
        self.lock, self.free, self.rate = threading.Lock(), 0.0, 4
        self.count, self.codes, self.waited, self.limited = 0, {}, 0.0, 0

    def turn(self):
        """Wait until the next request may go."""
        with self.lock:
            now = time.monotonic()
            at = max(now, self.free)
            self.free = at + 1.0 / self.rate
        if at > now:
            time.sleep(at - now)

    def ahead(self):
        """Seconds until the next request may go."""
        with self.lock:
            return max(0.0, self.free - time.monotonic())

    def hold(self, seconds):
        """Nobody asks anything for so long."""
        with self.lock:
            self.free = max(self.free, time.monotonic() + seconds)
            self.waited += seconds

    def note(self, status):
        with self.lock:
            self.count += 1
            self.codes[str(status)] = self.codes.get(str(status), 0) + 1
            self.limited += status == 429

    def take(self):
        """What came together since the last time: {"asked", "codes", "waited", "limited"}."""
        with self.lock:
            out = {"asked": self.count, "codes": self.codes, "waited": round(self.waited, 1), "limited": self.limited}
            self.count, self.codes, self.waited, self.limited = 0, {}, 0.0, 0
        return out


class Api:
    """One key at one address."""

    def __init__(self, s, budget=None, longest=LONGEST):
        """s: the settings with "url", "key", "ca" and "rate". longest: so many seconds it waits when it is told to; somebody who looks at a page does not wait long."""
        self.longest = longest
        self.base, self.key, self.ca, self.budget = (s["url"] or BASE).rstrip("/"), s["key"], s.get("ca") or "", budget or Budget()
        self.budget.rate = max(1, min(8, s.get("rate") or 4))
        if not at_home(self.base):
            raise UserError("the address must be one of Cisco Meraki, such as %s" % BASE)

    def _once(self, url):
        """(status, headers, answer). Follows a redirect to another address of Cisco Meraki."""
        for _ in range(3):
            try:
                return request(url, self.ca, method="GET", headers={"Authorization": "Bearer " + self.key})
            except Refused as e:
                there = urljoin(url, getattr(e, "to", "") or "")
                if not 300 <= e.status < 400 or there == url:
                    raise
                if not at_home(there):
                    raise Refused("it sends us to %s, which does not belong to Cisco Meraki; the API key was not sent there" % (host_of(there) or "an unknown address"), e.status)
                url = there
        raise UserError("%s sends us from one address to the next" % host_of(url))

    def ask(self, path, query=None, whole=False):
        """The JSON at this address. whole: (JSON, address of the next page or None)."""
        url = path if path.startswith("http") else self.base + path + ("?" + urlencode(query, doseq=True) if query else "")
        if not at_home(url):
            raise UserError("the next page would be at an address that does not belong to Cisco Meraki")
        said = ""
        for n in range(TRIES):
            self.budget.turn()
            try:
                status, headers, answer = self._once(url)
            except Refused:
                raise
            except UserError as e:
                self.budget.note("none")
                if n >= 1:
                    raise UserError(without(e, self.key))
                self.budget.hold(PAUSES[n])
                continue
            self.budget.note(status)
            if status == 200:
                if answer is None:
                    raise Refused("%s does not answer like the Dashboard API; is the address right?" % host_of(url), status)
                return (answer, next_page(headers)) if whole else answer
            errors = answer.get("errors") if isinstance(answer, dict) else None
            said = without("; ".join(str(x) for x in errors[:3]) if isinstance(errors, list) else "", self.key)
            wait = patience(headers)
            if status == 429 or status in (500, 502, 503, 504) and n < 2:
                if n == TRIES - 1 or (PAUSES[n] if wait is None else wait) > self.longest:
                    break
                self.budget.hold(wait if wait is not None else PAUSES[n])
                continue
            break
        words = {401: "Cisco Meraki does not accept the API key; it may have been revoked, or was not entered completely", 429: "Cisco Meraki asks to wait: too many requests, from all programs of this organization together",
                 403: "the API key may not read this%s" % (": " + said if said else ""), 404: "Cisco Meraki does not know this, or the API key may not see it%s" % (": " + said if said else "")}
        raise Refused(words.get(status) or "Cisco Meraki answers with status %d%s" % (status, ": " + said if said else ""), status, wait)

    def rows(self, path, query=None, per=None):
        """All entries of a list, over all its pages. Some lists are bare, others lie under "items"."""
        out, there, seen = [], None, set()
        for _ in range(PAGES):
            got, after = self.ask(there or path, None if there else dict(query or {}, **({"perPage": per} if per else {})), whole=True)
            part = got.get("items") if isinstance(got, dict) else got
            if not isinstance(part, list):
                raise UserError("Cisco Meraki answered with something else than a list")
            out += [x for x in part if isinstance(x, dict)]
            if not after or after in seen or not part:
                return out
            seen.add(after)
            there = after
        raise UserError("the list has no end; NetMedic stopped after %d pages" % PAGES)

