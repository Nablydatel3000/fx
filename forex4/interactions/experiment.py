"""Frozen train-selected interactions, gross RR paths and two-engine execution."""
import sys,json,time,resource,hashlib,gzip,csv,signal,gc
from pathlib import Path
from dataclasses import replace,asdict
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'forex_longterm'))
from market import load,minute,stamp
from broker import Broker
from strategy import Strategy
from execution import reference,fast
from monthly_metrics import summary
from storage import Store,atomic_json,identity
from alpha.statistics import inference,holm_adjust,block_bootstrap
from .features import generate
from .audit import run as audit
STOP=False


def check():
    if STOP:raise InterruptedError('completed interaction checkpoints retained')


def stop(*_):
    global STOP
    STOP=True


def collect(engine,b,events,p,r,a=0,z=None):
    it=engine(b,events,p,r,a,z);trades=[]
    while True:
        try:trades.append(next(it))
        except StopIteration as done:return trades,done.value


def passage(b,indices,side,sl,rr,horizon=240):
    counts=dict(win=0,loss=0,ambiguous=0,timeout=0,unknown=0,n=0)
    last=-10**12
    for i in indices:
        if b[i][0]<last:continue
        last=b[i][0]+horizon;counts['n']+=1
        start=b[i][0];entry=b[i][2];result='unknown'
        for j in range(i,len(b)-1):
            t,_,o,h,l,_,_=b[j]
            if j>i and t-b[j-1][0]!=1:break
            if t-start>=horizon:result='timeout';break
            opening=side*(o-entry)
            if opening>=sl*rr:result='win';break
            if opening<=-sl:result='loss';break
            up=(h-entry if side==1 else entry-l)>=sl*rr
            down=(l-entry if side==1 else entry-h)<=-sl
            if up or down:
                result='ambiguous' if up and down else 'win' if up else 'loss';break
            if t-start==horizon-1:result='timeout';break
        counts[result]+=1
    return counts


