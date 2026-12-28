import base64
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from test_web import Base
from netmedic import terminal as t
from netmedic.permissions import person
from netmedic.core import UserError


class Web(Base):
    def test_limits(self):
        path = "/api/terminal"
        def post(body, cookie=self.cookie):
            return self.call("POST", path, body, cookie)[:2]
        self.assertEqual(post({"action":"info"})[0], 400)
        self.assertEqual(post({}, None)[0], 401)
        self.assertEqual(self.call("POST","/api/settings",{"terminal":True},self.cookie)[0],200)
        self.assertEqual(post({"action":"guided","tool":"storage"})[0],200)
        self.assertEqual(post({"action":"guided","tool":"ping"})[0],200)
        self.assertEqual(post({"action":"guided","tool":"shell"})[0],400)
        self.assertEqual(post({"action":"open"})[0],400)
        self.assertEqual(self.call("POST","/api/accounts",dict(name="Sam",role="standard",password="Sam long password"),self.cookie)[0],200)
        sam = self.sign_in("Sam","Sam long password")
        self.assertEqual(post({"action":"guided","tool":"storage"},sam)[0],200)
        self.assertEqual(post({"action":"guided","tool":"ping","device":1},sam)[0],400)
        self.assertEqual(self.call("POST","/api/settings",{"terminal":True},sam)[0],403)


class SSH(unittest.TestCase):
    @unittest.skipUnless(os.access("/usr/bin/ssh-keygen", os.X_OK), "needs the OpenSSH client")        # not in the slim Python images
    def test_permissions(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(t,"ROOT",Path(folder)):
            profile=dict(name="demo",ip="172.16.64.5",device=23,operators=["Ada"],user="ops",port=22)
            def save():
                (t.ROOT/"profiles.json").write_text(json.dumps([profile]))
            save()
            admin=person("Ada","administrator")
            for who in (person("Sam","administrator"),person("Ada","technician"),person("Ada","administrator",sites=[0])):
                self.assertFalse(t.profiles(who,23,profile["ip"]))
            self.assertFalse(t.profiles(admin,24,profile["ip"]))
            self.assertFalse(t.profiles(admin,23,"172.16.64.6"))
            self.assertTrue(t.profiles(admin,23,profile["ip"]))
            (t.ROOT/"known_hosts").touch()
            with patch.object(t.kernel,"addresses",return_value=[]):
                for password in ("","test-only"):
                    key=t.ROOT/"demo.key"
                    subprocess.run(["ssh-keygen","-q","-t","ed25519","-f",str(key),"-N",password],check=True)
                    if password:
                        args=t.command(profile)
                        self.assertIn("-oStrictHostKeyChecking=yes",args)
                        self.assertEqual(args[-1],profile["ip"])
                    else:
                        with self.assertRaises(UserError): t.command(profile)
                    key.unlink()
                    (t.ROOT/"demo.key.pub").unlink()
            profile["user"]="root"
            save()
            self.assertFalse(t.profiles(admin,23,profile["ip"]))

    def test_pty(self):
        audit=[]
        with patch.object(t,"command",return_value=["/bin/cat"]):
            c=t.Client("one",{},audit.append)
        try:
            self.assertFalse(c.expired(c.start))
            self.assertTrue(c.expired(c.start+46))
            c.exchange("hello\r")
            time.sleep(.2)
            self.assertIn(b"hello",base64.b64decode(c.exchange("")["output"]))
        finally:
            c.close("closed")
        self.assertEqual(audit,["closed"])


if __name__=="__main__":
    unittest.main()
