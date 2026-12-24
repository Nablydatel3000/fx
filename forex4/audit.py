"""Bounded outcome audit, no optimizer or orders."""
import sys,json,hashlib,itertools
from pathlib import Path
from collections import Counter
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'forex_longterm'))
from market import load
from fxpro_audit import EXPECTED
from first_passage import label

def main(path,out):
 b,passport=load(path,'Europe/Helsinki','FxPro')
 if passport['sha256']!=EXPECTED or len(b)!=999505:raise ValueError('archive')
 # Sparse deterministic audit only, not a significance or profitability test.
 counts=Counter()
 for i in range(0,len(b),1440):
  for side,d,h in itertools.product((-1,1),(30,50,75,100,150,200),(5,15,30,60,120,240)):
   x=label(b,i,side,d,h,8,2)
   counts[f'{side}/{d}/{h}/{x.result}']+=1
 result=dict(passport=passport,sampling='every 1440th row, not calendar days',costs=dict(fee=8,slip=2,status='scenario'),counts=counts,warning='descriptive outcomes only; no model selected')
 Path(out).write_text(json.dumps(result,indent=2))
 print(json.dumps(dict(rows=len(b),labels=sum(counts.values()),results=Counter({r:sum(n for k,n in counts.items() if k.endswith('/'+r)) for r in ('win','loss','ambiguous','missing','timeout','censored')}))))
if __name__=='__main__':main(*sys.argv[1:])
