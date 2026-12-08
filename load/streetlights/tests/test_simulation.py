from __future__ import annotations

import unittest
from datetime import datetime, timezone

from src.simulation import (
    DEFAULT_SCHEDULES,
    Season,
    SeasonSchedule,
    StreetlightsSimulation,
)


def at(month: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, month, 1, hour, minute, tzinfo=timezone.utc)


class SeasonTest(unittest.TestCase):
    def test_parse_rejects_booleans(self) -> None:
        with self.assertRaises(ValueError):
            Season.parse(True)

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
        simulation = StreetlightsSimulation(nominal_power_kw=-0.1)

        simulation.apply_tick(1, at(10, 21, 30), 15)
        self.assertAlmostEqual(simulation.snapshot().current_power_kw, -0.1)
        self.assertTrue(simulation.snapshot().is_active)
        self.assertEqual(simulation.snapshot().season, Season.AUTUMN)

        simulation.apply_tick(2, at(10, 8, 0), 15)
        self.assertAlmostEqual(simulation.snapshot().current_power_kw, 0.0)
        self.assertFalse(simulation.snapshot().is_active)

    def test_scale_dims_the_group(self) -> None:
        simulation = StreetlightsSimulation(
            nominal_power_kw=-0.2,
            scale=0.25,
        )

        simulation.apply_tick(1, at(1, 18, 0), 15)
        self.assertAlmostEqual(simulation.snapshot().current_power_kw, -0.05)

        simulation.set_scale(0.0)
        simulation.apply_tick(2, at(1, 18, 15), 15)
        self.assertAlmostEqual(simulation.snapshot().current_power_kw, 0.0)

    def test_energy_is_integrated_over_each_tick(self) -> None:
        simulation = StreetlightsSimulation(nominal_power_kw=-0.1)

        simulation.apply_tick(1, at(10, 21, 30), 15)
        simulation.apply_tick(2, at(10, 21, 45), 15)

        snapshot = simulation.snapshot()
        self.assertAlmostEqual(snapshot.energy_tick_kwh, 0.025)
        self.assertAlmostEqual(snapshot.total_energy_kwh, 0.05)

    def test_expected_power_looks_at_the_next_tick(self) -> None:
        simulation = StreetlightsSimulation(
            nominal_power_kw=-0.2,
            scale=0.5,
        )

        # 16:30 starts before the winter window (16:40), so only 5 of the
        # 15 minutes are lit; the next tick at 16:45 is fully on.
        simulation.apply_tick(1, at(1, 16, 30), 15)
        snapshot = simulation.snapshot()
        self.assertAlmostEqual(snapshot.current_power_kw, -0.1 * 5 / 15)
        self.assertAlmostEqual(snapshot.expected_power_kw, -0.1)

        # 08:00 is lit until switch-off at 08:10, the next tick is after it.
        simulation.apply_tick(2, at(1, 8, 0), 15)
        snapshot = simulation.snapshot()
        self.assertAlmostEqual(snapshot.current_power_kw, -0.1 * 10 / 15)
        self.assertEqual(snapshot.expected_power_kw, 0.0)

    def test_expected_power_uses_the_next_tick_season(self) -> None:
        simulation = StreetlightsSimulation(nominal_power_kw=-0.2)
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
        # 23:50-00:00 is still winter, 00:00-00:05 is already spring and off.
        self.assertAlmostEqual(snapshot.current_power_kw, -0.2 * 10 / 15)
        self.assertEqual(snapshot.expected_power_kw, 0.0)

    def test_expected_power_follows_scale_changes_between_ticks(self) -> None:
        simulation = StreetlightsSimulation(nominal_power_kw=-0.2)
        simulation.apply_tick(1, at(1, 18, 0), 15)

        simulation.set_scale(0.25)

        snapshot = simulation.snapshot()
        self.assertAlmostEqual(snapshot.current_power_kw, -0.2)
        self.assertAlmostEqual(snapshot.expected_power_kw, -0.05)

    def test_state_is_unknown_before_the_first_tick(self) -> None:
        simulation = StreetlightsSimulation(nominal_power_kw=-0.2)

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

    def test_replayed_tick_is_counted_once(self) -> None:
        simulation = StreetlightsSimulation(nominal_power_kw=-0.1)

        simulation.apply_tick(5, at(10, 21, 30), 15)
        energy_after_first = simulation.snapshot().total_energy_kwh
        simulation.apply_tick(5, at(10, 21, 30), 15)

        snapshot = simulation.snapshot()
        self.assertEqual(snapshot.tick, 5)
        self.assertAlmostEqual(snapshot.total_energy_kwh, energy_after_first)

    def test_backwards_time_starts_a_new_run(self) -> None:
        simulation = StreetlightsSimulation(nominal_power_kw=-0.1)

        simulation.apply_tick(10, at(10, 21, 30), 15)
        simulation.apply_tick(1, at(10, 20, 0), 15)

        snapshot = simulation.snapshot()
        self.assertEqual(snapshot.tick, 1)
        self.assertAlmostEqual(snapshot.total_energy_kwh, 0.025)

    def test_tick_counts_only_the_lit_minutes(self) -> None:
        simulation = StreetlightsSimulation(nominal_power_kw=-0.3)

        # Summer switch-on is 21:25, so 21:20-21:35 is lit for 10 minutes.
        simulation.apply_tick(1, at(7, 21, 20), 15)

        snapshot = simulation.snapshot()
        self.assertAlmostEqual(snapshot.energy_tick_kwh, 0.3 * 10 / 60)
        self.assertAlmostEqual(snapshot.current_power_kw, -0.3 * 10 / 15)
        self.assertAlmostEqual(snapshot.expected_power_kw, -0.3)

    def test_tick_across_midnight_uses_each_seasons_schedule(self) -> None:
        simulation = StreetlightsSimulation(nominal_power_kw=-0.2)
        # Spring is only lit from 01:00 to 02:00 in this test.
        simulation.set_schedule(Season.SPRING, 60, 120)

        # 23:55-00:10 on 28 February crosses into 1 March: winter is lit
        # until midnight, spring is not lit afterwards.
        simulation.apply_tick(
            1,
            datetime(2026, 2, 28, 23, 55, tzinfo=timezone.utc),
            15,
        )

        snapshot = simulation.snapshot()
        self.assertEqual(snapshot.season, Season.WINTER)
        self.assertAlmostEqual(snapshot.energy_tick_kwh, 0.2 * 5 / 60)

    def test_expected_power_averages_a_partial_tick(self) -> None:
        simulation = StreetlightsSimulation(nominal_power_kw=-0.2)

        # The next tick (08:05-08:20) is lit for 5 minutes until 08:10.
        simulation.apply_tick(1, at(1, 7, 50), 15)

        self.assertAlmostEqual(simulation.snapshot().expected_power_kw, -0.2 * 5 / 15)

    def test_invalid_tick_arguments_are_rejected(self) -> None:
        invalid_ticks = (
            (-1, at(1, 18, 0), 15),
            (True, at(1, 18, 0), 15),
            (1, "2026-01-01T18:00:00Z", 15),
            (1, at(1, 18, 0), 0),
            (1, at(1, 18, 0), float("nan")),
            (1, at(1, 18, 0), float("inf")),
            (1, at(1, 18, 0), "not-a-number"),
        )
        for tick, moment, minutes in invalid_ticks:
            with self.subTest(tick=tick, moment=moment, minutes=minutes):
                simulation = StreetlightsSimulation()
                with self.assertRaises(ValueError):
                    simulation.apply_tick(tick, moment, minutes)

    def test_nominal_power_must_be_negative_and_scale_must_be_finite(self) -> None:
        for nominal_power in (float("inf"), 0.0, 0.2):
            with self.subTest(nominal_power=nominal_power):
                with self.assertRaises(ValueError):
                    StreetlightsSimulation(nominal_power_kw=nominal_power)
        with self.assertRaises(ValueError):
            StreetlightsSimulation(scale=float("nan"))

    def test_partial_schedule_mapping_keeps_the_defaults(self) -> None:
        summer_only = {Season.SUMMER: SeasonSchedule(23 * 60, 2 * 60)}
        simulation = StreetlightsSimulation(schedules=summer_only)

        simulation.apply_tick(1, at(1, 18, 0), 15)

        snapshot = simulation.snapshot()
        self.assertEqual(snapshot.season, Season.WINTER)
        self.assertEqual(
            snapshot.start_minute,
            DEFAULT_SCHEDULES[Season.WINTER].start_minute,
        )

    def test_schedule_overlap_can_cross_midnight(self) -> None:
        schedule = SeasonSchedule(22 * 60, 6 * 60)

        overlap = schedule.overlap_seconds(at(7, 5, 50), at(7, 6, 10))

        self.assertAlmostEqual(overlap, 10 * 60)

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
