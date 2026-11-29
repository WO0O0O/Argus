"""News history study (decision D56). DESCRIPTIVE ONLY: curated big events vs what BTC did around them, measured against normal volatility.
Not a tested signal, never research: no research module may import this package (tests/radar/test_separation.py, class NewsHistorySeparation).
Hourly candles come only through src.replay.store.ReplayStore, so the sealed holdout (2025-10-01 to 2026-09-30) is never opened. Python 3.9 compatible, standard library only."""
