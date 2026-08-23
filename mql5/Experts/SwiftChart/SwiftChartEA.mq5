//+------------------------------------------------------------------+
//|                                                  SwiftChartEA.mq5 |
//|                 SwiftChart MQL5 Expert Advisor for MetaTrader 5   |
//+------------------------------------------------------------------+
#property copyright "SwiftChart"
#property link      "https://swiftchart.app"
#property version   "1.000"
#property strict

#include <Trade/Trade.mqh>

input string InpApiBaseUrl = "http://127.0.0.1:8000";
input string InpEaApiKey = "dev-ea-key";
input int    InpPollIntervalSeconds = 5;
input bool   InpEnableAutoTrading = false;
input bool   InpEnableBreakEven = true;
input bool   InpEnableTrailingStop = true;
input bool   InpEnablePartialTP = true;
input bool   InpDebugMode = false;

#define SWIFTCHART_EA_VERSION "1.000"
#define SWIFTCHART_MAGIC 860145
#define HTTP_TIMEOUT_MS 10000
#define BACKEND_FAILURES_BEFORE_DOWN 3
#define BACKEND_STATUS_LOG_THROTTLE_SECONDS 120

struct SwiftChartSignal
{
   string trade_id;
   string symbol;
   string side;
   string timeframe;
   double entry;
   double stop_loss;
   double tp1;
   double tp2;
   double confidence;
   double risk_percent;
   double lot_size;
   datetime timestamp;
};

struct SwiftChartConfig
{
   int poll_interval_seconds;
   int idle_poll_interval_seconds;
   int error_retry_interval_seconds;
   int active_poll_interval_seconds;
   int max_signals_per_poll;
   double maximum_spread_pips;
   double break_even_trigger_percent;
   double break_even_buffer_pips;
   double partial_close_percent;
   double trailing_distance_pips;
   double minimum_lot;
   double maximum_lot;
};

struct ManagedTrade
{
   string trade_id;
   string symbol;
   ulong ticket;
   ENUM_POSITION_TYPE type;
   double entry;
   double stop_loss;
   double tp1;
   double tp2;
   double initial_volume;
   bool break_even_reported;
   bool partial_reported;
   bool trailing_active;
};

class Logger
{
private:
   bool m_debug;

public:
   void Init(const bool debug_mode)
   {
      m_debug = debug_mode;
   }

   void Info(const string message)
   {
      Print("[SwiftChartEA] ", message);
   }

   void Debug(const string message)
   {
      if(m_debug)
         Print("[SwiftChartEA][DEBUG] ", message);
   }

   void Error(const string message)
   {
      Print("[SwiftChartEA][ERROR] ", message);
   }
};

Logger g_log;

string TrimTrailingSlash(string value)
{
   while(StringLen(value) > 0 && StringSubstr(value, StringLen(value) - 1, 1) == "/")
      value = StringSubstr(value, 0, StringLen(value) - 1);
   return value;
}

string TrimWhitespace(string value)
{
   int start = 0;
   int end = StringLen(value) - 1;
   while(start <= end)
   {
      ushort ch = StringGetCharacter(value, start);
      if(ch != 32 && ch != 9 && ch != 10 && ch != 13)
         break;
      start++;
   }
   while(end >= start)
   {
      ushort ch = StringGetCharacter(value, end);
      if(ch != 32 && ch != 9 && ch != 10 && ch != 13)
         break;
      end--;
   }
   if(end < start)
      return "";
   return StringSubstr(value, start, end - start + 1);
}

string NormalizeBaseUrl(string value)
{
   value = TrimWhitespace(value);
   value = TrimTrailingSlash(value);
   if(value == "")
      return "";
   if(StringFind(value, "://") < 0)
      value = "http://" + value;
   return value;
}

string ULongToStringValue(const ulong value)
{
   return StringFormat("%I64u", value);
}

int ClampInt(const int value, const int minimum, const int maximum)
{
   if(value < minimum)
      return minimum;
   if(value > maximum)
      return maximum;
   return value;
}

string HttpStatusDescription(const int code)
{
   if(code == 200)
      return "OK";
   if(code == 400)
      return "Bad Request";
   if(code == 401)
      return "Unauthorized - missing or invalid EA API key.";
   if(code == 403)
      return "Forbidden - EA API key does not match backend EA_API_KEY.";
   if(code == 404)
      return "Not Found - check the backend URL and /api/ea/config route.";
   if(code == 429)
      return "Rate Limited - backend rejected too many requests.";
   if(code >= 500 && code < 600)
      return "Backend server error.";
   if(code == 1001)
      return "Non-standard HTTP 1001 from MT5/Wine/network layer. Check that API Base URL includes http:// and that MT5 WebRequest whitelist uses the exact same base URL.";
   if(code == 1003)
      return "Transient MT5/Wine transport status 1003. The EA will retry automatically.";
   return "Unexpected HTTP status.";
}

bool IsTransientTransportStatus(const int code)
{
   return code == 1001 || code == 1003;
}

string WebRequestErrorDescription(const int error_code)
{
   if(error_code == 4014)
      return "WebRequest URL is not allowed in MT5 options.";
   if(error_code == 5200)
      return "Invalid URL.";
   if(error_code == 5201)
      return "Connection failed.";
   if(error_code == 5202)
      return "Request timed out.";
   if(error_code == 5203)
      return "HTTP request failed.";
   return "MT5 WebRequest failed.";
}

