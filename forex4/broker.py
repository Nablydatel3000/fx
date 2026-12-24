"""Explicit USD scenario. A price point at 0.01 EURUSD lot is one US cent."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Broker:
    leverage: int = 200
    stopout_ppm: int = 500000
    commission: int = 8
    slip: int = 2
    swap_buy: int = 5
    swap_sell: int = 5
    min_stop: int = 10
    fixed_spread: int | None = None
    deposit: int = 1000
    daily_target: int | None = None
    confirmed: bool = False

    def __post_init__(self):
        integers = (
            self.leverage,
            self.stopout_ppm,
            self.commission,
            self.slip,
            self.swap_buy,
            self.swap_sell,
            self.min_stop,
            self.deposit,
        )
        if any(
            not isinstance(value, int) or isinstance(value, bool) for value in integers
        ):
            raise ValueError("integer cents and points required")
        if self.fixed_spread is not None and (
            not isinstance(self.fixed_spread, int)
            or isinstance(self.fixed_spread, bool)
        ):
            raise ValueError("integer spread points required")
        if (
            self.leverage <= 0
            or not 0 < self.stopout_ppm <= 1000000
            or min(self.commission, self.slip, self.min_stop) < 0
            or self.deposit <= 0
            or (
                self.daily_target is not None
                and (
                    not isinstance(self.daily_target, int)
                    or isinstance(self.daily_target, bool)
                    or self.daily_target <= 0
                )
            )
        ):
            raise ValueError("invalid broker scenario")
        if self.fixed_spread is not None and self.fixed_spread < 0:
            raise ValueError("spread")


class Book:
    def __init__(self, r):
        self.r = r
        self.balance = r.deposit
        self.day = None
        self.baseline = r.deposit
        self.blocked = False
        self.stopped = False
        self.reason = None
        self.previous_equity = r.deposit
        self.targets = 0
        self.margin_rejections = 0
        self.stopouts = 0
        self.entry_attempts = 0
        self.blocked_entries = 0
        self.peak = r.deposit
        self.minimum = r.deposit
        self.drawdown = 0
        self.max_margin = 0.0
        self.min_level = None
        self.required_capital_cents = 0
        self.month_equity = {}
        self.last_equity = r.deposit
        self._clock_day = None
        self._month = None

    def roll(self, day):
        if self.day != day:
            self.day = day
            self.baseline = self.previous_equity
            self.blocked = False

    def enter(self, bid, spread):
        if self.stopped or self.blocked:
            self.blocked_entries += 1
            return False
        self.entry_attempts += 1
        # Full round-turn cost and immediate liquidation slippage reserved.
        equity = self.balance - spread - self.r.commission - 2 * self.r.slip
        required = (
            (bid + self.r.leverage - 1) // self.r.leverage
            - (self.balance - self.r.deposit)
            + spread
            + self.r.commission
            + 2 * self.r.slip
        )
        self.required_capital_cents = max(self.required_capital_cents, required)
        if equity * self.r.leverage < bid or equity <= 0:
            self.stopped = True
            self.reason = "margin_rejected"
            self.margin_rejections += 1
            return False
        return True

    def clock(self, utc, server):
        day = server // 1440
        if day != self._clock_day:
            from datetime import datetime, timezone

            self._month = datetime.fromtimestamp(server * 60, timezone.utc).strftime(
                "%Y-%m"
            )
            self._clock_day = day
        self.month_equity[self._month] = self.last_equity

    def mark(self, bid, net):
        equity = self.balance + net
        self.peak = max(self.peak, equity)
        self.minimum = min(self.minimum, equity)
        self.drawdown = max(self.drawdown, self.peak - equity)
        self.required_capital_cents = max(
            self.required_capital_cents,
            bid * self.r.stopout_ppm // (self.r.leverage * 1000000)
            - (equity - self.r.deposit)
            + 1,
        )
        self.last_equity = equity
        if self._month is not None:
            self.month_equity[self._month] = equity
        margin = bid / self.r.leverage
        self.max_margin = max(self.max_margin, margin)
        level = equity / margin if margin else 0
        self.min_level = level if self.min_level is None else min(level, self.min_level)

    def boundary(self, entry, side, ask_offset, fee):
        # Largest signed integer movement with equity <= stop-out margin.
        k = self.r.leverage * 1000000
        return (
            (entry - ask_offset) * self.r.stopout_ppm - (self.balance - fee) * k
        ) // (k - side * self.r.stopout_ppm)

    def remaining(self):
        return (
            float("inf")
            if self.r.daily_target is None
            else self.baseline + self.r.daily_target - self.balance
        )

    def close(self, net, reason):
        self.balance += net
        self.previous_equity = self.balance
        self.last_equity = self.balance
        if self._month is not None:
            self.month_equity[self._month] = self.balance
        if reason == "stopout":
            self.stopouts += 1
        if reason == "stopout" or self.balance <= 0:
            self.stopped = True
            self.reason = "stopout" if reason == "stopout" else "ruin"
        if (
            self.r.daily_target is not None
            and self.balance - self.baseline >= self.r.daily_target
        ):
            self.blocked = True
            self.targets += 1
