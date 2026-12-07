"""Deterministic tests for autonomous washing-machine scheduling."""

import unittest
from datetime import datetime, timezone

from deferrable_load import DeferrableLoad, LoadState
from deferrable_load.scheduler import WashScheduler


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 1, day, hour, minute, tzinfo=timezone.utc)


class WashSchedulerTests(unittest.TestCase):
    def test_randomizes_start_before_the_morning_deadline(self) -> None:
        scheduler = WashScheduler(random_source=lambda: 0.5)
        load = DeferrableLoad()

        scheduler.advance(load, at(1, 5), 15)
        self.assertEqual(load.state, LoadState.IDLE)
        self.assertEqual(scheduler.start_at, at(1, 5, 30))
        self.assertEqual(scheduler.deadline, at(1, 8))

        scheduler.advance(load, at(1, 5, 29), 15)
        self.assertEqual(load.state, LoadState.IDLE)
        scheduler.advance(load, at(1, 5, 30), 15)
        snapshot = load.snapshot()
        self.assertEqual(snapshot.state, LoadState.RUNNING)
        self.assertEqual(snapshot.deadline, at(1, 8))
        self.assertEqual(snapshot.cycle_elapsed_minutes, 15.0)

    def test_uses_the_afternoon_deadline_when_morning_is_infeasible(self) -> None:
        scheduler = WashScheduler(random_source=lambda: 0.0)
        load = DeferrableLoad()

        scheduler.advance(load, at(1, 8), 15)
        self.assertEqual(load.state, LoadState.IDLE)
        self.assertEqual(scheduler.deadline, at(1, 17))
        self.assertEqual(scheduler.start_at, at(1, 13, 30))

    def test_starts_immediately_when_already_inside_the_window(self) -> None:
        scheduler = WashScheduler(random_source=lambda: 0.0)
        load = DeferrableLoad()

        scheduler.advance(load, at(1, 6), 15)
        snapshot = load.snapshot()
        self.assertEqual(snapshot.state, LoadState.RUNNING)
        self.assertEqual(snapshot.deadline, at(1, 8))
        self.assertEqual(snapshot.cycle_elapsed_minutes, 15.0)

    def test_moves_to_the_next_day_when_todays_targets_are_infeasible(self) -> None:
        scheduler = WashScheduler(random_source=lambda: 0.5)
        load = DeferrableLoad()

        scheduler.advance(load, at(1, 18), 15)
        self.assertEqual(scheduler.deadline, at(2, 8))
        self.assertEqual(scheduler.start_at, at(2, 5, 30))


if __name__ == "__main__":
    unittest.main()
