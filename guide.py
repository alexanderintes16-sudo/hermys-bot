"""
guide.py - plain-language "Start Here" tab for beginners.
Kept separate from app.py so the explanations are easy to edit.
"""

import streamlit as st


def render_guide() -> None:
    st.markdown("### 📘 Start Here: how this app works, in plain words")
    st.info(
        "**In one sentence:** this app watches Gold, EUR/USD, USD/JPY, GBP/USD and Bitcoin for you, "
        "and when prices hit a spot that its rules like, it shows you the numbers to type into "
        "MetaTrader 5 and sends you a Telegram message. **You** decide whether to trade. "
        "It never touches your money or your MT5 account."
    )

    st.markdown("#### 🗺️ The 5 tabs")
    st.markdown(
        "| Tab | What it's for | When to use it |\n"
        "|---|---|---|\n"
        "| 📡 **Terminal** | Live chart, signal and the ready-to-type MT5 order ticket | Whenever you get an alert, or to check the market |\n"
        "| 🧮 **Lot Size Calculator** | Tells you how big a trade to open so one loss stays small | **Before every trade**, and to set your balance and risk % |\n"
        "| 📰 **News · Sessions · AI** | Which markets are open in Manila right now, latest headlines, mood of the market | Before trading, to avoid big news and bad hours |\n"
        "| 🧪 **Backtest** | Shows how the signals did in the past | Once a week, to decide which markets are worth following |\n"
        "| 📓 **Journal** | The bot's own scorecard (every alert followed to WIN/LOSS automatically) plus your diary of demo trades | After each trade closes, and weekly to see if the alerts are working |"
    )

    st.markdown("#### ✅ What to do when a Telegram alert arrives")
    st.markdown(
        "1. **Check the time.** If it's 4:30–6:30 AM Manila, skip it: spreads are wide then.\n"
        "2. **Check for big news.** The bot already holds alerts 30 min before and after major news "
        "(NFP, CPI, rate decisions). The alert also shows the *next* big news: if it's less than an hour away, consider skipping.\n"
        "3. **Check the AI risk flag** in the alert. If it says **CAUTION**, big news is around: skip, or use a smaller size.\n"
        "4. **Open the Terminal tab**, pick the same symbol and timeframe, and look at the ticket.\n"
        "5. **Check the lot size.** If it says *0.01 exceeds risk – SKIP*, your account is too small for that stop. Skip it.\n"
        "6. **In MT5 (demo):** New Order → choose the symbol → *Market Execution* → type the **lot**, "
        "**Stop Loss** and **Take Profit** → Buy or Sell.\n"
        "7. **Gold tip:** the app's gold price is a few dollars different from Vantage's. Keep the same "
        "*distance*: if the ticket says SL is $8.50 below entry, put your SL $8.50 below **your** fill price.\n"
        "8. **Tap a button under the alert.** 📋 *Copy order* copies the order to paste in MT5. "
        "✅ *I took it* or ⏭ *Skip* tells the bot what you did, so the Journal can show how *your* trades did.\n"
        "9. **Watch for 🔒 Move SL to breakeven.** When price is 1R in profit the bot messages you. In MT5: "
        "Trade tab → tap the trade → Modify → Stop Loss = your entry price. This was the biggest help in testing.\n"
        "10. **Log it** in the Journal, and update it to WIN or LOSS when MT5 closes the trade. (The bot also tracks every alert by itself and messages you ✅ WIN or ❌ LOSS.)\n"
        "11. **Apart from breakeven, don't touch it.** Let the Stop Loss or Take Profit do the work."
    )

    st.markdown("#### 🚦 Reading a signal")
    c1, c2, c3 = st.columns(3)
    c1.success("**🟢 HIGH-PROBABILITY BUY ZONE**\n\nPrice dropped to an unusually low point while the bigger trend is up or flat. The idea: buy the dip.")
    c2.error("**🔴 HIGH-PROBABILITY SELL ZONE**\n\nPrice jumped to an unusually high point while the bigger trend is down or flat. The idea: sell the spike.")
    c3.warning("**⚪ NO SIGNAL / ⏸ CLOSED**\n\nNothing to do. Waiting is a normal, good result. Most of the time there is no signal.")
    st.caption("“High-probability” is just the name of the rule. No signal is guaranteed: many will lose. "
               "The strategy only works if wins (worth 2×) outnumber about 1 in 3 trades.")

    st.markdown("#### 🅰️ Grades and what the backtest really showed")
    st.markdown(
        "Every alert gets a **grade** from 5 quick checks (bigger trends agree, RSI extreme, rejection candle, "
        "RSI turning, London/NY open). 4–5 checks = **A**, 3 = **B**, less = **C**.\n\n"
        "**Honest result from 2 years of real prices (1h, Gold + EUR/USD + GBP/USD):**\n"
        "- Old rules: about **37 wins in 100**, +55R in total.\n"
        "- Old rules + **move SL to breakeven at +1R**: about **41 in 100**, +123R. *The best change.*\n"
        "- Strict bigger trend: **41 in 100** but far fewer trades, +38R.\n"
        "- Grade A only: **35 in 100**, about −2R. More checks did **not** mean more wins.\n"
        "- Closing **half the trade at +1R**, then breakeven: about the same profit (+120R) but **56 in 100** "
        "trades end in profit instead of 31, with smaller losing runs. A bigger target (1:3) earned *less*.\n"
        "- 4h and 15m signals were roughly break-even or losing, so the bot now alerts on **1h only**.\n\n"
        "No setting gets close to winning most of the time. With 1:2 the plan is to lose about 6 in 10 and "
        "still come out ahead, because each win pays double. Past results don't promise future ones."
    )

    st.markdown("#### ⚙️ Bot settings (optional)")
    st.markdown(
        "In GitHub: your repo → **Settings → Secrets and variables → Actions → Variables** tab → *New repository variable*.\n\n"
        "| Name | Default | Example |\n|---|---|---|\n"
        "| `ALERT_SYMBOLS` | XAUUSD,EURUSD,GBPUSD,USDJPY | `XAUUSD` = gold only |\n"
        "| `ALERT_TIMEFRAMES` | 1h | `1h,4h` |\n"
        "| `MIN_GRADE` | C (send all) | `A` = only the top grade |\n"
        "| `STRICT_TREND` | false | `true` = fewer, slightly cleaner alerts |\n"
        "| `SESSIONS_ONLY` | false | `true` = only London/New York hours |\n"
        "| `BREAKEVEN_ALERT` | true | `false` turns the 🔒 message off |\n"
        "| `NEWS_GUARD` | true | holds alerts during big news, AI CAUTION and rollover |\n"
        "| `MT5_ROBOT` | false | `true` adds a 🤖 Place on MT5 button (needs the MT5 robot on a Windows PC/VPS) |"
    )

    st.markdown("#### 📖 Words you'll see (glossary)")
    terms = {
        "Timeframe (15m, 1h, 4h, 1d)": "How much time one candle on the chart covers. 1h = each candle is one hour. Bigger timeframes give fewer but calmer signals.",
        "Trend: BULLISH / BEARISH / NEUTRAL": "Bullish = prices are generally going up. Bearish = going down. Neutral = no clear direction.",
        "EMA 50 / EMA 200": "Average price lines (orange and purple on the chart). Price above both = uptrend; below both = downtrend.",
        "RSI": "A 0–100 gauge of how fast price moved. Under 35 = sold off a lot (maybe too cheap). Over 65 = bought up a lot (maybe too expensive).",
        "Bollinger Bands": "The blue band around price. Touching the bottom edge = unusually low; top edge = unusually high.",
        "ATR": "How much price normally moves per candle. The app uses it to place the Stop Loss a safe distance away.",
        "Entry": "The price you buy or sell at.",
        "Stop Loss (SL)": "The price where MT5 closes your trade automatically to stop a loss getting bigger. Always set it.",
        "Take Profit (TP)": "The price where MT5 closes your trade automatically to lock in profit.",
        "R:R (Reward : Risk) 1:2": "For every $1 you risk, you aim to make $2. With 1:2, winning just over 1 in 3 trades breaks even.",
        "R (in the Backtest)": "Result measured in 'risk units'. −1R = you lost what you risked. +2R = you won twice what you risked.",
        "Lot / lot size": "How big your trade is. 0.01 is the smallest (a 'micro lot'). The calculator picks it so a loss is only your chosen % of the account.",
        "Pip": "A small standard price step: 0.0001 on EUR/USD and GBP/USD, 0.01 on USD/JPY, 0.10 on Gold, $1 on Bitcoin here.",
        "Risk per trade %": "How much of your account you're willing to lose if the Stop Loss is hit. 1% is a common beginner choice.",
        "Spread": "The small fee hidden in the gap between buy and sell prices. It gets very wide at rollover (4:30–6:30 AM Manila).",
        "Rollover": "The daily reset at your broker. Spreads jump and overnight fees (swaps) are charged. Avoid opening trades then.",
        "Sessions (Tokyo, London, New York)": "When big markets are open. London + New York overlap (about 9 PM–1 AM Manila in winter) is the busiest time.",
        "Fear & Greed Index": "A 0–100 mood meter for crypto. Low = people are scared; high = people are greedy.",
        "AI Risk Flag": "Gemini reads the latest headlines. NORMAL = calm; CAUTION = big news or volatility; TREND SHIFT = the market's direction may be changing.",
        "Profit factor": "Money won ÷ money lost in the backtest. Above 1 = profitable; above 1.5 = good.",
        "Auto-tracker": "After each alert, the bot watches prices and tells you on Telegram whether Take Profit (✅ WIN) or Stop Loss (❌ LOSS) came first, with a running score.",
        "News pause": "High-impact news (like US jobs data, inflation, interest-rate decisions) makes prices jump unpredictably. The bot stays quiet for 30 minutes before and after.",
        "Grade (A / B / C)": "How many of 5 quality checks a signal passed. Shown to help you learn; in testing it did not predict wins.",
        "Breakeven": "Moving your Stop Loss to your entry price once the trade is in profit. If price comes back, you lose about $0 instead of 1R.",
        "Drawdown": "The biggest drop from a high point in the backtest. It tells you how bad a losing streak can feel.",
    }
    for term, meaning in terms.items():
        with st.expander(term):
            st.write(meaning)

    st.markdown("#### 🛡️ Safety rules for beginners")
    st.markdown(
        "- Use your **Vantage demo account** until your Journal shows a winning record over **at least 30 trades**.\n"
        "- Risk **1% or less** per trade. Never move your Stop Loss further away.\n"
        "- Skip trades during rollover, right before big news (CPI, NFP, FOMC), and when the lot calculator says SKIP.\n"
        "- The app is read-only. It will **never** ask for your MT5 password or broker login: if anything does, it's a scam.\n"
        "- This is an **educational tool, not financial advice**. Signals use free Yahoo data that can be delayed."
    )
