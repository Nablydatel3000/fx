"""Completed M15 interactions. All thresholds fixed in PROTOCOL.json."""
import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from alpha.data import frames, previous_mean


def lag(x,n):
    out=np.full(len(x),np.nan)
    if n<len(x):out[n:]=x[:-n]
    return out


def rolling_prior(x,n,operation):
    out=np.full(len(x),np.nan)
    if len(x)>n:out[n:]=operation(sliding_window_view(x,n)[:-1],axis=1)
    return out


def generate(a):
    f=frames(dict(a,ticks=np.ones(len(a['utc']),dtype='i4')),15)
    idx=f['indices']; c=a['close'][idx-1].astype('f8')
    positions=idx[:,None].astype('i4')-np.arange(15,0,-1,dtype='i4')
    high=a['high'][positions].max(axis=1); low=a['low'][positions].min(axis=1)
    del positions
    ranges=high-low; scale=previous_mean(ranges); scale[scale<=0]=np.nan
    center=c-c[0]; mean=previous_mean(center)
    sd=np.sqrt(np.maximum(0,previous_mean(center*center)-mean*mean));sd[sd==0]=np.nan
    z=(center-mean)/sd
    session=np.digitize(a['server'][idx]%1440,[480,840,1260])
    momentum=(c-lag(c,1))/scale
    returns=np.abs(c-lag(c,1))
    total=rolling_prior(returns,8,np.sum)
    # Exclude current return in efficiency: regime was established before last bar.
    efficiency=np.abs(lag(c,1)-lag(c,9))/np.where(total>0,total,np.nan)
    vol=ranges/scale
    compression=previous_mean(ranges,5)/scale<.65
    breakout=np.where(c>rolling_prior(high,8,np.max),1,np.where(c<rolling_prior(low,8,np.min),-1,0))
    hypotheses=[]
    def add(family,state,mask):
        for side in (-1,1):
            hypotheses.append(dict(id=f'{family}/{state}/{side}',family=family,side=side,
                                   indices=idx[mask].copy()))
    for s in range(4):
        for sign in (-1,1):
            add('time_trend',f'{s}/{sign}',(session==s)&(sign*(c-lag(c,32))>0))
            add('session_prior_move',f'{s}/{sign}',(session==s)&(sign*(c-lag(c,4))>0))
    for extreme in (-1,1):
        for v in range(3):
            add('deviation_volatility',f'{extreme}/{v}',
                ((z < -1) if extreme<0 else (z>=1))&np.isfinite(vol)&(np.digitize(vol,[.75,1.5])==v))
        for regime in (0,1):
            add('momentum_regime',f'{extreme}/{regime}',
                ((momentum < -.5) if extreme<0 else (momentum>=.5))&np.isfinite(efficiency)&((efficiency>=.4)==bool(regime)))
        add('compression_breakout',str(extreme),compression&(breakout==extreme))
    assert len(hypotheses)==56
    return hypotheses
