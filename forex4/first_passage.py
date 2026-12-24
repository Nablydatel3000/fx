"""Streaming bid/ask first passage labels. Labels are outcomes, never entry features."""
from dataclasses import dataclass

@dataclass(frozen=True)
class Outcome:
    index: int
    side: int
    distance: int
    horizon: int
    available_at: int
    result: str
    elapsed: int

def label(bars, index, side, distance, horizon, fee, slip):
    if side not in (-1,1) or distance<=0 or horizon<=0 or min(fee,slip)<0:
        raise ValueError('invalid label parameters')
    start,_,op,_,_,_,spread=bars[index]
    entry=op+(spread if side==1 else 0)+side*slip
    prev=start
    for j in range(index,len(bars)):
        t,_,o,h,l,c,s=bars[j]
        if t>=start+horizon:
            return Outcome(index,side,distance,horizon,t,'timeout',horizon)
        if j>index and t!=prev+1:
            return Outcome(index,side,distance,horizon,t,'missing',t-start)
        prev=t
        ask=s if side==-1 else 0
        opening=side*(o+ask-entry)-fee-slip
        worst=side*((l if side==1 else h)+ask-entry)-fee-slip
        best=side*((h if side==1 else l)+ask-entry)-fee-slip
        if opening<=-distance:result='loss'
        elif opening>=distance:result='win'
        elif worst<=-distance:result='ambiguous' if best>=distance else 'loss'
        elif best>=distance:result='win'
        else:continue
        # All intrabar outcomes become observable only after that minute ends.
        return Outcome(index,side,distance,horizon,t+1,result,t-start)
    return Outcome(index,side,distance,horizon,prev+1,'censored',prev-start+1)

def purged(outcomes,cutoff):
    """Only labels fully observable before the next period starts may train."""
    return (row for row in outcomes if row.available_at<cutoff and row.result in ('win','loss'))
