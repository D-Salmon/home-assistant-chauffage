"""Convert a Home Assistant schedule into per-valve TRV-ZBT weekly programs."""

from datetime import time as clock_time
import re

from .model import PROFILES, temperature


DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def _minute(value, *, end=False):
    if isinstance(value, clock_time):
        value = value.isoformat()
    if end and value == "23:59:59.999999":
        # Home Assistant stores the end of a day as the last microsecond.
        return 1440
    match = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2})(?:\.(\d{1,6}))?)?", value) if isinstance(value, str) else None
    if not match:
        raise ValueError("Heure de planning invalide.")
    hour, minute = int(match[1]), int(match[2])
    if ((match[3] and int(match[3]) != 0) or (match[4] and int(match[4]) != 0)
            or minute > 59 or hour > 24 or (hour == 24 and minute)):
        raise ValueError("Heure de planning invalide.")
    return hour * 60 + minute


def _room_temperature(room, settings, profile):
    if profile in PROFILES:
        return temperature(room["temperatures"][profile])
    custom = settings.get("temperature_sets", {}).get(profile)
    if not custom:
        raise ValueError("Un jeu de températures du planning est introuvable.")
    return temperature(custom["temperatures"][room["id"]])


def compile_week(room, settings, schedule_data, lead_minutes=None):
    """Return seven 00:00-first programs; refuse an unrepresentable schedule."""
    if not isinstance(schedule_data, dict):
        raise ValueError("Planning indisponible pour la synchronisation des vannes.")
    programs = {}
    eco = _room_temperature(room, settings, "eco")
    base = []
    for day in DAYS:
        events = [(0, -1, eco)]
        for block in schedule_data.get(day, []):
            start, end = _minute(block["from"]), _minute(block["to"], end=True)
            if not 0 <= start < end <= 1440:
                raise ValueError("Plage horaire invalide pour la vanne.")
            profile = (block.get("data") or {}).get("profil", "confort")
            value = _room_temperature(room, settings, profile)
            events.extend(((start, 1, value), (end, 0, eco)))
        transitions = []
        for minute, _, value in sorted(events):
            if minute == 1440:
                continue
            if transitions and transitions[-1][0] == minute:
                transitions[-1] = (minute, value)
            elif not transitions or transitions[-1][1] != value:
                transitions.append((minute, value))
        # A same-time replacement can leave two adjacent equal temperatures.
        compact = []
        for minute, value in transitions:
            if not compact or compact[-1][1] != value:
                compact.append((minute, value))
        base.append(compact)
    if lead_minutes is not None:
        # Build a continuous, circular week before moving transitions. This also
        # lets an early start for a midnight change land on the previous day.
        transitions = []
        for day_index, day_events in enumerate(base):
            for minute, value in day_events:
                absolute = day_index * 1440 + minute
                if not transitions or transitions[-1][1] != value:
                    transitions.append((absolute, value))
        if transitions and transitions[0][1] == transitions[-1][1]:
            transitions.pop(0)
        shifted = []
        for index, (at, value) in enumerate(transitions):
            previous_at, previous_value = transitions[index - 1]
            if index == 0:
                previous_at -= 7 * 1440
            next_at = transitions[(index + 1) % len(transitions)][0]
            if index == len(transitions) - 1:
                next_at += 7 * 1440
            proposed = lead_minutes(previous_value, value) if value > previous_value else 0
            lead = max(0, min(180, round(float(proposed) / 5) * 5))
            # Never reverse two neighbouring setpoint changes.
            lead = min(lead, max(0, (at - previous_at) // 2),
                       max(0, (next_at - at) // 2))
            shifted.append(((at - lead) % (7 * 1440), value))
        shifted.sort()
        base = [[] for _ in DAYS]
        active = shifted[-1][1] if shifted else eco
        for day_index in range(7):
            beginning = day_index * 1440
            for at, value in shifted:
                if at < beginning:
                    active = value
                else:
                    break
            day_events = [(0, active)]
            for at, value in shifted:
                if beginning <= at < beginning + 1440:
                    minute = at - beginning
                    if minute == 0:
                        day_events[0] = (0, value)
                    elif day_events[-1][1] != value:
                        day_events.append((minute, value))
            base[day_index] = day_events
    for day, compact in zip(DAYS, base):
        if len(compact) > 12:
            raise ValueError(f"{day} dépasse les 12 changements quotidiens acceptés par la vanne.")
        programs[f"weekly_schedule_{day}"] = " ".join(
            f"{minute // 60:02d}:{minute % 60:02d}/{value:g}" for minute, value in compact
        )
    return programs

