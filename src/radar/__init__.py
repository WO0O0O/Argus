"""SR Channel Radar (work order 4, item S). Alert-only: no orders, no broker, no credentials. See docs/SR_RADAR.md.

Module map (the live cache boundary is decision D42):
  candles.py     daily candles -> 5D / 1W / 1M / 1Y candles, CLOSED periods only (research-safe: no network, no cache)
  channels.py    multi-timeframe channels from scripts/sr_channels.py with per-timeframe parameters (research-safe)
  score.py       timeframe weight, pivot strength, confluence bonus, tiers (research-safe)
  touch.py       edge-touch detection, debounce, Asia mute, message text (research-safe)
  indicators.py  RSI(14) and EMA for the one context line (research-safe)
  study.py       EXPLORATORY dev-data-only study (reads only data/raw/binance files before 2025-10-01)
  cache.py, live.py   the LIVE cache under data/alerts/radar/ (and data/alerts/radar/<symbol>/, D43) and the Binance fetchers. Read ONLY by the radar runner and the app. Research code must never import them.
  symbols.py          symbol config (BTC default, gold = Binance PAXGUSDT): feed symbol, decimals, Asia window, closed windows. LIVE side like cache.py (D43): live indicator only, no research use.
"""
