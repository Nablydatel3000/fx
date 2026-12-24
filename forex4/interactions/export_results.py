import json,csv,gzip,sys,hashlib,shutil
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'forex_longterm'))
import numpy as np
from market import load,stamp
from storage import identity
from execution import Trade

def export(archive,root,out,sources,probe_dir,source_commit=None):
    root=Path(root);out=Path(out)
    if root.resolve()==out.resolve():raise ValueError('output must differ from checkpoint directory')
    out.mkdir(parents=True,exist_ok=True)
    r=json.loads((root/'results.json').read_text());rows=r['execution']
    assert len(rows)==len(r['selected'])*24
    b,_=load(archive,'Europe/Helsinki','FxPro')
    a=np.frombuffer(b.a,dtype='i4').reshape(-1,7)
    ends=a[:,0];gap=np.r_[0,np.cumsum(np.diff(ends)!=1)]
    corrected=root/'server-ledgers';corrected.mkdir(exist_ok=True)
    flags=[]
    for row in rows:
     file=root/(identity(row['id'])+'.trades.jsonl.gz')
     with gzip.open(file,'rt') as f:trades=[json.loads(line) for line in f]
     assert identity([[t[k] for k in Trade._fields] for t in trades])==row['ledger_hash']
     assert sum(t['pnl'] for t in trades)==row['metrics']['net_cents']
     crossed=ambiguous=gap_pnl=ambiguous_pnl=0
     with gzip.open(corrected/file.name,'wt') as stream:
      for t in trades:
       i,j=map(int,np.searchsorted(ends,np.asarray([t['start'],t['end']],dtype='i4')))
       t['entry_utc_assumed']=stamp(t['start']).isoformat();t['exit_utc_assumed']=stamp(t['end']).isoformat()
       t['utc_clock_assumption']='Europe/Helsinki, unconfirmed'
       t['entry_server']=stamp(int(a[i,1])).replace(tzinfo=None).isoformat()
       t['exit_server']=stamp(int(a[j,1])).replace(tzinfo=None).isoformat()
       t['changes_server']=[[stamp(int(a[int(np.searchsorted(ends,np.int32(when))),1])).replace(tzinfo=None).isoformat(),price] for when,price in t['changes']]
       t['crossed_quote_gap']=bool(gap[j]>gap[i])
       stop=t['changes'][-1][1] if t['changes'] else t['sl']
       spread=int(a[j,6]) if row['scenario'] in ('minimal','base') else int(row['scenario'][5:])
       o,high,low=map(int,a[j,[2,3,4]])
       if t['side']<0:o+=spread;high+=spread;low+=spread
       both=low<=min(stop,t['tp']) and high>=max(stop,t['tp'])
       inside=min(stop,t['tp'])<o<max(stop,t['tp'])
       t['exit_bar_unresolved_stop_tp_order']=bool(both and inside and t['reason'] in ('SL','TP'))
       crossed+=t['crossed_quote_gap'];gap_pnl+=t['pnl']*t['crossed_quote_gap']
       ambiguous+=t['exit_bar_unresolved_stop_tp_order'];ambiguous_pnl+=t['pnl']*t['exit_bar_unresolved_stop_tp_order']
       stream.write(json.dumps(t)+'\n')
     flags.append(dict(id=row['id'],trades=len(trades),crossed_gap=crossed,crossed_gap_pnl_cents=gap_pnl,
                       ambiguous_exit_bars=ambiguous,ambiguous_exit_pnl_cents=ambiguous_pnl))
    with (out/'execution.csv').open('w',newline='') as f:
     fields=['id','signal','variant','scenario','trades','net_usd','positive_full_months','negative_full_months','zero_full_months','full_months','profit_factor','drawdown_usd','worst_month_usd','margin_rejections','stopouts','holm','ten_survived','ten_net_usd','spread_above100','potential_signals_failing_stop']
     w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
     for row in rows:
      m=row['metrics'];w.writerow(dict(id=row['id'],signal=row['signal'],variant=row['variant'],scenario=row['scenario'],
       trades=m['trades'],net_usd=m['net_cents']/100,positive_full_months=m['positive_full_months'],negative_full_months=m['negative_full_months'],zero_full_months=m['zero_full_months'],full_months=m['full_months'],profit_factor=m['profit_factor'],drawdown_usd=m['drawdown_cents']/100,worst_month_usd=m['worst_full_month_cents']/100,
       margin_rejections=m['margin_rejections'],stopouts=m['stopouts'],holm=row.get('holm_execution'),ten_survived=row['ten_dollar']['survived'],ten_net_usd=row['ten_dollar']['net_cents']/100,spread_above100=row['spread_exposure']['above100'],potential_signals_failing_stop=row['signals_failing_initial_stop']))
    with (out/'monthly.csv').open('w',newline='') as f:
     w=csv.writer(f);w.writerow(['id','account','month','complete','equity_net_usd','realized_net_usd'])
     for row in rows:
      for kind,m in [('quality',row['metrics']),('ten_dollar',row['ten_dollar'])]:
       assert sum(m['monthly_cents'].values())==m['net_cents']
       for month,pnl in m['monthly_cents'].items():w.writerow([row['id'],kind,month,m['complete_months'][month],pnl/100,m['realized_monthly_cents'][month]/100])
    with (out/'first-passage.csv').open('w',newline='') as f:
     w=csv.writer(f);w.writerow(['id','sl','rr','n','win','loss','ambiguous','timeout','unknown','identification_lower','identification_upper'])
     for row in r['paths']:
      c=row['counts'];assert sum(c[k] for k in ('win','loss','ambiguous','timeout','unknown'))==c['n']
      w.writerow([row['id'],row['sl'],row['rr']]+[c[k] for k in ('n','win','loss','ambiguous','timeout','unknown')]+[c['win']/c['n'] if c['n'] else None,(c['win']+c['ambiguous']+c['unknown'])/c['n'] if c['n'] else None])
    for name in ('manifest.json','frozen-selection.json','spread-clock-audit.json','gaps.csv'):
     shutil.copyfile(root/name,out/name)
    shutil.copyfile(sources,out/'sources.json')
    (out/'observability.json').write_text(json.dumps(flags,indent=2))
    summary=dict(runtime=r['runtime'],memory=r['memory'],clock_sensitivity=r['clock_sensitivity'],
     matched_quality_trades=sum(row['matched_trades'] for row in rows),paired_scenarios=len(rows),clock_pairs=len(r['clock_sensitivity']),
     train_statistics_reproduced=json.loads((root/'frozen-selection.json').read_text())==json.loads((Path(probe_dir)/'frozen-selection.json').read_text()),
     positive_net_base=sum(row['metrics']['net_cents']>0 for row in rows if row['scenario']=='base'),
     significant_net_base=sum(row.get('holm_execution',1)<.05 for row in rows),
     source_code_commit=source_commit,source_code_hash=r['manifest']['code'],protocol_commit='f2aa5cb',corrected_ledger_note='Server fields are offset-free; UTC fields explicitly assumed. Raw 3ba0279 logs used +00 formatting marker for server fields; never interpret that marker as broker timezone confirmation.')
    (out/'verification.json').write_text(json.dumps(summary,indent=2))
    for criterion,key in [('stability',lambda row:(row['metrics']['positive_full_months'],row['metrics']['net_cents'])),('profit',lambda row:row['metrics']['net_cents'])]:
     ranking=[row['id'] for row in sorted([row for row in rows if row['scenario']=='base'],key=key,reverse=True)]
     (out/f'ranking-{criterion}.json').write_text(json.dumps(dict(scope='descriptive only; not test-based deployment selection',ids=ranking),indent=2))
    print(json.dumps({k:v for k,v in summary.items() if k not in ('memory','clock_sensitivity')},indent=2))

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('archive');p.add_argument('checkpoint_dir');p.add_argument('output_dir');p.add_argument('sources_json');p.add_argument('probe_dir');p.add_argument('--source-commit',help='optional provenance label; input manifest code hash remains authoritative')
    a=p.parse_args();export(a.archive,a.checkpoint_dir,a.output_dir,a.sources_json,a.probe_dir,a.source_commit)
