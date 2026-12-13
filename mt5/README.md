# 🤖 HermysAutoTrader: let MT5 place the bot's trades (demo first)

The phone MT5 app **cannot** run robots. This Expert Advisor (EA) runs inside **MT5 for Windows**:
on your own Windows PC that stays switched on, or on a Windows VPS (a rented cloud PC, about
$10–15/month; ask Vantage support whether they offer a free one). Trades it opens also show up in
your MT5 phone app, because it's the same account.

## How you use it
1. A Telegram alert arrives with a **🤖 Place on MT5** button.
2. If you like it, tap the button. Within about a minute the robot opens the trade and Telegram
   replies *"🤖 Placed on MT5: BUY EURUSD 0.05 lots…"* (or says why it didn't).
3. Open MT5 on your phone: the trade is there with Stop Loss and Take Profit already set.

No tap = no trade. Taps on alerts older than 45 minutes are refused.

## Fully automatic mode (no tap)
Set the input `RequireTelegramTap` = **false**. The robot then opens **every** alert the bot sends
by itself, and Telegram still tells you what it did. You can leave `TelegramBotToken` and
`TelegramChatId` empty in this mode, but filling them in gives you the "Placed on MT5" messages.

For a laptop: keep it plugged in, set Windows **Settings → System → Power → Screen and sleep →
"When plugged in, put my device to sleep after" = Never**, keep Wi-Fi on and MT5 open. If the laptop
sleeps or is closed, the robot stops and misses alerts (they still arrive on Telegram).

## What it does
* Every minute it checks Telegram for your taps and reads the bot's public results file
  `https://raw.githubusercontent.com/<you>/<repo>/bot-data/tracker.json` for the alert's levels.
* A tapped alert is opened at market with the same Stop Loss and Take Profit **distances**,
  measured from *your* MT5 price.
* Lot size = 1% of your balance at the Stop Loss (change `RiskPercent`), capped by `MaxLot`.
* At +1R it **closes half the trade** (banks profit) and moves the Stop Loss to your entry, like the 🔒
  Telegram message says. Set `PartialClosePct` = 0 to only move the Stop Loss. With 0.01 lot the
  trade can't be split, so it only moves the Stop Loss.
* It never needs your MT5 password. Your Telegram bot token is typed into MT5 on your own
  PC/VPS only. It **refuses to run on a real-money account** unless you change
  `AllowRealAccount` to true. Keep it false.

## Setup (about 10 minutes, on the Windows PC/VPS)
1. Install **MT5 for Windows** from Vantage's website and log in to your **demo** account there.
2. In MT5: **File → Open Data Folder** → open `MQL5` → `Experts`. Copy `HermysAutoTrader.mq5` into it.
3. Back in MT5, in the **Navigator** panel right-click **Expert Advisors → Refresh**.
   (If it shows no icon, double-click the file to open MetaEditor and press **Compile** / F7.)
4. **Tools → Options → Expert Advisors**: tick **Allow algorithmic trading** and
   **Allow WebRequest for listed URL**, then add these two lines → OK:
   * `https://raw.githubusercontent.com`
   * `https://api.telegram.org`
5. Open any chart (e.g. EURUSD H1), drag **HermysAutoTrader** onto it. In the **Inputs** tab check:
   * `TelegramBotToken` = the same token you saved in GitHub secrets (from @BotFather)
   * `TelegramChatId` = the same chat id you saved in GitHub secrets
   * `RequireTelegramTap` = true (set false only if you want **every** alert traded without asking)
   * `GitHubRepo` = `alexanderintes16-sudo/hermys-bot`
   * `SymbolSuffix` = the ending your symbols have in Market Watch (e.g. `+`), or empty
   * `RiskPercent` = 1, `MaxLot` = 0.10
   Tick **Allow Algo Trading** in the Common tab → OK.
6. Make sure the **Algo Trading** button on the toolbar is green. A small hat icon on the chart's
   top-right corner means the robot is on.
7. Look at the **Toolbox → Experts** tab: you should see `HermysAutoTrader started`.

8. Turn on the button in the alerts: GitHub repo → **Settings → Secrets and variables → Actions →
   Variables** → New repository variable → Name `MT5_ROBOT`, Value `true`.

Leave MT5 open. If the PC sleeps or MT5 closes, the robot stops (alerts still arrive on Telegram).

## Safety locks (Inputs tab)
They only stop **new** trades; trades already open keep their Stop Loss and Take Profit.
* `MaxDailyLossPct` = 6: no new trades for the rest of the day once the robot is down 6% today.
* `StopBelowEquity` = 0 (off): set e.g. `70` on a $100 account and the robot stops for good if
  equity falls below $70, so the account can never be wiped out by the robot.
* `PauseAfterLosses` = 3 / `PauseHours` = 24: after 3 losses in a row it rests for a day.
* `MaxSpreadR` = 0.15: skips a trade when the spread is unusually wide (rollover, news).
* `RiskPercent` + `MaxLot`: a trade is only opened if 0.01 lot fits inside your risk. With a small
  balance, gold is usually skipped. That is the robot protecting you, not a bug.

## Good to know
* It only trades alerts the bot actually sends (your `ALERT_SYMBOLS`, timeframes and filters).
* Each alert is traded once. Old alerts (> 30 min) are skipped, and for FX it skips if price has
  already moved more than half the stop distance away from the alert.
* Backtested win rate is about 4 in 10 at 1:2. Expect losing streaks. **Demo only** until your own
  results over 30+ trades are positive. Educational tool, not financial advice.
