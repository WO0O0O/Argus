"""Market data for the brief, from FREE sources that need no key (each probed with a real call on 2026-11-24; see docs/MACRO_BRIEF.md for what worked).

  FRED public CSV (fredgraph.csv): DTWEXBGS broad dollar, DGS10, DFII10 real yield, VIXCLS, WALCL Fed balance sheet, RRPONTSYD reverse repo, WTREGEN Treasury General Account.
  Binance public futures: funding-rate history, open interest (now and daily history). Binance spot: daily klines and the ticker price for BTCUSDT and PAXGUSDT (a gold-backed token).
  Fear and greed: api.alternative.me, with data/raw/fear_greed_daily.csv as a fallback. Events: config/macro_blackouts.csv (read only). Radar: the radar's state and daily cache (read only).

NO LOOK-AHEAD: every series is cut at `now` before anything is computed (a row dated after the as-of date, or a candle that has not closed, never reaches a number).
Every block says ok or why not; a failed block makes its score component "unavailable" (counted as 0, and it lowers the confidence), it never fills in a guess.
All functions take `fetch(url) -> bytes` so tests run with no network.
"""
import csv
import io
import json
import os
import time

from src.alerts.macro_calendar import CalendarError, MacroCalendar
from src.brief import net

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FRED_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=%s&cosd=%s"
FRED_SERIES = [("DTWEXBGS", "Broad US dollar index (trade-weighted, daily, lags a few days)"), ("DGS10", "10-year Treasury yield, %"), ("DFII10", "10-year real yield (TIPS), %"),
               ("VIXCLS", "VIX close"), ("WALCL", "Fed balance sheet, USD millions (weekly)"), ("RRPONTSYD", "Overnight reverse repo, USD billions"),
               ("WTREGEN", "Treasury General Account, USD millions (weekly)")]
FRED_LOOKBACK_D = 200
BIN_SPOT = "https://api.binance.com/api/v3/"
BIN_FUT = "https://fapi.binance.com/"
FNG_URL = "https://api.alternative.me/fng/?limit=3"
FNG_FILE = os.path.join(ROOT, "data", "raw", "fear_greed_daily.csv")
BLACKOUT_FILE = os.path.join(ROOT, "config", "macro_blackouts.csv")
RADAR_DIR = os.path.join(ROOT, "data", "alerts", "radar")
TICKERS = {"BTC": ("BTCUSDT", RADAR_DIR), "GOLD_PAXG": ("PAXGUSDT", os.path.join(RADAR_DIR, "PAXGUSDT"))}
DAY = 86400


def utc_date(ts):
    return time.strftime("%Y-%m-%d", time.gmtime(ts))


def _err(msg):
    return {"ok": False, "error": msg}


def _json(fetch, url):
    return json.loads(fetch(url).decode("utf-8"))


# ---- FRED
def parse_fred_csv(data, sid):
    """-> [(date 'YYYY-MM-DD', float)] ascending; '.' and blank values are skipped."""
    rows = list(csv.reader(io.StringIO(data.decode("utf-8", "replace"))))
    if len(rows) < 2 or len(rows[0]) < 2 or rows[0][1].strip() != sid:
        raise net.FetchError("unexpected FRED file")
    out = []
    for r in rows[1:]:
        if len(r) < 2 or len(r[0]) != 10:
            continue
        try:
            out.append((r[0], float(r[1])))
        except ValueError:
            continue
    return sorted(out)


def cut_asof(series, date):
    """No look-ahead: only observations dated on or before `date`."""
    return [(d, v) for d, v in series if d <= date]


def fred_block(fetch, sid, label, now):
    today = utc_date(now)
    try:
        raw = parse_fred_csv(fetch(FRED_URL % (sid, utc_date(now - FRED_LOOKBACK_D * DAY))), sid)
    except Exception:
        return _err("FRED %s could not be fetched or parsed" % sid)
    s = cut_asof(raw, today)
    if len(s) < 6:
        return _err("FRED %s returned fewer than 6 observations" % sid)
    last_d, last = s[-1]
    stale = int((time.mktime(time.strptime(today, "%Y-%m-%d")) - time.mktime(time.strptime(last_d, "%Y-%m-%d"))) / DAY)
    return {"ok": True, "label": label, "last_date": last_d, "last": last, "stale_days": stale, "obs": [[d, v] for d, v in s[-45:]], "source": "fred.stlouisfed.org fredgraph.csv"}


