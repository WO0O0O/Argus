"""Pure pressure computations and the alert rule (decision D52). Standard library only, no network, no files. LIVE CONTEXT ONLY, untested, never research.

CVD: per bar delta = takerBuyBase - takerSellBase = 2 * takerBuyBase - volume; cumulative from the first loaded bar (a loaded range, not a session; its zero point is arbitrary).
Coinbase premium % = (Coinbase close / Binance close - 1) * 100 for the same bar close time.
OI change % = (open interest / first loaded open interest - 1) * 100.
ALERT RULE (thresholds pinned in config/pressure_alerts.json before any outcome was observed, tested): a kind fires when its condition turns from false to true between two polls (a first poll only
records state), is muted during the Asia window, and then stays silent for the debounce period (the radar's default is 120 minutes).
"""


def cvd_series(candles):
    """candles: [[t, o, h, l, c, v, takerBuy?], ...] -> [[t, cumulative delta], ...]; bars without the taker field are skipped (the sum then restarts nothing, it just omits them)."""
    out, total = [], 0.0
    for c in candles:
        if len(c) > 6 and c[6] is not None:
            total += 2.0 * c[6] - c[5]
            out.append([c[0], total])
    return out


def premium_series(candles, cb_closes, tf_seconds, granularity):
    """Coinbase premium % per Binance bar. The Coinbase close that matches a bar is the candle that closes with it: open time = t + tf - granularity."""
    out = []
    for c in candles:
        cb = cb_closes.get(c[0] + tf_seconds - granularity)
        if cb is not None and c[4] > 0:
            out.append([c[0], (cb / c[4] - 1.0) * 100.0])
    return out


def oi_change_series(oi):
    """oi: [[t, value]] oldest first -> [[t, % change from the first]]"""
    if not oi:
        return []
    base = oi[0][1]
    return [[t, (v / base - 1.0) * 100.0] for t, v in oi]


def oi_change_over(oi, seconds):
    """Percent change of the newest point against the newest point at least `seconds` older; None if the history is too short."""
    if not oi:
        return None
    t_new, v_new = oi[-1]
    older = [v for t, v in oi if t <= t_new - seconds]
    return None if not older else (v_new / older[-1] - 1.0) * 100.0


def in_asia(ts, window):
    start, end = window
    h = int(ts) // 3600 % 24
    if start == end:
        return False
    return start <= h < end if start < end else (h >= start or h < end)


def conditions(premium_pct, oi_change_pct, cfg):
    """-> {kind: bool} (None inputs count as false)."""
    out = {}
    out["premium_up"] = premium_pct is not None and premium_pct >= cfg["coinbase_premium_pct"]
    out["premium_down"] = premium_pct is not None and premium_pct <= -cfg["coinbase_premium_pct"]
    out["oi_up"] = oi_change_pct is not None and oi_change_pct >= cfg["oi_change_pct"]
    out["oi_down"] = oi_change_pct is not None and oi_change_pct <= -cfg["oi_change_pct"]
    return out


TEXT = {"premium_up": "Coinbase premium above +%s%% (US spot demand stronger)", "premium_down": "Coinbase premium below -%s%% (US spot demand weaker)",
        "oi_up": "BTC futures open interest up more than %s%% in the window", "oi_down": "BTC futures open interest down more than %s%% in the window"}


class Evaluator:
    """Edge trigger with Asia mute and debounce; state lives in memory (a restart records a fresh first poll and fires nothing)."""

    def __init__(self, cfg):
        self.cfg, self.prev, self.last_fired = cfg, None, {}

    def poll(self, now, premium_pct, oi_change_pct):
        """-> list of (kind, text) to notify."""
        cond = conditions(premium_pct, oi_change_pct, self.cfg)
        fired = []
        if self.prev is not None and not in_asia(now, tuple(self.cfg["asia_utc"])):
            for kind, on in cond.items():
                if on and not self.prev.get(kind):
                    if now - self.last_fired.get(kind, -10 ** 12) >= self.cfg["debounce_minutes"] * 60:
                        thr = self.cfg["coinbase_premium_pct"] if kind.startswith("premium") else self.cfg["oi_change_pct"]
                        fired.append((kind, TEXT[kind] % thr))
                        self.last_fired[kind] = now
        self.prev = cond
        return fired
