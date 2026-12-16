"""Tests for the optional per-room proportional controller."""
import importlib.util
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "ma_maison_chauffage"
spec = importlib.util.spec_from_file_location("proportional_test_module", COMPONENT / "proportional.py")
proportional = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proportional)


class ProportionalTests(unittest.TestCase):
    def test_tpi_uses_room_and_outdoor_temperature(self):
        result = proportional.demand([], 20.5, 21, 5)
        self.assertEqual(result["percent"], 46)
        self.assertEqual(result["tpi_percent"], 46)
        self.assertEqual(result["confidence"], 0)

    def test_maximum_opening_and_overshoot(self):
        self.assertEqual(proportional.demand([], 18, 21, 0, 70)["percent"], 70)
        self.assertEqual(proportional.demand([], 21.4, 21, 0)["percent"], 0)

    def test_sample_rate_is_limited(self):
        samples, changed = proportional.add_sample([], 1000, 20, 5, 21, .5, True)
        self.assertTrue(changed)
        same, changed = proportional.add_sample(samples, 1100, 20.1, 5, 21, .5, True)
        self.assertFalse(changed)
        self.assertEqual(same, samples)

    def test_thermal_model_blends_only_after_enough_observations(self):
        # Synthetic room: +0.04 °C/min at full opening, loss 0.001/min/K.
        samples = []
        stamp, inside, outside = 1000, 19.0, 5.0
        for index in range(30):
            opening = (index % 5) / 4
            samples.append([stamp, inside, outside, 21.0, opening, True])
            inside += (0.04 * opening - 0.001 * (inside - outside)) * 5
            stamp += 300
        result = proportional.demand(samples, inside, 21, outside)
        self.assertGreaterEqual(result["samples"], 20)
        self.assertGreater(result["confidence"], 0)
        self.assertIsNotNone(result["model_percent"])


if __name__ == "__main__":
    unittest.main()
