"""A physical valve change updates an active temporary setpoint."""
import importlib.util
import asyncio
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch


def stub(name, **members):
    module = ModuleType(name)
    module.__dict__.update(members)
    sys.modules[name] = module


stub("homeassistant")
stub("homeassistant.components")
stub("homeassistant.components.mqtt", async_wait_for_mqtt_client=AsyncMock(return_value=True))
stub("homeassistant.components.mqtt.client", async_subscribe=AsyncMock())
stub("homeassistant.const", EVENT_HOMEASSISTANT_STARTED="start", EVENT_HOMEASSISTANT_STOP="stop", EVENT_STATE_CHANGED="state_changed")
stub("homeassistant.core", callback=lambda fn: fn)
stub("homeassistant.exceptions", ServiceValidationError=ValueError)
stub("homeassistant.helpers")
stub("homeassistant.helpers.device_registry", async_get=lambda *_: None)
stub("homeassistant.helpers.entity_registry", async_get=lambda *_: None)
stub("homeassistant.helpers.dispatcher", async_dispatcher_send=lambda *_: None)
stub("homeassistant.helpers.event", async_track_time_interval=lambda *_: None)
stub("homeassistant.helpers.storage", Store=object)
stub("homeassistant.util")
stub("homeassistant.util.dt", now=lambda: None)

package = "valve_runtime_test_package"
component = Path(__file__).resolve().parents[1] / "custom_components/ma_maison_chauffage"
stub(package + ".learning", add_sample=lambda *_: None, estimate_minutes=lambda *_: None, upcoming_blocks=lambda *_: [])
spec = importlib.util.spec_from_file_location(package, component / "__init__.py", submodule_search_locations=[str(component)])
runtime_module = importlib.util.module_from_spec(spec)
sys.modules[package] = runtime_module
spec.loader.exec_module(runtime_module)


class ImmediateLock:
    def locked(self):
        return False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False


def complete(coroutine):
    try:
        coroutine.send(None)
    except StopIteration:
        return
    raise AssertionError("The test coroutine unexpectedly paused")


