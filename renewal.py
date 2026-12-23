#!/usr/bin/python3
"""Renewal: keeps your own iOS apps from expiring.

IPAs live in a folder on this Mac or on a server, which is reached over SSH. When an app is about to
expire, it is signed again with a fresh profile and installed over the old copy, which keeps its data.
The library can also hold the files an app needs, such as a game's, to install both on a device again.

Copyright (c) 2026 Jake Watts. MIT licence, see LICENSE.
"""
import argparse, base64, contextlib, datetime as dt, fcntl, fnmatch, glob, hashlib, json, os, plistlib
import re, shlex, shutil, subprocess, sys, tarfile, tempfile, time, unicodedata
from concurrent.futures import ThreadPoolExecutor

HOME = os.path.expanduser("~")
SUPPORT = os.path.join(HOME, "Library/Application Support/Renewal")
WORK = os.path.join(HOME, "Library/Caches/Renewal")
LOG = os.path.join(HOME, "Library/Logs/Renewal.log")
CONFIG, STATE = os.path.join(SUPPORT, "config.json"), os.path.join(SUPPORT, "state.json")
SNAPSHOT = os.path.join(SUPPORT, "status.json")      # what the app shows
ICONS = os.path.join(SUPPORT, "icons")
CHUNK = 1_000_000_000                                # game files travel in parts of about this size
PROFILES = ("Library/Developer/Xcode/UserData/Provisioning Profiles", "Library/MobileDevice/Provisioning Profiles")
DEFAULTS = {
    "server": "",           # user@host, reached with an SSH key. Empty: keep the IPAs on this Mac
    "folder": os.path.join(SUPPORT, "library"),
    "devices": [],          # UDIDs to look after. Empty: every paired iPhone and iPad
    "ignored": [],          # UDIDs to leave alone
    "renew_days": 30,       # renew when this many days are left
    "force_days": 7,        # with this many days left, renew even if the app is open
    "certificate_days": 45, # warn about the signing certificate this early
    "store_files": None,    # keep the game files that build scripts offer. None: only if the library is on a server
    "work_folder": "",      # where apps and game files are unpacked, on a Mac disk. Empty, or not there: ~/Library/Caches/Renewal
}


class Problem(Exception):
    pass


# --- small helpers -----------------------------------------------------------
def now():
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None, microsecond=0)

def parse(text):
    return dt.datetime.strptime(text[:19], "%Y-%m-%dT%H:%M:%S")

def days(when):
    return (when - now()).days

def say(text):
    print(text, flush=True)

def load(path, default):
    try:
        with open(path) as f:
            return {**default, **json.load(f)}
    except FileNotFoundError:
        return dict(default)

def save(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".new", "w") as f:
        json.dump(data, f, indent=2, sort_keys=True)
    os.replace(path + ".new", path)

def run(*cmd, **kw):
    kw.setdefault("timeout", 900)
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)
    except subprocess.TimeoutExpired:
        raise Problem("%s took too long" % os.path.basename(cmd[0]))
    if r.returncode:
        lines = (r.stdout + b"\n" + r.stderr).decode(errors="replace").strip().splitlines()
        errors = [l.strip() for l in lines if "error:" in l.lower()] or lines[-1:]
        raise Problem("%s failed: %s" % (os.path.basename(cmd[0]), " / ".join(errors[:3]) or "no message"))
    return r.stdout

def notify(state, text):
    """Shows a notification. The same text is repeated at most every three days."""
    say("NOTE: " + text)
    sent = state.setdefault("notified", {})
    if text in sent and now() - parse(sent[text]) < dt.timedelta(days=3):
        return
    state["notified"] = {k: v for k, v in sent.items() if now() - parse(v) < dt.timedelta(days=30)}
    state["notified"][text] = now().isoformat()
    subprocess.run(["osascript", "-e", "on run a", "-e", 'display notification (item 1 of a) with title "Renewal"',
                    "-e", "end run", text], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

def workplace():
    """The folder to unpack in: work_folder if its disk is there and can be used, else the caches."""
    chosen = load(CONFIG, DEFAULTS)["work_folder"]
    for folder in filter(None, (chosen and os.path.isdir(os.path.dirname(chosen.rstrip("/"))) and chosen, WORK)):
        try:
            os.makedirs(folder, exist_ok=True)
            tempfile.TemporaryFile(dir=folder).close()
            return folder
        except OSError:
            pass
    raise Problem("%s cannot be written to" % WORK)

@contextlib.contextmanager
def workdir():
    path = tempfile.mkdtemp(dir=workplace())
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)

class Hashing:
    """A file that is hashed while it is read."""
    def __init__(self, file):
        self.file, self.hash = file, hashlib.sha256()

    def read(self, n=-1):
        block = self.file.read(n)
        self.hash.update(block)
        return block

