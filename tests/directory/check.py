#!/usr/bin/env python3
"""NetMedic against real directory servers: an Active Directory domain controller (Samba) and OpenLDAP. Started by directory.sh."""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from netmedic import directory, ldap  # noqa: E402
from netmedic.core import UserError  # noqa: E402

P = "Test-only-7531"
known = {"standard", "technician", "administrator"}.__contains__


def read(path):
    with open(path) as f:
        return f.read()


class Common:
    def settings(self, **more):
        return directory.clean(dict(self.CONFIG, on=True, ca=read(self.CA), **more), directory.EMPTY, known)

    def why(self, name, password=P, **more):
        with self.assertRaises(directory.Refused) as e:
            directory.Directory(self.settings(**more)).check(name, password)
        return str(e.exception)

    def role(self, name, password=P, **more):
        return directory.Directory(self.settings(**more)).check(name, password)["role"]

    def test_wrong_names_and_passwords(self):
        self.assertEqual(self.why("sam", "wrong"), "Wrong password")
        self.assertEqual(self.why("sam", ""), "No password")
        for name in ("nobody", "*", "sa*", "sam)(objectClass=*", "sam\\2a", "*)(uid=*))(|(uid=*", " ", "sam\x00", "x" * 300):
            self.assertEqual(self.why(name), "Unknown name", name)

    def test_no_way_without_a_checked_and_encrypted_connection(self):
        d = directory.Directory(dict(self.settings(), ca=""))
        with self.assertRaisesRegex(ldap.Unreachable, "authority that is not known"):
            d.check("sam", P)
        with self.assertRaisesRegex(ldap.Unreachable, "another name|cannot be found"):
            directory.Directory(self.settings(servers=[self.ADDRESS()])).check("sam", P)
        plain = ldap.Ldap.__new__(ldap.Ldap)
        plain.sock, plain.host = object(), "x"
        self.assertRaisesRegex(UserError, "never sent without encryption", plain.bind, "sam", P)

    def test_starttls(self):
        self.assertEqual(self.role("sam", security="starttls"), "technician")

    def test_the_next_server_is_used(self):
        host = self.CONFIG["servers"][0]
        began = time.monotonic()
        self.assertEqual(self.role("sam", servers=["missing.example.test", host + ":1", host]), "technician")
        self.assertLess(time.monotonic() - began, 15)
        began = time.monotonic()
        self.assertEqual(self.role("sam", servers=["missing.example.test", host + ":1", host]), "technician")
        self.assertLess(time.monotonic() - began, 3)                                       # those that failed are asked last now
        with self.assertRaises(ldap.Unreachable):
            self.role("sam", servers=[host + ":1"])

    def test_the_test_for_administrators(self):
        steps = directory.Directory(self.settings()).try_out("sam")
        self.assertTrue(all(s["ok"] for s in steps), steps)
        self.assertEqual(steps[-1]["role"], "technician")
        steps = directory.Directory(self.settings(user=self.CONFIG["user"], password="wrong")).try_out()
        self.assertIn("The directory refuses the account that NetMedic uses: wrong", steps[-1]["text"])
        steps = directory.Directory(self.settings(groups=[{"dn": "CN=missing," + self.CONFIG["base"], "role": "standard"}])).try_out("sam")
        self.assertEqual([s["ok"] for s in steps][-2:], [False, False])
        self.assertIn("Not in a group".lower(), steps[-1]["text"].lower())
        steps = directory.Directory(self.settings(base="DC=wrong,DC=test")).try_out()
        self.assertFalse(steps[-1]["ok"])

    def test_checked_again_without_a_password(self):
        d = directory.Directory(self.settings())
        got = d.check("sam", P)
        with d.reader() as c:
            self.assertEqual({k: v for k, v in d.again(c, got["dn"], "sam").items() if k != "checked"}, {k: v for k, v in got.items() if k != "checked"})
            with self.assertRaisesRegex(directory.Refused, "no longer exists"):
                d.again(c, got["dn"].replace("am", "amx", 1) if "am" in got["dn"] else "x", "sam")


