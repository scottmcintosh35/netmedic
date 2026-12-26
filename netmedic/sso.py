"""Single sign-on with OpenID Connect: Microsoft Entra ID, Keycloak, Authentik, Google and others.

The browser is sent to the provider and comes back with a code. NetMedic exchanges the code for a statement about the person
(the ID token) over a connection of its own, with a checked certificate. Because the statement comes straight from the
provider this way, that certificate vouches for it, as OpenID Connect Core 3.1.3.7 allows. What the browser brings along
is only ever the code, and it is bound to this browser (state) and to this attempt (nonce, PKCE).
"""
import base64
import hashlib
import hmac
import http.client
import json
import re
import secrets
import threading
import time
from urllib.parse import quote, urlencode, urlsplit

from . import ldap
from .core import UserError
from .settings import web_url
from .timelimit import Whole

KINDS = [("entra", "Microsoft Entra ID"), ("other", "Another provider, such as Keycloak, Authentik or Google")]
EMPTY = {"on": False, "kind": "entra", "label": "", "issuer": "", "client": "", "secret": "", "address": "", "claim": "groups", "groups": [], "hours": 8, "ca": ""}
ANSWER, START, MINUTES = "/sso/answer", "/sso/start", 10
LEEWAY, MAX_ANSWER, MAX_GROUPS, KEEP = 120, 1 << 20, 100, 3600          # seconds that clocks may differ; bytes; groups with a role; seconds that the description of the provider is kept
LOCAL = ("localhost", "127.0.0.1", "::1")


class Refused(UserError):
    """The provider works, but this person does not get in. The text is for the access log. name: who it was, if that is known; public: what the person may read."""

    def __init__(self, text, name="", detail="", public=""):
        super().__init__(text)
        self.name, self.detail, self.public = name, detail, public


# --- settings

def _line(data, key, old, limit, what):
    v = data.get(key, old[key])
    if not isinstance(v, str) or len(v) > limit or re.search(r"[\x00-\x1f\x7f]", v):
        raise UserError("%s must be one line of text" % what)
    return v.strip()


def clean(data, old, known):
    """The settings as they are stored. known: does this role exist?"""
    if not isinstance(data, dict) or set(data) - set(EMPTY) or not isinstance(data.get("on", old["on"]), bool):
        raise UserError("bad request")
    out = dict(old, on=data.get("on", old["on"]), kind=data.get("kind", old["kind"]))
    if out["kind"] not in [k for k, _ in KINDS]:
        raise UserError("bad choice for kind")
    for key, limit, what in (("label", 40, "the name on the button"), ("issuer", 300, "the address of the provider"), ("client", 200, "the client ID"), ("address", 200, "the address of NetMedic"), ("claim", 100, "the claim with the groups")):
        out[key] = _line(data, key, old, limit, what)
    out["claim"] = out["claim"] or "groups"
    if out["issuer"]:
        out["issuer"] = re.sub(r"/\.well-known/openid-configuration/?$", "", out["issuer"])          # the whole address of the description is fine as well
        u = urlsplit(web_url(out["issuer"], ("https",)))
        if u.query or u.fragment:
            raise UserError("the address of the provider has no ? or #")
        if u.hostname == "login.microsoftonline.com" and re.match(r"^/(common|organizations|consumers)(/|$)", u.path):
            raise UserError("enter the address with the ID of your own tenant instead of \"%s\"; otherwise accounts of every other company would be accepted" % u.path.split("/")[1])
    if out["address"]:
        u = urlsplit(web_url(out["address"]))
        if u.path not in ("", "/") or u.query or u.fragment:
            raise UserError("the address of NetMedic is only the beginning, such as https://netmedic.example.com")
        if u.scheme.lower() != "https" and u.hostname not in LOCAL:
            raise UserError("single sign-on needs NetMedic to be reached with https://; providers do not send people back to other addresses")
        out["address"] = out["address"].rstrip("/")
    ca = data.get("ca", old["ca"])
    if not isinstance(ca, str) or len(ca) > 60000:
        raise UserError("the certificate of the authority is too long")
    out["ca"] = ca.strip()
    if out["ca"]:
        ldap.context(out["ca"])
    secret = data.get("secret", "")
    if secret is not None and (not isinstance(secret, str) or len(secret) > 500):
        raise UserError("bad request")
    moved = (out["issuer"], out["client"]) != (old["issuer"], old["client"])
    out["secret"] = "" if secret is None else secret.strip() or ("" if moved else old["secret"])          # a stored secret never goes to another provider
    hours = data.get("hours", old["hours"])
    if isinstance(hours, bool) or not isinstance(hours, int) or not 1 <= hours <= 168:
        raise UserError("hours must be a number from 1 to 168")
    out["hours"] = hours
    groups = data.get("groups", old["groups"])
    if not isinstance(groups, list) or len(groups) > MAX_GROUPS:
        raise UserError("enter up to %d groups" % MAX_GROUPS)
    out["groups"] = [group(g, known) for g in groups]
    if len({g["value"] for g in out["groups"]}) < len(out["groups"]):
        raise UserError("the same group is there twice")
    if out["on"]:
        for ok, text in ((out["issuer"], "enter the address of the provider"), (out["client"], "enter the client ID that the provider gave to NetMedic"), (out["address"], "enter the address under which people open NetMedic"),
                         (out["groups"], "choose a role for at least one group; without a group nobody gets in")):
            if not ok:
                raise UserError(text)
    return out


