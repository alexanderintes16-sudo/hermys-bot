"""
sentiment_engine.py
-------------------
Manila (UTC+8) trading-session clock, market headlines from public RSS feeds,
the Crypto Fear & Greed Index, and an optional Gemini AI macro brief.

Everything here is read-only public data. If GEMINI_API_KEY is not set, the AI
brief is skipped and headlines are still returned.

EDUCATIONAL USE ONLY. Not financial advice.
"""

from __future__ import annotations

import calendar
import html
import json
import os
import re
from datetime import datetime, time as dtime, timedelta, timezone
from typing import Dict, List, Optional
from zoneinfo import ZoneInfo

import feedparser
import requests

from market_engine import is_forex_market_open

MANILA_TZ = ZoneInfo("Asia/Manila")
HTTP_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; MT5-Market-Monitor/1.0; +read-only RSS reader)",
    "Accept": "application/rss+xml, application/xml, text/xml, */*",
}
HTTP_TIMEOUT = 12

# --------------------------------------------------------------------------- #
# Trading sessions
# --------------------------------------------------------------------------- #
# Each session is defined in its OWN city's local time, so daylight-saving
# shifts (London, New York, Sydney) are handled automatically by zoneinfo.
SESSIONS = [
    {"name": "Sydney", "tz": "Australia/Sydney", "open": dtime(7, 0), "close": dtime(16, 0)},
    {"name": "Asian / Tokyo", "tz": "Asia/Tokyo", "open": dtime(9, 0), "close": dtime(18, 0)},
    {"name": "London", "tz": "Europe/London", "open": dtime(8, 0), "close": dtime(17, 0)},
    {"name": "New York", "tz": "America/New_York", "open": dtime(8, 0), "close": dtime(17, 0)},
]
ROLLOVER_START = dtime(4, 30)   # Manila time, per spec
ROLLOVER_END = dtime(6, 30)


def _session_active(sess: dict, now_utc: datetime) -> bool:
    local = now_utc.astimezone(ZoneInfo(sess["tz"]))
    if local.weekday() >= 5:      # local weekend
        return False
    return sess["open"] <= local.time() < sess["close"]


def _session_window_manila(sess: dict, now_utc: datetime) -> str:
    """Today's open-close of a session expressed in Manila time."""
    tz = ZoneInfo(sess["tz"])
    local_day = now_utc.astimezone(tz).date()
    o = datetime.combine(local_day, sess["open"], tz).astimezone(MANILA_TZ)
    c = datetime.combine(local_day, sess["close"], tz).astimezone(MANILA_TZ)
    return f"{o:%I:%M %p} - {c:%I:%M %p}"


def get_session_status(now_utc: Optional[datetime] = None) -> dict:
    """Which sessions are active right now, as seen from Manila."""
    now_utc = now_utc or datetime.now(timezone.utc)
    manila = now_utc.astimezone(MANILA_TZ)
    active = [s["name"] for s in SESSIONS if _session_active(s, now_utc)]
    fx_open = is_forex_market_open(now_utc)
    rollover = ROLLOVER_START <= manila.time() < ROLLOVER_END

    if not fx_open:
        headline = "FOREX CLOSED (WEEKEND) - Crypto only"
        level = "closed"
        note = ("Forex and gold CFDs are closed for the weekend. BTCUSD still trades "
                "24/7, usually with thinner liquidity on weekends.")
    elif rollover:
        headline = "LOW-LIQUIDITY ROLLOVER WARNING"
        level = "warning"
        note = ("04:30-06:30 Manila is the daily broker rollover. MT5 spreads widen "
                "sharply (gold especially) and swaps are charged. Avoid new entries.")
    elif "London" in active and "New York" in active:
        headline = "LONDON / NEW YORK OVERLAP"
        level = "hot"
        note = "Highest liquidity and volatility of the day. Tightest spreads, fastest moves."
    elif active:
        headline = " + ".join(active).upper()
        level = "normal"
        note = {
            "Sydney": "Quiet open of the trading week/day. Spreads can still be wide.",
            "Asian / Tokyo": "Asian session: JPY pairs and gold most active; ranges often tighter.",
            "London": "London session: EUR, GBP and gold liquidity picks up strongly.",
            "New York": "New York session: USD data releases drive moves.",
        }.get(active[-1], "")
    else:
        headline = "BETWEEN SESSIONS"
        level = "quiet"
        note = "No major session open. Liquidity is thin."

    return {
        "manila_time": manila.strftime("%a %d %b %Y, %I:%M:%S %p"),
        "manila_dt": manila,
        "active_sessions": active,
        "headline": headline,
        "level": level,               # closed | warning | hot | normal | quiet
        "note": note,
        "forex_open": fx_open,
        "rollover_warning": rollover,
        "windows_manila": {s["name"]: _session_window_manila(s, now_utc) for s in SESSIONS},
    }


