"""Unit tests for the electrical wash profile."""

import unittest

from deferrable_load import profile


class ProfileTests(unittest.TestCase):
    def test_profile_is_ninety_minutes(self) -> None:
        self.assertEqual(
            sum(phase.duration_minutes for phase in profile.PHASES),
            profile.CYCLE_DURATION_MINUTES,
        )

    def test_cycle_energy_is_about_one_kwh(self) -> None:
        self.assertAlmostEqual(profile.cycle_energy_kwh(), 0.9875)

    def test_tick_energy_follows_the_phase_profile(self) -> None:
        expected = (0.18333333, 0.5, 0.05, 0.05, 0.09166667, 0.1125)
        elapsed = 0.0
        for tick_index, expected_energy in enumerate(expected):
            with self.subTest(tick=tick_index):
                result = profile.tick(elapsed, 15.0)
                self.assertAlmostEqual(result.energy_kwh, expected_energy, places=6)
            elapsed += 15.0
        self.assertEqual(elapsed, profile.CYCLE_DURATION_MINUTES)

    def test_reports_the_dominant_phase_for_each_tick(self) -> None:
        expected = (
            "Heat & wash",
            "Heat & wash",
            "Main wash",
            "Rinse",
            "Drain & spin",
            "Final spin",
        )
        elapsed = 0.0
        for expected_phase in expected:
            with self.subTest(phase=expected_phase):
                self.assertEqual(profile.tick(elapsed, 15.0).phase, expected_phase)
            elapsed += 15.0

    def test_average_power_matches_energy_over_the_tick(self) -> None:
        result = profile.tick(0.0, 15.0)
        self.assertAlmostEqual(result.average_power_kw, result.energy_kwh / 0.25)

    def test_tick_is_clamped_to_the_cycle(self) -> None:
        result = profile.tick(80.0, 30.0)
        self.assertEqual(result.minutes, 10.0)
        self.assertAlmostEqual(result.energy_kwh, 0.075)


if __name__ == "__main__":
    unittest.main()
