from __future__ import annotations

import unittest
from datetime import datetime, timezone

from src.simulation import Season, SeasonSchedule, StreetlightsSimulation


def at(month: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, month, 1, hour, minute, tzinfo=timezone.utc)


class SeasonTest(unittest.TestCase):
    def test_season_is_derived_from_the_tickgen_month(self) -> None:
        expected = {
            1: Season.WINTER,
            2: Season.WINTER,
            3: Season.SPRING,
            5: Season.SPRING,
            6: Season.SUMMER,
            8: Season.SUMMER,
            9: Season.AUTUMN,
            11: Season.AUTUMN,
            12: Season.WINTER,
        }
        for month, season in expected.items():
            with self.subTest(month=month):
                self.assertEqual(Season.from_datetime(at(month, 12)), season)


class StreetlightsSimulationTest(unittest.TestCase):
    def test_autumn_window_turns_group_on_and_off(self) -> None:
        simulation = StreetlightsSimulation(nominal_power_kw=0.1)

        simulation.apply_tick(1, at(10, 21, 30), 15)
        self.assertAlmostEqual(simulation.snapshot().current_power_kw, 0.1)
        self.assertTrue(simulation.snapshot().is_active)
        self.assertEqual(simulation.snapshot().season, Season.AUTUMN)

        simulation.apply_tick(2, at(10, 8, 0), 15)
        self.assertAlmostEqual(simulation.snapshot().current_power_kw, 0.0)
        self.assertFalse(simulation.snapshot().is_active)

    def test_scale_dims_the_group(self) -> None:
        simulation = StreetlightsSimulation(
            nominal_power_kw=0.2,
            scale=0.25,
        )

        simulation.apply_tick(1, at(1, 18, 0), 15)
        self.assertAlmostEqual(simulation.snapshot().current_power_kw, 0.05)

        simulation.set_scale(0.0)
        simulation.apply_tick(2, at(1, 18, 15), 15)
        self.assertAlmostEqual(simulation.snapshot().current_power_kw, 0.0)

    def test_energy_is_integrated_over_each_tick(self) -> None:
        simulation = StreetlightsSimulation(nominal_power_kw=0.1)

        simulation.apply_tick(1, at(10, 21, 30), 15)
        simulation.apply_tick(2, at(10, 21, 45), 15)

        snapshot = simulation.snapshot()
        self.assertAlmostEqual(snapshot.energy_tick_kwh, 0.025)
        self.assertAlmostEqual(snapshot.total_energy_kwh, 0.05)

    def test_expected_power_looks_at_the_next_tick(self) -> None:
        simulation = StreetlightsSimulation(
            nominal_power_kw=0.2,
            scale=0.5,
        )

        # 16:30 is before the winter window, but the next tick at 16:45 is on.
        simulation.apply_tick(1, at(1, 16, 30), 15)
        snapshot = simulation.snapshot()
        self.assertEqual(snapshot.current_power_kw, 0.0)
        self.assertAlmostEqual(snapshot.expected_power_kw, 0.1)

        # 08:00 is still on, but the next tick at 08:15 is after switch-off.
        simulation.apply_tick(2, at(1, 8, 0), 15)
        snapshot = simulation.snapshot()
        self.assertAlmostEqual(snapshot.current_power_kw, 0.1)
        self.assertEqual(snapshot.expected_power_kw, 0.0)

    def test_expected_power_uses_the_next_tick_season(self) -> None:
        simulation = StreetlightsSimulation(nominal_power_kw=0.2)
        # Spring is off at 00:05, while the winter window would still be on.
        simulation.set_schedule(Season.SPRING, 60, 120)

        # 23:50 on 28 February is still winter; the next tick at 00:05 on
        # 1 March is already spring.
        simulation.apply_tick(
            1,
            datetime(2026, 2, 28, 23, 50, tzinfo=timezone.utc),
            15,
        )

        snapshot = simulation.snapshot()
        self.assertEqual(snapshot.season, Season.WINTER)
        self.assertAlmostEqual(snapshot.current_power_kw, 0.2)
        self.assertEqual(snapshot.expected_power_kw, 0.0)

    def test_expected_power_follows_scale_changes_between_ticks(self) -> None:
        simulation = StreetlightsSimulation(nominal_power_kw=0.2)
        simulation.apply_tick(1, at(1, 18, 0), 15)

        simulation.set_scale(0.25)

        snapshot = simulation.snapshot()
        self.assertAlmostEqual(snapshot.current_power_kw, 0.2)
        self.assertAlmostEqual(snapshot.expected_power_kw, 0.05)

    def test_state_is_unknown_before_the_first_tick(self) -> None:
        simulation = StreetlightsSimulation(nominal_power_kw=0.2)

        snapshot = simulation.snapshot()
        self.assertIsNone(snapshot.season)
        self.assertIsNone(snapshot.start_minute)
        self.assertIsNone(snapshot.stop_minute)
        self.assertEqual(snapshot.expected_power_kw, 0.0)

    def test_schedule_can_cross_midnight(self) -> None:
        schedule = SeasonSchedule(22 * 60, 6 * 60)
        self.assertTrue(schedule.is_night(at(7, 23, 0)))
        self.assertTrue(schedule.is_night(at(7, 5, 59)))
        self.assertFalse(schedule.is_night(at(7, 6, 0)))
        self.assertFalse(schedule.is_night(at(7, 12, 0)))

    def test_schedule_can_be_reconfigured(self) -> None:
        simulation = StreetlightsSimulation()
        simulation.set_schedule(Season.SUMMER, 23 * 60, 2 * 60)

        simulation.apply_tick(1, at(7, 1, 0), 15)

        snapshot = simulation.snapshot()
        self.assertTrue(snapshot.is_active)
        self.assertEqual(snapshot.season, Season.SUMMER)
        self.assertEqual(snapshot.start_minute, 23 * 60)
        self.assertEqual(snapshot.stop_minute, 2 * 60)

    def test_reset_clears_counters_and_forgets_the_season(self) -> None:
        simulation = StreetlightsSimulation()
        simulation.apply_tick(1, at(10, 21, 30), 15)

        simulation.reset(scale=0.5)

        snapshot = simulation.snapshot()
        self.assertEqual(snapshot.tick, 0)
        self.assertEqual(snapshot.current_power_kw, 0.0)
        self.assertEqual(snapshot.total_energy_kwh, 0.0)
        self.assertIsNone(snapshot.season)
        self.assertEqual(snapshot.scale, 0.5)


if __name__ == "__main__":
    unittest.main()
