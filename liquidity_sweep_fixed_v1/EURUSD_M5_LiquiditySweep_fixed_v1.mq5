#property copyright "EURUSD M5 Liquidity Sweep EA"
#property version "1.002"
#property strict
#property tester_file "LiquiditySweep\\server_offsets.csv"
#property tester_file "LiquiditySweep\\news.csv"
#property tester_file "LiquiditySweep\\early_closes.csv"
#property tester_file "LiquiditySweep\\pd_sessions.csv"
#include <Trade/Trade.mqh>

enum LevelMode { Independent=0, Confluence=1 };
enum EntryMode { Fast=0, Confirmed=1 };
enum SignalMode { Basic=0, Strict=1 };
input LevelMode InpLevels=Independent;
input EntryMode InpEntry=Fast;
input SignalMode InpSignal=Basic;
input ulong InpMagic=30005001;
input string InpSymbol="EURUSD"; // Set exact broker symbol, including suffix
input string InpOffsets="LiquiditySweep\\server_offsets.csv";
input string InpNews="LiquiditySweep\\news.csv";
input string InpEarlyCloses="LiquiditySweep\\early_closes.csv";
input bool InpDisableNewsForResearch=false;
input bool InpAcceptWeeklySchedule=false; // Explicit acknowledgement; see manual
input int InpDeviationPoints=5;
input bool InpDiagnosticsEnabled=true;
input string InpPDSessions="LiquiditySweep\\pd_sessions.csv"; // optional verified UTC trading windows

const double P=0.00001, LOT=0.01;
const int TP_POINTS=100;
CTrade trade;
struct Offset { datetime a,b; int seconds; };
struct Event { datetime t; };
struct Span { datetime a,b; };
struct Level { int category,side; double price; datetime born,expires; string id; };
struct Setup { bool valid; int side; double low,high,askHigh; datetime bar; Level a,b; bool pair; };
struct PDWindow { datetime day,a,b; };
struct Flight { bool active,delayed,partial; ulong order,request_id,position; int side; datetime sent; long sent_msc; double volume; Setup setup; };
struct OrderState { bool found,active; ENUM_ORDER_STATE state; double initial,remaining; };
struct DLink { ulong order,position; Setup setup; double entry,sl,tp; };
enum DailyStatus { DAILY_OK=0, DAILY_TWO_SL_LIMIT=1, DAILY_HISTORY_SELECT_FAILED=2, DAILY_SL_TIME_UTC_UNMAPPED=3 };
struct DailyDiagnostic { DailyStatus status; int count,error; bool complete; ulong problemDeal; datetime dayStart,historyFrom,historyTo; };
DailyDiagnostic lastDailyCheck;
struct DPosition { ulong id; int side,entries,exits; long opened,closed; double volumeIn,volumeOut,entrySum,net; string closeReason; };
PDWindow pdWindows[];
Flight entryFlight,closeFlight;
DLink diagLinks[];
DPosition diagPositions[];
ulong diagDeals[];
int diagFile=INVALID_HANDLE;
string diagPath="",diagStem="",diagRun="",diagQueue[];
bool diagFailed=false,diagPostprocessed=false;
int diagFinalDealCount=-1;
double diagFinalBalance=0;
Setup diagSetup;
double diagEntry=0,diagSL=0,diagTP=0;
datetime lastDiagBucket=0,lastCloseAttempt=0,lastCancelAttempt=0;
string lastDiagReason="";
double initialBalance=0;

Offset offsets[];
Event events[],early[];
Span coverage[];
Level levels[];
string used[];
Setup pending,submitted;
bool awaitingFill=false;
datetime lastbar=0;
bool calendarOK=false,emergencyClose=false;
string prefix;

void Log(string s) { Print("LS fixed v1 | ",s); DiagLog("LOG",s); }
bool Testing() { return (bool)MQLInfoInteger(MQL_TESTER); }
datetime Stamp(int y,int m,int d,int h=0,int minute=0) {
 MqlDateTime x; ZeroMemory(x); x.year=y; x.mon=m; x.day=d; x.hour=h; x.min=minute;
 return StructToTime(x);
}
datetime Day(datetime t) { MqlDateTime x; TimeToStruct(t,x); return Stamp(x.year,x.mon,x.day); }
int LastSunday(int y,int m) {
 datetime next=(m==12?Stamp(y+1,1,1):Stamp(y,m+1,1));
 MqlDateTime x; TimeToStruct(next-86400,x); return x.day-x.day_of_week;
}
int NthSunday(int y,int m,int n) {
 MqlDateTime x; TimeToStruct(Stamp(y,m,1),x); return 1+(7-x.day_of_week)%7+7*(n-1);
}
int LondonOffset(datetime utc) {
 MqlDateTime x; TimeToStruct(utc,x);
 return (utc>=Stamp(x.year,3,LastSunday(x.year,3),1) && utc<Stamp(x.year,10,LastSunday(x.year,10),1))?3600:0;
}
int NYOffset(datetime utc) {
 MqlDateTime x; TimeToStruct(utc,x);
 return (utc>=Stamp(x.year,3,NthSunday(x.year,3,2),7) && utc<Stamp(x.year,11,NthSunday(x.year,11,1),6))?-14400:-18000;
}
bool ServerUTC(datetime server,datetime &utc) {
 int matches=0;
 for(int i=0;i<ArraySize(offsets);i++) {
  datetime t=server-offsets[i].seconds;
  if(t>=offsets[i].a && t<offsets[i].b) { utc=t; matches++; }
 }
 return matches==1; // Missing or ambiguous fall-back hour fails closed
}

