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

    def test_weather_similarity_continuously_weights_observations(self):
        cold = [[1000 + index * 600, 16 + index * .2, True, 0, 20]
                for index in range(4)]
        mild = [[10000 + index * 600, 16 + index * .8, True, 15, 20]
                for index in range(4)]
        samples = cold + mild
        cold_minutes, cold_count = learning.estimate_minutes(
            samples, 17, 21, 12000, 14, True, outdoor=0)
        mild_minutes, mild_count = learning.estimate_minutes(
            samples, 17, 21, 12000, 14, True, outdoor=15)
        self.assertEqual((cold_count, mild_count), (6, 6))
        self.assertEqual(cold_minutes, 180)
        self.assertAlmostEqual(mild_minutes, 50)

    def test_cooling_adds_learned_residual_heat_after_three_stops(self):
        samples = []
        for start in (1000, 10000, 19000):
            samples.extend([
                [start, 19.5, True, 5, 21],
                [start + 600, 20.0, False, 5, 18],
                [start + 1200, 20.3, False, 5, 18],
                [start + 1800, 20.0, False, 5, 18],
                [start + 2400, 19.7, False, 5, 18],
            ])
        minutes, count = learning.estimate_minutes(
            samples, 20, 18, 22000, 14, False, outdoor=5)
        self.assertEqual(count, 6)
        self.assertAlmostEqual(minutes, 10 + 2.3 / .03)

    def test_new_samples_remember_active_target_and_keep_old_samples(self):
        samples, changed = learning.add_sample(
            [[1000, 18.0, True, 4.0]], 1400, 18.2, True, 14, outdoor=4.5, target=21)
        self.assertTrue(changed)
        self.assertEqual(samples[0], [1000, 18.0, True, 4.0])
        self.assertEqual(samples[-1], [1400, 18.2, True, 4.5, 21.0])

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

