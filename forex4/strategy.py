"""Forex 4 monthly-mode parameters; legacy Config remains unchanged."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Strategy:
    family: str = "momentum"
    tf: int = 15
    n: int = 20
    k: int = 50
    start: int = 0
    width: int = 24
    days: int = 127
    sl: int = 150
    rr: int = 3
    trail: int = 100
    model: str = "C"
    hold: int = 120
    threshold: int = 1
    carry: bool = True
    once: bool = False
    trail2_trigger: int | None = None
    trail2_distance: int | None = None

    def __post_init__(self):
        if (
            self.rr < 2
            or not isinstance(self.rr, int)
            or min(self.sl, self.tf, self.width) < 1
            or self.n < 2
            or self.trail < 0
            or self.model not in "ABCDEFG"
        ):
            raise ValueError("strategy")
        if self.trail2_trigger is not None and (
            not self.trail or self.trail2_trigger < self.trail
        ):
            raise ValueError("second trigger")
        if self.trail2_distance is not None and self.trail2_distance <= 0:
            raise ValueError("second distance")


def second_trigger(p):
    return getattr(p, "trail2_trigger", None) or 2 * p.trail


def second_distance(p):
    return getattr(p, "trail2_distance", None) or p.trail * 3 // 5
