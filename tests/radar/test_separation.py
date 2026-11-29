"""Decision D42, extended by D43 to every symbol folder (data/alerts/radar/<symbol>/): the LIVE radar cache (data/alerts/radar/, which holds daily highs and lows from inside the sealed holdout window) is reachable ONLY from the radar runner and the app.
THE TRADE JOURNAL (work order 6) is live-side too: scripts/journal.py captures the radar tier and the brief score at entry ONLY through the two existing read-only app accessors (app/channels.py and
app/brief.py), imports no live radar module and names no radar path; src/journal/ and app/journal.py never read the radar or the brief; research code (including the 234-trade attribution,
scripts/trade_attribution.py, which reads only the historical export and the dev market files) must not reach src/journal, app/ or scripts/journal.py and must not name data/journal.
THE MORNING BRIEF (work order 5) is live-side information, not research: src/brief/market.py is a third, read-only reader of the radar state and daily cache (it imports no live
radar module and writes nothing there), scripts/macro_brief.py is excluded from the research list on purpose, and no research file may reach src/brief/market.py or name data/brief.
Research code must never import the live modules or open the cache. Three independent proofs: (1) the static import graph, (2) a source scan for the cache paths, (3) a fresh interpreter
that imports every research entry point and lists which modules got loaded."""
import ast
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LIVE = {"src.radar.cache", "src.radar.live", "src.radar.service", "src.radar.symbols"}
LIVE_FILES = {"src/radar/cache.py", "src/radar/live.py", "src/radar/service.py", "src/radar/symbols.py"}
LIVE_NET = {"app/candles.py", "app/gex.py", "app/news.py", "app/reach.py", "app/pressure.py", "app/news_impact.py", "src/brief/net.py"}        # cockpit (D46, D49): the live candle and options fetchers; src/gex/ is added dynamically (live_net_files)
LIVE_NET_NAMES = ("app.candles", "app.gex", "app.news", "app.reach", "app.pressure", "src.pressure", "scripts.pressure_watch", "app.news_impact", "src.news_impact", "scripts.news_impact_watch", "src.gex", "src.news", "src.reach", "src.brief.net", "api.binance.com/api/v3/klines", "deribit.com")


def live_net_files():
    out = set(LIVE_NET)
    for pkg in ("gex", "news", "reach", "pressure", "news_impact"):
        d = os.path.join(ROOT, "src", pkg)
        if os.path.isdir(d):
            out |= {os.path.join("src", pkg, f) for f in os.listdir(d) if f.endswith(".py")}
    return out


BRIEF_READER = "src/brief/market.py"        # work order 5: the one brief module that READS the radar folder; research files must not reach it either (checked below)
NOT_RESEARCH = ("sr_radar.py", "alerts.py", "macro_brief.py", "journal.py", "pressure_watch.py", "news_impact_watch.py", "news_history_study.py", "q3_results.py")        # live-side entry points: the radar runner, the alert runner, the morning brief and the trade journal (explicitly NOT research)
ALLOWED_TO_USE_LIVE = {"scripts/sr_radar.py", "src/radar/service.py", "app/channels.py"}       # app/channels.py reads state.json by path; it imports none of them (checked below)
RESEARCH_DIRS = ("src/backtester", "src/explore", "src/strategies", "src/export", "src/data", "src/engine")
RESEARCH_RADAR = ("src/radar/__init__.py", "src/radar/candles.py", "src/radar/channels.py", "src/radar/score.py", "src/radar/touch.py", "src/radar/indicators.py", "src/radar/study.py")
PATH_MARKERS = ("data/alerts", "data/brief", "data/journal", "radar/state", "radar/PAXGUSDT", "daily_ohlc", "state.json", "alerts.jsonl")
MARKET_MARKERS = ("PAXG",)                  # the live-only markets (D43): no research file may name them (GLD / GC=F style research proxies are a different, ledgered matter)


