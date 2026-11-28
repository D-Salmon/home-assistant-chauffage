"""TRV-ZBT schedule compilation without a Home Assistant runtime."""
import importlib.util
from pathlib import Path
import sys
from types import ModuleType
import unittest


root = Path(__file__).resolve().parents[1] / "custom_components/ma_maison_chauffage"
package = "native_schedule_test_package"
sys.modules[package] = ModuleType(package)
for name in ("model", "native_schedule"):
    spec = importlib.util.spec_from_file_location(f"{package}.{name}", root / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
compiler = sys.modules[f"{package}.native_schedule"].compile_week


class NativeScheduleTests(unittest.TestCase):
    def setUp(self):
        self.room = {"id": "bedroom", "temperatures": {"confort": 21.0, "eco": 17.0, "nuit": 18.0, "absent": 14.0}}
        self.settings = {"temperature_sets": {"set_children": {"temperatures": {"bedroom": 16.5}}}}

    def test_weekday_custom_game_and_adjacent_blocks(self):
        data = {"monday": [
            {"from": "00:00:00", "to": "06:30:00", "data": {"profil": "nuit"}},
            {"from": "06:30:00", "to": "08:30:00", "data": {"profil": "confort"}},
            {"from": "08:30:00", "to": "24:00:00", "data": {"profil": "set_children"}},
        ]}
        week = compiler(self.room, self.settings, data)
        self.assertEqual(week["weekly_schedule_monday"], "00:00/18 06:30/21 08:30/16.5")
        self.assertEqual(week["weekly_schedule_tuesday"], "00:00/17")

    def test_overnight_blocks_are_represented_on_both_days(self):
        data = {
            "wednesday": [{"from": "23:30:00", "to": "24:00:00", "data": {"profil": "nuit"}}],
            "thursday": [{"from": "00:00:00", "to": "06:30:00", "data": {"profil": "nuit"}}],
        }
        week = compiler(self.room, self.settings, data)
        self.assertEqual(week["weekly_schedule_wednesday"], "00:00/17 23:30/18")
        self.assertEqual(week["weekly_schedule_thursday"], "00:00/18 06:30/17")

    def test_limit_is_checked_before_any_write(self):
        data = {"friday": [
            {"from": f"{hour:02d}:00:00", "to": f"{hour:02d}:30:00", "data": {"profil": "confort"}}
            for hour in range(1, 8)
        ]}
        with self.assertRaisesRegex(ValueError, "12 changements"):
            compiler(self.room, self.settings, data)


if __name__ == "__main__":
    unittest.main()
