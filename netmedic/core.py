"""Terminal output, errors and small helpers shared by every command."""
import json
import os
import re
import shutil
import subprocess
import sys

VERSION = "1.13.0"

OK, INFO, WARN, BAD, SKIP = "ok", "info", "warn", "bad", "skip"


class UserError(Exception):
    """A problem to show the user as one line, without a traceback (exit code 2)."""


class CannotTest(UserError):
    """This server cannot do the test at all, for example because it has no permission. That says nothing about what was to be tested."""


class NeedRoot(UserError):
    def __init__(self, what):
        super().__init__("%s needs root (CAP_NET_RAW). Re-run with sudo." % what)


_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def clean(value):
    """Make text safe to print.

    Banners, LLDP names, DNS TXT records and HTTP headers come from the network,
    so terminal escape sequences in them must never reach the terminal.
    """
    return _CONTROL.sub(lambda m: "\\x%02x" % ord(m.group()), str(value))


class UI:
    COLORS = {"ok": "32", "warn": "33", "bad": "31", "info": "36", "skip": "90",
              "bold": "1", "dim": "90"}

    def __init__(self):
        self.stream = None      # None means the current sys.stdout
        self.color = False
        self.quiet = False      # set in --json mode: human output is suppressed
        self.events = False     # set by the web interface: one JSON object per line instead of text

    def setup(self, color, quiet):
        out = self.stream or sys.stdout
        self.quiet = quiet
        self.color = (color and out.isatty() and "NO_COLOR" not in os.environ
                      and os.environ.get("TERM") != "dumb")

    def _unicode(self):
        enc = getattr(self.stream or sys.stdout, "encoding", None) or "ascii"
        return enc.lower().replace("-", "") == "utf8"

    def paint(self, text, style):
        if not self.color or not style:
            return text
        return "\033[%sm%s\033[0m" % (self.COLORS[style], text)

    def _event(self, kind, **data):
        """Send output to the web interface. Returns True when it was, so the caller prints nothing."""
        if not self.events or self.stream or self.quiet:
            return False
        sys.stdout.write(json.dumps(dict(data, t=kind)) + "\n")
        sys.stdout.flush()
        return True

    def event(self, kind, **data):
        """Progress and structured results. Only the web interface wants them; a terminal shows nothing."""
        self._event(kind, **data)

    def raw(self, text="", end="\n"):
        if self.events and not self.stream:
            if text.strip():
                self._event("line", text=text, style=None)
            return
        if not self.quiet:
            out = self.stream or sys.stdout
            try:
                out.write(text + end)
            except UnicodeEncodeError:
                out.write((text + end).encode("ascii", "replace").decode())
            out.flush()

    def line(self, text="", style=None):
        if self._event("line", text=clean(text), style=style):
            return
        self.raw(self.paint(clean(text), style))

    def head(self, text):
        if self._event("head", text=clean(text)):
            return
        self.raw()
        self.raw(self.paint(clean(text), "bold"))

    def mark(self, severity):
        marks = ({"ok": "✔", "warn": "!", "bad": "✖", "info": "·", "skip": "-"} if self._unicode()
                 else {"ok": "+", "warn": "!", "bad": "X", "info": ".", "skip": "-"})
        return self.paint(marks[severity], severity)

    def item(self, severity, text, hint=None):
        if self._event("item", severity=severity, text=clean(text), hint="\n".join(map(clean, hint.split("\n"))) if hint else None):
            return
        self.raw("  %s %s" % (self.mark(severity), clean(text)))
        if hint:
            for part in hint.split("\n"):
                self.raw("      " + self.paint(clean(part), "dim"))

    def table(self, headers, rows, indent=2):
        """Print aligned columns. A cell may be a value or a (value, style) pair."""
        cells = [[c if isinstance(c, tuple) else (c, None) for c in row] for row in rows]
        cells = [[("-" if v is None or v == "" else clean(v), s) for v, s in row] for row in cells]
        if self._event("table", headers=headers, rows=cells):
            return
        if not cells:
            self.line(" " * indent + "(none)", "dim")
            return
        widths = [max([len(h)] + [len(r[i][0]) for r in cells]) for i, h in enumerate(headers)]
        pad = " " * indent
        self.raw(pad + self.paint("  ".join(h.ljust(w) for h, w in zip(headers, widths)).rstrip(), "dim"))
        for row in cells:
            last = len(row) - 1
            self.raw(pad + "  ".join(
                self.paint(v if i == last else v.ljust(widths[i]), s) for i, (v, s) in enumerate(row)))

    def pairs(self, rows, indent=2):
        rows = [(k, v) for k, v in rows if v not in (None, "", [])]
        if self._event("pairs", rows=[[k, clean(v)] for k, v in rows]):
            return
        width = max([len(k) for k, _ in rows] or [0])
        for k, v in rows:
            self.raw("%s%s  %s" % (" " * indent, self.paint(k.ljust(width), "dim"), clean(v)))


ui = UI()


def have(tool):
    """Path of an external program, also looking in the sbin folders users often lack."""
    path = os.environ.get("PATH", "") + ":/usr/sbin:/sbin:/usr/local/sbin"
    return shutil.which(tool, path=path)


def run(cmd, timeout=10):
    """Run a program. Returns (exit code, stdout, stderr); 127 if missing, 124 on timeout."""
    exe = have(cmd[0])
    if not exe:
        return 127, "", "%s: not installed" % cmd[0]
    env = dict(os.environ, LC_ALL="C")
    try:
        p = subprocess.run([exe] + list(cmd[1:]), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           stdin=subprocess.DEVNULL, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return 124, "", "%s: timed out" % cmd[0]
    except OSError as e:
        return 126, "", str(e)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def read_file(path, default=None):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return default


def read_int(path, default=None):
    try:
        return int(read_file(path, ""))
    except ValueError:
        return default


def is_root():
    return os.geteuid() == 0


def human_bytes(n):
    n = float(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(n) < 1024 or unit == "TiB":
            return ("%d %s" if unit == "B" else "%.1f %s") % (n, unit)
        n /= 1024


def human_bits(n):
    n = float(n)
    for unit in ("bit/s", "kbit/s", "Mbit/s", "Gbit/s"):
        if abs(n) < 1000 or unit == "Gbit/s":
            return ("%d %s" if unit == "bit/s" else "%.1f %s") % (n, unit)
        n /= 1000


def human_time(seconds):
    seconds = float(seconds)
    if seconds < 60:
        return "%.1fs" % seconds
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    d, h = divmod(h, 24)
    return ("%dd " % d if d else "") + ("%dh " % h if h else "") + "%dm %ds" % (m, s)


def ms(value):
    return "-" if value is None else "%.2f ms" % value


def dump_json(data):
    def default(o):
        if isinstance(o, bytes):
            return o.hex()
        if isinstance(o, (set, frozenset)):
            return sorted(o)
        return str(o)
    return json.dumps(data, indent=2, default=default)
