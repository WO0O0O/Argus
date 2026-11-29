"use strict";
// Local research terminal. Read-only. All text is inserted with textContent (never as markup).
(function () {
  var NS = "http://www.w3.org/2000/svg";
  var MAX_COMPARE = 4;
  var S = { status: null, runs: [], fams: [], selNote: "", sel: null, compare: [], detail: {}, open: {},
            sortKey: "deflatedSharpe", sortDir: -1, q: "", showArchived: false, archiveStatus: "", p4: null, p4open: {}, log: false, tab: "overview" };

  // ---------- helpers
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
  function sv(tag, attrs) {
    var e = document.createElementNS(NS, tag);
    for (var k in attrs) e.setAttribute(k, attrs[k]);
    for (var i = 2; i < arguments.length; i++) if (arguments[i]) e.appendChild(arguments[i]);
    return e;
  }
  function clear(e) { while (e.firstChild) e.removeChild(e.firstChild); return e; }
  function isNum(x) { return typeof x === "number" && isFinite(x); }
  function pct(x, d, sign) { if (!isNum(x)) return "n/a"; var s = (x * 100).toFixed(d === undefined ? 1 : d) + "%"; return sign && x > 0 ? "+" + s : s; }
  function fx(x, d) { return isNum(x) ? x.toFixed(d === undefined ? 2 : d) : "n/a"; }
  function dayIso(d) { return new Date(d * 86400000).toISOString().slice(0, 10); }
  function dsrText(x) { if (!isNum(x)) return "n/a"; var p = x * 100; return p < 0.05 ? "<0.1%" : p.toFixed(1) + "%"; }
  function retClass(x) { return isNum(x) ? (x > 0 ? "good" : x < 0 ? "badc" : "") : "faint"; }
  function api(path) {
    return fetch(path, { credentials: "same-origin" }).then(function (r) {
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.json();
    });
  }
  function trialCount() { return S.status && S.status.trials ? S.status.trials.count : null; }
  function dsrTrials() {
    return S.status && S.status.overview && S.status.overview.dsrTrials !== undefined ? S.status.overview.dsrTrials : null;
  }
  // a run row from the Phase 3 list or from the Phase 4 group (by id)
  function knownRun(id) {
    var r = S.runs.filter(function (x) { return x.id === id; })[0];
    if (r) return r;
    var fs = (S.p4 && S.p4.families) || [];
    for (var i = 0; i < fs.length; i++) for (var j = 0; j < fs[i].variants.length; j++) if (fs[i].variants[j].id === id) return fs[i].variants[j];
    return null;
  }
  function famName(f) {
    var r = S.fams.filter(function (x) { return x.family === f; })[0];
    if (!r && S.p4 && S.p4.families) r = S.p4.families.filter(function (x) { return x.family === f; })[0];
    return r ? r.name : f;
  }
  function verdictTag(v) {
    if (!v) return h("span", { class: "faint", text: "n/a" });
    return h("span", { class: "tag " + (v.indexOf("CANDIDATE") === 0 ? "CAND" : v), text: v.charAt(0) + v.slice(1).toLowerCase(),
      title: "Null: no sign of an edge. Inconclusive: some good signs but failed at least one test. Candidate: passed every pre-registered test." });
  }
  function metric(k, v, cls, title) {
    return h("div", { class: "metric", title: title || null }, h("div", { class: "k", text: k }), h("div", { class: "v num " + (cls || ""), text: v }));
  }

  // ---------- charts (thin lines, quiet grid; colour from CSS classes so light/dark both work)
  function niceTicks(lo, hi, n) {
    if (lo === hi) { hi = lo + 1; }
    var span = hi - lo, step = Math.pow(10, Math.floor(Math.log10(span / n)));
    var err = span / n / step;
    step *= err >= 7.5 ? 10 : err >= 3.5 ? 5 : err >= 1.5 ? 2 : 1;
    var out = [], t = Math.ceil(lo / step) * step;
    for (; t <= hi + step * 1e-9; t += step) out.push(+t.toPrecision(12));
    return out;
  }
  function nearestIndex(days, d) {
    var lo = 0, hi = days.length - 1;
    while (lo < hi) { var mid = (lo + hi) >> 1; if (days[mid] < d) lo = mid + 1; else hi = mid; }
    if (lo > 0 && Math.abs(days[lo - 1] - d) < Math.abs(days[lo] - d)) lo--;
    return lo;
  }
  // opts: series [{name,cls,days,vals}], height, log, fmt(v), fill, zeroTop, dd
  function lineChart(opts) {
    var W = 1000, H = opts.height || 260, L = 50, R = 8, T = 8, B = 22, wrap = h("div", { class: "relative" });
    var all = opts.series.filter(function (s) { return s.days.length; });
    if (!all.length) { wrap.appendChild(h("div", { class: "note", text: "No series recorded for this run." })); return wrap; }
    var x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity, log = !!opts.log;
    function tv(v) { return log ? Math.log(Math.max(v, 0.01)) : v; }
    all.forEach(function (s) {
      x0 = Math.min(x0, s.days[0]); x1 = Math.max(x1, s.days[s.days.length - 1]);
      s.vals.forEach(function (v) { var t = tv(v); if (t < y0) y0 = t; if (t > y1) y1 = t; });
    });
    if (opts.zeroTop) y1 = Math.max(y1, 0);
    if (y0 === y1) { y0 -= 1; y1 += 1; }
    var pad = (y1 - y0) * 0.05; y0 -= pad; if (!opts.zeroTop) y1 += pad;
    function X(d) { return L + (d - x0) / Math.max(1, x1 - x0) * (W - L - R); }
    function Y(v) { return T + (1 - (tv(v) - y0) / (y1 - y0)) * (H - T - B); }
    var svg = sv("svg", { "class": "chart", viewBox: "0 0 " + W + " " + H, role: "img" });
    niceTicks(y0, y1, 4).forEach(function (t) {
      var yy = T + (1 - (t - y0) / (y1 - y0)) * (H - T - B), val = log ? Math.exp(t) : t;
      svg.appendChild(sv("line", { "class": "gl", x1: L, x2: W - R, y1: yy, y2: yy }));
      var tx = sv("text", { x: L - 8, y: yy + 3.5, "text-anchor": "end" }); tx.textContent = opts.fmt(val); svg.appendChild(tx);
    });
    for (var y = new Date(x0 * 86400000).getUTCFullYear() + 1; ; y++) {
      var d = Date.UTC(y, 0, 1) / 86400000; if (d > x1) break;
      var lb = sv("text", { x: X(d), y: H - 6, "text-anchor": "middle" }); lb.textContent = String(y); svg.appendChild(lb);
    }
    svg.appendChild(sv("line", { "class": "axis", x1: L, x2: W - R, y1: H - B, y2: H - B }));
    all.forEach(function (s) {
      var pts = [];
      for (var i = 0; i < s.days.length; i++) pts.push(X(s.days[i]).toFixed(1) + "," + Y(s.vals[i]).toFixed(1));
      if (opts.fill && all.length === 1) {
        var base = Y(0).toFixed(1);
        svg.appendChild(sv("polygon", { "class": "f0", points: X(s.days[0]).toFixed(1) + "," + base + " " + pts.join(" ") + " " + X(s.days[s.days.length - 1]).toFixed(1) + "," + base }));
      }
      svg.appendChild(sv("polyline", { "class": "ln " + (opts.dd && all.length === 1 ? "dd" : s.cls), points: pts.join(" ") }));
    });
    var cross = sv("line", { "class": "cross", y1: T, y2: H - B, x1: -5, x2: -5 });
    svg.appendChild(cross);
    var tip = h("div", { class: "tip" }); tip.style.display = "none";
    svg.addEventListener("mousemove", function (ev) {
      var r = svg.getBoundingClientRect(), px = (ev.clientX - r.left) / r.width * W;
      if (px < L || px > W - R) { tip.style.display = "none"; return; }
      var d = x0 + (px - L) / (W - L - R) * (x1 - x0), lines = [dayIso(Math.round(d))];
      all.forEach(function (s) { var i = nearestIndex(s.days, d); lines.push((all.length > 1 ? s.name.slice(0, 26) + "  " : "") + opts.fmt(s.vals[i])); });
      cross.setAttribute("x1", px); cross.setAttribute("x2", px);
      tip.textContent = lines.join("\n"); tip.style.display = "block";
      tip.style.left = Math.min(ev.clientX - r.left + 12, r.width - 190) + "px"; tip.style.top = (ev.clientY - r.top + 8) + "px";
    });
    svg.addEventListener("mouseleave", function () { tip.style.display = "none"; cross.setAttribute("x1", -5); cross.setAttribute("x2", -5); });
    wrap.appendChild(svg); wrap.appendChild(tip);
    return wrap;
  }
  function equityChart(series, log) {
    return lineChart({ series: series, log: log, height: 260, fmt: function (v) { return v >= 1000 ? v.toFixed(0) : v.toFixed(0); } });
  }
  function ddChart(series) {
    return lineChart({ series: series, height: 150, zeroTop: true, fill: true, dd: true, fmt: function (v) { return v.toFixed(0) + "%"; } });
  }
  function seriesOf(d, cls, name) { return { name: name || d.strategyId, cls: cls, days: d.curve.days, vals: d.curve.equity }; }
  function ddSeriesOf(d, cls, name) { return { name: name || d.strategyId, cls: cls, days: d.curve.days, vals: d.curve.drawdown.map(function (v) { return -v * 100; }) }; }

  // ---------- header: market, slim status bar, shared warning banner
  function renderMarket() {
    var box = clear(document.getElementById("market")), ms = (S.status && S.status.markets) || [];
    if (!ms.length) return;
    var sel = h("select", { title: "Market. Only Bitcoin has data so far.", "aria-label": "Market" });
    ms.forEach(function (m) { var o = h("option", { value: m.id, text: m.name + (m.available ? "" : " (planned)") }); if (!m.available) o.disabled = true; sel.appendChild(o); });
    box.appendChild(sel);
  }
  function renderStatusbar() {
    var b = clear(document.getElementById("statusbar")), st = S.status;
    function item(text, cls, title) { b.appendChild(h("span", { class: "item " + (cls || ""), text: text, title: title || null })); }
    if (!st) { item("Status unavailable", "bad"); return; }
    if (st.state !== "OK") { item("Ledger check FAILED", "bad", st.failure || ""); }
    else {
      var n = trialCount(), dt = dsrTrials();
      item(n + " trials counted" + (dt === n ? "" : " (deflation uses " + (dt === null ? "?" : dt) + ")"), dt === n ? "" : "warn",
        "Every backtest is permanently recorded. Deflated statistics are corrected for this number.");
      var sealed = st.holdoutSealed;
      item(sealed ? "Final 12 months SEALED" : "CHECK! holdout not confirmed sealed", sealed ? "ok" : "bad",
        "Data from 2025-10-01 is kept untouched for one final test at the very end.");
      item(st.ledger.anchorMatch ? "Record intact" : "Record check FAILED", st.ledger.anchorMatch ? "ok" : "bad",
        st.ledger.lineCount + " ledger lines, hash-chained and anchored.");
    }
    item("Costs uncalibrated", "warn", (st.costs && st.costs.banner) || "Costs are placeholders.");
    item("No orders, no live trading", "");
  }
  // Shared banner: only appears when something is wrong; the slim status bar carries the calm facts.
  function renderBanner() {
    var b = clear(document.getElementById("sharedbanner")), st = S.status, msgs = [], bad = false;
    if (!st) { msgs.push("Status unavailable: no figure on this page can be trusted."); bad = true; }
    else {
      if (st.state !== "OK") { msgs.push("Ledger status FAILED (" + (st.failure || "unknown") + "): do not trust any ranking."); bad = true; }
      else if (!st.holdoutSealed) { msgs.push("CHECK!: the holdout is not confirmed sealed."); bad = true; }
      var dt = dsrTrials(), n = trialCount();
      if (st.overview && st.overview.liveDeflationWarning) { msgs.push(st.overview.liveDeflationWarning); bad = true; }
      if (dt === null) msgs.push("Deflated Sharpe unavailable: no analysis file.");
      else if (n !== null && dt !== n) { msgs.push("Deflated Sharpe uses " + dt + " trials but the ledger now counts " + n + ". Re-run the analysis; rankings are stale."); bad = true; }
    }
    b.className = msgs.length ? (bad ? "banner bad" : "banner") : "hidden";
    b.textContent = msgs.join(" ");
  }

  // ---------- overview
  function renderOverview() {
    var v = clear(document.getElementById("view-overview")), st = S.status;
    if (!st) { v.appendChild(h("div", { class: "banner bad", text: "Could not load status from the local server." })); return; }
    var ov = st.overview || {};
    v.appendChild(h("div", { class: "rsum" }, h("span", { class: "ntk", text: "RESEARCH " }), h("span", { text: "phases 3\u20135 (207 + 126 + 126 configs) \u00b7 ledger " + (st.ledger ? st.ledger.lineCount : "n/a") + " lines \u00b7 trials " + (st.trials ? st.trials.count : "n/a") + " \u00b7 candidates " + (ov.candidates === null || ov.candidates === undefined ? "n/a" : ov.candidates) + " \u00b7 sealed holdout " + (st.holdoutSealed ? "SEALED" : "CHECK") }),
      h("span", { class: "dim srcnote", text: " (docs/phase5/results.md)" }),
      h("span", { class: "info", title: "Phase counts are from docs/phase5/results.md; ledger and trial counts come live from /api/status. The sealed holdout (2025-10-01 to 2026-09-30) has not been read by any research.", text: "\u24d8" })));
    provenStrip(v);
    v.appendChild(h("h1", { text: ov.headlineMain || "Waiting for results" }));
    var n = dsrTrials();
    v.appendChild(h("p", { class: "lead", text: ov.nFamilies ? (ov.nFamilies + " strategy ideas, " + ov.nVariants + " variants, " + ov.runsRecorded + " backtests on Bitcoin. Every figure marked deflated is corrected for all " + (n === null ? "?" : n) + " trials counted.") : "No analysis available yet." }));
    var stats = h("div", { class: "stats" });
    function stat(k, val, s, cls) { stats.appendChild(h("div", { class: "stat" }, h("div", { class: "k", text: k }), h("div", { class: "v " + (cls || ""), text: val }), s ? h("div", { class: "s", text: s }) : null)); }
    stat("Candidates found", ov.candidates === null || ov.candidates === undefined ? "n/a" : String(ov.candidates), "passed every pre-registered test");
    if (ov.best) stat("Best deflated Sharpe", dsrText(ov.best.deflatedSharpe), famName(ov.best.strategyId.split("@")[0]) + ", best variant");
    if (ov.buyHold) stat("Buy and hold, for scale", pct(ov.buyHold.return, 0, true), "worst fall " + pct(ov.buyHold.maxDrawdown, 0) + ", since 2019");
    if (ov.dataRange) stat("Data", ov.dataRange.from.slice(0, 4) + " to " + ov.dataRange.to.slice(0, 4), "1-minute bars, ending " + ov.dataRange.to.slice(0, 10));
    v.appendChild(stats);
    if (ov.dataRange) v.appendChild(h("div", { class: "note", text: ov.dataRange.note }));
    var nArch = S.fams.filter(function (f) { return f.archived; }).length;
    v.appendChild(h("h2", { text: "Strategy ideas" }));
    if (nArch) v.appendChild(h("div", { class: "note", text: nArch + " ideas that did not pass are archived (hidden, never deleted, still counted in the " + (trialCount() === null ? "?" : trialCount()) + " trials). Pending your sign-off of the method. Show them in the Strategies tab." }));
    var rows = h("tbody");
    S.fams.filter(function (f) { return !f.archived; }).forEach(function (f) {
      var r = f.representative;
      rows.appendChild(h("tr", { class: "row", onclick: function () { S.sel = r.id; setTab("runs"); } },
        h("td", { class: "name" }, h("div", { class: "t", text: f.name })),
        h("td", null, verdictTag(r.verdict)),
        h("td", { class: "n", text: dsrText(r.deflatedSharpe) }),
        h("td", { class: "n " + retClass(r.returnRaw), text: pct(r.returnRaw, 0, true) })));
    });
    v.appendChild(h("div", { class: "tablewrap" }, h("table", null,
      h("thead", null, h("tr", null, h("th", { text: "Idea" }), h("th", { text: "Verdict" }), h("th", { class: "n", text: "Deflated Sharpe" }), h("th", { class: "n", text: "Return (raw)" }))), rows)));
    v.appendChild(h("details", null, h("summary", { text: "How to read this" }),
      h("p", { class: "note", text: "Trying many strategies guarantees some look good by luck. The deflated Sharpe is the chance a result is real after correcting for how many things were tried. Raw returns and raw Sharpe are shown for context but are not corrected, so never rank by them alone." }),
      h("p", { class: "note", text: "A strategy is a candidate only if it passes four pre-registered tests (years positive, deflated Sharpe, confidence interval, market regimes). Charts use daily closes from 2019-01-01. Starting new backtests from this page is not enabled yet." })));
  }

  // ---------- strategies (one row per idea, expandable variants)
  var COLS = [
    { k: "name", t: "Strategy", tip: "One row per idea: its best variant." },
    { k: "verdict", t: "Verdict", tip: "Pre-registered label. Only for the main cost case." },
    { k: "deflatedSharpe", t: "Deflated Sharpe", n: 1, tip: "Chance the result is real after correcting for every trial counted. The figure to trust." },
    { k: "sharpeRaw", t: "Sharpe (raw)", n: 1, tip: "Not corrected for the number of trials." },
    { k: "returnRaw", t: "Return (raw)", n: 1, tip: "Total return since 2019-01-01. Not corrected." },
    { k: "maxDrawdown", t: "Worst fall", n: 1, tip: "Largest fall from a peak, daily closes." },
    { k: "nVariants", t: "Variants", n: 1, tip: "Parameter variants tried for this idea." }
  ];
  function famVal(f, k) { return k === "name" ? f.name : k === "nVariants" ? f.nVariants : f.representative[k]; }
  function visibleFams() {
    var q = S.q.toLowerCase();
    var fs = S.fams.filter(function (f) { return (S.showArchived || !f.archived) && (!q || (f.name + " " + f.blurb + " " + f.family).toLowerCase().indexOf(q) >= 0); });
    var k = S.sortKey, d = S.sortDir;
    fs.sort(function (a, b) {
      var x = famVal(a, k), y = famVal(b, k), xn = x === null || x === undefined, yn = y === null || y === undefined;
      if (xn && yn) return 0; if (xn) return 1; if (yn) return -1;
      return (x < y ? -1 : x > y ? 1 : 0) * d;
    });
    return fs;
  }
  function renderRuns() {
    var v = clear(document.getElementById("view-runs"));
    if (!S.fams.length) { v.appendChild(h("div", { class: "banner", text: "No runs recorded yet (data/phase3/results.jsonl is missing or empty)." })); return; }
    v.appendChild(h("h1", { text: "Bench strategies (research)" }));
    v.appendChild(h("p", { class: "lead", text: "Ranked among " + (trialCount() === null ? "?" : trialCount()) + " trials counted. " + S.selNote }));
    v.appendChild(h("div", { class: "controls" },
      h("input", { type: "text", placeholder: "Search", value: S.q, "aria-label": "Search", oninput: function (e) { S.q = e.target.value; renderTable(); } }),
      (function () { var c = h("input", { type: "checkbox", onchange: function (e) { S.showArchived = e.target.checked; renderTable(); } }); c.checked = S.showArchived;
        return h("label", { class: "muted", title: S.archiveStatus }, c, " Show archived (" + S.fams.filter(function (f) { return f.archived; }).length + ")"); })()));
    v.appendChild(h("div", { class: "tablewrap", id: "tablewrap" }));
    v.appendChild(h("div", { id: "phase4box" }));
    v.appendChild(h("div", { id: "runpanel" }));
    v.appendChild(h("div", { id: "detail" }));
    renderTable(); renderDetail(); renderRunPanel(); renderPhase4();
  }

  // ---------- Phase 4 regime search: its own labelled group (data/phase4/results.jsonl)
  function renderPhase4() {
    var box = clear(document.getElementById("phase4box")), p = S.p4;
    if (!box || !p || !p.present) return;
    box.appendChild(h("h2", { text: "Phase 4 regime search" }));
    box.appendChild(h("div", { class: "note", text: p.note + " Trials counted in the ledger now: " + (p.liveTrials === null ? "?" : p.liveTrials) + ". Candidates: " + p.nCandidates + " of " + p.nConfigs + ". Verdicts: " + Object.keys(p.labels).map(function (k) { return p.labels[k] + " " + k.toLowerCase(); }).join(", ") + "." }));
    var tr = h("tr");
    ["Strategy", "Verdict", "Deflated Sharpe", "Sharpe (raw)", "Return (raw)", "Worst fall", "Variants", ""].forEach(function (t, i) { tr.appendChild(h("th", { class: i >= 2 && i <= 6 ? "n" : "", text: t })); });
    var tb = h("tbody");
    p.families.filter(function (f) { return S.showArchived || !f.archived; }).forEach(function (f) {
      var r = f.representative, open = !!S.p4open[f.family];
      var row = h("tr", { class: "row" + (S.sel === r.id ? " sel" : ""), onclick: function () { S.sel = r.id; writeHash(); renderPhase4(); renderTable(); renderDetail(); } });
      row.appendChild(h("td", { class: "name" }, h("div", { class: "t", text: f.name + (f.archived ? "  (archived)" : "") }),
        h("div", { class: "d", text: f.archived ? "Archived: " + f.archived.reason : "Best of " + f.nVariants + " regime variants: " + r.plain })));
      dataCells(row, r);
      var vc = h("td", { class: "n num" }, f.nVariants + " ");
      vc.appendChild(h("button", { class: "link", text: open ? "hide" : "show", onclick: function (e) { e.stopPropagation(); S.p4open[f.family] = !open; renderPhase4(); } }));
      row.appendChild(vc);
      row.appendChild(h("td", null, addCompareBtn(r.id)));
      tb.appendChild(row);
      if (open) f.variants.forEach(function (vr) {
        var vrow = h("tr", { class: "row var" + (S.sel === vr.id ? " sel" : ""), onclick: function () { S.sel = vr.id; writeHash(); renderPhase4(); renderTable(); renderDetail(); } });
        vrow.appendChild(h("td", { class: "name", title: vr.strategyId }, h("div", { class: "d", text: vr.plain + (vr.id === r.id ? "  (best)" : "") })));
        dataCells(vrow, vr);
        vrow.appendChild(h("td", { class: "n faint", text: "" }));
        vrow.appendChild(h("td", null, addCompareBtn(vr.id)));
        tb.appendChild(vrow);
      });
    });
    box.appendChild(h("div", { class: "tablewrap" }, h("table", null, h("thead", null, tr), tb)));
  }

  // ---------- new exploratory backtest (two-step confirm; permanent in the ledger)
  function post(path, body) {
    return fetch(path, { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json", "X-Requested-With": "trade-app" },
      body: JSON.stringify(body) }).then(function (r) { return r.json().then(function (j) { if (!r.ok) throw new Error(j.error || ("HTTP " + r.status)); return j; }); });
  }
  function renderRunPanel() {
    var box = document.getElementById("runpanel");
    if (!box) return;
    clear(box);
    api("/api/run-options").then(function (o) {
      var p = h("details", { class: "panel" }, h("summary", { text: "New exploratory backtest" }));
      box.appendChild(p);
      if (!o.enabled) { p.appendChild(h("div", { class: "note", text: o.message || "Running backtests from the page is switched off." })); return; }
      if (o.lock && o.lock.busy) p.appendChild(h("div", { class: "banner", text: o.lock.writer ? "Something is writing to the ledger right now (a backtest or the Phase 4 search). New runs are refused until it finishes." : "A page-started backtest is in progress." }));
      var fam = h("select", { "aria-label": "Strategy" }), form = h("div", { class: "controls" }), out = h("div"), inputs = {};
      Object.keys(o.families).forEach(function (k) { fam.appendChild(h("option", { value: k, text: o.families[k].label })); });
      var hyp = h("input", { type: "text", placeholder: "One-line hypothesis: what do you expect and why?", style: null, "aria-label": "Hypothesis" });
      hyp.style.minWidth = "420px";
      function buildInputs() {
        clear(form); inputs = {};
        var ps = o.families[fam.value].params;
        Object.keys(ps).forEach(function (k) {
          var r = ps[k], el;
          if (r.type === "enum") { el = h("select", { "aria-label": k }); r.values.forEach(function (x) { el.appendChild(h("option", { value: x, text: x })); }); }
          else if (r.type === "bool") { el = h("select", { "aria-label": k }, h("option", { value: "false", text: "false" }), h("option", { value: "true", text: "true" })); }
          else el = h("input", { type: "text", placeholder: k + " (" + r.min + " to " + r.max + ")", "aria-label": k, size: "14" });
          inputs[k] = { el: el, rule: r }; form.appendChild(h("label", { class: "muted" }, k + " ", el));
        });
      }
      function request() {
        var params = {};
        Object.keys(inputs).forEach(function (k) {
          var t = inputs[k].rule.type, v = inputs[k].el.value;
          params[k] = t === "int" ? (/^-?\d+$/.test(v.trim()) ? parseInt(v, 10) : v) : t === "float" ? (v.trim() === "" ? v : Number(v)) : t === "bool" ? v === "true" : v;
        });
        return { family: fam.value, params: params, hypothesis: hyp.value };
      }
      fam.addEventListener("change", buildInputs); buildInputs();
      var go = h("button", { class: "primary", text: "Review run", onclick: function () {
        clear(out);
        post("/api/run-preview", { request: request() }).then(function (pv) {
          out.appendChild(h("div", { class: "banner" }, "This is EXPLORATORY and permanent (not undoable, not hidden). Never run phase3_run.py --execute while page runs are enabled. It will be recorded in the ledger and counted as trial " + pv.trialCountAfter + " (now " + pv.trialCountNow + "). It cannot be undone or hidden. " + pv.strategyId + ", " + pv.scenario + "."));
          var run = h("button", { class: "primary", text: "Confirm and run (trial " + pv.trialCountAfter + ")", onclick: function () {
            run.disabled = true; go.disabled = true;
            post("/api/run-start", { request: request(), token: pv.token }).then(function () { out.appendChild(h("div", { class: "note", text: "Running... this can take several minutes. Keep this page open. Do not run phase3_run.py --execute while page runs are enabled." })); poll(); })
              .catch(function (e) { run.disabled = false; go.disabled = false; out.appendChild(h("div", { class: "banner bad", text: e.message })); });
          } });
          out.appendChild(run);
        }).catch(function (e) { out.appendChild(h("div", { class: "banner bad", text: e.message })); });
      } });
      function poll() {
        api("/api/run-status").then(function (j) {
          if (j.state === "running") { setTimeout(poll, 2000); return; }
          go.disabled = false; clear(out);
          if (j.state === "done") {
            out.appendChild(h("div", { class: "note", text: "Done: recorded as trial " + j.result.trialCountAfter + " (ledger line " + j.result.trialIndex + "). Reloading..." }));
            setTimeout(function () { location.reload(); }, 1500);
          } else out.appendChild(h("div", { class: "banner bad", text: j.message || "The run did not complete." }));
        });
      }
      p.appendChild(h("div", { class: "controls" }, fam, hyp)); p.appendChild(form); p.appendChild(h("div", { class: "controls" }, go)); p.appendChild(out);
      api("/api/explorations").then(function (e) {
        if (!e.explorations.length) return;
        var tb = h("tbody");
        e.explorations.forEach(function (x) {
          tb.appendChild(h("tr", { class: "row", onclick: function () { S.sel = x.id; renderDetail(); } }, h("td", { text: "#" + x.trialIndex }), h("td", { text: x.plain }), h("td", null, h("span", { class: "tag", text: "Exploratory" })),
            h("td", { class: "n num", text: dsrText(x.deflatedSharpe) }), h("td", { class: "n num", text: pct(x.returnRaw, 0, true) }), h("td", { class: "muted", text: x.hypothesis })));
        });
        p.appendChild(h("h2", { text: "Your exploratory runs" })); p.appendChild(h("div", { class: "tablewrap" }, h("table", null, tb)));
      }).catch(function () {});
    }).catch(function () {});
  }
  function addCompareBtn(id) {
    var inC = S.compare.indexOf(id) >= 0;
    return h("button", { class: "link", text: inC ? "In compare" : "+ Compare", title: "Add to the Compare tab (up to 4)", onclick: function (e) {
      e.stopPropagation();
      var i = S.compare.indexOf(id);
      if (i >= 0) S.compare.splice(i, 1);
      else if (S.compare.length >= MAX_COMPARE) { alert("Compare holds up to " + MAX_COMPARE + " runs. Remove one in the Compare tab first."); return; }
      else S.compare.push(id);
      writeHash(); renderTable();
    } });
  }
  function dataCells(tr, r, nVar) {
    tr.appendChild(h("td", null, verdictTag(r.verdict)));
    tr.appendChild(h("td", { class: "n num", text: dsrText(r.deflatedSharpe) }));
    tr.appendChild(h("td", { class: "n num faint", text: fx(r.sharpeRaw) }));
    tr.appendChild(h("td", { class: "n num " + retClass(r.returnRaw), text: pct(r.returnRaw, 0, true) }));
    tr.appendChild(h("td", { class: "n num", text: pct(r.maxDrawdown, 0) }));
  }
  function renderTable() {
    var wrap = clear(document.getElementById("tablewrap")), fs = visibleFams();
    var tr = h("tr");
    COLS.forEach(function (c) {
      tr.appendChild(h("th", { class: (c.n ? "n " : "") + (S.sortKey === c.k ? "sorted" : ""), title: c.tip, text: c.t + (S.sortKey === c.k ? (S.sortDir < 0 ? " ↓" : " ↑") : ""),
        onclick: function () { if (S.sortKey === c.k) S.sortDir = -S.sortDir; else { S.sortKey = c.k; S.sortDir = c.n ? -1 : 1; } renderTable(); } }));
    });
    tr.appendChild(h("th", { text: "" }));
    var tb = h("tbody");
    fs.forEach(function (f) {
      var r = f.representative, open = !!S.open[f.family];
      var row = h("tr", { class: "row" + (S.sel === r.id ? " sel" : ""), onclick: function () { S.sel = r.id; writeHash(); renderTable(); renderDetail(); renderPhase4(); } });
      row.appendChild(h("td", { class: "name" }, h("div", { class: "t", text: f.name + (f.archived ? "  (archived)" : "") }), h("div", { class: "d", text: f.archived ? "Archived: " + f.archived.reason : f.blurb })));
      dataCells(row, r);
      var vc = h("td", { class: "n num" }, f.nVariants + " ");
      if (f.nVariants > 1) vc.appendChild(h("button", { class: "link", text: open ? "hide" : "show", title: "Show the variants tried", onclick: function (e) { e.stopPropagation(); S.open[f.family] = !open; renderTable(); } }));
      row.appendChild(vc);
      row.appendChild(h("td", null, addCompareBtn(r.id)));
      tb.appendChild(row);
      if (open) f.variants.forEach(function (vr) {
        var vrow = h("tr", { class: "row var" + (S.sel === vr.id ? " sel" : ""), onclick: function () { S.sel = vr.id; writeHash(); renderTable(); renderDetail(); } });
        vrow.appendChild(h("td", { class: "name", title: vr.strategyId }, h("div", { class: "d", text: vr.plain + (vr.id === r.id ? "  (best)" : "") })));
        dataCells(vrow, vr);
        vrow.appendChild(h("td", { class: "n faint", text: "" }));
        vrow.appendChild(h("td", null, addCompareBtn(vr.id)));
        tb.appendChild(vrow);
      });
    });
    wrap.appendChild(h("table", null, h("thead", null, tr), tb));
  }
  function getDetail(id) {
    if (S.detail[id]) return Promise.resolve(S.detail[id]);
    return api("/api/run?id=" + encodeURIComponent(id)).then(function (d) { S.detail[id] = d; return d; });
  }
  function renderDetail() {
    var box = clear(document.getElementById("detail"));
    if (!S.sel) { box.appendChild(h("div", { class: "note", text: "Select a row to see its equity curve, drawdown and trades." })); return; }
    var want = S.sel;
    getDetail(want).then(function (d) {
      if (S.sel !== want) return;
      clear(box);
      var p = h("div", { class: "panel" });
      p.appendChild(h("h3", { text: famName(d.strategyId.split("@")[0]) }));
      p.appendChild(h("div", { class: "note", title: d.strategyId, text: d.plain + " · " + d.scenarioText + ", placeholder costs" }));
      var m = d.metrics;
      p.appendChild(h("div", { class: "metrics" },
        metric("Verdict", d.verdict ? d.verdict.charAt(0) + d.verdict.slice(1).toLowerCase() : "n/a"),
        metric("Deflated Sharpe", dsrText(m.deflatedSharpe), "", "Corrected for " + (dsrTrials() === null ? "?" : dsrTrials()) + " trials"),
        metric("Sharpe (raw)", fx(m.sharpeRaw), "faint", "Not corrected for the number of trials"),
        metric("Return (raw)", pct(m.returnRaw, 0, true), retClass(m.returnRaw), "Since 2019-01-01, not corrected"),
        metric("Worst fall", pct(m.maxDrawdown, 0)),
        metric("Trades", m.nTrades === null || m.nTrades === undefined ? "n/a" : String(m.nTrades))));
      if (!d.curve.days.length) {
        p.appendChild(h("div", { class: "banner", text: "Equity and drawdown: not recorded for this run. The engine must emit a daily-close equity series (days and equity) per run." }));
      } else {
        p.appendChild(h("h2", { text: "Growth of 100" }));
        p.appendChild(equityChart([seriesOf(d, "s0")], false));
        p.appendChild(h("h2", { text: "Fall from peak" }));
        p.appendChild(ddChart([ddSeriesOf(d, "s0")]));
        p.appendChild(h("div", { class: "note", text: d.curveNote }));
      }
      var yt = h("table"), yh = h("tr"), yr = h("tr");
      Object.keys(d.yearReturns).forEach(function (y) { yh.appendChild(h("th", { class: "n", text: y })); yr.appendChild(h("td", { class: "n num " + retClass(d.yearReturns[y]), text: pct(d.yearReturns[y], 0, true) })); });
      yt.appendChild(h("thead", null, yh)); yt.appendChild(h("tbody", null, yr));
      p.appendChild(h("h2", { text: "By year" })); p.appendChild(h("div", { class: "tablewrap" }, yt));
      if (d.costCases && d.costCases.length) {
        var ct = h("table"), cb = h("tbody");
        d.costCases.forEach(function (c) { cb.appendChild(h("tr", null, h("td", { text: c.text }), h("td", { class: "n num faint", text: fx(c.sharpeRaw) }), h("td", { class: "n num " + retClass(c.returnRaw), text: pct(c.returnRaw, 0, true) }))); });
        ct.appendChild(h("thead", null, h("tr", null, h("th", { text: "Cost case (placeholders)" }), h("th", { class: "n", text: "Sharpe (raw)" }), h("th", { class: "n", text: "Return (raw)" })))); ct.appendChild(cb);
        p.appendChild(h("h2", { text: "Sensitivity to costs" })); p.appendChild(h("div", { class: "tablewrap" }, ct));
      }
      if (d.regimes) {
        var rg = Object.keys(d.regimes).map(function (k) { return k + ": " + d.regimes[k][0] + " days, mean daily " + pct(d.regimes[k][1], 3, true); });
        p.appendChild(h("div", { class: "note", text: "Market regimes: " + rg.join(" · ") }));
      }
      if (d.gates) p.appendChild(h("div", { class: "note", text: "Pre-registered tests: " + Object.keys(d.gates).map(function (k) { return k + " " + (d.gates[k] ? "pass" : "fail"); }).join(", ") }));
      var zoomDet = h("details", null, h("summary", { text: "Equity detail: zoom to a date range" }));
      zoomDet.addEventListener("toggle", function () { if (zoomDet.open && !zoomDet.firstChild.nextSibling) zoomDet.appendChild(equityZoom(d.id, d)); });
      p.appendChild(zoomDet);
      var det = h("details", null, h("summary", { text: "Trades (" + (d.tradesTotal === null ? "n/a" : d.tradesTotal) + ")" }));
      det.addEventListener("toggle", function () { if (det.open && !det.firstChild.nextSibling) det.appendChild(tradesPanel(d.id)); });
      p.appendChild(det);
      box.appendChild(p);
    }).catch(function (e) { clear(box); box.appendChild(h("div", { class: "banner bad", text: "Could not load this run (" + e.message + ")." })); });
  }

  // ---------- compare
  function renderCompare() {
    var v = clear(document.getElementById("view-compare"));
    if (!S.fams.length) { v.appendChild(h("div", { class: "banner", text: "No runs recorded yet." })); return; }
    v.appendChild(h("h1", { text: "Compare" }));
    v.appendChild(h("p", { class: "lead", text: "Up to four ideas side by side. Each idea is its best variant, a selection among " + (trialCount() === null ? "?" : trialCount()) + " trials, so trust the deflated figure. Curves are growth of 100 from 2019-01-01, daily closes, placeholder costs." }));
    var s = h("select", { "aria-label": "Add a strategy", onchange: function (e) { var id = e.target.value; if (id && S.compare.indexOf(id) < 0 && S.compare.length < MAX_COMPARE) { S.compare.push(id); writeHash(); renderCompare(); } } });
    s.appendChild(h("option", { value: "", text: S.compare.length >= MAX_COMPARE ? "4 selected: remove one first" : "Add a strategy" }));
    var g1 = h("optgroup", { label: "Best variant of each idea" }), g2 = h("optgroup", { label: "Individual variants" });
    S.fams.filter(function (f) { return S.showArchived || !f.archived; }).forEach(function (f) {
      g1.appendChild(h("option", { value: f.representative.id, text: f.name }));
      f.variants.forEach(function (vr) { g2.appendChild(h("option", { value: vr.id, text: f.name + ": " + vr.plain })); });
    });
    var g3 = h("optgroup", { label: "Phase 4 regime search (best variant of each)" });
    ((S.p4 && S.p4.families) || []).filter(function (f) { return S.showArchived || !f.archived; }).forEach(function (f) { g3.appendChild(h("option", { value: f.representative.id, text: f.name + " (Phase 4)" })); });
    s.appendChild(g1); s.appendChild(g2); if (g3.childNodes.length) s.appendChild(g3);
    var lg = h("input", { type: "checkbox", id: "logbox", onchange: function (e) { S.log = e.target.checked; renderCompare(); } }); lg.checked = S.log;
    v.appendChild(h("div", { class: "controls" }, s, h("label", { class: "muted" }, lg, " Log scale")));
    var chosen = h("div", { class: "chosen" });
    S.compare.forEach(function (id, i) {
      var r = knownRun(id);
      var sw = h("span", { class: "sw s" + i });
      chosen.appendChild(h("span", { class: "pill" }, sw, r ? famName(r.family) + (isRep(r) ? "" : ": " + r.plain.slice(0, 40)) : id, h("button", { text: "×", title: "Remove", onclick: function () { S.compare.splice(i, 1); writeHash(); renderCompare(); } })));
    });
    v.appendChild(chosen);
    if (!S.compare.length) { v.appendChild(h("div", { class: "note", text: "Nothing selected yet. Add a strategy above, or use “+ Compare” in the Strategies tab." })); return; }
    var area = h("div"); v.appendChild(area);
    Promise.all(S.compare.map(getDetail)).then(function (ds) {
      if (S.tab !== "compare") return;
      clear(area);
      var names = ds.map(function (d) { return famName(d.strategyId.split("@")[0]); });
      var scn = {}; ds.forEach(function (d) { scn[d.scenario] = 1; });
      if (Object.keys(scn).length > 1) area.appendChild(h("div", { class: "note", text: "Cost cases differ between these runs (" + Object.keys(scn).join(", ") + "): intraday ideas are tested without overnight funding. Costs are placeholders either way." }));
      if (ds.some(function (d) { return !d.curve.days.length; })) area.appendChild(h("div", { class: "banner", text: "Some runs have no recorded equity series and are missing from the charts." }));
      var leg = h("div", { class: "legend" });
      names.forEach(function (n, i) { leg.appendChild(h("span", null, h("span", { class: "sw s" + i }), n)); });
      area.appendChild(leg);
      area.appendChild(h("h2", { text: "Growth of 100" }));
      area.appendChild(equityChart(ds.map(function (d, i) { return seriesOf(d, "s" + i, names[i]); }), S.log));
      area.appendChild(h("h2", { text: "Fall from peak" }));
      area.appendChild(ddChart(ds.map(function (d, i) { return ddSeriesOf(d, "s" + i, names[i]); })));
      area.appendChild(h("h2", { text: "Side by side" }));
      var rows = [
        ["Verdict", function (d) { return d.verdict ? d.verdict.charAt(0) + d.verdict.slice(1).toLowerCase() : "n/a"; }, null, String],
        ["Deflated Sharpe (trust this)", function (d) { return d.metrics.deflatedSharpe; }, "hi", dsrText],
        ["Sharpe (raw)", function (d) { return d.metrics.sharpeRaw; }, "hi", fx],
        ["Return (raw)", function (d) { return d.metrics.returnRaw; }, "hi", function (x) { return pct(x, 0, true); }],
        ["Worst fall", function (d) { return d.metrics.maxDrawdown; }, "lo", function (x) { return pct(x, 0); }],
        ["Trades", function (d) { return d.metrics.nTrades; }, null, function (x) { return x === null || x === undefined ? "n/a" : String(x); }]
      ];
      Object.keys(ds[0].yearReturns).forEach(function (y) { rows.push([y, function (d) { return d.yearReturns[y]; }, "hi", function (x) { return pct(x, 0, true); }]); });
      var tb = h("tbody"), hd = h("tr", null, h("th", { text: "" }));
      ds.forEach(function (d, i) { hd.appendChild(h("th", { class: "n", title: d.strategyId, text: names[i] })); });
      rows.forEach(function (rw) {
        var vals = ds.map(rw[1]), best = null;
        if (rw[2]) { var nums = vals.filter(isNum); if (nums.length > 1) best = rw[2] === "hi" ? Math.max.apply(null, nums) : Math.min.apply(null, nums); }
        var tr = h("tr", null, h("td", { class: "muted", text: rw[0] }));
        vals.forEach(function (x) { tr.appendChild(h("td", { class: "n num" + (best !== null && x === best ? " good" : ""), text: rw[3](x) })); });
        tb.appendChild(tr);
      });
      area.appendChild(h("div", { class: "tablewrap" }, h("table", null, h("thead", null, hd), tb)));
      area.appendChild(h("div", { class: "note", text: "Green marks the best value in a row. Only the deflated Sharpe row is corrected for the number of trials; a green raw figure is not evidence of skill." }));
    }).catch(function (e) { clear(area); area.appendChild(h("div", { class: "banner bad", text: "Could not load a selected run (" + e.message + ")." })); });
  }
  function isRep(r) { return S.fams.some(function (f) { return f.representative.id === r.id; }); }

  // ---------- how we test (renders docs/HOW_WE_TEST.md: headings, bullets, paragraphs; text only)
  function renderMethod() {
    var v = clear(document.getElementById("view-method"));
    v.appendChild(h("div", { class: "note", text: "Loading..." }));
    api("/api/method").then(function (j) {
      clear(v);
      var ul = null;
      String(j.text).split("\n").forEach(function (line) {
        if (/^# /.test(line)) { ul = null; v.appendChild(h("h1", { text: line.slice(2) })); }
        else if (/^## /.test(line)) { ul = null; v.appendChild(h("h2", { text: line.slice(3) })); }
        else if (/^- /.test(line)) { if (!ul) { ul = h("ul", { class: "mlist" }); v.appendChild(ul); } ul.appendChild(h("li", { text: line.slice(2) })); }
        else if (line.trim() === "") { ul = null; }
        else { ul = null; v.appendChild(h("p", { class: "lead", text: line })); }
      });
    }).catch(function (e) { clear(v); v.appendChild(h("div", { class: "banner bad", text: "Could not load the method (" + e.message + ")." })); });
  }

  // ---------- per-trade view and equity zoom (lazy, inside the run detail)
  function scatter(points, histo) {
    var W = 1000, H = 220, L = 50, R = 8, T = 8, B = 22, wrap = h("div", { class: "relative" });
    if (!points.length) { wrap.appendChild(h("div", { class: "note", text: "No trade result can be derived for this run." })); return wrap; }
    var x0 = points[0].d, x1 = points[points.length - 1].d, y0 = 0, y1 = 0;
    points.forEach(function (p) { x0 = Math.min(x0, p.d); x1 = Math.max(x1, p.d); y0 = Math.min(y0, p.p); y1 = Math.max(y1, p.p); });
    if (y0 === y1) { y0 -= 0.01; y1 += 0.01; }
    var pad = (y1 - y0) * 0.06; y0 -= pad; y1 += pad;
    function X(d) { return L + (d - x0) / Math.max(1, x1 - x0) * (W - L - R); }
    function Y(v) { return T + (1 - (v - y0) / (y1 - y0)) * (H - T - B); }
    var svg = sv("svg", { "class": "chart", viewBox: "0 0 " + W + " " + H, role: "img" });
    niceTicks(y0 * 100, y1 * 100, 4).forEach(function (t) {
      var yy = Y(t / 100); svg.appendChild(sv("line", { "class": "gl", x1: L, x2: W - R, y1: yy, y2: yy }));
      var tx = sv("text", { x: L - 8, y: yy + 3.5, "text-anchor": "end" }); tx.textContent = t.toFixed(1) + "%"; svg.appendChild(tx);
    });
    svg.appendChild(sv("line", { "class": "axis", x1: L, x2: W - R, y1: Y(0), y2: Y(0) }));
    for (var y = new Date(x0 * 86400000).getUTCFullYear() + 1; ; y++) {
      var d = Date.UTC(y, 0, 1) / 86400000; if (d > x1) break;
      var lb = sv("text", { x: X(d), y: H - 6, "text-anchor": "middle" }); lb.textContent = String(y); svg.appendChild(lb);
    }
    points.forEach(function (p) { svg.appendChild(sv("circle", { "class": p.p >= 0 ? "pp" : "pn", cx: X(p.d).toFixed(1), cy: Y(p.p).toFixed(1), r: 2.2 })); });
    wrap.appendChild(svg);
    return wrap;
  }
  function histChart(bins) {
    var W = 1000, H = 120, L = 50, R = 8, T = 6, B = 20;
    if (!bins.length) return h("div");
    var mx = 1; bins.forEach(function (b) { mx = Math.max(mx, b.n); });
    var svg = sv("svg", { "class": "chart", viewBox: "0 0 " + W + " " + H, role: "img" }), bw = (W - L - R) / bins.length;
    bins.forEach(function (b, i) {
      var hh = b.n / mx * (H - T - B);
      svg.appendChild(sv("rect", { "class": (b.from + b.to) / 2 >= 0 ? "pp" : "pn", x: (L + i * bw + 1).toFixed(1), y: (H - B - hh).toFixed(1), width: (bw - 2).toFixed(1), height: hh.toFixed(1) }));
    });
    svg.appendChild(sv("line", { "class": "axis", x1: L, x2: W - R, y1: H - B, y2: H - B }));
    var a = sv("text", { x: L, y: H - 5 }); a.textContent = (bins[0].from * 100).toFixed(1) + "%"; svg.appendChild(a);
    var z = sv("text", { x: W - R, y: H - 5, "text-anchor": "end" }); z.textContent = (bins[bins.length - 1].to * 100).toFixed(1) + "%"; svg.appendChild(z);
    return svg;
  }
  function tradesPanel(id) {
    var box = h("div", { class: "tview" }, h("div", { class: "note", text: "Loading trades..." }));
    api("/api/trades?id=" + encodeURIComponent(id)).then(function (t) {
      clear(box);
      if (!t.hasTrades) { box.appendChild(h("div", { class: "note", text: t.note })); return; }
      box.appendChild(h("div", { class: "metrics" },
        metric("Trades", String(t.tradesTotal)), metric("With a derived result", t.derivable + " of " + t.tradesTotal, "", "Only trades that are alone on every day they span"),
        metric("Winning share (isolated trades only)", pct(t.winShare, 0), "", "Selection-biased: only trades that are alone on every day they span"), metric("Median hold", fx(t.medianHours, 1) + " h"), metric("Mean size", Math.round(t.meanNotional).toLocaleString() + " USD")));
      box.appendChild(h("div", { class: "note", text: t.note }));
      box.appendChild(h("div", { class: "sub", text: "Result per trade (derived, approximate), by entry date" }));
      box.appendChild(scatter(t.chart, t.hist));
      box.appendChild(h("div", { class: "sub", text: "Distribution of derived results" }));
      box.appendChild(histChart(t.hist));
      var tt = h("table"), tb = h("tbody");
      t.table.forEach(function (r) {
        tb.appendChild(h("tr", null, h("td", { class: "mono", text: r.entry }), h("td", { class: "mono", text: r.exit }), h("td", { class: "n num", text: fx(r.hours, 1) }),
          h("td", { class: "n num", text: Math.round(r.notional).toLocaleString() }), h("td", { class: "n num " + retClass(r.pnlPct), text: r.pnlPct === null ? "n/a" : pct(r.pnlPct, 2, true) }),
          h("td", { class: "n num " + retClass(r.pnl), text: r.pnl === null ? "n/a" : Math.round(r.pnl).toLocaleString() })));
      });
      tt.appendChild(h("thead", null, h("tr", null, h("th", { text: "Entry (UTC)" }), h("th", { text: "Exit (UTC)" }), h("th", { class: "n", text: "Held (h)" }), h("th", { class: "n", text: "Size" }),
        h("th", { class: "n", text: "Result % (derived)" }), h("th", { class: "n", text: "Result (derived)" })))); tt.appendChild(tb);
      box.appendChild(h("div", { class: "note", text: t.tableNote }));
      box.appendChild(h("div", { class: "tablewrap" }, tt));
    }).catch(function (e) { clear(box); box.appendChild(h("div", { class: "banner bad", text: "Could not load trades (" + e.message + ")." })); });
    return box;
  }
  function equityZoom(id, d) {
    var box = h("div", { class: "zoom" }), area = h("div");
    var has = d && d.curve && d.curve.days.length;
    var first = has ? dayIso(d.curve.days[0]) : "2019-01-01", last = has ? dayIso(d.curve.days[d.curve.days.length - 1]) : "2025-09-29";
    var f = h("input", { type: "text", value: first, size: "11", "aria-label": "From date" }), t = h("input", { type: "text", value: last, size: "11", "aria-label": "To date" });
    function go() {
      api("/api/equity?id=" + encodeURIComponent(id) + "&from=" + encodeURIComponent(f.value.trim()) + "&to=" + encodeURIComponent(t.value.trim())).then(function (e) {
        clear(area);
        if (e.empty) { area.appendChild(h("div", { class: "note", text: e.note })); return; }
        var s = e.stats || {};
        area.appendChild(h("div", { class: "metrics" }, metric("Return in range", pct(s.ret, 1, true), retClass(s.ret)), metric("Worst fall in range", pct(s.maxDrawdown, 1)), metric("Sharpe (raw, in range)", fx(s.sharpe)), metric("Days", String(s.nDays))));
        area.appendChild(equityChart([{ name: "equity", cls: "s0", days: e.days, vals: e.equity }], false));
        area.appendChild(ddChart([{ name: "drawdown", cls: "s0", days: e.days, vals: e.drawdown.map(function (v) { return -v * 100; }) }]));
        area.appendChild(h("div", { class: "note", text: e.note + " Stored data runs " + e.first + " to " + e.last + " (2018 is warm-up)." }));
      }).catch(function (er) { clear(area); area.appendChild(h("div", { class: "banner bad", text: "Could not load that range (" + er.message + "). Use dates like 2023-01-31." })); });
    }
    box.appendChild(h("div", { class: "controls" }, h("label", { class: "muted" }, "From ", f), h("label", { class: "muted" }, "To ", t), h("button", { text: "Zoom", onclick: go }),
      h("button", { text: "Reset", onclick: function () { f.value = first; t.value = last; go(); } })));
    box.appendChild(area); go();
    return box;
  }

  // ---------- periods (a re-cut of stored equity, not a test)
  var PER = { group: "phase3", kind: "year", value: "2021", from: "2021-01-01", to: "2021-12-31" }, PER_SEQ = 0, STRIP_SEQ = 0;
  function renderPeriods() {
    var v = clear(document.getElementById("view-periods"));
    v.appendChild(h("h1", { text: "Periods" }));
    v.appendChild(h("p", { class: "lead", text: "How each strategy did inside a chosen year, market regime or date range, cut from stored daily equity. This is a re-cut for looking, not a test, and it adds no trial." }));
    var grp = h("select", { "aria-label": "Group" }), kind = h("select", { "aria-label": "Kind" }), val = h("select", { "aria-label": "Value" }),
      f = h("input", { type: "text", value: PER.from, size: "11", "aria-label": "From date" }), t = h("input", { type: "text", value: PER.to, size: "11", "aria-label": "To date" });
    [["phase3", "Phase 3 (main cost case)"], ["phase4", "Phase 4 regime search"], ["phase5", "Phase 5 conditions"]].forEach(function (o) { grp.appendChild(h("option", { value: o[0], text: o[1] })); });
    [["year", "A calendar year"], ["regime", "A market regime"], ["range", "A custom date range"]].forEach(function (o) { kind.appendChild(h("option", { value: o[0], text: o[1] })); });
    grp.value = PER.group; kind.value = PER.kind;
    var rng = h("span", { class: "muted" }, "From ", f, " to ", t);
    function fillVal() {
      clear(val);
      var opts = kind.value === "year" ? ["2019", "2020", "2021", "2022", "2023", "2024", "2025"] : ["bull", "bear", "range"];
      opts.forEach(function (o) { val.appendChild(h("option", { value: o, text: o })); });
      if (opts.indexOf(PER.value) >= 0) val.value = PER.value;
      val.style.display = kind.value === "range" ? "none" : ""; rng.style.display = kind.value === "range" ? "" : "none";
    }
    fillVal();
    var out = h("div"), detail = h("div");
    function go() {
      PER.group = grp.value; PER.kind = kind.value; PER.value = val.value; PER.from = f.value.trim(); PER.to = t.value.trim();
      var q = "group=" + PER.group + "&kind=" + PER.kind + (PER.kind === "range" ? "&from=" + encodeURIComponent(PER.from) + "&to=" + encodeURIComponent(PER.to) : "&value=" + encodeURIComponent(PER.value));
      var my = ++PER_SEQ;                                                     // a slower, older answer must never overwrite a newer one
      clear(out); clear(detail); out.appendChild(h("div", { class: "note", text: "Loading..." }));
      api("/api/periods?" + q).then(function (j) {
        if (my !== PER_SEQ) return;
        clear(out);
        out.appendChild(h("h2", { text: "Inside " + j.label }));
        out.appendChild(h("div", { class: "note", text: j.note }));
        var rows = j.rows.slice().sort(function (a, b) { return a.strategyId < b.strategyId ? -1 : a.strategyId > b.strategyId ? 1 : 0; });   // by NAME: ordering by best return invites picking the winner
        var tb = h("tbody");
        rows.forEach(function (r) {
          tb.appendChild(h("tr", { class: "row", onclick: function () {
            if (j.group === "phase5") { clear(detail); detail.appendChild(h("h3", { text: r.strategyId })); detail.appendChild(equityZoom(r.id, null)); detail.appendChild(h("details", { open: "open" }, h("summary", { text: "Trades" }), tradesPanel(r.id))); return; }
            S.sel = r.id; setTab("runs"); } }, h("td", { class: "name" }, h("div", { class: "t", text: r.strategyId }), h("div", { class: "d", text: r.plain })),
            h("td", { class: "n num " + retClass(r.ret), text: pct(r.ret, 1, true) }), h("td", { class: "n num faint", text: fx(r.sharpe) }), h("td", { class: "n num", text: pct(r.maxDrawdown, 0) }),
            h("td", { class: "n num", text: r.nTrades === null || r.nTrades === undefined ? "n/a" : String(r.nTrades) }), h("td", { class: "n num faint", text: String(r.nDays) })));
        });
        out.appendChild(h("div", { class: "tablewrap" }, h("table", null, h("thead", null, h("tr", null, h("th", { text: "Strategy" }), h("th", { class: "n", text: "Return" }), h("th", { class: "n", text: "Sharpe (raw)" }),
          h("th", { class: "n", text: "Worst fall" }), h("th", { class: "n", text: "Trades opened" }), h("th", { class: "n", text: "Days" }))), tb)));
        if (j.truncated) out.appendChild(h("div", { class: "note", text: "Showing the first rows only." }));
      }).catch(function (e) { if (my !== PER_SEQ) return; clear(out); out.appendChild(h("div", { class: "banner bad", text: "Could not compute that period (" + e.message + "). Check the dates." })); });
    }
    kind.addEventListener("change", function () { fillVal(); });
    v.appendChild(h("div", { class: "controls" }, grp, kind, val, rng, h("button", { class: "primary", text: "Show", onclick: go })));
    v.appendChild(out); v.appendChild(detail); go();
  }

  // ---------- Phase 5 conditions grid
  function cellText(c, key, f) { return c && c.present ? f(c[key]) : "none"; }
  function renderConditions() {
    var v = clear(document.getElementById("view-conditions"));
    v.appendChild(h("h1", { text: "Conditions" }));
    v.appendChild(h("p", { class: "lead", text: "Phase 5 asked: does a strategy do better if it only trades inside a declared condition (session, news window, weekday, volatility, after a big move)? Each condition is compared with a random control that is open the same share of the time, and with the unconditioned strategy." }));
    var box = h("div"); v.appendChild(box); box.appendChild(h("div", { class: "note", text: "Loading..." }));
    api("/api/conditions").then(function (j) {
      clear(box);
      box.appendChild(h("div", { class: "banner" + (j.state === "complete" ? "" : " warnbox"), text: j.message }));
      if (j.state === "complete") box.appendChild(h("p", { class: "lead", text: (j.nCandidates === 0 ? "No candidate: nothing beat both controls under the pre-registered rule. " : j.nCandidates + " candidate(s): " + j.candidates.join(", ") + ". ") + "Deflated at " + j.totalTrials + " trials." }));
      (j.integrity || []).forEach(function (w) { box.appendChild(h("div", { class: "banner bad", text: w })); });
      j.bases.forEach(function (b) {
        box.appendChild(h("h2", { text: b.name }));
        box.appendChild(h("div", { class: "note", text: b.blurb + " Unconditioned: " + cellText(b.none, "trades", String) + " trades, " + cellText(b.none, "ret", function (x) { return pct(x, 0, true); }) + " return, in the market " + cellText(b.none, "timeInMarket", function (x) { return pct(x, 0); }) + "." }));
        var tb = h("tbody");
        b.rows.forEach(function (r) {
          var c = r.cond, m = r.matched, pre = c.preliminary;
          var flag = c.underpowered ? h("span", { class: "tag", title: "Under 100 trades: untestable with this much history. Not 'no edge'.", text: "Untestable" }) : null;
          var verdict = r.beatsMatched === undefined ? h("span", { class: "faint", text: pre ? "pending" : "n/a" }) : h("span", { class: r.beatsMatched && r.beatsNone ? "good" : "faint", text: (r.beatsMatched ? "beats random" : "no") + " / " + (r.beatsNone ? "beats unconditioned" : "no") });
          tb.appendChild(h("tr", null,
            h("td", { class: "name" }, h("div", { class: "t", text: r.text }), h("div", { class: "d", text: r.condition + (c.needsSpreadCheck ? " (needs a spread check)" : "") })),
            h("td", { class: "n num", text: cellText(c, "trades", String) }), h("td", { class: "n num " + retClass(c.ret), text: cellText(c, "ret", function (x) { return pct(x, 0, true); }) }),
            h("td", { class: "n num faint", text: cellText(c, "timeInMarket", function (x) { return pct(x, 1); }) }),
            h("td", { class: "n num", title: "Funding recomputed at the 21:00 UTC rollover; percentage points of equity. Single / triple Wednesday.", text: c.fundSingle === undefined || c.fundSingle === null ? "n/a" : fx(c.fundSingle, 0) + " / " + fx(c.fundTriple, 0) }),
            h("td", { class: "n num " + retClass(m.ret), text: cellText(m, "ret", function (x) { return pct(x, 0, true); }) + " (" + cellText(m, "trades", String) + ")" }),
            h("td", { class: "n num faint", text: cellText(r.none, "ret", function (x) { return pct(x, 0, true); }) }),
            h("td", null, verdict), h("td", null, flag),
            h("td", { class: "n num faint", text: c.perm === undefined || c.perm === null ? "n/a" : fx(c.perm, 3) })));
        });
        box.appendChild(h("div", { class: "tablewrap" }, h("table", null, h("thead", null, h("tr", null, h("th", { text: "Condition" }), h("th", { class: "n", text: "Trades" }), h("th", { class: "n", text: "Return" }),
          h("th", { class: "n", text: "In market" }), h("th", { class: "n", text: "Funding-corrected return (pp)" }), h("th", { class: "n", text: "Random control (trades)" }), h("th", { class: "n", text: "Unconditioned" }),
          h("th", { text: "Beats controls?" }), h("th", { text: "" }), h("th", { class: "n", text: "Perm p" }))), tb)));
      });
      (j.notes || []).forEach(function (n) { box.appendChild(h("div", { class: "note", text: n })); });
    }).catch(function (e) { clear(box); box.appendChild(h("div", { class: "banner bad", text: "Could not load conditions (" + e.message + ")." })); });
  }

  // ---------- costs panel (read-only)
  function renderCosts() {
    var v = clear(document.getElementById("view-costs"));
    v.appendChild(h("h1", { text: "Costs" }));
    var box = h("div"); v.appendChild(box);
    api("/api/costs").then(function (c) {
      if (!c.present) { box.appendChild(h("div", { class: "banner bad", text: c.message })); return; }
      box.appendChild(h("div", { class: "banner" + (c.verified ? "" : " warnbox"), text: (c.verified ? "The active cost profile is VERIFIED." : "UNVERIFIED: the active profile is an estimate measured from your own trades, not confirmed with the broker.") + " " + c.statusNote }));
      c.profiles.forEach(function (p) {
        var panel = h("div", { class: "panel" }, h("h3", { text: p.label + "  [" + p.usedBy + "]" }),
          h("div", { class: "metrics" }, metric("Status", p.status, p.status === "VERIFIED" ? "good" : "badc"), metric("Round trip", fx(p.roundTripBps, 1) + " bps"), metric("Long funding", fx(p.fundingLongPct, 1) + "% a year")));
        if (p.note) panel.appendChild(h("div", { class: "note", text: p.note }));
        Object.keys(p.derivation).forEach(function (k) { panel.appendChild(h("div", { class: "note", text: k + ": " + p.derivation[k] })); });
        box.appendChild(panel);
      });
      box.appendChild(h("h2", { text: "Every figure and where it came from" }));
      var tb = h("tbody");
      c.figures.forEach(function (x) { tb.appendChild(h("tr", null, h("td", { class: "name" }, h("div", { class: "t", text: x.name }), h("div", { class: "d", text: x.note })), h("td", { text: x.value || "not found" }), h("td", null, h("span", { class: "tag", text: x.status })), h("td", { class: "d", text: x.kind }), h("td", { class: "mono", text: x.source }))); });
      box.appendChild(h("div", { class: "tablewrap" }, h("table", null, h("thead", null, h("tr", null, h("th", { text: "Figure" }), h("th", { text: "Value" }), h("th", { text: "Status" }), h("th", { text: "Kind" }), h("th", { text: "Source" }))), tb)));
    }).catch(function (e) { box.appendChild(h("div", { class: "banner bad", text: "Could not load costs (" + e.message + ")." })); });
  }

  // ---------- alerts panel (read-only: no control here can enable sending)
  function hbBox(title, hb) {
    var p = h("div", { class: "panel" }, h("h3", { text: title }));
    if (!hb) { p.appendChild(h("div", { class: "note", text: "Not running (no heartbeat file)." })); return p; }
    p.appendChild(h("div", { class: "metrics" }, metric("Heartbeat", hb.fresh ? "alive" : "STALE", hb.fresh ? "good" : "badc", hb.utc), metric("Age", Math.round(hb.ageSeconds) + " s"), metric("Last price", hb.lastPrice === null ? "n/a" : Math.round(hb.lastPrice).toLocaleString()), metric("Bars", String(hb.bars))));
    p.appendChild(h("div", { class: "note", text: "Armed live alerts: " + (hb.armedLive === null || hb.armedLive === undefined ? "UNKNOWN (not reported)" : hb.armedLive) + ". Live notice sender available: " + (Object.keys(hb.noticeSender || {}).some(function (k) { return hb.noticeSender[k]; }) ? "yes" : "no") + "." }));
    Object.keys(hb.modes).forEach(function (k) { p.appendChild(h("div", { class: "note", text: k + ": " + (hb.modes[k] === "sent" ? "LIVE (sends to Telegram)" : "practice mode (nothing sent)") })); });
    return p;
  }
  function renderAlerts() {
    var v = clear(document.getElementById("view-alerts"));
    v.appendChild(h("h1", { text: "Alerts" }));
    var box = h("div"); v.appendChild(box);
    api("/api/alerts").then(function (a) {
      function liveNames(hb) { return hb && hb.fresh ? Object.keys(hb.modes).filter(function (k) { return hb.modes[k] === "sent"; }) : []; }
      var names = liveNames(a.dryRun).concat(liveNames(a.live)), tradeLive = names.filter(function (n) { return n !== "briefing"; });
      var msg = a.sendingLive ? (tradeLive.length ? "LIVE TRADE ALERTS are on (" + tradeLive.join(", ") + ")" + (names.indexOf("briefing") >= 0 ? " and the briefing" : "") + ": messages are going to Telegram." :
          "Only the BRIEFING is live (information, not trade alerts): it goes to Telegram. Trade alerts are in practice mode.") :
        (a.armedLive ? "Practice mode for new alerts, BUT " + a.armedLive + " live alert(s) are still open and CLOSE / DATA STALE notices " + (a.noticeSender ? "CAN still be sent live." : "cannot be sent (no live sender): manage them in MT5.") :
          "Practice mode: no live alert is open and nothing is sent to Telegram.");
      box.appendChild(h("div", { class: "banner" + (a.sendingLive || a.armedLive ? " bad" : ""), text: msg + " " + a.note }));
      box.appendChild(hbBox("Always-on practice loop", a.dryRun));
      box.appendChild(hbBox("Live loop (terminal)", a.live));
      box.appendChild(h("div", { class: "note", text: "Strategies approved for live sending: " + a.approvedCount + "." }));
      if (a.lastBriefing) box.appendChild(h("div", { class: "note", text: "Last briefing: " + a.lastBriefing.date + " (" + a.lastBriefing.mode + ", " + a.lastBriefing.tier + "), volatility " + a.lastBriefing.vol + ", regime rules " + Object.keys(a.lastBriefing.flags).map(function (k) { return k + " " + (a.lastBriefing.flags[k] === null ? "n/a" : a.lastBriefing.flags[k] ? "yes" : "no"); }).join(", ") + "." }));
      box.appendChild(h("h2", { text: "Recent log rows" }));
      var tb = h("tbody");
      a.recent.forEach(function (r) { tb.appendChild(h("tr", null, h("td", { class: "mono", text: r.utc }), h("td", { text: r.event + (r.type ? " " + r.type : "") + (r.delivery ? " [" + r.delivery + "]" : "") }), h("td", { text: r.mode }), h("td", { class: "d", text: r.tier }), h("td", { class: "d", text: r.detail }))); });
      box.appendChild(h("div", { class: "tablewrap" }, h("table", null, h("thead", null, h("tr", null, h("th", { text: "UTC" }), h("th", { text: "Event" }), h("th", { text: "Mode" }), h("th", { text: "Evidence" }), h("th", { text: "Detail" }))), tb)));
    }).catch(function (e) { box.appendChild(h("div", { class: "banner bad", text: "Could not load alerts (" + e.message + ")." })); });
  }

  // ---------- Channels tab (SR Channel Radar): price chart with multi-timeframe channels, from the radar's state file. Read-only; alert only.
  var CH = { data: null, tfs: { "1D": true, "5D": true, "1W": true, "1M": true, "1Y": true }, min: 0, sel: null, timer: null, out: null, detail: null, symbol: "BTCUSDT" };
  var CH_SYMBOLS = [{ id: "BTCUSDT", label: "Bitcoin (BTC/USDT)" }, { id: "PAXGUSDT", label: "Gold (PAXG/USDT token)" }];     // must match app/channels.py SYMBOLS; the server rejects anything else
  var CH_TFS = ["1D", "5D", "1W", "1M", "1Y"];
  function chNum(x, d) { return isNum(x) ? x.toLocaleString(undefined, { minimumFractionDigits: d || 0, maximumFractionDigits: d || 0 }) : "n/a"; }
  function two(n) { return (n < 10 ? "0" : "") + n; }
  function chVisible(c) { return CH.tfs[c.tf] && c.score >= CH.min; }
  function renderChannels() {
    var v = clear(document.getElementById("view-channels"));
    v.appendChild(h("h1", { text: "Channels" }));
    v.appendChild(h("p", { class: "lead", text: "Support and resistance channels on 1D, 5D, 1W, 1M and 1Y candles, drawn on the live price. Pick the market in the first box (gold needs its own radar process: scripts/sr_radar.py --symbol gold). Live indicator only: no strategy study exists for gold. Alert only: this page shows what scripts/sr_radar.py writes and cannot place orders. Score tiers: WEAK under 4, MODERATE 4 to 8, STRONG 8 to 12, MAJOR 12 and above. Click a channel to see its details." }));
    var bar = h("div", { class: "controls" });
    var symSel = h("select", { "aria-label": "Market", title: "Market. Each market needs its own radar process (scripts/sr_radar.py --symbol gold). Live indicator only: no research is run on gold." });
    CH_SYMBOLS.forEach(function (m) { var o = h("option", { value: m.id, text: m.label }); if (m.id === CH.symbol) o.selected = true; symSel.appendChild(o); });
    symSel.addEventListener("change", function (e) { CH.symbol = e.target.value; CH.sel = null; CH.data = null; loadChannels(); });
    bar.appendChild(symSel);
    CH_TFS.forEach(function (tf) {
      var cb = h("input", { type: "checkbox", "aria-label": "Show " + tf, onchange: function (e) { CH.tfs[tf] = e.target.checked; drawChannels(); } });
      cb.checked = !!CH.tfs[tf];
      bar.appendChild(h("label", { class: "tfl" }, cb, h("span", { class: "sw tf" + tf }), " " + tf));
    });
    var lab = h("span", { class: "muted", text: "Min score: " + CH.min });
    var rg = h("input", { type: "range", min: "0", max: "30", step: "0.5", value: String(CH.min), "aria-label": "Minimum score",
      oninput: function (e) { CH.min = parseFloat(e.target.value); lab.textContent = "Min score: " + CH.min; drawChannels(); } });
    bar.appendChild(lab); bar.appendChild(rg);
    v.appendChild(bar);
    CH.out = h("div"); v.appendChild(CH.out);
    loadChannels();
    if (CH.timer) clearInterval(CH.timer);
    CH.timer = setInterval(function () { if (S.tab === "channels") loadChannels(); }, 15000);
  }
  function loadChannels() {
    var asked = CH.symbol;
    api("/api/channels?symbol=" + encodeURIComponent(asked)).then(function (d) { if (asked !== CH.symbol) return; CH.data = d; drawChannels(); })
      .catch(function (e) { if (CH.out) { clear(CH.out).appendChild(h("div", { class: "banner bad", text: "Could not load channels (" + e.message + ")." })); } });
  }
  function relText(c, price) {
    if (!isNum(price)) return "";
    if (price > c.top) return "price is " + ((price / c.top - 1) * 100).toFixed(2) + "% above its top (it acts as support)";
    if (price < c.bottom) return "price is " + ((1 - price / c.bottom) * 100).toFixed(2) + "% below its bottom (it acts as resistance)";
    return "price is INSIDE this channel";
  }
  function showChannelDetail(d) {
    var box = clear(CH.detail), c = d.channels.filter(function (x) { return x.id === CH.sel; })[0];
    if (!c) { box.appendChild(h("div", { class: "note", text: "No channel selected. Click a channel on the chart or in the table." })); return; }
    var now = isNum(d.priceTs) ? d.priceTs : Date.now() / 1000;
    box.appendChild(h("h3", { text: c.tf + " channel " + chNum(c.bottom, 2) + " to " + chNum(c.top, 2) }));
    box.appendChild(h("div", { class: "metrics" }, metric("Timeframe", c.tf), metric("Score", fx(c.score, 1) + " (" + c.tier + ")"), metric("Pivots in it", String(c.pivots)),
      metric("Touches", String(c.touches)), metric("Age", isNum(c.lastPivotTs) ? Math.round((now - c.lastPivotTs) / 86400) + " days" : "n/a")));
    box.appendChild(h("div", { class: "note", text: "Score = timeframe weight x pivots (max 4) = " + fx(c.base, 1) + ", plus confluence with overlapping channels from other timeframes = " + fx(c.confluence, 1) + ". Touches: candles of this timeframe that traded inside it in the loopback window when it was calculated. Age: time since the newest pivot inside it. " + relText(c, d.price) + "." }));
  }
  function channelChart(d, vis) {
    var W = 1000, H = 440, L = 70, R = 96, T = 10, B = 24, cs = d.candles;
    if (!cs.length) return h("div", { class: "note", text: "No candles in the state file yet." });
    var lo = Infinity, hi = -Infinity;
    cs.forEach(function (c) { if (c[3] < lo) lo = c[3]; if (c[2] > hi) hi = c[2]; });
    var pad = (hi - lo) * 0.08; lo -= pad; hi += pad;
    function Y(p) { return T + (1 - (p - lo) / (hi - lo)) * (H - T - B); }
    var n = cs.length, bw = (W - L - R) / n;
    function X(i) { return L + (i + 0.5) * bw; }
    var svg = sv("svg", { "class": "chart", viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": "Price chart with support and resistance channels" });
    var axisDec = (hi - lo) < 20 ? 1 : 0;
    niceTicks(lo, hi, 6).forEach(function (t) {
      var yy = Y(t);
      svg.appendChild(sv("line", { "class": "gl", x1: L, x2: W - R, y1: yy, y2: yy }));
      var tx = sv("text", { x: L - 8, y: yy + 3.5, "text-anchor": "end" }); tx.textContent = chNum(t, axisDec); svg.appendChild(tx);
    });
    cs.forEach(function (c, i) {
      if (c[0] % 86400 === 0) {
        var dt = new Date(c[0] * 1000), lb = sv("text", { x: X(i), y: H - 6, "text-anchor": "middle" });
        lb.textContent = two(dt.getUTCMonth() + 1) + "-" + two(dt.getUTCDate()); svg.appendChild(lb);
      }
    });
    vis.forEach(function (c) {                         // channels first, so candles stay readable on top
      if (c.top < lo || c.bottom > hi) return;
      var y1 = Y(Math.min(c.top, hi)), y2 = Y(Math.max(c.bottom, lo)), ht = Math.max(2, y2 - y1);
      var r = sv("rect", { "class": "chn tf" + c.tf + (CH.sel === c.id ? " sel" : ""), x: L, y: y1, width: W - L - R, height: ht, tabindex: "0", role: "button", "aria-label": c.tf + " channel, score " + fx(c.score, 1) });
      r.addEventListener("click", function () { CH.sel = c.id; drawChannels(); });
      r.addEventListener("keydown", function (e) { if (e.key === "Enter" || e.key === " ") { CH.sel = c.id; drawChannels(); } });
      svg.appendChild(r);
      var tx = sv("text", { x: W - R + 6, y: y1 + Math.min(ht, 12) / 2 + 3.5, "class": "chl" }); tx.textContent = c.tf + " " + c.tier.charAt(0) + " " + fx(c.score, 1); svg.appendChild(tx);
    });
    cs.forEach(function (c, i) {
      var up = c[4] >= c[1], x = X(i), yo = Y(c[1]), yc = Y(c[4]);
      svg.appendChild(sv("line", { "class": up ? "cu" : "cd", x1: x, x2: x, y1: Y(c[2]), y2: Y(c[3]) }));
      svg.appendChild(sv("rect", { "class": up ? "cbu" : "cbd", x: x - Math.max(0.6, bw * 0.35), y: Math.min(yo, yc), width: Math.max(1.2, bw * 0.7), height: Math.max(0.8, Math.abs(yo - yc)) }));
    });
    if (isNum(d.price) && d.price >= lo && d.price <= hi) {
      svg.appendChild(sv("line", { "class": "pl", x1: L, x2: W - R, y1: Y(d.price), y2: Y(d.price) }));
      var pt = sv("text", { x: W - R + 6, y: Y(d.price) - 4, "class": "plt" }); pt.textContent = chNum(d.price, d.decimals || 0); svg.appendChild(pt);
    }
    svg.appendChild(sv("line", { "class": "axis", x1: L, x2: W - R, y1: H - B, y2: H - B }));
    return h("div", { class: "relative" }, svg);
  }
  function drawChannels() {
    var d = CH.data, box = CH.out ? clear(CH.out) : null;
    if (!d || !box) return;
    if (!d.present) { box.appendChild(h("div", { class: "banner", text: d.message })); return; }
    if (d.symbol !== CH.symbol) return;                                            // a late answer for the market that was selected before
    var msg = d.stale ? "STALE: no update for " + Math.round(d.ageSeconds) + " s. Is scripts/sr_radar.py running in a terminal?" : "Live. Updated " + Math.round(d.ageSeconds) + " s ago (" + d.updatedUtc + ").";
    if (!d.feedOk) msg += " Feed problem: " + d.feedMessage;
    var pa = isNum(d.priceAgeSeconds) ? " Last price " + (d.priceAgeSeconds / 3600).toFixed(1) + " h old." : "";
    var suspect = d.closedOverride || d.closedPriceSuspect;
    if (suspect) msg += " FEED WARNING: the radar says the market is closed or the schedule says so, but the last price is too old for that." + pa + " " + d.marketNote;
    else if (d.marketClosed) msg += " MARKET CLOSED (not a stale feed): " + d.marketNote + pa;
    else if (d.marketNote) msg += " NOTE: " + d.marketNote;
    if (d.asia.mutedNow) msg += " ASIA window (" + two(d.asia.startHour) + ":00 to " + two(d.asia.endHour) + ":00 UTC) is active: alerts are muted. Your rule: no trading in Asia time.";
    box.appendChild(h("div", { class: "banner" + (d.stale || !d.feedOk || suspect ? " bad" : ""), text: msg }));
    var vis = d.channels.filter(chVisible).sort(function (a, b) { return b.score - a.score; });
    box.appendChild(h("div", { class: "metrics" }, metric(d.symbol + (d.unit ? " (" + d.unit + ")" : ""), chNum(d.price, 2)), metric("Channels shown", vis.length + " of " + d.channels.length), metric("Debounce", d.debounceMinutes + " min"), metric("Daily data through", isNum(d.dailyThrough) ? new Date(d.dailyThrough * 1000).toISOString().slice(0, 10) : "n/a")));
    box.appendChild(h("div", { class: "note", text: "Context: " + d.contextText }));
    box.appendChild(channelChart(d, vis));
    CH.detail = h("div", { class: "panel" }); box.appendChild(CH.detail); showChannelDetail(d);
    box.appendChild(h("h2", { text: "Channels (click a row)" }));
    var tb = h("tbody");
    vis.forEach(function (c) {
      var mid = (c.top + c.bottom) / 2, dist = isNum(d.price) ? (mid / d.price - 1) * 100 : null;
      tb.appendChild(h("tr", { class: "row" + (CH.sel === c.id ? " sel" : ""), onclick: function () { CH.sel = c.id; drawChannels(); } },
        h("td", { text: c.tf }), h("td", { text: c.tier }), h("td", { class: "n num", text: fx(c.score, 1) }), h("td", { class: "n num", text: chNum(c.bottom, 2) }), h("td", { class: "n num", text: chNum(c.top, 2) }),
        h("td", { class: "n num", text: isNum(dist) ? (dist > 0 ? "+" : "") + dist.toFixed(2) + "%" : "n/a" }), h("td", { class: "n num", text: String(c.pivots) }), h("td", { class: "n num", text: String(c.touches) })));
    });
    box.appendChild(h("div", { class: "tablewrap" }, h("table", null, h("thead", null, h("tr", null, h("th", { text: "Timeframe" }), h("th", { text: "Tier" }), h("th", { class: "n", text: "Score" }), h("th", { class: "n", text: "Bottom" }),
      h("th", { class: "n", text: "Top" }), h("th", { class: "n", text: "From price" }), h("th", { class: "n", text: "Pivots" }), h("th", { class: "n", text: "Touches" }))), tb)));
    box.appendChild(h("h2", { text: "Recent alerts" }));
    if (!d.alerts.length) box.appendChild(h("div", { class: "note", text: "None yet in this session's history." }));
    d.alerts.slice().reverse().forEach(function (a) {
      var head = a.utc + "  " + a.kind + " " + (a.direction === "long" ? "support" : a.direction === "short" ? "resistance" : "inside") + " " + a.tf + " " + a.tier + (a.muted ? "  [MUTED: Asia]" : "") + (a.late ? "  [LATE]" : "");
      box.appendChild(h("details", null, h("summary", { text: head }), h("pre", { class: "mono", text: a.text })));
    });
    box.appendChild(h("div", { class: "note", text: d.note }));
  }

  // ---------- "what is proven" strip for Overview
  function provenStrip(host) {
    var my = ++STRIP_SEQ;
    api("/api/proven").then(function (p) {
      if (my !== STRIP_SEQ || S.tab !== "overview") return;                    // a late answer must not land in a view that was re-rendered or left
      var old = host.querySelector(".strip"); if (old) host.removeChild(old);
      var s = h("div", { class: "strip" });
      p.lines.forEach(function (l) { s.appendChild(h("div", { class: "sl " + (l.bad ? "badc" : l.good ? "good" : ""), text: l.text })); });
      host.insertBefore(s, host.firstChild);
    }).catch(function () {});
  }

  // ---------- Brief tab (morning macro brief): the latest brief and the forward log. Read-only; information only, no forecast.
  function safeHttps(u) { return typeof u === "string" && u.indexOf("https://") === 0 && u.length <= 600; }
  function renderBrief() {
    var v = clear(document.getElementById("view-brief"));
    v.appendChild(h("h1", { text: "Morning macro brief" }));
    v.appendChild(h("p", { class: "lead", text: "Generated by hand with python3 -I scripts/macro_brief.py; the narrative is written by Claude Code from those files. The score is a rule-based summary of macro conditions, not a forecast. No predictive value is claimed; the table at the bottom is a forward log and its n is tiny." }));
    var box = h("div"); v.appendChild(box);
    api("/api/brief").then(function (b) {
      if (!b.present) { box.appendChild(h("div", { class: "banner", text: b.message })); drawBriefForward(box, b.forward); return; }
      box.appendChild(h("div", { class: "banner" + (b.isToday ? "" : " bad"), text: (b.isToday ? "Brief for " : "OLD brief, not today's: ") + b.date + " (data as of " + (b.asof || "n/a") + "). Score " + b.version + ": " + b.label + ", total " + (b.total > 0 ? "+" : "") + b.total + " of +-" + b.maxAbs + ", confidence " + b.confidence + ", " + b.available + " of " + b.components.length + " components available." }));
      var ps = [];
      Object.keys(b.prices).forEach(function (k) { var p = b.prices[k]; ps.push(metric(k === "BTC" ? "BTC (Binance)" : "Gold (PAXG token)", chNum(p.price, 2), retClass(p.change), "Change since the previous daily close: " + pct(p.change, 2, true))); });
      if (isNum(b.funding)) ps.push(metric("BTC funding (mean of 9)", b.funding.toExponential(2)));
      box.appendChild(h.apply(null, ["div", { class: "metrics" }].concat(ps)));
      box.appendChild(h("h2", { text: "Score components (declared rules, not tuned)" }));
      var tb = h("tbody");
      b.components.forEach(function (c) {
        tb.appendChild(h("tr", { title: c.rule }, h("td", { text: c.name }), h("td", { class: "mono", text: c.value === null ? "n/a" : String(c.value) }),
          h("td", { class: c.available ? retClass(c.mapped) : "faint", text: c.available ? (c.mapped > 0 ? "+" : "") + c.mapped : "unavailable" }), h("td", { class: "mono", text: c.as_of }), h("td", { text: c.detail })));
      });
      box.appendChild(h("div", { class: "tablewrap" }, h("table", null, h("thead", null, h("tr", null, h("th", { text: "Component" }), h("th", { text: "Value" }), h("th", { text: "Mapped" }), h("th", { text: "As of" }), h("th", { text: "Detail (hover a row for the rule)" }))), tb)));
      var evt = b.events.covered ? (b.events.today.length ? "Today: " + b.events.today.map(function (e) { return e.label + " at " + e.release_utc; }).join(", ") : "No NFP, CPI, PPI or FOMC today.") : "The event calendar does NOT cover today: check an economic calendar yourself.";
      box.appendChild(h("div", { class: "banner" + (b.events.today.length || !b.events.covered ? " bad" : ""), text: evt + (b.events.tomorrow.length ? " Tomorrow: " + b.events.tomorrow.map(function (e) { return e.label; }).join(", ") + "." : "") + " Not checked by code: GDP, retail sales, PCE, jobless claims, minutes, Fed speeches." }));
      box.appendChild(h("h2", { text: "Levels from the radar (live indicator, not an edge)" }));
      Object.keys(b.levels).forEach(function (k) {
        var r = b.levels[k];
        function lv(rows) { return rows.length ? rows.map(function (x) { return x.tf + " " + x.tier + " " + chNum(x.bottom, 2) + "-" + chNum(x.top, 2) + " (" + (x.distance_pct > 0 ? "+" : "") + x.distance_pct + "%)"; }).join("; ") : "none"; }
        box.appendChild(h("div", { class: "note", text: r.ok ? k + " at " + chNum(r.price, 2) + (r.stale ? " (STALE radar state)" : "") + ". Above: " + lv(r.above) + ". Below: " + lv(r.below) + ". Inside: " + lv(r.inside) + "." : k + ": " + r.error }));
      });
      box.appendChild(h("h2", { text: b.narrative ? "Narrative (written by Claude Code, check it against the numbers above)" : "Data summary (no narrative written yet: ask Claude Code to run the macro-brief skill)" }));
      var txt = b.narrative || b.summary;
      if (txt) box.appendChild(h("pre", { class: "mono", text: txt }));
      box.appendChild(h("h2", { text: "Articles (best ranked first; news tone is not scored)" }));
      var ul = h("ul");
      b.items.slice(0, 25).forEach(function (it) {
        var li = h("li");
        if (safeHttps(it.url)) li.appendChild(h("a", { href: it.url, target: "_blank", rel: "noopener noreferrer", text: it.title })); else li.appendChild(document.createTextNode(it.title));
        li.appendChild(h("span", { class: "faint", text: " (" + it.source + ", " + it.published_utc + (it.trusted ? ", trusted outlet" : "") + ") " + it.tags.join(", ") }));
        ul.appendChild(li);
      });
      box.appendChild(ul);
      box.appendChild(h("div", { class: "note", text: b.note + " Links are Google News redirects; publisher paywalls apply." }));
      drawBriefForward(box, b.forward);
    }).catch(function (e) { box.appendChild(h("div", { class: "banner bad", text: "Could not load the brief (" + e.message + ")." })); });
  }
  function drawBriefForward(box, f) {
    box.appendChild(h("h2", { text: "Forward log: score against the day from brief time (BTC and PAXG token)" }));
    box.appendChild(h("div", { class: "note", text: "Logged " + f.logged + " days, scored " + f.scored + ". A hit is scored on the move from the price at brief time to that UTC day close (a brief made late in the day cannot score on moves already made): BULLISH hits if it rose, BEARISH if it fell; NEUTRAL has no hit. The close-to-close figure is shown for context and is not scored. Counts are hits out of n: with this few days no percentage means anything, and no claim of predictive value is made." }));
    var cs = [];
    Object.keys(f.counts).forEach(function (lab) { Object.keys(f.counts[lab]).forEach(function (a) { var c = f.counts[lab][a]; cs.push(lab + " " + a + ": " + c.hits + " of " + c.n); }); });
    if (cs.length) box.appendChild(h("div", { class: "note", text: cs.join(" | ") }));
    var bs = Object.keys(f.base || {}).map(function (a) { return a + ": rose from brief time on " + f.base[a].up + " of " + f.base[a].n + " scored days"; });
    if (bs.length) box.appendChild(h("div", { class: "note", text: "Plain base rate (read BULLISH hits against this, not against 50%): " + bs.join(" | ") }));
    var tb = h("tbody");
    f.rows.forEach(function (r) {
      function cell(a) { var x = r[a]; return h("td", { class: "mono " + (x.hit === true ? "good" : x.hit === false ? "badc" : "faint"), text: isNum(x.ret_from_brief) ? pct(x.ret_from_brief, 2, true) + " from brief; cc " + pct(x.ret_cc, 2, true) + " (" + pct(x.max_down, 1) + " to " + pct(x.max_up, 1, true) + ")" + (x.hit === true ? " hit" : x.hit === false ? " miss" : "") : "pending" }); }
      tb.appendChild(h("tr", null, h("td", { class: "mono", text: r.date }), h("td", { text: r.label || "n/a" }), h("td", { class: "mono", text: r.total === null ? "n/a" : String(r.total) }), h("td", { text: r.confidence || "n/a" }), h("td", { class: "mono " + (r.late ? "badc" : ""), title: "Brief generated at or after 12:00 UTC is flagged LATE (still scored, from its own brief-time price)", text: (r.generated_utc ? r.generated_utc.slice(11, 16) : "n/a") + (r.late ? " LATE" : "") }), cell("BTC"), cell("GOLD_PAXG")));
    });
    box.appendChild(h("div", { class: "tablewrap" }, h("table", null, h("thead", null, h("tr", null, h("th", { text: "Date (UTC)" }), h("th", { text: "Label" }), h("th", { text: "Total" }), h("th", { text: "Confidence" }), h("th", { text: "Brief time (UTC)" }), h("th", { text: "BTC day (low to high)" }), h("th", { text: "PAXG day (low to high)" }))), tb)));
  }

  // ---------- News tab (decision D50): headlines fetched SERVER-SIDE from Google News RSS (/api/news). Every title is inserted with textContent. A story links out ONLY if its URL is https and its host is
  // news.google.com or a named outlet (the same whitelist as src/news/feed.py); the anchor gets its href through setAttribute after that check, plus target=_blank and rel=noopener noreferrer.
  var NEWS_HOSTS = ["news.google.com", "reuters.com", "bloomberg.com", "ft.com", "wsj.com", "cnbc.com", "coindesk.com", "theblock.co", "decrypt.co", "cointelegraph.com"];
  var NW = { bigNext: null, view: "front", open: null, more: {}, imp: null, impAll: [], press: null, scorer: null, sel: null, minImp: 0, secs: { btc: true, macro: true, inst: true, geo: true }, data: null, kinds: { "macro": true, "BTC": true, "institutional": true }, timer: null, out: null };
  function newsSafeUrl(u) {
    try {
      var p = new URL(u), host = p.hostname.toLowerCase();
      if (p.protocol !== "https:" || p.username || p.password) return null;
      return NEWS_HOSTS.some(function (n) { return host === n || host.slice(-(n.length + 1)) === "." + n; }) ? p.href : null;
    } catch (e) { return null; }
  }
  function newsLink(it, text) {
    var u = typeof it.url === "string" ? newsSafeUrl(it.url) : null;
    if (!u) return h("span", { text: text });
    var a = h("a", { target: "_blank", rel: "noopener noreferrer", text: text });
    a.setAttribute("href", u);
    return a;
  }
  function newsAge(m) { return !isNum(m) ? "" : m < 60 ? m + " min" : m < 2880 ? Math.round(m / 60) + " h" : Math.round(m / 1440) + " d"; }
  // News monitor (work order 8): a dense terminal-style table, TOP strip with the news pressure and its 24 h sparkline, a detail pane, keyboard 1-5 / j / k / o. Original design; textContent and createElementNS only.
  // Impact comes from /api/news-impact: MODEL JUDGEMENT, UNTESTED.
  var NW_SRC = { reuters: "RTRS", bloomberg: "BBG", "bloomberg.com": "BBG", ft: "FT", "financial times": "FT", wsj: "WSJ", "the wall street journal": "WSJ", cnbc: "CNBC", coindesk: "CDSK", "the block": "TBLK", decrypt: "DCRT", cointelegraph: "CTGP" };
  var NW_CAT = { "hack/exploit": "HCK", regulation: "REG", "macro-rates": "RTS", geopolitics: "GEO", "ETF/institutional flows": "ETF", "tech/security": "TEC", adoption: "ADP", other: "OTH" };
  var NW_FILT = [["btc", "BTC"], ["macro", "MACRO"], ["inst", "INST"], ["geo", "GEO"]];
  function nwKey(t) { return String(t || "").replace(/\s+/g, " ").trim().toLowerCase().slice(0, 200); }
  function nwImpact(it) { return NW.imp ? NW.imp[nwKey(it.title)] || null : null; }
  function nwContrib(im, ts, now) {
    if (!im || !im.direction || !isNum(im.ts)) return 0;
    var age = now - im.ts;
    if (age < -300 || age > 86400) return 0;
    return im.direction * im.magnitude * im.confidence * Math.pow(0.5, Math.max(0, age) / 21600);
  }
  function nwScore(it) { return nwContrib(nwImpact(it), 0, Date.now() / 1000); }
  function nwSection(it) {
    var im = nwImpact(it);
    if (im && (im.category === "geopolitics" || im.category === "tech/security")) return "geo";
    if (it.kinds.indexOf("institutional") >= 0 || (im && im.category === "ETF/institutional flows")) return "inst";
    if (it.kinds.indexOf("macro") >= 0) return "macro";
    return "btc";
  }
  function nwSrc(name) { var k = String(name || "").toLowerCase(); return NW_SRC[k] || k.replace(/[^a-z0-9]/g, "").slice(0, 4).toUpperCase() || "----"; }
  function nwHm(ts) { var d = new Date(ts * 1000); return two(d.getUTCHours()) + ":" + two(d.getUTCMinutes()); }
  function nwImp(im) { return !im || !im.direction ? "–" : (im.direction > 0 ? "▲" : "▼") + im.magnitude; }
  function nwPct(x) { return (x > 0 ? "+" : x < 0 ? "−" : "") + Math.abs(x * 100).toFixed(2) + "%"; }
  function nwSpark(list) {
    var now = Date.now() / 1000, pts = [], i;
    for (i = 0; i <= 24; i++) {
      var t = now - (24 - i) * 3600, sum = 0;
      list.forEach(function (x) { if (x.ts <= t) sum += nwContrib(x, 0, t); });
      pts.push(Math.max(-10, Math.min(10, sum)));
    }
    var W = 180, H = 34, y = function (v) { return (H / 2 - v / 10 * (H / 2 - 2)).toFixed(1); };
    var svg = sv("svg", { width: String(W), height: String(H), viewBox: "0 0 " + W + " " + H, class: "ntspark", role: "img", "aria-label": "News pressure, last 24 hours" });
    svg.appendChild(sv("line", { x1: "0", x2: String(W), y1: String(H / 2), y2: String(H / 2), class: "ntzero" }));
    svg.appendChild(sv("polyline", { points: pts.map(function (v, k) { return (k * W / 24).toFixed(1) + "," + y(v); }).join(" "), class: "ntline" }));
    return svg;
  }
  function nwVisible(d) {
    var minImp = NW.minImp || 0;
    return d.items.filter(function (it) {
      if (!NW.secs[nwSection(it)]) return false;
      var im = nwImpact(it);
      return !minImp || (im && im.direction && im.magnitude >= minImp);
    }).sort(function (a, b) { return b.ts - a.ts; });
  }
  function nwSelect(key) { NW.sel = key; drawNews(); }
  function nwDetail(selItem, det) {
    if (selItem) {
      var im2 = nwImpact(selItem);
      det.appendChild(h("div", { class: "ntk", text: "DETAIL" }));
      det.appendChild(h("div", { class: "ntdh", text: selItem.title }));
      det.appendChild(h("div", { class: "dim", text: (selItem.sourceName || selItem.source) + " · " + new Date(selItem.ts * 1000).toISOString().slice(0, 16).replace("T", " ") + " UTC · " + newsAge(selItem.ageMinutes) + " ago" + (selItem.trusted ? "" : " · outlet not on the trusted list") }));
      var kv = h("table", { class: "ntkv" });
      function row(k, v2, cls) { kv.appendChild(h("tr", null, h("td", { class: "ntk", text: k }), h("td", { class: cls || "", text: v2 }))); }
      if (im2) {
        row("MODEL", im2.scorer === "claude" ? "model judgement" : "keyword rules");
        row("DIRECTION", im2.direction > 0 ? "▲ bullish" : im2.direction < 0 ? "▼ bearish" : "neutral", im2.direction > 0 ? "up" : im2.direction < 0 ? "dn" : "");
        row("MAGNITUDE", im2.magnitude + " of 3");
        row("HORIZON", im2.horizon);
        row("CATEGORY", im2.category);
        row("CONFIDENCE", Number(im2.confidence).toFixed(2));
        row("REASON", im2.reason || "");
        ["1h", "4h", "24h"].forEach(function (hz) {
          var r = im2.moves && isNum(im2.moves[hz]) ? im2.moves[hz] : null;
          row("BTC +" + hz, r === null ? "not elapsed or not logged" : nwPct(r), r === null ? "dim" : r > 0 ? "up" : r < 0 ? "dn" : "");
        });
      } else row("IMPACT", "not scored yet", "dim");
      det.appendChild(kv);
      det.appendChild(h("div", { class: "ntopen" }, newsLink(selItem, "OPEN ↗")));
      det.appendChild(h("div", { class: "dim", text: "Model judgement, untested. Realised moves: Binance 1h candles, from 2026-10-01." }));
    } else det.appendChild(h("div", { class: "dim", text: "No selection." }));
    return det;
  }
  function drawNewsTable() {
    if (NW.out) NW.out.className = "ntwrap";
    var box = NW.out, d = NW.data;
    if (!box) return;
    clear(box);
    if (!d) { box.appendChild(h("div", { class: "ntmsg", text: "LOADING" })); return; }
    if (d.loading) { box.appendChild(h("div", { class: "ntmsg", text: d.message })); return; }
    if (!d.ok) { box.appendChild(h("div", { class: "ntmsg bad", text: (d.error || "No news.") + (d.detail ? " Detail: " + d.detail : "") })); return; }
    var now = Date.now() / 1000, rows = nwVisible(d);
    // function bar
    var fb = h("div", { class: "ntbar" }, h("span", { class: "ntk", text: "NEWS" }), h("button", { class: "ntf", text: "FRONT PAGE", onclick: function () { NW.view = "front"; drawNews(); } }), h("button", { class: "ntf on", text: "ALL STORIES" }), h("span", { class: "ntsep", text: "|" }));
    NW_FILT.forEach(function (f, i) {
      fb.appendChild(h("button", { class: "ntf" + (NW.secs[f[0]] ? " on" : ""), title: "Key " + (i + 1), text: (i + 1) + " " + f[1], onclick: function () { NW.secs[f[0]] = !NW.secs[f[0]]; NW.sel = null; drawNews(); } }));
    });
    fb.appendChild(h("span", { class: "ntsep", text: "|" }));
    fb.appendChild(h("button", { class: "ntf" + (NW.minImp ? " on" : ""), title: "Key 5: cycle the minimum impact (off, 1, 2, 3)", text: "5 IMPACT " + (NW.minImp ? "≥" + NW.minImp : "ALL"), onclick: function () { NW.minImp = ((NW.minImp || 0) + 1) % 4; NW.sel = null; drawNews(); } }));
    var stat = h("span", { class: "ntright" });
    if (d.stale) stat.appendChild(h("span", { class: "ntw bad", title: "NEWS STALE: " + d.warning, text: "STALE" }));
    if (d.report.failedCount > 0) stat.appendChild(h("span", { class: "ntw", title: d.report.failedCount + " of " + d.report.queries + " feeds failed: " + d.report.failed.join(", ") + ". The stories from the other feeds are shown.", text: d.report.failedCount + "/" + d.report.queries + " FEEDS" }));
    if (NW.scorer && NW.scorer.mode !== "claude") stat.appendChild(h("span", { class: "ntw", title: "Keyword-rule fallback is scoring" + (NW.scorer.reason ? ": " + NW.scorer.reason : "") + ". The claude CLI is not scoring right now.", text: "RULES" }));
    stat.appendChild(h("span", { class: "info ntinfo", title: d.label + " Impact is a model judgement of the likely BTC effect (a language model via the local claude CLI, or keyword rules as a fallback): untested, not a signal. Tags are keyword rules, not an assessment of importance. Links open in a new tab. j/k move, o opens.", text: "ⓘ" }));
    fb.appendChild(stat);
    box.appendChild(fb);
    // TOP strip, news pressure, sparkline
    var top = h("div", { class: "nttop" }), left = h("div", { class: "nttopl" });
    var ranked = rows.filter(function (it) { return nwScore(it) !== 0; }).sort(function (a, b) { return Math.abs(nwScore(b)) - Math.abs(nwScore(a)); }).slice(0, 3);
    left.appendChild(h("div", { class: "ntk", text: "TOP" }));
    if (!ranked.length) left.appendChild(h("div", { class: "nttl dim", text: "no scored stories (the news-impact worker starts with trade.sh)" }));
    ranked.forEach(function (it) {
      var im = nwImpact(it);
      left.appendChild(h("div", { class: "nttl", title: it.title, onclick: function () { nwSelect(nwKey(it.title)); } }, h("span", { class: im.direction > 0 ? "up" : "dn", text: nwImp(im) + " " }), h("span", { class: "ntk", text: (NW_CAT[im.category] || "OTH") + " " }), h("span", { text: it.title })));
    });
    top.appendChild(left);
    var ps = NW.press, pbox = h("div", { class: "ntpres" }, h("div", { class: "ntk", text: "NEWS PRES" }),
      h("div", { class: "ntbig " + (ps > 0 ? "up" : ps < 0 ? "dn" : ""), text: isNum(ps) ? (ps > 0 ? "+" : ps < 0 ? "−" : "") + Math.abs(ps).toFixed(1) : "n/a" }), nwSpark(NW.impAll || []),
      h("div", { class: "dim", text: "24h · ±10 · untested" }));
    top.appendChild(pbox);
    box.appendChild(top);
    // table + detail
    var keys = rows.map(function (it) { return nwKey(it.title); });
    if (NW.sel === null || keys.indexOf(NW.sel) < 0) NW.sel = keys[0] || null;
    var tbody = h("tbody"), selItem = null;
    rows.forEach(function (it) {
      var im = nwImpact(it), key = nwKey(it.title), sel = key === NW.sel;
      if (sel) selItem = it;
      var tr = h("tr", { class: "ntr" + (sel ? " sel" : "") + (it.ageMinutes < 15 ? " fresh" : ""), "data-k": key, onclick: function () { nwSelect(key); } },
        h("td", { class: "tm", text: nwHm(it.ts) }), h("td", { class: "sr", title: it.sourceName || it.source, text: it.sourceName || it.source }), h("td", { class: "ip " + (im && im.direction > 0 ? "up" : im && im.direction < 0 ? "dn" : "dim"), text: nwImp(im) }),
        h("td", { class: "ct", text: im ? NW_CAT[im.category] || "OTH" : "–" }), h("td", { class: "hl", title: it.title, text: it.title }));
      tbody.appendChild(tr);
    });
    var tbl = h("table", { class: "nttable" }, h("thead", null, h("tr", null, h("th", { text: "TIME" }), h("th", { text: "SRC" }), h("th", { text: "IMP" }), h("th", { text: "CAT" }), h("th", { text: "HEADLINE" }))), tbody);
    var wrap = h("div", { class: "ntrows" }, tbl);
    if (!rows.length) wrap.appendChild(h("div", { class: "ntmsg", text: "NO STORIES MATCH THE FILTERS" }));
    var det = nwDetail(selItem, h("div", { class: "ntdet" }));
    box.appendChild(h("div", { class: "ntmain" }, wrap, det));
    var cur = tbody.querySelector("tr.sel");
    if (cur && cur.scrollIntoView) cur.scrollIntoView({ block: "nearest" });
  }
  // ---------- News front page (work order 9 insert): top stories ranked by importance x recency, a Latest strip, six sections, a click-to-open drawer. Same data as the table; text only.
  var NW_SECS = [["macro", "Macro & rates"], ["btc", "Bitcoin"], ["inst", "Institutional & ETFs"], ["geo", "Geopolitics"], ["hack", "Hacks & security"], ["reg", "Regulation"]];
  var NW_CATN = { "hack/exploit": "Hack", regulation: "Regulation", "macro-rates": "Macro & rates", geopolitics: "Geopolitics", "ETF/institutional flows": "ETF flows", "tech/security": "Tech & security", adoption: "Adoption", other: "Other" };
  function nwSec2(it) {
    var im = nwImpact(it), c = im ? im.category : "", tg = it.tags || [];
    if (c === "hack/exploit" || c === "tech/security") return "hack";
    if (c === "regulation" || tg.indexOf("regulation") >= 0) return "reg";
    if (c === "geopolitics" || tg.indexOf("geopolitics") >= 0 || tg.indexOf("tariffs") >= 0) return "geo";
    if (c === "ETF/institutional flows" || it.kinds.indexOf("institutional") >= 0) return "inst";
    if (c === "macro-rates" || it.kinds.indexOf("macro") >= 0) return "macro";
    return "btc";
  }
  // Importance = magnitude x confidence x 0.5^(age_h/3), x 1.15 for a macro or institutional story. Unscored stories get a low default (0.3 x 0.5). Not a prediction: an ordering for reading.
  function nwImportance(it) {
    var im = nwImpact(it), ageH = Math.max(0, it.ageMinutes || 0) / 60;
    var base = im ? Math.max(0.1, im.magnitude) * (isNum(im.confidence) ? im.confidence : 0.5) : 0.15;
    var boost = it.kinds.indexOf("macro") >= 0 || it.kinds.indexOf("institutional") >= 0 ? 1.15 : 1;
    return base * Math.pow(0.5, ageH / 3) * boost;
  }
  function nwAgo(m) { return !isNum(m) ? "" : m < 1 ? "just now" : newsAge(m) + " ago"; }
  function nwImpactLabel(it) {
    var im = nwImpact(it);
    if (!im) return h("span", { class: "nfimp dim", text: "Not scored yet" });
    var d = im.direction, word = d > 0 ? "▲ Bullish" : d < 0 ? "▼ Bearish" : "● Neutral";
    return h("span", { class: "nfimp " + (d > 0 ? "up" : d < 0 ? "dn" : "dim"), text: word + (d ? " · " + im.magnitude : "") + " · " + (NW_CATN[im.category] || "Other") });
  }
  function nwMeta(it) {
    return h("div", { class: "nfmeta" }, h("span", { class: "nfsrc", text: it.sourceName || it.source }), h("span", { class: "dim", text: " · " + nwAgo(it.ageMinutes) + " · " }), nwImpactLabel(it));
  }
  function nwStory(it, cls) {
    var im = nwImpact(it), key = nwKey(it.title);
    var hd = h("div", { class: "nfhead", role: "button", tabindex: "0", title: "Open details", text: it.title, onclick: function () { NW.open = key; drawNews(); },
      onkeydown: function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); NW.open = key; drawNews(); } } });
    var box = h("article", { class: "nfstory " + (cls || "") }, hd, nwMeta(it));
    if (cls === "lead" && im && im.reason) box.appendChild(h("div", { class: "nfreason", text: im.reason }));
    return box;
  }
  function nwDrawer(d) {
    var it = NW.open ? d.items.filter(function (x) { return nwKey(x.title) === NW.open; })[0] : null;
    if (!it) return null;
    var dr = h("aside", { class: "nfdrawer", "aria-label": "Story details" });
    dr.appendChild(h("button", { class: "ntf nfclose", text: "Close (Esc)", onclick: function () { NW.open = null; drawNews(); } }));
    dr.appendChild(nwDetail(it, h("div", { class: "nfdet" })));
    return dr;
  }
  // BIG NEWS strip (D56a): stories flagged big in the last 24 h, each with the reason in words, plus the next scheduled CPI/FOMC release. Descriptive history, not a signal.
  function nwUntil(ts) {
    var m = Math.round((ts - Date.now() / 1000) / 60);
    if (m < 60) return "in " + Math.max(m, 0) + " min";
    if (m < 2880) return "in " + Math.floor(m / 60) + " h " + (m % 60) + " min";
    return "in " + Math.floor(m / 1440) + " days";
  }
  function nwBigStrip() {
    var now = Date.now() / 1000, strip = h("section", { class: "nfbig", "aria-label": "Big news" });
    strip.appendChild(h("div", { class: "nfsech", text: "BIG NEWS · LAST 24 H" }));
    var list = (NW.impAll || []).filter(function (s) { return s.big && s.clusterLead !== false && isNum(s.ts) && now - s.ts <= 86400; }).sort(function (a, b) { return b.ts - a.ts; });     // D58: one row per event (the lead story of a cluster)
    if (!NW.imp) strip.appendChild(h("div", { class: "dim nfbigrow", text: "Loading…" }));
    else if (!list.length) strip.appendChild(h("div", { class: "dim nfbigrow", text: "No big story in the last 24 hours. Big = rated magnitude 3, or the scheduled CPI/FOMC release itself." }));
    list.forEach(function (s) {
      var arrow = s.direction > 0 ? "▲" : s.direction < 0 ? "▼" : "◆";
      var row = h("div", { class: "nfbigrow", role: "button", tabindex: "0", onclick: function () { NW.open = nwKey(s.title); drawNews(); }, onkeydown: function (e) { if (e.key === "Enter") { NW.open = nwKey(s.title); drawNews(); } } },
        h("span", { class: "mono dim nflt", text: nwHm(s.ts) }), h("span", { class: "nfbigdir " + (s.direction > 0 ? "up" : s.direction < 0 ? "dn" : "dim"), text: arrow }), h("span", { class: "nfbigt", title: s.title, text: s.title }),
        s.clusterMore > 0 ? h("span", { class: "nfbigmore", title: "Other outlets reporting the same event: " + (s.clusterSources || []).join(", ") + (s.clusterMore > (s.clusterSources || []).length ? " and others" : ""), text: "+" + s.clusterMore + " more source" + (s.clusterMore > 1 ? "s" : "") }) : null);
      var why = h("div", { class: "nfbigwhy", text: "Why big: " + (s.bigReason || "flagged big") + (s.bigNote ? " · " + s.bigNote : "") });
      strip.appendChild(row); strip.appendChild(why);
    });
    var nx = NW.bigNext;
    if (nx && isNum(nx.ts)) strip.appendChild(h("div", { class: "nfbignext", title: "Release times from the BLS and Federal Reserve calendars (config/macro_blackouts.csv). Historically about 5 to 6 times the normal chance of a 2 sigma move in the next hour; the direction is not predictable.",
      text: "Next scheduled: " + nx.kind + " · " + new Date(nx.ts * 1000).toISOString().slice(0, 16).replace("T", " ") + " UTC (" + nwUntil(nx.ts) + ")" }));
    strip.appendChild(h("div", { class: "dim nfbigfoot", text: "Descriptive history, not a tested signal. Markers for these stories are on the Chart tab (Markers: Big only)." }));
    return strip;
  }
  function drawNewsFront() {
    var box = NW.out, d = NW.data;
    var all = d.items.slice(), win = all.filter(function (it) { return (it.ageMinutes || 0) <= 720; }), span = "12 h";
    if (win.length < 4) { win = all.filter(function (it) { return (it.ageMinutes || 0) <= 1440; }); span = "24 h"; }
    var ranked = win.slice().sort(function (a, b) { return nwImportance(b) - nwImportance(a); });
    var lead = ranked[0] || null, second = ranked.slice(1, 4), shown = {};
    [lead].concat(second).forEach(function (it) { if (it) shown[nwKey(it.title)] = true; });
    var bar = h("div", { class: "nfbar" }, h("span", { class: "ntk", text: "NEWS" }),
      h("button", { class: "ntf on", text: "FRONT PAGE" }), h("button", { class: "ntf", text: "ALL STORIES", onclick: function () { NW.view = "table"; NW.open = null; drawNews(); } }));
    var stat = h("span", { class: "ntright" });
    if (d.stale) stat.appendChild(h("span", { class: "ntw bad", title: "NEWS STALE: " + d.warning, text: "STALE" }));
    if (d.report.failedCount > 0) stat.appendChild(h("span", { class: "ntw", title: d.report.failedCount + " of " + d.report.queries + " feeds failed: " + d.report.failed.join(", ") + ". The stories from the other feeds are shown.", text: d.report.failedCount + "/" + d.report.queries + " FEEDS" }));
    if (NW.scorer && NW.scorer.mode !== "claude") stat.appendChild(h("span", { class: "ntw", title: "Keyword-rule fallback is scoring" + (NW.scorer.reason ? ": " + NW.scorer.reason : "") + ". The claude CLI is not scoring right now.", text: "RULES" }));
    stat.appendChild(h("span", { class: "info ntinfo", title: d.label + " Top stories are ordered by magnitude x confidence x 0.5^(age in hours / 3), with a small boost for macro and institutional stories, over the last " + span + ". That is a reading order, not a forecast. Impact is a model judgement of the likely BTC effect (or keyword rules as a fallback): untested, not a signal. Sections are keyword and category rules. A story appears in one section only; stories shown on top are not repeated below. Links open in a new tab from the details drawer.", text: "ⓘ" }));
    bar.appendChild(stat); box.appendChild(bar);
    box.appendChild(nwBigStrip());
    // top stories + pressure
    var top = h("div", { class: "nftop" }), ts = h("div", { class: "nftops" });
    ts.appendChild(h("div", { class: "nfsech", text: "TOP STORIES · LAST " + span.toUpperCase() }));
    if (!lead) ts.appendChild(h("div", { class: "ntmsg", text: "No stories in the window." }));
    else {
      var row = h("div", { class: "nftopgrid" }, nwStory(lead, "lead"));
      var sec = h("div", { class: "nfsecond" }); second.forEach(function (it) { sec.appendChild(nwStory(it, "second")); });
      row.appendChild(sec); ts.appendChild(row);
    }
    top.appendChild(ts);
    var ps = NW.press;
    top.appendChild(h("div", { class: "nfpress" }, h("div", { class: "nfsech", text: "NEWS PRESSURE" }),
      h("div", { class: "nfnum mono " + (ps > 0 ? "up" : ps < 0 ? "dn" : ""), text: isNum(ps) ? (ps > 0 ? "+" : ps < 0 ? "−" : "") + Math.abs(ps).toFixed(1) : "n/a" }), nwSpark(NW.impAll || []), h("div", { class: "dim", text: "24 h · scale ±10 · untested" })));
    box.appendChild(top);
    // latest strip
    var latest = all.slice().sort(function (a, b) { return b.ts - a.ts; }).slice(0, 8), ls = h("div", { class: "nflatest" });
    latest.forEach(function (it) {
      ls.appendChild(h("div", { class: "nflrow", role: "button", tabindex: "0", onclick: function () { NW.open = nwKey(it.title); drawNews(); }, onkeydown: function (e) { if (e.key === "Enter") { NW.open = nwKey(it.title); drawNews(); } } },
        h("span", { class: "mono dim nflt", text: nwHm(it.ts) }), h("span", { class: "nflsrc", text: it.sourceName || it.source }), h("span", { class: "nflh", title: it.title, text: it.title })));
    });
    box.appendChild(h("div", { class: "nfsech", text: "LATEST" })); box.appendChild(ls);
    // sections
    var by = {}; NW_SECS.forEach(function (s) { by[s[0]] = []; });
    all.forEach(function (it) { if (!shown[nwKey(it.title)] && (it.ageMinutes || 0) <= 1440) by[nwSec2(it)].push(it); });
    NW_SECS.forEach(function (s) {
      var list = by[s[0]].sort(function (a, b) { return nwImportance(b) - nwImportance(a); });
      var sec = h("section", { class: "nfsec nfs-" + s[0] }, h("div", { class: "nfsech nfsecth", text: s[1].toUpperCase() }, h("span", { class: "dim", text: "  " + list.length })));
      var grid = h("div", { class: "nfgrid" });
      if (!list.length) grid.appendChild(h("div", { class: "dim", text: "Nothing in the last 24 h." }));
      var cap = NW.more[s[0]] ? list.length : 6;
      list.slice(0, cap).forEach(function (it) { grid.appendChild(nwStory(it, "")); });
      sec.appendChild(grid);
      if (list.length > 6) sec.appendChild(h("button", { class: "ntf nfmore", text: NW.more[s[0]] ? "Show fewer" : "More (" + (list.length - 6) + ")", onclick: function () { NW.more[s[0]] = !NW.more[s[0]]; drawNews(); } }));
      box.appendChild(sec);
    });
    var dr = nwDrawer(d); if (dr) box.appendChild(dr);
  }
  function drawNews() {
    var box = NW.out, d = NW.data;
    if (!box) return;
    if (NW.view === "table" || !d || d.loading || !d.ok) { drawNewsTable(); return; }
    clear(box); box.className = "ntwrap nffront"; drawNewsFront();
  }
  function nwKeys(ev) {
    if (S.tab === "news" && ev.key === "Escape" && NW.open) { NW.open = null; drawNews(); return; }
    if (NW.view !== "table") return;
    if (S.tab !== "news" || !NW.data || !NW.data.ok || ev.ctrlKey || ev.metaKey || ev.altKey) return;
    var tg = ev.target && ev.target.tagName;
    if (tg === "INPUT" || tg === "TEXTAREA" || tg === "SELECT") return;
    var k = ev.key;
    if (k >= "1" && k <= "4") { var f = NW_FILT[parseInt(k, 10) - 1][0]; NW.secs[f] = !NW.secs[f]; NW.sel = null; drawNews(); }
    else if (k === "5") { NW.minImp = ((NW.minImp || 0) + 1) % 4; NW.sel = null; drawNews(); }
    else if (k === "j" || k === "k") {
      var keys = nwVisible(NW.data).map(function (it) { return nwKey(it.title); }), i = keys.indexOf(NW.sel);
      i = k === "j" ? Math.min(keys.length - 1, i + 1) : Math.max(0, i - 1);
      if (keys.length) { NW.sel = keys[i]; drawNews(); ev.preventDefault(); }
    } else if (k === "o") {
      var it = NW.data.items.filter(function (x) { return nwKey(x.title) === NW.sel; })[0], a = document.querySelector(".ntopen a");
      if (it && a) a.click();
    }
  }
  document.addEventListener("keydown", nwKeys);
  function loadNews() {
    api("/api/news-impact").then(function (j) {
      NW.imp = {}; NW.impAll = []; NW.press = null; NW.scorer = null;
      if (j && j.ok) { j.stories.forEach(function (x) { NW.imp[nwKey(x.title)] = x; }); NW.impAll = j.stories; NW.press = j.pressure.score; NW.scorer = j.scorer; NW.bigNext = j.bigNext || null; }
      drawNews();
    }).catch(function () {});
    api("/api/news").then(function (d) {
      NW.data = d; drawNews();
      if (d.loading && S.tab === "news") setTimeout(function () { if (S.tab === "news") loadNews(); }, 5000);
    }).catch(function (e) { NW.data = { ok: false, error: "Could not load the news (" + e.message + ")." }; drawNews(); });
  }
  function renderNews() {
    var v = clear(document.getElementById("view-news"));
    NW.out = h("div", { class: "ntwrap" }); v.appendChild(NW.out);
    drawNews(); loadNews();
    if (NW.timer) clearInterval(NW.timer);
    NW.timer = setInterval(function () { if (S.tab === "news") loadNews(); }, 60000);
  }

  // ---------- Chart tab (home): TradingView Lightweight Charts (vendored, /vendor/lightweight-charts.js). LIVE DISPLAY ONLY (decision D46): candles come from the app's own /api/candles; nothing here is research.
  // OVERLAY HOOK: any module can call TradeChart.setOverlay(name, levels) with levels = [{label, top, bottom (optional), kind: "support" | "resistance" | "inside" | "level"}]; a future source can plug in here (GEX uses its own price lines and right-edge profile since D52).
  var CT = { ni: { data: null, on: true, min: 0 }, rel: { data: null, on: true }, relByTime: {}, niPlug: null, niTip: null, niByTime: {}, tfSec: 0, regOn: true, panelW: 340, panelOff: false, wrap: null, panelBtn: null, sym: "BTCUSDT", tf: "15m", ema: true, rsi: false, vol: true, tfs: { "1D": true, "5D": true, "1W": true, "1M": true, "1Y": true }, minTier: 0, chart: null, candleS: null, volS: null, e50: null, e200: null, rsiS: null,
             zones: null, candles: [], radar: null, brief: null, timers: [], warn: null, side: null, legend: null, box: null, overlays: {}, lastKey: "", gex: { on: false, days: "30", data: null, err: "" }, sec: null, news: null, reach: null, gexLines: [], gexProfile: [], press: { on: false, data: null }, reg: { on: false, data: null, band: null }, prS: null, auto: true, zoneCbs: {}, autoBtn: null, autoLabel: null, autoTimer: null };
  CT.vp = { on: false, days: 5, data: null, scores: {}, seq: 0, lastZq: "", err: "" };         // Q2 (D58): volume profile overlay and the confluence score of each visible zone
  CT.clk = { data: null, err: "" };                                                          // Q2 (D58): the small session clock in the side panel
  var CT_SYMS_ALL = [{ id: "BTCUSDT", label: "BTC" },{ id: "PAXGUSDT", label: "Gold (PAXG)" }];
  var CT_SYMS = CT_SYMS_ALL.slice(0, 1);                       // BTC first (the owner, 2026-11-25): gold stays in the code path, add CT_SYMS_ALL[1] back to show it
  // Drawing tools (vendored lightweight-charts-drawing 0.9.0, MIT, D47). Drawings are saved in localStorage per symbol; every storage call is wrapped, a failure only means nothing is saved.
  var CT_TOOLS = [{ id: "horizontal-line", label: "Horizontal line", short: "H-line" }, { id: "ray", label: "Ray", short: "Ray" }, { id: "trend-line", label: "Trend line", short: "Trend" }, { id: "rectangle", label: "Zone", short: "Zone" },
                  { id: "fib-retracement", label: "Fib retracement", short: "Fib" }, { id: "text", label: "Text", short: "Text" }];
  function ctStoreKey(sym) { return "trade.drawings." + sym; }
  function ctSaveDrawings() {
    if (!CT.dm || CT.dmLoading) return;
    try { window.localStorage.setItem(ctStoreKey(CT.sym), CT.dm.exportJSON()); } catch (e) {}
  }
  function ctLoadDrawings() {
    if (!CT.dm) return;
    CT.dmLoading = true;
    try { CT.dm.clear(); var raw = window.localStorage.getItem(ctStoreKey(CT.sym)); if (raw && raw.length < 2000000) CT.dm.importJSON(raw); } catch (e) {}
    CT.dmLoading = false;
  }
  var CT_TFLIST = ["1m", "5m", "15m", "1h", "4h", "1d"];
  var CT_TFS_ALL = ["1D", "5D", "1W", "1M", "1Y"];
  var TIER_RANK = { WEAK: 0, MODERATE: 1, STRONG: 2, MAJOR: 3 };
  var ZONE_RGB = { support: "15,138,95", resistance: "210,59,59", inside: "180,83,9", level: "79,70,229", gexflip: "217,119,6", gexcall: "37,99,235", gexput: "147,51,234", gexstrike: "107,114,128" };
  function ctDark() { return !!(window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches); }
  function setOverlay(name, levels) { CT.overlays[name] = Array.isArray(levels) ? levels : []; if (CT.zones) CT.zones.redraw(); }
  window.TradeChart = { setOverlay: setOverlay };
  function zonesPrimitive() {
    var self = { s: null, req: null };
    self.attached = function (p) { self.s = p.series; self.req = p.requestUpdate; };
    self.detached = function () { self.s = null; self.req = null; };
    self.updateAllViews = function () {};
    self.redraw = function () { if (self.req) self.req(); };
    var view = { zOrder: function () { return "bottom"; }, renderer: function () { return { draw: function (target) {
      if (!self.s) return;
      target.useBitmapCoordinateSpace(function (sc) {
        var ctx = sc.context, vr = sc.verticalPixelRatio, hr = sc.horizontalPixelRatio, W = sc.bitmapSize.width;
        ctx.font = Math.round(11 * vr) + "px sans-serif";
        var labels = [];
        Object.keys(CT.overlays).forEach(function (name) {
          CT.overlays[name].forEach(function (z) {
            if (!isNum(z.top)) return;
            var bot = isNum(z.bottom) ? z.bottom : z.top, y1 = self.s.priceToCoordinate(z.top), y2 = self.s.priceToCoordinate(bot);
            if (y1 === null || y2 === null) return;
            var rgb = ZONE_RGB[z.kind] || ZONE_RGB.level, top = Math.min(y1, y2) * vr, ht = Math.max(2 * vr, Math.abs(y2 - y1) * vr);
            ctx.fillStyle = "rgba(" + rgb + ",0.16)"; ctx.fillRect(0, top, W, ht);
            ctx.fillStyle = "rgba(" + rgb + ",0.7)"; ctx.fillRect(0, top, W, Math.max(1, vr)); ctx.fillRect(0, top + ht - Math.max(1, vr), W, Math.max(1, vr));
            labels.push({ text: String(z.label || ""), y: top + 12 * vr, rank: isNum(z.rank) ? z.rank : 0 });
          });
        });
        var vpd = CT.vp && CT.vp.on && CT.vp.data && CT.vp.data.profile ? CT.vp.data.profile : null;          // Q2 (D58): volume profile histogram on the right edge, POC and value-area lines
        if (vpd) {
          var vmax = Math.max.apply(null, vpd.volumes) || 1, maxLen = Math.min(W * 0.26, 150 * hr);
          vpd.volumes.forEach(function (v, i) {
            var p0 = vpd.low + i * vpd.binWidth, p1 = p0 + vpd.binWidth, ya = self.s.priceToCoordinate(p1), yb = self.s.priceToCoordinate(p0);
            if (ya === null || yb === null) return;
            var mid = p0 + vpd.binWidth / 2, len = v / vmax * maxLen;
            ctx.fillStyle = mid >= vpd.val && mid <= vpd.vah ? "rgba(79,70,229,0.34)" : "rgba(124,135,148,0.28)";
            ctx.fillRect(W - len, ya * vr, len, Math.max(1, (yb - ya) * vr - 1));
          });
          [[vpd.poc, "POC", "rgba(210,59,59,0.95)", false], [vpd.vah, "VAH", "rgba(79,70,229,0.85)", true], [vpd.val, "VAL", "rgba(79,70,229,0.85)", true]].forEach(function (ln) {
            var y = self.s.priceToCoordinate(ln[0]);
            if (y === null) return;
            ctx.save();
            ctx.strokeStyle = ln[2]; ctx.lineWidth = Math.max(1, (ln[3] ? 1 : 1.8) * vr); ctx.setLineDash(ln[3] ? [5 * hr, 4 * hr] : []);
            ctx.beginPath(); ctx.moveTo(0, y * vr); ctx.lineTo(W, y * vr); ctx.stroke();
            ctx.setLineDash([]); ctx.fillStyle = ln[2]; ctx.textAlign = "right"; ctx.fillText(ln[1] + " " + Math.round(ln[0]).toLocaleString(), W - maxLen - 6 * hr, y * vr - 3 * vr);
            ctx.restore();
          });
        }
        var prof = CT.gexProfile || [], pmax = 0;
        prof.forEach(function (q) { pmax = Math.max(pmax, Math.abs(q.value)); });
        prof.forEach(function (q) {
          var y = self.s.priceToCoordinate(q.price);
          if (y === null || pmax <= 0) return;
          var len = Math.max(2 * hr, Math.abs(q.value) / pmax * 60 * hr);                      // about 60 px for the largest strike
          ctx.fillStyle = q.value >= 0 ? "rgba(15,138,95,0.45)" : "rgba(210,59,59,0.45)";
          ctx.fillRect(W - len, y * vr - 3 * vr, len, 6 * vr);
        });
        // labels: strongest first; a label that would overlap one already placed is pushed down in 13 px steps (at most 6 steps, then it is dropped)
        labels.sort(function (a, b) { return b.rank - a.rank; });
        var placed = [], step = 13 * vr;
        ctx.fillStyle = ctDark() ? "#ececee" : "#16171a";
        labels.forEach(function (l) {
          var y = l.y, n = 0;
          while (n < 6 && placed.some(function (p) { return Math.abs(p - y) < step; })) { y += step; n++; }
          if (n >= 6) return;
          placed.push(y); ctx.fillText(l.text, 8 * hr, y);
        });
      });
    } }; } };
    self.paneViews = function () { return [view]; };
    return self;
  }
  function ctEma(cs, n) {
    var out = [], k = 2 / (n + 1), e = null, sum = 0;
    for (var i = 0; i < cs.length; i++) {
      var c = cs[i][4];
      if (i < n - 1) { sum += c; continue; }
      if (e === null) { sum += c; e = sum / n; } else e = c * k + e * (1 - k);
      out.push({ time: cs[i][0], value: e });
    }
    return out;
  }
  function ctRsi(cs, n) {
    var out = [], g = 0, l = 0;
    for (var i = 1; i < cs.length; i++) {
      var d = cs[i][4] - cs[i - 1][4], up = d > 0 ? d : 0, dn = d < 0 ? -d : 0;
      if (i <= n) { g += up / n; l += dn / n; if (i < n) continue; }
      else { g = (g * (n - 1) + up) / n; l = (l * (n - 1) + dn) / n; }
      out.push({ time: cs[i][0], value: l === 0 ? 100 : 100 - 100 / (1 + g / l) });
    }
    return out;
  }
  // Layout preferences (panel width, panel collapsed): localStorage, every call in try/catch; a failure only means the choice is not remembered.
  var CT_PANEL_DEF = 340, CT_PANEL_MIN = 260;
  function ctPrefGet(k) { try { return window.localStorage.getItem("trade.pref." + k); } catch (e) { return null; } }
  function ctPrefSet(k, v) { try { if (v === null) window.localStorage.removeItem("trade.pref." + k); else window.localStorage.setItem("trade.pref." + k, String(v)); } catch (e) {} }
  function ctPanelMax() { return Math.max(CT_PANEL_MIN, Math.floor(window.innerWidth * 0.5)); }
  function ctClampPanel(w) { return Math.max(CT_PANEL_MIN, Math.min(ctPanelMax(), Math.round(w))); }
  function ctApplyLayout() {
    if (!CT.wrap) return;
    CT.wrap.style.setProperty("--panelw", ctClampPanel(CT.panelW) + "px");
    CT.wrap.classList.toggle("nopanel", !!CT.panelOff);
    if (CT.panelBtn) { CT.panelBtn.textContent = CT.panelOff ? "Panel" : "Hide panel"; CT.panelBtn.setAttribute("aria-pressed", CT.panelOff ? "false" : "true"); }
    ctChartFit();
  }
  // The chart has autoSize (a ResizeObserver inside the library); this explicit resize keeps it in step during a live drag as well.
  function ctChartFit() { if (CT.chart && CT.box) { try { CT.chart.resize(CT.box.clientWidth, CT.box.clientHeight); } catch (e) {} } }
  function ctGrip() {
    var g = h("div", { class: "ctgrip", role: "separator", "aria-orientation": "vertical", "aria-label": "Resize the side panel (double-click resets)", tabindex: "0", title: "Drag to resize, double-click to reset" });
    function setW(w, save) { CT.panelW = ctClampPanel(w); ctApplyLayout(); if (save) ctPrefSet("panelw", CT.panelW); }
    g.addEventListener("pointerdown", function (ev) {
      if (ev.button !== 0) return;
      ev.preventDefault(); g.classList.add("drag"); document.body.classList.add("dragging");
      try { g.setPointerCapture(ev.pointerId); } catch (e) {}
    });
    g.addEventListener("pointermove", function (ev) {
      if (!g.classList.contains("drag") || !CT.wrap) return;
      setW(CT.wrap.getBoundingClientRect().right - ev.clientX - 3, false);
    });
    function end(ev) {
      if (!g.classList.contains("drag")) return;
      g.classList.remove("drag"); document.body.classList.remove("dragging");
      try { g.releasePointerCapture(ev.pointerId); } catch (e) {}
      ctPrefSet("panelw", CT.panelW);
    }
    g.addEventListener("pointerup", end); g.addEventListener("pointercancel", end);
    g.addEventListener("dblclick", function () { CT.panelW = CT_PANEL_DEF; ctApplyLayout(); ctPrefSet("panelw", null); });
    g.addEventListener("keydown", function (ev) {
      if (ev.key === "ArrowLeft") { ev.preventDefault(); setW(CT.panelW + 20, true); }
      else if (ev.key === "ArrowRight") { ev.preventDefault(); setW(CT.panelW - 20, true); }
      else if (ev.key === "Home" || ev.key === "Enter") { ev.preventDefault(); CT.panelW = CT_PANEL_DEF; ctApplyLayout(); ctPrefSet("panelw", null); }
    });
    return g;
  }
  window.addEventListener("resize", function () { if (CT.wrap && S.tab === "chart") ctApplyLayout(); });
  // Compact status chip: a coloured dot plus a short label; the full wording stays in the DOM (title attribute) and shows on hover.
  function ctChip(short, long, bad) { return h("span", { class: "chip " + (bad ? "bad" : "warn"), title: long || short, text: short }); }
  // Info icon: a small circled i that shows the full disclaimer on hover (title) and on click (a text line that opens under it). The text always stays in the DOM.
  function ctInfo(text, pop) {
    var ic = h("span", { class: "info", role: "button", tabindex: "0", title: text, "aria-label": "More information", text: "ⓘ" });
    function tog(ev) { ev.preventDefault(); ev.stopPropagation(); pop.classList.toggle("hidden"); }
    ic.addEventListener("click", tog);
    ic.addEventListener("keydown", function (ev) { if (ev.key === "Enter" || ev.key === " ") tog(ev); });
    return ic;
  }
  function ctWarn(msgs, bad) {
    if (!CT.warn) return;
    clear(CT.warn);
    msgs.forEach(function (m) {
      if (typeof m === "string") CT.warn.appendChild(ctChip(m.length > 40 ? m.slice(0, 40).replace(/\s+\S*$/, "") + "…" : m, m, bad));
      else CT.warn.appendChild(ctChip(m.s, m.t, m.bad !== undefined ? m.bad : bad));
    });
  }
  function ctStop() {
    CT.timers.forEach(clearInterval); CT.timers = [];
    if (CT.autoTimer) { clearTimeout(CT.autoTimer); CT.autoTimer = null; }
    if (CT.dm) { try { CT.dm.destroy(); } catch (e) {} CT.dm = null; }
    if (CT.chart) { try { CT.chart.remove(); } catch (e) {} }
    CT.gexLines = []; CT.gexProfile = []; CT.prS = null; CT.reg.band = null; CT.vp.seq++; if (CT.sizeBox) { CT.sizeBox.stop(); CT.sizeBox = null; }
    CT.niPlug = null; CT.niTip = null; CT.wrap = null; CT.chart = CT.candleS = CT.volS = CT.e50 = CT.e200 = CT.rsiS = CT.zones = null; CT.lastKey = "";
  }
  function ctBuild(el) {
    var dark = ctDark(), L = window.LightweightCharts;
    if (!L) return false;
    CT.chart = L.createChart(el, { autoSize: true, layout: { background: { type: "solid", color: dark ? "#0e0f11" : "#ffffff" }, textColor: dark ? "#9a9ea6" : "#6b6f76" },
      grid: { vertLines: { color: dark ? "#1d1e23" : "#eceef1" }, horzLines: { color: dark ? "#1d1e23" : "#eceef1" } }, crosshair: { mode: L.CrosshairMode.Normal },
      timeScale: { timeVisible: true, secondsVisible: false, borderColor: dark ? "#34363c" : "#c9ccd2" }, rightPriceScale: { borderColor: dark ? "#34363c" : "#c9ccd2" } });
    CT.candleS = CT.chart.addSeries(L.CandlestickSeries, { upColor: "#0f8a5f", downColor: "#d23b3b", wickUpColor: "#0f8a5f", wickDownColor: "#d23b3b", borderVisible: false });
    CT.zones = zonesPrimitive(); CT.candleS.attachPrimitive(CT.zones);
    CT.dm = null;
    try {
      var LD = window.LightweightChartsDrawing;
      if (LD && LD.DrawingManager) {
        CT.dm = new LD.DrawingManager(CT.chart, CT.candleS, { magnet: "weak" });
        CT.dm.on("change", ctSaveDrawings);
        CT.dm.on("tool", function () { ctToolButtons(); });
        CT.dm.on("textEdit", function (d) { var t = window.prompt("Text", d && d.text ? String(d.text) : ""); if (t !== null) CT.dm.update(Object.assign({}, d, { text: String(t).slice(0, 500) })); });
        ctLoadDrawings();
      }
    } catch (e) { CT.dm = null; }
    CT.volS = CT.chart.addSeries(L.HistogramSeries, { priceFormat: { type: "volume" }, priceScaleId: "vol", lastValueVisible: false, priceLineVisible: false, visible: CT.vol });
    CT.chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    CT.e50 = CT.chart.addSeries(L.LineSeries, { color: "#d97706", lineWidth: 1, priceLineVisible: false, lastValueVisible: false, visible: CT.ema });
    CT.e200 = CT.chart.addSeries(L.LineSeries, { color: "#4f46e5", lineWidth: 1, priceLineVisible: false, lastValueVisible: false, visible: CT.ema });
    CT.chart.subscribeCrosshairMove(function (p) {
      ctNiTip(p);
      if (!CT.legend) return;
      var b = p && p.seriesData ? p.seriesData.get(CT.candleS) : null;
      if (!b) { CT.legend.textContent = ""; return; }
      var v = p.seriesData.get(CT.volS);
      CT.legend.textContent = "O " + chNum(b.open, 2) + "  H " + chNum(b.high, 2) + "  L " + chNum(b.low, 2) + "  C " + chNum(b.close, 2) + (v && isNum(v.value) ? "  Vol " + chNum(v.value, 1) : "");
    });
    CT.chart.timeScale().subscribeVisibleTimeRangeChange(function (range) {
      if (CT.autoTimer) clearTimeout(CT.autoTimer);
      CT.autoTimer = setTimeout(function () { ctApplyAuto(range); }, 250);
      ctRegDraw();
    });
    ctApplyRsi();
    return true;
  }
  function ctToolButtons() {
    if (!CT.toolbar) return;
    var cur = null;
    try { cur = CT.dm ? CT.dm.tool() : null; } catch (e) {}
    var bs = CT.toolbar.querySelectorAll("button[data-tool]");
    for (var i = 0; i < bs.length; i++) bs[i].classList.toggle("on", bs[i].getAttribute("data-tool") === cur);
  }
  // Lower panes are rebuilt together so their pane numbers stay contiguous: RSI (pane 1 when on), then the pressure pane (D52: CVD, Coinbase premium, futures open-interest change).
  function ctApplyRsi() {
    if (!CT.chart) return;
    var L = window.LightweightCharts;
    if (CT.rsiS) { CT.chart.removeSeries(CT.rsiS); CT.rsiS = null; }
    ctPressRemove();
    if (CT.rsi) {
      CT.rsiS = CT.chart.addSeries(L.LineSeries, { color: "#0d9488", lineWidth: 1, priceLineVisible: false }, 1);
      [30, 70].forEach(function (v) { CT.rsiS.createPriceLine({ price: v, color: "#9a9ea6", lineWidth: 1, lineStyle: 2, axisLabelVisible: false, title: "" }); });
      if (CT.candles.length) CT.rsiS.setData(ctRsi(CT.candles, 14));
    }
    if (CT.press.on) {
      var pane = CT.rsiS ? 2 : 1;
      CT.prS = {
        cvd: CT.chart.addSeries(L.LineSeries, { color: "#2563eb", lineWidth: 1, priceLineVisible: false, lastValueVisible: true, title: "CVD" }, pane),
        prem: CT.chart.addSeries(L.LineSeries, { color: "#d97706", lineWidth: 1, priceLineVisible: false, lastValueVisible: true, priceScaleId: "prem", title: "CB prem %" }, pane),
        oi: CT.chart.addSeries(L.LineSeries, { color: "#6b7280", lineWidth: 1, priceLineVisible: false, lastValueVisible: true, priceScaleId: "oi", title: "OI chg %" }, pane)
      };
      CT.chart.priceScale("prem").applyOptions({ scaleMargins: { top: 0.1, bottom: 0.1 } });
      CT.chart.priceScale("oi").applyOptions({ scaleMargins: { top: 0.1, bottom: 0.1 } });
      ctPressPaint();
    }
  }
  function ctPressRemove() {
    if (!CT.prS || !CT.chart) { CT.prS = null; return; }
    Object.keys(CT.prS).forEach(function (k) { try { CT.chart.removeSeries(CT.prS[k]); } catch (e) {} });
    CT.prS = null;
  }
  // CVD = cumulative (2 x taker buy volume - volume) from the first loaded bar; the Coinbase premium and open-interest change come from /api/pressure (time-aligned server side).
  function ctPressPaint() {
    if (!CT.prS) return;
    var cum = 0, cv = [];
    CT.candles.forEach(function (c) { if (isNum(c[6])) { cum += 2 * c[6] - c[5]; cv.push({ time: c[0], value: cum }); } });
    CT.prS.cvd.setData(cv);
    var d = CT.press.data && CT.press.data.ok ? CT.press.data : null;
    CT.prS.prem.setData(d && d.premium ? d.premium.series.map(function (q) { return { time: q[0], value: q[1] }; }) : []);
    CT.prS.oi.setData(d && d.oi ? d.oi.series.map(function (q) { return { time: q[0], value: q[1] }; }) : []);
  }
  function ctLoadPressure() {
    if (!CT.press.on) return;
    var tf = CT.tf;
    api("/api/pressure?symbol=BTCUSDT&tf=" + encodeURIComponent(tf)).then(function (d) {
      if (!CT.press.on || tf !== CT.tf || S.tab !== "chart") return;
      CT.press.data = d; ctPressPaint(); ctPressDraw();
      if (d.loading) setTimeout(function () { if (S.tab === "chart") ctLoadPressure(); }, 5000);
    }).catch(function (e) { CT.press.data = { ok: false, error: "Could not load the pressure data (" + e.message + ")." }; ctPressDraw(); });
  }
  function ctPressDraw() {
    var box = ctBody("press"); if (!box) return;
    var c = h("input", { type: "checkbox", "aria-label": "Show the pressure pane", onchange: function (e) { CT.press.on = e.target.checked; CT.press.data = null; ctApplyRsi(); ctPressDraw(); ctLoadPressure(); } });
    c.checked = CT.press.on;
    box.appendChild(h("div", { class: "controls" }, h("label", { class: "tfl", title: "Lower pane: blue CVD (cumulative from the first loaded bar), amber Coinbase premium %, grey open-interest change %. Descriptive public data, not a tested signal." }, c, " Chart pane")));
    if (!CT.press.on) return;
    var d = CT.press.data;
    if (!d) { box.appendChild(h("div", { class: "note", text: "Loading…" })); return; }
    if (d.loading) { box.appendChild(h("div", { class: "note", title: d.message, text: "Loading…" })); return; }
    if (!d.ok) { box.appendChild(h("div", null, ctChip("Pressure error", (d.error || "No pressure data.") + (d.detail ? " Detail: " + d.detail : ""), true))); return; }
    var pch = h("div", { class: "chips" });
    if (d.stale) pch.appendChild(ctChip("Pressure stale", "PRESSURE STALE: " + (d.warning || ""), true));
    (d.warnings || []).forEach(function (w) { pch.appendChild(ctChip("Source: " + w.source, "Source problem, " + w.source + ": " + w.error, false)); });
    if (pch.firstChild) box.appendChild(pch);
    box.appendChild(h("div", { class: "note", title: "Coinbase BTC-USD against Binance BTCUSDT (includes the USDT basis). Positive: Coinbase above Binance.", text: d.premium && isNum(d.premium.now) ? "Coinbase premium " + (d.premium.now > 0 ? "+" : "") + d.premium.now.toFixed(3) + "%" : "Coinbase premium n/a" }));
    box.appendChild(h("div", { class: "note", title: d.oi ? "Open interest " + chNum(d.oi.value, 0) + " BTC. The change always comes from the 5 minute history." : "", text: d.oi && isNum(d.oi.changeWindowPct) ? "OI " + (d.oi.changeWindowPct > 0 ? "+" : "") + d.oi.changeWindowPct.toFixed(2) + "% (" + d.oi.windowMinutes + " min)" : "OI change n/a" }));
    box.appendChild(h("div", { class: "note", title: "Positive: longs pay shorts.", text: d.funding ? "Funding " + (d.funding.rate * 100).toFixed(4) + "% / 8 h" : "Funding n/a" }));
  }
  function ctPaint(first) {
    if (!CT.chart || !CT.candles.length) return;
    var cs = CT.candles, ts = CT.chart.timeScale(), r = first ? null : ts.getVisibleLogicalRange();
    CT.candleS.setData(cs.map(function (c) { return { time: c[0], open: c[1], high: c[2], low: c[3], close: c[4] }; }));
    CT.volS.setData(cs.map(function (c) { return { time: c[0], value: c[5], color: c[4] >= c[1] ? "rgba(15,138,95,0.45)" : "rgba(210,59,59,0.45)" }; }));
    CT.e50.setData(ctEma(cs, 50)); CT.e200.setData(ctEma(cs, 200));
    if (CT.rsiS) CT.rsiS.setData(ctRsi(cs, 14));
    ctPressPaint();
    if (first) ts.fitContent(); else if (r) ts.setVisibleLogicalRange(r);
    ctNiMarkers();
    ctRegDraw();
  }
  function ctLoadCandles() {
    var sym = CT.sym, tf = CT.tf, key = sym + "|" + tf;
    fetch("/api/candles?symbol=" + encodeURIComponent(sym) + "&tf=" + encodeURIComponent(tf) + "&limit=500", { credentials: "same-origin" })
      .then(function (r) { return r.json().catch(function () { return { ok: false, error: "HTTP " + r.status }; }); })
      .then(function (d) {
        if (key !== CT.sym + "|" + CT.tf || S.tab !== "chart") return;
        var msgs = [];
        if (!d || d.ok !== true) { msgs.push({ s: "Candle feed problem", t: "CANDLE FEED PROBLEM: " + ((d && d.error) || "no answer") + " The chart shows what it last had (nothing if this is the first load).", bad: true }); ctWarn(msgs); return; }
        if (d.stale) msgs.push({ s: "Candle feed stale", t: "CANDLE FEED STALE: " + d.warning, bad: true });
        var last = d.candles.length ? d.candles[d.candles.length - 1][0] : 0, age = Date.now() / 1000 - last;
        if (!d.candles.length || age > d.tfSeconds * 3 + 120) msgs.push({ s: "Candle " + Math.round(age / 60) + " min old", t: "The newest candle is " + Math.round(age / 60) + " min old: the feed may be lagging.", bad: false });
        ctWarn(msgs.concat(CT.radarWarn || []));
        var first = CT.lastKey !== key; CT.lastKey = key; CT.candles = d.candles; CT.tfSec = d.tfSeconds;
        ctPaint(first);
      }).catch(function () { ctWarn([{ s: "Candle feed problem", t: "CANDLE FEED PROBLEM: the app server did not answer.", bad: true }]); });
  }
  // Auto zone timeframes from the visible time span (like TradingView): <= 3 days 1D; <= 3 weeks 1D+5D; <= 4 months 5D+1W; <= 2 years 1W+1M; beyond 1M+1Y. Debounced; a manual checkbox switches it off.
  function autoTfs(spanSeconds) {
    var d = spanSeconds / 86400;
    return d <= 3 ? ["1D"] : d <= 21 ? ["1D", "5D"] : d <= 122 ? ["5D", "1W"] : d <= 730 ? ["1W", "1M"] : ["1M", "1Y"];
  }
  function ctAutoUi() {
    var on = [];
    CT_TFS_ALL.forEach(function (tf) { if (CT.tfs[tf]) on.push(tf); if (CT.zoneCbs[tf]) CT.zoneCbs[tf].checked = !!CT.tfs[tf]; });
    if (CT.autoBtn) CT.autoBtn.classList.toggle("on", CT.auto);
    if (CT.autoLabel) CT.autoLabel.textContent = (CT.auto ? "" : "Manual: ") + (on.length ? on.join(" + ") : "none");
  }
  function ctApplyAuto(range) {
    if (!CT.auto || !range || !isNum(range.from) || !isNum(range.to) || range.to <= range.from) return;
    var set = autoTfs(range.to - range.from);
    CT_TFS_ALL.forEach(function (tf) { CT.tfs[tf] = set.indexOf(tf) >= 0; });
    ctAutoUi();
    setOverlay("radar", ctZoneList());
    ctReachRedraw();
  }
  function ctReachRedraw() { if (CT.sec) ctSide(); }
  function ctZoneList() {
    var d = CT.radar, price = d && isNum(d.price) ? d.price : null;
    if (!d || !d.present) return [];
    return d.channels.filter(function (c) { return CT.tfs[c.tf] && TIER_RANK[c.tier] >= CT.minTier; }).sort(function (a, b) { return b.score - a.score; }).slice(0, 25).map(function (c) {
      var kind = price === null ? "level" : price > c.top ? "support" : price < c.bottom ? "resistance" : "inside";
      var vs = CT.vp.on ? CT.vp.scores[ctZkey(c.top, c.bottom)] : undefined;
      return { label: c.tf + " " + c.tier + " " + fx(c.score, 1) + (isNum(vs) && vs >= 1 ? " · vol conf " + vs : ""), top: c.top, bottom: c.bottom, kind: kind, rank: c.score };
    });
  }
  // ---------- Q2 (D58): volume profile on the chart and the confluence score of each zone (maths on the server, src/quant/volprofile.py; weights pinned in config/quant_q2.json)
  function ctZkey(top, bottom) { return top.toFixed(2) + "-" + bottom.toFixed(2); }
  function ctVpZones() {
    var seen = {}, out = [];
    ctZoneList().forEach(function (z) { var k = ctZkey(z.top, z.bottom); if (!seen[k]) { seen[k] = true; out.push(k); } });
    return out;
  }
  function ctVpLoad() {
    CT.vp.err = "";
    if (!CT.vp.on) { CT.vp.data = null; CT.vp.scores = {}; CT.vp.lastZq = ""; if (CT.zones) CT.zones.redraw(); setOverlay("radar", ctZoneList()); ctVpSide(); return; }
    var zk = ctVpZones(), zq = zk.join(","), seq = ++CT.vp.seq;
    CT.vp.lastZq = zq;
    api("/api/quant/profile?days=" + CT.vp.days + (zq ? "&zones=" + zq : "")).then(function (d) {
      if (seq !== CT.vp.seq || S.tab !== "chart") return;
      CT.vp.data = d; CT.vp.scores = {};
      (d.zones || []).forEach(function (z) { CT.vp.scores[ctZkey(z.top, z.bottom)] = z.score; });
      setOverlay("radar", ctZoneList()); if (CT.zones) CT.zones.redraw(); ctVpSide();
    }).catch(function (e) { if (seq !== CT.vp.seq) return; CT.vp.data = null; CT.vp.err = "Could not load the volume profile (" + e.message + ")."; if (CT.zones) CT.zones.redraw(); ctVpSide(); });
  }
  function ctVpMaybe() { if (CT.vp.on && ctVpZones().join(",") !== CT.vp.lastZq) ctVpLoad(); }
  function ctVpSide() {
    var box = ctBody("vprof"); if (!box) return;
    var d = CT.vp.data;
    if (!CT.vp.on) { box.appendChild(h("div", { class: "note faint", text: "Off. Tick 'Profile' in the top bar to draw it on the chart." })); return; }
    if (CT.vp.err) { box.appendChild(h("div", { class: "note badc", text: CT.vp.err })); return; }
    if (!d || !d.profile) { box.appendChild(h("div", { class: "note", text: "Loading…" })); return; }
    var P = d.profile;
    box.appendChild(h("div", { class: "note ctrow regnow", title: "Point of control: the price with the most volume in the lookback. Value area: the band holding 70% of the volume (VAH top, VAL bottom). Computed from " + d.bars + " " + d.tf + " candles. In-sample, not proven.", text: "POC " + Math.round(P.poc).toLocaleString() + " · VA " + Math.round(P.val).toLocaleString() + " to " + Math.round(P.vah).toLocaleString() }));
    box.appendChild(h("div", { class: "note faint ctrow", text: d.days + "-day lookback · " + P.hvn.length + " high-volume nodes · " + P.lvn.length + " low" }));
    var best = (d.zones || []).filter(function (z) { return z.score >= 1; }).sort(function (a, b) { return b.score - a.score; }).slice(0, 3);
    if (best.length) best.forEach(function (z) { box.appendChild(h("div", { class: "note ctrow", title: "Confluence score " + z.score + ": " + (z.hasPoc ? "contains the POC (+" + d.weights.poc + ") " : "") + (z.hasHvn ? "contains a high-volume node (+" + d.weights.hvn + ")" : ""), text: "Channel " + Math.round(z.bottom).toLocaleString() + "-" + Math.round(z.top).toLocaleString() + ": confluence " + z.score + (z.hasPoc ? " (POC)" : " (HVN)") })); });
    else box.appendChild(h("div", { class: "note faint ctrow", text: (d.zones || []).length ? "No visible zone holds the POC or a high-volume node." : "No zones to score (the radar is off or no timeframe is ticked)." }));
  }
  // ---------- Q2 (D58): the small session clock (volatility and volume by UTC hour, never direction). The big one is in the Quant lab.
  function ctLoadClock() {
    api("/api/quant/clock").then(function (d) { CT.clk.data = d; CT.clk.err = ""; ctClkDraw(); }).catch(function (e) { CT.clk.data = null; CT.clk.err = "Could not load the clock (" + e.message + ")."; ctClkDraw(); });
  }
  function ctClkDraw() {
    var box = ctBody("clock"); if (!box) return;
    var d = CT.clk.data, TQ = window.TradeQuant;
    if (CT.clk.err) { box.appendChild(h("div", { class: "note badc", text: CT.clk.err })); return; }
    if (!d || !d.slots || !TQ || !TQ.clockSvg) { box.appendChild(h("div", { class: "note", text: "Loading…" })); return; }
    var now = new Date(), dow = now.getUTCDay(), grp = dow === 0 || dow === 6 ? "weekend" : "weekday", hr = now.getUTCHours(), slot = d.slots[hr];
    box.appendChild(h("div", { class: "qclockmini" }, TQ.clockSvg(d, { compact: true, group: grp, metric: "tr" })));
    var rank = d.slots.filter(function (s) { return isNum(s[grp].medTrPct); }).sort(function (a, b) { return b[grp].medTrPct - a[grp].medTrPct; }), pos = rank.indexOf(slot) + 1;
    var asia = hr >= d.marks.asia[0] && hr < d.marks.asia[1];
    box.appendChild(h("div", { class: "note ctrow regnow", title: "Median high-to-low range of the hourly bar, as a percent of price, over the allowed year 2024-10 to 2025-09 (" + grp + "s). Volatility and volume only: hour-of-day direction does not persist (Baur et al. 2019). In-sample, not proven.",
      text: "Now " + two(hr) + ":" + two(now.getUTCMinutes()) + " UTC (" + grp + "): typical swing " + (isNum(slot[grp].medTrPct) ? slot[grp].medTrPct.toFixed(2) + "%" : "n/a") + (pos ? " · " + pos + " of 24 busiest" : "") }));
    box.appendChild(h("div", { class: "note faint ctrow", text: (asia ? "Asia span (no trading) · " : "") + "US open " + d.marks.usOpen + " UTC today · London fix " + d.marks.londonFix + " UTC · funding 00, 08, 16" }));
  }
  function ctLoadRadar() {
    var sym = CT.sym;
    api("/api/channels?symbol=" + encodeURIComponent(sym)).then(function (d) {
      if (sym !== CT.sym || S.tab !== "chart") return;
      CT.radar = d;
      var w = [];
      if (!d.present) w.push({ s: "Radar off", t: "Radar not running or no state yet, so no zones are drawn. The channel overlay needs the radar's live daily cache (decision D42, pending your confirmation). " + (d.message || ""), bad: false });
      else if (d.stale) w.push({ s: "Radar stale", t: "Radar STALE: no update for " + Math.round(d.ageSeconds) + " s, the zones may be old. Is scripts/sr_radar.py running?", bad: false });
      else if (!d.feedOk) w.push({ s: "Radar feed problem", t: "Radar feed problem: " + d.feedMessage, bad: true });
      CT.radarWarn = w;
      setOverlay("radar", ctZoneList());
      ctVpMaybe();
      ctSide();
    }).catch(function () { CT.radar = null; CT.radarWarn = [{ s: "Radar unavailable", t: "Could not load the radar state from the app server.", bad: true }]; setOverlay("radar", []); ctSide(); });
  }
  function ctLoadBrief() {
    api("/api/brief").then(function (b) { CT.brief = b; ctSide(); }).catch(function () { CT.brief = { present: false, message: "Could not load the brief." }; ctSide(); });
  }
  // Side panel sections (Macro, Alerts, Headlines, Pressure, GEX, Reach): each a <details> whose open state is remembered in localStorage (every call in try/catch).
  function ctSec(key, title, defOpen, info) {
    var open = defOpen;
    try { var v = window.localStorage.getItem("trade.panel." + key); if (v === "0") open = false; else if (v === "1") open = true; } catch (e) {}
    var det = h("details", { class: "ctsec" }), body = h("div", { class: "ctbody" }), sum = h("summary", null, h("span", { text: title }));
    det.open = !!open;
    det.addEventListener("toggle", function () { try { window.localStorage.setItem("trade.panel." + key, det.open ? "1" : "0"); } catch (e) {} });
    det.appendChild(sum);
    if (info) {
      var pop = h("div", { class: "infopop hidden", text: info });          // one small info icon per section: the full disclaimer, in the DOM, shown on hover (title) or click
      sum.appendChild(ctInfo(info, pop)); det.appendChild(pop);
    }
    det.appendChild(body);
    return { det: det, body: body };
  }
  function ctBody(key) { return CT.sec && CT.sec[key] ? clear(CT.sec[key].body) : null; }
  // Returns { s: short text for the one-line macro row, t: the full wording (hover) }.
  function nextEvent(b) {
    if (!b || !b.present || !b.events) return { s: "?", t: "Next event: unknown." };
    if (!b.events.covered) return { s: "no calendar", t: "Event calendar does NOT cover today: check one yourself." };
    var now = Date.now(), all = (b.events.today || []).concat(b.events.tomorrow || []).map(function (e) { return { e: e, t: Date.parse(e.release_utc) }; }).filter(function (x) { return isFinite(x.t) && x.t >= now - 1800000; }).sort(function (a, b2) { return a.t - b2.t; });
    if (!all.length) return { s: "—", t: "Next event: none today or tomorrow (NFP, CPI, PPI, FOMC only)." };
    var x = all[0], mins = Math.round((x.t - now) / 60000);
    return { s: x.e.label + " " + x.e.release_utc.slice(11, 16) + "Z " + (mins >= 0 ? "in " + mins + "m" : "blackout"), t: "Next: " + x.e.label + " " + x.e.release_utc.slice(11, 16) + "Z (" + (mins >= 0 ? "in " + mins + " min" : -mins + " min ago, in blackout") + ")" };
  }
  // GEX (decision D49): BTC options gamma exposure from Deribit public data, computed by the server. CONTEXT, UNTESTED. Drawn through the overlay hook as thin levels.
  function fmtK(p) { return p >= 1000 ? (p / 1000).toFixed(1).replace(/\.0$/, "") + "k" : String(Math.round(p)); }
  // At most 3 dashed price lines (flip, call wall, put wall); levels on the same strike are merged into one line with a combined title. Titles sit on the price axis, not over the candles.
  function gexLines(g) {
    var items = [];
    if (!g || !g.ok) return items;
    if (isNum(g.gammaFlip)) items.push({ price: Math.round(g.gammaFlip), name: "flip", color: "#d97706" });
    if (g.callWall) items.push({ price: g.callWall.strike, name: "call wall", color: "#2563eb" });
    if (g.putWall) items.push({ price: g.putWall.strike, name: "put wall", color: "#9333ea" });
    var merged = [];
    items.forEach(function (it) {
      var m = merged.filter(function (x) { return x.price === it.price; })[0];
      if (m) m.names.push(it.name); else merged.push({ price: it.price, names: [it.name], color: it.color });
    });
    return merged.map(function (m) {
      var wallNames = m.names.map(function (n) { return n.replace(" wall", ""); }), walls = m.names.every(function (n) { return n.indexOf("wall") > 0; });
      return { price: m.price, color: m.color, title: "GEX " + fmtK(m.price) + (m.names.length > 1 ? ": " + (walls ? wallNames.join("+") + " wall" : m.names.join("+")) : " " + m.names[0]) };
    });
  }
  function ctGexApply(g) {
    if (CT.gexLines && CT.candleS) { CT.gexLines.forEach(function (l) { try { CT.candleS.removePriceLine(l); } catch (e) {} }); }
    CT.gexLines = [];
    CT.gexProfile = [];
    if (!CT.candleS || !g || !g.ok || !CT.gex.on) { if (CT.zones) CT.zones.redraw(); return; }
    gexLines(g).forEach(function (l) {
      try { CT.gexLines.push(CT.candleS.createPriceLine({ price: l.price, color: l.color, lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: l.title })); } catch (e) {}
    });
    CT.gexProfile = (g.top || []).map(function (t) { return { price: t.strike, value: t.net }; });
    if (CT.zones) CT.zones.redraw();
  }
  function ctLoadGex() {
    if (!CT.gex.on) return;
    var days = CT.gex.days;
    api("/api/gex?symbol=BTC&days=" + encodeURIComponent(days)).then(function (g) {
      if (!CT.gex.on || days !== CT.gex.days || S.tab !== "chart") return;
      CT.gex.data = g; CT.gex.err = ""; ctGexApply(g); ctGexDraw();
    }).catch(function (e) { CT.gex.err = "GEX feed problem (" + e.message + "). Levels shown, if any, are the last good ones."; ctGexDraw(); });
  }
  function ctGexDraw() {
    var box = ctBody("gex"); if (!box) return;
    var c = h("input", { type: "checkbox", "aria-label": "Show GEX levels", onchange: function (e) { CT.gex.on = e.target.checked; ctLoadReach(); if (CT.gex.on) ctLoadGex(); else { CT.gex.data = null; ctGexApply(null); ctGexDraw(); } } });
    c.checked = CT.gex.on;
    var sel = h("select", { "aria-label": "GEX expiries", onchange: function (e) { CT.gex.days = e.target.value; CT.gex.data = null; ctGexApply(null); ctLoadGex(); ctGexDraw(); } });
    [["30", "Within 30 days"], ["all", "All expiries"]].forEach(function (o) { var op = h("option", { value: o[0], text: o[1] }); if (o[0] === CT.gex.days) op.selected = true; sel.appendChild(op); });
    box.appendChild(h("div", { class: "controls" }, h("label", { class: "tfl" }, c, " Show"), sel));
    if (!CT.gex.on) return;
    var g = CT.gex.data, gch = h("div", { class: "chips" });
    if (CT.gex.err) gch.appendChild(ctChip("GEX feed problem", CT.gex.err, true));
    if (gch.firstChild) box.appendChild(gch);
    if (!g) { if (!CT.gex.err) box.appendChild(h("div", { class: "note", text: "Loading…" })); return; }
    if (!g.ok) { box.appendChild(h("div", null, ctChip("GEX error", g.error || "No GEX.", true))); return; }
    if (g.stale) gch.appendChild(ctChip("GEX stale", "GEX STALE: " + (g.warning || ""), true));
    if (gch.firstChild && !gch.parentNode) box.appendChild(gch);
    var one = "Flip " + (isNum(g.gammaFlip) ? fmtK(g.gammaFlip) : "—") + " · Call " + (g.callWall ? fmtK(g.callWall.strike) : "—") + " · Put " + (g.putWall ? fmtK(g.putWall.strike) : "—") + " · Net " + chNum(g.netTotal / 1e6, 0) + "M";
    box.appendChild(h("div", { class: "note", title: g.label + " " + g.assumption + " Data " + Math.round(g.ageSeconds) + " s old, " + g.n + " options. Top strikes: " + g.top.map(function (t) { return chNum(t.strike, 0) + " (" + chNum(t.net / 1e6, 1) + " M)"; }).join(", "), text: one }));
    if (g.forwardFallbacks > 0) box.appendChild(h("div", { class: "chips" }, ctChip(g.forwardFallbacks + "/" + g.n + " at index", g.forwardFallbacks + " of " + g.n + " options had no usable forward price from Deribit and were evaluated at the index price instead.", false)));
    var det = h("details", { class: "pine" }, h("summary", { text: "Copy for Pine" }));
    det.open = !!CT.gex.pineOpen;
    det.addEventListener("toggle", function () { CT.gex.pineOpen = det.open; });
    var ta = h("textarea", { class: "mono gexpine", readonly: "readonly", rows: "6", "aria-label": "Pine script of the GEX levels, read only" }); ta.value = g.pine || "";
    det.appendChild(ta); box.appendChild(det);
  }
  // News impact (decision D53): MODEL JUDGEMENT, UNTESTED. The page only reads /api/news-impact (cache files of the background worker); it never starts a scorer.
  var NI_SIZE = { 1: 1, 2: 1.5, 3: 2 };
  function niMarkSize(w) { return w >= 9 ? 3 : w >= 5 ? 2 : w >= 3 ? 1.5 : 1; }
  function ni() { return CT.ni && CT.ni.data && CT.ni.data.ok ? CT.ni.data : null; }
  function niSigned(x, d) { return (x > 0 ? "+" : x < 0 ? "−" : "") + Math.abs(x).toFixed(d === undefined ? 1 : d); }
  function ctLoadCal() {
    api("/api/news-calendar").then(function (d) { CT.rel.data = d && d.ok ? d : null; ctNiMarkers(); }).catch(function () { CT.rel.data = null; ctNiMarkers(); });
  }
  // How BTC reacted in the first hour after a release, from the candles on the chart (open of the release bar to the close of the bar that ends an hour later; one bar if the timeframe is longer).
  function ctRelMove(r) {
    var cs = CT.candles, tf = CT.tfSec, i0 = -1, i1 = -1, i;
    for (i = 0; i < cs.length; i++) { if (cs[i][0] <= r.ts && r.ts < cs[i][0] + tf) i0 = i; if (cs[i][0] + tf <= r.ts + 3600) i1 = i; }
    if (i0 < 0) return null;
    if (i1 < i0) i1 = i0;
    var a = cs[i0][1], b = cs[i1][4];
    return isNum(a) && a > 0 && isNum(b) ? (b / a - 1) * 100 : null;
  }
  // Small grey squares at every past CPI/FOMC release inside the loaded candles (history list to 2025-09, calendar from 2026-10); fills CT.relByTime for the tooltip.
  function ctRelMarkers() {
    var out = [];
    if (!(CT.rel.on && CT.rel.data && CT.candles.length && CT.tfSec)) return out;
    var rt0 = CT.candles[0][0], rt1 = CT.candles[CT.candles.length - 1][0] + CT.tfSec, nowS = Date.now() / 1000;
    CT.rel.data.releases.forEach(function (r) {
      if (r.ts < rt0 || r.ts >= rt1 || r.ts > nowS) return;
      var t = Math.floor(r.ts / CT.tfSec) * CT.tfSec;
      (CT.relByTime[t] = CT.relByTime[t] || []).push(r);
      out.push({ time: t, position: "aboveBar", shape: "square", color: "#7c8794", size: 0.7, text: r.kind, id: "rel" + r.ts });
    });
    return out;
  }
  function ctLoadNi() {
    api("/api/news-impact").then(function (d) { CT.ni.data = d; ctNiMarkers(); ctSide(); })
      .catch(function () { CT.ni.data = { ok: false, error: "Could not load the news impact." }; ctNiMarkers(); ctSide(); });
  }
  // Markers on the chart at each scored story's publish time (snapped to its candle): green up arrow bullish, red down arrow bearish, size by magnitude. Hover (crosshair) shows the headline.
  function ctNiMarkers() {
    CT.niByTime = {}; CT.relByTime = {};
    var L = window.LightweightCharts, d = ni();
    if (!CT.candleS || !L || !L.createSeriesMarkers) return;
    var list = ctRelMarkers();
    if (CT.ni.on && d && CT.candles.length && CT.tfSec) {
      var t0 = CT.candles[0][0], t1 = CT.candles[CT.candles.length - 1][0] + CT.tfSec, tf = CT.tfSec;
      var agg = {};
      d.stories.forEach(function (s) {
        var dirOk = s.direction === 1 || s.direction === -1 || (CT.ni.min === 0 && s.big);                  // a big story with no clear direction (a scheduled release) still gets a marker
        if (s.clusterLead === false) return;                                                                  // D58: one marker per event; the lead story carries "+N more sources"
        if (!dirOk ||!isNum(s.ts) || (CT.ni.min === 0 ? !s.big : s.magnitude < CT.ni.min) || s.ts < t0 || s.ts >= t1) return;
        var t = Math.floor(s.ts / tf) * tf, k = t + ":" + s.direction;
        (agg[k] = agg[k] || { time: t, dir: s.direction, rows: [] }).rows.push(s);
      });
      // At most ONE marker per bar per direction: the strongest story; size from the summed weight; the tooltip lists the rest.
      Object.keys(agg).forEach(function (k) {
        var a = agg[k], w = 0;
        a.rows.sort(function (x, y) { return (y.magnitude - x.magnitude) || (y.ts - x.ts); });
        a.rows.forEach(function (r) { w += r.magnitude; });
        a.weight = w;
        (CT.niByTime[a.time] = CT.niByTime[a.time] || []).push(a);
        list.push({ time: a.time, position: a.dir > 0 ? "belowBar" : a.dir < 0 ? "aboveBar" : "belowBar", shape: a.dir > 0 ? "arrowUp" : a.dir < 0 ? "arrowDown" : "circle", color: a.dir > 0 ? "#0f8a5f" : a.dir < 0 ? "#d23b3b" : "#d97706", size: niMarkSize(w), id: a.rows[0].id });
      });
      list.sort(function (a, b) { return a.time - b.time; });
    }
    try { if (!CT.niPlug) CT.niPlug = L.createSeriesMarkers(CT.candleS, list); else CT.niPlug.setMarkers(list); } catch (e) { CT.niPlug = null; }
  }
  function ctNiTip(p) {
    if (!CT.niTip) return;
    var rows = p && p.time !== undefined && p.point ? CT.niByTime[p.time] : null, rels = p && p.time !== undefined && p.point ? CT.relByTime[p.time] : null;
    if ((!rows || !rows.length) && (!rels || !rels.length)) { CT.niTip.classList.add("hidden"); return; }
    clear(CT.niTip);
    (rels || []).forEach(function (r) {
      var mv = ctRelMove(r);
      CT.niTip.appendChild(h("div", { class: "nitiprow", text: r.kind + " release " + new Date(r.ts * 1000).toISOString().slice(0, 16).replace("T", " ") + " UTC" + (mv === null ? "" : ": price " + (mv > 0 ? "+" : mv < 0 ? "−" : "") + Math.abs(mv).toFixed(2) + "% in the first hour") + ". " + ((CT.rel.data && CT.rel.data.reason) || "") }));
    });
    (rows || []).forEach(function (a) {
      a.rows.slice(0, 3).forEach(function (s) {
        CT.niTip.appendChild(h("div", { class: "nitiprow", text: (s.direction > 0 ? "▲ " : s.direction < 0 ? "▼ " : "● ") + s.magnitude + " " + s.category + " (" + s.horizon + ", " + (s.scorer === "claude" ? "model" : "rules") + "): " + s.title + (s.clusterMore > 0 ? " (+" + s.clusterMore + " more source" + (s.clusterMore > 1 ? "s" : "") + ")" : "") }));
        if (s.big) CT.niTip.appendChild(h("div", { class: "nitiprow faint", text: "   Why big: " + (s.bigReason || "flagged big") + (s.bigNote ? " · " + s.bigNote : "") }));
      });
      if (a.rows.length > 3) CT.niTip.appendChild(h("div", { class: "nitiprow faint", text: "+" + (a.rows.length - 3) + " more" }));
    });
    CT.niTip.classList.remove("hidden");
    CT.niTip.style.setProperty("left", Math.max(4, Math.min(p.point.x + 14, CT.box.clientWidth - 330)) + "px");
    CT.niTip.style.setProperty("top", Math.max(4, p.point.y + 14) + "px");
  }
  function ctNiDraw(box) {
    var d = CT.ni && CT.ni.data;
    if (!d) return;
    if (!d.ok) { box.appendChild(h("div", { class: "note faint ctrow", title: d.message || d.error || "", text: "News pressure: off" })); return; }
    var sc = d.scorer, p = d.pressure, col = p.score > 0 ? "good" : p.score < 0 ? "badc" : "";
    box.appendChild(h("div", { class: "note ctrow " + col, title: d.signNote + " " + d.label, text: "News pressure: " + niSigned(p.score) + "/10 · " + p.n + (isNum(p.nStories) && p.nStories !== p.n ? " events (" + p.nStories + " stories)" : " stories") }));
    if (isNum(p.rawUnclustered) && isNum(p.raw) && Math.abs(p.rawUnclustered - p.raw) >= 0.5) box.appendChild(h("div", { class: "note ctrow faint", title: (d.clusterNote || "") + " The raw sum (before the -10..+10 limit) is " + niSigned(p.raw) + " counting each event once, against " + niSigned(p.rawUnclustered) + " if every outlet's copy were added.", text: "Same event counted once: raw " + niSigned(p.raw) + " (was " + niSigned(p.rawUnclustered) + ")" }));
    if (d.clusterError) box.appendChild(h("div", { class: "note ctrow badc", text: d.clusterError }));
    var chips = h("div", { class: "chips" });
    if (sc.workerStale) chips.appendChild(ctChip("News scorer idle", "The news-impact worker has not reported for " + (isNum(sc.workerAgeSeconds) ? Math.round(sc.workerAgeSeconds / 60) + " min" : "a long time") + ". It starts with trade.sh (not with --no-news-impact). Scores shown are the last ones it wrote.", false));
    else if (sc.mode !== "claude") chips.appendChild(ctChip("Rule scorer", "Keyword-rule fallback is scoring (config/news_impact_rules.json)" + (sc.reason ? ": " + sc.reason : "") + ". The claude CLI is not scoring right now.", false));
    if (sc.pollError) chips.appendChild(ctChip("News poll failed", sc.pollError, true));
    if (chips.firstChild) box.appendChild(chips);
    (p.drivers || []).forEach(function (dv) {
      var arrow = dv.direction > 0 ? "▲" : "▼";
      box.appendChild(h("div", { class: "newsrow nidrv" }, h("span", { class: dv.direction > 0 ? "good" : "badc", title: "Contribution " + niSigned(dv.contribution, 2) + " (" + (dv.scorer === "claude" ? "model" : "rules") + ")", text: arrow + niSigned(dv.direction * dv.magnitude, 0) + " " }),
        h("span", { class: "faint", text: String(dv.category || "") + " " }), newsLink(dv, String(dv.title || ""))));
    });
    var hc = d.hit && d.hit[sc.mode === "claude" ? "claude" : "rules"], hm = d.hit && d.hit.claude && d.hit.claude.n ? d.hit.claude : hc;
    var detail = "Realised BTC move after each directional story over its own predicted horizon (Binance 1h candles, never before " + d.floorUtc.slice(0, 10) + "). Right = the move had the predicted sign. Base up = share of all scored stories whose BTC move was up (drift). Google News RSS only holds recent stories, so the look-back starts when the worker first ran" + (isNum(d.since) ? " (" + new Date(d.since * 1000).toISOString().slice(0, 16).replace("T", " ") + " UTC)" : "") + ". Model judgement, untested.";
    var line = hm && hm.n ? "Look-back (untested): " + hm.right + "/" + hm.n + " right" + (isNum(hm.meanUp) ? " · up " + niSigned(hm.meanUp, 2) + "%" : "") + (isNum(hm.meanDown) ? " · down " + niSigned(hm.meanDown, 2) + "%" : "") + (isNum(hm.baseUp) ? " · base up " + Math.round(hm.baseUp * 100) + "%" : "") : "Look-back (untested): n=0 so far";
    box.appendChild(h("div", { class: "note ctrow faint", title: detail, text: line }));
    var mk = h("input", { type: "checkbox", "aria-label": "Show news markers on the chart", onchange: function (e) { CT.ni.on = e.target.checked; ctPrefSet("nimark", CT.ni.on ? "1" : "0"); ctNiMarkers(); } });
    mk.checked = !!CT.ni.on;
    var sel = h("select", { "aria-label": "Which stories get a marker", title: "Big only (default): stories rated magnitude 3, or the scheduled CPI/FOMC release itself, each with the reason on hover. The other options show every story of at least that magnitude (1 small, 2 clear, 3 large). One marker per bar per direction.", onchange: function (e) { CT.ni.min = e.target.value === "big" ? 0 : parseInt(e.target.value, 10); ctPrefSet("nimin", e.target.value); ctNiMarkers(); } });
    [["big", "Big only (default)"], ["1", "≥ 1"], ["2", "≥ 2"], ["3", "≥ 3"]].forEach(function (m) { var o = h("option", { value: m[0], text: m[1] }); if ((m[0] === "big" && CT.ni.min === 0) || m[0] === String(CT.ni.min)) o.selected = true; sel.appendChild(o); });
    var rl = h("input", { type: "checkbox", "aria-label": "Show past CPI and FOMC releases on the chart", onchange: function (e) { CT.rel.on = e.target.checked; ctPrefSet("nirel", CT.rel.on ? "1" : "0"); ctNiMarkers(); } });
    rl.checked = !!CT.rel.on;
    box.appendChild(h("div", { class: "controls" }, h("label", { class: "tfl", title: "Chart markers: ▲ green bullish, ▼ red bearish, ● orange circle: big but direction unclear; hover a bar for the headline and the reason it is big" }, mk, " Markers"), sel));
    box.appendChild(h("div", { class: "controls" }, h("label", { class: "tfl", title: "Small grey squares on past bars at every CPI and FOMC release time (history to 2025-09, calendar from 2026-10). Hover for how price moved in the first hour. Direction is not predictable; volatility is higher." }, rl, " CPI/FOMC releases")));
  }
  function ctMacroDraw() {
    var box = ctBody("macro"); if (!box) return;
    var b = CT.brief;
    if (!b) box.appendChild(h("div", { class: "note", text: "Loading…" }));
    else if (!b.present) box.appendChild(h("div", { class: "note", title: b.message, text: "Macro: no brief" }));
    else {
      var lab = String(b.label || "").toLowerCase(), ne = nextEvent(b);
      lab = lab.charAt(0).toUpperCase() + lab.slice(1);
      box.appendChild(h("div", { class: "note ctrow" + (b.isToday ? "" : " badc"), title: (b.isToday ? "Brief " : "OLD brief ") + b.date.slice(5) + ", confidence " + b.confidence + ". Rule-based summary of macro conditions, not a forecast. " + ne.t,
        text: "Macro" + (b.isToday ? "" : " (old " + b.date.slice(5) + ")") + ": " + lab + " " + (b.total > 0 ? "+" : "") + b.total + "/" + b.maxAbs + " · next: " + ne.s }));
    }
    ctNiDraw(box);
  }
  function ctAlertsDraw() {
    var box = ctBody("alerts"); if (!box) return;
    var d = CT.radar;
    if (!d || !d.present) { box.appendChild(h("div", { class: "note", title: "No radar state (see the status chip above the chart).", text: "No radar state" })); return; }
    box.appendChild(h("div", { class: "note" + (d.stale ? " badc" : ""), title: (d.stale ? "STALE. " : "Live. ") + "Price " + chNum(d.price, 0) + (d.asia.mutedNow ? ". ASIA: muted." : "") + (d.marketClosed ? " Market closed." : ""),
      text: (d.stale ? "Stale · " : "") + chNum(d.price, 0) + (d.asia.mutedNow ? " · Asia muted" : "") + (d.marketClosed ? " · closed" : "") }));
    if (!d.alerts.length) box.appendChild(h("div", { class: "note faint", text: "No alerts" }));
    d.alerts.slice(-3).reverse().forEach(function (a) {
      box.appendChild(h("div", { class: "note ctrow", title: a.text, text: a.utc.slice(5, 16) + " " + a.kind + " " + a.tf + " " + a.tier + (a.muted ? " [muted]" : "") + (a.late ? " [LATE]" : "") }));
    });
  }
  function ctNewsDraw() {
    var box = ctBody("news"); if (!box) return;
    var nw = CT.news;
    if (!nw) { box.appendChild(h("div", { class: "note", text: "Loading…" })); return; }
    if (!nw.ok) {
      if (nw.loading) box.appendChild(h("div", { class: "note", title: "Fetching headlines (about 15 s the first time).", text: "Loading…" }));
      else box.appendChild(h("div", null, ctChip("News error", (nw.error || "No news.") + (nw.detail ? " Detail: " + nw.detail : ""), true)));
      return;
    }
    var chips = h("div", { class: "chips" });
    if (nw.report.failedCount > 0) chips.appendChild(ctChip(nw.report.failedCount + "/" + nw.report.queries + " feeds failed", nw.report.failedCount + " of " + nw.report.queries + " news feeds failed; showing the rest.", false));
    if (nw.stale) chips.appendChild(ctChip("News stale", "NEWS STALE: " + nw.warning, true));
    if (chips.firstChild) box.appendChild(chips);
    nw.items.slice(0, 5).forEach(function (it) {
      box.appendChild(h("div", { class: "newsrow" }, newsLink(it, it.title), h("span", { class: "faint", text: " " + it.source + ", " + newsAge(it.ageMinutes) })));
    });
  }
  function ctSide() { ctMacroDraw(); ctAlertsDraw(); ctNewsDraw(); ctRegSide(); ctClkDraw(); ctVpSide(); ctReachDraw(); }

  // Reach probability (decision D51): MODEL first-passage probability of touching each visible level within 1, 4 and 24 hours, next to the plain recent-history rate. Untested, no edge claim.
  function ctReachVisible(lv) {
    if (lv.src === "gex") return CT.gex.on;
    return CT.tfs[lv.tf] && TIER_RANK[lv.tier] >= CT.minTier;
  }
  function ctReachDraw() {
    var box = ctBody("reach"); if (!box) return;
    var r = CT.reach;
    if (!r) { box.appendChild(h("div", { class: "note", text: "Loading…" })); return; }
    if (!r.ok) { box.appendChild(h("div", null, ctChip("Reach unavailable", r.error || "No reach estimate.", false))); return; }
    var vis = r.levels.filter(ctReachVisible);
    var above = vis.filter(function (l) { return l.distancePct > 0; }).sort(function (a, b) { return a.distancePct - b.distancePct; }).slice(0, 2).reverse();
    var below = vis.filter(function (l) { return l.distancePct < 0; }).sort(function (a, b) { return b.distancePct - a.distancePct; }).slice(0, 2);
    var rows = above.concat(below);
    if (!rows.length) box.appendChild(h("div", { class: "note faint", title: "No visible level (zones need the radar; GEX levels need the GEX toggle).", text: "No levels" }));
    else {
      var tb = h("tbody");
      function pc(x) { return isNum(x) ? String(Math.round(x * 100)) : "-"; }
      rows.forEach(function (lv) {
        var cells = ["1h", "4h", "24h"].map(function (k) { return pc(lv.model[k]) + "·" + pc(lv.empirical[k].rate); }).join(" / ");
        var tip = ["1h", "4h", "24h"].map(function (k) { return k + ": model " + pct(lv.model[k], 0) + ", recent " + (lv.empirical[k].rate === null ? "n/a" : pct(lv.empirical[k].rate, 0) + " of " + lv.empirical[k].n + " overlapping starts"); }).join("; ");
        tb.appendChild(h("tr", { title: tip }, h("td", { class: "lv", title: lv.label, text: String(lv.label).replace(/ \((?:low|high) edge\)/, "") }), h("td", { class: "n num", text: chNum(lv.price, 0) }), h("td", { class: "n num", text: (lv.distancePct > 0 ? "+" : "") + lv.distancePct.toFixed(1) }), h("td", { class: "n num", text: cells })));
      });
      box.appendChild(h("table", { class: "reach" }, h("thead", null, h("tr", null, h("th", { text: "Level" }), h("th", { class: "n", text: "Px" }), h("th", { class: "n", text: "Δ%" }), h("th", { class: "n", title: "% chance to touch within 1h / 4h / 24h: model · recent history", text: "1h/4h/24h" }))), tb));
    }
    (r.notes || []).forEach(function (n) { box.appendChild(h("div", { class: "chips" }, ctChip("Note", n, false))); });
    box.appendChild(h("div", { class: "note faint ctrow", title: r.label + " Volatility " + pct(r.sigmaHour, 2) + " per sqrt(hour) from the last " + r.volWindowHours + " hourly returns. " + r.method, text: "% touch: model · recent" }));
  }
  var REG_NAMES = { TREND_UP: "TREND UP", TREND_DOWN: "TREND DOWN", RANGE: "RANGE", HIGH_VOL: "HIGH VOL" };
  function ctLoadRegime() {
    api("/api/quant/regime?live=1").then(function (d) { if (S.tab !== "chart") return; CT.reg.data = d; ctRegSide(); ctRegDraw(); })
      .catch(function (e) { CT.reg.data = { ok: false, error: "Could not load the regime (" + e.message + ")." }; ctRegSide(); ctRegDraw(); });
  }
  function ctRegSide() {
    var box = ctBody("regime"); if (!box) return;
    var d = CT.reg.data;
    if (!d) { box.appendChild(h("div", { class: "note", text: "Loading…" })); return; }
    if (d.ok === false || !d.current) { box.appendChild(h("div", { class: "note", text: d.error || "No regime yet." })); return; }
    var stay = isNum(d.expectedStayHours) ? " (expected stay ~" + Math.round(d.expectedStayHours) + "h)" : "";
    box.appendChild(h("div", { class: "note ctrow regnow", title: "Rule-based regime of the last closed hourly candle. Expected stay: " + (d.expectedStaySource || "") + ". In-sample, not proven.", text: "Regime now: " + (REG_NAMES[d.current] || d.current) + stay }));
    if (d.next4h) {                                                       // Q3 (D59): the 4-hour forecast from the historical matrix, most likely first
      var ABBR = { TREND_UP: "UP", TREND_DOWN: "DOWN", RANGE: "RANGE", HIGH_VOL: "HV" };
      var parts = Object.keys(d.next4h).sort(function (a, b) { return d.next4h[b] - d.next4h[a]; }).filter(function (k) { return d.next4h[k] >= 0.01; }).map(function (k) { return ABBR[k] + " " + Math.round(d.next4h[k] * 100) + "%"; });
      box.appendChild(h("div", { class: "note ctrow regnext", title: "Chance of each regime 4 hours after the last closed hourly candle (row of the hourly table raised to the 4th power, not a live clock), from the hourly transition table of 2024-10 to 2025-09 raised to the 4th power (Quant lab, Regime forecast). It describes how regimes behaved in that year; it is not a signal. In-sample, not proven.", text: "4 h after the last closed hour: " + parts.join(" · ") }));
    }
    box.appendChild(h("div", { class: "note faint ctrow", text: d.currentSince ? "since " + new Date(d.currentSince * 1000).toISOString().slice(5, 16).replace("T", " ") + " UTC · in-sample, not proven" : "in-sample, not proven" }));
  }
  // The thin regime band under the price. Each run is placed with the chart's own time scale (timeToCoordinate), so it follows zoom and scroll.
  function ctRegDraw() {
    var band = CT.reg.band; if (!band) return;
    var d = CT.reg.data, on = !!CT.regOn;
    band.classList.toggle("hidden", !on);
    if (!on) { ctChartFit(); return; }
    clear(band);
    if (!d || !d.ribbon || !CT.chart || !CT.tfSec) return;
    var w = CT.box.clientWidth, pw = 0;
    try { pw = CT.chart.priceScale("right").width(); } catch (e) {}
    var plot = Math.max(10, w - pw), ts = CT.chart.timeScale(), step = CT.tfSec;
    var svg = sv("svg", { "class": "regsvg", width: String(w), height: "10", viewBox: "0 0 " + w + " 10", preserveAspectRatio: "none" });
    function X(t) { var c = ts.timeToCoordinate(Math.floor(t / step) * step); return c === null || c === undefined ? null : c; }
    var first = CT.candles.length ? CT.candles[0][0] : 0, lastT = CT.candles.length ? CT.candles[CT.candles.length - 1][0] + step : 0;
    d.ribbon.forEach(function (r) {
      if (r[1] <= first || r[0] >= lastT) return;
      var a = r[0] <= first ? 0 : X(r[0]), b = r[1] >= lastT ? plot : X(r[1]);
      if (a === null || b === null) return;
      a = Math.max(0, a); b = Math.min(plot, b);
      if (b <= a) return;
      svg.appendChild(sv("rect", { "class": "rg rg" + r[2], x: a.toFixed(1), y: "0", width: (b - a).toFixed(1), height: "10" }));
    });
    band.appendChild(svg);
  }
  function ctLoadReach() {
    api("/api/reach?symbol=BTCUSDT" + (CT.gex.on ? "&gex=1" : "")).then(function (d) { if (S.tab !== "chart") return; CT.reach = d; ctSide(); })
      .catch(function () { CT.reach = { ok: false, error: "Could not load the reach estimate." }; ctSide(); });
  }
  function ctLoadNews() {
    api("/api/news").then(function (d) { CT.news = d; ctSide(); if (d.loading && S.tab === "chart") setTimeout(function () { if (S.tab === "chart") ctLoadNews(); }, 5000); })
      .catch(function () { CT.news = { ok: false, error: "Could not load the news." }; ctSide(); });
  }
  function renderChart() {
    ctStop();
    var tfm = /[#&]tf=(1m|5m|15m|1h|4h|1d)(?:&|$)/.exec(location.hash);          // #chart&tf=1h opens the chart on that timeframe (a link, not stored)
    if (tfm) CT.tf = tfm[1];
    var v = clear(document.getElementById("view-chart"));
    var bar = h("div", { class: "controls ctbar" });
    function seg(items, cur, on) {
      var g = h("span", { class: "seg" });
      items.forEach(function (it) { g.appendChild(h("button", { class: "segb" + (it.id === cur ? " on" : ""), text: it.label, onclick: function () { on(it.id); } })); });
      return g;
    }
    function rebuildBar() {
      clear(bar);
      bar.appendChild(seg(CT_SYMS, CT.sym, function (id) { CT.sym = id; ctLoadDrawings(); CT.radar = null; setOverlay("radar", []); rebuildBar(); ctLoadCandles(); ctLoadRadar(); }));
      bar.appendChild(seg(CT_TFLIST.map(function (t) { return { id: t, label: t }; }), CT.tf, function (id) { CT.tf = id; CT.press.data = null; rebuildBar(); ctLoadCandles(); ctLoadPressure(); }));
      function chk(label, key, after) {
        var c = h("input", { type: "checkbox", onchange: function (e) { CT[key] = e.target.checked; after(); } }); c.checked = !!CT[key];
        return h("label", { class: "tfl" }, c, " " + label);
      }
      bar.appendChild(chk("Volume", "vol", function () { if (CT.volS) CT.volS.applyOptions({ visible: CT.vol }); }));
      bar.appendChild(chk("EMA", "ema", function () { if (CT.e50) { CT.e50.applyOptions({ visible: CT.ema }); CT.e200.applyOptions({ visible: CT.ema }); } }));
      bar.appendChild(chk("RSI 14", "rsi", ctApplyRsi));
      bar.appendChild(chk("Regime", "regOn", ctRegDraw));
      var vpc = h("input", { type: "checkbox", "aria-label": "Show the volume profile", onchange: function (e) { CT.vp.on = e.target.checked; ctPrefSet("vpon", CT.vp.on ? "1" : "0"); ctVpLoad(); } }); vpc.checked = !!CT.vp.on;
      var vps = h("select", { "aria-label": "Volume profile lookback", title: "Lookback of the volume profile: 1 day (5-minute candles), 5 days (15-minute) or 20 days (hourly), from the same live feed as the chart", onchange: function (e) { CT.vp.days = parseInt(e.target.value, 10); ctPrefSet("vpdays", CT.vp.days); ctVpLoad(); } });
      [1, 5, 20].forEach(function (n) { var o = h("option", { value: String(n), text: n + (n === 1 ? " day" : " days") }); if (n === CT.vp.days) o.selected = true; vps.appendChild(o); });
      bar.appendChild(h("label", { class: "tfl vpbar", title: "Volume profile: horizontal histogram at the right edge of the chart with the POC (red) and the 70% value area (dashed). Zone labels then show a confluence score. In-sample, not proven." }, vpc, " Profile ", vps));
      bar.appendChild(h("span", { class: "muted", text: "Zones:" }));
      CT.autoBtn = h("button", { class: "segb", text: "Auto", title: "Choose the zone timeframes from the visible time span (one click returns to Auto)", onclick: function () { CT.auto = true; ctAutoUi(); try { ctApplyAuto(CT.chart.timeScale().getVisibleRange()); } catch (e) {} } });
      CT.autoLabel = h("span", { class: "muted", text: "" });
      bar.appendChild(CT.autoBtn); bar.appendChild(CT.autoLabel);
      CT.zoneCbs = {};
      CT_TFS_ALL.forEach(function (tf) {
        var c = h("input", { type: "checkbox", "aria-label": "Show " + tf + " zones", onchange: function (e) { CT.auto = false; CT.tfs[tf] = e.target.checked; ctAutoUi(); setOverlay("radar", ctZoneList()); ctReachRedraw(); } }); c.checked = !!CT.tfs[tf];
        CT.zoneCbs[tf] = c;
        bar.appendChild(h("label", { class: "tfl" }, c, h("span", { class: "sw tf" + tf }), " " + tf));
      });
      ctAutoUi();
      var ms = h("select", { "aria-label": "Minimum tier", title: "Minimum zone tier", onchange: function (e) { CT.minTier = parseInt(e.target.value, 10); setOverlay("radar", ctZoneList()); } });
      ["WEAK+", "MODERATE+", "STRONG+", "MAJOR"].forEach(function (t, i) { var o = h("option", { value: String(i), text: t }); if (i === CT.minTier) o.selected = true; ms.appendChild(o); });
      bar.appendChild(ms);
      CT.panelBtn = h("button", { class: "segb ctpanelbtn", text: "Hide panel", title: "Show or hide the side panel (the chart takes the full width)", onclick: function () { CT.panelOff = !CT.panelOff; ctPrefSet("paneloff", CT.panelOff ? "1" : "0"); ctApplyLayout(); } });
      var foot = "Live display from Binance spot (not Vantage prices); not a strategy metric and not research output. Zones come from the SR radar (unvalidated port, alert only, no edge shown). Times are UTC. Drawings are saved in this browser only (localStorage), per symbol. Charts: TradingView Lightweight Charts, Apache-2.0. Research only, not financial advice; this app cannot place orders.";
      var fpop = h("div", { class: "infopop abs hidden", text: foot });
      bar.appendChild(h("span", { class: "ctend" }, CT.panelBtn, ctInfo(foot, fpop), fpop)); ctApplyLayout();
    }
    CT.vp.on = ctPrefGet("vpon") === "1"; var vd = parseInt(ctPrefGet("vpdays"), 10); CT.vp.days = vd === 1 || vd === 5 || vd === 20 ? vd : 5;
    var vpm = /[#&]vp=(1|5|20)(?:&|$)/.exec(location.hash); if (vpm) { CT.vp.on = true; CT.vp.days = parseInt(vpm[1], 10); }          // #chart&tf=1h&vp=5 opens the chart with the volume profile on (a link, not stored)
    rebuildBar();
    v.appendChild(bar);
    CT.toolbar = h("div", { class: "ctrail", role: "toolbar", "aria-label": "Drawing tools" });
    CT_TOOLS.forEach(function (t) {
      CT.toolbar.appendChild(h("button", { class: "segb", "data-tool": t.id, text: t.short, title: t.label + ". Click, then click on the chart to place it. Esc cancels, Delete removes the selected drawing.", onclick: function () {
        if (!CT.dm) return;
        try { CT.dm.setTool(CT.dm.tool() === t.id ? null : t.id); } catch (e) {}
        ctToolButtons();
      } }));
    });
    CT.toolbar.appendChild(h("button", { class: "segb", text: "Hide", title: "Hide or show all drawings", onclick: function () { if (CT.dm) { try { CT.dm.setDrawingsVisible(!CT.dm.drawingsVisible()); } catch (e) {} } } }));
    CT.toolbar.appendChild(h("button", { class: "segb", text: "Clear", title: "Remove every drawing on this symbol (also from saved storage)", onclick: function () { if (CT.dm && window.confirm("Remove all drawings on this symbol?")) { try { CT.dm.clear(); ctSaveDrawings(); } catch (e) {} } } }));
    CT.warn = h("div", { class: "ctwarn" }); v.appendChild(CT.warn);
    CT.legend = h("div", { class: "mono ctlegend", text: "" });
    CT.box = h("div", { class: "chartbox" });
    CT.sec = { macro: ctSec("macro", "Macro", true, "Rule-based macro brief (not a forecast) and the next NFP/CPI/PPI/FOMC release from config/macro_blackouts.csv. News pressure is a model judgement of headlines (a language model via the local claude CLI, or transparent keyword rules as a fallback), a decayed sum over 24 h with a 6 h half-life, clipped to -10..+10. Untested, not a signal. The look-back starts when the worker first ran (Google News only holds recent stories); outcomes are BTC moves from Binance 1h candles, never before 2026-10-01."),
              alerts: ctSec("alerts", "Alerts", true, "Recent alerts from the SR radar: an unvalidated port, alert only, no edge shown. Price is Binance spot."),
              news: ctSec("news", "News", true, "Latest headlines from Google News RSS (outlet names in each row). Links open in a new tab."),
              press: ctSec("press", "Pressure", true, "Context, untested. CVD from Binance taker volume (cumulative from the first loaded bar), Coinbase premium % (Coinbase BTC-USD against Binance BTCUSDT), open-interest change % and funding. Descriptive public data, not a tested signal."),
              gex: ctSec("gex", "GEX", true, "Context, untested. BTC options gamma exposure from Deribit public data. The dealer sign is an assumption (hover the levels line for it). Not a tested signal."),
              regime: ctSec("regime", "Regime", true, "Rule-based label of the latest closed hourly candle: trend up, trend down, range or high volatility (config/quant_regime.json, D57). The expected stay is the average length of that regime in the allowed year 2024-10 to 2025-09. Descriptive context, in-sample, not proven; not a signal."),
              clock: ctSec("clock", "Session clock", true, "Q2 (D58). Volatility by UTC hour of the day over the allowed year 2024-10 to 2025-09, weekday or weekend as today is, with the Asia no-trade span shaded and the US open (DST aware), London fix and funding times marked. It shows how big moves usually are at this hour, never which way they go (hour-of-day returns do not persist). Descriptive, in-sample, not proven; the full version is in the Quant lab."),
              vprof: ctSec("vprof", "Volume profile", true, "Q2 (D58). Tick 'Profile' in the top bar. POC = the price with the most volume in the lookback, value area = the band holding 70% of it. Each visible SR zone gets a confluence score (2 if it holds the POC, plus 1 if it holds a high-volume node; weights fixed in config/quant_q2.json) shown in its label. Context for how much weight a level deserves; descriptive, in-sample, not proven; not a signal."),
              size: ctSec("size", "Size helper", true, "Q2 (D58). How many BTC CFD lots to trade so that a stop-out costs your planned pounds, using the ATR of the live candles. A calculator only: it reads no account, places no order and never touches the risk module. Contract size, minimum lot and the pound conversion are UNVERIFIED (config/cost_profiles.json). Lots are rounded down."),
              reach: ctSec("reach", "Reach", true, "Model first-passage probability of touching each visible level within 1h, 4h and 24h, next to the plain recent-history rate (overlapping starts). Untested, no edge claim.") };
    CT.side = h("aside", { class: "ctside" }, CT.sec.macro.det, CT.sec.alerts.det, CT.sec.news.det, CT.sec.regime.det, CT.sec.clock.det, CT.sec.vprof.det, CT.sec.size.det, CT.sec.press.det, CT.sec.gex.det, CT.sec.reach.det);
    CT.reg.band = h("div", { class: "regband hidden", title: "Regime of each hour: green trend up, red trend down, grey range, orange high volatility. In-sample, not proven." });
    CT.wrap = h("div", { class: "ctwrap" }, CT.toolbar, h("div", { class: "ctmain" }, CT.legend, CT.box, CT.reg.band), ctGrip(), CT.side);
    var pw = parseInt(ctPrefGet("panelw"), 10); CT.panelW = isFinite(pw) ? pw : CT_PANEL_DEF; CT.panelOff = ctPrefGet("paneloff") === "1";
    v.appendChild(CT.wrap); ctApplyLayout();
    if (!ctBuild(CT.box)) { ctWarn(["The charting library did not load (/vendor/lightweight-charts.js). The page cannot draw the chart."], true); return; }
    CT.niTip = h("div", { class: "nitip hidden" }); CT.box.appendChild(CT.niTip);
    CT.ni.on = ctPrefGet("nimark") !== "0"; var nm = parseInt(ctPrefGet("nimin"), 10); CT.ni.min = nm >= 1 && nm <= 3 ? nm : 0; CT.rel.on = ctPrefGet("nirel") !== "0";
    ctGexApply(CT.gex.data); ctSide(); ctGexDraw(); ctPressDraw(); ctLoadCandles(); ctLoadPressure(); ctLoadRadar(); ctLoadBrief(); ctLoadGex(); ctLoadNews(); ctLoadReach(); ctLoadNi(); ctLoadCal(); ctLoadRegime(); ctLoadClock(); ctVpLoad();
    if (window.TradeQuant && window.TradeQuant.sizeBox) { if (CT.sizeBox) CT.sizeBox.stop(); CT.sizeBox = window.TradeQuant.sizeBox({ compact: true }); CT.sec.size.body.appendChild(CT.sizeBox.el); CT.sizeBox.refresh(); }
    CT.timers.push(setInterval(function () { if (S.tab === "chart") { ctClkDraw(); if (CT.sizeBox) CT.sizeBox.refresh(); if (CT.vp.on) ctVpLoad(); } }, 120000));
    CT.timers.push(setInterval(function () { if (S.tab === "chart") ctLoadNi(); }, 60000));
    CT.timers.push(setInterval(function () { if (S.tab === "chart") ctLoadCandles(); }, 10000));
    CT.timers.push(setInterval(function () { if (S.tab === "chart") ctLoadRadar(); }, 15000));
    CT.timers.push(setInterval(function () { if (S.tab === "chart") ctLoadBrief(); }, 300000));
    CT.timers.push(setInterval(function () { if (S.tab === "chart") ctLoadGex(); }, 300000));
    CT.timers.push(setInterval(function () { if (S.tab === "chart") ctLoadNews(); }, 60000));
    CT.timers.push(setInterval(function () { if (S.tab === "chart") ctLoadReach(); }, 60000));
    CT.timers.push(setInterval(function () { if (S.tab === "chart") ctLoadPressure(); }, 30000));
    CT.timers.push(setInterval(function () { if (S.tab === "chart") ctLoadRegime(); }, 300000));
    CT.timers.push(setInterval(function () { if (S.tab === "chart") ctLoadCal(); }, 300000));
  }

  // ---------- Strategies tab: read-only render of context/strategies/*.md with a tiny safe markdown subset (headings, lists, bold). textContent only; no links, no HTML.
  function mdLine(parent, text) {
    text.split(/\*\*(.+?)\*\*/).forEach(function (part, i) { if (!part) return; parent.appendChild(i % 2 ? h("strong", { text: part }) : document.createTextNode(part)); });
    return parent;
  }
  function mdRender(text) {
    var box = h("div", { class: "md" }), ul = null;
    text.split("\n").forEach(function (ln, i) {
      if (ln.indexOf("- ") === 0) { if (!ul) { ul = h("ul", { class: "mlist" }); box.appendChild(ul); } ul.appendChild(mdLine(h("li"), ln.slice(2))); return; }
      ul = null;
      if (ln.indexOf("## ") === 0) box.appendChild(h("h2", { text: ln.slice(3) }));
      else if (ln.indexOf("# ") === 0) return;                           // the title is shown in the card header
      else if (ln.trim()) box.appendChild(mdLine(h("p"), ln));
    });
    return box;
  }
  // Strategies (work order 8): read-only spec sheets parsed from fixed headings, LIVE CHECK from existing GET endpoints (display only, no signal claim), journal record per tag. Read-only, text only.
  var ST = { sel: null, live: null, journal: null };
  var ST_ORDER = ["Thesis", "Market & session", "Setup conditions", "Entry", "Stop", "Targets/exits", "Position size", "Macro filter", "Invalidation", "Notes"];
  function stParse(f) {
    var meta = {}, secs = {}, cur = null, gaps = 0;
    String(f.text).split("\n").forEach(function (ln) {
      var m = /^## (.+)$/.exec(ln);
      if (m) { cur = m[1].trim(); secs[cur] = []; return; }
      if (cur === null) { var kv = /^(State|Status|Tag|Source):\s*(.*)$/.exec(ln); if (kv) meta[kv[1]] = kv[2]; return; }
      if (ln.indexOf("- ") === 0) secs[cur].push(ln.slice(2)); else if (ln.trim()) secs[cur].push(ln.trim());
    });
    Object.keys(secs).forEach(function (k) { secs[k].forEach(function (l) { if (l.indexOf("Owner to fill") >= 0) gaps++; }); });
    return { file: f.file, title: f.title, meta: meta, secs: secs, gaps: gaps };
  }
  function stLast(a) { return a && a.length ? a[a.length - 1].value : null; }
  // Does the strategy file's Setup or Macro section mention one of these words? Decides whether a context row is a main row or sits in the collapsed market-context block.
  function stMentions(cur, re) {
    var txt = ((cur.secs["Setup conditions"] || []).concat(cur.secs["Macro filter"] || [])).join(" ");
    return re.test(txt);
  }
  function stChecks(cur, D) {
    var file = cur.file, out = [], price = D.ch && D.ch.present && isNum(D.ch.price) ? D.ch.price : (D.cs && D.cs.length ? D.cs[D.cs.length - 1][4] : null);
    // conv: the threshold is a display convention, not a number from the strategy file. ctx: the row is market context the file does not mention (collapsed block).
    function add(k, state, text, conv, ctx) { out.push({ k: k, s: state, t: text, conv: !!conv, ctx: !!ctx }); }
    var hr = new Date().getUTCHours(), asia = hr >= 0 && hr < 8;
    var ev = null;
    if (D.brief && D.brief.present && D.brief.events && D.brief.events.covered) {
      var now = Date.now(), all = (D.brief.events.today || []).concat(D.brief.events.tomorrow || []).map(function (e) { return { e: e, t: Date.parse(e.release_utc) }; }).filter(function (x) { return isFinite(x.t) && x.t >= now - 1800000; }).sort(function (a, b) { return a.t - b.t; });
      ev = all.length ? { label: all[0].e.label, mins: Math.round((all[0].t - now) / 60000) } : { none: true };
    }
    var rsi = D.cs ? stLast(ctRsi(D.cs, 14)) : null;
    var dcs = D.ds && D.ds.length ? D.ds : null, e200 = dcs ? stLast(ctEma(dcs, 200)) : null, e50 = dcs ? stLast(ctEma(dcs, 50)) : null;      // EMA on DAILY closes (playbook: context line is daily)
    var zone = null;
    if (D.ch && D.ch.present && !D.ch.stale && price !== null) {
      D.ch.channels.forEach(function (c) { if ((c.tf === "1D" || c.tf === "5D") && TIER_RANK[c.tier] >= 1 && price >= c.bottom && price <= c.top * 1.005 && (!zone || c.score > zone.score)) zone = c; });
    }
    var dip = file === "channel_dip_buy.md";
    if (dip) add("SR support zone (MODERATE+, 1D/5D)", !D.ch || !D.ch.present || D.ch.stale || price === null ? "na" : zone ? "ok" : "no", zone ? zone.tf + " " + zone.tier + " " + fx(zone.score, 1) : "none at price", true);
    if (dip) add("Outside Asia 00:00-08:00 UTC", asia ? "no" : "ok", String(hr) + ":xx UTC");
    add("No NFP/CPI/PPI/FOMC within 30 min", ev === null ? "na" : ev.none ? "ok" : Math.abs(ev.mins) <= 30 ? "no" : "ok", ev === null ? "calendar missing" : ev.none ? "none today or tomorrow" : ev.label + " in " + ev.mins + " min");
    if (dip) add("RSI14 1h at or below 40 (context only)", rsi === null ? "na" : rsi <= 40 ? "ok" : "no", rsi === null ? "" : rsi.toFixed(0), true);
    add("Price above EMA200 daily (context only)", e200 === null || price === null ? "na" : price > e200 ? "ok" : "no", e200 === null ? "" : "EMA50 " + chNum(e50, 0) + " / EMA200 " + chNum(e200, 0) + " (daily)", true);
    var pm = D.pr && D.pr.ok && D.pr.premium && isNum(D.pr.premium.now) ? D.pr.premium.now : null, fu = D.pr && D.pr.ok && D.pr.funding ? D.pr.funding.rate : null;
    var mBrief = stMentions(cur, /brief|macro score/i), mNews = stMentions(cur, /news/i), mPrem = stMentions(cur, /premium|coinbase/i), mFund = stMentions(cur, /funding/i);
    add("Macro brief score at or above 0", !D.brief || !D.brief.present || !D.brief.isToday ? "na" : D.brief.total >= 0 ? "ok" : "no", !D.brief || !D.brief.present ? "" : (D.brief.isToday ? "" : "old brief ") + D.brief.label + " " + D.brief.total + "/" + D.brief.maxAbs, true, !mBrief);
    add("News pressure above -3", D.ni && D.ni.ok ? (D.ni.pressure.score > -3 ? "ok" : "no") : "na", D.ni && D.ni.ok ? niSigned(D.ni.pressure.score) + "/10" : "", true, !mNews);
    add("Coinbase premium at or above 0", pm === null ? "na" : pm >= 0 ? "ok" : "no", pm === null ? "" : (pm > 0 ? "+" : "") + pm.toFixed(3) + "%", true, !mPrem);
    add("Funding at or below 0.01% / 8h", fu === null ? "na" : fu <= 0.0001 ? "ok" : "no", fu === null ? "" : (fu * 100).toFixed(4) + "%", true, !mFund);
    if (dip) { add("Fear without bad news", "manual", "your judgement"); add("Macro unchanged since the first entry", "manual", "your judgement"); }
    else { add("Three valid candles form a zone; breakout sets the bias", "manual", "chart reading"); add("Retest holds", "manual", "rule not defined yet"); }
    return out;
  }
  function stLoadLive() {
    var ok = function (p) { return p.catch(function () { return null; }); };
    Promise.all([ok(api("/api/channels?symbol=BTCUSDT")), ok(api("/api/candles?symbol=BTCUSDT&tf=1h&limit=500")), ok(api("/api/brief")), ok(api("/api/news-impact")), ok(api("/api/pressure?symbol=BTCUSDT&tf=1h")), ok(api("/api/journal")), ok(api("/api/candles?symbol=BTCUSDT&tf=1d&limit=500"))]).then(function (r) {
      ST.live = { ch: r[0], cs: r[1] && r[1].ok ? r[1].candles.slice(0, -1) : null, brief: r[2], ni: r[3], pr: r[4], ds: r[6] && r[6].ok ? r[6].candles.slice(0, -1) : null }; ST.journal = r[5];
      if (S.tab === "strategies") stDraw();
    });
  }
  function stMark(state) { return state === "ok" ? "✓" : state === "no" ? "✗" : state === "manual" ? "manual" : "–"; }
  function stDraw() {
    var box = ST.out, d = ST.data;
    if (!box || !d) return;
    clear(box);
    var list = d.files.map(stParse), cur = list.filter(function (x) { return x.file === ST.sel; })[0] || list[0];
    ST.sel = cur.file;
    var rail = h("div", { class: "stlist" }, h("div", { class: "ntk stth", text: "STRATEGIES" }));
    list.forEach(function (x) {
      rail.appendChild(h("div", { class: "strow" + (x.file === ST.sel ? " sel" : ""), onclick: function () { ST.sel = x.file; stDraw(); } },
        h("div", { class: "stname", text: x.title.replace(/ \(.*$/, "") }),
        h("div", { class: "stsub" }, h("span", { class: "ststate", text: x.meta.State || "DRAFT" }), x.gaps ? h("span", { class: "stgap", text: x.gaps + " to fill" }) : h("span", { class: "dim", text: "complete" }))));
    });
    var main = h("div", { class: "stmain" });
    main.appendChild(h("div", { class: "sthead" }, h("div", { class: "sttitle", text: cur.title }), h("div", { class: "dim", text: "State " + (cur.meta.State || "DRAFT") + " · evidence: " + (cur.meta.Status || "none") })));
    // LIVE CHECK
    var live = h("div", { class: "stlive" }, h("div", { class: "ntk", text: "LIVE CHECK" }), h("span", { class: "info", title: "Display only, not a signal and not advice. Each row compares a live number with a fixed display threshold. Rows tagged conv use a display convention that your strategy file does not state: the SR zone row counts only 1D and 5D channels of tier MODERATE or higher and treats price as inside a zone up to 0.5% above its top (MODERATE+ and the 0.5% margin are conventions); RSI 40, brief score 0, news pressure -3, premium 0 and funding 0.01% are conventions too. RSI and EMA are context only (EMA50/200 are computed from the daily candles). Market-context rows the strategy file does not mention sit in the collapsed block. A tick does not mean 'trade'. Rows marked manual cannot be computed from our data. Data: radar, Binance 1h and 1d candles, morning brief, news impact, pressure feeds.", text: "ⓘ" }));
    var lt = h("table", { class: "stlt" }), lx = h("table", { class: "stlt" }), nctx = 0;
    function liveRow(tb, c) {
      tb.appendChild(h("tr", null, h("td", { class: "stk", text: c.k }), h("td", { class: "stconv", title: c.conv ? "display convention, not a number from your strategy file" : "", text: c.conv ? "conv" : "" }), h("td", { class: "stv " + c.s, text: stMark(c.s) }), h("td", { class: "dim", text: c.t })));
    }
    if (!ST.live) lt.appendChild(h("tr", null, h("td", { class: "dim", text: "loading…" })));
    else stChecks(cur, ST.live).forEach(function (c) { if (c.ctx) { nctx++; liveRow(lx, c); } else liveRow(lt, c); });
    live.appendChild(lt);
    if (nctx) live.appendChild(h("details", { class: "stctx" }, h("summary", { class: "dim", text: "market context (" + nctx + ", not in this strategy file)" }), lx));
    main.appendChild(live);
    // RECORD
    var tag = cur.meta.Tag, bt = ST.journal && ST.journal.present && ST.journal.byTag ? ST.journal.byTag[tag] : null, rec;
    if (bt && bt.n) rec = "n " + bt.n + " · win " + (isNum(bt.win_rate) ? pct(bt.win_rate, 0) : "n/a") + " · avg R " + (isNum(bt.mean_r) ? fx(bt.mean_r, 2) : "n/a") + (bt.underpowered ? " · under 30 trades" : "");
    else rec = "no trades logged" + (tag ? " (tag \"" + tag + "\")" : "");
    main.appendChild(h("div", { class: "strec" }, h("span", { class: "ntk", text: "RECORD " }), h("span", { text: rec })));
    // spec sheet
    var tb = h("table", { class: "stspec" }), keys = ST_ORDER.concat(Object.keys(cur.secs).filter(function (k) { return ST_ORDER.indexOf(k) < 0; }));
    keys.forEach(function (k) {
      var lines = cur.secs[k] || [], cell = h("td", { class: "stval" });
      if (!lines.length) cell.appendChild(h("div", { class: "stline stgapl", text: "missing section" }));
      lines.forEach(function (l) { cell.appendChild(h("div", { class: "stline" + (l.indexOf("Owner to fill") >= 0 ? " stgapl" : ""), text: l })); });
      tb.appendChild(h("tr", null, h("td", { class: "stlab", text: k.toUpperCase() }), cell));
    });
    main.appendChild(tb);
    main.appendChild(h("div", { class: "stfoot dim", text: "Edit: " + d.dir + cur.file + " (this page only displays it)" }));
    box.appendChild(rail); box.appendChild(main);
  }
  function renderStrategies() {
    var v = clear(document.getElementById("view-strategies"));
    ST.out = h("div", { class: "stwrap" }); v.appendChild(ST.out);
    api("/api/strategies").then(function (d) {
      if (!d.present) { ST.out.appendChild(h("div", { class: "ntmsg", text: d.message })); return; }
      ST.data = d; stDraw(); stLoadLive();
    }).catch(function (e) { ST.out.appendChild(h("div", { class: "ntmsg bad", text: "Could not load the strategies (" + e.message + ")." })); });
  }

  // ---------- Journal tab (your own logged trades): read-only table and per-group statistics. Descriptive only; no claim of edge.
  function renderJournal() {
    var v = clear(document.getElementById("view-journal"));
    v.appendChild(h("h1", { text: "Trade journal" }));
    v.appendChild(h("p", { class: "lead", text: "Your own trades, logged by hand with python3 -I scripts/journal.py (add, close, correct). This page only displays the file. The statistics are descriptive: no claim of edge is made, and with fewer than 30 closed trades no interval means much." }));
    var box = h("div"); v.appendChild(box);
    api("/api/journal").then(function (j) {
      if (!j.present) { box.appendChild(h("div", { class: "banner", text: j.message })); return; }
      box.appendChild(h("div", { class: "note", text: j.note + " Showing " + j.shown + " of " + j.count + " trades." }));
      function statRow(label, s) {
        return h("tr", null, h("td", { text: label }), h("td", { class: "n", text: String(s.n) }),
          h("td", { class: "mono", text: s.win_rate === null ? "n/a" : s.wins + " of " + s.n + " (" + pct(s.win_rate, 0) + ", interval " + pct(s.win_rate_ci95[0], 0) + " to " + pct(s.win_rate_ci95[1], 0) + ")" }),
          h("td", { class: "mono " + retClass(s.mean_return), text: s.mean_return === null ? "n/a" : pct(s.mean_return, 3, true) + (s.mean_return_ci95 ? " [" + pct(s.mean_return_ci95[0], 3, true) + ", " + pct(s.mean_return_ci95[1], 3, true) + "]" : " (no interval, n under 5)") }),
          h("td", { class: "mono " + retClass(s.mean_r), text: s.mean_r === null ? "n/a" : fx(s.mean_r, 2) + " (n " + s.n_r + ")" }),
          h("td", { class: "mono", text: isNum(s.profit_factor) ? fx(s.profit_factor, 2) : "n/a" }),
          h("td", { class: "mono " + retClass(s.total_points), text: fx(s.total_points, 0) }),
          h("td", { class: s.underpowered ? "badc" : "faint", text: s.underpowered ? "UNDERPOWERED (n under 30)" : "" }));
      }
      function statTable(title, groups) {
        box.appendChild(h("h2", { text: title }));
        var tb = h("tbody");
        Object.keys(groups).forEach(function (k) { tb.appendChild(statRow(k, groups[k])); });
        if (!Object.keys(groups).length) tb.appendChild(h("tr", null, h("td", { colspan: "8", class: "faint", text: "no closed trades yet" })));
        box.appendChild(h("div", { class: "tablewrap" }, h("table", null, h("thead", null, h("tr", null, h("th", { text: "Group" }), h("th", { text: "n" }), h("th", { text: "Wins" }), h("th", { text: "Mean price return" }), h("th", { text: "Mean R" }), h("th", { text: "Profit factor" }), h("th", { text: "Points" }), h("th", { text: "" }))), tb)));
      }
      statTable("All closed trades", { "ALL": j.overall });
      statTable("By tag (groups overlap)", j.byTag);
      statTable("By radar tier at entry", j.byTier);
      statTable("By macro-brief score at entry", j.byBrief);
      box.appendChild(h("h2", { text: "Trades (newest first)" }));
      var tb = h("tbody");
      j.rows.forEach(function (r) {
        tb.appendChild(h("tr", { class: r.voided ? "faint" : "" }, h("td", { class: "mono", text: r.id }), h("td", { class: "mono", text: r.entry_time }), h("td", { text: r.symbol + " " + r.side }),
          h("td", { class: "mono", text: r.entry_price + " x" + r.size }), h("td", { class: "mono", text: (r.stop === null ? "-" : r.stop) + " / " + (r.target === null ? "-" : r.target) }),
          h("td", { text: r.tags.join(", ") }), h("td", { text: r.radar_tier || "-" }), h("td", { class: "mono", text: r.brief_score === null ? "-" : (r.brief_score > 0 ? "+" : "") + r.brief_score }),
          h("td", { class: "mono " + retClass(r.ret), text: r.closed ? r.exit_price + " (" + r.reason + ") " + pct(r.ret, 2, true) + (r.r === null ? "" : ", " + fx(r.r, 2) + "R") : "open" }),
          h("td", { text: r.thesis + (r.voided ? " [VOID]" : "") + (r.corrections ? " [corrected " + r.corrections + "x]" : "") })));
      });
      box.appendChild(h("div", { class: "tablewrap" }, h("table", null, h("thead", null, h("tr", null, h("th", { text: "Id" }), h("th", { text: "Entry (UTC)" }), h("th", { text: "Trade" }), h("th", { text: "Price x lots" }), h("th", { text: "Stop / target" }), h("th", { text: "Tags" }), h("th", { text: "Radar tier" }), h("th", { text: "Brief" }), h("th", { text: "Result" }), h("th", { text: "Macro thesis" }))), tb)));
    }).catch(function (e) { box.appendChild(h("div", { class: "banner bad", text: "Could not load the journal (" + e.message + ")." })); });
  }

  // Lab (work order 8): FORWARD LOGS and REPLAY views, the research summary line, and a trimmer that moves long prose into an info icon (the text stays in the title attribute).
  function labTable(title, cols, rows, note) {
    var sec = h("section", { class: "lbsec" }, h("div", { class: "lbh" }, h("span", { class: "ntk", text: title }), note ? h("span", { class: "info", title: note, text: "ⓘ" }) : null));
    var tb = h("tbody"), hr = h("tr");
    cols.forEach(function (c) { hr.appendChild(h("th", { class: c[1] || "", text: c[0] })); });
    rows.forEach(function (r) { var tr = h("tr"); r.forEach(function (c, i) { tr.appendChild(h("td", { class: cols[i][1] || "", text: c === null || c === undefined ? "–" : String(c) })); }); tb.appendChild(tr); });
    if (!rows.length) tb.appendChild(h("tr", null, h("td", { class: "dim", colspan: String(cols.length), text: "no rows yet" })));
    sec.appendChild(h("div", { class: "tablewrap" }, h("table", null, h("thead", null, hr), tb)));
    return sec;
  }
  function renderForward() {
    var v = clear(document.getElementById("view-forward")), box = h("div", { class: "lbwrap" });
    v.appendChild(h("h1", { text: "Forward logs" })); v.appendChild(box);
    var ok = function (p) { return p.catch(function () { return null; }); };
    Promise.all([ok(api("/api/news-impact")), ok(api("/api/channels?symbol=BTCUSDT")), ok(api("/api/brief")), ok(api("/api/alerts"))]).then(function (r) {
      var ni = r[0], ch = r[1], br = r[2], al = r[3];
      var hit = ni && ni.ok ? ni.hit : null, hp = function (x) { return isNum(x) ? pct(x, 0) : "–"; }, mv = function (x) { return isNum(x) ? (x > 0 ? "+" : "") + x.toFixed(2) + "%" : "–"; };
      var NUM = ["n"];
      box.appendChild(labTable("NEWS IMPACT HIT RATE", [["SCORER"], ["N", "n"], ["RIGHT", "n"], ["HIT", "n"], ["MEAN UP", "n"], ["MEAN DOWN", "n"], ["BASE UP", "n"]],
        hit ? ["claude", "rules"].map(function (k) { var x = hit[k]; return [k === "claude" ? "model" : "rules", x.n, x.right, hp(x.hitRate), mv(x.meanUp), mv(x.meanDown), hp(x.baseUp)]; }) : [],
        "Model judgement, untested. Realised BTC move after each directional story over its own predicted horizon (Binance 1h candles, never before 2026-10-01). BASE UP is the share of all scored stories whose move was up (drift): compare it with HIT. Looks back only to when the worker first ran."));
      box.appendChild(labTable("RADAR ALERTS (LAST 12)", [["UTC"], ["KIND"], ["TF"], ["TIER"], ["MUTED"]],
        ch && ch.present ? ch.alerts.slice(-12).reverse().map(function (a) { return [a.utc.slice(5, 16), a.kind, a.tf, a.tier, a.muted ? "yes" : ""]; }) : [],
        "Alert record of the SR radar (alert only, unvalidated port, no edge shown). No base rate exists for these yet."));
      var f = br && br.present && br.forward ? br.forward : null;
      box.appendChild(labTable("MORNING BRIEF LOG", [["ITEM"], ["VALUE", "n"]], f ? [["logged days", f.logged], ["scored days", f.scored]].concat(f.base ? Object.keys(f.base).slice(0, 6).map(function (k) { return ["base " + k, typeof f.base[k] === "number" ? f.base[k].toFixed(3) : String(f.base[k]).slice(0, 40)]; }) : []) : [],
        "Rule-based score, forward only, not predictive. Base rates come from the brief's own forward log."));
      box.appendChild(labTable("ALERT LOOP (LAST 10)", [["UTC"], ["EVENT"], ["DELIVERY"]], al && al.recent ? al.recent.slice(-10).reverse().map(function (a) { return [String(a.utc || "").slice(5, 16), a.event, a.delivery || "dry-run"]; }) : [],
        "Dry-run loop; nothing is sent. Pressure pop-ups (D52) are not logged to a file yet, so they have no table here."));
    });
  }
  function renderReplay() {
    var v = clear(document.getElementById("view-replay"));
    if (window.TradeReplay && window.TradeReplay.render) window.TradeReplay.render(v);
    else v.appendChild(h("div", { class: "ntmsg bad", text: "The replay script did not load." }));
  }
  function renderQuant() {
    var v = clear(document.getElementById("view-quant"));
    if (window.TradeQuant && window.TradeQuant.render) window.TradeQuant.render(v);
    else v.appendChild(h("div", { class: "ntmsg bad", text: "The quant script did not load." }));
  }
  function labTrim(root) {
    var els = root.querySelectorAll(".lead, .note");
    for (var i = 0; i < els.length; i++) {
      var e = els[i], t = e.textContent;
      if (e.getAttribute("data-trim") || e.children.length || t.length <= 150) continue;
      e.setAttribute("data-trim", "1"); e.setAttribute("title", t);
      e.textContent = t.slice(0, 130).replace(/\s+\S*$/, "") + " … ⓘ";
    }
  }
  (function () {
    var m = document.querySelector("main");
    if (m && window.MutationObserver) new MutationObserver(function () { if (LAB_TABS.indexOf(S.tab) >= 0) labTrim(m); }).observe(m, { childList: true, subtree: true, characterData: false });
  })();

  // ---------- routing
  var LAB_TABS = ["journal", "forward", "overview", "runs", "compare", "periods", "conditions", "costs", "method", "replay", "quant", "alerts", "channels", "brief"];   // the research pages, all under the one Lab tab (hidden, never deleted)
  var TABS = ["chart", "news", "strategies", "forward", "replay", "quant", "overview", "runs", "periods", "conditions", "compare", "costs", "alerts", "channels", "brief", "journal", "method"];
  function writeHash() {
    var cmp = S.compare.map(encodeURIComponent).join(","), t = S.tab;
    if (S.tab === "compare") { if (cmp) t = "compare=" + cmp; }
    else {
      if (cmp) t += "&cmp=" + cmp;
      if (S.tab === "runs" && S.sel) t += "&sel=" + encodeURIComponent(S.sel);
    }
    history.replaceState(null, "", "#" + t);
  }
  function readHash() {
    var raw = location.hash.replace(/^#/, ""), parts = raw.split("&"), tab = "chart";
    parts.forEach(function (p) {
      var kv = p.split("="), k = kv[0], val = kv.slice(1).join("=");
      if (TABS.indexOf(k) >= 0) tab = k;
      if (k === "sel" && val) {
        var sid;
        try { sid = decodeURIComponent(val); } catch (e) { sid = ""; }
        if (knownRun(sid)) S.sel = sid;
      }
      if ((k === "compare" || k === "cmp") && val) {
        S.compare = val.split(",").map(function (x) { try { return decodeURIComponent(x); } catch (e) { return ""; } })
          .filter(function (id) { return !!knownRun(id); }).slice(0, MAX_COMPARE);
      }
    });
    return tab;
  }
  function setTab(t) {
    if (t === "lab") t = S.lastLab || "journal";
    var inLab = LAB_TABS.indexOf(t) >= 0;
    if (inLab) S.lastLab = t;
    if (S.tab === "chart" && t !== "chart") ctStop();
    if (S.tab === "replay" && t !== "replay" && window.TradeReplay && window.TradeReplay.stop) window.TradeReplay.stop();
    if (S.tab === "quant" && t !== "quant" && window.TradeQuant && window.TradeQuant.stop) window.TradeQuant.stop();
    document.getElementById("labnav").classList.toggle("hidden", !inLab);
    document.getElementById("statusbar").classList.toggle("hidden", ["overview", "runs", "compare", "periods", "conditions"].indexOf(t) < 0);
    var arch = document.getElementById("labarch"); if (arch) arch.open = ["alerts", "channels", "brief"].indexOf(t) >= 0;
    S.tab = t;
    TABS.forEach(function (n) { document.getElementById("view-" + n).classList.toggle("active", n === t); });
    var tabs = document.querySelectorAll("button.tab");
    for (var i = 0; i < tabs.length; i++) { var dt = tabs[i].getAttribute("data-tab"); tabs[i].classList.toggle("active", dt === t || (dt === "lab" && inLab)); }
    if (t !== "channels" && CH.timer) { clearInterval(CH.timer); CH.timer = null; }
    if (t !== "news" && NW.timer) { clearInterval(NW.timer); NW.timer = null; }
    if (t === "chart") renderChart(); else if (t === "news") renderNews(); else if (t === "strategies") renderStrategies(); else if (t === "overview") renderOverview(); else if (t === "runs") renderRuns(); else if (t === "method") renderMethod(); else if (t === "periods") renderPeriods();
    else if (t === "conditions") renderConditions(); else if (t === "costs") renderCosts(); else if (t === "alerts") renderAlerts(); else if (t === "channels") renderChannels(); else if (t === "brief") renderBrief(); else if (t === "journal") renderJournal(); else if (t === "forward") renderForward(); else if (t === "replay") renderReplay(); else if (t === "quant") renderQuant(); else renderCompare();
    writeHash();
    window.scrollTo(0, 0);
  }

  function boot() {
    var tabs = document.querySelectorAll("button.tab");
    for (var i = 0; i < tabs.length; i++) tabs[i].addEventListener("click", function (e) { setTab(e.currentTarget.getAttribute("data-tab")); });
    Promise.all([api("/api/status").catch(function () { return null; }), api("/api/runs").catch(function () { return { runs: [] }; }),
                 api("/api/families").catch(function () { return { families: [], selectionNote: "" }; }),
                 api("/api/phase4").catch(function () { return { present: false, families: [] }; })]).then(function (r) {
      S.p4 = r[3];
      S.status = r[0]; S.runs = r[1].runs || []; S.fams = r[2].families || []; S.selNote = r[2].selectionNote || ""; S.archiveStatus = r[2].archiveStatus || "";
      if (!S.sel && S.fams.length) S.sel = S.fams[0].representative.id;
      renderMarket(); renderStatusbar();
      renderBanner();
      setTab(readHash());
    });
  }
  boot();
})();
