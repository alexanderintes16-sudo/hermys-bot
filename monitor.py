"""
monitor.py - 24/7 Telegram alert worker (GitHub Actions friendly)
=================================================================
Scans the markets and timeframes chosen in settings() (default: XAUUSD, EURUSD, GBPUSD, USDJPY on 1h).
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
from typing import Optional

import requests

import market_engine as me
import sentiment_engine as se
import tracker as tk

SCAN_TIMEFRAMES = ["1h", "4h"]
DEDUPE_WINDOW = timedelta(hours=4)
STATE_RETENTION = timedelta(days=2)
DEFAULT_STATE_FILE = "state/alert_state.json"
# Defaults for the alert filters (override with GitHub repository Variables).
DEFAULT_ALERT_SYMBOLS = ("XAUUSD", "EURUSD", "GBPUSD", "USDJPY")  # USDJPY added after the half-close test (+24R)
# Defaults picked from the real-data backtest (Dec 2026): 1h + breakeven on the
# best 3 symbols did best; grade/strict/session filters cut trades but did not add profit.
DEFAULT_ALERT_TIMEFRAMES = ("1h",)
DEFAULT_MIN_GRADE = "C"
DEFAULT_STRICT_TREND = False
DEFAULT_SESSIONS_ONLY = False
GRADE_ICON = {"A": "🅰️", "B": "🅱️", "C": "©️"}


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
def tg_api(token: str, method: str, payload: dict) -> Optional[dict]:
    """Call the Telegram Bot API. Returns the `result` or None. Never prints the token."""
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/{method}", json=payload, timeout=20)
        data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if r.status_code == 200 and data.get("ok"):
            return data.get("result")
        print(f"[telegram] {method} failed: HTTP {r.status_code} {data.get('description', '')[:200]}")
    except requests.RequestException as e:
        print(f"[telegram] {method} network error: {type(e).__name__}")
    except ValueError:
        print(f"[telegram] {method}: bad response")
    return None


def send_telegram(token: str, chat_id: str, text: str, reply_markup: Optional[dict] = None) -> Optional[int]:
    """Send an HTML message. Returns Telegram's message_id (truthy) or None."""
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
               "disable_web_page_preview": True}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    res = tg_api(token, "sendMessage", payload)
    if res is None and reply_markup:
        # Older Telegram clients/APIs may reject a button type: retry without buttons.
        payload.pop("reply_markup")
        res = tg_api(token, "sendMessage", payload)
    return res.get("message_id") if isinstance(res, dict) else None


def alert_buttons(trade_id: str, copy_text: str, robot: bool = False) -> dict:
    rows = [[{"text": "📋 Copy order", "copy_text": {"text": copy_text[:256]}}]]
    if robot:
        # Read straight from Telegram by the HermysAutoTrader robot in MT5 (mt5/README.md)
        rows.append([{"text": "🤖 Place on MT5", "callback_data": f"place|{trade_id}"[:64]}])
    return {"inline_keyboard": rows + [
        [{"text": "✅ I took it", "callback_data": f"took|{trade_id}"[:64]},
         {"text": "⏭ Skip", "callback_data": f"skip|{trade_id}"[:64]}],
    ]}


def process_button_presses(book: dict, token: str, chat_id: str) -> int:
    """Read 'I took it' / 'Skip' taps since the last run (Telegram keeps them ~24h)."""
    offset = int(book.get("tg_offset", 0) or 0)
    updates = tg_api(token, "getUpdates", {"offset": offset, "timeout": 0,
                                           "allowed_updates": ["callback_query"]}) or []
    handled = 0
    for u in updates:
        book["tg_offset"] = max(int(book.get("tg_offset", 0) or 0), int(u["update_id"]) + 1)
        cq = u.get("callback_query")
        if not cq:
            continue
        msg = cq.get("message") or {}
        if str((msg.get("chat") or {}).get("id")) != str(chat_id):
            continue                      # only the owner's chat may update the journal
        action, _, trade_id = (cq.get("data") or "").partition("|")
        trade = tk.find_trade(book, trade_id)
        if action not in ("took", "skip", "place") or trade is None:
            continue
        trade["user_action"] = {"took": "TOOK", "skip": "SKIPPED", "place": "PLACED"}[action]
        trade["user_action_utc"] = datetime.now(timezone.utc).isoformat()
        handled += 1
        label = {"took": "✅ You took this trade", "skip": "⏭ You skipped this one",
                 "place": "🤖 Sent to your MT5 robot"}[action]
        if action != "place":   # the MT5 robot already answered its own button
            tg_api(token, "answerCallbackQuery", {"callback_query_id": cq["id"], "text": label})
        rows = [r for r in ((msg.get("reply_markup") or {}).get("inline_keyboard") or [])
                if any("copy_text" in b for b in r)]
        rows.append([{"text": label, "callback_data": "noop"}])
        tg_api(token, "editMessageReplyMarkup", {"chat_id": chat_id, "message_id": msg.get("message_id"),
                                                 "reply_markup": {"inline_keyboard": rows}})
        print(f"[buttons] {trade_id}: {trade['user_action']}")
    return handled


