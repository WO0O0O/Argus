"""Edge-touch detection, debounce, the Asia mute and the alert text. Pure logic: no network, no files, no cache. Research-safe (the exploratory study uses the SAME ChannelWatch).

Zones of a bar against a channel (the whole bar range is used, so a fast bar cannot skip a channel):
  above  bar low  >  channel top      (bar entirely above the channel)
  below  bar high <  channel bottom   (bar entirely below)
  in     otherwise                    (the bar's range overlaps the channel)

Events from one channel, from consecutive bars:
  TOUCH  above -> in   SUPPORT touched from above at its TOP edge   (long bias; mirror of the next line)
  TOUCH  below -> in   RESISTANCE touched from below at its BOTTOM edge   (short bias)
  INSIDE the first time a channel is seen with price already inside it (start-up, or a channel that was just recalculated around price). Information only.
Support and resistance are handled by the same code with the sign flipped (tested for symmetry).

Debounce: a channel that fired (TOUCH or INSIDE) is silent for `debounce_s` seconds (default 2 hours) even if price leaves and returns; it also needs a real exit (above/below)
before the next TOUCH can happen. Muted (Asia) events still count as fired.
Asia: the owner's rule is NEVER TRADE DURING ASIA TIME. Assumed window 00:00 to 08:00 UTC (Tokyo 09:00 to 17:00 JST; it also ends where the project's 08:00 UTC trading window begins).
It is configurable. Alerts inside it are still produced but marked MUTED (information only): no desktop notification, no Telegram message.
"""
import time

ABOVE, BELOW, IN = "above", "below", "in"
DEFAULT_DEBOUNCE_S = 7200
DEFAULT_ASIA = (0, 8)


def zone(low, high, top, bottom):
    if low > top:
        return ABOVE
    if high < bottom:
        return BELOW
    return IN


def in_asia(ts, window=DEFAULT_ASIA):
    """True if the UTC hour of `ts` lies in [start, end) hours; the window may wrap midnight (22 to 6). start == end means never."""
    start, end = window
    h = int(ts) // 3600 % 24
    if start == end:
        return False
    return start <= h < end if start < end else (h >= start or h < end)


class Event:
    __slots__ = ("kind", "key", "tf", "top", "bottom", "direction", "edge", "bar_ts", "price", "through")

    def __init__(self, kind, key, tf, top, bottom, direction, edge, bar_ts, price, through):
        self.kind, self.key, self.tf, self.top, self.bottom = kind, key, tf, top, bottom
        self.direction, self.edge, self.bar_ts, self.price, self.through = direction, edge, bar_ts, price, through

    def side(self):
        return {"long": "support", "short": "resistance"}.get(self.direction, "inside")


class ChannelWatch:
    """State machine for ONE channel. feed() returns an Event-like tuple (kind, direction, edge, through) or None."""
    __slots__ = ("top", "bottom", "state", "last_fire")

    def __init__(self, top, bottom, last_fire=None):
        self.top, self.bottom, self.state, self.last_fire = top, bottom, None, last_fire

    def feed(self, ts, low, high, close, debounce_s=DEFAULT_DEBOUNCE_S):
        z = zone(low, high, self.top, self.bottom)
        prev, self.state = self.state, z
        if z != IN or prev == IN:
            return None
        if self.last_fire is not None and ts - self.last_fire < debounce_s:
            return None
        self.last_fire = ts
        if prev is None:
            return ("INSIDE", None, None, False)
        if prev == ABOVE:
            return ("TOUCH", "long", self.top, close < self.bottom)
        return ("TOUCH", "short", self.bottom, close > self.top)


def key_of(ch):
    return (ch.tf, round(ch.top, 2), round(ch.bottom, 2))


class TouchTracker:
    def __init__(self, debounce_s=DEFAULT_DEBOUNCE_S):
        self.debounce_s = debounce_s
        self.watch = {}                    # key -> ChannelWatch
        self.fired = {}                    # key -> last fire ts (kept when a channel disappears and comes back, e.g. after a recalculation)

    def prime(self, last_fires):
        """last_fires: {key: ts} from the persisted alert log, so a restart does not repeat a recent alert."""
        for k, t in last_fires.items():
            self.fired[k] = max(t, self.fired.get(k, 0))
            w = self.watch.get(k)
            if w is not None:                                  # a watch that already exists (channels were set before priming) must know too
                w.last_fire = max(self.fired[k], w.last_fire or 0)

    def set_channels(self, channels):
        keep = {}
        for ch in channels:
            k = key_of(ch)
            keep[k] = self.watch.get(k) or ChannelWatch(ch.top, ch.bottom, self.fired.get(k))
        self.watch = keep

    def feed_bar(self, ts, low, high, close, channels):
        """Feed one bar (open time ts, range low..high, close) against the current scored channels. Returns the list of Events (possibly empty)."""
        out = []
        for ch in channels:
            k = key_of(ch)
            w = self.watch.get(k)
            if w is None:
                w = self.watch[k] = ChannelWatch(ch.top, ch.bottom, self.fired.get(k))
            r = w.feed(ts, low, high, close, self.debounce_s)
            if r is not None:
                self.fired[k] = ts
                kind, direction, edge, through = r
                out.append(Event(kind, k, ch.tf, ch.top, ch.bottom, direction, edge, ts, close, through))
        return out


