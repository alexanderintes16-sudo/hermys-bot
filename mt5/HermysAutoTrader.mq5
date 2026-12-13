//+------------------------------------------------------------------+
//| HermysAutoTrader.mq5                                             |
//| Places the hermys bot's Telegram alerts as real orders in MT5.   |
//|                                                                  |
//| How it works                                                     |
//|  * Every minute it checks Telegram for your "Place on MT5" taps   |
//|    and downloads the bot's tracker.json (bot-data branch).       |
//|  * An alert you tapped (younger than MaxAlertAgeMin) is opened at|
//|    market, with the same SL/TP DISTANCES as the alert, measured  |
//|    from YOUR MT5 price (so the gold futures proxy doesn't matter)|
//|  * Lot size = RiskPercent of your balance at the Stop Loss.      |
//|  * At +1R: closes half the trade and moves SL to entry.          |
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
//|   https://api.telegram.org                                       |
//+------------------------------------------------------------------+
#property copyright "hermys-bot (educational)"
#property version   "1.00"

#include <Trade/Trade.mqh>

input string GitHubRepo        = "alexanderintes16-sudo/hermys-bot"; // your GitHub user/repo
input string TelegramBotToken  = "";      // the same token as your GitHub secret (stays on this PC)
input string TelegramChatId    = "";      // the same chat id as your GitHub secret
input bool   RequireTelegramTap = true;   // true: only trade alerts you tapped "Place on MT5" on
input string SymbolSuffix      = "";      // e.g. "+" if Market Watch shows XAUUSD+
input double RiskPercent       = 1.0;     // % of balance lost if Stop Loss is hit
input double MaxLot            = 0.10;    // hard cap per trade
input int    MaxAlertAgeMin    = 45;      // ignore alerts older than this
input int    MaxOpenTrades     = 3;       // max robot trades open at once
input bool   MoveToBreakeven   = true;    // SL -> entry at +BreakevenAtR
input double BreakevenAtR      = 1.0;
input double PartialClosePct   = 50;      // % of the trade closed at +BreakevenAtR (0 = off). Backtest: more trades end in profit
input double MaxEntryDriftR    = 0.5;     // skip FX if price moved > this x SL from alert entry (not used for gold)
input bool   AllowRealAccount  = false;   // keep false: demo only
// ---- Safety locks (stop OPENING new trades; open trades keep their SL/TP) ----
input double MaxDailyLossPct   = 6.0;     // no new trades today once today's robot loss reaches this % of balance
input double StopBelowEquity   = 0;       // e.g. 70 on a $100 account: robot stops for good below this equity (0 = off)
input int    PauseAfterLosses  = 3;       // this many robot losses in a row -> pause new trades for PauseHours
input int    PauseHours        = 24;
input double MaxSpreadR        = 0.15;    // skip if the spread is more than this x the Stop Loss distance
input int    PollSeconds       = 60;
input long   MagicNumber       = 26121201;

CTrade trade;
datetime g_lastPoll = 0;

