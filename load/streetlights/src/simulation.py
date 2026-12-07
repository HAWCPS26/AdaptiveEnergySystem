"""Aggregate simulation of a group of streetlights."""

from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import IntEnum


class Season(IntEnum):
    """Season used to select the streetlights' switching schedule."""

    SPRING = 0
    SUMMER = 1
    AUTUMN = 2
    WINTER = 3

    @classmethod
    def parse(cls, value: "str | int | Season") -> "Season":
        """Accept an enum value, a number or a season name."""
        if isinstance(value, cls):
            return value
        if isinstance(value, str):
            try:
                return cls[value.strip().upper()]
            except KeyError as exc:
                raise ValueError(f"Unknown season {value!r}") from exc
        try:
            return cls(int(value))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid season {value!r}") from exc

    @classmethod
    def from_datetime(cls, moment: datetime) -> "Season":
        """Return the meteorological season for a TickGen timestamp."""
        month = moment.month
        if month in (12, 1, 2):
            return cls.WINTER
        if month in (3, 4, 5):
            return cls.SPRING
        if month in (6, 7, 8):
            return cls.SUMMER
        return cls.AUTUMN


@dataclass(frozen=True)
class SeasonSchedule:
    """Daily switching window for one season.

    ``start_minute`` and ``stop_minute`` are minutes after midnight.  A window
    such as 22:00-06:00 crosses midnight, so ``start_minute > stop_minute``.
    """

    start_minute: int
    stop_minute: int

    def __post_init__(self) -> None:
        if not 0 <= self.start_minute < 24 * 60:
            raise ValueError("start_minute must be within one day")
        if not 0 <= self.stop_minute < 24 * 60:
            raise ValueError("stop_minute must be within one day")
        if self.start_minute == self.stop_minute:
            raise ValueError("start_minute and stop_minute must differ")

    def is_night(self, moment: datetime) -> bool:
        """Return whether ``moment`` falls inside this lighting window."""
        minute = moment.hour * 60 + moment.minute
        if self.start_minute < self.stop_minute:
            return self.start_minute <= minute < self.stop_minute
        return minute >= self.start_minute or minute < self.stop_minute


# Realistic nightly lighting windows for HH according to Claude :)
DEFAULT_SCHEDULES: dict[Season, SeasonSchedule] = {
    Season.SPRING: SeasonSchedule(20 * 60,      6 * 60 + 5),   # 20:00 -> 06:05 (10h 05min)
    Season.SUMMER: SeasonSchedule(21 * 60 + 25, 5 * 60 + 25),  # 21:25 -> 05:25 (8h 00min)
    Season.AUTUMN: SeasonSchedule(18 * 60,      7 * 60 + 30),  # 18:00 -> 07:30 (13h 30min)
    Season.WINTER: SeasonSchedule(16 * 60 + 40, 8 * 60 + 10),  # 16:40 -> 08:10 (15h 30min)
}


@dataclass(frozen=True)
class StreetlightsSnapshot:
    """Immutable view of the simulation state for the OPC UA layer."""

    nominal_power_kw: float
    current_power_kw: float
    expected_power_kw: float
    is_active: bool
    scale: float
    season: Season | None
    start_minute: int | None
    stop_minute: int | None
    energy_tick_kwh: float
    total_energy_kwh: float
    simulation_time: datetime | None
    tick_minutes: float | None
    tick: int
    tickgen_connected: bool


