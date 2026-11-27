"""Attribution of a personal log of real Vantage BTCUSD trades (the log itself is not included) (work order 6). DESCRIPTIVE. Spends NO ledger trial, writes NO ledger line, reads NO holdout data.

    python3 -I scripts/trade_attribution.py              runs everything, prints a summary, writes data/attribution/results.json (and replay_trades.json, the coded-strategy replay)
    python3 -I scripts/trade_attribution.py --no-replay  skips the coded-strategy replay (section c) if replay_trades.json already exists it is reused

Inputs: context/trad-data-2025.csv (loaded exactly as scripts/derive_vantage_costs.py does), the Coinbase 1-minute file (the same feed as the cost derivation), config/cost_profiles*.json
for the swap profiles, and the Binance development files for the replay. SEALED HOLDOUT RULE: a trade enters any comparison against strategy or market data only if it CLOSED before
2025-10-01 00:00 UTC (the pinned holdout start); trades closing later are only counted in plain tallies. All 234 closed between 2025-06-15 and 2025-09-22, so the exclusion count is 0 and the
code states it anyway. The market files used end before the holdout (Coinbase 2025-09-26 00:00; Binance cut at 2025-09-23 00:00 here).

What it can and cannot say: these are the trades the owner TOOK on one account over 14 weeks in one regime. Skipped days, skipped setups and his intuition about them are unobserved
(selection bias). Intervals are bootstrap and assume the resampled units are exchangeable, which ladders (several fills of one idea) violate, so the day-cluster interval is shown too.
Nothing here is a prediction. Times in the export are MT5 server time, UTC+3. Python 3.9 compatible.
"""
import bisect
import datetime as dt
import json
import os
import random
import statistics as st
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.join(ROOT, "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import derive_vantage_costs as dvc                                                   # noqa: E402  (the loader for the 234 trades, unchanged)

OUT_DIR = os.path.join(ROOT, "data", "attribution")
RESULTS = os.path.join(OUT_DIR, "results.json")
REPLAY = os.path.join(OUT_DIR, "replay_trades.json")
HOLDOUT_START = dt.datetime(2025, 10, 1, tzinfo=dt.timezone.utc)                    # docs/phase2/holdout.json (the replay loader checks this against the pin)
HOLDOUT_START_EPOCH = 1759276800
REPLAY_FROM = dt.datetime(2024, 6, 1, tzinfo=dt.timezone.utc)                        # warm-up for the replayed strategies (their trades before WINDOW_START are discarded)
REPLAY_TO = dt.datetime(2025, 9, 23, tzinfo=dt.timezone.utc)
SERVER_H = dvc.SERVER_OFFSET_H
SEED = 20261124
N_BOOT = 5000
N_CTRL = 5000
FRICTION_BPS = 3.0                                                                    # vantage_btc_v1 round trip (measured 2.91, UNVERIFIED); the same number for every strategy and for the control
V1_NIGHT_PCT = 0.070                                                                  # measured long swap, percent of position value per charged night (Mon, Tue, Thu, Fri nights)
V1_NIGHTS = (0, 1, 3, 4)                                                              # weekday numbers of the server-date that starts a charged night
V2_ANNUAL_PCT = 20.0                                                                  # The owner's quoted figure, UNVERIFIED


# ---------------------------------------------------------------- loading
def utc(t):
    """Export (server) time to an aware UTC datetime."""
    return t.replace(tzinfo=dt.timezone.utc) - dt.timedelta(hours=SERVER_H)


def load():
    raw = dvc.load_trades()
    fac = st.median([t["pnl"] / ((t["exit"] - t["entry"]) * t["lots"] * (1 if t["side"] == "B" else -1)) for t in raw if abs((t["exit"] - t["entry"]) * t["lots"]) > 5])
    out = []
    for t in raw:
        e, x = utc(t["t0"]), utc(t["t1"])
        sgn = 1 if t["side"] == "B" else -1
        notional_gbp = t["lots"] * t["entry"] * fac
        out.append({"side": sgn, "lots": t["lots"], "entry": t["entry"], "exit": t["exit"], "pnl": t["pnl"], "net": t["net"], "swap": t["swap"], "t0": e, "t1": x,
                    "server_t0": t["t0"], "server_t1": t["t1"], "hold_h": (x - e).total_seconds() / 3600.0, "notional_gbp": notional_gbp,
                    "bps_fill": sgn * (t["exit"] - t["entry"]) / t["entry"] * 1e4, "bps_net": t["net"] / notional_gbp * 1e4, "bps_gross": t["pnl"] / notional_gbp * 1e4})
    return out, fac


def split_holdout(trades):
    pre = [t for t in trades if t["t1"] < HOLDOUT_START]
    return pre, [t for t in trades if t["t1"] >= HOLDOUT_START]


# ---------------------------------------------------------------- statistics helpers
def wilson(k, n, z=1.96):
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * (p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5 / d
    return [round(max(0.0, c - h), 4), round(min(1.0, c + h), 4)]


def pctile(sorted_xs, q):
    return sorted_xs[min(len(sorted_xs) - 1, max(0, int(q * len(sorted_xs))))]


def boot(xs, fn, n_boot=N_BOOT, seed=SEED):
    """Percentile 95% interval of fn over resamples of the list xs (trade-level)."""
    if len(xs) < 5:
        return None
    rnd = random.Random(seed)
    m = len(xs)
    vals = []
    for _ in range(n_boot):
        v = fn([xs[rnd.randrange(m)] for _ in range(m)])
        if v is not None:
            vals.append(v)
    vals.sort()
    return [round(pctile(vals, 0.025), 4), round(pctile(vals, 0.975), 4)] if len(vals) > 100 else None


def boot_cluster(trades, key, val, n_boot=N_BOOT, seed=SEED):
    """Mean of val over trades, resampling whole clusters (e.g. UTC days) so a ladder of fills counts once. Returns [lo, hi]."""
    groups = {}
    for t in trades:
        groups.setdefault(key(t), []).append(val(t))
    ks = list(groups)
    if len(ks) < 5:
        return None
    rnd = random.Random(seed)
    means = []
    for _ in range(n_boot):
        pick = [groups[ks[rnd.randrange(len(ks))]] for _ in ks]
        tot = sum(sum(g) for g in pick)
        cnt = sum(len(g) for g in pick)
        means.append(tot / cnt)
    means.sort()
    return [round(pctile(means, 0.025), 4), round(pctile(means, 0.975), 4)]


def ratio_stats(pnls):
    w = [p for p in pnls if p > 0]
    l = [-p for p in pnls if p < 0]
    aw = sum(w) / len(w) if w else None
    al = sum(l) / len(l) if l else None
    return aw, al, (aw / al if aw and al else None), (sum(w) / sum(l) if l and sum(l) > 0 else None)


def describe(pnls, bps=None, label=""):
    """Win rate, average win and loss, win/loss ratio, profit factor (all on pnls), with bootstrap intervals."""
    n = len(pnls)
    wins = sum(1 for p in pnls if p > 0)
    aw, al, ratio, pf = ratio_stats(pnls)
    be = (1.0 / (1.0 + ratio)) if ratio else None
    out = {"n": n, "wins": wins, "win_rate": round(wins / n, 4) if n else None, "win_rate_ci95": wilson(wins, n), "net": round(sum(pnls), 2), "mean": round(sum(pnls) / n, 3) if n else None,
           "mean_ci95": boot(pnls, lambda x: sum(x) / len(x)), "avg_win": round(aw, 2) if aw else None, "avg_loss": round(al, 2) if al else None,
           "win_loss_ratio": round(ratio, 3) if ratio else None, "win_loss_ratio_ci95": boot(pnls, lambda x: ratio_stats(x)[2]),
           "profit_factor": round(pf, 3) if pf else None, "profit_factor_ci95": boot(pnls, lambda x: ratio_stats(x)[3]),
           "breakeven_win_rate_at_this_ratio": round(be, 4) if be else None}
    if bps is not None and bps:
        out["mean_bps"] = round(sum(bps) / len(bps), 2)
        out["mean_bps_ci95"] = boot(bps, lambda x: sum(x) / len(x))
    return out


# ---------------------------------------------------------------- (a) his results
def hold_bucket(h):
    return "under 1h" if h < 1 else "1h to 4h" if h < 4 else "4h to 24h" if h < 24 else "24h or more"


STATED_WIN_RATE = None          # optional: your own stated win rate (a fraction); none is shipped


def analysis_a(pre):
    out = {"all": describe([t["net"] for t in pre], [t["bps_net"] for t in pre])}
    out["all"]["mean_bps_day_cluster_ci95"] = boot_cluster(pre, lambda t: t["t0"].date(), lambda t: t["bps_net"])
    out["all"]["mean_net_gbp_day_cluster_ci95"] = boot_cluster(pre, lambda t: t["t0"].date(), lambda t: t["net"])
    out["ratio_check"] = {"stated": "figures from your own notes (set STATED_WIN_RATE; none are shipped with this repository)",
                          "measured_win_loss_ratio": out["all"]["win_loss_ratio"], "ci95": out["all"]["win_loss_ratio_ci95"],
                          "ratio_1_5_inside_interval": (out["all"]["win_loss_ratio_ci95"][0] <= 1.5 <= out["all"]["win_loss_ratio_ci95"][1]) if out["all"]["win_loss_ratio_ci95"] else None,
                          "measured_win_rate": out["all"]["win_rate"], "win_rate_ci95": out["all"]["win_rate_ci95"], "breakeven_win_rate_at_measured_ratio": out["all"]["breakeven_win_rate_at_this_ratio"],
                          "stated_win_rate_inside_interval": (out["all"]["win_rate_ci95"][0] <= STATED_WIN_RATE <= out["all"]["win_rate_ci95"][1]) if (STATED_WIN_RATE is not None and out["all"]["win_rate_ci95"]) else None}
    months = {}
    for t in pre:
        months.setdefault(t["t1"].strftime("%Y-%m"), []).append(t)
    out["by_close_month"] = {k: describe([t["net"] for t in v], [t["bps_net"] for t in v]) for k, v in sorted(months.items())}
    buckets = {}
    for t in pre:
        buckets.setdefault(hold_bucket(t["hold_h"]), []).append(t)
    order = ["under 1h", "1h to 4h", "4h to 24h", "24h or more"]
    out["by_hold_time"] = {k: describe([t["net"] for t in buckets[k]], [t["bps_net"] for t in buckets[k]]) for k in order if k in buckets}
    hh = sorted(t["hold_h"] for t in pre)
    out["hold_hours"] = {"median": round(st.median(hh), 2), "p10": round(pctile(hh, 0.1), 2), "p90": round(pctile(hh, 0.9), 2), "max": round(hh[-1], 1)}
    sides = {"long": [t for t in pre if t["side"] == 1], "short": [t for t in pre if t["side"] == -1]}
    out["by_side"] = {k: {"n": len(v), "net": round(sum(t["net"] for t in v), 2)} for k, v in sides.items()}
    elig = [t for t in pre if in_coded_window(t["t0"])]
    out["entry_inside_coded_window"] = {"n": len(elig), "share": round(len(elig) / len(pre), 3), "note": "weekday, 08:00 to 17:00 UTC (Friday before 12:00 for the intraday rule): the only minutes the coded Dan Strat 2.0 may enter"}
    out["coded_window_split"] = {"inside": describe([t["net"] for t in elig], [t["bps_net"] for t in elig]),
                                 "outside": describe([t["net"] for t in pre if not in_coded_window(t["t0"])], [t["bps_net"] for t in pre if not in_coded_window(t["t0"])])}
    out["weekend_entries"] = sum(1 for t in pre if t["t0"].weekday() >= 5)
    return out


def in_coded_window(t0):
    wd, h = t0.weekday(), t0.hour + t0.minute / 60.0
    if wd >= 5 or not (8 <= h < 17):
        return False
    return not (wd == 4 and h >= 12)


# ---------------------------------------------------------------- (b) random-entry control
def make_price(feed):
    keys = None

    def px(epoch):
        k = epoch - epoch % 60
        v = feed.get(k)
        if v is None:
            return None
        o, c = v
        return o + (c - o) * (epoch - k) / 60.0
    return px


def feed_epoch(t):
    return int(t.timestamp())


def analysis_b(pre, feed):
    px = make_price(feed)
    f0, f1 = min(feed), max(feed)
    rows = []
    for t in pre:
        a, b = px(feed_epoch(t["t0"])), px(feed_epoch(t["t1"]))
        if a is None or b is None:
            continue
        rows.append(t)
    mids = [t["side"] * (px(feed_epoch(t["t1"])) - px(feed_epoch(t["t0"]))) / px(feed_epoch(t["t0"])) * 1e4 for t in rows]
    his_mean = sum(mids) / len(mids)
    rnd = random.Random(SEED)
    days = sorted({t["t0"].date() for t in rows})
    day_of = {d: [t for t in rows if t["t0"].date() == d] for d in days}

    def feasible(trs, off):
        for t in trs:
            e = feed_epoch(t["t0"]) + off * 86400
            x = feed_epoch(t["t1"]) + off * 86400
            if e < f0 + 60 or x > f1 - 60:
                return False
        return True
    span = int((f1 - f0) // 86400)
    offs = {d: [o for o in range(-span, span + 1) if o != 0 and feasible(day_of[d], o)] for d in days}
    ind_means, blk_means = [], []
    for _ in range(N_CTRL):
        tot = 0.0
        for t in rows:                                                                       # independent: every trade moved by its own random whole number of days (time of day and hold kept)
            while True:
                o = rnd.randint(-span, span)
                if o != 0 and feasible([t], o):
                    break
            a, b = px(feed_epoch(t["t0"]) + o * 86400), px(feed_epoch(t["t1"]) + o * 86400)
            tot += t["side"] * (b - a) / a * 1e4
        ind_means.append(tot / len(rows))
        tot = 0.0
        for d in days:                                                                       # block: all trades of one UTC day move together (keeps the ladder structure)
            o = rnd.choice(offs[d])
            for t in day_of[d]:
                a, b = px(feed_epoch(t["t0"]) + o * 86400), px(feed_epoch(t["t1"]) + o * 86400)
                tot += t["side"] * (b - a) / a * 1e4
        blk_means.append(tot / len(rows))

    def summ(ms):
        s = sorted(ms)
        beat = sum(1 for m in ms if m >= his_mean) / len(ms)
        return {"control_mean_bps": round(sum(ms) / len(ms), 2), "control_sd_bps": round(st.pstdev(ms), 2), "control_p2_5_to_p97_5": [round(pctile(s, 0.025), 2), round(pctile(s, 0.975), 2)],
                "share_of_control_draws_at_or_above_his_mean": round(beat, 4)}
    his_ci = boot(mids, lambda x: sum(x) / len(x))
    long_only = [m for m, t in zip(mids, rows) if t["side"] == 1]
    return {"n_trades": len(rows), "excluded_for_missing_feed_minutes": len(pre) - len(rows), "his_mean_bps_mid_to_mid": round(his_mean, 2), "his_mean_bps_ci95": his_ci,
            "his_mean_bps_day_cluster_ci95": boot_cluster(rows, lambda t: t["t0"].date(), lambda t: t["side"] * (px(feed_epoch(t["t1"])) - px(feed_epoch(t["t0"]))) / px(feed_epoch(t["t0"])) * 1e4),
            "his_long_only_mean_bps": round(sum(long_only) / len(long_only), 2), "n_draws": N_CTRL, "independent_shift": summ(ind_means), "day_block_shift": summ(blk_means),
            "after_friction": {"his_mean_bps_after_3bps": round(his_mean - FRICTION_BPS, 2), "control_mean_after_3bps_independent": round(sum(ind_means) / len(ind_means) - FRICTION_BPS, 2),
                               "note": "the same 3 bps is subtracted from both sides, so the comparison does not change; shown to put the sizes in context"},
            "method": "Each trade keeps its side, its time of day and its hold time; only the DAY is moved (to a random other day in the 2025-06-10..09-26 Coinbase file). Return = mid to mid (Coinbase), "
                      "equal weight per trade, no costs. Independent: each trade gets its own random day. Block: all trades of one UTC day move together. 5,000 draws, seed fixed. "
                      "The share at or above his mean is a one-sided plain proportion, not a pre-registered test."}


# ---------------------------------------------------------------- (c) coded strategies on the same days
REPLAY_PROFILE = "vantage_btc_v1"
REPLAY_HOLD_CAP_H = 24
REPLAY_DAN2_PARAMS = {"entry": "E1", "drop": 0.01, "prox": 0.005, "buffer": 0.005, "reach": 0.03, "loss_limit": 0.05, "regime": "none", "session": "on", "macro": True, "blowoff": True}


def replay_bases():
    """((name, strategy factory, leverage), ...) for the two replayed configurations. Tested equal to the ledger rows p5dan2@none and p5bounce@none (tests/journal/test_attribution_ledger_match.py)."""
    from src.explore.dan_strat2 import DanStrat2
    from src.strategies import registry
    from src.strategies.benchmarks import ShortReversal
    p = REPLAY_DAN2_PARAMS
    return (("dan2", lambda: DanStrat2(p["entry"], p["drop"], p["prox"], p["buffer"], p["reach"], p["loss_limit"], p["regime"], p["session"], p["macro"], p["blowoff"]), registry.V1C_LEVERAGE),
            ("bounce2h", lambda: ShortReversal(2, 4), 2.0))


def replay_strategy(mk):
    from src.explore.conditions import ConditionGated, RandomGate
    return ConditionGated(mk(), RandomGate("always", 1.0, "always"), REPLAY_HOLD_CAP_H)


def replay_config(name, lev, prof):
    from src.explore import costs
    from src.strategies import registry
    return costs.run_config(registry.TrialSpec("attr_" + name, "none", {}, None, netting=False, intraday=False, leverage=lev), prof)


def run_replay():
    """Fixed, already-ledgered configurations replayed UNLEDGERED on development data only: Dan Strat 2.0 (phase 5 'p5dan2' none, the documented single parameter set) and the unconditioned
    2-hour bounce ('p5bounce' none). No parameter is varied or searched, nothing is written to the ledger, and the numbers are NOT trial results (docs/JOURNAL_AND_ATTRIBUTION.md)."""
    from src.backtester import load_pin
    from src.backtester.data import concat, load_csv
    from src.backtester.engine import simulate
    from src.explore import costs
    from src.explore.conditions import ConditionGated, RandomGate
    from src.explore.dan_strat2 import DanStrat2
    from src.strategies import registry
    from src.strategies.benchmarks import ShortReversal
    pin = load_pin()
    if pin.start_epoch != HOLDOUT_START_EPOCH or pin.symbol != "BTCUSDT":
        raise RuntimeError("holdout pin differs from the expected one")
    d = os.path.join(ROOT, "data", "raw", "binance")
    files, m = [], dt.date(REPLAY_FROM.year, REPLAY_FROM.month, 1)
    while (m.year, m.month) <= (2025, 9):
        files.append(os.path.join(d, "BTCUSDT_1m_%04d-%02d.csv" % (m.year, m.month)))
        m = dt.date(m.year + (m.month == 12), m.month % 12 + 1, 1)
    bars = concat("BTCUSDT", [load_csv(p, "BTCUSDT") for p in files])
    if bars.ts[-1] >= pin.start_epoch:
        bars = bars.slice(0, bisect.bisect_left(bars.ts, pin.start_epoch))
    i1 = bisect.bisect_left(bars.ts, int(REPLAY_TO.timestamp()))
    bars = bars.slice(0, i1)
    assert bars.ts[-1] < HOLDOUT_START_EPOCH
    prof = costs.load_profiles()[REPLAY_PROFILE]
    p = REPLAY_DAN2_PARAMS
    bases = replay_bases()
    out = {"data_rows": len(bars), "from": dt.datetime.utcfromtimestamp(bars.ts[0]).strftime("%Y-%m-%d"), "to": dt.datetime.utcfromtimestamp(bars.ts[-1]).strftime("%Y-%m-%d %H:%M"),
           "profile": REPLAY_PROFILE, "params_dan2": p, "strategies": {}}
    for name, mk, lev in bases:
        cfg = replay_config(name, lev, prof)
        strat = replay_strategy(mk)
        res = simulate(bars, strat, cfg)
        trs = []
        for t in res.trade_dicts():
            notional = t["qty"] * t["entry_price"]
            trs.append({"side": 1 if t["side"] > 0 else -1, "entry_ts": t["entry_ts"], "exit_ts": t["exit_ts"], "entry_price": t["entry_price"], "exit_price": t["exit_price"],
                        "bps_net": t["net"] / notional * 1e4, "bps_gross": (t["gross"] / notional * 1e4), "reason": t["reason"]})
        out["strategies"][name] = {"n_all": len(trs), "trades": trs}
        print("replayed %s: %d trades" % (name, len(trs)))
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(REPLAY, "w") as fh:
        json.dump(out, fh)
    return out


def analysis_c(pre, replay):
    w0 = min(t["t0"] for t in pre)
    w1 = max(t["t1"] for t in pre)
    w0e, w1e = int(w0.timestamp()), int(w1.timestamp())
    his_days = {t["t0"].date() for t in pre}
    ndays = (w1.date() - w0.date()).days + 1
    out = {"window_utc": [w0.strftime("%Y-%m-%d"), w1.strftime("%Y-%m-%d")], "days_in_window": ndays, "his_trading_days": len(his_days), "replay": {"data_to": replay["to"], "profile": replay["profile"],
           "note": "UNLEDGERED diagnostic replay of two fixed, previously ledgered configurations on development data; not trials, not a search; costs: 3 bps round trip and 18.2% yearly funding (profile v1)"}}
    for name, blob in replay["strategies"].items():
        trs = [t for t in blob["trades"] if w0e <= t["entry_ts"] <= w1e]
        for t in trs:
            t["day"] = dt.datetime.utcfromtimestamp(t["entry_ts"]).date()
        cdays = {t["day"] for t in trs}
        both = his_days & cdays
        cells = {"both": len(both), "only_him": len(his_days - cdays), "only_coded": len(cdays - his_days), "neither": ndays - len(his_days | cdays)}
        his_on = [t for t in pre if t["t0"].date() in cdays]
        his_off = [t for t in pre if t["t0"].date() not in cdays]
        co_on = [t for t in trs if t["day"] in his_days]
        co_off = [t for t in trs if t["day"] not in his_days]

        def cell(rows, key):
            v = [key(t) for t in rows]
            return {"n": len(v), "mean_bps": round(sum(v) / len(v), 2) if v else None, "ci95": boot(v, lambda x: sum(x) / len(x)) if v else None,
                    "day_cluster_ci95": boot_cluster(rows, lambda t: t["t0"].date() if "t0" in t else t["day"], key) if v else None}
        # same days, same unit (net bps of notional, costs and swap included on both sides)
        diffs = []
        for d in sorted(both):
            a = [t["bps_net"] for t in pre if t["t0"].date() == d]
            b = [t["bps_net"] for t in trs if t["day"] == d]
            diffs.append(sum(a) / len(a) - sum(b) / len(b))
        out[name] = {"coded_trades_in_window": len(trs), "coded_days_in_market": len(cdays), "day_overlap": cells,
                     "coded_all_days": cell(trs, lambda t: t["bps_net"]),
                     "his_trades_on_days_coded_was_in_market": cell(his_on, lambda t: t["bps_net"]), "his_trades_on_other_days": cell(his_off, lambda t: t["bps_net"]),
                     "coded_trades_on_days_he_traded": cell(co_on, lambda t: t["bps_net"]), "coded_trades_on_days_he_did_not": cell(co_off, lambda t: t["bps_net"]),
                     "same_day_difference_his_minus_coded_mean_bps": {"n_days": len(diffs), "mean": round(sum(diffs) / len(diffs), 2) if diffs else None,
                                                                      "ci95": boot(diffs, lambda x: sum(x) / len(x)) if diffs else None}}
    return out


# ---------------------------------------------------------------- (d) swap and cost drag
def nights(t0s, t1s):
    """Server-date weekdays whose midnight rollover a trade crossed (server time, as derive_vantage_costs.py counts crossings)."""
    out, d = [], t0s.date()
    while d < t1s.date():
        out.append(d)
        d += dt.timedelta(days=1)
    return out


def analysis_d(pre, feed, fac):
    px = make_price(feed)
    rows = []
    for t in pre:
        ns = nights(t["server_t0"], t["server_t1"])
        v1 = v2a = v2b = 0.0
        for d in ns:
            if t["side"] != 1:
                continue
            roll = dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone.utc) + dt.timedelta(days=1) - dt.timedelta(hours=SERVER_H)           # the server midnight that ends date d
            p = px(int(roll.timestamp())) or t["entry"]
            notional = t["lots"] * p * fac
            wd = d.weekday()
            if wd in V1_NIGHTS:
                v1 += notional * V1_NIGHT_PCT / 100.0
            night = notional * V2_ANNUAL_PCT / 100.0 / 365.0
            v2a += night * (3 if wd == 4 else 1)                                       # literal: every night once, Friday three times
            v2b += 0.0 if wd in (5, 6) else night * (3 if wd == 4 else 1)              # MT5 convention: the Friday triple stands in for Saturday and Sunday
        rows.append({"n_nights": len(ns), "friday": any(d.weekday() == 4 for d in ns), "actual": -t["swap"], "v1": v1, "v2a": v2a, "v2b": v2b, "t": t})
    crossing = [r for r in rows if r["n_nights"] > 0]
    gross = sum(t["pnl"] for t in pre)
    net = sum(t["net"] for t in pre)
    act, v1, v2a, v2b = (sum(r[k] for r in rows) for k in ("actual", "v1", "v2a", "v2b"))
    sum_notional = sum(t["notional_gbp"] for t in pre)
    return {"trades_crossing_a_rollover": len(crossing), "share": round(len(crossing) / len(pre), 3), "friday_night_crossings": sum(1 for r in rows if r["friday"]),
            "max_nights_held": max(r["n_nights"] for r in rows), "gross_pnl_gbp": round(gross, 2), "net_pnl_gbp_as_charged": round(net, 2), "swap_actually_charged_gbp": round(-act, 2),
            "swap_model_v1_gbp": round(-v1, 2), "swap_model_v2b_gbp": round(-v2b, 2), "swap_model_v2a_literal_gbp": round(-v2a, 2),
            "net_if_v1_charged": round(gross - v1, 2), "net_if_v2b_charged": round(gross - v2b, 2), "net_if_v2a_charged": round(gross - v2a, 2),
            "swap_as_share_of_gross_profit": round(act / sum(t["pnl"] for t in pre if t["pnl"] > 0), 4),
            "per_trade_swap_gbp_on_crossing_trades": {"actual_mean": round(sum(r["actual"] for r in crossing) / len(crossing), 2), "v2b_mean": round(sum(r["v2b"] for r in crossing) / len(crossing), 2)},
            "round_trip_friction_estimate_gbp": round(sum_notional * 2.91e-4, 2), "friction_note": "measured 2.91 bps of notional (UNVERIFIED, Coinbase reference); already INSIDE his fill prices, so it is in gross_pnl_gbp; shown so the drag can be seen",
            "gbp_per_usd_median": round(fac, 4), "models_note": "v1: 0.070% of position value on Mon, Tue, Thu, Fri nights (measured). v2b: 20%/365 a night, Friday x3, Saturday and Sunday nights 0 (the yearly total then equals 20%). v2a: literal, every night, "
                                                          "Friday x3 (28% more than 20% a year). All long positions only (BTC short swap 0). Position value taken at the rollover minute (Coinbase). Whether v2 applies to this account and its date is UNVERIFIED; "
                                                          "the 234 trades were charged under whatever Vantage applied in Jun to Sep 2025."}


# ---------------------------------------------------------------- main
def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    trades, fac = load()
    pre, post = split_holdout(trades)
    print("trades loaded: %d; closed before the holdout start (2025-10-01): %d; closed after (excluded from every comparison): %d" % (len(trades), len(pre), len(post)))
    feed = dvc._feed()
    feed_ok = {k: v for k, v in feed.items() if k < HOLDOUT_START_EPOCH}
    res = {"generated_for": "work order 6", "evidence_tier": "DESCRIPTIVE (no ledger trial, no holdout)", "n_loaded": len(trades), "n_before_holdout": len(pre), "n_after_holdout_excluded_from_comparisons": len(post),
           "plain_tally_all_trades": {"n": len(trades), "net_gbp": round(sum(t["net"] for t in trades), 2)}, "seed": SEED, "n_boot": N_BOOT}
    res["a_his_results"] = analysis_a(pre)
    res["b_random_entry_control"] = analysis_b(pre, feed_ok)
    res["d_swap_and_cost"] = analysis_d(pre, feed_ok, fac)
    if "--no-replay" in argv and os.path.exists(REPLAY):
        with open(REPLAY) as fh:
            replay = json.load(fh)
    else:
        replay = run_replay()
    res["c_coded_strategies_same_days"] = analysis_c(pre, replay)
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(RESULTS, "w") as fh:
        json.dump(res, fh, indent=1, default=str)
    print(json.dumps({k: res[k] for k in ("a_his_results",)}, indent=1, default=str)[:3500])
    print("wrote", RESULTS)
    return 0


if __name__ == "__main__":
    sys.exit(main())
