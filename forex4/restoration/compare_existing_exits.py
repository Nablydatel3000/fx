"""Exit-only controller for one restored local entry stream; existing engines only."""
import sys,json,time,csv,hashlib
from pathlib import Path
from dataclasses import replace,asdict
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from monthly_research import plan,collect,QUALITY
from market import load,signals,minute
from strategy import Strategy
from execution import reference,fast
from monthly_metrics import summary
from storage import Store,atomic_json,identity


def variants(original):
    out=[]
    for sl in (30,50,100,150,200,250,300):
        for rr in (2,3,4,5):
            if 60<=sl*rr<=1000:out.append((f'SL{sl}-TP{sl*rr}',replace(original,sl=sl,rr=rr,trail=0,model='C')))
    out += [
      ('ordinary50',replace(original,trail=50,trail2_distance=50)),
      ('ordinary100',replace(original,trail=100,trail2_distance=100)),
      ('step100',replace(original,trail=100,trail2_trigger=200,trail2_distance=60)),
      ('step75',replace(original,trail=75,trail2_trigger=150,trail2_distance=45)),
      ('G60-BE-or-exit',replace(original,model='G',hold=60)),
      ('B120-step100',replace(original,model='B',hold=120,trail=100)),
      ('D120',replace(original,model='D',hold=120)),
      ('E120',replace(original,model='E',hold=120)),
      ('F120',replace(original,model='F',hold=120)),
      *[(f'A{h}',replace(original,model='A',hold=h)) for h in (60,120,240,480,1440)],
      ('A240-step100',replace(original,model='A',hold=240,trail=100))]
    assert len(out)==40 and len(set(k for k,p in out))==40
    return out


def run(archive,saved,directory):
    began=time.monotonic();root=Path(directory);root.mkdir(mode=0o700,parents=True,exist_ok=True)
    protocol=json.loads(Path(__file__).with_name('EXIT_PROTOCOL.json').read_text())
    original=Strategy(**next(x['strategy'] for x in plan() if x['id']=='mean-1'))
    options=variants(original)
    manifest=dict(protocol=protocol,original=asdict(original),variants=[(k,asdict(p)) for k,p in options],
      code=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    store=Store(root,manifest);atomic_json(root/'manifest.json',manifest)
    try:
        b,passport=load(archive,'Europe/Helsinki','FxPro')
        assert passport['sha256']=='0871ee9decd05917ec1abca7bf7e592995d5fb180944f1f0221425b5aaab711c'
        events=list(signals(b,original,0,len(b)))
        with np.load(Path(saved)/'mean-1-signals.npz',allow_pickle=False) as data:
            assert events==list(zip(data['indices'].tolist(),data['sides'].tolist()))
        events_hash=identity(events)
        server=np.frombuffer(b.a,dtype='i4').reshape(-1,7)[:,1]
        a=int(np.searchsorted(server,np.int32(minute('2024-05-01'))));z=int(np.searchsorted(server,np.int32(minute('2024-11-01'))));end=len(b)-1
        def replay(key,p,r,lo,hi):
            cached=store.get(key)
            if cached:return cached
            opportunities=[e for e in events if lo<=e[0]<hi]
            left,lb=collect(lambda bb,ee,pp,rr:reference(bb,ee,pp,rr,lo,hi),b,opportunities,p,r)
            right,rb=collect(lambda bb,ee,pp,rr:fast(bb,ee,pp,rr,lo,hi),b,opportunities,p,r)
            assert left==right and vars(lb)==vars(rb),key
            m=summary(b,right,rb,b[lo][1],b[hi-1][1])
            row=dict(id=key,parameters=asdict(p),metrics=m,trades=len(right),ledger_hash=identity([t._asdict() for t in right]))
            store.artifact(key,row)
            print(key,m['net_cents'],m['positive_full_months'],m['full_months'],flush=True)
            return row
        trained=[replay('train:'+key,p,QUALITY,a,z) for key,p in options]
        selected=[]
        for row in trained:
            m=row['metrics'];score=(m['positive_full_months'],m['net_cents'])
            dominated=any(x['metrics']['positive_full_months']>=score[0] and x['metrics']['net_cents']>=score[1]
              and (x['metrics']['positive_full_months'],x['metrics']['net_cents'])!=score for x in trained)
            if not dominated:selected.append(row['id'][6:])
        baseline='SL200-TP1000'
        if baseline not in selected:selected.append(baseline)
        atomic_json(root/'frozen-train-selection.json',dict(train=trained,selected=selected,entries_hash=events_hash))
        lookup=dict(options);scenarios=dict(BASE=QUALITY,minimal=replace(QUALITY,commission=0,slip=0,swap_buy=0,swap_sell=0),
              **{f'fixed{s}':replace(QUALITY,fixed_spread=s) for s in (14,18,20,25)})
        forward=[]
        for key in selected:
            for name,r in scenarios.items():forward.append(replay('forward:'+key+':'+name,lookup[key],r,z,end))
        atomic_json(root/'results.json',dict(passport=passport,manifest=manifest,entries_hash=events_hash,train=trained,selected=selected,
            forward=forward,seconds=time.monotonic()-began,status='local mean-1 only; missing VPS originals not substituted'))
    finally:store.close()

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('archive');p.add_argument('saved_baseline');p.add_argument('output')
    a=p.parse_args();run(a.archive,a.saved_baseline,a.output)