def group(g, known):
    if not isinstance(g, dict) or set(g) - {"value", "name", "role", "sites"} or not isinstance(g.get("value"), str) or not re.match(r"^[^\x00-\x1f\x7f]{1,300}$", g["value"].strip()) or not isinstance(g.get("name", ""), str) or len(g.get("name", "")) > 100:
        raise UserError("a group is written exactly as the provider sends it; Microsoft Entra ID sends its object ID")
    if not isinstance(g.get("role"), str) or not known(g["role"]):
        raise UserError("choose a role for the group %s" % g["value"][:80])
    sites = g.get("sites")
    if sites is not None and (not isinstance(sites, list) or not sites or len(sites) > 200 or any(isinstance(s, bool) or not isinstance(s, int) or s < 0 for s in sites)):
        raise UserError("choose at least one location for the group %s" % g["value"][:80])
    return dict({"value": g["value"].strip(), "name": g.get("name", "").strip(), "role": g["role"]}, **({} if sites is None else {"sites": sorted(set(sites))}))


def button(c):
    """What stands on the button of the login page."""
    return c["label"] or ("Microsoft" if c["kind"] == "entra" else "your company account")


# --- talking to the provider

def fetch(c, url, form=None, headers=None):
    """(status, the JSON of the answer). Only https with a checked certificate; a redirect is not followed."""
    u = urlsplit(web_url(url, ("https",)))
    con = http.client.HTTPSConnection(u.hostname, u.port, timeout=10, context=ldap.context(c["ca"]))
    head = dict({"Accept": "application/json", "User-Agent": "netmedic"}, **(headers or {}))
    if form is not None:
        head["Content-Type"] = "application/x-www-form-urlencoded"
    try:
        with Whole(con, 30):
            con.request("GET" if form is None else "POST", (u.path or "/") + ("?" + u.query if u.query else ""), None if form is None else urlencode(form), head)
            r = con.getresponse()
            body = r.read(MAX_ANSWER + 1)
    except (OSError, http.client.HTTPException) as e:
        raise UserError("%s: %s" % (u.hostname, ldap.why_not(e) if isinstance(e, OSError) else "it sent something that is not a web page"))
    try:
        got = json.loads(body.decode("utf-8")) if len(body) <= MAX_ANSWER else None
    except ValueError:
        got = None
    return r.status, got if isinstance(got, dict) else {}


_known, _lock = {}, threading.Lock()


def describe(c, fresh=False):
    """What the provider says about itself: its addresses. Kept for an hour."""
    key, now = (c["issuer"], c["ca"]), time.monotonic()
    with _lock:
        have = _known.get(key)
    if have and not fresh and now - have[0] < KEEP:
        return have[1]
    status, d = fetch(c, c["issuer"].rstrip("/") + "/.well-known/openid-configuration")
    if status != 200 or not d:
        raise UserError("there is no description of a provider at this address (status %d); check the address" % status)
    if not isinstance(d.get("issuer"), str) or d["issuer"].rstrip("/") != c["issuer"].rstrip("/"):
        raise UserError("the provider calls itself %s; enter exactly that" % str(d.get("issuer"))[:200])
    for k in ("authorization_endpoint", "token_endpoint"):
        if not isinstance(d.get(k), str):
            raise UserError("the description of the provider is not complete")
        web_url(d[k], ("https",))
    with _lock:
        _known.clear()                                     # only one provider is in use
        _known[key] = (now, d)
    return d


