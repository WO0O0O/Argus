"""The LIVE radar cache (decision D42, pending the owner's confirmation). Lives under data/alerts/radar/ (git-ignored). Read ONLY by the radar runner (scripts/sr_radar.py,
src/radar/service.py) and the app's Channels tab (app/channels.py reads state.json). Research code must NEVER import this module or open these files:
tests/radar/test_separation.py proves it (import graph, source scan and a runtime file-open recorder).

Why it exists: live levels need recent daily OHLC with highs and lows, including days inside the sealed holdout window (2025-10-01 to 2026-09-30). D29/D40 approved daily CLOSES
only, for regime seeding. This cache is separate, holds daily OHLC from Binance since the first 1d candle, and is used for exactly one thing: drawing today's channels for the owner's
discretionary trading. No performance number, backtest or study is ever computed from it.

Files:
  daily_ohlc.csv   completed UTC days: epoch, open, high, low, close (Binance 1d klines)
  state.json       what the app shows (price, channels, context, recent alerts, 15m candles); rewritten atomically every poll
  alerts.jsonl     append-only record of every alert produced (muted ones included), used to restore the debounce after a restart
"""
import csv
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RADAR_DIR = os.path.join(ROOT, "data", "alerts", "radar")
DAILY_PATH = os.path.join(RADAR_DIR, "daily_ohlc.csv")
STATE_PATH = os.path.join(RADAR_DIR, "state.json")
ALERTS_PATH = os.path.join(RADAR_DIR, "alerts.jsonl")
DAY = 86400


class CacheError(Exception):
    pass


def symbol_dir(sym):
    """Cache folder of a symbol (src/radar/symbols.py). BTC keeps data/alerts/radar/ itself (unchanged); every other symbol has its own sub-folder data/alerts/radar/<symbol>/.
    Same boundary as D42 (extended by D43): research code must not open any of these folders."""
    return RADAR_DIR if sym.subdir is None else os.path.join(RADAR_DIR, sym.subdir)


def paths(directory=None):
    d = directory or RADAR_DIR
    return {"dir": d, "daily": os.path.join(d, "daily_ohlc.csv"), "state": os.path.join(d, "state.json"), "alerts": os.path.join(d, "alerts.jsonl")}


def _valid_row(t, o, h, l, c):
    return t % DAY == 0 and h >= l > 0 and l <= o <= h and l <= c <= h


def load_daily(path):
    """Rows (day_start, o, h, l, c). A corrupt file (bad row, disorder) is treated as EMPTY (the caller refetches everything): never half-trusted."""
    rows = []
    try:
        with open(path, newline="") as fh:
            for r in csv.reader(fh):
                t, o, h, l, c = int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4])
                if not _valid_row(t, o, h, l, c) or (rows and t <= rows[-1][0]):
                    raise ValueError("bad row")
                rows.append((t, o, h, l, c))
    except (OSError, ValueError, IndexError):
        return []
    return rows


def append_daily(path, new_rows):
    if not new_rows:
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", newline="") as fh:
        csv.writer(fh).writerows(new_rows)


def rewrite_daily(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", newline="") as fh:
        csv.writer(fh).writerows(rows)
    os.replace(tmp, path)


def write_state(path, state):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(state, fh, allow_nan=False, separators=(",", ":"))
    os.replace(tmp, path)


def read_state(path):
    try:
        with open(path) as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def append_alert(path, rec):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a") as fh:
        fh.write(json.dumps(rec, allow_nan=False, separators=(",", ":")) + "\n")


def read_alerts_tail(path, n=200):
    out = []
    try:
        with open(path) as fh:
            lines = fh.readlines()[-n:]
    except OSError:
        return out
    for ln in lines:
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        if isinstance(d, dict):
            out.append(d)
    return out
