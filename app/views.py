"""Read-only analysis views for the app: per-trade view, equity zoom, period re-cuts, the Phase 5 conditions grid, the costs panel, the alerts panel and the
"what is proven" strip. Everything is computed from stored files (results lines, analysis outputs, config, the alert loop's own files); nothing is written, no
backtest is run, no ledger line is added. A period re-cut is ANALYSIS of stored equity, not a test, and is labelled so wherever it is shown.
"""
import bisect
import calendar
import datetime
import json
import math
import os
import re
import threading
import time

from src.alerts.forward_log import ForwardLog          # read-only use: the same delivery_state the alert loop and `status` use
from app.data import (EVAL_START_DAY, MAX_STR, ROOT, _num, day_to_iso, describe, drawdown_series, eval_curve, primary_scenario, scenario_text, ts_to_iso)

P5_RESULTS = os.path.join(ROOT, "data", "phase5", "results.jsonl")
P5_ANALYSIS = os.path.join(ROOT, "data", "phase5", "analysis.json")
P3_RESULTS = os.path.join(ROOT, "data", "phase3", "results.jsonl")
LEDGER = os.path.join(ROOT, "data", "ledger", "trials.jsonl")
COSTS = os.path.join(ROOT, "config", "cost_profiles.json")
APPROVED = os.path.join(ROOT, "config", "alerts_approved.json")
ALERTS_DIR = os.path.join(ROOT, "data", "alerts")
MAX_TABLE_TRADES = 500
MAX_CHART_TRADES = 4000
MAX_PERIOD_ROWS = 300
MAX_LOG_TAIL = 2_000_000
MAX_LOG_WHOLE = 20_000_000
HEARTBEAT_FRESH_S = 600
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
EPOCH = datetime.date(1970, 1, 1)

BASES = (
    ("p5dip1sr", "Generic dip buyer, 1% fall, exit at resistance", "Inspired by Dan Strat; it is NOT Dan Strat 2.0."),
    ("p5dip2f2", "Generic dip buyer, 2% fall, fixed 2% target", "Inspired by Dan Strat; it is NOT Dan Strat 2.0."),
    ("p5bounce", "Hourly bounce after a 1% two-hour fall", "Buy after the fall, hold four hours."),
    ("p5dan2", "Dan Strat 2.0 (one fixed documented parameter set)", "The real strategy with its own session, blow-off and flat-by-20:00 rules."),
)
CONDITIONS = (
    ("S_asia", "Asia session 00-08 UTC"), ("S_london", "London 08-12 UTC"), ("S_overlap", "Overlap 12-17 UTC"), ("S_evening", "Evening 17-22 UTC"),
    ("M_pre", "3 h to 30 min before a US release"), ("M_post", "30 min to 3 h after a release"), ("M_later", "3 to 12 h after a release"),
    ("D_mon", "Mondays"), ("D_midweek", "Tuesday to Thursday"), ("D_fri", "Fridays"), ("D_weekend", "Weekends"),
    ("V_low", "Low volatility"), ("V_high", "High volatility"),
    ("L_fall4h", "After a 3% fall in 4 h"), ("L_rise4h", "After a 3% rise in 4 h"), ("L_fall24h", "After a 5% fall in 24 h"),
)


def _sig(path):
    try:
        st = os.stat(path)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def iso_to_day(s):
    if not isinstance(s, str) or not DATE_RE.match(s):
        return None
    try:
        return (datetime.date.fromisoformat(s) - EPOCH).days
    except ValueError:
        return None


def regime_by_day(btc_days, btc_closes, lag=90, bull=0.20, bear=-0.20):
    """Same definition as the Phase 3 classifier (src/strategies/stats.py): label per day from closes of EARLIER days only; None where there is no history."""
    out = {}
    for i, d in enumerate(btc_days):
        k = i - 1 - lag
        if k < 0:
            out[d] = None
            continue
        r = btc_closes[i - 1] / btc_closes[k] - 1.0
        out[d] = "bull" if r > bull else ("bear" if r < bear else "range")
    return out


