"""Autonomous scheduling for the washing machine."""

from __future__ import annotations

import random
from collections.abc import Callable
from datetime import datetime, time, timedelta

from .model import DeferrableLoad, LoadState
from .profile import CYCLE_DURATION_MINUTES

TARGET_HOURS = (8, 17)
START_WINDOW = timedelta(hours=2)


class WashScheduler:
    """Start cycles at randomized times that still meet an 08:00/17:00 deadline."""

    def __init__(self, random_source: Callable[[], float] = random.random) -> None:
        self.random_source = random_source
        self.start_at: datetime | None = None
        self.deadline: datetime | None = None

    def clear(self) -> None:
        self.start_at = None
        self.deadline = None

    def advance(self, load: DeferrableLoad, now: datetime, tick_minutes: int) -> None:
        """Start a scheduled cycle when due, then advance the appliance."""
        if load.state not in (LoadState.RUNNING, LoadState.PAUSED):
            if self.start_at is None:
                self._schedule(now)
            if self.start_at is not None and self.start_at <= now:
                load.set_deadline(self.deadline)
                load.start()
                self.clear()
        load.on_tick(now, tick_minutes)

    def _schedule(self, now: datetime) -> None:
        cycle_duration = timedelta(minutes=CYCLE_DURATION_MINUTES)
        candidates = []
        for day_offset in range(2):
            day = now.date() + timedelta(days=day_offset)
            for hour in TARGET_HOURS:
                deadline = datetime.combine(
                    day,
                    time(hour=hour),
                    tzinfo=now.tzinfo,
                )
                if deadline - cycle_duration >= now:
                    candidates.append(deadline)

        self.deadline = min(candidates)
        latest_start = self.deadline - cycle_duration
        earliest_start = latest_start - START_WINDOW
        jitter = START_WINDOW * self.random_source()
        self.start_at = max(now, earliest_start + jitter)
