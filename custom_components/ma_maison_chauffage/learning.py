"""Per-room, rolling-window heat-up learning helpers."""


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _weighted_median(values):
    """Return a robust median while favouring the most comparable observations."""
    ordered = sorted((value, max(0.001, weight)) for value, weight in values)
    threshold = sum(weight for _, weight in ordered) / 2
    total = 0
    for value, weight in ordered:
        total += weight
        if total >= threshold:
            return value
    return ordered[-1][0]


def _observation_weight(at, now, window_days, weather, outdoor, indoor, current, sample_gap, requested_gap):
    age = min(1, max(0, (now - at) / max(1, window_days * 86400)))
    weight = 1.5 - age  # a recent observation weighs up to three times an old one
    if _number(outdoor):
        weight *= 1 / (1 + abs(weather - outdoor) / 3) if _number(weather) else .5
    if _number(current):
        weight *= 1 / (1 + abs(indoor - current) / 2)
    if _number(sample_gap) and _number(requested_gap):
        weight *= 1 / (1 + abs(sample_gap - requested_gap) / 2)
    return weight


def _residual_heat(recent, now, window_days, outdoor):
    """Learn the delay and overshoot that remain after a valve stops heating."""
    episodes = []
    for index in range(1, len(recent)):
        previous, stopped = recent[index - 1], recent[index]
        if len(previous) < 3 or len(stopped) < 3 or not previous[2] or stopped[2]:
            continue
        try:
            stopped_at, base = stopped[:2]
            peak, peak_at = float(base), stopped_at
        except (TypeError, ValueError):
            continue
        observed = False
        for item in recent[index + 1:]:
            try:
                stamp, value, heating = item[:3]
                value = float(value)
            except (TypeError, ValueError):
                break
            if heating or stamp - stopped_at > 5400:
                break
            observed = True
            if value > peak:
                peak, peak_at = value, stamp
        if not observed:
            continue
        weather = stopped[3] if len(stopped) >= 4 and _number(stopped[3]) else None
        weight = _observation_weight(stopped_at, now, window_days, weather, outdoor,
                                     peak, None, None, None)
        episodes.append(((peak_at - stopped_at) / 60, max(0, peak - float(base)), weight))
    if len(episodes) < 3:
        return 0, 0, len(episodes)
    delay = _weighted_median((item[0], item[2]) for item in episodes)
    overshoot = _weighted_median((item[1], item[2]) for item in episodes)
    return delay, overshoot, len(episodes)


def add_sample(samples, now, temperature, heating, window_days, outdoor=None, target=None):
    """Keep one temperature observation per five-minute bucket for a rolling window."""
    cutoff = now - window_days * 86400
    kept = [item for item in samples if cutoff <= item[0] <= now and isinstance(item[1], (int, float))]
    if kept and now - kept[-1][0] < 300:
        return kept, False
    kept.append([now, float(temperature), bool(heating), outdoor if _number(outdoor) else None,
                 float(target) if _number(target) else None])
    return kept, True


def estimate_minutes(samples, current, target, now, window_days, warming, outdoor=None, fallback=30):
    """Estimate warm-up or cool-down duration from matching recent room observations."""
    cutoff = now - window_days * 86400
    recent = [item for item in samples if cutoff <= item[0] <= now]
    rates = []
    requested_gap = abs(target - current) if _number(current) and _number(target) else None
    for prev, item in zip(recent, recent[1:]):
        try:
            t0, v0 = prev[:2]
            t1, v1 = item[:2]
            t0, t1, v0, v1 = float(t0), float(t1), float(v0), float(v1)
        except (TypeError, ValueError):
            continue
        minutes = (t1 - t0) / 60
        rate = (v1 - v0) / minutes if minutes > 0 else 0
        matching_mode = len(prev) >= 3 and len(item) >= 3 and bool(prev[2]) == warming and bool(item[2]) == warming
        weather = (prev[3], item[3]) if len(prev) >= 4 and len(item) >= 4 else (None, None)
        if 5 <= minutes <= 90 and matching_mode and ((warming and 0.005 <= rate <= 0.12) or (not warming and -0.12 <= rate <= -0.005)):
            average_weather = sum(weather) / 2 if all(_number(value) for value in weather) else None
            indoor = (v0 + v1) / 2
            targets = (prev[4], item[4]) if len(prev) >= 5 and len(item) >= 5 else (None, None)
            sample_target = sum(targets) / 2 if all(_number(value) for value in targets) else None
            sample_gap = abs(sample_target - indoor) if _number(sample_target) else None
            weight = _observation_weight(t1, now, window_days, average_weather, outdoor,
                                         indoor, current, sample_gap, requested_gap)
            rates.append((rate if warming else -rate, weight))
    if not _number(current):
        return fallback, len(rates)
    if (warming and target <= current) or (not warming and target >= current):
        return 0, len(rates)
    if not rates:
        return fallback, 0
    rate = _weighted_median(rates)
    gap = abs(target - current)
    learned = gap / rate
    if not warming:
        residual_delay, residual_overshoot, residual_count = _residual_heat(recent, now, window_days, outdoor)
        if residual_count >= 3:
            learned = residual_delay + (gap + residual_overshoot) / rate
    count = len(rates)
    # Do not let one unusual observation move a whole weekly program. Keep the
    # documented 30-minute default until three matching rates exist, then blend
    # it out progressively before trusting the learned median at six samples.
    if count < 3:
        estimate = fallback
    elif count < 6:
        weight = (count - 2) / 4
        estimate = fallback * (1 - weight) + learned * weight
    else:
        estimate = learned
    return min(180, max(5, estimate)), count


def upcoming_blocks(schedule_data, now):
    """Return future schedule transitions in order, including returns to Eco."""
    if not isinstance(schedule_data, dict):
        return []
    names = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    candidates = []
    for offset in range(8):
        day = now.date().fromordinal(now.date().toordinal() + offset)
        for block in schedule_data.get(names[day.weekday()], []):
            try:
                profile = (block.get("data") or {}).get("profil", "confort")
                if not isinstance(profile, str) or not profile:
                    continue
                for field, next_profile, priority in (("from", profile, 0), ("to", "eco", 1)):
                    value = str(block[field])
                    if value == "23:59:59.999999":
                        hour, minute = 24, 0
                    else:
                        hour, minute = (int(part) for part in value.split(":", 2)[:2])
                    event_day = day
                    if hour == 24 and minute == 0:
                        event_day = day.fromordinal(day.toordinal() + 1)
                        hour = 0
                    stamp = now.replace(year=event_day.year, month=event_day.month, day=event_day.day,
                                        hour=hour, minute=minute, second=0, microsecond=0)
                    if stamp > now:
                        candidates.append((stamp.timestamp(), priority, next_profile))
            except (KeyError, ValueError, TypeError):
                continue
    transitions = []
    seen = set()
    for stamp, _, profile in sorted(candidates):
        if stamp not in seen:
            transitions.append((stamp, profile))
            seen.add(stamp)
    return transitions


def upcoming_block(schedule_data, now):
    """Return the next profile transition for existing callers."""
    transitions = upcoming_blocks(schedule_data, now)
    return transitions[0] if transitions else (None, None)

