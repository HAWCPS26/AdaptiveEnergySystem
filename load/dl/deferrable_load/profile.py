"""Approximate electrical profile of a 40 °C household wash cycle.

The sources used for the phase order and power levels are documented in the
service README. Heating is the dominant energy user.
"""

from __future__ import annotations

from dataclasses import dataclass

CYCLE_DURATION_MINUTES = 90


@dataclass(frozen=True, slots=True)
class Phase:
    name: str
    duration_minutes: int
    power_kw: float


PHASES = (
    Phase("Fill & pre-wash", 10, 0.10),
    Phase("Heat & wash", 20, 2.00),
    Phase("Main wash", 20, 0.20),
    Phase("Rinse", 15, 0.20),
    Phase("Drain & spin", 10, 0.45),
    Phase("Final spin", 15, 0.45),
)


@dataclass(frozen=True, slots=True)
class TickEnergy:
    """Energy and dominant phase for one tick of the profile."""

    energy_kwh: float
    average_power_kw: float
    phase: str
    minutes: float


def cycle_energy_kwh() -> float:
    """Return the total electrical energy of one complete cycle."""
    return sum(phase.power_kw * phase.duration_minutes / 60.0 for phase in PHASES)


def phase_at(elapsed_minutes: float) -> Phase:
    """Return the phase that contains ``elapsed_minutes``."""
    cursor = 0.0
    for phase in PHASES:
        end = cursor + phase.duration_minutes
        if elapsed_minutes < end:
            return phase
        cursor = end
    return PHASES[-1]


def tick(start_minutes: float, tick_minutes: float) -> TickEnergy:
    """Integrate the profile from ``start_minutes`` for ``tick_minutes``.

    The dominant phase is the phase contributing the most energy during the
    tick. This is what the appliance reports as its current phase.
    """
    start = min(max(start_minutes, 0.0), float(CYCLE_DURATION_MINUTES))
    end = min(start + max(tick_minutes, 0.0), float(CYCLE_DURATION_MINUTES))
    minutes = end - start
    if minutes <= 0.0:
        return TickEnergy(0.0, 0.0, phase_at(start).name, 0.0)

    cursor = 0.0
    energy_kwh = 0.0
    dominant_energy = 0.0
    dominant_phase = phase_at(start).name
    for phase in PHASES:
        phase_start = cursor
        phase_end = cursor + phase.duration_minutes
        overlap_start = max(start, phase_start)
        overlap_end = min(end, phase_end)
        if overlap_end > overlap_start:
            phase_energy = phase.power_kw * (overlap_end - overlap_start) / 60.0
            energy_kwh += phase_energy
            if phase_energy > dominant_energy:
                dominant_energy = phase_energy
                dominant_phase = phase.name
        cursor = phase_end

    return TickEnergy(
        energy_kwh=energy_kwh,
        average_power_kw=energy_kwh / (minutes / 60.0),
        phase=dominant_phase,
        minutes=minutes,
    )