class ValveOverrideRuntimeTests(unittest.TestCase):
    def test_pid_opening_limits_and_derivative(self):
        pid = runtime_module.Controller()
        self.assertEqual(pid.update(21, 17, 1000, 85), 85)
        self.assertEqual(pid.update(21, 17, 1060, 85), 85)
        self.assertEqual(pid.integral, 0)
        self.assertEqual(pid.update(21, 20, 1070, 85), 85)
        self.assertLess(pid.update(21, 20, 1120, 85), 60)
        self.assertEqual(pid.update(19, 20, 1121, 85), 0)
        self.assertEqual(pid.update(21, 19, 1122, 10), 10)

    def test_pid_per_room(self):
        data = runtime_module.change(self.runtime.data, "save_room",
                                     {"id": self.room_id, "regulation": "pid_direct"}, 1000)
        self.assertEqual(data["rooms"][0]["regulation"], "pid_direct")
        with self.assertRaises(ValueError):
            runtime_module.change(data, "save_room", {"id": self.room_id, "regulation": "other"}, 1000)

    def test_legacy_pid_migration(self):
        r = self.runtime
        for mode, expected in (("pid", "pid_direct"), ("pid_direct", "pid_direct"),
                               ("standard", "standard")):
            saved = r.storage_payload()
            room = saved["configuration"]["rooms"][0]
            room.update(regulation=mode, valve_off=True, pid_max_opening=57,
                        pause_entity="binary_sensor.window")
            expected_room = dict(room, regulation=expected)
            r.store.async_load = AsyncMock(return_value=saved)
            complete(r.load())
            self.assertEqual(r.data["rooms"][0], expected_room)
        with self.assertRaises(ValueError):
            runtime_module.change(r.data, "save_room", {"id": self.room_id, "regulation": "pid"}, 1000)

    def test_room_opening_limit_validation(self):
        def save(data, **values):
            return runtime_module.change(data, "save_room", {"id": self.room_id, **values}, 1000)
        data = save(self.runtime.data)
        self.assertEqual(data["rooms"][0]["pid_max_opening"], 100)
        for value in (0, 101, 2.5, True, "50", None):
            with self.assertRaises(ValueError):
                save(data, pid_max_opening=value)
        data = save(data, pid_max_opening=1)
        self.assertEqual(save(data, regulation="standard")["rooms"][0]["pid_max_opening"], 1)

    def test_pid_limit_independent_of_report_and_restore_value(self):
        r = self.runtime
        topic = "zigbee2mqtt/test"
        r.discovered_topics[self.room_id] = topic
        r.bridge_models = {"zigbee2mqtt/bridge/devices": {"test": "TRV-ZBT"}}
        row = dict(fault=False, paused=False, target=21, current_temperature=16,
                   heat_inhibited=False, hvac_action="heating")
        room = dict(id=self.room_id, regulation="pid_direct")
        report = {"heating_valve_position": 20, "idle_valve_position": 0}
        r.mqtt_payloads[topic] = report
        r.opening_limits, r.controllers, r.opening_sent = {}, {}, {}
        r.write_opening = AsyncMock()
        def check(now, expected):
            r.write_opening.reset_mock()
            complete(r.regulate_opening(room, row, now, set()))
            r.write_opening.assert_awaited_once_with(topic, expected)
            self.assertEqual(r.opening_limits[topic], 20)
        check(1000, 100)
        report["heating_valve_position"] = 100
        room["pid_max_opening"] = 98
        check(1001, 98)
        r.controllers.clear()
        report["heating_valve_position"] = 0
        check(1100, 98)
        row["heat_inhibited"] = True
        report["heating_valve_position"] = 98
        check(1101, 0)
        row["heat_inhibited"] = False

    def test_direct_idle_zero_recovery(self):
        r = self.runtime
        topic = "zigbee2mqtt/test"
        r.discovered_topics[self.room_id] = topic
        r.bridge_models = {"zigbee2mqtt/bridge/devices": {"test": "TRV-ZBT"}}
        report = {"heating_valve_position": 0, "idle_valve_position": 0}
        r.mqtt_payloads[topic] = report
        r.opening_limits, r.controllers, r.opening_sent = {topic: 100}, {}, {}
        r.write_opening = AsyncMock()
        room = dict(id=self.room_id, regulation="pid_direct", pid_max_opening=63)
        row = dict(fault=False, paused=False, target=21, current_temperature=17.9,
                   heat_inhibited=False, hvac_action="idle", hvac_mode="auto")
        for blocked in (dict(paused=True), dict(hvac_mode="off"), dict(fault=True),
                        dict(heat_inhibited=True), dict(current_temperature=21),
                        dict(hvac_action=None)):
            keep = set()
            complete(r.regulate_opening(room, {**row, **blocked}, 1000, keep))
            r.write_opening.assert_not_awaited()
            self.assertIn(topic, keep)
        complete(r.regulate_opening(room, row, 1000, set()))
        r.write_opening.assert_awaited_once_with(topic, 63)
        complete(r.regulate_opening(room, row, 1010, set()))
        self.assertEqual(r.write_opening.await_count, 1)
        report["heating_valve_position"] = 63
        complete(r.regulate_opening(room, row, 1080, set()))
        self.assertEqual(r.write_opening.await_count, 1)

    def test_direct_pid(self):
        pid = runtime_module.Controller()
        self.assertEqual(pid.update(20, 16, 1000, 100), 100)
        self.assertEqual(pid.update(20, 20, 1010, 100), 0)
        self.assertEqual(pid.integral, 0)
        self.assertEqual(pid.update(19, 19.1, 1011, 100), 0)
        self.assertEqual(pid.update(20, 19.2, 1012, 100), 36)

    def test_small_steps_and_direction_change(self):
        pid = runtime_module.Controller()
        self.assertEqual(pid.update(20, 19.9, 1000, 100), 5)
        self.assertTrue(pid.defer(37, 36, 1000))
        self.assertTrue(pid.defer(37, 35, 1179))
        self.assertFalse(pid.defer(37, 36, 1180))
        self.assertTrue(pid.defer(37, 38, 1181))
        self.assertFalse(pid.defer(37, 0, 1182))
        self.assertFalse(pid.defer(0, 1, 1183))
        self.assertFalse(pid.defer(38, 35, 1184))
        self.assertEqual(pid.update(20, 20, 1010, 100), 0)

    def test_relay_and_integral(self):
        pid = runtime_module.Controller()
        for t in range(0, 601, 60):
            self.assertEqual(pid.update(20, 19, t, 100, powered=False), 45)
        self.assertEqual(pid.update(20, 19, 660, 100, powered=True), 45)
        self.assertEqual(pid.update(20, 19, 720, 100, powered=True), 46)
        pid.update(20, 19, 735, 100, powered=False)
        self.assertEqual(pid.update(20, 19, 780, 100, powered=True), 46)

    def test_learn_heat_coast_cooling_and_gap(self):
        w = runtime_module.ThermalWindow()
        profile = {}
        for i in range(16):
            w.observe(profile, i * 60, 18 + .04 * i, 50, "on", 2)
        count, rate = profile["heat_mid"]
        self.assertEqual(count, 3)
        self.assertAlmostEqual(rate, .04)
        for i in range(21):
            w.observe(profile, 960 + 60 * i, 19 - abs(i - 10) * .02, 0, "off", 2)
        self.assertAlmostEqual(profile["coast"][1], .2)
        self.assertAlmostEqual(profile["cool_cold"][1], .02)
        self.assertFalse(w.observe(profile, 4000, 16, 0, "off", 2))
        self.assertEqual(profile["cool_cold"][0], 1)
        self.assertFalse(w.observe(profile, 4060, 16, 50, "unknown", 2))
        self.assertEqual(w.phase, "")

    def test_prediction_learns_per_room(self):
        def simulate(profile, outdoor=2):
            c = runtime_module.Controller()
            c.update(20, 19.4, 0, 100, powered=True)
            return c.update(20, 19.6, 60, 100, profile=profile, powered=True,
                            opening=50, outdoor=outdoor)
        cold_start = simulate({})
        self.assertEqual(simulate({"coast": [2, .4]}), cold_start)
        self.assertGreater(cold_start, 0)
        self.assertEqual(simulate({"coast": [3, .4]}), 0)
        self.assertLess(simulate({"heat_mid": [3, .09]}), cold_start)
        self.assertGreater(simulate({"cool_cold": [3, .02]}), cold_start)
        self.assertEqual(simulate({"cool_cold": [3, .02]}, 15), cold_start)

    def test_pid_real_tick_and_release(self):
        r = self.runtime
        room = r.data["rooms"][0]
        topic = "zigbee2mqtt/test"
        r.discovered_topics[self.room_id] = topic
        r.bridge_models = {"zigbee2mqtt/bridge/devices": {"test": "TRV-ZBT"}}
        report = {"heating_valve_position": 90, "idle_valve_position": 0}
        r.mqtt_payloads[topic] = report
        r.opening_limits, r.controllers, r.opening_sent, r.restore_sent = {}, {}, {}, {}
        r.service = AsyncMock()
        r.last_notice = ""
        attrs = {"temperature": 20, "current_temperature": 19, "hvac_action": "heating"}
        r.snapshot = lambda entity: {
            "climate.chambre": {"state": "heat", "attributes": attrs},
            "switch.boiler": {"state": "off", "attributes": {}}}.get(entity)

        def tick(now):
            with patch.object(runtime_module.time, "time", return_value=now), patch.object(
                    runtime_module, "estimate_minutes", return_value=(30, 0)), patch.object(
                    runtime_module, "add_sample", return_value=([], False)):
                complete(r.control_tick())
            return [call.args[2] for call in r.service.await_args_list if call.args[0] == "mqtt"]

        self.assertEqual(tick(1100), [])
        room["regulation"] = "pid_direct"
        report["idle_valve_position"] = 10
        self.assertEqual(tick(1101), [])
        report["idle_valve_position"] = 0
        r.bridge_models["zigbee2mqtt/bridge/devices"]["test"] = "other"
        self.assertEqual(tick(1102), [])
        r.bridge_models["zigbee2mqtt/bridge/devices"]["test"] = "TRV-ZBT"
        commands = tick(1103)
        self.assertEqual(len(commands), 1)
        self.assertEqual(commands[0]["topic"], topic + "/set")
        self.assertEqual(runtime_module.json.loads(commands[0]["payload"]), {"heating_valve_position": 45})
        self.assertEqual(r.store.async_save.await_args.args[0]["opening_limits"], {topic: 90})
        self.assertEqual(len(tick(1104)), 1)
        report["heating_valve_position"] = 45
        attrs["hvac_action"] = "idle"
        self.assertEqual(len(tick(1170)), 1)
        self.assertEqual(r.status["heating_count"], 0)
        room["regulation"] = "standard"
        commands = tick(1171)
        self.assertEqual(runtime_module.json.loads(commands[-1]["payload"]), {"heating_valve_position": 90})
        self.assertFalse(r.opening_limits)

        r.data = runtime_module.change(r.data, "save_room",
                                        {"id": self.room_id, "regulation": "pid_direct"}, 1172)
        room = r.data["rooms"][0]
        attrs.update(hvac_action="heating", current_temperature=16)
        report["heating_valve_position"] = 75
        def last(now):
            return runtime_module.json.loads(tick(now)[-1]["payload"])["heating_valve_position"]

        self.assertEqual(last(1173), 100)
        report["heating_valve_position"] = 100
        attrs["current_temperature"] = 20.6
        self.assertEqual(last(1175), 0)
        self.assertEqual(r.status["heating_count"], 0)
        report["heating_valve_position"] = 0
        self.assertEqual(last(1180), 0)
        self.assertEqual(r.opening_limits, {topic: 75})
        attrs["current_temperature"] = 19.2
        self.assertGreater(last(1240), 0)
        self.assertEqual(r.status["heating_count"], 0)
        report["heating_valve_position"] = last(1241)
        tick(1242)
        self.assertEqual(r.status["heating_count"], 1)
        room["regulation"] = "standard"
        self.assertEqual(last(1243), 75)

        # A persistent 1-point correction passes after three minutes.
        room["regulation"] = "pid_direct"
        report["heating_valve_position"] = 37
        attrs["current_temperature"] = 19.2
        before = len(tick(1305))
        self.assertEqual(r.status["rooms"][0]["pid_goal"], 36)
        self.assertFalse(r.opening_limits)
        self.assertEqual(len(tick(1425)), before)
        self.assertEqual(last(1485), 36)
        report["heating_valve_position"] = 36
        attrs["current_temperature"] = 20
        self.assertEqual(len(tick(1486)), before + 2)
        self.assertEqual(last(1487), 0)
        self.assertEqual(r.status["heating_count"], 0)
        report["heating_valve_position"] = 0
        r.controllers.clear()
        self.assertEqual(last(1490), 0)
        self.assertEqual(r.opening_limits, {topic: 37})
        r.data["settings"]["enabled"] = False
        self.assertEqual(last(1491), 37)

        # A TRV reporting idle at zero must be able to restart from a cold boot.
        r.data["settings"]["enabled"] = True
        attrs.update(hvac_action="idle", current_temperature=18)
        report["heating_valve_position"] = 0
        self.assertEqual(last(1600), 90)
        self.assertEqual(r.status["heating_count"], 0)
        report["heating_valve_position"] = 90
        tick(1601)
        self.assertEqual(r.status["heating_count"], 0)
        attrs["hvac_action"] = "heating"
        tick(1602)
        self.assertEqual(r.status["heating_count"], 1)

    def setUp(self):
        data = runtime_module.initial_data()
        data["settings"].update(enabled=True, relay="switch.boiler")
        data = runtime_module.change(data, "save_room", {
            "name": "Chambre", "entity": "climate.chambre", "mode": "planning",
            "temperatures": {"confort": 20, "eco": 17, "nuit": 17, "absent": 14},
        }, 1000)
        self.room_id = data["rooms"][0]["id"]
        self.runtime = runtime_module.HeatingRuntime.__new__(runtime_module.HeatingRuntime)
        self.runtime.data = runtime_module.change(data, "override", {
            "id": self.room_id, "temperature": 20, "hours": 3,
        }, 1000)
        self.runtime.lock = ImmediateLock()
        self.runtime.started = True
        self.runtime.dial_pending = {}
        self.runtime.previous_targets = {}
        self.runtime.status = {"rooms": [{"id": self.room_id, "target": 20}]}
        self.runtime.sent_setpoints = {self.room_id: [(20, 1000)]}
        self.runtime.tasks = {}
        self.runtime.retry_after = {}
        self.runtime.command_errors = {}
        self.runtime.reset = False
        self.runtime.memory = {}
        self.runtime.learning = {}
        self.runtime.thermal_profiles = {}
        self.runtime.thermal_windows = {}
        self.runtime.overheated_rooms = {}
        self.runtime.mqtt_states = {}
        self.runtime.mqtt_payloads = {}
        self.runtime.bridge_models = {}
        self.runtime.native_attempts = {}
        self.runtime.native_programs = {}
        self.runtime.native_errors = {}
        self.runtime.native_mismatches = {}
        self.runtime.native_rejected = {}
        self.runtime.native_tasks = {}
        self.runtime.native_sent_at = {}
        self.runtime.native_sources = {}
        self.runtime.native_confirmed = {}
        self.runtime.native_sync_history = {}
        self.runtime.native_sync_dirty = False
        self.runtime.native_limit = asyncio.Semaphore(1)
        self.runtime.usage = {"days": {}, "reset_at": None}
        self.runtime.mqtt_unsubs = {}
        self.runtime.mqtt_bridge_unsub = None
        self.runtime.mqtt_bridges = {}
        self.runtime.discovered_topics = {}
        self.runtime.store = SimpleNamespace(async_save=AsyncMock())
        self.runtime.publish = Mock()
        self.runtime.tick = AsyncMock()
        sleeper = patch.object(runtime_module.asyncio, "sleep", new_callable=AsyncMock)
        sleeper.start()
        self.addCleanup(sleeper.stop)
        self.created = []
        self.runtime.hass = SimpleNamespace(async_create_task=self._create_task)

    def _create_task(self, coroutine):
        self.created.append(coroutine)
        return coroutine

    def tearDown(self):
        for coroutine in self.created:
            coroutine.close()

    def test_heating_usage_summary_is_monthly(self):
        self.runtime.usage = {"days": {"2026-10-31": 60, "2026-11-01": 120, "2026-11-02": 30}, "reset_at": None}
        self.assertEqual(self.runtime.usage_summary(), {"months": {"2026-10": 60, "2026-11": 150}, "reset_at": None})

    def test_window_open_sends_valve_off_without_waiting_for_tick(self):
        room = self.runtime.data["rooms"][0]
        room["pause_entity"] = "binary_sensor.window"
        pending = Mock()
        self.runtime.tasks[room["id"]] = pending
        self.runtime.pause_valve = AsyncMock()
        event = SimpleNamespace(data={
            "entity_id": "binary_sensor.window",
            "old_state": SimpleNamespace(state="off", attributes={}),
            "new_state": SimpleNamespace(state="on", attributes={}),
        })
        self.runtime.state_changed(event)
        self.assertEqual(len(self.created), 2)
        pending.cancel.assert_called_once_with()
        self.assertNotIn(room["id"], self.runtime.tasks)
        complete(self.created[0])
        self.runtime.pause_valve.assert_awaited_once_with(room)
        complete(self.created[1])

    def test_opening_display_follows_reported_action(self):
        opening = self.runtime.configured_opening
        report = {"heating_valve_position": 75, "idle_valve_position": 0}
        self.assertEqual(opening(report, "heating"), 75)
        self.assertEqual(opening(report, "idle"), 0)
        self.assertIsNone(opening(report, None))
        self.assertIsNone(opening({}, "idle"))
        for value in (-1, 101, "75", True, None):
            self.assertIsNone(opening({"heating_valve_position": value}, "heating"))

    def test_card_off_persists_and_resume_respects_window(self):
        r = self.runtime
        payload = {"id": self.room_id}
        data = runtime_module.change(r.data, "valve_off", payload, 1100)
        room = data["rooms"][0]
        self.assertIsNone(room["override"])
        self.assertTrue(r.room_paused(room, 20000))
        r.limit = asyncio.Semaphore(4)
        r.service = AsyncMock()
        r.snapshot = lambda entity: {"state": "auto" if entity == room["entity"] else "on", "attributes": {}}
        complete(r.pause_valve(room))
        complete(r.enable_native_auto(room))
        r.service.assert_awaited_once_with("climate", "set_hvac_mode", {"entity_id": room["entity"], "hvac_mode": "off"})
        with self.assertRaises(ValueError):
            runtime_module.change(data, "override", dict(payload, temperature=20, hours=3), 1101)
        resumed = runtime_module.change(data, "resume", dict(payload, mode="planning"), 1102)["rooms"][0]
        self.assertFalse(r.room_paused(resumed, 1103))
        resumed["pause_entity"] = "binary_sensor.window"
        self.assertTrue(r.room_paused(resumed, 1103))

    def test_window_pause_closes_valve_in_native_auto_mode(self):
        room = self.runtime.data["rooms"][0]
        room["pause_entity"] = "binary_sensor.window"
        self.runtime.limit = asyncio.Semaphore(4)
        self.runtime.service = AsyncMock()
        self.runtime.snapshot = lambda entity: {
            "binary_sensor.window": {"state": "on", "attributes": {}},
            "climate.chambre": {"state": "auto", "attributes": {"temperature": 20}},
        }.get(entity)
        complete(self.runtime.pause_valve(room))
        self.runtime.service.assert_awaited_once_with(
            "climate", "set_hvac_mode", {"entity_id": "climate.chambre", "hvac_mode": "off"})

    def test_native_auto_is_not_restored_while_window_is_open(self):
        room = self.runtime.data["rooms"][0]
        room["pause_entity"] = "binary_sensor.window"
        self.runtime.service = AsyncMock()
        self.runtime.snapshot = lambda entity: (
            {"state": "on", "attributes": {}} if entity == "binary_sensor.window" else None)
        complete(self.runtime.enable_native_auto(room))
        self.runtime.service.assert_not_awaited()

    def test_new_valve_setpoint_resets_temporary_duration_and_refreshes_card(self):
        old = SimpleNamespace(state="heat", attributes={"temperature": 20})
        new = SimpleNamespace(state="heat", attributes={"temperature": 22})
        event = SimpleNamespace(data={"entity_id": "climate.chambre", "old_state": old, "new_state": new})
        with patch.object(runtime_module.time, "time", return_value=1100):
            self.runtime.snapshot = lambda entity: {"state": new.state, "attributes": new.attributes}
            self.runtime.state_changed(event)
            for coroutine in self.created:
                complete(coroutine)
        self.assertEqual(self.runtime.data["rooms"][0]["override"], {"temperature": 22.0, "until": 11900})
        self.runtime.store.async_save.assert_awaited_once()
        self.runtime.publish.assert_called_once()
        self.runtime.tick.assert_awaited_once()

    def test_valve_setpoint_starts_override_when_none_is_active(self):
        self.runtime.data["rooms"][0]["override"] = None
        self.runtime.sent_setpoints[self.room_id] = [(10, 1000)]
        old = SimpleNamespace(state="heat", attributes={"temperature": 10})
        new = SimpleNamespace(state="heat", attributes={"temperature": 11.5})
        event = SimpleNamespace(data={"entity_id": "climate.chambre", "old_state": old, "new_state": new})
        with patch.object(runtime_module.time, "time", return_value=1100):
            self.runtime.snapshot = lambda entity: {"state": new.state, "attributes": new.attributes}
            self.runtime.state_changed(event)
            for coroutine in self.created:
                complete(coroutine)
        self.assertEqual(self.runtime.data["rooms"][0]["override"], {"temperature": 11.5, "until": 11900})
        self.runtime.publish.assert_called_once()
        self.runtime.tick.assert_awaited_once()

    def test_own_setpoint_acknowledgment_keeps_previous_override(self):
        old = SimpleNamespace(state="heat", attributes={"temperature": 19})
        new = SimpleNamespace(state="heat", attributes={"temperature": 20})
        event = SimpleNamespace(data={"entity_id": "climate.chambre", "old_state": old, "new_state": new})
        with patch.object(runtime_module.time, "time", return_value=1100):
            self.runtime.snapshot = lambda entity: {"state": new.state, "attributes": new.attributes}
            self.runtime.state_changed(event)
            for coroutine in self.created:
                complete(coroutine)
        self.assertEqual(self.runtime.data["rooms"][0]["override"], {"temperature": 20.0, "until": 11800})
        self.runtime.store.async_save.assert_not_awaited()
        self.runtime.tick.assert_awaited_once()

    def test_override_history_survives_expiry_and_blocks_delayed_echo(self):
        r = self.runtime
        r.native_sent_at[self.room_id] = 1099
        r.hass.auth = SimpleNamespace(async_get_user=AsyncMock(return_value=SimpleNamespace(is_admin=True)))
        call = SimpleNamespace(context=SimpleNamespace(user_id="admin"), data={
            "revision": r.data["revision"], "operation": "override",
            "payload": {"id": self.room_id, "temperature": 23, "hours": 3},
        })
        with patch.object(runtime_module.time, "time", return_value=1100):
            complete(r.command(call))
        saved = r.store.async_save.await_args.args[0]
        self.assertEqual(saved["override_history"][self.room_id][-1]["source"], "override")
        r.override_history = {}
        r.store.async_load = AsyncMock(return_value=saved)
        complete(r.load())
        r.status["rooms"][0]["target"] = 18
        r.snapshot = lambda entity: {"state": "heat", "attributes": {"temperature": 23}}
        with patch.object(runtime_module.time, "time", return_value=11930):
            complete(r.adopt_valve_setpoint(self.room_id, 23))
        r.store.async_save.assert_awaited_once()
        with patch.object(runtime_module.time, "time", return_value=12600):
            complete(r.adopt_valve_setpoint(self.room_id, 23))
        self.assertEqual(r.store.async_save.await_count, 2)

    def test_return_to_planning_ignores_late_old_setpoint(self):
        self.runtime.snapshot = lambda entity: {"state": "heat", "attributes": {"temperature": 20}}
        self.runtime.sent_setpoints[self.room_id] = []
        self.runtime.hass.auth = SimpleNamespace(async_get_user=AsyncMock(return_value=SimpleNamespace(is_admin=True)))
        call = SimpleNamespace(context=SimpleNamespace(user_id="admin"), data={
            "revision": self.runtime.data["revision"], "operation": "resume",
            "payload": {"id": self.room_id, "mode": "planning"},
        })
        with patch.object(runtime_module.time, "time", return_value=1100):
            complete(self.runtime.command(call))
        self.assertIsNone(self.runtime.data["rooms"][0]["override"])
        self.assertEqual(self.runtime.override_history[self.room_id][-1]["source"], "resume")
        self.assertEqual(self.runtime.sent_setpoints[self.room_id], [(20.0, 1100)])
        with patch.object(runtime_module.time, "time", return_value=1101):
            complete(self.runtime.adopt_valve_setpoint(self.room_id, 20))
        self.assertIsNone(self.runtime.data["rooms"][0]["override"])
        self.runtime.store.async_save.assert_awaited_once()

    def test_planning_preview_does_not_interrupt_active_override(self):
        self.runtime.data["settings"].update(active_schedule="schedule.week", anticipation_enabled=True)
        self.runtime.schedule_data = {}
        self.runtime.schedule_data_at = 1100
        self.runtime.last_notice = ""
        self.runtime.status = {}
        self.runtime.persist = AsyncMock()
        self.runtime.service = AsyncMock()
        self.runtime.snapshot = lambda entity: {
            "schedule.week": {"state": "on", "attributes": {"profil": "confort"}},
            "climate.chambre": {"state": "heat", "attributes": {"temperature": 20, "hvac_action": "idle"}},
            "switch.boiler": {"state": "off", "attributes": {}},
        }.get(entity)
        with patch.object(runtime_module.time, "time", return_value=1100), patch.object(
            runtime_module, "estimate_minutes", return_value=(30, 0)
        ):
            complete(self.runtime.control_tick())
        room = self.runtime.status["rooms"][0]
        self.assertEqual((room["target"], room["profile"]), (20.0, "manuel"))
        self.assertEqual((room["planning_target"], room["planning_profile"]), (20.0, "confort"))
        self.assertEqual(self.runtime.status["faults"], [])
        self.runtime.data["rooms"][0]["override"] = None
        with patch.object(runtime_module.time, "time", return_value=1101), patch.object(
            runtime_module, "estimate_minutes", return_value=(30, 0)
        ):
            complete(self.runtime.control_tick())
        self.assertEqual((self.runtime.status["rooms"][0]["target"], self.runtime.status["rooms"][0]["profile"]),
                         (20.0, "confort"))
        self.assertEqual(self.runtime.status["faults"], [])

    def test_zigbee_running_state_overrides_missing_hvac_action_and_expires(self):
        self.runtime.started = False
        room = self.runtime.data["rooms"][0]
        room["running_state_topic"] = "zigbee2mqtt/Vanne Valentine"
        message = SimpleNamespace(topic=room["running_state_topic"], payload='{"running_state":"heat"}')
        with patch.object(runtime_module.time, "time", return_value=1000):
            self.runtime.mqtt_message(message)
            self.assertEqual(self.runtime.room_heat_state(room, {}), ("heating", "zigbee2mqtt"))
        with patch.object(runtime_module.time, "time", return_value=4601):
            self.assertEqual(self.runtime.room_heat_state(room, {}), (None, "indisponible"))
        message.payload = '{"running_state":"idle"}'
        with patch.object(runtime_module.time, "time", return_value=4602):
            self.runtime.mqtt_message(message)
            self.assertEqual(self.runtime.room_heat_state(room, {}), ("idle", "zigbee2mqtt"))

    def test_mqtt_subscription_is_discovered_from_room_entity(self):
        room = self.runtime.data["rooms"][0]
        ieee = "0x00158d00018255df"
        self.runtime.mqtt_bridges = {"zigbee2mqtt/bridge/devices": {ieee: "Vanne Valentine"}}
        entity = SimpleNamespace(platform="mqtt", unique_id=f"{ieee}_climate_zigbee2mqtt", device_id="valve")
        device = SimpleNamespace(identifiers={("mqtt", f"zigbee2mqtt_{ieee}")})
        registry = SimpleNamespace(async_get=lambda key: {room["entity"]: entity}.get(key))
        devices = SimpleNamespace(async_get=lambda key: {"valve": device}.get(key))
        with patch.object(runtime_module.er, "async_get", return_value=registry), patch.object(
            runtime_module.dr, "async_get", return_value=devices
        ), patch.object(runtime_module.mqtt, "async_wait_for_mqtt_client", new=AsyncMock(return_value=True)), patch.object(
            runtime_module, "async_subscribe", new=AsyncMock(return_value=lambda: None)
        ) as subscribe:
            complete(self.runtime.sync_mqtt_topics())
        self.assertEqual(self.runtime.discovered_topics[room["id"]], "zigbee2mqtt/Vanne Valentine")
        self.assertEqual([call.args[1] for call in subscribe.await_args_list],
                         ["+/bridge/devices", "zigbee2mqtt/Vanne Valentine"])

    def test_zigbee_heat_counts_as_demand_before_relay_starts(self):
        room = self.runtime.data["rooms"][0]
        room["running_state_topic"] = "zigbee2mqtt/Vanne Valentine"
        self.runtime.mqtt_states[room["running_state_topic"]] = ("heating", 1100)
        self.runtime.last_notice = ""
        self.runtime.status = {}
        self.runtime.persist = AsyncMock()
        self.runtime.service = AsyncMock()
        self.runtime.snapshot = lambda entity: {
            "climate.chambre": {"state": "heat", "attributes": {"temperature": 20, "current_temperature": 19}},
            "switch.boiler": {"state": "off", "attributes": {}},
        }.get(entity)
        with patch.object(runtime_module.time, "time", return_value=1100), patch.object(
            runtime_module, "estimate_minutes", return_value=(30, 0)
        ), patch.object(runtime_module, "add_sample", return_value=([], False)):
            complete(self.runtime.control_tick())
        self.assertEqual(self.runtime.status["heating_count"], 1)
        self.assertEqual(self.runtime.status["rooms"][0]["hvac_action"], "heating")
        self.assertEqual(self.runtime.status["rooms"][0]["heat_source"], "zigbee2mqtt")

    def test_overheated_valve_does_not_keep_boiler_running(self):
        room = self.runtime.data["rooms"][0]
        room["running_state_topic"] = "zigbee2mqtt/Vanne Valentine"
        self.runtime.mqtt_states[room["running_state_topic"]] = ("heating", 1100)
        self.runtime.status = {}
        self.runtime.last_notice = ""
        self.runtime.persist = AsyncMock()
        self.runtime.service = AsyncMock()
        current = [21.1]
        self.runtime.snapshot = lambda entity: {
            "climate.chambre": {"state": "heat", "attributes": {"temperature": 20, "current_temperature": current[0]}},
            "switch.boiler": {"state": "on", "attributes": {}},
        }.get(entity)
        with patch.object(runtime_module.time, "time", return_value=1100), patch.object(
            runtime_module, "estimate_minutes", return_value=(30, 0)
        ), patch.object(runtime_module, "add_sample", return_value=([], False)):
            complete(self.runtime.control_tick())
            self.assertEqual(self.runtime.status["heating_count"], 0)
            self.assertTrue(self.runtime.status["rooms"][0]["heat_inhibited"])
            self.assertEqual(self.runtime.status["rooms"][0]["hvac_action"], "heating")
            current[0] = 20.1
            complete(self.runtime.control_tick())
            self.assertEqual(self.runtime.status["heating_count"], 0)
            current[0] = 19.7
            complete(self.runtime.control_tick())
            self.assertEqual(self.runtime.status["heating_count"], 1)

    def test_anticipation_uses_external_room_temperature(self):
        room = self.runtime.data["rooms"][0]
        room["external_temperature_sensor"] = "sensor.chambre"
        self.runtime.schedule_data = {}
        self.runtime.snapshot = lambda entity: {
            room["entity"]: {"state": "heat", "attributes": {"current_temperature": 18}},
            "sensor.chambre": {"state": "22.1", "attributes": {"unit_of_measurement": "°C"}},
        }.get(entity)
        with patch.object(runtime_module, "upcoming_blocks", return_value=[(1120, "confort")]), patch.object(
            runtime_module, "estimate_minutes", return_value=(35, 2)
        ) as estimate:
            self.runtime.anticipated_target(room, self.runtime.data["settings"], 17, "eco", 1100)
        self.assertEqual(estimate.call_args.args[1], 22.1)

    def test_native_schedule_waits_for_seven_reported_days(self):
        room = self.runtime.data["rooms"][0]
        topic = "zigbee2mqtt/Vanne Valentine"
        self.runtime.discovered_topics[room["id"]] = topic
        self.runtime.bridge_models = {"zigbee2mqtt/bridge/devices": {"Vanne Valentine": "TRV-ZBT"}}
        self.runtime.schedule_data = {}
        self.runtime.data["settings"].update(native_schedule_enabled=True, anticipation_enabled=False)
        self.runtime.service = AsyncMock()
        self.assertFalse(self.runtime.native_ready(room, self.runtime.data["settings"], 1100))
        self.assertEqual(len(self.created), 1)
        complete(self.created.pop())
        self.assertEqual(self.runtime.service.await_count, 2)
        program = self.runtime.native_programs[room["id"]]
        self.runtime.mqtt_payloads[topic] = {**program, "schedule_active_group": "1"}
        self.assertTrue(self.runtime.native_ready(room, self.runtime.data["settings"], 1101))
        self.assertIsNone(self.runtime.native_attempts.get(room["id"]))
        self.assertEqual(self.runtime.native_confirmed[room["id"]]["program"], program)
        self.assertEqual([event["status"] for event in self.runtime.native_sync_history[room["id"]]],
                         ["attempt", "success"])
        self.assertFalse(self.runtime.native_transition_matches(room["id"], 22, 1101))
        self.assertTrue(self.runtime.same_native_day("00:00/17.0 06:30/21.0", "00:00/17 06:30/21"))

    def test_native_day_ignores_only_identical_consecutive_entries(self):
        same = self.runtime.same_native_day
        day = "00:00/18 07:35/21 23:30/18"
        self.assertTrue(same(day + " 23:30/18.0" * 9, day))
        self.assertTrue(same("00:00/18 07:35/21 07:35/21 23:30/18", day))
        for extra in ("23:30/17", "23:31/18", "07:35/21", "invalid"):
            self.assertFalse(same(day + " " + extra, day))
        self.assertFalse(same("00:00/18 07:35/21", day))
        self.assertFalse(same(None, day))

    def test_timeline_health_battery_and_program_differences(self):
        room = self.runtime.data["rooms"][0]
        topic = "zigbee2mqtt/Vanne Valentine"
        self.runtime.discovered_topics[room["id"]] = topic
        self.runtime.bridge_models = {"zigbee2mqtt/bridge/devices": {"Vanne Valentine": "TRV-ZBT"}}
        self.runtime.mqtt_payloads[topic] = {"battery": 18, "weekly_schedule_monday": "00:00/17"}
        program = {"weekly_schedule_monday": "00:00/18", **{
            "weekly_schedule_" + day: "00:00/17" for day in
            ("tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")}}
        differences = self.runtime.native_differences(room, program)
        self.assertIn("lundi", differences)
        self.assertIn("groupe actif", differences)
        self.runtime.mqtt_payloads[topic] = {"battery": 18}
        self.assertIsNone(self.runtime.native_differences(room, program))
        self.assertEqual(self.runtime.valve_battery(room, {}), 18)
        self.assertEqual(self.runtime.room_health(None, "ready", None, 18)[0]["severity"], "warning")
        room["override"] = None
        self.runtime.schedule_data = {}
        with patch.object(runtime_module, "upcoming_blocks", return_value=[(1200, "confort"), (1400, "eco")]):
            timeline = self.runtime.room_timeline(room, self.runtime.data["settings"], 17, "eco", 17, "eco", 1000)
        self.assertEqual([(event["at"], event["target"]) for event in timeline],
                         [(960, 17), (1200, 20.0), (1400, 17.0)])

    def test_confirmed_native_schedule_is_not_read_again(self):
        room = self.runtime.data["rooms"][0]
        topic = "zigbee2mqtt/Vanne Valentine"
        self.runtime.discovered_topics[room["id"]] = topic
        self.runtime.bridge_models = {"zigbee2mqtt/bridge/devices": {"Vanne Valentine": "TRV-ZBT"}}
        self.runtime.schedule_data = {}
        self.runtime.data["settings"].update(native_schedule_enabled=True, anticipation_enabled=False)
        self.runtime.service = AsyncMock()
        program = runtime_module.compile_week(room, self.runtime.data["settings"], {})
        self.runtime.mqtt_payloads[topic] = {**program, "schedule_active_group": "1"}
        self.assertTrue(self.runtime.native_ready(room, self.runtime.data["settings"], 1800))
        complete(self.created.pop())
        self.assertEqual(self.created, [])
        self.assertTrue(self.runtime.native_ready(room, self.runtime.data["settings"], 2000))
        self.assertEqual(self.created, [])
        self.assertTrue(self.runtime.native_ready(room, self.runtime.data["settings"], 3600))
        self.assertEqual(self.created, [])
        self.assertEqual(self.runtime.service.await_count, 0)

    def test_confirmed_program_stays_ready_when_mqtt_cache_is_lost(self):
        room = self.runtime.data["rooms"][0]
        topic = "zigbee2mqtt/Vanne Valentine"
        self.runtime.discovered_topics[room["id"]] = topic
        self.runtime.bridge_models = {"zigbee2mqtt/bridge/devices": {"Vanne Valentine": "TRV-ZBT"}}
        self.runtime.schedule_data = {}
        self.runtime.data["settings"].update(native_schedule_enabled=True, anticipation_enabled=False)
        self.runtime.service = AsyncMock()
        program = runtime_module.compile_week(room, self.runtime.data["settings"], {})
        self.runtime.native_confirmed[room["id"]] = {"topic": topic, "program": program}
        self.assertTrue(self.runtime.native_ready(room, self.runtime.data["settings"], 1100))
        self.assertEqual(self.created, [])
        self.assertEqual(self.runtime.service.await_count, 0)

    def test_only_an_effective_planning_change_resends_confirmed_program(self):
        room = self.runtime.data["rooms"][0]
        topic = "zigbee2mqtt/Vanne Valentine"
        self.runtime.discovered_topics[room["id"]] = topic
        self.runtime.bridge_models = {"zigbee2mqtt/bridge/devices": {"Vanne Valentine": "TRV-ZBT"}}
        self.runtime.schedule_data = {}
        self.runtime.data["settings"].update(native_schedule_enabled=True, anticipation_enabled=False)
        program = runtime_module.compile_week(room, self.runtime.data["settings"], {})
        self.runtime.native_confirmed[room["id"]] = {"topic": topic, "program": program}
        room["temperatures"]["confort"] = 22
        self.assertTrue(self.runtime.native_ready(room, self.runtime.data["settings"], 1100))
        self.assertEqual(self.created, [])
        room["temperatures"]["eco"] = 18
        self.assertFalse(self.runtime.native_ready(room, self.runtime.data["settings"], 1101))
        self.assertEqual(len(self.created), 1)

    def test_programs_are_sent_serially_without_waiting_for_confirmation(self):
        first = self.runtime.data["rooms"][0]
        second = {**first, "id": "second", "entity": "climate.second"}
        self.runtime.data["rooms"].append(second)
        self.runtime.data["settings"]["native_schedule_enabled"] = True
        program = {"weekly_schedule_monday": "00:00/17"}
        self.runtime.native_programs = {first["id"]: program, second["id"]: program}

        async def check():
            first_started = asyncio.Event()
            release_first = asyncio.Event()
            calls = []

            async def service(_domain, _name, payload):
                calls.append(payload["topic"])
                if payload["topic"] == "zigbee2mqtt/first/set":
                    first_started.set()
                    await release_first.wait()

            self.runtime.service = service
            one = asyncio.create_task(self.runtime.publish_native_program(first, "zigbee2mqtt/first", program))
            two = asyncio.create_task(self.runtime.publish_native_program(second, "zigbee2mqtt/second", program))
            await first_started.wait()
            self.assertEqual(calls, ["zigbee2mqtt/first/set"])
            release_first.set()
            await asyncio.gather(one, two)
            self.assertEqual(calls, ["zigbee2mqtt/first/set", "zigbee2mqtt/first/get",
                                     "zigbee2mqtt/second/set", "zigbee2mqtt/second/get"])

        asyncio.run(check())

    def test_late_echo_and_anticipation(self):
        r = self.runtime
        r.data["rooms"][0]["override"] = None
        row = r.status["rooms"][0]
        row.update(target=21, planning_target=18, profile="anticipation chauffe")
        r.sent_setpoints[self.room_id] = [(21, 1000)]
        for value in (18, 21, 22):
            r.snapshot = lambda entity: {"state": "heat", "attributes": {"temperature": value}}
            with patch.object(runtime_module.time, "time", return_value=1121):
                complete(r.adopt_valve_setpoint(self.room_id, value))
            if value != 22:
                r.store.async_save.assert_not_awaited()
        self.assertEqual(r.data["rooms"][0]["override"], {"temperature": 22, "until": 11921})

    def test_sync_reports_do_not_start_overrides(self):
        r = self.runtime
        r.data["rooms"][0]["override"] = None
        r.record_native_sync(self.room_id, "attempt", "Envoi", 1000)
        for delay, target, value, mode in [(6, 21, 17, "heat"), (13, 21, 17, "auto"),
                                            (17, 17, 18, "heat"), (59, 21, 17, "heat")]:
            r.status["rooms"][0]["target"] = target
            r.snapshot = lambda entity: {"state": mode, "attributes": {"temperature": value}}
            with patch.object(runtime_module.time, "time", return_value=1005 + delay):
                complete(r.adopt_valve_setpoint(self.room_id, value, observed_at=1000 + delay))
            r.store.async_save.assert_not_awaited()
            event = r.storage_payload()["native_sync_history"][self.room_id][-1]
            self.assertEqual((event["status"], event["at"]), ("ignored", 1000 + delay))
            self.assertTrue(r.native_sync_dirty)
        with patch.object(runtime_module.time, "time", return_value=1065):
            complete(r.adopt_valve_setpoint(self.room_id, 17, observed_at=1060))
        self.assertEqual(r.data["rooms"][0]["override"], {"temperature": 17, "until": 11865})

    def test_guard_is_per_room_and_restarts_after_send_and_confirmation(self):
        r = self.runtime
        check = r.sync_in_progress_or_recent
        r.native_tasks[self.room_id] = object()
        self.assertTrue(check(self.room_id, 1000, 1005))
        self.assertFalse(check("other", 1000, 1005))
        r.native_tasks.clear()
        r.native_sent_at[self.room_id] = 1010
        self.assertTrue(check(self.room_id, 1069, 1074))
        r.record_native_sync(self.room_id, "success", "Confirmé", 1071)
        self.assertTrue(check(self.room_id, 1130, 1135))
        self.assertFalse(check(self.room_id, 1131, 1136))

    def test_last_notch_wins(self):
        r = self.runtime
        new = None
        for before, after in ((20, 21), (21, 22)):
            old = SimpleNamespace(state="heat", attributes={"temperature": before})
            new = SimpleNamespace(state="heat", attributes={"temperature": after})
            r.state_changed(SimpleNamespace(data={"entity_id": "climate.chambre", "old_state": old, "new_state": new}))
        r.snapshot = lambda entity: {"state": new.state, "attributes": new.attributes}
        for task in self.created:
            complete(task)
        r.store.async_save.assert_awaited_once()
        self.assertEqual(r.data["rooms"][0]["override"]["temperature"], 22)
        self.assertFalse(r.dial_pending)

    def test_imminent_transition(self):
        r = self.runtime
        r.status["rooms"][0].update(next_transition_at=1110, next_transition_target=18)
        r.snapshot = lambda entity: {"state": "heat", "attributes": {"temperature": 18}}
        with patch.object(runtime_module.time, "time", return_value=1100):
            complete(r.adopt_valve_setpoint(self.room_id, 18))
        r.store.async_save.assert_not_awaited()

    def test_reported_program_can_differ_from_cached_confirmation(self):
        r = self.runtime
        r.data["rooms"][0]["override"] = None
        r.data["settings"]["native_schedule_enabled"] = True
        r.status["rooms"][0].update(target=18, native_schedule="active")
        program = {"weekly_schedule_thursday": "00:00/18"}
        r.native_programs[self.room_id] = program
        r.native_confirmed[self.room_id] = {"topic": "trv", "program": program}
        r.mqtt_payloads = {"trv": {"weekly_schedule_thursday": "00:00/20 00:17/21 00:20/19"}}
        for value in (20, 21, 19, 22):
            r.snapshot = lambda entity: {"state": "auto", "attributes": {"temperature": value}}
            with patch.object(runtime_module.time, "time", return_value=1100):
                complete(r.adopt_valve_setpoint(self.room_id, value))
            if value != 22:
                r.store.async_save.assert_not_awaited()
        event = r.store.async_save.await_args.args[0]["override_history"][self.room_id][-1]
        self.assertEqual(event, {"source": "valve", "old": 18, "new": 22, "at": 1100, "until": 11900})

    def test_office_dial_during_native_program(self):
        r = self.runtime
        room = r.data["rooms"][0]
        room["override"] = None
        r.data["settings"]["native_schedule_enabled"] = True
        row = r.status["rooms"][0]
        row.update(target=21, native_schedule="active")
        program = {"weekly_schedule_thursday": "00:00/21"}
        r.native_programs[self.room_id] = program
        r.native_confirmed[self.room_id] = {"topic": "trv", "program": program}
        r.service = AsyncMock()
        old = SimpleNamespace(state="auto", attributes={"temperature": 21})
        for mode, value in [("auto", 5), ("auto", 19), ("heat", 19)]:
            new = SimpleNamespace(state=mode, attributes={"temperature": value})
            r.state_changed(SimpleNamespace(data={"entity_id": room["entity"], "old_state": old, "new_state": new}))
            old = new
        r.snapshot = lambda entity: {"state": new.state, "attributes": new.attributes}
        row["native_schedule"] = "ready"
        complete(r.enable_native_auto(room))
        with patch.object(runtime_module.time, "time", return_value=1100):
            for task in self.created:
                complete(task)
        r.service.assert_not_awaited()
        self.assertEqual(r.data["rooms"][0]["override"], {"temperature": 19, "until": 11900})
        self.assertFalse(r.dial_pending)

    def test_manual_minimum_after_mode_change(self):
        r = self.runtime
        room = r.data["rooms"][0]
        room["override"] = None
        r.data["settings"]["native_schedule_enabled"] = True
        r.status["rooms"][0].update(target=21, native_schedule="active")
        program = {"weekly_schedule_thursday": "00:00/21"}
        r.native_programs[self.room_id] = program
        r.native_confirmed[self.room_id] = {"topic": "trv", "program": program}
        old = SimpleNamespace(state="auto", attributes={"temperature": 21})
        for value in (21, 5):
            new = SimpleNamespace(state="heat", attributes={"temperature": value})
            r.state_changed(SimpleNamespace(data={"entity_id": room["entity"], "old_state": old, "new_state": new}))
            r.queue_native_auto(room)
            self.assertNotIn(self.room_id, r.tasks)
            old = new
        r.snapshot = lambda entity: {"state": new.state, "attributes": new.attributes}
        with patch.object(runtime_module.time, "time", return_value=1100):
            for task in self.created:
                complete(task)
        self.assertEqual(r.data["rooms"][0]["override"], {"temperature": 5, "until": 11900})

    def test_confirmed_auto_dial(self):
        r = self.runtime
        r.data["rooms"][0]["override"] = None
        r.data["settings"]["native_schedule_enabled"] = True
        r.status["rooms"][0].update(target=18, native_schedule="active")
        program = {"weekly_schedule_thursday": "00:00/21 00:17/18"}
        r.native_programs[self.room_id] = program
        r.native_confirmed[self.room_id] = {"topic": "zigbee2mqtt/trv", "program": program}
        for value in (21, 22):
            r.snapshot = lambda entity: {"state": "auto", "attributes": {"temperature": value}}
            with patch.object(runtime_module.time, "time", return_value=1100):
                complete(r.adopt_valve_setpoint(self.room_id, value))
            if value == 21:
                r.store.async_save.assert_not_awaited()
        self.assertEqual(r.data["rooms"][0]["override"]["temperature"], 22)

    def test_stale_and_recent_reports(self):
        r = self.runtime
        r.status["rooms"][0]["target"] = 18
        r.previous_targets[self.room_id] = (21, 1000)
        r.snapshot = lambda entity: {"state": "heat", "attributes": {"temperature": 21}}
        with patch.object(runtime_module.time, "time", return_value=1121):
            complete(r.adopt_valve_setpoint(self.room_id, 21))
            complete(r.adopt_valve_setpoint(self.room_id, 22))
        r.store.async_save.assert_not_awaited()

    def test_auto_setpoint_report_does_not_create_temporary_override(self):
        room = self.runtime.data["rooms"][0]
        room["override"] = None
        self.runtime.data["settings"]["native_schedule_enabled"] = True
        self.runtime.native_programs[room["id"]] = {"weekly_schedule_thursday": "00:00/22"}
        self.runtime.snapshot = lambda entity: {"state": "auto", "attributes": {"temperature": 22}}
        with patch.object(runtime_module.time, "time", return_value=1100):
            complete(self.runtime.adopt_valve_setpoint(room["id"], 22))
        self.assertIsNone(room["override"])
        self.runtime.store.async_save.assert_not_awaited()

    def test_auto_adjustment_without_active_sync_is_ignored(self):
        room = self.runtime.data["rooms"][0]
        room["override"] = None
        self.runtime.data["settings"]["native_schedule_enabled"] = True
        program = {"weekly_schedule_thursday": "00:00/21"}
        self.runtime.native_programs[room["id"]] = program
        self.runtime.native_confirmed[room["id"]] = {"topic": "zigbee2mqtt/Vanne Valentine", "program": program}
        self.runtime.snapshot = lambda entity: {"state": "auto", "attributes": {"temperature": 22}}
        with patch.object(runtime_module.time, "time", return_value=1100):
            complete(self.runtime.adopt_valve_setpoint(room["id"], 22))
        self.assertIsNone(self.runtime.data["rooms"][0]["override"])
        self.runtime.store.async_save.assert_not_awaited()

    def test_unconfirmed_new_program_ignores_old_vacation_setpoint(self):
        room = self.runtime.data["rooms"][0]
        room["override"] = None
        self.runtime.data["settings"]["native_schedule_enabled"] = True
        old_program = {"weekly_schedule_thursday": "00:00/12"}
        new_program = {"weekly_schedule_thursday": "00:00/17 06:00/20"}
        self.runtime.native_programs[room["id"]] = new_program
        self.runtime.native_confirmed[room["id"]] = {"topic": "zigbee2mqtt/Vanne Valentine", "program": old_program}
        self.runtime.snapshot = lambda entity: {"state": "auto", "attributes": {"temperature": 12}}
        with patch.object(runtime_module.time, "time", return_value=1100):
            complete(self.runtime.adopt_valve_setpoint(room["id"], 12))
        self.assertIsNone(room["override"])
        self.runtime.store.async_save.assert_not_awaited()

    def test_learned_anticipation_is_written_into_native_program(self):
        room = self.runtime.data["rooms"][0]
        topic = "zigbee2mqtt/Vanne Valentine"
        self.runtime.discovered_topics[room["id"]] = topic
        self.runtime.bridge_models = {"zigbee2mqtt/bridge/devices": {"Vanne Valentine": "TRV-ZBT"}}
        self.runtime.schedule_data = {"monday": [
            {"from": "07:00:00", "to": "22:00:00", "data": {"profil": "confort"}},
        ]}
        self.runtime.data["settings"].update(native_schedule_enabled=True, anticipation_enabled=True)
        self.runtime.snapshot = lambda *_: None
        self.runtime.service = AsyncMock()
        with patch.object(runtime_module, "estimate_minutes", return_value=(45, 3)):
            self.assertFalse(self.runtime.native_ready(room, self.runtime.data["settings"], 1100))
        program = self.runtime.native_programs[room["id"]]
        self.assertEqual(program["weekly_schedule_monday"], "00:00/17 06:15/20 22:00/17")
        complete(self.created.pop())

    def test_native_sync_retries_hourly_after_three_unconfirmed_writes(self):
        room = self.runtime.data["rooms"][0]
        self.runtime.discovered_topics[room["id"]] = "zigbee2mqtt/Vanne Valentine"
        self.runtime.bridge_models = {"zigbee2mqtt/bridge/devices": {"Vanne Valentine": "TRV-ZBT"}}
        self.runtime.schedule_data = {}
        self.runtime.data["settings"].update(native_schedule_enabled=True, anticipation_enabled=False)
        self.runtime.service = AsyncMock()
        for now in (1000, 1090, 1180, 1270):
            self.assertFalse(self.runtime.native_ready(room, self.runtime.data["settings"], now))
            if self.created:
                complete(self.created.pop())
        self.assertEqual(self.runtime.service.await_count, 6)
        self.assertIn("ne confirme pas", self.runtime.native_errors[room["id"]])
        self.assertFalse(self.runtime.native_ready(room, self.runtime.data["settings"], 4779))
        self.assertEqual(self.created, [])
        self.assertFalse(self.runtime.native_ready(room, self.runtime.data["settings"], 4780))
        self.assertEqual(len(self.created), 1)
        complete(self.created.pop())
        self.assertEqual(self.runtime.service.await_count, 8)
        for now in (8380, 11980, 15580):
            self.assertFalse(self.runtime.native_ready(room, self.runtime.data["settings"], now))
            complete(self.created.pop())
        self.assertEqual(self.runtime.service.await_count, 14)
        self.assertFalse(self.runtime.native_ready(room, self.runtime.data["settings"], 19180))
        self.assertEqual(self.created, [])
        self.assertIn("quatre nouveaux essais", self.runtime.native_errors[room["id"]])

    def test_native_schedule_refuses_unidentified_valve(self):
        room = self.runtime.data["rooms"][0]
        self.runtime.discovered_topics[room["id"]] = "zigbee2mqtt/Other valve"
        self.runtime.schedule_data = {}
        self.runtime.data["settings"]["native_schedule_enabled"] = True
        self.assertFalse(self.runtime.native_ready(room, self.runtime.data["settings"], 1100))
        self.assertEqual(self.created, [])

    def test_closed_window_restores_confirmed_native_program_to_auto(self):
        room = self.runtime.data["rooms"][0]
        room["override"] = None
        room["pause_entity"] = "binary_sensor.window"
        self.runtime.data["settings"].update(native_schedule_enabled=True, anticipation_enabled=False,
                                             active_schedule="schedule.classique")
        self.runtime.schedule_data = {}
        self.runtime.schedule_data_at = 1100
        self.runtime.native_ready = Mock(return_value=True)
        self.runtime.native_programs[room["id"]] = {"weekly_schedule_thursday": "00:00/20"}
        self.runtime.hass.config = SimpleNamespace(time_zone="UTC")
        self.runtime.queue_native_auto = Mock()
        self.runtime.queue_setpoint = Mock()
        self.runtime.last_notice = ""
        self.runtime.status = {}
        self.runtime.persist = AsyncMock()
        self.runtime.service = AsyncMock()
        self.runtime.snapshot = lambda entity: {
            "climate.chambre": {"state": "off", "attributes": {"temperature": 20, "current_temperature": 19,
                                                       "hvac_action": "idle"}},
            "binary_sensor.window": {"state": "off", "attributes": {}},
            "schedule.classique": {"state": "on", "attributes": {"profil": "confort"}},
            "switch.boiler": {"state": "off", "attributes": {}},
        }.get(entity)
        with patch.object(runtime_module.time, "time", return_value=1100), patch.object(
            runtime_module, "estimate_minutes", return_value=(30, 0)
        ), patch.object(runtime_module, "add_sample", return_value=([], False)):
            complete(self.runtime.control_tick())
        self.runtime.queue_native_auto.assert_called_once_with(room)
        self.runtime.queue_setpoint.assert_not_called()

    def test_open_window_queues_pause_for_confirmed_native_auto(self):
        room = self.runtime.data["rooms"][0]
        room["override"] = None
        room["pause_entity"] = "binary_sensor.window"
        self.runtime.data["settings"].update(native_schedule_enabled=True, anticipation_enabled=False,
                                             active_schedule="schedule.classique")
        self.runtime.schedule_data = {}
        self.runtime.schedule_data_at = 1100
        self.runtime.native_ready = Mock(return_value=True)
        self.runtime.native_programs[room["id"]] = {"weekly_schedule_thursday": "00:00/20"}
        self.runtime.hass.config = SimpleNamespace(time_zone="UTC")
        self.runtime.queue_native_auto = Mock()
        self.runtime.queue_setpoint = Mock()
        self.runtime.queue_pause = Mock()
        self.runtime.last_notice = ""
        self.runtime.status = {}
        self.runtime.persist = AsyncMock()
        self.runtime.service = AsyncMock()
        self.runtime.snapshot = lambda entity: {
            "climate.chambre": {"state": "auto", "attributes": {"temperature": 20, "current_temperature": 19,
                                                       "hvac_action": "idle"}},
            "binary_sensor.window": {"state": "on", "attributes": {}},
            "schedule.classique": {"state": "on", "attributes": {"profil": "confort"}},
            "switch.boiler": {"state": "off", "attributes": {}},
        }.get(entity)
        with patch.object(runtime_module.time, "time", return_value=1100), patch.object(
            runtime_module, "estimate_minutes", return_value=(30, 0)
        ), patch.object(runtime_module, "add_sample", return_value=([], False)):
            complete(self.runtime.control_tick())
        self.runtime.queue_pause.assert_called_once_with(room)
        self.runtime.queue_native_auto.assert_not_called()
        self.runtime.queue_setpoint.assert_not_called()

    def test_early_native_transition_stays_in_auto_and_requests_heat(self):
        room = self.runtime.data["rooms"][0]
        room["override"] = None
        self.runtime.data["settings"].update(native_schedule_enabled=True, anticipation_enabled=True,
                                             active_schedule="schedule.classique")
        self.runtime.schedule_data = {}
        self.runtime.schedule_data_at = 23400
        self.runtime.native_programs[room["id"]] = {"weekly_schedule_thursday": "00:00/17 06:15/20 22:00/17"}
        self.runtime.native_ready = Mock(return_value=True)
        self.runtime.queue_native_auto = Mock()
        self.runtime.queue_setpoint = Mock()
        self.runtime.last_notice = ""
        self.runtime.status = {}
        self.runtime.persist = AsyncMock()
        self.runtime.service = AsyncMock()
        self.runtime.hass.config = SimpleNamespace(time_zone="UTC")
        self.runtime.snapshot = lambda entity: {
            "climate.chambre": {"state": "heat", "attributes": {"temperature": 20, "current_temperature": 17,
                                                       "hvac_action": "heating"}},
            "schedule.classique": {"state": "off", "attributes": {}},
            "switch.boiler": {"state": "off", "attributes": {}},
        }.get(entity)
        with patch.object(runtime_module.time, "time", return_value=23400), patch.object(
            runtime_module, "estimate_minutes", return_value=(45, 3)
        ), patch.object(runtime_module, "add_sample", return_value=([], False)):
            complete(self.runtime.control_tick())
        self.runtime.queue_native_auto.assert_called_once_with(room)
        self.runtime.queue_setpoint.assert_not_called()
        self.assertEqual(self.runtime.status["rooms"][0]["target"], 20)
        self.assertEqual(self.runtime.status["rooms"][0]["profile"], "anticipation chauffe")

    def test_late_auto_setpoint_does_not_force_manual_mode(self):
        room = self.runtime.data["rooms"][0]
        room["override"] = None
        self.runtime.data["settings"].update(native_schedule_enabled=True, anticipation_enabled=False,
                                             active_schedule="schedule.classique")
        self.runtime.schedule_data = {}
        self.runtime.schedule_data_at = 1300
        self.runtime.native_programs[room["id"]] = {"weekly_schedule_thursday": "00:00/20"}
        self.runtime.hass.config = SimpleNamespace(time_zone="UTC")
        self.runtime.native_ready = Mock(return_value=True)
        self.runtime.queue_setpoint = Mock()
        self.runtime.last_notice = ""
        self.runtime.status = {}
        self.runtime.persist = AsyncMock()
        self.runtime.service = AsyncMock()
        self.runtime.snapshot = lambda entity: {
            "climate.chambre": {"state": "auto", "attributes": {"temperature": 22, "current_temperature": 19,
                                                       "hvac_action": "heating"}},
            "schedule.classique": {"state": "on", "attributes": {"profil": "confort"}},
            "switch.boiler": {"state": "off", "attributes": {}},
        }.get(entity)
        clock = [1100]
        with patch.object(runtime_module.time, "time", side_effect=lambda: clock[0]), patch.object(
            runtime_module, "estimate_minutes", return_value=(30, 0)
        ), patch.object(runtime_module, "add_sample", return_value=([], False)):
            complete(self.runtime.control_tick())
            self.runtime.queue_setpoint.assert_not_called()
            clock[0] = 1200
            complete(self.runtime.control_tick())
        self.runtime.queue_setpoint.assert_not_called()
        self.assertNotIn(room["id"], self.runtime.native_errors)

    def test_auto_transition_does_not_create_manual_override(self):
        room = self.runtime.data["rooms"][0]
        self.runtime.data["settings"]["native_schedule_enabled"] = True
        self.runtime.native_programs[room["id"]] = {
            "weekly_schedule_thursday": "00:00/17 06:30/21",
        }
        # 1970-01-01 is Thursday in UTC.
        self.runtime.hass.config = SimpleNamespace(time_zone="UTC")
        self.assertTrue(self.runtime.native_transition_matches(room["id"], 21, 6 * 3600 + 31 * 60))
        self.assertFalse(self.runtime.native_transition_matches(room["id"], 22, 6 * 3600 + 31 * 60))

    def test_custom_temperature_set_is_anticipated(self):
        room = self.runtime.data["rooms"][0]
        self.runtime.data["settings"].update(
            temperature_sets={"set_children": {"name": "Enfants", "temperatures": {room["id"]: 21}}},
            anticipation_window_days=14,
        )
        self.runtime.schedule_data = {}
        self.runtime.snapshot = lambda entity: {"state": "heat", "attributes": {"current_temperature": 17}} if entity == room["entity"] else None
        with patch.object(runtime_module, "upcoming_blocks", return_value=[(1110, "nuit"), (1120, "set_children")]), patch.object(
            runtime_module, "estimate_minutes", return_value=(30, 0)
        ):
            result = self.runtime.anticipated_target(room, self.runtime.data["settings"], 17, "eco", 1100)
        self.assertEqual(result, (21, "anticipation chauffe"))

    def test_planning_waits_for_eco(self):
        room = self.runtime.data["rooms"][0]
        self.runtime.schedule_data = {}
        self.runtime.snapshot = lambda entity: {"state": "heat", "attributes": {"current_temperature": 20}} if entity == room["entity"] else None
        with patch.object(runtime_module, "upcoming_blocks", return_value=[(1120, "eco")]), patch.object(
            runtime_module, "estimate_minutes", return_value=(35, 2)
        ) as estimate:
            result = self.runtime.anticipated_target(room, self.runtime.data["settings"], 20, "confort", 1100)
        self.assertEqual(result, (20, "confort"))
        estimate.assert_not_called()

    def test_legacy_option_cannot_advance_eco(self):
        room = self.runtime.data["rooms"][0]
        self.runtime.data["settings"]["anticipation_cooling_enabled"] = True
        self.runtime.schedule_data = {}
        self.runtime.snapshot = lambda entity: {"state": "heat", "attributes": {"current_temperature": 20}} if entity == room["entity"] else None
        with patch.object(runtime_module, "upcoming_blocks", return_value=[(1120, "eco")]), patch.object(
            runtime_module, "estimate_minutes", return_value=(35, 2)
        ) as estimate:
            result = self.runtime.anticipated_target(room, self.runtime.data["settings"], 20, "confort", 1100)
        self.assertEqual(result, (20, "confort"))
        estimate.assert_not_called()


if __name__ == "__main__":
    unittest.main()
