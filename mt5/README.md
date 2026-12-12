# 🤖 HermysAutoTrader: let MT5 place the bot's trades (demo first)

The phone MT5 app **cannot** run robots. This Expert Advisor (EA) runs inside **MT5 for Windows**:
on your own Windows PC that stays switched on, or on a Windows VPS (a rented cloud PC, about
$10–15/month; ask Vantage support whether they offer a free one). Trades it opens also show up in
your MT5 phone app, because it's the same account.

## What it does
* Every minute it reads the bot's public results file
  `https://raw.githubusercontent.com/<you>/<repo>/bot-data/tracker.json`.
* Each **new** Telegram alert (less than 30 minutes old) is opened at market with the same Stop
  Loss and Take Profit **distances**, measured from *your* MT5 price.
* Lot size = 1% of your balance at the Stop Loss (change `RiskPercent`), capped by `MaxLot`.
* At +1R it moves the Stop Loss to your entry (breakeven), like the 🔒 Telegram message says.
* It never needs your password, and it **refuses to run on a real-money account** unless you change
  `AllowRealAccount` to true. Keep it false.

## Setup (about 10 minutes, on the Windows PC/VPS)
1. Install **MT5 for Windows** from Vantage's website and log in to your **demo** account there.
2. In MT5: **File → Open Data Folder** → open `MQL5` → `Experts`. Copy `HermysAutoTrader.mq5` into it.
3. Back in MT5, in the **Navigator** panel right-click **Expert Advisors → Refresh**.
   (If it shows no icon, double-click the file to open MetaEditor and press **Compile** / F7.)
4. **Tools → Options → Expert Advisors**: tick **Allow algorithmic trading** and
   **Allow WebRequest for listed URL**, then add `https://raw.githubusercontent.com` → OK.
5. Open any chart (e.g. EURUSD H1), drag **HermysAutoTrader** onto it. In the **Inputs** tab check:
   * `GitHubRepo` = `alexanderintes16-sudo/hermys-bot`
   * `SymbolSuffix` = the ending your symbols have in Market Watch (e.g. `+`), or empty
   * `RiskPercent` = 1, `MaxLot` = 0.10
   Tick **Allow Algo Trading** in the Common tab → OK.
6. Make sure the **Algo Trading** button on the toolbar is green. A small hat icon on the chart's
   top-right corner means the robot is on.
7. Look at the **Toolbox → Experts** tab: you should see `HermysAutoTrader started`.

Leave MT5 open. If the PC sleeps or MT5 closes, the robot stops (alerts still arrive on Telegram).

## Good to know
* It only trades alerts the bot actually sends (your `ALERT_SYMBOLS`, timeframes and filters).
* Each alert is traded once. Old alerts (> 30 min) are skipped, and for FX it skips if price has
  already moved more than half the stop distance away from the alert.
* Backtested win rate is about 4 in 10 at 1:2. Expect losing streaks. **Demo only** until your own
  results over 30+ trades are positive. Educational tool, not financial advice.
