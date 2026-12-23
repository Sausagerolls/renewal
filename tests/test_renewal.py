import datetime as dt, os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import renewal as r

TEAM, PHONE = "ABCDE12345", "00000000-0000000000000000"

def profile(app="*", **more):
    e = {"application-identifier": TEAM + "." + app, "get-task-allow": True, "keychain-access-groups": [TEAM + ".*"]}
    e.update(more)
    return {"TeamIdentifier": [TEAM], "ProvisionedDevices": [PHONE], "Entitlements": e}

class Covers(unittest.TestCase):
    def check(self, p, wanted, bundle="com.example.app", device=PHONE):
        return r.covers(p, TEAM, bundle, device, wanted)

    def test_app_id(self):
        self.assertTrue(self.check(profile(), {}))
        self.assertTrue(self.check(profile("com.example.app"), {}))
        self.assertFalse(self.check(profile("com.example.other"), {}))

    def test_device(self):
        self.assertFalse(self.check(profile(), {}, device="another"))

    def test_permissions(self):
        cloud = {"com.apple.developer.icloud-container-identifiers": ["iCloud.a"]}
        self.assertFalse(self.check(profile(), cloud))
        self.assertTrue(self.check(profile(**cloud), cloud))
        self.assertFalse(self.check(profile(**{"com.apple.developer.icloud-container-identifiers": ["iCloud.b"]}), cloud))
        self.assertTrue(self.check(profile(**{"com.apple.developer.icloud-services": "*"}), {"com.apple.developer.icloud-services": ["CloudDocuments"]}))
        self.assertTrue(self.check(profile(), {"keychain-access-groups": [TEAM + ".com.example.app"]}))

class Library(unittest.TestCase):
    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            r.WORK = d
            server = r.Server({"server": "", "folder": os.path.join(d, "it's a library")})
            self.assertEqual(server.library(), {})
            for content in (b"one", b"two"):
                with open(d + "/a.ipa", "wb") as f:
                    f.write(content)
                meta = {"id": "com.example.app", "name": "Jo's app", "sha256": r.sha(d + "/a.ipa"), "unpacked": 3}
                server.upload(d + "/a.ipa", meta)
            self.assertEqual(server.library(), {"com.example.app": meta})
            server.download(meta, d + "/b.ipa")
            self.assertEqual(open(d + "/b.ipa", "rb").read(), b"two")
            self.assertEqual(open(server.folder + "/com.example.app.previous.ipa", "rb").read(), b"one")
            with self.assertRaises(r.Problem):
                server.download({**meta, "sha256": "0"}, d + "/c.ipa")

if __name__ == "__main__":
    unittest.main()
