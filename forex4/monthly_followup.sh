#!/bin/bash
# Descriptive stress of full-history ranking leaders; no retuning or services.
set -euo pipefail
cd "$(dirname "$0")"
python3 -B - "$@" <<'PY'
import sys,json,time,resource
from pathlib import Path
from dataclasses import replace
import numpy as np
from monthly_research import QUALITY,collect
from market import load
from fxpro_audit import EXPECTED
from strategy import Strategy
from execution import reference,fast
from monthly_metrics import summary
from storage import atomic_json
archive,directory=sys.argv[1:]
directory=Path(directory)
report=json.loads((directory/'report.json').read_text())
leaders=list(dict.fromkeys((report['stability_ranking'][0],report['profit_ranking'][0])))
b,meta=load(archive,'Europe/Helsinki','FxPro')
if meta['sha256']!=EXPECTED:raise ValueError('archive')
results=[]
for key in leaders:
    row=next(x for x in report['static_candidates']if x['spec']['id']==key)
    p=Strategy(**row['spec']['strategy'])
    with np.load(directory/(key+'-signals.npz'),allow_pickle=False)as data:
        events=list(zip(data['indices'].tolist(),data['sides'].tolist()))
    base=json.loads((directory/(key+'-trades.json')).read_text())
    for name,r in [('base',QUALITY)]+[(f'spread{s}',replace(QUALITY,fixed_spread=s))for s in (14,18,20,25)]+[('minimal',replace(QUALITY,commission=0,slip=0,swap_buy=0,swap_sell=0)),('ten_dollars',replace(QUALITY,deposit=1000)),('historical_minimum',replace(QUALITY,deposit=row['metrics']['required_capital_cents']))]:
        left,book=collect(reference,b,events,p,r)
        trades,other=collect(fast,b,events,p,r)
        if left!=trades or vars(book)!=vars(other):raise ValueError('stress mismatch')
        if name in ('base','historical_minimum'):
            if [x._asdict()for x in trades]!=[{**x,'changes':tuple(tuple(y)for y in x['changes'])}for x in base]:raise ValueError('base path mismatch')
            if book.stopped:raise ValueError('capital proof failed')
        metrics=summary(b,trades,book,b[0][1],b[-1][1])
        results.append(dict(id=key,scenario=name,broker=__import__('dataclasses').asdict(r),metrics=metrics))
        print(json.dumps(dict(id=key,scenario=name,net=metrics['net_cents'],positive=metrics['positive_full_months'],trades=metrics['trades'])),flush=True)
atomic_json(directory/'leader_stress.json',dict(results=results,note='Postselection full-history sensitivity, not new independent validation',runtime=dict(cpu_seconds=time.process_time(),peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)))
PY
