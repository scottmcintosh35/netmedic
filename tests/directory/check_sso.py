#!/usr/bin/env python3
"""NetMedic against a real Keycloak: a small browser goes the whole way, with the login form of Keycloak. Started by tests/directory.sh."""
import html
import http.cookies
import json
import os
import re
import ssl
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from urllib.parse import urlencode, urljoin, urlsplit

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from netmedic import ldap, web  # noqa: E402

P, SECRET, ME = "Test-only-7531", "client-secret-for-tests", "https://netmedic.example.test:8787"


class Browser:
    """Keeps the cookies of each host, follows redirects, and tells what happened on the way."""

    def __init__(self):
        self.jar = {}
        with open("/tls-sso/ca.pem") as f:
            self.tls = ldap.context(f.read())                                              # the authority lacks an extension, like many of companies

        class Stay(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *_):
                return None
        self.opener = urllib.request.build_opener(Stay, urllib.request.HTTPSHandler(context=self.tls))

    def open(self, url, form=None):
        for _ in range(10):
            jar = self.jar.setdefault(urlsplit(url).hostname, {})
            r = urllib.request.Request(url, urlencode(form).encode() if form else None, {"Cookie": "; ".join("%s=%s" % x for x in jar.items())})
            try:
                a = self.opener.open(r, timeout=20)
            except urllib.error.HTTPError as e:
                a = e
            for line in a.headers.get_all("Set-Cookie") or []:
                for k, v in http.cookies.SimpleCookie(line).items():
                    jar.pop(k, None)
                    if v["max-age"] != "0":
                        jar[k] = v.value
            text = a.read().decode()
            if a.status not in (302, 303):
                return a.status, url, text
            url, form = urljoin(url, a.headers["Location"]), None
        raise AssertionError("too many redirects")


class Keycloak(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        cls.app = web.App("a long password", cls.dir, True)
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain("/tls-sso/netmedic.example.test.pem", "/tls-sso/netmedic.example.test.key")
        cls.server = web.Server(("0.0.0.0", 8787), type("H", (web.Handler,), {"app": cls.app}), tls)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        with open("/tls-sso/ca.pem") as f:
            cls.config = {"on": True, "kind": "other", "issuer": "https://sso.example.test:8443/realms/office", "client": "netmedic", "secret": SECRET, "address": ME, "ca": f.read(),
                          "groups": [{"value": "/it/network", "role": "administrator"}, {"value": "/it", "role": "technician"}]}

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.app.access.save_rules({"tries": 20})
        self.app.access.save_sso(self.config)

    def enter(self, name, password=P):
        b = Browser()
        status, url, text = b.open(ME + "/sso/start")
        self.assertTrue(url.startswith("https://sso.example.test:8443/realms/office/"), (status, url, text[:300]))
        action = html.unescape(re.search(r'action="([^"]+)"', text).group(1))
        return (b,) + b.open(action, {"username": name, "password": password})

    def who(self, b):
        return json.loads(b.open(ME + "/api/session")[2])

    def why(self):
        e = self.app.log.search(action="refused")["events"][0]
        return e["name"], e["text"], e["detail"]

    def test_the_whole_way(self):
        for name, role in (("sam", "technician"), ("tess", "administrator")):
            b, status, url, _ = self.enter(name)
            self.assertEqual((status, urlsplit(url).path), (200, "/sso/answer"), self.app.log.search()["events"][:1])
            me = self.who(b)
            self.assertEqual((me["name"], me["role"], me["how"], me["label"]), (name + "@sso.example.test", role, "sso", name.title() + " Test"))
            self.assertNotIn("netmedic_sso", b.jar["netmedic.example.test"])
        self.assertEqual(self.who(Browser()), {"accounts": False, "sso": "your company account"})

    def test_who_does_not_get_in(self):
        b, status, url, text = self.enter("olga")
        self.assertEqual((status, "NetMedic has no role for you" in text), (403, True))
        self.assertEqual(self.why(), ("olga@sso.example.test", "Not in a group that has a role", "groups: /sales"))
        self.assertNotIn("name", self.who(b))
        for name, password in (("dora", P), ("sam", "wrong")):                             # Keycloak keeps them on its own page
            self.assertEqual(urlsplit(self.enter(name, password)[2]).hostname, "sso.example.test")

    def test_without_a_secret_and_with_groups_only_in_the_details(self):
        self.app.access.save_sso(dict(self.config, client="netmedic-public", secret=None))
        b, status, _, _ = self.enter("sam")
        self.assertEqual((status, self.who(b)["role"]), (200, "technician"))

    def test_the_same_answer_twice(self):
        b = Browser()
        _, _, text = b.open(ME + "/sso/start")
        kept, seen, real = dict(b.jar["netmedic.example.test"]), [], b.opener.open

        def look(r, **more):
            seen.append(r.full_url)
            return real(r, **more)
        b.opener.open = look
        self.assertEqual(b.open(html.unescape(re.search(r'action="([^"]+)"', text).group(1)), {"username": "sam", "password": P})[0], 200)
        answer = next(u for u in seen if "/sso/answer?" in u)
        again = Browser()
        self.assertEqual(again.open(answer)[0], 403)                                       # another browser
        again.jar["netmedic.example.test"] = kept
        self.assertEqual(again.open(answer)[0], 403)                                       # the code has been used
        self.assertIn("does not accept the code", self.why()[1])

    def test_the_test_for_administrators(self):
        steps = self.app.access.try_sso({})
        self.assertEqual([s["ok"] for s in steps], [True] * 3, steps)
        self.assertIn("accepts the client secret", steps[1]["text"])
        for bad in ({"secret": "wrong"}, {"client": "nobody", "secret": "x"}):
            self.assertEqual([s["ok"] for s in self.app.access.try_sso(bad)], [True, False, True], bad)
        self.assertIn("authority that is not known", self.app.access.try_sso({"ca": ""})[0]["text"])
        self.assertIn("status 404", self.app.access.try_sso({"issuer": "https://sso.example.test:8443/realms/missing"})[0]["text"])


if __name__ == "__main__":
    unittest.main()