# --------------------------------------------------------------------------- #
# RSS headlines
# --------------------------------------------------------------------------- #
# Each source lists URLs to try in order; the first that returns entries wins.
# ForexLive rebranded to investingLive in July 2025, so both are listed.
NEWS_FEEDS: Dict[str, List[str]] = {
    "ForexLive / investingLive": [
        "https://investinglive.com/feed/news",
        "https://investinglive.com/feed",
        "https://www.forexlive.com/feed/news",
    ],
    "FXStreet": [
        "https://www.fxstreet.com/rss/news",
        "https://www.fxstreet.com/rss",
    ],
    "Investing.com": [
        "https://www.investing.com/rss/news_1.rss",     # Forex news
        "https://www.investing.com/rss/news_25.rss",    # Economy / general
    ],
    "CoinDesk": [
        "https://www.coindesk.com/arc/outboundfeeds/rss/",
    ],
}

_TAG_RE = re.compile(r"<[^>]+>")


def _clean(text: str, limit: int = 240) -> str:
    text = html.unescape(_TAG_RE.sub(" ", text or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "..."


def _entry_time(entry) -> Optional[datetime]:
    for key in ("published_parsed", "updated_parsed"):
        st = entry.get(key)
        if st:
            try:
                return datetime.fromtimestamp(calendar.timegm(st), tz=timezone.utc)
            except Exception:  # noqa: BLE001
                pass
    return None


def _fetch_feed(urls: List[str]) -> tuple[list, str]:
    last_err = "no entries"
    for url in urls:
        try:
            r = requests.get(url, headers=HTTP_HEADERS, timeout=HTTP_TIMEOUT)
            if r.status_code != 200:
                last_err = f"HTTP {r.status_code}"
                continue
            parsed = feedparser.parse(r.content)
            if parsed.entries:
                return parsed.entries, "ok"
            last_err = "feed had no entries"
        except requests.RequestException as e:
            last_err = type(e).__name__
    return [], last_err


def fetch_headlines(limit: int = 5, per_source: int = 10) -> dict:
    """Latest headlines across all sources, newest first, de-duplicated."""
    items, status = [], {}
    for source, urls in NEWS_FEEDS.items():
        entries, st = _fetch_feed(urls)
        status[source] = st
        for e in entries[:per_source]:
            title = _clean(e.get("title", ""), 200)
            if not title:
                continue
            items.append({
                "source": source,
                "title": title,
                "link": e.get("link", ""),
                "summary": _clean(e.get("summary", "") or e.get("description", "")),
                "published_utc": _entry_time(e),
            })
    seen, unique = set(), []
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    for it in sorted(items, key=lambda x: x["published_utc"] or epoch, reverse=True):
        key = re.sub(r"\W+", "", it["title"].lower())[:80]
        if key in seen:
            continue
        seen.add(key)
        unique.append(it)
    for it in unique:
        t = it["published_utc"]
        it["published_manila"] = t.astimezone(MANILA_TZ).strftime("%d %b %I:%M %p") if t else "time n/a"
    return {"headlines": unique[:limit], "feed_status": status,
            "fetched_at_utc": datetime.now(timezone.utc)}


# --------------------------------------------------------------------------- #
# Crypto Fear & Greed
# --------------------------------------------------------------------------- #
def fetch_fear_greed() -> dict:
    try:
        r = requests.get("https://api.alternative.me/fng/", params={"limit": 1},
                         headers=HTTP_HEADERS, timeout=HTTP_TIMEOUT)
        r.raise_for_status()
        d = r.json()["data"][0]
        ts = datetime.fromtimestamp(int(d["timestamp"]), tz=timezone.utc)
        return {"ok": True, "value": int(d["value"]),
                "classification": d["value_classification"],
                "updated_manila": ts.astimezone(MANILA_TZ).strftime("%d %b %Y %I:%M %p")}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"Fear & Greed unavailable ({type(e).__name__})"}


# --------------------------------------------------------------------------- #
# Gemini AI brief
# --------------------------------------------------------------------------- #
RISK_FLAGS = ["NORMAL", "CAUTION (HIGH VOLATILITY / NEWS)", "TREND SHIFT"]
FLAG_NO_AI = "NOT EVALUATED (no GEMINI_API_KEY)"
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
# Used only if the default model is retired / not found for your key.
FALLBACK_GEMINI_MODELS = ["gemini-3.8-flash", "gemini-3.5-flash-lite"]


def get_gemini_key(explicit: Optional[str] = None) -> Optional[str]:
    key = (explicit or os.environ.get("GEMINI_API_KEY") or "").strip()
    return key or None


def _normalise_flag(raw: str) -> str:
    up = (raw or "").upper()
    if "SHIFT" in up:
        return "TREND SHIFT"
    if "CAUTION" in up or "VOLATIL" in up:
        return "CAUTION (HIGH VOLATILITY / NEWS)"
    return "NORMAL"


def ai_market_brief(headlines: List[dict], fear_greed: Optional[dict] = None,
                    api_key: Optional[str] = None) -> dict:
    """Summarise headlines into a 2-sentence brief + risk flag with Gemini.

    Never raises: returns {"ok": False, "risk_flag": ..., "error": ...} on any problem.
    """
    key = get_gemini_key(api_key)
    if not key:
        return {"ok": False, "risk_flag": FLAG_NO_AI, "brief": None,
                "error": "GEMINI_API_KEY not set: AI brief skipped."}
    if not headlines:
        return {"ok": False, "risk_flag": "NOT EVALUATED (no headlines)", "brief": None,
                "error": "No headlines available to summarise."}
    try:
        from google import genai
        from google.genai import types
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "risk_flag": FLAG_NO_AI, "brief": None,
                "error": f"google-genai not installed ({e})"}

    lines = "\n".join(f"- [{h['source']}] {h['title']}" for h in headlines)
    fg = ""
    if fear_greed and fear_greed.get("ok"):
        fg = f"\nCrypto Fear & Greed Index: {fear_greed['value']} ({fear_greed['classification']})."
    prompt = (
        "You are a cautious macro/markets desk analyst for retail MT5 CFD traders "
        "watching XAUUSD, EURUSD, USDJPY, GBPUSD and BTCUSD.\n"
        f"Latest headlines:\n{lines}{fg}\n\n"
        "Return JSON with exactly two keys:\n"
        '  "brief": a 2-sentence neutral macro/market summary (no trade advice),\n'
        '  "risk_flag": one of "NORMAL", "CAUTION (HIGH VOLATILITY / NEWS)", "TREND SHIFT".\n'
        "Use CAUTION for imminent/just-released high-impact data (CPI, NFP, FOMC, rate "
        "decisions), central-bank surprises, geopolitical shocks or sharp moves. Use "
        "TREND SHIFT when headlines point to a regime change (policy pivot, major "
        "reversal). Otherwise NORMAL."
    )
    requested = os.environ.get("GEMINI_MODEL", "").strip() or DEFAULT_GEMINI_MODEL
    models = [requested] + [m for m in FALLBACK_GEMINI_MODELS if m != requested]
    client = genai.Client(api_key=key)
    last_err = ""
    for model in models:
        try:
            resp = client.models.generate_content(
                model=model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    temperature=0.2,
                    response_mime_type="application/json",
                ),
            )
            text = (resp.text or "").strip()
            text = re.sub(r"^```(?:json)?|```$", "", text).strip()
            data = json.loads(text)
            brief = _clean(str(data.get("brief", "")), 600)
            return {"ok": True, "brief": brief,
                    "risk_flag": _normalise_flag(str(data.get("risk_flag", ""))),
                    "model": model, "error": None}
        except json.JSONDecodeError:
            last_err = "AI returned malformed JSON"
            break
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            last_err = msg[:200]
            # Only fall through to the next model when this one is not available
            if "404" in msg or "NOT_FOUND" in msg or "not found" in msg.lower():
                continue
            break
    return {"ok": False, "risk_flag": "NOT EVALUATED (AI error)", "brief": None,
            "error": f"Gemini call failed: {last_err}"}


