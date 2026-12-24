"""Price-only identification alongside net paths; no extra economic testing."""

import argparse, csv, gzip, hashlib, json, resource, signal, time
from pathlib import Path
import numpy as np
from scipy.ndimage import maximum_filter1d, minimum_filter1d
from . import discovery
from .data import arrays, frames, contiguous_end, TIMEFRAMES, HORIZONS, LEVELS, FAMILIES
from .kernel import build, hits
from storage import Store, atomic_json


def extrema(a, indices, side, horizon):
    high,low=(a['high'],a['low']) if side==1 else (-a['low'],-a['high'])
    entry=side*a['open'][indices]
    return (maximum_filter1d(high,size=horizon,origin=-(horizon//2),mode='constant',
                            cval=np.iinfo('i4').min)[indices]-entry,
            minimum_filter1d(low,size=horizon,origin=-(horizon//2),mode='constant',
                            cval=np.iinfo('i4').max)[indices]-entry)


def run(archive, directory):
    started=time.monotonic()
    root=Path(directory); root.mkdir(parents=True,exist_ok=True,mode=0o700)
    binary=build(root)
    a,passport=arrays(archive)
    source=Path(__file__).parent
    code=hashlib.sha256(b''.join(p.read_bytes() for p in sorted(source.glob('*'))
                               if p.suffix in ('.py','.cpp'))).hexdigest()
    manifest=dict(mode='price-only-paths',archive=passport['sha256'],code=code,
                  timeframes=TIMEFRAMES,horizons=HORIZONS,levels=LEVELS,states=FAMILIES,
                  price_basis='Bid-to-Bid, no spread/commission/slippage/swap; NOT executable returns',
                  inference='descriptive only; no new p-values or strategy selection')
    store=Store(root,manifest)
    atomic_json(root/'manifest.json',manifest)
    prefix_end=np.minimum(contiguous_end(a['utc']),len(a['utc'])-1)
    keys=[]
    try:
        for tf in TIMEFRAMES:
            discovery.check()
            frame=frames(a,tf); indices=frame['indices']; n=len(indices)
            groups=[(f,s) for f,count in FAMILIES.items() for s in range(count)
                    if np.any(frame['categories'][f]==s)]
            for side in (1,-1):
                file=root/f'price-hits-{tf}-{side}.bin'
                found=(np.memmap(file,mode='r',dtype='<u2',shape=(n,14,2))
                       if file.exists() and file.stat().st_size==n*14*4
                       else hits(binary,a,frame,side,file,price_only=True))
                op=side*a['open']; entry=op[indices]
                for h in HORIZONS:
                    discovery.check()
                    key=f'chunk:{tf}:{side}:{h}'; keys.append(key)
                    if store.get(key) is not None:
                        continue
                    complete=prefix_end[indices]-indices>=h
                    upper,lower=extrema(a,indices,side,h)
                    rows=[]
                    for family,state in groups:
                        g=np.flatnonzero(frame['categories'][family]==state).astype('u4')
                        known=g[complete[g]]
                        levels=discovery.level_metrics(found,g,indices,entry,op,h,complete,frame['atr'])
                        for level in levels:
                            if level['n']:
                                # Identification bounds include censored and ambiguous events;
                                # these are NOT sampling confidence intervals.
                                level['win_probability_identification_bounds']=[
                                  level['win_first']/level['n'],
                                  (level['win_first']+level['ambiguous']+level['unknown'])/level['n']]
                        rows.append(dict(id=f'{tf}/{side}/{h}/{family}/{state}',
                          entries=len(g),path_complete=len(known),
                          mfe_gross_mean=float(upper[known].mean()) if len(known) else None,
                          mae_gross_mean=float(lower[known].mean()) if len(known) else None,
                          levels_price_only=levels))
                    store.artifact(key,rows)
                    print(json.dumps(dict(tf=tf,side=side,horizon=h,states=len(rows),
                           rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)),flush=True)
                found._mmap.close()
        count=0
        with gzip.open(root/'price-effects.partial.gz','wt') as stream:
            for key in keys:
                for row in store.get(key):
                    stream.write(json.dumps(row,allow_nan=False)+'\n'); count+=1
        (root/'price-effects.partial.gz').replace(root/'price-effects.jsonl.gz')
        report=dict(manifest=manifest,passport=passport,rows=count,chunks=len(keys),
                    runtime=dict(seconds=time.monotonic()-started,cpu_seconds=time.process_time(),
                                 peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss),
                    status='descriptive price-only supplement; no economic claim')
        atomic_json(root/'report.json',report)
        return report
    finally:
        store.close()


if __name__=='__main__':
    signal.signal(signal.SIGTERM,discovery.stop); signal.signal(signal.SIGINT,discovery.stop)
    parser=argparse.ArgumentParser(); parser.add_argument('archive'); parser.add_argument('directory')
    args=parser.parse_args(); run(args.archive,args.directory)
