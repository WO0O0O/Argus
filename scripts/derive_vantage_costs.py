"""Derive Vantage BTCUSD cost figures from the owner's own MT5 export (context/trad-data-2025.csv, NOT included in this repository; 275 closed trades Jun-Sep 2025, of which 234 are BTCUSD) and the Coinbase 1-minute file.

    python3 -I scripts/derive_vantage_costs.py          prints the derived figures (read-only; writes nothing)

What it measures, and what it cannot:
  - commission: the first number of "Charges/Swap" on every BTCUSD trade (0.00 on all of them means no commission on this account type);
  - contract size: PnL in account currency / (price move x lots) is a constant (the GBP per USD rate) only if 1 lot = 1 BTC; the min and max lots seen give the lot step;
  - long swap: the second "Charges/Swap" number on trades held over the server-midnight rollover, as a percentage of position value per charged night, and
    which weekday nights were charged. Short swap is NOT observable (all 5 short trades lasted minutes);
  - round-trip spread: for BUY trades, (entry price - feed price at open) - (exit price - feed price at close). Entry is at the ask and a market exit at the bid, so the
    feed offset cancels and the difference is the round-trip friction (spread plus any slippage on stops and limits). Feed = Coinbase BTC-USD 1m (not Vantage's feed),
    export times are MT5 server time UTC+3 (docs: scripts/infer_mt5_timezone.py).
Everything here is a measurement on 234 BTCUSD trades from one account over 14 weeks. It is not Vantage's published specification and stays UNVERIFIED.
"""
import csv
import datetime as dt
import os
import random
import statistics as st
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TRADES = os.path.join(ROOT, "context", "trad-data-2025.csv")
FEED = os.path.join(ROOT, "data", "raw", "coinbase_btcusd_1m.csv")
SERVER_OFFSET_H = 3
FMT = "%d/%m/%Y %H:%M:%S"


def _num(s):
    try:
        return float(s.replace(",", ""))
    except (ValueError, AttributeError):
        return None


def load_trades(path=TRADES):
    out = []
    for r in list(csv.reader(open(path, newline="")))[1:]:
        parts = r[0].split()
        if len(parts) < 2 or parts[-1] != "BTCUSD":
            continue
        lots, ent, avg, pnl, net = _num(r[1].split("/")[-1]), _num(r[2]), _num(r[3]), _num(r[4]), _num(r[5])
        ch = [_num(x) for x in r[6].split("/")]
        if None in (lots, ent, avg, pnl, net) or len(ch) != 2 or None in ch:
            continue
        out.append({"side": parts[0], "lots": lots, "entry": ent, "exit": avg, "pnl": pnl, "net": net, "commission": ch[0], "swap": ch[1],
                    "t0": dt.datetime.strptime(r[7], FMT), "t1": dt.datetime.strptime(r[8], FMT)})
    return out


def _epoch(t):
    return int(t.replace(tzinfo=dt.timezone.utc).timestamp()) - SERVER_OFFSET_H * 3600


def _feed(path=FEED):
    px = {}
    for r in csv.DictReader(open(path)):
        px[int(r["ts_utc_epoch"])] = (float(r["open"]), float(r["close"]))
    return px


def derive(trades=None, feed=None, seed=1, n_boot=2000):
    trades = load_trades() if trades is None else trades
    feed = _feed() if feed is None else feed
    d = {"n_btc_trades": len(trades), "n_buys": sum(1 for t in trades if t["side"] == "B"), "n_sells": sum(1 for t in trades if t["side"] == "S")}
    d["commission_nonzero_trades"] = sum(1 for t in trades if abs(t["commission"]) > 0)
    fac = [t["pnl"] / ((t["exit"] - t["entry"]) * t["lots"] * (1 if t["side"] == "B" else -1)) for t in trades if abs((t["exit"] - t["entry"]) * t["lots"]) > 5]
    d["pnl_per_usd_move_per_lot"] = {"median": st.median(fac), "min": min(fac), "max": max(fac), "n": len(fac)}
    d["lots_min"], d["lots_max"] = min(t["lots"] for t in trades), max(t["lots"] for t in trades)
    d["weekend_trades"] = sum(1 for t in trades if (t["t0"] - dt.timedelta(hours=SERVER_OFFSET_H)).weekday() >= 5)
    crossing = [t for t in trades if t["t0"].date() != t["t1"].date()]
    charged = [t for t in crossing if t["swap"] != 0 and t["side"] == "B"]
    per_night = []
    for t in charged:
        notional_acct = t["lots"] * t["entry"] * st.median(fac)           # position value in account currency
        per_night.append(-t["swap"] / notional_acct * 100.0)
    d["swap"] = {"crossing_trades": len(crossing), "charged_trades": len(charged), "uncharged_crossing": len(crossing) - len(charged),
                 "pct_of_value_per_charged_night": {"mean": st.mean(per_night), "min": min(per_night), "max": max(per_night)},
                 "charged_weekday_nights": sorted({t["t0"].strftime("%a") for t in charged}),
                 "uncharged_weekday_nights": sorted({t["t0"].strftime("%a") for t in crossing if t["swap"] == 0}),
                 "short_swap_observed": any(t["swap"] != 0 for t in trades if t["side"] == "S")}
    d["swap"]["annual_pct_if_charged_5_nights_a_week"] = d["swap"]["pct_of_value_per_charged_night"]["mean"] * 5 * 52
    diffs, prices = [], []
    for t in trades:
        if t["side"] != "B":
            continue
        m = []
        for tt in (t["t0"], t["t1"]):
            e = _epoch(tt)
            k = e - e % 60
            if k not in feed:
                m = None
                break
            o, c = feed[k]
            m.append(o + (c - o) * (e - k) / 60.0)
        if m:
            diffs.append((t["entry"] - m[0]) - (t["exit"] - m[1]))
            prices.append(t["entry"])
    rnd = random.Random(seed)
    boots = sorted(st.mean(rnd.choice(diffs) for _ in diffs) for _ in range(n_boot))
    mp = st.mean(prices)
    d["round_trip_spread"] = {"n": len(diffs), "mean_usd": st.mean(diffs), "median_usd": st.median(diffs), "ci95_usd": [boots[int(0.025 * n_boot)], boots[int(0.975 * n_boot)]],
                              "mean_price": mp, "mean_bps": st.mean(diffs) / mp * 1e4, "ci95_bps": [boots[int(0.025 * n_boot)] / mp * 1e4, boots[int(0.975 * n_boot)] / mp * 1e4]}
    return d


def main():
    import json
    print(json.dumps(derive(), indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
