#!/bin/sh
# Builds Renewal.app. usage: app/build.sh <output folder>
set -eu
[ $# -eq 1 ] || { sed -n '2p' "$0"; exit 2; }
here=$(cd "$(dirname "$0")" && pwd); mkdir -p "$1"; out=$(cd "$1" && pwd); tmp=$(mktemp -d); app="$tmp/Renewal.app"; res="$app/Contents/Resources"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$app/Contents/MacOS" "$res" "$tmp/i.iconset"
xcrun swiftc -O -parse-as-library -swift-version 5 -target "$(uname -m)-apple-macos14.0" "$here/App.swift" "$here/Model.swift" "$here/Views.swift" -o "$app/Contents/MacOS/Renewal"
swift "$here/icon.swift" "$tmp/icon.png"
for s in 16 32 128 256 512; do
  sips -z $s $s "$tmp/icon.png" --out "$tmp/i.iconset/icon_${s}x${s}.png" >/dev/null; d=$((s * 2))
  sips -z $d $d "$tmp/icon.png" --out "$tmp/i.iconset/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$tmp/i.iconset" -o "$res/AppIcon.icns"
cat > "$app/Contents/Info.plist" <<'P'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleName</key><string>Renewal</string>
<key>CFBundleIdentifier</key><string>io.github.sausagerolls.renewal.app</string>
<key>CFBundleExecutable</key><string>Renewal</string>
<key>CFBundleIconFile</key><string>AppIcon</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleVersion</key><string>1</string>
<key>CFBundleShortVersionString</key><string>0.3</string>
<key>LSMinimumSystemVersion</key><string>14.0</string>
<key>LSUIElement</key><true/>
<key>NSLocalNetworkUsageDescription</key><string>To reach your iPhone, your iPad and the server that keeps your apps.</string>
</dict></plist>
P
# Signed with your own certificate, macOS remembers what you allowed the app after an update.
id=${SIGN_IDENTITY:-$(security find-identity -v -p codesigning | awk '/Apple Development/ {print $2; exit}')}
xattr -cr "$app"; codesign --force --sign "${id:--}" "$app"
rm -rf "$out/Renewal.app"; ditto "$app" "$out/Renewal.app"; echo "Built $out/Renewal.app"
