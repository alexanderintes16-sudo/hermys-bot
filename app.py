"""
app.py - 24/7 MT5 Market Monitor & Buy/Sell Spot Terminal (Streamlit)
=======================================================================
Dark-mode, read-only, non-custodial dashboard for Forex, Gold (XAUUSD) and
Crypto CFD traders on MetaTrader 5.

* Never asks for broker logins, MT5 passwords or deposit keys.
* Never places orders. You type the numbers into MT5 yourself.
* Uses only real public data (Yahoo Finance, open.er-api.com, RSS, alternative.me).

Run locally:   streamlit run app.py
EDUCATIONAL USE ONLY. NOT FINANCIAL ADVICE.
"""

from __future__ import annotations

import html
import io
import os
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st

import backtest_engine as bt
import guide
import tracker as tk
import market_engine as me
import sentiment_engine as se

# --------------------------------------------------------------------------- #
# Page setup & styling
# --------------------------------------------------------------------------- #
st.set_page_config(
    page_title="MT5 Market Monitor & Spot Terminal",
    page_icon="📡",
    layout="wide",
    initial_sidebar_state="auto",
)

CSS = """
<style>
:root { --bg:#0b0f17; --panel:#111827; --line:#1f2937; --txt:#e5e7eb; --mut:#9ca3af;
        --bull:#00e676; --bear:#ff5252; --warn:#ffb300; --info:#40c4ff; }
.stApp { background: var(--bg); }
html, body, [class*="css"] { font-family: 'JetBrains Mono','Fira Code',Consolas,monospace; }
.disclaimer { background:#2a1606; border:1px solid #b45309; color:#fcd34d; padding:10px 14px;
              border-radius:8px; font-size:0.85rem; margin-bottom:10px; }
.statusbar { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:10px; margin:6px 0 14px; }
@media (max-width: 900px) { .statusbar { grid-template-columns:repeat(2,minmax(0,1fr)); } }
.card { background:var(--panel); border:1px solid var(--line); border-radius:10px; padding:10px 12px; }
.card .k { color:var(--mut); font-size:0.72rem; text-transform:uppercase; letter-spacing:.06em; }
.card .v { color:var(--txt); font-size:1.02rem; font-weight:700; margin-top:2px; }
.card .s { color:var(--mut); font-size:0.72rem; margin-top:2px; }
.ok{color:var(--bull)!important} .bad{color:var(--bear)!important}
.warn{color:var(--warn)!important} .info{color:var(--info)!important}
.sigbox { border-radius:10px; padding:12px 16px; font-weight:800; font-size:1.1rem; margin-bottom:10px; }
.sig-buy { background:#052e1a; border:1px solid var(--bull); color:var(--bull); }
.sig-sell{ background:#3a0b0b; border:1px solid var(--bear); color:var(--bear); }
.sig-none{ background:var(--panel); border:1px solid var(--line); color:var(--mut); }
.ticket { background:#0d1520; border:1px dashed #2dd4bf; border-radius:10px; padding:12px 14px; }
.ticket table { width:100%; border-collapse:collapse; }
.ticket td { padding:4px 2px; border-bottom:1px solid #16202c; font-size:0.95rem; }
.ticket td.k { color:var(--mut); width:48%; }
.ticket td.v { color:#f9fafb; font-weight:700; text-align:right; }
.news a { color:#93c5fd; text-decoration:none; }
.news .meta { color:var(--mut); font-size:0.75rem; }
</style>
"""
st.markdown(CSS, unsafe_allow_html=True)

TREND_COLORS = {"BULLISH": "#00e676", "BEARISH": "#ff5252", "NEUTRAL": "#9ca3af",
                "NO DATA": "#6b7280"}
APP_DIR = Path(__file__).resolve().parent
JOURNAL_PATH = APP_DIR / "journal.csv"
JOURNAL_COLUMNS = ["Logged (Manila)", "Symbol", "TF", "Direction", "Entry", "Stop Loss",
                   "Take Profit", "Lots", "Status", "Exit Price", "P/L USD", "Notes"]
JOURNAL_STATUSES = ["OPEN", "WIN", "LOSS", "BREAKEVEN", "SKIPPED"]


def get_secret(name: str) -> str | None:
    """Env var first, then Streamlit secrets. Never errors if none exist."""
    val = os.environ.get(name)
    if val:
        return val.strip()
    try:
        val = st.secrets.get(name)  # type: ignore[attr-defined]
        return str(val).strip() if val else None
    except Exception:  # noqa: BLE001 - no secrets.toml present
        return None


def fmt(v, digits: int) -> str:
    return "-" if v is None else f"{v:,.{digits}f}"


# --------------------------------------------------------------------------- #
# Cached data loaders
# --------------------------------------------------------------------------- #
@st.cache_data(ttl=120, show_spinner=False)
def load_symbol_frames(symbol: str):
    """All 4 timeframes for a symbol (3 Yahoo downloads: 15m, 1h, 1d)."""
    frames, errors = me.load_frames(symbol, me.TIMEFRAMES)
    return frames, errors, datetime.now(timezone.utc)


@st.cache_data(ttl=600, show_spinner=False)
def load_usd_php():
    """Live USD/PHP from open.er-api.com, falling back to Yahoo PHP=X."""
    try:
        r = requests.get("https://open.er-api.com/v6/latest/USD", timeout=10)
        r.raise_for_status()
        data = r.json()
        if data.get("result") == "success" and "PHP" in data.get("rates", {}):
            return {"rate": float(data["rates"]["PHP"]), "source": "open.er-api.com",
                    "updated": data.get("time_last_update_utc", "")}
    except Exception:  # noqa: BLE001
        pass
    try:
        df = me._normalise(me._download("PHP=X", "5d", "1h", retries=2))
        return {"rate": float(df["Close"].iloc[-1]), "source": "Yahoo PHP=X",
                "updated": df.index[-1].strftime("%Y-%m-%d %H:%M UTC")}
    except Exception as e:  # noqa: BLE001
        return {"rate": None, "source": "unavailable", "updated": str(e)[:120]}


@st.cache_data(ttl=600, show_spinner=False)
def load_news():
    return se.fetch_headlines(limit=5)


@st.cache_data(ttl=1800, show_spinner=False)
def load_calendar():
    return se.fetch_calendar()


def bot_data_url() -> str:
    explicit = get_secret("BOT_DATA_URL")
    if explicit:
        return explicit
    repo = get_secret("GITHUB_REPO") or "alexanderintes16-sudo/hermys-bot"
    return f"https://raw.githubusercontent.com/{repo}/bot-data/tracker.json"


@st.cache_data(ttl=300, show_spinner=False)
def load_bot_tracker(url: str):
    try:
        r = requests.get(url, timeout=10)
        if r.status_code == 404:
            return {"ok": False, "error": "no results yet: the bot creates this after its first alert"}
        r.raise_for_status()
        data = r.json()
        if not isinstance(data, dict) or "closed" not in data:
            return {"ok": False, "error": "results file has an unexpected format"}
        return {"ok": True, "data": data}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"could not load bot results ({type(e).__name__})"}


@st.cache_data(ttl=600, show_spinner=False)
def load_fng():
    return se.fetch_fear_greed()


@st.cache_data(ttl=1800, show_spinner=False)
def load_ai_brief(titles: tuple, _headlines: list, _fng: dict, key_present: bool):
    # cache key = headline titles; underscore args are not hashed
    return se.ai_market_brief(_headlines, _fng, api_key=get_secret("GEMINI_API_KEY"))


