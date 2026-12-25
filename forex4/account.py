"""USD account gate, fixed 1000 EUR notional. Broker inputs must be explicit."""
from dataclasses import dataclass

@dataclass
class Account:
    leverage: float
    stopout: float
    balance: float=10
    stopped: bool=False
    day: int|None=None
    day_start: float=10
    target_reached: bool=False
    def __post_init__(self):
        if self.leverage<=0 or not 0<self.stopout<=1:raise ValueError('broker scenario required')
    def enter(self,day,eurusd,opening_cost):
        if self.day!=day:
            self.day,self.day_start,self.target_reached=day,self.balance,False
        if self.stopped or self.target_reached:return False
        if self.balance-opening_cost<1000*eurusd/self.leverage:
            self.stopped=True
            return False
        return True
    def observe(self,eurusd,net_liquidation,position=True):
        equity=self.balance+net_liquidation
        if equity<=0 or position and equity<=self.stopout*1000*eurusd/self.leverage:
            self.balance=equity
            self.stopped=True
            return 'stopout'
        if equity-self.day_start>=.5:
            self.balance=equity
            self.target_reached=True
            return 'daily_target'
        return 'hold'
    def settle(self,pnl):
        if self.stopped:raise ValueError('account already stopped')
        self.balance+=pnl
        if self.balance<=0:self.stopped=True
