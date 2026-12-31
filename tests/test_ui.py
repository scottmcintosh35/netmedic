#!/usr/bin/env python3
"""What can be checked about the web page without a browser: modules fit together, nothing comes from outside, colors are readable."""
import os
import re
import shutil
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from netmedic import endpoints, profiles, web, workflows  # noqa: E402

FOLDER = os.path.join(ROOT, "netmedic", "webui")


def read(name):
    with open(os.path.join(FOLDER, name), encoding="utf-8") as f:
        return f.read()


JS = {n: read(n + ".js") for n in web.SCRIPTS}
SHEETS = ("style.css", "frame.css", "boards.css", "map.css", "device.css", "virt.css", "meraki.css", "terminal.css", "status.css", "reports.css", "wall.css")


class Page(unittest.TestCase):
    def test_every_file_is_served(self):
        self.assertEqual({v[0] for v in web.ASSETS.values()}, set(os.listdir(FOLDER)))

    def test_modules_fit_together(self):
        exported = {n: set(re.findall(r"^export (?:async )?(?:function|const|let) ([\w$]+)", s, re.M)) for n, s in JS.items()}
        for name, source in JS.items():
            for names, module in re.findall(r'^import \{([^}]*)\} from "/(\w+)\.js";', source, re.M):
                wanted = {x.strip() for x in names.split(",")}
                self.assertFalse(wanted - exported[module], "%s wants from %s" % (name, module))
                body = re.sub(r"^import .*$", "", source, flags=re.M)
                for w in wanted:
                    self.assertRegex(body, r"(?<![\w.])%s(?!\w)" % re.escape(w), "%s imports %s and does not use it" % (name, w))
            self.assertEqual(len(re.findall(r"^import ", source, re.M)), len(re.findall(r'^import \{[^}]*\} from "/\w+\.js";$', source, re.M)), name)

    def test_syntax(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed; browsers check the syntax themselves")
        for name, source in JS.items():
            r = subprocess.run([node, "--input-type=module", "--check"], input=source.encode(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.assertEqual(r.returncode, 0, name + r.stdout.decode())

    def test_nothing_from_outside(self):
        """The page works without the internet, and its security policy forbids inline code."""
        page = read("index.html")
        for name, text in dict(JS, page=page, css=" ".join(read(n) for n in SHEETS), wall=read("wall.html"), status_page=read("status.html")).items():
            for url in re.findall(r"https?://\w[\w.-]+", text):
                if name == "help" and url == "https://github.com":                         # the page About names where the program comes from; it is a link and loads nothing
                    continue
                self.assertRegex(url, r"^(http://www\.w3\.org|https://\w+\.example\.com|https://login\.microsoftonline\.com|https://api-console\.zoho\.com)$", name)
            self.assertNotRegex(text, r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function|@import|url\(", name)
        self.assertNotRegex(page + read("wall.html"), r"\son\w+=|\sstyle=|<script(?![^>]*src=)|<style")

    def test_the_same_version_everywhere(self):
        """The script for Windows stops if it expects another version than the one that it has built."""
        from netmedic.core import VERSION
        top = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        text = lambda name: open(os.path.join(top, name), encoding="utf-8").read()          # noqa: E731
        script = text("Build-NetMedic.ps1")
        self.assertIn("netmedic " + VERSION.replace(".", "\\."), script)
        self.assertEqual(set(re.findall(r"(?:local-|netmedic-)(\d+\.\d+\.\d+)", script)), {VERSION})
        self.assertIn("**%s**" % VERSION, text("README.md"))
        self.assertIn("\n## %s\n" % VERSION, text("CHANGELOG.md"))

    def test_style_sheets_leave_each_other_alone(self):
        """".old { … }" in the sheet of one page also changes everything that is called "old" on the others. Names that are meant for all are in style.css."""
        meant = {"chart", "column", "facts", "page", "menubox", "menuwrap", "board", "card", "cardbody"}
        selectors = {}
        for f in SHEETS:
            css = re.sub(r"@(media|container|supports)[^{]*\{", " ", re.sub(r"/\*.*?\*/", "", read(f), flags=re.S))
            selectors[f] = [s.strip() for x in re.findall(r"([^{}]+)\{", css) for s in re.split(r",(?![^(]*\))", x)]
        for f in SHEETS[1:]:
            own = {m.group(1) for m in (re.match(r"\.([\w-]+)(?=[\s:]|$)", s) for s in selectors[f]) if m} - meant
            for g in SHEETS:
                if g != f:
                    self.assertEqual({n for n in own for s in selectors[g] if re.search(r"\.%s(?![\w-])" % re.escape(n), s)}, set(), "%s and %s" % (f, g))

    def test_words_that_become_classes_have_no_rules_of_their_own(self):
        """The scripts write "item " + severity or "port " + look. ".skip { … }" for something else would then also apply there, and has once moved every step that was not tested out of sight."""
        words = ["ok", "info", "warn", "bad", "skip", "healthy", "attention", "problem", "untested", "incomplete", "running", "maintenance", "delayed", "offline", "connected", "empty", "fault", "off", "uplink", "fair", "poor", "none", "stopped", "skipped"]
        for f in SHEETS:
            css = re.sub(r"@(media|container|supports)[^{]*\{", " ", re.sub(r"/\*.*?\*/", "", read(f), flags=re.S))
            alone = {s.strip() for x in re.findall(r"([^{}]+)\{", css) for s in x.split(",")}
            self.assertFalse(alone & {"." + w for w in words}, f)

    def test_elements_and_icons_exist(self):
        ids = set(re.findall(r'\sid="([\w-]+)"', read("index.html")))
        self.assertFalse(set(re.findall(r'\$\("([\w-]+)"\)', JS["app"] + JS["api"])) - ids)
        icons = set(re.findall(r'(?:^\s*|[{,]\s*)"?([a-z][\w-]*)"?: \["M', JS["icons"], re.M))
        self.assertGreater(len(icons), 50)
        used = {w["icon"] for w in workflows.WORKFLOWS} | set(profiles.ICONS) | {"host", "local", "gateway", "internet", "dns", "destination"}
        for s in JS.values():
            used |= set(re.findall(r'\bicon\("([\w-]+)"', s)) | set(re.findall(r'\b(?:button|linkButton)\("[^"]*", "([\w-]+)"', s))
        used |= {"healthy", "attention", "problem", "incomplete", "running", "stopped", "unable", "untested", "waiting"}
        self.assertFalse(used - icons)

    def test_every_request_has_an_answer(self):
        """Each address that the page asks for is one that the server knows."""
        with open(os.path.join(ROOT, "netmedic", "web.py"), encoding="utf-8") as f:
            server = f.read()
        for s in JS.values():
            for path in re.findall(r'["`](/api/\w+)', s):
                self.assertTrue('"%s' % path in server or path in ("/api/services", "/api/accounts") or path[5:] in endpoints.ROUTES, path)

    def test_text_is_readable(self):
        """WCAG AA: 4.5 to 1 for text, 3 to 1 for the edges of input fields; for both themes."""
        def lum(c):
            v = [int(c[i:i + 2], 16) / 255.0 for i in (1, 3, 5)]
            v = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in v]
            return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]

        def contrast(a, b):
            high, low = sorted((lum(a), lum(b)), reverse=True)
            return (high + 0.05) / (low + 0.05)
        css = read("style.css")
        dark = css.index('data-theme="dark"')
        for block in (css[:dark], css[dark:css.index("* { box-sizing")]):
            c = dict(re.findall(r"--([\w-]+): (#[0-9a-f]{6})", block))
            states = ("healthy", "attention", "problem", "running", "off")
            pairs = [(t, g) for t in ("text", "dim", "accent", "problem", "attention", "healthy") for g in ("page", "surface", "sunken")]
            pairs += [(s, s + "-soft") for s in states] + [(t, s + "-soft") for t in ("text", "dim") for s in states] + [("accent", "accent-soft"), ("dim", "accent-soft"), ("accent-text", "accent")]
            for a, b in pairs:
                self.assertGreaterEqual(contrast(c[a], c[b]), 4.5, (a, b))
            for g in ("page", "surface", "sunken"):
                self.assertGreaterEqual(contrast(c["edge"], c[g]), 3, g)


if __name__ == "__main__":
    unittest.main()
