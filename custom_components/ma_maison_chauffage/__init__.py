"""Persistent dynamic room registry and local heating coordinator."""
import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import logging
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from homeassistant.const import EVENT_HOMEASSISTANT_STARTED, EVENT_HOMEASSISTANT_STOP, EVENT_STATE_CHANGED
from homeassistant.components import mqtt
from homeassistant.components.mqtt.client import async_subscribe
from homeassistant.core import callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .model import change, decide, initial_data, supported_temperature, target, valve_override_temperature
from .learning import add_sample, estimate_minutes, upcoming_blocks
from .mqtt_topics import bridge_devices, discover_topic
from .native_schedule import compile_week
from .usage import advance
from .proportional import Controller, ThermalWindow, valid

DOMAIN = "ma_maison_chauffage"
SIGNAL = DOMAIN + "_updated"
_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, entry):
    from .frontend import async_setup_frontend
    await async_setup_frontend(hass)
    runtime = HeatingRuntime(hass, entry.entry_id, entry.options.get("house_name", "Ma maison"))
    await runtime.load()
    hass.data[DOMAIN] = runtime
    entry.async_on_unload(entry.add_update_listener(async_update_options))
    hass.services.async_register(DOMAIN, "command", runtime.command)
    await hass.config_entries.async_forward_entry_setups(entry, ["sensor"])
    runtime.subscribe()
    if hass.is_running:
        await runtime.start()
    else:
        runtime.unsubs.append(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, runtime.start))
    return True


async def async_update_options(hass, entry):
    """Apply the display name without unloading the relay controller."""
    runtime = hass.data.get(DOMAIN)
    if runtime:
        runtime.house_name = entry.options.get("house_name", "Ma maison")
        runtime.data["settings"]["house_name"] = runtime.house_name
        runtime.data["revision"] += 1
        await runtime.persist()
        async_dispatcher_send(hass, SIGNAL)


async def async_unload_entry(hass, entry):
    runtime = hass.data[DOMAIN]
    # Stop requesting heat before an intentional unload. Failure refuses unload.
    if not await runtime.stop():
        return False
    if not await hass.config_entries.async_unload_platforms(entry, ["sensor"]):
        runtime.subscribe()
        await runtime.start()
        return False
    hass.services.async_remove(DOMAIN, "command")
    hass.data.pop(DOMAIN, None)
    return True


