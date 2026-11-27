"""Alert-layer constants. EXAMPLE VALUES: replace them with your own risk budget before using the alerts for anything real.
They MIRROR the invariants in context/dan_strat_spec.md. A change here is a risk change and needs a deliberate, reviewed decision.
Nothing in this package places orders.
"""
FLOAT_CAP_GBP = 10000.0           # EXAMPLE operating float
CAMPAIGN_RISK_GBP = 100.0         # EXAMPLE: 1% of the float; sum of T1..T4 hard-stop risk, never exceeded
TRANCHE_RISK_GBP = (15.0, 20.0, 30.0, 35.0)   # EXAMPLE T1..T4 budgets (sum 100)
DAILY_LOSS_BREAKER_GBP = 200.0    # EXAMPLE: 2% of the float; realized net loss in a UTC day stops new entries until 08:00 UTC next day
SKIM_GBP = 5000.0                 # EXAMPLE: realized profit swept off the broker, never recycled
LEVERAGE = 500.0                  # EXAMPLE leverage; confirm with your broker
WINDOW_START_H, WINDOW_END_H = 8, 17

# UNVERIFIED broker specifics: confirm in MT5 before trusting any size. Overridable per run.
CONTRACT_SIZE_BTC_PER_LOT = 1.0
LOT_STEP = 0.01
MIN_LOT = 0.01
GBP_PER_USD_DEFAULT = 0.76         # placeholder; pass the current rate

ALERT_VALID_MINUTES = 5            # the ENTRY price of a BUY alert is only valid this long. After it the alert no longer counts against the tranche/risk budget unless accepted.
ALERT_RECORD_HOURS = 24            # an accept can still be recorded (late, from a desk) until a CLOSE alert for it was sent or this many hours passed; until then
                                   # an unanswered ("unconfirmed") alert still arms the CLOSE paths, because a missed CLOSE costs money and a spare one costs nothing
MAX_BAR_AGE_SECONDS = 150          # a signal is only produced if the last closed bar is this fresh
DATA_STALE_MINUTES = 10            # with an open alert, bars older than this raise "DATA STALE: manage your positions manually"
GAP_CHECK_DAYS = 2                 # a missing 1-minute bar inside this recent span suppresses BUY alerts (fail closed)
FLAT_UTC_HOUR_DAN2 = 20            # Dan Strat 2.0 is intraday: flat by this UTC hour (src/strategies/intraday.py FLAT_H)

REGIME_WARMUP_DAYS = 230            # regime-gated strategies need this many days of post-holdout bars before any BUY alert (RG4 needs ~230)
