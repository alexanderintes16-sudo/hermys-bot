# 📡 24/7 MT5 Market Monitor & Buy/Sell Spot Terminal

A free, **read-only, non-custodial** Streamlit dashboard plus a 24/7 Telegram alert bot for
MetaTrader 5 traders watching **XAUUSD, EURUSD, USDJPY, GBPUSD and BTCUSD**.

> ⚠️ **Educational tool, not financial advice.** Signals are mechanical indicator rules on free,
> possibly delayed Yahoo Finance data. CFDs and crypto are leveraged and high risk. The app never
> asks for MT5 passwords, broker logins or deposit keys, and it never places trades. Practise on
> your Vantage **demo** account first.

---

## 👋 New here? Read this first

* **What it is:** a website that watches Gold, EUR/USD, USD/JPY, GBP/USD and Bitcoin for you, plus a
  Telegram bot that messages you when one of them reaches a spot its rules like.
* **What it isn't:** it can't trade for you, it can't see your MT5 account, and it can't guarantee
  profits. You always decide and you place the trade yourself in MT5.
* **Your daily routine:** wait for a Telegram alert → open the app's **📡 Terminal** tab → check the
  lot size → type the ticket into MT5 **demo** → log it in **📓 Journal** → mark WIN/LOSS when it closes.
* **Inside the app**, the **📘 Start Here** tab explains every tab, every word (RSI, pip, lot, R:R…)
  and gives a step-by-step checklist for each alert.

---

## What's in the box

| File | What it does |
|---|---|
| `app.py` | Dark-mode Streamlit terminal: status bar, Plotly chart with Entry/SL/TP zones, MT5 order ticket, confluence table, lot-size calculator with live USD/PHP, news/AI tab, CSV trade journal |
| `market_engine.py` | yfinance data (15m, 1h, 4h, 1d), EMA 50/200, RSI 14, Bollinger 20/2, ATR 14, trend confluence, BUY/SELL zone rules, SL/TP and lot-size math |
| `sentiment_engine.py` | Manila session clock and rollover warning, RSS headlines, Crypto Fear & Greed, optional Gemini AI brief and risk flag |
| `backtest_engine.py` | Replays the BUY/SELL rules over past candles (60 days on 15m, 2 years on 1h/4h, 10 years on 1d) and reports win rate, total R, profit factor and drawdown |
| `guide.py` | The plain-language **Start Here** tab (glossary, alert checklist, safety rules) |
| `tracker.py` | Auto-tracker: follows every sent alert to WIN / LOSS and keeps the bot's scorecard |
| `monitor.py` | Standalone Telegram alert worker for GitHub Actions |
| `mt5/HermysAutoTrader.mq5` | Optional MT5 robot (Windows MT5 / VPS) that places the bot's alerts on your **demo** account. Setup: [mt5/README.md](mt5/README.md) |
| `requirements.txt` | Pinned dependencies |
| `.github/workflows/monitor.yml` | Runs `monitor.py` every 15 minutes, 24/7, for free |
| `.streamlit/config.toml` | Dark theme |
| `.gitignore` | Keeps your journal and bot state out of Git |

### Signal rules (exactly as implemented)

* **Trend per timeframe:** `BULLISH` if Price > EMA50 > EMA200, `BEARISH` if Price < EMA50 < EMA200, else `NEUTRAL`.
* **Higher-timeframe filter:** for 15m and 1h it checks **4h and 1d**; for 4h it checks 1d; for 1d it uses 1d itself.
* **HIGH-PROBABILITY BUY ZONE:** every HTF is Bullish or Neutral **and** the candle's low is at/within 0.2×ATR of the lower Bollinger Band **and** RSI < 35.
* **HIGH-PROBABILITY SELL / SHORT ZONE:** every HTF is Bearish or Neutral **and** the candle's high is at/within 0.2×ATR of the upper band **and** RSI > 65.
* **Order levels:** Entry = last price, Stop-Loss = 1.5 × ATR(14) away, Take-Profit = SL distance × R:R (never below 1:2).
* **4h candles** are built from 1h data because Yahoo has no 4h interval (buckets at 08/12/16/20/00/04 Manila).
* **Gold** uses `GC=F` (COMEX futures), which normally trades a few dollars above MT5 spot XAUUSD. Use the SL/TP **distances** (shown in price and pips) from your real MT5 price.
* **Lot size** = (balance × risk%) ÷ (SL distance × contract size), rounded **down** to 0.01. If even 0.01 lot risks more than your limit, the app says so. Check your broker's contract size in MT5 → Market Watch → right-click the symbol → Specification (you can override it in the calculator).

### Grades, buttons and breakeven

