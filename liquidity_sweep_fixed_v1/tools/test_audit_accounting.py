"""Extracted DiagDeal/DiagFinalize regression with mocked history; NOT MQL5/MT5."""
from pathlib import Path
import re, subprocess, tempfile
root=Path(__file__).resolve().parents[1]
s=(root/'EURUSD_M5_LiquiditySweep_fixed_v1.mq5').read_text()
def function(name):
 m=re.search(r'\b(?:void|int|bool) '+name+r'\([^\n]*\) \{',s)
 masked=re.sub(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?\*/',lambda m:' '*len(m.group()),s,flags=re.S)
 j=m.end();depth=1
 while depth:depth+=(masked[j]=='{')-(masked[j]=='}');j+=1
 return s[m.start():j]
structs='\n'.join(re.search(r'struct '+n+r' \{.*?\};',s,re.S).group() for n in ['DLink','DPosition','DRow'])
body='\n'.join(function(n) for n in ['SaveDLink','FindDLink','DSetupForPosition','DPositionIndex','DiagDeal','DiagFinalize'])
pre=r'''
#include <string>
#include <vector>
#include <map>
#include <cmath>
#include <cassert>
#include <iostream>
using string=std::string;using datetime=long;
struct Setup{int side=0;};
__STRUCTS__
enum ENUM_DEAL_TYPE{DEAL_TYPE_BUY,DEAL_TYPE_SELL,DEAL_TYPE_CHARGE,DEAL_TYPE_CORRECTION,DEAL_TYPE_COMMISSION,DEAL_TYPE_COMMISSION_DAILY,DEAL_TYPE_COMMISSION_MONTHLY,DEAL_TYPE_COMMISSION_AGENT_DAILY,DEAL_TYPE_COMMISSION_AGENT_MONTHLY,DEAL_TYPE_INTEREST,DEAL_TYPE_BALANCE};
enum ENUM_DEAL_ENTRY{DEAL_ENTRY_IN,DEAL_ENTRY_OUT,DEAL_ENTRY_OUT_BY,DEAL_ENTRY_INOUT};
enum ENUM_DEAL_REASON{DEAL_REASON_EXPERT,DEAL_REASON_SL};
enum Props{DEAL_TYPE,DEAL_SYMBOL,DEAL_MAGIC,DEAL_REASON,DEAL_ORDER,DEAL_POSITION_ID,DEAL_ENTRY,DEAL_TIME_MSC,DEAL_PRICE,DEAL_VOLUME,DEAL_PROFIT,DEAL_COMMISSION,DEAL_SWAP,DEAL_FEE,ACCOUNT_BALANCE};
const string _Symbol="EURUSD";const int _Digits=5,INVALID_HANDLE=-1,TP_POINTS=100;const double P=.00001;
const ulong InpMagic=30005001;
bool InpDiagnosticsEnabled=true,diagFailed=false,diagPostprocessed=false;int diagFile=1,diagFinalDealCount=-1;
double initialBalance=1000,diagFinalBalance=0,balance=0;
std::vector<DPosition> diagPositions;std::vector<ulong> diagDeals;std::vector<DLink> diagLinks;std::vector<DRow> rows;
template<class T> void ZeroMemory(T &x){x=T{};}
template<class T> int ArraySize(const std::vector<T>&v){return (int)v.size();}
template<class T> void ArrayResize(std::vector<T>&v,int n){v.resize(n);}
double MathAbs(double x){return std::abs(x);}double NormalizeDouble(double x,int){return x;}
string EnumToString(ENUM_DEAL_REASON x){return x==DEAL_REASON_SL?"SL":"EXPERT";}
string EnumToString(ENUM_DEAL_ENTRY x){return std::to_string(x);}string EnumToString(ENUM_DEAL_TYPE x){return std::to_string(x);}
string DN(double x,int){return std::to_string(x);}string IntegerToString(int x){return std::to_string(x);}
template<class... T> string StringFormat(const char* s,T...){return s;}
template<class... T> void Print(T...){}
struct Deal{ulong id,pos,order;ENUM_DEAL_ENTRY entry;long ms;double profit,commission,swap,fee;};
std::vector<Deal> history;
Deal& get(ulong id){for(auto &d:history)if(d.id==id)return d;throw 1;}
long HistoryDealGetInteger(ulong id,int p){auto &d=get(id);switch(p){case DEAL_TYPE:return DEAL_TYPE_BUY;case DEAL_MAGIC:return InpMagic;case DEAL_REASON:return DEAL_REASON_EXPERT;case DEAL_ORDER:return d.order;case DEAL_POSITION_ID:return d.pos;case DEAL_ENTRY:return d.entry;case DEAL_TIME_MSC:return d.ms;default:throw 2;}}
string HistoryDealGetString(ulong,int){return _Symbol;}
double HistoryDealGetDouble(ulong id,int p){auto &d=get(id);switch(p){case DEAL_PRICE:return 1.1;case DEAL_VOLUME:return .01;case DEAL_PROFIT:return d.profit;case DEAL_COMMISSION:return d.commission;case DEAL_SWAP:return d.swap;case DEAL_FEE:return d.fee;default:throw 3;}}
bool HistorySelect(long,long){return true;}int HistoryDealsTotal(){return (int)history.size();}ulong HistoryDealGetTicket(int i){return history.at(i).id;}
long FreshServerTime(){return 100000;}double AccountInfoDouble(int){return balance;}
bool ServerUTC(long t,long &u){u=t-7200;return true;}
void WriteD(DRow &r){rows.push_back(r);}void DiagFlush(){}
void DiagLog(string e,string reason){DRow r{};r.event=e;r.reason=reason;WriteD(r);}
bool ReplayExcursions(DPosition&,double,DRow &r){r.quality="MOCK_REPLAY_NOT_TESTED_HERE";return false;}
__FUNCTIONS__
int main(){
 history={{1,10,101,DEAL_ENTRY_IN,8000000,0,0,0,0},{2,10,102,DEAL_ENTRY_OUT,8060000,-.5,-.04,-.02,0},
          {3,20,103,DEAL_ENTRY_IN,8100000,0,-.04,0,-.01},{4,20,104,DEAL_ENTRY_OUT,8160000,1,-.04,0,0}};
 Setup a{};a.side=1;SaveDLink(101,a,1.1,1.0995,1.101);SaveDLink(103,a,1.1,1.0995,1.101);
 // Arrival order can differ from history order, repeat callbacks must be idempotent.
 for(ulong id:{2UL,1UL,2UL,4UL,3UL,1UL})DiagDeal(id);
 assert(rows.size()==4&&diagPositions.size()==2);
 assert(diagPositions[0].entries==1&&diagPositions[0].exits==1);
 // Late entry costs appear only in final history, rebuild must replace provisional totals.
 history[0].commission=-.04;history[0].fee=-.01;
 balance=1000-.61+.91;
 DiagFinalize(0);
 assert(diagPostprocessed&&diagPositions.size()==2);
 assert(std::abs(diagPositions[0].net-(-.61))<1e-9);
 assert(std::abs(diagPositions[1].net-.91)<1e-9);
 int finals=0,summaries=0;double finalNet=0,summaryNet=0;
 for(auto &r:rows){if(r.event=="DEAL_FINAL"){finals++;finalNet+=r.profit+r.commission+r.swap+r.fee;}if(r.event=="POSITION_SUMMARY"){summaries++;summaryNet+=r.positionNet;assert(std::abs(r.duration-60)<1e-9);}}
 assert(finals==4&&summaries==2&&std::abs(finalNet-.30)<1e-9&&std::abs(finalNet-summaryNet)<1e-9);
 auto size=rows.size();DiagFinalize(0);assert(rows.size()==size);
 // Repeated DEAL_ADD after postprocessing does not accumulate the same ticket again.
 DiagDeal(4);assert(rows.size()==size&&std::abs(diagPositions[1].net-.91)<1e-9);
 std::cout<<"PASS: extracted DiagDeal/DiagFinalize; two sequential positions, out-of-order/repeated callbacks, late fee revision, final rebuild/no double count, idempotent finalization. MOCK MT5 history; NOT MQL5 compilation.\n";
}
'''
cpp=pre.replace('__STRUCTS__',structs).replace('__FUNCTIONS__',body)
with tempfile.TemporaryDirectory() as t:
 p=Path(t);(p/'test.cpp').write_text(cpp)
 subprocess.run(['g++','-std=c++17','-Wall','-Wextra','-Werror',str(p/'test.cpp'),'-o',str(p/'test')],check=True)
 subprocess.run([str(p/'test')],check=True)