string JsonEscape(string value)
{
   StringReplace(value, "\\", "\\\\");
   StringReplace(value, "\"", "\\\"");
   StringReplace(value, "\r", "\\r");
   StringReplace(value, "\n", "\\n");
   return value;
}

string JsonString(const string key, const string value)
{
   return "\"" + key + "\":\"" + JsonEscape(value) + "\"";
}

string JsonNumber(const string key, const double value, const int digits = 8)
{
   return "\"" + key + "\":" + DoubleToString(value, digits);
}

string JsonBool(const string key, const bool value)
{
   return "\"" + key + "\":" + (value ? "true" : "false");
}

int FindMatchingBrace(const string text, const int start)
{
   int depth = 0;
   bool in_string = false;
   bool escaped = false;
   for(int i = start; i < StringLen(text); i++)
   {
      string ch = StringSubstr(text, i, 1);
      if(in_string)
      {
         if(escaped)
            escaped = false;
         else if(ch == "\\")
            escaped = true;
         else if(ch == "\"")
            in_string = false;
         continue;
      }
      if(ch == "\"")
         in_string = true;
      else if(ch == "{")
         depth++;
      else if(ch == "}")
      {
         depth--;
         if(depth == 0)
            return i;
      }
   }
   return -1;
}

string JsonObjectByKey(const string json, const string key)
{
   string needle = "\"" + key + "\":";
   int pos = StringFind(json, needle);
   if(pos < 0)
      return "";
   int start = StringFind(json, "{", pos + StringLen(needle));
   if(start < 0)
      return "";
   int end = FindMatchingBrace(json, start);
   if(end < 0)
      return "";
   return StringSubstr(json, start, end - start + 1);
}

string JsonRawValue(const string json, const string key)
{
   string needle = "\"" + key + "\":";
   int pos = StringFind(json, needle);
   if(pos < 0)
      return "";
   int start = pos + StringLen(needle);
   while(start < StringLen(json))
   {
      string ch = StringSubstr(json, start, 1);
      if(ch != " " && ch != "\t" && ch != "\r" && ch != "\n")
         break;
      start++;
   }

   bool in_string = false;
   bool escaped = false;
   int depth = 0;
   for(int i = start; i < StringLen(json); i++)
   {
      string ch = StringSubstr(json, i, 1);
      if(in_string)
      {
         if(escaped)
            escaped = false;
         else if(ch == "\\")
            escaped = true;
         else if(ch == "\"")
            in_string = false;
         continue;
      }
      if(ch == "\"")
      {
         in_string = true;
         continue;
      }
      if(ch == "{" || ch == "[")
         depth++;
      if(ch == "}" || ch == "]")
         depth--;
      if(depth <= 0 && (ch == "," || ch == "}"))
         return StringSubstr(json, start, i - start);
   }
   return StringSubstr(json, start);
}

string JsonGetString(const string json, const string key, const string fallback = "")
{
   string raw = JsonRawValue(json, key);
   raw = TrimWhitespace(raw);
   if(StringLen(raw) < 2 || StringSubstr(raw, 0, 1) != "\"")
      return fallback;
   string value = StringSubstr(raw, 1, StringLen(raw) - 2);
   StringReplace(value, "\\\"", "\"");
   StringReplace(value, "\\\\", "\\");
   return value;
}

double JsonGetDouble(const string json, const string key, const double fallback = 0.0)
{
   string raw = JsonRawValue(json, key);
   raw = TrimWhitespace(raw);
   if(raw == "" || raw == "null")
      return fallback;
   return StringToDouble(raw);
}

int JsonGetInt(const string json, const string key, const int fallback = 0)
{
   string raw = JsonRawValue(json, key);
   raw = TrimWhitespace(raw);
   if(raw == "" || raw == "null")
      return fallback;
   return (int)StringToInteger(raw);
}

class ApiClient
{
private:
   string m_base_url;
   string m_api_key;
   int m_timeout_ms;
   string m_last_error;