def py_files(rel_dir):
    out = []
    for base, dirs, files in os.walk(os.path.join(ROOT, rel_dir)):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        out += [os.path.relpath(os.path.join(base, f), ROOT) for f in files if f.endswith(".py")]
    return sorted(out)


def research_files():
    out = []
    for d in RESEARCH_DIRS:
        if os.path.isdir(os.path.join(ROOT, d)):
            out += py_files(d)
    out += [f for f in RESEARCH_RADAR]
    out += [f"scripts/{n}" for n in sorted(os.listdir(os.path.join(ROOT, "scripts"))) if n.endswith(".py") and n not in NOT_RESEARCH]
    return sorted(set(out))


def module_of(rel):
    return rel[:-3].replace("/", ".").replace(".__init__", "")


def imports_of(rel):
    """Module names a file imports (absolute, relative resolved against its package)."""
    with open(os.path.join(ROOT, rel)) as fh:
        tree = ast.parse(fh.read(), rel)
    pkg = module_of(rel).rsplit(".", 1)[0] if "." in module_of(rel) else ""
    if rel.endswith("__init__.py"):
        pkg = module_of(rel)
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            out |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            if n.level:
                base = pkg.split(".")
                base = base[:len(base) - (n.level - 1)]
                mod = ".".join(base + ([n.module] if n.module else []))
            else:
                mod = n.module or ""
            out.add(mod)
            out |= {mod + "." + a.name for a in n.names}
    return out


def to_file(mod):
    for cand in (mod.replace(".", "/") + ".py", mod.replace(".", "/") + "/__init__.py"):
        if os.path.exists(os.path.join(ROOT, cand)):
            return cand
    return None


def closure(rel):
    seen, todo = set(), [rel]
    while todo:
        f = todo.pop()
        if f in seen:
            continue
        seen.add(f)
        for m in imports_of(f):
            g = to_file(m) if (m.startswith("src") or m.startswith("app")) else None
            if g and g not in seen:
                todo.append(g)
    return seen


class StaticImportGraph(unittest.TestCase):
    def test_research_files_found(self):
        fs = research_files()
        self.assertGreater(len(fs), 20)
        self.assertIn("src/radar/study.py", fs)
        self.assertIn("scripts/phase3_run.py", fs)
        self.assertIn("src/backtester/splits.py", fs)

    def test_no_research_file_reaches_the_live_modules_directly_or_transitively(self):
        for rel in research_files():
            reach = closure(rel)
            bad = reach & (LIVE_FILES | {BRIEF_READER})
            self.assertFalse(bad, "%s can reach live module(s) %s" % (rel, sorted(bad)))

    def test_no_research_file_reaches_or_names_the_live_network_fetchers(self):
        live = live_net_files()
        self.assertIn("app/candles.py", live)
        for rel in research_files():
            bad = closure(rel) & live
            self.assertFalse(bad, "%s can reach live fetcher(s) %s" % (rel, sorted(bad)))
            with open(os.path.join(ROOT, rel)) as fh:
                src = fh.read()
            for name in LIVE_NET_NAMES:
                if rel == "src/brief/net.py":
                    continue
                self.assertNotIn(name, src, "%s names %s" % (rel, name))

    def test_the_live_fetchers_are_only_imported_by_the_app_and_the_live_side(self):
        live = live_net_files()
        allowed = {"app/server.py", "app/candles.py", "app/gex.py", "app/news.py", "app/reach.py", "app/pressure.py", "app/news_impact.py"}
        for d in ("src", "app", "scripts"):
            for rel in py_files(d):
                hit = {m for m in imports_of(rel) if m in {module_of(f) for f in live}}
                if hit and rel not in allowed:
                    self.assertTrue(rel.startswith("src/brief/") or rel.startswith("src/gex/") or rel.startswith("src/news/") or rel.startswith("src/reach/") or rel.startswith("src/pressure/") or rel.startswith("src/news_impact/") or rel == "src/replay/store.py" or (rel.startswith("scripts/") and os.path.basename(rel) in NOT_RESEARCH), "%s imports %s" % (rel, sorted(hit)))

    def test_only_the_runner_and_service_import_the_live_modules(self):
        users = set()
        for d in ("src", "app", "scripts"):
            for rel in py_files(d):
                if imports_of(rel) & LIVE:
                    users.add(rel)
        for rel in users:
            self.assertIn(rel, ALLOWED_TO_USE_LIVE | LIVE_FILES, rel)
        self.assertIn("scripts/sr_radar.py", users)
        self.assertIn("src/radar/service.py", users)                    # service imports cache and live (relative)

    def test_the_alert_layer_does_not_import_the_radar_and_the_radar_modules_do_not_import_the_alert_internals(self):
        for rel in py_files("src/alerts"):
            self.assertFalse({m for m in imports_of(rel) if m.startswith("src.radar")}, rel)
        allowed_alerts = {"src.alerts.macro_calendar", "src.alerts.sender"}                      # the two pieces the service reuses; the safety gates are not touched
        for rel in py_files("src/radar") + ["scripts/sr_radar.py"]:
            used = {m for m in imports_of(rel) if m.startswith("src.alerts")}
            self.assertTrue(all(any(m == a or m.startswith(a + ".") for a in allowed_alerts) or m == "src.alerts" for m in used), (rel, used))

    def test_the_study_module_imports_nothing_that_could_spend_a_trial(self):
        allowed_std = {"csv", "os", "random", "re", "array", "bisect"}
        allowed_radar = {"src.radar", "src.radar.candles", "src.radar.channels", "src.radar.score", "src.radar.touch"}
        mods = imports_of("src/radar/study.py")
        extra = {m for m in mods if m.split(".")[0] not in allowed_std and m not in allowed_radar}
        self.assertEqual(extra, set())
        for bad in ("ledger", "backtester", "explore", "engine", "phase3", "unlock", "holdout"):
            self.assertFalse([m for m in mods if bad in m], bad)


