"""
backtest_engine.py
------------------
Replays the exact HIGH-PROBABILITY BUY / SELL zone rules from market_engine.py
over historical Yahoo Finance candles and measures what would have happened:
did price reach Take-Profit or Stop-Loss first?

Rules of the simulation (kept deliberately conservative):
* No look-ahead: a signal on a bar uses only that bar's close and the higher-
  timeframe trend from HTF candles that had already CLOSED at that moment.
* Entry at the signal bar's close. SL = 1.5 x ATR, TP = SL distance x R:R.
* If a later candle touches both SL and TP, the trade is counted as a LOSS
  (we can't know which came first inside the candle).
* One trade at a time per symbol/timeframe: new signals are ignored while a
  trade is open (similar to the bot's 4-hour dedupe).
* Trades still open after `max_hold_bars` are closed at that bar's close.
* Optional spread cost is charged on every trade.

Results are in R (multiples of the amount risked): a full SL = -1R, a full TP
= +R:R. EDUCATIONAL USE ONLY: past results do not predict future results.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

import market_engine as me

# Longer history than the live dashboard (Yahoo maximums for each interval).
_HISTORY_PLAN = {
    "15m": ("60d", "15m"),
    "1h": ("730d", "1h"),
    "4h": ("730d", "1h"),   # resampled
    "1d": ("10y", "1d"),
}

# Typical Vantage-style STANDARD account spreads in pips (approximate; edit in UI).
DEFAULT_SPREAD_PIPS = {"XAUUSD": 3.0, "EURUSD": 1.2, "USDJPY": 1.5, "GBPUSD": 1.6, "BTCUSD": 25.0}
DEFAULT_MAX_HOLD = {"15m": 96, "1h": 72, "4h": 42, "1d": 20}   # ~1 day, 3 days, 1 week, 1 month


def load_history_frames(symbol: str, timeframes: List[str]) -> Tuple[Dict[str, pd.DataFrame], Dict[str, str]]:
    """Download long history for the backtest and add indicators."""
    ticker = me.SYMBOLS[symbol]["ticker"]
    raw_cache: Dict[Tuple[str, str], pd.DataFrame] = {}
    frames: Dict[str, pd.DataFrame] = {}
    errors: Dict[str, str] = {}
    for tf in timeframes:
        period, interval = _HISTORY_PLAN[tf]
        key = (period, interval)
        try:
            if key not in raw_cache:
                raw_cache[key] = me._normalise(me._download(ticker, period, interval))
            raw = raw_cache[key]
            df = me.resample_4h(raw) if tf == "4h" else raw
            if len(df) < 250:
                raise me.MarketDataError(f"only {len(df)} {tf} candles available")
            frames[tf] = me.add_indicators(df)
        except me.MarketDataError as e:
            errors[tf] = str(e)
        except Exception as e:  # noqa: BLE001
            errors[tf] = f"Unexpected data error: {e}"
    return frames, errors


def _trend_series(df: pd.DataFrame) -> pd.Series:
    c, e50, e200 = df["Close"], df["EMA50"], df["EMA200"]
    out = pd.Series("NEUTRAL", index=df.index, dtype=object)
    out[(c > e50) & (e50 > e200)] = "BULLISH"
    out[(c < e50) & (e50 < e200)] = "BEARISH"
    out[e200.isna()] = np.nan   # not enough history yet
    return out


def _htf_trend_at(base: pd.DataFrame, base_tf: str, htf: pd.DataFrame, htf_tf: str) -> pd.Series:
    """HTF trend known at each base bar's CLOSE, using only closed HTF candles."""
    tr = _trend_series(htf)
    tr.index = tr.index + pd.Timedelta(minutes=me.TF_MINUTES[htf_tf])          # HTF close times
    base_close = base.index + pd.Timedelta(minutes=me.TF_MINUTES[base_tf])     # base close times
    left = pd.DataFrame({"t": base_close}).sort_values("t")
    right = pd.DataFrame({"t": tr.index, "trend": tr.values}).sort_values("t")
    m = pd.merge_asof(left, right, on="t", direction="backward")
    return pd.Series(m["trend"].values, index=base.index)


@dataclass
class BacktestResult:
    symbol: str
    timeframe: str
    trades: pd.DataFrame
    stats: dict
    first_bar: Optional[pd.Timestamp]
    last_bar: Optional[pd.Timestamp]