datetime LondonMidUTC(datetime localday) {
 // London midnight DST agrees with offset evaluated at preceding noon.
 return localday-LondonOffset(localday-43200);
}
bool ParseTime(string s,datetime &t) {
 if(StringLen(s)!=19) return false;
 t=StringToTime(s);
 return t>0 && TimeToString(t,TIME_DATE|TIME_SECONDS)==s;
}
bool LoadOffsets() {
 ResetLastError();
 int f=FileOpen(InpOffsets,FILE_READ|FILE_CSV|FILE_ANSI,',');
 int openError=GetLastError();
 if(f==INVALID_HANDLE) {
  Log(StringFormat("Server offsets OPEN FAILED: file='%s' GetLastError=%d intervals_read=0 tester=%d data_path='%s'",InpOffsets,openError,(int)Testing(),TerminalInfoString(TERMINAL_DATA_PATH)));
  return false;
 }
 Log(StringFormat("Server offsets OPEN OK: file='%s' tester=%d",InpOffsets,(int)Testing()));
 bool ok=true; int record=0,loaded=0;
 while(!FileIsEnding(f)) {
  ResetLastError();
  string a=FileReadString(f); if(a=="") continue;
  string b=FileReadString(f),v=FileReadString(f); datetime x,y;
  int readError=GetLastError(); record++;
  if(readError!=0) {
   Log(StringFormat("Server offsets READ FAILED: file='%s' record=%d GetLastError=%d intervals_read=%d",InpOffsets,record,readError,loaded));
   ok=false; break;
  }
  int sec=(int)StringToInteger(v);
  if(!ParseTime(a,x)||!ParseTime(b,y)||x>=y||sec < -43200||sec>50400||IntegerToString(sec)!=v) {
   Log(StringFormat("Server offsets PARSE FAILED: file='%s' record=%d start='%s' end='%s' offset='%s' intervals_read=%d; expected YYYY.MM.DD HH:MM:SS, increasing UTC bounds, canonical integer offset [-43200,50400]",InpOffsets,record,a,b,v,loaded));
   ok=false; break;
  }
  int n=ArraySize(offsets);
  if(n>0 && x<offsets[n-1].b) {
   Log(StringFormat("Server offsets ORDER/OVERLAP FAILED: file='%s' record=%d intervals_read=%d",InpOffsets,record,loaded));
   ok=false; break;
  }
  ArrayResize(offsets,n+1); offsets[n].a=x; offsets[n].b=y; offsets[n].seconds=sec;
  loaded++;
 }
 FileClose(f);
 bool ready=ok && ArraySize(offsets)>0;
 Log(StringFormat("Server offsets LOAD %s: file='%s' intervals_read=%d",ready?"OK":"FAILED",InpOffsets,loaded));
 return ready;
}
bool LoadNews() {
 if(InpDisableNewsForResearch) { Log("WARNING: NEWS DISABLED, research only"); return true; }
 int f=FileOpen(InpNews,FILE_READ|FILE_CSV|FILE_ANSI,',');
 if(f==INVALID_HANDLE) return false;
 bool ok=true;
 while(!FileIsEnding(f)) {
  string kind=FileReadString(f); if(kind=="") continue;
  string a=FileReadString(f),b=FileReadString(f); datetime x,y;
  if(!ParseTime(a,x)) { ok=false; break; }
  if(kind=="C" && ParseTime(b,y) && x<y) {
   int n=ArraySize(coverage); ArrayResize(coverage,n+1); coverage[n].a=x; coverage[n].b=y;
  } else if(kind=="E" && (b=="EUR"||b=="USD")) {
   int n=ArraySize(events); ArrayResize(events,n+1); events[n].t=x;
  } else { ok=false; break; }
 }
 FileClose(f); return ok && ArraySize(coverage)>0;
}
bool LoadEarly() {
 ResetLastError();
 int f=FileOpen(InpEarlyCloses,FILE_READ|FILE_CSV|FILE_ANSI,',');
 int openError=GetLastError();
 if(f==INVALID_HANDLE) {
  Log(StringFormat("Early closes OPEN FAILED: file='%s' GetLastError=%d tester=%d data_path='%s'",InpEarlyCloses,openError,(int)Testing(),TerminalInfoString(TERMINAL_DATA_PATH)));
  Log(StringFormat("Early closes LOAD FAILED: file='%s' GetLastError=%d entries_read=0; file could not be opened",InpEarlyCloses,openError));
  return false;
 }
 Log(StringFormat("Early closes OPEN OK: file='%s' GetLastError=%d tester=%d",InpEarlyCloses,openError,(int)Testing()));
 ResetLastError();
 ulong size=FileSize(f);
 int sizeError=GetLastError();
 if(sizeError!=0) {
  FileClose(f);
  Log(StringFormat("Early closes LOAD FAILED: file='%s' GetLastError=%d entries_read=0; FileSize failed",InpEarlyCloses,sizeError));
  return false;
 }
 if(size==0) {
  FileClose(f);
  Log(StringFormat("Early closes LOAD OK: file='%s' GetLastError=0 entries_read=0; empty calendar accepted, no additional holiday cutoffs",InpEarlyCloses));
  return true;
 }
 bool ok=true; int loaded=0,record=0,loadError=0;
 while(!FileIsEnding(f)) {
  ResetLastError();
  string s=FileReadString(f);
  loadError=GetLastError(); record++;
  if(loadError!=0) {
   Log(StringFormat("Early closes READ FAILED: file='%s' record=%d GetLastError=%d",InpEarlyCloses,record,loadError));
   ok=false; break;
  }
  if(s=="") continue;
  datetime t; if(!ParseTime(s,t)) {
   Log(StringFormat("Early closes PARSE FAILED: file='%s' record=%d value='%s' GetLastError=%d; expected YYYY.MM.DD HH:MM:SS in UTC",InpEarlyCloses,record,s,loadError));
   ok=false; break;
  }
  int n=ArraySize(early); ArrayResize(early,n+1); early[n].t=t;
  loaded++;
 }
 FileClose(f);
 Log(StringFormat("Early closes LOAD %s: file='%s' GetLastError=%d entries_read=%d",ok?"OK":"FAILED",InpEarlyCloses,loadError,loaded));
 return ok;
}
bool NewsAllowed(datetime t) {
 if(InpDisableNewsForResearch) return true;
 bool covered=false;
 for(int i=0;i<ArraySize(coverage);i++)
  if(t-900>=coverage[i].a && t+900<coverage[i].b) covered=true;
 if(!covered) { Log("Reject: news coverage missing (including +/-15 minutes)"); return false; }
 for(int i=0;i<ArraySize(events);i++) if(MathAbs((double)(t-events[i].t))<=900) {
  Log("Reject: high-impact EUR/USD news +/-15 minutes"); return false;
 }
 return true;
}
bool WeeklyClosed(datetime utc) {
 MqlDateTime x; TimeToStruct(utc+NYOffset(utc),x);
 if(x.day_of_week==6||x.day_of_week==0) return true;
 if(x.day_of_week==5 && x.hour*60+x.min>=16*60+45) return true;
 for(int i=0;i<ArraySize(early);i++)
  if(utc>=early[i].t && Day(utc+NYOffset(utc))==Day(early[i].t+NYOffset(early[i].t))) return true;
 return false;
}
bool Session(datetime utc) {
 MqlDateTime l,n; TimeToStruct(utc+LondonOffset(utc),l); TimeToStruct(utc+NYOffset(utc),n);
 if(l.day_of_week==0||l.day_of_week==6) return false;
 return (l.hour>=8&&l.hour<17)||(n.hour>=8&&n.hour<17);
}
bool OwnSelected() { return PositionGetString(POSITION_SYMBOL)==_Symbol && (ulong)PositionGetInteger(POSITION_MAGIC)==InpMagic; }
bool HasPosition() {
 if(closeFlight.active) return true;
 for(int j=OrdersTotal()-1;j>=0;j--) {
  if(OrderGetTicket(j)>0 && (ulong)OrderGetInteger(ORDER_MAGIC)==InpMagic) return true;
 }
 bool netting=AccountInfoInteger(ACCOUNT_MARGIN_MODE)!=ACCOUNT_MARGIN_MODE_RETAIL_HEDGING;
 for(int i=PositionsTotal()-1;i>=0;i--) {
  ulong t=PositionGetTicket(i); if(t==0) continue;
  if((ulong)PositionGetInteger(POSITION_MAGIC)==InpMagic) return true;
  if(netting && PositionGetString(POSITION_SYMBOL)==_Symbol) return true;
 }
 return false;
}
bool Success() { uint r=trade.ResultRetcode(); return r==TRADE_RETCODE_DONE || r==TRADE_RETCODE_DONE_PARTIAL; }
void ForceClose(string reason) {
 emergencyClose=true;
 CancelEntryRemainder();
 if(closeFlight.active) return;
 datetime now=FreshServerTime(); if(now==lastCloseAttempt) return;
 for(int i=PositionsTotal()-1;i>=0;i--) {
  ulong ticket=PositionGetTicket(i); if(ticket==0||!OwnSelected()) continue;
  lastCloseAttempt=now;
  int side=PositionGetInteger(POSITION_TYPE)==POSITION_TYPE_BUY?-1:1;
  double volume=PositionGetDouble(POSITION_VOLUME);
  Setup context; ZeroMemory(context); DSetupForPosition((ulong)PositionGetInteger(POSITION_IDENTIFIER),context);
  MqlTick quote; long dispatchedMs=(long)now*1000; if(SymbolInfoTick(_Symbol,quote)) dispatchedMs=quote.time_msc;
  bool sent=trade.PositionClose(ticket); MqlTradeResult result; trade.Result(result);
  CaptureFlight(closeFlight,context,side,ticket,volume,sent,result,false,now,dispatchedMs);
  DiagTrade("CLOSE_REQUEST",reason+";"+result.comment,context,result,0,0,0,ticket);
  Log(StringFormat("Close %I64u: %s; result=%u %s",ticket,reason,result.retcode,result.comment));
  return; // one tracked close at a time, never blindly resend a PLACED/unknown request
 }
 if(!entryFlight.active&&!closeFlight.active) emergencyClose=false;
}
int StopsToday(datetime utc) {
 datetime start=LondonMidUTC(Day(utc+LondonOffset(utc)));
 // Same decision/selection as before; record the reason from THIS query, never query twice.
 ZeroMemory(lastDailyCheck); lastDailyCheck.dayStart=start;
 datetime historyNow=FreshServerTime();
 lastDailyCheck.historyFrom=historyNow-7*86400; lastDailyCheck.historyTo=historyNow;
 ResetLastError();
 if(!HistorySelect(historyNow-7*86400,historyNow)) {
  lastDailyCheck.error=GetLastError(); lastDailyCheck.status=DAILY_HISTORY_SELECT_FAILED; return 2;
 }
 ulong ids[]; int count=0;
 for(int i=0;i<HistoryDealsTotal();i++) {
  ulong d=HistoryDealGetTicket(i); if(d==0) continue;
  if(HistoryDealGetString(d,DEAL_SYMBOL)!=_Symbol || (ulong)HistoryDealGetInteger(d,DEAL_MAGIC)!=InpMagic) continue;
  long e=HistoryDealGetInteger(d,DEAL_ENTRY);
  if((e!=DEAL_ENTRY_OUT && e!=DEAL_ENTRY_OUT_BY)||HistoryDealGetInteger(d,DEAL_REASON)!=DEAL_REASON_SL) continue;
  datetime t; if(!ServerUTC((datetime)HistoryDealGetInteger(d,DEAL_TIME),t)) {
   lastDailyCheck.status=DAILY_SL_TIME_UTC_UNMAPPED; lastDailyCheck.problemDeal=d; lastDailyCheck.count=count; return 2;
  }
  if(t<start || t>utc) continue;
  ulong id=(ulong)HistoryDealGetInteger(d,DEAL_POSITION_ID); bool seen=false;
  for(int j=0;j<count;j++) if(ids[j]==id) seen=true;
  if(!seen) { ArrayResize(ids,count+1); ids[count++]=id; }
 }
 lastDailyCheck.count=count; lastDailyCheck.complete=true;
 lastDailyCheck.status=count>=2?DAILY_TWO_SL_LIMIT:DAILY_OK;
 return count;
}
string DailyRejectReason(bool finalCheck) {
 string code="DAILY_DIAGNOSTIC_STATUS_UNEXPECTED";
 if(lastDailyCheck.status==DAILY_TWO_SL_LIMIT) code="DAILY_TWO_SL_LIMIT";
 else if(lastDailyCheck.status==DAILY_HISTORY_SELECT_FAILED) code="HISTORY_SELECT_FAILED";
 else if(lastDailyCheck.status==DAILY_SL_TIME_UTC_UNMAPPED) code="SL_DEAL_TIME_UTC_UNMAPPED";
 return (finalCheck?"Reject: FINAL_":"Reject: ")+code+
  StringFormat(";sl_count=%d;count_complete=%d;GetLastError=%d;problem_deal=%I64u;day_start_utc=%s;history_from_server=%s;history_to_server=%s",
   lastDailyCheck.count,(int)lastDailyCheck.complete,lastDailyCheck.error,lastDailyCheck.problemDeal,
   TimeToString(lastDailyCheck.dayStart,TIME_DATE|TIME_SECONDS),TimeToString(lastDailyCheck.historyFrom,TIME_DATE|TIME_SECONDS),TimeToString(lastDailyCheck.historyTo,TIME_DATE|TIME_SECONDS));
}

