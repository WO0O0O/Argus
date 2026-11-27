#!/bin/sh
# trade.sh - start the whole local trading cockpit with one command and open it in the browser:
#   1. the app (app/server.py, 127.0.0.1:8765),
#   2. the SR channel radar (scripts/sr_radar.py, BTC, Mac pop-up alerts only; Telegram is dry-run and never sends),
#   3. the pressure watcher (scripts/pressure_watch.py: Mac pop-ups when the Coinbase premium or futures open interest crosses the pinned thresholds, D52),
#   4. the news-impact worker (scripts/news_impact_watch.py: scores headlines with the local `claude -p` CLI, no tools, neutral temp dir, rate limited; keyword-rule fallback; D53),
#   5. today's macro brief log (scripts/macro_brief.py --log), once, only if no line for today's UTC date is in data/brief/forward_log.jsonl.
# Stopping this script (Ctrl-C) stops all of them.
#
#   sh trade.sh              start everything, open the browser, Ctrl-C stops it
#   sh trade.sh --no-open    same, but do not open a browser
#   sh trade.sh --no-radar   do not start the radar (use this if you run it in your own terminal)
#   sh trade.sh --no-pressure   do not start the pressure watcher
#   sh trade.sh --no-news-impact   do not start the news-impact worker (no `claude` call is ever made without it)
#   sh trade.sh --no-brief   do not run the brief log
#   sh trade.sh --print      print the plan only; executes nothing
#
# Local only (127.0.0.1) for the app. The radar and the brief make the public, key-less market-data calls described in docs/SR_RADAR.md and docs/MACRO_BRIEF.md; the app's chart and GEX
# calls are in docs/DECISIONS.md D46 and D49. No orders, no credentials, no Telegram. The ledger is written ONLY when you have created config/RUNS_ENABLED.txt (page-started exploratory
# runs, D15). Never run phase3_run.py --execute while runs are enabled. Python standard library only; no npm, no build step.
# The launchd dry-run loop com.argus.trade-alerts is separate and untouched by this script.
#
# Ctrl-C: the first one asks everything to stop. If a backtest is running the server finishes it first (so the ledger record stays complete) and this script waits; the radar and the brief
# are stopped at once. A SECOND Ctrl-C forces the quit.
# SIGHUP (closing the terminal) stops everything like Ctrl-C does.
# TRADE_SERVER, TRADE_PORT, TRADE_RADAR, TRADE_PRESSURE, TRADE_NEWS_IMPACT, TRADE_BRIEF and TRADE_FORWARD_LOG exist only so tests can substitute fakes.

Q4="$(cd "$(dirname "$0")/.." && pwd)"
SERVER="${TRADE_SERVER:-$Q4/app/server.py}"
RADAR_TEST="${TRADE_RADAR:+yes}"
RADAR="${TRADE_RADAR:-$Q4/scripts/sr_radar.py}"
PRESS_TEST="${TRADE_PRESSURE:+yes}"
PRESS="${TRADE_PRESSURE:-$Q4/scripts/pressure_watch.py}"
NI_TEST="${TRADE_NEWS_IMPACT:+yes}"
NI="${TRADE_NEWS_IMPACT:-$Q4/scripts/news_impact_watch.py}"
BRIEF="${TRADE_BRIEF:-$Q4/scripts/macro_brief.py}"
# A process counts as "the radar is already running" only if it is a python command line naming scripts/sr_radar.py (an editor or tail showing the file does not count).
RADAR_PAT='python[^ ]* (-[A-Za-z]+ )*.*scripts/sr_radar\.py'
PRESS_PIDFILE="${TRADE_PRESSURE_PIDFILE:-$Q4/data/alerts/pressure_watch.pid}"
radar_running() { pgrep -f "$RADAR_PAT" >/dev/null 2>&1; }
# The pressure watcher writes its own pidfile; it counts as running only if that pid is alive AND its command line names pressure_watch.py (a stale file or a reused pid does not count).
press_running() {
  [ -f "$PRESS_PIDFILE" ] || return 1
  _pp="$(cat "$PRESS_PIDFILE" 2>/dev/null)"
  case "$_pp" in ""|*[!0-9]*) return 1 ;; esac
  kill -0 "$_pp" 2>/dev/null && ps -p "$_pp" -o command= 2>/dev/null | grep -q 'pressure_watch\.py'
}
NI_PIDFILE="${TRADE_NEWS_IMPACT_PIDFILE:-$Q4/data/news_impact/news_impact_watch.pid}"
ni_running() {
  [ -f "$NI_PIDFILE" ] || return 1
  _np="$(cat "$NI_PIDFILE" 2>/dev/null)"
  case "$_np" in ""|*[!0-9]*) return 1 ;; esac
  kill -0 "$_np" 2>/dev/null && ps -p "$_np" -o command= 2>/dev/null | grep -q 'news_impact_watch\.py'
}
FWD_LOG="${TRADE_FORWARD_LOG:-$Q4/data/brief/forward_log.jsonl}"
HOST=127.0.0.1
PORT="${TRADE_PORT:-8765}"
URL="http://$HOST:$PORT/"

