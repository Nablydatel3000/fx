Monthly selection must ignore all snapshots from its cutoff onward.
This executable doctest changes future months and full-history net profit.

>>> from monthly_research import selections
>>> candidates=[dict(id='left'),dict(id='right')]
>>> months=['2024-05','2024-06','2024-07','2024-08','2024-09','2024-10','2024-11']
>>> records={'left':dict(monthly_cents=dict.fromkeys(months,10),net_cents=70),'right':dict(monthly_cents=dict.fromkeys(months,-10),net_cents=-70)}
>>> before=selections(candidates,records,'2024-11','stability')[0]['id']
>>> records['right']['monthly_cents']['2024-11']=10000000
>>> records['right']['net_cents']=10000000
>>> after=selections(candidates,records,'2024-11','stability')[0]['id']
>>> before==after=='left'
True
>>> selections(candidates,records,'2024-11','profit')[0]['id']=='left'
True
>>> selections(candidates,records,'2024-11','stability')[1]
['2024-05', '2024-06', '2024-07', '2024-08', '2024-09', '2024-10']
