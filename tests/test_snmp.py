#!/usr/bin/env python3
"""SNMP: the client, ports, health and traps, against simulated devices on 127.0.0.1."""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_devices as sim  # noqa: E402
from netmedic import snmp  # noqa: E402
from netmedic.ber import ber, ber_int  # noqa: E402

V2 = {"version": "2c", "community": "public"}
needs_library = unittest.skipUnless(snmp.Cipher, "the library cryptography is not installed")


def v3(name, **more):
    return dict(sim.USERS[name], version="3", **more)


class Client(unittest.TestCase):
    def setUp(self):
        self.mib = {"1.3.6.1.2.1.1.%d.0" % n: ("s", "value %d" % n) for n in range(1, 60)}
        self.agent = sim.Agent(self.mib)
        self.addCleanup(self.agent.close)

    def ask(self, access, timeout=0.3, tries=1):
        s = snmp.Snmp("127.0.0.1", access, self.agent.port, timeout, tries)
        self.addCleanup(s.sock.close)
        return s

    def fails(self, kind, access, **more):
        with self.assertRaises(snmp.SnmpError) as e:
            self.ask(access, **more).get("1.3.6.1.2.1.1.1.0")
        self.assertEqual(e.exception.kind, kind, e.exception)
        for secret in ("sign-in-secret", "encrypt-secret", "wrong-password"):
            self.assertNotIn(secret, str(e.exception))

    def test_keys_of_the_standard(self):
        """The examples of RFC 3414, appendix A.3."""
        engine = bytes(11) + b"\2"
        self.assertEqual(snmp._long_key("md5", "maplesyrup").hex(), "9faf3283884e92834ebc9847d8edd963")
        self.assertEqual(snmp.local_key("md5", "maplesyrup", engine).hex(), "526f5eed9fcce26f8964c2930787d82b")
        self.assertEqual(snmp._long_key("sha1", "maplesyrup").hex(), "9fb5cc0381497b3793528939ff788d5d79145211")
        self.assertEqual(snmp.local_key("sha", "maplesyrup", engine).hex(), "6695febc9288e36282235fc7151f128497b38f3f")

    def test_versions(self):
        for access in ({"version": "1", "community": "public"}, V2, v3("signed")) + ((v3("watcher"), v3("long"), v3("old")) if snmp.Cipher else ()):
            s = self.ask(access)
            self.assertEqual(s.get("1.3.6.1.2.1.1.1.0", "1.3.6.1.2.1.1.2.0"), {"1.3.6.1.2.1.1.1.0": b"value 1", "1.3.6.1.2.1.1.2.0": b"value 2"}, access)
            self.assertEqual(len(list(s.walk("1.3.6.1.2.1.1"))), 59, access)
            self.assertEqual({k: len(v) for k, v in s.columns("1.3.6.1.2.1.1.1", "1.3.6.1.2.1.1.59", "1.3.6.1.2.1.77").items()}, {"1.3.6.1.2.1.1.1": 1, "1.3.6.1.2.1.1.59": 1, "1.3.6.1.2.1.77": 0}, access)

    def test_what_is_wrong(self):
        self.fails("silent", dict(V2, community="wrong"))
        self.fails("user", v3("signed", user="nobody"))
        self.fails("password", v3("signed", auth_password="wrong-password"))
        self.fails("password", v3("signed", auth="sha256"))
        self.agent.versions = ("2c",)
        self.fails("silent", v3("signed"))
        self.agent.close()
        self.fails("closed", V2)

    @needs_library
    def test_what_is_wrong_with_the_encryption(self):
        self.fails("encryption", v3("watcher", priv_password="wrong-password"))
        self.fails("level", v3("watcher", priv=""))

    def test_without_the_library(self):
        old, snmp.Cipher = snmp.Cipher, None
        try:
            self.fails("encryption", v3("watcher"))
            self.assertTrue(self.ask(v3("signed")).get("1.3.6.1.2.1.1.1.0"))
        finally:
            snmp.Cipher = old

    def test_a_device_that_restarts(self):
        s = self.ask(v3("signed"))
        s.get("1.3.6.1.2.1.1.1.0")
        self.agent.boots, self.agent.started = 4, time.monotonic()
        self.assertTrue(s.get("1.3.6.1.2.1.1.1.0"), "the new clock is learned")
        self.agent.engine = b"\x80\x00\x1f\x88\x04new"
        self.assertTrue(s.get("1.3.6.1.2.1.1.1.0"), "and a new identity")

    def test_answers_of_others_do_not_count(self):
        """An answer that is not signed, although the request was, is not believed."""
        real = self.agent.answer

        def forged(data):
            m = snmp.read_message(data)
            if m["engine"] != self.agent.engine:
                return real(data)
            pdu = ber(snmp.RESPONSE, ber_int(m["id"]) + ber_int(0) + ber_int(0) + ber(0x30, ber(0x30, snmp.ber_oid("1.3.6.1.2.1.1.1.0") + ber(4, b"forged"))))
            return snmp.message3(m["id"], {"user": "signed"}, (None, None), self.agent.engine, self.agent.boots, 1000, pdu, False)
        self.agent.answer = forged
        self.fails("silent", v3("signed"))

    def test_an_old_answer_does_not_count(self):
        s = self.ask(v3("signed"))
        s.get("1.3.6.1.2.1.1.1.0")
        self.agent.started += 400                          # the clock of the answer is 400 seconds behind
        real = self.agent.answer
        self.agent.answer = lambda data: snmp.message3(snmp.read_message(data)["id"], v3("signed"), s.keys, self.agent.engine, 3, 600, self.agent.reply(*snmp.opened(snmp.read_message(data), None)[2]), False) if snmp.read_message(data)["engine"] else real(data)
        with self.assertRaises(snmp.SnmpError):
            s.get("1.3.6.1.2.1.1.1.0")

    def test_difficult_devices(self):
        s = self.ask(V2)
        self.agent.singles = True
        self.assertEqual(len(s.columns("1.3.6.1.2.1.1.1", "1.3.6.1.2.1.1.2")["1.3.6.1.2.1.1.2"]), 1)
        self.agent.reply = lambda tag, body, first=False: sim.Agent.reply(self.agent, snmp.GET, ber_int(int.from_bytes(body[2:2 + body[1]], "big")) + ber_int(0) + ber_int(0) + ber(0x30, ber(0x30, snmp.ber_oid("1.3.6.1.2.1.1.1.0") + b"\x05\x00")))
        self.assertLess(len(list(s.walk("1.3.6.1.2.1.1"))), 3, "a device that always answers the same does not make an endless loop")

    def test_never_writes(self):
        with open(snmp.__file__) as f:
            self.assertNotIn("0xA3", f.read(), "there is no way to send a SetRequest")

    def test_values(self):
        self.assertEqual(snmp.text(b"\x00\x1b\x54"), "00:1b:54")
        self.assertEqual(snmp.text(b"Uplink\0"), "Uplink")
        self.assertEqual(snmp.text(7), 7)
        self.assertEqual(snmp.oid_text(snmp.ber_oid("2.999.3")[2:]), "2.999.3")
        for junk in (b"", b"\x30", b"\x30\x03\x02\x01\x03", os.urandom(200), b"\x30\x82\xff\xff"):
            self.assertRaises(ValueError, snmp.read_message, junk)


if __name__ == "__main__":
    unittest.main()
