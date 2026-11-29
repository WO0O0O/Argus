"""News event clustering (Q2, D58). Several outlets report the same event ("$5.78B November ETF outflow" from 3 outlets); this groups them so the News strip, the chart markers and the news pressure
(D53) count the EVENT once. Pure functions, standard library only; the thresholds come from config/quant_q2.json (news_cluster), written before any result. LIVE CONTEXT ONLY, UNTESTED, not a signal.

Two stories are one event when their times are within window_hours AND either
  (a) the Jaccard overlap of their content-word sets is at least jaccard_min (each set has at least min_tokens words), or
  (b) they share a key number (a figure with a currency sign, a percent sign or a unit K/M/B) and at least number_min_shared_words other content words.
Version 2 (D58b): a story is compared ONLY with the seed (the first, oldest story) of a cluster, never with the other members, so clusters cannot chain into a blob; and if both headlines carry key
numbers and share none, they never merge. The lead of a cluster is the story with the highest magnitude, then the highest confidence, then the earliest time.
"""
import re

_NUM_RE = re.compile(r"(\$|£|€)?\s?(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?\s?(%|percent|bn|billion|b|mn|million|m|thousand|k)?(?![a-z0-9])", re.I)
_WORD_RE = re.compile(r"[a-z0-9]+")
_UNITS = {"bn": "b", "billion": "b", "b": "b", "mn": "m", "million": "m", "m": "m", "thousand": "k", "k": "k", "%": "%", "percent": "%"}


def _stem(w):
    return w[:-1] if len(w) >= 4 and w.endswith("s") and not w.endswith("ss") else w


def features(title, cfg):
    """-> (content word set, key number set) of a headline. A key number is 'amount+unit' such as '5.78b' or '26%' and only counts with a currency sign or a unit."""
    n = cfg["news"]
    text = str(title or "")
    keys = set()

    def grab(m):
        cur, whole, frac, unit = m.group(1), m.group(2).replace(",", ""), m.group(3) or "", (m.group(4) or "").lower()
        if not cur and not unit:
            return " "
        u = _UNITS.get(unit, "")
        amount = whole + frac
        if "." in amount:
            amount = amount.rstrip("0").rstrip(".")
        keys.add(amount + u)
        return " "
    rest = _NUM_RE.sub(grab, text).lower()
    words = set()
    for w in _WORD_RE.findall(rest):
        if len(w) < n["min_len"] or w in n["stop"]:
            continue
        w = _stem(w)
        if w not in n["stop"]:
            words.add(w)
    return frozenset(words), frozenset(keys)


def same_event(a, b, cfg):
    """a, b: (ts, words, keys). True if they are one event under the pinned rule."""
    n = cfg["news"]
    if abs(a[0] - b[0]) > n["window_h"] * 3600:
        return False
    wa, wb = a[1], b[1]
    if a[2] and b[2] and not (a[2] & b[2]):                 # both quote figures and the figures differ: a different event
        return False
    if len(wa) >= n["min_tokens"] and len(wb) >= n["min_tokens"]:
        u = len(wa | wb)
        if u and len(wa & wb) / float(u) >= n["jaccard"]:
            return True
    if a[2] & b[2] and len(wa & wb) >= n["num_words"]:
        return True
    return False


def _lead_key(r):
    m = r.get("magnitude") if isinstance(r.get("magnitude"), (int, float)) and not isinstance(r.get("magnitude"), bool) else 0
    c = r.get("confidence") if isinstance(r.get("confidence"), (int, float)) and not isinstance(r.get("confidence"), bool) else 0
    t = r.get("ts") if isinstance(r.get("ts"), (int, float)) and not isinstance(r.get("ts"), bool) else 0
    return (-m, -c, t, str(r.get("title") or ""), str(r.get("url") or ""))      # ties on time are broken by title then url, never by input order


def cluster(recs, cfg):
    """recs: story dicts with ts and title. Returns a list of clusters, each a list of indices into recs (lead first, then the others by time), ordered by their lead's time (newest first). A record with
    no usable ts or title is its own cluster."""
    feats = []
    for r in recs:
        ts = r.get("ts")
        ok = isinstance(ts, (int, float)) and not isinstance(ts, bool) and isinstance(r.get("title"), str)
        w, k = features(r.get("title"), cfg) if ok else (frozenset(), frozenset())
        feats.append((ts if ok else None, w, k))
    n = len(recs)
    order = sorted([i for i in range(n) if feats[i][0] is not None], key=lambda i: (feats[i][0], recs[i]["title"], str(recs[i].get("url") or ""), i))
    win = cfg["news"]["window_h"] * 3600
    seeds = []                                      # indices of the cluster seeds, oldest first
    groups = {}                                     # seed index -> member indices
    for j in order:
        home = None
        for sd in seeds:                            # the oldest matching seed wins; only the seed is compared (no chaining)
            if feats[j][0] - feats[sd][0] > win:
                continue
            if same_event(feats[sd], feats[j], cfg):
                home = sd
                break
        if home is None:
            seeds.append(j)
            groups[j] = [j]
        else:
            groups[home].append(j)
    for i in range(n):
        if feats[i][0] is None:
            groups[i] = [i]
    out = []
    for members in groups.values():
        members.sort(key=lambda i: _lead_key(recs[i]))
        out.append(members)
    out.sort(key=lambda m: -(recs[m[0]].get("ts") if isinstance(recs[m[0]].get("ts"), (int, float)) and not isinstance(recs[m[0]].get("ts"), bool) else 0))
    return out


def annotate(stories, cfg, source_key="source"):
    """Adds clusterId (the lead's id or index), clusterLead (bool), clusterMore (other sources in the cluster) and clusterSources (up to 6 outlet names of the others) to each story dict, in place.
    Returns the list of clusters (indices)."""
    cl = cluster(stories, cfg)
    for members in cl:
        lead = stories[members[0]]
        cid = str(lead.get("id") if lead.get("id") is not None else members[0])
        names = []
        for i in members[1:]:
            nm = str(stories[i].get(source_key) or "")[:40]
            if nm and nm not in names:
                names.append(nm)
        for pos, i in enumerate(members):
            s = stories[i]
            s["clusterId"], s["clusterLead"] = cid, pos == 0
            s["clusterMore"] = len(members) - 1 if pos == 0 else 0
            s["clusterSources"] = names[:6] if pos == 0 else []
    return cl