def challenge(verifier):
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def begin(c):
    """(the address to which the browser is sent, what its cookie keeps until it comes back)."""
    d = describe(c)
    state, nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    query = {"response_type": "code", "client_id": c["client"], "redirect_uri": c["address"] + ANSWER, "scope": "openid profile email", "state": state, "nonce": nonce, "code_challenge": challenge(verifier), "code_challenge_method": "S256"}
    return d["authorization_endpoint"] + ("&" if "?" in d["authorization_endpoint"] else "?") + urlencode(query), "%s.%s.%s" % (state, nonce, verifier)


def _token(c, d, form):
    """Ask the token address, and say who we are in the way that the provider wants it."""
    form, head = dict(form, client_id=c["client"]), {}
    ways = d.get("token_endpoint_auth_methods_supported")
    if c["secret"] and isinstance(ways, list) and "client_secret_post" in ways:
        form["client_secret"] = c["secret"]
    elif c["secret"]:
        head["Authorization"] = "Basic " + base64.b64encode(("%s:%s" % (quote(c["client"], safe=""), quote(c["secret"], safe=""))).encode()).decode()
    return fetch(c, d["token_endpoint"], form, head)


def _error(got):
    """An error of the provider in one line. Its words may contain anything, so they are shortened."""
    return re.sub(r"[\x00-\x1f\x7f]+", " ", "%s %s" % (got.get("error", ""), got.get("error_description", "")))[:200].strip()


def claims_of(token):
    try:
        part = token.split(".")[1]
        got = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)).decode("utf-8"))
        if len(token.split(".")) != 3 or not isinstance(got, dict):
            raise ValueError
        return got
    except (ValueError, IndexError, AttributeError):
        raise Refused("The provider sent something that is not an ID token")


def check(c, d, claims, nonce, now):
    """OpenID Connect Core 3.1.3.7: is this statement from this provider, for NetMedic, for this attempt, and still valid?"""
    number = lambda k: claims.get(k) if isinstance(claims.get(k), (int, float)) and not isinstance(claims.get(k), bool) else None
    aud = claims.get("aud") if isinstance(claims.get("aud"), list) else [claims.get("aud")]
    if claims.get("iss") != d["issuer"]:
        raise Refused("The statement is from another provider")
    if c["client"] not in aud or (len(aud) > 1 or "azp" in claims) and claims.get("azp") != c["client"]:
        raise Refused("The statement is meant for another program")
    if number("exp") is None or number("exp") + LEEWAY < now or number("iat") is None or number("iat") - LEEWAY > now or (number("nbf") or 0) - LEEWAY > now:
        raise Refused("The statement is not valid at this time. Compare the clock of the server with the right time.")
    if not isinstance(claims.get("nonce"), str) or not hmac.compare_digest(claims["nonce"].encode(), nonce.encode()):
        raise Refused("The statement belongs to another attempt")
    if not isinstance(claims.get("sub"), str) or not claims["sub"]:
        raise Refused("The statement names nobody")


def pick(claims, name):
    """The value of a claim. A name with dots, such as realm_access.roles, leads into the claim."""
    if name in claims:
        return claims[name]
    for part in name.split("."):
        claims = claims.get(part) if isinstance(claims, dict) else None
    return claims


def groups_in(claims, name):
    v = pick(claims, name)
    return [x[:300] for x in ([v] if isinstance(v, str) else v if isinstance(v, list) else []) if isinstance(x, str)]


def too_many(claims, name):
    """Microsoft Entra ID leaves the groups out if somebody is in more than 200."""
    return isinstance(claims.get("_claim_names"), dict) and name in claims["_claim_names"] or claims.get("hasgroups") is True


def name_of(c, claims):
    """The name under which NetMedic knows somebody. It always contains an @, so that it cannot be taken for an account of NetMedic."""
    name = next((claims[k].strip() for k in ("preferred_username", "upn", "email", "name", "sub") if isinstance(claims.get(k), str) and claims[k].strip()), "unknown")
    name = re.sub(r"[\x00-\x1f\x7f]+", " ", name)
    return (name if "@" in name else "%s@%s" % (name, urlsplit(c["issuer"]).hostname)).lower()[:200]


def match(c, groups):
    """The first group of the settings that somebody belongs to, or None."""
    return next((g for g in c["groups"] if g["value"] in groups), None)