   bool Request(const string method, const string path, const string body, string &response, int &status_code, const bool log_errors = true)
   {
      response = "";
      status_code = 0;
      m_last_error = "";

      string url = m_base_url + path;
      string headers = "Accept: application/json\r\nContent-Type: application/json\r\nConnection: close\r\nX-SwiftChart-EA-Key: " + m_api_key + "\r\n";
      char data[];
      char result[];
      string result_headers;

      if(body != "")
      {
         int len = StringToCharArray(body, data, 0, WHOLE_ARRAY, CP_UTF8);
         if(len > 0)
            ArrayResize(data, len - 1);
      }
      else
      {
         ArrayResize(data, 0);
      }

      bool verbose = log_errors || (InpDebugMode && path == "/api/ea/config");
      if(verbose)
      {
         g_log.Info("EA request: " + method + " " + url +
                    " api_key_present=" + (StringLen(m_api_key) > 0 ? "true" : "false") +
                    " body_bytes=" + IntegerToString(ArraySize(data)));
      }

      ResetLastError();
      int code = WebRequest(method, url, headers, m_timeout_ms, data, result, result_headers);
      status_code = code;
      if(code == -1)
      {
         int error_code = GetLastError();
         m_last_error = WebRequestErrorDescription(error_code) +
                        " MT5 error=" + IntegerToString(error_code) +
                        " url=" + url +
                        " response_headers=" + result_headers;
         if(log_errors)
         {
            g_log.Error(m_last_error);
            if(error_code == 4014)
               g_log.Error("Add the exact API base URL to MT5: Tools > Options > Expert Advisors > Allow WebRequest for listed URL. Example: " + m_base_url);
         }
         return false;
      }

      response = CharArrayToString(result, 0, WHOLE_ARRAY, CP_UTF8);
      if(verbose || (log_errors && IsTransientTransportStatus(code)))
      {
         g_log.Info("EA response: status=" + IntegerToString(code) +
                    " " + HttpStatusDescription(code) +
                    " body=" + response);
         g_log.Debug("EA response headers: " + result_headers);
      }
      if(code < 200 || code >= 300)
      {
         m_last_error = "HTTP status=" + IntegerToString(code) +
                        " " + HttpStatusDescription(code) +
                        " body=" + response +
                        " response_headers=" + result_headers;
         if(log_errors)
            g_log.Error(m_last_error);
         return false;
      }
      return true;
   }

public:
   void Init(const string base_url, const string api_key, const int timeout_ms)
   {
      m_base_url = NormalizeBaseUrl(base_url);
      m_api_key = TrimWhitespace(api_key);
      m_timeout_ms = timeout_ms;
      m_last_error = "";
      g_log.Info("EA API base URL: " + m_base_url);
   }

   string LastErrorMessage()
   {
      return m_last_error;
   }

   bool GetConfig(string &response, int &status_code)
   {
      return Request("GET", "/api/ea/config", "", response, status_code);
   }

   bool GetPendingSignals(string &response, int &status_code)
   {
      return Request("GET", "/api/ea/pending-signals", "", response, status_code, false);
   }

   bool PostTradeUpdate(const string body, string &response, int &status_code)
   {
      return Request("POST", "/api/ea/trade-update", body, response, status_code);
   }

   bool PostHeartbeat(const string body, string &response, int &status_code)
   {
      return Request("POST", "/api/ea/heartbeat", body, response, status_code, false);
   }
};

class ConfigManager
{
private:
   SwiftChartConfig m_config;

public:
   void Defaults()
   {
      m_config.poll_interval_seconds = (InpPollIntervalSeconds > 1 ? InpPollIntervalSeconds : 1);
      m_config.idle_poll_interval_seconds = ClampInt(m_config.poll_interval_seconds, 15, 30);
      m_config.error_retry_interval_seconds = ClampInt(m_config.poll_interval_seconds, 10, 15);
      m_config.active_poll_interval_seconds = m_config.poll_interval_seconds;
      m_config.max_signals_per_poll = 20;
      m_config.maximum_spread_pips = 2.5;
      m_config.break_even_trigger_percent = 0.65;
      m_config.break_even_buffer_pips = 1.0;
      m_config.partial_close_percent = 50.0;
      m_config.trailing_distance_pips = 15.0;
      m_config.minimum_lot = 0.01;
      m_config.maximum_lot = 5.0;
   }

   bool Load(ApiClient &api)
   {
      Defaults();
      string response;
      int status = 0;
      if(!api.GetConfig(response, status))
      {
         g_log.Error("Could not load EA config from SwiftChart: " + api.LastErrorMessage());
         return false;
      }

      string risk = JsonObjectByKey(response, "risk");
      m_config.poll_interval_seconds = JsonGetInt(response, "poll_interval_seconds", m_config.poll_interval_seconds);
      m_config.idle_poll_interval_seconds = JsonGetInt(response, "idle_poll_interval_seconds", m_config.idle_poll_interval_seconds);
      m_config.error_retry_interval_seconds = JsonGetInt(response, "error_retry_interval_seconds", m_config.error_retry_interval_seconds);
      m_config.active_poll_interval_seconds = JsonGetInt(response, "active_poll_interval_seconds", m_config.active_poll_interval_seconds);
      m_config.idle_poll_interval_seconds = ClampInt(m_config.idle_poll_interval_seconds, 15, 30);
      m_config.error_retry_interval_seconds = ClampInt(m_config.error_retry_interval_seconds, 10, 15);
      m_config.active_poll_interval_seconds = ClampInt(m_config.active_poll_interval_seconds, 1, 300);
      m_config.max_signals_per_poll = JsonGetInt(response, "max_signals_per_poll", m_config.max_signals_per_poll);
      if(risk != "")
      {
         m_config.maximum_spread_pips = JsonGetDouble(risk, "maximum_spread_pips", m_config.maximum_spread_pips);
         m_config.break_even_trigger_percent = JsonGetDouble(risk, "break_even_trigger_percent", m_config.break_even_trigger_percent);
         m_config.break_even_buffer_pips = JsonGetDouble(risk, "break_even_buffer_pips", m_config.break_even_buffer_pips);
         m_config.partial_close_percent = JsonGetDouble(risk, "partial_close_percent", m_config.partial_close_percent);
         m_config.trailing_distance_pips = JsonGetDouble(risk, "trailing_distance_pips", m_config.trailing_distance_pips);
         m_config.minimum_lot = JsonGetDouble(risk, "minimum_lot", m_config.minimum_lot);
         m_config.maximum_lot = JsonGetDouble(risk, "maximum_lot", m_config.maximum_lot);
      }

      g_log.Info("Config loaded: poll=" + IntegerToString(m_config.poll_interval_seconds) +
                 "s idle=" + IntegerToString(m_config.idle_poll_interval_seconds) +
                 "s retry=" + IntegerToString(m_config.error_retry_interval_seconds) +
                 "s active=" + IntegerToString(m_config.active_poll_interval_seconds) +
                 "s maxSpread=" + DoubleToString(m_config.maximum_spread_pips, 2) +
                 " BE=" + DoubleToString(m_config.break_even_trigger_percent, 2) +
                 " trail=" + DoubleToString(m_config.trailing_distance_pips, 1) + " pips");
      return true;
   }