class HeatingRuntime:
    def __init__(self, hass, entry_id, house_name="Ma maison"):
        self.hass = hass
        self.house_name = house_name
        self.store = Store(hass, 1, DOMAIN + "." + entry_id, atomic_writes=True)
        self.override_history = {}
        self.opening_limits = {}
        self.controllers = {}
        self.opening_sent = {}
        self.restore_sent = {}
        self.data = initial_data()
        self.memory = {}
        self.learning = {}
        self.thermal_profiles = {}
        self.thermal_windows = {}
        self.overheated_rooms = {}
        self.usage = {"days": {}, "reset_at": None}
        self.usage_last_at = None
        self.usage_last_state = None
        self.usage_persist_at = 0
        self.schedule_data = None
        self.schedule_data_at = 0
        self.status = {"rooms": [], "faults": [], "relay": "unknown", "revision": 0}
        self.lock = asyncio.Lock()
        self.unsubs = []
        self.started = False
        self.reset = True
        self.tasks = {}
        self.external_temperature_tasks = {}
        self.external_temperature_errors = {}
        self.temperature_source_tasks = {}
        self.temperature_source_attempts = {}
        self.temperature_source_errors = {}
        self.sent_setpoints = {}
        self.dial_pending = {}
        self.previous_targets = {}
        self.command_errors = {}
        self.retry_after = {}
        self.limit = asyncio.Semaphore(4)
        self.last_notice = None
        self.mqtt_unsubs = {}
        self.mqtt_states = {}
        self.mqtt_bridge_unsub = None
        self.mqtt_bridges = {}
        self.discovered_topics = {}
        self.mqtt_payloads = {}
        self.bridge_models = {}
        self.native_attempts = {}
        self.native_programs = {}
        self.native_errors = {}
        self.native_mismatches = {}
        self.native_rejected = {}
        self.native_tasks = {}
        self.native_sent_at = {}
        self.native_sources = {}
        self.native_confirmed = {}
        self.native_sync_history = {}
        self.native_sync_dirty = False
        self.native_limit = asyncio.Semaphore(1)

    async def load(self):
        saved = await self.store.async_load()
        if saved:
            self.override_history = saved.get("override_history", {})
            self.opening_limits = saved.get("opening_limits", {})
            self.data = saved["configuration"]
            self.memory = saved.get("memory", {})
            self.learning = saved.get("learning", {})
            self.thermal_profiles = saved.get("thermal_profiles", {})
            self.usage = saved.get("usage", {"days": {}, "reset_at": None})
            self.native_confirmed = saved.get("native_confirmed", {})
            self.native_sync_history = saved.get("native_sync_history", {})
        self.data["settings"].pop("anticipation_cooling_enabled", None)
        had_house_name = "house_name" in self.data["settings"]
        for key, value in initial_data()["settings"].items():
            self.data["settings"].setdefault(key, value)
        for room in self.data["rooms"]:
            room.setdefault("last_seen", "")
            room.setdefault("pause_entity", "")
            room.setdefault("external_temperature_sensor", "")
            room.setdefault("external_temperature_input", "")
        if not had_house_name:
            self.data["settings"]["house_name"] = self.house_name

    async def persist(self):
        await self.store.async_save(self.storage_payload())
        self.native_sync_dirty = False

    def storage_payload(self, configuration=None, learning=None, native_confirmed=None, sync_history=None):
        """Build the complete durable state for both regular and transactional saves."""
        return {
            "override_history": deepcopy(getattr(self, "override_history", {})),
            "thermal_profiles": deepcopy(getattr(self, "thermal_profiles", {})),
            "opening_limits": deepcopy(getattr(self, "opening_limits", {})),
            "configuration": deepcopy(self.data if configuration is None else configuration),
            "memory": deepcopy(self.memory),
            "learning": deepcopy(self.learning if learning is None else learning),
            "usage": deepcopy(getattr(self, "usage", {"days": {}, "reset_at": None})),
            "native_confirmed": deepcopy(self.native_confirmed if native_confirmed is None else native_confirmed),
            "native_sync_history": deepcopy(getattr(self, "native_sync_history", {})
                                                if sync_history is None else sync_history),
        }

    def record_native_sync(self, room_id, status, message, now=None, differences=None):
        """Keep a compact per-valve journal without duplicating repeated tick errors."""
        if not hasattr(self, "native_sync_history"):
            self.native_sync_history = {}
        history = self.native_sync_history.setdefault(room_id, [])
        event = {"at": time.time() if now is None else now, "status": status, "message": message}
        if differences:
            event["differences"] = list(differences)
        if (status not in ("attempt", "success", "ignored") and history
                and history[-1].get("status") == status and history[-1].get("message") == message):
            return False
        history.append(event)
        self.native_sync_history[room_id] = history[-20:]
        self.native_sync_dirty = True
        return True

    def update_usage(self, now, actual):
        """Credit relay-on time without counting periods when HA was stopped."""
        if not hasattr(self, "usage"):
            self.usage = {"days": {}, "reset_at": None}
        previous = getattr(self, "usage_last_state", None)
        last_at = getattr(self, "usage_last_at", None)
        relay = self.data["settings"]["relay"]
        states = getattr(self.hass, "states", None)
        state = states.get(relay) if relay and states else None
        changed_at = state.last_changed.timestamp() if state and getattr(state, "last_changed", None) else None
        try:
            local_timezone = ZoneInfo(getattr(getattr(self.hass, "config", None), "time_zone", "UTC"))
        except ZoneInfoNotFoundError:
            local_timezone = timezone.utc
        elapsed = advance(self.usage["days"], last_at, previous, now, actual, changed_at, local_timezone)
        cutoff = f"{datetime.fromtimestamp(now, local_timezone).year - 1}-01-01"
        for day in tuple(self.usage["days"]):
            if day < cutoff:
                del self.usage["days"][day]
        self.usage_last_at = now
        self.usage_last_state = actual
        return elapsed, previous is not None and previous != actual

    def usage_summary(self):
        """Expose compact monthly totals instead of the complete daily store."""
        months = {}
        for day, seconds in self.usage["days"].items():
            month = day[:7]
            months[month] = months.get(month, 0.0) + seconds
        return {"months": months, "reset_at": self.usage["reset_at"]}

    @callback
    def subscribe(self):
        self.unsubs.append(async_track_time_interval(self.hass, self.tick, timedelta(seconds=15)))
        self.unsubs.append(self.hass.bus.async_listen(EVENT_STATE_CHANGED, self.state_changed))
        self.unsubs.append(self.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, self.shutdown))

    @callback
    def state_changed(self, event):
        s = self.data["settings"]
        watched = {s["relay"], s["active_schedule"]}
        watched.update(r["entity"] for r in self.data["rooms"])
        watched.update(r.get("pause_entity", "") for r in self.data["rooms"] if r.get("pause_entity"))
        watched.update(r["last_seen"] for r in self.data["rooms"] if r["last_seen"])
        watched.update(r.get("external_temperature_sensor", "") for r in self.data["rooms"] if r.get("external_temperature_sensor"))
        watched.update(r.get("external_temperature_input", "") for r in self.data["rooms"] if r.get("external_temperature_input"))
        entity = event.data.get("entity_id")
        if self.started and entity in watched:
            if entity == s["active_schedule"]:
                self.schedule_data = None
                self.schedule_data_at = 0
            old_state, new_state = event.data.get("old_state"), event.data.get("new_state")
            if new_state and new_state.state == "on" and (not old_state or old_state.state != "on"):
                for paused_room in self.data["rooms"]:
                    if paused_room.get("pause_entity") == entity:
                        task = self.tasks.pop(paused_room["id"], None)
                        if task:
                            task.cancel()
                        self.hass.async_create_task(self.pause_valve(paused_room))
            old_temp = old_state.attributes.get("temperature") if old_state else None
            new_temp = new_state.attributes.get("temperature") if new_state else None
            room = next((r for r in self.data["rooms"] if r["entity"] == entity), None)
            # A TRV can report the new setpoint before, with or after switching
            # from Auto to Heat. Wait for the final dial value in all three cases.
            if (room and old_temp is not None and new_temp is not None
                    and ((old_state.state == new_state.state and new_state.state in ("heat", "auto")
                          and old_temp != new_temp)
                         or (old_state.state == "auto" and new_state.state == "heat"
                             and room["id"] not in self.tasks))
                    and s["enabled"] and not s["absent"]):
                token = object()
                self.dial_pending[room["id"]] = token
                self.hass.async_create_task(self.valve_setpoint_changed(
                    room["id"], new_temp, new_state.state, self.data["revision"], token, time.time()))
                return
            if not self.lock.locked():
                self.hass.async_create_task(self.tick())

    async def valve_setpoint_changed(self, room_id, value, mode, revision, token, observed_at):
        # Wait for the last notch of the dial and for transient Zigbee echoes.
        try:
            await asyncio.sleep(5)
            if self.dial_pending.get(room_id) is not token or not self.started:
                return
            await self.adopt_valve_setpoint(room_id, value, mode, revision, token, observed_at)
        finally:
            if self.dial_pending.get(room_id) is token:
                self.dial_pending.pop(room_id)
        if self.started:
            await self.tick()

    async def save_with_history(self, payload, room_id, source, now):
        """Commit configuration and its audit entry together."""
        history = payload["override_history"]
        room = next(item for item in payload["configuration"]["rooms"] if item["id"] == room_id)
        row = next((item for item in self.status.get("rooms", []) if item["id"] == room_id), {})
        override = room.get("override") or {}
        event = {"at": now, "source": source, "old": row.get("target"),
                 "new": override.get("temperature"), "until": override.get("until")}
        history[room_id] = (history.get(room_id, []) + [event])[-20:]
        await self.store.async_save(payload)
        self.override_history = history
        row["override_history"] = deepcopy(history[room_id])

    def sync_in_progress_or_recent(self, room_id, observed_at, now):
        """Check the report time, including the five seconds spent debouncing."""
        if room_id in self.native_tasks:
            return True
        last = getattr(self, "native_sent_at", {}).get(room_id, 0)
        history = self.native_sync_history.get(room_id, [])
        stamps = [e["at"] for e in history if e["status"] in ("attempt", "success")]
        return any(stamp and observed_at - 60 < stamp <= now for stamp in [last, *stamps])

    async def adopt_valve_setpoint(self, room_id, value, mode=None, revision=None, token=None,
                                   observed_at=None):
        """Turn a physical valve adjustment into a fresh three-hour override."""
        async with self.lock:
            now = time.time()
            room = next((r for r in self.data["rooms"] if r["id"] == room_id), None)
            if not room:
                return
            if not self.started or self.room_paused(room, now):
                return
            if token is not None and (self.dial_pending.get(room_id) is not token
                                      or revision != self.data["revision"]):
                return
            state = self.snapshot(room["entity"])
            if (not state or state["state"] not in ("heat", "auto")
                    or (mode and state["state"] != mode)
                    or state["attributes"].get("temperature") != value):
                return
            row = next((r for r in self.status.get("rooms", []) if r["id"] == room_id), None)
            if not row or row.get("target") is None or value == row["target"]:
                return
            observed_at = now if observed_at is None else observed_at
            if self.sync_in_progress_or_recent(room_id, observed_at, now):
                self.record_native_sync(
                    room_id, "ignored",
                    f"Consigne de vanne ignorée pendant la synchronisation ou dans les 60 s suivantes "
                    f"({value} °C, consigne attendue {row['target']} °C).", observed_at)
                return
            if any(isinstance(row.get(k), (int, float)) and 0 <= row[k] - now <= 120 and row.get(v) == value
                   for k, v in (("next_transition_at", "next_transition_target"),
                                ("native_next_at", "native_next_target"))):
                return
            if row.get("profile") == "anticipation chauffe" and value == row.get("planning_target"):
                return
            previous, changed_at = self.previous_targets.get(room_id, (None, 0))
            if value == previous and now - changed_at < 600:
                return
            # A delayed report after expiry must not restart the same override.
            history = getattr(self, "override_history", {}).get(room_id, [])
            last = history[-1] if history else {}
            if (last.get("new") == value and last.get("until") is not None
                    and 0 <= now - last["until"] < 600):
                return
            native_status = row.get("native_schedule")
            # A tick during the debounce changes the native status to ready
            # while the valve is in Heat, even though its program is confirmed.
            manual_heat = (state["state"] == "heat" and token is not None
                           and native_status in ("active", "ready")
                           and (room.get("override") or {}).get("until", 0) <= now)
            if state["state"] == "auto" or manual_heat:
                program = self.native_programs.get(room_id)
                confirmed = self.native_confirmed.get(room_id) or {}
                if (not self.data["settings"].get("native_schedule_enabled")
                        or (not manual_heat and native_status != "active")
                        or not program or confirmed.get("program") != program
                        or room_id in self.native_tasks or self.native_expected(room_id, now)[0] is None
                        or self.native_transition_matches(room_id, value, now)):
                    return
            elif row.get("native_schedule") == "active":
                return
            recent = [(sent, at) for sent, at in self.sent_setpoints.get(room_id, []) if now - at < 600]
            self.sent_setpoints[room_id] = recent
            numeric = valve_override_temperature(room, self.data["settings"], value, {sent for sent, _ in recent}, now)
            if numeric is None:
                return
            new = change(self.data, "override", {"id": room_id, "temperature": numeric, "hours": 3}, now)
            await self.save_with_history(self.storage_payload(configuration=new), room_id, "valve", now)
            self.data = new
            task = self.tasks.pop(room_id, None)
            if task:
                task.cancel()
            self.retry_after.pop(room_id, None)
            self.publish()

    def native_transition_matches(self, room_id, value, now):
        """Distinguish an Auto schedule transition from a physical dial change."""
        expected, coming = self.native_expected(room_id, now)
        previous = self.native_expected(room_id, now - 600)[0]
        if value in (expected, coming, previous):
            return True
        # A cached confirmation can outlive a different program reported by MQTT.
        topic = self.native_confirmed.get(room_id, {}).get("topic")
        reported = getattr(self, "mqtt_payloads", {}).get(topic, {})
        if not reported:
            return False
        for stamp in (now, now - 600):
            current, imminent = self.native_expected(room_id, stamp, reported)
            if value in (current, imminent):
                return True
        return False

    def native_expected(self, room_id, now, program=None):
        """Read either the compiled schedule or the valve's latest report."""
        if program is None:
            program = self.native_programs.get(room_id)
        if not program:
            return None, None
        try:
            zone_name = getattr(getattr(self.hass, "config", None), "time_zone", "UTC")
            zone = timezone.utc if zone_name == "UTC" else ZoneInfo(zone_name)
            local = datetime.fromtimestamp(now, zone)
            key = "weekly_schedule_" + ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")[local.weekday()]
            minute = local.hour * 60 + local.minute
            transitions = [(int(stamp[:2]) * 60 + int(stamp[3:]), float(temp))
                           for stamp, temp in (item.split("/") for item in program[key].split())]
            expected = next((temp for at, temp in reversed(transitions) if at <= minute), None)
            coming = next((temp for at, temp in transitions if 0 < at - minute <= 2), None)
            return expected, coming
        except (AttributeError, KeyError, ValueError, TypeError, ZoneInfoNotFoundError):
            return None, None

    def native_next_transition(self, room_id, now):
        """Return the next effective transition from the compiled valve program."""
        transitions = self.native_transitions(room_id, now, now + 8 * 86400)
        return transitions[0] if transitions else (None, None)

    def native_transitions(self, room_id, now, until):
        """Return effective compiled-program changes between two timestamps."""
        program = self.native_programs.get(room_id)
        if not program:
            return []
        try:
            zone_name = getattr(getattr(self.hass, "config", None), "time_zone", "UTC")
            zone = timezone.utc if zone_name == "UTC" else ZoneInfo(zone_name)
            local = datetime.fromtimestamp(now, zone)
            days = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
            active = self.native_expected(room_id, now)[0]
            candidates = []
            for offset in range(8):
                day = local + timedelta(days=offset)
                key = "weekly_schedule_" + days[day.weekday()]
                for stamp, value in (item.split("/") for item in program[key].split()):
                    hour, minute = (int(part) for part in stamp.split(":"))
                    event = day.replace(hour=hour, minute=minute, second=0, microsecond=0)
                    if now < event.timestamp() <= until:
                        candidates.append((event.timestamp(), float(value)))
            effective = []
            for event_at, value in sorted(candidates):
                if active is None or value != active:
                    effective.append((event_at, value))
                active = value
        except (KeyError, ValueError, TypeError, ZoneInfoNotFoundError):
            return []
        return effective

    def next_planning_transition(self, room, settings, current, now):
        """Return the next base-schedule transition that changes this room."""
        zone_name = getattr(getattr(self.hass, "config", None), "time_zone", "UTC")
        try:
            zone = timezone.utc if zone_name == "UTC" else ZoneInfo(zone_name)
        except ZoneInfoNotFoundError:
            zone = timezone.utc
        current_time = datetime.fromtimestamp(now, zone)
        for event_at, profile in upcoming_blocks(getattr(self, "schedule_data", None), current_time):
            value = room["temperatures"].get(profile)
            if value is None:
                custom = settings.get("temperature_sets", {}).get(profile)
                if custom:
                    value = custom.get("temperatures", {}).get(room["id"])
            if value is not None and value != current:
                return event_at, profile, value
        return None, None, None

    @staticmethod
    def profile_temperature(room, settings, profile):
        value = room["temperatures"].get(profile)
        if value is None:
            value = (settings.get("temperature_sets", {}).get(profile) or {}).get("temperatures", {}).get(room["id"])
        return value

    def room_timeline(self, room, settings, current, current_profile, planning_current,
                      planning_profile, now, allow_native=False, paused=False):
        """Build a compact 24-hour preview, preferring the compiled valve program."""
        until = now + 86400
        preview_start = now - now % 60
        native_current = self.native_expected(room["id"], now)[0]
        native_changes = self.native_transitions(room["id"], now, until)
        if allow_native and native_current is not None:
            events = [{"at": preview_start, "target": native_current, "profile": "Programme vanne", "source": "native"}]
            events.extend({"at": at, "target": value, "profile": "Programme vanne", "source": "native"}
                          for at, value in native_changes)
            return events[:20]
        events = []
        if isinstance(current, (int, float)):
            events.append({"at": preview_start, "target": current, "profile": current_profile, "source": "ha"})
        if paused or settings.get("absent") or room.get("mode") != "planning":
            return events
        zone_name = getattr(getattr(self.hass, "config", None), "time_zone", "UTC")
        try:
            zone = timezone.utc if zone_name == "UTC" else ZoneInfo(zone_name)
        except ZoneInfoNotFoundError:
            zone = timezone.utc
        active, active_profile = planning_current, planning_profile
        transitions = upcoming_blocks(getattr(self, "schedule_data", None), datetime.fromtimestamp(now, zone))
        override_until = (room.get("override") or {}).get("until")
        start_at = now
        if isinstance(override_until, (int, float)) and override_until > until:
            return events
        if isinstance(override_until, (int, float)) and now < override_until <= until:
            for event_at, profile in transitions:
                if event_at > override_until:
                    break
                value = self.profile_temperature(room, settings, profile)
                if value is not None:
                    active, active_profile = value, profile
            if active is not None:
                events.append({"at": override_until, "target": active, "profile": active_profile, "source": "ha"})
            start_at = override_until
        for event_at, profile in transitions:
            if event_at <= start_at:
                continue
            if event_at > until:
                break
            value = self.profile_temperature(room, settings, profile)
            if value is not None and value != active:
                events.append({"at": event_at, "target": value, "profile": profile, "source": "ha"})
                active = value
        return events[:20]

    def native_differences(self, room, program):
        """Describe which parts of the reported valve program differ."""
        topic = self.native_topic(room)
        if not topic or not program:
            return []
        reported = self.mqtt_payloads.get(topic, {})
        if not any(key in reported for key in program):
            return None
        labels = {"monday": "lundi", "tuesday": "mardi", "wednesday": "mercredi",
                  "thursday": "jeudi", "friday": "vendredi", "saturday": "samedi", "sunday": "dimanche"}
        differences = [labels[key.removeprefix("weekly_schedule_")]
                       for key, value in program.items() if not self.same_native_day(reported.get(key), value)]
        if str(reported.get("schedule_active_group")) != "1":
            differences.append("groupe actif")
        return differences

    def valve_battery(self, room, attributes):
        """Read a battery percentage from MQTT or the climate entity when exposed."""
        topic = room.get("running_state_topic") or self.discovered_topics.get(room["id"])
        reported = self.mqtt_payloads.get(topic, {}) if topic else {}
        raw = reported.get("battery", attributes.get("battery_level", attributes.get("battery")))
        try:
            value = float(raw)
            return round(value) if 0 <= value <= 100 else None
        except (TypeError, ValueError):
            return None

    @staticmethod
    def room_health(fault, native_status, native_error, battery):
        """Expose structured health alerts for the card instead of one opaque string."""
        alerts = []
        if fault:
            severity = "warning" if fault in ("État de chauffe inconnu", "Dernier contact trop ancien") else "error"
            alerts.append({"severity": severity, "message": fault})
        if native_error and native_error != fault:
            alerts.append({"severity": "warning", "message": native_error})
        if native_status == "unsupported":
            alerts.append({"severity": "warning", "message": "Topic MQTT ou modèle compatible introuvable"})
        if battery is not None and battery <= 20:
            alerts.append({"severity": "error" if battery <= 10 else "warning",
                           "message": f"Batterie faible : {battery} %"})
        return alerts

    async def start(self, _event=None):
        self.started = True
        self.reset = True
        await self.sync_mqtt_topics()
        await self.tick()

    async def sync_mqtt_topics(self):
        """Discover valve topics by device identity, with an optional manual override."""
        if not await mqtt.async_wait_for_mqtt_client(self.hass):
            _LOGGER.warning("MQTT indisponible : les états de chauffe Zigbee2MQTT ne sont pas lus")
            return
        if self.mqtt_bridge_unsub is None:
            self.mqtt_bridge_unsub = await async_subscribe(self.hass, "+/bridge/devices", self.mqtt_bridge_message)
        entity_registry = er.async_get(self.hass)
        device_registry = dr.async_get(self.hass)
        self.discovered_topics = {}
        for room in self.data["rooms"]:
            entry = entity_registry.async_get(room["entity"])
            device = device_registry.async_get(entry.device_id) if entry and entry.device_id else None
            topic = discover_topic(entry, device, self.mqtt_bridges)
            if topic:
                self.discovered_topics[room["id"]] = topic
        wanted = {room.get("running_state_topic") or self.discovered_topics.get(room["id"]) for room in self.data["rooms"]} - {None, ""}
        for topic in set(self.mqtt_unsubs) - wanted:
            self.mqtt_unsubs.pop(topic)()
            self.mqtt_states.pop(topic, None)
        missing = wanted - set(self.mqtt_unsubs)
        if not missing:
            return
        for topic in sorted(missing):
            try:
                self.mqtt_unsubs[topic] = await async_subscribe(self.hass, topic, self.mqtt_message)
            except Exception:
                _LOGGER.exception("Abonnement impossible au topic de vanne %s", topic)

    @callback
    def mqtt_bridge_message(self, message):
        try:
            payload = json.loads(message.payload)
            devices = bridge_devices(payload)
        except (TypeError, ValueError):
            return
        if devices is None:
            return
        self.bridge_models[message.topic] = {
            item.get("friendly_name"): (item.get("definition") or {}).get("model") or item.get("model_id")
            for item in payload if isinstance(item, dict) and isinstance(item.get("friendly_name"), str)
            and isinstance(item.get("definition") or {}, dict)
        }
        if self.mqtt_bridges.get(message.topic) == devices:
            return
        self.mqtt_bridges[message.topic] = devices
        if self.started:
            self.hass.async_create_task(self.refresh_mqtt_topics())

    async def refresh_mqtt_topics(self):
        await self.sync_mqtt_topics()
        await self.tick()

    @callback
    def mqtt_message(self, message):
        """Accept only a valid heating state from a configured valve topic."""
        try:
            payload = json.loads(message.payload)
            raw = payload.get("running_state") if isinstance(payload, dict) else None
        except (TypeError, ValueError):
            return
        if not isinstance(payload, dict):
            return
        self.mqtt_payloads[message.topic] = {**self.mqtt_payloads.get(message.topic, {}), **payload}
        if raw is not None:
            state = self.normalize_heat_state(raw)
            if state is None:
                self.mqtt_states.pop(message.topic, None)
            else:
                self.mqtt_states[message.topic] = (state, time.time())
        if self.started and not self.lock.locked():
            self.hass.async_create_task(self.tick())

    @staticmethod
    def normalize_heat_state(value):
        if not isinstance(value, str):
            return None
        value = value.lower()
        if value in ("heat", "heating"):
            return "heating"
        if value in ("idle", "off"):
            return "idle"
        return None

    def room_heat_state(self, room, attributes):
        topic = room.get("running_state_topic") or self.discovered_topics.get(room["id"])
        if topic and topic in self.mqtt_states:
            state, seen_at = self.mqtt_states[topic]
            if time.time() - seen_at <= 3600:
                return state, "zigbee2mqtt"
            self.mqtt_states.pop(topic, None)
        for key in ("hvac_action", "running_state"):
            state = self.normalize_heat_state(attributes.get(key))
            if state is not None:
                return state, "climate"
        return None, "indisponible"

    def native_topic(self, room):
        """Only send weekly programs to an identified SONOFF TRV-ZBT."""
        topic = room.get("running_state_topic") or self.discovered_topics.get(room["id"])
        if not topic:
            return None
        for bridge, models in self.bridge_models.items():
            prefix = bridge.removesuffix("/bridge/devices") + "/"
            if bridge.endswith("/bridge/devices") and topic.startswith(prefix) and models.get(topic[len(prefix):]) == "TRV-ZBT":
                return topic
        return None

    def native_ready(self, room, settings, now):
        if not settings.get("native_schedule_enabled") or self.schedule_data is None:
            return False
        topic = self.native_topic(room)
        if not topic:
            return False
        try:
            zone = ZoneInfo(getattr(getattr(self.hass, "config", None), "time_zone", "UTC"))
        except ZoneInfoNotFoundError:
            zone = timezone.utc
        # Learning is incorporated once per local day. Ordinary control ticks,
        # MQTT reports and temperature samples must not rewrite a weekly program.
        source = json.dumps((settings.get("active_schedule"), self.schedule_data,
                             room["temperatures"], settings.get("temperature_sets", {}),
                             settings.get("anticipation_enabled"),
                             settings.get("anticipation_window_days"),
                             datetime.fromtimestamp(now, zone).date().isoformat()),
                            sort_keys=True, default=str)
        if self.native_sources.get(room["id"]) != source:
            self.native_sources[room["id"]] = source
            self.native_programs.pop(room["id"], None)
            self.native_rejected.pop(room["id"], None)
        try:
            lead = None
            if settings.get("anticipation_enabled"):
                outdoor_state = self.snapshot(settings.get("outdoor_sensor", ""))
                try:
                    outdoor = (float(outdoor_state["state"]) if outdoor_state
                               and outdoor_state["attributes"].get("unit_of_measurement") == "°C" else None)
                except (TypeError, ValueError):
                    outdoor = None
                samples = self.learning.get(room["id"], [])
                estimates = {}

                def lead(previous, following):
                    key = (previous, following)
                    if key not in estimates:
                        estimates[key] = estimate_minutes(
                            samples, previous, following, now, settings["anticipation_window_days"], outdoor)[0]
                    return estimates[key]

            program = self.native_programs.get(room["id"])
            if program is None:
                program = compile_week(room, settings, self.schedule_data, lead)
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            self.native_errors[room["id"]] = "Planning vanne non synchronisable : " + str(exc)
            self.record_native_sync(room["id"], "error", self.native_errors[room["id"]], now)
            return False
        self.native_programs[room["id"]] = program
        signature = tuple(program.items())
        if self.native_confirmed.get(room["id"]) == {"topic": topic, "program": program}:
            self.native_errors.pop(room["id"], None)
            return True
        if self.native_rejected.get(room["id"]) == signature:
            return False
        reported = self.mqtt_payloads.get(topic, {})
        if all(self.same_native_day(reported.get(key), value) for key, value in program.items()) and str(reported.get("schedule_active_group")) == "1":
            self.native_attempts.pop(room["id"], None)
            self.native_errors.pop(room["id"], None)
            self.native_confirmed[room["id"]] = {"topic": topic, "program": program}
            self.record_native_sync(room["id"], "success", "Programme des sept jours confirmé par la vanne.", now)
            self.hass.async_create_task(self.persist())
            return True
        previous = self.native_attempts.get(room["id"])
        count = previous[2] if previous and previous[0] == signature else 0
        if count >= 7:
            self.native_errors[room["id"]] = "La vanne ne confirme pas les sept journées après quatre nouveaux essais ; pilotage par la carte conservé."
            self.native_rejected[room["id"]] = signature
            differences = self.native_differences(room, program)
            self.record_native_sync(room["id"], "error", self.native_errors[room["id"]], now, differences)
            return False
        delay = 3600 if count >= 3 else 90
        if count >= 3 and now - previous[1] < delay:
            self.native_errors[room["id"]] = "La vanne ne confirme pas les sept journées ; nouvel essai dans une heure, pilotage par la carte conservé."
            return False
        if room["id"] not in self.native_tasks and (previous is None or previous[0] != signature or now - previous[1] >= delay):
            self.native_errors.pop(room["id"], None)
            self.native_attempts[room["id"]] = (signature, now, count + 1)
            self.record_native_sync(room["id"], "attempt", f"Envoi du programme, tentative {count + 1}.", now,
                                    self.native_differences(room, program))
            self.native_tasks[room["id"]] = self.hass.async_create_task(self.publish_native_program(room, topic, program))
        return False

    @staticmethod
    def same_native_day(reported, expected):
        """Ignore repeated slots reported by valves with fixed-size schedules."""
        def parse(text):
            entries = []
            for part in text.split():
                stamp, value = part.split("/")
                entry = (stamp, float(value))
                if not entries or entries[-1] != entry:
                    entries.append(entry)
            return entries

        try:
            return isinstance(reported, str) and parse(reported) == parse(expected)
        except (ValueError, TypeError):
            return False

    async def publish_native_program(self, room, topic, program):
        sending = False
        try:
            async with self.native_limit:
                if (not self.started or not self.data["settings"].get("native_schedule_enabled")
                        or self.native_programs.get(room["id"]) != program
                        or not any(current["id"] == room["id"] and current["entity"] == room["entity"]
                                   for current in self.data["rooms"])):
                    return
                desired = {"schedule_group_to_edit": "1", **program, "schedule_active_group": "1"}
                sending = True
                await self.service("mqtt", "publish", {"topic": topic + "/set", "payload": json.dumps(desired), "qos": 1})
                await self.service("mqtt", "publish", {"topic": topic + "/get", "payload": json.dumps({key: "" for key in desired}), "qos": 1})
        except Exception as exc:
            self.native_errors[room["id"]] = "Synchronisation vanne impossible : " + str(exc)
            self.record_native_sync(room["id"], "error", self.native_errors[room["id"]])
            _LOGGER.warning("Synchronisation du planning impossible pour %s: %s", room["entity"], exc)
        finally:
            if sending:
                self.native_sent_at[room["id"]] = time.time()
            self.native_tasks.pop(room["id"], None)

    def queue_native_auto(self, room):
        if room["id"] in self.dial_pending:
            return
        if room["id"] not in self.tasks:
            task = self.hass.async_create_task(self.enable_native_auto(room))
            self.tasks[room["id"]] = task
            task.add_done_callback(lambda finished: self.tasks.pop(room["id"], None) if self.tasks.get(room["id"]) is finished else None)

    async def enable_native_auto(self, room):
        try:
            if not self.started or room["id"] in self.dial_pending or self.room_paused(room, time.time()):
                return
            await self.service("climate", "set_hvac_mode", {"entity_id": room["entity"], "hvac_mode": "auto"})
        except Exception as exc:
            self.native_errors[room["id"]] = "Mode Auto de la vanne impossible : " + str(exc)
            self.record_native_sync(room["id"], "error", self.native_errors[room["id"]])
            _LOGGER.warning("Mode Auto impossible pour %s: %s", room["entity"], exc)

    async def stop(self):
        async with self.lock:
            relay = self.data["settings"]["relay"]
            state = self.hass.states.get(relay) if relay else None
            self.update_usage(time.time(), state.state if state else "unknown")
            if relay:
                try:
                    await self.service("switch", "turn_off", {"entity_id": relay})
                except Exception:
                    _LOGGER.exception("Impossible de demander l’arrêt du relais avant déchargement")
                    return False
            await self.restore_openings(set())
            self.started = False
            for task in self.tasks.values():
                task.cancel()
            self.tasks.clear()
            for task in self.native_tasks.values():
                task.cancel()
            self.native_tasks.clear()
            external_tasks = getattr(self, "external_temperature_tasks", {})
            for task in external_tasks.values():
                task.cancel()
            external_tasks.clear()
            source_tasks = getattr(self, "temperature_source_tasks", {})
            for task in source_tasks.values():
                task.cancel()
            source_tasks.clear()
            for unsub in self.unsubs:
                unsub()
            self.unsubs.clear()
            for unsub in self.mqtt_unsubs.values():
                unsub()
            self.mqtt_unsubs.clear()
            self.mqtt_states.clear()
            if self.mqtt_bridge_unsub:
                self.mqtt_bridge_unsub()
                self.mqtt_bridge_unsub = None
            self.mqtt_bridges.clear()
            self.discovered_topics.clear()
            await self.persist()
            return True

    async def shutdown(self, _event):
        await self.stop()

    async def service(self, domain, action, data, return_response=False):
        async with asyncio.timeout(8):
            kwargs = {"blocking": True}
            if return_response:
                kwargs["return_response"] = True
            return await self.hass.services.async_call(domain, action, data, **kwargs)

    async def command(self, call):
        # Room administration and controls require an administrator.
        user = await self.hass.auth.async_get_user(call.context.user_id) if call.context.user_id else None
        if user is None or not user.is_admin:
            raise ServiceValidationError("Un compte administrateur est requis.")
        temperature_source_reset = None
        async with self.lock:
            if call.data.get("revision") != self.data["revision"]:
                raise ServiceValidationError("Les réglages ont changé ailleurs. Rechargez la carte.")
            operation = call.data.get("operation")
            if operation == "reset_heating_usage":
                now = time.time()
                relay = self.data["settings"]["relay"]
                state = self.hass.states.get(relay) if relay else None
                self.usage = {"days": {}, "reset_at": now}
                self.usage_last_at = now
                self.usage_last_state = state.state if state else "unknown"
                self.usage_persist_at = now
                await self.persist()
                self.status["usage"] = self.usage_summary()
                self.publish()
                return
            new_learning = deepcopy(self.learning)
            clear_profiles = set()
            next_native_confirmed = deepcopy(self.native_confirmed)
            next_sync_history = deepcopy(getattr(self, "native_sync_history", {}))
            try:
                command_now = time.time()
                new = change(self.data, operation, call.data.get("payload", {}), command_now)
                if operation == "resync_native":
                    room_id = call.data["payload"]["id"]
                    room = next(item for item in self.data["rooms"] if item["id"] == room_id)
                    if room.get("override") and room["override"]["until"] > command_now:
                        raise ValueError("La dérogation bloque la resynchronisation. Retour au planning nécessaire.")
                    next_native_confirmed.pop(room_id, None)
                if operation == "reset_learning":
                    room_id = call.data["payload"]["id"]
                    new_learning.pop(room_id, None)
                    clear_profiles.add(room_id)
                    next_native_confirmed.pop(room_id, None)
                if operation in ("resync_native", "reset_learning"):
                    room_id = call.data["payload"]["id"]
                    message = ("Resynchronisation manuelle demandée." if operation == "resync_native"
                               else "Apprentissage remis à zéro ; estimation par défaut rétablie.")
                    history = next_sync_history.setdefault(room_id, [])
                    if not history or history[-1].get("status") != "requested" or history[-1].get("message") != message:
                        history.append({"at": command_now, "status": "requested", "message": message})
                        next_sync_history[room_id] = history[-20:]
                if operation == "remove_room":
                    room_id = call.data["payload"]["id"]
                    next_native_confirmed.pop(room_id, None)
                    next_sync_history.pop(room_id, None)
                if operation == "remove_temperature_set":
                    set_id = call.data["payload"]["id"]
                    for schedule in self.data["settings"]["schedules"]:
                        entity = schedule["entity"]
                        try:
                            response = await self.service("schedule", "get_schedule", {"entity_id": entity}, return_response=True)
                            days = response[entity]
                            if not isinstance(days, dict):
                                raise ValueError("Réponse invalide")
                            for day in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"):
                                blocks = days.get(day, [])
                                if not isinstance(blocks, list):
                                    raise ValueError("Réponse invalide")
                                if any((block.get("data") or {}).get("profil") == set_id for block in blocks):
                                    raise ValueError("Ce jeu est utilisé dans un planning. Remplacez-le dans les plages avant de le supprimer.")
                        except (KeyError, TypeError, AttributeError) as exc:
                            raise ValueError("Impossible de vérifier les plannings. Réessayez plus tard.") from exc
                if operation in ("save_room", "remove_room"):
                    old_rooms = {r["id"]: r for r in self.data["rooms"]}
                    new_rooms = {r["id"]: r for r in new["rooms"]}
                    for room_id, old_room in old_rooms.items():
                        if (room_id not in new_rooms or new_rooms[room_id]["entity"] != old_room["entity"]
                                or new_rooms[room_id].get("external_temperature_sensor", "") != old_room.get("external_temperature_sensor", "")):
                            new_learning.pop(room_id, None)
                            clear_profiles.add(room_id)
                if operation == "save_room":
                    payload = call.data.get("payload", {})
                    requested = payload.get("entity")
                    old_entities = {r["entity"] for r in self.data["rooms"]}
                    if requested and requested not in old_entities and self.hass.states.get(requested) is None:
                        raise ValueError("Vanne introuvable : " + requested)
                    external_sensor = payload.get("external_temperature_sensor")
                    external_input = payload.get("external_temperature_input")
                    if external_sensor:
                        state = self.hass.states.get(external_sensor)
                        if state is None:
                            raise ValueError("Capteur de température externe introuvable : " + external_sensor)
                        if state.attributes.get("unit_of_measurement") != "°C":
                            raise ValueError("Le capteur de température externe doit être exprimé en °C.")
                    if external_input and self.hass.states.get(external_input) is None:
                        raise ValueError("Entrée External temperature introuvable : " + external_input)
                    room_id = payload.get("id")
                    old_room = next((room for room in self.data["rooms"] if room["id"] == room_id), None)
                    next_room = next((room for room in new["rooms"] if room["id"] == room_id), None)
                    if (old_room and next_room and old_room.get("external_temperature_sensor")
                            and not next_room.get("external_temperature_sensor")):
                        temperature_source_reset = next_room["id"]
                settings, previous = new["settings"], self.data["settings"]
                schedule_changed = settings["active_schedule"] != previous["active_schedule"]
                if schedule_changed:
                    for configured_room in new["rooms"]:
                        if configured_room["mode"] == "planning":
                            next_native_confirmed.pop(configured_room["id"], None)
                if settings["relay"] != previous["relay"]:
                    old = self.hass.states.get(previous["relay"]) if previous["relay"] else None
                    if settings["enabled"] or previous["enabled"] or (previous["relay"] and (old is None or old.state != "off")):
                        raise ValueError("Arrêtez le chauffage et vérifiez que l’ancien relais est OFF avant de le remplacer.")
                if settings["enabled"] and not previous["enabled"]:
                    relay = self.hass.states.get(settings["relay"])
                    if relay is None or relay.state not in ("on", "off"):
                        raise ValueError("Le relais doit être disponible pour autoriser le chauffage.")
                if "schedules" in call.data.get("payload", {}) and operation == "settings":
                    for schedule in settings["schedules"]:
                        if self.hass.states.get(schedule["entity"]) is None:
                            raise ValueError("Planning introuvable : " + schedule["entity"])
            except (ValueError, TypeError, KeyError) as exc:
                raise ServiceValidationError(str(exc)) from exc
            # Durable save precedes replacing the live model and sending orders.
            payload = self.storage_payload(configuration=new, learning=new_learning,
                                           native_confirmed=next_native_confirmed,
                                           sync_history=next_sync_history)
            for key in clear_profiles:
                payload["thermal_profiles"].pop(key, None)
            if operation in ("override", "resume"):
                await self.save_with_history(payload, call.data["payload"]["id"], operation, command_now)
            else:
                if operation == "remove_room":
                    payload["override_history"].pop(room_id, None)
                await self.store.async_save(payload)
                self.override_history = payload["override_history"]
            if operation in ("override", "resume"):
                room_id = call.data.get("payload", {}).get("id")
                previous_room = next((room for room in self.data["rooms"] if room["id"] == room_id), None)
                next_room = next((room for room in new["rooms"] if room["id"] == room_id), None)
                expected = (next_room or {}).get("override") if operation == "override" else (previous_room or {}).get("override")
                if expected:
                    recent = [(sent, at) for sent, at in self.sent_setpoints.get(room_id, []) if time.time() - at < 600]
                    recent.append((expected["temperature"], time.time()))
                    self.sent_setpoints[room_id] = recent
            self.learning = new_learning
            self.thermal_profiles = payload["thermal_profiles"]
            for key in clear_profiles:
                getattr(self, "thermal_windows", {}).pop(key, None)
                for old_room in self.data["rooms"]:
                    if old_room["id"] == key:
                        topic = old_room.get("running_state_topic") or self.discovered_topics.get(key)
                        getattr(self, "controllers", {}).pop(topic, None)
            self.data = new
            self.native_confirmed = next_native_confirmed
            self.native_sync_history = next_sync_history
            self.native_sync_dirty = False
            if schedule_changed:
                self.schedule_data = None
                self.schedule_data_at = 0
                for task in self.native_tasks.values():
                    task.cancel()
                self.native_tasks.clear()
                self.native_programs.clear()
                self.native_sources.clear()
            if operation != "reorder_rooms":
                self.command_errors.clear()
                self.native_attempts.clear()
                self.native_errors.clear()
                self.native_mismatches.clear()
                self.native_rejected.clear()
                getattr(self, "external_temperature_errors", {}).clear()
                self.retry_after.clear()
                for task in self.tasks.values():
                    task.cancel()
                self.tasks.clear()
                external_tasks = getattr(self, "external_temperature_tasks", {})
                for task in external_tasks.values():
                    task.cancel()
                external_tasks.clear()
                source_tasks = getattr(self, "temperature_source_tasks", {})
                for task in source_tasks.values():
                    task.cancel()
                source_tasks.clear()
            if operation == "retry" or settings["relay"] != previous["relay"]:
                self.reset = True
            if operation == "retry":
                self.native_attempts.clear()
                self.native_errors.clear()
            if operation in ("resync_native", "reset_learning"):
                room_id = call.data["payload"]["id"]
                room = next(item for item in self.data["rooms"] if item["id"] == room_id)
                topic = self.native_topic(room)
                self.native_programs.pop(room_id, None)
                self.native_sources.pop(room_id, None)
                self.native_rejected.pop(room_id, None)
                if topic and topic in self.mqtt_payloads:
                    for key in (*("weekly_schedule_" + day for day in
                                  ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")),
                                "schedule_active_group"):
                        self.mqtt_payloads[topic].pop(key, None)
            self.publish()
        if operation in ("save_room", "remove_room"):
            await self.sync_mqtt_topics()
        if temperature_source_reset:
            room = next((item for item in self.data["rooms"] if item["id"] == temperature_source_reset), None)
            if room:
                await self.publish_temperature_source(room, "local_temperature")
        await self.tick()

    def snapshot(self, entity):
        state = self.hass.states.get(entity) if entity else None
        return {"state": state.state, "attributes": dict(state.attributes)} if state else None

    def external_temperature(self, room):
        """Return the configured remote room temperature in the TRV-supported range."""
        entity = room.get("external_temperature_sensor", "")
        if not entity:
            return None, None
        state = self.snapshot(entity)
        if not state or state["state"] in ("unknown", "unavailable"):
            return None, "Capteur de température externe indisponible"
        if state["attributes"].get("unit_of_measurement") != "°C":
            return None, "Le capteur de température externe n’est pas en °C"
        try:
            value = round(float(state["state"]), 1)
        except (TypeError, ValueError):
            return None, "Mesure de température externe invalide"
        if not 0 <= value <= 99.9:
            return None, "Mesure externe hors limites de la vanne"
        return value, None

    def desired_target(self, room, schedule, now):
        settings = self.data["settings"]
        value, profile = target(room, settings, schedule, now)
        if not (settings["enabled"] and settings["anticipation_enabled"] and not settings["absent"]
                and room["mode"] == "planning"
                and not (room.get("override") and room["override"]["until"] > now)
                and value is not None):
            return value, profile
        try:
            return self.anticipated_target(room, settings, value, profile, now)
        except Exception:
            _LOGGER.warning("Anticipation indisponible pour %s ; profil courant conservé", room["entity"], exc_info=True)
            return value, profile

    def anticipated_target(self, room, settings, value, profile, now):
        next_time, next_target = None, None
        for event_time, next_profile in upcoming_blocks(self.schedule_data, dt_util.now()):
            candidate = room["temperatures"].get(next_profile)
            if candidate is None:
                custom = settings.get("temperature_sets", {}).get(next_profile)
                if custom:
                    candidate = custom.get("temperatures", {}).get(room["id"], room["temperatures"]["eco"])
            if candidate is not None and candidate != value:
                next_time, next_target = event_time, candidate
                break
        if next_time is None:
            return value, profile
        minutes = (next_time - now) / 60
        state = self.snapshot(room["entity"])
        external, _ = self.external_temperature(room)
        current = external if external is not None else (state["attributes"].get("current_temperature") if state else None)
        outdoor_state = self.snapshot(settings.get("outdoor_sensor", ""))
        try:
            outdoor = float(outdoor_state["state"]) if outdoor_state and outdoor_state["attributes"].get("unit_of_measurement") == "°C" else None
        except (TypeError, ValueError):
            outdoor = None
        samples = self.learning.get(room["id"], [])
        if next_target > value:
            lead, _ = estimate_minutes(samples, current, next_target, now, settings["anticipation_window_days"], outdoor)
            if minutes <= lead:
                return next_target, "anticipation chauffe"
        return value, profile

    def room_paused(self, room, now):
        if room.get("valve_off"):
            return True
        entity = room.get("pause_entity", "")
        if not entity:
            return False
        state = self.snapshot(entity)
        return bool(not state or state["state"] in ("unknown", "unavailable", "on"))

    @callback
    def publish(self):
        async_dispatcher_send(self.hass, SIGNAL)

    def queue_setpoint(self, room, temperature, now):
        key = room["id"]
        if key in self.dial_pending:
            return
        if key in self.tasks or now < self.retry_after.get(key, 0):
            return
        revision = self.data["revision"]
        task = self.hass.async_create_task(self.setpoint(room, temperature, revision))
        self.tasks[key] = task
        def done(finished):
            if self.tasks.get(key) is finished:
                self.tasks.pop(key, None)
        task.add_done_callback(done)

    def queue_pause(self, room):
        key = room["id"]
        if key in self.tasks:
            return
        task = self.hass.async_create_task(self.pause_valve(room))
        self.tasks[key] = task
        task.add_done_callback(lambda finished: self.tasks.pop(key, None) if self.tasks.get(key) is finished else None)

    def queue_external_temperature(self, room, value):
        key = room["id"]
        if key in self.external_temperature_tasks:
            return
        revision = self.data["revision"]
        task = self.hass.async_create_task(self.sync_external_temperature(room, value, revision))
        self.external_temperature_tasks[key] = task
        task.add_done_callback(
            lambda finished: self.external_temperature_tasks.pop(key, None)
            if self.external_temperature_tasks.get(key) is finished else None)

    async def sync_external_temperature(self, room, value, revision):
        """Write a room sensor value to the TRV External temperature number entity."""
        try:
            async with self.limit:
                if not self.started or self.data["revision"] != revision:
                    return
                current_room = next((item for item in self.data["rooms"] if item["id"] == room["id"]), None)
                if not current_room or current_room.get("external_temperature_input") != room.get("external_temperature_input"):
                    return
                current_value, error = self.external_temperature(current_room)
                if error or current_value != value:
                    return
                await self.service("number", "set_value", {
                    "entity_id": current_room["external_temperature_input"], "value": value,
                })
                self.external_temperature_errors.pop(room["id"], None)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.external_temperature_errors[room["id"]] = "Température externe non transmise : " + str(exc)
            _LOGGER.warning("Transmission de la température externe impossible pour %s: %s", room["entity"], exc)
        finally:
            self.publish()

    def temperature_source_fault(self, room, now, external_input_ready=True):
        """Ensure a configured external sensor is also selected by the physical valve."""
        if not (room.get("external_temperature_sensor") and room.get("external_temperature_input")):
            return None
        if not external_input_ready:
            return "Température externe en cours de transmission à la vanne"
        if not hasattr(self, "temperature_source_tasks"):
            self.temperature_source_tasks = {}
            self.temperature_source_attempts = {}
            self.temperature_source_errors = {}
        topic = room.get("running_state_topic") or self.discovered_topics.get(room["id"])
        if not topic:
            return "Source externe non activée : topic Zigbee2MQTT introuvable"
        reported = self.mqtt_payloads.get(topic, {}).get("temperature_sensor_select")
        if reported == "remote_temperature":
            self.temperature_source_attempts.pop(room["id"], None)
            self.temperature_source_errors.pop(room["id"], None)
            return None
        previous = self.temperature_source_attempts.get(room["id"])
        if (room["id"] not in self.temperature_source_tasks
                and (previous is None or previous[0] != "remote_temperature" or now - previous[1] >= 60)):
            self.queue_temperature_source(room, "remote_temperature", topic)
        return (self.temperature_source_errors.get(room["id"])
                or "Source externe en cours d’activation sur la vanne")

    def queue_temperature_source(self, room, source, topic=None):
        """Serialize and throttle a temperature-source change for one valve."""
        if not hasattr(self, "temperature_source_tasks"):
            self.temperature_source_tasks = {}
            self.temperature_source_attempts = {}
            self.temperature_source_errors = {}
        tasks = self.temperature_source_tasks
        if room["id"] in tasks:
            return
        self.temperature_source_attempts[room["id"]] = (source, time.time())
        task = self.hass.async_create_task(self.publish_temperature_source(room, source, topic))
        tasks[room["id"]] = task
        task.add_done_callback(
            lambda finished: tasks.pop(room["id"], None) if tasks.get(room["id"]) is finished else None)

    async def publish_temperature_source(self, room, source, topic=None):
        """Select the internal or external control sensor through Zigbee2MQTT."""
        try:
            async with self.limit:
                current = next((item for item in self.data["rooms"] if item["id"] == room["id"]), None)
                expected = ("remote_temperature" if current and current.get("external_temperature_sensor")
                            and current.get("external_temperature_input") else "local_temperature")
                if not self.started or current is None or source != expected:
                    return
                topic = topic or current.get("running_state_topic") or self.discovered_topics.get(current["id"])
                if not topic:
                    raise ValueError("topic Zigbee2MQTT introuvable")
                await self.service("mqtt", "publish", {
                    "topic": topic + "/set",
                    "payload": json.dumps({"temperature_sensor_select": source}),
                    "qos": 1,
                })
                await self.service("mqtt", "publish", {
                    "topic": topic + "/get",
                    "payload": json.dumps({"temperature_sensor_select": ""}),
                    "qos": 1,
                })
                self.temperature_source_errors.pop(room["id"], None)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            label = "externe" if source == "remote_temperature" else "interne"
            self.temperature_source_errors[room["id"]] = f"Activation de la source {label} impossible : {exc}"
            _LOGGER.warning("Sélection de la source de température impossible pour %s: %s", room["entity"], exc)
        finally:
            self.publish()

    async def pause_valve(self, room):
        try:
            async with self.limit:
                if not self.started or not self.room_paused(room, time.time()):
                    return
                state = self.snapshot(room["entity"])
                if state and state["state"] not in ("off", "unknown", "unavailable"):
                    await self.service("climate", "set_hvac_mode", {"entity_id": room["entity"], "hvac_mode": "off"})
                self.command_errors.pop(room["id"], None)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.command_errors[room["id"]] = "Pause impossible : " + str(exc)
            _LOGGER.warning("Mise en pause impossible pour %s: %s", room["entity"], exc)

    async def setpoint(self, room, value, revision):
        cancelled = False
        try:
            async with self.limit:
                if not self.started or self.data["revision"] != revision or not self.data["settings"]["enabled"] or self.room_paused(room, time.time()):
                    return
                if self.desired_target(room, self.snapshot(self.data["settings"]["active_schedule"]), time.time())[0] != value:
                    return
                current = self.snapshot(room["entity"])
                if not current or current["state"] in ("unknown", "unavailable"):
                    return
                if current["state"] != "heat":
                    await self.service("climate", "set_hvac_mode", {"entity_id": room["entity"], "hvac_mode": "heat"})
                if self.data["revision"] != revision or not self.data["settings"]["enabled"] or self.room_paused(room, time.time()):
                    return
                if self.desired_target(room, self.snapshot(self.data["settings"]["active_schedule"]), time.time())[0] != value:
                    return
                if current["attributes"].get("temperature") != value:
                    recent = [(sent, at) for sent, at in self.sent_setpoints.get(room["id"], []) if time.time() - at < 600]
                    recent.append((value, time.time()))
                    self.sent_setpoints[room["id"]] = recent
                    await self.service("climate", "set_temperature", {"entity_id": room["entity"], "temperature": value})
                self.command_errors.pop(room["id"], None)
        except asyncio.CancelledError:
            cancelled = True
            raise
        except Exception as exc:
            self.command_errors[room["id"]] = "Consigne non envoyée : " + str(exc)
            _LOGGER.warning("Envoi de consigne impossible pour %s: %s", room["entity"], exc)
        finally:
            # Also limits repeated requests while a battery device acknowledges slowly.
            if not cancelled:
                self.retry_after[room["id"]] = time.time() + 30

    async def tick(self, _now=None):
        try:
            await self.control_tick()
        except asyncio.CancelledError:
            raise
        except Exception:
            _LOGGER.exception("Erreur du contrôleur chauffage ; arrêt demandé")
            self.reset = True
            self.status["faults"] = ["Erreur interne ou stockage indisponible : arrêt chaudière demandé. Consulter les journaux HA."]
            relay = self.data["settings"]["relay"]
            if relay:
                try:
                    await self.service("switch", "turn_off", {"entity_id": relay})
                except Exception:
                    _LOGGER.exception("La demande d’arrêt de secours a échoué")
            self.publish()

    async def write_opening(self, topic, percent):
        await self.service("mqtt", "publish", {
            "topic": topic + "/set", "qos": 1, "retain": False,
            "payload": json.dumps({"heating_valve_position": percent})})

    async def restore_openings(self, keep):
        """Release only parameters previously changed by this coordinator."""
        for topic in set(getattr(self, "controllers", {})) - keep:
            self.controllers.pop(topic, None)
        for topic, maximum in list(getattr(self, "opening_limits", {}).items()):
            if topic in keep:
                continue
            now = time.time()
            if now - self.restore_sent.get(topic, -1000) < 60:
                continue
            # Only restore to an identified TRV, including after a bridge restart.
            if not self.native_topic({"id": "", "running_state_topic": topic}):
                continue
            self.restore_sent[topic] = now
            try:
                await self.write_opening(topic, maximum)
            except Exception:
                _LOGGER.exception("Restauration de l’ouverture impossible pour %s", topic)
                continue
            self.restore_sent.pop(topic, None)
            self.opening_sent.pop(topic, None)
            del self.opening_limits[topic]
            # Never mistake an old reduced opening for the original ceiling.
            self.mqtt_payloads.get(topic, {}).pop("heating_valve_position", None)
            await self.persist()

    @staticmethod
    def configured_opening(report, action):
        """Return the applicable TRV setting, never infer physical travel."""
        key = {"heating": "heating_valve_position", "idle": "idle_valve_position"}.get(action)
        value = report.get(key) if key else None
        return value if valid(value) and 0 <= value <= 100 else None

    async def regulate_opening(self, room, row, now, keep, relay="unknown"):
        topic = self.native_topic(room)
        if not topic:
            return "Standard · TRV-ZBT non identifiée"
        report = self.mqtt_payloads.get(topic, {})
        current = report.get("heating_valve_position")
        idle = report.get("idle_valve_position")
        direct = room.get("regulation") == "pid_direct"
        # Do not let restore_openings reapply a positive setting during a
        # pause, an OFF command or a telemetry fault while direct PID owns it.
        if direct and topic in self.opening_limits:
            keep.add(topic)
        if not valid(current) or not 0 <= current <= 100 or not valid(idle):
            return "Standard · positions Zigbee2MQTT manquantes ou invalides"
        if idle != 0:
            return "Standard · régler l’ouverture au repos à 0 % sur la vanne"
        if direct and (row.get("hvac_mode") == "off" or row["paused"] or row["fault"]):
            self.controllers.pop(topic, None)
            return "Régulation suspendue"
        if (row["fault"] or row["paused"] or not valid(row["target"])
                or not valid(row["current_temperature"]) or not -10 <= row["current_temperature"] <= 50):
            return "Régulation suspendue"
        keep.add(topic)
        row["heating_opening"] = current
        # At zero some TRVs stay idle even below target. Re-arm only their
        # heating setting. Idle position and boiler demand remain untouched.
        restart = (direct and row["hvac_action"] == "idle" and current == 0
                   and row.get("hvac_mode") in ("auto", "heat")
                   and not row["heat_inhibited"] and row["current_temperature"] < row["target"])
        if row["hvac_action"] != "heating" and not restart:
            self.controllers.pop(topic, None)
            return "Au repos · 0 %" if row["hvac_action"] == "idle" else "Régulation suspendue"
        maximum = room.get("pid_max_opening", 100)
        controller = self.controllers.get(topic)
        limit_changed = controller is not None and controller.maximum != maximum
        if controller is None or controller.direct != direct or limit_changed:
            controller = self.controllers[topic] = Controller(direct=direct, maximum=maximum)
        previous = controller.requested
        if row["heat_inhibited"]:
            controller = self.controllers[topic] = Controller(direct=direct, maximum=maximum, requested=0)
            goal = 0
        else:
            goal = controller.update(row["target"], row["current_temperature"], now,
                                     maximum,
                                     powered=relay == "on" and current > 0,
                                     profile=getattr(self, "thermal_profiles", {}).get(room["id"]),
                                     opening=current, outdoor=row.get("outdoor_temperature"))
        row["pid_goal"] = goal
        if direct:
            row["pid_prediction"] = round(controller.prediction, 2)
        if current <= maximum and controller.defer(current, goal, now):
            return f"Réglage {current} % · calcul {goal} % · stabilisation"
        if current == goal:
            if goal == 0:
                return "PID · 0 % confirmé · aucune demande chaudière"
            return f"En chauffe · réglage confirmé à {goal} %"
        if (limit_changed and current > maximum or goal == 0 and previous != 0
                or now - self.opening_sent.get(topic, -1000) >= 60):
            if topic not in self.opening_limits:
                # Only used to restore the original setting when PID releases the valve.
                self.opening_limits[topic] = current
                try:
                    await self.persist()
                except Exception:
                    del self.opening_limits[topic]
                    raise
            self.opening_sent[topic] = now
            await self.write_opening(topic, goal)
        if restart:
            return f"Reprise PID · objectif {goal} % · en attente de confirmation"
        return f"Objectif {goal} % · réglage lu {current} %"

    async def control_tick(self):
        if not self.started or self.lock.locked():
            return
        async with self.lock:
            now, s = time.time(), self.data["settings"]
            schedule = self.snapshot(s["active_schedule"])
            if s["enabled"] and (s["anticipation_enabled"] or s.get("native_schedule_enabled")) and s["active_schedule"]:
                if self.schedule_data is None or now - self.schedule_data_at >= 60:
                    try:
                        response = await self.service("schedule", "get_schedule", {"entity_id": s["active_schedule"]}, return_response=True)
                        self.schedule_data = response.get(s["active_schedule"]) if isinstance(response, dict) else None
                        self.schedule_data_at = now
                    except Exception:
                        _LOGGER.debug("Impossible de lire le planning pour l’anticipation", exc_info=True)
            heating, faults, rows, health_alerts = [], [], [], []
            learning_changed = False
            for room in self.data["rooms"]:
                state = self.snapshot(room["entity"])
                paused = self.room_paused(room, now)
                planning_room = {**room, "mode": "planning", "override": None}
                try:
                    planning_value, planning_profile = target(planning_room, s, schedule, now)
                except Exception:
                    _LOGGER.warning("Aperçu du planning indisponible pour %s", room["entity"], exc_info=True)
                    planning_value, planning_profile = None, "planning indisponible"
                next_at, next_profile, next_target = self.next_planning_transition(
                    room, s, planning_value, now)
                native_eligible = (s["enabled"] and s.get("native_schedule_enabled") and room["mode"] == "planning"
                                   and not s["absent"] and not paused
                                   and not (room.get("override") and room["override"]["until"] > now))
                native_synced = self.native_ready(room, s, now) if native_eligible else False
                native_next_at, native_next_target = self.native_next_transition(room["id"], now)
                value, profile = (None, "pause") if paused else self.desired_target(room, schedule, now)
                native_value = self.native_expected(room["id"], now)[0] if native_synced else None
                if (native_value is not None and room["mode"] == "planning" and not s["absent"] and not paused
                        and not (room.get("override") and room["override"]["until"] > now)
                        and planning_value is not None):
                    value = native_value
                    if value > planning_value:
                        profile = "anticipation chauffe"
                use_native = (native_synced and value is not None and room["mode"] == "planning" and not s["absent"] and not paused
                              and not (room.get("override") and room["override"]["until"] > now)
                              and native_value is not None and value == native_value)
                attrs = state["attributes"] if state else {}
                # A battery valve can report its Auto setpoint late. Replacing
                # Auto with Heat here caused unexpected manual mode overnight.
                self.native_mismatches.pop(room["id"], None)
                heat_state, heat_source = self.room_heat_state(room, attrs)
                external_temp, external_fault = self.external_temperature(room)
                current_temp = external_temp if external_temp is not None else attrs.get("current_temperature")
                # A stale or inconsistent TRV heating state must not keep the boiler on
                # when the measured room temperature is already well above its target.
                previous_target = self.overheated_rooms.get(room["id"])
                if previous_target is not None and (value != previous_target or not isinstance(current_temp, (int, float))
                                                    or current_temp <= value - .2):
                    self.overheated_rooms.pop(room["id"], None)
                if (heat_state == "heating" and isinstance(current_temp, (int, float))
                        and isinstance(value, (int, float)) and current_temp >= value + .5):
                    self.overheated_rooms[room["id"]] = value
                heat_inhibited = room["id"] in self.overheated_rooms
                external_input_ready = not bool(room.get("external_temperature_input"))
                if room.get("external_temperature_input") and external_fault is None:
                    external_input = self.snapshot(room["external_temperature_input"])
                    if not external_input or external_input["state"] in ("unknown", "unavailable"):
                        external_fault = "Entrée External temperature indisponible"
                    else:
                        try:
                            input_value = float(external_input["state"])
                        except (TypeError, ValueError):
                            input_value = None
                        if input_value is None or abs(input_value - external_temp) >= .05:
                            self.queue_external_temperature(room, external_temp)
                        else:
                            external_input_ready = True
                source_fault = self.temperature_source_fault(room, now, external_input_ready)
                if external_fault is None and source_fault:
                    external_fault = source_fault
                learned = self.learning.get(room["id"], [])
                outdoor_state = self.snapshot(s.get("outdoor_sensor", ""))
                try:
                    outdoor_temp = float(outdoor_state["state"]) if outdoor_state and outdoor_state["attributes"].get("unit_of_measurement") == "°C" else None
                except (TypeError, ValueError):
                    outdoor_temp = None
                warm_minutes, warm_count = estimate_minutes(learned, current_temp, room["temperatures"]["confort"], now, s["anticipation_window_days"], outdoor_temp)
                anticipating = profile == "anticipation chauffe"
                fault = external_fault or getattr(self, "external_temperature_errors", {}).get(room["id"])
                if fault is None and (not state or state["state"] in ("unknown", "unavailable")):
                    fault = "Vanne indisponible"
                elif fault is None and heat_state is None:
                    fault = "État de chauffe inconnu"
                elif fault is None and s["enabled"] and value is None and not paused:
                    fault = profile
                elif fault is None and value is not None and not supported_temperature(attrs, value):
                    fault = "Consigne hors limites de la vanne"
                if room["last_seen"]:
                    seen = self.snapshot(room["last_seen"])
                    stamp = dt_util.parse_datetime(seen["state"]) if seen else None
                    if stamp is None or not -60 <= now - stamp.timestamp() <= s["freshness_minutes"] * 60:
                        fault = "Dernier contact trop ancien"
                if (s["enabled"] and heat_state in ("heating", "idle") and fault is None
                        and isinstance(current_temp, (int, float))):
                    samples, changed = add_sample(learned, now, current_temp, heat_state == "heating",
                                                  s["anticipation_window_days"], outdoor_temp, value)
                    if changed or samples != learned:
                        self.learning[room["id"]] = samples
                        learning_changed = True
                if (use_native and state and state["state"] not in ("unknown", "unavailable")
                        and fault not in ("Consigne hors limites de la vanne", "Dernier contact trop ancien")):
                    if state["state"] != "auto":
                        self.queue_native_auto(room)
                elif value is not None and state and state["state"] not in ("unknown", "unavailable") and fault not in ("Consigne hors limites de la vanne", "Dernier contact trop ancien"):
                    if state["state"] != "heat" or attrs.get("temperature") != value or room["id"] in self.command_errors:
                        self.queue_setpoint(room, value, now)
                elif paused and state and state["state"] not in ("off", "unknown", "unavailable"):
                    self.queue_pause(room)
                fault = fault or self.command_errors.get(room["id"])
                native_status = ("active" if use_native and state and state["state"] == "auto"
                                 else "ready" if native_synced
                                 else "unsupported" if s.get("native_schedule_enabled") and not self.native_topic(room)
                                 else "error" if self.native_errors.get(room["id"])
                                 else "syncing" if native_eligible else "inactive")
                battery = self.valve_battery(room, attrs)
                health = self.room_health(fault, native_status, self.native_errors.get(room["id"]), battery)
                health_alerts.extend({"room_id": room["id"], "room_name": room["name"], **alert}
                                     for alert in health)
                timeline = self.room_timeline(room, s, value, profile, planning_value, planning_profile,
                                              now, native_eligible, paused)
                source_topic = room.get("running_state_topic") or self.discovered_topics.get(room["id"])
                temperature_source = self.mqtt_payloads.get(source_topic, {}).get("temperature_sensor_select") if source_topic else None
                if fault:
                    faults.append(room["name"] + " : " + fault)
                elif s["enabled"] and not paused and heat_state == "heating" and not heat_inhibited:
                    heating.append(room["id"])
                rows.append({"id": room["id"], "mqtt_auto_detected": bool(self.discovered_topics.get(room["id"])),
                             "current_temperature": current_temp,
                             "temperature": attrs.get("temperature"), "target": value, "profile": profile,
                             "planning_target": planning_value, "planning_profile": planning_profile,
                             "next_transition_at": next_at, "next_transition_profile": next_profile,
                             "next_transition_target": next_target,
                             "hvac_mode": state["state"] if state else None,
                             "hvac_action": heat_state, "heat_source": heat_source, "heat_inhibited": heat_inhibited,
                             "configured_opening": self.configured_opening(
                                 self.mqtt_payloads.get(source_topic, {}), heat_state)
                             if state and state["state"] not in ("unknown", "unavailable") else None,
                             "native_schedule": native_status,
                             "native_error": self.native_errors.get(room["id"]),
                             "native_program": deepcopy(self.native_programs.get(room["id"])),
                             "native_next_at": native_next_at, "native_next_target": native_next_target,
                             "native_differences": self.native_differences(room, self.native_programs.get(room["id"])),
                             "override_history": deepcopy(getattr(self, "override_history", {}).get(room["id"], [])),
                             "native_sync_history": deepcopy(getattr(self, "native_sync_history", {}).get(room["id"], [])),
                             "timeline": timeline, "health": health, "battery": battery,
                             "temperature_source": temperature_source,
                             "temperature_source_target": ("remote_temperature" if room.get("external_temperature_sensor")
                                                           and room.get("external_temperature_input") else "local_temperature"),
                             "fault": fault,
                             "anticipation_minutes": round(warm_minutes),
                             "learning_samples": warm_count,
                             "outdoor_temperature": outdoor_temp if valid(outdoor_temp) else None,
                             "anticipating": anticipating, "paused": paused})
            relay = self.snapshot(s["relay"])
            actual = relay["state"] if relay else "unknown"
            keep = set()
            for room, row in zip(self.data["rooms"], rows):
                key = room["id"]
                temp = row["current_temperature"]
                if (room.get("regulation") == "pid_direct" and s["enabled"]
                        and not row["paused"] and not row["fault"] and valid(temp)
                        and -10 <= temp <= 50 and self.native_topic(room)
                        and self.mqtt_payloads.get(self.native_topic(room), {}).get("idle_valve_position") == 0):
                    profile = self.thermal_profiles.setdefault(key, {})
                    window = self.thermal_windows.setdefault(key, ThermalWindow())
                    learning_changed |= window.observe(profile, now, temp, row["configured_opening"],
                                                       actual, row["outdoor_temperature"])
                    row["pid_samples"] = sum(pair[0] for pair in profile.values())
                    row["pid_relay"] = actual
                else:
                    getattr(self, "thermal_windows", {}).pop(key, None)
                if room.get("regulation") in ("pid", "pid_direct") and s["enabled"]:
                    try:
                        row["regulation_status"] = await self.regulate_opening(room, row, now, keep, actual)
                    except Exception:
                        _LOGGER.exception("Échec du réglage proportionnel pour %s", room["entity"])
                        row["regulation_status"] = "Échec de la commande d’ouverture"
                    # The TRV may still report heating with its opening set to zero.
                    if (row["id"] in heating and (row.get("pid_goal") == 0
                            or row["configured_opening"] == 0)):
                        heating.remove(row["id"])
                        row["heat_inhibited"] = True
            usage_elapsed, usage_transition = self.update_usage(now, actual)
            memory, send = decide(s, len(rows), heating, faults, actual, self.memory, now, self.reset)
            self.reset = False
            changed = memory != self.memory
            self.memory = memory
            if (changed or learning_changed or usage_transition or getattr(self, "native_sync_dirty", False)
                    or (usage_elapsed and now - getattr(self, "usage_persist_at", 0) >= 60)):
                await self.persist()
                self.usage_persist_at = now
            if send and s["relay"]:
                try:
                    await self.service("switch", "turn_" + memory["desired"], {"entity_id": s["relay"]})
                except Exception as exc:
                    faults.append("Commande relais impossible : " + str(exc))
            if actual != memory["desired"] and memory["attempts"] >= 3 and now - memory["last_attempt"] >= 15:
                faults.append("Relais non confirmé après trois tentatives. Vérifier puis cliquer Réessayer.")
            await self.restore_openings(keep)
            old_targets = {r["id"]: r.get("target") for r in self.status.get("rooms", [])}
            for row in rows:
                old_target = old_targets.get(row["id"])
                if old_target is not None and old_target != row["target"]:
                    self.previous_targets[row["id"]] = (old_target, now)
            self.status = {"rooms": rows, "faults": faults, "health": health_alerts, "relay": actual,
                           "requested": memory["desired"], "heating_count": len(heating),
                           "revision": self.data["revision"], "usage": self.usage_summary()}
            notice = "\n".join(faults)
            if notice != self.last_notice:
                self.last_notice = notice
                try:
                    await self.service("persistent_notification", "create" if notice else "dismiss",
                                       {"notification_id": DOMAIN, **({"title": "Ma maison : chauffage", "message": notice} if notice else {})})
                except Exception:
                    _LOGGER.debug("Notification indisponible", exc_info=True)
            self.publish()