# --------------------------------------------------------------------------- #
# Session state defaults
# --------------------------------------------------------------------------- #
DEFAULTS = {"balance_usd": 1000.0, "risk_pct": 1.0, "rr": 2.0,
            "php_override_on": False, "php_override": 58.0, "journal_ver": 0}
for k, v in DEFAULTS.items():
    st.session_state.setdefault(k, v)


def _empty_journal() -> pd.DataFrame:
    return pd.DataFrame(columns=JOURNAL_COLUMNS)


def _coerce_journal(df: pd.DataFrame) -> pd.DataFrame:
    for c in JOURNAL_COLUMNS:
        if c not in df.columns:
            df[c] = None
    df = df[JOURNAL_COLUMNS].copy()
    for c in ["Entry", "Stop Loss", "Take Profit", "Lots", "Exit Price", "P/L USD"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    for c in ["Logged (Manila)", "Symbol", "TF", "Direction", "Status", "Notes"]:
        df[c] = df[c].astype("object").where(df[c].notna(), None)
    df["Status"] = df["Status"].fillna("OPEN")
    return df.reset_index(drop=True)


if "journal_base" not in st.session_state:
    base = _empty_journal()
    if JOURNAL_PATH.exists():
        try:
            base = pd.read_csv(JOURNAL_PATH)
        except Exception:  # noqa: BLE001
            base = _empty_journal()
    st.session_state.journal_base = _coerce_journal(base)
    st.session_state.journal_current = st.session_state.journal_base.copy()


def save_journal(df: pd.DataFrame) -> None:
    try:
        df.to_csv(JOURNAL_PATH, index=False)
    except Exception:  # noqa: BLE001 - read-only FS is fine, user can download
        pass


def add_journal_row(row: dict) -> None:
    cur = st.session_state.journal_current
    new = _coerce_journal(pd.concat([cur, pd.DataFrame([row])], ignore_index=True))
    st.session_state.journal_base = new
    st.session_state.journal_current = new
    st.session_state.journal_ver += 1     # resets the editor onto the new base
    save_journal(new)


def usd_php_rate() -> tuple[float | None, str]:
    if st.session_state.php_override_on and st.session_state.php_override > 0:
        return float(st.session_state.php_override), "manual override"
    fx = load_usd_php()
    return fx["rate"], fx["source"]


def php(usd: float | None, rate: float | None) -> str:
    if usd is None or rate is None:
        return "₱ -"
    return f"₱{usd * rate:,.2f}"


# --------------------------------------------------------------------------- #
# Sidebar
# --------------------------------------------------------------------------- #
with st.sidebar:
    st.markdown("### 📡 MT5 Spot Terminal")
    st.caption("New here? Open the **📘 Start Here** tab first.")
    symbol = st.selectbox("Instrument", list(me.SYMBOLS.keys()), index=0,
                          format_func=lambda s: f"{s}  ·  {me.SYMBOLS[s]['name']}")
    timeframe = st.radio("Signal timeframe", me.TIMEFRAMES, index=1, horizontal=True,
                         help="How long each chart candle lasts. 1h is a good start: fewer false signals than 15m, more chances than 4h/1d.")
    st.number_input("Reward : Risk (min 2.0)", min_value=2.0, max_value=10.0, step=0.5,
                    key="rr", help="How much you aim to win for every $1 you risk. 2 = aim for $2 per $1. Never below 1:2.")
    scan_all = st.toggle("Scan all 5 symbols", value=True,
                         help="Builds the full confluence matrix. Uses more Yahoo requests.")
    st.divider()
    st.markdown("**USD/PHP**")
    st.toggle("Manual USD/PHP override", key="php_override_on")
    st.number_input("Override rate (PHP per USD)", min_value=1.0, max_value=500.0,
                    step=0.05, key="php_override", disabled=not st.session_state.php_override_on)
    st.divider()
    auto = st.toggle("Auto-refresh terminal", value=True)
    every = st.select_slider("Refresh every", options=[60, 120, 300, 600], value=120,
                             format_func=lambda s: f"{s // 60} min", disabled=not auto)
    if st.button("🔄 Refresh data now", width="stretch"):
        st.cache_data.clear()
        st.rerun()
    st.divider()
    has_ai = bool(get_secret("GEMINI_API_KEY"))
    st.caption(("🧠 Gemini AI brief: **ON**" if has_ai else
                "🧠 Gemini AI brief: off (add `GEMINI_API_KEY` in Secrets)"))
    st.caption("🔒 Read-only. No broker login, password or key is ever requested. "
               "No orders are placed.")

# --------------------------------------------------------------------------- #
# Header + disclaimer
# --------------------------------------------------------------------------- #
st.markdown("## 📡 24/7 MT5 Market Monitor & Buy/Sell Spot Terminal")
st.markdown(
    '<div class="disclaimer">⚠️ <b>EDUCATIONAL TOOL – NOT FINANCIAL ADVICE.</b> Signals are '
    'mechanical indicator rules on free, possibly delayed Yahoo Finance data and can be wrong. '
    'CFDs and crypto are leveraged, high-risk products; you can lose more than you expect. '
    'Prices differ from your broker\'s MT5 feed (Gold uses the GC=F futures proxy). This app is '
    '100% read-only and non-custodial: it never asks for MT5 passwords, broker logins or deposit '
    'keys, and never places trades. Practise on your <b>demo account</b> first.</div>',
    unsafe_allow_html=True,
)


# --------------------------------------------------------------------------- #
# Chart
# --------------------------------------------------------------------------- #
def build_chart(df: pd.DataFrame, sig: me.Signal | None, symbol: str, tf: str,
                bars: int = 160) -> go.Figure:
    d = df.tail(bars).copy()
    digits = me.SYMBOLS[symbol]["digits"]
    # Plot against bar number so weekend gaps disappear; label ticks in Manila time.
    x = list(range(len(d)))
    t_manila = d.index.tz_convert(se.MANILA_TZ)
    labels = [t.strftime("%d %b %H:%M" if tf != "1d" else "%d %b %Y") for t in t_manila]

    fig = go.Figure()
    fig.add_trace(go.Candlestick(
        x=x, open=d["Open"], high=d["High"], low=d["Low"], close=d["Close"],
        name="Price", text=labels, hoverinfo="text+y",
        increasing_line_color="#26a69a", decreasing_line_color="#ef5350",
        increasing_fillcolor="#26a69a", decreasing_fillcolor="#ef5350",
    ))
    fig.add_trace(go.Scatter(x=x, y=d["BB_UPPER"], name="BB Upper", mode="lines",
                             line=dict(color="rgba(144,202,249,0.6)", width=1)))
    fig.add_trace(go.Scatter(x=x, y=d["BB_LOWER"], name="BB Lower", mode="lines",
                             line=dict(color="rgba(144,202,249,0.6)", width=1),
                             fill="tonexty", fillcolor="rgba(144,202,249,0.06)"))
    fig.add_trace(go.Scatter(x=x, y=d["BB_MID"], name="BB Mid", mode="lines",
                             line=dict(color="rgba(144,202,249,0.35)", width=1, dash="dot")))
    fig.add_trace(go.Scatter(x=x, y=d["EMA50"], name="EMA 50", mode="lines",
                             line=dict(color="#ffb300", width=1.6)))
    fig.add_trace(go.Scatter(x=x, y=d["EMA200"], name="EMA 200", mode="lines",
                             line=dict(color="#ab47bc", width=1.8)))

    x_end = len(d) - 1 + 12   # room on the right for the order zones
    if sig is not None and sig.direction:
        x0 = len(d) - 1
        fig.add_shape(type="rect", x0=x0, x1=x_end, y0=sig.entry, y1=sig.take_profit,
                      fillcolor="rgba(0,230,118,0.18)", line=dict(width=0), layer="below")
        fig.add_shape(type="rect", x0=x0, x1=x_end, y0=sig.entry, y1=sig.stop_loss,
                      fillcolor="rgba(255,82,82,0.20)", line=dict(width=0), layer="below")
        for y, name, col in [(sig.entry, "ENTRY", "#40c4ff"),
                             (sig.stop_loss, "SL", "#ff5252"),
                             (sig.take_profit, "TP", "#00e676")]:
            fig.add_shape(type="line", x0=x0 - 25, x1=x_end, y0=y, y1=y,
                          line=dict(color=col, width=1.4, dash="dash"))
            fig.add_annotation(x=x_end, y=y, text=f"{name} {y:.{digits}f}", showarrow=False,
                               xanchor="right", yanchor="bottom",
                               font=dict(color=col, size=11))

    step = max(1, len(d) // 8)
    fig.update_layout(
        template="plotly_dark", height=560, margin=dict(l=10, r=10, t=40, b=10),
        paper_bgcolor="#0b0f17", plot_bgcolor="#0b0f17",
        title=dict(text=f"{symbol} · {tf} · Manila time (UTC+8)", font=dict(size=14)),
        xaxis=dict(tickmode="array", tickvals=x[::step], ticktext=labels[::step],
                   rangeslider=dict(visible=False), range=[-1, x_end + 1],
                   showgrid=True, gridcolor="#1f2937"),
        yaxis=dict(side="right", gridcolor="#1f2937", tickformat=f".{digits}f"),
        legend=dict(orientation="h", y=1.02, x=0, font=dict(size=10)),
        hovermode="x unified",
    )
    return fig


def style_trends(df: pd.DataFrame):
    def color(v):
        c = TREND_COLORS.get(v)
        return f"color:{c}; font-weight:700" if c else ""
    return df.style.map(color)


def scanner_status(sig: me.Signal | None, errors: dict, symbol: str) -> tuple[str, str, str]:
    if errors and not sig:
        msg = next(iter(errors.values()))
        if "rate limit" in msg.lower():
            return "RATE LIMITED", "warn", "Yahoo throttled; auto-retrying"
        return "DATA ERROR", "bad", msg[:60]
    if not me.is_symbol_market_open(symbol):
        return "MARKET CLOSED", "warn", "Weekend: showing last close"
    if sig and sig.stale:
        return "STALE DATA", "warn", "Feed delayed / no new candles"
    return "LIVE · SCANNING", "ok", f"Last candle {sig.candle_time_utc if sig else '-'}"


# --------------------------------------------------------------------------- #
# Terminal (auto-refreshing fragment)
# --------------------------------------------------------------------------- #
def render_terminal():
    now = datetime.now(timezone.utc)
    sess = se.get_session_status(now)
    rate, rate_src = usd_php_rate()

    with st.spinner(f"Fetching live {symbol} data from Yahoo Finance..."):
        frames, errors, fetched_at = load_symbol_frames(symbol)

    sig = None
    htfs = me.higher_timeframes_for(timeframe)
    if timeframe in frames and all(h in frames for h in htfs):
        sig = me.detect_signal(symbol, timeframe, frames, rr=st.session_state.rr, now_utc=now)

    # AI risk flag (cached; never blocks if no key)
    news = load_news()
    fng = load_fng()
    titles = tuple(h["title"] for h in news["headlines"])
    ai = load_ai_brief(titles, news["headlines"], fng, bool(get_secret("GEMINI_API_KEY")))
    flag = ai["risk_flag"]
    flag_cls = {"NORMAL": "ok", "TREND SHIFT": "info"}.get(flag, "warn")
    if flag.startswith("NOT EVALUATED"):
        flag_cls = ""

    s_txt, s_cls, s_sub = scanner_status(sig, errors, symbol)
    sess_cls = {"warning": "bad", "closed": "warn", "hot": "ok", "normal": "info"}.get(sess["level"], "")
    st.markdown(
        f"""<div class="statusbar">
          <div class="card"><div class="k">Scanner status</div>
            <div class="v {s_cls}">{s_txt}</div><div class="s">{html.escape(s_sub)}</div></div>
          <div class="card"><div class="k">Manila session · {sess['manila_dt']:%I:%M %p}</div>
            <div class="v {sess_cls}">{sess['headline']}</div><div class="s">{html.escape(sess['note'][:90])}</div></div>
          <div class="card"><div class="k">AI news risk flag</div>
            <div class="v {flag_cls}">{flag}</div><div class="s">{html.escape('Gemini ' + ai.get('model','') if ai.get('ok') else (ai.get('error') or '')[:80])}</div></div>
          <div class="card"><div class="k">USD / PHP</div>
            <div class="v">{'₱' + format(rate, ',.3f') if rate else 'unavailable'}</div>
            <div class="s">{rate_src}</div></div>
        </div>""",
        unsafe_allow_html=True,
    )

    pause = se.news_pause_status(symbol, load_calendar(), now)
    if pause["paused"]:
        ev = pause["active"][0]
        st.error(f"📅 **Big news window:** {se.describe_event(ev, now)}. Prices can jump and spreads "
                 "widen, so the Telegram bot holds alerts for this market from 30 min before to 30 min "
                 "after. Better to wait.")
    elif pause["next"] is not None and (pause["next"]["time_utc"] - now).total_seconds() < 3 * 3600:
        st.warning(f"📅 Big news soon: {se.describe_event(pause['next'], now)}.")
    if sess["rollover_warning"]:
        st.error("🕓 Rollover window (04:30–06:30 Manila): MT5 spreads widen and swaps apply. "
                 "Signals during this window are unreliable.")
    if errors:
        for tf, msg in errors.items():
            st.warning(f"{symbol} {tf}: {msg}")
    if not frames:
        st.info("No market data right now. Yahoo Finance may be rate-limiting or the market "
                "is closed. Data refreshes automatically; no prices are invented.")
        return
    spec = me.SYMBOLS[symbol]
    digits = spec["digits"]
    if spec["proxy_note"]:
        st.caption("ℹ️ " + spec["proxy_note"])

    # Signal banner
    if sig is None:
        st.markdown('<div class="sigbox sig-none">Signal unavailable for this timeframe '
                    '(missing data).</div>', unsafe_allow_html=True)
    elif sig.direction and (sig.stale or not me.is_symbol_market_open(symbol, now)):
        st.markdown(f'<div class="sigbox sig-none">⏸ {sig.label} · {symbol} {timeframe} · '
                    f'market closed / last candle is old: informational only</div>',
                    unsafe_allow_html=True)
    elif sig.direction == "BUY":
        st.markdown(f'<div class="sigbox sig-buy">🟢 {sig.label} · {symbol} {timeframe} · '
                    f'Grade {sig.grade} ({sig.score}/5)</div>',
                    unsafe_allow_html=True)
    elif sig.direction == "SELL":
        st.markdown(f'<div class="sigbox sig-sell">🔴 {sig.label} · {symbol} {timeframe} · '
                    f'Grade {sig.grade} ({sig.score}/5)</div>',
                    unsafe_allow_html=True)
    else:
        st.markdown(f'<div class="sigbox sig-none">⚪ {sig.label} · {symbol} {timeframe} · '
                    f'waiting for a zone</div>', unsafe_allow_html=True)
    if sig is not None:
        if sig.direction and (sig.stale or not me.is_symbol_market_open(symbol, now)):
            plain = "The market is closed right now, so don't trade this. It's only shown for learning."
        elif sig.direction == "BUY":
            plain = ("**In plain words:** price dipped to an unusually low point while the bigger trend is "
                     "up or flat. If you take it, copy the ticket below into MT5 as a **Buy** on your demo account.")
        elif sig.direction == "SELL":
            plain = ("**In plain words:** price spiked to an unusually high point while the bigger trend is "
                     "down or flat. If you take it, copy the ticket below into MT5 as a **Sell** on your demo account.")
        else:
            plain = ("**In plain words:** nothing to do right now. The app keeps checking, and the bot will "
                     "message you on Telegram when a zone appears (1h by default).")
        st.markdown(plain)
        if sig.direction and sig.checks:
            with st.expander(f"Quality checks: {sig.score}/5 (grade {sig.grade})", expanded=False):
                st.markdown("\n".join(f"{'✅' if sig.checks.get(k) else '▫️'} {lbl}"
                                       for k, lbl in me.CHECK_LABELS.items()))
                st.caption("More checks is NOT a guarantee. In the 2-year backtest, grade A signals did "
                           "not win more often than the rest. The grade is shown so you can learn what "
                           "each signal looks like, not as a promise.")

    col_chart, col_ticket = st.columns([2.3, 1])
    with col_chart:
        if timeframe in frames:
            st.plotly_chart(build_chart(frames[timeframe], sig, symbol, timeframe),
                            width="stretch", config={"displaylogo": False})
        else:
            st.info(f"No {timeframe} data available.")

    with col_ticket:
        st.markdown("#### 🎫 MT5 Order Ticket")
        if sig and sig.direction:
            lot = me.calc_lot_size(symbol, st.session_state.balance_usd, st.session_state.risk_pct,
                                   sig.sl_distance, sig.entry, rr=st.session_state.rr)
            lots_txt = (f"{lot['lots']:.2f}" if not lot["too_small"]
                        else "0.01 exceeds risk – SKIP")
            st.markdown(
                f"""<div class="ticket"><table>
                <tr><td class="k">Symbol</td><td class="v">{symbol}</td></tr>
                <tr><td class="k">Direction</td><td class="v {'ok' if sig.direction=='BUY' else 'bad'}">{sig.direction} (Market)</td></tr>
                <tr><td class="k">Entry</td><td class="v">{fmt(sig.entry, digits)}</td></tr>
                <tr><td class="k">Stop Loss</td><td class="v bad">{fmt(sig.stop_loss, digits)}</td></tr>
                <tr><td class="k">Take Profit</td><td class="v ok">{fmt(sig.take_profit, digits)}</td></tr>
                <tr><td class="k">Recommended Lot Size</td><td class="v">{lots_txt}</td></tr>
                <tr><td class="k">SL distance</td><td class="v">{fmt(sig.sl_distance, digits)} ({me.price_to_pips(symbol, sig.sl_distance):,.1f} pips)</td></tr>
                <tr><td class="k">TP distance · R:R</td><td class="v">{fmt(sig.tp_distance, digits)} · 1:{sig.rr}</td></tr>
                <tr><td class="k">Risk at lot size</td><td class="v">${lot['actual_risk_usd']:,.2f} / {php(lot['actual_risk_usd'], rate)}</td></tr>
                <tr><td class="k">Potential TP gain</td><td class="v ok">${lot['tp_gain_usd']:,.2f} / {php(lot['tp_gain_usd'], rate)}</td></tr>
                </table></div>""",
                unsafe_allow_html=True,
            )
            ticket_txt = (
                f"Symbol:      {symbol}\nDirection:   {sig.direction}\n"
                f"Entry:       {fmt(sig.entry, digits)}\nStop Loss:   {fmt(sig.stop_loss, digits)}\n"
                f"Take Profit: {fmt(sig.take_profit, digits)}\n"
                f"Lot Size:    {lot['lots']:.2f}" + ("  (0.01 exceeds max risk!)" if lot["too_small"] else "")
            )
            st.caption("Tap the copy icon ↘ and paste into your notes / MT5:")
            st.code(ticket_txt, language="text")
            if lot["too_small"]:
                st.error(f"Even 0.01 lot risks ${lot['min_lot_risk_usd']:,.2f} "
                         f"({php(lot['min_lot_risk_usd'], rate)}), above your max risk of "
                         f"${lot['risk_usd']:,.2f}. Skip this trade or raise balance/risk.")
            if sig.stale:
                st.warning("Latest candle is old (market closed or delayed). Do not act on it.")
            st.markdown("**📲 Put it in MT5 (phone app)**")
            st.markdown(f"Quotes → **{symbol}** → Trade → *Market Execution* → Volume **{lot['lots']:.2f}** "
                        f"→ set Stop Loss and Take Profit → **{sig.direction} by Market**.")
            mt5_px = st.number_input(
                f"Your MT5 {'Ask' if sig.direction == 'BUY' else 'Bid'} price for {symbol}",
                min_value=0.0, value=float(sig.entry), step=me.SYMBOLS[symbol]["pip_size"],
                format=f"%.{digits}f", key=f"mt5px_{symbol}_{timeframe}_{sig.candle_time_utc}",
                help="Type the price you see in MT5. The app moves SL and TP to match it, "
                     "keeping the same distances. This matters most for Gold.")
            my_sl, my_tp = me.mt5_levels_from_price(sig.direction, mt5_px, sig.sl_distance,
                                                    sig.tp_distance, digits)
            st.code(f"Stop Loss:   {my_sl:.{digits}f}\nTake Profit: {my_tp:.{digits}f}", language="text")
            st.caption(f"SL is {fmt(sig.sl_distance, digits)} and TP is {fmt(sig.tp_distance, digits)} "
                       "away from your price.")
            if st.button("📓 Log this signal to journal", width="stretch"):
                add_journal_row({
                    "Logged (Manila)": sess["manila_dt"].strftime("%Y-%m-%d %H:%M"),
                    "Symbol": symbol, "TF": timeframe, "Direction": sig.direction,
                    "Entry": sig.entry, "Stop Loss": sig.stop_loss, "Take Profit": sig.take_profit,
                    "Lots": lot["lots"], "Status": "OPEN", "Exit Price": None, "P/L USD": None,
                    "Notes": f"Auto-logged · RSI {sig.rsi} · flag {flag}",
                })
                st.toast("Signal logged to journal ✅")
                st.rerun(scope="app")
        else:
            st.markdown('<div class="ticket">No active BUY/SELL zone on this timeframe. '
                        'Nothing to enter. The ticket fills in automatically when a zone '
                        'triggers.</div>', unsafe_allow_html=True)
        if sig:
            st.markdown("**Live readings**")
            st.markdown(
                f"- Price: `{fmt(sig.price, digits)}`\n"
                f"- RSI(14): `{sig.rsi}`  ·  ATR(14): `{sig.atr}`\n"
                f"- BB upper / lower: `{fmt(sig.bb_upper, digits)}` / `{fmt(sig.bb_lower, digits)}`\n"
                f"- HTF filter: " + ", ".join(f"`{k} {v}`" for k, v in sig.htf_trends.items())
            )
            with st.expander("Why this signal state?"):
                for r in sig.reasons:
                    st.write("• " + r)

    # Confluence
    st.markdown("#### 🧭 Multi-Timeframe Confluence")
    rows, sig_rows = [], []
    symbols_to_scan = list(me.SYMBOLS.keys()) if scan_all else [symbol]
    for s in symbols_to_scan:
        if s == symbol:
            f, e = frames, errors
        else:
            f, e, _ = load_symbol_frames(s)
        row = me.confluence_row(s, f, e)
        sg = None
        if timeframe in f and all(h in f for h in me.higher_timeframes_for(timeframe)):
            sg = me.detect_signal(s, timeframe, f, rr=st.session_state.rr, now_utc=now)
        row[f"Signal ({timeframe})"] = sg.label if sg else "NO DATA"
        row["Price"] = fmt(sg.price, me.SYMBOLS[s]["digits"]) if sg else "-"
        row["RSI"] = sg.rsi if sg else None
        row["Market"] = "OPEN" if me.is_symbol_market_open(s, now) else "CLOSED"
        rows.append(row)
    conf = pd.DataFrame(rows).set_index("Symbol")
    st.dataframe(style_trends(conf), width="stretch")
    st.caption(f"BULLISH = Price > EMA50 > EMA200 · BEARISH = Price < EMA50 < EMA200 · "
               f"otherwise NEUTRAL. 4h candles are built from 1h data. "
               f"Data fetched {fetched_at.astimezone(se.MANILA_TZ):%I:%M:%S %p} Manila.")


terminal_fragment = st.fragment(run_every=(f"{every}s" if auto else None))(render_terminal)

# --------------------------------------------------------------------------- #
# Tabs
# --------------------------------------------------------------------------- #
tab_guide, tab_term, tab_calc, tab_news, tab_bt, tab_journal = st.tabs(
    ["📘 Start Here", "📡 Terminal", "🧮 Lot Size Calculator", "📰 News · Sessions · AI", "🧪 Backtest",
     "📓 Signal & Trade Journal"])

with tab_guide:
    guide.render_guide()

with tab_term:
    terminal_fragment()

# ---------------------------- Lot size calculator --------------------------- #
with tab_calc:
    rate, rate_src = usd_php_rate()
    st.markdown("#### 🧮 MT5 Lot Size Calculator")
    st.caption(f"USD/PHP used: **{rate:,.3f}** ({rate_src})" if rate else
               "USD/PHP unavailable: turn on the manual override in the sidebar.")
    c1, c2, c3 = st.columns(3)
    with c1:
        calc_sym = st.selectbox("Instrument", list(me.SYMBOLS.keys()),
                                index=list(me.SYMBOLS).index(symbol), key="calc_sym")
        st.number_input("MT5 account balance (USD)", min_value=0.0, step=50.0,
                        key="balance_usd", format="%.2f")
        st.caption(f"≈ {php(st.session_state.balance_usd, rate)}")
    with c2:
        st.number_input("Risk per trade (%)", min_value=0.01, max_value=100.0, step=0.25,
                        key="risk_pct", format="%.2f",
                        help="How much of your account you accept losing if the Stop Loss is hit. "
                             "1% is a common safe choice for beginners.")
        unit = st.radio("Stop-loss distance unit", ["Pips", "Price distance"], horizontal=True,
                        key="sl_unit")
        spec = me.SYMBOLS[calc_sym]
        default_pips = {"XAUUSD": 50.0, "EURUSD": 20.0, "USDJPY": 20.0,
                        "GBPUSD": 25.0, "BTCUSD": 500.0}[calc_sym]
        if unit == "Pips":
            sl_pips = st.number_input(f"Stop-loss distance (pips, 1 pip = {spec['pip_size']})",
                                      min_value=0.0, value=default_pips, step=1.0,
                                      key=f"sl_pips_{calc_sym}")
            sl_dist = me.pips_to_price(calc_sym, sl_pips)
        else:
            sl_dist = st.number_input("Stop-loss distance (price units)", min_value=0.0,
                                      value=me.pips_to_price(calc_sym, default_pips),
                                      step=spec["pip_size"], format=f"%.{spec['digits']}f",
                                      key=f"sl_price_{calc_sym}")
    with c3:
        live_price = None
        try:
            f_calc, _, _ = load_symbol_frames(calc_sym)
            if "1h" in f_calc:
                live_price = float(f_calc["1h"]["Close"].iloc[-1])
        except Exception:  # noqa: BLE001
            live_price = None
        price_in = st.number_input(
            "Current price (live; edit if needed)", min_value=0.0,
            value=round(live_price, spec["digits"]) if live_price else 0.0,
            format=f"%.{spec['digits']}f", key=f"price_{calc_sym}",
            help="Needed for USDJPY pip value. Pre-filled from live Yahoo data.")
        cs = st.number_input("Contract size (1 lot)", min_value=0.0001,
                             value=float(spec["contract_size"]), key=f"cs_{calc_sym}",
                             help="Check MT5 → Market Watch → right-click symbol → Specification.")
        rr_calc = st.number_input("Reward : Risk", min_value=2.0, value=float(st.session_state.rr),
                                  step=0.5, key="rr_calc")

    if calc_sym == "USDJPY" and price_in <= 0:
        st.warning("Enter the current USDJPY price to compute JPY pip value.")
    else:
        res = me.calc_lot_size(calc_sym, st.session_state.balance_usd, st.session_state.risk_pct,
                               sl_dist, price_in or 1.0, rr=rr_calc, contract_size=cs)
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Max risk", f"${res['risk_usd']:,.2f}", php(res["risk_usd"], rate), delta_color="off")
        if res["too_small"]:
            m2.metric("Recommended lot", "—", "0.01 too big", delta_color="inverse")
        else:
            m2.metric("Recommended lot", f"{res['lots']:.2f}", f"raw {res['raw_lots']:.4f}",
                      delta_color="off")
        m3.metric("Actual risk @ lot", f"${res['actual_risk_usd']:,.2f}",
                  php(res["actual_risk_usd"], rate), delta_color="off")
        m4.metric(f"TP gain (1:{rr_calc:g})", f"${res['tp_gain_usd']:,.2f}",
                  php(res["tp_gain_usd"], rate), delta_color="off")
        if res["too_small"] and sl_dist > 0:
            st.error(f"⚠️ Even the minimum 0.01 lot would risk ${res['min_lot_risk_usd']:,.2f} "
                     f"({php(res['min_lot_risk_usd'], rate)}), which exceeds your max risk of "
                     f"${res['risk_usd']:,.2f}. Use a tighter stop, a larger balance, or skip the trade.")
        elif sl_dist <= 0:
            st.info("Enter a stop-loss distance above zero.")
        st.caption(
            f"Pip value per 1.00 lot ≈ ${res['pip_value_per_lot_usd']:,.2f} · "
            f"Loss per 1.00 lot at this SL ≈ ${res['loss_per_lot_usd']:,.2f} · "
            f"SL = {sl_dist:.{spec['digits']}f} price ({me.price_to_pips(calc_sym, sl_dist):,.1f} pips). "
            "Lots are rounded DOWN to 0.01. Margin, spread and commission are not included.")

# ---------------------------- News / sessions / AI -------------------------- #
with tab_news:
    sess = se.get_session_status()
    n1, n2 = st.columns([1.3, 1])
    with n1:
        st.markdown("#### 🕰️ Manila Trading Session Clock")
        st.markdown(f"**{sess['manila_time']}** (UTC+8)")
        lvl_fn = {"warning": st.error, "closed": st.warning, "hot": st.success}.get(sess["level"], st.info)
        lvl_fn(f"**{sess['headline']}** — {sess['note']}")
        sched = pd.DataFrame(
            [{"Session": k, "Today in Manila time": v,
              "Active now": "🟢" if k in sess["active_sessions"] else "—"}
             for k, v in sess["windows_manila"].items()]
            + [{"Session": "Rollover (spreads widen)", "Today in Manila time": "04:30 AM - 06:30 AM",
                "Active now": "🔴" if sess["rollover_warning"] else "—"}])
        st.dataframe(sched, hide_index=True, width="stretch")
    with n2:
        st.markdown("#### 😨 Crypto Fear & Greed")
        fng = load_fng()
        if fng.get("ok"):
            g = go.Figure(go.Indicator(
                mode="gauge+number", value=fng["value"],
                title={"text": fng["classification"], "font": {"size": 14}},
                gauge={"axis": {"range": [0, 100]}, "bar": {"color": "#e5e7eb"},
                       "steps": [{"range": [0, 25], "color": "#7f1d1d"},
                                 {"range": [25, 45], "color": "#b45309"},
                                 {"range": [45, 55], "color": "#4b5563"},
                                 {"range": [55, 75], "color": "#166534"},
                                 {"range": [75, 100], "color": "#14532d"}]}))
            g.update_layout(template="plotly_dark", height=230, margin=dict(l=20, r=20, t=40, b=10),
                            paper_bgcolor="#0b0f17")
            st.plotly_chart(g, width="stretch", config={"displaylogo": False})
            st.caption(f"alternative.me · updated {fng['updated_manila']} Manila")
        else:
            st.info(fng.get("error", "Fear & Greed unavailable."))

    st.markdown("#### 📅 Big news this week (high impact)")
    cal = load_calendar()
    if not cal["ok"]:
        st.info(cal.get("error", "Economic calendar unavailable.") + " The news pause is off until it loads.")
    else:
        now_c = datetime.now(timezone.utc)
        rel = sorted({c for v in se.SYMBOL_CURRENCIES.values() for c in v})
        evs = [e for e in se.high_impact_events(cal, rel)
               if e["time_utc"] >= now_c - se.NEWS_PAUSE_AFTER][:12]
        if not evs:
            st.success("No more high-impact news for USD, EUR, GBP or JPY this week.")
        else:
            st.dataframe(pd.DataFrame([{
                "When (Manila)": e["time_utc"].astimezone(se.MANILA_TZ).strftime("%a %d %b %I:%M %p"),
                "Currency": e["currency"], "Event": e["title"],
                "Forecast": e["forecast"], "Previous": e["previous"],
                "Status": ("⛔ NOW (alerts paused)" if e["time_utc"] - se.NEWS_PAUSE_BEFORE <= now_c
                           <= e["time_utc"] + se.NEWS_PAUSE_AFTER else "upcoming"),
            } for e in evs]), hide_index=True, width="stretch")
            st.caption("The Telegram bot holds alerts for affected markets from 30 min before to 30 min "
                       "after each of these. USD news affects every market here, including Gold and BTC.")

    st.markdown("#### 🧠 AI Market Brief")
    news = load_news()
    titles = tuple(h["title"] for h in news["headlines"])
    ai = load_ai_brief(titles, news["headlines"], load_fng(), bool(get_secret("GEMINI_API_KEY")))
    if ai.get("ok"):
        st.success(f"**Risk flag: {ai['risk_flag']}**\n\n{ai['brief']}")
        st.caption(f"Generated by Gemini ({ai.get('model')}). AI summaries can be wrong.")
    else:
        st.info(f"Risk flag: **{ai['risk_flag']}** · {ai.get('error') or ''}")

    st.markdown("#### 📰 Latest Market Headlines")
    if news["headlines"]:
        for h in news["headlines"]:
            st.markdown(
                f'<div class="news">▸ <a href="{html.escape(h["link"], quote=True)}" target="_blank">{html.escape(h["title"])}</a><br>'
                f'<span class="meta">{html.escape(h["source"])} · {h["published_manila"]} Manila</span></div>',
                unsafe_allow_html=True)
            if h["summary"]:
                st.caption(h["summary"])
    else:
        st.info("No headlines could be fetched right now (feeds may be blocking or down).")
    with st.expander("Feed status"):
        for src, stt in news["feed_status"].items():
            st.write(f"{'✅' if stt == 'ok' else '⚠️'} {src}: {stt}")

# ---------------------------- Journal -------------------------------------- #
with tab_journal:
    st.markdown("#### 🤖 Bot auto-tracker: how the Telegram alerts actually did")
    st.caption("The bot follows every alert it sends and records whether Take Profit or Stop Loss was "
               "hit first. Paper results on Yahoo prices: your MT5 fills may differ a little.")
    bt_res = load_bot_tracker(bot_data_url())
    if not bt_res["ok"]:
        st.info(f"Bot results: {bt_res['error']}.")
    else:
        book = bt_res["data"]
        s_ = tk.stats(book)
        q1, q2, q3, q4 = st.columns(4)
        q1.metric("Alerts finished", s_["closed"], f"{s_['open']} still open", delta_color="off")
        q2.metric("Wins / Losses", f"{s_['wins']} / {s_['losses']}",
                  f"{s_['expired']} expired" if s_["expired"] else None, delta_color="off")
        q3.metric("Win rate", f"{s_['win_rate']}%" if s_["win_rate"] is not None else "—",
                  "need > 33.3% at 1:2", delta_color="off")
        risk_usd_b = st.session_state.balance_usd * st.session_state.risk_pct / 100
        q4.metric("Total result", f"{s_['total_r']:+.2f} R", f"${s_['total_r'] * risk_usd_b:+,.2f} at your risk",
                  delta_color="normal" if s_["total_r"] >= 0 else "inverse")

        if s_.get("taken"):
            st.caption(f"**Trades you tapped ✅ I took it on:** {s_['taken']} finished · "
                       f"{s_['taken_wins']}W / {s_['taken_losses']}L · "
                       f"win rate {s_['taken_win_rate'] if s_['taken_win_rate'] is not None else '—'}% · "
                       f"{s_['taken_total_r']:+.2f} R")
        if s_.get("breakevens"):
            st.caption(f"🔒 {s_['breakevens']} alert(s) ended at breakeven (about $0) after the stop was moved.")

        def _rows(items, closed=False):
            out = []
            for t in items:
                row = {"Opened (Manila)": datetime.fromisoformat(t["opened_utc"]).astimezone(se.MANILA_TZ)
                       .strftime("%Y-%m-%d %H:%M"), "Symbol": t["symbol"], "TF": t["timeframe"],
                       "Direction": t["direction"], "Entry": t["entry"], "Stop Loss": t["stop_loss"],
                       "Take Profit": t["take_profit"], "Grade": t.get("grade", "—"),
                       "You": {"TOOK": "✅ took", "PLACED": "🤖 robot", "SKIPPED": "⏭ skipped"}.get(t.get("user_action"), "—")}
                if closed:
                    row.update({"Result": t["outcome"], "R": t["r"],
                                "Closed (Manila)": datetime.fromisoformat(t["closed_utc"])
                                .astimezone(se.MANILA_TZ).strftime("%Y-%m-%d %H:%M")})
                out.append(row)
            return pd.DataFrame(out)

        if book["open"]:
            st.markdown("**Being followed now**")
            st.dataframe(_rows(book["open"]), hide_index=True, width="stretch")
        if book["closed"]:
            with st.expander(f"Finished alerts ({len(book['closed'])})", expanded=False):
                st.dataframe(_rows(list(reversed(book["closed"])), closed=True), hide_index=True, width="stretch")
        if not book["open"] and not book["closed"]:
            st.info("No alerts tracked yet. Results appear here after the first Telegram alert.")
    st.divider()

    st.markdown("#### 📓 Signal & Demo Trade Journal (Vantage demo)")
    st.caption("Log signals, then update Status / Exit / P/L when the demo trade closes. "
               "On Streamlit Cloud the server disk is temporary: **download the CSV** after "
               "each session and re-upload it next time.")

    with st.expander("➕ Add a trade manually"):
        with st.form("manual_trade", clear_on_submit=True):
            a1, a2, a3, a4 = st.columns(4)
            j_sym = a1.selectbox("Symbol", list(me.SYMBOLS.keys()))
            j_tf = a2.selectbox("TF", me.TIMEFRAMES, index=1)
            j_dir = a3.selectbox("Direction", ["BUY", "SELL"])
            j_lots = a4.number_input("Lots", min_value=0.0, value=0.01, step=0.01, format="%.2f")
            b1, b2, b3 = st.columns(3)
            j_entry = b1.number_input("Entry", min_value=0.0, format="%.5f")
            j_sl = b2.number_input("Stop Loss", min_value=0.0, format="%.5f")
            j_tp = b3.number_input("Take Profit", min_value=0.0, format="%.5f")
            j_notes = st.text_input("Notes")
            if st.form_submit_button("Add to journal"):
                add_journal_row({
                    "Logged (Manila)": datetime.now(se.MANILA_TZ).strftime("%Y-%m-%d %H:%M"),
                    "Symbol": j_sym, "TF": j_tf, "Direction": j_dir, "Entry": j_entry,
                    "Stop Loss": j_sl, "Take Profit": j_tp, "Lots": j_lots, "Status": "OPEN",
                    "Exit Price": None, "P/L USD": None, "Notes": j_notes,
                })
                st.rerun()

    up = st.file_uploader("Restore journal from CSV", type=["csv"], key=f"up_{st.session_state.journal_ver}")
    if up is not None:
        try:
            restored = _coerce_journal(pd.read_csv(up))
            st.session_state.journal_base = restored
            st.session_state.journal_current = restored.copy()
            st.session_state.journal_ver += 1
            save_journal(restored)
            st.success(f"Restored {len(restored)} rows.")
            st.rerun()
        except Exception as e:  # noqa: BLE001
            st.error(f"Could not read CSV: {e}")

    edited = st.data_editor(
        st.session_state.journal_base,
        key=f"journal_editor_{st.session_state.journal_ver}",
        num_rows="dynamic", width="stretch", hide_index=True,
        column_config={
            "Status": st.column_config.SelectboxColumn("Status", options=JOURNAL_STATUSES),
            "Direction": st.column_config.SelectboxColumn("Direction", options=["BUY", "SELL"]),
            "Symbol": st.column_config.SelectboxColumn("Symbol", options=list(me.SYMBOLS)),
            "TF": st.column_config.SelectboxColumn("TF", options=me.TIMEFRAMES),
            "Lots": st.column_config.NumberColumn("Lots", format="%.2f", step=0.01),
            "P/L USD": st.column_config.NumberColumn("P/L USD", format="$%.2f"),
        },
    )
    edited = _coerce_journal(edited)
    if not edited.equals(st.session_state.journal_current):
        st.session_state.journal_current = edited
        save_journal(edited)

    j = st.session_state.journal_current
    wins = int((j["Status"] == "WIN").sum())
    losses = int((j["Status"] == "LOSS").sum())
    be = int((j["Status"] == "BREAKEVEN").sum())
    decided = wins + losses
    pnl = float(j["P/L USD"].fillna(0).sum()) if len(j) else 0.0
    rate, _ = usd_php_rate()
    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("Logged", len(j))
    k2.metric("Open", int((j["Status"] == "OPEN").sum()))
    k3.metric("Wins / Losses / BE", f"{wins} / {losses} / {be}")
    k4.metric("Win rate", f"{(wins / decided * 100):.1f}%" if decided else "—")
    k5.metric("Net P/L", f"${pnl:,.2f}", php(pnl, rate), delta_color="off")

    buf = io.StringIO()
    j.to_csv(buf, index=False)
    st.download_button("⬇️ Download journal CSV", buf.getvalue(),
                       file_name=f"mt5_journal_{datetime.now(se.MANILA_TZ):%Y%m%d_%H%M}.csv",
                       mime="text/csv", width="stretch")

# ---------------------------- Backtest ------------------------------------- #
@st.cache_data(ttl=3600, show_spinner=False)
def load_history(symbol: str, timeframe: str):
    tfs = sorted({timeframe, *me.higher_timeframes_for(timeframe)}, key=me.TF_RANK.get)
    return bt.load_history_frames(symbol, tfs)


def _fmt_stat(v, suffix="", digits=2):
    return "—" if v is None else f"{v:,.{digits}f}{suffix}"


with tab_bt:
    st.markdown("#### 🧪 Signal Backtester")
    st.caption("Replays the exact BUY/SELL zone rules on past Yahoo candles: entry at the signal "
               "candle's close, SL 1.5×ATR, TP at your R:R. No look-ahead; if a candle touches both "
               "SL and TP it counts as a loss. One trade at a time. **Past results do not predict "
               "future results**, and Yahoo prices differ from your MT5 feed.")
    b1, b2, b3, b4 = st.columns(4)
    bt_sym = b1.selectbox("Instrument", list(me.SYMBOLS), index=list(me.SYMBOLS).index(symbol), key="bt_sym")
    bt_tf = b2.selectbox("Timeframe", me.TIMEFRAMES, index=1, key="bt_tf")
    bt_rr = b3.number_input("Reward : Risk", min_value=2.0, max_value=10.0, step=0.5,
                            value=float(st.session_state.rr), key="bt_rr")
    bt_hold = b4.number_input("Max candles in a trade", min_value=5, max_value=500, step=1,
                              value=bt.DEFAULT_MAX_HOLD[bt_tf], key=f"bt_hold_{bt_tf}",
                              help="Trades still open after this many candles are closed at market.")
    c_sp, c_run, c_all = st.columns([1.2, 1, 1])
    bt_spread = c_sp.number_input(f"Spread cost (pips, 1 pip = {me.SYMBOLS[bt_sym]['pip_size']})",
                                  min_value=0.0, step=0.1, value=bt.DEFAULT_SPREAD_PIPS[bt_sym],
                                  key=f"bt_spread_{bt_sym}")
    f1, f2, f3, f4 = st.columns(4)
    bt_be = f1.checkbox("Move SL to breakeven at +1R", value=True, key="bt_be",
                        help="Same as the bot's 🔒 breakeven alert. Helped the most on 1h in testing.")
    bt_strict = f2.checkbox("Strict bigger trend", value=False, key="bt_strict",
                            help="Only trade when 4h and 1d both point the same way (not just 'flat').")
    bt_sess = f3.checkbox("London/NY hours only", value=False, key="bt_sess")
    bt_grade = f4.selectbox("Minimum grade", ["C (all)", "B", "A"], key="bt_grade")
    history_txt = {"15m": "last 60 days", "1h": "last 2 years", "4h": "last 2 years", "1d": "last 10 years"}
    c_run.write(""); c_all.write("")
    run_one = c_run.button(f"▶ Run {bt_sym} {bt_tf}", width="stretch", type="primary")
    run_all = c_all.button(f"▶ Run all 5 symbols on {bt_tf}", width="stretch")

    if run_one or run_all:
        targets = list(me.SYMBOLS) if run_all else [bt_sym]
        results, problems = [], []
        with st.spinner(f"Downloading {history_txt[bt_tf]} of history and replaying signals..."):
            for s in targets:
                frames_h, errs_h = load_history(s, bt_tf)
                needed = {bt_tf, *me.higher_timeframes_for(bt_tf)}
                if not needed.issubset(frames_h):
                    problems.append(f"{s}: " + "; ".join(f"{k} {v}" for k, v in errs_h.items()))
                    continue
                spread = bt_spread if s == bt_sym else bt.DEFAULT_SPREAD_PIPS[s]
                results.append(bt.run_backtest(s, bt_tf, frames_h, rr=bt_rr,
                                               max_hold_bars=int(bt_hold), spread_pips=spread,
                                               min_grade=None if bt_grade.startswith("C") else bt_grade,
                                               strict_htf=bt_strict, sessions_only=bt_sess,
                                               breakeven_r=1.0 if bt_be else None))
        st.session_state.bt_results = {"results": results, "problems": problems,
                                       "rr": bt_rr, "tf": bt_tf, "all": run_all}

    saved = st.session_state.get("bt_results")
    if not saved:
        st.info("Pick an instrument and timeframe, then tap **Run**. Downloading history takes "
                "10–30 seconds the first time.")
    else:
        for p in saved["problems"]:
            st.warning(f"No backtest for {p}")
        res_list = saved["results"]
        risk_usd = st.session_state.balance_usd * st.session_state.risk_pct / 100
        rate, _ = usd_php_rate()
        if saved["all"] and res_list:
            rows = []
            for r in res_list:
                s_ = r.stats
                rows.append({"Symbol": r.symbol, "Trades": s_["trades"], "Win rate %": s_["win_rate"],
                             "Breakeven win rate %": round(s_["breakeven_win_rate"], 1),
                             "Total R": round(s_["total_r"], 2), "Avg R / trade": s_["avg_r"],
                             "Profit factor": s_["profit_factor"], "Max drawdown R": round(s_["max_dd_r"], 2),
                             f"P/L @ ${risk_usd:,.0f} risk": round(s_["total_r"] * risk_usd, 2)})
            st.markdown(f"**All symbols · {saved['tf']} · 1:{saved['rr']:g}**")
            st.dataframe(pd.DataFrame(rows).set_index("Symbol").round(2), width="stretch")
        detail = None
        if res_list:
            pick = [r.symbol for r in res_list]
            chosen = st.selectbox("Details for", pick, key="bt_detail") if len(pick) > 1 else pick[0]
            detail = next(r for r in res_list if r.symbol == chosen)
        if detail is not None:
            s_ = detail.stats
            span = (f"{detail.first_bar.tz_convert(se.MANILA_TZ):%d %b %Y} → "
                    f"{detail.last_bar.tz_convert(se.MANILA_TZ):%d %b %Y}") if detail.first_bar is not None else ""
            st.markdown(f"**{detail.symbol} · {detail.timeframe} · 1:{saved['rr']:g} · {span}**")
            m1, m2, m3, m4, m5 = st.columns(5)
            m1.metric("Trades", s_["trades"], f"{s_['wins']}W / {s_['losses']}L / {s_.get('breakevens', 0)} BE"
                      f" / {s_['timeouts']} timeout",
                      delta_color="off")
            m2.metric("Win rate", _fmt_stat(s_["win_rate"], "%", 1),
                      f"need > {s_['breakeven_win_rate']:.1f}% to profit", delta_color="off")
            m3.metric("Total result", f"{s_['total_r']:+.2f} R",
                      f"${s_['total_r'] * risk_usd:+,.2f} / {php(s_['total_r'] * risk_usd, rate)}",
                      delta_color="normal" if s_["total_r"] >= 0 else "inverse")
            m4.metric("Profit factor", _fmt_stat(s_["profit_factor"]), f"avg {_fmt_stat(s_['avg_r'])} R/trade",
                      delta_color="off")
            m5.metric("Max drawdown", f"{s_['max_dd_r']:.2f} R",
                      f"worst streak: {s_['longest_losing_streak']} losses", delta_color="off")
            st.caption(f"Dollar figures assume you risk ${risk_usd:,.2f} per trade "
                       f"({st.session_state.risk_pct:g}% of ${st.session_state.balance_usd:,.0f}, "
                       "set in the Lot Size Calculator tab). Spread is included; swaps and commission are not.")
            tdf = detail.trades
            if tdf.empty:
                st.info("No signals fired in this period. The rules are strict, so this is common "
                        "on higher timeframes.")
            else:
                closed = tdf[tdf["Outcome"] != "STILL OPEN"]
                if not closed.empty:
                    eq = closed["R"].cumsum()
                    fig_eq = go.Figure(go.Scatter(
                        x=closed["Closed (UTC)"].dt.tz_convert(se.MANILA_TZ), y=eq, mode="lines+markers",
                        line=dict(color="#2dd4bf", width=2), marker=dict(size=5),
                        name="Equity (R)"))
                    fig_eq.add_hline(y=0, line=dict(color="#6b7280", dash="dot"))
                    fig_eq.update_layout(template="plotly_dark", height=320, paper_bgcolor="#0b0f17",
                                         plot_bgcolor="#0b0f17", margin=dict(l=10, r=10, t=30, b=10),
                                         title=dict(text="Equity curve (cumulative R)", font=dict(size=13)),
                                         yaxis=dict(gridcolor="#1f2937"), xaxis=dict(gridcolor="#1f2937"))
                    st.plotly_chart(fig_eq, width="stretch", config={"displaylogo": False})
                show = tdf.copy()
                for c in ("Opened (UTC)", "Closed (UTC)"):
                    show[c] = show[c].dt.tz_convert(se.MANILA_TZ).dt.strftime("%Y-%m-%d %H:%M")
                show = show.rename(columns={"Opened (UTC)": "Opened (Manila)", "Closed (UTC)": "Closed (Manila)"})
                st.dataframe(show.iloc[::-1], hide_index=True, width="stretch")
                buf_bt = io.StringIO(); tdf.to_csv(buf_bt, index=False)
                st.download_button("⬇️ Download backtest trades CSV", buf_bt.getvalue(),
                                   file_name=f"backtest_{detail.symbol}_{detail.timeframe}.csv",
                                   mime="text/csv")

st.markdown("---")
st.caption("Data: Yahoo Finance via yfinance (free, may be delayed), open.er-api.com, "
           "alternative.me, public RSS feeds. Educational use only. Not financial advice.")
