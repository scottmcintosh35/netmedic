"""The report for whoever runs the telephone system: what was checked, what was found, and what could not be checked.

It is only written here. Somebody reads it, changes it, and decides what happens to it; NetMedic sends nothing to a provider by itself.
"""
import ipaddress
import re

from . import reports, voip, voipdiag
from .core import UserError

PLAIN = {"", "phone", "telephone", "desk phone", "extension", "voip", "voip phone", "ip phone"}
FIELDS = {"device", "reason", "tried", "notes", "hide_network", "hide_people"}
MAC, IP = r"(?i)\b(?:[0-9a-f]{2}(?:[:-][0-9a-f]{2}){5}|[0-9a-f]{4}(?:\.[0-9a-f]{4}){2}|(?=[0-9]*[a-f])[0-9a-f]{12})\b", r"\b\d{1,3}(?:\.\d{1,3}){3}(?:/\d{1,2})?\b"


def _text(x, what):
    if not isinstance(x, str) or len(x) > 4000 or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", x):
        raise UserError("the %s are too long, or have characters that are not allowed" % what)
    return x.strip()


def _without(text, names, word):
    """The text without these names, the longest first, so that no part of one is left."""
    for n in sorted({n for n in names if n and len(n) > 1}, key=len, reverse=True):
        text = re.sub(r"(?<!\w)%s(?!\w)" % re.escape(n), word, text, flags=re.I)
    return text


def _bare(name, number):
    """The name of a phone without its extension: "Ada Example" of "Ada Example EXT. 2235". Empty for a word that says nothing about anybody."""
    short = re.sub(r"(?i)[\s(,:\u2013\u2014-]*(?:\b(?:extension|extn|ext|x)\s*[.:#-]*\s*)?(?<![0-9])%s\)?" % re.escape(number), "", name).strip() if number else name
    return "" if short.lower() in PLAIN else short


def _six(m):
    """An IPv6 address is left out; a time of day looks similar, but is none."""
    try:
        ipaddress.IPv6Address(m.group(0))
        return "(address left out)"
    except ValueError:
        return m.group(0)


def report(app, body, who, now, people):
    """{"subject", "text", "vendor"}: a fresh diagnosis as a text. What is hidden is taken out of every line, also of what somebody has typed."""
    if not isinstance(body, dict) or set(body) != FIELDS or isinstance(body["device"], bool) or not isinstance(body["device"], int) or not isinstance(body["hide_network"], bool) or not isinstance(body["hide_people"], bool):
        raise UserError("bad request")
    reason, tried, notes = _text(body["reason"], "reasons"), _text(body["tried"], "steps"), _text(body["notes"], "notes")
    d = voipdiag.diagnose(app, body["device"], now, people)
    p, s, v, hide = d["phone"], d["phone"]["seat"] or {}, voip.vendor(app.monitor.store), body["hide_network"]
    unknown = "Not known"
    lines = ["SUPPORT REQUEST: TELEPHONE", "", "Created: %s" % reports.when(now), "Technician: %s" % who]
    if v["name"]:
        lines.append("For: %s" % v["name"])
    if v["account"]:
        lines.append("Customer number: %s" % v["account"])
    lines += ["", "REASON", reason or "Not entered", "", "PHONE", "Extension: %s" % (p["extension"] or unknown), "Name: %s" % p["name"], "Employee: %s" % (p["user"] or unknown), "Location: %s" % (p["location"] or unknown), "Department: %s" % (p["department"] or unknown), "Model: %s" % (" ".join(x for x in (p["maker"], p["model"]) if x) or unknown)]
    if not hide:
        lines += ["Serial number: %s" % (p["serial"] or unknown), "IP address: %s" % (p["address"] or unknown), "Hardware address: %s" % (p["mac"] or unknown), "Switch and port: %s" % ("%s, port %s" % (s["switch"], s["port"]) if s else unknown)]
    lines += ["Voice VLAN: %s" % (p["vlan"] or unknown), "Power over Ethernet: %s" % (("delivered" + (", %s W" % s["watts"] if s.get("watts") is not None else "")) if s.get("power") else "none" if s.get("power") is False else unknown)]
    lines += ["", "RESULT", d["title"] + ". " + d["text"]]
    for title, some in (("CONFIRMED", d["confirmed"]), ("POSSIBLE", d["suspected"]), ("PASSED", d["passed"]), ("COULD NOT BE CHECKED", d["open"] + ["Not visible from the network: %s." % ", ".join(voip.UNKNOWN)])):
        if some:
            lines += ["", title] + ["- " + x for x in some]
    lines += ["", "STEPS TAKEN ALREADY", tried or "Not entered"] + (["", "NOTES", notes] if notes else [])
    text = "\n".join(lines)
    if body["hide_people"]:
        some = voip.phones(app, now, True)                 # all names, also those that this person may not see
        text = _without(text, [who], "a technician")
        text = _without(text, [p["name"]], "the phone")
        text = _without(text, [x for q in some for x in (q["name"], q["user"], _bare(q["name"], q["extension"]))], "(name left out)")
    if hide:
        names = {q["seat"]["switch"] for q in voip.phones(app, now, False) if q["seat"]}
        text = _without(text, names, "the switch")
        text = re.sub(r"VLAN:? \d+", "VLAN (left out)", text)
        text = re.sub(IP, "(address left out)", re.sub(MAC, "(hardware address left out)", text))
        text = re.sub(r"(?i)(?<![\w:])[0-9a-f]{0,4}:[0-9a-f:]*:[0-9a-f:]*(?![\w:])", _six, text)
    subject = "Telephone problem%s: %s" % (", extension " + p["extension"] if p["extension"] else "", d["title"])
    return {"subject": subject, "text": text, "vendor": v, "status": d["status"], "may_be_service": d["vendor"]}