# ---------------------------------------------------------------- neighbours and text
def next_stronger(ch, channels, score_of, direction, edge):
    """Nearest channel with a HIGHER score lying entirely on one side of the touched edge.
    direction 'below' or 'above'. Returns (channel, gap_pct of the touched edge price) or None."""
    best = None
    for o in channels:
        if o is ch or score_of(o) <= score_of(ch):
            continue
        if direction == "below" and o.top < edge:
            gap = edge - o.top
        elif direction == "above" and o.bottom > edge:
            gap = o.bottom - edge
        else:
            continue
        if best is None or gap < best[1]:
            best = (o, gap)
    if best is None:
        return None
    return best[0], best[1] / edge * 100.0


def _fmt_ch(c, dec=0):
    f = "{:,.%df}" % dec
    return "%s %s-%s" % (c.tf, f.format(c.bottom), f.format(c.top)) if c.top != c.bottom else "%s %s" % (c.tf, f.format(c.top))


def _neighbour(txt, nb, word, dec=0):
    if nb is None:
        return "%s: no stronger channel %s in the current set" % (txt, word)
    c, pct = nb
    return "%s: %s (tier %s, %.1f%% %s)" % (txt, _fmt_ch(c, dec), c.tier, pct, word)


def format_alert(ev, scored, ctx_text, macro_text, muted, symbol="BTCUSDT", now=None, asia_text="", age_text=None, decimals=0):
    """The alert text. `scored` is the list of Scored for the whole current set; the touched channel is found by key."""
    ch = next((c for c in scored if key_of(c) == ev.key), None)
    if ch is None:
        return "SR RADAR | channel no longer in the set"
    now = time.time() if now is None else now
    head = "SR RADAR | "
    if ev.kind == "TOUCH":
        if ev.direction == "long":
            head += "SUPPORT touched from above | long bias | "
        else:
            head += "RESISTANCE touched from below | short bias | "
    else:
        head += "price is ALREADY INSIDE a channel | no touch event | "
    head += "%s %s" % (symbol, "{:,.2f}".format(ev.price))
    if muted:
        head = "[MUTED: ASIA SESSION, INFO ONLY] " + head
    lines = [head]
    pdesc = "%d pivot%s, %d touches" % (ch.pivots, "" if ch.pivots == 1 else "s", ch.touches)
    lines.append("%s channel %s-%s | tier %s (score %.1f; %s)%s" % (
        ch.tf, "{:,.2f}".format(ch.bottom), "{:,.2f}".format(ch.top), ch.tier, ch.score, pdesc,
        (" | edge touched %s" % "{:,.2f}".format(ev.edge)) if ev.edge is not None else ""))
    if age_text:
        lines.append(age_text)
    if ev.kind == "TOUCH":
        edge = ev.edge
        sc = lambda c: c.score                                        # noqa: E731
        fail_dir, hold_dir = ("below", "above") if ev.direction == "long" else ("above", "below")
        fail = next_stronger(ch, scored, sc, fail_dir, edge)
        hold = next_stronger(ch, scored, sc, hold_dir, edge)
        lines.append(_neighbour("If it fails, next stronger", fail, fail_dir, decimals) + "; " + _neighbour("if it holds, next stronger", hold, hold_dir, decimals))
        if ev.through:
            lines.append("This bar already CLOSED THROUGH the far edge: the level may be breaking, not bouncing.")
    lines.append("Context: " + ctx_text)
    if macro_text:
        lines.append(macro_text)
    if muted:
        lines.append("ASIA SESSION (%s UTC): muted. Your rule: no trading in Asia time. No notification, no Telegram." % asia_text)
    lines.append("ALERT ONLY: no order placed. Levels from an UNVALIDATED port of the LonesomeTheBlue indicator; evidence tier INFORMATION (docs/SR_RADAR.md).")
    return "\n".join(lines)
