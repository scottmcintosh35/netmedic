"""Connect to GLPI 11: OAuth 2.0 with an authorization code, PKCE (RFC 7636) and refresh tokens.

An administrator is sent to GLPI, signs in there and allows the access; NetMedic never sees that password. GLPI sends the
browser back with a code. The code alone is worth nothing: it is bound to this browser (a cookie), to this attempt (state)
and to a secret that never left the server (the verifier), and NetMedic trades it for tokens over a connection of its own.

The access token is only kept in memory. The refresh token is stored in glpi.json, and GLPI gives a new one with each use.
"""
import hmac
import re
import secrets
import threading
import time
from urllib.parse import urlencode, urlsplit

from .connections import LOCAL, Refused, Unsure, host_of, patience, request, without
from .core import UserError
from .glpi_api import Modern
from .sso import challenge

CALLBACK, MINUTES, ATTEMPTS = "/api/connections/glpi/callback", 10, 20
COOKIE = "netmedic_glpi"
WORDS = {
    "invalid_client": "GLPI does not accept the client ID or the client secret",
    "unauthorized_client": "this OAuth client may not be used that way; allow the grant \"Authorization Code\" for it in GLPI",
    "invalid_scope": "this OAuth client may not use the API; allow the scope \"api\" for it in GLPI",
    "access_denied": "the access was refused in GLPI",
}
LOST = "GLPI no longer accepts the access that it gave to NetMedic; press \"Connect to GLPI\" in the settings again"


def redirect(s):
    """The address that has to be entered in GLPI, exactly like this."""
    return s["address"] + CALLBACK if s["address"] else ""


def protected(s):
    """Is the way back to NetMedic encrypted, or does it stay on this computer?"""
    u = urlsplit(s["address"])
    return u.scheme.lower() == "https" or u.hostname in LOCAL