   SwiftChartConfig Get()
   {
      return m_config;
   }
};

class RiskManager
{
private:
   SwiftChartConfig m_config;

   double PipSize(const string symbol)
   {
      int digits = (int)SymbolInfoInteger(symbol, SYMBOL_DIGITS);
      double point = SymbolInfoDouble(symbol, SYMBOL_POINT);
      if(digits == 3 || digits == 5)
         return point * 10.0;
      return point;
   }

public:
   void Init(const SwiftChartConfig &config)
   {
      m_config = config;
   }

   bool ValidateSignal(const SwiftChartSignal &signal, string &reason)
   {
      reason = "";
      if(signal.trade_id == "")
      {
         reason = "Missing trade ID.";
         return false;
      }
      if(signal.symbol == "")
      {
         reason = "Missing symbol.";
         return false;
      }
      if(signal.side != "BUY" && signal.side != "SELL")
      {
         reason = "Invalid side.";
         return false;
      }
      if(signal.stop_loss <= 0 || signal.tp1 <= 0)
      {
         reason = "Missing stop loss or take profit.";
         return false;
      }
      if(signal.lot_size <= 0)
      {
         reason = "Missing backend-provided lot_size.";
         return false;
      }
      if(!SymbolSelect(signal.symbol, true))
      {
         reason = "Invalid or unavailable broker symbol: " + signal.symbol;
         return false;
      }
      return true;
   }

   bool ValidateMarket(const SwiftChartSignal &signal, string &reason)
   {
      reason = "";
      string symbol = signal.symbol;
      if(TerminalInfoInteger(TERMINAL_CONNECTED) == 0)
      {
         reason = "Terminal is not connected.";
         return false;
      }
      if(MQLInfoInteger(MQL_TRADE_ALLOWED) == 0 || TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) == 0 || AccountInfoInteger(ACCOUNT_TRADE_ALLOWED) == 0)
      {
         reason = "Trading is not allowed by terminal, account, or EA settings.";
         return false;
      }

      long trade_mode = SymbolInfoInteger(symbol, SYMBOL_TRADE_MODE);
      if(trade_mode == SYMBOL_TRADE_MODE_DISABLED)
      {
         reason = "Symbol trade mode disabled.";
         return false;
      }

      MqlTick tick;
      if(!SymbolInfoTick(symbol, tick) || tick.bid <= 0 || tick.ask <= 0)
      {
         reason = "No valid tick data.";
         return false;
      }

      double spread_pips = (tick.ask - tick.bid) / PipSize(symbol);
      if(spread_pips > m_config.maximum_spread_pips)
      {
         reason = "Spread too wide: " + DoubleToString(spread_pips, 2) + " pips.";
         return false;
      }

      double min_volume = SymbolInfoDouble(symbol, SYMBOL_VOLUME_MIN);
      double max_volume = SymbolInfoDouble(symbol, SYMBOL_VOLUME_MAX);
      if(signal.lot_size < min_volume || signal.lot_size > max_volume || signal.lot_size < m_config.minimum_lot || signal.lot_size > m_config.maximum_lot)
      {
         reason = "Lot size outside broker/config limits.";
         return false;
      }

      ENUM_ORDER_TYPE type = (signal.side == "BUY") ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
      double price = (type == ORDER_TYPE_BUY) ? tick.ask : tick.bid;
      double margin = 0.0;
      if(!OrderCalcMargin(type, symbol, signal.lot_size, price, margin))
      {
         reason = "Could not calculate margin. error=" + IntegerToString(GetLastError());
         return false;
      }
      if(margin > AccountInfoDouble(ACCOUNT_MARGIN_FREE))
      {
         reason = "Insufficient free margin.";
         return false;
      }
      return true;
   }

   double NormalizeVolume(const string symbol, const double volume)
   {
      double min_volume = SymbolInfoDouble(symbol, SYMBOL_VOLUME_MIN);
      double max_volume = SymbolInfoDouble(symbol, SYMBOL_VOLUME_MAX);
      double step = SymbolInfoDouble(symbol, SYMBOL_VOLUME_STEP);
      double clamped = MathMax(min_volume, MathMin(max_volume, volume));
      if(step <= 0)
         return clamped;
      double rounded = MathFloor(clamped / step) * step;
      return NormalizeDouble(rounded, 2);
   }

   double PipSizePublic(const string symbol)
   {
      return PipSize(symbol);
   }
};