class StreetlightsSimulation:
    """Aggregate model of a group of dimmable streetlights.

    The group's target power is ``nominal_power_kw * scale`` while the
    simulated time is inside the lighting window of the season derived from
    TickGen's timestamp, and zero otherwise.  The group switches on and off
    instantly, so its actual power always equals the target power.
    """

    def __init__(
        self,
        nominal_power_kw: float = 5717.0,
        scale: float = 1.0,
        schedules: dict[Season, SeasonSchedule] | None = None,
    ) -> None:
        if nominal_power_kw <= 0.0:
            raise ValueError("nominal_power_kw must be greater than zero")
        if not 0.0 <= scale <= 1.0:
            raise ValueError("scale must be between 0 and 1")

        self._nominal_power_kw = float(nominal_power_kw)
        self._scale = float(scale)
        self._schedules = dict(schedules or DEFAULT_SCHEDULES)

        self._current_power_kw = 0.0
        self._energy_tick_kwh = 0.0
        self._total_energy_kwh = 0.0
        self._simulation_time: datetime | None = None
        self._tick_minutes: float | None = None
        self._season: Season | None = None
        self._tick = 0
        self._tickgen_connected = False

    def snapshot(self) -> StreetlightsSnapshot:
        """Return a consistent copy of the current state."""
        schedule = (
            self._schedules[self._season] if self._season is not None else None
        )
        return StreetlightsSnapshot(
            nominal_power_kw=self._nominal_power_kw,
            current_power_kw=self._current_power_kw,
            expected_power_kw=self._expected_power_kw(),
            is_active=self._current_power_kw > 1e-9,
            scale=self._scale,
            season=self._season,
            start_minute=schedule.start_minute if schedule else None,
            stop_minute=schedule.stop_minute if schedule else None,
            energy_tick_kwh=self._energy_tick_kwh,
            total_energy_kwh=self._total_energy_kwh,
            simulation_time=self._simulation_time,
            tick_minutes=self._tick_minutes,
            tick=self._tick,
            tickgen_connected=self._tickgen_connected,
        )

    def _expected_power_kw(self) -> float:
        """Power expected for the tick following the latest processed one.

        Before the first tick the simulated clock is unknown, so no meaningful
        expectation can be published.  After a tick, the next tick starts at
        the previous start plus the tick duration, which lets the aggregator see
        a switch-on or switch-off one tick in advance.  The season is derived
        from that next timestamp so a season change at a month boundary is
        reflected too.
        """
        if self._simulation_time is None or self._tick_minutes is None:
            return 0.0
        next_tick = self._simulation_time + timedelta(minutes=self._tick_minutes)
        season = Season.from_datetime(next_tick)
        if self._schedules[season].is_night(next_tick):
            return self._nominal_power_kw * self._scale
        return 0.0

    def set_scale(self, scale: float) -> None:
        """Set the dimming factor (0 = off, 1 = full nominal power)."""
        value = float(scale)
        if not 0.0 <= value <= 1.0:
            raise ValueError("scale must be between 0 and 1")
        self._scale = value

    def set_schedule(self, season: int | str | Season, start_minute: int, stop_minute: int) -> None:
        """Replace the daily switching window of one season."""
        parsed_season = Season.parse(season)
        self._schedules[parsed_season] = SeasonSchedule(
            start_minute=int(start_minute),
            stop_minute=int(stop_minute),
        )

    def set_tickgen_connected(self, connected: bool) -> None:
        """Record whether the tick bridge currently has a TickGen session."""
        self._tickgen_connected = bool(connected)

    def reset(self, scale: float | None = None) -> None:
        """Clear counters and optionally replace the scale."""
        if scale is not None:
            self.set_scale(scale)

        self._current_power_kw = 0.0
        self._energy_tick_kwh = 0.0
        self._total_energy_kwh = 0.0
        self._simulation_time = None
        self._tick_minutes = None
        self._season = None
        self._tick = 0

    def apply_tick(self, tick: int, simulation_time: datetime, tick_minutes: float) -> None:
        """Advance the streetlight group by one TickGen tick.

        ``simulation_time`` is the simulated time at the start of the tick and
        ``tick_minutes`` is the simulated duration of the tick.  The season is
        derived from ``simulation_time``; there is no separately configured
        season.
        """
        if int(tick) < 0:
            raise ValueError("tick must not be negative")
        if tick_minutes <= 0.0:
            raise ValueError("tick_minutes must be greater than zero")

        season = Season.from_datetime(simulation_time)
        schedule = self._schedules[season]
        self._current_power_kw = (
            self._nominal_power_kw * self._scale if schedule.is_night(simulation_time) else 0.0
        )

        self._energy_tick_kwh = self._current_power_kw * (float(tick_minutes) / 60.0)
        self._total_energy_kwh += self._energy_tick_kwh
        self._simulation_time = simulation_time
        self._tick_minutes = float(tick_minutes)
        self._season = season
        self._tick = int(tick)
