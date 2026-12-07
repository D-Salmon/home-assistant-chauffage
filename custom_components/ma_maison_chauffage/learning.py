"""Per-room, rolling-window heat-up learning helpers."""
from statistics import median


def add_sample(samples, now, temperature, heating, window_days, outdoor=None):
    """Keep one temperature observation per five-minute bucket for a rolling window."""
    cutoff = now - window_days * 86400
    kept = [item for item in samples if cutoff <= item[0] <= now and isinstance(item[1], (int, float))]
    if kept and now - kept[-1][0] < 300:
        return kept, False
    kept.append([now, float(temperature), bool(heating), outdoor if isinstance(outdoor, (int, float)) else None])
    return kept, True


def estimate_minutes(samples, current, target, now, window_days, warming, outdoor=None, fallback=30):
    """Estimate warm-up or cool-down duration from matching recent room observations."""
    cutoff = now - window_days * 86400
    recent = [item for item in samples if cutoff <= item[0] <= now]
    rates = []
    for prev, item in zip(recent, recent[1:]):
        t0, v0 = prev[:2]
        t1, v1 = item[:2]
        minutes = (t1 - t0) / 60
        rate = (v1 - v0) / minutes if minutes > 0 else 0
        matching_mode = len(prev) >= 3 and len(item) >= 3 and bool(prev[2]) == warming and bool(item[2]) == warming
        weather = (prev[3], item[3]) if len(prev) >= 4 and len(item) >= 4 else (None, None)
        if 5 <= minutes <= 90 and matching_mode and ((warming and 0.005 <= rate <= 0.12) or (not warming and -0.12 <= rate <= -0.005)):
            rates.append((rate if warming else -rate, weather))
    if not isinstance(current, (int, float)):
        return fallback, len(rates)
    if (warming and target <= current) or (not warming and target >= current):
        return 0, len(rates)
    if not rates:
        return fallback, 0
    weather_rates = [rate for rate, pair in rates if isinstance(outdoor, (int, float)) and all(isinstance(v, (int, float)) for v in pair) and abs(sum(pair) / 2 - outdoor) <= 5]
    usable = weather_rates if len(weather_rates) >= 3 else [rate for rate, _ in rates]
    learned = abs(target - current) / median(usable)
    count = len(usable)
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