def run(archive,directory,probe=False):
    start=time.monotonic();root=Path(directory);root.mkdir(parents=True,exist_ok=True,mode=0o700)
    protocol=json.loads(Path(__file__).with_name('PROTOCOL.json').read_text())
    code=hashlib.sha256(b''.join(p.read_bytes() for p in sorted(Path(__file__).parent.glob('*.py')))).hexdigest()
    manifest=dict(protocol=protocol,code=code,probe=probe)
    store=Store(root,manifest);atomic_json(root/'manifest.json',manifest)
    samples=[]
    def memory(stage):
        relative=next(line.split(':',2)[2].strip() for line in Path('/proc/self/cgroup').read_text().splitlines() if line.startswith('0::'))
        cgroot=Path('/sys/fs/cgroup')/relative.lstrip('/')
        cg={p:(cgroot/p).read_text().strip() for p in ('memory.current','memory.peak','memory.stat')}
        cg['path']=str(cgroot)
        samples.append(dict(stage=stage,rss_peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,cgroup_shared=cg))
    try:
        memory('before_load')
        b,passport=load(archive,'Europe/Helsinki','FxPro',check)
        if passport['sha256']!=protocol['archive_sha256'] or len(b)!=999505:raise ValueError('archive')
        raw=np.frombuffer(b.a,dtype='i4').reshape(-1,7)
        a={name:raw[:,i] for i,name in enumerate(('utc','server','open','high','low','close','spread'))}
        memory('loaded');audit(a,root);hypotheses=generate(a);memory('features')
        cutoff=minute('2025-01-01');test_start=int(np.searchsorted(a['server'],minute('2025-01-08')));end=len(b)-1
        days=np.unique(a['server']//1440);train=[]
        for hyp in hypotheses:
            check();idx=hyp['indices'];idx=idx[a['server'][idx]<cutoff]
            target=a['utc'][idx]+120;j=np.searchsorted(a['utc'],target);safe=np.minimum(j,len(b)-1)
            valid=(j<len(b))&(a['utc'][safe]==target)&(a['server'][safe]<cutoff)
            idx=idx[valid];j=j[valid];side=hyp['side']
            # Fixed 120m never crosses more than a single rollover; exact calendar charges.
            from alpha.data import cumulative_swap
            swap=cumulative_swap(a['server'],5)
            spread=a['spread'][idx] if side==1 else a['spread'][j]
            net=side*(a['open'][j]-a['open'][idx])-spread-12-(swap[j]-swap[idx])
            codes=np.searchsorted(days,a['server'][idx]//1440)
            stats=inference(net,codes,len(days))
            train.append(dict(id=hyp['id'],family=hyp['family'],side=side,stats=stats,
                              eligible=len(idx)>=100 and len(np.unique(codes))>=30))
        adjusted=holm_adjust([x['stats']['pvalue'] for x in train])
        for row,p in zip(train,adjusted):row['holm']=float(p)
        selected=[]
        for family in sorted({h['family'] for h in hypotheses}):
            options=[x for x in train if x['family']==family and x['eligible']]
            if options:selected.append(max(options,key=lambda x:(x['stats']['mean'],x['id'])))
        atomic_json(root/'frozen-selection.json',dict(train=train,selected=selected,cutoff='2025-01-01',test_start='2025-01-08'))
        lookup={h['id']:h for h in hypotheses};results=[];paths=[]
        cost=Broker(deposit=10000000)
        scenarios={'minimal':replace(cost,commission=0,slip=0,swap_buy=0,swap_sell=0),'base':cost,
                   **{f'fixed{s}':replace(cost,fixed_spread=s) for s in (14,18,20,25)}}
        memory('selection');del swap;gc.collect()
        for chosen in selected[:1] if probe else selected:
            key=chosen['id'];hyp=lookup[key];side=hyp['side']
            indices=hyp['indices'];indices=indices[(indices>=test_start)&(indices<end)]
            events=tuple((int(i),side) for i in indices)
            for sl in (50,100,150):
                for rr in (2,3,4):
                    check();pid=f'path:{key}:{sl}:{rr}'
                    outcome=store.get(pid)
                    if outcome is None:
                        outcome=dict(id=key,sl=sl,rr=rr,counts=passage(b,indices,side,sl,rr));store.artifact(pid,outcome)
                    paths.append(outcome)
            variants=[Strategy(family=chosen['family'],sl=150,rr=rr,trail=0,model='A',hold=240) for rr in (2,3,4)]
            variants.append(Strategy(family=chosen['family'],sl=150,rr=3,trail=100,model='A',hold=240))
            for v,p in enumerate(variants[:1] if probe else variants):
                for name,r in list(scenarios.items())[:1] if probe else scenarios.items():
                    check();cid=f'{key}:v{v}:{name}';body=store.get(cid)
                    if body is None:
                        left,lb=collect(reference,b,events,p,r,test_start,end)
                        trades,book=collect(fast,b,events,p,r,test_start,end)
                        if left!=trades or vars(lb)!=vars(book):raise ValueError('engine mismatch '+cid)
                        metrics=summary(b,trades,book,b[test_start][1],b[end-1][1])
                        test_days=days[days>=b[test_start][1]//1440]
                        trade_days=np.searchsorted(test_days,np.array([b[int(np.searchsorted(a['utc'],np.int32(t.end)))][1]//1440 for t in trades]))
                        vals=np.array([t.pnl for t in trades])
                        inf=inference(vals,trade_days,len(test_days))
                        boot=block_bootstrap(vals,trade_days,len(test_days)) if len(vals) else None
                        with gzip.open(root/(identity(cid)+'.trades.jsonl.gz'),'wt') as stream:
                            for t in trades:
                                item=t._asdict();item['entry_server']=stamp(b[int(np.searchsorted(a['utc'],np.int32(t.start)))][1]).replace(tzinfo=None).isoformat()
                                item['exit_server']=stamp(b[int(np.searchsorted(a['utc'],np.int32(t.end)))][1]).replace(tzinfo=None).isoformat()
                                item['entry_utc_assumed']=stamp(t.start).isoformat();item['exit_utc_assumed']=stamp(t.end).isoformat()
                                item['utc_clock_assumption']='Europe/Helsinki, unconfirmed'
                                item['changes_server']=[[stamp(b[int(np.searchsorted(a['utc'],np.int32(when)))][1]).replace(tzinfo=None).isoformat(),price] for when,price in t.changes]
                                stream.write(json.dumps(item)+'\n')
                        ten,account=collect(fast,b,events,p,replace(r,deposit=1000),test_start,end)
                        body=dict(id=cid,signal=key,variant=v,scenario=name,parameters=asdict(p),metrics=metrics,
                          ten_dollar=summary(b,ten,account,b[test_start][1],b[end-1][1]),inference=inf,bootstrap=boot,
                          spread_exposure=dict(total_points=sum(t.spread for t in trades),above25=sum(t.spread>25 for t in trades),above100=sum(t.spread>100 for t in trades)),
                          matched_trades=len(trades),ledger_hash=identity([list(t) for t in trades]),
                          signals_failing_initial_stop=int(((a['spread'][indices] if r.fixed_spread is None else np.full(len(indices),r.fixed_spread))+r.slip+r.min_stop>p.sl).sum()))
                        store.artifact(cid,body)
                        print(json.dumps(dict(id=cid,net=metrics['net_cents'],positive=metrics['positive_full_months'],full=metrics['full_months'],trades=len(trades))),flush=True)
                        del left,trades,ten,lb,book,account
                    results.append(body)
            memory('executed:'+key);gc.collect()
        clock_results=[]
        if not probe:
            from .clock import retime
            for kind in ('fixed2','fixed3','us_dst'):
                alternate=retime(b,kind)
                for chosen in selected:
                    key=chosen['id'];hyp=lookup[key]
                    events=tuple((int(i),hyp['side']) for i in hyp['indices'] if test_start<=i<end)
                    p=Strategy(family=chosen['family'],sl=150,rr=3,trail=0,model='A',hold=240)
                    left,lb=collect(reference,alternate,events,p,cost,test_start,end)
                    right,rb=collect(fast,alternate,events,p,cost,test_start,end)
                    if left!=right or vars(lb)!=vars(rb):raise ValueError('clock execution mismatch')
                    clock_results.append(dict(clock=kind,signal=key,metrics=summary(alternate,right,rb,alternate[test_start][1],alternate[end-1][1])))
                    del left,right,lb,rb
                del alternate;gc.collect()
            memory('clock_sensitivity')
        base=[x for x in results if x['scenario']=='base']
        for row,p in zip(base,holm_adjust([x['inference']['pvalue'] for x in base])):row['holm_execution']=float(p)
        atomic_json(root/'results.json',dict(manifest=manifest,passport=passport,selected=selected,paths=paths,execution=results,clock_sensitivity=clock_results,
          runtime=dict(seconds=time.monotonic()-start,cpu_seconds=time.process_time(),peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss),memory=samples,
          status='new exploratory experiment; no independent final validation'))
    finally:store.close()


if __name__=='__main__':
    import argparse
    signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
    parser=argparse.ArgumentParser();parser.add_argument('archive');parser.add_argument('directory');parser.add_argument('--probe',action='store_true')
    args=parser.parse_args();run(args.archive,args.directory,args.probe)