def _env_bool(name: str, default: bool) -> bool:
    v = os.environ.get(name, "").strip().lower()
    return default if not v else v in ("1", "true", "yes", "on")


def settings() -> dict:
    """Alert filters, set as GitHub repository Variables (all optional)."""
    syms = [x.strip().upper() for x in os.environ.get("ALERT_SYMBOLS", "").split(",") if x.strip()]
    grade = os.environ.get("MIN_GRADE", "").strip().upper()
    tfs = [x.strip().lower() for x in os.environ.get("ALERT_TIMEFRAMES", "").split(",") if x.strip()]
    return {
        "timeframes": [x for x in tfs if x in SCAN_TIMEFRAMES] or list(DEFAULT_ALERT_TIMEFRAMES),
        "symbols": [x for x in syms if x in me.SYMBOLS] or list(DEFAULT_ALERT_SYMBOLS),
        "min_grade": grade if grade in ("A", "B", "C") else DEFAULT_MIN_GRADE,
        "strict_trend": _env_bool("STRICT_TREND", DEFAULT_STRICT_TREND),
        "sessions_only": _env_bool("SESSIONS_ONLY", DEFAULT_SESSIONS_ONLY),
        "breakeven": _env_bool("BREAKEVEN_ALERT", True),
        "partial": _env_bool("PARTIAL_CLOSE", True),
        "news_guard": _env_bool("NEWS_GUARD", True),
        "robot": _env_bool("MT5_ROBOT", False),
    }


def filter_reason(sig: me.Signal, cfg: dict) -> Optional[str]:
    """Why a valid signal should NOT be sent with the current settings (None = send)."""
    need = {"A": 4, "B": 3, "C": 0}[cfg["min_grade"]]
    if sig.score < need:
        return f"grade {sig.grade} ({sig.score}/5) is below your minimum {cfg['min_grade']}"
    if cfg["strict_trend"] and not sig.checks.get("trend_agrees"):
        return "bigger trends don't fully agree (strict trend filter)"
    if cfg["sessions_only"] and not sig.checks.get("active_hours"):
        return "outside London/New York hours"
    return None


def _env_float(name: str, default: float) -> float:
    try:
        v = float(os.environ.get(name, "").strip() or default)
        return v if v > 0 else default
    except ValueError:
        return default


# Example offset (in pips) used to show "if your MT5 price is different" maths.
_EXAMPLE_OFFSET_PIPS = {"XAUUSD": -50, "EURUSD": 3, "USDJPY": 3, "GBPUSD": 3, "BTCUSD": 20}


def order_copy_text(sig: me.Signal, mt5_symbol: str, vol: str, sl_txt: str, tp_txt: str) -> str:
    return (f"Symbol:      {mt5_symbol}\n"
            f"Order:       {sig.direction} · Market Execution\n"
            f"Volume:      {vol}\n"
            f"Stop Loss:   {sl_txt}\n"
            f"Take Profit: {tp_txt}")


