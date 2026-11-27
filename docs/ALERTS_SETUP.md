# Trade alerts: setup in plain English

You place every order yourself in Vantage. This tool only sends you Telegram messages. It never connects to a broker and never places orders. Nothing is sent until you do the steps below.

All commands run from the repo root. Your bot token is a password: it must never sit on a command line, in a file, or in plain text in `~/.zshrc`. The steps below keep it out of all three.

## 1. Make a Telegram bot (2 minutes)

1. In Telegram, search for `@BotFather` and open it.
2. Send `/newbot`, choose a name and a username ending in `bot`.
3. BotFather replies with a token (looks like `123456789:AA...`). Do not paste it anywhere except where this guide says.
4. Open your new bot in Telegram, press Start, then send it any message (for example "hi").

## 2. Find your chat id (the token stays out of the command line)

Type the token into a hidden prompt (nothing is shown as you type or paste), export it for this terminal window only, run the helper, then forget it:

    read -rs TELEGRAM_BOT_TOKEN; export TELEGRAM_BOT_TOKEN
    python3 scripts/alerts.py chat-id
    unset TELEGRAM_BOT_TOKEN

It prints the chat id (a number) and the chat type, never your message text. If it says no chats were found, send the bot another message and retry.

## 3. Store the token and chat id in the macOS Keychain (not in a file)

    zsh scripts/run_alerts_live.sh --store

The Keychain asks you to type the token, then the chat id, at its own hidden prompt. Nothing goes through a command line or a file. Check with `zsh scripts/run_alerts_live.sh --check` (it only says present or missing). Do NOT write the token into `~/.zshrc`, and the agent system never edits that file or reads the Keychain.

## 4. Test (one deliberate message)

    read -rs TELEGRAM_BOT_TOKEN; export TELEGRAM_BOT_TOKEN
    read -r TELEGRAM_CHAT_ID; export TELEGRAM_CHAT_ID
    python3 scripts/alerts.py test-telegram
    unset TELEGRAM_BOT_TOKEN TELEGRAM_CHAT_ID

If a variable is missing it names exactly which one and exits with an error. On success you get a message labelled TEST MESSAGE. `--dry` prints the message without sending. `test-telegram` is the one command that is not gated by the approved-keys file: it sends a single clearly labelled test because you asked for it by hand.

## 5. Choose what may be sent live

Nothing goes live by default. Approve each thing by name (you run these, not an agent):

    python3 scripts/alerts.py approve briefing        # the daily briefing (information only)
    python3 scripts/alerts.py status                  # shows strategy keys, what is approved, and the REAL mode of each sender
    python3 scripts/alerts.py approve <16-character-key>   # a strategy, only if you choose to

**Kill switch:** delete a key from `config/alerts_approved.json` and that strategy stops producing NEW live BUY alerts within one minute (it drops to dry-run) and the sender itself refuses a BUY at the moment of every send. It does NOT hide positions you already hold: CLOSE, flat-20:00 and DATA STALE notices for live alerts already sent keep going (they need `--send`, `ALERTS_LIVE=1` and the credentials, not the approved key), and the loop log warns you when you remove a key while live BUYs are armed. To switch EVERYTHING off, stop the loop (Ctrl-C). Put the key back to allow new BUYs again.

## 6. Start and stop the live loop

    zsh scripts/run_alerts_live.sh --live

This reads the token and chat id from the Keychain into that one process (never into a file or onto a command line), sets `ALERTS_LIVE=1` for it, keeps the Mac from idle-sleeping with `caffeinate`, and runs `alerts.py loop --send`. Ctrl-C stops it. Anything not approved stays dry-run even with `--send`.

**The Mac must stay awake and online.** Alerts only exist while this loop is running. Closing the lid, a full sleep, a power cut or no internet silences everything (`caffeinate` only prevents idle sleep). If an alert is open and the price data goes quiet for 10 minutes you get a `DATA STALE: manage your positions manually` message (once per outage) and an `ALERTS BACK` message when it recovers; but a dead Mac cannot send either. Use your MT5 hard stops, always.

## 7. The always-on dry-run loop (launchd) and the live loop are separate

    zsh scripts/install_alerts_loop.sh            # install the dry-run loop (no token, sends nothing)
    zsh scripts/install_alerts_loop.sh --status   # loaded? last heartbeat
    zsh scripts/install_alerts_loop.sh --uninstall

The dry-run loop writes under `data/alerts/`; the live loop writes under `data/alerts/live/` (its own bar cache, log, heartbeat and lock). Each kind takes a lock: a second loop of the same kind refuses to start and says why. You can run the dry-run loop and the live loop at the same time: dry-run and live alerts are kept apart in the shared forward log by mode, so they never count against each other. If the dry-run loop is already running and you want to start another dry-run loop by hand, stop the launchd one first (`--uninstall`). `status` shows both heartbeats and the real mode of every sender; the loop log's first line says which parts are live.

If the loop cannot start because of a configuration error it logs the reason, prints it and exits cleanly (launchd does not restart it forever). Fix `config/alerts_config.json` and start it again.

## 8. What each message means

