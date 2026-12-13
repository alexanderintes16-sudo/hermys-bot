"""
tracker.py - automatic result tracking for every alert the bot sends.

After an alert goes out, the bot "follows" it as a paper trade. On each run it
checks the newest 15-minute candles: if price reaches the Take-Profit first it
is a WIN, if it reaches the Stop-Loss first it is a LOSS (if one candle touches
both, it counts as a LOSS, to stay conservative). Trades that hit neither
within 7 days are closed as EXPIRED at the last price.

The record is kept in state/tracker.json, which the GitHub workflow stores on
the repo's `bot-data` branch, and the dashboard reads it from there.
EDUCATIONAL USE ONLY. These are paper results on Yahoo prices, not MT5 fills.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional, Tuple

import pandas as pd

MAX_TRADE_AGE = timedelta(days=7)
MAX_CLOSED_KEPT = 500


def empty_tracker() -> dict:
    return {"open": [], "closed": [], "started_utc": datetime.now(timezone.utc).isoformat()}


def load_tracker(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and "open" in data and "closed" in data:
            return data
    except FileNotFoundError:
        pass
    except Exception as e:  # noqa: BLE001
        print(f"[tracker] could not read {path}: {e}; starting fresh")
    return empty_tracker()


def save_tracker(path: Path, tracker: dict) -> None:
    tracker["closed"] = tracker["closed"][-MAX_CLOSED_KEPT:]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(tracker, indent=2), encoding="utf-8")


def trade_id(sig, opened_utc: datetime) -> str:
    return f"{sig.symbol}-{sig.timeframe}-{sig.direction}-{opened_utc:%Y%m%d%H%M}"


def register_alert(tracker: dict, sig, opened_utc: datetime, risk_flag: str = "",
                   message_id: Optional[int] = None) -> dict:
    trade = {
        "id": trade_id(sig, opened_utc),
        "grade": getattr(sig, "grade", None), "score": getattr(sig, "score", None),
        "message_id": message_id,
        "symbol": sig.symbol, "timeframe": sig.timeframe, "direction": sig.direction,
        "entry": sig.entry, "stop_loss": sig.stop_loss, "take_profit": sig.take_profit,
        "rr": sig.rr, "opened_utc": opened_utc.isoformat(), "risk_flag": risk_flag,
    }
    tracker["open"].append(trade)
    return trade


def check_trade(trade: dict, candles: pd.DataFrame, now_utc: datetime,
                breakeven_r: Optional[float] = 1.0,
                partial: bool = False) -> Tuple[Optional[dict], bool]:
    """Replay 15m candles since the alert.

    Returns (closed_trade_or_None, breakeven_reached). With breakeven_r set, once
    price has moved breakeven_r x risk in profit, the stop is treated as moved to
    entry from the next candle on (that's what the breakeven alert tells you to do),
    so a later reversal closes as BREAKEVEN (0R) instead of a LOSS.
    With partial=True, half the trade is also closed at that point, so the
    first breakeven_r x 0.5 R is banked (BREAKEVEN = +0.5R, WIN = +1.5R at 1:2).
    """
    opened = datetime.fromisoformat(trade["opened_utc"])
    after = candles[candles.index >= pd.Timestamp(opened)]
    buy = trade["direction"] == "BUY"
    sl, tp, entry = trade["stop_loss"], trade["take_profit"], trade["entry"]
    risk = abs(entry - sl) or 1e-12
    trigger = None
    if breakeven_r:
        trigger = entry + breakeven_r * risk if buy else entry - breakeven_r * risk
    stop, be = sl, False
    banked, size = 0.0, 1.0
    for ts, row in after.iterrows():
        hit_sl = row["Low"] <= stop if buy else row["High"] >= stop
        hit_tp = row["High"] >= tp if buy else row["Low"] <= tp
        if hit_sl or hit_tp:
            if hit_sl:
                outcome, exit_price = ("BREAKEVEN", entry) if be else ("LOSS", sl)
            else:
                outcome, exit_price = "WIN", tp
            move = (exit_price - entry) if buy else (entry - exit_price)
            return ({**trade, "outcome": outcome, "exit": exit_price, "be_reached": be,
                     "partial": size < 1.0, "closed_utc": ts.to_pydatetime().isoformat(),
                     "r": round(banked + size * move / risk, 2)}, be)
        if trigger is not None and not be:
            if (row["High"] >= trigger) if buy else (row["Low"] <= trigger):
                be, stop = True, entry
                if partial:
                    banked, size = 0.5 * breakeven_r, 0.5
    if now_utc - opened >= MAX_TRADE_AGE:
        last = float(after["Close"].iloc[-1]) if len(after) else entry
        move = (last - entry) if buy else (entry - last)
        return ({**trade, "outcome": "EXPIRED", "exit": last, "be_reached": be, "partial": size < 1.0,
                 "closed_utc": now_utc.isoformat(), "r": round(banked + size * move / risk, 2)}, be)
    return None, be


def find_trade(tracker: dict, trade_id: str) -> Optional[dict]:
    for t in tracker.get("open", []) + tracker.get("closed", []):
        if t.get("id") == trade_id:
            return t
    return None


def stats(tracker: dict) -> dict:
    closed: List[dict] = tracker.get("closed", [])
    wins = sum(1 for t in closed if t["outcome"] == "WIN")
    losses = sum(1 for t in closed if t["outcome"] == "LOSS")
    expired = sum(1 for t in closed if t["outcome"] == "EXPIRED")
    breakevens = sum(1 for t in closed if t["outcome"] == "BREAKEVEN")
    taken = [t for t in closed if t.get("user_action") in ("TOOK", "PLACED")]
    t_w = sum(1 for t in taken if t["outcome"] == "WIN")
    t_l = sum(1 for t in taken if t["outcome"] == "LOSS")
    total_r = round(sum(float(t.get("r", 0)) for t in closed), 2)
    decided = wins + losses
    return {"open": len(tracker.get("open", [])), "closed": len(closed), "wins": wins,
            "losses": losses, "expired": expired, "total_r": total_r,
            "win_rate": round(wins / decided * 100, 1) if decided else None,
            "breakevens": breakevens, "taken": len(taken), "taken_wins": t_w, "taken_losses": t_l,
            "taken_total_r": round(sum(float(t.get("r", 0)) for t in taken), 2),
            "taken_win_rate": round(t_w / (t_w + t_l) * 100, 1) if (t_w + t_l) else None}


def stats_line(tracker: dict) -> str:
    s = stats(tracker)
    wr = f"{s['win_rate']}%" if s["win_rate"] is not None else "n/a"
    return (f"Bot record: {s['wins']}W / {s['losses']}L"
            + (f" / {s['breakevens']} BE" if s["breakevens"] else "")
            + (f" / {s['expired']} expired" if s["expired"] else "")
            + f" · win rate {wr} · total {s['total_r']:+.2f}R · {s['open']} still open")
