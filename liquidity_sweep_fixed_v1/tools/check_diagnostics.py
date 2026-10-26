"""Read-only verification of a completed fixed-v1 CSV. Never sums callback and final snapshots twice."""
from pathlib import Path
from decimal import Decimal as D
from collections import defaultdict
import csv,json,argparse
ZERO=D(0);EPS=D('0.000001')
def check(path):
 with Path(path).open(encoding='utf-8-sig',newline='') as f:rows=list(csv.DictReader(f))
 if not rows or len({r['run_id'] for r in rows})!=1:raise ValueError('One nonempty run required')
 if any(None in r or any(v is None for v in r.values()) for r in rows):raise ValueError('Malformed/truncated row')
 events={r['event'] for r in rows}
 if not {'POSTPROCESS_COMPLETE','RUN_END','ACCOUNT_RECONCILIATION'}.issubset(events):raise ValueError('Incomplete test/postprocess')
 if {'INCOMPLETE_DIAGNOSTICS','UNRESOLVED_EXECUTION','DIAGNOSTIC_ERROR'}&events:raise ValueError('Diagnostic/execution state requires review')
 money=defaultdict(lambda:ZERO);volumes=defaultdict(lambda:[ZERO,ZERO]);seen=set();cash=ZERO;details=[]
 for r in rows:
  if r['event'] not in ('DEAL_FINAL','ACCOUNT_CASH'):continue
  key=(r['event'],r['deal_id'])
  if not r['deal_id'] or key in seen:raise ValueError('Repeated/missing final deal ticket')
  seen.add(key)
  net=sum((D(r[k]) for k in ('profit','commission','swap','fee')),ZERO)
  if abs(net-D(r['deal_net']))>EPS:raise ValueError('Net component mismatch')
  if r['event']=='ACCOUNT_CASH':cash+=net;continue
  pid=r['position_id'];money[pid]+=net
  if ';DEAL_ENTRY_IN;' in r['reason']:volumes[pid][0]+=D(r['volume'])
  elif ';DEAL_ENTRY_OUT;' in r['reason'] or ';DEAL_ENTRY_OUT_BY;' in r['reason']:volumes[pid][1]+=D(r['volume'])
  else:raise ValueError('Unexpected entry/reversal in final deals')
 summaries={}
 for r in rows:
  if r['event']!='POSITION_SUMMARY':continue
  pid=r['position_id']
  if pid in summaries:raise ValueError('Repeated position summary')
  summaries[pid]=r
  if abs(money[pid]-D(r['position_net']))>EPS:raise ValueError('Position final net mismatch')
  vin,vout=volumes[pid]
  if vin<=0 or abs(vin-vout)>EPS:raise ValueError('Unclosed/missing position deals')
  if not r['duration_seconds']:raise ValueError('No reliable position duration')
  if r['mfe_points'] or r['mae_points_positive']:
   if not r['mfe_points'] or not r['mae_points_positive']:raise ValueError('Only one excursion value')
   if min(D(r['mfe_points']),D(r['mae_points_positive']))<0:raise ValueError('Negative excursion magnitude')
  details.append({'position_id':pid,'mfe_available':bool(r['mfe_points']),'quality':r['excursion_quality']})
 if set(summaries)!=set(money):raise ValueError('Final deals and position summaries disagree')
 reconciliations=[r for r in rows if r['event']=='ACCOUNT_RECONCILIATION']
 if len(reconciliations)!=1:raise ValueError('Expected one reconciliation')
 fields=dict(x.split('=',1) for x in reconciliations[0]['reason'].split(';') if '=' in x)
 total=sum(money.values(),ZERO)
 if abs(total-D(fields['own_trade_net']))>EPS or abs(cash-D(fields['unallocated_cash']))>EPS:raise ValueError('Snapshot totals mismatch')
 difference=D(fields['balance_change'])-total-cash
 return dict(positions=len(money),own_trade_net=str(total),unallocated_cash=str(cash),balance_difference=str(difference),
             balance_reconciled=abs(difference)<=EPS,mfe_positions=sum(x['mfe_available'] for x in details),
             missing_mfe=[x for x in details if not x['mfe_available']],
             limitations='No proof of tick completeness, calendar authenticity, or MT5 equity drawdown; inspect terminal errors too.')
if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('csv',type=Path);a=p.parse_args()
 try:result=check(a.csv)
 except (OSError,ValueError,KeyError,ArithmeticError) as e:p.exit(1,f'REVIEW REQUIRED: {e}\n')
 print(json.dumps(result,ensure_ascii=False,indent=2))
