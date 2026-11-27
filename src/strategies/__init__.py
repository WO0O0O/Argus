"""Phase 3 strategies (research code, stdlib only). See docs/phase3/preregistration.md (v1, frozen) and preregistration_v2.md.

Strategies talk to the engine only through HistoryView (read) and Context (orders). Higher timeframes come only from
HistoryView.resampled() (complete bars). Nothing here places real orders; nothing here touches src/risk/.
"""
from .benchmarks import BollingerReversion, BuyAndHold, DonchianBreakout, Rsi2Reversion, ShortReversal, TrendSma, VolTarget
from .mtf import TierState
from .series import ClosedBars
from .v1a import DipBuyer
from .v1c import SrHierarchy
