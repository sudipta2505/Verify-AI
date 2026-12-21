#!/bin/bash
# Install (or remove) the background service that runs Verify AI on this Mac:
# starts at login, restarts after a crash, and keeps the Mac awake while it runs
# (on power: caffeinate -s; the display may still sleep).
#
#   scripts/install-mac-service.sh            install and start
#   scripts/install-mac-service.sh --remove   stop and remove
set -euo pipefail

LABEL="com.verifyai.server"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOGS="$ROOT/backend/logs"

if [[ "${1:-}" == "--remove" ]]; then
    launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
    rm -f "$PLIST"
    echo "Removed the Verify AI service."
    exit 0
fi

mkdir -p "$HOME/Library/LaunchAgents" "$LOGS"
cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>$LABEL</string>
    <key>ProgramArguments</key>
    <array>
        <string>/usr/bin/caffeinate</string><string>-i</string><string>-s</string>
        <string>/bin/bash</string><string>$ROOT/scripts/serve-mac.sh</string>
    </array>
    <key>WorkingDirectory</key><string>$ROOT/backend</string>
    <key>RunAtLoad</key><true/>
    <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
    <key>ThrottleInterval</key><integer>30</integer>
    <key>StandardOutPath</key><string>$LOGS/server.log</string>
    <key>StandardErrorPath</key><string>$LOGS/server.log</string>
</dict>
</plist>
PLIST
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "Verify AI service installed. It runs on http://127.0.0.1:8080 and starts at every login."
echo "Log: $LOGS/server.log   Status: curl -s http://127.0.0.1:8080/api/health"