bool Used(string id) {
 for(int i=0;i<ArraySize(used);i++) if(used[i]==id) return true;
 return !Testing() && GlobalVariableCheck(prefix+id);
}
void Consume(Level &l) {
 if(l.id=="") return;
 int n=ArraySize(used); ArrayResize(used,n+1); used[n]=l.id;
 if(!Testing()) { GlobalVariableSet(prefix+l.id,(double)TimeCurrent()); GlobalVariablesFlush(); }
}
void AddLevel(int cat,int side,double price,datetime born,datetime expiry,string id) {
 if(Used(id)) return;
 int n=ArraySize(levels); ArrayResize(levels,n+1);
 levels[n].category=cat; levels[n].side=side; levels[n].price=price;
 levels[n].born=born; levels[n].expires=expiry; levels[n].id=id;
}
bool BuildLevels(datetime utc) {
 ArrayResize(levels,0);
 MqlRates r[]; ArraySetAsSeries(r,true);
 int n=CopyRates(_Symbol,PERIOD_M15,0,210,r); if(n<200) { Log("M15 history not ready"); return false; }
 for(int i=3;i<n-2;i++) {
  datetime born; if(!ServerUTC(r[i-2].time+900,born)) continue;
  if(utc>=born+86400) continue;
  bool hi=true,lo=true;
  for(int j=1;j<=2;j++) {
   if(r[i].high<=r[i-j].high||r[i].high<=r[i+j].high) hi=false;
   if(r[i].low>=r[i-j].low||r[i].low>=r[i+j].low) lo=false;
  }
  string key="S"+IntegerToString((long)r[i].time);
  if(hi) AddLevel(0,-1,r[i].high,born,born+86400,key+"H");
  if(lo) AddLevel(0,1,r[i].low,born,born+86400,key+"L");
 }
 datetime ld=Day(utc+LondonOffset(utc));
 MqlRates m[]; int count=CopyRates(_Symbol,PERIOD_M5,0,1800,m);
 if(count<1700) { Log("M5 calendar history not ready (need about 6 days)"); return false; }
 double ah=-DBL_MAX,al=DBL_MAX,ph=-DBL_MAX,pl=DBL_MAX;
 datetime previous=PreviousWeekday(ld); bool mapping=true;
 for(int i=0;i<count;i++) {
  datetime t; if(!ServerUTC(m[i].time,t)) { mapping=false; continue; }
  datetime local=t+LondonOffset(t),d=Day(local);
  if(d==ld && local-ld<28800 && t+300<=utc) { ah=MathMax(ah,m[i].high); al=MathMin(al,m[i].low); }
 }
 if(!mapping) { Log("Calendar history contains missing/ambiguous server offset"); return false; }
 string pdReason="";
 bool pdComplete=CompletePreviousDay(m,count,previous,utc,ph,pl,pdReason);
 if(!pdComplete) Log("PD level omitted: "+pdReason);
 datetime expiry=LondonMidUTC(ld+86400);
 string dk=IntegerToString((long)ld);
 string pk=IntegerToString((long)previous);
 if(utc>=ld+28800-LondonOffset(ld+28800) && ah>-DBL_MAX) {
  // 08:00 London must be converted separately on transition dates.
  datetime born=ld+28800-LondonOffset(ld+28800);
  AddLevel(1,-1,ah,born,expiry,"A"+dk+"H"); AddLevel(1,1,al,born,expiry,"A"+dk+"L");
 }
 if(pdComplete && previous>0 && ph>-DBL_MAX) {
  AddLevel(2,-1,ph,LondonMidUTC(ld),expiry,"D"+pk+"H");
  AddLevel(2,1,pl,LondonMidUTC(ld),expiry,"D"+pk+"L");
 }
 return true;
}
bool Active(Level &l,datetime open,datetime now) { return l.born<=open && now<l.expires && !Used(l.id); }
bool Sweep(MqlRates &r,Level &a,Level &b,bool pair) {
 double outer=a.price,inner=a.price;
 if(pair) { outer=a.side==1?MathMin(a.price,b.price):MathMax(a.price,b.price); inner=a.side==1?MathMax(a.price,b.price):MathMin(a.price,b.price); }
 double depth=a.side==1?outer-r.low:r.high-outer;
 double back=a.side==1?r.close-inner:inner-r.close;
 if(depth<5*P-1e-10||depth>30*P+1e-10||back<5*P-1e-10) return false;
 if(InpSignal==Strict) {
  double range=r.high-r.low,body=MathAbs(r.close-r.open);
  double wick=a.side==1?MathMin(r.open,r.close)-r.low:r.high-MathMax(r.open,r.close);
  if(range<=0||body<range*0.2-1e-10||wick<range*0.5-1e-10) return false;
  if((a.side==1&&r.close<=r.open)||(a.side==-1&&r.close>=r.open)) return false;
 }
 return true;
}
bool SelectSetup(MqlRates &r,datetime open,datetime now,Setup &s) {
 s.valid=false; double best=DBL_MAX; int foundSide=0; bool conflict=false;
 for(int i=0;i<ArraySize(levels);i++) {
  if(!Active(levels[i],open,now)) continue;
  int end=InpLevels==Independent?i+1:ArraySize(levels);
  int first=InpLevels==Independent?i:i+1;
  for(int j=first;j<end;j++) {
   bool pair=InpLevels==Confluence;
   if(pair && (!Active(levels[j],open,now)||levels[i].category==levels[j].category||levels[i].side!=levels[j].side||MathAbs(levels[i].price-levels[j].price)>20*P+1e-10)) continue;
   if(!Sweep(r,levels[i],levels[j],pair)) continue;
   if(foundSide!=0&&foundSide!=levels[i].side) conflict=true;
   foundSide=levels[i].side;
   double distance=MathAbs(r.close-levels[i].price);
   if(pair) distance=MathMin(distance,MathAbs(r.close-levels[j].price));
   if(distance<best) {
    best=distance; s.valid=true; s.side=levels[i].side; s.a=levels[i]; s.b=levels[j];
    s.pair=pair; s.low=r.low; s.high=r.high; s.bar=r.time;
   }
  }
 }
 if(conflict) { s.valid=false; Log("Reject: opposing sweeps on one bar"); }
 return s.valid;
}
bool Geometry(Setup &s,double entry,double &sl,double &tp) {
 sl=NormalizeDouble(entry-s.side*50*P,_Digits); tp=NormalizeDouble(entry+s.side*TP_POINTS*P,_Digits);
 double distance=s.side==1?entry-s.low:s.high-entry;
 double reserve=s.side==1?s.low-sl:sl-s.askHigh;
 return distance>=0 && distance<=40*P+1e-10 && reserve>=10*P-1e-10;
}
bool StopsLegal(int side,double sl,double tp,MqlTick &q,bool modification=false) {
 double minDist=SymbolInfoInteger(_Symbol,SYMBOL_TRADE_STOPS_LEVEL)*_Point;
 if(modification) minDist=MathMax(minDist,SymbolInfoInteger(_Symbol,SYMBOL_TRADE_FREEZE_LEVEL)*_Point);
 double reference=side==1?q.bid:q.ask;
 double tick=SymbolInfoDouble(_Symbol,SYMBOL_TRADE_TICK_SIZE);
 if(tick<=0) return false;
 if(MathAbs(sl/tick-MathRound(sl/tick))>1e-5||MathAbs(tp/tick-MathRound(tp/tick))>1e-5) return false;
 return side==1?(reference-sl>=minDist && tp-reference>=minDist):(sl-reference>=minDist && reference-tp>=minDist);
}
bool pdWindowsInvalid=false;
// ---- Data-integrity repairs; no profit/indicator filters ----
datetime PreviousWeekday(datetime londonDay) {
 datetime d=londonDay-86400; MqlDateTime x;
 for(int i=0;i<7;i++,d-=86400) { TimeToStruct(d,x); if(x.day_of_week>=1&&x.day_of_week<=5) return d; }
 return 0;
}
void LoadPDWindows() {
 int f=FileOpen(InpPDSessions,FILE_READ|FILE_CSV|FILE_ANSI,',');
 if(f==INVALID_HANDLE) { Log("PD session file absent: only fully covered 24-hour London weekdays can be certified; partial days omitted"); return; }
 bool ok=true;
 while(!FileIsEnding(f)) {
  string d=FileReadString(f); if(d=="") continue;
  string a=FileReadString(f),b=FileReadString(f); datetime day,x,y;
  if(!ParseTime(d,day)||Day(day)!=day||!ParseTime(a,x)||!ParseTime(b,y)||x>=y||(long)x%300!=0||(long)y%300!=0||x<LondonMidUTC(day)||y>LondonMidUTC(day+86400)) { ok=false; break; }
  MqlDateTime wd; TimeToStruct(day,wd); if(wd.day_of_week==0||wd.day_of_week==6) { ok=false; break; }
  int n=ArraySize(pdWindows);
  if(n>0&&(day<pdWindows[n-1].day||(day==pdWindows[n-1].day&&x<pdWindows[n-1].b))) { ok=false; break; }
  ArrayResize(pdWindows,n+1); pdWindows[n].day=day; pdWindows[n].a=x; pdWindows[n].b=y;
 }
 FileClose(f);
 if(!ok) { ArrayResize(pdWindows,0); pdWindowsInvalid=true; Log("PD session calendar INVALID: PD levels disabled; no guessed replacement"); }
 else Log("PD verified-window records loaded="+IntegerToString(ArraySize(pdWindows))+"; empty/missing dates require full 24-hour coverage");
}
bool CompletePreviousDay(MqlRates &bars[],int count,datetime day,datetime now,double &hi,double &lo,string &reason) {
 hi=-DBL_MAX; lo=DBL_MAX;
 if(pdWindowsInvalid||day<=0) { reason="INVALID_PD_SESSION_CALENDAR"; return false; }
 datetime a=LondonMidUTC(day),b=LondonMidUTC(day+86400);
 int slots=(int)((b-a)/300); if(slots<=0||slots>300||now<b) { reason="DAY_NOT_FINISHED_OR_INVALID"; return false; }
 bool expected[],seen[]; ArrayResize(expected,slots); ArrayResize(seen,slots);
 ArrayInitialize(expected,false); ArrayInitialize(seen,false);
 bool explicitDay=false;
 for(int w=0;w<ArraySize(pdWindows);w++) if(pdWindows[w].day==day) {
  explicitDay=true;
  for(int j=(int)((pdWindows[w].a-a)/300);j<(int)((pdWindows[w].b-a)/300);j++) expected[j]=true;
 }
 if(!explicitDay) ArrayInitialize(expected,true);
 int needed=0,have=0; for(int j=0;j<slots;j++) if(expected[j]) needed++;
 if(needed==0) { reason="NO_EXPECTED_TRADING_BARS"; return false; }
 for(int i=0;i<count;i++) {
  datetime utc; if(!ServerUTC(bars[i].time,utc)) { reason="UNMAPPED_HISTORY"; return false; }
  if(utc<a||utc>=b) continue;
  int k=(int)((utc-a)/300);
  if((long)(utc-a)%300!=0||k<0||k>=slots||!expected[k]) { reason="BAR_OUTSIDE_VERIFIED_SESSION_OR_GRID"; return false; }
  if(seen[k]) { reason="DUPLICATE_PD_BAR"; return false; }
  if(utc+300>now||bars[i].tick_volume<=0||!MathIsValidNumber(bars[i].open)||!MathIsValidNumber(bars[i].close)||!MathIsValidNumber(bars[i].low)||!MathIsValidNumber(bars[i].high)||bars[i].low<=0||bars[i].high<bars[i].low||bars[i].open<bars[i].low||bars[i].open>bars[i].high||bars[i].close<bars[i].low||bars[i].close>bars[i].high) { reason="INVALID_OR_UNCLOSED_PD_BAR"; return false; }
  seen[k]=true; have++; hi=MathMax(hi,bars[i].high); lo=MathMin(lo,bars[i].low);
 }
 if(have!=needed) { reason=StringFormat("PD_INCOMPLETE day=%s bars=%d expected=%d verified_windows=%d",TimeToString(day,TIME_DATE),have,needed,(int)explicitDay); hi=-DBL_MAX; lo=DBL_MAX; return false; }
 reason=explicitDay?"VERIFIED_WINDOWS_COMPLETE":"FULL_LONDON_DAY_COMPLETE"; return true;
}
bool SameTickPrice(double a,double b,double tick) {
 if(tick<=0||!MathIsValidNumber(a)||!MathIsValidNumber(b)) return false;
 double eps=MathMax(1e-12,tick*1e-6);
 if(MathAbs(a/tick-MathRound(a/tick))*tick>eps||MathAbs(b/tick-MathRound(b/tick))*tick>eps) return false;
 return MathAbs(a-b)<=eps;
}
bool ValidateSellTicks(MqlRates &bar,MqlTick &ticks[],int nt,double tick,double &askHigh,string &why) {
 askHigh=0;
 if(nt<=0||nt>ArraySize(ticks)||tick<=0) { why="TICKS_EMPTY_OR_INVALID_SIZE"; return false; }
 double bh=-DBL_MAX,bl=DBL_MAX; long previous=-1;
 for(int k=0;k<nt;k++) {
  long ms=ticks[k].time_msc;
  if(ms<(long)bar.time*1000||ms>=(long)(bar.time+300)*1000||ms<previous||ticks[k].time!=(datetime)(ms/1000)) { why="TICKS_OUTSIDE_BAR_OR_UNORDERED"; return false; }
  previous=ms;
  if(!MathIsValidNumber(ticks[k].ask)||!MathIsValidNumber(ticks[k].bid)||ticks[k].ask<=0||ticks[k].bid<=0||ticks[k].ask<ticks[k].bid||!SameTickPrice(ticks[k].ask,ticks[k].ask,tick)||!SameTickPrice(ticks[k].bid,ticks[k].bid,tick)) { why="INVALID_BID_ASK"; return false; }
  askHigh=MathMax(askHigh,ticks[k].ask); bh=MathMax(bh,ticks[k].bid); bl=MathMin(bl,ticks[k].bid);
 }
 if(!SameTickPrice(bh,bar.high,tick)||!SameTickPrice(bl,bar.low,tick)||!SameTickPrice(ticks[0].bid,bar.open,tick)||!SameTickPrice(ticks[nt-1].bid,bar.close,tick)) { why="BID_TICK_OHLC_MISMATCH"; return false; }
 // A quiet final 30 seconds is not evidence of missing data. OHLC/quotes/range are still validated.
 why="MATCHED_BID_OHLC_VALID_ASK"; return askHigh>0;
}
bool LoadSellAsk(MqlRates &bar,double &askHigh) {
 MqlTick ticks[]; ResetLastError();
 int nt=CopyTicksRange(_Symbol,ticks,COPY_TICKS_ALL,(ulong)bar.time*1000,(ulong)(bar.time+300)*1000-1);
 int error=GetLastError();
 if(nt<=0||error!=0) { Log(StringFormat("Reject SELL: TICK_REQUEST_FAILED count=%d error=%d",nt,error)); return false; }
 string why;
 if(!ValidateSellTicks(bar,ticks,nt,SymbolInfoDouble(_Symbol,SYMBOL_TRADE_TICK_SIZE),askHigh,why)) { Log("Reject SELL: "+why); return false; }
 DiagLog("ASK_VALIDATION",StringFormat("%s count=%d first_ms=%I64d last_ms=%I64d ask_high=%.5f",why,nt,ticks[0].time_msc,ticks[nt-1].time_msc,askHigh));
 return true;
}
datetime FreshServerTime() {
 datetime t=TimeCurrent(); MqlTick q;
 if(SymbolInfoTick(_Symbol,q)&&q.time>t) t=q.time;
 return t;
}
bool DefinitiveReject(uint r) {
 return r==TRADE_RETCODE_REQUOTE||r==TRADE_RETCODE_REJECT||r==TRADE_RETCODE_CANCEL||r==TRADE_RETCODE_INVALID||r==TRADE_RETCODE_INVALID_VOLUME||r==TRADE_RETCODE_INVALID_PRICE||r==TRADE_RETCODE_INVALID_STOPS||r==TRADE_RETCODE_TRADE_DISABLED||r==TRADE_RETCODE_MARKET_CLOSED||r==TRADE_RETCODE_NO_MONEY||r==TRADE_RETCODE_PRICE_CHANGED||r==TRADE_RETCODE_PRICE_OFF||r==TRADE_RETCODE_INVALID_FILL||r==TRADE_RETCODE_TOO_MANY_REQUESTS||r==TRADE_RETCODE_SERVER_DISABLES_AT||r==TRADE_RETCODE_CLIENT_DISABLES_AT;
}
bool FinalOrder(ENUM_ORDER_STATE s) { return s==ORDER_STATE_FILLED||s==ORDER_STATE_CANCELED||s==ORDER_STATE_REJECTED||s==ORDER_STATE_EXPIRED; }
int FlightResolution(bool finalState,ENUM_ORDER_STATE state,double initial,double remaining,double fills,bool incoming) {
 if(!finalState||fills<0) return -1;
 double reported=MathMax(0,initial-remaining);
 if(fills<1e-8) return state==ORDER_STATE_REJECTED||(state!=ORDER_STATE_FILLED&&reported<1e-8)?0:-1;
 if(fills+1e-8<reported) return -1; // history has not caught up with reported execution
 return incoming&&fills<LOT-1e-8?2:1;
}
bool ReadOrder(ulong ticket,OrderState &o) {
 ZeroMemory(o); if(ticket==0) return false;
 if(OrderSelect(ticket)) { o.found=true; o.active=true; o.state=(ENUM_ORDER_STATE)OrderGetInteger(ORDER_STATE); o.initial=OrderGetDouble(ORDER_VOLUME_INITIAL); o.remaining=OrderGetDouble(ORDER_VOLUME_CURRENT); return true; }
 if(!HistoryOrderSelect(ticket)) return false;
 o.found=true; o.active=false; o.state=(ENUM_ORDER_STATE)HistoryOrderGetInteger(ticket,ORDER_STATE); o.initial=HistoryOrderGetDouble(ticket,ORDER_VOLUME_INITIAL); o.remaining=HistoryOrderGetDouble(ticket,ORDER_VOLUME_CURRENT); return true;
}
ulong FindFlightOrder(Flight &f) {
 ulong candidate=0; int matches=0;
 ENUM_ORDER_TYPE type=f.side==1?ORDER_TYPE_BUY:ORDER_TYPE_SELL;
 for(int i=0;i<OrdersTotal();i++) {
  ulong t=OrderGetTicket(i); if(t==0||OrderGetString(ORDER_SYMBOL)!=_Symbol||(ulong)OrderGetInteger(ORDER_MAGIC)!=InpMagic||(ENUM_ORDER_TYPE)OrderGetInteger(ORDER_TYPE)!=type||OrderGetInteger(ORDER_TIME_SETUP_MSC)<f.sent_msc) continue;
  candidate=t; matches++;
 }
 if(!HistorySelect(f.sent-1,FreshServerTime())) return 0;
 for(int i=0;i<HistoryOrdersTotal();i++) {
  ulong t=HistoryOrderGetTicket(i); if(t==0||HistoryOrderGetString(t,ORDER_SYMBOL)!=_Symbol||(ulong)HistoryOrderGetInteger(t,ORDER_MAGIC)!=InpMagic||(ENUM_ORDER_TYPE)HistoryOrderGetInteger(t,ORDER_TYPE)!=type||HistoryOrderGetInteger(t,ORDER_TIME_SETUP_MSC)<f.sent_msc) continue;
  if(t==candidate) continue; candidate=t; matches++;
 }
 return matches==1?candidate:0;
}
void ConsumeExecuted(Setup &s) { if(!Used(s.a.id)) Consume(s.a); if(s.pair&&!Used(s.b.id)) Consume(s.b); }
void CaptureFlight(Flight &f,Setup &s,int side,ulong position,double volume,bool sent,MqlTradeResult &result,bool entry,datetime dispatched,long dispatchedMs) {
 ZeroMemory(f); f.active=true; f.setup=s; f.side=side; f.position=position; f.volume=volume; f.order=result.order; f.request_id=result.request_id;
 f.sent=dispatched; f.sent_msc=(long)MathMax((double)dispatchedMs,(double)((long)dispatched*1000));
 f.partial=result.retcode==TRADE_RETCODE_DONE_PARTIAL;
 f.delayed=entry&&(result.retcode!=TRADE_RETCODE_DONE&&result.retcode!=TRADE_RETCODE_DONE_PARTIAL);
 if(result.deal==0&&result.order==0&&DefinitiveReject(result.retcode)) f.active=false;
 if(entry&&result.deal>0) { ConsumeExecuted(s); SaveDLink(result.order,s,diagEntry,diagSL,diagTP); }
 if(!sent&&f.active) Log("Execution outcome unknown: no retry; waiting for order/deal reconciliation");
}
void ApplyRequestReport(Flight &f,MqlTradeResult &result,bool incoming) {
 if(result.order>0) { f.order=result.order; if(incoming) SaveDLink(result.order,f.setup,0,0,0); }
 if(incoming&&result.retcode==TRADE_RETCODE_DONE_PARTIAL) { f.partial=true; emergencyClose=true; }
 if(f.order==0&&result.deal==0&&DefinitiveReject(result.retcode)) {
  DiagFlight(incoming?"ENTRY_RESOLVED":"CLOSE_RESOLVED","MATCHED_REQUEST_DEFINITIVELY_REJECTED_NO_ORDER",f);
  f.active=false; if(!incoming) emergencyClose=true;
 }
 awaitingFill=entryFlight.active;
}
void ReconcileFlight(Flight &f,bool incoming) {
 if(!f.active) return;
 if(f.order==0) { f.order=FindFlightOrder(f); if(incoming&&f.order>0) SaveDLink(f.order,f.setup,0,0,0); }
 OrderState info; if(!ReadOrder(f.order,info)||info.active||!FinalOrder(info.state)) return;
 if(!HistorySelect(f.sent-1,FreshServerTime())) return;
 double filled=0;
 for(int i=0;i<HistoryDealsTotal();i++) {
  ulong d=HistoryDealGetTicket(i);
  if((ulong)HistoryDealGetInteger(d,DEAL_ORDER)!=f.order||HistoryDealGetString(d,DEAL_SYMBOL)!=_Symbol||(ulong)HistoryDealGetInteger(d,DEAL_MAGIC)!=InpMagic) continue;
  ENUM_DEAL_ENTRY e=(ENUM_DEAL_ENTRY)HistoryDealGetInteger(d,DEAL_ENTRY);
  if((incoming&&(e==DEAL_ENTRY_IN||e==DEAL_ENTRY_INOUT))||(!incoming&&(e==DEAL_ENTRY_OUT||e==DEAL_ENTRY_OUT_BY||e==DEAL_ENTRY_INOUT))) filled+=HistoryDealGetDouble(d,DEAL_VOLUME);
 }
 int resolution=FlightResolution(true,info.state,info.initial,info.remaining,filled,incoming);
 if(resolution<0) return;
 if(resolution==0) {
  DiagFlight(incoming?"ENTRY_RESOLVED":"CLOSE_RESOLVED","FINAL_WITHOUT_EXECUTION",f);
  f.active=false; if(!incoming) emergencyClose=true;
 } else {
  if(incoming) {
   ConsumeExecuted(f.setup);
   if(resolution==2||f.partial||f.delayed) { emergencyClose=true; Log(resolution==2||f.partial?"Partial entry: cancel remainder and close":"Delayed fill: preserve baseline emergency closure"); }
  } else if(PositionSelectByTicket(f.position)&&PositionGetDouble(POSITION_VOLUME)>=f.volume-1e-8) return;
  DiagFlight(incoming?"ENTRY_RESOLVED":"CLOSE_RESOLVED",resolution==2?"PARTIAL_EXECUTION":"FINAL_WITH_EXECUTION",f);
  f.active=false;
 }
 awaitingFill=entryFlight.active;
}
void CancelEntryRemainder() {
 if(!entryFlight.active||entryFlight.order==0) return;
 if(!OrderSelect(entryFlight.order)) return;
 datetime now=FreshServerTime(); if(now==lastCancelAttempt) return; lastCancelAttempt=now;
 bool ok=trade.OrderDelete(entryFlight.order);
 Log(StringFormat("Cancel entry remainder order=%I64u sent=%d retcode=%u %s",entryFlight.order,(int)ok,trade.ResultRetcode(),trade.ResultRetcodeDescription()));
}
void RebasePositions(Setup &s) {
 MqlTick q; double sl,tp; bool located=false;
 for(int i=PositionsTotal()-1;i>=0;i--) {
  ulong ticket=PositionGetTicket(i); if(ticket==0||!OwnSelected()) continue;
  located=true; double actual=PositionGetDouble(POSITION_PRICE_OPEN);
  if(!SymbolInfoTick(_Symbol,q)||!Geometry(s,actual,sl,tp)) { ForceClose("execution violated sweep protection"); return; }
  if(MathAbs(PositionGetDouble(POSITION_SL)-sl)<_Point/2&&MathAbs(PositionGetDouble(POSITION_TP)-tp)<_Point/2) continue;
  if(!StopsLegal(s.side,sl,tp,q,true)||!trade.PositionModify(ticket,sl,tp)||!Success()) { ForceClose("cannot set exact stops from execution price"); return; }
  MqlTradeResult result; trade.Result(result); DiagTrade("PROTECTION",result.comment,s,result,actual,sl,tp,ticket);
 }
 if(!located) Log("Position not visible/open after execution; request remains reconciled by order/deal history");
}
bool CurrentTemporalGate(Setup &s,datetime server,datetime &utc) {
 if(!ServerUTC(server,utc)) { Log("Reject: FINAL_SERVER_UTC_UNMAPPED"); return false; }
 if(!Session(utc)||WeeklyClosed(utc)) { Log("Reject: FINAL_SESSION_OR_WEEKLY_CUTOFF"); return false; }
 if(!NewsAllowed(utc)) return false;
 if(utc>=s.a.expires||Used(s.a.id)||(s.pair&&(utc>=s.b.expires||Used(s.b.id)))) { Log("Reject: FINAL_LEVEL_EXPIRED_OR_USED"); return false; }
 return true;
}

