"""Descriptive costs and clock audit; never feeds test distributions to selection."""
import numpy as np
import csv
from datetime import datetime,timezone
from pathlib import Path
from storage import atomic_json


def distribution(x):
    return dict(n=len(x),mean=float(np.mean(x)) if len(x) else None,
                quantiles=dict(zip(('min','p50','p90','p95','p99','p999','max'),
                  np.quantile(x,[0,.5,.9,.95,.99,.999,1]).tolist())) if len(x) else {},
                zero=int((x==0).sum()),above25=int((x>25).sum()),above100=int((x>100).sum()))


def run(a,root):
    s=a['spread']; server=a['server']; delta=np.diff(server)
    gaps=np.flatnonzero(delta>1)
    audit=dict(spread=distribution(s),by_hour={str(h):distribution(s[server%1440//60==h]) for h in range(24)},
      rollover_server_2355_0010=distribution(s[((server%1440)>=1435)|((server%1440)<10)]),
      outside_rollover=distribution(s[((server%1440)<1435)&((server%1440)>=10)]),
      gaps=dict(total=len(gaps),short_missing_minutes=int((delta[(delta>1)&(delta<60)]-1).sum()),
        long=int((delta>=60).sum()),
        before=distribution(s[gaps]),after=distribution(s[gaps+1])),
      fixed_comparison={str(v):dict(mean_historical_minus_fixed=float(s.mean()-v),
        fraction_historical_greater=float((s>v).mean())) for v in (14,18,20,25)},
      timezone=dict(confirmed=False,reason='No independent UTC-correlated broker quote or authoritative timestamp evidence',
        loader_assumption='Europe/Helsinki',raw_order_strict=bool(np.all(delta>0)),
        alternatives=['fixed UTC+2','fixed UTC+3','US DST UTC+2/+3'],
        limitations='Weekend-gap pattern cannot identify timezone or DST rule; server-session labels are not geographic sessions'))
    with (Path(root)/'gaps.csv').open('w',newline='') as stream:
        w=csv.writer(stream);w.writerow(['server_before','server_after','missing_server_minutes','spread_before','spread_after'])
        for i in gaps:w.writerow([int(server[i]),int(server[i+1]),int(delta[i]-1),int(s[i]),int(s[i+1])])
    months=np.array([datetime.fromtimestamp(int(d)*86400,timezone.utc).strftime('%Y-%m') for d in np.unique(server//1440)])
    day_values,day_codes=np.unique(server//1440,return_inverse=True)
    audit['by_month']={m:distribution(s[np.isin(day_codes,np.flatnonzero(months==m))]) for m in sorted(set(months))}
    atomic_json(Path(root)/'spread-clock-audit.json',audit)
    return audit