def net_liquidity(fred):
    """Net liquidity in USD billions = WALCL - TGA - RRP, on the latest WALCL date that has a same-date TGA value, and 4 weekly observations earlier. Needs all three series."""
    need = [fred.get(k) for k in ("WALCL", "WTREGEN", "RRPONTSYD")]
    if not all(b and b.get("ok") for b in need):
        return _err("needs WALCL, WTREGEN and RRPONTSYD")
    wal, tga, rrp = dict(fred["WALCL"]["obs"]), dict(fred["WTREGEN"]["obs"]), sorted((d, v) for d, v in fred["RRPONTSYD"]["obs"])
    dates = [d for d in sorted(wal) if d in tga]
    if len(dates) < 5:
        return _err("fewer than 5 weekly dates with all three series")

    def nl(d):
        r = [v for dd, v in rrp if dd <= d]
        if not r:
            return None
        return wal[d] / 1000.0 - tga[d] / 1000.0 - r[-1]
    a, b = nl(dates[-1]), nl(dates[-5])
    if a is None or b is None:
        return _err("no reverse-repo value on or before the date")
    stale = max(fred[k]["stale_days"] for k in ("WALCL", "WTREGEN", "RRPONTSYD"))      # the OLDEST of the three decides
    return {"ok": True, "date": dates[-1], "prior_date": dates[-5], "net_liq_bn": round(a, 1), "prior_net_liq_bn": round(b, 1), "change_4w_bn": round(a - b, 1), "stale_days": stale}


# ---- Binance
def klines(fetch, symbol, now, limit=10, start_ms=None):
    """Closed daily candles only: [(open_ts, o, h, l, c)] ascending. A candle whose day has not ended by `now` is dropped (no look-ahead)."""
    url = BIN_SPOT + "klines?symbol=%s&interval=1d&limit=%d" % (symbol, limit) + ("&startTime=%d" % start_ms if start_ms else "")
    rows = _json(fetch, url)
    out = []
    for r in rows:
        ts = int(r[0]) // 1000
        if ts + DAY <= now:
            out.append((ts, float(r[1]), float(r[2]), float(r[3]), float(r[4])))
    return sorted(out)