* **Grade A / B / C:** each signal is scored on 5 checks: bigger trends agree (not just flat), RSI
  under 30 / over 70, rejection candle (closed back inside the band), RSI turning back, London/NY
  session open. 4–5 = A, 3 = B, else C. Shown in the alert and on the Terminal tab.
* **Telegram buttons:** 📋 *Copy order* (copies the MT5 order), ✅ *I took it* and ⏭ *Skip*. Taps
  are collected on the next 15-minute run and saved in `tracker.json`, so the Journal shows how the
  trades **you** took did. Only taps from your own `TELEGRAM_CHAT_ID` count.
* **🔒 Breakeven alert:** when a tracked alert reaches +1R, the bot tells you to move the Stop Loss to
  entry. If price then comes back, the tracker records `BREAKEVEN` (0R).

**Real-data backtest (Yahoo, 2 years of 1h, spread included), Gold + EUR/USD + GBP/USD:**

| Settings | Trades | Win rate | Total |
|---|---|---|---|
| Old rules | 960 | 37.1% | +55R |
| Old rules + breakeven at +1R | 1053 | 41.2% (269 BE) | **+123R** |
| Strict bigger trend | 209 | 41.0% | +38R |
| London/NY hours only | 833 | 36.3% | +30R |
| Grade B or better | 432 | 36.2% | +16R |
| Grade A only | 111 | 34.5% | −2R |

**Take-profit test (same data, all with breakeven at +1R):** 1:2 (+123R, 31% of trades closed in
profit), **close half at +1R, rest to 1:2** (+120R, **56%** closed in profit, smaller worst drawdown
15R vs 17R), 1:3 (+114R, 21%), 1:1.5 (+67R), trailing stops (+90R), tighter 1.0 ATR stop (+25R),
wider 2.0 ATR stop (+75R). A bigger target did not earn more, so the bot keeps 1:2 and now says
**close half at +1R** (`PARTIAL_CLOSE`, on by default): about the same profit, with far more trades
ending green and a smoother ride.

