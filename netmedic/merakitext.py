"""Texts of Cisco Meraki that may contain HTML, as plain text. Nothing of the markup is ever passed on to a page.

A link is only kept if it leads to the documentation or the dashboard of Cisco over https; everything else of it is dropped.
"""
import html
import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

HOMES = ("documentation.meraki.com", "docs.meraki.com", "developer.cisco.com", "www.cisco.com", "help.meraki.com")
BLOCKS = {"p", "br", "div", "li", "ul", "ol", "tr", "table", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "section", "article", "blockquote", "pre"}
SILENT = {"script", "style", "template", "iframe", "object", "svg", "math", "noscript", "textarea", "title"}          # what is inside is no text for people
TAG = re.compile(r"</?[a-zA-Z][^<>]*>?|<!--.*?(?:-->|$)|<![^>]*>?", re.S)
SIGNS = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")          # nothing that hides or turns around what is written


def approved(url):
    """The address if it may become a link, or an empty text."""
    url = html.unescape(str(url or "")).strip()
    if len(url) > 500 or re.search(r"[\x00-\x20\x7f-\uffff\\\"'<>`]", url):
        return ""
    try:
        u = urlsplit(url)
        port = u.port
    except ValueError:
        return ""
    return url if u.scheme.lower() == "https" and (u.hostname or "").lower() in HOMES and "@" not in u.netloc and port in (None, 443) else ""


class _Reader(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.links, self.quiet, self.open = [], [], 0, None

    def handle_starttag(self, tag, attrs):
        if tag in SILENT:
            self.quiet += 1
        elif tag in BLOCKS:
            self.out.append("\n")
        elif tag == "a" and not self.quiet:
            self.close_link()
            self.open = (approved(dict(attrs).get("href")), len(self.out))

    def handle_startendtag(self, tag, attrs):
        if tag not in SILENT:
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag in SILENT:
            self.quiet = max(0, self.quiet - 1)
        elif tag in BLOCKS:
            self.out.append("\n")
        elif tag == "a":
            self.close_link()

    def handle_data(self, data):
        if not self.quiet:
            self.out.append(data)

    def close_link(self):
        """What stands for a link that is kept becomes the button; without a link it stays a text."""
        if self.open and self.open[0]:
            words = squeeze("".join(self.out[self.open[1]:]))
            del self.out[self.open[1]:]
            if self.open[0] not in [k["url"] for k in self.links]:
                self.links.append({"url": self.open[0], "text": words[:120]})
        self.open = None


def squeeze(s):
    return re.sub(r"\s+", " ", SIGNS.sub("", s)).strip()


def plain(raw, most=600):
    """(the text without markup, the links that may be shown)."""
    s = SIGNS.sub("", str(raw or ""))[:20000]
    for _ in range(3):                                     # encoded once more than it should be: "&lt;a href=…"
        if "<" in s or not re.search(r"&(?:amp;)*(?:lt|#0*60|#x0*3c);\s*/?[a-z!]", s, re.I):
            break
        s = html.unescape(s)
    links = []
    if re.search(r"<[a-zA-Z/!]", s):
        r = _Reader()
        try:
            r.feed(s)
            r.close()
        except (AssertionError, ValueError):               # hopelessly broken: at least no markup
            r.out = [TAG.sub(" ", s)]
        r.close_link()
        s, links = "".join(r.out), r.links[:3]
        s = TAG.sub(" ", s)                                # what the reader took for text: a tag that never ends, or one that was encoded inside of another
    else:
        s = html.unescape(s)
        s = TAG.sub(" ", s)
    lines = [x for x in map(squeeze, s.split("\n")) if x]
    s = " ".join(x if re.search(r"[.!?:;,]$", x) or i == len(lines) - 1 else x + "." for i, x in enumerate(lines))
    s = re.sub(r"\s+([.,;:!?])", r"\1", s).strip(" -|")
    if len(s) > most:
        s = s[:most].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"
    return s, links


def same(a, b):
    f = lambda t: re.sub(r"[^\w]+", " ", t.lower()).strip()          # noqa: E731
    return f(a) == f(b)


def described(title, raw):
    """(title, text, links) of an alert. The text does not say once more what the title says."""
    title, more = plain(title, 160)
    s, links = plain(raw)
    if same(title, s):
        s = ""
    while title and s.lower().startswith(title.lower()) and re.match(r"^\s*[.:;,–-]", s[len(title):]):
        s = s[len(title):].lstrip(" .:;,–-")
        s = s[:1].upper() + s[1:]
    parts, seen = re.split(r"(?<=[.!?])\s+", s), []
    for p in parts:                                        # the same sentence twice
        if not any(same(p, q) for q in seen):
            seen.append(p)
    return title, " ".join(seen), (links + [k for k in more if k not in links])[:3]
