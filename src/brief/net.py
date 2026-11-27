"""The one network helper: HTTPS GET with a size cap, retries, a redirect guard and an optional total BUDGET (checked between requests; each socket operation is capped at the time left, so one slow response can still overrun the budget by up to one timeout). Tests inject a fake `fetch(url) -> bytes` instead.
Errors carry a fixed message (no URL, no exception text).

REDIRECTS: only https, and only to the SAME host as the request (a redirect to http or to another host is refused).
DEADLINE: make_fetch(total_s) returns a fetch that refuses new requests once the total budget is spent and caps each socket operation (connect, read) at the time left. It is a per-operation cap, NOT a hard wall on the whole request: a server that trickles bytes can still take longer.

FINDING (2026-11-24, real calls): fred.stlouisfed.org hangs until timeout when the request carries ANY custom User-Agent (tried "Mozilla/5.0" and "macro-brief/1.0"), and answers in under a
second with no User-Agent header (Python's own default) or curl's. So FRED requests send no custom header; every other host gets a plain descriptive one.
"""
import time
import urllib.error
import urllib.parse
import urllib.request

UA = "macro-brief/1.0 (local personal research)"
MAX_BYTES = 4_000_000
NO_UA_HOSTS = ("stlouisfed.org",)
TOTAL_DEADLINE_S = 300


class FetchError(Exception):
    pass


class SameHostHttpsRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old, new = urllib.parse.urlsplit(req.full_url), urllib.parse.urlsplit(newurl)
        try:
            same_port = (new.port or 443) == (old.port or 443)
        except ValueError:
            same_port = False
        if new.scheme != "https" or (new.hostname or "").lower() != (old.hostname or "").lower() or not same_port:
            raise urllib.error.URLError("redirect refused")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(SameHostHttpsRedirect)


def headers_for(url):
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    return {} if any(host == h or host.endswith("." + h) for h in NO_UA_HOSTS) else {"User-Agent": UA}


def default_fetch(url, timeout=12, tries=2, sleep=time.sleep, opener=None, deadline=None, clock=time.monotonic):
    if not url.startswith("https://"):
        raise FetchError("only https is allowed")
    op = opener or _OPENER
    for i in range(tries):
        left = None if deadline is None else deadline - clock()
        if left is not None and left <= 0:
            raise FetchError("total time budget spent")
        try:
            with op.open(urllib.request.Request(url, headers=headers_for(url)), timeout=timeout if left is None else min(timeout, left)) as r:        # per-operation timeout capped at the time left (not a wall-clock limit on the whole request)
                data = r.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise FetchError("response too large")
            return data
        except FetchError:
            raise
        except Exception:
            if i + 1 < tries:
                sleep(1.5 * (i + 1))
    raise FetchError("request failed")


def make_fetch(total_s=TOTAL_DEADLINE_S, clock=time.monotonic, **kw):
    end = clock() + total_s
    return lambda url: default_fetch(url, deadline=end, clock=clock, **kw)
