"""News-impact worker logic (decision D53). One poll: collect the stories (src/news/feed.py, Google News RSS), score each new story once (rule scorer at once, the claude CLI for at most 20 stories
per call under the rate limit), append to data/news_impact/scores.jsonl, log elapsed-horizon outcomes (Binance 1h candles, never before 2026-10-01) to outcomes.jsonl, write status.json, and
decide about a Mac pop-up. Every dependency is injected so the tests never touch the network, the CLI or the clock. LIVE CONTEXT ONLY, model judgement, UNTESTED. Python 3.9 compatible."""
import time

from . import claude_scorer, outcomes, rules, schema, store


def _safe_url(u):
    try:
        from src.news import feed
        return feed.safe_url(u) if isinstance(u, str) else None
    except Exception:
        return None


class Popup:
    """Edge rule: a story scored for the first time in this poll, published within the last hour, with a direction and a magnitude at or above the pinned minimum; muted in the Asia window;
    one per debounce window. The text is fixed (category from a fixed list); the headline is never put into the pop-up."""

    def __init__(self, cfg):
        self.cfg = cfg["popup"]
        self.last = None

    def muted(self, now):
        h = time.gmtime(now).tm_hour
        a, b = self.cfg["asia_utc"]
        return a <= h < b

    def decide(self, now, rec):
        if rec.get("direction") not in (-1, 1) or rec.get("magnitude", 0) < self.cfg["min_magnitude"] or now - rec.get("ts", 0) > 3600:
            return None
        if self.muted(now) or (self.last is not None and now - self.last < self.cfg["debounce_minutes"] * 60):
            return None
        self.last = now
        return "New %s BTC news story, magnitude %d of 3 (%s). Model judgement, untested." % ("bullish" if rec["direction"] > 0 else "bearish", rec["magnitude"], rec["category"])


