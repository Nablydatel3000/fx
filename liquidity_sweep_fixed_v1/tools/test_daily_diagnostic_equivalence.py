"""Differential test of extracted StopsToday with mock history. NOT MT5/MQL5."""
from pathlib import Path
import re,subprocess,tempfile
ROOT=Path(__file__).resolve().parents[1]
REL='liquidity_sweep_fixed_v1/EURUSD_M5_LiquiditySweep_fixed_v1.mq5'
new=(ROOT/'EURUSD_M5_LiquiditySweep_fixed_v1.mq5').read_text()
old=subprocess.check_output(['git','show',f'ad089e6193ad9ab949f3a5514c0a9ff394d8b61f:{REL}'],cwd=ROOT,text=True)
def fn(s,name):
 m=re.search(r'\b(?:int|string) '+name+r'\([^\n]*\) \{',s)
 masked=re.sub(r'"(?:\\.|[^"\\])*"|//[^\n]*',lambda m:' '*len(m.group()),s)
 j=m.end();depth=1
 while depth:depth+=(masked[j]=='{')-(masked[j]=='}');j+=1
 return s[m.start():j].replace('ulong ids[];','std::vector<ulong> ids;')
body=fn(old,'StopsToday').replace('int StopsToday(', 'int BaselineStopsToday(')+'\n'+fn(new,'StopsToday')+'\n'+fn(new,'DailyRejectReason')
types=re.search(r'enum DailyStatus \{.*?\};',new,re.S).group()+'\n'+re.search(r'struct DailyDiagnostic \{.*?\};',new,re.S).group()
cpp=r'''
#include <string>
#include <vector>
#include <cassert>
#include <iostream>
using string=std::string;using datetime=long;
__TYPES__
DailyDiagnostic lastDailyCheck;
const string _Symbol="EURUSD";const ulong InpMagic=30005001;
const int DEAL_SYMBOL=1,DEAL_MAGIC=2,DEAL_ENTRY=3,DEAL_REASON=4,DEAL_TIME=5,DEAL_POSITION_ID=6;
const int DEAL_ENTRY_IN=0,DEAL_ENTRY_OUT=1,DEAL_ENTRY_OUT_BY=2,DEAL_REASON_SL=1,DEAL_REASON_TP=2,TIME_DATE=1,TIME_SECONDS=2;
struct Deal{ulong pid;long time;int entry,reason;bool ownSymbol,ownMagic;};std::vector<Deal> history;
bool available=true;int selections=0,lastError=0;
template<class T> void ZeroMemory(T &x){x=T{};}
template<class T> void ArrayResize(std::vector<T>&v,int n){v.resize(n);}
long Day(long x){return x/86400*86400;}long LondonOffset(long){return 0;}long LondonMidUTC(long d){return d;}
long FreshServerTime(){return 200000;}
bool HistorySelect(long a,long b){assert(a==200000-7*86400&&b==200000);selections++;if(!available)lastError=4401;return available;}
void ResetLastError(){lastError=0;}int GetLastError(){return lastError;}
int HistoryDealsTotal(){return (int)history.size();}ulong HistoryDealGetTicket(int i){return i+1;}
string HistoryDealGetString(ulong d,int){return history.at(d-1).ownSymbol?_Symbol:"OTHER";}
long HistoryDealGetInteger(ulong d,int p){auto &x=history.at(d-1);switch(p){case DEAL_MAGIC:return x.ownMagic?InpMagic:1;case DEAL_ENTRY:return x.entry;case DEAL_REASON:return x.reason;case DEAL_TIME:return x.time;case DEAL_POSITION_ID:return x.pid;default:throw 1;}}
bool ServerUTC(long t,long &u){if(t<0)return false;u=t;return true;}
string TimeToString(long,int){return "mock time";}
template<class... T> string StringFormat(const char* s,T...){return s;}
__FUNCTIONS__
int check(){selections=0;int a=BaselineStopsToday(200000);assert(selections==1);selections=0;int b=StopsToday(200000);assert(selections==1&&a==b);return b;}
int main(){
 available=false;assert(check()==2);assert(lastDailyCheck.status==DAILY_HISTORY_SELECT_FAILED&&lastDailyCheck.error==4401&&!lastDailyCheck.complete);
 assert(DailyRejectReason(false).find("HISTORY_SELECT_FAILED")!=string::npos);
 available=true;history.clear();assert(check()==0&&lastDailyCheck.complete&&lastDailyCheck.status==DAILY_OK);
 history={{1,190000,DEAL_ENTRY_OUT,DEAL_REASON_SL,true,true}};assert(check()==1);
 history.push_back({1,190001,DEAL_ENTRY_OUT_BY,DEAL_REASON_SL,true,true});assert(check()==1);
 history.push_back({2,190002,DEAL_ENTRY_OUT,DEAL_REASON_SL,true,true});assert(check()==2&&lastDailyCheck.status==DAILY_TWO_SL_LIMIT);
 assert(DailyRejectReason(true).find("FINAL_DAILY_TWO_SL_LIMIT")!=string::npos);
 history.push_back({3,-1,DEAL_ENTRY_OUT,DEAL_REASON_SL,true,true});assert(check()==2&&lastDailyCheck.status==DAILY_SL_TIME_UTC_UNMAPPED&&!lastDailyCheck.complete&&lastDailyCheck.count==2&&lastDailyCheck.problemDeal==4);
 assert(DailyRejectReason(false).find("SL_DEAL_TIME_UTC_UNMAPPED")!=string::npos);
 // Preserve the old fail-closed mapping before the day filter, including older records.
 history={{9,-1000,DEAL_ENTRY_OUT,DEAL_REASON_SL,true,true}};assert(check()==2);
 history={{1,100,DEAL_ENTRY_OUT,DEAL_REASON_SL,true,true},{2,210000,DEAL_ENTRY_OUT,DEAL_REASON_SL,true,true},{3,190000,DEAL_ENTRY_IN,DEAL_REASON_SL,true,true},{4,190000,DEAL_ENTRY_OUT,DEAL_REASON_TP,true,true},{5,-1,DEAL_ENTRY_OUT,DEAL_REASON_SL,false,true},{6,-1,DEAL_ENTRY_OUT,DEAL_REASON_SL,true,false}};assert(check()==0);
 // Deterministic mixtures, no random market data and no orders.
 for(int run=0;run<200;run++){
  history.clear();available=run%17!=0;
  for(int i=0;i<run%13;i++)history.push_back({(ulong)(i%4+1),(run+i)%19==0?-1L:((run+i)%3==0?100L:190000L),i%3,i%2+1,(run+i)%5!=0,(run+i)%7!=0});
  check();
 }
 std::cout<<"PASS: 208 differential cases on actual extracted old/new StopsToday; identical return and one HistorySelect per call; separate limit/history/map statuses. Mock history/calendar/formatting, NOT MT5.\n";
}
'''.replace('__TYPES__',types).replace('__FUNCTIONS__',body)
with tempfile.TemporaryDirectory() as t:
 p=Path(t);(p/'test.cpp').write_text(cpp)
 subprocess.run(['g++','-std=c++17','-Wall','-Wextra','-Werror',str(p/'test.cpp'),'-o',str(p/'test')],check=True)
 subprocess.run([str(p/'test')],check=True)
