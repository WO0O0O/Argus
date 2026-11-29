"use strict";
// Quant panels (Q1, D57): Monte Carlo of a trade list and a rule-based market regime. GET only, textContent only, SVG built with createElementNS.
// EVERYTHING here is descriptive and in-sample: it is labelled "In-sample, not proven" on screen. Nothing is written anywhere. All maths lives on the server (src/quant).
(function () {
  if (typeof window === "undefined" || typeof document === "undefined") return;
  var NS = "http://www.w3.org/2000/svg";
  var STATES = ["TREND_UP", "TREND_DOWN", "RANGE", "HIGH_VOL"];
  var NAMES = { TREND_UP: "Trend up", TREND_DOWN: "Trend down", RANGE: "Range", HIGH_VOL: "High volatility" };
  var DAY = 86400;
  var Q = { info: null, regSeq: 0, mcSeq: 0, timer: null, reg: { period: "y365", data: null }, mc: { source: "demo", strategy: "vwap", group: "ALL", unit: "R", method: "iid", block: 5, paths: 2000, seed: 1, balance: 1000, risk: 1, ruin: 50, sizing: "compound", paste: "", data: null } };
  window.TradeQuant = {};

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
  function sv(tag, attrs, text) { var e = document.createElementNS(NS, tag); for (var k in attrs) e.setAttribute(k, attrs[k]); if (text !== undefined) e.textContent = text; return e; }
  function clear(e) { while (e.firstChild) e.removeChild(e.firstChild); return e; }
  function isNum(x) { return typeof x === "number" && isFinite(x); }
  function two(n) { return (n < 10 ? "0" : "") + n; }
  function pc(x, d) { return isNum(x) ? (x * 100).toFixed(d === undefined ? 0 : d) + "%" : "n/a"; }
  function gbp(x) { return isNum(x) ? (x < 0 ? "-" : "") + "£" + Math.abs(Math.round(x)).toLocaleString() : "n/a"; }
  function utc(t) { var d = new Date(t * 1000); return d.getUTCFullYear() + "-" + two(d.getUTCMonth() + 1) + "-" + two(d.getUTCDate()); }
  function utcH(t) { var d = new Date(t * 1000); return utc(t) + " " + two(d.getUTCHours()) + ":00"; }
  function api(path) {
    return fetch(path, { credentials: "same-origin" }).then(function (r) {
      return r.json().catch(function () { return { error: "HTTP " + r.status }; }).then(function (j) { if (!r.ok) throw new Error(j && j.error ? j.error : "HTTP " + r.status); return j; });
    });
  }
  function niceTicks(lo, hi, n) {
    if (lo === hi) hi = lo + 1;
    var span = hi - lo, step = Math.pow(10, Math.floor(Math.log10(span / n))), err = span / n / step;
    step *= err >= 7.5 ? 10 : err >= 3.5 ? 5 : err >= 1.5 ? 2 : 1;
    var out = [], t = Math.ceil(lo / step) * step;
    for (; t <= hi + step * 1e-9; t += step) out.push(+t.toPrecision(12));
    return out;
  }
  function caption(text) { return h("p", { class: "qcap", text: text }); }
  function panel(title, cap) { return h("section", { class: "qpanel" }, h("h3", { class: "qh", text: title }), cap ? caption(cap) : null); }
  function stateName(s) { return NAMES[s] || String(s); }

  // ---------------------------------------------------------------- regime
  var PERIODS = [["y365", "Allowed year (2024-10 to 2025-09)"], ["y180", "Last 180 days before the seal"], ["y90", "Last 90 days before the seal"], ["post", "Since 2026-10-01"], ["live", "Live (recent hourly candles)"]];
  function periodQuery(p) {
    var I = Q.info || {};
    if (p === "live") return "live=1";
    if (p === "post") {
      var days = Math.floor((I.now - I.sealedEnd) / DAY);
      if (!(days >= 7)) return null;
      return "asof=" + (I.sealedEnd + Math.min(days, 365) * DAY) + "&days=" + Math.min(days, 365);
    }
    var n = p === "y365" ? 365 : p === "y180" ? 180 : 90;
    return "asof=" + I.sealedStart + "&days=" + n;
  }
  function ribbonSvg(d) {
    var W = 1000, H = 190, L = 56, R = 8, RB = 24, T = 6, PB = 28;
    var svg = sv("svg", { "class": "chart qsvg", viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "Price line over a coloured regime ribbon" });
    var t0 = d.start, t1 = d.end;
    function X(t) { return L + (Math.min(Math.max(t, t0), t1) - t0) / Math.max(1, t1 - t0) * (W - L - R); }
    var lo = Infinity, hi = -Infinity;
    d.price.forEach(function (p) { if (p[1] < lo) lo = p[1]; if (p[1] > hi) hi = p[1]; });
    if (!isFinite(lo)) return svg;
    var pad = (hi - lo) * 0.05; lo -= pad; hi += pad;
    var pb = H - RB - PB;
    function Y(v) { return T + (1 - (v - lo) / (hi - lo)) * (pb - T); }
    niceTicks(lo, hi, 4).forEach(function (t) {
      svg.appendChild(sv("line", { "class": "gl", x1: L, x2: W - R, y1: Y(t), y2: Y(t) }));
      svg.appendChild(sv("text", { x: L - 6, y: Y(t) + 3.5, "text-anchor": "end" }, Math.round(t / 1000) + "k"));
    });
    d.ribbon.forEach(function (r) {
      var x0 = X(r[0]), x1 = X(r[1]);
      svg.appendChild(sv("rect", { "class": "rg rg" + r[2], x: x0.toFixed(1), y: pb + 4, width: Math.max(0.6, x1 - x0).toFixed(1), height: RB - 6 }));
    });
    var pts = d.price.map(function (p) { return X(p[0]).toFixed(1) + "," + Y(p[1]).toFixed(1); });
    svg.appendChild(sv("polyline", { "class": "ln s0", points: pts.join(" ") }));
    var months = [], dt = new Date(t0 * 1000), y = dt.getUTCFullYear(), m = dt.getUTCMonth() + 1;
    for (var k = 0; k < 40; k++, m++) {
      if (m > 11) { m = 0; y++; }
      var tt = Date.UTC(y, m, 1) / 1000;
      if (tt > t1) break;
      if (tt >= t0) months.push(tt);
    }
    var every = Math.max(1, Math.ceil(months.length / 8));
    months.forEach(function (tt, i) { if (i % every === 0) svg.appendChild(sv("text", { x: X(tt), y: H - 8, "text-anchor": "middle" }, utc(tt).slice(0, 7))); });
    return svg;
  }
  function legendRow() {
    var row = h("div", { class: "qlegend" });
    STATES.forEach(function (s, i) { row.appendChild(h("span", { class: "qkey" }, h("span", { class: "qsw rgb" + i }), " " + stateName(s))); });
    return row;
  }
  function heatmap(tr) {
    var W = 560, H = 270, L = 150, T = 54, cw = (W - L - 10) / 4, ch = 46;
    var svg = sv("svg", { "class": "chart qsvg qheat", viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "Transition probabilities between regimes" });
    svg.appendChild(sv("text", { x: L + 2 * cw, y: 14, "text-anchor": "middle", "class": "qaxl" }, "NEXT HOUR"));
    svg.appendChild(sv("text", { x: 4, y: T + 2 * ch, "class": "qaxl", transform: "rotate(-90 10 " + (T + 2 * ch) + ")", "text-anchor": "middle" }, "NOW"));
    STATES.forEach(function (s, j) { svg.appendChild(sv("text", { x: L + j * cw + cw / 2, y: T - 10, "text-anchor": "middle", "class": "qcol" }, stateName(s).replace("High volatility", "High vol"))); });
    STATES.forEach(function (s, i) {
      svg.appendChild(sv("text", { x: L - 8, y: T + i * ch + ch / 2 + 4, "text-anchor": "end", "class": "qrow" }, stateName(s) + " (" + tr.rowTotals[i] + ")"));
      STATES.forEach(function (s2, j) {
        var p = tr.probs[i][j], cnt = tr.counts[i][j];
        var g = sv("g", {});
        g.appendChild(sv("title", {}, stateName(s) + " to " + stateName(s2) + ": " + (p * 100).toFixed(1) + "% (" + cnt + " of " + tr.rowTotals[i] + " hours)"));
        g.appendChild(sv("rect", { x: L + j * cw + 1, y: T + i * ch + 1, width: cw - 2, height: ch - 2, rx: 4, "class": "qcell", "fill-opacity": (0.06 + 0.94 * p).toFixed(3) }));
        g.appendChild(sv("text", { x: L + j * cw + cw / 2, y: T + i * ch + ch / 2 + 4, "text-anchor": "middle", "class": "qcelt" + (p > 0.5 ? " hi" : "") }, tr.rowTotals[i] ? (p * 100).toFixed(p < 0.1 ? 1 : 0) + "%" : "n/a"));
        svg.appendChild(g);
      });
    });
    return svg;
  }
  function durationBars(d) {
    var W = 560, H = 150, L = 130, R = 60, mx = 0;
    STATES.forEach(function (s) { if (isNum(d.expectedHours[s])) mx = Math.max(mx, d.expectedHours[s]); });
    var svg = sv("svg", { "class": "chart qsvg", viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "Expected stay in each regime" });
    STATES.forEach(function (s, i) {
      var v = d.expectedHours[s], y = 10 + i * 34, w = isNum(v) && mx > 0 ? v / mx * (W - L - R) : 0;
      svg.appendChild(sv("text", { x: L - 8, y: y + 17, "text-anchor": "end", "class": "qrow" }, stateName(s)));
      svg.appendChild(sv("rect", { "class": "rg rg" + i, x: L, y: y + 3, width: Math.max(1, w).toFixed(1), height: 20, rx: 3 }));
      svg.appendChild(sv("text", { x: L + w + 6, y: y + 17, "class": "qrow2" }, isNum(v) ? v.toFixed(1) + " h" : "n/a (too few)"));
    });
    return svg;
  }
  function fwdTable(d) {
    var hs = [["h1", "Next 1 h"], ["h4", "Next 4 h"], ["h24", "Next 24 h"]];
    var head1 = h("tr", null, h("th", { text: "State when the hour closed" }));
    hs.forEach(function (x) { head1.appendChild(h("th", { colspan: "4", class: "qgrp", text: x[1] })); });
    var head2 = h("tr", null, h("th", { text: "" }));
    hs.forEach(function () { ["n", "Mean", "Up", "|z|≥2"].forEach(function (c) { head2.appendChild(h("th", { class: "n", text: c })); }); });
    var tb = h("tbody");
    ["ALL"].concat(STATES).forEach(function (s) {
      var tr = h("tr", { class: s === "ALL" ? "qbase" : "" }, h("td", { text: s === "ALL" ? "All hours (base rate)" : stateName(s) }));
      hs.forEach(function (x) {
        var c = d.forward[x[0]][s];
        tr.appendChild(h("td", { class: "n", text: String(c.n) }));
        tr.appendChild(h("td", { class: "n", text: isNum(c.mean) ? (c.mean > 0 ? "+" : "") + c.mean.toFixed(2) + "%" : "n/a" }));
        tr.appendChild(h("td", { class: "n", text: pc(c.hitUp) }));
        tr.appendChild(h("td", { class: "n", text: pc(c.z2Rate, 1) }));
      });
      tb.appendChild(tr);
    });
    return h("div", { class: "tablewrap" }, h("table", { class: "qtab" }, h("thead", null, head1, head2), tb));
  }
  function drawRegime(box) {
    clear(box);
    var d = Q.reg.data;
    if (!d) { box.appendChild(h("div", { class: "note", text: "Loading…" })); return; }
    if (d.error) { box.appendChild(h("div", { class: "banner bad", text: d.error })); return; }
    var cur = d.current, sum = h("div", { class: "qfacts" });
    function fact(k, v) { sum.appendChild(h("div", { class: "qfact" }, h("div", { class: "k", text: k }), h("div", { class: "v", text: v }))); }
    fact("Hours classified", String(d.classified));
    fact("Now (last closed hour)", cur ? stateName(cur) : "n/a");
    if (isNum(d.expectedStayHours)) fact("Expected stay", "~" + Math.round(d.expectedStayHours) + " h");
    STATES.forEach(function (s) { fact("Time in " + stateName(s), pc(d.share[s], 0)); });
    box.appendChild(sum);
    box.appendChild(h("h4", { class: "qsub", text: "Regime ribbon over price" }));
    box.appendChild(h("div", { class: "relative" }, ribbonSvg(d)));
    box.appendChild(legendRow());
    box.appendChild(caption("What this shows: the price line with a coloured band underneath saying what mode the market was in each hour (green trend up, red trend down, grey range, orange high volatility). How to use it: check which colour dominates before you trust a setup; mean-reversion ideas are usually weakest in the green and red stretches and in orange."));
    var two2 = h("div", { class: "qtwo" });
    var a = h("div", null, h("h4", { class: "qsub", text: "What follows what (transition heatmap)" }), heatmap(d.transition),
      caption("What this shows: given the regime now (left), the chance of each regime next hour (across). Dark cell means likely. The big numbers on the diagonal mean regimes tend to stay put. Zero cells mean it never happened in this sample."));
    var b = h("div", null, h("h4", { class: "qsub", text: "How long each regime lasts" }), durationBars(d),
      caption("What this shows: the average number of hours a regime lasts once it starts (1 divided by the chance of leaving). How to use it: if a trend usually lasts about 5 hours, do not plan a 24-hour hold on the hope that it keeps going. Long-run time shares: " + STATES.map(function (s) { return stateName(s) + " " + (isNum(d.stationary[s]) ? pc(d.stationary[s], 0) : "n/a (too few)"); }).join(", ") + ". n/a (too few) means that regime never had an observed next hour in this sample, so no duration or long-run share can be given."));
    two2.appendChild(a); two2.appendChild(b); box.appendChild(two2);
    box.appendChild(h("h4", { class: "qsub", text: "What happened next, by regime" }));
    box.appendChild(fwdTable(d));
    box.appendChild(caption("What this shows: the move after the close of each hour, grouped by the regime of that hour, against all hours. Mean is the average log return, Up the share of positive moves, |z|≥2 the share of unusually large moves (two standard deviations of all hours). How to use it: it is context, not a signal. Differences of a point or two are noise; the 4 h and 24 h rows overlap, so they have far fewer independent samples than n suggests."));
  }
  function loadRegime() {
    var seq = ++Q.regSeq, box = Q.regBox, qs = periodQuery(Q.reg.period);
    if (!qs) { Q.reg.data = { error: "Not enough days since 2026-10-01 yet (needs at least 7)." }; drawRegime(box); return; }
    Q.reg.data = null; drawRegime(box);
    api("/api/quant/regime?" + qs).then(function (d) { if (seq !== Q.regSeq) return; Q.reg.data = d; drawRegime(box); })
      .catch(function (e) { if (seq !== Q.regSeq) return; Q.reg.data = { error: "Could not load the regimes: " + e.message }; drawRegime(box); });
  }

  // ---------------------------------------------------------------- Monte Carlo
  function histSvg(hist, opts) {
    var W = 520, H = 200, L = 40, R = 10, T = 14, B = 34, c = hist.counts, mx = Math.max.apply(null, c) || 1, e = hist.edges, x0 = e[0], x1 = e[e.length - 1];
    var svg = sv("svg", { "class": "chart qsvg", viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": opts.label });
    function X(v) { return L + (v - x0) / Math.max(1e-12, x1 - x0) * (W - L - R); }
    c.forEach(function (n, i) {
      var y = T + (1 - n / mx) * (H - T - B), bar = sv("rect", { "class": "qbar" + (opts.negCls && e[i + 1] <= 0 ? " neg" : ""), x: (X(e[i]) + 0.5).toFixed(1), y: y.toFixed(1), width: Math.max(1, X(e[i + 1]) - X(e[i]) - 1).toFixed(1), height: Math.max(0, H - B - y).toFixed(1) });
      bar.appendChild(sv("title", {}, opts.fmt(e[i]) + " to " + opts.fmt(e[i + 1]) + ": " + n + " of " + hist.total + " paths"));
      svg.appendChild(bar);
    });
    svg.appendChild(sv("line", { "class": "axis", x1: L, x2: W - R, y1: H - B, y2: H - B }));
    niceTicks(x0, x1, 5).forEach(function (t) { svg.appendChild(sv("text", { x: X(t), y: H - B + 14, "text-anchor": "middle" }, opts.fmt(t))); });
    (opts.marks || []).forEach(function (m, i) {
      if (m.v < x0 || m.v > x1) return;
      svg.appendChild(sv("line", { "class": "qmark " + (m.cls || ""), x1: X(m.v), x2: X(m.v), y1: T - 4, y2: H - B }));
      svg.appendChild(sv("text", { x: X(m.v) + (m.v > (x0 + x1) / 2 ? -4 : 4), y: T + 6 + (i % 3) * 11, "text-anchor": m.v > (x0 + x1) / 2 ? "end" : "start", "class": "qmt " + (m.cls || "") }, m.label));
    });
    return svg;
  }
  function fanSvg(d) {
    var W = 1000, H = 280, L = 62, R = 10, T = 10, B = 28, b = d.bands, n = b.idx.length, lo = Infinity, hi = -Infinity, k;
    for (k = 0; k < n; k++) { lo = Math.min(lo, b.p5[k]); hi = Math.max(hi, b.p95[k]); }
    lo = Math.min(lo, d.ruinLevel, d.startBalance); hi = Math.max(hi, d.startBalance);
    var pad = (hi - lo) * 0.05; lo -= pad; hi += pad;
    var mx = b.idx[n - 1] || 1;
    function X(i) { return L + i / mx * (W - L - R); }
    function Y(v) { return T + (1 - (v - lo) / (hi - lo)) * (H - T - B); }
    var svg = sv("svg", { "class": "chart qsvg", viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "Equity fan chart" });
    niceTicks(lo, hi, 5).forEach(function (t) { svg.appendChild(sv("line", { "class": "gl", x1: L, x2: W - R, y1: Y(t), y2: Y(t) })); svg.appendChild(sv("text", { x: L - 6, y: Y(t) + 3.5, "text-anchor": "end" }, gbp(t))); });
    niceTicks(0, mx, 6).forEach(function (t) { svg.appendChild(sv("text", { x: X(t), y: H - 8, "text-anchor": "middle" }, String(Math.round(t)))); });
    svg.appendChild(sv("text", { x: L - 6, y: H - 8, "text-anchor": "end", "class": "qaxl" }, "trades"));
    function band(a, z, cls) {
      var up = [], dn = [];
      for (var i = 0; i < n; i++) { up.push(X(b.idx[i]).toFixed(1) + "," + Y(b[a][i]).toFixed(1)); dn.unshift(X(b.idx[i]).toFixed(1) + "," + Y(b[z][i]).toFixed(1)); }
      svg.appendChild(sv("polygon", { "class": cls, points: up.concat(dn).join(" ") }));
    }
    band("p95", "p5", "qb90"); band("p75", "p25", "qb50");
    svg.appendChild(sv("line", { "class": "qstart", x1: L, x2: W - R, y1: Y(d.startBalance), y2: Y(d.startBalance) }));
    svg.appendChild(sv("line", { "class": "qruin", x1: L, x2: W - R, y1: Y(d.ruinLevel), y2: Y(d.ruinLevel) }));
    svg.appendChild(sv("text", { x: L + 4, y: Y(d.ruinLevel) - 4, "class": "qmt bad" }, "ruin line " + gbp(d.ruinLevel)));
    var pts = []; for (k = 0; k < n; k++) pts.push(X(b.idx[k]).toFixed(1) + "," + Y(b.p50[k]).toFixed(1));
    svg.appendChild(sv("polyline", { "class": "ln s0", points: pts.join(" ") }));
    return svg;
  }
  function pasteParse(text) {
    var toks = String(text).split(/[\s,;]+/).filter(function (x) { return x.length; });
    if (toks.length < 2) return { error: "Paste at least 2 numbers." };
    if (toks.length > 1000) return { error: "At most 1000 numbers (you pasted " + toks.length + ")." };
    for (var i = 0; i < toks.length; i++) if (!/^-?[0-9]{1,6}(\.[0-9]{1,4})?$/.test(toks[i])) return { error: "'" + toks[i].slice(0, 20) + "' is not a plain number (use like 1.5 or -1; at most 4 decimals)." };
    return { vals: toks };
  }
  function mcQuery() {
    var m = Q.mc, p = ["source=" + m.source, "method=" + m.method, "block=" + (m.method === "block" ? m.block : 1), "sizing=" + m.sizing, "paths=" + m.paths, "seed=" + m.seed, "balance=" + m.balance, "risk=" + m.risk, "ruin=" + m.ruin];
    if (m.source === "paste") {
      var r = pasteParse(m.paste);
      if (r.error) return { error: r.error };
      p.push("unit=" + m.unit, "values=" + r.vals.join(","));
    } else {
      p.push("group=" + m.group);
      if (m.source === "grid") p.push("strategy=" + m.strategy);
      var I = Q.info || {};
      p.push("asof=" + I.sealedStart, "days=365");
    }
    return { qs: p.join("&") };
  }
  function drawMc() {
    var box = clear(Q.mcOut), d = Q.mc.data;
    if (!d) { box.appendChild(h("div", { class: "note", text: "Loading…" })); return; }
    if (d.error) { box.appendChild(h("div", { class: "banner bad", text: d.error })); return; }
    var ruinPct = d.ruin.probability;
    var big = h("div", { class: "qruinbox" + (ruinPct >= 0.2 ? " bad" : ruinPct >= 0.05 ? " warn" : " ok") },
      h("div", { class: "k", text: "Chance of hitting the ruin line" }), h("div", { class: "qbig", text: pc(ruinPct, 1) }),
      h("div", { class: "s", text: "±" + (d.ruin.stdErr * 196).toFixed(1) + " points (95% sampling noise) · ruin = balance at or below " + gbp(d.ruin.level) + " (" + d.ruinPct + "% loss of the start)" }));
    var facts = h("div", { class: "qfacts" });
    function fact(k, v) { facts.appendChild(h("div", { class: "qfact" }, h("div", { class: "k", text: k }), h("div", { class: "v", text: v }))); }
    var s = d.sample, u = d.unit === "R" ? "R" : "£";
    fact("Trades in sample", String(s.n));
    fact("Win rate", pc(s.winRate, 0));
    fact("Average per trade", (s.mean >= 0 ? "+" : "") + s.mean.toFixed(2) + u);
    fact("Median max drawdown", gbp(d.maxDrawdown.percentiles.p50));
    fact("Bad case drawdown (95th)", gbp(d.maxDrawdown.percentiles.p95));
    fact("Median final result", (d.finalReturn.percentiles.p50 >= 0 ? "+" : "") + d.finalReturn.percentiles.p50.toFixed(0) + "%");
    fact("Chance of ending in profit", pc(d.finalReturn.probProfit, 0));
    fact("Longest losing streak (median / 95th)", d.losingStreak.percentiles.p50.toFixed(0) + " / " + d.losingStreak.percentiles.p95.toFixed(0));
    var warn = h("div", { class: "qwarns" });
    (d.warnings || []).forEach(function (w) { warn.appendChild(h("div", { class: "banner", text: w })); });
    box.appendChild(h("div", { class: "qtop" }, big, facts));
    box.appendChild(warn);
    box.appendChild(h("h4", { class: "qsub", text: "Fan chart: where the account could go (" + d.nPaths + " paths of " + d.horizon + " trades, " + (d.method === "iid" ? "random draws" : "blocks of " + d.block) + (d.sizing === "compound" ? ", risk on the current balance" : d.sizing === "fixed" ? ", fixed risk" : "") + ")" }));
    box.appendChild(h("div", { class: "relative" }, fanSvg(d)));
    box.appendChild(h("div", { class: "qlegend" }, h("span", { class: "qkey" }, h("span", { class: "qsw s0l" }), " median"), h("span", { class: "qkey" }, h("span", { class: "qsw b50" }), " middle half of outcomes (25 to 75%)"), h("span", { class: "qkey" }, h("span", { class: "qsw b90" }), " 90% of outcomes (5 to 95%)"), h("span", { class: "qkey" }, h("span", { class: "qsw qrl" }), " ruin line")));
    box.appendChild(caption("What this shows: thousands of re-orderings of the SAME trades. The line is the middle outcome; the shaded bands are how far the account could plausibly stray. How to use it: look at how low the lower band goes and whether it touches the red ruin line. Wide bands mean luck matters a lot at this size. An account cannot go below £0: a path that reaches £0 stays there and counts as ruined. This cannot fix a biased trade list; it only shows the spread of outcomes the list allows."));
    var two2 = h("div", { class: "qtwo" });
    var dd = d.maxDrawdown, dh = dd.hist; dh.total = d.nPaths;
    var marks = [{ v: dd.percentiles.p50, label: "median " + gbp(dd.percentiles.p50) }, { v: dd.percentiles.p95, label: "95th " + gbp(dd.percentiles.p95), cls: "bad" }];
    var ruinDD = d.startBalance - d.ruinLevel;
    if (ruinDD > 0) marks.push({ v: ruinDD, label: "ruin " + gbp(ruinDD), cls: "bad" });
    two2.appendChild(h("div", null, h("h4", { class: "qsub", text: "Worst drop from a peak (max drawdown)" }), histSvg(dh, { label: "Max drawdown histogram", fmt: gbp, marks: marks }),
      caption("What this shows: for each simulated path, the biggest fall from a high point to a later low, in £. How to use it: compare the 95th percentile with the loss you could stomach. Bars to the right of the red ruin line are paths that lost the lot you set.")));
    var fr = d.finalReturn, fh = fr.hist; fh.total = d.nPaths;
    two2.appendChild(h("div", null, h("h4", { class: "qsub", text: "Where paths end (final return)" }), histSvg(fh, { label: "Final return histogram", fmt: function (v) { return Math.round(v) + "%"; }, negCls: true, marks: [{ v: fr.percentiles.p50, label: "median " + Math.round(fr.percentiles.p50) + "%" }] }),
      caption("What this shows: the final result of each path as a percent of the starting balance. Red bars are losses. How to use it: a sample with a small edge shows a big overlap with zero; do not read the median alone.")));
    box.appendChild(two2);
    var ls = d.losingStreak, lh = { edges: [], counts: ls.counts.slice(0), total: d.nPaths };
    for (var i = 0; i <= ls.counts.length; i++) lh.edges.push(i);
    box.appendChild(h("h4", { class: "qsub", text: "Longest losing streak in a path" }));
    box.appendChild(h("div", { class: "qhalf" }, histSvg(lh, { label: "Longest losing streak histogram", fmt: function (v) { return String(Math.round(v)); }, marks: [{ v: ls.percentiles.p50, label: "median " + ls.percentiles.p50.toFixed(0) }, { v: ls.percentiles.p95, label: "95th " + ls.percentiles.p95.toFixed(0), cls: "bad" }] })));
    box.appendChild(caption("What this shows: how many losing trades in a row show up at least once in a path. How to use it: plan for the 95th-percentile streak. Losing that many in a row at your risk per trade should not break your daily limit or your nerve."));
    if (d.byRegime) {
      box.appendChild(h("h4", { class: "qsub", text: (d.strategyName || "Demo") + " trades by the regime at entry" }));
      var tb = h("tbody");
      ["ALL"].concat(STATES).concat(["UNKNOWN"]).forEach(function (g) {
        var c = d.byRegime[g];
        if (!c || (g === "UNKNOWN" && !c.n)) return;
        tb.appendChild(h("tr", { class: g === d.group ? "qsel" : "" }, h("td", { text: g === "ALL" ? "All trades" : stateName(g) }), h("td", { class: "n", text: String(c.n) }), h("td", { class: "n", text: pc(c.winRate, 0) }),
          h("td", { class: "n " + (isNum(c.meanR) ? (c.meanR > 0 ? "good" : "badc") : ""), text: isNum(c.meanR) ? (c.meanR > 0 ? "+" : "") + c.meanR.toFixed(3) + "R" : "n/a" }), h("td", { class: "n", text: isNum(c.sumR) ? c.sumR.toFixed(1) + "R" : "n/a" }), h("td", { class: "n", text: isNum(c.profitFactor) ? c.profitFactor.toFixed(2) : "n/a" })));
      });
      box.appendChild(h("div", { class: "tablewrap" }, h("table", { class: "qtab" }, h("thead", null, h("tr", null, h("th", { text: "Regime at entry" }), h("th", { class: "n", text: "Trades" }), h("th", { class: "n", text: "Win rate" }), h("th", { class: "n", text: "Avg R" }), h("th", { class: "n", text: "Total R" }), h("th", { class: "n", text: "Profit factor" }))), tb)));
      box.appendChild(caption("What this shows: the same demo rule split by what the market was doing when each trade started (last closed hour). " + d.demoNote + " How to use it: this is how you would ask 'does my setup only work in one mode?'. Pick a regime in the Trades menu above to run the Monte Carlo on just those trades. With a few hundred trades and " + (d.costNote || ("costs of " + d.demoCostBps + " bps assumed (UNVERIFIED)")) + ", differences between rows are weak evidence."));
    }
    box.appendChild(h("div", { class: "note faint", text: d.note + " Seed " + d.seed + ": the same inputs always give the same picture; change the seed to see how noisy the tails are." }));
  }
  function loadMc() {
    var seq = ++Q.mcSeq, q = mcQuery();
    if (q.error) { Q.mc.data = { error: q.error }; drawMc(); return; }
    Q.mc.data = null; drawMc();
    api("/api/quant/montecarlo?" + q.qs).then(function (d) { if (seq !== Q.mcSeq) return; Q.mc.data = d; drawMc(); })
      .catch(function (e) { if (seq !== Q.mcSeq) return; Q.mc.data = { error: "Could not run the Monte Carlo: " + e.message }; drawMc(); });
  }
  function later() { if (Q.timer) clearTimeout(Q.timer); Q.timer = setTimeout(loadMc, 350); }
  function slider(label, key, min, max, step, fmt, hint) {
    var out = h("span", { class: "qval", text: fmt(Q.mc[key]) });
    var inp = h("input", { type: "range", min: String(min), max: String(max), step: String(step), value: String(Q.mc[key]), "aria-label": label, oninput: function (e) { Q.mc[key] = parseFloat(e.target.value); out.textContent = fmt(Q.mc[key]); later(); } });
    return h("label", { class: "qctl", title: hint || "" }, h("span", { class: "k", text: label }), inp, out);
  }
  function select(label, key, opts, after) {
    var s = h("select", { "aria-label": label, onchange: function (e) { var v = e.target.value; Q.mc[key] = typeof Q.mc[key] === "number" ? parseInt(v, 10) : v; if (after) after(); loadMc(); } });
    opts.forEach(function (o) { var op = h("option", { value: String(o[0]), text: o[1] }); if (String(Q.mc[key]) === String(o[0])) op.selected = true; s.appendChild(op); });
    return h("label", { class: "qctl" }, h("span", { class: "k", text: label }), s);
  }
  function mcControls() {
    var ctl = h("div", { class: "qctls" }), m = Q.mc;
    function build() {
      clear(ctl);
      ctl.appendChild(select("Trades from", "source", [["demo", "Demo rule (built-in)"], ["momentum", "Momentum timing rule (Q3)"], ["grid", "Strategy grid row (Q3)"], ["paste", "Paste your own"]], build));
      if (m.source === "grid") ctl.appendChild(select("Strategy", "strategy", [["demo", "Demo fade"], ["momentum", "Momentum timing"], ["vwap", "VWAP reversion"], ["breakout", "Opening-range breakout"]]));
      if (m.source !== "paste") ctl.appendChild(select("Which trades", "group", [["ALL", "All regimes"], ["TREND_UP", "Trend up only"], ["TREND_DOWN", "Trend down only"], ["RANGE", "Range only"], ["HIGH_VOL", "High volatility only"]]));
      else ctl.appendChild(select("Unit", "unit", [["R", "R-multiples"], ["GBP", "£ profit and loss"]]));
      ctl.appendChild(select("Method", "method", [["iid", "Random draws (iid)"], ["block", "Blocks (keeps streaks)"]], build));
      if (m.method === "block") ctl.appendChild(slider("Block size", "block", 2, 50, 1, function (v) { return v + " trades"; }, "How many trades in a row are kept together. Larger blocks keep more of the clustering in your results."));
      ctl.appendChild(slider("Start balance", "balance", 500, 20000, 100, gbp, "Your account at the start."));
      if (m.source === "demo" || m.unit === "R") {
        ctl.appendChild(select("Sizing", "sizing", [["compound", "Risk % of current balance"], ["fixed", "Risk % of start balance (fixed £)"]]));
        ctl.appendChild(slider("Risk per trade", "risk", 0.25, 10, 0.25, function (v) { return v + "%"; }, "Each trade risks this percent (1R). With compounding the amount follows the current balance; with fixed sizing it stays the same pounds."));
      }
      ctl.appendChild(slider("Ruin line", "ruin", 10, 100, 5, function (v) { return v + "% loss"; }, "You count as ruined if the balance falls to the start balance minus this percent."));
      ctl.appendChild(select("Paths", "paths", [[1000, "1,000"], [2000, "2,000"], [5000, "5,000"], [10000, "10,000"]]));
      ctl.appendChild(h("label", { class: "qctl" }, h("span", { class: "k", text: "Seed" }), h("input", { type: "number", min: "0", max: "999999", step: "1", value: String(m.seed), "aria-label": "Random seed", onchange: function (e) { var v = parseInt(e.target.value, 10); if (isFinite(v) && v >= 0 && v <= 999999) { m.seed = v; loadMc(); } } })));
    }
    build();
    return ctl;
  }
  function pasteBox() {
    var ta = h("textarea", { class: "qpaste", rows: "4", placeholder: "Paste trade results, separated by commas or new lines, for example: 1.5, -1, -1, 2.2, -1, 0.8", "aria-label": "Trade results to simulate", oninput: function (e) { Q.mc.paste = e.target.value; } });
    ta.value = Q.mc.paste;
    var btn = h("button", { class: "primary", text: "Run on pasted trades", onclick: function () { Q.mc.source = "paste"; Q.mc.unit = Q.mc.unit || "R"; Q.mcCtl.replaceWith(Q.mcCtl = mcControls()); loadMc(); } });
    return h("div", { class: "qpastewrap" }, h("div", { class: "k", text: "Your own trades (up to 1000 numbers; in R-multiples or in £, set the unit above)" }), ta, btn,
      h("span", { class: "note", text: " Sent to this local server as one GET parameter; numbers only." }));
  }

  // ================================================================ Q2 (D58): session clock, size helper, volume profile, confluence study
  function prefGet(k) { try { return window.localStorage.getItem("trade.pref." + k); } catch (e) { return null; } }
  function prefSet(k, v) { try { window.localStorage.setItem("trade.pref." + k, String(v)); } catch (e) {} }
  function ordinal(n) { var r = Math.round(n), s = r % 100; var t = (s >= 11 && s <= 13) ? "th" : ({ 1: "st", 2: "nd", 3: "rd" }[r % 10] || "th"); return r + t; }
  function fnum(x, d) { return isNum(x) ? x.toLocaleString("en-GB", { minimumFractionDigits: d, maximumFractionDigits: d }) : "n/a"; }

  // ---- the clock. Bars per UTC slot. Metrics are volatility and volume ONLY, never the direction of an hour (hour-of-day returns do not persist: Baur et al. 2019).
  var METRICS = { tr: ["medTrPct", "Median range per bar (%)", function (v) { return v.toFixed(2) + "%"; }], vol: ["medVol", "Median volume (BTC per bar)", function (v) { return Math.round(v).toLocaleString(); }],
                  z2: ["z2Rate", "Share of bars with a big move (|z| at least 2)", function (v) { return (v * 100).toFixed(1) + "%"; }], share: ["share", "Share of the day's range made in that bar", function (v) { return (v * 100).toFixed(1) + "%"; }] };
  function hm(h, m) { return two(h) + ":" + two(m); }
  function clockSvg(d, o) {
    o = o || {};
    var compact = !!o.compact, metric = METRICS[o.metric || "tr"], key = metric[0], group = o.group || "weekday", both = group === "both";
    var W = compact ? 320 : 1000, H = compact ? 96 : 330, L = compact ? 6 : 54, R = compact ? 6 : 10, T = compact ? 14 : 34, B = compact ? 16 : 36;
    var svg = sv("svg", { "class": "chart qsvg" + (compact ? " qclock-mini" : ""), viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "Volatility by UTC time of day" });
    var slots = d.slots, n = slots.length, bw = (W - L - R) / n, mx = 0, i, g;
    var groups = both ? ["weekday", "weekend"] : [group];
    slots.forEach(function (s) { groups.forEach(function (g2) { var v = s[g2][key]; if (isNum(v) && v > mx) mx = v; }); });
    if (mx <= 0) mx = 1;
    var top = mx * 1.08;
    function X(hour, minute) { return L + ((hour * 60 + (minute || 0)) / 1440) * (W - L - R); }
    function Y(v) { return T + (1 - v / top) * (H - T - B); }
    var mk = d.marks || {};
    var asia = mk.asia || [0, 8];
    svg.appendChild(sv("rect", { "class": "qasia", x: X(asia[0], 0), y: T - (compact ? 10 : 22), width: X(asia[1], 0) - X(asia[0], 0), height: H - B - T + (compact ? 10 : 22) }));
    svg.appendChild(sv("text", { x: X(asia[0], 0) + 4, y: T - (compact ? 3 : 11), "class": "qmt faint" }, compact ? "ASIA" : "ASIA 00:00-08:00 (no trading)"));
    if (!compact) niceTicks(0, top, 4).forEach(function (t) {
      svg.appendChild(sv("line", { "class": "gl", x1: L, x2: W - R, y1: Y(t), y2: Y(t) }));
      svg.appendChild(sv("text", { x: L - 6, y: Y(t) + 3.5, "text-anchor": "end" }, metric[2](t)));
    });
    var nowD = new Date(), nowSlot = Math.floor((nowD.getUTCHours() * 60 + nowD.getUTCMinutes()) / d.slotMinutes);
    slots.forEach(function (s, idx) {
      var x0 = L + idx * bw;
      if (idx === nowSlot) svg.appendChild(sv("rect", { "class": "qnow", x: x0, y: T - (compact ? 10 : 20), width: bw, height: H - B - T + (compact ? 10 : 20) }));
      groups.forEach(function (g2, gi) {
        var v = s[g2][key];
        if (!isNum(v)) return;
        var wdt = both ? bw * 0.42 : bw * 0.72, bx = both ? x0 + bw * 0.06 + gi * bw * 0.46 : x0 + bw * 0.14;
        var r = sv("rect", { "class": "qbar" + (g2 === "weekend" ? " qwe" : "") + (idx === nowSlot ? " qhot" : ""), x: bx.toFixed(1), y: Y(v).toFixed(1), width: Math.max(0.8, wdt - (d.slotMinutes === 15 ? 0.3 : 1)).toFixed(1), height: Math.max(0, H - B - Y(v)).toFixed(1) });
        r.appendChild(sv("title", {}, hm(s.hour, s.minute) + " UTC, " + (g2 === "all" ? "all days" : g2) + ": " + metric[2](v) + " (" + s[g2].n + " bars)"));
        svg.appendChild(r);
      });
    });
    svg.appendChild(sv("line", { "class": "axis", x1: L, x2: W - R, y1: H - B, y2: H - B }));
    for (i = 0; i <= 24; i += (compact ? 6 : 2)) svg.appendChild(sv("text", { x: X(i, 0), y: H - (compact ? 4 : 16), "text-anchor": i === 0 ? "start" : i === 24 ? "end" : "middle" }, two(i % 24) + (compact ? "" : "h")));
    function vline(x, cls, label, row) {
      svg.appendChild(sv("line", { "class": "qmk " + cls, x1: x, x2: x, y1: T - (compact ? 6 : 12), y2: H - B }));
      if (label && !compact) svg.appendChild(sv("text", { x: x + 3, y: T + 2 + row * 11, "class": "qmt " + cls }, label));
    }
    (mk.funding || [0, 8, 16]).forEach(function (f) { vline(X(f, 0), "fund", f === 16 ? "" : "funding", 0); });
    var uo = (mk.usOpen || "14:30").split(":"), uo2 = (mk.usOpenOther || "13:30").split(":");
    vline(X(+uo2[0], +uo2[1]), "usx", "", 1);
    vline(X(+uo[0], +uo[1]), "us", "US open " + (mk.usOpen || "14:30") + " (today's, " + (mk.usDst ? "US summer time" : "US winter time") + ")", 1);
    var lf = (mk.londonFix || "16:00").split(":"), lf2 = (mk.londonFixOther || "15:00").split(":");
    vline(X(+lf2[0], +lf2[1]), "ldnx", "", 2);
    vline(X(+lf[0], +lf[1]), "ldn", "London fix " + (mk.londonFix || "16:00") + (lf[0] === "16" ? " + funding" : ""), 2);
    if (!compact) svg.appendChild(sv("text", { x: (L + W - R) / 2, y: H - 2, "text-anchor": "middle", "class": "qaxl" }, "UTC HOUR OF DAY" + (d.slotMinutes === 15 ? " (15-minute bars)" : "")));
    return svg;
  }
  function clockFacts(d, group) {
    var f = h("div", { class: "qfacts" });
    function fact(k, v) { f.appendChild(h("div", { class: "qfact" }, h("div", { class: "k", text: k }), h("div", { class: "v", text: v }))); }
    var rank = d.slots.filter(function (s) { return isNum(s[group === "all" || group === "both" ? "weekday" : group].medTrPct); })
      .sort(function (a, b) { var g = group === "all" || group === "both" ? "weekday" : group; return b[g].medTrPct - a[g].medTrPct; });
    var g0 = group === "all" || group === "both" ? "weekday" : group;
    fact("Busiest (" + g0 + ")", rank.slice(0, 3).map(function (s) { return hm(s.hour, s.minute); }).join(", ") + " UTC");
    var calm = rank.slice(-3).reverse();
    fact("Quietest (" + g0 + ")", calm.map(function (s) { return hm(s.hour, s.minute); }).join(", ") + " UTC");
    if (rank.length) fact("Busiest vs quietest", (rank[0][g0].medTrPct / rank[rank.length - 1][g0].medTrPct).toFixed(1) + " times");
    fact("Days of data", String(d.completeDays) + " complete days");
    return f;
  }
  var CK = { period: "y365", metric: "tr", group: "both", slot: 60, data: null, seq: 0 };
  function clockQuery() {
    var I = Q.info || {};
    var n = CK.period === "y365" ? 365 : CK.period === "y180" ? 180 : 90;
    return "asof=" + I.sealedStart + "&days=" + n + "&slot=" + CK.slot;
  }
  function drawClock() {
    var box = clear(CK.box), d = CK.data;
    if (!d) { box.appendChild(h("div", { class: "note", text: "Loading…" })); return; }
    if (d.error) { box.appendChild(h("div", { class: "banner bad", text: d.error })); return; }
    box.appendChild(clockFacts(d, CK.group));
    box.appendChild(h("div", { class: "relative" }, clockSvg(d, { metric: CK.metric, group: CK.group })));
    var lg = h("div", { class: "qlegend" });
    if (CK.group === "both" || CK.group === "weekday" || CK.group === "all") lg.appendChild(h("span", { class: "qkey" }, h("span", { class: "qsw s0b" }), CK.group === "all" ? " all days" : " weekdays (Mon-Fri)"));
    if (CK.group === "both" || CK.group === "weekend") lg.appendChild(h("span", { class: "qkey" }, h("span", { class: "qsw wkb" }), " weekends (Sat-Sun)"));
    lg.appendChild(h("span", { class: "qkey" }, h("span", { class: "qsw asb" }), " Asia 00:00-08:00 UTC, no trading"));
    lg.appendChild(h("span", { class: "qkey" }, h("span", { class: "qsw nowb" }), " now (UTC)"));
    lg.appendChild(h("span", { class: "qkey" }, h("span", { class: "qsw usb" }), " US open (solid: today's, faint: the other half of the year)"));
    box.appendChild(lg);
    box.appendChild(caption("What this shows: for every hour of the UTC day, how big the typical price swing is (median high-to-low range of the bar, as a percent of price), how much trades, how often a bar makes a big move, and what share of a whole day's range happens in that hour. Dashed lines: funding times 00, 08 and 16 UTC; the US cash open (13:30 UTC in US summer time, 14:30 in winter); the London 4 pm fix (set at 16:00 London time: 16:00 UTC in winter, 15:00 UTC in British Summer Time; today's mark is solid, the other half of the year faint). "
      + "How to use it: it tells you when moves are normal and when they are not, so you can size stops and expectations by the hour (a stop that is fine at 14:30 UTC may be far too tight or too wide at 09:00). It does NOT say which way an hour tends to move: hour-of-day returns have not persisted in published studies (Baur et al. 2019), so this clock shows size and activity, never direction. Weekends are much quieter, so the two are drawn apart. Data: " + utc(d.start) + " to " + utc(d.end - 1) + ", Binance spot, in-sample, not proven."));
  }
  function loadClock() {
    var seq = ++CK.seq;
    CK.data = null; drawClock();
    api("/api/quant/clock?" + clockQuery()).then(function (d) { if (seq !== CK.seq) return; CK.data = d; drawClock(); })
      .catch(function (e) { if (seq !== CK.seq) return; CK.data = { error: "Could not load the clock: " + e.message }; drawClock(); });
  }
  function clockPanel() {
    var p = panel("Session volatility clock", "When is the market busy? Volatility and volume by UTC hour of the day, weekdays against weekends, with the Asia no-trade span, the US open, the London fix and the funding times marked. Thresholds and definitions are fixed in config/quant_q2.json (decision D58).");
    CK.box = h("div");
    function sel(label, opts, cur, on) {
      var s = h("select", { "aria-label": label, onchange: function (e) { on(e.target.value); } });
      opts.forEach(function (o) { var op = h("option", { value: String(o[0]), text: o[1] }); if (String(o[0]) === String(cur)) op.selected = true; s.appendChild(op); });
      return h("label", { class: "qctl" }, h("span", { class: "k", text: label }), s);
    }
    p.appendChild(h("div", { class: "qctls" },
      sel("Measure", [["tr", "Typical swing (median range %)"], ["vol", "Volume (median BTC)"], ["z2", "Big-move rate (|z| at least 2)"], ["share", "Share of the day's range"]], CK.metric, function (v) { CK.metric = v; drawClock(); }),
      sel("Days", [["both", "Weekdays and weekends"], ["weekday", "Weekdays only"], ["weekend", "Weekends only"], ["all", "All days together"]], CK.group, function (v) { CK.group = v; drawClock(); }),
      sel("Bar size", [[60, "1 hour"], [15, "15 minutes"]], CK.slot, function (v) { CK.slot = parseInt(v, 10); loadClock(); }),
      sel("Period", [["y365", "Allowed year (2024-10 to 2025-09)"], ["y180", "Last 180 days before the seal"], ["y90", "Last 90 days before the seal"]], CK.period, function (v) { CK.period = v; loadClock(); })));
    p.appendChild(CK.box);
    return p;
  }

  // ---- the size helper (a calculator; it never touches src/risk and places no order)
  function sizeState() {
    var s = { balance: 1000, risk: 1, tf: "1h", mode: "atr", mult: 1.5, points: 500 };
    try { var j = JSON.parse(prefGet("size") || "null"); if (j && typeof j === "object") ["balance", "risk", "mult", "points"].forEach(function (k) { if (isNum(j[k]) && j[k] > 0) s[k] = j[k]; }); if (j && (j.tf === "1h" || j.tf === "15m")) s.tf = j.tf; if (j && (j.mode === "atr" || j.mode === "points")) s.mode = j.mode; } catch (e) {}
    return s;
  }
  function sizeQuery(s) {
    return "balance=" + s.balance + "&risk=" + s.risk + "&tf=" + s.tf + "&stop=" + s.mode + (s.mode === "atr" ? "&mult=" + s.mult : "&points=" + s.points);
  }
  function sizeBox(opts) {
    var compact = !!(opts && opts.compact), S = sizeState(), seq = 0, timer = null, out = h("div", { class: "qsizeout" });
    function save() { prefSet("size", JSON.stringify(S)); }
    function num(label, key, min, max, step, unit) {
      var inp = h("input", { type: "number", min: String(min), max: String(max), step: String(step), value: String(S[key]), "aria-label": label, onchange: function (e) { var v = parseFloat(e.target.value); if (isFinite(v) && v >= min && v <= max) { S[key] = v; save(); later(); } else e.target.value = String(S[key]); } });
      return h("label", { class: "qctl" }, h("span", { class: "k", text: label + (unit ? " (" + unit + ")" : "") }), inp);
    }
    function sel(label, key, opts2, after) {
      var s = h("select", { "aria-label": label, onchange: function (e) { S[key] = e.target.value; save(); if (after) after(); later(); } });
      opts2.forEach(function (o) { var op = h("option", { value: o[0], text: o[1] }); if (S[key] === o[0]) op.selected = true; s.appendChild(op); });
      return h("label", { class: "qctl" }, h("span", { class: "k", text: label }), s);
    }
    var ctl = h("div", { class: "qctls" + (compact ? " qctls-c" : "") });
    function buildCtl() {
      clear(ctl);
      ctl.appendChild(num("Balance", "balance", 1, 10000000, 100, "£"));
      ctl.appendChild(num("Risk per trade", "risk", 0.01, 100, 0.05, "%"));
      ctl.appendChild(sel("Candles for ATR", "tf", [["1h", "1 hour"], ["15m", "15 minutes"]]));
      ctl.appendChild(sel("Stop distance", "mode", [["atr", "ATR multiple"], ["points", "Points (USD)"]], buildCtl));
      if (S.mode === "atr") ctl.appendChild(num("ATR multiple", "mult", 0.1, 20, 0.1, "x")); else ctl.appendChild(num("Stop", "points", 1, 1000000, 10, "points"));
    }
    buildCtl();
    function draw(d) {
      clear(out);
      if (!d) { out.appendChild(h("div", { class: "note", text: "Loading…" })); return; }
      if (d.error || d.ok === false) { out.appendChild(h("div", { class: "banner bad", text: d.error || "No answer." })); return; }
      var lots = d.lots, big = lots.belowMin ? "below min" : lots.lots.toFixed(2) + " lots";
      var facts = h("div", { class: "qfacts" + (compact ? " qfacts-c" : "") });
      function fact(k, v, cls) { facts.appendChild(h("div", { class: "qfact" }, h("div", { class: "k", text: k }), h("div", { class: "v " + (cls || ""), text: v }))); }
      fact("Size", big, lots.belowMin ? "badc" : "");
      fact("Risk if stopped", lots.belowMin ? "below minimum lot: the smallest trade (" + d.minLot + ") would risk £" + fnum(lots.minLotRiskGbp, 2) + " of £" + fnum(lots.riskGbp, 2) + " planned" : "£" + fnum(lots.actualRiskGbp, 2) + " of £" + fnum(lots.riskGbp, 2) + " planned");
      fact("Stop", fnum(d.stopPoints, 0) + " points" + (d.stopMode === "atr" ? " (" + d.mult + " x ATR)" : ""));
      if (!compact) { fact("Position value", "$" + fnum(d.notionalUsd, 0) + " (£" + fnum(d.notionalUsd * d.gbpPerUsd, 0) + ")"); fact("ATR(14) now", fnum(d.atr, 0) + " points (" + fnum(d.atrPct, 2) + "% of price)"); }
      out.appendChild(facts);
      var pctTxt = isNum(d.percentile) ? ordinal(d.percentile * 100) + " percentile" : "n/a";
      var days = isNum(d.daysUsed) && d.daysUsed < d.percentileDays - 0.5 ? d.daysUsed.toFixed(1) + " days" : d.percentileDays + " days";
      out.appendChild(h("div", { class: "qsizeline", text: "Today's ATR is in the " + pctTxt + " of the last " + days + (isNum(d.sizeVsNormal) ? " → size is " + Math.round(d.sizeVsNormal * 100) + "% of a normal day's." : ".") }));
      (d.warnings || []).forEach(function (w) { out.appendChild(h("div", { class: "banner qsizewarn", text: w })); });
      if (!compact) {
        if (d.lotsAtNormalAtr && !d.lotsAtNormalAtr.belowMin) out.appendChild(h("div", { class: "note faint", text: "A normal-day ATR with the same multiple would be " + d.lotsAtNormalAtr.lots.toFixed(2) + " lots (the median ATR is " + fnum(d.normalAtr, 0) + " points)." }));
        out.appendChild(h("div", { class: "note faint", text: d.formula + ". 1 lot = " + d.contractSize + " BTC and the minimum lot is " + d.minLot + " (cost profile " + d.costProfile + ", " + d.costStatus + "). GBP per USD " + d.gbpPerUsd + " (the figures in the cost profile imply " + d.gbpPerUsdRange[0] + " to " + d.gbpPerUsdRange[1] + ", UNVERIFIED: check your MT5 rate before sizing a real trade). ATR from Binance spot candles, not Vantage." }));
      } else out.appendChild(h("div", { class: "note faint", text: "Display only: no order, no risk-limit check. £ at " + d.gbpPerUsd + " per USD (UNVERIFIED)." }));
    }
    function load() {
      var my = ++seq;
      draw(null);
      api("/api/quant/size?" + sizeQuery(S)).then(function (d) { if (my === seq) draw(d); }).catch(function (e) { if (my === seq) draw({ error: "Could not size: " + e.message }); });
    }
    function later() { if (timer) clearTimeout(timer); timer = setTimeout(load, 300); }
    var el = h("div", { class: "qsizebox" + (compact ? " compact" : "") }, ctl, out);
    return { el: el, refresh: load, stop: function () { if (timer) clearTimeout(timer); seq++; } };
  }
  var SZB = null;
  function sizePanel() {
    var p = panel("Position size helper (volatility targeted)", "How many lots to trade so that being stopped out costs the pounds you planned, using today's volatility. A calculator only: it reads no account, changes no limit, places no order and never touches the risk module.");
    if (SZB) SZB.stop();
    SZB = sizeBox({ compact: false });
    p.appendChild(SZB.el);
    p.appendChild(caption("What this shows: the number of lots for your balance, your risk per trade and a stop distance, plus how today's volatility compares with the last 30 days. How to use it: pick the stop first (a multiple of the ATR, the usual size of a candle's swing, or a number of points), then read the lots. When volatility is high the ATR is large, a stop of the same multiple is wider, and the lots shrink; the sentence under the numbers says how much smaller than a normal day. Lots are rounded DOWN so the real risk never exceeds your plan. The 15-minute option only has about 10 days of candles to rank against. If the risk is above the example ceiling (£100 by default, set in config/quant_q2.json) a warning shows, but nothing is blocked here. Contract size, minimum lot and the pound conversion are unverified (see the grey note)."));
    return p;
  }

  // ---- volume profile and confluence
  var VPS = { days: 5, mode: "live", data: null, zones: [], seq: 0, showAll: false };
  function bandText(z) { return Math.round(z.top) === Math.round(z.bottom) || z.top - z.bottom < 0.5 ? fnum(z.top, 0) + " (single level, no width)" : fnum(z.bottom, 0) + " to " + fnum(z.top, 0); }
  function profileSvg(d, zones) {
    var P = d.profile, W = 980, H = 560, L = 70, R = 190, T = 14, B = 30, n = P.volumes.length, mx = Math.max.apply(null, P.volumes) || 1;
    var svg = sv("svg", { "class": "chart qsvg", viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "Volume profile with POC, value area and SR channels" });
    var lo = P.low, hi = P.high, pad = (hi - lo) * 0.03;
    var pl = lo - pad, ph = hi + pad;
    function Y(p) { return T + (1 - (p - pl) / (ph - pl)) * (H - T - B); }
    var plotW = W - L - R;
    niceTicks(pl, ph, 8).forEach(function (t) { svg.appendChild(sv("line", { "class": "gl", x1: L, x2: W - R, y1: Y(t), y2: Y(t) })); svg.appendChild(sv("text", { x: L - 6, y: Y(t) + 3.5, "text-anchor": "end" }, Math.round(t).toLocaleString())); });
    var used = [];
    (zones || []).forEach(function (z) {
      if (z.bottom > ph || z.top < pl) return;
      var y1 = Y(Math.min(z.top, ph)), y2 = Y(Math.max(z.bottom, pl));
      var cls = "qzone qz" + (z.tier || "NONE");
      var r = sv("rect", { "class": cls, x: L, y: Math.min(y1, y2), width: plotW, height: Math.max(2, Math.abs(y2 - y1)) });
      r.appendChild(sv("title", {}, (z.label || "channel") + ": " + bandText(z) + ", confluence " + z.score + (z.hasPoc ? " (contains POC)" : "") + (z.hasHvn ? " (contains HVN)" : "")));
      svg.appendChild(r);
      var ly = Math.min(y1, y2) + 11;
      while (used.some(function (u) { return Math.abs(u - ly) < 12; }) && ly < H - B) ly += 12;
      used.push(ly);
      svg.appendChild(sv("text", { x: W - R + 8, y: ly, "class": "qmt" + (z.score >= 2 ? " hot" : "") }, (z.label || "") + "  conf " + z.score));
    });
    var inVa = function (i) { var c = lo + (i + 0.5) * P.binWidth; return c >= P.val && c <= P.vah; };
    P.volumes.forEach(function (v, i) {
      var c = lo + (i + 0.5) * P.binWidth, y = Y(lo + (i + 1) * P.binWidth), hgt = Math.abs(Y(lo + i * P.binWidth) - y);
      svg.appendChild(sv("rect", { "class": "qvp" + (inVa(i) ? " va" : ""), x: L, y: y.toFixed(1), width: Math.max(0, v / mx * plotW * 0.55).toFixed(1), height: Math.max(0.8, hgt - 0.4).toFixed(1) }));
    });
    function hline(p, cls, label) {
      svg.appendChild(sv("line", { "class": "qln " + cls, x1: L, x2: W - R, y1: Y(p), y2: Y(p) }));
      svg.appendChild(sv("text", { x: W - R - 4, y: Y(p) - 3, "text-anchor": "end", "class": "qmt " + cls }, label + " " + Math.round(p).toLocaleString()));
    }
    hline(P.vah, "vah", "VAH"); hline(P.val, "val", "VAL"); hline(P.poc, "poc", "POC");
    P.hvn.forEach(function (p) { svg.appendChild(sv("path", { "class": "qhvn", d: "M" + (L + 2) + " " + Y(p) + " l8 -5 l0 10 z" })); });
    P.lvn.forEach(function (p) { svg.appendChild(sv("path", { "class": "qlvn", d: "M" + (L + 2) + " " + Y(p) + " l8 -5 l0 10 z" })); });
    svg.appendChild(sv("text", { x: L, y: H - 8, "class": "qaxl" }, "VOLUME TRADED AT EACH PRICE (BARS)"));
    return svg;
  }
  function drawProfile() {
    var box = clear(VPS.box), d = VPS.data;
    if (!d) { box.appendChild(h("div", { class: "note", text: "Loading…" })); return; }
    if (d.error) { box.appendChild(h("div", { class: "banner bad", text: d.error })); return; }
    var P = d.profile, f = h("div", { class: "qfacts" });
    function fact(k, v) { f.appendChild(h("div", { class: "qfact" }, h("div", { class: "k", text: k }), h("div", { class: "v", text: v }))); }
    fact("POC (busiest price)", fnum(P.poc, 0)); fact("Value area (70%)", fnum(P.val, 0) + " to " + fnum(P.vah, 0)); fact("High-volume nodes", String(P.hvn.length)); fact("Low-volume nodes", String(P.lvn.length));
    fact("Candles used", d.bars + " x " + d.tf + (d.mode === "live" ? " (live)" : " (allowed history to " + utc(d.end - 1) + ")"));
    box.appendChild(f);
    if (d.mode === "live" && d.barsWanted && d.bars < d.barsWanted * 0.9) box.appendChild(h("div", { class: "banner", text: "The feed returned " + d.bars + " of the " + d.barsWanted + " candles this lookback needs, so the profile covers a shorter span." }));
    var zs = d.zones.map(function (z, i) { var meta = VPS.zones[i] || {}; return { top: z.top, bottom: z.bottom, score: z.score, tier: z.tier, hasPoc: z.hasPoc, hasHvn: z.hasHvn, label: meta.label || "" }; });
    box.appendChild(h("div", { class: "relative" }, profileSvg(d, zs)));
    var lg = h("div", { class: "qlegend" });
    [["qsw vpb", " volume at each price"], ["qsw vab", " inside the value area (70% of volume)"], ["qsw pocb", " POC, the single busiest price"], ["qsw hvb", " triangle: high-volume node (often described as where price stalls; untested here)"], ["qsw lvb", " hollow triangle: low-volume node (often described as where price moves through quickly; untested here)"],
     ["qsw zhi", " SR channel with high confluence (2 or more)"], ["qsw zmid", " SR channel with an HVN only (1)"], ["qsw zno", " SR channel with neither (0)"]].forEach(function (x) { lg.appendChild(h("span", { class: "qkey" }, h("span", { class: x[0] }), x[1])); });
    box.appendChild(lg);
    if (!zs.length) box.appendChild(h("div", { class: "note", text: VPS.zoneNote || "No SR channels to score (the radar is not running, so there are no live channels)." }));
    else {
      var tb = h("tbody"), pr = d.profile, near = zs.filter(function (z) { return z.top >= pr.low * 0.95 && z.bottom <= pr.high * 1.05; }), shown = VPS.showAll ? zs : near;
      zs.length > near.length && box.appendChild(h("div", { class: "note ctrow" }, h("span", { text: (VPS.showAll ? "Showing all " + zs.length + " channels. " : "Showing " + near.length + " of " + zs.length + " channels: those overlapping the profile's price range plus or minus 5%. ") }),
        h("button", { type: "button", class: "qbtn", onclick: function () { VPS.showAll = !VPS.showAll; drawProfile(); } }, VPS.showAll ? "Show only nearby" : "Show all " + zs.length)));
      shown.slice().sort(function (a, b) { return b.score - a.score; }).forEach(function (z) {
        tb.appendChild(h("tr", { class: z.score >= 2 ? "qsel" : "" }, h("td", { text: z.label || "channel" }), h("td", { class: "n", text: bandText(z) }), h("td", { class: "n", text: String(z.score) }), h("td", { text: z.hasPoc ? "contains the POC" : "" }), h("td", { text: z.hasHvn ? "contains an HVN" : "" }), h("td", { text: z.tier })));
      });
      box.appendChild(h("div", { class: "tablewrap" }, h("table", { class: "qtab" }, h("thead", null, h("tr", null, h("th", { text: "SR channel" }), h("th", { class: "n", text: "Price band" }), h("th", { class: "n", text: "Confluence" }), h("th", { text: "" }), h("th", { text: "" }), h("th", { text: "Tier" }))), tb)));
    }
    box.appendChild(caption("What this shows: how much trading happened at each price over the lookback (the grey bars), the busiest price (POC), the band holding 70% of the volume (value area), and the price levels where trading clustered (HVN) or was thin (LVN). Each SR channel gets a confluence score: " + d.weights.poc + " if it contains the POC, plus " + d.weights.hvn + " if it contains an HVN (weights fixed in D58 before any test). "
      + "How to use it: a channel on a busy price is often described as a place where many traders hold positions, so price pauses there, and one in thin air as a place price slides through. That is a common claim, untested here; the stored confluence study further down found no support for it (D58a). Treat it as context, not a signal. The same profile is on the Chart tab (Vol profile box). The longer lookbacks use coarser live candles (1 day: 5-minute, 5 days: 15-minute, 20 days: hourly) because the feed holds 1000 bars, which smooths the picture."));
  }
  function loadProfile() {
    var seq = ++VPS.seq, I = Q.info || {};
    VPS.data = null; drawProfile();
    function go(zones) {
      VPS.zones = zones;
      var zq = zones.slice(0, 30).map(function (z) { return z.top.toFixed(2) + "-" + z.bottom.toFixed(2); }).join(",");
      var qs = "days=" + VPS.days + (VPS.mode === "hist" ? "&asof=" + I.sealedStart : "") + (zq ? "&zones=" + zq : "");
      return api("/api/quant/profile?" + qs);
    }
    var zp;
    if (VPS.mode === "hist") {
      zp = api("/api/replay/channels?asof=" + I.sealedStart).then(function (j) { return (j.channels || []).filter(function (c) { return isNum(c.top) && isNum(c.bottom); }).slice(0, 30).map(function (c) { return { top: c.top, bottom: c.bottom, label: c.tf + " " + c.tier }; }); })
        .catch(function () { VPS.zoneNote = "The channels as of that date could not be loaded."; return []; });
    } else {
      zp = api("/api/channels?symbol=BTCUSDT").then(function (j) { VPS.zoneNote = j.present ? "No channel is inside the profile's price range." : "The radar is not running, so there are no live SR channels to score. Switch the source to the allowed history to see channels."; return (j.present ? j.channels : []).filter(function (c) { return isNum(c.top) && isNum(c.bottom); }).sort(function (a, b) { return b.score - a.score; }).slice(0, 30).map(function (c) { return { top: c.top, bottom: c.bottom, label: c.tf + " " + c.tier }; }); })
        .catch(function () { VPS.zoneNote = "The radar state could not be loaded."; return []; });
    }
    zp.then(go).then(function (d) { if (seq !== VPS.seq) return; VPS.data = d; drawProfile(); })
      .catch(function (e) { if (seq !== VPS.seq) return; VPS.data = { error: "Could not load the volume profile: " + e.message }; drawProfile(); });
  }
  function profilePanel() {
    var p = panel("Volume profile and SR confluence", "Where did the volume trade, and do your support and resistance channels sit on busy prices? Profile bins, value area and node rules are fixed in config/quant_q2.json (decision D58).");
    VPS.box = h("div");
    function sel(label, opts, cur, on) {
      var s = h("select", { "aria-label": label, onchange: function (e) { on(e.target.value); } });
      opts.forEach(function (o) { var op = h("option", { value: String(o[0]), text: o[1] }); if (String(o[0]) === String(cur)) op.selected = true; s.appendChild(op); });
      return h("label", { class: "qctl" }, h("span", { class: "k", text: label }), s);
    }
    p.appendChild(h("div", { class: "qctls" }, sel("Lookback", [[1, "1 day"], [5, "5 days"], [20, "20 days"]], VPS.days, function (v) { VPS.days = parseInt(v, 10); loadProfile(); }),
      sel("Source", [["live", "Live candles (same feed as the chart)"], ["hist", "Allowed history, the 5 days before 2025-10-01"]], VPS.mode, function (v) { VPS.mode = v; loadProfile(); })));
    p.appendChild(VPS.box);
    return p;
  }

  // ---- the exploratory confluence comparison (a stored result; a request never recomputes it)
  function drawStudy(box, d) {
    clear(box);
    if (!d) { box.appendChild(h("div", { class: "note", text: "Loading…" })); return; }
    if (d.error) { box.appendChild(h("div", { class: "banner bad", text: d.error })); return; }
    if (!d.ok) { box.appendChild(h("div", { class: "note", text: d.message || "Not run yet." })); return; }
    var c = d.counts, f = h("div", { class: "qfacts" });
    function fact(k, v) { f.appendChild(h("div", { class: "qfact" }, h("div", { class: "k", text: k }), h("div", { class: "v", text: v }))); }
    fact("Days studied", String(c.days)); fact("First touches", String(d.events)); fact("Channel-days HIGH / MID / NONE", c.channelDays.HIGH + " / " + c.channelDays.MID + " / " + c.channelDays.NONE); fact("Weeks (bootstrap blocks)", String(d.weeks));
    box.appendChild(f);
    function cell(x) { return x.n ? x.n + " · " + pc(x.hit, 0) + " · " + (x.meanBps >= 0 ? "+" : "") + x.meanBps.toFixed(1) : "0"; }
    function ci(a, v, dp, mult) { return isNum(v) ? (v * mult >= 0 ? "+" : "") + (v * mult).toFixed(dp) + (a ? " [" + (a[0] * mult).toFixed(dp) + ", " + (a[1] * mult).toFixed(dp) + "]" : "") : "n/a"; }
    function read(r) {
      if (!r.interpretable) return "too few events to read (needs " + (d.method && d.method.min_events_per_group || 30) + " in each of HIGH and NONE)";
      if (r.diffHitCi95 && r.diffHitCi95[0] <= 0 && r.diffHitCi95[1] >= 0) return "no clear difference (interval includes zero)";
      return r.diffHit > 0 ? "HIGH bounced more (interval above zero)" : "HIGH bounced less (interval below zero)";
    }
    var tb = h("tbody");
    d.table.forEach(function (r) {
      tb.appendChild(h("tr", { class: r.primary ? "qsel" : "" }, h("td", { text: (r.hours === "all" ? "all hours" : "08:00-17:00 UTC") + (r.primary ? " (PRIMARY)" : "") }), h("td", { class: "n", text: r.horizonMin + " min" }), h("td", { class: "n", text: cell(r.high) }), h("td", { class: "n", text: cell(r.mid) }), h("td", { class: "n", text: cell(r.none) }),
        h("td", { class: "n", text: ci(r.diffHitCi95, r.diffHit, 0, 100) + " pts" }), h("td", { class: "n", text: ci(r.diffMeanBpsCi95, r.diffMeanBps, 1, 1) + " bps" }), h("td", { text: read(r) })));
    });
    box.appendChild(h("div", { class: "tablewrap" }, h("table", { class: "qtab qstudy" }, h("thead", null, h("tr", null, h("th", { text: "Touches" }), h("th", { class: "n", text: "After" }), h("th", { class: "n", text: "HIGH: n · hit% · mean bps" }), h("th", { class: "n", text: "MID (1)" }), h("th", { class: "n", text: "NONE: n · hit% · mean bps" }),
      h("th", { class: "n", text: "Hit-rate difference [95%]" }), h("th", { class: "n", text: "Mean difference [95%]" }), h("th", { text: "Reading" }))), tb)));
    box.appendChild(caption("What this shows: on the allowed year 2024-10 to 2025-09, the first time price touched each SR channel each day, and what it did next in the bounce direction (long off support, short off resistance, no costs). HIGH = the channel contained the volume-profile POC (score 2 or 3), NONE = it contained neither the POC nor an HVN, built from the previous 5 days of 1-minute volume. 'Hit' = price moved the bounce way at all. The difference column is HIGH minus NONE with a 95% interval that resamples whole weeks of 7 days counted from 1970-01-01, so each block runs Thursday to Wednesday UTC (events in one week are not independent). The PRIMARY row (60 minutes, all hours) was chosen before the run; the other 5 rows (11 secondary comparisons) are shown for completeness and are not evidence on their own. "
      + "How to use it: if the interval spans zero or a group is small, the honest reading is 'no evidence that profile confluence makes a channel bounce more'. This is exploratory, in-sample and NOT a trial: nothing was written to the research ledger and a pre-registered test would be needed before relying on it. Read the full notes in docs/QUANT.md (Q2) and decision D58."));
  }
  function studyPanel() {
    var p = panel("Does confluence bounce more? (exploratory, stored result)", "A one-off look at whether SR channels sitting on the volume-profile POC bounce more on their first touch of a day than channels that do not. The numbers were computed offline by the study in src/quant/confluence.py and saved in docs/q2/confluence_study.json.");
    var box = h("div"); p.appendChild(box); drawStudy(box, null);
    api("/api/quant/confluence").then(function (d) { drawStudy(box, d); }).catch(function (e) { drawStudy(box, { error: "Could not load the stored study: " + e.message }); });
    return p;
  }

  // ================================================================ Q3 (D59): regime forecast, intraday momentum, strategy x regime grid
  var F3 = { from: "live", data: null, seq: 0 }, M3 = { data: null, seq: 0 }, G3 = { data: null, seq: 0 };
  var SHORT = { TREND_UP: "Trend up", TREND_DOWN: "Trend down", RANGE: "Range", HIGH_VOL: "High vol" };
  function sgn(x, d) { return isNum(x) ? (x >= 0 ? "+" : "") + x.toFixed(d) : "n/a"; }
  function ci2(a, d, m) { return a ? "[" + sgn(a[0] * m, d) + ", " + sgn(a[1] * m, d) + "]" : "no interval"; }
  function factRow(pairs) {
    var f = h("div", { class: "qfacts" });
    pairs.forEach(function (p) { f.appendChild(h("div", { class: "qfact" }, h("div", { class: "k", text: p[0] }), h("div", { class: "v", text: p[1] }))); });
    return f;
  }
  function note3(d) { return h("div", { class: "note faint", text: (d.note || "") + " Pinned in config/quant_q3.json (decision D59) before any result was computed." }); }
  function box3(box, d, draw) {
    clear(box);
    if (!d) { box.appendChild(h("div", { class: "note", text: "Loading…" })); return; }
    if (d.error) { box.appendChild(h("div", { class: "banner bad", text: d.error })); return; }
    draw(d);
  }
  // ---- regime forecast
  function areaSvg(d, start) {
    var W = 1000, H = 262, L = 48, R = 96, T = 10, B = 44, path = d.paths[start], n = path.length - 1;
    function X(hh) { return L + hh / n * (W - L - R); }
    function Y(p) { return T + (1 - p) * (H - T - B); }
    var svg = sv("svg", { "class": "chart qsvg", viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "Chance of each regime over the next 24 hours, stacked" });
    [0, 0.25, 0.5, 0.75, 1].forEach(function (p) { svg.appendChild(sv("line", { "class": "gl", x1: L, x2: W - R, y1: Y(p), y2: Y(p) })); svg.appendChild(sv("text", { x: L - 6, y: Y(p) + 3.5, "text-anchor": "end" }, Math.round(p * 100) + "%")); });
    var cum = path.map(function () { return 0; });
    STATES.forEach(function (s, i) {
      var up = [], dn = [];
      for (var k = 0; k <= n; k++) { var lo = cum[k], hi = lo + path[k][i]; up.push(X(k).toFixed(1) + "," + Y(hi).toFixed(1)); dn.unshift(X(k).toFixed(1) + "," + Y(lo).toFixed(1)); cum[k] = hi; }
      var poly = sv("polygon", { "class": "rg" + i, "fill-opacity": "0.85", points: up.concat(dn).join(" ") });
      poly.appendChild(sv("title", {}, stateName(s)));
      svg.appendChild(poly);
    });
    d.horizons.forEach(function (hh) {
      if (hh > n) return;
      svg.appendChild(sv("line", { "class": "qmark", x1: X(hh), x2: X(hh), y1: T, y2: H - B }));
      svg.appendChild(sv("text", { x: X(hh), y: H - B + 14, "text-anchor": "middle" }, hh + " h"));
    });
    svg.appendChild(sv("text", { x: X(0), y: H - B + 14, "text-anchor": "middle" }, "now"));
    svg.appendChild(sv("text", { x: L + (W - L - R) / 2, y: H - 6, "text-anchor": "middle", "class": "qaxl" }, "HOURS AHEAD"));
    if (d.stationary) {
      var x0 = W - R + 22, cm = 0;
      STATES.forEach(function (s, i) { var p = d.stationary[i], r = sv("rect", { "class": "rg" + i, "fill-opacity": "0.85", x: x0, width: 26, y: Y(cm + p), height: Math.max(0, Y(cm) - Y(cm + p)) }); r.appendChild(sv("title", {}, "long run: " + stateName(s) + " " + pc(p, 0))); svg.appendChild(r); cm += p; });
      svg.appendChild(sv("text", { x: x0 + 13, y: H - B + 14, "text-anchor": "middle" }, "long run"));
    }
    return svg;
  }
  function convSvg(c) {
    var W = 520, H = 180, L = 40, R = 10, T = 10, B = 40, cv = c.curve, n = cv.length - 1;
    function X(hh) { return L + hh / Math.max(1, n) * (W - L - R); }
    function Y(v) { return T + (1 - v) * (H - T - B); }
    var svg = sv("svg", { "class": "chart qsvg", viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "How fast the starting regime is forgotten" });
    [0, 0.25, 0.5, 0.75, 1].forEach(function (p) { svg.appendChild(sv("line", { "class": "gl", x1: L, x2: W - R, y1: Y(p), y2: Y(p) })); svg.appendChild(sv("text", { x: L - 5, y: Y(p) + 3.5, "text-anchor": "end" }, Math.round(p * 100) + "%")); });
    niceTicks(0, n, 6).forEach(function (t) { svg.appendChild(sv("text", { x: X(t), y: H - 12, "text-anchor": "middle" }, String(Math.round(t)))); });
    svg.appendChild(sv("text", { x: L + (W - L - R) / 2, y: H - 3, "text-anchor": "middle", "class": "qaxl" }, "HOURS AHEAD"));
    svg.appendChild(sv("line", { "class": "qruin", x1: L, x2: W - R, y1: Y(c.tvMax), y2: Y(c.tvMax) }));
    svg.appendChild(sv("text", { x: W - R - 2, y: Y(c.tvMax) - 4, "text-anchor": "end", "class": "qmt bad" }, "close enough: " + Math.round(c.tvMax * 100) + "%"));
    var pts = []; cv.forEach(function (v, k) { pts.push(X(k).toFixed(1) + "," + Y(Math.min(1, v)).toFixed(1)); });
    svg.appendChild(sv("polyline", { "class": "ln s0", points: pts.join(" ") }));
    if (isNum(c.hours) && c.hours <= n) { svg.appendChild(sv("line", { "class": "qmark", x1: X(c.hours), x2: X(c.hours), y1: T, y2: H - B })); svg.appendChild(sv("text", { x: X(c.hours) + 4, y: T + 10, "class": "qmt" }, "about " + c.hours + " h")); }
    return svg;
  }
  function relSvg(cal) {
    var W = 560, H = 340, L = 46, R = 12, T = 12, B = 40, pw = W - L - R, ph = H - T - B;
    function X(p) { return L + p * pw; }
    function Y(p) { return T + (1 - p) * ph; }
    var svg = sv("svg", { "class": "chart qsvg", viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "Reliability diagram: predicted against observed frequency" });
    [0, 0.2, 0.4, 0.6, 0.8, 1].forEach(function (p) { svg.appendChild(sv("line", { "class": "gl", x1: L, x2: W - R, y1: Y(p), y2: Y(p) })); svg.appendChild(sv("text", { x: L - 6, y: Y(p) + 3.5, "text-anchor": "end" }, Math.round(p * 100) + "%")); svg.appendChild(sv("text", { x: X(p), y: H - B + 14, "text-anchor": "middle" }, Math.round(p * 100) + "%")); });
    svg.appendChild(sv("text", { x: L + pw / 2, y: H - 6, "text-anchor": "middle", "class": "qaxl" }, "FORECAST PROBABILITY"));
    svg.appendChild(sv("text", { x: 10, y: T + ph / 2, "class": "qaxl", transform: "rotate(-90 10 " + (T + ph / 2) + ")", "text-anchor": "middle" }, "HOW OFTEN IT HAPPENED"));
    svg.appendChild(sv("line", { "class": "qstart", x1: X(0), y1: Y(0), x2: X(1), y2: Y(1) }));
    var good = cal.reliability.filter(function (b) { return b.n >= cal.minBinN && isNum(b.observed); });
    if (good.length > 1) svg.appendChild(sv("polyline", { "class": "ln s0", points: good.map(function (b) { return X(b.meanPred).toFixed(1) + "," + Y(b.observed).toFixed(1); }).join(" ") }));
    cal.reliability.forEach(function (b) {
      if (!b.n || !isNum(b.observed)) return;
      var ok = b.n >= cal.minBinN, c = sv("circle", { cx: X(b.meanPred), cy: Y(b.observed), r: Math.max(3, Math.min(10, Math.sqrt(b.n) / 6)).toFixed(1), "class": ok ? "qdot" : "qdot qgrey" });
      c.appendChild(sv("title", {}, "forecast " + pc(b.lo, 0) + " to " + pc(b.hi, 0) + ": average forecast " + pc(b.meanPred, 1) + ", it happened " + pc(b.observed, 1) + " of the time (n = " + b.n + (ok ? "" : ", under " + cal.minBinN + ": not read") + ")"));
      svg.appendChild(c);
    });
    return svg;
  }
  function drawForecast(box) {
    box3(box, F3.data, function (d) {
      var st = d.startRegime, cal = d.calibration, cv = d.convergence;
      box.appendChild(factRow([["Start regime", st ? stateName(st) + (d.startSource === "live" ? " (live, last closed hour)" : " (chosen)") : "none"], ["Hours behind the matrix", String(d.hoursClassified)],
        ["Starting regime forgotten after", isNum(cv.hours) ? "about " + cv.hours + " h" : "n/a"], ["Long-run Range share", d.stationary ? pc(d.stationary[2], 0) : "n/a"]]));
      if (d.startNote) box.appendChild(h("div", { class: "banner", text: d.startNote }));
      if (st) {
        box.appendChild(h("h4", { class: "qsub", text: "Where the regime is likely to be: the next 24 hours from " + stateName(st) }));
        box.appendChild(h("div", { class: "relative" }, areaSvg(d, st)));
        box.appendChild(legendRow());
        var tb = h("tbody"), hz = d.horizons;
        STATES.forEach(function (s, i) {
          var tr = h("tr", null, h("td", { text: stateName(s) }));
          hz.forEach(function (hh) { tr.appendChild(h("td", { class: "n", text: pc(d.paths[st][hh][i], 0) })); });
          tr.appendChild(h("td", { class: "n", text: d.stationary ? pc(d.stationary[i], 0) : "n/a" }));
          tb.appendChild(tr);
        });
        var hr = h("tr", null, h("th", { text: "Chance of being in" }));
        hz.forEach(function (hh) { hr.appendChild(h("th", { class: "n", text: "in " + hh + " h" })); });
        hr.appendChild(h("th", { class: "n", text: "long run" }));
        box.appendChild(h("div", { class: "tablewrap" }, h("table", { class: "qtab" }, h("thead", null, hr), tb)));
        box.appendChild(caption("What this shows: starting from the regime above, the chance of each regime 1, 4, 12 and 24 hours later, from the hourly transition table of 2024-10 to 2025-09 (D57) multiplied by itself that many times. The right-hand bar and column are the long-run mix. How to use it: it tells you how long today's regime tends to last and what usually comes after. A 70%+ 'stays the same' in the next few hours is the normal case; the further out, the closer the picture gets to the long-run mix."));
      }
      box.appendChild(h("div", { class: "qtwo" },
        h("div", null, h("h4", { class: "qsub", text: "When does the starting regime stop mattering?" }), h("div", { class: "relative" }, convSvg({ curve: cv.curve, hours: cv.hours, tvMax: cv.tvMax })),
          caption("What this shows: how far the forecast still is from the long-run mix, for the starting regime that takes the longest to forget. After about " + (isNum(cv.hours) ? cv.hours : "n/a") + " hours it is within " + Math.round(cv.tvMax * 100) + " points, so where you started no longer tells you much. By starting regime: " + STATES.map(function (s) { return stateName(s) + " " + (isNum(cv.perStart[s]) ? cv.perStart[s] + " h" : "n/a"); }).join(", ") + ". How to use it: beyond that horizon, a regime forecast is just the average mix; do not plan around it.")),
        h("div", null, h("h4", { class: "qsub", text: "Calibration: was the 4-hour forecast any good? (the allowed year, walk-forward)" }), h("div", { class: "relative" }, relSvg(cal)),
          caption("What this shows: for every hour of the year (after the first 60 days) the table was re-fitted using ONLY the past, and asked 'what is the chance of each regime 4 hours from now?'. Each dot groups forecasts of about that size and shows how often they came true; on the dashed line the forecast is honest. Grey dots have under " + cal.minBinN + " points and are not read. How to use it: dots near the line mean you can take the percentages at face value; dots well above or below mean the forecast was over- or under-confident there."))));
      var diffTxt = isNum(cal.diff) ? sgn(cal.diff, 3) + " " + ci2(cal.diffCi95, 3, 1) : "n/a";
      box.appendChild(h("h4", { class: "qsub", text: "Score against a no-skill guess (Brier, lower is better)" }));
      box.appendChild(h("div", { class: "qsel0" }, factRow([["PRIMARY: Markov minus no-skill", diffTxt], ["Markov forecast", isNum(cal.brierMarkov) ? cal.brierMarkov.toFixed(3) : "n/a"], ["No-skill (long-run mix)", isNum(cal.brierBaseline) ? cal.brierBaseline.toFixed(3) : "n/a"],
        ["Secondary: 'it stays the same' (a hard yes/no forecast)", isNum(cal.brierPersistence) ? cal.brierPersistence.toFixed(3) : "n/a"], ["Secondary: Markov minus 'it stays the same'", isNum(cal.diffPersistence) ? sgn(cal.diffPersistence, 3) + " " + ci2(cal.diffPersistenceCi95, 3, 1) : "n/a"], ["Secondary: most likely regime was right", isNum(cal.accuracyMarkov) ? pc(cal.accuracyMarkov, 0) + " vs " + pc(cal.accuracyBaseline, 0) + " no-skill" : "n/a"], ["Hours scored (n)", String(cal.n)]])));
      var read = !cal.n ? "Not enough days in this window to score a forecast (it needs 60 days of history first)."
        : !cal.diffCi95 ? "No interval could be computed."
        : cal.diffCi95[1] < 0 ? "The matrix forecast scored better than the no-skill guess, and the interval is below zero. This is consistent with regimes persisting for hours. The 'it stays the same' guess is a hard yes/no forecast, so it is a blunt yardstick; the secondary line shows the matrix minus that guess with its own interval."
        : cal.diffCi95[0] > 0 ? "The matrix forecast scored WORSE than the no-skill guess." : "No clear difference between the matrix forecast and the no-skill guess (the interval includes zero).";
      box.appendChild(caption("What this shows: the Brier score is the average squared miss of the probabilities (0 perfect, 2 worst). The no-skill guess always says 'the long-run mix'. The PRIMARY comparison, fixed before the run, is the difference between the two with a 95% interval that resamples whole weeks (neighbouring hours overlap, so they are not independent). " + read + " How to use it: trust the forecast only as far as this score and the reliability dots support it; it is in-sample, the regime rules themselves were seen in this year (D57a), and it says nothing about price direction."));
      box.appendChild(note3(d));
    });
  }
  function loadForecast() {
    var seq = ++F3.seq, box = Q.fcBox;
    F3.data = null; drawForecast(box);
    api("/api/quant/forecast?from=" + F3.from).then(function (d) { if (seq !== F3.seq) return; F3.data = d; drawForecast(box); })
      .catch(function (e) { if (seq !== F3.seq) return; F3.data = { error: "Could not load the forecast: " + e.message }; drawForecast(box); });
  }
  function forecastPanel() {
    var p = panel("Regime forecast (Markov)", "How likely each regime is over the next 1, 4, 12 and 24 hours, how long it takes for today's regime to stop mattering, and a check of how good the 4-hour forecast actually was in the past year. In-sample, not proven.");
    var sel = h("select", { "aria-label": "Starting regime", onchange: function (e) { F3.from = e.target.value; loadForecast(); } });
    [["live", "Live: the last closed hour"], ["TREND_UP", "Trend up"], ["TREND_DOWN", "Trend down"], ["RANGE", "Range"], ["HIGH_VOL", "High volatility"]].forEach(function (o) { var op = h("option", { value: o[0], text: o[1] }); if (o[0] === F3.from) op.selected = true; sel.appendChild(op); });
    p.appendChild(h("div", { class: "qctls" }, h("label", { class: "qctl" }, h("span", { class: "k", text: "Start from" }), sel)));
    Q.fcBox = h("div"); p.appendChild(Q.fcBox);
    return p;
  }
  // ---- intraday momentum
  function scatterSvg(d, compact) {
    var W = compact ? 460 : 640, H = compact ? 330 : 400, L = 52, R = 12, T = 12, B = 40, pw = W - L - R, ph = H - T - B, pts = d.scatter, xs = [], ys = [], k;
    for (k = 0; k < pts.length; k++) { xs.push(Math.abs(pts[k][0])); ys.push(Math.abs(pts[k][1])); }
    function q99(a) { var s = a.slice().sort(function (u, v) { return u - v; }); return s.length ? s[Math.min(s.length - 1, Math.floor(s.length * 0.99))] : 1; }
    var mx = Math.max(10, Math.ceil(q99(xs) / 10) * 10), my = Math.max(10, Math.ceil(q99(ys) / 10) * 10);
    function X(v) { return L + (Math.max(-mx, Math.min(mx, v)) + mx) / (2 * mx) * pw; }
    function Y(v) { return T + (1 - (Math.max(-my, Math.min(my, v)) + my) / (2 * my)) * ph; }
    var svg = sv("svg", { "class": "chart qsvg", viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "First-hour return against last-hour return" });
    niceTicks(-my, my, 5).forEach(function (t) { svg.appendChild(sv("line", { "class": t === 0 ? "axis" : "gl", x1: L, x2: W - R, y1: Y(t), y2: Y(t) })); svg.appendChild(sv("text", { x: L - 6, y: Y(t) + 3.5, "text-anchor": "end" }, String(t))); });
    niceTicks(-mx, mx, 6).forEach(function (t) { svg.appendChild(sv("line", { "class": t === 0 ? "axis" : "gl", x1: X(t), x2: X(t), y1: T, y2: H - B })); svg.appendChild(sv("text", { x: X(t), y: H - B + 14, "text-anchor": "middle" }, String(t))); });
    svg.appendChild(sv("text", { x: L + pw / 2, y: H - 6, "text-anchor": "middle", "class": "qaxl" }, "FIRST HOUR RETURN (BASIS POINTS)"));
    svg.appendChild(sv("text", { x: 11, y: T + ph / 2, "class": "qaxl", transform: "rotate(-90 11 " + (T + ph / 2) + ")", "text-anchor": "middle" }, "LAST HOUR (BP)"));
    pts.forEach(function (p) { var out = Math.abs(p[0]) > mx || Math.abs(p[1]) > my; svg.appendChild(sv("circle", { cx: X(p[0]), cy: Y(p[1]), r: out ? "3" : "2.4", "class": out ? "qdot qgrey" : "qdot qdim" })); });
    var f = d.fit;
    if (isNum(f.slope)) {
      var a = f.intercept * 1e4, x1 = -mx, x2 = mx;
      svg.appendChild(sv("line", { "class": "qruin qfit", x1: X(x1), y1: Y(a + f.slope * x1), x2: X(x2), y2: Y(a + f.slope * x2) }));
    }
    return svg;
  }
  function timingFacts(t, minN) {
    return factRow([["Timing rule trades", String(t.n)], ["Average R (after costs)", t.n ? sgn(t.meanR, 3) + "R " + ci2(t.ci95, 2, 1) : "n/a"], ["Average per trade", isNum(t.meanBps) ? sgn(t.meanBps, 1) + " bps" : "n/a"], ["Win rate", t.n ? pc(t.winRate, 0) : "n/a"], ["Profit factor", isNum(t.profitFactor) ? t.profitFactor.toFixed(2) : "n/a"]]);
  }
  function momentumBlock(box, v, d, primary) {
    var f = v.fit, hit = v.hit, grey = !v.interpretable;
    var rows = primary ? [["PRIMARY: slope (last on first)", isNum(f.slope) ? sgn(f.slope, 3) + " " + ci2(v.slopeCi95, 3, 1) : "n/a"]] : [["Slope (last on first)", isNum(f.slope) ? sgn(f.slope, 3) + " " + ci2(v.slopeCi95, 3, 1) : "n/a"]];
    rows = rows.concat([["Days (n)", String(v.n)], ["t statistic", isNum(f.t) ? sgn(f.t, 2) : "n/a"], ["R squared", isNum(f.r2) ? (f.r2 * 100).toFixed(2) + "%" : "n/a"], ["Same direction, first and last hour", hit.rate === null ? "n/a" : pc(hit.rate, 1) + (hit.ci95 ? " [" + pc(hit.ci95[0], 1) + ", " + pc(hit.ci95[1], 1) + "]" : "") + " vs 50%"]]);
    box.appendChild(factRow(rows));
    if (grey) box.appendChild(h("div", { class: "banner", text: "Under " + d.minN + " days: shown, not interpreted." }));
    box.appendChild(h("div", { class: "relative qhalf2" }, scatterSvg(v, !primary)));
    box.appendChild(timingFacts(v.timing, d.minN));
  }
  function drawMomentum(box) {
    box3(box, M3.data, function (d) {
      var m = d.main, f = m.fit, read;
      if (!isNum(f.slope) || !m.slopeCi95) read = "No fit could be made.";
      else if (m.slopeCi95[0] <= 0 && m.slopeCi95[1] >= 0) read = "The interval for the slope includes zero: no evidence that the first hour of the session predicts its last hour on this year.";
      else read = m.slopeCi95[0] > 0 ? "The slope interval is above zero: in this year a rise in the first hour was followed by a rise in the last hour. In-sample only." : "The slope interval is below zero: in this year the last hour tended to reverse the first. In-sample only.";
      box.appendChild(h("h4", { class: "qsub", text: "MAIN: first hour 08:00-09:00 UTC against last hour 19:00-20:00 UTC (every day)" }));
      momentumBlock(box, m, d, true);
      box.appendChild(caption("What this shows: each dot is one day: how far price moved in the first hour of your session (across) and in the last hour (up). The line is the best straight-line fit; its slope says how many basis points the last hour moved per basis point of the first. " + read + " The same-direction rate says how often the two hours moved the same way (50% is a coin flip). The timing rule goes long the last hour after an up first hour and short after a down one, costing " + d.costBpsPerSide + " bps on each side (UNVERIFIED), no stop. How to use it: a slope inside its interval and a hit rate near 50% means do not use the first hour as a filter for the last. The PRIMARY comparison (the slope) was fixed before the run; t statistic, R squared, hit rate and the timing rule are secondary."));
      box.appendChild(h("div", { class: "qctls" }, h("button", { class: "primary", text: "Run the Monte Carlo on the timing rule's trades", onclick: function () { goMc("momentum", "", "ALL"); } })));
      box.appendChild(h("h4", { class: "qsub", text: "SECONDARY: first hour from the US cash open (13:30 UTC in summer, 14:30 in winter) against 19:00-20:00 UTC (Monday to Friday)" }));
      momentumBlock(box, d.us, d, false);
      box.appendChild(caption("What this shows: the same test with the first window starting at the US stock-market open (moves with US summer and winter time; US holidays are not removed) and the same last hour. In winter 19:00-20:00 UTC is not the last hour of the US session. How to use it: it is a secondary look, one of several, and is not evidence by itself."));
      box.appendChild(note3(d));
    });
  }
  function loadMomentum() {
    var seq = ++M3.seq, box = Q.moBox;
    M3.data = null; drawMomentum(box);
    api("/api/quant/momentum").then(function (d) { if (seq !== M3.seq) return; M3.data = d; drawMomentum(box); })
      .catch(function (e) { if (seq !== M3.seq) return; M3.data = { error: "Could not load the momentum test: " + e.message }; drawMomentum(box); });
  }
  function momentumPanel() {
    var p = panel("Intraday momentum: does the first hour predict the last hour?", "A test of the idea (Shen, Urquhart and Wang 2022, Bitcoin) that the return of the first hour of your session helps predict the return of its last hour. Session 08:00 to 20:00 UTC; Asia is left out. In-sample, not proven.");
    Q.moBox = h("div"); p.appendChild(Q.moBox);
    return p;
  }
  // ---- strategy x regime grid
  function goMc(source, strategy, group) {
    Q.mc.source = source; Q.mc.group = group; if (strategy) Q.mc.strategy = strategy;
    Q.mcCtl.replaceWith(Q.mcCtl = mcControls());
    loadMc();
    if (Q.mcPanel) Q.mcPanel.scrollIntoView({ behavior: "smooth", block: "start" });
  }
  function gridSvg(d) {
    var cols = d.columns, rows = d.rows, L = 280, T = 40, cw = 150, ch = 88, W = L + cols.length * cw + 8, H = T + rows.length * ch + 8;
    var svg = sv("svg", { "class": "chart qsvg qgridsvg", viewBox: "0 0 " + W + " " + H, role: "group", "aria-label": "Strategy by regime grid, average R per cell" });
    var defs = sv("defs", {}), pat = sv("pattern", { id: "qhatch", width: 7, height: 7, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" });
    pat.appendChild(sv("line", { "class": "qhl", x1: 0, y1: 0, x2: 0, y2: 7 })); defs.appendChild(pat); svg.appendChild(defs);
    svg.appendChild(sv("text", { x: L + cols.length * cw / 2, y: 12, "text-anchor": "middle", "class": "qaxl" }, "REGIME AT ENTRY"));
    cols.forEach(function (c, j) { svg.appendChild(sv("text", { x: L + j * cw + cw / 2, y: T - 8, "text-anchor": "middle", "class": "qcol" }, c === "ALL" ? "All regimes" : stateName(c))); });
    rows.forEach(function (r, i) {
      svg.appendChild(sv("text", { x: L - 10, y: T + i * ch + ch / 2 + 4, "text-anchor": "end", "class": "qrow2" }, r.name));
      cols.forEach(function (c, j) {
        var x = r.cells[c], g = sv("g", { "class": "qgcell", tabindex: "0", role: "button", "aria-label": r.name + ", " + (c === "ALL" ? "all regimes" : stateName(c)) + ": " + x.n + " trades; run the Monte Carlo on them" });
        var ok = x.interpretable && isNum(x.meanR), a = ok ? Math.min(1, Math.abs(x.meanR) / d.clipR) : 0, sig = !!(ok && x.ci95 && (x.ci95[0] > 0 || x.ci95[1] < 0));
        var rect = sv("rect", { x: L + j * cw + 2, y: T + i * ch + 2, width: cw - 4, height: ch - 4, rx: 6, "class": "qgrect " + (!ok ? "qg0" : x.meanR >= 0 ? "qgpos" : "qgneg") + (r.strategy === "vwap" && (c === "RANGE" || c === "ALL") ? " qgprim" : ""), "fill-opacity": ok ? (sig ? 0.1 + 0.6 * a : 0.04 + 0.12 * a).toFixed(3) : "0.07" });
        var tt = r.name + " in " + (c === "ALL" ? "all regimes" : stateName(c)) + ": n " + x.n + (isNum(x.meanR) ? ", average R " + x.meanR.toFixed(3) : "") + (x.ci95 ? ", 95% interval [" + x.ci95[0].toFixed(2) + ", " + x.ci95[1].toFixed(2) + "]" : "") + (ok ? "" : " (under " + d.minN + " trades: not read)") + ". Click to run the Monte Carlo on these trades.";
        g.appendChild(sv("title", {}, tt));
        g.appendChild(rect);
        if (ok && !sig) g.appendChild(sv("rect", { x: L + j * cw + 2, y: T + i * ch + 2, width: cw - 4, height: ch - 4, rx: 6, "class": "qghatch", fill: "url(#qhatch)" }));
        var cx = L + j * cw + cw / 2, cy = T + i * ch, dim = ok ? "" : " qgrey";
        g.appendChild(sv("text", { x: cx, y: cy + 28, "text-anchor": "middle", "class": "qgbig" + dim }, isNum(x.meanR) ? sgn(x.meanR, 2) + "R" : "n/a"));
        g.appendChild(sv("text", { x: cx, y: cy + 46, "text-anchor": "middle", "class": "qgsm" + dim }, "n " + x.n + (x.n ? " · win " + pc(x.winRate, 0) + " · PF " + (isNum(x.profitFactor) ? x.profitFactor.toFixed(2) : "n/a") : "")));
        g.appendChild(sv("text", { x: cx, y: cy + 62, "text-anchor": "middle", "class": "qgsm" + dim }, x.ci95 ? "[" + x.ci95[0].toFixed(2) + ", " + x.ci95[1].toFixed(2) + "]" : ""));
        if (!ok && x.n) g.appendChild(sv("text", { x: cx, y: cy + 78, "text-anchor": "middle", "class": "qgsm qgrey" }, "n under " + d.minN));
        function go() { goMc(r.strategy === "momentum" ? "momentum" : "grid", r.strategy, c); }
        g.addEventListener("click", go);
        g.addEventListener("keydown", function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(); } });
        svg.appendChild(g);
      });
    });
    return svg;
  }
  function drawGrid(box) {
    box3(box, G3.data, function (d) {
      var p = d.primary, read;
      if (!p.ci95 || !isNum(p.diff)) read = "no comparison could be made";
      else if (!p.interpretable) read = "RANGE has under " + d.minN + " trades: not interpreted";
      else if (p.ci95[0] <= 0 && p.ci95[1] >= 0) read = "the interval includes zero: no clear difference";
      else read = p.diff > 0 ? "the interval is above zero: the RANGE filter raised the average" : "the interval is below zero: the RANGE filter lowered the average";
      box.appendChild(h("div", { class: "qprim" }, h("div", { class: "k", text: "PRIMARY comparison (fixed before the run): VWAP reversion in RANGE minus VWAP reversion in all regimes, average R" }),
        h("div", { class: "qbig2", text: isNum(p.diff) ? sgn(p.diff, 3) + "R  " + ci2(p.ci95, 3, 1) : "n/a" }),
        h("div", { class: "s", text: "RANGE: " + p.nRange + " trades, average " + (isNum(p.meanRange) ? sgn(p.meanRange, 3) : "n/a") + "R; all regimes: " + p.nAll + " trades, average " + (isNum(p.meanAll) ? sgn(p.meanAll, 3) : "n/a") + "R. 95% interval resamples whole weeks. Reading: " + read + ". RANGE is part of 'all', so the two groups overlap." })));
      box.appendChild(h("div", { class: "relative" }, gridSvg(d)));
      box.appendChild(h("div", { class: "qlegend" }, h("span", { class: "qkey" }, h("span", { class: "qsw zhi" }), " average R above 0"), h("span", { class: "qkey" }, h("span", { class: "qsw qgnegsw" }), " average R below 0"), h("span", { class: "qkey" }, h("span", { class: "qsw qhatchsw" }), " hatched and faint: the interval spans zero, so it cannot be told apart from chance"), h("span", { class: "qkey" }, h("span", { class: "qsw zno" }), " under " + d.minN + " trades, not read"), h("span", { class: "qkey", text: "Colour is strongest at ±" + d.clipR + "R. Each cell: average R after costs, n, win rate, profit factor, 95% week-resampling interval of the average R." })));
      box.appendChild(caption("What this shows: four simple strategies (rows) split by what the market was doing when each trade started (columns, the regime of the last closed hour). Green means the average trade made money after costs, red means it lost; pale grey means too few trades to say anything, and a hatched, faint cell has an interval that spans zero, so it cannot be told apart from chance (with 20 cells, about 1 such cell is expected to look good by luck). Costs are " + d.costBpsPerSide + " bps on each side (UNVERIFIED). There is no swap charge: the three session strategies close by 20:00 UTC, but the demo fade can hold up to 8 hours overnight and its swap is not charged, so its row looks better than it would be. How to use it: look for cells that are green AND whose interval stays above zero AND have at least " + d.minN + " trades. With 20 cells, about one will look good by luck alone, so a single green cell is not a finding. Click a cell to run the Monte Carlo on exactly those trades."));
      var ul = h("ul"); d.rows.forEach(function (r) { ul.appendChild(h("li", { text: r.name + ": " + r.note })); });
      box.appendChild(h("details", { class: "qdet" }, h("summary", { text: "Strategy rules (fixed in D59)" }), ul));
      box.appendChild(note3(d));
    });
  }
  function loadGrid() {
    var seq = ++G3.seq, box = Q.grBox;
    G3.data = null; drawGrid(box);
    api("/api/quant/grid").then(function (d) { if (seq !== G3.seq) return; G3.data = d; drawGrid(box); })
      .catch(function (e) { if (seq !== G3.seq) return; G3.data = { error: "Could not load the grid: " + e.message }; drawGrid(box); });
  }
  function gridPanel() {
    var p = panel("Strategy by regime grid", "Which simple strategy works in which market mode, if any? Four fixed strategies, each split by the regime when its trades began. Click a cell to stress-test its trades with the Monte Carlo. In-sample, not proven.");
    Q.grBox = h("div"); p.appendChild(Q.grBox);
    return p;
  }

  // ---------------------------------------------------------------- the tab
  function render(host) {
    clear(host);
    host.appendChild(h("h1", { text: "Quant" }));
    host.appendChild(h("div", { class: "banner", text: "In-sample, not proven. These panels describe and stress-test; they do not predict. The research bench already tested 459 counted trials (phases 3 to 5) and found no edge; a regime table or a fan chart is context for risk and sizing, not a trading signal. Nothing here is written to the research ledger." }));
    var regBox = h("div"), mcOut = h("div");
    Q.regBox = regBox; Q.mcOut = mcOut;
    var rp = panel("Regimes", "A rule-based label for every hour: trending up, trending down, ranging or high volatility. The rules and numbers are fixed in config/quant_regime.json (decision D57) and use only information up to the hour being labelled.");
    var psel = h("select", { "aria-label": "Period", onchange: function (e) { Q.reg.period = e.target.value; loadRegime(); } });
    PERIODS.forEach(function (p) { var o = h("option", { value: p[0], text: p[1] }); if (p[0] === Q.reg.period) o.selected = true; psel.appendChild(o); });
    rp.appendChild(h("div", { class: "qctls" }, h("label", { class: "qctl" }, h("span", { class: "k", text: "Period" }), psel)));
    rp.appendChild(regBox);
    var mp = panel("Monte Carlo", "Take a list of trade results and shuffle or resample them thousands of times to see how bad a run of bad luck could get at your size. It answers: what size can I survive?");
    Q.mcCtl = mcControls();
    mp.appendChild(Q.mcCtl); mp.appendChild(pasteBox()); mp.appendChild(mcOut);
    var cp = clockPanel(), sp = sizePanel(), vp = profilePanel(), stp = studyPanel(), fp = forecastPanel(), mop = momentumPanel(), gp = gridPanel();
    Q.mcPanel = mp;
    var nav = h("div", { class: "qnav", role: "navigation", "aria-label": "Quant sections" });
    [["Session clock", cp], ["Size helper", sp], ["Volume profile", vp], ["Confluence study", stp], ["Regimes", rp], ["Regime forecast", fp], ["Momentum test", mop], ["Strategy grid", gp], ["Monte Carlo", mp]].forEach(function (x) {
      nav.appendChild(h("button", { class: "segb", text: x[0], onclick: function () { x[1].scrollIntoView({ behavior: "smooth", block: "start" }); } }));
    });
    host.appendChild(nav);
    host.appendChild(cp); host.appendChild(sp); host.appendChild(vp); host.appendChild(stp); host.appendChild(rp); host.appendChild(fp); host.appendChild(mop); host.appendChild(gp); host.appendChild(mp);
    SZB.refresh();
    api("/api/replay/info").then(function (info) { Q.info = info; loadClock(); loadProfile(); loadRegime(); loadForecast(); loadMomentum(); loadGrid(); loadMc(); })
      .catch(function (e) { host.appendChild(h("div", { class: "banner bad", text: "Could not load the window settings (" + e.message + ")." })); });
  }
  window.TradeQuant.render = render;
  window.TradeQuant.stop = function () { if (Q.timer) clearTimeout(Q.timer); Q.regSeq++; Q.mcSeq++; CK.seq++; VPS.seq++; F3.seq++; M3.seq++; G3.seq++; if (SZB) SZB.stop(); };
  window.TradeQuant.clockSvg = clockSvg;
  window.TradeQuant.sizeBox = sizeBox;
  window.TradeQuant.stateName = stateName;
  window.TradeQuant.STATES = STATES;
})();