def window_stats(days, eq, keep, start_day=EVAL_START_DAY):
    """Daily returns on kept days (from start_day), compounded, plus Sharpe (annualised x sqrt 365) and the worst fall of the compounded curve over those days."""
    rets = []
    for i in range(1, min(len(days), len(eq))):
        a, b = eq[i - 1], eq[i]
        if isinstance(a, (int, float)) and isinstance(b, (int, float)) and a > 0 and days[i] >= start_day and keep(days[i]):
            rets.append(b / a - 1.0)
    if not rets:
        return {"nDays": 0, "ret": None, "sharpe": None, "maxDrawdown": None}
    v, curve = 1.0, []
    for r in rets:
        v *= 1.0 + r
        curve.append(v)
    m = sum(rets) / len(rets)
    sd = math.sqrt(sum((x - m) ** 2 for x in rets) / (len(rets) - 1)) if len(rets) > 1 else 0.0
    dd = drawdown_series(curve)
    return {"nDays": len(rets), "ret": v - 1.0, "sharpe": (m / sd * math.sqrt(365)) if sd > 0 else None, "maxDrawdown": max(dd) if dd else None}


def derive_trade_pnl(days, eq, trades):
    """Per-trade profit and loss is NOT stored. It can be derived honestly only for a trade that is the ONLY trade touching every UTC day it spans: then the change in the
    stored daily equity over those days is that trade's result (costs and funding included). Returns a list parallel to `trades` of (pnl_money, pnl_pct) or (None, None)."""
    n = len(days)
    count = {}
    spans = []
    for t in trades:
        d0, d1 = int(t[0]) // 86400, int(t[1]) // 86400
        spans.append((d0, d1))
        for d in range(d0, d1 + 1):
            count[d] = count.get(d, 0) + 1
    out = []
    for d0, d1 in spans:
        if any(count.get(d, 0) != 1 for d in range(d0, d1 + 1)):
            out.append((None, None))
            continue
        i0 = bisect.bisect_left(days, d0)
        i1 = bisect.bisect_right(days, d1) - 1
        if i0 >= n or i1 < i0 or i0 == 0 or days[i0] != d0 or days[i1] != d1 or days[i0 - 1] != d0 - 1:
            out.append((None, None))
            continue
        base, end = eq[i0 - 1], eq[i1]
        if not (isinstance(base, (int, float)) and isinstance(end, (int, float)) and base > 0):
            out.append((None, None))
            continue
        out.append((end - base, end / base - 1.0))
    return out