- **BRIEFING (07:30 UTC):** information only, not a trade signal. It starts with a liveness line (the loop is running, which senders are live) and a `WARNING: STALE DATA` line if the price data is old. Regime flags RG1 to RG5, volatility state, macro releases today and tomorrow, whether the 08:00-17:00 UTC window is open, your open alerts, breaker and skim status, how your own calls are scoring. No regime filter has been shown to predict returns.
- **BUY:** a Dan Strat 2.0 entry. It shows the **Alert id**, entry price, stop, target, lot size, risk in pounds and the tranche, and the exact commands: `record --id <id> --decision accept` if you enter, `--decision ignore` if you do not.
  - The entry price is valid for 5 minutes. You can record the accept later, from a desk (any time within 24 hours, until a CLOSE for it was sent).
  - **CLOSE alerts follow whether or not you record the BUY** (a spare CLOSE is harmless; a missed one costs money). An unanswered alert still counts in the tranche, campaign risk and margin of the next BUY (fail closed) and the next BUY lists it; only an accept feeds the daily breaker, which knows only outcomes you record. Record `ignore` to stop CLOSE alerts for a BUY you did not take.
  - It also says which macro events the calendar covers (NFP, CPI, PPI, scheduled FOMC) and which it does not (GDP, retail sales, PCE, speeches, unscheduled meetings): check the news yourself.
- **CLOSE:** close all open positions for that strategy. The reason is one of: target reached, stop level reached (both show "Level hit at HH:MM UTC" and the price now, because the first level hit in time order wins even if you read it hours later), flat by 20:00 UTC (Dan Strat is intraday, never held overnight), 24 hour time limit, daily breaker (the example daily-loss cap), or the strategy's own exit.
- **DATA STALE / ALERTS BACK:** see section 6.
- **Evidence line:** every message says how much to trust it. UNPROVEN means this exact setup has not been tested against the pre-registered gates. UNPROVEN_FAILED means it WAS tested and failed them: Dan Strat 2.0 is UNPROVEN_FAILED (Phase 4 and Phase 5 both failed it), and the code keeps that wording even if the evidence file is lost. Nothing is upgraded today.
- **Your call:** `python3 scripts/alerts.py call --view bullish` (or `not-bullish`) records your view once per UTC day, immutable, and `calls` shows the scoreboard. Too few calls means no conclusion.

## 9. Check in MT5 before trusting the size

Sizes are marked UNVERIFIED. Before the first real order check:

- contract size (the tool assumes 1 lot = 1 BTC) and minimum lot (assumed 0.01)
- the GBP/USD rate (config placeholder 0.76)
- spread at the time of the alert, and overnight swap
- leverage and margin required (assumed example leverage, see src/alerts/constants.py)
- that your stop in MT5 matches the stop in the message, and that total risk per campaign is at most the campaign-risk cap and the float at most the float cap (example values in `src/alerts/constants.py`)

## 10. Limits to remember

- The forward log is hash-chained but not anchored.
- The daily breaker counts only outcomes you record.
- The 2% stop is an added protective stop; the backtest of Dan Strat 2.0 had no stop-loss.
- The strategy is re-simulated from a window that starts at a UTC midnight, 30 days back. Measured (D36): signals were identical for windows of 20 to 35 days and for any start time of day; a window under about 20 days produces no signals (it goes quiet, it does not flip). `eval_days` must be at least 20; the loop refuses a smaller value.
- A missing 1-minute bar in the last two days stops new BUY alerts (fail closed). Exit checks still run on the bars that exist, but a level hit inside a gap cannot be seen.
- Daily closes (never intraday) are read from a period that includes the sealed holdout window to warm up the regime flags, so those flags are derived from sealed-period prices. You approved this on 2026-11-14 (D29 and D40 in `DECISIONS.md`). Turn it off with `daily_seed: false` in `config/alerts_config.json`; that also deletes the cached closes.
- The test that compares the alert constants with the written invariants is only a drift guard (it catches a changed number); `src/risk` is empty, so nothing else enforces those rules. An unanswered BUY still COUNTS in the tranche, risk and margin of the next BUY (fail closed): record accept or ignore for every alert.

## 11. Write before send, and phantom alerts

Every BUY is written to the forward log BEFORE it is sent (write-before-send) and confirmed afterwards, so a BUY that reached you is always covered by CLOSE alerts, even if the program died or the network timed out right after sending. The price of that safety: if Telegram answered slowly or with a server error and the message never arrived, the BUY stays armed anyway. That is a **phantom**.

- A phantom can show up under "EARLIER alerts still unanswered" in your next BUY and can produce a spare CLOSE. Ignore the CLOSE if you never entered.
- Way out: `python3 scripts/alerts.py record --id <id> --decision ignore` (the id is in the list). `python3 scripts/alerts.py status` counts BUY alerts as confirmed, void (never delivered, not armed) or ambiguous (may have been delivered, armed).
- A phantom does not last forever: Dan Strat positions get a flat CLOSE at 20:00 UTC and everything gets the 24 hour limit CLOSE, whichever comes first.
- Four phantoms (or four unanswered alerts of any kind) fill the four-tranche cap and block the next BUY until you ignore them or a CLOSE is sent.
- Failed CLOSE messages are retried after 1, 2 and 5 minutes, then every 15 minutes until one gets through (the schedule survives a restart).
- The live Dan Strat parameters are identical to the set Phase 5 tested (`p5dan2`: E1, 1% drop, 0.5% proximity, 0.5% buffer, 3% reach, 5% loss limit, no regime gate, session on). The one difference: the live alert adds a protective stop (2% by default) that the backtest did not have, and the BUY message says so.
- If sending fails BEFORE anything could go out (for example your internet or DNS is down at the moment of a signal), that BUY is void: it loses that BUY signal and nothing is armed for it. You will not be told later. The data-stale notice and the dry-run log are how you notice such gaps.
- A CLOSE (or notice) that was retried carries a second line "REPEAT: an earlier CLOSE may already have reached you (attempt N)". If you already closed, ignore it.