class SourceScan(unittest.TestCase):
    def test_no_research_file_names_the_cache_paths(self):
        for rel in research_files():
            with open(os.path.join(ROOT, rel)) as fh:
                tree = ast.parse(fh.read(), rel)
            for n in ast.walk(tree):
                if isinstance(n, ast.Constant) and isinstance(n.value, str):
                    v = n.value
                    if len(v) > 120:                                    # docstrings and long prose may talk about the cache; paths are short
                        continue
                    for mk in PATH_MARKERS:
                        self.assertNotIn(mk, v, "%s mentions %r in a string constant" % (rel, mk))

    def test_no_research_file_names_a_live_only_market_or_a_symbol_cache_folder(self):
        from src.radar import symbols
        folders = [s.subdir for s in symbols.SYMBOLS.values() if s.subdir]
        self.assertIn("PAXGUSDT", folders)
        for rel in research_files():
            with open(os.path.join(ROOT, rel)) as fh:
                tree = ast.parse(fh.read(), rel)
            for n in ast.walk(tree):
                if isinstance(n, ast.Constant) and isinstance(n.value, str) and len(n.value) <= 120:
                    for mk in MARKET_MARKERS + tuple(folders):
                        self.assertNotIn(mk, n.value, "%s names the live-only market or folder %r" % (rel, mk))

    def test_every_symbol_cache_folder_is_inside_data_alerts_radar_and_git_ignored_and_no_stray_folder_exists(self):
        from src.radar import cache, symbols
        radar = os.path.realpath(cache.RADAR_DIR)
        known = set()
        for s in symbols.SYMBOLS.values():
            d = os.path.realpath(cache.symbol_dir(s))
            self.assertTrue(d == radar or os.path.dirname(d) == radar, d)
            known.add(d)
            r = subprocess.run(["git", "check-ignore", "-q", os.path.relpath(os.path.join(d, "state.json"), ROOT)], cwd=ROOT, capture_output=True)
            self.assertEqual(r.returncode, 0, "%s must be git-ignored" % d)
        if os.path.isdir(radar):
            for name in os.listdir(radar):
                full = os.path.join(radar, name)
                if os.path.isdir(full):
                    self.assertIn(os.path.realpath(full), known, "unknown folder under data/alerts/radar: %s" % name)

    def test_the_symbol_module_is_not_imported_by_the_research_radar_modules(self):
        for rel in RESEARCH_RADAR:
            self.assertFalse({m for m in imports_of(rel) if m.endswith("symbols")}, rel)

    def test_only_the_cache_module_and_the_app_view_name_the_radar_state_path(self):
        owners = set()
        for d in ("src", "app", "scripts"):
            for rel in py_files(d):
                with open(os.path.join(ROOT, rel)) as fh:
                    tree = ast.parse(fh.read(), rel)
                for n in ast.walk(tree):
                    if isinstance(n, ast.Constant) and isinstance(n.value, str) and len(n.value) < 60 and n.value == "radar":
                        owners.add(rel)
        # src/brief/market.py (work order 5) is a third, READ-ONLY owner: the morning brief is live-side information, never research. It opens state.json and daily_ohlc.csv for reading,
        # imports no live radar module, and writes nothing there (tests/brief/test_brief.py). Deliberate extension, to be confirmed by the reviewer.
        self.assertEqual(owners, {"src/radar/cache.py", "app/channels.py", "src/brief/market.py"})

    def test_the_app_view_and_the_cache_agree_on_the_state_file(self):
        from app import channels as app_channels
        from src.radar import cache
        self.assertEqual(os.path.realpath(app_channels.STATE_PATH), os.path.realpath(cache.STATE_PATH))
        self.assertTrue(os.path.realpath(cache.RADAR_DIR).startswith(os.path.realpath(os.path.join(ROOT, "data", "alerts"))))

    def test_the_morning_brief_script_is_excluded_from_research_on_purpose_and_reaches_the_reader(self):
        self.assertNotIn("scripts/macro_brief.py", research_files())
        self.assertIn(BRIEF_READER, closure("scripts/macro_brief.py"))
        self.assertIn("scripts/phase3_run.py", research_files())

    def test_the_brief_output_directory_is_git_ignored(self):
        r = subprocess.run(["git", "check-ignore", "-q", "data/brief/2026-01-01/items.json"], cwd=ROOT, capture_output=True)
        self.assertEqual(r.returncode, 0, "data/brief must be git-ignored")

    def test_the_attribution_output_directory_is_git_ignored_and_untracked(self):
        r = subprocess.run(["git", "check-ignore", "-q", "data/attribution/results.json"], cwd=ROOT, capture_output=True)
        self.assertEqual(r.returncode, 0, "data/attribution must be git-ignored (it holds results about the real account)")
        r = subprocess.run(["git", "ls-files", "data/attribution"], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "", "data/attribution must not be tracked")

    def test_the_cache_directory_is_git_ignored(self):
        r = subprocess.run(["git", "check-ignore", "-q", "data/alerts/radar/state.json"], cwd=ROOT, capture_output=True)
        self.assertEqual(r.returncode, 0, "data/alerts/radar must be git-ignored")


