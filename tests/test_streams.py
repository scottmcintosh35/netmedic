#!/usr/bin/env python3
"""Log messages over TCP and TLS. The messages and the certificates are made up here."""
import datetime
import ipaddress
import json
import os
import socket
import ssl
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import devices, journal, logs, settings, streams  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from test_snmp import Installation  # noqa: E402

try:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
except ImportError:
    x509 = None


def certificate(name="netmedic.example.com", days=365, by=None, password=None):
    """(certificate, private key, both as objects) as PEM text. by: the authority that signs it; without one, it signs itself."""
    key, now = ec.generate_private_key(ec.SECP256R1()), datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    who = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, name)])
    c = (x509.CertificateBuilder().subject_name(who).issuer_name(by[0].subject if by else who).public_key(key.public_key()).serial_number(x509.random_serial_number())
         .not_valid_before(now - datetime.timedelta(days=400)).not_valid_after(now + datetime.timedelta(days=days)).add_extension(x509.BasicConstraints(ca=not by, path_length=None), critical=True)
         .add_extension(x509.SubjectAlternativeName([x509.DNSName(name), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False).sign(by[1] if by else key, hashes.SHA256()))
    lock = serialization.BestAvailableEncryption(password) if password else serialization.NoEncryption()
    return c.public_bytes(serialization.Encoding.PEM).decode(), key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, lock).decode(), (c, key)


def free():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Dividing(unittest.TestCase):
    def both(self, data, want, rest=()):
        """All at once, and byte by byte."""
        for size in (len(data), 1, 3):
            f, got = streams.Frames(), []
            for i in range(0, len(data), size):
                got += f.feed(data[i:i + size])
            self.assertEqual((got, f.rest()), (list(want), list(rest)), (data[:40], size))

    def test_lines(self):
        self.both(b"<14>one\n<14>two\r\n\n<14>three", [b"<14>one", b"<14>two\r"], [b"<14>three"])
        self.both(b"<14>one\n12 is no length here\n", [b"<14>one", b"12 is no length here"])
        self.both(b"2027-01-01 a text\n123456789\n", [b"2027-01-01 a text", b"123456789"])

    def test_lengths(self):
        self.both(b"7 <14>one8 <14>a\nb\n9 <14>three7 <14>", [b"<14>one", b"<14>a\nb\n"[:8], b"<14>three"])
        self.both(b"7 <14>one\n7 <14>two\n", [b"<14>one", b"<14>two"])

    def test_too_long(self):
        n = streams.LONGEST
        self.both(b"%d " % (n + 50) + b"a" * (n + 50) + b"7 <14>two", [b"a" * n, b"<14>two"])
        self.both(b"a" * (n + 50) + b"\n<14>two\n", [b"a" * n, b"<14>two"])

    def test_what_cannot_be_divided(self):
        f = streams.Frames()
        self.assertEqual(f.feed(b"3 abc"), [b"abc"])
        self.assertRaises(streams.Broken, f.feed, b"something else")


class Base(Installation):
    def setUp(self):
        super().setUp()
        self.logs = logs.Logs(self.links, self.ports)
        self.links.logs = self.logs
        self.addCleanup(self.logs.close)
        self.here = devices.save(self.monitor.store, {"name": "Office switch", "category": "switch", "address": "127.0.0.1"})
        self.port = free()

    def until(self, check, text=""):
        for _ in range(100):
            if check():
                return
            time.sleep(0.05)
        self.fail(text or "it did not happen")

    def arrives(self, *texts):
        self.until(lambda: self.logs.search()["total"] >= len(texts))
        self.assertEqual(sorted(r["text"] for r in self.logs.search()["lines"]), sorted(texts))

    def noted(self, text):
        self.until(lambda: any(text in e["text"] for e in list(journal._memory)), "not in the journal: " + text)

    def connect(self):
        s = socket.create_connection(("127.0.0.1", self.port), 5)
        self.addCleanup(s.close)
        return s

    def gone(self, s):
        """Did the other side close the connection?"""
        try:
            return s.recv(1) == b""
        except ConnectionError:
            return True


class Tcp(Base):
    def start(self, **more):
        self.logs.save(dict({"tcp": True, "tcp_port": self.port, "listen": "127.0.0.1"}, **more))

    def test_off_by_default(self):
        self.logs.save({"on": True, "listen": "127.0.0.1", "port": self.port})
        self.assertIsNone(self.logs.streams.thread)
        self.assertRaises(OSError, socket.create_connection, ("127.0.0.1", self.port), 1)
        self.assertEqual(self.logs.state()["text"], "Listening on UDP port %d" % self.port)

    def test_next_to_udp(self):
        self.start(on=True, port=self.port)
        self.assertEqual(self.logs.state()["text"], "Listening on UDP port %d, TCP port %d" % (self.port, self.port))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as out:
            out.sendto(b"<14>over UDP", ("127.0.0.1", self.port))
        with self.connect() as a, self.connect() as b:
            a.sendall(b"<14>by li")
            b.sendall(b"13 <14>by length")
            a.sendall(b"nes\n<14>without an end")
        self.arrives("over UDP", "by lines", "by length", "without an end")
        self.logs.save({"tcp": False})
        self.assertRaises(OSError, socket.create_connection, ("127.0.0.1", self.port), 1)
        self.assertIsNotNone(self.logs.sock, "UDP goes on")
        self.logs.save({"on": False})
        self.assertEqual((self.logs.state()["text"], self.logs.on), ("Turned off", False))

    def test_without_udp(self):
        self.start()
        self.assertTrue(self.logs.on)
        self.assertIsNone(self.logs.sock)
        self.links.parts.append(self.logs)
        with mock.patch.object(self.monitor, "_claim", lambda: True):
            self.links.tick(settings.current(), time.time())
        self.assertEqual(self.logs.state()["text"], "Listening on TCP port %d" % self.port)

    def test_who_may_connect(self):
        self.start(skip=[self.here])
        self.assertTrue(self.gone(self.connect()))
        self.logs.save({"skip": []})
        with mock.patch.object(streams, "EACH", 2):
            a, b = self.connect(), self.connect()
            self.until(lambda: self.logs.state()["info"]["connections"] == 2)
            self.assertTrue(self.gone(self.connect()))
        self.noted("it already has 2")
        a.close()
        self.until(lambda: self.logs.state()["info"]["connections"] == 1)
        b.sendall(b"<14>still here\n")
        self.arrives("still here")
        with mock.patch.object(streams, "MOST", 1):
            self.assertTrue(self.gone(self.connect()))
        self.monitor.store.write(("DELETE FROM device", ()))
        self.logs.looked = 0
        self.assertTrue(self.gone(self.connect()), "not in the list")

    def test_one_limit_for_both_ways(self):
        self.start()
        self.logs.per_minute = 5
        with mock.patch("time.time", lambda: 1.8e9):
            for _ in range(3):
                self.logs.arrived(b"<14>x", "127.0.0.1", 1.8e9)
            self.connect().sendall(b"<14>y\n" * 10)
            self.until(lambda: self.logs.seen["ignored"] == 8)
        self.assertEqual(self.logs.seen["accepted"], 5)

    def test_wrong_things(self):
        self.start()
        s = self.connect()
        s.sendall(b"\x16\x03\x01\x00\x05hello")
        self.assertTrue(self.gone(s))
        self.noted("sends with TLS to the port for TCP")
        s = self.connect()
        s.sendall(b"3 abcnonsense")
        self.assertTrue(self.gone(s))
        self.noted("cannot be divided")
        self.connect().sendall(b"<14>fine\n")
        self.until(lambda: "fine" in [r["text"] for r in self.logs.search()["lines"]])

    def test_a_port_that_is_taken(self):
        with socket.socket() as other:
            other.bind(("127.0.0.1", self.port))
            other.listen()
            self.start()
            self.assertEqual(self.logs.state()["status"], "problem")
            self.assertIn("receives on TCP port %d" % self.port, self.logs.state()["error"])
        self.logs.tick(None, time.time())
        self.assertEqual(self.logs.state()["status"], "healthy")


@unittest.skipUnless(x509, "needs the package cryptography")
class Tls(Base):
    @classmethod
    def setUpClass(cls):
        cls.cert, cls.key, cls.authority = certificate()

    def start(self, **more):
        self.logs.save(dict({"tls": True, "tls_port": self.port, "listen": "127.0.0.1", "cert": self.cert, "key": self.key}, **more))

    def client(self, trust=None, show=None, newest=None):
        c = ssl.create_default_context(cadata=trust or self.cert)
        if newest:
            c.maximum_version = newest
        if show:
            path = os.path.join(self.folder.name, "client.pem")
            with open(path, "w", encoding="ascii") as f:
                f.write(show[0] + show[1])
            c.load_cert_chain(path)
        s = c.wrap_socket(self.connect(), server_hostname="netmedic.example.com")
        self.addCleanup(s.close)
        return s

    def test_messages(self):
        self.start()
        self.assertEqual(self.logs.state()["text"], "Listening on TLS port %d" % self.port)
        long = b"<14>" + b"z" * 1500
        for newest in (ssl.TLSVersion.TLSv1_2, ssl.TLSVersion.TLSv1_3):
            with self.client(newest=newest) as s:
                self.assertEqual(s.version(), newest.name.replace("v1_", "v1."))
                s.sendall(b"".join(b"%d %s" % (len(m), m) for m in [b"<14>%s %d" % (newest.name.encode(), n) for n in range(30)] + [long]))
        self.until(lambda: self.logs.search()["total"] == 62)

    def test_the_last_message_is_not_lost(self):
        self.start()
        for n in range(20):
            s = self.client()
            s.sendall(b"<14>goodbye %d\n" % n)
            s.close()
        self.arrives(*["goodbye %d" % n for n in range(20)])

    def test_the_key_is_not_shown(self):
        self.start()
        with open(self.logs.path, encoding="utf-8") as f:
            stored = f.read()
        mark = self.key.splitlines()[1]
        self.assertNotIn(mark, stored)
        self.assertEqual(list(json.loads(stored)["key"]), ["sealed"])
        self.assertNotIn(mark, json.dumps(self.logs.view()))
        self.assertTrue(next(f for f in self.logs.view()["fields"] if f["key"] == "key")["set"])
        self.logs.save({"key": "", "days": 9})
        self.assertEqual(self.logs.set["key"], self.key.strip(), "empty keeps it")
        again = logs.Logs(self.links, self.ports)
        self.assertEqual((again.set["key"], again.on), (self.key.strip(), True))
        again.close()

    def test_backups(self):
        self.start()
        mark = self.key.splitlines()[1]
        plain = self.logs.for_backup(False)
        self.assertEqual(plain["left_out"], ["key"])
        self.assertNotIn(mark, json.dumps(plain))
        self.assertNotIn(mark, json.dumps(self.logs.for_backup(True, True)))
        self.assertEqual(self.logs.fitting(self.logs.for_backup(True, True)), (self.logs.set, []))
        self.logs.restore(plain)
        self.assertEqual((self.logs.set["key"], self.logs.set["tls"]), (self.key.strip(), True), "that of now stays")
        self.logs.forget()
        out, missing = self.logs.fitting(plain)
        self.assertEqual((out["tls"], missing), (False, ["key"]))
        self.assertEqual(self.logs.fitting({"key": {"sealed": "broken"}, "tls": True, "cert": self.cert})[1], ["key"])

    def test_a_lost_vault_leaves_udp_alone(self):
        udp = free()
        self.start(on=True, port=udp)
        self.logs.close()
        os.unlink(self.logs.vault.path)
        self.logs.load()
        self.logs.tick(None, time.time())
        d = self.logs.state()
        self.assertEqual((d["status"], d["text"]), ("problem", "Listening on UDP port %d" % udp))
        self.assertIn("TLS cannot be used", d["error"])

    def test_bad_settings(self):
        other = certificate()
        for change, words in (({"key": None}, "needs the certificate"), ({"key": other[1]}, "does not belong"), ({"key": "nonsense"}, "cannot be read"), ({"key": certificate(password=b"Example1")[1]}, "protected with a password"),
                              ({"tcp": True, "tcp_port": self.port}, "same port"), ({"clients": "nonsense"}, "cannot be read"), ({"cert": "nonsense"}, "cannot be read")):
            with self.assertRaises(UserError) as e:
                self.start(**change)
            self.assertIn(words, str(e.exception))
        self.assertFalse(self.logs.on, "nothing was stored")

    def test_who_is_refused(self):
        self.start()
        self.assertRaises(ssl.SSLCertVerificationError, self.client, certificate()[0])
        self.noted("does not trust the certificate of NetMedic")
        s = self.connect()
        s.sendall(b"<14>not encrypted\n")
        self.gone(s)
        self.noted("it sends without encryption")
        with mock.patch.object(streams, "HANDSHAKE", 0.3):
            self.assertTrue(self.gone(self.connect()))
        self.noted("did not set up the encryption in time")
        self.assertEqual(self.logs.search()["total"], 0)

    def test_certificates_of_senders(self):
        ca = certificate("Example authority")
        self.start(clients=ca[0])
        for show in (None, certificate("switch", by=certificate("Another one")[2])):
            try:
                with self.client(show=show) as s:
                    s.sendall(b"<14>refused\n")
                    self.gone(s)
            except OSError:
                pass
        self.noted("it showed no certificate")
        self.noted("not from the authority in the settings")
        self.client(show=certificate("switch", by=ca[2])).sendall(b"<14>accepted\n")
        self.arrives("accepted")

    def test_a_certificate_that_ends(self):
        for days, status, words in ((20, "attention", "expires in"), (-1, "problem", "has expired")):
            cert, key, _ = certificate(days=days)
            self.start(cert=cert, key=key)
            self.assertEqual(self.logs.state()["status"], status)
            self.assertIn(words, self.logs.state()["error"])
        self.start()
        self.assertIsNone(self.logs.state()["error"])

    def test_tcp_goes_on_while_the_tls_port_is_taken(self):
        plain = free()
        with socket.socket() as other:
            other.bind(("127.0.0.1", self.port))
            other.listen()
            self.start(tcp=True, tcp_port=plain)
            thread = self.logs.streams.thread
            self.logs.tick(None, time.time())
            self.assertIs(self.logs.streams.thread, thread)
            self.assertEqual(self.logs.state()["text"], "Listening on TCP port %d" % plain)
        self.logs.tick(None, time.time())
        self.assertEqual(sorted(self.logs.streams.ports), ["TCP", "TLS"])


if __name__ == "__main__":
    unittest.main()
