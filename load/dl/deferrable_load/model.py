"""Transport-independent state and controls for the washing machine."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum, auto

from . import profile

COMPLETION_EPSILON_MINUTES = 1e-6
DEFAULT_TICK_MINUTES = 15.0


class LoadState(str, Enum):
    IDLE = "Idle"
    RUNNING = "Running"
    PAUSED = "Paused"
    DONE = "Done"
    STOPPED = "Stopped"


class LoadErrorKind(Enum):
    ALREADY_RUNNING = auto()
    NOT_RUNNING = auto()
    NOT_PAUSED = auto()
    NO_DEADLINE = auto()


class LoadError(ValueError):
    """A rejected washing-machine control operation."""

    def __init__(self, kind: LoadErrorKind, message: str) -> None:
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True, slots=True)
class LoadSnapshot:
    state: LoadState
    phase: str
    deadline: datetime | None
    latest_start: datetime | None
    deadline_met: bool
    cycle_duration_minutes: int
    cycle_elapsed_minutes: float
    cycle_remaining_minutes: float
    progress_percent: float
    scale: int
    current_power_kw: float
    expected_power_kw: float
    energy_delivered_kwh: float
    cycle_energy_kwh: float
    simulation_time: datetime | None
    tickgen_connected: bool


class DeferrableLoad:
    """An externally controlled washing machine.

    The appliance never decides when to run. A controller sets a deadline,
    starts the cycle, and may pause, resume, or stop it over OPC UA.
    """

    def __init__(self) -> None:
        self._state = LoadState.IDLE
        self._deadline: datetime | None = None
        self._cycle_elapsed_minutes = 0.0
        self._energy_delivered_kwh = 0.0
        self._current_power_kw = 0.0
        self._scale = 1
        self._tick_minutes = DEFAULT_TICK_MINUTES
        self._last_phase = profile.PHASES[0].name
        self._completed_at: datetime | None = None
        self._deadline_met = False
        self._last_simulation_time: datetime | None = None
        self._tickgen_connected = False

    @property
    def state(self) -> LoadState:
        return self._state

    @property
    def last_simulation_time(self) -> datetime | None:
        return self._last_simulation_time

    @property
    def scale(self) -> int:
        return self._scale

    def snapshot(self) -> LoadSnapshot:
        duration = float(profile.CYCLE_DURATION_MINUTES)
        return LoadSnapshot(
            state=self._state,
            phase=self._phase_name(),
            deadline=self._deadline,
            latest_start=(
                self._deadline - timedelta(minutes=profile.CYCLE_DURATION_MINUTES)
                if self._deadline is not None
                else None
            ),
            deadline_met=self._deadline_met,
            cycle_duration_minutes=profile.CYCLE_DURATION_MINUTES,
            cycle_elapsed_minutes=self._cycle_elapsed_minutes,
            cycle_remaining_minutes=max(
                duration - self._cycle_elapsed_minutes,
                0.0,
            ),
            progress_percent=min(
                max(self._cycle_elapsed_minutes / duration * 100.0, 0.0),
                100.0,
            ),
            scale=self._scale,
            # The aggregator sums signed power: generation is positive and
            # consumption is negative. The profile is a positive magnitude,
            # and the energy meter also stays a positive magnitude.
            current_power_kw=-self._current_power_kw * self._scale,
            expected_power_kw=-self._expected_power_kw() * self._scale,
            energy_delivered_kwh=self._energy_delivered_kwh,
            cycle_energy_kwh=profile.cycle_energy_kwh(),
            simulation_time=self._last_simulation_time,
            tickgen_connected=self._tickgen_connected,
        )

    def set_tickgen_connected(self, connected: bool) -> None:
        self._tickgen_connected = connected

    def set_scale(self, scale: int) -> None:
        """Set the multiplier applied to the reported power magnitudes."""
        self._scale = scale

    def set_deadline(self, deadline: datetime) -> None:
        """Set the simulation time by which the cycle must finish."""
        self._deadline = _as_utc(deadline)
        self._refresh_deadline_met()

    def start(self) -> None:
        """Start a new cycle; a deadline must be configured first."""
        if self._state in (LoadState.RUNNING, LoadState.PAUSED):
            raise LoadError(
                LoadErrorKind.ALREADY_RUNNING,
                "a cycle is already running or paused",
            )
        if self._deadline is None:
            raise LoadError(
                LoadErrorKind.NO_DEADLINE,
                "set a deadline before starting the cycle",
            )
        self._state = LoadState.RUNNING
        self._cycle_elapsed_minutes = 0.0
        self._energy_delivered_kwh = 0.0
        self._current_power_kw = 0.0
        self._last_phase = profile.PHASES[0].name
        self._completed_at = None
        self._deadline_met = False

    def pause(self) -> None:
        """Pause a running cycle without losing progress."""
        if self._state != LoadState.RUNNING:
            raise LoadError(LoadErrorKind.NOT_RUNNING, "no cycle is running")
        self._state = LoadState.PAUSED
        self._current_power_kw = 0.0

    def resume(self) -> None:
        """Resume a paused cycle."""
        if self._state != LoadState.PAUSED:
            raise LoadError(LoadErrorKind.NOT_PAUSED, "the cycle is not paused")
        self._state = LoadState.RUNNING

    def stop(self) -> None:
        """Stop a running or paused cycle and discard its progress."""
        if self._state not in (LoadState.RUNNING, LoadState.PAUSED):
            raise LoadError(LoadErrorKind.NOT_RUNNING, "no cycle is running")
        self._state = LoadState.STOPPED
        self._cycle_elapsed_minutes = 0.0
        self._energy_delivered_kwh = 0.0
        self._current_power_kw = 0.0
        self._last_phase = profile.PHASES[0].name
        self._completed_at = None
        self._deadline_met = False

    def on_tick(self, now: datetime, tick_minutes: int) -> None:
        """Advance the appliance by one simulation tick."""
        now = _as_utc(now)
        self._last_simulation_time = now
        self._tick_minutes = float(tick_minutes)
        if self._state != LoadState.RUNNING:
            self._current_power_kw = 0.0
            return

        duration = float(profile.CYCLE_DURATION_MINUTES)
        advance = min(
            float(tick_minutes),
            max(duration - self._cycle_elapsed_minutes, 0.0),
        )
        if advance <= 0.0:
            self._current_power_kw = 0.0
            return

        tick_energy = profile.tick(self._cycle_elapsed_minutes, advance)
        self._cycle_elapsed_minutes += advance
        self._energy_delivered_kwh += tick_energy.energy_kwh
        self._current_power_kw = tick_energy.average_power_kw
        self._last_phase = tick_energy.phase

        if self._cycle_elapsed_minutes >= duration - COMPLETION_EPSILON_MINUTES:
            self._cycle_elapsed_minutes = duration
            self._state = LoadState.DONE
            self._current_power_kw = 0.0
            self._completed_at = now + timedelta(seconds=round(advance * 60.0))
            self._refresh_deadline_met()

    def _expected_power_kw(self) -> float:
        if self._state != LoadState.RUNNING:
            return 0.0
        next_tick = profile.tick(self._cycle_elapsed_minutes, self._tick_minutes)
        return next_tick.average_power_kw

    def _refresh_deadline_met(self) -> None:
        self._deadline_met = (
            self._state == LoadState.DONE
            and self._deadline is not None
            and self._completed_at is not None
            and self._completed_at <= self._deadline
        )

    def _phase_name(self) -> str:
        if self._state in (LoadState.RUNNING, LoadState.PAUSED):
            return self._last_phase
        return self._state.value


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