class JournalSeparation(unittest.TestCase):
    """Work order 6. The journal reads the live side only through the app accessors; research never reaches the journal."""

    def test_the_journal_script_is_live_side_not_research(self):
        self.assertNotIn("scripts/journal.py", research_files())
        self.assertIn("scripts/trade_attribution.py", research_files())          # the attribution IS research and is held to every rule above

    def test_the_journal_script_reaches_neither_the_live_radar_modules_nor_the_brief_reader_by_import(self):
        reach = closure("scripts/journal.py")
        self.assertFalse(reach & (LIVE_FILES | {BRIEF_READER}), sorted(reach & (LIVE_FILES | {BRIEF_READER})))
        self.assertFalse({m for m in imports_of("scripts/journal.py") if m in LIVE or m.startswith("src.radar")})

    def test_the_journal_script_uses_the_two_app_accessors_and_names_no_radar_path(self):
        src = open(os.path.join(ROOT, "scripts/journal.py")).read()
        self.assertIn("from app.channels import ChannelsView", src)
        self.assertIn("from app.brief import BriefView", src)
        tree = ast.parse(src)
        for rel in ("scripts/journal.py", "src/journal/store.py", "app/journal.py"):
            with open(os.path.join(ROOT, rel)) as fh:
                tree = ast.parse(fh.read(), rel)
            for n in ast.walk(tree):
                if isinstance(n, ast.Constant) and isinstance(n.value, str) and len(n.value) <= 120:
                    for mk in ("data/alerts", "data/brief", "radar/state", "daily_ohlc", "state.json", "alerts.jsonl", "forward_log"):
                        self.assertNotIn(mk, n.value, "%s names %r" % (rel, mk))

    def test_the_journal_store_and_view_import_no_radar_or_brief_module(self):
        for rel in ("src/journal/store.py", "app/journal.py"):
            reach = closure(rel)
            self.assertFalse({f for f in reach if f.startswith("src/radar") or f.startswith("src/brief") or f in ("app/channels.py", "app/brief.py")}, rel)

    def test_no_research_file_reaches_the_journal_or_the_app(self):
        for rel in research_files():
            reach = closure(rel)
            bad = {f for f in reach if f.startswith("src/journal") or f.startswith("app/") or f == "scripts/journal.py"}
            self.assertFalse(bad, "%s reaches %s" % (rel, sorted(bad)))

    def test_the_view_and_the_store_agree_on_the_journal_file_and_it_is_git_ignored(self):
        from app import journal as app_journal
        from src.journal import store
        self.assertEqual(os.path.realpath(app_journal.JOURNAL_PATH), os.path.realpath(store.JOURNAL_PATH))
        r = subprocess.run(["git", "check-ignore", "-q", "data/journal/journal.jsonl"], cwd=ROOT, capture_output=True)
        self.assertEqual(r.returncode, 0, "data/journal must be git-ignored")


