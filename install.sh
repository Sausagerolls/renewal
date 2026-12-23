#!/bin/sh
# Installs Renewal for this user: the command, its background job and the menu bar app. Run it again to update.
# Usage: ./install.sh [uninstall]
set -e
cd "$(dirname "$0")"
support="$HOME/Library/Application Support/Renewal"; label=io.github.sausagerolls.renewal
agent="$HOME/Library/LaunchAgents/$label.plist"; bin=/opt/homebrew/bin; [ -w "$bin" ] || bin="$HOME/.local/bin"; link="$bin/renewal"
apps=/Applications; [ -w "$apps" ] || apps="$HOME/Applications"
pkill -x Renewal 2>/dev/null || true
launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
if [ "${1:-}" = uninstall ]; then
  rm -f "$agent" "$link"; rm -rf "$apps/Renewal.app"; echo "Removed. Settings stay in $support and the IPAs stay in the library."; exit
fi
# macOS keeps background jobs out of Desktop, so the job runs a copy.
mkdir -p "$support" "$bin" "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
cp renewal.py "$support/renewal.py"; chmod +x "$support/renewal.py"; ln -sf "$support/renewal.py" "$link"
cat > "$agent" <<P
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>$label</string>
<key>ProgramArguments</key><array><string>/usr/bin/python3</string><string>$support/renewal.py</string><string>check</string></array>
<key>StartInterval</key><integer>21600</integer>
<key>RunAtLoad</key><true/>
<key>ProcessType</key><string>Background</string>
<key>StandardOutPath</key><string>$HOME/Library/Logs/Renewal.log</string>
<key>StandardErrorPath</key><string>$HOME/Library/Logs/Renewal.log</string>
</dict></plist>
P
sleep 1; launchctl bootstrap "gui/$(id -u)" "$agent"
echo "Renewal checks every 6 hours. Log: ~/Library/Logs/Renewal.log"
app/build.sh "$apps"
open "$apps/Renewal.app"