if [ -x "$Q4/.venv/bin/python" ]; then
  PY="$Q4/.venv/bin/python"
elif [ -x "$Q4/venv/bin/python" ]; then
  PY="$Q4/venv/bin/python"
elif [ -x /usr/bin/python3 ]; then
  PY=/usr/bin/python3
else
  PY="$(command -v python3)"
fi

OPEN=yes
WANT_RADAR=yes
WANT_BRIEF=yes
WANT_PRESS=yes
WANT_NI=yes
PRINT=no
for a in "$@"; do
  case "$a" in
    --print) PRINT=yes ;;
    --no-open) OPEN=no ;;
    --no-radar) WANT_RADAR=no ;;
    --no-brief) WANT_BRIEF=no ;;
    --no-pressure) WANT_PRESS=no ;;
    --no-news-impact) WANT_NI=no ;;
    *) echo "usage: trade.sh [--no-open] [--no-radar] [--no-pressure] [--no-news-impact] [--no-brief] [--print]" >&2; exit 2 ;;
  esac
done

TODAY="$(date -u +%Y-%m-%d)"
brief_needed() {
  [ "$WANT_BRIEF" = yes ] && [ -f "$BRIEF" ] && ! grep -q "\"date\": *\"$TODAY\"" "$FWD_LOG" 2>/dev/null
}

if [ "$PRINT" = yes ]; then
  echo "trade.sh plan (nothing executed)"
  echo "  app     : $PY -B -I $SERVER --port $PORT"
  if [ "$WANT_RADAR" != yes ]; then RADAR_PLAN="off (--no-radar)"
  elif [ -z "$RADAR_TEST" ] && radar_running; then RADAR_PLAN="already running, so it would NOT be started again"
  else RADAR_PLAN="$PY -B -I $RADAR  (BTC, Mac pop-ups, Telegram dry-run only)"; fi
  echo "  radar   : $RADAR_PLAN"
  if [ "$WANT_PRESS" != yes ]; then PRESS_PLAN="off (--no-pressure)"
  elif [ -z "$PRESS_TEST" ] && press_running; then PRESS_PLAN="already running, so it would NOT be started again"
  else PRESS_PLAN="$PY -B -I $PRESS  (Mac pop-ups, pinned thresholds in config/pressure_alerts.json, no Telegram)"; fi
  echo "  pressure: $PRESS_PLAN"
  if [ "$WANT_NI" != yes ]; then NI_PLAN="off (--no-news-impact)"
  elif [ -z "$NI_TEST" ] && ni_running; then NI_PLAN="already running, so it would NOT be started again"
  else NI_PLAN="$PY -B -I $NI  (scores headlines with the local claude CLI, no tools; rule fallback; Mac pop-up at magnitude 3, D53)"; fi
  echo "  newsimpact: $NI_PLAN"
  echo "  brief   : $( brief_needed && echo "$PY -B -I $BRIEF --log  (no line for $TODAY in the forward log)" || echo "not needed or off (a line for $TODAY exists, or --no-brief)" )"
  echo "  open    : $URL"
  exit 0
fi

[ -f "$SERVER" ] || { echo "trade: app not found: $SERVER" >&2; exit 1; }
[ -n "$PY" ] || { echo "trade: no python3 found" >&2; exit 1; }

# Refuse politely if the port is taken, and say who has it.
if lsof -nP -i ":$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "trade: port $PORT is already in use, so I will not start. Listener:" >&2
  lsof -nP -i ":$PORT" -sTCP:LISTEN 2>&1 | head -n 5 >&2
  echo "trade: stop that program first (if it is this app, just open $URL)." >&2
  exit 1
fi

SERVER_PID=
RADAR_PID=
BRIEF_PID=
PRESS_PID=
NI_PID=
STOPPING=0
stop_helpers() {
  [ -n "$RADAR_PID" ] && kill -TERM "$RADAR_PID" 2>/dev/null
  [ -n "$BRIEF_PID" ] && kill -TERM "$BRIEF_PID" 2>/dev/null
  [ -n "$PRESS_PID" ] && kill -TERM "$PRESS_PID" 2>/dev/null
  [ -n "$NI_PID" ] && kill -TERM "$NI_PID" 2>/dev/null
}
on_signal() {
  if [ "$STOPPING" = 1 ]; then
    echo; echo "trade: second interrupt, forcing quit" >&2
    [ -n "$SERVER_PID" ] && kill -KILL "$SERVER_PID" 2>/dev/null
    [ -n "$RADAR_PID" ] && kill -KILL "$RADAR_PID" 2>/dev/null
    [ -n "$BRIEF_PID" ] && kill -KILL "$BRIEF_PID" 2>/dev/null
    [ -n "$PRESS_PID" ] && kill -KILL "$PRESS_PID" 2>/dev/null
    [ -n "$NI_PID" ] && kill -KILL "$NI_PID" 2>/dev/null
    return 0
  fi
  STOPPING=1
  echo; echo "trade: stopping the radar, the brief and the server (if a backtest is running it finishes first so the record stays complete; Ctrl-C again to force)"
  stop_helpers
  [ -n "$SERVER_PID" ] && kill -TERM "$SERVER_PID" 2>/dev/null
}
trap on_signal INT TERM HUP
trap 'stop_helpers; [ -n "$SERVER_PID" ] && kill -0 "$SERVER_PID" 2>/dev/null && kill -TERM "$SERVER_PID" 2>/dev/null' EXIT

