"""Schedule transitions used for heating and cooling anticipation."""
from datetime import datetime, timezone
import importlib.util
from pathlib import Path
import unittest


SOURCE = Path(__file__).resolve().parents[1] / "custom_components/ma_maison_chauffage/learning.py"
spec = importlib.util.spec_from_file_location("chauffage_learning_schedule", SOURCE)
learning = importlib.util.module_from_spec(spec)
spec.loader.exec_module(learning)


class LearningScheduleTests(unittest.TestCase):
    @staticmethod
    def samples(rate_count):
        # Ten-minute observations warming at 0.05 °C/min.
        return [[1000 + index * 600, 16 + index * .5, True, None]
                for index in range(rate_count + 1)]

    def test_learning_confidence_progressively_replaces_default(self):
        cases = ((2, 30), (3, 42.5), (5, 67.5), (6, 80))
        for rate_count, expected in cases:
            with self.subTest(rate_count=rate_count):
                minutes, count = learning.estimate_minutes(
                    self.samples(rate_count), 17, 21, 10000, 14, True)
                self.assertEqual(count, rate_count)
                self.assertAlmostEqual(minutes, expected)

    def test_custom_set_and_overnight_return_are_ordered(self):
        now = datetime(2026, 11, 23, 22, 0, tzinfo=timezone.utc)  # Monday
        blocks = {
            "monday": [{"from": "23:30:00", "to": "24:00:00", "data": {"profil": "set_children"}}],
            "tuesday": [{"from": "00:00:00", "to": "06:30:00", "data": {"profil": "set_children"}}],
        }
        transitions = learning.upcoming_blocks(blocks, now)
        self.assertEqual(transitions[:2], [
            (datetime(2026, 11, 23, 23, 30, tzinfo=timezone.utc).timestamp(), "set_children"),
            (datetime(2026, 11, 24, 0, 0, tzinfo=timezone.utc).timestamp(), "set_children"),
        ])
        self.assertEqual(transitions[2],
                         (datetime(2026, 11, 24, 6, 30, tzinfo=timezone.utc).timestamp(), "eco"))

    def test_home_assistant_end_of_day_is_next_midnight(self):
        now = datetime(2026, 11, 23, 22, 0, tzinfo=timezone.utc)
        blocks = {"monday": [{"from": "23:30:00", "to": "23:59:59.999999", "data": {"profil": "nuit"}}]}
        transitions = learning.upcoming_blocks(blocks, now)
        self.assertEqual(transitions[1],
                         (datetime(2026, 11, 24, 0, 0, tzinfo=timezone.utc).timestamp(), "eco"))


if __name__ == "__main__":
    unittest.main()

