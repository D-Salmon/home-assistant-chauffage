"""Per-room PID for the TRV-ZBT heating opening. Idle remains under valve control."""
from dataclasses import dataclass
from math import isfinite


def valid(value):
    return type(value) in (float, int) and isfinite(value)


@dataclass
class Controller:
    target: float | None = None
    measured: float = 0
    sampled: float = 0
    integral: float = 0
    trend: float = 0
    requested: int | None = None

    def update(self, target, measured, now, maximum):
        """Use minutes, degrees C and percent. Differentiate the measurement only."""
        dt = (now - self.sampled) / 60
        if target != self.target or dt < 0 or dt > 5:
            self.integral = self.trend = 0
            dt = 0
        elif dt < 1:
            return self.requested
        error = target - measured
        if dt:
            # Smooth the slope over five minutes to limit sensor quantisation noise.
            self.trend += (measured - self.measured - self.trend * dt) / (5 + dt)
        floor = min(15, maximum)
        base = 15 + 45 * error - 90 * self.trend
        output = base + self.integral
        if not (output >= maximum and error > 0 or output <= floor and error < 0):
            self.integral = max(-15, min(60, self.integral + error * dt))
        self.target, self.measured, self.sampled = target, measured, now
        self.requested = max(floor, min(maximum, round((base + self.integral) / 5) * 5))
        return self.requested
