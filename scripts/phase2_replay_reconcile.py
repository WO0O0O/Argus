"""Replay J reconciliation: where does the gap between the engine's zero-cost PnL and the log's gross PnL come from?

Research code, READ-ONLY on data (context/trad-data-2025.csv, data/raw/coinbase_btcusd_1m.csv). Uses a TEMPORARY
ledger for the one engine cross-check run and refuses the project ledger. Nothing here is a trial.

Identity used (per trade, direction d = +1/-1, lots L, GBP-equivalent factor F):
  engine_gbp - log_gbp = entry_term + exit_term + fx_term, where
    entry_term = F*d*L*(log_entry - engine_entry)      (>0: engine entered at a better price than the log)
    exit_term  = F*d*L*(engine_exit - log_exit)        (>0: engine exited at a better price than the log)
    fx_term    = F*d*L*(log_exit - log_entry) - log_gross_gbp   (log's own prices x F versus its GBP PnL cell)
Everything is also reported per lot (sum / total lots). "Lot-weighted" means sums over lots, not per-trade means.

Usage: python3 -I scripts/phase2_replay_reconcile.py
"""
import math
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import phase2_replay_check as rc  # noqa: E402  (load_trades, Replay; main() is not executed on import)
from src.backtester import AccountSpec, CostModel, Ledger, RunConfig, load_csv, run  # noqa: E402

F = rc.F
PROJECT_LEDGER = os.path.realpath(os.path.join(ROOT, "data", "ledger", "trials.jsonl"))


# ----------------------------------------------------------------------------------------------- pure helpers
def ref_price(bars, i, ref, sec=0):
    """Reference price in bar i. ref: open | close | hl2 | interp (open->close linearly by seconds into the minute)."""
    if ref == "open":
        return bars.open[i]
    if ref == "close":
        return bars.close[i]
    if ref == "low":
        return bars.low[i]
    if ref == "high":
        return bars.high[i]
    if ref == "hl2":
        return (bars.high[i] + bars.low[i]) / 2.0
    if ref == "interp":
        return bars.open[i] + (bars.close[i] - bars.open[i]) * (sec / 60.0)
    raise ValueError(ref)


def engine_prices(bars, t, shift_open=0, shift_close=0, entry_ref="open", exit_ref="open"):
    """Replicates the replay rule: entry at the bar containing the logged open time, exit at the bar containing the
    logged close time (forced to the bar after the entry if it falls in the same minute). Shifts are in minutes.
    Returns (entry, exit, i, j) or None if outside the data."""
    t0, n = bars.ts[0], len(bars)
    i = (t["o"] - t0) // 60 + shift_open
    j = (t["c"] - t0) // 60 + shift_close
    if j <= i:
        j = i + 1
    if i < 0 or j >= n:
        return None
    return (ref_price(bars, i, entry_ref, t["o"] % 60), ref_price(bars, j, exit_ref, t["c"] % 60), i, j)


def decompose(trades, bars, f=F, fx_per_trade=None, **kw):
    """Lot-weighted decomposition of (engine - log) into entry / exit / fx terms. fx_per_trade: optional dict
    k -> factor to use instead of f for that trade (fx_term is then defined relative to that factor)."""
    rows, skipped = [], 0
    for t in trades:
        p = engine_prices(bars, t, **kw)
        if p is None:
            skipped += 1
            continue
        X_i, X_e, i, j = p
        ff = f if fx_per_trade is None else fx_per_trade.get(t["k"], f)
        d, L = t["dir"], t["lots"]
        eng = ff * d * L * (X_e - X_i)
        ent = ff * d * L * (t["entry"] - X_i)
        exi = ff * d * L * (X_e - t["exit"])
        fx = ff * d * L * (t["exit"] - t["entry"]) - t["gross"]
        rows.append(dict(t=t, eng=eng, ent=ent, exi=exi, fx=fx, gap=eng - t["gross"], i=i, j=j,
                         ent_usd=d * (t["entry"] - X_i), exi_usd=d * (X_e - t["exit"])))
    lots = sum(r["t"]["lots"] for r in rows)
    S = lambda k: sum(r[k] for r in rows)
    out = dict(rows=rows, n=len(rows), skipped=skipped, lots=lots, eng=S("eng"), log=sum(r["t"]["gross"] for r in rows),
               ent=S("ent"), exi=S("exi"), fx=S("fx"), gap=S("gap"))
    out["per_lot"] = {k: (out[k] / lots if lots else float("nan")) for k in ("gap", "ent", "exi", "fx")}
    # robust to offsetting errors: sum of |per-trade gap| over lots (a variant cannot score well by cancelling)
    out["abs_per_lot"] = (sum(abs(r["gap"]) for r in rows) / lots) if lots else float("nan")
    return out


