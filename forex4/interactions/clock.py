"""Alternative clock hypotheses; none is declared broker-confirmed."""
from array import array
from datetime import datetime,timezone
from zoneinfo import ZoneInfo
import numpy as np
from market import Series


def retime(b,kind):
    out=Series();out.a=array('i',b.a)
    x=np.frombuffer(out.a,dtype='i4').reshape(-1,7)
    server=x[:,1]
    if kind in ('fixed2','fixed3'):
        x[:,0]=server-(120 if kind=='fixed2' else 180)
    elif kind=='us_dst':
        days,inverse=np.unique(server//1440,return_inverse=True)
        offsets=np.array([int(datetime.fromtimestamp(int(d)*86400+43200,timezone.utc)
                          .astimezone(ZoneInfo('America/New_York')).utcoffset().total_seconds()//60)+420 for d in days],dtype='i4')
        x[:,0]=server-offsets[inverse]
    else:raise ValueError('clock kind')
    if np.any(np.diff(x[:,0])<=0):raise ValueError('nonmonotonic alternative clock')
    return out
