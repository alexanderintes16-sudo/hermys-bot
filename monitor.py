"""
monitor.py - 24/7 Telegram alert worker (GitHub Actions friendly)
=================================================================
Scans XAUUSD, EURUSD, USDJPY, GBPUSD and BTCUSD on the 1h and 4h timeframes.
When a HIGH-PROBABILITY BUY or SELL zone triggers, and the same
symbol/timeframe/direction was not alerted in the last 4 hours, it sends a
Telegram message with Entry, SL, TP, the Manila session note and the AI news
risk flag.

* Weekends (forex closed, Fri 17:00 -> Sun 17:00 New York time) are skipped
  automatically for forex and gold; BTCUSD is still scanned 24/7.
* Read-only: uses public market data only. No broker access, no orders.

Environment variables:
    TELEGRAM_BOT_TOKEN   required to send (otherwise runs as a dry run)
    TELEGRAM_CHAT_ID     required to send
    GEMINI_API_KEY       optional, enables the AI news risk flag
    GEMINI_MODEL         optional, overrides the default Gemini model
    ALERT_STATE_FILE     optional, default: state/alert_state.json

Dedupe state persistence on GitHub Actions:
    Runners are wiped after every job, so the "already alerted in the last 4h"
    memory lives in state/alert_state.json, which the workflow restores from
    and saves to the GitHub Actions cache on every run (see monitor.yml).

Usage:
    python monitor.py               # normal run
    python monitor.py --dry-run     # print alerts, do not send, do not save state
    python monitor.py --test-telegram  # send a one-off test message

EDUCATIONAL USE ONLY. NOT FINANCIAL ADVICE.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

import market_engine as me
import sentiment_engine as se
import tracker as tk

SCAN_TIMEFRAMES = ["1h", "4h"]
DEDUPE_WINDOW = timedelta(hours=4)
STATE_RETENTION = timedelta(days=2)
DEFAULT_STATE_FILE = "state/alert_state.json"


# --------------------------------------------------------------------------- #
# State (dedupe)
# --------------------------------------------------------------------------- #
def load_state(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as e:  # noqa: BLE001
        print(f"[state] could not read {path}: {e}; starting fresh")
        return {}


def save_state(path: Path, state: dict, now: datetime) -> None:
    pruned = {}
    for k, v in state.items():
        try:
            if now - datetime.fromisoformat(v) < STATE_RETENTION:
                pruned[k] = v
        except Exception:  # noqa: BLE001
            continue
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(pruned, indent=2, sort_keys=True), encoding="utf-8")


def recently_alerted(state: dict, key: str, now: datetime) -> bool:
    ts = state.get(key)
    if not ts:
        return False
    try:
        return now - datetime.fromisoformat(ts) < DEDUPE_WINDOW
    except Exception:  # noqa: BLE001
        return False


# --------------------------------------------------------------------------- #
# Telegram
# --------------------------------------------------------------------------- #
def send_telegram(token: str, chat_id: str, text: str) -> bool:
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        r = requests.post(url, data={
            "chat_id": chat_id, "text": text, "parse_mode": "HTML",
            "disable_web_page_preview": "true",
        }, timeout=15)
        if r.status_code == 200 and r.json().get("ok"):
            return True
        # Never print the token; only Telegram's error description
        try:
            desc = r.json().get("description", "")
        except Exception:  # noqa: BLE001
            desc = r.text[:200]
        print(f"[telegram] send failed: HTTP {r.status_code} {desc}")
    except requests.RequestException as e:
        print(f"[telegram] network error: {type(e).__name__}")
    return False


def _env_float(name: str, default: float) -> float:
    try:
        v = float(os.environ.get(name, "").strip() or default)
        return v if v > 0 else default
    except ValueError:
        return default


# Example offset (in pips) used to show "if your MT5 price is different" maths.
_EXAMPLE_OFFSET_PIPS = {"XAUUSD": -50, "EURUSD": 3, "USDJPY": 3, "GBPUSD": 3, "BTCUSD": 20}


def mt5_order_block(sig: me.Signal) -> list[str]:
    """Tap-to-copy MT5 order lines + phone steps + distance maths."""
    d = me.SYMBOLS[sig.symbol]["digits"]
    e = html.escape
    balance = _env_float("ACCOUNT_BALANCE_USD", 1000.0)
    risk_pct = _env_float("RISK_PERCENT", 1.0)
    suffix = os.environ.get("MT5_SYMBOL_SUFFIX", "").strip()
    mt5_symbol = f"{sig.symbol}{suffix}"
    lot = me.calc_lot_size(sig.symbol, balance, risk_pct, sig.sl_distance, sig.entry, rr=sig.rr or 2.0)
    vol = "SKIP (0.01 is too big for your risk)" if lot["too_small"] else f"{lot['lots']:.2f}"
    buy = sig.direction == "BUY"
    sl_sign, tp_sign = ("−", "+") if buy else ("+", "−")
    ex_price = sig.entry + me.pips_to_price(sig.symbol, _EXAMPLE_OFFSET_PIPS[sig.symbol])
    ex_sl, ex_tp = me.mt5_levels_from_price(sig.direction, ex_price, sig.sl_distance, sig.tp_distance, d)
    if me.SYMBOLS[sig.symbol]["proxy_note"] and sig.symbol == "XAUUSD":
        # Yahoo gold is a futures proxy: absolute levels would be off by a few dollars.
        sl_txt = f"your price {sl_sign} {sig.sl_distance:.{d}f}"
        tp_txt = f"your price {tp_sign} {sig.tp_distance:.{d}f}"
    else:
        sl_txt, tp_txt = f"{sig.stop_loss:.{d}f}", f"{sig.take_profit:.{d}f}"
    block = (f"Symbol:      {mt5_symbol}\n"
             f"Order:       {sig.direction} · Market Execution\n"
             f"Volume:      {vol}\n"
             f"Stop Loss:   {sl_txt}\n"
             f"Take Profit: {tp_txt}")
    lines = [
        "📲 <b>MT5 ORDER</b> (tap the box to copy)",
        f"<pre>{e(block)}</pre>",
        f"<b>In the MT5 app:</b> Quotes → {e(mt5_symbol)} → Trade → Market Execution → "
        f"type Volume, Stop Loss, Take Profit → <b>{'BUY' if buy else 'SELL'} by Market</b>.",
        "",
        "📏 <b>If MT5 shows a different price, keep these distances:</b>",
        f"SL = your price {sl_sign} <code>{sig.sl_distance:.{d}f}</code> · "
        f"TP = your price {tp_sign} <code>{sig.tp_distance:.{d}f}</code>",
        f"Example: MT5 shows {ex_price:.{d}f} → SL <code>{ex_sl:.{d}f}</code> · TP <code>{ex_tp:.{d}f}</code>",
        f"<i>Volume is for a ${balance:,.0f} balance at {risk_pct:g}% risk "
        f"(${lot['risk_usd']:,.2f} max loss).</i>",
    ]
    if lot["too_small"]:
        lines.append(f"⚠️ Even 0.01 lot would risk ${lot['min_lot_risk_usd']:,.2f}, more than your "
                     f"${lot['risk_usd']:,.2f} limit. Skipping is the safe choice.")
    return lines


def format_alert(sig: me.Signal, session: dict, risk_flag: str, ai_brief: str | None,
                 next_news: str | None = None) -> str:
    d = me.SYMBOLS[sig.symbol]["digits"]
    e = html.escape
    icon = "🟢" if sig.direction == "BUY" else "🔴"
    pips_sl = me.price_to_pips(sig.symbol, sig.sl_distance)
    pips_tp = me.price_to_pips(sig.symbol, sig.tp_distance)
    htf = ", ".join(f"{k} {v}" for k, v in sig.htf_trends.items())
    lines = [
        f"{icon} <b>{sig.direction} {e(sig.symbol)}</b> · {e(sig.timeframe)} · {e(sig.label)}",
        "",
        *mt5_order_block(sig),
        "",
        "<b>Why:</b>",
        f"Entry {sig.entry:.{d}f} · SL {pips_sl:,.1f} pips · TP {pips_tp:,.1f} pips · R:R 1:{sig.rr}",
        f"RSI {sig.rsi} · ATR {sig.atr} · bigger trend: {e(htf)}",
        "",
        f"🕰 <b>Manila:</b> {e(session['manila_time'])}",
        f"<b>Session:</b> {e(session['headline'])} – {e(session['note'])}",
        f"🧠 <b>AI News Risk Flag:</b> {e(risk_flag)}",
    ]
    if ai_brief:
        lines.append(f"<i>{e(ai_brief)}</i>")
    if next_news:
        lines.append(f"📅 <b>Next big news:</b> {e(next_news)}")
    note = me.SYMBOLS[sig.symbol]["proxy_note"]
    if note:
        lines += ["", f"ℹ️ {e(note)}"]
    lines += ["", f"Candle: {e(sig.candle_time_utc or '')}",
              "⚠️ <i>Educational signal, not financial advice. Practise on your demo account first.</i>"]
    return "\n".join(lines)


def write_summary(lines: list[str]) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    except Exception:  # noqa: BLE001
        pass


# --------------------------------------------------------------------------- #
# Auto-tracking of sent alerts
# --------------------------------------------------------------------------- #
def format_result(t: dict, book: dict) -> str:
    e = html.escape
    d = me.SYMBOLS[t["symbol"]]["digits"]
    icon = {"WIN": "✅", "LOSS": "❌", "EXPIRED": "⌛"}[t["outcome"]]
    what = {"WIN": "hit Take Profit", "LOSS": "hit Stop Loss",
            "EXPIRED": "closed after 7 days without hitting SL or TP"}[t["outcome"]]
    opened = datetime.fromisoformat(t["opened_utc"]).astimezone(se.MANILA_TZ)
    return "\n".join([
        f"{icon} <b>{t['outcome']}</b>: {e(t['symbol'])} {e(t['timeframe'])} {t['direction']} {what}",
        f"Entry <code>{t['entry']:.{d}f}</code> → exit <code>{float(t['exit']):.{d}f}</code> · "
        f"result <b>{float(t['r']):+.2f}R</b>",
        f"Alert sent {opened:%a %d %b %I:%M %p} Manila",
        "",
        f"📊 {e(tk.stats_line(book))}",
        "<i>Paper result on Yahoo prices (your MT5 fill may differ). Educational only.</i>",
    ])


def follow_open_trades(book: dict, now: datetime, token: str, chat_id: str, dry_run: bool) -> int:
    """Check every open tracked alert against fresh 15m candles."""
    if not book["open"]:
        return 0
    closed = 0
    still_open = []
    candles_cache: dict = {}
    for t in book["open"]:
        sym = t["symbol"]
        try:
            if sym not in candles_cache:
                candles_cache[sym] = me.fetch_ohlcv(sym, "15m")
            result = tk.check_trade(t, candles_cache[sym], now)
        except Exception as e:  # noqa: BLE001
            print(f"[tracker] {t['id']}: could not check ({e}); will retry next run")
            still_open.append(t)
            continue
        if result is None:
            still_open.append(t)
            continue
        book["closed"].append(result)
        book["open"] = [x for x in book["open"] if x["id"] != t["id"]]  # keeps the stats line right
        closed += 1
        text = format_result(result, book)
        print(f"[tracker] {result['id']} -> {result['outcome']} {result['r']:+.2f}R")
        if dry_run:
            print("----- DRY RUN RESULT -----\n" + text)
        elif not send_telegram(token, chat_id, text):
            print("[tracker] result message failed to send (result is still recorded)")
    book["open"] = still_open
    return closed


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main() -> int:
    ap = argparse.ArgumentParser(description="MT5 market monitor - Telegram alerts")
    ap.add_argument("--dry-run", action="store_true", help="print alerts, do not send or save state")
    ap.add_argument("--test-telegram", action="store_true", help="send a test message and exit")
    ap.add_argument("--state", default=os.environ.get("ALERT_STATE_FILE", DEFAULT_STATE_FILE))
    args = ap.parse_args()

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    now = datetime.now(timezone.utc)
    session = se.get_session_status(now)

    if args.test_telegram:
        if not (token and chat_id):
            print("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID must be set.")
            return 1
        ok = send_telegram(token, chat_id,
                           "✅ <b>MT5 Market Monitor connected.</b>\n"
                           f"Manila time: {html.escape(session['manila_time'])}\n"
                           f"Session: {html.escape(session['headline'])}")
        print("Test message sent." if ok else "Test message FAILED.")
        return 0 if ok else 1

    dry_run = args.dry_run or not (token and chat_id)
    if dry_run and not args.dry_run:
        print("[config] TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set: dry run (no messages sent).")

    state_path = Path(args.state)
    state = load_state(state_path)
    tracker_path = state_path.parent / "tracker.json"
    book = tk.load_tracker(tracker_path)
    calendar = se.fetch_calendar()
    if not calendar["ok"]:
        print(f"[news] {calendar.get('error')}: news pause disabled this run")

    fx_open = me.is_forex_market_open(now)
    symbols = [s for s in me.SYMBOLS if me.is_symbol_market_open(s, now)]
    skipped = [s for s in me.SYMBOLS if s not in symbols]
    print(f"[run] {session['manila_time']} Manila | session: {session['headline']} | "
          f"forex open: {fx_open}")
    if skipped:
        print(f"[run] market closed, skipping: {', '.join(skipped)}")

    summary = [f"### MT5 monitor run · {session['manila_time']} Manila",
               f"Session: **{session['headline']}** · forex open: {fx_open}",
               "", "| Symbol | TF | State | RSI | Note |", "|---|---|---|---|---|"]
    pending: list[me.Signal] = []
    fetch_failures = 0

    for sym in symbols:
        try:
            result = me.scan_symbol(sym, SCAN_TIMEFRAMES, now_utc=now)
        except Exception as e:  # noqa: BLE001
            print(f"[{sym}] scan crashed: {e}")
            fetch_failures += 1
            continue
        for tf, msg in result["errors"].items():
            print(f"[{sym} {tf}] data error: {msg}")
            summary.append(f"| {sym} | {tf} | DATA ERROR | - | {msg[:60]} |")
        if result["errors"] and not result["signals"]:
            fetch_failures += 1
        for tf, sig in result["signals"].items():
            note = ""
            if sig.direction:
                key = f"{sym}|{tf}|{sig.direction}"
                if sig.stale:
                    note = "stale candle, not alerted"
                elif recently_alerted(state, key, now):
                    note = "already alerted < 4h ago"
                elif se.news_pause_status(sym, calendar, now)["paused"]:
                    ev = se.news_pause_status(sym, calendar, now)["active"][0]
                    note = f"held: big news ({ev['currency']} {ev['title']})"
                else:
                    pending.append(sig)
                    note = "ALERT"
            print(f"[{sym} {tf}] {sig.label} | price {sig.price} | RSI {sig.rsi} {note}")
            summary.append(f"| {sym} | {tf} | {sig.label} | {sig.rsi} | {note} |")

    sent = 0
    if pending:
        # Only spend a Gemini call / RSS fetch when there is something to send
        try:
            risk = se.get_news_risk(limit=5)
            risk_flag = risk["ai"]["risk_flag"]
            ai_brief = risk["ai"].get("brief")
        except Exception as e:  # noqa: BLE001
            print(f"[news] risk flag failed: {e}")
            risk_flag, ai_brief = "NOT EVALUATED (news error)", None
        if session["rollover_warning"]:
            risk_flag += " · ROLLOVER: spreads wide"
        for sig in pending:
            nxt = se.news_pause_status(sig.symbol, calendar, now)["next"]
            text = format_alert(sig, session, risk_flag, ai_brief,
                                se.describe_event(nxt, now) if nxt else None)
            if dry_run:
                print("----- DRY RUN ALERT -----\n" + text + "\n-------------------------")
                continue
            if send_telegram(token, chat_id, text):
                state[f"{sig.symbol}|{sig.timeframe}|{sig.direction}"] = now.isoformat()
                tk.register_alert(book, sig, now, risk_flag)
                sent += 1
                print(f"[telegram] sent {sig.symbol} {sig.timeframe} {sig.direction}")

    closed_now = follow_open_trades(book, now, token, chat_id, dry_run)

    if not dry_run:
        save_state(state_path, state, now)
        tk.save_tracker(tracker_path, book)
    summary += ["", tk.stats_line(book), f"Trades closed this run: {closed_now}"]
    summary += ["", f"Alerts triggered: {len(pending)} · sent: {sent} · "
                    f"symbols with data failures: {fetch_failures}"]
    write_summary(summary)
    print(f"[done] triggered {len(pending)}, sent {sent}, data failures {fetch_failures}")
    # Exit 0 even on Yahoo hiccups so GitHub does not email a failure every 15 minutes;
    # check the run summary instead. Fail only if NOTHING could be fetched at all.
    if symbols and fetch_failures == len(symbols):
        print("[done] every symbol failed to fetch (Yahoo blocked/rate-limited?)")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
