//+------------------------------------------------------------------+
//| HermysAutoTrader.mq5                                             |
//| Places the hermys bot's Telegram alerts as real orders in MT5.   |
//|                                                                  |
//| How it works                                                     |
//|  * Every minute it downloads the bot's tracker.json from your    |
//|    GitHub repo (bot-data branch).                                |
//|  * Any NEW alert (younger than MaxAlertAgeMin) is opened at      |
//|    market, with the same SL/TP DISTANCES as the alert, measured  |
//|    from YOUR MT5 price (so the gold futures proxy doesn't matter)|
//|  * Lot size = RiskPercent of your balance at the Stop Loss.      |
//|  * Optional: moves SL to entry once the trade is +1R.            |
//|                                                                  |
//| Safety                                                           |
//|  * Runs on DEMO accounts only unless AllowRealAccount = true.    |
//|  * Never reads or sends your password; it only downloads a       |
//|    public JSON file. Each alert is traded at most once.          |
//|  * Educational tool, not financial advice.                       |
//|                                                                  |
//| Setup: Tools > Options > Expert Advisors > tick "Allow algorithmic|
//| trading" and "Allow WebRequest for listed URL", then add         |
//|   https://raw.githubusercontent.com                              |
//+------------------------------------------------------------------+
#property copyright "hermys-bot (educational)"
#property version   "1.00"

#include <Trade/Trade.mqh>

input string GitHubRepo        = "alexanderintes16-sudo/hermys-bot"; // your GitHub user/repo
input string SymbolSuffix      = "";      // e.g. "+" if Market Watch shows XAUUSD+
input double RiskPercent       = 1.0;     // % of balance lost if Stop Loss is hit
input double MaxLot            = 0.10;    // hard cap per trade
input int    MaxAlertAgeMin    = 30;      // ignore alerts older than this
input int    MaxOpenTrades     = 3;       // max robot trades open at once
input bool   MoveToBreakeven   = true;    // SL -> entry at +BreakevenAtR
input double BreakevenAtR      = 1.0;
input double MaxEntryDriftR    = 0.5;     // skip FX if price moved > this x SL from alert entry (not used for gold)
input bool   AllowRealAccount  = false;   // keep false: demo only
input int    PollSeconds       = 60;
input long   MagicNumber       = 26121201;

CTrade trade;
datetime g_lastPoll = 0;

//+------------------------------------------------------------------+
int OnInit()
{
   long mode = AccountInfoInteger(ACCOUNT_TRADE_MODE);
   if(mode != ACCOUNT_TRADE_MODE_DEMO && !AllowRealAccount)
   {
      Alert("HermysAutoTrader: this is not a DEMO account. The robot is switched off. ",
            "Set AllowRealAccount=true only if you really mean it.");
      return(INIT_FAILED);
   }
   trade.SetExpertMagicNumber(MagicNumber);
   trade.SetDeviationInPoints(50);
   EventSetTimer(MathMax(15, PollSeconds));
   Print("HermysAutoTrader started. Reading https://raw.githubusercontent.com/", GitHubRepo,
         "/bot-data/tracker.json every ", PollSeconds, "s");
   Poll();
   return(INIT_SUCCEEDED);
}

void OnDeinit(const int reason) { EventKillTimer(); }
void OnTimer()                  { Poll(); }
void OnTick()                   { if(MoveToBreakeven) ManageBreakeven(); }

//+------------------------------------------------------------------+
//| Tiny JSON helpers (tracker.json objects are flat)                |
//+------------------------------------------------------------------+
string JsonStr(const string obj, const string key)
{
   string pat = "\"" + key + "\":";
   int p = StringFind(obj, pat);
   if(p < 0) return "";
   p += StringLen(pat);
   while(p < StringLen(obj) && StringGetCharacter(obj, p) == ' ') p++;
   if(StringGetCharacter(obj, p) == '"')
   {
      int e = StringFind(obj, "\"", p + 1);
      return (e < 0) ? "" : StringSubstr(obj, p + 1, e - p - 1);
   }
   int e = p;
   while(e < StringLen(obj))
   {
      ushort c = StringGetCharacter(obj, e);
      if(c == ',' || c == '}' || c == '\n' || c == '\r') break;
      e++;
   }
   string v = StringSubstr(obj, p, e - p);
   StringTrimLeft(v); StringTrimRight(v);
   return v;
}