class Access:
    """The way in for one connection. service: glpi.Glpi. Whoever holds the lock of the service must not ask for the one of this class."""

    def __init__(self, service):
        self.service, self.lock, self.tries, self.now = service, threading.RLock(), {}, ("", 0.0, "")          # now: (access token, valid until, the refresh token that it came with)

    def hidden(self, s):
        return [s["client_secret"], s["refresh"], s["app_token"], s["user_token"], self.now[0], self.now[2]]

    # --- there and back

    def begin(self, s, session, who):
        """(the address in GLPI to which the browser is sent, what its cookie keeps). session: of the administrator, who: the name."""
        for key, words in (("url", "enter the address of GLPI"), ("client_id", "enter the client ID that GLPI shows for the OAuth client"), ("client_secret", "enter the client secret that GLPI shows for the OAuth client"), ("address", "enter the address of NetMedic")):
            if not s[key]:
                raise UserError(words)
        if urlsplit(s["url"]).scheme.lower() != "https" and not s["plain"] and host_of(s["url"]) not in LOCAL:
            raise UserError("the address of GLPI begins with http://, so its answers could be read on the way; use https://, or allow it in the settings")
        state, verifier, cookie, now = secrets.token_urlsafe(24), secrets.token_urlsafe(48), secrets.token_urlsafe(24), time.monotonic()
        with self.lock:
            self.tries = {k: t for k, t in self.tries.items() if now < t["until"]}
            while len(self.tries) >= ATTEMPTS:
                self.tries.pop(next(iter(self.tries)))
            self.tries[state] = {"until": now + MINUTES * 60, "verifier": verifier, "cookie": cookie, "session": session, "who": who, "for": self._for(s), "redirect": redirect(s)}
        # GLPI gives only those scopes that are ticked at its client: without "graphql" everything works but the hardware addresses of network ports
        query = {"response_type": "code", "client_id": s["client_id"], "redirect_uri": redirect(s), "scope": "api graphql", "state": state, "code_challenge": challenge(verifier), "code_challenge_method": "S256"}
        return s["url"] + "/api.php/v2/authorize?" + urlencode(query), cookie

    @staticmethod
    def _for(s):
        return s["url"], s["client_id"], s["address"]

    def finish(self, query, cookie, may):
        """The browser is back. query: {name: value} of the address; may(session): may this administrator still do that? Stores the access and turns the connection on, or raises UserError."""
        state = str(query.get("state") or "")
        with self.lock:
            t = self.tries.pop(state, None)                # one try each, whatever comes of it
        if not t or time.monotonic() >= t["until"] or not hmac.compare_digest(t["cookie"].encode(), str(cookie or "").encode("utf-8", "replace")):
            raise UserError("this answer does not belong to an attempt of this browser, or it took longer than %d minutes; begin again in the settings" % MINUTES)
        if not may(t["session"]):
            raise UserError("you are no longer signed in as an administrator; sign in and begin again")
        if query.get("error"):
            code = re.sub(r"[^a-z_]", "", str(query["error"]).lower())[:40]
            raise UserError(WORDS.get(code) or "GLPI did not give access (%s)" % (code or "without a reason"))
        code = query.get("code")
        if not isinstance(code, str) or not 1 <= len(code) <= 8000:
            raise UserError("GLPI sent no code")
        s = self.service.set
        if self._for(s) != t["for"]:
            raise UserError("the settings were changed in the meantime; begin again")
        got = self._ask(s, grant_type="authorization_code", code=code, redirect_uri=t["redirect"], code_verifier=t["verifier"], secret=(code, t["verifier"]))
        if not isinstance(got.get("refresh_token"), str) or not got["refresh_token"]:
            raise UserError("GLPI gave no lasting access (no refresh token)")
        self.service.look_at(got["access_token"])          # a user who could change assets is refused before anything is stored
        with self.lock:
            self.service.connected(got["refresh_token"], t["who"])
            self._keep(got, got["refresh_token"])

    # --- tokens

    def _ask(self, s, secret=(), **form):
        """One request to the token address of GLPI."""
        form.update(client_id=s["client_id"], client_secret=s["client_secret"])
        for how in ("data", "form"):                       # GLPI documents no form for this request: its own tests send JSON, other servers want a web form
            try:
                status, headers, got = request(s["url"] + "/api.php/token", s["ca"], s["plain"], **{how: form})
            except Unsure as e:
                raise UserError(str(e))
            got = got if isinstance(got, dict) else {}
            if status == 200 and isinstance(got.get("access_token"), str) and got["access_token"]:
                return got
            code = str(got.get("error") or "")
            if status != 400 or code not in ("invalid_request", "unsupported_grant_type"):
                break
        if status >= 500 or status == 429:
            raise Refused("GLPI cannot give access now (status %d)" % status, status, patience(headers), code)
        words = WORDS.get(code) or (LOST if code == "invalid_grant" and form["grant_type"] == "refresh_token" else "the code of GLPI is no longer valid; begin again" if code == "invalid_grant" else "GLPI did not give access: %s" % (got.get("error_description") or code or "status %d" % status))
        raise Refused(without(words, *(self.hidden(s) + list(secret))), status, None, code)

    def _keep(self, got, refresh):
        try:
            seconds = float(got.get("expires_in") or 3600)
        except (TypeError, ValueError):
            seconds = 3600.0
        self.now = (got["access_token"], time.monotonic() + max(30.0, min(seconds, 86400.0) - 120), refresh)

    def token(self, fresh=False):
        """An access token that is valid now. fresh: GLPI has just refused the present one."""
        with self.lock:                                    # one at a time: a refresh token works only once
            s = self.service.set
            if not s["refresh"]:
                raise UserError(LOST if s["on"] else "NetMedic has no access to GLPI yet; press \"Connect to GLPI\" in the settings")
            token, until, belongs = self.now
            if token and not fresh and belongs == s["refresh"] and time.monotonic() < until:
                return token
            Modern(s).awake()
            try:
                got = self._ask(s, grant_type="refresh_token", refresh_token=s["refresh"])
            except Refused as e:
                if e.code == "invalid_grant":
                    self.service.renew("", s["refresh"])
                    self.now = ("", 0.0, "")
                raise
            new = got["refresh_token"] if isinstance(got.get("refresh_token"), str) and got["refresh_token"] else s["refresh"]
            if new != s["refresh"]:
                self.service.renew(new, s["refresh"])      # stored before it is used: the old one may be worth nothing any more
            self._keep(got, new)
            return got["access_token"]
