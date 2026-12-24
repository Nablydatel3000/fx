Clock scenario checks, not broker timezone identification
=========================================================

The original Series remains unchanged. Winter/summer offsets implement the
specified fixed/US-DST scenarios; geographic broker correspondence is unknown.

>>> from interactions.experiment import minute
>>> from market import Series
>>> from interactions.clock import retime
>>> b = Series()
>>> _ = [b.a.extend((t,t,100000,100010,99990,100000,14)) for t in (minute('2024-02-01'),minute('2024-08-01'))]
>>> original = b.a.tobytes()
>>> winter_summer = retime(b, 'us_dst')
>>> [b[i][1]-winter_summer[i][0] for i in range(2)]
[120, 180]
>>> [b[i][1]-retime(b, 'fixed2')[i][0] for i in range(2)]
[120, 120]
>>> [b[i][1]-retime(b, 'fixed3')[i][0] for i in range(2)]
[180, 180]
>>> b.a.tobytes() == original
True
>>> all(winter_summer[i][1:] == b[i][1:] for i in range(2))
True