def finish(c, kept, query, now=None):
    """The browser is back: what a session has to know, or Refused. kept: the cookie; query: what the provider added to the address."""
    now = now or time.time()
    parts = (kept or "").split(".")
    if len(parts) != 3 or not hmac.compare_digest(parts[0].encode(), str(query.get("state", "")).encode("utf-8", "replace")):
        raise Refused("The answer does not belong to an attempt of this browser, or it came after more than %d minutes" % MINUTES)
    if query.get("error"):
        raise Refused("The provider refused: %s" % re.sub(r"[^\w.,:;()/-]+", " ", _error(query)).strip())
    if not query.get("code"):
        raise Refused("The provider sent no code")
    d = describe(c)
    status, got = _token(c, d, {"grant_type": "authorization_code", "code": query["code"], "redirect_uri": c["address"] + ANSWER, "code_verifier": parts[2]})
    if status != 200:
        raise UserError("the provider does not accept the code or the client secret: %s" % (_error(got) or "status %d" % status))
    claims = claims_of(got.get("id_token"))
    check(c, d, claims, parts[1], now)
    name, groups = name_of(c, claims), groups_in(claims, c["claim"])
    if not groups and too_many(claims, c["claim"]):
        raise Refused("This person is in too many groups for Microsoft Entra ID to send them", name, "Let the app registration send only the groups that are assigned to the application, or use app roles", "You are in too many groups for your provider to send them to NetMedic. Your administrator finds more in the access log.")
    if not groups and isinstance(d.get("userinfo_endpoint"), str) and isinstance(got.get("access_token"), str) and re.match(r"^[\x21-\x7e]+$", got["access_token"]):          # some providers send groups only here
        status, more = fetch(c, d["userinfo_endpoint"], None, {"Authorization": "Bearer " + got["access_token"]})
        if status == 200 and more.get("sub") == claims["sub"]:
            groups = groups_in(more, c["claim"])
    if not match(c, groups):
        raise Refused("Not in a group that has a role", name, "%s: %s" % (c["claim"], ", ".join(groups[:20]) + (" and %d more" % (len(groups) - 20) if len(groups) > 20 else "") if groups else "the provider sent none"),
                      "Your sign-in worked, but NetMedic has no role for you. Ask your administrator.")
    label = claims.get("name") if isinstance(claims.get("name"), str) else ""
    mine = {g["value"] for g in c["groups"]}
    return {"name": name, "how": "sso", "label": re.sub(r"[\x00-\x1f\x7f]+", " ", label)[:100], "issuer": c["issuer"], "claim": c["claim"], "groups": ([g for g in groups if g in mine] + [g for g in groups if g not in mine])[:1000]}


# --- the test for administrators

def try_out(c):
    """Every step that works without a person, in plain English: [{"ok", "text"}]."""
    steps = []
    try:
        d = describe(c, True)
        steps.append({"ok": True, "text": "The provider answers, with a valid certificate: %s" % d["issuer"]})
    except UserError as e:
        return [{"ok": False, "text": "The provider cannot be used. %s." % (str(e)[:1].upper() + str(e)[1:]).rstrip(".")}]
    ways = d.get("code_challenge_methods_supported")
    if isinstance(ways, list) and "S256" not in ways:
        steps.append({"ok": False, "text": "The provider does not support PKCE with S256, which NetMedic uses to protect the sign-in"})
    if not c["client"] or not c["address"]:
        return steps + [{"ok": False, "text": "Enter the client ID and the address of NetMedic to test more"}]
    try:                                                   # with a code that cannot be right, the provider still says whether it knows us
        status, got = _token(c, d, {"grant_type": "authorization_code", "code": "netmedic-test", "redirect_uri": c["address"] + ANSWER, "code_verifier": secrets.token_urlsafe(48)})
        if got.get("error") in ("invalid_client", "unauthorized_client"):
            steps.append({"ok": False, "text": "The provider does not accept the client ID or the client secret: %s" % _error(got)})
        elif got.get("error") == "invalid_grant":
            steps.append({"ok": True, "text": "The provider knows the client ID%s" % (" and accepts the client secret" if c["secret"] else "")})
        else:
            steps.append({"ok": True, "text": "Whether the client secret is right shows only when somebody signs in (%s)" % (_error(got) or "status %d" % status)})
    except UserError as e:
        steps.append({"ok": False, "text": str(e)[:1].upper() + str(e)[1:]})
    return steps + [{"ok": True, "text": "Register this address at the provider as redirect URI: %s" % (c["address"] + ANSWER)}]
