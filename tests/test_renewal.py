import datetime as dt, json, os, sys, tempfile, unittest
from unittest import mock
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

class Files(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d, self.game = t.name, t.name + "/my game"
        self.server = r.Server({"server": "", "folder": self.d + "/it's a library"})
        self.server.library()
        with open(self.server.folder + "/a.b.json", "w") as f:
            json.dump({"id": "a.b", "name": "Game"}, f)
        for name, text in (("Data/one's.big", "one"), ("Data/deep er/two.big", "two"), ("three", "three"), ("._three", "x")):
            self.write(name, text)

    def write(self, name, text):
        path = os.path.join(self.game, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def keep(self):
        r.keep_files(self.server, "a.b", r.folder_files(self.game, "Game"))
        return self.server.files()["a.b"]

    def test_round_trip(self):
        with mock.patch.object(r, "CHUNK", 4):          # several parts
            files = self.keep()
        self.assertEqual(sorted(files), ["Game/Data/deep er/two.big", "Game/Data/one's.big", "Game/three"])
        self.assertEqual(list(self.server.library()), ["a.b"])      # the list of files is not taken for an app
        os.mkdir(self.d + "/out")
        self.server.get_files("a.b", sorted(files), files, self.d + "/out")
        self.assertEqual(open(self.d + "/out/Game/Data/one's.big").read(), "one")
        self.assertFalse(os.path.exists(self.server.folder + "/a.b.data.new"))
        with mock.patch.object(self.server, "put_files", side_effect=AssertionError("sent again")):
            os.utime(self.game + "/three", (1, 1))
            self.assertEqual(self.keep()["Game/three"][2], 1)

    def test_a_damaged_game_folder_does_not_lose_the_stored_files(self):
        self.keep()
        os.remove(self.game + "/three")
        self.write("Data/one's.big", "bad!")
        self.assertIn("Game/three", self.keep())
        self.assertEqual(open(self.server.folder + "/a.b.data.previous/Game/Data/one's.big").read(), "one")

    def test_damage_in_the_library_is_seen(self):
        files = self.keep()
        with open(self.server.folder + "/a.b.data/Game/three", "w") as f:
            f.write("THREE")
        os.mkdir(self.d + "/out")
        with self.assertRaisesRegex(r.Problem, "damaged"):
            self.server.get_files("a.b", ["Game/three"], files, self.d + "/out")

    def test_bad_input(self):
        for path in ("/etc/x", "../x", "a/../../x", "-x", "a\\b", "a//b"):
            with self.assertRaises(r.Problem):
                r.keep_files(self.server, "a.b", [(path, self.game + "/three")])
        with self.assertRaises(r.Problem):
            r.keep_files(self.server, "not.there", [("x", self.game + "/three")])
        with self.assertRaises(r.Problem):
            r.listed_files(["no tab here"])
        self.assertEqual(r.listed_files(["/a b\tc d\n"]), [("c d", "/a b")])

    def test_put_back(self):
        self.keep()
        phone = {"Game/three": 5, "Save/mine": 9}
        files = self.server.files()["a.b"]
        self.server.save_files("a.b", {**files, "\u00e9": [2, "", 0]})
        phone["e\u0301"] = 2                             # the same name, as a device spells it
        def devicectl(*a, **_):
            if a[1:3] == ("info", "files"):
                return {"files": [{"relativePath": "Documents/" + p, "metadata": {"size": s}} for p, s in phone.items()]}
            source, to = a[a.index("--source") + 1], a[a.index("--destination") + 1]
            for path, f in r.folder_files(source, to.partition("/")[2]):
                phone[path] = os.path.getsize(f)
            sent.append(to)
        sent = []
        with mock.patch.multiple(r, devicectl=devicectl, WORK=self.d + "/work", CHUNK=3, CONFIG=self.d + "/none"):
            r.put_back(self.server, "A", "Phone", {"id": "a.b", "name": "Game"})
            self.assertEqual((phone, sent), ({"Game/three": 5, "Save/mine": 9, "e\u0301": 2, "Game/Data/one's.big": 3, "Game/Data/deep er/two.big": 3}, ["Documents/Game"] * 2))
            r.put_back(self.server, "A", "Phone", {"id": "a.b", "name": "Game"})
            self.assertEqual(len(sent), 2)              # nothing is copied twice
        self.assertEqual(os.listdir(self.d + "/work"), [])

    def test_again(self):
        action = mock.Mock(side_effect=[r.Problem("busy"), r.Problem("busy"), 5])
        with mock.patch.object(r.time, "sleep"):
            self.assertEqual(r.again(action), 5)
            action.side_effect = r.Problem("gone")
            with self.assertRaises(r.Problem):
                r.again(action)

    def test_workplace(self):
        with mock.patch.multiple(r, WORK=self.d + "/caches", CONFIG=self.d + "/c.json"):
            for chosen, used in (("", "/caches"), (self.d + "/no such disk/w", "/caches"), (self.d + "/w", "/w")):
                r.save(r.CONFIG, {"work_folder": chosen})
                self.assertEqual(r.workplace(), self.d + used)

    def test_parts(self):
        self.assertEqual(r.parts([3, 3, 9, 1, 1], int, 6), [[3, 3], [9], [1, 1]])

class Snapshot(unittest.TestCase):
    def test_devices(self):
        meta = {"id": "com.example.app", "name": "App", "version": "1", "size": 5, "sha256": "0" * 64, "certificate_end": "2030-01-01T00:00:00"}
        app = {"bundleIdentifier": "com.example.app", "url": "file:///1/", "builtByDeveloper": True}
        other = {"bundleIdentifier": "com.example.other", "name": "Other", "url": "file:///2/", "builtByDeveloper": True}
        found = ({"com.example.app": app, "com.example.other": other}, {"com.example.app": dt.datetime(2029, 1, 1)})
        server = mock.Mock(place="this Mac", folder="/x")
        server.library.return_value = {"com.example.app": meta}
        server.files.return_value = {"com.example.app": {"a": [3, "", 0], "b": [4, "", 0]}}
        cfg = {**r.DEFAULTS, "ignored": ["B"]}
        with tempfile.TemporaryDirectory() as d, mock.patch.multiple(r, SNAPSHOT=d + "/s.json", newest_certificate=lambda: None,
                paired=lambda: [("A", "Phone"), ("B", "Tablet")], installed=mock.Mock(return_value=found), icon=lambda *_: "/i.png"):
            seen = r.snapshot(server, {}, cfg, checked=True)
            phone, tablet = seen["devices"]
            self.assertEqual((seen["library"][0]["files"], seen["library"][0]["icon"]), (7, "/i.png"))
            self.assertEqual([(a["name"], a["end"]) for a in phone["apps"]], [("App", "2029-01-01T00:00:00Z")])
            self.assertEqual(phone["others"], ["Other"])
            self.assertEqual((tablet["monitored"], tablet["apps"]), (False, []))
            r.installed.side_effect = r.Problem("away")
            again = r.snapshot(server, {}, cfg)
            self.assertFalse(again["devices"][0]["reachable"])
            self.assertEqual(again["devices"][0]["apps"], phone["apps"])     # what was seen last stays
            self.assertIsNotNone(again["last_check"])

    def test_watch(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.multiple(r, CONFIG=d + "/c.json", paired=lambda: [("A", "Phone")]):
            r.watch(dict(r.DEFAULTS), "A", False)
            cfg = r.load(r.CONFIG, r.DEFAULTS)
            self.assertFalse(r.monitored(cfg, "A"))
            r.watch(cfg, "A", True)
            self.assertTrue(r.monitored(r.load(r.CONFIG, r.DEFAULTS), "A"))
            with self.assertRaises(r.Problem):
                r.watch(cfg, "Z", False)

if __name__ == "__main__":
    unittest.main()