class TradeExecutor
{
private:
   CTrade m_trade;
   RiskManager *m_risk;

public:
   void Init(RiskManager &risk)
   {
      m_risk = &risk;
      m_trade.SetExpertMagicNumber(SWIFTCHART_MAGIC);
      m_trade.SetDeviationInPoints(20);
      m_trade.SetTypeFillingBySymbol(_Symbol);
   }

   bool Execute(const SwiftChartSignal &signal, ulong &ticket, double &price, double &volume, string &reason)
   {
      reason = "";
      ticket = 0;
      price = 0;
      volume = m_risk.NormalizeVolume(signal.symbol, signal.lot_size);

      MqlTick tick;
      if(!SymbolInfoTick(signal.symbol, tick))
      {
         reason = "No tick for execution.";
         return false;
      }

      ENUM_ORDER_TYPE type = (signal.side == "BUY") ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
      price = (type == ORDER_TYPE_BUY) ? tick.ask : tick.bid;
      bool ok = false;
      string comment = "SwiftChart " + signal.trade_id;

      if(type == ORDER_TYPE_BUY)
         ok = m_trade.Buy(volume, signal.symbol, price, signal.stop_loss, signal.tp1, comment);
      else
         ok = m_trade.Sell(volume, signal.symbol, price, signal.stop_loss, signal.tp1, comment);

      if(!ok)
      {
         reason = "Broker rejected order. retcode=" + IntegerToString((long)m_trade.ResultRetcode()) +
                  " " + m_trade.ResultRetcodeDescription();
         return false;
      }

      ticket = m_trade.ResultOrder();
      if(ticket == 0)
         ticket = m_trade.ResultDeal();
      price = m_trade.ResultPrice();
      g_log.Info("Trade executed: ticket=" + ULongToStringValue(ticket));
      return true;
   }
};

class TradeManager
{
private:
   CTrade m_trade;
   RiskManager *m_risk;
   ApiClient *m_api;
   SwiftChartConfig m_config;
   ManagedTrade m_trades[];

   void RemoveManagedTrade(const int index)
   {
      int total = ArraySize(m_trades);
      if(index < 0 || index >= total)
         return;
      for(int i = index; i < total - 1; i++)
      {
         m_trades[i] = m_trades[i + 1];
      }
      ArrayResize(m_trades, total - 1);
   }

   void Report(const string trade_id, const string status, const string symbol, const ulong ticket, const double price, const double volume, const string message)
   {
      string body = "{";
      body += JsonString("trade_id", trade_id) + ",";
      body += JsonString("status", status) + ",";
      body += JsonString("message", message) + ",";
      body += JsonString("broker_position_id", ULongToStringValue(ticket)) + ",";
      body += JsonNumber("executed_price", price, _Digits) + ",";
      body += JsonNumber("executed_volume", volume, 2) + ",";
      body += "\"metadata\":{" + JsonString("symbol", symbol) + "," + JsonString("timestamp", TimeToString(TimeCurrent(), TIME_DATE | TIME_SECONDS)) + "}";
      body += "}";
      string response;
      int code = 0;
      if(!m_api.PostTradeUpdate(body, response, code))
         g_log.Error("Trade management report failed status=" + status + " trade_id=" + trade_id);
   }

public:
   void Init(RiskManager &risk, ApiClient &api, const SwiftChartConfig &config)
   {
      m_risk = &risk;
      m_api = &api;
      m_config = config;
      m_trade.SetExpertMagicNumber(SWIFTCHART_MAGIC);
      ArrayResize(m_trades, 0);
   }

   void Track(const SwiftChartSignal &signal, const ulong ticket, const double price, const double volume)
   {
      int index = ArraySize(m_trades);
      ArrayResize(m_trades, index + 1);
      m_trades[index].trade_id = signal.trade_id;
      m_trades[index].symbol = signal.symbol;
      m_trades[index].ticket = ticket;
      m_trades[index].type = (signal.side == "BUY") ? POSITION_TYPE_BUY : POSITION_TYPE_SELL;
      m_trades[index].entry = price;
      m_trades[index].stop_loss = signal.stop_loss;
      m_trades[index].tp1 = signal.tp1;
      m_trades[index].tp2 = signal.tp2;
      m_trades[index].initial_volume = volume;
      m_trades[index].break_even_reported = false;
      m_trades[index].partial_reported = false;
      m_trades[index].trailing_active = false;
   }

   bool HasManagedTrades()
   {
      return ArraySize(m_trades) > 0;
   }

