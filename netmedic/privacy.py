"""Keep secrets out of everything that is shown again, stored or shared."""
import ipaddress
import re
import socket
from urllib.parse import urlsplit

HIDDEN = "[hidden]"
_NAME = re.compile(r"(?i)(pass|pwd|secret|token|api.?key|\bkey\b|_key|auth|sig(?:nature)?$|sess|\bsid\b|credential|jwt|\bcode\b|otp|\bpin\b|ticket|assertion|saml|nonce|state$|bearer|"
                   r"access|refresh|private)")
_TOKEN = re.compile(r"^(?=.*\d)(?=.*[A-Za-z])[\w.~+/=%-]{24,}$")
_URL = re.compile(r"(?i)\b(?:https?|ftp|wss?)://[^\s\"'<>]+")
_QUERY = re.compile(r"(?<![\w/])[\w.-]+(?::\d+)?(?:/[^\s?\"'<>]*)?\?[^\s\"'<>]*=[^\s\"'<>]*")
_LOGIN = re.compile(r"(?<![\w/@.-])(?!dns:)[^\s/@:\"'<>()\[\]]+:[^\s/@]+@(?=[\w\[])")       # user:password@host without https://
_BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[\w.~+/=-]{8,}")
SECRETS = re.compile(r"(?i)((?:password|passwd|secret|token|private[-_ ]?key|api[-_ ]?key|community|psk|authorization|cookie|session[-_ ]?id)\s*[=: ]\s*)\S+")
_WRITTEN = re.compile(r"(?i)((?:password|passwd|passphrase|pwd|secret|token|private[-_ ]?key|api[-_ ]?key|community|psk)\s*[=:]\s*)\S+")
SECRET_HEADERS = {"set-cookie", "cookie", "authorization", "proxy-authorization", "x-api-key", "x-auth-token"}


def _safe_pairs(text):
    out = []
    for part in text.split("&"):
        name, eq, value = part.partition("=")
        out.append(name + eq + (HIDDEN if value and (_NAME.search(name) or _TOKEN.match(value)) else value))
    return "&".join(out)


def safe_url(url):
    """The same address without credentials, tokens and sensitive query values."""
    head, sep, rest = url.partition("://")
    if not sep:
        head, rest = "", url
    rest, _, fragment = rest.partition("#")
    rest, question, query = rest.partition("?")
    host, slash, path = rest.partition("/")
    if "@" in host:
        host = HIDDEN + "@" + host.rsplit("@", 1)[1]
    path = "/".join(HIDDEN if len(p) >= 32 and _TOKEN.match(p) else p for p in path.split("/"))
    return head + sep + host + slash + path + question + _safe_pairs(query) + ("#" + _safe_pairs(fragment) if fragment else "")


def safe_word(word):
    """One word a user typed: an address, a monitor target or anything else."""
    if word.startswith("dns:") or word.startswith("@"):
        return word
    if "://" in word or "?" in word or re.match(r"^[^\s/@:]+:[^\s/@]*@", word):
        return safe_url(word)
    return word


def safe_text(text):
    """Free text in which addresses may appear."""
    if "://" in text:
        text = _URL.sub(lambda m: safe_url(m.group()), text)
    if "?" in text:
        text = _QUERY.sub(lambda m: safe_url(m.group()), text)
    if "@" in text:
        text = _LOGIN.sub(HIDDEN + "@", text)
    return _BEARER.sub(r"\1 " + HIDDEN, text)


def safe_note(text):
    """What somebody wrote, or the text of an error: also without "password: ..." and the like."""
    return _WRITTEN.sub(lambda m: m.group(1) + HIDDEN, safe_text(text))


def safe_values(value):
    """The same for everything inside lists and dictionaries, for example an event or a result."""
    if isinstance(value, str):
        return safe_text(value)
    if isinstance(value, dict):
        return {k: HIDDEN if str(k).lower() in SECRET_HEADERS and v else safe_values(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        if len(value) == 2 and isinstance(value[0], str) and value[0].lower() in SECRET_HEADERS:
            return [value[0], HIDDEN]
        return [safe_values(v) for v in value]
    return value


def display_target(text):
    return " ".join(safe_word(w) for w in str(text).split())


class Redactor:
    """Replace identifying values by stable placeholders, so a report can go to an outsider."""

    KEEP = ("1.1.1.1", "8.8.8.8", "9.9.9.9", "2606:4700:4700::1111")

    def __init__(self, names=(), internal=False):
        """`names`: more host names to hide. `internal`: hide private addresses too."""
        self.seen, self.count, self.internal = {}, {}, internal
        host = socket.gethostname()
        self.own = [re.compile(r"(?i)\b%s\b" % re.escape(n)) for n in sorted({host, host.split(".")[0]}, key=len, reverse=True) if len(n) > 2 and n != "localhost"]
        self.names = [(re.compile(r"(?i)(?<![\w.-])%s(?![\w-])" % re.escape(n)), n.lower()) for n in names if n and len(n) > 2 and n != "localhost"]

    def _name(self, kind, value):
        if (kind, value) not in self.seen:
            self.count[kind] = self.count.get(kind, 0) + 1
            self.seen[(kind, value)] = "%s-%d" % (kind, self.count[kind])
        return self.seen[(kind, value)]

    def __call__(self, text):
        def ip(m):
            try:
                a = ipaddress.ip_address(m.group())
            except ValueError:
                return m.group()
            if str(a) in self.KEEP or a.is_loopback or a.is_unspecified:
                return m.group()
            if a.is_global:
                return self._name("PUBLIC-IP", str(a))
            return self._name("PRIVATE-IP", str(a)) if self.internal else m.group()
        text = safe_text(text)
        text = re.sub(r"(?i)\b(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}\b", lambda m: m.group() if m.group().lower() in (
            "00:00:00:00:00:00", "ff:ff:ff:ff:ff:ff") else self._name("MAC", m.group().lower().replace("-", ":")), text)
        text = re.sub(r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![\w-]|\.\d)", ip, text)
        text = re.sub(r"(?i)(?<![\w:])(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4}(?![\w:])", ip, text)
        for rule in self.own:
            text = rule.sub("HOSTNAME", text)
        for rule, name in self.names:
            text = rule.sub(lambda m: self._name("HOST", name), text)
        return SECRETS.sub(r"\1[removed]", text)

    def tree(self, value):
        """Redact every text inside lists and dictionaries."""
        if isinstance(value, str):
            return self(value)
        if isinstance(value, dict):
            return {k: self.tree(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.tree(v) for v in value]
        return value


def url_parts(text):
    """Split what a user typed into (scheme or None, host[:port], path with query). Credentials are dropped."""
    scheme, sep, rest = text.partition("://")
    if not sep:
        return None, text, None
    u = urlsplit(text)
    path = (u.path or "/") + ("?" + u.query if u.query else "")
    return scheme.lower(), u.netloc.rsplit("@", 1)[-1], path