def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# --- server ------------------------------------------------------------------
class Server:
    def __init__(self, cfg):
        self.host, self.folder = cfg["server"], cfg["folder"]

    @property
    def place(self):
        return self.host or "this Mac"

    def command(self, text):
        if not self.host:
            return ["/bin/sh", "-c", text]
        return ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15", self.host, text]

    def sh(self, text, **kw):
        return run(*self.command(text), **kw)

    def path(self, name):
        return shlex.quote(self.folder + "/" + name)

    def library(self):
        out = self.sh("mkdir -p %s && cd %s && for f in *.json; do [ -f \"$f\" ] && cat \"$f\" && echo; done; true"
                       % (shlex.quote(self.folder), shlex.quote(self.folder))).decode()
        return {a["id"]: a for a in map(json.loads, filter(str.strip, out.splitlines()))}

    def upload(self, ipa, meta):
        name = meta["id"]
        ipa_path, part, old, info = (self.path(name + s) for s in (".ipa", ".ipa.part", ".previous.ipa", ".json"))
        with open(ipa, "rb") as f:
            self.sh("mkdir -p %s && cat > %s" % (shlex.quote(self.folder), part), stdin=f, timeout=3600)
        got = self.sh("sha256sum {0} 2>/dev/null || shasum -a 256 {0}".format(part), timeout=3600).decode().split()[0]
        if got != meta["sha256"]:
            raise Problem("the upload of %s was damaged" % meta["name"])
        self.sh("if [ -f {0} ]; then mv {0} {1}; fi; mv {2} {0} && printf %s {3} > {4}".format(
            ipa_path, old, part, shlex.quote(json.dumps(meta)), info))

    def download(self, meta, dest):
        if shutil.disk_usage(os.path.dirname(dest)).free < meta["unpacked"] * 3 + 500_000_000:
            raise Problem("not enough free space on this Mac to renew %s" % meta["name"])
        with open(dest, "wb") as f:
            r = subprocess.run(self.command("cat " + self.path(meta["id"] + ".ipa")), stdout=f, stderr=subprocess.PIPE)
        if r.returncode or sha(dest) != meta["sha256"]:
            raise Problem("the download of %s failed or was damaged" % meta["name"])

    # An app's game files are in <id>.data, with the paths they have in the app's Documents folder. <id>.files lists them.
    def files(self):
        """The stored game files: app id -> {path: [size, sha256, date]}."""
        out = self.sh("cd %s && for f in *.files; do [ -f \"$f\" ] && cat \"$f\" && echo; done; true" % shlex.quote(self.folder)).decode()
        return {a["id"]: a["files"] for a in map(json.loads, filter(str.strip, out.splitlines()))}

    def free(self):
        return int(self.sh("df -Pk %s | tail -1" % shlex.quote(self.folder)).decode().rsplit("%", 1)[0].split()[-2]) * 1024

    def put_files(self, bundle_id, batch, files):
        """Stores [(path, source)] and adds them to `files`. A file that is replaced moves to <id>.data.previous."""
        names = "new=%s home=%s old=%s; " % tuple(self.path(bundle_id + s) for s in (".data.new", ".data", ".data.previous"))
        added = {}
        with tempfile.TemporaryFile() as errors:
            p = subprocess.Popen(self.command(names + 'rm -rf "$new" && mkdir -p "$new" "$home" && tar -xof - -C "$new"'),
                                 stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=errors)
            try:
                with p.stdin, tarfile.open(fileobj=p.stdin, mode="w|", format=tarfile.GNU_FORMAT) as tar:
                    for path, source in batch:
                        with open(source, "rb") as f:
                            item, data, stat = tarfile.TarInfo(path), Hashing(f), os.fstat(f.fileno())
                            item.size, item.mtime = stat.st_size, int(stat.st_mtime)
                            tar.addfile(item, data)
                        added[path] = [item.size, data.hash.hexdigest(), item.mtime]
            except BrokenPipeError:
                pass
            except BaseException:
                p.kill()
                raise
            finally:
                code = p.wait()
            if code or len(added) != len(batch):
                errors.seek(0)
                raise Problem("the game files could not be stored: %s" % (errors.read().decode(errors="replace").strip().splitlines() or ["the connection was lost"])[-1])
        out = self.sh(names + 'cd "$new" && if command -v sha256sum >/dev/null; then s=sha256sum; else s="shasum -a 256"; fi; find . -type f -exec $s {} +', timeout=3600)
        got = {line[68:]: line[:64] for line in out.decode().splitlines()}      # "<hash>  ./<path>"
        if got != {path: entry[1] for path, entry in added.items()}:
            raise Problem("the upload of the game files was damaged. Try again")
        self.sh(names + """cd "$new" && find . -type f | while IFS= read -r f; do
            d=$(dirname "$f"); mkdir -p "$home/$d"
            if [ -f "$home/$f" ]; then mkdir -p "$old/$d" && mv -f "$home/$f" "$old/$f" || exit 1; fi
            mv "$f" "$home/$f" || exit 1
            done && rm -rf "$new" """, timeout=3600)
        files.update(added)
        self.save_files(bundle_id, files)

    def save_files(self, bundle_id, files):
        self.sh("cat > {0}.part && mv {0}.part {0}".format(self.path(bundle_id + ".files")), input=json.dumps({"id": bundle_id, "files": files}).encode())

    def get_files(self, bundle_id, names, files, dest):
        with tempfile.TemporaryFile() as listing:
            listing.write("".join("./%s\n" % n for n in names).encode())
            listing.seek(0)
            sender = subprocess.Popen(self.command("tar -cf - -C %s -T -" % self.path(bundle_id + ".data")), stdin=listing, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            taker = subprocess.run(["tar", "-xf", "-", "-C", dest], stdin=sender.stdout, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            sender.stdout.close()
            sent = sender.wait()
        for n in names:
            path = os.path.join(dest, n)
            if not os.path.isfile(path) or sha(path) != files[n][1]:
                raise Problem("the stored copy of %s is %s" % (n, "damaged" if os.path.isfile(path) and not (sent or taker.returncode) else "missing, or the connection was lost"))


# --- devices -----------------------------------------------------------------
def devicectl(*args, timeout=90):
    with tempfile.NamedTemporaryFile(suffix=".json") as f:
        run("xcrun", "devicectl", *args, "--timeout", str(timeout), "--json-output", f.name, timeout=timeout + 30)
        return json.load(open(f.name)).get("result", {})

def paired():
    found = []
    for d in devicectl("list", "devices")["devices"]:
        hw = d.get("hardwareProperties", {})
        if hw.get("reality") == "physical" and d["connectionProperties"].get("pairingState") == "paired":
            found.append((hw["udid"], d["deviceProperties"].get("name", hw["udid"])))
    return found

def monitored(cfg, udid):
    return udid not in cfg["ignored"] and (not cfg["devices"] or udid in cfg["devices"])

def devices(cfg):
    return [d for d in paired() if monitored(cfg, d[0])]

def installed(udid):
    """The apps on a device and the date each app's newest profile runs out."""
    apps = {a["bundleIdentifier"]: a for a in devicectl("device", "info", "apps", "--device", udid)["apps"]}
    ends = {}
    for p in devicectl("device", "profile", "list", "--device", udid, "--type", "provisioning").get("provisioningProfiles", []):
        name, end = p["name"].rsplit(": ", 1)[-1], parse(p["expirationDate"])
        ends[name] = max(end, ends.get(name, end))
    return apps, ends

def is_open(udid, app):
    here = app["url"].rstrip("/") + "/"
    return any(p.get("executable", "").startswith(here)
               for p in devicectl("device", "info", "processes", "--device", udid).get("runningProcesses", []))


# --- signing -----------------------------------------------------------------
def info(app):
    with open(os.path.join(app, "Info.plist"), "rb") as f:
        return plistlib.load(f)

def entitlements(bundle):
    out = run("codesign", "-d", "--entitlements", "-", "--xml", bundle)
    return plistlib.loads(out) if out.strip() else {}

def certificate_end(der):
    text = run("openssl", "x509", "-inform", "DER", "-noout", "-enddate", input=der).decode().strip().split("=", 1)[1]
    return dt.datetime.strptime(" ".join(text.split()), "%b %d %H:%M:%S %Y GMT")

def signer_end(app):
    with tempfile.TemporaryDirectory() as d:
        run("codesign", "-d", "--extract-certificates=" + os.path.join(d, "c"), app)
        with open(os.path.join(d, "c0"), "rb") as f:
            return certificate_end(f.read())

def identities():
    """Development certificates in the keychain that can sign: hash -> name."""
    out = run("security", "find-identity", "-v", "-p", "codesigning").decode()
    return {h: n for h, n in re.findall(r'([0-9A-F]{40}) "([^"]+)"', out) if n.startswith(("Apple Development", "iPhone Developer"))}

def read_profile(path):
    try:
        return plistlib.loads(run("security", "cms", "-D", "-i", path))
    except Exception:
        return None

def covers(profile, team, bundle_id, udid, wanted):
    e = profile.get("Entitlements", {})
    if team not in profile.get("TeamIdentifier", []) or not e.get("get-task-allow") or udid not in profile.get("ProvisionedDevices", []):
        return False
    if not fnmatch.fnmatchcase(team + "." + bundle_id, e.get("application-identifier", "")):
        return False
    def allowed(have, want):
        if have == "*" or have == want:
            return True
        if isinstance(have, str) and isinstance(want, str):
            return fnmatch.fnmatchcase(want, have)
        if isinstance(want, list):
            return isinstance(have, list) and all(any(allowed(h, w) for h in have) for w in want)
        return isinstance(have, list) and any(allowed(h, want) for h in have)
    skip = ("application-identifier", "get-task-allow", "aps-environment", "com.apple.developer.icloud-container-environment")
    return all(k in e and (k in skip or allowed(e[k], v)) for k, v in wanted.items())

def find_profile(team, bundle_id, udid, wanted):
    """The best profile on this Mac: (end date, path, certificate hash, contents)."""
    have, best = identities(), None
    for folder in PROFILES:
        for path in glob.glob(os.path.join(HOME, folder, "*.mobileprovision")):
            p = read_profile(path)
            if not p or not covers(p, team, bundle_id, udid, wanted):
                continue
            for der in p.get("DeveloperCertificates", []):
                h = hashlib.sha1(der).hexdigest().upper()
                if h in have:
                    end = min(p["ExpirationDate"], certificate_end(der))
                    if end > now() and (best is None or end > best[0]):
                        best = (end, path, h, p)
    return best

PROJECT = """// !$*UTF8*$!
{ archiveVersion = 1; classes = {}; objectVersion = 56; rootObject = A0; objects = {
A0 = {isa = PBXProject; buildConfigurationList = A1; compatibilityVersion = "Xcode 14.0"; mainGroup = A2; productRefGroup = A2; projectDirPath = ""; projectRoot = ""; targets = (A3); };
A1 = {isa = XCConfigurationList; buildConfigurations = (A4); defaultConfigurationName = Release; };
A2 = {isa = PBXGroup; children = (A5, A6); sourceTree = "<group>"; };
A3 = {isa = PBXNativeTarget; buildConfigurationList = A7; buildPhases = (A8); buildRules = (); dependencies = (); name = Empty; productName = Empty; productReference = A6; productType = "com.apple.product-type.application"; };
A4 = {isa = XCBuildConfiguration; name = Release; buildSettings = {SDKROOT = iphoneos; }; };
A5 = {isa = PBXFileReference; lastKnownFileType = sourcecode.c.c; path = main.c; sourceTree = "<group>"; };
A6 = {isa = PBXFileReference; explicitFileType = wrapper.application; path = Empty.app; sourceTree = BUILT_PRODUCTS_DIR; };
A7 = {isa = XCConfigurationList; buildConfigurations = (A9); defaultConfigurationName = Release; };
A8 = {isa = PBXSourcesBuildPhase; files = (AA); };
A9 = {isa = XCBuildConfiguration; name = Release; buildSettings = {CODE_SIGN_ENTITLEMENTS = app.entitlements; CODE_SIGN_STYLE = Automatic; DEVELOPMENT_TEAM = "@TEAM@"; GENERATE_INFOPLIST_FILE = YES; IPHONEOS_DEPLOYMENT_TARGET = 17.0; PRODUCT_BUNDLE_IDENTIFIER = "@BUNDLE@"; PRODUCT_NAME = Empty; TARGETED_DEVICE_FAMILY = "1,2"; }; };
AA = {isa = PBXBuildFile; fileRef = A5; };
}; }
"""

def make_profile(team, bundle_id, udid, wanted):
    """Has Xcode fetch a profile, by building an empty app with the same id and entitlements."""
    own = ("application-identifier", "get-task-allow", "com.apple.developer.team-identifier", "keychain-access-groups")
    with workdir() as d:
        os.mkdir(d + "/Empty.xcodeproj")
        with open(d + "/Empty.xcodeproj/project.pbxproj", "w") as f:
            f.write(PROJECT.replace("@TEAM@", team).replace("@BUNDLE@", bundle_id))
        with open(d + "/main.c", "w") as f:
            f.write("int main(void) { return 0; }\n")
        with open(d + "/app.entitlements", "wb") as f:
            plistlib.dump({k: v for k, v in wanted.items() if k not in own}, f)
        run("xcodebuild", "-project", d + "/Empty.xcodeproj", "-target", "Empty", "-configuration", "Release",
            "-allowProvisioningUpdates", "-allowProvisioningDeviceRegistration",
            "SYMROOT=" + d + "/out", "OBJROOT=" + d + "/obj", "build", cwd=d)

def bundles(app):
    """App extensions first, then the app: inner code has to be signed before outer code."""
    found = [p for p in glob.glob(app + "/**/*.app", recursive=True) + glob.glob(app + "/**/*.appex", recursive=True)]
    return sorted(found, key=len, reverse=True) + [app]

def resign(app, team, udid, need_until):
    """Signs the app again and returns the date it now runs until."""
    plan = []
    for b in bundles(app):
        wanted = {k: v for k, v in entitlements(b).items() if k != "beta-reports-active"}
        bundle_id = info(b)["CFBundleIdentifier"]
        best = find_profile(team, bundle_id, udid, wanted)
        if not best or best[0] < need_until:
            say("  asking Apple for a new profile for %s" % bundle_id)
            make_profile(team, bundle_id, udid, wanted)
            best = find_profile(team, bundle_id, udid, wanted)
        if not best or best[0] < need_until:
            raise Problem("no profile that lasts longer is available for %s" % bundle_id)
        plan.append((b, bundle_id, wanted, best))
    inner = [p for p in glob.glob(app + "/**/*", recursive=True) if p.endswith((".framework", ".dylib")) and not os.path.islink(p)]
    signer = plan[-1][3][2]
    for path in sorted(inner, key=len, reverse=True):
        run("codesign", "-f", "-s", signer, path)
    for b, bundle_id, wanted, (_, profile, cert, contents) in plan:
        allowed = contents["Entitlements"]
        wanted.update({"application-identifier": team + "." + bundle_id, "get-task-allow": True})
        if "aps-environment" in wanted:
            wanted["aps-environment"] = allowed["aps-environment"]
        shutil.copyfile(profile, os.path.join(b, "embedded.mobileprovision"))
        with tempfile.NamedTemporaryFile(suffix=".plist") as f:
            plistlib.dump(wanted, f)
            f.flush()
            run("xattr", "-cr", b)
            run("codesign", "-f", "-s", cert, "--entitlements", f.name, "--generate-entitlement-der", b)
    run("codesign", "--verify", "--deep", "--strict", app)
    return min(p[3][0] for p in plan)


# --- the work ----------------------------------------------------------------
def unpack(ipa, d):
    run("ditto", "-x", "-k", ipa, d)
    apps = glob.glob(os.path.join(d, "Payload", "*.app"))
    if len(apps) != 1:
        raise Problem("%s does not hold one app" % os.path.basename(ipa))
    return apps[0]

def icon_path(meta):
    return os.path.join(ICONS, "%s-%s.png" % (meta["id"], meta["sha256"][:12]))

def save_icon(meta, app):
    """Keeps the app's icon as an ordinary PNG for the window. An empty file means that the app has none."""
    target, i, names = icon_path(meta), info(app), set()
    for key in ("CFBundleIcons", "CFBundleIcons~ipad"):
        names.update(i.get(key, {}).get("CFBundlePrimaryIcon", {}).get("CFBundleIconFiles", []))
    names.update(i.get("CFBundleIconFiles", []))
    found = [os.path.join(app, f) for f in os.listdir(app) if f.endswith(".png") and f.startswith(tuple(n[:-4] if n.endswith(".png") else n for n in names))]
    os.makedirs(ICONS, exist_ok=True)
    for old in os.listdir(ICONS):
        if re.fullmatch(re.escape(meta["id"]) + r"-[0-9a-f]{12}\.png", old):
            os.remove(os.path.join(ICONS, old))
    try:
        run("sips", "-s", "format", "png", max(found, key=os.path.getsize), "--out", target)
    except (Problem, ValueError):
        open(target, "w").close()

def icon(server, meta):
    """The path of the app's icon, or None. An app that was added without one is fetched once to get it."""
    path = icon_path(meta)
    if not os.path.exists(path):
        try:
            with workdir() as d:
                server.download(meta, d + "/app.ipa")
                save_icon(meta, unpack(d + "/app.ipa", d))
        except (Problem, OSError) as e:
            say("No icon for %s: %s" % (meta["name"], e))
    return path if os.path.exists(path) and os.path.getsize(path) else None

def add(server, state, cfg, source):
    source = os.path.abspath(source.rstrip("/"))
    if not os.path.exists(source):
        raise Problem("%s does not exist" % source)
    with workdir() as d:
        if source.endswith(".ipa"):
            ipa, app = source, unpack(source, d)
        else:
            app, ipa = os.path.join(d, "Payload", os.path.basename(source)), os.path.join(d, "app.ipa")
            run("ditto", "--norsrc", "--noextattr", source, app)
        i, e = info(app), entitlements(app)
        bundle_id = i["CFBundleIdentifier"]
        if not re.fullmatch(r"[A-Za-z0-9.-]+", bundle_id) or "iPhoneOS" not in i.get("CFBundleSupportedPlatforms", ["iPhoneOS"]):
            raise Problem("%s is not an iPhone or iPad app" % source)
        if not e.get("application-identifier"):
            raise Problem("%s is not signed. Renewal copies its permissions from the signed app" % source)
        run("codesign", "--verify", "--deep", "--strict", app)
        if ipa.startswith(d):
            run("ditto", "-c", "-k", "--keepParent", os.path.join(d, "Payload"), ipa)
        size = sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(app) for f in fs if not os.path.islink(os.path.join(r, f)))
        meta = {"id": bundle_id, "name": i.get("CFBundleDisplayName") or i.get("CFBundleName") or bundle_id,
                "version": i.get("CFBundleShortVersionString", "?"), "team": e["application-identifier"].split(".")[0],
                "sha256": sha(ipa), "size": os.path.getsize(ipa), "unpacked": size,
                "certificate_end": signer_end(app).isoformat(), "added": now().isoformat()}
        say("Uploading %s (%.0f MB)" % (meta["name"], meta["size"] / 1e6))
        server.upload(ipa, meta)
        save_icon(meta, app)
    for seen in state.setdefault("installed", {}).values():
        seen.pop(bundle_id, None)      # look at the device's copy afresh
    say("Added %s. This copy is what devices get at the next renewal." % meta["name"])

def gigabytes(size):
    return "%.1f GB" % (size / 1e9) if size >= 1e8 else "%.1f MB" % (size / 1e6)

def parts(names, size, limit):
    """Splits names into lists of about `limit` bytes at most. A larger file gets a list of its own."""
    out, total = [], 0
    for n in names:
        if not out or total + size(n) > limit:
            out.append([])
            total = 0
        out[-1].append(n)
        total += size(n)
    return out

def folder_files(folder, to=""):
    """Every file in a folder as (path in Documents, source)."""
    if not os.path.isdir(folder):
        raise Problem("%s is not a folder" % folder)
    found = [os.path.join(r, f) for r, _, fs in os.walk(folder) for f in fs if not f.startswith("._") and f != ".DS_Store"]
    return [(os.path.join(to, os.path.relpath(f, folder)), f) for f in found if os.path.isfile(f)]

def listed_files(lines):
    """Lines of "source<TAB>path in Documents", as the build scripts send them."""
    out = []
    for line in filter(None, (l.rstrip("\n") for l in lines)):
        source, tab, path = line.partition("\t")
        if not tab:
            raise Problem("not a source, a tab and a path: %s" % line)
        out.append((path, source))
    return out

def keep_files(server, bundle_id, pairs):
    """Puts an app's game files in the library. Files that are there already are not sent again, and none are removed."""
    meta = server.library().get(bundle_id)
    if not meta:
        raise Problem("%s is not in the library. Add the app first" % bundle_id)
    pairs = dict(pairs)
    if not pairs:
        raise Problem("there are no files to store")
    for path, source in pairs.items():
        if path.startswith(("/", "-")) or os.path.normpath(path) != path or ".." in path.split("/") or re.search(r"[\\\n\r\t]", path):
            raise Problem("%s cannot be stored under this name" % path)
        if not os.path.isfile(source):
            raise Problem("%s does not exist" % source)
    files, todo, touched = server.files().get(bundle_id, {}), [], False
    for path, source in sorted(pairs.items()):
        stat, have = os.stat(source), files.get(path)
        if have and have[0] == stat.st_size:
            if have[2] == int(stat.st_mtime):
                continue
            if sha(source) == have[1]:
                have[2], touched = int(stat.st_mtime), True
                continue
        todo.append(path)
    changed = [p for p in todo if p in files]
    total, done = sum(os.path.getsize(pairs[p]) for p in todo), 0
    if todo and server.free() < total + 1_000_000_000:
        raise Problem("not enough space on %s for the game files of %s: they need %s" % (server.place, meta["name"], gigabytes(total)))
    for batch in parts(todo, lambda p: os.path.getsize(pairs[p]), CHUNK):
        say("  storing game files: %s of %s" % (gigabytes(done), gigabytes(total)))
        server.put_files(bundle_id, [(p, pairs[p]) for p in batch], files)
        done += sum(files[p][0] for p in batch)
    if touched and not todo:
        server.save_files(bundle_id, files)
    if changed:
        say("%d stored files were different, such as %s. The earlier ones are in %s.data.previous." % (len(changed), changed[0], bundle_id))
    say("Game files of %s: %d stored, %d new, %s in all" % (meta["name"], len(files), len(todo) - len(changed), gigabytes(sum(f[0] for f in files.values()))))

def composed(path):
    return unicodedata.normalize("NFC", path)       # a device may spell an accented letter as two characters

def again(action):
    """Devices drop a connection now and then, so an action gets four tries."""
    for wait in (3, 6, 9):
        try:
            return action()
        except Problem:
            time.sleep(wait)
    return action()

def device_files(udid, bundle_id):
    """The files in an app's Documents folder: composed path -> size."""
    # The whole container is listed: asking for Documents alone fails in the same way when it is not there and when the device is busy.
    found = again(lambda: devicectl("device", "info", "files", "--device", udid, "--domain-type", "appDataContainer", "--domain-identifier", bundle_id))
    return {composed(f["relativePath"][10:]): f.get("metadata", {}).get("size") for f in found.get("files", []) if f["relativePath"].startswith("Documents/")}

def put_back(server, udid, device, meta):
    """Copies the stored game files that a device lacks into the app's Documents folder."""
    files = server.files().get(meta["id"], {})
    if not files:
        say("  the library has no game files for %s" % meta["name"])
        return
    def missing():
        there = device_files(udid, meta["id"])
        return sorted(p for p, f in files.items() if there.get(composed(p)) != f[0])
    todo = missing()
    total, done, size = sum(files[p][0] for p in todo), 0, lambda p: files[p][0]
    work = workplace()
    while todo:
        room = shutil.disk_usage(work).free - 500_000_000
        batch = parts(todo, size, min(CHUNK, room))[0]
        if sum(map(size, batch)) > room:
            raise Problem("not enough free space in %s: the next file needs %s. Free some, or set work_folder to a folder on another disk" % (work, gigabytes(sum(map(size, batch)) + 500_000_000)))
        say("  copying game files to %s: %s of %s" % (device, gigabytes(done), gigabytes(total)))
        with workdir() as d:
            server.get_files(meta["id"], batch, files, d)
            for name in sorted(os.listdir(d)):
                try:
                    again(lambda: devicectl("device", "copy", "to", "--device", udid, "--source", os.path.join(d, name), "--destination", "Documents/" + name,
                                            "--domain-type", "appDataContainer", "--domain-identifier", meta["id"], timeout=3600))
                except Problem as e:
                    raise Problem("%s. Keep %s unlocked and connected, then try again: finished files are not copied twice" % (e, device))
        done += sum(map(size, batch))
        todo = todo[len(batch):]
    lost = missing()
    if lost:
        raise Problem("%d game files did not arrive on %s. Try again: finished files are not copied twice" % (len(lost), device))
    say("  %s has its game files: %d files, %s, %s copied" % (meta["name"], len(files), gigabytes(sum(map(size, files))), gigabytes(total)))

def survey(state, udid, library, found=None):
    """Yields (app details, app on the device, end date, changed) for library apps on a device."""
    apps, ends = found or installed(udid)
    seen = state.setdefault("installed", {}).setdefault(udid, {})
    for bundle_id, meta in sorted(library.items(), key=lambda x: x[1]["name"].lower()):
        app = apps.get(bundle_id)
        if not app:
            seen.pop(bundle_id, None)
            continue
        # iOS puts an app in a new folder at each install, so a new folder means somebody else installed a build.
        mine = seen.setdefault(bundle_id, {"url": app["url"], "certificate_end": meta["certificate_end"]})
        end = min(ends.get(bundle_id) or ends.get("*") or parse(mine["certificate_end"]), parse(mine["certificate_end"]))
        yield meta, app, end, mine["url"] != app["url"]

def renew(server, state, cfg, udid, device, meta, app, end, force):
    if not force and days(end) > cfg["force_days"] and is_open(udid, app):
        say("  %s is open on %s. Trying again later" % (meta["name"], device))
        return
    say("  renewing %s on %s" % (meta["name"], device))
    deliver(server, state, udid, device, meta, now() if force else end + dt.timedelta(days=1))

def deliver(server, state, udid, device, meta, need_until):
    """Signs the library's copy of an app again and installs it."""
    with workdir() as d:
        ipa = os.path.join(d, "app.ipa")
        server.download(meta, ipa)
        path = unpack(ipa, d)
        os.remove(ipa)
        new_end = resign(path, meta["team"], udid, need_until)
        cert = signer_end(path)
        devicectl("device", "install", "app", "--device", udid, path, timeout=600)
    app = installed(udid)[0].get(meta["id"])
    if not app:
        raise Problem("%s is missing from %s after the install" % (meta["name"], device))
    state.setdefault("installed", {}).setdefault(udid, {})[meta["id"]] = {"url": app["url"], "certificate_end": cert.isoformat(), "renewed": now().isoformat()}
    save(STATE, state)
    say("  %s now runs until %s" % (meta["name"], new_end.date()))

def newest_certificate():
    """The end date of the development certificate that lasts longest, or None."""
    ends, have = [], identities()
    pem = run("security", "find-certificate", "-a", "-p").decode()
    for body in re.findall(r"-----BEGIN CERTIFICATE-----(.*?)-----END CERTIFICATE-----", pem, re.S):
        der = base64.b64decode(body)
        if hashlib.sha1(der).hexdigest().upper() in have:
            ends.append(certificate_end(der))
    return max(ends) if ends else None

def check_certificate(state, cfg):
    end = newest_certificate()
    if not end or days(end) < cfg["certificate_days"]:
        when = "expires on %s" % end.date() if end else "has expired"
        notify(state, "Your signing certificate %s. In Xcode: Settings > Accounts > Manage Certificates > + > Apple Development." % when)

def stamp(when):
    return when.isoformat() + "Z" if when else None

def snapshot(server, state, cfg, checked=False):
    """Looks at the library and every device and saves what the app shows. A device out of reach keeps what was seen last."""
    old = load(SNAPSHOT, {})
    library, files, before = server.library(), server.files(), {d["udid"]: d for d in old.get("devices", [])}
    def look(device):
        udid, name = device
        last = before.get(udid, {})
        entry = {"udid": udid, "name": name, "monitored": monitored(cfg, udid), "reachable": False, "seen": last.get("seen"),
                 "apps": last.get("apps", []), "others": last.get("others", [])}
        if not entry["monitored"]:
            return entry
        try:
            apps = installed(udid)
            entry["apps"] = [{"id": m["id"], "name": m["name"], "version": m["version"], "end": stamp(end), "changed": changed}
                             for m, _, end, changed in survey(state, udid, library, apps)]
            entry["others"] = sorted((a.get("name", i) for i, a in apps[0].items() if a.get("builtByDeveloper") and i not in library), key=str.lower)
            entry.update(reachable=True, seen=stamp(now()))
        except Problem:
            pass
        return entry
    with ThreadPoolExecutor(4) as pool:
        found = list(pool.map(look, paired()))
    result = {"time": stamp(now()), "last_check": stamp(now()) if checked else old.get("last_check"), "certificate_end": stamp(newest_certificate()),
              "place": server.place, "folder": server.folder, "renew_days": cfg["renew_days"], "devices": found,
              "library": [{"id": m["id"], "name": m["name"], "version": m["version"], "size": m["size"], "icon": icon(server, m),
                           "files": sum(f[0] for f in files.get(m["id"], {}).values())} for m in sorted(library.values(), key=lambda m: m["name"].lower())]}
    save(SNAPSHOT, result)
    return result

def check(server, state, cfg):
    check_certificate(state, cfg)
    library = server.library()
    for udid, device in devices(cfg):
        try:
            found = list(survey(state, udid, library))
        except Problem as e:
            say("%s: not reachable (%s)" % (device, e))
            last = state.setdefault("ends", {}).get(udid)
            if last and days(parse(last)) < cfg["renew_days"] // 2:
                notify(state, "%s has apps that expire on %s. Unlock it on the same Wi-Fi as this Mac." % (device, last[:10]))
            continue
        due = [f for f in found if days(f[2]) < cfg["renew_days"]]
        say("%s: %d apps, %d due" % (device, len(found), len(due)))
        for meta, app, end, changed in due:
            if changed:
                notify(state, "%s on %s has a different build from the library. Run 'renewal add' with that build." % (meta["name"], device))
                continue
            try:
                renew(server, state, cfg, udid, device, meta, app, end, False)
            except Problem as e:
                notify(state, "Could not renew %s on %s: %s" % (meta["name"], device, e))
    for d in snapshot(server, state, cfg, checked=True)["devices"]:
        if d["reachable"]:
            state.setdefault("ends", {})[d["udid"]] = min((a["end"] for a in d["apps"]), default=None)

def status(server, state, cfg):
    now_seen = snapshot(server, state, cfg)
    say("Library: %d apps, %s and %s of game files on %s" % (len(now_seen["library"]), gigabytes(sum(a["size"] for a in now_seen["library"])),
                                                            gigabytes(sum(a["files"] for a in now_seen["library"])), server.place))
    for d in now_seen["devices"]:
        say("\n%s  %s%s" % (d["name"], d["udid"], "" if d["reachable"] else "  not monitored" if not d["monitored"] else "  not reachable; last seen %s" % (d["seen"] or "never")[:10]))
        for a in d["apps"] if d["monitored"] else []:
            end = parse(a["end"])
            say("  %-20s %s  %4d days%s" % (a["name"], end.date(), days(end), "  build differs from the library" if a["changed"] else ""))

def watch(cfg, udid, on):
    if udid not in [d[0] for d in paired()]:
        raise Problem("no paired device has the UDID %s" % udid)
    mine = load(CONFIG, {})
    mine["ignored"] = [u for u in cfg["ignored"] if u != udid] + ([] if on else [udid])
    if on and cfg["devices"] and udid not in cfg["devices"]:
        mine["devices"] = cfg["devices"] + [udid]
    save(CONFIG, mine)

def main():
    ap = argparse.ArgumentParser(prog="renewal", description="Keeps your own iOS apps from expiring.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="show apps, devices and dates")
    sub.add_parser("check", help="renew what is due; the background job runs this")
    for name, text in (("monitor", "look after a device; every paired device is at first"), ("ignore", "leave a device alone")):
        sub.add_parser(name, help=text).add_argument("udid")
    a = sub.add_parser("add", help="put a signed .app or .ipa in the library")
    a.add_argument("files", nargs="+")
    f = sub.add_parser("files", help="store an app's game files in the library, to put back with install")
    f.add_argument("id")
    f.add_argument("folder", nargs="?", help="everything in it is stored")
    f.add_argument("--to", default="", help="where the folder's files belong in the app's Documents folder")
    f.add_argument("--list", action="store_true", help="instead of a folder: read lines of source, tab, path in Documents")
    n = sub.add_parser("install", help="install an app and its game files from the library")
    n.add_argument("id")
    n.add_argument("--device", required=True, help="UDID")
    n.add_argument("--files-only", action="store_true", help="leave the app; put back missing or different game files")
    c = sub.add_parser("library", help="show or set where the IPAs are kept")
    c.add_argument("folder", nargs="?")
    c.add_argument("--server", default="", help="user@host; leave out for a folder on this Mac")
    r = sub.add_parser("renew", help="renew one app now, due or not")
    r.add_argument("id")
    r.add_argument("--device", help="UDID; default: every device that has the app")
    args = ap.parse_args()

    os.makedirs(SUPPORT, exist_ok=True)
    cfg = load(CONFIG, DEFAULTS)
    if args.cmd == "library":
        if args.folder:
            folder = args.folder if args.server else os.path.abspath(os.path.expanduser(args.folder))
            Server({"server": args.server, "folder": folder}).library()      # fails here if it cannot be reached
            save(CONFIG, {**load(CONFIG, {}), "server": args.server, "folder": folder})
            cfg = load(CONFIG, DEFAULTS)
        say("%s on %s" % (cfg["folder"], cfg["server"] or "this Mac"))
        return 0
    if args.cmd == "files":
        if bool(args.folder) == args.list:
            ap.error("give a folder or --list")
        pairs = listed_files(sys.stdin) if args.list else folder_files(os.path.abspath(os.path.expanduser(args.folder)), args.to.strip("/"))
    with open(os.path.join(SUPPORT, "lock"), "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | (fcntl.LOCK_NB if args.cmd == "check" else 0))
        except BlockingIOError:
            say("Renewal is already running")
            return 0
        state, server, bad = load(STATE, {}), Server(cfg), 0
        if args.cmd == "check":
            say("--- %s" % dt.datetime.now().strftime("%Y-%m-%d %H:%M"))
        try:
            if args.cmd == "status":
                status(server, state, cfg)
            elif args.cmd in ("monitor", "ignore"):
                watch(cfg, args.udid, args.cmd == "monitor")
            elif args.cmd == "check":
                check(server, state, cfg)
            elif args.cmd == "add":
                for f in args.files:
                    try:
                        add(server, state, cfg, f)
                    except Problem as e:
                        say("ERROR: %s" % e)
                        bad = 1
            elif args.cmd == "files" and args.list and not (bool(cfg["server"]) if cfg["store_files"] is None else cfg["store_files"]):
                say("The game files were not stored, because the library is on this Mac. Set store_files to true to store them too.")
            elif args.cmd == "files":
                keep_files(server, args.id, pairs)
            elif args.cmd == "install":
                meta, device = server.library().get(args.id), dict(devices(cfg)).get(args.device)
                if not meta:
                    raise Problem("%s is not in the library" % args.id)
                if not device:
                    raise Problem("no monitored device has the UDID %s" % args.device)
                if not args.files_only:
                    say("  installing %s on %s" % (meta["name"], device))
                    deliver(server, state, args.device, device, meta, now())
                put_back(server, args.device, device, meta)
            else:
                meta, hits = server.library().get(args.id), 0
                if not meta:
                    raise Problem("%s is not in the library" % args.id)
                for udid, device in devices(cfg):
                    if args.device in (None, udid):
                        for m, app, end, _ in survey(state, udid, {args.id: meta}):
                            hits += 1
                            renew(server, state, cfg, udid, device, m, app, end, True)
                if not hits:
                    raise Problem("no reachable device has %s" % args.id)
        except Problem as e:
            say("ERROR: %s" % e)
            bad = 1
        finally:
            save(STATE, state)
    return bad

if __name__ == "__main__":
    try:
        sys.exit(main())
    except Problem as e:
        sys.exit("ERROR: %s" % e)
