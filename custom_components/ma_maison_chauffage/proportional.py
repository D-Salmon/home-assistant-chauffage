"""Per-room PID for the TRV-ZBT heating opening. Idle remains under valve control."""
from dataclasses import dataclass
from math import isfinite


def valid(value):
    return type(value) in (float, int) and isfinite(value)


@dataclass
class ThermalWindow:
    """Short-lived observations. Persist only bounded averages in the room profile."""
    phase: str = ""
    start: float = 0
    last: float = 0
    initial: float = 0
    peak: float = 0

    def observe(self, profile, now, temp, opening, relay, outdoor):
        if relay not in ("on", "off") or not valid(opening) or not 0 <= opening <= 100:
            self.phase = ""
            return False
        if not 0 <= now - self.last <= 120:
            self.phase = ""
        self.last = now
        if opening and relay == "on":
            phase = heat_band(opening)
        elif self.phase.startswith("heat") or self.phase == "coast":
            phase = "coast"
        else:
            phase = cooling_band(outdoor)
        if phase != self.phase:
            self.phase, self.start, self.initial, self.peak = phase, now, temp, temp
            return False
        self.peak = max(temp, self.peak)
        minutes = (now - self.start) / 60
        if minutes < (5 if phase.startswith("heat") else 10):
            return False
        if phase == "coast":
            value = self.peak - self.initial
            self.phase = cooling_band(outdoor)
            limit = 0.8
        else:
            value = (temp - self.initial) / minutes
            if phase.startswith("cool"):
                value = -value
            limit = 0.12
        self.start, self.initial, self.peak = now, temp, temp
        if abs(value) > limit:
            return False
        count, mean = profile.get(phase, (0, 0))
        profile[phase] = [count + 1, mean + (max(0, value) - mean) / min(12, count + 1)]
        return True


def heat_band(opening):
    return "heat_low" if opening <= 33 else "heat_mid" if opening <= 66 else "heat_high"


def cooling_band(outdoor):
    if not valid(outdoor) or not -50 <= outdoor <= 55:
        return "cool"
    return "cool_cold" if outdoor < 8 else "cool_mild"


def learned(profile, key):
    count, mean = profile.get(key, (0, 0))
    return mean if count >= 3 else 0


@dataclass
class Controller:
    direct: bool = False
    target: float | None = None
    measured: float = 0
    sampled: float = 0
    integral: float = 0
    trend: float = 0
    requested: int | None = None

    powered: bool = False
    small_since: float = 0
    direction: int = 0
    prediction: float = 0
    maximum: int = 100

    def defer(self, current, goal, now):
        """Pass zero crossings and large changes. Debounce small corrections."""
        delta = goal - current
        if not current or not goal or not delta or abs(delta) >= 3:
            self.direction = 0
            return False
        direction = 1 if delta > 0 else -1
        if direction != self.direction or now < self.small_since:
            self.small_since, self.direction = now, direction
        return now - self.small_since < 180

    def update(self, target, measured, now, maximum, *, powered=False, profile=None,
               opening=0, outdoor=None):
        """Use minutes, degrees C and percent. Differentiate the measurement only."""
        dt = (now - self.sampled) / 60
        if not powered:
            self.powered = False
        if measured >= target:
            # Discard both the accumulated demand and the pre-closure slope.
            self.target, self.measured, self.sampled = target, measured, now
            self.integral = self.trend = self.prediction = 0
            self.powered = False
            self.requested = 0
            return 0
        if target != self.target or dt < 0 or dt > 5:
            self.direction = 0
            self.integral = self.trend = 0
            dt = 0
        elif dt < 1:
            return self.requested
        error = target - measured
        if dt:
            # Smooth the slope over five minutes to limit sensor quantisation noise.
            self.trend += (measured - self.measured - self.trend * dt) / (5 + dt)
        # Predict only while actually rising. Never use stored heat alone to
        # prevent a cold room from starting a cycle.
        self.prediction = 0
        if self.direct and self.trend > 0:
            profile = profile or {}
            rate = learned(profile, heat_band(opening)) if powered and opening else 0
            loss = learned(profile, cooling_band(outdoor))
            residual = learned(profile, "coast")
            slope = self.trend + 0.25 * (rate - self.trend) if rate else self.trend
            self.prediction = min(0.5, max(0, 4 * (slope - loss) + residual * min(1, self.trend / .04)))
        base = 45 * (error - self.prediction) - 90 * self.trend
        # Integrate only across complete powered samples in direct mode.
        if self.prediction >= error:
            self.integral = 0
        elif (not self.direct or (powered and self.powered)) and base + self.integral < maximum:
            self.integral = min(60, self.integral + error * dt)
        self.powered = powered
        self.target, self.measured, self.sampled = target, measured, now
        self.requested = max(0, min(maximum, round(base + self.integral)))
        return self.requested
