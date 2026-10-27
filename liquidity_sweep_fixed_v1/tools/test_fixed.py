"""Run static preservation checks and extracted-code C++ scenarios. NOT a MQL compiler."""
from pathlib import Path
import re,hashlib,subprocess,tempfile,json
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'EURUSD_M5_LiquiditySweep_baseline.mq5';FIXED=ROOT/'EURUSD_M5_LiquiditySweep_fixed_v1.mq5'
if BASE.exists():
 assert hashlib.sha256(BASE.read_bytes()).hexdigest()=='7a99cebf64fbc0b85a0daa6a35aea702c99d29c517cfd7aa5f432bd47bcdf5a5'
 old=BASE.read_text()
else:
 # The audit-only GitHub branch does not publish the user's immutable baseline.
 old=subprocess.check_output(['git','show','b3787ae22391c1dc7dbf4cbf11b47079ec20b4c6:liquidity_sweep_fixed_v1/EURUSD_M5_LiquiditySweep_fixed_v1.mq5'],cwd=ROOT,text=True)
s=FIXED.read_text()
def functions(text):
 masked=re.sub(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?\*/',lambda m:' '*len(m.group()),text,flags=re.S);out={}
 for m in re.finditer(r'\b(?:void|int|bool|double|datetime|string|ulong)\s+(\w+)\([^)]*\)\s*\{',text):
  j=m.end();depth=1
  while depth:depth+=(masked[j]=='{')-(masked[j]=='}');j+=1
  out[m.group(1)]=text[m.start():j]
 return out
f=functions(s);b=functions(old)
published=subprocess.check_output(['git','show','ad089e6193ad9ab949f3a5514c0a9ff394d8b61f:liquidity_sweep_fixed_v1/EURUSD_M5_LiquiditySweep_fixed_v1.mq5'],cwd=ROOT,text=True)
parent=functions(published)
assert re.findall(r'^input .*',s,re.M)==re.findall(r'^input .*',published,re.M)
assert re.findall(r'^const .*',s,re.M)==re.findall(r'^const .*',published,re.M)
assert set(f)-set(parent)=={'DailyRejectReason','ReplayCalendarStable','TrackReplayExcursion'}
assert {name for name in parent if parent[name]!=f[name]}=={'StopsToday','Enter','WriteD','DiagOpen','ReplayExcursions'}
expected_enter=parent['Enter'].replace('Log("Reject: daily two-SL limit/history unavailable")','Log(DailyRejectReason(false))').replace('Log("Reject: FINAL_DAILY_TWO_SL_LIMIT_OR_HISTORY_UNAVAILABLE")','Log(DailyRejectReason(true))')
assert f['Enter']==expected_enter, 'Only the two rejection messages may differ in Enter'
assert f['DiagFinalize']==parent['DiagFinalize'] and f['DiagDeal']==parent['DiagDeal']

unchanged=['Testing','Stamp','Day','LastSunday','NthSunday','LondonOffset','NYOffset','ServerUTC','LondonMidUTC','ParseTime','LoadOffsets','LoadNews','LoadEarly','NewsAllowed','WeeklyClosed','Session','OwnSelected','Success','Used','Consume','AddLevel','Active','Sweep','SelectSetup','Geometry','StopsLegal']
for name in unchanged:assert f[name]==b[name],name
for constant in ['const double P=0.00001, LOT=0.01;','const int TP_POINTS=100;','entry-s.side*50*P','spread>14*P+1e-10','StopsToday(utc)>=2']:assert constant in s,constant
assert 'if(!Testing())' in f['OnInit'] and 'InpLevels!=Independent||InpEntry!=Fast||InpSignal!=Basic' in f['OnInit']
assert 'TimeCurrent()-current>30' in f['TradingTick']
assert 'datetime historyNow=FreshServerTime();' in f['StopsToday']
assert f['StopsToday'].count('HistorySelect(')==1
assert f['Enter'].count('StopsToday(utc)>=2')==2
assert 'ticks[nt-1].time<s.bar+270' not in s
assert f['Enter'].rfind('CurrentTemporalGate')<f['Enter'].index('trade.Buy(')
assert f['Enter'].rfind('CurrentTemporalGate')>f['Enter'].index('OrderCalcMargin')
assert 'InpDiagnosticsEnabled' not in f['Enter'] and 'InpDiagnosticsEnabled' not in f['ReconcileFlight']
assert all(x not in f['DiagError'] for x in ('awaitingFill','emergencyClose','entryFlight','ForceClose'))
assert s.count('ReplayExcursions(')==2 and 'ReplayExcursions' in f['DiagFinalize']
assert 'DiagFinalize' in f['OnTester'] and 'DiagFinalize' not in f['OnDeinit']
assert 'OnTick' not in f['OnTradeTransaction'] and f['OnTradeTransaction'].index('ReconcileFlight')>f['OnTradeTransaction'].index('TRADE_TRANSACTION_DEAL_ADD')
header=re.search(r'DQueue\("(run_id,[^"]+)"\)',f['DiagOpen']).group(1).split(',')
assert len(header)==len(re.findall(r'\bDCell\(',f['WriteD']))==57
masked=re.sub(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?\*/','',s,flags=re.S);stack=[]
for c in masked:
 if c in '({[':stack.append(c)
 elif c in ')}]':assert stack and stack.pop()=={')':'(',']':'[','}':'{'}[c]
assert not stack
# Each listed function is taken verbatim except array declaration syntax for C++ containers.
names=['Stamp','Day','LastSunday','NthSunday','LondonOffset','NYOffset','ServerUTC','LondonMidUTC','WeeklyClosed','Session','PreviousWeekday','CompletePreviousDay','SameTickPrice','ValidateSellTicks','FreshServerTime','DefinitiveReject','FinalOrder','FlightResolution','CaptureFlight','ApplyRequestReport','ReconcileFlight','CurrentTemporalGate','Geometry','ForceClose','Enter','Excursion','ReplayCalendarStable','TrackReplayExcursion','ReplayExcursions']
body='\n'.join(f[n] for n in names)
body=body.replace('MqlRates &bars[]','std::vector<MqlRates> &bars').replace('MqlTick &ticks[]','std::vector<MqlTick> &ticks')
body=body.replace('bool expected[],seen[];','std::vector<bool> expected,seen;').replace('MqlTick seed[];','std::vector<MqlTick> seed;').replace('MqlTick ticks[];','std::vector<MqlTick> ticks;')
retcodes=sorted(set(re.findall(r'\bTRADE_RETCODE_[A-Z_]+\b',s))|{'TRADE_RETCODE_TIMEOUT','TRADE_RETCODE_CONNECTION','TRADE_RETCODE_PLACED'})
cpp=(ROOT/'tools/scenario_harness.cpp.in').read_text().replace('__ENUM_RETCODES__','enum MockRetcodes { '+','.join(retcodes)+' };').replace('__DROW__',re.search(r'struct DRow \{.*?\n\};',s,re.S).group()).replace('__FUNCTIONS__',body)
# Function references in MQL do not require textual prototypes; C++ does.
prototypes='\n'.join(re.sub(r'\s*\{.*',';',f[n].split('\n')[0]) for n in names)
prototypes=prototypes.replace('MqlRates &bars[]','std::vector<MqlRates> &bars').replace('MqlTick &ticks[]','std::vector<MqlTick> &ticks')
# Defaults on Stamp prototype only, remove from the extracted definition to avoid C++ duplicate defaults.
body=body.replace('int h=0,int minute=0','int h,int minute')
# Regenerate with definitions without duplicate defaults.
cpp=(ROOT/'tools/scenario_harness.cpp.in').read_text().replace('__ENUM_RETCODES__','enum MockRetcodes { '+','.join(retcodes)+' };').replace('__DROW__',re.search(r'struct DRow \{.*?\n\};',s,re.S).group()).replace('__FUNCTIONS__',prototypes+'\n'+body)
with tempfile.TemporaryDirectory() as tmp:
 p=Path(tmp);source=p/'scenarios.cpp';exe=p/'scenarios';source.write_text(cpp)
 result=subprocess.run(['g++','-std=c++17','-Wall','-Wextra','-Werror',str(source),'-o',str(exe)],capture_output=True,text=True)
 if result.returncode:
  (ROOT/'tools/last_failed_harness.cpp.txt').write_text(cpp)
  print(result.stderr);raise SystemExit(result.returncode)
 subprocess.run([str(exe)],check=True)
print('PASS: '+('immutable local baseline SHA256; ' if BASE.exists() else 'published parent as comparison; ')+'26 preserved functions; SL/TP/lot/spread/two-SL gate retained; 57-column diagnostic schema.')
print('PASS: diagnostics cannot toggle execution flags; historical excursions are only called after trading in OnTester.')
print('NOT RUN: MetaEditor MQL5 compilation, actual MT5 callbacks/backtest, broker costs/data/calendar authenticity or diagnostic timing equivalence.')
print('Fixed SHA256:',hashlib.sha256(FIXED.read_bytes()).hexdigest())
