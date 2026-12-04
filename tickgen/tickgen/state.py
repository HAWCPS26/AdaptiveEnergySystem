"""Transport-independent tick generation and timing behavior."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum, auto

from .constants import DEFAULT_SIMULATED_TICK_SECONDS, UINT64_MAX
from .time_utils import as_utc


class StateErrorKind(Enum):
    INVALID_TICK_COUNT = auto()
    INVALID_TICK_INTERVAL = auto()
    INVALID_SIMULATED_TICK_SECONDS = auto()
    ALREADY_RUNNING = auto()
    NOT_RUNNING = auto()
    NO_ACTIVE_RUN = auto()
    RUN_ALREADY_CONFIGURED = auto()
    TICK_OVERFLOW = auto()


class StateError(ValueError):
    """A rejected tick-generator operation."""

    def __init__(self, kind: StateErrorKind, message: str) -> None:
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True, slots=True)
class TickSnapshot:
    """A consistent snapshot of the generator state."""

    tick: int
    simulation_time: datetime
    running: bool
    remaining_ticks: int
    start_time: datetime
    tick_interval: float
    simulated_tick_seconds: float
    time_since_last_tick: float | None


class TickState:
    """Simulation state whose time-based advancement is driven by the server."""

    def __init__(self, start_time: datetime, tick_interval: float, simulated_tick_seconds: float = DEFAULT_SIMULATED_TICK_SECONDS) -> None:
        self._validate_interval(tick_interval)
        self._validate_simulated_tick_seconds(simulated_tick_seconds)
        self.tick = 0
        self.start_time = as_utc(start_time)
        self.running = False
        self.remaining_ticks = 0
        self.tick_interval = tick_interval
        self.simulated_tick_seconds = simulated_tick_seconds
        self.tick_in_progress = False
        self.last_tick_wall_time: float | None = None

    def snapshot(self, now: float | None = None) -> TickSnapshot:
        if now is None:
            now = time.monotonic()
        elapsed = (
            None
            if self.last_tick_wall_time is None
            else max(0.0, now - self.last_tick_wall_time)
        )
        return TickSnapshot(
            tick=self.tick,
            simulation_time=self._simulation_time(),
            running=self.running,
            remaining_ticks=self.remaining_ticks,
            start_time=self.start_time,
            tick_interval=self.tick_interval,
            simulated_tick_seconds=self.simulated_tick_seconds,
            time_since_last_tick=elapsed,
        )

    def start(self, ticks: int, now: float | None = None) -> None:
        """Emit the first tick immediately and configure a finite run."""
        if ticks == 0:
            raise StateError(
                StateErrorKind.INVALID_TICK_COUNT,
                "the tick count must be greater than zero",
            )
        if self.running:
            raise StateError(
                StateErrorKind.ALREADY_RUNNING,
                "the generator is already running",
            )
        if self.tick_in_progress:
            raise StateError(
                StateErrorKind.RUN_ALREADY_CONFIGURED,
                "a run is already configured; resume it or reset the generator",
            )
        if self.tick >= UINT64_MAX:
            raise StateError(
                StateErrorKind.TICK_OVERFLOW,
                "the tick counter overflowed",
            )
        if now is None:
            now = time.monotonic()

        self.tick += 1
        self.remaining_ticks = ticks
        self.running = True
        self.tick_in_progress = True
        self.last_tick_wall_time = now

    def pause(self) -> None:
        if not self.running:
            raise StateError(
                StateErrorKind.NOT_RUNNING,
                "the generator is not running",
            )
        self.running = False

    def resume(self) -> None:
        if self.running:
            raise StateError(
                StateErrorKind.ALREADY_RUNNING,
                "the generator is already running",
            )
        if not self.tick_in_progress or self.remaining_ticks == 0:
            raise StateError(
                StateErrorKind.NO_ACTIVE_RUN,
                "there is no paused run to resume",
            )
        self.running = True

    def reset(self, start_time: datetime) -> None:
        self.tick = 0
        self.start_time = as_utc(start_time)
        self.running = False
        self.remaining_ticks = 0
        self.tick_in_progress = False
        self.last_tick_wall_time = None

    def set_tick_interval(self, interval: float) -> None:
        self._validate_interval(interval)
        self.tick_interval = interval

    def advance(self, now: float | None = None) -> bool:
        """Emit the next tick, or finish after the final tick interval."""
        if not self.running:
            return False
        if now is None:
            now = time.monotonic()

        if self.remaining_ticks > 1:
            self.remaining_ticks -= 1
            self.tick += 1
            self.last_tick_wall_time = now
        else:
            self.remaining_ticks = 0
            self.running = False
            self.tick_in_progress = False
        return True

    def time_since_last_tick_ms(self) -> float:
        elapsed = self.snapshot().time_since_last_tick
        return 0.0 if elapsed is None else elapsed * 1_000.0

    def _simulation_time(self) -> datetime:
        seconds = max(0, self.tick - 1) * self.simulated_tick_seconds
        try:
            return self.start_time + timedelta(seconds=seconds)
        except OverflowError:
            return datetime.max.replace(tzinfo=timezone.utc)

    @staticmethod
    def _validate_interval(interval: float) -> None:
        if not math.isfinite(interval) or interval <= 0.0:
            raise StateError(
                StateErrorKind.INVALID_TICK_INTERVAL,
                "the tick interval must be finite and greater than zero",
            )

    @staticmethod
    def _validate_simulated_tick_seconds(seconds: float) -> None:
        if not math.isfinite(seconds) or seconds <= 0.0:
            raise StateError(
                StateErrorKind.INVALID_SIMULATED_TICK_SECONDS,
                "the simulated tick duration must be finite and greater than zero",
            )