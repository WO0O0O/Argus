"use strict";
// Live replay (work order 9, D54, D55). Practice on REAL historical candles served by /api/replay/*; never synthetic, never the sealed holdout (2025-10-01 to 2026-09-30).
// Part 1: pure functions (fills, swap, costs, metrics, the rule engine). They are exported for the node tests (tests/app/test_replay_core.py) and used by the page.
// Part 2: the page (textContent only, GET only, localStorage only inside try/catch).
(function () {
  var DAY = 86400;
  var Core = {};
  var TIER_RANK = { WEAK: 0, MODERATE: 1, STRONG: 2, MAJOR: 3 };
  Core.TIER_RANK = TIER_RANK;

  // ---- costs. Profile fields come from /api/replay/info (config/cost_profiles_vantage_v2.json): swapLongAnnualPct (negative = charged), swapShortAnnualPct, roundTripBps, tripleSwapDay, swapHourUtc.
  // ASSUMED swap time: 22:00 UTC (the MT5 rollover is UNVERIFIED). A position is charged for each rollover instant it is held over: 1 night, 3 on Friday (covering the weekend), 0 on Saturday and Sunday.
  Core.swapNights = function (t0, t1, hour, tripleDow) {
    hour = hour === undefined ? 22 : hour;
    tripleDow = tripleDow === undefined ? 5 : tripleDow;
    var n = 0, d = Math.floor((t0 - hour * 3600) / DAY) + 1;
    for (;; d++) {
      var r = d * DAY + hour * 3600;
      if (r > t1) break;
      var dow = new Date(r * 1000).getUTCDay();
      n += dow === tripleDow ? 3 : (dow === 6 || dow === 0) ? 0 : 1;
    }
    return n;
  };
  // USD cost of the swap (positive = a charge). Percent of the price at entry, per night: annual% / 365 (arithmetic, UNVERIFIED).
  Core.swapUsd = function (side, lots, price, t0, t1, prof) {
    var ann = side > 0 ? prof.swapLongAnnualPct : prof.swapShortAnnualPct;
    if (typeof ann !== "number") ann = 0;
    return -(ann / 100 / 365) * Core.swapNights(t0, t1, prof.swapHourUtc, typeof prof.tripleDow === "number" ? prof.tripleDow : 5) * lots * price;
  };
  // Spread: half of the round-trip bps on each fill.
  Core.spreadUsd = function (lots, price, bps) { return lots * price * ((bps || 0) / 2) / 10000; };

  // ---- fills. bar = {t,o,h,l,c}. pos = {side(+1 long, -1 short), lots, entryT, entryPrice, stop|null, target|null}.
  // Gap first: a bar that OPENS beyond the stop fills at the open (worse than the stop); one that opens beyond the target fills at the open. Inside a bar, if both stop and target
  // were reachable the STOP is assumed first (conservative). Returns null or {price, reason}.
  Core.stepBar = function (pos, b) {
    var L = pos.side > 0, st = pos.stop, tg = pos.target;
    if (st !== null && st !== undefined && (L ? b.o <= st : b.o >= st)) return { price: b.o, reason: "stop-gap" };
    if (tg !== null && tg !== undefined && (L ? b.o >= tg : b.o <= tg)) return { price: b.o, reason: "target-gap" };
    var sh = st !== null && st !== undefined && (L ? b.l <= st : b.h >= st);
    var th = tg !== null && tg !== undefined && (L ? b.h >= tg : b.l <= tg);
    if (sh) return { price: st, reason: "stop" };
    if (th) return { price: tg, reason: "target" };
    return null;
  };
  Core.closeTrade = function (pos, exitT, exitP, reason, prof, gbpPerUsd) {
    var gross = pos.side * (exitP - pos.entryPrice) * pos.lots;
    var spread = Core.spreadUsd(pos.lots, pos.entryPrice, prof.roundTripBps) + Core.spreadUsd(pos.lots, exitP, prof.roundTripBps);
    var swap = Core.swapUsd(pos.side, pos.lots, pos.entryPrice, pos.entryT, exitT, prof);
    var pnl = gross - spread - swap;
    var risk = pos.stop !== null && pos.stop !== undefined ? Math.abs(pos.entryPrice - pos.stop) * pos.lots : null;
    return { side: pos.side, lots: pos.lots, entryT: pos.entryT, entryPrice: pos.entryPrice, stop: pos.stop === undefined ? null : pos.stop, target: pos.target === undefined ? null : pos.target,
             exitT: exitT, exitPrice: exitP, reason: reason, gross: gross, spread: spread, swap: swap, pnlUsd: pnl, pnlGbp: pnl * (gbpPerUsd || 0), r: risk && risk > 0 ? pnl / risk : null };
  };
  Core.markUsd = function (pos, price, prof) { return pos.side * (price - pos.entryPrice) * pos.lots - Core.spreadUsd(pos.lots, pos.entryPrice, prof.roundTripBps); };

  // ---- metrics. trades: closeTrade records; eq: [[t, usd], ...] (realised plus open mark).
  Core.metrics = function (trades, eq) {
    var n = trades.length, wins = 0, gw = 0, gl = 0, rs = [], total = 0;
    trades.forEach(function (t) {
      total += t.pnlUsd;
      if (t.pnlUsd > 0) { wins++; gw += t.pnlUsd; } else gl += -t.pnlUsd;
      if (typeof t.r === "number") rs.push(t.r);
    });
    var peak = 0, dd = 0;
    (eq || []).forEach(function (p) { if (p[1] > peak) peak = p[1]; if (peak - p[1] > dd) dd = peak - p[1]; });
    return { n: n, wins: wins, winRate: n ? wins / n : null, avgR: rs.length ? rs.reduce(function (a, b) { return a + b; }, 0) / rs.length : null, nR: rs.length,
             pf: gl > 0 ? gw / gl : null, total: total, maxDD: dd };
  };

  // ---- indicators on closes (Wilder RSI, EMA seeded with the SMA of the first n closes). Pure; null until enough closes.
  Core.rsi = function (closes, n) {
    if (closes.length <= n) return null;
    var g = 0, l = 0, i;
    for (i = 1; i <= n; i++) { var d = closes[i] - closes[i - 1]; if (d > 0) g += d; else l -= d; }
    g /= n; l /= n;
    for (i = n + 1; i < closes.length; i++) { var e = closes[i] - closes[i - 1]; g = (g * (n - 1) + (e > 0 ? e : 0)) / n; l = (l * (n - 1) + (e < 0 ? -e : 0)) / n; }
    return l === 0 ? (g > 0 ? 100 : 50) : 100 - 100 / (1 + g / l);
  };

  // ---- the rule engine (RULE MODE). bars: ascending [t,o,h,l,c,v] of the simulation timeframe, step seconds. ctx supplies what was known at a time t, never later:
  //   ctx.channelsAt(t) -> [{tf, top, bottom, score, tier}] | null,  ctx.rsiAt(t) -> number | null (RSI of the filter timeframe's CLOSED bars),  ctx.emaSide(t) -> +1 | -1 | null (daily close vs EMA200).
  // Rule: a bar whose range touches a channel of tier >= p.minTier. Long: channel entirely below the previous close, entry as a limit at the channel top (at the open if the bar opens inside it).
  // Short mirrored at the channel bottom. One open position at a time. Same-bar stop is assumed before the target. Session end: flat at the first bar starting at or after p.endHour UTC.
  // p = { minTier, side: "long"|"short"|"both", rsiOp: "<="|">="|null, rsiVal, emaFilter: bool, asiaBlock: bool, stopMode: "pct"|"edge", stopVal, targetMode: "pct"|"r", targetVal, sessionEnd: bool, endHour, lots, gbpPerUsd }
  Core.runRule = function (bars, step, ctx, p, prof) {
    var trades = [], eq = [], pos = null, real = 0, skipped = { warm: 0 }, minRank = TIER_RANK[p.minTier] || 0, i;
    function finish(t, price, reason) { var tr = Core.closeTrade(pos, t, price, reason, prof, p.gbpPerUsd); tr.tier = pos.tier; tr.tf = pos.chTf; trades.push(tr); real += tr.pnlUsd; pos = null; }
    for (i = 1; i < bars.length; i++) {
      var a = bars[i], b = { t: a[0], o: a[1], h: a[2], l: a[3], c: a[4] }, prev = bars[i - 1][4], hour = new Date(b.t * 1000).getUTCHours(), closedNow = false;
      if (pos) {
        if (p.sessionEnd && hour >= p.endHour) { finish(b.t, b.o, "session end"); closedNow = true; }
        else {
          var f = Core.stepBar(pos, b);
          if (f) { finish(b.t + step, f.price, f.reason); closedNow = true; }
        }
      }
      if (!pos && !closedNow && !(p.asiaBlock && hour < 8) && !(p.sessionEnd && hour >= p.endHour)) {
        var chs = ctx.channelsAt(b.t), best = null, sideNow = 0;
        if (chs) {
          chs.forEach(function (ch) {
            if ((TIER_RANK[ch.tier] || 0) < minRank) return;
            if ((p.side === "long" || p.side === "both") && ch.top <= prev && b.l <= ch.top && (!best || ch.score > best.score)) { best = ch; sideNow = 1; }
            else if ((p.side === "short" || p.side === "both") && ch.bottom >= prev && b.h >= ch.bottom && (!best || ch.score > best.score)) { best = ch; sideNow = -1; }
          });
        }
        if (best) {
          var ok = true;
          if (p.rsiOp) { var rv = ctx.rsiAt(b.t); if (rv === null || rv === undefined) { skipped.warm++; ok = false; } else ok = p.rsiOp === "<=" ? rv <= p.rsiVal : rv >= p.rsiVal; }
          if (ok && p.emaFilter) { var es = ctx.emaSide(b.t); if (es === null || es === undefined) { skipped.warm++; ok = false; } else ok = es === sideNow; }
          if (ok) {
            var entry = sideNow > 0 ? (b.o <= best.top ? b.o : best.top) : (b.o >= best.bottom ? b.o : best.bottom), stop, target;
            if (p.stopMode === "edge") stop = sideNow > 0 ? best.bottom * (1 - p.stopVal / 100) : best.top * (1 + p.stopVal / 100);
            else stop = entry * (1 - sideNow * p.stopVal / 100);
            var risk = Math.abs(entry - stop);
            target = p.targetMode === "r" ? entry + sideNow * p.targetVal * risk : entry * (1 + sideNow * p.targetVal / 100);
            if (risk > 0 && (sideNow > 0 ? stop < entry : stop > entry)) {
              pos = { side: sideNow, lots: p.lots, entryT: b.t, entryPrice: entry, stop: stop, target: target, tier: best.tier, chTf: best.tf };
              var f2 = Core.stepBar({ side: pos.side, stop: pos.stop, target: null }, { t: b.t, o: entry, h: b.h, l: b.l, c: b.c });          // the entry bar itself: ONLY the stop is evaluated (worst-case order: the high or low may have printed before the limit filled); the target can fill from the next bar on
              if (f2) finish(b.t + step, f2.price, f2.reason);
            }
          }
        }
      }
      eq.push([b.t + step, real + (pos ? Core.markUsd(pos, b.c, prof) : 0)]);
    }
    if (pos && bars.length) finish(bars[bars.length - 1][0] + step, bars[bars.length - 1][4], "end of period");
    return { trades: trades, eq: eq, metrics: Core.metrics(trades, eq), skipped: skipped };
  };

  if (typeof module !== "undefined" && module.exports) module.exports = Core;
  if (typeof window === "undefined" || typeof document === "undefined") return;
  window.TradeReplayCore = Core;
  window.TradeReplay = window.TradeReplay || {};
  // ================= Part 2: the page
  var NS = "http://www.w3.org/2000/svg";
  var TFS = { "1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400 };
  var TF_LIST = ["1m", "5m", "15m", "1h", "4h", "1d"];
  var CAMPAIGN_RISK_GBP = 100, DAILY_LOSS_GBP = 200;          // example values only: replace them with your own limits; the replay only warns, it never blocks
  function h(tag, attrs) {
    var e = document.createElement(tag);
    if (attrs) for (var k in attrs) {
      if (k === "class") e.className = attrs[k];
      else if (k === "text") e.textContent = attrs[k];
      else if (k.slice(0, 2) === "on") e.addEventListener(k.slice(2), attrs[k]);
      else if (attrs[k] !== null && attrs[k] !== undefined) e.setAttribute(k, attrs[k]);
    }
    for (var i = 2; i < arguments.length; i++) {
      var c = arguments[i];
      if (c === null || c === undefined || c === false) continue;
      e.appendChild(typeof c === "string" || typeof c === "number" ? document.createTextNode(String(c)) : c);
    }
    return e;
  }
  function sv(tag, attrs) { var e = document.createElementNS(NS, tag); for (var k in attrs) e.setAttribute(k, attrs[k]); return e; }
  function clear(e) { while (e.firstChild) e.removeChild(e.firstChild); return e; }
  function isNum(x) { return typeof x === "number" && isFinite(x); }
  function two(n) { return (n < 10 ? "0" : "") + n; }
  function utc(t) { var d = new Date(t * 1000); return d.getUTCFullYear() + "-" + two(d.getUTCMonth() + 1) + "-" + two(d.getUTCDate()) + " " + two(d.getUTCHours()) + ":" + two(d.getUTCMinutes()); }
  function money(x, d) { return isNum(x) ? (x < 0 ? "−" : x > 0 ? "+" : "") + Math.abs(x).toLocaleString(undefined, { minimumFractionDigits: d === undefined ? 2 : d, maximumFractionDigits: d === undefined ? 2 : d }) : "n/a"; }
  function gbpS(x, d) { return isNum(x) ? (x < 0 ? "−" : x > 0 ? "+" : "") + "£" + Math.abs(x).toLocaleString(undefined, { minimumFractionDigits: d === undefined ? 2 : d, maximumFractionDigits: d === undefined ? 2 : d }) : "n/a"; }
  function num(x, d) { return isNum(x) ? x.toLocaleString(undefined, { minimumFractionDigits: d || 0, maximumFractionDigits: d || 0 }) : "n/a"; }
  function cls(x) { return isNum(x) ? (x > 0 ? "up" : x < 0 ? "dn" : "") : "dim"; }
  function api(path) {
    return fetch(path, { credentials: "same-origin" }).then(function (r) {
      return r.json().catch(function () { return { error: "HTTP " + r.status }; }).then(function (j) { if (!r.ok) throw new Error(j && j.error ? j.error : "HTTP " + r.status); return j; });
    });
  }
  // localStorage: every call in try/catch; a failure only means nothing is saved.
  function lsGet(k) { try { var v = window.localStorage.getItem(k); return v ? JSON.parse(v) : null; } catch (e) { return null; } }
  function lsSet(k, v) { try { window.localStorage.setItem(k, JSON.stringify(v)); return true; } catch (e) { return false; } }
  var K_SESS = "trade.replay.sessions", K_RUNS = "trade.replay.runs", K_DRAW = "trade.replay.draw.";
  function infoIcon(text) { return h("span", { class: "info", title: text, text: "ⓘ" }); }

  var R = { disabled: true, info: null, mode: "practice", host: null, sess: null, timer: null, view: null, rule: null, err: "" };

  // ---------- allowed dates
  function dayOk(info, d) { return d >= info.minTs && d < info.now && !(d < info.sealedEnd && d + DAY > info.sealedStart); }
  function rangeOk(info, a, b) { return a >= info.minTs && b > a && b <= info.now && !(a < info.sealedEnd && b > info.sealedStart); }
  function datePicker(info) {
    var yS = h("select", { "aria-label": "Year" }), mS = h("select", { "aria-label": "Month" }), dS = h("select", { "aria-label": "Day" }), hS = h("select", { "aria-label": "Hour UTC" });
    var box = h("span", { class: "rpdate" }, yS, mS, dS, hS, h("span", { class: "dim", text: " UTC" }));
    function fill(sel, items, cur) {
      var first = null, hit = false;
      clear(sel);
      items.forEach(function (it) {
        var o = h("option", { value: String(it.v), text: it.t }); if (it.dis) o.disabled = true; else if (first === null) first = it.v;
        if (!it.dis && String(it.v) === String(cur)) { o.selected = true; hit = true; }
        sel.appendChild(o);
      });
      if (!hit && first !== null) sel.value = String(first);
    }
    function dayStart(y, m, d) { return Date.UTC(y, m - 1, d) / 1000; }
    function rebuild() {
      var y0 = new Date(info.minTs * 1000).getUTCFullYear(), y1 = new Date(info.now * 1000).getUTCFullYear(), ys = [], i;
      for (i = y0; i <= y1; i++) ys.push({ v: i, t: String(i) });
      var y = parseInt(yS.value || y1, 10) || y1; fill(yS, ys, y); y = parseInt(yS.value, 10);
      var ms = [], mnames = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
      for (i = 1; i <= 12; i++) { var any = false, dim = new Date(Date.UTC(y, i, 0)).getUTCDate(); for (var d = 1; d <= dim && !any; d++) any = dayOk(info, dayStart(y, i, d)); ms.push({ v: i, t: mnames[i - 1], dis: !any }); }
      fill(mS, ms, mS.value); var m = parseInt(mS.value, 10) || 1;
      var dim2 = new Date(Date.UTC(y, m, 0)).getUTCDate(), dsl = [];
      for (i = 1; i <= dim2; i++) dsl.push({ v: i, t: two(i), dis: !dayOk(info, dayStart(y, m, i)) });
      fill(dS, dsl, dS.value); var dd = parseInt(dS.value, 10) || 1, ds = dayStart(y, m, dd), hs = [];
      for (i = 0; i < 24; i++) hs.push({ v: i, t: two(i) + ":00", dis: !(dayOk(info, ds) && ds + i * 3600 < info.now - 3600) });
      fill(hS, hs, hS.value);
    }
    [yS, mS, dS].forEach(function (s) { s.addEventListener("change", rebuild); });
    var api2 = {
      el: box,
      get: function () { var y = parseInt(yS.value, 10), m = parseInt(mS.value, 10), d = parseInt(dS.value, 10), hh = parseInt(hS.value, 10); if (!(y && m && d) || isNaN(hh)) return null; var t = dayStart(y, m, d) + hh * 3600; return dayOk(info, dayStart(y, m, d)) ? t : null; },
      set: function (t) { var d = new Date(t * 1000); yS.value = String(d.getUTCFullYear()); rebuild(); mS.value = String(d.getUTCMonth() + 1); rebuild(); dS.value = String(d.getUTCDate()); rebuild(); hS.value = String(d.getUTCHours()); }
    };
    rebuild();
    return api2;
  }
  // A random allowed start so that [start, start + len] stays inside ONE allowed window (before the sealed year, or after it).
  function randomStart(info, len) {
    var wins = [[info.minTs, info.sealedStart - len], [info.sealedEnd, info.now - len - 3600]].filter(function (w) { return w[1] > w[0]; });
    if (!wins.length) return null;
    var tot = wins.reduce(function (a, w) { return a + (w[1] - w[0]); }, 0), r = Math.random() * tot, i;
    for (i = 0; i < wins.length; i++) { var w = wins[i]; if (r < w[1] - w[0]) return Math.floor((w[0] + r) / 3600) * 3600; r -= w[1] - w[0]; }
    return Math.floor(wins[0][0] / 3600) * 3600;
  }
  var UNITS = { hours: 3600, days: DAY, weeks: 7 * DAY };

  // ---------- candles (incremental)
  function candlesUrl(a, b, tf) { return "/api/replay/candles?start=" + a + "&end=" + b + "&tf=" + encodeURIComponent(tf); }
  function loadBars(a, b, tf) {
    var step = TFS[tf], chunk = R.info.maxBars[tf] * step, out = [];
    function next(from) {
      if (from >= b) return Promise.resolve(out);
      var to = Math.min(b, from + chunk);
      return api(candlesUrl(from, to, tf)).then(function (d) { d.candles.forEach(function (c) { out.push(c); }); return next(to); });
    }
    return next(a);
  }
  function ema(bars, n) {
    var out = [], k = 2 / (n + 1), e = null, sum = 0, i;
    for (i = 0; i < bars.length; i++) { var c = bars[i][4]; if (i < n - 1) { sum += c; continue; } if (e === null) { sum += c; e = sum / n; } else e = c * k + e * (1 - k); out.push({ time: bars[i][0], value: e }); }
    return out;
  }
  function rsiSeries(bars, n) {
    var out = [], g = 0, l = 0, i;
    for (i = 1; i < bars.length; i++) {
      var d = bars[i][4] - bars[i - 1][4], up = d > 0 ? d : 0, dn = d < 0 ? -d : 0;
      if (i <= n) { g += up / n; l += dn / n; if (i < n) continue; } else { g = (g * (n - 1) + up) / n; l = (l * (n - 1) + dn) / n; }
      out.push({ time: bars[i][0], value: l === 0 ? 100 : 100 - 100 / (1 + g / l) });
    }
    return out;
  }

  // ---------- the chart (one component for practice and rule mode)
  function mkChart(host) {
    var L = window.LightweightCharts;
    if (!L) return null;
    var chart = L.createChart(host, { autoSize: true, layout: { background: { type: "solid", color: "#000000" }, textColor: "#999999" }, grid: { vertLines: { color: "#141414" }, horzLines: { color: "#141414" } },
      crosshair: { mode: L.CrosshairMode.Normal }, timeScale: { timeVisible: true, secondsVisible: false, borderColor: "#333333" }, rightPriceScale: { borderColor: "#333333" } });
    var c = chart.addSeries(L.CandlestickSeries, { upColor: "#22d36b", downColor: "#ff4d4d", wickUpColor: "#22d36b", wickDownColor: "#ff4d4d", borderVisible: false });
    var vol = chart.addSeries(L.HistogramSeries, { priceFormat: { type: "volume" }, priceScaleId: "vol", lastValueVisible: false, priceLineVisible: false });
    chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.84, bottom: 0 } });
    var e50 = chart.addSeries(L.LineSeries, { color: "#d9a441", lineWidth: 1, priceLineVisible: false, lastValueVisible: false });
    var e200 = chart.addSeries(L.LineSeries, { color: "#6f9fd8", lineWidth: 1, priceLineVisible: false, lastValueVisible: false });
    var rsiS = chart.addSeries(L.LineSeries, { color: "#2dd4bf", lineWidth: 1, priceLineVisible: false }, 1);
    [30, 70].forEach(function (v) { rsiS.createPriceLine({ price: v, color: "#555555", lineWidth: 1, lineStyle: 2, axisLabelVisible: false, title: "" }); });
    return { chart: chart, c: c, vol: vol, e50: e50, e200: e200, rsi: rsiS, lines: [], markers: null };
  }
  function paintBars(ch, bars) {
    ch.c.setData(bars.map(function (b) { return { time: b[0], open: b[1], high: b[2], low: b[3], close: b[4] }; }));
    ch.vol.setData(bars.map(function (b) { return { time: b[0], value: b[5], color: b[4] >= b[1] ? "rgba(34,211,107,0.4)" : "rgba(255,77,77,0.4)" }; }));
    ch.e50.setData(ema(bars, 50)); ch.e200.setData(ema(bars, 200)); ch.rsi.setData(rsiSeries(bars, 14));
  }
  function setLines(ch, defs) {
    ch.lines.forEach(function (l) { try { ch.c.removePriceLine(l); } catch (e) {} });
    ch.lines = defs.map(function (d) { return ch.c.createPriceLine({ price: d.price, color: d.color, lineWidth: 1, lineStyle: d.style === undefined ? 2 : d.style, axisLabelVisible: true, title: d.title || "" }); });
  }
  var TOOLS = [["horizontal-line", "H-line"], ["ray", "Ray"], ["trend-line", "Trend"], ["rectangle", "Zone"], ["fib-retracement", "Fib"], ["text", "Text"]];
  function attachDrawings(ch, sessId, rail) {
    var LD = window.LightweightChartsDrawing, dm = null;
    if (!LD || !LD.DrawingManager) return null;
    var loading = false;
    try {
      dm = new LD.DrawingManager(ch.chart, ch.c, { magnet: "weak" });
      dm.on("change", function () { if (loading) return; try { window.localStorage.setItem(K_DRAW + sessId, dm.exportJSON()); } catch (e) {} });
      dm.on("textEdit", function (d) { var t = window.prompt("Text", d && d.text ? String(d.text) : ""); if (t !== null) dm.update(Object.assign({}, d, { text: String(t).slice(0, 500) })); });
      dm.on("tool", function () { var cur = null; try { cur = dm.tool(); } catch (e) {} var bs = rail.querySelectorAll("button[data-tool]"); for (var i = 0; i < bs.length; i++) bs[i].classList.toggle("on", bs[i].getAttribute("data-tool") === cur); });
      loading = true;
      try { var raw = window.localStorage.getItem(K_DRAW + sessId); if (raw && raw.length < 2000000) dm.importJSON(raw); } catch (e) {}
      loading = false;
    } catch (e) { dm = null; }
    clear(rail);
    if (!dm) return null;
    TOOLS.forEach(function (t) { rail.appendChild(h("button", { class: "rpb", "data-tool": t[0], title: t[0], text: t[1], onclick: function () { try { dm.setTool(dm.tool() === t[0] ? null : t[0]); } catch (e) {} } })); });
    rail.appendChild(h("button", { class: "rpb", text: "Clear", title: "Remove every drawing of this session", onclick: function () { if (window.confirm("Remove all drawings of this session?")) { try { dm.clear(); window.localStorage.setItem(K_DRAW + sessId, dm.exportJSON()); } catch (e) {} } } }));
    return dm;
  }

  // ---------- setup form (shared by practice and rule mode)
  function setupForm(onGo, goLabel, extra) {
    var info = R.info, dp = datePicker(info), len = h("input", { type: "text", value: "1", size: "3", "aria-label": "Length" });
    var unit = h("select", { "aria-label": "Length unit" }), tf = h("select", { "aria-label": "Timeframe" }), msg = h("div", { class: "rpmsg" });
    Object.keys(UNITS).forEach(function (u) { unit.appendChild(h("option", { value: u, text: u })); }); unit.value = "days";
    TF_LIST.forEach(function (t) { tf.appendChild(h("option", { value: t, text: t })); }); tf.value = "15m";
    function lenSec() { var n = parseFloat(len.value); return isNum(n) && n > 0 ? Math.round(n * UNITS[unit.value]) : null; }
    var form = h("div", { class: "rpform" },
      h("span", { class: "ntk", text: "START " }), dp.el,
      h("span", { class: "ntk", text: " LENGTH " }), len, unit,
      h("span", { class: "ntk", text: " TF " }), tf,
      h("button", { class: "ntf", text: "Random start", title: "Pick a random allowed date so you cannot choose a period you remember", onclick: function () {
        var l = lenSec() || DAY, t = randomStart(info, l); if (t === null) { msg.textContent = "No allowed period is long enough."; return; } dp.set(t); msg.textContent = "";
      } }),
      h("button", { class: "ntf on", text: goLabel, onclick: function () {
        var t0 = dp.get(), l = lenSec();
        if (t0 === null) { msg.textContent = "Pick an allowed start (the sealed year 2025-10-01 to 2026-09-30 is greyed out)."; return; }
        if (l === null || l < 3600) { msg.textContent = "Length must be at least 1 hour."; return; }
        if (l > 90 * DAY) { msg.textContent = "Length is at most 90 days."; return; }
        var t1 = Math.min(t0 + l, info.now - 120);
        if (!rangeOk(info, t0, t1)) { msg.textContent = "That period overlaps the sealed holdout (2025-10-01 to 2026-09-30) or the future. Replay never uses it; shorten the length or move the start."; return; }
        msg.textContent = ""; onGo({ t0: t0, t1: t1, tf: tf.value, len: t1 - t0 });
      } }));
    if (extra) form.appendChild(extra);
    return { el: h("div", null, form, msg), msg: msg, tf: tf };
  }

  // ---------- practice session
  function lastClose(S) { return S.bars.length ? S.bars[S.bars.length - 1][4] : null; }
  var DOW = { SUNDAY: 0, MONDAY: 1, TUESDAY: 2, WEDNESDAY: 3, THURSDAY: 4, FRIDAY: 5, SATURDAY: 6 };
  function costOk(c) { return !!c && isNum(c.roundTripBps) && isNum(c.swapLongAnnualPct) && isNum(c.swapShortAnnualPct); }
  function prof() { var c = R.info.cost; if (R.disabled || !costOk(c)) throw new Error("no cost profile"); return { swapLongAnnualPct: c.swapLongAnnualPct, swapShortAnnualPct: c.swapShortAnnualPct, roundTripBps: c.roundTripBps, swapHourUtc: R.info.swapHourUtc, tripleDow: DOW[String(c.tripleSwapDay).toUpperCase()] !== undefined ? DOW[String(c.tripleSwapDay).toUpperCase()] : 5 }; }
  function saveSession(S) {
    var all = lsGet(K_SESS) || [];
    var rec = { id: S.id, created: S.created, t0: S.startCursor, endT: S.endT, cursor: S.cursor, tf: S.tf, gbpPerUsd: S.gbp, costProfile: R.info.cost ? R.info.cost.profile : null, swapAssumption: "22:00 UTC, 3 nights Friday, 0 Sat/Sun, UNVERIFIED",
                trades: S.trades, open: S.pos, equity: S.eq.length > 1500 ? S.eq.filter(function (p, i) { return i % Math.ceil(S.eq.length / 1500) === 0; }) : S.eq, metrics: Core.metrics(S.trades, S.eq) };
    all = all.filter(function (x) { return x.id !== S.id; }); all.unshift(rec);
    lsSet(K_SESS, all.slice(0, 20));
  }
  function stopTimer() { if (R.timer) { clearInterval(R.timer); R.timer = null; } if (R.sess) R.sess.playing = false; }
  function teardown() {
    stopTimer();
    var S = R.sess;
    if (S && S.dm) { try { S.dm.destroy(); } catch (e) {} }
    if (S && S.ch) { try { S.ch.chart.remove(); } catch (e) {} }
    R.sess = null;
  }
  function startSession(cfg) {
    if (R.disabled) return;
    teardown();
    var step = TFS[cfg.tf], cursor = Math.ceil(cfg.t0 / step) * step;
    var S = { id: "S" + Date.now().toString(36), created: Math.floor(Date.now() / 1000), startCursor: cursor, endT: Math.min(cfg.t1, R.info.now - 120), tf: cfg.tf, step: step, cursor: cursor, gbp: R.info.gbpPerUsd, lots: 0.1, bars: [], buf: [],
              pos: null, trades: [], eq: [[cursor, 0]], real: 0, done: false, speed: 1, playing: false, busy: false, chDay: null, ch: null, minTier: "MODERATE", chNote: "", chart: null, dm: null, ui: {} };
    R.sess = S;
    buildSession(S);
    reloadHistory(S).then(function () { paint(S); drawPanels(S); loadChannels(S); }).catch(function (e) { R.err = e.message; sessMsg(S, "Could not load candles: " + e.message, true); });
  }
  function reloadHistory(S) {
    var lo = S.cursor >= R.info.sealedEnd ? R.info.sealedEnd : R.info.minTs, n = Math.min(300, R.info.maxBars[S.tf]), from = Math.max(lo, S.cursor - n * S.step);
    S.buf = []; S.bars = [];
    if (from >= S.cursor) return Promise.resolve();
    return loadBars(from, S.cursor, S.tf).then(function (bars) { S.bars = bars; });
  }
  function sessMsg(S, text, bad) { if (S.ui.msg) { S.ui.msg.textContent = text; S.ui.msg.className = "rpmsg" + (bad ? " bad" : ""); } }
  function ensureBuf(S, n) {
    if (S.buf.length >= n) return Promise.resolve();
    var from = S.buf.length ? S.buf[S.buf.length - 1][0] + S.step : S.cursor, want = Math.min(R.info.maxBars[S.tf], Math.max(n * 2, 8));
    var to = Math.min(from + want * S.step, S.endT, Math.floor(Date.now() / 1000) - 120);
    to = Math.floor(to / S.step) * S.step;
    if (to <= from) { S.done = true; return Promise.resolve(); }
    return api(candlesUrl(from, to, S.tf)).then(function (d) {
      d.candles.forEach(function (c) { S.buf.push(c); });
      if (!d.candles.length) { S.cursor = to; sessMsg(S, "No candles in " + utc(from) + " to " + utc(to) + " (a data gap); skipped.", false); }
    });
  }
  function revealBar(S, b) {
    S.bars.push(b); S.cursor = b[0] + S.step;
    if (S.pos) { var f = Core.stepBar(S.pos, { t: b[0], o: b[1], h: b[2], l: b[3], c: b[4] }); if (f) closePos(S, S.cursor, f.price, f.reason); }
    S.eq.push([S.cursor, S.real + (S.pos ? Core.markUsd(S.pos, b[4], prof()) : 0)]);
  }
  function tick(S, n) {
    if (S.busy || S.done) return;
    S.busy = true;
    ensureBuf(S, n).then(function () {
      var k = 0;
      while (k < n && S.buf.length && S.cursor < S.endT) { revealBar(S, S.buf.shift()); k++; }
      if (S.cursor >= S.endT) S.done = true;
      S.busy = false; paint(S); drawPanels(S); loadChannels(S);
      if (S.done) { stopTimer(); saveSession(S); setPlayLabel(S); sessMsg(S, "Session complete at " + utc(S.cursor) + " UTC.", false); }
    }).catch(function (e) { S.busy = false; stopTimer(); setPlayLabel(S); sessMsg(S, "Candle fetch failed: " + e.message, true); });
  }
  function setPlayLabel(S) { if (S.ui.play) S.ui.play.textContent = S.playing ? "❚❚ Pause" : "▶ Play"; }
  function play(S) {
    if (S.done) return;
    if (S.playing) { stopTimer(); S.playing = false; setPlayLabel(S); saveSession(S); return; }
    S.playing = true; setPlayLabel(S);
    var per = Math.min(S.speed, 10), n = Math.max(1, Math.round(S.speed / 10));
    R.timer = setInterval(function () { tick(S, n); }, 1000 / per);
  }

  // ---------- channels as of the cursor (no look-ahead: the server uses daily candles closed before the cursor day)
  function loadChannels(S) {
    var day = Math.floor(S.cursor / DAY) * DAY;
    if (S.chDay === day || S.chLoading) return;
    S.chLoading = true;
    api("/api/replay/channels?asof=" + S.cursor).then(function (d) {
      S.chLoading = false; S.chDay = day; S.ch = d.disabled ? [] : d.channels; S.chNote = d.disabled ? "Channels off: " + d.reason : "";
      drawChannelLines(S); drawPanels(S);
    }).catch(function (e) { S.chLoading = false; S.chDay = day; S.ch = []; S.chNote = "Channels unavailable: " + e.message; drawChannelLines(S); });
  }
  function drawChannelLines(S) {
    if (!S.chart) return;
    var price = lastClose(S), defs = [];
    if (S.ch && price !== null) {
      S.ch.filter(function (c) { return (Core.TIER_RANK[c.tier] || 0) >= (Core.TIER_RANK[S.minTier] || 0); })
        .sort(function (a, b) { return Math.abs((a.top + a.bottom) / 2 - price) - Math.abs((b.top + b.bottom) / 2 - price); }).slice(0, 6)
        .forEach(function (c) {
          var col = c.top < price ? "#22d36b" : c.bottom > price ? "#ff4d4d" : "#d9a441";
          defs.push({ price: c.top, color: col, title: c.tf + " " + c.tier.slice(0, 3) + " top", style: 1 });
          if (c.bottom < c.top) defs.push({ price: c.bottom, color: col, title: c.tf + " " + c.tier.slice(0, 3), style: 1 });
        });
    }
    if (S.pos) {
      defs.push({ price: S.pos.entryPrice, color: "#ffffff", title: "entry", style: 2 });
      if (S.pos.stop !== null) defs.push({ price: S.pos.stop, color: "#ff4d4d", title: "stop", style: 0 });
      if (S.pos.target !== null) defs.push({ price: S.pos.target, color: "#22d36b", title: "target", style: 0 });
    }
    setLines(S.chart, defs);
  }
  function paint(S) {
    if (!S.chart) return;
    paintBars(S.chart, S.bars);
    drawChannelLines(S);
    if (S.ui.legend && S.bars.length) { var b = S.bars[S.bars.length - 1]; S.ui.legend.textContent = utc(S.cursor) + " UTC  " + S.tf + "  O " + num(b[1], 2) + "  H " + num(b[2], 2) + "  L " + num(b[3], 2) + "  C " + num(b[4], 2); }
    if (S.ui.clock) S.ui.clock.textContent = utc(S.cursor) + " UTC";
  }

  // ---------- practice trading
  function closePos(S, t, price, reason) {
    var tr = Core.closeTrade(S.pos, t, price, reason, prof(), S.gbp);
    S.trades.push(tr); S.real += tr.pnlUsd; S.pos = null; saveSession(S);
  }
  function parseNum(s) { var v = parseFloat(String(s).replace(/,/g, "")); return isFinite(v) ? v : null; }
  function levels(S, side, price) {
    var u = S.ui, out = { stop: null, target: null, err: "" }, sv2 = u.stopV.value.trim(), tv = u.tgtV.value.trim();
    if (sv2) { var s = parseNum(sv2); if (s === null || s <= 0) out.err = "Stop is not a number."; else out.stop = u.stopM.value === "%" ? price * (1 - side * s / 100) : s; }
    if (tv) { var t = parseNum(tv); if (t === null || t <= 0) out.err = "Target is not a number."; else out.target = u.tgtM.value === "%" ? price * (1 + side * t / 100) : t; }
    if (out.stop !== null && (side > 0 ? out.stop >= price : out.stop <= price)) out.err = "The stop must be on the losing side of the entry.";
    if (out.target !== null && (side > 0 ? out.target <= price : out.target >= price)) out.err = "The target must be on the winning side of the entry.";
    return out;
  }
  function openPos(S, side) {
    var price = lastClose(S), lots = parseNum(S.ui.lots.value);
    if (S.pos) { sessMsg(S, "A position is already open (one at a time). Close it first.", true); return; }
    if (price === null) { sessMsg(S, "No candle yet.", true); return; }
    if (lots === null || lots <= 0 || lots > 100) { sessMsg(S, "Lots must be between 0.01 and 100.", true); return; }
    var lv = levels(S, side, price);
    if (lv.err) { sessMsg(S, lv.err, true); return; }
    S.lots = lots;
    S.pos = { side: side, lots: lots, entryT: S.cursor, entryPrice: price, stop: lv.stop, target: lv.target };
    sessMsg(S, (side > 0 ? "Bought " : "Sold ") + lots + " BTC at " + num(price, 2) + " (bar close, " + utc(S.cursor) + " UTC).", false);
    drawChannelLines(S); drawPanels(S); saveSession(S);
  }
  function warnings(S) {
    var out = [], hr = new Date(S.cursor * 1000).getUTCHours(), g = S.gbp, price = lastClose(S);
    if (hr < 8) out.push("Asia block: 00:00 to 08:00 UTC is a no-trade window in your rules (cursor " + two(hr) + ":xx).");
    var day = Math.floor(S.cursor / DAY), dayPnl = 0;
    S.trades.forEach(function (t) { if (Math.floor(t.exitT / DAY) === day) dayPnl += t.pnlUsd * g; });
    if (dayPnl <= -DAILY_LOSS_GBP) out.push("Daily loss limit reached: £" + Math.abs(dayPnl).toFixed(0) + " lost today (example limit £" + DAILY_LOSS_GBP + "). Stopping entries after a daily loss is a common rule.");
    var p = S.pos, lots = parseNum(S.ui.lots.value) || 0, stopV = p ? p.stop : null, entryP = p ? p.entryPrice : price;
    if (!p && price !== null) { var lv = levels(S, 1, price); stopV = lv.stop; }
    if (stopV === null && (p || lots)) out.push("No stop is set: the risk is unbounded.");
    else if (stopV !== null && entryP) { var risk = Math.abs(entryP - stopV) * (p ? p.lots : lots) * g; if (risk > CAMPAIGN_RISK_GBP) out.push("Stop risk £" + risk.toFixed(0) + " exceeds the £" + CAMPAIGN_RISK_GBP + " example ceiling."); }
    return out;
  }
  function stats(S) { return Core.metrics(S.trades, S.eq); }
  function spark(eq, w, hgt) {
    var svg = sv("svg", { width: String(w), height: String(hgt), viewBox: "0 0 " + w + " " + hgt, class: "rpspark", role: "img", "aria-label": "Equity curve" });
    if (eq.length < 2) return svg;
    var lo = Math.min.apply(null, eq.map(function (p) { return p[1]; }).concat([0])), hi = Math.max.apply(null, eq.map(function (p) { return p[1]; }).concat([0])), sp = hi - lo || 1;
    var step = Math.max(1, Math.floor(eq.length / 400)), pts = eq.filter(function (p, i) { return i % step === 0 || i === eq.length - 1; });
    var x = function (i) { return (i * w / (pts.length - 1)).toFixed(1); }, y = function (v) { return (hgt - 2 - (v - lo) / sp * (hgt - 4)).toFixed(1); };
    svg.appendChild(sv("line", { x1: "0", x2: String(w), y1: y(0), y2: y(0), class: "ntzero" }));
    svg.appendChild(sv("polyline", { points: pts.map(function (p, i) { return x(i) + "," + y(p[1]); }).join(" "), class: "ntline" }));
    return svg;
  }
  function tradeRow(t, g) {
    return h("tr", null, h("td", { class: "dim", text: utc(t.entryT).slice(5) }), h("td", { text: t.side > 0 ? "LONG" : "SHORT" }), h("td", { class: "n", text: num(t.entryPrice, 0) + " → " + num(t.exitPrice, 0) }),
      h("td", { class: "dim", text: t.reason }), h("td", { class: "n " + cls(t.pnlUsd), text: money(t.pnlUsd, 0) }), h("td", { class: "n " + cls(t.pnlUsd), text: gbpS(t.pnlUsd * g, 0) }), h("td", { class: "n dim", text: isNum(t.r) ? t.r.toFixed(2) + "R" : "–" }));
  }
  function drawPanels(S) {
    var u = S.ui, g = S.gbp, price = lastClose(S);
    if (!u.posBox) return;
    clear(u.warnBox);
    warnings(S).forEach(function (w) { u.warnBox.appendChild(h("div", { class: "rpwarn", text: "⚠ " + w })); });
    if (S.chNote) u.warnBox.appendChild(h("div", { class: "rpwarn dim", text: S.chNote }));
    clear(u.posBox);
    if (S.pos) {
      var m = price === null ? null : Core.markUsd(S.pos, price, prof());
      u.posBox.appendChild(h("div", null, h("span", { class: "ntk", text: "OPEN " }), h("span", { text: (S.pos.side > 0 ? "LONG " : "SHORT ") + S.pos.lots + " @ " + num(S.pos.entryPrice, 2) }),
        h("span", { class: "dim", text: "  stop " + (S.pos.stop === null ? "–" : num(S.pos.stop, 2)) + "  target " + (S.pos.target === null ? "–" : num(S.pos.target, 2)) })));
      u.posBox.appendChild(h("div", { class: "mono " + cls(m), text: "mark " + money(m) + " USD  " + gbpS(m === null ? null : m * g) }));
      u.posBox.appendChild(h("button", { class: "ntf", text: "Close at bar close", onclick: function () { if (S.pos && price !== null) { closePos(S, S.cursor, price, "manual"); S.eq.push([S.cursor, S.real]); sessMsg(S, "Closed at " + num(price, 2) + ".", false); drawChannelLines(S); drawPanels(S); } } }));
    } else u.posBox.appendChild(h("div", { class: "dim", text: "No open position." }));
    var mt = stats(S);
    clear(u.statBox);
    var rows = [["REALISED", money(S.real) + " USD   " + gbpS(S.real * g)], ["TRADES", String(mt.n) + (mt.n ? "  win " + (mt.winRate * 100).toFixed(0) + "%" : "")], ["AVG R", isNum(mt.avgR) ? mt.avgR.toFixed(2) + " (n " + mt.nR + ")" : "n/a"], ["PROFIT FACTOR", isNum(mt.pf) ? mt.pf.toFixed(2) : "n/a"], ["MAX DRAWDOWN", "−" + num(mt.maxDD, 2) + " USD  £" + num(mt.maxDD * g, 2)]];
    var kv = h("table", { class: "ntkv" }); rows.forEach(function (r) { kv.appendChild(h("tr", null, h("td", { class: "ntk", text: r[0] }), h("td", { class: "mono", text: r[1] }))); });
    u.statBox.appendChild(kv); u.statBox.appendChild(spark(S.eq, 280, 44));
    clear(u.tradeBox);
    var tb = h("tbody"); S.trades.slice(-12).reverse().forEach(function (t) { tb.appendChild(tradeRow(t, g)); });
    u.tradeBox.appendChild(h("table", { class: "rptab" }, h("thead", null, h("tr", null, h("th", { text: "ENTRY" }), h("th", { text: "SIDE" }), h("th", { text: "PRICE" }), h("th", { text: "EXIT" }), h("th", { text: "USD" }), h("th", { text: "GBP" }), h("th", { text: "R" }))), tb));
    if (!S.trades.length) u.tradeBox.appendChild(h("div", { class: "dim", text: "No trades yet." }));
  }
  function exportData(S) { return { app: "trade replay practice", note: "PRACTICE on real historical candles. In-sample practice, not a test, not research output (D55).", exportedUtc: utc(Math.floor(Date.now() / 1000)), session: { id: S.id, tf: S.tf, startUtc: utc(S.startCursor), cursorUtc: utc(S.cursor), gbpPerUsd: S.gbp, costProfile: R.info.cost, swapHourUtc: R.info.swapHourUtc }, trades: S.trades.map(function (t) { return Object.assign({ entryUtc: utc(t.entryT), exitUtc: utc(t.exitT) }, t); }), open: S.pos, metrics: Core.metrics(S.trades, S.eq) }; }
  function downloadJson(name, obj) {
    var txt = JSON.stringify(obj, null, 1);
    try {
      var a = h("a", { download: name }); a.setAttribute("href", URL.createObjectURL(new Blob([txt], { type: "application/json" })));
      document.body.appendChild(a); a.click(); document.body.removeChild(a);
    } catch (e) {}
    return txt;
  }
  function journalLines(S) {
    var out = ["# PRACTICE trades from replay " + S.id + ". These are NOT real trades: do not run them against your real journal unless you want them counted there."];
    S.trades.forEach(function (t) {
      out.push("python3 -I scripts/journal.py add --symbol BTCUSD --side " + (t.side > 0 ? "long" : "short") + " --entry " + t.entryPrice.toFixed(2) + " --time " + utc(t.entryT).replace(" ", "T") + ":00Z --size " + t.lots +
        (t.stop !== null ? " --stop " + t.stop.toFixed(2) : "") + (t.target !== null ? " --target " + t.target.toFixed(2) : "") + " --thesis \"PRACTICE replay\" --tag other --no-capture");
      out.push("python3 -I scripts/journal.py close --id <the id printed above> --price " + t.exitPrice.toFixed(2) + " --time " + utc(t.exitT).replace(" ", "T") + ":00Z --reason " + (t.reason.indexOf("stop") === 0 ? "stop" : t.reason.indexOf("target") === 0 ? "target" : t.reason === "manual" ? "manual" : "other"));
    });
    return out.join("\n");
  }
  function buildSession(S) {
    var u = S.ui, host = R.view;
    clear(host);
    var bar = h("div", { class: "rpbar" });
    u.play = h("button", { class: "ntf on", text: "▶ Play", onclick: function () { play(S); } });
    var speed = h("select", { "aria-label": "Speed" });
    [1, 2, 5, 10, 20, 50].forEach(function (v) { speed.appendChild(h("option", { value: String(v), text: v + "x" })); });
    speed.addEventListener("change", function () { S.speed = parseInt(speed.value, 10); if (S.playing) { stopTimer(); S.playing = false; play(S); } });
    u.clock = h("span", { class: "mono rpclock" });
    bar.appendChild(h("span", { class: "ntk", text: "REPLAY" })); bar.appendChild(u.play);
    bar.appendChild(h("button", { class: "ntf", text: "Step 1 bar", onclick: function () { if (!S.playing) tick(S, 1); } }));
    bar.appendChild(h("span", { class: "dim", text: "speed " })); bar.appendChild(speed);
    var tfb = h("span", { class: "rptfs" });
    TF_LIST.forEach(function (t) {
      tfb.appendChild(h("button", { class: "ntf" + (S.tf === t ? " on" : ""), "data-tf": t, text: t, onclick: function () {
        if (S.busy || t === S.tf) return; var wasPlaying = S.playing; stopTimer(); S.playing = false; setPlayLabel(S); S.tf = t; S.step = TFS[t]; S.busy = true;
        var bs = tfb.querySelectorAll("button"); for (var i = 0; i < bs.length; i++) bs[i].classList.toggle("on", bs[i].getAttribute("data-tf") === t);
        reloadHistory(S).then(function () { S.busy = false; paint(S); drawPanels(S); if (wasPlaying) play(S); }).catch(function (e) { S.busy = false; sessMsg(S, "Could not switch timeframe: " + e.message, true); });
      } }));
    });
    bar.appendChild(tfb); bar.appendChild(u.clock);
    var right = h("span", { class: "ntright" });
    right.appendChild(h("button", { class: "ntf", text: "End session", onclick: function () { if (S.trades.length || S.pos) saveSession(S); teardown(); renderReplay(R.hostEl); } }));
    bar.appendChild(right); bar.appendChild(infoIcon("Practice on genuine historical Binance spot candles (not Vantage prices), revealed one bar at a time: the page only holds the bars up to the cursor plus a small fetch buffer (at most a few bars ahead, never drawn). Fills: Buy and Sell at the close of the last revealed bar; stops and targets fill intrabar on the next bars against high and low; if both are reachable in one bar the stop is assumed first; a bar that opens beyond a stop fills at the open. Costs: spread = half of the round-trip bps (config/cost_profiles_vantage_v2.json) on each fill; swap: BTC long -20% a year of the entry price (short 0), per night, triple on Friday, 0 on Saturday and Sunday, charged when held over 22:00 UTC (assumed swap time, UNVERIFIED), UNVERIFIED sign and divisor. Size in lots, 1 lot = 1 BTC; Vantage minimum 0.01 UNVERIFIED. GBP uses the rate you enter (default 0.76 GBP per USD, UNVERIFIED). Channels are computed from daily candles closed before the cursor day only. After 2026-10-01 channels are off (D54). The campaign-risk, daily-loss and Asia block are WARNINGS, never blocks. In-sample practice: not a test, not in the research ledger."));
    host.appendChild(bar);
    u.msg = h("div", { class: "rpmsg" }); host.appendChild(u.msg);
    var main = h("div", { class: "rpmain" }), rail = h("div", { class: "rprail" }), chBox = h("div", { class: "rpchartwrap" }), chartEl = h("div", { class: "rpchart" });
    u.legend = h("div", { class: "rplegend mono" });
    var tools = h("div", { class: "rptools" }, h("span", { class: "dim", text: "channels " }));
    var tier = h("select", { "aria-label": "Minimum channel tier" });
    ["WEAK", "MODERATE", "STRONG", "MAJOR"].forEach(function (t) { tier.appendChild(h("option", { value: t, text: "tier ≥ " + t })); }); tier.value = S.minTier;
    tier.addEventListener("change", function () { S.minTier = tier.value; drawChannelLines(S); });
    tools.appendChild(tier); tools.appendChild(u.legend);
    chBox.appendChild(tools); chBox.appendChild(chartEl);
    var side = h("div", { class: "rpside" });
    // ticket
    var tk = h("div", { class: "rpsec" }, h("div", { class: "ntk", text: "ORDER (at the bar close)" }));
    u.lots = h("input", { type: "text", value: String(S.lots), size: "5", "aria-label": "Lots" });
    u.stopM = h("select", { "aria-label": "Stop mode" }, h("option", { value: "price", text: "price" }), h("option", { value: "%", text: "%" })); u.stopV = h("input", { type: "text", size: "8", placeholder: "stop", "aria-label": "Stop" });
    u.tgtM = h("select", { "aria-label": "Target mode" }, h("option", { value: "price", text: "price" }), h("option", { value: "%", text: "%" })); u.tgtV = h("input", { type: "text", size: "8", placeholder: "target", "aria-label": "Target" });
    u.gbp = h("input", { type: "text", value: String(S.gbp), size: "5", "aria-label": "GBP per USD" });
    u.gbp.addEventListener("change", function () { var v = parseNum(u.gbp.value); if (v !== null && v > 0 && v < 5) { S.gbp = v; drawPanels(S); } });
    [u.lots, u.stopV, u.tgtV].forEach(function (i) { i.addEventListener("input", function () { drawPanels(S); }); });
    tk.appendChild(h("div", { class: "rprow" }, h("span", { class: "dim", text: "lots " }), u.lots, h("span", { class: "dim", text: " £/$ " }), u.gbp));
    tk.appendChild(h("div", { class: "rprow" }, h("span", { class: "dim", text: "stop " }), u.stopM, u.stopV));
    tk.appendChild(h("div", { class: "rprow" }, h("span", { class: "dim", text: "target " }), u.tgtM, u.tgtV));
    tk.appendChild(h("div", { class: "rprow" }, h("button", { class: "ntf buy", text: "BUY", onclick: function () { openPos(S, 1); } }), h("button", { class: "ntf sell", text: "SELL", onclick: function () { openPos(S, -1); } }), infoIcon("1 lot = 1 BTC; the Vantage minimum of 0.01 lot is UNVERIFIED. Stop and target as a price or as a percent of the entry. One position at a time.")));
    u.warnBox = h("div", { class: "rpwarns" }); tk.appendChild(u.warnBox);
    u.posBox = h("div", { class: "rpsec" }); u.statBox = h("div", { class: "rpsec" }); u.tradeBox = h("div", { class: "rpsec rptrades" });
    var ex = h("div", { class: "rpsec" }, h("div", { class: "rprow" },
      h("button", { class: "ntf", text: "Export JSON", onclick: function () { saveSession(S); var t = downloadJson("replay-" + S.id + ".json", exportData(S)); u.dump.value = t; u.dump.classList.remove("hidden"); } }),
      h("button", { class: "ntf", text: "Journal lines", title: "Print the scripts/journal.py command lines for the practice trades (nothing is sent anywhere)", onclick: function () { u.dump.value = journalLines(S); u.dump.classList.remove("hidden"); } })));
    u.dump = h("textarea", { class: "rpdump hidden", readonly: "readonly", rows: "6", "aria-label": "Export text" }); ex.appendChild(u.dump);
    [tk, u.posBox, u.statBox, u.tradeBox, ex].forEach(function (e) { side.appendChild(e); });
    main.appendChild(rail); main.appendChild(chBox); main.appendChild(side); host.appendChild(main);
    S.chart = mkChart(chartEl);
    if (!S.chart) { chartEl.appendChild(h("div", { class: "ntmsg bad", text: "The chart library did not load." })); return; }
    S.dm = attachDrawings(S.chart, S.id, rail);
    if (!S.dm) rail.appendChild(h("div", { class: "dim", text: "Drawing tools unavailable." }));
    drawPanels(S);
  }

  // ---------- RULE MODE (D55): one rule-based strategy run over an allowed period. In-sample practice, never a test.
  var RULE_INFO = "RULE MODE is in-sample PRACTICE on a period you can see. It is NOT a test, NOT evidence of an edge and is NOT written to the research ledger (data/ledger is never touched). Trying many variants on the same period overfits: with enough variants some will look good by luck, and the more you try the less any one result means. This page logs every run in your browser and shows how many variants you have tried on overlapping periods. A real test needs a pre-registered rule, a fixed number of trials in the ledger, costs measured from your broker and the sealed holdout process (docs/HOW_WE_TEST.md). Rule: entry as a limit at the edge of an SR channel of the chosen tier (long at the top of a support channel entirely below the previous close, short at the bottom of a resistance channel above it; at the open if the bar opens inside it), optional RSI(14) filter on a timeframe of your choice using closed bars only, optional daily close vs EMA200 side filter, Asia block 00:00 to 08:00 UTC, stop as a percent or just beyond the far channel edge, target as a percent or an R multiple, one position at a time, flat at the session end hour. Channels come from daily candles closed before each day (no look-ahead; off after 2026-10-01, D54). Costs: spread and swap as in the replay (assumed swap time 22:00 UTC, UNVERIFIED). If stop and target are both reachable in one bar the stop is assumed first.";
  function ruleVariants(t0, t1) { return (lsGet(K_RUNS) || []).filter(function (r) { return r.t0 < t1 && r.t1 > t0; }).length; }
  function ruleForm() {
    var f = {};
    f.side = h("select", { "aria-label": "Side" }, h("option", { value: "long", text: "long (support)" }), h("option", { value: "short", text: "short (resistance)" }), h("option", { value: "both", text: "both" }));
    f.tier = h("select", { "aria-label": "Minimum tier" }); ["WEAK", "MODERATE", "STRONG", "MAJOR"].forEach(function (t) { f.tier.appendChild(h("option", { value: t, text: "≥ " + t })); }); f.tier.value = "MODERATE";
    f.rsiOp = h("select", { "aria-label": "RSI condition" }, h("option", { value: "", text: "RSI off" }), h("option", { value: "<=", text: "RSI ≤" }), h("option", { value: ">=", text: "RSI ≥" }));
    f.rsiVal = h("input", { type: "text", value: "40", size: "3", "aria-label": "RSI value" });
    f.rsiTf = h("select", { "aria-label": "RSI timeframe" }); TF_LIST.forEach(function (t) { f.rsiTf.appendChild(h("option", { value: t, text: "on " + t })); }); f.rsiTf.value = "1h";
    f.ema = h("input", { type: "checkbox", "aria-label": "Daily EMA200 side filter" });
    f.asia = h("input", { type: "checkbox", "aria-label": "Block Asia hours" }); f.asia.checked = true;
    f.stopM = h("select", { "aria-label": "Stop mode" }, h("option", { value: "pct", text: "stop % of entry" }), h("option", { value: "edge", text: "stop beyond channel edge %" })); f.stopV = h("input", { type: "text", value: "1", size: "4", "aria-label": "Stop value" });
    f.tgtM = h("select", { "aria-label": "Target mode" }, h("option", { value: "pct", text: "target %" }), h("option", { value: "r", text: "target R multiple" })); f.tgtV = h("input", { type: "text", value: "1.5", size: "4", "aria-label": "Target value" });
    f.sess = h("input", { type: "checkbox", "aria-label": "Flat at session end" }); f.sess.checked = true;
    f.endH = h("input", { type: "text", value: "20", size: "3", "aria-label": "Session end hour UTC" });
    f.lots = h("input", { type: "text", value: "0.1", size: "4", "aria-label": "Lots" });
    f.el = h("div", { class: "rpform rprule" },
      h("span", { class: "ntk", text: "RULE " }), f.side, f.tier, f.rsiOp, f.rsiVal, f.rsiTf,
      h("label", { class: "rpck" }, f.ema, " EMA200 daily side"), h("label", { class: "rpck" }, f.asia, " block Asia"),
      f.stopM, f.stopV, f.tgtM, f.tgtV, h("label", { class: "rpck" }, f.sess, " flat at"), f.endH, h("span", { class: "dim", text: "h UTC  lots " }), f.lots);
    f.collect = function () {
      var p = { minTier: f.tier.value, side: f.side.value, rsiOp: f.rsiOp.value || null, rsiVal: parseNum(f.rsiVal.value), rsiTf: f.rsiTf.value, emaFilter: f.ema.checked, asiaBlock: f.asia.checked,
                stopMode: f.stopM.value, stopVal: parseNum(f.stopV.value), targetMode: f.tgtM.value, targetVal: parseNum(f.tgtV.value), sessionEnd: f.sess.checked, endHour: parseNum(f.endH.value), lots: parseNum(f.lots.value), gbpPerUsd: R.info.gbpPerUsd };
      var bad = null;
      if (p.rsiOp && p.rsiVal === null) bad = "RSI value is not a number.";
      else if (p.stopVal === null || p.stopVal <= 0 || p.stopVal > 50) bad = "Stop must be a number above 0 and at most 50.";
      else if (p.targetVal === null || p.targetVal <= 0 || p.targetVal > 100) bad = "Target must be a number above 0.";
      else if (p.sessionEnd && (p.endHour === null || p.endHour < 9 || p.endHour > 24)) bad = "Session end hour must be 9 to 24 (UTC).";
      else if (p.lots === null || p.lots <= 0 || p.lots > 100) bad = "Lots must be between 0.01 and 100.";
      return { p: p, err: bad };
    };
    return f;
  }
  function runRule(cfg, p, out, chartHost) {
    if (R.disabled) return;
    var info = R.info, step = TFS[cfg.tf], day0 = Math.floor(cfg.t0 / DAY) * DAY, days = Math.ceil((cfg.t1 - day0) / DAY);
    var bars = [], rbars = [], byDay = {}, zstep = TFS[p.rsiTf];
    clear(out);
    if (days > 60) { out.appendChild(h("div", { class: "rpmsg bad", text: "Rule mode periods are at most 60 days." })); return; }
    if ((cfg.t1 - cfg.t0) / step > 20000) { out.appendChild(h("div", { class: "rpmsg bad", text: "Too many bars (over 20000): use a longer timeframe or a shorter period." })); return; }
    var st = h("div", { class: "rpmsg", text: "Loading candles…" }); out.appendChild(st);
    var lo = cfg.t0 >= info.sealedEnd ? info.sealedEnd : info.minTs;
    loadBars(cfg.t0, cfg.t1, cfg.tf).then(function (b) {
      bars = b; if (!p.rsiOp) return [];
      st.textContent = "Loading the RSI timeframe…";
      return loadBars(Math.ceil(Math.max(lo, cfg.t0 - 150 * zstep) / zstep) * zstep, cfg.t1, p.rsiTf);
    }).then(function (rb) {
      rbars = rb;
      var ds = []; for (var d = day0; d < cfg.t1; d += DAY) ds.push(d);
      var i = 0;
      function next() {
        if (i >= ds.length) return Promise.resolve();
        st.textContent = "Channels as of each day… " + (i + 1) + "/" + ds.length;
        return api("/api/replay/channels?asof=" + ds[i]).then(function (c) {
          if (c.disabled) throw new Error("Channels are off from 2026-10-01 (D54: the lookback would reach into the sealed year), so this rule cannot run on that period.");
          byDay[ds[i]] = c; i++; return next();
        });
      }
      return next();
    }).then(function () {
      var ctx = {
        channelsAt: function (t) { var c = byDay[Math.floor(t / DAY) * DAY]; return c ? c.channels : null; },
        emaSide: function (t) { var c = byDay[Math.floor(t / DAY) * DAY]; if (!c || !c.context || !isNum(c.context.ema200)) return null; return c.context.close > c.context.ema200 ? 1 : -1; },
        rsiAt: function (t) {
          var a = 0, b = rbars.length;                                   // the closed bars of the RSI timeframe at time t: bar start + zstep <= t
          while (a < b) { var m = (a + b) >> 1; if (rbars[m][0] + zstep <= t) a = m + 1; else b = m; }
          if (a < 20) return null;
          return Core.rsi(rbars.slice(Math.max(0, a - 300), a).map(function (x) { return x[4]; }), 14);
        }
      };
      var before = ruleVariants(cfg.t0, cfg.t1), res = Core.runRule(bars, step, ctx, p, prof());
      var runs = lsGet(K_RUNS) || []; runs.push({ at: Math.floor(Date.now() / 1000), t0: cfg.t0, t1: cfg.t1, tf: cfg.tf, params: p, n: res.metrics.n, total: res.metrics.total }); lsSet(K_RUNS, runs.slice(-500));
      showRuleResult(cfg, p, res, bars, before + 1, out, chartHost);
    }).catch(function (e) { clear(out); out.appendChild(h("div", { class: "rpmsg bad", text: "Run failed: " + e.message })); });
  }
  function showRuleResult(cfg, p, res, bars, variants, out, chartHost) {
    clear(out); var m = res.metrics, g = R.info.gbpPerUsd;
    out.appendChild(h("div", { class: "rpvar", text: "Variants tried on this period: " + variants }));
    out.appendChild(h("div", { class: "dim", text: "In-sample practice on a period you can see. Not a test; not in the research ledger. More variants on the same period means more overfitting." }));
    var rows = [["TRADES", String(m.n)], ["WIN %", m.n ? (m.winRate * 100).toFixed(0) + "%" : "n/a"], ["AVG R", isNum(m.avgR) ? m.avgR.toFixed(2) + " (n " + m.nR + ")" : "n/a"], ["PROFIT FACTOR", isNum(m.pf) ? m.pf.toFixed(2) : m.n ? "no losing trade" : "n/a"],
      ["NET P&L (after costs)", money(m.total, 0) + " USD   " + gbpS(m.total * g, 0)], ["MAX DRAWDOWN", "−" + num(m.maxDD, 0) + " USD   £" + num(m.maxDD * g, 0)]];
    if (res.skipped.warm) rows.push(["SKIPPED (filter not warm)", String(res.skipped.warm)]);
    var kv = h("table", { class: "ntkv" }); rows.forEach(function (r) { kv.appendChild(h("tr", null, h("td", { class: "ntk", text: r[0] }), h("td", { class: "mono", text: r[1] }))); });
    out.appendChild(h("div", { class: "rpcols" }, h("div", null, kv, infoIcon("Net of spread and swap. R = net P&L over the planned stop distance. Max drawdown is the largest fall of realised plus open P&L from a peak, in USD."), spark(res.eq, 320, 60)), h("div", { class: "rptrades" })));
    var tb = h("tbody"); res.trades.slice(0, 40).forEach(function (t) { tb.appendChild(tradeRow(t, g)); });
    out.querySelector(".rptrades").appendChild(h("table", { class: "rptab" }, h("thead", null, h("tr", null, h("th", { text: "ENTRY" }), h("th", { text: "SIDE" }), h("th", { text: "PRICE" }), h("th", { text: "EXIT" }), h("th", { text: "USD" }), h("th", { text: "GBP" }), h("th", { text: "R" }))), tb));
    if (res.trades.length > 40) out.querySelector(".rptrades").appendChild(h("div", { class: "dim", text: "First 40 of " + res.trades.length + " trades." }));
    clear(chartHost);
    if (R.rule && R.rule.chart) { try { R.rule.chart.chart.remove(); } catch (e) {} R.rule.chart = null; }
    var ch = mkChart(chartHost); if (!ch) return;
    R.rule.chart = ch; paintBars(ch, bars);
    try {
      var mk = [], step = TFS[cfg.tf];
      res.trades.forEach(function (t) {
        mk.push({ time: t.entryT, position: t.side > 0 ? "belowBar" : "aboveBar", color: t.side > 0 ? "#22d36b" : "#ff4d4d", shape: t.side > 0 ? "arrowUp" : "arrowDown", text: "" });
        mk.push({ time: Math.floor((t.exitT - 1) / step) * step, position: "inBar", color: "#ffffff", shape: "circle", text: t.reason });
      });
      mk.sort(function (a, b) { return a.time - b.time; });
      if (window.LightweightCharts.createSeriesMarkers) window.LightweightCharts.createSeriesMarkers(ch.c, mk);
    } catch (e) {}
    ch.chart.timeScale().fitContent();
  }
  function buildRuleMode(host) {
    var rf = ruleForm(), out = h("div", { class: "rpout" }), chartHost = h("div", { class: "rpchart rpchart2" });
    var sf = setupForm(function (cfg) {
      var c = rf.collect(); if (c.err) { sf.msg.textContent = c.err; return; }
      sf.msg.textContent = "Variants tried on this period before this run: " + ruleVariants(cfg.t0, cfg.t1);
      runRule(cfg, c.p, out, chartHost);
    }, "Run rule");
    host.appendChild(h("div", { class: "rpsec" }, h("span", { class: "ntk", text: "RULE MODE " }), infoIcon(RULE_INFO), h("span", { class: "dim", text: "  in-sample practice, not a test (D55)" })));
    host.appendChild(sf.el); host.appendChild(rf.el); host.appendChild(out); host.appendChild(chartHost);
    var runs = lsGet(K_RUNS) || [];
    host.appendChild(h("div", { class: "dim", text: "Runs logged in this browser: " + runs.length + " (all periods)." }));
  }

  // ---------- entry point
  function savedList(host) {
    var all = lsGet(K_SESS) || [];
    if (!all.length) return;
    host.appendChild(h("div", { class: "ntk rpsh", text: "SAVED SESSIONS (this browser)" }));
    var tb = h("tbody");
    all.forEach(function (s) {
      var m = s.metrics || {}, dump = null;
      tb.appendChild(h("tr", null, h("td", { class: "dim", text: utc(s.created) }), h("td", { text: utc(s.t0) + " UTC" }), h("td", { text: s.tf }), h("td", { class: "n", text: String(m.n || 0) }),
        h("td", { class: "n " + cls(m.total), text: money(m.total, 0) + " USD" }),
        h("td", null, h("button", { class: "ntf", text: "Export JSON", onclick: function () { downloadJson("replay-" + s.id + ".json", s); } }),
          h("button", { class: "ntf", text: "Remove", onclick: function () { lsSet(K_SESS, (lsGet(K_SESS) || []).filter(function (x) { return x.id !== s.id; })); try { window.localStorage.removeItem(K_DRAW + s.id); } catch (e) {} renderReplay(R.hostEl); } }))));
    });
    host.appendChild(h("div", { class: "tablewrap" }, h("table", { class: "rptab" }, h("thead", null, h("tr", null, h("th", { text: "SAVED" }), h("th", { text: "START" }), h("th", { text: "TF" }), h("th", { text: "TRADES" }), h("th", { text: "P&L" }), h("th", { text: "" }))), tb)));
  }
  function renderReplay(hostEl) {
    R.hostEl = hostEl; teardown();
    if (R.rule && R.rule.chart) { try { R.rule.chart.chart.remove(); } catch (e) {} }
    R.rule = { chart: null };
    clear(hostEl);
    hostEl.appendChild(h("h1", { text: "Replay" }));
    var modes = h("div", { class: "rpmodes" }), view = h("div", { class: "rpview" });
    R.view = view;
    function setMode(m) {
      if (R.disabled) return;
      R.mode = m; clear(view);
      var bs = modes.querySelectorAll("button"); for (var i = 0; i < bs.length; i++) bs[i].classList.toggle("on", bs[i].getAttribute("data-m") === m);
      if (m === "rule") buildRuleMode(view);
      else {
        view.appendChild(h("div", { class: "rpsec" }, h("span", { class: "ntk", text: "PRACTICE " }), h("span", { class: "dim", text: "real historical candles, revealed bar by bar. Sealed year 2025-10-01 to 2026-09-30 is never used. " }),
          infoIcon("Replay uses genuine Binance spot BTCUSDT candles from 2024-10-01 to 2025-09-30 and from 2026-10-01 to now. The 12 months in between are the sealed research holdout and are refused by the server. Pick a start (sealed dates are greyed out), a session length and a timeframe, or press Random start so you cannot choose a period you remember. This is practice, not a test: nothing here is research evidence.")));
        view.appendChild(setupForm(startSession, "Start session").el);
        savedList(view);
      }
    }
    [["practice", "PRACTICE"], ["rule", "RULE MODE"]].forEach(function (m) { modes.appendChild(h("button", { class: "ntf", "data-m": m[0], text: m[1], onclick: function () { if (R.mode !== m[0] || R.sess) { teardown(); setMode(m[0]); } } })); });
    hostEl.appendChild(modes); hostEl.appendChild(view);
    api("/api/replay/info").then(function (info) {
      R.info = info; var c = info.cost; R.disabled = !costOk(c);
      if (R.disabled) { view.appendChild(h("div", { class: "ntmsg bad", text: "Replay is disabled: the cost profile (config/cost_profiles_vantage_v2.json, vantage_btcusd_v2) is missing or incomplete, and the replay will not compute P&L with zero costs." })); return; }
      setMode(R.mode);
    }).catch(function (e) { view.appendChild(h("div", { class: "ntmsg bad", text: "Could not load the replay settings (" + e.message + ")." })); });
  }
  window.TradeReplay.render = renderReplay;
  window.TradeReplay.stop = function () { if (R.sess && (R.sess.trades.length || R.sess.pos)) saveSession(R.sess); teardown(); };

})();
