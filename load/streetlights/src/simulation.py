"""Aggregate simulation of a group of streetlights."""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import IntEnum

from .constants import DEFAULT_NOMINAL_POWER_KW

_log = logging.getLogger("streetlights.simulation")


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
        if isinstance(value, bool): # bools are a subtype of int, but they are not welcomed here
            raise ValueError(f"Invalid season {value!r}")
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
        if not isinstance(moment, datetime):
            raise ValueError(
                f"expected a datetime, got {type(moment).__name__}"
            )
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

    def overlap_seconds(self, start: datetime, end: datetime) -> float:
        """Return the seconds of ``[start, end)`` inside this window.

        Both boundaries must lie within the same calendar day; callers split
        an interval at midnight so the season lookup stays unambiguous.
        """
        if end <= start:
            return 0.0

        day = start.replace(hour=0, minute=0, second=0, microsecond=0)
        if self.start_minute < self.stop_minute:
            windows = (
                (
                    day + timedelta(minutes=self.start_minute),
                    day + timedelta(minutes=self.stop_minute),
                ),
            )
        else:
            windows = (
                (day, day + timedelta(minutes=self.stop_minute)),
                (
                    day + timedelta(minutes=self.start_minute),
                    day + timedelta(days=1),
                ),
            )

        return sum(
            max(
                0.0,
                (min(end, window_end) - max(start, window_start)).total_seconds(),
            )
            for window_start, window_end in windows
        )


DEFAULT_SCHEDULES: dict[Season, SeasonSchedule] = {
    Season.SPRING: SeasonSchedule(20 * 60,      6 * 60 + 5),
    Season.SUMMER: SeasonSchedule(21 * 60 + 25, 5 * 60 + 25),
    Season.AUTUMN: SeasonSchedule(18 * 60,      7 * 60 + 30),
    Season.WINTER: SeasonSchedule(16 * 60 + 40, 8 * 60 + 10),
}