def binance_futures(fetch, now):
    try:
        fund = _json(fetch, BIN_FUT + "fapi/v1/fundingRate?symbol=BTCUSDT&limit=12")
        fund = sorted((int(r["fundingTime"]) // 1000, float(r["fundingRate"])) for r in fund if int(r["fundingTime"]) // 1000 <= now)
    except Exception:
        return {"funding": _err("Binance funding history failed"), "open_interest": _err("not tried")}
    out = {"funding": _err("fewer than 9 funding records")}
    if len(fund) >= 9:
        last9 = [v for _, v in fund[-9:]]
        out["funding"] = {"ok": True, "last": fund[-1][1], "last_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(fund[-1][0])), "avg9": sum(last9) / 9.0, "n": 9,
                          "note": "per 8h settlement; 0.0001 is the usual baseline", "source": "fapi.binance.com fundingRate"}
    try:
        oi_now = float(_json(fetch, BIN_FUT + "fapi/v1/openInterest?symbol=BTCUSDT")["openInterest"])
        hist = _json(fetch, BIN_FUT + "futures/data/openInterestHist?symbol=BTCUSDT&period=1d&limit=5")
        h = sorted((int(r["timestamp"]) // 1000, float(r["sumOpenInterest"])) for r in hist if int(r["timestamp"]) // 1000 + DAY <= now)
        chg = (oi_now / h[-1][1] - 1.0) if h and h[-1][1] > 0 else None
        out["open_interest"] = {"ok": True, "btc_now": oi_now, "last_closed_day_btc": h[-1][1] if h else None, "change_vs_last_close": chg, "scored": False,
                                "source": "fapi.binance.com openInterest and openInterestHist"}
    except Exception:
        out["open_interest"] = _err("Binance open interest failed")
    return out


def read_daily_cache(path):
    """[(ts, o, h, l, c)] from a radar daily_ohlc.csv, or [] when the file is absent or unreadable."""
    try:
        with open(path) as fh:
            return sorted((int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4])) for r in csv.reader(fh) if len(r) >= 5)
    except (OSError, ValueError):
        return []


def price_block(fetch, name, now, radar_dir=None):
    sym, rdir = TICKERS[name]
    rdir = radar_dir.get(name, rdir) if radar_dir else rdir
    try:
        px = float(_json(fetch, BIN_SPOT + "ticker/price?symbol=%s" % sym)["price"])
    except Exception:
        return _err("Binance ticker for %s failed" % sym)
    closed = [c for c in read_daily_cache(os.path.join(rdir, "daily_ohlc.csv")) if c[0] + DAY <= now]
    src = "radar cache daily_ohlc.csv"
    if not closed or closed[-1][0] < (now // DAY) * DAY - DAY:   # cache absent, or older than yesterday's candle: fall back to the live klines
        try:
            closed, src = klines(fetch, sym, now), "binance spot 1d klines"
        except Exception:
            return _err("no prior-day close for %s" % sym)
    if len(closed) < 2:
        return _err("fewer than 2 closed daily candles for %s" % sym)
    prev = closed[-1]
    return {"ok": True, "symbol": sym, "price": px, "prev_close": prev[4], "prev_close_date": utc_date(prev[0]), "prev_prev_close": closed[-2][4],
            "change_vs_prev_close": px / prev[4] - 1.0, "prev_day_change": prev[4] / closed[-2][4] - 1.0, "close_source": src, "price_source": "api.binance.com ticker/price",
            "note": "PAXG is a gold-backed token that trades 24/7; it is not spot gold or the Vantage gold CFD" if name == "GOLD_PAXG" else ""}


# ---- fear and greed
def fear_greed(fetch, now, path=FNG_FILE):
    try:
        d = _json(fetch, FNG_URL)["data"]
        rows = sorted((int(r["timestamp"]), int(r["value"]), str(r["value_classification"])) for r in d if int(r["timestamp"]) <= now)
        if rows:
            ts, v, c = rows[-1]
            return {"ok": True, "value": v, "classification": c, "date": utc_date(ts), "source": "api.alternative.me/fng"}
    except Exception:
        pass
    try:
        with open(path) as fh:
            rows = sorted((int(r[0]), int(r[1]), r[2]) for i, r in enumerate(csv.reader(fh)) if i and len(r) >= 3 and int(r[0]) <= now)
        if rows and rows[-1][0] >= now - 3 * DAY:
            ts, v, c = rows[-1]
            return {"ok": True, "value": v, "classification": c, "date": utc_date(ts), "source": "data/raw/fear_greed_daily.csv (fallback)"}
    except (OSError, ValueError, IndexError):
        pass
    return _err("fear and greed unavailable from the endpoint and the local file")


# ---- events
def events_block(now, path=BLACKOUT_FILE):
    day0 = (now // DAY) * DAY
    try:
        cal = MacroCalendar.load(path)
    except CalendarError:
        return {"ok": False, "error": "macro calendar unreadable", "covered": False, "today": [], "tomorrow": []}
    covered = cal.covers(day0) and cal.covers(day0 + DAY - 1)
    fmt = lambda ev: [{"label": lab, "release_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))} for lab, ts in ev]
    return {"ok": True, "covered": covered, "today": fmt(cal.events_between(day0, day0 + DAY)), "tomorrow": fmt(cal.events_between(day0 + DAY, day0 + 2 * DAY)),
            "note": cal.describe(), "source": "config/macro_blackouts.csv"}


# ---- radar levels
def radar_levels(name, now, radar_dir=None, max_age_s=3600):
    sym, rdir = TICKERS[name]
    rdir = radar_dir.get(name, rdir) if radar_dir else rdir
    try:
        with open(os.path.join(rdir, "state.json")) as fh:
            st = json.load(fh)
        px, upd = float(st["price"]), float(st["updatedTs"])
        chans = [c for c in st.get("channels", []) if isinstance(c, dict) and isinstance(c.get("top"), (int, float)) and isinstance(c.get("bottom"), (int, float))]
    except (OSError, ValueError, KeyError, TypeError):
        return {"ok": False, "error": "no radar state for %s (start scripts/sr_radar.py%s)" % (sym, "" if name == "BTC" else " --symbol gold")}

    def row(c):
        mid = (c["top"] + c["bottom"]) / 2.0
        return {"tf": c.get("tf"), "tier": c.get("tier"), "score": c.get("score"), "top": c["top"], "bottom": c["bottom"], "distance_pct": round((mid / px - 1.0) * 100, 2)}
    above = sorted((c for c in chans if c["bottom"] > px), key=lambda c: c["bottom"])[:3]
    below = sorted((c for c in chans if c["top"] < px), key=lambda c: -c["top"])[:3]
    inside = [c for c in chans if c["bottom"] <= px <= c["top"]]
    age = max(0.0, now - upd)
    return {"ok": True, "symbol": sym, "price": px, "state_age_s": int(age), "stale": age > max_age_s, "above": [row(c) for c in above], "below": [row(c) for c in below],
            "inside": [row(c) for c in inside][:3], "note": "live indicator only; the study found no measurable reversal edge at channel touches (docs/SR_RADAR.md section 9)"}


def collect_market(fetch, now, sleep=time.sleep, pause=0.2, calendar_path=BLACKOUT_FILE, fng_path=FNG_FILE, radar_dir=None):
    fred = {}
    for sid, label in FRED_SERIES:
        fred[sid] = fred_block(fetch, sid, label, now)
        if pause:
            sleep(pause)
    fut = binance_futures(fetch, now)
    return {"asof_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)), "date": utc_date(now), "fred": fred, "net_liquidity": net_liquidity(fred),
            "funding": fut["funding"], "open_interest": fut["open_interest"], "fear_greed": fear_greed(fetch, now, fng_path),
            "prices": {n: price_block(fetch, n, now, radar_dir) for n in TICKERS}, "events": events_block(now, calendar_path),
            "levels": {n: radar_levels(n, now, radar_dir) for n in TICKERS}}