   void Manage()
   {
      for(int i = ArraySize(m_trades) - 1; i >= 0; i--)
      {
         ManagedTrade trade = m_trades[i];
         if(!PositionSelect(trade.symbol))
         {
            Report(trade.trade_id, "closed", trade.symbol, trade.ticket, 0, 0, "Position no longer open.");
            RemoveManagedTrade(i);
            continue;
         }

         double current_price = PositionGetDouble(POSITION_PRICE_CURRENT);
         double volume = PositionGetDouble(POSITION_VOLUME);
         double position_sl = PositionGetDouble(POSITION_SL);
         double position_tp = PositionGetDouble(POSITION_TP);
         double favorable = (trade.type == POSITION_TYPE_BUY) ? current_price - trade.entry : trade.entry - current_price;
         double target_distance = MathAbs(trade.tp1 - trade.entry);
         double pip = m_risk.PipSizePublic(trade.symbol);

         if(InpEnableBreakEven && !trade.break_even_reported && target_distance > 0 && favorable >= target_distance * m_config.break_even_trigger_percent)
         {
            double buffer = m_config.break_even_buffer_pips * pip;
            double new_sl = (trade.type == POSITION_TYPE_BUY) ? trade.entry + buffer : trade.entry - buffer;
            bool improves = (trade.type == POSITION_TYPE_BUY) ? new_sl > position_sl : (position_sl == 0 || new_sl < position_sl);
            if(improves && m_trade.PositionModify(trade.symbol, new_sl, position_tp))
            {
               m_trades[i].break_even_reported = true;
               m_trades[i].stop_loss = new_sl;
               Report(trade.trade_id, "breakeven_moved", trade.symbol, trade.ticket, current_price, volume, "Stop moved to break-even.");
            }
         }

         bool tp1_reached = (trade.type == POSITION_TYPE_BUY) ? current_price >= trade.tp1 : current_price <= trade.tp1;
         if(InpEnablePartialTP && tp1_reached && !trade.partial_reported && volume > SymbolInfoDouble(trade.symbol, SYMBOL_VOLUME_MIN))
         {
            double close_volume = m_risk.NormalizeVolume(trade.symbol, trade.initial_volume * (m_config.partial_close_percent / 100.0));
            close_volume = MathMin(close_volume, volume);
            if(close_volume > 0 && close_volume < volume && m_trade.PositionClosePartial(trade.symbol, close_volume))
            {
               m_trades[i].partial_reported = true;
               Report(trade.trade_id, "partially_closed", trade.symbol, trade.ticket, current_price, close_volume, "Partial TP executed.");
            }
         }

         if(InpEnableTrailingStop && m_trades[i].break_even_reported)
         {
            double distance = m_config.trailing_distance_pips * pip;
            double trail_sl = (trade.type == POSITION_TYPE_BUY) ? current_price - distance : current_price + distance;
            bool improves = (trade.type == POSITION_TYPE_BUY) ? trail_sl > PositionGetDouble(POSITION_SL) : trail_sl < PositionGetDouble(POSITION_SL);
            if(improves && m_trade.PositionModify(trade.symbol, trail_sl, position_tp))
            {
               m_trades[i].trailing_active = true;
               m_trades[i].stop_loss = trail_sl;
               Report(trade.trade_id, "trailing_updated", trade.symbol, trade.ticket, current_price, volume, "Trailing stop updated.");
            }
         }
      }
   }
};

class HeartbeatManager
{
private:
   ApiClient *m_api;
   datetime m_last_sent;
   datetime m_last_heartbeat_log;

public:
   void Init(ApiClient &api)
   {
      m_api = &api;
      m_last_sent = 0;
      m_last_heartbeat_log = 0;
   }

   int CountOpenPositions()
   {
      int count = 0;
      for(int i = 0; i < PositionsTotal(); i++)
      {
         ulong ticket = PositionGetTicket(i);
         if(ticket > 0 && PositionGetInteger(POSITION_MAGIC) == SWIFTCHART_MAGIC)
            count++;
      }
      return count;
   }

   void MaybeSend()
   {
      if(TimeCurrent() - m_last_sent < 30)
         return;
      m_last_sent = TimeCurrent();

      string body = "{";
      body += JsonString("client_id", IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN))) + ",";
      body += JsonString("terminal_id", TerminalInfoString(TERMINAL_DATA_PATH)) + ",";
      body += JsonString("ea_version", SWIFTCHART_EA_VERSION) + ",";
      body += JsonString("broker_name", AccountInfoString(ACCOUNT_COMPANY)) + ",";
      body += JsonString("account_currency", AccountInfoString(ACCOUNT_CURRENCY)) + ",";
      body += JsonNumber("balance", AccountInfoDouble(ACCOUNT_BALANCE), 2) + ",";
      body += JsonNumber("equity", AccountInfoDouble(ACCOUNT_EQUITY), 2) + ",";
      body += JsonNumber("margin_free", AccountInfoDouble(ACCOUNT_MARGIN_FREE), 2) + ",";
      body += JsonBool("trading_allowed", AccountInfoInteger(ACCOUNT_TRADE_ALLOWED) != 0) + ",";
      body += "\"open_positions\":" + IntegerToString(CountOpenPositions()) + ",";
      body += "\"metadata\":{";
      body += JsonString("mt5_build", IntegerToString(TerminalInfoInteger(TERMINAL_BUILD))) + ",";
      body += JsonBool("terminal_connected", TerminalInfoInteger(TERMINAL_CONNECTED) != 0) + ",";
      body += JsonBool("auto_trading_enabled", InpEnableAutoTrading);
      body += "}}";

      string response;
      int code = 0;
      if(m_api.PostHeartbeat(body, response, code))
      {
         if(InpDebugMode && TimeCurrent() - m_last_heartbeat_log >= 60)
         {
            g_log.Debug("Heartbeat sent.");
            m_last_heartbeat_log = TimeCurrent();
         }
      }
   }
};