class FreshInterpreter(unittest.TestCase):
    def test_importing_every_research_entry_point_never_loads_a_live_module(self):
        code = (
            "import sys, importlib.util, os\n"
            "sys.path.insert(0, %r)\n"
            "import src.radar.study, src.radar.channels, src.radar.score, src.radar.touch, src.radar.indicators, src.radar.candles\n"
            "import src.backtester.splits, src.backtester.engine, src.backtester.ledger, src.explore.runner, src.explore.conditions\n"
            "for name in ('phase3_run', 'phase4_search', 'phase5_search', 'phase5_drift_check', 'regime_recut'):\n"
            "    p = os.path.join(%r, 'scripts', name + '.py')\n"
            "    s = importlib.util.spec_from_file_location(name, p); m = importlib.util.module_from_spec(s); s.loader.exec_module(m)\n"
            "bad = sorted(m for m in sys.modules if m in ('src.radar.cache', 'src.radar.live', 'src.radar.service', 'src.radar.symbols', 'src.brief.market'))\n"
            "print('LOADED_LIVE=' + repr(bad))\n"
        ) % (ROOT, ROOT)
        r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr[-500:])
        self.assertIn("LOADED_LIVE=[]", r.stdout)

    def test_the_study_loader_never_opens_anything_under_data_alerts(self):
        import tempfile
        from unittest import mock
        from src.radar import study
        opened = []
        real_open = open

        def spy(path, *a, **k):
            opened.append(str(path))
            return real_open(path, *a, **k)
        with tempfile.TemporaryDirectory() as d:
            with real_open(os.path.join(d, "BTCUSDT_1m_2025-09.csv"), "w") as fh:
                fh.write("ts_utc_epoch,open,high,low,close,volume\n1758844800,10,11,9,10,1\n")
            with mock.patch("builtins.open", spy):
                study.load_dev(d)
        self.assertTrue(opened)
        self.assertFalse([p for p in opened if "alerts" in p], opened)