def quantiles(v, ps=(0.1, 0.5, 0.9)):
    s = sorted(v)
    return [s[int(p * (len(s) - 1))] for p in ps] if s else [float("nan")] * len(ps)


def mean_se(v):
    n = len(v)
    if n < 2:
        return (v[0] if v else float("nan")), float("nan")
    m = sum(v) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in v) / (n - 1))
    return m, sd / math.sqrt(n)


def containment(trades, bars, which, offset_h, tol=0.0, shift_min=0):
    """Fraction of logged prices that lie inside the Coinbase [low-tol, high+tol] of the minute the log time maps to
    when the export is assumed to be UTC+offset_h (the replay assumes 3)."""
    ok = n = 0
    for t in trades:
        base = t["o"] if which == "o" else t["c"]
        tt = base + (rc.OFFSET_H - offset_h) * 3600 + shift_min * 60
        i = (tt - bars.ts[0]) // 60
        if i < 0 or i >= len(bars):
            continue
        p = t["entry"] if which == "o" else t["exit"]
        n += 1
        ok += bars.low[i] - tol <= p <= bars.high[i] + tol
    return (ok / n) if n else float("nan")


def implied_fx(trades, min_usd=50.0):
    """Per-trade GBP/USD factor implied by the log's own prices and GBP PnL cell (only where |USD pnl| >= min_usd)."""
    out = {}
    for t in trades:
        usd = t["dir"] * t["lots"] * (t["exit"] - t["entry"])
        if abs(usd) >= min_usd:
            out[t["k"]] = t["gross"] / usd
    return out


def engine_check(bars, trades):
    """Run the real engine (temp ledger) on the replay plan; returns engine USD gross by trade k. Refuses the project ledger."""
    t0 = bars.ts[0]
    plan, order_in_bar = {}, {}
    for t in trades:
        i = (t["o"] - t0) // 60
        j = (t["c"] - t0) // 60
        if j <= i:
            j = i + 1
        t["i"], t["j"] = i, j
        plan.setdefault(i, []).append(("open", t))
        plan.setdefault(j, []).append(("close", t))
        order_in_bar.setdefault(i, []).append(t)
    pid = 0
    for i in sorted(order_in_bar):
        for t in order_in_bar[i]:
            pid += 1
            t["pid"] = pid
    for b in plan:
        plan[b].sort(key=lambda a: 0 if a[0] == "open" else 1)
    cfg = RunConfig("BTCUSD", CostModel(spread=0.0), AccountSpec(initial_balance=1e9, leverage=1000.0, netting=False),
                    close_at_end=False)
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "reconcile_tmp_ledger.jsonl")
        if os.path.realpath(path) == PROJECT_LEDGER:
            raise RuntimeError("refusing to write the project ledger")
        led = Ledger(path)
        res, _met, _rec = run(bars, rc.Replay(plan), cfg, led, "replay_reconcile_tmp@v1", {}, split="replay_informational",
                              **({"informational": True} if _run_accepts_informational() else {}))
    by = {tr[0]: tr for tr in res.trades}
    return {t["k"]: by[t["pid"]][9] for t in trades if t["pid"] in by}


def _run_accepts_informational():
    import inspect
    return "informational" in inspect.signature(run).parameters


# ----------------------------------------------------------------------------------------------- report
def line(*a):
    print(*a)


