"""Senders. DRY-RUN is the default and prints. The Telegram sender reads its bot token and chat id from ENVIRONMENT VARIABLES ONLY and never logs them.

Live sending needs three things at once (see service.live_allowed): the CLI flag --send, ALERTS_LIVE=1 in the environment, and the strategy key listed in
config/alerts_approved.json. The owner's token and approval are NOT in this repository. No order is ever placed; a message is only text.
Every failure raises SenderError with a fixed message: exception text, URLs and the token are never included anywhere.
"""
import json
import os
import re
import socket
import urllib.error
import urllib.request

TOKEN_ENV, CHAT_ENV, LIVE_ENV = "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "ALERTS_LIVE"
_TOKEN_OK = re.compile(r"^\d{6,12}:[A-Za-z0-9_-]{20,64}$")
_CHAT_OK = re.compile(r"^-?\d{1,20}$|^@[A-Za-z0-9_]{3,64}$")
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
APPROVED_PATH = os.path.join(ROOT, "config", "alerts_approved.json")


class SenderError(Exception):
    """Plain-text failure; never contains the token, a URL or exception text."""


class AmbiguousSendError(SenderError):
    """The request may have been delivered (a timeout, a read error or a 5xx AFTER the request was written). The caller must NOT treat the message as undelivered: a BUY stays armed."""


NOTICE_HEADERS = ("CLOSE BTCUSD  (ALERT ONLY: no order placed)", "DATA STALE: manage your positions manually  (ALERT ONLY: no order placed)")
ALERTS_BACK_RE = re.compile(r"ALERTS BACK: price data is flowing again for [^\n]{1,120}\. Exit checks resumed; any level hit meanwhile is reported in a CLOSE alert\.")
REJECTED_CODES = (400, 401, 403, 404, 429)           # Telegram's own refusals: nothing was delivered. Any other status, 4xx included, is ambiguous (408, 407 from a proxy ...)
BUY_SHAPE_RE = re.compile(r"buy\s+btcusd|alert\s+id\s*:", re.IGNORECASE)


class LiveBlocked(SenderError):
    """The live gate refused this send at the send function itself (flag, ALERTS_LIVE, environment or approved key). Nothing was sent."""


def live_allowed(send_flag, key, env=None, approved_path=None, check_key=True):
    """Live sending needs the --send intent, ALERTS_LIVE=1, a well-formed token and chat id in the environment, and the key (a strategy key, or 'briefing') in the approved
    file. The approved file is re-read on EVERY call, so removing a key is a kill switch. Returns (ok, reason); reasons never contain a secret."""
    env = os.environ if env is None else env
    if not send_flag:
        return False, "dry-run (no --send)"
    if env.get(LIVE_ENV) != "1":
        return False, "%s is not set to 1" % LIVE_ENV
    token, chat = env.get(TOKEN_ENV), env.get(CHAT_ENV)
    if not token or not chat:
        return False, "the Telegram token or chat id is not set in the environment"
    if not _TOKEN_OK.fullmatch(token) or not _CHAT_OK.fullmatch(chat):
        return False, "the Telegram token or chat id has an invalid format"
    if not check_key:                                  # NOTICE gate (CLOSE, flat, DATA STALE for alerts already sent live): intent, ALERTS_LIVE and credentials only
        return True, "notice allowed (no approved-key check)"
    try:
        with open(approved_path or APPROVED_PATH) as fh:
            ok = key in (json.load(fh).get("approved") or [])
    except (OSError, ValueError, AttributeError, TypeError):
        ok = False
    return (True, "approved") if ok else (False, "key %s is not in config/alerts_approved.json" % key)


class DryRunSender:
    mode = "dry-run"

    def __init__(self, out=print):
        self.out, self.sent = out, []

    def send(self, text):
        self.sent.append(text)
        self.out("[DRY-RUN, nothing sent]\n" + text)
        return True