class ReplaySeparation(unittest.TestCase):
    """Work order 9 (D54, D55): replay code may read historical data (data/raw/binance) and use the research-safe radar maths, but must not reach the live radar cache, the live caches
    or any live fetcher other than the guarded src.brief.net helper (imported only by src/replay/store.py, for the allowed window), and no research file may reach replay code."""
    FILES = ["app/replay.py"] + py_files("src/replay")

    def test_replay_files_exist(self):
        self.assertIn("src/replay/store.py", self.FILES)
        self.assertIn("src/replay/windows.py", self.FILES)

    def test_replay_does_not_reach_live_modules_or_other_fetchers(self):
        other = live_net_files() - {"src/brief/net.py"}
        for rel in self.FILES:
            reach = closure(rel)
            self.assertFalse(reach & (LIVE_FILES | {BRIEF_READER}), rel)
            self.assertFalse(reach & other, "%s reaches %s" % (rel, sorted(reach & other)))
            src = open(os.path.join(ROOT, rel)).read()
            for marker in PATH_MARKERS + ("data/ledger", "trials.jsonl", "journal.jsonl"):
                self.assertNotIn(marker, src, "%s names %s" % (rel, marker))

    def test_only_store_imports_the_network_helper_and_nothing_else_networks(self):
        for rel in self.FILES:
            mods = imports_of(rel)
            self.assertFalse({m for m in mods if m.split(".")[0] in ("socket", "http", "subprocess", "ftplib", "smtplib")}, rel)
            self.assertFalse({m for m in mods if m.split(".")[0] == "urllib"} - {"urllib", "urllib.parse", "urllib.parse.parse_qs", "urllib.parse.urlencode"}, rel)
            if rel != "src/replay/store.py":
                self.assertNotIn("src.brief.net", mods, rel)

    def test_no_research_file_reaches_replay_code(self):
        for rel in research_files():
            self.assertFalse(closure(rel) & set(self.FILES), rel)

    def test_sealed_constants_match_the_pins(self):
        import json
        from src.replay import windows as W
        from app import candles
        pin = json.load(open(os.path.join(ROOT, "docs", "phase2", "holdout.json")))
        self.assertEqual(W.SEAL_START, pin["holdout_start_epoch"])
        self.assertEqual(W.SEAL_END, candles.FLOOR_TS)
        self.assertEqual(W.SEAL_END - W.SEAL_START, 525600 * 60)


class NewsHistorySeparation(unittest.TestCase):
    """D56: the news history study is live-side CONTEXT (descriptive, never a tested signal). It reads candles only through src.replay.store (sealed guard), and no research file may reach it."""
    FILES = ["app/news_history.py", "scripts/news_history_study.py"] + py_files("src/news_history")

    def test_the_files_exist_and_the_script_is_excluded_from_research_on_purpose(self):
        self.assertIn("src/news_history/study.py", self.FILES)
        self.assertIn("src/news_history/hourly.py", self.FILES)
        self.assertNotIn("scripts/news_history_study.py", research_files())

    def test_no_research_file_reaches_or_names_the_news_history_code(self):
        mine = set(self.FILES)
        for rel in research_files():
            self.assertFalse(closure(rel) & mine, "%s reaches %s" % (rel, sorted(closure(rel) & mine)))
            src = open(os.path.join(ROOT, rel)).read()
            for name in ("news_history", "news-history"):
                self.assertNotIn(name, src, "%s names %s" % (rel, name))

    def test_the_news_history_code_reaches_no_live_module_and_no_fetcher_except_through_the_replay_store(self):
        other = live_net_files() - {"src/brief/net.py"}
        for rel in self.FILES:
            reach = closure(rel)
            self.assertFalse(reach & (LIVE_FILES | {BRIEF_READER}), rel)
            self.assertFalse(reach & other, "%s reaches %s" % (rel, sorted(reach & other)))
            mods = imports_of(rel)
            self.assertNotIn("src.brief.net", mods, rel)
            self.assertFalse([m for m in mods if m.split(".")[0] in ("socket", "http", "subprocess", "ftplib", "smtplib")], rel)
            self.assertFalse([m for m in mods if m.split(".")[0] == "urllib" and m != "urllib.parse" and not m.startswith("urllib.parse.")], rel)
            src = open(os.path.join(ROOT, rel)).read()
            for marker in PATH_MARKERS + ("data/ledger", "trials.jsonl", "journal.jsonl", "data/news_impact", "data/raw"):
                self.assertNotIn(marker, src, "%s names %s" % (rel, marker))

    def test_the_candle_path_is_the_replay_store(self):
        self.assertIn("src.replay.store", imports_of("src/news_history/hourly.py"))
        self.assertIn("src.replay.windows", imports_of("src/news_history/study.py"))