def run_backtest(symbol: str, timeframe: str, frames: Dict[str, pd.DataFrame],
                 rr: float = me.MIN_RR, max_hold_bars: Optional[int] = None,
                 spread_pips: float = 0.0, min_grade: Optional[str] = None,
                 strict_htf: bool = False, sessions_only: bool = False,
                 breakeven_r: Optional[float] = None, sl_atr_mult: Optional[float] = None,
                 partial_r: Optional[float] = None, trail_atr: Optional[float] = None,
                 rr_floor: bool = True, trend_boost: float = 1.0) -> BacktestResult:
    """Replay the signal rules. Optional filters mirror the live bot settings:
    min_grade ("A"/"B"), strict_htf (bigger trends must agree, not just be neutral),
    sessions_only (London/New York hours), breakeven_r (move SL to entry at +N R).
    Exit experiments: sl_atr_mult (stop distance in ATR), partial_r (close half at +N R,
    then stop to entry), trail_atr (once breakeven/partial triggers, trail the stop this
    many ATR behind the best price). rr_floor=False allows testing R:R below 1:2."""
    rr = max(rr, me.MIN_RR) if rr_floor else rr
    sl_mult = sl_atr_mult or me.SL_ATR_MULT
    max_hold = max_hold_bars or DEFAULT_MAX_HOLD[timeframe]
    spec = me.SYMBOLS[symbol]
    spread = spread_pips * spec["pip_size"]
    df = frames[timeframe]
    htfs = me.higher_timeframes_for(timeframe)

    # Higher-timeframe filter, aligned without look-ahead.
    if htfs == [timeframe]:              # 1d uses its own trend
        htf_cols = {timeframe: _trend_series(df)}
    else:
        htf_cols = {h: _htf_trend_at(df, timeframe, frames[h], h) for h in htfs}
    htf_df = pd.DataFrame(htf_cols)
    htf_known = htf_df.notna().all(axis=1)
    buy_ok = htf_known & htf_df.isin(["BULLISH", "NEUTRAL"]).all(axis=1)
    sell_ok = htf_known & htf_df.isin(["BEARISH", "NEUTRAL"]).all(axis=1)

    tol = me.BAND_TOLERANCE_ATR * df["ATR"]
    valid = df[["RSI", "ATR", "BB_LOWER", "BB_UPPER", "EMA200"]].notna().all(axis=1)
    buy_sig = valid & buy_ok & (df["Low"] <= df["BB_LOWER"] + tol) & (df["RSI"] < me.RSI_BUY_MAX)
    sell_sig = valid & sell_ok & (df["High"] >= df["BB_UPPER"] - tol) & (df["RSI"] > me.RSI_SELL_MIN)

    # ---- quality checks (same as live market_engine.quality_checks) ----
    rsi, prev_rsi = df["RSI"], df["RSI"].shift(1)
    close_times = df.index + pd.Timedelta(minutes=me.TF_MINUTES[timeframe])
    active = pd.Series([me.is_london_or_ny(t.to_pydatetime()) for t in close_times], index=df.index)
    buy_score = ((htf_df == "BULLISH").all(axis=1).astype(int) + (rsi < me.RSI_DEEP_BUY).astype(int)
                 + (df["Close"] > df["BB_LOWER"]).astype(int) + (rsi > prev_rsi).astype(int)
                 + active.astype(int))
    sell_score = ((htf_df == "BEARISH").all(axis=1).astype(int) + (rsi > me.RSI_DEEP_SELL).astype(int)
                  + (df["Close"] < df["BB_UPPER"]).astype(int) + (rsi < prev_rsi).astype(int)
                  + active.astype(int))
    if strict_htf:
        buy_sig &= (htf_df == "BULLISH").all(axis=1)
        sell_sig &= (htf_df == "BEARISH").all(axis=1)
    if sessions_only:
        buy_sig &= active
        sell_sig &= active
    if min_grade in ("A", "B"):
        need = 4 if min_grade == "A" else 3
        buy_sig &= buy_score >= need
        sell_sig &= sell_score >= need
    b_score, s_score = buy_score.to_numpy(), sell_score.to_numpy()
    bull_all = (htf_df == "BULLISH").all(axis=1).to_numpy()
    bear_all = (htf_df == "BEARISH").all(axis=1).to_numpy()

    o_hi, o_lo, o_cl, atr = (df["High"].to_numpy(), df["Low"].to_numpy(),
                             df["Close"].to_numpy(), df["ATR"].to_numpy())
    buy_arr, sell_arr = buy_sig.to_numpy(), sell_sig.to_numpy()
    idx = df.index
    n = len(df)
    trades = []
    i = 0
    while i < n - 1:
        if not (buy_arr[i] or sell_arr[i]):
            i += 1
            continue
        direction = "BUY" if buy_arr[i] else "SELL"
        entry = o_cl[i]
        sl_d = sl_mult * atr[i]
        tp_d = sl_d * rr
        if not np.isfinite(sl_d) or sl_d <= 0:
            i += 1
            continue
        sl = entry - sl_d if direction == "BUY" else entry + sl_d
        tp = entry + tp_d if direction == "BUY" else entry - tp_d
        outcome, exit_price, j = "OPEN", None, i
        last = min(n - 1, i + max_hold)
        be_active = False
        stop = sl
        be_trigger = None
        if breakeven_r:
            be_trigger = entry + breakeven_r * sl_d if direction == "BUY" else entry - breakeven_r * sl_d
        part_trigger = None
        if partial_r:
            part_trigger = entry + partial_r * sl_d if direction == "BUY" else entry - partial_r * sl_d
        banked, size = 0.0, 1.0          # R already locked in by a partial close, open fraction
        best = entry
        for j in range(i + 1, last + 1):
            if direction == "BUY":
                hit_sl, hit_tp = o_lo[j] <= stop, o_hi[j] >= tp
            else:
                hit_sl, hit_tp = o_hi[j] >= stop, o_lo[j] <= tp
            if hit_sl:                     # SL first if both touched (conservative)
                exit_price = stop
                locked = (stop - entry) if direction == "BUY" else (entry - stop)
                if not be_active:
                    outcome, exit_price = "LOSS", sl
                elif locked > 1e-12 or banked > 0:
                    outcome = "TRAILED" if locked > 1e-12 else "PARTIAL"
                else:
                    outcome = "BREAKEVEN"
                break
            if hit_tp:
                outcome, exit_price = "WIN", tp
                break
            # Management below takes effect from the NEXT candle (no same-candle optimism)
            best = max(best, o_hi[j]) if direction == "BUY" else min(best, o_lo[j])
            if part_trigger is not None and size == 1.0:
                if (o_hi[j] >= part_trigger) if direction == "BUY" else (o_lo[j] <= part_trigger):
                    banked, size = 0.5 * partial_r, 0.5
                    be_active, stop = True, entry
            if be_trigger is not None and not be_active:
                reached = o_hi[j] >= be_trigger if direction == "BUY" else o_lo[j] <= be_trigger
                if reached:
                    be_active, stop = True, entry
            if trail_atr and be_active and np.isfinite(atr[j]):
                if direction == "BUY":
                    stop = max(stop, best - trail_atr * atr[j])
                else:
                    stop = min(stop, best + trail_atr * atr[j])
        else:
            if last == n - 1 and last - i < max_hold:
                outcome, exit_price = "STILL OPEN", o_cl[last]
            else:
                outcome, exit_price = "TIMEOUT", o_cl[last]
            j = last
        move = (exit_price - entry) if direction == "BUY" else (entry - exit_price)
        r = banked + size * move / sl_d - spread / sl_d
        # "Market flow" sizing: risk trend_boost x normal when every bigger trend agrees
        aligned = bull_all[i] if direction == "BUY" else bear_all[i]
        r *= trend_boost if aligned else 1.0
        trades.append({
            "Opened (UTC)": idx[i], "Closed (UTC)": idx[j], "Direction": direction,
            "Entry": round(entry, spec["digits"]), "Stop Loss": round(sl, spec["digits"]),
            "Take Profit": round(tp, spec["digits"]), "Exit": round(exit_price, spec["digits"]),
            "Outcome": outcome, "Bars held": j - i, "R": round(r, 3),
            "Grade": me.grade_from_score(int(b_score[i] if direction == "BUY" else s_score[i])),
        })
        i = j + 1 if outcome != "STILL OPEN" else n

    tdf = pd.DataFrame(trades)
    return BacktestResult(symbol, timeframe, tdf, summarize(tdf, rr),
                          idx[0] if n else None, idx[-1] if n else None)


