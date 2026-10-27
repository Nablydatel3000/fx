"""Synthetic CSV checks, NOT actual EA/MT5 results."""
from pathlib import Path
from tempfile import TemporaryDirectory
from check_diagnostics import check
import csv,re
root=Path(__file__).resolve().parents[1]
s=(root/'EURUSD_M5_LiquiditySweep_fixed_v1.mq5').read_text()
header=re.search(r'DQueue\("(run_id,[^"]+)"\)',s).group(1).split(',')
def row(event,**kw):
 r=dict.fromkeys(header,'');r.update(event=event,run_id='SYNTHETIC_NOT_MT5');r.update(kw);return r
entry=row('DEAL_FINAL',deal_id='1',position_id='10',reason='DEAL_REASON_EXPERT;DEAL_ENTRY_IN;price=1.1',volume='.01',profit='0',commission='-.04',swap='0',fee='-.01',deal_net='-.05')
exit=row('DEAL_FINAL',deal_id='2',position_id='10',reason='DEAL_REASON_SL;DEAL_ENTRY_OUT;price=1.0995',volume='.01',profit='-.50',commission='-.04',swap='-.02',fee='0',deal_net='-.56')
summary=row('POSITION_SUMMARY',position_id='10',position_net='-.61',duration_seconds='60',mfe_points='5',mae_points_positive='50',excursion_quality='SYNTHETIC')
recon=row('ACCOUNT_RECONCILIATION',reason='initial_balance=1000;final_balance=999.39;own_trade_net=-.61;unallocated_cash=0;balance_change=-.61')
with TemporaryDirectory() as t:
 p=Path(t)/'test.csv'
 def write(rows,extended=False):
  with p.open('w',newline='') as f:
   w=csv.DictWriter(f,fieldnames=header if extended else header[:40],extrasaction='ignore');w.writeheader();w.writerows(rows)
 # Provisional callback cost differs; final authoritative snapshot must win, without double counting.
 provisional=dict(entry);provisional.update(event='DEAL',commission='0',fee='0',deal_net='0')
 rows=[provisional,entry,exit,summary,recon,row('POSTPROCESS_COMPLETE'),row('RUN_END')]
 write(rows);r=check(p);assert r['own_trade_net']=='-0.61' and r['balance_reconciled']
 write(rows+[entry])
 try:check(p)
 except ValueError:pass
 else:raise AssertionError('duplicate final deal accepted')
 write(rows+[row('INCOMPLETE_DIAGNOSTICS')])
 try:check(p)
 except ValueError:pass
 else:raise AssertionError('incomplete run accepted')
 blank=dict(summary);blank.update(mfe_points='',mae_points_positive='',excursion_quality='HISTORY_UNAVAILABLE')
 write([entry,exit,blank,recon,row('POSTPROCESS_COMPLETE'),row('RUN_END')]);assert check(p)['mfe_positions']==0

 # New-schema consistency; all prices below are synthetic test fixtures, not broker history.
 extended_summary=dict(summary);extended_summary.update(side='BUY',entry_price='1.10000',
  replay_time_basis='SERVER_NATIVE_DEAL_TIME_MSC',replay_phase='COMPLETE',replay_from_msc='8000000',replay_to_msc='8060000',
  seed_from_msc='7700000',seed_to_msc='8000000',seed_tick_msc='8000000',first_tick_msc='8000000',last_tick_msc='8060000',
  mfe_tick_msc='8010000',mfe_bid='1.10005',mfe_ask='1.10015',mfe_origin='IN_WINDOW_TICK',
  mae_tick_msc='8050000',mae_bid='1.09950',mae_ask='1.09960',mae_origin='IN_WINDOW_TICK',
  entry_deal_time_msc='8000000',exit_deal_time_msc='8060000')
 def extended_rows(x):return [entry,exit,x,recon,row('POSTPROCESS_COMPLETE'),row('RUN_END')]
 write(extended_rows(extended_summary),True);assert check(p)['native_replay_windows_checked']==1
 for changes in [{'replay_from_msc':'800000'}, {'mfe_tick_msc':'8060001'}, {'mae_bid':'1.09940'}]:
  broken=dict(extended_summary);broken.update(changes);write(extended_rows(broken),True)
  try:check(p)
  except ValueError:pass
  else:raise AssertionError('bad replay evidence accepted')
 seeded=dict(extended_summary);seeded.update(seed_tick_msc='7999000',first_tick_msc='7999000',mfe_tick_msc='7999000',mfe_origin='SEED_ASOF_ENTRY')
 write(extended_rows(seeded),True);assert check(p)['native_replay_windows_checked']==1
print('PASS: legacy financial snapshots, duplicate/incomplete rejection and missing-MFE handling remain checked.')
print('PASS: new 57-column window/extremum consistency, shifted window/future extremum/bad price rejected, as-of seed explicit. SYNTHETIC CSV, NOT MT5.')