class QuantSeparation(unittest.TestCase):
    """D57: the quant panels are live-side CONTEXT (descriptive, in-sample, never a tested signal). src/quant is pure (stdlib only, no replay, app or network import); app/quant.py reads candles only through
    src.replay.store (sealed guard) and gets the live feed injected; no research file may reach or name either."""
    FILES = ["app/quant.py"] + py_files("src/quant")

    def test_the_files_exist(self):
        self.assertIn("src/quant/montecarlo.py", self.FILES)
        self.assertIn("src/quant/regime.py", self.FILES)
        for m in ("markov", "momentum", "q3config", "q3stats", "q3strat"):               # Q3 (D59): covered by the same purity and no-research-reach checks
            self.assertIn("src/quant/%s.py" % m, self.FILES)

    def test_src_quant_is_pure(self):
        for rel in py_files("src/quant"):
            mods = imports_of(rel)
            bad = {m for m in mods if m.startswith(("src.replay", "src.brief", "app", "scripts")) or m.split(".")[0] in ("socket", "http", "subprocess", "ftplib", "smtplib", "urllib", "requests")}
            self.assertFalse(bad, "%s imports %s" % (rel, sorted(bad)))
            self.assertFalse(closure(rel) & (live_net_files() | LIVE_FILES | {BRIEF_READER}), rel)

    def test_the_quant_code_reaches_no_live_module_and_no_fetcher_except_through_the_replay_store(self):
        other = live_net_files() - {"src/brief/net.py"}
        for rel in self.FILES:
            reach = closure(rel)
            self.assertFalse(reach & (LIVE_FILES | {BRIEF_READER}), rel)
            self.assertFalse(reach & other, "%s reaches %s" % (rel, sorted(reach & other)))
            mods = imports_of(rel)
            self.assertNotIn("src.brief.net", mods, rel)
            self.assertNotIn("app.candles", mods, rel)
            src = open(os.path.join(ROOT, rel)).read()
            for marker in PATH_MARKERS + ("data/ledger", "trials.jsonl", "journal.jsonl", "data/news_impact", "data/raw"):
                self.assertNotIn(marker, src, "%s names %s" % (rel, marker))

    def test_no_research_file_reaches_or_names_the_quant_code(self):
        mine = set(self.FILES)
        for rel in research_files():
            self.assertFalse(closure(rel) & mine, rel)
            src = open(os.path.join(ROOT, rel)).read()
            for name in ("src.quant", "app.quant"):
                self.assertNotIn(name, src, "%s names %s" % (rel, name))

    def test_the_server_is_the_only_importer_of_app_quant(self):
        for d in ("src", "app", "scripts"):
            for rel in py_files(d):
                if "app.quant" in imports_of(rel):
                    self.assertIn(rel, ("app/server.py", "scripts/q3_results.py"))      # the stored-results script is a live-side tool (NOT_RESEARCH) that runs the Q3 studies offline


if __name__ == "__main__":
    unittest.main()
