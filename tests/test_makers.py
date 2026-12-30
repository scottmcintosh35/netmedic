#!/usr/bin/env python3
"""The manufacturer of a network card, from the lists that come with NetMedic. Nothing is sent anywhere."""
import os
import shutil
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from netmedic import kernel, makers  # noqa: E402
from netmedic.core import UserError  # noqa: E402

NOW = 1900000000.0


def sheet(kind, digits, n=20001, first="Example Maker"):
    """A list as the IEEE writes it."""
    return ("Registry,Assignment,Organization Name,Organization Address\r\n" + "".join('%s,%0*X,"%s, Inc.","1 Example Street"\r\n' % (kind, digits, 0x000100 + i, first if not i else "Maker %d" % i) for i in range(n))).encode()


class Makers(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="netmedic-makers-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.addCleanup(makers.use, None)
        makers.use(self.dir)

    def test_any_way_of_writing(self):
        want = makers.name("00:00:0c:12:34:56")
        self.assertIn("Cisco", want)
        for text in ("00-00-0C-12-34-56", "0000.0c12.3456", "00000C123456"):
            self.assertEqual(makers.name(text), want)
        for bad in ("", None, "00:00:0c", "printer", "00:00:0c:12:34:5g"):
            self.assertEqual(makers.find(bad)["state"], "bad")

    def test_the_longest_block_wins(self):
        names = makers._load()[1]
        small = next(p for p in names if len(p) == 9 and names[p] != "Private" and not int(p[1], 16) & 3)
        f = makers.find(small + "123")
        self.assertEqual((f["name"], f["list"], f["prefix"]), (names[small], "MA-S", small))
        middle = next(p for p in names if len(p) == 7 and names[p] != "Private" and not int(p[1], 16) & 3 and p + "00" not in names)
        self.assertEqual(makers.find(middle + "00123")["list"], "MA-M")

    def test_made_up_is_not_unknown(self):
        self.assertEqual(makers.words("02:00:5e:00:53:01"), "Randomized address")
        self.assertEqual(makers.words("fa:16:3e:00:53:01"), "Randomized address")
        self.assertEqual(makers.find("01:00:5e:00:00:01")["state"], "group")
        names = makers._load()[1]
        free = next("%06x" % n for n in range(0x100000, 0x200000, 4) if not n >> 16 & 3 and "%06x" % n not in names)
        self.assertEqual(makers.words(free + "123456"), "Unknown manufacturer")
        self.assertEqual(kernel.vendor("02:00:5e:00:53:01"), "(locally administered)")
        self.assertIsNone(kernel.vendor(free + "123456"))

    def test_newer_lists_and_back(self):
        first = makers.info()
        self.assertEqual(first["source"], "included")
        self.assertGreater(first["count"]["MA-L"], 30000)
        d = makers.bring(makers.read(sheet("MA-L", 6)), NOW)
        self.assertEqual((d["source"], d["count"]["MA-L"], d["count"]["MA-S"]), ("updated", 20001, first["count"]["MA-S"]))
        self.assertEqual(makers.name("00:01:00:00:00:01"), "Example Maker, Inc.")
        makers.use(self.dir)
        self.assertEqual(makers.info()["source"], "updated", "also after a restart")
        self.assertEqual(makers.back()["source"], "included")
        self.assertNotEqual(makers.name("00:01:00:00:00:01"), "Example Maker, Inc.")

    def test_wrong_files_are_refused(self):
        for raw in (b"", b"PK\x03\x04", b"a,b\n1,2\n", sheet("MA-L", 6, 50), b"\xff\xfe\x00"):
            self.assertRaises(UserError, makers.read, raw)
        self.assertEqual(makers.info()["source"], "included")

    def test_a_damaged_own_list_is_ignored(self):
        with open(os.path.join(self.dir, makers.FILE), "wb") as f:
            f.write(b"damaged")
        makers.use(self.dir)
        self.assertEqual(makers.info()["source"], "included")

    def test_a_download_sends_no_address(self):
        asked = []
        kinds = {"/oui/oui.csv": ("MA-L", 6), "/oui28/mam.csv": ("MA-M", 7), "/oui36/oui36.csv": ("MA-S", 9)}
        makers.name("00:00:0c:12:34:56")
        d = makers.download(NOW, lambda path: asked.append(path) or sheet(*kinds[path]))
        self.assertEqual((sorted(asked), d["source"]), (sorted(kinds), "updated"))

    def test_it_is_fast(self):
        makers.name("00:00:0c:12:34:56")
        start = time.time()
        for n in range(20000):
            makers.words("00:00:0c:00:%02x:%02x" % (n >> 8, n & 255))
        self.assertLess(time.time() - start, 3)


if __name__ == "__main__":
    unittest.main()