cd "$Q4" || exit 1
# Backtest runs from the page stay OFF unless you create config/RUNS_ENABLED.txt.
EXTRA=
if [ -f "$Q4/config/RUNS_ENABLED.txt" ]; then EXTRA=--enable-runs; fi
"$PY" -B -I "$SERVER" --port "$PORT" $EXTRA &
SERVER_PID=$!

# Wait up to 15 s for the server to answer, then open the browser.
i=0
up=no
while [ "$i" -lt 30 ]; do
  if ! kill -0 "$SERVER_PID" 2>/dev/null; then
    wait "$SERVER_PID" 2>/dev/null
    echo "trade: server exited early (see the message above)" >&2
    SERVER_PID=
    exit 1
  fi
  if curl -s -o /dev/null --max-time 1 "${URL}api/health"; then
    up=yes
    break
  fi
  i=$((i + 1))
  sleep 0.5
done

# The radar (one per symbol: a second one would fight over the same state file, so an already running one is left alone).
if [ "$WANT_RADAR" = yes ] && [ -f "$RADAR" ]; then
  if [ -z "$RADAR_TEST" ] && radar_running; then
    echo "trade: an SR radar is already running (a python process on scripts/sr_radar.py); not starting a second one." >&2
  else
    "$PY" -B -I "$RADAR" &
    RADAR_PID=$!
    echo "trade: SR radar started (pid $RADAR_PID); Mac pop-ups only, Telegram is dry-run."
  fi
fi
# The pressure watcher (pop-ups for the Coinbase premium and futures open interest, pinned thresholds, Asia muted).
if [ "$WANT_PRESS" = yes ] && [ -f "$PRESS" ]; then
  if [ -z "$PRESS_TEST" ] && press_running; then
    echo "trade: a pressure watcher is already running; not starting a second one." >&2
  else
    "$PY" -B -I "$PRESS" &
    PRESS_PID=$!
    echo "trade: pressure watcher started (pid $PRESS_PID); Mac pop-ups only."
  fi
fi
# The news-impact worker (headline scoring through the local claude CLI, rule fallback, pop-up at magnitude 3). Started only here.
if [ "$WANT_NI" = yes ] && [ -f "$NI" ]; then
  if [ -z "$NI_TEST" ] && ni_running; then
    echo "trade: a news-impact worker is already running; not starting a second one." >&2
  else
    "$PY" -B -I "$NI" &
    NI_PID=$!
    echo "trade: news-impact worker started (pid $NI_PID); model judgement, untested."
  fi
fi
# Today's brief line, once, only if it has not been logged yet today (UTC). It takes about 22 s and makes the public calls listed in docs/MACRO_BRIEF.md.
if brief_needed; then
  mkdir -p "$Q4/data/brief" 2>/dev/null
  "$PY" -B -I "$BRIEF" --log >"$Q4/data/brief/launcher_brief.log" 2>&1 &
  BRIEF_PID=$!
  echo "trade: macro brief --log started for $TODAY (pid $BRIEF_PID; output in data/brief/launcher_brief.log)."
fi

if [ "$up" = yes ]; then
  [ "$OPEN" = yes ] && open "$URL"
else
  echo "trade: server did not answer within 15 s; open $URL manually when ready" >&2
fi

# A trapped signal makes `wait` return early, so loop until the server is really gone. Never SIGKILL here
# except on the second interrupt (handled in on_signal).
rc=0
while kill -0 "$SERVER_PID" 2>/dev/null; do
  wait "$SERVER_PID" 2>/dev/null
  rc=$?
done
SERVER_PID=
stop_helpers
[ -n "$RADAR_PID" ] && wait "$RADAR_PID" 2>/dev/null
[ -n "$BRIEF_PID" ] && wait "$BRIEF_PID" 2>/dev/null
[ -n "$PRESS_PID" ] && wait "$PRESS_PID" 2>/dev/null
[ -n "$NI_PID" ] && wait "$NI_PID" 2>/dev/null
NI_PID=
PRESS_PID=
RADAR_PID=
BRIEF_PID=
[ "$STOPPING" = 1 ] && exit 0
exit "$rc"