double JsonNum(const string obj, const string key) { return StringToDouble(JsonStr(obj, key)); }

// "2026-12-12T15:34:10.123+00:00" -> datetime (UTC)
datetime IsoToTime(string iso)
{
   if(StringLen(iso) < 19) return 0;
   string s = StringSubstr(iso, 0, 19);
   StringReplace(s, "-", ".");
   StringReplace(s, "T", " ");
   return StringToTime(s);
}

//+------------------------------------------------------------------+
bool Download(string &body)
{
   string url = "https://raw.githubusercontent.com/" + GitHubRepo + "/bot-data/tracker.json?t=" +
                IntegerToString((long)TimeGMT());
   char post[], result[];
   string headers;
   ResetLastError();
   int code = WebRequest("GET", url, "", 10000, post, result, headers);
   if(code == -1)
   {
      Print("Download failed (error ", GetLastError(), "). Add https://raw.githubusercontent.com in ",
            "Tools > Options > Expert Advisors > Allow WebRequest for listed URL.");
      return false;
   }
   if(code != 200) { Print("Download failed: HTTP ", code); return false; }
   body = CharArrayToString(result, 0, WHOLE_ARRAY, CP_UTF8);
   return true;
}

int RobotPositions()
{
   int n = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
      if(PositionGetTicket(i) > 0 && PositionGetInteger(POSITION_MAGIC) == MagicNumber) n++;
   return n;
}

string DoneKey(const string id)
{
   string k = "hermys_" + id;
   return StringSubstr(k, 0, 63);
}

//+------------------------------------------------------------------+
void Poll()
{
   string body;
   if(!Download(body)) return;
   int start = StringFind(body, "\"open\"");
   if(start < 0) return;
   int arr = StringFind(body, "[", start);
   int arrEnd = StringFind(body, "]", arr);
   if(arr < 0 || arrEnd < 0) return;

   int p = arr;
   while(true)
   {
      int ob = StringFind(body, "{", p);
      if(ob < 0 || ob > arrEnd) break;
      int cb = StringFind(body, "}", ob);
      if(cb < 0) break;
      HandleAlert(StringSubstr(body, ob, cb - ob + 1));
      p = cb + 1;
   }
}

