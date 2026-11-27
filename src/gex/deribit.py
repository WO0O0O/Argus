"""Deribit PUBLIC options summary (decision D49): one HTTPS GET to a fixed host through src/brief/net.py (https only, same-host redirect refusal, size cap, a 20 s time budget that caps each socket operation: a per-operation cap, NOT a wall-clock limit on the whole request). No key, no account,
no private endpoint. The URL is a constant: nothing from a request is ever put in it. Tests inject a fake fetch."""
import json

from src.brief import net

URL = "https://www.deribit.com/api/v2/public/get_book_summary_by_currency?currency=BTC&kind=option"
TOTAL_DEADLINE_S = 20
MAX_ROWS = 5000


def default_fetch():
    return net.make_fetch(TOTAL_DEADLINE_S, tries=1)(URL)


def fetch_summary(fetch=None):
    """Returns the 'result' list of instrument summaries; raises ValueError on a bad shape."""
    raw = fetch(URL) if fetch else default_fetch()
    d = json.loads(raw.decode("utf-8"))
    res = d.get("result") if isinstance(d, dict) else None
    if not isinstance(res, list) or not res:
        raise ValueError("unexpected shape")
    return res[:MAX_ROWS]
