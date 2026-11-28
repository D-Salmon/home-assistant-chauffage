"""Convert a Home Assistant schedule into per-valve TRV-ZBT weekly programs."""

from .model import PROFILES, temperature


DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def _minute(value):
    parts = value.split(":") if isinstance(value, str) else []
    if len(parts) not in (2, 3) or any(not part.isdecimal() for part in parts):
        raise ValueError("Heure de planning invalide.")
    hour, minute = int(parts[0]), int(parts[1])
    if (len(parts) == 3 and int(parts[2]) != 0) or minute > 59 or hour > 24 or (hour == 24 and minute):
        raise ValueError("Heure de planning invalide.")
    return hour * 60 + minute


def _room_temperature(room, settings, profile):
    if profile in PROFILES:
        return temperature(room["temperatures"][profile])
    custom = settings.get("temperature_sets", {}).get(profile)
    if not custom:
        raise ValueError("Un jeu de températures du planning est introuvable.")
    return temperature(custom["temperatures"][room["id"]])


def compile_week(room, settings, schedule_data):
    """Return seven 00:00-first programs; refuse an unrepresentable schedule."""
    if not isinstance(schedule_data, dict):
        raise ValueError("Planning indisponible pour la synchronisation des vannes.")
    programs = {}
    eco = _room_temperature(room, settings, "eco")
    for day in DAYS:
        events = [(0, -1, eco)]
        for block in schedule_data.get(day, []):
            start, end = _minute(block["from"]), _minute(block["to"])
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
        if len(compact) > 12:
            raise ValueError(f"{day} dépasse les 12 changements quotidiens acceptés par la vanne.")
        programs[f"weekly_schedule_{day}"] = " ".join(
            f"{minute // 60:02d}:{minute % 60:02d}/{value:g}" for minute, value in compact
        )
    return programs
