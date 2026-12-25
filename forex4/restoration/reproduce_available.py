"""Reproduce available local baselines with existing engines; no exit tuning."""
import sys,json,hashlib,time,csv
from pathlib import Path
from dataclasses import asdict
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from monthly_research import plan,collect,QUALITY
from market import load,signals
from strategy import Strategy
from execution import reference,fast
from monthly_metrics import summary
from storage import identity,atomic_json


def run(archive,old_directory,output):
    start=time.monotonic();old=Path(old_directory);out=Path(output)
    out.mkdir(parents=True,exist_ok=False,mode=0o700)
    b,passport=load(archive,'Europe/Helsinki','FxPro')
    if passport['sha256']!='0871ee9decd05917ec1abca7bf7e592995d5fb180944f1f0221425b5aaab711c':raise ValueError('archive')
    previous=json.loads((old/'report.json').read_text())
    expected={row['spec']['id']:row for row in previous['static_candidates']}
    specs={row['id']:row for row in plan()}
    rows=[]
    for key in ('momentum-0','momentum-1','mean-1'):
        spec=specs[key];p=Strategy(**spec['strategy'])
        events=list(signals(b,p,0,len(b)))
        with np.load(old/(key+'-signals.npz'),allow_pickle=False) as data:
            saved=list(zip(data['indices'].tolist(),data['sides'].tolist()))
        assert events==saved,'entry mismatch '+key
        left,lb=collect(reference,b,events,p,QUALITY)
        right,rb=collect(fast,b,events,p,QUALITY)
        assert left==right and vars(lb)==vars(rb),'engine mismatch '+key
        metrics=summary(b,right,rb,b[0][1],b[-1][1])
        cached=json.loads((old/(key+'-trades.json')).read_text())
        assert identity([t._asdict() for t in right])==identity(cached),'original ledger mismatch '+key
        assert metrics==expected[key]['metrics'],'original metrics mismatch '+key
        row=dict(id=key,provenance='Forex4 Monthly local baseline; NOT recovered VPS Momentum/Forex1-3',
                 specification=spec,broker=asdict(QUALITY),signals=len(events),signals_equal=True,
                 ledger_equal=True,engines_equal=True,metrics=metrics)
        rows.append(row);print(key,metrics['net_cents'],metrics['positive_full_months'],flush=True)
    atomic_json(out/'verified-local-baselines.json',dict(passport=passport,rows=rows,seconds=time.monotonic()-start))
    with (out/'monthly.csv').open('w',newline='') as stream:
        w=csv.writer(stream);w.writerow(['id','month','complete','net_usd'])
        for row in rows:
            for month,pnl in row['metrics']['monthly_cents'].items():w.writerow([row['id'],month,row['metrics']['complete_months'][month],pnl/100])

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('archive');p.add_argument('old_directory');p.add_argument('output')
    a=p.parse_args();run(a.archive,a.old_directory,a.output)