class Views:
    def __init__(self, store, p5_results=P5_RESULTS, p5_analysis=P5_ANALYSIS, p3_results=P3_RESULTS, ledger=LEDGER, costs=COSTS, alerts_dir=ALERTS_DIR, approved=APPROVED):
        self.store = store
        self.p5_results, self.p5_analysis, self.p3_results, self.ledger = p5_results, p5_analysis, p3_results, ledger
        self.costs_path, self.alerts_dir, self.approved_path = costs, alerts_dir, approved
        self._p5sig, self._p5runs, self._p5an = None, {}, None
        self._p5lock = threading.RLock()
        self._btc = {}

    # ---- loading (cached on file signatures)
    def _p5(self):
        with self._p5lock:                                  # the server is threaded: one loader at a time, so a reader never sees a half-built dict
            self._p5_load()

    def _p5_load(self):
        sig = (_sig(self.p5_results), _sig(self.p5_analysis))
        if sig == self._p5sig:
            return
        runs, an = {}, None
        if sig[0] is not None:
            try:
                with open(self.p5_results, "r", encoding="utf-8") as fh:
                    for line in fh:
                        try:
                            r = json.loads(line)
                        except ValueError:
                            continue
                        if isinstance(r, dict) and r.get("type") == "run" and isinstance(r.get("strategy_id"), str):
                            runs[r["strategy_id"]] = r
            except OSError:
                runs = {}
        if sig[1] is not None:
            try:
                with open(self.p5_analysis, "r", encoding="utf-8") as fh:
                    an = json.load(fh)
                if not isinstance(an, dict) or not isinstance(an.get("configs"), dict):
                    an = None
            except (OSError, ValueError):
                an = None
        self._p5sig, self._p5runs, self._p5an = sig, runs, an

    def _regimes(self):
        for path in (self.p5_results, self.p3_results):
            sig = _sig(path)
            if sig is None:
                continue
            hit = self._btc.get(path)
            if hit and hit[0] == sig:
                return hit[1]
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    first = json.loads(fh.readline())
                if first.get("type") == "meta" and first.get("btc_days") and first.get("btc_closes"):
                    reg = regime_by_day(first["btc_days"], first["btc_closes"])
                    self._btc[path] = (sig, reg)
                    return reg
            except (OSError, ValueError):
                continue
        return None

    def _p5_cap(self):
        """Number of configurations registered for the Phase 5 search, from its registration line in the ledger (read-only)."""
        try:
            with open(self.ledger, "r", encoding="utf-8") as fh:
                for line in fh:
                    if '"search_plan_p5"' in line:
                        e = json.loads(line)
                        if e.get("event") == "search_plan_p5" and isinstance(e.get("cap"), int):
                            return e["cap"]
        except (OSError, ValueError):
            pass
        return None

    def find_run(self, run_id):
        """(sid, scenario, group, record) for a run id from Phase 3, 4, the page's exploratory runs or Phase 5; else None."""
        if not isinstance(run_id, str) or len(run_id) > MAX_STR or "~" not in run_id:
            return None
        sid, scn = run_id.rsplit("~", 1)
        self._p5()
        r = self._p5runs.get(sid)
        if r is not None and r.get("scenario") == scn:
            return sid, scn, "phase5", r
        st = self.store
        with st._lock:
            st._refresh()
            f = st._find(run_id)
            if f is None:
                return None
            st._refresh_p4()
            if (f[0], f[1]) in st._runs:
                grp = "phase3"
            elif (f[0], f[1]) in st._p4:
                grp = "phase4"
            else:
                grp = "exploratory"
            return f[0], f[1], grp, f[2]

    # ---- 1. per-trade view
    def trades(self, run_id):
        f = self.find_run(run_id)
        if f is None:
            return None
        sid, scn, grp, r = f
        days, eq = r.get("days") or [], r.get("equity") or []
        raw = [t for t in (r.get("trades") or []) if isinstance(t, list) and len(t) == 3 and all(_num(x) is not None for x in t)]
        base = {"id": "%s~%s" % (sid, scn), "strategyId": sid, "plain": describe(sid, r.get("params")) if grp != "phase5" else sid, "group": grp,
                "scenarioText": scenario_text(scn) if grp != "phase5" else scn}
        if not raw:
            base.update({"hasTrades": False, "note": "No trades are stored for this run, so there is no per-trade view."})
            return base
        pnl = derive_trade_pnl(days, eq, raw)
        rows = []
        for t, (m, p) in zip(raw, pnl):
            rows.append({"entry": ts_to_iso(t[0]), "exit": ts_to_iso(t[1]), "entryDay": int(t[0]) // 86400, "hours": round((t[1] - t[0]) / 3600.0, 2),
                         "notional": t[2], "pnl": m, "pnlPct": p})
        got = [x for x in rows if x["pnlPct"] is not None]
        wins = sum(1 for x in got if x["pnlPct"] > 0)
        hold = sorted(x["hours"] for x in rows)
        chart = [{"d": x["entryDay"], "p": x["pnlPct"]} for x in got][-MAX_CHART_TRADES:]
        lo, hi = (min(x["pnlPct"] for x in got), max(x["pnlPct"] for x in got)) if got else (0.0, 0.0)
        bins = []
        if got and hi > lo:
            k = 24
            counts = [0] * k
            for x in got:
                counts[min(k - 1, int((x["pnlPct"] - lo) / (hi - lo) * k))] += 1
            bins = [{"from": lo + (hi - lo) * i / k, "to": lo + (hi - lo) * (i + 1) / k, "n": c} for i, c in enumerate(counts)]
        base.update({
            "hasTrades": True, "tradesTotal": len(rows), "derivable": len(got), "winShare": (wins / len(got)) if got else None,
            "medianHours": hold[len(hold) // 2], "meanNotional": sum(x["notional"] for x in rows) / len(rows),
            "table": rows[-MAX_TABLE_TRADES:], "tableNote": ("Showing the latest %d of %d trades." % (min(MAX_TABLE_TRADES, len(rows)), len(rows))),
            "chart": chart, "hist": bins,
            "note": ("The engine stores each trade's entry time, exit time and size only, not its profit. Profit and loss here is DERIVED and APPROXIMATE: it is the change in the stored "
                     "daily equity over the days a trade spans, and only for trades that are the sole trade touching each of those days (%d of %d trades). Where trades overlap on a day "
                     "the result cannot be split honestly, so it is left blank rather than invented. The figure includes costs and funding as the engine charged them. The winning share "
                     "covers ONLY those isolated trades, which are not a random sample (busy periods are excluded), so treat it as selection-biased." % (len(got), len(rows))),
        })
        return base

    # ---- 2. equity detail with zoom
    def equity(self, run_id, d_from=None, d_to=None):
        f = self.find_run(run_id)
        if f is None:
            return None
        sid, scn, grp, r = f
        days, eq = r.get("days") or [], r.get("equity") or []
        pts = [(d, e) for d, e in zip(days, eq) if isinstance(e, (int, float)) and e > 0]
        if len(pts) < 2:
            return {"id": "%s~%s" % (sid, scn), "empty": True, "note": "No daily equity series is stored for this run."}
        lo_d = d_from if d_from is not None else max(EVAL_START_DAY, pts[0][0])
        hi_d = d_to if d_to is not None else pts[-1][0]
        sel = [(d, e) for d, e in pts if lo_d <= d <= hi_d]
        if len(sel) < 2:
            return {"id": "%s~%s" % (sid, scn), "empty": True, "first": day_to_iso(pts[0][0]), "last": day_to_iso(pts[-1][0]), "note": "Fewer than two stored days in that range."}
        base = sel[0][1]
        curve = [100.0 * e / base for _, e in sel]
        dd = drawdown_series(curve)
        st = window_stats([d for d, _ in sel], [e for _, e in sel], lambda d: True, start_day=sel[0][0] + 1)
        return {"id": "%s~%s" % (sid, scn), "empty": False, "group": grp, "first": day_to_iso(pts[0][0]), "last": day_to_iso(pts[-1][0]),
                "from": day_to_iso(sel[0][0]), "to": day_to_iso(sel[-1][0]), "days": [d for d, _ in sel], "equity": [round(v, 4) for v in curve],
                "drawdown": [round(v, 6) for v in dd], "stats": st,
                "note": "Daily closing equity only (one point per UTC day): the stored runs do not keep intraday equity. Growth of 100 from the first day shown."}

    # ---- 3. periods
    def periods(self, group, kind, value=None, d_from=None, d_to=None):
        reg = self._regimes() if kind == "regime" else None
        if kind == "year":
            y = int(value)
            keep = lambda d: datetime.date.fromordinal(EPOCH.toordinal() + d).year == y
            label = "calendar year %d" % y
        elif kind == "regime":
            if reg is None:
                return {"error": "Market regimes need the BTC series stored with the results; it is not available."}
            keep = lambda d: reg.get(d) == value
            label = "%s market days (Phase 3 classifier: 90-day trailing return above +20%% bull, below -20%% bear)" % value
        else:
            keep = lambda d: d_from <= d <= d_to
            label = "%s to %s" % (day_to_iso(d_from), day_to_iso(d_to))
        recs = []
        if group == "phase5":
            self._p5()
            recs = [(sid, "vantage_btc_v1", r) for sid, r in sorted(self._p5runs.items())]
        elif group == "phase4":
            st = self.store
            with st._lock:
                st._refresh_p4()
                recs = [(sid, scn, r) for (sid, scn), r in sorted(st._p4.items())]
        else:
            st = self.store
            with st._lock:
                st._refresh()
                recs = [(sid, scn, r) for (sid, scn), r in sorted(st._runs.items()) if scn == primary_scenario(sid)]
        rows = []
        for sid, scn, r in recs[:MAX_PERIOD_ROWS]:
            days, eq = r.get("days") or [], r.get("equity") or []
            w = window_stats(days, eq, keep)
            tr = [t for t in (r.get("trades") or []) if isinstance(t, list) and len(t) == 3 and _num(t[0]) is not None]
            n_tr = sum(1 for t in tr if int(t[0]) // 86400 >= EVAL_START_DAY and keep(int(t[0]) // 86400))
            rows.append({"id": "%s~%s" % (sid, scn), "strategyId": sid, "plain": describe(sid, r.get("params")) if group != "phase5" else sid,
                         "ret": w["ret"], "sharpe": w["sharpe"], "maxDrawdown": w["maxDrawdown"], "nDays": w["nDays"], "nTrades": n_tr if r.get("trades") else None})
        return {"group": group, "kind": kind, "label": label, "rows": rows, "truncated": len(recs) > MAX_PERIOD_ROWS,
                "note": ("A RE-CUT of stored daily equity for analysis only. It is not a test: no backtest was run, no trial was added, and picking the best period after looking is "
                         "exactly the selection the deflated statistics exist to guard against. Regime and custom cuts compound only the days inside the cut. Trade counts are trades "
                         "that opened inside the cut.")}

    # ---- 4. Phase 5 conditions grid
    @staticmethod
    def _cell(sid, cfg, rec):
        if cfg:
            fc = cfg.get("funding_corrected_pp") or {}
            return {"present": True, "id": sid, "trades": cfg.get("n_trades"), "timeInMarket": cfg.get("time_in_market"), "ret": cfg.get("total_return"),
                    "fundSingle": fc.get("single_wed"), "fundTriple": fc.get("triple_wed"), "stressPp": cfg.get("cost_stress_drag_pp"),
                    "label": cfg.get("label"), "underpowered": bool(cfg.get("underpowered")), "dsr": (cfg.get("dsr") or {}).get("dsr"), "candidate": bool(cfg.get("candidate")),
                    "perm": cfg.get("perm_p_vs_none"), "funding_ok": cfg.get("funding_ok"), "needsSpreadCheck": bool(cfg.get("needs_spread_check"))}
        if rec:
            d, c = eval_curve(rec.get("days") or [], rec.get("equity") or [])
            return {"present": True, "id": sid, "trades": rec.get("n_trades"), "ret": (c[-1] / 100.0 - 1.0) if c else None, "timeInMarket": None, "label": None,
                    "underpowered": (rec.get("n_trades") or 0) < 100, "preliminary": True}
        return {"present": False, "id": sid}

    def conditions(self):
        self._p5()
        runs, an = self._p5runs, self._p5an
        cap = self._p5_cap()
        n = len(runs)
        if n == 0 and an is None:
            return {"state": "none", "message": "The Phase 5 search has not produced results yet (data/phase5/results.jsonl is missing or empty).", "bases": []}
        n_an = len(an["configs"]) if an else 0
        if cap is not None and n < cap:
            state = "partial"
            msg = "Search in progress: %d of %d runs recorded. Figures below are preliminary (raw return and trade count only)." % (n, cap)
        elif an is None or (n and n_an < n):
            state = "unanalysed"
            msg = "All %s runs are recorded but the analysis has not been run (or is older than the results), so only raw return and trade count are shown." % (cap or n)
        else:
            state = "complete"
            msg = "Complete: %d of %s runs recorded and analysed." % (n, cap if cap is not None else n)
        cfgs = (an or {}).get("configs", {}) if state in ("complete", "unanalysed") else {}
        ctl = {c["config"]: c for c in (an or {}).get("controls", [])} if state == "complete" else {}
        out = []
        for fam, name, blurb in BASES:
            rows = []
            none = self._cell(fam + "@none", cfgs.get(fam + "@none"), runs.get(fam + "@none"))
            for cid, text in CONDITIONS:
                a = "%s@%s" % (fam, cid)
                if a not in runs and a not in cfgs:
                    continue
                c = self._cell(a, cfgs.get(a), runs.get(a))
                m = self._cell("%s@rnd_%s" % (fam, cid), cfgs.get("%s@rnd_%s" % (fam, cid)), runs.get("%s@rnd_%s" % (fam, cid)))
                row = {"condition": cid, "text": text, "cond": c, "matched": m, "none": none}
                x = ctl.get(a)
                if x:
                    row.update({"beatsNone": bool(x.get("beats_none")), "beatsMatched": bool(x.get("beats_matched")), "ciLoVsNoneBps": _num(x.get("ci_lo_vs_none")) and x["ci_lo_vs_none"] * 1e4,
                                "ciLoVsMatchedBps": _num(x.get("ci_lo_vs_matched")) and x["ci_lo_vs_matched"] * 1e4})
                rows.append(row)
            out.append({"base": fam, "name": name, "blurb": blurb, "none": none, "rows": rows})
        return {"state": state, "message": msg, "recorded": n, "expected": cap, "analysedConfigs": n_an, "nCandidates": len((an or {}).get("candidates") or []) if state == "complete" else None,
                "candidates": list((an or {}).get("candidates") or [])[:50] if state == "complete" else [], "totalTrials": (an or {}).get("n_total_trials"),
                "integrity": ((an or {}).get("integrity") or {}).get("warnings") or [], "bases": out,
                "notes": ["Controls are matched on hours, not on entries.",
                          "UNDERPOWERED means fewer than 100 trades: the cell is UNTESTABLE with this much history. It does not mean no edge.",
                          "Funding is recomputed at the 21:00 UTC rollover; the triple-Wednesday column is the usual FX convention (unverified for this account).",
                          "Costs are flat and UNVERIFIED; results in high-volatility or after-a-fall cells need a spread check before they count."]}

    # ---- 5. costs
    def costs(self):
        try:
            with open(self.costs_path, "r", encoding="utf-8") as fh:
                d = json.load(fh)
        except (OSError, ValueError):
            return {"present": False, "message": "config/cost_profiles.json is missing or unreadable."}
        profs = d.get("profiles") if isinstance(d, dict) else None
        if not isinstance(profs, dict):
            return {"present": False, "message": "config/cost_profiles.json has no profiles."}
        self._p5()
        active = (self._p5an or {}).get("cost_profile") or "vantage_btc_v1"
        out = []
        for pid, p in profs.items():
            if not isinstance(p, dict):
                continue
            used = ("Phases 3 and 4 (placeholder costs)" if "placeholder" in str(pid) else ("Phase 5 (measured from your own trades, still UNVERIFIED)" if pid == "vantage_btc_v1" else "analytic stress only, never run"))
            out.append({"id": str(pid)[:60], "usedBy": used, "active": pid == active, "label": str(p.get("label", ""))[:200], "status": str(p.get("status", ""))[:20],
                        "roundTripBps": _num(p.get("round_trip_bps")), "fundingLongPct": _num(p.get("funding_long_annual_pct")), "note": str(p.get("note", ""))[:600],
                        "derivation": {str(k)[:40]: str(v)[:600] for k, v in (p.get("derivation") or {}).items()} if isinstance(p.get("derivation"), dict) else {}})
        figs = [{"name": str(x.get("name", ""))[:120], "value": ("" if x.get("value") is None else str(x.get("value"))[:200]), "kind": str(x.get("kind", ""))[:40],
                 "status": str(x.get("status", ""))[:20], "source": str(x.get("source_url", ""))[:300], "note": str(x.get("note", ""))[:500]}
                for x in (d.get("figures") or []) if isinstance(x, dict)][:40]
        act = [p for p in out if p["active"]]
        return {"present": True, "active": active, "activeStatus": act[0]["status"] if act else None, "statusNote": str(d.get("status_note", ""))[:900],
                "retrieved": str(d.get("retrieved", ""))[:20], "profiles": out, "figures": figs,
                "verified": bool(act and act[0]["status"] == "VERIFIED")}

    # ---- 6. alerts (read-only; nothing here can switch sending on)
    def _heartbeat(self, rel):
        p = os.path.join(self.alerts_dir, rel)
        try:
            with open(p, "r", encoding="utf-8") as fh:
                d = json.load(fh)
            if not isinstance(d, dict):
                return None
            ts = calendar.timegm(time.strptime(str(d.get("utc")), "%Y-%m-%dT%H:%M:%SZ"))
        except (OSError, ValueError, TypeError):
            return None
        modes = d.get("modes") if isinstance(d.get("modes"), dict) else {}
        age = max(0.0, time.time() - ts)
        return {"utc": str(d.get("utc")), "ageSeconds": age, "fresh": age <= HEARTBEAT_FRESH_S, "mode": str(d.get("mode"))[:20], "modes": {str(k)[:80]: str(v)[:20] for k, v in modes.items()},
                "armedLive": d.get("armed_live") if (isinstance(d.get("armed_live"), int) and not isinstance(d.get("armed_live"), bool)) else None,
                "noticeSender": {str(k)[:80]: bool(v) for k, v in (d.get("notice_sender") or {}).items()} if isinstance(d.get("notice_sender"), dict) else {},
                "lastBar": _num(d.get("last_bar_ts")), "lastPrice": _num(d.get("last_price")), "bars": d.get("bars") if isinstance(d.get("bars"), int) else None}

    def alerts(self):
        dry = self._heartbeat("heartbeat.json")
        live = self._heartbeat(os.path.join("live", "heartbeat.json"))
        rows, last_brief = [], None
        p = os.path.join(self.alerts_dir, "forward_log.jsonl")
        try:
            size = os.path.getsize(p)
            with open(p, "rb") as fh:
                if size > MAX_LOG_TAIL:
                    fh.seek(size - MAX_LOG_TAIL)
                    fh.readline()
                raw = fh.read(MAX_LOG_TAIL).decode("utf-8", "replace")
            evs = []
            for line in raw.splitlines():
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if isinstance(e, dict):
                    evs.append(e)
        except OSError:
            evs = []
        for e in evs:
            if e.get("event") == "briefing":
                last_brief = {"date": str(e.get("date"))[:12], "mode": str(e.get("mode"))[:12], "tier": str(e.get("evidence_tier"))[:40], "vol": str(e.get("vol"))[:12],
                              "flags": {str(k)[:8]: v for k, v in (e.get("flags") or {}).items() if isinstance(v, bool) or v is None}}
        keep = ("signal", "suppressed", "briefing", "data_stale", "data_back", "send_failed", "owner_call", "decision", "outcome")
        try:
            whole = ForwardLog(p).events() if os.path.getsize(p) <= MAX_LOG_WHOLE else evs          # the WHOLE log (bounded to 20 MB), so an old row's state is not guessed from a tail
        except OSError:
            whole = evs
        for e in [x for x in evs if x.get("event") in keep][-25:][::-1]:
            dstate = ""
            if e.get("event") == "signal" and e.get("type") == "BUY":
                st = ForwardLog(p).delivery_state(e.get("id"), whole)
                dstate = {"confirmed": "confirmed", "void": "void (not armed)", "ambiguous": "ambiguous (armed)"}.get(st, "unconfirmed (armed)")
            rows.append({"delivery": dstate, "utc": str(e.get("utc"))[:20], "event": str(e.get("event"))[:20], "type": str(e.get("type", ""))[:10], "mode": str(e.get("mode", ""))[:12],
                         "tier": str(e.get("evidence_tier", e.get("evidence", "")))[:40], "detail": str(e.get("reason", e.get("decision", e.get("view", e.get("date", "")))))[:160]})
        try:
            with open(self.approved_path, "r", encoding="utf-8") as fh:
                ap = json.load(fh).get("approved") or []
            approved = [str(x)[:20] for x in ap][:20]
        except (OSError, ValueError, AttributeError):
            approved = []
        sending = bool(live and live["fresh"] and "sent" in live["modes"].values()) or bool(dry and dry["fresh"] and "sent" in dry["modes"].values())
        return {"dryRun": dry, "live": live, "sendingLive": sending, "approvedCount": len(approved), "lastBriefing": last_brief, "recent": rows,
                "armedLive": max([x["armedLive"] for x in (dry, live) if x and x["fresh"] and x.get("armedLive") is not None] or [0]),
                "armedLiveUnknown": any(x and x["fresh"] and x.get("armedLive") is None for x in (dry, live)),
                "armedLiveStale": max([x["armedLive"] for x in (dry, live) if x and not x["fresh"] and x.get("armedLive") is not None] or [0]),
                "noticeSender": any(any(x["noticeSender"].values()) for x in (dry, live) if x and x["fresh"]),
                "note": "Read-only view. Nothing on this page can start, stop or approve sending; that is done only from your terminal (docs/ALERTS_SETUP.md)."}

    # ---- 7. what is proven
    def _candidate_ids(self, status, p4):
        """(set of candidate strategy ids across Phase 3, 4 and 5, list of the sources that are NOT available). A source that is unavailable is never read as 'no candidates'."""
        missing, ids = [], set()
        st = self.store
        with st._lock:
            st._refresh()
            st._refresh_p4()
            a3, a4 = st._analysis, st._p4a
        if not isinstance(status, dict) or status.get("state") != "OK":
            missing.append("the ledger status")
        if not a3:
            missing.append("the Phase 3 analysis")
        else:
            ids |= {"p3:" + k for k, c in a3["configs"].items() if str(c.get("label")).startswith("CANDIDATE")}
        if not a4 or not (p4 or {}).get("present"):
            missing.append("the Phase 4 analysis")
        else:
            ids |= {"p4:" + k for k, c in a4["configs"].items() if c.get("candidate")}
        self._p5()
        if self._p5an is None or not isinstance(self._p5an.get("candidates"), list):
            missing.append("the Phase 5 analysis" if self._p5an is None else "the Phase 5 candidate list (the key is missing)")
        else:
            ids |= {"p5:" + str(k) for k in (self._p5an.get("candidates") or [])}
        return ids, missing

    def proven(self, status, p4):
        st = status if isinstance(status, dict) else {}
        n_trials = (st.get("trials") or {}).get("count")
        ids, missing = self._candidate_ids(status, p4)
        cands = len(ids)
        sealed = st.get("holdoutSealed") is True
        a = self.alerts()
        armed, stale_armed = a["armedLive"], a["armedLiveStale"]
        if a["armedLiveUnknown"] and not armed:
            alerts_line = "Alerts: a heartbeat is fresh but does not report how many live alerts are open (unknown, not zero): check `alerts.py status` and manage any live position in MT5."
        elif armed and not a["noticeSender"]:
            alerts_line = "Alerts: %d live alert(s) are open and NO live notice sender is running: manage them in MT5 yourself." % armed
        elif stale_armed and not armed:
            alerts_line = "Alerts: the last heartbeat reported %d open live alert(s) but it is stale, so nothing can be confirmed: manage them in MT5 yourself." % stale_armed
        elif a["sendingLive"] or armed:
            alerts_line = ("Alerts: LIVE sending is on." if a["sendingLive"] else "Alerts: practice mode for new alerts, but %d live alert(s) are still open and CLOSE notices can go out live." % armed)
        elif (a["dryRun"] and a["dryRun"]["fresh"]) or (a["live"] and a["live"]["fresh"]):
            alerts_line = "Alerts: practice mode only, and no live alert is open. Nothing is sent to your phone."
        else:
            alerts_line = "Alerts: no loop is running (no fresh heartbeat), so the sending state cannot be confirmed."
        if missing:
            cand = {"k": "candidates", "text": "Candidate count unavailable: %s could not be loaded. Do not read this as 'none'." % ", ".join(missing), "bad": True}
        elif cands == 0:
            cand = {"k": "candidates", "text": "No strategy has passed every test (Phases 3, 4 and 5 all analysed).", "good": False}
        else:
            cand = {"k": "candidates", "text": "%d strategy setting(s) passed the pre-registered tests; that is a reason to confirm them, not proof." % cands, "good": True}
        c = self.costs()
        if not c.get("present"):
            costs_line = "Cost figures could not be loaded, so their status is unknown."
        elif c.get("verified"):
            costs_line = "Costs are verified from the broker."
        else:
            costs_line = "Costs are UNVERIFIED: Phase 5 uses estimates measured from your own trades; Phases 3 and 4 used placeholder costs."
        lines = [
            {"k": "trials", "text": ("%s backtests counted so far." % n_trials) if n_trials is not None else "Backtest count unavailable."},
            cand,
            {"k": "holdout", "text": ("The final 12 months of data are still sealed: the ledger shows no unlock and the pin matches." if sealed
                                       else "CHECK: the final 12 months are not confirmed sealed."), "bad": not sealed},
            {"k": "costs", "text": costs_line, "bad": False},
            {"k": "alerts", "text": alerts_line},
        ]
        return {"lines": lines, "candidates": None if missing else cands, "candidatesMissing": missing}