void Enter(Setup &s,datetime utc) {
 diagSetup=s;
 ReconcileFlight(entryFlight,true); ReconcileFlight(closeFlight,false);
 if(awaitingFill||closeFlight.active||HasPosition()) { Log("Reject: existing EA position or unresolved order"); return; }
 MqlTick q; if(!SymbolInfoTick(_Symbol,q)||q.bid<=0||q.ask<q.bid) { Log("Reject: invalid entry quote"); return; }
 datetime server=FreshServerTime();
 if(!CurrentTemporalGate(s,server,utc)) return;
 if(StopsToday(utc)>=2) { Log(DailyRejectReason(false)); return; }
 double spread=q.ask-q.bid;
 if(spread<0||spread>14*P+1e-10) { Log("Reject: spread above 14 points"); return; }
 double entry=s.side==1?q.ask:q.bid,sl,tp;
 bool geometry=Geometry(s,entry,sl,tp); diagEntry=entry; diagSL=sl; diagTP=tp;
 if(!geometry) { Log("Reject: entry/extreme >40 points or stop reserve <10 points"); return; }
 if(!StopsLegal(s.side,sl,tp,q)) { Log("Reject: broker stop distance/tick size incompatible"); return; }
 double margin=0; ENUM_ORDER_TYPE type=s.side==1?ORDER_TYPE_BUY:ORDER_TYPE_SELL;
 if(!OrderCalcMargin(type,_Symbol,LOT,entry,margin)||margin>AccountInfoDouble(ACCOUNT_MARGIN_FREE)) { Log("Reject: insufficient free margin/calculation failed"); return; }
 // No CSV I/O between the final time check and dispatch; diagnostics are queued until after decisions.
 MqlTick finalQuote;
 if(!SymbolInfoTick(_Symbol,finalQuote)||finalQuote.time_msc!=q.time_msc||finalQuote.bid!=q.bid||finalQuote.ask!=q.ask) { Log("Reject: QUOTE_CHANGED_DURING_PREFLIGHT"); return; }
 server=FreshServerTime();
 if(!CurrentTemporalGate(s,server,utc)) return;
 if(StopsToday(utc)>=2) { Log(DailyRejectReason(true)); return; }
 MqlTick dispatchQuote;
 if(!SymbolInfoTick(_Symbol,dispatchQuote)||dispatchQuote.time_msc!=q.time_msc||dispatchQuote.bid!=q.bid||dispatchQuote.ask!=q.ask) { Log("Reject: QUOTE_CHANGED_DURING_FINAL_HISTORY_CHECK"); return; }
 server=FreshServerTime();
 if(!CurrentTemporalGate(s,server,utc)) return;
 datetime expectedBar=lastbar;
 if(iTime(_Symbol,PERIOD_M5,0)!=expectedBar||server<expectedBar||server-expectedBar>30) { Log("Reject: FINAL_BAR_STALE_OR_LATE"); return; }
 diagEntry=entry; diagSL=sl; diagTP=tp;
 submitted=s;
 bool sent=s.side==1?trade.Buy(LOT,_Symbol,entry,sl,tp,"LS v1 BUY"):trade.Sell(LOT,_Symbol,entry,sl,tp,"LS v1 SELL");
 MqlTradeResult result; trade.Result(result);
 CaptureFlight(entryFlight,s,s.side,0,LOT,sent,result,true,server,finalQuote.time_msc); awaitingFill=entryFlight.active;
 SaveDLink(result.order,s,entry,sl,tp);
 DiagTrade("ENTRY_REQUEST",result.comment,s,result,entry,sl,tp,0);
 Log(StringFormat("Order side=%d levels=%s/%s entry=%.5f SL=%.5f TP=%.5f result=%u %s",s.side,s.a.id,s.pair?s.b.id:"-",entry,sl,tp,result.retcode,result.comment));
 if(result.retcode==TRADE_RETCODE_DONE_PARTIAL) { ForceClose("partial fill incompatible with fixed volume"); return; }
 if(sent&&(result.retcode==TRADE_RETCODE_DONE)) {
  if(result.deal>0) ConsumeExecuted(s);
  RebasePositions(s);
 }
 ReconcileFlight(entryFlight,true);
}
int OnInit() {
 if(!Testing()) { Log("FIXED V1: Strategy Tester only; live/demo chart trading prohibited"); return INIT_FAILED; }
 if(InpLevels!=Independent||InpEntry!=Fast||InpSignal!=Basic) { Log("Fixed audit profile requires Independent/Fast/Basic"); return INIT_PARAMETERS_INCORRECT; }
 if(_Digits!=5||MathAbs(_Point-P)>1e-12) { Log("This fixed profile requires five-digit EURUSD, Point=0.00001"); return INIT_PARAMETERS_INCORRECT; }
 if(InpMagic==0 || InpDeviationPoints<0) { Log("Magic must be nonzero and deviation nonnegative"); return INIT_PARAMETERS_INCORRECT; }
 if(_Symbol!=InpSymbol || StringFind(_Symbol,"EURUSD")!=0 || _Period!=PERIOD_M5) { Log("Attach to exact configured EURUSD symbol, M5"); return INIT_PARAMETERS_INCORRECT; }
 if(SymbolInfoInteger(_Symbol,SYMBOL_TRADE_EXEMODE)==SYMBOL_TRADE_EXECUTION_EXCHANGE) { Log("Exchange execution unsupported; use the FxPro Forex symbol"); return INIT_PARAMETERS_INCORRECT; }
 double step=SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_STEP),tick=SymbolInfoDouble(_Symbol,SYMBOL_TRADE_TICK_SIZE);
 if(step<=0||tick<=0||LOT<SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_MIN)||LOT>SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_MAX)||MathAbs(LOT/step-MathRound(LOT/step))>1e-8 || _Digits<5) { Log("Broker symbol incompatible with fixed volume/point convention"); return INIT_PARAMETERS_INCORRECT; }
 prefix=StringFormat("LS1.%I64d.%I64u.",AccountInfoInteger(ACCOUNT_LOGIN),InpMagic);
 if(StringLen(prefix)>35) { Log("Magic too long for persistent level IDs"); return INIT_PARAMETERS_INCORRECT; }
 initialBalance=AccountInfoDouble(ACCOUNT_BALANCE); DiagOpen();
 if(!LoadOffsets()||!LoadNews()||!LoadEarly()||!InpAcceptWeeklySchedule) { Log("INIT blocked: provide valid calendars and explicitly accept weekly/holiday schedule; read README"); return INIT_PARAMETERS_INCORRECT; }
 LoadPDWindows();
 calendarOK=true; pending.valid=false;
 emergencyClose=!Testing() && GlobalVariableCheck(prefix+"emergency");
 trade.SetExpertMagicNumber(InpMagic); trade.SetDeviationInPoints(InpDeviationPoints); trade.SetTypeFillingBySymbol(_Symbol); trade.SetAsyncMode(false);
 lastbar=iTime(_Symbol,PERIOD_M5,0); // Do not trade a stale candle on attachment
 if(!Testing() && GlobalVariableCheck(prefix+"bar")) lastbar=(datetime)GlobalVariableGet(prefix+"bar");
 Log(StringFormat("Initialized fixed v1. Independent/Fast/Basic; fixed 0.01 lot, SL50 TP%d; tester only; calendar rules EU/US contemporary DST (2007 onward).",TP_POINTS));
 return INIT_SUCCEEDED;
}
void TradingTick() {
 if(!calendarOK) return;
 if(emergencyClose) {
  emergencyClose=false; ForceClose("retry emergency closure");
  if(emergencyClose) return;
  if(!Testing()) { GlobalVariableDel(prefix+"emergency"); GlobalVariablesFlush(); }
 }
 datetime utc;
 if(!ServerUTC(FreshServerTime(),utc)) { Log("BLOCKED: server time missing/ambiguous; cannot evaluate closure calendar"); return; }
 if(WeeklyClosed(utc)) { pending.valid=false; ForceClose("weekly/early market cutoff"); }
 datetime current=iTime(_Symbol,PERIOD_M5,0);
 if(current==0||current==lastbar) return;
 datetime old=lastbar; lastbar=current;
 if(!Testing()) { GlobalVariableSet(prefix+"bar",(double)current); GlobalVariablesFlush(); }
 MqlRates r[]; ArraySetAsSeries(r,true);
 if(CopyRates(_Symbol,PERIOD_M5,0,3,r)!=3) { pending.valid=false; return; }
 datetime open; if(!ServerUTC(r[1].time,open)) { pending.valid=false; return; }
 // No stale entries after terminal downtime, market gaps, or a late first tick.
 if(r[1].time!=old || current-r[1].time!=300 || TimeCurrent()-current>30) {
  pending.valid=false; Log("Reject: gap/restart/first tick later than 30 seconds"); return;
 }
 if(InpEntry==Confirmed && pending.valid) {
  Setup p=pending; pending.valid=false;
  bool next=r[1].time==p.bar+300;
  bool confirms=p.side==1?r[1].close>p.high:r[1].close<p.low;
  if(next&&confirms) Enter(p,utc); else Log("Reject: next candle did not confirm");
 }
 if(!BuildLevels(utc)) return;
 Setup s; ZeroMemory(s); if(!SelectSetup(r[1],open,utc,s)) { Log("No eligible liquidity sweep on closed M5"); return; }
 diagSetup=s; diagEntry=0; diagSL=0; diagTP=0;
 DiagLog("SIGNAL","LIQUIDITY_SWEEP_SELECTED");
 if(s.side==-1 && !LoadSellAsk(r[1],s.askHigh)) return;
 if(InpEntry==Fast) Enter(s,utc);
 else { pending=s; Log("Sweep found: waiting for exactly next M5 close"); }
}
void OnTradeTransaction(const MqlTradeTransaction &trans,const MqlTradeRequest &request,const MqlTradeResult &result) {
 if(trans.type==TRADE_TRANSACTION_REQUEST&&request.symbol==_Symbol&&request.magic==InpMagic&&request.action==TRADE_ACTION_DEAL) {
  if(entryFlight.active&&entryFlight.request_id>0&&entryFlight.request_id==result.request_id&&request.position==0) ApplyRequestReport(entryFlight,result,true);
  if(closeFlight.active&&closeFlight.request_id>0&&closeFlight.request_id==result.request_id&&request.position==closeFlight.position) ApplyRequestReport(closeFlight,result,false);
 }
 if(trans.type==TRADE_TRANSACTION_DEAL_ADD&&trans.deal>0&&HistoryDealSelect(trans.deal)) {
  string symbol=HistoryDealGetString(trans.deal,DEAL_SYMBOL);
  ulong magic=(ulong)HistoryDealGetInteger(trans.deal,DEAL_MAGIC);
  if(symbol==_Symbol&&magic==InpMagic) {
   ENUM_DEAL_ENTRY e=(ENUM_DEAL_ENTRY)HistoryDealGetInteger(trans.deal,DEAL_ENTRY);
   ulong order=(ulong)HistoryDealGetInteger(trans.deal,DEAL_ORDER);
   datetime dealTime=(datetime)HistoryDealGetInteger(trans.deal,DEAL_TIME);
   if((e==DEAL_ENTRY_IN||e==DEAL_ENTRY_INOUT)&&entryFlight.active&&(entryFlight.order==order||entryFlight.order==0)) {
    if(entryFlight.order==0) entryFlight.order=order;
    SaveDLink(order,entryFlight.setup,0,0,0);
   }
   DiagDeal(trans.deal);
   if(e==DEAL_ENTRY_IN||e==DEAL_ENTRY_INOUT) {
    bool belongs=entryFlight.active&&(entryFlight.order==order||entryFlight.order==0);
    if(belongs) {
     if(entryFlight.order==0) { entryFlight.order=order; SaveDLink(order,entryFlight.setup,0,0,0); }
     ConsumeExecuted(entryFlight.setup);
     if(entryFlight.delayed||entryFlight.partial) emergencyClose=true;
     else RebasePositions(entryFlight.setup);
    }
    datetime utc;
    if(!ServerUTC(dealTime,utc)||!Session(utc)||WeeklyClosed(utc)||!NewsAllowed(utc)||e==DEAL_ENTRY_INOUT) { emergencyClose=true; Log("Unexpected fill/reversal outside allowed execution state: emergency close queued"); }
   }
  }
 }
 // Includes ORDER_DELETE/HISTORY_ADD/REQUEST; cancellation without a DEAL can resolve.
 ReconcileFlight(entryFlight,true); ReconcileFlight(closeFlight,false);
 awaitingFill=entryFlight.active;
}
// ---- Read-only diagnostic layer. Errors disable diagnostics, never trading. ----
struct DRow {
 string event,reason,quality;
 Setup setup;
 ulong order,deal,position;
 double entry,sl,tp,volume,profit,commission,swap,fee,positionNet,duration,mfe,mae;
 long opened,closed,ticks,first,last;
 long replayFrom,replayTo,seedFrom,seedTo,seedTick,mfeTick,maeTick;
 double mfeBid,mfeAsk,maeBid,maeAsk;
 string replayBasis,replayPhase; bool mfeSeed,maeSeed;
 uint retcode;
 bool dealValues,positionValues,excursionValues;
 int side;
};
string DStamp(datetime t) { return t>0?TimeToString(t,TIME_DATE|TIME_SECONDS):""; }
string DU(ulong n) { return n>0?StringFormat("%I64u",n):""; }
string DN(double x,int digits=8) { return DoubleToString(x,digits); }
string LevelType(Level &l) {
 if(l.id=="") return "";
 string cat=l.category==0?"Swing_M15":(l.category==1?"Asian":"Previous_Day");
 return cat+(l.side==1?"_Low":"_High");
}
void DCell(string &line,string x) { StringReplace(x,"\"","\"\""); if(line!="") line+=","; line+="\""+x+"\""; }
void DiagError(string reason) {
 if(!diagFailed) Print("LS fixed v1 | DIAGNOSTICS FAILED: ",reason,"; trading rules unchanged, see tester log");
 diagFailed=true; ArrayResize(diagQueue,0);
}
void DQueue(string line) {
 if(!InpDiagnosticsEnabled||diagFailed||diagFile==INVALID_HANDLE) return;
 int n=ArraySize(diagQueue);
 if(n>=10000) { DiagError("queue overflow"); return; }
 ArrayResize(diagQueue,n+1); diagQueue[n]=line;
}
void WriteD(DRow &r) {
 if(!InpDiagnosticsEnabled||diagFailed||diagFile==INVALID_HANDLE) return;
 datetime t=FreshServerTime(),utc=0; bool mapped=ServerUTC(t,utc);
 MqlTick q; ZeroMemory(q); SymbolInfoTick(_Symbol,q);
 string line="";
 DCell(line,diagRun); DCell(line,r.event); DCell(line,r.reason); DCell(line,DStamp(t)); DCell(line,mapped?DStamp(utc):"");
 DCell(line,DStamp(r.setup.bar)); DCell(line,r.opened>0?DStamp((datetime)(r.opened/1000)):""); DCell(line,r.closed>0?DStamp((datetime)(r.closed/1000)):"");
 int side=r.side!=0?r.side:r.setup.side;
 DCell(line,side==1?"BUY":(side==-1?"SELL":""));
 DCell(line,LevelType(r.setup.a)); DCell(line,r.setup.a.id); DCell(line,r.setup.a.id!=""?DN(r.setup.a.price,_Digits):"");
 DCell(line,r.setup.pair?LevelType(r.setup.b):""); DCell(line,r.setup.pair?r.setup.b.id:""); DCell(line,r.setup.pair?DN(r.setup.b.price,_Digits):"");
 DCell(line,DU(r.order)); DCell(line,DU(r.deal)); DCell(line,DU(r.position));
 DCell(line,r.entry>0?DN(r.entry,_Digits):""); DCell(line,r.sl>0?DN(r.sl,_Digits):""); DCell(line,r.tp>0?DN(r.tp,_Digits):"");
 bool quote=r.event!="DEAL"&&r.event!="DEAL_FINAL"&&r.event!="POSITION_SUMMARY"&&q.bid>0&&q.ask>=q.bid;
 DCell(line,quote?DN(q.bid,_Digits):""); DCell(line,quote?DN(q.ask,_Digits):""); DCell(line,quote?DN((q.ask-q.bid)/P,2):"");
 DCell(line,r.volume>0?DN(r.volume):"");
 DCell(line,r.dealValues?DN(r.profit):""); DCell(line,r.dealValues?DN(r.commission):""); DCell(line,r.dealValues?DN(r.swap):""); DCell(line,r.dealValues?DN(r.fee):""); DCell(line,r.dealValues?DN(r.profit+r.commission+r.swap+r.fee):"");
 DCell(line,r.positionValues?DN(r.positionNet):""); DCell(line,r.positionValues&&r.duration>=0?DN(r.duration,3):"");
 DCell(line,r.excursionValues?DN(r.mfe,4):""); DCell(line,r.excursionValues?DN(r.mae,4):""); DCell(line,r.quality);
 DCell(line,r.ticks>0?StringFormat("%I64d",r.ticks):""); DCell(line,r.first>0?StringFormat("%I64d",r.first):""); DCell(line,r.last>0?StringFormat("%I64d",r.last):"");
 DCell(line,r.retcode>0?IntegerToString((int)r.retcode):"");
 DCell(line,"Independent/Fast/Basic;SL50;TP100;lot0.01");
 DCell(line,r.replayBasis);
 DCell(line,r.replayFrom>0?StringFormat("%I64d",r.replayFrom):""); DCell(line,r.replayTo>0?StringFormat("%I64d",r.replayTo):"");
 DCell(line,r.seedTo>0?StringFormat("%I64d",r.seedFrom):""); DCell(line,r.seedTo>0?StringFormat("%I64d",r.seedTo):"");
 DCell(line,r.seedTick>0?StringFormat("%I64d",r.seedTick):"");
 DCell(line,r.excursionValues&&r.mfeTick>0?StringFormat("%I64d",r.mfeTick):"");
 DCell(line,r.excursionValues&&r.mfeTick>0?DN(r.mfeBid,_Digits):""); DCell(line,r.excursionValues&&r.mfeTick>0?DN(r.mfeAsk,_Digits):"");
 DCell(line,r.excursionValues?(r.mfeTick>0?(r.mfeSeed?"SEED_ASOF_ENTRY":"IN_WINDOW_TICK"):"NO_POSITIVE_MOVE"):"");
 DCell(line,r.excursionValues&&r.maeTick>0?StringFormat("%I64d",r.maeTick):"");
 DCell(line,r.excursionValues&&r.maeTick>0?DN(r.maeBid,_Digits):""); DCell(line,r.excursionValues&&r.maeTick>0?DN(r.maeAsk,_Digits):"");
 DCell(line,r.excursionValues?(r.maeTick>0?(r.maeSeed?"SEED_ASOF_ENTRY":"IN_WINDOW_TICK"):"NO_ADVERSE_MOVE"):"");
 DCell(line,r.opened>0?StringFormat("%I64d",r.opened):""); DCell(line,r.closed>0?StringFormat("%I64d",r.closed):"");
 DCell(line,r.replayPhase);
 DQueue(line);
}
void DiagLog(string event,string reason) {
 if(!InpDiagnosticsEnabled||diagFailed||diagFile==INVALID_HANDLE) return;
 datetime bucket=(datetime)(((long)TimeCurrent()/300)*300);
 if(event=="LOG"&&reason==lastDiagReason&&bucket==lastDiagBucket) return;
 if(event=="LOG") { lastDiagReason=reason; lastDiagBucket=bucket; }
 DRow r; ZeroMemory(r); r.event=event; r.reason=reason; r.setup=diagSetup; r.entry=diagEntry; r.sl=diagSL; r.tp=diagTP; WriteD(r);
}
void DiagOpen() {
 if(!InpDiagnosticsEnabled) return;
 FolderCreate("LiquiditySweep"); FolderCreate("LiquiditySweep\\Diagnostics");
 diagRun=StringFormat("%I64u_%I64u",GetTickCount64(),GetMicrosecondCount());
 diagStem="LiquiditySweep\\Diagnostics\\LS_fixed_v1_Independent_Fast_Basic_"+TimeToString(TimeCurrent(),TIME_DATE)+"_"+diagRun;
 diagPath=diagStem+"_RUNNING.csv";
 if(FileIsExist(diagPath)) { DiagError("filename collision"); return; }
 ResetLastError(); diagFile=FileOpen(diagPath,FILE_WRITE|FILE_TXT|FILE_ANSI|FILE_SHARE_READ,',',CP_UTF8);
 if(diagFile==INVALID_HANDLE) { DiagError("FileOpen error="+IntegerToString(GetLastError())); return; }
 DQueue("run_id,event,reason,event_server,event_utc,signal_bar_server,entry_time_server,exit_time_server,side,level_type,level_id,level_price,second_level_type,second_level_id,second_level_price,order_id,deal_id,position_id,entry_price,sl,tp,bid,ask,spread_points,volume,profit,commission,swap,fee,deal_net,position_net,duration_seconds,mfe_points,mae_points_positive,excursion_quality,ticks_read,first_tick_msc,last_tick_msc,retcode,profile,replay_time_basis,replay_from_msc,replay_to_msc,seed_from_msc,seed_to_msc,seed_tick_msc,mfe_tick_msc,mfe_bid,mfe_ask,mfe_origin,mae_tick_msc,mae_bid,mae_ask,mae_origin,entry_deal_time_msc,exit_deal_time_msc,replay_phase");
 Print("LS fixed v1 | diagnostic CSV relative to local tester agent MQL5\\Files: ",diagPath,"; data path=",TerminalInfoString(TERMINAL_DATA_PATH));
}
void DiagFlush() {
 if(!InpDiagnosticsEnabled||diagFailed||diagFile==INVALID_HANDLE) return;
 int n=ArraySize(diagQueue);
 for(int i=0;i<n;i++) {
  ResetLastError(); if(FileWriteString(diagFile,diagQueue[i]+"\r\n")==0||GetLastError()!=0) { DiagError("CSV write error="+IntegerToString(GetLastError())); return; }
 }
 ArrayResize(diagQueue,0);
 if(n>0) { ResetLastError(); FileFlush(diagFile); if(GetLastError()!=0) DiagError("FileFlush error="+IntegerToString(GetLastError())); }
}
void SaveDLink(ulong order,Setup &s,double entry,double sl,double tp) {
 if(!InpDiagnosticsEnabled||order==0) return;
 for(int i=0;i<ArraySize(diagLinks);i++) if(diagLinks[i].order==order) return;
 int n=ArraySize(diagLinks); ArrayResize(diagLinks,n+1); diagLinks[n].order=order; diagLinks[n].setup=s; diagLinks[n].entry=entry; diagLinks[n].sl=sl; diagLinks[n].tp=tp; diagLinks[n].position=0;
}
int FindDLink(ulong order,ulong position) {
 for(int i=ArraySize(diagLinks)-1;i>=0;i--) if((order>0&&diagLinks[i].order==order)||(position>0&&diagLinks[i].position==position)) return i;
 return -1;
}
void DSetupForPosition(ulong position,Setup &s) { int i=FindDLink(0,position); if(i>=0) s=diagLinks[i].setup; }
void DiagTrade(string event,string reason,Setup &s,MqlTradeResult &result,double entry,double sl,double tp,ulong position) {
 DRow r; ZeroMemory(r); r.event=event; r.reason=reason; r.setup=s; r.order=result.order; r.deal=result.deal; r.position=position; r.entry=entry; r.sl=sl; r.tp=tp; r.retcode=result.retcode; WriteD(r);
}
void DiagFlight(string event,string reason,Flight &f) {
 DRow r; ZeroMemory(r); r.event=event; r.reason=reason; r.setup=f.setup; r.order=f.order; r.volume=f.volume; WriteD(r);
}
int DPositionIndex(ulong id) {
 for(int i=0;i<ArraySize(diagPositions);i++) if(diagPositions[i].id==id) return i;
 int n=ArraySize(diagPositions); ArrayResize(diagPositions,n+1); ZeroMemory(diagPositions[n]); diagPositions[n].id=id; return n;
}
void DiagDeal(ulong ticket,bool finalSnapshot=false) {
 if(!InpDiagnosticsEnabled||diagFailed||diagFile==INVALID_HANDLE) return;
 bool logged=false;
 for(int i=0;i<ArraySize(diagDeals);i++) if(diagDeals[i]==ticket) { logged=true; break; }
 if(logged&&!finalSnapshot) return;
 ENUM_DEAL_TYPE type=(ENUM_DEAL_TYPE)HistoryDealGetInteger(ticket,DEAL_TYPE);
 if(HistoryDealGetString(ticket,DEAL_SYMBOL)!=_Symbol||(ulong)HistoryDealGetInteger(ticket,DEAL_MAGIC)!=InpMagic||(type!=DEAL_TYPE_BUY&&type!=DEAL_TYPE_SELL)) return;
 DRow r; ZeroMemory(r); r.event=finalSnapshot?"DEAL_FINAL":"DEAL"; r.reason=EnumToString((ENUM_DEAL_REASON)HistoryDealGetInteger(ticket,DEAL_REASON)); r.deal=ticket;
 r.order=(ulong)HistoryDealGetInteger(ticket,DEAL_ORDER); r.position=(ulong)HistoryDealGetInteger(ticket,DEAL_POSITION_ID);
 ENUM_DEAL_ENTRY entry=(ENUM_DEAL_ENTRY)HistoryDealGetInteger(ticket,DEAL_ENTRY);
 long ms=HistoryDealGetInteger(ticket,DEAL_TIME_MSC); double price=HistoryDealGetDouble(ticket,DEAL_PRICE);
 r.volume=HistoryDealGetDouble(ticket,DEAL_VOLUME); r.dealValues=true;
 r.profit=HistoryDealGetDouble(ticket,DEAL_PROFIT); r.commission=HistoryDealGetDouble(ticket,DEAL_COMMISSION); r.swap=HistoryDealGetDouble(ticket,DEAL_SWAP); r.fee=HistoryDealGetDouble(ticket,DEAL_FEE);
 int link=FindDLink(r.order,r.position);
 if(link>=0) {
  r.setup=diagLinks[link].setup;
  if(entry==DEAL_ENTRY_IN||entry==DEAL_ENTRY_INOUT) diagLinks[link].position=r.position;
 }
 int k=DPositionIndex(r.position);
 diagPositions[k].net+=r.profit+r.commission+r.swap+r.fee;
 if(entry==DEAL_ENTRY_IN) {
  r.entry=price; r.opened=ms; r.side=type==DEAL_TYPE_BUY?1:-1;
  diagPositions[k].side=r.side; diagPositions[k].entries++; diagPositions[k].volumeIn+=r.volume; diagPositions[k].entrySum+=price*r.volume;
  if(diagPositions[k].opened==0||ms<diagPositions[k].opened) diagPositions[k].opened=ms;
 } else if(entry==DEAL_ENTRY_OUT||entry==DEAL_ENTRY_OUT_BY) {
  r.closed=ms; diagPositions[k].exits++; diagPositions[k].volumeOut+=r.volume;
  if(ms>diagPositions[k].closed) diagPositions[k].closed=ms;
  if(diagPositions[k].closeReason!="") diagPositions[k].closeReason+=";";
  diagPositions[k].closeReason+=r.reason;
 } else { diagPositions[k].entries+=2; r.quality="UNEXPECTED_INOUT_REQUIRES_REVIEW"; }
 r.reason+=";"+EnumToString(entry)+";price="+DN(price,_Digits);
 WriteD(r);
 if(!logged) { int n=ArraySize(diagDeals); ArrayResize(diagDeals,n+1); diagDeals[n]=ticket; }
}
// Pure, direction-aware excursion update. Price points, not money and not after commission.
void Excursion(int side,double entry,double bid,double ask,double &mfe,double &mae) {
 double value=(side==1?bid-entry:entry-ask)/P;
 mfe=MathMax(mfe,value); mae=MathMax(mae,-value);
}
// A native-clock interval crossing a calendar gap/change cannot be replayed safely as one range.
bool ReplayCalendarStable(datetime a,datetime b,int seconds) {
 datetime cursor=a;
 for(int i=0;i<ArraySize(offsets);i++) {
  if(offsets[i].b<=cursor) continue;
  if(offsets[i].a>cursor||offsets[i].seconds!=seconds) return false;
  if(offsets[i].b>b) return true;
  cursor=offsets[i].b;
 }
 return false;
}
void TrackReplayExcursion(int side,double entry,MqlTick &q,bool seed,DRow &r) {
 double value=(side==1?q.bid-entry:entry-q.ask)/P;
 if(value>r.mfe) { r.mfeTick=q.time_msc; r.mfeBid=q.bid; r.mfeAsk=q.ask; r.mfeSeed=seed&&q.time_msc<r.replayFrom; }
 if(-value>r.mae) { r.maeTick=q.time_msc; r.maeBid=q.bid; r.maeAsk=q.ask; r.maeSeed=seed&&q.time_msc<r.replayFrom; }
 Excursion(side,entry,q.bid,q.ask,r.mfe,r.mae);
}
bool ReplayExcursions(DPosition &p,double entry,DRow &r) {
 r.replayBasis="SERVER_NATIVE_DEAL_TIME_MSC"; r.replayPhase="WINDOW_VALIDATION"; r.replayFrom=p.opened; r.replayTo=p.closed;
 if(p.entries!=1||p.exits<1||p.opened<=0||p.closed<p.opened||MathAbs(p.volumeIn-p.volumeOut)>1e-8||
    (p.side!=1&&p.side!=-1)||!MathIsValidNumber(entry)||entry<=0) { r.quality="INCOMPLETE_POSITION_OR_INVALID_NATIVE_WINDOW"; return false; }
 datetime openedUTC,closedUTC;
 if(!ServerUTC((datetime)(p.opened/1000),openedUTC)||!ServerUTC((datetime)(p.closed/1000),closedUTC)||closedUTC<openedUTC) { r.quality="ENTRY_EXIT_TIME_UNMAPPED_OR_AMBIGUOUS"; return false; }
 int seconds=(int)((datetime)(p.opened/1000)-openedUTC);
 if(!ReplayCalendarStable(openedUTC,closedUTC,seconds)) { r.quality="REPLAY_CLOCK_CHANGE_OR_CALENDAR_GAP_UNVERIFIED"; return false; }
 // FxPro run evidence: CopyTicksRange uses the SAME native labels as DEAL/bar times.
 // UTC is checked above only for calendar ambiguity. Do NOT subtract the offset in tick queries.
 long openedMSC=p.opened,closedMSC=p.closed;
 r.seedFrom=(long)MathMax((double)0,(double)(openedMSC-300000)); r.seedTo=openedMSC;
 MqlTick seed[]; r.replayPhase="SEED_REQUESTED";
 ResetLastError(); int ns=CopyTicksRange(_Symbol,seed,COPY_TICKS_ALL,(ulong)r.seedFrom,(ulong)r.seedTo); int error=GetLastError();
 if(ns<=0||ns>ArraySize(seed)||error!=0) { r.quality="ENTRY_QUOTE_HISTORY_UNAVAILABLE error="+IntegerToString(error); return false; }
 MqlTick q; ZeroMemory(q); long prev=r.seedFrom-1;
 for(int i=0;i<ns;i++) {
  if(seed[i].time_msc<r.seedFrom||seed[i].time_msc>openedMSC||seed[i].time_msc<prev||seed[i].time!=(datetime)(seed[i].time_msc/1000)) { r.quality="INVALID_ENTRY_SEED_ORDER_OR_RANGE"; return false; }
  prev=seed[i].time_msc; q=seed[i];
 }
 if(q.time_msc<=0||!MathIsValidNumber(q.bid)||!MathIsValidNumber(q.ask)||q.bid<=0||q.ask<q.bid) { r.quality="NO_VALID_ASOF_ENTRY_QUOTE"; return false; }
 r.mfe=0; r.mae=0; r.mfeTick=0; r.maeTick=0; r.mfeSeed=false; r.maeSeed=false;
 r.seedTick=q.time_msc; TrackReplayExcursion(p.side,entry,q,true,r);
 r.first=q.time_msc; r.last=q.time_msc; r.ticks=ns;
 for(long a=openedMSC;a<=closedMSC;) {
  long b=(long)MathMin((double)closedMSC,(double)(a+299999)); MqlTick ticks[];
  r.replayPhase="MAIN_REQUESTED";
  ResetLastError(); int n=CopyTicksRange(_Symbol,ticks,COPY_TICKS_ALL,(ulong)a,(ulong)b); error=GetLastError();
  if(n<0||n>ArraySize(ticks)||error!=0) { r.quality="EXCURSION_HISTORY_UNAVAILABLE error="+IntegerToString(error); return false; }
  long previous=a-1;
  for(int i=0;i<n;i++) {
   if(ticks[i].time_msc<a||ticks[i].time_msc>b||ticks[i].time_msc<previous||ticks[i].time!=(datetime)(ticks[i].time_msc/1000)||!MathIsValidNumber(ticks[i].bid)||!MathIsValidNumber(ticks[i].ask)||ticks[i].bid<=0||ticks[i].ask<ticks[i].bid) { r.quality="INVALID_EXCURSION_TICKS"; return false; }
   previous=ticks[i].time_msc;
   TrackReplayExcursion(p.side,entry,ticks[i],false,r); r.ticks++; r.last=ticks[i].time_msc;
  }
  if(b==closedMSC) break;
  a=b+1;
 }
 r.replayPhase="COMPLETE";
 r.quality="OBSERVED_HISTORICAL_BID_ASK;SERVER_NATIVE_QUERY_WINDOW;MILLISECOND_BOUNDARIES;SOURCE_COMPLETENESS_NOT_CERTIFIED";
 return true;
}