//+------------------------------------------------------------------+
void HandleAlert(const string obj)
{
   string id = JsonStr(obj, "id");
   if(id == "" || GlobalVariableCheck(DoneKey(id))) return;

   datetime opened = IsoToTime(JsonStr(obj, "opened_utc"));
   int ageMin = (int)((TimeGMT() - opened) / 60);
   if(opened == 0 || ageMin > MaxAlertAgeMin)
   {
      GlobalVariableSet(DoneKey(id), 0);   // too old: never trade it
      Print(id, ": skipped, alert is ", ageMin, " min old");
      return;
   }
   if(RobotPositions() >= MaxOpenTrades) { Print(id, ": waiting, max open trades reached"); return; }

   string base = JsonStr(obj, "symbol");
   string sym  = base + SymbolSuffix;
   string dir  = JsonStr(obj, "direction");
   double entry = JsonNum(obj, "entry");
   double slDist = MathAbs(entry - JsonNum(obj, "stop_loss"));
   double tpDist = MathAbs(JsonNum(obj, "take_profit") - entry);
   if(slDist <= 0 || tpDist <= 0 || (dir != "BUY" && dir != "SELL")) return;

   if(!SymbolSelect(sym, true)) { Print(id, ": symbol ", sym, " not found. Check SymbolSuffix."); GlobalVariableSet(DoneKey(id), 0); return; }

   MqlTick tk;
   if(!SymbolInfoTick(sym, tk)) return;
   bool buy = (dir == "BUY");
   double price = buy ? tk.ask : tk.bid;

   // Gold uses a futures proxy on Yahoo, so its alert entry is not comparable to MT5's price.
   if(StringFind(base, "XAU") < 0 && MathAbs(price - entry) > MaxEntryDriftR * slDist)
   {
      GlobalVariableSet(DoneKey(id), 0);
      Print(id, ": skipped, price already moved too far from the alert entry");
      return;
   }

   int digits = (int)SymbolInfoInteger(sym, SYMBOL_DIGITS);
   double sl = NormalizeDouble(buy ? price - slDist : price + slDist, digits);
   double tp = NormalizeDouble(buy ? price + tpDist : price - tpDist, digits);

   // Lot size from risk %
   double riskMoney = AccountInfoDouble(ACCOUNT_BALANCE) * RiskPercent / 100.0;
   double lossPerLot = 0;
   if(!OrderCalcProfit(buy ? ORDER_TYPE_BUY : ORDER_TYPE_SELL, sym, 1.0, price, sl, lossPerLot) || lossPerLot == 0)
   { Print(id, ": could not work out the lot size"); return; }
   double step = SymbolInfoDouble(sym, SYMBOL_VOLUME_STEP);
   double vmin = SymbolInfoDouble(sym, SYMBOL_VOLUME_MIN);
   double vmax = MathMin(SymbolInfoDouble(sym, SYMBOL_VOLUME_MAX), MaxLot);
   double lots = MathFloor((riskMoney / MathAbs(lossPerLot)) / step) * step;
   if(lots < vmin)
   {
      GlobalVariableSet(DoneKey(id), 0);
      Print(id, ": skipped, even the smallest lot (", vmin, ") risks more than ", RiskPercent, "%");
      return;
   }
   lots = NormalizeDouble(MathMin(lots, vmax), 2);

   trade.SetTypeFillingBySymbol(sym);
   string comment = StringSubstr(id, 0, 31);
   bool ok = buy ? trade.Buy(lots, sym, 0, sl, tp, comment) : trade.Sell(lots, sym, 0, sl, tp, comment);
   if(ok && (trade.ResultRetcode() == TRADE_RETCODE_DONE || trade.ResultRetcode() == TRADE_RETCODE_PLACED))
   {
      GlobalVariableSet(DoneKey(id), (double)trade.ResultOrder());
      PrintFormat("%s: opened %s %.2f %s  SL %s  TP %s", id, dir, lots, sym,
                  DoubleToString(sl, digits), DoubleToString(tp, digits));
   }
   else
      Print(id, ": order failed, retcode ", trade.ResultRetcode(), " ", trade.ResultRetcodeDescription(),
            ". Will retry next minute while the alert is fresh.");
}

//+------------------------------------------------------------------+
void ManageBreakeven()
{
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0 || PositionGetInteger(POSITION_MAGIC) != MagicNumber) continue;
      string sym  = PositionGetString(POSITION_SYMBOL);
      double open = PositionGetDouble(POSITION_PRICE_OPEN);
      double sl   = PositionGetDouble(POSITION_SL);
      double tp   = PositionGetDouble(POSITION_TP);
      double cur  = PositionGetDouble(POSITION_PRICE_CURRENT);
      bool buy    = PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY;
      if(sl == 0) continue;
      double risk = MathAbs(open - sl);
      if(risk < SymbolInfoDouble(sym, SYMBOL_POINT)) continue;   // already at breakeven
      bool reached = buy ? (cur - open >= BreakevenAtR * risk) : (open - cur >= BreakevenAtR * risk);
      if(!reached) continue;
      int digits = (int)SymbolInfoInteger(sym, SYMBOL_DIGITS);
      if(trade.PositionModify(ticket, NormalizeDouble(open, digits), tp))
         Print(sym, ": Stop Loss moved to breakeven ", DoubleToString(open, digits));
   }
}
//+------------------------------------------------------------------+
