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
from typing import List, Optional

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


def register_alert(tracker: dict, sig, opened_utc: datetime, risk_flag: str = "") -> dict:
    trade = {
        "id": f"{sig.symbol}-{sig.timeframe}-{sig.direction}-{opened_utc:%Y%m%d%H%M}",
        "symbol": sig.symbol, "timeframe": sig.timeframe, "direction": sig.direction,
        "entry": sig.entry, "stop_loss": sig.stop_loss, "take_profit": sig.take_profit,
        "rr": sig.rr, "opened_utc": opened_utc.isoformat(), "risk_flag": risk_flag,
    }
    tracker["open"].append(trade)
    return trade


def check_trade(trade: dict, candles: pd.DataFrame, now_utc: datetime) -> Optional[dict]:
    """Return the closed trade dict if SL/TP was hit (or it expired), else None."""
    opened = datetime.fromisoformat(trade["opened_utc"])
    after = candles[candles.index >= pd.Timestamp(opened)]
    buy = trade["direction"] == "BUY"
    sl, tp, entry = trade["stop_loss"], trade["take_profit"], trade["entry"]
    risk = abs(entry - sl) or 1e-12
    for ts, row in after.iterrows():
        hit_sl = row["Low"] <= sl if buy else row["High"] >= sl
        hit_tp = row["High"] >= tp if buy else row["Low"] <= tp
        if hit_sl or hit_tp:
            outcome = "LOSS" if hit_sl else "WIN"
            exit_price = sl if hit_sl else tp
            move = (exit_price - entry) if buy else (entry - exit_price)
            return {**trade, "outcome": outcome, "exit": exit_price,
                    "closed_utc": ts.to_pydatetime().isoformat(), "r": round(move / risk, 2)}
    if now_utc - opened >= MAX_TRADE_AGE:
        last = float(after["Close"].iloc[-1]) if len(after) else entry
        move = (last - entry) if buy else (entry - last)
        return {**trade, "outcome": "EXPIRED", "exit": last,
                "closed_utc": now_utc.isoformat(), "r": round(move / risk, 2)}
    return None


def stats(tracker: dict) -> dict:
    closed: List[dict] = tracker.get("closed", [])
    wins = sum(1 for t in closed if t["outcome"] == "WIN")
    losses = sum(1 for t in closed if t["outcome"] == "LOSS")
    expired = sum(1 for t in closed if t["outcome"] == "EXPIRED")
    total_r = round(sum(float(t.get("r", 0)) for t in closed), 2)
    decided = wins + losses
    return {"open": len(tracker.get("open", [])), "closed": len(closed), "wins": wins,
            "losses": losses, "expired": expired, "total_r": total_r,
            "win_rate": round(wins / decided * 100, 1) if decided else None}


def stats_line(tracker: dict) -> str:
    s = stats(tracker)
    wr = f"{s['win_rate']}%" if s["win_rate"] is not None else "n/a"
    return (f"Bot record: {s['wins']}W / {s['losses']}L"
            + (f" / {s['expired']} expired" if s["expired"] else "")
            + f" · win rate {wr} · total {s['total_r']:+.2f}R · {s['open']} still open")
