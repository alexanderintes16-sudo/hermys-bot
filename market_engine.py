"""
market_engine.py
----------------
Live market data (yfinance), technical indicators (ta), multi-timeframe trend
confluence, Buy/Sell zone detection, MT5 order-level math and lot sizing.

Read-only: this module only downloads public market data. It never connects to
a broker, never places orders and never handles credentials.

EDUCATIONAL USE ONLY. Signals are mechanical rule outputs, not financial advice.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import yfinance as yf
from ta.momentum import RSIIndicator
from ta.trend import EMAIndicator
from ta.volatility import AverageTrueRange, BollingerBands

try:  # yfinance >= 0.2.5x exposes a dedicated rate-limit exception
    from yfinance.exceptions import YFRateLimitError
except Exception:  # pragma: no cover - older/newer layouts
    class YFRateLimitError(Exception):
        pass


# --------------------------------------------------------------------------- #
# Instrument catalogue
# --------------------------------------------------------------------------- #
# contract_size and pip_size follow common MT5 retail-CFD specs (Vantage uses
# the same for these symbols). ALWAYS confirm in MT5: right-click the symbol in
# Market Watch -> Specification. The app lets you override contract size.
SYMBOLS: Dict[str, dict] = {
    "XAUUSD": {
        "ticker": "GC=F",            # COMEX gold futures, best free spot proxy
        "name": "Gold (XAUUSD)",
        "asset": "metal",
        "digits": 2,
        "pip_size": 0.10,            # 1 "pip" on gold = $0.10 price move
        "contract_size": 100,        # 1 lot = 100 oz
        "quote": "USD",
        "proxy_note": "Yahoo GC=F is a gold FUTURES price and usually sits a few "
                      "dollars above MT5 spot XAUUSD. Use the SL/TP distances "
                      "on your MT5 price.",
    },
    "EURUSD": {
        "ticker": "EURUSD=X", "name": "EUR/USD", "asset": "forex", "digits": 5,
        "pip_size": 0.0001, "contract_size": 100_000, "quote": "USD", "proxy_note": "",
    },
    "USDJPY": {
        "ticker": "USDJPY=X", "name": "USD/JPY", "asset": "forex", "digits": 3,
        "pip_size": 0.01, "contract_size": 100_000, "quote": "JPY", "proxy_note": "",
    },
    "GBPUSD": {
        "ticker": "GBPUSD=X", "name": "GBP/USD", "asset": "forex", "digits": 5,
        "pip_size": 0.0001, "contract_size": 100_000, "quote": "USD", "proxy_note": "",
    },
    "BTCUSD": {
        "ticker": "BTC-USD", "name": "Bitcoin (BTCUSD)", "asset": "crypto", "digits": 2,
        "pip_size": 1.0, "contract_size": 1, "quote": "USD",
        "proxy_note": "Crypto CFD contract sizes vary by broker; check MT5 Specification.",
    },
}

TIMEFRAMES: List[str] = ["15m", "1h", "4h", "1d"]
TF_RANK = {"15m": 0, "1h": 1, "4h": 2, "1d": 3}
TF_MINUTES = {"15m": 15, "1h": 60, "4h": 240, "1d": 1440}

# Yahoo limits: 15m data max 60 days, 1h max 730 days. 4h does not exist on
# Yahoo, so it is resampled from 1h. 180d of 1h bars gives ~750 4h bars on
# 24/5 markets, enough for EMA 200 to settle.
_FETCH_PLAN = {
    "15m": ("60d", "15m"),
    "1h": ("180d", "1h"),
    "4h": ("180d", "1h"),   # resampled
    "1d": ("2y", "1d"),
}

# Signal parameters
RSI_BUY_MAX = 35.0
RSI_SELL_MIN = 65.0
BAND_TOLERANCE_ATR = 0.20   # "near" the band = within 0.2 x ATR
SL_ATR_MULT = 1.5
MIN_RR = 2.0

NY_TZ = ZoneInfo("America/New_York")


class MarketDataError(Exception):
    """Raised with a human-readable message when data cannot be obtained."""


# --------------------------------------------------------------------------- #
# Market hours
# --------------------------------------------------------------------------- #
def is_forex_market_open(now_utc: Optional[datetime] = None) -> bool:
    """Spot FX / gold CFDs trade Sunday 17:00 to Friday 17:00 New York time.

    Using New York local time makes this correct through US daylight saving.
    In Manila that is roughly Monday 05:00/06:00 to Saturday 05:00/06:00.
    """
    now_utc = now_utc or datetime.now(timezone.utc)
    ny = now_utc.astimezone(NY_TZ)
    wd, hour = ny.weekday(), ny.hour  # Mon=0 ... Sun=6
    if wd == 5:                       # Saturday
        return False
    if wd == 4 and hour >= 17:        # Friday after 17:00 NY
        return False
    if wd == 6 and hour < 17:         # Sunday before 17:00 NY
        return False
    return True


def is_symbol_market_open(symbol: str, now_utc: Optional[datetime] = None) -> bool:
    if SYMBOLS[symbol]["asset"] == "crypto":
        return True
    return is_forex_market_open(now_utc)


# --------------------------------------------------------------------------- #
# Data fetching
# --------------------------------------------------------------------------- #
def _download(ticker: str, period: str, interval: str, retries: int = 3) -> pd.DataFrame:
    """Download OHLCV from Yahoo with retry/backoff on rate limits."""
    last_err: Optional[Exception] = None
    for attempt in range(retries):
        try:
            df = yf.Ticker(ticker).history(
                period=period, interval=interval, auto_adjust=False,
                actions=False, raise_errors=True,
            )
            if df is not None and not df.empty:
                return df
            last_err = MarketDataError(f"Yahoo returned no rows for {ticker} {interval}.")
        except YFRateLimitError as e:
            last_err = MarketDataError(
                "Yahoo Finance rate limit hit. Data will refresh automatically in a "
                "minute or two."
            )
            time.sleep(2 * (attempt + 1) ** 2)
            continue
        except TypeError:
            # Older yfinance without raise_errors kwarg
            try:
                df = yf.Ticker(ticker).history(period=period, interval=interval,
                                               auto_adjust=False, actions=False)
                if df is not None and not df.empty:
                    return df
                last_err = MarketDataError(f"Yahoo returned no rows for {ticker} {interval}.")
            except Exception as e2:  # noqa: BLE001
                last_err = e2
        except Exception as e:  # noqa: BLE001 - network / parsing errors
            msg = str(e)
            if "Too Many Requests" in msg or "Rate limit" in msg or "429" in msg:
                last_err = MarketDataError(
                    "Yahoo Finance rate limit hit. Data will refresh automatically in "
                    "a minute or two."
                )
            else:
                last_err = MarketDataError(f"Yahoo Finance request failed for {ticker}: {msg[:160]}")
        time.sleep(1.0 * (attempt + 1))
    raise last_err if isinstance(last_err, MarketDataError) else MarketDataError(str(last_err))


def _normalise(df: pd.DataFrame) -> pd.DataFrame:
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df = df.rename(columns=str.title)
    keep = [c for c in ["Open", "High", "Low", "Close", "Volume"] if c in df.columns]
    df = df[keep].copy()
    if "Volume" not in df.columns:
        df["Volume"] = 0.0
    idx = pd.DatetimeIndex(df.index)
    idx = idx.tz_localize("UTC") if idx.tz is None else idx.tz_convert("UTC")
    df.index = idx
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df = df.dropna(subset=["Open", "High", "Low", "Close"])
    # Drop zero/flat placeholder rows Yahoo sometimes emits for closed sessions
    df = df[(df["High"] > 0) & (df["Low"] > 0)]
    return df.astype(float)


def resample_4h(df_1h: pd.DataFrame) -> pd.DataFrame:
    """Build 4h candles from 1h candles (Yahoo has no native 4h interval).

    Buckets are aligned to 00/04/08/12/16/20 UTC (08/12/16/20/00/04 Manila).
    The last 4h candle may still be forming, exactly like on a live MT5 chart.
    """
    agg = {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}
    out = df_1h.resample("4h", label="left", closed="left", origin="epoch").agg(agg)
    return out.dropna(subset=["Open", "High", "Low", "Close"])


def fetch_ohlcv(symbol: str, timeframe: str,
                _cache: Optional[Dict[Tuple[str, str], pd.DataFrame]] = None) -> pd.DataFrame:
    """Return a UTC-indexed OHLCV DataFrame for an MT5 symbol and timeframe.

    `_cache` lets callers share one 1h download between the 1h and 4h frames.
    """
    if symbol not in SYMBOLS:
        raise MarketDataError(f"Unknown symbol {symbol}")
    if timeframe not in _FETCH_PLAN:
        raise MarketDataError(f"Unknown timeframe {timeframe}")
    ticker = SYMBOLS[symbol]["ticker"]
    period, interval = _FETCH_PLAN[timeframe]
    key = (ticker, interval)
    if _cache is not None and key in _cache:
        raw = _cache[key]
    else:
        raw = _normalise(_download(ticker, period, interval))
        if _cache is not None:
            _cache[key] = raw
    df = resample_4h(raw) if timeframe == "4h" else raw
    if len(df) < 30:
        raise MarketDataError(f"Not enough {timeframe} candles for {symbol} ({len(df)}).")
    return df


# --------------------------------------------------------------------------- #
# Indicators & trend
# --------------------------------------------------------------------------- #
def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    close, high, low = df["Close"], df["High"], df["Low"]
    df["EMA50"] = EMAIndicator(close, window=50, fillna=False).ema_indicator()
    df["EMA200"] = EMAIndicator(close, window=200, fillna=False).ema_indicator()
    df["RSI"] = RSIIndicator(close, window=14, fillna=False).rsi()
    bb = BollingerBands(close, window=20, window_dev=2, fillna=False)
    df["BB_UPPER"] = bb.bollinger_hband()
    df["BB_MID"] = bb.bollinger_mavg()
    df["BB_LOWER"] = bb.bollinger_lband()
    atr = AverageTrueRange(high, low, close, window=14, fillna=False).average_true_range()
    # ta returns 0.0 for the warm-up rows; treat those as missing
    df["ATR"] = atr.replace(0.0, np.nan)
    return df


def trend_of(row: pd.Series) -> str:
    price, e50, e200 = row.get("Close"), row.get("EMA50"), row.get("EMA200")
    if any(v is None or (isinstance(v, float) and math.isnan(v)) for v in (price, e50, e200)):
        return "NEUTRAL"
    if price > e50 > e200:
        return "BULLISH"
    if price < e50 < e200:
        return "BEARISH"
    return "NEUTRAL"


def candle_is_stale(df: pd.DataFrame, timeframe: str,
                    now_utc: Optional[datetime] = None) -> bool:
    """True if the latest candle is older than ~3 bars (closed market / feed lag)."""
    now_utc = now_utc or datetime.now(timezone.utc)
    last = df.index[-1].to_pydatetime()
    allowed = timedelta(minutes=TF_MINUTES[timeframe] * 3)
    if timeframe == "1d":
        allowed = timedelta(days=3)
    return (now_utc - last) > allowed


# --------------------------------------------------------------------------- #
# Signals
# --------------------------------------------------------------------------- #
@dataclass
class Signal:
    symbol: str
    timeframe: str
    direction: Optional[str]           # "BUY", "SELL" or None
    label: str                         # human label for the UI
    price: float
    entry: Optional[float] = None
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None
    sl_distance: Optional[float] = None
    tp_distance: Optional[float] = None
    rr: Optional[float] = None
    rsi: Optional[float] = None
    atr: Optional[float] = None
    bb_upper: Optional[float] = None
    bb_lower: Optional[float] = None
    htf_trends: Dict[str, str] = field(default_factory=dict)
    candle_time_utc: Optional[str] = None
    stale: bool = False
    reasons: List[str] = field(default_factory=list)
    grade: Optional[str] = None                     # "A", "B" or "C" for BUY/SELL signals
    score: int = 0                                  # how many quality checks passed (0-5)
    checks: Dict[str, bool] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


# --------------------------------------------------------------------------- #
# Signal quality grade (A / B / C)
# --------------------------------------------------------------------------- #
LONDON_TZ = ZoneInfo("Europe/London")
RSI_DEEP_BUY = 30.0
RSI_DEEP_SELL = 70.0
CHECK_LABELS = {
    "trend_agrees": "Bigger trends (4h & 1d) point the same way",
    "rsi_extreme": "RSI is extreme (under 30 / over 70)",
    "rejection": "Candle closed back inside the band (rejection)",
    "rsi_turning": "RSI has started turning back",
    "active_hours": "London or New York session is open",
}


def is_london_or_ny(t_utc: datetime) -> bool:
    """London 08:00-17:00 or New York 08:00-17:00 local time, weekdays."""
    for tz in (LONDON_TZ, NY_TZ):
        local = t_utc.astimezone(tz)
        if local.weekday() < 5 and 8 <= local.hour < 17:
            return True
    return False


def grade_from_score(score: int) -> str:
    return "A" if score >= 4 else ("B" if score == 3 else "C")


def quality_checks(direction: str, last: pd.Series, prev: pd.Series,
                   htf_trends: Dict[str, str], when_utc: datetime) -> Dict[str, bool]:
    buy = direction == "BUY"
    want = "BULLISH" if buy else "BEARISH"
    return {
        "trend_agrees": bool(htf_trends) and all(v == want for v in htf_trends.values()),
        "rsi_extreme": bool(last["RSI"] < RSI_DEEP_BUY) if buy else bool(last["RSI"] > RSI_DEEP_SELL),
        "rejection": bool(last["Close"] > last["BB_LOWER"]) if buy else bool(last["Close"] < last["BB_UPPER"]),
        "rsi_turning": bool(last["RSI"] > prev["RSI"]) if buy else bool(last["RSI"] < prev["RSI"]),
        "active_hours": is_london_or_ny(when_utc),
    }


def higher_timeframes_for(timeframe: str) -> List[str]:
    """Higher-timeframe filter per the spec: 4h and/or 1d above the current TF."""
    htf = [t for t in ("4h", "1d") if TF_RANK[t] > TF_RANK[timeframe]]
    return htf or ["1d"]


def order_levels(direction: str, entry: float, atr: float, digits: int,
                 rr: float = MIN_RR) -> Tuple[float, float, float, float]:
    """Entry, SL at 1.5 x ATR, TP at >= 1:2 reward:risk. Returns (sl, tp, sl_d, tp_d)."""
    rr = max(rr, MIN_RR)
    sl_d = SL_ATR_MULT * atr
    tp_d = sl_d * rr
    if direction == "BUY":
        sl, tp = entry - sl_d, entry + tp_d
    else:
        sl, tp = entry + sl_d, entry - tp_d
    return round(sl, digits), round(tp, digits), round(sl_d, digits), round(tp_d, digits)


def detect_signal(symbol: str, timeframe: str, frames: Dict[str, pd.DataFrame],
                  rr: float = MIN_RR, now_utc: Optional[datetime] = None) -> Signal:
    """Apply the HIGH-PROBABILITY BUY / SELL zone rules on the latest candle.

    `frames` maps timeframe -> DataFrame that already has indicators.
    """
    spec = SYMBOLS[symbol]
    digits = spec["digits"]
    df = frames[timeframe]
    last = df.iloc[-1]
    price = float(last["Close"])
    htfs = higher_timeframes_for(timeframe)
    htf_trends = {t: trend_of(frames[t].iloc[-1]) for t in htfs if t in frames}

    sig = Signal(
        symbol=symbol, timeframe=timeframe, direction=None, label="NO SIGNAL",
        price=round(price, digits),
        rsi=None if pd.isna(last["RSI"]) else round(float(last["RSI"]), 2),
        atr=None if pd.isna(last["ATR"]) else round(float(last["ATR"]), digits + 1),
        bb_upper=None if pd.isna(last["BB_UPPER"]) else round(float(last["BB_UPPER"]), digits),
        bb_lower=None if pd.isna(last["BB_LOWER"]) else round(float(last["BB_LOWER"]), digits),
        htf_trends=htf_trends,
        candle_time_utc=df.index[-1].strftime("%Y-%m-%d %H:%M UTC"),
        stale=candle_is_stale(df, timeframe, now_utc),
    )

    if sig.rsi is None or sig.atr is None or sig.bb_lower is None or len(htf_trends) < len(htfs):
        sig.label = "WARMING UP"
        sig.reasons.append("Not enough candles yet for RSI/ATR/Bollinger/HTF trend.")
        return sig

    atr = float(last["ATR"])
    tol = BAND_TOLERANCE_ATR * atr
    near_lower = float(last["Low"]) <= float(last["BB_LOWER"]) + tol
    near_upper = float(last["High"]) >= float(last["BB_UPPER"]) - tol
    htf_ok_buy = all(v in ("BULLISH", "NEUTRAL") for v in htf_trends.values())
    htf_ok_sell = all(v in ("BEARISH", "NEUTRAL") for v in htf_trends.values())
    htf_txt = ", ".join(f"{k} {v}" for k, v in htf_trends.items())

    if htf_ok_buy and near_lower and sig.rsi < RSI_BUY_MAX:
        sig.direction, sig.label = "BUY", "HIGH-PROBABILITY BUY ZONE"
        sig.reasons += [f"HTF filter OK ({htf_txt})",
                        f"Price at/near lower Bollinger Band ({sig.bb_lower})",
                        f"RSI {sig.rsi} < {RSI_BUY_MAX:g}"]
    elif htf_ok_sell and near_upper and sig.rsi > RSI_SELL_MIN:
        sig.direction, sig.label = "SELL", "HIGH-PROBABILITY SELL / SHORT ZONE"
        sig.reasons += [f"HTF filter OK ({htf_txt})",
                        f"Price at/near upper Bollinger Band ({sig.bb_upper})",
                        f"RSI {sig.rsi} > {RSI_SELL_MIN:g}"]
    else:
        sig.reasons.append(f"HTF: {htf_txt}")
        sig.reasons.append(f"RSI {sig.rsi} (needs < {RSI_BUY_MAX:g} at lower band "
                           f"or > {RSI_SELL_MIN:g} at upper band)")
        sig.reasons.append(f"Near lower band: {near_lower} | Near upper band: {near_upper}")
        return sig

    entry = round(price, digits)
    sl, tp, sl_d, tp_d = order_levels(sig.direction, entry, atr, digits, rr)
    sig.entry, sig.stop_loss, sig.take_profit = entry, sl, tp
    sig.sl_distance, sig.tp_distance = sl_d, tp_d
    sig.rr = round(tp_d / sl_d, 2) if sl_d else None
    prev = df.iloc[-2] if len(df) > 1 else last
    sig.checks = quality_checks(sig.direction, last, prev, htf_trends,
                                now_utc or datetime.now(timezone.utc))
    sig.score = sum(sig.checks.values())
    sig.grade = grade_from_score(sig.score)
    if sig.stale:
        sig.reasons.append("Latest candle is old (market closed or feed delayed): do not act on it.")
    return sig


# --------------------------------------------------------------------------- #
# Scanning helpers
# --------------------------------------------------------------------------- #
def load_frames(symbol: str, timeframes: List[str]) -> Tuple[Dict[str, pd.DataFrame], Dict[str, str]]:
    """Download + add indicators for several timeframes. Returns (frames, errors)."""
    frames: Dict[str, pd.DataFrame] = {}
    errors: Dict[str, str] = {}
    cache: Dict[Tuple[str, str], pd.DataFrame] = {}
    for tf in timeframes:
        try:
            frames[tf] = add_indicators(fetch_ohlcv(symbol, tf, _cache=cache))
        except MarketDataError as e:
            errors[tf] = str(e)
        except Exception as e:  # noqa: BLE001
            errors[tf] = f"Unexpected data error: {e}"
    return frames, errors


def confluence_row(symbol: str, frames: Dict[str, pd.DataFrame],
                   errors: Dict[str, str]) -> Dict[str, str]:
    row = {"Symbol": symbol}
    for tf in TIMEFRAMES:
        if tf in frames:
            row[tf] = trend_of(frames[tf].iloc[-1])
        else:
            row[tf] = "NO DATA"
    vals = [row[tf] for tf in TIMEFRAMES]
    if all(v == "BULLISH" for v in vals):
        row["Confluence"] = "FULL BULL"
    elif all(v == "BEARISH" for v in vals):
        row["Confluence"] = "FULL BEAR"
    else:
        b, s = vals.count("BULLISH"), vals.count("BEARISH")
        row["Confluence"] = f"{b} bull / {s} bear"
    return row


def scan_symbol(symbol: str, signal_timeframes: List[str], rr: float = MIN_RR,
                now_utc: Optional[datetime] = None) -> dict:
    """Full scan of one symbol: frames, confluence and signals on chosen TFs."""
    needed = sorted(set(signal_timeframes) | {"4h", "1d"}, key=TF_RANK.get)
    frames, errors = load_frames(symbol, needed)
    signals = {}
    for tf in signal_timeframes:
        htfs = higher_timeframes_for(tf)
        if tf in frames and all(h in frames for h in htfs):
            signals[tf] = detect_signal(symbol, tf, frames, rr=rr, now_utc=now_utc)
    return {"symbol": symbol, "frames": frames, "errors": errors, "signals": signals}


# --------------------------------------------------------------------------- #
# Position sizing (pure math, no broker access)
# --------------------------------------------------------------------------- #
def usd_value_per_price_unit(symbol: str, lots: float, price: float,
                             contract_size: Optional[float] = None) -> float:
    """USD P/L for a 1.0 move in price at `lots` lots."""
    spec = SYMBOLS[symbol]
    cs = contract_size if contract_size else spec["contract_size"]
    if spec["quote"] == "USD":
        return lots * cs
    if spec["quote"] == "JPY":          # USDJPY: P/L is in JPY, convert at price
        return lots * cs / price
    raise ValueError("Unsupported quote currency")


def calc_lot_size(symbol: str, balance_usd: float, risk_pct: float,
                  sl_distance_price: float, price: float, rr: float = MIN_RR,
                  contract_size: Optional[float] = None) -> dict:
    """Risk-based lot size, rounded DOWN to 0.01 lots."""
    risk_usd = balance_usd * risk_pct / 100.0
    per_lot = usd_value_per_price_unit(symbol, 1.0, price, contract_size)
    loss_per_lot = per_lot * sl_distance_price
    result = {
        "risk_usd": risk_usd, "loss_per_lot_usd": loss_per_lot, "raw_lots": 0.0,
        "lots": 0.0, "actual_risk_usd": 0.0, "tp_gain_usd": 0.0,
        "min_lot_risk_usd": loss_per_lot * 0.01, "too_small": False,
        "pip_value_per_lot_usd": per_lot * SYMBOLS[symbol]["pip_size"],
    }
    if sl_distance_price <= 0 or loss_per_lot <= 0 or balance_usd <= 0:
        return result
    raw = risk_usd / loss_per_lot
    lots = math.floor(raw * 100 + 1e-9) / 100.0
    result["raw_lots"] = raw
    if lots < 0.01:
        result["too_small"] = True
        result["lots"] = 0.0
        return result
    result["lots"] = lots
    result["actual_risk_usd"] = lots * loss_per_lot
    result["tp_gain_usd"] = lots * loss_per_lot * max(rr, MIN_RR)
    return result


def mt5_levels_from_price(direction: str, mt5_price: float, sl_distance: float,
                          tp_distance: float, digits: int) -> Tuple[float, float]:
    """Re-anchor SL/TP to the price your MT5 actually shows (same distances)."""
    if direction == "BUY":
        return round(mt5_price - sl_distance, digits), round(mt5_price + tp_distance, digits)
    return round(mt5_price + sl_distance, digits), round(mt5_price - tp_distance, digits)


def pips_to_price(symbol: str, pips: float) -> float:
    return pips * SYMBOLS[symbol]["pip_size"]


def price_to_pips(symbol: str, distance: float) -> float:
    return distance / SYMBOLS[symbol]["pip_size"]
