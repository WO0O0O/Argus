#!/bin/zsh
# Install, uninstall, check or print the DRY-RUN alert loop LaunchAgent (label com.argus.trade-alerts).
#
# What it runs:  /usr/bin/python3 -B -I scripts/alerts.py loop
#   - DRY-RUN only: no --send, no Telegram variables, no token anywhere in the plist. Nothing can be sent from here.
#   - reads PUBLIC BTC bars and daily closes from Binance about once a minute; writes only under data/alerts/
#     (hash-chained forward log, bar caches, a 1 MB rotating loop log with 2 backups, a tiny heartbeat file)
#   - low priority: Nice 10, background process type, low-priority IO; restarts only after a FAILURE exit (KeepAlive SuccessfulExit=false) with a 60 s throttle. A
#     configuration error, or a second loop already running, makes the loop log the reason and exit cleanly (exit 0): launchd does NOT restart it forever.
#   - launchd.err.log is trimmed by the loop itself (it keeps the last 50 KB once the file passes 100 KB)
#
# Usage:
#   scripts/install_alerts_loop.sh              install (writes the plist, loads the agent)
#   scripts/install_alerts_loop.sh --uninstall  stop the agent and remove the plist
#   scripts/install_alerts_loop.sh --status     show whether it is loaded and the loop heartbeat
#   scripts/install_alerts_loop.sh --print      print the plist only; touches nothing
#
# LIVE sending is deliberately NOT installable here: a Telegram token would have to be written into the plist. Run live in a terminal
# (docs/ALERTS_SETUP.md) so the token stays in your own shell environment.
set -eu
WD="$(cd "$(dirname "$0")/.." && pwd)"
LABEL=com.argus.trade-alerts
DEST="$HOME/Library/LaunchAgents/$LABEL.plist"
PY=/usr/bin/python3
SCRIPT="$WD/scripts/alerts.py"
ERRLOG="$WD/data/alerts/launchd.err.log"

plist() {
cat <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$PY</string>
    <string>-B</string>
    <string>-I</string>
    <string>$SCRIPT</string>
    <string>loop</string>
  </array>
  <key>WorkingDirectory</key>
  <string>$WD</string>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <dict>
    <key>SuccessfulExit</key>
    <false/>
  </dict>
  <key>ThrottleInterval</key>
  <integer>60</integer>
  <key>Nice</key>
  <integer>10</integer>
  <key>ProcessType</key>
  <string>Background</string>
  <key>LowPriorityIO</key>
  <true/>
  <key>StandardOutPath</key>
  <string>/dev/null</string>
  <key>StandardErrorPath</key>
  <string>$ERRLOG</string>
</dict>
</plist>
EOF
}

case "${1:-}" in
  --print)
    plist; exit 0 ;;
  --uninstall)
    launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
    rm -f "$DEST"; echo "uninstalled $LABEL"; exit 0 ;;
  --status)
    if launchctl print "gui/$(id -u)/$LABEL" >/dev/null 2>&1; then echo "loaded: $LABEL"; else echo "not loaded: $LABEL"; fi
    if [ -f "$WD/data/alerts/heartbeat.json" ]; then echo "heartbeat: $(cat "$WD/data/alerts/heartbeat.json")"; else echo "heartbeat: none"; fi
    exit 0 ;;
  "") ;;
  *) echo "usage: $0 [--uninstall|--status|--print]" >&2; exit 2 ;;
esac

mkdir -p "$WD/data/alerts" "$HOME/Library/LaunchAgents"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
plist > "$DEST"
plutil -lint "$DEST"
# launchd needs a moment after bootout (an immediate bootstrap can fail with "Input/output error"): retry a few times.
tries=0
until launchctl bootstrap "gui/$(id -u)" "$DEST"; do
  tries=$((tries + 1))
  if [ "$tries" -ge 5 ]; then echo "launchctl bootstrap kept failing; the plist is written at $DEST" >&2; exit 1; fi
  sleep 2
done
echo "installed $DEST (DRY-RUN loop). Check: $0 --status"