def copy_text_for(sig: me.Signal) -> str:
    """Same text as the order box, for the Copy button."""
    d = me.SYMBOLS[sig.symbol]["digits"]
    lot = me.calc_lot_size(sig.symbol, _env_float("ACCOUNT_BALANCE_USD", 1000.0),
                           _env_float("RISK_PERCENT", 1.0), sig.sl_distance, sig.entry, rr=sig.rr or 2.0)
    vol = "SKIP" if lot["too_small"] else f"{lot['lots']:.2f}"
    sym = f"{sig.symbol}{os.environ.get('MT5_SYMBOL_SUFFIX', '').strip()}"
    buy = sig.direction == "BUY"
    if sig.symbol == "XAUUSD":
        sl_txt = f"price {'-' if buy else '+'} {sig.sl_distance:.{d}f}"
        tp_txt = f"price {'+' if buy else '-'} {sig.tp_distance:.{d}f}"
    else:
        sl_txt, tp_txt = f"{sig.stop_loss:.{d}f}", f"{sig.take_profit:.{d}f}"
    return order_copy_text(sig, sym, vol, sl_txt, tp_txt)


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
    block = order_copy_text(sig, mt5_symbol, vol, sl_txt, tp_txt)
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
    checks = "\n".join(f"{'✅' if ok else '▫️'} {e(me.CHECK_LABELS[k])}" for k, ok in sig.checks.items())
    lines = [
        f"{icon} <b>{sig.direction} {e(sig.symbol)}</b> · {e(sig.timeframe)} · "
        f"<b>Grade {sig.grade}</b> ({sig.score}/5 checks)",
        "",
        *mt5_order_block(sig),
        "",
        f"<b>Quality checks:</b>\n{checks}",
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
    icon = {"WIN": "✅", "LOSS": "❌", "EXPIRED": "⌛", "BREAKEVEN": "🔒"}[t["outcome"]]
    what = {"WIN": "hit Take Profit", "LOSS": "hit Stop Loss",
            "BREAKEVEN": ("came back to entry after you closed half at +1R (half the profit kept)"
                          if t.get("partial") else
                          "came back to entry after you moved SL to breakeven (no loss)"),
            "EXPIRED": "closed after 7 days without hitting SL or TP"}[t["outcome"]]
    opened = datetime.fromisoformat(t["opened_utc"]).astimezone(se.MANILA_TZ)
    return "\n".join([
        f"{icon} <b>{t['outcome']}</b>: {e(t['symbol'])} {e(t['timeframe'])} {t['direction']} {what}",
        f"Entry <code>{t['entry']:.{d}f}</code> → exit <code>{float(t['exit']):.{d}f}</code> · "
        f"result <b>{float(t['r']):+.2f}R</b>",
        f"Alert sent {opened:%a %d %b %I:%M %p} Manila"
        + (f" · grade {e(str(t.get('grade')))}" if t.get("grade") else "")
        + {"TOOK": " · you took it", "SKIPPED": " · you skipped it"}.get(t.get("user_action", ""), ""),
        "",
        f"📊 {e(tk.stats_line(book))}",
        "<i>Paper result on Yahoo prices (your MT5 fill may differ). Educational only.</i>",
    ])


def format_breakeven(t: dict, partial: bool = False) -> str:
    e = html.escape
    d = me.SYMBOLS[t["symbol"]]["digits"]
    return "\n".join([
        f"🔒 <b>{'Close half + ' if partial else ''}Move your Stop Loss to breakeven</b>: "
        f"{e(t['symbol'])} {e(t['timeframe'])} {t['direction']}",
        f"Price is now 1R in profit (entry <code>{t['entry']:.{d}f}</code>).",
        *(["1️⃣ In MT5: <b>Trade</b> tab → tap the trade → <b>Close</b> → set Volume to <b>half</b> "
           "(e.g. 0.02 → 0.01) → Close. That banks half the profit now."] if partial else []),
        f"{'2️⃣' if partial else ''} In MT5: <b>Trade</b> tab → tap the trade → <b>Modify</b> → "
        "set Stop Loss = your entry price → Modify.",
        "Now the worst case is about $0 instead of a full loss. Keep the Take Profit as it is.",
        *(["<i>If your lot is 0.01 it can't be split: just move the Stop Loss.</i>"] if partial else []),
        "<i>Educational only.</i>",
    ])


def follow_open_trades(book: dict, now: datetime, token: str, chat_id: str, dry_run: bool,
                       breakeven: bool = True, partial: bool = False) -> int:
    """Check every open tracked alert against fresh 15m candles."""
    if not book["open"]:
        return 0
    closed = 0
    still_open = []
    candles_cache: dict = {}
    for t in list(book["open"]):
        sym = t["symbol"]
        try:
            if sym not in candles_cache:
                candles_cache[sym] = me.fetch_ohlcv(sym, "15m")
            result, be_reached = tk.check_trade(t, candles_cache[sym], now,
                                                breakeven_r=1.0 if breakeven else None,
                                                partial=partial)
        except Exception as e:  # noqa: BLE001
            print(f"[tracker] {t['id']}: could not check ({e}); will retry next run")
            still_open.append(t)
            continue
        if result is None:
            if be_reached and not t.get("be_alerted"):
                t["be_alerted"] = now.isoformat()
                text = format_breakeven(t, partial)
                print(f"[tracker] {t['id']}: breakeven reached")
                if dry_run:
                    print("----- DRY RUN BREAKEVEN -----\n" + text)
                else:
                    send_telegram(token, chat_id, text)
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
    cfg = settings()
    print(f"[settings] symbols {','.join(cfg['symbols'])} | timeframes {','.join(cfg['timeframes'])} | min grade {cfg['min_grade']} | "
          f"strict trend {cfg['strict_trend']} | London/NY only {cfg['sessions_only']} | "
          f"breakeven alerts {cfg['breakeven']} | news guard {cfg['news_guard']} | close half {cfg['partial']} | MT5 robot button {cfg['robot']}")
    if not dry_run:
        try:
            n = process_button_presses(book, token, chat_id)
            if n:
                print(f"[buttons] recorded {n} button press(es)")
        except Exception as e:  # noqa: BLE001
            print(f"[buttons] could not read button presses: {e}")
    calendar = se.fetch_calendar()
    if not calendar["ok"]:
        print(f"[news] {calendar.get('error')}: news pause disabled this run")

    fx_open = me.is_forex_market_open(now)
    symbols = [s for s in cfg["symbols"] if me.is_symbol_market_open(s, now)]
    skipped = [s for s in cfg["symbols"] if s not in symbols]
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
            result = me.scan_symbol(sym, cfg["timeframes"], now_utc=now)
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
                elif filter_reason(sig, cfg):
                    note = f"filtered: {filter_reason(sig, cfg)}"
                else:
                    pending.append(sig)
                    note = "ALERT"
            g = f" grade {sig.grade} ({sig.score}/5)" if sig.direction else ""
            print(f"[{sym} {tf}] {sig.label}{g} | price {sig.price} | RSI {sig.rsi} {note}")
            summary.append(f"| {sym} | {tf} | {sig.label}{g} | {sig.rsi} | {note} |")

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
        hold_all = None
        if cfg["news_guard"] and "CAUTION" in risk_flag.upper():
            hold_all = "AI news check says CAUTION (big news / high volatility)"
        elif cfg["news_guard"] and session["rollover_warning"]:
            hold_all = "rollover hour, spreads are wide"
        if hold_all:
            print(f"[news guard] holding {len(pending)} alert(s): {hold_all}")
            summary.append(f"\n**News guard:** held {len(pending)} alert(s): {hold_all}")
            pending = []
        for sig in list(pending):
            nxt = se.news_pause_status(sig.symbol, calendar, now)["next"]
            if cfg["news_guard"] and nxt and nxt["time_utc"] - now < timedelta(minutes=60):
                print(f"[news guard] {sig.symbol}: {nxt['currency']} {nxt['title']} within 60 min, not sent")
                summary.append(f"\n**News guard:** {sig.symbol} held, {nxt['currency']} {nxt['title']} within 60 min")
                continue
            text = format_alert(sig, session, risk_flag, ai_brief,
                                se.describe_event(nxt, now) if nxt else None)
            if dry_run:
                print("----- DRY RUN ALERT -----\n" + text + "\n-------------------------")
                continue
            tid = tk.trade_id(sig, now)
            msg_id = send_telegram(token, chat_id, text, alert_buttons(tid, copy_text_for(sig), cfg["robot"]))
            if msg_id:
                state[f"{sig.symbol}|{sig.timeframe}|{sig.direction}"] = now.isoformat()
                tk.register_alert(book, sig, now, risk_flag, message_id=msg_id)
                sent += 1
                print(f"[telegram] sent {sig.symbol} {sig.timeframe} {sig.direction}")

    closed_now = follow_open_trades(book, now, token, chat_id, dry_run, breakeven=cfg["breakeven"],
                                   partial=cfg["breakeven"] and cfg["partial"])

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