void DiagFinalize(int reason) {
 if(diagPostprocessed) return;
 if(!HistorySelect(0,FreshServerTime())) { DiagLog("DIAGNOSTIC_ERROR","FINAL_HISTORY_UNAVAILABLE"); return; }
 // Rebuild accounting from FINAL history, not possibly provisional callback costs.
 ArrayResize(diagPositions,0);
 double cash=0,tradeNet=0;
 for(int i=0;i<HistoryDealsTotal();i++) {
  ulong d=HistoryDealGetTicket(i);
  ENUM_DEAL_TYPE type=(ENUM_DEAL_TYPE)HistoryDealGetInteger(d,DEAL_TYPE);
  if((type==DEAL_TYPE_BUY||type==DEAL_TYPE_SELL)&&HistoryDealGetString(d,DEAL_SYMBOL)==_Symbol&&(ulong)HistoryDealGetInteger(d,DEAL_MAGIC)==InpMagic) {
   DiagDeal(d,true);
   tradeNet+=HistoryDealGetDouble(d,DEAL_PROFIT)+HistoryDealGetDouble(d,DEAL_COMMISSION)+HistoryDealGetDouble(d,DEAL_SWAP)+HistoryDealGetDouble(d,DEAL_FEE);
  } else if(type==DEAL_TYPE_CHARGE||type==DEAL_TYPE_CORRECTION||type==DEAL_TYPE_COMMISSION||type==DEAL_TYPE_COMMISSION_DAILY||type==DEAL_TYPE_COMMISSION_MONTHLY||type==DEAL_TYPE_COMMISSION_AGENT_DAILY||type==DEAL_TYPE_COMMISSION_AGENT_MONTHLY||type==DEAL_TYPE_INTEREST) {
   DRow r; ZeroMemory(r); r.event="ACCOUNT_CASH"; r.reason=EnumToString(type)+";UNALLOCATED_ACCOUNT_COST_OR_CREDIT"; r.deal=d; r.dealValues=true;
   r.profit=HistoryDealGetDouble(d,DEAL_PROFIT); r.commission=HistoryDealGetDouble(d,DEAL_COMMISSION); r.swap=HistoryDealGetDouble(d,DEAL_SWAP); r.fee=HistoryDealGetDouble(d,DEAL_FEE); cash+=r.profit+r.commission+r.swap+r.fee; WriteD(r);
  } else if(type!=DEAL_TYPE_BUY&&type!=DEAL_TYPE_SELL) {
   DRow r; ZeroMemory(r); r.event="ACCOUNT_NONTRADE"; r.reason=EnumToString(type)+";NOT_ATTRIBUTED_TO_POSITION_REVIEW_FUNDING_OR_ADJUSTMENT"; r.deal=d; r.dealValues=true;
   r.profit=HistoryDealGetDouble(d,DEAL_PROFIT); r.commission=HistoryDealGetDouble(d,DEAL_COMMISSION); r.swap=HistoryDealGetDouble(d,DEAL_SWAP); r.fee=HistoryDealGetDouble(d,DEAL_FEE); WriteD(r);
  }
 }
 for(int i=0;i<ArraySize(diagPositions);i++) {
  if(i%25==0) Print("LS fixed v1 | post-test MFE/MAE position ",i+1,"/",ArraySize(diagPositions));
  DPosition p=diagPositions[i]; DRow r; ZeroMemory(r); r.event="POSITION_SUMMARY"; r.reason=p.closeReason; r.position=p.id; r.side=p.side; DSetupForPosition(p.id,r.setup);
  r.positionValues=true; r.positionNet=p.net; r.opened=p.opened; r.closed=p.closed; r.volume=p.volumeIn;
  r.duration=-1; datetime openUTC,closeUTC;
  if(p.opened>0&&p.closed>0&&ServerUTC((datetime)(p.opened/1000),openUTC)&&ServerUTC((datetime)(p.closed/1000),closeUTC)&&closeUTC>=openUTC) r.duration=(double)(closeUTC-openUTC)+(double)(p.closed%1000-p.opened%1000)/1000.0;
  r.entry=p.volumeIn>0?p.entrySum/p.volumeIn:0;
  if(r.entry>0&&p.side!=0) { r.sl=NormalizeDouble(r.entry-p.side*50*P,_Digits); r.tp=NormalizeDouble(r.entry+p.side*TP_POINTS*P,_Digits); }
  r.excursionValues=ReplayExcursions(p,r.entry,r); WriteD(r);
  DiagFlush(); // post-run: bounded queue, no future trading decision
 }
 DiagLog("ACCOUNT_RECONCILIATION",StringFormat("initial_balance=%.8f;final_balance=%.8f;own_trade_net=%.8f;unallocated_cash=%.8f;balance_change=%.8f",initialBalance,AccountInfoDouble(ACCOUNT_BALANCE),tradeNet,cash,AccountInfoDouble(ACCOUNT_BALANCE)-initialBalance));
 diagFinalDealCount=HistoryDealsTotal(); diagFinalBalance=AccountInfoDouble(ACCOUNT_BALANCE); diagPostprocessed=true;
 DiagLog("POSTPROCESS_COMPLETE","MFE_MAE_REPLAY_FINISHED;reason="+IntegerToString(reason));
 DiagFlush();
}

