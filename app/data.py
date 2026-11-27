"""Read-only data layer for the local trading app (M1).

Reads, never writes: the trial ledger / anchor / holdout pin (through the existing read-only exporter logic
`src.export.ledger_status.build_status`), data/phase3/results.jsonl (per-run daily equity and trades) and
data/phase3/analysis.json (deflated Sharpe, verdict labels, per-year and per-regime results).

Nothing here opens market data, imports the engine's run path, or touches src/risk. Python 3.9 compatible.
"""
import datetime
import json
import math
import os
import re
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

RESULTS = os.path.join(ROOT, "data", "phase3", "results.jsonl")
EXPLORATORY = os.path.join(ROOT, "data", "exploratory", "results.jsonl")
METHOD_DOC = os.path.join(ROOT, "docs", "HOW_WE_TEST.md")
ARCHIVE = os.path.join(ROOT, "config", "archive.json")
ANALYSIS = os.path.join(ROOT, "data", "phase3", "analysis.json")
PHASE4_RESULTS = os.path.join(ROOT, "data", "phase4", "results.jsonl")
PHASE4_ANALYSIS = os.path.join(ROOT, "data", "phase4", "analysis.json")

EVAL_START_DAY = 17897            # 2019-01-01 as days since 1970-01-01 (same constant as scripts/phase3_run.py)
EVAL_YEARS = tuple(range(2019, 2026))
PRIMARY = "S10F5"                 # overnight families
INTRADAY_PRIMARY = "S10F0"        # v1c and *_intraday ids (same rule as registry.primary_scenario)
MAX_TRADES_SHOWN = 200
MAX_STR = 300

_SCN = re.compile(r"^S(\d+)F(\d+)$")

FAMILY_NAMES = {
    "buyhold": "Buy and hold",
    "sma": "Trend following (moving average)",
    "donchian": "Breakout (Donchian channel)",
    "voltarget": "Volatility-targeted hold",
    "rsi2": "Dip buy (RSI-2)",
    "bollinger": "Dip buy (Bollinger band)",
    "reversal": "Short-term bounce",
    "v1a": "Dan Strat baseline (dip buyer)",
    "v1c": "Dan Strat multi-timeframe support/resistance",
    "dan2": "Dan Strat 2.0 (regime-gated, intraday)",
    "gdan2": "Dan Strat 2.0 with regime gates",
    "gv1a": "Simple dip buyer with regime gates",
    "grsi2": "RSI-2 dip buy with regime gates",
    "grev": "Short-term bounce with regime gates",
    "gmom": "Intraday momentum with regime gates",
    "gbol": "Bollinger dip buy with regime gates",
}


FAMILY_BLURB = {
    "buyhold": "Buy bitcoin on day one and never sell. The yardstick everything else is measured against.",
    "sma": "Own bitcoin only while its price is above a long-run average, otherwise sit in cash.",
    "donchian": "Buy when price breaks out to a new high, sell when it breaks down to a new low.",
    "voltarget": "Always hold bitcoin, but shrink the position when the market gets wild.",
    "rsi2": "Buy short, sharp dips (a very low 2-period RSI) and sell on the rebound.",
    "bollinger": "Buy when price drops below its usual range and sell when it returns.",
    "reversal": "Buy after a sudden 1% fall and hold a few hours, betting on a bounce.",
    "v1a": "The simple dip buyer: buy a 1-2% drop, sell at support/resistance or a stop, flat by evening.",
    "v1c": "Dan Strat style: buy dips near support across several timeframes, with a loss limit and optional scaling in.",
}

# Markets the app knows about. Only available ones have data; the rest are planned (docs/MARKETS_PLAN.md).
MARKETS = [
    {"id": "BTC", "name": "Bitcoin", "detail": "BTC/USDT, 1-minute bars", "available": True},
    {"id": "SPX", "name": "S&P 500", "detail": "planned", "available": False},
    {"id": "GOLD", "name": "Gold", "detail": "planned", "available": False},
]
SELECTION_NOTE = ("Each idea shows its best variant. Picking the best of several variants is a selection, so the deflated "
                  "Sharpe shown is corrected for every trial counted. Raw return and raw Sharpe are not, and flatter a best pick.")


class DataError(Exception):
    """A condition under which a figure cannot be shown honestly."""


def _num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v) if math.isfinite(v) else None