//+------------------------------------------------------------------+
int OnInit()
{
   long mode = AccountInfoInteger(ACCOUNT_TRADE_MODE);
   if(RequireTelegramTap && (TelegramBotToken == "" || TelegramChatId == ""))
   {
      Alert("HermysAutoTrader: fill in TelegramBotToken and TelegramChatId in the Inputs tab ",
            "(or set RequireTelegramTap=false to trade every alert).");
      return(INIT_PARAMETERS_INCORRECT);
   }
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

string DoneKey(const string id) { return StringSubstr("hermys_" + id, 0, 63); }
string TapKey(const string id)  { return StringSubstr("hermys_tap_" + id, 0, 63); }

//+------------------------------------------------------------------+
//| Telegram                                                          |
//+------------------------------------------------------------------+
string JsonEscape(string t)
{
   StringReplace(t, "\\", "\\\\");
   StringReplace(t, "\"", "\\\"");
   StringReplace(t, "\n", "\\n");
   return t;
}

bool TgCall(const string method, const string json, string &reply)
{
   string url = "https://api.telegram.org/bot" + TelegramBotToken + "/" + method;
   char post[], result[];
   string headers;
   StringToCharArray(json, post, 0, WHOLE_ARRAY, CP_UTF8);
   int n = ArraySize(post);
   if(n > 0 && post[n - 1] == 0) ArrayResize(post, n - 1);   // drop the trailing \0
   ResetLastError();
   int code = WebRequest("POST", url, "Content-Type: application/json\r\n", 10000, post, result, headers);
   if(code == -1)
   {
      Print("Telegram call failed (error ", GetLastError(), "). Add https://api.telegram.org in ",
            "Tools > Options > Expert Advisors > Allow WebRequest for listed URL.");
      return false;
   }
   reply = CharArrayToString(result, 0, WHOLE_ARRAY, CP_UTF8);
   if(code != 200) { Print("Telegram ", method, ": HTTP ", code); return false; }
   return true;
}

void TgSend(const string text)
{
   if(TelegramBotToken == "" || TelegramChatId == "") return;
   string r;
   TgCall("sendMessage", "{\"chat_id\":\"" + TelegramChatId + "\",\"text\":\"" + JsonEscape(text) + "\"}", r);
}

// Reads "Place on MT5" taps. No offset is sent, so the taps stay available
// for the GitHub bot, which records them in the journal on its next run.
void ReadTaps()
{
   string body;
   if(!TgCall("getUpdates", "{\"timeout\":0}", body)) return;
   string chatPat = "\"chat\":{\"id\":" + TelegramChatId + ",";
   string tapPat  = "\"data\":\"place|";
   int p = 0;
   while(true)
   {
      int u = StringFind(body, "{\"update_id\":", p);
      if(u < 0) break;
      int next = StringFind(body, "{\"update_id\":", u + 1);
      string upd = (next < 0) ? StringSubstr(body, u) : StringSubstr(body, u, next - u);
      p = u + 1;
      int d = StringFind(upd, tapPat);
      if(d < 0 || StringFind(upd, chatPat) < 0) continue;      // not a Place tap from your chat
      int s0 = d + StringLen(tapPat);
      int s1 = StringFind(upd, "\"", s0);
      if(s1 < 0) continue;
      string id = StringSubstr(upd, s0, s1 - s0);
      if(GlobalVariableCheck(TapKey(id)) || GlobalVariableCheck(DoneKey(id))) continue;
      GlobalVariableSet(TapKey(id), (double)TimeGMT());
      Print(id, ": you tapped Place on MT5");
      int c = StringFind(upd, "\"callback_query\":{\"id\":\"");
      if(c >= 0)
      {
         int c0 = c + StringLen("\"callback_query\":{\"id\":\"");
         int c1 = StringFind(upd, "\"", c0);
         string r;
         TgCall("answerCallbackQuery", "{\"callback_query_id\":\"" + StringSubstr(upd, c0, c1 - c0) +
                "\",\"text\":\"Placing on MT5...\"}", r);
      }
   }
}

//+------------------------------------------------------------------+
void Poll()
{
   if(RequireTelegramTap) ReadTaps();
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
//| Safety locks                                                      |
//+------------------------------------------------------------------+
bool TradingAllowed(string &why)
{
   double equity = AccountInfoDouble(ACCOUNT_EQUITY);
   if(StopBelowEquity > 0 && equity < StopBelowEquity)
   { why = "equity " + DoubleToString(equity, 2) + " is below your StopBelowEquity floor"; return false; }

   // Robot results today (closed deals) + its open trades' floating P/L
   datetime now = TimeCurrent();
   MqlDateTime t; TimeToStruct(now, t); t.hour = 0; t.min = 0; t.sec = 0;
   datetime dayStart = StructToTime(t);
   double today = 0, closedToday = 0;
   if(HistorySelect(dayStart, now))
      for(int i = HistoryDealsTotal() - 1; i >= 0; i--)
      {
         ulong d = HistoryDealGetTicket(i);
         if(HistoryDealGetInteger(d, DEAL_MAGIC) != MagicNumber) continue;
         closedToday += HistoryDealGetDouble(d, DEAL_PROFIT) + HistoryDealGetDouble(d, DEAL_SWAP) +
                        HistoryDealGetDouble(d, DEAL_COMMISSION);
      }
   today = closedToday;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
      if(PositionGetTicket(i) > 0 && PositionGetInteger(POSITION_MAGIC) == MagicNumber)
         today += PositionGetDouble(POSITION_PROFIT);
   double startBal = AccountInfoDouble(ACCOUNT_BALANCE) - closedToday;   // balance at the start of today
   if(MaxDailyLossPct > 0 && today < 0 && -today >= startBal * MaxDailyLossPct / 100.0)
   { why = "today's robot loss already reached " + DoubleToString(MaxDailyLossPct, 1) + "% (daily limit)"; return false; }

   // Losing streak pause
   if(PauseAfterLosses > 0 && HistorySelect(now - 30 * 86400, now))
   {
      int streak = 0; datetime lastLoss = 0;
      for(int i = HistoryDealsTotal() - 1; i >= 0; i--)
      {
         ulong d = HistoryDealGetTicket(i);
         if(HistoryDealGetInteger(d, DEAL_MAGIC) != MagicNumber) continue;
         if(HistoryDealGetInteger(d, DEAL_ENTRY) != DEAL_ENTRY_OUT) continue;
         double pl = HistoryDealGetDouble(d, DEAL_PROFIT);
         if(pl < 0) { streak++; if(lastLoss == 0) lastLoss = (datetime)HistoryDealGetInteger(d, DEAL_TIME); }
         else if(pl > 0) break;
      }
      if(streak >= PauseAfterLosses && now - lastLoss < PauseHours * 3600)
      { why = IntegerToString(streak) + " losses in a row, pausing until " +
              TimeToString(lastLoss + PauseHours * 3600, TIME_DATE | TIME_MINUTES) + " (server time)"; return false; }
   }
   return true;
}

//+------------------------------------------------------------------+
void HandleAlert(const string obj)
{
   string id = JsonStr(obj, "id");
   if(id == "" || GlobalVariableCheck(DoneKey(id))) return;
   if(RequireTelegramTap && !GlobalVariableCheck(TapKey(id))) return;   // not tapped (yet)

   datetime opened = IsoToTime(JsonStr(obj, "opened_utc"));
   int ageMin = (int)((TimeGMT() - opened) / 60);
   if(opened == 0 || ageMin > MaxAlertAgeMin)
   {
      GlobalVariableSet(DoneKey(id), 0);   // too old: never trade it
      Skip(id, "the alert is " + IntegerToString(ageMin) + " min old");
      return;
   }
   string why = "";
   if(!TradingAllowed(why)) { GlobalVariableSet(DoneKey(id), 0); Skip(id, why); return; }
   if(RobotPositions() >= MaxOpenTrades) { GlobalVariableSet(DoneKey(id), 0); Skip(id, "you already have " + IntegerToString(MaxOpenTrades) + " robot trades open"); return; }

   string base = JsonStr(obj, "symbol");
   string sym  = base + SymbolSuffix;
   string dir  = JsonStr(obj, "direction");
   double entry = JsonNum(obj, "entry");
   double slDist = MathAbs(entry - JsonNum(obj, "stop_loss"));
   double tpDist = MathAbs(JsonNum(obj, "take_profit") - entry);
   if(slDist <= 0 || tpDist <= 0 || (dir != "BUY" && dir != "SELL")) return;

   if(!SymbolSelect(sym, true)) { GlobalVariableSet(DoneKey(id), 0); Skip(id, "symbol " + sym + " not found in MT5 (check SymbolSuffix)"); return; }

   MqlTick tk;
   if(!SymbolInfoTick(sym, tk)) return;
   bool buy = (dir == "BUY");
   double price = buy ? tk.ask : tk.bid;

   // Gold uses a futures proxy on Yahoo, so its alert entry is not comparable to MT5's price.
   if(StringFind(base, "XAU") < 0 && MathAbs(price - entry) > MaxEntryDriftR * slDist)
   {
      GlobalVariableSet(DoneKey(id), 0);
      Skip(id, "price already moved too far from the alert entry");
      return;
   }

   if(MaxSpreadR > 0 && (tk.ask - tk.bid) > MaxSpreadR * slDist)
   { GlobalVariableSet(DoneKey(id), 0); Skip(id, "the spread is too wide right now"); return; }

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
      Skip(id, "even the smallest lot risks more than " + DoubleToString(RiskPercent, 1) + "% of your balance");
      return;
   }
   lots = NormalizeDouble(MathMin(lots, vmax), 2);

   trade.SetTypeFillingBySymbol(sym);
   string comment = StringSubstr(id, 0, 31);
   bool ok = buy ? trade.Buy(lots, sym, 0, sl, tp, comment) : trade.Sell(lots, sym, 0, sl, tp, comment);
   if(ok && (trade.ResultRetcode() == TRADE_RETCODE_DONE || trade.ResultRetcode() == TRADE_RETCODE_PLACED))
   {
      GlobalVariableSet(DoneKey(id), (double)trade.ResultOrder());
      string msg = StringFormat("Placed on MT5: %s %s %.2f lots at %s | SL %s | TP %s", dir, sym, lots,
                                DoubleToString(trade.ResultPrice() > 0 ? trade.ResultPrice() : price, digits),
                                DoubleToString(sl, digits), DoubleToString(tp, digits));
      Print(id, ": ", msg);
      TgSend("🤖 " + msg);
   }
   else
   {
      Print(id, ": order failed, retcode ", trade.ResultRetcode(), " ", trade.ResultRetcodeDescription(),
            ". Will retry next minute while the alert is fresh.");
      if(!GlobalVariableCheck(DoneKey(id) + "_f"))
      {
         GlobalVariableSet(StringSubstr(DoneKey(id) + "_f", 0, 63), 0);
         TgSend("🤖 MT5 refused the order for " + sym + ": " + trade.ResultRetcodeDescription() +
                ". The robot will keep trying for a few minutes.");
      }
   }
}

void Skip(const string id, const string why)
{
   Print(id, ": not placed, ", why);
   if(RequireTelegramTap) TgSend("🤖 Not placed: " + why + ". (" + id + ")");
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
      string note = "";
      string pcKey = "hermys_pc_" + IntegerToString((long)ticket);
      if(PartialClosePct > 0 && !GlobalVariableCheck(pcKey))
      {
         GlobalVariableSet(pcKey, 1);      // only ever split a trade once
         double vol  = PositionGetDouble(POSITION_VOLUME);
         double step = SymbolInfoDouble(sym, SYMBOL_VOLUME_STEP);
         double vmin = SymbolInfoDouble(sym, SYMBOL_VOLUME_MIN);
         double part = MathFloor(vol * PartialClosePct / 100.0 / step) * step;
         if(part >= vmin && vol - part >= vmin)
         {
            if(trade.PositionClosePartial(ticket, NormalizeDouble(part, 2)))
               note = StringFormat("closed %.2f lots in profit, ", part);
            if(!PositionSelectByTicket(ticket)) continue;   // fully closed
            tp = PositionGetDouble(POSITION_TP);
         }
      }
      if(trade.PositionModify(ticket, NormalizeDouble(open, digits), tp))
      {
         Print(sym, ": ", note, "Stop Loss moved to breakeven ", DoubleToString(open, digits));
         TgSend("🔒 " + sym + " is +1R: " + note + "Stop Loss moved to your entry " + DoubleToString(open, digits));
      }
   }
}
//+------------------------------------------------------------------+
