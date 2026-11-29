"""Local trading app server (M1: read-only). Python standard library only.

    python3 -B -I app/server.py [--port 8765]

Binds 127.0.0.1 only. Every request is gated on the Host header (DNS-rebinding defence), the Origin header and
Sec-Fetch-Site (cross-site defence). GET and HEAD are read-only. The ONLY other routes are the two gated POSTs, /api/run-preview and /api/run-start: they exist
only when the page-run switch is on (config/RUNS_ENABLED.txt and --enable-runs), need our own Origin, a JSON body and the X-Requested-With header, and go through the
guarded, ledgered exploratory runner with a two-step confirm. Nothing else writes anything, executes code, reads an arbitrary file or takes a credential. Static files come from a fixed whitelist, API
run ids are looked up in an in-memory dict and never used as paths.
"""
import errno
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app.channels import SYMBOLS as CHANNEL_SYMBOLS, ChannelsView           # noqa: E402  (read-only view of the radar's state file, D42)
from app.brief import BriefView                 # noqa: E402  (read-only view of the morning macro brief files, work order 5)
from app.candles import CandlesView, SYMBOLS as CANDLE_SYMBOLS, TFS as CANDLE_TFS, DEFAULT_LIMIT as CANDLE_DEFAULT   # noqa: E402  (the one outbound call, D46)
from app.gex import GexView, DAYS as GEX_DAYS, SYMBOLS as GEX_SYMBOLS   # noqa: E402  (BTC options GEX from Deribit public data, live context only, D49)
from app.pressure import PressureView, SYMBOLS as PRESSURE_SYMBOLS   # noqa: E402  (CVD, Coinbase premium, futures open interest and funding, live context only, D52)
from app.reach import ReachView,SYMBOLS as REACH_SYMBOLS   # noqa: E402  (model reach probabilities of chart levels, live context only, D51)
from app.news import NewsView                  # noqa: E402  (headlines from Google News RSS, fetched server-side, live display only, D50)
from app.news_impact import NewsImpactView   # noqa: E402  (reads the cache files of the news-impact worker; never calls the claude CLI, D53)
from app import news_history                 # noqa: E402  (D56: reads data/news_history/*.json and one config file only; GET /api/news-history)
from app.quant import QuantView                 # noqa: E402  (Q1, D57: Monte Carlo and regime panels; historical windows only, never the sealed holdout)
from app.replay import ReplayView               # noqa: E402  (historical candles for practice replay; never the sealed holdout, D54/D55)
from app.strategies import StrategiesView     # noqa: E402  (read-only view of context/strategies)
from app.journal import JournalView            # noqa: E402  (read-only view of the trade journal file, work order 6)
from app.data import MAX_STR, Store, _clean   # noqa: E402
from app.views import Views, iso_to_day         # noqa: E402
from src.explore import runner                  # noqa: E402  (the guarded, ledgered exploratory run path)