def get_news_risk(api_key: Optional[str] = None, limit: int = 5) -> dict:
    """One-call helper used by monitor.py: headlines + F&G + AI brief."""
    news = fetch_headlines(limit=limit)
    fg = fetch_fear_greed()
    ai = ai_market_brief(news["headlines"], fg, api_key=api_key)
    return {"news": news, "fear_greed": fg, "ai": ai}


# --------------------------------------------------------------------------- #
# Economic calendar: pause alerts around high-impact news
# --------------------------------------------------------------------------- #
# Free weekly calendar published by Forex Factory's data feed (no key needed).
CALENDAR_URLS = [
    "https://nfs.faireconomy.media/ff_calendar_thisweek.json",
]
SYMBOL_CURRENCIES = {
    "XAUUSD": ["USD"], "EURUSD": ["EUR", "USD"], "USDJPY": ["USD", "JPY"],
    "GBPUSD": ["GBP", "USD"], "BTCUSD": ["USD"],
}
NEWS_PAUSE_BEFORE = timedelta(minutes=30)
NEWS_PAUSE_AFTER = timedelta(minutes=30)


def fetch_calendar() -> dict:
    """This week's economic events. Never raises."""
    for url in CALENDAR_URLS:
        try:
            r = requests.get(url, headers=HTTP_HEADERS, timeout=HTTP_TIMEOUT)
            r.raise_for_status()
            events = []
            for e in r.json():
                try:
                    when = datetime.fromisoformat(str(e["date"]).replace("Z", "+00:00"))
                except Exception:  # noqa: BLE001
                    continue
                if when.tzinfo is None:
                    when = when.replace(tzinfo=timezone.utc)
                events.append({
                    "title": _clean(str(e.get("title", "")), 120),
                    "currency": str(e.get("country", "")).upper(),
                    "impact": str(e.get("impact", "")).title(),
                    "time_utc": when.astimezone(timezone.utc),
                    "forecast": e.get("forecast") or "",
                    "previous": e.get("previous") or "",
                })
            events.sort(key=lambda x: x["time_utc"])
            return {"ok": True, "events": events}
        except Exception as e:  # noqa: BLE001
            last = f"{type(e).__name__}"
    return {"ok": False, "events": [], "error": f"Economic calendar unavailable ({last})"}