def _clean(o):
    """JSON-safe: non-finite floats become None; recurses through dicts and lists."""
    if isinstance(o, float):
        return o if math.isfinite(o) else None
    if isinstance(o, dict):
        return {str(k): _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    return o


def day_to_iso(day):
    return (datetime.date(1970, 1, 1) + datetime.timedelta(days=int(day))).isoformat()


def ts_to_iso(ts):
    return datetime.datetime.fromtimestamp(int(ts), datetime.timezone.utc).strftime("%Y-%m-%d %H:%M")


def primary_scenario(strategy_id):
    """Same rule as src.strategies.registry.primary_scenario (reimplemented so this layer imports no strategy code)."""
    return INTRADAY_PRIMARY if strategy_id.split("@")[0] == "v1c" or strategy_id.endswith("_intraday") else PRIMARY


def scenario_text(scn):
    m = _SCN.match(scn or "")
    if not m:
        return str(scn)
    return "%s bps round-trip cost, %s%% yearly funding" % (m.group(1), m.group(2))


def describe(strategy_id, params):
    """One plain-English line for a strategy id. Falls back to the id's family name when params are missing."""
    fam = strategy_id.split("@")[0]
    p = params if isinstance(params, dict) else {}
    try:
        if fam == "buyhold":
            return "Buy BTC on day one and hold it"
        if fam == "sma":
            return "Hold BTC while the daily close is above its %d-day average" % p["n"]
        if fam == "donchian":
            return "Buy a new %d-day high, sell on a new %d-day low" % (p["n"], p["m"])
        if fam == "voltarget":
            return "Hold BTC, cut size when yearly volatility exceeds %d%%" % round(p["target"] * 100)
        if fam == "rsi2":
            return "Hourly: buy when RSI-2 drops below %g, exit within %d h" % (p["entry"], p["time_stop_h"])
        if fam == "bollinger":
            return "Hourly: buy below the lower Bollinger band, exit within %d h" % p["time_stop_h"]
        if fam == "reversal":
            return "Buy after a %d h fall of 1%% or more, hold %d h" % (p["lookback_h"], p["hold_h"])
        if fam == "v1a":
            return "Buy a %g%% dip, sell at support/resistance, %g%% stop, flat by 20:00 UTC" % (
                p["drop"] * 100, p["stop"] * 100)
        if fam == "v1c":
            kind = "scaling in" if p.get("scaling") else "no scaling (control)"
            drop = (" drop %g%%" % (p["drop"] * 100)) if p.get("drop") else ""
            return ("S/R ladder entry %s%s, near %g%%, buffer %g%%, reach %g%%, loss limit %g%%, take-profit %s, "
                    "flat %sh, %s") % (p["entry"], drop, p["prox"] * 100, p["buffer"] * 100, p["reach"] * 100,
                                       p["loss_limit"] * 100, p.get("tp_rule"), p.get("flat_hour"), kind)
    except (KeyError, TypeError, ValueError):
        pass
    return FAMILY_NAMES.get(fam, fam)


# ---------------------------------------------------------------- series maths (mirrors scripts/phase3_run.py analysis)
def eval_curve(days, equity, start_day=EVAL_START_DAY):
    """(days, curve) where curve is the compounded daily-close growth of 100 from the evaluation start.

    Same definition the analysis uses: simple returns between consecutive observed days, kept from `start_day`, compounded;
    the starting 1.0 is not a peak. Returns ([], []) if there is nothing to show."""
    d_out, c_out, v = [], [], 100.0
    for i in range(1, min(len(days), len(equity))):
        a, b = equity[i - 1], equity[i]
        if not (isinstance(a, (int, float)) and isinstance(b, (int, float))) or not a > 0:
            continue
        if days[i] < start_day:
            continue
        v *= b / a
        d_out.append(days[i])
        c_out.append(v)
    return d_out, c_out


def eval_returns(days, equity, start_day=EVAL_START_DAY):
    """Daily simple returns from the evaluation start, exactly as scripts/phase3_run.py _returns() builds them."""
    out = []
    for i in range(1, min(len(days), len(equity))):
        a, b = equity[i - 1], equity[i]
        if isinstance(a, (int, float)) and isinstance(b, (int, float)) and a > 0 and days[i] >= start_day:
            out.append(b / a - 1.0)
    return out


def drawdown_series(curve):
    """Fraction below the running peak (0.2 = 20%), peak starts at the first curve point. Max matches stats.max_drawdown."""
    peak, out = -math.inf, []
    for v in curve:
        if v > peak:
            peak = v
        out.append((peak - v) / peak if peak > 0 else 0.0)
    return out


def year_returns(days, curve):
    """Compounded return per calendar year 2019-2025 from the evaluation curve (None where there is no data)."""
    first, last = {}, {}
    prev = 100.0
    for d, v in zip(days, curve):
        y = (datetime.date(1970, 1, 1) + datetime.timedelta(days=int(d))).year
        if y not in first:
            first[y] = prev
        last[y] = v
        prev = v
    return {str(y): ((last[y] / first[y] - 1.0) if y in first and first[y] > 0 else None) for y in EVAL_YEARS}


# ---------------------------------------------------------------- store
class Store:
    """Cached, read-only view of the Phase 3 outputs plus the exporter's ledger status. Thread-safe."""

    def __init__(self, results_path=RESULTS, analysis_path=ANALYSIS, ledger_path=None, anchor_path=None,
                 holdout_path=None, pin_record_path=None, exploratory_path=EXPLORATORY, archive_path=ARCHIVE,
                 phase4_path=PHASE4_RESULTS, phase4_analysis_path=PHASE4_ANALYSIS):
        self.results_path, self.analysis_path = results_path, analysis_path
        self.exploratory_path = exploratory_path
        self.archive_path = archive_path
        self.phase4_path, self.phase4_analysis_path = phase4_path, phase4_analysis_path
        self._p4, self._p4a, self._p4_sig = {}, None, None
        self._expl, self._live_sig, self._live_n = {}, None, None
        self.ledger_path, self.anchor_path = ledger_path, anchor_path
        self.holdout_path, self.pin_record_path = holdout_path, pin_record_path
        self._lock = threading.Lock()
        self._sig = None
        self._meta, self._runs, self._crashes, self._bad_lines = None, {}, [], 0
        self._analysis, self._analysis_sig = None, None
        self._derived = {}

    # ---- loading
    def _file_sig(self, path):
        try:
            st = os.stat(path)
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def _refresh(self):
        sig = (self._file_sig(self.results_path), self._file_sig(self.analysis_path), self._file_sig(self.exploratory_path))
        if sig == self._sig:
            return
        expl = {}
        if sig[2] is not None:
            try:
                with open(self.exploratory_path, "r", encoding="utf-8") as fh:
                    for ln, line in enumerate(fh):
                        try:
                            r = json.loads(line)
                        except ValueError:
                            continue
                        if (isinstance(r, dict) and r.get("type") == "run" and isinstance(r.get("strategy_id"), str)
                                and isinstance(r.get("scenario"), str)):
                            expl[(r["strategy_id"], r["scenario"], ln)] = r      # keyed by line: no entry overwrites another
            except OSError:
                expl = {}
        meta, runs, crashes, bad = None, {}, [], 0
        if sig[0] is not None:
            with open(self.results_path, "r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        r = json.loads(line)
                    except ValueError:
                        bad += 1                      # e.g. a half-written last line during a run: skipped, counted
                        continue
                    if not isinstance(r, dict):
                        bad += 1
                        continue
                    t = r.get("type")
                    if t == "meta":
                        meta = {k: r.get(k) for k in ("data_hash", "code_hash", "prereg_sha256", "pin_status", "rows",
                                                      "first_ts", "last_ts", "loaded_last_ts", "started_utc")}
                    elif t == "run" and isinstance(r.get("strategy_id"), str) and isinstance(r.get("scenario"), str):
                        runs[(r["strategy_id"], r["scenario"])] = r
                    elif t == "crash":
                        crashes.append({"strategyId": str(r.get("strategy_id"))[:MAX_STR],
                                        "scenario": str(r.get("scenario"))[:20]})
        analysis = None
        if sig[1] is not None:
            try:
                with open(self.analysis_path, "r", encoding="utf-8") as fh:
                    analysis = json.load(fh)
                if not isinstance(analysis, dict) or not isinstance(analysis.get("configs"), dict):
                    analysis = None
            except (OSError, ValueError):
                analysis = None
        self._meta, self._runs, self._crashes, self._bad_lines = meta, runs, crashes, bad
        self._expl = expl
        self._analysis, self._derived, self._sig = analysis, {}, sig

    def _refresh_p4(self):
        """Phase 4 search results (data/phase4): runs keyed by (id, scenario) and the analysis file. Read only."""
        sig = (self._file_sig(self.phase4_path), self._file_sig(self.phase4_analysis_path))
        if sig == self._p4_sig:
            return
        runs, an = {}, None
        if sig[0] is not None:
            try:
                with open(self.phase4_path, "r", encoding="utf-8") as fh:
                    for line in fh:
                        try:
                            r = json.loads(line)
                        except ValueError:
                            continue
                        if isinstance(r, dict) and r.get("type") == "run" and isinstance(r.get("strategy_id"), str) and isinstance(r.get("scenario"), str):
                            runs[(r["strategy_id"], r["scenario"])] = r
            except OSError:
                runs = {}
        if sig[1] is not None:
            try:
                with open(self.phase4_analysis_path, "r", encoding="utf-8") as fh:
                    an = json.load(fh)
                if not isinstance(an, dict) or not isinstance(an.get("configs"), dict):
                    an = None
            except (OSError, ValueError):
                an = None
        self._p4, self._p4a, self._p4_sig = runs, an, sig
        for k in [k for k in self._derived if len(k) == 3 and k[2] == "p4"]:
            del self._derived[k]

    @staticmethod
    def run_id(strategy_id, scenario):
        return "%s~%s" % (strategy_id, scenario)

    def _find(self, run_id):
        if not isinstance(run_id, str) or len(run_id) > MAX_STR or "~" not in run_id:
            return None
        sid, scn = run_id.rsplit("~", 1)
        r = self._runs.get((sid, scn))
        if r is None:
            self._refresh_p4()
            r = self._p4.get((sid, scn))
        if r is None:
            hits = [k for k in self._expl if k[0] == sid and k[1] == scn]
            if hits:
                r = self._expl[max(hits, key=lambda k: k[2])]
        return (sid, scn, r) if r is not None else None

    def _derive(self, sid, scn, r):
        key = (sid, scn, id(r))
        d = self._derived.get(key)
        if d is None:
            days, curve = eval_curve(r.get("days") or [], r.get("equity") or [])
            dd = drawdown_series(curve)
            d = {"days": days, "curve": curve, "dd": dd,
                 "ret": (curve[-1] / 100.0 - 1.0) if curve else None,
                 "maxdd": max(dd) if dd else None,
                 "years": year_returns(days, curve),
                 "rets": eval_returns(r.get("days") or [], r.get("equity") or [])}
            self._derived[key] = d
        return d

    # ---- live deflation: the same stats.dsr the analysis used, at the CURRENT ledger trial count
    def _live_trials(self):
        from src.backtester.ledger import Ledger, PROJECT_LEDGER
        path = self.ledger_path or PROJECT_LEDGER
        sig = self._file_sig(path)
        if sig is None:
            self._live_n, self._live_sig = None, None
            return None
        if sig != self._live_sig:
            try:
                self._live_n = Ledger(path, create=False).trial_count()
            except Exception:
                self._live_n = None                    # surfaced as a visible warning by overview(); never silent
            self._live_sig = sig
        return self._live_n

    def _deflation(self):
        """(var_sr, n_trials) if the deflated Sharpe can be recomputed live, else (None, analysis n_trials)."""
        a = self._analysis or {}
        var_sr, n = _num(a.get("var_sr_trials")), self._live_trials()
        if var_sr is None or n is None:
            return None, a.get("n_trials_ledger")
        return var_sr, n

    def _dsr(self, d, analysis_value):
        var_sr, n = self._deflation()
        if var_sr is None or len(d["rets"]) < 3:
            return analysis_value
        try:
            from src.strategies import stats
            return _num(stats.dsr(d["rets"], var_sr, n)["dsr"])
        except Exception:
            return analysis_value

    def _dsr_var(self, d, var_sr, analysis_value):
        """Deflated Sharpe at the CURRENT ledger trial count using the given variance of trial Sharpes (stats.dsr, as the analysis does)."""
        n = self._live_trials()
        if var_sr is None or n is None or len(d["rets"]) < 3:
            return analysis_value
        try:
            from src.strategies import stats
            return _num(stats.dsr(d["rets"], var_sr, n)["dsr"])
        except Exception:
            return analysis_value

    # ---- public views
    def n_trials_analysis(self):
        a = self._analysis
        return a.get("n_trials_ledger") if a else None

    def runs_list(self):
        """All recorded runs as table rows. Every raw figure is flagged as not deflated; DSR only where it was computed."""
        with self._lock:
            self._refresh()
            a = self._analysis or {}
            cfgs = a.get("configs", {})
            rows = []
            for (sid, scn), r in sorted(self._runs.items()):
                d = self._derive(sid, scn, r)
                c = cfgs.get(sid) or {}
                primary = scn == primary_scenario(sid)
                sc = (c.get("scenarios") or {}).get(scn) or {}
                dsr = self._dsr(d, (c.get("dsr") or {}).get("dsr")) if primary else None
                rows.append({
                    "id": self.run_id(sid, scn), "strategyId": sid, "family": sid.split("@")[0],
                    "familyName": FAMILY_NAMES.get(sid.split("@")[0], sid.split("@")[0]),
                    "plain": describe(sid, r.get("params")), "scenario": scn, "scenarioText": scenario_text(scn),
                    "isPrimary": primary, "isControl": sid.endswith("_ctl"),
                    "verdict": c.get("label") if primary else None,
                    "gates": c.get("gates") if primary else None,
                    "deflatedSharpe": _num(dsr),
                    "sharpeRaw": _num(sc.get("sharpe_ann")),
                    "returnRaw": d["ret"], "maxDrawdown": d["maxdd"],
                    "nTrades": r.get("n_trades"), "positiveYears": c.get("positive_folds") if primary else None,
                })
            return _clean(rows)

    def method_text(self):
        """docs/HOW_WE_TEST.md, the single fixed file behind the "How we test" tab (read only)."""
        try:
            with open(METHOD_DOC, "r", encoding="utf-8") as fh:
                return {"text": fh.read(200000)}
        except OSError:
            return {"text": "# How we test\n\nThe method document is missing."}

    def explorations(self):
        """Runs started from the page (data/exploratory/results.jsonl), newest first. Always EXPLORATORY, never ranked as a family."""
        with self._lock:
            self._refresh()
            rows = []
            for (sid, scn, _ln), r in self._expl.items():
                d = self._derive(sid, scn, r)
                rows.append({"id": self.run_id(sid, scn), "strategyId": sid, "family": sid.split("@")[0],
                             "familyName": FAMILY_NAMES.get(sid.split("@")[0], sid.split("@")[0]),
                             "plain": describe(sid, r.get("params")), "hypothesis": str(r.get("hypothesis", ""))[:MAX_STR],
                             "scenario": scn, "scenarioText": scenario_text(scn), "verdict": "EXPLORATORY",
                             "trialIndex": r.get("trial_index"), "startedUtc": r.get("started_utc"),
                             "deflatedSharpe": self._dsr(d, None), "returnRaw": d["ret"], "maxDrawdown": d["maxdd"],
                             "nTrades": r.get("n_trades")})
            rows.sort(key=lambda x: -(x["trialIndex"] or 0))
            return {"explorations": _clean(rows)}

    def phase4(self):
        """The Phase 4 regime search as its own labelled group: one entry per family (best deflated Sharpe among that family's own regime variants), all variants,
        trial counts, the plain verdict counts. Deflated figures are recomputed at the live ledger trial count with the search's own variance."""
        with self._lock:
            self._refresh()
            self._refresh_p4()
            a = self._p4a
            if not self._p4 or not a:
                return {"present": False, "families": [], "note": "No Phase 4 results found (data/phase4)."}
            arch_status, arch = self.archive()
            var_sr = _num(a.get("var_sr_trials"))
            rows = []
            for (sid, scn), r in sorted(self._p4.items()):
                key = (sid, scn, "p4")
                d = self._derived.get(key)
                if d is None:
                    days, curve = eval_curve(r.get("days") or [], r.get("equity") or [])
                    dd = drawdown_series(curve)
                    d = {"days": days, "curve": curve, "dd": dd, "ret": (curve[-1] / 100.0 - 1.0) if curve else None,
                         "maxdd": max(dd) if dd else None, "years": year_returns(days, curve), "rets": eval_returns(r.get("days") or [], r.get("equity") or [])}
                    self._derived[key] = d
                c = (a["configs"].get(sid)) or {}
                fam = sid.split("@")[0]
                regime = sid.rsplit("_", 1)[1]
                rows.append({"id": self.run_id(sid, scn), "strategyId": sid, "family": fam, "regime": regime, "scenario": scn,
                             "plain": "%s, regime gate %s" % (FAMILY_NAMES.get(fam, fam), "none (control)" if regime == "none" else regime),
                             "verdict": c.get("label"), "candidate": bool(c.get("candidate")),
                             "deflatedSharpe": self._dsr_var(d, var_sr, _num((c.get("dsr") or {}).get("dsr"))),
                             "sharpeRaw": _num(c.get("sharpe_ann")), "returnRaw": d["ret"], "maxDrawdown": d["maxdd"],
                             "positiveYears": c.get("positive_folds"), "loyoMinBps": (c.get("loyo_min_mean_daily") * 1e4) if _num(c.get("loyo_min_mean_daily")) is not None else None,
                             "nTrades": r.get("n_trades")})
            groups = {}
            for row in rows:
                groups.setdefault(row["family"], []).append(row)

            def key(x):
                return (-(x["deflatedSharpe"] if x["deflatedSharpe"] is not None else -1.0), -(x["sharpeRaw"] if x["sharpeRaw"] is not None else -1e9), x["strategyId"])
            fams = []
            for fam, vs in groups.items():
                vs.sort(key=key)
                fams.append({"family": fam, "name": FAMILY_NAMES.get(fam, fam), "nVariants": len(vs), "representative": vs[0], "variants": vs,
                             "archived": arch.get(fam)})
            fams.sort(key=lambda f: key(f["representative"]))
            labels = {}
            for c in a["configs"].values():
                labels[str(c.get("label"))] = labels.get(str(c.get("label")), 0) + 1
            return _clean({"present": True, "families": fams, "nConfigs": len(rows), "nCandidates": sum(1 for r in rows if r["candidate"]),
                           "labels": labels, "analysisTrials": a.get("n_trials_total") or a.get("n_total_trials"), "liveTrials": self._live_trials(),
                           "regimeCounts": len(a.get("regime_counts") or []),
                           "note": ("Phase 4 regime search: %d configurations, each a counted trial. The deflated Sharpe is corrected for every trial in the ledger. "
                                    "The best variant of a family is a selection among its own variants (%s)."
                                    "%s" % (len(rows), ", ".join("%s %d" % (f["family"], f["nVariants"]) for f in sorted(fams, key=lambda f: f["family"])),
                                            (" Archived families are hidden, never deleted, still counted, and the archive is " + (arch_status or "pending your sign-off of the method"))
                                            if any(f["archived"] for f in fams) else ""))})

    def archive(self):
        """(status text, {family: {date, reason}}) from config/archive.json. Hiding only: nothing here changes any count."""
        try:
            with open(self.archive_path, "r", encoding="utf-8") as fh:
                d = json.load(fh)
            arch = d.get("archived") if isinstance(d, dict) else None
            if not isinstance(arch, dict):
                return "", {}
            clean = {str(k): {"date": str(v.get("date", ""))[:20], "reason": str(v.get("reason", ""))[:400]}
                     for k, v in arch.items() if isinstance(v, dict)}
            return str(d.get("status", ""))[:400], clean
        except (OSError, ValueError):
            return "", {}

    def families(self):
        """One entry per strategy family: the best variant (primary cost case, controls excluded) plus all variants.

        Best = highest deflated Sharpe, ties broken by raw Sharpe. The representative is a selection from the variants."""
        rows = [r for r in self.runs_list() if r["isPrimary"]]
        groups = {}
        for r in rows:
            groups.setdefault(r["family"], []).append(r)

        def key(r):
            return (-(r["deflatedSharpe"] if r["deflatedSharpe"] is not None else -1.0),
                    -(r["sharpeRaw"] if r["sharpeRaw"] is not None else -1e9), r["strategyId"])
        arch_status, arch = self.archive()
        out = []
        for fam, vs in groups.items():
            vs.sort(key=key)
            cands = [v for v in vs if not v["isControl"]] or vs
            out.append({"family": fam, "name": FAMILY_NAMES.get(fam, fam), "blurb": FAMILY_BLURB.get(fam, ""),
                        "nVariants": len(vs), "nControls": sum(1 for v in vs if v["isControl"]),
                        "representative": cands[0], "variants": vs, "archived": arch.get(fam)})
        out.sort(key=lambda f: key(f["representative"]))
        return {"families": out, "selectionNote": SELECTION_NOTE, "archiveStatus": arch_status,
                "nArchived": sum(1 for f in out if f["archived"])}

    def run_detail(self, run_id):
        with self._lock:
            self._refresh()
            f = self._find(run_id)
            if f is None:
                return None
            sid, scn, r = f
            d = self._derive(sid, scn, r)
            self._refresh_p4()
            p4 = (sid, scn) not in self._runs and (sid, scn) in self._p4
            expl = (sid, scn) not in self._runs and not p4
            if p4:
                c = (self._p4a or {}).get("configs", {}).get(sid) or {}
            else:
                c = {} if expl else ((self._analysis or {}).get("configs", {}).get(sid) or {})
            primary = True if p4 else scn == primary_scenario(sid)
            trades = r.get("trades")
            tl = []
            if isinstance(trades, list):
                for t in trades[-MAX_TRADES_SHOWN:]:
                    if isinstance(t, list) and len(t) == 3 and all(_num(x) is not None for x in t):
                        tl.append({"entry": ts_to_iso(t[0]), "exit": ts_to_iso(t[1]), "notional": t[2]})
            out = {
                "id": self.run_id(sid, scn), "strategyId": sid, "plain": describe(sid, r.get("params")),
                "params": r.get("params") if isinstance(r.get("params"), dict) else {},
                "scenario": scn, "scenarioText": scenario_text(scn), "isPrimary": primary,
                "curve": {"days": d["days"], "equity": [round(v, 4) for v in d["curve"]],
                          "drawdown": [round(v, 6) for v in d["dd"]]},
                "curveNote": ("Daily closes only, from 2019-01-01 (the evaluation start; 2018 is warm-up). "
                              "Growth of 100, compounded."),
                "metrics": {"returnRaw": d["ret"], "maxDrawdown": d["maxdd"], "sharpeRaw": _num(
                    c.get("sharpe_ann") if p4 else ((c.get("scenarios") or {}).get(scn) or {}).get("sharpe_ann")),
                    "deflatedSharpe": (self._dsr_var(d, _num((self._p4a or {}).get("var_sr_trials")), _num((c.get("dsr") or {}).get("dsr"))) if p4
                                       else ((self._dsr(d, _num((c.get("dsr") or {}).get("dsr"))) if primary else None) if not expl else self._dsr(d, None))),
                    "nTrades": r.get("n_trades")},
                "group": "phase4" if p4 else ("exploratory" if expl else "phase3"), "exploratory": expl, "hypothesis": r.get("hypothesis") if expl else None,
                "trialIndex": r.get("trial_index") if expl else None,
                "verdict": ("EXPLORATORY" if expl else (c.get("label") if primary else None)),
                "gates": c.get("gates") if primary else None,
                "ci95MeanDaily": c.get("ci95") if primary else None,
                "yearReturns": d["years"],
                "costCases": [{"scenario": k, "text": scenario_text(k), "sharpeRaw": _num(v.get("sharpe_ann")),
                               "returnRaw": _num(v.get("total_return"))}
                              for k, v in sorted((c.get("scenarios") or {}).items()) if isinstance(v, dict)],
                "regimes": ((c.get("regimes") or {}).get("by_regime")) if primary else None,
                "trades": tl, "tradesTotal": len(trades) if isinstance(trades, list) else None,
                "tradesNote": ("Entry time, exit time and entry notional only. Per-trade profit and loss is not recorded "
                               "for this run." if tl else "Trades not recorded for this run."),
            }
            return _clean(out)

    def overview(self, status):
        """Headline facts for the Overview tab, derived only from the data files and the ledger status."""
        with self._lock:
            self._refresh()
            a = self._analysis
            meta = self._meta
            sealed = bool(isinstance(status, dict) and status.get("holdoutSealed") is True)
            out = {"hasRuns": bool(self._runs), "runsRecorded": len(self._runs), "crashes": len(self._crashes),
                   "badLines": self._bad_lines, "headline": [], "dataRange": None, "labels": {}, "best": None,
                   "buyHold": None, "dsrTrials": None, "candidates": None,
                   "headlineMain": None, "nFamilies": None, "nVariants": None, "liveDeflationWarning": None}
            if meta and _num(meta.get("first_ts")) is not None and _num(meta.get("last_ts")) is not None:
                out["dataRange"] = {"from": ts_to_iso(meta["first_ts"]), "to": ts_to_iso(meta["last_ts"]),
                                    "rows": meta.get("rows"),
                                    "note": "Development view only (BTC/USDT 1-minute, Binance). The last 1,440 minutes are "
                                            "dropped as an embargo. " + (
                                                "Everything from 2025-10-01 is a sealed holdout." if sealed else
                                                "WARNING: the holdout is NOT confirmed sealed (see the holdout card).")}
            if not a:
                out["headline"].append("No analysis file found: run `phase3_run.py analyze` to produce one. "
                                       "Deflated Sharpe figures are unavailable.")
                return _clean(out)
            cfgs = a["configs"]
            labels = {}
            for c in cfgs.values():
                lab = str(c.get("label"))
                labels[lab] = labels.get(lab, 0) + 1
            out["labels"] = labels
            out["dsrTrials"] = self._deflation()[1]
            if self._live_trials() is None and a.get("var_sr_trials") is not None:
                out["liveDeflationWarning"] = ("The ledger could not be read, so deflated Sharpe uses the stored analysis "
                                               "trial count and may be out of date.")
                out["headline"].append("WARNING: " + out["liveDeflationWarning"])
            cand = sum(v for k, v in labels.items() if k.startswith("CANDIDATE"))
            out["candidates"] = cand
            out["nVariants"] = len(cfgs)
            out["nFamilies"] = len({sid.split("@")[0] for sid in cfgs})
            out["headlineMain"] = ("No strategy has passed the tests yet." if cand == 0 else
                                   "%d of %d strategy variants passed the tests." % (cand, len(cfgs)))
            n_cfg, n_runs = len(cfgs), len(self._runs)
            out["headline"].append(
                "%d strategy settings were tested across %d recorded runs. %s passed all four tests." % (
                    n_cfg, n_runs, ("%d" % cand) if cand else "None"))
            if labels:
                out["headline"].append("Verdicts: " + ", ".join("%d %s" % (v, k) for k, v in sorted(labels.items())) + ".")
            best = None
            for sid, c in cfgs.items():
                rr = self._runs.get((sid, primary_scenario(sid)))
                v = (self._dsr(self._derive(sid, primary_scenario(sid), rr), _num((c.get("dsr") or {}).get("dsr")))
                     if rr is not None else _num((c.get("dsr") or {}).get("dsr")))
                if v is not None and (best is None or v > best[1]):
                    best = (sid, v)
            if best:
                out["best"] = {"strategyId": best[0], "deflatedSharpe": best[1]}
                out["headline"].append("Best deflated Sharpe: %.1f%% (%s), corrected for %s trials." % (
                    best[1] * 100, best[0], out["dsrTrials"]))
            bh = cfgs.get("buyhold@base")
            if bh:
                out["buyHold"] = {"return": _num(bh.get("total_return")), "maxDrawdown": _num(bh.get("max_drawdown"))}
                if out["buyHold"]["return"] is not None and out["buyHold"]["maxDrawdown"] is not None:
                    out["headline"].append("For scale: buy and hold returned %+.0f%% since 2019-01-01 with a worst drop of %.0f%%." % (
                        out["buyHold"]["return"] * 100, out["buyHold"]["maxDrawdown"] * 100))
            self._refresh_p4()
            if self._p4a and self._p4a.get("configs"):
                pc = self._p4a["configs"]
                nc = sum(1 for c in pc.values() if c.get("candidate"))
                bestp = max(pc.items(), key=lambda kv: (kv[1].get("dsr") or {}).get("dsr") or 0)
                out["phase4"] = {"nConfigs": len(pc), "nCandidates": nc, "best": bestp[0]}
                out["headline"].append("Phase 4 regime search: %d configurations tested, %s passed the pre-registered rules (best deflated Sharpe %.2f%%, %s)." % (
                    len(pc), ("%d" % nc) if nc else "none", ((bestp[1].get("dsr") or {}).get("dsr") or 0) * 100, bestp[0]))
            cur = (status or {}).get("trials", {}).get("count") if isinstance(status, dict) else None
            if cur is not None and out["dsrTrials"] is not None and cur != out["dsrTrials"]:
                out["headline"].append(
                    "WARNING: deflated Sharpe was computed with %s trials but the ledger now counts %s. "
                    "Re-run the analysis before trusting any ranking." % (out["dsrTrials"], cur))
            return _clean(out)

    def ledger_status(self):
        """The exporter's own OK envelope (read-only), or a FAILED description. Never raises."""
        from src.export import ledger_status as ts
        try:
            st = ts.build_status(self.ledger_path or ts.PROJECT_LEDGER, self.anchor_path or ts.PROJECT_ANCHOR,
                                 self.holdout_path or ts.PROJECT_HOLDOUT, self.pin_record_path or ts.PROJECT_PIN_RECORD)
        except ts.ExportError as e:
            return {"state": "FAILED", "failure": str(e)[:MAX_STR]}
        except Exception as e:          # defensive: never leak a traceback or a path to the page
            return {"state": "FAILED", "failure": "unexpected %s" % type(e).__name__}
        runs = st.get("runs", [])
        return {
            "state": "OK",
            "ledger": st["ledger"], "holdout": st["holdout"], "trials": st["trials"], "costs": st["costs"],
            "holdoutSealed": bool(st["holdout"]["status"] == "CONFIRMED" and not st["holdout"]["unlocked"]
                                  and st["holdout"]["pinHashMatches"] is True),
            "ledgerRunLines": st["runsSummary"]["total"], "ledgerRunsShown": len(runs),
        }

    def status(self):
        led = self.ledger_status()
        with self._lock:
            self._refresh()
            have = len(self._runs)
        led["runsWithSeries"] = have
        if led.get("state") == "OK":
            led["runsWithoutSeries"] = max(0, led["trials"]["count"] - have)
        led["markets"] = MARKETS
        led["overview"] = self.overview(led)
        return _clean(led)