HOST = "127.0.0.1"
DEFAULT_PORT = 8765
STATIC_DIR = os.path.join(ROOT, "app", "static")
STATIC = {                                   # URL path -> (file name, content type). The ONLY files ever served.
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/replay.js": ("replay.js", "text/javascript; charset=utf-8"),
    "/quant.js": ("quant.js", "text/javascript; charset=utf-8"),
    "/vendor/lightweight-charts.js": ("vendor/lightweight-charts.standalone.production.js", "text/javascript; charset=utf-8"),   # vendored TradingView Lightweight Charts 5.3.0, Apache-2.0
    "/vendor/lightweight-charts-drawing.js": ("vendor/lightweight-charts-drawing-0.9.0.umd.js", "text/javascript; charset=utf-8"),   # vendored drawing tools 0.9.0, MIT (D47)
}
MAX_QUERY = 2000
QUANT_MAX_QUERY = 14500          # only /api/quant/montecarlo: up to 1000 pasted numbers of at most 12 characters (13000 with commas) plus the other parameters, in one bounded GET parameter (D57, amended)
MAX_BODY = 8192
MAX_RESPONSE = 6_000_000
MAX_COMPARE = 4
SECURITY_HEADERS = (
    ("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                                "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"),
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
    ("Cache-Control", "no-store"),
)


class AppServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True       # fast restart after Ctrl-C; a live listener is detected separately by port_in_use()

    def __init__(self, port, store, run_paths=None, enable_runs=False, views=None, channels=None, brief=None, journal=None, candles=None, strategies=None, gex=None, news=None, reach=None, pressure=None, news_impact=None, replay=None, quant=None):
        super().__init__((HOST, port), Handler)
        self.store = store
        self.brief = brief if brief is not None else BriefView()
        self.journal = journal if journal is not None else JournalView()
        self.candles = candles if candles is not None else CandlesView()
        self.strategies = strategies if strategies is not None else StrategiesView()
        self.gex = gex if gex is not None else GexView()
        self.news = news if news is not None else NewsView()
        self.channels = channels if channels is not None else ChannelsView()
        self.reach = reach if reach is not None else ReachView(self.candles, self.channels, self.gex)
        self.pressure = pressure if pressure is not None else PressureView(self.candles)
        self.news_impact = news_impact if news_impact is not None else NewsImpactView()
        self.replay = replay if replay is not None else ReplayView()
        self.quant = quant if quant is not None else QuantView(candles=self.candles)
        self.views = views if views is not None else Views(store)
        self.enable_runs = bool(enable_runs and run_paths is not None)
        self.run_paths = run_paths
        self.job = {"state": "idle"}
        self.job_lock = threading.Lock()
        self.job_thread = None
        p = self.server_address[1]
        self.allowed_hosts = frozenset(["127.0.0.1:%d" % p, "localhost:%d" % p])
        self.allowed_origins = frozenset(["http://127.0.0.1:%d" % p, "http://localhost:%d" % p])


class Handler(BaseHTTPRequestHandler):
    server_version = "TradeApp"
    sys_version = ""
    protocol_version = "HTTP/1.0"          # one request per connection: no keep-alive state to confuse the gate

    # ---- plumbing
    def log_message(self, fmt, *args):     # quiet: only non-2xx are interesting
        pass

    def log_error(self, fmt, *args):
        sys.stderr.write("trade-app: %s %s\n" % (self.address_string(), (fmt % args)[:200]))

    def _send(self, code, body, ctype):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in SECURITY_HEADERS:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, code, obj):
        body = json.dumps(_clean(obj), allow_nan=False, separators=(",", ":"))
        if len(body) > MAX_RESPONSE:                      # bounded response sizes
            code, body = 500, '{"error":"response too large"}'
        self._send(code, body, "application/json; charset=utf-8")

    def _deny(self, code, msg):
        self._send(code, msg, "text/plain; charset=utf-8")

    def _gate(self):
        """Host, Origin and Sec-Fetch-Site checks on EVERY request. Returns True if the request may proceed."""
        host = self.headers.get("Host")
        if host is None or host.lower() not in self.server.allowed_hosts:
            self._deny(403, "forbidden")
            return False
        origin = self.headers.get("Origin")
        if origin is not None and origin not in self.server.allowed_origins:     # includes the literal "null"
            self._deny(403, "forbidden")
            return False
        sfs = self.headers.get("Sec-Fetch-Site")
        if sfs is not None and sfs not in ("same-origin", "none"):
            self._deny(403, "forbidden")
            return False
        return True

    # ---- methods
    def do_GET(self):
        self._handle()

    def do_HEAD(self):
        self._handle()

    def _not_allowed(self):
        if self._gate():
            self.send_response(405)
            self.send_header("Allow", "GET, HEAD")
            self.send_header("Content-Length", "0")
            for k, v in SECURITY_HEADERS:
                self.send_header(k, v)
            self.end_headers()

    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _not_allowed

    # ---- the only two POST routes: preview and start of an exploratory run
    def do_POST(self):
        if not self._gate():
            return
        path = urlsplit(self.path).path
        if path not in ("/api/run-preview", "/api/run-start"):
            self._deny(404, "not found")
            return
        # POST needs more than GET: our own Origin must be present, JSON content type, a custom header, a bounded body.
        if self.headers.get("Origin") is None or self.headers.get("X-Requested-With") != "trade-app":
            self._json(403, {"error": "forbidden"})
            return
        if not (self.headers.get("Content-Type") or "").lower().startswith("application/json"):
            self._json(415, {"error": "json only"})
            return
        if not self.server.enable_runs:
            self._json(403, {"error": "Running backtests from the page is switched off."})
            return
        try:
            n = int(self.headers.get("Content-Length", ""))
        except ValueError:
            n = -1
        if not (0 < n <= MAX_BODY):
            self._json(400, {"error": "bad body length"})
            return
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"error": "bad json"})
            return
        if not isinstance(body, dict) or not isinstance(body.get("request"), dict):
            self._json(400, {"error": "expected {request: {...}}"})
            return
        try:
            if path == "/api/run-preview":
                self._json(200, runner.preview(body["request"], self.server.run_paths))
            else:
                self._start_run(body)
        except runner.RunRefused as e:
            self._json(409 if isinstance(e, runner.RunBusy) else 400, {"error": runner.safe_text(str(e))})
        except Exception as e:
            sys.stderr.write("trade-app: internal error %s\n" % type(e).__name__)
            self._json(500, {"error": "internal error"})

    def _start_run(self, body):
        token = body.get("token")
        srv = self.server
        with srv.job_lock:
            if srv.job.get("state") == "running":
                raise runner.RunBusy("a run is already in progress")
            runner.preview(body["request"], srv.run_paths)          # fail fast on a bad request before a thread starts
            srv.job = {"state": "running", "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}

            def work(req=body["request"], tok=token):
                try:
                    res = runner.run_exploratory(req, srv.run_paths, tok)
                    srv.job = {"state": "done", "result": res}
                except runner.RunRefused as e:
                    srv.job = {"state": "error", "message": runner.safe_text(str(e))}
                except BaseException as e:            # incl. SystemExit from a guard: the state must never stick at "running"
                    sys.stderr.write("trade-app: run failed %s\n" % type(e).__name__)
                    srv.job = {"state": "error", "message": "the run failed unexpectedly"}
            t = threading.Thread(target=work, name="exploratory-run")
            srv.job_thread = t
            t.start()
        self._json(202, {"state": "running"})

    def _handle(self):
        if not self._gate():
            return
        raw = self.path
        cap = QUANT_MAX_QUERY if raw.startswith("/api/quant/montecarlo?") else MAX_QUERY
        if len(raw) > cap + 200 or not raw.startswith("/") or "\\" in raw or "\x00" in raw:
            self._deny(400, "bad request")
            return
        try:
            parts = urlsplit(raw)
        except ValueError:
            self._deny(400, "bad request")
            return
        if len(parts.query) > (QUANT_MAX_QUERY if parts.path == "/api/quant/montecarlo" else MAX_QUERY):
            self._deny(414, "uri too long")
            return
        path = parts.path
        try:
            if path in STATIC:
                self._static(path)
            elif path == "/api/phase4":
                self._json(200, self.server.store.phase4())
            elif path == "/api/method":
                self._json(200, self.server.store.method_text())
            elif path == "/api/health":
                self._json(200, {"ok": True})
            elif path == "/api/status":
                self._json(200, self.server.store.status())
            elif path == "/api/runs":
                self._json(200, {"runs": self.server.store.runs_list()})
            elif path == "/api/run-options":
                self._json(200, self._run_options())
            elif path == "/api/run-status":
                self._json(200, dict(self.server.job))
            elif path == "/api/explorations":
                self._json(200, self.server.store.explorations())
            elif path == "/api/families":
                self._json(200, self.server.store.families())
            elif path == "/api/run":
                self._api_run(parts.query)
            elif path in ("/api/trades", "/api/equity", "/api/periods"):
                self._api_view(path, parts.query)
            elif path == "/api/conditions":
                self._json(200, self.server.views.conditions())
            elif path == "/api/costs":
                self._json(200, self.server.views.costs())
            elif path == "/api/alerts":
                self._json(200, self.server.views.alerts())
            elif path == "/api/channels":
                try:
                    q = parse_qs(parts.query, keep_blank_values=True, strict_parsing=bool(parts.query))
                except ValueError:
                    q = {"?": []}
                sym = q.get("symbol", [None])
                if set(q) - {"symbol"} or len(sym) != 1 or (sym[0] is not None and sym[0] not in CHANNEL_SYMBOLS):     # the only parameter is ONE symbol id from a fixed whitelist
                    self._json(400, {"error": "unexpected parameter"})
                else:
                    self._json(200, self.server.channels.get(sym[0]))
            elif path == "/api/candles":
                self._api_candles(parts.query)
            elif path == "/api/pressure":
                try:
                    q = parse_qs(parts.query, keep_blank_values=True, max_num_fields=3, strict_parsing=bool(parts.query))
                except ValueError:
                    q = {"?": []}
                sym, tf = q.get("symbol", [None]), q.get("tf", [None])
                if set(q) - {"symbol", "tf"} or len(sym) != 1 or len(tf) != 1 or sym[0] not in PRESSURE_SYMBOLS or not self.server.pressure.valid(sym[0], tf[0]):
                    self._json(400, {"error": "give symbol (%s) and tf once each" % ", ".join(PRESSURE_SYMBOLS)})
                else:
                    code, body = self.server.pressure.get(sym[0], tf[0])
                    self._json(code, body)
            elif path == "/api/reach":
                try:
                    q = parse_qs(parts.query, keep_blank_values=True, max_num_fields=3, strict_parsing=bool(parts.query))
                except ValueError:
                    q = {"?": []}
                sym = q.get("symbol", [None])
                gx = q.get("gex", ["0"])
                if set(q) - {"symbol", "gex"} or len(sym) != 1 or sym[0] not in REACH_SYMBOLS or len(gx) != 1 or gx[0] not in ("0", "1"):
                    self._json(400, {"error": "give symbol once (%s) and optionally gex=0 or 1" % ", ".join(REACH_SYMBOLS)})
                else:
                    code, body = self.server.reach.get(sym[0], gx[0] == "1")
                    self._json(code, body)
            elif path == "/api/replay/info":
                if parts.query:
                    self._json(400, {"error": "unexpected parameter"})
                else:
                    self._json(200, self.server.replay.info())
            elif path == "/api/replay/candles":
                code, body = self.server.replay.candles(parts.query)
                self._json(code, body)
            elif path == "/api/replay/channels":
                code, body = self.server.replay.channels(parts.query)
                self._json(code, body)
            elif path == "/api/quant/regime":
                code, body = self.server.quant.regime(parts.query)
                self._json(code, body)
            elif path == "/api/quant/montecarlo":
                code, body = self.server.quant.montecarlo(parts.query)
                self._json(code, body)
            elif path == "/api/quant/clock":                    # Q2, D58
                code, body = self.server.quant.clock(parts.query)
                self._json(code, body)
            elif path == "/api/quant/size":
                code, body = self.server.quant.size(parts.query)
                self._json(code, body)
            elif path == "/api/quant/profile":
                code, body = self.server.quant.profile(parts.query)
                self._json(code, body)
            elif path == "/api/quant/confluence":
                code, body = self.server.quant.confluence(parts.query)
                self._json(code, body)
            elif path == "/api/quant/forecast":                 # Q3, D59
                code, body = self.server.quant.forecast(parts.query)
                self._json(code, body)
            elif path == "/api/quant/momentum":
                code, body = self.server.quant.momentum(parts.query)
                self._json(code, body)
            elif path == "/api/quant/grid":
                code, body = self.server.quant.grid(parts.query)
                self._json(code, body)
            elif path == "/api/news-calendar":
                if parts.query:                                 # no parameter exists: one local calendar
                    self._json(400, {"error": "unexpected parameter"})
                else:
                    self._json(200, news_history.calendar())
            elif path == "/api/news-history":
                code, body = news_history.get(parts.query)      # whitelisted params (category, limit) are validated inside the view
                self._json(code, body)
            elif path == "/api/news-impact":
                if parts.query:                                 # no parameter exists: the server reads one fixed cache folder
                    self._json(400, {"error": "unexpected parameter"})
                else:
                    code, body = self.server.news_impact.get()
                    self._json(code, body)
            elif path == "/api/news":
                if parts.query:                                 # no parameter exists: the server decides what to fetch
                    self._json(400, {"error": "unexpected parameter"})
                else:
                    code, body = self.server.news.get()
                    self._json(code, body)
            elif path == "/api/gex":
                self._api_gex(parts.query)
            elif path == "/api/strategies":
                if parts.query:
                    self._json(400, {"error": "unexpected parameter"})
                else:
                    self._json(200, self.server.strategies.get())
            elif path == "/api/brief":
                if parts.query:                                 # no parameter exists: the newest brief folder is chosen by the server
                    self._json(400, {"error": "unexpected parameter"})
                else:
                    self._json(200, self.server.brief.get())
            elif path == "/api/journal":
                if parts.query:                                 # no parameter exists: one fixed file
                    self._json(400, {"error": "unexpected parameter"})
                else:
                    self._json(200, self.server.journal.get())
            elif path == "/api/proven":
                self._json(200, self.server.views.proven(self.server.store.status(), self.server.store.phase4()))
            else:
                self._deny(404, "not found")
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:                         # never leak a traceback or a path to the client
            sys.stderr.write("trade-app: internal error %s\n" % type(e).__name__)
            try:
                self._json(500, {"error": "internal error"})
            except Exception:
                pass

    def _run_options(self):
        srv = self.server
        out = {"enabled": srv.enable_runs, "families": {}, "hypothesis": {"min": runner.HYPOTHESIS_MIN, "max": runner.HYPOTHESIS_MAX}}
        if not srv.enable_runs:
            out["message"] = ("Running backtests from the page is switched off. To switch it on, create the file "
                              "config/RUNS_ENABLED.txt and restart `trade`.")
            return out
        out["lock"] = runner.lock_status(srv.run_paths)
        try:
            al = runner.load_allowlist(srv.run_paths)
            out["families"] = {k: {"label": v.get("label", k), "params": v.get("params", {})} for k, v in al["families"].items()}
        except runner.RunRefused as e:
            out["enabled"] = False
            out["message"] = runner.safe_text(str(e))
        return out

    def _static(self, path):
        name, ctype = STATIC[path]
        try:
            with open(os.path.join(STATIC_DIR, name), "rb") as fh:
                body = fh.read()
        except OSError:
            self._deny(404, "not found")
            return
        self._send(200, body, ctype)

    def _api_view(self, path, query):
        """Read-only analysis views. Every parameter is validated against a fixed shape; ids are looked up in memory, never used as paths."""
        try:
            q = parse_qs(query, keep_blank_values=True, max_num_fields=10, strict_parsing=False)
        except ValueError:
            self._json(400, {"error": "bad query"})
            return
        allowed = {"/api/trades": {"id"}, "/api/equity": {"id", "from", "to"}, "/api/periods": {"group", "kind", "value", "from", "to"}}[path]
        if set(q) - allowed or any(len(v) != 1 for v in q.values()):
            self._json(400, {"error": "unexpected or repeated parameter"})
            return
        one = {k: v[0] for k, v in q.items()}
        views = self.server.views
        if path in ("/api/trades", "/api/equity"):
            rid = one.get("id", "")
            if not rid or len(rid) > MAX_STR:
                self._json(400, {"error": "give exactly one id"})
                return
            if path == "/api/trades":
                out = views.trades(rid)
            else:
                d_from = iso_to_day(one["from"]) if one.get("from") else None
                d_to = iso_to_day(one["to"]) if one.get("to") else None
                if (one.get("from") and d_from is None) or (one.get("to") and d_to is None):
                    self._json(400, {"error": "dates must look like 2023-01-31"})
                    return
                if d_from is not None and d_to is not None and d_from > d_to:
                    self._json(400, {"error": "the start date is after the end date"})
                    return
                out = views.equity(rid, d_from, d_to)
            if out is None:
                self._json(404, {"error": "unknown run id"})
            else:
                self._json(200, out)
            return
        group, kind = one.get("group", "phase3"), one.get("kind", "")
        if group not in ("phase3", "phase4", "phase5") or kind not in ("year", "regime", "range"):
            self._json(400, {"error": "group must be phase3, phase4 or phase5 and kind year, regime or range"})
            return
        value = one.get("value", "")
        d_from = d_to = None
        if kind == "year":
            if not (value.isascii() and value.isdigit() and 2018 <= int(value) <= 2026):
                self._json(400, {"error": "year must be 2018 to 2026"})
                return
        elif kind == "regime":
            if value not in ("bull", "bear", "range"):
                self._json(400, {"error": "regime must be bull, bear or range"})
                return
        else:
            d_from, d_to = iso_to_day(one.get("from", "")), iso_to_day(one.get("to", ""))
            if d_from is None or d_to is None or d_from > d_to:
                self._json(400, {"error": "give a valid from and to date (2023-01-31), from not after to"})
                return
        out = views.periods(group, kind, value, d_from, d_to)
        self._json(400 if "error" in out else 200, out)

    def _api_candles(self, query):
        """GET /api/candles?symbol=&tf=[&limit=]. Whitelisted symbol and timeframe, bounded limit; the server (never the page) talks to Binance (D46)."""
        try:
            q = parse_qs(query, keep_blank_values=True, max_num_fields=5, strict_parsing=bool(query))
        except ValueError:
            self._json(400, {"error": "bad query"})
            return
        if set(q) - {"symbol", "tf", "limit"} or any(len(v) != 1 for v in q.values()) or "symbol" not in q or "tf" not in q:
            self._json(400, {"error": "give symbol and tf (and optionally limit) once each"})
            return
        sym, tf, lim = q["symbol"][0], q["tf"][0], q.get("limit", [str(CANDLE_DEFAULT)])[0]
        if not (lim.isascii() and lim.isdigit() and len(lim) <= 4):
            self._json(400, {"error": "limit must be a whole number"})
            return
        view = self.server.candles
        if not view.valid(sym, tf, int(lim)):
            self._json(400, {"error": "symbol must be one of %s, tf one of %s, limit 1 to 1000" % (", ".join(CANDLE_SYMBOLS), ", ".join(CANDLE_TFS))})
            return
        code, body = view.get(sym, tf, int(lim))
        self._json(code, body)

    def _api_gex(self, query):
        """GET /api/gex?symbol=BTC[&days=all|30]: whitelisted values only; the server (never the page) talks to Deribit (D49)."""
        try:
            q = parse_qs(query, keep_blank_values=True, max_num_fields=3, strict_parsing=bool(query))
        except ValueError:
            self._json(400, {"error": "bad query"})
            return
        if set(q) - {"symbol", "days"} or any(len(v) != 1 for v in q.values()) or "symbol" not in q:
            self._json(400, {"error": "give symbol (and optionally days) once each"})
            return
        sym, days = q["symbol"][0], q.get("days", ["all"])[0]
        if sym not in GEX_SYMBOLS or days not in GEX_DAYS:
            self._json(400, {"error": "symbol must be one of %s, days one of %s" % (", ".join(GEX_SYMBOLS), ", ".join(GEX_DAYS))})
            return
        code, body = self.server.gex.get(sym, days)
        self._json(code, body)

    def _api_run(self, query):
        try:
            q = parse_qs(query, keep_blank_values=True, max_num_fields=10, strict_parsing=False)
        except ValueError:
            self._json(400, {"error": "bad query"})
            return
        ids = q.get("id", [])
        if len(ids) != 1 or not ids[0] or len(ids[0]) > MAX_STR:
            self._json(400, {"error": "give exactly one id"})
            return
        detail = self.server.store.run_detail(ids[0])
        if detail is None:
            self._json(404, {"error": "unknown run id"})
        else:
            self._json(200, detail)


# ---------------------------------------------------------------- startup
def port_in_use(port, host=HOST):
    """True if something already accepts connections on host:port (a wildcard listener also answers here)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(0.5)
    try:
        return s.connect_ex((host, port)) == 0
    finally:
        s.close()


def who_listens(port):
    """Best-effort `lsof` line(s) naming the listener. Read-only, bounded, never raises."""
    try:
        out = subprocess.run(["lsof", "-nP", "-i", "tcp:%d" % port, "-sTCP:LISTEN"], capture_output=True, text=True,
                             timeout=5).stdout
        return "\n".join(out.strip().splitlines()[:4]) or "(lsof found no listener name)"
    except Exception:
        return "(could not run lsof)"


def wait_for_job(server, on_interrupt=None, log=print):
    """If a backtest thread is still running, say so and wait for it (never abandon a half-written record)."""
    t = server.job_thread
    if t is not None and t.is_alive():
        if on_interrupt:
            on_interrupt()
        log("trade: a backtest is running, finishing it so the record stays complete. Ctrl-C again to force.", flush=True)
        t.join()
        return True
    return False


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    port = DEFAULT_PORT
    enable_runs = False
    if "--enable-runs" in argv:
        argv.remove("--enable-runs")
        enable_runs = True
    if argv:
        if len(argv) == 2 and argv[0] == "--port" and argv[1].isdigit() and 0 <= int(argv[1]) < 65536:
            port = int(argv[1])
        else:
            print("usage: server.py [--port N] [--enable-runs]", file=sys.stderr)
            return 2
    if port != 0 and port_in_use(port):
        print("trade: port %d is already in use, so I will not start. Listener:\n%s\n"
              "Stop that program first (or it may already be this app: open http://127.0.0.1:%d/)." % (
                  port, who_listens(port), port), file=sys.stderr)
        return 1
    try:
        server = AppServer(port, Store(), runner.real_paths() if enable_runs else None, enable_runs)
    except OSError as e:
        if e.errno == errno.EADDRINUSE:
            print("trade: port %d is already in use; not starting.\n%s" % (port, who_listens(port)), file=sys.stderr)
            return 1
        print("trade: cannot bind %s:%d (%s)" % (HOST, port, e.strerror), file=sys.stderr)
        return 1
    actual = server.server_address[1]

    def force(signum, frame):
        os._exit(1)

    def ignore(signum, frame):
        pass

    def stop(signum, frame):
        # shutdown() blocks until serve_forever exits, so call it from another thread (calling it in the handler deadlocks)
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, stop)      # explicit: a background job started by a shell may inherit SIGINT=ignored
    signal.signal(signal.SIGTERM, stop)
    print("trade: serving http://%s:%d/ (local only; backtest runs from the page %s). Ctrl-C to stop." % (
        HOST, actual, "ENABLED" if server.enable_runs else "switched off"), flush=True)
    try:
        server.serve_forever(poll_interval=0.2)
    finally:
        server.server_close()
        wait_for_job(server, on_interrupt=lambda: (signal.signal(signal.SIGINT, force), signal.signal(signal.SIGTERM, ignore)))
    print("trade: stopped", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