class ActiveDirectory(Common, unittest.TestCase):
    CA, OU = "/tls-ad/ca.pem", "CN=Users,DC=corp,DC=example,DC=test"
    CONFIG = {"kind": "ad", "servers": ["dc1.corp.example.test"], "user": "netmedic-reader@corp.example.test", "password": P, "base": "DC=corp,DC=example,DC=test",
              "groups": [{"dn": "CN=Network-Admins," + OU, "role": "administrator"}, {"dn": "CN=IT-Support," + OU, "role": "technician"}]}

    @staticmethod
    def ADDRESS():
        import socket
        return socket.gethostbyname("dc1.corp.example.test")

    def test_who_gets_which_role(self):
        d = directory.Directory(self.settings())
        for name in ("sam", "SAM", "CORP\\sam", "sam@corp.example.test", " sam "):
            got = d.check(name, P)
            self.assertEqual((got["name"], got["role"], got["label"]), ("sam@corp.example.test", "technician", "Sam Miller"))          # through three groups
        self.assertEqual(self.role("tess"), "administrator")                               # in both groups: the first of the list counts
        self.assertEqual(self.role("o'neil"), "technician")
        self.assertEqual(self.why("olga"), "Not in a group that has a role")
        self.assertEqual(self.role("olga", groups=[{"dn": "cn=domain users, cn=users,dc=corp,dc=example,dc=test", "role": "standard", "sites": [2]}]), "standard")          # the primary group
        self.assertEqual(self.why("olga", groups=[{"dn": "CN=Newsletter," + self.OU, "role": "standard"}]), "Not in a group that has a role")

    def test_closed_accounts(self):
        self.assertEqual(self.why("dora"), "The account is disabled")
        self.assertEqual(self.why("emil"), "The account has ended")
        self.assertEqual(self.why("mara"), "The password has to be changed first")
        self.assertEqual(self.why("dc1$"), "Unknown name")                                 # a computer is nobody

    def test_a_distribution_group_is_explained(self):
        steps = directory.Directory(self.settings(groups=[{"dn": "CN=Newsletter," + self.OU, "role": "standard"}])).try_out()
        self.assertIn("distribution group", steps[-1]["text"])


class OpenLdap(Common, unittest.TestCase):
    CA, G = "/tls-ldap/ca.pem", ",ou=groups,dc=example,dc=test"
    CONFIG = {"kind": "ldap", "servers": ["ldap1.example.test"], "user": "cn=reader,dc=example,dc=test", "password": P, "base": "dc=example,dc=test",
              "groups": [{"dn": "cn=unix-admins" + G, "role": "administrator"}, {"dn": "cn=support" + G, "role": "technician"}]}

    @staticmethod
    def ADDRESS():
        import socket
        return socket.gethostbyname("ldap1.example.test")

    def test_who_gets_which_role(self):
        got = directory.Directory(self.settings()).check("sam", P)
        self.assertEqual((got["name"], got["role"]), ("sam@example.test", "technician"))   # support <- middle <- inner <- sam
        self.assertEqual(self.role("tess"), "administrator")                               # memberUid
        self.assertEqual(self.role("tess", groups=[{"dn": "cn=staff" + self.G, "role": "standard"}]), "standard")          # the primary group
        self.assertEqual(self.why("olga"), "Not in a group that has a role")               # her groups go round in circles
        self.assertEqual(self.role("olga", groups=[{"dn": "cn=loop-b" + self.G, "role": "standard"}, {"dn": "cn=ring" + self.G, "role": "technician"}]), "technician")
        self.assertEqual(self.why("emil"), "The account has ended")
        self.assertEqual(self.role("sam@mail.example.test", login="mail"), "technician")
        self.assertEqual(self.why("star*"), "Not in a group that has a role")              # a star in a name is only a star, and nobody gets the groups of others with the same primary group

    def test_without_an_account_nothing_can_be_read_here(self):
        with self.assertRaises(UserError):
            directory.Directory(self.settings(user="", password="")).check("sam", P)


if __name__ == "__main__":
    unittest.main()