void OnTick() {
 if(!calendarOK) return;
 ZeroMemory(diagSetup); diagEntry=0; diagSL=0; diagTP=0;
 ReconcileFlight(entryFlight,true); ReconcileFlight(closeFlight,false);
 awaitingFill=entryFlight.active;
 TradingTick();
 DiagFlush();
}
double OnTester() {
 // Heavy read-only history replay is AFTER trading, outside the short OnDeinit time budget.
 if(InpDiagnosticsEnabled&&!diagFailed&&diagFile!=INVALID_HANDLE) DiagFinalize(0);
 return 0.0;
}
void OnDeinit(const int reason) {
 if(InpDiagnosticsEnabled&&!diagFailed&&diagFile!=INVALID_HANDLE) {
  if(!diagPostprocessed) DiagLog("INCOMPLETE_DIAGNOSTICS","POSTPROCESS_NOT_RUN;MFE_MAE_UNAVAILABLE");
  else if(!HistorySelect(0,FreshServerTime())||HistoryDealsTotal()!=diagFinalDealCount||MathAbs(AccountInfoDouble(ACCOUNT_BALANCE)-diagFinalBalance)>1e-7) DiagLog("INCOMPLETE_DIAGNOSTICS","HISTORY_OR_BALANCE_CHANGED_AFTER_POSTPROCESS;REVIEW_REQUIRED");
  if(entryFlight.active||closeFlight.active) DiagLog("UNRESOLVED_EXECUTION","NO_DUPLICATE_RESEND;REVIEW_REQUIRED");
  DiagLog("RUN_END","deinit_reason="+IntegerToString(reason));
 }
 DiagFlush();
 if(diagFile!=INVALID_HANDLE) {
  FileClose(diagFile); diagFile=INVALID_HANDLE;
  string dest=diagStem+"_TO_"+TimeToString(TimeCurrent(),TIME_DATE)+".csv";
  if(!FileIsExist(dest)&&FileMove(diagPath,0,dest,0)) diagPath=dest;
  Print("LS fixed v1 | diagnostic CSV saved: ",diagPath);
 }
}