class EAController
{
private:
   ApiClient m_api;
   ConfigManager m_config_manager;
   RiskManager m_risk;
   TradeExecutor m_executor;
   TradeManager m_manager;
   HeartbeatManager m_heartbeat;
   SwiftChartConfig m_config;
   datetime m_last_poll;
   bool waiting_logged;
   datetime last_no_signal_log;
   bool backend_was_down;
   bool last_poll_had_signal;
   bool m_config_loaded;
   datetime m_last_config_retry;
   int m_backend_failure_count;
   datetime m_last_backend_status_log;

   void MarkBackendFailure()
   {
      m_backend_failure_count++;
      if(m_backend_failure_count < BACKEND_FAILURES_BEFORE_DOWN)
         return;

      if(!backend_was_down || TimeCurrent() - m_last_backend_status_log >= BACKEND_STATUS_LOG_THROTTLE_SECONDS)
      {
         g_log.Error("[!] SwiftChart backend disconnected. Retrying...");
         m_last_backend_status_log = TimeCurrent();
      }
      backend_was_down = true;
   }

   void MarkBackendSuccess()
   {
      m_backend_failure_count = 0;
      if(backend_was_down)
      {
         g_log.Info("[OK] SwiftChart backend connection restored");
         backend_was_down = false;
         m_last_backend_status_log = TimeCurrent();
      }
   }

   void ApplyConfig()
   {
      m_config = m_config_manager.Get();
      if(InpPollIntervalSeconds > 0)
         m_config.poll_interval_seconds = InpPollIntervalSeconds;
      m_config.idle_poll_interval_seconds = ClampInt(m_config.idle_poll_interval_seconds, 15, 30);
      m_config.error_retry_interval_seconds = ClampInt(m_config.error_retry_interval_seconds, 10, 15);
      m_config.active_poll_interval_seconds = ClampInt(m_config.active_poll_interval_seconds, 1, 300);

      m_risk.Init(m_config);
      m_executor.Init(m_risk);
      m_manager.Init(m_risk, m_api, m_config);
      m_heartbeat.Init(m_api);
   }

   bool TryLoadConfig()
   {
      m_last_config_retry = TimeCurrent();
      if(!m_config_manager.Load(m_api))
      {
         MarkBackendFailure();
         m_config_loaded = false;
         return false;
      }

      ApplyConfig();
      m_config_loaded = true;
      MarkBackendSuccess();
      g_log.Info("[OK] Connected to SwiftChart");
      if(!waiting_logged)
      {
         g_log.Info("Waiting for signals...");
         waiting_logged = true;
      }
      return true;
   }

   int CurrentPollInterval()
   {
      if(!m_config_loaded)
         return m_config.error_retry_interval_seconds;
      if(backend_was_down)
         return m_config.error_retry_interval_seconds;
      if(m_manager.HasManagedTrades())
         return m_config.idle_poll_interval_seconds;
      if(last_poll_had_signal)
         return m_config.active_poll_interval_seconds;
      return m_config.idle_poll_interval_seconds;
   }

   bool ParseSignalObject(const string object_json, SwiftChartSignal &signal)
   {
      string signal_json = JsonObjectByKey(object_json, "signal");
      if(signal_json == "")
         return false;
      signal.trade_id = JsonGetString(object_json, "trade_id", JsonGetString(signal_json, "trade_id", ""));
      signal.symbol = JsonGetString(signal_json, "pair", "");
      signal.side = JsonGetString(signal_json, "side", "");
      signal.timeframe = JsonGetString(signal_json, "timeframe", "");
      signal.entry = JsonGetDouble(signal_json, "entry", 0);
      signal.stop_loss = JsonGetDouble(signal_json, "stop_loss", 0);
      signal.tp1 = JsonGetDouble(signal_json, "tp1", 0);
      signal.tp2 = JsonGetDouble(signal_json, "tp2", 0);
      signal.confidence = JsonGetDouble(signal_json, "confidence", 0);
      signal.risk_percent = JsonGetDouble(signal_json, "risk_percent", 0);
      signal.lot_size = JsonGetDouble(signal_json, "lot_size", JsonGetDouble(object_json, "lot_size", 0));
      signal.timestamp = TimeCurrent();
      return signal.trade_id != "" && signal.symbol != "";
   }

   int ExtractSignals(const string response, SwiftChartSignal &signals[])
   {
      ArrayResize(signals, 0);
      int key = StringFind(response, "\"signals\":");
      if(key < 0)
         return 0;
      int arr_start = StringFind(response, "[", key);
      if(arr_start < 0)
         return 0;
      int pos = arr_start + 1;
      while(pos < StringLen(response))
      {
         int object_start = StringFind(response, "{", pos);
         if(object_start < 0)
            break;
         int object_end = FindMatchingBrace(response, object_start);
         if(object_end < 0)
            break;
         string object_json = StringSubstr(response, object_start, object_end - object_start + 1);
         SwiftChartSignal signal;
         if(ParseSignalObject(object_json, signal))
         {
            int index = ArraySize(signals);
            ArrayResize(signals, index + 1);
            signals[index] = signal;
         }
         pos = object_end + 1;
      }
      return ArraySize(signals);
   }