**More-trades test (1h, close half at +1R):** looser entry rules give more trades but less profit
(RSI 40/60: 2.2 trades/day, +59R; RSI 45/55: 2.7/day, +4R; today's rules: 1.45/day, +120R), and 15m
lost money in every version. The one change that added both trades and profit was adding USDJPY
back (+24R), so it is now on by default. Bitcoin stays off (−8R).

4h was roughly flat (old rules +1R on these three) and 15m lost money (60 days only), so the bot now
alerts on **1h only**, best 3 symbols, with breakeven alerts on. The grade, strict and session
filters are left **off by default** because they cut trades without adding profit. No setting wins
most of the time: 1:2 works by losing about 6 in 10 and still coming out ahead. Past results don't
predict future ones.

### Auto-tracking, news pause and the bot's memory

* **Auto-tracking:** every alert the bot sends is followed as a paper trade on 15-minute candles.
  When Take Profit or Stop Loss is reached (SL counts first if one candle hits both, and trades
  expire after 7 days), you get a ✅ WIN / ❌ LOSS message with the bot's running score. The
  dashboard's **📓 Journal** tab shows the same scorecard.
* **News pause:** using the free Forex Factory weekly calendar, alerts are held from 30 minutes
  before to 30 minutes after high-impact USD/EUR/GBP/JPY news for the affected markets (USD news
  affects all five). Each alert also shows the next big news. If the calendar can't be loaded, the
  bot carries on without the pause and says so in the run log.
* **Memory:** GitHub wipes its machines after every run, so the bot keeps `alert_state.json`
  (4-hour dedupe) and `tracker.json` (results) on its own **`bot-data`** branch, which the workflow
  updates only when something changes. Streamlit only deploys `main`, so this never restarts your
  dashboard. The dashboard reads the results from
  `https://raw.githubusercontent.com/<you>/<repo>/bot-data/tracker.json`. If your repo isn't
  `alexanderintes16-sudo/hermys-bot`, add `GITHUB_REPO = "you/your-repo"` to the Streamlit secrets.

---

## 📱 Setup from a phone browser (about 20 minutes, all free)

You need: a GitHub account, a Telegram account, and (optional) a Google AI Studio key.

> Tip: GitHub's mobile site hides some buttons. If you can't find one, open your browser menu and
> tick **"Desktop site"**.

### Step 1: Create your Telegram bot

1. In Telegram, open **@BotFather** → send `/newbot` → pick a name and a username ending in `bot`.
2. BotFather replies with a **token** like `123456789:AA...`. Copy it somewhere safe. **This is your `TELEGRAM_BOT_TOKEN`.** Never paste it into code.
3. Open your new bot in Telegram and send it any message (for example `hi`).
4. In your phone browser, open `https://api.telegram.org/bot<YOUR_TOKEN>/getUpdates` (replace `<YOUR_TOKEN>`).
5. Find `"chat":{"id":` followed by a number. **That number is your `TELEGRAM_CHAT_ID`.**
   (If the page shows `"result":[]`, send the bot another message and refresh.)

### Step 2 (optional): Get a free Gemini API key

1. Go to **aistudio.google.com** → sign in → **Get API key** → **Create API key**.
2. Copy it. **This is your `GEMINI_API_KEY`.** Without it everything still works; the risk flag just shows *NOT EVALUATED*.

The app asks for `gemini-2.5-flash` as specified. If Google has retired that model for your key, it
automatically falls back to `gemini-3.8-flash`. To force a model, add a repository **variable**
(not secret) called `GEMINI_MODEL` on GitHub, or a secret of the same name on Streamlit.

### Step 3: Create the GitHub repository

1. Sign in at **github.com** → tap **+** (top right) → **New repository**.
2. Name it, e.g. `hermys-bot`. Choose **Public** (see the note below) and tick **Add a README file**. Tap **Create repository**.

> **Why public?** Running every 15 minutes is ~96 runs a day ≈ 2,900 billed minutes a month. Public
> repositories get unlimited free Actions minutes; private ones get 2,000/month on the free plan and
> the bot would stop partway through the month. Nothing secret is in the code: your tokens live in
> encrypted **Secrets**, and your journal stays on your phone as a CSV download.

### Step 4: Upload the files

**Top-level files** (`app.py`, `market_engine.py`, `sentiment_engine.py`, `monitor.py`, `requirements.txt`, `.gitignore`, and this `README.md`):

1. In your repo tap **Add file → Upload files** → **choose your files** → select them from your phone's downloads.
2. Scroll down → **Commit changes**.

**Files inside folders** (mobile uploads can't create folders, so create these by typing the path):

1. Tap **Add file → Create new file**.
2. In the name box type exactly `.github/workflows/monitor.yml` (each `/` creates a folder).
3. Paste the full contents of `monitor.yml` → **Commit changes**.
4. Repeat with the name `.streamlit/config.toml` and paste the contents of `config.toml`.

Check the repo now shows: `.github/workflows/monitor.yml`, `.streamlit/config.toml`, `app.py`,
`market_engine.py`, `monitor.py`, `sentiment_engine.py`, `requirements.txt`, `README.md`, `.gitignore`.

### Step 5: Add your secrets to GitHub

1. Repo → **Settings** → **Secrets and variables** → **Actions** → **New repository secret**.
2. Add, one at a time (name must match exactly):
   * `TELEGRAM_BOT_TOKEN` → your BotFather token
   * `TELEGRAM_CHAT_ID` → the number from getUpdates
   * `GEMINI_API_KEY` → your AI Studio key (optional)

### Step 6: Turn on and test the 24/7 bot

1. Repo → **Actions** tab. If asked, tap **I understand my workflows, go ahead and enable them**.
2. Tap **MT5 Market Monitor** → **Run workflow** → tick **Only send a Telegram test message** → **Run workflow**.
   Within a minute you should get *"✅ MT5 Market Monitor connected"* in Telegram.
3. Run it again **without** the tick. Open the run → **scan** job to see each symbol's state, or the
   run's **Summary** page for a table.
4. From now on it runs automatically every 15 minutes, day and night. Forex and gold are skipped
   from Friday 17:00 to Sunday 17:00 New York time (around Saturday 05:00–06:00 to Monday
   05:00–06:00 Manila); BTCUSD is scanned every run, including weekends.

Good to know:
* GitHub may start scheduled runs a few minutes late at busy times. That's normal.
* On public repos, GitHub **pauses schedules after 60 days with no repository activity**. If alerts stop, open **Actions** and re-enable the workflow, or make any small commit.
* If Yahoo blocks GitHub's servers for a while, the run logs show "data error" and the bot catches up on the next run. It never invents prices.

### Step 6b (optional): Make alert lot sizes match your account

Each Telegram alert includes a tap-to-copy **MT5 ORDER** box with the Volume (lot size) already
worked out. By default it assumes a $1,000 balance at 1% risk. To change that:

1. Repo → **Settings** → **Secrets and variables** → **Actions** → **Variables** tab → **New repository variable**.
2. Add any of these:
   * `ACCOUNT_BALANCE_USD` → your MT5 demo balance in USD, e.g. `5000`
   * `RISK_PERCENT` → how much to risk per trade, e.g. `1`
   * `MT5_SYMBOL_SUFFIX` → only if your MT5 symbols have an ending, e.g. `+` when Market Watch shows `XAUUSD+`

Alert filters (all optional, same Variables tab):

| Variable | Default | Meaning |
|---|---|---|
| `ALERT_SYMBOLS` | `XAUUSD,EURUSD,GBPUSD,USDJPY` | Which markets send alerts (BTCUSD lost money in tests) |
| `ALERT_TIMEFRAMES` | `1h` | `1h`, `4h` or `1h,4h` |
| `MIN_GRADE` | `C` | `A` or `B` sends only signals with that grade or better |
| `STRICT_TREND` | `false` | `true`: 4h and 1d must both point the trade's way |
| `SESSIONS_ONLY` | `false` | `true`: only alert during London/New York hours |
| `BREAKEVEN_ALERT` | `true` | `false` turns off the 🔒 move-to-breakeven message |
| `PARTIAL_CLOSE` | `true` | At +1R the 🔒 message also says to close half the trade |
| `NEWS_GUARD` | `true` | Holds alerts when the AI news check says CAUTION, at rollover, or when high-impact news is under 60 min away |
| `MT5_ROBOT` | `false` | `true` adds a 🤖 *Place on MT5* button (needs the robot in [mt5/README.md](mt5/README.md)) |

These are **Variables**, not Secrets, because they're not private.

**Gold:** Yahoo's gold price is a futures price a few dollars away from Vantage's XAUUSD, so the
gold box shows `Stop Loss: your price − 13.50` style distances instead of fixed prices, plus a
worked example. On the dashboard ticket, type your MT5 price and the app calculates the exact SL/TP.

### Step 7: Deploy the dashboard on Streamlit Community Cloud

1. Go to **share.streamlit.io** → **Continue with GitHub** → authorize.
2. Tap **Create app** → **Deploy a public app from GitHub** (*"Yup, I have an app"*).
3. Repository: `your-username/hermys-bot` · Branch: `main` · Main file path: `app.py`.
4. Open **Advanced settings**:
   * **Python version:** 3.13 (the pinned packages were tested on 3.13).
   * **Secrets:** paste
     ```toml
     GEMINI_API_KEY = "your-gemini-key-here"
     ```
     (leave it empty if you skipped Gemini). Telegram secrets are **not** needed here.
5. Tap **Deploy**. The first build takes 2–4 minutes. Bookmark the `*.streamlit.app` link and use
   **Add to Home Screen** for an app-like icon.

Notes:
* The free Streamlit app sleeps after a period without visitors; opening the link wakes it up. Your
  Telegram alerts don't depend on it, because GitHub Actions runs those.
* **Journal:** Streamlit Cloud storage is temporary. Tap **Download journal CSV** after each session
  and use **Restore journal from CSV** next time.

---

## Using the terminal

1. **Sidebar:** pick the instrument and signal timeframe, set Reward:Risk (min 2.0), and switch on
   the USD/PHP override if you want your own rate.
2. **Status bar:** scanner status (LIVE / MARKET CLOSED / STALE / RATE LIMITED), the active Manila
   session or rollover warning (04:30–06:30 Manila), the AI risk flag, and live USD/PHP.
3. **Order ticket:** when a zone triggers, copy Symbol, Direction, Entry, SL, TP and Lot into MT5
   (New Order → Market Execution, set SL/TP). If your MT5 price differs, keep the same distances.
4. **Lot Size Calculator tab:** enter balance (USD, shown in PHP too), risk %, and SL in pips or
   price. The order ticket uses the same balance and risk %.
5. **Backtest tab:** pick a symbol and timeframe and tap **Run**, or run all 5 symbols at once. You see
   trades, win rate against the breakeven win rate (33.3% at 1:2), total result in R and in USD/PHP
   at your risk per trade, profit factor, max drawdown and an equity curve. SL counts first if one
   candle hits both levels, spread is charged, and only one trade is open at a time. Past results
   don't predict future ones.
6. **Journal tab:** log signals, then set Status (WIN/LOSS/BREAKEVEN), Exit Price and P/L. Win
   rate = wins ÷ (wins + losses).

## Running locally (optional)

```bash
pip install -r requirements.txt
streamlit run app.py                       # dashboard
python monitor.py --dry-run                # one scan, prints alerts, sends nothing
TELEGRAM_BOT_TOKEN=... TELEGRAM_CHAT_ID=... python monitor.py --test-telegram
```

## Data sources

Yahoo Finance via `yfinance` (no key) · open.er-api.com (USD/PHP, falls back to Yahoo `PHP=X`) ·
alternative.me Fear & Greed · RSS: investingLive (formerly ForexLive), FXStreet, Investing.com,
CoinDesk · Google Gemini (optional). Feeds that fail are skipped and listed under **Feed status**.
