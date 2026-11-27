#!/usr/bin/env python3
"""SR Channel Radar: start it by hand, in the foreground, in a terminal. Ctrl-C stops it.

    python3 -I scripts/sr_radar.py                 (from the repo root)

ALERT ONLY. It places no orders, has no broker connection and reads no credentials. It polls the public Binance klines (no key) about once a minute, draws multi-timeframe
support/resistance channels from the daily history, and tells you when price touches a channel edge. Outputs: a terminal block, a macOS notification (osascript) and a
Telegram message in DRY-RUN only (nothing is ever sent from here). Alerts in the Asia window are muted (your rule: never trade Asia time).

Options
    --once               one cycle, then exit (for a quick check)
    --interval N         seconds between polls (default 60, minimum 20)
    --asia START-END     Asia mute window in UTC hours, default 0-8 (use 0-0 to disable the mute)
    --debounce-min N     minutes a channel stays silent after it fired (default 120)
    --no-notify          no macOS notification
    --notify-tier T      lowest tier that raises a desktop notification: WEAK, MODERATE (default), STRONG, MAJOR
    --channels           print the current channels of every timeframe and exit (no polling, no alerts); for the TradingView comparison
    --tv-defaults        with --channels: use the indicator's own defaults (10/300/290) on every timeframe instead of the radar's table
    --symbol NAME        market: btc (default) or gold (Binance PAXG/USDT, a gold-backed token). One symbol per process; start a second terminal for the second symbol.
    --dir PATH           alternative cache directory (tests)

LIVE INDICATOR ONLY on every symbol: no strategy study, no research use (decision D43). Each symbol has its own cache folder under data/alerts/radar/.

The app's Channels tab (`sh scripts/trade.sh`) reads data/alerts/radar/state.json that this program writes. Details, limits and the TradingView checklist: docs/SR_RADAR.md.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.radar import channels, live, score, service, symbols, touch    # noqa: E402


def parse(argv):
    opts = {"once": False, "interval": 60, "asia": touch.DEFAULT_ASIA, "asia_set": False, "debounce": touch.DEFAULT_DEBOUNCE_S, "notify": True, "tier": "MODERATE", "dir": None, "channels": False, "tv": False, "symbol": symbols.BTC}
    a = list(argv)
    while a:
        k = a.pop(0)
        if k == "--once":
            opts["once"] = True
        elif k == "--channels":
            opts["channels"] = True
        elif k == "--tv-defaults":
            opts["tv"] = True
        elif k == "--no-notify":
            opts["notify"] = False
        elif k in ("--interval", "--debounce-min", "--asia", "--notify-tier", "--dir", "--symbol"):
            if not a:
                raise SystemExit("missing value for %s" % k)
            v = a.pop(0)
            try:
                if k == "--interval":
                    opts["interval"] = max(20, int(v))
                elif k == "--debounce-min":
                    opts["debounce"] = max(0, int(v)) * 60
                elif k == "--asia":
                    s, e = v.split("-")
                    s, e = int(s), int(e)
                    if not (0 <= s <= 24 and 0 <= e <= 24):
                        raise ValueError
                    opts["asia"], opts["asia_set"] = (s % 24, e % 24), True
                elif k == "--symbol":
                    opts["symbol"] = symbols.resolve(v)
                elif k == "--notify-tier":
                    if v.upper() not in score.TIER_ORDER:
                        raise ValueError
                    opts["tier"] = v.upper()
                else:
                    opts["dir"] = v
            except (ValueError, KeyError):
                raise SystemExit("bad value for %s: %r" % (k, v))
        else:
            raise SystemExit(__doc__)
    return opts


def main(argv=None):
    o = parse(sys.argv[1:] if argv is None else argv)
    sym = o["symbol"]
    radar = service.Radar(live.BinanceLive(symbol=sym.feed_symbol, earliest=sym.earliest_daily_ts), symbol=sym, directory=o["dir"], notifier=service.Notifier(o["notify"]), asia=o["asia"] if o["asia_set"] else None, debounce_s=o["debounce"], min_notify_tier=o["tier"])
    if o["channels"]:
        radar.load_cache()
        radar.refresh_daily(radar.clock())
        print(radar.channel_table(radar.clock(), channels.TV_DEFAULTS if o["tv"] else None))
        return 0
    try:
        radar.run(interval=o["interval"], once=o["once"])
    except KeyboardInterrupt:
        print("\nSR Radar stopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
