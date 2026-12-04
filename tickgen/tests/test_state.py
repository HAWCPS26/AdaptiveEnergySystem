"""Unit tests for transport-independent tick behavior."""

import math
import unittest
from datetime import datetime, timedelta, timezone

from tickgen import StateError, StateErrorKind, TickState

START_TIME = datetime(2026, 1, 1, tzinfo=timezone.utc)


class TickStateTests(unittest.TestCase):
    def test_initial_state_and_simulated_time(self) -> None:
        state = TickState(START_TIME, 9.0)
        initial = state.snapshot(now=100.0)
        self.assertEqual(initial.tick, 0)
        self.assertFalse(initial.running)
        self.assertEqual(initial.remaining_ticks, 0)
        self.assertEqual(initial.simulation_time, START_TIME)
        self.assertIsNone(initial.time_since_last_tick)

        state.start(2, now=100.0)
        first = state.snapshot(now=100.0)
        self.assertEqual(first.tick, 1)
        self.assertEqual(first.remaining_ticks, 2)
        self.assertEqual(first.simulation_time, START_TIME)
        self.assertEqual(first.time_since_last_tick, 0.0)

        self.assertTrue(state.advance(now=109.0))
        second = state.snapshot(now=110.0)
        self.assertEqual(second.tick, 2)
        self.assertEqual(second.remaining_ticks, 1)
        self.assertEqual(second.simulation_time, START_TIME + timedelta(minutes=15))
        self.assertEqual(second.time_since_last_tick, 1.0)

    def test_finite_run_stops_after_final_tick_interval(self) -> None:
        state = TickState(START_TIME, 0.1)
        state.start(1)
        self.assertTrue(state.advance())
        snapshot = state.snapshot()
        self.assertFalse(snapshot.running)
        self.assertEqual(snapshot.tick, 1)
        self.assertEqual(snapshot.remaining_ticks, 0)
        self.assertFalse(state.advance())

        state.start(1)
        self.assertEqual(state.tick, 2)
        self.assertTrue(state.running)

    def test_pause_resume_and_reset(self) -> None:
        state = TickState(START_TIME, 1.0)
        state.start(2)
        state.pause()
        self.assertFalse(state.advance())
        state.resume()
        self.assertEqual(state.tick, 1)
        self.assertTrue(state.running)

        new_start = START_TIME + timedelta(days=1)
        state.reset(new_start)
        snapshot = state.snapshot()
        self.assertEqual(snapshot.tick, 0)
        self.assertEqual(snapshot.start_time, new_start)
        self.assertEqual(snapshot.simulation_time, new_start)
        self.assertIsNone(snapshot.time_since_last_tick)
        self.assertFalse(snapshot.running)

    def test_rejects_invalid_operations(self) -> None:
        state = TickState(START_TIME, 1.0)
        with self.assertRaises(StateError) as caught:
            state.start(0)
        self.assertEqual(caught.exception.kind, StateErrorKind.INVALID_TICK_COUNT)
        with self.assertRaises(StateError):
            state.resume()
        with self.assertRaises(StateError):
            state.pause()
        for interval in (0.0, -1.0, math.inf, math.nan):
            with self.assertRaises(StateError):
                state.set_tick_interval(interval)

        state.start(1)
        with self.assertRaises(StateError) as caught:
            state.start(1)
        self.assertEqual(caught.exception.kind, StateErrorKind.ALREADY_RUNNING)
        state.pause()
        with self.assertRaises(StateError) as caught:
            state.start(1)
        self.assertEqual(caught.exception.kind, StateErrorKind.RUN_ALREADY_CONFIGURED)


if __name__ == "__main__":
    unittest.main()