def summarize(trades: pd.DataFrame, rr: float) -> dict:
    breakeven_wr = 1.0 / (1.0 + rr) * 100
    if trades is None or trades.empty:
        return {"trades": 0, "wins": 0, "losses": 0, "timeouts": 0, "win_rate": None,
                "total_r": 0.0, "avg_r": None, "profit_factor": None, "max_dd_r": 0.0,
                "breakeven_win_rate": breakeven_wr, "longest_losing_streak": 0, "breakevens": 0}
    closed = trades[trades["Outcome"] != "STILL OPEN"]
    wins = int((closed["Outcome"] == "WIN").sum())
    losses = int((closed["Outcome"] == "LOSS").sum())
    timeouts = int((closed["Outcome"] == "TIMEOUT").sum())
    breakevens = int((closed["Outcome"] == "BREAKEVEN").sum())
    r = closed["R"]
    gross_win = float(r[r > 0].sum())
    gross_loss = float(-r[r < 0].sum())
    equity = r.cumsum()
    dd = float((equity.cummax().clip(lower=0) - equity).max()) if len(equity) else 0.0
    streak = best = 0
    for v in r:
        streak = streak + 1 if v < 0 else 0
        best = max(best, streak)
    decided = wins + losses
    return {
        "trades": int(len(closed)), "wins": wins, "losses": losses, "timeouts": timeouts,
        "win_rate": (wins / decided * 100) if decided else None,
        "total_r": float(r.sum()), "avg_r": float(r.mean()) if len(r) else None,
        "profit_factor": (gross_win / gross_loss) if gross_loss > 0 else None,
        "max_dd_r": dd, "breakeven_win_rate": breakeven_wr,
        "longest_losing_streak": best, "breakevens": breakevens,
    }