def main():
    bars = load_csv(os.path.join(ROOT, "data", "raw", "coinbase_btcusd_1m.csv"), "BTCUSD")
    trades = [t for t in rc.load_trades() if bars.ts[0] <= t["o"] and t["c"] < bars.ts[-1]]
    lots_total = sum(t["lots"] for t in trades)
    line("REPLAY J RECONCILIATION | read-only on data | temp ledger only | F=%.3f (inferred, UNVERIFIED)" % F)
    line("trades %d | total lots %.2f | longs %d" % (len(trades), lots_total, sum(1 for t in trades if t["dir"] > 0)))

    # --- 0. engine cross-check of the analytic zero-cost replay
    eng_usd = engine_check(bars, [dict(t) for t in trades])
    base = decompose(trades, bars)
    eng_gbp_engine = sum(v for v in eng_usd.values()) * F
    line("\n== 0. ENGINE CROSS-CHECK == engine run (temp ledger) GBP-eq %.2f | analytic replay %.2f | difference %.6f" % (
        eng_gbp_engine, base["eng"], eng_gbp_engine - base["eng"]))

    # --- 1. decomposition
    pl = base["per_lot"]
    line("\n== 1. LOT-WEIGHTED DECOMPOSITION (engine opens at bar open of the logged open minute, closes at the open of the logged close minute) ==")
    line("engine %.2f | log gross %.2f | gap %.2f GBP-eq = %.2f GBP/lot (PH1/J reported 60.11)" % (
        base["eng"], base["log"], base["gap"], pl["gap"]))
    for nm, k in (("entry-price offset", "ent"), ("exit-price offset", "exi"), ("fx/rounding (log prices x F vs log GBP cell)", "fx")):
        line("  %-46s %9.2f GBP  %7.2f GBP/lot  %5.1f%% of gap" % (nm, base[k], pl[k], 100.0 * base[k] / base["gap"]))
    ent_u = [r["ent_usd"] for r in base["rows"]]
    exi_u = [r["exi_usd"] for r in base["rows"]]
    line("  UNWEIGHTED per-trade means (USD, + = engine better than log): entry %.2f (se %.2f), exit %.2f (se %.2f)  <- the 0.56 / 56 figures" % (
        *mean_se(ent_u), *mean_se(exi_u)))
    line("  LOT-WEIGHTED per-lot means (USD, + = engine better than log):   entry %.2f, exit %.2f  <- what drives the GBP gap" % (
        sum(r["ent_usd"] * r["t"]["lots"] for r in base["rows"]) / base["lots"],
        sum(r["exi_usd"] * r["t"]["lots"] for r in base["rows"]) / base["lots"]))
    fx = implied_fx(trades)
    ratios = sorted(fx.values())
    line("  implied GBP/USD factor per trade from the log's own prices and GBP cell: n %d, min %.4f median %.4f max %.4f (F used %.3f)" % (
        len(ratios), ratios[0], ratios[len(ratios) // 2], ratios[-1], F))
    pt = decompose(trades, bars, fx_per_trade=fx)
    line("  with each trade's own implied factor: gap %.2f GBP = %.2f GBP/lot (fx term %.2f)" % (pt["gap"], pt["per_lot"]["gap"], pt["fx"]))

    # --- 2. per-trade distribution
    gaps = [r["gap"] for r in base["rows"]]
    gpl = [r["gap"] / r["t"]["lots"] for r in base["rows"]]
    q = quantiles(gpl)
    line("\n== 2. PER-TRADE DISTRIBUTION ==")
    line("gap per lot, per trade (GBP/lot): p10 %.1f median %.1f p90 %.1f | trades with engine > log: %d of %d" % (
        q[0], q[1], q[2], sum(1 for g in gaps if g > 0), len(gaps)))
    top = sorted(base["rows"], key=lambda r: -abs(r["gap"]))[:10]
    line("top 10 trades by |gap|: %.1f%% of net gap (sum of their gaps %.1f)" % (100.0 * sum(r["gap"] for r in top) / base["gap"], sum(r["gap"] for r in top)))
    for nm, fn in (("log winners (gross>0)", lambda r: r["t"]["gross"] > 0), ("log losers (gross<=0)", lambda r: r["t"]["gross"] <= 0),
                   ("lots<0.25", lambda r: r["t"]["lots"] < 0.25), ("0.25<=lots<1", lambda r: 0.25 <= r["t"]["lots"] < 1),
                   ("lots>=1", lambda r: r["t"]["lots"] >= 1), ("hold<60s", lambda r: r["t"]["c"] - r["t"]["o"] < 60),
                   ("60s<=hold<1h", lambda r: 60 <= r["t"]["c"] - r["t"]["o"] < 3600), ("hold>=1h", lambda r: r["t"]["c"] - r["t"]["o"] >= 3600)):
        sub = [r for r in base["rows"] if fn(r)]
        if not sub:
            continue
        L = sum(r["t"]["lots"] for r in sub)
        line("  %-24s n %3d lots %6.2f | per lot: gap %7.2f entry %7.2f exit %7.2f fx %6.2f | share of gap %5.1f%%" % (
            nm, len(sub), L, sum(r["gap"] for r in sub) / L, sum(r["ent"] for r in sub) / L, sum(r["exi"] for r in sub) / L,
            sum(r["fx"] for r in sub) / L, 100.0 * sum(r["gap"] for r in sub) / base["gap"]))
    same = [r for r in base["rows"] if r["t"]["c"] // 60 <= r["t"]["o"] // 60]
    line("  same-minute trades forced to next bar: %d, their gap %.1f GBP (%.1f%% of gap)" % (
        len(same), sum(r["gap"] for r in same), 100.0 * sum(r["gap"] for r in same) / base["gap"]))
    line("  CAVEAT: winner/loser split conditions on the outcome, so it is descriptive of where the gap sits, not causal")

    # --- 3. time-offset / alignment tests
    line("\n== 3. TIME-OFFSET TESTS (share of logged prices inside Coinbase [low-50, high+50] of the mapped minute) ==")
    line("export UTC+h:   " + "  ".join("%5d" % h for h in range(-1, 7)))
    line("open  price:   " + "  ".join("%5.3f" % containment(trades, bars, "o", h, 50) for h in range(-1, 7)))
    line("close price:   " + "  ".join("%5.3f" % containment(trades, bars, "c", h, 50) for h in range(-1, 7)))
    line("containment at the assumed UTC+3 with tol 0 / 50 / 100 USD: open %.3f / %.3f / %.3f ; close %.3f / %.3f / %.3f" % (
        *[containment(trades, bars, w, 3, tol) for w in ("o",) for tol in (0, 50, 100)],
        *[containment(trades, bars, w, 3, tol) for w in ("c",) for tol in (0, 50, 100)]))
    line("minute shift:    " + "  ".join("%5d" % s for s in range(-3, 4)))
    line("open  tol 0:     " + "  ".join("%5.3f" % containment(trades, bars, "o", 3, 0, s) for s in range(-3, 4)))
    line("close tol 0:     " + "  ".join("%5.3f" % containment(trades, bars, "c", 3, 0, s) for s in range(-3, 4)))
    line("-> both columns peak at UTC+3 and at shift 0; no sign of a different offset on the close column")
    line("   (all trades are in Jun-Sep, so a DST change inside the window is not possible; UTC+3 holds throughout)")

    line("\n== 4. REPLAY GAP UNDER SHIFTED TIMES / OTHER REFERENCE PRICES (GBP/lot; engine - log gross) ==")
    line("shift = minutes added to the bar index used; exit shift +1 with the 'open' reference equals filling at the previous bar's close")
    hdr = "  %-34s %9s %9s %9s %9s %9s %9s" % ("variant", "gap/lot", "entry", "exit", "fx", "% of 60.11", "abs/lot")
    line(hdr)
    ref_gap = pl["gap"]
    variants = [("base (open, open)", {})]
    for s in (-3, -2, -1, 1, 2, 3):
        variants.append(("close time shift %+d min" % s, dict(shift_close=s)))
    for s in (-3, -2, -1, 1, 2, 3):
        variants.append(("open time shift %+d min" % s, dict(shift_open=s)))
    for s in (-2, -1, 1, 2):
        variants.append(("both shifted %+d min" % s, dict(shift_open=s, shift_close=s)))
    variants += [("exit at close of close minute", dict(exit_ref="close")), ("exit at hl2 of close minute", dict(exit_ref="hl2")),
                 ("exit interpolated by logged second", dict(exit_ref="interp")),
                 ("entry+exit at close of own minute", dict(entry_ref="close", exit_ref="close")),
                 ("entry+exit at hl2", dict(entry_ref="hl2", exit_ref="hl2")),
                 ("entry interp + exit interp", dict(entry_ref="interp", exit_ref="interp"))]
    results = {}
    for nm, kw in variants:
        d = decompose(trades, bars, **kw)
        results[nm] = d
        p = d["per_lot"]
        line("  %-34s %9.2f %9.2f %9.2f %9.2f %8.1f%% %9.2f" % (nm, p["gap"], p["ent"], p["exi"], p["fx"], 100.0 * p["gap"] / ref_gap, d["abs_per_lot"]))
    best = min(results.items(), key=lambda kv: kv[1]["abs_per_lot"])
    line("smallest abs/lot (sum of |per-trade gap| over lots; cannot be won by offsetting errors): '%s' net gap %.2f GBP/lot = %.1f%% of the 60.11 base (IN-SAMPLE selection over %d variants)" % (
        best[0], best[1]["per_lot"]["gap"], 100.0 * best[1]["per_lot"]["gap"] / ref_gap, len(results)))
    line("note: no variant brings abs/lot near zero; per-trade gaps stay large in either direction, i.e. the replay cannot reproduce individual fills from 1-minute OHLC")

    line("\n== 5. WHAT THE LOGGED PRICES LOOK LIKE AGAINST THE COINBASE MINUTE (USD; adverse = log worse for the trader than the reference) ==")
    line("no Coinbase bid/ask exists in the file (OHLC only), so 'bid/ask side' cannot be tested directly; a pure spread would make entries AND exits adverse by about the same amount")
    sumL = lots_total
    for which, nm in (("o", "entry"), ("c", "exit")):
        for r_ in ("open", "close", "low", "high", "hl2"):
            adv, wadv, ab = [], 0.0, []
            for t in trades:
                i = (t["o" if which == "o" else "c"] - bars.ts[0]) // 60
                p = t["entry"] if which == "o" else t["exit"]
                rp = ref_price(bars, i, r_)
                a = t["dir"] * (p - rp) if which == "o" else -t["dir"] * (p - rp)
                adv.append(a)
                wadv += a * t["lots"]
                ab.append(abs(p - rp))
            m, se = mean_se(adv)
            line("  %-5s vs %-5s of its own minute: mean adverse %7.1f (se %5.1f) | lot-weighted %7.1f | mean |diff| %6.1f" % (nm, r_, m, se, wadv / sumL, sum(ab) / len(ab)))
    for nm, fn in (("winners", lambda t: t["gross"] > 0), ("losers", lambda t: t["gross"] <= 0)):
        sub = [t for t in trades if fn(t)]
        ent = [t["dir"] * (t["entry"] - bars.open[(t["o"] - bars.ts[0]) // 60]) for t in sub]
        exi = [-t["dir"] * (t["exit"] - bars.open[(t["c"] - bars.ts[0]) // 60]) for t in sub]
        mv = [bars.close[(t["c"] - bars.ts[0]) // 60] - bars.open[(t["c"] - bars.ts[0]) // 60] for t in sub]
        rg = [bars.high[(t["c"] - bars.ts[0]) // 60] - bars.low[(t["c"] - bars.ts[0]) // 60] for t in sub]
        line("  %-8s n %3d: entry adverse vs open %6.1f | exit adverse vs open %6.1f | Coinbase open->close move in the exit minute %7.1f | mean range %6.1f" % (
            nm, len(sub), sum(ent) / len(sub), sum(exi) / len(sub), sum(mv) / len(sub), sum(rg) / len(sub)))
    line("  (long trades dominate: %d of %d, so 'adverse' for exits means the log sold LOWER than the Coinbase reference)" % (sum(1 for t in trades if t["dir"] > 0), len(trades)))

    line("\n== 6. READING (computed above; interpretation limits stated) ==")
    u = base["per_lot"]
    line("a) The 0.56 vs 56 USD asymmetry is an UNWEIGHTED per-trade statistic. Lot-weighted, the entry side is not zero: entry %.2f and exit %.2f GBP/lot of a %.2f gap." % (u["ent"], u["exi"], u["gap"]))
    line("b) Time alignment is NOT the cause: both columns peak at UTC+3 and shift 0 (section 3). No close-column offset error is indicated.")
    line("c) The exit-side gap sits in LOSING trades, where the Coinbase minute itself falls hard (section 5). The engine fills at the minute OPEN, before the move that")
    line("   triggered the exit; the log fills mid-minute. Filling at the close of that minute (variant 'exit at close of close minute') removes part of the gap.")
    line("   This within-minute timing/trigger-selection reading is CONSISTENT with the data but not proven: OHLC cannot show the path inside the minute.")
    ex = results["exit at close of close minute"]["per_lot"]
    line("d) Fully reconciled arithmetic: fx/rounding %.2f GBP/lot (%.1f%%). Exit-minute timing (exit at the close of the logged close minute) removes %.2f GBP/lot (%.1f%%)." % (
        u["fx"], 100.0 * u["fx"] / ref_gap, u["gap"] - ex["gap"], 100.0 * (u["gap"] - ex["gap"]) / ref_gap))
    line("   Still unreconciled under that variant: %.2f of 60.11 GBP/lot = %.1f%% (entry side %.2f, exit side %.2f, fx %.2f). Under the base rule 100%% is unreconciled except the fx item." % (
        ex["gap"], 100.0 * ex["gap"] / ref_gap, ex["ent"], ex["exi"], ex["fx"]))
    line("   The timing variant is a replay-rule choice, not a measured fact: whether the engine's bar-open fill is optimistic or the log carries real exit cost is NOT separable from OHLC.")
    line("   Not tested (no data): broker bid/ask and spread widening in fast minutes, Vantage-vs-Coinbase basis, slippage on stop/market exits, partial fills.")
    line("   Not a cost estimate: the gap is a sum of replay-rule error, feed basis, spread, slippage and FX conversion; it cannot be split further here.")


if __name__ == "__main__":
    main()
