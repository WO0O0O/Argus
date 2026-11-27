#!/bin/zsh
# Run the LIVE Telegram alert loop with the bot token and chat id taken from the macOS Keychain, so they never sit in a file, a command line or ~/.zshrc.
#
#   scripts/run_alerts_live.sh --store    one-time: Keychain asks you to type the token, then the chat id (nothing is echoed, nothing goes through a command line)
#   scripts/run_alerts_live.sh --check    say whether both Keychain items exist (never prints them)
#   scripts/run_alerts_live.sh --live     start the live loop in THIS terminal, kept awake with caffeinate; Ctrl-C stops it
#
# --live is YOUR deliberate act: it exports ALERTS_LIVE=1 for the child process only, reads the secrets into its environment (no argv, no file), and runs
# `alerts.py loop --send`. Even then each part (the briefing, each strategy) only sends if its key is listed in config/alerts_approved.json (re-read on every send).
# The Mac must stay awake and online: closing the lid or a full sleep stops the alerts (caffeinate -i prevents idle sleep only).
set -eu
set +x; unsetopt xtrace 2>/dev/null || true     # never trace: a traced command would print the token that is read below
WD="$(cd "$(dirname "$0")/.." && pwd)"
TOKEN_SERVICE=trade-alerts-telegram-token
CHAT_SERVICE=trade-alerts-telegram-chat

case "${1:-}" in
  --store)
    echo "Keychain will ask for the BOT TOKEN (type or paste it; nothing is shown)."
    security add-generic-password -U -a "$USER" -s "$TOKEN_SERVICE" -w
    echo "Keychain will now ask for the CHAT ID."
    security add-generic-password -U -a "$USER" -s "$CHAT_SERVICE" -w
    echo "Stored. Check with: $0 --check"
    exit 0 ;;
  --check)
    for s in "$TOKEN_SERVICE" "$CHAT_SERVICE"; do
      if security find-generic-password -a "$USER" -s "$s" >/dev/null 2>&1; then echo "present: $s"; else echo "MISSING: $s (run $0 --store)"; fi
    done
    exit 0 ;;
  --live) ;;
  *) echo "usage: $0 --store | --check | --live" >&2; exit 2 ;;
esac

TELEGRAM_BOT_TOKEN="$(security find-generic-password -a "$USER" -s "$TOKEN_SERVICE" -w 2>/dev/null)" || { echo "No token in the Keychain. Run: $0 --store" >&2; exit 1; }
TELEGRAM_CHAT_ID="$(security find-generic-password -a "$USER" -s "$CHAT_SERVICE" -w 2>/dev/null)" || { echo "No chat id in the Keychain. Run: $0 --store" >&2; exit 1; }
export TELEGRAM_BOT_TOKEN TELEGRAM_CHAT_ID
export ALERTS_LIVE=1
cd "$WD"
echo "Starting the LIVE alert loop (Ctrl-C to stop). Keep this Mac awake and online. Parts that are not approved stay dry-run."
exec caffeinate -i /usr/bin/python3 -I scripts/alerts.py loop --send