class Worker:
    def __init__(self, cfg=None, base=None, collect=None, fetch=None, score=None, hourly=None, clock=time.time, use_claude=True, notifier=None, out=print):
        self.cfg = cfg or rules.load_config()
        self.base = base
        self.collect, self.fetch, self.score_fn, self.hourly = collect, fetch, score or claude_scorer.score_batch, hourly
        self.clock, self.use_claude, self.notifier, self.out = clock, use_claude, notifier, out
        self.rules = rules.RuleScorer(self.cfg)
        self.popup = Popup(self.cfg)
        self.attempts = {}
        self.popped = set()
        self.last_reason = ""
        self.scorer_mode = "rules"
        self._load_popup()                      # a restart must not re-pop the same story or forget the debounce

    def _limiter(self):
        """-> (RateLimiter or None, state). FAILS CLOSED: a rate log that exists but cannot be read, or has a line that does not parse, gives None (no model call). A MISSING file is a fresh start.
        A 'started' stamp counts as a call; 'result' lines (phase 'result') are not counted again."""
        lim = self.cfg["limits"]
        rows, state = store.read_jsonl_strict("calls.jsonl", self.base)
        if state in ("corrupt", "unreadable"):
            return None, state
        stamps = [r["t"] for r in rows if r.get("phase") != "result" and isinstance(r.get("t"), (int, float)) and not isinstance(r.get("t"), bool)]
        if len(stamps) != len([r for r in rows if r.get("phase") != "result"]):
            return None, "corrupt"
        return claude_scorer.RateLimiter(stamps, lim["min_gap_seconds"], lim["max_calls_per_day"]), state

    def _load_popup(self):
        d = store.read_json("popup_state.json", self.base)
        if isinstance(d.get("last"), (int, float)) and not isinstance(d.get("last"), bool):
            self.popup.last = d["last"]
        if isinstance(d.get("popped"), list):
            self.popped = set(x for x in d["popped"] if isinstance(x, str))

    def _save_popup(self):
        try:
            store.write_json("popup_state.json", {"last": self.popup.last, "popped": sorted(self.popped)[-500:]}, self.base)
        except OSError:
            pass

    def poll(self, notify=True):
        """-> status dict. Never raises (BaseException such as Ctrl-C still propagates). The fallback itself is guarded too: _finish and _limiter are wrapped, a failure is logged and a minimal status returned (review F3)."""
        now = self.clock()
        try:
            return self._poll(notify)
        except Exception as e:
            st = {"ts": int(now), "pollOk": False, "error": "poll failed: %s: %s" % (type(e).__name__, str(e)[:100]), "newStories": 0, "claudeScored": 0, "dropped": 0, "outcomesLogged": 0, "outcomeError": ""}
            try:
                return self._finish(st, now)
            except Exception as e2:
                try:
                    self.out("news impact: status could not be finished: %s: %s" % (type(e2).__name__, str(e2)[:100]))
                except Exception:
                    pass
                st.update({"scorer": "rules", "reason": "status could not be finished", "callsToday": None, "lastCallTs": None, "nextCallTs": None})
                return st

    def _poll(self, notify=True):
        """-> status dict (also written to status.json). Never raises."""
        now = self.clock()
        lim = self.cfg["limits"]
        st = {"ts": int(now), "pollOk": False, "error": "", "newStories": 0, "claudeScored": 0, "dropped": 0, "outcomesLogged": 0, "outcomeError": ""}
        try:
            stories, rep = self.collect(self.fetch, now)
        except Exception as e:
            st["error"] = "news fetch failed: %s: %s" % (type(e).__name__, str(e)[:100])
            return self._finish(st, now)
        st["pollOk"] = True
        horizon = now - lim["story_window_hours"] * 3600
        recent = []
        for s in stories:
            if not isinstance(s.get("title"), str) or not isinstance(s.get("ts"), (int, float)) or s["ts"] < horizon:
                continue
            recent.append({"id": schema.story_id(s["title"]), "title": schema.clean_title(s["title"]), "source": str(s.get("source", ""))[:60], "url": _safe_url(s.get("url")), "ts": int(s["ts"])})
        have = store.best_scores(store.read_jsonl("scores.jsonl", self.base))
        scored_now = {}                       # id -> the record written in THIS poll (a model score replaces a rule score of the same poll)
        # 1. every story without any score gets a transparent rule score at once
        for s in recent:
            if s["id"] in have:
                continue
            sc = self.rules.score(s["title"], s["id"])
            rec = dict(sc, ts=s["ts"], title=s["title"], source=s["source"], url=s["url"], scorer="rules", scoredAt=int(now))
            store.append_jsonl("scores.jsonl", rec, self.base)
            have[s["id"]] = scored_now[s["id"]] = rec
            st["newStories"] += 1
        # 2. the model: stories without a claude score, newest first, one call per poll, rate limited
        if not self.use_claude:
            self.scorer_mode, self.last_reason = "rules", "model scoring switched off (--no-claude)"
        else:
            cand = [s for s in recent if have.get(s["id"], {}).get("scorer") != "claude" and self.attempts.get(s["id"], 0) < 2]
            cand.sort(key=lambda s: -s["ts"])
            if cand:
              with store.Lock(self.base):                          # check, 'started' stamp and call are one critical section across processes
                now = self.clock()
                lm, lstate = self._limiter()
                if lm is None:
                    ok, why = False, "rate log unreadable: model scoring paused, rule scorer active"
                else:
                    ok, why, nxt = lm.allowed(now)
                    if lstate == "missing" and ok:
                        self.out("news impact: no rate log yet (calls.jsonl missing): treated as a fresh start")
                if not ok:
                    self.scorer_mode, self.last_reason = "rules", why
                else:
                    batch = cand[:lim["batch_max"]]
                    try:
                        store.append_jsonl("calls.jsonl", {"t": int(now), "phase": "started", "asked": len(batch)}, self.base)       # counted BEFORE the call, so a killed call still counts
                    except OSError:
                        self.scorer_mode, self.last_reason = "rules", "rate log not writable: model scoring paused, rule scorer active"
                        batch = []
                    try:
                        if not batch:
                            raise claude_scorer.ScoreError(self.last_reason)
                        scores, dropped, meta = self.score_fn(batch, self.cfg)
                        store.append_jsonl("calls.jsonl", {"t": int(now), "phase": "result", "ok": True, "asked": len(batch), "valid": len(scores), "dropped": dropped, "model": meta.get("model"), "costUsd": meta.get("costUsd")}, self.base)
                        by = {s["id"]: s for s in batch}
                        got = set()
                        for sc in scores:
                            s = by[sc["id"]]
                            rec = dict(sc, ts=s["ts"], title=s["title"], source=s["source"], url=s["url"], scorer="claude", scoredAt=int(now))
                            store.append_jsonl("scores.jsonl", rec, self.base)
                            have[sc["id"]] = scored_now[sc["id"]] = rec
                            got.add(sc["id"])
                        for s in batch:
                            if s["id"] not in got:
                                self.attempts[s["id"]] = self.attempts.get(s["id"], 0) + 1
                        st["claudeScored"], st["dropped"] = len(scores), dropped
                        self.scorer_mode, self.last_reason = "claude", ""
                    except Exception as e:                  # ScoreError, or anything else the scorer or a write raised: log, fall back to rules; the started stamp stays counted
                        if batch:
                            try:
                                store.append_jsonl("calls.jsonl", {"t": int(now), "phase": "result", "ok": False, "asked": len(batch), "error": str(e)[:160]}, self.base)
                            except OSError:
                                pass
                        for s in batch:
                            self.attempts[s["id"]] = self.attempts.get(s["id"], 0) + 1
                        self.scorer_mode, self.last_reason = "rules", (str(e) if isinstance(e, claude_scorer.ScoreError) else "%s: %s" % (type(e).__name__, str(e)))[:160]
        # 3. pop-up for a story scored in this poll that is fresh and magnitude 3 (a model score only reaches 3; the rule scorer never does); once per story
        if notify and self.notifier:
            for sid, rec in scored_now.items():
                if sid in self.popped:
                    continue
                text = self.popup.decide(now, rec)
                if text:
                    self.popped.add(sid)
                    self._save_popup()
                    self.out("ALERT news: " + text)
                    try:
                        self.notifier("BTC news (model judgement, untested)", text)
                    except Exception:
                        pass
        # 4. outcomes
        try:
            self._outcomes(have, now, st)
        except Exception as e:
            st["outcomeError"] = "%s: %s" % (type(e).__name__, str(e)[:100])
        return self._finish(st, now)

    def _outcomes(self, have, now, st):
        rows = store.read_jsonl("outcomes.jsonl", self.base)
        done = {}
        for r in rows:
            done.setdefault(r.get("id"), set()).add(r.get("horizon"))
        recs = [r for r in have.values() if isinstance(r.get("ts"), (int, float))]
        start = outcomes.pending_start(recs, done, now)
        if start is None:
            return
        candles = (self.hourly or outcomes.fetch_hourly)(start, now)
        for r in recs:
            for o in outcomes.compute(r, candles, now, done.get(r["id"], ())):
                store.append_jsonl("outcomes.jsonl", o, self.base)
                st["outcomesLogged"] += 1

    def _finish(self, st, now):
        lm, lstate = self._limiter()
        if lm is None:
            st.update({"scorer": "rules", "reason": "rate log unreadable: model scoring paused, rule scorer active", "callsToday": None, "lastCallTs": None, "nextCallTs": None})
        else:
            ok, why, nxt = lm.allowed(now)
            st.update({"scorer": self.scorer_mode, "reason": self.last_reason, "callsToday": lm.calls_today(now), "lastCallTs": int(lm.stamps[-1]) if lm.stamps else None, "nextCallTs": int(nxt) if not ok else None})
        st.update({"maxCallsPerDay": self.cfg["limits"]["max_calls_per_day"], "useClaude": bool(self.use_claude)})
        try:
            store.write_status(st, self.base)
        except OSError as e:
            st["error"] = (st.get("error") or "") + " status not written: %s" % type(e).__name__
        return st