def high_impact_events(calendar: dict, currencies: Optional[List[str]] = None) -> List[dict]:
    evs = [e for e in calendar.get("events", []) if e["impact"] == "High"]
    if currencies:
        evs = [e for e in evs if e["currency"] in currencies]
    return evs


def news_pause_status(symbol: str, calendar: dict, now_utc: Optional[datetime] = None) -> dict:
    """Is `symbol` inside a high-impact news window right now? What's next?"""
    now_utc = now_utc or datetime.now(timezone.utc)
    evs = high_impact_events(calendar, SYMBOL_CURRENCIES.get(symbol))
    active = [e for e in evs
              if e["time_utc"] - NEWS_PAUSE_BEFORE <= now_utc <= e["time_utc"] + NEWS_PAUSE_AFTER]
    upcoming = [e for e in evs if e["time_utc"] > now_utc]
    nxt = upcoming[0] if upcoming else None
    return {"paused": bool(active), "active": active, "next": nxt,
            "calendar_ok": calendar.get("ok", False)}


def describe_event(e: dict, now_utc: Optional[datetime] = None) -> str:
    now_utc = now_utc or datetime.now(timezone.utc)
    delta = e["time_utc"] - now_utc
    mins = int(abs(delta.total_seconds()) // 60)
    rel = f"in {mins // 60}h {mins % 60}m" if delta.total_seconds() > 0 else f"{mins // 60}h {mins % 60}m ago"
    t = e["time_utc"].astimezone(MANILA_TZ).strftime("%a %I:%M %p")
    return f"{e['currency']} {e['title']} · {t} Manila ({rel})"