   void ReportSignalStatus(const SwiftChartSignal &signal, const string status, const string message, const ulong ticket = 0, const double price = 0, const double volume = 0)
   {
      string body = "{";
      body += JsonString("trade_id", signal.trade_id) + ",";
      body += JsonString("status", status) + ",";
      body += JsonString("message", message) + ",";
      if(ticket > 0)
         body += JsonString("broker_order_id", ULongToStringValue(ticket)) + ",";
      if(price > 0)
         body += JsonNumber("executed_price", price, _Digits) + ",";
      if(volume > 0)
         body += JsonNumber("executed_volume", volume, 2) + ",";
      body += "\"metadata\":{" + JsonString("symbol", signal.symbol) + "," + JsonString("timestamp", TimeToString(TimeCurrent(), TIME_DATE | TIME_SECONDS)) + "}";
      body += "}";
      string response;
      int code = 0;
      m_api.PostTradeUpdate(body, response, code);
   }

   void ProcessSignal(const SwiftChartSignal &signal)
   {
      g_log.Info("New signal received: " + signal.symbol + " " + signal.side);
      string reason;
      if(!m_risk.ValidateSignal(signal, reason))
      {
         g_log.Error("Trade rejected: reason=" + reason);
         ReportSignalStatus(signal, "rejected", reason);
         return;
      }
      if(!m_risk.ValidateMarket(signal, reason))
      {
         g_log.Error("Trade rejected: reason=" + reason);
         ReportSignalStatus(signal, "rejected", reason);
         return;
      }
      if(!InpEnableAutoTrading)
      {
         reason = "Auto trading is disabled in EA inputs.";
         g_log.Error("Trade rejected: reason=" + reason);
         ReportSignalStatus(signal, "rejected", reason);
         return;
      }

      ulong ticket;
      double price;
      double volume;
      g_log.Info("Executing trade: " + signal.symbol + " " + signal.side + " " + DoubleToString(signal.lot_size, 2));
      if(!m_executor.Execute(signal, ticket, price, volume, reason))
      {
         g_log.Error("Trade failed: reason=" + reason);
         ReportSignalStatus(signal, "failed", reason);
         return;
      }

      ReportSignalStatus(signal, "executed", "Order executed.", ticket, price, volume);
      m_manager.Track(signal, ticket, price, volume);
   }

public:
   bool Init()
   {
      g_log.Init(InpDebugMode);
      g_log.Info("Starting SwiftChartEA version " + string(SWIFTCHART_EA_VERSION));
      if(InpApiBaseUrl == "" || InpEaApiKey == "")
      {
         g_log.Error("API Base URL and EA API Key are required.");
         return false;
      }
      if(TerminalInfoInteger(TERMINAL_CONNECTED) == 0)
         g_log.Error("Terminal is not connected. EA will retry API calls on timer.");

      m_api.Init(InpApiBaseUrl, InpEaApiKey, HTTP_TIMEOUT_MS);
      m_config_manager.Defaults();
      ApplyConfig();
      m_last_poll = 0;
      waiting_logged = false;
      last_no_signal_log = 0;
      backend_was_down = false;
      last_poll_had_signal = false;
      m_config_loaded = false;
      m_last_config_retry = 0;
      m_backend_failure_count = 0;
      m_last_backend_status_log = 0;
      EventSetTimer(1);
      if(!TryLoadConfig())
         g_log.Info("EA loaded with defaults and will retry SwiftChart config.");
      else
         m_heartbeat.MaybeSend();
      return true;
   }

   void Deinit()
   {
      EventKillTimer();
      g_log.Info("SwiftChartEA stopped.");
   }

   void OnTimer()
   {
      if(!m_config_loaded)
      {
         if(TimeCurrent() - m_last_config_retry >= CurrentPollInterval())
            TryLoadConfig();
         return;
      }

      m_heartbeat.MaybeSend();
      if(TimeCurrent() - m_last_poll < CurrentPollInterval())
         return;
      m_last_poll = TimeCurrent();

      string response;
      int code = 0;
      if(!m_api.GetPendingSignals(response, code))
      {
         MarkBackendFailure();
         last_poll_had_signal = false;
         return;
      }
      MarkBackendSuccess();

      SwiftChartSignal signals[];
      int count = ExtractSignals(response, signals);
      if(count <= 0)
      {
         last_poll_had_signal = false;
         if(InpDebugMode && TimeCurrent() - last_no_signal_log >= 60)
         {
            g_log.Debug("No pending signals.");
            last_no_signal_log = TimeCurrent();
         }
         return;
      }

      last_poll_had_signal = true;
      g_log.Info("Fetched " + IntegerToString(count) + " pending signal(s).");
      for(int i = 0; i < count; i++)
         ProcessSignal(signals[i]);
   }

   void OnTick()
   {
      m_manager.Manage();
   }
};

EAController g_controller;

int OnInit()
{
   if(!g_controller.Init())
      return INIT_FAILED;
   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason)
{
   g_controller.Deinit();
}

void OnTimer()
{
   g_controller.OnTimer();
}

void OnTick()
{
   g_controller.OnTick();
}