class TelegramSender:
    """The ONLY class that reaches the network send. send() re-checks the whole live gate on EVERY call (the --send intent given at construction, ALERTS_LIVE=1, the token
    and chat id in the environment, and this sender's key in config/alerts_approved.json, re-read each time: removing a key is a kill switch). The one exception is
    `deliberate=True`, used only by the `test-telegram` command: a single, clearly labelled test message that the owner asks for by hand."""
    mode = "sent"

    def __init__(self, env=None, opener=None, key=None, send_flag=False, approved_path=None, deliberate=False, notice=False):
        """notice=True makes a NOTICE sender: it sends only CLOSE, flat and DATA STALE messages for alerts that were already sent live, so removing an approved key
        (which stops NEW BUY alerts) cannot hide an open position. It still needs the --send intent, ALERTS_LIVE=1 and a good token and chat id at every send."""
        self._env = env                                              # None = the live process environment, re-read at every send
        self._key, self._send_flag, self._approved_path, self._deliberate = key, bool(send_flag), approved_path, bool(deliberate)
        self._notice = bool(notice)
        cur = os.environ if env is None else env
        token, chat = cur.get(TOKEN_ENV), cur.get(CHAT_ENV)
        if not token or not chat:
            raise SenderError("Telegram is not configured: set %s and %s in the environment (never in a file)" % (TOKEN_ENV, CHAT_ENV))
        if not _TOKEN_OK.fullmatch(token) or not _CHAT_OK.fullmatch(chat):
            raise SenderError("the Telegram token or chat id in the environment has an invalid format (value withheld)")
        self._open = opener or (lambda req: urllib.request.urlopen(req, timeout=15))

    def _credentials(self):
        cur = os.environ if self._env is None else self._env
        token, chat = cur.get(TOKEN_ENV), cur.get(CHAT_ENV)
        if not token or not chat or not _TOKEN_OK.fullmatch(token) or not _CHAT_OK.fullmatch(chat):
            raise LiveBlocked("the Telegram token or chat id is missing or malformed in the environment; nothing was sent")
        return token, chat

    def send(self, text):
        first = str(text).split("\n", 1)[0]
        if self._notice and (not (first in NOTICE_HEADERS or ALERTS_BACK_RE.fullmatch(first)) or BUY_SHAPE_RE.search(str(text))):
            raise LiveBlocked("the notice sender may only send the exact CLOSE, DATA STALE and ALERTS BACK messages. Nothing was sent.")      # exact headers, never BUY-shaped
        if not self._deliberate:
            ok, why = live_allowed(self._send_flag, self._key, os.environ if self._env is None else self._env, self._approved_path, check_key=not self._notice)
            if not ok:
                raise LiveBlocked("live send blocked at the send function: %s. Nothing was sent." % why)
        token, chat = self._credentials()
        kind, ok = None, False
        try:
            body = json.dumps({"chat_id": chat, "text": str(text)[:3900], "disable_web_page_preview": True}).encode()
            req = urllib.request.Request("https://api.telegram.org/bot%s/sendMessage" % token, data=body,
                                         headers={"Content-Type": "application/json"}, method="POST")
            with self._open(req) as r:
                ok = 200 <= getattr(r, "status", 200) < 300
        except urllib.error.HTTPError as e:                 # the server answered: 4xx means Telegram REJECTED it (nothing delivered); 5xx is ambiguous
            kind = "rejected" if e.code in REJECTED_CODES else "ambiguous"
        except Exception as e:                               # ANY failure: the message of an HTTP or URL error can contain the token
            reason = getattr(e, "reason", e)
            pre = isinstance(reason, (ConnectionRefusedError, socket.gaierror)) or isinstance(e, (ConnectionRefusedError, socket.gaierror))
            kind = "not_sent" if pre else "ambiguous"       # refused or unresolvable BEFORE the request existed; a timeout or read error may follow delivery
        if kind in ("not_sent", "rejected"):
            raise SenderError("Telegram send failed before anything could be delivered (details withheld)")      # raised OUTSIDE the except block: no __context__
        if kind == "ambiguous":
            raise AmbiguousSendError("Telegram send may or may not have been delivered (details withheld)")
        if not ok:
            raise AmbiguousSendError("Telegram returned a non-success status; delivery is uncertain")
        return True

    def __repr__(self):
        return "TelegramSender(configured)"


# ---------------------------------------------------------------- setup helpers (test message, find the chat id)
def missing_env(env=None):
    """Names (never values) of the Telegram variables that are not set."""
    env = os.environ if env is None else env
    return [n for n in (TOKEN_ENV, CHAT_ENV) if not env.get(n)]


def redact(text, *secrets):
    """Remove every secret (and the bot URL form) from a text. Used for any diagnostic text that could contain a URL or token."""
    out = str(text)
    for s in secrets:
        if s:
            out = out.replace(s, "<redacted>")
    out = re.sub(r"bot\d{6,12}:[A-Za-z0-9_-]{20,}", "bot<redacted>", out)
    out = re.sub(r"\d{6,12}:[A-Za-z0-9_-]{30,}", "<redacted>", out)
    return out


TEST_TEXT = ("TEST MESSAGE from the trade alerts setup (%s UTC).\n"
             "This is NOT a trade signal and needs no action. If you can read this, the bot token and chat id work.")


def send_test(sender, now=None):
    """Send one clearly labelled test message through a sender (DryRunSender or TelegramSender). Returns the text."""
    import time
    text = TEST_TEXT % time.strftime("%Y-%m-%d %H:%M", time.gmtime(time.time() if now is None else now))
    sender.send(text)
    return text


def list_chats(env=None, opener=None):
    """Chat ids the bot has seen (getUpdates), for finding TELEGRAM_CHAT_ID. Returns a list of dicts with id, type and name. Message text is never read or returned.
    The user must first send any message (for example /start) to the bot."""
    env = os.environ if env is None else env
    token = env.get(TOKEN_ENV)
    if not token:
        raise SenderError("%s is not set in the environment" % TOKEN_ENV)
    if not _TOKEN_OK.fullmatch(token):
        raise SenderError("the Telegram token in the environment has an invalid format (value withheld)")
    open_ = opener or (lambda req: urllib.request.urlopen(req, timeout=15))
    failed, data = False, None
    try:
        req = urllib.request.Request("https://api.telegram.org/bot%s/getUpdates" % token, headers={"User-Agent": "trade-alerts"})
        with open_(req) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        failed = True
    if failed or not isinstance(data, dict) or not data.get("ok"):
        raise SenderError("Telegram getUpdates failed (details withheld)")
    seen = {}
    for u in data.get("result") or []:
        for key in ("message", "channel_post", "edited_message", "my_chat_member"):
            chat = (u.get(key) or {}).get("chat") if isinstance(u, dict) else None
            if isinstance(chat, dict) and isinstance(chat.get("id"), int):
                name = chat.get("title") or chat.get("username") or " ".join(x for x in (chat.get("first_name"), chat.get("last_name")) if x) or ""
                seen[chat["id"]] = {"id": chat["id"], "type": str(chat.get("type", ""))[:20], "name": str(name)[:60]}
    return list(seen.values())