@dataclass(frozen=True)
class StreetlightsSnapshot:
    """Immutable view of the streetlight.simulation state for the OPC UA layer."""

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
    """Aggregate model of a group of dimmable streetlights."""

    def __init__(
        self,
        nominal_power_kw: float = DEFAULT_NOMINAL_POWER_KW,
        scale: float = 1.0,
        schedules: dict[Season, SeasonSchedule] | None = None,
    ) -> None:
        self._nominal_power_kw = _validate_nominal_power(nominal_power_kw)
        self._scale = _validate_scale(scale)
        self._schedules = dict(DEFAULT_SCHEDULES)
        if schedules:
            self._schedules.update(schedules)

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
            self._schedule(self._season) if self._season is not None else None
        )
        current_power_kw = self._tick_average_power_kw()
        return StreetlightsSnapshot(
            nominal_power_kw=self._nominal_power_kw,
            current_power_kw=current_power_kw,
            expected_power_kw=self._expected_power_kw(),
            is_active=abs(current_power_kw) > 1e-9,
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

    def _schedule(self, season: Season) -> SeasonSchedule:
        """Return the configured window, falling back to the default."""
        return self._schedules.get(season, DEFAULT_SCHEDULES[season])

    def _lit_minutes(self, start: datetime, end: datetime) -> float:
        """Minutes of ``[start, end)`` inside a lighting window.

        The interval is split at midnight because the season, and therefore
        the schedule, is derived from the timestamp.
        """
        total = 0.0
        cursor = start
        while cursor < end:
            midnight = cursor.replace(hour=0, minute=0, second=0, microsecond=0)
            segment_end = min(end, midnight + timedelta(days=1))
            schedule = self._schedule(Season.from_datetime(cursor))
            total += schedule.overlap_seconds(cursor, segment_end) / 60.0
            cursor = segment_end
        return total

    def _tick_average_power_kw(self) -> float:
        """Signed average power of the latest tick (negative = consumption)."""
        if (
            self._tick_minutes is None
            or self._tick_minutes <= 0.0
            or self._energy_tick_kwh == 0.0
        ):
            return 0.0
        return -self._energy_tick_kwh / (self._tick_minutes / 60.0)

    def _expected_power_kw(self) -> float:
        """Signed average power expected for the tick following the latest one.

        Before the first tick the simulated clock is unknown, so no meaningful
        expectation can be published.  After a tick, the next tick starts at
        the previous start plus the tick duration, which lets the aggregator see
        a switch-on or switch-off one tick in advance.  The season is derived
        from that next timestamp so a season change at a month boundary is
        reflected too, and partial overlap at a boundary is averaged over the
        tick.
        """
        if self._simulation_time is None or self._tick_minutes is None:
            return 0.0
        next_start = self._simulation_time + timedelta(minutes=self._tick_minutes)
        next_end = next_start + timedelta(minutes=self._tick_minutes)
        lit_minutes = self._lit_minutes(next_start, next_end)
        if lit_minutes <= 0.0:
            return 0.0
        return (
            self._nominal_power_kw
            * self._scale
            * (lit_minutes / self._tick_minutes)
        )

    def set_scale(self, scale: float) -> None:
        """Set the dimming factor (0 = off, 1 = full nominal power)."""
        self._scale = _validate_scale(scale)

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

        self._energy_tick_kwh = 0.0
        self._total_energy_kwh = 0.0
        self._simulation_time = None
        self._tick_minutes = None
        self._season = None
        self._tick = 0

    def apply_tick(self, tick: int, simulation_time: datetime, tick_minutes: float) -> None:
        """Advance the streetlight group by one TickGen tick."""
        if isinstance(tick, bool):
            raise ValueError("tick must be an integer")
        try:
            tick_value = int(tick)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid tick {tick!r}") from exc
        if tick_value < 0:
            raise ValueError("tick must not be negative")

        if not isinstance(simulation_time, datetime):
            raise ValueError("simulation_time must be a datetime")
        moment = _utc(simulation_time)

        if isinstance(tick_minutes, bool):
            raise ValueError("tick_minutes must be a number")
        try:
            minutes = float(tick_minutes)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid tick_minutes {tick_minutes!r}") from exc
        if not math.isfinite(minutes) or minutes <= 0.0:
            raise ValueError("tick_minutes must be finite and greater than zero")

        if self._simulation_time is not None and (
            moment < self._simulation_time
            or (moment == self._simulation_time and tick_value < self._tick)
        ):
            # TickGen was reset or restarted. Mixing the old and the new time
            # series would corrupt the cumulative energy meter.
            _log.debug(
                "[simulation] simulation time moved backwards (%s -> %s); "
                "starting a new run",
                self._simulation_time.isoformat(),
                moment.isoformat(),
            )
            self.reset()

        if tick_value == self._tick and moment == self._simulation_time:
            # OPC UA subscriptions replay the current value on every connect.
            _log.debug(
                "[simulation] ignoring replayed tick %d at %s",
                tick_value,
                moment.isoformat(),
            )
            return

        end = moment + timedelta(minutes=minutes)
        lit_minutes = self._lit_minutes(moment, end)
        # Power is signed (negative for consumption), but the energy meter is a
        # positive magnitude of the energy consumed during the lit minutes.
        self._energy_tick_kwh = (
            -self._nominal_power_kw * self._scale * (lit_minutes / 60.0)
        )
        self._total_energy_kwh += self._energy_tick_kwh
        self._simulation_time = moment
        self._tick_minutes = minutes
        self._season = Season.from_datetime(moment)
        self._tick = tick_value
        _log.debug(
            "[simulation] tick=%d, %s -> %s, lit=%.1f min, power=%.4f kW, "
            "energy_tick=%.5f kWh, total=%.5f kWh",
            tick_value,
            moment.isoformat(),
            end.isoformat(),
            lit_minutes,
            self._tick_average_power_kw(),
            self._energy_tick_kwh,
            self._total_energy_kwh,
        )


# Helper functions

def _validate_nominal_power(value: float) -> float:
    try:
        power = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("nominal_power_kw must be finite and negative") from exc
    if isinstance(value, bool) or not math.isfinite(power) or power >= 0.0:
        raise ValueError(
            "nominal_power_kw must be finite and negative "
            "(negative values denote consumption)"
        )
    return power

def _validate_scale(value: float) -> float:
    try:
        scale = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("scale must be between 0 and 1") from exc
    if isinstance(value, bool) or not math.isfinite(scale) or not 0.0 <= scale <= 1.0:
        raise ValueError("scale must be between 0 and 1")
    return scale

def _utc(moment: datetime) -> datetime:
    """Normalize a timestamp to UTC; naive values are assumed to be UTC."""
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)