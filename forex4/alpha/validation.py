"""Chronological diagnostics of effects; no order simulation or account claims."""

import argparse, csv, gzip, json
from pathlib import Path
import numpy as np
from .statistics import block_bootstrap
from storage import atomic_json

FULL_MONTHS = tuple(
    f"{year}-{month:02}" for year in (2024, 2025, 2026) for month in range(1,13)
    if "2024-05" <= f"{year}-{month:02}" <= "2026-11"
)


def training_score(row, months):
    p = [row['monthly'][m] for m in months]
    n = sum(v['n'] for v in p)
    positive = sum(v['mean_net_points'] is not None and v['mean_net_points'] > 0 for v in p)
    if n < 200 or positive < 4:
        return None
    mean = sum((v['mean_net_points'] or 0)*v['n'] for v in p)/n
    return mean if mean > 0 else None


def walk_forward(rows, months=FULL_MONTHS):
    """Six train months, a full-month embargo (>max 48h label), next month locked.

    Selection may use ONLY train fields. Test cannot change choice or thresholds.
    Outcomes overlap: means are diagnostics, not trade profits. No final OOS claim.
    """
    windows=[]
    for i in range(7, len(months)):
        train=months[i-7:i-1]
        # deterministic ID breaks ties and does not consult the test.
        choices=[(score, row['id'], row) for row in rows
                 if (score := training_score(row, train)) is not None]
        selected=max(choices, key=lambda x:(x[0],x[1])) if choices else None
        test=months[i]
        if selected:
            score, key, row=selected
            result=row['monthly'][test]
            windows.append(dict(train=list(train), embargo=months[i-1], test=test,
                                id=key, train_mean=score, observations=result['n'],
                                test_mean_net_points=result['mean_net_points']))
        else:
            windows.append(dict(train=list(train), embargo=months[i-1], test=test,
                                id=None, observations=0, test_mean_net_points=None))
    return windows


def analyze(directory):
    directory=Path(directory)
    with gzip.open(directory/'effects.jsonl.gz', 'rt') as stream:
        rows=[json.loads(line) for line in stream]
    by_id={r['id']:r for r in rows}
    wf=walk_forward(rows)
    observations=sum(w['observations'] for w in wf)
    weighted=sum((w['test_mean_net_points'] or 0)*w['observations'] for w in wf)
    aggregate=dict(windows=len(wf), selected=sum(w['id'] is not None for w in wf),
                   positive=sum((w['test_mean_net_points'] or 0)>0 for w in wf),
                   negative=sum((w['test_mean_net_points'] or 0)<0 for w in wf),
                   observations=observations,
                   mean_net_points=weighted/observations if observations else None)
    # No extra testing: show predeclared one-coordinate neighbors descriptively.
    leaders=sorted(rows,key=lambda r:r['economic']['mean'],reverse=True)[:10]
    neighbors=[]
    for r in leaders:
        neighbors.append(dict(id=r['id'], neighbors=[dict(id=q['id'],mean=q['economic']['mean'])
          for q in rows if q['side']==r['side'] and q['family']==r['family'] and (
            (q['tf']==r['tf'] and q['horizon']==r['horizon'] and abs(q['state']-r['state'])==1)
            or (q['tf']==r['tf'] and q['state']==r['state'] and abs(
              [1,5,10,15,30,60,120,240,480,720,1440,2880].index(q['horizon'])-
              [1,5,10,15,30,60,120,240,480,720,1440,2880].index(r['horizon']))==1))]))
    # CSVs are fully auditable summaries, never aggregated PnL of overlapping entries.
    fields=['id','tf','side','horizon','family','state','n','gross','net','conditional',
            'holm_net','holm_conditional','holm_gross','historical_minimal','historical_base',
            'fixed_14_base','fixed_18_base','fixed_20_base','fixed_25_base']
    with (directory/'effects-summary.csv').open('w',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=fields); writer.writeheader()
        for r in rows:
            writer.writerow(dict({k:r[k] for k in ('id','tf','side','horizon','family','state')},
                                 n=r['economic']['n'],gross=r['gross']['mean'],net=r['economic']['mean'],
                                 conditional=r['conditional']['mean'],holm_net=r['holm']['economic'],
                                 holm_conditional=r['holm']['conditional'],holm_gross=r['holm']['gross'],
                                 **r['scenario_means']))
    with (directory/'monthly-effects.csv').open('w',newline='') as stream:
        writer=csv.writer(stream); writer.writerow(['id','month','complete','n','mean_net_points'])
        for r in rows:
            for month,p in r['monthly'].items():
                writer.writerow([r['id'],month,month in FULL_MONTHS,p['n'],p['mean_net_points']])
    report=dict(walk_forward=wf, walk_forward_aggregate=aggregate, neighbors=neighbors,
                counts=dict(rows=len(rows),gross_significant=sum(r['holm']['gross']<.05 for r in rows),
                  conditional_significant=sum(r['holm']['conditional']<.05 for r in rows),
                  net_significant=sum(r['holm']['economic']<.05 for r in rows),
                  positive_net_mean=sum(r['economic']['mean']>0 for r in rows)),
                by_family={f:dict(rows=len(v := [r for r in rows if r['family']==f]),
                                 best_mean=max(r['economic']['mean'] for r in v),
                                 net_significant=sum(r['holm']['economic']<.05 for r in v))
                           for f in sorted(set(r['family'] for r in rows))},
                warnings=['six train months + one month embargo, fixed procedure, entire archive reused',
                          'no account or portfolio; monthly means are overlapping event means, not monthly PnL',
                          'neighbor inspection descriptive and not independent replication'])
    atomic_json(directory/'validation.json',report)
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('directory')
    analyze(parser.parse_args().directory)
