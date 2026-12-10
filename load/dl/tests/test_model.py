"""Unit tests for transport-independent washing-machine behavior."""

import unittest
from datetime import datetime, timedelta, timezone

from deferrable_load import DeferrableLoad, LoadError, LoadErrorKind, LoadState


def at(hour: int, minute: int) -> datetime:
    return datetime(2026, 1, 1, hour, minute, tzinfo=timezone.utc)


def load_with_deadline() -> DeferrableLoad:
    load = DeferrableLoad()
    load.set_deadline(at(10, 0))
    return load


def run_six_ticks(load: DeferrableLoad) -> None:
    for tick in range(6):
        load.on_tick(at(8, 0) + timedelta(minutes=tick * 15), 15)


class DeferrableLoadTests(unittest.TestCase):
    def test_start_requires_a_deadline(self) -> None:
        load = DeferrableLoad()
        with self.assertRaises(LoadError) as caught:
            load.start()
        self.assertEqual(caught.exception.kind, LoadErrorKind.NO_DEADLINE)

        load.set_deadline(at(10, 0))
        load.start()
        self.assertEqual(load.state, LoadState.RUNNING)

    def test_follows_the_wash_profile_and_completes(self) -> None:
        load = load_with_deadline()
        load.start()
        expected_power = (-0.73333332, -2.0, -0.2, -0.2, -0.36666668)
        expected_next_power = (-2.0, -0.2, -0.2, -0.36666668, -0.45)
        for tick, (expected, expected_next) in enumerate(
            zip(expected_power, expected_next_power, strict=True)
        ):
            with self.subTest(tick=tick):
                load.on_tick(at(8, 0) + timedelta(minutes=tick * 15), 15)
                snapshot = load.snapshot()
                self.assertAlmostEqual(snapshot.current_power_kw, expected, 5)
                self.assertAlmostEqual(snapshot.expected_power_kw, expected_next, 5)

        load.on_tick(at(9, 15), 15)
        snapshot = load.snapshot()
        self.assertEqual(snapshot.state, LoadState.DONE)
        self.assertEqual(snapshot.phase, "Done")
        self.assertAlmostEqual(snapshot.energy_delivered_kwh, 0.9875)
        self.assertEqual(snapshot.cycle_elapsed_minutes, 90.0)
        self.assertEqual(snapshot.cycle_remaining_minutes, 0.0)
        self.assertAlmostEqual(snapshot.progress_percent, 100.0)
        self.assertEqual(snapshot.current_power_kw, 0.0)
        self.assertEqual(snapshot.expected_power_kw, 0.0)
        self.assertTrue(snapshot.deadline_met)
        self.assertEqual(snapshot.simulation_time, at(9, 15))

    def test_pause_freezes_progress_and_resume_continues(self) -> None:
        load = load_with_deadline()
        load.start()
        load.on_tick(at(8, 0), 15)
        energy_after_first = load.snapshot().energy_delivered_kwh
        self.assertAlmostEqual(load.snapshot().expected_power_kw, -2.0)

        load.pause()
        load.on_tick(at(8, 15), 15)
        paused = load.snapshot()
        self.assertEqual(paused.state, LoadState.PAUSED)
        self.assertEqual(paused.energy_delivered_kwh, energy_after_first)
        self.assertEqual(paused.cycle_elapsed_minutes, 15.0)
        self.assertEqual(paused.current_power_kw, 0.0)
        self.assertEqual(paused.expected_power_kw, 0.0)

        load.resume()
        self.assertAlmostEqual(load.snapshot().expected_power_kw, -2.0)
        load.on_tick(at(8, 30), 15)
        resumed = load.snapshot()
        self.assertEqual(resumed.state, LoadState.RUNNING)
        self.assertGreater(resumed.energy_delivered_kwh, energy_after_first)
        self.assertEqual(resumed.cycle_elapsed_minutes, 30.0)

    def test_expected_power_uses_the_latest_tick_duration(self) -> None:
        load = load_with_deadline()
        load.start()
        load.on_tick(at(8, 0), 30)
        load.on_tick(at(8, 30), 30)

        snapshot = load.snapshot()
        self.assertAlmostEqual(snapshot.current_power_kw, -0.2)
        self.assertAlmostEqual(snapshot.expected_power_kw, -12.25 / 30.0)

    def test_scale_multiplies_power_outputs(self) -> None:
        load = load_with_deadline()
        load.set_scale(100)
        load.start()
        self.assertAlmostEqual(load.snapshot().expected_power_kw, -73.333332, 5)

        load.on_tick(at(8, 0), 15)
        snapshot = load.snapshot()
        self.assertEqual(snapshot.scale, 100)
        self.assertAlmostEqual(snapshot.current_power_kw, -73.333332, 5)
        self.assertAlmostEqual(snapshot.expected_power_kw, -200.0)

    def test_stop_discards_progress_and_allows_a_new_start(self) -> None:
        load = load_with_deadline()
        load.start()
        load.on_tick(at(8, 0), 15)
        load.stop()

        stopped = load.snapshot()
        self.assertEqual(stopped.state, LoadState.STOPPED)
        self.assertEqual(stopped.phase, "Stopped")
        self.assertEqual(stopped.cycle_elapsed_minutes, 0.0)
        self.assertEqual(stopped.energy_delivered_kwh, 0.0)
        self.assertEqual(stopped.expected_power_kw, 0.0)

        load.start()
        self.assertEqual(load.state, LoadState.RUNNING)

    def test_reports_a_missed_deadline(self) -> None:
        load = DeferrableLoad()
        load.set_deadline(at(8, 30))
        load.start()
        run_six_ticks(load)
        self.assertEqual(load.snapshot().state, LoadState.DONE)
        self.assertFalse(load.snapshot().deadline_met)

    def test_changing_the_deadline_after_completion_rechecks_it(self) -> None:
        load = DeferrableLoad()
        load.set_deadline(at(8, 30))
        load.start()
        run_six_ticks(load)
        self.assertFalse(load.snapshot().deadline_met)

        load.set_deadline(at(9, 30))
        self.assertTrue(load.snapshot().deadline_met)

    def test_exposes_the_latest_start_time(self) -> None:
        load = DeferrableLoad()
        load.set_deadline(at(10, 0))
        self.assertEqual(load.snapshot().latest_start, at(8, 30))

    def test_rejects_invalid_control_transitions(self) -> None:
        load = load_with_deadline()
        for operation, kind in (
            (load.pause, LoadErrorKind.NOT_RUNNING),
            (load.resume, LoadErrorKind.NOT_PAUSED),
            (load.stop, LoadErrorKind.NOT_RUNNING),
        ):
            with self.subTest(operation=operation.__name__):
                with self.assertRaises(LoadError) as caught:
                    operation()
                self.assertEqual(caught.exception.kind, kind)

        load.start()
        with self.assertRaises(LoadError) as caught:
            load.start()
        self.assertEqual(caught.exception.kind, LoadErrorKind.ALREADY_RUNNING)
        with self.assertRaises(LoadError):
            load.resume()

        load.pause()
        with self.assertRaises(LoadError):
            load.start()
        with self.assertRaises(LoadError):
            load.pause()


if __name__ == "__main__":
    unittest.main()
